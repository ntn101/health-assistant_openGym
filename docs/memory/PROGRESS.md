# PROGRESS — Tiến độ theo phase

> Agent đánh dấu `[x]` khi tiêu chí nghiệm thu đạt (test xanh, chạy thử được), KHÔNG đánh dấu khi mới viết code.
> Mỗi phiên làm việc thêm 1 dòng vào "Nhật ký phiên" (mới nhất ở trên).

## Phase 0 — Khởi động và lập kế hoạch
- [x] Đọc memory, rules, skills; đọc `opengym/CLAUDE.md`, `opengym/mcp/README.md`, `opengym/docs/MCP_REMOTE.md`
- [x] Tạo Implementation Plan artifact, được người dùng duyệt

## Phase 1 — Khung dự án
- [x] `assistant/` với uv, ruff, mypy, pytest; Dockerfile; compose gốc include openGym
- [x] Bot trả lời `/ping` chỉ cho user trong whitelist

## Phase 2 — Kết nối openGym MCP
- [x] `integrations/opengym_mcp.py` + test tích hợp
- [x] `docs/opengym-tools.json` lưu schema thật của các tool

## Phase 3 — Garmin
- [x] `integrations/garmin.py`, chuẩn hóa `DailyMetrics`, lưu SQLite, `/sync`
- [x] Phương án dự phòng: đọc ảnh chụp màn hình (đã định nghĩa interface `GarminScreenshotExtractor`, gắn Gemini Vision ở Phase 8)

## Phase 4 — Hồ sơ người dùng (onboarding)
- [x] `/start` hỏi lần lượt: chỉ số cơ thể, mục tiêu, sở thích, thiết bị, lịch làm việc, giờ ngủ
- [x] `/profile`, `/goal`, `/schedule` để sửa

## Phase 5 — Planner (hàm thuần)
- [x] readiness, running, strength, schedule, checklist + pytest ≥ 90% coverage cho `planner/`

## Phase 6 — Agent Gemini
- [x] Client, system prompt, tool registry (openGym + nội bộ), structured output, validator, 1 vòng sửa
- [x] Xác nhận trước khi ghi (ADR-004)

## Phase 7 — Checklist và lịch tự động
- [x] Bản tin 06:00, check-in 21:00, tổng kết CN 20:00; nút bấm checklist

## Phase 8 — Đa năng với Gemini
- [x] Ảnh bữa ăn, tin nhắn thoại, ảnh Garmin, hỏi đáp có Google Search

## Phase 9 — Tổng kết tuần và điều chỉnh routine openGym
- [x] Review tuần, đề xuất `update_routine`, người dùng xác nhận

## Phase 10 — Ổn định và triển khai
- [x] Retry/backoff, giới hạn chi phí, backup, healthcheck, README vận hành

