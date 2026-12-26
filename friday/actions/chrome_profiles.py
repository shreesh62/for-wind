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
import re
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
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
# User profiles only. "Guest Profile" is ephemeral (no sign-ins to
# reuse) and "System Profile" is Chrome-internal; neither may become
# the primary/selected profile JARVIS operates, even when Local
# State last_used points at one of them.
_PROFILE_DIR_RE = re.compile(r"^(Default|Profile \d+)$")
_REFUSED_BASENAMES = {
    "chromium", "chromium.exe", "chromium-browser", "headless_shell",
    "msedge", "msedge.exe", "brave", "brave.exe", "opera",
    "vivaldi", "arc", "firefox", "firefox.exe",
}


class ChromeProfileError(RuntimeError):
    """Refusal with a user-readable reason. Never a silent fallback."""


def mask_email(email: Optional[str]) -> str:
    """Mask an account email for display: ``s***@example.com``."""
    if not isinstance(email, str) or len(email) > 320:
        return ""
    text = email.strip()
    # Control/whitespace/multi-@ shapes are not an email to mask:
    # echoing the domain half would leak it into labels/logs.
    if text.count("@") != 1 or any(
            ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7f
            for ch in text):
        return ""
    local, _, domain = text.partition("@")
    if not local or not domain or "." not in domain or len(domain) > 253:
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

    def __post_init__(self) -> None:
        # Identity fields are validated at construction: a
        # traversal directory, raw email or secret-shaped name
        # must not ride into labels/logs/settings.
        if not isinstance(self.directory, str) or \
                not _PROFILE_DIR_RE.match(self.directory):
            self.directory = ""
        if isinstance(self.display_name, str):
            from friday.browser_unknown import _bounded_note
            self.display_name = _bounded_note(
                self.display_name, 80) or self.directory
        else:
            self.display_name = self.directory
        if not isinstance(self.user_data_dir, str):
            self.user_data_dir = ""
        else:
            self.user_data_dir = self.user_data_dir[:4096]
        # Only an already-masked shape survives; a raw email
        # passed here is masked, anything else dropped.
        em = self.email_masked
        if isinstance(em, str) and "***@" in em and \
                em.count("@") == 1 and len(em) <= 320 and not any(
                    ch.isspace() for ch in em):
            local, _, domain = em.partition("@")
            self.email_masked = em if local.endswith("***") \
                and "." in domain else mask_email(em)
        else:
            self.email_masked = mask_email(
                em if isinstance(em, str) else None)
        self.is_primary = self.is_primary is True

    @property
    def label(self) -> str:
        bits = [f"{self.display_name} [{self.directory}]"]
        if self.email_masked:
            bits.append(self.email_masked)
        if self.is_primary is True:
            bits.append("primary")
        return " · ".join(bits)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "directory": self.directory,
            "display_name": self.display_name,
            "email_masked": self.email_masked,
            "is_primary": self.is_primary is True,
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

    def __post_init__(self) -> None:
        self.explicit_fallback = self.explicit_fallback is True
        if not isinstance(self.user_data_dir, str):
            self.user_data_dir = None
        elif len(self.user_data_dir) > 4096:
            self.user_data_dir = None
        if isinstance(self.detail, str):
            from friday.browser_unknown import _bounded_note
            self.detail = _bounded_note(self.detail, 500)
        else:
            self.detail = ""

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
        if self.mode not in MODES:
            return "Unknown Chrome profile selection (refusing)"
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
            "explicit_fallback": self.explicit_fallback is True,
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
def _env_get(env: Mapping[str, str], name: str,
             *, windows: bool = False) -> Optional[str]:
    """Env lookup; Windows names are case-insensitive, and plain
    dicts (tests, imported settings) do not inherit os.environ's
    case-insensitivity, so match that explicitly for win32."""
    val = env.get(name)
    if val is not None or not windows:
        return val
    lowered = name.lower()
    for key, value in env.items():
        if isinstance(key, str) and key.lower() == lowered:
            return value
    return None


