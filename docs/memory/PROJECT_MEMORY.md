# PROJECT MEMORY — Health Assistant (Telegram + openGym + Gemini + Garmin)

> Bộ nhớ dài hạn của dự án. Agent PHẢI đọc file này đầu mỗi phiên và cập nhật mục
> "Trạng thái hiện tại" + "Sự thật đã kiểm chứng" cuối mỗi phiên (xem rule 10-memory-protocol).
> Viết ngắn, dạng gạch đầu dòng, chỉ ghi điều đã kiểm chứng. Điều chưa chắc ghi vào mục "Cần kiểm chứng".

## 1. Sản phẩm

- Trợ lý sức khỏe cá nhân qua **Telegram**, cho 1 người dùng (chủ dự án), mở rộng nhiều người sau.
- Người dùng nhập: chỉ số cơ thể, mục tiêu, sở thích, lịch sinh hoạt/làm việc.
- Dữ liệu tự động từ **Garmin Forerunner 165** (qua Garmin Connect).
- Mỗi sáng trợ lý gửi **kế hoạch trong ngày + checklist** (bài chạy, bài sức mạnh, vận động, ngủ, nước...).
- Ngoài thiết kế bài tập bằng **openGym**, trợ lý dùng **Gemini API** để trở thành trợ lý đa năng:
  chat tự nhiên, đọc ảnh bữa ăn / ảnh màn hình Garmin, hiểu tin nhắn thoại, tổng kết tuần.
- Ngôn ngữ giao tiếp với người dùng: **tiếng Việt**. Code, tên biến, commit: tiếng Anh.
- Múi giờ người dùng: `Asia/Ho_Chi_Minh` (UTC+7).

## 2. Kiến trúc (đã chốt, xem DECISIONS.md)

```
health-assistant/
├── opengym/            # openGym upstream, KHÔNG sửa code (ADR-001)
├── assistant/          # service Python mới (ADR-002)
│   ├── app/
│   │   ├── main.py            # entrypoint: build bot, scheduler
│   │   ├── config.py          # pydantic-settings, đọc .env
│   │   ├── bot/               # handlers Telegram, keyboards, onboarding
│   │   ├── agent/             # Gemini client, system prompt, tool registry, validators
│   │   ├── integrations/      # opengym_mcp.py, garmin.py, weather.py
│   │   ├── planner/           # HÀM THUẦN: readiness, running, strength, schedule, checklist
│   │   ├── storage/           # SQLite (aiosqlite), repositories, migrations
│   │   └── jobs/              # morning brief, evening check-in, weekly review, garmin sync
│   ├── tests/
│   ├── pyproject.toml
│   └── Dockerfile
├── docker-compose.yml   # include opengym + service assistant
├── .env                 # bí mật, KHÔNG commit
├── .agent/              # rules, workflows, skills cho Antigravity
└── docs/memory/         # file này, DECISIONS.md, PROGRESS.md
```

Luồng dữ liệu:
- `assistant` → openGym MCP (`http://mcp:3100/mcp` trong mạng docker; `http://localhost:8080/mcp` từ host) với header `Authorization: Bearer ogt_...`.
- `assistant` → Garmin Connect (thư viện `garminconnect`, token cache trong volume `/data/garmin_tokens`).
- `assistant` → Gemini API (`google-genai`).
- `assistant` ↔ Telegram (long polling).
- State riêng của assistant: SQLite tại `/data/assistant.db`.

## 3. Sự thật đã kiểm chứng về openGym (đọc từ mã nguồn v1.4.x)
- Self-hosted, AGPL-3.0. 2 container `api` (node:http) + `web` (nginx), thêm `mcp` nếu `COMPOSE_PROFILES=mcp`.
- Dữ liệu JSON trong `opengym/data/` (`db.json`, `state-<uid>.json`). Đừng đọc/ghi file này trực tiếp; đi qua MCP.
- Thư viện 5.632 bài tập: `opengym/catalogue/exercises/<id>.json` với `id, name, bodyPart, equipment, target, secondaryMuscles, category, description, instructions`.
- MCP HTTP: stateless Streamable HTTP, `POST /mcp` JSON-RPC, `GET /mcp/health`. Chỉ nhận token `ogt_` (scoped).
- Tool MCP và quyền cần:
  - Plans: See → `list_routines, get_routine, preview_session, get_week_plan, get_programme`
  - Workouts: See → `list_workouts, get_workout, estimate_1rm, muscle_balance`
  - Workouts hoặc Plans: See → `search_exercises, list_favourites`
  - Body weight: See → `get_bodyweight`; Measurements: See → `get_measurements`
  - Workouts: Change → `log_workout`; Plans: Change → `create_routine, update_routine, delete_routine, create_exercise`
  - Body weight: Change → `log_bodyweight`
