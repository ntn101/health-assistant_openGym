"""Telegram onboarding ConversationHandler and /profile, /goal, /schedule commands."""

from __future__ import annotations

import html
from datetime import time
from enum import IntEnum
from typing import Any, cast

import structlog
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ParseMode
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from app.config import Settings
from app.jobs.scheduler import reschedule_user_jobs
from app.storage.profile_models import (
    ACTIVITY_CHOICES,
    GOAL_LABELS,
    ONBOARDING_EQUIPMENT_CHOICES,
    SEX_LABELS,
    WINDOW_LABELS,
    PrimaryGoal,
    Sex,
    UserProfile,
    WorkoutWindow,
    parse_body_stats,
    parse_goal_details,
    parse_hr_and_health,
    parse_wake_sleep,
    parse_work_schedule,
)
from app.storage.profile_repo import get_profile, upsert_profile

logger = structlog.get_logger(__name__)

_ACTIVITY_LABEL_MAP: dict[str, str] = dict(ACTIVITY_CHOICES)
_EQUIPMENT_LABEL_MAP: dict[str, str] = dict(ONBOARDING_EQUIPMENT_CHOICES)
_DAY_LABELS: dict[int, str] = {
    1: "T2",
    2: "T3",
    3: "T4",
    4: "T5",
    5: "T6",
    6: "T7",
    7: "CN",
}

_DRAFT_KEY = "profile_draft"
_MODE_KEY = "profile_edit_mode"  # "full" | "body" | "goal" | "prefs" | "schedule"


class OnboardingState(IntEnum):
    """Conversation states for /start, /profile, /goal, and /schedule."""

    START_MENU = 1
    SEX = 2
    BODY_STATS = 3
    HEALTH = 4
    GOAL_TYPE = 5
    GOAL_DETAIL = 6
    ACTIVITIES = 7
    EQUIPMENT = 8
    WAKE_SLEEP = 9
    WORK_HOURS = 10
    WORKOUT_WINDOW = 11
    SESSIONS = 12
    CONFIRM = 13
    PROFILE_MENU = 14


# ---------------------------------------------------------------------------
# Pure HTML formatting helpers
# ---------------------------------------------------------------------------


def _format_days(days: list[int]) -> str:
    if not days:
        return "Linh hoạt"
    if days == [1, 2, 3, 4, 5]:
        return "T2–T6"
    if days == [1, 2, 3, 4, 5, 6]:
        return "T2–T7"
    return ", ".join(_DAY_LABELS.get(d, str(d)) for d in days)


def format_goal_summary(profile: UserProfile) -> str:
    """Format the user's goal section as concise Vietnamese HTML."""
    goal = profile.goal
    goal_name = GOAL_LABELS[goal.primary_goal] if goal.primary_goal is not None else "Chưa đặt"
    lines = [
        "<b>Mục tiêu hiện tại</b>",
        f"• Mục tiêu chính: {html.escape(goal_name)}",
    ]
    if goal.target_description:
        lines.append(f"• Mục tiêu cụ thể: {html.escape(goal.target_description)}")
    if goal.target_date is not None:
        lines.append(f"• Hạn: {goal.target_date.strftime('%d/%m/%Y')}")
    return "\n".join(lines)


def format_schedule_summary(profile: UserProfile) -> str:
    """Format the user's schedule section as concise Vietnamese HTML."""
    sch = profile.schedule
    work_str = (
        "Linh hoạt"
        if not sch.work_days
        else (
            f"{sch.work_start.strftime('%H:%M')}–{sch.work_end.strftime('%H:%M')} "
            f"({_format_days(sch.work_days)})"
        )
    )
    window_str = WINDOW_LABELS[sch.preferred_workout_window]
    lines = [
        "<b>Lịch sinh hoạt &amp; tập luyện</b>",
        f"• Thức / Ngủ: {sch.wake_time.strftime('%H:%M')} / {sch.sleep_time.strftime('%H:%M')}",
        f"• Giờ làm việc: {html.escape(work_str)}",
        f"• Khung tập ưa thích: {html.escape(window_str)}",
        f"• Số buổi/tuần: {sch.sessions_per_week} buổi",
        f"• Đồng bộ Garmin tự động: bắt đầu lúc {sch.wake_time.strftime('%H:%M')} "
        f"({html.escape(profile.timezone)})",
    ]
    return "\n".join(lines)


