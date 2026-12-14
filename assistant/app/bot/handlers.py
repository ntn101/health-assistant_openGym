"""Telegram command handlers and whitelist guard."""

from __future__ import annotations

import html
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.agent.orchestrator import AgentOrchestrator
from app.agent.weekly_review import WeeklyReviewService
from app.bot.checklist_ui import (
    checklist_command,
    checklist_toggle_callback,
    evening_rpe_callback,
    morning_checkin_callback,
    pause_command,
    readiness_command,
    resume_command,
    week_command,
)
from app.bot.multimodal_handlers import (
    ask_command,
    garmin_screenshot_confirm_callback,
    photo_handler,
    photo_intent_callback,
    video_command,
    voice_handler,
)
from app.bot.onboarding import build_onboarding_handler
from app.config import Settings
from app.integrations.garmin import GarminAuthError, GarminConnectionError, GarminRateLimitError
from app.integrations.garmin_models import GarminSyncResult, RunActivity
from app.integrations.opengym_mcp import OpenGymAuthError, OpenGymClient, OpenGymError
from app.jobs.daily_jobs import (
    build_checklist_keyboard,
    format_checklist_progress,
    generate_and_persist_today_plan,
)
from app.jobs.garmin_sync import GarminSyncCoordinator, SyncCooldownError
from app.planner.models import DailyPlan
from app.storage.profile_repo import get_profile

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


def _format_sleep_duration(minutes: int | None) -> str:
    if minutes is None:
        return "—"
    hours, rem = divmod(minutes, 60)
    return f"{hours}g{rem:02d}p"


def _format_pace(pace_s_per_km: float | None) -> str:
    if pace_s_per_km is None or pace_s_per_km <= 0:
        return "—"
    total_s = int(round(pace_s_per_km))
    mins, secs = divmod(total_s, 60)
    return f"{mins}:{secs:02d}/km"


def _format_run_line(run: RunActivity) -> str:
    day_str = run.start.strftime("%d/%m")
    pace = _format_pace(run.avg_pace_s_per_km)
    hr_part = f" · HR {run.avg_hr} bpm" if run.avg_hr is not None else ""
    return (
        f"• {day_str}: {run.distance_km:.2f} km "
        f"({run.duration_min:.0f} phút, pace {pace}{hr_part})"
    )


def format_sync_summary(result: GarminSyncResult) -> str:
    """Format Garmin sync results as concise Vietnamese HTML (missing fields shown as '—')."""
    today = result.today_metrics
    yesterday = result.yesterday_metrics

    sleep_str = _format_sleep_duration(today.sleep_minutes)
    if today.sleep_score is not None:
        sleep_str = f"{sleep_str} (điểm {today.sleep_score}/100)"

    if today.hrv_last_night_ms is not None:
        hrv_parts = [f"{today.hrv_last_night_ms:.0f} ms"]
        if today.hrv_weekly_avg_ms is not None:
            hrv_parts.append(f"TB 7n: {today.hrv_weekly_avg_ms:.0f} ms")
        if today.hrv_status is not None:
            hrv_parts.append(html.escape(today.hrv_status))
        hrv_str = " · ".join(hrv_parts)
    else:
        hrv_str = "—"

    bb_str = f"{today.body_battery_morning}/100" if today.body_battery_morning is not None else "—"
    rhr_val = today.resting_hr if today.resting_hr is not None else yesterday.resting_hr
    rhr_str = f"{rhr_val} bpm" if rhr_val is not None else "—"

    today_steps_str = f"{today.steps:,}" if today.steps is not None else "—"
    if today.total_kcal is not None:
        act_part = f" (vận động {today.active_kcal:,})" if today.active_kcal is not None else ""
        today_kcal_str = f"{today.total_kcal:,} kcal{act_part}"
    elif today.active_kcal is not None:
        today_kcal_str = f"vận động {today.active_kcal:,} kcal"
    else:
        today_kcal_str = "—"
    today_stress_str = f"{today.stress_avg}/100" if today.stress_avg is not None else "—"

    steps_str = f"{yesterday.steps:,}" if yesterday.steps is not None else "—"
    if yesterday.total_kcal is not None:
        y_act = (
            f" (vận động {yesterday.active_kcal:,})" if yesterday.active_kcal is not None else ""
        )
        y_kcal_str = f"{yesterday.total_kcal:,} kcal{y_act}"
    else:
        y_kcal_str = "—"
    stress_str = f"{yesterday.stress_avg}/100" if yesterday.stress_avg is not None else "—"
    vo2_val = today.vo2max if today.vo2max is not None else yesterday.vo2max

    lines = [
        f"<b>Đồng bộ Garmin xong</b> ({today.day.strftime('%d/%m/%Y')})",
        "",
        "<b>Hôm nay (tính tới hiện tại):</b>",
        f"• Bước chân: {today_steps_str}",
        f"• Kcal tiêu thụ: {today_kcal_str}",
        f"• Giấc ngủ đêm qua: {sleep_str}",
        f"• HRV: {hrv_str}",
        f"• Body Battery sáng: {bb_str}",
        f"• Nhịp tim nghỉ (RHR): {rhr_str}",
        f"• Stress TB: {today_stress_str}",
        "",
        f"<b>Hôm qua ({yesterday.day.strftime('%d/%m')}):</b>",
        f"• Bước chân: {steps_str}",
        f"• Kcal tiêu thụ: {y_kcal_str}",
        f"• Stress TB: {stress_str}",
    ]
    if vo2_val is not None:
        lines.append(f"• VO2 max: {vo2_val:.1f}")

    lines.append("")
    if result.runs_7d:
        lines.append(f"<b>Chạy bộ 7 ngày qua ({len(result.runs_7d)} buổi):</b>")
        for run in result.runs_7d[:7]:
            lines.append(_format_run_line(run))
    else:
        lines.append("<b>Chạy bộ 7 ngày qua:</b> chưa ghi nhận buổi chạy nào.")

    if not result.has_overnight_sleep:
        lines.append("")
        lines.append(
            "<i>Lưu ý: chưa có dữ liệu giấc ngủ đêm qua "
            "(có thể đồng hồ chưa đồng bộ lên điện thoại).</i>"
        )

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


