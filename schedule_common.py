"""
schedule_common.py - shared code for one.py, msk.py, emc.py, whl.py, matson.py, hede.py, msc.py, zim.py, cma.py, cosco.py
(also supports applying cached/raw search results manually via: py schedule_common.py)

Workbook layout
  - One sheet per route, named like "HPH-LAX". A missing sheet is created from the
    "Schedule" sheet (header, column widths, formats).
  - Each carrier script only changes ITS OWN rows (same carrier + POL + POD).
    Other carriers' rows are never touched.
  - Only the searched window is updated (start date = today, unless --from, up to
    --weeks ahead). The carrier's rows departing BEFORE the window (e.g. yesterday and
    older) or after it are kept as they are - old schedules are never deleted.
    Inside the window the carrier's rows are replaced by the fresh search results.
  - Rates / Eff / Valid (columns L:Q) typed on a row are carried over to the new
    row with the same Vessel & Voyage.
"""

import argparse
import importlib.util
import json
import re
import shutil
import sys
import time
from copy import copy
from datetime import date, datetime, timedelta
from pathlib import Path

_RUN_START = time.time() - 2      # raw files saved after this moment belong to the current run
PENDING_FILE = "pending_updates.json"
ALL_CARRIERS = ["ONE", "MSK", "EMC", "WHL", "MATSON", "HEDE", "MSC", "ZIM", "CMA", "COSCO"]

TEMPLATE_SHEET = "Schedule"
C_POL, C_POD, C_CARRIER, C_VSL, C_ETD, C_ETA, C_TT, C_CY, C_SI, C_TSPORT, C_SVC = range(1, 12)
NCOL = 17
HEADERS = ["POL", "POD", "Carrier", "Vessel & Voyage (Feeder + M/V)", "ETD ", "ETA ", "Transit time",
           "CY/CARGO cut off", "SI/DOC  CUT OFF", "Transit port", "Service", "Rate/20DC", "Rate/40DC",
           "Rate/40HC", "Rate/45HC", "Eff", "Valid"]
FALLBACK_FORMATS = {C_ETD: "d\\-mmm", C_ETA: "d\\-mmm", C_TT: 'General" days"',
                    C_CY: 'ddd\\ dd\\-mmm" @ "hh:mm', C_SI: 'ddd\\ dd\\-mmm" @ "hh:mm'}


# ----------------------------------------------------------------- small helpers
def norm(s):
    return re.sub(r"\\s+", " ", str(s or "")).strip().upper()


def vessel_key(s):
    """Vessel & Voyage for matching old and new rows: ignores notes like "[POD Long Beach]"."""
    return norm(re.sub(r"\\[[^\\]]*\\]", " ", str(s or "")))


def day(dt):
    return dt.replace(hour=0, minute=0, second=0, microsecond=0) if dt else None


def setup_console():
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass


