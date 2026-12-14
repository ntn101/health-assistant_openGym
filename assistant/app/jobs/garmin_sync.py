"""Garmin sync coordinator and ADR-011 wake-time retry scheduler."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from telegram.ext import ContextTypes

from app.config import Settings
from app.integrations.garmin import (
    GarminAuthError,
    GarminClient,
    GarminConnectionError,
    GarminRateLimitError,
)
from app.integrations.garmin_models import GarminSyncResult
from app.storage.metrics_repo import (
    ensure_user,
    is_user_paused,
    upsert_daily_metrics,
    upsert_run_activities,
)
from app.storage.profile_repo import get_profile

logger = structlog.get_logger(__name__)

SYNC_COOLDOWN_SECONDS: int = 10 * 60
DEFAULT_WAKE_TIME: time = time(hour=6, minute=0)
GARMIN_RETRY_INTERVAL_SECONDS: int = 20 * 60
GARMIN_MAX_ATTEMPTS: int = 4


@dataclass(frozen=True)
class SyncJobData:
    """Payload passed to JobQueue callbacks for Garmin sync."""

    user_id: int
    attempt: int = 1


class SyncCooldownError(RuntimeError):
    """Raised when a user invokes /sync before the 10-minute cooldown expires."""

    def __init__(self, remaining_seconds: int) -> None:
        super().__init__(f"Sync cooldown active ({remaining_seconds}s remaining)")
        self.remaining_seconds = remaining_seconds


class GarminSyncCoordinator:
    """Coordinates Garmin API syncs, SQLite persistence, and per-user cooldowns."""

    def __init__(
        self,
        *,
        garmin_client: GarminClient,
        db_path: Path,
        cooldown_seconds: int = SYNC_COOLDOWN_SECONDS,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._client = garmin_client
        self._db_path = db_path
        self._cooldown_seconds = cooldown_seconds
        self._now_fn = now_fn or (lambda: datetime.now(UTC))
        self._last_manual_sync: dict[int, datetime] = {}

    def remaining_cooldown_seconds(self, user_id: int) -> int:
        """Return remaining cooldown seconds before the user can trigger /sync again."""
        last = self._last_manual_sync.get(user_id)
        if last is None:
            return 0
        elapsed = (self._now_fn() - last).total_seconds()
        remaining = int(self._cooldown_seconds - elapsed)
        return max(0, remaining)

    async def sync_user(
        self,
        *,
        user_id: int,
        tz: ZoneInfo,
        telegram_username: str | None = None,
        enforce_cooldown: bool = True,
    ) -> GarminSyncResult:
        """Sync Garmin data for a user, persist to SQLite, and return normalized results."""
        if enforce_cooldown:
            remaining = self.remaining_cooldown_seconds(user_id)
            if remaining > 0:
                raise SyncCooldownError(remaining)

        await ensure_user(
            self._db_path,
            user_id=user_id,
            telegram_username=telegram_username,
            timezone=tz.key,
        )

        today_local = self._now_fn().astimezone(tz).date()
        result = await self._client.sync_for_date(today_local)

        await upsert_daily_metrics(
            self._db_path,
            user_id=user_id,
            metrics=result.today_metrics,
            raw_json=result.today_raw,
        )
        await upsert_daily_metrics(
            self._db_path,
            user_id=user_id,
            metrics=result.yesterday_metrics,
            raw_json=result.yesterday_raw,
        )
        await upsert_run_activities(
            self._db_path,
            user_id=user_id,
            runs=result.runs_7d,
            raw_activities=result.runs_raw,
        )

        if enforce_cooldown:
            self._last_manual_sync[user_id] = self._now_fn()

        logger.info(
            "garmin_sync_completed",
            user_id=user_id,
            day=today_local.isoformat(),
            has_overnight_sleep=result.has_overnight_sleep,
            runs_7d_count=len(result.runs_7d),
        )
        return result


async def scheduled_garmin_sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scheduled job (ADR-011): sync at wake_time and retry every 20m (max 4x) until sleep syncs."""
    job = context.job
    if job is None or not isinstance(job.data, SyncJobData):
        return

    data = job.data
    settings: Settings = context.application.bot_data["settings"]
    coordinator: GarminSyncCoordinator = context.application.bot_data["garmin_sync"]

    if await is_user_paused(settings.database_path, data.user_id):
        logger.info("garmin_sync_job_skipped_paused", user_id=data.user_id)
        return

    profile = await get_profile(settings.database_path, user_id=data.user_id)
    user_tz = profile.zone_info() if profile is not None else settings.timezone

    alerts = context.application.bot_data.get("error_alerts")
    error_detail: str | None = None

    try:
        result = await coordinator.sync_user(
            user_id=data.user_id,
            tz=user_tz,
            enforce_cooldown=False,
        )
    except GarminAuthError:
        logger.warning("garmin_sync_job_auth_failed", user_id=data.user_id)
        error_detail = "Phiên đăng nhập Garmin hết hạn (cần chạy lại garmin_login)."
    except GarminRateLimitError:
        logger.warning("garmin_sync_job_rate_limited", user_id=data.user_id)
        error_detail = "Garmin giới hạn tốc độ truy cập (429)."
    except GarminConnectionError as exc:
        logger.warning(
            "garmin_sync_job_connection_failed",
            user_id=data.user_id,
            attempt=data.attempt,
            error=str(exc),
        )
        error_detail = "Không kết nối được Garmin Connect."

    if error_detail is not None:
        if alerts is not None:
            alert_html = alerts.record_failure(
                user_id=data.user_id, service="Garmin", detail=error_detail
            )
            if alert_html is not None:
                try:
                    await context.bot.send_message(
                        chat_id=data.user_id, text=alert_html, parse_mode="HTML"
                    )
                except Exception:
                    pass
        return

    if alerts is not None:
        alerts.record_success("Garmin")

    if result.has_overnight_sleep:
        from app.jobs.daily_jobs import send_sleep_sync_followup

        await send_sleep_sync_followup(
            context,
            user_id=data.user_id,
            today_local=result.today_metrics.day,
        )
    elif data.attempt < GARMIN_MAX_ATTEMPTS:
        job_queue = context.job_queue
        if job_queue is not None:
            next_attempt = data.attempt + 1
            job_queue.run_once(
                scheduled_garmin_sync_job,
                when=GARMIN_RETRY_INTERVAL_SECONDS,
                data=SyncJobData(user_id=data.user_id, attempt=next_attempt),
                name=f"garmin_sync_retry_{data.user_id}_{next_attempt}",
            )
            logger.info(
                "garmin_sync_retry_scheduled",
                user_id=data.user_id,
                next_attempt=next_attempt,
                delay_seconds=GARMIN_RETRY_INTERVAL_SECONDS,
            )


