---
name: training-planner
description: Dùng khi viết hoặc sửa app/planner (hàm thuần) gồm điểm sẵn sàng readiness từ dữ liệu Garmin, kế hoạch chạy theo tuần, buổi sức mạnh bổ trợ cho người chạy, xếp bài tập vào lịch làm việc, và tạo checklist trong ngày.
---
 
# Skill: Planner (hàm thuần, có unit test)
Mọi hàm ở đây: đầu vào là dữ liệu (pydantic), đầu ra là dữ liệu. Không I/O, không gọi Gemini, `today` truyền vào.
Các ngưỡng là **giá trị khởi đầu hợp lý**, đặt trong `planner/constants.py` để chỉnh, mỗi ngưỡng có comment nguồn gốc.
 
## 1. Readiness (`readiness.py`)
Đầu vào: `DailyMetrics` hôm nay + 7–28 ngày trước, check-in chủ quan buổi sáng (năng lượng 1–5, đau mỏi 1–5, có ốm không).
Tính từng thành phần 0–100 rồi trung bình có trọng số (bỏ thành phần thiếu, chuẩn hóa lại trọng số):
| Thành phần | Cách chấm (khởi đầu) | Trọng số |
|---|---|---|
| HRV | so với TB 7 ngày / baseline: trong baseline 80–100; thấp hơn 5–10% → 50–70; thấp hơn >10% hoặc status low/poor → 20–40 | 0.30 |
| Giấc ngủ | sleep score dùng trực tiếp; < 6 giờ ngủ trừ thêm 10 | 0.25 |
| Nhịp tim nghỉ | ≤ nền+2 → 90; nền+3..5 → 60; ≥ nền+6 → 30 | 0.15 |
| Body Battery sáng | dùng trực tiếp | 0.15 |
| Chủ quan | (năng lượng + (6 − đau mỏi)) quy về 0–100 | 0.15 |
Phân loại: xanh ≥ 70, vàng 50–69, đỏ < 50. **Ghi đè đỏ**: báo ốm, RHR ≥ nền+10, hoặc đau ≥ 4/10.
Trả về `Readiness(score, color, reasons: list[str])` — `reasons` là câu tiếng Việt ngắn để bot giải thích.
Thiếu dữ liệu nhiều (< 2 thành phần) → màu theo chủ quan, `confidence="low"`.
 
## 2. Chạy bộ (`running.py`)
- Phân bố cường độ ~80% dễ (Z1–Z2) / 20% chất lượng (tempo, interval).
- Tổng quãng tuần tăng ≤ 10% so với TB 3 tuần trước; tuần giảm tải −20 đến −30% sau mỗi 3 tuần tăng.
- Long run ≤ 30% tổng tuần. Không 2 buổi chất lượng liền nhau. Ít nhất 1 ngày nghỉ hoàn toàn.
- Vùng tim: ưu tiên vùng người dùng đặt trên Garmin; không có thì theo %HRmax
  (Z1 50–60, Z2 60–70, Z3 70–80, Z4 80–90, Z5 90–100). Không có HRmax đo được: dùng RPE thay vì công thức tuổi.
- Loại buổi: `rest, easy, recovery, long, tempo, intervals, strides`. Mỗi buổi có thời lượng/quãng, vùng tim, RPE, khởi động, thả lỏng.
- Điều chỉnh theo readiness: xanh = như kế hoạch; vàng = đổi buổi chất lượng thành easy, giảm 20% thời lượng;
  đỏ = nghỉ hoặc đi bộ 20–30 phút + giãn cơ.
- Mục tiêu theo ngày đua (nếu có): base → build → peak → taper (taper 1–2 tuần, giảm 30–50% khối lượng).
 
## 3. Sức mạnh bổ trợ (`strength.py`)
- 2 buổi/tuần (người mới 1–2), 30–45 phút; ưu tiên: một chân, chuỗi sau, bắp chân, core, hông.
- Đặt vào ngày chạy dễ hoặc cùng ngày buổi chất lượng (ngày nặng nặng hẳn); không đặt ngày trước long run / buổi chất lượng.
- Nguồn bài: routine trong openGym (`get_week_plan` / `preview_session`). Chưa có routine phù hợp →
  planner xuất `StrengthTemplate` (nhóm động tác + sets/reps/RPE), agent dùng `search_exercises` lọc theo dụng cụ để chọn id,
  rồi đề xuất `create_routine` (dry_run, người dùng xác nhận).
- Readiness vàng: RPE ≤ 7, bỏ set cuối. Đỏ: chỉ mobility.
 
## 4. Xếp lịch (`schedule.py`)
- Đầu vào: lịch làm việc, giờ thức/ngủ, khung tập ưa thích, sự kiện bận trong ngày.
- Tìm khoảng trống ≥ thời lượng buổi + 15 phút chuẩn bị. Không đặt bài cường độ cao trong 3 giờ trước giờ ngủ.
- Ưu tiên khung người dùng thích; không có chỗ → rút ngắn buổi (tối thiểu 20 phút) hoặc dời ngày, ghi lý do.
## 5. Checklist (`checklist.py`)
Mỗi ngày tạo các mục có `id, title, detail, due_time, category, done=False`:
- Buổi chạy (nếu có), buổi sức mạnh (nếu có), mobility 10 phút.
- Bước chân: mục tiêu = TB 7 ngày + 500 (giới hạn trong 6.000–12.000), ngày nghỉ không ép.
- Nước: ~30–35 ml/kg/ngày, + 500 ml mỗi giờ chạy.
- Đạm: gợi ý khoảng chung theo cân nặng cho người tập đều (ví dụ 1.2–1.6 g/kg), ghi là gợi ý.
- Giờ đi ngủ: từ mục tiêu ngủ (mặc định 7.5 giờ) tính ngược từ giờ thức.
- Check-in sáng (năng lượng, đau mỏi) nếu chưa làm.
Tối đa 7 mục; sắp theo giờ.

## Test bắt buộc
- Mỗi ngưỡng có test biên (69 vs 70, nền+5 vs nền+6...).
- Tuần chạy sinh ra không vi phạm giới hạn nào (property test với nhiều hồ sơ mẫu).
- Thiếu dữ liệu Garmin vẫn ra kế hoạch hợp lệ.
- Readiness đỏ luôn cho ra ngày nghỉ/nhẹ.
