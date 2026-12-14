"""Unit tests for UserProfile Pydantic validation and Vietnamese input parsers."""

from __future__ import annotations

from datetime import date, time

import pytest
from pydantic import ValidationError

from app.storage.profile_models import (
    OPENGYM_EQUIPMENT_VOCAB,
    GoalProfile,
    ScheduleProfile,
    UserProfile,
    parse_body_stats,
    parse_goal_details,
    parse_hr_and_health,
    parse_wake_sleep,
    parse_work_schedule,
)


def test_user_profile_defaults_match_adr011() -> None:
    profile = UserProfile()

    assert profile.schedule.wake_time == time(6, 0)
    assert profile.schedule.sleep_time == time(23, 0)
    assert profile.schedule.work_days == [1, 2, 3, 4, 5]
    assert profile.schedule.weekly_review_day == 7
    assert profile.schedule.weekly_review_time == time(20, 0)
    assert profile.timezone == "Asia/Ho_Chi_Minh"
    assert profile.onboarding_completed is False


@pytest.mark.parametrize("height_cm", [99.9, 250.1, 0.0, -10.0])
def test_user_profile_rejects_out_of_range_height(height_cm: float) -> None:
    with pytest.raises(ValidationError):
        UserProfile(height_cm=height_cm)


@pytest.mark.parametrize("weight_kg", [29.9, 250.1, 0.0])
def test_user_profile_rejects_out_of_range_weight(weight_kg: float) -> None:
    with pytest.raises(ValidationError):
        UserProfile(weight_kg=weight_kg)


@pytest.mark.parametrize("birth_year", [1929, 2016])
def test_user_profile_rejects_out_of_range_birth_year(birth_year: int) -> None:
    with pytest.raises(ValidationError):
        UserProfile(birth_year=birth_year)


def test_user_profile_accepts_boundary_values() -> None:
    profile = UserProfile(
        birth_year=1930,
        sex="male",
        height_cm=100.0,
        weight_kg=30.0,
        resting_hr_manual=30,
        max_hr_manual=230,
        equipment=["body weight", "dumbbell", "pull-up bar"],
        schedule=ScheduleProfile(sessions_per_week=7),
    )

    assert profile.height_cm == 100.0
    assert profile.weight_kg == 30.0
    assert profile.equipment == ["body weight", "dumbbell", "pull-up bar"]


def test_user_profile_rejects_unknown_opengym_equipment() -> None:
    with pytest.raises(ValidationError):
        UserProfile(equipment=["body weight", "magic_wand"])


def test_user_profile_deduplicates_equipment_preserving_order() -> None:
    profile = UserProfile(equipment=["dumbbell", "body weight", "dumbbell"])
    assert profile.equipment == ["dumbbell", "body weight"]


def test_user_profile_rejects_invalid_timezone() -> None:
    with pytest.raises(ValidationError):
        UserProfile(timezone="Mars/Phobos")


def test_schedule_profile_rejects_invalid_sessions_and_work_days() -> None:
    with pytest.raises(ValidationError):
        ScheduleProfile(sessions_per_week=0)
    with pytest.raises(ValidationError):
        ScheduleProfile(sessions_per_week=8)
    with pytest.raises(ValidationError):
        ScheduleProfile(work_days=[0, 8])


def test_opengym_vocab_contains_expected_core_items() -> None:
    for item in ("body weight", "dumbbell", "barbell", "band", "kettlebell", "pull-up bar"):
        assert item in OPENGYM_EQUIPMENT_VOCAB


def test_parse_body_stats_valid() -> None:
    birth_year, height_cm, weight_kg = parse_body_stats("1995 172 68.5")
    assert birth_year == 1995
    assert height_cm == 172.0
    assert weight_kg == 68.5


