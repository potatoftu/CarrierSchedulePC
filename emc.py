"""
emc.py - EMC (Evergreen / ShipmentLink) schedules -> route sheets.
Needs schedule_common.py in the same folder. No browser window needed.

Based on your emc_schedule_scraper.py: submits ShipmentLink's own search form, reads
the result table and each row's routing legs (so direct vs transshipment is real),
and checks the rows are really for the route asked.

Mapping: ETD = POL departure | ETA = POD arrival | CY cut off = Port Cut Off Date |
         SI/DOC cut off = not shown by EMC on this page (left blank).
For LAX it searches both Los Angeles and Long Beach (both count as LAX, no note added);
a sailing found by both searches is written once.
Routings whose POD is not the destination port (rail / inland) are skipped.

Run:
    py emc.py                       (all routes in ROUTE_RULES)
    py emc.py --pol HCM
    py emc.py --find-port "houston" (show EMC's own codes for a place)
"""

import html
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

import schedule_common as sc

CARRIER = "EMC"
MAIN = "https://ss.shipmentlink.com/tvs2/jsp/TVS2_InteractiveSchedule.jsp"
RESULT = "https://ss.shipmentlink.com/tvs2/jsp/TVS2_InteractiveScheduleRouting.jsp"
AUTO = "https://ss.shipmentlink.com/servlet/TUF1_AutoCompleteServlet"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

# preset = (EMC code, text in EMC's search box) confirmed earlier; otherwise looked up live
# with EMC's place search: term = what to type, match = text that identifies the right entry.
# city = word that must appear in the POL / POD of a result row.
PORTS = {
    "HPH": {"preset": ("VNHPG", "HAIPHONG, VIETNAM (VNHPH) [ZIP:35000]"), "city": "HAIPHONG"},
    "HCM": {"preset": ("VNVUU", "CAI MEP (VNTOT) [ZIP:76000]"), "city": "CAI MEP"},
    "LAX": {"preset": ("USLAX", "LOS ANGELES, CA (USLAX) [ZIP:90001]"), "city": "LOS ANGELES"},
    "NYC": {"preset": ("USNYC", "NEW YORK, NY (USNYC)"), "city": "NEW YORK"},
    "SAV": {"preset": ("USSVN", "SAVANNAH, GA (USSAV) [ZIP:31401]"), "city": "SAVANNAH"},
    "LGB": {"term": ["long beach"], "match": "LONG BEACH, CA", "city": "LONG BEACH"},
    "HOU": {"term": ["houston"], "match": "HOUSTON, TX", "city": "HOUSTON"},
    "BAL": {"term": ["baltimore"], "match": "BALTIMORE, MD", "city": "BALTIMORE"},
    "MIA": {"term": ["miami"], "match": "MIAMI, FL", "city": "MIAMI"},
}
POD_ALIASES = {"LAX": ["LOS ANGELES", "LONG BEACH"]}
# a route to LAX searches Los Angeles AND Long Beach; the same sailing found by both is written once
ALSO_SEARCH = {"LAX": ["LAX", "LGB"]}       # Ref sheet: EMC Long Beach counts as LAX

# False = direct only, True = direct + transshipment
ROUTE_RULES = {
    ("HPH", "LAX"): True,
    ("HPH", "NYC"): True,
    ("HPH", "SAV"): True,
    ("HPH", "BAL"): True,
    ("HPH", "HOU"): True,

    ("HCM", "LAX"): False,
    ("HCM", "NYC"): False,
    ("HCM", "SAV"): False,
    ("HCM", "BAL"): False,
    ("HCM", "HOU"): True,
    ("HCM", "MIA"): True,
}


