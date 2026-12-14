---
trigger: glob
globs: assistant/**/*.py
---

# Chuẩn code Python cho `assistant/`

Công cụ: Python 3.12, `uv` (pyproject.toml), `ruff` (lint + format, line-length 100), `mypy --strict` cho `app/`,
`pytest` + `pytest-asyncio`, `respx` hoặc fake cho HTTP. Không thêm dependency mới mà không hỏi người dùng.

Dependency đã duyệt: python-telegram-bot[job-queue] (v21+), google-genai, mcp, garminconnect, pydantic,
pydantic-settings, aiosqlite, httpx, tenacity, structlog, tzdata. Dev: pytest, pytest-asyncio, pytest-cov,
ruff, mypy, respx, freezegun.

Kiến trúc:
- `app/planner/` là **hàm thuần**: không I/O, không gọi mạng, không đọc đồng hồ hệ thống (nhận `today: date`
  làm tham số), không gọi Gemini. Mỗi module có file test tương ứng trong `tests/planner/`.
- I/O nằm ở `integrations/` (mạng) và `storage/` (SQLite). Handler Telegram mỏng: parse → gọi service → trả lời.
- Model dữ liệu dùng pydantic v2 (`BaseModel`, `model_config = ConfigDict(frozen=True)` cho giá trị bất biến).
- Async toàn bộ (`async def`, `httpx.AsyncClient`, `aiosqlite`). Không gọi hàm blocking trong event loop;
  thư viện sync (garminconnect) chạy qua `asyncio.to_thread`.
- Thời gian: luôn timezone-aware, múi giờ người dùng lấy từ profile (mặc định `Asia/Ho_Chi_Minh`).
- Cấu hình chỉ đọc qua `app/config.py` (pydantic-settings). Không `os.environ` rải rác.
- Log bằng structlog, dạng key=value; không log token, mật khẩu, nội dung tin nhắn thô của người dùng ở mức INFO.
- Lỗi: bắt lỗi ở biên (integration, handler), báo người dùng bằng câu tiếng Việt dễ hiểu, log chi tiết.
- Retry mạng bằng tenacity: exponential backoff, tối đa 3 lần, chỉ cho lỗi tạm thời (429, 5xx, timeout).

Test:
- Không gọi mạng thật trong test mặc định. Test tích hợp thật đánh dấu `@pytest.mark.integration`
  và chỉ chạy khi có biến môi trường tương ứng.
- Mỗi bug sửa xong phải có test tái hiện.
- Dữ liệu mẫu trong `tests/fixtures/` (JSON Garmin đã ẩn danh, phản hồi MCP mẫu).

Phong cách: hàm ngắn, tên rõ nghĩa, type hint đầy đủ, docstring 1 dòng cho hàm public. Không comment thừa.
