"""Unit tests for Garmin metrics and run activities SQLite repository."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from app.integrations.garmin_models import DailyMetrics, RunActivity
from app.storage.metrics_repo import (
    ensure_user,
    get_daily_metrics,
    is_user_paused,
    list_daily_metrics,
    list_run_activities,
    upsert_daily_metrics,
    upsert_run_activities,
)
from app.storage.migrations import LATEST_SCHEMA_VERSION, run_migrations


async def test_upsert_and_read_daily_metrics(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    version = await run_migrations(db_path)
    assert version == LATEST_SCHEMA_VERSION

    await ensure_user(db_path, user_id=1001, telegram_username="runner")
    assert await is_user_paused(db_path, 1001) is False

    day = date(2026, 12, 14)
    first = DailyMetrics(day=day, sleep_score=78, steps=9000, source="garmin_api")
    await upsert_daily_metrics(db_path, user_id=1001, metrics=first, raw_json={"sleep": {"v": 1}})

    updated = DailyMetrics(day=day, sleep_score=84, steps=10200, source="garmin_api")
    await upsert_daily_metrics(db_path, user_id=1001, metrics=updated, raw_json={"sleep": {"v": 2}})

    loaded = await get_daily_metrics(db_path, user_id=1001, day=day, source="garmin_api")
    assert loaded == updated

    all_rows = await list_daily_metrics(
        db_path, user_id=1001, start_date=date(2026, 12, 13), end_date=date(2026, 12, 15)
    )
    assert len(all_rows) == 1
    assert all_rows[0].sleep_score == 84


async def test_upsert_and_list_run_activities_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    await ensure_user(db_path, user_id=1001)

    run1 = RunActivity(
        activity_id="9001",
        name="Easy Run",
        start=datetime(2026, 12, 13, 6, 30),
        distance_km=6.0,
        duration_min=36.0,
        avg_hr=145,
        avg_pace_s_per_km=360.0,
    )
    run2 = RunActivity(
        activity_id="9002",
        name="Tempo",
        start=datetime(2026, 12, 11, 17, 30),
        distance_km=8.0,
        duration_min=40.0,
        avg_hr=162,
        avg_pace_s_per_km=300.0,
    )

    count_first = await upsert_run_activities(
        db_path,
        user_id=1001,
        runs=[run1, run2],
        raw_activities=[{"activityId": 9001, "distance": 6000}],
    )
    count_second = await upsert_run_activities(db_path, user_id=1001, runs=[run1])

    assert count_first == 2
    assert count_second == 1

    loaded = await list_run_activities(
        db_path,
        user_id=1001,
        start_date=date(2026, 12, 10),
        end_date=date(2026, 12, 14),
    )
    assert [r.activity_id for r in loaded] == ["9001", "9002"]
