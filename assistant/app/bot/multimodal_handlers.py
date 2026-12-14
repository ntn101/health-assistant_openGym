"""Telegram multimodal handlers: meal photos, Garmin screenshots, voice notes, and /ask search."""

from __future__ import annotations

import html
import uuid
from datetime import datetime
from typing import Any, cast

import structlog
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from app.agent.client import GeminiError
from app.agent.multimodal import GeminiMultimodalService, SearchAnswer
from app.agent.orchestrator import AgentOrchestrator
from app.config import Settings
from app.integrations.garmin_models import DailyMetrics
from app.integrations.opengym_mcp import OpenGymClient, OpenGymError
from app.storage.meal_repo import MealEstimate, save_meal
from app.storage.metrics_repo import upsert_daily_metrics
from app.storage.profile_repo import get_profile

logger = structlog.get_logger(__name__)

_MEAL_KEYWORDS = ("ăn", "bữa", "cơm", "phở", "bún", "sáng", "trưa", "tối", "calo", "meal", "food")
_GARMIN_KEYWORDS = ("garmin", "ngủ", "sleep", "hrv", "body battery", "rhr", "bước", "nhịp tim")
_PENDING_PHOTO_KEY = "pending_photo_payload"
_PENDING_GARMIN_KEY = "pending_garmin_screenshots"


def _is_allowed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user = update.effective_user
    settings: Settings = context.application.bot_data["settings"]
    allowed = user is not None and user.id in settings.telegram_allowed_user_ids
    if not allowed:
        logger.warning(
            "unauthorized_multimodal_access",
            user_id=user.id if user is not None else None,
        )
    return allowed


def classify_photo_caption(caption: str | None) -> str | None:
    """Return 'meal', 'garmin', or None if ambiguous."""
    if not caption:
        return None
    lower = caption.lower()
    if any(kw in lower for kw in _GARMIN_KEYWORDS):
        return "garmin"
    if any(kw in lower for kw in _MEAL_KEYWORDS):
        return "meal"
    return None


def format_meal_estimate_html(estimate: MealEstimate) -> str:
    """Format MealEstimate clearly labeled as an estimate (rule 40-health-safety)."""
    dishes_str = ", ".join(html.escape(d) for d in estimate.dishes)
    lines = [
        "<b>Ước lượng bữa ăn</b> <i>(chỉ mang tính ước lượng)</i>",
        f"• Món: {dishes_str}",
        f"• Khẩu phần: {html.escape(estimate.portion_summary)}",
        f"• Năng lượng ước lượng: <b>~{estimate.kcal_min}–{estimate.kcal_max} kcal</b>",
        f"• Đạm ước lượng: <b>~{estimate.protein_g:.0f} g</b>",
    ]
    if estimate.notes:
        lines.append(f"• Gợi ý: {html.escape(estimate.notes)}")
    lines.append("")
    lines.append("Đã lưu vào nhật ký bữa ăn hôm nay để tổng hợp buổi tối.")
    return "\n".join(lines)


def format_garmin_screenshot_preview(metrics: DailyMetrics) -> str:
    """Format extracted Garmin screenshot DailyMetrics for explicit user confirmation."""
    sleep_m = metrics.sleep_minutes if metrics.sleep_minutes is not None else "—"
    bb = metrics.body_battery_morning if metrics.body_battery_morning is not None else "—"
    rhr = metrics.resting_hr if metrics.resting_hr is not None else "—"
    lines = [
        f"<b>Bản xem trước dữ liệu Garmin từ ảnh ({metrics.day.strftime('%d/%m/%Y')})</b>",
        f"• Điểm ngủ: {metrics.sleep_score if metrics.sleep_score is not None else '—'}",
        f"• Thời lượng ngủ: {sleep_m} phút",
        f"• HRV: {metrics.hrv_last_night_ms if metrics.hrv_last_night_ms is not None else '—'} ms",
        f"• Body Battery: {bb}",
        f"• Nhịp tim nghỉ (RHR): {rhr} bpm",
        f"• Bước chân: {metrics.steps if metrics.steps is not None else '—'}",
        "",
        "Số liệu trên đã đúng chưa? Bấm <b>Lưu</b> để cập nhật vào lịch sử Garmin nhé.",
    ]
    return "\n".join(lines)


def format_search_answer_html(answer: SearchAnswer) -> str:
    """Format grounded Google Search answer with source links."""
    lines = [answer.text or "Mình chưa tìm thấy thông tin phù hợp."]
    if answer.sources:
        lines.append("")
        lines.append("<b>Nguồn tham khảo:</b>")
        for src in answer.sources[:4]:
            safe_title = html.escape(src.title[:80])
            safe_url = html.escape(src.url, quote=True)
            lines.append(f'• <a href="{safe_url}">{safe_title}</a>')
    return "\n".join(lines)


