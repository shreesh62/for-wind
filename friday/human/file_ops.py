"""Confined file operations round 2 (crazy54): archive
extraction, duplicate finding, bulk rename, file search,
recent files and disk space.

These lanes did not exist: a request to unzip, find
duplicates, rename in bulk, search contents, list recent
files or report free space had no verified mechanism and
would be improvised through GUI/terminal. Each operation
here follows the file-mutation lane's rules:

* Confinement to the home tree, secret/startup/reserved
  names refused or excluded, final-component links never
  followed or written through.
* Archive members are ALL validated before anything is
  written (traversal, absolute/drive/UNC spellings, link and
  device members, secret names, duplicate/twin members,
  member/byte caps); extraction creates a fresh destination
  exclusively, never overwrites, never applies member
  permissions, and removes its own partial output on failure.
* Duplicate identity is content (size + SHA-256), not name;
  hardlink aliases of one inode are not duplicates; symlinks
  and secret files are never hashed.
* Bulk rename is preview-first: preview changes nothing and
  binds a token to the exact entries/identities; apply needs
  exact confirmation, refuses a stale or tampered plan, and
  stages through temporary names so swaps and case-only
  renames cannot clobber, rolling back on failure.
* Search keeps name and content identity separate, never
  reads secret/symlink/binary/oversize content, and reports
  truncation instead of claiming completeness.
* Recent files order by mtime with a deterministic tie-break
  and flag future timestamps rather than hiding them.
* Disk space reports exact bytes; a used+free shortfall is
  reported as reserved, inconsistent backend figures are
  refused rather than rounded into a plausible lie.

Pure filesystem logic with injectable home/usage so the whole
surface is fake-tested on the VM.
"""
from __future__ import annotations

import datetime
import errno
import hashlib
import math
import os
import re
import shutil
import stat as stat_mod
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from friday.exc_note import exc_note
from friday.human.file_mutation import (
    FileMutationError, _UNICODE_SPACES,
    _cleanup_created, _confined,
    _denied_name, _display, _fold_name, _identity,
    _sibling_fold,
    _known_folder, _rename_noreplace, _resolve_dest,
    _resolve_source, _scan_tree_for_copy, _validate_spelling,
    windows_recycle)

MAX_MEMBERS = 10_000
MAX_TOTAL_BYTES = 2 * 1024 ** 3
MAX_FILE_BYTES = 1024 ** 3
MAX_ENTRIES = 20_000
MAX_CONTENT_BYTES = 1_000_000


class FileOpsError(RuntimeError):
    """Refused or unverified file operation; message says why."""


def _wrap(fn):
    try:
        return fn()
    except FileMutationError as exc:
        raise FileOpsError(exc_note(exc)) from exc


def _check_cap(value, name):
    if isinstance(value, bool) or not isinstance(value, int) \
            or value <= 0:
        raise FileOpsError(f"{name} must be a positive integer")
    return value


def _home(home) -> Path:
    return Path(home) if home is not None else Path.home()


def _protected(protected_roots):
    from friday.protected_roots import collect_protected_roots
    return collect_protected_roots(
        extra=[p for p in protected_roots
               if isinstance(p, (str, Path)) and str(p)]
        if isinstance(protected_roots, (list, tuple)) else [])


def _refuse_protected(path, protected_roots, what):
    from friday.protected_roots import (
        is_protected, protected_refusal)
    if is_protected(path, _protected(protected_roots)):
        raise FileOpsError(protected_refusal(what))


def _resolve_root(value, home: Path) -> Path:
    """Existing directory root inside home. Known-folder names
    mean that folder (a junction there is the profile's own
    redirection, judged by where it resolves); an explicit
    final-component link is refused so the searched tree is
    the named tree."""
    if not isinstance(value, str) or not value.strip() \
            or len(value) > 500:
        raise FileOpsError(f"refusing folder {value!r}")
    text = value.strip().strip("\"'")
    _wrap(lambda: _validate_spelling(text, "folder"))
    if text.startswith(("\\\\", "//")):
        raise FileOpsError("refusing UNC folder path")
    known = _known_folder(text, home)
    if known is not None:
        resolved = _wrap(lambda: _confined(known, home))
    else:
        raw = text.replace("\\", "/")
        head, _, tail = raw.partition("/")
        known_head = _known_folder(head, home) \
            if tail else None
        if known_head is not None and not raw.startswith("~"):
            candidate = known_head / tail
        elif raw.startswith(("~", "/")) or (
                len(raw) > 2 and raw[1] == ":"):
            candidate = Path(raw).expanduser()
        else:
            candidate = home / raw
        if candidate.is_symlink():
            raise FileOpsError(
                f"{text!r} is a link; refusing to scan "
                "through it (name its target explicitly)")
        resolved = _wrap(lambda: _confined(candidate, home))
    if not resolved.is_dir():
        raise FileOpsError(
            f"{_display(resolved, home)} is not an existing "
            "folder")
    return resolved


def _walk_files(root: Path, max_entries: int):
    """Deterministic bounded walk. Returns (files, skipped,
    truncated): files are regular non-secret Paths; symlinks,
    secret names and special files are counted, never followed
    or returned. Unreadable directories count as unreadable
    and make the scan incomplete."""
    files = []
    skipped = {"symlink": 0, "secret": 0, "special": 0,
               "unreadable": 0}
    seen = 0
    truncated = False
    stack = [root]
    # Fold memo (crazy126): sibling names repeat across
    # folders ("file_000.txt" in every directory) and the
    # final sort re-folds every name; _fold_name is pure.
    _fold_cache = {}

    def _fold(name):
        folded = _fold_cache.get(name)
        if folded is None:
            folded = _fold_name(name)
            _fold_cache[name] = folded
        return folded

    while stack:
        folder = stack.pop()
        try:
            entries = sorted(folder.iterdir(),
                             key=lambda p: (_fold(p.name),
                                            p.name))
        except OSError:
            skipped["unreadable"] += 1
            continue
        subdirs = []
        for entry in entries:
            seen += 1
            if seen > max_entries:
                truncated = True
                stack = []
                break
            if entry.is_symlink():
                skipped["symlink"] += 1
                continue
            if _denied_name(entry):
                skipped["secret"] += 1
                continue
            try:
                mode = entry.lstat().st_mode
            except OSError:
                skipped["unreadable"] += 1
                continue
            if stat_mod.S_ISDIR(mode):
                subdirs.append(entry)
            elif stat_mod.S_ISREG(mode):
                files.append(entry)
            else:
                skipped["special"] += 1
        stack.extend(reversed(subdirs))
    files.sort(key=lambda p: (_fold(p.name), p.name,
                              str(p.parent)))
    return files, skipped, truncated


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# -- archive extraction ---------------------------------------------

_ARCHIVE_SUFFIXES = (".zip", ".tar", ".tgz", ".tar.gz",
                     ".tar.bz2", ".tar.xz")


def _member_parts(name) -> Optional[list]:
    """Validated relative parts for an archive member, or
    None for a pure directory entry. Raises FileOpsError for
    any spelling that would land outside the destination or
    on a different object than its name claims."""
    if not isinstance(name, str) or not name \
            or len(name) > 1000 \
            or any(ord(c) < 0x20 for c in name):
        raise FileOpsError(f"refusing archive member {name!r}")
    if name.startswith(("\\\\", "//")) or re.match(
            r"[A-Za-z]:", name) or name.startswith(("/", "\\")):
        raise FileOpsError(
            f"refusing absolute archive member {name!r}")
    raw_parts = re.split(r"[/\\]+", name)
    parts = []
    for part in raw_parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise FileOpsError(
                f"refusing traversing archive member {name!r}")
        # Home/env spellings (crazy273) claim a location
        # outside the destination ("~/evil.txt",
        # "%USERPROFILE%/evil.txt", "$HOME/evil.txt");
        # extracting them into a literal "~" folder is a
        # different object than the member name claims.
        if part == "~" or re.fullmatch(
                r"%[A-Za-z_][A-Za-z0-9_]*%|\$[A-Za-z_]"
                r"[A-Za-z0-9_]*|\$\{[^}]+\}", part):
            raise FileOpsError(
                f"refusing home/env archive member {name!r}")
        _wrap(lambda p=part: _validate_spelling(p, "member"))
        parts.append(part)
    if not parts:
        return None
    probe = Path(*parts)
    denied = _denied_name(probe)
    if denied:
        raise FileOpsError(
            f"refusing archive member {name!r}: {denied}")
    for part in parts[:-1]:
        if _denied_name(Path(part)):
            raise FileOpsError(
                f"refusing archive member {name!r}: "
                "secret-bearing directory")
    return parts


