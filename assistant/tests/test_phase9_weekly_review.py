"""Unit tests for Phase 9: weekly review validator, smart model repair, and ADR-004 proposals."""

from __future__ import annotations

from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.agent.client import GeminiTurnResponse
from app.agent.weekly_review import (
    RoutineChangeProposal,
    WeeklyReviewDraft,
    WeeklyReviewService,
    validate_weekly_review_draft,
)
from app.integrations.garmin_models import DailyMetrics, RunActivity
from app.planner.running import plan_weekly_running
from app.storage.migrations import run_migrations
from app.storage.plan_repo import get_latest_weekly_review
from app.storage.profile_models import ScheduleProfile, UserProfile
from app.storage.profile_repo import upsert_profile


class _FakeGemini:
    def __init__(self, scripted: list[GeminiTurnResponse]) -> None:
        self._q: deque[GeminiTurnResponse] = deque(scripted)
        self.models_used: list[str | None] = []

    async def generate(self, **kwargs: Any) -> GeminiTurnResponse:
        self.models_used.append(kwargs.get("model"))
        return self._q.popleft()


class _FakeOpenGym:
    def __init__(self) -> None:
        self.write_calls: list[tuple[str, dict[str, Any]]] = []

    async def get_bodyweight(self, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        return {"entries": [{"weight": 69.2, "unit": "kg"}]}

    async def muscle_balance(self, **kwargs: Any) -> dict[str, Any]:
        del kwargs
        return {"summary": "Cân bằng thân dưới tốt, thân trên hơi ít."}

    async def list_routines(self) -> dict[str, Any]:
        return {"routines": [{"id": "rt_lower", "name": "Lower Body", "revision": 3}]}

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        is_write: bool = False,
    ) -> dict[str, Any]:
        del is_write
        self.write_calls.append((name, dict(arguments)))
        return {"ok": True}


def test_validator_blocks_proposals_exceeding_planner_bounds() -> None:
    today = date(2026, 12, 20)
    profile = UserProfile(schedule=ScheduleProfile(sessions_per_week=4))
    runs = [
        RunActivity(
            activity_id=f"r-{i}",
            start=datetime(2026, 12, 1, 6, 30) + timedelta(days=i * 2),
            distance_km=6.0,
            duration_min=38.0,
        )
        for i in range(9)
    ]
    deload_plan = plan_weekly_running(profile, runs, today, consecutive_build_weeks=3)
    assert deload_plan.phase == "deload"

    bad = WeeklyReviewDraft(
        summary="Tuần vừa rồi rất tốt, tuần tới tăng mạnh lên 50km nhé!",
        highlights=["Hoàn thành đều"],
        next_week_focus="Tăng tốc mạnh",
        proposed_weekly_km=50.0,  # exceeds deload cap
        proposed_quality_sessions=2,  # forbidden in deload
        routine_changes=[
            RoutineChangeProposal(
                tool="update_routine",
                routine_name="Lower Body",
                reason="Tăng thêm bài bắp chân",
                args={"routine_id": "rt_lower"},  # missing expected_revision
            )
        ],
    )
    errors = validate_weekly_review_draft(bad, deload_plan)
    joined = " | ".join(errors)
    assert "proposed_weekly_km" in joined
    assert "deload" in joined
    assert "expected_revision" in joined


@pytest.mark.asyncio
async def test_weekly_review_service_persists_report_and_stages_adr004_proposals(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    profile = UserProfile(
        max_hr_manual=190,
        schedule=ScheduleProfile(sessions_per_week=4),
        onboarding_completed=True,
    )
    await upsert_profile(db_path, user_id=101, profile=profile)

    today = date(2026, 12, 20)
    from app.storage.metrics_repo import upsert_daily_metrics, upsert_run_activities

    for i in range(5):
        day = today - timedelta(days=i)
        await upsert_daily_metrics(
            db_path,
            user_id=101,
            metrics=DailyMetrics(
                day=day,
                sleep_minutes=440,
                hrv_last_night_ms=60.0 + i,
                resting_hr=51,
            ),
        )
    await upsert_run_activities(
        db_path,
        user_id=101,
        runs=[
            RunActivity(
                activity_id="run1",
                start=datetime(2026, 12, 18, 6, 30),
                distance_km=6.5,
                duration_min=40.0,
                avg_hr=138,
            )
        ],
    )

    valid_draft = WeeklyReviewDraft(
        summary="Tuần này bạn duy trì chạy nhẹ rất ổn định, giấc ngủ và HRV tích cực.",
        highlights=["Ngủ trung bình >7 tiếng", "HRV giữ ổn định"],
        next_week_focus="Giữ nền dễ và bổ sung sức mạnh bắp chân.",
        proposed_weekly_km=8.0,
        proposed_quality_sessions=0,
        routine_changes=[
            RoutineChangeProposal(
                tool="update_routine",
                routine_name="Lower Body",
                reason="Bổ sung bài bắp chân để bảo vệ gân Achilles khi chạy.",
                args={
                    "routine_id": "rt_lower",
                    "expected_revision": 3,
                    "note": "Ưu tiên bắp chân & hông",
                },
            )
        ],
    )

    gemini = _FakeGemini([GeminiTurnResponse(text=valid_draft.model_dump_json())])
    og = _FakeOpenGym()
    service = WeeklyReviewService(
        gemini_client=gemini,
        opengym_client=og,  # type: ignore[arg-type]
        db_path=db_path,
        model_smart="gemini-smart-test",
    )

    result = await service.generate_review(user_id=101, today=today)
    assert result is not None
    assert result.used_gemini is True
    assert gemini.models_used == ["gemini-smart-test"]
    assert "69.2 kg" in result.report_html
    assert len(result.pending_proposals) == 1
    assert og.write_calls[0][1]["dry_run"] is True

    stored = await get_latest_weekly_review(db_path, user_id=101)
    assert stored is not None
    assert "Tổng kết tuần" in stored["report_text"]
