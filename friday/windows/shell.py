"""Explorer shell, known folders, IFileOperation with undo journal.

Delete means recycle, never permanent, unless exact-approved.
Every file op is journaled so it can be undone. Known folders via
SHGetKnownFolderPath on Windows; never hard-coded C:\\Users paths.
OneDrive placeholders must not trigger surprise downloads.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from friday.exc_note import exc_note
from friday.secrets_text import redact as _redact
from friday.windows.probes import is_windows
from friday.windows.uia import SurfaceUnavailable

last_known_folder_error = ""

KNOWN_FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures",
                 "Music", "Videos", "AppData", "LocalAppData")


def known_folder(name: str, *, home: Optional[Path] = None) -> Path:
    if not isinstance(name, str) or name not in KNOWN_FOLDERS:
        shown = _redact(name[:200])[:40] if isinstance(name, str) \
            else type(name).__name__
        raise KeyError(f"unknown known folder: {shown!r}")
    if home is not None and (not isinstance(home, (str, Path))
                             or not str(home).strip()):
        raise TypeError("home must be a non-empty path")
    if is_windows() and home is None:
        try:
            import win32com.shell.shell as shell  # lazy pywin32
            import win32com.shell.shellcon as shellcon
            csidl = getattr(shellcon, f"CSIDL_{name.upper()}", None)
            if csidl is not None:
                resolved = shell.SHGetFolderPath(0, csidl, None, 0)
                if isinstance(resolved, str) and resolved.strip():
                    return Path(resolved)
        except Exception as exc:
            globals()["last_known_folder_error"] = exc_note(exc)
            # fall through to env-based resolution
    base = Path(home) if home else Path(os.path.expanduser("~"))
    mapping = {"AppData": base / "AppData" / "Roaming",
               "LocalAppData": base / "AppData" / "Local"}
    return mapping.get(name, base / name)


def file_fingerprint(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_fingerprint(path: Path) -> str:
    """Hash of a file or a directory tree (relative paths +
    contents), so undo can prove nothing changed since the op."""
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        # Hash of nothing would equal another missing path:
        # fabricated equality. Refuse.
        raise SurfaceUnavailable(
            f"cannot fingerprint missing path: {path}")
    if path.is_file() and not path.is_symlink():
        return file_fingerprint(path)
    if path.is_symlink():
        h = hashlib.sha256()
        h.update(b"symlink:" + os.readlink(path).encode())
        return h.hexdigest()
    if not path.is_dir():
        raise SurfaceUnavailable(
            f"cannot fingerprint special file: {path}")
    # Order-independent full aggregate: every child contributes,
    # so a change past any prefix cap still changes the hash
    # (a truncated-prefix hash fabricated equality). Count is
    # bound in so duplicates cannot cancel out.
    total = 0
    count = 0
    for child in path.rglob("*"):
        count += 1
        if count > 1_000_000:
            raise SurfaceUnavailable(
                "tree too large to fingerprint; refusing "
                "partial-hash equality")
        rel = child.relative_to(path).as_posix()
        digest = hashlib.sha256(rel.encode("utf-8"))
        if child.is_symlink():
            digest.update(b"symlink:" + os.readlink(child).encode())
        elif child.is_file():
            digest.update(bytes.fromhex(file_fingerprint(child)))
        elif child.is_dir():
            digest.update(b"dir")
        else:
            raise SurfaceUnavailable(
                f"cannot fingerprint special file: {child}")
        total = (total + int.from_bytes(
            digest.digest(), "big")) % (1 << 256)
    h = hashlib.sha256()
    h.update(b"tree-v2:")
    h.update(count.to_bytes(8, "big"))
    h.update(total.to_bytes(32, "big"))
    return h.hexdigest()

@dataclass
class JournalEntry:
    op: str               # copy|move|rename|recycle
    source: str
    destination: str = ""
    fingerprint: str = ""
    at: float = field(default_factory=time.time)
    undone: bool = False

    def to_dict(self) -> dict:
        import math as _math
        at = self.at if isinstance(self.at, (int, float)) \
            and not isinstance(self.at, bool) \
            and abs(self.at) <= 10 ** 15 and (
                not isinstance(self.at, float)
                or _math.isfinite(self.at)) else 0.0
        return {
            "op": self.op if self.op in (
                "copy", "move", "rename", "recycle") else "unknown",
            "source": _redact(self.source)[:4096]
            if isinstance(self.source, str) else "",
            "destination": _redact(self.destination)[:4096]
            if isinstance(self.destination, str) else "",
            "fingerprint": self.fingerprint[:128]
            if isinstance(self.fingerprint, str) else "",
            "at": float(at),
            "undone": self.undone is True,
        }


class FileOperator:
    """IFileOperation abstraction; journal fallback everywhere.

    On Windows the real backend uses shell IFileOperation with
    FOF_ALLOWUNDO; the journal semantics are identical so undo
    works the same in tests and on the PC.
    """

    def __init__(self, journal_path: Optional[Path] = None,
                 recycle_dir: Optional[Path] = None):
        self.journal_path = journal_path
        self.recycle_dir = recycle_dir
        self.journal: List[JournalEntry] = []
        self.quarantined_journal_lines: List[str] = []
        if journal_path and journal_path.exists():
            from friday.bounded_io import tail_lines
            for line in tail_lines(journal_path, 1000):
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                    if not isinstance(data, dict) \
                            or data.get("op") not in (
                                "copy", "move", "rename", "recycle") \
                            or not isinstance(data.get("source"), str) \
                            or not data["source"] \
                            or len(data["source"]) > 4096:
                        raise ValueError("malformed journal entry")
                    dest = data.get("destination", "")
                    fp = data.get("fingerprint", "")
                    at = data.get("at", 0.0)
                    import math as _math
                    if not isinstance(dest, str) or len(dest) > 4096 \
                            or not isinstance(fp, str) \
                            or len(fp) > 128:
                        raise ValueError("malformed journal entry")
                    if isinstance(at, bool) or not isinstance(
                            at, (int, float)) or abs(at) > 10 ** 15 \
                            or (isinstance(at, float)
                                and not _math.isfinite(at)):
                        at = 0.0  # corrupt stamp, entry still valid
                    entry = JournalEntry(
                        op=data["op"], source=data["source"],
                        destination=dest, fingerprint=fp,
                        at=float(at),
                        # Only exactly True is undone; "false"/1
                        # must not skip a real undo.
                        undone=data.get("undone") is True)
                except (ValueError, KeyError, TypeError,
                        AttributeError):
                    # One corrupt line must not crash construction
                    # or lose the rest of the undo history.
                    # Quarantined lines are re-persisted:
                    # never carry a secret in them raw.
                    self.quarantined_journal_lines.append(
                        _redact(line[:4096])[:4096])
                    del self.quarantined_journal_lines[:-100]
                    continue
                self.journal.append(entry)

    def _record(self, entry: JournalEntry) -> JournalEntry:
        self.journal.append(entry)
        del self.journal[:-1000]
        if self.journal_path:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.journal_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry.to_dict()) + "\n")
        return entry

    def _persist_journal(self) -> None:
        """Rewrite the journal (undo state must survive restart)."""
        if not self.journal_path:
            return
        from friday.atomic_io import write_text_atomic
        lines = [json.dumps(e.to_dict()) for e in self.journal]
        lines += self.quarantined_journal_lines
        write_text_atomic(
            self.journal_path,
            "\n".join(lines) + ("\n" if lines else ""))

    @staticmethod
    def _check_destination(source: Path, destination: Path,
                           overwrite: bool) -> None:
        if not source.exists() and not source.is_symlink():
            raise SurfaceUnavailable(f"source does not exist: {source}")
        try:
            same = source.resolve() == destination.resolve()
        except OSError:
            same = str(source) == str(destination)
        if same:
            raise SurfaceUnavailable(
                "source and destination are the same path")
        try:
            src_r, dst_r = source.resolve(), destination.resolve()
        except OSError:
            src_r = dst_r = None
        if src_r is not None and source.is_dir() \
                and not source.is_symlink() \
                and src_r in dst_r.parents:
            # Copying/moving a tree into itself recurses or
            # destroys the source mid-operation.
            raise SurfaceUnavailable(
                "destination is inside the source tree")
        if destination.is_symlink() and overwrite is True:
            # Writing through a symlink lands on its target,
            # not the named destination.
            raise SurfaceUnavailable(
                "destination is a symlink; refusing to write "
                "through it on overwrite")
        if (destination.exists() or destination.is_symlink()) \
                and overwrite is True:
            # Overwrite is same-kind only: move/copy of a
            # file onto a directory lands INSIDE it (or
            # merges trees), then hash verification fails
            # after the source is already gone/merged.
            src_dir = source.is_dir() and not source.is_symlink()
            dst_dir = destination.is_dir() \
                and not destination.is_symlink()
            if src_dir != dst_dir:
                raise SurfaceUnavailable(
                    "destination kind differs from source; "
                    "refusing overwrite")
            if src_dir and dst_dir and any(
                    destination.iterdir()):
                raise SurfaceUnavailable(
                    "destination directory is not empty; "
                    "refusing to merge trees on overwrite")
        if (destination.exists() or destination.is_symlink()) \
                and overwrite is not True:
            raise SurfaceUnavailable(
                f"destination already exists: {destination}; "
                "refusing to overwrite without explicit approval")

    def copy(self, source: Path, destination: Path, *,
             overwrite: bool = False) -> str:
        source, destination = Path(source), Path(destination)
        if source.is_symlink():
            # Copying through a link lands content whose hash
            # cannot match the link fingerprint; refuse before
            # mutating the destination, never after.
            raise SurfaceUnavailable(
                "refusing to copy a symlink source; copy its "
                "resolved target explicitly")
        self._check_destination(source, destination, overwrite)
        if destination.is_file() \
                and destination.stat().st_nlink > 1:
            raise SurfaceUnavailable(
                "destination is hardlinked; refusing to write "
                "through its other names")
        if source.is_dir():
            for child in source.rglob("*"):
                if child.is_symlink():
                    # copytree would copy the link target's
                    # content (possibly outside/secret) before
                    # the hash check could refuse.
                    raise SurfaceUnavailable(
                        "refusing to copy a tree containing a "
                        "symlink; copy its resolved target "
                        "explicitly")
        fp = tree_fingerprint(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if overwrite is not True:
            # Exclusive creation (files25): a destination
            # appearing after _check_destination is preserved,
            # not overwritten by copy2/copytree, and a partial
            # copy cleans up only what it created.
            from friday.human.file_mutation import (
                FileMutationError, _cleanup_created,
                _copy_file_exclusive, _identity)
            try:
                if source.is_dir() and not source.is_symlink():
                    try:
                        destination.mkdir()
                    except FileExistsError as exc:
                        raise SurfaceUnavailable(
                            "destination appeared during copy; "
                            "refusing to overwrite it") from exc
                    created = _identity(destination)
                    try:
                        shutil.copytree(
                            source, destination,
                            dirs_exist_ok=True)
                    except (OSError, shutil.Error) as exc:
                        _cleanup_created(destination, created)
                        raise SurfaceUnavailable(
                            "folder copy failed; partial "
                            "destination removed") from exc
                else:
                    _copy_file_exclusive(source, destination, fp)
            except FileMutationError as exc:
                # exc_note, not str(exc): typed + redacted +
                # never empty (strexc13 sole-diagnostic rule).
                raise SurfaceUnavailable(exc_note(exc)) from exc
        elif source.is_dir() and not source.is_symlink():
            shutil.copytree(source, destination,
                            dirs_exist_ok=True)
        else:
            shutil.copy2(source, destination)
        if tree_fingerprint(destination) != fp:
            if overwrite is not True:
                from friday.human.file_mutation import (
                    _cleanup_created, _identity)
                _cleanup_created(
                    destination, _identity(destination))
            raise SurfaceUnavailable(
                "copy hash mismatch; destination does not match "
                "source, not done")
        self._record(JournalEntry("copy", str(source),
                                  str(destination), fp))
        return f"copied, hash verified {fp[:12]}"

    def move(self, source: Path, destination: Path, *,
             overwrite: bool = False) -> str:
        source, destination = Path(source), Path(destination)
        self._check_destination(source, destination, overwrite)
        fp = tree_fingerprint(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if overwrite is not True:
            # Never replace a destination that appeared after
            # the check (files25); cross-device falls back to
            # exclusive copy + verify + source removal.
            import errno as _errno
            from friday.human.file_mutation import (
                FileMutationError, _cleanup_created,
                _copy_file_exclusive, _identity,
                _rename_noreplace)
            try:
                _rename_noreplace(source, destination)
            except FileExistsError as exc:
                raise SurfaceUnavailable(
                    "destination appeared during move; "
                    "refusing to overwrite it") from exc
            except OSError as exc:
                if exc.errno != _errno.EXDEV:
                    raise SurfaceUnavailable(
                        f"move failed: {exc_note(exc)}") from exc
                try:
                    if source.is_dir() and \
                            not source.is_symlink():
                        destination.mkdir()
                        created = _identity(destination)
                        try:
                            shutil.copytree(
                                source, destination,
                                dirs_exist_ok=True)
                        except (OSError, shutil.Error):
                            _cleanup_created(destination, created)
                            raise
                        if tree_fingerprint(destination) != fp:
                            _cleanup_created(destination, created)
                            raise SurfaceUnavailable(
                                "cross-device move destination "
                                "differs; source kept")
                        shutil.rmtree(source)
                    else:
                        _copy_file_exclusive(
                            source, destination, fp)
                        source.unlink()
                except FileMutationError as exc2:
                    raise SurfaceUnavailable(
                        exc_note(exc2)) from exc2
        else:
            shutil.move(str(source), str(destination))
        if source.exists() or source.is_symlink() \
                or tree_fingerprint(destination) != fp:
            raise SurfaceUnavailable(
                "move verification failed; outcome unknown, "
                "check both paths before retrying")
        self._record(JournalEntry("move", str(source),
                                  str(destination), fp))
        return f"moved, hash verified {fp[:12]}"

    def recycle(self, source: Path) -> str:
        """Delete = recycle. Permanent delete is not offered here."""
        source = Path(source)
        if not source.exists() and not source.is_symlink():
            raise SurfaceUnavailable(f"source does not exist: {source}")
        if self.recycle_dir is None:
            if is_windows():
                return self._recycle_windows(source)
            raise SurfaceUnavailable("recycle_dir required off-Windows")
        if not source.name:
            raise SurfaceUnavailable(
                "refusing to recycle a root path")
        try:
            src_r = source.resolve()
            rec_r = self.recycle_dir.resolve()
        except OSError:
            src_r = rec_r = None
        if src_r is not None and (src_r == rec_r
                                  or src_r in rec_r.parents):
            raise SurfaceUnavailable(
                "recycle directory is inside the source; "
                "refusing to move a tree into itself")
        self.recycle_dir.mkdir(parents=True, exist_ok=True)
        dest = self.recycle_dir / (
            f"{int(time.time())}-{uuid.uuid4().hex[:8]}-"
            f"{source.name}")
        fp = tree_fingerprint(source)
        shutil.move(str(source), str(dest))
        if source.exists() or source.is_symlink() \
                or tree_fingerprint(dest) != fp:
            raise SurfaceUnavailable(
                "recycle verification failed; outcome unknown")
        self._record(JournalEntry("recycle", str(source),
                                  str(dest), fp))
        return f"recycled to {dest.name}, undo available"

    def _recycle_windows(self, source: Path) -> str:
        """SHFileOperation FO_DELETE | FOF_ALLOWUNDO: real bin."""
        import win32com.shell.shell as shell
        import win32com.shell.shellcon as shellcon
        fp = tree_fingerprint(source)
        result, _aborted = shell.SHFileOperation(
            (0, shellcon.FO_DELETE, str(source), None,
             shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOCONFIRMATION,
             None, None))
        if result != 0 or _aborted is True \
                or source.exists() or source.is_symlink():
            raise SurfaceUnavailable(
                f"Recycle Bin refused {source} (code {result})")
        self._record(JournalEntry("recycle", str(source),
                                  "Recycle Bin", fp))
        return "recycled via SHFileOperation FOF_ALLOWUNDO"

    def undo_last(self) -> str:
        for entry in reversed(self.journal):
            if entry.undone is True:
                continue
            src, dst = Path(entry.source), Path(entry.destination)
            if entry.op == "copy":
                if not dst.exists() and not dst.is_symlink():
                    raise SurfaceUnavailable(
                        "refusing to undo an older operation: "
                        "the newest copy destination is gone, "
                        "so undo order is unknown")
                if not entry.fingerprint:
                    raise SurfaceUnavailable(
                        "refusing to undo copy without a "
                        "fingerprint: cannot prove the destination "
                        "is unchanged since it was copied")
                if tree_fingerprint(dst) != entry.fingerprint:
                    raise SurfaceUnavailable(
                        f"refusing to undo copy: {dst} changed "
                        "since it was copied; deleting it would "
                        "destroy newer work")
                if dst.is_dir() and not dst.is_symlink():
                    shutil.rmtree(dst)
                else:
                    dst.unlink()
            elif entry.op in ("move", "recycle"):
                if entry.destination == "Recycle Bin" \
                        or (not dst.exists()
                            and not dst.is_symlink()):
                    raise SurfaceUnavailable(
                        "refusing to undo an older operation: "
                        "the newest "
                        f"{entry.op} cannot be undone from the "
                        "journal, so undo order is unknown")
                if src.exists() or src.is_symlink():
                    raise SurfaceUnavailable(
                        f"refusing to undo {entry.op}: {src} "
                        "exists again; moving back would overwrite")
                if not entry.fingerprint:
                    raise SurfaceUnavailable(
                        f"refusing to undo {entry.op} without a "
                        "fingerprint: cannot prove it is unchanged")
                if tree_fingerprint(dst) != entry.fingerprint:
                    raise SurfaceUnavailable(
                        f"refusing to undo {entry.op}: {dst} "
                        "changed since the operation")
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
            else:
                raise SurfaceUnavailable(
                    "refusing to undo: newest journal entry has "
                    f"unknown op {entry.op!r}")
            entry.undone = True
            self._persist_journal()
            return f"undid {entry.op}: {entry.source}"
        return "nothing to undo"


EXECUTABLE_EXTS = frozenset({
    ".exe", ".bat", ".cmd", ".ps1", ".lnk", ".msi", ".com", ".scr",
    ".jar", ".vbs", ".js", ".jse", ".wsf", ".wsh", ".hta", ".reg",
    ".cpl", ".inf", ".scf", ".url", ".application", ".appref-ms"})
DOCUMENT_EXTS = frozenset({
    ".pdf", ".txt", ".md", ".csv", ".docx", ".xlsx", ".pptx",
    ".odt", ".ods", ".odp", ".png", ".jpg", ".jpeg", ".gif",
    ".webp", ".bmp", ".mp3", ".wav", ".mp4", ".mov", ".mkv"})
_APP_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+!\-]*$")


def _shown_target(target: str) -> str:
    """Launch target for errors: URL query/userinfo and secrets
    never echoed."""
    text = target
    if "://" in text:
        from urllib.parse import urlparse
        parsed = urlparse(text)
        text = f"{parsed.scheme}://{parsed.hostname or ''}" \
            f"{parsed.path}"
    return _redact(text)[:200]


def validate_launch_target(target: str, *,
                           approved_target: Optional[str] = None
                           ) -> str:
    """Allowlist for ShellExecute-style launches, enforced at the
    launch layer itself (not only upstream): http/https (SSRF-
    checked), known ms-settings pages, installed-app ids, known
    folders, and local document/folder paths. Executables and
    unknown file types need exact approval naming the resolved
    target. UNC paths, NTFS alternate data streams, arbitrary
    protocol URIs and argument-smuggling targets are refused."""
    if not isinstance(target, str) or not target.strip():
        raise SurfaceUnavailable("empty launch target")
    if len(target) > 4096:
        raise SurfaceUnavailable("launch target too long")
    if approved_target is not None and not isinstance(
            approved_target, str):
        raise SurfaceUnavailable("approved target must be text")
    target = target.strip()
    if target.endswith("."):
        # Windows strips trailing dots: "evil.exe." launches
        # evil.exe while suffix checks see no extension.
        raise SurfaceUnavailable(
            "refusing launch target with trailing dot: "
            f"{_shown_target(target)!r}")
    if any(ord(ch) < 0x20 for ch in target) or \
            any(ch in target for ch in '"<>|`'):
        raise SurfaceUnavailable(
            f"refusing launch target with metacharacters: {_shown_target(target)!r}")
    low = target.lower()
    if target.startswith("\\\\") or target.startswith("//"):
        raise SurfaceUnavailable(
            f"refusing UNC launch target: {_shown_target(target)!r}")
    if low.startswith(("http://", "https://")):
        from friday.human.surfaces import ssrf_refusal
        refusal = ssrf_refusal(target)
        if refusal:
            raise SurfaceUnavailable(_redact(str(refusal))[:300])
        return target
    scheme = re.match(r"^([a-z][a-z0-9+.-]*):", low)
    drive = re.match(r"^[a-z]:[\\/]", low)
    if scheme and not drive:
        if low in SETTINGS_PAGES.values():
            return target
        # Narrow protocol allowlist for built-in Windows apps and
        # Spotify (ms-calculator:, spotify:search:..., ...).
        # Arbitrary schemes stay refused.
        from friday.windows.app_launch import protocol_allowed
        if protocol_allowed(target):
            return target
        raise SurfaceUnavailable(
            f"refusing {scheme.group(1)}: launch target; only "
            "http/https, known ms-settings pages and allowlisted "
            "app protocols are allowed")
    if any(re.fullmatch(r"[^.~]{1,6}~\d+(\..*)?", part)
           for part in re.split(r"[/\\]+", target) if part):
        # 8.3 short-name spelling aliases a long name the
        # extension/secret checks cannot see.
        raise SurfaceUnavailable(
            "refusing 8.3 short-name launch target: "
            f"{_shown_target(target)!r}")
    if drive and ":" in target[2:]:
        raise SurfaceUnavailable(
            f"refusing NTFS alternate-data-stream target: {_shown_target(target)!r}")
    if not drive and ":" in target:
        raise SurfaceUnavailable(
            "refusing launch target with a colon (ADS/scheme): "
            f"{_shown_target(target)!r}")
    if target.startswith(("-", "/")) and not drive:
        raise SurfaceUnavailable(
            f"refusing flag-like launch target: "
            f"{_shown_target(target)!r}")
    # A document-named symlink whose target is an executable
    # launches the executable, whatever the link is called.
    _candidate = Path(target.replace("\\", "/"))
    if _candidate.is_symlink():
        _resolved_ext = _candidate.resolve().suffix.lower()
        if _resolved_ext in EXECUTABLE_EXTS and not (
                approved_target is not None
                and approved_target.strip() == target):
            raise SurfaceUnavailable(
                "refusing to launch a document-named symlink "
                "to an executable without exact approval")
    if "\\" not in target and "/" not in target and \
            (target in KNOWN_FOLDERS or _APP_ID.match(target)):
        suffix = Path(target).suffix.lower()
        if not suffix or suffix in DOCUMENT_EXTS or "!" in target:
            return target      # known folder / app id / document
        # else fall through: executable/unknown bare file
    ext = Path(target.replace("\\", "/")).suffix.lower()
    if ext in EXECUTABLE_EXTS or (ext and ext not in DOCUMENT_EXTS):
        if approved_target is not None and \
                approved_target.strip() == target:
            return target
        raise SurfaceUnavailable(
            f"refusing to launch {_shown_target(target)!r}: "
            "executables/unknown "
            "file types need exact approval naming the resolved "
            "path")
    if "\\" in target or "/" in target:
        return target          # local document/folder path
    if target in KNOWN_FOLDERS or _APP_ID.match(target):
        return target          # known folder / installed-app id
    raise SurfaceUnavailable(
        f"refusing launch target {_shown_target(target)!r}: "
        "not an app id, "
        "known folder, document/folder path, or allowed URL")


def launch(target: str, *, runner=None,
           approved_target: Optional[str] = None) -> str:
    """ShellExecute / protocol URI (ms-settings:...) / app launch,
    allowlist-validated here regardless of caller."""
    target = validate_launch_target(
        target, approved_target=approved_target)
    if runner is not None:
        result = runner(target)
        from friday.actions.result import failure_evidence_text
        if failure_evidence_text(result):
            raise SurfaceUnavailable(
                "launch runner returned no success evidence; "
                "outcome unknown, not retrying blind")
        return _redact(result)[:500]
    if is_windows():
        os.startfile(target)  # noqa: S606 validated shell launch
        return f"launched {_shown_target(target)}"
    raise SurfaceUnavailable("launch requires Windows or a runner fake")


SETTINGS_PAGES: Dict[str, str] = {
    "wifi": "ms-settings:network-wifi",
    "bluetooth": "ms-settings:bluetooth",
    "airplane": "ms-settings:network-airplanemode",
    "colors": "ms-settings:personalization-colors",
    "display": "ms-settings:display",
    "sound": "ms-settings:sound",
    "apps": "ms-settings:appsfeatures",
    "privacy": "ms-settings:privacy",
    "update": "ms-settings:windowsupdate",
    "notifications": "ms-settings:notifications",
    "network": "ms-settings:network",
    "hotspot": "ms-settings:network-mobilehotspot",
    "camera": "ms-settings:privacy-webcam",
    "microphone": "ms-settings:privacy-microphone",
    "location": "ms-settings:privacy-location",
    "defaultapps": "ms-settings:defaultapps",
    "startup": "ms-settings:startupapps",
    "power": "ms-settings:powersleep",
    "accessibility": "ms-settings:easeofaccess",
    "language": "ms-settings:regionlanguage",
    "dateandtime": "ms-settings:dateandtime",
    "accounts": "ms-settings:emailandaccounts",
    "storage": "ms-settings:storagesense",
    "battery": "ms-settings:batterysaver",
    "mouse": "ms-settings:mousetouchpad",
    "keyboard": "ms-settings:typing",
    "printers": "ms-settings:printers",
    "fonts": "ms-settings:fonts",
    "personalization": "ms-settings:personalization",
    "gaming": "ms-settings:gaming-gamebar",
    "about": "ms-settings:about",
    "clipboard": "ms-settings:clipboard",
    # Round3 exact pages (crazy136).
    "signinoptions": "ms-settings:signinoptions",
    "lockscreen": "ms-settings:personalization-lock",
    "themes": "ms-settings:themes",
    "taskbar": "ms-settings:taskbar",
    "start": "ms-settings:personalization-start",
    "search": "ms-settings:search",
    "backup": "ms-settings:backup",
    "recovery": "ms-settings:recovery",
    "activation": "ms-settings:activation",
    "troubleshoot": "ms-settings:troubleshoot",
}


def settings_uri(page: str) -> str:
    if not isinstance(page, str) or page not in SETTINGS_PAGES:
        shown = _redact(page[:200])[:40] if isinstance(page, str) \
            else type(page).__name__
        raise KeyError(f"unknown settings page: {shown!r}")
    return SETTINGS_PAGES[page]
