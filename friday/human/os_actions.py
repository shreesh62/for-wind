"""OS settings toggles and generated read-only terminal listing.

Settings toggles (fix98): the planner used to refuse these
honestly because a blind click flips an already-correct state.
This module is the mechanism that makes them safe to plan:

* an allowlist of toggles, each bound to one known
  ``ms-settings:`` page (the same allowlist the launch layer
  enforces -- see friday.windows.shell.SETTINGS_PAGES);
* the control's UIA state is READ before any click, and a
  click happens only on a proven mismatch (already-correct
  is a no-click verified success, indeterminate state is a
  refusal, never a guess-click);
* after a click the state is read back and must equal the
  desired state, or the step fails honestly.

The decision logic here is surface-agnostic and fake-tested:
the desktop surface supplies ``open_page``/``find_control``
callables over real UIA, tests supply fakes. A control is any
object with ``read_state() -> bool | None`` (None =
indeterminate/unreadable) and ``click()``.

Terminal listing: only a GENERATED read-only command is ever
assembled (Get-ChildItem -LiteralPath on an allowlisted known
folder or a confined explicit path). Dictated shell text is
never interpolated; the folder is data, single-quote escaped,
and a success marker prints only when the listing succeeded.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Tuple


class SettingsToggleError(RuntimeError):
    """Toggle cannot be proven/set; nothing was guess-clicked."""


@dataclass(frozen=True)
class SettingsToggle:
    name: str
    page: str                 # allowlisted ms-settings: URI
    labels: Tuple[str, ...]   # exact UIA control names
    kind: str = "toggle"      # toggle | radio
    on_label: str = ""        # radio: label meaning ON
    off_label: str = ""       # radio: label meaning OFF
    consequential: bool = False


SETTINGS_TOGGLES = {
    "wifi": SettingsToggle(
        "wifi", "ms-settings:network-wifi",
        ("Wi-Fi", "Wifi", "WiFi"), consequential=True),
    "bluetooth": SettingsToggle(
        "bluetooth", "ms-settings:bluetooth",
        ("Bluetooth",), consequential=True),
    "airplane_mode": SettingsToggle(
        "airplane_mode", "ms-settings:network-airplanemode",
        ("Airplane mode",), consequential=True),
    "night_light": SettingsToggle(
        "night_light", "ms-settings:display",
        ("Night light",)),
    # Dark mode is a Light/Dark radio pair on the Colours
    # page, not a toggle switch: state = which radio is
    # selected, click only the wanted radio on mismatch.
    "dark_mode": SettingsToggle(
        "dark_mode", "ms-settings:personalization-colors",
        ("Dark", "Light"), kind="radio",
        on_label="Dark", off_label="Light"),
    # Win11 renamed Focus assist to Do not disturb on the
    # Notifications page; the label is distinct (unlike a bare
    # "Notifications" toggle, which is never identity enough).
    "do_not_disturb": SettingsToggle(
        "do_not_disturb", "ms-settings:notifications",
        ("Do not disturb",)),
}

# Spoken/planner spellings -> canonical toggle name.
TOGGLE_ALIASES = {
    "wifi": "wifi", "wi-fi": "wifi", "wi fi": "wifi",
    "bluetooth": "bluetooth",
    "airplane mode": "airplane_mode",
    "aeroplane mode": "airplane_mode",
    "flight mode": "airplane_mode",
    "night light": "night_light",
    "nightlight": "night_light",
    "dark mode": "dark_mode",
    "darkmode": "dark_mode",
    "dark theme": "dark_mode",
    "do not disturb": "do_not_disturb",
    "focus assist": "do_not_disturb",
    "focus mode": "do_not_disturb",
    "dnd": "do_not_disturb",
}


def canonical_toggle(name) -> Optional[str]:
    if not isinstance(name, str):
        return None
    key = " ".join(name.strip().lower().replace("_", " ").split())
    return TOGGLE_ALIASES.get(key) or (
        key.replace(" ", "_")
        if key.replace(" ", "_") in SETTINGS_TOGGLES else None)


def run_settings_toggle(name, desired, *, open_page, find_control,
                        attempts: int = 20, poll_s: float = 0.25,
                        sleep: Callable[[float], None] = time.sleep
                        ) -> str:
    """Set an allowlisted settings toggle to ``desired`` with
    read-before-click and read-back verification.

    ``open_page(uri)`` opens the allowlisted page;
    ``find_control(spec)`` returns a fresh control adapter or
    None (page still loading / control absent). Returns the
    evidence string; raises SettingsToggleError when the end
    state cannot be proven."""
    canon = canonical_toggle(name)
    if canon is None:
        raise SettingsToggleError(
            f"settings toggle {name!r} is not allowlisted; "
            f"known toggles: {', '.join(sorted(SETTINGS_TOGGLES))}")
    if not isinstance(desired, bool):
        raise SettingsToggleError(
            f"desired state {desired!r} is not on/off")
    spec = SETTINGS_TOGGLES[canon]
    open_page(spec.page)
    control = None
    for attempt in range(max(1, attempts)):
        control = find_control(spec)
        if control is not None:
            break
        if attempt + 1 < attempts:
            sleep(poll_s)
    if control is None:
        raise SettingsToggleError(
            f"{canon} control not found on {spec.page}; "
            "nothing was clicked")
    state = control.read_state()
    if not isinstance(state, bool):
        # 1/"on"/None from a corrupt adapter is indeterminate,
        # not a mismatch to click on: identity of the current
        # state must be proven before any flip (crazy43).
        raise SettingsToggleError(
            f"{canon} state is indeterminate/unreadable; "
            "refusing to guess-click")
    want = "on" if desired else "off"
    if state is desired:
        return (f"evidence: settings toggle {canon}={want} "
                "read-back verified (already set, no click)")
    control.click()
    # Verify from a FRESH control lookup: Settings pages
    # re-render after a toggle, so the pre-click element
    # wrapper may be stale or detached.
    last = None
    for attempt in range(max(1, attempts)):
        fresh = find_control(spec) or control
        last = fresh.read_state()
        if last is desired:
            return (f"evidence: settings toggle {canon}={want} "
                    "read-back verified (clicked once)")
        if attempt + 1 < attempts:
            sleep(poll_s)
    raise SettingsToggleError(
        f"{canon} did not reach {want} after one click "
        f"(read-back: {last!r}); not clicking again blindly")


# -- generated read-only terminal listing ---------------------------

KNOWN_FOLDERS = {
    "desktop": "Desktop", "documents": "Documents",
    "downloads": "Downloads", "pictures": "Pictures",
    "music": "Music", "videos": "Videos", "home": "",
}
_LIST_MARKER = "JARVIS_LIST_OK"


def _ps_quote(value: str) -> str:
    """PowerShell single-quoted literal: the only escape is a
    doubled single quote; $ ` " and ; are inert inside."""
    return "'" + value.replace("'", "''") + "'"


def terminal_listing_command(folder, *, home=None):
    """(command, success_marker, display) for listing a folder
    in PowerShell, or raise ValueError.

    ``folder`` is a known-folder name (Desktop/Documents/...)
    or an explicit path under the user's home. The command is
    generated here from that one validated datum; no dictated
    shell ever reaches the terminal. With ``home=None`` known
    folders resolve through $HOME at run time (no personal
    path baked into the plan)."""
    if not isinstance(folder, str) or not folder.strip() \
            or len(folder) > 500 \
            or any(ord(ch) < 0x20 or ch in ';&|`$<>"'
                   for ch in folder):
        raise ValueError(f"refusing listing folder {folder!r}")
    text = folder.strip().strip("\"'")
    low = " ".join(text.lower().split())
    low = re.sub(r"\s+folder$", "", low)
    if low in KNOWN_FOLDERS:
        sub = KNOWN_FOLDERS[low]
        display = sub or "Home"
        if home is not None:
            path = str(Path(home) / sub) if sub else str(home)
            literal = _ps_quote(path)
        elif sub:
            literal = f"(Join-Path $HOME {_ps_quote(sub)})"
        else:
            literal = "$HOME"
    else:
        # Explicit path: confined to the home tree. A path
        # outside it (system dirs, another user's tree, UNC)
        # is not a listing this route will generate.
        if text.startswith(("\\\\", "//")):
            raise ValueError("refusing UNC listing path")
        if re.match(r"^[A-Za-z]:", text.replace("\\", "/")):
            import os as _os
            if _os.name != "nt":
                # Drive spelling resolves as a relative segment
                # here and can land inside home by accident;
                # the approver reads an absolute Windows path.
                raise ValueError(
                    "refusing drive-letter listing path on "
                    "this platform")
        base = Path(home) if home is not None else Path.home()
        raw = text.replace("\\", "/")
        if raw == "~" or raw.startswith("~/"):
            # ~ means the home this listing is confined to,
            # which is the injected home when one is given.
            candidate = base / raw[2:] if len(raw) > 1 else base
        elif raw.startswith("~"):
            raise ValueError(
                "refusing listing path for another user's home")
        else:
            candidate = Path(raw) \
                if raw.startswith("/") or re.match(
                    r"^[A-Za-z]:/", raw) else base / raw
        try:
            resolved = candidate.resolve()
            root = base.resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError(
                f"listing path {folder!r} unresolvable") from exc
        if resolved != root and root not in resolved.parents:
            raise ValueError(
                f"listing path {folder!r} is outside the "
                "home folder; refusing")
        display = resolved.name or "Home"
        literal = _ps_quote(str(resolved))
    marker = f"{_LIST_MARKER} {display}"
    command = (
        "try { Get-ChildItem -LiteralPath " + literal +
        " -Name -ErrorAction Stop; Write-Output " +
        _ps_quote(marker) +
        " } catch { Write-Output 'JARVIS_LIST_FAILED' }")
    return command, marker, display