def _validate_members(members, max_members, max_total,
                      max_file):
    """members: list of (name, size, is_dir). Returns
    (file plan [(parts, size)], total, dir parts) after every
    check; nothing has been written yet when this raises.
    Component identity is judged at every prefix, not only
    the full path (crazy109): Proj/x.txt + proj/y.txt are one
    folder on a case-insensitive filesystem and two on this
    one, so extracting both claims an end state Windows
    cannot hold; a dir entry under a file member is the same
    conflict spelled the other way."""
    if len(members) > max_members:
        raise FileOpsError(
            f"archive has over {max_members} members; refusing")
    plan = []
    dirs = []
    seen_folded = set()
    file_paths = set()
    prefix_spelling = {}
    total = 0
    for name, size, is_dir in members:
        parts = _member_parts(name)
        if parts is None:
            continue
        folded = "/".join(_fold_name(p) for p in parts)
        if folded in seen_folded:
            raise FileOpsError(
                f"archive member {name!r} duplicates or twins "
                "an earlier member; refusing")
        for i in range(1, len(parts) + 1):
            prefix = tuple(parts[:i])
            folded_prefix = "/".join(
                _fold_name(p) for p in prefix)
            known = prefix_spelling.setdefault(
                folded_prefix, prefix)
            if known != prefix:
                raise FileOpsError(
                    f"archive member {name!r} twins an "
                    "earlier member's folder "
                    "(case/normalisation); refusing")
            if i < len(parts) and folded_prefix in file_paths:
                raise FileOpsError(
                    f"archive member {name!r} nests under a "
                    "file member; refusing")
        if not is_dir and any(
                seen.startswith(folded + "/")
                for seen in seen_folded):
            raise FileOpsError(
                f"archive member {name!r} is a file where an "
                "earlier member needs a folder; refusing")
        seen_folded.add(folded)
        if is_dir:
            dirs.append(parts)
            continue
        if isinstance(size, bool) or not isinstance(size, int) \
                or size < 0:
            raise FileOpsError(
                f"archive member {name!r} has an invalid size")
        if size > max_file:
            raise FileOpsError(
                f"archive member {name!r} exceeds the "
                f"{max_file}-byte per-file cap; refusing")
        total += size
        if total > max_total:
            raise FileOpsError(
                "archive expands past the "
                f"{max_total}-byte cap; refusing")
        file_paths.add(folded)
        plan.append((parts, size))
    if not plan:
        raise FileOpsError("archive contains no files; "
                           "nothing to extract")
    return plan, total, dirs


def extract_archive(source, dest, *, home=None,
                    max_members=MAX_MEMBERS,
                    max_total_bytes=MAX_TOTAL_BYTES,
                    max_file_bytes=MAX_FILE_BYTES,
                    protected_roots=None) -> dict:
    """Extract a zip/tar archive into a fresh destination
    folder inside home. No overwrite, no member permissions,
    all members validated before the first write."""
    # Archive codecs are import-heavy (zipfile+tarfile ~13ms
    # cold) and only extraction needs them; the rest of
    # file_ops (search/rename/duplicates) stays light.
    import tarfile
    import zipfile
    home = _home(home)
    if not isinstance(dest, str) or not dest.strip():
        raise FileOpsError("extract dest must be text")
    max_members = _check_cap(max_members, "max_members")
    max_total_bytes = _check_cap(max_total_bytes,
                                 "max_total_bytes")
    max_file_bytes = _check_cap(max_file_bytes,
                                "max_file_bytes")
    src = _wrap(lambda: _resolve_source(source, home))
    if not src.is_file():
        raise FileOpsError("archive source is not a file")
    lowered = src.name.lower()
    if not lowered.endswith(_ARCHIVE_SUFFIXES):
        raise FileOpsError(
            f"{src.name!r} is not a zip/tar archive name")
    is_zip = lowered.endswith(".zip")
    dst = _wrap(lambda: _resolve_dest(dest, home, src,
                                      folder_dest=False))
    _refuse_protected(dst, protected_roots,
                      "extracting an archive")
    if dst.exists() or dst.is_symlink():
        raise FileOpsError(
            f"destination {_display(dst, home)} already "
            "exists; refusing to extract over it")
    if not dst.parent.is_dir():
        raise FileOpsError(
            f"destination folder "
            f"{_display(dst.parent, home)} does not exist")
    # Read and validate the whole member list first.
    try:
        if is_zip:
            archive = zipfile.ZipFile(src)
            infos = archive.infolist()
            members = []
            for info in infos:
                mode = (info.external_attr >> 16) & 0xFFFF
                if info.flag_bits & 0x1:
                    raise FileOpsError(
                        "archive is password-protected "
                        "(encrypted member); unlocking it "
                        "needs you to enter the password "
                        "yourself, refusing")
                if mode and stat_mod.S_ISLNK(mode):
                    raise FileOpsError(
                        f"archive member {info.filename!r} is "
                        "a link; refusing")
                # Permission-only modes (no file-type bits)
                # are ordinary files; judge the type only
                # when the archive actually recorded one.
                if stat_mod.S_IFMT(mode) and not (
                        stat_mod.S_ISREG(mode)
                        or stat_mod.S_ISDIR(mode)):
                    raise FileOpsError(
                        f"archive member {info.filename!r} is "
                        "a special file; refusing")
                members.append((info.filename, info.file_size,
                                info.is_dir()))
            plan, total, dir_parts = _validate_members(
                members, max_members, max_total_bytes,
                max_file_bytes)
            by_name = {i.filename: i for i in infos}
            readers = []
            for parts, size in plan:
                # Re-find the member by its validated parts;
                # duplicate names were already refused.
                match = [i for i in infos
                         if _member_parts(i.filename) == parts
                         and not i.is_dir()]
                if len(match) != 1:
                    raise FileOpsError(
                        "archive member identity is ambiguous")
                readers.append((parts, size, match[0]))
            del by_name

            def open_member(item):
                return archive.open(item[2])
        else:
            archive = tarfile.open(src, "r:*")
            infos = archive.getmembers()
            members = []
            for info in infos:
                if info.issym() or info.islnk():
                    raise FileOpsError(
                        f"archive member {info.name!r} is a "
                        "link; refusing")
                if not (info.isfile() or info.isdir()):
                    raise FileOpsError(
                        f"archive member {info.name!r} is a "
                        "special file; refusing")
                members.append((info.name, info.size,
                                info.isdir()))
            plan, total, dir_parts = _validate_members(
                members, max_members, max_total_bytes,
                max_file_bytes)
            readers = []
            for parts, size in plan:
                match = [i for i in infos
                         if _member_parts(i.name) == parts
                         and i.isfile()]
                if len(match) != 1:
                    raise FileOpsError(
                        "archive member identity is ambiguous")
                readers.append((parts, size, match[0]))

            def open_member(item):
                handle = archive.extractfile(item[2])
                if handle is None:
                    raise FileOpsError(
                        "archive member cannot be read")
                return handle
    except FileOpsError:
        raise
    except (OSError, zipfile.BadZipFile, tarfile.TarError,
            EOFError, RuntimeError) as exc:
        raise FileOpsError(
            f"cannot read archive {src.name!r}: "
            f"{type(exc).__name__}") from exc
    # Create the destination exclusively and stream each file
    # out with O_EXCL, counting actual bytes (headers can lie).
    try:
        dst.mkdir()
    except FileExistsError as exc:
        raise FileOpsError(
            "destination appeared during extraction; "
            "refusing to extract over it") from exc
    except OSError as exc:
        raise FileOpsError(
            f"could not create destination: "
            f"{type(exc).__name__}") from exc
    created = _identity(dst)
    written = 0
    try:
        # Explicit directory entries are part of the archive's
        # end state (empty folders included, crazy109); create
        # and verify them, never silently drop them.
        for parts in dir_parts:
            folder = dst.joinpath(*parts)
            folder.mkdir(parents=True, exist_ok=True)
            if folder.is_symlink() or not folder.is_dir():
                raise FileOpsError(
                    "extraction folder did not verify")
        for parts, size, _info in readers:
            target = dst.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.parent.is_symlink() or dst.resolve() \
                    not in target.parent.resolve().parents \
                    and target.parent.resolve() != dst.resolve():
                raise FileOpsError(
                    "extraction path escaped the destination")
            count = 0
            with open_member((parts, size, _info)) as fin, \
                    target.open("xb") as fout:
                for chunk in iter(
                        lambda: fin.read(1 << 20), b""):
                    count += len(chunk)
                    written += len(chunk)
                    if count > max_file_bytes \
                            or written > max_total_bytes:
                        raise FileOpsError(
                            "archive expands past its cap "
                            "while extracting; refusing")
                    fout.write(chunk)
            if count != size:
                raise FileOpsError(
                    f"archive member {'/'.join(parts)!r} "
                    "extracted size differs from its header; "
                    "not verified")
        if written != total:
            raise FileOpsError(
                "extracted bytes differ from the archive "
                "plan; not verified")
    except BaseException as exc:
        if created is not None and _identity(dst) == created:
            shutil.rmtree(dst, ignore_errors=True)
        if isinstance(exc, (FileOpsError, KeyboardInterrupt,
                            SystemExit)):
            # Cancel stays cancel (partial dest removed above);
            # wrapping it as a plain failure would let a caller
            # retry work the user just stopped.
            raise
        raise FileOpsError(
            "extraction failed ("
            f"{_failure_wording(exc) if isinstance(exc, OSError) else type(exc).__name__}"
            "); partial destination removed") from exc
    finally:
        archive.close()
    return {
        "dest": _display(dst, home),
        "files": len(readers),
        "bytes": written,
        "extracted": ["/".join(parts)
                      for parts, _s, _i in readers],
        "directories": ["/".join(parts)
                        for parts in dir_parts],
        "verified": True,
    }


