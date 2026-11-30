## CarrierSchedulePC

Ứng dụng Windows để thu thập và cập nhật lịch trình hãng tàu vào các sheet tuyến trong file Excel. Gồm giao diện `Schedule_GUI.pyw`, bộ script hãng tàu và workbook mẫu `Schedule_template.xlsx`.

### Cài đặt trên máy mới

Tải `CarrierSchedulePC-Setup-1.0.0.exe` từ **Releases**, chạy installer và bấm **Next**. Installer tự cài Python riêng cho ứng dụng, thư viện cần thiết và Playwright Chromium; không cần người dùng cài Python hoặc winget trước. Cần Windows 10/11 64-bit và kết nối Internet trong lúc cài.

Hướng dẫn build installer và lưu ý sao lưu/cập nhật nằm trong [`BUILD_AND_INSTALL.md`](BUILD_AND_INSTALL.md). File installer phải được build bằng Inno Setup 6 trên Windows x64 và thử trên máy Windows sạch trước khi phát hành.

### Thành phần

- Giao diện và điều phối: `Schedule_GUI.pyw`, `all.py`, `schedule_common.py`.
- Hãng tàu: ONE, MSK, EMC, WHL, MATSON, HEDE, MSC, ZIM và CMA.
- Công cụ chụp/bóc tách dữ liệu: `capture_site.py`, `capture_cma.py`, `carrier_capture.py`.
- Workbook mẫu: `Schedule_template.xlsx`; bảng lệnh: `Commands_cheat_sheet.xlsx`.

Một số website có thể yêu cầu mở trình duyệt và xác minh thủ công. Hãy sao lưu workbook trước khi chạy hoặc cập nhật phần mềm.
