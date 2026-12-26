"""Confined, verified file mutation for the human operator.

fix98: mkdir/rename/copy/move/delete were honest no-plans
because no executor step existed that could prove its end
state. This is that step's mechanism:

* Confinement: every source and destination must resolve
  inside the user's home tree (symlink escapes refused by
  resolving before judging), secret/startup/reserved names
  keep the file tool's denylist, and a known-folder root or
  the home root itself can never be renamed/moved/deleted.
* No overwrite, ever: an existing destination is a refusal,
  not a replace prompt answered blindly.
* A bare filename source ("rename a.txt to b.txt") resolves
  by exact-name search of the known folders: exactly one
  match is used, zero or several is an honest refusal naming
  the ambiguity -- never a guessed file.
* Delete requires explicit confirmation (the consequential
  confirm lane) AND goes to the Recycle Bin (Windows
  SHFileOperation with FOF_ALLOWUNDO); there is no permanent
  -delete fallback. Off Windows, or with no recycle backend,
  delete refuses honestly.
* Verification: postconditions are checked on disk (source
  presence/absence, destination presence, SHA-256 equality
  for files, entry-count/bytes for folders) before any
  evidence string is returned.

Pure filesystem logic with injectable home/recycle so the
whole surface is fake-tested on the VM; the desktop surface
supplies the real home and the real recycle backend.
"""
from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import stat as stat_mod
import sys
import unicodedata
from pathlib import Path
from typing import Callable, Optional

from friday.human.os_actions import KNOWN_FOLDERS

OPS = ("mkdir", "rename", "copy", "move", "delete")

_EXECUTABLE_EXTS = frozenset({
    ".exe", ".bat", ".cmd", ".ps1", ".msi", ".scr", ".vbs",
    ".js", ".jse", ".jar", ".com", ".pif", ".hta", ".lnk",
    ".reg", ".dll", ".wsf", ".msh", ".cpl", ".inf"})


class FileMutationError(RuntimeError):
    """Refused or unverified mutation; message says which."""


_DENY_CONSTANTS = None
_SECRET_NAME_CACHE: dict = {}


def _deny_constants():
    """File-tool denylists, imported once (crazy126): the
    walk lanes call _denied_name per entry, and the import
    plus per-part Python scans dominated a 5000-file walk.
    The constants are immutable module data in file_tool."""
    global _DENY_CONSTANTS
    if _DENY_CONSTANTS is None:
        from friday.actions.file_tool import (
            _RESERVED_NAMES, _SECRET_NAME, _SECRET_PAIRS,
            _SECRET_PARTS, _STARTUP_NAMES, _STARTUP_PARTS)
        _DENY_CONSTANTS = (
            _RESERVED_NAMES, _SECRET_NAME, _SECRET_PAIRS,
            _SECRET_PARTS, _STARTUP_NAMES, _STARTUP_PARTS,
            frozenset(a for a, _b in _SECRET_PAIRS))
    return _DENY_CONSTANTS


def _denied_name(path: Path) -> Optional[str]:
    """Secret/startup/reserved-name refusal reason, reusing
    the file tool's denylists so every file lane judges names
    identically."""
    (_RESERVED_NAMES, _SECRET_NAME, _SECRET_PAIRS,
     _SECRET_PARTS, _STARTUP_NAMES, _STARTUP_PARTS,
     _pair_heads) = _deny_constants()
    parts = [p.lower() for p in path.parts]
    name = path.name.lower()
    # Sibling names repeat across folders in a walk; the
    # secret-name regex verdict is a pure function of the
    # name.  Bounded memo, cleared whole when full.
    _secret = _SECRET_NAME_CACHE.get(path.name)
    if _secret is None:
        _secret = bool(_SECRET_NAME.search(path.name))
        if len(_SECRET_NAME_CACHE) >= 8192:
            _SECRET_NAME_CACHE.clear()
        _SECRET_NAME_CACHE[path.name] = _secret
    if _secret:
        return f"{path.name!r} is a secret-bearing name"
    parts_set = set(parts)
    if parts_set & _SECRET_PARTS:
        return "path crosses a credential/system directory"
    if parts_set & _pair_heads and any(
            pair in _SECRET_PAIRS
            for pair in zip(parts, parts[1:])):
        return "path crosses a credential/startup location"
    if name in _STARTUP_NAMES or parts_set & _STARTUP_PARTS:
        return f"{path.name!r} is a startup location"
    if name.split(".")[0] in _RESERVED_NAMES:
        return f"{path.name!r} is a reserved device name"
    return None


