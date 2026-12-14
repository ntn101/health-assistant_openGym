"""Idempotent SQLite schema migrations (ADR-005)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from app.storage.db import open_db

MIGRATION_V1_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    telegram_username TEXT,
    timezone TEXT NOT NULL DEFAULT 'Asia/Ho_Chi_Minh',
    paused INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profiles (
    user_id INTEGER PRIMARY KEY,
    data_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS daily_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    source TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    raw_json TEXT,
    synced_at TEXT NOT NULL,
    UNIQUE (user_id, date, source),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_daily_metrics_user_date
    ON daily_metrics (user_id, date);

CREATE TABLE IF NOT EXISTS daily_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    readiness_score REAL,
    readiness_level TEXT,
    plan_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, date),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_daily_plans_user_date
    ON daily_plans (user_id, date);

CREATE TABLE IF NOT EXISTS checklist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    scheduled_time TEXT,
    done INTEGER NOT NULL DEFAULT 0,
    done_at TEXT,
    sort_order INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_checklist_items_user_date
    ON checklist_items (user_id, date);

CREATE TABLE IF NOT EXISTS meals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    logged_at TEXT NOT NULL,
    description TEXT NOT NULL,
    estimated_kcal INTEGER,
    protein_g REAL,
    notes TEXT,
    raw_json TEXT,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_meals_user_logged_at
    ON meals (user_id, logged_at);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_memories_user_active
    ON memories (user_id, active);

CREATE TABLE IF NOT EXISTS pending_actions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    tool TEXT NOT NULL,
    args_json TEXT NOT NULL,
    preview_text TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_pending_actions_user_status
    ON pending_actions (user_id, status);

CREATE TABLE IF NOT EXISTS llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    model TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    UNIQUE (user_id, date, model),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_llm_usage_user_date
    ON llm_usage (user_id, date);
"""

MIGRATION_V2_SQL = """
CREATE TABLE IF NOT EXISTS run_activities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    garmin_activity_id TEXT NOT NULL,
    activity_date TEXT NOT NULL,
    start_time TEXT NOT NULL,
    data_json TEXT NOT NULL,
    raw_json TEXT,
    synced_at TEXT NOT NULL,
    UNIQUE (user_id, garmin_activity_id),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_run_activities_user_date
    ON run_activities (user_id, activity_date);
"""

MIGRATION_V3_SQL = """
CREATE TABLE IF NOT EXISTS weekly_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    week_start TEXT NOT NULL,
    week_end TEXT NOT NULL,
    report_text TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, week_start),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_weekly_reviews_user_week
    ON weekly_reviews (user_id, week_start);
"""

MIGRATION_V4_SQL = """
CREATE TABLE IF NOT EXISTS body_measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    measured_date TEXT NOT NULL,
    measurements_json TEXT NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, measured_date),
    FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_body_measurements_user_date
    ON body_measurements (user_id, measured_date);
"""

MIGRATIONS: tuple[tuple[int, str], ...] = (
    (1, MIGRATION_V1_SQL),
    (2, MIGRATION_V2_SQL),
    (3, MIGRATION_V3_SQL),
    (4, MIGRATION_V4_SQL),
)
LATEST_SCHEMA_VERSION: int = MIGRATIONS[-1][0]


async def run_migrations(db_path: Path) -> int:
    """Apply all pending SQLite schema migrations and return the current version."""
    async with open_db(db_path) as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_version (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL
            );
            """
        )
        await conn.commit()

        async with conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_version;") as cursor:
            row = await cursor.fetchone()
            current_version = int(row[0]) if row is not None else 0

        for version, sql_script in MIGRATIONS:
            if version <= current_version:
                continue
            await conn.executescript(sql_script)
            await conn.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, ?);",
                (version, datetime.now(UTC).isoformat()),
            )
            await conn.commit()
            current_version = version

        return current_version
