"""Dynamic per-user job scheduler driven by UserProfile (ADR-011)."""

from __future__ import annotations

from datetime import time
from typing import Any

import structlog

from app.config import Settings
from app.jobs.daily_jobs import (
    UserJobData,
    compute_job_times,
    evening_checkin_job,
    iso_weekday_to_ptb_day,
    morning_brief_job,
    weekly_review_job,
)
from app.jobs.garmin_sync import schedule_garmin_sync_for_user
from app.storage.profile_models import UserProfile
from app.storage.profile_repo import list_all_profiles

logger = structlog.get_logger(__name__)


def _replace_daily_job(
    job_queue: Any,
    *,
    name: str,
    callback: Any,
    run_time: time,
    data: Any,
    days: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6),
) -> None:
    for existing in job_queue.get_jobs_by_name(name):
        existing.schedule_removal()
    job_queue.run_daily(callback, time=run_time, days=days, data=data, name=name)


def reschedule_user_jobs(
    application: Any,
    settings: Settings,
    *,
    user_id: int,
    profile: UserProfile | None,
) -> None:
    """Cancel and re-register all daily & weekly jobs for a user from their profile (ADR-011)."""
    times = compute_job_times(profile)
    tz = profile.zone_info() if profile is not None else settings.timezone

    schedule_garmin_sync_for_user(
        application,
        user_id,
        wake_time=times.garmin_sync,
        tz=tz,
    )

    job_queue = getattr(application, "job_queue", None)
    if job_queue is not None:
        payload = UserJobData(user_id=user_id)
        _replace_daily_job(
            job_queue,
            name=f"morning_brief_{user_id}",
            callback=morning_brief_job,
            run_time=time(times.morning_brief.hour, times.morning_brief.minute, tzinfo=tz),
            data=payload,
        )
        _replace_daily_job(
            job_queue,
            name=f"evening_checkin_{user_id}",
            callback=evening_checkin_job,
            run_time=time(times.evening_checkin.hour, times.evening_checkin.minute, tzinfo=tz),
            data=payload,
        )
        ptb_review_day = iso_weekday_to_ptb_day(times.weekly_review_iso_day)
        _replace_daily_job(
            job_queue,
            name=f"weekly_review_{user_id}",
            callback=weekly_review_job,
            run_time=time(
                times.weekly_review_time.hour, times.weekly_review_time.minute, tzinfo=tz
            ),
            data=payload,
            days=(ptb_review_day,),
        )

    logger.info(
        "user_jobs_rescheduled",
        user_id=user_id,
        garmin_sync=times.garmin_sync.strftime("%H:%M"),
        morning_brief=times.morning_brief.strftime("%H:%M"),
        evening_checkin=times.evening_checkin.strftime("%H:%M"),
        weekly_review_day=times.weekly_review_iso_day,
        weekly_review_time=times.weekly_review_time.strftime("%H:%M"),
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
