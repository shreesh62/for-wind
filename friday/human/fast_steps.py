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

# Spoken app name -> (launch id ShellExecute can resolve, title text
# that proves the right window arrived, governing toggle). Launch
# ids are single tokens: a spoken multi-word name ("file explorer")
# is not a launch target and must never be handed to the shell.
APP_ALIASES: Dict[str, Tuple[str, str, str]] = {
    "calculator": ("calc", "Calculator", "system_control"),
    "calc": ("calc", "Calculator", "system_control"),
    "paint": ("mspaint", "Paint", "system_control"),
    "ms paint": ("mspaint", "Paint", "system_control"),
    "notepad": ("notepad", "Notepad", "files"),
    "file explorer": ("explorer", "Explorer", "files"),
    "explorer": ("explorer", "Explorer", "files"),
    "windows explorer": ("explorer", "Explorer", "files"),
    "file manager": ("explorer", "Explorer", "files"),
    "rustyfiles": ("rustyfiles", "RustyFiles", "files"),
    "rusty files": ("rustyfiles", "RustyFiles", "files"),
    "spotify": ("spotify", "Spotify", "system_control"),
    "chrome": ("chrome", "Chrome", "browser"),
    "google chrome": ("chrome", "Chrome", "browser"),
    "brave": ("brave", "Brave", "browser"),
    "brave browser": ("brave", "Brave", "browser"),
    "edge": ("msedge", "Edge", "browser"),
    "microsoft edge": ("msedge", "Edge", "browser"),
    "firefox": ("firefox", "Firefox", "browser"),
    "whatsapp": ("whatsapp", "WhatsApp", "messaging"),
    # Settings home, not the Display page (crazy76): bare
    # ms-settings: is allowlisted by the launch layer.
    "settings": ("ms-settings:", "Settings",
                 "system_control"),
    "windows settings": ("ms-settings:", "Settings",
                         "system_control"),
    "task manager": ("taskmgr", "Task Manager", "system_control"),
    "terminal": ("wt", "Terminal", "coding"),
    "windows terminal": ("wt", "Terminal", "coding"),
    "command prompt": ("cmd", "Command Prompt", "coding"),
    "cmd": ("cmd", "Command Prompt", "coding"),
    "powershell": ("powershell", "PowerShell", "coding"),
    "vs code": ("code", "Visual Studio Code", "coding"),
    "vscode": ("code", "Visual Studio Code", "coding"),
    "visual studio code": ("code", "Visual Studio Code", "coding"),
    "word": ("winword", "Word", "files"),
    "microsoft word": ("winword", "Word", "files"),
    "excel": ("excel", "Excel", "files"),
    "powerpoint": ("powerpnt", "PowerPoint", "files"),
    "snipping tool": ("snippingtool", "Snipping Tool",
                      "system_control"),
    "documents": ("Documents", "Documents", "files"),
    "downloads": ("Downloads", "Downloads", "files"),
    "desktop": ("Desktop", "Desktop", "files"),
    "pictures": ("Pictures", "Pictures", "files"),
    "music folder": ("Music", "Music", "files"),
    "videos": ("Videos", "Videos", "files"),
}