def format_profile_summary(profile: UserProfile, *, title: str = "Hồ sơ của bạn") -> str:
    """Format the complete UserProfile as concise Vietnamese HTML."""
    sex_str = SEX_LABELS[profile.sex] if profile.sex is not None else "—"
    birth_str = str(profile.birth_year) if profile.birth_year is not None else "—"
    height_str = f"{profile.height_cm:.0f} cm" if profile.height_cm is not None else "—"
    weight_str = f"{profile.weight_kg:.1f} kg" if profile.weight_kg is not None else "—"

    hr_parts: list[str] = []
    if profile.resting_hr_manual is not None:
        hr_parts.append(f"RHR {profile.resting_hr_manual} bpm")
    if profile.max_hr_manual is not None:
        hr_parts.append(f"Max {profile.max_hr_manual} bpm")
    hr_str = ", ".join(hr_parts) if hr_parts else "Chưa nhập (dùng Garmin)"

    health_str = (
        ", ".join(html.escape(item) for item in profile.injuries_or_conditions)
        if profile.injuries_or_conditions
        else "Không có"
    )

    goal = profile.goal
    goal_name = GOAL_LABELS[goal.primary_goal] if goal.primary_goal is not None else "Chưa đặt"
    goal_parts = [html.escape(goal_name)]
    if goal.target_description:
        goal_parts.append(html.escape(goal.target_description))
    if goal.target_date is not None:
        goal_parts.append(f"hạn {goal.target_date.strftime('%d/%m/%Y')}")

    acts_str = (
        ", ".join(
            html.escape(_ACTIVITY_LABEL_MAP.get(act, act)) for act in profile.preferred_activities
        )
        if profile.preferred_activities
        else "Chưa chọn"
    )
    eq_str = (
        ", ".join(html.escape(eq) for eq in profile.equipment)
        if profile.equipment
        else "body weight"
    )

    sch = profile.schedule
    work_str = (
        "Linh hoạt"
        if not sch.work_days
        else (
            f"{sch.work_start.strftime('%H:%M')}–{sch.work_end.strftime('%H:%M')} "
            f"({_format_days(sch.work_days)})"
        )
    )
    window_str = WINDOW_LABELS[sch.preferred_workout_window]

    lines = [
        f"<b>{html.escape(title)}</b>",
        "",
        "<b>1. Chỉ số &amp; sức khỏe:</b>",
        f"• Giới tính: {sex_str} · Năm sinh: {birth_str}",
        f"• Chiều cao: {height_str} · Cân nặng: {weight_str}",
        f"• Nhịp tim: {html.escape(hr_str)}",
        f"• Lưu ý sức khỏe: {health_str}",
        "",
        "<b>2. Mục tiêu:</b>",
        f"• {' — '.join(goal_parts)}",
        "",
        "<b>3. Sở thích &amp; dụng cụ (openGym):</b>",
        f"• Môn ưa thích: {acts_str}",
        f"• Dụng cụ: <code>{eq_str}</code>",
        "",
        "<b>4. Lịch sinh hoạt:</b>",
        f"• Thức / Ngủ: {sch.wake_time.strftime('%H:%M')} / {sch.sleep_time.strftime('%H:%M')}",
        f"• Giờ làm: {html.escape(work_str)}",
        f"• Khung tập: {html.escape(window_str)} · {sch.sessions_per_week} buổi/tuần",
        f"• Múi giờ: {html.escape(profile.timezone)}",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Inline keyboards
# ---------------------------------------------------------------------------


def _sex_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Nam", callback_data="ob:sex:male"),
                InlineKeyboardButton("Nữ", callback_data="ob:sex:female"),
                InlineKeyboardButton("Khác", callback_data="ob:sex:other"),
            ],
            [InlineKeyboardButton("Bỏ qua", callback_data="ob:sex:skip")],
        ]
    )


def _skip_keyboard(step_tag: str, label: str = "Bỏ qua") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(label, callback_data=f"ob:{step_tag}:skip")]]
    )


def _goal_type_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("🏃 Chạy cự ly / tốc độ", callback_data="ob:goal:run_distance")],
            [InlineKeyboardButton("🔥 Giảm mỡ, giữ cơ", callback_data="ob:goal:fat_loss")],
            [InlineKeyboardButton("💚 Khỏe tổng quát", callback_data="ob:goal:general_fitness")],
            [InlineKeyboardButton("💪 Tăng cơ & sức mạnh", callback_data="ob:goal:muscle_gain")],
            [InlineKeyboardButton("Bỏ qua", callback_data="ob:goal:skip")],
        ]
    )