# -- duplicate finder -------------------------------------------------

def find_duplicates(root, *, home=None, min_size=1,
                    max_entries=MAX_ENTRIES,
                    max_file_bytes=MAX_FILE_BYTES) -> dict:
    """Group files by identical content under ``root``.
    Identity is (size, SHA-256) over distinct inodes."""
    home = _home(home)
    if isinstance(min_size, bool) \
            or not isinstance(min_size, int) or min_size < 0:
        raise FileOpsError("min_size must be a non-negative "
                           "integer")
    max_entries = _check_cap(max_entries, "max_entries")
    max_file_bytes = _check_cap(max_file_bytes,
                                "max_file_bytes")
    folder = _resolve_root(root, home)
    files, skipped, truncated = _walk_files(folder, max_entries)
    skipped["too_large"] = 0
    by_size = {}
    aliases = 0
    seen_inodes = {}
    for path in files:
        try:
            st = path.stat()
        except OSError:
            skipped["unreadable"] += 1
            continue
        if st.st_size < min_size:
            continue
        if st.st_size > max_file_bytes:
            # Hashing an unbounded file to answer a duplicate
            # question is neither bounded nor honest about
            # completeness; name the skip instead.
            skipped["too_large"] += 1
            continue
        ident = (st.st_dev, st.st_ino)
        if ident in seen_inodes:
            aliases += 1  # same file, another name
            continue
        seen_inodes[ident] = path
        by_size.setdefault(st.st_size, []).append(
            (path, ident, st.st_mtime_ns))
    groups = []
    for size in sorted(by_size):
        candidates = by_size[size]
        if len(candidates) < 2:
            continue
        by_hash = {}
        for path, ident, mtime_ns in candidates:
            try:
                digest = _sha256_file(path)
                after = path.stat()
            except OSError:
                skipped["unreadable"] += 1
                continue
            if (after.st_dev, after.st_ino) != ident \
                    or after.st_size != size \
                    or after.st_mtime_ns != mtime_ns:
                # Changed while hashing: the digest names a
                # file that no longer exists; grouping on it
                # would be a false duplicate claim.
                skipped["unreadable"] += 1
                continue
            by_hash.setdefault(digest, []).append(path)
        for digest in sorted(by_hash):
            paths = by_hash[digest]
            if len(paths) > 1:
                groups.append({
                    "size": size,
                    "sha256": digest,
                    "paths": [_display(p, home)
                              for p in paths],
                })
    # Any excluded entry (secret/link/special/unreadable/
    # too-large) could have held a duplicate: the scan is
    # complete only over what it actually examined (crazy109).
    complete = not truncated and not any(skipped.values())
    return {
        "root": _display(folder, home),
        "groups": groups,
        "scanned": len(files),
        "skipped": skipped,
        "hardlink_aliases": aliases,
        "truncated": truncated,
        "complete": complete,
    }


# -- bulk rename ------------------------------------------------------

@dataclass(frozen=True)
class BulkRenameEntry:
    src: Path
    dst: Path
    identity: tuple
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class BulkRenamePlan:
    root: Path
    entries: tuple
    token: str
    unchanged: int = 0
    skipped: dict = None

    def preview_lines(self):
        return [f"{e.src.name} -> {e.dst.name}"
                for e in self.entries]


def _plan_token(entries) -> str:
    digest = hashlib.sha256()
    for e in entries:
        digest.update(repr((
            str(e.src), str(e.dst), e.identity, e.size,
            e.mtime_ns)).encode())
    return digest.hexdigest()


def preview_bulk_rename(root, *, home=None, prefix="",
                        suffix="", find=None, replace="",
                        template=None, start=1, extensions=None,
                        recursive=False) -> BulkRenamePlan:
    """Build (but do not apply) a bulk-rename plan for files
    directly under ``root`` (or recursively). Exactly one
    pattern style: template with {name}/{ext}/{n}, or
    prefix/suffix/find-replace on the stem."""
    home = _home(home)
    for value, name in ((prefix, "prefix"), (suffix, "suffix"),
                        (replace, "replace")):
        if not isinstance(value, str):
            raise FileOpsError(f"{name} must be text")
    if find is not None and (not isinstance(find, str)
                             or find == ""):
        raise FileOpsError("find must be non-empty text")
    if isinstance(start, bool) or not isinstance(start, int) \
            or start < 1:
        raise FileOpsError("start must be a positive integer")
    if template is not None:
        if not isinstance(template, str) or not template:
            raise FileOpsError("template must be non-empty text")
        if prefix or suffix or find is not None:
            raise FileOpsError(
                "template cannot combine with prefix/suffix/"
                "find-replace; pick one pattern")
        if template.count("{") != template.count("}") \
                or re.search(r"\{[^}]*\{|\}[^{]*\}", template):
            # An unbalanced template silently became a
            # literal name (crazy162), not the numbering
            # pattern it spelled.
            raise FileOpsError(
                "template braces are unbalanced")
        for field in re.findall(r"\{([^{}]*)\}", template):
            if not re.fullmatch(r"(name|ext|n(:0\d+d)?)",
                                field):
                raise FileOpsError(
                    f"unknown template field {{{field}}}")
    elif not (prefix or suffix or find is not None):
        raise FileOpsError(
            "no rename pattern given (prefix, suffix, "
            "find/replace or template)")
    if not isinstance(recursive, bool):
        raise FileOpsError("recursive must be a boolean")
    ext_filter = None
    if extensions is not None:
        # A bare string iterated as characters and an empty
        # list both silently matched nothing (crazy133); a
        # compound ".tar.gz" is a suffix identity, not the
        # final ".gz" alone.
        if not isinstance(extensions, (list, tuple)) \
                or not extensions:
            raise FileOpsError(
                "extensions must be a non-empty list of "
                "extension names")
        ext_filter = set()
        for ext in extensions:
            if not isinstance(ext, str) or not re.fullmatch(
                    r"\.?[A-Za-z0-9]{1,8}"
                    r"(?:\.[A-Za-z0-9]{1,8})*",
                    ext.strip()):
                raise FileOpsError(
                    "extensions must be extension names")
            ext_filter.add(
                "." + ext.strip().lstrip(".").lower())
    folder = _resolve_root(root, home)
    if recursive:
        files, skipped, truncated = _walk_files(
            folder, MAX_ENTRIES)
        if truncated:
            raise FileOpsError(
                "folder too large to plan a bulk rename "
                "honestly; narrow the folder")
    else:
        files, skipped, truncated = [], {
            "symlink": 0, "secret": 0, "special": 0,
            "unreadable": 0}, False
        try:
            entries = sorted(folder.iterdir(),
                             key=lambda p: (_fold_name(p.name),
                                            p.name))
        except OSError as exc:
            raise FileOpsError(
                "folder cannot be listed") from exc
        for entry in entries:
            if entry.is_symlink():
                skipped["symlink"] += 1
            elif _denied_name(entry):
                skipped["secret"] += 1
            elif entry.is_dir():
                continue  # folders are never bulk-renamed
            elif entry.is_file():
                files.append(entry)
            else:
                skipped["special"] += 1
    from friday.human.file_mutation import _EXECUTABLE_EXTS
    entries = []
    unchanged = 0
    number = start
    for src in files:
        if ext_filter is not None and not any(
                src.name.lower().endswith(ext)
                and len(src.name) > len(ext)
                for ext in ext_filter):
            continue
        stem, ext = src.stem, src.suffix
        if template is not None:
            def _field(match, stem=stem, ext=ext,
                       number=number):
                field = match.group(1)
                if field == "name":
                    return stem
                if field == "ext":
                    return ext
                if field == "n":
                    return str(number)
                return format(number, field[2:])
            new_name = re.sub(r"\{([^{}]*)\}", _field, template)
            number += 1
        else:
            new_stem = stem
            if find is not None:
                new_stem = new_stem.replace(find, replace)
            new_name = f"{prefix}{new_stem}{suffix}{ext}"
        if new_name == src.name:
            unchanged += 1
            continue
        _wrap(lambda n=new_name: _validate_spelling(
            n, "renamed file"))
        if "/" in new_name or "\\" in new_name:
            raise FileOpsError(
                f"pattern produces a path, not a name: "
                f"{new_name!r}")
        dst = src.parent / new_name
        if _denied_name(dst):
            raise FileOpsError(
                f"pattern produces refused name {new_name!r}")
        if dst.suffix.lower() in _EXECUTABLE_EXTS \
                and src.suffix.lower() not in _EXECUTABLE_EXTS:
            raise FileOpsError(
                f"pattern would create executable-named "
                f"{new_name!r}")
        st = src.stat()
        entries.append(BulkRenameEntry(
            src=src, dst=dst,
            identity=(st.st_dev, st.st_ino),
            size=st.st_size, mtime_ns=st.st_mtime_ns))
    # Collision identity: duplicate/twin targets, and targets
    # occupied by non-participants. A target that is another
    # participant's source (swap) or the file itself (case-only)
    # is staged safely at apply time.
    # Exact-string identity: Path equality is case-insensitive
    # on Windows, which would make a case-only target equal
    # to its own source and every participant check vacuous.
    participant_srcs = {str(e.src) for e in entries}
    seen_targets = {}
    for e in entries:
        key = (str(e.dst.parent), _sibling_fold(e.dst.name))
        if key in seen_targets:
            raise FileOpsError(
                f"pattern sends two files to {e.dst.name!r}; "
                "refusing")
        seen_targets[key] = e
        if (e.dst.exists() or e.dst.is_symlink()) \
                and str(e.dst) not in participant_srcs \
                and _identity(e.dst) != e.identity:
            raise FileOpsError(
                f"target {e.dst.name!r} already exists; "
                "refusing to overwrite")
        parent = e.dst.parent
        for sibling in parent.iterdir():
            if sibling.name == e.dst.name \
                    or str(sibling) in participant_srcs:
                continue
            if _sibling_fold(sibling.name) == _sibling_fold(e.dst.name):
                raise FileOpsError(
                    f"target {e.dst.name!r} collides with "
                    f"existing {sibling.name!r} "
                    "(case/normalisation twin); refusing")
    plan_entries = tuple(entries)
    return BulkRenamePlan(
        root=folder, entries=plan_entries,
        token=_plan_token(plan_entries),
        unchanged=unchanged, skipped=skipped)