def _validate_spelling(text: str, what: str) -> None:
    """Windows name traps in the raw spelling, judged before
    resolve() can normalise them away (files25): the file tool
    refuses these for create/read, and a rename/copy destination
    reaching a different object than its spelling claims (ADS
    stream, reserved device, trailing dot/space Windows strips,
    8.3 alias, wildcard/invalid characters, overlong component)
    is the same identity mismatch in this lane."""
    from friday.actions.file_tool import _RESERVED_NAMES
    for index, part in enumerate(re.split(r"[/\\]+", text)):
        if not part or part in (".", "..", "~"):
            continue
        if index == 0 and re.fullmatch(r"[A-Za-z]:", part):
            continue  # drive letter; confinement decides
        if len(part) > 255:
            raise FileMutationError(
                f"refusing {what} with an overlong name "
                f"component (over 255 characters)")
        if ":" in part:
            raise FileMutationError(
                f"refusing {what} with an alternate-data-stream "
                f"spelling {part!r}")
        if any(c in part for c in '<>"|?*') or any(
                ord(c) < 0x20 or ord(c) == 0x7F
                # Any format char (crazy289) beyond the
                # enumerated list is the same visible-twin
                # spoof: LRM/RLM, shorthand/musical format
                # controls, braille blank and the object
                # replacement char display as nothing.
                # ZWJ/ZWNJ stay legal (emoji/Indic names).
                or (unicodedata.category(c) == "Cf"
                    and ord(c) not in (0x200C, 0x200D))
                or ord(c) in (0x2800, 0xFFFC)
                # Bidi overrides spoof the displayed name/extension;
                # ZWJ/ZWNJ stay legal (emoji/Indic filenames).
                or ord(c) in (0x202A, 0x202B, 0x202C, 0x202D,
                              0x202E, 0x2066, 0x2067, 0x2068,
                              0x2069, 0xFEFF,
                              # Invisible format chars
                              # (crazy268): ZWSP / soft hyphen /
                              # word joiner make a name that
                              # displays as its visible twin.
                              # ZWJ/ZWNJ stay legal above.
                              0x200B, 0x00AD, 0x2060, 0x180E,
                              # Bidi/format-adjacent invisibles
                              # (crazy273): Arabic letter mark,
                              # combining grapheme joiner,
                              # invisible operators, deprecated
                              # format controls, interlinear
                              # annotation anchors, Hangul
                              # fillers and tag chars are the
                              # same visible-twin spoof.
                              0x061C, 0x034F, 0x2064, 0x206A,
                              0x206B, 0x206C, 0x206D, 0x206E,
                              0x206F, 0xFFF9, 0xFFFA, 0xFFFB,
                              0x115F, 0x1160, 0x3164, 0xFFA0,
                              0x17B4, 0x17B5)
                or 0xE0000 <= ord(c) <= 0xE0FFF
                for c in part):
            raise FileMutationError(
                f"refusing {what} with Windows-invalid "
                f"filename {part!r}")
        if part != part.strip(
                " \t\u00a0\u2000\u2001\u2002\u2003\u2004"
                "\u2005\u2006\u2007\u2008\u2009\u200a"
                "\u202f\u205f\u3000") or " ." in part or (
                part.rstrip(". ") != part
                and part.strip(". ") != ""):
            raise FileMutationError(
                f"refusing {what} with leading/trailing "
                f"dot/space filename {part!r}")
        if not part.strip(". "):
            raise FileMutationError(
                f"refusing {what} named only with dots/spaces")
        if re.fullmatch(r"[^.~]{1,6}~\d+(\..*)?", part):
            raise FileMutationError(
                f"refusing {what} with 8.3 short-name "
                f"spelling {part!r}")
        stem = part.split(".")[0].strip().lower().translate(
            {0xB9: "1", 0xB2: "2", 0xB3: "3"})
        if stem in _RESERVED_NAMES:
            raise FileMutationError(
                f"refusing {what} with reserved device "
                f"name {part!r}")


