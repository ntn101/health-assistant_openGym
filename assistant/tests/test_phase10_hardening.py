"""Unit tests for Phase 10: container healthcheck and 6-hour batched error alerts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.healthcheck import check_health
from app.jobs.alerts import ErrorAlertTracker
from app.storage.migrations import run_migrations


@pytest.mark.asyncio
async def test_healthcheck_passes_on_migrated_db_and_fails_on_missing(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist.db"
    assert check_health(missing) is False

    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    assert check_health(db_path) is True


def test_error_alert_tracker_batches_and_throttles_every_6_hours() -> None:
    tracker = ErrorAlertTracker(cooldown_hours=6, failure_threshold=2)
    t0 = datetime(2026, 12, 14, 6, 0, tzinfo=UTC)

    # First failure below threshold -> no alert
    assert (
        tracker.record_failure(user_id=101, service="Garmin", detail="429", now=t0) is None
    )

    # Second consecutive failure -> triggers alert
    msg1 = tracker.record_failure(
        user_id=101, service="Garmin", detail="429", now=t0 + timedelta(minutes=20)
    )
    assert msg1 is not None
    assert "Garmin" in msg1

    # Third failure within 6 hours -> suppressed
    assert (
        tracker.record_failure(
            user_id=101, service="Garmin", detail="429", now=t0 + timedelta(hours=3)
        )
        is None
    )

    # Failure after 6 hours -> alert allowed again
    msg2 = tracker.record_failure(
        user_id=101, service="Garmin", detail="429", now=t0 + timedelta(hours=7)
    )
    assert msg2 is not None

    # Recovery resets consecutive failures
    tracker.record_success("Garmin")
    assert (
        tracker.record_failure(
            user_id=101, service="Garmin", detail="timeout", now=t0 + timedelta(hours=14)
        )
        is None
    )
