"""Unit tests for AgentOrchestrator, tool registry allowlist, ADR-004 gating, and repair loop."""

from __future__ import annotations

from collections import deque
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.agent.client import (
    GeminiDailyCapError,
    GeminiQuotaExceededError,
    GeminiTurnResponse,
    ToolCallRequest,
)
from app.agent.orchestrator import MAX_TOOL_ROUNDS, AgentOrchestrator
from app.agent.tools import OPENGYM_READ_TOOLS, OPENGYM_WRITE_TOOLS, build_tool_registry
from app.agent.validators import DailyPlanDraft, DraftChecklistItem
from app.planner.default_plan import default_plan
from app.storage.agent_repo import get_pending_action
from app.storage.migrations import run_migrations
from app.storage.profile_models import GoalProfile, ScheduleProfile, UserProfile
from app.storage.profile_repo import upsert_profile


class _FakeGeminiClient:
    def __init__(self, scripted: list[GeminiTurnResponse | Exception]) -> None:
        self._queue: deque[GeminiTurnResponse | Exception] = deque(scripted)
        self.calls: list[dict[str, Any]] = []

    async def generate(
        self,
        *,
        user_id: int,
        day: date,
        contents: list[Any],
        system_instruction: str,
        model: str | None = None,
        function_declarations: Any = None,
        response_schema: Any = None,
        use_google_search: bool = False,
        temperature: float = 0.4,
    ) -> GeminiTurnResponse:
        del use_google_search
        self.calls.append(
            {
                "user_id": user_id,
                "day": day,
                "contents_len": len(contents),
                "model": model,
                "has_tools": bool(function_declarations),
                "response_schema": response_schema,
            }
        )
        item = self._queue.popleft()
        if isinstance(item, Exception):
            raise item
        return item


class _FakeOpenGymClient:
    def __init__(self, responses: dict[str, dict[str, Any]] | None = None) -> None:
        self._responses = responses or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        is_write: bool = False,
    ) -> dict[str, Any]:
        del is_write
        self.calls.append((name, dict(arguments)))
        return self._responses.get(name, {"ok": True})


def _make_orchestrator(
    db_path: Path,
    gemini: _FakeGeminiClient,
    opengym: _FakeOpenGymClient,
) -> AgentOrchestrator:
    return AgentOrchestrator(
        gemini_client=gemini,
        opengym_client=opengym,  # type: ignore[arg-type]
        db_path=db_path,
        model_fast="gemini-flash-test",
        model_smart="gemini-pro-test",
    )


def test_tool_registry_allowlist_excludes_delete_routine_and_dry_run_param() -> None:
    registry = build_tool_registry()

    assert "delete_routine" not in registry
    assert "create_exercise" not in registry
    for name in OPENGYM_READ_TOOLS:
        assert name in registry
        assert registry[name].is_write is False
    for name in OPENGYM_WRITE_TOOLS:
        assert name in registry
        assert registry[name].is_write is True
        params = registry[name].declaration.parameters
        assert params is not None
        assert "dry_run" not in (params.properties or {})


