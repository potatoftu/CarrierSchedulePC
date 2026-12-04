"""
cosco.py - COSCO SHIPPING Lines schedules -> route sheets.   Needs schedule_common.py in the same folder.

How it works (seen in the capture of elines.coscoshipping.com/ebusiness/sailingSchedule/searchByCity):
  1. opens the COSCO search page once in Chrome (profile cosco_profile),
  2. for each city it asks the site's own lookup (findCityDistrictByPrefix) for the city id,
  3. asks the same schedule service the page uses (ebschedule/public/purpoShipmentWs) for the sailings.
One browser, one page, a few requests per route. No protection is bypassed: if COSCO answers
HTTP 403 / 429 or a captcha / "access denied" page, the run stops, the routes already collected are
saved, and cosco_blocked.txt starts a cool-down (12 hours, --cooldown to change).

COSCO returns a "city to city" search, so:
  - LAX = the Long Beach city search (COSCO lists its Los Angeles and Long Beach terminals together),
  - HCM = Ho Chi Minh city (Cai Mep and Cat Lai both come back).
A routing = leg 1 (+ leg 2 ...). One leg = direct; more legs = transshipment (the transit ports are the
ports where leg 1, leg 2 ... end).  CY = cut-off of leg 1.  SI is filled only if COSCO sends one.

Run:
    py cosco.py                         (all routes in ROUTE_RULES)
    py cosco.py --pol HPH --pod LAX NYC
    py cosco.py --from-json raw_COSCO\\file.json --dry-run     (test with a saved answer)
"""

import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import schedule_common as sc

CARRIER = "COSCO"
PAGE_URL = "https://elines.coscoshipping.com/ebusiness/sailingSchedule/searchByCity"
BASE = "https://elines.coscoshipping.com"
CITY_API = BASE + "/ebbase/public/general/findCityDistrictByPrefix"
SEARCH_API = BASE + "/ebschedule/public/purpoShipmentWs"
BLOCK_FILE = Path("cosco_blocked.txt")
BLOCK_STATUSES = (403, 429)

# your code -> (text typed in the COSCO city box, country code, COSCO city code to pick)
CITIES = {
    "HPH": ("haiphong", "VN", "HPH"),
    "HCM": ("ho chi minh", "VN", "SGN"),
    "LAX": ("long beach", "US", "LGB"),       # COSCO shows Los Angeles + Long Beach terminals together
    "NYC": ("new york", "US", "NYC"),
    "SAV": ("savannah", "US", "SAV"),
    "BAL": ("baltimore", "US", "BAL"),
    "HOU": ("houston", "US", "HOU"),
    "MIA": ("miami", "US", "MIA"),
}

# COSCO port codes where the sailing must END for each of your destinations. A routing that ends at another
# port (for example Long Beach with the last part to New York by rail) is not port to port, so it is skipped.
DEST_PORTS = {"LAX": {"LGB", "LAS"}, "NYC": {"NYC"}}      # others: the same 3 letters as your code

# False = direct only, True = direct + transshipment   (change here if your rules differ)
ROUTE_RULES = {
    ("HPH", "LAX"): False,
    ("HPH", "NYC"): True,
    ("HPH", "SAV"): True,
    ("HPH", "BAL"): True,
    ("HPH", "HOU"): True,
    ("HPH", "MIA"): True,

    ("HCM", "LAX"): False,
    ("HCM", "NYC"): True,
    ("HCM", "SAV"): True,
    ("HCM", "BAL"): True,
    ("HCM", "HOU"): True,
    ("HCM", "MIA"): True,
}

# runs inside the COSCO page, so the request looks exactly like the page's own
FETCH_JS = """async ({url, method, body}) => {
  const h = {"accept": "application/json, text/plain, */*", "language": "en_US", "sys": "eb",
             "x-client-timestamp": String(Date.now())};
  if (body) h["content-type"] = "application/json;charset=UTF-8";
  const r = await fetch(url, {method: method, headers: h, credentials: "include",
                              body: body ? JSON.stringify(body) : undefined});
  return {status: r.status, text: await r.text()};
}"""


def iso(s):
    try:
        return datetime.fromisoformat(str(s)[:16].replace(" ", "T")) if s else None
    except ValueError:
        return None


