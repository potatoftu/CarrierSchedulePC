"""
cma.py - CMA CGM schedules -> route sheets.  Needs schedule_common.py in the same folder.

Uses nodriver (undetected Chrome CDP) with cookie persistence (datadome_session.json) so DataDome
verification is kept across runs without locking a Chrome profile folder inside Dropbox/OneDrive.
Fills and submits CMA CGM's schedule search form natively in the browser and parses sailings +
CY / SI cut-offs into Schedule_template.xlsx.

For LAX it searches both Los Angeles (USLAX) and Long Beach (USLGB) (both count as LAX).

Run:
    py cma.py                       (all routes in ROUTE_RULES)
    py cma.py --pol HCM --pod LAX   (only HCM -> LAX)
    py cma.py --pol HPH --weeks 4 --dry-run
"""

import asyncio
import json
import random
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from bs4 import BeautifulSoup
import schedule_common as sc

CARRIER = "CMA"
PAGE_URL = "https://www.cma-cgm.com/ebusiness/schedules"
COOKIE_FILE = Path("datadome_session.json")

# Khớp với sheet Ref trong Schedule_template.xlsx (HCM tìm từ Ho Chi Minh City -> POL Vũng Tàu)
PORTS = {
    "HPH": ("VNHPH", "HAIPHONG ; VN ; VNHPH"),
    "DAD": ("VNDAD", "DA NANG ; VN ; VNDAD"),
    "HCM": ("VNSGN", "HO CHI MINH CITY ; VN ; VNSGN"),
    "LAX": ("USLAX", "LOS ANGELES, CA ; US ; USLAX"),
    "LGB": ("USLGB", "LONG BEACH, CA ; US ; USLGB"),
    "NYC": ("USNYC", "NEW YORK, NY ; US ; USNYC"),
    "SAV": ("USSAV", "SAVANNAH, GA ; US ; USSAV"),
    "HOU": ("USHOU", "HOUSTON, TX ; US ; USHOU"),
    "BAL": ("USBAL", "BALTIMORE, MD ; US ; USBAL"),
    "MIA": ("USMIA", "MIAMI, FL ; US ; USMIA"),
}

# Tìm tuyến LAX sẽ quét cả Los Angeles và Long Beach (gộp chung vào sheet LAX)
ALSO_SEARCH = {"LAX": ["LAX", "LGB"]}

# False = direct only, True = direct + transshipment
ROUTE_RULES = {
    ("HPH", "LAX"): True,
    ("HPH", "NYC"): True,
    ("HPH", "SAV"): True,
    ("HPH", "BAL"): True,
    ("HPH", "HOU"): True,
    ("HPH", "MIA"): True,

    ("HCM", "LAX"): False,
    ("HCM", "NYC"): False,
    ("HCM", "SAV"): False,
    ("HCM", "BAL"): True,
    ("HCM", "HOU"): True,
    ("HCM", "MIA"): True,
}

DATE_RE = re.compile(r"\b(\d{1,2}-[A-Za-z]{3}-\d{4})\b")
DT_RE = re.compile(r"\b(\d{1,2}-[A-Za-z]{3}-\d{4}),?\s+(\d{1,2}:\d{2}\s*[AP]M|\d{1,2}:\d{2})\b", re.I)


def p_date(text: str):
    m = DATE_RE.search(str(text or ""))
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1).title(), "%d-%b-%Y")
    except ValueError:
        return None


def p_dt(text: str):
    s = str(text or "").strip()
    m = DT_RE.search(s)
    if m:
        raw = f"{m.group(1).title()} {m.group(2).upper().strip()}"
        for fmt in ("%d-%b-%Y %I:%M %p", "%d-%b-%Y %I:%M%p", "%d-%b-%Y %H:%M"):
            try:
                return datetime.strptime(raw, fmt)
            except ValueError:
                pass
    return p_date(s)


def short_service(raw_svc: str) -> str:
    """'Pearl AS1 Pendulum Service (PEARLAS1)' -> 'PEARLAS1'"""
    s = str(raw_svc or "").strip()
    m = re.search(r"\(([^()]+)\)\s*$", s)
    return sc.norm(m.group(1) if m else s)


