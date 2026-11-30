"""
msc_schedule.py - MSC schedules -> route sheets.   Needs schedule_common.py in the same folder.

Opens MSC's "Find a Schedule" page in Chrome once (so MSC's own site sets up the session), then asks the
same MSC data service the page uses (api/feature/tools/SearchSailingRoutes) for each route. The answer
already contains every sailing's cut-offs, so nothing has to be clicked.

For LAX it searches both Los Angeles and Long Beach (both count as LAX).

Mapping: ETD = departure from the origin port | ETA = arrival at the destination port |
         CY cut off = "CY Cut-off" | SI/DOC cut off = "SI Cut-off" | Transit port = where it changes vessel |
         Service = MSC service name (e.g. PEARL, DOLPHIN+ORIENT SERVICE).
Port names: HCM = Vung Tau (MSC has no Cai Mep entry) | HPH = Haiphong.
A vessel still unnamed by MSC is written as TBN (e.g. "TBN GQ648N").

Run:
    python msc_schedule.py                       (all routes in ROUTE_RULES)
    python msc_schedule.py --pol HPH             (only HPH routes)
    python msc_schedule.py --pol HPH --pod BAL --direct-only
    python msc_schedule.py --weeks 6 --dry-run
"""

import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import schedule_common as sc

CARRIER = "MSC"
PAGE_URL = "https://www.msc.com/en/search-a-schedule"
API = "https://www.msc.com/api/feature/tools/"
DATA_SOURCE_ID = "{E9CCBD25-6FBA-4C5C-85F6-FC4F9E5A931F}"      # taken from MSC's own page request

# your code -> MSC / UN location code (MSC's numeric port id is looked up live; PRESET_IDS is the fallback)
PORTS = {
    "HPH": "VNHPH",
    "HCM": "VNVUT",                     # Vung Tau
    "LAX": "USLAX",
    "LGB": "USLGB",
    "NYC": "USNYC",
    "SAV": "USSAV",
    "HOU": "USHOU",
    "BAL": "USBAL",
    "MIA": "USMIA",
}
PRESET_IDS = {"VNHPH": 51, "VNVUT": 1292, "VNSGN": 52, "USLAX": 775, "USLGB": 82, "USNYC": 79, "USSAV": 70,
              "USHOU": 86, "USBAL": 84, "USMIA": 83}

# a route to LAX also searches Long Beach (both are accepted as LAX)
ALSO_SEARCH = {"LAX": ["LAX", "LGB"]}

# False = direct only, True = direct + transshipment      (edit to change)
ROUTE_RULES = {
    ("HPH", "LAX"): False,
    ("HPH", "NYC"): True,
    ("HPH", "SAV"): True,
    ("HPH", "HOU"): True,

    ("HCM", "LAX"): False,
    ("HCM", "NYC"): False,
    ("HCM", "SAV"): False,
    ("HCM", "HOU"): False,
}

BLOCK_STATUSES = (403, 429)

FETCH_JS = """
async (a) => {
  const o = {method: a.method, credentials: 'include',
             headers: {'accept': 'application/json, text/plain, */*', 'x-requested-with': 'XMLHttpRequest'}};
  if (a.body) { o.body = a.body; o.headers['content-type'] = 'application/json'; }
  const r = await fetch(a.url, o);
  return {status: r.status, text: await r.text()};
}
"""

CUT_RE = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3})[a-z]*\s+(\d{4})\s+(\d{1,2}:\d{2})")


def iso(s):
    try:
        return datetime.fromisoformat(str(s)[:19]) if s else None
    except ValueError:
        return None


def p_cut(s):
    """'Tue 3rd Nov 2026 06:30' -> datetime"""
    m = CUT_RE.search(str(s or ""))
    if not m:
        return None
    try:
        return datetime.strptime(f"{m[1]} {m[2]} {m[3]} {m[4]}", "%d %b %Y %H:%M")
    except ValueError:
        return None