def apply_bulk_rename(plan, *, confirmed=False,
                      protected_roots=None) -> dict:
    """Apply a previewed plan. Exact confirmation required;
    the plan must still describe the files on disk."""
    if confirmed is not True:
        raise FileOpsError(
            "bulk rename needs exact confirmation of the "
            "preview first; nothing was renamed")
    if not isinstance(plan, BulkRenamePlan) or not plan.entries:
        raise FileOpsError(
            "bulk rename plan is empty; nothing to apply")
    if _plan_token(plan.entries) != plan.token:
        raise FileOpsError(
            "bulk rename plan does not match its preview "
            "token; re-preview before applying")
    for e in plan.entries:
        _refuse_protected(e.src, protected_roots,
                          "bulk renaming")
        _refuse_protected(e.dst, protected_roots,
                          "bulk renaming")
    # Revalidate the plan's own invariants, not only its
    # token (crazy109): a plan object whose token was
    # recomputed after editing must not rename onto a secret/
    # executable/reserved/ADS name, across folders, or out of
    # the previewed root. The token binds the preview; these
    # checks bind what a preview may ever contain.
    from friday.human.file_mutation import _EXECUTABLE_EXTS
    participant_srcs = {str(e.src) for e in plan.entries}
    seen_targets = set()
    for e in plan.entries:
        if e.src.parent != e.dst.parent \
                or str(e.src) == str(e.dst) \
                or plan.root not in e.src.parents:
            raise FileOpsError(
                "bulk rename plan entry escapes its previewed "
                "folder; re-preview before applying")
        _wrap(lambda n=e.dst.name: _validate_spelling(
            n, "renamed file"))
        if _denied_name(e.dst) or _denied_name(e.src) \
                or e.src.is_symlink():
            raise FileOpsError(
                f"bulk rename plan names refused file "
                f"{e.dst.name!r}; re-preview before applying")
        if e.dst.suffix.lower() in _EXECUTABLE_EXTS \
                and e.src.suffix.lower() not in _EXECUTABLE_EXTS:
            raise FileOpsError(
                f"bulk rename plan would create "
                f"executable-named {e.dst.name!r}; refusing")
        key = (str(e.dst.parent), _sibling_fold(e.dst.name))
        if key in seen_targets:
            raise FileOpsError(
                "bulk rename plan sends two files to one "
                "name; re-preview before applying")
        seen_targets.add(key)
        try:
            siblings = list(e.dst.parent.iterdir())
        except OSError:
            siblings = []
        for sibling in siblings:
            if sibling.name == e.dst.name \
                    or str(sibling) in participant_srcs:
                continue
            if _sibling_fold(sibling.name) == _sibling_fold(
                    e.dst.name):
                raise FileOpsError(
                    f"target {e.dst.name!r} collides with "
                    f"existing {sibling.name!r} "
                    "(case/normalisation twin); refusing")
    for e in plan.entries:
        try:
            st = e.src.stat()
        except OSError as exc:
            raise FileOpsError(
                f"{e.src.name!r} vanished since the preview; "
                "re-preview") from exc
        if (st.st_dev, st.st_ino) != e.identity \
                or st.st_size != e.size \
                or st.st_mtime_ns != e.mtime_ns:
            raise FileOpsError(
                f"{e.src.name!r} changed since the preview; "
                "re-preview before applying")
        if (e.dst.exists() or e.dst.is_symlink()) \
                and str(e.dst) not in participant_srcs \
                and _identity(e.dst) != e.identity:
            raise FileOpsError(
                f"target {e.dst.name!r} appeared since the "
                "preview; refusing to overwrite it")
    # Stage every file to a temporary name first: swaps and
    # case-only renames then cannot clobber a participant.
    staged = []   # (entry, temp_path)
    done = []     # entries already at their destination
    try:
        for index, e in enumerate(plan.entries):
            temp = e.src.parent / (
                f".jarvis-rename-{plan.token[:8]}-{index}.tmp")
            if temp.exists() or temp.is_symlink():
                raise FileOpsError(
                    "rename staging name already exists; "
                    "refusing")
            _rename_noreplace(e.src, temp)
            staged.append((e, temp))
        for e, temp in staged:
            _rename_noreplace(temp, e.dst)
            done.append(e)
    except BaseException as exc:
        # Roll back: destinations back to sources, staged
        # temps back to sources; count what could not be
        # restored instead of claiming a clean rollback.
        rollback_failed = 0
        for e in done:
            try:
                _rename_noreplace(e.dst, e.src)
            except OSError:
                rollback_failed += 1
        for e, temp in staged:
            if e in done:
                continue
            try:
                if temp.exists() and e.src.name not in {
                        entry.name for entry in
                        e.src.parent.iterdir()}:
                    # exact spelling: a case-only destination
                    # already at e.dst must not block restore
                    # of the staged temp to e.src
                    _rename_noreplace(temp, e.src)
            except OSError:
                rollback_failed += 1
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise  # cancel stays cancel, after rollback
        restored = ("all files restored"
                    if not rollback_failed else
                    f"rollback incomplete: {rollback_failed} "
                    "file(s) not restored")
        raise FileOpsError(
            f"bulk rename stopped after {len(done)} of "
            f"{len(plan.entries)} renames committed "
            f"({type(exc).__name__}); {restored}") from exc
    for e in plan.entries:
        if not e.dst.is_file() or _identity(e.dst) != e.identity:
            raise FileOpsError(
                f"renamed {e.dst.name!r} did not verify on "
                "disk")
    return {"renamed": len(plan.entries), "verified": True,
            "preview": plan.preview_lines()}


# -- file search ------------------------------------------------------

def _exact_fold(name: str) -> str:
    """Exact-name identity fold (crazy234): NFC, unicode
    spaces and lower-casing only -- never casefold's
    ß->ss / ligature expansions, which name different
    files."""
    return unicodedata.normalize(
        "NFC", name).translate(_UNICODE_SPACES).lower()


def _search_fold(name: str) -> str:
    """Substring-search fold (crazy359): like _fold_name
    plus compatibility spelling -- a fullwidth query
    ("ｒｅｐｏｒｔ．pdf" from dictation/another keyboard)
    searches the same name as its ASCII spelling, and
    stray format characters in the query are padding.
    Search only: exact identity and sibling-twin identity
    keep their narrower folds, so a fullwidth twin on
    disk is still a different file there.  ZWNJ/ZWJ are
    kept: they are legal, meaning-bearing name characters
    (crazy342), not padding."""
    out = unicodedata.normalize("NFKC", name)
    out = "".join(
        c for c in out
        if unicodedata.category(c) != "Cf"
        or c in ("\u200c", "\u200d"))
    return out.translate(_UNICODE_SPACES).casefold()