def is_blocked_html(html_text: str) -> bool:
    low = (html_text or "").lower()
    return (
        "captcha-delivery.com" in low
        or "why is this step needed?" in low
        or "access is temporarily restricted" in low
        or "something about the behavior of your browser" in low
    )


def has_schedule_form(html_text: str) -> bool:
    low = (html_text or "").lower()
    return ("autocompletepol" in low or "routing-finder" in low) and not is_blocked_html(html_text)


def parse_cma_html(html_text: str, my_pol: str, my_pod: str, include_ts: bool, start, end) -> list:
    """
    Bóc tách các thẻ kết quả (.card-route-horizontal) từ HTML trả về của
    POST /ebusiness/schedules/routing-finder.
    - ETD lấy theo chặng POL (ví dụ Vung Tau, VN khi tìm từ Ho Chi Minh City, VN).
    - SI cut-off và CY (Port) cut-off lấy từ bảng 'Applicable Cut-off dates' trong Display details.
    """
    soup = BeautifulSoup(html_text or "", "html.parser")
    rows = []

    all_cards = soup.select(".card-route-horizontal")
    cards = [c for c in all_cards if not c.find_parent(class_="card-route-horizontal")]

    for card in cards:
        lines = [re.sub(r"\s+", " ", t).strip() for t in card.stripped_strings if t.strip()]
        if not lines or "Voyage Ref." not in lines:
            continue

        # 1. Thu thập các cặp <dt> / <dd> (Main vessel, Service, Voyage Ref., Port Cut-off...)
        dt_dd = {}
        for dt in card.find_all("dt"):
            k = re.sub(r"\s+", " ", dt.get_text(" ", strip=True)).strip()
            dd = dt.find_next_sibling("dd")
            if k and dd:
                v = re.sub(r"\s+", " ", dd.get_text(" ", strip=True)).strip()
                if v and k not in dt_dd:
                    dt_dd[k] = v

        # 2. Thu thập bảng Cut-off chi tiết trong Display details (.cut-off--title + ul/li)
        cutoffs = {}
        cutoff_title = card.find(class_="cut-off--title")
        if cutoff_title:
            ul = cutoff_title.find_next_sibling("ul")
            if ul:
                for li in ul.find_all("li", recursive=False):
                    label = "".join(t for t in li.find_all(string=True, recursive=False)).strip().lower()
                    span = li.find("span")
                    span_txt = span.get_text(" ", strip=True) if span else li.get_text(" ", strip=True)
                    if label and span_txt:
                        cutoffs[label] = span_txt

        # 3. Tách phần Summary (trước "Display details") và lấy ngày tại POL (Vũng Tàu) -> POD
        cut_idx = lines.index("Display details") if "Display details" in lines else len(lines)
        sum_lines = lines[:cut_idx]

        stops = []
        cur_date = None
        for idx, tok in enumerate(sum_lines):
            d = p_date(tok)
            if d and "," in tok:
                cur_date = d
                continue
            up = tok.upper()
            if up in ("POL", "POD", "T/S", "TRANSSHIPMENT", "TRANSHIPMENT", "TS"):
                port_name = sum_lines[idx + 1] if idx + 1 < len(sum_lines) else ""
                port_clean = port_name.split(",")[0].strip().title()
                stops.append({"type": up, "date": cur_date, "port": port_clean})

        pol_stop = next((s for s in stops if s["type"] == "POL"), None)
        pod_stop = next((s for s in stops if s["type"] == "POD"), None)
        if not pol_stop or not pod_stop or not pol_stop["date"] or not pod_stop["date"]:
            continue

        etd = pol_stop["date"]
        eta = pod_stop["date"]
        if etd.date() < start or etd.date() > end:
            continue

        # 4. Xác định Direct vs Transshipment & gom danh sách tàu / chuyến / service từng chặng
        ts_stops = [s["port"] for s in stops if s["type"] not in ("POL", "POD") and s["port"]]
        has_direct_badge = any(tok.lower() == "direct" for tok in sum_lines)
        direct = has_direct_badge and not ts_stops
        if not direct and not include_ts:
            continue

        detail_lines = lines[cut_idx:]
        vessels, services = [], []
        for idx, tok in enumerate(detail_lines):
            if tok == "Vessel" and idx + 1 < len(detail_lines):
                v_name = sc.norm(detail_lines[idx + 1])
                svc_raw, voy_ref = "", ""
                for j in range(idx + 2, min(idx + 10, len(detail_lines))):
                    if detail_lines[j] == "Service" and j + 1 < len(detail_lines):
                        svc_raw = short_service(detail_lines[j + 1])
                    elif detail_lines[j] == "Voyage Ref." and j + 1 < len(detail_lines):
                        voy_ref = sc.norm(detail_lines[j + 1])
                        break
                leg_vsl = f"{v_name} {voy_ref}".strip()
                if leg_vsl and leg_vsl not in vessels:
                    vessels.append(leg_vsl)
                if svc_raw and svc_raw not in services:
                    services.append(svc_raw)

        if not vessels:
            v_name = sc.norm(dt_dd.get("Main vessel", ""))
            voy_ref = sc.norm(dt_dd.get("Voyage Ref.", ""))
            if v_name:
                vessels.append(f"{v_name} {voy_ref}".strip())
        if not services and dt_dd.get("Service"):
            services.append(short_service(dt_dd["Service"]))

        if not vessels:
            continue

        service = "+".join(services)
        vessel_str = " + ".join(vessels) + (f" / {service}" if service else "")
        ts_port = "direct" if direct else (", ".join(dict.fromkeys(ts_stops)) or "transit")

        # 5. Cut-off times từ Display details: Port (CY) và SI (Documentation)
        cy = p_dt(cutoffs.get("port") or dt_dd.get("Port Cut-off"))
        si = p_dt(cutoffs.get("si"))

        rows.append({
            "pol": my_pol,
            "pod": my_pod,
            "vessel": vessel_str,
            "etd": sc.day(etd),
            "eta": sc.day(eta),
            "cy": cy,
            "si": si,
            "ts_port": ts_port,
            "service": service,
        })

    return sc.dedupe_sort(rows)


