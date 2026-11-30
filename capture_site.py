"""
capture_site.py - Record a carrier schedule website so its structure can be analysed.

Opens a real browser window. YOU use the site normally (type the ports, pick
from the dropdown, press Search, open a result). While you do that, the script
records in the background:
  - every API call the page makes (URL, method, request body, JSON response)
  - on each snapshot: page HTML, iframe HTML, full-page screenshot,
    visible text, and an inventory of form fields / buttons with CSS paths
At the end everything is zipped into ONE file for you to upload to Claude.

Cookies / authorization headers are removed from the saved files.

Setup (once, in Command Prompt):
    pip install playwright openpyxl
    python -m playwright install chromium

Run:
    python capture_site.py                      (carrier ONE, URL from Ref sheet)
    python capture_site.py --carrier ZIM
    python capture_site.py --url https://...    (any URL)
"""

import argparse
import asyncio
import json
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_URLS = {
    "ONE": "https://www.one-line.com/one-ecom/schedule/point-to-point-schedule",
}
SENSITIVE_HEADERS = {"cookie", "set-cookie", "authorization", "proxy-authorization",
                     "x-csrf-token", "x-xsrf-token"}
MAX_BODY_BYTES = 5 * 1024 * 1024
SKIP_URL_PARTS = ("google-analytics", "googletagmanager", "doubleclick", "facebook",
                  "hotjar", "clarity.ms", "newrelic", "nr-data", "onetrust", "cookielaw",
                  "adobedtm", "omtrdc", "demdex", "linkedin", "bing.com")

INVENTORY_JS = r"""
() => {
  const SEL = 'input,select,textarea,button,[role=button],[role=combobox],[role=listbox],' +
              '[role=option],[role=tab],[role=checkbox],[role=radio],[contenteditable=true],label,a[href]';
  const cssPath = (el) => {
    const parts = [];
    while (el && el.nodeType === 1 && parts.length < 7) {
      let s = el.tagName.toLowerCase();
      if (el.id) { parts.unshift(s + '#' + CSS.escape(el.id)); break; }
      const cls = [...el.classList].slice(0, 2).map(c => '.' + CSS.escape(c)).join('');
      s += cls;
      const p = el.parentElement;
      if (p) {
        const sib = [...p.children].filter(c => c.tagName === el.tagName);
        if (sib.length > 1) s += `:nth-of-type(${sib.indexOf(el) + 1})`;
      }
      parts.unshift(s);
      el = p;
    }
    return parts.join(' > ');
  };
  const out = [];
  for (const el of [...document.querySelectorAll(SEL)].slice(0, 2000)) {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    const visible = r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
    if (el.tagName === 'A' && !visible) continue;
    const data = {};
    for (const a of el.attributes) {
      if (a.name.startsWith('data-') || a.name.startsWith('formcontrolname') || a.name.startsWith('ng-'))
        data[a.name] = (a.value || '').slice(0, 80);
    }
    out.push({
      tag: el.tagName.toLowerCase(),
      id: el.id || null,
      name: el.getAttribute('name'),
      type: el.getAttribute('type'),
      role: el.getAttribute('role'),
      placeholder: el.getAttribute('placeholder'),
      aria_label: el.getAttribute('aria-label'),
      for: el.getAttribute('for'),
      href: el.tagName === 'A' ? (el.getAttribute('href') || '').slice(0, 150) : null,
      value: el.type === 'password' ? '***' : ((el.value ?? '') + '').slice(0, 100),
      text: (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 100),
      class: typeof el.className === 'string' ? el.className.slice(0, 150) : '',
      attrs: data,
      visible,
      box: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)],
      path: cssPath(el),
    });
  }
  return out;
}
"""


def slug(text, maxlen=50):
    s = re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")
    return (s[:maxlen] or "x")


def clean_headers(headers):
    return {k: v for k, v in (headers or {}).items() if k.lower() not in SENSITIVE_HEADERS}