def _activities_keyboard(selected: list[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for key, label in ACTIVITY_CHOICES:
        mark = "☑" if key in selected else "☐"
        row.append(InlineKeyboardButton(f"{mark} {label}", callback_data=f"ob:act:{key}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append(
        [
            InlineKeyboardButton("✅ Xong", callback_data="ob:act:done"),
            InlineKeyboardButton("Bỏ qua", callback_data="ob:act:skip"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _equipment_keyboard(selected: list[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for key, label in ONBOARDING_EQUIPMENT_CHOICES:
        mark = "☑" if key in selected else "☐"
        row.append(InlineKeyboardButton(f"{mark} {label}", callback_data=f"ob:eq:{key}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append(
        [
            InlineKeyboardButton("✅ Xong", callback_data="ob:eq:done"),
            InlineKeyboardButton("Bỏ qua", callback_data="ob:eq:skip"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _wake_sleep_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("05:30 – 22:30", callback_data="ob:ws:05:30-22:30"),
                InlineKeyboardButton("06:00 – 23:00", callback_data="ob:ws:06:00-23:00"),
            ],
            [
                InlineKeyboardButton("06:30 – 23:00", callback_data="ob:ws:06:30-23:00"),
                InlineKeyboardButton("07:00 – 23:30", callback_data="ob:ws:07:00-23:30"),
            ],
            [InlineKeyboardButton("Bỏ qua (giữ mặc định)", callback_data="ob:ws:skip")],
        ]
    )


def _work_hours_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("08:30–17:30 (T2–T6)", callback_data="ob:wk:830_1730_5")],
            [InlineKeyboardButton("09:00–18:00 (T2–T6)", callback_data="ob:wk:900_1800_5")],
            [InlineKeyboardButton("Linh hoạt / tự do", callback_data="ob:wk:flex")],
            [InlineKeyboardButton("Bỏ qua", callback_data="ob:wk:skip")],
        ]
    )


def _workout_window_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🌅 Sáng", callback_data="ob:win:morning"),
                InlineKeyboardButton("☀️ Trưa", callback_data="ob:win:noon"),
            ],
            [
                InlineKeyboardButton("🌆 Tối", callback_data="ob:win:evening"),
                InlineKeyboardButton("🔄 Linh hoạt", callback_data="ob:win:flexible"),
            ],
        ]
    )


def _sessions_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("3 buổi", callback_data="ob:ses:3"),
                InlineKeyboardButton("4 buổi", callback_data="ob:ses:4"),
                InlineKeyboardButton("5 buổi", callback_data="ob:ses:5"),
            ],
            [
                InlineKeyboardButton("6 buổi", callback_data="ob:ses:6"),
                InlineKeyboardButton("7 buổi", callback_data="ob:ses:7"),
            ],
        ]
    )


def _confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Đúng rồi", callback_data="ob:cf:ok"),
                InlineKeyboardButton("✏️ Sửa lại", callback_data="ob:cf:edit"),
            ],
            [InlineKeyboardButton("❌ Hủy", callback_data="ob:cf:cancel")],
        ]
    )


def _profile_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✏️ Chỉ số & sức khỏe", callback_data="prof:edit:body"),
                InlineKeyboardButton("🎯 Mục tiêu", callback_data="prof:edit:goal"),
            ],
            [
                InlineKeyboardButton("🏋️ Sở thích & dụng cụ", callback_data="prof:edit:prefs"),
                InlineKeyboardButton("🕒 Lịch sinh hoạt", callback_data="prof:edit:schedule"),
            ],
            [InlineKeyboardButton("🔄 Thiết lập lại từ đầu", callback_data="prof:edit:full")],
        ]
    )


def _start_existing_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📋 Xem / sửa hồ sơ", callback_data="st:view"),
                InlineKeyboardButton("🔄 Thiết lập lại", callback_data="st:restart"),
            ]
        ]
    )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _is_allowed(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user = update.effective_user
    settings: Settings = context.application.bot_data["settings"]
    allowed = user is not None and user.id in settings.telegram_allowed_user_ids
    if not allowed:
        logger.warning(
            "unauthorized_onboarding_access",
            user_id=user.id if user is not None else None,
        )
    return allowed


def _get_draft(context: ContextTypes.DEFAULT_TYPE) -> UserProfile:
    user_data = cast(dict[str, Any], context.user_data)
    draft = user_data.get(_DRAFT_KEY)
    if isinstance(draft, UserProfile):
        return draft
    new_draft = UserProfile()
    user_data[_DRAFT_KEY] = new_draft
    return new_draft


def _set_draft(context: ContextTypes.DEFAULT_TYPE, profile: UserProfile) -> None:
    user_data = cast(dict[str, Any], context.user_data)
    user_data[_DRAFT_KEY] = profile


def _get_mode(context: ContextTypes.DEFAULT_TYPE) -> str:
    user_data = cast(dict[str, Any], context.user_data)
    return str(user_data.get(_MODE_KEY, "full"))


def _set_mode(context: ContextTypes.DEFAULT_TYPE, mode: str) -> None:
    user_data = cast(dict[str, Any], context.user_data)
    user_data[_MODE_KEY] = mode


async def _reply(
    update: Update,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    query = update.callback_query
    if query is not None and isinstance(query.message, Message):
        await query.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=reply_markup)
        return
    message = update.effective_message
    if message is not None:
        await message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=reply_markup)


