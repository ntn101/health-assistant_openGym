"""Unit tests for application configuration."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_settings_reads_env_vars_and_masks_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings parses env vars from .env schema and hides secret values in repr."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:secret-token-value")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "111111, 222222")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-secret-key")
    monkeypatch.setenv("OPENGYM_TOKEN", "ogt_secret_token")
    monkeypatch.setenv("GARMIN_PASSWORD", "garmin-secret-pass")
    monkeypatch.setenv("DEFAULT_TIMEZONE", "Asia/Ho_Chi_Minh")
    monkeypatch.setenv("CARDIO_MIRROR_TO_OPENGYM", "true")
    monkeypatch.setenv("LLM_DAILY_REQUEST_CAP", "250")
    monkeypatch.setenv("LOG_LEVEL", "debug")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.telegram_bot_token.get_secret_value() == "123456:secret-token-value"
    assert settings.telegram_allowed_user_ids == frozenset({111111, 222222})
    assert settings.default_timezone == "Asia/Ho_Chi_Minh"
    assert settings.timezone.key == "Asia/Ho_Chi_Minh"
    assert settings.cardio_mirror_to_opengym is True
    assert settings.llm_daily_request_cap == 250
    assert settings.log_level == "DEBUG"
    assert settings.database_path == Path("/data/assistant.db")

    rendered = repr(settings)
    assert "secret-token-value" not in rendered
    assert "gemini-secret-key" not in rendered
    assert "ogt_secret_token" not in rendered
    assert "garmin-secret-pass" not in rendered


def test_settings_single_allowed_user_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """Single integer user ID string parses into a 1-element frozenset."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:test")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "987654321")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.telegram_allowed_user_ids == frozenset({987654321})


@pytest.mark.parametrize("bad_ids", ["", "   ", "abc", "-5", "111,notanint"])
def test_settings_rejects_invalid_allowed_user_ids(
    monkeypatch: pytest.MonkeyPatch,
    bad_ids: str,
) -> None:
    """Empty, negative, or non-integer TELEGRAM_ALLOWED_USER_IDS raise ValidationError."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:test")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", bad_ids)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_settings_rejects_invalid_timezone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Invalid IANA timezone raises ValidationError."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:test")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "111")
    monkeypatch.setenv("DEFAULT_TIMEZONE", "Mars/Olympus_Mons")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]