def url_from_ref(xlsx_path, carrier):
    """Find the carrier's link in column B of the Ref sheet."""
    p = Path(xlsx_path)
    if not p.exists():
        return None
    try:
        from openpyxl import load_workbook
        wb = load_workbook(p, read_only=True, data_only=True)
        if "Ref" not in wb.sheetnames:
            return None
        for row in wb["Ref"].iter_rows(values_only=True):
            if row and row[0] and str(row[0]).strip().upper() == carrier.upper():
                if len(row) > 1 and row[1] and str(row[1]).startswith("http"):
                    return str(row[1]).strip()
    except Exception as e:
        print(f"  (could not read {p.name}: {e})")
    return None


class Capture:
    def __init__(self, out_dir: Path):
        self.out = out_dir
        self.api_dir = out_dir / "api"
        self.snap_dir = out_dir / "snapshots"
        self.api_dir.mkdir(parents=True, exist_ok=True)
        self.snap_dir.mkdir(parents=True, exist_ok=True)
        self.api_log = out_dir / "api_log.jsonl"
        self.nav_log = out_dir / "navigation_log.txt"
        self.counter = 0
        self.snap_n = 0
        self.tasks = set()
        self.closed = False
        self.endpoints = {}

    # ---------- background recording ----------
    def attach(self, context):
        context.on("page", self._on_page)
        context.on("close", lambda *_: setattr(self, "closed", True))
        for p in context.pages:
            self._on_page(p)

    def _on_page(self, page):
        page.on("response", lambda r: self._spawn(self._on_response(r)))
        page.on("framenavigated", lambda f: self._log_nav(f))

    def _spawn(self, coro):
        t = asyncio.ensure_future(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    def _log_nav(self, frame):
        try:
            if frame.parent_frame is None:
                with open(self.nav_log, "a", encoding="utf-8") as f:
                    f.write(f"{datetime.now():%H:%M:%S}  {frame.url}\n")
        except Exception:
            pass

    async def _on_response(self, resp):
        try:
            req = resp.request
            rtype = req.resource_type
            ctype = (resp.headers or {}).get("content-type", "")
            url = resp.url
            if any(s in url for s in SKIP_URL_PARTS):
                return
            if rtype not in ("xhr", "fetch") and "json" not in ctype:
                return
            self.counter += 1
            n = self.counter
            try:
                post = req.post_data
            except Exception:
                post = "<binary>"
            entry = {
                "n": n,
                "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
                "method": req.method,
                "url": url,
                "status": resp.status,
                "resource_type": rtype,
                "content_type": ctype,
                "request_headers": clean_headers(req.headers),
                "post_data": post,
                "response_headers": clean_headers(resp.headers),
                "body_file": None,
            }
            body = None
            try:
                body = await resp.body()
            except Exception as e:
                entry["body_error"] = str(e)[:200]
            if body:
                truncated = len(body) > MAX_BODY_BYTES
                body = body[:MAX_BODY_BYTES]
                path_part = slug(urlparse(url).path.split("/")[-1] or urlparse(url).path)
                is_json = "json" in ctype
                fname = f"{n:04d}_{req.method}_{path_part}.{'json' if is_json else 'txt'}"
                fpath = self.api_dir / fname
                text = body.decode("utf-8", errors="replace")
                if is_json and not truncated:
                    try:
                        text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
                    except Exception:
                        pass
                fpath.write_text(text, encoding="utf-8")
                entry["body_file"] = f"api/{fname}"
                entry["body_bytes"] = len(body)
                entry["truncated"] = truncated
            with open(self.api_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            key = f"{req.method} {url.split('?')[0]}"
            self.endpoints[key] = self.endpoints.get(key, 0) + 1
            if "json" in ctype:
                print(f"    [api {n}] {resp.status} {req.method} {url[:110]}")
        except Exception as e:
            print(f"    (response logging error: {e})")

    # ---------- snapshots ----------
    async def snapshot(self, context, label):
        if self.closed:
            print("  Browser is closed - cannot snapshot.")
            return
        self.snap_n += 1
        d = self.snap_dir / f"{self.snap_n:02d}_{slug(label, 40)}"
        d.mkdir(parents=True, exist_ok=True)
        meta = {"label": label, "time": datetime.now().isoformat(timespec="seconds"), "tabs": []}
        for i, page in enumerate(context.pages):
            if page.is_closed():
                continue
            pre = f"tab{i}"
            tab = {"tab": i, "url": page.url}
            try:
                tab["title"] = await page.title()
            except Exception:
                pass
            try:
                (d / f"{pre}_page.html").write_text(await page.content(), encoding="utf-8")
            except Exception as e:
                tab["html_error"] = str(e)[:200]
            try:
                await page.screenshot(path=str(d / f"{pre}_screenshot.png"), full_page=True, timeout=20000)
            except Exception:
                try:
                    await page.screenshot(path=str(d / f"{pre}_screenshot.png"), timeout=15000)
                except Exception as e:
                    tab["screenshot_error"] = str(e)[:200]
            try:
                txt = await page.evaluate("() => document.body ? document.body.innerText : ''")
                (d / f"{pre}_visible_text.txt").write_text(txt, encoding="utf-8")
            except Exception:
                pass
            elements = []
            tab["frames"] = []
            for j, fr in enumerate(page.frames):
                try:
                    items = await fr.evaluate(INVENTORY_JS)
                    for it in items:
                        it["frame"] = j
                    elements.extend(items)
                except Exception:
                    pass
                if j > 0:
                    tab["frames"].append({"frame": j, "url": fr.url, "name": fr.name})
                    try:
                        (d / f"{pre}_frame{j}.html").write_text(
                            f"<!-- frame url: {fr.url} -->\n" + await fr.content(), encoding="utf-8")
                    except Exception:
                        pass
            (d / f"{pre}_elements.json").write_text(
                json.dumps(elements, indent=1, ensure_ascii=False), encoding="utf-8")
            tab["element_count"] = len(elements)
            meta["tabs"].append(tab)
        (d / "snapshot_info.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"  Snapshot #{self.snap_n} '{label}' saved ({len(meta['tabs'])} tab(s)).")

    def write_summary(self, carrier, start_url):
        lines = [f"Carrier: {carrier}", f"Start URL: {start_url}",
                 f"Snapshots: {self.snap_n}", f"API responses recorded: {self.counter}", "",
                 "Endpoints (count  method url):"]
        for k, v in sorted(self.endpoints.items(), key=lambda x: -x[1]):
            lines.append(f"  {v:3d}  {k}")
        (self.out / "summary.txt").write_text("\n".join(lines), encoding="utf-8")


def zip_dir(src: Path) -> Path:
    zpath = src.with_suffix(".zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for f in src.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(src.parent))
    return zpath


HELP = """
------------------------------------------------------------------
Use the browser window normally. Commands here (then press Enter):
  <Enter>          take a snapshot now
  my label         take a snapshot named "my label"
  t                snapshot in 5 seconds  (switch to browser, e.g. keep a dropdown open)
  t 10 dropdown    snapshot in 10 seconds named "dropdown"
  h                show this help
  q                finish, save and zip
------------------------------------------------------------------
Typical steps:
  1. Close the cookie banner. Complete a human check if one appears.
  2. Fill the search form (open a dropdown and use  t 8 dropdown  to
     capture it while it is open, then click back into the browser).
  3. Search, wait for the results  ->  type a label, e.g.  results lax
  4. Open a sailing's details (cut-off times)  ->  e.g.  detail lax
  5. Repeat for other routes, then  q
------------------------------------------------------------------"""


async def run(args):
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("Playwright is not installed. Run:\n  pip install playwright openpyxl\n"
              "  python -m playwright install chromium")
        return 1

    carrier = args.carrier.upper()
    url = args.url or url_from_ref(args.xlsx, carrier) or DEFAULT_URLS.get(carrier)
    if not url:
        print(f"No URL for {carrier}. Use --url or check the Ref sheet in {args.xlsx}.")
        return 1

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = Path(args.out) / f"capture_{carrier}_{ts}"
    cap = Capture(out)
    print(f"Carrier : {carrier}\nURL     : {url}\nSaving  : {out.resolve()}")

    async with async_playwright() as pw:
        kw = dict(user_data_dir=str(Path(args.profile).resolve()), headless=False, no_viewport=True,
                  record_har_path=str(out / "network.har"), record_har_content="omit",
                  args=["--start-maximized"])
        context, browser = None, None
        if args.fresh:
            # plain new browser window with no saved profile (same way zim_schedule.py opens Chrome)
            try:
                browser = await pw.chromium.launch(channel=None if args.bundled else "chrome",
                                                   headless=False, args=["--start-maximized"])
            except Exception:
                browser = await pw.chromium.launch(headless=False, args=["--start-maximized"])
            context = await browser.new_context(no_viewport=True, record_har_path=str(out / "network.har"),
                                                record_har_content="omit")
            print("Browser : new Chrome window (no saved profile)")
        if context is None and not args.bundled:
            try:
                context = await pw.chromium.launch_persistent_context(channel="chrome", **kw)
                print("Browser : your installed Google Chrome")
            except Exception:
                context = None
        if context is None:
            context = await pw.chromium.launch_persistent_context(**kw)
            print("Browser : Playwright Chromium")

        cap.attach(context)
        page = context.pages[0] if context.pages else await context.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=90000)
            try:
                await page.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
        except Exception as e:
            print(f"  Page load warning: {e}")
        await cap.snapshot(context, "landing")
        print(HELP)

        loop = asyncio.get_running_loop()
        try:
            while not cap.closed:
                cmd = (await loop.run_in_executor(None, input, "\n[capture] > ")).strip()
                if cap.closed:
                    break
                low = cmd.lower()
                if low in ("q", "quit", "exit"):
                    break
                if low in ("h", "help", "?"):
                    print(HELP)
                    continue
                m = re.match(r"^t(?:\s+(\d+))?(?:\s+(.+))?$", cmd, re.I)
                if m:
                    secs = int(m.group(1) or 5)
                    label = m.group(2) or "timed"
                    for s in range(secs, 0, -1):
                        print(f"  snapshot in {s}...", end="\r")
                        await asyncio.sleep(1)
                    print(" " * 30, end="\r")
                    await cap.snapshot(context, label)
                else:
                    await cap.snapshot(context, cmd or "step")
        except (KeyboardInterrupt, EOFError):
            print("\nStopping...")

        if not cap.closed:
            try:
                await cap.snapshot(context, "final")
            except Exception:
                pass
        if cap.tasks:
            await asyncio.gather(*list(cap.tasks), return_exceptions=True)
        try:
            await context.close()
        except Exception:
            pass
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass

    cap.write_summary(carrier, url)
    zpath = zip_dir(out)
    size_mb = zpath.stat().st_size / 1024 / 1024
    print(f"\nDone. {cap.snap_n} snapshots, {cap.counter} API responses.")
    print(f"Upload this file to Claude:\n  {zpath.resolve()}  ({size_mb:.1f} MB)")
    return 0


def main():
    ap = argparse.ArgumentParser(description="Record a carrier schedule website for analysis.")
    ap.add_argument("--carrier", default="ONE", help="Carrier code as in the Ref sheet (default ONE)")
    ap.add_argument("--url", help="Override the start URL")
    ap.add_argument("--xlsx", default="Schedule_template.xlsx", help="Workbook with the Ref sheet")
    ap.add_argument("--out", default="captures", help="Output folder (default: captures)")
    ap.add_argument("--profile", default="browser_profile",
                    help="Browser profile folder (keeps cookies between runs)")
    ap.add_argument("--bundled", action="store_true", help="Use Playwright Chromium instead of installed Chrome")
    ap.add_argument("--fresh", action="store_true",
                    help="Open a plain new browser window without a saved profile")
    args = ap.parse_args()
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sys.exit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
