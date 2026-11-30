"""
hede.py - HEDE (Hongkong) International Shipping schedules (PDF) -> route sheets.
Needs schedule_common.py in the same folder.  Extra setup once:  pip install pdfplumber

Picks the NEWEST PDF in your HEDE folder by the date at the start of its file name
(e.g. "20260629_140719_Transshipment_Schedule-...pdf" = 29 Jun 2026, 14:07:19),
reads every page (one page per origin, e.g. Ho Chi Minh and Haiphong) and fills
the route sheets like the other carriers (only HEDE rows are replaced).

Each sailing = feeder to Nansha + HDS3 vessel to Los Angeles:
    Vessel   = "GREEN PARK 2623N + HANSA DUBURG 2606E / CVTI+HDS3"
    ETD      = feeder ETD at origin             ETA = ETA Los Angeles
    CY / SI  = from the remark, e.g. "CY Cut-off: per Fri 12:00" -> the Friday 12:00 before ETD
    Transit port = Nansha

Run:
    py hede.py                      (newest file in the HEDE folder)
    py hede.py --dry-run
    py hede.py --file "D:\\...\\some_schedule.pdf"     (a specific file)
"""

import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import schedule_common as sc

CARRIER = "HEDE"
DEFAULT_FOLDER = r"E:\Dropbox\CARGONET\My Automation\HEDE schedule"

# HEDE goes via Nansha (transshipment) on every sailing, so these must be True
ROUTE_RULES = {
    ("HPH", "LAX"): True,
    ("HCM", "LAX"): True,
}
# names in the PDF title -> your codes
PLACE_CODES = {"HAIPHONG": "HPH", "HAI PHONG": "HPH", "HO CHI MINH": "HCM", "CAI MEP": "HCM",
               "DA NANG": "DAD", "LOS ANGELES": "LAX", "LONG BEACH": "LAX", "NEW YORK": "NYC",
               "SAVANNAH": "SAV", "HOUSTON": "HOU", "BALTIMORE": "BAL", "MIAMI": "MIA"}
MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
                                      "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
WEEKDAYS = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}

TITLE_RE = re.compile(r"([A-Z][A-Z ]+?)\s+(?:CITY\s+)?TO\s+([A-Z][A-Z ]+?)\s+(?:EXPRESS|DIRECT|SERVICE|VESSEL)\b"
                      r".*?SCHEDULE\s+([A-Za-z]{3})[a-z]*\.?\s*(\d{4})")
SERVICE_RE = re.compile(r"([A-Z0-9]{2,8})\s+SERVICE\s*[:：]")
MD = r"(\d{1,2}/\d{1,2})"
NAME = r"([A-Z][A-Z0-9 .'\-]*?[A-Z0-9.])"
VOY = r"(\d{3,5}[A-Z]?)"
ROW_RE = re.compile(NAME + r"\s+" + VOY + r"\s+" + MD + r"\s+" + MD + r"\s+" + NAME + r"\s+" + VOY
                    + r"\s+" + MD + r"\s+" + MD + r"\s+" + MD + r"(?:\s+" + MD + r")?")
CUTOFF_RE = re.compile(r"\b(CY|SI)\s+Cut-?off\s+Time:\s*per\s+([A-Za-z]{3})\w*\s+(\d{1,2}:\d{2})", re.I)
FILE_DATE_RE = re.compile(r"(20\d{2})(\d{2})(\d{2})(?:[_\- ]?(\d{2})(\d{2})(\d{2}))?")


# ----------------------------------------------------------------- newest file
def file_stamp(path):
    """Date (and time, if present) at the start of the file name -> datetime, or None."""
    m = FILE_DATE_RE.search(path.stem)
    if not m:
        return None
    try:
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
        if m[4]:
            return datetime(y, mo, d, int(m[4]), int(m[5]), int(m[6]))
        return datetime(y, mo, d)
    except ValueError:                      # e.g. "20261399" is not a date
        return None


def newest_pdf(folder):
    files = [(file_stamp(p), p) for p in Path(folder).glob("*.pdf")]
    dated = [(t, p) for t, p in files if t]
    undated = [p.name for t, p in files if not t]
    if undated:
        print(f"    ignored (no date in name): {', '.join(undated[:5])}" + (" ..." if len(undated) > 5 else ""))
    if not dated:
        return None, None
    return max(dated, key=lambda x: (x[0], x[1].name))


# ----------------------------------------------------------------- parsing
def full_date(md, ref):
    """'7/22' -> datetime, choosing the year closest to the schedule's month (handles Dec->Jan)."""
    mo, d = (int(x) for x in md.split("/"))
    best = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            c = datetime(y, mo, d)
        except ValueError:
            continue
        if best is None or abs((c - ref).days) < abs((best - ref).days):
            best = c
    return best


