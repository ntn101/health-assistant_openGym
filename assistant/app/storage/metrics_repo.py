"""SQLite repository for Garmin DailyMetrics and RunActivity records."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from app.integrations.garmin_models import DailyMetrics, MetricsSource, RunActivity
from app.storage.db import open_db


async def ensure_user(
    db_path: Path,
    *,
    user_id: int,
    telegram_username: str | None = None,
    timezone: str = "Asia/Ho_Chi_Minh",
) -> None:
    """Ensure a user row exists so foreign keys on health tables succeed."""
    now_iso = datetime.now(UTC).isoformat()
    async with open_db(db_path) as conn:
        await conn.execute(
            """
            INSERT INTO users (user_id, telegram_username, timezone, paused, created_at, updated_at)
            VALUES (?, ?, ?, 0, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                telegram_username = COALESCE(excluded.telegram_username, users.telegram_username),
                updated_at = excluded.updated_at;
            """,
            (user_id, telegram_username, timezone, now_iso, now_iso),
        )
        await conn.commit()


async def is_user_paused(db_path: Path, user_id: int) -> bool:
    """Return True if the user exists and has paused automated notifications."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            "SELECT paused FROM users WHERE user_id = ?;",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return bool(row["paused"]) if row is not None else False


async def upsert_daily_metrics(
    db_path: Path,
    *,
    user_id: int,
    metrics: DailyMetrics,
    raw_json: dict[str, Any] | None = None,
) -> None:
    """Insert or update a DailyMetrics snapshot along with optional raw JSON."""
    now_iso = datetime.now(UTC).isoformat()
    metrics_payload = metrics.model_dump_json()
    raw_payload = json.dumps(raw_json, ensure_ascii=False) if raw_json is not None else None

    async with open_db(db_path) as conn:
        await conn.execute(
            """
            INSERT INTO daily_metrics (user_id, date, source, metrics_json, raw_json, synced_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, date, source) DO UPDATE SET
                metrics_json = excluded.metrics_json,
                raw_json = COALESCE(excluded.raw_json, daily_metrics.raw_json),
                synced_at = excluded.synced_at;
            """,
            (
                user_id,
                metrics.day.isoformat(),
                metrics.source,
                metrics_payload,
                raw_payload,
                now_iso,
            ),
        )
        await conn.commit()


async def get_daily_metrics(
    db_path: Path,
    *,
    user_id: int,
    day: date,
    source: MetricsSource | None = None,
) -> DailyMetrics | None:
    """Fetch a DailyMetrics snapshot for a user and date (latest synced if source omitted)."""
    async with open_db(db_path) as conn:
        if source is not None:
            query = """
                SELECT metrics_json FROM daily_metrics
                WHERE user_id = ? AND date = ? AND source = ?
                LIMIT 1;
            """
            params: tuple[Any, ...] = (user_id, day.isoformat(), source)
        else:
            query = """
                SELECT metrics_json FROM daily_metrics
                WHERE user_id = ? AND date = ?
                ORDER BY synced_at DESC
                LIMIT 1;
            """
            params = (user_id, day.isoformat())

        async with conn.execute(query, params) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None
            return DailyMetrics.model_validate_json(str(row["metrics_json"]))


async def list_daily_metrics(
    db_path: Path,
    *,
    user_id: int,
    start_date: date,
    end_date: date,
) -> list[DailyMetrics]:
    """List DailyMetrics for a user in [start_date, end_date] ordered by date ascending."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT metrics_json FROM daily_metrics
            WHERE user_id = ? AND date >= ? AND date <= ?
            ORDER BY date ASC, synced_at DESC;
            """,
            (user_id, start_date.isoformat(), end_date.isoformat()),
        ) as cursor:
            rows = await cursor.fetchall()
            return [DailyMetrics.model_validate_json(str(row["metrics_json"])) for row in rows]


async def upsert_run_activities(
    db_path: Path,
    *,
    user_id: int,
    runs: list[RunActivity],
    raw_activities: list[dict[str, Any]] | None = None,
) -> int:
    """Upsert normalized running activities into SQLite and return count written."""
    if not runs:
        return 0

    raw_by_id: dict[str, dict[str, Any]] = {}
    if raw_activities:
        for item in raw_activities:
            raw_id = item.get("activityId")
            if raw_id is not None:
                raw_by_id[str(raw_id)] = item

    now_iso = datetime.now(UTC).isoformat()
    written = 0
    async with open_db(db_path) as conn:
        for run in runs:
            activity_key = run.activity_id or f"ts:{run.start.isoformat()}"
            raw_item = raw_by_id.get(activity_key)
            raw_payload = json.dumps(raw_item, ensure_ascii=False) if raw_item is not None else None
            await conn.execute(
                """
                INSERT INTO run_activities (
                    user_id, garmin_activity_id, activity_date, start_time,
                    data_json, raw_json, synced_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, garmin_activity_id) DO UPDATE SET
                    activity_date = excluded.activity_date,
                    start_time = excluded.start_time,
                    data_json = excluded.data_json,
                    raw_json = COALESCE(excluded.raw_json, run_activities.raw_json),
                    synced_at = excluded.synced_at;
                """,
                (
                    user_id,
                    activity_key,
                    run.start.date().isoformat(),
                    run.start.isoformat(),
                    run.model_dump_json(),
                    raw_payload,
                    now_iso,
                ),
            )
            written += 1
        await conn.commit()
    return written


async def list_run_activities(
    db_path: Path,
    *,
    user_id: int,
    start_date: date,
    end_date: date,
) -> list[RunActivity]:
    """List RunActivity records for a user in [start_date, end_date] newest first."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            """
            SELECT data_json FROM run_activities
            WHERE user_id = ? AND activity_date >= ? AND activity_date <= ?
            ORDER BY start_time DESC;
            """,
            (user_id, start_date.isoformat(), end_date.isoformat()),
        ) as cursor:
            rows = await cursor.fetchall()
            return [RunActivity.model_validate_json(str(row["data_json"])) for row in rows]
