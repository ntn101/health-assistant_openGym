---
trigger: always_on
---

# Giao thức bộ nhớ dự án

Antigravity tự sinh Knowledge Items, nhưng bộ nhớ chính thức của dự án là các file trong `docs/memory/`
(để mang được giữa các máy và để người dùng đọc, sửa được).

Đầu phiên (hoặc khi người dùng gõ /start-session):
1. Đọc `docs/memory/PROJECT_MEMORY.md`, `DECISIONS.md`, `PROGRESS.md`.
2. Tóm tắt cho người dùng trong 3–5 dòng: phase hiện tại, việc dở dang, bước tiếp theo bạn đề xuất.
Trong phiên:
- Phát hiện sự thật mới đã kiểm chứng (ví dụ tên hàm thật của thư viện, schema tool openGym, giới hạn API):
  thêm vào mục phù hợp của PROJECT_MEMORY.md, và gạch khỏi mục "Cần kiểm chứng" nếu có.
- Đưa ra quyết định kiến trúc mới (thư viện mới, đổi cấu trúc, đổi luồng dữ liệu): KHÔNG tự quyết.
  Đề xuất dạng ADR, hỏi người dùng, được đồng ý mới ghi vào DECISIONS.md.

Cuối phiên (hoặc khi người dùng gõ /end-session, hoặc trước khi dừng sau một việc lớn):
1. Cập nhật mục "Trạng thái hiện tại" trong PROJECT_MEMORY.md.
2. Đánh dấu `[x]` trong PROGRESS.md chỉ cho mục đã đạt tiêu chí nghiệm thu.
3. Thêm một dòng vào "Nhật ký phiên": `YYYY-MM-DD | phase | đã làm | còn dở | bước tiếp`.

Quy tắc ghi:
- Ngắn, gạch đầu dòng, có đường dẫn file khi liên quan. Không chép nguyên code vào memory.
- Không bao giờ ghi bí mật (token, mật khẩu, khóa API, số liệu sức khỏe thật) vào memory.
- Không xóa nội dung của người dùng trong memory; nếu thấy sai, đánh dấu và hỏi.
