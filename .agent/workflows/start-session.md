---
description: Bắt đầu phiên làm việc - nạp bộ nhớ dự án và đề xuất bước tiếp theo
---

1. Đọc `docs/memory/PROJECT_MEMORY.md`, `docs/memory/DECISIONS.md`, `docs/memory/PROGRESS.md`.
2. Chạy `git status` và `git log --oneline -5` để biết thay đổi gần nhất.
3. Trong `assistant/` (nếu đã tồn tại) chạy `uv run pytest -q` để biết trạng thái test. Không sửa gì ở bước này.
4. Báo cho người dùng bằng tiếng Việt, tối đa 6 dòng:
   - Phase hiện tại và mục chưa xong.
   - Việc dở dang / vấn đề đang chặn (từ memory và kết quả test).
   - Bước tiếp theo bạn đề xuất, và prompt phase tương ứng trong `docs/PROMPTS.md`.
5. Dừng lại chờ người dùng xác nhận.
