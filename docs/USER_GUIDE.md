# Hướng dẫn Sử dụng — Health Assistant

**Health Assistant** là trợ lý sức khỏe cá nhân trên Telegram giúp bạn lập kế hoạch chạy bộ & tập sức mạnh an toàn mỗi ngày, theo dõi phục hồi từ Garmin Forerunner 165, quản lý bài tập trên openGym và hỗ trợ đa phương thức bằng Gemini.

---

## 1. Bắt đầu nhanh (Onboarding)
1. Mở bot Telegram của bạn và gõ **`/start`**.
2. Bot sẽ hỏi lần lượt 5 nhóm thông tin ngắn (có nút chọn nhanh và nút **Bỏ qua** ở các mục tùy chọn):
   - Chỉ số cơ thể (giới tính, năm sinh, chiều cao, cân nặng).
   - Nhịp tim nghỉ/tối đa (nếu biết) và chấn thương/bệnh nền cần lưu ý.
   - Mục tiêu chính (chạy cự ly / giảm mỡ / khỏe tổng quát / tăng cơ) + con số & hạn.
   - Sở thích vận động & dụng cụ tập (khớp thư viện openGym).
   - Giờ thức/ngủ, giờ làm việc, khung tập ưa thích, số buổi/tuần.
3. Kiểm tra bản tóm tắt và bấm **✅ Đúng rồi** để lưu. Mọi lịch tự động sẽ tự tính theo giờ thức/ngủ bạn vừa đặt.

---

## 2. Danh sách lệnh Telegram

| Lệnh | Chức năng |
|---|---|
| `/start` | Chào mừng và thiết lập hồ sơ cá nhân |
| `/today` | Xem kế hoạch hôm nay (Readiness, bài chạy, sức mạnh, khung giờ) + checklist có nút đánh dấu |
| `/checklist` | Mở nhanh checklist hôm nay với nút `☐` ↔ `☑` sửa tại chỗ |
| `/readiness` | Xem điểm sẵn sàng hôm nay + lý do + nút check-in sáng nhanh |
| `/week` | Xem kế hoạch 7 ngày tới (lịch chạy + lịch sức mạnh từ openGym) |
| `/review` | Chạy tổng kết tuần ngay lập tức + đề xuất chỉnh routine openGym (xác nhận từng mục) |
| `/sync` | Đồng bộ dữ liệu Garmin Connect ngay (cooldown 10 phút) |
| `/ask <câu hỏi>` | Hỏi đáp kiến thức dinh dưỡng, chạy bộ, lịch giải đua (có link nguồn Google Search) |
| `/og_search <từ khóa>` | Tìm nhanh bài tập trong thư viện openGym (ví dụ `/og_search squat`) |
| `/profile` | Xem và sửa nhanh từng phần hồ sơ cá nhân |
| `/goal` | Xem và cập nhật nhanh mục tiêu + hạn |
| `/schedule` | Xem và cập nhật giờ thức/ngủ, giờ làm, số buổi/tuần (tự đăng ký lại giờ gửi tin) |
| `/pause` / `/resume` | Tạm dừng / bật lại toàn bộ tin nhắn tự động |
| `/cancel` | Thoát thao tác nhập liệu đang dở |
| `/ping` | Kiểm tra bot đang hoạt động và múi giờ |

---

## 3. Lịch tự động hằng ngày (tính động theo hồ sơ)
- **Đồng bộ Garmin**: bắt đầu lúc **`wake_time`** (ví dụ `06:00`), tự thử lại mỗi 20 phút (tối đa 4 lần) cho tới khi đồng hồ đẩy giấc ngủ đêm qua lên Garmin Connect.
- **Bản tin sáng**: **`wake_time + 30 phút`** — gửi Readiness, kế hoạch trong ngày, cảnh báo mưa/nắng nóng (Open-Meteo) và checklist có nút bấm. Nếu thiếu dữ liệu đêm qua, bot gửi tin cập nhật ngắn ngay khi Garmin đồng bộ về.
- **Check-in tối**: **`sleep_time - 90 phút`** — nhắc mục chưa xong, tổng hợp bữa ăn đã ghi trong ngày, nút chấm **RPE 1–10** (đề xuất ghi buổi sức mạnh vào openGym có xác nhận) và nhắc giờ đi ngủ.
- **Tổng kết tuần**: **Chủ nhật 20:00** (chỉnh được) — phân tích 7 ngày bằng model mạnh và đề xuất điều chỉnh routine tuần tới.
- Bot **không gửi tin trong giờ ngủ** của bạn và tôn trọng `/pause`.

