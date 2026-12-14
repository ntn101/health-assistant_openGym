"""Unit tests for /sync handler formatting, cooldown, error handling, and ADR-011 retry job."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.bot.handlers import format_sync_summary, sync_handler
from app.config import Settings
from app.integrations.garmin import GarminAuthError, GarminRateLimitError
from app.integrations.garmin_models import DailyMetrics, GarminSyncResult, RunActivity
from app.jobs.garmin_sync import (
    GARMIN_MAX_ATTEMPTS,
    GARMIN_RETRY_INTERVAL_SECONDS,
    GarminSyncCoordinator,
    SyncCooldownError,
    SyncJobData,
    scheduled_garmin_sync_job,
)
from app.storage.migrations import run_migrations


class _StubGarminClient:
    def __init__(
        self,
        result: GarminSyncResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self._result = result
        self._error = error
        self.calls: list[date] = []

    async def sync_for_date(self, today: date) -> GarminSyncResult:
        self.calls.append(today)
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result


def _sample_result(*, with_sleep: bool = True) -> GarminSyncResult:
    today = DailyMetrics(
        day=date(2026, 12, 14),
        sleep_score=82 if with_sleep else None,
        sleep_minutes=445 if with_sleep else None,
        hrv_last_night_ms=64.0 if with_sleep else None,
        hrv_weekly_avg_ms=61.0 if with_sleep else None,
        hrv_status="balanced" if with_sleep else None,
        body_battery_morning=89 if with_sleep else None,
        resting_hr=51 if with_sleep else None,
        steps=6420 if with_sleep else None,
        total_kcal=1850 if with_sleep else None,
        active_kcal=410 if with_sleep else None,
        vo2max=49.4 if with_sleep else None,
    )
    yesterday = DailyMetrics(
        day=date(2026, 12, 13),
        steps=10452 if with_sleep else None,
        stress_avg=27 if with_sleep else None,
    )
    runs = (
        [
            RunActivity(
                activity_id="9001",
                start=datetime(2026, 12, 13, 6, 15),
                distance_km=6.2,
                duration_min=37.2,
                avg_hr=146,
                avg_pace_s_per_km=360.0,
            )
        ]
        if with_sleep
        else []
    )
    return GarminSyncResult(
        today_metrics=today,
        yesterday_metrics=yesterday,
        runs_7d=runs,
    )


def test_format_sync_summary_full_data() -> None:
    text = format_sync_summary(_sample_result(with_sleep=True))

    assert "7g25p (điểm 82/100)" in text
    assert "64 ms · TB 7n: 61 ms · balanced" in text
    assert "89/100" in text
    assert "51 bpm" in text
    assert "10,452" in text
    assert "6,420" in text
    assert "1,850 kcal (vận động 410)" in text
    assert "27/100" in text
    assert "49.4" in text
    assert "6.20 km" in text
    assert "6:00/km" in text
    assert "chưa có dữ liệu giấc ngủ" not in text


def test_format_sync_summary_missing_data_shows_dashes() -> None:
    text = format_sync_summary(_sample_result(with_sleep=False))

    assert "Giấc ngủ đêm qua: —" in text
    assert "HRV: —" in text
    assert "Body Battery sáng: —" in text
    assert "Bước chân: —" in text
    assert "chưa ghi nhận buổi chạy nào" in text
    assert "chưa có dữ liệu giấc ngủ đêm qua" in text


async def test_coordinator_enforces_ten_minute_cooldown(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    clock = [datetime(2026, 12, 14, 0, 0, tzinfo=UTC)]
    stub = _StubGarminClient(result=_sample_result(with_sleep=True))
    coordinator = GarminSyncCoordinator(
        garmin_client=stub,  # type: ignore[arg-type]
        db_path=db_path,
        now_fn=lambda: clock[0],
    )
    tz = ZoneInfo("Asia/Ho_Chi_Minh")

    await coordinator.sync_user(user_id=1001, tz=tz, enforce_cooldown=True)
    assert len(stub.calls) == 1

    clock[0] += timedelta(minutes=3)
    with pytest.raises(SyncCooldownError) as exc_info:
        await coordinator.sync_user(user_id=1001, tz=tz, enforce_cooldown=True)
    assert exc_info.value.remaining_seconds == 420

    clock[0] += timedelta(minutes=8)
    await coordinator.sync_user(user_id=1001, tz=tz, enforce_cooldown=True)
    assert len(stub.calls) == 2


async def test_sync_handler_replies_for_success_cooldown_and_errors(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    settings = Settings(
        telegram_bot_token="123456:test",
        telegram_allowed_user_ids="1001",
        database_path=db_path,
    )

    replies: list[str] = []

    class _FakeMessage:
        async def reply_text(self, text: str, parse_mode: Any = None) -> None:
            del parse_mode
            replies.append(text)

    update = SimpleNamespace(
        effective_message=_FakeMessage(),
        effective_user=SimpleNamespace(id=1001, username="runner"),
    )

    stub = _StubGarminClient(result=_sample_result(with_sleep=True))
    coordinator = GarminSyncCoordinator(
        garmin_client=stub,  # type: ignore[arg-type]
        db_path=db_path,
    )
    context = SimpleNamespace(
        application=SimpleNamespace(
            bot_data={"settings": settings, "garmin_sync": coordinator},
        )
    )

    await sync_handler(update, context)  # type: ignore[arg-type]
    assert "Đồng bộ Garmin xong" in replies[-1]

    # Second call immediately hits 10-minute cooldown
    await sync_handler(update, context)  # type: ignore[arg-type]
    assert "đợi khoảng 10 phút" in replies[-1]

    # Auth error reply
    auth_coord = GarminSyncCoordinator(
        garmin_client=_StubGarminClient(error=GarminAuthError("expired")),  # type: ignore[arg-type]
        db_path=db_path,
    )
    context.application.bot_data["garmin_sync"] = auth_coord
    await sync_handler(update, context)  # type: ignore[arg-type]
    assert "garmin_login" in replies[-1]

    # Rate limit reply
    rl_coord = GarminSyncCoordinator(
        garmin_client=_StubGarminClient(error=GarminRateLimitError("429")),  # type: ignore[arg-type]
        db_path=db_path,
    )
    context.application.bot_data["garmin_sync"] = rl_coord
    await sync_handler(update, context)  # type: ignore[arg-type]
    assert "429" in replies[-1]


async def test_scheduled_job_retries_until_overnight_sleep_or_max_attempts(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    settings = Settings(
        telegram_bot_token="123456:test",
        telegram_allowed_user_ids="1001",
        database_path=db_path,
    )

    scheduled: list[dict[str, Any]] = []

    class _FakeJobQueue:
        def run_once(self, callback: Any, *, when: int, data: Any, name: str) -> None:
            scheduled.append({"callback": callback, "when": when, "data": data, "name": name})

    no_sleep_coord = GarminSyncCoordinator(
        garmin_client=_StubGarminClient(result=_sample_result(with_sleep=False)),  # type: ignore[arg-type]
        db_path=db_path,
    )
    context = SimpleNamespace(
        job=SimpleNamespace(data=SyncJobData(user_id=1001, attempt=1)),
        job_queue=_FakeJobQueue(),
        application=SimpleNamespace(
            bot_data={"settings": settings, "garmin_sync": no_sleep_coord},
        ),
    )

    await scheduled_garmin_sync_job(context)  # type: ignore[arg-type]
    assert len(scheduled) == 1
    assert scheduled[0]["when"] == GARMIN_RETRY_INTERVAL_SECONDS
    assert scheduled[0]["data"] == SyncJobData(user_id=1001, attempt=2)

    # At max attempts, no further retry is scheduled
    scheduled.clear()
    context.job = SimpleNamespace(data=SyncJobData(user_id=1001, attempt=GARMIN_MAX_ATTEMPTS))
    await scheduled_garmin_sync_job(context)  # type: ignore[arg-type]
    assert scheduled == []

    # When overnight sleep is present, no retry is scheduled
    has_sleep_coord = GarminSyncCoordinator(
        garmin_client=_StubGarminClient(result=_sample_result(with_sleep=True)),  # type: ignore[arg-type]
        db_path=db_path,
    )
    context.application.bot_data["garmin_sync"] = has_sleep_coord
    context.job = SimpleNamespace(data=SyncJobData(user_id=1001, attempt=1))
    await scheduled_garmin_sync_job(context)  # type: ignore[arg-type]
    assert scheduled == []
