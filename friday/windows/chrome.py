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
        raise SurfaceUnavailable(
            "CDP auto-connect binds on PC (Playwright/CDP client); "
            f"open {AUTO_CONNECT_URL} and click Allow")

    def connect_dedicated_profile(self) -> ChromeSession:
        if self.profile_dir is None:
            raise ValueError(
                "dedicated profile dir lives in JARVIS profile folder")
        if self._connector is not None:
            self.session = self._connector("dedicated_profile")
            return self.session
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        raise SurfaceUnavailable(
            "dedicated profile dir ready; Playwright persistent "
            "context binds on PC")

    @staticmethod
    def gmail_url(query: str = "") -> str:
        # Mail is a website in Chrome. There is no mail connector.
        if query:
            from urllib.parse import quote
            return f"https://mail.google.com/mail/u/0/#search/{quote(query)}"
        return "https://mail.google.com"