async def _prompt_sex(update: Update) -> int:
    await _reply(
        update,
        "<b>Bước 1/5 — Chỉ số cơ thể</b>\nBạn chọn giới tính nhé (hoặc bấm Bỏ qua):",
        reply_markup=_sex_keyboard(),
    )
    return int(OnboardingState.SEX)


async def _prompt_body_stats(update: Update) -> int:
    await _reply(
        update,
        "Nhập <b>năm sinh, chiều cao (cm), cân nặng (kg)</b> trên 1 dòng.\n"
        "Ví dụ: <code>1995 172 68.5</code>",
        reply_markup=_skip_keyboard("body"),
    )
    return int(OnboardingState.BODY_STATS)


async def _prompt_health(update: Update) -> int:
    await _reply(
        update,
        "<b>Sức khỏe cần lưu ý</b> (nhịp tim nghỉ/tối đa nếu biết, chấn thương hoặc bệnh nền).\n"
        "Ví dụ: <code>RHR 54, đau nhẹ gối phải</code>\n"
        "<i>Lưu ý: mình là trợ lý tập luyện, không thay thế bác sĩ.</i>",
        reply_markup=_skip_keyboard("health", "Không có / Bỏ qua"),
    )
    return int(OnboardingState.HEALTH)


async def _prompt_goal_type(update: Update) -> int:
    await _reply(
        update,
        "<b>Mục tiêu chính</b> của bạn hiện tại là gì?",
        reply_markup=_goal_type_keyboard(),
    )
    return int(OnboardingState.GOAL_TYPE)


async def _prompt_goal_detail(update: Update) -> int:
    await _reply(
        update,
        "Bạn có <b>con số cụ thể và hạn</b> nào không?\n"
        "Ví dụ: <code>Chạy 10km dưới 55 phút, 30/06/2027</code>",
        reply_markup=_skip_keyboard("gdet"),
    )
    return int(OnboardingState.GOAL_DETAIL)


async def _prompt_activities(update: Update, profile: UserProfile) -> int:
    await _reply(
        update,
        "<b>Sở thích vận động</b> — bấm chọn nhiều môn rồi bấm <b>✅ Xong</b>:",
        reply_markup=_activities_keyboard(profile.preferred_activities),
    )
    return int(OnboardingState.ACTIVITIES)


async def _prompt_equipment(update: Update, profile: UserProfile) -> int:
    await _reply(
        update,
        "<b>Dụng cụ tập bạn có</b> (khớp thư viện openGym) — chọn nhiều rồi bấm <b>✅ Xong</b>:",
        reply_markup=_equipment_keyboard(profile.equipment),
    )
    return int(OnboardingState.EQUIPMENT)


async def _prompt_wake_sleep(update: Update) -> int:
    await _reply(
        update,
        "<b>Lịch sinh hoạt</b> — bạn thường <b>thức dậy và đi ngủ</b> lúc mấy giờ?\n"
        "Chọn nhanh bên dưới hoặc gõ <code>06:00 23:00</code>:",
        reply_markup=_wake_sleep_keyboard(),
    )
    return int(OnboardingState.WAKE_SLEEP)


async def _prompt_work_hours(update: Update) -> int:
    await _reply(
        update,
        "<b>Giờ làm việc</b> của bạn thế nào?\n"
        "Chọn nhanh hoặc gõ kiểu <code>08:30-17:30 T2-T6</code>:",
        reply_markup=_work_hours_keyboard(),
    )
    return int(OnboardingState.WORK_HOURS)


async def _prompt_workout_window(update: Update) -> int:
    await _reply(
        update,
        "Bạn thích tập vào <b>khung giờ</b> nào nhất?",
        reply_markup=_workout_window_keyboard(),
    )
    return int(OnboardingState.WORKOUT_WINDOW)


async def _prompt_sessions(update: Update) -> int:
    await _reply(
        update,
        "Bạn dự kiến tập <b>bao nhiêu buổi/tuần</b>?",
        reply_markup=_sessions_keyboard(),
    )
    return int(OnboardingState.SESSIONS)


async def _prompt_confirm(update: Update, profile: UserProfile) -> int:
    summary = format_profile_summary(profile, title="Xác nhận hồ sơ của bạn")
    await _reply(
        update,
        f"{summary}\n\nThông tin trên đã đúng chưa?",
        reply_markup=_confirm_keyboard(),
    )
    return int(OnboardingState.CONFIRM)


