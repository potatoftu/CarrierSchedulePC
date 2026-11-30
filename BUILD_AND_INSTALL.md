# Cài đặt CarrierSchedulePC trên Windows mới

## Dành cho người dùng

1. Tải `CarrierSchedulePC-Setup-1.0.0.exe` từ mục **Releases** trên GitHub.
2. Mở file installer, chọn thư mục cài đặt (hoặc giữ mặc định), rồi bấm **Next** đến khi hoàn tất.
3. Giữ máy kết nối Internet trong lúc cài. Installer tự cài Python riêng cho ứng dụng, các thư viện trong `requirements.txt` và trình duyệt Chromium của Playwright; không yêu cầu cài Python/winget thủ công.
4. Mở **CarrierSchedulePC** từ Start Menu. Có thể chọn tạo biểu tượng Desktop trong bước cài đặt.

Installer hiện dành cho Windows 10/11 64-bit. Các hãng tàu có thể yêu cầu Internet, Chrome/Chromium và đôi khi xác minh tương tác trong trình duyệt. Mỗi máy chỉ cần cài một lần; chạy lại installer để sửa/cập nhật chương trình.

**Lưu ý dữ liệu:** workbook mẫu chỉ được chép khi chưa có file cùng tên, để tránh ghi đè lịch trình người dùng khi cập nhật. Sao lưu thư mục cài đặt hoặc workbook trước khi cập nhật. Khi gỡ ứng dụng, Python runtime riêng của ứng dụng được xóa; workbook, profile trình duyệt, log và dữ liệu chạy do người dùng tạo được giữ lại.

## Tạo file installer duy nhất

Trên máy Windows x64 dùng làm máy build:

1. Cài **Inno Setup 6**.
2. Mở `installer/CarrierSchedulePC.iss` bằng Inno Setup Compiler và chọn **Compile**.
3. Lấy file tạo ra tại `dist-installer/CarrierSchedulePC-Setup-1.0.0.exe`.
4. Thử cài file đó trên Windows VM sạch (không cài Python trước), kiểm tra mở GUI và chạy thử trước khi tải lên GitHub Releases.

Installer được tạo ra đóng gói chương trình và tự tải/cài Python 3.12.10 từ python.org sau khi người dùng bấm Next. Installer kiểm tra SHA-256 và chữ ký số của bộ cài Python trước khi chạy. Các package Python và Playwright Chromium được tải trong quá trình cài, do đó **file installer duy nhất vẫn cần Internet** và dung lượng tải về sau khi chạy có thể đáng kể. Hiện tại installer không đóng gói sẵn toàn bộ Python, thư viện và trình duyệt ngoại tuyến.
