"""Pydantic I/O models for the pure training planner (ADR-003)."""

from __future__ import annotations

from datetime import date, time
from typing import Literal

from pydantic import BaseModel, Field

ReadinessColor = Literal["green", "yellow", "red"]
ConfidenceLevel = Literal["high", "low"]
RunSessionType = Literal["rest", "easy", "recovery", "long", "tempo", "intervals", "strides"]
TrainingPhase = Literal["base", "build", "peak", "taper", "deload"]
StrengthSource = Literal["opengym", "template", "mobility"]
WorkoutKind = Literal["run", "strength", "mobility"]
ChecklistCategory = Literal[
    "run", "strength", "mobility", "steps", "hydration", "nutrition", "sleep", "checkin"
]


class MorningCheckIn(BaseModel):
    """Optional subjective morning check-in provided by the user."""

    energy: int | None = Field(default=None, ge=1, le=5)
    soreness: int | None = Field(default=None, ge=1, le=5)  # 1 = fresh, 5 = very sore
    pain_score: int | None = Field(default=None, ge=0, le=10)
    is_sick: bool = False
    red_flag_symptoms: list[str] = Field(default_factory=list)


class Readiness(BaseModel):
    """Computed daily readiness score, traffic-light color, and Vietnamese explanations."""

    score: float = Field(ge=0.0, le=100.0)
    color: ReadinessColor
    confidence: ConfidenceLevel = "high"
    reasons: list[str] = Field(default_factory=list)
    components: dict[str, float] = Field(default_factory=dict)
    safety_override: str | None = None


class RunSession(BaseModel):
    """Single day's running prescription."""

    day_of_week: int = Field(ge=1, le=7)  # 1=Mon .. 7=Sun
    session_type: RunSessionType
    title: str
    distance_km: float | None = Field(default=None, ge=0.0)
    duration_min: int = Field(default=0, ge=0)
    target_hr_zone: str | None = None
    target_rpe: str = "RPE 3–4"
    warmup: str = ""
    cooldown: str = ""
    is_quality: bool = False
    notes: str = ""


class WeeklyRunPlan(BaseModel):
    """7-day running plan obeying all safety caps (<=10% growth, <=30% long run, >=1 rest day)."""

    week_start: date
    target_weekly_km: float = Field(ge=0.0)
    baseline_weekly_km: float = Field(ge=0.0)
    phase: TrainingPhase = "base"
    sessions: list[RunSession] = Field(min_length=7, max_length=7)
    safety_notes: list[str] = Field(default_factory=list)


class StrengthExerciseSlot(BaseModel):
    """Movement pattern slot in a runner-oriented StrengthTemplate."""

    movement_pattern: str
    sets: int = Field(ge=1, le=6)
    reps: str
    rpe: str
    notes: str = ""


class StrengthTemplate(BaseModel):
    """Fallback template when no suitable openGym routine is scheduled."""

    name: str
    duration_min: int = Field(ge=10, le=90)
    slots: list[StrengthExerciseSlot]
    equipment_filter: list[str] = Field(default_factory=list)
    notes: str = ""


class StrengthSession(BaseModel):
    """Strength or mobility session planned for the day."""

    source: StrengthSource
    title: str
    duration_min: int = Field(ge=0)
    routine_id: str | None = None
    rpe_cap: float | None = None
    drop_last_set: bool = False
    template: StrengthTemplate | None = None
    notes: str = ""


class BusyBlock(BaseModel):
    """An unavailable time interval during the day (meetings, appointments)."""

    start: time
    end: time
    label: str = "Bận"


class ScheduledWorkout(BaseModel):
    """A workout placed onto the user's daily timeline."""

    workout_kind: WorkoutKind
    title: str
    start_time: time | None = None
    duration_min: int = Field(ge=0)
    is_high_intensity: bool = False
    adjusted_reason: str | None = None
    deferred: bool = False


class ChecklistItem(BaseModel):
    """Actionable item in the user's daily checklist (max 7 items)."""

    id: str
    title: str
    detail: str = ""
    due_time: time | None = None
    category: ChecklistCategory
    done: bool = False


class DailyPlan(BaseModel):
    """Complete deterministic daily plan usable with or without Gemini (ADR-003)."""

    day: date
    readiness: Readiness
    run_session: RunSession
    strength_session: StrengthSession | None = None
    scheduled_workouts: list[ScheduledWorkout] = Field(default_factory=list)
    checklist: list[ChecklistItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    missing_garmin_data: bool = False