_UNICODE_SPACES = dict.fromkeys(
    (0x00A0, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004,
     0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200A,
     0x202F, 0x205F, 0x3000), " ")


def _fold_name(name: str) -> str:
    """Sibling identity fold: case-insensitive filesystems and
    normalisation-insensitive tools treat case twins and
    NFC/NFD twins as one file, so creating the twin is a
    collision, not a new file. Unicode-space spellings
    (crazy234: NBSP vs plain space) are visually the same
    name, so they fold together too."""
    return unicodedata.normalize(
        "NFC", name).translate(_UNICODE_SPACES).casefold()


def _sibling_fold(name: str) -> str:
    """Sibling identity fold (crazy324): like _fold_name
    but lower(), never casefold() -- ß is exact identity,
    not ss, so strasse.txt beside straße.txt is a
    different file, not a twin collision. Content/name
    substring search keeps casefold's wider fold."""
    return unicodedata.normalize(
        "NFC", name).translate(_UNICODE_SPACES).lower()


def _assert_no_sibling_twin(dst: Path, home: Path,
                            source: Optional[Path] = None) -> None:
    parent = dst.parent
    if not parent.is_dir():
        return
    folded = _sibling_fold(dst.name)
    try:
        entries = parent.iterdir()
    except OSError:
        return
    for count, entry in enumerate(entries):
        if count > 20000:
            break  # bounded scan; exact checks still apply
        if entry.name == dst.name:
            continue  # exact existence is judged by the caller
        if source is not None and entry == source \
                and parent == source.parent:
            continue  # case-only rename of the same file
        if _sibling_fold(entry.name) == folded:
            raise FileMutationError(
                f"{_display(dst, home)} collides with existing "
                f"{entry.name!r} (case/normalisation twin); "
                "refusing to create a twin file")


def _identity(path: Path):
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _display(path: Path, home: Path) -> str:
    try:
        rel = path.resolve().relative_to(home.resolve())
        return "~/" + rel.as_posix() if str(rel) != "." else "~"
    except (ValueError, OSError, RuntimeError):
        return path.name


def _confined(path: Path, home: Path) -> Path:
    """Resolved path inside home, or raise. Resolution first:
    a symlinked parent pointing outside home is an escape,
    however innocent the spelled path looks."""
    try:
        resolved = path.resolve()
        root = home.resolve()
    except (OSError, RuntimeError) as exc:
        raise FileMutationError(
            f"path {str(path)!r} cannot be resolved") from exc
    if resolved != root and root not in resolved.parents:
        raise FileMutationError(
            f"{_display(resolved, home)} is outside the home "
            "folder; refusing (confinement)")
    denied = _denied_name(resolved)
    if denied:
        raise FileMutationError(f"refusing: {denied}")
    return resolved


def _known_folder(value: str, home: Path) -> Optional[Path]:
    low = " ".join(value.strip().lower().split())
    low = low[:-len(" folder")] if low.endswith(" folder") \
        else low
    if low in KNOWN_FOLDERS:
        sub = KNOWN_FOLDERS[low]
        return home / sub if sub else home
    return None