async def load_saved_cookies(browser):
    """Nạp cookie DataDome đã lưu từ lần chạy trước (nếu có)."""
    if not COOKIE_FILE.exists():
        return
    try:
        from nodriver import cdp
        data = json.loads(COOKIE_FILE.read_text(encoding="utf-8"))
        cookies = data.get("cookies") or ({} if "datadome" not in data else {"datadome": data["datadome"]})
        tab = browser.main_tab
        for name, val in cookies.items():
            if val:
                await tab.send(cdp.network.set_cookie(
                    name=name, value=val, domain=".cma-cgm.com", path="/"
                ))
    except Exception:
        pass


async def save_cookies(browser):
    """Lưu lại cookie phiên làm việc sau khi vượt DataDome."""
    try:
        cookies = await browser.cookies.get_all()
        cookie_dict = {c.name: c.value for c in cookies if "cma-cgm" in (c.domain or "")}
        if cookie_dict:
            COOKIE_FILE.write_text(json.dumps({"cookies": cookie_dict}, indent=2), encoding="utf-8")
    except Exception:
        pass


async def safe_get_html(browser, fallback_tab):
    """Luôn đọc HTML từ tab active hiện tại của browser (tránh lỗi stale tab sau reload)."""
    tab = browser.main_tab or fallback_tab
    try:
        return tab, await tab.evaluate("document.documentElement ? document.documentElement.outerHTML : ''")
    except Exception:
        try:
            return tab, await tab.get_content()
        except Exception:
            return tab, ""


