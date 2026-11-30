"""
zim.py - ZIM schedules -> route sheets.   Needs schedule_common.py in the same folder.

Based on your zim_schedule_scraper.py: opens ZIM's point-to-point page in Chrome for each
route (fresh session per route; --one-session = one session for all routes, experimental) and
reads the data the page loads (digitalSchedules/PointToPoint).
Block protection: each route is searched ONCE (no retries). If ZIM shows Access Denied /
HTTP 403 / 429, the run stops immediately, the routes already collected are saved, and
zim_blocked.txt is written: the script then refuses to contact ZIM for 12 hours
(--cooldown to change). It also stops if ZIM answers nothing twice in a row.

Run:
    py zim.py                       (all routes in ROUTE_RULES)
    py zim.py --pol HCM             (only HCM routes)
    py zim.py --pause 10            (slower, gentler)
"""

import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import schedule_common as sc

CARRIER = "ZIM"
PAGE_URL = "https://www.zim.com/schedules/point-to-point"
API_PART = "digitalSchedules/PointToPoint"

# your code -> ZIM port codes (first one tried first)
PORTS = {
    "HPH": ["VNHAI"],
    "HCM": ["VNTCT"],                    # Cai Mep, Vietnam (ZIM's own code, seen on zim.com)
    "LAX": ["USLAX"],
    "NYC": ["USNYC"],
    "SAV": ["USSAV"],
    "HOU": ["USIAH"],                    # Houston (TX) port in ZIM = USIAH (USHOU = inland, truck/rail only)
    "BAL": ["USBAL"],
    "MIA": ["USMIA"],
}

# False = direct only, True = direct + transshipment
ROUTE_RULES = {
    ("HPH", "LAX"): False,
    ("HPH", "NYC"): False,
    ("HPH", "SAV"): False,
    ("HPH", "BAL"): False,
    ("HPH", "HOU"): True,
    ("HPH", "MIA"): True,

    ("HCM", "LAX"): False,
    ("HCM", "NYC"): False,
    ("HCM", "SAV"): False,
    ("HCM", "BAL"): False,
    ("HCM", "HOU"): True,
    ("HCM", "MIA"): True,
}

ARRIVAL_KEYS = ("arrivalPortName", "arrivalPort", "portOfDischargeName", "portOfDischarge", "toPortName",
                "toPort", "destinationPortName", "destinationPort", "podName", "arrivalPortCode", "toPortCode")
DEPARTURE_KEYS = ("departurePortName", "departurePort", "portOfLoadingName", "portOfLoading", "fromPortName",
                  "fromPort", "originPortName", "originPort", "polName", "departurePortCode", "fromPortCode")


def iso(s):
    try:
        return datetime.fromisoformat(str(s)[:19]) if s else None
    except ValueError:
        return None


def port_of(leg, keys):
    for k in keys:
        v = leg.get(k)
        if isinstance(v, dict):
            v = v.get("name") or v.get("portName") or v.get("code")
        if v:
            return str(v).split(",")[0].split(";")[0].split("(")[0].strip().title()
    return ""


def leg_text(l):
    parts = [f'{str(l.get("vesselName", "")).strip()} ({str(l.get("vesselCode", "")).strip()})']
    parts += [str(l[k]).strip() for k in ("voyageNumber", "leg") if str(l.get(k) or "").strip()]
    return " / ".join(parts)