def _resolve_source(value, home: Path) -> Path:
    """Existing source path. Bare names search known folders
    (exact match, unique only); paths resolve directly."""
    if not isinstance(value, str) or not value.strip() \
            or len(value) > 500 \
            or any(ord(ch) < 0x20 for ch in value):
        raise FileMutationError(f"refusing source {value!r}")
    _validate_spelling(value.strip("\"'"), "source")
    text = value.strip().strip("\"'")
    if text.startswith(("\\\\", "//")):
        raise FileMutationError("refusing UNC source path")
    known = _known_folder(text, home)
    if known is not None:
        raise FileMutationError(
            f"{text!r} is a known-folder root; refusing to "
            "rename/move/copy/delete it as a file")
    raw = text.replace("\\", "/")
    if "/" in raw or raw.startswith("~"):
        candidate = Path(raw).expanduser() \
            if raw.startswith(("~", "/")) or (
                len(raw) > 2 and raw[1] == ":") \
            else home / raw
        if candidate.is_symlink():
            # resolve() would silently substitute the target:
            # renaming the spelled link must not rename its
            # target under the target's identity.
            raise FileMutationError(
                f"{text!r} is a link; refusing to mutate "
                "through it (name its target explicitly)")
        resolved = _confined(candidate, home)
        if not resolved.exists():
            raise FileMutationError(
                f"{_display(resolved, home)} does not exist")
        return resolved
    # Bare filename: exact-name search, unique match only.
    matches = []
    for sub in KNOWN_FOLDERS.values():
        folder = home / sub if sub else home
        hit = folder / text
        if hit.exists() or hit.is_symlink():
            matches.append(hit)
    # De-duplicate (home itself is one of the search roots).
    unique = []
    for hit in matches:
        if hit not in unique:
            unique.append(hit)
    if not unique:
        raise FileMutationError(
            f"no file named {text!r} in Desktop/Documents/"
            "Downloads/Pictures/Music/Videos/Home; "
            "nothing was changed")
    if len(unique) > 1:
        where = ", ".join(_display(m, home) for m in unique)
        raise FileMutationError(
            f"{text!r} exists in several places ({where}); "
            "name the folder so the right file is changed")
    if unique[0].is_symlink():
        raise FileMutationError(
            f"{text!r} is a link; refusing to mutate through "
            "it (name its target explicitly)")
    return _confined(unique[0], home)


def _resolve_dest(value, home: Path, source: Optional[Path],
                  *, folder_dest: bool) -> Path:
    """Destination path (need not exist). Known-folder names
    mean that folder (copy/move) or inside it (mkdir);
    a bare name for rename is a sibling of the source."""
    if not isinstance(value, str) or not value.strip() \
            or len(value) > 500 \
            or any(ord(ch) < 0x20 for ch in value):
        raise FileMutationError(f"refusing destination {value!r}")
    _validate_spelling(value.strip("\"'"), "destination")
    text = value.strip().strip("\"'")
    if text.startswith(("\\\\", "//")):
        raise FileMutationError("refusing UNC destination path")
    if ".." in Path(text.replace("\\", "/")).parts:
        raise FileMutationError(
            "refusing destination with '..' components")
    known = _known_folder(text, home)
    if known is not None:
        if folder_dest:
            if source is None:
                raise FileMutationError(
                    "destination folder without a source")
            return _confined_dest(known / source.name, home)
        # Known-folder root itself may legitimately be a
        # junction (OneDrive-redirected Documents).
        return _confined(known, home)
    raw = text.replace("\\", "/")
    if "/" in raw or raw.startswith("~"):
        # "Documents/Projects" style: a known-folder head is
        # that folder, not a literal subfolder of home named
        # the same (they coincide on a default profile, but
        # the known-folder meaning is the user's meaning).
        head, _, tail = raw.partition("/")
        known_head = _known_folder(head, home)
        if known_head is not None and not raw.startswith("~"):
            candidate = known_head / tail
        else:
            candidate = Path(raw).expanduser() \
                if raw.startswith(("~", "/")) or (
                    len(raw) > 2 and raw[1] == ":") \
                else home / raw
        return _confined_dest(candidate, home)
    if source is not None:
        return _confined_dest(source.parent / text, home)
    return _confined_dest(home / text, home)


