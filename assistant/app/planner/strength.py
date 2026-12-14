"""Pure strength support planner for runners (openGym week plan + fallback template)."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.planner.constants import (
    DEFAULT_STRENGTH_DURATION_MIN,
    RED_MOBILITY_DURATION_MIN,
    YELLOW_STRENGTH_RPE_CAP,
)
from app.planner.models import (
    Readiness,
    RunSession,
    StrengthExerciseSlot,
    StrengthSession,
    StrengthTemplate,
)
from app.storage.profile_models import UserProfile

_WEEKDAY_NAME_MAP: dict[str, int] = {
    "mon": 1,
    "monday": 1,
    "tue": 2,
    "tuesday": 2,
    "wed": 3,
    "wednesday": 3,
    "thu": 4,
    "thursday": 4,
    "fri": 5,
    "friday": 5,
    "sat": 6,
    "saturday": 6,
    "sun": 7,
    "sunday": 7,
}


def _extract_opengym_routine_for_day(
    week_plan: dict[str, Any] | None,
    iso_weekday: int,
) -> tuple[str | None, str] | None:
    """Defensively extract (routine_id, routine_name) scheduled for iso_weekday (1=Mon..7=Sun)."""
    if not isinstance(week_plan, dict):
        return None

    candidates: list[Any] = []
    for key in ("days", "plan", "schedule", "routines"):
        val = week_plan.get(key)
        if isinstance(val, list):
            candidates.extend(val)

    for entry in candidates:
        if not isinstance(entry, dict):
            continue
        raw_day = entry.get("weekday") or entry.get("day") or entry.get("day_of_week")
        matched_day: int | None = None
        if isinstance(raw_day, int) and 1 <= raw_day <= 7:
            matched_day = raw_day
        elif isinstance(raw_day, str):
            matched_day = _WEEKDAY_NAME_MAP.get(raw_day.strip().lower())

        if matched_day != iso_weekday:
            continue

        routine_id = entry.get("routine_id") or entry.get("id")
        name = entry.get("name") or entry.get("routine_name") or entry.get("title")
        if name:
            return (str(routine_id) if routine_id is not None else None, str(name))

    return None


def _build_runner_strength_template(profile: UserProfile, *, variant: str) -> StrengthTemplate:
    """Build a runner-support StrengthTemplate (single-leg, posterior chain, calves, core, hips)."""
    equipment = list(profile.equipment) if profile.equipment else ["body weight"]
    if variant == "A":
        slots = [
            StrengthExerciseSlot(
                movement_pattern="Một chân (Split Squat / Lunge)",
                sets=3,
                reps="8–10 mỗi chân",
                rpe="RPE 7–8",
                notes="Giữ gối thẳng hàng mũi chân.",
            ),
            StrengthExerciseSlot(
                movement_pattern="Chuỗi sau (Romanian Deadlift / Hip Hinge)",
                sets=3,
                reps="8–10",
                rpe="RPE 7–8",
                notes="Giữ lưng trung tính, cảm nhận đùi sau và mông.",
            ),
            StrengthExerciseSlot(
                movement_pattern="Bắp chân (Single-leg Calf Raise)",
                sets=3,
                reps="12–15 mỗi chân",
                rpe="RPE 7–8",
                notes="Xuống chậm 2 giây để bảo vệ gân Achilles.",
            ),
            StrengthExerciseSlot(
                movement_pattern="Core & hông (Side Plank + Dead Bug)",
                sets=2,
                reps="30–40 giây / 10 mỗi bên",
                rpe="RPE 6–7",
            ),
        ]
        name = "Sức mạnh bổ trợ chạy bộ A (Chân & Hông)"
    else:
        slots = [
            StrengthExerciseSlot(
                movement_pattern="Một chân (Step-up / Single-leg Glute Bridge)",
                sets=3,
                reps="10 mỗi chân",
                rpe="RPE 7–8",
            ),
            StrengthExerciseSlot(
                movement_pattern="Chuỗi sau (Glute Bridge / Hamstring Curl)",
                sets=3,
                reps="10–12",
                rpe="RPE 7–8",
            ),
            StrengthExerciseSlot(
                movement_pattern="Bắp chân (Bent-knee Calf Raise)",
                sets=3,
                reps="12–15",
                rpe="RPE 7–8",
                notes="Tăng sức bền cơ soleus cho chạy đường dài.",
            ),
            StrengthExerciseSlot(
                movement_pattern="Ổn định hông & thân trên (Clamshell + Push-up/Row)",
                sets=2,
                reps="12–15",
                rpe="RPE 6–7",
            ),
        ]
        name = "Sức mạnh bổ trợ chạy bộ B (Hông & Core)"

    return StrengthTemplate(
        name=name,
        duration_min=DEFAULT_STRENGTH_DURATION_MIN,
        slots=slots,
        equipment_filter=equipment,
        notes="Ưu tiên kỹ thuật gọn, sạch; dừng set nếu form bắt đầu hỏng.",
    )


def plan_strength_for_day(
    profile: UserProfile,
    today_run: RunSession,
    tomorrow_run: RunSession,
    readiness: Readiness,
    week_plan_from_opengym: dict[str, Any] | None,
    today: date,
) -> StrengthSession | None:
    """Plan a strength or mobility session respecting running load and readiness."""
    # Red readiness: mobility only (or complete rest if safety override)
    if readiness.color == "red":
        if readiness.safety_override is not None:
            return None
        return StrengthSession(
            source="mobility",
            title="Giãn cơ & Mobility nhẹ",
            duration_min=RED_MOBILITY_DURATION_MIN,
            notes="Readiness đỏ — chỉ vận động khớp và giãn cơ nhẹ nhàng.",
        )

    # Never place strength the day immediately before a long run or quality session
    if tomorrow_run.session_type == "long" or tomorrow_run.is_quality:
        return None

    # Never load strength on a mandatory rest day
    if today_run.session_type == "rest":
        return None

    iso_dow = today.isoweekday()
    yellow = readiness.color == "yellow"
    rpe_cap = YELLOW_STRENGTH_RPE_CAP if yellow else None
    drop_last = yellow
    yellow_note = " Readiness vàng: giữ RPE ≤ 7 và bỏ set cuối mỗi bài." if yellow else ""

    # 1. Prefer user's scheduled openGym routine if present for today
    opengym_match = _extract_opengym_routine_for_day(week_plan_from_opengym, iso_dow)
    if opengym_match is not None:
        routine_id, routine_name = opengym_match
        return StrengthSession(
            source="opengym",
            title=f"Sức mạnh (openGym): {routine_name}",
            duration_min=DEFAULT_STRENGTH_DURATION_MIN,
            routine_id=routine_id,
            rpe_cap=rpe_cap,
            drop_last_set=drop_last,
            notes=f"Routine lấy từ lịch tuần openGym.{yellow_note}",
        )

    # 2. Default runner support days: Tuesday (2) & Thursday (4) (2 sessions/week)
    if iso_dow not in (2, 4):
        return None

    variant = "A" if iso_dow == 2 else "B"
    template = _build_runner_strength_template(profile, variant=variant)
    return StrengthSession(
        source="template",
        title=template.name,
        duration_min=template.duration_min,
        rpe_cap=rpe_cap,
        drop_last_set=drop_last,
        template=template,
        notes=f"Chưa có routine openGym hôm nay — dùng mẫu bổ trợ chạy bộ.{yellow_note}",
    )
