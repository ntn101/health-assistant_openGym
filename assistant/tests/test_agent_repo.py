"""SQLite repository tests for llm_usage, pending_actions, and memories."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from app.storage.agent_repo import (
    create_pending_action,
    get_daily_llm_requests,
    get_pending_action,
    increment_llm_usage,
    list_active_memories,
    save_memory_note,
    update_pending_action_status,
)
from app.storage.migrations import run_migrations


@pytest.mark.asyncio
async def test_llm_usage_tracks_daily_requests_and_models(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    day = date(2026, 12, 14)

    assert await get_daily_llm_requests(db_path, user_id=101, day=day) == 0

    await increment_llm_usage(
        db_path, user_id=101, day=day, model="gemini-flash", input_tokens=200, output_tokens=80
    )
    await increment_llm_usage(
        db_path, user_id=101, day=day, model="gemini-flash", input_tokens=100, output_tokens=50
    )
    await increment_llm_usage(
        db_path, user_id=101, day=day, model="gemini-pro", input_tokens=500, output_tokens=200
    )

    assert await get_daily_llm_requests(db_path, user_id=101, day=day) == 3
    assert await get_daily_llm_requests(db_path, user_id=202, day=day) == 0


@pytest.mark.asyncio
async def test_pending_action_lifecycle_and_user_isolation(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    now = datetime(2026, 12, 14, 7, 0, tzinfo=UTC)

    record = await create_pending_action(
        db_path,
        user_id=101,
        tool="create_routine",
        args={"name": "Core 20p", "exercises": [{"exercise_id": "plank", "sets": 3}]},
        preview_text="Tạo routine Core 20p",
        ttl_minutes=30,
        now=now,
    )

    # Scoped to user_id
    assert await get_pending_action(db_path, action_id=record.id, user_id=999) is None

    loaded = await get_pending_action(db_path, action_id=record.id, user_id=101)
    assert loaded is not None
    assert loaded.tool == "create_routine"
    assert loaded.status == "pending"
    assert loaded.is_expired(now + timedelta(minutes=29)) is False
    assert loaded.is_expired(now + timedelta(minutes=31)) is True

    await update_pending_action_status(
        db_path, action_id=record.id, user_id=101, status="confirmed"
    )
    loaded2 = await get_pending_action(db_path, action_id=record.id, user_id=101)
    assert loaded2 is not None
    assert loaded2.status == "confirmed"


@pytest.mark.asyncio
async def test_memory_notes_save_and_list(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    note_id = await save_memory_note(
        db_path,
        user_id=101,
        category="preference",
        content="Thích chạy công viên Thống Nhất buổi sáng",
    )
    assert note_id > 0

    notes = await list_active_memories(db_path, user_id=101)
    assert len(notes) == 1
    assert "Thống Nhất" in notes[0].content