def _confined_dest(candidate: Path, home: Path) -> Path:
    """Confined destination; a spelled final-component link
    (even a broken one, whose target resolve() would invent)
    is refused: writing through it creates/mutates the
    target, not the named destination."""
    if candidate.is_symlink():
        raise FileMutationError(
            f"destination {candidate.name!r} is a link; "
            "refusing to write through it")
    resolved = _confined(candidate, home)
    # Preserve the spelled final component: resolve() on a
    # case-insensitive filesystem canonicalises A.txt to the
    # existing a.txt, erasing a case-only rename's identity
    # (dst == src) before it can be recognised. The parent
    # is resolved (symlinked parents still confine via the
    # _confined check above); the name stays as spelled.
    try:
        return candidate.parent.resolve() / candidate.name
    except (OSError, RuntimeError):
        return resolved


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_stats(path: Path):
    """(entry count, total bytes), bounded walk."""
    count = 0
    total = 0
    for root, dirs, files in os.walk(path):
        count += len(dirs) + len(files)
        if count > 20000:
            raise FileMutationError(
                "folder too large to verify (over 20000 "
                "entries); refusing")
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError as exc:
                # An unstatable entry makes the byte total
                # unknown; equality of two unknowns must not
                # verify a folder copy/move.
                raise FileMutationError(
                    "folder contents unverifiable: an entry "
                    f"could not be stat-ed ({type(exc).__name__})"
                ) from exc
    return count, total


def _scan_tree_for_copy(src: Path) -> None:
    """Refuse copying a tree whose contents escape the checks
    applied to its root (files25): copytree follows symlinks,
    so a link inside the folder copied its outside-home target
    content into the destination before verification failed
    and left it there; secret/startup/reserved names inside
    were duplicated unchecked; special files cannot copy
    honestly. Renaming/moving the folder as one object keeps
    links as links and does not need this scan."""
    for root, dirs, files in os.walk(src):
        for name in list(dirs) + list(files):
            entry = Path(root) / name
            if entry.is_symlink():
                raise FileMutationError(
                    f"folder contains a link ({name!r}); "
                    "refusing to copy through it")
            denied = _denied_name(entry)
            if denied:
                raise FileMutationError(
                    f"folder contains {name!r}: {denied}; "
                    "refusing to copy it")
            try:
                mode = entry.lstat().st_mode
            except OSError as exc:
                raise FileMutationError(
                    "folder contents unverifiable: an entry "
                    "could not be stat-ed") from exc
            if not (stat_mod.S_ISREG(mode)
                    or stat_mod.S_ISDIR(mode)):
                raise FileMutationError(
                    f"folder contains a special file "
                    f"({name!r}); refusing to copy it")


def _cleanup_created(path: Path, identity) -> None:
    """Remove a destination this operation created (identity
    matched), never a racer's file that replaced it."""
    if identity is None or _identity(path) != identity:
        return
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError:
        pass


def _os_failure_wording(exc: OSError) -> str:
    """Error identity a user can act on: disk-full and
    locked/in-use are different problems with different
    fixes, and "OSError" names neither."""
    if exc.errno == errno.ENOSPC:
        return "disk full"
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EBUSY):
        return "locked, in use or read-only"
    return type(exc).__name__


def _copy_file_exclusive(src: Path, dst: Path,
                         before_hash: str) -> None:
    """Copy one file creating dst with O_EXCL: a destination
    appearing after the no-overwrite check is preserved, not
    overwritten (shutil.copy2 overwrites). A partial copy or
    a source that changed since its hash removes the partial
    destination we created."""
    created = None
    try:
        with src.open("rb") as fin, dst.open("xb") as fout:
            created = _identity(dst)
            shutil.copyfileobj(fin, fout)
            fout.flush()
            os.fsync(fout.fileno())
    except FileExistsError as exc:
        raise FileMutationError(
            "destination appeared during the operation; "
            "refusing to overwrite it") from exc
    except OSError as exc:
        _cleanup_created(dst, created)
        raise FileMutationError(
            f"copy failed ({_os_failure_wording(exc)}); "
            "partial destination removed") from exc
    except BaseException:
        _cleanup_created(dst, created)
        raise
    if _sha256(dst) != before_hash:
        _cleanup_created(dst, created)
        raise FileMutationError(
            "source changed during copy; destination "
            "removed, nothing verified")
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass  # content is verified; metadata is best-effort


