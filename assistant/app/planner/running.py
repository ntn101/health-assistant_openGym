"""Pure weekly running planner and readiness adjuster with hard safety caps (ADR-003)."""

from __future__ import annotations

from datetime import date, timedelta

from app.integrations.garmin_models import RunActivity
from app.planner.constants import (
    DEFAULT_EASY_PACE_MIN_PER_KM,
    DEFAULT_STARTER_WEEKLY_KM,
    DELOAD_AFTER_BUILD_WEEKS,
    DELOAD_VOLUME_FACTOR,
    HR_ZONE_PCT,
    MAX_LONG_RUN_SHARE,
    MAX_WEEKLY_VOLUME_INCREASE_PCT,
    MIN_REST_DAYS_PER_WEEK,
    MIN_WEEKLY_KM,
    PEAK_WEEKS_BEFORE_RACE,
    RED_WALK_DURATION_MIN,
    TAPER_VOLUME_FACTOR_WEEK1,
    TAPER_VOLUME_FACTOR_WEEK2,
    TAPER_WEEKS_BEFORE_RACE,
    YELLOW_RUN_DURATION_FACTOR,
)
from app.planner.models import (
    Readiness,
    RunSession,
    RunSessionType,
    TrainingPhase,
    WeeklyRunPlan,
)
from app.storage.profile_models import UserProfile


def _week_monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _three_week_baseline_km(runs_history: list[RunActivity], today: date) -> float:
    """Average weekly km over the 3 completed weeks prior to the current week."""
    current_mon = _week_monday(today)
    totals = [0.0, 0.0, 0.0]
    for run in runs_history:
        run_day = run.start.date()
        delta_days = (current_mon - run_day).days
        if 1 <= delta_days <= 21:
            week_idx = (delta_days - 1) // 7
            totals[week_idx] += max(0.0, run.distance_km)

    active_weeks = [km for km in totals if km > 0.0]
    if not active_weeks:
        return 0.0
    return round(sum(totals) / 3.0, 2)


def _format_hr_zone(
    zone_key: str,
    max_hr: int | None,
    custom_zones: dict[str, tuple[int, int]] | None,
) -> str | None:
    if custom_zones and zone_key in custom_zones:
        lo, hi = custom_zones[zone_key]
        return f"{zone_key} ({lo}–{hi} bpm)"
    if max_hr is None:
        return None
    lo_pct, hi_pct = HR_ZONE_PCT[zone_key]
    return f"{zone_key} ({int(round(max_hr * lo_pct))}–{int(round(max_hr * hi_pct))} bpm)"


def _determine_phase_and_target(
    profile: UserProfile,
    baseline_km: float,
    today: date,
    consecutive_build_weeks: int,
) -> tuple[TrainingPhase, float, list[str]]:
    notes: list[str] = []

    if baseline_km <= 0.0:
        return "base", DEFAULT_STARTER_WEEKLY_KM, [
            "Chưa có lịch sử chạy 3 tuần qua — khởi đầu an toàn ở mức nền."
        ]

    # Check race date taper/peak first
    target_date = profile.goal.target_date
    if target_date is not None and profile.goal.primary_goal == "run_distance":
        days_to_race = (target_date - today).days
        if 0 <= days_to_race <= 7:
            target = max(MIN_WEEKLY_KM, round(baseline_km * TAPER_VOLUME_FACTOR_WEEK1, 1))
            notes.append("Tuần thi đấu (Taper): giảm 45% khối lượng để giữ chân tươi.")
            return "taper", target, notes
        if 8 <= days_to_race <= TAPER_WEEKS_BEFORE_RACE * 7:
            target = max(MIN_WEEKLY_KM, round(baseline_km * TAPER_VOLUME_FACTOR_WEEK2, 1))
            notes.append("Giai đoạn Taper trước giải: giảm 30% khối lượng.")
            return "taper", target, notes
        if 15 <= days_to_race <= PEAK_WEEKS_BEFORE_RACE * 7:
            target = round(baseline_km * 1.05, 1)
            notes.append("Giai đoạn Peak trước Taper: giữ chất lượng, tăng nhẹ ≤ 5%.")
            return "peak", target, notes

    if consecutive_build_weeks >= DELOAD_AFTER_BUILD_WEEKS:
        target = max(MIN_WEEKLY_KM, round(baseline_km * DELOAD_VOLUME_FACTOR, 1))
        notes.append("Tuần giảm tải (Deload -25%) sau 3 tuần tăng liên tiếp.")
        return "deload", target, notes

    # Normal build week: hard cap <= +10%
    growth = 0.08 if profile.goal.primary_goal == "run_distance" else 0.05
    capped_growth = min(growth, MAX_WEEKLY_VOLUME_INCREASE_PCT)
    target = round(max(MIN_WEEKLY_KM, baseline_km * (1.0 + capped_growth)), 1)
    return "build", target, notes


def _km_to_minutes(km: float, session_type: RunSessionType) -> int:
    pace = DEFAULT_EASY_PACE_MIN_PER_KM
    if session_type in ("tempo", "intervals"):
        pace = 5.6
    elif session_type == "recovery":
        pace = 7.0
    return max(20, int(round(km * pace)))