def _decode_search_text(raw: bytes):
    """(text, skip_kind) for content search (run69).

    Windows editors save text as UTF-16LE/BE or UTF-8
    with a BOM, and legacy ANSI files are cp1252; strict
    UTF-8 counted the first binary (NUL parity) and the
    second undecodable, so content search silently
    missed ordinary Windows notes. BOM/UTF-16/32 shapes
    decode through the state-text decoder; a BOM that
    lies about its payload stays undecodable, never
    reinterpreted. Search decodes strictly, without the
    state decoder's truncated-final-unit salvage: that
    salvage turned a lying BOM (UTF-16 BOM over plain
    ASCII, odd length) into plausible CJK text that was
    counted as examined, so skipped/complete lied and a
    needle in the dropped tail could fake a clean miss.
    Without a BOM, UTF-8 first, then cp1252 only when
    every byte is printable text (no controls beyond
    tab/CR/LF, no undefined cp1252 slots), so binary
    payloads stay binary/undecodable exactly as before.
    Decoded text carrying controls beyond tab/CR/LF is
    likewise undecodable in every codec, not just
    cp1252; a NUL character stays binary."""
    from friday.bounded_io import decode_state_text
    bom = raw.startswith((b"\xef\xbb\xbf", b"\xff\xfe",
                          b"\xfe\xff", b"\x00\x00\xfe\xff"))
    try:
        text = decode_state_text(raw,
                                 salvage_truncated=False)
    except (UnicodeDecodeError, ValueError):
        if bom or b"\x00" in raw[:8192]:
            return None, ("undecodable" if bom
                          else "binary")
        if any(byte < 0x20 and byte not in (9, 10, 13)
               or byte == 0x7F for byte in raw):
            return None, "undecodable"
        try:
            return raw.decode("cp1252"), None
        except UnicodeDecodeError:
            return None, "undecodable"
    if "\x00" in text:
        return None, "binary"
    if any(unicodedata.category(ch) == "Cc"
           and ch not in "\t\r\n" for ch in text):
        return None, "undecodable"
    return text, None


def search_files(root, query, *, home=None, mode="name",
                 limit=100,
                 max_content_bytes=MAX_CONTENT_BYTES,
                 max_entries=MAX_ENTRIES) -> dict:
    """Literal search by file name, by text content, or both.
    Name identity is the file's own name, never its parent
    path; content identity is decoded text lines, never a
    secret/symlink/binary/oversize file."""
    home = _home(home)
    if not isinstance(query, str) or not query.strip() \
            or len(query) > 500:
        raise FileOpsError("search query must be non-empty text")
    # Surrounding space is dictation padding, not part of the
    # searched identity (crazy133).
    query = query.strip()
    if mode not in ("name", "content", "both", "exact"):
        raise FileOpsError(
            "search mode must be name, content, both or exact")
    limit = _check_cap(limit, "limit")
    max_content_bytes = _check_cap(max_content_bytes,
                                   "max_content_bytes")
    max_entries = _check_cap(max_entries, "max_entries")
    folder = _resolve_root(root, home)
    files, skipped, truncated = _walk_files(folder, max_entries)
    skipped.update({"binary": 0, "too_large": 0,
                    "undecodable": 0})
    # Unicode identity (crazy214): an NFC query is the same
    # name/content as its NFD spelling on disk, exactly as
    # sibling-twin identity already folds both.
    needle = _search_fold(query)
    # An extension-shaped name query (".pdf", "*.pdf") is a
    # suffix identity: report.pdf.bak and report.pdfx are not
    # PDFs, and "*.pdf" is not a literal file name.
    ext_needle = needle[1:] if needle.startswith("*.") \
        else needle
    # Compound extensions (".tar.gz") are suffix identities
    # too: a.tar.gz.bak is not a tarball (crazy109).
    is_ext = bool(re.fullmatch(
        r"\.[a-z0-9]{1,8}(?:\.[a-z0-9]{1,8})*", ext_needle))
    matches = []
    lines_truncated_any = False
    examined = 0
    _name_fold_cache = {}
    for path in files:
        examined += 1
        _folded_name = _name_fold_cache.get(path.name)
        if _folded_name is None:
            _folded_name = _search_fold(path.name)
            _name_fold_cache[path.name] = _folded_name
        if mode == "exact":
            # Full-name identity (crazy162): report.pdf is
            # not myreport.pdf or report.pdf.bak. Case is
            # folded, as name search; case-sensitive search
            # is a different, unowned shape. Exact folds
            # with lower(), not casefold() (crazy234):
            # casefold maps ß->ss, conflating straße.txt
            # with the different file STRASSE.txt.
            name_hit = _exact_fold(path.name) == _exact_fold(
                query)
        elif mode in ("name", "both") and is_ext:
            name_hit = _folded_name.endswith(ext_needle)
        else:
            name_hit = mode in ("name", "both") \
                and needle in _folded_name
        lines = []
        lines_truncated = False
        if mode in ("content", "both"):
            try:
                size = path.stat().st_size
            except OSError:
                skipped["unreadable"] += 1
                size = None
            if size is not None:
                if size > max_content_bytes:
                    skipped["too_large"] += 1
                else:
                    try:
                        # Bounded read: a file growing past the
                        # cap between stat and read must not be
                        # read wholly into memory (crazy109).
                        with path.open("rb") as handle:
                            raw = handle.read(
                                max_content_bytes + 1)
                    except OSError:
                        skipped["unreadable"] += 1
                        raw = None
                    if raw is not None and len(raw) \
                            > max_content_bytes:
                        skipped["too_large"] += 1
                        raw = None
                    if raw is not None:
                        text, skip_kind = \
                            _decode_search_text(raw)
                        if skip_kind is not None:
                            skipped[skip_kind] += 1
                        if text is not None:
                            all_lines = [
                                i + 1 for i, line in
                                enumerate(text.splitlines())
                                if needle in
                                _search_fold(line)]
                            lines = all_lines[:20]
                            # A capped line list is named,
                            # never silently complete.
                            lines_truncated = \
                                len(all_lines) > 20
        if name_hit or lines:
            matched = "both" if name_hit and lines else (
                "name" if name_hit else "content")
            lines_truncated_any = lines_truncated_any \
                or lines_truncated
            matches.append({
                "path": _display(path, home),
                "matched": matched,
                "lines": lines,
                "lines_truncated": lines_truncated,
                # Hidden means any component under the root,
                # not only the file's own name (crazy109).
                "hidden": any(
                    part.startswith(".") and len(part) > 1
                    for part in path.relative_to(
                        folder).parts),
            })
            if len(matches) >= limit and mode != "exact":
                # Truncated only when unexamined files remain;
                # limit == exact total is a complete scan, and
                # scanned counts only files actually examined.
                # Exact mode scans on (crazy250): the exact
                # spelling twin may sit past the limit, and
                # stopping early would return its folded twin.
                truncated = truncated or examined < len(files)
                break
    if mode == "exact" and matches:
        # Exact identity prefers the exact spelling
        # (crazy250): NFC/NFD and NBSP/space twins fold
        # together for a lone file, but when both
        # spellings exist the query names one of them, not
        # both. Case stays folded (crazy162: REPORT.PDF
        # and report.pdf are both exact matches), so the
        # preference compares lower-cased spellings, which
        # still distinguishes normalisation and spaces.
        # No exact spelling = the folded matches.
        exact = [m for m in matches
                 if m["path"].rsplit("/", 1)[-1].lower()
                 == query.lower()]
        if exact:
            matches = exact
        if len(matches) > limit:
            matches = matches[:limit]
            truncated = True
    # Excluded entries (secret/link/special/binary/oversize/
    # undecodable/unreadable) could have matched: complete is
    # claimed only over what was actually examined.
    complete = not truncated and not any(skipped.values()) \
        and not lines_truncated_any
    return {
        "root": _display(folder, home),
        "query": query,
        "mode": mode,
        "matches": matches,
        "scanned": examined,
        "skipped": skipped,
        "truncated": truncated,
        "complete": complete,
    }


# -- recent files -----------------------------------------------------

