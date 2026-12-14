# AGENTS.md

Hướng dẫn cho mọi coding agent (Antigravity, Gemini CLI, Claude Code...) làm việc trong repo này.

- Quy tắc chi tiết: `.agent/rules/` (đọc tất cả file `trigger: always_on`).
- Bộ nhớ dự án: `docs/memory/PROJECT_MEMORY.md`, `DECISIONS.md`, `PROGRESS.md` — đọc đầu phiên, cập nhật cuối phiên.
- Kỹ năng chuyên môn: `.agent/skills/*/SKILL.md`.
- Prompt theo phase: `docs/PROMPTS.md`.
Năm điều không được vi phạm:
1. Không sửa bất cứ file nào trong `opengym/` (chỉ đọc). Giao tiếp với openGym qua MCP + token `ogt_`.
2. Mọi thao tác ghi dữ liệu người dùng cần xác nhận bằng nút trên Telegram.
3. Logic tải tập và an toàn nằm trong `assistant/app/planner/` (hàm thuần, có test), không giao cho LLM.
4. Không gửi media bài tập openGym ra ngoài (giấy phép Gym visual).
5. Không lộ bí mật (`.env`, token Garmin) trong code, log, memory hay commit.