async def wait_ready(browser, tab, interactive: bool, timeout_sec: int = 120):
    """
    Đợi trang CMA CGM vượt qua DataDome VÀ tải xong form tìm kiếm (#AutoCompletePOL).
    Trả về (tab_mới_nhất, True/False).
    """
    warned = False
    for _ in range(timeout_sec):
        tab, html_text = await safe_get_html(browser, tab)
        if has_schedule_form(html_text):
            if warned:
                print("    [+] DataDome verified! Waiting 3s for page scripts...")
            await asyncio.sleep(3)
            await save_cookies(browser)
            return browser.main_tab or tab, True

        if is_blocked_html(html_text):
            if "access is temporarily restricted" in html_text.lower():
                print("    [!] CMA CGM temporarily restricted this IP. Wait or change network before retrying.")
                return tab, False
            if not warned:
                if not interactive:
                    print("    DataDome verification required (cannot solve in --headless mode).")
                    return tab, False
                print("    >>> DataDome check detected! Please slide the verification in Chrome...")
                warned = True

        await asyncio.sleep(1)
    return tab, False


async def submit_search_form(browser, tab, o_desc: str, d_desc: str, start, weeks: int, interactive: bool):
    """
    Điền trực tiếp Form tìm kiếm trên trang CMA CGM và submit tự nhiên như người dùng thật,
    sau đó đợi trang /routing-finder render xong kết quả.
    """
    search_date = start.strftime("%d-%b-%Y")
    search_weeks = str(min(max(1, weeks), 10))

    for attempt in range(2):
        tab = browser.main_tab or tab
        tab, cur_html = await safe_get_html(browser, tab)

        if not has_schedule_form(cur_html):
            tab = await browser.get(PAGE_URL)
            await asyncio.sleep(3)
            tab, ok = await wait_ready(browser, tab, interactive)
            if not ok:
                return tab, None

        fill_and_submit_js = f"""
        (() => {{
            const form = document.querySelector('form[action*="routing-finder"]');
            if (!form) return "NO_FORM";

            const setVal = (sel, val) => {{
                const el = form.querySelector(sel) || document.querySelector(sel);
                if (el) {{
                    el.value = val;
                    el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    el.dispatchEvent(new Event('change', {{ bubbles: true }}));
                }}
            }};

            setVal('#ActualPOLDescription', {json.dumps(o_desc)});
            setVal('#AutoCompletePOL', {json.dumps(o_desc)});
            setVal('#ActualPODDescription', {json.dumps(d_desc)});
            setVal('#AutoCompletePOD', {json.dumps(d_desc)});
            setVal('#ActualPOLType', 'Port');
            setVal('#ActualPODType', 'Port');
            setVal('#cargoEquipmentType', 'DRY');
            setVal('#cargoContainerSize', '40ST');
            setVal('#cargoCommodityHazardous', 'false');
            setVal('#IsDeparture', 'True');
            setVal('#datepicker', {json.dumps(search_date)});
            setVal('#field', {json.dumps(search_weeks)});

            window.__cma_old_page = true;
            const btn = document.getElementById('searchSchedules');
            if (btn) {{
                btn.click();
            }} else {{
                form.submit();
            }}
            return "SUBMITTED";
        }})()
        """

        try:
            res = await tab.evaluate(fill_and_submit_js)
        except Exception as e:
            print(f"    form submit warning ({type(e).__name__}), retrying...")
            await asyncio.sleep(2)
            continue

        if res != "SUBMITTED":
            tab = await browser.get(PAGE_URL)
            await asyncio.sleep(3)
            continue

        await asyncio.sleep(2.5)
        for _ in range(45):
            await asyncio.sleep(1)
            tab = browser.main_tab or tab
            try:
                is_old = await tab.evaluate("Boolean(window.__cma_old_page)")
            except Exception:
                continue

            if is_old:
                continue

            tab, html_text = await safe_get_html(browser, tab)
            if not html_text or len(html_text) < 500:
                continue

            if is_blocked_html(html_text):
                if attempt == 0 and interactive:
                    print("    DataDome check appeared after Search — please complete it in Chrome...")
                    tab, ok = await wait_ready(browser, tab, interactive)
                    if ok:
                        break
                return tab, None

            low = html_text.lower()
            if (
                "card-route-horizontal" in low
                or "schedule results" in low
                or "no result" in low
                or "no schedule" in low
                or "no routing" in low
            ):
                await save_cookies(browser)
                return tab, html_text

    return tab, None


