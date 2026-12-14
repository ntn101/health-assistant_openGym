"""Unit tests for GarminClient and interactive garmin_login CLI."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectTooManyRequestsError,
)

from app.integrations.garmin import (
    GarminAuthError,
    GarminClient,
    GarminRateLimitError,
)
from app.integrations.garmin_login import interactive_login

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "garmin"


def _load_fixture(name: str) -> Any:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


class _FakeGarminSDK:
    """Fake garminconnect.Garmin SDK for offline unit tests."""

    def __init__(
        self,
        *,
        fail_login_with: Exception | None = None,
        login_result: tuple[str | None, Any] = (None, None),
        fail_endpoint: dict[str, Exception] | None = None,
    ) -> None:
        self.fail_login_with = fail_login_with
        self.login_result = login_result
        self.fail_endpoint = fail_endpoint or {}
        self.login_calls: list[str | None] = []

    def login(self, tokenstore: str | None = None) -> tuple[str | None, Any]:
        self.login_calls.append(tokenstore)
        if self.fail_login_with is not None:
            raise self.fail_login_with
        return self.login_result

    def _maybe_fail(self, name: str) -> None:
        if name in self.fail_endpoint:
            raise self.fail_endpoint[name]

    def get_user_summary(self, cdate: str) -> dict[str, Any]:
        del cdate
        self._maybe_fail("get_user_summary")
        return dict(_load_fixture("user_summary.json"))

    def get_sleep_data(self, cdate: str) -> dict[str, Any]:
        del cdate
        self._maybe_fail("get_sleep_data")
        return dict(_load_fixture("sleep.json"))

    def get_hrv_data(self, cdate: str) -> dict[str, Any]:
        del cdate
        self._maybe_fail("get_hrv_data")
        return dict(_load_fixture("hrv.json"))

    def get_body_battery(self, startdate: str, enddate: str | None = None) -> list[dict[str, Any]]:
        del startdate, enddate
        self._maybe_fail("get_body_battery")
        return list(_load_fixture("body_battery.json"))

    def get_rhr_day(self, cdate: str) -> dict[str, Any]:
        del cdate
        self._maybe_fail("get_rhr_day")
        return dict(_load_fixture("rhr.json"))

    def get_stress_data(self, cdate: str) -> dict[str, Any]:
        del cdate
        self._maybe_fail("get_stress_data")
        return dict(_load_fixture("stress.json"))

    def get_max_metrics(self, cdate: str) -> list[dict[str, Any]]:
        del cdate
        self._maybe_fail("get_max_metrics")
        return list(_load_fixture("max_metrics.json"))

    def get_activities_by_date(
        self,
        startdate: str,
        enddate: str | None = None,
        activitytype: str | None = None,
    ) -> list[dict[str, Any]]:
        del startdate, enddate, activitytype
        self._maybe_fail("get_activities_by_date")
        return list(_load_fixture("activities_running.json"))


def _prepare_token_dir(tmp_path: Path) -> Path:
    token_dir = tmp_path / "garmin_tokens"
    token_dir.mkdir(parents=True)
    (token_dir / "garmin_tokens.json").write_text("{}", encoding="utf-8")
    return token_dir


async def test_sync_for_date_authenticates_once_and_normalizes(tmp_path: Path) -> None:
    token_dir = _prepare_token_dir(tmp_path)
    fake_sdk = _FakeGarminSDK()
    client = GarminClient(token_dir=token_dir, sdk_factory=lambda: fake_sdk)

    result = await client.sync_for_date(date(2026, 12, 14))

    assert len(fake_sdk.login_calls) == 1
    assert result.today_metrics.day == date(2026, 12, 14)
    assert result.today_metrics.sleep_score == 82
    assert result.today_metrics.hrv_status == "balanced"
    assert result.yesterday_metrics.day == date(2026, 12, 13)
    assert result.yesterday_metrics.steps == 10452
    assert len(result.runs_7d) == 2
    assert result.has_overnight_sleep is True


async def test_client_raises_auth_error_when_token_dir_empty(tmp_path: Path) -> None:
    client = GarminClient(token_dir=tmp_path / "missing_tokens", sdk_factory=_FakeGarminSDK)
    with pytest.raises(GarminAuthError):
        await client.check_connection()


async def test_client_raises_rate_limit_error_on_429(tmp_path: Path) -> None:
    token_dir = _prepare_token_dir(tmp_path)
    fake_sdk = _FakeGarminSDK(
        fail_endpoint={"get_hrv_data": GarminConnectTooManyRequestsError("429")}
    )
    client = GarminClient(token_dir=token_dir, sdk_factory=lambda: fake_sdk)

    with pytest.raises(GarminRateLimitError):
        await client.fetch_daily_metrics(date(2026, 12, 14))


async def test_client_tolerates_single_endpoint_failure(tmp_path: Path) -> None:
    token_dir = _prepare_token_dir(tmp_path)
    fake_sdk = _FakeGarminSDK(fail_endpoint={"get_max_metrics": RuntimeError("404 not found")})
    client = GarminClient(token_dir=token_dir, sdk_factory=lambda: fake_sdk)

    metrics, raw = await client.fetch_daily_metrics(date(2026, 12, 14))

    assert metrics.vo2max is None
    assert metrics.sleep_score == 82
    assert raw["max_metrics"] is None


async def test_client_propagates_auth_error_from_login(tmp_path: Path) -> None:
    token_dir = _prepare_token_dir(tmp_path)
    fake_sdk = _FakeGarminSDK(fail_login_with=GarminConnectAuthenticationError("401"))
    client = GarminClient(token_dir=token_dir, sdk_factory=lambda: fake_sdk)

    with pytest.raises(GarminAuthError):
        await client.check_connection()


def test_interactive_login_handles_mfa_and_dumps_tokens(tmp_path: Path) -> None:
    dumped_paths: list[str] = []
    resumed_codes: list[str] = []

    class _FakeClient:
        def dump(self, path: str) -> None:
            dumped_paths.append(path)

    class _FakeLoginSDK:
        def __init__(self, *, email: str, password: str, return_on_mfa: bool) -> None:
            assert email == "runner@example.com"
            assert password == "secret-pass"
            assert return_on_mfa is True
            self.client = _FakeClient()

        def login(self) -> tuple[str | None, Any]:
            return ("needs_mfa", {"ticket": "state-1"})

        def resume_login(self, state: dict[str, Any], code: str) -> tuple[None, None]:
            assert state == {"ticket": "state-1"}
            resumed_codes.append(code)
            return (None, None)

    token_dir = tmp_path / "tokens"
    saved = interactive_login(
        email="runner@example.com",
        password="secret-pass",
        token_dir=token_dir,
        input_fn=lambda _: "123456",
        sdk_cls=_FakeLoginSDK,
    )

    assert saved == token_dir
    assert resumed_codes == ["123456"]
    assert dumped_paths == [str(token_dir)]
