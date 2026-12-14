"""Multimodal Gemini services: meal photo, Garmin screenshot fallback, voice, and Google Search."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from google.genai import types
from pydantic import BaseModel

from app.agent.client import GeminiClientProtocol, GroundingSource
from app.agent.context_card import load_system_prompt
from app.integrations.garmin_models import DailyMetrics, HrvStatus
from app.storage.meal_repo import MealEstimate


class GarminScreenshotDraft(BaseModel):
    """Structured fields extracted by Gemini Vision from a Garmin Connect screenshot."""

    sleep_score: int | None = None
    sleep_minutes: int | None = None
    hrv_last_night_ms: float | None = None
    hrv_weekly_avg_ms: float | None = None
    hrv_status: HrvStatus | None = None
    body_battery_morning: int | None = None
    resting_hr: int | None = None
    stress_avg: int | None = None
    steps: int | None = None
    vo2max: float | None = None


@dataclass(frozen=True)
class SearchAnswer:
    """Grounded knowledge answer with optional web source citations."""

    text: str
    sources: list[GroundingSource]


class GeminiMultimodalService:
    """Handles photos (meals & Garmin screenshots), voice notes, and Google Search grounding."""

    def __init__(
        self,
        *,
        gemini_client: GeminiClientProtocol,
        model_fast: str,
        system_prompt: str | None = None,
    ) -> None:
        self._gemini = gemini_client
        self._model_fast = model_fast
        self._system_prompt = system_prompt or load_system_prompt()

    async def analyze_meal_photo(
        self,
        *,
        user_id: int,
        day: date,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        caption: str = "",
    ) -> MealEstimate:
        """Estimate dishes, kcal range, and protein from a meal photo (always an estimate)."""
        prompt = (
            "Phân tích ảnh bữa ăn này và trả về JSON theo schema MealEstimate bằng tiếng Việt. "
            "Ước lượng khoảng calo (kcal_min–kcal_max) và đạm (protein_g) thận trọng, "
            "ghi rõ trong notes đây là ước lượng và gợi ý nhẹ nhàng (đủ đạm, rau, nước; "
            "không phán xét cơ thể, không khuyến khích ăn cực đoan)."
        )
        if caption.strip():
            prompt += f"\nMô tả thêm từ người dùng: {caption.strip()}"

        contents = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                    types.Part.from_text(text=prompt),
                ],
            )
        ]
        turn = await self._gemini.generate(
            user_id=user_id,
            day=day,
            contents=contents,
            system_instruction=self._system_prompt,
            model=self._model_fast,
            response_schema=MealEstimate,
            temperature=0.2,
        )
        return MealEstimate.model_validate_json(turn.text)

    async def extract_daily_metrics(
        self,
        image_bytes: bytes,
        mime_type: str,
        target_day: date,
        *,
        user_id: int = 0,
    ) -> DailyMetrics:
        """Extract DailyMetrics(source='screenshot') from a Garmin Connect screenshot (ADR-007)."""
        prompt = (
            "Đọc các chỉ số hiển thị trên ảnh chụp màn hình ứng dụng Garmin Connect này "
            "và trả về JSON theo schema GarminScreenshotDraft. "
            "Chỉ số nào không thấy rõ trên ảnh thì để null, tuyệt đối không bịa số."
        )
        contents = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                    types.Part.from_text(text=prompt),
                ],
            )
        ]
        turn = await self._gemini.generate(
            user_id=user_id,
            day=target_day,
            contents=contents,
            system_instruction=self._system_prompt,
            model=self._model_fast,
            response_schema=GarminScreenshotDraft,
            temperature=0.1,
        )
        draft = GarminScreenshotDraft.model_validate_json(turn.text)
        return DailyMetrics(
            day=target_day,
            sleep_score=draft.sleep_score,
            sleep_minutes=draft.sleep_minutes,
            hrv_last_night_ms=draft.hrv_last_night_ms,
            hrv_weekly_avg_ms=draft.hrv_weekly_avg_ms,
            hrv_status=draft.hrv_status,
            body_battery_morning=draft.body_battery_morning,
            resting_hr=draft.resting_hr,
            stress_avg=draft.stress_avg,
            steps=draft.steps,
            vo2max=draft.vo2max,
            source="screenshot",
        )

    async def transcribe_voice(
        self,
        *,
        user_id: int,
        day: date,
        audio_bytes: bytes,
        mime_type: str = "audio/ogg",
    ) -> str:
        """Transcribe a Telegram voice note (ogg/opus) into clean Vietnamese text."""
        prompt = (
            "Chép lời chính xác nội dung tin nhắn thoại tiếng Việt sau đây. "
            "Chỉ trả về đúng câu người dùng nói, không thêm lời giải thích."
        )
        contents = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                    types.Part.from_text(text=prompt),
                ],
            )
        ]
        turn = await self._gemini.generate(
            user_id=user_id,
            day=day,
            contents=contents,
            system_instruction=self._system_prompt,
            model=self._model_fast,
            temperature=0.1,
        )
        return turn.text.strip()

    async def answer_with_search(
        self,
        *,
        user_id: int,
        day: date,
        question: str,
    ) -> SearchAnswer:
        """Answer a knowledge question using Gemini Google Search grounding with citations."""
        contents = [
            types.Content(
                role="user",
                parts=[types.Part.from_text(text=question)],
            )
        ]
        turn = await self._gemini.generate(
            user_id=user_id,
            day=day,
            contents=contents,
            system_instruction=self._system_prompt,
            model=self._model_fast,
            use_google_search=True,
            temperature=0.3,
        )
        return SearchAnswer(text=turn.text.strip(), sources=turn.sources)

    async def find_exercise_video(
        self,
        *,
        user_id: int,
        day: date,
        exercise_name: str,
    ) -> SearchAnswer:
        """Find concise Vietnamese form cues and public YouTube tutorial links via Google Search."""
        prompt = (
            f"Tìm video hướng dẫn kỹ thuật động tác tập '{exercise_name}' trên YouTube "
            "(video công khai, ngắn gọn, chuẩn kỹ thuật). "
            "Trả lời tiếng Việt thật ngắn (3–4 gạch đầu dòng cách thực hiện & lỗi hay gặp), "
            "kèm link YouTube trực tiếp nếu tìm thấy."
        )
        contents = [
            types.Content(
                role="user",
                parts=[types.Part.from_text(text=prompt)],
            )
        ]
        turn = await self._gemini.generate(
            user_id=user_id,
            day=day,
            contents=contents,
            system_instruction=self._system_prompt,
            model=self._model_fast,
            use_google_search=True,
            temperature=0.2,
        )
        return SearchAnswer(text=turn.text.strip(), sources=turn.sources)
