"""Dynamic per-user job scheduler driven by UserProfile (ADR-011)."""

from __future__ import annotations

from typing import Any

import structlog

from app.config import Settings
from app.jobs.garmin_sync import DEFAULT_WAKE_TIME, schedule_garmin_sync_for_user
from app.storage.profile_models import UserProfile
from app.storage.profile_repo import list_all_profiles

logger = structlog.get_logger(__name__)


def reschedule_user_jobs(
    application: Any,
    settings: Settings,
    *,
    user_id: int,
    profile: UserProfile | None,
) -> None:
    """Cancel and re-register all daily jobs for a user from their profile (ADR-011)."""
    wake_time = profile.schedule.wake_time if profile is not None else DEFAULT_WAKE_TIME
    tz = profile.zone_info() if profile is not None else settings.timezone

    schedule_garmin_sync_for_user(
        application,
        user_id,
        wake_time=wake_time,
        tz=tz,
    )
    # Phase 7 will also register morning brief (wake_time + 30m),
    # evening check-in (sleep_time - 90m), and weekly review here.
    logger.info(
        "user_jobs_rescheduled",
        user_id=user_id,
        wake_time=wake_time.strftime("%H:%M"),
        timezone=tz.key,
    )


async def schedule_all_users_jobs(application: Any, settings: Settings) -> None:
    """Load persisted profiles at startup and schedule jobs for all allowed users."""
    profiles = await list_all_profiles(settings.database_path)
    for user_id in sorted(settings.telegram_allowed_user_ids):
        reschedule_user_jobs(
            application,
            settings,
            user_id=user_id,
            profile=profiles.get(user_id),
        )
