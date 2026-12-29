"""Capture ladder: UIA/DOM tree first, then WGC -> DXGI ->
PrintWindow -> BitBlt. Protected/DRM content returns black and
is reported honestly, never circumvented. Secure desktop (UAC/
lock) is uncapturable by design: human lane.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from friday.windows.uia import SurfaceUnavailable

CAPTURE_ORDER = ("wgc", "dxgi", "printwindow", "bitblt")
_MAX_DIM = 32768
_MAX_COORD = 100000


@dataclass
class Frame:
    width: int
    height: int
    source: str
    region: tuple = ()
    # Brightest pixel (0-255) when the backend measured it. A frame
    # whose max is 0 is uniformly black: protected/DRM content or a
    # failed grab, NOT a usable screenshot. None = unmeasured
    # (legacy/fake backends), accepted but unverified.
    max_luma: Optional[float] = None


def validate_region(region: tuple = ()) -> tuple:
    """() (full screen) or (left, top, width, height) of finite
    ints with positive bounded size. NaN/negative/huge rects
    never reach a capture backend (coordinate safety)."""
    if region is None or region == ():
        return ()
    if not isinstance(region, (tuple, list)) or len(region) != 4:
        raise SurfaceUnavailable(
            "capture region must be (left, top, width, height)")
    values = []
    for value in region:
        if isinstance(value, bool) or not isinstance(value, int):
            raise SurfaceUnavailable(
                "capture region values must be integer pixels")
        values.append(value)
    left, top, width, height = values
    if not (-_MAX_COORD <= left <= _MAX_COORD
            and -_MAX_COORD <= top <= _MAX_COORD
            and 0 < width <= _MAX_DIM and 0 < height <= _MAX_DIM):
        raise SurfaceUnavailable(
            f"capture region out of bounds: {tuple(values)!r}")
    return tuple(values)