def _copy_tree_exclusive(src: Path, dst: Path) -> None:
    """Copy a folder into a destination directory created
    exclusively first, so a racer's destination is preserved
    and a partial tree we created is cleaned up."""
    _scan_tree_for_copy(src)
    try:
        dst.mkdir()
    except FileExistsError as exc:
        raise FileMutationError(
            "destination appeared during the operation; "
            "refusing to overwrite it") from exc
    created = _identity(dst)
    try:
        shutil.copytree(src, dst, dirs_exist_ok=True)
    except (OSError, shutil.Error) as exc:
        _cleanup_created(dst, created)
        raise FileMutationError(
            f"folder copy failed "
            f"({type(exc).__name__}); partial destination "
            "removed") from exc
    except BaseException:
        # Cancel mid-copy must not leave a partial tree
        # claiming the destination name (crazy75).
        _cleanup_created(dst, created)
        raise


def _rename_noreplace(src: Path, dst: Path) -> None:
    """Rename that never replaces an existing destination.
    Windows os.rename already refuses; POSIX rename replaces,
    so Linux uses renameat2(RENAME_NOREPLACE) and other POSIX
    falls back to a hardlink claim for files (exclusive) --
    folders there re-check existence immediately before."""
    if sys.platform == "win32":
        os.rename(src, dst)
        return
    if sys.platform.startswith("linux"):
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        renameat2 = getattr(libc, "renameat2", None)
        if renameat2 is not None:
            AT_FDCWD = -100
            RENAME_NOREPLACE = 1
            result = renameat2(
                AT_FDCWD, os.fsencode(src),
                AT_FDCWD, os.fsencode(dst), RENAME_NOREPLACE)
            if result == 0:
                return
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err), str(src))
    if src.is_file():
        os.link(src, dst)  # exclusive claim; raises if dst exists
        src.unlink()
        return
    if os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, "destination exists",
                              str(dst))
    os.rename(src, dst)


def windows_recycle(path: Path) -> None:
    """Send to the Recycle Bin via SHFileOperationW
    (FOF_ALLOWUNDO). Raises FileMutationError off Windows or
    on shell failure; never falls back to permanent delete."""
    if sys.platform != "win32":
        raise FileMutationError(
            "recycle bin is only available on Windows; "
            "refusing permanent delete")
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", wintypes.WORD),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR)]

    FO_DELETE = 0x0003
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    # pFrom is a double-null-terminated list.
    op.pFrom = str(path) + "\0\0"
    op.fFlags = (FOF_ALLOWUNDO | FOF_NOCONFIRMATION
                 | FOF_SILENT | FOF_NOERRORUI)
    result = ctypes.windll.shell32.SHFileOperationW(
        ctypes.byref(op))
    if result != 0 or op.fAnyOperationsAborted:
        raise FileMutationError(
            f"recycle bin refused {_display(path, Path.home())} "
            f"(shell code {result}); file left in place")