_SETTINGS_PAGES = {
    "display": "ms-settings:display", "sound": "ms-settings:sound",
    "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi",
    "bluetooth": "ms-settings:bluetooth",
    "apps": "ms-settings:appsfeatures",
    "privacy": "ms-settings:privacy",
    "update": "ms-settings:windowsupdate",
    "windows update": "ms-settings:windowsupdate",
    "network": "ms-settings:network",
    "notifications": "ms-settings:notifications",
    "notification": "ms-settings:notifications",
    "hotspot": "ms-settings:network-mobilehotspot",
    "camera": "ms-settings:privacy-webcam",
    "mic": "ms-settings:privacy-microphone",
    "microphone": "ms-settings:privacy-microphone",
    "location": "ms-settings:privacy-location",
    "default apps": "ms-settings:defaultapps",
    "startup": "ms-settings:startupapps",
    "power": "ms-settings:powersleep",
    "accessibility": "ms-settings:easeofaccess",
    "language": "ms-settings:regionlanguage",
    "time": "ms-settings:dateandtime",
    "date": "ms-settings:dateandtime",
    # Round3 pages (crazy136): bare nouns opened fake apps
    # (themes/backup/recovery/clipboard) and taskbar
    # near-miss-corrected to Task Manager.
    "accounts": "ms-settings:emailandaccounts",
    "storage": "ms-settings:storagesense",
    "battery": "ms-settings:batterysaver",
    "mouse": "ms-settings:mousetouchpad",
    "keyboard": "ms-settings:typing",
    "printer": "ms-settings:printers",
    "printers": "ms-settings:printers",
    "fonts": "ms-settings:fonts",
    "region": "ms-settings:regionlanguage",
    "personalization": "ms-settings:personalization",
    "gaming": "ms-settings:gaming-gamebar",
    "about": "ms-settings:about",
    "clipboard": "ms-settings:clipboard",
    "installed apps": "ms-settings:appsfeatures",
    "sign-in options": "ms-settings:signinoptions",
    "sign in options": "ms-settings:signinoptions",
    "lock screen": "ms-settings:personalization-lock",
    "themes": "ms-settings:themes",
    "theme": "ms-settings:themes",
    "taskbar": "ms-settings:taskbar",
    "start": "ms-settings:personalization-start",
    "search": "ms-settings:search",
    "backup": "ms-settings:backup",
    "recovery": "ms-settings:recovery",
    "activation": "ms-settings:activation",
    "troubleshoot": "ms-settings:troubleshoot",
}