async def _process_meal_image(
    *,
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    image_bytes: bytes,
    caption: str,
) -> None:
    settings: Settings = context.application.bot_data["settings"]
    service: GeminiMultimodalService = context.application.bot_data["multimodal_service"]
    profile = await get_profile(settings.database_path, user_id=user_id)
    tz = profile.zone_info() if profile is not None else settings.timezone
    now_local = datetime.now(tz)

    try:
        estimate = await service.analyze_meal_photo(
            user_id=user_id,
            day=now_local.date(),
            image_bytes=image_bytes,
            caption=caption,
        )
    except (GeminiError, Exception) as exc:
        logger.warning("meal_photo_analysis_failed", user_id=user_id, error=str(exc))
        await message.reply_text("Mình chưa đọc được ảnh bữa ăn lúc này. Bạn thử gửi lại nhé.")
        return

    await save_meal(
        settings.database_path,
        user_id=user_id,
        estimate=estimate,
        logged_at=now_local,
    )
    await message.reply_text(format_meal_estimate_html(estimate), parse_mode=ParseMode.HTML)


async def _process_garmin_image(
    *,
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    image_bytes: bytes,
) -> None:
    settings: Settings = context.application.bot_data["settings"]
    service: GeminiMultimodalService = context.application.bot_data["multimodal_service"]
    profile = await get_profile(settings.database_path, user_id=user_id)
    tz = profile.zone_info() if profile is not None else settings.timezone
    today_local = datetime.now(tz).date()

    try:
        metrics = await service.extract_daily_metrics(
            image_bytes=image_bytes,
            mime_type="image/jpeg",
            target_day=today_local,
            user_id=user_id,
        )
    except (GeminiError, Exception) as exc:
        logger.warning("garmin_screenshot_extract_failed", user_id=user_id, error=str(exc))
        await message.reply_text("Mình chưa đọc được ảnh màn hình Garmin. Bạn chụp rõ hơn nhé.")
        return

    token = uuid.uuid4().hex[:10]
    store: dict[str, tuple[int, DailyMetrics]] = context.application.bot_data.setdefault(
        _PENDING_GARMIN_KEY, {}
    )
    store[token] = (user_id, metrics)
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Lưu dữ liệu Garmin", callback_data=f"gsc:ok:{token}"),
                InlineKeyboardButton("❌ Bỏ", callback_data=f"gsc:no:{token}"),
            ]
        ]
    )
    await message.reply_text(
        format_garmin_screenshot_preview(metrics),
        parse_mode=ParseMode.HTML,
        reply_markup=kb,
    )


async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle incoming photos: auto-route by caption or ask Bữa ăn / Ảnh Garmin / Khác."""
    if not _is_allowed(update, context):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or not message.photo:
        return

    chat = update.effective_chat
    if chat is not None:
        try:
            await context.bot.send_chat_action(chat_id=chat.id, action=ChatAction.TYPING)
        except Exception:
            pass

    largest = message.photo[-1]
    tg_file = await largest.get_file()
    image_bytes = bytes(await tg_file.download_as_bytearray())
    caption = message.caption or ""

    intent = classify_photo_caption(caption)
    if intent == "meal":
        await _process_meal_image(
            message=message,
            context=context,
            user_id=user.id,
            image_bytes=image_bytes,
            caption=caption,
        )
        return
    if intent == "garmin":
        await _process_garmin_image(
            message=message,
            context=context,
            user_id=user.id,
            image_bytes=image_bytes,
        )
        return

    user_data = cast(dict[str, Any], context.user_data)
    user_data[_PENDING_PHOTO_KEY] = {"bytes": image_bytes, "caption": caption}
    kb = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🍽️ Bữa ăn", callback_data="ph:meal"),
                InlineKeyboardButton("⌚ Ảnh Garmin", callback_data="ph:garmin"),
                InlineKeyboardButton("❓ Khác", callback_data="ph:other"),
            ]
        ]
    )
    await message.reply_text("Ảnh này là gì để mình xử lý đúng nhé?", reply_markup=kb)


async def photo_intent_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Bữa ăn / Ảnh Garmin / Khác photo classification buttons."""
    if not _is_allowed(update, context):
        return
    query = update.callback_query
    user = update.effective_user
    if query is None or user is None or query.data is None:
        return
    await query.answer()

    user_data = cast(dict[str, Any], context.user_data)
    payload = user_data.pop(_PENDING_PHOTO_KEY, None)
    if not isinstance(payload, dict) or not isinstance(query.message, Message):
        return

    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except BadRequest:
        pass

    choice = query.data.removeprefix("ph:")
    image_bytes: bytes = payload["bytes"]
    caption: str = str(payload.get("caption") or "")

    if choice == "meal":
        await _process_meal_image(
            message=query.message,
            context=context,
            user_id=user.id,
            image_bytes=image_bytes,
            caption=caption,
        )
    elif choice == "garmin":
        await _process_garmin_image(
            message=query.message,
            context=context,
            user_id=user.id,
            image_bytes=image_bytes,
        )
    else:
        await query.message.reply_text(
            "Hiện mình hỗ trợ đọc ảnh bữa ăn và ảnh chụp màn hình Garmin Connect. "
            "Nếu cần hỏi thêm, bạn nhắn trực tiếp cho mình nhé!"
        )


