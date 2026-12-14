"""UserProfile Pydantic models, openGym equipment vocabulary, and Vietnamese input parsers."""

from __future__ import annotations

import re
from datetime import date, time
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator

Sex = Literal["male", "female", "other"]
PrimaryGoal = Literal["run_distance", "fat_loss", "general_fitness", "muscle_gain"]
WorkoutWindow = Literal["morning", "noon", "evening", "flexible"]

# Exact equipment enum values from openGym MCP schema (docs/opengym-tools.json).
OPENGYM_EQUIPMENT_VOCAB: frozenset[str] = frozenset(
    {
        "body weight",
        "dumbbell",
        "cable",
        "barbell",
        "leverage machine",
        "band",
        "kettlebell",
        "resistance band",
        "weighted",
        "suspension trainer",
        "smith machine",
        "stability ball",
        "ez barbell",
        "medicine ball",
        "roller",
        "sled machine",
        "massage ball",
        "weight plate",
        "rope",
        "assisted",
        "landmine",
        "bosu ball",
        "sandbag",
        "trap bar",
        "olympic barbell",
        "elliptical machine",
        "stationary bike",
        "wheel roller",
        "macebell",
        "tire",
        "hammer",
        "skierg machine",
        "stepmill machine",
        "upper body ergometer",
        "clubbell",
        "bench",
        "adjustable bench",
        "pull-up bar",
    }
)

# Common subset shown as quick-pick buttons during Telegram onboarding.
ONBOARDING_EQUIPMENT_CHOICES: tuple[tuple[str, str], ...] = (
    ("body weight", "Trọng lượng cơ thể"),
    ("dumbbell", "Tạ đơn (dumbbell)"),
    ("barbell", "Tạ đòn (barbell)"),
    ("kettlebell", "Tạ ấm (kettlebell)"),
    ("band", "Dây kháng lực (band)"),
    ("pull-up bar", "Xà đơn (pull-up bar)"),
    ("bench", "Ghế tập (bench)"),
    ("cable", "Máy kéo cáp (cable)"),
    ("leverage machine", "Máy gym (machine)"),
)

ACTIVITY_CHOICES: tuple[tuple[str, str], ...] = (
    ("running", "Chạy bộ"),
    ("strength", "Tập tạ / Sức mạnh"),
    ("cycling", "Đạp xe"),
    ("walking", "Đi bộ"),
    ("yoga", "Yoga / Giãn cơ"),
    ("swimming", "Bơi lội"),
)

GOAL_LABELS: dict[PrimaryGoal, str] = {
    "run_distance": "Chạy cự ly / cải thiện tốc độ",
    "fat_loss": "Giảm mỡ, giữ cơ",
    "general_fitness": "Khỏe tổng quát & dẻo dai",
    "muscle_gain": "Tăng cơ & sức mạnh",
}

SEX_LABELS: dict[Sex, str] = {
    "male": "Nam",
    "female": "Nữ",
    "other": "Khác",
}

WINDOW_LABELS: dict[WorkoutWindow, str] = {
    "morning": "Buổi sáng",
    "noon": "Buổi trưa",
    "evening": "Buổi tối",
    "flexible": "Linh hoạt",
}


class GoalProfile(BaseModel):
    """User's primary training goal with optional measurable target and deadline."""

    primary_goal: PrimaryGoal | None = None
    target_description: str | None = Field(default=None, max_length=200)
    target_date: date | None = None


class ScheduleProfile(BaseModel):
    """Daily routine and training schedule (drives ADR-011 dynamic jobs)."""

    work_days: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5])
    work_start: time = Field(default_factory=lambda: time(8, 30))
    work_end: time = Field(default_factory=lambda: time(17, 30))
    wake_time: time = Field(default_factory=lambda: time(6, 0))
    sleep_time: time = Field(default_factory=lambda: time(23, 0))
    preferred_workout_window: WorkoutWindow = "morning"
    sessions_per_week: int = Field(default=4, ge=1, le=7)
    weekly_review_day: int = Field(default=7, ge=1, le=7)
    weekly_review_time: time = Field(default_factory=lambda: time(20, 0))

    @field_validator("work_days")
    @classmethod
    def _validate_work_days(cls, value: list[int]) -> list[int]:
        deduped: list[int] = []
        for day in value:
            if day < 1 or day > 7:
                raise ValueError("Ngày làm việc phải từ 1 (Thứ 2) đến 7 (Chủ nhật).")
            if day not in deduped:
                deduped.append(day)
        return sorted(deduped)


