"""Automated daily and weekly Telegram jobs driven by UserProfile (ADR-011)."""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import mean
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.config import Settings
from app.integrations.opengym_mcp import OpenGymClient
from app.integrations.weather import WeatherClient
from app.planner.default_plan import default_plan
from app.planner.models import DailyPlan, MorningCheckIn
from app.storage.meal_repo import list_meals_for_day
from app.storage.metrics_repo import is_user_paused, list_daily_metrics, list_run_activities
from app.storage.plan_repo import (
    PersistedChecklistItem,
    get_checklist_completion_stats,
    list_checklist_items,
    sync_checklist_items,
    upsert_daily_plan,
)
from app.storage.profile_models import UserProfile
from app.storage.profile_repo import get_profile

logger = structlog.get_logger(__name__)

DEFAULT_WAKE_TIME = time(6, 0)
DEFAULT_SLEEP_TIME = time(23, 0)
DEFAULT_WEEKLY_REVIEW_DAY = 7  # ISO Sunday
DEFAULT_WEEKLY_REVIEW_TIME = time(20, 0)
MORNING_BRIEF_OFFSET_MIN = 30
EVENING_CHECKIN_OFFSET_MIN = 90


@dataclass(frozen=True)
class JobScheduleTimes:
    """Computed per-user automated job times from UserProfile (ADR-011)."""

    garmin_sync: time
    morning_brief: time
    evening_checkin: time
    weekly_review_iso_day: int
    weekly_review_time: time


@dataclass(frozen=True)
class UserJobData:
    """Payload passed to JobQueue callbacks for daily/weekly user jobs."""

    user_id: int


