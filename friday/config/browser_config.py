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
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Union
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


def _env(environ: Optional[Mapping[str, str]]) -> Mapping[str, str]:
    return environ if environ is not None else os.environ


def _home_from_env(env: Mapping[str, str],
                   platform: Optional[str]) -> Optional[Path]:
    """Home implied by an explicit environ mapping, if it names one.

    Lets a caller isolate resolution completely by passing an
    environ mapping (tests, another user's profile) instead of the
    host process environment and host home directory leaking in.
    """
    plat = platform or sys.platform
    keys = ("USERPROFILE", "HOME") if plat == "win32" else ("HOME",)
    for key in keys:
        val = env.get(key)
        if isinstance(val, str) and val.strip():
            return Path(val.strip())
    return None


class _CorruptConfig(ValueError):
    """Config present but unreadable/non-dict, or a corrupt
    config-dir/env shape: unknown selection, never silently
    unset (which would substitute the primary profile)."""


def _config_path(environ: Optional[Mapping[str, str]] = None,
                 config_dir: Optional[Union[str, Path]] = None) -> Path:
    env = _env(environ)
    base = config_dir if config_dir is not None else \
        env.get("FRIDAY_CONFIG_DIR")
    if base is not None and not isinstance(base, (str, Path)):
        # A corrupt config-dir shape is unknown selection,
        # never a silent fall-through to the host home config.
        raise _CorruptConfig("browser config dir corrupt")
    if isinstance(base, (str, Path)) and str(base).strip():
        d = Path(base)
    elif isinstance(base, str) and base:
        raise _CorruptConfig("browser config dir corrupt")
    else:
        home = _home_from_env(env, None) or Path.home()
        d = home / ".friday"
    d.mkdir(parents=True, exist_ok=True)
    return d / "config.json"


def _load(environ: Optional[Mapping[str, str]] = None,
          config_dir: Optional[Union[str, Path]] = None) -> dict:
    p = _config_path(environ, config_dir)
    # A linked config is a foreign selection, never ours
    # (prod32-a): symlink/hardlink to a regular file was
    # followed, so a planted config silently chose a
    # different real Chrome profile/user-data dir, and
    # every setter then wedged on the lock/writer link
    # refusal. Reads refuse it as corrupt (unknown
    # selection); setters quarantine it aside first.
    from friday.atomic_io import (
        is_hardlinked_file, is_link_like)
    if is_link_like(p) or is_hardlinked_file(p):
        raise _CorruptConfig("browser config corrupt: linked")
    if p.is_symlink() and not p.is_file():
        # Broken symlink: a configured selection exists but is
        # unreadable -- unknown, never "nothing configured".
        raise _CorruptConfig("browser config corrupt: broken link")
    if p.exists() and not p.is_file():
        # config.json as a directory/FIFO is a corrupt
        # configured selection, not "nothing configured".
        raise _CorruptConfig("browser config corrupt: not a file")
    if p.is_file():
        try:
            from friday.bounded_io import read_text_capped
            def _no_dupes(pairs):
                if len({k for k, _v in pairs}) != len(pairs):
                    raise ValueError("duplicate config key")
                return dict(pairs)
            data = json.loads(read_text_capped(p, 1048576),
                              object_pairs_hook=_no_dupes)
        except Exception as exc:  # noqa: BLE001 - typed below
            raise _CorruptConfig(
                "browser config corrupt/unreadable") from exc
        if not isinstance(data, dict):
            raise _CorruptConfig("browser config corrupt: not a dict")
        return data
    return {}


def _recover_config(environ=None, config_dir=None) -> None:
    """Quarantine a linked/wrong-type config aside
    (prod32-a) before a setter locks/loads: the lock
    refuses a hardlinked leaf and resolves through a
    symlink to a foreign sidecar, and _load refuses the
    foreign selection. The link's target/other name is
    untouched; the setter then writes only its own
    selection into a fresh regular file."""
    from friday.atomic_io import \
        recover_linked_or_wrong_type_state_file
    recover_linked_or_wrong_type_state_file(
        _config_path(environ, config_dir))


def _save(data: dict,
          environ: Optional[Mapping[str, str]] = None,
          config_dir: Optional[Union[str, Path]] = None) -> None:
    if not isinstance(data, dict):
        raise ValueError("config data must be a dict")
    path = _config_path(environ, config_dir)
    try:
        from friday.atomic_io import write_text_atomic
        write_text_atomic(path, json.dumps(data, indent=2))
    except ImportError:
        path.write_text(json.dumps(data, indent=2),
                        encoding="utf-8")


