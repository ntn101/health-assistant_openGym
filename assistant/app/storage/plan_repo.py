"""SQLite repository for daily_plans, checklist_items, and user pause state (ADR-005)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from app.planner.models import ChecklistItem, DailyPlan
from app.storage.db import open_db
from app.storage.metrics_repo import ensure_user


@dataclass(frozen=True)
class PersistedChecklistItem:
    """Checklist item stored in SQLite with integer row id for compact callback_data."""

    id: int
    user_id: int
    day: date
    title: str
    category: str
    scheduled_time: str | None
    done: bool
    done_at: str | None
    sort_order: int


async def set_user_paused(db_path: Path, *, user_id: int, paused: bool) -> None:
    """Pause or resume automated notifications for a user (/pause, /resume)."""
    await ensure_user(db_path, user_id=user_id)
    now_iso = datetime.now(UTC).isoformat()
    async with open_db(db_path) as conn:
        await conn.execute(
            "UPDATE users SET paused = ?, updated_at = ? WHERE user_id = ?;",
            (1 if paused else 0, now_iso, user_id),
        )
        await conn.commit()


async def upsert_daily_plan(db_path: Path, *, user_id: int, plan: DailyPlan) -> None:
    """Persist or update a user's DailyPlan snapshot for plan.day."""
    await ensure_user(db_path, user_id=user_id)
    now_iso = datetime.now(UTC).isoformat()
    async with open_db(db_path) as conn:
        await conn.execute(
            """
            INSERT INTO daily_plans (
                user_id, date, readiness_score, readiness_level, plan_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, date) DO UPDATE SET
                readiness_score = excluded.readiness_score,
                readiness_level = excluded.readiness_level,
                plan_json = excluded.plan_json,
                created_at = excluded.created_at;
            """,
            (
                user_id,
                plan.day.isoformat(),
                plan.readiness.score,
                plan.readiness.color,
                plan.model_dump_json(),
                now_iso,
            ),
        )
        await conn.commit()


