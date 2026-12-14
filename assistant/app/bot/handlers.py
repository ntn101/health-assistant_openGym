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
from app.integrations.opengym_mcp import OpenGymAuthError, OpenGymClient, OpenGymError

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


def format_exercise_search_results(query: str, payload: dict[str, Any]) -> str:
    """Format up to 5 openGym exercise search results as text-only HTML (no media)."""
    safe_query = html.escape(query)
    raw_exercises = payload.get("exercises")
    exercises: list[dict[str, Any]] = (
        [item for item in raw_exercises if isinstance(item, dict)][:5]
        if isinstance(raw_exercises, list)
        else []
    )
    if not exercises:
        return f"Không tìm thấy bài tập nào cho «{safe_query}»."

    total = payload.get("total")
    header = (
        f"<b>Kết quả openGym cho «{safe_query}»</b> (hiện {len(exercises)}/{total}):"
        if isinstance(total, int)
        else f"<b>Kết quả openGym cho «{safe_query}»</b>:"
    )
    lines = [header]
    for idx, ex in enumerate(exercises, start=1):
        name = html.escape(str(ex.get("name", "Không tên")))
        ex_id = html.escape(str(ex.get("id", "?")))
        meta_parts = [
            html.escape(str(ex[field]))
            for field in ("target", "equipment", "body_part")
            if ex.get(field)
        ]
        meta = f" — {', '.join(meta_parts)}" if meta_parts else ""
        lines.append(f"{idx}. <b>{name}</b>{meta} <code>[{ex_id}]</code>")

    return "\n".join(lines)


async def ping_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Reply with 'pong' and current local time for whitelisted users."""
    message = update.effective_message
    if message is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    tz = settings.timezone
    reply_text = format_pong_message(datetime.now(tz), tz)
    await message.reply_text(reply_text, parse_mode=ParseMode.HTML)


async def og_search_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Search openGym exercises and return up to 5 text-only matches."""
    message = update.effective_message
    if message is None:
        return

    query = " ".join(context.args or []).strip()
    if not query:
        await message.reply_text(
            "Cách dùng: <code>/og_search &lt;từ khóa&gt;</code>\n"
            "Ví dụ: <code>/og_search squat</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    client: OpenGymClient = context.application.bot_data["opengym_client"]
    try:
        payload = await client.search_exercises(query=query, limit=5)
    except OpenGymAuthError:
        logger.warning("opengym_search_auth_failed")
        await message.reply_text(
            "Không xác thực được với openGym MCP. Bạn kiểm tra lại OPENGYM_TOKEN nhé.",
            parse_mode=ParseMode.HTML,
        )
        return
    except OpenGymError as exc:
        logger.warning("opengym_search_failed", error=str(exc))
        await message.reply_text(
            "Không gọi được openGym MCP lúc này. Bạn thử lại sau vài giây nhé.",
            parse_mode=ParseMode.HTML,
        )
        return
    except Exception as exc:
        logger.exception("opengym_search_unexpected_error", error_type=type(exc).__name__)
        await message.reply_text(
            "Có lỗi kết nối tới openGym MCP. Bạn kiểm tra log assistant giúp mình nhé.",
            parse_mode=ParseMode.HTML,
        )
        return

    await message.reply_text(
        format_exercise_search_results(query, payload),
        parse_mode=ParseMode.HTML,
    )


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
    """Register Telegram handlers with whitelist filtering."""
    allowed_filter = filters.User(user_id=settings.telegram_allowed_user_ids)
    unauthorized_filter = filters.ALL & ~allowed_filter

    application.add_handler(CommandHandler("ping", ping_handler, filters=allowed_filter))
    application.add_handler(CommandHandler("og_search", og_search_handler, filters=allowed_filter))
    application.add_handler(MessageHandler(unauthorized_filter, unauthorized_handler))
