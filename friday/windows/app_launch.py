"""Resolve a human app name to a real Windows launch target.

"Open Calculator" used to reach ShellExecute as the bare string
``calculator`` (no such executable), "Open File Explorer" was
refused for containing a space, and "brave"/"spotify"/"chrome"
only worked if Windows happened to resolve the bare name.  This
module is the missing resolution layer, generic for any profile:

1. well-known Windows apps map to their real executable names,
   protocol URIs and window/process identities;
2. executables are discovered, in order, from known install
   locations (environment-relative, never a hard-coded user path),
   PATH, the App Paths registry keys and Start Menu shortcuts;
3. unknown apps go through the same discovery by name, so any
   installed app JARVIS has never heard of still opens;
4. a name that resolves nowhere raises :class:`AppNotFound`
   (non-retryable) naming what was searched, instead of a bare
   ShellExecute failure retried three times.

Everything OS-touching is injectable (``exists``/``which``/
``registry_lookup``/``start_menu_roots``/``environ``) so VM tests
drive the exact resolution logic against a simulated Windows
install.  Launching itself stays behind the validated
ShellExecute path in :mod:`friday.windows.real_backends`.
"""
from __future__ import annotations

import logging
import math
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from friday.windows.uia import SurfaceUnavailable
from friday.exc_note import exc_note

log = logging.getLogger("jarvis.app_launch")

# Typed discovery diagnostics: absence vs unknown.
LAST_DISCOVERY_ERRORS: List[str] = []
LAST_WINDOW_LIST_ERROR = ""
LAST_FOREGROUND_ERROR = ""


def _exc_note(exc) -> str:
    return exc_note(exc)


def _note_discovery(errors, message):
    if errors is not None:
        errors.append(message)
    LAST_DISCOVERY_ERRORS.append(message)
    del LAST_DISCOVERY_ERRORS[:-20]
    log.warning("app discovery: %s", message)


class AppNotFound(SurfaceUnavailable):
    """The named app is not installed / not discoverable here.

    Retrying the identical launch cannot fix this, so executors
    must not burn attempts (or 20 seconds of UIA observation)
    re-trying it."""

    retryable = False


@dataclass(frozen=True)
class LaunchSpec:
    """One resolved launch: what to execute and how to prove it."""

    name: str                      # display name, e.g. "Spotify"
    target: str                    # exe path / protocol URI / folder
    kind: str = "exe"              # exe|protocol|shortcut|folder|path
    process_names: Tuple[str, ...] = ()
    title_hints: Tuple[str, ...] = ()
    source: str = ""               # how it was resolved (evidence)
    # Single validated launch parameter (shell folder for
    # Explorer, folder/document path for explorer.exe/notepad.exe).
    # Bare explorer.exe is the already-running shell: with no
    # argument it may open no window at all (text20 T01), so the
    # Explorer spec always carries an explicit shell-folder arg.
    argument: str = ""
    # AppUserModelID fragments for packaged (UWP) apps, whose
    # top-level window is owned by ApplicationFrameHost.exe and
    # only the child window carries the app's process/AUMID.
    aumid_hints: Tuple[str, ...] = ()


FRAME_HOST_PROCESS = "applicationframehost.exe"


@dataclass(frozen=True)
class WindowInfoLite:
    hwnd: int = 0
    title: str = ""
    pid: int = 0
    process: str = ""              # lower-case image name, may be ""
    # Packaged-app identity resolved through the frame host: the
    # child window's process/pid and the app's AUMID. Empty for
    # ordinary Win32 windows, where ``process`` is the identity.
    child_process: str = ""
    child_pid: int = 0
    aumid: str = ""
    foreground: bool = False
    minimized: bool = False
    # Physical screen rect (left, top, width, height) when the
    # enumerator could read it; () when unknown.  Cursor anchoring
    # uses it to point at the window that actually opened.
    rect: tuple = ()
    # Window-state read-back (crazy99): exact state for the
    # window_state judges.  Booleans are facts only when the
    # enumerator read them; responding/fullscreen stay None
    # (unknown) when unreadable instead of claiming healthy.
    maximized: bool = False
    cloaked: bool = False
    topmost: object = False         # True | False | None unknown
    responding: object = None       # True | False | None
    fullscreen: object = None       # True | False | None
    owner_hwnd: object = 0          # int; None = unreadable

    @property
    def app_process(self) -> str:
        """The process that identifies the *app* behind this
        window: the frame-host child for UWP, else the owner.
        A bare frame host with no resolved child identifies
        nothing (""), never "some UWP app"."""
        if isinstance(self.child_process, str) \
                and self.child_process:
            return self.child_process.lower()
        proc = self.process.lower() \
            if isinstance(self.process, str) else ""
        return "" if proc == FRAME_HOST_PROCESS else proc

    @property
    def is_frame_host(self) -> bool:
        return isinstance(self.process, str) \
            and self.process.lower() == FRAME_HOST_PROCESS


def resolve_window_identity(window: WindowInfoLite, *,
                            child_process: str = "",
                            child_pid: int = 0,
                            aumid: str = "") -> WindowInfoLite:
    """Attach frame-host child identity to a window record.
    Pure: enumeration supplies the child facts, tests fake them.
    Non-frame-host windows pass through unchanged."""
    if not window.is_frame_host:
        return window
    from dataclasses import replace
    pid = child_pid if isinstance(child_pid, int) \
        and not isinstance(child_pid, bool) and child_pid > 0 else 0
    return replace(
        window,
        child_process=child_process.lower()[:200]
        if isinstance(child_process, str) else "",
        child_pid=pid,
        aumid=aumid[:500] if isinstance(aumid, str) else "")


def _norm(raw: str) -> str:
    if not isinstance(raw, str):
        return ""
    text = " ".join(raw[:500].strip().lower().split())
    text = text.strip(" .!?\"'")
    for prefix in ("the ", "microsoft ", "windows ", "google "):
        if text.startswith(prefix) and prefix != "google ":
            text = text[len(prefix):]
    return text


# Spoken/typed name -> canonical key.  Generic product names only;
# nothing about a particular user or machine.
_ALIASES: Dict[str, str] = {
    "google chrome": "chrome",
    "chrome browser": "chrome",
    "brave browser": "brave",
    "microsoft edge": "edge",
    "edge browser": "edge",
    "mozilla firefox": "firefox",
    "file explorer": "explorer",
    "file manager": "explorer",
    "my file manager": "explorer",
    "windows explorer": "explorer",
    "explorer": "explorer",
    "this pc": "explorer",
    "my computer": "explorer",
    "windows calculator": "calculator",
    "calc": "calculator",
    "microsoft paint": "paint",
    "ms paint": "paint",
    "mspaint": "paint",
    "visual studio code": "vscode",
    "vs code": "vscode",
    "code": "vscode",
    "windows terminal": "terminal",
    "command prompt": "cmd",
    "task manager": "task manager",
    "windows settings": "settings",
    "spotify music": "spotify",
    "notepad++": "notepad++",
    # Launch ids other planners/routines emit (fast_steps): the
    # label layer must name the app, never the raw launch token.
    "msedge": "edge",
    "taskmgr": "task manager",
    "wt": "terminal",
    "winword": "word",
    "snippingtool": "snipping tool",
    "rusty files": "rustyfiles",
}


