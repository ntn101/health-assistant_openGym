"""Pure system prompt loader and minimal context-card builder (rule 50-gemini-usage)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from app.integrations.garmin_models import DailyMetrics
from app.planner.models import DailyPlan
from app.storage.agent_repo import MemoryNote
from app.storage.measurement_repo import MEASUREMENT_LABELS_VN
from app.storage.profile_models import GOAL_LABELS, UserProfile

_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "system_vi.md"

_WEEKDAY_FULL_VN: dict[int, str] = {
    1: "Thứ Hai",
    2: "Thứ Ba",
    3: "Thứ Tư",
    4: "Thứ Năm",
    5: "Thứ Sáu",
    6: "Thứ Bảy",
    7: "Chủ Nhật",
}

_WEEKDAY_SHORT_VN: dict[int, str] = {
    1: "T2",
    2: "T3",
    3: "T4",
    4: "T5",
    5: "T6",
    6: "T7",
    7: "CN",
}


def load_system_prompt() -> str:
    """Load the versioned Vietnamese system prompt from prompts/system_vi.md."""
    return _PROMPT_PATH.read_text(encoding="utf-8").strip()


def build_context_card(
    *,
    profile: UserProfile | None,
    plan: DailyPlan | None,
    memories: list[MemoryNote],
    today: date,
    measurements: dict[str, float] | None = None,
    today_metrics: DailyMetrics | None = None,
) -> str:
    """Build a compact, privacy-minimized context card for the current turn."""
    tomorrow = today + timedelta(days=1)
    today_vn = _WEEKDAY_FULL_VN[today.isoweekday()]
    tomorrow_vn = _WEEKDAY_FULL_VN[tomorrow.isoweekday()]
    calendar_7d = " | ".join(
        f"{_WEEKDAY_SHORT_VN[(today + timedelta(days=i)).isoweekday()]} "
        f"{(today + timedelta(days=i)).strftime('%d/%m')}"
        for i in range(7)
    )
    lines = [
        f"[CONTEXT CARD — {today_vn}, {today.strftime('%d/%m/%Y')} ({today.isoformat()})]",
        f"Ngày hiện tại: Hôm nay là {today_vn}, {today.strftime('%d/%m/%Y')} · "
        f"Ngày mai là {tomorrow_vn}, {tomorrow.strftime('%d/%m/%Y')}.",
        f"Lịch 7 ngày (không tự tính lại thứ): {calendar_7d}.",
    ]

    if profile is None:
        lines.append("Hồ sơ: chưa thiết lập (nhắc người dùng gõ /start nếu cần).")
    else:
        goal_label = (
            GOAL_LABELS[profile.goal.primary_goal]
            if profile.goal.primary_goal is not None
            else "chưa đặt"
        )
        goal_extra = (
            f" ({profile.goal.target_description})" if profile.goal.target_description else ""
        )
        eq_str = ", ".join(profile.equipment) if profile.equipment else "body weight"
        inj_str = (
            ", ".join(profile.injuries_or_conditions)
            if profile.injuries_or_conditions
            else "không có"
        )
        sch = profile.schedule
        lines.append(
            f"Hồ sơ: mục tiêu={goal_label}{goal_extra}; "
            f"buổi/tuần={sch.sessions_per_week}; "
            f"thức/ngủ={sch.wake_time.strftime('%H:%M')}/{sch.sleep_time.strftime('%H:%M')}; "
            f"khung ưa thích={sch.preferred_workout_window}; "
            f"dụng cụ openGym=[{eq_str}]; "
            f"lưu ý chấn thương/bệnh=[{inj_str}]."
        )

    if plan is not None:
        rd = plan.readiness
        reasons = "; ".join(rd.reasons) if rd.reasons else "không có ghi chú"
        lines.append(
            f"Readiness hôm nay: {rd.color.upper()} ({rd.score:.0f}/100, "
            f"tin cậy={rd.confidence}; lý do: {reasons})."
        )
        run = plan.run_session
        run_km = f", {run.distance_km:.1f} km" if run.distance_km else ""
        lines.append(
            f"Kế hoạch chạy mặc định: {run.session_type} — {run.title} "
            f"({run.duration_min} phút{run_km}, {run.target_hr_zone or run.target_rpe})."
        )
        if plan.strength_session is not None:
            st = plan.strength_session
            lines.append(
                f"Kế hoạch sức mạnh/mobility: {st.source} — {st.title} ({st.duration_min} phút)."
            )
        else:
            lines.append("Kế hoạch sức mạnh: không có hôm nay.")

        chk_titles = [c.title for c in plan.checklist]
        lines.append(f"Checklist ({len(chk_titles)} mục): " + " | ".join(chk_titles))
        if plan.missing_garmin_data:
            lines.append("Lưu ý: thiếu dữ liệu Garmin sáng nay.")

    if today_metrics is not None:
        g_parts: list[str] = []
        if today_metrics.steps is not None:
            g_parts.append(f"bước chân={today_metrics.steps:,}")
        if today_metrics.total_kcal is not None:
            act = (
                f" (vận động {today_metrics.active_kcal:,})"
                if today_metrics.active_kcal is not None
                else ""
            )
            g_parts.append(f"kcal tiêu thụ={today_metrics.total_kcal:,}{act}")
        if today_metrics.stress_avg is not None:
            g_parts.append(f"stress TB={today_metrics.stress_avg}/100")
        if g_parts:
            lines.append("Garmin hôm nay (real-time): " + ", ".join(g_parts) + ".")

    if measurements:
        meas_parts = [
            f"{MEASUREMENT_LABELS_VN.get(k, k)}={v}{'%' if k == 'bodyFat' else 'cm'}"
            for k, v in list(measurements.items())[:10]
        ]
        lines.append("Số đo cơ thể gần nhất: " + ", ".join(meas_parts))

    if memories:
        mem_text = "; ".join(f"[{m.category}] {m.content}" for m in memories[:6])
        lines.append(f"Ghi chú sở thích: {mem_text}")

    return "\n".join(lines)
