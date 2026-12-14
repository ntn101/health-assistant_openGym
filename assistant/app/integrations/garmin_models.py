"""Normalized Garmin Connect models, pure parsers, and screenshot fallback protocol."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

HrvStatus = Literal["balanced", "unbalanced", "low", "poor", "none"]
MetricsSource = Literal["garmin_api", "screenshot", "manual"]

_VALID_HRV_STATUSES: frozenset[str] = frozenset({"balanced", "unbalanced", "low", "poor", "none"})
_RUNNING_TYPE_KEYS: frozenset[str] = frozenset(
    {
        "running",
        "treadmill_running",
        "trail_running",
        "track_running",
        "street_running",
        "indoor_running",
        "ultra_run",
        "virtual_run",
    }
)


class DailyMetrics(BaseModel):
    """Normalized daily health snapshot (all biometric fields nullable for missing data)."""

    day: date
    sleep_score: int | None = None
    sleep_minutes: int | None = None
    hrv_last_night_ms: float | None = None
    hrv_weekly_avg_ms: float | None = None
    hrv_status: HrvStatus | None = None
    body_battery_morning: int | None = None
    resting_hr: int | None = None
    stress_avg: int | None = None
    steps: int | None = None
    total_kcal: int | None = None
    active_kcal: int | None = None
    vo2max: float | None = None
    source: MetricsSource = "garmin_api"


class RunActivity(BaseModel):
    """Normalized running activity from Garmin Connect."""

    activity_id: str | None = None
    start: datetime
    distance_km: float
    duration_min: float
    avg_hr: int | None = None
    max_hr: int | None = None
    avg_pace_s_per_km: float | None = None
    training_effect_aerobic: float | None = None
    training_effect_anaerobic: float | None = None
    name: str | None = None


class GarminSyncResult(BaseModel):
    """Combined payload returned by a Garmin sync cycle."""

    today_metrics: DailyMetrics
    yesterday_metrics: DailyMetrics
    runs_7d: list[RunActivity] = Field(default_factory=list)
    today_raw: dict[str, Any] = Field(default_factory=dict)
    yesterday_raw: dict[str, Any] = Field(default_factory=dict)
    runs_raw: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def has_overnight_sleep(self) -> bool:
        """Return True if overnight sleep data has synced for today."""
        return (
            self.today_metrics.sleep_minutes is not None
            or self.today_metrics.sleep_score is not None
        )


class GarminScreenshotExtractor(Protocol):
    """Fallback interface for extracting DailyMetrics from Garmin Connect screenshots (ADR-007)."""

    async def extract_daily_metrics(
        self,
        image_bytes: bytes,
        mime_type: str,
        target_day: date,
    ) -> DailyMetrics:
        """Extract DailyMetrics with source='screenshot' from a Garmin Connect screenshot."""
        ...


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_int(
    value: Any,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    if min_value is not None and parsed < min_value:
        return None
    if max_value is not None and parsed > max_value:
        return None
    return parsed


def _as_float(
    value: Any,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    ndigits: int | None = None,
) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if min_value is not None and parsed < min_value:
        return None
    if max_value is not None and parsed > max_value:
        return None
    return round(parsed, ndigits) if ndigits is not None else parsed


def _extract_sleep(sleep_raw: dict[str, Any] | None) -> tuple[int | None, int | None]:
    dto = _as_dict(_as_dict(sleep_raw).get("dailySleepDTO"))
    sleep_seconds = _as_int(dto.get("sleepTimeSeconds"), min_value=60)
    sleep_minutes = sleep_seconds // 60 if sleep_seconds is not None else None

    scores = _as_dict(dto.get("sleepScores"))
    overall = _as_dict(scores.get("overall"))
    sleep_score = _as_int(overall.get("value"), min_value=0, max_value=100)
    return sleep_score, sleep_minutes


def _extract_hrv(
    hrv_raw: dict[str, Any] | None,
) -> tuple[float | None, float | None, HrvStatus | None]:
    summary = _as_dict(_as_dict(hrv_raw).get("hrvSummary"))
    last_night = _as_float(summary.get("lastNightAvg"), min_value=1.0, ndigits=1)
    weekly_avg = _as_float(summary.get("weeklyAvg"), min_value=1.0, ndigits=1)

    raw_status = summary.get("status")
    status: HrvStatus | None = None
    if isinstance(raw_status, str):
        normalized = raw_status.strip().lower()
        if normalized in _VALID_HRV_STATUSES:
            status = normalized  # type: ignore[assignment]
    return last_night, weekly_avg, status


def _extract_body_battery_morning(
    body_battery_raw: list[dict[str, Any]] | dict[str, Any] | None,
    summary_raw: dict[str, Any] | None,
) -> int | None:
    entries: list[dict[str, Any]] = []
    if isinstance(body_battery_raw, list):
        entries = [item for item in body_battery_raw if isinstance(item, dict)]
    elif isinstance(body_battery_raw, dict):
        entries = [body_battery_raw]

    candidates: list[int] = []
    for entry in entries:
        values_array = entry.get("bodyBatteryValuesArray")
        if isinstance(values_array, list):
            for point in values_array:
                if isinstance(point, list) and len(point) >= 2:
                    val = _as_int(point[1], min_value=0, max_value=100)
                    if val is not None:
                        candidates.append(val)
    if candidates:
        return max(candidates)

    summary = _as_dict(summary_raw)
    return _as_int(summary.get("bodyBatteryHighestValue"), min_value=0, max_value=100)


def _extract_resting_hr(
    rhr_raw: dict[str, Any] | None,
    summary_raw: dict[str, Any] | None,
) -> int | None:
    all_metrics = _as_dict(_as_dict(rhr_raw).get("allMetrics"))
    metrics_map = _as_dict(all_metrics.get("metricsMap"))
    rhr_list = metrics_map.get("WELLNESS_RESTING_HEART_RATE")
    if isinstance(rhr_list, list):
        for item in rhr_list:
            val = _as_int(_as_dict(item).get("value"), min_value=25, max_value=150)
            if val is not None:
                return val

    summary = _as_dict(summary_raw)
    return _as_int(summary.get("restingHeartRate"), min_value=25, max_value=150)


def _extract_stress_avg(
    stress_raw: dict[str, Any] | None,
    summary_raw: dict[str, Any] | None,
) -> int | None:
    stress = _as_dict(stress_raw)
    val = _as_int(stress.get("avgStressLevel"), min_value=0, max_value=100)
    if val is not None:
        return val
    summary = _as_dict(summary_raw)
    return _as_int(summary.get("averageStressLevel"), min_value=0, max_value=100)


def _extract_vo2max(
    max_metrics_raw: list[dict[str, Any]] | dict[str, Any] | None,
) -> float | None:
    entries: list[dict[str, Any]] = []
    if isinstance(max_metrics_raw, list):
        entries = [item for item in max_metrics_raw if isinstance(item, dict)]
    elif isinstance(max_metrics_raw, dict):
        entries = [max_metrics_raw]

    for entry in entries:
        generic = _as_dict(entry.get("generic"))
        precise = _as_float(
            generic.get("vo2MaxPreciseValue"),
            min_value=10.0,
            max_value=100.0,
            ndigits=1,
        )
        if precise is not None:
            return precise
        plain = _as_float(generic.get("vo2MaxValue"), min_value=10.0, max_value=100.0, ndigits=1)
        if plain is not None:
            return plain
    return None


def normalize_daily_metrics(
    day: date,
    *,
    summary_raw: dict[str, Any] | None = None,
    sleep_raw: dict[str, Any] | None = None,
    hrv_raw: dict[str, Any] | None = None,
    body_battery_raw: list[dict[str, Any]] | dict[str, Any] | None = None,
    rhr_raw: dict[str, Any] | None = None,
    stress_raw: dict[str, Any] | None = None,
    max_metrics_raw: list[dict[str, Any]] | dict[str, Any] | None = None,
    source: MetricsSource = "garmin_api",
) -> DailyMetrics:
    """Normalize raw Garmin Connect API payloads for a single calendar date."""
    sleep_score, sleep_minutes = _extract_sleep(sleep_raw)
    hrv_last_night, hrv_weekly_avg, hrv_status = _extract_hrv(hrv_raw)
    body_battery_morning = _extract_body_battery_morning(body_battery_raw, summary_raw)
    resting_hr = _extract_resting_hr(rhr_raw, summary_raw)
    stress_avg = _extract_stress_avg(stress_raw, summary_raw)
    summary = _as_dict(summary_raw)
    steps = _as_int(summary.get("totalSteps"), min_value=0)
    active_kcal = _as_int(summary.get("activeKilocalories"), min_value=0)
    total_kcal = _as_int(summary.get("totalKilocalories"), min_value=0)
    if total_kcal is None:
        bmr_kcal = _as_int(summary.get("bmrKilocalories"), min_value=0)
        if bmr_kcal is not None and active_kcal is not None:
            total_kcal = bmr_kcal + active_kcal
    vo2max = _extract_vo2max(max_metrics_raw)

    return DailyMetrics(
        day=day,
        sleep_score=sleep_score,
        sleep_minutes=sleep_minutes,
        hrv_last_night_ms=hrv_last_night,
        hrv_weekly_avg_ms=hrv_weekly_avg,
        hrv_status=hrv_status,
        body_battery_morning=body_battery_morning,
        resting_hr=resting_hr,
        stress_avg=stress_avg,
        steps=steps,
        total_kcal=total_kcal,
        active_kcal=active_kcal,
        vo2max=vo2max,
        source=source,
    )


def _parse_garmin_datetime(raw_value: Any) -> datetime | None:
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None
    text = raw_value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def normalize_run_activities(raw_activities: list[dict[str, Any]] | None) -> list[RunActivity]:
    """Filter and normalize running activities from Garmin Connect raw payloads."""
    if not isinstance(raw_activities, list):
        return []

    runs: list[RunActivity] = []
    for item in raw_activities:
        if not isinstance(item, dict):
            continue
        activity_type = _as_dict(item.get("activityType"))
        type_key = str(activity_type.get("typeKey", "")).strip().lower()
        if type_key and type_key not in _RUNNING_TYPE_KEYS and "run" not in type_key:
            continue

        start = _parse_garmin_datetime(item.get("startTimeLocal") or item.get("startTimeGMT"))
        if start is None:
            continue

        distance_m = _as_float(item.get("distance"), min_value=0.0) or 0.0
        duration_s = _as_float(item.get("duration"), min_value=0.0) or 0.0
        distance_km = round(distance_m / 1000.0, 2)
        duration_min = round(duration_s / 60.0, 1)
        avg_pace_s_per_km = (
            round(duration_s / (distance_m / 1000.0), 1)
            if distance_m > 0.0 and duration_s > 0.0
            else None
        )

        raw_id = item.get("activityId")
        activity_id = str(raw_id) if raw_id is not None else None
        raw_name = item.get("activityName")
        name = str(raw_name).strip() if isinstance(raw_name, str) and raw_name.strip() else None

        runs.append(
            RunActivity(
                activity_id=activity_id,
                name=name,
                start=start,
                distance_km=distance_km,
                duration_min=duration_min,
                avg_hr=_as_int(item.get("averageHR"), min_value=30, max_value=240),
                max_hr=_as_int(item.get("maxHR"), min_value=30, max_value=240),
                avg_pace_s_per_km=avg_pace_s_per_km,
                training_effect_aerobic=_as_float(
                    item.get("aerobicTrainingEffect"), min_value=0.0, max_value=5.0, ndigits=1
                ),
                training_effect_anaerobic=_as_float(
                    item.get("anaerobicTrainingEffect"), min_value=0.0, max_value=5.0, ndigits=1
                ),
            )
        )

    runs.sort(key=lambda r: r.start, reverse=True)
    return runs
