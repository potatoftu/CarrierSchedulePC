"""
msk.py - Maersk (MSK) schedules -> route sheets.  Needs schedule_common.py in the same folder.

Based on your msk_schedule_scraper.py: opens maersk.com once in Chrome (Maersk's page
sets up the session), then asks the same Maersk data services the page uses:
place lookup -> schedule search -> deadlines. A Chrome window opens - leave it alone.

For LAX it searches both Los Angeles and Long Beach (both count as LAX).

Mapping: ETD = departure from the origin terminal | ETA = arrival at the destination terminal |
         CY cut off = "Container gate-in" | SI/DOC cut off = "Shipping Instructions" deadline.
Container: 40' Dry High (Maersk's page default). Routings with rail / truck legs are skipped.

Run:
    py msk.py                       (all routes in ROUTE_RULES)
    py msk.py --pol HPH
"""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import schedule_common as sc

CARRIER = "MSK"
PAGE = "https://www.maersk.com/schedules/pointToPoint"
API = "https://api.maersk.com"

# term = typed into Maersk's place search; match = how to recognise the right entry;
# preset = (geo id, rkst code) known from your recording, used if the lookup fails
PORTS = {
    "HPH": {"term": ["haiphong", "hai phong"],
            "match": lambda c: c["countryCode"] == "VN" and "lach huyen" in c["cityName"].lower()},
    "HCM": {"term": ["vung ta"], "match": lambda c: c["countryCode"] == "VN" and c["cityName"].lower() == "vung tau",
            "preset": ("1UITQ9WIU8H33", "VNVUN")},
    "LAX": {"term": ["los ange"], "match": lambda c: c["countryCode"] == "US" and c["cityName"].lower() == "los angeles",
            "preset": ("2LMUYHDQXMRNJ", "USLSA")},
    "LGB": {"term": ["long beach"], "match": lambda c: c["countryCode"] == "US" and c["cityName"].lower() == "long beach"
            and c.get("regionCode") == "CA"},
    "NYC": {"term": ["newark"], "match": lambda c: c["countryCode"] == "US" and c["cityName"].lower() == "newark"
            and c.get("regionCode") == "NJ"},
    "SAV": {"term": ["savannah"], "match": lambda c: c["countryCode"] == "US" and c["cityName"].lower() == "savannah"
            and c.get("regionCode") == "GA"},
    "HOU": {"term": ["houston"], "match": lambda c: c["countryCode"] == "US" and c["cityName"].lower() == "houston"
            and c.get("regionCode") == "TX"},
    "BAL": {"term": ["baltimore"], "match": lambda c: c["countryCode"] == "US" and c["cityName"].lower() == "baltimore"
            and c.get("regionCode") == "MD"},
    "MIA": {"term": ["miami"], "match": lambda c: c["countryCode"] == "US" and c["cityName"].lower() == "miami"
            and c.get("regionCode") == "FL"},
}

# a route to LAX also searches Long Beach (both are accepted as LAX)
ALSO_SEARCH = {"LAX": ["LAX", "LGB"]}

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
    ("HCM", "BAL"): True,
    ("HCM", "HOU"): True,
    ("HCM", "MIA"): True,
}
LAND_TYPES = ("RAIL", "TRUCK", "ROAD", "INTERMODAL")
NO_SCHEDULE_STATUSES = (404, 422)     # Maersk's "No schedules available for the combination" answers


def iso(s):
    try:
        return datetime.fromisoformat(str(s)[:19]) if s else None
    except ValueError:
        return None


def place_name(call):
    loc = (call or {}).get("location") or {}
    fac = loc.get("facility") or {}
    for v in (loc.get("cityName"), (loc.get("city") or {}).get("cityName") if isinstance(loc.get("city"), dict) else None,
              fac.get("cityName"), fac.get("facilityName"), loc.get("name")):
        if v:
            return str(v).split(",")[0].strip().title()
    return ""


