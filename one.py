"""
one.py - ONE (Ocean Network Express) schedules -> route sheets.
Needs schedule_common.py in the same folder.

For LAX it searches both Los Angeles and Long Beach (both count as LAX).

Opens Chrome on ONE's schedule page (ONE uses Cloudflare, so a real browser is
needed), lets the site run each search and reads the data the site receives.

Run:
    py one.py                       (all routes in ROUTE_RULES)
    py one.py --pol HPH             (only HPH routes)
    py one.py --weeks 6 --dry-run
"""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import schedule_common as sc

CARRIER = "ONE"
PAGE_URL = "https://www.one-line.com/one-ecom/schedule/point-to-point-schedule"
API_URL = "https://ecomm.one-line.com/api/v1/schedule/point-to-point"

# your code -> (ONE location code, ONE location name)
PORTS = {
    "HPH": ("VNHPH", "HAI PHONG, VIETNAM"),
    "HCM": ("VNCMP", "CAI MEP, VIETNAM"),
    "LAX": ("USLAX", "LOS ANGELES, CA, UNITED STATES"),
    "LGB": ("USLGB", "LONG BEACH, CA, UNITED STATES"),
    "NYC": ("USNYC", "NEW YORK, NY, UNITED STATES"),
    "SAV": ("USSAV", "SAVANNAH, GA, UNITED STATES"),
    "HOU": ("USHOU", "HOUSTON, TX, UNITED STATES"),
}

# a route to LAX also searches Long Beach (both are accepted as LAX)
ALSO_SEARCH = {"LAX": ["LAX", "LGB"]}

# False = direct only, True = direct + transshipment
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

FETCH_JS = """
async (u) => {
  const r = await fetch(u, {credentials: 'include', headers: {
      'accept': 'application/json, text/plain, */*',
      'cache-control': 'no-cache, no-store, must-revalidate',
      'x-correlation-id': (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()))}});
  return {status: r.status, text: await r.text()};
}
"""


def p_date(s):
    try:
        return datetime.strptime((s or "")[:10], "%Y-%m-%d")
    except ValueError:
        return None


def p_dt(s):
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    return None


def fetch_route(page, pol, pod, start, weeks, interactive):
    days = 7 * weeks
    page_params = {
        "oriLocNmParam": pol[1], "destLocNmParam": pod[1], "oriLocCdParam": pol[0], "destLocCdParam": pod[0],
        "oriTermCdPara": "Y", "desTermCdPara": "Y", "frmDtParam": start.isoformat(), "nextWeekValue": days,
        "cargoNature": "GP", "isEnabledCO2": "false", "tsIndParam": "D", "year": start.year,
        "month": start.month, "searchType": "List", "isPolPodOn": "false",
    }
    api_params = {
        "porCode": pol[0], "delCode": pod[0], "rcvTermCode": "Y", "deTermCode": "Y", "tsFlag": "",
        "fromDate": start.isoformat(), "toDate": (start + timedelta(days=days)).isoformat(),
        "cargoNature": "GP", "searchType": "List", "sourcePage": "schedule",
    }

    def ours(r):
        return (r.url.startswith(API_URL + "?") and r.request.method == "GET"
                and f"porCode={pol[0]}" in r.url and f"delCode={pod[0]}" in r.url)

    try:                                  # 1) let the page run the search
        with page.expect_response(ours, timeout=45000) as info:
            page.goto(PAGE_URL + "?" + urlencode(page_params), wait_until="domcontentloaded", timeout=90000)
        if info.value.status == 200:
            return info.value.json()
        print(f"    page search returned HTTP {info.value.status}")
    except Exception as e:
        print(f"    page search did not answer ({type(e).__name__}), trying direct request...")
    try:                                  # 2) same request from inside the page
        res = page.evaluate(FETCH_JS, API_URL + "?" + urlencode(api_params))
        if res["status"] == 200:
            return json.loads(res["text"])
        print(f"    direct request: HTTP {res['status']}")
    except Exception as e:
        print(f"    direct request failed: {e}")
    if interactive:                       # 3) the user searches by hand
        print(f"    >>> In the browser: complete any verification, then search {pol[1]} -> {pod[1]}\n"
              f"        yourself and click Search. Waiting up to 3 minutes...")
        try:
            with page.expect_response(ours, timeout=180000) as info:
                pass
            return info.value.json()
        except Exception as e:
            print(f"    no result: {e}")
    return None