def parse(body, my_pol, my_pod, include_ts, start, stats=None):
    """stats (optional dict) collects why routings were skipped."""
    rows = []
    stats = {} if stats is None else stats
    skip = lambda why: stats.__setitem__(why, stats.get(why, 0) + 1)
    for route in (body or {}).get("routes", []) or []:
        legs = [l for l in route if isinstance(l, dict)]
        land = [l for l in legs if sc.norm(l.get("vesselName")) == "LAND TRANS"]
        ocean = [l for l in legs if l.get("vesselCode") and l not in land]
        if not ocean:
            skip("no vessel leg")
            continue
        if land:                                 # trucking / rail routings are not port to port
            skip("include truck/rail (Land Trans)")
            continue
        direct = len(ocean) == 1
        if not direct and not include_ts:
            skip("transshipment (route is direct only)")
            continue
        first, last = ocean[0], ocean[-1]
        etd, eta = iso(first.get("departureDate")), iso(last.get("arrivalDate"))
        if not etd or not eta:
            skip("missing dates")
            continue
        if etd.date() < start:
            skip(f"departed before {start:%d-%b}")
            continue
        services = list(dict.fromkeys(str(l["line"]).strip() for l in ocean if l.get("line")))
        service = "+".join(services)
        vessel = " + ".join(leg_text(l) for l in ocean) + (f" / {service}" if service else "")
        if direct:
            ts_port = "direct"
        else:
            names = []
            for i, l in enumerate(ocean[:-1]):
                n = port_of(l, ARRIVAL_KEYS) or port_of(ocean[i + 1], DEPARTURE_KEYS)
                if n and n not in names:
                    names.append(n)
            ts_port = ", ".join(names) or "transit"
        rows.append({"pol": my_pol, "pod": my_pod, "vessel": vessel, "etd": sc.day(etd), "eta": sc.day(eta),
                     "cy": iso(first.get("containerClosingDate")), "si": iso(first.get("docClosingDate")),
                     "ts_port": ts_port, "service": service})
    return sc.dedupe_sort(rows)


# ----------------------------------------------------------------- block protection
BLOCK_FILE = Path("zim_blocked.txt")       # written when ZIM blocks us; read at the next start
BLOCK_STATUSES = (403, 429)
BLOCK_TEXT_JS = """() => {
  const t = ((document.title || '') + ' ' + (document.body ? document.body.innerText.slice(0, 3000) : '')).toLowerCase();
  return t.includes('access denied') || t.includes("you don't have permission") ||
         t.includes('errors.edgesuite.net') || t.includes('request unsuccessful') ||
         t.includes('too many requests');
}"""


def block_info():
    """-> (time, reason) of the last block, or None."""
    try:
        when, _, reason = BLOCK_FILE.read_text(encoding="utf-8").partition("\n")
        return datetime.fromisoformat(when.strip()), reason.strip()
    except Exception:
        return None


def mark_blocked(reason):
    BLOCK_FILE.write_text(f"{datetime.now().isoformat(timespec='seconds')}\n{reason}", encoding="utf-8")


def page_is_blocked(page):
    try:
        return bool(page.evaluate(BLOCK_TEXT_JS))
    except Exception:
        return False


INPAGE_API_JS = """
async (url) => {
  const r = await fetch(url, {
    credentials: 'include',
    headers: {
      'accept': 'application/json, text/plain, */*',
      'x-requested-with': 'XMLHttpRequest'
    }
  });
  let body = null;
  try { body = await r.json(); } catch (e) {}
  return {status: r.status, body: body};
}
"""


def human_nudge(page):
    """Simulate subtle mouse movement and scroll so Akamai sensor collects human telemetry."""
    try:
        page.mouse.move(320, 240, steps=6)
        page.wait_for_timeout(300)
        page.mouse.move(680, 410, steps=8)
        page.mouse.wheel(0, 120)
    except Exception:
        pass


def try_inpage_api(page, api_url, got):
    """Call ZIM's PointToPoint API directly inside the active page context (no page reload, keeps Akamai token)."""
    try:
        human_nudge(page)
        res = page.evaluate(INPAGE_API_JS, api_url)
        st = res.get("status", 0)
        got["status"] = st
        if st in BLOCK_STATUSES:
            got["blocked"] = f"in-page API answered HTTP {st}"
            return True
        if st == 200 and isinstance(res.get("body"), dict) and "routes" in res["body"]:
            got["body"] = res["body"]
            return True
    except Exception:
        pass
    return False