def get_configured_profile(
        environ: Optional[Mapping[str, str]] = None,
        config_dir: Optional[Union[str, Path]] = None,
        ) -> Optional[str]:
    """Legacy CLI selection (env > config), or None if unset."""
    env = _env(environ)
    for var in ("JARVIS_CHROME_PROFILE", "FRIDAY_CHROME_PROFILE"):
        val = env.get(var)
        if val is not None and not isinstance(val, str):
            return None  # corrupt primary: no legacy fall-through
        if isinstance(val, str) and val and not val.strip():
            return None  # whitespace selection: no fall-through
        if isinstance(val, str) and val.strip():
            # Over-long/control-bearing selections are corrupt,
            # never truncated into a different profile identity.
            clean = val.strip()
            return clean if len(clean) <= 500 and not any(
                ord(c) < 0x20 or ord(c) == 0x7f for c in clean) else None
    try:
        val = _load(env, config_dir).get("chrome_profile")
    except _CorruptConfig:
        return None
    if isinstance(val, str) and val.strip():
        clean = val.strip()
        return clean if len(clean) <= 500 and not any(
            ord(c) < 0x20 or ord(c) == 0x7f for c in clean) else None
    return None


def set_configured_profile(
        selection: str,
        environ: Optional[Mapping[str, str]] = None,
        config_dir: Optional[Union[str, Path]] = None) -> None:
    """Persist the CLI-selected profile (display name or directory)."""
    if not isinstance(selection, str) or not selection.strip() \
            or len(selection) > 500 or any(
                ord(c) < 0x20 or ord(c) == 0x7f for c in selection):
        raise ValueError("profile selection must be a clean string")
    # Cross-process (prod8-a): load-modify-save serialised,
    # or a concurrent user-data-dir setter's write (panel +
    # CLI) silently erased the profile selection.
    from friday.atomic_io import interprocess_lock
    _recover_config(environ, config_dir)
    with interprocess_lock(_config_path(environ, config_dir)):
        data = _load(environ, config_dir)
        data["chrome_profile"] = selection.strip()
        _save(data, environ, config_dir)


def get_configured_user_data_dir(
        environ: Optional[Mapping[str, str]] = None,
        config_dir: Optional[Union[str, Path]] = None,
        ) -> Optional[str]:
    """Raw configured User Data dir (env > config), unvalidated."""
    env = _env(environ)
    for var in ("JARVIS_CHROME_USER_DATA_DIR",
                "FRIDAY_CHROME_USER_DATA_DIR"):
        v = env.get(var)
        if v is not None and not isinstance(v, str):
            return None  # corrupt primary: no legacy fall-through
        if isinstance(v, str) and v and not v.strip():
            return None  # whitespace selection: no fall-through
        if isinstance(v, str) and v.strip():
            clean = v.strip()
            return clean if len(clean) <= 2000 and not any(
                ord(c) < 0x20 or ord(c) == 0x7f for c in clean) else None
    try:
        val = _load(env, config_dir).get("chrome_user_data_dir")
    except _CorruptConfig:
        return None
    if isinstance(val, str) and val.strip():
        clean = val.strip()
        return clean if len(clean) <= 2000 and not any(
            ord(c) < 0x20 or ord(c) == 0x7f for c in clean) else None
    return None


def set_configured_user_data_dir(
        path: str,
        environ: Optional[Mapping[str, str]] = None,
        config_dir: Optional[Union[str, Path]] = None) -> None:
    if not isinstance(path, str) or not path.strip() \
            or len(path) > 2000 or any(ord(c) < 0x20 or ord(c) == 0x7f for c in path):
        raise ValueError("user data dir must be a clean string")
    from friday.atomic_io import interprocess_lock
    _recover_config(environ, config_dir)
    with interprocess_lock(_config_path(environ, config_dir)):
        data = _load(environ, config_dir)
        data["chrome_user_data_dir"] = path.strip()
        _save(data, environ, config_dir)


