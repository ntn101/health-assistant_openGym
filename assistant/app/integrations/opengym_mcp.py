"""Typed async client for openGym MCP over Streamable HTTP."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any, Protocol

import httpx2
import structlog
from mcp import ClientSession, types
from mcp.client.streamable_http import (
    StreamableHTTPError,
    streamable_http_client,
)
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

logger = structlog.get_logger(__name__)

_TRANSIENT_ERRORS = (
    httpx2.TimeoutException,
    httpx2.ConnectError,
    httpx2.RemoteProtocolError,
    TimeoutError,
    ConnectionError,
)


class OpenGymError(Exception):
    """Base error for openGym MCP client failures."""


class OpenGymAuthError(OpenGymError):
    """Raised when the openGym ogt_ token is invalid, expired, or lacks scope."""


class OpenGymRateLimitError(OpenGymError):
    """Raised when openGym MCP returns HTTP 429 Too Many Requests."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class OpenGymToolError(OpenGymError):
    """Raised when an openGym MCP tool returns is_error=True."""

    def __init__(self, tool_name: str, detail: str) -> None:
        super().__init__(f"openGym tool '{tool_name}' failed: {detail}")
        self.tool_name = tool_name
        self.detail = detail


class MCPSessionProtocol(Protocol):
    """Minimal async MCP session interface for dependency injection and testing."""

    async def initialize(self) -> Any: ...

    async def list_tools(self) -> Any: ...

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any: ...


type SessionFactory = Callable[[], AbstractAsyncContextManager[MCPSessionProtocol]]


