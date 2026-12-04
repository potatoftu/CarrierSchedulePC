"""Run selected carrier scripts sequentially and summarize their exit status."""

import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

SCRIPTS = {
    "ONE": "one.py",
    "MSK": "msk.py",
    "EMC": "emc.py",
    "WHL": "whl.py",
    "MATSON": "matson.py",
    "HEDE": "hede.py",
    "MSC": "msc.py",
    "COSCO": "cosco.py",
    "CMA": "cma.py",
    "ZIM": "zim.py",
}


def main():
    argv = sys.argv[1:]
    only = list(SCRIPTS)
    if "--only" in argv:
        i = argv.index("--only")
        j = i + 1
        while j < len(argv) and not argv[j].startswith("--"):
            j += 1
        wanted = [carrier.upper() for carrier in argv[i + 1:j]]
        if not wanted:
            sys.exit("--only requires at least one carrier. Use: " + ", ".join(SCRIPTS))
        unknown = [carrier for carrier in wanted if carrier not in SCRIPTS]
        if unknown:
            sys.exit(f"Unknown carrier(s): {', '.join(unknown)}. Use: {', '.join(SCRIPTS)}")
        only = [carrier for carrier in SCRIPTS if carrier in wanted]
        argv = argv[:i] + argv[j:]

    here = Path(__file__).resolve().parent
    xlsx = Path("Schedule_template.xlsx")
    if "--xlsx" in argv:
        xlsx_index = argv.index("--xlsx")
        if xlsx_index + 1 >= len(argv):
            sys.exit("--xlsx requires a workbook path")
        xlsx = Path(argv[xlsx_index + 1])
    if not xlsx.exists():
        sys.exit(f"Workbook not found: {xlsx.resolve()}")

    if "--backup" in argv and "--dry-run" not in argv:
        backup_dir = xlsx.resolve().parent / "backups"
        backup_dir.mkdir(exist_ok=True)
        backup_path = backup_dir / f"{xlsx.stem}_{datetime.now():%Y%m%d_%H%M%S}_before_run_all.xlsx"
        shutil.copy2(xlsx, backup_path)
        print(f"Backup: {backup_path}")
        argv = [arg for arg in argv if arg != "--backup"]

    status = []
    had_error = False
    for carrier in only:
        script = here / SCRIPTS[carrier]
        print("\n" + "=" * 70 + f"\n{carrier}\n" + "=" * 70)
        if not script.exists():
            print(f"{script.name} not found - skipped")
            status.append((carrier, "script missing"))
            had_error = True
            continue
        try:
            rc = subprocess.call([sys.executable, str(script), *argv])
        except OSError as exc:
            print(f"Could not start {script.name}: {exc}")
            status.append((carrier, "could not start"))
            had_error = True
            continue
        if rc == 0:
            status.append((carrier, "OK"))
        elif rc == 3:
            status.append((carrier, "STOPPED - website blocked access or stopped answering; wait before running again"))
            had_error = True
        else:
            status.append((carrier, f"finished with errors (code {rc})"))
            had_error = True

    print("\n" + "=" * 70 + "\nALL CARRIERS\n" + "=" * 70)
    for carrier, result in status:
        print(f"    {carrier:6s} {result}")
    return 1 if had_error else 0


if __name__ == "__main__":
    sys.exit(main())