@pytest.mark.asyncio
async def test_read_tool_loop_executes_and_answers_with_real_data(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    gemini = _FakeGeminiClient(
        [
            GeminiTurnResponse(
                tool_calls=[ToolCallRequest(name="search_exercises", args={"query": "plank"})]
            ),
            GeminiTurnResponse(text="Mình tìm thấy bài <b>Plank</b> phù hợp với thảm tập."),
        ]
    )
    opengym = _FakeOpenGymClient(
        {
            "search_exercises": {
                "total": 1,
                "exercises": [{"id": "ex_plank", "name": "Plank", "equipment": "body weight"}],
            }
        }
    )
    orch = _make_orchestrator(db_path, gemini, opengym)

    reply = await orch.handle_message(
        user_id=101,
        user_text="Tìm giúp mình bài tập core bằng thảm",
        today=date(2026, 12, 15),
    )

    assert reply.pending_action is None
    assert "Plank" in reply.text
    assert opengym.calls == [("search_exercises", {"query": "plank"})]
    assert len(gemini.calls) == 2


@pytest.mark.asyncio
async def test_write_tool_creates_pending_action_and_only_executes_on_confirm(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    gemini = _FakeGeminiClient(
        [
            GeminiTurnResponse(
                tool_calls=[
                    ToolCallRequest(
                        name="create_routine",
                        args={
                            "name": "Core 20 phút",
                            "exercises": [
                                {"exercise": "1197", "sets": 3, "reps": 8},
                                {"exercise": "plank", "sets": 3, "seconds": 60},
                            ],
                        },
                    )
                ]
            )
        ]
    )
    opengym = _FakeOpenGymClient(
        {
            "create_routine": {
                "ok": True,
                "routine_id": "rt_core20",
                "exercises": [
                    {"name": "Barbell Squat", "sets": 3, "reps": 8},
                    {"name": "Plank", "sets": 3, "seconds": 60},
                ],
                "ignored_fields": ["note_extra"],
            }
        }
    )
    orch = _make_orchestrator(db_path, gemini, opengym)

    reply = await orch.handle_message(
        user_id=101,
        user_text="Tạo cho mình routine core 20 phút bằng thảm",
        today=date(2026, 12, 15),
    )

    # 1. Must ONLY call dry_run=True and return a pending_action with real exercise names
    assert reply.pending_action is not None
    assert "Core 20 phút" in reply.text
    assert "Barbell Squat" in reply.text
    assert "Plank" in reply.text
    assert "1. <b>Bài tập</b>" not in reply.text
    assert len(opengym.calls) == 1
    assert opengym.calls[0][0] == "create_routine"
    assert opengym.calls[0][1]["dry_run"] is True

    # 2. Confirm -> calls dry_run=False and surfaces ignored_fields
    exec_res = await orch.execute_pending_action(user_id=101, action_id=reply.pending_action.id)
    assert exec_res.ok is True
    assert exec_res.ignored_fields == ["note_extra"]
    assert "note_extra" in exec_res.message
    assert len(opengym.calls) == 2
    assert opengym.calls[1][1]["dry_run"] is False

    stored = await get_pending_action(db_path, action_id=reply.pending_action.id, user_id=101)
    assert stored is not None
    assert stored.status == "confirmed"


@pytest.mark.asyncio
async def test_expired_pending_action_refuses_to_write(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    gemini = _FakeGeminiClient(
        [
            GeminiTurnResponse(
                tool_calls=[ToolCallRequest(name="log_bodyweight", args={"weight": 69.2})]
            )
        ]
    )
    opengym = _FakeOpenGymClient({"log_bodyweight": {"ok": True}})
    orch = _make_orchestrator(db_path, gemini, opengym)

    reply = await orch.handle_message(
        user_id=101, user_text="Ghi cân nặng 69.2 kg", today=date(2026, 12, 15)
    )
    assert reply.pending_action is not None

    future = datetime.now(UTC) + timedelta(minutes=35)
    exec_res = await orch.execute_pending_action(
        user_id=101, action_id=reply.pending_action.id, now=future
    )
    assert exec_res.ok is False
    assert "hết hạn" in exec_res.message.lower()
    # Only the initial dry_run call happened; no real write occurred
    assert len(opengym.calls) == 1


@pytest.mark.asyncio
async def test_agent_stops_after_max_tool_rounds_and_handles_quota_errors(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    loop_calls = [
        GeminiTurnResponse(
            tool_calls=[ToolCallRequest(name="get_profile", args={})]
        )
        for _ in range(MAX_TOOL_ROUNDS)
    ]
    loop_calls.append(GeminiTurnResponse(text="Tóm tắt cuối sau tối đa 6 vòng."))
    gemini = _FakeGeminiClient(loop_calls)
    orch = _make_orchestrator(db_path, gemini, _FakeOpenGymClient())

    reply = await orch.handle_message(
        user_id=101, user_text="Kiểm tra hồ sơ", today=date(2026, 12, 15)
    )
    assert "Tóm tắt cuối" in reply.text
    assert len(gemini.calls) == MAX_TOOL_ROUNDS + 1
    assert gemini.calls[-1]["has_tools"] is False

    # Daily cap & quota errors return gentle Vietnamese fallbacks
    orch_cap = _make_orchestrator(
        db_path, _FakeGeminiClient([GeminiDailyCapError("cap")]), _FakeOpenGymClient()
    )
    cap_reply = await orch_cap.handle_message(user_id=101, user_text="Hi", today=date(2026, 12, 15))
    assert "/today" in cap_reply.text

    orch_429 = _make_orchestrator(
        db_path, _FakeGeminiClient([GeminiQuotaExceededError("429")]), _FakeOpenGymClient()
    )
    q_reply = await orch_429.handle_message(user_id=101, user_text="Hi", today=date(2026, 12, 15))
    assert "/today" in q_reply.text


@pytest.mark.asyncio
async def test_personalize_daily_plan_repair_loop_and_fallback(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    profile = UserProfile(
        weight_kg=70.0,
        goal=GoalProfile(primary_goal="run_distance"),
        schedule=ScheduleProfile(sessions_per_week=4),
        onboarding_completed=True,
    )
    await upsert_profile(db_path, user_id=101, profile=profile)
    base = default_plan(profile, [], [], None, date(2026, 12, 15))

    good_draft = DailyPlanDraft(
        greeting="Chào buổi sáng!",
        readiness_explanation="Giữ nhịp nhẹ nhàng hôm nay.",
        run_intensity="easy",
        run_duration_min=20,
        run_summary="Chạy dễ 20 phút.",
        checklist=[DraftChecklistItem(title="Chạy dễ 20'", why="Giữ nền hiếu khí.")],
    )

    # Case 1: invalid JSON first -> 1 repair round succeeds
    gemini_repair = _FakeGeminiClient(
        [
            GeminiTurnResponse(text="{not valid json"),
            GeminiTurnResponse(text=good_draft.model_dump_json()),
        ]
    )
    orch1 = _make_orchestrator(db_path, gemini_repair, _FakeOpenGymClient())
    draft = await orch1.personalize_daily_plan(user_id=101, profile=profile, base_plan=base)
    assert draft is not None
    assert draft.run_intensity == "easy"
    assert len(gemini_repair.calls) == 2

    # Case 2: fails both attempts -> returns None (caller falls back to default_plan)
    gemini_fail = _FakeGeminiClient(
        [
            GeminiTurnResponse(text="{broken"),
            GeminiTurnResponse(text="{still broken"),
        ]
    )
    orch2 = _make_orchestrator(db_path, gemini_fail, _FakeOpenGymClient())
    draft2 = await orch2.personalize_daily_plan(user_id=101, profile=profile, base_plan=base)
    assert draft2 is None
    assert len(gemini_fail.calls) == 2


@pytest.mark.asyncio
async def test_dry_run_problems_feed_back_to_gemini_and_never_falsely_confirm(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    class _SeqOpenGym:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []
            self._seq: deque[dict[str, Any]] = deque(
                [
                    # 1st dry_run returns problems (ambiguous "squat")
                    {
                        "saved": False,
                        "problems": [
                            {
                                "exercise": "squat",
                                "reason": "matches several",
                                "candidates": [{"id": "1197", "name": "Barbell Squat"}],
                            }
                        ],
                    },
                    # 2nd dry_run succeeds (real openGym returns saved=False on dry_run)
                    {
                        "dry_run": True,
                        "saved": False,
                        "exercises": [{"name": "Barbell Squat", "sets": 3, "reps": 10}],
                    },
                    # Real write returns problems -> must NOT falsely confirm!
                    {
                        "saved": False,
                        "problems": [{"exercise": "1197", "reason": "conflict"}],
                    },
                ]
            )

        async def call_tool(
            self,
            name: str,
            arguments: dict[str, Any],
            *,
            is_write: bool = False,
        ) -> dict[str, Any]:
            del is_write
            self.calls.append((name, dict(arguments)))
            return self._seq.popleft()

    gemini = _FakeGeminiClient(
        [
            GeminiTurnResponse(
                tool_calls=[
                    ToolCallRequest(
                        name="create_routine",
                        args={"name": "Legs", "exercises": [{"exercise": "squat", "sets": 3}]},
                    )
                ]
            ),
            GeminiTurnResponse(
                tool_calls=[
                    ToolCallRequest(
                        name="create_routine",
                        args={"name": "Legs", "exercises": [{"exercise": "1197", "sets": 3}]},
                    )
                ]
            ),
        ]
    )
    og = _SeqOpenGym()
    orch = AgentOrchestrator(
        gemini_client=gemini,
        opengym_client=og,  # type: ignore[arg-type]
        db_path=db_path,
        model_fast="gemini-flash-test",
        model_smart="gemini-pro-test",
    )

    reply = await orch.handle_message(
        user_id=101, user_text="Tạo routine chân", today=date(2026, 12, 15)
    )
    assert reply.pending_action is not None
    assert "Barbell Squat" in reply.text
    assert len(og.calls) == 2  # auto-retried after dry_run problems!

    exec_res = await orch.execute_pending_action(user_id=101, action_id=reply.pending_action.id)
    assert exec_res.ok is False
    assert "chưa lưu được" in exec_res.message.lower()
    assert "Đã lưu thành công" not in exec_res.message
