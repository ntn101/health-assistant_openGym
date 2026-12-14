"""Unit and integration tests for OpenGymClient and /og_search."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
import structlog

from app.bot.handlers import format_exercise_search_results, og_search_handler
from app.integrations.opengym_mcp import (
    MCPSessionProtocol,
    OpenGymAuthError,
    OpenGymClient,
    OpenGymToolError,
)


@dataclass
class _FakeTextBlock:
    text: str


@dataclass
class _FakeCallResult:
    content: list[_FakeTextBlock]
    is_error: bool = False
    structured_content: dict[str, Any] | None = None


@dataclass
class _FakeInitResult:
    instructions: str = "Use search_exercises first."


@dataclass
class _FakeToolsResult:
    tools: list[dict[str, Any]] = field(default_factory=list)


class FakeMCPSession:
    """In-memory fake MCP session recording calls and returning scripted payloads."""

    def __init__(
        self,
        responses: dict[str, _FakeCallResult] | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> None:
        self.responses = responses or {}
        self.tools = tools or []
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self.initialized = False

    async def initialize(self) -> _FakeInitResult:
        self.initialized = True
        return _FakeInitResult()

    async def list_tools(self) -> _FakeToolsResult:
        return _FakeToolsResult(tools=self.tools)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
    ) -> _FakeCallResult:
        self.calls.append((name, arguments))
        if name in self.responses:
            return self.responses[name]
        return _FakeCallResult(content=[_FakeTextBlock(text=json.dumps({"ok": True}))])


def _make_client(fake_session: FakeMCPSession) -> OpenGymClient:
    @asynccontextmanager
    async def factory() -> AsyncIterator[MCPSessionProtocol]:
        yield fake_session

    return OpenGymClient(url="http://mcp.test/mcp", token="ogt_test", session_factory=factory)


async def test_search_exercises_strips_none_and_parses_json() -> None:
    """search_exercises sends only non-None arguments and decodes JSON text payload."""
    payload = {
        "total": 1,
        "exercises": [
            {
                "id": "1197",
                "name": "squat",
                "body_part": "upper legs",
                "target": "quads",
                "equipment": "body weight",
            }
        ],
    }
    session = FakeMCPSession(
        responses={"search_exercises": _FakeCallResult([_FakeTextBlock(json.dumps(payload))])}
    )
    client = _make_client(session)

    result = await client.search_exercises(query="squat", equipment="body weight", limit=5)

    assert session.initialized is True
    assert result["total"] == 1
    assert session.calls == [
        ("search_exercises", {"query": "squat", "equipment": "body weight", "limit": 5})
    ]


async def test_read_methods_map_date_aliases() -> None:
    """list_workouts, muscle_balance, and get_bodyweight map from_date/to_date to from/to."""
    session = FakeMCPSession()
    client = _make_client(session)

    await client.list_workouts(from_date="2026-12-01", to_date="2026-12-14", limit=10)
    await client.muscle_balance(period="30d")
    await client.get_bodyweight(from_date="2026-12-01")

    assert session.calls == [
        ("list_workouts", {"from": "2026-12-01", "to": "2026-12-14", "limit": 10}),
        ("muscle_balance", {"period": "30d"}),
        ("get_bodyweight", {"from": "2026-12-01"}),
    ]


async def test_write_methods_default_to_dry_run_true() -> None:
    """All mutating OpenGymClient methods default dry_run=True per ADR-004."""
    session = FakeMCPSession()
    client = _make_client(session)

    await client.create_routine(name="Runner Strength", exercises=[{"id": "1197"}])
    await client.update_routine(routine_id="r1", expected_revision=3, name="Updated")
    await client.log_workout(exercises=[{"id": "1197", "sets": [{"reps": 10}]}])
    await client.log_bodyweight(weight=70.5)

    assert len(session.calls) == 4
    for tool_name, args in session.calls:
        assert args is not None
        assert args["dry_run"] is True, f"{tool_name} did not default dry_run=True"

    assert session.calls[1] == (
        "update_routine",
        {
            "routine_id": "r1",
            "expected_revision": 3,
            "name": "Updated",
            "dry_run": True,
        },
    )


async def test_tool_error_raises_opengym_tool_error() -> None:
    """MCP is_error=True raises OpenGymToolError with server error text."""
    session = FakeMCPSession(
        responses={
            "get_routine": _FakeCallResult(
                content=[_FakeTextBlock("NOT_FOUND: Routine does not exist")],
                is_error=True,
            )
        }
    )
    client = _make_client(session)

    with pytest.raises(OpenGymToolError, match="NOT_FOUND"):
        await client.get_routine("missing")


async def test_ignored_fields_emits_warning_log() -> None:
    """Non-empty ignored_fields in write response logs a WARNING."""
    payload = {"ok": True, "dry_run": True, "ignored_fields": ["foo"]}
    session = FakeMCPSession(
        responses={"log_bodyweight": _FakeCallResult([_FakeTextBlock(json.dumps(payload))])}
    )
    client = _make_client(session)

    with structlog.testing.capture_logs() as captured:
        result = await client.log_bodyweight(weight=70.0)

    assert result["ignored_fields"] == ["foo"]
    assert any(
        entry.get("event") == "opengym_ignored_fields" and entry.get("log_level") == "warning"
        for entry in captured
    )


async def test_missing_token_raises_auth_error() -> None:
    """Calling real session without OPENGYM_TOKEN fails fast with OpenGymAuthError."""
    client = OpenGymClient(url="http://mcp.test/mcp", token="")
    with pytest.raises(OpenGymAuthError):
        await client.list_routines()


def test_format_exercise_search_results_escapes_html_and_limits_to_five() -> None:
    """Formatter escapes HTML, limits to 5 entries, and contains only text metadata."""
    exercises = [
        {
            "id": str(i),
            "name": f"Squat <{i}>",
            "target": "quads",
            "equipment": "barbell",
            "body_part": "upper legs",
        }
        for i in range(7)
    ]
    rendered = format_exercise_search_results("squat <test>", {"total": 7, "exercises": exercises})

    assert "squat &lt;test&gt;" in rendered
    assert "Squat &lt;0&gt;" in rendered
    assert "Squat &lt;4&gt;" in rendered
    assert "Squat &lt;5&gt;" not in rendered
    assert "<img" not in rendered


async def test_og_search_handler_prompts_usage_when_empty_query() -> None:
    """Calling /og_search without arguments returns usage instructions."""
    reply_mock = AsyncMock()
    update = MagicMock()
    update.effective_message = MagicMock()
    update.effective_message.reply_text = reply_mock

    context = MagicMock()
    context.args = []

    await og_search_handler(update, context)

    reply_mock.assert_awaited_once()
    assert "/og_search" in reply_mock.await_args.args[0]


async def test_og_search_handler_returns_formatted_results() -> None:
    """Calling /og_search squat calls OpenGymClient and replies with text-only results."""
    payload = {
        "total": 2,
        "exercises": [
            {
                "id": "1197",
                "name": "squat",
                "target": "quads",
                "equipment": "body weight",
                "body_part": "upper legs",
            }
        ],
    }
    session = FakeMCPSession(
        responses={"search_exercises": _FakeCallResult([_FakeTextBlock(json.dumps(payload))])}
    )
    client = _make_client(session)

    reply_mock = AsyncMock()
    update = MagicMock()
    update.effective_message = MagicMock()
    update.effective_message.reply_text = reply_mock

    context = MagicMock()
    context.args = ["squat"]
    context.application.bot_data = {"opengym_client": client}

    await og_search_handler(update, context)

    reply_mock.assert_awaited_once()
    sent: str = reply_mock.await_args.args[0]
    assert "squat" in sent
    assert "1197" in sent


@pytest.mark.integration
async def test_live_opengym_mcp_list_tools_and_search() -> None:
    """Integration test against live openGym MCP (runs only when OPENGYM_TOKEN is set)."""
    token = os.environ.get("OPENGYM_TOKEN", "").strip()
    url = os.environ.get("OPENGYM_MCP_URL", "http://mcp:3100/mcp").strip()
    if not token:
        pytest.skip("OPENGYM_TOKEN not set in environment")

    client = OpenGymClient(url=url, token=token)
    tools = await client.list_tools()
    tool_names = {t["name"] for t in tools}
    assert "search_exercises" in tool_names

    result = await client.search_exercises(query="squat", limit=1)
    assert isinstance(result.get("exercises"), list)
    assert len(result["exercises"]) == 1