def place_code(name):
    """'HO CHI MINH' / 'LOS ANGELES' -> your code (longest known name found in the text)."""
    n = re.sub(r"\s+", " ", name).strip().upper()
    for key in sorted(PLACE_CODES, key=len, reverse=True):
        if key in n:
            return PLACE_CODES[key]
    return None


def cutoff_before(etd, rule):
    """rule = (weekday, 'HH:MM') -> that weekday/time strictly before the ETD day."""
    if not rule or not etd:
        return None
    wd, hm = rule
    back = (etd.weekday() - wd) % 7 or 7
    h, m = hm.split(":")
    return (etd - timedelta(days=back)).replace(hour=int(h), minute=int(m))


def parse_page(text):
    """-> (origin code, dest code, rows-without-pol/pod, info) for one PDF page, or None."""
    t = TITLE_RE.search(text)
    if not t:
        return None
    origin, dest = place_code(t[1]), place_code(t[2])
    ref = datetime(int(t[4]), MONTHS.get(t[3].upper()[:3], 1), 15)
    services = SERVICE_RE.findall(text)
    service = "+".join(dict.fromkeys(services))
    rules = {}
    for kind, wd, hm in CUTOFF_RE.findall(text):
        if wd.upper()[:3] in WEEKDAYS:
            rules[kind.upper()] = (WEEKDAYS[wd.upper()[:3]], hm)
    sailings = []
    for line in text.splitlines():
        m = ROW_RE.search(re.sub(r"\s+", " ", line))
        if not m:
            continue
        etd = full_date(m[3], ref)
        eta = full_date(m[9], ref)            # ETA Los Angeles
        sailings.append({
            "vessel": f"{m[1].strip()} {m[2]} + {m[5].strip()} {m[6]}" + (f" / {service}" if service else ""),
            "etd": etd, "eta": eta,
            "cy": cutoff_before(etd, rules.get("CY")), "si": cutoff_before(etd, rules.get("SI")),
            "ts_port": "Nansha", "service": service,
        })
    info = {"title": t[0], "origin_name": t[1].strip(), "dest_name": t[2].strip(), "rules": rules}
    return origin, dest, sailings, info


def read_pdf(path):
    import pdfplumber
    with pdfplumber.open(str(path)) as pdf:
        return [page.extract_text() or "" for page in pdf.pages]


# ----------------------------------------------------------------- main
def main():
    sc.setup_console()
    ap = sc.base_parser(CARRIER)
    ap.add_argument("--folder", default=DEFAULT_FOLDER, help="Folder with the HEDE PDFs")
    ap.add_argument("--file", help="Use this PDF instead of the newest one in the folder")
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

    if args.file:
        pdf = Path(args.file)
        if not pdf.exists():
            sys.exit(f"File not found: {pdf}")
    else:
        folder = Path(args.folder)
        if not folder.exists():
            sys.exit(f"HEDE folder not found: {folder}\n(use --folder \"path\" if it moved)")
        stamp, pdf = newest_pdf(folder)
        if not pdf:
            sys.exit(f"No PDF with a date in its name (like 20260629_...) in {folder}")
        print(f"\nNewest HEDE file: {pdf.name}  (dated {stamp:%d-%b-%Y %H:%M})")

    pages = read_pdf(pdf)
    found = {}
    for i, text in enumerate(pages, 1):
        parsed = parse_page(text)
        if not parsed:
            continue
        origin, dest, sailings, info = parsed
        print(f"  page {i}: {info['origin_name'].title()} -> {info['dest_name'].title()}  "
              f"({len(sailings)} sailings)" + ("" if origin and dest else "  - port not recognised, skipped"))
        if origin and dest:
            found.setdefault((origin, dest), []).extend(sailings)
    if not found:
        print("No schedule table recognised in this PDF - send Claude the file so the reader can be adjusted.")
        return 2

    results, failed = {}, []
    latest_etd = max((s["etd"] for v in found.values() for s in v if s["etd"]), default=None)
    for route in routes:
        ts = accept_ts(route)
        print(f"\n{route[0]} -> {route[1]}  [{sc.mode_text(ts)}]")
        if route not in found:
            print("    not in this PDF.")
            continue
        if not ts:
            print("    direct only - HEDE has no direct sailings (all via Nansha). Skipped.")
            results[route] = []
            continue
        rows = [dict(s, pol=route[0], pod=route[1]) for s in found[route]
                if s["etd"] and start <= s["etd"].date() <= end]
        rows = sc.dedupe_sort(rows)
        print(f"    {len(found[route])} sailings in the PDF -> {len(rows)} in your window ({start} + {args.weeks} weeks)")
        sc.print_rows(rows)
        results[route] = rows
    if latest_etd and latest_etd.date() < start:
        print(f"\nNOTE: the newest HEDE file only has sailings up to {latest_etd:%d-%b-%Y}. "
              "Save a newer HEDE schedule in the folder, or use --from to look at an earlier date.")
    return sc.finish(args, xlsx, CARRIER, results, failed)


if __name__ == "__main__":
    sys.exit(main())