def _make_session(
    *,
    dow: int,
    session_type: RunSessionType,
    km: float | None,
    max_hr: int | None,
    custom_zones: dict[str, tuple[int, int]] | None,
) -> RunSession:
    if session_type == "rest":
        return RunSession(
            day_of_week=dow,
            session_type="rest",
            title="Nghỉ hoàn toàn",
            distance_km=0.0,
            duration_min=0,
            target_hr_zone=None,
            target_rpe="Nghỉ ngơi",
            is_quality=False,
            notes="Ngày nghỉ bắt buộc để phục hồi.",
        )

    assert km is not None
    dur = _km_to_minutes(km, session_type)

    if session_type == "long":
        return RunSession(
            day_of_week=dow,
            session_type="long",
            title="Chạy dài (Long Run)",
            distance_km=round(km, 1),
            duration_min=dur,
            target_hr_zone=_format_hr_zone("Z2", max_hr, custom_zones),
            target_rpe="RPE 3–4 (nói chuyện thoải mái)",
            warmup="5 phút đi bộ nhanh + xoay khớp",
            cooldown="5 phút đi bộ + giãn cơ bắp chân, đùi sau",
            is_quality=False,
            notes="Giữ nhịp đều, không chạy quá nhanh nửa đầu.",
        )
    if session_type == "tempo":
        return RunSession(
            day_of_week=dow,
            session_type="tempo",
            title="Chạy Tempo (ngưỡng)",
            distance_km=round(km, 1),
            duration_min=dur,
            target_hr_zone=_format_hr_zone("Z3", max_hr, custom_zones),
            target_rpe="RPE 6–7 (hơi căng, nói câu ngắn)",
            warmup="10 phút chạy nhẹ Z1–Z2 + 3 lần chạy tăng tốc 15 giây",
            cooldown="10 phút chạy thả lỏng Z1 + giãn cơ",
            is_quality=True,
            notes="Chỉ khoảng 20% tổng khối lượng tuần ở cường độ chất lượng.",
        )
    if session_type == "strides":
        return RunSession(
            day_of_week=dow,
            session_type="strides",
            title="Chạy dễ + Strides",
            distance_km=round(km, 1),
            duration_min=dur,
            target_hr_zone=_format_hr_zone("Z2", max_hr, custom_zones),
            target_rpe="RPE 3–4 + 4×20s chạy mượt",
            warmup="5 phút đi bộ nhanh",
            cooldown="5 phút giãn cơ nhẹ",
            is_quality=False,
            notes="Cuối buổi chạy nhẹ, thêm 4 lần chạy mượt 20 giây (nghỉ đi bộ 60 giây).",
        )
    # easy / recovery
    return RunSession(
        day_of_week=dow,
        session_type=session_type,
        title="Chạy dễ (Easy)" if session_type == "easy" else "Chạy hồi phục",
        distance_km=round(km, 1),
        duration_min=dur,
        target_hr_zone=_format_hr_zone(
            "Z2" if session_type == "easy" else "Z1", max_hr, custom_zones
        ),
        target_rpe="RPE 3–4" if session_type == "easy" else "RPE 2–3",
        warmup="5 phút đi bộ nhanh + xoay cổ chân, hông",
        cooldown="5 phút đi bộ thả lỏng + giãn cơ",
        is_quality=False,
        notes="Giữ nhịp tim nhẹ nhàng trong vùng hiếu khí.",
    )


