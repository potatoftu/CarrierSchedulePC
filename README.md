## CarrierSchedulePC — Release Notes

### Tổng quan
Bản phát hành đóng gói bộ công cụ thu thập và cập nhật lịch trình hãng tàu vào các sheet tuyến trong file Excel (`Schedule_template.xlsx`), kèm giao diện điều khiển `Schedule_GUI.pyw`, script chạy hàng loạt `all.py` và tiện ích cài đặt/dọn dẹp.

### Điểm nổi bật trong bản này
* **Giao diện & điều phối thống nhất:**
  * `Schedule_GUI.pyw` hỗ trợ chọn hãng tàu, POL/POD, khoảng tuần (`--weeks`), chế độ tuyến (direct / transshipment), tìm kiếm log và quản lý profile trình duyệt (bao gồm `cma_profile`).
  * `all.py` chạy lần lượt các script hãng tàu và tổng hợp trạng thái từng hãng sau khi kết thúc.
  * `schedule_common.py` xử lý chung việc lọc cửa sổ ngày, giữ lại lịch cũ/ngoài cửa sổ, bảo toàn dữ liệu cước/hiệu lực trên từng dòng tàu khi cập nhật, và khôi phục từ dữ liệu raw khi cần.
* **Hỗ trợ đa hãng tàu & công cụ chụp dữ liệu:**
  * Các script hãng tàu: `one.py`, `msk.py`, `emc.py`, `whl.py`, `matson.py`, `hede.py`, `msc.py`, `zim.py`, và `cma.py`.
  * Các script hỗ trợ chụp/bóc tách dữ liệu: `capture_site.py`, `capture_cma.py`, `carrier_capture.py`.
* **File mẫu, tài liệu & script tiện ích:**
  * `Schedule_template.xlsx` và `Commands_cheat_sheet.xlsx`.
  * `install_requirements.bat`, `clean_cache.bat`, `build_exe.bat`, `README.md`, `README_SETUP.txt`, và `.gitignore`.

### Hướng dẫn cài đặt nhanh
1. Tải file `.zip` của bản release và giải nén vào một thư mục cố định (ví dụ: `C:\CarrierSchedulePC`).
2. Cài đặt **Python 3** (nhớ chọn **Add Python to PATH**).
3. Chạy `install_requirements.bat` để cài các thư viện phụ thuộc (và cài trình duyệt Playwright nếu cần bằng lệnh `py -m playwright install chromium`).
4. Mở `Schedule_GUI.pyw` (hoặc chạy trực tiếp `py all.py` / từng script hãng tàu qua dòng lệnh).

### Lưu ý khi sử dụng công khai
* File `.zip` đóng gói từ mã nguồn sạch sẽ, không kèm thư mục cache trình duyệt (`*_profile`, `browser_profile`), thư mục dữ liệu tạm (`raw_*`), thư mục build (`build/`, `dist/`) hay file phiên đăng nhập/cookie cá nhân.
* Với các hãng có cơ chế bảo vệ truy cập hoặc yêu cầu tương tác trình duyệt, hãy chạy ở chế độ hiển thị trình duyệt và thao tác xác minh khi cần.
```[cite: 17, 18, 20]

---

### Bản tiếng Anh gọn (tùy chọn đăng song song)

```markdown
## CarrierSchedulePC — Release Notes

### Highlights
* **GUI & Runner:** `Schedule_GUI.pyw`, `all.py`, and `schedule_common.py` for running carrier schedule updates, filtering routes/time windows, and writing results into `Schedule_template.xlsx`.
* **Carriers & Capture Tools:** Scripts for `ONE`, `MSK`, `EMC`, `WHL`, `MATSON`, `HEDE`, `MSC`, `ZIM`, and `CMA`, along with `capture_site.py`, `capture_cma.py`, and `carrier_capture.py`.
* **Templates & Helpers:** `Schedule_template.xlsx`, `Commands_cheat_sheet.xlsx`, `install_requirements.bat`, `clean_cache.bat`, `build_exe.bat`, `README.md`, `README_SETUP.txt`, and `.gitignore`.

### Quick Start
1. Download and extract the `.zip` archive to a dedicated folder (e.g., `C:\CarrierSchedulePC`).
2. Install **Python 3** (with **Add Python to PATH** enabled).
3. Run `install_requirements.bat` to install required packages (and `py -m playwright install chromium` if needed).
4. Launch `Schedule_GUI.pyw` or run scripts from the command line.
```[cite: 17, 18, 20]

---

### Mẹo nhỏ khi tạo Release trên GitHub
* Ở mục **Choose a tag**, đặt tên phiên bản rõ ràng (ví dụ `v1.0.0` hoặc `v2026.11.30`).
* Khi bấm **Publish release**, GitHub tự tạo thêm file zip/tar.gz từ mã nguồn của tag đó — bạn có thể đính kèm thêm file `.zip` tự đóng gói của riêng mình vào khung **Attach binaries** nếu muốn người tải có đúng cấu trúc đóng gói mong muốn.

Bạn dự định đặt tag phiên bản là gì (ví dụ `v1.0.0` hay theo ngày tháng) để mình chỉnh lại tiêu đề Release notes cho khớp?