async def garmin_screenshot_confirm_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """Confirm or discard DailyMetrics(source='screenshot') extracted from an image."""
    if not _is_allowed(update, context):
        return
    query = update.callback_query
    user = update.effective_user
    if query is None or user is None or query.data is None:
        return
    await query.answer()

    parts = query.data.split(":", 2)
    if len(parts) != 3:
        return
    _, decision, token = parts

    store: dict[str, tuple[int, DailyMetrics]] = context.application.bot_data.get(
        _PENDING_GARMIN_KEY, {}
    )
    entry = store.pop(token, None)
    if not isinstance(query.message, Message):
        return

    try:
        await query.message.edit_reply_markup(reply_markup=None)
    except BadRequest:
        pass

    if entry is None or entry[0] != user.id:
        await query.message.reply_text("Bản xem trước ảnh Garmin đã hết hạn hoặc không hợp lệ.")
        return

    if decision == "ok":
        settings: Settings = context.application.bot_data["settings"]
        await upsert_daily_metrics(settings.database_path, user_id=user.id, metrics=entry[1])
        await query.message.reply_text(
            "✅ Đã lưu chỉ số Garmin từ ảnh chụp màn hình! "
            "Gõ /today hoặc /readiness để xem cập nhật."
        )
    else:
        await query.message.reply_text("Đã bỏ qua, không lưu dữ liệu từ ảnh.")


