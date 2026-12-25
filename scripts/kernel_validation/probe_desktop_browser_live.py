"""Diagnostic: does DesktopBrowserController actually operate a browser (no CDP)?

Isolates the controller from the planner/LLM: launch the target browser, navigate
to a known public page, then read the page via the fused perception (OCR). Prints
what was observed so we can tell a CONTROLLER problem (focus/OCR) from a
planner/evidence-flow problem. Drives real mouse/keyboard briefly.

Usage: python scripts/kernel_validation/probe_desktop_browser_live.py [chrome]

Only the user's real Google Chrome may be targeted; any other
browser/app name is refused (never Chromium, never an arbitrary
program launch). The desktop pipeline operates the Chrome window
as it stands; no dedicated-profile window is opened.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import os
# FRIDAY_DRY_RUN=1 aborts in main(); never pop it.



def main() -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    if len(sys.argv) > 2:
        print("usage: probe_desktop_browser_live.py [chrome]")
        return 2
    browser = sys.argv[1] if len(sys.argv) > 1 else "chrome"
    if browser.strip().lower() not in ("chrome", "google chrome"):
        print(f"[abort] browser {browser!r} refused: only the "
              "user's real Google Chrome may be targeted")
        return 2
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[2] / '.env')
    except Exception:
        pass
    from friday.actions.desktop_browser import DesktopBrowserController
    url = "https://en.wikipedia.org/wiki/Automation"
    print("[1] operating your real Chrome window as it stands "
          "(open Chrome first; nothing is launched) ...")

    c = DesktopBrowserController()
    print(f"[2] controller.available={c.available}")
    if c.available is not True or c.start() is not True:
        print("[FAIL] controller unavailable")
        return 1
    win = getattr(c, "_window", None)
    print(f"[3] captured window: {getattr(win, 'title', None)!r}")

    print(f"[4] navigate -> {url}")
    r = c.navigate(url)
    print(f"    navigate result: {r}")
    time.sleep(3.0)

    print("[5] observe_interactive ...")
    snap = c.observe_interactive(limit=20)
    if not isinstance(snap, dict):
        snap = {}
    els = snap.get("elements", [])
    if not isinstance(els, list):
        els = []
    print(f"    observe ok={snap.get('ok')} elements={len(els)} title={snap.get('title')!r}")
    for e in els[:6]:
        if isinstance(e, dict):
            print(f"      [{e.get('index')}] {e.get('tag')}:{e.get('role')} '{str(e.get('text', ''))[:40]}' @({e.get('x')},{e.get('y')})")

    print("[6] read_text ...")
    text = c.read_text(1200)
    if not isinstance(text, str):
        text = ""
    print(f"    read {len(text)} chars")
    print(f"    snippet: {text[:300]!r}")
    saw = "automation" in text.lower()
    print(f"[7] page-relevant text detected (OCR): {saw}")

    c.stop()
    ok = (isinstance(r, dict) and r.get("ok") is True
          and snap.get("ok") is True and saw and bool(text.strip()))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
