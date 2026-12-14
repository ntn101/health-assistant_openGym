---
trigger: model_decision
description: Áp dụng khi viết hoặc sửa code gọi Gemini API, system prompt của bot, tool registry, structured output hoặc xử lý ảnh/âm thanh.
---

# Dùng Gemini API trong sản phẩm

Đọc skill `gemini-agent` trước khi viết code. Tóm tắt bắt buộc:

- SDK `google-genai` (async: `client.aio`). Không dùng SDK cũ `google-generativeai`.
- Model lấy từ config (`GEMINI_MODEL_FAST`, `GEMINI_MODEL_SMART`), không hardcode tên model trong code.
- System prompt nằm trong file `assistant/app/agent/prompts/*.md`, có version, có test snapshot.
- Kế hoạch ngày/tuần và mọi dữ liệu Gemini trả về để máy xử lý: dùng `response_schema` (pydantic) +
  `validators.py`. Lỗi validate → 1 vòng sửa (gửi lại lỗi nguyên văn) → vẫn lỗi thì dùng kết quả mặc định của planner.
- Function calling: khai báo tool tường minh từ registry có allowlist. Tool ghi (openGym write, lưu hồ sơ)
không bao giờ thực thi trực tiếp từ lượt model; tạo `pending_action` và hỏi người dùng (ADR-004).
- Giới hạn vòng tool: tối đa 6 lượt gọi tool mỗi tin nhắn.
- Ghi `llm_usage` (model, token vào/ra, thời gian) cho mỗi lần gọi; chặn khi vượt `LLM_DAILY_REQUEST_CAP`.
- Lỗi 429/503: retry có backoff; hết quota → trả lời bằng kế hoạch mặc định và báo nhẹ nhàng.
- Không gửi media bài tập openGym vào Gemini (rule 30). Ảnh người dùng gửi thì được.
- Test: fake client trả phản hồi cố định; không gọi API thật trong test mặc định.