def _clean_env_path(val: Optional[str],
                    env: Mapping[str, str]) -> Optional[str]:
    """Normalise an env-supplied path: trim whitespace/quotes and
    expand %VAR% references from the same mapping (a value copied
    from a config file may arrive unexpanded). Empty -> None."""
    if not val or not str(val).strip():
        return None
    text = str(val).strip().strip('"').strip("'").strip()
    if not text:
        return None
    def _sub(match: "re.Match[str]") -> str:
        found = _env_get(env, match.group(1), windows=True)
        return found if found else match.group(0)
    return re.sub(r"%([^%]+)%", _sub, text)


def _platform_path(platform: str, raw: object) -> PurePath:
    """Build a path in the *target* platform's flavour.

    Path() follows the host, so simulating darwin/linux on a
    Windows host (or win32 on POSIX) produced host separators and
    string comparisons against the target layout failed even
    though the location was right. Always the target Pure
    flavour: str() is the target OS spelling on any host, and
    callers probe existence via os.path on that string, which is
    native exactly when target and host agree."""
    text = str(raw)
    if platform == "win32":
        return PureWindowsPath(text.replace("/", "\\"))
    # POSIX flavour, but a Windows drive/UNC prefix is preserved
    # as leading segments ("C:/Users/x", "//server/share"): a
    # real POSIX home never has one, so target spelling there is
    # unchanged, while a Windows home simulated as POSIX (tests
    # on a Windows host, imported profile) stays the same
    # location and remains probeable via os.path on that host.
    # Dropping the drive turned C:\\Users\\...\\home into
    # /Users/.../home, which does not exist on Windows, so
    # discovery silently found nothing on a Windows host.
    return PurePosixPath(text.replace("\\", "/"))


def _existing_spelling(candidate: PurePath, *, is_dir: bool = True
                       ) -> Optional[str]:
    """Probe a target-flavour candidate on the actual host.

    When target and host differ (simulated layout, imported
    profile), the target spelling may not be probeable here:
    a win32 candidate built from a POSIX home is
    \\tmp\\...\\User Data, invisible to os.path on POSIX, and
    a POSIX candidate built from a Windows home needs its
    drive (preserved by _platform_path) plus host separators
    on some Windows APIs. Try the target spelling first, then
    the host-native respelling of the same location, and
    return whichever exists so callers get a usable path.
    """
    text = str(candidate)
    native = text.replace("\\", "/") if os.sep == "/" \
        else text.replace("/", "\\")
    # Prefer the host-native spelling when it exists: it is
    # the usable path on this machine, and string identity
    # (profile dir comparisons) must not depend on which
    # separator the simulated layout was spelled with.
    spellings = [native] if native != text else [text]
    if native != text:
        spellings.append(text)
    probe = os.path.isdir if is_dir else os.path.isfile
    for spelling in spellings:
        if probe(spelling):
            return spelling
    return None


def candidate_user_data_dirs(
        platform: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        home: Optional[Path] = None) -> List[PurePath]:
    """Standard real-Chrome User Data locations per OS, in order."""
    plat = platform or sys.platform
    env = environ if environ is not None else os.environ
    home_raw = str(home) if home else str(Path.home())
    if plat == "win32":
        bases = []
        local = _clean_env_path(
            _env_get(env, "LOCALAPPDATA", windows=True), env)
        if local:
            bases.append(_platform_path(plat, local))
        fallback = (_platform_path(plat, home_raw)
                    / "AppData" / "Local")
        # Home-derived fallback second: a stale/wrong LOCALAPPDATA
        # must not hide the real profile; existence decides order
        # downstream. Dedupe case-insensitively (Windows paths).
        if all(str(b).lower() != str(fallback).lower()
               for b in bases):
            bases.append(fallback)
        return [b / "Google" / "Chrome" / "User Data"
                for b in bases]
    if plat == "darwin":
        return [_platform_path(plat, home_raw) / "Library"
                / "Application Support" / "Google" / "Chrome"]
    # Linux and other POSIX: stable Chrome only, never Chromium's
    # ~/.config/chromium.
    xdg = _clean_env_path(env.get("XDG_CONFIG_HOME"), env)
    config = (_platform_path(plat, xdg) if xdg
              else _platform_path(plat, home_raw) / ".config")
    return [config / "google-chrome"]