def parse_routings(body):
    rows, land_skipped = [], 0
    for rt in body.get("routings", []) or []:
        all_legs = rt.get("routingLegs", []) or []
        types = [str((l.get("carriage") or {}).get("carriageType") or "").upper() for l in all_legs]
        if any(any(k in t for k in LAND_TYPES) for t in types):
            land_skipped += 1
            continue
        legs = [l for l in all_legs if (l.get("carriage") or {}).get("carriageType") == "OCEAN"]
        if not legs:
            continue
        first, last = legs[0]["carriage"], legs[-1]["carriage"]
        s, e = first["vesselPortCallStart"], last["vesselPortCallEnd"]
        names, services = [], []
        for l in legs:
            c = l["carriage"]
            names.append(f'{c["vessel"]["vesselName"]} {c["vesselPortCallStart"].get("departureVoyageNumber", "")}'.strip())
            sv = (c["vesselPortCallStart"].get("departureService") or {}).get("serviceName")
            if sv and sv not in services:
                services.append(sv)
        fac = (s.get("location") or {}).get("facility") or {}
        geo = next((a["alternativeCode"] for a in fac.get("alternativeCodes", [])
                    if a.get("alternativeCodeType") == "GEO_ID"), None)
        via = list(dict.fromkeys(n for n in (place_name(l["carriage"].get("vesselPortCallEnd")) for l in legs[:-1]) if n))
        rows.append({
            "direct": len(legs) == 1 and not [t for t in types if t and t != "OCEAN"],
            "vessel": " + ".join(names), "service": "+".join(services),
            "etd": iso(s.get("estimatedTimeOfDeparture")), "eta": iso(e.get("estimatedTimeOfArrival")),
            "via": ", ".join(via),
            "key": (geo, first["vessel"].get("vesselMaerskCode"), s.get("departureVoyageNumber")),
            "cy": None, "si": None,
        })
    return rows, land_skipped


def apply_deadlines(rows, body):
    dl = {}
    for it in body or []:
        codes = {d.get("deadlineCode"): iso(d.get("deadline")) for d in it.get("deadlines", [])}
        dl[(it.get("facilityId"), it.get("vesselMaerskCode"), it.get("voyageNumber"))] = codes
    for r in rows:
        c = dl.get(r["key"], {})
        r["cy"] = c.get("SGIN")                           # Container gate-in
        r["si"] = c.get("SIAMS") or c.get("SINONAMS")     # Shipping Instructions


def routing_body(o_id, d_id, start, end):
    return {"requestType": "DATED_SCHEDULES", "includeFutureSchedules": True, "routingCondition": "PREFERRED",
            "exportServiceType": "CY", "importServiceType": "CY", "brandCode": "MSL",
            "startLocation": {"dataObject": "CITY", "alternativeCodes": [{"alternativeCodeType": "GEO_ID", "alternativeCode": o_id}], "cityCode": ""},
            "endLocation": {"dataObject": "CITY", "alternativeCodes": [{"alternativeCodeType": "GEO_ID", "alternativeCode": d_id}], "cityCode": ""},
            "timeRange": {"routingsBasedOn": "DEPARTURE_DATE", "earliestTime": start, "latestTime": end},
            "cargo": {"cargoType": "DRY", "isTemperatureControlRequired": False},
            "carriage": {"vessel": {"flagCountryCode": ""}},
            "equipment": {"equipmentSizeCode": "40", "equipmentTypeCode": "HDRY", "constructionMaterial": "",
                          "isEmpty": False, "isShipperOwned": False},
            "IsUseOfInternetMarkedRoutesOnly": False}