def _configured_value_corrupt(env, config_dir) -> bool:
    """A configured profile/dir value is present but corrupt
    (non-string, overlong, control-bearing): unknown selection,
    never silently unset -> primary substitution.  A merely
    missing/stale dir keeps the pinned discovery fallback."""
    for var in ("JARVIS_CHROME_PROFILE", "FRIDAY_CHROME_PROFILE",
                "JARVIS_CHROME_USER_DATA_DIR",
                "FRIDAY_CHROME_USER_DATA_DIR"):
        val = env.get(var)
        if val is None:
            continue
        if not isinstance(val, str):
            return True
        clean = val.strip()
        if val and not clean:
            return True
        if clean and (len(clean) > 2000 or any(
                ord(c) < 0x20 or ord(c) == 0x7f for c in clean)):
            return True
        if clean and "PROFILE" in var and len(clean) > 500:
            return True
    try:
        data = _load(env, config_dir)
    except Exception:
        return False  # corrupt file handled by caller
    for key, cap in (("chrome_profile", 500),
                     ("chrome_user_data_dir", 2000)):
        if key not in data:
            continue
        val = data.get(key)
        if val is None or val == "":
            continue
        if not isinstance(val, str) or not val.strip() \
                or len(val.strip()) > cap \
                or any(ord(c) < 0x20 or ord(c) == 0x7f
                       for c in val):
            return True
    return False


def _is_chromium_dir(path: str) -> bool:
    """Chromium identity under disguise: zero-width/format
    characters, fullwidth forms and separators cannot rename
    a Chromium user-data dir into a real Chrome one."""
    import unicodedata
    try:
        resolved = os.path.realpath(path)
    except Exception:
        resolved = path
    # Homoglyph lookalikes (Cyrillic/Greek) cannot rename a
    # Chromium dir; the DOS short name CHROMI~1 is Chromium
    # too, as is the name split across path components.
    _lookalike = str.maketrans({
        "\u0430": "a", "\u0435": "e", "\u043e": "o",
        "\u0440": "p", "\u0441": "c", "\u0445": "x",
        "\u0456": "i", "\u0458": "j", "\u04bb": "h",
        "\u03bf": "o", "\u03b1": "a", "\u03b5": "e",
        "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
        "\u03c1": "p", "\u03c4": "t", "\u03c7": "x",
    })
    for part in re.split(r"[\\/]+", resolved):
        cleaned = "".join(
            c for c in unicodedata.normalize("NFKC", part)
            if unicodedata.category(c) != "Cf")
        cleaned = cleaned.lower().translate(_lookalike)
        alnum = re.sub(r"[^a-z0-9]", "", cleaned)
        if "chromium" in alnum or re.fullmatch(
                r"chromi~\d+", cleaned.strip()):
            return True
    return False


def _is_chromium_udd(path: str) -> bool:
    """Chromium identity of a discovered user-data dir:
    only its own last components name it -- an ancestor
    folder merely mentioning chromium does not rename a
    real Chrome profile inside it."""
    try:
        resolved = os.path.realpath(path)
    except Exception:
        resolved = path
    parts = [part for part in re.split(r"[\\/]+", resolved) if part]
    return _is_chromium_dir("/".join(parts[-2:]))


