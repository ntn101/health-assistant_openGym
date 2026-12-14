"""Interactive checklist, check-in, RPE, and daily commands (/checklist, /readiness, /week...)."""

from __future__ import annotations

import html
from datetime import date, datetime, timedelta
from typing import Any

import structlog
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from app.config import Settings
from app.integrations.opengym_mcp import OpenGymClient
from app.jobs.daily_jobs import (
    build_checkin_keyboard,
    build_checklist_keyboard,
    format_checklist_progress,
    generate_and_persist_today_plan,
)
from app.planner.models import DailyPlan, MorningCheckIn, WeeklyRunPlan
from app.planner.running import plan_weekly_running
from app.planner.strength import _extract_opengym_routine_for_day
from app.storage.agent_repo import create_pending_action
from app.storage.metrics_repo import list_run_activities
from app.storage.plan_repo import (
    PersistedChecklistItem,
    get_daily_plan,
    list_checklist_items,
    set_user_paused,
    toggle_checklist_item,
)
from app.storage.profile_repo import get_profile

logger = structlog.get_logger(__name__)

_DAY_VN: dict[int, str] = {
    1: "Thứ 2",
    2: "Thứ 3",
    3: "Thứ 4",
    4: "Thứ 5",
    5: "Thứ 6",
    6: "Thứ 7",
    7: "Chủ nhật",
}

_CHECKIN_PRESETS: dict[str, tuple[str, MorningCheckIn]] = {
    "fresh": ("Khỏe, sẵn sàng", MorningCheckIn(energy=5, soreness=1)),
    "normal": ("Bình thường", MorningCheckIn(energy=3, soreness=2)),
    "tired": ("Hơi mệt", MorningCheckIn(energy=2, soreness=3)),
    "sore": ("Đau mỏi nhiều", MorningCheckIn(energy=2, soreness=5)),
    "sick": (
        "Đang ốm / đau ≥ 4/10",
        MorningCheckIn(energy=1, soreness=4, pain_score=4, is_sick=True),
    ),
}


def _is_allowed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user = update.effective_user
    settings: Settings = context.application.bot_data["settings"]
    allowed = user is not None and user.id in settings.telegram_allowed_user_ids
    if not allowed:
        logger.warning(
            "unauthorized_checklist_access",
            user_id=user.id if user is not None else None,
        )
    return allowed


def format_checklist_message(items: list[PersistedChecklistItem], day: date) -> str:
    """Format standalone /checklist header + progress footer."""
    return (
        f"<b>Checklist ngày {day.strftime('%d/%m/%Y')}</b>\n\n"
        f"{format_checklist_progress(items)}"
    )


def format_readiness_message(plan: DailyPlan) -> str:
    """Format /readiness detail with score, reasons, and quick check-in prompt."""
    badges = {"green": "🟢 Xanh", "yellow": "🟡 Vàng", "red": "🔴 Đỏ"}
    rd = plan.readiness
    badge = badges.get(rd.color, rd.color)
    conf = "thấp (thiếu dữ liệu)" if rd.confidence == "low" else "cao"

    lines = [
        f"<b>Điểm sẵn sàng hôm nay ({plan.day.strftime('%d/%m/%Y')})</b>",
        f"• Mức: <b>{badge}</b> — <b>{rd.score:.0f}/100</b> (độ tin cậy {conf})",
    ]
    for reason in rd.reasons:
        lines.append(f"• {html.escape(reason)}")

    lines.append("")
    lines.append("Cập nhật cảm nhận sáng nay (tính lại readiness ngay):")
    return "\n".join(lines)