def parse(data, my_pol, my_pod, include_ts, start, end):
    rows = []
    for g in (data or {}).get("Data") or []:
        for rt in g.get("Routes") or []:
            # MSC ends every multi-leg routing with an empty "arrival" leg (no vessel, no departure port): not a sailing
            legs = [l for l in (rt.get("RouteScheduleLegDetails") or [])
                    if l.get("DeparturePortName") or (l.get("Vessel") or {}).get("VesselName")]
            if not legs:
                continue
            direct = bool(g.get("IsDirectRoute")) and len(legs) == 1
            if not direct and not include_ts:
                continue
            etd, eta = iso(rt.get("EstimatedDepartureDate")), iso(rt.get("EstimatedArrivalDate"))
            if not etd or not eta or etd.date() < start or etd.date() > end:
                continue
            names, services = [], []
            for i, l in enumerate(legs):
                name = sc.norm((l.get("Vessel") or {}).get("VesselName") or (rt.get("VesselName") if i == 0 else "")) or "TBN"
                names.append(f'{name} {str(l.get("DepartureVoyageNo") or "").strip()}'.strip())
                sv = sc.norm(l.get("MaritimeServiceName"))
                if sv and sv not in services:
                    services.append(sv)
            service = "+".join(services)
            ts_port = "direct" if direct else ", ".join(
                dict.fromkeys(str(l.get("DeparturePortName") or "").title() for l in legs[1:] if l.get("DeparturePortName"))) or "transit"
            cuts = rt.get("CutOffs") or {}
            rows.append({"pol": my_pol, "pod": my_pod,
                         "vessel": " + ".join(names) + (f" / {service}" if service else ""),
                         "etd": sc.day(etd), "eta": sc.day(eta),
                         "cy": p_cut(cuts.get("ContainerYardCutOffDate")), "si": p_cut(cuts.get("ShippingInstructionsCutOffDate")),
                         "ts_port": ts_port, "service": service})
    return sc.dedupe_sort(rows)


def call(page, method, name, body=None):
    res = page.evaluate(FETCH_JS, {"url": API + name, "method": method, "body": json.dumps(body) if body else None})
    return res["status"], res["text"]