def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    args = ap.parse_args()
    xlsx = sc.check_workbook(args)
    routes, accept_ts, start = sc.select_routes(args, CARRIER, ROUTE_RULES)
    if not routes:
        return 0
    s_txt = start.isoformat()
    e_txt = (start + timedelta(days=7 * args.weeks)).isoformat()
    raw = Path("raw_MSK")
    raw.mkdir(exist_ok=True)

    from playwright.sync_api import sync_playwright
    results, failed, loc_cache = {}, [], {}
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=args.headless)
        except Exception:
            browser = p.chromium.launch(headless=args.headless)
        ctx = browser.new_context(viewport={"width": 1300, "height": 900})
        hdrs = {}

        def on_req(r):                    # reuse the headers Maersk's own page sends to its data services
            if not hdrs and r.url.startswith(API) and "/dqcs" not in r.url:
                hdrs.update({k: v for k, v in r.headers.items()
                             if k not in ("host", "content-length", "connection", "cookie") and not k.startswith(":")})
        ctx.on("request", on_req)
        page = ctx.new_page()
        page.goto(PAGE, wait_until="domcontentloaded", timeout=90000)
        for _ in range(60):
            if hdrs:
                break
            page.wait_for_timeout(500)
        page.wait_for_timeout(1500)
        print("Session ready." if hdrs else "Warning: could not read Maersk's request headers - continuing.")
        H = dict(hdrs)
        H["accept"] = "application/json, text/plain, */*"
        get = lambda url: ctx.request.get(url, headers=H)
        post = lambda url, data: ctx.request.post(url, data=json.dumps(data), headers={**H, "content-type": "application/json"})

        def locate(port):
            if port in loc_cache:
                return loc_cache[port]
            found = None
            for term in PORTS[port]["term"]:
                r = get(f"{API}/synergy/reference-data/geography/locations?cityName={term.replace(' ', '+')}"
                        f"&pageSize=25&sort=cityName&type=city")
                if r.status == 200:
                    ok = [c for c in r.json() if PORTS[port]["match"](c)]
                    ok.sort(key=lambda c: not c.get("hasMaerskContainerYard"))
                    if ok:
                        found = (ok[0]["maerskGeoLocationId"], ok[0].get("maerskRkstCode", ""), ok[0]["cityName"])
                        break
                else:
                    print(f"    place lookup '{term}' -> HTTP {r.status}")
            if not found and PORTS[port].get("preset"):
                found = (*PORTS[port]["preset"], port + " (preset)")
            loc_cache[port] = found
            return found

        for i, (my_pol, my_pod) in enumerate(routes):
            ts = accept_ts((my_pol, my_pod))
            print(f"\n{my_pol} -> {my_pod}  [{sc.mode_text(ts)}]")
            if my_pol not in PORTS or my_pod not in PORTS:
                print("    port not in PORTS list, skipped")
                failed.append((my_pol, my_pod))
                continue
            lo = locate(my_pol)
            if not lo:
                print(f"    Maersk place for {my_pol} not found - skipped.")
                failed.append((my_pol, my_pod))
                continue
            all_out, route_failed = [], False
            for k, pod_key in enumerate(ALSO_SEARCH.get(my_pod, [my_pod])):
                if i or k:
                    page.wait_for_timeout(int(args.pause * 1000))
                ld = locate(pod_key)
                if not ld:
                    print(f"    Maersk place for {pod_key} not found - this part skipped.")
                    if pod_key == my_pod:
                        route_failed = True
                        break
                    continue
                print(f"    from {lo[2]} [{lo[1]}]  to {ld[2]} [{ld[1]}]")
                r = post(f"{API}/routing-unified/routing/routings-queries", routing_body(lo[0], ld[0], s_txt, e_txt))
                # Maersk answers 422 (or 404 / an empty list) when its page would say
                # "No schedules available for the combination you have searched for."
                # = Maersk has no service to this port: skip it, it is not an error.
                no_schedules = r.status in NO_SCHEDULE_STATUSES
                body = None
                if r.status == 200:
                    try:
                        body = r.json()
                    except Exception:
                        body = None
                    no_schedules = not (body or {}).get("routings")
                if no_schedules:
                    print(f"    'No schedules available' = Maersk has no {lo[2]} -> {ld[2]} service. Skipped.")
                    continue
                if body is None:
                    if k > 0:              # extra search (Long Beach) failed: keep the other results
                        print(f"    {ld[2]} search did not work (HTTP {r.status}) - keeping the other results.")
                        continue
                    print(f"    schedule search refused: HTTP {r.status}  {r.text()[:150]}")
                    route_failed = True
                    break
                (raw / f"{my_pol}_{pod_key}_{datetime.now():%Y%m%d_%H%M%S}_routings.json").write_text(
                    json.dumps(body, indent=1, ensure_ascii=False), encoding="utf-8")
                allrows, land = parse_routings(body)
                rows = [x for x in allrows if (x["direct"] or ts) and x["etd"] and x["eta"] and x["etd"].date() >= start]
                print(f"    {len(allrows) + land} routings from Maersk ({sum(x['direct'] for x in allrows)} direct"
                      + (f", {land} rail/truck skipped" if land else "") + f") -> {len(rows)} kept")
                if rows:
                    items = [{"facilityId": key[0], "vesselMaerskCode": key[1], "voyageNumber": key[2],
                              "deadlineGroupName": "DOCUMENTATION"}
                             for key in dict.fromkeys(x["key"] for x in rows) if all(key)]
                    dr = post(f"{API}/deadlines/queries", items)
                    if dr.status == 200:
                        apply_deadlines(rows, dr.json())
                    else:
                        print(f"    deadlines request refused: HTTP {dr.status} (cut-offs left blank)")
                all_out += [{"pol": my_pol, "pod": my_pod,
                             "vessel": x["vessel"] + (f" / {x['service']}" if x["service"] else ""),
                             "etd": sc.day(x["etd"]), "eta": sc.day(x["eta"]), "cy": x["cy"], "si": x["si"],
                             "ts_port": "direct" if x["direct"] else (x["via"] or "transit"), "service": x["service"]}
                            for x in rows]
            if route_failed:
                print("    not all searches for this route worked - existing MSK rows kept.")
                failed.append((my_pol, my_pod))
                continue
            out = sc.dedupe_sort(all_out)
            if len(all_out) > len(out):
                print(f"    {len(all_out) - len(out)} sailing(s) found in both the Los Angeles and Long Beach "
                      "searches - each written once.")
            sc.print_rows(out)
            results[(my_pol, my_pod)] = out
        browser.close()
    return sc.finish(args, xlsx, CARRIER, results, failed)


if __name__ == "__main__":
    sys.exit(main())