class UserProfile(BaseModel):
    """Complete user profile stored in SQLite `profiles.data_json`."""

    birth_year: int | None = Field(default=None, ge=1930, le=2015)
    sex: Sex | None = None
    height_cm: float | None = Field(default=None, ge=100.0, le=250.0)
    weight_kg: float | None = Field(default=None, ge=30.0, le=250.0)
    resting_hr_manual: int | None = Field(default=None, ge=30, le=120)
    max_hr_manual: int | None = Field(default=None, ge=120, le=230)
    injuries_or_conditions: list[str] = Field(default_factory=list)
    goal: GoalProfile = Field(default_factory=GoalProfile)
    preferred_activities: list[str] = Field(default_factory=list)
    equipment: list[str] = Field(default_factory=list)
    schedule: ScheduleProfile = Field(default_factory=ScheduleProfile)
    timezone: str = "Asia/Ho_Chi_Minh"
    onboarding_completed: bool = False

    @field_validator("equipment")
    @classmethod
    def _validate_equipment(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            normalized = item.strip().lower()
            if normalized not in OPENGYM_EQUIPMENT_VOCAB:
                raise ValueError(f"Dụng cụ không thuộc từ vựng openGym: {item}")
            if normalized not in cleaned:
                cleaned.append(normalized)
        return cleaned

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Múi giờ không hợp lệ: {value}") from exc
        return value

    def zone_info(self) -> ZoneInfo:
        """Return ZoneInfo for this user's configured timezone."""
        return ZoneInfo(self.timezone)


# ---------------------------------------------------------------------------
# Pure Vietnamese input parsers (used by onboarding & quick-edit commands)
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")
_TIME_TOKEN_RE = re.compile(r"\b(\d{1,2})\s*[:hH]\s*(\d{2})\b")
_RHR_RE = re.compile(
    r"(?:rhr|nhịp\s*tim\s*nghỉ|tim\s*nghỉ)\s*[:=]?\s*(\d{2,3})\s*(?:bpm)?",
    re.IGNORECASE,
)
_MAX_HR_RE = re.compile(
    r"(?:max\s*hr|hr\s*max|max|tối\s*đa)\s*[:=]?\s*(\d{3})\s*(?:bpm)?",
    re.IGNORECASE,
)
_DATE_DMY_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b")
_DATE_ISO_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_DAY_RANGE_RE = re.compile(r"t([2-7]|cn)\s*-\s*t?([2-7]|cn)", re.IGNORECASE)
_NONE_KEYWORDS = frozenset({"không", "khong", "không có", "khong co", "none", "ko", "k", "-"})


def parse_body_stats(raw: str) -> tuple[int, float, float]:
    """Parse 'birth_year height_cm weight_kg' (e.g. '1995 172 68.5' or '1992, 175cm, 72,5kg')."""
    text = raw.strip()
    if not text:
        raise ValueError("Vui lòng nhập đủ: năm sinh, chiều cao (cm), cân nặng (kg).")

    # Normalize decimal commas inside numbers (e.g. "72,5kg" -> "72.5kg") without breaking ", "
    normalized = re.sub(r"(\d),(\d)", r"\1.\2", text)
    matches = _NUMBER_RE.findall(normalized)
    if len(matches) < 3:
        raise ValueError(
            "Mình cần 3 số theo thứ tự: năm sinh, chiều cao (cm), cân nặng (kg). "
            "Ví dụ: 1995 172 68.5"
        )

    birth_year = int(float(matches[0]))
    height_cm = float(matches[1])
    weight_kg = float(matches[2])

    if not (1930 <= birth_year <= 2015):
        raise ValueError("Năm sinh cần nằm trong khoảng 1930–2015.")
    if not (100.0 <= height_cm <= 250.0):
        raise ValueError("Chiều cao cần nằm trong khoảng 100–250 cm.")
    if not (30.0 <= weight_kg <= 250.0):
        raise ValueError("Cân nặng cần nằm trong khoảng 30–250 kg.")

    return birth_year, height_cm, weight_kg


def parse_hr_and_health(raw: str) -> tuple[int | None, int | None, list[str]]:
    """Parse optional resting HR, max HR, and injury/health notes from free-form text."""
    text = raw.strip()
    if not text or text.lower() in _NONE_KEYWORDS:
        return None, None, []

    rhr: int | None = None
    max_hr: int | None = None

    remaining = text
    rhr_match = _RHR_RE.search(remaining)
    if rhr_match:
        val = int(rhr_match.group(1))
        if not (30 <= val <= 120):
            raise ValueError("Nhịp tim nghỉ cần nằm trong khoảng 30–120 bpm.")
        rhr = val
        remaining = remaining[: rhr_match.start()] + " " + remaining[rhr_match.end() :]

    max_match = _MAX_HR_RE.search(remaining)
    if max_match:
        val = int(max_match.group(1))
        if not (120 <= val <= 230):
            raise ValueError("Nhịp tim tối đa cần nằm trong khoảng 120–230 bpm.")
        max_hr = val
        remaining = remaining[: max_match.start()] + " " + remaining[max_match.end() :]

    notes: list[str] = []
    for part in re.split(r"[,;\n]+", remaining):
        cleaned = part.strip(" .:-")
        if cleaned and cleaned.lower() not in _NONE_KEYWORDS:
            notes.append(cleaned)

    return rhr, max_hr, notes


def parse_goal_details(raw: str) -> tuple[str | None, date | None]:
    """Extract target description and optional deadline (DD/MM/YYYY or YYYY-MM-DD)."""
    text = raw.strip()
    if not text or text.lower() in _NONE_KEYWORDS:
        return None, None

    target_date: date | None = None
    remaining = text

    iso_match = _DATE_ISO_RE.search(remaining)
    dmy_match = _DATE_DMY_RE.search(remaining)
    if iso_match:
        y, m, d = int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))
        try:
            target_date = date(y, m, d)
        except ValueError as exc:
            raise ValueError("Ngày hạn mục tiêu không hợp lệ.") from exc
        remaining = remaining[: iso_match.start()] + " " + remaining[iso_match.end() :]
    elif dmy_match:
        d, m, y = int(dmy_match.group(1)), int(dmy_match.group(2)), int(dmy_match.group(3))
        try:
            target_date = date(y, m, d)
        except ValueError as exc:
            raise ValueError("Ngày hạn mục tiêu không hợp lệ (dùng DD/MM/YYYY).") from exc
        remaining = remaining[: dmy_match.start()] + " " + remaining[dmy_match.end() :]

    # Strip trailing connector words like "trước", "đến", "hạn"
    cleaned = re.sub(r"[\s,;:-]+(trước|đến|hạn)\s*$", "", remaining, flags=re.IGNORECASE)
    cleaned = cleaned.strip(" ,;:-")
    return (cleaned or None), target_date