---

## 4. Trò chuyện tự nhiên & Đa phương thức

### Chat tự nhiên (nhắn trực tiếp không cần lệnh)
- Hỏi đáp dựa trên số liệu thật: *"Hôm nay mình nên tập gì?"*, *"Ngày mai tập thế nào?"*, *"Tuần này mình chạy được bao nhiêu km?"*
- Tạo / sửa routine openGym: *"Tạo cho mình routine core 20 phút bằng thảm"* → bot tìm bài thật trong openGym, gửi **Bản xem trước** + 3 nút **✅ Lưu / ✏️ Sửa / ❌ Bỏ**. Chỉ khi bấm **Lưu** mới ghi vào openGym.
- Ghi buổi tập / cân nặng: *"Ghi giúp mình cân nặng sáng nay 69.2 kg"*, *"Ghi buổi tập squat 3x5 80kg"* (qua nút xác nhận).
- Ghi số đo vòng cơ thể: *"Lưu giúp mình eo 78cm, cổ tay trái 16.5cm, cổ chân trái 21cm"* (qua nút xác nhận; hoặc nhập trên màn hình **Measurements** của openGym để bot đọc).
- Ghi nhớ sở thích: *"Mình ghét tập burpee, thích chạy sáng ở công viên"* → bot tự lưu ghi chú để cá nhân hóa các lần sau.

### Gửi ảnh & Tin nhắn thoại
- **Ảnh bữa ăn**: gửi ảnh kèm caption (ví dụ *"bữa trưa"*) hoặc chọn nút **🍽️ Bữa ăn** → bot ước lượng món, khoảng kcal, đạm (luôn ghi rõ **ước lượng**) và lưu để tổng hợp buổi tối.
- **Ảnh chụp màn hình Garmin** *(dự phòng khi Garmin Connect lỗi)*: gửi ảnh kèm caption *"garmin"* hoặc chọn **⌚ Ảnh Garmin** → bot đọc chỉ số, hiện bản xem trước để bạn bấm **✅ Lưu dữ liệu Garmin**.
- **Tin nhắn thoại**: nói tiếng Việt tự nhiên → bot chép lời, nhắc lại câu đã nghe rồi xử lý như tin nhắn chữ.

---

## 5. Dùng kèm App openGym trên điện thoại
- Để xem **hình động/video hướng dẫn kỹ thuật** và bấm tick từng hiệp khi đang tập sức mạnh, mở app openGym trên điện thoại (đã kết nối với `https://gym.<domain>`).
- Các routine bạn xác nhận tạo/sửa qua bot Telegram sẽ tự đồng bộ xuống app điện thoại; ngược lại các buổi bạn tập trên app điện thoại sẽ được bot đọc để cân bằng tải tập.

---

## 6. Nguyên tắc an toàn sức khỏe
- Trợ lý **không phải bác sĩ** — không chẩn đoán bệnh hay kê thuốc.
- **Readiness Xanh (≥ 70)**: tập đúng kế hoạch.
- **Readiness Vàng (50–69)**: buổi chạy chất lượng tự hạ về chạy dễ & giảm 20% thời lượng; sức mạnh giữ RPE ≤ 7, bỏ set cuối.
- **Readiness Đỏ (< 50, hoặc ốm, đau ≥ 4/10, RHR tăng ≥ 10 bpm so với nền 7 ngày)**: chỉ nghỉ ngơi hoặc vận động cực nhẹ (đi bộ/mobility).
- Gặp dấu hiệu cảnh báo (đau ngực, khó thở bất thường, choáng/ngất, tim đập loạn, đau nhói khi chạy): **dừng tập ngay và đi khám bác sĩ**.
