---
description: Kết thúc phiên - kiểm tra chất lượng, cập nhật bộ nhớ dự án, đề xuất commit
---

1. Trong `assistant/`: chạy `uv run ruff check .`, `uv run mypy app`, `uv run pytest -q`. Ghi lại kết quả.
2. Cập nhật `docs/memory/PROJECT_MEMORY.md`:
   - Mục "Trạng thái hiện tại" (phase, việc dở dang, vấn đề chặn).
   - Sự thật mới đã kiểm chứng trong phiên (tên hàm thư viện, schema tool, giới hạn API...). Gạch mục tương ứng trong "Cần kiểm chứng".
3. Cập nhật `docs/memory/PROGRESS.md`: chỉ đánh `[x]` mục đạt tiêu chí nghiệm thu; thêm 1 dòng nhật ký phiên ở đầu mục "Nhật ký phiên".
4. Nếu trong phiên có quyết định kiến trúc đã được người dùng đồng ý mà chưa ghi: thêm ADR vào `docs/memory/DECISIONS.md`.
5. Kiểm tra không có bí mật trong thay đổi: `git diff` không chứa token/khóa/mật khẩu; `.env` không bị stage.
6. Đề xuất commit message (Conventional Commits, tiếng Anh) và hỏi người dùng có commit không. Không tự push.
