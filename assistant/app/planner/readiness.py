"""Pure readiness calculator from Garmin DailyMetrics and morning check-in (ADR-003)."""

from __future__ import annotations

from statistics import mean

from app.integrations.garmin_models import DailyMetrics
from app.planner.constants import (
    HRV_DROP_MODERATE_PCT,
    HRV_DROP_SEVERE_PCT,
    PAIN_RED_OVERRIDE_MIN,
    READINESS_GREEN_MIN,
    READINESS_MIN_COMPONENTS_HIGH_CONF,
    READINESS_WEIGHTS,
    READINESS_YELLOW_MIN,
    RHR_DELTA_MODERATE_MAX,
    RHR_DELTA_NORMAL_MAX,
    RHR_RED_OVERRIDE_DELTA,
    SLEEP_SHORT_PENALTY,
    SLEEP_SHORT_THRESHOLD_MIN,
)
from app.planner.models import ConfidenceLevel, MorningCheckIn, Readiness, ReadinessColor


def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


def _classify_color(score: float) -> ReadinessColor:
    if score >= READINESS_GREEN_MIN:
        return "green"
    if score >= READINESS_YELLOW_MIN:
        return "yellow"
    return "red"


def _score_hrv(
    today: DailyMetrics,
    history: list[DailyMetrics],
) -> tuple[float | None, str | None]:
    if today.hrv_last_night_ms is None and today.hrv_status in (None, "none"):
        return None, None

    if today.hrv_status in ("low", "poor"):
        return 30.0, f"HRV trạng thái {today.hrv_status}"

    if today.hrv_last_night_ms is None:
        return None, None

    baseline = today.hrv_weekly_avg_ms
    if baseline is None:
        hist_vals = [m.hrv_last_night_ms for m in history[-7:] if m.hrv_last_night_ms is not None]
        baseline = mean(hist_vals) if hist_vals else None

    if baseline is None or baseline <= 0:
        return 80.0, f"HRV đêm qua {today.hrv_last_night_ms:.0f} ms (chưa đủ dữ liệu nền)"

    drop_pct = (baseline - today.hrv_last_night_ms) / baseline
    if drop_pct <= HRV_DROP_MODERATE_PCT:
        # Within or above baseline -> 80..100
        bonus = _clamp((today.hrv_last_night_ms / baseline - 0.95) * 100.0, 0.0, 20.0)
        return round(80.0 + bonus, 1), (
            f"HRV ổn định ({today.hrv_last_night_ms:.0f} ms so với nền {baseline:.0f} ms)"
        )
    if drop_pct <= HRV_DROP_SEVERE_PCT:
        # 5–10% below baseline -> 50..70
        frac = (drop_pct - HRV_DROP_MODERATE_PCT) / (HRV_DROP_SEVERE_PCT - HRV_DROP_MODERATE_PCT)
        score = round(70.0 - frac * 20.0, 1)
        return score, (
            f"HRV thấp hơn nền {drop_pct * 100:.0f}% "
            f"({today.hrv_last_night_ms:.0f}/{baseline:.0f} ms)"
        )
    # >10% below baseline -> 20..40
    extra = _clamp((drop_pct - HRV_DROP_SEVERE_PCT) / 0.15, 0.0, 1.0)
    score = round(40.0 - extra * 20.0, 1)
    return score, (
        f"HRV giảm sâu {drop_pct * 100:.0f}% so với nền "
        f"({today.hrv_last_night_ms:.0f}/{baseline:.0f} ms)"
    )


def _score_sleep(today: DailyMetrics) -> tuple[float | None, str | None]:
    if today.sleep_score is None:
        return None, None
    score = float(today.sleep_score)
    reason = f"Giấc ngủ {today.sleep_score}/100"
    if today.sleep_minutes is not None and today.sleep_minutes < SLEEP_SHORT_THRESHOLD_MIN:
        score = _clamp(score - SLEEP_SHORT_PENALTY)
        hours = today.sleep_minutes / 60.0
        reason = f"Ngủ ít ({hours:.1f} giờ, điểm {today.sleep_score}/100)"
    return round(score, 1), reason


def _score_rhr(
    today: DailyMetrics,
    history: list[DailyMetrics],
) -> tuple[float | None, str | None, bool]:
    if today.resting_hr is None:
        return None, None, False

    hist_vals = [m.resting_hr for m in history[-7:] if m.resting_hr is not None]
    if not hist_vals:
        return 80.0, f"Nhịp tim nghỉ {today.resting_hr} bpm (chưa đủ nền 7 ngày)", False

    baseline = mean(hist_vals)
    delta = today.resting_hr - baseline
    is_spike = delta >= RHR_RED_OVERRIDE_DELTA

    if delta <= RHR_DELTA_NORMAL_MAX:
        return 90.0, f"Nhịp tim nghỉ ổn định ({today.resting_hr} bpm)", False
    if delta <= RHR_DELTA_MODERATE_MAX:
        return 60.0, f"Nhịp tim nghỉ hơi cao (+{delta:.0f} bpm so với nền)", False
    return (
        30.0,
        f"Nhịp tim nghỉ tăng cao (+{delta:.0f} bpm so với nền {baseline:.0f})",
        is_spike,
    )


