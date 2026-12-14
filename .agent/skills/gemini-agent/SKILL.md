---
name: gemini-agent
description: Dùng khi xây hoặc sửa phần agent của bot bằng Gemini API: client google-genai, system prompt, function calling với tool openGym và tool nội bộ, structured output, validator và vòng sửa, xử lý ảnh/tin nhắn thoại, Google Search grounding, theo dõi chi phí.
---

# Skill: Agent Gemini

## Thiết lập
```python
from google import genai
from google.genai import types

client = genai.Client(api_key=settings.gemini_api_key)
resp = await client.aio.models.generate_content(
    model=settings.gemini_model_fast,
    contents=contents,
    config=types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=[types.Tool(function_declarations=declarations)],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0.4,
    ),
)
```
- Danh sách model thật: `client.models.list()`. Ghi tên đang dùng vào PROJECT_MEMORY.md.
- Model nhanh (`GEMINI_MODEL_FAST`): chat, phân loại ý định, đọc ảnh/voice. Model mạnh (`GEMINI_MODEL_SMART`): kế hoạch tuần, tổng kết tuần.

## Vòng agent (tự điều khiển, KHÔNG bật automatic function calling)
1. Dựng `contents`: lịch sử hội thoại ngắn (≤ 20 lượt gần nhất) + "context card" do code tạo
   (hồ sơ tóm tắt, readiness hôm nay, kế hoạch hôm nay, trạng thái checklist). Không nhồi toàn bộ dữ liệu.
2. Gọi model. Nếu có `function_call`: tra registry → tool **đọc** thì chạy luôn và trả `function_response`;
   tool **ghi** thì tạo `pending_action` (lưu SQLite) + gửi bản xem trước với nút Lưu/Sửa/Bỏ, rồi kết thúc lượt.
3. Tối đa 6 vòng tool mỗi tin nhắn. Hết vòng → trả lời với những gì đã có.

## Tool registry (`app/agent/tools.py`)
- Tool openGym: sinh từ `docs/opengym-tools.json` (schema thật từ `list_tools`), qua **allowlist**:
  đọc = `search_exercises, list_routines, get_routine, get_week_plan, preview_session, list_workouts, get_workout,
  estimate_1rm, muscle_balance, list_favourites, get_bodyweight`; ghi (luôn qua pending_action) =
  `create_routine, update_routine, log_workout, log_bodyweight`. `delete_routine` không đưa cho model.
- Tool nội bộ: `get_today_plan`, `get_checklist`, `mark_checklist_item`, `get_garmin_metrics(days)`, `get_recent_runs(days)`,
  `get_profile`, `propose_profile_update` (ghi → pending), `get_weather(hours)`, `save_memory_note` (ghi ghi chú sở thích, không ghi số sức khỏe).
- Mỗi tool: tên snake_case, mô tả tiếng Anh rõ khi nào dùng, schema chặt.

## Structured output
```python
config = types.GenerateContentConfig(
    response_mime_type="application/json",
    response_schema=DailyPlanDraft,   # pydantic model
)
draft = DailyPlanDraft.model_validate_json(resp.text)
errors = validate_daily_plan(draft, planner_constraints)   # app/agent/validators.py
```
- Sai → gửi lại một lần kèm danh sách lỗi nguyên văn. Vẫn sai → dùng `planner.default_plan()` (ADR-003).
- Validator kiểm tra: id bài tập tồn tại (đã qua search_exercises), cường độ chạy khớp màu readiness,
  không vượt giới hạn tải của planner, mỗi mục có `why`, khung giờ nằm trong slot rảnh.

## Đa phương thức
- Ảnh từ Telegram: tải bản lớn nhất → `types.Part.from_bytes(data=..., mime_type="image/jpeg")`.
  Bữa ăn → `MealEstimate` (món, khẩu phần ước lượng, kcal khoảng min–max, đạm g, ghi chú). Luôn ghi là ước lượng.
  Ảnh màn hình Garmin → `DailyMetrics(source="screenshot")`, người dùng xác nhận trước khi lưu.
- Tin nhắn thoại: file `.oga` (ogg/opus) → `Part.from_bytes(mime_type="audio/ogg")` → yêu cầu model chép lời + hiểu ý,
  rồi xử lý như tin nhắn chữ. Hiển thị lại câu đã hiểu khi định ghi dữ liệu.
- File lớn hoặc dùng lại nhiều lần: Files API (`client.aio.files.upload`).

## Google Search grounding
- `types.Tool(google_search=types.GoogleSearch())` cho câu hỏi kiến thức cần nguồn (dinh dưỡng, sự kiện chạy, thời tiết nếu không có API).
- Gọi trong request riêng, không trộn với function_declarations nếu model không hỗ trợ kết hợp. Trả kèm link nguồn từ `grounding_metadata`.
- Thời tiết: ưu tiên Open-Meteo (miễn phí, không cần khóa) qua tool `get_weather`.

## Chi phí và độ bền
- Ghi `llm_usage` từ `resp.usage_metadata` mỗi lần gọi. Chặn khi vượt `LLM_DAILY_REQUEST_CAP`.
- Retry 429/503 bằng tenacity (backoff 2s, 4s, 8s). Hết quota → kế hoạch mặc định + câu báo nhẹ nhàng.
- Cấu hình thinking/temperature trong config, không rải trong code.

## System prompt (khung, file `app/agent/prompts/system_vi.md`)
- Vai trò: huấn luyện viên kiêm trợ lý sức khỏe cá nhân, nói tiếng Việt, ngắn gọn, ấm áp, cụ thể.
- Dữ liệu: chỉ dùng số từ tool và context card; thiếu thì nói thiếu, không bịa.
- Quyết định tải tập: tôn trọng kết quả planner (readiness, giới hạn tăng tải); có thể giải thích, không được vượt.
- Ghi dữ liệu: luôn qua bản xem trước và nút xác nhận.
- An toàn: theo rule 40-health-safety (không chẩn đoán, dấu hiệu cảnh báo → dừng và gặp bác sĩ).
- Định dạng Telegram: HTML đơn giản (`<b>`, `<i>`), câu ngắn, tối đa ~1200 ký tự mỗi tin.

## Test
- `FakeGeminiClient` trả phản hồi kịch bản (text, function_call, JSON hỏng để test vòng sửa).
- Snapshot test cho system prompt và context card.