def plan_weekly_running(
    profile: UserProfile,
    runs_history: list[RunActivity],
    today: date,
    *,
    consecutive_build_weeks: int = 0,
    hr_zones: dict[str, tuple[int, int]] | None = None,
) -> WeeklyRunPlan:
    """Generate a 7-day running plan obeying all hard safety caps (ADR-003)."""
    week_start = _week_monday(today)
    baseline_km = _three_week_baseline_km(runs_history, today)
    phase, target_km, safety_notes = _determine_phase_and_target(
        profile, baseline_km, today, consecutive_build_weeks
    )

    # Enforce at least 1 complete rest day per week
    max_run_days = 7 - MIN_REST_DAYS_PER_WEEK
    run_days_count = max(2, min(profile.schedule.sessions_per_week, max_run_days))

    # Fixed, balanced weekly slots (1=Mon .. 7=Sun):
    # Always keep Mon (1) as rest day; Sun (7) as long run; Thu (4) as optional quality
    # (never adjacent to Sun long run or another quality session).
    include_quality = phase in ("build", "peak") and run_days_count >= 3 and target_km >= 18.0
    slot_types: dict[int, RunSessionType] = {d: "rest" for d in range(1, 8)}

    # Assign days by count (Mon=1 is always rest -> guarantees >= 1 rest day)
    day_templates: dict[int, list[tuple[int, RunSessionType]]] = {
        2: [(3, "easy"), (7, "long")],
        3: [(2, "easy"), (4, "tempo" if include_quality else "strides"), (7, "long")],
        4: [
            (2, "easy"),
            (4, "tempo" if include_quality else "strides"),
            (6, "easy"),
            (7, "long"),
        ],
        5: [
            (2, "easy"),
            (3, "recovery"),
            (4, "tempo" if include_quality else "strides"),
            (6, "easy"),
            (7, "long"),
        ],
        6: [
            (2, "easy"),
            (3, "recovery"),
            (4, "tempo" if include_quality else "strides"),
            (5, "recovery"),
            (6, "easy"),
            (7, "long"),
        ],
    }

    chosen = day_templates[run_days_count]
    for dow, stype in chosen:
        slot_types[dow] = stype

    # Allocate weekly km obeying long run <= 30% and ~80/20 easy/quality split
    long_km = round(target_km * min(0.28, MAX_LONG_RUN_SHARE), 1)
    quality_days = [dow for dow, stype in slot_types.items() if stype == "tempo"]
    quality_km = round(target_km * 0.20, 1) if quality_days else 0.0

    other_days = [
        dow
        for dow, stype in slot_types.items()
        if stype not in ("rest", "long", "tempo")
    ]
    remaining_km = max(0.0, target_km - long_km - quality_km)
    per_other_km = round(remaining_km / len(other_days), 1) if other_days else 0.0

    max_hr = profile.max_hr_manual  # Never derive from age formula
    sessions: list[RunSession] = []
    for dow in range(1, 8):
        stype = slot_types[dow]
        if stype == "rest":
            km: float | None = None
        elif stype == "long":
            km = long_km
        elif stype == "tempo":
            km = quality_km
        else:
            km = max(2.5, per_other_km)
        sessions.append(
            _make_session(
                dow=dow,
                session_type=stype,
                km=km,
                max_hr=max_hr,
                custom_zones=hr_zones,
            )
        )

    # Final safety guard: re-verify long run share against actual rounded total
    actual_total = sum(s.distance_km or 0.0 for s in sessions)
    if actual_total > 0:
        for s in sessions:
            if s.session_type == "long" and s.distance_km is not None:
                cap = round(actual_total * MAX_LONG_RUN_SHARE, 1)
                if s.distance_km > cap:
                    s.distance_km = cap
                    s.duration_min = _km_to_minutes(cap, "long")

    return WeeklyRunPlan(
        week_start=week_start,
        target_weekly_km=target_km,
        baseline_weekly_km=baseline_km,
        phase=phase,
        sessions=sessions,
        safety_notes=safety_notes,
    )


def adjust_run_for_readiness(session: RunSession, readiness: Readiness) -> RunSession:
    """Adjust a planned RunSession according to daily Readiness color (rule 40-health-safety)."""
    if readiness.color == "green":
        return session

    if readiness.color == "red":
        # Illness, medical red flag, RHR spike, or pain >= 4/10 -> complete rest
        if readiness.safety_override is not None or session.session_type == "rest":
            return RunSession(
                day_of_week=session.day_of_week,
                session_type="rest",
                title="Nghỉ ngơi hoàn toàn (Readiness đỏ)",
                distance_km=0.0,
                duration_min=0,
                target_hr_zone=None,
                target_rpe="Nghỉ ngơi",
                is_quality=False,
                notes="Ưu tiên hồi phục theo cảnh báo an toàn hôm nay.",
            )
        # Non-override red readiness -> gentle 25 min walk + stretching only
        return RunSession(
            day_of_week=session.day_of_week,
            session_type="recovery",
            title="Đi bộ nhẹ & giãn cơ (Readiness đỏ)",
            distance_km=0.0,
            duration_min=RED_WALK_DURATION_MIN,
            target_hr_zone=None,
            target_rpe="RPE 1–2 (rất nhẹ)",
            warmup="Xoay khớp nhẹ 3 phút",
            cooldown="Giãn cơ toàn thân 10 phút",
            is_quality=False,
            notes="Readiness đỏ — chỉ vận động nhẹ hoặc nghỉ hẳn nếu thấy mệt.",
        )

    # Yellow readiness: convert quality -> easy, cut duration by 20%
    if session.session_type == "rest":
        return session

    reduced_dur = max(20, int(round(session.duration_min * YELLOW_RUN_DURATION_FACTOR)))
    reduced_km = (
        round(session.distance_km * YELLOW_RUN_DURATION_FACTOR, 1)
        if session.distance_km is not None
        else None
    )
    new_type: RunSessionType = "easy" if session.is_quality else session.session_type
    new_title = (
        "Chạy dễ thay buổi chất lượng (Readiness vàng)"
        if session.is_quality
        else f"{session.title} (giảm 20%)"
    )
    return session.model_copy(
        update={
            "session_type": new_type,
            "title": new_title,
            "distance_km": reduced_km,
            "duration_min": reduced_dur,
            "target_rpe": "RPE 3–4 (nhẹ nhàng)",
            "is_quality": False,
            "notes": "Readiness vàng — hạ cường độ và giảm 20% thời lượng để giữ đà an toàn.",
        }
    )