- Quy tắc tool: đọc trước khi ghi; tìm id bằng `search_exercises`; hỏi `preview_session` trước khi nói con số mức tạ;
  ghi thử bằng `dry_run` rồi mới lưu sau khi người dùng đồng ý; `update_routine` dùng `expected_revision`;
  `delete_routine` cần `confirm: true` + `expected_revision`; trường lạ trả về trong `ignored_fields`.
- `log_workout`: tối đa 20 buổi/giờ, gọi trùng chỉ ghi 1 lần, hỗ trợ cardio ("20 min treadmill..."). Lưu ý (`opengym/mcp/README.md`): buổi ghi qua `log_workout` là buổi freestyle (id bắt đầu bằng `mw`), có tính vào lịch sử/1RM/PR/muscle map nhưng **không tick hoàn thành ngày tập theo lịch tuần**, không hỗ trợ superset/per-side, không sửa/xóa được qua MCP.
- Phản hồi MCP (`opengym/mcp/src/server.js` v0.2.0): kết quả trả JSON dạng chuỗi trong `content[0].text` (không dùng `structuredContent`), lỗi trả `isError: true`.
- SDK Python `mcp==2.3.0`: dùng `mcp.client.streamable_http.streamable_http_client(url, http_client=httpx2.AsyncClient(headers={"Authorization": "Bearer ..."}, follow_redirects=True))` (trả 2-tuple `(read_stream, write_stream)`); `CallToolResult` dùng thuộc tính snake_case (`is_error`, `structured_content`).
- Tên tham số thật của các tool openGym quan trọng (xem đầy đủ ở `docs/opengym-tools.json`, 19/19 tool):
  - `search_exercises`: `query, body_part, equipment, category, limit` → trả `{total, exercises: [{id, name, body_part, target, equipment, category}], more}`.
  - `get_routine`: `routine_id`; `preview_session`: `routine_id, date`.
  - `list_workouts`: `from, to, limit`; `get_workout`: `workout_id, date`.
  - `muscle_balance`: `period, from, to`; `estimate_1rm`: `exercise_id, formula`; `get_bodyweight`: `from, to`.
  - `create_routine`: `name*, exercises*, folder, note, policy, weekdays, unit, speed_unit, dry_run`.
  - `update_routine`: `routine_id*, expected_revision, name, folder, note, exercises, add_exercises, policy, weekdays, unit, speed_unit, dry_run`.
  - `delete_routine`: `routine_id*, confirm*, expected_revision*, dry_run`.
  - `log_workout`: `exercises*, date, start, duration_min, name, note, unit, speed_unit, allow_duplicate, dry_run`.
  - `log_bodyweight`: `weight*, unit, date, time, confirmed, dry_run`.
- Quy ước bài tập đặc biệt (`opengym/mcp/src/server.js`, `opengym/docs/AI_COACH.md`):
  - Cardio trong routine dùng `minutes`, `speed`, `incline`, `speed_unit` (`kmh`/`mph`); không áp dụng lên slot đang ở chế độ distance.
  - Bài bodyweight (`bodyweight: true`): `weight` là tạ gắn thêm (0 là bình thường); bài một bên (`side: true`): `reps` là tổng 2 bên; bài dây kháng lực (`bands`) từ chối `weight`.
  - Routine có thể xếp vào `folder`; thư mục tên `Archive` (hoặc tương đương) bị ẩn khỏi đồng hồ — không xếp routine đang tập vào đó.
- Giới hạn token (`opengym/docs/API_TOKENS.md`, `opengym/docs/MCP_REMOTE.md`): 120 đọc/phút, 60 ghi/giờ; 30 request bị từ chối/phút/IP → 429; tối đa 10 token/profile; hạn 7/30/90 (mặc định)/365 ngày; tự vô hiệu ngay khi thu hồi, đổi mật khẩu hoặc "Sign out everywhere".
- **Cảnh báo repo**: repo hiện chứa mã nguồn `opengym/` kèm media có giấy phép riêng (Gym visual), **không push lên remote public**. Chuẩn hóa tên thư mục là `opengym/` (chữ thường) để khớp `docker-compose.yml`, rules và `.gitignore`.
- openGym có AI Coach riêng (hỗ trợ Gemini) nhưng chạy trong app openGym; dự án này KHÔNG dùng nó, mà dùng MCP.
- **Media bài tập** (ảnh/GIF) có giấy phép riêng của Gym visual: KHÔNG gửi vào Gemini, KHÔNG gửi qua Telegram.
- openGym không có đường đọc dữ liệu sức khỏe Garmin hằng ngày (Health API của Garmin chỉ cấp cho doanh nghiệp).

