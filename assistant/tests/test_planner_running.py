"""Safety-invariant and readiness-adjustment tests for app/planner/running.py."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app.integrations.garmin_models import RunActivity
from app.planner.models import Readiness
from app.planner.running import adjust_run_for_readiness, plan_weekly_running
from app.storage.profile_models import GoalProfile, ScheduleProfile, UserProfile


def _make_runs(
    weekly_km: float,
    weeks: int = 3,
    today: date = date(2026, 12, 14),
) -> list[RunActivity]:
    """Generate uniform historical runs over the past `weeks` weeks."""
    runs: list[RunActivity] = []
    # 3 runs per week
    per_run = round(weekly_km / 3.0, 2)
    for w in range(1, weeks + 1):
        week_monday = today - timedelta(days=today.weekday() + 7 * w)
        for day_offset in (1, 3, 5):
            run_day = week_monday + timedelta(days=day_offset)
            runs.append(
                RunActivity(
                    activity_id=f"r-{w}-{day_offset}",
                    start=datetime(run_day.year, run_day.month, run_day.day, 6, 30),
                    distance_km=per_run,
                    duration_min=per_run * 6.0,
                    avg_hr=145,
                )
            )
    return runs


@pytest.mark.parametrize(
    ("weekly_km", "sessions_per_week", "consecutive_build"),
    [
        (0.0, 3, 0),
        (15.0, 3, 0),
        (25.0, 4, 1),
        (35.0, 5, 2),
        (45.0, 6, 3),  # deload week
        (60.0, 7, 0),  # even if user asks 7, must enforce >= 1 rest day
    ],
)
def test_weekly_plan_never_violates_safety_invariants(
    weekly_km: float,
    sessions_per_week: int,
    consecutive_build: int,
) -> None:
    today = date(2026, 12, 14)
    profile = UserProfile(
        max_hr_manual=190,
        goal=GoalProfile(primary_goal="run_distance"),
        schedule=ScheduleProfile(sessions_per_week=sessions_per_week),
    )
    runs = _make_runs(weekly_km, weeks=3, today=today) if weekly_km > 0 else []

    plan = plan_weekly_running(
        profile,
        runs,
        today,
        consecutive_build_weeks=consecutive_build,
    )

    assert len(plan.sessions) == 7

    # 1. At least 1 complete rest day
    rest_days = [s for s in plan.sessions if s.session_type == "rest"]
    assert len(rest_days) >= 1

    # 2. No 2 consecutive quality sessions
    for idx in range(6):
        assert not (plan.sessions[idx].is_quality and plan.sessions[idx + 1].is_quality)

    # 3. Weekly volume increase <= 10% (when baseline > 0)
    if plan.baseline_weekly_km > 0:
        assert plan.target_weekly_km <= plan.baseline_weekly_km * 1.10 + 0.05

    # 4. Deload reduces volume by 20–30%
    if consecutive_build >= 3 and plan.baseline_weekly_km > 0:
        assert plan.phase == "deload"
        assert plan.target_weekly_km <= plan.baseline_weekly_km * 0.80 + 0.05

    # 5. Long run <= 30% of weekly total
    total_km = sum(s.distance_km or 0.0 for s in plan.sessions)
    long_runs = [s for s in plan.sessions if s.session_type == "long"]
    for lr in long_runs:
        assert lr.distance_km is not None
        assert lr.distance_km <= total_km * 0.30 + 0.15


def test_taper_phase_reduces_volume_before_race_date() -> None:
    today = date(2026, 12, 14)
    profile = UserProfile(
        goal=GoalProfile(
            primary_goal="run_distance",
            target_description="10K Race",
            target_date=today + timedelta(days=6),  # race week
        ),
        schedule=ScheduleProfile(sessions_per_week=4),
    )
    runs = _make_runs(30.0, weeks=3, today=today)

    plan = plan_weekly_running(profile, runs, today)
    assert plan.phase == "taper"
    assert plan.target_weekly_km <= 30.0 * 0.70 + 0.05


def test_no_measured_hrmax_uses_rpe_not_age_formula() -> None:
    today = date(2026, 12, 14)
    profile = UserProfile(
        birth_year=1990,  # should NOT compute 220-age
        max_hr_manual=None,
        schedule=ScheduleProfile(sessions_per_week=4),
    )
    plan = plan_weekly_running(profile, [], today)
    active = [s for s in plan.sessions if s.session_type != "rest"]
    assert all(s.target_hr_zone is None for s in active)
    assert all("RPE" in s.target_rpe for s in active)


def test_measured_hrmax_populates_hr_zone_bpm() -> None:
    today = date(2026, 12, 14)
    profile = UserProfile(max_hr_manual=190, schedule=ScheduleProfile(sessions_per_week=4))
    plan = plan_weekly_running(profile, _make_runs(25.0, today=today), today)
    easy_runs = [s for s in plan.sessions if s.session_type == "easy"]
    assert easy_runs
    assert easy_runs[0].target_hr_zone is not None
    assert "Z2" in easy_runs[0].target_hr_zone
    assert "bpm" in easy_runs[0].target_hr_zone


def test_adjust_run_for_yellow_and_red_readiness() -> None:
    today = date(2026, 12, 14)
    profile = UserProfile(max_hr_manual=190, schedule=ScheduleProfile(sessions_per_week=5))
    plan = plan_weekly_running(profile, _make_runs(30.0, today=today), today)
    quality = next(s for s in plan.sessions if s.is_quality)

    yellow = Readiness(score=60.0, color="yellow", reasons=["HRV hơi thấp"])
    adj_yellow = adjust_run_for_readiness(quality, yellow)
    assert adj_yellow.session_type == "easy"
    assert adj_yellow.is_quality is False
    assert adj_yellow.duration_min <= quality.duration_min

    red = Readiness(score=35.0, color="red", reasons=["Ngủ ít"])
    adj_red = adjust_run_for_readiness(quality, red)
    assert adj_red.session_type == "recovery"
    assert adj_red.is_quality is False
    assert adj_red.duration_min <= 30

    red_sick = Readiness(
        score=20.0,
        color="red",
        safety_override="illness",
        reasons=["Đang ốm"],
    )
    adj_sick = adjust_run_for_readiness(quality, red_sick)
    assert adj_sick.session_type == "rest"
    assert adj_sick.duration_min == 0