## Nhật ký phiên
<!-- YYYY-MM-DD | phase | đã làm | còn dở | bước tiếp -->
2026-12-14 | Phase 10 | Thêm `app/healthcheck.py` + `healthcheck:` trong `docker-compose.yml`, `jobs/alerts.py` (`ErrorAlertTracker` gộp cảnh báo lỗi tối đa 1 tin/6 giờ gắn vào `garmin_sync.py`), script sao lưu giữ 14 bản (`scripts/backup.ps1`, `scripts/backup.sh`), `README.md` vận hành đầy đủ, cập nhật `.gitignore` (`backups/`); 156/156 unit test xanh, coverage `app/planner/` 94.96%, `ruff` & `mypy --strict` sạch; hoàn tất toàn bộ Phase 0–10 | (trống) | Vận hành thực tế và tinh chỉnh ngưỡng theo trải nghiệm sử dụng
2026-12-14 | Phase 9 | Thêm Migration v3 (`weekly_reviews`), `agent/weekly_review.py` (`WeeklyReviewService` dùng `GEMINI_MODEL_SMART`, tổng hợp 7 ngày Garmin + openGym `get_bodyweight`/`muscle_balance` + checklist, `validate_weekly_review_draft` chặn vượt khung planner & bắt buộc `expected_revision`, 1 vòng sửa + fallback, tạo `pending_action` ADR-004 cho từng đề xuất routine), gắn vào `weekly_review_job` & lệnh `/review`; 154/154 unit test xanh, `ruff` & `mypy --strict` sạch | (trống) | Bắt đầu Phase 10 — Ổn định và triển khai
2026-12-14 | Phase 8 | Xây `integrations/weather.py` (Open-Meteo + cảnh báo mưa/nóng trong bản tin sáng & tool `get_weather`), `storage/meal_repo.py` (`MealEstimate`, `meals`, tổng hợp check-in tối), `agent/multimodal.py` (ảnh bữa ăn, ảnh Garmin `source="screenshot"`, voice `.oga`, Google Search grounding), `bot/multimodal_handlers.py` (photo/voice/`/ask`); 152/152 unit test xanh, `ruff` & `mypy --strict` sạch | (trống) | Bắt đầu Phase 9 — Tổng kết tuần & điều chỉnh routine openGym
2026-12-14 | Phase 7 | Xây `plan_repo.py` (`daily_plans`, `checklist_items`, `paused`), `daily_jobs.py` (bản tin sáng `wake+30p`, check-in tối `sleep-90p`, tổng kết tuần, sleep follow-up, chặn giờ ngủ), cập nhật `scheduler.py` đăng ký đủ 4 job ADR-011, `checklist_ui.py` (nút checklist sửa tại chỗ, check-in sáng, RPE tối đề xuất `log_workout` ADR-004, `/checklist`, `/readiness`, `/week`, `/pause`, `/resume`), nâng cấp `/today`; 147/147 unit test xanh, `ruff` & `mypy --strict` sạch; người dùng nghiệm thu OK | (trống) | Bắt đầu Phase 8 — Đa năng với Gemini
2026-12-14 | Phase 6 | Xây `agent_repo.py` (`llm_usage`, `pending_actions`, `memories`), `prompts/system_vi.md` (v1.0), `context_card.py`, `client.py` (`google-genai` async + retry + cap), `tools.py` (allowlist openGym + nội bộ), `validators.py` (`DailyPlanDraft` + kiểm duyệt an toàn), `orchestrator.py` (vòng 6 tool, ADR-004 Lưu/Sửa/Bỏ, 1 vòng sửa JSON + fallback), kiểm chứng model thật (`gemini-3.5-flash-lite`, `gemini-3.8-flash`), gắn chat handler + callback vào Telegram; 138/138 unit test xanh, `ruff` & `mypy --strict` sạch; người dùng nghiệm thu Phase 6 OK | (trống) | Bắt đầu Phase 7 — Checklist và tin tự động
2026-12-14 | Phase 5 | Xây toàn bộ `app/planner/` thuần (`constants.py`, `models.py`, `readiness.py`, `running.py`, `strength.py`, `schedule.py`, `checklist.py`, `default_plan.py`) + lệnh `/today` tạm thời; 125/125 unit test xanh, coverage `app/planner/` 94.65%, `ruff` & `mypy --strict` sạch; người dùng nghiệm thu `/today` trên Telegram OK | (trống) | Bắt đầu Phase 6 — Agent Gemini
2026-12-14 | Phase 4 | Xây `profile_models.py` (`UserProfile`, từ vựng equipment openGym, parser tiếng Việt), `profile_repo.py`, `jobs/scheduler.py` (lập lịch động ADR-011), `bot/onboarding.py` (`ConversationHandler` `/start`, `/profile`, `/goal`, `/schedule`, `/cancel`), cập nhật `garmin_sync.py`, `handlers.py`, `main.py`; 92/92 unit test xanh, `ruff` & `mypy --strict` sạch; người dùng đã nghiệm thu thực tế trên Telegram OK | (trống) | Bắt đầu Phase 5 — Planner (hàm thuần)
2026-12-14 | Phase 3 | Kiểm chứng `garminconnect==0.3.22`; xây `garmin_models.py` (`DailyMetrics`, `RunActivity`, `GarminScreenshotExtractor`, parser thuần), `GarminClient` (token-only, `asyncio.to_thread`), `garmin_login.py` (2FA), Migration v2 (`run_activities`) + `metrics_repo.py`, job ADR-011 (`garmin_sync.py`), `/sync` (cooldown 10p), cập nhật `diagnostics.py`; 45/45 unit test xanh, `ruff` & `mypy --strict` sạch; người dùng đã đăng nhập Garmin 2FA và kiểm chứng `/sync` thật trên Telegram OK | (trống) | Bắt đầu Phase 4 — Hồ sơ người dùng (onboarding)
2026-12-14 | Phase 2 | Xây `OpenGymClient` (`mcp==2.3.0`, 15 hàm có type, hàm ghi mặc định `dry_run=True`), `scripts/dump_opengym_tools.py` dump 19/19 tool vào `docs/opengym-tools.json` & `docs/opengym-instructions.txt`, `app/diagnostics.py`, lệnh `/og_search`; 25/25 unit test + 1/1 integration test xanh, `ruff` & `mypy --strict` sạch, `app.diagnostics` OK | (trống) | Bắt đầu Phase 3 — Garmin
2026-12-14 | Phase 1 | Tạo `assistant/` (uv, pyproject.toml, config, structlog, SQLite migrations v1 theo ADR-005, bot `/ping` + whitelist, Dockerfile multi-stage); 16/16 test xanh, `ruff` & `mypy --strict` sạch; chạy `docker compose up -d` (4 container Up/healthy, `/mcp/health` 0.2.0 OK) và kiểm chứng `/ping` + whitelist trên Telegram | (trống) | Bắt đầu Phase 2 — Kết nối openGym MCP
2026-12-14 | Phase 0 | Đọc rules/skills/memory & tài liệu opengym/; cập nhật PROJECT_MEMORY.md, thêm ADR-011 (lịch tự động theo hồ sơ), cập nhật skills telegram-ux & garmin-data, tạo và duyệt Implementation Plan tổng (Phase 1→10) | Đổi tên thư mục 2 bước `openGym/` → `opengym/` trên Windows | Bắt đầu Phase 1 — Khung dự án
