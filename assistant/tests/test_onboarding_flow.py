"""Tests for /start onboarding, /profile, /goal, /schedule, and ADR-011 rescheduling."""

from __future__ import annotations

from datetime import date, time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from telegram.ext import ConversationHandler

from app.bot.onboarding import (
    OnboardingState,
    activities_callback,
    body_stats_skip,
    body_stats_text,
    cancel_command,
    confirm_callback,
    equipment_callback,
    format_profile_summary,
    goal_command,
    goal_detail_skip,
    goal_detail_text,
    goal_type_callback,
    health_skip,
    health_text,
    profile_command,
    profile_menu_callback,
    schedule_command,
    sessions_callback,
    sex_callback,
    start_command,
    wake_sleep_callback,
    wake_sleep_text,
    work_hours_callback,
    workout_window_callback,
)
from app.config import Settings
from app.storage.migrations import run_migrations
from app.storage.profile_models import ScheduleProfile, UserProfile
from app.storage.profile_repo import get_profile, upsert_profile


class _FakeJob:
    def __init__(self, *, name: str, run_time: time, data: Any) -> None:
        self.name = name
        self.run_time = run_time
        self.data = data
        self.removed = False

    def schedule_removal(self) -> None:
        self.removed = True


class _FakeJobQueue:
    def __init__(self) -> None:
        self.jobs: list[_FakeJob] = []

    def get_jobs_by_name(self, name: str) -> list[_FakeJob]:
        return [job for job in self.jobs if job.name == name and not job.removed]

    def run_daily(
        self,
        callback: Any,
        *,
        time: time,
        data: Any,
        name: str,
        days: Any = None,
    ) -> _FakeJob:
        del callback, days
        job = _FakeJob(name=name, run_time=time, data=data)
        self.jobs.append(job)
        return job


class _FakeMessage:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.replies: list[tuple[str, Any]] = []
        self.edited_markups: list[Any] = []

    async def reply_text(
        self,
        text: str,
        parse_mode: str | None = None,
        reply_markup: Any = None,
    ) -> None:
        del parse_mode
        self.replies.append((text, reply_markup))

    async def edit_reply_markup(self, reply_markup: Any = None) -> None:
        self.edited_markups.append(reply_markup)


class _FakeCallbackQuery:
    def __init__(self, data: str, message: _FakeMessage) -> None:
        self.data = data
        self.message = message
        self.answered = False

    async def answer(self) -> None:
        self.answered = True


def _make_settings(db_path: Path, allowed_ids: str = "12345") -> Settings:
    return Settings(
        TELEGRAM_BOT_TOKEN="123456:fake-token",
        TELEGRAM_ALLOWED_USER_IDS=allowed_ids,
        GEMINI_API_KEY="fake-key",
        OPENGYM_TOKEN="ogt_fake",
        DATABASE_PATH=str(db_path),
    )


def _make_context(settings: Settings, job_queue: _FakeJobQueue) -> Any:
    app = SimpleNamespace(bot_data={"settings": settings}, job_queue=job_queue)
    return SimpleNamespace(application=app, user_data={})


def _make_msg_update(
    user_id: int,
    text: str = "",
    *,
    username: str = "tester",
) -> tuple[Any, _FakeMessage]:
    msg = _FakeMessage(text=text)
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id, username=username),
        effective_message=msg,
        callback_query=None,
    )
    return update, msg


def _make_cb_update(
    user_id: int,
    data: str,
    *,
    username: str = "tester",
) -> tuple[Any, _FakeMessage, _FakeCallbackQuery]:
    msg = _FakeMessage()
    cb = _FakeCallbackQuery(data=data, message=msg)
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id, username=username),
        effective_message=msg,
        callback_query=cb,
    )
    return update, msg, cb


