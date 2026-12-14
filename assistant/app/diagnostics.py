"""Smoke-test diagnostics CLI for Health Assistant integrations."""

from __future__ import annotations

import asyncio
import sys

from telegram import Bot

from app.config import Settings
from app.integrations.garmin import GarminAuthError, GarminClient, GarminError
from app.integrations.opengym_mcp import OpenGymClient


def _env_status_rows(settings: Settings) -> list[tuple[str, str]]:
    """Return (variable_name, 'SET' | 'NOT SET') without exposing secret values."""
    checks: list[tuple[str, bool]] = [
        ("TELEGRAM_BOT_TOKEN", bool(settings.telegram_bot_token.get_secret_value().strip())),
        ("TELEGRAM_ALLOWED_USER_IDS", bool(settings.telegram_allowed_user_ids)),
        ("OPENGYM_MCP_URL", bool(settings.opengym_mcp_url.strip())),
        ("OPENGYM_TOKEN", bool(settings.opengym_token.get_secret_value().strip())),
        ("GEMINI_API_KEY", bool(settings.gemini_api_key.get_secret_value().strip())),
        ("GARMIN_EMAIL", bool(settings.garmin_email.strip())),
        ("GARMIN_PASSWORD", bool(settings.garmin_password.get_secret_value().strip())),
    ]
    return [(name, "SET" if is_set else "NOT SET") for name, is_set in checks]


async def run_diagnostics(settings: Settings) -> bool:
    """Run integration smoke tests and print a summary without leaking secrets."""
    all_ok = True

    print("=== Environment ===")
    for name, status in _env_status_rows(settings):
        print(f"  {name}: {status}")

    print("\n=== openGym MCP ===")
    opengym = OpenGymClient(
        url=settings.opengym_mcp_url,
        token=settings.opengym_token.get_secret_value(),
    )
    try:
        tools = await opengym.list_tools()
        search_res = await opengym.search_exercises(query="squat", limit=1)
        exercises = search_res.get("exercises", [])
        sample = (
            f"{exercises[0].get('name')} (id={exercises[0].get('id')})"
            if isinstance(exercises, list) and exercises
            else "no matches"
        )
        print(f"  status: OK | tools={len(tools)} | sample_squat={sample}")
    except Exception as exc:
        all_ok = False
        print(f"  status: ERROR | {type(exc).__name__}: {exc}")

    print("\n=== Telegram ===")
    try:
        bot = Bot(token=settings.telegram_bot_token.get_secret_value())
        async with bot:
            me = await bot.get_me()
        print(f"  status: OK | bot=@{me.username}")
    except Exception as exc:
        all_ok = False
        print(f"  status: ERROR | {type(exc).__name__}: {exc}")

    print("\n=== Gemini ===")
    print("  status: TODO (Phase 6)")

    print("\n=== Garmin ===")
    garmin = GarminClient(token_dir=settings.garmin_token_dir)
    if not garmin.has_cached_tokens():
        all_ok = False
        print(
            "  status: NOT LOGGED IN | run: "
            "docker compose run --rm -it assistant python -m app.integrations.garmin_login"
        )
    else:
        try:
            status = await garmin.check_connection()
            print(f"  status: {status} | token_dir={settings.garmin_token_dir}")
        except GarminAuthError:
            all_ok = False
            print(
                "  status: AUTH EXPIRED | run: "
                "docker compose run --rm -it assistant python -m app.integrations.garmin_login"
            )
        except GarminError as exc:
            all_ok = False
            print(f"  status: ERROR | {type(exc).__name__}: {exc}")

    return all_ok


def main() -> None:
    """CLI entrypoint for `python -m app.diagnostics`."""
    settings = Settings()  # type: ignore[call-arg]
    ok = asyncio.run(run_diagnostics(settings))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
