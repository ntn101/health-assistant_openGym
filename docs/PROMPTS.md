# Chuỗi prompt cho Antigravity

Cách dùng: mỗi phase mở **một conversation mới** trong Agent Manager (chế độ Planning), gõ `/start-session`,
rồi dán prompt của phase. Duyệt Implementation Plan trước khi agent code. Xong phase gõ `/end-session`.
Không dán nhiều phase cùng lúc.

---

## Phase 0 — Khởi động và lập kế hoạch tổng

```
Đây là phiên đầu tiên của dự án Health Assistant. Chưa viết code.

1. Đọc toàn bộ .agent/rules, .agent/skills, docs/memory/*.
2. Đọc trong opengym/: CLAUDE.md, README.md, mcp/README.md, docs/MCP_REMOTE.md, docs/API_TOKENS.md,
   docs/AI_COACH.md (mục "What actually leaves your server" và "What comes back"), và mcp/src/server.js (biến INSTRUCTIONS).
3. Đối chiếu với PROJECT_MEMORY.md mục 3. Ghi sự thật mới hoặc mâu thuẫn vào PROJECT_MEMORY.md.
4. Tạo Implementation Plan artifact cho toàn dự án (Phase 1 → 10): cấu trúc thư mục assistant/, schema SQLite,
   danh sách module, thứ tự phụ thuộc, rủi ro chính (Garmin không chính thức, quota Gemini, giới hạn token openGym),
   và câu hỏi cần tôi trả lời.
5. Dừng lại chờ tôi duyệt. Sau khi duyệt, cập nhật PROGRESS.md (đánh dấu Phase 0) và chạy /end-session.
```
Nghiệm thu: có plan được duyệt; memory cập nhật; chưa có code.

---

## Phase 1 — Khung dự án

```
/implement-phase 1

Yêu cầu:
- Tạo assistant/ với uv (Python 3.12), pyproject.toml gồm dependency đã duyệt trong rule 20, cấu hình ruff, mypy strict, pytest.
- app/config.py dùng pydantic-settings đọc các biến trong .env.example (gốc dự án).
- app/main.py: khởi động python-telegram-bot, lệnh /ping trả "pong" + giờ hiện tại theo múi giờ người dùng,
  chỉ cho user trong TELEGRAM_ALLOWED_USER_IDS; người khác bị bỏ qua và log WARNING.
- storage/: aiosqlite, migration đơn giản (bảng schema_version + các bảng trong ADR-005, mọi bảng có user_id).
- assistant/Dockerfile (python:3.12-slim, uv, user không phải root, volume /data).
- docker-compose.yml gốc đã có sẵn trong kit: kiểm tra, chỉnh nếu cần (không sửa opengym/docker-compose.yml).
- .gitignore: .env, assistant-data/, opengym/data/, __pycache__, .venv.
- Test: config đọc đúng, filter whitelist, migration chạy 2 lần không lỗi.
```
Nghiệm thu: `docker compose up -d --build` chạy cả openGym và assistant; gõ `/ping` trên Telegram nhận "pong"; test xanh.
---

## Phase 2 — Kết nối openGym MCP

```
/implement-phase 2

Dùng skill opengym-mcp.
- app/integrations/opengym_mcp.py: lớp OpenGymClient bọc MCP Streamable HTTP với token ogt_ (header Bearer),
  hàm có type cho: search_exercises, list_routines, get_routine, get_week_plan, preview_session, list_workouts,
  get_workout, muscle_balance, estimate_1rm, list_favourites, get_bodyweight, create_routine, update_routine,
  log_workout, log_bodyweight. Hàm ghi có tham số dry_run (mặc định True).
- Script scripts/dump_opengym_tools.py: gọi list_tools, lưu schema đầy đủ vào docs/opengym-tools.json,
  lưu cả MCP instructions vào docs/opengym-instructions.txt.
- app/diagnostics.py theo workflow /smoke-test (phần openGym trước, các phần khác để TODO).
- Lệnh Telegram tạm /og_search <từ khóa> trả 5 bài tập (chỉ chữ, không media).
- Test đơn vị với fake MCP; test tích hợp (@pytest.mark.integration) chạy khi có OPENGYM_TOKEN.
- Ghi vào PROJECT_MEMORY.md: tên tham số thật của các tool quan trọng.
```
Nghiệm thu: `/og_search squat` trả kết quả thật; `docs/opengym-tools.json` tồn tại; test xanh.

---

## Phase 3 — Garmin

