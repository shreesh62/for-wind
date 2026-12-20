"""Profile storage: a folder per profile, profile.toml inside.

Layout (Windows):  %APPDATA%/Jarvis/Profiles/<slug>/profile.toml
                   %APPDATA%/Jarvis/Profiles/<slug>/memory/  (later slices)
Anywhere else the same shape under the given root. The root is injected,
never hard-coded to one person's machine, which is also what makes the
whole thing testable and portable.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Optional

from friday.profile.model import Profile, slugify

PROFILE_FILE = "profile.toml"
ACTIVE_FILE = "active-profile.txt"
_SECRET_HINTS = ("password", "secret", "token", "api_key", "apikey", "credential")


def default_profiles_root() -> Path:
    """Per-user profile root for this OS. No personal paths in code."""
    appdata = os.environ.get("APPDATA")
    if appdata:  # Windows
        return Path(appdata) / "Jarvis" / "Profiles"
    return Path.home() / ".jarvis" / "profiles"


# -- minimal TOML writer for our schema (str/int/float/bool/list/dict) ----
def _toml_key(k: str) -> str:
    # Dotted setting keys (voice.speed) must be quoted or TOML would
    # read them back as nested tables.
    import re
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k)


def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise TypeError(f"cannot serialise {type(v).__name__} to TOML")


def dumps_toml(data: Dict[str, Any]) -> str:
    lines: List[str] = []
    tables: List[str] = []

    def emit(prefix: str, table: Dict[str, Any]) -> None:
        scalars = {k: v for k, v in table.items()
                   if not isinstance(v, dict)
                   and not (isinstance(v, list) and v and isinstance(v[0], dict))}
        if prefix:
            tables.append(f"\n[{prefix}]")
            for k, v in scalars.items():
                tables.append(f"{_toml_key(k)} = {_toml_value(v)}")
        else:
            for k, v in scalars.items():
                lines.append(f"{_toml_key(k)} = {_toml_value(v)}")
        for k, v in table.items():
            safe_k = str(k).replace("\n", " ").replace("]", "")
            key = f"{prefix}.{_toml_key(safe_k)}" if prefix \
                else _toml_key(safe_k)
            if isinstance(v, dict):
                emit(key, v)
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                for item in v:
                    tables.append(f"\n[[{key}]]")
                    for ik, iv in item.items():
                        tables.append(f"{_toml_key(ik)} = {_toml_value(iv)}")

    emit("", data)
    return "\n".join(lines + tables).strip() + "\n"


def _strip_secrets(obj: Any) -> Any:
    """Defence in depth for export: drop anything that looks like a secret."""
    if isinstance(obj, dict):
        return {k: _strip_secrets(v) for k, v in obj.items()
                if not any(h in k.lower() for h in _SECRET_HINTS)}
    if isinstance(obj, list):
        return [_strip_secrets(v) for v in obj]
    return obj


class ProfileStore:
    """Create / load / save / export / import profiles under one root."""

    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root else default_profiles_root()

    def profile_dir(self, name: str) -> Path:
        return self.root / slugify(name)

    def exists(self, name: str) -> bool:
        return (self.profile_dir(name) / PROFILE_FILE).is_file()

    def active_profile(self) -> Optional[str]:
        """Slug recorded at last save; survives rename + restart."""
        try:
            slug = (self.root / ACTIVE_FILE).read_text(
                encoding="utf-8").strip()
        except OSError:
            return None
        return slug if slug and self.exists(slug) else None

    def set_active(self, name: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / (ACTIVE_FILE + ".tmp")
        tmp.write_text(slugify(name), encoding="utf-8")
        os.replace(tmp, self.root / ACTIVE_FILE)

    def list_profiles(self) -> List[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir()
                      if (p / PROFILE_FILE).is_file())

    def create(self, profile: Profile, *, overwrite: bool = False) -> Path:
        name = profile.user_name or "default"
        path = self.profile_dir(name)
        if self.exists(name) and not overwrite:
            # Slug collision ("A B" vs "a-b"): different person gets
            # a hashed folder instead of merging profiles.
            try:
                existing = self.load(name)
            except Exception:
                existing = None
            if existing is not None and \
                    existing.user_name != profile.user_name:
                import hashlib
                digest = hashlib.sha256(
                    name.encode()).hexdigest()[:8]
                path = self.root / f"{slugify(name)}-{digest}"
                path.mkdir(parents=True, exist_ok=True)
                (path / "memory").mkdir(exist_ok=True)
                target = path / PROFILE_FILE
                target.write_text(dumps_toml(profile.to_dict()),
                                  encoding="utf-8")
                return path
            raise FileExistsError(f"profile already exists: {name}")
        path.mkdir(parents=True, exist_ok=True)
        (path / "memory").mkdir(exist_ok=True)
        self.save(profile)
        return path

    def save(self, profile: Profile) -> Path:
        problems = profile.validate()
        if problems:
            raise ValueError("invalid profile: " + "; ".join(problems))
        path = self.profile_dir(profile.user_name or "default")
        path.mkdir(parents=True, exist_ok=True)
        target = path / PROFILE_FILE
        # Atomic write: a crash mid-save must not corrupt the profile.
        fd, tmp = tempfile.mkstemp(dir=str(path), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(dumps_toml(profile.to_dict()))
            os.replace(tmp, target)
            self.set_active(profile.user_name or "default")
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return target

    def load(self, name: str) -> Profile:
        target = self.profile_dir(name) / PROFILE_FILE
        if not target.is_file():
            # Hashed collision folder fallback.
            cands = sorted(self.root.glob(slugify(name) + "-*")) \
                if self.root.is_dir() else []
            for cand in cands:
                if (cand / PROFILE_FILE).is_file():
                    target = cand / PROFILE_FILE
                    break
            else:
                raise FileNotFoundError(f"no such profile: {name}")
        raw = target.read_bytes()
        if not raw.strip():
            raise ValueError(
                "profile.toml is empty/truncated; refusing silent "
                "identity reset (quarantine + restore needed)")
        try:
            data = tomllib.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"profile.toml corrupt: {exc}") from exc
        if not (data.get("identity") or {}).get("user_name"):
            raise ValueError(
                "profile.toml has no identity; refusing silent reset")
        return Profile.from_dict(data)

    def quarantine(self, name: str) -> Optional[Path]:
        """Move a corrupt profile.toml aside, never delete it."""
        target = self.profile_dir(name) / PROFILE_FILE
        if not target.is_file():
            return None
        import time as _time
        dest = target.with_name(
            f"profile.toml.corrupt-{int(_time.time())}")
        os.replace(target, dest)
        return dest

    def export_profile(self, name: str, dest: Path) -> Path:
        """Export profile.toml with anything secret-looking stripped."""
        profile = self.load(name)
        data = _strip_secrets(profile.to_dict())
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(dumps_toml(data), encoding="utf-8")
        return dest

    def import_profile(self, src: Path, *, overwrite: bool = False) -> Profile:
        with open(src, "rb") as fh:
            profile = Profile.from_dict(_strip_secrets(tomllib.load(fh)))
        # Imported profiles never self-grant authority (B-H10).
        stripped = []
        if profile.autonomy_preset == "limitless":
            profile.autonomy_preset = "balanced"
            stripped.append("limitless preset -> balanced")
        if profile.standing_rules:
            profile.standing_rules = []
            stripped.append("standing rules removed")
        from friday.profile.model import AutonomyLevel
        for toggle, level in list(profile.toggle_levels.items()):
            if level > int(AutonomyLevel.ASK):
                profile.toggle_levels[toggle] = int(AutonomyLevel.ASK)
                stripped.append(f"{toggle} capped at ask")
        settings = dict(profile.settings or {})
        for key in list(settings):
            if key.startswith(("terminal.", "cloud.", "escalation.",
                               "browser.")):
                del settings[key]
                stripped.append(f"setting {key} removed")
        profile.settings = settings
        profile.import_stripped = stripped  # type: ignore[attr-defined]
        self.create(profile, overwrite=overwrite)
        return profile


class GuestProfile:
    """Ephemeral profile in a temp folder; deleted on close. For trying
    JARVIS (or a friend trying yours) without touching real data."""

    def __init__(self, profile: Optional[Profile] = None) -> None:
        self._tmp = tempfile.mkdtemp(prefix="jarvis-guest-")
        self.store = ProfileStore(Path(self._tmp))
        self.profile = profile or Profile(user_name="Guest")
        self.store.create(self.profile)

    def close(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def __enter__(self) -> "GuestProfile":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
