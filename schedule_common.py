"""
schedule_common.py - shared schedule parsing, workbook writing, and recovery helpers.

Each carrier updates only its own rows for the searched route/window. Existing rates,
efficiency, and validity values are retained when the vessel/voyage matches.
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

_RUN_START = time.time() - 2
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


def norm(s):
    """Normalize whitespace and case for comparisons."""
    return re.sub(r"\s+", " ", str(s or "")).strip().upper()


def vessel_key(s):
    """Normalize vessel/voyage while ignoring bracketed notes."""
    return norm(re.sub(r"\[[^\]]*\]", " ", str(s or "")))


def day(dt):
    return dt.replace(hour=0, minute=0, second=0, microsecond=0) if dt else None


def setup_console():
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass


def base_parser(carrier):
    ap = argparse.ArgumentParser(description=f"Fill {carrier} schedules into the route sheets")
    ap.add_argument("--xlsx", default="Schedule_template.xlsx", help="Workbook (default Schedule_template.xlsx)")
    ap.add_argument("--pol", nargs="+", default=["ALL"], help="POL codes, or ALL (default)")
    ap.add_argument("--pod", nargs="+", default=["ALL"], help="POD codes, or ALL (default)")
    ap.add_argument("--weeks", type=int, default=4, help="Weeks ahead to search (default 4)")
    ap.add_argument("--from", dest="from_date", help="Start date YYYY-MM-DD (default today)")
    kind = ap.add_mutually_exclusive_group()
    kind.add_argument("--include-ts", action="store_true", help="Direct + transshipment sailings on every route")
    kind.add_argument("--dr", "--direct-only", dest="direct_only", action="store_true", help="Direct sailings only")
    kind.add_argument("--ts", dest="ts_only", action="store_true", help="Transshipment sailings only")
    ap.add_argument("--pause", type=float, default=4, help="Seconds between searches")
    ap.add_argument("--dry-run", action="store_true", help="Show results only, do not write")
    ap.add_argument("--backup", action="store_true", help="Save workbook backup before writing")
    ap.add_argument("--no-backup", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--headless", action="store_true", help="Hide browser window")
    ap.add_argument("--keep-cache", action="store_true", help="Do not clear browser profile cache")
    ap.add_argument("--keep-raw", action="store_true", help="Keep raw carrier files")
    return ap


_TS_ONLY = False


def mode_text(ts):
    if not ts:
        return "direct only"
    return "transshipment only" if _TS_ONLY else "direct + transshipment"


def select_routes(args, carrier, rules):
    pols, pods = [p.upper() for p in args.pol], [p.upper() for p in args.pod]
    use_rules = "ALL" in pols or "ALL" in pods
    if pols == ["ALL"]:
        pols = list(dict.fromkeys(a for a, _ in rules))
    if pods == ["ALL"]:
        pods = list(dict.fromkeys(b for _, b in rules))
    routes = [(a, b) for a in pols for b in pods]
    if use_rules:
        routes = [r for r in routes if r in rules]

    def accept_ts(route):
        if args.include_ts or getattr(args, "ts_only", False):
            return True
        if args.direct_only:
            return False
        return rules.get(route, False)

    global _TS_ONLY
    _TS_ONLY = bool(getattr(args, "ts_only", False))
    args._accept_ts = accept_ts
    start = date.fromisoformat(args.from_date) if args.from_date else date.today()
    print(f"Carrier : {carrier}\nWindow  : {start} + {args.weeks} weeks")
    if not routes:
        print(f"No {carrier} routes match --pol {' '.join(args.pol)} --pod {' '.join(args.pod)}. Nothing to do.")
        return [], accept_ts, start
    print("Routes  :")
    for route in routes:
        print(f"    {route[0]} -> {route[1]}   {mode_text(accept_ts(route))}")
    return routes, accept_ts, start


def is_direct_row(ts_port):
    return str(ts_port or "").strip().lower() == "direct"


def sailing_key(row):
    vessel = vessel_key(str(row["vessel"]).split(" / ")[0])
    etd = row["etd"].date() if row.get("etd") else None
    return vessel, etd


def dedupe_sort(rows):
    seen, out = set(), []
    for row in rows:
        key = sailing_key(row)
        if key not in seen:
            seen.add(key)
            out.append(row)
    out.sort(key=lambda row: (row["etd"] or datetime.max, row["vessel"]))
    return out


def print_rows(rows):
    fmt = lambda value, pattern: value.strftime(pattern) if value else "-"
    for row in rows:
        transit_days = (row["eta"] - row["etd"]).days if row["etd"] and row["eta"] else "?"
        print(f"    {str(row.get('pol', '-')):<4} {str(row.get('pod', '-')):<4} "
              f"{fmt(row['etd'], '%d-%b'):>6} -> {fmt(row['eta'], '%d-%b'):>6}  {transit_days:>3}d  "
              f"CY {fmt(row['cy'], '%d-%b %H:%M'):>12}  SI {fmt(row['si'], '%d-%b %H:%M'):>12}  "
              f"{str(row['ts_port'])[:14]:<14} {row['vessel']}")


def _capture_styles(ws):
    styles = {}
    if ws is None or ws.max_row < 2:
        return styles
    for col in range(1, NCOL + 1):
        cell = ws.cell(2, col)
        if cell.has_style:
            styles[col] = (copy(cell.font), copy(cell.border), copy(cell.fill), cell.number_format,
                           copy(cell.alignment), copy(cell.protection))
    return styles


def _any_route_sheet(wb):
    for name in wb.sheetnames:
        if re.fullmatch(r"[A-Z]{3}-[A-Z]{3}", name):
            return wb[name]
    return None


def _route_sheet(wb, pol, pod):
    name = f"{pol}-{pod}"
    if name in wb.sheetnames:
        return wb[name], False
    template = wb[TEMPLATE_SHEET] if TEMPLATE_SHEET in wb.sheetnames else _any_route_sheet(wb)
    if template is not None:
        ws = wb.copy_worksheet(template)
        ws.title = name
        ws.freeze_panes = template.freeze_panes
        for row in range(2, ws.max_row + 1):
            for col in range(1, ws.max_column + 1):
                ws.cell(row, col).value = None
    else:
        ws = wb.create_sheet(name)
        for col, header in enumerate(HEADERS, 1):
            ws.cell(1, col).value = header
    if "Ref" in wb.sheetnames:
        wb.move_sheet(ws, offset=wb.sheetnames.index("Ref") - wb.sheetnames.index(name))
    return ws, True


def _as_dt(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    return None


def _write_rows(ws, pol, pod, rows, styles, carrier, window=None, kind=None):
    last = 1
    for row in range(2, ws.max_row + 1):
        if any(ws.cell(row, col).value not in (None, "") for col in range(1, NCOL + 1)):
            last = row
    old = [[ws.cell(row, col).value for col in range(1, NCOL + 1)] for row in range(2, last + 1)]

    def mine(values):
        return (norm(values[C_CARRIER - 1]) == carrier and norm(values[C_POL - 1]) == pol
                and norm(values[C_POD - 1]) == pod)

    def in_window(values):
        if kind == "direct" and not is_direct_row(values[C_TSPORT - 1]):
            return False
        if kind == "ts" and is_direct_row(values[C_TSPORT - 1]):
            return False
        if window is None:
            return True
        etd = _as_dt(values[C_ETD - 1])
        return etd is not None and window[0] <= etd.date() <= window[1]

    saved = {vessel_key(values[3]): values[11:17] for values in old
             if mine(values) and any(value not in (None, "") for value in values[11:17])}
    new_rows, kept = [], 0
    for item in rows:
        rates = saved.get(vessel_key(item["vessel"]), [None] * 6)
        kept += rates != [None] * 6
        new_rows.append([pol, pod, carrier, item["vessel"], item["etd"], item["eta"], None,
                         item["cy"], item["si"], item["ts_port"], item["service"], *rates])

    kept_old = [values for values in old if mine(values) and not in_window(values)]
    removed = sum(1 for values in old if mine(values) and in_window(values))
    block = sorted(kept_old + new_rows,
                   key=lambda values: (_as_dt(values[C_ETD - 1]) or datetime.max,
                                       str(values[C_VSL - 1] or "")))
    out, inserted = [], False
    for values in old:
        if mine(values):
            if not inserted:
                out.extend(block)
                inserted = True
        else:
            out.append(values)
    if not inserted:
        out.extend(block)

    for offset, values in enumerate(out):
        row = offset + 2
        for col in range(1, NCOL + 1):
            value = values[col - 1]
            if col == C_TT and (value is None or re.fullmatch(r"=F\d+-E\d+", str(value))):
                value = f"=F{row}-E{row}"
            cell = ws.cell(row, col)
            cell.value = value
            if col in styles:
                cell.font, cell.border, cell.fill, cell.number_format, cell.alignment, cell.protection = \
                    (copy(styles[col][0]), copy(styles[col][1]), copy(styles[col][2]), styles[col][3],
                     copy(styles[col][4]), copy(styles[col][5]))
            elif col in FALLBACK_FORMATS:
                cell.number_format = FALLBACK_FORMATS[col]
    for row in range(len(out) + 2, last + 1):
        for col in range(1, NCOL + 1):
            ws.cell(row, col).value = None
    return removed, len(new_rows), kept, len(kept_old)


def write_workbook(xlsx, new_by_route, carrier, backup=False, window=None, kinds=None):
    from openpyxl import load_workbook
    wb = load_workbook(xlsx)
    template = wb[TEMPLATE_SHEET] if TEMPLATE_SHEET in wb.sheetnames else _any_route_sheet(wb)
    template_styles = _capture_styles(template) if template is not None else {}
    report = []
    for (pol, pod), rows in new_by_route.items():
        ws, created = _route_sheet(wb, pol, pod)
        route_window = None
        if window is not None:
            last_new = max((item["etd"].date() for item in rows if item.get("etd")), default=window[1])
            route_window = (window[0], max(window[1], last_new))
        removed, added, kept, old_kept = _write_rows(
            ws, pol, pod, rows, template_styles or _capture_styles(ws), carrier, route_window,
            (kinds or {}).get((pol, pod)))
        report.append((ws.title, created, removed, added, kept, old_kept))
    if backup:
        backup_dir = Path(xlsx).resolve().parent / "backups"
        backup_dir.mkdir(exist_ok=True)
        backup_path = backup_dir / f"{Path(xlsx).stem}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
        shutil.copy2(xlsx, backup_path)
        print(f"Backup  : {backup_path}")
    wb.save(xlsx)
    return report


def check_workbook(args):
    xlsx = Path(args.xlsx)
    if not xlsx.exists():
        sys.exit(f"Workbook not found: {xlsx.resolve()}")
    return xlsx


def _pending_path(xlsx):
    return Path(xlsx).resolve().parent / PENDING_FILE


def _ser_row(row):
    out = dict(row)
    for key in ("etd", "eta", "cy", "si"):
        if isinstance(out.get(key), (datetime, date)):
            out[key] = out[key].isoformat()
    return out


def _deser_row(row):
    out = dict(row)
    for key in ("etd", "eta", "cy", "si"):
        value = out.get(key)
        if isinstance(value, str) and value:
            try:
                out[key] = datetime.fromisoformat(value)
            except ValueError:
                out[key] = None
    return out


def _load_pending(xlsx):
    path = _pending_path(xlsx)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_pending_entry(xlsx, carrier, to_write, window, kinds, failed):
    path = _pending_path(xlsx)
    data = _load_pending(xlsx)
    data[carrier] = {"saved_at": datetime.now().isoformat(timespec="seconds"),
                     "window": [window[0].isoformat(), window[1].isoformat()],
                     "kinds": {f"{a}-{b}": value for (a, b), value in kinds.items()},
                     "failed": [[a, b] for a, b in failed],
                     "routes": {f"{a}-{b}": [_ser_row(item) for item in rows]
                                for (a, b), rows in to_write.items()}}
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _clear_pending_entry(xlsx, carrier):
    path = _pending_path(xlsx)
    if not path.exists():
        return
    data = _load_pending(xlsx)
    if carrier in data:
        del data[carrier]
        if data:
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        else:
            try:
                path.unlink()
            except OSError:
                pass


_CACHE_TOP = ["component_crx_cache", "extensions_crx_cache", "GPUPersistentCache", "GrShaderCache",
              "ShaderCache", "Crashpad", "BrowserMetrics", "OptimizationGuideModelsManifest",
              "segmentation_platform", "Safe Browsing", "DawnGraphiteCache", "DawnWebGPUCache"]
_CACHE_DEFAULT = ["Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache"]


def _folder_size(path):
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


def clean_profile(args):
    profile = getattr(args, "profile", None)
    if not profile or getattr(args, "keep_cache", False):
        return
    root = Path(profile)
    if not root.is_dir():
        return
    freed = count = 0
    for base, names in ((root, _CACHE_TOP), (root / "Default", _CACHE_DEFAULT)):
        for name in names:
            folder = base / name
            if not folder.is_dir():
                continue
            try:
                size = _folder_size(folder)
                shutil.rmtree(folder)
                freed += size
                count += 1
            except OSError:
                pass
    if count:
        print(f"\nCleared {count} cache folder(s) in {root.name} ({freed / 1048576:.1f} MB). Cookies kept.")


def clean_raw(args, carrier, failed, since_ts=None):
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
    for file in folder.iterdir():
        try:
            if file.is_file() and file.stat().st_mtime >= cutoff:
                file.unlink()
                deleted += 1
        except OSError as exc:
            print(f"    could not delete {file.name}: {exc}")
    if deleted:
        print(f"Deleted {deleted} raw file(s) from {folder}.")


def finish(args, xlsx, carrier, results, failed=()):
    clean_profile(args)
    if getattr(args, "ts_only", False):
        dropped = 0
        for route in list(results):
            count = len(results[route])
            results[route] = [row for row in results[route] if not is_direct_row(row.get("ts_port"))]
            dropped += count - len(results[route])
        if dropped:
            print(f"\n--ts: {dropped} direct sailing(s) left out (transshipment only).")
    accept = getattr(args, "_accept_ts", None)
    kinds = {}
    for route in results:
        if getattr(args, "ts_only", False):
            kinds[route] = "ts"
        elif accept is not None and not accept(route):
            kinds[route] = "direct"
        else:
            kinds[route] = None
    to_write = {route: rows for route, rows in results.items() if rows}
    empty = [route for route in results if not results[route]]
    print("\n===== SUMMARY =====")
    for route, rows in results.items():
        print(f"    {route[0]}-{route[1]:<5} {len(rows):3d} sailing(s)")
    for pol, pod in empty:
        print(f"    {pol}-{pod}: nothing matched - existing {carrier} rows left as they are")
    for pol, pod in failed:
        print(f"    {pol}-{pod}: search FAILED - existing {carrier} rows left as they are")
    if args.dry_run or not to_write:
        print("\nNothing written." if not to_write else "\nDry run - workbook not changed.")
        if not args.dry_run:
            clean_raw(args, carrier, failed)
        return 0
    start = date.fromisoformat(args.from_date) if getattr(args, "from_date", None) else date.today()
    window = (start, start + timedelta(days=7 * getattr(args, "weeks", 4)))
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
        print(f"    sheet {name:<8} {'(new sheet) ' if created else ''}{added} {carrier} row(s) written, {removed} replaced"
              + (f", {old_kept} older/other-date row(s) kept" if old_kept else "")
              + (f", rates kept for {kept}" if kept else ""))
    clean_raw(args, carrier, failed)
    return 0


def _load_carrier_module(carrier):
    script = Path(__file__).resolve().parent / f"{carrier.lower()}.py"
    if not script.exists():
        return None
    spec = importlib.util.spec_from_file_location(f"_mod_{carrier.lower()}", str(script))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _recover_from_raw(xlsx, backup=False, keep_raw=False):
    """Re-parse the latest batch of raw carrier files when no pending update exists."""
    work_dir = Path(xlsx).resolve().parent
    any_written = False
    timestamp_re = re.compile(r"_(\d{8}_\d{6})(?:_routings)?\.(?:json|html|pdf)$", re.I)
    for index, carrier in enumerate(ALL_CARRIERS):
        raw_dir = work_dir / f"raw_{carrier}"
        if not raw_dir.is_dir():
            continue
        files = []
        for file in raw_dir.iterdir():
            if not file.is_file():
                continue
            match = timestamp_re.search(file.name)
            if match:
                try:
                    files.append((datetime.strptime(match.group(1), "%Y%m%d_%H%M%S"), file))
                except ValueError:
                    pass
        if not files:
            continue
        newest = max(timestamp for timestamp, _ in files)
        batch = sorted(((timestamp, file) for timestamp, file in files
                        if (newest - timestamp).total_seconds() <= 7200), key=lambda item: item[0])
        module = _load_carrier_module(carrier)
        if module is None:
            continue
        rules = getattr(module, "ROUTE_RULES", {})
        start = date.today()
        end = start + timedelta(days=28)
        grouped = {}
        for _, file in batch:
            parts = file.stem.split("_")
            if len(parts) < 2:
                continue
            pol, raw_pod = parts[0].upper(), parts[1].upper()
            pod = "LAX" if raw_pod == "LGB" else raw_pod
            include_ts = rules.get((pol, pod), False)
            try:
                if carrier == "MSK":
                    body = json.loads(file.read_text(encoding="utf-8"))
                    allrows, _ = module.parse_routings(body)
                    valid = [item for item in allrows if (item["direct"] or include_ts) and item["etd"]
                             and item["eta"] and item["etd"].date() >= start]
                    parsed = [{"pol": pol, "pod": pod,
                               "vessel": item["vessel"] + (f" / {item['service']}" if item["service"] else ""),
                               "etd": day(item["etd"]), "eta": day(item["eta"]), "cy": item["cy"],
                               "si": item["si"], "ts_port": "direct" if item["direct"] else (item["via"] or "transit"),
                               "service": item["service"]} for item in valid]
                elif carrier == "EMC":
                    html_text = file.read_text(encoding="utf-8")
                    parsed, _, _ = module.to_rows(module.parse_results(html_text), pol, pod, include_ts, start)
                elif carrier in ("ZIM", "ONE", "MSC", "COSCO"):
                    body = json.loads(file.read_text(encoding="utf-8"))
                    if carrier == "MSC":
                        parsed = module.parse(body, pol, pod, include_ts, start, end)
                    elif carrier == "COSCO":
                        parsed = module.parse(body, pol, pod, include_ts, start)
                    else:
                        parsed = module.parse(body, pol, pod, include_ts, start)
                elif carrier == "CMA":
                    parsed = module.parse_cma_html(file.read_text(encoding="utf-8"), pol, pod,
                                                   include_ts, start, end)
                elif carrier == "WHL":
                    from bs4 import BeautifulSoup
                    soup = BeautifulSoup(file.read_text(encoding="utf-8"), "html.parser")
                    parsed = []
                    for table in soup.find_all("table"):
                        table_rows, _ = module.parse_table(table, pol, pod, include_ts, start, end, raw_pod)
                        parsed.extend(table_rows)
                elif carrier == "MATSON":
                    import pdfplumber
                    with pdfplumber.open(str(file)) as pdf:
                        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
                    for route_pol, route_pod in rules:
                        if route_pol == pol:
                            rows, _, _, _ = module.parse_text(text, route_pol, route_pod, start, end)
                            grouped.setdefault((route_pol, route_pod), []).extend(rows)
                    continue
                else:
                    continue
            except Exception as exc:
                print(f"    [!] Could not parse {file.name}: {exc}")
                continue
            grouped.setdefault((pol, pod), []).extend(parsed)

        to_write = {route: dedupe_sort(rows) for route, rows in grouped.items() if rows}
        if not to_write:
            continue
        kinds = {route: (None if rules.get(route, False) else "direct") for route in to_write}
        window = (start, end)
        print(f"\nRecovering {carrier} from {len(batch)} raw file(s)...")
        for (pol, pod), rows in to_write.items():
            print(f"    {pol}-{pod:<5} {len(rows):3d} sailing(s)")
        report = write_workbook(xlsx, to_write, carrier, backup=(backup and index == 0), window=window, kinds=kinds)
        any_written = True
        print(f"Saved {Path(xlsx).name} for {carrier}:")
        for name, created, removed, added, kept, old_kept in report:
            print(f"    sheet {name:<8} {'(new sheet) ' if created else ''}{added} {carrier} row(s) written, {removed} replaced"
                  + (f", {old_kept} older/other-date row(s) kept" if old_kept else "")
                  + (f", rates kept for {kept}" if kept else ""))
        if not keep_raw:
            deleted = 0
            for _, file in batch:
                try:
                    file.unlink()
                    deleted += 1
                except OSError:
                    pass
            if deleted:
                print(f"Deleted {deleted} processed raw file(s) from raw_{carrier}.")
    return any_written


def apply_pending_updates(xlsx, backup=False, keep_raw=False):
    """Apply cached search results, or recover from raw carrier folders."""
    xlsx = Path(xlsx)
    if not xlsx.exists():
        print(f"Workbook not found: {xlsx.resolve()}")
        return 1
    pending = _load_pending(xlsx)
    if pending:
        carriers = [carrier for carrier in ALL_CARRIERS if carrier in pending]
        carriers += [carrier for carrier in pending if carrier not in ALL_CARRIERS]
        for index, carrier in enumerate(carriers):
            entry = pending[carrier]
            to_write = {}
            for route_key, rows in entry.get("routes", {}).items():
                pol, pod = route_key.split("-")
                to_write[(pol, pod)] = [_deser_row(row) for row in rows]
            if not to_write:
                _clear_pending_entry(xlsx, carrier)
                continue
            raw_window = entry.get("window", [])
            window = (date.fromisoformat(raw_window[0]), date.fromisoformat(raw_window[1])) if len(raw_window) == 2 else None
            kinds = {tuple(route_key.split("-")): value for route_key, value in entry.get("kinds", {}).items()}
            failed = [tuple(route) for route in entry.get("failed", [])]
            print(f"\nApplying cached {carrier} search (from {entry.get('saved_at', 'recent run')})...")
            try:
                report = write_workbook(xlsx, to_write, carrier, backup=(backup and index == 0),
                                        window=window, kinds=kinds)
            except PermissionError:
                print(f"\nCannot save {xlsx.name} - close it in Excel first, then click 'Update worksheet' again.")
                return 2
            _clear_pending_entry(xlsx, carrier)
            print(f"Saved {xlsx.name} for {carrier}:")
            for name, created, removed, added, kept, old_kept in report:
                print(f"    sheet {name:<8} {'(new sheet) ' if created else ''}{added} {carrier} row(s) written, {removed} replaced"
                      + (f", {old_kept} older/other-date row(s) kept" if old_kept else "")
                      + (f", rates kept for {kept}" if kept else ""))
            if not keep_raw and not failed:
                raw_dir = xlsx.resolve().parent / f"raw_{carrier}"
                if raw_dir.is_dir():
                    deleted = 0
                    for file in raw_dir.iterdir():
                        try:
                            if file.is_file():
                                file.unlink()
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
    parser = argparse.ArgumentParser(description="Apply pending/raw schedule results to Excel workbook")
    parser.add_argument("--xlsx", default="Schedule_template.xlsx", help="Workbook path")
    parser.add_argument("--backup", action="store_true", help="Save a backup copy first")
    parser.add_argument("--keep-raw", action="store_true", help="Keep raw_<CARRIER> files after updating")
    args = parser.parse_args()
    return apply_pending_updates(args.xlsx, backup=args.backup, keep_raw=args.keep_raw)


if __name__ == "__main__":
    sys.exit(main())