def parse(body, my_pol, my_pod, include_ts, start, stats=None):
    """COSCO answer -> list of sailings. stats (optional dict) collects why routings were skipped."""
    stats = {} if stats is None else stats
    skip = lambda why: stats.__setitem__(why, stats.get(why, 0) + 1)
    data = (((body or {}).get("data") or {}).get("content") or {}).get("data") or []
    routings = []
    for leg in data:                                   # a row with an id starts a routing; rows without one
        if leg.get("id") not in (None, "") or not routings:   # are its next legs (leg 2, 3 ...)
            routings.append([leg])
        else:
            routings[-1].append(leg)
    stats["routings"] = len(routings)
    rows = []
    for legs in routings:
        legs.sort(key=lambda l: l.get("legSequence") or 0)
        direct = len(legs) == 1
        if not direct and not include_ts:
            skip("transshipment (route is direct only)")
            continue
        first, last = legs[0], legs[-1]
        end_code = str(last.get("podPortCode") or "").strip()
        if end_code and end_code not in DEST_PORTS.get(my_pod, {my_pod}):
            skip(f"ends at {last.get('pod') or end_code} ({end_code}), rest by rail/truck - not port to port")
            continue
        etd, eta = iso(first.get("etd")), iso(last.get("eta"))
        if not etd or not eta:
            skip("missing dates")
            continue
        if etd.date() < start:
            skip(f"departed before {start:%d-%b}")
            continue
        services = list(dict.fromkeys(str(l["service"]).strip() for l in legs if l.get("service")))
        service = "+".join(services)
        vessel = " + ".join(f'{str(l.get("vessel") or "").strip()} {str(l.get("extVoyage") or l.get("voyage") or "").strip()}'.strip()
                            for l in legs) + (f" / {service}" if service else "")
        if direct:
            ts_port = "direct"
        else:
            names = [str(l.get("pod") or "").strip() for l in legs[:-1]]
            ts_port = ", ".join(dict.fromkeys(n for n in names if n)) or "transit"
        rows.append({"pol": my_pol, "pod": my_pod, "vessel": vessel, "etd": sc.day(etd), "eta": sc.day(eta),
                     "cy": iso(first.get("cutOff")), "si": iso(first.get("siCutoff")),
                     "ts_port": ts_port, "service": service})
    return sc.dedupe_sort(rows)


# ----------------------------------------------------------------- block protection
def block_info():
    try:
        t, why = BLOCK_FILE.read_text(encoding="utf-8").split("|", 1)
        return datetime.fromisoformat(t), why.strip()
    except Exception:
        return None


def mark_blocked(why):
    BLOCK_FILE.write_text(f"{datetime.now():%Y-%m-%dT%H:%M:%S}|{why}", encoding="utf-8")


def blocked_reason(res):
    """None = normal answer, otherwise why we must stop."""
    text = (res.get("text") or "").lstrip()
    if res.get("status") in BLOCK_STATUSES:
        return f"HTTP {res['status']}"
    low = text[:600].lower()
    if text.startswith("<") and any(k in low for k in ("captcha", "access denied", "forbidden", "verify")):
        return "captcha / access denied page"
    return None


# ----------------------------------------------------------------- website calls
def call(page, url, method="GET", body=None):
    """-> {"status", "text"} or {"error"}"""
    try:
        return page.evaluate(FETCH_JS, {"url": url, "method": method, "body": body})
    except Exception as e:                                  # noqa
        return {"error": str(e)[:200]}


def find_city(page, my_code, cache):
    """-> ({"uuid", "name"}, None) or (None, reason) ; reason 'blocked: ...' means stop everything."""
    if my_code in cache:
        return cache[my_code], None
    prefix, country, code = CITIES[my_code]
    from urllib.parse import quote
    res = call(page, f"{CITY_API}?prefix={quote(prefix)}&timestamp={int(time.time() * 1000)}")
    if "error" in res:
        return None, res["error"]
    why = blocked_reason(res)
    if why:
        return None, "blocked: " + why
    try:
        items = json.loads(res["text"])["data"]["content"] or []
    except Exception:
        return None, f"city lookup for '{prefix}' gave an unexpected answer (HTTP {res.get('status')})"
    pick = next((c for c in items if str(c.get("unloCode", ""))[:2] == country and c.get("cityCode") == code), None)
    if pick is None:
        pick = next((c for c in items if str(c.get("unloCode", ""))[:2] == country
                     and sc.norm(c.get("cityLocName")) == sc.norm(prefix)), None)
    if pick is None:
        return None, f"city '{prefix}' not found in COSCO's list"
    city = {"uuid": pick["cityUuid"], "name": f'{pick["fullFormate"]},{pick["unloCode"]}'}
    cache[my_code] = city
    return city, None


