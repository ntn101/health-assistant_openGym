"""Integration tests for checklist, default_plan, and /today Telegram handler."""

from __future__ import annotations

from datetime import date, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.bot.handlers import format_daily_plan, today_handler
from app.config import Settings
from app.integrations.garmin_models import DailyMetrics
from app.planner.default_plan import default_plan
from app.planner.models import MorningCheckIn
from app.storage.metrics_repo import upsert_daily_metrics
from app.storage.migrations import run_migrations
from app.storage.profile_models import GoalProfile, ScheduleProfile, UserProfile
from app.storage.profile_repo import upsert_profile


def _sample_profile() -> UserProfile:
    return UserProfile(
        birth_year=1994,
        sex="male",
        height_cm=173.0,
        weight_kg=70.0,
        max_hr_manual=190,
        goal=GoalProfile(primary_goal="run_distance", target_description="10K"),
        equipment=["body weight", "dumbbell"],
        schedule=ScheduleProfile(
            wake_time=time(6, 0),
            sleep_time=time(23, 0),
            sessions_per_week=4,
        ),
        onboarding_completed=True,
    )


def test_default_plan_with_full_garmin_data() -> None:
    today = date(2026, 12, 15)  # Tuesday
    history = [
        DailyMetrics(
            day=today - timedelta(days=i),
            sleep_score=80,
            sleep_minutes=450,
            hrv_last_night_ms=62.0,
            hrv_weekly_avg_ms=60.0,
            hrv_status="balanced",
            body_battery_morning=85,
            resting_hr=50,
            steps=8500,
        )
        for i in range(0, 7)
    ]

    plan = default_plan(
        _sample_profile(),
        metrics_history=history,
        runs_history=[],
        week_plan_from_opengym=None,
        today=today,
    )

    assert plan.missing_garmin_data is False
    assert plan.readiness.color == "green"
    assert len(plan.checklist) <= 7
    assert any(item.category == "hydration" for item in plan.checklist)
    assert any(item.category == "sleep" for item in plan.checklist)
    # Checklist items with due_time must be ordered chronologically
    timed = [item.due_time for item in plan.checklist if item.due_time is not None]
    assert timed == sorted(timed)


def test_default_plan_handles_missing_garmin_data_gracefully() -> None:
    plan = default_plan(
        _sample_profile(),
        metrics_history=[],
        runs_history=[],
        week_plan_from_opengym=None,
        today=date(2026, 12, 15),
    )

    assert plan.missing_garmin_data is True
    assert plan.readiness.confidence == "low"
    assert len(plan.checklist) <= 7
    assert any(item.category == "checkin" for item in plan.checklist)


def test_default_plan_red_readiness_always_rest_or_light() -> None:
    today = date(2026, 12, 15)
    plan = default_plan(
        _sample_profile(),
        metrics_history=[],
        runs_history=[],
        week_plan_from_opengym=None,
        today=today,
        check_in=MorningCheckIn(is_sick=True),
    )

    assert plan.readiness.color == "red"
    assert plan.run_session.session_type == "rest"
    assert plan.strength_session is None
    assert not any(item.category == "steps" for item in plan.checklist)


def test_format_daily_plan_contains_key_sections() -> None:
    plan = default_plan(
        _sample_profile(),
        metrics_history=[],
        runs_history=[],
        week_plan_from_opengym=None,
        today=date(2026, 12, 15),
    )
    html_text = format_daily_plan(plan)
    assert "Kế hoạch hôm nay" in html_text
    assert "Checklist" in html_text
    assert "thiếu dữ liệu garmin" in html_text.lower()


class _FakeMessage:
    def __init__(self) -> None:
        self.replies: list[str] = []

    async def reply_text(
        self,
        text: str,
        parse_mode: str | None = None,
        reply_markup: Any = None,
        disable_web_page_preview: bool = False,
    ) -> None:
        del parse_mode, reply_markup, disable_web_page_preview
        self.replies.append(text)


class _FailingOpenGym:
    async def get_week_plan(self) -> dict[str, Any]:
        raise RuntimeError("openGym offline")


@pytest.mark.asyncio
async def test_today_handler_works_even_when_opengym_offline(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    await upsert_profile(db_path, user_id=12345, profile=_sample_profile())
    await upsert_daily_metrics(
        db_path,
        user_id=12345,
        metrics=DailyMetrics(
            day=date.today(),
            sleep_score=82,
            sleep_minutes=450,
            body_battery_morning=85,
            resting_hr=51,
        ),
    )

    settings = Settings(
        TELEGRAM_BOT_TOKEN="123456:fake",
        TELEGRAM_ALLOWED_USER_IDS="12345",
        GEMINI_API_KEY="fake",
        OPENGYM_TOKEN="ogt_fake",
        DATABASE_PATH=str(db_path),
    )
    msg = _FakeMessage()
    update: Any = SimpleNamespace(
        effective_user=SimpleNamespace(id=12345, username="tester"),
        effective_message=msg,
    )
    context: Any = SimpleNamespace(
        application=SimpleNamespace(
            bot_data={"settings": settings, "opengym_client": _FailingOpenGym()}
        )
    )

    await today_handler(update, context)
    assert len(msg.replies) == 1
    assert "Kế hoạch hôm nay" in msg.replies[0]
