"""All nine fast-path routines as real steps or real handlers.

No fake success: a routine either produces operator steps that
verify on the surface, a local handler with a real answer
(time/date), or falls through (handled=False upstream) when it
cannot run here (e.g. lock/screenshot with no surface).
"""
from __future__ import annotations

import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

from friday.human.routines import RoutineStep

# routine -> (toggle, steps-builder)
def steps_for(routine: str, args: Dict[str, Any]
              ) -> Optional[Tuple[str, List[RoutineStep]]]:
    query = str(args.get("query") or "").strip()
    if routine == "open_gmail":
        return "email", [RoutineStep(
            "open", "https://mail.google.com", expect="Inbox")]
    if routine == "open_maps":
        url = "https://maps.google.com"
        if query:
            url += "/maps/search/" + quote_plus(query)
        return "browser", [RoutineStep("open", url, expect="Maps")]
    if routine == "open_youtube":
        url = "https://www.youtube.com"
        if query:
            url = ("https://www.youtube.com/results?search_query="
                   + quote_plus(query))
        return "browser", [RoutineStep("open", url, expect="YouTube")]
    if routine == "open_app":
        app = str(args.get("app") or "").strip()
        if not app:
            return None
        if " " not in app and "." in app and "/" not in app:
            return "browser", [RoutineStep("open", "https://" + app),
                               RoutineStep("read")]
        return "system_control", [RoutineStep("open", app)]
    if routine == "web_search":
        if not query:
            return None
        return "browser", [RoutineStep(
            "open",
            "https://www.google.com/search?q=" + quote_plus(query),
            expect=query.split()[0])]
    if routine == "screenshot":
        return "system_control", [RoutineStep("screenshot")]
    if routine == "lock_screen":
        # Real step: Win+L on Windows; surface key action verifies
        # by layout change. Off-surface this falls through.
        return "system_control", [RoutineStep("key", "win+l")]
    return None  # tell_time / tell_date are handlers, not steps


def handler_for(routine: str, *, now: Optional[float] = None
                ) -> Optional[str]:
    dt = datetime.fromtimestamp(now or time.time())
    if routine == "tell_time":
        return dt.strftime("It's %I:%M %p.")
    if routine == "tell_date":
        return dt.strftime("Today is %A, %d %B %Y.")
    return None


ALL_ROUTINES = ("open_gmail", "open_maps", "open_youtube",
                "open_app", "web_search", "tell_time", "tell_date",
                "screenshot", "lock_screen")


def lock_screen_now(platform: Optional[str] = None) -> dict:
    """Direct lock via Win32; honest failure off Windows."""
    plat = platform or sys.platform
    if plat != "win32":
        return {"ok": False,
                "detail": f"lock needs Windows (this is {plat})"}
    import ctypes
    ok = bool(ctypes.windll.user32.LockWorkStation())
    return {"ok": ok,
            "detail": "LockWorkStation called" if ok
            else "LockWorkStation refused"}
