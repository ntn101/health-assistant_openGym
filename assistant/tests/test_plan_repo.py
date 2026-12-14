"""SQLite repository tests for daily_plans, checklist_items, and user pause state."""

from __future__ import annotations

from datetime import date, time
from pathlib import Path

import pytest

from app.planner.default_plan import default_plan
from app.planner.models import ChecklistItem
from app.storage.metrics_repo import is_user_paused
from app.storage.migrations import run_migrations
from app.storage.plan_repo import (
    get_checklist_completion_stats,
    get_daily_plan,
    list_checklist_items,
    set_user_paused,
    sync_checklist_items,
    toggle_checklist_item,
    upsert_daily_plan,
)
from app.storage.profile_models import UserProfile


@pytest.mark.asyncio
async def test_pause_and_resume_user_flag(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    assert await is_user_paused(db_path, 101) is False
    await set_user_paused(db_path, user_id=101, paused=True)
    assert await is_user_paused(db_path, 101) is True
    await set_user_paused(db_path, user_id=101, paused=False)
    assert await is_user_paused(db_path, 101) is False


@pytest.mark.asyncio
async def test_upsert_daily_plan_and_checklist_sync_preserves_done(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    day = date(2026, 12, 15)

    plan = default_plan(UserProfile(), [], [], None, day)
    await upsert_daily_plan(db_path, user_id=101, plan=plan)
    loaded = await get_daily_plan(db_path, user_id=101, day=day)
    assert loaded is not None
    assert loaded.day == day

    items = [
        ChecklistItem(id="1", title="Chạy dễ 30'", due_time=time(6, 30), category="run"),
        ChecklistItem(id="2", title="Uống 2.2L nước", due_time=time(18, 0), category="hydration"),
    ]
    persisted = await sync_checklist_items(db_path, user_id=101, day=day, items=items)
    assert len(persisted) == 2
    assert persisted[0].done is False

    toggled = await toggle_checklist_item(db_path, user_id=101, item_id=persisted[0].id)
    assert toggled is not None
    assert toggled.done is True

    # Unauthorized user cannot toggle another user's item
    assert await toggle_checklist_item(db_path, user_id=999, item_id=persisted[0].id) is None

    # Re-syncing preserves done state on category="run"
    resynced = await sync_checklist_items(db_path, user_id=101, day=day, items=items)
    assert resynced[0].done is True
    assert resynced[1].done is False

    done_cnt, total_cnt = await get_checklist_completion_stats(
        db_path, user_id=101, start_date=day, end_date=day
    )
    assert (done_cnt, total_cnt) == (1, 2)
    assert len(await list_checklist_items(db_path, user_id=101, day=day)) == 2
