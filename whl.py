"""
whl.py - Wan Hai (WHL) schedules -> route sheets.  Needs schedule_common.py in the same folder.

Does what you do by hand on wanhai.com "Search by Port":
  country of origin VIETNAM -> port of departure -> country of destination UNITED STATES
  -> port of discharge -> Submit -> "ALL SERVICE DETAIL" -> reads the detail table.

Wan Hai sometimes shows a human check (hCaptcha) when the page opens. If so, complete it
in the browser window - the script waits for you. The browser profile (whl_profile) keeps
your session, so the check should not appear every time.

For LAX it searches both Los Angeles and Long Beach (both count as LAX).

Mapping: ETD = Departure Date | ETA = Arrival Date | CY cut off = Port Cut Off Date |
         SI/DOC cut off = not shown by Wan Hai (blank) | Transit port = T/S Port.

Run:
    py whl.py                       (all routes in ROUTE_RULES)
    py whl.py --pol HPH
"""

import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import schedule_common as sc

CARRIER = "WHL"
START_URL = "https://www.wanhai.com/views/skd/SkdByPort.xhtml?file_num=64835&parent_id=64834&top_file_num=64735"

# your code -> (Wan Hai country value, Wan Hai port value, port name shown in the table)
PORTS = {
    "HPH": ("VN", "VNHPH", "HAIPHONG"),
    "HCM": ("VN", "VNTCT", "CAI MEP"),          # Ref sheet: CAI MEP
    "LAX": ("US", "USLAX", "LOS ANGELES"),
    "LGB": ("US", "USLGB", "LONG BEACH"),
    "NYC": ("US", "USNYC", "NEW YORK"),
    "SAV": ("US", "USSAV", "SAVANNAH"),
}

# a route to LAX also searches Long Beach (both are accepted as LAX)
ALSO_SEARCH = {"LAX": ["LAX", "LGB"]}

# False = direct only, True = direct + transshipment     (edit to change)
ROUTE_RULES = {
    ("HPH", "LAX"): False,
    ("HPH", "NYC"): True,
    ("HPH", "SAV"): True,

    ("HCM", "LAX"): False,
    ("HCM", "NYC"): False,
    ("HCM", "SAV"): False,
}

READ_TABLE_JS = """
() => {
  const t = [...document.querySelectorAll('table')].find(t => /Port Cut Off/i.test(t.innerText));
  if (!t) return null;
  return [...t.querySelectorAll('tr')]
    .map(tr => [...tr.querySelectorAll(':scope > td')].map(td => td.innerText.trim()))
    .filter(r => r.length >= 8);
}
"""


def lines(s):
    return [l.strip() for l in str(s or "").replace("\r", "").split("\n") if l.strip()]


def p_date(s):
    try:
        return datetime.strptime(s.strip()[:10], "%Y/%m/%d")
    except (ValueError, AttributeError):
        return None


def p_dt(s):
    s = (s or "").strip()
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def leg(cell):
    """'2026/10/04\\nWAN HAI 328\\nW067\\n(CI7)' -> (date, vessel, voyage, service)"""
    l = lines(cell)
    l += [""] * (4 - len(l))
    return p_date(l[0]), l[1], l[2], l[3].strip("()")


def parse_table(table, my_pol, my_pod, include_ts, start, end, pod_key=None):
    rows, other_pod = [], 0
    want_pod = PORTS[pod_key or my_pod][2]
    for c in table:
        if want_pod not in c[4].upper():
            other_pod += 1                 # inland point or another port
            continue
        direct = c[7].strip().upper().startswith("DIRECT")
        if not direct and not include_ts:
            continue
        etd, v1, voy1, s1 = leg(c[2])
        eta, v2, voy2, s2 = leg(c[5])
        if not etd or not eta or etd.date() < start or etd.date() > end:
            continue
        if direct or (v1, voy1) == (v2, voy2):
            vessel, service = f"{v1} {voy1}".strip(), s1
        else:
            vessel = f"{v1} {voy1} + {v2} {voy2}"
            service = "+".join(dict.fromkeys(s for s in (s1, s2) if s))
        ts = lines(c[3])
        rows.append({"pol": my_pol, "pod": my_pod,
                     "vessel": vessel + (f" / {service}" if service else ""),
                     "etd": etd, "eta": eta, "cy": p_dt(c[1]), "si": None,
                     "ts_port": "direct" if direct else (ts[0].title() if ts else "transit"),
                     "service": service})
    return sc.dedupe_sort(rows), other_pod