async def voice_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Transcribe Telegram ogg/opus voice note via Gemini and route into AgentOrchestrator."""
    if not _is_allowed(update, context):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or message.voice is None:
        return

    chat = update.effective_chat
    if chat is not None:
        try:
            await context.bot.send_chat_action(chat_id=chat.id, action=ChatAction.TYPING)
        except Exception:
            pass

    settings: Settings = context.application.bot_data["settings"]
    service: GeminiMultimodalService = context.application.bot_data["multimodal_service"]
    orchestrator: AgentOrchestrator = context.application.bot_data["agent_orchestrator"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    tz = profile.zone_info() if profile is not None else settings.timezone
    today_local = datetime.now(tz).date()

    tg_file = await message.voice.get_file()
    audio_bytes = bytes(await tg_file.download_as_bytearray())

    try:
        transcript = await service.transcribe_voice(
            user_id=user.id,
            day=today_local,
            audio_bytes=audio_bytes,
            mime_type=message.voice.mime_type or "audio/ogg",
        )
    except (GeminiError, Exception) as exc:
        logger.warning("voice_transcription_failed", user_id=user.id, error=str(exc))
        await message.reply_text("Mình chưa nghe rõ tin nhắn thoại lúc này. Bạn thử lại nhé.")
        return

    if not transcript:
        await message.reply_text("Mình chưa nghe rõ nội dung thoại. Bạn nói lại giúp mình nhé.")
        return

    reply = await orchestrator.handle_message(
        user_id=user.id,
        user_text=transcript,
        today=today_local,
    )
    prefix = f"<i>Mình nghe bạn nói:</i> «{html.escape(transcript)}»\n\n"
    markup = (
        InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "✅ Lưu", callback_data=f"pa:ok:{reply.pending_action.id}"
                    ),
                    InlineKeyboardButton(
                        "✏️ Sửa", callback_data=f"pa:edit:{reply.pending_action.id}"
                    ),
                    InlineKeyboardButton("❌ Bỏ", callback_data=f"pa:no:{reply.pending_action.id}"),
                ]
            ]
        )
        if reply.pending_action is not None
        else None
    )
    try:
        await message.reply_text(
            prefix + reply.text,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )
    except BadRequest:
        await message.reply_text(
            f"Mình nghe bạn nói: {transcript}\n\n{reply.text}",
            reply_markup=markup,
        )


def format_video_guide_html(
    exercise_title: str,
    meta_line: str,
    answer: SearchAnswer,
) -> str:
    """Format exercise text metadata + form cues + YouTube/web tutorial links."""
    lines = [f"<b>Hướng dẫn động tác: {html.escape(exercise_title)}</b>"]
    if meta_line:
        lines.append(f"<i>{html.escape(meta_line)}</i>")
    lines.append("")
    lines.append(answer.text or "Chưa tìm thấy hướng dẫn chi tiết.")

    if answer.sources:
        # Prioritize YouTube sources first so Telegram shows inline video preview
        yt_sources = [
            s for s in answer.sources if "youtube.com" in s.url or "youtu.be" in s.url
        ]
        other_sources = [s for s in answer.sources if s not in yt_sources]
        ordered = (yt_sources + other_sources)[:3]
        lines.append("")
        lines.append("<b>Video / Nguồn xem động tác:</b>")
        for src in ordered:
            safe_title = html.escape(src.title[:80])
            safe_url = html.escape(src.url, quote=True)
            lines.append(f'▶️ <a href="{safe_url}">{safe_title}</a>')
    return "\n".join(lines)


async def video_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /video <exercise>: lookup openGym text metadata + find public YouTube tutorial."""
    if not _is_allowed(update, context):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    query = " ".join(context.args or []).strip()
    if not query:
        await message.reply_text(
            "Cách dùng: <code>/video &lt;tên bài tập&gt;</code>\n"
            "Ví dụ: <code>/video romanian deadlift</code> hoặc <code>/video plank</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    chat = update.effective_chat
    if chat is not None:
        try:
            await context.bot.send_chat_action(chat_id=chat.id, action=ChatAction.TYPING)
        except Exception:
            pass

    settings: Settings = context.application.bot_data["settings"]
    service: GeminiMultimodalService = context.application.bot_data["multimodal_service"]
    og_client: OpenGymClient | None = context.application.bot_data.get("opengym_client")
    profile = await get_profile(settings.database_path, user_id=user.id)
    tz = profile.zone_info() if profile is not None else settings.timezone
    today_local = datetime.now(tz).date()

    # Look up canonical name & text-only metadata from openGym (no media per ADR-006)
    canonical_name = query
    meta_line = ""
    if og_client is not None:
        try:
            payload = await og_client.search_exercises(query=query, limit=1)
            exercises = payload.get("exercises")
            if isinstance(exercises, list) and exercises and isinstance(exercises[0], dict):
                first = exercises[0]
                if first.get("name"):
                    canonical_name = str(first["name"])
                meta_parts = [
                    str(first[f]) for f in ("target", "equipment", "body_part") if first.get(f)
                ]
                meta_line = " · ".join(meta_parts)
        except OpenGymError:
            pass

    try:
        answer = await service.find_exercise_video(
            user_id=user.id,
            day=today_local,
            exercise_name=canonical_name,
        )
    except GeminiError as exc:
        logger.warning("video_command_failed", user_id=user.id, error=str(exc))
        await message.reply_text("Mình tạm không tìm được video lúc này. Bạn thử lại sau nhé.")
        return

    formatted = format_video_guide_html(canonical_name, meta_line, answer)
    try:
        await message.reply_text(formatted, parse_mode=ParseMode.HTML)
    except BadRequest:
        await message.reply_text(f"{canonical_name}\n\n{answer.text}")


async def ask_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /ask <question>: answer knowledge questions with Google Search grounding."""
    if not _is_allowed(update, context):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    question = " ".join(context.args or []).strip()
    if not question:
        await message.reply_text(
            "Cách dùng: <code>/ask &lt;câu hỏi kiến thức&gt;</code>\n"
            "Ví dụ: <code>/ask lịch giải chạy Hà Nội tháng 11</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    chat = update.effective_chat
    if chat is not None:
        try:
            await context.bot.send_chat_action(chat_id=chat.id, action=ChatAction.TYPING)
        except Exception:
            pass

    settings: Settings = context.application.bot_data["settings"]
    service: GeminiMultimodalService = context.application.bot_data["multimodal_service"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    tz = profile.zone_info() if profile is not None else settings.timezone
    today_local = datetime.now(tz).date()

    try:
        answer = await service.answer_with_search(
            user_id=user.id,
            day=today_local,
            question=question,
        )
    except GeminiError as exc:
        logger.warning("ask_google_search_failed", user_id=user.id, error=str(exc))
        await message.reply_text("Mình tạm không tra cứu được lúc này. Bạn thử lại sau nhé.")
        return

    formatted = format_search_answer_html(answer)
    try:
        await message.reply_text(
            formatted,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except BadRequest:
        await message.reply_text(answer.text)
