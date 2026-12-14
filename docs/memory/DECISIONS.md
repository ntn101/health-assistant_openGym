# DECISIONS — Nhật ký quyết định kiến trúc (ADR)

> Mỗi quyết định: bối cảnh, quyết định, hệ quả. Không xóa ADR cũ; nếu đổi ý, thêm ADR mới "thay thế ADR-xxx".
> Agent PHẢI kiểm tra file này trước khi đề xuất thay đổi kiến trúc.

## ADR-001 — Không fork openGym, tích hợp qua MCP HTTP
- Bối cảnh: openGym (AGPL) đã có container MCP với 19 tool và token `ogt_` có phạm vi.
- Quyết định: chạy openGym nguyên bản trong `opengym/`, chỉ bật `COMPOSE_PROFILES=mcp`, `MCP=on`. Không sửa file nào trong `opengym/`.
- Hệ quả: cập nhật upstream bằng `git pull`; không phát sinh nghĩa vụ công bố mã sửa đổi của openGym. Nếu cần tính năng openGym chưa có, ghi vào mục "Upstream wishlist" bên dưới, không tự vá.

## ADR-002 — Service mới viết bằng Python 3.12
- Bối cảnh: thư viện Garmin Connect tốt nhất (`garminconnect`) là Python; `google-genai`, `mcp`, `python-telegram-bot` đều có SDK Python async.
- Quyết định: `assistant/` dùng Python 3.12, quản lý bằng `uv`, async toàn bộ.
- Hệ quả: không chia sẻ code với frontend JS của openGym; dùng openGym qua MCP.

## ADR-003 — Logic quyết định là hàm thuần có test; Gemini chỉ diễn giải và đề xuất trong rào chắn
- Bối cảnh: openGym tách logic tập luyện thành hàm thuần có unit test và coi validator (không phải prompt) là ranh giới an toàn.
- Quyết định: readiness, khối lượng chạy tuần, giới hạn tăng tải, xếp lịch, tạo checklist nằm trong `app/planner/` là hàm thuần + pytest. Gemini nhận kết quả đó làm ngữ cảnh, trả JSON theo schema; `app/agent/validators.py` kiểm tra; sai thì 1 vòng sửa, sai tiếp thì dùng kế hoạch mặc định của planner.
- Hệ quả: kế hoạch luôn an toàn kể cả khi Gemini lỗi hoặc hết quota.

## ADR-004 — Mọi ghi vào openGym cần người dùng xác nhận
- Quyết định: tool ghi (`create_routine`, `update_routine`, `delete_routine`, `create_exercise`, `log_workout`, `log_bodyweight`) chạy `dry_run` trước (nếu tool hỗ trợ), hiển thị bản xem trước trên Telegram với nút "Lưu / Sửa / Bỏ". Chỉ gọi thật sau khi bấm "Lưu".
- Ngoại lệ: không có.

## ADR-005 — SQLite cho state của assistant; openGym là nguồn sự thật cho tập sức mạnh, Garmin cho chạy và sức khỏe
- Quyết định: bảng `users, profiles, daily_metrics, daily_plans, checklist_items, meals, memories, pending_actions, llm_usage`. Mọi bảng có `user_id`.
- Hệ quả: backup = `opengym/data/` + `assistant-data/`.
## ADR-006 — Không đưa media bài tập openGym ra ngoài
- Bối cảnh: ảnh/GIF bài tập thuộc giấy phép Gym visual, chỉ dùng trong openGym, cấm đưa vào công cụ AI.
- Quyết định: chỉ gửi tên, mô tả, hướng dẫn dạng chữ. Muốn xem động tác: gửi link mở openGym web.

## ADR-007 — Garmin qua `garminconnect` (không chính thức) + phương án dự phòng
- Quyết định: đồng bộ 1 lần/ngày lúc 05:30 + khi người dùng gõ `/sync`; cache token; lưu JSON thô để debug.
- Dự phòng khi thư viện hỏng: người dùng gửi ảnh chụp màn hình Garmin Connect → Gemini đọc ra schema `DailyMetrics` → người dùng xác nhận.

## ADR-008 — Tên model Gemini và ngưỡng chi phí nằm trong cấu hình
- Quyết định: `GEMINI_MODEL_FAST` cho chat, phân loại, đọc ảnh; `GEMINI_MODEL_SMART` cho kế hoạch tuần và tổng kết. `LLM_DAILY_REQUEST_CAP` chặn vòng lặp tốn tiền.

## ADR-009 — Telegram long polling, chạy bằng docker compose
- Quyết định: không cần domain hay webhook. Chạy trên máy nhà hoặc VPS nhỏ.

## ADR-010 — Một người dùng trước, sẵn sàng nhiều người
- Quyết định: whitelist `TELEGRAM_ALLOWED_USER_IDS`; mọi truy vấn lọc theo `user_id`; mỗi người cần token openGym riêng.

## ADR-011 — Lịch tự động tính theo hồ sơ người dùng (thay thế phần giờ cố định trong ADR-007)
- Bối cảnh: dữ liệu giấc ngủ/HRV/Body Battery trên Garmin chỉ xuất hiện sau khi người dùng thức dậy và đồng hồ đồng bộ với điện thoại; giờ thức/ngủ khác nhau giữa các ngày hoặc khi người dùng đổi lịch sinh hoạt.
- Quyết định: không hardcode giờ đồng bộ và gửi tin; mọi job tính động từ `wake_time` và `sleep_time` trong hồ sơ người dùng (mặc định trước khi có hồ sơ: thức `06:00`, ngủ `23:00`):
  - **Đồng bộ Garmin**: bắt đầu thử từ `wake_time`, thử lại mỗi 20 phút tối đa 4 lần cho đến khi có dữ liệu giấc ngủ đêm qua.
  - **Bản tin sáng**: `wake_time + 30 phút`. Nếu vẫn thiếu dữ liệu đêm qua thì lập kế hoạch từ check-in chủ quan, ghi rõ là thiếu dữ liệu, và gửi một tin cập nhật ngắn ngay khi dữ liệu Garmin đồng bộ về.
  - **Check-in tối**: `sleep_time - 90 phút`.
  - **Tổng kết tuần**: Chủ nhật `20:00` (chỉnh được trong hồ sơ).
  - **Thời tiết**: Open-Meteo đọc tọa độ `HOME_LAT`/`HOME_LON` trong `.env`.
- Hệ quả: khi người dùng cập nhật giờ thức/ngủ hoặc múi giờ (Phase 4), `jobs/scheduler.py` hủy và đăng ký lại các job tương ứng; `garmin_sync` cần lưu trạng thái đã có dữ liệu đêm qua hay chưa để kích hoạt tin cập nhật ngắn nếu bản tin sáng đã gửi trước đó.

## Upstream wishlist (tính năng mong openGym có)
- MCP tool `log_measurements` (ghi số đo vòng cơ thể vào openGym tương ứng với `get_measurements`, hiện chỉ có chiều đọc).
- Frontend deep link mở thẳng chi tiết/video một bài tập đơn lẻ (`#/exercise/<id>` hoặc `#/library?ex=<id>`).
