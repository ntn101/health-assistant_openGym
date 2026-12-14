"""Application configuration loaded from environment variables."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings loaded from `.env` and environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Telegram
    telegram_bot_token: SecretStr
    telegram_allowed_user_ids: Annotated[frozenset[int], NoDecode]

    # Gemini
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model_fast: str = "gemini-3.5-flash-lite"
    gemini_model_smart: str = "gemini-3.8-flash"
    llm_daily_request_cap: int = Field(default=300, ge=1)

    # openGym MCP
    opengym_mcp_url: str = "http://mcp:3100/mcp"
    opengym_token: SecretStr = SecretStr("")
    opengym_web_url: str = "http://localhost:8080"
    cardio_mirror_to_opengym: bool = False

    # Garmin Connect
    garmin_email: str = ""
    garmin_password: SecretStr = SecretStr("")
    garmin_token_dir: Path = Path("/data/garmin_tokens")

    # General
    default_timezone: str = "Asia/Ho_Chi_Minh"
    data_dir: Path = Path("/data")
    database_path: Path = Path("/data/assistant.db")
    log_level: str = "INFO"
    home_lat: float = Field(default=21.0285, ge=-90.0, le=90.0)
    home_lon: float = Field(default=105.8542, ge=-180.0, le=180.0)

    @field_validator("telegram_allowed_user_ids", mode="before")
    @classmethod
    def _parse_allowed_user_ids(cls, value: object) -> frozenset[int]:
        """Parse comma-separated or iterable Telegram user IDs into a non-empty frozenset."""
        if isinstance(value, int):
            if value <= 0:
                raise ValueError("TELEGRAM_ALLOWED_USER_IDS must contain positive integers")
            return frozenset({value})

        if isinstance(value, str):
            raw_items = [part.strip() for part in value.split(",") if part.strip()]
        elif isinstance(value, Iterable):
            raw_items = [str(item).strip() for item in value if str(item).strip()]
        else:
            raise ValueError("TELEGRAM_ALLOWED_USER_IDS must be a comma-separated string or list")

        if not raw_items:
            raise ValueError("TELEGRAM_ALLOWED_USER_IDS must contain at least one user ID")

        parsed: set[int] = set()
        for item in raw_items:
            try:
                user_id = int(item)
            except ValueError as exc:
                raise ValueError(f"Invalid Telegram user ID: {item!r}") from exc
            if user_id <= 0:
                raise ValueError(f"Telegram user ID must be positive: {user_id}")
            parsed.add(user_id)
        return frozenset(parsed)

    @field_validator("default_timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        """Ensure default_timezone is a valid IANA timezone name."""
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Invalid IANA timezone: {value!r}") from exc
        return value

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        """Normalize and validate log level name."""
        normalized = value.strip().upper()
        if normalized not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"Invalid log level: {value!r}")
        return normalized

    @property
    def timezone(self) -> ZoneInfo:
        """Return ZoneInfo for the configured default timezone."""
        return ZoneInfo(self.default_timezone)
