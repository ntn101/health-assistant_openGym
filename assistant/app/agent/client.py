"""Async Gemini API client (google-genai) with retry, usage tracking, and daily cap (ADR-008)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol

import structlog
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.storage.agent_repo import get_daily_llm_requests, increment_llm_usage

logger = structlog.get_logger(__name__)


class GeminiError(RuntimeError):
    """Base error for Gemini client failures."""


class GeminiDailyCapError(GeminiError):
    """Raised when the user reaches LLM_DAILY_REQUEST_CAP for the day."""


class GeminiQuotaExceededError(GeminiError):
    """Raised when Gemini API returns 429/quota exhaustion after retries."""


@dataclass(frozen=True)
class ToolCallRequest:
    """Normalized function call requested by Gemini."""

    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GroundingSource:
    """Web citation returned by Gemini Google Search grounding."""

    title: str
    url: str


@dataclass(frozen=True)
class GeminiTurnResponse:
    """Normalized response from a single Gemini generate_content call."""

    text: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    raw_content: Any = None
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    sources: list[GroundingSource] = field(default_factory=list)


class GeminiClientProtocol(Protocol):
    """Minimal async interface for GeminiClient (enables FakeGeminiClient in unit tests)."""

    async def generate(
        self,
        *,
        user_id: int,
        day: date,
        contents: list[Any],
        system_instruction: str,
        model: str | None = None,
        function_declarations: list[types.FunctionDeclaration] | None = None,
        response_schema: type[BaseModel] | None = None,
        use_google_search: bool = False,
        temperature: float = 0.4,
    ) -> GeminiTurnResponse: ...


def _is_retryable_gemini_error(exc: BaseException) -> bool:
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        return code in (429, 500, 502, 503, 504)
    return isinstance(exc, (TimeoutError, ConnectionError))


class GeminiClient:
    """Async google-genai wrapper with tenacity backoff, llm_usage logging, and daily cap."""

    def __init__(
        self,
        *,
        api_key: str,
        default_model_fast: str,
        default_model_smart: str,
        db_path: Path,
        daily_request_cap: int = 300,
    ) -> None:
        self._api_key = api_key
        self._model_fast = default_model_fast
        self._model_smart = default_model_smart
        self._db_path = db_path
        self._daily_cap = daily_request_cap
        self._client: genai.Client | None = genai.Client(api_key=api_key) if api_key else None

    @property
    def model_fast(self) -> str:
        return self._model_fast

    @property
    def model_smart(self) -> str:
        return self._model_smart

    async def generate(
        self,
        *,
        user_id: int,
        day: date,
        contents: list[Any],
        system_instruction: str,
        model: str | None = None,
        function_declarations: list[types.FunctionDeclaration] | None = None,
        response_schema: type[BaseModel] | None = None,
        use_google_search: bool = False,
        temperature: float = 0.4,
    ) -> GeminiTurnResponse:
        """Invoke Gemini asynchronously with daily cap check, retry, and usage accounting."""
        if self._client is None:
            raise GeminiError("GEMINI_API_KEY chưa được cấu hình.")

        used_today = await get_daily_llm_requests(self._db_path, user_id=user_id, day=day)
        if used_today >= self._daily_cap:
            logger.warning(
                "gemini_daily_cap_reached",
                user_id=user_id,
                used_today=used_today,
                cap=self._daily_cap,
            )
            raise GeminiDailyCapError(
                f"Đã chạm giới hạn {self._daily_cap} lượt AI hôm nay."
            )

        target_model = model or self._model_fast
        config_kwargs: dict[str, Any] = {
            "system_instruction": system_instruction,
            "temperature": temperature,
            "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
        }
        if use_google_search:
            config_kwargs["tools"] = [types.Tool(google_search=types.GoogleSearch())]
        elif function_declarations:
            config_kwargs["tools"] = [types.Tool(function_declarations=function_declarations)]
        if response_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = response_schema

        config = types.GenerateContentConfig(**config_kwargs)

        try:
            response = await self._call_with_retry(
                model=target_model,
                contents=contents,
                config=config,
            )
        except genai_errors.APIError as exc:
            code = getattr(exc, "code", None)
            logger.warning(
                "gemini_api_error",
                user_id=user_id,
                model=target_model,
                status_code=code,
            )
            if code == 429:
                raise GeminiQuotaExceededError("Gemini API tạm hết hạn mức (429).") from exc
            raise GeminiError(f"Lỗi Gemini API (mã {code}).") from exc

        usage = getattr(response, "usage_metadata", None)
        input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)

        await increment_llm_usage(
            self._db_path,
            user_id=user_id,
            day=day,
            model=target_model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

        tool_calls: list[ToolCallRequest] = []
        raw_calls = getattr(response, "function_calls", None) or []
        for call in raw_calls:
            call_name = getattr(call, "name", None)
            call_args = getattr(call, "args", None) or {}
            if isinstance(call_name, str) and call_name:
                tool_calls.append(
                    ToolCallRequest(
                        name=call_name,
                        args=dict(call_args) if isinstance(call_args, dict) else {},
                    )
                )

        text_parts: list[str] = []
        raw_content: Any = None
        candidates = getattr(response, "candidates", None) or []
        if candidates:
            raw_content = getattr(candidates[0], "content", None)
            parts = getattr(raw_content, "parts", None) or []
            for part in parts:
                part_text = getattr(part, "text", None)
                if isinstance(part_text, str) and part_text:
                    text_parts.append(part_text)

        text = "".join(text_parts).strip()
        if not text and not tool_calls:
            fallback_text = getattr(response, "text", None)
            if isinstance(fallback_text, str):
                text = fallback_text.strip()

        sources: list[GroundingSource] = []
        if candidates:
            gm = getattr(candidates[0], "grounding_metadata", None)
            chunks = getattr(gm, "grounding_chunks", None) or []
            seen_urls: set[str] = set()
            for chunk in chunks:
                web = getattr(chunk, "web", None)
                url = getattr(web, "uri", None)
                title = getattr(web, "title", None) or url
                if isinstance(url, str) and url and url not in seen_urls:
                    seen_urls.add(url)
                    sources.append(GroundingSource(title=str(title), url=url))

        return GeminiTurnResponse(
            text=text,
            tool_calls=tool_calls,
            raw_content=raw_content,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model=target_model,
            sources=sources,
        )

    @retry(
        reraise=True,
        stop=stop_after_attempt(4),
        wait=wait_exponential(multiplier=2, min=2, max=8),
        retry=retry_if_exception(_is_retryable_gemini_error),
    )
    async def _call_with_retry(
        self,
        *,
        model: str,
        contents: list[Any],
        config: types.GenerateContentConfig,
    ) -> Any:
        assert self._client is not None
        return await self._client.aio.models.generate_content(
            model=model,
            contents=contents,
            config=config,
        )
