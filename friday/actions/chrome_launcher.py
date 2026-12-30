"""Chrome launcher — real Google Chrome, real profile, never Chromium.

Order of preference:
  1. Auto-connect to the already-running real Chrome
     (DevToolsActivePort from chrome://inspect remote debugging).
  2. Attach to a verified real-Chrome CDP endpoint on the port.
  3. Launch the installed real Chrome with the selected/primary
     profile directory.
  4. The dedicated JARVIS profile ONLY when the caller passes an
     explicit fallback opt-in; it is labelled in the result and logs.

If none of that is possible the result is an honest refusal. This
module never launches Playwright's bundled Chromium and never
silently substitutes a clean profile for the user's real one.
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from functools import wraps
from typing import Any, Dict, Optional

from friday.actions.chrome_profiles import (
    DEDICATED_LABEL,
    ChromeProfileError,
    ChromeProfileSelection,
    default_user_data_dir,
    devtools_active_port,
    discover_profiles,
    find_chrome_executable,
    is_real_chrome_executable,
    primary_profile,
    real_chrome_launch_args,
    resolve_profile,
    verify_cdp_is_real_chrome,
)
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


def allocate_ephemeral_port() -> int:
    """A free loopback port for a Chrome JARVIS launches itself.

    CDP has no authentication, so a fixed well-known port (9222)
    is a predictable target for any local process and can be
    pre-bound by a fake endpoint. An ephemeral port does not
    make CDP authenticated -- loopback bind and the absence of
    --remote-allow-origins remain the posture -- but nothing
    outside this process needs to know the port in advance.
    The small bind race is closed by verify-after-launch: a
    squatter that wins the race fails provenance/brand checks
    and the launch is refused, never attached blindly.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def cdp_reachable(port: int, host: str = "127.0.0.1",
                  timeout: float = 1.5) -> bool:
    """Return True if something accepts TCP connections on the port.

    Reachable is not enough: callers must also verify the endpoint
    is real Chrome (verify_cdp_is_real_chrome) before attaching.
    Loopback only, valid port, finite clamped timeout: this probe
    must never become a general SSRF/port-scan primitive or hang.
    """
    if isinstance(port, bool) or not isinstance(port, int) \
            or not (1 <= port <= 65535):
        return False
    if host not in ("127.0.0.1", "::1"):
        return False
    if isinstance(timeout, bool):
        return False
    try:
        timeout = float(timeout)
    except (TypeError, ValueError, OverflowError):
        return False
    if timeout != timeout or timeout in (float("inf"), float("-inf")) \
            or timeout <= 0:
        return False
    timeout = min(timeout, 10.0)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (OSError, ValueError, OverflowError):
        return False


def _default_user_data_dir() -> Optional[str]:
    return default_user_data_dir()


# Typed diagnostic for the last chrome_running_without_debug
# probe failure ("" = probe succeeded; unknown != not running).
last_chrome_probe_error = ""


def _find_chrome_exe() -> Optional[str]:
    """Real Google Chrome executable on this OS, or None."""
    return find_chrome_executable()