def format_week_plan_message(
    weekly_runs: WeeklyRunPlan,
    opengym_week_plan: dict[str, Any] | None,
    today: date,
) -> str:
    """Format 7-day combined running + openGym strength schedule for /week."""
    phase_labels = {
        "base": "Nền tảng (Base)",
        "build": "Tăng tải (Build)",
        "peak": "Đỉnh tải (Peak)",
        "taper": "Giảm tải trước giải (Taper)",
        "deload": "Tuần giảm tải (Deload)",
    }
    phase_str = phase_labels.get(weekly_runs.phase, weekly_runs.phase)
    lines = [
        f"<b>Kế hoạch 7 ngày (tuần từ {weekly_runs.week_start.strftime('%d/%m')})</b>",
        f"• Giai đoạn: {html.escape(phase_str)} · "
        f"Mục tiêu chạy: <b>{weekly_runs.target_weekly_km:.1f} km</b>",
        "",
    ]

    for session in weekly_runs.sessions:
        day_date = weekly_runs.week_start + timedelta(days=session.day_of_week - 1)
        marker = " 👈" if day_date == today else ""
        day_label = f"{_DAY_VN[session.day_of_week]} ({day_date.strftime('%d/%m')})"

        if session.session_type == "rest":
            run_part = "Nghỉ chạy"
        else:
            km_part = f" ~{session.distance_km:.1f}km" if session.distance_km else ""
            run_part = f"{session.title} {session.duration_min}'{km_part}"

        og_match = _extract_opengym_routine_for_day(opengym_week_plan, session.day_of_week)
        st_part = f" + 🏋️ {og_match[1]}" if og_match is not None else ""
        lines.append(
            f"• <b>{day_label}</b>{marker}: {html.escape(run_part)}{html.escape(st_part)}"
        )

    if weekly_runs.safety_notes:
        lines.append("")
        for note in weekly_runs.safety_notes:
            lines.append(f"<i>{html.escape(note)}</i>")

    return "\n".join(lines)


async def checklist_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /checklist: show interactive toggleable checklist for today."""
    if not _is_allowed(update, context):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    if profile is None:
        await message.reply_text("Bạn chưa có hồ sơ. Gõ /start để thiết lập nhanh nhé!")
        return

    today_local = datetime.now(profile.zone_info()).date()
    items = await list_checklist_items(settings.database_path, user_id=user.id, day=today_local)
    if not items:
        og_client: OpenGymClient | None = context.application.bot_data.get("opengym_client")
        generated = await generate_and_persist_today_plan(
            db_path=settings.database_path,
            opengym_client=og_client,
            user_id=user.id,
            today=today_local,
        )
        if generated is None:
            return
        _, items = generated

    await message.reply_text(
        format_checklist_message(items, today_local),
        parse_mode=ParseMode.HTML,
        reply_markup=build_checklist_keyboard(items),
    )


async def readiness_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /readiness: show today's readiness score, reasons, and quick check-in buttons."""
    if not _is_allowed(update, context):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    if profile is None:
        await message.reply_text("Bạn chưa có hồ sơ. Gõ /start để thiết lập nhanh nhé!")
        return

    today_local = datetime.now(profile.zone_info()).date()
    plan = await get_daily_plan(settings.database_path, user_id=user.id, day=today_local)
    if plan is None:
        og_client: OpenGymClient | None = context.application.bot_data.get("opengym_client")
        generated = await generate_and_persist_today_plan(
            db_path=settings.database_path,
            opengym_client=og_client,
            user_id=user.id,
            today=today_local,
        )
        if generated is None:
            return
        plan, _ = generated

    await message.reply_text(
        format_readiness_message(plan),
        parse_mode=ParseMode.HTML,
        reply_markup=build_checkin_keyboard(),
    )


async def week_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /week: show 7-day running plan combined with openGym week plan."""
    if not _is_allowed(update, context):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    if profile is None:
        await message.reply_text("Bạn chưa có hồ sơ. Gõ /start để thiết lập nhanh nhé!")
        return

    today_local = datetime.now(profile.zone_info()).date()
    runs_history = await list_run_activities(
        settings.database_path,
        user_id=user.id,
        start_date=today_local - timedelta(days=28),
        end_date=today_local,
    )
    weekly_runs = plan_weekly_running(profile, runs_history, today_local)

    week_plan: dict[str, Any] | None = None
    og_client: OpenGymClient | None = context.application.bot_data.get("opengym_client")
    if og_client is not None:
        try:
            week_plan = await og_client.get_week_plan()
        except Exception as exc:
            logger.warning("week_command_opengym_unavailable", error=str(exc))

    await message.reply_text(
        format_week_plan_message(weekly_runs, week_plan, today_local),
        parse_mode=ParseMode.HTML,
    )


async def pause_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /pause: mute all automated daily/weekly notifications."""
    if not _is_allowed(update, context):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    await set_user_paused(settings.database_path, user_id=user.id, paused=True)
    await message.reply_text(
        "Đã tạm dừng toàn bộ tin nhắn tự động (bản tin sáng, check-in tối, tổng kết tuần).\n"
        "Gõ /resume bất cứ lúc nào để bật lại nhé.",
        parse_mode=ParseMode.HTML,
    )


