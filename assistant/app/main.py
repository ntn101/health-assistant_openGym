"""Application entrypoint for the Health Assistant Telegram bot."""

from __future__ import annotations

import structlog
from telegram import BotCommand
from telegram.ext import Application

from app.agent.client import GeminiClient
from app.agent.multimodal import GeminiMultimodalService
from app.agent.orchestrator import AgentOrchestrator
from app.agent.weekly_review import WeeklyReviewService
from app.bot.handlers import BotApplication, register_handlers
from app.config import Settings
from app.integrations.garmin import GarminClient
from app.integrations.opengym_mcp import OpenGymClient
from app.integrations.weather import WeatherClient
from app.jobs.alerts import ErrorAlertTracker
from app.jobs.garmin_sync import GarminSyncCoordinator
from app.jobs.scheduler import schedule_all_users_jobs
from app.logging_config import configure_logging
from app.storage.migrations import run_migrations

logger = structlog.get_logger(__name__)


async def _post_init(application: BotApplication) -> None:
    """Initialize SQLite schema and register bot commands on startup."""
    settings: Settings = application.bot_data["settings"]
    schema_version = await run_migrations(settings.database_path)
    await schedule_all_users_jobs(application, settings)
    await application.bot.set_my_commands(
        [
            BotCommand("start", "Chào và thiết lập hồ sơ cá nhân"),
            BotCommand("today", "Kế hoạch tập luyện & checklist hôm nay"),
            BotCommand("checklist", "Checklist hôm nay có nút đánh dấu"),
            BotCommand("readiness", "Điểm sẵn sàng & check-in sáng"),
            BotCommand("week", "Kế hoạch 7 ngày (chạy + sức mạnh)"),
            BotCommand("review", "Chạy tổng kết tuần & đề xuất điều chỉnh ngay"),
            BotCommand("ask", "Hỏi đáp kiến thức có nguồn Google Search"),
            BotCommand("sync", "Đồng bộ dữ liệu Garmin ngay"),
            BotCommand("profile", "Xem hoặc sửa hồ sơ cá nhân"),
            BotCommand("goal", "Xem hoặc sửa mục tiêu tập luyện"),
            BotCommand("schedule", "Xem hoặc sửa lịch sinh hoạt & tập"),
            BotCommand("pause", "Tạm dừng tin nhắn tự động"),
            BotCommand("resume", "Bật lại tin nhắn tự động"),
            BotCommand("og_search", "Tìm bài tập trong openGym"),
            BotCommand("video", "Xem video hướng dẫn động tác tập"),
            BotCommand("ping", "Kiểm tra bot đang hoạt động"),
            BotCommand("cancel", "Hủy thao tác đang nhập"),
        ]
    )
    logger.info(
        "assistant_initialized",
        schema_version=schema_version,
        timezone=settings.default_timezone,
        allowed_users_count=len(settings.telegram_allowed_user_ids),
    )


def build_application(settings: Settings) -> BotApplication:
    """Build and configure the python-telegram-bot Application instance."""
    application: BotApplication = (
        Application.builder()
        .token(settings.telegram_bot_token.get_secret_value())
        .post_init(_post_init)
        .build()
    )
    application.bot_data["settings"] = settings
    opengym_client = OpenGymClient(
        url=settings.opengym_mcp_url,
        token=settings.opengym_token.get_secret_value(),
    )
    application.bot_data["opengym_client"] = opengym_client
    gemini_client = GeminiClient(
        api_key=settings.gemini_api_key.get_secret_value(),
        default_model_fast=settings.gemini_model_fast,
        default_model_smart=settings.gemini_model_smart,
        db_path=settings.database_path,
        daily_request_cap=settings.llm_daily_request_cap,
    )
    weather_client = WeatherClient(lat=settings.home_lat, lon=settings.home_lon)
    application.bot_data["weather_client"] = weather_client
    application.bot_data["gemini_client"] = gemini_client
    application.bot_data["multimodal_service"] = GeminiMultimodalService(
        gemini_client=gemini_client,
        model_fast=settings.gemini_model_fast,
    )
    application.bot_data["weekly_review_service"] = WeeklyReviewService(
        gemini_client=gemini_client,
        opengym_client=opengym_client,
        db_path=settings.database_path,
        model_smart=settings.gemini_model_smart,
    )
    application.bot_data["agent_orchestrator"] = AgentOrchestrator(
        gemini_client=gemini_client,
        opengym_client=opengym_client,
        weather_client=weather_client,
        db_path=settings.database_path,
        model_fast=settings.gemini_model_fast,
        model_smart=settings.gemini_model_smart,
    )
    application.bot_data["error_alerts"] = ErrorAlertTracker()
    garmin_client = GarminClient(token_dir=settings.garmin_token_dir)
    application.bot_data["garmin_client"] = garmin_client
    application.bot_data["garmin_sync"] = GarminSyncCoordinator(
        garmin_client=garmin_client,
        db_path=settings.database_path,
    )
    register_handlers(application, settings)
    return application


def main() -> None:
    """Load settings, configure logging, and run Telegram long polling."""
    settings = Settings()  # type: ignore[call-arg]
    configure_logging(settings.log_level)
    logger.info("assistant_starting", log_level=settings.log_level)
    application = build_application(settings)
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