def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    ap.add_argument("--profile", default="msc_profile", help="Browser profile folder (default msc_profile)")
    ap.add_argument("--bundled", action="store_true", help="Use Playwright Chromium instead of Chrome")
    ap.add_argument("--from-json", help="Use a saved MSC SearchSailingRoutes JSON instead of the website (testing)")
    args = ap.parse_args()
    xlsx = sc.check_workbook(args)
    routes, accept_ts, start = sc.select_routes(args, CARRIER, ROUTE_RULES)
    if not routes:
        return 0
    end = start + timedelta(days=7 * args.weeks)
    results, failed = {}, []

    if args.from_json:
        data = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        r0 = routes[0]
        results[r0] = parse(data, r0[0], r0[1], accept_ts(r0), start, end)
        sc.print_rows(results[r0])
        return sc.finish(args, xlsx, CARRIER, results)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Playwright missing. Run: pip install playwright openpyxl")
    raw = Path("raw_MSC")
    raw.mkdir(exist_ok=True)
    stop_reason = None
    with sync_playwright() as pw:
        kw = dict(user_data_dir=str(Path(args.profile).resolve()), headless=args.headless,
                  no_viewport=True, args=["--start-maximized"])
        ctx = None
        if not args.bundled:
            try:
                ctx = pw.chromium.launch_persistent_context(channel="chrome", **kw)
            except Exception:
                ctx = None
        if ctx is None:
            ctx = pw.chromium.launch_persistent_context(**kw)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        print("Opening MSC website...")
        try:
            page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(5000)
        except Exception as e:
            print(f"  warning: {e}")
        for label in ("Accept all", "Accept All", "Allow all", "Accept"):      # cookie box (the search works without it)
            try:
                page.get_by_text(label, exact=True).first.click(timeout=1500)
                break
            except Exception:
                pass

        ids = {}
        try:
            st, txt = call(page, "GET", "GetAllAvailableCountriesAndPorts")
            if st == 200:
                ids = {p["LocationCode"]: p["PortId"] for p in json.loads(txt).get("Ports", [])}
            else:
                print(f"  port list: HTTP {st} (using the saved port numbers)")
        except Exception as e:
            print(f"  port list failed ({type(e).__name__}) - using the saved port numbers")

        def port_id(key):
            code = PORTS.get(key)
            return ids.get(code) or PRESET_IDS.get(code)

        first = True
        for my_pol, my_pod in routes:
            if stop_reason:
                break
            ts = accept_ts((my_pol, my_pod))
            print(f"\n{my_pol} -> {my_pod}  [{sc.mode_text(ts)}]")
            if my_pol not in PORTS or my_pod not in PORTS:
                print("    port not in PORTS list, skipped")
                failed.append((my_pol, my_pod))
                continue
            all_rows, route_failed = [], False
            for k, pod_key in enumerate(ALSO_SEARCH.get(my_pod, [my_pod])):
                o_id, d_id = port_id(my_pol), port_id(pod_key)
                if not o_id or not d_id:
                    print(f"    MSC has no port number for {my_pol if not o_id else pod_key} - skipped.")
                    if k == 0:
                        route_failed = True
                        break
                    continue
                if not first:
                    page.wait_for_timeout(int(args.pause * 1000))
                first = False
                print(f"    searching {PORTS[my_pol]} -> {PORTS[pod_key]}")
                body = {"FromDate": start.isoformat(), "fromPortId": o_id, "toPortId": d_id,
                        "language": "en", "dataSourceId": DATA_SOURCE_ID}
                try:
                    status, text = call(page, "POST", "SearchSailingRoutes", body)
                except Exception as e:
                    status, text = 0, str(e)
                if status in BLOCK_STATUSES:
                    stop_reason = f"MSC answered HTTP {status}"
                    break
                data = None
                if status == 200:
                    try:
                        data = json.loads(text)
                    except Exception:
                        data = None
                if (isinstance(data, dict) and not data.get("IsSuccess", True)
                        and "no results" in str(data.get("Data", "")).lower()):
                    # MSC answered normally: it just has no sailings for this port pair (not an error)
                    print(f"    MSC has no sailings for {PORTS[my_pol]} -> {PORTS[pod_key]} (no results for this port pair)")
                    continue
                if not data or not data.get("IsSuccess", True):
                    if k > 0:
                        print(f"    {PORTS[pod_key]} search did not work (HTTP {status}) - keeping the other results.")
                        continue
                    print(f"    MSC search failed: HTTP {status}  {text[:150]}")
                    route_failed = True
                    break
                (raw / f"{my_pol}_{pod_key}_{datetime.now():%Y%m%d_%H%M%S}.json").write_text(
                    json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
                n = sum(len(g.get("Routes") or []) for g in data.get("Data") or [])
                rows = parse(data, my_pol, my_pod, ts, start, end)
                print(f"    {n} routings from MSC -> {len(rows)} kept"
                      + ("" if n else "   (MSC has no sailings for this pair)"))
                all_rows += rows
            if stop_reason:
                print(f"    BLOCKED / limited by MSC ({stop_reason}). Stopping now - no more requests.")
                failed.append((my_pol, my_pod))
                break
            if route_failed:
                print("    not all searches for this route worked - existing MSC rows kept.")
                failed.append((my_pol, my_pod))
                continue
            rows = sc.dedupe_sort(all_rows)
            if len(all_rows) > len(rows):
                print(f"    {len(all_rows) - len(rows)} sailing(s) found in both the Los Angeles and Long Beach "
                      "searches - each written once.")
            sc.print_rows(rows)
            results[(my_pol, my_pod)] = rows
        ctx.close()
    rc = sc.finish(args, xlsx, CARRIER, results, failed)
    if stop_reason:
        print(f"\nMSC run stopped early: {stop_reason}. Wait a while before running it again.")
        return 3
    return rc


if __name__ == "__main__":
    sys.exit(main())