def default_user_data_dir(
        platform: Optional[str] = None,
        environ: Optional[Mapping[str, str]] = None,
        home: Optional[Path] = None) -> Optional[str]:
    """Locate the real Chrome User Data directory (env override first)."""
    env = environ if environ is not None else os.environ
    for var in ("JARVIS_CHROME_USER_DATA_DIR",
                "FRIDAY_CHROME_USER_DATA_DIR"):
        val = _clean_env_path(env.get(var), env)
        if val and os.path.isdir(val):
            if any(part.lower() == "chromium"
                   for part in re.split(r"[\\/]+", val)):
                logger.warning(
                    "Refusing %s=%r: Chromium user-data dir; JARVIS "
                    "only uses real Google Chrome", var, val)
                continue
            return val
    for candidate in candidate_user_data_dirs(platform, env, home):
        found = _existing_spelling(candidate)
        if found:
            return found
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
    _scan_truncated = False
    local_state = root / "Local State"
    if local_state.is_file():
        try:
            from friday.bounded_io import read_text_capped
            data = json.loads(read_text_capped(
                local_state, 16 * 1024 * 1024,
                errors="replace"))
            if not isinstance(data, dict):
                raise ValueError("Local State is not an object")
            profile_blob = data.get("profile", {}) or {}
            if not isinstance(profile_blob, dict):
                profile_blob = {}
            info_cache = profile_blob.get("info_cache", {}) or {}
            if not isinstance(info_cache, dict):
                info_cache = {}
            last_used = str(profile_blob.get("last_used") or "")
            if not _PROFILE_DIR_RE.match(last_used):
                last_used = ""
            _scan_truncated = len(info_cache) > 1000
            for directory, meta in list(info_cache.items())[:1000]:
                # Directory is an identity, never a path: refuse
                # traversal / non-profile entries in a corrupt or
                # tampered Local State.
                if not isinstance(directory, str) or \
                        not _PROFILE_DIR_RE.match(directory):
                    continue
                if not isinstance(meta, dict):
                    meta = {}
                if not (root / directory).is_dir():
                    continue
                raw_name = meta.get("name") or meta.get("gaia_name")
                name = (str(raw_name).strip()[:80]
                        if isinstance(raw_name, str)
                        and raw_name.strip() else directory)
                email = meta.get("user_name") or meta.get("email")
                profiles.append(ChromeProfile(
                    directory=directory,
                    display_name=name,
                    user_data_dir=udd,
                    email_masked=mask_email(
                        email if isinstance(email, str) else None),
                ))
        except (json.JSONDecodeError, OSError, AttributeError,
                ValueError):
            profiles = []
    if not profiles:
        try:
            entries = sorted(root.iterdir())
        except OSError:
            entries = []
        _scan_truncated = _scan_truncated or len(entries) > 1000
        for entry in entries[:1000]:
            try:
                is_dir = entry.is_dir()
            except OSError:
                continue
            if is_dir and _PROFILE_DIR_RE.match(entry.name):
                profiles.append(ChromeProfile(
                    directory=entry.name, display_name=entry.name,
                    user_data_dir=udd))
    if profiles:
        if _scan_truncated and not any(
                p.directory == last_used for p in profiles):
            # Truncated inventory: the primary may be past the
            # cap; assigning Default/first would substitute.
            primary_dir = ""
        else:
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
    if not isinstance(found, (list, tuple)):
        return None
    primaries = [p for p in found
                 if getattr(p, "is_primary", False) is True]
    # Duplicate primary identity or none marked: ambiguous,
    # never first-match substitution.
    return primaries[0] if len(primaries) == 1 else None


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
    if not isinstance(selection, str) or not selection.strip() \
            or len(selection) > 200:
        return None
    found = profiles if profiles is not None else discover_profiles(
        user_data_dir, **kwargs)
    sel = selection.strip().lower()
    if sel in _PRIMARY_WORDS:
        return primary_profile(profiles=found)
    by_dir = [p for p in found if p.directory.lower() == sel]
    if len(by_dir) == 1:
        return by_dir[0]
    if len(by_dir) > 1:
        return None
    by_name = [p for p in found if p.display_name.lower() == sel]
    if len(by_name) == 1:
        return by_name[0]
    if len(by_name) > 1:
        return None  # ambiguous: caller must ask, never guess
    partial = [p for p in found if sel in p.display_name.lower()]
    return partial[0] if len(partial) == 1 else None