def _validated_user_data_dir(raw: Optional[str]) -> Optional[str]:
    """A configured User Data dir we may actually use, or None.

    Chromium dirs are refused on every route (env, config file,
    settings), not only in default discovery: JARVIS only ever
    uses real Google Chrome. A missing/stale configured dir also
    yields None so discovery of the real profile still happens,
    matching default_user_data_dir's env-override handling.
    """
    if not isinstance(raw, str) or not raw.strip():
        return None
    # Resolve symlinks: a link named innocently that points
    # into a Chromium user-data dir is still Chromium.
    if _is_chromium_udd(raw):
        # No raw path in logs: it carries the home username.
        logger.warning(
            "Refusing configured user-data dir: Chromium "
            "user-data dir; JARVIS only uses real Google Chrome")
        return None
    if not os.path.isdir(raw):
        logger.warning(
            "Configured Chrome user-data dir does not exist; "
            "falling back to real Chrome discovery")
        return None
    return raw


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
    # True when a configured/selected profile is missing or
    # config corrupt: substitution is refused.  Distinct from
    # "primary not discovered yet" (source none, no config).
    configured_missing: bool = False

    def __post_init__(self) -> None:
        self.is_dedicated_fallback = \
            self.is_dedicated_fallback is True
        self.configured_missing = \
            self.configured_missing is True
        for name, cap in (("user_data_dir", 2000),
                          ("profile_directory", 200),
                          ("display_name", 200), ("label", 500),
                          ("email_masked", 200)):
            value = getattr(self, name)
            if name in ("user_data_dir", "profile_directory") \
                    and isinstance(value, str) and len(value) > cap:
                # A truncated path/profile is a different identity.
                setattr(self, name, None)
                continue
            setattr(self, name, value[:cap]
                    if isinstance(value, str) and value else
                    ("" if name in ("label", "email_masked")
                     else None))
        if self.source not in ("primary", "selected",
                               "dedicated", "none"):
            self.source = "none"
        if self.source == "dedicated" and \
                self.is_dedicated_fallback is not True:
            # Dedicated without explicit fallback is a
            # contradictory claim on the object itself.
            self.source = "none"
        if isinstance(self.profile_directory, str) and (
                "/" in self.profile_directory
                or "\\" in self.profile_directory
                or self.profile_directory.strip() in ("", ".", "..")
                or self.profile_directory != self.profile_directory.strip()
                or self.profile_directory.endswith(".")
                or any(ord(c) < 0x20 or ord(c) == 0x7f
                       or ord(c) in (0x200b, 0x200c, 0x200d,
                                     0xfeff)
                       for c in self.profile_directory)):
            self.profile_directory = None

    def to_dict(self) -> Dict[str, Any]:
        # Re-validate at serialisation: fields mutated after
        # construction must not emit a Chromium dir, an overlong
        # truncated identity, or an unmasked email.
        udd = self.user_data_dir if isinstance(
            self.user_data_dir, str) and \
            len(self.user_data_dir) <= 2000 and \
            not any(ord(c) < 0x20 or ord(c) == 0x7f for c in self.user_data_dir) \
            else None
        udd_corrupt = self.user_data_dir is not None and udd is None
        chromium = bool(udd) and _is_chromium_udd(udd)
        if chromium:
            udd = None
        source = self.source if self.source in (
            "primary", "selected", "dedicated", "none") else "none"
        if chromium or udd_corrupt:
            # A Chromium/corrupt dir beside a primary/selected
            # claim is a contradictory identity, not a profile.
            source = "none"
        if source == "dedicated" and \
                self.is_dedicated_fallback is not True:
            # Dedicated without the explicit-fallback flag is a
            # contradictory claim, never a dedicated identity.
            source = "none"
        try:
            from friday.browser_unknown import _bounded_note
            label = _bounded_note(self.label, 500) \
                if isinstance(self.label, str) else ""
            display = _bounded_note(self.display_name, 200) \
                if isinstance(self.display_name, str) \
                and self.display_name else None
        except Exception:
            label, display = "", None
        email = self.email_masked if isinstance(
            self.email_masked, str) else ""
        if "@" not in email and email:
            # A non-email "masked email" is withheld unless it
            # is already a masked placeholder.
            if set(email) - {"*", "."}:
                try:
                    from friday.browser_unknown import _bounded_note
                    email = _bounded_note(email, 200)
                    if "=" in email or " " in email:
                        email = "***"
                except Exception:
                    email = "***"
        if "@" in email:
            local, _, domain = email.rpartition("@")
            if "@" in local:
                # victim@evil@example.com: only the final
                # domain is identity; the middle is withheld.
                local = local.split("@")[0]
            # Only an already-masked local part (<=1 visible
            # char + stars) may pass; a "*" anywhere else
            # ("victim@example.com*") is not masking.
            visible = local.replace("*", "")
            if len(visible) > 1 or "*" not in local:
                email = (local[:1] + "***@" + domain) \
                    if domain else "***"
        return {
            "user_data_dir": udd,
            "profile_directory": self.profile_directory
            if source != "none"
            and isinstance(self.profile_directory, str)
            and len(self.profile_directory) <= 200
            and "/" not in self.profile_directory
            and "\\" not in self.profile_directory
            and self.profile_directory.strip() not in ("", ".", "..")
            and self.profile_directory == self.profile_directory.strip()
            and not self.profile_directory.endswith(".")
            and not any(ord(c) < 0x20 or ord(c) == 0x7f
                        or ord(c) in (0x200b, 0x200c, 0x200d,
                                      0xfeff)
                        for c in self.profile_directory)
            else None,
            "display_name": display,
            "source": source,
            "label": label,
            "email_masked": email[:200],
            "is_dedicated_fallback":
                self.is_dedicated_fallback is True,
            "configured_missing":
                self.configured_missing is True,
            "never_chromium": not chromium and not udd_corrupt,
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
        environ: Optional[Mapping[str, str]] = None,
        config_dir: Optional[Union[str, Path]] = None,
        home: Optional[Path] = None,
        platform: Optional[str] = None,
        ) -> ResolvedBrowserChoice:
    """Resolve which real Chrome profile to use on this device.

    - Profile settings (profile.toml) win when provided.
    - Else the legacy env/config selection, else the primary
      profile discovered in the real Chrome User Data dir. With
      nothing configured and a real profile discoverable, the
      answer is that primary profile (source="primary"), never
      "none" and never the dedicated fallback; "none" means no
      real profile could be discovered or a configured profile
      is missing.
    - The dedicated fallback is returned only when the caller
      explicitly opts in (use_dedicated_if_unset /
      explicit_dedicated_fallback) or settings explicitly chose it.
    - A configured-but-missing profile yields source="none" with a
      clear label; callers must refuse, not substitute.
    - environ/config_dir/home/platform isolate resolution from
      the host process (tests, another profile); defaults read
      the real device environment exactly as before.
    """
    from friday.actions.chrome_profiles import (
        ChromeProfileError, default_user_data_dir, discover_profiles,
        primary_profile, resolve_profile, selection_from_settings)

    # Strict opt-in: "false"/1/None never select the dedicated
    # fallback profile.
    explicit = use_dedicated_if_unset is True or \
        explicit_dedicated_fallback is True
    env = _env(environ)
    if settings is None:
        try:
            _load(env, config_dir)
        except Exception:
            # Any unreadable config (mkdir/permission/...) is
            # unknown selection, never silently unset ->
            # primary substitution.
            if explicit:
                return _dedicated_choice()
            return ResolvedBrowserChoice(
                user_data_dir=None, profile_directory=None,
                display_name=None, source="none",
                label="Browser config corrupt/unreadable; "
                      "refusing to substitute another profile "
                      "or Chromium.", configured_missing=True)
    if settings is None and _configured_value_corrupt(
            env, config_dir):
        if explicit:
            return _dedicated_choice()
        return ResolvedBrowserChoice(
            user_data_dir=None, profile_directory=None,
            display_name=None, source="none",
            label="Configured Chrome profile value corrupt; "
                  "refusing to substitute another profile "
                  "or Chromium.", configured_missing=True)
    effective_home = home or _home_from_env(env, platform)
    udd = (_validated_user_data_dir(
               get_configured_user_data_dir(env, config_dir))
           or default_user_data_dir(platform, env, effective_home))

    if settings is not None:
        try:
            selection = selection_from_settings(
                settings, user_data_dir=udd, platform=platform,
                environ=env, home=effective_home)
        except ChromeProfileError as exc:
            return ResolvedBrowserChoice(
                user_data_dir=udd, profile_directory=None,
                display_name=None, source="none", label=exc_note(exc),
                configured_missing=True)
        if getattr(selection, "is_dedicated_fallback", False) is True:
            return _dedicated_choice()
        if selection.profile is not None:
            if isinstance(selection.user_data_dir, str) and \
                    selection.user_data_dir.strip() and \
                    _is_chromium_udd(selection.user_data_dir):
                # Settings route returned a Chromium dir:
                # never label it the real Chrome profile.
                if explicit:
                    return _dedicated_choice()
                return ResolvedBrowserChoice(
                    user_data_dir=None, profile_directory=None,
                    display_name=None, source="none",
                    label="Configured user-data dir is Chromium; "
                          "refusing to substitute another "
                          "profile.", configured_missing=True)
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
            label=selection.label, configured_missing=True)

    selection_text = get_configured_profile(env, config_dir)
    profiles = discover_profiles(udd) if udd else []
    if selection_text:
        profile = resolve_profile(selection_text, profiles=profiles)
        if profile is not None and isinstance(
                getattr(profile, "user_data_dir", None), str) \
                and _is_chromium_udd(profile.user_data_dir):
            profile = None
            if explicit:
                return _dedicated_choice()
            return ResolvedBrowserChoice(
                user_data_dir=None, profile_directory=None,
                display_name=None, source="none",
                label="Discovered profile is Chromium; "
                      "refusing to substitute another profile.",
                configured_missing=True)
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
            label="Configured Chrome profile "
                  "(selection withheld) "
                  "was not found in your real Chrome; refusing to "
                  "substitute another profile or Chromium.",
            configured_missing=True)
    profile = primary_profile(profiles=profiles)
    if profile is not None and isinstance(
            getattr(profile, "user_data_dir", None), str) \
            and _is_chromium_udd(profile.user_data_dir):
        profile = None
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