async def resume_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /resume: re-enable automated notifications."""
    if not _is_allowed(update, context):
        return
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return

    settings: Settings = context.application.bot_data["settings"]
    await set_user_paused(settings.database_path, user_id=user.id, paused=False)
    await message.reply_text(
        "Đã bật lại tin nhắn tự động theo lịch trong hồ sơ của bạn! 🔔",
        parse_mode=ParseMode.HTML,
    )


async def checklist_toggle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Toggle a checklist item in SQLite and update keyboard/progress in place."""
    if not _is_allowed(update, context):
        return
    query = update.callback_query
    user = update.effective_user
    if query is None or user is None or query.data is None:
        return

    raw_id = query.data.removeprefix("chk:")
    if not raw_id.isdigit():
        await query.answer("Mục không hợp lệ.")
        return

    settings: Settings = context.application.bot_data["settings"]
    updated = await toggle_checklist_item(
        settings.database_path,
        user_id=user.id,
        item_id=int(raw_id),
    )
    if updated is None:
        await query.answer("Không tìm thấy mục checklist.")
        return

    items = await list_checklist_items(settings.database_path, user_id=user.id, day=updated.day)
    done_cnt = sum(1 for it in items if it.done)
    toast = (
        f"Hoàn thành hết {done_cnt}/{len(items)}! 🎉"
        if done_cnt == len(items) and items
        else f"{'☑ Đã xong' if updated.done else '☐ Bỏ đánh dấu'} ({done_cnt}/{len(items)})"
    )
    await query.answer(toast)

    if isinstance(query.message, Message):
        try:
            await query.message.edit_reply_markup(reply_markup=build_checklist_keyboard(items))
        except BadRequest:
            pass


async def morning_checkin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Apply morning subjective check-in and recompute today's readiness & plan."""
    if not _is_allowed(update, context):
        return
    query = update.callback_query
    user = update.effective_user
    if query is None or user is None or query.data is None:
        return

    preset_key = query.data.removeprefix("ci:")
    preset = _CHECKIN_PRESETS.get(preset_key)
    if preset is None:
        await query.answer("Lựa chọn không hợp lệ.")
        return

    label, check_in = preset
    await query.answer(f"Đã ghi nhận: {label}")

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    if profile is None:
        return

    today_local = datetime.now(profile.zone_info()).date()
    og_client: OpenGymClient | None = context.application.bot_data.get("opengym_client")
    generated = await generate_and_persist_today_plan(
        db_path=settings.database_path,
        opengym_client=og_client,
        user_id=user.id,
        today=today_local,
        check_in=check_in,
    )
    if generated is None:
        return
    plan, items = generated

    badges = {"green": "🟢 Xanh", "yellow": "🟡 Vàng", "red": "🔴 Đỏ"}
    badge = badges.get(plan.readiness.color, plan.readiness.color)
    reply_text = (
        f"<b>Đã cập nhật check-in sáng ({html.escape(label)}):</b>\n"
        f"• Readiness mới: <b>{badge}</b> ({plan.readiness.score:.0f}/100)\n"
        f"• Chạy bộ hôm nay: <b>{html.escape(plan.run_session.title)}</b>\n"
        f"{format_checklist_progress(items)}"
    )
    if isinstance(query.message, Message):
        await query.message.reply_text(
            reply_text,
            parse_mode=ParseMode.HTML,
            reply_markup=build_checklist_keyboard(items),
        )


