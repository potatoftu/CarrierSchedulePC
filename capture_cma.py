import asyncio
import json
import re
from bs4 import BeautifulSoup
import nodriver as uc
from nodriver import cdp

API_OUTPUT_FILE = "cma_schedules_api.json"
HTML_OUTPUT_FILE = "cma_schedules_html.json"
RAW_HTML_FILE = "cma_page_raw.html"
COOKIE_FILE = "datadome_session.json"

captured_api_responses = []
pending_requests = {}


def parse_schedules_from_html(html_content: str) -> dict:
    """
    Bóc tách dữ liệu lịch tàu từ HTML theo nhiều tầng:
    1. Embedded JSON state trong thẻ <script> (nếu web dùng SPA/Hydration)
    2. Dữ liệu dạng bảng <table>
    3. Dữ liệu dạng danh sách/thẻ (cards/rows) chứa thông tin tàu, chuyến, ngày đi/đến
    """
    soup = BeautifulSoup(html_content, "html.parser")
    extracted = {
        "page_title": soup.title.string.strip() if soup.title and soup.title.string else "",
        "embedded_json_scripts": [],
        "tables": [],
        "schedule_cards": [],
        "raw_schedule_lines": []
    }

    # --- TẦNG 1: Tìm dữ liệu JSON nhúng sẵn trong thẻ <script> ---
    for script in soup.find_all("script"):
        script_type = (script.get("type") or "").lower()
        text = script.string or ""
        if script_type in ["application/json", "application/ld+json"] and text.strip():
            try:
                extracted["embedded_json_scripts"].append(json.loads(text))
            except Exception:
                pass
        elif any(kw in text.lower() for kw in ["voyage", "vessel", "departure", "routing", "transit"]):
            # Trích xuất các object JSON lớn nếu nằm trong biến JS
            matches = re.findall(r'(\{.*"voyage".*\}|\[.*"vessel".*\])', text, re.IGNORECASE)
            for m in matches[:5]:
                try:
                    extracted["embedded_json_scripts"].append(json.loads(m))
                except Exception:
                    pass

    # --- TẦNG 2: Bóc toàn bộ các bảng <table> trên trang ---
    for idx, table in enumerate(soup.find_all("table")):
        headers = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        rows = []
        for tr in table.find_all("tr"):
            cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
            if cells and any(cells):
                rows.append(cells)
        if rows:
            extracted["tables"].append({
                "table_index": idx,
                "headers": headers,
                "rows": rows
            })

    # --- TẦNG 3: Bóc các thẻ/khối kết quả lịch tàu (Div/Article/Li) ---
    # Tìm các container có class hoặc thuộc tính liên quan đến schedule / routing / result / card
    candidate_blocks = soup.find_all(
        lambda tag: tag.name in ["div", "article", "li", "section"]
        and tag.get("class")
        and any(
            kw in " ".join(tag.get("class")).lower()
            for kw in ["schedule", "routing", "result", "voyage", "itinerary", "solution", "journey"]
        )
    )

    seen_texts = set()
    for block in candidate_blocks:
        text_block = block.get_text(" | ", strip=True)
        # Lọc các khối có độ dài hợp lý và chứa từ khóa đặc trưng của lịch tàu biển
        if 40 <= len(text_block) <= 1500 and text_block not in seen_texts:
            if any(kw in text_block.lower() for kw in ["vessel", "voyage", "transit", "days", "departure", "arrival", "etd", "eta", "service"]):
                seen_texts.add(text_block)
                extracted["schedule_cards"].append({
                    "classes": " ".join(block.get("class", [])),
                    "text_separated": text_block,
                    "lines": [line.strip() for line in block.stripped_strings]
                })

    # --- TẦNG 4: Trích xuất text sạch theo từng dòng tại khu vực nội dung chính ---
    main_area = soup.find("main") or soup.body
    if main_area:
        all_lines = [line.strip() for line in main_area.stripped_strings if len(line.strip()) > 1]
        extracted["raw_schedule_lines"] = all_lines

    return extracted


