"""Lightweight container healthcheck for `assistant` (Phase 10)."""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path


def check_health(db_path: Path) -> bool:
    """Return True if the SQLite database exists, is readable, and has applied migrations."""
    if not db_path.exists():
        return False
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
        try:
            row = conn.execute("SELECT MAX(version) FROM schema_version;").fetchone()
            return row is not None and row[0] is not None and int(row[0]) >= 1
        finally:
            conn.close()
    except sqlite3.Error:
        return False


def main() -> int:
    raw_path = os.environ.get("DATABASE_PATH", "/data/assistant.db")
    ok = check_health(Path(raw_path))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