async def sync_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sync Garmin Connect data on demand with a 10-minute cooldown."""
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    coordinator: GarminSyncCoordinator = context.application.bot_data["garmin_sync"]

    try:
        result = await coordinator.sync_user(
            user_id=user.id,
            tz=settings.timezone,
            telegram_username=user.username,
            enforce_cooldown=True,
        )
    except SyncCooldownError as exc:
        wait_min = max(1, (exc.remaining_seconds + 59) // 60)
        await message.reply_text(
            f"Bạn vừa đồng bộ Garmin gần đây. Vui lòng đợi khoảng {wait_min} phút rồi thử lại nhé.",
            parse_mode=ParseMode.HTML,
        )
        return
    except GarminAuthError:
        logger.warning("garmin_sync_auth_failed", user_id=user.id)
        await message.reply_text(
            "Chưa đăng nhập Garmin hoặc token đã hết hạn.\n"
            "Bạn chạy lệnh sau trên máy chủ để đăng nhập lại:\n"
            "<code>docker compose run --rm -it assistant "
            "python -m app.integrations.garmin_login</code>",
            parse_mode=ParseMode.HTML,
        )
        return
    except GarminRateLimitError:
        logger.warning("garmin_sync_rate_limited", user_id=user.id)
        await message.reply_text(
            "Garmin đang giới hạn tốc độ truy cập (429). "
            "Mình tạm dừng để tránh bị chặn, bạn thử lại sau nhé.",
            parse_mode=ParseMode.HTML,
        )
        return
    except GarminConnectionError as exc:
        logger.warning("garmin_sync_connection_failed", user_id=user.id, error=str(exc))
        await message.reply_text(
            "Không kết nối được Garmin Connect lúc này. Bạn thử lại sau vài phút nhé.",
            parse_mode=ParseMode.HTML,
        )
        return

    await message.reply_text(
        format_sync_summary(result),
        parse_mode=ParseMode.HTML,
    )


_READINESS_BADGE: dict[str, str] = {
    "green": "🟢 Xanh",
    "yellow": "🟡 Vàng",
    "red": "🔴 Đỏ",
}


def format_daily_plan(plan: DailyPlan) -> str:
    """Format a deterministic DailyPlan into concise Vietnamese HTML for /today."""
    rd = plan.readiness
    badge = _READINESS_BADGE.get(rd.color, rd.color)
    conf_note = " (độ tin cậy thấp)" if rd.confidence == "low" else ""

    lines = [
        f"<b>Kế hoạch hôm nay ({plan.day.strftime('%d/%m/%Y')})</b>",
        f"<b>Readiness:</b> {badge} — {rd.score:.0f}/100{conf_note}",
    ]
    for reason in rd.reasons[:2]:
        lines.append(f"• {html.escape(reason)}")

    lines.append("")
    lines.append("<b>Vận động hôm nay:</b>")
    run = plan.run_session
    if run.session_type == "rest":
        lines.append(f"• Chạy bộ: {html.escape(run.title)}")
    else:
        km_str = f" (~{run.distance_km:.1f} km)" if run.distance_km else ""
        zone_str = run.target_hr_zone or run.target_rpe
        lines.append(
            f"• Chạy bộ: <b>{html.escape(run.title)}</b> — "
            f"{run.duration_min} phút{km_str} · {html.escape(zone_str)}"
        )

    if plan.strength_session is not None:
        st = plan.strength_session
        lines.append(
            f"• Sức mạnh/Mobility: <b>{html.escape(st.title)}</b> ({st.duration_min} phút)"
        )
        if st.rpe_cap is not None:
            lines.append(f"  <i>Giữ RPE ≤ {st.rpe_cap:.0f}, bỏ set cuối.</i>")

    if plan.scheduled_workouts:
        lines.append("")
        lines.append("<b>Khung giờ dự kiến:</b>")
        for item in plan.scheduled_workouts:
            if item.deferred or item.start_time is None:
                lines.append(f"• {html.escape(item.title)}: đề xuất dời ngày")
            else:
                lines.append(
                    f"• {item.start_time.strftime('%H:%M')} — "
                    f"{html.escape(item.title)} ({item.duration_min} phút)"
                )
            if item.adjusted_reason:
                lines.append(f"  <i>{html.escape(item.adjusted_reason)}</i>")

    lines.append("")
    lines.append(f"<b>Checklist ({len(plan.checklist)} mục):</b>")
    for chk in plan.checklist:
        due = f" ({chk.due_time.strftime('%H:%M')})" if chk.due_time is not None else ""
        lines.append(f"☐ {html.escape(chk.title)}{due}")

    if plan.notes:
        lines.append("")
        for note in plan.notes[:2]:
            lines.append(f"<i>Lưu ý: {html.escape(note)}</i>")

    return "\n".join(lines)


async def today_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display today's plan with interactive toggleable checklist buttons."""
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    if profile is None:
        await message.reply_text(
            "Bạn chưa có hồ sơ cá nhân. Gõ /start để thiết lập nhanh trước khi xem /today nhé!",
            parse_mode=ParseMode.HTML,
        )
        return

    today_local = datetime.now(profile.zone_info()).date()
    og_client: OpenGymClient | None = context.application.bot_data.get("opengym_client")
    generated = await generate_and_persist_today_plan(
        db_path=settings.database_path,
        opengym_client=og_client,
        user_id=user.id,
        today=today_local,
    )
    if generated is None:
        return
    plan, items = generated

    body = f"{format_daily_plan(plan)}\n\n{format_checklist_progress(items)}"
    await message.reply_text(
        body,
        parse_mode=ParseMode.HTML,
        reply_markup=build_checklist_keyboard(items),
    )