async def evening_rpe_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Record evening RPE and propose log_workout (ADR-004) for completed strength sessions."""
    if not _is_allowed(update, context):
        return
    query = update.callback_query
    user = update.effective_user
    if query is None or user is None or query.data is None:
        return

    raw_rpe = query.data.removeprefix("rpe:")
    if not raw_rpe.isdigit():
        await query.answer("RPE không hợp lệ.")
        return
    rpe_val = int(raw_rpe)
    await query.answer(f"Đã ghi nhận RPE {rpe_val}/10")

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    tz = profile.zone_info() if profile is not None else settings.timezone
    today_local = datetime.now(tz).date()

    plan = await get_daily_plan(settings.database_path, user_id=user.id, day=today_local)
    items = await list_checklist_items(settings.database_path, user_id=user.id, day=today_local)
    strength_done = any(it.category == "strength" and it.done for it in items)
    run_done = any(it.category == "run" and it.done for it in items)

    if isinstance(query.message, Message):
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except BadRequest:
            pass

        # Propose log_workout for completed strength session (never runs unless CARDIO_MIRROR=True)
        should_propose_strength = (
            plan is not None
            and plan.strength_session is not None
            and plan.strength_session.source in ("opengym", "template")
            and strength_done
        )
        should_propose_run = (
            settings.cardio_mirror_to_opengym
            and plan is not None
            and plan.run_session.session_type != "rest"
            and run_done
        )

        if should_propose_strength and plan is not None and plan.strength_session is not None:
            st = plan.strength_session
            args: dict[str, Any] = {
                "name": st.title,
                "date": today_local.isoformat(),
                "duration_min": st.duration_min,
                "note": f"Check-in tối — RPE {rpe_val}/10",
                "exercises": [{"name": st.title, "sets": 3, "reps": 10}],
            }
            preview = (
                f"Đã ghi nhận <b>RPE {rpe_val}/10</b>.\n\n"
                f"<b>Bản xem trước: Ghi buổi sức mạnh vào openGym</b>\n"
                f"• Buổi tập: <b>{html.escape(st.title)}</b> ({st.duration_min} phút)\n"
                f"• Ngày: {today_local.strftime('%d/%m/%Y')} · RPE {rpe_val}/10\n\n"
                "Bạn xác nhận lưu buổi này vào openGym không?"
            )
            pending = await create_pending_action(
                settings.database_path,
                user_id=user.id,
                tool="log_workout",
                args=args,
                preview_text=preview,
            )
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("✅ Lưu", callback_data=f"pa:ok:{pending.id}"),
                        InlineKeyboardButton("✏️ Sửa", callback_data=f"pa:edit:{pending.id}"),
                        InlineKeyboardButton("❌ Bỏ", callback_data=f"pa:no:{pending.id}"),
                    ]
                ]
            )
            await query.message.reply_text(preview, parse_mode=ParseMode.HTML, reply_markup=kb)
            return

        if should_propose_run and plan is not None:
            run = plan.run_session
            args = {
                "name": run.title,
                "date": today_local.isoformat(),
                "duration_min": run.duration_min,
                "note": f"Mirror cardio — RPE {rpe_val}/10",
                "exercises": [{"name": "Running", "minutes": run.duration_min}],
            }
            preview = (
                f"Đã ghi nhận <b>RPE {rpe_val}/10</b>.\n\n"
                f"<b>Bản xem trước: Ghi buổi chạy vào openGym (CARDIO_MIRROR)</b>\n"
                f"• {html.escape(run.title)} ({run.duration_min} phút)\n\n"
                "Bạn xác nhận lưu không?"
            )
            pending = await create_pending_action(
                settings.database_path,
                user_id=user.id,
                tool="log_workout",
                args=args,
                preview_text=preview,
            )
            kb = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("✅ Lưu", callback_data=f"pa:ok:{pending.id}"),
                        InlineKeyboardButton("❌ Bỏ", callback_data=f"pa:no:{pending.id}"),
                    ]
                ]
            )
            await query.message.reply_text(preview, parse_mode=ParseMode.HTML, reply_markup=kb)
            return

        await query.message.reply_text(
            f"Đã ghi nhận <b>RPE {rpe_val}/10</b> cho hôm nay. "
            "Chúc bạn ngủ ngon và hồi phục tốt! 🌙",
            parse_mode=ParseMode.HTML,
        )