def canonical_app(name: str) -> Optional[Tuple[str, str, str]]:
    """Resolve a spoken app/folder/settings name to a launchable
    target, or None when it is not a single app at all (a compound
    command the planner must decompose, never a shell target)."""
    if not isinstance(name, str) or len(name) > 200:
        return None
    import unicodedata as _ud
    name = "".join(
        c for c in _ud.normalize("NFKC", name)
        if _ud.category(c) != "Cf")
    text = " ".join(name.strip().lower().split())
    text = text.rstrip(".!?")
    for suffix in (" for me", " please", " app", " application"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    for prefix in ("the ", "my ", "a ", "an "):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    if not text or "," in text or " and " in text \
            or " then " in text:
        return None
    if text in APP_ALIASES:
        return APP_ALIASES[text]
    # Exact Settings-page identity beats typo correction
    # (crazy136): "taskbar" near-miss-corrected to Task
    # Manager, a different surface entirely.
    _page0 = " ".join(
        text.replace("settings", "").replace("page", "").split())
    if _page0 in _SETTINGS_PAGES and (
            "settings" in text or text == _page0 and _page0
            not in ("camera", "notifications", "notification",
                    "search", "start", "apps", "update", "time",
                    "date", "language", "power", "about")):
        return (_SETTINGS_PAGES[_page0], "Settings",
                "system_control")
    # A unique typo of a known app corrects to that app; a typo
    # of a site falls through to the site/planner lane.  The
    # misspelling itself is never a shell target.
    from friday.windows.app_launch import (
        display_name, near_miss_app)
    corrected = near_miss_app(text, extra=(
        "gmail", "youtube", "instagram", "facebook", "maps",
        "inbox", "email"))
    if corrected is not None:
        if corrected in APP_ALIASES:
            return APP_ALIASES[corrected]
        if isinstance(corrected, str) and len(corrected) <= 64 \
                and corrected[:1].isalnum() \
                and ".." not in corrected \
                and all(ch.isalnum() or ch in "._+-"
                        for ch in corrected) \
                and corrected not in (
                    "gmail", "youtube", "instagram", "facebook",
                    "maps", "inbox", "email"):
            display = display_name(corrected)
            return corrected, (str(display)[:100]
                               if isinstance(display, str)
                               and display else corrected), \
                "system_control"
        return None
    # "settings display page" / "display settings" -> known page.
    page = text.replace("settings", "").replace("page", "")
    page = " ".join(page.split())
    if page in _SETTINGS_PAGES and (
            "settings" in text or text == page and page not in (
                # Bare ambiguous nouns keep their app/panel
                # identity (camera app, notifications panel,
                # search/start verbs); the rest are Settings
                # pages, never fake apps (crazy136).
                "camera", "notifications", "notification",
                "search", "start", "apps", "update", "time",
                "date", "language", "power", "about")):
        return (_SETTINGS_PAGES[page], "Settings",
                "system_control")
    if " " not in text and len(text) <= 64 \
            and not text.isdigit() \
            and text[0].isalnum() and ".." not in text \
            and all(ch.isalnum() or ch in "._+-" for ch in text):
        # A single-token installed-app id; the shell resolves it or
        # refuses honestly. Leading -/. tokens are flags/paths,
        # never app ids handed to the shell.
        return text, text, "system_control"
    return None

# routine -> (toggle, steps-builder)
def steps_for(routine: str, args: Dict[str, Any],
              preferred_apps=None
              ) -> Optional[Tuple[str, List[RoutineStep]]]:
    if not isinstance(args, dict):
        return None
    _q = args.get("query")
    if "query" in args and _q is not None \
            and not isinstance(_q, str):
        return None  # corrupt query is not an empty query
    if isinstance(_q, str) and len(_q) > 2000:
        return None  # never silently search a truncated query
    query = _q.strip() if isinstance(_q, str) else ""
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
        _app = args.get("app")
        app = _app.strip() if isinstance(_app, str) else ""
        if not app or len(app) > 500 or " and " in app.lower() \
                or app.isdigit() or __import__("re").search(
                    r"\b(?:do[- ]?not|don'?t|dont|never)\b",
                    app.lower()):
            return None  # numeric token is an IP encoding /
            # number, never an app launch target
        if " " not in app and "." in app and "/" not in app \
                and not app.endswith("++"):
            # Bare host only: userinfo/port/query tricks
            # ("example.com@evil.example") are not a site the
            # user named.
            import re as _re
            if not _re.fullmatch(
                    r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
                    r"(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+",
                    app.lower()):
                return None
            _host = app.lower()
            # Numeric/hex IP encodings browsers resolve as
            # loopback/private (0x7f.0.0.1, 0177.0.0.1) are
            # not public sites the user named.
            if all(part.isdigit() or part.startswith("0x")
                   for part in _host.split(".")):
                return None
            if _host == "localhost" or _host.endswith(
                    (".localhost", ".local", ".internal")):
                return None
            try:
                import ipaddress as _ip
                _addr = _ip.ip_address(_host)
            except ValueError:
                _addr = None
            if _addr is not None and not _addr.is_global:
                return None  # loopback/private host is not a site
            return "browser", [RoutineStep("open", "https://" + app),
                               RoutineStep("read")]
        # Compound names are the planner's, never a shell target.
        if "," in app or " then " in app.lower():
            return None
        # Deterministic desktop routine carries the canonical app
        # name, folder handling and a window expectation
        # (Calculator, File Explorer, Downloads...).
        from friday.human.desktop_routines import \
            match_desktop_command
        plan = match_desktop_command(
            "open " + app, preferred_apps=preferred_apps)
        if plan is not None:
            return plan.toggle, plan.steps
        # Spoken names the desktop matcher does not own (settings
        # pages, WhatsApp, VS Code...) resolve to launch ids.
        resolved = canonical_app(app)
        if resolved is None:
            return None  # compound goal: planner decomposes it
        launch, expect, toggle = resolved
        return toggle, [RoutineStep("open", launch, expect=expect)]
    if routine == "media_control":
        _action = args.get("action")
        action = _action.strip().lower()[:32] \
            if isinstance(_action, str) else ""
        action = {"resume": "play", "skip": "next"}.get(
            action, action)
        if action in ("seek_back", "seek_forward"):
            _secs = args.get("seconds", args.get("value"))
            if isinstance(_secs, bool):
                return None
            if isinstance(_secs, int) and not 0 < _secs <= 3600:
                return None
            secs = str(_secs).strip() if isinstance(
                _secs, (int, str)) else ""
            if len(secs) > 4 or not secs.isascii() \
                    or not secs.isdigit() \
                    or not 0 < int(secs) <= 3600:
                return None
            return "system_control", [RoutineStep(
                "media", action, text=secs, expect="position")]
        if action == "set_speed":
            _rate = args.get("value", args.get("rate"))
            if isinstance(_rate, bool) or not isinstance(
                    _rate, (int, float, str)):
                return None
            try:
                rate = float(str(_rate).strip().rstrip("x"))
            except ValueError:
                return None
            if not 0.25 <= rate <= 4.0:
                return None
            text = "%g" % rate
            return "system_control", [RoutineStep(
                "media", action, text=text,
                expect=f"speed {text}x")]
        if action in ("speed_up", "speed_down", "loop_one",
                      "loop_all", "loop_off", "shuffle_on",
                      "shuffle_off", "download",
                      "chapter_next", "chapter_previous"):
            expect = {
                "loop_one": "repeat one",
                "loop_all": "repeat all",
                "loop_off": "repeat off",
                "shuffle_on": "shuffle on",
                "shuffle_off": "shuffle off",
                "download": "downloaded",
            }.get(action, "speed" if "speed" in action
                  else "chapter")
            return "system_control", [RoutineStep(
                "media", action, expect=expect)]
        if action not in ("play", "pause", "next", "previous"):
            return None
        expect = {"pause": "paused", "play": "playing"}.get(
            action, "")
        return "system_control", [RoutineStep(
            "media", action, expect=expect)]
    if routine == "volume":
        _action = args.get("action")
        action = _action.strip().lower()[:32] \
            if isinstance(_action, str) else ""
        if action == "set":
            _value = args.get("value")
            if isinstance(_value, bool):
                return None
            if isinstance(_value, int) and not 0 <= _value <= 100:
                return None
            value = str(_value).strip() if isinstance(
                _value, (int, str)) else ""
            if len(value) > 3 or not value.isascii() \
                    or not value.isdigit() or int(value) > 100:
                return None
            return "system_control", [RoutineStep(
                "volume", "set", text=str(int(value)),
                expect="volume")]
        if action not in ("mute", "unmute", "up", "down"):
            return None
        return "system_control", [RoutineStep(
            "volume", action,
            text="10" if action in ("up", "down") else "",
            expect="volume")]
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
    if routine not in ("tell_time", "tell_date"):
        return None
    if now is None:
        now = time.time()
    # now=0 is a real epoch, not "use wall clock"; NaN/inf/
    # bool/string raise instead of fabricating a time.
    import math
    if isinstance(now, bool) or not isinstance(now, (int, float)) \
            or not -62135596800 <= now <= 253402300799 \
            or not math.isfinite(float(now)):
        raise ValueError("invalid timestamp")
    dt = datetime.fromtimestamp(now)
    if routine == "tell_time":
        return dt.strftime("It's %I:%M %p.")
    if routine == "tell_date":
        return dt.strftime("Today is %A, %d %B %Y.")
    return None


ALL_ROUTINES = ("open_gmail", "open_maps", "open_youtube",
                "open_app", "web_search", "tell_time", "tell_date",
                "screenshot", "lock_screen", "media_control",
                "volume")


def lock_screen_now(platform: Optional[str] = None) -> dict:
    """Direct lock via Win32; honest failure off Windows."""
    if platform is not None and (
            not isinstance(platform, str) or not platform.strip()
            or len(platform) > 32):
        # Corrupt platform must not fall back to the real
        # platform and lock a screen nobody asked to lock.
        return {"ok": False, "detail": "invalid platform"}
    plat = platform if isinstance(platform, str) else sys.platform
    if plat != "win32":
        return {"ok": False,
                "detail": "lock needs Windows"}
    import ctypes
    ok = bool(ctypes.windll.user32.LockWorkStation())
    return {"ok": ok,
            "detail": "LockWorkStation called" if ok
            else "LockWorkStation refused"}
