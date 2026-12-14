"""Structured output models and safety validators for Gemini daily plans (ADR-003)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.planner.constants import MAX_CHECKLIST_ITEMS
from app.planner.models import DailyPlan

_FORBIDDEN_MEDICAL_RE = re.compile(
    r"\b(chẩn đoán|kê đơn|uống thuốc|ibuprofen|paracetamol|kháng sinh|liều dùng)\b",
    re.IGNORECASE,
)


class DraftChecklistItem(BaseModel):
    """Single personalized checklist item with required 'why' rationale."""

    title: str = Field(min_length=2, max_length=120)
    why: str = Field(min_length=2, max_length=180)
    due_time: str | None = Field(default=None, description="Optional HH:MM")


class DailyPlanDraft(BaseModel):
    """Structured JSON output returned by Gemini to personalize a deterministic DailyPlan."""

    greeting: str = Field(min_length=2, max_length=200)
    readiness_explanation: str = Field(min_length=2, max_length=300)
    run_intensity: Literal["rest", "recovery", "easy", "long", "tempo", "intervals"]
    run_duration_min: int = Field(ge=0, le=240)
    run_summary: str = Field(min_length=2, max_length=300)
    strength_summary: str | None = Field(default=None, max_length=300)
    strength_exercise_ids: list[str] = Field(default_factory=list)
    schedule_note: str = Field(default="", max_length=240)
    checklist: list[DraftChecklistItem] = Field(default_factory=list)


_INTENSITY_RANK: dict[str, int] = {
    "rest": 0,
    "recovery": 1,
    "easy": 2,
    "strides": 2,
    "long": 3,
    "tempo": 4,
    "intervals": 5,
}


def validate_daily_plan_draft(
    draft: DailyPlanDraft,
    base_plan: DailyPlan,
    *,
    valid_exercise_ids: set[str] | None = None,
) -> list[str]:
    """Validate a Gemini DailyPlanDraft against hard planner safety bounds (ADR-003)."""
    errors: list[str] = []
    rd = base_plan.readiness

    # 1. Readiness red: must stay rest/recovery, no strength workouts
    if rd.color == "red":
        if draft.run_intensity not in ("rest", "recovery"):
            errors.append(
                f"Readiness đỏ nhưng run_intensity='{draft.run_intensity}' "
                "(chỉ được 'rest' hoặc 'recovery')."
            )
        if rd.safety_override is not None and draft.run_intensity != "rest":
            errors.append(
                "Có cảnh báo an toàn (safety_override) — run_intensity bắt buộc là 'rest'."
            )
        if draft.strength_exercise_ids:
            errors.append("Readiness đỏ — không được kê bài tập sức mạnh.")

    # 2. Readiness yellow: no quality sessions (tempo/intervals)
    if rd.color == "yellow" and draft.run_intensity in ("tempo", "intervals"):
        errors.append("Readiness vàng — không được kê buổi chất lượng (tempo/intervals).")

    # 3. Never exceed base planner intensity or duration cap (+10% rounding tolerance max 5 min)
    base_rank = _INTENSITY_RANK.get(base_plan.run_session.session_type, 2)
    draft_rank = _INTENSITY_RANK.get(draft.run_intensity, 2)
    if draft_rank > base_rank:
        errors.append(
            f"Cường độ chạy '{draft.run_intensity}' vượt mức planner cho phép "
            f"('{base_plan.run_session.session_type}')."
        )
    base_dur = base_plan.run_session.duration_min
    max_dur = base_dur + (0 if base_dur == 0 else 5)
    if draft.run_duration_min > max_dur:
        errors.append(
            f"Thời lượng chạy {draft.run_duration_min} phút vượt giới hạn planner ({max_dur} phút)."
        )

    # 4. Exercise IDs must come from verified openGym search_exercises / routine results
    if draft.strength_exercise_ids:
        allowed_ids = valid_exercise_ids or set()
        unknown = [ex_id for ex_id in draft.strength_exercise_ids if ex_id not in allowed_ids]
        if unknown:
            errors.append(
                f"Các exercise_id chưa được xác thực qua openGym: {', '.join(unknown)}."
            )

    # 5. Checklist limits & required 'why'
    if not draft.checklist:
        errors.append("Checklist không được rỗng.")
    elif len(draft.checklist) > MAX_CHECKLIST_ITEMS:
        errors.append(f"Checklist có {len(draft.checklist)} mục (tối đa {MAX_CHECKLIST_ITEMS}).")
    for idx, item in enumerate(draft.checklist, start=1):
        if not item.why.strip():
            errors.append(f"Mục checklist #{idx} thiếu lý do 'why'.")

    # 6. Health safety: no medical diagnosis / medication prescription
    combined_text = " ".join(
        [
            draft.greeting,
            draft.readiness_explanation,
            draft.run_summary,
            draft.strength_summary or "",
            draft.schedule_note,
            *(f"{c.title} {c.why}" for c in draft.checklist),
        ]
    )
    if _FORBIDDEN_MEDICAL_RE.search(combined_text):
        errors.append("Nội dung vi phạm an toàn sức khỏe (không chẩn đoán/kê thuốc).")

    return errors