def chrome_running_without_debug(port: Optional[int] = None) -> bool:
    """True if Chrome processes exist but the CDP port is not reachable.

    This is the #1 real-world failure: Chrome is already open on the
    user's profile, so launching chrome --remote-debugging-port just
    forwards to the existing instance and the flag is ignored
    (profile dir is locked). Auto-connect or desktop control of the
    visible real Chrome is the answer, not a silent profile swap.
    """
    global last_chrome_probe_error
    if port is not None and cdp_reachable(port):
        last_chrome_probe_error = ""
        return False
    try:
        from friday.bounded_subprocess import run_bounded
        if sys.platform == "win32":
            out = run_bounded(
                ["tasklist.exe", "/FI", "IMAGENAME eq chrome.exe"],
                timeout_s=5, max_stdout_chars=262144,
                max_stderr_chars=65536, eof_grace_s=0.1)
            if out.timed_out:
                last_chrome_probe_error = "tasklist timed out"
                return False
            if out.returncode != 0:
                # tasklist itself failed: unknown, not "not running".
                last_chrome_probe_error = \
                    f"tasklist exited {out.returncode}"
                return False
            last_chrome_probe_error = ""
            return "chrome.exe" in (out.stdout or "").lower()
        pattern = "Google Chrome" if sys.platform == "darwin" \
            else "google-chrome"
        out = run_bounded(
            ["pgrep", "-f", pattern],
            timeout_s=5, max_stdout_chars=262144,
            max_stderr_chars=65536, eof_grace_s=0.1)
        if out.timed_out:
            last_chrome_probe_error = "pgrep timed out"
            return False
        if out.returncode not in (0, 1):
            # pgrep 1 = no match (known); anything else is unknown.
            last_chrome_probe_error = f"pgrep exited {out.returncode}"
            return False
        last_chrome_probe_error = ""
        return out.returncode == 0 and bool((out.stdout or "").strip())
    except Exception as exc:
        # Unknown is not "not running": callers that would
        # launch a second Chrome must check the diagnostic.
        last_chrome_probe_error = type(exc).__name__
        return False


def _debug_profile_dir() -> str:
    """User-data dir for the dedicated JARVIS fallback profile."""
    base = os.environ.get("JARVIS_CHROME_DEDICATED_PROFILE") or \
        os.environ.get("FRIDAY_CHROME_DEBUG_PROFILE")
    if base:
        return base
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(local, "friday_chrome_debug")


@dataclass
class LaunchResult:
    """Outcome of making a real-Chrome CDP session available."""

    ok: bool
    already_running: bool = False
    launched: bool = False
    port: int = 0          # 0 = no endpoint (refused before launch)
    chrome_path: str = ""
    user_data_dir: str = ""
    used_dedicated_profile: bool = False
    error: str = ""
    profile_label: str = ""
    profile_mode: str = "primary"
    detail: str = ""
    autoconnect: bool = False

    def __post_init__(self) -> None:
        for f in ("ok", "already_running", "launched",
                  "used_dedicated_profile", "autoconnect"):
            setattr(self, f, getattr(self, f) is True)
        if isinstance(self.port, bool) or not isinstance(
                self.port, int) or not (0 <= self.port <= 65535):
            self.port = 0
        for f in ("chrome_path", "user_data_dir", "profile_mode"):
            v = getattr(self, f)
            setattr(self, f, v[:2000] if isinstance(v, str) else "")
        for f in ("error", "profile_label", "detail"):
            v = getattr(self, f)
            if isinstance(v, str) and v:
                from friday.browser_unknown import _bounded_note
                setattr(self, f, _bounded_note(v, 2000))
            else:
                setattr(self, f, "")
        if self.ok and self.error:
            # Explicit failure beside ok is not a clean launch.
            self.ok = False
        if self.ok and self.port == 0:
            # ok with no endpoint is fabricated success: there
            # is nothing for the caller to attach to.
            self.ok = False
            self.error = self.error or "no CDP endpoint"
        if self.ok and self.launched and self.already_running:
            self.ok = False
            self.error = self.error or "contradictory launch state"
        if self.ok and self.used_dedicated_profile and \
                self.profile_mode != "dedicated_fallback":
            # Dedicated profile labelled as the real one.
            self.ok = False
            self.error = self.error or "dedicated profile mislabelled"

    @property
    def is_dedicated_fallback(self) -> bool:
        return self.used_dedicated_profile is True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "already_running": self.already_running,
            "launched": self.launched,
            "port": self.port,
            "chrome_path": self.chrome_path,
            "user_data_dir": self.user_data_dir,
            "used_dedicated_profile": self.used_dedicated_profile,
            "is_dedicated_fallback": self.used_dedicated_profile,
            "profile_label": self.profile_label or (
                DEDICATED_LABEL if self.used_dedicated_profile
                else "Real Chrome profile"),
            "profile_mode": self.profile_mode,
            "autoconnect": self.autoconnect,
            "detail": self.detail,
            "error": self.error,
            "never_chromium": True,
        }


