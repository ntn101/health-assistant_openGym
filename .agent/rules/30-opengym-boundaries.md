---
trigger: always_on
---

# Ranh giới với openGym

1. **Không sửa gì trong `opengym/`** (ADR-001). Kể cả sửa lỗi nhỏ, format, thêm file cấu hình.
   Ngoại lệ duy nhất: file `opengym/.env` (cấu hình chạy) khi người dùng yêu cầu.
   Cần tính năng openGym chưa có → ghi vào "Upstream wishlist" trong DECISIONS.md và tìm cách làm phía `assistant/`.
2. **Chỉ giao tiếp qua MCP HTTP** với token `ogt_`. Không đọc/ghi `opengym/data/*.json` trực tiếp,
   không gọi `/api/data` bằng session. Xem skill `opengym-mcp`.
3. **Đọc trước khi ghi.** Lấy id bài tập bằng `search_exercises`; trước khi nói mức tạ, gọi `preview_session`.
4. **Ghi cần xác nhận** (ADR-004): `dry_run` → hiển thị bản xem trước → người dùng bấm Lưu → gọi thật.
   `update_routine`/`delete_routine` luôn kèm `expected_revision`; `delete_routine` cần `confirm: true`.
   Sau khi ghi, kiểm tra `ignored_fields` trong kết quả và báo người dùng nếu có trường không được áp dụng.
5. **Media bài tập** (ảnh, GIF, video trong `opengym/catalogue/media/`) có giấy phép riêng của Gym visual:
   không đọc vào Gemini, không gửi qua Telegram, không copy sang `assistant/`. Chỉ dùng chữ (tên, mô tả, hướng dẫn).
6. Có thể đọc `opengym/catalogue/exercises/*.json` (phần chữ, thuộc openGym) để test hoặc tạo fixture,
   nhưng trong runtime ưu tiên `search_exercises` để khớp với thư viện người dùng (gồm bài tự tạo).
7. Tôn trọng giới hạn: 120 đọc/phút, 60 ghi/giờ mỗi token; `log_workout` tối đa 20 buổi/giờ.
   Cache kết quả đọc trong 1 lần xử lý tin nhắn; không gọi lặp trong vòng lặp.
