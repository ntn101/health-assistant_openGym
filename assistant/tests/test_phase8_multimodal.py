"""Unit tests for Phase 8: weather alerts, meal repo, multimodal Gemini, and Google Search."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from app.agent.client import GeminiTurnResponse, GroundingSource
from app.agent.multimodal import GeminiMultimodalService
from app.bot.multimodal_handlers import (
    classify_photo_caption,
    format_garmin_screenshot_preview,
    format_meal_estimate_html,
    format_search_answer_html,
    format_video_guide_html,
)
from app.integrations.weather import summarize_open_meteo_payload
from app.storage.meal_repo import MealEstimate, list_meals_for_day, save_meal
from app.storage.migrations import run_migrations


class _StubGemini:
    def __init__(self, response: GeminiTurnResponse) -> None:
        self._response = response
        self.last_kwargs: dict[str, Any] = {}

    async def generate(self, **kwargs: Any) -> GeminiTurnResponse:
        self.last_kwargs = kwargs
        return self._response


def test_weather_summarizer_flags_rain_and_heat() -> None:
    payload = {
        "hourly": {
            "temperature_2m": [28.0, 32.0, 35.0],
            "apparent_temperature": [30.0, 35.5, 37.0],
            "precipitation_probability": [20, 75, 40],
            "precipitation": [0.0, 2.4, 0.2],
        }
    }
    summary = summarize_open_meteo_payload(payload, hours=3)
    assert summary.temp_min_c == 28.0
    assert summary.temp_max_c == 35.0
    assert summary.max_rain_prob == 75
    assert summary.total_rain_mm == 2.6
    assert summary.alert_text is not None
    assert "mưa" in summary.alert_text.lower()
    assert "nắng nóng" in summary.alert_text.lower()


def test_weather_summarizer_no_alert_when_mild() -> None:
    payload = {
        "hourly": {
            "temperature_2m": [22.0, 24.0],
            "apparent_temperature": [23.0, 25.0],
            "precipitation_probability": [10, 15],
            "precipitation": [0.0, 0.0],
        }
    }
    summary = summarize_open_meteo_payload(payload, hours=2)
    assert summary.alert_text is None


@pytest.mark.asyncio
async def test_meal_repo_and_photo_analysis(tmp_path: Path) -> None:
    db_path = tmp_path / "assistant.db"
    await run_migrations(db_path)

    est = MealEstimate(
        dishes=["Cơm gạo lứt", "Ức gà áp chảo", "Rau cải luộc"],
        portion_summary="1 chén cơm, 150g ức gà, 1 đĩa rau",
        kcal_min=480,
        kcal_max=560,
        protein_g=42.0,
        notes="Ước lượng cân bằng đạm và tinh bột tốt cho phục hồi.",
    )
    stub = _StubGemini(GeminiTurnResponse(text=est.model_dump_json()))
    service = GeminiMultimodalService(gemini_client=stub, model_fast="gemini-flash")

    result = await service.analyze_meal_photo(
        user_id=101,
        day=date(2026, 12, 15),
        image_bytes=b"fake-jpg",
        caption="bữa trưa",
    )
    assert result.kcal_min == 480
    assert "ước lượng" in format_meal_estimate_html(result).lower()

    row_id = await save_meal(
        db_path,
        user_id=101,
        estimate=result,
        logged_at=datetime(2026, 12, 15, 12, 30, tzinfo=UTC),
    )
    assert row_id > 0
    meals = await list_meals_for_day(db_path, user_id=101, day=date(2026, 12, 15))
    assert len(meals) == 1
    assert meals[0].estimated_kcal == 520


@pytest.mark.asyncio
async def test_garmin_screenshot_extraction_and_voice_and_search() -> None:
    # 1. Garmin screenshot
    stub_g = _StubGemini(
        GeminiTurnResponse(
            text=(
                '{"sleep_score": 81, "sleep_minutes": 440, '
                '"hrv_last_night_ms": 63, "resting_hr": 52}'
            )
        )
    )
    svc_g = GeminiMultimodalService(gemini_client=stub_g, model_fast="gemini-flash")
    metrics = await svc_g.extract_daily_metrics(
        b"fake-png", "image/png", date(2026, 12, 15), user_id=101
    )
    assert metrics.source == "screenshot"
    assert metrics.sleep_score == 81
    assert metrics.resting_hr == 52
    assert "81" in format_garmin_screenshot_preview(metrics)

    # 2. Voice transcription
    stub_v = _StubGemini(GeminiTurnResponse(text="Hôm nay mình chạy 5 km mệt quá"))
    svc_v = GeminiMultimodalService(gemini_client=stub_v, model_fast="gemini-flash")
    transcript = await svc_v.transcribe_voice(
        user_id=101, day=date(2026, 12, 15), audio_bytes=b"fake-ogg"
    )
    assert "5 km" in transcript

    # 3. Google Search grounding
    stub_s = _StubGemini(
        GeminiTurnResponse(
            text="Giải chạy diễn ra vào tháng 11.",
            sources=[GroundingSource(title="VnExpress Marathon", url="https://example.com/race")],
        )
    )
    svc_s = GeminiMultimodalService(gemini_client=stub_s, model_fast="gemini-flash")
    answer = await svc_s.answer_with_search(
        user_id=101, day=date(2026, 12, 15), question="Giải chạy Hà Nội tháng 11?"
    )
    assert stub_s.last_kwargs["use_google_search"] is True
    html_out = format_search_answer_html(answer)
    assert "https://example.com/race" in html_out
    assert "VnExpress Marathon" in html_out


def test_classify_photo_caption() -> None:
    assert classify_photo_caption("Bữa trưa hôm nay") == "meal"
    assert classify_photo_caption("ảnh Garmin ngủ đêm qua") == "garmin"
    assert classify_photo_caption("ảnh đẹp") is None
    assert classify_photo_caption(None) is None


@pytest.mark.asyncio
async def test_find_exercise_video_prioritizes_youtube_links() -> None:
    stub = _StubGemini(
        GeminiTurnResponse(
            text="• Giữ lưng thẳng\n• Đẩy hông ra sau",
            sources=[
                GroundingSource(title="Blog guide", url="https://example.com/rdl"),
                GroundingSource(
                    title="RDL Form YouTube", url="https://www.youtube.com/watch?v=abc123"
                ),
            ],
        )
    )
    svc = GeminiMultimodalService(gemini_client=stub, model_fast="gemini-flash")
    ans = await svc.find_exercise_video(
        user_id=101, day=date(2026, 12, 14), exercise_name="Romanian Deadlift"
    )
    assert stub.last_kwargs["use_google_search"] is True
    html_out = format_video_guide_html("Romanian Deadlift", "hamstring · barbell", ans)
    assert "Romanian Deadlift" in html_out
    yt_pos = html_out.index("youtube.com/watch?v=abc123")
    blog_pos = html_out.index("example.com/rdl")
    assert yt_pos < blog_pos
