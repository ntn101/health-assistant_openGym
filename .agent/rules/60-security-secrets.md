---
trigger: always_on
---

# Bảo mật và bí mật

- Bí mật chỉ nằm trong `.env` (gốc dự án) và `opengym/.env`. Cả hai nằm trong `.gitignore`. `.env.example` chỉ có giá trị giả.
- Không in, log, commit, hay đưa vào memory/artifact: `TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY`, `GARMIN_PASSWORD`,
  `OPENGYM_TOKEN`, token cache Garmin. Khi cần minh họa, dùng `***`.
- Không chạy lệnh đọc nội dung `.env` ra terminal (`cat .env`, `type .env`). Kiểm tra biến bằng cách in "đã đặt/chưa đặt".
- Bot chỉ phục vụ user id trong `TELEGRAM_ALLOWED_USER_IDS`; tin nhắn từ người khác bị bỏ qua và log ở mức WARNING.
- Thư mục dữ liệu (`assistant-data/`, `opengym/data/`) không commit. Token Garmin lưu trong `assistant-data/garmin_tokens/`.
- Lệnh có tính hủy (xóa file, `docker compose down -v`, `git push --force`, xóa dữ liệu, `delete_routine`):
  luôn hỏi người dùng trước, kể cả khi đang ở chế độ tự chạy lệnh.
- Không cài phần mềm toàn cục hoặc đổi cấu hình hệ thống mà không hỏi.
