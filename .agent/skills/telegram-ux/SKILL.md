---
name: telegram-ux
description: Dùng khi viết handler Telegram bằng python-telegram-bot - lệnh, onboarding nhiều bước, nút bấm checklist, xác nhận trước khi ghi, lịch gửi tin tự động, xử lý ảnh và tin nhắn thoại, định dạng tin nhắn tiếng Việt.
---
 
# Skill: Trải nghiệm Telegram
 
## Nền tảng
- `python-telegram-bot` v21+ (async), `Application.builder().token(...).build()`, long polling (ADR-009).
- JobQueue (`python-telegram-bot[job-queue]`) cho lịch: `run_daily(callback, time=time(6, 0, tzinfo=tz), data=user_id)`.
  Đăng ký lại job khi người dùng đổi lịch hoặc múi giờ.
- Bộ lọc whitelist: mọi handler đi qua `filters.User(user_id=settings.allowed_user_ids)`.
- `parse_mode=HTML`, luôn escape nội dung động bằng `html.escape`. Tin ≤ 4096 ký tự (mục tiêu ≤ 1200), dài thì tách.
 
## Lệnh
| Lệnh | Việc |
|---|---|
| /start | chào + onboarding nếu chưa có hồ sơ |
| /today | kế hoạch hôm nay + checklist |
| /checklist | chỉ checklist có nút |
| /week | kế hoạch 7 ngày (chạy + sức mạnh từ openGym) |
| /sync | đồng bộ Garmin ngay |
| /readiness | điểm sẵn sàng + lý do |
| /log | ghi buổi tập bằng lời ("squat 3x5 80kg") → log_workout (xác nhận) |
| /weight 72.4 | ghi cân nặng → log_bodyweight (xác nhận) |
| /profile, /goal, /schedule | xem/sửa hồ sơ, mục tiêu, lịch |
| /review | tổng kết tuần ngay |
| /pause, /resume | tạm dừng/bật lại tin nhắn tự động |
| /help | danh sách lệnh |
Đăng ký mô tả lệnh bằng `set_my_commands` (tiếng Việt).
 
## Onboarding
(`ConversationHandler`)
Từng câu một, có nút chọn nhanh khi có thể, cho phép "Bỏ qua":
1. Năm sinh, giới tính, chiều cao, cân nặng. 2. Nhịp tim nghỉ/tối đa (nếu biết), chấn thương/bệnh cần lưu ý.
3. Mục tiêu chính (chọn: chạy cự ly / giảm mỡ / khỏe tổng quát / tăng cơ) + con số + hạn.
4. Sở thích và dụng cụ (chọn nhiều). 5. Lịch làm việc, giờ thức/ngủ, khung tập ưa thích, số buổi/tuần.
6. Tóm tắt hồ sơ → nút "Đúng rồi" / "Sửa". Lưu SQLite. Kết nối Garmin: hướng dẫn chạy lệnh login trên máy chủ.
 
## Checklist có nút
- Mỗi mục một nút: `☐ Chạy dễ 40' (06:15)` ↔ `☑ ...`. `callback_data = f"chk:{item_id}"` (≤ 64 byte).
- Bấm → cập nhật DB → `edit_message_reply_markup` tại chỗ (không gửi tin mới). Trả `answer_callback_query` ngắn.
- Dòng cuối: tiến độ `4/6 xong`. Đủ 100% → một câu khen ngắn.
 
## Xác nhận trước khi ghi (ADR-004)
- Lưu `pending_action(id, user_id, tool, args_json, preview_text, expires_at=now+30m)`.
- Tin xem trước + nút: `✅ Lưu` (`pa:ok:<id>`), `✏️ Sửa` (`pa:edit:<id>`), `❌ Bỏ` (`pa:no:<id>`).
- `Lưu` → gọi tool thật (không dry_run) → báo kết quả + `ignored_fields` nếu có. Hết hạn → báo hết hạn, không ghi.
 
## Tin tự động (ADR-011 — không hardcode giờ, tính từ hồ sơ; mặc định thức 06:00, ngủ 23:00)
- **Bản tin sáng** (`wake_time + 30 phút`): lời chào 1 câu, readiness (màu + 1 lý do), kế hoạch (chạy, sức mạnh, mốc giờ), checklist có nút. Nếu vẫn thiếu dữ liệu đêm qua từ Garmin thì dùng check-in chủ quan, ghi rõ là thiếu dữ liệu, và gửi tin cập nhật ngắn khi dữ liệu đồng bộ về.
- **Check-in tối** (`sleep_time - 90 phút`): mục chưa xong, hỏi RPE buổi tập (nút 1–10), đề xuất ghi vào openGym, nhắc giờ ngủ.
- **Tổng kết tuần** (Chủ nhật `20:00`, chỉnh được trong hồ sơ; model mạnh): số buổi, km, giấc ngủ TB, xu hướng HRV, đề xuất tuần tới (xác nhận trước khi sửa routine).
- Không gửi tin trong giờ ngủ của người dùng. `/pause` tắt tất cả. Khi người dùng đổi giờ thức/ngủ hoặc múi giờ, đăng ký lại toàn bộ job.
 
## Ảnh và giọng nói
- `filters.PHOTO`: hỏi nhanh bằng nút "Bữa ăn" / "Ảnh Garmin" / "Khác" nếu caption không nói rõ.
- `filters.VOICE`: tải file, gửi Gemini, trả lời; khi định ghi dữ liệu, nhắc lại câu đã hiểu.
- Hiển thị `ChatAction.TYPING` khi chờ Gemini.
 
## Văn phong
Tiếng Việt tự nhiên, xưng "mình" – "bạn", câu ngắn, số liệu có đơn vị, không giảng giải dài, không phán xét cơ thể.