def recent_files(root, *, home=None, limit=20, now=None,
                 max_entries=MAX_ENTRIES) -> dict:
    """Most recently modified files under ``root``: mtime
    descending, path order breaking ties, future timestamps
    flagged."""
    home = _home(home)
    limit = _check_cap(limit, "limit")
    if limit > 1000:
        raise FileOpsError("limit must be at most 1000")
    max_entries = _check_cap(max_entries, "max_entries")
    if now is None:
        now = time.time()
    if isinstance(now, bool) \
            or not isinstance(now, (int, float)) \
            or not math.isfinite(now):
        # nan/inf comparisons would call every file
        # not-future (crazy133): a non-finite clock is no
        # clock at all.
        raise FileOpsError("now must be a finite timestamp")
    folder = _resolve_root(root, home)
    files, skipped, truncated = _walk_files(folder, max_entries)
    rows = []
    for path in files:
        try:
            st = path.stat()
        except OSError:
            skipped["unreadable"] += 1
            continue
        rows.append((path, st))
    # Top-limit selection (crazy126): _display() resolves
    # the path and home (filesystem syscalls), and the old
    # sort key paid it for every file to return `limit`
    # rows (~900ms of a 1055ms recent_files over 5000
    # files).  Rows older than the limit-th mtime cannot
    # enter the slice whatever their display spelling, so
    # display is computed only for definite rows plus the
    # tied-at-threshold rows competing for the last slots;
    # the selected rows then get the exact original sort.
    _disp = {}
    if len(rows) > limit:
        _threshold = sorted(
            (st.st_mtime_ns for _path, st in rows),
            reverse=True)[limit - 1]
        _definite = [row for row in rows
                     if row[1].st_mtime_ns > _threshold]
        _tied = [row for row in rows
                 if row[1].st_mtime_ns == _threshold]
        for _path, _st in _definite + _tied:
            _disp[id(_path)] = _display(_path, home)
        _tied.sort(key=lambda row: _disp[id(row[0])])
        rows = _definite + _tied[:limit - len(_definite)]
    rows.sort(key=lambda row: (
        -row[1].st_mtime_ns,
        _disp.get(id(row[0])) or _display(row[0], home)))
    return {
        "root": _display(folder, home),
        "files": [{
            "path": _disp.get(id(path)) or _display(path, home),
            "mtime": st.st_mtime,
            "size": st.st_size,
            "future": st.st_mtime > now,
            "partial": _is_partial_name(path.name),
            "hidden": any(
                part.startswith(".") and len(part) > 1
                for part in path.relative_to(folder).parts),
        } for path, st in rows[:limit]],
        "scanned": len(files),
        "skipped": skipped,
        "truncated": truncated,
        "complete": not truncated
        and not any(skipped.values()),
    }


# -- disk space -------------------------------------------------------

def _human_bytes(value: int) -> str:
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    amount = float(value)
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{value} B"
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{value} B"


def disk_space(path="home", *, home=None,
               usage: Optional[Callable] = None) -> dict:
    """Exact disk figures for the volume holding ``path``.
    Inconsistent backend numbers are refused, and a
    used+free shortfall is named reserved, not absorbed."""
    home = _home(home)
    if isinstance(path, str) and _known_folder(
            path.strip(), home) is not None:
        folder = _resolve_root(path, home)
    else:
        # A file path names its volume; a folder names itself.
        if not isinstance(path, str) or not path.strip():
            raise FileOpsError(f"refusing path {path!r}")
        text = path.strip().strip("\"'")
        _wrap(lambda: _validate_spelling(text, "path"))
        raw = text.replace("\\", "/")
        head, _, tail = raw.partition("/")
        known_head = _known_folder(head, home) if tail else None
        if known_head is not None and not raw.startswith("~"):
            candidate = known_head / tail
        elif raw.startswith(("~", "/")) or (
                len(raw) > 2 and raw[1] == ":"):
            candidate = Path(raw).expanduser()
        else:
            candidate = home / raw
        if candidate.is_symlink():
            raise FileOpsError(
                f"{text!r} is a link; name its target "
                "explicitly")
        folder = _wrap(lambda: _confined(candidate, home))
        if not folder.exists():
            raise FileOpsError(
                f"{_display(folder, home)} does not exist")
    backend = usage if usage is not None else shutil.disk_usage
    try:
        result = backend(folder)
    except Exception as exc:
        raise FileOpsError(
            f"disk space unavailable for "
            f"{_display(folder, home)}: "
            f"{type(exc).__name__}") from exc
    try:
        total, used, free = result
    except (TypeError, ValueError) as exc:
        raise FileOpsError(
            "disk space backend returned malformed figures"
        ) from exc
    for value, name in ((total, "total"), (used, "used"),
                        (free, "free")):
        if isinstance(value, bool) \
                or not isinstance(value, int) or value < 0:
            raise FileOpsError(
                f"disk space backend returned an invalid "
                f"{name} figure; refusing to report it")
    # Real backends (overlayfs, some Windows volumes) can
    # report used+free a hair over total: used is derived
    # from free blocks while free is what an unprivileged
    # user may allocate, and block accounting rounds.  A
    # small excess (<=0.5% of total) is normalised by
    # clamping the derived used figure so the reported
    # identity used+free+reserved == total stays exact;
    # gross inconsistency is still refused, never fudged.
    # Tolerance applies to any backend reporting real OS
    # figures (an injected lambda may wrap shutil.disk_usage
    # verbatim); gross excess is still refused below.  It is
    # proportional only, and only on a realistic volume: an
    # absolute floor would swallow gross inconsistency on a
    # tiny total (600+600 on 1000), where exact figures are
    # expected and any excess is refused.
    _excess_limit = total // 200 if total >= (1 << 20) else 0
    if total == 0 or used > total or free > total \
            or used + free - total > _excess_limit:
        raise FileOpsError(
            "disk space figures are inconsistent "
            f"(total={total}, used={used}, free={free}); "
            "refusing to report them")
    if used + free > total:
        # Clamp the derived used figure (see above) so
        # used+free+reserved == total exactly and reserved
        # is never negative; free (what the user can still
        # allocate) is reported verbatim.
        used = total - free
    reserved = total - used - free
    return {
        "path": _display(folder, home),
        "total": total,
        "used": used,
        "free": free,
        "reserved": reserved,
        "percent_used": round(used * 100.0 / total, 1),
        "percent_free": round(free * 100.0 / total, 1),
        "human": {
            "total": _human_bytes(total),
            "used": _human_bytes(used),
            "free": _human_bytes(free),
            "reserved": _human_bytes(reserved),
        },
    }


# -- properties / compress / empty-folder cleanup (crazy75) ----------
# Round 2 gaps: "how big is X / show properties" had no lane
# (the planner invented an app named "properties of X"),
# compressing had no confined mechanism (only extraction did),
# and empty-folder cleanup had no preview-then-confirm shape.
# Same rules as the rest of this module: confinement, secret/
# link exclusion, no overwrite, exact read-back or an honest
# incomplete/refusal, never a plausible guess.

_PARTIAL_SUFFIXES = (".crdownload", ".part", ".partial",
                     ".download", ".opdownload", ".tmp")


def _is_partial_name(name: str) -> bool:
    """A partial-download spelling is not a finished file,
    however ordinary it looks in a listing."""
    return name.lower().endswith(_PARTIAL_SUFFIXES)


def _windows_attr_flags(attrs) -> dict:
    """Windows FILE_ATTRIBUTE_* word -> identity flags.
    ``None`` (no attribute word on this platform) is unknown,
    never a fabricated False: a OneDrive placeholder or a
    system file must not be reported as an ordinary local
    file just because this OS cannot see the attribute."""
    if attrs is None or isinstance(attrs, bool) \
            or not isinstance(attrs, int):
        return {"readonly": "unknown", "hidden": "unknown",
                "system": "unknown",
                "cloud_placeholder": "unknown"}
    return {
        "readonly": bool(attrs & 0x1),        # READONLY
        "hidden": bool(attrs & 0x2),          # HIDDEN
        "system": bool(attrs & 0x4),          # SYSTEM
        # OFFLINE | RECALL_ON_OPEN | RECALL_ON_DATA_ACCESS:
        # content is not fully local (OneDrive on-demand).
        "cloud_placeholder": bool(
            attrs & (0x1000 | 0x40000 | 0x400000)),
    }


def _resolve_any_source(value, home: Path) -> Path:
    """Existing source for read/compress lanes: a known-folder
    root is a legitimate subject here (its properties, its
    archive), unlike mutation where it is refused."""
    if isinstance(value, str):
        known = _known_folder(value.strip().strip("\"'"), home)
        if known is not None:
            resolved = _wrap(lambda: _confined(known, home))
            if not resolved.exists():
                raise FileOpsError(
                    f"{_display(resolved, home)} does not exist")
            return resolved
    return _wrap(lambda: _resolve_source(value, home))