# ----------------------------------------------------------------- command line + routes
def base_parser(carrier):
    ap = argparse.ArgumentParser(description=f"Fill {carrier} schedules into the route sheets")
    ap.add_argument("--xlsx", default="Schedule_template.xlsx", help="Workbook (default Schedule_template.xlsx)")
    ap.add_argument("--pol", nargs="+", default=["ALL"], help="POL codes, or ALL (default)")
    ap.add_argument("--pod", nargs="+", default=["ALL"], help="POD codes, or ALL (default)")
    ap.add_argument("--weeks", type=int, default=4, help="Weeks ahead to search (default 4)")
    ap.add_argument("--from", dest="from_date", help="Start date YYYY-MM-DD (default today)")
    kind = ap.add_mutually_exclusive_group()
    kind.add_argument("--include-ts", action="store_true",
                      help="Direct + transshipment sailings on every route")
    kind.add_argument("--dr", "--direct-only", dest="direct_only", action="store_true",
                      help="Direct sailings only on every route")
    kind.add_argument("--ts", dest="ts_only", action="store_true",
                      help="Transshipment sailings only on every route")
    ap.add_argument("--pause", type=float, default=4, help="Seconds between searches (default 4)")
    ap.add_argument("--dry-run", action="store_true", help="Show results only, do not write")
    ap.add_argument("--backup", action="store_true",
                    help="Save a backup copy of the workbook in .\\backups before writing (off by default)")
    ap.add_argument("--no-backup", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--headless", action="store_true", help="Hide the browser window")
    ap.add_argument("--keep-cache", action="store_true",
                    help="Do not clear the browser profile cache after the run (cleared by default)")
    ap.add_argument("--keep-raw", action="store_true",
                    help="Keep the raw_<CARRIER> files (they are deleted after a successful write by default)")
    return ap


def select_routes(args, carrier, rules):
    """-> (route_list, accept_ts function, start date). Prints the plan."""
    pols = [p.upper() for p in args.pol]
    pods = [p.upper() for p in args.pod]
    use_rules = "ALL" in pols or "ALL" in pods
    if pols == ["ALL"]:
        pols = list(dict.fromkeys(a for a, _ in rules))
    if pods == ["ALL"]:
        pods = list(dict.fromkeys(b for _, b in rules))
    route_list = [(a, b) for a in pols for b in pods]
    if use_rules:
        route_list = [r for r in route_list if r in rules]

    def accept_ts(r):
        if args.include_ts or getattr(args, "ts_only", False):
            return True
        if args.direct_only:
            return False
        return rules.get(r, False)

    global _TS_ONLY
    _TS_ONLY = bool(getattr(args, "ts_only", False))
    args._accept_ts = accept_ts

    start = date.fromisoformat(args.from_date) if args.from_date else date.today()
    print(f"Carrier : {carrier}\nWindow  : {start} + {args.weeks} weeks")
    if not route_list:
        print(f"No {carrier} routes match --pol {' '.join(args.pol)} --pod {' '.join(args.pod)}. Nothing to do.")
        return [], accept_ts, start
    print("Routes  :")
    for r in route_list:
        print(f"    {r[0]} -> {r[1]}   {mode_text(accept_ts(r))}")
    return route_list, accept_ts, start


_TS_ONLY = False


def mode_text(ts):
    if not ts:
        return "direct only"
    return "transshipment only" if _TS_ONLY else "direct + transshipment"


def is_direct_row(ts_port):
    return str(ts_port or "").strip().lower() == "direct"


def sailing_key(r):
    """Same sailing = same vessel(s) + voyage(s) and same departure day."""
    vessels = vessel_key(str(r["vessel"]).split(" / ")[0])
    etd = r["etd"].date() if r.get("etd") else None
    return vessels, etd


def dedupe_sort(rows):
    """Remove repeated sailings (first one kept) and sort by ETD."""
    seen, out = set(), []
    for r in rows:
        k = sailing_key(r)
        if k not in seen:
            seen.add(k)
            out.append(r)
    out.sort(key=lambda r: (r["etd"] or datetime.max, r["vessel"]))
    return out


def print_rows(rows):
    f = lambda x, fmt: x.strftime(fmt) if x else "-"
    for d in rows:
        tt = (d["eta"] - d["etd"]).days if d["etd"] and d["eta"] else "?"
        print(f"    {str(d.get('pol', '-')):<4} {str(d.get('pod', '-')):<4} "
              f"{f(d['etd'], '%d-%b'):>6} -> {f(d['eta'], '%d-%b'):>6}  {tt:>3}d  "
              f"CY {f(d['cy'], '%d-%b %H:%M'):>12}  SI {f(d['si'], '%d-%b %H:%M'):>12}  "
              f"{str(d['ts_port'])[:14]:<14} {d['vessel']}")


# ----------------------------------------------------------------- workbook
def _capture_styles(ws):
    styles = {}
    if ws is None or ws.max_row < 2:
        return styles
    for c in range(1, NCOL + 1):
        cell = ws.cell(2, c)
        if cell.has_style:
            styles[c] = (copy(cell.font), copy(cell.border), copy(cell.fill), cell.number_format,
                         copy(cell.alignment), copy(cell.protection))
    return styles


def _any_route_sheet(wb):
    """With no "Schedule" sheet, an existing route sheet (e.g. HPH-LAX) is used as the template."""
    for name in wb.sheetnames:
        if re.fullmatch(r"[A-Z]{3}-[A-Z]{3}", name):
            return wb[name]
    return None


def _route_sheet(wb, pol, pod):
    name = f"{pol}-{pod}"
    if name in wb.sheetnames:
        return wb[name], False
    tpl = wb[TEMPLATE_SHEET] if TEMPLATE_SHEET in wb.sheetnames else _any_route_sheet(wb)
    if tpl is not None:
        ws = wb.copy_worksheet(tpl)
        ws.title = name
        ws.freeze_panes = tpl.freeze_panes
        for r in range(2, ws.max_row + 1):
            for c in range(1, ws.max_column + 1):
                ws.cell(r, c).value = None
    else:
        ws = wb.create_sheet(name)
        for c, h in enumerate(HEADERS, 1):
            ws.cell(1, c).value = h
    if "Ref" in wb.sheetnames:
        wb.move_sheet(ws, offset=wb.sheetnames.index("Ref") - wb.sheetnames.index(name))
    return ws, True


def _as_dt(v):
    """A cell value -> datetime (or None if it is not a date)."""
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    return None


def _write_rows(ws, pol, pod, rows, styles, carrier, window=None, kind=None):
    """window = (first_day, last_day): only this carrier's rows departing in it are replaced.
    kind = "direct" / "ts" / None: only rows of that kind are replaced (None = both)."""
    last = 1
    for r in range(2, ws.max_row + 1):
        if any(ws.cell(r, c).value not in (None, "") for c in range(1, NCOL + 1)):
            last = r
    old = [[ws.cell(r, c).value for c in range(1, NCOL + 1)] for r in range(2, last + 1)]

    def mine(v):
        return (norm(v[C_CARRIER - 1]) == carrier
                and norm(v[C_POL - 1]) == pol and norm(v[C_POD - 1]) == pod)

    def in_window(v):
        if kind == "direct" and not is_direct_row(v[C_TSPORT - 1]):
            return False
        if kind == "ts" and is_direct_row(v[C_TSPORT - 1]):
            return False
        if window is None:
            return True
        etd = _as_dt(v[C_ETD - 1])
        if etd is None:
            return False
        return window[0] <= etd.date() <= window[1]

    saved = {vessel_key(v[3]): v[11:17] for v in old if mine(v) and any(x not in (None, "") for x in v[11:17])}
    new_rows, kept = [], 0
    for d in rows:
        rates = saved.get(vessel_key(d["vessel"]), [None] * 6)
        kept += rates != [None] * 6
        new_rows.append([pol, pod, carrier, d["vessel"], d["etd"], d["eta"], None,
                         d["cy"], d["si"], d["ts_port"], d["service"], *rates])

    kept_old = [v for v in old if mine(v) and not in_window(v)]
    removed = sum(1 for v in old if mine(v) and in_window(v))
    block = sorted(kept_old + new_rows,
                   key=lambda v: (_as_dt(v[C_ETD - 1]) or datetime.max, str(v[C_VSL - 1] or "")))
    out, inserted = [], False
    for v in old:
        if mine(v):
            if not inserted:
                out.extend(block)
                inserted = True
            continue
        out.append(v)
    if not inserted:
        out.extend(block)

    for i, vals in enumerate(out):
        r = i + 2
        for c in range(1, NCOL + 1):
            val = vals[c - 1]
            if c == C_TT and (val is None or re.fullmatch(r"=F\\d+-E\\d+", str(val))):
                val = f"=F{r}-E{r}"
            cell = ws.cell(r, c)
            cell.value = val
            if c in styles:
                cell.font, cell.border, cell.fill, cell.number_format, cell.alignment, cell.protection = \
                    (copy(styles[c][0]), copy(styles[c][1]), copy(styles[c][2]), styles[c][3],
                     copy(styles[c][4]), copy(styles[c][5]))
            elif c in FALLBACK_FORMATS:
                cell.number_format = FALLBACK_FORMATS[c]
    for r in range(len(out) + 2, last + 1):
        for c in range(1, NCOL + 1):
            ws.cell(r, c).value = None
    return removed, len(new_rows), kept, len(kept_old)


def write_workbook(xlsx, new_by_route, carrier, backup=False, window=None, kinds=None):
    from openpyxl import load_workbook
    wb = load_workbook(xlsx)
    tpl = wb[TEMPLATE_SHEET] if TEMPLATE_SHEET in wb.sheetnames else _any_route_sheet(wb)
    tpl_styles = _capture_styles(tpl) if tpl is not None else {}
    report = []
    for (pol, pod), rows in new_by_route.items():
        ws, created = _route_sheet(wb, pol, pod)
        win = None
        if window is not None:
            last_new = max((r["etd"].date() for r in rows if r.get("etd")), default=window[1])
            win = (window[0], max(window[1], last_new))
        removed, added, kept, old_kept = _write_rows(ws, pol, pod, rows, tpl_styles or _capture_styles(ws),
                                                     carrier, win, (kinds or {}).get((pol, pod)))
        report.append((ws.title, created, removed, added, kept, old_kept))
    if backup:
        bdir = Path(xlsx).resolve().parent / "backups"
        bdir.mkdir(exist_ok=True)
        bpath = bdir / f"{Path(xlsx).stem}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
        shutil.copy2(xlsx, bpath)
        print(f"Backup  : {bpath}")
    wb.save(xlsx)
    return report


def check_workbook(args):
    xlsx = Path(args.xlsx)
    if not xlsx.exists():
        sys.exit(f"Workbook not found: {xlsx.resolve()}")
    return xlsx


# ----------------------------------------------------------------- pending update cache
def _pending_path(xlsx):
    return Path(xlsx).resolve().parent / PENDING_FILE


def _ser_row(r):
    out = dict(r)
    for k in ("etd", "eta", "cy", "si"):
        if isinstance(out.get(k), (datetime, date)):
            out[k] = out[k].isoformat()
    return out


def _deser_row(r):
    out = dict(r)
    for k in ("etd", "eta", "cy", "si"):
        v = out.get(k)
        if isinstance(v, str) and v:
            try:
                out[k] = datetime.fromisoformat(v)
            except ValueError:
                out[k] = None
    return out


def _load_pending(xlsx):
    p = _pending_path(xlsx)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_pending_entry(xlsx, carrier, to_write, window, kinds, failed):
    p = _pending_path(xlsx)
    data = _load_pending(xlsx)
    data[carrier] = {
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "window": [window[0].isoformat(), window[1].isoformat()],
        "kinds": {f"{a}-{b}": v for (a, b), v in kinds.items()},
        "failed": [[a, b] for a, b in failed],
        "routes": {f"{a}-{b}": [_ser_row(r) for r in rows] for (a, b), rows in to_write.items()},
    }
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _clear_pending_entry(xlsx, carrier):
    p = _pending_path(xlsx)
    if not p.exists():
        return
    data = _load_pending(xlsx)
    if carrier in data:
        del data[carrier]
        if data:
            p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        else:
            try:
                p.unlink()
            except OSError:
                pass


# ----------------------------------------------------------------- cache & raw cleanup
_CACHE_TOP = ["component_crx_cache", "extensions_crx_cache", "GPUPersistentCache", "GrShaderCache",
              "ShaderCache", "Crashpad", "BrowserMetrics", "OptimizationGuideModelsManifest",
              "segmentation_platform", "Safe Browsing", "DawnGraphiteCache", "DawnWebGPUCache"]
_CACHE_DEFAULT = ["Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache"]


def _folder_size(p):
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def clean_profile(args):
    """Clear cache folders of the browser profile (args.profile) after the browser is closed."""
    prof = getattr(args, "profile", None)
    if not prof or getattr(args, "keep_cache", False):
        return
    root = Path(prof)
    if not root.is_dir():
        return
    freed, n = 0, 0
    for base, names in ((root, _CACHE_TOP), (root / "Default", _CACHE_DEFAULT)):
        for name in names:
            d = base / name
            if not d.is_dir():
                continue
            try:
                size = _folder_size(d)
                shutil.rmtree(d)
                freed += size
                n += 1
            except OSError:
                pass
    if n:
        print(f"\nCleared {n} cache folder(s) in {root.name} ({freed / 1048576:.1f} MB). Cookies kept.")


def clean_raw(args, carrier, failed, since_ts=None):
    """Delete the raw_<CARRIER> files saved during this run, once the schedule is safely in Excel."""
    if getattr(args, "keep_raw", False):
        print(f"\nraw_{carrier} files kept (--keep-raw).")
        return
    if failed:
        print(f"\nraw_{carrier} files kept because some searches failed.")
        return
    folder = Path(f"raw_{carrier}")
    if not folder.is_dir():
        return
    cutoff = _RUN_START if since_ts is None else since_ts
    deleted = 0
    for f in folder.iterdir():
        try:
            if f.is_file() and f.stat().st_mtime >= cutoff:
                f.unlink()
                deleted += 1
        except OSError as e:
            print(f"    could not delete {f.name}: {e}")
    if deleted:
        print(f"Deleted {deleted} raw file(s) from {folder}.")


def finish(args, xlsx, carrier, results, failed=()):
    """Print and write the results. results = {(pol, pod): [rows]}"""
    clean_profile(args)
    if getattr(args, "ts_only", False):
        dropped = 0
        for k in list(results):
            n = len(results[k])
            results[k] = [r for r in results[k] if not is_direct_row(r.get("ts_port"))]
            dropped += n - len(results[k])
        if dropped:
            print(f"\n--ts: {dropped} direct sailing(s) left out (transshipment only).")
    accept = getattr(args, "_accept_ts", None)
    kinds = {}
    for k in results:
        if getattr(args, "ts_only", False):
            kinds[k] = "ts"
        elif accept is not None and not accept(k):
            kinds[k] = "direct"
        else:
            kinds[k] = None
    to_write = {k: v for k, v in results.items() if v}
    empty = [k for k in results if not results[k]]
    print("\n===== SUMMARY =====")
    for k, v in results.items():
        print(f"    {k[0]}-{k[1]:<5} {len(v):3d} sailing(s)")
    for k in empty:
        print(f"    {k[0]}-{k[1]}: nothing matched - existing {carrier} rows left as they are")
    for k in failed:
        print(f"    {k[0]}-{k[1]}: search FAILED - existing {carrier} rows left as they are")
    if args.dry_run or not to_write:
        print("\nNothing written." if not to_write else "\nDry run - workbook not changed.")
        if not args.dry_run:
            clean_raw(args, carrier, failed)
        return 0
    start = date.fromisoformat(args.from_date) if getattr(args, "from_date", None) else date.today()
    window = (start, start + timedelta(days=7 * getattr(args, "weeks", 4)))

    # Save staged copy first so results are never lost if Excel is open
    _save_pending_entry(xlsx, carrier, to_write, window, kinds, failed)

    report = None
    for attempt in range(3):
        try:
            report = write_workbook(xlsx, to_write, carrier, backup=args.backup, window=window, kinds=kinds)
            break
        except PermissionError:
            if attempt < 2:
                print(f"\n[!] {xlsx.name} is open in Excel. Close it now - retrying in 3s...")
                time.sleep(3)
            else:
                print(f"\nCannot save {xlsx.name} - it is currently open in Excel.")
                print("Your search results have been cached! Close Excel and click 'Update worksheet' in the GUI.")
                return 2

    _clear_pending_entry(xlsx, carrier)
    print(f"\nSaved {xlsx.name}  (updated {carrier} sailings departing {window[0]:%d-%b} to {window[1]:%d-%b}):")
    for name, created, removed, added, kept, old_kept in report:
        print(f"    sheet {name:<8} {'(new sheet) ' if created else ''}"
              f"{added} {carrier} row(s) written, {removed} replaced"
              + (f", {old_kept} older/other-date row(s) kept" if old_kept else "")
              + (f", rates kept for {kept}" if kept else ""))
    clean_raw(args, carrier, failed)
    return 0


# ----------------------------------------------------------------- manual worksheet update
def _load_carrier_module(carrier):
    script = Path(__file__).resolve().parent / f"{carrier.lower()}.py"
    if not script.exists():
        return None
    spec = importlib.util.spec_from_file_location(f"_mod_{carrier.lower()}", str(script))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _recover_from_raw(xlsx, backup=False, keep_raw=False):
    """Fallback: re-parse the latest batch of raw_<CARRIER> files if pending_updates.json does not exist."""
    work_dir = Path(xlsx).resolve().parent
    any_written = False
    ts_re = re.compile(r"_(\\d{8}_\\d{6})(?:_routings)?\\.(?:json|html|pdf)$", re.I)

    for idx, carrier in enumerate(ALL_CARRIERS):
        raw_dir = work_dir / f"raw_{carrier}"
        if not raw_dir.is_dir():
            continue
        files = []
        for f in raw_dir.iterdir():
            if not f.is_file():
                continue
            m = ts_re.search(f.name)
            if m:
                try:
                    dt = datetime.strptime(m.group(1), "%Y%m%d_%H%M%S")
                    files.append((dt, f))
                except ValueError:
                    pass
        if not files:
            continue

        # Take the latest run batch (files within 2 hours of the newest file in this folder)
        newest_dt = max(dt for dt, _ in files)
        batch = sorted([(dt, f) for dt, f in files if (newest_dt - dt).total_seconds() <= 7200],
                       key=lambda x: x[0])
        if not batch:
            continue

        mod = _load_carrier_module(carrier)
        if mod is None:
            continue

        rules = getattr(mod, "ROUTE_RULES", {})
        start = date.today()
        end = start + timedelta(days=28)
        grouped = {}

        for _, f in batch:
            parts = f.stem.split("_")
            if len(parts) < 2:
                continue
            my_pol = parts[0].upper()
            raw_pod = parts[1].upper()
            my_pod = "LAX" if raw_pod == "LGB" else raw_pod
            ts = rules.get((my_pol, my_pod), False)

            try:
                if carrier == "MSK":
                    body = json.loads(f.read_text(encoding="utf-8"))
                    allrows, _ = mod.parse_routings(body)
                    rows = [x for x in allrows if (x["direct"] or ts) and x["etd"] and x["eta"] and x["etd"].date() >= start]
                    parsed = [{
                        "pol": my_pol, "pod": my_pod,
                        "vessel": x["vessel"] + (f" / {x['service']}" if x["service"] else ""),
                        "etd": day(x["etd"]), "eta": day(x["eta"]), "cy": x["cy"], "si": x["si"],
                        "ts_port": "direct" if x["direct"] else (x["via"] or "transit"),
                        "service": x["service"],
                    } for x in rows]
                elif carrier == "EMC":
                    html_text = f.read_text(encoding="utf-8")
                    raw_rows = mod.parse_results(html_text)
                    parsed, _, _ = mod.to_rows(raw_rows, my_pol, my_pod, ts, start)
                elif carrier == "ZIM":
                    body = json.loads(f.read_text(encoding="utf-8"))
                    parsed = mod.parse(body, my_pol, my_pod, ts, start)
                elif carrier == "CMA":
                    html_text = f.read_text(encoding="utf-8")
                    parsed = mod.parse_cma_html(html_text, my_pol, my_pod, ts, start, end)
                elif carrier == "ONE":
                    data = json.loads(f.read_text(encoding="utf-8"))
                    parsed = mod.parse(data, my_pol, my_pod, ts, start)
                elif carrier == "MSC":
                    data = json.loads(f.read_text(encoding="utf-8"))
                    parsed = mod.parse(data, my_pol, my_pod, ts, start, end)
                elif carrier == "WHL":
                    from bs4 import BeautifulSoup
                    soup = BeautifulSoup(f.read_text(encoding="utf-8"), "html.parser")
                    parsed = []
                    for tbl in soup.find_all("table"):
                        r_tbl, _ = mod.parse_table(tbl, my_pol, my_pod, ts, start, end, raw_pod)
                        parsed.extend(r_tbl)
                elif carrier == "MATSON":
                    import pdfplumber
                    with pdfplumber.open(str(f)) as pdf:
                        txt = "\\n".join(p.extract_text() or "" for p in pdf.pages)
                    for (r_pol, r_pod) in rules:
                        if r_pol == my_pol:
                            r_rows, _, _, _ = mod.parse_text(txt, r_pol, r_pod, start, end)
                            grouped.setdefault((r_pol, r_pod), []).extend(r_rows)
                    continue
                elif carrier == "COSCO":
                    body = json.loads(f.read_text(encoding="utf-8"))
                    parsed = mod.parse(body, my_pol, my_pod, ts, start)
                else:
                    continue
            except Exception as e:
                print(f"    [!] Could not parse {f.name}: {e}")
                continue

            grouped.setdefault((my_pol, my_pod), []).extend(parsed)

        to_write = {k: dedupe_sort(v) for k, v in grouped.items() if v}
        if not to_write:
            continue

        kinds = {k: (None if rules.get(k, False) else "direct") for k in to_write}
        window = (start, end)
        print(f"\nRecovering {carrier} from {len(batch)} raw file(s)...")
        for k, rows in to_write.items():
            print(f"    {k[0]}-{k[1]:<5} {len(rows):3d} sailing(s)")

        report = write_workbook(xlsx, to_write, carrier, backup=(backup and idx == 0), window=window, kinds=kinds)
        any_written = True
        print(f"Saved {Path(xlsx).name} for {carrier}:")
        for name, created, removed, added, kept, old_kept in report:
            print(f"    sheet {name:<8} {'(new sheet) ' if created else ''}"
                  f"{added} {carrier} row(s) written, {removed} replaced"
                  + (f", {old_kept} older/other-date row(s) kept" if old_kept else "")
                  + (f", rates kept for {kept}" if kept else ""))

        if not keep_raw:
            deleted = 0
            for _, f in batch:
                try:
                    f.unlink()
                    deleted += 1
                except OSError:
                    pass
            if deleted:
                print(f"Deleted {deleted} processed raw file(s) from raw_{carrier}.")

    return any_written


def apply_pending_updates(xlsx, backup=False, keep_raw=False):
    """Write cached search results (or recover from latest raw_<CARRIER> files) into the workbook."""
    xlsx = Path(xlsx)
    if not xlsx.exists():
        print(f"Workbook not found: {xlsx.resolve()}")
        return 1

    pending = _load_pending(xlsx)
    if pending:
        carriers = [c for c in ALL_CARRIERS if c in pending] + [c for c in pending if c not in ALL_CARRIERS]
        for idx, carrier in enumerate(carriers):
            entry = pending[carrier]
            to_write = {}
            for rk, rlist in entry.get("routes", {}).items():
                pol, pod = rk.split("-")
                to_write[(pol, pod)] = [_deser_row(r) for r in rlist]
            if not to_write:
                _clear_pending_entry(xlsx, carrier)
                continue

            w_raw = entry.get("window", [])
            window = (date.fromisoformat(w_raw[0]), date.fromisoformat(w_raw[1])) if len(w_raw) == 2 else None
            kinds = {tuple(rk.split("-")): v for rk, v in entry.get("kinds", {}).items()}
            failed = [tuple(x) for x in entry.get("failed", [])]

            print(f"\nApplying cached {carrier} search (from {entry.get('saved_at', 'recent run')})...")
            try:
                report = write_workbook(xlsx, to_write, carrier, backup=(backup and idx == 0),
                                        window=window, kinds=kinds)
            except PermissionError:
                print(f"\nCannot save {xlsx.name} - close it in Excel first, then click 'Update worksheet' again.")
                return 2

            _clear_pending_entry(xlsx, carrier)
            print(f"Saved {xlsx.name} for {carrier}:")
            for name, created, removed, added, kept, old_kept in report:
                print(f"    sheet {name:<8} {'(new sheet) ' if created else ''}"
                      f"{added} {carrier} row(s) written, {removed} replaced"
                      + (f", {old_kept} older/other-date row(s) kept" if old_kept else "")
                      + (f", rates kept for {kept}" if kept else ""))

            if not keep_raw and not failed:
                raw_dir = xlsx.resolve().parent / f"raw_{carrier}"
                if raw_dir.is_dir():
                    deleted = 0
                    for f in raw_dir.iterdir():
                        try:
                            if f.is_file():
                                f.unlink()
                                deleted += 1
                        except OSError:
                            pass
                    if deleted:
                        print(f"Deleted {deleted} raw file(s) from raw_{carrier}.")
        print("\nAll cached search results have been written to the worksheet.")
        return 0

    try:
        recovered = _recover_from_raw(xlsx, backup=backup, keep_raw=keep_raw)
    except PermissionError:
        print(f"\nCannot save {xlsx.name} - close it in Excel first, then click 'Update worksheet' again.")
        return 2

    if recovered:
        print("\nLatest search results recovered from raw folders and saved to the worksheet.")
        return 0

    print("No pending search results or recent raw files found to update.")
    return 0


def main():
    setup_console()
    ap = argparse.ArgumentParser(description="Apply pending/raw schedule results to Excel workbook")
    ap.add_argument("--xlsx", default="Schedule_template.xlsx", help="Workbook path")
    ap.add_argument("--backup", action="store_true", help="Save a backup copy first")
    ap.add_argument("--keep-raw", action="store_true", help="Keep raw_<CARRIER> files after updating")
    args = ap.parse_args()
    return apply_pending_updates(args.xlsx, backup=args.backup, keep_raw=args.keep_raw)


if __name__ == "__main__":
    sys.exit(main())
