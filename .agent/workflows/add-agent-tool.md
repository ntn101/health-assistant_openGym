---
description: Thêm một tool mới cho agent Gemini (đọc hoặc ghi) đúng chuẩn registry, xác nhận và test
---

Đầu vào: tên tool và việc nó làm.

1. Đọc skill `gemini-agent` (mục Tool registry) và rule `50-gemini-usage`.
2. Xác định loại: **đọc** (chạy ngay) hay **ghi** (bắt buộc qua `pending_action` + nút xác nhận, ADR-004).
3. Viết pydantic model cho tham số và kết quả. Mô tả tool bằng tiếng Anh: làm gì, khi nào dùng, khi nào KHÔNG dùng.
4. Đăng ký trong `app/agent/tools.py` (allowlist), cài đặt trong service tương ứng (không gọi mạng trực tiếp trong tools.py).
5. Test: tham số hợp lệ/không hợp lệ; với tool ghi, test rằng gọi từ model chỉ tạo pending_action, không ghi thật.
6. Cập nhật danh sách tool trong skill `gemini-agent` và system prompt nếu cần.
7. Chạy ruff, mypy, pytest.