def _iso_utc(mtime: float) -> str:
    return datetime.datetime.fromtimestamp(
        mtime, datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")


def file_properties(source, *, home=None,
                    max_entries=MAX_ENTRIES) -> dict:
    """Exact properties of one confined file/folder: size in
    bytes, modification time, type, readonly/hidden/system/
    cloud-placeholder/shortcut/partial identity. A folder's
    totals are exact only when ``complete``; links, secrets
    and unreadable entries are counted, never followed or
    silently absorbed into the total."""
    home = _home(home)
    max_entries = _check_cap(max_entries, "max_entries")
    src = _resolve_any_source(source, home)
    if src.is_symlink():
        raise FileOpsError(
            f"{_display(src, home)} is a link; refusing to "
            "report its target's properties as its own")
    try:
        st = src.stat()
    except OSError as exc:
        raise FileOpsError(
            f"properties unavailable for "
            f"{_display(src, home)}: {type(exc).__name__}"
        ) from exc
    flags = _windows_attr_flags(
        getattr(st, "st_file_attributes", None))
    is_dir = stat_mod.S_ISDIR(st.st_mode)
    if not is_dir and not stat_mod.S_ISREG(st.st_mode):
        raise FileOpsError(
            f"{_display(src, home)} is not a regular file or "
            "folder (special file); no honest properties")
    # Hidden means any component under home, not only the
    # file's own name (crazy133, as search/recent).
    try:
        _rel_parts = src.relative_to(home.resolve()).parts
    except ValueError:
        _rel_parts = (src.name,)
    _hidden = flags["hidden"] is True or any(
        part.startswith(".") and len(part) > 1
        for part in _rel_parts)
    out = {
        "path": _display(src, home),
        "name": src.name,
        "kind": "folder" if is_dir else "file",
        "extension": "" if is_dir else src.suffix.lower(),
        "mtime": st.st_mtime,
        "modified_iso": _iso_utc(st.st_mtime),
        "readonly": bool(
            not st.st_mode & stat_mod.S_IWUSR
            or flags["readonly"] is True),
        "hidden": _hidden,
        "system": flags["system"],
        "cloud_placeholder": flags["cloud_placeholder"],
        "is_shortcut": src.suffix.lower() == ".lnk",
        "partial": _is_partial_name(src.name),
        "complete": True,
        "truncated": False,
        "skipped": {"symlink": 0, "secret": 0, "special": 0,
                    "unreadable": 0},
        "files": 0,
        "folders": 0,
    }
    if out["is_shortcut"]:
        # The shortcut's own bytes/date are reported; its
        # target is a different object and is never claimed
        # without the shell resolving it.
        out["target_resolved"] = False
        out["note"] = ("shortcut (.lnk): properties are the "
                       "shortcut's own, target not resolved")
    elif out["cloud_placeholder"] is True:
        out["note"] = ("cloud placeholder: content is not "
                       "fully on this disk")
    elif out["partial"]:
        out["note"] = "partial download, not a finished file"
    else:
        out["note"] = ""
    if not is_dir:
        out["size"] = st.st_size
        out["files"] = 1
    else:
        total = 0
        seen = 0
        stack = [src]
        while stack:
            folder = stack.pop()
            try:
                entries = sorted(
                    folder.iterdir(),
                    key=lambda p: (_fold_name(p.name), p.name))
            except OSError:
                out["skipped"]["unreadable"] += 1
                continue
            for entry in entries:
                seen += 1
                if seen > max_entries:
                    out["truncated"] = True
                    stack = []
                    break
                if entry.is_symlink():
                    out["skipped"]["symlink"] += 1
                    continue
                if _denied_name(entry):
                    out["skipped"]["secret"] += 1
                    continue
                try:
                    est = entry.lstat()
                except OSError:
                    out["skipped"]["unreadable"] += 1
                    continue
                if stat_mod.S_ISDIR(est.st_mode):
                    out["folders"] += 1
                    stack.append(entry)
                elif stat_mod.S_ISREG(est.st_mode):
                    out["files"] += 1
                    total += est.st_size
                else:
                    out["skipped"]["special"] += 1
        out["size"] = total
        out["complete"] = not out["truncated"] and not any(
            out["skipped"].values())
    out["human_size"] = _human_bytes(out["size"])
    return out


def _failure_wording(exc: OSError) -> str:
    if exc.errno == errno.ENOSPC:
        return "disk full"
    if exc.errno in (errno.EACCES, errno.EPERM, errno.EBUSY):
        return "locked, in use or read-only"
    return type(exc).__name__


def compress_archive(source, dest="", *, home=None,
                     max_members=MAX_MEMBERS,
                     max_total_bytes=MAX_TOTAL_BYTES,
                     max_file_bytes=MAX_FILE_BYTES,
                     protected_roots=None) -> dict:
    """Zip one confined file/folder into a fresh .zip inside
    home: no overwrite, secret/link/special contents refused
    before anything is written, case-twin members refused
    (the extract lane would reject the archive), caps bound
    the work, and the finished archive is reopened and
    CRC-verified before success is claimed. There is no
    password option: a password-protected archive is a human
    lane, never silently a plain zip."""
    import zipfile  # lazy: see extract_archive
    home = _home(home)
    max_members = _check_cap(max_members, "max_members")
    max_total_bytes = _check_cap(max_total_bytes,
                                 "max_total_bytes")
    max_file_bytes = _check_cap(max_file_bytes,
                                "max_file_bytes")
    if not isinstance(dest, str):
        # dest=None silently meant the default archive
        # (crazy162); a non-text dest is a caller error.
        raise FileOpsError("compress dest must be text")
    src = _resolve_any_source(source, home)
    if src.is_symlink() or not (src.is_file() or src.is_dir()):
        raise FileOpsError(
            f"{_display(src, home)} is not a regular file or "
            "folder; refusing to compress it")
    if dest:
        dst = _wrap(lambda: _resolve_dest(
            dest, home, src, folder_dest=False))
    else:
        stem = src.stem if src.is_file() else src.name
        dst = _wrap(lambda: _confined(
            src.parent / f"{stem}.zip", home))
    _refuse_protected(dst, protected_roots,
                      "writing an archive")
    if dst.suffix.lower() != ".zip":
        raise FileOpsError(
            f"destination {dst.name!r} is not a .zip name; "
            "refusing to create a differently-typed archive")
    if dst == src:
        raise FileOpsError(
            "destination is the source itself; nothing to do")
    if src.is_dir() and (dst == src or src in dst.parents):
        raise FileOpsError(
            "refusing to compress a folder into itself")
    if dst.exists() or dst.is_symlink():
        raise FileOpsError(
            f"destination {_display(dst, home)} already "
            "exists; refusing to overwrite it")
    if not dst.parent.is_dir():
        raise FileOpsError(
            f"destination folder "
            f"{_display(dst.parent, home)} does not exist")
    _wrap(lambda: _assert_twin_free(dst, home))
    # Plan every member before writing a byte.
    members = []        # (path, arcname, size, mtime, ident, mtime_ns)
    empty_folders = []
    if src.is_file():
        st = src.stat()
        members.append((src, src.name, st.st_size, st.st_mtime,
                        (st.st_dev, st.st_ino), st.st_mtime_ns))
    else:
        _wrap(lambda: _scan_tree_for_copy(src))
        dirs_with_files = set()
        for root, dirs, files in os.walk(src):
            dirs.sort(key=lambda n: (_fold_name(n), n))
            for name in sorted(
                    files, key=lambda n: (_fold_name(n), n)):
                path = Path(root) / name
                st = path.stat()
                arc = (Path(src.name)
                       / path.relative_to(src)).as_posix()
                members.append(
                    (path, arc, st.st_size, st.st_mtime,
                     (st.st_dev, st.st_ino), st.st_mtime_ns))
                parent = path.parent
                while parent != src.parent:
                    dirs_with_files.add(parent)
                    parent = parent.parent
        for root, dirs, _files in os.walk(src):
            for name in dirs:
                folder = Path(root) / name
                if folder not in dirs_with_files:
                    empty_folders.append(
                        (Path(src.name)
                         / folder.relative_to(src)).as_posix())
        empty_folders.sort()
        members.sort(key=lambda m: m[1])
    if not members:
        raise FileOpsError(
            f"{_display(src, home)} contains no files; "
            "nothing to compress")
    if len(members) > max_members:
        raise FileOpsError(
            f"over {max_members} files; refusing to compress")
    total = 0
    # Component-prefix twin identity over files AND empty
    # folders (crazy109): Proj/Upper/x + Proj/upper/y would
    # merge into one folder on Windows, and an empty folder
    # named as a twin of a file's parent is the same clash.
    prefix_spelling = {}

    def _claim_arc(arc):
        parts = arc.split("/")
        for i in range(1, len(parts) + 1):
            prefix = tuple(parts[:i])
            folded_prefix = "/".join(
                _fold_name(part) for part in prefix)
            known = prefix_spelling.setdefault(
                folded_prefix, prefix)
            if known != prefix:
                raise FileOpsError(
                    f"member {arc!r} twins another member "
                    "(case/normalisation); refusing to "
                    "create an ambiguous archive")

    for arc in empty_folders:
        _claim_arc(arc)
    for _path, arc, size, _mtime, _ident, _ns in members:
        _claim_arc(arc)
        if size > max_file_bytes:
            raise FileOpsError(
                f"{arc!r} exceeds the {max_file_bytes}-byte "
                "per-file cap; refusing")
        total += size
        if total > max_total_bytes:
            raise FileOpsError(
                f"contents exceed the {max_total_bytes}-byte "
                "cap; refusing")
    created = None
    try:
        with dst.open("xb") as raw:
            created = _identity(dst)
            with zipfile.ZipFile(
                    raw, "w",
                    zipfile.ZIP_DEFLATED) as archive:
                # Empty folders are stored as directory
                # entries, not merely named in the result:
                # an archive that loses them on extract is
                # not the folder that was compressed.
                for arc in empty_folders:
                    info = zipfile.ZipInfo(arc + "/")
                    info.external_attr = 0o700 << 16
                    info.external_attr |= 0x10  # MS-DOS directory
                    archive.writestr(info, b"")
                for path, arc, size, mtime, ident, ns \
                        in members:
                    info = zipfile.ZipInfo(
                        arc, date_time=time.localtime(
                            mtime)[:6])
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.external_attr = 0o600 << 16
                    count = 0
                    with path.open("rb") as fin, \
                            archive.open(info, "w") as fout:
                        for chunk in iter(
                                lambda: fin.read(1 << 20), b""):
                            count += len(chunk)
                            fout.write(chunk)
                    after = path.stat()
                    if count != size or (
                            after.st_dev, after.st_ino) != ident \
                            or after.st_size != size \
                            or after.st_mtime_ns != ns:
                        # Same-size rewrite mid-read: the
                        # archive holds bytes the plan never
                        # saw; identity, not size, decides.
                        raise FileOpsError(
                            f"{arc!r} changed while "
                            "compressing; archive removed, "
                            "not verified")
    except FileExistsError as exc:
        raise FileOpsError(
            "destination appeared during compression; "
            "refusing to overwrite it") from exc
    except FileOpsError:
        _cleanup_created(dst, created)
        raise
    except OSError as exc:
        _cleanup_created(dst, created)
        raise FileOpsError(
            f"compress failed ({_failure_wording(exc)}); "
            "partial archive removed") from exc
    except BaseException:
        _cleanup_created(dst, created)
        raise
    # Read-back: reopen, member identity and CRCs must match
    # the plan before success is claimed.
    try:
        with zipfile.ZipFile(dst) as archive:
            names = archive.namelist()
            bad = archive.testzip()
            sizes = [i.file_size for i in archive.infolist()
                     if not i.is_dir()]
    except (OSError, zipfile.BadZipFile) as exc:
        _cleanup_created(dst, created)
        raise FileOpsError(
            "created archive does not reopen; removed, "
            "not verified") from exc
    expected_names = [arc + "/" for arc in empty_folders] \
        + [m[1] for m in members]
    if names != expected_names or bad is not None \
            or sizes != [m[2] for m in members]:
        _cleanup_created(dst, created)
        raise FileOpsError(
            "created archive differs from the plan; removed, "
            "not verified")
    return {
        "dest": _display(dst, home),
        "members": [m[1] for m in members],
        "directories": list(empty_folders),
        "files": len(members),
        "bytes": total,
        "archive_bytes": dst.stat().st_size,
        "empty_folders": empty_folders,
        "verified": True,
    }


def _assert_twin_free(dst: Path, home: Path) -> None:
    from friday.human.file_mutation import (
        _assert_no_sibling_twin)
    _assert_no_sibling_twin(dst, home)


@dataclass(frozen=True)
class EmptyCleanupEntry:
    path: Path
    display: str
    identity: tuple
    mtime_ns: int


@dataclass(frozen=True)
class EmptyCleanupPlan:
    root: Path
    entries: tuple
    token: str
    complete: bool = True
    skipped: dict = None

    @property
    def folders(self):
        return [e.display for e in self.entries]


def _empty_token(entries) -> str:
    digest = hashlib.sha256()
    for e in entries:
        digest.update(repr((
            str(e.path), e.identity, e.mtime_ns)).encode())
    return digest.hexdigest()


def preview_empty_folders(root, *, home=None,
                          max_entries=MAX_ENTRIES
                          ) -> EmptyCleanupPlan:
    """Preview (change nothing): folders under ``root`` that
    are empty, or become empty once their empty descendants
    are recycled. The root itself is never listed; a hidden
    file, a link or a secret name makes its folder non-empty;
    link/secret folders are never descended into."""
    home = _home(home)
    max_entries = _check_cap(max_entries, "max_entries")
    folder = _resolve_root(root, home)
    skipped = {"symlink": 0, "secret": 0, "special": 0,
               "unreadable": 0}
    children = {}   # dir -> list of (entry, kind)
    order = []
    seen = 0
    truncated = False
    stack = [folder]
    while stack:
        current = stack.pop()
        order.append(current)
        try:
            entries = sorted(
                current.iterdir(),
                key=lambda p: (_fold_name(p.name), p.name))
        except OSError:
            skipped["unreadable"] += 1
            children[current] = None
            continue
        rows = []
        for entry in entries:
            seen += 1
            if seen > max_entries:
                truncated = True
                break
            if entry.is_symlink():
                skipped["symlink"] += 1
                rows.append((entry, "other"))
                continue
            if _denied_name(entry):
                skipped["secret"] += 1
                rows.append((entry, "other"))
                continue
            try:
                mode = entry.lstat().st_mode
            except OSError:
                skipped["unreadable"] += 1
                rows.append((entry, "other"))
                continue
            if stat_mod.S_ISDIR(mode):
                rows.append((entry, "dir"))
                stack.append(entry)
            elif stat_mod.S_ISREG(mode):
                rows.append((entry, "other"))
            else:
                skipped["special"] += 1
                rows.append((entry, "other"))
        children[current] = rows
        if truncated:
            break
    empty = set()
    for current in reversed(order):
        if current == folder:
            continue
        rows = children.get(current)
        if rows is None:
            continue
        if all(kind == "dir" and entry in empty
               for entry, kind in rows):
            empty.add(current)
    entries = []
    for path in sorted(
            empty,
            key=lambda p: (-len(p.parts), _display(p, home))):
        st = path.stat()
        entries.append(EmptyCleanupEntry(
            path=path, display=_display(path, home),
            identity=(st.st_dev, st.st_ino),
            mtime_ns=st.st_mtime_ns))
    plan_entries = tuple(entries)
    return EmptyCleanupPlan(
        root=folder, entries=plan_entries,
        token=_empty_token(plan_entries),
        complete=not truncated and not skipped["unreadable"],
        skipped=skipped)


def apply_empty_cleanup(plan, *, confirmed=False,
                        recycle=None,
                        protected_roots=None) -> dict:
    """Recycle exactly the previewed empty folders, deepest
    first. Exact confirmation required; every folder is
    revalidated (identity, still empty apart from previewed
    descendants) before the first recycle, so a stale plan
    recycles nothing. A mid-apply failure reports how many
    of how many were recycled; it never claims the rest."""
    if confirmed is not True:
        raise FileOpsError(
            "empty-folder cleanup needs exact confirmation "
            "of the preview first; nothing was recycled")
    if not isinstance(plan, EmptyCleanupPlan) \
            or not plan.entries:
        raise FileOpsError(
            "empty-folder cleanup plan is empty; "
            "nothing to apply")
    if _empty_token(plan.entries) != plan.token:
        raise FileOpsError(
            "empty-folder cleanup plan does not match its "
            "preview token; re-preview before applying")
    for e in plan.entries:
        _refuse_protected(e.path, protected_roots,
                          "recycling empty folders")
    planned = {e.path for e in plan.entries}
    for e in plan.entries:
        # Root containment revalidated, not only the token
        # (crazy109): a recomputed-token plan must not recycle
        # the root itself or a folder outside the preview.
        if e.path == plan.root or plan.root not in e.path.parents \
                or _denied_name(e.path):
            raise FileOpsError(
                f"{e.display} is outside the previewed "
                "cleanup root; re-preview, nothing was "
                "recycled")
        try:
            st = e.path.stat()
        except OSError as exc:
            raise FileOpsError(
                f"{e.display} vanished since the preview; "
                "re-preview, nothing was recycled") from exc
        if (st.st_dev, st.st_ino) != e.identity \
                or e.path.is_symlink() \
                or not stat_mod.S_ISDIR(st.st_mode):
            raise FileOpsError(
                f"{e.display} changed since the preview; "
                "re-preview, nothing was recycled")
        try:
            current = list(e.path.iterdir())
        except OSError as exc:
            raise FileOpsError(
                f"{e.display} cannot be rechecked; "
                "nothing was recycled") from exc
        if any(child not in planned for child in current):
            raise FileOpsError(
                f"{e.display} is no longer empty; "
                "re-preview, nothing was recycled")
    backend = recycle if recycle is not None \
        else windows_recycle
    recycled = []
    for e in plan.entries:
        try:
            backend(e.path)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                exc.add_note(
                    f"empty-folder cleanup stopped after "
                    f"{len(recycled)} of {len(plan.entries)} "
                    "folders recycled; the rest were left "
                    "in place")
                raise
            raise FileOpsError(
                f"empty-folder cleanup stopped after "
                f"{len(recycled)} of {len(plan.entries)} "
                f"folders recycled ({e.display} refused: "
                f"{exc_note(exc)}); the rest were left in place"
            ) from exc
        if e.path.exists() or e.path.is_symlink():
            raise FileOpsError(
                f"empty-folder cleanup stopped after "
                f"{len(recycled)} of {len(plan.entries)} "
                f"folders recycled ({e.display} still "
                "exists); the rest were left in place")
        recycled.append(e.display)
    return {"recycled": len(recycled), "folders": recycled,
            "verified": True}