def _strip_none(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of payload with None values removed."""
    return {k: v for k, v in payload.items() if v is not None}


def _extract_text(content: list[Any]) -> str:
    """Extract the first text block from an MCP tool result content list."""
    for item in content:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            return text
    return ""


def _parse_tool_result(tool_name: str, result: Any) -> dict[str, Any]:
    """Parse an MCP CallToolResult into a dict, raising OpenGymToolError on tool failure."""
    is_error = bool(getattr(result, "is_error", False) or getattr(result, "isError", False))
    content = list(getattr(result, "content", []) or [])
    raw_text = _extract_text(content)

    if is_error:
        raise OpenGymToolError(tool_name, raw_text or "Unknown tool error")

    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        parsed: dict[str, Any] = structured
    elif not raw_text.strip():
        parsed = {}
    else:
        try:
            loaded = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise OpenGymError(f"Invalid JSON from openGym tool '{tool_name}'") from exc
        parsed = loaded if isinstance(loaded, dict) else {"items": loaded}

    ignored = parsed.get("ignored_fields")
    if isinstance(ignored, list) and ignored:
        logger.warning("opengym_ignored_fields", tool=tool_name, ignored_fields=ignored)

    return parsed


def _translate_http_error(exc: Exception) -> OpenGymError | None:
    """Map HTTP 401/403/429 transport errors to typed OpenGymError subclasses."""
    status_code: int | None = None
    retry_after: float | None = None

    if isinstance(exc, httpx2.HTTPStatusError):
        status_code = exc.response.status_code
        raw_ra = exc.response.headers.get("Retry-After")
        if raw_ra is not None:
            try:
                retry_after = float(raw_ra)
            except ValueError:
                retry_after = None
    elif isinstance(exc, StreamableHTTPError):
        code = getattr(exc, "status_code", None)
        status_code = int(code) if isinstance(code, int) else None

    if status_code in (401, 403):
        return OpenGymAuthError(f"openGym MCP authentication failed (HTTP {status_code})")
    if status_code == 429:
        return OpenGymRateLimitError(
            "openGym MCP rate limit exceeded (HTTP 429)",
            retry_after=retry_after,
        )
    return None


class OpenGymClient:
    """Stateless async client for openGym MCP over Streamable HTTP."""

    def __init__(
        self,
        url: str,
        token: str,
        *,
        timeout_seconds: float = 30.0,
        session_factory: SessionFactory | None = None,
    ) -> None:
        self._url = url
        self._token = token
        self._timeout = httpx2.Timeout(timeout_seconds)
        self._session_factory = session_factory

    @asynccontextmanager
    async def _open_session(self) -> AsyncIterator[MCPSessionProtocol]:
        """Open a short-lived initialized MCP session."""
        if self._session_factory is not None:
            async with self._session_factory() as session:
                await session.initialize()
                yield session
            return

        if not self._token:
            raise OpenGymAuthError("OPENGYM_TOKEN is not configured")

        headers = {"Authorization": f"Bearer {self._token}"}
        async with httpx2.AsyncClient(
            headers=headers,
            timeout=self._timeout,
            follow_redirects=True,
        ) as http_client:
            async with streamable_http_client(self._url, http_client=http_client) as (
                read_stream,
                write_stream,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    yield session

    @retry(
        retry=retry_if_exception_type(_TRANSIENT_ERRORS),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
        reraise=True,
    )
    async def list_tools(self) -> list[dict[str, Any]]:
        """List all openGym MCP tools available to the configured token."""
        try:
            async with self._open_session() as session:
                result = await session.list_tools()
        except Exception as exc:
            translated = _translate_http_error(exc)
            if translated is not None:
                raise translated from exc
            raise

        tools: list[Any] = list(getattr(result, "tools", []) or [])
        output: list[dict[str, Any]] = []
        for tool in tools:
            if isinstance(tool, types.Tool):
                output.append(tool.model_dump(mode="json", by_alias=True, exclude_none=True))
            elif isinstance(tool, dict):
                output.append(tool)
            else:
                output.append({"name": str(getattr(tool, "name", ""))})
        return output

    async def get_instructions(self) -> str:
        """Fetch server-provided MCP instructions returned during initialize."""
        if self._session_factory is not None:
            async with self._session_factory() as session:
                init_result = await session.initialize()
                return str(getattr(init_result, "instructions", "") or "")

        if not self._token:
            raise OpenGymAuthError("OPENGYM_TOKEN is not configured")

        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            async with httpx2.AsyncClient(
                headers=headers,
                timeout=self._timeout,
                follow_redirects=True,
            ) as http_client:
                async with streamable_http_client(self._url, http_client=http_client) as (
                    read_stream,
                    write_stream,
                ):
                    async with ClientSession(read_stream, write_stream) as session:
                        init_result = await session.initialize()
                        return str(init_result.instructions or "")
        except Exception as exc:
            translated = _translate_http_error(exc)
            if translated is not None:
                raise translated from exc
            raise

    @retry(
        retry=retry_if_exception_type(_TRANSIENT_ERRORS),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
        reraise=True,
    )
    async def _call_read(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute a read-only MCP tool with retry on transient network errors."""
        clean_args = _strip_none(arguments or {})
        try:
            async with self._open_session() as session:
                result = await session.call_tool(name, clean_args)
        except Exception as exc:
            translated = _translate_http_error(exc)
            if translated is not None:
                raise translated from exc
            raise
        return _parse_tool_result(name, result)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        is_write: bool = False,
    ) -> dict[str, Any]:
        """Dispatch a tool call to _call_write (no blind retry) or _call_read (with retry)."""
        if is_write:
            return await self._call_write(name, arguments or {})
        return await self._call_read(name, arguments)

    async def _call_write(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a mutating MCP tool once without blind retries."""
        clean_args = _strip_none(arguments)
        try:
            async with self._open_session() as session:
                result = await session.call_tool(name, clean_args)
        except Exception as exc:
            translated = _translate_http_error(exc)
            if translated is not None:
                raise translated from exc
            raise
        return _parse_tool_result(name, result)

    # --- Read tools ---

    async def search_exercises(
        self,
        *,
        query: str | None = None,
        body_part: str | None = None,
        equipment: str | None = None,
        category: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Search the openGym exercise library (text metadata only)."""
        return await self._call_read(
            "search_exercises",
            {
                "query": query,
                "body_part": body_part,
                "equipment": equipment,
                "category": category,
                "limit": limit,
            },
        )

    async def list_routines(self) -> dict[str, Any]:
        """List all user routines and folders."""
        return await self._call_read("list_routines")

    async def get_routine(self, routine_id: str) -> dict[str, Any]:
        """Fetch full details and revision of a routine."""
        return await self._call_read("get_routine", {"routine_id": routine_id})

    async def get_week_plan(self) -> dict[str, Any]:
        """Fetch the 7-day weekly routine schedule."""
        return await self._call_read("get_week_plan")

    async def preview_session(
        self,
        *,
        routine_id: str | None = None,
        date: str | None = None,
    ) -> dict[str, Any]:
        """Preview exact target weights/reps for a session after progression."""
        return await self._call_read(
            "preview_session",
            {"routine_id": routine_id, "date": date},
        )

    async def list_workouts(
        self,
        *,
        from_date: str | None = None,
        to_date: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """List logged workouts within an optional date range."""
        return await self._call_read(
            "list_workouts",
            {"from": from_date, "to": to_date, "limit": limit},
        )

    async def get_workout(
        self,
        *,
        workout_id: str | None = None,
        date: str | None = None,
    ) -> dict[str, Any]:
        """Fetch full details of a single logged workout by ID or date."""
        return await self._call_read(
            "get_workout",
            {"workout_id": workout_id, "date": date},
        )

    async def muscle_balance(
        self,
        *,
        period: str | None = None,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        """Fetch muscle volume balance across a period or date range."""
        return await self._call_read(
            "muscle_balance",
            {"period": period, "from": from_date, "to": to_date},
        )

    async def estimate_1rm(
        self,
        *,
        exercise_id: str | None = None,
        formula: str | None = None,
    ) -> dict[str, Any]:
        """Estimate 1RM progression for an exercise."""
        return await self._call_read(
            "estimate_1rm",
            {"exercise_id": exercise_id, "formula": formula},
        )

    async def list_favourites(self) -> dict[str, Any]:
        """List the user's starred favourite exercises."""
        return await self._call_read("list_favourites")

    async def get_bodyweight(
        self,
        *,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> dict[str, Any]:
        """Fetch body weight entries within an optional date range."""
        return await self._call_read(
            "get_bodyweight",
            {"from": from_date, "to": to_date},
        )

    # --- Write tools (all default dry_run=True per ADR-004) ---

    async def create_routine(
        self,
        *,
        name: str,
        exercises: list[dict[str, Any]],
        folder: str | None = None,
        note: str | None = None,
        policy: str | None = None,
        weekdays: list[int] | None = None,
        unit: str | None = None,
        speed_unit: str | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Create a routine (dry_run=True by default; confirm before saving)."""
        return await self._call_write(
            "create_routine",
            {
                "name": name,
                "exercises": exercises,
                "folder": folder,
                "note": note,
                "policy": policy,
                "weekdays": weekdays,
                "unit": unit,
                "speed_unit": speed_unit,
                "dry_run": dry_run,
            },
        )

    async def update_routine(
        self,
        *,
        routine_id: str,
        expected_revision: int,
        name: str | None = None,
        folder: str | None = None,
        note: str | None = None,
        exercises: list[dict[str, Any]] | None = None,
        add_exercises: list[dict[str, Any]] | None = None,
        policy: str | None = None,
        weekdays: list[int] | None = None,
        unit: str | None = None,
        speed_unit: str | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Update an existing routine with optimistic locking (dry_run=True by default)."""
        return await self._call_write(
            "update_routine",
            {
                "routine_id": routine_id,
                "expected_revision": expected_revision,
                "name": name,
                "folder": folder,
                "note": note,
                "exercises": exercises,
                "add_exercises": add_exercises,
                "policy": policy,
                "weekdays": weekdays,
                "unit": unit,
                "speed_unit": speed_unit,
                "dry_run": dry_run,
            },
        )

    async def log_workout(
        self,
        *,
        exercises: list[dict[str, Any]],
        date: str | None = None,
        start: str | None = None,
        duration_min: float | None = None,
        name: str | None = None,
        note: str | None = None,
        unit: str | None = None,
        speed_unit: str | None = None,
        allow_duplicate: bool | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Log a freestyle workout session (dry_run=True by default)."""
        return await self._call_write(
            "log_workout",
            {
                "exercises": exercises,
                "date": date,
                "start": start,
                "duration_min": duration_min,
                "name": name,
                "note": note,
                "unit": unit,
                "speed_unit": speed_unit,
                "allow_duplicate": allow_duplicate,
                "dry_run": dry_run,
            },
        )

    async def log_bodyweight(
        self,
        *,
        weight: float,
        unit: str | None = None,
        date: str | None = None,
        time: str | None = None,
        confirmed: bool | None = None,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Log a body weight entry (dry_run=True by default)."""
        return await self._call_write(
            "log_bodyweight",
            {
                "weight": weight,
                "unit": unit,
                "date": date,
                "time": time,
                "confirmed": confirmed,
                "dry_run": dry_run,
            },
        )
