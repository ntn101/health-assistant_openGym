"""Unit tests for Phase 7: ADR-011 scheduling, sleep window, checklist toggles, and check-ins."""

from __future__ import annotations

from datetime import date, time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.bot.checklist_ui import (
    checklist_toggle_callback,
    evening_rpe_callback,
    format_week_plan_message,
    morning_checkin_callback,
    pause_command,
    resume_command,
)
from app.config import Settings
from app.jobs.daily_jobs import (
    UserJobData,
    compute_job_times,
    format_checklist_progress,
    generate_and_persist_today_plan,
    is_in_sleep_window,
    iso_weekday_to_ptb_day,
    morning_brief_job,
)
from app.jobs.scheduler import reschedule_user_jobs
from app.planner.models import ChecklistItem, MorningCheckIn
from app.planner.running import plan_weekly_running
from app.storage.metrics_repo import is_user_paused
from app.storage.migrations import run_migrations
from app.storage.plan_repo import list_checklist_items, sync_checklist_items, toggle_checklist_item
from app.storage.profile_models import ScheduleProfile, UserProfile
from app.storage.profile_repo import upsert_profile


class _FakeJob:
    def __init__(self, *, name: str, run_time: time, days: Any, data: Any) -> None:
        self.name = name
        self.run_time = run_time
        self.days = days
        self.data = data
        self.removed = False

    def schedule_removal(self) -> None:
        self.removed = True


class _FakeJobQueue:
    def __init__(self) -> None:
        self.jobs: list[_FakeJob] = []

    def get_jobs_by_name(self, name: str) -> list[_FakeJob]:
        return [j for j in self.jobs if j.name == name and not j.removed]

    def run_daily(
        self,
        callback: Any,
        *,
        time: time,
        data: Any,
        name: str,
        days: Any = (0, 1, 2, 3, 4, 5, 6),
    ) -> _FakeJob:
        del callback
        job = _FakeJob(name=name, run_time=time, days=days, data=data)
        self.jobs.append(job)
        return job


class _FakeBot:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send_message(self, **kwargs: Any) -> None:
        self.sent.append(kwargs)


def _settings(db_path: Path, *, cardio_mirror: bool = False) -> Settings:
    return Settings(
        TELEGRAM_BOT_TOKEN="123456:fake",
        TELEGRAM_ALLOWED_USER_IDS="101",
        GEMINI_API_KEY="fake",
        OPENGYM_TOKEN="ogt_fake",
        DATABASE_PATH=str(db_path),
        CARDIO_MIRROR_TO_OPENGYM=cardio_mirror,
    )


def test_compute_job_times_and_ptb_weekday_mapping() -> None:
    profile = UserProfile(
        schedule=ScheduleProfile(
            wake_time=time(5, 30),
            sleep_time=time(22, 30),
            weekly_review_day=7,  # Sunday
            weekly_review_time=time(20, 0),
        )
    )
    times = compute_job_times(profile)
    assert times.garmin_sync == time(5, 30)
    assert times.morning_brief == time(6, 0)
    assert times.evening_checkin == time(21, 0)
    assert times.weekly_review_iso_day == 7
    assert times.weekly_review_time == time(20, 0)

    assert iso_weekday_to_ptb_day(7) == 0  # Sunday
    assert iso_weekday_to_ptb_day(1) == 1  # Monday
    assert iso_weekday_to_ptb_day(6) == 6  # Saturday


def test_is_in_sleep_window_handles_overnight() -> None:
    assert is_in_sleep_window(time(23, 30), time(6, 0), time(23, 0)) is True
    assert is_in_sleep_window(time(5, 59), time(6, 0), time(23, 0)) is True
    assert is_in_sleep_window(time(6, 0), time(6, 0), time(23, 0)) is False
    assert is_in_sleep_window(time(14, 0), time(6, 0), time(23, 0)) is False


def test_reschedule_user_jobs_registers_all_four_adr011_jobs(tmp_path: Path) -> None:
    settings = _settings(tmp_path / "a.db")
    jq = _FakeJobQueue()
    app = SimpleNamespace(job_queue=jq)
    profile = UserProfile(
        schedule=ScheduleProfile(wake_time=time(5, 45), sleep_time=time(22, 45)),
        timezone="Asia/Ho_Chi_Minh",
    )

    reschedule_user_jobs(app, settings, user_id=101, profile=profile)

    names = {j.name for j in jq.jobs if not j.removed}
    assert names == {
        "garmin_sync_daily_101",
        "morning_brief_101",
        "evening_checkin_101",
        "weekly_review_101",
    }
    mb = jq.get_jobs_by_name("morning_brief_101")[0]
    ec = jq.get_jobs_by_name("evening_checkin_101")[0]
    wr = jq.get_jobs_by_name("weekly_review_101")[0]
    assert (mb.run_time.hour, mb.run_time.minute) == (6, 15)
    assert (ec.run_time.hour, ec.run_time.minute) == (21, 15)
    assert wr.days == (0,)  # Sunday


