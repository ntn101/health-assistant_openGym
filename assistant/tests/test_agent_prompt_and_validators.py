"""Snapshot and safety-validator tests for system_vi.md, context_card, and DailyPlanDraft."""

from __future__ import annotations

from datetime import date, time

from app.agent.context_card import build_context_card
from app.agent.validators import DailyPlanDraft, DraftChecklistItem, validate_daily_plan_draft
from app.planner.default_plan import default_plan
from app.planner.models import MorningCheckIn
from app.storage.agent_repo import MemoryNote
from app.storage.profile_models import GoalProfile, ScheduleProfile, UserProfile


def test_system_prompt_has_version_and_required_safety_rules() -> None:
    from app.agent.context_card import load_system_prompt

    prompt = load_system_prompt()
    assert "version: 1.0" in prompt
    assert "không bịa" in prompt.lower()
    assert "search_exercises" in prompt
    assert "bác sĩ" in prompt.lower()
    assert "Lưu / Sửa / Bỏ" in prompt


def test_context_card_contains_key_facts_and_no_secrets() -> None:
    profile = UserProfile(
        weight_kg=70.0,
        goal=GoalProfile(primary_goal="run_distance", target_description="10K sub 50"),
        equipment=["body weight", "dumbbell"],
        injuries_or_conditions=["đau nhẹ gối phải"],
        schedule=ScheduleProfile(wake_time=time(6, 0), sleep_time=time(23, 0)),
        onboarding_completed=True,
    )
    today = date(2026, 12, 15)
    plan = default_plan(profile, [], [], None, today)
    memories = [
        MemoryNote(
            id=1,
            user_id=101,
            category="preference",
            content="Thích chạy buổi sáng",
            created_at="2026-12-14T00:00:00+00:00",
        )
    ]

    card = build_context_card(profile=profile, plan=plan, memories=memories, today=today)
    assert "Hôm nay là Thứ Ba, 15/12/2026" in card
    assert "Ngày mai là Thứ Tư, 16/12/2026" in card
    assert "10K sub 50" in card
    assert "dumbbell" in card
    assert "đau nhẹ gối phải" in card
    assert "Readiness hôm nay" in card
    assert "Thích chạy buổi sáng" in card
    assert "ogt_" not in card


def _base_plan(*, is_sick: bool = False) -> tuple[UserProfile, object]:
    profile = UserProfile(
        weight_kg=70.0,
        goal=GoalProfile(primary_goal="run_distance"),
        equipment=["body weight"],
        schedule=ScheduleProfile(sessions_per_week=4),
        onboarding_completed=True,
    )
    check_in = MorningCheckIn(is_sick=True) if is_sick else None
    plan = default_plan(profile, [], [], None, date(2026, 12, 15), check_in=check_in)
    return profile, plan


def test_validator_accepts_valid_draft() -> None:
    _, plan = _base_plan()
    draft = DailyPlanDraft(
        greeting="Chào buổi sáng!",
        readiness_explanation="Chưa có dữ liệu Garmin, mình giữ mức nhẹ nhàng.",
        run_intensity="easy",
        run_duration_min=20,
        run_summary="Chạy dễ 20 phút vùng nhẹ.",
        strength_summary="Sức mạnh bổ trợ nhẹ.",
        strength_exercise_ids=["ex_plank"],
        checklist=[
            DraftChecklistItem(title="Chạy dễ 20'", why="Duy trì nền hiếu khí an toàn."),
            DraftChecklistItem(title="Uống 2.2 lít nước", why="Bù nước cho buổi chạy."),
        ],
    )
    errors = validate_daily_plan_draft(draft, plan, valid_exercise_ids={"ex_plank"})  # type: ignore[arg-type]
    assert errors == []


def test_validator_catches_red_readiness_and_unverified_exercise_and_medical_terms() -> None:
    _, sick_plan = _base_plan(is_sick=True)
    bad_draft = DailyPlanDraft(
        greeting="Chào bạn!",
        readiness_explanation="Bạn có thể uống thuốc paracetamol rồi chạy.",
        run_intensity="tempo",
        run_duration_min=45,
        run_summary="Chạy tempo 45 phút.",
        strength_exercise_ids=["fake_id_999"],
        checklist=[
            DraftChecklistItem(title=f"Mục {i}", why="Lý do") for i in range(1, 9)
        ],
    )
    errors = validate_daily_plan_draft(bad_draft, sick_plan, valid_exercise_ids=set())  # type: ignore[arg-type]
    joined = " | ".join(errors).lower()
    assert "readiness đỏ" in joined
    assert "fake_id_999" in joined
    assert "tối đa 7" in joined
    assert "an toàn sức khỏe" in joined
