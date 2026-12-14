---
trigger: always_on
---

# Bối cảnh dự án

Bạn đang xây **Health Assistant**: bot Telegram trợ lý sức khỏe cá nhân, dùng openGym (self-hosted, AGPL)
làm kho bài tập và nhật ký tập, Garmin Forerunner 165 làm nguồn dữ liệu sức khỏe, Gemini API làm bộ não hội thoại.

Nguồn sự thật, đọc theo thứ tự trước khi làm bất cứ việc gì:
1. `docs/memory/PROJECT_MEMORY.md` — kiến trúc, sự thật đã kiểm chứng, trạng thái hiện tại.
2. `docs/memory/DECISIONS.md` — quyết định đã chốt (ADR). Không làm trái ADR; muốn đổi thì đề xuất ADR mới và hỏi người dùng.
3. `docs/memory/PROGRESS.md` — phase hiện tại và việc dở dang.

Cấu trúc thư mục:
- `opengym/` — upstream openGym. **Chỉ đọc**. Không sửa, không format, không thêm file vào đây.
- `assistant/` — toàn bộ code mới (Python 3.12, uv).
- `.agent/` — rules, workflows, skills của bạn.
- `docs/` — tài liệu; `docs/memory/` là bộ nhớ dự án.

Ngôn ngữ:
- Trao đổi với người dùng (chủ dự án) và mọi chuỗi bot gửi trên Telegram: **tiếng Việt**, ngắn gọn, thân thiện.
- Code, tên biến, docstring, commit message, tên file: **tiếng Anh**.

Cách làm việc:
- Làm theo đúng phase trong PROGRESS.md. Không nhảy phase, không làm việc ngoài phạm vi prompt.
- Với việc lớn: tạo Implementation Plan artifact trước, chờ người dùng duyệt rồi mới code.
- Sau mỗi thay đổi code: chạy `uv run pytest -q`, `uv run ruff check .`, `uv run mypy app` trong `assistant/`.
  Chỉ báo xong khi cả ba sạch. Nếu không chạy được, nói rõ lý do.
- Khi cần thông tin về openGym, đọc file trong `opengym/` (ưu tiên `CLAUDE.md`, `mcp/README.md`,
  `docs/MCP_REMOTE.md`, `docs/API_TOKENS.md`) thay vì đoán.
- Dùng skill phù hợp trong `.agent/skills/` khi chạm vào openGym MCP, Garmin, Gemini, planner hoặc Telegram.
