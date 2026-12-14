"""Unit tests for openGym get_measurements allowlist and local body_measurements (ADR-004)."""

from __future__ import annotations

from collections import deque
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.agent.client import GeminiTurnResponse, ToolCallRequest
from app.agent.context_card import build_context_card
from app.agent.orchestrator import AgentOrchestrator
from app.agent.tools import build_tool_registry
from app.storage.measurement_repo import (
    get_latest_measurements,
    list_body_measurements,
    upsert_body_measurements,
)
from app.storage.migrations import run_migrations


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
        return {"ok": True}


def test_tool_registry_includes_opengym_and_local_measurement_tools() -> None:
    registry = build_tool_registry()
    assert "get_measurements" in registry
    assert registry["get_measurements"].is_opengym is True
    assert registry["get_measurements"].is_write is False

    assert "get_local_measurements" in registry
    assert registry["get_local_measurements"].is_write is False

    assert "log_body_measurements" in registry
    assert registry["log_body_measurements"].is_opengym is False
    assert registry["log_body_measurements"].is_write is True


@pytest.mark.asyncio
async def test_local_measurements_merge_upsert_and_context_card(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)
    day = date(2026, 12, 14)

    await upsert_body_measurements(
        db_path,
        user_id=101,
        measured_date=day,
        values={"waist": 78.5, "wristLeft": 16.5, "ankleLeft": 21.0},
    )
    # Second entry same day merges rather than erasing previous fields
    merged = await upsert_body_measurements(
        db_path,
        user_id=101,
        measured_date=day,
        values={"chest": 96.0, "wristRight": 16.6},
    )
    assert merged["waist"] == 78.5
    assert merged["wristLeft"] == 16.5
    assert merged["ankleLeft"] == 21.0
    assert merged["chest"] == 96.0

    latest = await get_latest_measurements(db_path, user_id=101)
    card = build_context_card(
        profile=None, plan=None, memories=[], today=day, measurements=latest
    )
    assert "Cổ tay trái=16.5cm" in card
    assert "Cổ chân trái=21.0cm" in card


@pytest.mark.asyncio
async def test_log_body_measurements_requires_adr004_confirmation(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    gemini = _FakeGemini(
        [
            GeminiTurnResponse(
                tool_calls=[
                    ToolCallRequest(
                        name="log_body_measurements",
                        args={
                            "date": "2026-12-14",
                            "values": {"waist": 79.0, "wristLeft": 16.5, "ankleLeft": 21.2},
                        },
                    )
                ]
            )
        ]
    )
    orch = AgentOrchestrator(
        gemini_client=gemini,
        opengym_client=_FakeOpenGym(),  # type: ignore[arg-type]
        db_path=db_path,
        model_fast="gemini-flash",
        model_smart="gemini-smart",
    )

    reply = await orch.handle_message(
        user_id=101,
        user_text="Lưu giúp mình eo 79cm, cổ tay trái 16.5cm, cổ chân trái 21.2cm",
        today=date(2026, 12, 14),
    )
    assert reply.pending_action is not None
    assert "Cổ tay trái" in reply.text
    assert "Cổ chân trái" in reply.text
    # Not saved until confirmed!
    assert await list_body_measurements(db_path, user_id=101) == []

    # Confirm -> saved to SQLite
    exec_res = await orch.execute_pending_action(user_id=101, action_id=reply.pending_action.id)
    assert exec_res.ok is True
    records = await list_body_measurements(db_path, user_id=101)
    assert len(records) == 1
    assert records[0].values["wristLeft"] == 16.5
    assert records[0].values["ankleLeft"] == 21.2
