"""Pure daily workout scheduler respecting work hours, busy blocks, and sleep (ADR-003)."""

from __future__ import annotations

from datetime import date, time

from app.planner.constants import (
    MIN_SHORTENED_WORKOUT_MIN,
    NO_HIGH_INTENSITY_BEFORE_SLEEP_HOURS,
    WORKOUT_PREP_BUFFER_MIN,
)
from app.planner.models import BusyBlock, RunSession, ScheduledWorkout, StrengthSession, WorkoutKind
from app.storage.profile_models import UserProfile, WorkoutWindow


def _to_min(t: time) -> int:
    return t.hour * 60 + t.minute


def _from_min(total_min: int) -> time:
    clamped = max(0, min(23 * 60 + 59, total_min))
    return time(hour=clamped // 60, minute=clamped % 60)


def _subtract_blocks(
    day_start: int,
    day_end: int,
    blocked: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Return sorted free intervals within [day_start, day_end] after removing blocked spans."""
    if day_end <= day_start:
        return []

    merged: list[tuple[int, int]] = []
    for s, e in sorted(blocked):
        s_clamped = max(day_start, s)
        e_clamped = min(day_end, e)
        if e_clamped <= s_clamped:
            continue
        if merged and s_clamped <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e_clamped))
        else:
            merged.append((s_clamped, e_clamped))

    free: list[tuple[int, int]] = []
    cursor = day_start
    for s, e in merged:
        if s > cursor:
            free.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < day_end:
        free.append((cursor, day_end))
    return free


def _window_priority_score(start_min: int, preferred: WorkoutWindow) -> int:
    if preferred == "morning":
        return 0 if start_min < 11 * 60 else (1 if start_min < 15 * 60 else 2)
    if preferred == "noon":
        return 0 if 11 * 60 <= start_min < 15 * 60 else 1
    if preferred == "evening":
        return 0 if start_min >= 16 * 60 else (1 if start_min < 11 * 60 else 2)
    return 0


def _place_one_workout(
    *,
    kind: WorkoutKind,
    title: str,
    duration_min: int,
    is_high_intensity: bool,
    free_slots: list[tuple[int, int]],
    sleep_min: int,
    preferred: WorkoutWindow,
) -> tuple[ScheduledWorkout, list[tuple[int, int]]]:
    """Find best slot in free_slots; returns ScheduledWorkout and updated free_slots."""
    hard_cutoff = sleep_min - NO_HIGH_INTENSITY_BEFORE_SLEEP_HOURS * 60
    required_total = duration_min + WORKOUT_PREP_BUFFER_MIN

    # Build candidate (slot_idx, effective_start, effective_end) respecting intensity cutoff
    candidates: list[tuple[int, int, int]] = []
    for idx, (s, e) in enumerate(free_slots):
        eff_end = min(e, hard_cutoff) if is_high_intensity else e
        if eff_end > s:
            candidates.append((idx, s, eff_end))

    # 1. Try full duration + prep buffer, ordered by preferred window
    fitting = [c for c in candidates if (c[2] - c[1]) >= required_total]
    if fitting:
        fitting.sort(key=lambda c: (_window_priority_score(c[1], preferred), c[1]))
        slot_idx, start_m, _ = fitting[0]
        end_used = start_m + required_total
        updated = _consume_slot(free_slots, slot_idx, start_m, end_used)
        reason: str | None = None
        if _window_priority_score(start_m, preferred) > 0:
            reason = "Đặt sang khung giờ khác để tránh giờ làm hoặc 3 giờ trước khi ngủ."
        return (
            ScheduledWorkout(
                workout_kind=kind,
                title=title,
                start_time=_from_min(start_m),
                duration_min=duration_min,
                is_high_intensity=is_high_intensity,
                adjusted_reason=reason,
                deferred=False,
            ),
            updated,
        )

    # 2. Try shortened duration (>= MIN_SHORTENED_WORKOUT_MIN + prep buffer)
    min_needed = MIN_SHORTENED_WORKOUT_MIN + WORKOUT_PREP_BUFFER_MIN
    short_fitting = [c for c in candidates if (c[2] - c[1]) >= min_needed]
    if short_fitting:
        short_fitting.sort(key=lambda c: (-(c[2] - c[1]), c[1]))
        slot_idx, start_m, eff_end = short_fitting[0]
        shortened_dur = min(duration_min, eff_end - start_m - WORKOUT_PREP_BUFFER_MIN)
        updated = _consume_slot(
            free_slots, slot_idx, start_m, start_m + shortened_dur + WORKOUT_PREP_BUFFER_MIN
        )
        return (
            ScheduledWorkout(
                workout_kind=kind,
                title=title,
                start_time=_from_min(start_m),
                duration_min=shortened_dur,
                is_high_intensity=is_high_intensity,
                adjusted_reason=(
                    f"Rút ngắn từ {duration_min} xuống {shortened_dur} phút do lịch hôm nay kín."
                ),
                deferred=False,
            ),
            updated,
        )

    # 3. No viable slot -> defer
    return (
        ScheduledWorkout(
            workout_kind=kind,
            title=title,
            start_time=None,
            duration_min=0,
            is_high_intensity=is_high_intensity,
            adjusted_reason="Không đủ khoảng trống ≥ 35 phút hôm nay — đề xuất dời sang ngày khác.",
            deferred=True,
        ),
        free_slots,
    )


def _consume_slot(
    free_slots: list[tuple[int, int]],
    idx: int,
    used_start: int,
    used_end: int,
) -> list[tuple[int, int]]:
    updated: list[tuple[int, int]] = []
    for i, (s, e) in enumerate(free_slots):
        if i != idx:
            updated.append((s, e))
            continue
        if used_start > s:
            updated.append((s, used_start))
        if used_end < e:
            updated.append((used_end, e))
    return updated


def schedule_day_workouts(
    profile: UserProfile,
    run_session: RunSession,
    strength_session: StrengthSession | None,
    today: date,
    busy_blocks: list[BusyBlock] | None = None,
) -> list[ScheduledWorkout]:
    """Place today's run and strength/mobility sessions into available windows."""
    sch = profile.schedule
    wake_min = _to_min(sch.wake_time)
    sleep_min = _to_min(sch.sleep_time)
    if sleep_min <= wake_min:
        sleep_min = 23 * 60  # Fallback for midnight-crossing schedules

    blocked: list[tuple[int, int]] = []
    if today.isoweekday() in sch.work_days:
        blocked.append((_to_min(sch.work_start), _to_min(sch.work_end)))
    if busy_blocks:
        for block in busy_blocks:
            blocked.append((_to_min(block.start), _to_min(block.end)))

    free_slots = _subtract_blocks(wake_min, sleep_min, blocked)
    scheduled: list[ScheduledWorkout] = []

    if run_session.session_type != "rest" and run_session.duration_min > 0:
        item, free_slots = _place_one_workout(
            kind="run",
            title=run_session.title,
            duration_min=run_session.duration_min,
            is_high_intensity=run_session.is_quality,
            free_slots=free_slots,
            sleep_min=sleep_min,
            preferred=sch.preferred_workout_window,
        )
        scheduled.append(item)

    if strength_session is not None and strength_session.duration_min > 0:
        kind: WorkoutKind = "mobility" if strength_session.source == "mobility" else "strength"
        item, free_slots = _place_one_workout(
            kind=kind,
            title=strength_session.title,
            duration_min=strength_session.duration_min,
            is_high_intensity=(kind == "strength"),
            free_slots=free_slots,
            sleep_min=sleep_min,
            preferred=sch.preferred_workout_window,
        )
        scheduled.append(item)

    return scheduled