# ----------------------------------------------------------------- your parsing (unchanged logic)
def edt(s):
    s = (s or "").strip()
    for fmt in ("%b-%d-%Y %H:%M", "%b-%d-%Y"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


DATE_RE = re.compile(r"([A-Z]{3}-\d{2}-\d{4}(?: \d{2}:\d{2})?)|(----)")


def before_marker(blk, marker):
    i = blk.find(marker)
    if i < 0:
        return None
    chunk = re.sub(r"<[^>]*>", " ", blk[max(0, i - 700):i]).replace("\xa0", " ")
    m = DATE_RE.findall(chunk)
    return edt(m[-1][0]) if m and m[-1][0] else None


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>", " ", s))).strip()


def parse_legs(page, seq):
    k = page.find(f'id="detailSeq{seq}"')
    if k < 0:
        return None
    nxt = page.find('id="detailSeq', k + 10)
    blk = page[k:(nxt if nxt > 0 else len(page))]
    legs = []
    for tr in re.findall(r'<tr align="#center">(.*?)</tr>', blk, re.S):
        if "<!--svc-->" not in tr:
            continue
        t = [clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(t) >= 7:
            legs.append({"frm": t[1], "to": t[2], "dep": edt(t[3]), "arr": edt(t[4]), "svc": t[5], "vessel": t[6]})
    return legs


def parse_results(page_html):
    page = html.unescape(page_html)
    rows = []
    for blk in page.split("<thead")[1:]:
        if "POL dep date" not in blk:
            continue
        g = lambda pat: (re.search(pat, blk, re.S) or [None, ""])[1].strip()
        seq = g(r'params="seq=(\d+)"')
        legs = parse_legs(page, seq) if seq else None
        vlegs = [l for l in (legs or []) if l["svc"].upper() != "WAITING" and not set(l["vessel"]) <= set("- ")]
        vessel = re.sub(r"\s+", " ", g(r"<!-- vslvoy -->.*?>\s*([^<]+?)\s*</span>").replace("\xa0", " ")).strip()
        rows.append({
            "rct": g(r'<td rowspan="1">([^<]*)</td><!-- RCT -->').replace("\xa0", " ").strip(),
            "pol": g(r'<td rowspan="1">([^<]*?)</td><!-- POL &').replace("\xa0", " ").strip(),
            "cy": before_marker(blk, "<!-- port cut off date -->"),
            "service": g(r'line=([^&"\']+)'),
            "pod": g(r'<td rowspan="1">([^<]*?)</td><!-- POD &').replace("\xa0", " ").strip(),
            "delivery": g(r'<td rowspan="1">([^<]*)</td><!-- DLY -->').replace("\xa0", " ").strip(),
            "etd": before_marker(blk, "<!-- POL dep date -->"),
            "vessel": vessel,
            "eta": before_marker(blk, "<!-- POD arr date -->"),
            "legs": vlegs,
            "direct": (len(vlegs) == 1) if legs is not None else None,
        })
    return rows


def decode_entries(txt):
    t = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), txt.strip())
    try:
        return [(unquote(a), b) for a, b, *_ in json.loads(t)]
    except Exception:
        return []


def form_data(o, d, start, days):
    return {"oriCountry": "", "groupRadioOri": "ALL", "desCountry": "", "groupRadioDes": "ALL",
            "departureMonth": f"{start.month:02d}", "departureDay": f"{start.day:02d}",
            "departureYear": str(start.year), "departureDate": "", "arrivalMonth": "", "arrivalDay": "",
            "arrivalYear": "", "arrivalDate": "1002", "durationWeek": str(days), "reeferCargo": "N",
            "oriLocation": o[0], "oriLocationName": o[1], "desLocation": d[0], "desLocationName": d[1],
            "carrier": "V", "serviceMode": "", "isReefer": "N", "func": "getSearchResult", "oriUSCA": "",
            "desUSCA": "", "oriEastWest": "", "desEastWest": "ALL", "oriUseMode": "I", "desUseMode": "I",
            "departureDateShow": start.strftime("%b-%d-%Y").upper()}


