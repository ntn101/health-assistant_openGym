"""Unit tests for app/planner/strength.py and app/planner/schedule.py."""

from __future__ import annotations

from datetime import date, time

from app.planner.models import BusyBlock, Readiness, RunSession, StrengthSession
from app.planner.schedule import schedule_day_workouts
from app.planner.strength import plan_strength_for_day
from app.storage.profile_models import ScheduleProfile, UserProfile


def _easy_run(dow: int = 2) -> RunSession:
    return RunSession(
        day_of_week=dow,
        session_type="easy",
        title="Chạy dễ",
        distance_km=5.0,
        duration_min=35,
        is_quality=False,
    )


def _long_run(dow: int = 7) -> RunSession:
    return RunSession(
        day_of_week=dow,
        session_type="long",
        title="Chạy dài",
        distance_km=12.0,
        duration_min=75,
        is_quality=False,
    )


def _quality_run(dow: int = 4) -> RunSession:
    return RunSession(
        day_of_week=dow,
        session_type="tempo",
        title="Chạy Tempo",
        distance_km=6.0,
        duration_min=35,
        is_quality=True,
    )


def test_strength_uses_opengym_week_plan_when_scheduled_today() -> None:
    profile = UserProfile(equipment=["body weight", "dumbbell"])
    green = Readiness(score=82.0, color="green")
    week_plan = {
        "days": [
            {"weekday": 2, "routine_id": "rt_lower", "name": "Lower Body Strength"},
        ]
    }
    # 2026-12-15 is Tuesday (ISO weekday 2)
    session = plan_strength_for_day(
        profile,
        today_run=_easy_run(2),
        tomorrow_run=_easy_run(3),
        readiness=green,
        week_plan_from_opengym=week_plan,
        today=date(2026, 12, 15),
    )

    assert session is not None
    assert session.source == "opengym"
    assert session.routine_id == "rt_lower"
    assert "Lower Body Strength" in session.title


def test_strength_skips_day_before_long_run_or_quality() -> None:
    profile = UserProfile(equipment=["body weight", "dumbbell"])
    green = Readiness(score=85.0, color="green")

    before_long = plan_strength_for_day(
        profile,
        today_run=_easy_run(6),
        tomorrow_run=_long_run(7),
        readiness=green,
        week_plan_from_opengym=None,
        today=date(2026, 12, 19),  # Saturday
    )
    assert before_long is None

    before_quality = plan_strength_for_day(
        profile,
        today_run=_easy_run(3),
        tomorrow_run=_quality_run(4),
        readiness=green,
        week_plan_from_opengym=None,
        today=date(2026, 12, 16),  # Wednesday
    )
    assert before_quality is None


def test_strength_fallback_template_respects_yellow_and_red_readiness() -> None:
    profile = UserProfile(equipment=["body weight", "dumbbell"])
    yellow = Readiness(score=60.0, color="yellow")
    s_yellow = plan_strength_for_day(
        profile,
        today_run=_easy_run(2),
        tomorrow_run=_easy_run(3),
        readiness=yellow,
        week_plan_from_opengym=None,
        today=date(2026, 12, 15),
    )
    assert s_yellow is not None
    assert s_yellow.source == "template"
    assert s_yellow.rpe_cap == 7.0
    assert s_yellow.drop_last_set is True
    assert s_yellow.template is not None
    assert s_yellow.template.equipment_filter == ["body weight", "dumbbell"]

    red = Readiness(score=35.0, color="red")
    s_red = plan_strength_for_day(
        profile,
        today_run=_easy_run(2),
        tomorrow_run=_easy_run(3),
        readiness=red,
        week_plan_from_opengym=None,
        today=date(2026, 12, 15),
    )
    assert s_red is not None
    assert s_red.source == "mobility"

    red_sick = Readiness(score=20.0, color="red", safety_override="illness")
    assert (
        plan_strength_for_day(
            profile,
            today_run=_easy_run(2),
            tomorrow_run=_easy_run(3),
            readiness=red_sick,
            week_plan_from_opengym=None,
            today=date(2026, 12, 15),
        )
        is None
    )


def test_schedule_respects_work_hours_and_morning_preference() -> None:
    profile = UserProfile(
        schedule=ScheduleProfile(
            work_days=[1, 2, 3, 4, 5],
            work_start=time(8, 30),
            work_end=time(17, 30),
            wake_time=time(6, 0),
            sleep_time=time(23, 0),
            preferred_workout_window="morning",
        )
    )
    scheduled = schedule_day_workouts(
        profile,
        run_session=_easy_run(2),
        strength_session=None,
        today=date(2026, 12, 15),  # Tuesday
    )
    assert len(scheduled) == 1
    slot = scheduled[0]
    assert slot.start_time is not None
    assert time(6, 0) <= slot.start_time <= time(7, 40)
    assert slot.deferred is False


def test_schedule_avoids_high_intensity_within_3h_of_sleep() -> None:
    profile = UserProfile(
        schedule=ScheduleProfile(
            work_days=[1, 2, 3, 4, 5],
            work_start=time(8, 0),
            work_end=time(20, 0),  # leaves only 20:00-23:00 evening (within 3h of 23:00 sleep!)
            wake_time=time(6, 0),
            sleep_time=time(23, 0),
            preferred_workout_window="evening",
        )
    )
    scheduled = schedule_day_workouts(
        profile,
        run_session=_quality_run(2),
        strength_session=None,
        today=date(2026, 12, 15),
    )
    assert len(scheduled) == 1
    slot = scheduled[0]
    # Should move out of late evening into morning before work (06:00-08:00)
    assert slot.start_time is not None
    assert slot.start_time < time(8, 0)


def test_schedule_shortens_or_defers_when_day_packed() -> None:
    profile = UserProfile(
        schedule=ScheduleProfile(
            work_days=[1, 2, 3, 4, 5],
            work_start=time(6, 40),
            work_end=time(22, 30),
            wake_time=time(6, 0),
            sleep_time=time(23, 0),
            preferred_workout_window="morning",
        )
    )
    # Only 40 minutes between 06:00 and 06:40 -> with 15 min prep, fits 25 min shortened
    scheduled = schedule_day_workouts(
        profile,
        run_session=_easy_run(2),  # wants 35 min
        strength_session=StrengthSession(
            source="template",
            title="Sức mạnh",
            duration_min=35,
        ),
        today=date(2026, 12, 15),
        busy_blocks=[BusyBlock(start=time(22, 30), end=time(23, 0), label="Ngủ")],
    )
    assert len(scheduled) == 2
    assert scheduled[0].duration_min >= 20
    assert scheduled[0].adjusted_reason is not None
    assert scheduled[1].deferred is True
