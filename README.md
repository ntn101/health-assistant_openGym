# Health Assistant — Hướng dẫn vận hành

Trợ lý sức khỏe cá nhân trên **Telegram**, tích hợp **openGym** (self-hosted qua MCP HTTP), **Garmin Forerunner 165** (Garmin Connect), **Open-Meteo** (thời tiết), và **Gemini API** (`google-genai`).

## 1. Yêu cầu hệ thống
- Docker Engine + Docker Compose >= 2.24 (hỗ trợ `include` với `env_file`).
- Token Telegram Bot (từ `@BotFather`) và Telegram User ID cá nhân.
- Khóa API Gemini (Google AI Studio).
- Tài khoản Garmin Connect (tùy chọn, hỗ trợ dự phòng đọc ảnh chụp màn hình).

## 2. Cài đặt trên máy mới
1. Chuẩn bị file bí mật (không commit lên git):
   - Copy `.env.example` → `.env` ở thư mục gốc và điền:
     - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USER_IDS`
     - `GEMINI_API_KEY`, `GEMINI_MODEL_FAST=gemini-3.5-flash-lite`, `GEMINI_MODEL_SMART=gemini-3.8-flash`
     - `COMPOSE_PROFILES=mcp`
     - `HOME_LAT`, `HOME_LON` (tọa độ thời tiết Open-Meteo)
   - Trong `opengym/.env`: đặt `MCP=on` (không sửa mã nguồn trong `opengym/`).
2. Khởi chạy toàn bộ hệ thống:
   ```bash
   docker compose up -d --build
   ```
3. Mở openGym web (`http://localhost:8080`), đăng nhập và tạo API Token (`ogt_...`) với quyền:
   - `Plans: See & Change`, `Workouts: See & Change`, `Body weight: See & Change`, `Measurements: See`.
   - Dán token vào `OPENGYM_TOKEN` trong `.env`, rồi chạy `docker compose up -d assistant`.
4. Đăng nhập Garmin Connect (hỗ trợ 2FA, lưu token vào `assistant-data/garmin_tokens/`):
   ```bash
   docker compose run --rm -it assistant python -m app.integrations.garmin_login
   ```
5. Kiểm tra chẩn đoán kết nối:
   ```bash
   docker compose exec assistant python -m app.diagnostics
   docker compose ps
   ```
6. Mở Telegram, gõ `/start` để thiết lập hồ sơ cá nhân.

## 3. Danh sách lệnh Telegram
- `/start` — thiết lập hồ sơ cá nhân (chỉ số, mục tiêu, dụng cụ openGym, giờ thức/ngủ).
- `/today` — kế hoạch hôm nay + checklist bấm tick tại chỗ.
- `/checklist` — checklist hôm nay có nút đánh dấu `☐` ↔ `☑`.
- `/readiness` — điểm sẵn sàng + lý do + nút check-in sáng nhanh.
- `/week` — kế hoạch 7 ngày (chạy bộ + sức mạnh openGym).
- `/review` — chạy tổng kết tuần bằng model mạnh + đề xuất chỉnh routine (xác nhận Lưu/Sửa/Bỏ).
- `/sync` — đồng bộ Garmin ngay (cooldown 10 phút).
- `/ask <câu hỏi>` — hỏi đáp kiến thức có nguồn Google Search.
- `/og_search <từ khóa>` — tìm bài tập trong thư viện openGym.
- `/profile`, `/goal`, `/schedule` — xem và sửa hồ sơ, mục tiêu, lịch (tự cập nhật lại giờ gửi tin).
- `/pause`, `/resume` — tạm dừng / bật lại tin nhắn tự động.
- Gửi **tin nhắn chữ** (chat tự nhiên), **ảnh bữa ăn**, **ảnh màn hình Garmin**, hoặc **tin nhắn thoại** trực tiếp cho bot.

## 4. Sao lưu & Khôi phục dữ liệu
Dữ liệu quan trọng chỉ nằm ở 2 thư mục: `assistant-data/` (SQLite + Garmin tokens) và `opengym/data/`.

- **Sao lưu (nén, tự giữ 14 bản gần nhất trong `backups/`)**:
  - Windows PowerShell: `.\scripts\backup.ps1` (có thể đặt lịch chạy hằng ngày qua Task Scheduler).
  - Linux / VPS: `./scripts/backup.sh` (thêm vào crontab: `0 3 * * * /path/to/scripts/backup.sh`).
- **Khôi phục**:
  1. Dừng dịch vụ: `docker compose down`
  2. Giải nén bản backup từ `backups/` đè vào `assistant-data/` và `opengym/data/`.
  3. Khởi động lại: `docker compose up -d` và kiểm tra bằng `docker compose ps` + `/ping`.

## 5. Cập nhật openGym (không mất dữ liệu)
Do dự án không sửa bất cứ file nào trong `opengym/` (ADR-001):
```bash
cd opengym && git pull
cd .. && docker compose pull && docker compose up -d
```

## 6. Public openGym qua Cloudflare Tunnel (HTTPS mọi lúc)
1. Trên **Cloudflare Zero Trust → Networks → Tunnels → Create a tunnel** (Cloudflared):
   - Copy **Tunnel Token**.
   - Ở tab **Public Hostname**, tạo hostname `gym.<domain-cua-ban>` trỏ **Service Type: HTTP**, **URL: `web:80`** (tên service openGym web trong mạng Docker).
2. Cập nhật `.env` ở thư mục gốc:
   - `COMPOSE_PROFILES=mcp,tunnel`
   - `CLOUDFLARE_TUNNEL_TOKEN=<token-vua-copy>`
   - `OPENGYM_WEB_URL=https://gym.<domain-cua-ban>`
3. Cập nhật `opengym/.env`:
   - `ORIGIN=https://gym.<domain-cua-ban>`
4. Khởi chạy lại:
   ```bash
   docker compose up -d
   ```
5. Trên app điện thoại openGym → **Connect to my server** → nhập `https://gym.<domain-cua-ban>` và mã ghép đôi từ trình duyệt.

## 7. Xoay vòng bí mật (Token Rotation)
- **openGym (`ogt_...`)**: tạo token mới trên openGym web (hạn tối đa 365 ngày), cập nhật `OPENGYM_TOKEN` trong `.env`, chạy `docker compose up -d --force-recreate assistant`, sau đó thu hồi token cũ.
- **Garmin Connect**: chạy lại `docker compose run --rm -it assistant python -m app.integrations.garmin_login`.
- **Telegram / Gemini**: thay khóa mới trong `.env` và chạy `docker compose up -d --force-recreate assistant`.

## 7. Kiểm tra chất lượng (Dev)
```bash
# Chạy ruff, mypy --strict và pytest trong container dev
docker build --target dev -t health-assistant-dev ./assistant
docker run --rm -v "${PWD}/assistant/app:/app/app" -v "${PWD}/assistant/tests:/app/tests" health-assistant-dev sh -c "uv run --no-sync ruff check . && uv run --no-sync mypy app && uv run --no-sync pytest -q"
```
