# Hướng dẫn Deploy — Health Assistant + openGym

Tài liệu hướng dẫn dựng mới hoàn chỉnh **Health Assistant** (Telegram Bot + Gemini API + Garmin Connect + Open-Meteo) kết hợp **openGym** (self-hosted qua MCP HTTP + Cloudflare Tunnel HTTPS) trên máy tính Windows hoặc máy chủ Linux/VPS.

---

## 1. Yêu cầu hệ thống
- **Docker Engine** & **Docker Compose >= 2.24** (hỗ trợ `include` với `env_file`).
- **Git**.
- Các khóa/tài khoản cần chuẩn bị:
  1. **Telegram Bot Token** (tạo qua `@BotFather`) và **Telegram User ID** (lấy qua `@userinfobot`).
  2. **Gemini API Key** (tạo tại [Google AI Studio](https://aistudio.google.com/)).
  3. **Tài khoản Garmin Connect** (tùy chọn — có hỗ trợ dự phòng đọc ảnh chụp màn hình).
  4. **Tên miền gắn Cloudflare** (tùy chọn — nếu muốn public HTTPS cho app openGym điện thoại dùng mọi lúc).

---

## 2. Clone mã nguồn
Repo này **không** chứa mã nguồn/media của openGym (tuân thủ ADR-001 & bản quyền Gym visual). Bạn clone repo chính rồi clone thêm `opengym` vào thư mục con `opengym/`:

```bash
git clone https://github.com/<your-username>/health-assistant_openGym.git
cd health-assistant_openGym
git clone https://github.com/DuarteSantos8/openGym.git opengym
```

---

## 3. Cấu hình biến môi trường

### 3.1. File `.env` ở thư mục gốc
Copy từ mẫu `.env.example`:
```bash
cp .env.example .env
```
Điền các giá trị thật trong `.env` (file này nằm trong `.gitignore`, **không bao giờ commit**):
```env
# Bật profile MCP của openGym (thêm ",tunnel" nếu dùng Cloudflare Tunnel)
COMPOSE_PROFILES=mcp

# Telegram
TELEGRAM_BOT_TOKEN=<token-tu-BotFather>
TELEGRAM_ALLOWED_USER_IDS=<telegram-user-id-cua-ban>

# Gemini API
GEMINI_API_KEY=<key-tu-Google-AI-Studio>
GEMINI_MODEL_FAST=gemini-3.5-flash-lite
GEMINI_MODEL_SMART=gemini-3.8-flash
LLM_DAILY_REQUEST_CAP=300

# openGym MCP (sẽ điền OPENGYM_TOKEN ở bước 5)
OPENGYM_MCP_URL=http://mcp:3100/mcp
OPENGYM_TOKEN=
OPENGYM_WEB_URL=http://localhost:8080
CARDIO_MIRROR_TO_OPENGYM=false

# Garmin Connect (chỉ dùng cho lệnh garmin_login lần đầu)
GARMIN_EMAIL=
GARMIN_PASSWORD=
GARMIN_TOKEN_DIR=/data/garmin_tokens

# Múi giờ & tọa độ thời tiết (Open-Meteo)
DEFAULT_TIMEZONE=Asia/Ho_Chi_Minh
HOME_LAT=21.0285
HOME_LON=105.8542
LOG_LEVEL=INFO
```

### 3.2. File `opengym/.env`
Tạo file `opengym/.env` (không sửa code trong `opengym/`):
```env
# Bắt buộc bật MCP để assistant giao tiếp với openGym
MCP=on

# Chạy local ban đầu (đổi sang tên miền thật ở bước 7 nếu public HTTPS)
RP_ID=localhost
ORIGIN=http://localhost:8080
```

---

## 4. Khởi chạy lần đầu
```bash
docker compose up -d --build
docker compose ps
```
Kiểm tra các container `api`, `web`, `mcp`, `assistant` đều ở trạng thái **Up (healthy)**.

---

## 5. Tạo API Token cho openGym (`ogt_...`)
1. Mở trình duyệt vào `http://localhost:8080` (hoặc domain HTTPS nếu đã làm bước 7) và tạo profile cá nhân.
2. Vào **Settings → Integrations → API tokens** → tạo token mới (ví dụ `health-assistant`, hạn `365 days`) với các quyền:
   - **Workouts**: `Change directly`
   - **Plans & routines**: `Change directly`
   - **Body weight**: `Change directly`
   - **Body measurements**: `See`
   - **Notes**: `See` *(tùy chọn)*
3. Copy chuỗi `ogt_...` (chỉ hiện 1 lần), dán vào `OPENGYM_TOKEN=` trong `.env` gốc, rồi khởi động lại `assistant`:
   ```bash
   docker compose up -d --force-recreate assistant
   ```

---

## 6. Đăng nhập Garmin Connect (hỗ trợ 2FA)
Chạy lệnh tương tác sau một lần để đăng nhập và lưu token vào `assistant-data/garmin_tokens/`:
```bash
docker compose run --rm -it assistant python -m app.integrations.garmin_login
```
Sau đó chạy kiểm tra toàn bộ kết nối:
```bash
docker compose exec assistant python -m app.diagnostics
docker compose exec assistant python -m app.healthcheck
```

---

## 7. Public openGym qua HTTPS mọi lúc bằng Cloudflare Tunnel (tùy chọn)
1. Trên **Cloudflare Dashboard → Networking → Tunnels → Create a tunnel → Cloudflared**:
   - Chọn **Docker**, copy phần chuỗi token sau `--token ` (`eyJ...`).
2. Trong `.env` gốc, cập nhật:
   ```env
   COMPOSE_PROFILES=mcp,tunnel
   CLOUDFLARE_TUNNEL_TOKEN=<chuoi-eyJ...>
   OPENGYM_WEB_URL=https://gym.<domain-cua-ban>
   ```
3. Chạy `docker compose up -d` để container `cloudflared` kết nối (trạng thái trên Cloudflare chuyển sang **Healthy**).
4. Trên Cloudflare → tab **Routes → + Add route → Published application**:
   - **Subdomain**: `gym` · **Domain**: chọn domain thật đã **Active** trên Cloudflare.
   - **Service URL**: `http://web:80` → **Save**.
5. Cập nhật `opengym/.env`:
   ```env
   RP_ID=gym.<domain-cua-ban>
   ORIGIN=https://gym.<domain-cua-ban>
   ```
6. Khởi động lại openGym & assistant:
   ```bash
   docker compose up -d --force-recreate api web assistant
   ```
7. Mở `https://gym.<domain-cua-ban>` → **Settings → Account → Pair the mobile app** để ghép đôi với app openGym trên điện thoại.
   *(Khuyến nghị: tắt cho phép đăng ký công khai sau khi đã tạo tài khoản của bạn.)*

---

## 8. Bảo trì, Sao lưu & Cập nhật

### Sao lưu (giữ 14 bản nén gần nhất trong `backups/`)
- **Windows PowerShell**: `.\scripts\backup.ps1` (có thể đặt lịch Task Scheduler chạy hằng ngày).
- **Linux / VPS**: `./scripts/backup.sh` (thêm crontab: `0 3 * * * /path/to/scripts/backup.sh`).

### Khôi phục từ backup
1. `docker compose down`
2. Giải nén file trong `backups/` đè vào `assistant-data/` và `opengym/data/`.
3. `docker compose up -d` và kiểm tra lại bằng `docker compose ps` + `/ping`.

### Cập nhật openGym (không ảnh hưởng `assistant/`)
```bash
cd opengym && git pull
cd .. && docker compose pull && docker compose up -d
```

### Xoay vòng bí mật (Token Rotation)
- **openGym**: tạo token mới trong openGym → cập nhật `OPENGYM_TOKEN` trong `.env` → `docker compose up -d --force-recreate assistant` → thu hồi token cũ.
- **Garmin**: chạy lại `docker compose run --rm -it assistant python -m app.integrations.garmin_login`.
- **Telegram / Gemini / Cloudflare Tunnel**: thay giá trị mới trong `.env` → `docker compose up -d --force-recreate assistant cloudflared`.
