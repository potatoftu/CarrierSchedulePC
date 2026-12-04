"""
Schedule_GUI.pyw - one-screen interface for the carrier schedule scripts.

Put this file in the same folder as all.py / one.py / ... (or pick the folder inside the window).
Double-click it to open. Nothing to install: it only uses Python's built-in tkinter.

It runs selected carrier scripts one after another and shows their output live.
"""

import json
import os
import re
import time
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

FROZEN = getattr(sys, "frozen", False)
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
SETTINGS_FILE = HERE / "gui_settings.json"
LOG_FILE = HERE / "gui_log.txt"
LOG_KEEP = 3_000_000

SCRIPTS = {"ONE": "one.py", "MSK": "msk.py", "EMC": "emc.py", "WHL": "whl.py",
           "MATSON": "matson.py", "HEDE": "hede.py", "MSC": "msc.py", "COSCO": "cosco.py",
           "CMA": "cma.py", "ZIM": "zim.py"}
POLS = ["HPH", "HCM"]
PODS = ["LAX", "NYC", "SAV", "BAL", "HOU", "MIA"]
SAILINGS = [("Default (as set per route)", "default"), ("Direct only (--dr)", "dr"),
            ("Transshipment only (--ts)", "ts"), ("Direct + TS (--include-ts)", "both")]
PROFILES = ["browser_profile", "whl_profile", "msc_profile", "zim_profile", "cosco_profile", "cma_profile"]
CACHE_TOP = ["component_crx_cache", "extensions_crx_cache", "GPUPersistentCache", "GrShaderCache",
             "ShaderCache", "Crashpad", "BrowserMetrics", "OptimizationGuideModelsManifest",
             "segmentation_platform", "Safe Browsing", "DawnGraphiteCache", "DawnWebGPUCache",
             "GraphiteDawnCache"]
CACHE_DEFAULT = ["Cache", "Code Cache", "GPUCache", "DawnGraphiteCache", "DawnWebGPUCache",
                "GraphiteDawnCache", "Service Worker/CacheStorage", "Service Worker/ScriptCache"]


def python_exe():
    """Return Python used to run carrier scripts (the frozen launcher is not Python)."""
    if FROZEN:
        return shutil.which("py") or shutil.which("python") or shutil.which("python3") or ""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        candidate = exe.with_name("python.exe")
        if candidate.exists():
            return str(candidate)
    return str(exe)


def build_options(cfg):
    options = []
    if 0 < len(cfg["pol"]) < len(POLS):
        options += ["--pol", *cfg["pol"]]
    if 0 < len(cfg["pod"]) < len(PODS):
        options += ["--pod", *cfg["pod"]]
    options += ["--weeks", str(cfg["weeks"])]
    if cfg["from"].strip():
        options += ["--from", cfg["from"].strip()]
    if cfg["mode"] == "dr":
        options.append("--dr")
    elif cfg["mode"] == "ts":
        options.append("--ts")
    elif cfg["mode"] == "both":
        options.append("--include-ts")
    if float(cfg["pause"]) != 4:
        options += ["--pause", str(cfg["pause"])]
    for key, flag in (("dry", "--dry-run"), ("headless", "--headless"),
                      ("keep_raw", "--keep-raw"), ("keep_cache", "--keep-cache")):
        if cfg[key]:
            options.append(flag)
    return options


