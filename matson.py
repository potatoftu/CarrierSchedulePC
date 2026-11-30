"""
matson.py - Matson schedules (PDF from matson.com.cn) -> route sheets.
Needs schedule_common.py in the same folder.  Extra setup once:  pip install pdfplumber

Matson publishes one PDF per origin: a JJ Shipping feeder to Shanghai, then Matson's
CLX or MAX express to Long Beach. Every feeder connects to BOTH the CLX and the MAX
sailing, so each feeder gives 2 rows:
    Vessel   = "MILD WALTZ 2640N + LURLINE 104E / CLX"   (Long Beach counts as LAX)
    ETD      = ETD Haiphong / Ho Chi Minh (feeder)    ETA = ETA Long Beach
    CY       = feeder CY CUT OFF                      SI  = from the PDF note
                                                            (e.g. "per TUE 12:00" -> the Tuesday
                                                            12:00 on/before the CY cut-off day)
    Transit port = Shanghai                           Service = CLX or MAX

Run:
    py matson.py                    (HPH->LAX and HCM->LAX)
    py matson.py --pol HPH --dry-run
"""

import re
import sys
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import schedule_common as sc

CARRIER = "MATSON"
PDF_URLS = {
    "HPH": "https://www.matson.com.cn/pdf/sched/Matson_Haiphong_Schedule.pdf",
    "HCM": "https://www.matson.com.cn/pdf/sched/Matson_HoChiMinh_Schedule.pdf",
}
# Matson goes via Shanghai (transshipment) on every sailing, so these must be True
ROUTE_RULES = {
    ("HPH", "LAX"): True,
    ("HCM", "LAX"): True,
}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

D = r"(\d{4}/\d{1,2}/\d{1,2})"
NAME = r"([A-Z][A-Z0-9 .'\-]*?[A-Z0-9.])"
FEEDER_RE = re.compile(NAME + r"\s+(\d{3,4}[A-Z])\s+" + D + r"\s+(\d{1,2}:\d{2})\s+" + D + r"\s+" + D)
MOTHER_RE = re.compile(r"(?<![A-Z0-9])([A-Z]{2,5})\s+" + NAME + r"\s+(\d{3,4}[A-Z])\s+" + D + r"\s+" + D + r"(?!\S)")
SI_RE = re.compile(r"SI\s+Cut-?off\s+Time:\s*per\s+([A-Z]{3})\w*\s+(\d{1,2}:\d{2})", re.I)
WEEKDAYS = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}


def d(s):
    return datetime.strptime(s, "%Y/%m/%d")


