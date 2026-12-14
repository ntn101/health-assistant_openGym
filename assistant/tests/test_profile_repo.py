"""SQLite repository tests for UserProfile persistence."""

from __future__ import annotations

from datetime import date, time
from pathlib import Path

import pytest

from app.storage.db import open_db
from app.storage.migrations import run_migrations
from app.storage.profile_models import GoalProfile, ScheduleProfile, UserProfile
from app.storage.profile_repo import get_profile, list_all_profiles, upsert_profile


@pytest.mark.asyncio
async def test_upsert_and_get_profile_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    assert await get_profile(db_path, user_id=101) is None

    profile = UserProfile(
        birth_year=1993,
        sex="male",
        height_cm=174.0,
        weight_kg=69.5,
        resting_hr_manual=52,
        injuries_or_conditions=["đau nhẹ gối phải"],
        goal=GoalProfile(
            primary_goal="run_distance",
            target_description="10km dưới 50 phút",
            target_date=date(2027, 6, 30),
        ),
        preferred_activities=["running", "strength"],
        equipment=["body weight", "dumbbell", "band"],
        schedule=ScheduleProfile(
            work_days=[1, 2, 3, 4, 5],
            work_start=time(8, 30),
            work_end=time(17, 30),
            wake_time=time(5, 30),
            sleep_time=time(22, 30),
            preferred_workout_window="morning",
            sessions_per_week=5,
        ),
        timezone="Asia/Ho_Chi_Minh",
        onboarding_completed=True,
    )

    await upsert_profile(db_path, user_id=101, profile=profile, telegram_username="runner_vn")

    loaded = await get_profile(db_path, user_id=101)
    assert loaded == profile


@pytest.mark.asyncio
async def test_upsert_profile_updates_existing_and_syncs_user_timezone(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    initial = UserProfile(height_cm=170.0, weight_kg=70.0, timezone="Asia/Ho_Chi_Minh")
    await upsert_profile(db_path, user_id=202, profile=initial, telegram_username="alice")

    updated = initial.model_copy(
        update={
            "weight_kg": 68.0,
            "timezone": "Asia/Tokyo",
            "onboarding_completed": True,
        }
    )
    await upsert_profile(db_path, user_id=202, profile=updated, telegram_username="alice")

    loaded = await get_profile(db_path, user_id=202)
    assert loaded is not None
    assert loaded.weight_kg == 68.0
    assert loaded.timezone == "Asia/Tokyo"

    async with open_db(db_path) as conn:
        async with conn.execute(
            "SELECT timezone FROM users WHERE user_id = ?;",
            (202,),
        ) as cursor:
            row = await cursor.fetchone()
            assert row is not None
            assert row["timezone"] == "Asia/Tokyo"


@pytest.mark.asyncio
async def test_list_all_profiles_returns_all_users(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    p1 = UserProfile(schedule=ScheduleProfile(wake_time=time(5, 45)), onboarding_completed=True)
    p2 = UserProfile(schedule=ScheduleProfile(wake_time=time(7, 0)), onboarding_completed=True)

    await upsert_profile(db_path, user_id=1, profile=p1)
    await upsert_profile(db_path, user_id=2, profile=p2)

    all_profiles = await list_all_profiles(db_path)
    assert set(all_profiles.keys()) == {1, 2}
    assert all_profiles[1].schedule.wake_time == time(5, 45)
    assert all_profiles[2].schedule.wake_time == time(7, 0)
