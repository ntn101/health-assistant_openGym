"""Async wrapper around the synchronous `garminconnect` library (ADR-007)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import structlog
from garminconnect import (
    Garmin,
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from app.integrations.garmin_models import (
    DailyMetrics,
    GarminSyncResult,
    RunActivity,
    normalize_daily_metrics,
    normalize_run_activities,
)

logger = structlog.get_logger(__name__)


class GarminError(RuntimeError):
    """Base error for Garmin Connect operations."""


class GarminAuthError(GarminError):
    """Raised when Garmin tokens are missing, expired, or rejected."""


class GarminRateLimitError(GarminError):
    """Raised when Garmin Connect returns HTTP 429 / 427 rate limiting."""


class GarminConnectionError(GarminError):
    """Raised when Garmin Connect cannot be reached or returns a transient error."""


class GarminClient:
    """Async Garmin Connect client using token-only auth via `asyncio.to_thread`."""

    def __init__(
        self,
        token_dir: Path,
        *,
        sdk_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._token_dir = token_dir
        self._sdk_factory = sdk_factory or Garmin

    @property
    def token_dir(self) -> Path:
        """Return configured Garmin token cache directory."""
        return self._token_dir

    def has_cached_tokens(self) -> bool:
        """Return True if token_dir exists and contains at least one file."""
        if not self._token_dir.is_dir():
            return False
        return any(self._token_dir.iterdir())

    def _authenticate_sync(self) -> Any:
        """Authenticate using cached tokens only (never uses plaintext credentials in runtime)."""
        if not self.has_cached_tokens():
            raise GarminAuthError(
                "Garmin token cache is missing or empty. "
                "Run `python -m app.integrations.garmin_login`."
            )

        sdk = self._sdk_factory()
        try:
            status, _ = sdk.login(tokenstore=str(self._token_dir))
        except GarminConnectTooManyRequestsError as exc:
            raise GarminRateLimitError("Garmin Connect rate limited login (429/427).") from exc
        except (GarminConnectAuthenticationError, FileNotFoundError) as exc:
            raise GarminAuthError(
                "Garmin token expired or rejected. Run `python -m app.integrations.garmin_login`."
            ) from exc
        except GarminConnectConnectionError as exc:
            raise GarminConnectionError(f"Garmin Connect connection failed: {exc}") from exc
        except Exception as exc:
            raise GarminConnectionError(
                f"Unexpected Garmin login error ({type(exc).__name__})."
            ) from exc

        if status == "needs_mfa":
            raise GarminAuthError(
                "Garmin requires interactive 2FA login. "
                "Run `python -m app.integrations.garmin_login`."
            )
        return sdk

    def _safe_endpoint_call(self, sdk: Any, method_name: str, *args: Any) -> Any:
        """Call one Garmin endpoint; propagate auth/429 errors, tolerate partial misses."""
        method = getattr(sdk, method_name)
        try:
            return method(*args)
        except GarminConnectTooManyRequestsError as exc:
            raise GarminRateLimitError(
                f"Garmin Connect rate limited on {method_name} (429)."
            ) from exc
        except GarminConnectAuthenticationError as exc:
            raise GarminAuthError(
                f"Garmin authentication failed on {method_name}."
            ) from exc
        except Exception as exc:
            logger.warning(
                "garmin_endpoint_failed",
                endpoint=method_name,
                error_type=type(exc).__name__,
            )
            return None

    def _fetch_day_sync(self, sdk: Any, day: date) -> tuple[DailyMetrics, dict[str, Any]]:
        cdate = day.isoformat()
        summary_raw = self._safe_endpoint_call(sdk, "get_user_summary", cdate)
        sleep_raw = self._safe_endpoint_call(sdk, "get_sleep_data", cdate)
        hrv_raw = self._safe_endpoint_call(sdk, "get_hrv_data", cdate)
        body_battery_raw = self._safe_endpoint_call(sdk, "get_body_battery", cdate, cdate)
        rhr_raw = self._safe_endpoint_call(sdk, "get_rhr_day", cdate)
        stress_raw = self._safe_endpoint_call(sdk, "get_stress_data", cdate)
        max_metrics_raw = self._safe_endpoint_call(sdk, "get_max_metrics", cdate)

        raw_bundle: dict[str, Any] = {
            "summary": summary_raw,
            "sleep": sleep_raw,
            "hrv": hrv_raw,
            "body_battery": body_battery_raw,
            "rhr": rhr_raw,
            "stress": stress_raw,
            "max_metrics": max_metrics_raw,
        }
        metrics = normalize_daily_metrics(
            day=day,
            summary_raw=summary_raw if isinstance(summary_raw, dict) else None,
            sleep_raw=sleep_raw if isinstance(sleep_raw, dict) else None,
            hrv_raw=hrv_raw if isinstance(hrv_raw, dict) else None,
            body_battery_raw=(
                body_battery_raw if isinstance(body_battery_raw, (list, dict)) else None
            ),
            rhr_raw=rhr_raw if isinstance(rhr_raw, dict) else None,
            stress_raw=stress_raw if isinstance(stress_raw, dict) else None,
            max_metrics_raw=(
                max_metrics_raw if isinstance(max_metrics_raw, (list, dict)) else None
            ),
            source="garmin_api",
        )
        return metrics, raw_bundle

    def _fetch_runs_sync(
        self,
        sdk: Any,
        start_date: date,
        end_date: date,
    ) -> tuple[list[RunActivity], list[dict[str, Any]]]:
        raw = self._safe_endpoint_call(
            sdk,
            "get_activities_by_date",
            start_date.isoformat(),
            end_date.isoformat(),
            "running",
        )
        raw_list = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
        return normalize_run_activities(raw_list), raw_list

    def _sync_for_date_sync(self, today: date) -> GarminSyncResult:
        sdk = self._authenticate_sync()
        yesterday = today - timedelta(days=1)
        runs_start = today - timedelta(days=7)

        today_metrics, today_raw = self._fetch_day_sync(sdk, today)
        yesterday_metrics, yesterday_raw = self._fetch_day_sync(sdk, yesterday)
        runs_7d, runs_raw = self._fetch_runs_sync(sdk, runs_start, today)

        return GarminSyncResult(
            today_metrics=today_metrics,
            yesterday_metrics=yesterday_metrics,
            runs_7d=runs_7d,
            today_raw=today_raw,
            yesterday_raw=yesterday_raw,
            runs_raw=runs_raw,
        )

    async def check_connection(self) -> str:
        """Verify token-only authentication against Garmin Connect."""
        await asyncio.to_thread(self._authenticate_sync)
        return "OK"

    async def fetch_daily_metrics(self, day: date) -> tuple[DailyMetrics, dict[str, Any]]:
        """Fetch and normalize daily metrics for a single calendar date."""

        def _run() -> tuple[DailyMetrics, dict[str, Any]]:
            sdk = self._authenticate_sync()
            return self._fetch_day_sync(sdk, day)

        return await asyncio.to_thread(_run)

    async def fetch_runs(
        self,
        start_date: date,
        end_date: date,
    ) -> tuple[list[RunActivity], list[dict[str, Any]]]:
        """Fetch and normalize running activities in [start_date, end_date]."""

        def _run() -> tuple[list[RunActivity], list[dict[str, Any]]]:
            sdk = self._authenticate_sync()
            return self._fetch_runs_sync(sdk, start_date, end_date)

        return await asyncio.to_thread(_run)

    async def sync_for_date(self, today: date) -> GarminSyncResult:
        """Sync today's overnight metrics, yesterday's full-day metrics, and 7-day runs."""
        return await asyncio.to_thread(self._sync_for_date_sync, today)