def parse(data, my_pol, my_pod, include_ts, start):
    rows = []
    for x in data.get("scheduleLines", []) or []:
        direct = str(x.get("transshipmentType", "")).upper() == "DIRECT" or not x.get("totalTransshipment")
        if not direct and not include_ts:
            continue
        if {str(m).upper() for m in (x.get("transshipmentMethods") or [])} & {"RAIL", "TRUCK"}:
            continue
        legs = [j for j in (x.get("journeys") or []) if str(j.get("serviceLane") or "").strip()]
        if not legs:
            continue
        etd = p_date(x.get("polDepartureDate") or x.get("porDepartureDate"))
        eta = p_date(x.get("podArrivalDate") or x.get("delArrivalDate"))
        if not etd or not eta or etd.date() < start:
            continue
        service = "+".join(str(j["serviceLane"]).strip() for j in legs)
        vessel = " + ".join(sc.norm(j.get("vesselName")) for j in legs)
        ts_port = "direct" if direct else ", ".join(
            str(j.get("podName") or "").split("(")[0].strip().title() for j in legs[:-1])
        rows.append({"pol": my_pol, "pod": my_pod, "vessel": f"{vessel} / {service}", "etd": etd, "eta": eta,
                     "cy": p_dt(x.get("cct")), "si": p_dt(x.get("dct")), "ts_port": ts_port, "service": service})
    return sc.dedupe_sort(rows)


def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    ap.add_argument("--profile", default="browser_profile", help="Browser profile folder")
    ap.add_argument("--bundled", action="store_true", help="Use Playwright Chromium instead of Chrome")
    ap.add_argument("--from-json", help="Use a saved ONE JSON instead of the website (testing)")
    args = ap.parse_args()
    xlsx = sc.check_workbook(args)
    routes, accept_ts, start = sc.select_routes(args, CARRIER, ROUTE_RULES)
    if not routes:
        return 0
    results, failed = {}, []

    if args.from_json:
        data = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        r0 = routes[0]
        results[r0] = parse(data, r0[0], r0[1], accept_ts(r0), start)
        sc.print_rows(results[r0])
        return sc.finish(args, xlsx, CARRIER, results)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Playwright missing. Run: pip install playwright openpyxl")
    raw = Path("raw_ONE")
    raw.mkdir(exist_ok=True)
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
        print("Opening ONE website...")
        try:
            page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(4000)
        except Exception as e:
            print(f"  warning: {e}")
        for i, (my_pol, my_pod) in enumerate(routes):
            if my_pol not in PORTS or my_pod not in PORTS:
                print(f"\n{my_pol} -> {my_pod}: port not in PORTS list, skipped")
                continue
            ts = accept_ts((my_pol, my_pod))
            print(f"\n{my_pol} -> {my_pod}  [{sc.mode_text(ts)}]")
            all_rows, route_failed = [], False
            for k, pod_key in enumerate(ALSO_SEARCH.get(my_pod, [my_pod])):
                pol, pod = PORTS[my_pol], PORTS[pod_key]
                print(f"    searching {pol[0]} -> {pod[0]}")
                if i or k:
                    page.wait_for_timeout(int(args.pause * 1000))
                # the extra search (Long Beach) never waits for you to search by hand
                data = fetch_route(page, pol, pod, start, args.weeks, (not args.headless) and k == 0)
                if data is None:
                    if k > 0:
                        print(f"    {pod[1].title()} search did not work - keeping the other results.")
                        continue
                    route_failed = True
                    break
                (raw / f"{my_pol}_{pod_key}_{datetime.now():%Y%m%d_%H%M%S}.json").write_text(
                    json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
                rows = parse(data, my_pol, my_pod, ts, start)
                print(f"    {len(data.get('scheduleLines') or [])} routings from ONE -> {len(rows)} kept")
                all_rows += rows
            if route_failed:
                print("    not all searches for this route worked - existing ONE rows kept.")
                failed.append((my_pol, my_pod))
                continue
            rows = sc.dedupe_sort(all_rows)
            if len(all_rows) > len(rows):
                print(f"    {len(all_rows) - len(rows)} sailing(s) found in both the Los Angeles and Long Beach "
                      "searches - each written once.")
            sc.print_rows(rows)
            results[(my_pol, my_pod)] = rows
        ctx.close()
    return sc.finish(args, xlsx, CARRIER, results, failed)


if __name__ == "__main__":
    sys.exit(main())