def canonical_app_name(raw: str) -> str:
    text = _norm(raw)
    if text in _ALIASES:
        return _ALIASES[text]
    # "spotify app", "brave browser" style suffixes.
    for suffix in (" app", " application", " browser", " desktop"):
        if text.endswith(suffix):
            base = text[:-len(suffix)].strip()
            return _ALIASES.get(base, base)
    return text


@dataclass(frozen=True)
class _KnownApp:
    display: str
    exe: str = ""                              # e.g. "brave.exe"
    protocol: str = ""                         # fallback URI
    processes: Tuple[str, ...] = ()
    titles: Tuple[str, ...] = ()
    # (environment variable, relative path) install candidates.
    locations: Tuple[Tuple[str, str], ...] = field(default_factory=tuple)
    aumids: Tuple[str, ...] = ()


_PF = "ProgramFiles"
_PF86 = "ProgramFiles(x86)"
_LAD = "LOCALAPPDATA"
_AD = "APPDATA"
_SYSROOT = "SystemRoot"

_KNOWN: Dict[str, _KnownApp] = {
    "spotify": _KnownApp(
        "Spotify", exe="Spotify.exe", protocol="spotify:",
        processes=("spotify.exe",), titles=("spotify",),
        locations=((_AD, r"Spotify\Spotify.exe"),
                   (_LAD, r"Microsoft\WindowsApps\Spotify.exe"),
                   (_LAD, r"Spotify\Spotify.exe"))),
    "chrome": _KnownApp(
        "Google Chrome", exe="chrome.exe",
        processes=("chrome.exe",), titles=("google chrome", "chrome"),
        locations=((_PF, r"Google\Chrome\Application\chrome.exe"),
                   (_PF86, r"Google\Chrome\Application\chrome.exe"),
                   (_LAD, r"Google\Chrome\Application\chrome.exe"))),
    "brave": _KnownApp(
        "Brave", exe="brave.exe",
        processes=("brave.exe",), titles=("brave",),
        locations=((_PF, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                   (_PF86, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                   (_LAD, r"BraveSoftware\Brave-Browser\Application\brave.exe"))),
    "edge": _KnownApp(
        "Microsoft Edge", exe="msedge.exe",
        processes=("msedge.exe",), titles=("microsoft edge", "edge"),
        locations=((_PF86, r"Microsoft\Edge\Application\msedge.exe"),
                   (_PF, r"Microsoft\Edge\Application\msedge.exe"))),
    "firefox": _KnownApp(
        "Firefox", exe="firefox.exe",
        processes=("firefox.exe",), titles=("firefox", "mozilla firefox"),
        locations=((_PF, r"Mozilla Firefox\firefox.exe"),
                   (_PF86, r"Mozilla Firefox\firefox.exe"))),
    "notepad": _KnownApp(
        "Notepad", exe="notepad.exe",
        processes=("notepad.exe",), titles=("notepad",),
        aumids=("microsoft.windowsnotepad",),
        locations=((_SYSROOT, r"System32\notepad.exe"),
                   (_SYSROOT, r"notepad.exe"),
                   (_LAD, r"Microsoft\WindowsApps\notepad.exe"))),
    "calculator": _KnownApp(
        "Calculator", exe="calc.exe", protocol="ms-calculator:",
        processes=("calculatorapp.exe", "calculator.exe", "calc.exe"),
        titles=("calculator",),
        aumids=("microsoft.windowscalculator",),
        locations=((_SYSROOT, r"System32\calc.exe"),)),
    "paint": _KnownApp(
        "Paint", exe="mspaint.exe", protocol="ms-paint:",
        processes=("mspaint.exe", "paint.exe"),
        aumids=("microsoft.paint",),
        titles=("paint",),
        locations=((_SYSROOT, r"System32\mspaint.exe"),
                   (_LAD, r"Microsoft\WindowsApps\mspaint.exe"))),
    "capcut": _KnownApp(
        "CapCut", exe="CapCut.exe",
        processes=("capcut.exe",),
        titles=("capcut",),
        locations=((_LAD, r"CapCut\Apps\CapCut.exe"),
                   (_LAD, r"Programs\CapCut\CapCut.exe"),
                   (_PF, r"CapCut\CapCut.exe"))),
    "rustyfiles": _KnownApp(
        "RustyFiles", exe="rustyfiles.exe",
        processes=("rustyfiles.exe",),
        titles=("rustyfiles",),
        locations=((_LAD, r"Programs\RustyFiles\rustyfiles.exe"),
                   (_PF, r"RustyFiles\rustyfiles.exe"))),
    "explorer": _KnownApp(
        "File Explorer", exe="explorer.exe",
        processes=("explorer.exe",),
        titles=("file explorer", "explorer", "this pc", "home"),
        locations=((_SYSROOT, r"explorer.exe"),)),
    "settings": _KnownApp(
        "Settings", protocol="ms-settings:",
        processes=("systemsettings.exe",), titles=("settings",),
        aumids=("windows.immersivecontrolpanel",)),
    "terminal": _KnownApp(
        "Windows Terminal", exe="wt.exe",
        processes=("windowsterminal.exe", "wt.exe"),
        aumids=("microsoft.windowsterminal",),
        titles=("windows terminal", "terminal", "powershell",
                "command prompt"),
        locations=((_LAD, r"Microsoft\WindowsApps\wt.exe"),)),
    "cmd": _KnownApp(
        "Command Prompt", exe="cmd.exe",
        processes=("cmd.exe",), titles=("command prompt",),
        locations=((_SYSROOT, r"System32\cmd.exe"),)),
    "powershell": _KnownApp(
        "PowerShell", exe="powershell.exe",
        processes=("powershell.exe", "pwsh.exe"),
        titles=("powershell",),
        locations=((_SYSROOT,
                    r"System32\WindowsPowerShell\v1.0\powershell.exe"),)),
    "task manager": _KnownApp(
        "Task Manager", exe="taskmgr.exe",
        processes=("taskmgr.exe",), titles=("task manager",),
        locations=((_SYSROOT, r"System32\taskmgr.exe"),)),
    "vscode": _KnownApp(
        "Visual Studio Code", exe="Code.exe",
        processes=("code.exe",), titles=("visual studio code",),
        locations=((_LAD, r"Programs\Microsoft VS Code\Code.exe"),
                   (_PF, r"Microsoft VS Code\Code.exe"))),
    "word": _KnownApp(
        "Word", exe="WINWORD.EXE", processes=("winword.exe",),
        titles=("word",)),
    "excel": _KnownApp(
        "Excel", exe="EXCEL.EXE", processes=("excel.exe",),
        titles=("excel",)),
    "powerpoint": _KnownApp(
        "PowerPoint", exe="POWERPNT.EXE", processes=("powerpnt.exe",),
        titles=("powerpoint",)),
    "outlook": _KnownApp(
        "Outlook", exe="OUTLOOK.EXE", processes=("outlook.exe",),
        titles=("outlook",)),
    "discord": _KnownApp(
        "Discord", exe="Discord.exe", processes=("discord.exe",),
        titles=("discord",),
        locations=((_LAD, r"Discord\Update.exe"),)),
    "whatsapp": _KnownApp(
        "WhatsApp", exe="WhatsApp.exe", processes=("whatsapp.exe",),
        titles=("whatsapp",),
        locations=((_LAD, r"WhatsApp\WhatsApp.exe"),
                   (_LAD, r"Microsoft\WindowsApps\WhatsApp.exe"))),
    "telegram": _KnownApp(
        "Telegram", exe="Telegram.exe", processes=("telegram.exe",),
        titles=("telegram",),
        locations=((_AD, r"Telegram Desktop\Telegram.exe"),)),
    "vlc": _KnownApp(
        "VLC", exe="vlc.exe", processes=("vlc.exe",),
        titles=("vlc",),
        locations=((_PF, r"VideoLAN\VLC\vlc.exe"),
                   (_PF86, r"VideoLAN\VLC\vlc.exe"))),
    "snipping tool": _KnownApp(
        "Snipping Tool", exe="SnippingTool.exe",
        protocol="ms-screenclip:",
        processes=("snippingtool.exe", "screenclippinghost.exe"),
        aumids=("microsoft.screensketch",),
        titles=("snipping tool",),
        locations=((_SYSROOT, r"System32\SnippingTool.exe"),)),
    "photos": _KnownApp(
        "Photos", protocol="ms-photos:",
        processes=("microsoft.photos.exe", "photos.exe"),
        titles=("photos",),
        aumids=("microsoft.windows.photos",)),
    "store": _KnownApp(
        "Microsoft Store", protocol="ms-windows-store:",
        processes=("winstore.app.exe",), titles=("microsoft store",),
        aumids=("microsoft.windowsstore",)),
    "microsoft store": _KnownApp(
        "Microsoft Store", protocol="ms-windows-store:",
        processes=("winstore.app.exe",), titles=("microsoft store",),
        aumids=("microsoft.windowsstore",)),
}

KNOWN_FOLDERS = {
    "desktop": "Desktop", "documents": "Documents",
    "downloads": "Downloads", "download": "Downloads",
    "pictures": "Pictures", "music": "Music", "videos": "Videos",
    "home": "", "user folder": "",
}


def display_name(raw: str) -> str:
    key = canonical_app_name(raw)
    known = _KNOWN.get(key)
    if known:
        return known.display
    if key in KNOWN_FOLDERS and KNOWN_FOLDERS[key]:
        return KNOWN_FOLDERS[key]
    return " ".join(w.capitalize() for w in key.split()) \
        or (raw[:200] if isinstance(raw, str) else "")


def known_display_name(raw: str) -> Optional[str]:
    """Display name only when ``raw`` is a recognised app, folder
    or launch id; None for unknown names, whose own casing the
    caller should preserve ("YouTube", a person's name, ...)."""
    text = str(raw or "").strip()
    if not text:
        return None
    if ":" in text and "\\" not in text and "/" not in text:
        # Allowlisted app protocol (ms-calculator:, spotify:, ...).
        if protocol_allowed(text):
            return spec_for_protocol(text).name
        return None
    key = canonical_app_name(text)
    known = _KNOWN.get(key)
    if known:
        return known.display
    if key in KNOWN_FOLDERS:
        return KNOWN_FOLDERS[key] or "Home"
    return None


# App roles a profile can prefer a different app for
# (apps.file_manager / apps.browser / apps.media_player /
# apps.text_editor).  Generic role words resolve to the profile's
# chosen app; an explicitly named app keeps its own name, except
# the file-manager role, where the desktop surface redirects
# Explorer/folder tasks to the preferred manager -- labels must
# mirror that redirect or they lie about what is opening
# (text20 T01: RustyFiles opened, cursor said "Opening explorer").
APP_ROLES = ("file_manager", "browser", "media_player",
             "text_editor")
_GENERIC_ROLE_TARGETS: Dict[str, str] = {
    "file manager": "file_manager",
    "my file manager": "file_manager",
    "browser": "browser",
    "web browser": "browser",
    "my browser": "browser",
    "media player": "media_player",
    "music app": "media_player",
    "music player": "media_player",
    "my music app": "media_player",
    "text editor": "text_editor",
    "my text editor": "text_editor",
    "editor": "text_editor",
}
_ROLE_APPS: Dict[str, str] = {
    "chrome": "browser", "brave": "browser", "edge": "browser",
    "firefox": "browser",
    "spotify": "media_player", "vlc": "media_player",
    "notepad": "text_editor", "notepad++": "text_editor",
}


def app_role(raw: str) -> Optional[str]:
    """Profile-preference role for an open target, or None."""
    text = _norm(raw)
    if text in _GENERIC_ROLE_TARGETS:
        return _GENERIC_ROLE_TARGETS[text]
    key = canonical_app_name(text)
    if key == "explorer" or key in KNOWN_FOLDERS:
        return "file_manager"
    return _ROLE_APPS.get(key)


def is_generic_role_target(raw: str) -> bool:
    return _norm(raw) in _GENERIC_ROLE_TARGETS


def _edit_distance(a: str, b: str) -> int:
    """Damerau (optimal string alignment) distance: a swapped
    pair of letters is one typo, not two."""
    rows = [[j for j in range(len(b) + 1)]]
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            row.append(min(rows[-1][j] + 1, row[j - 1] + 1,
                           rows[-1][j - 1] + cost))
            if i > 1 and j > 1 and ca == b[j - 2] \
                    and a[i - 2] == cb:
                row[j] = min(row[j], rows[-2][j - 2] + 1)
        rows.append(row)
    return rows[-1][-1]


def near_miss_app(raw: str, extra=()) -> Optional[str]:
    """Canonical name when ``raw`` is a unique typo of a known
    app/folder/role (or of an ``extra`` name the caller knows,
    e.g. a site), else None.

    A misspelled app name must never reach the shell as a guess:
    callers either open the corrected app or refuse to the
    planner.  Exact names return None (not a miss), genuinely
    unknown names return None (installed-app discovery owns
    those), and an ambiguous near-miss returns None rather than
    picking one.  Short names never correct: at four letters a
    one-edit neighbour is as likely a different real app.
    """
    if not isinstance(raw, str) or len(raw) > 200:
        return None
    text = _norm(raw)
    squashed = text.replace(" ", "")
    if len(squashed) < 5 or len(squashed) > 100 \
            or not squashed.isalnum():
        return None
    vocab: Dict[str, str] = {}
    for key in _KNOWN:
        vocab[key.replace(" ", "")] = key
    for alias, key in _ALIASES.items():
        vocab.setdefault(alias.replace(" ", ""), key)
    for key in KNOWN_FOLDERS:
        vocab.setdefault(key.replace(" ", ""), key)
    for key in _GENERIC_ROLE_TARGETS:
        vocab.setdefault(key.replace(" ", ""), key)
    extras = extra if isinstance(
        extra, (list, tuple, set, frozenset)) else ()
    for name in list(extras)[:200]:
        if not isinstance(name, str) or len(name) > 200:
            continue
        name = _norm(name)
        if name:
            vocab.setdefault(name.replace(" ", ""), name)
    if squashed in vocab:
        return None
    scored = []
    for cand, canonical in vocab.items():
        if cand[0] != squashed[0]:
            continue
        dist = _edit_distance(squashed, cand)
        # A truncated name ("youtub", "calculat") is a typo
        # class of its own: prefix with at most two letters
        # missing counts even when plain distance is 2 on a
        # short name.
        truncated = cand.startswith(squashed) \
            and len(cand) - len(squashed) <= 2
        limit = 1 if len(squashed) <= 5 else 2
        if dist == 2 and squashed[:3] != cand[:3]:
            continue    # two edits need a shared stem, not luck
        if dist <= limit or truncated:
            scored.append((0 if truncated and dist > limit
                           else dist, canonical))
    if not scored:
        return None
    scored.sort()
    if len(scored) > 1 and scored[0][0] == scored[1][0] \
            and scored[0][1] != scored[1][1]:
        return None     # ambiguous: planner/clarify, never guess
    return scored[0][1]


def normalize_preferred_apps(preferred) -> Dict[str, str]:
    """{role: app name} from a profile mapping; accepts bare role
    keys and ``apps.<role>`` setting keys, drops empties/unknowns."""
    out: Dict[str, str] = {}
    if not isinstance(preferred, dict):
        return out
    for key, value in list(preferred.items())[:64]:
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        role = key.strip().lower()
        if role.startswith("apps."):
            role = role[len("apps."):]
        name = value.strip()[:200]
        if role in APP_ROLES and name:
            out[role] = name
    return out


def _preferred_display(name: str) -> str:
    """Profile app name as shown to the user: canonical display
    for known apps, the profile's own casing otherwise."""
    return known_display_name(name) or name.strip()


def resolved_display_name(raw: str, preferred_apps=None) -> str:
    """The display name of what will actually open for ``raw``
    under the profile's preferred apps.

    Folder targets keep the folder name (the caller may add
    "in <preferred manager>"); Explorer/file-manager targets
    name the preferred manager when one is set; generic role
    targets ("browser", "music app") name the preferred app;
    explicitly named apps name themselves, canonically
    (calc -> Calculator, msedge -> Microsoft Edge)."""
    text = str(raw or "").strip()
    if not text:
        return ""
    prefs = normalize_preferred_apps(preferred_apps)
    role = app_role(text)
    key = canonical_app_name(text)
    if role and role in prefs and (
            role == "file_manager"
            or is_generic_role_target(text)):
        # Generic role words first: "music app" canonicalises
        # to the Music folder, but it means the media player.
        if is_generic_role_target(text):
            return _preferred_display(prefs[role])
        if key in KNOWN_FOLDERS:
            folder = KNOWN_FOLDERS[key] or "Home"
            return f"{folder} in {_preferred_display(prefs[role])}"
        return _preferred_display(prefs[role])
    known = known_display_name(text)
    if known:
        return known
    if "\\" in text or "/" in text:
        return Path(text.replace("\\", "/")).name or text
    return text


def _default_registry_lookup(
        exe_name: str,
        errors: Optional[List[str]] = None) -> Optional[str]:
    """App Paths registry: how Windows itself resolves bare exe
    names for installed apps (chrome.exe, brave.exe, ...)."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError as exc:
        _note_discovery(
            errors,
            f"registry unavailable for {exe_name}: "
            + _exc_note(exc))
        return None
    sub = (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\\"
           + exe_name)
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, sub) as handle:
                value, _kind = winreg.QueryValueEx(handle, None)
                if value:
                    return str(value).strip().strip('"')
        except FileNotFoundError:
            continue  # hive key absent: proven not there
        except OSError as exc:
            _note_discovery(
                errors,
                f"registry lookup {exe_name} failed: "
                + _exc_note(exc))
            continue
    return None


def _start_menu_roots(environ: Dict[str, str]) -> List[Path]:
    roots = []
    for var in ("APPDATA", "ProgramData"):
        base = environ.get(var)
        if base:
            roots.append(Path(base) / "Microsoft" / "Windows"
                         / "Start Menu" / "Programs")
    return roots


def _find_shortcut(names: Sequence[str], roots: Sequence[Path],
                   *, limit: int = 4000,
                   errors: Optional[List[str]] = None
                   ) -> Optional[str]:
    wanted = {_norm(n) for n in names if n}
    seen = 0
    for root in roots:
        try:
            if not Path(root).is_dir():
                continue
            for path in Path(root).rglob("*.lnk"):
                seen += 1
                if seen > limit:
                    _note_discovery(
                        errors,
                        "shortcut search truncated at "
                        f"{limit} entries; absence unproven")
                    return None
                if _norm(path.stem) in wanted:
                    return str(path)
        except OSError as exc:
            _note_discovery(
                errors,
                "shortcut search failed: " + _exc_note(exc))
            continue
    return None


def _scan_install_roots(exe_name: str, environ: Dict[str, str],
                        exists: Callable[[str], bool],
                        errors: Optional[List[str]] = None
                        ) -> Optional[str]:
    """Bounded scan of the usual per-user/machine install roots
    for ``<name>.exe`` one or two levels down (LocalAppData\\Programs
    style layouts).  Never a whole-disk crawl."""
    roots = []
    for var, rel in ((_LAD, "Programs"), (_LAD, ""),
                     (_AD, ""), (_PF, ""), (_PF86, "")):
        base = environ.get(var)
        if base:
            roots.append(Path(base) / rel if rel else Path(base))
    seen = 0
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for pattern in (f"*/{exe_name}", f"*/*/{exe_name}"):
                for hit in root.glob(pattern):
                    seen += 1
                    if seen > 4000:
                        _note_discovery(
                            errors,
                            "install-root scan truncated at 4000 "
                            "entries; absence unproven")
                        return None
                    if exists(str(hit)) is True:
                        return str(hit)
        except OSError as exc:
            _note_discovery(
                errors,
                f"install-root scan {exe_name} failed: "
                + _exc_note(exc))
            continue
    return None


def resolve_app(raw: str, *,
                environ: Optional[Dict[str, str]] = None,
                exists: Optional[Callable[[str], bool]] = None,
                which: Optional[Callable[[str], Optional[str]]] = None,
                registry_lookup: Optional[
                    Callable[[str], Optional[str]]] = None,
                start_menu_roots: Optional[Sequence[Path]] = None,
                scan: bool = True) -> LaunchSpec:
    """Resolve ``raw`` (``"calculator"``, ``"File Explorer"``,
    ``"some installed app"``) to a launchable target.

    Raises :class:`AppNotFound` when nothing installed matches;
    the message names the places searched so the failure is
    actionable instead of a bare ShellExecute code."""
    if environ is not None and not isinstance(environ, dict):
        raise AppNotFound("refusing malformed environment")
    env = {k: v for k, v in dict(
        os.environ if environ is None else environ).items()
        if isinstance(k, str) and isinstance(v, str)
        and len(v) <= 4096}
    exists = exists or os.path.exists
    which = which or shutil.which
    registry_lookup = registry_lookup or _default_registry_lookup
    key = canonical_app_name(raw)
    if not key or len(key) > 200 \
            or any(ch in key for ch in '\\/<>|&;`"') \
            or any(ord(ch) < 0x20 for ch in key):
        shown = raw[:80] if isinstance(raw, str) \
            else type(raw).__name__
        raise AppNotFound(f"refusing app name {shown!r}")
    known = _KNOWN.get(key)
    display = known.display if known else display_name(raw)
    exe = known.exe if known else ""
    processes = known.processes if known else ()
    titles = known.titles if known else (key,)
    searched: List[str] = []
    discovery_errors: List[str] = []

    def safe_exists(candidate: str) -> bool:
        try:
            # Only exactly True proves existence; "false"/1 from
            # a corrupt probe is unknown, not installed.
            return exists(candidate) is True
        except Exception as exc:
            discovery_errors.append(
                f"exists check failed: {_exc_note(exc)}")
            return False

    def spec(target: str, kind: str, source: str) -> LaunchSpec:
        if discovery_errors:
            source += (" (discovery partial: "
                       + "; ".join(discovery_errors) + ")")
        procs = processes
        if target.lower().endswith(".exe"):
            # The discovered binary is ground truth: a renamed /
            # versioned / shortcut-resolved exe whose image name
            # differs from the known-app table must still
            # identity-match its own window.
            base = Path(target.replace("\\", "/")).name.lower()
            if base and base not in procs:
                procs = tuple(procs) + (base,)
        argument = ("shell:MyComputerFolder"
                    if key == "explorer" else "")
        return LaunchSpec(display, target, kind, procs, titles,
                          source, argument,
                          known.aumids if known else ())

    # 1. Known install locations (environment-relative).
    if known:
        for var, rel in known.locations:
            base = env.get(var)
            if not base:
                continue
            candidate = str(Path(base) / Path(rel.replace("\\", "/")))
            searched.append(candidate)
            if safe_exists(candidate):
                return spec(candidate, "exe", f"install location {var}")
    # 2. PATH (System32 apps: notepad/calc/mspaint/explorer, wt...).
    for candidate_name in filter(None, (exe, key,
                                        key.replace(" ", "") + ".exe",
                                        key + ".exe")):
        searched.append(f"PATH:{candidate_name}")
        try:
            found = which(candidate_name)
        except Exception as exc:
            discovery_errors.append(
                f"PATH lookup {candidate_name} failed: "
                + _exc_note(exc))
            continue
        if isinstance(found, str) and found.strip() \
                and len(found) <= 4096:
            return spec(found, "exe", "PATH")
    # 3. App Paths registry.
    for candidate_name in filter(None, (exe, key.replace(" ", "")
                                        + ".exe")):
        searched.append(f"App Paths:{candidate_name}")
        try:
            found = registry_lookup(candidate_name)
        except Exception as exc:
            discovery_errors.append(
                f"registry lookup {candidate_name} failed: "
                + _exc_note(exc))
            continue
        if isinstance(found, str) and found.strip() \
                and len(found) <= 4096 and safe_exists(found):
            return spec(found, "exe", "App Paths registry")
    # 4. Start Menu shortcut by display/name.
    roots = (list(start_menu_roots) if start_menu_roots is not None
             else _start_menu_roots(env))
    if roots:
        searched.append("Start Menu shortcuts")
        shortcut = _find_shortcut(
            [display, key, raw], roots,
            errors=discovery_errors)
        if isinstance(shortcut, str) and shortcut:
            return spec(shortcut, "shortcut", "Start Menu shortcut")
    # 5. Bounded install-root scan for unknown apps.
    if scan is True and not known:
        exe_name = key.replace(" ", "") + ".exe"
        searched.append(f"install roots:{exe_name}")
        found = _scan_install_roots(
            exe_name, env, safe_exists,
            errors=discovery_errors)
        if isinstance(found, str) and found:
            return spec(found, "exe", "install-root scan")
    # 6. Registered protocol fallback (Store apps etc.).  The
    #    launch + window poll still verifies; an unregistered
    #    protocol fails honestly at ShellExecute.
    if known and known.protocol:
        return spec(known.protocol, "protocol",
                    "registered protocol (no exe discovered)")
    raise AppNotFound(
        f"couldn't find {display} installed on this PC "
        f"(searched {', '.join(searched[:6])}"
        f"{', ...' if len(searched) > 6 else ''})"
        + ("; discovery partial: "
           + "; ".join(discovery_errors)
           if discovery_errors else "")
        + "; check the name or install it first")


def preferred_file_manager(preferred_apps) -> str:
    """Profile's chosen file manager name, or "".

    Accepts {"file_manager": X}, {"apps.file_manager": X} or a
    bare string.  Generic/explicit Explorer names are the
    default, not a preference, and return "".
    """
    value = None
    if isinstance(preferred_apps, dict):
        value = preferred_apps.get("file_manager") or \
            preferred_apps.get("apps.file_manager")
    elif isinstance(preferred_apps, str):
        value = preferred_apps
    if not isinstance(value, str) or not value.strip() \
            or len(value) > 200:
        return ""
    name = value.strip()
    # A profile value is a program NAME, never a path or a
    # command line (files25): "../../evil" was accepted and
    # spawned, "RustyFiles.exe" produced the identity
    # rustyfiles.exe.exe that no window ever matches, and
    # "explorer.exe" escaped the default-manager check.
    if any(c in name for c in '/\\:;|<>\"`$%^*?=') or \
            ".." in name or any(
                ord(c) < 0x20 or ord(c) == 0x7F for c in name):
        return ""
    if name.lower().endswith(".exe"):
        name = name[:-4].strip()
    if not name or name.endswith("."):
        return ""
    if _norm(name) in ("explorer", "file explorer",
                       "windows explorer", "file manager",
                       "my file manager", "this pc"):
        return ""
    return name


def resolve_folder(raw: str, *,
                   home: Optional[Path] = None,
                   preferred_apps=None) -> Optional[LaunchSpec]:
    """Known-folder name -> folder launch spec, or None.

    With a profile-preferred file manager (e.g. RustyFiles)
    the spec's process/title identity is that manager, never
    a hardcoded Explorer identity the proof then hunts for.
    """
    key = _norm(raw)
    for suffix in (" folder", " directory"):
        if key.endswith(suffix):
            key = key[:-len(suffix)].strip()
    if key not in KNOWN_FOLDERS:
        return None
    folder = KNOWN_FOLDERS[key]
    if home is not None:
        path = Path(home) / folder if folder else Path(home)
    elif folder:
        from friday.windows.shell import known_folder
        path = known_folder(folder)
    else:
        path = Path(os.path.expanduser("~"))
    display = folder or "Home"
    manager = preferred_file_manager(preferred_apps)
    if manager:
        key = canonical_app_name(manager)
        known = _KNOWN.get(key)
        exe = (known.exe if known and known.exe else
               key.replace(" ", "") + ".exe")
        return LaunchSpec(
            display, str(path), "folder", (exe.lower(),),
            (display.lower(), manager.lower()),
            f"known folder via profile file manager {manager}",
            str(path))
    return LaunchSpec(display, str(path), "folder",
                      ("explorer.exe",),
                      (display.lower(), "file explorer"),
                      "known folder", str(path))


# Protocols a launch may use directly.  Narrow on purpose: an
# arbitrary scheme from a model plan is still refused upstream.
ALLOWED_PROTOCOLS = (
    "ms-settings:", "ms-calculator:", "ms-paint:", "ms-photos:",
    "ms-windows-store:", "ms-screenclip:", "spotify:",
)
_SPOTIFY_URI = re.compile(
    r"^spotify:(?:search:|track:|album:|artist:|playlist:)?"
    r"[^\\s\"<>|&;`]*$", re.IGNORECASE)


def protocol_allowed(target: str) -> bool:
    low = str(target or "").strip().lower()
    if low.startswith("spotify:"):
        return bool(_SPOTIFY_URI.match(low))
    if low.startswith("ms-settings:"):
        # Known settings pages only (ms-settings:evil refused).
        if low == "ms-settings:":
            return True
        from friday.windows.shell import SETTINGS_PAGES
        return low in SETTINGS_PAGES.values()
    # Built-in app protocols: bare URI only, no smuggled payload.
    return low in ("ms-calculator:", "ms-paint:", "ms-photos:",
                   "ms-windows-store:", "ms-screenclip:")


def _is_explorer_spec(spec: LaunchSpec) -> bool:
    return spec.name == "File Explorer" or spec.kind == "folder"


def _window_matches_identity(spec: LaunchSpec,
                             win: WindowInfoLite) -> bool:
    """Process/AUMID identity match, frame-host aware: a UWP
    window matches by its child process or AUMID, never by the
    frame host itself (every packaged app shares that owner)."""
    app = win.app_process
    if app and app in spec.process_names:
        return True
    aumid = win.aumid.lower() if isinstance(win.aumid, str) else ""
    return bool(aumid) and any(
        isinstance(hint, str) and hint and hint.lower() in aumid
        for hint in spec.aumid_hints)


def match_window(spec: LaunchSpec,
                 windows: Sequence[WindowInfoLite]
                 ) -> Optional[WindowInfoLite]:
    """Best visible window proving ``spec`` is open: app identity
    (process, frame-host child process, or AUMID) first, then a
    title hint.  Explorer is special: its process is always
    running (the shell), so only a real folder window proves it
    -- the shell desktop ("Program Manager") and a third-party
    file manager's window (rustyfiles on the text20 PC) never do,
    whatever their titles say.

    Title-only matching is fenced: a window whose app identity is
    known and is a *different* app (a browser tab titled
    "Calculator", another UWP app in its frame) never matches on
    title alone. Title still proves identity when the process is
    unknown or the window is an unresolved frame host whose title
    is the app's own (the frame title is set by the packaged app
    itself) -- that is the Calculator window on the smoke PC,
    owned by ApplicationFrameHost with title "Calculator"."""
    if not isinstance(windows, (list, tuple)):
        return None
    windows = [w for w in list(windows)[:1000]
               if isinstance(w, WindowInfoLite)]
    titled = [w for w in windows
              if isinstance(w.title, str) and w.title.strip()]

    def _area(win):
        try:
            if isinstance(win.rect, (tuple, list)) \
                    and len(win.rect) == 4 and all(
                        isinstance(v, (int, float))
                        and not isinstance(v, bool)
                        and math.isfinite(float(v))
                        for v in win.rect):
                return max(0.0, float(win.rect[2])) * max(
                    0.0, float(win.rect[3]))
        except Exception as exc:
            log.debug("window area unreadable: %s", _exc_note(exc))
        return 0.0

    def _rank(win):
        # Reuse the best existing window, not merely the first
        # in z-order: a foreground, non-minimised, large window
        # is the surface the user is actually looking at, while
        # a minimised duplicate behind it would need restoring
        # and proves less.  Stable for ties (z-order kept).
        # Only exactly True is foreground/minimised; corrupt
        # flags never promote a window in the ranking.
        return (win.foreground is True,
                win.minimized is False, _area(win))

    if _is_explorer_spec(spec):
        for win in sorted(titled, key=_rank, reverse=True):
            if isinstance(win.process, str) \
                    and win.process.lower() == "explorer.exe" and \
                    win.title.strip().lower() != "program manager":
                if spec.kind == "folder" and not any(
                        hint and hint in win.title.lower()
                        for hint in spec.title_hints):
                    continue
                return win
    if not _is_explorer_spec(spec):
        identity = [w for w in titled
                    if _window_matches_identity(spec, w)]
        if identity:
            return max(identity, key=_rank)
        # Untitled identity: custom-drawn / WebView main windows
        # can set their title late (or sit behind a what's-new
        # dialog) while their process is exactly right.  Title
        # hints stay titled-only; untitled candidates must be
        # non-minimised with a real surface area (splash/helper
        # guard), and titled identity above always wins.
        untitled = []
        for win in windows:
            if (isinstance(win.title, str) and win.title.strip()) \
                    or win.minimized is not False:
                continue
            if not _window_matches_identity(spec, win):
                continue
            if _area(win) >= 20000:
                untitled.append(win)
        if untitled:
            return max(untitled, key=_rank)
    for hint in spec.title_hints:
        if not isinstance(hint, str) or not hint:
            continue
        for win in sorted(titled, key=_rank, reverse=True):
            if hint not in win.title.lower():
                continue
            if _is_explorer_spec(spec):
                if isinstance(win.process, str) and win.process and \
                        win.process.lower() != "explorer.exe":
                    continue
                if win.title.strip().lower() == "program manager":
                    continue
                return win
            app = win.app_process
            if app and spec.process_names and \
                    app not in spec.process_names:
                continue  # known different app; title is content
            if isinstance(win.aumid, str) and win.aumid \
                    and spec.aumid_hints and not any(
                        isinstance(h, str) and h
                        and h.lower() in win.aumid.lower()
                        for h in spec.aumid_hints):
                continue  # resolved UWP identity is another app
            return win
    return None


def match_new_window(spec: LaunchSpec,
                     windows: Sequence[WindowInfoLite],
                     before: Sequence[WindowInfoLite]
                     ) -> Optional[WindowInfoLite]:
    """A window that was not there before the launch (new hwnd)
    and matches ``spec``.  This is the Explorer proof: explorer.exe
    is always running as the shell and an old folder window may
    already be open, so only a *new* explorer.exe window shows the
    launch actually opened one."""
    def _hwnd(w):
        return w.hwnd if isinstance(w, WindowInfoLite) \
            and isinstance(w.hwnd, int) \
            and not isinstance(w.hwnd, bool) and w.hwnd > 0 else 0
    seen = {_hwnd(w) for w in before if _hwnd(w)} \
        if isinstance(before, (list, tuple)) else set()
    fresh = [w for w in windows
             if _hwnd(w) and _hwnd(w) not in seen] \
        if isinstance(windows, (list, tuple)) else []
    return match_window(spec, fresh)


def list_windows_ctypes(
        errors: Optional[List[str]] = None
        ) -> List[WindowInfoLite]:
    """Visible top-level windows via user32 (no pywin32 needed).

    Packaged (UWP) windows are owned by ApplicationFrameHost.exe;
    their identity is resolved through the child window (the app
    process) and its AppUserModelID, so "Calculator" reports
    child_process=calculatorapp.exe instead of the shared frame
    host every UWP app hides behind.

    Returns [] off Windows or on any failure; callers treat that
    as "cannot verify by window", never as proof of success.
    ``errors``/LAST_WINDOW_LIST_ERROR distinguish a failed or
    partial enumeration from a proven empty desktop."""
    global LAST_WINDOW_LIST_ERROR
    if sys.platform != "win32":
        LAST_WINDOW_LIST_ERROR = (
            "window enumeration unavailable off Windows")
        if errors is not None:
            errors.append(LAST_WINDOW_LIST_ERROR)
        return []
    dropped = []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        windows: List[WindowInfoLite] = []
        foreground = user32.GetForegroundWindow()
        if not foreground:
            dropped.append(
                "foreground window unknown (none reported)")

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                            wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            try:
                visible = user32.IsWindowVisible(hwnd)
                if not (visible is True or (isinstance(visible, int)
                        and not isinstance(visible, bool)
                        and visible == 1)):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                title = ""
                if length > 0:
                    capped = min(int(length), 4096)
                    if int(length) > capped:
                        dropped.append(
                            "window title truncated at 4096")
                    buf = ctypes.create_unicode_buffer(capped + 1)
                    user32.GetWindowTextW(hwnd, buf, capped + 1)
                    title = buf.value.strip()
                # Untitled windows are kept when identity/rect
                # resolve below: a custom-drawn main window
                # behind a what's-new dialog may have no title
                # yet, and dropping it made a present app
                # unmatchable (false SurfaceUnavailable).
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(
                    hwnd, ctypes.byref(pid))
                process = _process_image(kernel32, int(pid.value))
                rect = ()
                try:
                    class _R(ctypes.Structure):
                        _fields_ = [("l", ctypes.c_long),
                                    ("t", ctypes.c_long),
                                    ("r", ctypes.c_long),
                                    ("b", ctypes.c_long)]
                    _rect = _R()
                    if user32.GetWindowRect(hwnd,
                                            ctypes.byref(_rect)):
                        rect = (_rect.l, _rect.t,
                                _rect.r - _rect.l,
                                _rect.b - _rect.t)
                except Exception as exc:
                    dropped.append(
                        "window rect unreadable: "
                        + _exc_note(exc))
                    rect = ()
                win = WindowInfoLite(
                    int(hwnd), title, int(pid.value), process,
                    foreground=bool(hwnd == foreground),
                    minimized=user32.IsIconic(hwnd) == 1,
                    rect=rect,
                    maximized=user32.IsZoomed(hwnd) == 1,
                    cloaked=_is_cloaked_ctypes(hwnd),
                    topmost=_is_topmost_ctypes(user32, hwnd),
                    responding=_is_responding_ctypes(
                        user32, hwnd),
                    owner_hwnd=_owner_hwnd_ctypes(
                        user32, hwnd))
                if win.is_frame_host:
                    child_pid, child_process = _frame_child(
                        user32, kernel32, hwnd, int(pid.value))
                    win = resolve_window_identity(
                        win, child_process=child_process,
                        child_pid=child_pid,
                        aumid=_aumid_of(kernel32, child_pid))
                if not title:
                    area = 0
                    if rect and len(rect) == 4:
                        area = max(0, rect[2]) * max(0, rect[3])
                    if not (win.process or win.child_process) \
                            or area < 20000 or win.minimized:
                        return True
                if len(windows) >= 1000:
                    dropped.append(
                        "window enumeration truncated at 1000; "
                        "absence unproven")
                    return False
                windows.append(win)
            except Exception as exc:
                dropped.append(
                    "window dropped from enumeration: "
                    + _exc_note(exc))
            return True

        if not user32.EnumWindows(_cb, 0):
            dropped.append(
                "EnumWindows refused; list may be partial")
        LAST_WINDOW_LIST_ERROR = "; ".join(dropped)
        if errors is not None:
            errors.extend(dropped)
        if dropped:
            log.warning("window enumeration partial: %s",
                        LAST_WINDOW_LIST_ERROR)
        return windows
    except Exception as exc:
        LAST_WINDOW_LIST_ERROR = (
            "window enumeration failed: " + _exc_note(exc))
        if errors is not None:
            errors.append(LAST_WINDOW_LIST_ERROR)
        log.warning("%s", LAST_WINDOW_LIST_ERROR)
        return []


def _is_cloaked_ctypes(hwnd) -> bool:
    """DWMWA_CLOAKED: window on another virtual desktop.
    Unknown reads cloaked (fail-closed, matching
    real_backends._is_cloaked): a window we cannot prove is
    on this desktop is never clicked/verified here."""
    try:
        import ctypes
        value = ctypes.c_int(0)
        result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))
        if result not in (0, None):
            return True
        return value.value != 0
    except Exception:
        return True


def _is_topmost_ctypes(user32, hwnd):
    """True/False, or None when unreadable: unknown topmost
    must not claim the normal band (occlusion judges treat
    None as not-proven-topmost, z-order still applies)."""
    try:
        # GWL_EXSTYLE = -20, WS_EX_TOPMOST = 0x8.  64-bit
        # handles need GetWindowLongPtrW where present.
        getter = getattr(user32, "GetWindowLongPtrW", None) \
            or user32.GetWindowLongW
        return bool(int(getter(hwnd, -20)) & 0x8)
    except Exception:
        return None


def _is_responding_ctypes(user32, hwnd):
    try:
        # IsHungAppWindow: True only for a proven hung window.
        return user32.IsHungAppWindow(hwnd) != 1
    except Exception:
        return None


def _owner_hwnd_ctypes(user32, hwnd):
    """Owner hwnd, 0 for proven ownerless, None unreadable:
    an owned dialog must not claim top-level on a failed read."""
    try:
        owner = user32.GetWindow(hwnd, 4)  # GW_OWNER
        return int(owner) if owner else 0
    except Exception:
        return None


LAST_MONITOR_LIST_ERROR = ""


def list_monitors_ctypes(errors=None):
    """Monitors via user32 EnumDisplayMonitors (no pywin32).

    Returns judge-shaped dicts: xywh ``rect``/``work_area``
    (taskbar excluded), ``dpi``, ``primary``, ``name``.
    [] off Windows or on failure, with the reason in
    ``errors``/LAST_MONITOR_LIST_ERROR: no monitors means
    placement is unverified, never assumed primary."""
    global LAST_MONITOR_LIST_ERROR
    if sys.platform != "win32":
        LAST_MONITOR_LIST_ERROR = (
            "monitor enumeration unavailable off Windows")
        if errors is not None:
            errors.append(LAST_MONITOR_LIST_ERROR)
        return []
    dropped = []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        class _Rect(ctypes.Structure):
            _fields_ = [("l", ctypes.c_long),
                        ("t", ctypes.c_long),
                        ("r", ctypes.c_long),
                        ("b", ctypes.c_long)]

        class _MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD),
                        ("rcMonitor", _Rect),
                        ("rcWork", _Rect),
                        ("dwFlags", wintypes.DWORD),
                        ("szDevice", wintypes.WCHAR * 32)]

        monitors = []

        @ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
            ctypes.POINTER(_Rect), wintypes.LPARAM)
        def _cb(hmon, _dc, _rect, _lparam):
            try:
                info = _MonitorInfo()
                info.cbSize = ctypes.sizeof(_MonitorInfo)
                if not user32.GetMonitorInfoW(
                        hmon, ctypes.byref(info)):
                    dropped.append(
                        "monitor info unreadable; "
                        "coordinate space partial")
                    return True
                def xywh(r):
                    return (r.l, r.t, r.r - r.l, r.b - r.t)
                dpi = None
                try:
                    dpi_x = wintypes.UINT(0)
                    dpi_y = wintypes.UINT(0)
                    # MDT_EFFECTIVE_DPI = 0
                    if ctypes.windll.shcore.GetDpiForMonitor(
                            hmon, 0, ctypes.byref(dpi_x),
                            ctypes.byref(dpi_y)) == 0 \
                            and dpi_x.value:
                        dpi = int(dpi_x.value)
                except Exception:
                    dpi = None
                if len(monitors) >= 64:
                    dropped.append(
                        "monitor enumeration truncated; "
                        "coordinate space partial")
                    return False
                monitors.append({
                    "name": str(info.szDevice or "")[:80],
                    "rect": xywh(info.rcMonitor),
                    "work_area": xywh(info.rcWork),
                    "dpi": dpi,
                    # MONITORINFOF_PRIMARY = 1
                    "primary": bool(info.dwFlags & 1),
                })
            except Exception as exc:
                dropped.append(
                    "monitor dropped from enumeration: "
                    + _exc_note(exc))
            return True

        if not user32.EnumDisplayMonitors(None, None, _cb, 0):
            dropped.append(
                "EnumDisplayMonitors refused; list partial")
        LAST_MONITOR_LIST_ERROR = "; ".join(dropped)
        if errors is not None:
            errors.extend(dropped)
        if dropped:
            log.warning("monitor enumeration partial: %s",
                        LAST_MONITOR_LIST_ERROR)
        return monitors
    except Exception as exc:
        LAST_MONITOR_LIST_ERROR = (
            "monitor enumeration failed: " + _exc_note(exc))
        if errors is not None:
            errors.append(LAST_MONITOR_LIST_ERROR)
        log.warning("%s", LAST_MONITOR_LIST_ERROR)
        return []


def _frame_child(user32, kernel32, hwnd, frame_pid: int):
    """(pid, process) of the packaged app inside a frame-host
    window: the first child window owned by another process.
    (0, "") when the child cannot be resolved yet (app still
    starting); title identity then carries the match."""
    import ctypes
    from ctypes import wintypes
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                        wintypes.LPARAM)
    def _child(child_hwnd, _lparam):
        try:
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(
                child_hwnd, ctypes.byref(pid))
            if pid.value and int(pid.value) != frame_pid:
                found.append(int(pid.value))
                return False  # stop: identity found
        except Exception as exc:
            log.debug("frame child pid read failed: %s",
                      _exc_note(exc))
        return True

    try:
        user32.EnumChildWindows(hwnd, _child, 0)
    except Exception as exc:
        log.warning("frame child enumeration failed: %s",
                    _exc_note(exc))
        return 0, ""
    if not found:
        return 0, ""
    return found[0], _process_image(kernel32, found[0])


def _aumid_of(kernel32, pid: int) -> str:
    """AppUserModelID of a packaged process, or ""."""
    if not pid:
        return ""
    try:
        import ctypes
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return ""
        try:
            size = ctypes.c_ulong(0)
            # First call sizes the buffer (ERROR_INSUFFICIENT_BUFFER).
            kernel32.GetApplicationUserModelId(
                handle, ctypes.byref(size), None)
            if not size.value or size.value > 4096:
                return ""
            buf = ctypes.create_unicode_buffer(size.value)
            if kernel32.GetApplicationUserModelId(
                    handle, ctypes.byref(size), buf) == 0:
                return buf.value
            log.debug("AUMID read refused for pid %s", pid)
            return ""
        finally:
            try:
                kernel32.CloseHandle(handle)
            except Exception as exc:
                log.warning("AUMID handle close failed: %s",
                            _exc_note(exc))
    except Exception as exc:
        log.debug("AUMID unknown for pid %s: %s",
                  pid, _exc_note(exc))
        return ""


def foreground_window_ctypes(hwnd: int) -> bool:
    """Restore (if minimised) and foreground a window by handle.
    Returns True only when it actually is the foreground window
    afterwards -- SetForegroundWindow can be refused by Windows
    focus rules, and claiming focus we did not get would make
    open-existing-app evidence a lie. False off Windows."""
    global LAST_FOREGROUND_ERROR
    if isinstance(hwnd, bool) or not isinstance(hwnd, int) \
            or hwnd <= 0:
        LAST_FOREGROUND_ERROR = "no hwnd"
        return False
    if sys.platform != "win32":
        LAST_FOREGROUND_ERROR = "foreground unavailable off Windows"
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if user32.IsIconic(hwnd) == 1:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        if user32.GetForegroundWindow() == hwnd:
            LAST_FOREGROUND_ERROR = ""
            return True
        # Foreground lock: attach to the current foreground
        # thread's input queue (the documented route a
        # background process may foreground through), retry,
        # detach.  Verified by read-back either way.
        try:
            fg = user32.GetForegroundWindow()
            fg_thread = user32.GetWindowThreadProcessId(
                fg, None) if fg else 0
            cur_thread = ctypes.windll.kernel32.\
                GetCurrentThreadId()
            if fg_thread and fg_thread != cur_thread:
                attached = user32.AttachThreadInput(
                    cur_thread, fg_thread, True) == 1
                if not attached:
                    LAST_FOREGROUND_ERROR = (
                        "AttachThreadInput refused")
                try:
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
                finally:
                    if attached:
                        try:
                            user32.AttachThreadInput(
                                cur_thread, fg_thread, False)
                        except Exception as exc:
                            LAST_FOREGROUND_ERROR = (
                                "DetachThreadInput failed: "
                                + _exc_note(exc))
                            log.warning(
                                "%s", LAST_FOREGROUND_ERROR)
        except Exception as exc:
            # Read-back below is the proof either way.
            LAST_FOREGROUND_ERROR = (
                "foreground attach lane failed: "
                + _exc_note(exc))
            log.warning("%s", LAST_FOREGROUND_ERROR)
        if user32.GetForegroundWindow() == hwnd:
            return True
        # Topmost pulse: raise above non-topmost occluders,
        # then drop the flag so the window keeps its raised
        # place in the normal band without staying topmost.
        # A window already topmost keeps its flag.
        already = bool(user32.GetWindowLongW(hwnd, -20) & 0x8)
        if not already:
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x13)
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                restored = user32.SetWindowPos(
                    hwnd, -2, 0, 0, 0, 0, 0x13)
                if not restored:
                    restored = user32.SetWindowPos(
                        hwnd, -2, 0, 0, 0, 0, 0x13)
                if not restored:
                    LAST_FOREGROUND_ERROR = (
                        "topmost pulse restore failed; "
                        "window may stay topmost")
                    log.warning("%s", LAST_FOREGROUND_ERROR)
        ok = bool(user32.GetForegroundWindow() == hwnd)
        if ok and not LAST_FOREGROUND_ERROR:
            LAST_FOREGROUND_ERROR = ""
        elif not ok and not LAST_FOREGROUND_ERROR:
            LAST_FOREGROUND_ERROR = (
                "window did not become foreground")
        return ok
    except Exception as exc:
        LAST_FOREGROUND_ERROR = (
            "foreground failed: " + _exc_note(exc))
        log.warning("%s", LAST_FOREGROUND_ERROR)
        return False


def _process_image(kernel32: object, pid: int) -> str:
    """Image file name for ``pid`` (lower-case) or ""."""
    if not pid:
        return ""
    try:
        import ctypes
        # PROCESS_QUERY_LIMITED_INFORMATION
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return ""
        try:
            size = ctypes.c_ulong(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if kernel32.QueryFullProcessImageNameW(
                    handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower()
            log.debug("process image refused for pid %s", pid)
            return ""
        finally:
            try:
                kernel32.CloseHandle(handle)
            except Exception as exc:
                log.warning(
                    "process handle close failed: %s",
                    _exc_note(exc))
    except Exception as exc:
        log.debug("process image unknown for pid %s: %s",
                  pid, _exc_note(exc))
        return ""


def spec_for_protocol(target: str) -> LaunchSpec:
    """Launch spec for an allowlisted protocol URI, carrying the
    owning app's process/title identity for window verification."""
    low = str(target).strip().lower()
    key = low.split(":")[0].replace("ms-", "")
    key = {"screenclip": "snipping tool",
           "windows-store": "store"}.get(key, key)
    known = _KNOWN.get(canonical_app_name(key))
    if known:
        return LaunchSpec(known.display, target, "protocol",
                          known.processes, known.titles, "protocol",
                          aumid_hints=known.aumids)
    return LaunchSpec(display_name(key), target, "protocol",
                      (), (key,), "protocol")
