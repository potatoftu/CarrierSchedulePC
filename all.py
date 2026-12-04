"""
all.py - run all carrier scripts one after another:
             ONE, MSK, EMC, WHL, MATSON, HEDE, MSC, COSCO first, CMA & ZIM (may need human verification).

Runs each carrier with the same options (no backup copy is made).
If one carrier fails, the others still run.

Run:
    py all.py                        (all carriers, all routes)
    py all.py --only ZIM EMC         (just these carriers)
    py all.py --pol HPH              (only HPH routes, every carrier)
    py all.py --weeks 6 --dry-run    (options are passed to every carrier)
"""

import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# Run order: carriers that run on their own first, carriers that may need a
# human check (you clicking "verify" in the browser) last, so you only have
# to watch the screen at the end.
SCRIPTS = {"ONE": "one.py",
           "MSK": "msk.py",
           "EMC": "emc.py",
           "WHL": "whl.py",
           "MATSON": "matson.py",
           "HEDE": "hede.py",
           "MSC": "msc.py",
           "COSCO": "cosco.py",
           "CMA": "cma.py",
           "ZIM": "zim.py"}       # may ask for a human check - keep last


def main():
    argv = sys.argv[1:]
    only = list(SCRIPTS)
    if "--only" in argv:
        i = argv.index("--only")
        j = i + 1
        while j < len(argv) and not argv[j].startswith("--"):
            j += 1
        wanted = [c.upper() for c in argv[i + 1:j]]
        only = [c for c in SCRIPTS if c in wanted] + [c for c in wanted if c not in SCRIPTS]
        argv = argv[:i] + argv[j:]
        bad = [c for c in only if c not in SCRIPTS]
        if bad:
            sys.exit(f"Unknown carrier(s): {', '.join(bad)}. Use: {', '.join(SCRIPTS)}")

    here = Path(__file__).resolve().parent
    xlsx = Path("Schedule_template.xlsx")
    if "--xlsx" in argv:
        xlsx = Path(argv[argv.index("--xlsx") + 1])
    if not xlsx.exists():
        sys.exit(f"Workbook not found: {xlsx.resolve()}")

    if "--backup" in argv and "--dry-run" not in argv:
        # one backup for the whole run (only when asked), then the carriers skip their own
        bdir = xlsx.resolve().parent / "backups"
        bdir.mkdir(exist_ok=True)
        bpath = bdir / f"{xlsx.stem}_{datetime.now():%Y%m%d_%H%M%S}_before_run_all.xlsx"
        shutil.copy2(xlsx, bpath)
        print(f"Backup: {bpath}")
        argv = [a for a in argv if a != "--backup"]

    status = []
    for carrier in only:
        script = here / SCRIPTS[carrier]
        print("\n" + "=" * 70 + f"\n{carrier}\n" + "=" * 70)
        if not script.exists():
            print(f"{script.name} not found - skipped")
            status.append((carrier, "script missing"))
            continue
        rc = subprocess.call([sys.executable, str(script), *argv])
        if rc == 0:
            status.append((carrier, "OK"))
        elif rc == 3:
            status.append((carrier, "STOPPED - website blocked access or stopped answering; "
                                    "wait before running it again"))
        else:
            status.append((carrier, f"finished with errors (code {rc})"))

    print("\n" + "=" * 70 + "\nALL CARRIERS\n" + "=" * 70)
    for carrier, st in status:
        print(f"    {carrier:6s} {st}")


if __name__ == "__main__":
    main()