async def _save_and_finish(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    profile: UserProfile,
    section_message: str | None = None,
    reschedule: bool = True,
) -> int:
    user = update.effective_user
    if user is None:
        return ConversationHandler.END

    settings: Settings = context.application.bot_data["settings"]
    saved = profile.model_copy(update={"onboarding_completed": True})
    await upsert_profile(
        settings.database_path,
        user_id=user.id,
        profile=saved,
        telegram_username=user.username,
    )
    if reschedule:
        reschedule_user_jobs(
            context.application,
            settings,
            user_id=user.id,
            profile=saved,
        )

    user_data = cast(dict[str, Any], context.user_data)
    user_data.pop(_DRAFT_KEY, None)
    user_data.pop(_MODE_KEY, None)

    if section_message is not None:
        await _reply(update, section_message)
    else:
        wake_str = saved.schedule.wake_time.strftime("%H:%M")
        await _reply(
            update,
            "Đã lưu hồ sơ của bạn! 🎉\n"
            f"Lịch đồng bộ Garmin tự động đã đặt bắt đầu từ <b>{wake_str}</b> hằng ngày.\n\n"
            "Nếu chưa kết nối Garmin Connect, bạn chạy lệnh sau trên máy chủ:\n"
            "<code>docker compose run --rm -it assistant "
            "python -m app.integrations.garmin_login</code>\n\n"
            "Dùng /profile, /goal, /schedule bất cứ lúc nào để xem hoặc sửa lại nhé.",
        )
    return ConversationHandler.END


# ---------------------------------------------------------------------------
# Entry points: /start, /profile, /goal, /schedule
# ---------------------------------------------------------------------------


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle /start: greet and run onboarding if no profile exists yet."""
    if not _is_allowed(update, context):
        return ConversationHandler.END

    user = update.effective_user
    if user is None:
        return ConversationHandler.END

    settings: Settings = context.application.bot_data["settings"]
    existing = await get_profile(settings.database_path, user_id=user.id)
    if existing is not None and existing.onboarding_completed:
        await _reply(
            update,
            "Chào bạn quay lại! Hồ sơ của bạn đã được thiết lập rồi.\n"
            "Bạn muốn xem/sửa hồ sơ hay thiết lập lại từ đầu?",
            reply_markup=_start_existing_keyboard(),
        )
        return int(OnboardingState.START_MENU)

    _set_draft(context, UserProfile(timezone=settings.default_timezone))
    _set_mode(context, "full")
    await _reply(
        update,
        "Chào bạn! Mình là trợ lý sức khỏe cá nhân của bạn.\n"
        "Mình sẽ hỏi nhanh 5 nhóm thông tin ngắn để cá nhân hóa lịch tập "
        "(bạn có thể bấm <b>Bỏ qua</b> bất kỳ câu nào hoặc gõ /cancel để dừng).",
    )
    return await _prompt_sex(update)


async def start_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle buttons on /start when a profile already exists."""
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    user = update.effective_user
    if query is None or user is None:
        return ConversationHandler.END
    await query.answer()

    settings: Settings = context.application.bot_data["settings"]
    if query.data == "st:view":
        profile = await get_profile(settings.database_path, user_id=user.id)
        if profile is None:
            return await start_command(update, context)
        await _reply(
            update,
            format_profile_summary(profile),
            reply_markup=_profile_menu_keyboard(),
        )
        return int(OnboardingState.PROFILE_MENU)

    _set_draft(context, UserProfile(timezone=settings.default_timezone))
    _set_mode(context, "full")
    return await _prompt_sex(update)


async def profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle /profile: display profile with quick section-edit buttons."""
    if not _is_allowed(update, context):
        return ConversationHandler.END

    user = update.effective_user
    if user is None:
        return ConversationHandler.END

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user.id)
    if profile is None:
        await _reply(
            update,
            "Bạn chưa có hồ sơ. Gõ /start để thiết lập nhanh trong 1 phút nhé!",
        )
        return ConversationHandler.END

    await _reply(
        update,
        format_profile_summary(profile),
        reply_markup=_profile_menu_keyboard(),
    )
    return int(OnboardingState.PROFILE_MENU)


async def profile_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle section edit buttons from /profile."""
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    user = update.effective_user
    if query is None or user is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    settings: Settings = context.application.bot_data["settings"]
    user_data = cast(dict[str, Any], context.user_data)
    in_progress_draft = user_data.get(_DRAFT_KEY)
    if isinstance(in_progress_draft, UserProfile):
        draft = in_progress_draft
    else:
        existing = await get_profile(settings.database_path, user_id=user.id)
        draft = (
            existing.model_copy(deep=True)
            if existing is not None
            else UserProfile(timezone=settings.default_timezone)
        )
        _set_draft(context, draft)

    action = query.data.removeprefix("prof:edit:")
    if action == "body":
        _set_mode(context, "body")
        return await _prompt_sex(update)
    if action == "goal":
        _set_mode(context, "goal")
        return await _prompt_goal_type(update)
    if action == "prefs":
        _set_mode(context, "prefs")
        return await _prompt_activities(update, draft)
    if action == "schedule":
        _set_mode(context, "schedule")
        return await _prompt_wake_sleep(update)
    if action == "full":
        _set_draft(context, UserProfile(timezone=settings.default_timezone))
        _set_mode(context, "full")
        return await _prompt_sex(update)

    return ConversationHandler.END


