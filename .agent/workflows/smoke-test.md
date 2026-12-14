---
description: Chạy toàn bộ stack bằng docker compose và kiểm tra nhanh các kết nối (openGym, MCP, Gemini, Garmin, Telegram)
---

1. `docker compose up -d --build`. Chờ 20 giây. `docker compose ps` — mọi service phải `running`.
2. openGym: mở được `http://localhost:8080`; `curl -s http://localhost:8080/mcp/health` trả OK.
3. Trong container assistant chạy `uv run python -m app.diagnostics` (tạo ở Phase 2 nếu chưa có). Lệnh này in, KHÔNG in bí mật:
   - Biến môi trường: đặt / chưa đặt.
   - openGym MCP: số tool liệt kê được, gọi `search_exercises {"query":"squat","limit":1}`.
   - Gemini: gọi model nhanh với "ping", in tên model và số token.
   - Garmin: token có hợp lệ không, ngày đồng bộ gần nhất.
   - Telegram: `get_me()` trả username bot.
4. `docker compose logs --tail=50 assistant`: không có ERROR.
5. Báo kết quả dạng bảng: thành phần | trạng thái | ghi chú. Nếu lỗi, đề xuất cách sửa, chưa sửa khi chưa được đồng ý.