def _parse_time_tuple(hour_str: str, minute_str: str) -> time:
    hour, minute = int(hour_str), int(minute_str)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Giờ không hợp lệ: {hour_str}:{minute_str}")
    return time(hour=hour, minute=minute)


def parse_wake_sleep(raw: str) -> tuple[time, time]:
    """Parse wake_time and sleep_time (e.g. '06:00 23:00' or '5:30 - 22:30')."""
    matches = _TIME_TOKEN_RE.findall(raw.strip())
    if len(matches) < 2:
        raise ValueError("Vui lòng nhập 2 mốc giờ: giờ thức và giờ ngủ. Ví dụ: 06:00 23:00")

    wake = _parse_time_tuple(matches[0][0], matches[0][1])
    sleep = _parse_time_tuple(matches[1][0], matches[1][1])
    if wake == sleep:
        raise ValueError("Giờ thức và giờ ngủ không được trùng nhau.")
    return wake, sleep


def _vn_day_to_iso(token: str) -> int:
    lower = token.lower()
    if lower == "cn":
        return 7
    num = int(lower)
    return num - 1  # T2 -> 1 ... T7 -> 6


def parse_work_schedule(raw: str) -> tuple[list[int], time, time]:
    """Parse work hours and days (e.g. '08:30-17:30 T2-T6' or 'linh hoạt')."""
    text = raw.strip()
    if not text:
        raise ValueError("Vui lòng nhập giờ làm việc (ví dụ: 08:30-17:30 T2-T6) hoặc 'linh hoạt'.")

    lower = text.lower()
    if "linh hoạt" in lower or "linh hoat" in lower or "tự do" in lower or lower in _NONE_KEYWORDS:
        return [], time(9, 0), time(17, 0)

    times = _TIME_TOKEN_RE.findall(text)
    if len(times) < 2:
        raise ValueError(
            "Vui lòng nhập giờ bắt đầu và kết thúc làm việc. Ví dụ: 08:30-17:30 T2-T6"
        )

    start = _parse_time_tuple(times[0][0], times[0][1])
    end = _parse_time_tuple(times[1][0], times[1][1])
    if end <= start:
        raise ValueError("Giờ kết thúc làm việc cần sau giờ bắt đầu.")

    day_match = _DAY_RANGE_RE.search(text)
    if day_match:
        d_start = _vn_day_to_iso(day_match.group(1))
        d_end = _vn_day_to_iso(day_match.group(2))
        if d_start <= d_end:
            days = list(range(d_start, d_end + 1))
        else:
            days = list(range(d_start, 8)) + list(range(1, d_end + 1))
    else:
        days = [1, 2, 3, 4, 5]

    return sorted(set(days)), start, end
