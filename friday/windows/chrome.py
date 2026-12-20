"""Chrome bridges: real profile first, dedicated only if explicit.

Real profile via Chrome auto-connect (chrome://inspect ->
remote debugging -> Allow; DevToolsActivePort in the real User
Data dir): JARVIS works in the user's actual primary/selected
profile, tabs and logins. Never copy the profile, never extract
cookies, never Chromium. The dedicated JARVIS profile is an
explicit, labelled fallback only.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from friday.windows.uia import SurfaceUnavailable

logger = logging.getLogger(__name__)
AUTO_CONNECT_URL = "chrome://inspect/#remote-debugging"


@dataclass
class ChromeSession:
    mode: str               # real_profile | dedicated_profile
    tab_group: str = "Jarvis"
    connected: bool = False
    detail: str = ""
    profile_label: str = ""
    is_dedicated_fallback: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "tab_group": self.tab_group,
            "connected": self.connected,
            "detail": self.detail,
            "profile_label": self.profile_label,
            "is_dedicated_fallback": self.is_dedicated_fallback,
            "never_chromium": True,
        }


class ChromeBridge:
    def __init__(self, profile_dir: Optional[Path] = None,
                 connector: Optional[Callable[[str], ChromeSession]]
                 = None,
                 settings: Optional[Dict[str, Any]] = None,
                 user_data_dir: Optional[str] = None):
        self.profile_dir = profile_dir
        self._connector = connector
        self.settings = settings
        self.user_data_dir = user_data_dir
        self.session: Optional[ChromeSession] = None
        self.surface = None

    def _selection(self):
        from friday.actions.chrome_profiles import (
            ChromeProfileError, selection_from_settings)
        try:
            return selection_from_settings(
                self.settings, user_data_dir=self.user_data_dir)
        except ChromeProfileError as exc:
            raise SurfaceUnavailable(str(exc)) from exc

    def connect_real_profile(self, *, user_present: bool = True
                             ) -> ChromeSession:
        """Interactive: user clicks Allow once in real Chrome."""
        selection = self._selection()
        if selection.is_dedicated_fallback:
            raise SurfaceUnavailable(
                "Settings currently choose the dedicated JARVIS "
                "fallback, not your real profile; switch to your "
                "primary profile in Settings first.")
        if not user_present:
            raise SurfaceUnavailable(
                "real-profile auto-connect needs the user to click "
                f"Allow at {AUTO_CONNECT_URL}; JARVIS will not "
                "silently substitute the dedicated profile for "
                "unattended work")
        if self._connector is not None:
            session = self._connector("real_profile")
            if session.mode != "real_profile" or \
                    session.is_dedicated_fallback or \
                    not session.connected:
                # A connector handing back the dedicated fallback
                # must never be relabelled as the real profile.
                raise SurfaceUnavailable(
                    "connector did not return a connected real-"
                    f"profile session (mode={session.mode!r}); "
                    "refusing to mislabel it")
            self.session = session
            if not self.session.profile_label:
                self.session.profile_label = selection.label
            return self.session
        import os
        from friday.human.surfaces import BrowserSurface
        endpoint = os.getenv("JARVIS_CDP_ENDPOINT", "")
        if endpoint:
            # An env endpoint is only the selected real profile if
            # it is the DevToolsActivePort Chrome wrote into that
            # profile's User Data dir. Anything else could be a
            # different profile (or the dedicated fallback) wearing
            # the primary profile's label.
            from friday.actions.chrome_profiles import \
                devtools_active_port
            from urllib.parse import urlparse
            auto = devtools_active_port(
                self.user_data_dir or selection.user_data_dir)
            want_port = auto["port"] if auto else None
            got_port = urlparse(endpoint).port
            if want_port is None or got_port != want_port:
                raise SurfaceUnavailable(
                    "JARVIS_CDP_ENDPOINT does not match the "
                    f"auto-connect endpoint of {selection.label}; "
                    "refusing to attach to an unverified Chrome "
                    "profile. Allow remote debugging at "
                    f"{AUTO_CONNECT_URL} in your real Chrome.")
        try:
            if endpoint:
                surface = BrowserSurface.connect_cdp(
                    endpoint, profile_label=selection.label)
            else:
                surface = BrowserSurface.connect_autoconnect(
                    selection=selection,
                    user_data_dir=self.user_data_dir)
        except Exception as exc:
            raise SurfaceUnavailable(
                f"real Chrome auto-connect unavailable for "
                f"{selection.label}: {exc}; open "
                f"{AUTO_CONNECT_URL} in your real Chrome and "
                "click Allow") from exc
        self.surface = surface
        self.session = ChromeSession(
            "real_profile", connected=True,
            detail=f"auto-connected to {selection.label}",
            profile_label=selection.label)
        logger.info("Chrome session: %s", selection.label)
        return self.session

    def connect_dedicated_profile(
            self, *, explicit_fallback: bool = False
            ) -> ChromeSession:
        from friday.actions.chrome_profiles import DEDICATED_LABEL
        if not explicit_fallback:
            raise SurfaceUnavailable(
                f"{DEDICATED_LABEL} is explicit-fallback only; "
                "choose it in Settings or say 'use the dedicated "
                "JARVIS Chrome profile'")
        if self.profile_dir is None:
            raise ValueError(
                "dedicated profile dir lives in JARVIS profile folder")
        logger.warning("Chrome session: %s (explicit fallback)",
                       DEDICATED_LABEL)
        if self._connector is not None:
            session = self._connector("dedicated_profile")
            if session.mode != "dedicated_profile" or \
                    not session.connected:
                raise SurfaceUnavailable(
                    "connector did not return a connected "
                    "dedicated-profile session "
                    f"(mode={session.mode!r})")
            self.session = session
            self.session.profile_label = DEDICATED_LABEL
            self.session.is_dedicated_fallback = True
            return self.session
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        import subprocess
        from friday.actions.chrome_profiles import (
            find_chrome_executable)
        from friday.human.lanes import dedicated_chrome_command
        from friday.human.surfaces import BrowserSurface
        chrome = find_chrome_executable()
        if not chrome:
            raise SurfaceUnavailable(
                "Google Chrome was not found; JARVIS only uses "
                "real Chrome (never Chromium). Install Chrome or "
                "set JARVIS_CHROME_EXE.")
        plan = dedicated_chrome_command(
            chrome, self.profile_dir, explicit_fallback=True)
        if plan.get("status") != "ok":
            raise SurfaceUnavailable(plan.get("detail", "refused"))
        from friday.actions.chrome_launcher import cdp_reachable
        from friday.actions.chrome_profiles import \
            devtools_active_port
        ded_auto = devtools_active_port(
            str(self.profile_dir / "chrome-jarvis"))
        if cdp_reachable(9333) and not (
                ded_auto and ded_auto["port"] == 9333):
            raise SurfaceUnavailable(
                "Port 9333 already serves a Chrome whose profile "
                "cannot be verified as the dedicated fallback; "
                "refusing to mislabel it. Close it or free the "
                "port.")
        if cdp_reachable(9333):
            # Already a verified dedicated Chrome: connect to it.
            # Launching another process would race for the port
            # and orphan whichever loses.
            self.surface = BrowserSurface.connect_cdp(
                "http://127.0.0.1:9333",
                profile_label=DEDICATED_LABEL,
                is_dedicated_fallback=True)
            self.session = ChromeSession(
                "dedicated_profile", connected=True,
                detail=f"{DEDICATED_LABEL} via CDP (already "
                       "running, not relaunched)",
                profile_label=DEDICATED_LABEL,
                is_dedicated_fallback=True)
            return self.session
        proc = subprocess.Popen(plan["args"])  # noqa: S603 list argv
        self._chrome_proc = proc
        import time as _time
        last = None
        for _ in range(50):
            if proc.poll() is not None:
                raise SurfaceUnavailable(
                    f"{DEDICATED_LABEL} Chrome exited immediately "
                    f"(code {proc.returncode}); CDP never came up")
            try:
                self.surface = BrowserSurface.connect_cdp(
                    "http://127.0.0.1:9333",
                    profile_label=DEDICATED_LABEL,
                    is_dedicated_fallback=True)
                break
            except Exception as exc:  # Chrome still starting
                last = exc
                _time.sleep(0.2)
        else:
            proc.terminate()   # never orphan a half-launched Chrome
            raise SurfaceUnavailable(
                f"{DEDICATED_LABEL} launched (pid {proc.pid}) but "
                f"CDP never came up: {last}")
        self.session = ChromeSession(
            "dedicated_profile", connected=True,
            detail=f"{DEDICATED_LABEL} via CDP",
            profile_label=DEDICATED_LABEL,
            is_dedicated_fallback=True)
        return self.session

    @staticmethod
    def gmail_url(query: str = "") -> str:
        # Mail is a website in Chrome. There is no mail connector.
        if query:
            from urllib.parse import quote
            return ("https://mail.google.com/mail/u/0/#search/"
                    f"{quote(query, safe='')}")
        return "https://mail.google.com"