# ----------------------------------------------------------------- browser steps
def wait_for_form(page, interactive):
    """Wait until the search form is there (after a human check, if one is shown)."""
    try:
        page.wait_for_selector("#from_nation", timeout=20000)
        return True
    except Exception:
        pass
    if not interactive:
        return False
    print("    >>> If the browser shows a human check, complete it there. Waiting up to 3 minutes...")
    try:
        page.wait_for_selector("#from_nation", timeout=180000)
        return True
    except Exception:
        return False


def select_and_wait(page, sel, value, then_sel=None, then_value=None):
    """Choose a dropdown value; if it reloads another list, wait until that list has then_value."""
    current = page.eval_on_selector(sel, "e => e.value")
    if current != value:
        try:
            with page.expect_response(lambda r: "SkdByPort.xhtml" in r.url and r.request.method == "POST",
                                      timeout=20000):
                page.select_option(sel, value)
        except Exception:
            pass
    if then_sel:
        page.wait_for_function(
            """([s, v]) => { const e = document.querySelector(s);
                 return e && !e.disabled && [...e.options].some(o => o.value === v); }""",
            arg=[then_sel, then_value], timeout=30000)


MESSAGES = []          # texts of Wan Hai's pop-up messages (e.g. "Data not found.")


def on_dialog(d):
    MESSAGES.append(d.message or "")
    print(f"    Wan Hai message: {d.message}")
    try:
        d.accept()
    except Exception:
        pass


def said_no_data():
    return any("not found" in m.lower() or "no data" in m.lower() for m in MESSAGES)


def search(page, pol, pod, start, interactive):
    """Returns the table rows, [] when Wan Hai has no sailings, or None on failure."""
    MESSAGES.clear()
    page.goto(START_URL, wait_until="domcontentloaded", timeout=90000)
    if not wait_for_form(page, interactive):
        print("    search form did not appear.")
        return None
    select_and_wait(page, "#from_nation", pol[0], "#pol", pol[1])
    select_and_wait(page, "#pol", pol[1], "#to_nation", pod[0])
    select_and_wait(page, "#to_nation", pod[0])
    page.wait_for_function(
        "() => { const e = document.querySelector('#pod'); return e && !e.disabled && e.options.length > 1; }",
        timeout=30000)
    if pod[1] not in page.eval_on_selector_all("#pod option", "os => os.map(o => o.value)"):
        print(f"    Wan Hai offers no {pod[2].title()} from this port.")
        return []
    page.select_option("#pod", pod[1])
    # the date boxes are read-only calendar fields (default = today), so set the value directly
    page.eval_on_selector("#dept_date_from", "(e, v) => { if (e.value !== v) e.value = v; }",
                          start.strftime("%Y/%m/%d"))
    try:
        page.check("#ctnr_type\\:0")            # container type: all
    except Exception:
        pass

    page.click("#subtn")
    # Wait for the service page - or Wan Hai's "Data not found." message (AlertMsgPage),
    # which means Wan Hai has no sailings for this port pair: skip it straight away.
    for _ in range(120):                                   # up to 60 seconds
        if said_no_data():
            return []
        try:
            url = page.url
        except Exception:                                  # page closed after the message
            return [] if said_no_data() else None
        if "SkdByPortMain.xhtml" in url:
            break
        if "AlertMsgPage" in url:
            try:
                page.wait_for_timeout(2000)                # let the pop-up text arrive
            except Exception:
                pass
            if not said_no_data():
                print("    Wan Hai showed a message page instead of results - skipped.")
            return []
        try:
            page.wait_for_timeout(500)
        except Exception:
            return [] if said_no_data() else None
    else:
        try:
            if page.query_selector("#from_nation"):
                print("    Wan Hai stayed on the search page (no sailings, or the form was not accepted).")
                return []
        except Exception:
            pass
        return None
    page.wait_for_load_state("domcontentloaded")
    link = page.query_selector("#skd_p2p_detail")
    if not link:
        print("    no 'ALL SERVICE DETAIL' link - Wan Hai shows no service for this route.")
        return []
    link.click()
    page.wait_for_url("**/SkdByPortDetail.xhtml**", timeout=60000)
    page.wait_for_load_state("domcontentloaded")
    table = page.evaluate(READ_TABLE_JS)
    return table or []


