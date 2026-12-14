"""SQLite repository for llm_usage, pending_actions, and memories tables (ADR-004, ADR-008)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from app.storage.db import open_db
from app.storage.metrics_repo import ensure_user

PendingActionStatus = Literal["pending", "confirmed", "cancelled", "expired", "failed"]
PENDING_ACTION_TTL_MINUTES: int = 30


@dataclass(frozen=True)
class PendingActionRecord:
    """Persisted write action awaiting explicit Telegram user confirmation (ADR-004)."""

    id: str
    user_id: int
    tool: str
    args: dict[str, Any]
    preview_text: str
    status: PendingActionStatus
    created_at: datetime
    expires_at: datetime

    def is_expired(self, now: datetime | None = None) -> bool:
        ref = now or datetime.now(UTC)
        return ref >= self.expires_at


@dataclass(frozen=True)
class MemoryNote:
    """User preference or coaching memory note (non-sensitive)."""

    id: int
    user_id: int
    category: str
    content: str
    created_at: str


async def increment_llm_usage(
    db_path: Path,
    *,
    user_id: int,
    day: date,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
) -> None:
    """Record a single Gemini API request and token counts in llm_usage."""
    await ensure_user(db_path, user_id=user_id)
    async with open_db(db_path) as conn:
        await conn.execute(
            """
            INSERT INTO llm_usage (user_id, date, model, requests, input_tokens, output_tokens)
            VALUES (?, ?, ?, 1, ?, ?)
            ON CONFLICT(user_id, date, model) DO UPDATE SET
                requests = llm_usage.requests + 1,
                input_tokens = llm_usage.input_tokens + excluded.input_tokens,
                output_tokens = llm_usage.output_tokens + excluded.output_tokens;
            """,
            (user_id, day.isoformat(), model, max(0, input_tokens), max(0, output_tokens)),
        )
        await conn.commit()


async def get_daily_llm_requests(db_path: Path, *, user_id: int, day: date) -> int:
    """Return total Gemini API requests made by user_id on day across all models."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT COALESCE(SUM(requests), 0) AS total
            FROM llm_usage
            WHERE user_id = ? AND date = ?;
            """,
            (user_id, day.isoformat()),
        ) as cursor:
            row = await cursor.fetchone()
            return int(row["total"]) if row is not None else 0


async def create_pending_action(
    db_path: Path,
    *,
    user_id: int,
    tool: str,
    args: dict[str, Any],
    preview_text: str,
    ttl_minutes: int = PENDING_ACTION_TTL_MINUTES,
    now: datetime | None = None,
) -> PendingActionRecord:
    """Create and persist a pending write action expiring after ttl_minutes."""
    await ensure_user(db_path, user_id=user_id)
    created = now or datetime.now(UTC)
    expires = created + timedelta(minutes=ttl_minutes)
    action_id = uuid.uuid4().hex[:12]
    args_json = json.dumps(args, ensure_ascii=False)

    async with open_db(db_path) as conn:
        await conn.execute(
            """
            INSERT INTO pending_actions (
                id, user_id, tool, args_json, preview_text, status, created_at, expires_at
            )
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?);
            """,
            (
                action_id,
                user_id,
                tool,
                args_json,
                preview_text,
                created.isoformat(),
                expires.isoformat(),
            ),
        )
        await conn.commit()

    return PendingActionRecord(
        id=action_id,
        user_id=user_id,
        tool=tool,
        args=args,
        preview_text=preview_text,
        status="pending",
        created_at=created,
        expires_at=expires,
    )


async def get_pending_action(
    db_path: Path,
    *,
    action_id: str,
    user_id: int,
) -> PendingActionRecord | None:
    """Fetch a pending_action scoped strictly to user_id."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT id, user_id, tool, args_json, preview_text, status, created_at, expires_at
            FROM pending_actions
            WHERE id = ? AND user_id = ?;
            """,
            (action_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None
            return PendingActionRecord(
                id=str(row["id"]),
                user_id=int(row["user_id"]),
                tool=str(row["tool"]),
                args=json.loads(str(row["args_json"])),
                preview_text=str(row["preview_text"]),
                status=row["status"],
                created_at=datetime.fromisoformat(str(row["created_at"])),
                expires_at=datetime.fromisoformat(str(row["expires_at"])),
            )


async def update_pending_action_status(
    db_path: Path,
    *,
    action_id: str,
    user_id: int,
    status: PendingActionStatus,
) -> None:
    """Update status of a pending_action scoped to user_id."""
    async with open_db(db_path) as conn:
        await conn.execute(
            """
            UPDATE pending_actions
            SET status = ?
            WHERE id = ? AND user_id = ?;
            """,
            (status, action_id, user_id),
        )
        await conn.commit()


async def save_memory_note(
    db_path: Path,
    *,
    user_id: int,
    category: str,
    content: str,
) -> int:
    """Persist an active user preference/habit note and return its row id."""
    await ensure_user(db_path, user_id=user_id)
    now_iso = datetime.now(UTC).isoformat()
    async with open_db(db_path) as conn:
        cursor = await conn.execute(
            """
            INSERT INTO memories (user_id, category, content, created_at, active)
            VALUES (?, ?, ?, ?, 1);
            """,
            (user_id, category.strip()[:40], content.strip()[:300], now_iso),
        )
        await conn.commit()
        return int(cursor.lastrowid or 0)


async def list_active_memories(
    db_path: Path,
    *,
    user_id: int,
    limit: int = 10,
) -> list[MemoryNote]:
    """Return the most recent active memory notes for a user."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT id, user_id, category, content, created_at
            FROM memories
            WHERE user_id = ? AND active = 1
            ORDER BY id DESC
            LIMIT ?;
            """,
            (user_id, limit),
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                MemoryNote(
                    id=int(row["id"]),
                    user_id=int(row["user_id"]),
                    category=str(row["category"]),
                    content=str(row["content"]),
                    created_at=str(row["created_at"]),
                )
                for row in rows
            ]
