"""Pure system prompt loader and minimal context-card builder (rule 50-gemini-usage)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from app.planner.models import DailyPlan
from app.storage.agent_repo import MemoryNote
from app.storage.profile_models import GOAL_LABELS, UserProfile

_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "system_vi.md"


def load_system_prompt() -> str:
    """Load the versioned Vietnamese system prompt from prompts/system_vi.md."""
    return _PROMPT_PATH.read_text(encoding="utf-8").strip()


def build_context_card(
    *,
    profile: UserProfile | None,
    plan: DailyPlan | None,
    memories: list[MemoryNote],
    today: date,
) -> str:
    """Build a compact, privacy-minimized context card for the current turn."""
    lines = [f"[CONTEXT CARD — {today.isoformat()}]"]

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

    if memories:
        mem_text = "; ".join(f"[{m.category}] {m.content}" for m in memories[:6])
        lines.append(f"Ghi chú sở thích: {mem_text}")

    return "\n".join(lines)
