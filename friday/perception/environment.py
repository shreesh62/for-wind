"""Environment perception — what's already running, open, available.

Per ADR-020: Every task begins with observation. FRIDAY must know
what applications, windows, tabs, and files are already available
before deciding what to do. Skip unnecessary work. Reuse existing state.

This module observes the full machine environment:
- Running processes / applications
- Open windows (titles, apps)
- Browser tabs (if connected)
- Active sessions (logged-in state)
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

# Heavy optional stacks load on first observation, never at
# import: pyautogui drags in pyscreeze/cv2/numpy (~0.4s and
# ~40MB on the VM), and merely importing this module for the
# EnvironmentState type (planner lane) paid it on first plan.
# The *_AVAILABLE flags flip only after a load attempt; an
# injected module global (tests) is honoured as-is.
psutil = None  # type: ignore[assignment]
PSUTIL_AVAILABLE = False
pyautogui = None  # type: ignore[assignment]
PYAUTOGUI_AVAILABLE = False
_LOAD_TRIED = set()


def _load_optional(name):
    """Import psutil/pyautogui once, on demand; module or None."""
    global psutil, pyautogui, PSUTIL_AVAILABLE, PYAUTOGUI_AVAILABLE
    current = globals().get(name)
    if current is not None:
        return current
    if name in _LOAD_TRIED:
        return None
    _LOAD_TRIED.add(name)
    try:
        import importlib
        module = importlib.import_module(name)
    except (ImportError, KeyError, OSError):
        # Headless Linux: pyautogui raises KeyError('DISPLAY').
        return None
    globals()[name] = module
    if name == "psutil":
        PSUTIL_AVAILABLE = True
    else:
        PYAUTOGUI_AVAILABLE = True
    return module


def _clean_text(value, cap=512):
    if not isinstance(value, str):
        return ""
    try:
        from friday.browser_unknown import _bounded_note
        return _bounded_note(value, cap)
    except Exception:
        return value[:cap]


def _clean_pid(value):
    return value if isinstance(value, int) \
        and not isinstance(value, bool) \
        and 0 <= value <= 2 ** 31 else 0


@dataclass
class RunningApp:
    """A running application."""

    name: str
    pid: int
    window_title: str = ""
    is_foreground: bool = False

    def __post_init__(self) -> None:
        self.name = _clean_text(self.name, 256)
        self.pid = _clean_pid(self.pid)
        self.window_title = _clean_text(self.window_title)
        self.is_foreground = self.is_foreground is True


@dataclass
class OpenWindow:
    """An open window on the desktop."""

    title: str
    app_name: str = ""
    is_minimized: bool = False
    is_foreground: bool = False

    def __post_init__(self) -> None:
        self.title = _clean_text(self.title)
        self.app_name = _clean_text(self.app_name, 256)
        self.is_minimized = self.is_minimized is True
        self.is_foreground = self.is_foreground is True


@dataclass
class BrowserTab:
    """A browser tab (when connected via DevTools)."""

    url: str
    title: str
    active: bool = False

    def __post_init__(self) -> None:
        # URL evidence: userinfo/query/path-params withheld,
        # host/path identity retained for tab matching.
        self.url = _clean_text(self.url, 2048)
        self.title = _clean_text(self.title)
        self.active = self.active is True


@dataclass
class EnvironmentState:
    """Complete environment snapshot — what's already available.

    The planner uses this to decide:
    - Is the needed app already open? (reuse it)
    - Is the target tab already open? (switch to it)
    - Is the file already open? (don't reopen)
    - What's the fastest path to the goal?
    """

    timestamp: float = 0.0
    running_apps: List[RunningApp] = field(default_factory=list)
    open_windows: List[OpenWindow] = field(default_factory=list)
    browser_tabs: List[BrowserTab] = field(default_factory=list)
    foreground_window: Optional[str] = None
    foreground_app: Optional[str] = None

    def __post_init__(self) -> None:
        stamp = self.timestamp
        self.timestamp = float(stamp) if isinstance(
            stamp, (int, float)) and not isinstance(stamp, bool) \
            and (0 <= stamp <= 4102444800 if isinstance(stamp, int)
                 else math.isfinite(stamp)
                 and 0.0 <= stamp <= 4102444800) else 0.0
        for name, kind in (("running_apps", RunningApp),
                           ("open_windows", OpenWindow),
                           ("browser_tabs", BrowserTab)):
            value = getattr(self, name)
            setattr(self, name, [v for v in list(value)[:512]
                                 if isinstance(v, kind)]
                    if isinstance(value, (list, tuple)) else [])
        for name in ("foreground_window", "foreground_app"):
            value = getattr(self, name)
            setattr(self, name, _clean_text(value, 512)
                    if isinstance(value, str) and value else None)

    def is_app_running(self, app_name: str) -> bool:
        """Check if an app is running (exact process identity:
        "chrome" must not match "notchrome.exe")."""
        target = app_name.strip().lower() \
            if isinstance(app_name, str) else ""
        if not target:
            return False
        # A full path names its basename process identity.
        stem = target.replace("\\", "/").rsplit("/", 1)[-1]
        stem = stem.strip().strip('"').removesuffix(".exe")
        # Common process-name aliases for the same application
        # identity (substring matching used to cover these).
        aliases = {"edge": {"edge", "msedge"},
                   "terminal": {"terminal", "windowsterminal", "wt"},
                   "word": {"word", "winword"},
                   "vscode": {"vscode", "code"}}
        # Alias groups are symmetric: "edge" finds msedge
        # and "msedge" finds edge; a full path names its
        # basename process identity.
        stems = {stem}
        for canonical, group in aliases.items():
            if stem == canonical or stem in group:
                stems |= group | {canonical}
        def _stem_of(name):
            base = name.strip().lower().replace(
                "\\", "/").rsplit("/", 1)[-1]
            return base.removesuffix(".exe")
        return any(
            isinstance(app.name, str)
            and _stem_of(app.name) in stems
            for app in self.running_apps
            if isinstance(app, RunningApp))

    def is_window_open(self, title_substring: str) -> bool:
        """Check if a window with the given title is open."""
        target = title_substring.strip().lower() \
            if isinstance(title_substring, str) else ""
        if not target:
            return False
        return any(target in w.title.lower()
                   for w in self.open_windows
                   if isinstance(w, OpenWindow)
                   and isinstance(w.title, str))

    def find_window(self, title_substring: str) -> Optional[OpenWindow]:
        """Find a window: exact title wins; duplicate exact or
        duplicate substring matches are ambiguous, not first."""
        target = title_substring.strip().lower() \
            if isinstance(title_substring, str) else ""
        if not target:
            return None
        exact, partial = [], []
        for w in self.open_windows:
            if not isinstance(w, OpenWindow) \
                    or not isinstance(w.title, str):
                continue
            lowered = w.title.strip().lower()
            if lowered == target:
                exact.append(w)
            elif target in lowered:
                partial.append(w)
        if len(exact) == 1:
            return exact[0]
        if exact:
            return None
        return partial[0] if len(partial) == 1 else None

    @staticmethod
    def _tab_host(url) -> str:
        if not isinstance(url, str):
            return ""
        match = re.match(
            r"(?:[a-z][a-z0-9+.-]*:)?//([^/?#]+)", url.strip(),
            re.IGNORECASE)
        if not match:
            return ""
        host = match.group(1).rsplit("@", 1)[-1].strip().lower()
        if "%" in host:
            # Percent-encoded host bytes are not a host
            # identity: "instagram%2ecom.evil.com" unquoted
            # into extra labels and matched instagram.
            # Real hosts are punycode/IDNA, never %-encoded.
            return ""
        if host.startswith("["):
            end = host.find("]")
            host = host[:end + 1] if end > 0 else ""
        else:
            host = host.split(":")[0]
        try:
            from urllib.parse import unquote
            host = unquote(host)
        except Exception:
            pass
        return host.rstrip(".")

    @staticmethod
    def _target_host(target: str) -> str:
        """Host identity from a scheme-less target spelling:
        ``instagram.com/login``, ``instagram.com:8080``,
        ``user@instagram.com``.  A spaced phrase is a title,
        not a host."""
        if not target or " " in target or "%" in target:
            return ""
        host = target.split("/")[0].split("?")[0] \
            .split("#")[0].rsplit("@", 1)[-1]
        if host.startswith("["):
            end = host.find("]")
            host = host[:end + 1] if end > 0 else ""
        else:
            host = host.split(":")[0]
        return host.rstrip(".")

    def _tab_matches(self, tab, target: str) -> bool:
        """Host identity, not substring: "instagram" matches
        instagram.com, never evil.example/instagram-login or
        notinstagram.com.  A dotted target matches that host or
        a subdomain of it."""
        host = self._tab_host(getattr(tab, "url", ""))
        if not host:
            return False
        if "." in target:
            return host == target or host.endswith("." + target)
        # A bare TLD ("com") is not a site identity.
        return target in host.split(".")[:-1]

    def is_tab_open(self, url_substring: str) -> bool:
        """Check if a tab for the named site/host is open."""
        target = url_substring.strip().lower() \
            if isinstance(url_substring, str) else ""
        # A full URL target names its host, not a substring;
        # a scheme-less host/path or host:port does too.
        target = self._tab_host(target) or self._target_host(target)
        if not target:
            return False
        return any(self._tab_matches(tab, target)
                   for tab in self.browser_tabs
                   if isinstance(tab, BrowserTab))

    def find_tab(self, url_or_title: str) -> Optional[BrowserTab]:
        """Find a tab by host identity or exact title; duplicate
        matches are ambiguous, never first-match."""
        target = url_or_title.strip().lower() \
            if isinstance(url_or_title, str) else ""
        if not target:
            return None
        # A full URL names its host, like is_tab_open.
        host_target = self._tab_host(target) or \
            self._target_host(target)
        matches = [tab for tab in self.browser_tabs
                   if isinstance(tab, BrowserTab) and (
                       self._tab_matches(
                           tab, (host_target or target).rstrip("."))
                       or (isinstance(tab.title, str)
                           and tab.title.strip().lower() == target))]
        return matches[0] if len(matches) == 1 else None

    def get_reusable_state(self, goal_keywords: List[str]) -> Dict[str, bool]:
        """Determine what's already available for a given goal.

        Returns a dict of what can be reused vs needs opening.
        """
        state = {}
        if not isinstance(goal_keywords, (list, tuple)):
            return {}
        for kw in list(goal_keywords)[:64]:
            if not isinstance(kw, str) or not kw.strip() \
                    or len(kw) > 128:
                continue
            state[f"app_{kw}_running"] = self.is_app_running(kw)
            state[f"window_{kw}_open"] = self.is_window_open(kw)
            state[f"tab_{kw}_open"] = self.is_tab_open(kw)
        return state


class EnvironmentObserver:
    """Observes the full machine environment.

    Call snapshot() to get the current EnvironmentState.
    The planner uses this BEFORE deciding actions — observe reality first.

    Usage:
        observer = EnvironmentObserver()
        env = observer.snapshot()

        if env.is_app_running("chrome"):
            # Chrome already open — just switch to it
            if env.is_tab_open("instagram"):
                # Instagram tab exists — switch to it directly
                # Skip: open Chrome, navigate to Instagram
    """

    def __init__(self, browser_session=None) -> None:
        """Initialize with optional browser session for tab info."""
        self._browser_session = browser_session
        self.last_apps_error = ""
        self.last_windows_error = ""
        self.last_tabs_error = ""

    def snapshot(self) -> EnvironmentState:
        """Capture the current environment state."""
        # A clean snapshot must not carry a prior snapshot's
        # errors as if they described this one.
        self.last_apps_error = ""
        self.last_windows_error = ""
        self.last_tabs_error = ""
        env = EnvironmentState(timestamp=time.time())

        # Get running apps
        env.running_apps = self._get_running_apps()

        # Get open windows
        env.open_windows = self._get_open_windows()

        # Determine foreground: duplicate foreground claims
        # are ambiguous identity, never first-match.
        foreground = [w for w in env.open_windows
                      if isinstance(w, OpenWindow)
                      and w.is_foreground is True]
        if len(foreground) == 1:
            env.foreground_window = foreground[0].title
            env.foreground_app = foreground[0].app_name or None
        elif len(foreground) > 1:
            self.last_windows_error = (
                f"foreground window ambiguous: "
                f"{len(foreground)} windows claim foreground")

        env.browser_tabs = self._get_browser_tabs()
        return env

    def _get_browser_tabs(self) -> List[BrowserTab]:
        """Populate browser_tabs from the connected session.

        Sources, in order: session.list_tabs() (CDP controller),
        session.tabs, session._context.pages.  No session /
        unavailable session is unknown (last_tabs_error set),
        never a clean "no tabs open".  URLs are query/fragment
        stripped by BrowserTab cleaning.
        """
        session = self._browser_session
        if session is None:
            self.last_tabs_error = (
                "browser tabs unknown: no browser session")
            return []
        if getattr(session, "available", True) is not True:
            self.last_tabs_error = (
                "browser tabs unknown: session unavailable")
            return []
        rows = None
        try:
            list_tabs = getattr(session, "list_tabs", None)
            if callable(list_tabs):
                rows = list_tabs()
                # Controller records partial/unknown on
                # last_error: [] with an error is unknown.
                err = getattr(session, "last_error", None)
                if isinstance(err, str) and err:
                    self.last_tabs_error = err[:500]
            elif isinstance(getattr(session, "tabs", None),
                            (list, tuple)):
                rows = list(session.tabs)
            else:
                context = getattr(session, "_context", None)
                pages = getattr(context, "pages", None)
                if isinstance(pages, (list, tuple)):
                    active = getattr(session, "_page", None)
                    rows = [{"url": getattr(pg, "url", ""),
                             "title": "",
                             "active": pg is active}
                            for pg in list(pages)[:100]]
            if rows is None:
                self.last_tabs_error = (
                    "browser tabs unknown: session exposes "
                    "no tab list")
                return []
            if not isinstance(rows, (list, tuple)):
                self.last_tabs_error = (
                    "browser tabs unknown: tab list is "
                    f"{type(rows).__name__}, not list")
                return []
            if len(rows) > 100:
                self.last_tabs_error = (
                    "browser tabs truncated at 100")
            tabs = []
            for row in list(rows)[:100]:
                if isinstance(row, dict):
                    url, title = row.get("url"), row.get("title")
                    active = row.get("active") is True
                    if row.get("url_error") or row.get(
                            "title_error"):
                        self.last_tabs_error = (
                            self.last_tabs_error or
                            "browser tabs partial: a tab "
                            "url/title was unreadable")
                else:
                    url = getattr(row, "url", None)
                    title = getattr(row, "title", None)
                    active = getattr(row, "active", None) is True
                if not isinstance(url, str) or not url:
                    self.last_tabs_error = (
                        self.last_tabs_error or
                        "browser tabs partial: a tab url "
                        "was unreadable")
                    continue
                tabs.append(BrowserTab(
                    url=url,
                    title=title if isinstance(title, str) else "",
                    active=active))
            return tabs
        except Exception as exc:
            self.last_tabs_error = (
                f"browser tabs unknown: {type(exc).__name__}")
            return []

    def _get_running_apps(self) -> List[RunningApp]:
        """Get list of running user applications."""
        if _load_optional("psutil") is None:
            self.last_apps_error = "psutil unavailable; apps unknown"
            return []

        apps = []
        seen = set()
        examined = 0
        try:
            for proc in psutil.process_iter(['name', 'pid']):
                examined += 1
                if examined > 20000:
                    self.last_apps_error = (
                        "running apps partial: enumeration "
                        "truncated")
                    break
                try:
                    name = proc.info['name'] or ""
                    if not name or name in seen:
                        continue
                    # Filter to user-facing apps (skip system processes)
                    if self._is_user_app(name):
                        seen.add(name)
                        if len(apps) >= 512:
                            self.last_apps_error = (
                                "running apps truncated at 512")
                            break
                        apps.append(RunningApp(
                            name=name,
                            pid=proc.info['pid'],
                        ))
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    # An unreadable process row is a partial
                    # inventory, never verified-absent.
                    self.last_apps_error = (
                        "running apps partial: unreadable "
                        "process row(s)")
                    continue
        except Exception as exc:
            self.last_apps_error = type(exc).__name__
        return apps

    def _get_open_windows(self) -> List[OpenWindow]:
        """Get all open windows with titles."""
        if _load_optional("pyautogui") is None:
            self.last_windows_error = "pyautogui unavailable; windows unknown"
            return []

        windows = []
        examined = 0
        try:
            for win in pyautogui.getAllWindows():
                examined += 1
                if examined > 20000:
                    self.last_windows_error = (
                        "open windows partial: enumeration "
                        "truncated")
                    break
                title = getattr(win, "title", None)
                if not isinstance(title, str):
                    self.last_windows_error = (
                        "open windows partial: malformed title row")
                    continue
                if title and len(title.strip()) > 0:
                    if len(windows) >= 512:
                        self.last_windows_error = (
                            "open windows truncated at 512")
                        break
                    windows.append(OpenWindow(
                        title=title,
                        # Corrupt minimized flag is not
                        # "usable window": fail closed.
                        is_minimized=(win.isMinimized is not False) if hasattr(win, 'isMinimized') else False,
                        is_foreground=(win.isActive is True) if hasattr(win, 'isActive') else False,
                    ))
        except Exception as exc:
            self.last_windows_error = type(exc).__name__
        return windows

    def _is_user_app(self, name: str) -> bool:
        """Filter to user-facing applications."""
        user_apps = {
            "chrome.exe", "firefox.exe", "msedge.exe",
            "brave.exe", "rustyfiles.exe",
            "notepad.exe", "code.exe", "explorer.exe",
            "spotify.exe", "discord.exe", "slack.exe",
            "winword.exe", "excel.exe", "powerpnt.exe",
            "windowsterminal.exe", "wt.exe", "cmd.exe",
            "python.exe", "calc.exe", "mspaint.exe",
            "outlook.exe", "teams.exe",
        }
        return isinstance(name, str) and name.lower() in user_apps