def test_parse_body_stats_accepts_commas_and_units() -> None:
    birth_year, height_cm, weight_kg = parse_body_stats("1992, 175cm, 72,5kg")
    assert birth_year == 1992
    assert height_cm == 175.0
    assert weight_kg == 72.5


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "1995 172",
        "abc def ghi",
        "1910 172 68",
        "1995 90 68",
        "1995 172 20",
    ],
)
def test_parse_body_stats_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_body_stats(raw)


def test_parse_hr_and_health_extracts_rhr_maxhr_and_notes() -> None:
    rhr, max_hr, notes = parse_hr_and_health("RHR 54, max 190, đau nhẹ gối phải")
    assert rhr == 54
    assert max_hr == 190
    assert notes == ["đau nhẹ gối phải"]


def test_parse_hr_and_health_notes_only() -> None:
    rhr, max_hr, notes = parse_hr_and_health("Tiền sử bong gân cổ chân trái; đau lưng nhẹ")
    assert rhr is None
    assert max_hr is None
    assert notes == ["Tiền sử bong gân cổ chân trái", "đau lưng nhẹ"]


def test_parse_hr_and_health_none_keywords() -> None:
    rhr, max_hr, notes = parse_hr_and_health("không có")
    assert rhr is None
    assert max_hr is None
    assert notes == []


def test_parse_goal_details_with_ddmmyyyy_deadline() -> None:
    desc, target_date = parse_goal_details("Chạy 10km dưới 55 phút, 30/06/2027")
    assert desc == "Chạy 10km dưới 55 phút"
    assert target_date == date(2027, 6, 30)


def test_parse_goal_details_with_iso_deadline() -> None:
    desc, target_date = parse_goal_details("Giảm 4 kg trước 2027-03-15")
    assert desc == "Giảm 4 kg"
    assert target_date == date(2027, 3, 15)


def test_parse_goal_details_without_deadline() -> None:
    desc, target_date = parse_goal_details("Chạy đều 3 buổi/tuần")
    assert desc == "Chạy đều 3 buổi/tuần"
    assert target_date is None


def test_parse_wake_sleep_valid_formats() -> None:
    assert parse_wake_sleep("06:00 23:00") == (time(6, 0), time(23, 0))
    assert parse_wake_sleep("5:30 - 22:30") == (time(5, 30), time(22, 30))
    assert parse_wake_sleep("6h15 23h00") == (time(6, 15), time(23, 0))


@pytest.mark.parametrize("raw", ["", "06:00", "25:00 23:00", "06:00 06:00"])
def test_parse_wake_sleep_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_wake_sleep(raw)


def test_parse_work_schedule_valid_formats() -> None:
    days, start, end = parse_work_schedule("08:30-17:30 T2-T6")
    assert days == [1, 2, 3, 4, 5]
    assert start == time(8, 30)
    assert end == time(17, 30)

    days2, start2, end2 = parse_work_schedule("09:00 - 18:00 T2-T7")
    assert days2 == [1, 2, 3, 4, 5, 6]
    assert start2 == time(9, 0)
    assert end2 == time(18, 0)


def test_parse_work_schedule_flexible() -> None:
    days, start, end = parse_work_schedule("linh hoạt")
    assert days == []
    assert start == time(9, 0)
    assert end == time(17, 0)


def test_parse_work_schedule_rejects_end_before_start() -> None:
    with pytest.raises(ValueError):
        parse_work_schedule("18:00-09:00 T2-T6")


def test_goal_profile_json_roundtrip() -> None:
    profile = UserProfile(
        birth_year=1994,
        sex="male",
        height_cm=173.0,
        weight_kg=70.0,
        goal=GoalProfile(
            primary_goal="run_distance",
            target_description="Half Marathon dưới 2 giờ",
            target_date=date(2027, 5, 1),
        ),
        preferred_activities=["running", "strength"],
        equipment=["body weight", "dumbbell"],
        onboarding_completed=True,
    )
    restored = UserProfile.model_validate_json(profile.model_dump_json())
    assert restored == profile
