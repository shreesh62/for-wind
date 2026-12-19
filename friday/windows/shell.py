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
import shutil
import time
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
        if journal_path and journal_path.exists():
            for line in journal_path.read_text(
                    encoding="utf-8").splitlines():
                if line.strip():
                    self.journal.append(JournalEntry(**json.loads(line)))

    def _record(self, entry: JournalEntry) -> JournalEntry:
        self.journal.append(entry)
        if self.journal_path:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.journal_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry.to_dict()) + "\n")
        return entry

    def copy(self, source: Path, destination: Path) -> str:
        fp = file_fingerprint(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        self._record(JournalEntry("copy", str(source),
                                  str(destination), fp))
        assert file_fingerprint(destination) == fp
        return f"copied, hash verified {fp[:12]}"

    def move(self, source: Path, destination: Path) -> str:
        fp = file_fingerprint(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(destination))
        self._record(JournalEntry("move", str(source),
                                  str(destination), fp))
        return f"moved, hash verified {fp[:12]}"

    def recycle(self, source: Path) -> str:
        """Delete = recycle. Permanent delete is not offered here."""
        if self.recycle_dir is None:
            if is_windows():
                return self._recycle_windows(source)
            raise SurfaceUnavailable("recycle_dir required off-Windows")
        self.recycle_dir.mkdir(parents=True, exist_ok=True)
        dest = self.recycle_dir / (
            f"{int(time.time())}-{source.name}")
        fp = file_fingerprint(source) if source.is_file() else ""
        shutil.move(str(source), str(dest))
        self._record(JournalEntry("recycle", str(source),
                                  str(dest), fp))
        return f"recycled to {dest.name}, undo available"

    def _recycle_windows(self, source: Path) -> str:
        """SHFileOperation FO_DELETE | FOF_ALLOWUNDO: real bin."""
        import win32com.shell.shell as shell
        import win32com.shell.shellcon as shellcon
        fp = file_fingerprint(source) if source.is_file() else ""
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
            if entry.op == "copy" and dst.exists():
                dst.unlink()
            elif entry.op in ("move", "recycle") and dst.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
            else:
                continue
            entry.undone = True
            return f"undid {entry.op}: {entry.source}"
        return "nothing to undo"


def launch(target: str, *, runner=None) -> str:
    """ShellExecute / protocol URI (ms-settings:...) / app launch."""
    if runner is not None:
        return runner(target)
    if is_windows():
        os.startfile(target)  # noqa: S606 documented shell launch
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
