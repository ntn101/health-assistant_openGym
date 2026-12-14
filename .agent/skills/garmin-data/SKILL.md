---
name: garmin-data
description: Dùng khi viết hoặc sửa code lấy dữ liệu từ Garmin Connect cho Forerunner 165 (giấc ngủ, HRV, Body Battery, nhịp tim nghỉ, stress, bước chân, VO2 max, các buổi chạy), chuẩn hóa thành DailyMetrics, xử lý đăng nhập/2FA/token, hoặc phương án dự phòng đọc ảnh chụp màn hình.
---

# Skill: Dữ liệu Garmin (Forerunner 165)

## Thực tế cần biết
- Garmin Health API chính thức chỉ cấp cho doanh nghiệp được duyệt. Dự án cá nhân dùng thư viện **không chính thức**
  `garminconnect` (python-garminconnect), đăng nhập bằng tài khoản Garmin Connect của người dùng.
- Thư viện có thể hỏng khi Garmin đổi API. Vì vậy: bọc sau một interface, lưu JSON thô, có phương án dự phòng (ADR-007).
- Tên hàm có thể đổi giữa các phiên bản. **Trước khi code, mở README/`dir(Garmin)` của bản đã cài và ghi tên hàm thật vào
  PROJECT_MEMORY.md**. Danh sách dưới đây là điểm xuất phát, không phải sự thật đã kiểm chứng.

## Hàm thường có (kiểm chứng lại)
| Dữ liệu | Hàm (tham khảo) |
|---|---|
| Đăng nhập + lưu token | `Garmin(email, password)`, `.login(tokenstore)`; 2FA: `return_on_mfa=True` rồi `resume_login(...)` |
| Tóm tắt ngày (bước, calo, stress TB, RHR) | `get_user_summary(date)` / `get_stats(date)` |
| Giấc ngủ (sleep score, các giai đoạn) | `get_sleep_data(date)` |
| HRV (đêm qua, TB 7 ngày, baseline, status) | `get_hrv_data(date)` |
| Body Battery | `get_body_battery(start, end)` |
| Nhịp tim nghỉ | `get_rhr_day(date)` hoặc trong `get_heart_rates(date)` |
| Stress | `get_stress_data(date)` |
| VO2 max | `get_max_metrics(date)` |
| Hoạt động (buổi chạy) | `get_activities_by_date(start, end, "running")`, chi tiết `get_activity(id)` |
| Dự đoán thành tích | `get_race_predictions()` |

## Đăng nhập an toàn
- Lần đầu chạy lệnh CLI `uv run python -m app.integrations.garmin_login` (tương tác, hỏi mã 2FA nếu có),
  lưu token vào `GARMIN_TOKEN_DIR` (volume `assistant-data/garmin_tokens`). Các lần sau chỉ dùng token, không dùng mật khẩu.
- Không log mật khẩu, không log token. Nếu token hết hạn và cần 2FA lại: bot nhắn người dùng chạy lại lệnh login.

## Chuẩn hóa
```python
class DailyMetrics(BaseModel):
    day: date
    sleep_score: int | None          # 0-100
    sleep_minutes: int | None
    hrv_last_night_ms: float | None
    hrv_weekly_avg_ms: float | None
    hrv_status: Literal["balanced", "unbalanced", "low", "poor", "none"] | None
    body_battery_morning: int | None # giá trị cao nhất buổi sáng sau khi thức dậy
    resting_hr: int | None
    stress_avg: int | None
    steps: int | None
    vo2max: float | None
    source: Literal["garmin_api", "screenshot", "manual"]
```
- Mọi trường có thể `None` (đồng hồ chưa đồng bộ, chưa đủ baseline HRV ~3 tuần, không đeo khi ngủ). Planner phải chịu được thiếu dữ liệu.
- Lưu `raw_json` theo ngày để debug; khi viết test, ẩn danh rồi lưu vào `tests/fixtures/garmin/`.
- Buổi chạy chuẩn hóa thành `RunActivity(start, distance_km, duration_min, avg_hr, max_hr, avg_pace_s_per_km, training_effect_aerobic, training_effect_anaerobic)`.

## Lịch đồng bộ (ADR-011)
- Không hardcode giờ: bắt đầu thử từ `wake_time` trong hồ sơ người dùng (mặc định `06:00` trước khi có hồ sơ), thử lại mỗi 20 phút tối đa 4 lần cho đến khi có dữ liệu giấc ngủ đêm qua (vì dữ liệu chỉ có sau khi đồng hồ đồng bộ với điện thoại).
- Mỗi lần chạy lấy ngày hôm qua (bước, stress, buổi chạy) + đêm qua (ngủ, HRV, Body Battery sáng nay). Nếu bản tin sáng đã gửi trong trạng thái thiếu dữ liệu mà lần thử sau lấy được dữ liệu đêm qua → kích hoạt gửi tin cập nhật ngắn trên Telegram.
- `/sync` theo yêu cầu. Tối đa 1 lần / 10 phút; lỗi 429 → chờ, không lặp.
- Thư viện là sync → gọi qua `asyncio.to_thread`.

## Dự phòng: ảnh chụp màn hình
Người dùng gửi ảnh màn hình Garmin Connect (Morning Report, Sleep, HRV, Body Battery) → Gemini (vision, structured output
theo `DailyMetrics` với `source="screenshot"`) → bot hiển thị các số đọc được → người dùng bấm Xác nhận mới lưu.

## Kiểm chứng trên thiết bị
FR165 có sleep score, HRV status, Body Battery, stress, VO2 max, Morning Report. Chưa chắc có Training Readiness /
Training Status; mặc định tự tính readiness trong `app/planner/readiness.py` (skill training-planner).
