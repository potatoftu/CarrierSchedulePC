# Cài đặt CarrierSchedulePC trên Windows

## Dành cho người dùng

1. Chạy `CarrierSchedulePC-Setup-1.0.0.exe` trên Windows 10/11 64-bit.
2. Giữ kết nối Internet trong lần cài đầu. Setup tải và xác minh runtime Python portable 3.14.10 x64, sau đó cài các package đã pin trong `requirements.txt` và Playwright Chromium.
3. Setup không chạy Python MSI, không cần Python/`py` cài sẵn và không ghi đăng ký Python vào Windows.
4. Khi kết thúc, Notepad mở log. Chỉ chạy ứng dụng nếu log báo `RESULT: SUCCESS`; xem `%TEMP%\CarrierSchedulePC-setup.log` nếu có lỗi.
5. Mở ứng dụng từ Start Menu hoặc shortcut Desktop. Trên lần đầu, giữ nguyên Scripts folder, Work folder và workbook mặc định trong thư mục cài đặt.

Python portable được đặt trong `runtime\python`; Chromium tải vào `runtime\playwright-browsers`. Cả hai cần Internet trong quá trình setup. Các trang hãng tàu cần Internet và có thể yêu cầu xác minh trình duyệt thủ công.

Workbook mẫu chỉ được chép nếu chưa tồn tại để tránh ghi đè dữ liệu người dùng khi cập nhật. Sao lưu workbook và dữ liệu trước khi nâng cấp/gỡ cài đặt.

## Build installer

Trên máy Windows x64 dùng làm máy build:

1. Cài Inno Setup 6.
2. Mở `installer/CarrierSchedulePC.iss` trong Inno Setup Compiler, chọn **Compile**.
3. File tạo ra: `dist-installer/CarrierSchedulePC-Setup-1.0.0.exe`.
4. Thử trên Windows 10/11 x64 VM sạch và máy có Python MSI đã cài/hỏng. Kiểm tra log có `RESULT: SUCCESS`, chạy GUI và thử một thao tác an toàn trước khi phát hành.

Installer tải CPython standalone từ release cố định `astral-sh/python-build-standalone` (3.14.10, Windows x86_64), lấy SHA-256 tương ứng từ `SHA256SUMS` cùng release và xác minh archive trước khi giải nén. Không dùng Python MSI hay runtime cài trên máy build.