## 4. Sự thật về Garmin Forerunner 165 & `garminconnect==0.3.22`

- Thiết bị FR165 có: sleep score, HRV status (cần đeo ngủ ~3 tuần để có baseline), Body Battery, stress, nhịp tim nghỉ,
  bước chân, VO2 max, Morning Report, race predictor.
- Cần kiểm chứng trên thiết bị thật: Training Readiness / Training Status có trên FR165 không. Thiết kế mặc định: TỰ TÍNH readiness.
- Đã kiểm chứng trên `garminconnect==0.3.22` (trong container dev):
  - Khởi tạo: `Garmin(email=None, password=None, is_cn=False, prompt_mfa=None, return_on_mfa=False, ...)`.
  - Đăng nhập & 2FA: `login(tokenstore=...) -> tuple[str | None, Any]` trả `("needs_mfa", client_state)` hoặc `(None, None)`; `resume_login(client_state, mfa_code)`; lưu token bằng `garmin.client.dump(str(token_dir))` (không dùng `garth.dump`). Trong runtime bot chỉ dùng token-only (`Garmin()` + `login(tokenstore=...)`).
  - Hàm đọc dữ liệu: `get_user_summary(cdate)`, `get_stats(cdate)`, `get_sleep_data(cdate)`, `get_hrv_data(cdate)`, `get_body_battery(startdate, enddate=None)`, `get_rhr_day(cdate)`, `get_heart_rates(cdate)`, `get_stress_data(cdate)`, `get_max_metrics(cdate)`, `get_activities_by_date(startdate, enddate=None, activitytype=None, sortorder=None)`, `get_race_predictions(...)`.
  - Ngoại lệ: `GarminConnectAuthenticationError`, `GarminConnectTooManyRequestsError`, `GarminConnectConnectionError`, `GarminConnectNotFoundError`, `GarminConnectConsentRequiredError`.

## 5. Sự thật về Gemini API

- SDK: `google-genai` (`from google import genai`). Khóa từ Google AI Studio, tính riêng với gói Google AI Pro.
- Tên model đặt trong `.env`: `GEMINI_MODEL_FAST=gemini-3.5-flash-lite`, `GEMINI_MODEL_SMART=gemini-3.8-flash` (đã kiểm chứng thực tế `generate_content` OK trên `google-genai==3.9.0`; `gemini-flash-latest` & `gemini-2.5-flash` trả 404 với key mới).
- Dùng: function calling, structured output (response_schema), ảnh, audio (voice Telegram là ogg/opus),
  Grounding with Google Search (gọi riêng, không trộn với function calling nếu model không hỗ trợ).
## 6. Trạng thái hiện tại

- Phase hiện tại: **Phase 6 (Agent Gemini) hoàn thành** — sẵn sàng bắt đầu **Phase 7 (Checklist và tin tự động)** (xem PROGRESS.md).
- Việc dở dang: (trống — đã có `agent_repo.py`, `system_vi.md` v1.0, `context_card.py`, `client.py`, `tools.py`, `validators.py`, `orchestrator.py`, chat & xác nhận ADR-004 trên Telegram; model đã kiểm chứng `gemini-3.5-flash-lite` / `gemini-3.8-flash`; 138/138 unit test xanh, `ruff` & `mypy --strict` sạch; người dùng nghiệm thu OK).
- Vấn đề đang chặn: (trống — host Windows chưa cài `uv`, chạy kiểm tra qua Docker stage `dev`).

## 7. Cần kiểm chứng

- [x] Phương thức `garminconnect` hiện tại (đã kiểm chứng bản `0.3.22` trong container dev, ghi ở mục 4).
- [ ] FR165 có Training Readiness không.
- [x] Tên model Gemini hiện hành (`gemini-3.5-flash-lite`, `gemini-3.8-flash` đã kiểm chứng `generate_content` OK).
- [x] Schema tham số chính xác của từng tool openGym (đã lấy bằng `list_tools`, lưu `docs/opengym-tools.json` — 19/19 tool).

## 8. Lệnh hay dùng

```bash
docker compose up -d --build            # chạy toàn bộ
docker compose logs -f assistant        # xem log bot
cd assistant && uv run pytest -q        # test
cd assistant && uv run ruff check . && uv run mypy app
```
