"""Chrome bridges: real profile first, dedicated profile unattended.

Real profile via Chrome auto-connect (chrome://inspect ->
remote debugging -> Allow): JARVIS works in the user's actual
tabs/logins like a human. Never copy the profile, never extract
cookies. Dedicated JARVIS profile for scheduled/unattended work.
Agent tab group keeps JARVIS tabs visibly separate.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from friday.windows.uia import SurfaceUnavailable

AUTO_CONNECT_URL = "chrome://inspect/#remote-debugging"


@dataclass
class ChromeSession:
    mode: str               # real_profile | dedicated_profile
    tab_group: str = "Jarvis"
    connected: bool = False
    detail: str = ""


class ChromeBridge:
    def __init__(self, profile_dir: Optional[Path] = None,
                 connector: Optional[Callable[[str], ChromeSession]]
                 = None):
        self.profile_dir = profile_dir
        self._connector = connector
        self.session: Optional[ChromeSession] = None

    def connect_real_profile(self, *, user_present: bool = True
                             ) -> ChromeSession:
        """Interactive: user clicks Allow once in Chrome."""
        if not user_present:
            raise SurfaceUnavailable(
                "real-profile auto-connect needs the user to click "
                f"Allow at {AUTO_CONNECT_URL}; use dedicated "
                "profile for unattended work")
        if self._connector is not None:
            self.session = self._connector("real_profile")
            return self.session
        # Real lane: CDP to real Chrome (auto-connect endpoint or
        # Playwright 1.66 extension relay endpoint in env).
        import os
        from friday.human.surfaces import BrowserSurface
        endpoint = os.getenv("JARVIS_CDP_ENDPOINT",
                             "http://127.0.0.1:9333")
        try:
            surface = BrowserSurface.connect_cdp(endpoint)
        except Exception as exc:
            raise SurfaceUnavailable(
                f"real Chrome CDP at {endpoint} unavailable: {exc}; "
                f"open {AUTO_CONNECT_URL} and click Allow, or enable "
                "the Playwright 1.66 extension lane") from exc
        self.surface = surface
        self.session = ChromeSession(
            "real_profile", connected=True,
            detail=f"CDP attached at {endpoint}")
        return self.session

    def connect_dedicated_profile(self) -> ChromeSession:
        if self.profile_dir is None:
            raise ValueError(
                "dedicated profile dir lives in JARVIS profile folder")
        if self._connector is not None:
            self.session = self._connector("dedicated_profile")
            return self.session
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        import os, shutil, subprocess
        from friday.human.lanes import dedicated_chrome_command
        from friday.human.surfaces import BrowserSurface
        chrome = (os.getenv("JARVIS_CHROME_EXE")
                  or shutil.which("chrome")
                  or shutil.which("google-chrome"))
        if not chrome:
            raise SurfaceUnavailable(
                "Chrome executable not found; set JARVIS_CHROME_EXE")
        plan = dedicated_chrome_command(chrome, self.profile_dir)
        if plan.get("status") != "ok":
            raise SurfaceUnavailable(plan.get("detail", "refused"))
        proc = subprocess.Popen(plan["args"])  # noqa: S603 list argv
        self._chrome_proc = proc
        import time as _time
        last = None
        for _ in range(50):
            try:
                self.surface = BrowserSurface.connect_cdp(
                    "http://127.0.0.1:9333")
                break
            except Exception as exc:  # Chrome still starting
                last = exc
                _time.sleep(0.2)
        else:
            raise SurfaceUnavailable(
                f"dedicated Chrome launched (pid {proc.pid}) but "
                f"CDP never came up: {last}")
        self.session = ChromeSession(
            "dedicated_profile", connected=True,
            detail="dedicated JARVIS Chrome profile via CDP")
        return self.session

    @staticmethod
    def gmail_url(query: str = "") -> str:
        # Mail is a website in Chrome. There is no mail connector.
        if query:
            from urllib.parse import quote
            return f"https://mail.google.com/mail/u/0/#search/{quote(query)}"
        return "https://mail.google.com"