def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    ap.add_argument("--profile", default="whl_profile", help="Browser profile folder (default whl_profile)")
    args = ap.parse_args()
    xlsx = sc.check_workbook(args)
    routes, accept_ts, start = sc.select_routes(args, CARRIER, ROUTE_RULES)
    if not routes:
        return 0
    end = start + timedelta(days=7 * args.weeks)
    raw = Path("raw_WHL")
    raw.mkdir(exist_ok=True)

    from playwright.sync_api import sync_playwright
    results, failed = {}, []
    with sync_playwright() as p:
        kw = dict(user_data_dir=str(Path(args.profile).resolve()), headless=args.headless, no_viewport=True)
        try:
            ctx = p.chromium.launch_persistent_context(channel="chrome", **kw)
        except Exception:
            ctx = p.chromium.launch_persistent_context(**kw)
        state = {"ctx": ctx, "page": None}

        def get_page():
            """An open page; opens a new one (or a new browser) if Wan Hai closed it."""
            pg = state["page"]
            if pg is not None and not pg.is_closed():
                return pg
            try:
                pg = next((x for x in state["ctx"].pages if not x.is_closed()), None) or state["ctx"].new_page()
            except Exception:
                print("    (browser was closed - opening it again)")
                try:
                    state["ctx"] = p.chromium.launch_persistent_context(channel="chrome", **kw)
                except Exception:
                    state["ctx"] = p.chromium.launch_persistent_context(**kw)
                pg = state["ctx"].pages[0] if state["ctx"].pages else state["ctx"].new_page()
            pg.on("dialog", on_dialog)
            state["page"] = pg
            return pg
        for i, (my_pol, my_pod) in enumerate(routes):
            ts = accept_ts((my_pol, my_pod))
            print(f"\n{my_pol} -> {my_pod}  [{sc.mode_text(ts)}]")
            if my_pol not in PORTS or my_pod not in PORTS:
                print("    port not in PORTS list, skipped")
                failed.append((my_pol, my_pod))
                continue
            all_rows, route_failed = [], False
            for k, pod_key in enumerate(ALSO_SEARCH.get(my_pod, [my_pod])):
                if pod_key not in PORTS:
                    continue
                if i or k:
                    time.sleep(args.pause)
                print(f"    searching {PORTS[my_pol][2].title()} -> {PORTS[pod_key][2].title()}")
                try:
                    table = search(get_page(), PORTS[my_pol], PORTS[pod_key], start, not args.headless)
                except Exception as e:
                    if said_no_data():
                        table = []
                    else:
                        print(f"    search failed: {type(e).__name__}: {str(e)[:150]}")
                        table = None
                if table == [] and said_no_data():
                    print(f"    'Data not found' = Wan Hai has no {PORTS[my_pol][2].title()} -> "
                          f"{PORTS[pod_key][2].title()} service. Skipped.")
                if table is None:
                    if k == 0:                     # the main search must work
                        route_failed = True
                        break
                    print(f"    {PORTS[pod_key][2].title()} search did not work - keeping the other results.")
                    continue
                try:
                    (raw / f"{my_pol}_{pod_key}_{datetime.now():%Y%m%d_%H%M%S}.html").write_text(
                        get_page().content(), encoding="utf-8")
                except Exception:
                    pass
                rows, other = parse_table(table, my_pol, my_pod, ts, start, end, pod_key)
                print(f"    {len(table)} sailings on Wan Hai's detail page -> {len(rows)} kept"
                      + (f" ({other} to other / inland points skipped)" if other else ""))
                all_rows += rows
            if route_failed:
                print("    not all searches for this route worked - existing WHL rows kept.")
                failed.append((my_pol, my_pod))
                continue
            rows = sc.dedupe_sort(all_rows)
            if len(all_rows) > len(rows):
                print(f"    {len(all_rows) - len(rows)} sailing(s) found in both the Los Angeles and Long Beach "
                      "searches - each written once.")
            sc.print_rows(rows)
            results[(my_pol, my_pod)] = rows
        try:
            state["ctx"].close()
        except Exception:
            pass
    return sc.finish(args, xlsx, CARRIER, results, failed)


if __name__ == "__main__":
    sys.exit(main())
