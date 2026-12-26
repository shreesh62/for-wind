"""Protected roots: canonical folders destructive lanes must not touch.

One general mechanism, wired into every production lane that can
discard a working tree (terminal git/file writes, executor, panel
terminal, file mutation/tool/ops):

* The running JARVIS install folder is protected by default,
  derived from this module's runtime location -- never a
  hard-coded personal path. Approval is not a licence to
  checkout/reset/clean/delete the canonical tree.
* The profile may add roots via the ``terminal.protected_roots``
  setting (';'/newline separated absolute paths). It lives in
  the ``terminal.*`` namespace on purpose: profile import strips
  ``terminal.*`` as per-install authority, so an imported or
  restored profile can never silently change which folders this
  machine protects (paths are machine-specific anyway; the user
  re-adds them locally). Export/backup include the value (it is
  not a secret); restore strips it through the import lane.
* ``JARVIS_PROTECTED_ROOTS`` (pathsep list) adds roots from the
  environment, and callers may pass explicit roots.

Reads inside a protected root stay allowed everywhere; only
consequential/destructive operations refuse, even approved.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path, PurePath
from typing import Iterable, List, Optional

log = logging.getLogger("jarvis.protected_roots")

SETTING_KEY = "terminal.protected_roots"
ENV_VAR = "JARVIS_PROTECTED_ROOTS"
MAX_ROOTS = 32
MAX_ROOT_CHARS = 1000

_RESERVED = (
    {"con", "prn", "aux", "nul", "conin$", "conout$", "clock$"}
    | {f"com{i}" for i in range(0, 10)}
    | {f"lpt{i}" for i in range(0, 10)})
_DRIVE_RE = re.compile(r"^([A-Za-z]):([\\/].*)?$")


def _is_windows_shape(text: str) -> bool:
    return bool(_DRIVE_RE.match(text)) or "\\" in text


def _shape_text(value) -> str:
    """Path objects keep their spelling via as_posix():
    str(WindowsPath("/b")) is "\\b", which reads as an
    ambiguous root-relative path and was refused, while the
    same root spelled "/b" was accepted. A PureWindowsPath
    likewise judges by its own semantics on any host."""
    if isinstance(value, PurePath):
        return value.as_posix()
    return str(value)


def canonical_root_shape(value) -> str:
    """Validate one protected root and return its canonical
    spelling (pure logic; no filesystem access, so Windows
    shapes judge correctly on any host).

    Only unambiguous absolute paths count: POSIX ``/a/b`` or
    Windows drive ``C:\\a\\b``. Relative, drive-relative
    (``C:foo``), root-relative (``\\foo`` -- which drive?),
    tilde, UNC/device, wildcard, ADS and trailing-dot/space
    spellings are refused: each either depends on ambient
    state or names a different object than it claims."""
    if isinstance(value, PurePath):
        value = value.as_posix()
    if not isinstance(value, str):
        raise ValueError("protected root must be a path string")
    text = value.strip().strip("\"'")
    if not text or len(text) > MAX_ROOT_CHARS:
        raise ValueError("protected root is empty or too long")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ValueError("protected root contains controls")
    if text.startswith(("\\\\", "//")):
        raise ValueError(
            "UNC/device protected roots are refused; "
            "name a local absolute folder")
    drive = ""
    rest = text
    match = _DRIVE_RE.match(text)
    if match:
        if not match.group(2):
            raise ValueError(
                "drive-relative protected root refused; "
                "use an absolute path")
        drive = match.group(1).upper() + ":"
        rest = match.group(2)
    elif text.startswith("~"):
        raise ValueError(
            "tilde protected root refused; use an absolute path")
    elif not text.startswith("/"):
        raise ValueError(
            "protected root must be an absolute path")
    parts = []
    for part in re.split(r"[/\\]+", rest):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        if ":" in part:
            raise ValueError(
                "protected root contains an alternate-data-"
                "stream spelling")
        if any(c in part for c in '<>"|?*'):
            raise ValueError(
                "protected root contains wildcard/invalid "
                "characters")
        if part != part.strip() or part.rstrip(".") != part:
            raise ValueError(
                "protected root component has trailing "
                "dot/space spelling Windows strips")
        if part.split(".")[0].lower() in _RESERVED:
            raise ValueError(
                "protected root names a reserved device")
        parts.append(part)
    if drive:
        return drive + "\\" + "\\".join(parts) if parts \
            else drive + "\\"
    return "/" + "/".join(parts)


def _fold_key(shape: str) -> str:
    """Dedupe/comparison key: Windows shapes fold case and
    separators; POSIX shapes are case-sensitive."""
    if _is_windows_shape(shape):
        return shape.replace("\\", "/").rstrip("/").casefold()
    return shape.rstrip("/") or "/"


def parse_protected_roots(value, *, strict: bool = False
                          ) -> List[str]:
    """Parse a setting/env value into canonical root shapes.

    Accepts a ';'/newline separated string or a list/tuple of
    paths. Strict mode (panel write, registry resolve) raises
    on any invalid entry; lenient mode (runtime collection from
    a possibly hand-edited profile) skips invalid entries so one
    corrupt root cannot unprotect the valid ones -- the panel
    settings view flags the invalid value for repair."""
    items: List = []
    if value is None:
        items = []
    elif isinstance(value, (list, tuple)):
        items = list(value)
    elif isinstance(value, (str, PurePath)):
        items = re.split(r"[;\n]+", _shape_text(value))
    elif strict:
        raise ValueError(
            "protected roots must be a ';'-separated string")
    else:
        return []
    roots: List[str] = []
    seen = set()
    for item in items:
        if isinstance(item, str) and not item.strip():
            continue
        try:
            shape = canonical_root_shape(item)
        except ValueError:
            if strict:
                raise
            continue
        key = _fold_key(shape)
        if key in seen:
            continue
        seen.add(key)
        roots.append(shape)
        if len(roots) > MAX_ROOTS:
            if strict:
                raise ValueError(
                    f"at most {MAX_ROOTS} protected roots")
            return roots[:MAX_ROOTS]
    return roots


def validate_protected_roots_setting(value) -> str:
    """Canonical stored form of the profile setting."""
    return "; ".join(parse_protected_roots(value, strict=True))


def path_within_shape(candidate, root,
                      platform_name: Optional[str] = None
                      ) -> bool:
    """Pure containment: is ``candidate`` the root or inside it?

    Segment-wise (a sibling sharing a name prefix never
    matches), lexical '.'/'..' resolution, Windows shapes and
    win32 platforms compare case-insensitively."""
    try:
        cand = canonical_root_shape(candidate)
        base = canonical_root_shape(root)
    except ValueError:
        return False
    windows = platform_name == "win32" or _is_windows_shape(
        cand) or _is_windows_shape(base)
    # A win32 target folds case even for POSIX-shaped
    # spellings of the same folder (crazy217: CANONICAL/b.txt
    # judged a different folder than canonical/ on the
    # Windows PC, so cp into it was merely approval).
    cand_key = cand.replace("\\", "/").rstrip("/").casefold() \
        if windows else cand.rstrip("/")
    base_key = base.replace("\\", "/").rstrip("/").casefold() \
        if windows else base.rstrip("/")
    if not windows:
        cand_key = cand_key or "/"
        base_key = base_key or "/"
    return cand_key == base_key or cand_key.startswith(
        base_key.rstrip("/") + "/")


def default_install_root() -> Optional[Path]:
    """The running JARVIS install/canonical folder, derived
    from this module's location (``<root>/friday/...``).

    Refuses a filesystem root: protecting '/' or 'C:\\' would
    brick every file lane, and no install lives there."""
    try:
        root = Path(__file__).resolve().parents[1]
    except (OSError, RuntimeError, IndexError):
        return None
    if root.parent == root:
        return None
    return root


def _resolved(shape) -> Optional[Path]:
    text = _shape_text(shape)
    # Foreign-platform absolute shapes must not resolve
    # against this host's cwd (a Windows root on POSIX would
    # become a bogus folder inside the install tree and
    # protect by accident); pure shape comparison judges them.
    if _DRIVE_RE.match(text) and os.name != "nt":
        return None
    if text.startswith("/") and os.name == "nt":
        return None
    try:
        return Path(text).expanduser().resolve()
    except (OSError, RuntimeError, ValueError, TypeError):
        return None


def collect_protected_roots(settings=None, environ=None,
                            extra: Optional[Iterable] = None,
                            include_install: bool = True
                            ) -> List[Path]:
    """All protected roots for this process, resolved and
    deduped: install default + explicit + profile setting +
    environment. Symlinked spellings collapse to their target."""
    shapes: List = []
    if include_install:
        install = default_install_root()
        if install is not None:
            shapes.append(install)
    if extra:
        shapes.extend(
            p for p in extra
            if isinstance(p, (str, PurePath)) and _shape_text(p))
    if isinstance(settings, dict):
        raw = settings.get(SETTING_KEY)
        parsed = parse_protected_roots(raw)
        if isinstance(raw, str) and raw.strip() and not parsed:
            # Hand-edited/corrupt value protects nothing; say
            # so (count only, never echo the path) instead of
            # silently presenting the profile as protected.
            log.warning(
                "terminal.protected_roots set but no valid "
                "absolute root parsed; ignoring it")
        shapes.extend(parsed)
    env = os.environ if environ is None else environ
    if isinstance(env, dict):
        raw_env = env.get(ENV_VAR)
        if isinstance(raw_env, str) and raw_env:
            shapes.extend(
                p for p in raw_env.split(os.pathsep) if p)
    roots: List[Path] = []
    seen = set()
    for shape in shapes:
        resolved = _resolved(shape)
        if resolved is None or resolved in seen:
            continue
        seen.add(resolved)
        roots.append(resolved)
    return roots


def is_protected(path, roots, platform_name: Optional[str] = None
                 ) -> bool:
    """Is ``path`` inside any protected root? Host paths judge
    by resolved location (symlinks followed); Windows spellings
    also judge by pure shape so win32 behaviour is provable on
    any host."""
    if path is None:
        return False
    resolved = _resolved(path)
    for root in roots or ():
        root_resolved = _resolved(root)
        if resolved is not None and root_resolved is not None \
                and (resolved == root_resolved
                     or root_resolved in resolved.parents):
            return True
        if path_within_shape(path, root,
                             platform_name=platform_name):
            return True
    return False


def overlaps_protected(path, roots,
                       platform_name: Optional[str] = None
                       ) -> bool:
    """Path is inside a protected root OR contains one: a
    destructive tree operation (git checkout, move/delete of a
    parent folder) at an ancestor discards the protected tree
    inside it just as surely as operating in the root itself."""
    if is_protected(path, roots, platform_name=platform_name):
        return True
    resolved = _resolved(path)
    for root in roots or ():
        root_resolved = _resolved(root)
        if resolved is not None and root_resolved is not None \
                and resolved in root_resolved.parents:
            return True
        if path_within_shape(root, path,
                             platform_name=platform_name):
            return True
    return False


def protected_refusal(what: str) -> str:
    return (f"{what} in a protected canonical root is refused "
            "outright, even approved: it can discard or "
            "pollute the canonical working tree (reads and "
            "copying out stay allowed)")