async def goal_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle /goal: show current goal and start quick goal update."""
    if not _is_allowed(update, context):
        return ConversationHandler.END

    user = update.effective_user
    if user is None:
        return ConversationHandler.END

    settings: Settings = context.application.bot_data["settings"]
    existing = await get_profile(settings.database_path, user_id=user.id)
    draft = (
        existing.model_copy(deep=True)
        if existing is not None
        else UserProfile(timezone=settings.default_timezone)
    )
    _set_draft(context, draft)
    _set_mode(context, "goal")

    await _reply(update, format_goal_summary(draft))
    return await _prompt_goal_type(update)


async def schedule_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle /schedule: show current schedule and start quick schedule update."""
    if not _is_allowed(update, context):
        return ConversationHandler.END

    user = update.effective_user
    if user is None:
        return ConversationHandler.END

    settings: Settings = context.application.bot_data["settings"]
    existing = await get_profile(settings.database_path, user_id=user.id)
    draft = (
        existing.model_copy(deep=True)
        if existing is not None
        else UserProfile(timezone=settings.default_timezone)
    )
    _set_draft(context, draft)
    _set_mode(context, "schedule")

    await _reply(update, format_schedule_summary(draft))
    return await _prompt_wake_sleep(update)


# ---------------------------------------------------------------------------
# Step handlers
# ---------------------------------------------------------------------------


async def sex_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    if query is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    draft = _get_draft(context)
    choice = query.data.removeprefix("ob:sex:")
    if choice in ("male", "female", "other"):
        draft.sex = cast(Sex, choice)
    return await _prompt_body_stats(update)


async def body_stats_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    message = update.effective_message
    if message is None or not message.text:
        return int(OnboardingState.BODY_STATS)

    try:
        birth_year, height_cm, weight_kg = parse_body_stats(message.text)
    except ValueError as exc:
        await _reply(update, f"{html.escape(str(exc))}\nThử nhập lại hoặc bấm Bỏ qua nhé.")
        return int(OnboardingState.BODY_STATS)

    draft = _get_draft(context)
    draft.birth_year = birth_year
    draft.height_cm = height_cm
    draft.weight_kg = weight_kg
    return await _prompt_health(update)


async def body_stats_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END
    if update.callback_query is not None:
        await update.callback_query.answer()
    return await _prompt_health(update)