def get_pdf(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except Exception as e:
        print(f"    plain download failed ({type(e).__name__}), trying through the browser engine...")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.request.new_context(extra_http_headers={"User-Agent": UA})
        r = ctx.get(url, timeout=90000)
        if not r.ok:
            raise RuntimeError(f"HTTP {r.status}")
        return r.body()


def pdf_text(data):
    import io
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def parse_text(text, my_pol, my_pod, start, end):
    """Feeders and Matson vessels come out in any order -> match them by Shanghai dates."""
    feeders, mothers = [], []
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        m = FEEDER_RE.search(line)                  # a feeder may share a line with a Matson vessel
        if m:
            h, mi = m[4].split(":")
            feeders.append({"vessel": m[1].strip(), "voy": m[2],
                            "cy": d(m[3]).replace(hour=int(h), minute=int(mi)),
                            "etd": d(m[5]), "eta_sha": d(m[6])})
            line = (line[:m.start()] + " " + line[m.end():]).strip()
        for m in MOTHER_RE.finditer(line):
            mothers.append({"svc": m[1], "vessel": m[2].strip(), "voy": m[3],
                            "etd_sha": d(m[4]), "eta_lgb": d(m[5])})
    si_rule = SI_RE.search(text)
    feeders.sort(key=lambda f: f["eta_sha"])
    mothers.sort(key=lambda x: x["etd_sha"])

    rows, unmatched = [], 0
    for i, f in enumerate(feeders):
        nxt = feeders[i + 1]["eta_sha"] if i + 1 < len(feeders) else f["eta_sha"] + timedelta(days=7)
        links = [x for x in mothers if f["eta_sha"] <= x["etd_sha"] < nxt]
        if not links:
            unmatched += 1
            continue
        si = None
        if si_rule and f["cy"]:
            wd = WEEKDAYS.get(si_rule[1].upper()[:3])
            if wd is not None:
                h, mi = si_rule[2].split(":")
                day0 = f["cy"].replace(hour=0, minute=0)
                si = (day0 - timedelta(days=(day0.weekday() - wd) % 7)).replace(hour=int(h), minute=int(mi))
        if not (start <= f["etd"].date() <= end):
            continue
        for x in links:
            rows.append({"pol": my_pol, "pod": my_pod,
                         "vessel": f"{f['vessel']} {f['voy']} + {x['vessel']} {x['voy']} / {x['svc']}",
                         "etd": f["etd"], "eta": x["eta_lgb"], "cy": f["cy"], "si": si,
                         "ts_port": "Shanghai", "service": x["svc"]})
    return sc.dedupe_sort(rows), len(feeders), len(mothers), unmatched


def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    ap.add_argument("--from-pdf", help="Use a saved Matson PDF instead of downloading (testing)")
    ap.add_argument("--from-text", help="Use extracted PDF text instead of downloading (testing)")
    args = ap.parse_args()
    xlsx = sc.check_workbook(args)
    routes, accept_ts, start = sc.select_routes(args, CARRIER, ROUTE_RULES)
    if not routes:
        return 0
    try:
        import pdfplumber  # noqa: F401
    except ImportError:
        sys.exit("pdfplumber is missing. Run once:  pip install pdfplumber")
    end = start + timedelta(days=7 * args.weeks)
    raw = Path("raw_MATSON")
    raw.mkdir(exist_ok=True)

    results, failed = {}, []
    for my_pol, my_pod in routes:
        print(f"\n{my_pol} -> {my_pod}  [{sc.mode_text(accept_ts((my_pol, my_pod)))}]")
        if not accept_ts((my_pol, my_pod)):
            print("    direct only - Matson has no direct sailings (all via Shanghai). Skipped.")
            results[(my_pol, my_pod)] = []
            continue
        if my_pod != "LAX" or my_pol not in PDF_URLS:
            print("    Matson schedule only covers HPH/HCM -> Long Beach (LAX). Skipped.")
            failed.append((my_pol, my_pod))
            continue
        try:
            if args.from_text:
                text = Path(args.from_text).read_text(encoding="utf-8")
            else:
                if args.from_pdf:
                    data = Path(args.from_pdf).read_bytes()
                else:
                    print(f"    downloading {PDF_URLS[my_pol]}")
                    data = get_pdf(PDF_URLS[my_pol])
                    (raw / f"{my_pol}_{datetime.now():%Y%m%d_%H%M%S}.pdf").write_bytes(data)
                text = pdf_text(data)
        except Exception as e:
            print(f"    FAILED to get the schedule: {type(e).__name__}: {str(e)[:150]}")
            failed.append((my_pol, my_pod))
            continue
        rows, nf, nm, unmatched = parse_text(text, my_pol, my_pod, start, end)
        print(f"    PDF: {nf} feeders, {nm} Matson sailings -> {len(rows)} rows in your window"
              + (f" ({unmatched} feeder(s) without a Matson connection)" if unmatched else ""))
        if nf == 0 or nm == 0:
            print("    The PDF layout may have changed - send Claude the file from the raw_MATSON folder.")
            failed.append((my_pol, my_pod))
            continue
        sc.print_rows(rows)
        results[(my_pol, my_pod)] = rows
        if args.from_text or args.from_pdf:
            break
    return sc.finish(args, xlsx, CARRIER, results, failed)


if __name__ == "__main__":
    sys.exit(main())
