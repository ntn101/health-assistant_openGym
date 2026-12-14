"""Boundary and safety-override unit tests for app/planner/readiness.py."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.integrations.garmin_models import DailyMetrics
from app.planner.models import MorningCheckIn
from app.planner.readiness import compute_readiness


def _history_with_rhr(base_rhr: int, days: int = 7) -> list[DailyMetrics]:
    today = date(2026, 12, 14)
    return [
        DailyMetrics(
            day=today - timedelta(days=offset),
            resting_hr=base_rhr,
            hrv_last_night_ms=60.0,
            sleep_score=80,
            sleep_minutes=450,
            body_battery_morning=80,
        )
        for offset in range(1, days + 1)
    ]


def test_readiness_green_when_all_metrics_strong() -> None:
    today = DailyMetrics(
        day=date(2026, 12, 14),
        hrv_last_night_ms=62.0,
        hrv_weekly_avg_ms=60.0,
        hrv_status="balanced",
        sleep_score=84,
        sleep_minutes=450,
        resting_hr=50,
        body_battery_morning=88,
    )
    res = compute_readiness(
        today,
        _history_with_rhr(50),
        MorningCheckIn(energy=4, soreness=2),
    )

    assert res.color == "green"
    assert res.score >= 70.0
    assert res.confidence == "high"
    assert res.safety_override is None
    assert len(res.reasons) >= 1


def test_readiness_color_boundary_69_vs_70_and_49_vs_50() -> None:
    # Using sleep_score + body_battery (equal normalized scores) to hit exact boundaries
    m70 = DailyMetrics(
        day=date(2026, 12, 14),
        sleep_score=70,
        sleep_minutes=420,
        body_battery_morning=70,
    )
    m69 = DailyMetrics(
        day=date(2026, 12, 14),
        sleep_score=69,
        sleep_minutes=420,
        body_battery_morning=69,
    )
    m50 = DailyMetrics(
        day=date(2026, 12, 14),
        sleep_score=50,
        sleep_minutes=420,
        body_battery_morning=50,
    )
    m49 = DailyMetrics(
        day=date(2026, 12, 14),
        sleep_score=49,
        sleep_minutes=420,
        body_battery_morning=49,
    )

    assert compute_readiness(m70, []).color == "green"
    assert compute_readiness(m69, []).color == "yellow"
    assert compute_readiness(m50, []).color == "yellow"
    assert compute_readiness(m49, []).color == "red"


def test_sleep_under_6h_penalty_boundary_359_vs_360() -> None:
    m360 = DailyMetrics(
        day=date(2026, 12, 14),
        sleep_score=75,
        sleep_minutes=360,
        body_battery_morning=75,
    )
    m359 = DailyMetrics(
        day=date(2026, 12, 14),
        sleep_score=75,
        sleep_minutes=359,
        body_battery_morning=75,
    )

    r360 = compute_readiness(m360, [])
    r359 = compute_readiness(m359, [])
    assert r360.components["sleep"] == 75.0
    assert r359.components["sleep"] == 65.0


@pytest.mark.parametrize(
    ("today_rhr", "expected_rhr_score", "expected_override"),
    [
        (52, 90.0, None),  # baseline + 2 -> 90
        (53, 60.0, None),  # baseline + 3 -> 60
        (55, 60.0, None),  # baseline + 5 -> 60
        (56, 30.0, None),  # baseline + 6 -> 30
        (59, 30.0, None),  # baseline + 9 -> 30 (not yet +10 override)
        (60, 30.0, "rhr_spike"),  # baseline + 10 -> RED override
    ],
)
def test_rhr_delta_boundaries_and_red_override(
    today_rhr: int,
    expected_rhr_score: float,
    expected_override: str | None,
) -> None:
    today = DailyMetrics(
        day=date(2026, 12, 14),
        resting_hr=today_rhr,
        sleep_score=90,
        sleep_minutes=480,
        body_battery_morning=90,
    )
    res = compute_readiness(today, _history_with_rhr(50))

    assert res.components["rhr"] == expected_rhr_score
    if expected_override is not None:
        assert res.color == "red"
        assert res.safety_override == expected_override
    else:
        assert res.safety_override is None


def test_hrv_drop_tiers_and_low_status() -> None:
    base = _history_with_rhr(50)  # HRV baseline = 60.0
    m_normal = DailyMetrics(
        day=date(2026, 12, 14), hrv_last_night_ms=59.0, body_battery_morning=80
    )
    m_mod = DailyMetrics(
        day=date(2026, 12, 14), hrv_last_night_ms=55.5, body_battery_morning=80
    )  # -7.5%
    m_low = DailyMetrics(
        day=date(2026, 12, 14),
        hrv_last_night_ms=52.0,
        hrv_status="low",
        body_battery_morning=80,
    )

    assert compute_readiness(m_normal, base).components["hrv"] >= 80.0
    assert 50.0 <= compute_readiness(m_mod, base).components["hrv"] <= 70.0
    assert compute_readiness(m_low, base).components["hrv"] <= 40.0


def test_red_overrides_for_sick_pain_and_red_flags() -> None:
    healthy_metrics = DailyMetrics(
        day=date(2026, 12, 14),
        hrv_last_night_ms=65.0,
        hrv_weekly_avg_ms=60.0,
        sleep_score=90,
        sleep_minutes=480,
        resting_hr=50,
        body_battery_morning=95,
    )

    # Sick override
    r_sick = compute_readiness(healthy_metrics, [], MorningCheckIn(is_sick=True))
    assert r_sick.color == "red"
    assert r_sick.safety_override == "illness"

    # Pain boundary: 3/10 is NOT red override, 4/10 IS red override
    r_pain3 = compute_readiness(healthy_metrics, [], MorningCheckIn(pain_score=3))
    r_pain4 = compute_readiness(healthy_metrics, [], MorningCheckIn(pain_score=4))
    assert r_pain3.color == "green"
    assert r_pain4.color == "red"
    assert r_pain4.safety_override == "pain"

    # Medical red-flag symptoms override
    r_flag = compute_readiness(
        healthy_metrics,
        [],
        MorningCheckIn(red_flag_symptoms=["đau ngực"]),
    )
    assert r_flag.color == "red"
    assert r_flag.safety_override == "red_flag"
    assert any("bác sĩ" in reason.lower() for reason in r_flag.reasons)


def test_missing_garmin_data_returns_low_confidence() -> None:
    res_empty = compute_readiness(None, [], None)
    assert res_empty.confidence == "low"
    assert res_empty.color == "yellow"

    res_subj = compute_readiness(None, [], MorningCheckIn(energy=5, soreness=1))
    assert res_subj.confidence == "low"
    assert res_subj.color == "green"