@pytest.mark.asyncio
async def test_full_onboarding_flow_persists_profile_and_schedules_job(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    settings = _make_settings(db_path)
    job_queue = _FakeJobQueue()
    ctx = _make_context(settings, job_queue)

    # /start -> SEX
    upd, msg = _make_msg_update(12345, "/start")
    state = await start_command(upd, ctx)
    assert state == int(OnboardingState.SEX)
    assert any("Bước 1/5" in text for text, _ in msg.replies)

    # SEX -> BODY_STATS
    upd, _, _ = _make_cb_update(12345, "ob:sex:male")
    assert await sex_callback(upd, ctx) == int(OnboardingState.BODY_STATS)

    # Invalid body stats stays in BODY_STATS
    upd_bad, msg_bad = _make_msg_update(12345, "1995 50 68")
    assert await body_stats_text(upd_bad, ctx) == int(OnboardingState.BODY_STATS)
    assert any("100–250" in text for text, _ in msg_bad.replies)

    # Valid body stats -> HEALTH
    upd, _ = _make_msg_update(12345, "1994 173 69.5")
    assert await body_stats_text(upd, ctx) == int(OnboardingState.HEALTH)

    # HEALTH -> GOAL_TYPE
    upd, _ = _make_msg_update(12345, "RHR 53, đau nhẹ gối trái")
    assert await health_text(upd, ctx) == int(OnboardingState.GOAL_TYPE)

    # GOAL_TYPE -> GOAL_DETAIL
    upd, _, _ = _make_cb_update(12345, "ob:goal:run_distance")
    assert await goal_type_callback(upd, ctx) == int(OnboardingState.GOAL_DETAIL)

    # GOAL_DETAIL -> ACTIVITIES
    upd, _ = _make_msg_update(12345, "Chạy 10km dưới 50 phút, 30/06/2027")
    assert await goal_detail_text(upd, ctx) == int(OnboardingState.ACTIVITIES)

    # ACTIVITIES multi-select toggle + done -> EQUIPMENT
    upd, _, _ = _make_cb_update(12345, "ob:act:running")
    assert await activities_callback(upd, ctx) == int(OnboardingState.ACTIVITIES)
    upd, _, _ = _make_cb_update(12345, "ob:act:strength")
    assert await activities_callback(upd, ctx) == int(OnboardingState.ACTIVITIES)
    upd, _, _ = _make_cb_update(12345, "ob:act:done")
    assert await activities_callback(upd, ctx) == int(OnboardingState.EQUIPMENT)

    # EQUIPMENT multi-select openGym vocab + done -> WAKE_SLEEP
    upd, _, _ = _make_cb_update(12345, "ob:eq:body weight")
    assert await equipment_callback(upd, ctx) == int(OnboardingState.EQUIPMENT)
    upd, _, _ = _make_cb_update(12345, "ob:eq:dumbbell")
    assert await equipment_callback(upd, ctx) == int(OnboardingState.EQUIPMENT)
    upd, _, _ = _make_cb_update(12345, "ob:eq:done")
    assert await equipment_callback(upd, ctx) == int(OnboardingState.WAKE_SLEEP)

    # WAKE_SLEEP -> WORK_HOURS
    upd, _ = _make_msg_update(12345, "05:30 22:30")
    assert await wake_sleep_text(upd, ctx) == int(OnboardingState.WORK_HOURS)

    # WORK_HOURS -> WORKOUT_WINDOW
    upd, _, _ = _make_cb_update(12345, "ob:wk:830_1730_5")
    assert await work_hours_callback(upd, ctx) == int(OnboardingState.WORKOUT_WINDOW)

    # WORKOUT_WINDOW -> SESSIONS
    upd, _, _ = _make_cb_update(12345, "ob:win:morning")
    assert await workout_window_callback(upd, ctx) == int(OnboardingState.SESSIONS)

    # SESSIONS -> CONFIRM
    upd, msg_cf, _ = _make_cb_update(12345, "ob:ses:5")
    assert await sessions_callback(upd, ctx) == int(OnboardingState.CONFIRM)
    assert any("Xác nhận hồ sơ" in text for text, _ in msg_cf.replies)

    # CONFIRM ok -> END, saved to SQLite, job scheduled at 05:30
    upd, msg_ok, _ = _make_cb_update(12345, "ob:cf:ok")
    assert await confirm_callback(upd, ctx) == ConversationHandler.END
    assert any("garmin_login" in text for text, _ in msg_ok.replies)

    saved = await get_profile(db_path, user_id=12345)
    assert saved is not None
    assert saved.onboarding_completed is True
    assert saved.birth_year == 1994
    assert saved.height_cm == 173.0
    assert saved.weight_kg == 69.5
    assert saved.resting_hr_manual == 53
    assert saved.injuries_or_conditions == ["đau nhẹ gối trái"]
    assert saved.goal.primary_goal == "run_distance"
    assert saved.goal.target_date == date(2027, 6, 30)
    assert saved.preferred_activities == ["running", "strength"]
    assert saved.equipment == ["body weight", "dumbbell"]
    assert saved.schedule.wake_time == time(5, 30)
    assert saved.schedule.sleep_time == time(22, 30)
    assert saved.schedule.sessions_per_week == 5

    active_jobs = job_queue.get_jobs_by_name("garmin_sync_daily_12345")
    assert len(active_jobs) == 1
    assert active_jobs[0].run_time.hour == 5
    assert active_jobs[0].run_time.minute == 30


@pytest.mark.asyncio
async def test_onboarding_skip_all_and_cancel(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    settings = _make_settings(db_path)
    job_queue = _FakeJobQueue()
    ctx = _make_context(settings, job_queue)

    upd, _ = _make_msg_update(12345, "/start")
    await start_command(upd, ctx)
    upd, _, _ = _make_cb_update(12345, "ob:sex:skip")
    assert await sex_callback(upd, ctx) == int(OnboardingState.BODY_STATS)
    upd, _, _ = _make_cb_update(12345, "ob:body:skip")
    assert await body_stats_skip(upd, ctx) == int(OnboardingState.HEALTH)
    upd, _, _ = _make_cb_update(12345, "ob:health:skip")
    assert await health_skip(upd, ctx) == int(OnboardingState.GOAL_TYPE)
    upd, _, _ = _make_cb_update(12345, "ob:goal:skip")
    assert await goal_type_callback(upd, ctx) == int(OnboardingState.GOAL_DETAIL)
    upd, _, _ = _make_cb_update(12345, "ob:gdet:skip")
    assert await goal_detail_skip(upd, ctx) == int(OnboardingState.ACTIVITIES)

    upd_cancel, msg_cancel = _make_msg_update(12345, "/cancel")
    assert await cancel_command(upd_cancel, ctx) == ConversationHandler.END
    assert any("Đã hủy" in text for text, _ in msg_cancel.replies)
    assert await get_profile(db_path, user_id=12345) is None


@pytest.mark.asyncio
async def test_schedule_command_reschedules_jobs_and_removes_old_job(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    settings = _make_settings(db_path)
    job_queue = _FakeJobQueue()
    ctx = _make_context(settings, job_queue)

    initial = UserProfile(
        schedule=ScheduleProfile(wake_time=time(6, 0), sleep_time=time(23, 0)),
        onboarding_completed=True,
    )
    await upsert_profile(db_path, user_id=12345, profile=initial)
    old_job = job_queue.run_daily(
        lambda _: None,
        time=time(6, 0),
        data=None,
        name="garmin_sync_daily_12345",
    )

    upd, msg = _make_msg_update(12345, "/schedule")
    assert await schedule_command(upd, ctx) == int(OnboardingState.WAKE_SLEEP)
    assert any("06:00" in text for text, _ in msg.replies)

    upd, _, _ = _make_cb_update(12345, "ob:ws:05:30-22:30")
    assert await wake_sleep_callback(upd, ctx) == int(OnboardingState.WORK_HOURS)
    upd, _, _ = _make_cb_update(12345, "ob:wk:flex")
    assert await work_hours_callback(upd, ctx) == int(OnboardingState.WORKOUT_WINDOW)
    upd, _, _ = _make_cb_update(12345, "ob:win:evening")
    assert await workout_window_callback(upd, ctx) == int(OnboardingState.SESSIONS)
    upd, msg_done, _ = _make_cb_update(12345, "ob:ses:4")
    assert await sessions_callback(upd, ctx) == ConversationHandler.END
    assert any("05:30" in text for text, _ in msg_done.replies)

    assert old_job.removed is True
    active_jobs = job_queue.get_jobs_by_name("garmin_sync_daily_12345")
    assert len(active_jobs) == 1
    assert active_jobs[0].run_time.hour == 5
    assert active_jobs[0].run_time.minute == 30


@pytest.mark.asyncio
async def test_goal_and_profile_commands_and_whitelist_guard(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    settings = _make_settings(db_path, allowed_ids="12345")
    job_queue = _FakeJobQueue()
    ctx = _make_context(settings, job_queue)

    await upsert_profile(
        db_path,
        user_id=12345,
        profile=UserProfile(height_cm=170.0, weight_kg=65.0, onboarding_completed=True),
    )

    # /profile displays summary
    upd, msg = _make_msg_update(12345, "/profile")
    assert await profile_command(upd, ctx) == int(OnboardingState.PROFILE_MENU)
    assert any("170 cm" in text for text, _ in msg.replies)

    # Edit goal via /profile menu -> saves directly
    upd, _, _ = _make_cb_update(12345, "prof:edit:goal")
    assert await profile_menu_callback(upd, ctx) == int(OnboardingState.GOAL_TYPE)

    # /goal quick flow
    upd, _ = _make_msg_update(12345, "/goal")
    assert await goal_command(upd, ctx) == int(OnboardingState.GOAL_TYPE)
    upd, _, _ = _make_cb_update(12345, "ob:goal:muscle_gain")
    assert await goal_type_callback(upd, ctx) == int(OnboardingState.GOAL_DETAIL)
    upd, _ = _make_msg_update(12345, "Tăng 3kg cơ, 31/12/2027")
    assert await goal_detail_text(upd, ctx) == ConversationHandler.END

    saved = await get_profile(db_path, user_id=12345)
    assert saved is not None
    assert saved.goal.primary_goal == "muscle_gain"
    assert saved.goal.target_date == date(2027, 12, 31)

    # Unauthorized user is blocked even on callbacks
    upd_unauth, msg_unauth, cb_unauth = _make_cb_update(99999, "ob:sex:male")
    assert await sex_callback(upd_unauth, ctx) == ConversationHandler.END
    assert cb_unauth.answered is False
    assert msg_unauth.replies == []


def test_format_profile_summary_escapes_html() -> None:
    profile = UserProfile(injuries_or_conditions=["<script>alert(1)</script>"])
    text = format_profile_summary(profile)
    assert "<script>" not in text
    assert "&lt;script&gt;" in text