def schedule_garmin_sync_for_user(
    application: Any,
    user_id: int,
    *,
    wake_time: time = DEFAULT_WAKE_TIME,
    tz: ZoneInfo,
) -> None:
    """Register (or replace) the daily Garmin sync job for a single user (ADR-011)."""
    job_queue = getattr(application, "job_queue", None)
    if job_queue is None:
        logger.warning("job_queue_unavailable_skipping_garmin_schedule", user_id=user_id)
        return

    run_time = time(
        hour=wake_time.hour,
        minute=wake_time.minute,
        second=wake_time.second,
        tzinfo=tz,
    )
    job_name = f"garmin_sync_daily_{user_id}"
    for existing in job_queue.get_jobs_by_name(job_name):
        existing.schedule_removal()
    # Also cancel any pending retry jobs from a previous wake_time
    for attempt in range(2, GARMIN_MAX_ATTEMPTS + 1):
        retry_name = f"garmin_sync_retry_{user_id}_{attempt}"
        for existing in job_queue.get_jobs_by_name(retry_name):
            existing.schedule_removal()

    job_queue.run_daily(
        scheduled_garmin_sync_job,
        time=run_time,
        data=SyncJobData(user_id=user_id, attempt=1),
        name=job_name,
    )
    logger.info(
        "garmin_sync_daily_scheduled",
        user_id=user_id,
        wake_time=wake_time.strftime("%H:%M"),
        timezone=tz.key,
    )


def schedule_garmin_sync_jobs(
    application: Any,
    settings: Settings,
    *,
    wake_time: time = DEFAULT_WAKE_TIME,
) -> None:
    """Register daily Garmin sync jobs at wake_time (ADR-011) for all allowed users."""
    for user_id in sorted(settings.telegram_allowed_user_ids):
        schedule_garmin_sync_for_user(
            application,
            user_id,
            wake_time=wake_time,
            tz=settings.timezone,
        )