def _shift_time(base: time, delta_minutes: int) -> time:
    total = (base.hour * 60 + base.minute + delta_minutes) % (24 * 60)
    return time(hour=total // 60, minute=total % 60)


def iso_weekday_to_ptb_day(iso_day: int) -> int:
    """Convert ISO weekday (1=Mon..7=Sun) to PTB JobQueue days (0=Sun, 1=Mon..6=Sat)."""
    return iso_day % 7


def compute_job_times(profile: UserProfile | None) -> JobScheduleTimes:
    """Compute ADR-011 job times from a user's profile (or defaults if none)."""
    if profile is None:
        wake = DEFAULT_WAKE_TIME
        sleep = DEFAULT_SLEEP_TIME
        review_day = DEFAULT_WEEKLY_REVIEW_DAY
        review_time = DEFAULT_WEEKLY_REVIEW_TIME
    else:
        wake = profile.schedule.wake_time
        sleep = profile.schedule.sleep_time
        review_day = profile.schedule.weekly_review_day
        review_time = profile.schedule.weekly_review_time

    return JobScheduleTimes(
        garmin_sync=wake,
        morning_brief=_shift_time(wake, MORNING_BRIEF_OFFSET_MIN),
        evening_checkin=_shift_time(sleep, -EVENING_CHECKIN_OFFSET_MIN),
        weekly_review_iso_day=review_day,
        weekly_review_time=review_time,
    )


def is_in_sleep_window(local_now: time, wake_time: time, sleep_time: time) -> bool:
    """Return True if local_now falls inside the user's sleep window (do-not-disturb)."""
    if sleep_time > wake_time:
        # Overnight sleep window, e.g. 23:00 -> 06:00
        return local_now >= sleep_time or local_now < wake_time
    # Daytime sleep window, e.g. 01:00 -> 08:00
    return sleep_time <= local_now < wake_time


def build_checklist_keyboard(items: list[PersistedChecklistItem]) -> InlineKeyboardMarkup:
    """Build inline keyboard with one toggle button per checklist item (chk:<id>)."""
    rows: list[list[InlineKeyboardButton]] = []
    for item in items:
        mark = "☑" if item.done else "☐"
        time_part = f" ({item.scheduled_time})" if item.scheduled_time else ""
        label = f"{mark} {item.title}{time_part}"
        if len(label) > 60:
            label = label[:57] + "..."
        rows.append([InlineKeyboardButton(label, callback_data=f"chk:{item.id}")])
    return InlineKeyboardMarkup(rows)


def build_rpe_keyboard() -> InlineKeyboardMarkup:
    """Build 1–10 RPE quick rating buttons for the evening check-in."""
    row1 = [InlineKeyboardButton(str(i), callback_data=f"rpe:{i}") for i in range(1, 6)]
    row2 = [InlineKeyboardButton(str(i), callback_data=f"rpe:{i}") for i in range(6, 11)]
    return InlineKeyboardMarkup([row1, row2])


def build_checkin_keyboard() -> InlineKeyboardMarkup:
    """Build quick morning subjective check-in buttons."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💪 Khỏe, sẵn sàng", callback_data="ci:fresh"),
                InlineKeyboardButton("🙂 Bình thường", callback_data="ci:normal"),
            ],
            [
                InlineKeyboardButton("😴 Hơi mệt", callback_data="ci:tired"),
                InlineKeyboardButton("🦵 Đau mỏi nhiều", callback_data="ci:sore"),
            ],
            [InlineKeyboardButton("🤒 Đang ốm / đau ≥ 4/10", callback_data="ci:sick")],
        ]
    )


def format_checklist_progress(items: list[PersistedChecklistItem]) -> str:
    """Format the checklist progress footer line with a short praise at 100%."""
    total = len(items)
    done = sum(1 for item in items if item.done)
    if total == 0:
        return "Chưa có mục checklist nào hôm nay."
    if done == total:
        return f"<b>Tiến độ: {done}/{total} xong</b> — Quá tuyệt, hoàn thành trọn vẹn hôm nay! 🎉"
    return f"<b>Tiến độ: {done}/{total} xong</b> (bấm nút bên dưới để đánh dấu)."


def format_morning_brief_text(
    plan: DailyPlan,
    items: list[PersistedChecklistItem],
) -> str:
    """Format the morning brief HTML message (greeting, readiness, plan, progress)."""
    badges = {"green": "🟢 Xanh", "yellow": "🟡 Vàng", "red": "🔴 Đỏ"}
    rd = plan.readiness
    badge = badges.get(rd.color, rd.color)
    reason_line = html.escape(rd.reasons[0]) if rd.reasons else "Đủ điều kiện tập luyện."

    lines = [
        f"Chào buổi sáng! Đây là kế hoạch ngày <b>{plan.day.strftime('%d/%m/%Y')}</b>:",
        "",
        f"<b>Readiness:</b> {badge} ({rd.score:.0f}/100) — {reason_line}",
    ]

    run = plan.run_session
    if run.session_type == "rest":
        lines.append(f"• <b>Chạy bộ:</b> {html.escape(run.title)}")
    else:
        km_str = f" (~{run.distance_km:.1f} km)" if run.distance_km else ""
        lines.append(
            f"• <b>Chạy bộ:</b> {html.escape(run.title)} — {run.duration_min}'{km_str}"
        )

    if plan.strength_session is not None:
        st = plan.strength_session
        lines.append(f"• <b>Sức mạnh/Mobility:</b> {html.escape(st.title)} ({st.duration_min}')")

    if plan.scheduled_workouts:
        slots = [
            f"{w.start_time.strftime('%H:%M')} {html.escape(w.title)}"
            for w in plan.scheduled_workouts
            if not w.deferred and w.start_time is not None
        ]
        if slots:
            lines.append(f"• <b>Khung giờ:</b> {' · '.join(slots)}")

    if plan.missing_garmin_data:
        lines.append("")
        lines.append(
            "<i>Lưu ý: thiếu dữ liệu giấc ngủ đêm qua từ Garmin — dùng mức thận trọng; "
            "mình sẽ gửi tin cập nhật ngắn ngay khi đồng hồ đồng bộ về.</i>"
        )

    lines.append("")
    lines.append(format_checklist_progress(items))
    return "\n".join(lines)


async def generate_and_persist_today_plan(
    *,
    db_path: Path,
    opengym_client: OpenGymClient | None,
    user_id: int,
    today: date,
    check_in: MorningCheckIn | None = None,
) -> tuple[DailyPlan, list[PersistedChecklistItem]] | None:
    """Build today's DailyPlan, persist daily_plans + checklist_items, and return both."""
    profile = await get_profile(db_path, user_id=user_id)
    if profile is None:
        return None

    start_28d = today - timedelta(days=28)
    metrics_history = await list_daily_metrics(
        db_path, user_id=user_id, start_date=start_28d, end_date=today
    )
    runs_history = await list_run_activities(
        db_path, user_id=user_id, start_date=start_28d, end_date=today
    )

    week_plan: dict[str, Any] | None = None
    if opengym_client is not None:
        try:
            week_plan = await opengym_client.get_week_plan()
        except Exception as exc:
            logger.warning("opengym_week_plan_unavailable", error=str(exc))

    plan = default_plan(
        profile,
        metrics_history=metrics_history,
        runs_history=runs_history,
        week_plan_from_opengym=week_plan,
        today=today,
        check_in=check_in,
    )
    await upsert_daily_plan(db_path, user_id=user_id, plan=plan)
    persisted_items = await sync_checklist_items(
        db_path, user_id=user_id, day=today, items=plan.checklist
    )
    return plan, persisted_items


async def _should_skip_automated_message(
    db_path: Path,
    user_id: int,
    tz: ZoneInfo,
    profile: UserProfile | None,
    now_utc: datetime | None = None,
) -> bool:
    if await is_user_paused(db_path, user_id):
        logger.info("automated_job_skipped_paused", user_id=user_id)
        return True
    wake = profile.schedule.wake_time if profile is not None else DEFAULT_WAKE_TIME
    sleep = profile.schedule.sleep_time if profile is not None else DEFAULT_SLEEP_TIME
    local_now = (now_utc or datetime.now(tz)).astimezone(tz).time()
    if is_in_sleep_window(local_now, wake, sleep):
        logger.info("automated_job_skipped_sleep_window", user_id=user_id)
        return True
    return False


async def morning_brief_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scheduled morning brief at wake_time + 30 min (ADR-011)."""
    job = context.job
    if job is None or not isinstance(job.data, UserJobData):
        return

    user_id = job.data.user_id
    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user_id)
    if profile is None:
        return

    tz = profile.zone_info()
    if await _should_skip_automated_message(settings.database_path, user_id, tz, profile):
        return

    today_local = datetime.now(tz).date()
    og_client: OpenGymClient | None = context.application.bot_data.get("opengym_client")
    generated = await generate_and_persist_today_plan(
        db_path=settings.database_path,
        opengym_client=og_client,
        user_id=user_id,
        today=today_local,
    )
    if generated is None:
        return
    plan, items = generated

    if plan.missing_garmin_data:
        pending_followup: dict[int, str] = context.application.bot_data.setdefault(
            "pending_sleep_followup", {}
        )
        pending_followup[user_id] = today_local.isoformat()

    text = format_morning_brief_text(plan, items)
    weather_client: WeatherClient | None = context.application.bot_data.get("weather_client")
    if weather_client is not None:
        try:
            forecast = await weather_client.get_forecast(hours=12)
            if forecast.alert_text:
                text += f"\n\n🌦️ <b>Thời tiết:</b> {html.escape(forecast.alert_text)}"
        except Exception as exc:
            logger.warning("morning_brief_weather_unavailable", error=str(exc))

    await context.bot.send_message(
        chat_id=user_id,
        text=text,
        parse_mode=ParseMode.HTML,
        reply_markup=build_checklist_keyboard(items),
    )


async def send_sleep_sync_followup(
    context: ContextTypes.DEFAULT_TYPE,
    *,
    user_id: int,
    today_local: date,
) -> None:
    """Send a short readiness update if today's morning brief went out without overnight sleep."""
    pending_followup: dict[int, str] = context.application.bot_data.get(
        "pending_sleep_followup", {}
    )
    if pending_followup.get(user_id) != today_local.isoformat():
        return

    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user_id)
    if profile is None:
        return
    if await _should_skip_automated_message(
        settings.database_path, user_id, profile.zone_info(), profile
    ):
        return

    og_client: OpenGymClient | None = context.application.bot_data.get("opengym_client")
    generated = await generate_and_persist_today_plan(
        db_path=settings.database_path,
        opengym_client=og_client,
        user_id=user_id,
        today=today_local,
    )
    if generated is None:
        return
    plan, items = generated
    pending_followup.pop(user_id, None)

    badges = {"green": "🟢 Xanh", "yellow": "🟡 Vàng", "red": "🔴 Đỏ"}
    badge = badges.get(plan.readiness.color, plan.readiness.color)
    reason = html.escape(plan.readiness.reasons[0]) if plan.readiness.reasons else ""
    await context.bot.send_message(
        chat_id=user_id,
        text=(
            f"<b>Cập nhật dữ liệu Garmin sáng nay:</b>\n"
            f"• Readiness mới: {badge} ({plan.readiness.score:.0f}/100) — {reason}\n"
            f"• Chạy bộ điều chỉnh: {html.escape(plan.run_session.title)}"
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=build_checklist_keyboard(items),
    )


async def evening_checkin_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scheduled evening check-in at sleep_time - 90 min (ADR-011)."""
    job = context.job
    if job is None or not isinstance(job.data, UserJobData):
        return

    user_id = job.data.user_id
    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user_id)
    if profile is None:
        return

    tz = profile.zone_info()
    if await _should_skip_automated_message(settings.database_path, user_id, tz, profile):
        return

    today_local = datetime.now(tz).date()
    items = await list_checklist_items(settings.database_path, user_id=user_id, day=today_local)
    remaining = [item for item in items if not item.done]

    lines = [f"<b>Check-in tối ({today_local.strftime('%d/%m')})</b>"]
    if remaining:
        lines.append(f"Còn {len(remaining)} mục chưa đánh dấu:")
        for item in remaining[:5]:
            lines.append(f"• {html.escape(item.title)}")
    else:
        lines.append("Hôm nay bạn đã hoàn thành hết checklist! 🎉")

    meals = await list_meals_for_day(settings.database_path, user_id=user_id, day=today_local)
    if meals:
        total_kcal = sum(m.estimated_kcal or 0 for m in meals)
        total_prot = sum(m.protein_g or 0.0 for m in meals)
        lines.append("")
        lines.append(
            f"<b>Bữa ăn đã ghi ({len(meals)} bữa — ước lượng):</b> "
            f"~{total_kcal} kcal · ~{total_prot:.0f}g đạm"
        )

    sleep_str = profile.schedule.sleep_time.strftime("%H:%M")
    lines.append("")
    lines.append(
        "Buổi tập hôm nay bạn thấy mức độ gắng sức (<b>RPE 1–10</b>) ở mức nào? "
        "(Bấm nút bên dưới nếu có tập)"
    )
    lines.append(f"<i>Nhắc nhẹ: chuẩn bị đi ngủ trước {sleep_str} để hồi phục tốt nhé.</i>")

    await context.bot.send_message(
        chat_id=user_id,
        text="\n".join(lines),
        parse_mode=ParseMode.HTML,
        reply_markup=build_rpe_keyboard(),
    )


async def weekly_review_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scheduled weekly review summary using WeeklyReviewService (default Sunday 20:00, ADR-011)."""
    job = context.job
    if job is None or not isinstance(job.data, UserJobData):
        return

    user_id = job.data.user_id
    settings: Settings = context.application.bot_data["settings"]
    profile = await get_profile(settings.database_path, user_id=user_id)
    if profile is None:
        return

    tz = profile.zone_info()
    if await _should_skip_automated_message(settings.database_path, user_id, tz, profile):
        return

    today_local = datetime.now(tz).date()
    review_service = context.application.bot_data.get("weekly_review_service")
    if review_service is not None:
        result = await review_service.generate_review(user_id=user_id, today=today_local)
        if result is not None:
            await context.bot.send_message(
                chat_id=user_id,
                text=result.report_html,
                parse_mode=ParseMode.HTML,
            )
            for proposal in result.pending_proposals:
                kb = InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton("✅ Lưu", callback_data=f"pa:ok:{proposal.id}"),
                            InlineKeyboardButton("✏️ Sửa", callback_data=f"pa:edit:{proposal.id}"),
                            InlineKeyboardButton("❌ Bỏ", callback_data=f"pa:no:{proposal.id}"),
                        ]
                    ]
                )
                await context.bot.send_message(
                    chat_id=user_id,
                    text=proposal.preview_text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=kb,
                )
            return

    start_7d = today_local - timedelta(days=6)
    metrics = await list_daily_metrics(
        settings.database_path, user_id=user_id, start_date=start_7d, end_date=today_local
    )
    runs = await list_run_activities(
        settings.database_path, user_id=user_id, start_date=start_7d, end_date=today_local
    )
    done_cnt, total_cnt = await get_checklist_completion_stats(
        settings.database_path, user_id=user_id, start_date=start_7d, end_date=today_local
    )

    total_km = sum(r.distance_km for r in runs)
    sleep_mins = [m.sleep_minutes for m in metrics if m.sleep_minutes is not None]
    avg_sleep = f"{mean(sleep_mins) / 60:.1f} giờ/đêm" if sleep_mins else "—"
    hrv_vals = [m.hrv_last_night_ms for m in metrics if m.hrv_last_night_ms is not None]
    avg_hrv = f"{mean(hrv_vals):.0f} ms" if hrv_vals else "—"
    chk_pct = (
        f"{done_cnt}/{total_cnt} ({int(round(done_cnt / total_cnt * 100))}%)"
        if total_cnt
        else "—"
    )

    lines = [
        f"<b>Tổng kết tuần ({start_7d.strftime('%d/%m')} – {today_local.strftime('%d/%m')})</b>",
        f"• Chạy bộ: <b>{len(runs)} buổi</b> · tổng <b>{total_km:.1f} km</b>",
        f"• Giấc ngủ TB: {avg_sleep}",
        f"• HRV TB: {avg_hrv}",
        f"• Hoàn thành checklist: {chk_pct}",
        "",
        "Dùng /week để xem kế hoạch 7 ngày tới nhé!",
    ]
    await context.bot.send_message(
        chat_id=user_id,
        text="\n".join(lines),
        parse_mode=ParseMode.HTML,
    )