def _selection_for(user_data_dir: Optional[str],
                   profile_directory: Optional[str],
                   selection: Optional[ChromeProfileSelection]
                   ) -> ChromeProfileSelection:
    if selection is not None:
        return selection
    udd = user_data_dir or _default_user_data_dir()
    profiles = discover_profiles(udd) if udd else []
    if profile_directory:
        profile = resolve_profile(profile_directory, profiles=profiles)
        if profile is None:
            raise ChromeProfileError(
                f"Chrome profile {profile_directory!r} was not "
                "found in your real Chrome. Refusing to substitute "
                "another profile or Chromium; select a profile in "
                "Settings or use your primary profile.")
        mode = "primary" if profile.is_primary else "selected"
        return ChromeProfileSelection(mode=mode, profile=profile,
                                      user_data_dir=udd)
    return ChromeProfileSelection(
        mode="primary", profile=primary_profile(profiles=profiles),
        user_data_dir=udd)


def _ensure_chrome_debug_impl(
    port: Optional[int] = None,
    user_data_dir: Optional[str] = None,
    profile_directory: Optional[str] = None,
    wait_seconds: float = 20.0,
    allow_dedicated_profile: bool = False,
    login_clone: bool = False,
    force_dedicated: bool = False,
    *,
    selection: Optional[ChromeProfileSelection] = None,
    explicit_dedicated_fallback: bool = False,
    verify_fn=None,
    trust_existing_cdp: bool = False,
) -> LaunchResult:
    """Ensure real Chrome is reachable over CDP. Never raises.

    ``port=None`` (the default) means: attach to the running
    real Chrome via auto-connect when available, otherwise
    launch on an ephemeral loopback port. An explicit port is
    honoured for callers that deliberately manage one (scripts,
    CHROME_REMOTE_DEBUG_PORT), with the same provenance rules.

    Dedicated-profile use requires an explicit opt-in:
    ``force_dedicated=True`` (a script/user explicitly asking for
    the dedicated profile), ``allow_dedicated_profile=True`` or
    ``explicit_dedicated_fallback=True``. The default is refusal
    with a clear reason, never a silent swap.
    """
    # Strict opt-ins: only True counts ("false"/1 never consent
    # to the dedicated profile or to trusting an endpoint).
    force_dedicated = force_dedicated is True
    allow_dedicated_profile = allow_dedicated_profile is True
    explicit_dedicated_fallback = explicit_dedicated_fallback is True
    login_clone = login_clone is True
    trust_existing_cdp = trust_existing_cdp is True
    if port is not None and (isinstance(port, bool)
                             or not isinstance(port, int)
                             or not (1024 <= port <= 65535)):
        return LaunchResult(
            ok=False, error="debugging port must be an integer "
                            "1024-65535; refusing.")
    _verify_raw = verify_fn or verify_cdp_is_real_chrome

    def verify(endpoint):
        result = _verify_raw(endpoint)
        # Only an explicit is_real_chrome:True verdict with no
        # contradictory failure authorises attach: True/{}/ok-
        # only/"false" are unknown identity, never proof.
        if not (isinstance(result, dict)
                and result.get("is_real_chrome") is True
                and ("ok" not in result
                     or result.get("ok") is True)
                and ("success" not in result
                     or result.get("success") is True)
                and ("never_chromium" not in result
                     or result.get("never_chromium") is True)
                and ("truncated" not in result
                     or result.get("truncated") is False)
                and result.get("error") in (None, "")
                and not result.get("errors")
                and result.get("failed") in (None, False)
                and result.get("error_code") in (None, 0, "0", "")
                and not (isinstance(result.get("status"), str)
                         and result["status"].strip().lower() in (
                             "failed", "failure", "error",
                             "unknown", "partial", "refused",
                             "blocked"))):
            raise ChromeProfileError(
                "CDP endpoint verification refused the endpoint; "
                "not attaching.")
        return result
    explicit_dedicated = bool(
        force_dedicated or allow_dedicated_profile
        or explicit_dedicated_fallback
        or (selection is not None
            and selection.is_dedicated_fallback
            and selection.explicit_fallback is True))
    if selection is not None and selection.is_dedicated_fallback \
            and not explicit_dedicated:
        return LaunchResult(
            ok=False, port=port, profile_label=DEDICATED_LABEL,
            profile_mode="dedicated_fallback",
            error=f"{DEDICATED_LABEL} requires explicit opt-in; "
                  "refusing.")

    def _dedicated_dir_ok():
        """Dedicated dir must not be/inside the real User Data
        dir (env/symlink mislabel), on every route."""
        from friday.actions.chrome_profiles import (
            ChromeProfileSelection as _Sel,
            _validate_dedicated_udd)
        real_udd = None
        if selection is not None:
            real_udd = getattr(selection, "user_data_dir", None)
        real_udd = real_udd or user_data_dir or \
            _default_user_data_dir()
        try:
            _validate_dedicated_udd(
                _debug_profile_dir(),
                _Sel(mode="dedicated_fallback",
                     explicit_fallback=True,
                     user_data_dir=real_udd))
            return True
        except Exception:
            return False

    # Resolve the real profile first (unless dedicated was explicit).
    real_selection: Optional[ChromeProfileSelection] = None
    if not (force_dedicated and not login_clone):
        try:
            real_selection = _selection_for(
                user_data_dir, profile_directory, selection)
        except ChromeProfileError as exc:
            return LaunchResult(ok=False, port=port, error=exc_note(exc))
        if real_selection.is_dedicated_fallback:
            real_selection = None

    # 1. Auto-connect: running real Chrome that allowed debugging.
    if real_selection is not None and real_selection.user_data_dir:
        auto = devtools_active_port(real_selection.user_data_dir)
        if auto and cdp_reachable(auto["port"]):
            try:
                verify(auto["endpoint"])
            except ChromeProfileError as exc:
                # Stale DevToolsActivePort: fall through to normal
                # launch/refusal logic instead of hard-failing.
                logger.warning(
                    "Ignoring stale auto-connect endpoint %s: %s",
                    auto["endpoint"], exc_note(exc))
                auto = None
            if auto:
                logger.info("Auto-connected to %s at %s",
                            real_selection.label, auto["endpoint"])
                return LaunchResult(
                    ok=True, already_running=True, port=auto["port"],
                    user_data_dir=real_selection.user_data_dir,
                    profile_label=real_selection.label,
                    profile_mode=real_selection.mode,
                    autoconnect=True,
                    detail="Attached to your running real Chrome via "
                           "auto-connect (DevToolsActivePort).")

    # 1b. Dedicated fallback already running (ephemeral-port
    # mode): its own DevToolsActivePort is the provenance, same
    # as the explicit-port branch below. Without this, a relaunch
    # on a fresh ephemeral port would be forwarded to the running
    # instance, the flag ignored, and the wait would time out.
    if port is None and force_dedicated:
        if not _dedicated_dir_ok():
            return LaunchResult(
                ok=False, port=port, profile_label=DEDICATED_LABEL,
                profile_mode="dedicated_fallback",
                error="Dedicated fallback dir is the real Chrome "
                      "User Data dir (or inside it); refusing to "
                      "mislabel the real profile.")
        ded_auto = devtools_active_port(_debug_profile_dir())
        if ded_auto and cdp_reachable(ded_auto["port"]):
            try:
                verify(ded_auto["endpoint"])
            except ChromeProfileError:
                ded_auto = None
            if ded_auto:
                return LaunchResult(
                    ok=True, already_running=True,
                    port=ded_auto["port"],
                    user_data_dir=_debug_profile_dir(),
                    used_dedicated_profile=True,
                    profile_label=DEDICATED_LABEL,
                    profile_mode="dedicated_fallback",
                    autoconnect=True,
                    detail="Dedicated fallback already running "
                           "(proven by its DevToolsActivePort).")

    # 2. CDP cannot prove WHICH profile an existing endpoint
    # serves. Trust it only with known provenance: the dedicated
    # dir's own DevToolsActivePort, or a caller that launched it
    # (trust_existing_cdp). Else refuse, never mislabel a profile.
    if port is not None and cdp_reachable(port):
        try:
            verify(f"http://127.0.0.1:{port}")
        except ChromeProfileError as exc:
            return LaunchResult(
                ok=False, port=port,
                profile_label=(real_selection.label
                               if real_selection else ""),
                profile_mode=(real_selection.mode
                              if real_selection else "primary"),
                error=exc_note(exc))
        ded_auto = devtools_active_port(_debug_profile_dir())
        if force_dedicated and not _dedicated_dir_ok():
            return LaunchResult(
                ok=False, port=port, profile_label=DEDICATED_LABEL,
                profile_mode="dedicated_fallback",
                error="Dedicated fallback dir is the real Chrome "
                      "User Data dir (or inside it); refusing to "
                      "mislabel the real profile.")
        if force_dedicated and ded_auto and ded_auto["port"] == port:
            return LaunchResult(
                ok=True, already_running=True, port=port,
                user_data_dir=_debug_profile_dir(),
                used_dedicated_profile=True,
                profile_label=DEDICATED_LABEL,
                profile_mode="dedicated_fallback", autoconnect=True,
                detail="Dedicated fallback already running "
                       "(proven by its DevToolsActivePort).")
        if trust_existing_cdp:
            label = (real_selection.label if real_selection else
                     DEDICATED_LABEL if force_dedicated else
                     "Real Chrome profile (caller-trusted CDP)")
            return LaunchResult(
                ok=True, already_running=True, port=port,
                user_data_dir=(real_selection.user_data_dir or "")
                if real_selection else "",
                used_dedicated_profile=bool(force_dedicated),
                profile_label=label,
                profile_mode=(real_selection.mode if real_selection
                              else "dedicated_fallback"
                              if force_dedicated else "primary"),
                detail="Caller-trusted verified real Chrome CDP.")
        return LaunchResult(
            ok=False, port=port,
            profile_label=(real_selection.label if real_selection
                           else DEDICATED_LABEL
                           if force_dedicated else ""),
            profile_mode=(real_selection.mode if real_selection
                          else "dedicated_fallback"
                          if force_dedicated else "primary"),
            error=f"Port {port} already serves a Chrome CDP "
                  "endpoint whose profile cannot be verified; "
                  "refusing to label it as your selected profile. "
                  "Allow auto-connect at "
                  "chrome://inspect/#remote-debugging, close that "
                  "Chrome, or pick another port. Nothing was "
                  "substituted.")

    chrome = _find_chrome_exe()
    if not chrome or not is_real_chrome_executable(chrome):
        return LaunchResult(
            ok=False, port=port,
            error="Google Chrome was not found on this device. "
                  "JARVIS only uses your real Chrome (never "
                  "Chromium): install Chrome or set "
                  "JARVIS_CHROME_EXE to the real chrome executable.")

    used_dedicated = False
    launch_selection: Optional[ChromeProfileSelection] = real_selection
    dedicated_udd: Optional[str] = None

    if force_dedicated and not login_clone:
        used_dedicated = True
        dedicated_udd = _debug_profile_dir()
        os.makedirs(dedicated_udd, exist_ok=True)
        launch_selection = ChromeProfileSelection(
            mode="dedicated_fallback", explicit_fallback=True)
    elif login_clone:
        # Copying cookies/Login Data is credential extraction by
        # another name: refused. Real profile via auto-connect, or
        # labelled dedicated profile with its own sign-ins.
        return LaunchResult(
            ok=False, port=port, chrome_path=chrome,
            profile_label=DEDICATED_LABEL,
            profile_mode="dedicated_fallback",
            error="Profile cloning (copying cookies/login data) "
                  "is refused. Use your real Chrome profile via "
                  "auto-connect, or explicitly choose the "
                  "dedicated JARVIS profile fallback.")
    else:
        if real_selection is None or not real_selection.profile \
                or not real_selection.user_data_dir:
            if explicit_dedicated:
                used_dedicated = True
                dedicated_udd = _debug_profile_dir()
                os.makedirs(dedicated_udd, exist_ok=True)
                launch_selection = ChromeProfileSelection(
                    mode="dedicated_fallback", explicit_fallback=True)
            else:
                return LaunchResult(
                    ok=False, port=port, chrome_path=chrome,
                    error="No real Chrome profile was discovered on "
                          "this device. Open your real Chrome once "
                          "so its primary profile exists, or select "
                          "a profile in Settings. JARVIS will not "
                          "launch Chromium or a dedicated profile "
                          "instead.")
        elif chrome_running_without_debug(port):
            # Real Chrome is open without debugging: the profile is
            # locked and a relaunch flag would be ignored.
            if explicit_dedicated:
                used_dedicated = True
                dedicated_udd = _debug_profile_dir()
                os.makedirs(dedicated_udd, exist_ok=True)
                launch_selection = ChromeProfileSelection(
                    mode="dedicated_fallback", explicit_fallback=True)
            else:
                return LaunchResult(
                    ok=False, port=port, chrome_path=chrome,
                    user_data_dir=real_selection.user_data_dir,
                    profile_label=real_selection.label,
                    profile_mode=real_selection.mode,
                    error="Your real Chrome is already running "
                          "without remote debugging, so its profile "
                          "is locked. Allow debugging at "
                          "chrome://inspect/#remote-debugging for "
                          "auto-connect, close Chrome and retry, or "
                          "explicitly choose the dedicated JARVIS "
                          "profile fallback in Settings. Nothing "
                          "was substituted.")
        elif last_chrome_probe_error and not explicit_dedicated:
            # Probe failed: unknown whether the real profile
            # is locked. Launching could forward to a running
            # instance and silently ignore the debug flag.
            return LaunchResult(
                ok=False, port=port, chrome_path=chrome,
                user_data_dir=real_selection.user_data_dir,
                profile_label=real_selection.label,
                profile_mode=real_selection.mode,
                error=("Could not determine whether your real "
                       "Chrome is already running "
                       f"({last_chrome_probe_error}); refusing "
                       "to launch blind. Nothing was "
                       "substituted."))

    if port is None:
        port = allocate_ephemeral_port()
    assert launch_selection is not None
    if used_dedicated and dedicated_udd:
        real_udd = (real_selection.user_data_dir
                    if real_selection else None) or \
            _default_user_data_dir()
        if real_udd and os.path.normcase(os.path.abspath(
                dedicated_udd)) == os.path.normcase(
                os.path.abspath(real_udd)):
            return LaunchResult(
                ok=False, port=port, chrome_path=chrome,
                profile_label=DEDICATED_LABEL,
                profile_mode="dedicated_fallback",
                error="Dedicated fallback dir equals the real "
                      "Chrome User Data dir; refusing to "
                      "mislabel the real profile.")
    try:
        args = real_chrome_launch_args(
            chrome, launch_selection, debugging_port=port,
            dedicated_user_data_dir=dedicated_udd)
    except ChromeProfileError as exc:
        return LaunchResult(ok=False, port=port, chrome_path=chrome,
                            error=exc_note(exc))
    if used_dedicated:
        args += ["--no-sync"]
    if used_dedicated:
        logger.warning("Launching %s (explicit fallback)",
                       DEDICATED_LABEL)
    else:
        logger.info("Launching %s", launch_selection.label)
    try:
        from friday.bounded_subprocess import (
            GUI_ENV_KEEP, is_absolute_executable_path,
            scrubbed_env)
        if not args or not is_absolute_executable_path(args[0]):
            # Bare/relative chrome resolves through cwd first
            # on Windows; refuse a planted binary.
            return LaunchResult(
                ok=False, port=port, chrome_path=chrome,
                user_data_dir=dedicated_udd or
                (launch_selection.user_data_dir or ""),
                used_dedicated_profile=used_dedicated,
                profile_label=launch_selection.label,
                profile_mode=launch_selection.mode,
                error="Chrome executable path is not absolute; "
                      "refusing to launch")
        subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # Chrome is JARVIS's browser lane: provider keys
            # in the daemon environment must not ride into
            # the browser process tree / extensions. GUI
            # session locators stay so the browser can reach
            # the user's desktop.
            env=scrubbed_env(extra_keep=GUI_ENV_KEEP),
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
            if sys.platform == "win32" else 0,
        )
    except Exception as exc:
        return LaunchResult(
            ok=False, port=port, chrome_path=chrome,
            user_data_dir=dedicated_udd or
            (launch_selection.user_data_dir or ""),
            used_dedicated_profile=used_dedicated,
            profile_label=launch_selection.label,
            profile_mode=launch_selection.mode, error=exc_note(exc))

    # Bounded CDP poll (poll14): monotonic deadline, never
    # oversleeps it, and a non-finite wait_seconds is clamped
    # instead of polling forever.  Provenance verify runs on
    # the first reachable read; its refusal aborts the poll.
    from friday.polling import bounded_seconds, poll_until
    wait_bounded = bounded_seconds(wait_seconds, default=0.0,
                                   maximum=120.0)

    def _reachable():
        if not cdp_reachable(port):
            return False, None
        verify(f"http://127.0.0.1:{port}")
        return True, None

    try:
        outcome = poll_until(
            _reachable, timeout_s=wait_bounded, interval_s=0.1,
            sleep=lambda s: time.sleep(s))
    except ChromeProfileError as exc:
        return LaunchResult(
            ok=False, launched=True, port=port,
            chrome_path=chrome,
            used_dedicated_profile=used_dedicated,
            profile_label=launch_selection.label,
            profile_mode=launch_selection.mode,
            error=exc_note(exc))
    if outcome.met is True:
        return LaunchResult(
            ok=True, launched=True, port=port,
            chrome_path=chrome,
            user_data_dir=dedicated_udd or
            (launch_selection.user_data_dir or ""),
            used_dedicated_profile=used_dedicated,
            profile_label=launch_selection.label,
            profile_mode=launch_selection.mode,
            detail=("Explicit dedicated fallback launched."
                    if used_dedicated else
                    "Real Chrome launched on your profile."))

    hint = (" Chrome 136+ ignores the debugging port on the "
            "default profile directory; allow auto-connect at "
            "chrome://inspect/#remote-debugging instead."
            if not used_dedicated else "")
    return LaunchResult(
        ok=False, launched=True, port=port, chrome_path=chrome,
        user_data_dir=dedicated_udd or
        (launch_selection.user_data_dir or ""),
        used_dedicated_profile=used_dedicated,
        profile_label=launch_selection.label,
        profile_mode=launch_selection.mode,
        error=f"Launched real Chrome ({launch_selection.label}) "
              f"but CDP port {port} did not become reachable "
              f"within {wait_bounded:.0f}s.{hint}")


@wraps(_ensure_chrome_debug_impl)
def ensure_chrome_debug(*args, **kwargs) -> LaunchResult:
    """Ensure real Chrome is reachable over CDP. Never raises.

    Thin shell over the implementation: any unexpected failure
    (corrupt selection object, makedirs refusal, verifier raising
    a non-profile error, port allocation failure) is a typed
    refusal result, never an exception escaping to callers that
    were promised a LaunchResult, and never a silent substitution.
    """
    try:
        return _ensure_chrome_debug_impl(*args, **kwargs)
    except ChromeProfileError as exc:
        return LaunchResult(ok=False, error=exc_note(exc))
    except Exception as exc:  # noqa: BLE001 - never-raises contract
        return LaunchResult(
            ok=False,
            error=f"Chrome launch check failed: {exc_note(exc)}; "
                  "nothing was substituted.")
