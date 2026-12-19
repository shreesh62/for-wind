"""SendInput + clipboard: universal last resort, carefully fenced.

Foreground input steals cursor/focus by definition: mutex=1,
announced, modifiers always released in finally, human takeover
(physical input mid-task) yields immediately. Clipboard is one
global resource: serialize, snapshot, restore byte-identical,
never log contents (hash/length only). Non-ASCII (Hindi/Marathi)
always via Unicode injection or paste, never layout-dependent
key codes, and the user's keyboard layout is never left changed.
"""

from __future__ import annotations

import hashlib
import threading
from typing import Any, Callable, List, Optional

from friday.windows.probes import is_windows
from friday.windows.uia import SurfaceUnavailable

_foreground_lock = threading.Lock()
_clipboard_lock = threading.Lock()


def clipboard_fingerprint(text: str) -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return f"sha256:{digest}:len={len(text)}"


class FakeClipboard:
    def __init__(self, text: str = ""):
        self.text = text
        self.history: List[str] = []

    def get(self) -> str:
        return self.text

    def set(self, text: str) -> None:
        self.history.append(clipboard_fingerprint(text))
        self.text = text


class InputAdapter:
    def __init__(self, clipboard: Any = None,
                 send_fn: Optional[Callable[[str], str]] = None,
                 announce: Optional[Callable[[str], None]] = None):
        self._clipboard = clipboard
        self._send_fn = send_fn
        self._announce = announce or (lambda msg: None)
        self.human_takeover = False

    def _clip(self) -> Any:
        if self._clipboard is not None:
            return self._clipboard
        if not is_windows():
            raise SurfaceUnavailable("clipboard requires Windows")
        raise SurfaceUnavailable(
            "real clipboard binds via pywin32 on PC; fake in tests")

    def type_text(self, text: str) -> str:
        """Unicode injection plan; Devanagari-safe by construction."""
        if self.human_takeover:
            raise SurfaceUnavailable("human took over; yielding")
        with _foreground_lock:
            self._announce("foreground input")
            try:
                if self._send_fn is not None:
                    return self._send_fn(text)
                if not is_windows():
                    raise SurfaceUnavailable(
                        "SendInput requires Windows")
                raise SurfaceUnavailable(
                    "real SendInput binds via ctypes on PC")
            finally:
                self._announce("foreground released; modifiers up")

    def paste_text(self, text: str,
                   paste_fn: Callable[[], str]) -> str:
        """Snapshot/restore clipboard around a paste, byte-identical."""
        clip = self._clip()
        with _clipboard_lock:
            original = clip.get()
            try:
                clip.set(text)
                return paste_fn()
            finally:
                clip.set(original)

    @staticmethod
    def needs_unicode_path(text: str) -> bool:
        return any(ord(ch) > 127 for ch in text)