async def capture_cma_schedules():
    print("[1/4] Đang khởi động trình duyệt chống phát hiện...")
    browser = await uc.start(
        headless=False,
        lang="en-US"
    )
    
    tab = await browser.get("about:blank")
    await tab.send(cdp.network.enable())

    # 1. Lắng nghe gói tin Network API
    async def on_response_received(event: cdp.network.ResponseReceived):
        url = event.response.url
        mime = event.response.mime_type.lower()
        if "cma-cgm.com" in url and "json" in mime:
            if not any(ignore in url.lower() for ignore in ["getallplaces", "localization", "menu", "config", "analytics"]):
                pending_requests[event.request_id] = {
                    "url": url,
                    "status": event.response.status
                }

    async def on_loading_finished(event: cdp.network.LoadingFinished):
        req_id = event.request_id
        if req_id in pending_requests:
            req_info = pending_requests.pop(req_id)
            url = req_info["url"]
            try:
                body, _ = await tab.send(cdp.network.get_response_body(req_id))
                data = json.loads(body)
                print(f"[+] [API] Bắt được JSON ({req_info['status']}): {url}")
                captured_api_responses.append({
                    "url": url,
                    "status": req_info["status"],
                    "data": data
                })
            except Exception as e:
                print(f"[!] [API] Bỏ qua {url}: {e}")

    tab.add_handler(cdp.network.ResponseReceived, on_response_received)
    tab.add_handler(cdp.network.LoadingFinished, on_loading_finished)

    print("[2/4] Đang truy cập trang lịch tàu CMA CGM...")
    await tab.get("https://www.cma-cgm.com/ebusiness/schedules")

    await asyncio.sleep(4)
    page_content = await tab.get_content()
    
    if "captcha-delivery.com" in page_content or "datadome" in page_content.lower():
        print("\n[!] CẢNH BÁO: DataDome yêu cầu xác minh!")
        print(">>> Vui lòng kéo thanh trượt CAPTCHA trên cửa sổ Chrome vừa mở...")
        for _ in range(60):
            await asyncio.sleep(1)
            content = await tab.get_content()
            if "captcha-delivery.com" not in content:
                print("[+] Đã vượt qua DataDome thành công!")
                break

    print("\n[3/4] Sẵn sàng thao tác!")
    print(">>> 1. Nhập điểm đi (Origin) và điểm đến (Destination) trên trình duyệt.")
    print(">>> 2. Bấm SEARCH và đợi kết quả hiển thị đầy đủ trên màn hình (nếu có nút 'Show more' / 'Details', có thể bấm mở rộng để bóc đủ dữ liệu).")
    
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        None,
        input,
        "\n>>> KHI BẢNG LỊCH TÀU ĐÃ HIỆN TRÊN WEB, NHẤN [ENTER] TẠI ĐÂY ĐỂ BÓC DỮ LIỆU... "
    )

    print("\n[4/4] Đang trích xuất đồng thời dữ liệu API và HTML...")

    # --- LƯU KẾT QUẢ 1: DỮ LIỆU JSON API ---
    if captured_api_responses:
        with open(API_OUTPUT_FILE, "w", encoding="utf-8") as f:
            json.dump(captured_api_responses, f, ensure_ascii=False, indent=2)
        print(f"[OK] [API] Đã lưu {len(captured_api_responses)} gói JSON API vào '{API_OUTPUT_FILE}'.")
    else:
        print("[!] [API] Không có gói JSON API nào được trả về.")

    # --- LƯU KẾT QUẢ 2: BÓC DỮ LIỆU TỪ DOM / HTML ---
    # Lấy HTML đã render hoàn chỉnh trên DOM (bao gồm cả nội dung sinh ra bởi JavaScript)
    rendered_html = await tab.evaluate("document.documentElement.outerHTML")
    
    with open(RAW_HTML_FILE, "w", encoding="utf-8") as f:
        f.write(rendered_html)
    print(f"[OK] [HTML] Đã lưu mã nguồn HTML thô vào '{RAW_HTML_FILE}'.")

    parsed_html_data = parse_schedules_from_html(rendered_html)
    with open(HTML_OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(parsed_html_data, f, ensure_ascii=False, indent=2)
    
    print(
        f"[OK] [HTML] Đã bóc tách HTML ra '{HTML_OUTPUT_FILE}' "
        f"(Tìm thấy: {len(parsed_html_data['tables'])} bảng, "
        f"{len(parsed_html_data['schedule_cards'])} khối lịch trình, "
        f"{len(parsed_html_data['embedded_json_scripts'])} script JSON)."
    )

    # --- LƯU KẾT QUẢ 3: COOKIE DATADOME ---
    cookies = await browser.cookies.get_all()
    datadome_cookie = next((c.value for c in cookies if c.name == "datadome"), None)
    user_agent = await tab.evaluate("navigator.userAgent")
    
    if datadome_cookie:
        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "datadome": datadome_cookie,
                "user_agent": user_agent
            }, f, indent=2)
        print(f"[OK] [SESSION] Đã lưu cookie 'datadome' vào '{COOKIE_FILE}'.")

    browser.stop()


if __name__ == "__main__":
    uc.loop().run_until_complete(capture_cma_schedules())