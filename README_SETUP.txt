CARRIER SCHEDULE RUNNER - COMPLETE LATEST PACKAGE (V2 - WITH CMA SCRIPT)
=============================================================================

Nội dung bộ gói:
1. Thư mục gốc:
   - cma.py: Script hãng tàu CMA CGM mới bổ sung (hỗ trợ parse_cma_html cho schedule_common.py và chạy trình duyệt nodriver).
   - Schedule_GUI.pyw: Phiên bản GUI mới nhất (hỗ trợ ONE, MSK, EMC, WHL, MATSON, HEDE, MSC, ZIM, CMA và profile cma_profile).
   - all.py: Đã bổ sung CMA vào danh sách chạy tự động.
   - schedule_common.py (bản đầy đủ 28.553 bytes), one.py, msk.py, emc.py, whl.py, matson.py, hede.py, msc.py, zim.py, capture_site.py, capture_cma.py.
   - Schedule_template.xlsx, Commands_cheat_sheet.xlsx.
   - install_requirements.bat, clean_cache.bat, build_exe.bat, .gitignore.

2. Thư mục cma_debug_samples/:
   - cma_schedules_html.json, cma_page_raw.html, datadome_session.json (dữ liệu/session mẫu để tham khảo hoặc test).

Hướng dẫn cài đặt nhanh trên máy tính mới:
- Giải nén file ZIP vào một thư mục (ví dụ: C:\CarrierSchedule).
- Cài đặt Python 3 (nhớ tích chọn "Add Python to PATH" khi cài).
- Chạy file install_requirements.bat để cài các thư viện cần thiết (như playwright, nodriver, beautifulsoup4, openpyxl, pdfplumber...).
- Chạy trình cài đặt browser của Playwright nếu cần: py -m playwright install chromium
- Mở file Schedule_GUI.pyw (hoặc chạy py cma.py / py all.py) để sử dụng.
