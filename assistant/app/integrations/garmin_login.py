"""Interactive CLI to authenticate with Garmin Connect (including 2FA) and save tokens."""

from __future__ import annotations

import getpass
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from garminconnect import (
    Garmin,
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from app.config import Settings


def interactive_login(
    *,
    email: str,
    password: str,
    token_dir: Path,
    input_fn: Callable[[str], str] = input,
    getpass_fn: Callable[[str], str] = getpass.getpass,
    sdk_cls: type[Any] = Garmin,
) -> Path:
    """Authenticate interactively with Garmin Connect and persist tokens to token_dir."""
    resolved_email = email.strip() or input_fn("Garmin email: ").strip()
    resolved_password = password or getpass_fn("Garmin password: ")
    if not resolved_email or not resolved_password:
        raise ValueError("Email và mật khẩu Garmin không được để trống.")

    token_dir.mkdir(parents=True, exist_ok=True)
    sdk = sdk_cls(email=resolved_email, password=resolved_password, return_on_mfa=True)
    status, client_state = sdk.login()
    if status == "needs_mfa":
        mfa_code = input_fn("Nhập mã 2FA (MFA) Garmin: ").strip()
        if not mfa_code:
            raise ValueError("Mã 2FA không được để trống.")
        sdk.resume_login(client_state, mfa_code)

    sdk.client.dump(str(token_dir))
    return token_dir


def main() -> None:
    """CLI entrypoint: `python -m app.integrations.garmin_login`."""
    settings = Settings()  # type: ignore[call-arg]
    try:
        saved_dir = interactive_login(
            email=settings.garmin_email,
            password=settings.garmin_password.get_secret_value(),
            token_dir=settings.garmin_token_dir,
        )
    except GarminConnectTooManyRequestsError:
        print("Lỗi: Garmin tạm chặn do quá nhiều yêu cầu (429/427). Hãy chờ vài phút rồi thử lại.")
        sys.exit(1)
    except GarminConnectAuthenticationError:
        print("Lỗi: Sai email/mật khẩu hoặc mã 2FA Garmin. Vui lòng kiểm tra lại.")
        sys.exit(1)
    except GarminConnectConnectionError as exc:
        print(f"Lỗi kết nối tới Garmin Connect: {exc}")
        sys.exit(1)
    except ValueError as exc:
        print(f"Lỗi: {exc}")
        sys.exit(1)

    print(f"Đăng nhập Garmin thành công! Token đã được lưu tại: {saved_dir}")


if __name__ == "__main__":
    main()