# ----------------------------------------------------------------- to sheet rows
def to_rows(rows, my_pol, my_pod, include_ts, start):
    want_pol = PORTS[my_pol]["city"]
    want_pod = POD_ALIASES.get(my_pod, [PORTS[my_pod]["city"]])
    out, wrong_route, no_detail = [], 0, 0
    for r in rows:
        podu, dlyu = r["pod"].upper(), r["delivery"].upper()
        if (want_pol not in (r["rct"] + " " + r["pol"]).upper() or not any(w in podu for w in want_pod)
                or (dlyu and not any(w in dlyu for w in want_pod))):
            wrong_route += 1                   # other route, or inland/rail delivery
            continue
        if r["direct"] is None:
            no_detail += 1
        direct = bool(r["direct"])
        if not direct and not include_ts:
            continue
        if not r["etd"] or not r["eta"] or r["etd"].date() < start:
            continue
        if not direct and r["legs"]:
            vessel = " + ".join(l["vessel"] for l in r["legs"])
            service = "+".join(dict.fromkeys(l["svc"] for l in r["legs"]))
            ts_port = ", ".join(dict.fromkeys(l["to"].split(",")[0].split("(")[0].strip().title()
                                              for l in r["legs"][:-1])) or "transit"
        else:
            vessel, service = r["vessel"], r["service"]
            ts_port = "direct" if direct else "transit"
        vessel = re.sub(r"\s+", " ", vessel).strip() + (f" / {service}" if service else "")
        out.append({"pol": my_pol, "pod": my_pod, "vessel": vessel, "etd": sc.day(r["etd"]),
                    "eta": sc.day(r["eta"]), "cy": r["cy"], "si": None, "ts_port": ts_port, "service": service})
    return sc.dedupe_sort(out), wrong_route, no_detail