def mutate_file(op, source="", dest="", *, home=None,
                recycle: Optional[Callable[[Path], None]] = None,
                confirmed: bool = False,
                protected_roots=None) -> str:
    """Run one confined, verified file mutation; return the
    evidence string or raise FileMutationError.

    ``source``/``dest`` are planner spellings: bare filename,
    known-folder name, ~/path, home-relative path or absolute
    path inside home. ``confirmed`` is the consequential
    confirm lane's exact approval, required for delete."""
    if op not in OPS:
        raise FileMutationError(f"unknown file operation {op!r}")
    home = Path(home) if home is not None else Path.home()
    # Protected canonical roots (crazy119): install default +
    # caller/profile roots + env. Consequential ops touching
    # them refuse even confirmed; copying OUT is a read.
    from friday.protected_roots import (
        collect_protected_roots, is_protected,
        overlaps_protected, protected_refusal)
    _protected = collect_protected_roots(
        extra=[p for p in protected_roots
               if isinstance(p, (str, Path)) and str(p)]
        if isinstance(protected_roots, (list, tuple)) else [])
    if op == "mkdir":
        target = _resolve_dest(dest or source, home, None,
                               folder_dest=False)
        if is_protected(target, _protected):
            raise FileMutationError(
                protected_refusal("creating a folder"))
        if target == home.resolve():
            raise FileMutationError(
                "refusing to create the home folder itself")
        if target.is_dir():
            return (f"evidence: file mkdir "
                    f"{_display(target, home)} verified "
                    "(folder already exists)")
        if target.exists() or target.is_symlink():
            raise FileMutationError(
                f"{_display(target, home)} already exists "
                "and is not a folder; refusing")
        if not target.parent.is_dir():
            raise FileMutationError(
                f"parent folder {_display(target.parent, home)} "
                "does not exist; refusing to create a chain")
        _assert_no_sibling_twin(target, home)
        try:
            target.mkdir()
        except OSError as exc:
            raise FileMutationError(
                f"could not create {_display(target, home)}: "
                f"{type(exc).__name__}") from exc
        if not target.is_dir():
            raise FileMutationError(
                f"mkdir {_display(target, home)} did not "
                "verify on disk")
        return (f"evidence: file mkdir "
                f"{_display(target, home)} verified")
    src = _resolve_source(source, home)
    if src.is_symlink():
        raise FileMutationError(
            f"{_display(src, home)} is a link; refusing to "
            "mutate through it")
    if not src.is_file() and not src.is_dir():
        raise FileMutationError(
            f"{_display(src, home)} is not a regular file or "
            "folder (special file); refusing to mutate it")
    src_identity = _identity(src)
    if src == home.resolve():
        raise FileMutationError("refusing to mutate the home "
                                "folder itself")
    if op == "delete":
        if overlaps_protected(src, _protected):
            raise FileMutationError(
                protected_refusal("deleting"))
        if confirmed is not True:
            raise FileMutationError(
                "delete needs exact confirmation first; "
                "nothing was deleted")
        if _identity(src) != src_identity:
            raise FileMutationError(
                "source changed since it was resolved; "
                "refusing to delete a different file")
        backend = recycle if recycle is not None \
            else windows_recycle
        try:
            backend(src)
        except FileMutationError:
            raise
        except OSError as exc:
            # A locked/full recycle refusal is named, never
            # a raw backend exception (crazy133); cancel
            # (KeyboardInterrupt) is not an OSError and
            # propagates untouched.
            raise FileMutationError(
                f"recycle of {_display(src, home)} failed: "
                f"{_os_failure_wording(exc)}; "
                "file left in place") from exc
        if src.exists() or src.is_symlink():
            raise FileMutationError(
                f"{_display(src, home)} still exists after "
                "recycle; delete not verified")
        return (f"evidence: file delete "
                f"{_display(src, home)} recycled verified")
    # rename / copy / move
    dst = _resolve_dest(dest, home, src,
                        folder_dest=op in ("copy", "move"))
    if is_protected(dst, _protected) or (
            op in ("rename", "move")
            and overlaps_protected(src, _protected)):
        raise FileMutationError(protected_refusal(op))
    # Exact spelling: Path equality is case-insensitive on
    # Windows, so dst == src would also refuse the case-only
    # rename a.txt -> A.txt, which is a real rename.
    if str(dst) == str(src):
        raise FileMutationError(
            "destination is the source itself; nothing to do")
    _case_only = (
        dst.parent == src.parent
        and _fold_name(dst.name) == _fold_name(src.name)
        and _identity(dst) == src_identity
        and src_identity is not None)
    if (dst.exists() or dst.is_symlink()) and not _case_only:
        raise FileMutationError(
            f"{_display(dst, home)} already exists; "
            "refusing to overwrite")
    _assert_no_sibling_twin(dst, home, source=src)
    if not dst.parent.is_dir():
        raise FileMutationError(
            f"destination folder "
            f"{_display(dst.parent, home)} does not exist")
    if src.is_dir() and src in dst.parents:
        # Into itself or any descendant: copytree recurses
        # creating a deepening tree until RecursionError.
        raise FileMutationError(
            "refusing to move/copy/rename a folder into "
            "itself or its own subfolder")
    if dst.suffix.lower() in _EXECUTABLE_EXTS and \
            src.suffix.lower() not in _EXECUTABLE_EXTS:
        raise FileMutationError(
            f"refusing to create executable-named "
            f"{dst.name!r} from {src.name!r}")
    is_file = src.is_file()
    try:
        # Hashing a locked/unreadable source is part of the
        # operation, not a raw backend leak (crazy178: copy
        # of a chmod-0 file raised bare PermissionError with
        # an absolute path before the wrapped copy began).
        before_hash = _sha256(src) if is_file else None
        before_stats = None if is_file else _tree_stats(src)
    except OSError as exc:
        raise FileMutationError(
            f"{op} {_display(src, home)} failed: "
            f"{_os_failure_wording(exc)}; "
            "nothing was changed") from exc
    if _identity(src) != src_identity:
        raise FileMutationError(
            "source changed since it was resolved; "
            "refusing to mutate a different file")
    try:
        if op == "copy":
            if is_file:
                _copy_file_exclusive(src, dst, before_hash)
            else:
                _copy_tree_exclusive(src, dst)
        else:  # rename / move: never replace a destination
            try:
                _rename_noreplace(src, dst)
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
                # Cross-device move: exclusive copy, verify
                # below, then remove the source only after
                # the destination proves identical.
                if is_file:
                    _copy_file_exclusive(src, dst, before_hash)
                else:
                    _copy_tree_exclusive(src, dst)
                if is_file:
                    if _sha256(dst) != before_hash:
                        _cleanup_created(dst, _identity(dst))
                        raise FileMutationError(
                            "cross-device move destination "
                            "differs; source kept")
                    src.unlink()
                else:
                    if _tree_stats(dst) != before_stats:
                        _cleanup_created(dst, _identity(dst))
                        raise FileMutationError(
                            "cross-device move destination "
                            "differs; source kept")
                    shutil.rmtree(src)
    except FileMutationError:
        raise
    except FileExistsError as exc:
        raise FileMutationError(
            f"{op} destination {_display(dst, home)} "
            "appeared during the operation; refusing to "
            "overwrite it") from exc
    except (OSError, shutil.Error) as exc:
        raise FileMutationError(
            f"{op} {_display(src, home)} -> "
            f"{_display(dst, home)} failed: "
            f"{_os_failure_wording(exc) if isinstance(exc, OSError) else type(exc).__name__}"
        ) from exc
    # Postcondition verification on disk, never the call's
    # return value alone.
    if not dst.exists():
        raise FileMutationError(
            f"{op} destination {_display(dst, home)} missing "
            "after the operation; not verified")
    if op in ("rename", "move") and src.exists() \
            and not _case_only:
        raise FileMutationError(
            f"source {_display(src, home)} still exists "
            f"after {op}; not verified")
    if _case_only:
        # On a case-insensitive filesystem src.exists() is
        # true for the renamed file itself; the exact
        # directory spelling is the proof.
        try:
            _names = {entry.name
                      for entry in dst.parent.iterdir()}
        except OSError:
            _names = set()
        if dst.name not in _names or src.name in _names:
            raise FileMutationError(
                f"case-only rename to {dst.name!r} did not "
                "verify on disk")
    if op == "copy" and not src.exists():
        _cleanup_created(dst, _identity(dst))
        raise FileMutationError(
            f"source {_display(src, home)} vanished during "
            "copy; destination removed, not verified")
    if is_file:
        if _sha256(dst) != before_hash:
            raise FileMutationError(
                f"destination content differs from source "
                f"after {op}; not verified")
        proof = f"sha256 {before_hash[:12]}"
    else:
        if _tree_stats(dst) != before_stats:
            if op == "copy":
                _cleanup_created(dst, _identity(dst))
            raise FileMutationError(
                f"destination folder contents differ after "
                f"{op}; not verified")
        proof = (f"{before_stats[0]} entries, "
                 f"{before_stats[1]} bytes")
    note = ""
    if op in ("rename", "move") and is_file and \
            src.suffix.lower() != dst.suffix.lower():
        # Renaming report.txt to report.pdf changes the name,
        # not the content; say so instead of letting the new
        # extension claim a conversion that never happened.
        note = (f"; extension changed "
                f"{src.suffix.lower() or '(none)'} -> "
                f"{dst.suffix.lower() or '(none)'} "
                "(content unchanged)")
    return (f"evidence: file {op} {_display(src, home)} -> "
            f"{_display(dst, home)} verified ({proof}){note}")