def build_commands(cfg):
    scripts = Path(cfg["scripts"])
    common = build_options(cfg)
    commands = []
    for carrier, filename in SCRIPTS.items():
        if not cfg["carriers"].get(carrier):
            continue
        command = [python_exe(), "-u", str(scripts / filename), *common, "--xlsx", cfg["xlsx"]]
        if carrier == "ZIM" and cfg["zim_force"]:
            command.append("--force")
        if carrier == "ZIM" and cfg.get("zim_no_profile"):
            command.append("--no-profile")
        commands.append((carrier, command))
    return commands


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Carrier Schedule Runner")
        self.geometry("1220x900")
        self.minsize(1100, 640)
        self.proc = None
        self.stop_flag = False
        self.running = False
        settings = self.load_settings()

        self.v_scripts = tk.StringVar(value=settings.get("scripts", str(HERE)))
        self.v_work = tk.StringVar(value=settings.get("work", str(HERE)))
        self.v_xlsx = tk.StringVar(value=settings.get("xlsx", "Schedule_template.xlsx"))
        self.v_car = {c: tk.BooleanVar(value=settings.get("carriers", {}).get(c, True)) for c in SCRIPTS}
        selected_pols, selected_pods = settings.get("pol", POLS), settings.get("pod", PODS)
        selected_pols = [selected_pols] if isinstance(selected_pols, str) else selected_pols
        selected_pods = [selected_pods] if isinstance(selected_pods, str) else selected_pods
        self.v_pol = {x: tk.BooleanVar(value=(x in selected_pols) or selected_pols == ["All"]) for x in POLS}
        self.v_pod = {x: tk.BooleanVar(value=(x in selected_pods) or selected_pods == ["All"]) for x in PODS}
        self.v_mode = tk.StringVar(value=settings.get("mode", "default"))
        self.v_weeks = tk.IntVar(value=settings.get("weeks", 4))
        self.v_from = tk.StringVar(value="")
        self.v_pause = tk.DoubleVar(value=settings.get("pause", 4))
        self.v_dry = tk.BooleanVar(value=False)
        self.v_headless = tk.BooleanVar(value=settings.get("headless", False))
        self.v_backup = tk.BooleanVar(value=settings.get("backup", False))
        self.v_keep_raw = tk.BooleanVar(value=settings.get("keep_raw", False))
        self.v_keep_cache = tk.BooleanVar(value=settings.get("keep_cache", False))
        self.v_zim_force = tk.BooleanVar(value=False)
        self.v_zim_no_profile = tk.BooleanVar(value=False)
        self.v_font = tk.IntVar(value=settings.get("font", 10))
        self.v_space = tk.IntVar(value=settings.get("space", 0))

        self.folders_open = not (SETTINGS_FILE.exists() and Path(self.v_scripts.get()).is_dir()
                                 and self.xlsx_path().exists())
        self.build_ui()
        self.load_log()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def build_ui(self):
        root = ttk.Frame(self, padding=(8, 6))
        root.pack(fill="both", expand=True)
        toolbar = ttk.Frame(root)
        toolbar.pack(fill="x")
        self.btn_run = ttk.Button(toolbar, text="▶  RUN", width=12, command=self.run)
        self.btn_run.pack(side="left", padx=(0, 4))
        self.btn_stop = ttk.Button(toolbar, text="■  STOP", width=10, command=self.stop, state="disabled")
        self.btn_stop.pack(side="left", padx=4)
        ttk.Separator(toolbar, orient="vertical").pack(side="left", fill="y", padx=10)
        self.btn_update_wb = ttk.Button(toolbar, text="Update workbook", command=self.update_workbook)
        self.btn_update_wb.pack(side="left", padx=4)
        ttk.Button(toolbar, text="Clean browser cache", command=self.clean_cache).pack(side="left", padx=4)
        ttk.Button(toolbar, text="Open workbook", command=self.open_xlsx).pack(side="left", padx=4)
        ttk.Button(toolbar, text="Open work folder", command=self.open_work).pack(side="left", padx=4)
        self.btn_folders = ttk.Button(toolbar, command=self.toggle_folders)
        self.btn_folders.pack(side="right")

        self.f_folders = ttk.LabelFrame(root, text="Folders (set once)")
        self.f_folders.columnconfigure(1, weight=1)
        for i, (label, var, kind) in enumerate((("Scripts folder", self.v_scripts, "dir"),
                ("Work folder (raw_, profiles, backups)", self.v_work, "dir"),
                ("Workbook (.xlsx)", self.v_xlsx, "file"))):
            ttk.Label(self.f_folders, text=label).grid(row=i, column=0, sticky="w", padx=6, pady=1)
            ttk.Entry(self.f_folders, textvariable=var).grid(row=i, column=1, sticky="ew", padx=6, pady=1)
            ttk.Button(self.f_folders, text="Browse...", width=10,
                       command=lambda v=var, k=kind: self.browse(v, k)).grid(row=i, column=2, padx=6)

        self.f_search = ttk.LabelFrame(root, text="Search")
        self.f_search.pack(fill="x", pady=(6, 4))
        row = ttk.Frame(self.f_search)
        row.pack(fill="x", padx=6, pady=(3, 1))
        ttk.Label(row, text="Carriers", width=9).pack(side="left")
        for name in SCRIPTS:
            ttk.Checkbutton(row, text=name, variable=self.v_car[name]).pack(side="left", padx=5)
        ttk.Button(row, text="All", width=5, command=lambda: self.set_all(True)).pack(side="left", padx=(12, 2))
        ttk.Button(row, text="None", width=5, command=lambda: self.set_all(False)).pack(side="left", padx=2)

        row = ttk.Frame(self.f_search)
        row.pack(fill="x", padx=6, pady=1)
        ttk.Label(row, text="POL", width=9).pack(side="left")
        for value in POLS:
            ttk.Checkbutton(row, text=value, variable=self.v_pol[value]).pack(side="left", padx=5)
        ttk.Button(row, text="All", width=5, command=lambda: self.set_group(self.v_pol, True)).pack(side="left", padx=(8, 2))
        ttk.Button(row, text="None", width=5, command=lambda: self.set_group(self.v_pol, False)).pack(side="left", padx=2)
        ttk.Separator(row, orient="vertical").pack(side="left", fill="y", padx=14)
        ttk.Label(row, text="POD").pack(side="left", padx=(0, 6))
        for value in PODS:
            ttk.Checkbutton(row, text=value, variable=self.v_pod[value]).pack(side="left", padx=5)
        ttk.Button(row, text="All", width=5, command=lambda: self.set_group(self.v_pod, True)).pack(side="left", padx=(8, 2))
        ttk.Button(row, text="None", width=5, command=lambda: self.set_group(self.v_pod, False)).pack(side="left", padx=2)

        row = ttk.Frame(self.f_search)
        row.pack(fill="x", padx=6, pady=1)
        ttk.Label(row, text="Sailings", width=9).pack(side="left")
        labels = [label for label, _ in SAILINGS]
        current = next((label for label, value in SAILINGS if value == self.v_mode.get()), labels[0])
        self.v_mode_text = tk.StringVar(value=current)
        combo = ttk.Combobox(row, textvariable=self.v_mode_text, values=labels, state="readonly", width=27)
        combo.pack(side="left", padx=5)
        combo.bind("<<ComboboxSelected>>", lambda e: self.v_mode.set(dict(SAILINGS)[self.v_mode_text.get()]))
        ttk.Label(row, text="Weeks").pack(side="left", padx=(18, 4))
        ttk.Spinbox(row, from_=1, to=26, width=4, textvariable=self.v_weeks).pack(side="left")
        ttk.Label(row, text="From (YYYY-MM-DD, empty = today)").pack(side="left", padx=(18, 4))
        ttk.Entry(row, width=11, textvariable=self.v_from).pack(side="left")
        ttk.Label(row, text="Seconds between searches").pack(side="left", padx=(18, 4))
        ttk.Spinbox(row, from_=1, to=60, width=4, textvariable=self.v_pause).pack(side="left")

        row = ttk.Frame(self.f_search)
        row.pack(fill="x", padx=6, pady=(1, 4))
        ttk.Label(row, text="Options", width=9).pack(side="left")
        for text, variable in (("Dry run", self.v_dry), ("Headless", self.v_headless),
                ("Backup first", self.v_backup), ("Keep raw files", self.v_keep_raw),
                ("Keep cache", self.v_keep_cache), ("ZIM: --force", self.v_zim_force),
                ("ZIM: no saved profile", self.v_zim_no_profile)):
            ttk.Checkbutton(row, text=text, variable=variable).pack(side="left", padx=5)

        if self.folders_open:
            self.f_folders.pack(fill="x", pady=(6, 0), before=self.f_search)
        self.update_folders_button()
        ttk.Label(root, text="Made by Robert - Cargonet", anchor="center", foreground="#666666").pack(side="bottom", fill="x", pady=(0, 1))
        ttk.Separator(root).pack(side="bottom", fill="x", pady=(3, 2))
        self.status = tk.StringVar(value="Ready")
        ttk.Label(root, textvariable=self.status, anchor="w").pack(side="bottom", fill="x")

        output = ttk.LabelFrame(root, text="Output (log is kept between sessions)")
        output.pack(side="top", fill="both", expand=True, pady=(2, 2))
        output.rowconfigure(1, weight=1)
        output.columnconfigure(0, weight=1)
        controls = ttk.Frame(output)
        controls.grid(row=0, column=0, columnspan=2, sticky="w", padx=6, pady=(2, 0))
        ttk.Label(controls, text="Text size").pack(side="left")
        ttk.Spinbox(controls, from_=7, to=28, width=4, textvariable=self.v_font,
                    command=self.apply_text_style).pack(side="left", padx=(4, 16))
        ttk.Label(controls, text="Line spacing").pack(side="left")
        ttk.Spinbox(controls, from_=0, to=20, width=4, textvariable=self.v_space,
                    command=self.apply_text_style).pack(side="left", padx=(4, 16))
        ttk.Label(controls, text="(also Ctrl + mouse wheel to zoom)", foreground="#888888").pack(side="left")
        self.log = tk.Text(output, wrap="none", font=("Consolas", 10), undo=False)
        yscroll = ttk.Scrollbar(output, orient="vertical", command=self.log.yview)
        xscroll = ttk.Scrollbar(output, orient="horizontal", command=self.log.xview)
        self.log.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.log.grid(row=1, column=0, sticky="nsew")
        yscroll.grid(row=1, column=1, sticky="ns")
        xscroll.grid(row=2, column=0, sticky="ew")
        for widget in controls.winfo_children():
            if isinstance(widget, ttk.Spinbox):
                widget.bind("<Return>", lambda e: self.apply_text_style())
                widget.bind("<FocusOut>", lambda e: self.apply_text_style())
        self.log.bind("<Control-MouseWheel>", self.zoom)
        self.apply_text_style()

    @staticmethod
    def _int(var, default):
        try:
            return int(var.get())
        except (tk.TclError, ValueError):
            return default

    def apply_text_style(self):
        try:
            size = max(7, min(28, int(self.v_font.get())))
            spacing = max(0, min(20, int(self.v_space.get())))
        except (tk.TclError, ValueError):
            return
        self.log.configure(font=("Consolas", size), spacing1=spacing, spacing3=spacing)

    def zoom(self, event):
        try:
            size = int(self.v_font.get()) + (1 if event.delta > 0 else -1)
        except (tk.TclError, ValueError):
            return "break"
        self.v_font.set(max(7, min(28, size)))
        self.apply_text_style()
        return "break"

    def toggle_folders(self):
        self.folders_open = not self.folders_open
        if self.folders_open:
            self.f_folders.pack(fill="x", pady=(6, 0), before=self.f_search)
        else:
            self.f_folders.pack_forget()
        self.update_folders_button()

    def update_folders_button(self):
        self.btn_folders.config(text="⚙ Folders  ▲" if self.folders_open else "⚙ Folders  ▼")

    def browse(self, var, kind):
        start = var.get() or str(HERE)
        if kind == "dir":
            selected = filedialog.askdirectory(initialdir=start)
        else:
            selected = filedialog.askopenfilename(initialdir=self.v_work.get() or start,
                                                  filetypes=[("Excel", "*.xlsx"), ("All", "*.*")])
        if selected:
            var.set(os.path.normpath(selected))

    def set_all(self, value):
        for variable in self.v_car.values():
            variable.set(value)

    @staticmethod
    def set_group(group, value):
        for variable in group.values():
            variable.set(value)

    def say(self, text):
        self.log.insert("end", text)
        self.log.see("end")
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as handle:
                handle.write(text)
        except OSError:
            pass

    def load_log(self):
        try:
            old = LOG_FILE.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        if len(old) > LOG_KEEP:
            old = old[-LOG_KEEP:]
            old = old[old.find("\n") + 1:]
            try:
                LOG_FILE.write_text(old, encoding="utf-8")
            except OSError:
                pass
        if old.strip():
            self.log.insert("end", old)
            self.log.insert("end", "\n" + "-" * 24 + " previous session above " + "-" * 24 + "\n")
            self.log.see("end")

    def xlsx_path(self):
        path = Path(self.v_xlsx.get())
        return path if path.is_absolute() else Path(self.v_work.get()) / path

    def config(self):
        try:
            weeks = int(self.v_weeks.get())
            pause = float(self.v_pause.get())
        except (tk.TclError, ValueError):
            raise ValueError("Weeks and seconds must be numbers.")
        pol = [key for key, value in self.v_pol.items() if value.get()]
        pod = [key for key, value in self.v_pod.items() if value.get()]
        if not pol or not pod:
            raise ValueError("Tick at least one POL and one POD.")
        from_date = self.v_from.get().strip()
        if from_date:
            try:
                datetime.strptime(from_date, "%Y-%m-%d")
            except ValueError:
                raise ValueError("From date must look like 2026-11-10.")
        return {"scripts": self.v_scripts.get(), "work": self.v_work.get(), "xlsx": str(self.xlsx_path()),
                "carriers": {key: value.get() for key, value in self.v_car.items()},
                "pol": pol, "pod": pod, "mode": self.v_mode.get(), "weeks": weeks,
                "from": from_date, "pause": pause, "dry": self.v_dry.get(),
                "headless": self.v_headless.get(), "backup": self.v_backup.get(),
                "keep_raw": self.v_keep_raw.get(), "keep_cache": self.v_keep_cache.get(),
                "zim_force": self.v_zim_force.get(), "zim_no_profile": self.v_zim_no_profile.get(),
                "font": self._int(self.v_font, 10), "space": self._int(self.v_space, 0)}

    def load_settings(self):
        try:
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_settings(self):
        try:
            cfg = self.config()
            cfg.pop("from", None)
            cfg["xlsx"] = self.v_xlsx.get()
            SETTINGS_FILE.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
        except Exception:
            pass

    def on_close(self):
        if self.running and not messagebox.askyesno("Quit", "A run is still going. Stop it and quit?"):
            return
        self.stop()
        self.save_settings()
        self.destroy()

    def run(self):
        try:
            cfg = self.config()
        except ValueError as exc:
            messagebox.showerror("Check the settings", str(exc))
            return
        commands = build_commands(cfg)
        if not commands:
            messagebox.showwarning("No carrier", "Tick at least one carrier.")
            return
        if not Path(cfg["work"]).is_dir():
            messagebox.showerror("Work folder", f"Folder not found:\n{cfg['work']}")
            return
        if not Path(cfg["xlsx"]).exists():
            messagebox.showerror("Workbook", f"Workbook not found:\n{cfg['xlsx']}")
            return
        if not commands[0][1][0]:
            messagebox.showerror("Python not found", "Python is not installed or not in PATH. Install required packages.")
            return
        missing = [carrier for carrier, command in commands if not Path(command[2]).exists()]
        if missing:
            messagebox.showerror("Scripts folder", f"Script(s) not found for: {', '.join(missing)}\nCheck the Scripts folder.")
            return
        self.save_settings()
        self.stop_flag = False
        self.running = True
        self.btn_run.config(state="disabled")
        self.btn_update_wb.config(state="disabled")
        self.btn_stop.config(state="normal")
        threading.Thread(target=self.worker, args=(cfg, commands), daemon=True).start()

    def worker(self, cfg, commands):
        ui = lambda func, *args: self.after(0, func, *args)
        statuses = []
        ui(self.say, f"\n##### Run started {datetime.now():%Y-%m-%d %H:%M:%S} #####\n")
        try:
            if cfg["backup"] and not cfg["dry"]:
                workbook = Path(cfg["xlsx"])
                backup_dir = Path(cfg["work"]) / "backups"
                backup_dir.mkdir(exist_ok=True)
                backup_path = backup_dir / f"{workbook.stem}_{datetime.now():%Y%m%d_%H%M%S}_before_run.xlsx"
                shutil.copy2(workbook, backup_path)
                ui(self.say, f"Backup: {backup_path}\n")
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            for carrier, command in commands:
                if self.stop_flag:
                    statuses.append((carrier, "skipped (stopped)"))
                    continue
                ui(self.status.set, f"Running {carrier} ...")
                ui(self.say, "\n" + "=" * 60 + f"\n{carrier}\n" + "=" * 60 + "\n")
                ui(self.say, "> " + " ".join(f'"{part}"' if " " in part else part for part in command[1:]) + "\n")
                try:
                    self.proc = subprocess.Popen(command, cwd=cfg["work"], env=env, stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                        errors="replace", creationflags=flags)
                    for line in self.proc.stdout:
                        ui(self.say, line)
                    return_code = self.proc.wait()
                except Exception as exc:
                    ui(self.say, f"Could not start {carrier}: {exc}\n")
                    return_code = -1
                if self.stop_flag:
                    statuses.append((carrier, "stopped by you"))
                elif return_code == 0:
                    statuses.append((carrier, "OK"))
                elif return_code == 3:
                    statuses.append((carrier, "STOPPED - website blocked access; wait before running again"))
                else:
                    statuses.append((carrier, f"finished with errors (code {return_code})"))
        finally:
            ui(self.say, "\n" + "=" * 60 + "\nSUMMARY\n" + "=" * 60 + "\n")
            for carrier, status in statuses:
                ui(self.say, f"  {carrier:8s} {status}\n")
            ui(self.done)

    def done(self):
        self.running = False
        self.proc = None
        self.btn_run.config(state="normal")
        self.btn_update_wb.config(state="normal")
        self.btn_stop.config(state="disabled")
        self.status.set("Finished" if not self.stop_flag else "Stopped")

    def stop(self):
        self.stop_flag = True
        process = self.proc
        if process and process.poll() is None:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    process.terminate()
            except Exception:
                pass
            self.say("\n-- stopped by you --\n")

    def clean_cache(self):
        if self.running:
            messagebox.showinfo("Busy", "Wait until the run is finished.")
            return
        work = Path(self.v_work.get())
        freed = count = 0
        for profile in PROFILES:
            root = work / profile
            if not root.is_dir():
                self.say(f"{profile}: not found - skipped\n")
                continue
            profile_count = 0
            for base, names in ((root, CACHE_TOP), (root / "Default", CACHE_DEFAULT)):
                for name in names:
                    folder = base / name
                    if not folder.is_dir():
                        continue
                    try:
                        size = sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
                        shutil.rmtree(folder)
                        freed += size
                        profile_count += 1
                    except OSError:
                        self.say(f"   could not delete {folder.name} - is Chrome still open?\n")
            count += profile_count
            self.say(f"{profile}: {profile_count} cache folder(s) deleted\n")
        self.say(f"Cache cleaned: {count} folder(s), {freed / 1048576:.1f} MB. Cookies and sessions kept.\n")

    @staticmethod
    def _parse_log_sailings(log_text):
        """Parse sailing lines, keeping the fixed-width routing column intact."""
        carrier = pol = pod = None
        by_carrier = {}
        fixed_line_re = re.compile(
            r"^\s{2,}([A-Z]{3})\s+([A-Z]{3})\s+(\S+)\s*->\s*(\S+)\s+(?:(\S+)\s+)?CY\s+(.{12})\s+SI\s+(.{12})\s+(.{14})\s+(.+)$"
        )
        legacy_line_re = re.compile(
            r"^\s{2,}([A-Z]{3})\s+([A-Z]{3})\s+(\S+)\s*->\s*(\S+)\s+(?:(\S+)\s+)?CY\s+(.*?)\s+SI\s+(.*?)\s+(direct|transshipment|t/s|\S+)\s+(.+)$"
        )
        header_re = re.compile(r"^([A-Z]{3})\s*->\s*([A-Z]{3})\b")
        for raw_line in log_text.splitlines():
            stripped = raw_line.strip()
            if stripped.startswith("Carrier :"):
                carrier = stripped.split(":", 1)[1].strip().upper()
                continue
            if stripped in SCRIPTS:
                carrier = stripped
                continue
            match = header_re.match(stripped)
            if match:
                pol, pod = match.group(1).upper(), match.group(2).upper()
                continue
            match = fixed_line_re.match(raw_line) or legacy_line_re.match(raw_line)
            if match and carrier:
                r_pol, r_pod, etd, eta, transit, cy, si, routing, vessel = match.groups()
                record = {"carrier": carrier, "pol": (r_pol or pol or "").upper(),
                          "pod": (r_pod or pod or "").upper(), "etd": etd.strip(), "eta": eta.strip(),
                          "transit": (transit or "").strip(), "cy": cy.strip(), "si": si.strip(),
                          "routing": routing.strip(), "vessel_voyage": vessel.strip()}
                by_carrier.setdefault(carrier, []).append(record)
        return by_carrier

    def update_workbook(self):
        if self.running:
            messagebox.showinfo("Busy", "Wait until the current run is finished.")
            return
        try:
            cfg = self.config()
        except ValueError as exc:
            messagebox.showerror("Check the settings", str(exc))
            return
        xlsx = Path(cfg["xlsx"])
        if not xlsx.exists():
            messagebox.showerror("Workbook", f"Workbook not found:\n{xlsx}")
            return
        by_carrier = self._parse_log_sailings(self.log.get("1.0", "end-1c"))
        total_rows = sum(len(records) for records in by_carrier.values())
        if total_rows == 0:
            messagebox.showwarning("No sailings in log", "No parsed sailing rows were found in the Output log.")
            return
        try:
            import openpyxl
        except ImportError:
            messagebox.showerror("Missing openpyxl", "openpyxl is required to update the workbook.")
            return
        while True:
            try:
                if cfg["backup"] and not cfg["dry"]:
                    backup_dir = Path(cfg["work"]) / "backups"
                    backup_dir.mkdir(exist_ok=True)
                    backup = backup_dir / f"{xlsx.stem}_{datetime.now():%Y%m%d_%H%M%S}_before_update.xlsx"
                    shutil.copy2(xlsx, backup)
                    self.say(f"Backup: {backup}\n")
                if not cfg["dry"]:
                    wb = openpyxl.load_workbook(xlsx)
                    written = []
                    for carrier_name, records in by_carrier.items():
                        sheet_name = carrier_name if carrier_name in wb.sheetnames else wb.sheetnames[0]
                        ws = wb[sheet_name]
                        existing = {tuple(str(value or "").strip() for value in row[:10])
                                    for row in ws.iter_rows(min_row=2, values_only=True)}
                        added = 0
                        for record in records:
                            values = (record["carrier"], record["pol"], record["pod"], record["etd"],
                                      record["eta"], record["transit"], record["cy"], record["si"],
                                      record["routing"], record["vessel_voyage"])
                            if values not in existing:
                                ws.append(list(values))
                                existing.add(values)
                                added += 1
                        written.append(f"{sheet_name}: {added} row(s) added")
                    wb.save(xlsx)
                    self.say(f"\nUpdated {xlsx.name} from log ({', '.join(written)}).\n")
                    self.status.set("Workbook updated from log")
                else:
                    self.say(f"\nDry run - {total_rows} sailing row(s) ready from log; workbook not changed.\n")
                    self.status.set("Dry run complete")
                break
            except PermissionError:
                self.say(f"[!] {xlsx.name} is open in Excel. Close it now - retrying in 3s...\n")
                retry = messagebox.askretrycancel("Workbook locked",
                    f"{xlsx.name} is open in Excel.\nClose it now and click Retry, or Cancel to abort.")
                if not retry:
                    self.status.set("Update cancelled (file open)")
                    break
                time.sleep(3)
            except Exception as exc:
                messagebox.showerror("Update workbook", str(exc))
                self.status.set("Update error")
                break

    def open_path(self, path):
        try:
            os.startfile(str(path))
        except AttributeError:
            subprocess.Popen(["xdg-open", str(path)])
        except OSError as exc:
            messagebox.showerror("Open", str(exc))

    def open_xlsx(self):
        self.open_path(self.xlsx_path())

    def open_work(self):
        self.open_path(self.v_work.get())


if __name__ == "__main__":
    App().mainloop()
