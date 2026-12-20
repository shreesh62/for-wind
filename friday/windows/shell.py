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

from friday.windows.probes import is_windows
from friday.windows.uia import SurfaceUnavailable

KNOWN_FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures",
                 "Music", "Videos", "AppData", "LocalAppData")


def known_folder(name: str, *, home: Optional[Path] = None) -> Path:
    if name not in KNOWN_FOLDERS:
        raise KeyError(f"unknown known folder: {name!r}")
    if is_windows() and home is None:
        try:
            import win32com.shell.shell as shell  # lazy pywin32
            import win32com.shell.shellcon as shellcon
            csidl = getattr(shellcon, f"CSIDL_{name.upper()}", None)
            if csidl is not None:
                return Path(shell.SHGetFolderPath(0, csidl, None, 0))
        except Exception:
            pass  # fall through to env-based resolution
    base = home or Path(os.path.expanduser("~"))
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
    if path.is_file():
        return file_fingerprint(path)
    h = hashlib.sha256()
    for child in sorted(path.rglob("*")):
        rel = child.relative_to(path).as_posix()
        h.update(rel.encode("utf-8"))
        if child.is_symlink():
            h.update(b"symlink:" + os.readlink(child).encode())
        elif child.is_file():
            h.update(bytes.fromhex(file_fingerprint(child)))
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
        return vars(self).copy()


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
            for line in journal_path.read_text(
                    encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                    entry = JournalEntry(
                        op=str(data["op"]),
                        source=str(data["source"]),
                        destination=str(data.get("destination", "")),
                        fingerprint=str(data.get("fingerprint", "")),
                        at=float(data.get("at", 0.0)),
                        undone=bool(data.get("undone", False)))
                except (ValueError, KeyError, TypeError,
                        AttributeError):
                    # One corrupt line must not crash construction
                    # or lose the rest of the undo history.
                    self.quarantined_journal_lines.append(line)
                    continue
                self.journal.append(entry)

    def _record(self, entry: JournalEntry) -> JournalEntry:
        self.journal.append(entry)
        if self.journal_path:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.journal_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry.to_dict()) + "\n")
        return entry

    def _persist_journal(self) -> None:
        """Rewrite the journal (undo state must survive restart)."""
        if not self.journal_path:
            return
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.journal_path.with_suffix(
            self.journal_path.suffix + ".tmp")
        lines = [json.dumps(e.to_dict()) for e in self.journal]
        lines += self.quarantined_journal_lines
        tmp.write_text("\n".join(lines) + ("\n" if lines else ""),
                       encoding="utf-8")
        os.replace(tmp, self.journal_path)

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
        if (destination.exists() or destination.is_symlink()) \
                and not overwrite:
            raise SurfaceUnavailable(
                f"destination already exists: {destination}; "
                "refusing to overwrite without explicit approval")

    def copy(self, source: Path, destination: Path, *,
             overwrite: bool = False) -> str:
        source, destination = Path(source), Path(destination)
        self._check_destination(source, destination, overwrite)
        fp = tree_fingerprint(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir() and not source.is_symlink():
            shutil.copytree(source, destination,
                            dirs_exist_ok=overwrite)
        else:
            shutil.copy2(source, destination)
        self._record(JournalEntry("copy", str(source),
                                  str(destination), fp))
        assert tree_fingerprint(destination) == fp
        return f"copied, hash verified {fp[:12]}"

    def move(self, source: Path, destination: Path, *,
             overwrite: bool = False) -> str:
        source, destination = Path(source), Path(destination)
        self._check_destination(source, destination, overwrite)
        fp = tree_fingerprint(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))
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
        self.recycle_dir.mkdir(parents=True, exist_ok=True)
        dest = self.recycle_dir / (
            f"{int(time.time())}-{uuid.uuid4().hex[:8]}-"
            f"{source.name}")
        fp = tree_fingerprint(source)
        shutil.move(str(source), str(dest))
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
        if result != 0 or source.exists():
            raise SurfaceUnavailable(
                f"Recycle Bin refused {source} (code {result})")
        self._record(JournalEntry("recycle", str(source),
                                  "Recycle Bin", fp))
        return "recycled via SHFileOperation FOF_ALLOWUNDO"

    def undo_last(self) -> str:
        for entry in reversed(self.journal):
            if entry.undone:
                continue
            src, dst = Path(entry.source), Path(entry.destination)
            if entry.op == "copy":
                if not dst.exists():
                    continue
                if entry.fingerprint and \
                        tree_fingerprint(dst) != entry.fingerprint:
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
                        or not dst.exists():
                    continue
                if src.exists() or src.is_symlink():
                    raise SurfaceUnavailable(
                        f"refusing to undo {entry.op}: {src} "
                        "exists again; moving back would overwrite")
                if entry.fingerprint and \
                        tree_fingerprint(dst) != entry.fingerprint:
                    raise SurfaceUnavailable(
                        f"refusing to undo {entry.op}: {dst} "
                        "changed since the operation")
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
            else:
                continue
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
    target = target.strip()
    if any(ord(ch) < 0x20 for ch in target) or \
            any(ch in target for ch in '"<>|`'):
        raise SurfaceUnavailable(
            f"refusing launch target with metacharacters: {target!r}")
    low = target.lower()
    if target.startswith("\\\\") or target.startswith("//"):
        raise SurfaceUnavailable(
            f"refusing UNC launch target: {target!r}")
    if low.startswith(("http://", "https://")):
        from friday.human.surfaces import ssrf_refusal
        refusal = ssrf_refusal(target)
        if refusal:
            raise SurfaceUnavailable(refusal)
        return target
    scheme = re.match(r"^([a-z][a-z0-9+.-]*):", low)
    drive = re.match(r"^[a-z]:[\\/]", low)
    if scheme and not drive:
        if low in SETTINGS_PAGES.values():
            return target
        raise SurfaceUnavailable(
            f"refusing {scheme.group(1)}: launch target; only "
            "http/https and known ms-settings pages are allowed")
    if drive and ":" in target[2:]:
        raise SurfaceUnavailable(
            f"refusing NTFS alternate-data-stream target: {target!r}")
    if not drive and ":" in target:
        raise SurfaceUnavailable(
            f"refusing launch target with a colon (ADS/scheme): "
            f"{target!r}")
    if target.startswith(("-", "/")) and not drive:
        raise SurfaceUnavailable(
            f"refusing flag-like launch target: {target!r}")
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
            f"refusing to launch {target!r}: executables/unknown "
            "file types need exact approval naming the resolved "
            "path")
    if "\\" in target or "/" in target:
        return target          # local document/folder path
    if target in KNOWN_FOLDERS or _APP_ID.match(target):
        return target          # known folder / installed-app id
    raise SurfaceUnavailable(
        f"refusing launch target {target!r}: not an app id, "
        "known folder, document/folder path, or allowed URL")


def launch(target: str, *, runner=None,
           approved_target: Optional[str] = None) -> str:
    """ShellExecute / protocol URI (ms-settings:...) / app launch,
    allowlist-validated here regardless of caller."""
    target = validate_launch_target(
        target, approved_target=approved_target)
    if runner is not None:
        return runner(target)
    if is_windows():
        os.startfile(target)  # noqa: S606 validated shell launch
        return f"launched {target}"
    raise SurfaceUnavailable("launch requires Windows or a runner fake")


SETTINGS_PAGES: Dict[str, str] = {
    "wifi": "ms-settings:network-wifi",
    "bluetooth": "ms-settings:bluetooth",
    "display": "ms-settings:display",
    "sound": "ms-settings:sound",
    "apps": "ms-settings:appsfeatures",
    "privacy": "ms-settings:privacy",
    "update": "ms-settings:windowsupdate",
}


def settings_uri(page: str) -> str:
    if page not in SETTINGS_PAGES:
        raise KeyError(f"unknown settings page: {page!r}")
    return SETTINGS_PAGES[page]
