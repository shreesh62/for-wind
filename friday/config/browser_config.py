"""Browser configuration — real Chrome profile selection, persisted.

Primary source is the JARVIS profile settings (profile.toml, see
friday.actions.chrome_profiles). The legacy per-device config
(~/.friday/config.json / FRIDAY_CHROME_PROFILE) still works for the
CLI selector script. Default with nothing configured is the
primary real Chrome profile. The dedicated JARVIS profile is only
returned when a caller explicitly opts into the fallback; it is
always labelled and never a silent default.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

logger = logging.getLogger(__name__)


def _config_path() -> Path:
    base = os.environ.get("FRIDAY_CONFIG_DIR")
    d = Path(base) if base else (Path.home() / ".friday")
    d.mkdir(parents=True, exist_ok=True)
    return d / "config.json"


def _load() -> dict:
    p = _config_path()
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def _save(data: dict) -> None:
    _config_path().write_text(json.dumps(data, indent=2),
                              encoding="utf-8")


def get_configured_profile() -> Optional[str]:
    """Legacy CLI selection (env > config), or None if unset."""
    for var in ("JARVIS_CHROME_PROFILE", "FRIDAY_CHROME_PROFILE"):
        env = os.environ.get(var)
        if env and env.strip():
            return env.strip()
    val = _load().get("chrome_profile")
    return val.strip() if isinstance(val, str) and val.strip() else None


def set_configured_profile(selection: str) -> None:
    """Persist the CLI-selected profile (display name or directory)."""
    data = _load()
    data["chrome_profile"] = selection.strip()
    _save(data)


def get_configured_user_data_dir() -> Optional[str]:
    for var in ("JARVIS_CHROME_USER_DATA_DIR",
                "FRIDAY_CHROME_USER_DATA_DIR"):
        v = os.environ.get(var)
        if v and v.strip():
            return v.strip()
    val = _load().get("chrome_user_data_dir")
    return val.strip() if isinstance(val, str) and val.strip() else None


def set_configured_user_data_dir(path: str) -> None:
    data = _load()
    data["chrome_user_data_dir"] = path.strip()
    _save(data)


@dataclass
class ResolvedBrowserChoice:
    """The fully-resolved browser launch choice for this device."""

    user_data_dir: Optional[str]
    profile_directory: Optional[str]   # e.g. "Default", "Profile 1"
    display_name: Optional[str]
    # primary | selected | dedicated | none
    source: str
    label: str = ""
    email_masked: str = ""
    is_dedicated_fallback: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "user_data_dir": self.user_data_dir,
            "profile_directory": self.profile_directory,
            "display_name": self.display_name,
            "source": self.source,
            "label": self.label,
            "email_masked": self.email_masked,
            "is_dedicated_fallback": self.is_dedicated_fallback,
            "never_chromium": True,
        }


def _dedicated_choice() -> ResolvedBrowserChoice:
    from friday.actions.chrome_launcher import _debug_profile_dir
    from friday.actions.chrome_profiles import DEDICATED_LABEL
    logger.warning("Resolved browser choice: %s (explicit fallback)",
                   DEDICATED_LABEL)
    return ResolvedBrowserChoice(
        user_data_dir=_debug_profile_dir(),
        profile_directory="Default",
        display_name="JARVIS (dedicated fallback)",
        source="dedicated", label=DEDICATED_LABEL,
        is_dedicated_fallback=True)


def resolve_browser_choice(
        use_dedicated_if_unset: bool = False,
        *, settings: Optional[Mapping[str, Any]] = None,
        explicit_dedicated_fallback: bool = False,
        ) -> ResolvedBrowserChoice:
    """Resolve which real Chrome profile to use on this device.

    - Profile settings (profile.toml) win when provided.
    - Else the legacy env/config selection, else the primary
      profile discovered in the real Chrome User Data dir.
    - The dedicated fallback is returned only when the caller
      explicitly opts in (use_dedicated_if_unset /
      explicit_dedicated_fallback) or settings explicitly chose it.
    - A configured-but-missing profile yields source="none" with a
      clear label; callers must refuse, not substitute.
    """
    from friday.actions.chrome_profiles import (
        ChromeProfileError, default_user_data_dir, discover_profiles,
        primary_profile, resolve_profile, selection_from_settings)

    explicit = bool(use_dedicated_if_unset
                    or explicit_dedicated_fallback)
    udd = get_configured_user_data_dir() or default_user_data_dir()

    if settings is not None:
        try:
            selection = selection_from_settings(
                settings, user_data_dir=udd)
        except ChromeProfileError as exc:
            return ResolvedBrowserChoice(
                user_data_dir=udd, profile_directory=None,
                display_name=None, source="none", label=str(exc))
        if selection.is_dedicated_fallback:
            return _dedicated_choice()
        if selection.profile is not None:
            return ResolvedBrowserChoice(
                user_data_dir=selection.user_data_dir,
                profile_directory=selection.profile.directory,
                display_name=selection.profile.display_name,
                source=selection.mode, label=selection.label,
                email_masked=selection.profile.email_masked)
        if explicit:
            return _dedicated_choice()
        return ResolvedBrowserChoice(
            user_data_dir=udd, profile_directory=None,
            display_name=None, source="none",
            label=selection.label)

    selection_text = get_configured_profile()
    profiles = discover_profiles(udd) if udd else []
    if selection_text:
        profile = resolve_profile(selection_text, profiles=profiles)
        if profile is not None:
            mode = "primary" if profile.is_primary else "selected"
            return ResolvedBrowserChoice(
                user_data_dir=profile.user_data_dir,
                profile_directory=profile.directory,
                display_name=profile.display_name, source=mode,
                label=f"Real Chrome profile: {profile.label} ({mode})",
                email_masked=profile.email_masked)
        if explicit:
            return _dedicated_choice()
        return ResolvedBrowserChoice(
            user_data_dir=udd, profile_directory=None,
            display_name=None, source="none",
            label=f"Configured Chrome profile {selection_text!r} "
                  "was not found in your real Chrome; refusing to "
                  "substitute another profile or Chromium.")
    profile = primary_profile(profiles=profiles)
    if profile is not None:
        return ResolvedBrowserChoice(
            user_data_dir=profile.user_data_dir,
            profile_directory=profile.directory,
            display_name=profile.display_name, source="primary",
            label=f"Real Chrome profile: {profile.label} (primary)",
            email_masked=profile.email_masked)
    if explicit:
        return _dedicated_choice()
    return ResolvedBrowserChoice(
        user_data_dir=udd, profile_directory=None,
        display_name=None, source="none",
        label="Primary real Chrome profile (not discovered yet on "
              "this device)")
