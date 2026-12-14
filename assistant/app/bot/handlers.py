"""Telegram command handlers and whitelist guard."""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from app.config import Settings

type BotApplication = Application[Any, Any, Any, Any, Any, Any]

logger = structlog.get_logger(__name__)


def is_user_allowed(user_id: int | None, allowed_user_ids: frozenset[int]) -> bool:
    """Return True if user_id is present in the allowed whitelist."""
    return user_id is not None and user_id in allowed_user_ids


def format_pong_message(now: datetime, tz: ZoneInfo) -> str:
    """Format the /ping reply with current local time in the user's timezone."""
    local_now = now.astimezone(tz)
    tz_label = html.escape(tz.key)
    return f"pong — {local_now.strftime('%H:%M:%S %d/%m/%Y')} ({tz_label})"


async def ping_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Reply with 'pong' and current local time for whitelisted users."""
    message = update.effective_message
    if message is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    tz = settings.timezone
    reply_text = format_pong_message(datetime.now(tz), tz)
    await message.reply_text(reply_text, parse_mode=ParseMode.HTML)


async def unauthorized_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ignore messages from non-whitelisted users and log a WARNING."""
    del context
    user = update.effective_user
    chat = update.effective_chat
    logger.warning(
        "unauthorized_telegram_access",
        user_id=user.id if user is not None else None,
        chat_id=chat.id if chat is not None else None,
    )


def register_handlers(application: BotApplication, settings: Settings) -> None:
    """Register all Phase 1 Telegram handlers with whitelist filtering."""
    allowed_filter = filters.User(user_id=settings.telegram_allowed_user_ids)
    unauthorized_filter = filters.ALL & ~allowed_filter

    application.add_handler(CommandHandler("ping", ping_handler, filters=allowed_filter))
    application.add_handler(MessageHandler(unauthorized_filter, unauthorized_handler))
