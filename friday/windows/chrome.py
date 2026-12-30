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
from friday.exc_note import exc_note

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
        from friday.secrets_text import redact as _redact
        def _t(value, limit=500):
            return _redact(value)[:limit] \
                if isinstance(value, str) else ""
        # Corrupt mode is unknown, never a connected session
        # wearing a never-Chromium claim it did not earn.
        mode = self.mode if self.mode in (
            "real_profile", "dedicated_profile") else "unknown"
        return {
            "mode": mode,
            "tab_group": _t(self.tab_group, 80),
            "connected": self.connected is True
            and mode != "unknown",
            "detail": _t(self.detail),
            "profile_label": _t(self.profile_label, 200),
            "is_dedicated_fallback":
                self.is_dedicated_fallback is True
                and mode == "dedicated_profile",
            "never_chromium": mode != "unknown",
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
            raise SurfaceUnavailable(exc_note(exc)) from exc

    def connect_real_profile(self, *, user_present: bool = True
                             ) -> ChromeSession:
        """Interactive: user clicks Allow once in real Chrome."""
        selection = self._selection()
        if selection.is_dedicated_fallback:
            raise SurfaceUnavailable(
                "Settings currently choose the dedicated JARVIS "
                "fallback, not your real profile; switch to your "
                "primary profile in Settings first.")
        if user_present is not True:
            raise SurfaceUnavailable(
                "real-profile auto-connect needs the user to click "
                f"Allow at {AUTO_CONNECT_URL}; JARVIS will not "
                "silently substitute the dedicated profile for "
                "unattended work")
        if self._connector is not None:
            session = self._connector("real_profile")
            if getattr(session, "mode", None) != "real_profile" or \
                    getattr(session, "is_dedicated_fallback", None) \
                    is not False or \
                    getattr(session, "connected", None) is not True:
                # A connector handing back the dedicated fallback
                # must never be relabelled as the real profile.
                raise SurfaceUnavailable(
                    "connector did not return a connected real-"
                    f"profile session (mode={getattr(session, 'mode', None)!r}); "
                    "refusing to mislabel it")
            self.session = session
            if not isinstance(self.session.profile_label, str) \
                    or not self.session.profile_label:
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
            # Exact loopback endpoint only: a matching port on a
            # remote host / with userinfo is a different browser
            # wearing the real profile's label.
            try:
                parsed = urlparse(endpoint)
                got_port = parsed.port
            except ValueError:
                parsed, got_port = None, None
            if parsed is None or parsed.scheme != "http" or \
                    (parsed.hostname or "") not in ("127.0.0.1", "::1") \
                    or "@" in parsed.netloc or \
                    parsed.path not in ("", "/") or parsed.query or \
                    parsed.fragment or want_port is None or \
                    got_port != want_port:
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
                f"{selection.label}: {exc_note(exc)}; open "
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
        if explicit_fallback is not True:
            raise SurfaceUnavailable(
                f"{DEDICATED_LABEL} is explicit-fallback only; "
                "choose it in Settings or say 'use the dedicated "
                "JARVIS Chrome profile'")
        if self.profile_dir is None:
            raise ValueError(
                "dedicated profile dir lives in JARVIS profile folder")
        if not isinstance(self.profile_dir, Path):
            raise ValueError("dedicated profile dir must be a path")
        if self.profile_dir.is_symlink():
            raise SurfaceUnavailable(
                "dedicated Chrome profile parent is a symlink; "
                "refusing to mislabel its target")
        _dedicated = self.profile_dir / "chrome-jarvis"
        if _dedicated.is_symlink():
            # A symlinked dedicated dir could be the real
            # profile wearing the fallback label.
            raise SurfaceUnavailable(
                "dedicated Chrome profile dir is a symlink; "
                "refusing to mislabel its target")
        logger.warning("Chrome session: %s (explicit fallback)",
                       DEDICATED_LABEL)
        if self._connector is not None:
            session = self._connector("dedicated_profile")
            if getattr(session, "mode", None) != "dedicated_profile" or \
                    getattr(session, "connected", None) is not True:
                raise SurfaceUnavailable(
                    "connector did not return a connected "
                    "dedicated-profile session "
                    f"(mode={getattr(session, 'mode', None)!r})")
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
        if not isinstance(plan, dict) or plan.get("status") != "ok":
            detail = plan.get("detail") if isinstance(plan, dict) \
                else None
            raise SurfaceUnavailable(
                detail[:300] if isinstance(detail, str)
                and detail else "refused")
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
        from friday.bounded_subprocess import (
            GUI_ENV_KEEP, is_absolute_executable_path,
            scrubbed_env)
        _args = plan.get("args")
        if not isinstance(_args, (list, tuple)) or not _args \
                or not is_absolute_executable_path(_args[0]):
            # A bare/relative chrome.exe resolves through cwd
            # first on Windows; never launch a planted binary
            # wearing the dedicated-profile label.
            raise SurfaceUnavailable(
                "dedicated Chrome launch plan has no absolute "
                "Chrome executable path; refusing to launch")
        proc = subprocess.Popen(  # noqa: S603 list argv
            list(_args), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=scrubbed_env(extra_keep=GUI_ENV_KEEP))
        self._chrome_proc = proc
        # Bounded poll (dom15): same 50 attempts / 0.2s interval
        # / 9.8s worst case as the hand loop it replaces; the
        # attempt cap in the check keeps the count exact even
        # if float deadline arithmetic would add a sample.
        from friday.polling import poll_until

        state = {"attempts": 0, "connected": False,
                 "exited": False, "last": None}

        def _check():
            if proc.poll() is not None:
                state["exited"] = True
                return True, None
            state["attempts"] += 1
            try:
                self.surface = BrowserSurface.connect_cdp(
                    "http://127.0.0.1:9333",
                    profile_label=DEDICATED_LABEL,
                    is_dedicated_fallback=True)
            except Exception as exc:  # Chrome still starting
                state["last"] = exc
                return state["attempts"] >= 50, None
            state["connected"] = True
            return True, None

        poll_until(_check, timeout_s=9.8, interval_s=0.2)
        if state["exited"]:
            raise SurfaceUnavailable(
                f"{DEDICATED_LABEL} Chrome exited immediately "
                f"(code {proc.returncode}); CDP never came up")
        if not state["connected"]:
            try:
                proc.terminate()   # never orphan a half-launched Chrome
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            last = state["last"]
            raise SurfaceUnavailable(
                f"{DEDICATED_LABEL} launched (pid {proc.pid}) but "
                f"CDP never came up: "
                f"{exc_note(last) if last is not None else 'unknown'}")
        self.session = ChromeSession(
            "dedicated_profile", connected=True,
            detail=f"{DEDICATED_LABEL} via CDP",
            profile_label=DEDICATED_LABEL,
            is_dedicated_fallback=True)
        return self.session

    @staticmethod
    def gmail_url(query: str = "") -> str:
        # Mail is a website in Chrome. There is no mail connector.
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        if len(query) > 2000:
            raise ValueError(
                "gmail search query too long; refusing a "
                "truncated search")
        if query:
            from urllib.parse import quote
            return ("https://mail.google.com/mail/u/0/#search/"
                    f"{quote(query, safe='')}")
        return "https://mail.google.com"