```
/implement-phase 3

Dùng skill garmin-data.
- Trước khi code: cài garminconnect, đọc README/dir() của bản đã cài, ghi tên hàm thật vào PROJECT_MEMORY.md.
- app/integrations/garmin.py: GarminClient (sync lib chạy qua asyncio.to_thread), token cache ở GARMIN_TOKEN_DIR.
- python -m app.integrations.garmin_login: đăng nhập tương tác, hỗ trợ 2FA, lưu token.
- Chuẩn hóa DailyMetrics và RunActivity (skill garmin-data), lưu SQLite + raw_json.
- Lệnh /sync (giới hạn 1 lần/10 phút) và job 05:30 theo múi giờ người dùng.
- Dự phòng: ảnh chụp màn hình Garmin → Gemini vision → DailyMetrics(source="screenshot") → xác nhận rồi lưu
  (có thể để phần Gemini cho Phase 8, nhưng định nghĩa interface ngay).
- Test bằng fixture JSON ẩn danh trong tests/fixtures/garmin/; test thiếu trường (None) không crash.
```
Nghiệm thu: `/sync` hiện giấc ngủ, HRV, Body Battery, RHR, bước chân hôm qua và các buổi chạy 7 ngày; test xanh.

---

## Phase 4 — Hồ sơ người dùng (onboarding)

```
/implement-phase 4

Dùng skill telegram-ux (mục Onboarding).
- /start: ConversationHandler hỏi lần lượt chỉ số cơ thể, sức khỏe cần lưu ý, mục tiêu (có số và hạn),
  sở thích + dụng cụ, lịch làm việc + giờ thức/ngủ + khung tập ưa thích + số buổi/tuần. Có nút "Bỏ qua".
- Model UserProfile (pydantic) + bảng profiles. Tóm tắt cuối → "Đúng rồi" / "Sửa".
- /profile, /goal, /schedule để xem và sửa từng phần.
- Đổi lịch → đăng ký lại các job hằng ngày theo giờ mới.
- Dụng cụ lưu theo từ vựng equipment của openGym ("body weight", "dumbbell", "band", "barbell"...).
- Test: luồng hội thoại đầy đủ với fake Update; validate dữ liệu (chiều cao 100–250 cm, cân nặng 30–250 kg...).
```
Nghiệm thu: làm onboarding trên điện thoại từ đầu đến cuối; `/profile` hiện đúng; test xanh.

---

## Phase 5 — Planner (hàm thuần)

```
/implement-phase 5

Dùng skill training-planner. Đây là phần quan trọng nhất về an toàn: KHÔNG dùng Gemini trong phase này.
- app/planner/: constants.py, readiness.py, running.py, strength.py, schedule.py, checklist.py, default_plan.py.
- Input/Output đều là pydantic model; today truyền vào; không I/O.
- default_plan(profile, metrics_history, runs_history, week_plan_from_opengym, today) → DailyPlan hoàn chỉnh,
  dùng được ngay cả khi không có Gemini.
- Test: biên ngưỡng readiness, giới hạn tăng tải chạy (≤10%/tuần, long run ≤30%, không 2 buổi nặng liền),
  readiness đỏ → nghỉ, thiếu dữ liệu Garmin vẫn có plan, xếp lịch tôn trọng giờ làm và giờ ngủ.
  Coverage app/planner ≥ 90%.
- Lệnh /today tạm thời dùng default_plan để hiển thị (chưa có Gemini).
```
Nghiệm thu: `/today` ra kế hoạch hợp lý cho hồ sơ thật; coverage ≥ 90%; test xanh.

---

## Phase 6 — Agent Gemini

```
/implement-phase 6

Dùng skill gemini-agent và rule 50-gemini-usage.
- app/agent/client.py (google-genai async, retry, ghi llm_usage, chặn theo LLM_DAILY_REQUEST_CAP).
- app/agent/prompts/system_vi.md (khung trong skill) + context_card.py (tóm tắt hồ sơ, readiness, plan, checklist).
- app/agent/tools.py: registry có allowlist, tool openGym sinh từ docs/opengym-tools.json + tool nội bộ.
- Vòng agent tự điều khiển (tối đa 6 vòng tool). Tool ghi → pending_action + nút Lưu/Sửa/Bỏ (ADR-004).
- Kế hoạch ngày: Gemini nhận default_plan + context, trả DailyPlanDraft (structured output) để cá nhân hóa
  lời lẽ, chọn bài trong routine openGym, gợi ý thay thế theo sở thích. validators.py kiểm tra; 1 vòng sửa; lỗi → default_plan.
- Mọi tin nhắn chữ không phải lệnh đi vào agent.
- Test với FakeGeminiClient: function_call đọc, function_call ghi (chỉ tạo pending), JSON hỏng → vòng sửa → fallback.
```
Nghiệm thu: hỏi "hôm nay mình nên tập gì?" ra câu trả lời dựa trên số liệu thật; "tạo cho mình routine core 20 phút bằng thảm"
ra bản xem trước, bấm Lưu thì routine xuất hiện trong openGym; test xanh.

