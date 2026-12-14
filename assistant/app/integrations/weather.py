"""Open-Meteo weather client and running-weather alert formatter (ADR-011)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
import structlog

logger = structlog.get_logger(__name__)

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
RAIN_PROB_ALERT_PCT = 60
RAIN_MM_ALERT = 1.0
HEAT_ALERT_C = 34.0


@dataclass(frozen=True)
class WeatherSummary:
    """Normalized short-term weather summary for outdoor running advice."""

    temp_min_c: float | None
    temp_max_c: float | None
    max_apparent_c: float | None
    max_rain_prob: int | None
    total_rain_mm: float
    alert_text: str | None


def summarize_open_meteo_payload(payload: dict[str, Any], *, hours: int = 12) -> WeatherSummary:
    """Pure parser converting Open-Meteo hourly JSON into a WeatherSummary + running alert."""
    hourly = payload.get("hourly")
    if not isinstance(hourly, dict):
        return WeatherSummary(None, None, None, None, 0.0, None)

    temps = [float(v) for v in (hourly.get("temperature_2m") or [])[:hours] if v is not None]
    apparent = [
        float(v) for v in (hourly.get("apparent_temperature") or [])[:hours] if v is not None
    ]
    rain_probs = [
        int(v) for v in (hourly.get("precipitation_probability") or [])[:hours] if v is not None
    ]
    rains = [float(v) for v in (hourly.get("precipitation") or [])[:hours] if v is not None]

    temp_min = round(min(temps), 1) if temps else None
    temp_max = round(max(temps), 1) if temps else None
    max_app = round(max(apparent), 1) if apparent else temp_max
    max_prob = max(rain_probs) if rain_probs else None
    total_mm = round(sum(rains), 1)

    alerts: list[str] = []
    if (max_prob is not None and max_prob >= RAIN_PROB_ALERT_PCT) or total_mm >= RAIN_MM_ALERT:
        prob_str = f"{max_prob}%" if max_prob is not None else "cao"
        alerts.append(
            f"Khả năng mưa {prob_str} (~{total_mm:.1f} mm) — cân nhắc đổi giờ chạy hoặc chạy máy."
        )
    if max_app is not None and max_app >= HEAT_ALERT_C:
        alerts.append(
            f"Trời nắng nóng (cảm nhận tới {max_app:.0f}°C) — "
            "nên chạy sớm, giảm tốc và bù điện giải."
        )

    return WeatherSummary(
        temp_min_c=temp_min,
        temp_max_c=temp_max,
        max_apparent_c=max_app,
        max_rain_prob=max_prob,
        total_rain_mm=total_mm,
        alert_text=" ".join(alerts) if alerts else None,
    )


class WeatherClient:
    """Async Open-Meteo weather client (free, no API key required)."""

    def __init__(self, *, lat: float, lon: float, timeout: float = 10.0) -> None:
        self._lat = lat
        self._lon = lon
        self._timeout = timeout

    async def get_forecast(self, *, hours: int = 12) -> WeatherSummary:
        """Fetch next `hours` hourly forecast from Open-Meteo."""
        clamped_hours = max(1, min(48, hours))
        params: dict[str, Any] = {
            "latitude": self._lat,
            "longitude": self._lon,
            "hourly": "temperature_2m,apparent_temperature,precipitation_probability,precipitation",
            "forecast_days": 2,
            "timezone": "auto",
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.get(OPEN_METEO_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()
        return summarize_open_meteo_payload(payload, hours=clamped_hours)