def _score_subjective(check_in: MorningCheckIn | None) -> tuple[float | None, str | None]:
    if check_in is None or (check_in.energy is None and check_in.soreness is None):
        return None, None
    energy = check_in.energy if check_in.energy is not None else 3
    soreness = check_in.soreness if check_in.soreness is not None else 3
    # (energy + (6 - soreness)) is in [2, 10] -> scale linearly to [0, 100]
    raw = energy + (6 - soreness)
    score = round(((raw - 2.0) / 8.0) * 100.0, 1)
    return _clamp(score), f"Cảm nhận sáng: năng lượng {energy}/5, đau mỏi {soreness}/5"


def compute_readiness(
    today_metrics: DailyMetrics | None,
    history_metrics: list[DailyMetrics],
    check_in: MorningCheckIn | None = None,
) -> Readiness:
    """Compute daily Readiness(score, color, reasons) using weighted available signals."""
    prior_history = [
        m for m in history_metrics if today_metrics is None or m.day < today_metrics.day
    ]

    components: dict[str, float] = {}
    reasons: list[str] = []
    rhr_spike = False

    if today_metrics is not None:
        hrv_score, hrv_reason = _score_hrv(today_metrics, prior_history)
        if hrv_score is not None:
            components["hrv"] = hrv_score
            if hrv_reason:
                reasons.append(hrv_reason)

        sleep_score, sleep_reason = _score_sleep(today_metrics)
        if sleep_score is not None:
            components["sleep"] = sleep_score
            if sleep_reason:
                reasons.append(sleep_reason)

        rhr_score, rhr_reason, rhr_spike = _score_rhr(today_metrics, prior_history)
        if rhr_score is not None:
            components["rhr"] = rhr_score
            if rhr_reason:
                reasons.append(rhr_reason)

        if today_metrics.body_battery_morning is not None:
            bb = float(_clamp(float(today_metrics.body_battery_morning)))
            components["body_battery"] = bb
            reasons.append(f"Body Battery sáng {today_metrics.body_battery_morning}/100")

    subj_score, subj_reason = _score_subjective(check_in)
    if subj_score is not None:
        components["subjective"] = subj_score
        if subj_reason:
            reasons.append(subj_reason)

    # Mandatory safety RED overrides (rule 40-health-safety)
    safety_override: str | None = None
    override_reasons: list[str] = []

    if check_in is not None and check_in.red_flag_symptoms:
        safety_override = "red_flag"
        symptoms = ", ".join(check_in.red_flag_symptoms)
        override_reasons.append(
            f"Cảnh báo triệu chứng ({symptoms}) — dừng tập hôm nay và nên đi khám bác sĩ."
        )
    elif check_in is not None and check_in.is_sick:
        safety_override = "illness"
        override_reasons.append("Bạn đang ốm/mệt — ưu tiên nghỉ ngơi hoàn toàn hôm nay.")
    elif rhr_spike:
        safety_override = "rhr_spike"
        override_reasons.append(
            "Nhịp tim nghỉ tăng ≥ 10 bpm so với nền 7 ngày — nghỉ ngơi và theo dõi sức khỏe."
        )
    elif (
        check_in is not None
        and check_in.pain_score is not None
        and check_in.pain_score >= PAIN_RED_OVERRIDE_MIN
    ):
        safety_override = "pain"
        override_reasons.append(
            f"Mức đau {check_in.pain_score}/10 (≥ 4/10) — dừng tập vùng đau, "
            "cân nhắc gặp chuyên gia nếu không giảm."
        )

    confidence: ConfidenceLevel = (
        "high" if len(components) >= READINESS_MIN_COMPONENTS_HIGH_CONF else "low"
    )

    if components:
        weight_sum = sum(READINESS_WEIGHTS[k] for k in components)
        weighted = sum(components[k] * READINESS_WEIGHTS[k] for k in components) / weight_sum
        score = round(_clamp(weighted), 1)
    else:
        score = 60.0
        reasons.append("Chưa có dữ liệu Garmin hoặc check-in sáng — dùng mức thận trọng.")

    if safety_override is not None:
        return Readiness(
            score=min(score, 35.0),
            color="red",
            confidence=confidence,
            reasons=override_reasons + reasons[:2],
            components=components,
            safety_override=safety_override,
        )

    if confidence == "low" and subj_score is not None:
        color = _classify_color(subj_score)
        score = subj_score
    else:
        color = _classify_color(score)

    return Readiness(
        score=score,
        color=color,
        confidence=confidence,
        reasons=reasons[:3],
        components=components,
        safety_override=None,
    )
