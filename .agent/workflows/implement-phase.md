---
description: Thực hiện một phase trong PROGRESS.md theo quy trình plan - code - test - cập nhật memory
---

Đầu vào: số phase người dùng nêu (ví dụ "/implement-phase 3"). Không có số thì lấy phase đầu tiên còn mục chưa xong.

1. Đọc mục phase đó trong `docs/memory/PROGRESS.md` và prompt tương ứng trong `docs/PROMPTS.md`.
2. Nạp skill liên quan trong `.agent/skills/` (openGym → opengym-mcp, Garmin → garmin-data, Gemini → gemini-agent,
   planner → training-planner, Telegram → telegram-ux).
3. Tạo Implementation Plan artifact: file sẽ tạo/sửa, model dữ liệu, test sẽ viết, rủi ro, câu hỏi còn mở.
   Dừng chờ người dùng duyệt.
4. Sau khi duyệt: viết test trước cho phần logic thuần, rồi code. Thay đổi nhỏ, chạy test thường xuyên.
5. Kiểm tra: `uv run ruff check .`, `uv run mypy app`, `uv run pytest -q`. Sửa đến khi sạch.
6. Với phần có giao diện Telegram: mô tả kịch bản thử tay (gõ gì, mong đợi gì) để người dùng thử trên điện thoại.
7. Tạo Walkthrough artifact: đã làm gì, cách thử, giới hạn còn lại.
8. Chạy workflow /end-session.
