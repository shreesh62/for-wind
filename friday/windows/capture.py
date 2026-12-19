"""Capture ladder: UIA/DOM tree first, then WGC -> DXGI ->
PrintWindow -> BitBlt. Protected/DRM content returns black and
is reported honestly, never circumvented. Secure desktop (UAC/
lock) is uncapturable by design: human lane.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from friday.windows.matrix import walk_ladder
from friday.windows.probes import Rung
from friday.windows.uia import SurfaceUnavailable

CAPTURE_ORDER = ("wgc", "dxgi", "printwindow", "bitblt")


@dataclass
class Frame:
    width: int
    height: int
    source: str
    region: tuple = ()


class CaptureAdapter:
    """backends: name -> callable(region) -> Frame, injectable."""

    def __init__(self, backends: Optional[Dict[str, Callable]] = None):
        if backends is None:
            from friday.windows.real_backends import (
                default_capture_backends)
            backends = default_capture_backends()
        self._backends = backends

    def capture(self, region: tuple = (),
                occluded: bool = False) -> Frame:
        errors = []
        for name in CAPTURE_ORDER:
            if occluded and name == "bitblt":
                errors.append("bitblt cannot see occluded windows")
                continue
            backend = self._backends.get(name)
            if backend is None:
                errors.append(f"{name}: binding not installed")
                continue
            try:
                return backend(region)
            except Exception as exc:
                errors.append(f"{name}: {exc}")
        raise SurfaceUnavailable(
            "capture ladder exhausted: " + "; ".join(errors))

    def read_screen_text(self, tree_text: str = "",
                         ocr_fn: Optional[Callable[[Frame], str]] = None,
                         region: tuple = ()) -> str:
        """Tree first (free, exact); OCR only when tree is blind."""
        if tree_text.strip():
            return tree_text
        frame = self.capture(region)
        if ocr_fn is None:
            raise SurfaceUnavailable(
                "tree empty and no OCR backend; vision fallback")
        return ocr_fn(frame)
