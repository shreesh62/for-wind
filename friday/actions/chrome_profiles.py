"""Real-Chrome profile discovery + selection. Never Chromium.

The owner's rule, enforced here and everywhere downstream: JARVIS uses
the user's real Google Chrome and their real (primary or explicitly
selected) Chrome profile. It never launches Playwright's bundled
Chromium as a substitute, and the dedicated JARVIS profile exists
only as an explicit, clearly labelled fallback the user chose.

Discovery reads Chrome's own ``<User Data>/Local State``
(``profile.info_cache`` + ``profile.last_used``) on Windows, macOS
and Linux. Display names are shown; account emails are only ever
exposed masked (``s***@example.com``).

Selection persists in the JARVIS profile settings (profile.toml):
  browser.chrome_profile_mode       primary | selected | dedicated_fallback
  browser.chrome_profile_directory  e.g. "Profile 1" (selected mode)
  browser.chrome_profile_name       display name at selection time
  browser.allow_dedicated_fallback  must be True for dedicated mode

Auto-connect: when the user enables remote debugging in their real
Chrome (chrome://inspect/#remote-debugging -> Allow), Chrome writes
``<User Data>/DevToolsActivePort``. We read that endpoint and attach
over CDP to the running real Chrome instead of launching anything.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

logger = logging.getLogger(__name__)

DEDICATED_LABEL = ("Dedicated JARVIS Chrome profile "
                   "(explicit fallback — not your real profile)")
PRIMARY_LABEL = "Primary real Chrome profile"
SETTING_MODE = "browser.chrome_profile_mode"
SETTING_DIRECTORY = "browser.chrome_profile_directory"
SETTING_NAME = "browser.chrome_profile_name"
SETTING_ALLOW_DEDICATED = "browser.allow_dedicated_fallback"
MODES = ("primary", "selected", "dedicated_fallback")

# Executable basenames that are real Google Chrome. Anything else
# (chromium, chromium-browser, msedge, brave, ...) is refused: the
# Playwright ``chromium`` API namespace is fine for CDP attach, but
# the binary on the other end must be Chrome.
_REAL_CHROME_BASENAMES = {
    "chrome", "chrome.exe", "google chrome", "google-chrome",
    "google-chrome-stable", "google-chrome.exe",
}
_REFUSED_BASENAMES = {
    "chromium", "chromium.exe", "chromium-browser", "headless_shell",
    "msedge", "msedge.exe", "brave", "brave.exe", "opera",
    "vivaldi", "arc", "firefox", "firefox.exe",
}


class ChromeProfileError(RuntimeError):
    """Refusal with a user-readable reason. Never a silent fallback."""


def mask_email(email: Optional[str]) -> str:
    """Mask an account email for display: ``s***@example.com``."""
    if not email or "@" not in str(email):
        return ""
    local, _, domain = str(email).strip().partition("@")
    if not local or not domain:
        return ""
    return f"{local[0]}***@{domain}"


@dataclass
class ChromeProfile:
    """A discovered real Chrome profile (email only ever masked)."""

    directory: str        # e.g. "Default", "Profile 1"
    display_name: str     # e.g. "Alex", "Work"
    user_data_dir: str    # the User Data root this profile lives under
    email_masked: str = ""
    is_primary: bool = False

    @property
    def label(self) -> str:
        bits = [f"{self.display_name} [{self.directory}]"]
        if self.email_masked:
            bits.append(self.email_masked)
        if self.is_primary:
            bits.append("primary")
        return " · ".join(bits)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "directory": self.directory,
            "display_name": self.display_name,
            "email_masked": self.email_masked,
            "is_primary": self.is_primary,
            "label": self.label,
            "kind": "real_chrome_profile",
        }


@dataclass
class ChromeProfileSelection:
    """The resolved selector state, with an honest label everywhere."""

    mode: str                       # primary|selected|dedicated_fallback
    profile: Optional[ChromeProfile] = None
    user_data_dir: Optional[str] = None
    explicit_fallback: bool = False
    detail: str = ""

    @property
    def is_dedicated_fallback(self) -> bool:
        return self.mode == "dedicated_fallback"

    @property
    def profile_directory(self) -> Optional[str]:
        return self.profile.directory if self.profile else None

    @property
    def display_name(self) -> Optional[str]:
        return self.profile.display_name if self.profile else None

    @property
    def label(self) -> str:
        if self.is_dedicated_fallback:
            return DEDICATED_LABEL
        if self.profile is not None:
            kind = "primary" if self.mode == "primary" else "selected"
            return (f"Real Chrome profile: {self.profile.label} "
                    f"({kind})")
        return f"{PRIMARY_LABEL} (not discovered yet on this device)"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "label": self.label,
            "is_dedicated_fallback": self.is_dedicated_fallback,
            "explicit_fallback": self.explicit_fallback,
            "profile": self.profile.to_dict() if self.profile else None,
            "profile_directory": self.profile_directory,
            "display_name": self.display_name,
            "detail": self.detail,
            "browser": "Google Chrome (real profile)"
                       if not self.is_dedicated_fallback
                       else "Google Chrome (dedicated JARVIS profile)",
            "never_chromium": True,
        }


# ------------------------------------------------------------------ paths
def candidate_user_data_dirs(
        platform: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        home: Optional[Path] = None) -> List[Path]:
    """Standard real-Chrome User Data locations per OS, in order."""
    plat = platform or sys.platform
    env = environ if environ is not None else os.environ
    home = Path(home) if home else Path.home()
    if plat == "win32":
        local = env.get("LOCALAPPDATA")
        bases = [Path(local)] if local else [
            home / "AppData" / "Local"]
        return [b / "Google" / "Chrome" / "User Data" for b in bases]
    if plat == "darwin":
        return [home / "Library" / "Application Support"
                / "Google" / "Chrome"]
    # Linux and other POSIX: stable Chrome only, never Chromium's
    # ~/.config/chromium.
    xdg = env.get("XDG_CONFIG_HOME")
    config = Path(xdg) if xdg else home / ".config"
    return [config / "google-chrome"]


def default_user_data_dir(
        platform: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        home: Optional[Path] = None) -> Optional[str]:
    """Locate the real Chrome User Data directory (env override first)."""
    env = environ if environ is not None else os.environ
    for var in ("JARVIS_CHROME_USER_DATA_DIR",
                "FRIDAY_CHROME_USER_DATA_DIR"):
        val = env.get(var)
        if val and os.path.isdir(val):
            return val
    for candidate in candidate_user_data_dirs(platform, env, home):
        if candidate.is_dir():
            return str(candidate)
    return None


def discover_profiles(
        user_data_dir: Optional[str] = None,
        *, platform: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        home: Optional[Path] = None) -> List[ChromeProfile]:
    """List real Chrome profiles on this device, primary first.

    Reads Local State's profile.info_cache (names + account emails,
    masked) and profile.last_used (the primary profile: the one
    Chrome itself last opened; "Default" when last_used is absent).
    Falls back to scanning profile directories if Local State is
    missing/unreadable.
    """
    udd = user_data_dir or default_user_data_dir(platform, environ, home)
    if not udd or not os.path.isdir(udd):
        return []
    root = Path(udd)
    profiles: List[ChromeProfile] = []
    last_used = ""
    local_state = root / "Local State"
    if local_state.is_file():
        try:
            data = json.loads(local_state.read_text(
                encoding="utf-8", errors="replace"))
            profile_blob = data.get("profile", {}) or {}
            info_cache = profile_blob.get("info_cache", {}) or {}
            last_used = str(profile_blob.get("last_used") or "")
            for directory, meta in info_cache.items():
                meta = meta or {}
                if not (root / directory).is_dir():
                    continue
                name = (meta.get("name") or meta.get("gaia_name")
                        or directory)
                profiles.append(ChromeProfile(
                    directory=directory,
                    display_name=str(name),
                    user_data_dir=udd,
                    email_masked=mask_email(
                        meta.get("user_name") or meta.get("email")),
                ))
        except (json.JSONDecodeError, OSError, AttributeError):
            profiles = []
    if not profiles:
        for entry in sorted(root.iterdir()):
            if entry.is_dir() and (entry.name == "Default"
                                   or entry.name.startswith("Profile ")):
                profiles.append(ChromeProfile(
                    directory=entry.name, display_name=entry.name,
                    user_data_dir=udd))
    if profiles:
        primary_dir = last_used if any(
            p.directory == last_used for p in profiles) else (
            "Default" if any(p.directory == "Default"
                             for p in profiles)
            else profiles[0].directory)
        for p in profiles:
            p.is_primary = p.directory == primary_dir
        profiles.sort(key=lambda p: (not p.is_primary,
                                     p.directory != "Default",
                                     p.directory))
    return profiles


def primary_profile(
        user_data_dir: Optional[str] = None,
        profiles: Optional[List[ChromeProfile]] = None,
        **kwargs: Any) -> Optional[ChromeProfile]:
    found = profiles if profiles is not None else discover_profiles(
        user_data_dir, **kwargs)
    for p in found:
        if p.is_primary:
            return p
    return found[0] if found else None


_PRIMARY_WORDS = {"primary", "primary profile", "main", "main profile",
                  "my primary profile", "my main profile",
                  "default profile", "my profile", "real profile",
                  "my real profile", "my chrome profile"}


def resolve_profile(
        selection: str,
        user_data_dir: Optional[str] = None,
        profiles: Optional[List[ChromeProfile]] = None,
        **kwargs: Any) -> Optional[ChromeProfile]:
    """Resolve a selection (name, directory, or "primary") to a profile.

    Case-insensitive. An ambiguous partial match resolves to None so
    callers refuse and ask, instead of guessing a profile.
    """
    if not selection:
        return None
    found = profiles if profiles is not None else discover_profiles(
        user_data_dir, **kwargs)
    sel = selection.strip().lower()
    if sel in _PRIMARY_WORDS:
        return primary_profile(profiles=found)
    for p in found:
        if p.directory.lower() == sel:
            return p
    for p in found:
        if p.display_name.lower() == sel:
            return p
    partial = [p for p in found if sel in p.display_name.lower()]
    return partial[0] if len(partial) == 1 else None


# ------------------------------------------------------- executable check
def is_real_chrome_executable(path: Optional[str]) -> bool:
    if not path:
        return False
    base = Path(str(path).replace("\\", "/")).name.strip().lower()
    if base in _REFUSED_BASENAMES or "chromium" in base:
        return False
    return base in _REAL_CHROME_BASENAMES


def find_chrome_executable(
        platform: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        home: Optional[Path] = None,
        which: Callable[[str], Optional[str]] = shutil.which
        ) -> Optional[str]:
    """Locate the real Google Chrome executable, or None.

    An env override pointing at Chromium/another browser is refused
    (returns None) rather than silently used.
    """
    plat = platform or sys.platform
    env = environ if environ is not None else os.environ
    home = Path(home) if home else Path.home()
    for var in ("JARVIS_CHROME_EXE", "CHROME_PATH"):
        val = env.get(var)
        if val:
            if is_real_chrome_executable(val) and os.path.isfile(val):
                return val
            logger.warning(
                "Refusing %s=%r: not a real Google Chrome executable "
                "(JARVIS never uses Chromium)", var, val)
            return None
    candidates: List[Path] = []
    if plat == "win32":
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)",
                    "LOCALAPPDATA"):
            base = env.get(var)
            if base:
                candidates.append(Path(base) / "Google" / "Chrome"
                                  / "Application" / "chrome.exe")
        candidates += [
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
            home / "AppData" / "Local" / "Google" / "Chrome"
            / "Application" / "chrome.exe",
        ]
    elif plat == "darwin":
        candidates += [
            Path("/Applications/Google Chrome.app/Contents/MacOS/"
                 "Google Chrome"),
            home / "Applications" / "Google Chrome.app" / "Contents"
            / "MacOS" / "Google Chrome",
        ]
    else:
        candidates += [Path(p) for p in (
            "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
            "/opt/google/chrome/chrome",
            "/usr/local/bin/google-chrome")]
    for candidate in candidates:
        if candidate.is_file() and is_real_chrome_executable(
                str(candidate)):
            return str(candidate)
    for name in ("google-chrome", "google-chrome-stable", "chrome"):
        found = which(name)
        if found and is_real_chrome_executable(found):
            return found
    return None


def require_chrome_executable(**kwargs: Any) -> str:
    chrome = find_chrome_executable(**kwargs)
    if not chrome:
        raise ChromeProfileError(
            "Google Chrome was not found on this device. JARVIS only "
            "uses your real Chrome (never Chromium): install Chrome, "
            "or set JARVIS_CHROME_EXE to the real chrome executable.")
    return chrome


# ------------------------------------------------------------- selection
def selection_from_settings(
        settings: Optional[Mapping[str, Any]] = None,
        user_data_dir: Optional[str] = None,
        profiles: Optional[List[ChromeProfile]] = None,
        **discover_kwargs: Any) -> ChromeProfileSelection:
    """Resolve persisted selector settings. Refuses, never guesses.

    Default (nothing saved) is the primary real profile. Dedicated
    mode without the explicit-fallback flag, and a selected profile
    that no longer exists, both raise ChromeProfileError.
    """
    settings = dict(settings or {})
    mode = str(settings.get(SETTING_MODE) or "primary").strip().lower()
    if mode in ("dedicated", "dedicated_fallback", "jarvis"):
        if not settings.get(SETTING_ALLOW_DEDICATED):
            raise ChromeProfileError(
                f"{DEDICATED_LABEL} was requested without explicit "
                "opt-in; refusing. Choose it explicitly in Settings "
                "or say 'use the dedicated JARVIS Chrome profile'.")
        selection = ChromeProfileSelection(
            mode="dedicated_fallback", explicit_fallback=True,
            detail="Explicitly chosen fallback; separate sign-ins, "
                   "your real profile is untouched.")
        logger.warning("Chrome profile selection: %s", selection.label)
        return selection
    if mode not in MODES:
        raise ChromeProfileError(
            f"Unknown Chrome profile mode {mode!r}; expected one of "
            f"{', '.join(MODES)}. Refusing to guess a profile.")
    found = profiles if profiles is not None else discover_profiles(
        user_data_dir, **discover_kwargs)
    udd = user_data_dir or (found[0].user_data_dir if found else
                            default_user_data_dir(**discover_kwargs))
    if mode == "selected":
        directory = str(settings.get(SETTING_DIRECTORY) or "").strip()
        name = str(settings.get(SETTING_NAME) or "").strip()
        profile = resolve_profile(directory, profiles=found) \
            if directory else None
        if profile is None and name:
            profile = resolve_profile(name, profiles=found)
        if profile is None:
            known = ", ".join(p.label for p in found) or "none found"
            raise ChromeProfileError(
                f"Selected Chrome profile "
                f"{directory or name or '(unset)'!r} was not found "
                f"in your real Chrome (found: {known}). Refusing to "
                "fall back silently; pick a profile in Settings or "
                "say 'use my primary Chrome profile'.")
        return ChromeProfileSelection(
            mode="selected", profile=profile, user_data_dir=udd)
    # primary (default)
    profile = primary_profile(profiles=found)
    return ChromeProfileSelection(
        mode="primary", profile=profile, user_data_dir=udd,
        detail="" if profile else
        "No real Chrome profile discovered yet; install/open "
        "Chrome once, then JARVIS will use its primary profile.")


def apply_selection_to_settings(
        settings: Dict[str, Any],
        selection: ChromeProfileSelection) -> Dict[str, Any]:
    """Write a selection into profile settings (persisted to
    profile.toml by the caller). Returns the mutated dict."""
    settings[SETTING_MODE] = selection.mode
    if selection.is_dedicated_fallback:
        if not selection.explicit_fallback:
            raise ChromeProfileError(
                f"{DEDICATED_LABEL} requires explicit opt-in.")
        settings[SETTING_ALLOW_DEDICATED] = True
        settings[SETTING_DIRECTORY] = ""
        settings[SETTING_NAME] = ""
    else:
        settings[SETTING_ALLOW_DEDICATED] = False
        settings[SETTING_DIRECTORY] = selection.profile_directory or ""
        settings[SETTING_NAME] = selection.display_name or ""
    logger.info("Chrome profile selection saved: %s", selection.label)
    return settings


def make_selection(
        mode: str,
        selection_text: str = "",
        *,
        explicit_fallback: bool = False,
        user_data_dir: Optional[str] = None,
        profiles: Optional[List[ChromeProfile]] = None,
        **discover_kwargs: Any) -> ChromeProfileSelection:
    """Build (and validate) a selection from UI/conversation input."""
    mode = (mode or "primary").strip().lower()
    if mode in ("dedicated", "dedicated_fallback", "jarvis"):
        if not explicit_fallback:
            raise ChromeProfileError(
                f"{DEDICATED_LABEL} is explicit-fallback only: "
                "confirm you want the dedicated profile instead of "
                "your real Chrome profile.")
        return ChromeProfileSelection(
            mode="dedicated_fallback", explicit_fallback=True,
            detail="Explicitly chosen fallback; separate sign-ins, "
                   "your real profile is untouched.")
    found = profiles if profiles is not None else discover_profiles(
        user_data_dir, **discover_kwargs)
    udd = user_data_dir or (found[0].user_data_dir if found else
                            default_user_data_dir(**discover_kwargs))
    if mode == "primary" or (
            selection_text.strip().lower() in _PRIMARY_WORDS):
        return ChromeProfileSelection(
            mode="primary", profile=primary_profile(profiles=found),
            user_data_dir=udd)
    if mode == "selected":
        profile = resolve_profile(selection_text, profiles=found)
        if profile is None:
            known = ", ".join(p.label for p in found) or "none found"
            raise ChromeProfileError(
                f"No real Chrome profile matches "
                f"{selection_text!r} (found: {known}). Nothing was "
                "changed; JARVIS will not substitute Chromium or a "
                "dedicated profile.")
        return ChromeProfileSelection(
            mode="selected", profile=profile, user_data_dir=udd)
    raise ChromeProfileError(f"Unknown Chrome profile mode {mode!r}.")


# ------------------------------------------------------------ autoConnect
def devtools_active_port(
        user_data_dir: Optional[str] = None,
        **discover_kwargs: Any) -> Optional[Dict[str, Any]]:
    """Chrome autoConnect endpoint from <User Data>/DevToolsActivePort.

    Chrome writes this file (port, then the browser websocket path)
    when remote debugging is allowed in the running real Chrome.
    Returns {port, ws_path, endpoint} or None.
    """
    udd = user_data_dir or default_user_data_dir(**discover_kwargs)
    if not udd:
        return None
    path = Path(udd) / "DevToolsActivePort"
    try:
        lines = path.read_text(encoding="utf-8",
                               errors="replace").splitlines()
        port = int(lines[0].strip())
    except (OSError, ValueError, IndexError):
        return None
    if not (1 <= port <= 65535):
        return None
    ws_path = lines[1].strip() if len(lines) > 1 else ""
    return {"port": port, "ws_path": ws_path,
            "endpoint": f"http://127.0.0.1:{port}",
            "user_data_dir": udd, "source": "chrome_autoconnect"}


def verify_cdp_is_real_chrome(
        endpoint: str,
        *, opener: Optional[Callable[[str, float], Any]] = None,
        timeout: float = 2.0) -> Dict[str, Any]:
    """Verify a CDP endpoint is real Google Chrome before attaching.

    Playwright's ``chromium.connect_over_cdp`` naming is just its API;
    the endpoint must answer /json/version as Chrome (not Chromium,
    not HeadlessChrome). Raises ChromeProfileError otherwise.
    """
    url = endpoint.rstrip("/") + "/json/version"
    try:
        if opener is not None:
            payload = opener(url, timeout)
            data = payload if isinstance(payload, dict) else json.loads(
                payload.decode("utf-8", "replace")
                if isinstance(payload, (bytes, bytearray)) else payload)
        else:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                data = json.loads(resp.read().decode(
                    "utf-8", "replace"))
    except Exception as exc:
        raise ChromeProfileError(
            f"No real Chrome DevTools endpoint at {endpoint} "
            f"({type(exc).__name__}: {exc}). Open your real Chrome "
            "and allow remote debugging at "
            "chrome://inspect/#remote-debugging, or pick your "
            "primary profile in Settings. JARVIS will not launch "
            "Chromium instead.") from exc
    browser = str(data.get("Browser") or "")
    ua = str(data.get("User-Agent") or "")
    blob = f"{browser} {ua}"
    if "Chromium" in blob or "HeadlessChrome" in blob or \
            not browser.startswith("Chrome/"):
        raise ChromeProfileError(
            f"Refusing CDP endpoint {endpoint}: it reports "
            f"{browser or 'an unknown browser'!r}, not real Google "
            "Chrome. JARVIS never attaches to Chromium.")
    return {"endpoint": endpoint, "browser": browser,
            "user_agent": ua, "is_real_chrome": True}


# ---------------------------------------------------------------- launch
def real_chrome_launch_args(
        chrome_exe: str,
        selection: ChromeProfileSelection,
        *, debugging_port: int = 9222,
        dedicated_user_data_dir: Optional[str] = None,
        start_url: str = "about:blank") -> List[str]:
    """Argv to launch real Chrome on the selected profile.

    Refuses a Chromium executable and a dedicated profile that was
    not explicitly chosen.
    """
    if not is_real_chrome_executable(chrome_exe):
        raise ChromeProfileError(
            f"Refusing to launch {chrome_exe!r}: not real Google "
            "Chrome. JARVIS never launches Chromium.")
    if start_url.startswith("-") or not (
            start_url == "about:blank"
            or start_url.startswith(("http://", "https://"))):
        raise ChromeProfileError(
            "start_url must be http/https/about:blank, never a "
            "Chrome switch")
    if selection.is_dedicated_fallback:
        if not selection.explicit_fallback:
            raise ChromeProfileError(
                f"{DEDICATED_LABEL} requires explicit opt-in.")
        if not dedicated_user_data_dir:
            raise ChromeProfileError(
                "Dedicated fallback needs its own user-data dir.")
        udd, directory = dedicated_user_data_dir, "Default"
        logger.warning("Launching %s", DEDICATED_LABEL)
    else:
        if not selection.user_data_dir or not selection.profile:
            raise ChromeProfileError(
                "No real Chrome profile resolved "
                f"({selection.label}); refusing to launch a "
                "substitute browser. Open Chrome once or select a "
                "profile in Settings.")
        udd = selection.user_data_dir
        directory = selection.profile.directory
    return [
        chrome_exe,
        f"--user-data-dir={udd}",
        f"--profile-directory={directory}",
        f"--remote-debugging-port={int(debugging_port)}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run", "--no-default-browser-check",
        start_url,
    ]


def playwright_real_chrome_kwargs(
        selection: ChromeProfileSelection,
        *, chrome_exe: Optional[str] = None,
        dedicated_user_data_dir: Optional[str] = None,
        headless: bool = False,
        **find_kwargs: Any) -> Dict[str, Any]:
    """Kwargs for Playwright launch_persistent_context on real Chrome.

    ``channel="chrome"`` plus the verified executable path: Playwright
    must drive the installed Google Chrome with the selected profile
    directory, never its bundled Chromium. Refuses when Chrome is
    not installed.
    """
    exe = chrome_exe or require_chrome_executable(**find_kwargs)
    if not is_real_chrome_executable(exe):
        raise ChromeProfileError(
            f"Refusing Playwright launch with {exe!r}: not real "
            "Google Chrome (never Chromium).")
    if selection.is_dedicated_fallback:
        if not selection.explicit_fallback:
            raise ChromeProfileError(
                f"{DEDICATED_LABEL} requires explicit opt-in.")
        if not dedicated_user_data_dir:
            raise ChromeProfileError(
                "Dedicated fallback needs its own user-data dir.")
        udd, directory = dedicated_user_data_dir, "Default"
        logger.warning("Playwright launching %s", DEDICATED_LABEL)
    else:
        if not selection.user_data_dir or not selection.profile:
            raise ChromeProfileError(
                "No real Chrome profile resolved "
                f"({selection.label}); refusing to launch a "
                "substitute browser.")
        udd, directory = selection.user_data_dir, \
            selection.profile.directory
    return {
        "user_data_dir": udd,
        "channel": "chrome",
        "executable_path": exe,
        "headless": headless,
        "args": [f"--profile-directory={directory}"],
    }
