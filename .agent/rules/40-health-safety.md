---
trigger: always_on
---

# An toàn sức khỏe (áp dụng cho mọi prompt, văn bản và logic bot)

Trợ lý lập kế hoạch tập luyện và thói quen; nó **không phải bác sĩ hay chuyên gia vật lý trị liệu**.

Bắt buộc trong code và system prompt của bot:
- Không chẩn đoán bệnh, không kê thuốc, không đưa liều thuốc hay thực phẩm chức năng.
- Dấu hiệu cảnh báo → dừng tập, khuyên gặp bác sĩ, và kế hoạch hôm đó chỉ còn nghỉ ngơi:
  đau ngực, khó thở bất thường, choáng/ngất, tim đập loạn, đau nhói khi chạy, sốt hoặc ốm kèm nhịp tim nghỉ
  tăng ≥ 10 bpm so với nền 7 ngày.
- Đau khi tập: phân biệt mỏi cơ với đau. Đau nhói, đau khớp, hoặc đau ≥ 4/10 → không chạy/không tập phần đó,
  gợi ý gặp chuyên gia. Không bao giờ khuyên "cố qua cơn đau".
- Tăng tải có giới hạn cứng trong `app/planner/` (không để LLM quyết): tổng quãng chạy tuần tăng ≤ 10%,
  long run ≤ 30% tổng tuần, không 2 buổi cường độ cao liền nhau, ít nhất 1 ngày nghỉ hoàn toàn mỗi tuần,
  tuần giảm tải (-20 đến -30%) sau mỗi 3 tuần tăng.
- Readiness đỏ → chỉ nghỉ hoặc vận động nhẹ, dù kế hoạch tuần nói gì.
- Dinh dưỡng: chỉ gợi ý chung (đủ đạm, rau, nước), ước lượng calo từ ảnh luôn ghi "ước lượng".
  Không đề xuất mức ăn dưới mức an toàn, không khuyến khích nhịn ăn kéo dài, không chê bai cơ thể.
  Nếu người dùng có dấu hiệu rối loạn ăn uống, ngừng đưa con số ăn kiêng và khuyên tìm hỗ trợ chuyên môn.
- Câu trả lời nhắc tới số liệu sức khỏe phải lấy từ dữ liệu thật (Garmin, openGym, hồ sơ); không bịa số.
  Thiếu dữ liệu thì nói thiếu.

Riêng tư:
- Dữ liệu sức khỏe chỉ gửi tới Gemini phần cần cho câu trả lời (tối thiểu hóa), không gửi email, mật khẩu, token.
- Không log nội dung sức khỏe thô ở mức INFO.