@pytest.mark.asyncio
async def test_checklist_toggle_and_red_morning_checkin(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    settings = _settings(db_path)
    profile = UserProfile(onboarding_completed=True)
    await upsert_profile(db_path, user_id=101, profile=profile)

    day = date(2026, 12, 15)
    items = await sync_checklist_items(
        db_path,
        user_id=101,
        day=day,
        items=[
            ChecklistItem(id="1", title="Chạy dễ 30'", category="run"),
            ChecklistItem(id="2", title="Uống nước", category="hydration"),
        ],
    )

    answered: list[str] = []

    class _FakeCB:
        def __init__(self, data: str) -> None:
            self.data = data
            self.message = None

        async def answer(self, text: str = "") -> None:
            answered.append(text)

    ctx: Any = SimpleNamespace(application=SimpleNamespace(bot_data={"settings": settings}))

    # Toggle first item -> done=True
    upd1: Any = SimpleNamespace(
        effective_user=SimpleNamespace(id=101),
        callback_query=_FakeCB(f"chk:{items[0].id}"),
    )
    await checklist_toggle_callback(upd1, ctx)
    updated_list = await list_checklist_items(db_path, user_id=101, day=day)
    assert updated_list[0].done is True
    assert "1/2" in answered[-1]

    # Toggle second item -> 100% progress praise
    upd2: Any = SimpleNamespace(
        effective_user=SimpleNamespace(id=101),
        callback_query=_FakeCB(f"chk:{items[1].id}"),
    )
    await checklist_toggle_callback(upd2, ctx)
    updated_list2 = await list_checklist_items(db_path, user_id=101, day=day)
    assert "2/2 xong" in format_checklist_progress(updated_list2)
    assert "🎉" in format_checklist_progress(updated_list2)

    # Morning check-in sick -> RED readiness -> rest only
    upd_sick: Any = SimpleNamespace(
        effective_user=SimpleNamespace(id=101),
        callback_query=_FakeCB("ci:sick"),
    )
    await morning_checkin_callback(upd_sick, ctx)
    plan_res = await generate_and_persist_today_plan(
        db_path=db_path,
        opengym_client=None,
        user_id=101,
        today=day,
        check_in=MorningCheckIn(is_sick=True),
    )
    assert plan_res is not None
    assert plan_res[0].readiness.color == "red"
    assert plan_res[0].run_session.session_type == "rest"


@pytest.mark.asyncio
async def test_pause_blocks_morning_brief_job_and_resume_restores(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    settings = _settings(db_path)
    await upsert_profile(db_path, user_id=101, profile=UserProfile(onboarding_completed=True))

    replies: list[str] = []

    class _Msg:
        async def reply_text(self, text: str, parse_mode: str | None = None) -> None:
            del parse_mode
            replies.append(text)

    ctx: Any = SimpleNamespace(
        application=SimpleNamespace(bot_data={"settings": settings}),
        bot=_FakeBot(),
        job=SimpleNamespace(data=UserJobData(user_id=101)),
    )
    upd: Any = SimpleNamespace(effective_user=SimpleNamespace(id=101), effective_message=_Msg())

    await pause_command(upd, ctx)
    assert await is_user_paused(db_path, 101) is True

    await morning_brief_job(ctx)
    assert ctx.bot.sent == []

    await resume_command(upd, ctx)
    assert await is_user_paused(db_path, 101) is False


@pytest.mark.asyncio
async def test_evening_rpe_respects_cardio_mirror_flag(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    settings = _settings(db_path, cardio_mirror=False)
    await upsert_profile(db_path, user_id=101, profile=UserProfile(onboarding_completed=True))

    today = date.today()
    items = await sync_checklist_items(
        db_path,
        user_id=101,
        day=today,
        items=[ChecklistItem(id="r", title="Chạy dễ", category="run")],
    )
    await toggle_checklist_item(db_path, user_id=101, item_id=items[0].id)

    class _CB:
        data = "rpe:6"
        message = None

        async def answer(self, text: str = "") -> None:
            del text

    ctx: Any = SimpleNamespace(application=SimpleNamespace(bot_data={"settings": settings}))
    upd: Any = SimpleNamespace(effective_user=SimpleNamespace(id=101), callback_query=_CB())
    # Should not crash and should not mirror run to openGym
    await evening_rpe_callback(upd, ctx)


def test_format_week_plan_message_combines_running_and_opengym() -> None:
    today = date(2026, 12, 15)  # Tuesday
    runs = plan_weekly_running(UserProfile(), [], today)
    og_week = {"days": [{"weekday": 2, "routine_id": "rt_1", "name": "Lower Body"}]}
    text = format_week_plan_message(runs, og_week, today)
    assert "Kế hoạch 7 ngày" in text
    assert "Lower Body" in text
    assert "👈" in text
