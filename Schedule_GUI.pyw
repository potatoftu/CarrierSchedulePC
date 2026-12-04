"""
Schedule_GUI.pyw - one-screen interface for the carrier schedule scripts.

Put this file in the same folder as all.py / one.py / ... (or pick the folder inside the window).
Double-click it to open. Nothing to install: it only uses Python's built-in tkinter.

It does exactly what you would type in CMD (py one.py --pol HPH --pod LAX ...), one carrier after
another in the usual order (ONE, MSK, EMC, WHL, MATSON, HEDE, MSC, ZIM), and shows the output live.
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

FROZEN = getattr(sys, "frozen", False)      # True when running as the .exe
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
SETTINGS_FILE = HERE / "gui_settings.json"
LOG_FILE = HERE / "gui_log.txt"            # the Output window is saved here and reloaded at start
LOG_KEEP = 3_000_000                        # characters of old log kept (only the very oldest is trimmed)

SCRIPTS = {"ONE": "one.py", "MSK": "msk.py", "EMC": "emc.py", "WHL": "whl.py",
           "MATSON": "matson.py", "HEDE": "hede.py", "MSC": "msc.py", "COSCO": "cosco.py", "CMA": "cma.py", "ZIM": "zim.py"}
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
    """The Python that runs the carrier scripts (it must have playwright, openpyxl, pdfplumber).
    Inside the .exe, sys.executable is the .exe itself, so look for the installed Python instead."""
    if FROZEN:
        return shutil.which("py") or shutil.which("python") or shutil.which("python3") or ""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":     # pythonw cannot print; use python.exe next to it
        cand = exe.with_name("python.exe")
        if cand.exists():
            return str(cand)
    return str(exe)


def build_options(cfg):
    """Options shared by every carrier, from the window settings (a dict)."""
    o = []
    if 0 < len(cfg["pol"]) < len(POLS):          # all ticked = no filter
        o += ["--pol", *cfg["pol"]]
    if 0 < len(cfg["pod"]) < len(PODS):
        o += ["--pod", *cfg["pod"]]
    o += ["--weeks", str(cfg["weeks"])]
    if cfg["from"].strip():
        o += ["--from", cfg["from"].strip()]
    if cfg["mode"] == "dr":
        o.append("--dr")
    elif cfg["mode"] == "ts":
        o.append("--ts")
    elif cfg["mode"] == "both":
        o.append("--include-ts")
    if float(cfg["pause"]) != 4:
        o += ["--pause", str(cfg["pause"])]
    for key, flag in (("dry", "--dry-run"), ("headless", "--headless"),
                      ("keep_raw", "--keep-raw"), ("keep_cache", "--keep-cache")):
        if cfg[key]:
            o.append(flag)
    return o


def build_commands(cfg):
    """[(carrier, [command...])] in the normal run order."""
    scripts = Path(cfg["scripts"])
    common = build_options(cfg)
    cmds = []
    for carrier, fname in SCRIPTS.items():
        if not cfg["carriers"].get(carrier):
            continue
        cmd = [python_exe(), "-u", str(scripts / fname), *common, "--xlsx", cfg["xlsx"]]
        if carrier == "ZIM" and cfg["zim_force"]:
            cmd.append("--force")
        if carrier == "ZIM" and cfg.get("zim_no_profile"):
            cmd.append("--no-profile")
        cmds.append((carrier, cmd))
    return cmds


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Carrier Schedule Runner")
        self.geometry("1220x900")
        self.minsize(1100, 640)
        self.proc = None
        self.stop_flag = False
        self.running = False

        s = self.load_settings()

        # ---- variables
        self.v_scripts = tk.StringVar(value=s.get("scripts", str(HERE)))
        self.v_work = tk.StringVar(value=s.get("work", str(HERE)))
        self.v_xlsx = tk.StringVar(value=s.get("xlsx", "Schedule_template.xlsx"))
        self.v_car = {c: tk.BooleanVar(value=s.get("carriers", {}).get(c, True)) for c in SCRIPTS}
        sp, sd = s.get("pol", POLS), s.get("pod", PODS)
        sp = [sp] if isinstance(sp, str) else sp          # settings saved by the older version
        sd = [sd] if isinstance(sd, str) else sd
        self.v_pol = {x: tk.BooleanVar(value=(x in sp) or sp == ["All"]) for x in POLS}
        self.v_pod = {x: tk.BooleanVar(value=(x in sd) or sd == ["All"]) for x in PODS}
        self.v_mode = tk.StringVar(value=s.get("mode", "default"))
        self.v_weeks = tk.IntVar(value=s.get("weeks", 4))
        self.v_from = tk.StringVar(value="")
        self.v_pause = tk.DoubleVar(value=s.get("pause", 4))
        self.v_dry = tk.BooleanVar(value=False)
        self.v_headless = tk.BooleanVar(value=s.get("headless", False))
        self.v_backup = tk.BooleanVar(value=s.get("backup", False))
        self.v_keep_raw = tk.BooleanVar(value=s.get("keep_raw", False))
        self.v_keep_cache = tk.BooleanVar(value=s.get("keep_cache", False))
        self.v_zim_force = tk.BooleanVar(value=False)
        self.v_zim_no_profile = tk.BooleanVar(value=False)
        self.v_font = tk.IntVar(value=s.get("font", 10))        # output text size
        self.v_space = tk.IntVar(value=s.get("space", 0))       # extra pixels between output lines

        # folders panel: open only the first time (or when a path no longer works)
        self.folders_open = not (SETTINGS_FILE.exists() and Path(self.v_scripts.get()).is_dir()
                                 and self.xlsx_path().exists())
        self.build_ui()
        self.load_log()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------------ UI
    def build_ui(self):
        root = ttk.Frame(self, padding=(8, 6))
        root.pack(fill="both", expand=True)

        # ---- toolbar (run / tools / folders toggle)
        tb = ttk.Frame(root)
        tb.pack(fill="x")
        self.btn_run = ttk.Button(tb, text="▶  RUN", width=12, command=self.run)
        self.btn_run.pack(side="left", padx=(0, 4))
        self.btn_stop = ttk.Button(tb, text="■  STOP", width=10, command=self.stop, state="disabled")
        self.btn_stop.pack(side="left", padx=4)
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=10)
        self.btn_update_wb = ttk.Button(tb, text="Update workbook", command=self.update_workbook)
        self.btn_update_wb.pack(side="left", padx=4)
        ttk.Button(tb, text="Clean browser cache", command=self.clean_cache).pack(side="left", padx=4)
        ttk.Button(tb, text="Open workbook", command=self.open_xlsx).pack(side="left", padx=4)
        ttk.Button(tb, text="Open work folder", command=self.open_work).pack(side="left", padx=4)
        self.btn_folders = ttk.Button(tb, command=self.toggle_folders)
        self.btn_folders.pack(side="right")

        # ---- folders (set once; hidden afterwards, use the button on the right to show them)
        self.f_folders = ttk.LabelFrame(root, text="Folders (set once)")
        self.f_folders.columnconfigure(1, weight=1)
        for i, (label, var, kind) in enumerate((
                ("Scripts folder", self.v_scripts, "dir"),
                ("Work folder (raw_, profiles, backups)", self.v_work, "dir"),
                ("Workbook (.xlsx)", self.v_xlsx, "file"))):
            ttk.Label(self.f_folders, text=label).grid(row=i, column=0, sticky="w", padx=6, pady=1)
            ttk.Entry(self.f_folders, textvariable=var).grid(row=i, column=1, sticky="ew", padx=6, pady=1)
            ttk.Button(self.f_folders, text="Browse...", width=10,
                       command=lambda v=var, k=kind: self.browse(v, k)).grid(row=i, column=2, padx=6)

        # ---- search settings (compact: 4 rows)
        self.f_search = ttk.LabelFrame(root, text="Search")
        self.f_search.pack(fill="x", pady=(6, 4))
        fs = self.f_search

        r1 = ttk.Frame(fs)
        r1.pack(fill="x", padx=6, pady=(3, 1))
        ttk.Label(r1, text="Carriers", width=9).pack(side="left")
        for name in SCRIPTS:
            ttk.Checkbutton(r1, text=name, variable=self.v_car[name]).pack(side="left", padx=5)
        ttk.Button(r1, text="All", width=5, command=lambda: self.set_all(True)).pack(side="left", padx=(12, 2))
        ttk.Button(r1, text="None", width=5, command=lambda: self.set_all(False)).pack(side="left", padx=2)

        r2 = ttk.Frame(fs)
        r2.pack(fill="x", padx=6, pady=1)
        ttk.Label(r2, text="POL", width=9).pack(side="left")
        for v in POLS:
            ttk.Checkbutton(r2, text=v, variable=self.v_pol[v]).pack(side="left", padx=5)
        ttk.Button(r2, text="All", width=5, command=lambda: self.set_group(self.v_pol, True)).pack(side="left", padx=(8, 2))
        ttk.Button(r2, text="None", width=5, command=lambda: self.set_group(self.v_pol, False)).pack(side="left", padx=2)
        ttk.Separator(r2, orient="vertical").pack(side="left", fill="y", padx=14)
        ttk.Label(r2, text="POD").pack(side="left", padx=(0, 6))
        for v in PODS:
            ttk.Checkbutton(r2, text=v, variable=self.v_pod[v]).pack(side="left", padx=5)
        ttk.Button(r2, text="All", width=5, command=lambda: self.set_group(self.v_pod, True)).pack(side="left", padx=(8, 2))
        ttk.Button(r2, text="None", width=5, command=lambda: self.set_group(self.v_pod, False)).pack(side="left", padx=2)

        r3 = ttk.Frame(fs)
        r3.pack(fill="x", padx=6, pady=1)
        ttk.Label(r3, text="Sailings", width=9).pack(side="left")
        labels = [lbl for lbl, _ in SAILINGS]
        cur = next((lbl for lbl, val in SAILINGS if val == self.v_mode.get()), labels[0])
        self.v_mode_text = tk.StringVar(value=cur)
        cb = ttk.Combobox(r3, textvariable=self.v_mode_text, values=labels, state="readonly", width=27)
        cb.pack(side="left", padx=5)
        cb.bind("<<ComboboxSelected>>",
                lambda e: self.v_mode.set(dict(SAILINGS)[self.v_mode_text.get()]))
        ttk.Label(r3, text="Weeks").pack(side="left", padx=(18, 4))
        ttk.Spinbox(r3, from_=1, to=26, width=4, textvariable=self.v_weeks).pack(side="left")
        ttk.Label(r3, text="From (YYYY-MM-DD, empty = today)").pack(side="left", padx=(18, 4))
        ttk.Entry(r3, width=11, textvariable=self.v_from).pack(side="left")
        ttk.Label(r3, text="Seconds between searches").pack(side="left", padx=(18, 4))
        ttk.Spinbox(r3, from_=1, to=60, width=4, textvariable=self.v_pause).pack(side="left")

        r4 = ttk.Frame(fs)
        r4.pack(fill="x", padx=6, pady=(1, 4))
        ttk.Label(r4, text="Options", width=9).pack(side="left")
        for text, var in (("Dry run", self.v_dry), ("Headless", self.v_headless),
                          ("Backup first", self.v_backup), ("Keep raw files", self.v_keep_raw),
                          ("Keep cache", self.v_keep_cache), ("ZIM: --force", self.v_zim_force),
                          ("ZIM: no saved profile", self.v_zim_no_profile)):
            ttk.Checkbutton(r4, text=text, variable=var).pack(side="left", padx=5)

        if self.folders_open:
            self.f_folders.pack(fill="x", pady=(6, 0), before=self.f_search)
        self.update_folders_button()

        # ---- footer first (so the output area takes all the space that is left)
        ttk.Label(root, text="Made by Robert - Cargonet", anchor="center",
                  foreground="#666666").pack(side="bottom", fill="x", pady=(0, 1))
        ttk.Separator(root).pack(side="bottom", fill="x", pady=(3, 2))
        self.status = tk.StringVar(value="Ready")
        ttk.Label(root, textvariable=self.status, anchor="w").pack(side="bottom", fill="x")

        # ---- output (big)
        lf = ttk.LabelFrame(root, text="Output (log is kept between sessions)")
        lf.pack(side="top", fill="both", expand=True, pady=(2, 2))
        lf.rowconfigure(1, weight=1)
        lf.columnconfigure(0, weight=1)
        ctl = ttk.Frame(lf)
        ctl.grid(row=0, column=0, columnspan=2, sticky="w", padx=6, pady=(2, 0))
        ttk.Label(ctl, text="Text size").pack(side="left")
        ttk.Spinbox(ctl, from_=7, to=28, width=4, textvariable=self.v_font,
                    command=self.apply_text_style).pack(side="left", padx=(4, 16))
        ttk.Label(ctl, text="Line spacing").pack(side="left")
        ttk.Spinbox(ctl, from_=0, to=20, width=4, textvariable=self.v_space,
                    command=self.apply_text_style).pack(side="left", padx=(4, 16))
        ttk.Label(ctl, text="(also Ctrl + mouse wheel to zoom)", foreground="#888888").pack(side="left")
        self.log = tk.Text(lf, wrap="none", font=("Consolas", 10), undo=False)
        ysb = ttk.Scrollbar(lf, orient="vertical", command=self.log.yview)
        xsb = ttk.Scrollbar(lf, orient="horizontal", command=self.log.xview)
        self.log.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        self.log.grid(row=1, column=0, sticky="nsew")
        ysb.grid(row=1, column=1, sticky="ns")
        xsb.grid(row=2, column=0, sticky="ew")
        for w in ctl.winfo_children():          # typing a number + Enter / leaving the box also applies
            if isinstance(w, ttk.Spinbox):
                w.bind("<Return>", lambda e: self.apply_text_style())
                w.bind("<FocusOut>", lambda e: self.apply_text_style())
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
            sp = max(0, min(20, int(self.v_space.get())))
        except (tk.TclError, ValueError):
            return
        self.log.configure(font=("Consolas", size), spacing1=sp, spacing3=sp)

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

    # ------------------------------------------------------------------ helpers
    def browse(self, var, kind):
        start = var.get() or str(HERE)
        if kind == "dir":
            p = filedialog.askdirectory(initialdir=start)
        else:
            p = filedialog.askopenfilename(initialdir=self.v_work.get() or start,
                                           filetypes=[("Excel", "*.xlsx"), ("All", "*.*")])
        if p:
            var.set(os.path.normpath(p))

    def set_all(self, val):
        for v in self.v_car.values():
            v.set(val)

    @staticmethod
    def set_group(group, val):
        for v in group.values():
            v.set(val)

    def say(self, text):
        self.log.insert("end", text)
        self.log.see("end")
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write(text)
        except OSError:
            pass

    def load_log(self):
        """Show the log of the previous sessions again (and keep the file from growing forever)."""
        try:
            old = LOG_FILE.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        if len(old) > LOG_KEEP:
            old = old[-LOG_KEEP:]
            old = old[old.find("\n") + 1:]            # start on a whole line
            try:
                LOG_FILE.write_text(old, encoding="utf-8")
            except OSError:
                pass
        if old.strip():
            self.log.insert("end", old)
            self.log.insert("end", "\n" + "-" * 24 + " previous session above " + "-" * 24 + "\n")
            self.log.see("end")

    def xlsx_path(self):
        p = Path(self.v_xlsx.get())
        return p if p.is_absolute() else Path(self.v_work.get()) / p

    def config(self):
        try:
            weeks = int(self.v_weeks.get())
            pause = float(self.v_pause.get())
        except (tk.TclError, ValueError):
            raise ValueError("Weeks and seconds must be numbers.")
        pol = [k for k, v in self.v_pol.items() if v.get()]
        pod = [k for k, v in self.v_pod.items() if v.get()]
        if not pol or not pod:
            raise ValueError("Tick at least one POL and one POD.")
        frm = self.v_from.get().strip()
        if frm:
            try:
                datetime.strptime(frm, "%Y-%m-%d")
            except ValueError:
                raise ValueError("From date must look like 2026-11-10.")
        return {"scripts": self.v_scripts.get(), "work": self.v_work.get(), "xlsx": str(self.xlsx_path()),
                "carriers": {k: v.get() for k, v in self.v_car.items()},
                "pol": pol, "pod": pod, "mode": self.v_mode.get(),
                "weeks": weeks, "from": frm, "pause": pause,
                "dry": self.v_dry.get(), "headless": self.v_headless.get(), "backup": self.v_backup.get(),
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

    # ------------------------------------------------------------------ run
    def run(self):
        try:
            cfg = self.config()
        except ValueError as e:
            messagebox.showerror("Check the settings", str(e))
            return
        cmds = build_commands(cfg)
        if not cmds:
            messagebox.showwarning("No carrier", "Tick at least one carrier.")
            return
        if not Path(cfg["work"]).is_dir():
            messagebox.showerror("Work folder", f"Folder not found:\n{cfg['work']}")
            return
        if not Path(cfg["xlsx"]).exists():
            messagebox.showerror("Workbook", f"Workbook not found:\n{cfg['xlsx']}")
            return
        if not cmds[0][1][0]:
            messagebox.showerror("Python not found",
                                 "Python is not installed (or not in PATH).\nInstall it from python.org, "
                                 "tick 'Add Python to PATH', and install: pip install playwright openpyxl pdfplumber")
            return
        missing = [c for c, cmd in cmds if not Path(cmd[2]).exists()]
        if missing:
            messagebox.showerror("Scripts folder", f"Script(s) not found for: {', '.join(missing)}\n"
                                 f"Check the Scripts folder.")
            return
        self.save_settings()
        self.stop_flag = False
        self.running = True
        self.btn_run.config(state="disabled")
        self.btn_update_wb.config(state="disabled")
        self.btn_stop.config(state="normal")
        threading.Thread(target=self.worker, args=(cfg, cmds), daemon=True).start()

    def worker(self, cfg, cmds):
        ui = lambda f, *a: self.after(0, f, *a)
        status = []
        ui(self.say, f"\n##### Run started {datetime.now():%Y-%m-%d %H:%M:%S} #####\n")
        try:
            if cfg["backup"] and not cfg["dry"]:
                x = Path(cfg["xlsx"])
                bdir = Path(cfg["work"]) / "backups"
                bdir.mkdir(exist_ok=True)
                bp = bdir / f"{x.stem}_{datetime.now():%Y%m%d_%H%M%S}_before_run.xlsx"
                shutil.copy2(x, bp)
                ui(self.say, f"Backup: {bp}\n")

            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            for carrier, cmd in cmds:
                if self.stop_flag:
                    status.append((carrier, "skipped (stopped)"))
                    continue
                ui(self.status.set, f"Running {carrier} ...")
                ui(self.say, "\n" + "=" * 60 + f"\n{carrier}\n" + "=" * 60 + "\n")
                ui(self.say, "> " + " ".join(f'"{c}"' if " " in c else c for c in cmd[1:]) + "\n")
                try:
                    self.proc = subprocess.Popen(cmd, cwd=cfg["work"], env=env, stdout=subprocess.PIPE,
                                                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                                 text=True, encoding="utf-8", errors="replace",
                                                 creationflags=flags)
                    for line in self.proc.stdout:
                        ui(self.say, line)
                    rc = self.proc.wait()
                except Exception as e:           # noqa
                    ui(self.say, f"Could not start {carrier}: {e}\n")
                    rc = -1
                if self.stop_flag:
                    status.append((carrier, "stopped by you"))
                elif rc == 0:
                    status.append((carrier, "OK"))
                elif rc == 3:
                    status.append((carrier, "STOPPED - website blocked access; wait before running again"))
                else:
                    status.append((carrier, f"finished with errors (code {rc})"))
        finally:
            ui(self.say, "\n" + "=" * 60 + "\nSUMMARY\n" + "=" * 60 + "\n")
            for c, st in status:
                ui(self.say, f"  {c:8s} {st}\n")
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
        p = self.proc
        if p and p.poll() is None:
            try:
                if os.name == "nt":      # kill the script and the Chrome it opened
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)],
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    p.terminate()
            except Exception:
                pass
            self.say("\n-- stopped by you --\n")

    # ------------------------------------------------------------------ tools
    def clean_cache(self):
        if self.running:
            messagebox.showinfo("Busy", "Wait until the run is finished.")
            return
        work = Path(self.v_work.get())
        freed, n = 0, 0
        for prof in PROFILES:
            root = work / prof
            if not root.is_dir():
                self.say(f"{prof}: not found - skipped\n")
                continue
            cnt = 0
            for base, names in ((root, CACHE_TOP), (root / "Default", CACHE_DEFAULT)):
                for name in names:
                    d = base / name
                    if not d.is_dir():
                        continue
                    try:
                        size = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
                        shutil.rmtree(d)
                        freed += size
                        cnt += 1
                    except OSError:
                        self.say(f"   could not delete {d.name} - is Chrome still open?\n")
            n += cnt
            self.say(f"{prof}: {cnt} cache folder(s) deleted\n")
        self.say(f"Cache cleaned: {n} folder(s), {freed / 1048576:.1f} MB. Cookies and sessions kept.\n")

    @staticmethod
    def _parse_log_sailings(log_text):
        """Parse sailing lines from log output into records grouped by carrier."""
        carrier = None
        pol = None
        pod = None
        by_carrier = {}
        line_re = re.compile(
            r"^\s{2,}([A-Z]{3})\s+([A-Z]{3})\s+(\S+)\s*->\s*(\S+)\s+(?:(\S+)\s+)?CY\s+(.*?)\s+SI\s+(.*?)\s+(direct|transshipment|t/s|\S+)\s+(.+)$"
        )
        hdr_re = re.compile(r"^([A-Z]{3})\s*->\s*([A-Z]{3})\b")
        for raw_line in log_text.splitlines():
            s = raw_line.strip()
            if s.startswith("Carrier :"):
                carrier = s.split(":", 1)[1].strip().upper()
                continue
            if s in SCRIPTS:
                carrier = s
                continue
            mh = hdr_re.match(s)
            if mh:
                pol, pod = mh.group(1).upper(), mh.group(2).upper()
                continue
            m = line_re.match(raw_line)
            if m and carrier:
                r_pol, r_pod, etd, eta, tt, cy, si, routing, vv = m.groups()
                rec = {
                    "carrier": carrier,
                    "pol": (r_pol or pol or "").upper(),
                    "pod": (r_pod or pod or "").upper(),
                    "etd": etd.strip(),
                    "eta": eta.strip(),
                    "transit": (tt or "").strip(),
                    "cy": cy.strip(),
                    "si": si.strip(),
                    "routing": routing.strip(),
                    "vessel_voyage": vv.strip(),
                }
                by_carrier.setdefault(carrier, []).append(rec)
        return by_carrier

    def update_workbook(self):
        if self.running:
            messagebox.showinfo("Busy", "Wait until the current run is finished.")
            return
        try:
            cfg = self.config()
        except ValueError as e:
            messagebox.showerror("Check the settings", str(e))
            return
        xlsx = Path(cfg["xlsx"])
        if not xlsx.exists():
            messagebox.showerror("Workbook", f"Workbook not found:\n{xlsx}")
            return

        log_text = self.log.get("1.0", "end-1c")
        by_carrier = self._parse_log_sailings(log_text)
        total_rows = sum(len(v) for v in by_carrier.values())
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
                    bdir = Path(cfg["work"]) / "backups"
                    bdir.mkdir(exist_ok=True)
                    bp = bdir / f"{xlsx.stem}_{datetime.now():%Y%m%d_%H%M%S}_before_update.xlsx"
                    shutil.copy2(xlsx, bp)
                    self.say(f"Backup: {bp}\n")

                if not cfg["dry"]:
                    wb = openpyxl.load_workbook(xlsx)
                    written_summary = []
                    for car, recs in by_carrier.items():
                        sheet_name = car if car in wb.sheetnames else wb.sheetnames[0]
                        ws = wb[sheet_name]
                        existing = {
                            tuple(str(c or "").strip() for c in row[:10])
                            for row in ws.iter_rows(min_row=2, values_only=True)
                        }
                        added = 0
                        for r in recs:
                            vals = (
                                r["carrier"], r["pol"], r["pod"], r["etd"], r["eta"],
                                r["transit"], r["cy"], r["si"], r["routing"], r["vessel_voyage"]
                            )
                            if vals not in existing:
                                ws.append(list(vals))
                                existing.add(vals)
                                added += 1
                        written_summary.append(f"{sheet_name}: {added} row(s) added")
                    wb.save(xlsx)
                    self.say(f"\nUpdated {xlsx.name} from log ({', '.join(written_summary)}).\n")
                    self.status.set("Workbook updated from log")
                else:
                    self.say(f"\nDry run - {total_rows} sailing row(s) ready from log; workbook not changed.\n")
                    self.status.set("Dry run complete")
                break
            except PermissionError:
                self.say(f"[!] {xlsx.name} is open in Excel. Close it now - retrying in 3s...\n")
                retry = messagebox.askretrycancel(
                    "Workbook locked",
                    f"{xlsx.name} is open in Excel.\nClose it now and click Retry, or Cancel to abort."
                )
                if not retry:
                    self.status.set("Update cancelled (file open)")
                    break
                time.sleep(3)
            except Exception as e:
                messagebox.showerror("Update workbook", str(e))
                self.status.set("Update error")
                break

    def open_path(self, p):
        try:
            os.startfile(str(p))             # Windows
        except AttributeError:
            subprocess.Popen(["xdg-open", str(p)])
        except OSError as e:
            messagebox.showerror("Open", str(e))

    def open_xlsx(self):
        self.open_path(self.xlsx_path())

    def open_work(self):
        self.open_path(self.v_work.get())


if __name__ == "__main__":
    App().mainloop()