---

## Phase 7 — Checklist và tin tự động

```
/implement-phase 7

Dùng skill telegram-ux (Checklist, Tin tự động).
- Bản tin 06:00, check-in 21:00, tổng kết CN 20:00 (phần tổng kết có thể đơn giản, hoàn thiện ở Phase 9).
- Checklist có nút, sửa tại chỗ, đếm tiến độ; /checklist, /today, /readiness, /week.
- Check-in sáng (năng lượng, đau mỏi, ốm) bằng nút → đưa vào readiness.
- Check-in tối: hỏi RPE, đề xuất log_workout cho buổi sức mạnh đã làm (xác nhận), không log buổi chạy vào openGym
  (Garmin là nguồn sự thật cho chạy) trừ khi tôi bật CARDIO_MIRROR_TO_OPENGYM=true.
- /pause, /resume. Không gửi trong giờ ngủ.
- Test: job tạo đúng giờ theo múi giờ; bấm nút đổi trạng thái; ngày readiness đỏ thì bản tin chỉ có nghỉ/nhẹ.
```
Nghiệm thu: 2 ngày liên tiếp nhận bản tin sáng và check-in tối đúng giờ; nút checklist hoạt động.

---

## Phase 8 — Đa năng với Gemini

```
/implement-phase 8

Dùng skill gemini-agent (Đa phương thức, Google Search grounding).
- Ảnh bữa ăn → MealEstimate (ước lượng, có khoảng), lưu bảng meals, tổng hợp trong check-in tối.
- Ảnh màn hình Garmin → DailyMetrics(source="screenshot") → xác nhận → lưu (dự phòng ADR-007).
- Tin nhắn thoại → chép lời + hiểu ý → xử lý như tin chữ; định ghi dữ liệu thì nhắc lại câu đã hiểu.
- Hỏi đáp kiến thức (dinh dưỡng, chạy bộ, giải đua) dùng Google Search grounding, kèm link nguồn.
- Tool get_weather dùng Open-Meteo theo vị trí trong hồ sơ; bản tin sáng cảnh báo mưa/nóng (gợi ý đổi giờ hoặc chạy trong nhà).
- Tool save_memory_note: ghi sở thích người dùng nói trong chat ("mình ghét burpee") vào bảng memories, đưa vào context card.
- Tuân thủ rule 40-health-safety cho mọi câu trả lời dinh dưỡng.
```
Nghiệm thu: gửi ảnh bữa trưa → ước lượng hợp lý; gửi voice "hôm nay mình chạy 5 km mệt quá" → bot hiểu và điều chỉnh.

---

## Phase 9 — Tổng kết tuần và điều chỉnh routine

```
/implement-phase 9

- Tổng kết CN 20:00 bằng GEMINI_MODEL_SMART: số buổi hoàn thành/kế hoạch, km, thời gian ở vùng dễ,
  ngủ TB, xu hướng HRV và RHR, cân nặng (openGym get_bodyweight), muscle_balance, tỷ lệ hoàn thành checklist.
- Planner tính khung tuần tới (khối lượng, buổi chất lượng, tuần giảm tải). Gemini đề xuất thay đổi routine openGym
  (update_routine/create_routine, dry_run) trong khung đó, mỗi thay đổi có lý do. Người dùng xác nhận từng thay đổi.
- Lưu báo cáo tuần vào DB; /review chạy ngay.
- Test: validator chặn đề xuất vượt khung planner.
```
Nghiệm thu: nhận báo cáo tuần có số liệu đúng; chấp nhận 1 đề xuất → routine trong openGym thay đổi đúng.

---

## Phase 10 — Ổn định và triển khai

```
/implement-phase 10

- Healthcheck cho container assistant; restart policy; giới hạn log.
- Backup hằng ngày: assistant-data/ và opengym/data/ (nén, giữ 14 bản) — script + hướng dẫn.
- Thông báo lỗi cho người dùng khi Garmin/openGym/Gemini lỗi liên tục (gộp, tối đa 1 tin/6 giờ).
- README.md vận hành: cài đặt, cập nhật openGym (git pull trong opengym/ rồi compose pull), xoay vòng token, khôi phục backup.
- Rà soát bảo mật theo rule 60; chạy /smoke-test.
```
Nghiệm thu: /smoke-test xanh; khôi phục thử backup thành công; README đủ để dựng lại trên máy khác.
