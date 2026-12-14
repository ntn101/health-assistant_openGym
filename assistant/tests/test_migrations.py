"""Unit tests for SQLite schema migrations."""

from __future__ import annotations

from pathlib import Path

from app.storage.db import open_db
from app.storage.migrations import LATEST_SCHEMA_VERSION, run_migrations

EXPECTED_DOMAIN_TABLES = frozenset(
    {
        "users",
        "profiles",
        "daily_metrics",
        "daily_plans",
        "checklist_items",
        "meals",
        "memories",
        "pending_actions",
        "llm_usage",
        "run_activities",
        "weekly_reviews",
        "body_measurements",
    }
)


async def test_migrations_create_all_tables_with_user_id(tmp_path: Path) -> None:
    """Migration v1 creates schema_version and all ADR-005 tables containing user_id."""
    db_path = tmp_path / "assistant.db"

    version = await run_migrations(db_path)
    assert version == LATEST_SCHEMA_VERSION

    async with open_db(db_path) as conn:
        async with conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%';"
        ) as cursor:
            tables = {str(row["name"]) for row in await cursor.fetchall()}

        assert "schema_version" in tables
        assert EXPECTED_DOMAIN_TABLES.issubset(tables)

        for table in EXPECTED_DOMAIN_TABLES:
            async with conn.execute(f"PRAGMA table_info({table});") as cursor:
                columns = {str(row["name"]) for row in await cursor.fetchall()}
            assert "user_id" in columns, f"Table {table} is missing user_id column"


async def test_migrations_are_idempotent(tmp_path: Path) -> None:
    """Running run_migrations twice succeeds without error and preserves existing rows."""
    db_path = tmp_path / "nested" / "assistant.db"

    first_version = await run_migrations(db_path)
    assert first_version == LATEST_SCHEMA_VERSION

    async with open_db(db_path) as conn:
        await conn.execute(
            """
            INSERT INTO users (
                user_id, telegram_username, timezone, paused, created_at, updated_at
            )
            VALUES (
                1001, 'runner', 'Asia/Ho_Chi_Minh', 0,
                '2026-12-14T00:00:00Z', '2026-12-14T00:00:00Z'
            );
            """
        )
        await conn.commit()

    second_version = await run_migrations(db_path)
    assert second_version == LATEST_SCHEMA_VERSION

    async with open_db(db_path) as conn:
        async with conn.execute("SELECT COUNT(*) FROM schema_version;") as cursor:
            version_rows = await cursor.fetchone()
        assert version_rows is not None
        assert int(version_rows[0]) == LATEST_SCHEMA_VERSION

        async with conn.execute("SELECT user_id FROM users WHERE user_id = 1001;") as cursor:
            user_row = await cursor.fetchone()
        assert user_row is not None
        assert int(user_row["user_id"]) == 1001
