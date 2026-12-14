"""Application entrypoint for the Health Assistant Telegram bot."""

from __future__ import annotations

import structlog
from telegram import BotCommand
from telegram.ext import Application

from app.bot.handlers import BotApplication, register_handlers
from app.config import Settings
from app.integrations.garmin import GarminClient
from app.integrations.opengym_mcp import OpenGymClient
from app.jobs.garmin_sync import GarminSyncCoordinator, schedule_garmin_sync_jobs
from app.logging_config import configure_logging
from app.storage.migrations import run_migrations

logger = structlog.get_logger(__name__)


async def _post_init(application: BotApplication) -> None:
    """Initialize SQLite schema and register bot commands on startup."""
    settings: Settings = application.bot_data["settings"]
    schema_version = await run_migrations(settings.database_path)
    await application.bot.set_my_commands(
        [
            BotCommand("ping", "Kiểm tra bot đang hoạt động"),
            BotCommand("og_search", "Tìm bài tập trong openGym"),
            BotCommand("sync", "Đồng bộ dữ liệu Garmin ngay"),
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
    application.bot_data["opengym_client"] = OpenGymClient(
        url=settings.opengym_mcp_url,
        token=settings.opengym_token.get_secret_value(),
    )
    garmin_client = GarminClient(token_dir=settings.garmin_token_dir)
    application.bot_data["garmin_client"] = garmin_client
    application.bot_data["garmin_sync"] = GarminSyncCoordinator(
        garmin_client=garmin_client,
        db_path=settings.database_path,
    )
    register_handlers(application, settings)
    schedule_garmin_sync_jobs(application, settings)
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