def _pending_action_keyboard(action_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Lưu", callback_data=f"pa:ok:{action_id}"),
                InlineKeyboardButton("✏️ Sửa", callback_data=f"pa:edit:{action_id}"),
                InlineKeyboardButton("❌ Bỏ", callback_data=f"pa:no:{action_id}"),
            ]
        ]
    )


async def _send_html_safe(
    message: Message,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Send Telegram HTML message, falling back to plain text if Gemini produced invalid tags."""
    try:
        await message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=reply_markup)
    except BadRequest:
        await message.reply_text(text, reply_markup=reply_markup)


async def chat_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Route all non-command text messages from allowed users to AgentOrchestrator."""
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or not message.text:
        return

    orchestrator: AgentOrchestrator | None = context.application.bot_data.get("agent_orchestrator")
    if orchestrator is None:
        await message.reply_text("Trợ lý AI chưa sẵn sàng lúc này. Bạn thử lại sau nhé.")
        return

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    tz = profile.zone_info() if profile is not None else settings.timezone
    today_local = datetime.now(tz).date()

    chat = update.effective_chat
    if chat is not None:
        try:
            await context.bot.send_chat_action(chat_id=chat.id, action=ChatAction.TYPING)
        except Exception:
            pass

    reply = await orchestrator.handle_message(
        user_id=user.id,
        user_text=message.text,
        today=today_local,
    )
    markup = (
        _pending_action_keyboard(reply.pending_action.id)
        if reply.pending_action is not None
        else None
    )
    await _send_html_safe(message, reply.text, reply_markup=markup)


async def pending_action_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle ✅ Lưu / ✏️ Sửa / ❌ Bỏ buttons for ADR-004 write confirmation."""
    query = update.callback_query
    user = update.effective_user
    if query is None or user is None or query.data is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    if not is_user_allowed(user.id, settings.telegram_allowed_user_ids):
        logger.warning("unauthorized_pending_action_callback", user_id=user.id)
        return

    await query.answer()
    parts = query.data.split(":", 2)
    if len(parts) != 3:
        return
    _, decision, action_id = parts

    orchestrator: AgentOrchestrator | None = context.application.bot_data.get("agent_orchestrator")
    if orchestrator is None:
        return

    if decision == "ok":
        result = await orchestrator.execute_pending_action(user_id=user.id, action_id=action_id)
        response_text = result.message
    elif decision == "edit":
        await orchestrator.cancel_pending_action(user_id=user.id, action_id=action_id)
        response_text = (
            "Đã hủy bản xem trước cũ. Bạn nhắn lại chi tiết muốn sửa "
            "(ví dụ đổi bài, đổi số hiệp/phút) để mình tạo bản mới nhé!"
        )
    else:
        response_text = await orchestrator.cancel_pending_action(
            user_id=user.id, action_id=action_id
        )

    if isinstance(query.message, Message):
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except BadRequest:
            pass
        await _send_html_safe(query.message, response_text)


async def review_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /review: run weekly review on demand with smart model + ADR-004 proposals."""
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    if profile is None:
        await message.reply_text("Bạn chưa có hồ sơ. Gõ /start để thiết lập trước nhé!")
        return

    review_service: WeeklyReviewService | None = context.application.bot_data.get(
        "weekly_review_service"
    )
    if review_service is None:
        await message.reply_text("Dịch vụ tổng kết tuần chưa sẵn sàng lúc này.")
        return

    chat = update.effective_chat
    if chat is not None:
        try:
            await context.bot.send_chat_action(chat_id=chat.id, action=ChatAction.TYPING)
        except Exception:
            pass

    today_local = datetime.now(profile.zone_info()).date()
    result = await review_service.generate_review(user_id=user.id, today=today_local)
    if result is None:
        await message.reply_text("Chưa đủ dữ liệu để tạo tổng kết tuần.")
        return

    await _send_html_safe(message, result.report_html)
    for proposal in result.pending_proposals:
        await _send_html_safe(
            message,
            proposal.preview_text,
            reply_markup=_pending_action_keyboard(proposal.id),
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

    application.add_handler(build_onboarding_handler(settings))
    application.add_handler(CommandHandler("ping", ping_handler, filters=allowed_filter))
    application.add_handler(CommandHandler("og_search", og_search_handler, filters=allowed_filter))
    application.add_handler(CommandHandler("sync", sync_handler, filters=allowed_filter))
    application.add_handler(CommandHandler("today", today_handler, filters=allowed_filter))
    application.add_handler(CommandHandler("checklist", checklist_command, filters=allowed_filter))
    application.add_handler(CommandHandler("readiness", readiness_command, filters=allowed_filter))
    application.add_handler(CommandHandler("week", week_command, filters=allowed_filter))
    application.add_handler(CommandHandler("pause", pause_command, filters=allowed_filter))
    application.add_handler(CommandHandler("resume", resume_command, filters=allowed_filter))
    application.add_handler(CommandHandler("ask", ask_command, filters=allowed_filter))
    application.add_handler(CommandHandler("video", video_command, filters=allowed_filter))
    application.add_handler(CommandHandler("review", review_command, filters=allowed_filter))
    application.add_handler(
        CallbackQueryHandler(pending_action_callback, pattern=r"^pa:(ok|edit|no):.+$")
    )
    application.add_handler(CallbackQueryHandler(checklist_toggle_callback, pattern=r"^chk:\d+$"))
    application.add_handler(
        CallbackQueryHandler(
            morning_checkin_callback, pattern=r"^ci:(fresh|normal|tired|sore|sick)$"
        )
    )
    application.add_handler(
        CallbackQueryHandler(evening_rpe_callback, pattern=r"^rpe:(?:[1-9]|10)$")
    )
    application.add_handler(
        CallbackQueryHandler(photo_intent_callback, pattern=r"^ph:(meal|garmin|other)$")
    )
    application.add_handler(
        CallbackQueryHandler(garmin_screenshot_confirm_callback, pattern=r"^gsc:(ok|no):.+$")
    )
    application.add_handler(MessageHandler(allowed_filter & filters.PHOTO, photo_handler))
    application.add_handler(MessageHandler(allowed_filter & filters.VOICE, voice_handler))
    application.add_handler(
        MessageHandler(allowed_filter & filters.TEXT & ~filters.COMMAND, chat_text_handler)
    )
    application.add_handler(MessageHandler(unauthorized_filter, unauthorized_handler))
