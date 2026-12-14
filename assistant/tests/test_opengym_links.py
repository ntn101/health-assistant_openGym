"""Unit tests for openGym web deep links (ADR-006) across search, context card, and routines."""

from __future__ import annotations

from collections import deque
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.agent.client import GeminiTurnResponse, ToolCallRequest
from app.agent.context_card import build_context_card
from app.agent.orchestrator import AgentOrchestrator
from app.bot.handlers import format_exercise_search_results
from app.integrations.opengym_links import exercise_url, library_url, routine_url
from app.storage.migrations import run_migrations


def test_opengym_link_builders() -> None:
    base = "https://gym.ntn01.online/"

    assert routine_url(base, "rt_core20") == "https://gym.ntn01.online/#/plan/r/rt_core20"
    assert routine_url("", "rt_core20") is None
    assert routine_url(base, None) is None

    assert exercise_url(base, target="glutes") == "https://gym.ntn01.online/#/muscles?m=gluteal"
    assert exercise_url(base, target="abs") == "https://gym.ntn01.online/#/muscles?m=abs"
    assert exercise_url(base, target="unknown_part") == "https://gym.ntn01.online/#/library"
    assert library_url(base) == "https://gym.ntn01.online/#/library"


def test_format_exercise_search_results_includes_clickable_opengym_links() -> None:
    payload = {
        "total": 1,
        "exercises": [
            {
                "id": "1197",
                "name": "Squat",
                "target": "quads",
                "equipment": "barbell",
                "body_part": "upper legs",
            }
        ],
    }
    html_out = format_exercise_search_results(
        "squat", payload, opengym_web_url="https://gym.ntn01.online"
    )
    assert 'href="https://gym.ntn01.online/#/muscles?m=quadriceps"' in html_out
    assert "Xem trên openGym" in html_out


def test_context_card_includes_opengym_web_url_templates() -> None:
    card = build_context_card(
        profile=None,
        plan=None,
        memories=[],
        today=date(2026, 12, 14),
        opengym_web_url="https://gym.ntn01.online",
    )
    assert "https://gym.ntn01.online/#/plan/r/<routine_id>" in card
    assert "https://gym.ntn01.online/#/muscles?m=<muscle>" in card


class _FakeGemini:
    def __init__(self, scripted: list[GeminiTurnResponse]) -> None:
        self._q: deque[GeminiTurnResponse] = deque(scripted)

    async def generate(self, **kwargs: Any) -> GeminiTurnResponse:
        del kwargs
        return self._q.popleft()


class _FakeOpenGym:
    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        is_write: bool = False,
    ) -> dict[str, Any]:
        del name, arguments, is_write
        return {"ok": True, "routine_id": "rt_core99"}


@pytest.mark.asyncio
async def test_confirming_create_routine_includes_direct_opengym_link(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    gemini = _FakeGemini(
        [
            GeminiTurnResponse(
                tool_calls=[
                    ToolCallRequest(
                        name="create_routine",
                        args={"name": "Core 20p", "exercises": [{"exercise_id": "plank"}]},
                    )
                ]
            )
        ]
    )
    orch = AgentOrchestrator(
        gemini_client=gemini,
        opengym_client=_FakeOpenGym(),  # type: ignore[arg-type]
        opengym_web_url="https://gym.ntn01.online",
        db_path=db_path,
        model_fast="gemini-flash",
        model_smart="gemini-smart",
    )
    reply = await orch.handle_message(
        user_id=101, user_text="Tạo routine core 20p", today=date(2026, 12, 14)
    )
    assert reply.pending_action is not None

    exec_res = await orch.execute_pending_action(user_id=101, action_id=reply.pending_action.id)
    assert exec_res.ok is True
    assert "https://gym.ntn01.online/#/plan/r/rt_core99" in exec_res.message