async def _after_health(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _get_draft(context)
    if _get_mode(context) == "body":
        return await _save_and_finish(
            update,
            context,
            profile=draft,
            section_message="Đã cập nhật chỉ số cơ thể &amp; sức khỏe!\n\n"
            + format_profile_summary(draft),
            reschedule=False,
        )
    return await _prompt_goal_type(update)


async def health_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    message = update.effective_message
    if message is None or not message.text:
        return int(OnboardingState.HEALTH)

    try:
        rhr, max_hr, notes = parse_hr_and_health(message.text)
    except ValueError as exc:
        await _reply(update, f"{html.escape(str(exc))}\nThử nhập lại hoặc bấm Bỏ qua nhé.")
        return int(OnboardingState.HEALTH)

    draft = _get_draft(context)
    draft.resting_hr_manual = rhr
    draft.max_hr_manual = max_hr
    draft.injuries_or_conditions = notes
    return await _after_health(update, context)


async def health_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END
    if update.callback_query is not None:
        await update.callback_query.answer()
    return await _after_health(update, context)


async def goal_type_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    if query is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    draft = _get_draft(context)
    choice = query.data.removeprefix("ob:goal:")
    if choice in ("run_distance", "fat_loss", "general_fitness", "muscle_gain"):
        draft.goal.primary_goal = cast(PrimaryGoal, choice)
    return await _prompt_goal_detail(update)


async def _after_goal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _get_draft(context)
    if _get_mode(context) == "goal":
        return await _save_and_finish(
            update,
            context,
            profile=draft,
            section_message="Đã cập nhật mục tiêu!\n\n" + format_goal_summary(draft),
            reschedule=False,
        )
    return await _prompt_activities(update, draft)


async def goal_detail_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    message = update.effective_message
    if message is None or not message.text:
        return int(OnboardingState.GOAL_DETAIL)

    try:
        desc, target_date = parse_goal_details(message.text)
    except ValueError as exc:
        await _reply(update, f"{html.escape(str(exc))}\nThử nhập lại hoặc bấm Bỏ qua nhé.")
        return int(OnboardingState.GOAL_DETAIL)

    draft = _get_draft(context)
    draft.goal.target_description = desc
    draft.goal.target_date = target_date
    return await _after_goal(update, context)


async def goal_detail_skip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END
    if update.callback_query is not None:
        await update.callback_query.answer()
    return await _after_goal(update, context)


async def activities_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    if query is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    draft = _get_draft(context)
    choice = query.data.removeprefix("ob:act:")
    if choice in ("done", "skip"):
        return await _prompt_equipment(update, draft)

    if choice in _ACTIVITY_LABEL_MAP:
        if choice in draft.preferred_activities:
            draft.preferred_activities.remove(choice)
        else:
            draft.preferred_activities.append(choice)
        if isinstance(query.message, Message):
            await query.message.edit_reply_markup(
                reply_markup=_activities_keyboard(draft.preferred_activities)
            )
    return int(OnboardingState.ACTIVITIES)


async def _after_equipment(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    draft = _get_draft(context)
    if not draft.equipment:
        draft.equipment = ["body weight"]
    if _get_mode(context) == "prefs":
        return await _save_and_finish(
            update,
            context,
            profile=draft,
            section_message="Đã cập nhật sở thích &amp; dụng cụ!\n\n"
            + format_profile_summary(draft),
            reschedule=False,
        )
    return await _prompt_wake_sleep(update)


async def equipment_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    if query is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    draft = _get_draft(context)
    choice = query.data.removeprefix("ob:eq:")
    if choice in ("done", "skip"):
        return await _after_equipment(update, context)

    if choice in _EQUIPMENT_LABEL_MAP:
        if choice in draft.equipment:
            draft.equipment.remove(choice)
        else:
            draft.equipment.append(choice)
        if isinstance(query.message, Message):
            await query.message.edit_reply_markup(reply_markup=_equipment_keyboard(draft.equipment))
    return int(OnboardingState.EQUIPMENT)


async def wake_sleep_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    if query is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    draft = _get_draft(context)
    choice = query.data.removeprefix("ob:ws:")
    if choice != "skip":
        wake, sleep = parse_wake_sleep(choice)
        draft.schedule.wake_time = wake
        draft.schedule.sleep_time = sleep
    return await _prompt_work_hours(update)


async def wake_sleep_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    message = update.effective_message
    if message is None or not message.text:
        return int(OnboardingState.WAKE_SLEEP)

    try:
        wake, sleep = parse_wake_sleep(message.text)
    except ValueError as exc:
        await _reply(update, f"{html.escape(str(exc))}\nThử nhập lại hoặc chọn nút nhé.")
        return int(OnboardingState.WAKE_SLEEP)

    draft = _get_draft(context)
    draft.schedule.wake_time = wake
    draft.schedule.sleep_time = sleep
    return await _prompt_work_hours(update)


async def work_hours_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    if query is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    draft = _get_draft(context)
    choice = query.data.removeprefix("ob:wk:")
    if choice == "830_1730_5":
        draft.schedule.work_days = [1, 2, 3, 4, 5]
        draft.schedule.work_start = time(8, 30)
        draft.schedule.work_end = time(17, 30)
    elif choice == "900_1800_5":
        draft.schedule.work_days = [1, 2, 3, 4, 5]
        draft.schedule.work_start = time(9, 0)
        draft.schedule.work_end = time(18, 0)
    elif choice == "flex":
        draft.schedule.work_days = []
    return await _prompt_workout_window(update)


async def work_hours_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    message = update.effective_message
    if message is None or not message.text:
        return int(OnboardingState.WORK_HOURS)

    try:
        days, start, end = parse_work_schedule(message.text)
    except ValueError as exc:
        await _reply(update, f"{html.escape(str(exc))}\nThử nhập lại hoặc chọn nút nhé.")
        return int(OnboardingState.WORK_HOURS)

    draft = _get_draft(context)
    draft.schedule.work_days = days
    draft.schedule.work_start = start
    draft.schedule.work_end = end
    return await _prompt_workout_window(update)


async def workout_window_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    if query is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    draft = _get_draft(context)
    choice = query.data.removeprefix("ob:win:")
    if choice in ("morning", "noon", "evening", "flexible"):
        draft.schedule.preferred_workout_window = cast(WorkoutWindow, choice)
    return await _prompt_sessions(update)


async def sessions_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    if query is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    draft = _get_draft(context)
    raw_num = query.data.removeprefix("ob:ses:")
    if raw_num.isdigit():
        num = int(raw_num)
        if 1 <= num <= 7:
            draft.schedule.sessions_per_week = num

    if _get_mode(context) == "schedule":
        return await _save_and_finish(
            update,
            context,
            profile=draft,
            section_message="Đã cập nhật lịch sinh hoạt và đăng ký lại lịch tự động!\n\n"
            + format_schedule_summary(draft),
            reschedule=True,
        )
    return await _prompt_confirm(update, draft)


async def confirm_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    if not _is_allowed(update, context):
        return ConversationHandler.END

    query = update.callback_query
    if query is None or query.data is None:
        return ConversationHandler.END
    await query.answer()

    action = query.data.removeprefix("ob:cf:")
    draft = _get_draft(context)

    if action == "ok":
        return await _save_and_finish(update, context, profile=draft, reschedule=True)

    if action == "edit":
        await _reply(
            update,
            "Bạn muốn sửa phần nào? (Hoặc gõ /start để làm lại từ đầu)",
            reply_markup=_profile_menu_keyboard(),
        )
        return int(OnboardingState.PROFILE_MENU)

    user_data = cast(dict[str, Any], context.user_data)
    user_data.pop(_DRAFT_KEY, None)
    user_data.pop(_MODE_KEY, None)
    await _reply(update, "Đã hủy thiết lập hồ sơ. Gõ /start bất cứ lúc nào khi bạn sẵn sàng nhé.")
    return ConversationHandler.END


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Exit the current onboarding or edit flow cleanly."""
    if not _is_allowed(update, context):
        return ConversationHandler.END

    user_data = cast(dict[str, Any], context.user_data)
    user_data.pop(_DRAFT_KEY, None)
    user_data.pop(_MODE_KEY, None)
    await _reply(update, "Đã hủy thao tác hiện tại. Bạn có thể gõ /profile hoặc /start lại sau.")
    return ConversationHandler.END


def build_onboarding_handler(settings: Settings) -> ConversationHandler[Any]:
    """Build the ConversationHandler managing /start, /profile, /goal, and /schedule."""
    allowed = filters.User(user_id=settings.telegram_allowed_user_ids)
    text_allowed = allowed & filters.TEXT & ~filters.COMMAND

    return ConversationHandler(
        entry_points=[
            CommandHandler("start", start_command, filters=allowed),
            CommandHandler("profile", profile_command, filters=allowed),
            CommandHandler("goal", goal_command, filters=allowed),
            CommandHandler("schedule", schedule_command, filters=allowed),
        ],
        states={
            OnboardingState.START_MENU: [
                CallbackQueryHandler(start_menu_callback, pattern=r"^st:(view|restart)$"),
            ],
            OnboardingState.PROFILE_MENU: [
                CallbackQueryHandler(
                    profile_menu_callback,
                    pattern=r"^prof:edit:(body|goal|prefs|schedule|full)$",
                ),
            ],
            OnboardingState.SEX: [
                CallbackQueryHandler(sex_callback, pattern=r"^ob:sex:(male|female|other|skip)$"),
            ],
            OnboardingState.BODY_STATS: [
                MessageHandler(text_allowed, body_stats_text),
                CallbackQueryHandler(body_stats_skip, pattern=r"^ob:body:skip$"),
            ],
            OnboardingState.HEALTH: [
                MessageHandler(text_allowed, health_text),
                CallbackQueryHandler(health_skip, pattern=r"^ob:health:skip$"),
            ],
            OnboardingState.GOAL_TYPE: [
                CallbackQueryHandler(
                    goal_type_callback,
                    pattern=r"^ob:goal:(run_distance|fat_loss|general_fitness|muscle_gain|skip)$",
                ),
            ],
            OnboardingState.GOAL_DETAIL: [
                MessageHandler(text_allowed, goal_detail_text),
                CallbackQueryHandler(goal_detail_skip, pattern=r"^ob:gdet:skip$"),
            ],
            OnboardingState.ACTIVITIES: [
                CallbackQueryHandler(activities_callback, pattern=r"^ob:act:.+$"),
            ],
            OnboardingState.EQUIPMENT: [
                CallbackQueryHandler(equipment_callback, pattern=r"^ob:eq:.+$"),
            ],
            OnboardingState.WAKE_SLEEP: [
                MessageHandler(text_allowed, wake_sleep_text),
                CallbackQueryHandler(wake_sleep_callback, pattern=r"^ob:ws:.+$"),
            ],
            OnboardingState.WORK_HOURS: [
                MessageHandler(text_allowed, work_hours_text),
                CallbackQueryHandler(work_hours_callback, pattern=r"^ob:wk:.+$"),
            ],
            OnboardingState.WORKOUT_WINDOW: [
                CallbackQueryHandler(
                    workout_window_callback,
                    pattern=r"^ob:win:(morning|noon|evening|flexible)$",
                ),
            ],
            OnboardingState.SESSIONS: [
                CallbackQueryHandler(sessions_callback, pattern=r"^ob:ses:[1-7]$"),
            ],
            OnboardingState.CONFIRM: [
                CallbackQueryHandler(confirm_callback, pattern=r"^ob:cf:(ok|edit|cancel)$"),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_command, filters=allowed)],
        allow_reentry=True,
        per_message=False,
    )
