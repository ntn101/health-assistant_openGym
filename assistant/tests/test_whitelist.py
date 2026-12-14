"""Unit tests for /ping handler and Telegram whitelist filtering."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
import structlog
from telegram import Chat, Message, MessageEntity, Update, User
from telegram.ext import CommandHandler, MessageHandler

from app.bot.handlers import (
    format_pong_message,
    is_user_allowed,
    ping_handler,
    register_handlers,
    unauthorized_handler,
)
from app.config import Settings
from app.main import build_application


def _make_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:fake-token")
    monkeypatch.setenv("TELEGRAM_ALLOWED_USER_IDS", "1001,1002")
    monkeypatch.setenv("DEFAULT_TIMEZONE", "Asia/Ho_Chi_Minh")
    return Settings(_env_file=None)  # type: ignore[call-arg]


def _make_command_update(user_id: int, bot: object, text: str = "/ping") -> Update:
    user = User(id=user_id, first_name="Tester", is_bot=False)
    chat = Chat(id=user_id, type="private")
    entities = (
        (MessageEntity(type=MessageEntity.BOT_COMMAND, offset=0, length=len(text.split()[0])),)
        if text.startswith("/")
        else ()
    )
    message = Message(
        message_id=1,
        date=datetime(2026, 12, 14, 5, 0, 0, tzinfo=UTC),
        chat=chat,
        from_user=user,
        text=text,
        entities=entities,
    )
    message.set_bot(bot)  # type: ignore[arg-type]
    return Update(update_id=1, message=message)


def test_format_pong_message_converts_timezone() -> None:
    """UTC time is formatted into the configured user timezone."""
    utc_dt = datetime(2026, 12, 14, 5, 30, 45, tzinfo=UTC)
    result = format_pong_message(utc_dt, ZoneInfo("Asia/Ho_Chi_Minh"))
    assert result == "pong — 12:30:45 14/12/2026 (Asia/Ho_Chi_Minh)"


def test_is_user_allowed() -> None:
    """Whitelist helper accepts only matching user IDs."""
    allowed = frozenset({1001, 1002})
    assert is_user_allowed(1001, allowed) is True
    assert is_user_allowed(9999, allowed) is False
    assert is_user_allowed(None, allowed) is False


def test_whitelist_routes_allowed_and_blocks_unauthorized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allowed user matches /ping handler; unauthorized user matches only warning handler."""
    settings = _make_settings(monkeypatch)
    app = build_application(settings)
    handlers = app.handlers[0]
    ping_cmd = next(h for h in handlers if isinstance(h, CommandHandler))
    unauth_msg = next(
        h for h in handlers if isinstance(h, MessageHandler) and h.callback is unauthorized_handler
    )

    fake_bot = MagicMock()
    fake_bot.username = "health_assistant_bot"
    allowed_update = _make_command_update(user_id=1001, bot=fake_bot, text="/ping")
    blocked_update = _make_command_update(user_id=9999, bot=fake_bot, text="/ping")

    assert ping_cmd.check_update(allowed_update) is not False
    assert unauth_msg.check_update(allowed_update) is False

    assert ping_cmd.check_update(blocked_update) is False
    assert unauth_msg.check_update(blocked_update) is not False


async def test_ping_handler_replies_with_pong(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whitelisted /ping handler sends a pong reply with timezone."""
    settings = _make_settings(monkeypatch)
    reply_mock = AsyncMock()
    update = MagicMock()
    update.effective_message = MagicMock()
    update.effective_message.reply_text = reply_mock

    context = MagicMock()
    context.application.bot_data = {"settings": settings}

    await ping_handler(update, context)

    reply_mock.assert_awaited_once()
    sent_text: str = reply_mock.await_args.args[0]
    assert sent_text.startswith("pong — ")
    assert "(Asia/Ho_Chi_Minh)" in sent_text


async def test_unauthorized_handler_logs_warning_and_does_not_reply() -> None:
    """Unauthorized user receives no reply and emits a WARNING log without raw text."""
    reply_mock = AsyncMock()
    update = MagicMock()
    update.effective_user = User(id=9999, first_name="Stranger", is_bot=False)
    update.effective_chat = Chat(id=9999, type="private")
    update.effective_message = MagicMock()
    update.effective_message.text = "sensitive user text"
    update.effective_message.reply_text = reply_mock
    context = MagicMock()

    with structlog.testing.capture_logs() as captured:
        await unauthorized_handler(update, context)

    reply_mock.assert_not_awaited()
    assert len(captured) == 1
    log_entry = captured[0]
    assert log_entry["log_level"] == "warning"
    assert log_entry["event"] == "unauthorized_telegram_access"
    assert log_entry["user_id"] == 9999
    assert "sensitive user text" not in str(log_entry)


def test_register_handlers_attaches_phase_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    """register_handlers adds onboarding ConversationHandler, commands, and unauthorized guard."""
    settings = _make_settings(monkeypatch)
    app = build_application(settings)
    app.handlers.clear()
    register_handlers(app, settings)
    assert len(app.handlers[0]) == 16