def fetch(page, o_code, d_code, start, weeks, interactive, agree_ms=3000, use_inpage_api=False, captured_api_base=None):
    """One search, no retries. Uses in-page fetch on subsequent routes to avoid Akamai page-reload blocks."""
    url = (f"{PAGE_URL}?portcode={o_code}%3B10&portdestinationcode={d_code}%3B10&direction=true"
           f"&fromdate={start:%d-%m-%Y}&weeksahead={weeks}&cargotype=false"
           f"&emissionstype=false&toggleemission=true")
    got = {}

    def on_resp(r):
        if API_PART in r.url:
            got["api_url"] = r.url
            got["status"] = r.status
            if r.status in BLOCK_STATUSES:
                got["blocked"] = f"schedule data answered HTTP {r.status}"
            elif r.status == 200:
                try:
                    got["body"] = r.json()
                except Exception:
                    pass

    page.on("response", on_resp)
    try:
        if use_inpage_api and captured_api_base and PAGE_URL in (page.url or ""):
            import re
            api_url = re.sub(r"portcode=[^&]+", f"portcode={o_code}%3B10", captured_api_base, flags=re.I)
            api_url = re.sub(r"portdestinationcode=[^&]+", f"portdestinationcode={d_code}%3B10", api_url, flags=re.I)
            if try_inpage_api(page, api_url, got):
                return got
            if "blocked" in got:
                return got

        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=90000)
            if resp is not None and resp.status in BLOCK_STATUSES:
                got["blocked"] = f"page answered HTTP {resp.status}"
                return got
        except Exception as e:
            print(f"    page load warning: {type(e).__name__}")
        human_nudge(page)
        if page_is_blocked(page):
            got["blocked"] = "page shows Access Denied"
            return got
        try:
            page.get_by_text("I Agree").click(timeout=agree_ms)
        except Exception:
            pass
        for sec in range(120 if interactive else 45):
            if "body" in got or "blocked" in got or got.get("status", 200) != 200:
                break
            if sec % 4 == 1:
                human_nudge(page)
            if sec % 3 == 0 and page_is_blocked(page):
                got["blocked"] = "page shows Access Denied"
                break
            if sec == 30 and interactive:
                print("    still waiting... if the browser shows a verification check, complete it there.")
            page.wait_for_timeout(1000)
    finally:
        try:
            page.remove_listener("response", on_resp)
        except Exception:
            pass
    return got

