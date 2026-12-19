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
            key = f"{prefix}.{k}" if prefix else k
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
            raise FileNotFoundError(f"no such profile: {name}")
        with open(target, "rb") as fh:
            return Profile.from_dict(tomllib.load(fh))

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