# ----------------------------------------------------------------- main
def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    ap.add_argument("--find-port", help='Show EMC place codes, e.g. --find-port "houston"')
    ap.add_argument("--use-browser", action="store_true",
                    help="Go straight to Chrome (the script also switches to Chrome by itself if needed)")
    args = ap.parse_args()
    xlsx = sc.check_workbook(args)
    raw = Path("raw_EMC")
    raw.mkdir(exist_ok=True)

    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser, req = None, None

        def open_browser():
            nonlocal browser
            print("Opening ShipmentLink in Chrome...")
            try:
                browser = p.chromium.launch(channel="chrome", headless=args.headless)
            except Exception:
                browser = p.chromium.launch(headless=args.headless)
            ctx = browser.new_context(user_agent=UA)
            resp = ctx.new_page().goto(MAIN, wait_until="domcontentloaded", timeout=120000)
            if resp is not None and not resp.ok:
                raise RuntimeError(f"ShipmentLink answered HTTP {resp.status}")
            return ctx.request

        if not args.use_browser:
            # 1) plain connection (fast, no window), with retries
            r_ctx = p.request.new_context(timeout=90000, extra_http_headers={
                "User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
            for attempt in (1, 2):
                try:
                    print(f"Connecting to ShipmentLink (attempt {attempt})...")
                    resp = r_ctx.get(MAIN, timeout=90000)
                    if resp.ok:
                        req = r_ctx
                        break
                    print(f"    ShipmentLink answered HTTP {resp.status}")
                except Exception as e:
                    print(f"    no answer ({type(e).__name__})")
            if req is None:
                print("Plain connection did not work - switching to Chrome.")
        if req is None:
            # 2) through a real Chrome window
            try:
                req = open_browser()
            except Exception as e:
                print(f"\nCannot reach ShipmentLink: {type(e).__name__}: {str(e)[:200]}\n"
                      "Check that this page opens in your normal Chrome:\n    " + MAIN +
                      "\nIf it does not open there either, EMC's site is down or slow - try again later.\n"
                      "No changes were made to the workbook.")
                if browser:
                    browser.close()
                return 1

        def lookup(term):
            try:
                r = req.post(AUTO, headers={"Referer": MAIN}, timeout=90000,
                             form={"scope": "context", "search": term, "action": "preLoad", "switchSql": "",
                                   "datasource": "bkLocations", "fromFirst": "true"})
                return decode_entries(r.text())
            except Exception as e:
                print(f"    place search '{term}' failed: {type(e).__name__}")
                return []

        if args.find_port:
            ents = lookup(args.find_port)
            print(f"EMC knows {len(ents)} place(s) for '{args.find_port}':")
            for disp, code in ents:
                print(f"   code {code:8s} | {disp}")
            return 0

        routes, accept_ts, start = sc.select_routes(args, CARRIER, ROUTE_RULES)
        if not routes:
            return 0
        cache = {}

        def locate(port):
            if port not in cache:
                spec, found = PORTS[port], None
                if spec.get("preset"):
                    found = spec["preset"]
                else:
                    for term in spec["term"]:
                        for disp, code in lookup(term):
                            if spec["match"] in disp.upper():
                                found = (code, disp)
                                break
                        if found:
                            break
                cache[port] = found
            return cache[port]

        results, failed = {}, []
        for i, (my_pol, my_pod) in enumerate(routes):
            ts = accept_ts((my_pol, my_pod))
            print(f"\n{my_pol} -> {my_pod}  [{sc.mode_text(ts)}]")
            if my_pol not in PORTS or my_pod not in PORTS:
                print("    port not in PORTS list, skipped")
                failed.append((my_pol, my_pod))
                continue
            o = locate(my_pol)
            if not o:
                print(f"    EMC's code for {my_pol} not found. Run:  py emc.py --find-port "
                      f"\"{PORTS[my_pol].get('term', [my_pol])[0]}\"  and send me the result.")
                failed.append((my_pol, my_pod))
                continue
            all_rows, route_failed = [], False
            for k, pod_key in enumerate(ALSO_SEARCH.get(my_pod, [my_pod])):
                main_search = k == 0              # the main search must work; extra ones may be skipped
                place = PORTS[pod_key].get("city", pod_key).title()
                if i or k:
                    time.sleep(args.pause)
                d = locate(pod_key)
                if not d:
                    if main_search:
                        print(f"    EMC's code for {place} not found. Run:  py emc.py --find-port "
                              f"\"{PORTS[pod_key].get('term', [pod_key])[0]}\"  and send me the result.")
                        route_failed = True
                        break
                    print(f"    EMC's code for {place} not found - this search skipped.")
                    continue
                print(f"    from {o[1]} [{o[0]}]  to {d[1]} [{d[0]}]")
                html_text, rows = "", []
                for days in dict.fromkeys([str(7 * args.weeks), "28"]):
                    try:
                        resp = req.post(RESULT, form=form_data(o, d, start, days), headers={"Referer": MAIN},
                                        timeout=120000)
                        if not resp.ok:
                            print(f"    search answered HTTP {resp.status}")
                            continue
                        html_text = resp.text()
                    except Exception as e:
                        print(f"    request failed: {e}")
                        continue
                    rows = parse_results(html_text)
                    if rows:
                        break
                (raw / f"{my_pol}_{pod_key}_{datetime.now():%Y%m%d_%H%M%S}.html").write_text(
                    html_text, encoding="utf-8")
                if not html_text:
                    if main_search:
                        print("    search FAILED - no answer from ShipmentLink.")
                        route_failed = True
                        break
                    print("    no answer from ShipmentLink for this search - keeping the other results.")
                    continue
                if not rows:
                    print(f"    EMC has no sailings to {place}." + ("" if main_search else " Skipped."))
                    continue
                keep, wrong, no_detail = to_rows(rows, my_pol, my_pod, ts, start)
                print(f"    {len(rows)} options from EMC -> {len(keep)} kept"
                      + (f" ({wrong} other-route / inland rows skipped)" if wrong else ""))
                if no_detail:
                    print(f"    warning: {no_detail} row(s) had no routing detail - treated as transshipment")
                if wrong == len(rows):
                    if main_search:
                        print(f"    STOP: no EMC row is really {my_pol} -> {my_pod}. Nothing written for this route.")
                        route_failed = True
                        break
                    print("    EMC answered for another route - this search skipped.")
                    continue
                all_rows += keep
            if route_failed:
                failed.append((my_pol, my_pod))
                continue
            keep = sc.dedupe_sort(all_rows)
            if len(all_rows) > len(keep):
                print(f"    {len(all_rows) - len(keep)} sailing(s) found in both the Los Angeles and Long Beach "
                      "searches - each written once.")
            sc.print_rows(keep)
            results[(my_pol, my_pod)] = keep
        if browser:
            browser.close()
    return sc.finish(args, xlsx, CARRIER, results, failed)


if __name__ == "__main__":
    sys.exit(main())
