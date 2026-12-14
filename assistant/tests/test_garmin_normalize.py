"""Unit tests for Garmin Connect data normalization (pure functions)."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.integrations.garmin_models import (
    DailyMetrics,
    GarminSyncResult,
    RunActivity,
    normalize_daily_metrics,
    normalize_run_activities,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "garmin"


def _load_fixture(name: str) -> Any:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def test_normalize_daily_metrics_from_full_fixtures() -> None:
    metrics = normalize_daily_metrics(
        day=date(2026, 12, 14),
        summary_raw=_load_fixture("user_summary.json"),
        sleep_raw=_load_fixture("sleep.json"),
        hrv_raw=_load_fixture("hrv.json"),
        body_battery_raw=_load_fixture("body_battery.json"),
        rhr_raw=_load_fixture("rhr.json"),
        stress_raw=_load_fixture("stress.json"),
        max_metrics_raw=_load_fixture("max_metrics.json"),
    )

    assert metrics == DailyMetrics(
        day=date(2026, 12, 14),
        sleep_score=82,
        sleep_minutes=445,
        hrv_last_night_ms=64.0,
        hrv_weekly_avg_ms=61.0,
        hrv_status="balanced",
        body_battery_morning=89,
        resting_hr=51,
        stress_avg=27,
        steps=10452,
        total_kcal=2340,
        active_kcal=620,
        vo2max=49.4,
        source="garmin_api",
    )


def test_normalize_daily_metrics_handles_all_none_without_crashing() -> None:
    metrics = normalize_daily_metrics(day=date(2026, 12, 14))

    assert metrics == DailyMetrics(day=date(2026, 12, 14), source="garmin_api")
    assert metrics.sleep_score is None
    assert metrics.sleep_minutes is None
    assert metrics.hrv_last_night_ms is None
    assert metrics.hrv_status is None
    assert metrics.body_battery_morning is None
    assert metrics.resting_hr is None
    assert metrics.stress_avg is None
    assert metrics.steps is None
    assert metrics.vo2max is None


def test_normalize_daily_metrics_ignores_negative_sentinel_and_unknown_hrv_status() -> None:
    metrics = normalize_daily_metrics(
        day=date(2026, 12, 14),
        summary_raw={
            "totalSteps": -1,
            "restingHeartRate": 54,
            "averageStressLevel": -2,
            "bodyBatteryHighestValue": 77,
        },
        sleep_raw={"dailySleepDTO": {"sleepTimeSeconds": 0, "sleepScores": {}}},
        hrv_raw={"hrvSummary": {"status": "CALIBRATING", "lastNightAvg": None}},
        body_battery_raw=[],
        rhr_raw={},
        stress_raw={"avgStressLevel": -1},
        max_metrics_raw={"generic": {"vo2MaxValue": 48}},
    )

    assert metrics.sleep_score is None
    assert metrics.sleep_minutes is None
    assert metrics.hrv_status is None
    assert metrics.body_battery_morning == 77
    assert metrics.resting_hr == 54
    assert metrics.stress_avg is None
    assert metrics.steps is None
    assert metrics.vo2max == 48.0


def test_normalize_daily_metrics_hrv_status_variants() -> None:
    for raw_status, expected in [
        ("BALANCED", "balanced"),
        ("UNBALANCED", "unbalanced"),
        ("LOW", "low"),
        ("POOR", "poor"),
        ("NONE", "none"),
    ]:
        metrics = normalize_daily_metrics(
            day=date(2026, 12, 14),
            hrv_raw={"hrvSummary": {"status": raw_status}},
        )
        assert metrics.hrv_status == expected


def test_normalize_run_activities_filters_and_computes_pace() -> None:
    runs = normalize_run_activities(_load_fixture("activities_running.json"))

    assert len(runs) == 2
    assert runs[0] == RunActivity(
        activity_id="90000001",
        name="Morning Easy Run",
        start=datetime(2026, 12, 13, 6, 15, 0),
        distance_km=6.2,
        duration_min=37.2,
        avg_hr=146,
        max_hr=162,
        avg_pace_s_per_km=360.0,
        training_effect_aerobic=3.1,
        training_effect_anaerobic=0.2,
    )
    assert runs[1].activity_id == "90000002"
    assert runs[1].distance_km == 5.0
    assert runs[1].duration_min == 25.0
    assert runs[1].avg_pace_s_per_km == 300.0


def test_normalize_run_activities_handles_missing_and_malformed_entries() -> None:
    raw: list[dict[str, Any]] = [
        {"activityType": {"typeKey": "running"}},  # missing startTimeLocal -> skipped
        {
            "activityId": 42,
            "activityType": {"typeKey": "trail_running"},
            "startTimeLocal": "2026-12-10 07:00:00",
            "distance": 0.0,
            "duration": 600.0,
        },
    ]
    runs = normalize_run_activities(raw)

    assert len(runs) == 1
    assert runs[0].activity_id == "42"
    assert runs[0].distance_km == 0.0
    assert runs[0].avg_pace_s_per_km is None
    assert runs[0].avg_hr is None


def test_sync_result_has_overnight_sleep_property() -> None:
    empty_today = DailyMetrics(day=date(2026, 12, 14))
    with_sleep = DailyMetrics(day=date(2026, 12, 14), sleep_minutes=420)
    yesterday = DailyMetrics(day=date(2026, 12, 13), steps=8000)

    res_empty = GarminSyncResult(
        today_metrics=empty_today,
        yesterday_metrics=yesterday,
        runs_7d=[],
    )
    res_sleep = GarminSyncResult(
        today_metrics=with_sleep,
        yesterday_metrics=yesterday,
        runs_7d=[],
    )
    assert res_empty.has_overnight_sleep is False
    assert res_sleep.has_overnight_sleep is True