async def get_daily_plan(db_path: Path, *, user_id: int, day: date) -> DailyPlan | None:
    """Load a persisted DailyPlan for user_id and day, if any."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            "SELECT plan_json FROM daily_plans WHERE user_id = ? AND date = ?;",
            (user_id, day.isoformat()),
        ) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None
            return DailyPlan.model_validate_json(str(row["plan_json"]))


async def list_checklist_items(
    db_path: Path,
    *,
    user_id: int,
    day: date,
) -> list[PersistedChecklistItem]:
    """Return all checklist items for user_id on day ordered by sort_order, id."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT id, user_id, date, title, category, scheduled_time, done, done_at, sort_order
            FROM checklist_items
            WHERE user_id = ? AND date = ?
            ORDER BY sort_order ASC, id ASC;
            """,
            (user_id, day.isoformat()),
        ) as cursor:
            rows = await cursor.fetchall()
            return [
                PersistedChecklistItem(
                    id=int(r["id"]),
                    user_id=int(r["user_id"]),
                    day=date.fromisoformat(str(r["date"])),
                    title=str(r["title"]),
                    category=str(r["category"]),
                    scheduled_time=str(r["scheduled_time"])
                    if r["scheduled_time"] is not None
                    else None,
                    done=bool(r["done"]),
                    done_at=str(r["done_at"]) if r["done_at"] is not None else None,
                    sort_order=int(r["sort_order"]),
                )
                for r in rows
            ]


async def sync_checklist_items(
    db_path: Path,
    *,
    user_id: int,
    day: date,
    items: list[ChecklistItem],
) -> list[PersistedChecklistItem]:
    """Synchronize today's checklist items while preserving done state by category/title."""
    await ensure_user(db_path, user_id=user_id)
    existing = await list_checklist_items(db_path, user_id=user_id, day=day)

    done_by_category: dict[str, tuple[bool, str | None]] = {}
    for row in existing:
        if row.done:
            done_by_category[row.category] = (True, row.done_at)

    day_str = day.isoformat()
    async with open_db(db_path) as conn:
        await conn.execute(
            "DELETE FROM checklist_items WHERE user_id = ? AND date = ?;",
            (user_id, day_str),
        )
        for idx, item in enumerate(items):
            prev_done, prev_done_at = done_by_category.get(item.category, (item.done, None))
            due_str = item.due_time.strftime("%H:%M") if item.due_time is not None else None
            await conn.execute(
                """
                INSERT INTO checklist_items (
                    user_id, date, title, category, scheduled_time, done, done_at, sort_order
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    user_id,
                    day_str,
                    item.title,
                    item.category,
                    due_str,
                    1 if prev_done else 0,
                    prev_done_at,
                    idx,
                ),
            )
        await conn.commit()

    return await list_checklist_items(db_path, user_id=user_id, day=day)


async def toggle_checklist_item(
    db_path: Path,
    *,
    user_id: int,
    item_id: int,
) -> PersistedChecklistItem | None:
    """Flip done state of a checklist item scoped to user_id and return the updated record."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT id, user_id, date, title, category, scheduled_time, done, done_at, sort_order
            FROM checklist_items
            WHERE id = ? AND user_id = ?;
            """,
            (item_id, user_id),
        ) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None

        new_done = not bool(row["done"])
        new_done_at = datetime.now(UTC).isoformat() if new_done else None
        await conn.execute(
            "UPDATE checklist_items SET done = ?, done_at = ? WHERE id = ? AND user_id = ?;",
            (1 if new_done else 0, new_done_at, item_id, user_id),
        )
        await conn.commit()

    return PersistedChecklistItem(
        id=int(row["id"]),
        user_id=int(row["user_id"]),
        day=date.fromisoformat(str(row["date"])),
        title=str(row["title"]),
        category=str(row["category"]),
        scheduled_time=str(row["scheduled_time"]) if row["scheduled_time"] is not None else None,
        done=new_done,
        done_at=new_done_at,
        sort_order=int(row["sort_order"]),
    )


async def get_checklist_completion_stats(
    db_path: Path,
    *,
    user_id: int,
    start_date: date,
    end_date: date,
) -> tuple[int, int]:
    """Return (done_count, total_count) across [start_date, end_date]."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT COALESCE(SUM(done), 0) AS done_cnt, COUNT(*) AS total_cnt
            FROM checklist_items
            WHERE user_id = ? AND date >= ? AND date <= ?;
            """,
            (user_id, start_date.isoformat(), end_date.isoformat()),
        ) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return 0, 0
            return int(row["done_cnt"] or 0), int(row["total_cnt"] or 0)


async def save_weekly_review(
    db_path: Path,
    *,
    user_id: int,
    week_start: date,
    week_end: date,
    report_text: str,
    metrics_json: str,
) -> None:
    """Persist a generated weekly review report into SQLite `weekly_reviews`."""
    await ensure_user(db_path, user_id=user_id)
    now_iso = datetime.now(UTC).isoformat()
    async with open_db(db_path) as conn:
        await conn.execute(
            """
            INSERT INTO weekly_reviews (
                user_id, week_start, week_end, report_text, metrics_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, week_start) DO UPDATE SET
                week_end = excluded.week_end,
                report_text = excluded.report_text,
                metrics_json = excluded.metrics_json,
                created_at = excluded.created_at;
            """,
            (
                user_id,
                week_start.isoformat(),
                week_end.isoformat(),
                report_text,
                metrics_json,
                now_iso,
            ),
        )
        await conn.commit()


async def get_latest_weekly_review(
    db_path: Path,
    *,
    user_id: int,
) -> dict[str, str] | None:
    """Fetch the most recent weekly review report for user_id."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT week_start, week_end, report_text, created_at
            FROM weekly_reviews
            WHERE user_id = ?
            ORDER BY week_start DESC
            LIMIT 1;
            """,
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None
            return {
                "week_start": str(row["week_start"]),
                "week_end": str(row["week_end"]),
                "report_text": str(row["report_text"]),
                "created_at": str(row["created_at"]),
            }
