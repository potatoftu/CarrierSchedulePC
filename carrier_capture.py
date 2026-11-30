"""
carrier_capture.py  -  records what a carrier's schedule website sends while YOU do one normal search.
I then use the recording to write the automatic script for that carrier (same way as for ZIM).

SETUP: same as before (py -m pip install playwright). Uses your Google Chrome.

RUN (one carrier at a time):
    py carrier_capture.py ONE
    py carrier_capture.py MSK
    py carrier_capture.py EMC
    py carrier_capture.py ZIM            (optional)
    py carrier_capture.py --url "https://..." --name OTHER

WHAT TO DO when the Chrome window opens:
  1. Accept cookies if asked.
  2. Do ONE search the way you normally do:  Haiphong -> Los Angeles, direct only, departures in October.
     (For MSK use Los Angeles too. Later routes like NYC = Newark for MSK I will handle in the script.)
  3. Make the cut-off times visible: open each sailing's "details" / "more" if the site hides them there.
  4. When the results are on screen, come back to this black window and press ENTER.
Then upload ALL files from the folder  capture_<NAME>  to the chat. The most important one is page_text_0_0.txt
(the text of the results page) - please do not leave it out.

Privacy: cookies and login headers are NOT saved. Values of parameters named token/auth/password/session
are replaced by REDACTED. Analytics/cookie-banner traffic is skipped. Still, glance at requests.json before sending.
"""
import argparse, json, os, re, sys

URLS = {
    "ZIM": "https://www.zim.com/schedules/point-to-point",
    "ONE": "https://www.one-line.com/one-ecom/schedule/point-to-point-schedule",
    "MSK": "https://www.maersk.com/schedules/pointToPoint",
    "EMC": "https://ss.shipmentlink.com/tvs2/jsp/TVS2_InteractiveSchedule.jsp",
}
SKIP = ("onetrust", "cookielaw", "google", "doubleclick", "gstatic", "hcaptcha", "facebook", "linkedin", "hotjar",
        "clarity.ms", "newrelic", "adobedtm", "demdex", "omtrdc", "tiktok", "twitter", "youtube", "bing.com",
        "akamaihd", "sentry", "datadog", "qualtrics", "fullstory", "cloudflareinsights", "optimizely", "salesforce")
SECRET = re.compile(r'(?i)((?:token|auth|password|passwd|secret|session|jwt|bearer|cookie)[^=&":,]*["]?\s*[=:]\s*["]?)([^&"\s,}]+)')


def redact(s):
    return SECRET.sub(lambda m: m.group(1) + "REDACTED", s) if s else s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name", nargs="?", help="ZIM, ONE, MSK or EMC")
    ap.add_argument("--url")
    ap.add_argument("--name", dest="name2")
    a = ap.parse_args()
    name = (a.name2 or a.name or "").upper()
    url = a.url or URLS.get(name)
    if not url:
        sys.exit("Usage: py carrier_capture.py ONE|MSK|EMC|ZIM   (or --url ... --name ...)")
    out = f"capture_{name}"
    os.makedirs(out, exist_ok=True)

    from playwright.sync_api import sync_playwright
    reqs, resps = [], []
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=False, args=["--start-maximized"])
        except Exception:
            browser = p.chromium.launch(headless=False, args=["--start-maximized"])
        ctx = browser.new_context(no_viewport=True)      # use the real window size, so cookie boxes at the bottom are visible

        def on_request(r):
            if r.resource_type in ("xhr", "fetch", "document") and not any(k in r.url for k in SKIP):
                reqs.append({"method": r.method, "type": r.resource_type, "url": redact(r.url),
                             "post_data": redact(r.post_data), "content_type": r.headers.get("content-type", "")})

        def on_response(r):
            try:
                if r.request.resource_type not in ("xhr", "fetch", "document") or any(k in r.url for k in SKIP):
                    return
                ct = r.headers.get("content-type", "")
                entry = {"url": redact(r.url), "status": r.status, "content_type": ct}
                try:
                    txt = r.text()
                except Exception as e:                      # body not readable: record why
                    entry["error"] = f"body unreadable: {e}"
                    resps.append(entry); return
                try:
                    entry["body"] = json.loads(txt)         # JSON -> keep as data
                except Exception:
                    if "html" not in ct:                    # skip ordinary HTML pages, keep other text
                        entry["text"] = txt[:200000]
                    else:
                        return
                resps.append(entry)
            except Exception:
                pass
        ctx.on("request", on_request)       # covers every tab / popup the site opens
        ctx.on("response", on_response)
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=90000)
        print("\nChrome is open. Do your search now (Haiphong -> Los Angeles, direct only, October),")
        print("make the cut-off times visible, then come back here and press ENTER.")
        input("\n>>> Press ENTER when the results are on screen... ")
        page.wait_for_timeout(1500)

        errs = []
        for i, pg in enumerate(ctx.pages):
            try:
                pg.screenshot(path=os.path.join(out, f"screenshot_{i}.png"), full_page=True)
            except Exception as e:
                errs.append(f"screenshot {i}: {e}")
            for j, fr in enumerate(pg.frames):
                txt = None
                try:
                    txt = fr.inner_text("body", timeout=20000)
                except Exception as e:
                    errs.append(f"inner_text {i}_{j} {fr.url[:80]}: {e}")
                    try:
                        txt = fr.evaluate("document.body ? document.body.innerText : ''")
                    except Exception as e2:
                        errs.append(f"evaluate {i}_{j}: {e2}")
                if txt is not None:
                    with open(os.path.join(out, f"page_text_{i}_{j}.txt"), "w", encoding="utf-8") as f:
                        f.write(fr.url + "\n\n" + txt)
                try:
                    html = fr.content()
                    if j == 0 or "shipmentlink" in url:         # keep HTML of the main page(s)
                        with open(os.path.join(out, f"page_{i}_{j}.html"), "w", encoding="utf-8") as f:
                            f.write(html)
                except Exception as e:
                    errs.append(f"content {i}_{j}: {e}")
        if errs:
            with open(os.path.join(out, "capture_errors.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(errs))
        browser.close()
    with open(os.path.join(out, "requests.json"), "w", encoding="utf-8") as f:
        json.dump(reqs, f, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "responses.json"), "w", encoding="utf-8") as f:
        json.dump(resps, f, ensure_ascii=False, indent=1, default=str)
    print(f"\nSaved {len(reqs)} requests, {len(resps)} JSON responses to folder: {out}")
    print("Upload ALL files from that folder to the chat.")


if __name__ == "__main__":
    main()
