# Health Assistant (`health-assistant_openGym`)

Trợ lý sức khỏe cá nhân chạy trên **Telegram**, tích hợp **openGym** (self-hosted qua MCP HTTP), **Garmin Forerunner 165** (Garmin Connect), **Open-Meteo** (thời tiết), và **Gemini API** (`google-genai`).

## Tính năng chính
- **An toàn trước tiên (ADR-003)**: toàn bộ logic tính Readiness, giới hạn tăng tải chạy tuần (`≤ 10%`), long run (`≤ 30%`), tuần giảm tải (deload), xếp lịch tránh giờ làm/giờ ngủ nằm trong `assistant/app/planner/` là **hàm thuần có unit test** (coverage ~95%), không giao cho LLM quyết định.
- **Xác nhận trước khi ghi (ADR-004)**: mọi thao tác ghi vào openGym (`create_routine`, `update_routine`, `log_workout`, `log_bodyweight`) và lưu số đo vòng cơ thể đều có bản xem trước + nút **✅ Lưu / ✏️ Sửa / ❌ Bỏ** trên Telegram.
- **Cá nhân hóa & lịch tự động (ADR-011)**: đồng bộ Garmin lúc `wake_time` (retry 20 phút × 4), bản tin sáng `wake_time + 30 phút` kèm thời tiết, check-in tối `sleep_time - 90 phút`, tổng kết tuần Chủ nhật `20:00`, checklist bấm tick tại chỗ.
- **Đa phương thức với Gemini**: chat tiếng Việt dựa trên số liệu thật, ước lượng ảnh bữa ăn, dự phòng đọc ảnh chụp màn hình Garmin, hiểu tin nhắn thoại `.oga`, tra cứu `/ask` có nguồn Google Search.
- **Tích hợp sạch với openGym (ADR-001 & ADR-006)**: không sửa mã nguồn openGym, giao tiếp 100% qua MCP HTTP (`ogt_` token), không đưa media bài tập openGym ra ngoài; hỗ trợ public HTTPS bằng Cloudflare Tunnel để pair app openGym điện thoại mọi lúc.

## Tài liệu chi tiết
- 🚀 **Hướng dẫn cài đặt & deploy từ đầu (Windows / Linux / Cloudflare Tunnel / Backup)**: [docs/DEPLOY_GUIDE.md](docs/DEPLOY_GUIDE.md)
- 📱 **Hướng dẫn sử dụng hằng ngày & danh sách lệnh Telegram**: [docs/USER_GUIDE.md](docs/USER_GUIDE.md)
- 🧠 **Kiến trúc & Quyết định thiết kế (ADR)**: [docs/memory/PROJECT_MEMORY.md](docs/memory/PROJECT_MEMORY.md), [docs/memory/DECISIONS.md](docs/memory/DECISIONS.md)

## Cấu trúc thư mục
```text
health-assistant_openGym/
├── assistant/              # Bot Telegram + Planner + Agent Gemini (Python 3.12, uv)
├── scripts/                # backup.ps1 (Windows), backup.sh (Linux/VPS)
├── docs/                   # DEPLOY_GUIDE.md, USER_GUIDE.md, memory/, opengym-tools.json
├── docker-compose.yml      # Chạy openGym (include) + assistant + cloudflared (profile tunnel)
├── .env.example            # Mẫu biến môi trường (copy thành .env)
└── opengym/                # Clone upstream openGym vào đây (không commit trong repo này)
```

## Chạy nhanh (Quick Start)
```bash
git clone https://github.com/<your-username>/health-assistant_openGym.git
cd health-assistant_openGym
git clone https://github.com/DuarteSantos8/openGym.git opengym
cp .env.example .env
# Điền .env và tạo opengym/.env (MCP=on), xem chi tiết tại docs/DEPLOY_GUIDE.md
docker compose up -d --build
```

## Kiểm tra chất lượng (Dev)
```bash
docker build --target dev -t health-assistant-dev ./assistant
docker run --rm -v "${PWD}/assistant/app:/app/app" -v "${PWD}/assistant/tests:/app/tests" health-assistant-dev sh -c "uv run --no-sync ruff check . && uv run --no-sync mypy app && uv run --no-sync pytest --cov=app/planner --cov-fail-under=90 -q"
```
