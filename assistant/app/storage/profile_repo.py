"""SQLite repository for UserProfile records."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from app.storage.db import open_db
from app.storage.metrics_repo import ensure_user
from app.storage.profile_models import UserProfile


async def upsert_profile(
    db_path: Path,
    *,
    user_id: int,
    profile: UserProfile,
    telegram_username: str | None = None,
) -> None:
    """Persist a UserProfile and keep users.timezone in sync."""
    await ensure_user(
        db_path,
        user_id=user_id,
        telegram_username=telegram_username,
        timezone=profile.timezone,
    )
    now_iso = datetime.now(UTC).isoformat()
    payload = profile.model_dump_json()

    async with open_db(db_path) as conn:
        await conn.execute(
            """
            UPDATE users
            SET timezone = ?, updated_at = ?
            WHERE user_id = ?;
            """,
            (profile.timezone, now_iso, user_id),
        )
        await conn.execute(
            """
            INSERT INTO profiles (user_id, data_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                data_json = excluded.data_json,
                updated_at = excluded.updated_at;
            """,
            (user_id, payload, now_iso),
        )
        await conn.commit()


async def get_profile(db_path: Path, *, user_id: int) -> UserProfile | None:
    """Load a UserProfile for a user, or None if not yet created."""
    async with open_db(db_path) as conn:
        async with conn.execute(
            "SELECT data_json FROM profiles WHERE user_id = ?;",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None
            return UserProfile.model_validate_json(row["data_json"])


async def list_all_profiles(db_path: Path) -> dict[int, UserProfile]:
    """Load all persisted UserProfiles keyed by user_id."""
    async with open_db(db_path) as conn:
        async with conn.execute("SELECT user_id, data_json FROM profiles;") as cursor:
            rows = await cursor.fetchall()
            return {
                int(row["user_id"]): UserProfile.model_validate_json(row["data_json"])
                for row in rows
            }