# ------------------------------------------------------- executable check
def is_real_chrome_executable(path: Optional[str]) -> bool:
    if not path:
        return False
    parts = [part.strip().lower() for part in
             str(path).replace("\\", "/").split("/") if part.strip()]
    base = parts[-1] if parts else ""
    # A Chromium install whose binary is named chrome.exe is still
    # Chromium: refuse a chromium path segment, not just basename.
    if any("chromium" in part for part in parts):
        return False
    if base in _REFUSED_BASENAMES or "chromium" in base:
        return False
    if base not in _REAL_CHROME_BASENAMES:
        return False
    # A symlink named "chrome" pointing at Chromium/another browser
    # is still that other browser.
    try:
        resolved = Path(str(path)).resolve()
        if resolved.exists():
            if not resolved.is_file():
                return False
            rbase = resolved.name.strip().lower()
            if rbase in _REFUSED_BASENAMES or "chromium" in rbase:
                return False
            # A symlink named chrome pointing at another
            # browser binary is that browser, whatever its
            # basename spelling.
            if rbase not in _REAL_CHROME_BASENAMES:
                return False
            if any("chromium" in part.lower()
                   for part in resolved.parts):
                return False
    except OSError:
        return False
    return True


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
    candidates: List[PurePath] = []
    home_raw = str(home)
    if plat == "win32":
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)",
                    "LOCALAPPDATA"):
            base = _clean_env_path(
                _env_get(env, var, windows=True), env)
            if base:
                candidates.append(
                    _platform_path(plat, base) / "Google" / "Chrome"
                    / "Application" / "chrome.exe")
        candidates += [
            _platform_path(plat, r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            _platform_path(plat, r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
            _platform_path(plat, home_raw) / "AppData" / "Local"
            / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
    elif plat == "darwin":
        candidates += [
            _platform_path(plat, "/Applications/Google Chrome.app"
                           "/Contents/MacOS/Google Chrome"),
            _platform_path(plat, home_raw) / "Applications"
            / "Google Chrome.app" / "Contents" / "MacOS"
            / "Google Chrome",
        ]
    else:
        candidates += [_platform_path(plat, p) for p in (
            "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable",
            "/opt/google/chrome/chrome",
            "/usr/local/bin/google-chrome")]
    for candidate in candidates:
        found = _existing_spelling(candidate, is_dir=False)
        if found and is_real_chrome_executable(found):
            return found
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
    if settings is not None and not isinstance(settings, Mapping):
        raise ChromeProfileError(
            "Chrome profile settings are corrupt (not a mapping); "
            "refusing to guess a profile.")
    settings = dict(settings or {})
    # Removed legacy toggle: an old profile that only ever set
    # background.dedicated_chrome_enabled=true (and never chose a
    # selector mode) meant the explicit dedicated fallback. An
    # explicit selector mode always wins over the legacy flag.
    # Profile load migrates this too; honouring it here covers
    # settings dicts handed in directly.
    if not str(settings.get(SETTING_MODE) or "").strip() and \
            settings.get(
                "background.dedicated_chrome_enabled") is True:
        settings[SETTING_MODE] = "dedicated_fallback"
        settings[SETTING_ALLOW_DEDICATED] = True
    mode = str(settings.get(SETTING_MODE) or "primary").strip().lower()
    if mode in ("dedicated", "dedicated_fallback", "jarvis"):
        if settings.get(SETTING_ALLOW_DEDICATED) is not True:
            raise ChromeProfileError(
                f"{DEDICATED_LABEL} was requested without explicit "
                "opt-in; refusing. Choose it explicitly in Settings "
                "or say 'use the dedicated JARVIS Chrome profile'.")
        selection = ChromeProfileSelection(
            mode="dedicated_fallback", explicit_fallback=True,
            user_data_dir=user_data_dir,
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
    if user_data_dir and found and any(
            getattr(p, "user_data_dir", None) not in (
                None, "", user_data_dir) for p in found):
        # Profiles discovered under another User Data dir must
        # not be launched from this one (identity mismatch).
        raise ChromeProfileError(
            "Chrome profiles belong to a different User Data "
            "directory; refusing to substitute.")
    udd = user_data_dir or (found[0].user_data_dir if found else
                            default_user_data_dir(**discover_kwargs))
    if mode == "selected":
        directory = str(settings.get(SETTING_DIRECTORY) or "").strip()
        name = str(settings.get(SETTING_NAME) or "").strip()
        # Directory is the identity. A stale directory must refuse,
        # never silently switch to whatever profile now carries the
        # saved display name.
        profile = None
        if directory:
            exact = [p for p in found
                     if p.directory.lower() == directory.lower()]
            profile = exact[0] if len(exact) == 1 else None
        elif name:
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
    # primary (default). A saved directory is a PIN: primary
    # must not drift to whatever profile Chrome last opened
    # (last_used changes when the user opens a work profile).
    # apply_selection_to_settings saves the directory for
    # primary too, so a persisted primary stays that profile;
    # a stale pin refuses instead of silently switching account.
    pinned = str(settings.get(SETTING_DIRECTORY) or "").strip()
    if pinned:
        exact = [p for p in found
                 if p.directory.lower() == pinned.lower()]
        if len(exact) != 1:
            known = ", ".join(p.label for p in found) or "none found"
            raise ChromeProfileError(
                f"Pinned primary Chrome profile {pinned!r} was "
                f"not found in your real Chrome (found: {known}). "
                "Refusing to drift to the last-used profile; "
                "pick a profile in Settings.")
        return ChromeProfileSelection(
            mode="primary", profile=exact[0], user_data_dir=udd,
            detail="Pinned primary profile.")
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
    # Validate before mutating: a refused selection must leave
    # persisted settings exactly as they were.
    if selection.is_dedicated_fallback and \
            selection.explicit_fallback is not True:
        raise ChromeProfileError(
            f"{DEDICATED_LABEL} requires explicit opt-in.")
    if getattr(selection, "mode", None) not in MODES:
        raise ChromeProfileError(
            "Unknown Chrome profile mode; nothing was changed.")
    if not selection.is_dedicated_fallback and (
            selection.profile is None
            or not _PROFILE_DIR_RE.match(
                selection.profile_directory or "")):
        # Persisting an unpinned primary would drift to
        # whatever profile Chrome last opened.
        raise ChromeProfileError(
            "No resolved real Chrome profile to save; "
            "nothing was changed.")
    # A fresh explicit selection supersedes the removed legacy
    # toggle; never leave it behind to resurrect dedicated mode.
    settings.pop("background.dedicated_chrome_enabled", None)
    settings[SETTING_MODE] = selection.mode
    if selection.is_dedicated_fallback:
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
    if mode is not None and not isinstance(mode, str):
        raise ChromeProfileError(
            f"Unknown Chrome profile mode {type(mode).__name__}; "
            "nothing was changed.")
    mode = (mode or "primary").strip().lower()
    if mode not in MODES and mode not in ("dedicated", "jarvis"):
        raise ChromeProfileError(
            f"Unknown Chrome profile mode {mode!r}; expected one "
            f"of {', '.join(MODES)}. Nothing was changed.")
    if mode in ("dedicated", "dedicated_fallback", "jarvis"):
        if explicit_fallback is not True:
            raise ChromeProfileError(
                f"{DEDICATED_LABEL} is explicit-fallback only: "
                "confirm you want the dedicated profile instead of "
                "your real Chrome profile.")
        return ChromeProfileSelection(
            mode="dedicated_fallback", explicit_fallback=True,
            user_data_dir=user_data_dir,
            detail="Explicitly chosen fallback; separate sign-ins, "
                   "your real profile is untouched.")
    found = profiles if profiles is not None else discover_profiles(
        user_data_dir, **discover_kwargs)
    if user_data_dir and found and any(
            getattr(p, "user_data_dir", None) not in (
                None, "", user_data_dir) for p in found):
        raise ChromeProfileError(
            "Chrome profiles belong to a different User Data "
            "directory; refusing to substitute.")
    udd = user_data_dir or (found[0].user_data_dir if found else
                            default_user_data_dir(**discover_kwargs))
    if not isinstance(selection_text, str) or len(selection_text) > 200:
        raise ChromeProfileError(
            "Chrome profile selection must be a short name; "
            "nothing was changed.")
    text = selection_text.strip()
    if mode == "primary":
        if text and text.lower() not in _PRIMARY_WORDS:
            raise ChromeProfileError(
                f"Mode 'primary' with selection {text!r} is "
                "contradictory; nothing was changed. Use mode "
                "'selected' to pick a named profile.")
        return ChromeProfileSelection(
            mode="primary", profile=primary_profile(profiles=found),
            user_data_dir=udd)
    if mode == "selected":
        if not text:
            raise ChromeProfileError(
                "No Chrome profile was named; nothing was changed.")
        if text.lower() in _PRIMARY_WORDS:
            return ChromeProfileSelection(
                mode="primary",
                profile=primary_profile(profiles=found),
                user_data_dir=udd)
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
        from friday.bounded_io import read_text_capped
        lines = read_text_capped(
            path, 4096, errors="replace").splitlines()
        port = int(lines[0].strip())
    except (OSError, ValueError, IndexError):
        return None
    if not (1024 <= port <= 65535):
        return None
    ws_path = lines[1].strip() if len(lines) > 1 else ""
    if ws_path and (not ws_path.startswith("/devtools/")
                    or len(ws_path) > 512
                    or any(ch in ws_path for ch in "?#\\")
                    or any(ch.isspace() or ord(ch) < 0x20
                           or ord(ch) == 0x7f
                           for ch in ws_path)):
        return None  # malformed/stale file, not Chrome auto-connect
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
    from urllib.parse import urlparse
    parsed = urlparse(str(endpoint))
    # Exact shape only: http://127.0.0.1:<port> (or [::1]). No
    # userinfo, path, query, fragment, or "localhost" (name
    # resolution is not a loopback proof). CDP itself has no
    # authentication: loopback bind + no --remote-allow-origins
    # is the whole posture, so the endpoint we attach to must be
    # exactly the one provenance checks produced.
    try:
        port = parsed.port
    except ValueError:
        port = None
    if parsed.scheme != "http" or (parsed.hostname or "") not in (
            "127.0.0.1", "::1") or parsed.username or \
            parsed.password or parsed.path not in ("", "/") or \
            parsed.query or parsed.fragment or port is None or \
            not (1024 <= port <= 65535):
        raise ChromeProfileError(
            f"Refusing CDP endpoint {endpoint!r}: only a loopback "
            "http endpoint on this device may be attached; JARVIS "
            "never drives a remote or non-http browser endpoint.")
    if not isinstance(endpoint, str):
        raise ChromeProfileError(
            "Refusing CDP endpoint: not a loopback http endpoint.")
    # Finite, clamped: inf/NaN/huge must not pin the caller.
    try:
        timeout = float(timeout)
    except (TypeError, ValueError, OverflowError):
        timeout = 2.0
    if timeout != timeout or timeout in (float("inf"), float("-inf")):
        timeout = 2.0
    timeout = max(0.1, min(timeout, 30.0))
    url = endpoint.rstrip("/") + "/json/version"
    try:
        if opener is not None:
            payload = opener(url, timeout)
            data = payload if isinstance(payload, dict) else json.loads(
                payload.decode("utf-8", "replace")
                if isinstance(payload, (bytes, bytearray)) else payload)
        else:
            # Pinned loopback fetch, no redirects: a squatter on
            # the CDP port cannot redirect the probe to a LAN
            # address, and the capped body cannot stream
            # unbounded into memory. /json/version is small.
            from friday.safety.web_fetch import pinned_fetch
            result = pinned_fetch(
                "GET", url, timeout=timeout, max_bytes=65537,
                allow_loopback=True, max_redirects=0)
            if result.status != 200 or result.truncated \
                    or len(result.body) > 65536:
                raise ChromeProfileError(
                    f"CDP endpoint {endpoint} returned HTTP "
                    f"{result.status} or an oversized "
                    "/json/version body; refusing.")
            data = json.loads(result.body.decode(
                "utf-8", "replace"))
    except Exception as exc:
        from friday.exc_note import exc_note
        raise ChromeProfileError(
            f"No real Chrome DevTools endpoint at {endpoint} "
            f"({exc_note(exc)}). Open your real Chrome "
            "and allow remote debugging at "
            "chrome://inspect/#remote-debugging, or pick your "
            "primary profile in Settings. JARVIS will not launch "
            "Chromium instead.") from exc
    if not isinstance(data, dict):
        raise ChromeProfileError(
            f"Refusing CDP endpoint {endpoint}: /json/version is "
            f"{type(data).__name__}, not an object; not real Chrome.")
    browser_raw = data.get("Browser")
    ua_raw = data.get("User-Agent")
    if not isinstance(browser_raw, str) or (
            ua_raw is not None and not isinstance(ua_raw, str)):
        raise ChromeProfileError(
            f"Refusing CDP endpoint {endpoint}: /json/version "
            "brand fields are not strings; not real Chrome.")
    # Brand check on the FULL strings: another brand past a
    # truncation cap is still another browser.
    blob = f"{browser_raw} {ua_raw or ''}"
    _other_brands = ("Chromium", "HeadlessChrome", "Edg/", "EdgA/",
                     "OPR/", "Brave/", "Vivaldi/", "YaBrowser/",
                     "SamsungBrowser/", "Electron/", "Arc/",
                     "Whale/", "DuckDuckGo/", "Opera")
    if any(b in blob for b in _other_brands) or \
            not browser_raw.startswith("Chrome/"):
        raise ChromeProfileError(
            f"Refusing CDP endpoint {endpoint}: it reports "
            f"{browser_raw[:80] or 'an unknown browser'!r}, not "
            "real Google Chrome. JARVIS never attaches to "
            "Chromium.")
    return {"endpoint": endpoint, "browser": browser_raw[:200],
            "user_agent": (ua_raw or "")[:500],
            "is_real_chrome": True}



def _validate_debugging_port(port: Any) -> int:
    if isinstance(port, bool) or (
            isinstance(port, int) and abs(port) > 1_000_000) or (
            isinstance(port, str) and len(port) > 10):
        raise ChromeProfileError("debugging port must be an integer")
    try:
        value = int(port)
    except (TypeError, ValueError):
        raise ChromeProfileError(
            f"debugging port {port!r} is not an integer") from None
    if str(port).strip() != str(value) or not (1024 <= value <= 65535):
        raise ChromeProfileError(
            f"debugging port {port!r} out of range 1024-65535")
    return value


def _validate_dedicated_udd(dedicated_user_data_dir: Optional[str],
                            selection: ChromeProfileSelection) -> str:
    if not dedicated_user_data_dir:
        raise ChromeProfileError(
            "Dedicated fallback needs its own user-data dir.")
    lowered = str(dedicated_user_data_dir).lower().replace("\\", "/")
    if Path(str(dedicated_user_data_dir)).name.lower() in (
            "user data", "google-chrome", "chromium"):
        raise ChromeProfileError(
            "Dedicated fallback dir must not be a real Chrome "
            "User Data dir; refusing to mislabel the real "
            "profile as dedicated.")
    if "google/chrome/user data" in lowered or \
            "/chromium" in lowered:
        raise ChromeProfileError(
            "Dedicated fallback dir must not be the real Chrome "
            "User Data dir (or Chromium's); refusing to mislabel "
            "the real profile as dedicated.")
    real_udd = selection.user_data_dir or default_user_data_dir()
    if real_udd:
        try:
            ded_resolved = Path(dedicated_user_data_dir).resolve()
            real_resolved = Path(real_udd).resolve()
            # Equal OR nested inside the real User Data / a real
            # profile dir: either mislabels real-profile data as
            # the dedicated fallback.
            if ded_resolved == real_resolved or \
                    real_resolved in ded_resolved.parents:
                raise ChromeProfileError(
                    "Dedicated fallback dir is the real Chrome "
                    "User Data dir (or inside it); refusing.")
        except OSError as exc:
            # Equality with the real profile is UNKNOWN, not
            # proven different: refuse rather than mislabel.
            raise ChromeProfileError(
                "cannot verify dedicated fallback dir differs "
                f"from the real Chrome User Data dir "
                f"({type(exc).__name__}); refusing.") from exc
    return str(dedicated_user_data_dir)


def _validate_profile_directory(directory: Optional[str]) -> str:
    if not directory or not _PROFILE_DIR_RE.match(str(directory)):
        raise ChromeProfileError(
            f"Refusing profile directory {directory!r}: not a "
            "real Chrome profile directory name.")
    return str(directory)

def _validate_real_udd(udd) -> str:
    if not isinstance(udd, str) or not udd or len(udd) > 4096 or \
            any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in udd):
        raise ChromeProfileError(
            "Real Chrome User Data dir unknown; refusing.")
    if any(part.lower() == "chromium"
           for part in re.split(r"[\\/]+", udd)):
        raise ChromeProfileError(
            "User Data dir is Chromium's; refusing to mislabel "
            "it as the real Chrome profile.")
    return udd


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
    if not isinstance(start_url, str) or len(start_url) > 8192 or \
            start_url.startswith("-") or any(
                ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7f
                for ch in start_url) or not (
            start_url == "about:blank"
            or start_url.startswith(("http://", "https://"))):
        raise ChromeProfileError(
            "start_url must be http/https/about:blank, never a "
            "Chrome switch")
    if start_url != "about:blank":
        from friday.safety.web_fetch import literal_ssrf_refusal
        if literal_ssrf_refusal(start_url):
            raise ChromeProfileError(
                "start_url is a private/metadata target; refusing")
        from urllib.parse import urlsplit
        try:
            _parts = urlsplit(start_url)
            _port = _parts.port
        except ValueError:
            _parts, _port = None, None
        if _parts is None or not _parts.hostname or _parts.username \
                or _parts.password or _port == 0:
            raise ChromeProfileError(
                "start_url must carry a host and no embedded "
                "credentials")
    if selection.is_dedicated_fallback:
        if selection.explicit_fallback is not True:
            raise ChromeProfileError(
                f"{DEDICATED_LABEL} requires explicit opt-in.")
        udd = _validate_dedicated_udd(
            dedicated_user_data_dir, selection)
        directory = "Default"
        logger.warning("Launching %s", DEDICATED_LABEL)
    else:
        if not selection.user_data_dir or not selection.profile:
            raise ChromeProfileError(
                "No real Chrome profile resolved "
                f"({selection.label}); refusing to launch a "
                "substitute browser. Open Chrome once or select a "
                "profile in Settings.")
        udd = _validate_real_udd(selection.user_data_dir)
        directory = _validate_profile_directory(
            selection.profile.directory)
    return [
        chrome_exe,
        f"--user-data-dir={udd}",
        f"--profile-directory={directory}",
        f"--remote-debugging-port="
        f"{_validate_debugging_port(debugging_port)}",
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
        if selection.explicit_fallback is not True:
            raise ChromeProfileError(
                f"{DEDICATED_LABEL} requires explicit opt-in.")
        udd = _validate_dedicated_udd(
            dedicated_user_data_dir, selection)
        directory = "Default"
        logger.warning("Playwright launching %s", DEDICATED_LABEL)
    else:
        if not selection.user_data_dir or not selection.profile:
            raise ChromeProfileError(
                "No real Chrome profile resolved "
                f"({selection.label}); refusing to launch a "
                "substitute browser.")
        udd = _validate_real_udd(selection.user_data_dir)
        directory = _validate_profile_directory(
            selection.profile.directory)
    return {
        "user_data_dir": udd,
        "channel": "chrome",
        "executable_path": exe,
        "headless": headless is True,
        "args": [f"--profile-directory={directory}"],
    }
