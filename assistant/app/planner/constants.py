"""Tunable safety caps and starting thresholds for app/planner (ADR-003).

Every threshold is a reasonable starting heuristic documented with its source
from `.agent/skills/training-planner/SKILL.md` and `.agent/rules/40-health-safety.md`.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# 1. Readiness weights & cutoffs (skill: training-planner §1)
# ---------------------------------------------------------------------------
READINESS_WEIGHTS: dict[str, float] = {
    "hrv": 0.30,  # Overnight HRV vs 7d baseline (primary autonomic signal)
    "sleep": 0.25,  # Garmin sleep score + short-sleep penalty
    "rhr": 0.15,  # Resting HR delta vs 7d baseline
    "body_battery": 0.15,  # Garmin morning Body Battery (0–100)
    "subjective": 0.15,  # Morning energy + soreness check-in
}

READINESS_GREEN_MIN: float = 70.0  # >= 70 -> green
READINESS_YELLOW_MIN: float = 50.0  # 50..69 -> yellow; < 50 -> red

READINESS_MIN_COMPONENTS_HIGH_CONF: int = 2  # < 2 signals -> confidence="low"
SLEEP_SHORT_THRESHOLD_MIN: int = 360  # < 6h sleep incurs penalty
SLEEP_SHORT_PENALTY: float = 10.0

# Resting HR delta vs 7-day baseline (bpm)
RHR_DELTA_NORMAL_MAX: float = 2.0  # <= +2 bpm -> 90
RHR_DELTA_MODERATE_MAX: float = 5.0  # +3..+5 bpm -> 60; >= +6 -> 30
RHR_RED_OVERRIDE_DELTA: float = 10.0  # >= +10 bpm -> mandatory RED override (rule 40-health-safety)

# Pain threshold for mandatory RED override (rule 40-health-safety)
PAIN_RED_OVERRIDE_MIN: int = 4  # pain >= 4/10 -> stop training / RED

# HRV relative drop thresholds vs baseline (%)
HRV_DROP_MODERATE_PCT: float = 0.05  # 5–10% below baseline -> 50–70
HRV_DROP_SEVERE_PCT: float = 0.10  # >10% below baseline or low/poor status -> 20–40

# ---------------------------------------------------------------------------
# 2. Running load & safety hard caps (rule 40-health-safety & skill §2)
# ---------------------------------------------------------------------------
MAX_WEEKLY_VOLUME_INCREASE_PCT: float = 0.10  # Hard cap: <= +10% vs 3-week avg
DELOAD_AFTER_BUILD_WEEKS: int = 3  # Trigger deload after 3 consecutive build weeks
DELOAD_VOLUME_FACTOR: float = 0.75  # -25% volume (within -20% to -30% range)
MAX_LONG_RUN_SHARE: float = 0.30  # Hard cap: long run <= 30% of weekly volume
MIN_REST_DAYS_PER_WEEK: int = 1  # Hard cap: at least 1 complete rest day/week

# Taper before target race date (1–2 weeks, -30% to -50% volume)
TAPER_WEEKS_BEFORE_RACE: int = 2
TAPER_VOLUME_FACTOR_WEEK2: float = 0.70  # -30% 2 weeks out
TAPER_VOLUME_FACTOR_WEEK1: float = 0.55  # -45% race week
PEAK_WEEKS_BEFORE_RACE: int = 4  # Weeks 3–4 before race -> peak

# Starting weekly volume when no recent run history exists (safe beginner floor)
DEFAULT_STARTER_WEEKLY_KM: float = 15.0
MIN_WEEKLY_KM: float = 8.0
DEFAULT_EASY_PACE_MIN_PER_KM: float = 6.5  # Conservative pace estimate for duration calc

# Readiness adjustments for running
YELLOW_RUN_DURATION_FACTOR: float = 0.80  # -20% duration when readiness is yellow
RED_WALK_DURATION_MIN: int = 25  # 20–30 min easy walk + mobility when red (non-sick)

# Heart rate zones as % of measured HRmax (never use age formula 220-age)
HR_ZONE_PCT: dict[str, tuple[float, float]] = {
    "Z1": (0.50, 0.60),
    "Z2": (0.60, 0.70),
    "Z3": (0.70, 0.80),
    "Z4": (0.80, 0.90),
    "Z5": (0.90, 1.00),
}

# ---------------------------------------------------------------------------
# 3. Strength training (skill §3)
# ---------------------------------------------------------------------------
DEFAULT_STRENGTH_DURATION_MIN: int = 35  # 30–45 min runner support session
YELLOW_STRENGTH_RPE_CAP: float = 7.0  # Yellow readiness -> RPE <= 7, drop last set
RED_MOBILITY_DURATION_MIN: int = 15

# ---------------------------------------------------------------------------
# 4. Daily scheduling (skill §4)
# ---------------------------------------------------------------------------
WORKOUT_PREP_BUFFER_MIN: int = 15  # Required buffer around a workout slot
NO_HIGH_INTENSITY_BEFORE_SLEEP_HOURS: int = 3  # No hard sessions within 3h of sleep
MIN_SHORTENED_WORKOUT_MIN: int = 20  # Minimum viable shortened session

# ---------------------------------------------------------------------------
# 5. Daily checklist targets (skill §5)
# ---------------------------------------------------------------------------
MAX_CHECKLIST_ITEMS: int = 7
STEPS_DELTA_OVER_7D_AVG: int = 500
STEPS_TARGET_MIN: int = 6000
STEPS_TARGET_MAX: int = 12000
WATER_ML_PER_KG: float = 32.0  # Midpoint of 30–35 ml/kg/day
WATER_ML_PER_RUN_HOUR: float = 500.0
PROTEIN_G_PER_KG_LOW: float = 1.2
PROTEIN_G_PER_KG_HIGH: float = 1.6
DEFAULT_SLEEP_TARGET_HOURS: float = 7.5
DEFAULT_WEIGHT_KG_FALLBACK: float = 65.0