def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    ap.add_argument("--from-json", help="Use a saved COSCO answer (purpoShipmentWs) instead of the website (testing)")
    ap.add_argument("--cooldown", type=float, default=12,
                    help="Hours to wait after COSCO blocked us before trying again (default 12)")
    ap.add_argument("--force", action="store_true", help="Run even if COSCO blocked us recently")
    ap.add_argument("--profile", default="cosco_profile",
                    help="Browser profile folder; keeps cookies between runs (default cosco_profile)")
    args = ap.parse_args()
    xlsx = sc.check_workbook(args)
    routes, accept_ts, start = sc.select_routes(args, CARRIER, ROUTE_RULES)
    if not routes:
        return 0
    results, failed = {}, []

    if args.from_json:
        body = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        r0 = routes[0]
        why = {}
        results[r0] = parse(body, r0[0], r0[1], accept_ts(r0), start, why)
        sc.print_rows(results[r0])
        return sc.finish(args, xlsx, CARRIER, results)

    last = block_info()
    if last and not args.force:
        left = timedelta(hours=args.cooldown) - (datetime.now() - last[0])
        if left.total_seconds() > 0:
            h, m = divmod(int(left.total_seconds() // 60), 60)
            print(f"\nCOSCO blocked us at {last[0]:%d-%b %H:%M} ({last[1]}).\n"
                  f"Not contacting COSCO for another {h}h {m:02d}m, so the block can clear.\n"
                  f"(Use --force only if you are sure, or delete {BLOCK_FILE.name}.)")
            return 3
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Playwright missing. Run: pip install playwright openpyxl")
    raw = Path("raw_COSCO")
    raw.mkdir(exist_ok=True)
    end = start + timedelta(weeks=args.weeks)
    stop_reason = None
    with sync_playwright() as p:
        kw = dict(user_data_dir=str(Path(args.profile).resolve()), headless=args.headless,
                  no_viewport=True, args=["--start-maximized"])
        try:
            context = p.chromium.launch_persistent_context(channel="chrome", **kw)
        except Exception:
            context = p.chromium.launch_persistent_context(**kw)
        page = context.pages[0] if context.pages else context.new_page()
        try:
            resp = page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60000)
            if resp is not None and resp.status in BLOCK_STATUSES:
                stop_reason = f"HTTP {resp.status} on the search page"
            page.wait_for_timeout(4000)                        # let the page set its own cookies / headers
        except Exception as e:                                 # noqa
            stop_reason = None
            print(f"Could not open the COSCO page: {str(e)[:150]}")
            failed.extend(routes)
            routes = []
        cache, first = {}, True
        for my_pol, my_pod in routes:
            if stop_reason:
                break
            ts = accept_ts((my_pol, my_pod))
            print(f"\n{my_pol} -> {my_pod}  [{sc.mode_text(ts)}]")
            if not first:
                time.sleep(args.pause)
            first = False
            if page.is_closed():
                page = context.new_page()
                page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60000)
            ends, err = [], None
            for code in (my_pol, my_pod):
                city, err = find_city(page, code, cache)
                if err:
                    break
                ends.append(city)
            if err:
                if err.startswith("blocked: "):
                    stop_reason = err[9:]
                    break
                print(f"    {err}")
                failed.append((my_pol, my_pod))
                continue
            time.sleep(1.5)
            payload = {"fromDate": f"{start:%Y-%m-%d}", "pickup": "B", "delivery": "B", "estimateDate": "D",
                       "toDate": f"{end:%Y-%m-%d}", "originCityUuid": ends[0]["uuid"],
                       "destinationCityUuid": ends[1]["uuid"], "originCity": ends[0]["name"],
                       "destinationCity": ends[1]["name"], "cargoNature": "All"}
            res = call(page, SEARCH_API, "POST", payload)
            why_blocked = blocked_reason(res) if "error" not in res else None
            if why_blocked:
                stop_reason = why_blocked
                break
            if "error" in res or res.get("status") != 200:
                print(f"    no data received" + (f" (HTTP {res.get('status')})" if "status" in res else f" ({res['error']})"))
                failed.append((my_pol, my_pod))
                continue
            try:
                body = json.loads(res["text"])
            except ValueError:
                print("    COSCO answered something that is not JSON")
                failed.append((my_pol, my_pod))
                continue
            (raw / f"{my_pol}_{my_pod}_{datetime.now():%Y%m%d_%H%M%S}.json").write_text(
                json.dumps(body, indent=1, ensure_ascii=False), encoding="utf-8")
            if str(body.get("code")) != "200":
                print(f"    COSCO message: {body.get('message')}")
                failed.append((my_pol, my_pod))
                continue
            stats = {}
            rows = parse(body, my_pol, my_pod, ts, start, stats)
            n = stats.pop("routings", 0)
            if not n:
                print("    COSCO has no sailings for this route in the window")
            else:
                print(f"    {n} routings from COSCO -> {len(rows)} kept")
            for reason, c in stats.items():
                print(f"      skipped {c}: {reason}")
            sc.print_rows(rows)
            results[(my_pol, my_pod)] = rows
        context.close()

    if stop_reason:
        mark_blocked(stop_reason)
        print(f"\n    BLOCKED by COSCO ({stop_reason}). Stopping now - no more requests.")
        done = set(results) | set(failed)
        left_routes = [r for r in routes if r not in done]
        failed.extend(left_routes[:1])
        rc = sc.finish(args, xlsx, CARRIER, results, failed)
        print(f"\nCOSCO run stopped early: {stop_reason}.")
        if left_routes:
            print("Not searched / not finished: " + ", ".join(f"{a}-{b}" for a, b in left_routes))
        print(f"The script will refuse to contact COSCO for {args.cooldown:g} hours. Rows already collected were saved.")
        return 3
    return sc.finish(args, xlsx, CARRIER, results, failed)


if __name__ == "__main__":
    sys.exit(main())