def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    ap.add_argument("--from-json", help="Use a saved ZIM JSON instead of the website (testing)")
    ap.add_argument("--cooldown", type=float, default=12,
                    help="Hours to wait after ZIM blocked us before trying again (default 12)")
    ap.add_argument("--force", action="store_true", help="Run even if ZIM blocked us recently")
    ap.add_argument("--profile", default="zim_profile",
                    help="Browser profile folder; keeps cookies and the verification between runs (default zim_profile)")
    ap.add_argument("--no-profile", action="store_true",
                    help="Do not use a saved profile: a fresh browser session for every route")
    ap.add_argument("--one-session", action="store_true",
                    help="Experimental: search all routes in ONE browser session (verify once). "
                         "Default = a fresh session per route, which ZIM has tolerated better.")
    args = ap.parse_args()
    xlsx = sc.check_workbook(args)
    routes, accept_ts, start = sc.select_routes(args, CARRIER, ROUTE_RULES)
    if not routes:
        return 0
    results, failed, stop_reason = {}, [], None

    if args.from_json:
        body = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        r0 = routes[0]
        results[r0] = parse(body, r0[0], r0[1], accept_ts(r0), start)
        sc.print_rows(results[r0])
        return sc.finish(args, xlsx, CARRIER, results)

    last = block_info()
    if last and not args.force:
        left = timedelta(hours=args.cooldown) - (datetime.now() - last[0])
        if left.total_seconds() > 0:
            h, m = divmod(int(left.total_seconds() // 60), 60)
            print(f"\nZIM blocked us at {last[0]:%d-%b %H:%M} ({last[1]}).\n"
                  f"Not contacting ZIM for another {h}h {m:02d}m, so the block can clear.\n"
                  f"(Use --force only if you are sure, or delete {BLOCK_FILE.name}.)")
            return 3
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Playwright missing. Run: pip install playwright openpyxl")
    raw = Path("raw_ZIM")
    raw.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = context = page = None
        persistent = not args.no_profile
        if persistent:
            # Like ONE / WHL / MSC: a real Chrome profile that keeps cookies and the verification you
            # passed by hand, so ZIM sees a returning browser instead of a brand-new one each time.
            kw = dict(user_data_dir=str(Path(args.profile).resolve()), headless=args.headless,
                      no_viewport=True, args=["--start-maximized", "--disable-blink-features=AutomationControlled"])
            try:
                context = p.chromium.launch_persistent_context(channel="chrome", **kw)
            except Exception:
                context = p.chromium.launch_persistent_context(**kw)
            page = context.pages[0] if context.pages else context.new_page()
        else:
            try:
                browser = p.chromium.launch(channel="chrome", headless=args.headless)
            except Exception:
                browser = p.chromium.launch(headless=args.headless)
            if args.one_session:       # experimental: one fresh session for all routes
                context = browser.new_context(viewport={"width": 1400, "height": 1000})
                page = context.new_page()
        reuse = persistent or args.one_session
        if reuse and routes:
            try:
                print("Warming up ZIM session...")
                resp0 = page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(3000)
                human_nudge(page)
                try:
                    page.get_by_text("I Agree").click(timeout=2500)
                except Exception:
                    pass
                if (resp0 is not None and resp0.status in BLOCK_STATUSES) or page_is_blocked(page):
                    mark_blocked("page answered HTTP 403 during warm-up")
                    print("    BLOCKED by ZIM on initial page load (HTTP 403). Clear zim_profile and wait/change IP before retrying.")
                    if context:
                        context.close()
                    return 3
            except Exception as e:
                print(f"    warm-up warning: {type(e).__name__}")
        first, silent, stop_reason = True, 0, None
        first_search = True
        captured_api_base = None
        for my_pol, my_pod in routes:
            ts = accept_ts((my_pol, my_pod))
            print(f"\n{my_pol} -> {my_pod}  [{sc.mode_text(ts)}]")
            body, answered = None, False
            for oc in PORTS.get(my_pol, [my_pol]):
                for dc in PORTS.get(my_pod, [my_pod]):
                    if not first:
                        import random
                        time.sleep(args.pause + random.uniform(1.5, 4.5))
                    first = False
                    if reuse:
                        if page.is_closed():              # you closed the tab: open a new one, same session
                            page = context.new_page()
                        use = page
                    else:                                 # default: fresh session for every route
                        use = browser.new_page(viewport={"width": 1400, "height": 1000})
                    got = fetch(use, oc, dc, start, args.weeks, not args.headless,
                                agree_ms=3000 if (first_search or not reuse) else 1000,
                                use_inpage_api=bool(reuse and not first_search and captured_api_base),
                                captured_api_base=captured_api_base)
                    if got.get("api_url"):
                        captured_api_base = got["api_url"]
                    first_search = False
                    if not reuse:
                        use.close()
                    if got.get("blocked"):
                        stop_reason = got["blocked"]
                        break
                    if "body" not in got:
                        print(f"    {oc} -> {dc}: no data received"
                              + (f" (HTTP {got['status']})" if "status" in got else ""))
                        continue
                    answered = True
                    (raw / f"{my_pol}_{my_pod}_{oc}_{dc}_{datetime.now():%Y%m%d_%H%M%S}.json").write_text(
                        json.dumps(got["body"], indent=1, ensure_ascii=False), encoding="utf-8")
                    if got["body"].get("routes"):
                        body = got["body"]
                        for my, code in ((my_pol, oc), (my_pod, dc)):   # remember the code that works
                            if my in PORTS and PORTS[my][0] != code:
                                PORTS[my] = [code] + [c for c in PORTS[my] if c != code]
                        break
                    print(f"    {oc} -> {dc}: ZIM has no sailings")
                if body is not None or stop_reason:
                    break
            if stop_reason:
                mark_blocked(stop_reason)
                print(f"    BLOCKED by ZIM ({stop_reason}). Stopping now - no more requests.")
                failed.append((my_pol, my_pod))
                break
            silent = 0 if answered else silent + 1
            if silent >= 2:
                stop_reason = "ZIM stopped answering (2 searches in a row with no data)"
                print(f"    {stop_reason}. Stopping to be safe.")
                failed.append((my_pol, my_pod))
                break
            if body is None:
                failed.append((my_pol, my_pod))
                continue
            why = {}
            rows = parse(body, my_pol, my_pod, ts, start, why)
            print(f"    {len(body['routes'])} routings from ZIM -> {len(rows)} kept")
            for reason, n in why.items():
                print(f"      skipped {n}: {reason}")
            sc.print_rows(rows)
            results[(my_pol, my_pod)] = rows
        if context:
            context.close()
        if browser:
            browser.close()
    rc = sc.finish(args, xlsx, CARRIER, results, failed)
    if stop_reason:
        left = [r for r in routes if r not in results]
        print(f"\nZIM run stopped early: {stop_reason}.")
        if left:
            print("Not searched / not finished: " + ", ".join(f"{a}-{b}" for a, b in left))
        if block_info():
            print(f"The script will refuse to contact ZIM for {args.cooldown:g} hours. Rows already "
                  "collected were saved.")
        return 3
    return rc


if __name__ == "__main__":
    sys.exit(main())
