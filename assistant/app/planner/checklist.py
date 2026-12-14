"""Pure daily checklist generator (max 7 items, sorted by due_time, ADR-003)."""

from __future__ import annotations

from datetime import date, time
from statistics import mean

from app.integrations.garmin_models import DailyMetrics
from app.planner.constants import (
    DEFAULT_SLEEP_TARGET_HOURS,
    DEFAULT_WEIGHT_KG_FALLBACK,
    MAX_CHECKLIST_ITEMS,
    PROTEIN_G_PER_KG_HIGH,
    PROTEIN_G_PER_KG_LOW,
    STEPS_DELTA_OVER_7D_AVG,
    STEPS_TARGET_MAX,
    STEPS_TARGET_MIN,
    WATER_ML_PER_KG,
    WATER_ML_PER_RUN_HOUR,
)
from app.planner.models import (
    ChecklistItem,
    MorningCheckIn,
    Readiness,
    RunSession,
    ScheduledWorkout,
    StrengthSession,
)
from app.storage.profile_models import UserProfile


def _add_minutes(base: time, delta_min: int) -> time:
    total = (base.hour * 60 + base.minute + delta_min) % (24 * 60)
    return time(hour=total // 60, minute=total % 60)


def _bedtime_from_wake(wake_time: time) -> time:
    sleep_min = int(round(DEFAULT_SLEEP_TARGET_HOURS * 60))
    return _add_minutes(wake_time, -sleep_min)


def _compute_steps_target(metrics_history: list[DailyMetrics]) -> int:
    recent_steps = [m.steps for m in metrics_history[-7:] if m.steps is not None and m.steps > 0]
    if not recent_steps:
        return STEPS_TARGET_MIN + 1500  # 7,500 safe default
    raw_target = int(round(mean(recent_steps))) + STEPS_DELTA_OVER_7D_AVG
    # Round to nearest 500 and clamp to [6000, 12000]
    rounded = int(round(raw_target / 500.0) * 500)
    return max(STEPS_TARGET_MIN, min(STEPS_TARGET_MAX, rounded))


def build_daily_checklist(
    profile: UserProfile,
    readiness: Readiness,
    run_session: RunSession,
    strength_session: StrengthSession | None,
    scheduled_workouts: list[ScheduledWorkout],
    metrics_history: list[DailyMetrics],
    today: date,
    check_in: MorningCheckIn | None = None,
) -> list[ChecklistItem]:
    """Build up to 7 actionable daily checklist items ordered chronologically."""
    day_key = today.isoformat()
    items: list[ChecklistItem] = []

    workout_times: dict[str, time | None] = {
        w.workout_kind: w.start_time for w in scheduled_workouts if not w.deferred
    }

    # 1. Morning check-in if not yet completed
    if check_in is None:
        items.append(
            ChecklistItem(
                id=f"{day_key}:checkin",
                title="Check-in sáng (năng lượng, đau mỏi)",
                detail="Đánh giá nhanh 1–5 để điều chỉnh tải tập chính xác hơn.",
                due_time=_add_minutes(profile.schedule.wake_time, 15),
                category="checkin",
            )
        )

    # 2. Run session (if active)
    if run_session.session_type != "rest" and run_session.duration_min > 0:
        km_part = f" (~{run_session.distance_km:.1f} km)" if run_session.distance_km else ""
        items.append(
            ChecklistItem(
                id=f"{day_key}:run",
                title=f"{run_session.title} {run_session.duration_min}'{km_part}",
                detail=run_session.target_hr_zone or run_session.target_rpe,
                due_time=workout_times.get("run"),
                category="run",
            )
        )

    # 3. Strength or mobility session
    if strength_session is not None and strength_session.duration_min > 0:
        is_mob = strength_session.source == "mobility"
        items.append(
            ChecklistItem(
                id=f"{day_key}:{'mobility' if is_mob else 'strength'}",
                title=f"{strength_session.title} ({strength_session.duration_min}')",
                detail=strength_session.notes,
                due_time=workout_times.get("mobility" if is_mob else "strength"),
                category="mobility" if is_mob else "strength",
            )
        )
    elif readiness.safety_override is None:
        # Always include 10-min mobility on non-override days when no mobility already added
        items.append(
            ChecklistItem(
                id=f"{day_key}:mobility",
                title="Giãn cơ & Mobility 10 phút",
                detail="Tập trung cổ chân, hông, bắp chân sau giờ làm hoặc sau chạy.",
                due_time=time(20, 30),
                category="mobility",
            )
        )

    # 4. Hydration (32 ml/kg + 500 ml per run hour)
    weight_kg = profile.weight_kg or DEFAULT_WEIGHT_KG_FALLBACK
    run_hours = run_session.duration_min / 60.0 if run_session.session_type != "rest" else 0.0
    water_ml = int(
        round((weight_kg * WATER_ML_PER_KG + run_hours * WATER_ML_PER_RUN_HOUR) / 100.0) * 100
    )
    items.append(
        ChecklistItem(
            id=f"{day_key}:hydration",
            title=f"Uống đủ ~{water_ml / 1000:.1f} lít nước",
            detail="Chia đều cả ngày, bù thêm điện giải nếu chạy nắng nóng.",
            due_time=time(18, 0),
            category="hydration",
        )
    )

    # 5. Protein suggestion (general range, labeled as suggestion per rule 40-health-safety)
    prot_lo = int(round(weight_kg * PROTEIN_G_PER_KG_LOW))
    prot_hi = int(round(weight_kg * PROTEIN_G_PER_KG_HIGH))
    items.append(
        ChecklistItem(
            id=f"{day_key}:nutrition",
            title=f"Đạm gợi ý: ~{prot_lo}–{prot_hi}g + rau xanh",
            detail="Gợi ý chung cho người tập đều, chia đều 3 bữa chính.",
            due_time=time(19, 30),
            category="nutrition",
        )
    )

    # 6. Steps target (do NOT push steps on rest days or red readiness)
    is_rest_day = run_session.session_type == "rest" and strength_session is None
    if not is_rest_day and readiness.color != "red":
        steps_target = _compute_steps_target(metrics_history)
        items.append(
            ChecklistItem(
                id=f"{day_key}:steps",
                title=f"Mục tiêu bước chân: {steps_target:,} bước",
                detail="Duy trì vận động nhẹ giữa giờ làm việc.",
                due_time=time(21, 0),
                category="steps",
            )
        )

    # 7. Bedtime target (7.5h back-calculated from wake_time)
    bedtime = _bedtime_from_wake(profile.schedule.wake_time)
    items.append(
        ChecklistItem(
            id=f"{day_key}:sleep",
            title=f"Đi ngủ trước {bedtime.strftime('%H:%M')} (mục tiêu 7.5 giờ)",
            detail="Hạn chế màn hình sáng 30 phút trước khi ngủ.",
            due_time=bedtime,
            category="sleep",
        )
    )

    # Enforce hard cap of MAX_CHECKLIST_ITEMS (7) and sort chronologically
    trimmed = items[:MAX_CHECKLIST_ITEMS]
    trimmed.sort(key=lambda item: (item.due_time is None, item.due_time or time(23, 59)))
    return trimmed
