"""System actions — app launching, window management, file operations.

All actions return ActionResult. These are the lowest-level actuators
that the engine wraps with perception + verification.

Windows-focused for v1. Uses subprocess, pyautogui, and win32 APIs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time  # noqa: F401 - patch seam for launch poll sleep
import unicodedata
from typing import Dict, List, Optional

from friday.actions.result import ActionResult, ActionEvidence, ActionTimer
from friday._lazy_pyautogui import pyautogui
from friday.exc_note import exc_note


def _is_dry_run() -> bool:
    """Dry-run fails safe: only an explicit off spelling
    (0/false/no/off/empty) enables real launches.  A corrupt
    or respelled value (BOM/fullwidth/zero-width "true",
    "01", anything unrecognised) must never be the reason a
    real process spawned during a dry run."""
    raw = os.environ.get("FRIDAY_DRY_RUN", "0")
    if not isinstance(raw, str):
        return True
    text = unicodedata.normalize("NFKC", raw)
    text = "".join(c for c in text
                   if unicodedata.category(c) != "Cf")
    return text.strip().lower() not in (
        "", "0", "false", "no", "off")


_RESERVED_DEVICE_NAMES = (
    {"con", "prn", "aux", "nul", "conin$", "conout$", "clock$"}
    | {f"com{i}" for i in range(10)}
    | {f"lpt{i}" for i in range(10)})


def _is_device_name(name: str) -> bool:
    stem = name.replace("\\", "/").rstrip("/").split("/")[-1]
    stem = stem.split(".")[0].strip().lower()
    return stem in _RESERVED_DEVICE_NAMES


# Common Windows app launch commands
_APP_COMMANDS: Dict[str, str] = {
    "chrome": "chrome",
    "edge": "msedge",
    "firefox": "firefox",
    "notepad": "notepad",
    "calculator": "calc",
    "explorer": "explorer",
    "terminal": "wt",
    "cmd": "cmd",
    "powershell": "powershell",
    "vscode": "code",
    "spotify": "spotify",
    "settings": "ms-settings:",
    "paint": "mspaint",
    "task manager": "taskmgr",
}


class SystemActions:
    """System-level actuators that return ActionResult.

    Usage:
        sys_actions = SystemActions()
        result = sys_actions.launch_app("chrome")
        if result.is_success:
            print("Chrome launched")
    """

    def launch_app(self, app_name: str) -> ActionResult:
        """Launch an application by name.

        Args:
            app_name: App identifier (chrome, notepad, etc.) or full path

        Returns:
            ActionResult indicating success/failure
        """
        with ActionTimer() as timer:
            if not isinstance(app_name, str) or not app_name.strip() \
                    or len(app_name) > 500 or any(
                        ord(c) < 0x20 or ord(c) == 0x7f
                        or 0xD800 <= ord(c) <= 0xDFFF
                        or unicodedata.category(c) == "Cf"
                        for c in app_name) \
                    or _is_device_name(app_name.strip()) \
                    or app_name.strip()[:2] in (
                        "\\\\", "//", "/\\", "\\/"):
                return ActionResult.failed(
                    action="launch_app", error="invalid application name",
                    target="", error_category="invalid_input",
                    started_at=timer.started_at)
            app_lower = app_name.lower().strip()
            # Scheme/URL targets are navigation, not app launch:
            # javascript:/file:/data: must never reach ShellExecute,
            # and http(s) belongs to the browser lane (SSRF rules).
            if "://" in app_lower or (":" in app_lower and app_lower
                    not in _APP_COMMANDS.values()
                    and not (len(app_lower) > 2 and app_lower[1] == ":"
                             and app_lower[2] in "\\/"
                             and ":" not in app_lower[2:])):
                return ActionResult.failed(
                    action="launch_app",
                    error="scheme/URL targets are not app launches",
                    target="", error_category="invalid_input",
                    started_at=timer.started_at)
            command = _APP_COMMANDS.get(app_lower, app_lower)

            # DRY-RUN GUARD (defense-in-depth): the lowest-level actuator itself
            # must never perform a real launch under dry-run, so a direct caller
            # cannot bypass the executor's dry-run guard. Returns a simulated
            # success with no side effect and no process spawned.
            if _is_dry_run():
                return ActionResult.success(
                    action="launch_app",
                    target=app_name,
                    message=f"[DRY-RUN] Would launch {app_name}",
                    evidence=ActionEvidence(
                        state_changed=False,
                        raw={"dry_run": True, "command": command},
                    ),
                    metadata={"dry_run": True, "simulated": True,
                              "unknown_notes": ["dry-run: nothing launched"]},
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )

            try:
                # SECURITY: never invoke a shell. `shell=True` with an interpolated
                # app string is a command-injection vector (e.g. "notepad & echo x"
                # would run two commands). Instead the app string is treated as a
                # SINGLE program/target so shell metacharacters cannot spawn a second
                # command:
                #   1. protocol/URI targets (e.g. "ms-settings:") -> ShellExecute;
                #   2. a real executable resolved on PATH -> argv list, shell=False;
                #   3. otherwise -> ShellExecute (Windows App Paths registry), which
                #      does NOT parse a command line, so injection is impossible.
                process = self._spawn(command)

                if process is not None:
                    # Poll for immediate exit within the old
                    # fixed 0.5s grace: an early failure (or a
                    # clean quick exit) is reported at once;
                    # still-running at the deadline is the same
                    # success as before.
                    from friday.polling import poll_until
                    def _exited():
                        code = process.poll()
                        return code is not None, code
                    outcome = poll_until(
                        _exited, timeout_s=0.5, interval_s=0.02)
                    poll = outcome.value
                    if outcome.met is True and (
                            isinstance(poll, bool)
                            or not isinstance(poll, int)):
                        return ActionResult.failed(
                            action="launch_app",
                            error="process exit state unknown",
                            target=app_name,
                            error_category="launch_error",
                            metadata={"landed_unknown": True,
                                      "do_not_retry": True},
                            started_at=timer.started_at,
                            duration_ms=timer.duration_ms)
                    if isinstance(poll, int) and not isinstance(poll, bool) and poll != 0:
                        return ActionResult.failed(
                            action="launch_app",
                            error=f"Process exited with code {poll}",
                            target=app_name,
                            error_category="launch_failed",
                            repair_hints=["check_app_installed", "try_full_path"],
                            started_at=timer.started_at,
                            duration_ms=timer.duration_ms,
                        )
                    # Still-running at the deadline (timed_out)
                    # and exited-clean are different evidence;
                    # say which one was observed (poll14).
                    raw = {"command": command, "pid": process.pid,
                           "exit_observed": outcome.met is True,
                           "exit_code": poll,
                           "still_running_at_deadline": outcome.timed_out is True}
                else:
                    # Launched via ShellExecute (no process handle available).
                    raw = {"command": command, "launcher": "shell_execute"}

                return ActionResult.success(
                    action="launch_app",
                    target=app_name,
                    message=f"Launched {app_name}",
                    evidence=ActionEvidence(state_changed=True, raw=raw),
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )

            except FileNotFoundError:
                return ActionResult.failed(
                    action="launch_app",
                    error=f"Application '{app_name}' not found",
                    target=app_name,
                    error_category="not_found",
                    repair_hints=["check_app_installed", "verify_app_name"],
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )
            except Exception as exc:
                # Spawn/poll raised after dispatch may have
                # landed: never invite a duplicate launch.
                return ActionResult.failed(
                    action="launch_app",
                    error=f"outcome unknown: {exc_note(exc)}",
                    target=app_name,
                    error_category="launch_error",
                    repair_hints=["re_observe", "check_app_open"],
                    metadata={"landed_unknown": True,
                              "do_not_retry": True},
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )

    def _spawn(self, command: str) -> Optional[subprocess.Popen]:
        """Launch ``command`` WITHOUT a shell (no command-injection surface).

        The command is always treated as a single program/target, never a shell
        command line, so metacharacters (``&``, ``|``, ``;``, ``&&``) cannot spawn
        a second process. Resolution order:

        1. Protocol/URI target (e.g. ``ms-settings:``) -> ``os.startfile`` (Windows
           ShellExecute). Returns ``None`` (no process handle).
        2. Executable resolvable on PATH -> ``subprocess.Popen([path], shell=False)``.
           Returns the ``Popen`` so the caller can poll for immediate failure.
        3. Fallback -> ``os.startfile`` (resolves App Paths registry entries such as
           ``spotify``/``msedge``). ShellExecute does not parse a command line, so a
           string containing shell metacharacters is treated as one literal target
           and simply fails to resolve (``FileNotFoundError``) — it cannot inject.
        """
        # 1. Protocol/URI (e.g. "ms-settings:", "mailto:", "https://...").
        if command.endswith(":") or "://" in command:
            os.startfile(command)  # type: ignore[attr-defined]  # Windows-only
            return None

        # 2. Real executable on PATH -> argv list, no shell.
        resolved = shutil.which(command)
        if resolved:
            return subprocess.Popen(
                [resolved],
                shell=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

        # 3. Fallback: ShellExecute via App Paths registry (still no shell parsing).
        os.startfile(command)  # type: ignore[attr-defined]  # Windows-only
        return None

    def open_file(self, file_path: str) -> ActionResult:
        """Open a file with its default application."""
        with ActionTimer() as timer:
            if not isinstance(file_path, str) or not file_path.strip() \
                    or len(file_path) > 4096 \
                    or any(ord(c) < 0x20 or ord(c) == 0x7f
                           or unicodedata.category(c) == "Cf"
                           for c in file_path) \
                    or _is_device_name(file_path.strip()) \
                    or file_path.strip()[:2] in (
                        "\\\\", "//", "/\\", "\\/") \
                    or (":" in file_path and not (
                        len(file_path) > 2
                        and file_path[1] == ":"
                        and file_path[2] in "\\/"
                        and ":" not in file_path[2:])):
                return ActionResult.failed(
                    action="open_file", error="invalid file path",
                    target="", error_category="invalid_input",
                    started_at=timer.started_at)
            path = os.path.expanduser(file_path)
            # Opening is not executing: an executable/shortcut
            # target runs code via ShellExecute.
            from friday.windows.shell import EXECUTABLE_EXTS
            # Windows strips trailing dots/spaces: "evil.exe."
            # is evil.exe to ShellExecute whatever splitext says.
            _clean = path.rstrip(". ")
            _ext = os.path.splitext(_clean)[1].lower()
            _resolved_ext = os.path.splitext(
                os.path.realpath(_clean))[1].lower()
            _extra_exec = {
                ".msc", ".chm", ".msp", ".pif", ".gadget",
                ".xbap", ".diagcab", ".iso", ".img", ".vhd",
                ".vhdx", ".appx", ".appxbundle", ".msix",
                ".msixbundle", ".settingcontent-ms",
                ".search-ms", ".library-ms",
                # Associations that run code / connect out /
                # install state on open: remote-desktop and
                # profile files, update packages, macro
                # documents, script interpreters, Java Web
                # Start, scriptlets.
                ".rdp", ".ica", ".ovpn", ".msu", ".ins", ".isp",
                ".prf", ".docm", ".xlsm", ".pptm", ".dotm",
                ".xltm", ".potm", ".ppsm", ".py", ".pyw",
                ".rb", ".pl", ".ahk", ".au3", ".jnlp", ".vbe",
                ".sct", ".wsc", ".psm1", ".psd1", ".xaml"}
            _resolved = os.path.realpath(_clean)
            # A symlink/junction whose real target is a UNC
            # share or a secret-bearing name escapes the
            # spelling checks above.
            from friday.actions.file_tool import _SECRET_NAME
            _base = os.path.basename(
                _clean.replace("\\", "/")).lower()
            _resolved_base = os.path.basename(
                _resolved.replace("\\", "/")).lower()
            if _ext in EXECUTABLE_EXTS or _ext in _extra_exec \
                    or _resolved_ext in EXECUTABLE_EXTS \
                    or _resolved_ext in _extra_exec \
                    or _resolved[:2] in ("\\\\", "//") \
                    or _SECRET_NAME.search(_base) \
                    or _SECRET_NAME.search(_resolved_base):
                return ActionResult.failed(
                    action="open_file",
                    error="refusing to open an executable target",
                    target=file_path,
                    error_category="invalid_input",
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )
            if not os.path.exists(path):
                return ActionResult.failed(
                    action="open_file",
                    error=f"File not found: {path}",
                    target=file_path,
                    error_category="not_found",
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )

            try:
                os.startfile(path)  # Windows-specific
                return ActionResult.success(
                    action="open_file",
                    target=file_path,
                    message=f"Opened {os.path.basename(path)}",
                    evidence=ActionEvidence(raw={"path": path}), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["open effect not measured"]},
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )
            except Exception as exc:
                return ActionResult.failed(
                    action="open_file",
                    error=f"outcome unknown: {exc_note(exc)}",
                    target=file_path,
                    repair_hints=["re_observe"],
                    metadata={"landed_unknown": True,
                              "do_not_retry": True},
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )

    def focus_window(self, title_substring: str) -> ActionResult:
        """Bring a window to the foreground by title match."""
        with ActionTimer() as timer:
            if not isinstance(title_substring, str) \
                    or not title_substring.strip() \
                    or len(title_substring) > 500:
                return ActionResult.failed(
                    action="focus_window", error="invalid window title",
                    target="", error_category="invalid_input",
                    started_at=timer.started_at)
            try:
                windows = pyautogui.getWindowsWithTitle(title_substring)
                if not isinstance(windows, (list, tuple)) \
                        or len(windows) > 1000:
                    return ActionResult.failed(
                        action="focus_window",
                        error=("window inventory unknown/"
                               "truncated; refusing "
                               "ambiguous focus"),
                        target=title_substring,
                        error_category="ambiguous",
                        repair_hints=["re_observe"],
                        started_at=timer.started_at,
                        duration_ms=timer.duration_ms)
                if not windows:
                    return ActionResult.failed(
                        action="focus_window",
                        error=f"No window matching '{title_substring}'",
                        target=title_substring,
                        error_category="window_not_found",
                        repair_hints=["check_app_open", "launch_app_first"],
                        started_at=timer.started_at,
                        duration_ms=timer.duration_ms,
                    )

                if len(windows) > 1:
                    exact = [w for w in windows
                             if isinstance(getattr(w, "title", None), str)
                             and w.title.strip().lower()
                             == title_substring.strip().lower()]
                    if len(exact) != 1:
                        return ActionResult.failed(
                            action="focus_window",
                            error=(f"ambiguous: {len(windows)} "
                                   "windows match; refusing to "
                                   "focus the first"),
                            target=title_substring,
                            error_category="ambiguous",
                            repair_hints=["re_observe"],
                            started_at=timer.started_at,
                            duration_ms=timer.duration_ms,
                        )
                    windows = exact
                window = windows[0]
                _title = getattr(window, "title", "")
                _title = _title if isinstance(_title, str) else ""
                try:
                    if getattr(window, 'isMinimized', False) is True:
                        window.restore()
                    if window.activate() is False:
                        raise RuntimeError(
                            "activate() reported failure")
                except Exception as exc:
                    # Found is not focused: never claim
                    # window_changed when activation failed.
                    return ActionResult.failed(
                        action="focus_window",
                        error=(f"window {_title!r} found "
                               f"but activation failed: {exc_note(exc)}"),
                        target=title_substring,
                        error_category="activation_failed",
                        repair_hints=["re_observe",
                                      "check_app_open"],
                        metadata={"landed_unknown": True,
                                  "do_not_retry": True},
                        started_at=timer.started_at,
                        duration_ms=timer.duration_ms,
                    )

                return ActionResult.success(
                    action="focus_window",
                    target=title_substring,
                    message=f"Focused window: {_title}",
                    evidence=ActionEvidence(
                        raw={"window_title": _title[:200]}),
                    metadata={"landed": True, "do_not_retry": True,
                              "unknown_notes": ["foreground not measured"]},
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )
            except Exception as exc:
                return ActionResult.failed(
                    action="focus_window",
                    error=exc_note(exc),
                    target=title_substring,
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )

    def list_windows(self) -> List[str]:
        """List all open window titles.

        On probe failure returns [] but records the typed
        error on ``last_list_windows_error``: unknown windows
        are not proof that no windows exist.
        """
        try:
            raw = pyautogui.getAllWindows()
            if not isinstance(raw, (list, tuple)):
                # Unknown inventory is not "no windows".
                self.last_list_windows_error = \
                    "inventory_unknown"
                return []
            titles = [w.title[:500] for w in raw[:500]
                      if isinstance(getattr(w, "title", None), str)
                      and w.title.strip()]
            self.last_list_windows_error = (
                "inventory_truncated" if len(raw) > 500 else "")
            return titles
        except Exception as exc:
            self.last_list_windows_error = type(exc).__name__
            return []
