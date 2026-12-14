---
name: opengym-mcp
description: Dùng khi viết code gọi openGym qua MCP (tìm bài tập, đọc routine/lịch tuần/lịch sử tập, tạo hoặc sửa routine, ghi buổi tập, ghi cân nặng), khi debug kết nối MCP/token ogt_, hoặc khi cần biết openGym làm được gì.
---
 
# Skill: openGym MCP
 
## Mục tiêu
Cho `assistant/` dùng openGym như một dịch vụ: đọc kế hoạch và lịch sử tập, tìm bài tập trong thư viện 5.632 bài,
tạo routine, ghi buổi tập. Không bao giờ sửa code trong `opengym/` (ADR-001).
 
## Bật MCP phía openGym (một lần)
1. `.env` gốc: `COMPOSE_PROFILES=mcp` (Compose đọc profile ở project gốc). `opengym/.env`: `MCP=on`.
2. `docker compose up -d` từ thư mục gốc (compose gốc `include` compose của openGym).
3. Mở openGym (`http://localhost:8080`) → Settings → Integrations → API tokens → New token.
   Quyền: Workouts = Change directly, Plans & routines = Change directly, Body weight = Change directly,
   Body measurements = See, Notes = See. Hạn 365 ngày. Token chỉ hiện một lần → dán vào `.env` gốc: `OPENGYM_TOKEN`.
4. Kiểm tra: `curl http://localhost:8080/mcp/health`.
 
Địa chỉ: trong mạng docker dùng `http://mcp:3100/mcp`; từ máy host dùng `http://localhost:8080/mcp`.
Server chỉ nhận token `ogt_`; token phiên của điện thoại bị từ chối.
 
## Client Python (mẫu, kiểm tra lại API của gói `mcp` bản đang cài)
```python
from contextlib import asynccontextmanager
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
 
@asynccontextmanager
async def opengym_session(url: str, token: str):
    headers = {"Authorization": f"Bearer {token}"}
    async with streamablehttp_client(url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session
 
# result = await session.call_tool("search_exercises", {"query": "romanian deadlift", "limit": 5})
# result.structuredContent hoặc json.loads(result.content[0].text)
```
- Server stateless: mở session ngắn cho mỗi lượt xử lý tin nhắn là được; không giữ kết nối mãi.
- Bọc trong `OpenGymClient` (file `app/integrations/opengym_mcp.py`) với các hàm có type rõ ràng:
  `search_exercises()`, `get_week_plan()`, `preview_session()`, `list_workouts()`, `muscle_balance()`,
  `create_routine(dry_run=...)`, `update_routine(...)`, `log_workout(dry_run=...)`, `log_bodyweight(...)`.
- Đọc `session.list_tools()` một lần ở Phase 2, lưu schema thật vào `docs/opengym-tools.json`,
  và dùng nó làm nguồn để sinh FunctionDeclaration cho Gemini (có allowlist).
- Đọc `instructions` server gửi khi initialize: openGym tự mô tả cách dùng tool đúng.
 
## Danh sách tool và quyền
| Tool | Quyền | Dùng khi |
|---|---|---|
| list_routines, get_routine | Plans: See | xem routine đang có (folder, bài, sets/reps) |
| get_week_plan | Plans: See | 7 ngày tới tập routine nào |
| preview_session | Plans: See | con số THẬT app sẽ hiện (sau progression). Hỏi trước khi nói mức tạ |
| get_programme | Plans: See | programme nhiều tuần đang chạy |
| list_workouts, get_workout | Workouts: See | lịch sử, volume, PR, nhịp tim từng set |
| estimate_1rm, muscle_balance | Workouts: See | 1RM, nhóm cơ bị bỏ quên |
| search_exercises, list_favourites | Workouts/Plans: See | tìm id bài tập; lọc `body_part`, `equipment` ("body weight", "dumbbell", "band"...), `category` |
| get_bodyweight, get_measurements | Body weight / Measurements: See | cân nặng, số đo |
| log_workout | Workouts: Change | ghi buổi tập (cả cardio: `minutes`, `speed`, `incline`) |
| create_routine, update_routine, delete_routine, create_exercise | Plans: Change | tạo/sửa kế hoạch |
| log_bodyweight | Body weight: Change | ghi cân nặng (lệch >15% sẽ hỏi `confirmed: true`) |
 
## Quy tắc dùng (theo hướng dẫn của chính openGym)
1. Đọc trước khi khuyên: `list_routines` + `get_week_plan` cho kế hoạch, `list_workouts` + `estimate_1rm` cho tiến độ,
   `muscle_balance` cho cân bằng nhóm cơ, `list_favourites` cho bài người dùng thích.
2. Xây kế hoạch: `search_exercises` lấy id → `create_routine`/`update_routine` với `dry_run: true`
   → hiển thị bản xem trước trên Telegram → người dùng bấm Lưu → gọi lại không có `dry_run`.
3. `update_routine` truyền `expected_revision` lấy từ `get_routine`; `delete_routine` cần `confirm: true` + `expected_revision`.
   Lỗi conflict = dữ liệu đã đổi: đọc lại và hỏi lại người dùng, không tự thử lại mù.
4. `log_workout`: tên mơ hồ → `problems` có danh sách ứng viên → hỏi người dùng chọn → gọi lại bằng id.
   Gọi trùng không ghi hai lần; muốn buổi thứ hai cùng ngày dùng `allow_duplicate` + `start` khác.
5. Kết quả có `ignored_fields` → báo người dùng trường nào không được áp dụng.
6. Đơn vị: mặc định theo profile (kg/lb, km/h). Truyền `unit`/`speed_unit` khi người dùng nói đơn vị khác.
 
## Bài tập bổ trợ cho người chạy bộ (gợi ý tìm kiếm)
`search_exercises` với các query: "single leg romanian deadlift", "bulgarian split squat", "calf raise",
"glute bridge", "side plank", "dead bug", "step up", "copenhagen", "hip thrust", lọc `equipment` theo dụng cụ người dùng có.
 
## Giấy phép
Media bài tập (ảnh/GIF) KHÔNG đưa vào Gemini hay Telegram. Chỉ dùng tên, mô tả, hướng dẫn dạng chữ.
 
## Debug nhanh
- 401: token sai/hết hạn/đã thu hồi → tạo token mới.
- Tool không có trong `list_tools`: token thiếu quyền category đó.
- 503 JSON "MCP is not running": thiếu `COMPOSE_PROFILES=mcp` trong `.env` gốc.
- 429: vượt 120 đọc/phút hoặc 60 ghi/giờ → tôn trọng `Retry-After`.
