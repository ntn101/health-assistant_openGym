"""Top-level pure default_plan() orchestrator (ADR-003, works without Gemini)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.integrations.garmin_models import DailyMetrics, RunActivity
from app.planner.checklist import build_daily_checklist
from app.planner.models import BusyBlock, DailyPlan, MorningCheckIn
from app.planner.readiness import compute_readiness
from app.planner.running import adjust_run_for_readiness, plan_weekly_running
from app.planner.schedule import schedule_day_workouts
from app.planner.strength import plan_strength_for_day
from app.storage.profile_models import UserProfile


def default_plan(
    profile: UserProfile,
    metrics_history: list[DailyMetrics],
    runs_history: list[RunActivity],
    week_plan_from_opengym: dict[str, Any] | None,
    today: date,
    *,
    check_in: MorningCheckIn | None = None,
    busy_blocks: list[BusyBlock] | None = None,
    consecutive_build_weeks: int = 0,
) -> DailyPlan:
    """Build a complete, safe DailyPlan deterministically from profile + Garmin + openGym data."""
    sorted_metrics = sorted(metrics_history, key=lambda m: m.day)
    today_metrics = next((m for m in reversed(sorted_metrics) if m.day == today), None)
    missing_garmin = today_metrics is None or (
        today_metrics.sleep_score is None
        and today_metrics.hrv_last_night_ms is None
        and today_metrics.body_battery_morning is None
        and today_metrics.resting_hr is None
    )

    readiness = compute_readiness(today_metrics, sorted_metrics, check_in)

    weekly_runs = plan_weekly_running(
        profile,
        runs_history,
        today,
        consecutive_build_weeks=consecutive_build_weeks,
    )
    today_idx = today.isoweekday() - 1
    tomorrow = today + timedelta(days=1)
    if tomorrow.isoweekday() == 1:
        next_week_runs = plan_weekly_running(
            profile,
            runs_history,
            tomorrow,
            consecutive_build_weeks=consecutive_build_weeks,
        )
        tomorrow_run = next_week_runs.sessions[0]
    else:
        tomorrow_run = weekly_runs.sessions[tomorrow.isoweekday() - 1]

    planned_run = weekly_runs.sessions[today_idx]
    adjusted_run = adjust_run_for_readiness(planned_run, readiness)

    strength_session = plan_strength_for_day(
        profile,
        today_run=adjusted_run,
        tomorrow_run=tomorrow_run,
        readiness=readiness,
        week_plan_from_opengym=week_plan_from_opengym,
        today=today,
    )

    scheduled_workouts = schedule_day_workouts(
        profile,
        run_session=adjusted_run,
        strength_session=strength_session,
        today=today,
        busy_blocks=busy_blocks,
    )

    checklist = build_daily_checklist(
        profile,
        readiness=readiness,
        run_session=adjusted_run,
        strength_session=strength_session,
        scheduled_workouts=scheduled_workouts,
        metrics_history=sorted_metrics,
        today=today,
        check_in=check_in,
    )

    notes: list[str] = list(weekly_runs.safety_notes)
    if missing_garmin:
        notes.append(
            "Thiếu dữ liệu Garmin sáng nay — kế hoạch dùng mức thận trọng "
            "(gõ /sync sau khi đồng hồ đồng bộ)."
        )

    return DailyPlan(
        day=today,
        readiness=readiness,
        run_session=adjusted_run,
        strength_session=strength_session,
        scheduled_workouts=scheduled_workouts,
        checklist=checklist,
        notes=notes,
        missing_garmin_data=missing_garmin,
    )