async def async_main(args, xlsx, routes, accept_ts, start, end):
    try:
        import nodriver as uc
    except ImportError:
        sys.exit("nodriver missing. Run: pip install nodriver beautifulsoup4 openpyxl")

    raw = Path("raw_CMA")
    raw.mkdir(exist_ok=True)
    results, failed = {}, []

    print("Opening CMA CGM website via nodriver...")
    browser = await uc.start(headless=args.headless, lang="en-US")

    try:
        tab = await browser.get("about:blank")
        await load_saved_cookies(browser)

        tab = await browser.get(PAGE_URL)
        await asyncio.sleep(3)

        tab, ok = await wait_ready(browser, tab, not args.headless)
        if not ok:
            print("    BLOCKED by DataDome. Wait a bit or check your network/IP before retrying.")
            return 3

        first = True
        for my_pol, my_pod in routes:
            ts = accept_ts((my_pol, my_pod))
            print(f"\n{my_pol} -> {my_pod}  [{sc.mode_text(ts)}]")
            if my_pol not in PORTS or my_pod not in PORTS:
                print("    port not in PORTS list, skipped")
                failed.append((my_pol, my_pod))
                continue

            all_rows, route_failed = [], False
            for k, pod_key in enumerate(ALSO_SEARCH.get(my_pod, [my_pod])):
                if not first:
                    await asyncio.sleep(args.pause + random.uniform(1.0, 2.5))
                first = False

                o_spec, d_spec = PORTS[my_pol], PORTS[pod_key]
                print(f"    searching {o_spec[0]} -> {d_spec[0]}")
                tab, html_text = await submit_search_form(
                    browser, tab, o_spec[1], d_spec[1], start, args.weeks, not args.headless
                )
                if html_text is None:
                    if k > 0:
                        print(f"    {d_spec[0]} search did not work - keeping the other results.")
                        continue
                    route_failed = True
                    break

                (raw / f"{my_pol}_{pod_key}_{datetime.now():%Y%m%d_%H%M%S}.html").write_text(
                    html_text, encoding="utf-8"
                )
                rows = parse_cma_html(html_text, my_pol, my_pod, ts, start, end)
                print(f"    {len(rows)} sailing(s) kept")
                all_rows += rows

            if route_failed:
                print("    not all searches for this route worked - existing CMA rows kept.")
                failed.append((my_pol, my_pod))
                continue

            rows = sc.dedupe_sort(all_rows)
            if len(all_rows) > len(rows):
                print(
                    f"    {len(all_rows) - len(rows)} sailing(s) found in both Los Angeles and Long Beach "
                    "- each written once."
                )
            sc.print_rows(rows)
            results[(my_pol, my_pod)] = rows
    finally:
        try:
            browser.stop()
        except Exception:
            pass

    return sc.finish(args, xlsx, CARRIER, results, failed)


def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    ap.add_argument("--profile", default="cma_profile", help="Unused (kept for CLI compatibility)")
    ap.add_argument("--from-raw", help="Parse a saved raw_CMA HTML file instead of opening the website")
    args = ap.parse_args()
    xlsx = sc.check_workbook(args)
    routes, accept_ts, start = sc.select_routes(args, CARRIER, ROUTE_RULES)
    if not routes:
        return 0
    end = start + timedelta(days=7 * args.weeks)

    if args.from_raw:
        html_text = Path(args.from_raw).read_text(encoding="utf-8")
        r0 = routes[0]
        rows = parse_cma_html(html_text, r0[0], r0[1], accept_ts(r0), start, end)
        sc.print_rows(rows)
        return sc.finish(args, xlsx, CARRIER, {r0: rows})

    import nodriver as uc
    return uc.loop().run_until_complete(async_main(args, xlsx, routes, accept_ts, start, end))


if __name__ == "__main__":
    sys.exit(main())