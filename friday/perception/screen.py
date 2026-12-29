"""Screen capture module using MSS for fast, cross-process screenshots.

MSS is preferred over PIL.ImageGrab because:
- Faster (direct memory access)
- Supports multi-monitor
- Works without focus (captures behind windows)
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
from dataclasses import dataclass
from typing import Optional, Tuple

logger = logging.getLogger(__name__)
from friday.exc_note import exc_note

try:
    import mss
    import mss.tools
    MSS_AVAILABLE = True
except ImportError:
    MSS_AVAILABLE = False

try:
    from PIL import Image
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False


@dataclass
class Screenshot:
    """A captured screenshot with metadata."""

    image: object  # PIL.Image or mss raw
    width: int
    height: int
    pixel_hash: str
    timestamp: float
    monitor_index: int = 0
    capture_ms: float = 0.0

    def __post_init__(self) -> None:
        # Metadata must describe the actual frame: a fabricated
        # size scales every downstream click wrongly.
        try:
            img_w = getattr(self.image, "width", None)
            img_h = getattr(self.image, "height", None)
        except Exception:
            img_w = img_h = None
        if isinstance(img_w, int) and not isinstance(img_w, bool) \
                and isinstance(img_h, int) \
                and not isinstance(img_h, bool) \
                and 0 < img_w <= 100000 and 0 < img_h <= 100000:
            self.width, self.height = img_w, img_h
        else:
            for name in ("width", "height"):
                value = getattr(self, name)
                setattr(self, name, value if isinstance(value, int)
                        and not isinstance(value, bool)
                        and 0 < value <= 100000 else 0)
        # A non-hash-shaped "hash" is untrusted text:
        # digest-bound, never retained raw or truncated
        # into an alias of a distinct frame.
        from friday.perception.types import _bind_hash
        self.pixel_hash = _bind_hash(self.pixel_hash)
        stamp = self.timestamp
        self.timestamp = float(stamp) if isinstance(
            stamp, (int, float)) and not isinstance(stamp, bool) \
            and (0 <= stamp <= 4102444800
                 if isinstance(stamp, int)
                 else math.isfinite(stamp)
                 and 0.0 <= stamp <= 4102444800) else 0.0
        self.monitor_index = self.monitor_index if isinstance(
            self.monitor_index, int) and not isinstance(
            self.monitor_index, bool) \
            and 0 <= self.monitor_index <= 64 else 0
        ms = self.capture_ms
        self.capture_ms = float(ms) if isinstance(ms, (int, float)) \
            and not isinstance(ms, bool) and (
                0 <= ms <= 3600000 if isinstance(ms, int)
                else math.isfinite(ms) and 0.0 <= ms <= 3600000) \
            else 0.0

    def save(self, path: str) -> None:
        """Save screenshot to disk; raise when it cannot.

        A silent no-op would let callers treat a missing file
        as captured evidence."""
        if PIL_AVAILABLE and isinstance(self.image, Image.Image):
            self.image.save(path)
        elif hasattr(self.image, 'save'):
            self.image.save(path)
        else:
            raise TypeError(
                f"screenshot image {type(self.image).__name__} "
                f"cannot be saved")


class ScreenCapture:
    """Fast screen capture using MSS with PIL fallback.

    Usage:
        capture = ScreenCapture()
        screenshot = capture.grab()
        print(f"Hash: {screenshot.pixel_hash}")
        print(f"Size: {screenshot.width}x{screenshot.height}")
    """

    def __init__(self) -> None:
        self._sct: Optional[object] = None
        self.last_error: str = ""
        if MSS_AVAILABLE:
            try:
                self._sct = mss.mss()
            except Exception as exc:  # noqa: BLE001
                self._sct = None  # headless/no display
                self.last_error = (f"MSS init failed: "
                                   f"{exc_note(exc)}")
                logger.warning("screen %s", self.last_error)

    @property
    def available(self) -> bool:
        """Whether screen capture is available."""
        return self._sct is not None or PIL_AVAILABLE

    def grab(
        self,
        monitor: int = 0,
        region: Optional[Tuple[int, int, int, int]] = None,
    ) -> Optional[Screenshot]:
        """Capture the screen or a region.

        Args:
            monitor: Monitor index (0 = all monitors combined, 1+ = specific)
            region: Optional (left, top, width, height) region to capture

        Returns:
            Screenshot object or None if capture fails
        """
        start = time.perf_counter()
        # Invalid monitor/region is unknown evidence: never
        # capture some other area and call it the request.
        if isinstance(monitor, bool) or not isinstance(monitor, int) \
                or monitor < 0 or monitor > 64:
            self.last_error = "monitor invalid"
            return None
        if region is not None and monitor != 0:
            # A region is absolute desktop geometry; claiming
            # it as a specific monitor's frame is wrong evidence.
            self.last_error = (
                "monitor/region invalid: region capture cannot "
                "claim a specific monitor")
            return None
        if region is not None:
            # Strict int geometry: a string region, bool, or
            # sub-pixel size truncating to 0 must never capture
            # a different area and call it the request.
            if not isinstance(region, (tuple, list)) \
                    or len(region) != 4 or any(
                        isinstance(v, bool)
                        or not isinstance(v, int) for v in region) \
                    or not (-100000 <= region[0] <= 100000) \
                    or not (-100000 <= region[1] <= 100000) \
                    or not (1 <= region[2] <= 16384) \
                    or not (1 <= region[3] <= 16384):
                self.last_error = "capture region invalid"
                return None
            region = tuple(region)

        if MSS_AVAILABLE and self._sct:
            shot = self._grab_mss(monitor, region, start)
            if shot is not None:
                self.last_error = ""
                return shot
            if PIL_AVAILABLE and monitor == 0:
                # MSS failure falls back instead of reporting
                # no screen while a working lane exists.  PIL
                # cannot select a monitor, so for monitor>0 a
                # fallback would substitute the primary display
                # as evidence for another one.
                shot = self._grab_pil(region, start)
                if shot is not None:
                    self.last_error = ""
                return shot
            return None
        elif PIL_AVAILABLE and monitor == 0:
            shot = self._grab_pil(region, start)
            if shot is not None:
                self.last_error = ""
            return shot
        if monitor != 0:
            self.last_error = (
                f"monitor {monitor} unavailable: no "
                "monitor-selecting capture backend")
        else:
            self.last_error = self.last_error or "no capture backend"
        return None

    def grab_hash_only(
        self,
        monitor: int = 0,
        region: Optional[Tuple[int, int, int, int]] = None,
    ) -> str:
        """Capture screen and return only the hash (for change detection).

        More memory-efficient when the image isn't needed.
        """
        screenshot = self.grab(monitor=monitor, region=region)
        if screenshot:
            return screenshot.pixel_hash
        return ""

    def _grab_mss(
        self,
        monitor: int,
        region: Optional[Tuple[int, int, int, int]],
        start: float,
    ) -> Optional[Screenshot]:
        """Capture using MSS."""
        try:
            if region:
                left, top, width, height = region
                grab_area = {"left": left, "top": top, "width": width, "height": height}
            else:
                monitors = self._sct.monitors
                if 0 <= monitor < len(monitors):
                    grab_area = monitors[monitor]
                else:
                    # Wrong-monitor pixels are wrong evidence;
                    # never silently capture monitor 0 instead.
                    self.last_error = (
                        f"monitor {monitor} out of range "
                        f"({len(monitors)} available)")
                    logger.warning("screen %s", self.last_error)
                    return None

            if not isinstance(grab_area, dict):
                self.last_error = "capture area unknown: corrupt monitor"
                return None
            raw = self._sct.grab(grab_area)
            raw_w, raw_h = getattr(raw, "width", 0), getattr(
                raw, "height", 0)
            if not (isinstance(raw_w, int)
                    and not isinstance(raw_w, bool)
                    and isinstance(raw_h, int)
                    and not isinstance(raw_h, bool)
                    and 0 < raw_w <= 100000
                    and 0 < raw_h <= 100000):
                self.last_error = "capture returned empty/corrupt frame"
                return None
            rgb = getattr(raw, "rgb", None)
            if not isinstance(rgb, (bytes, bytearray)) \
                    or len(rgb) < raw_w * raw_h * 3:
                self.last_error = "capture returned truncated frame"
                return None
            # The frame must be the area asked for: a
            # different-sized frame is wrong-monitor/region
            # evidence, never the requested capture.
            _want_w = grab_area.get("width") if isinstance(
                grab_area, dict) else None
            _want_h = grab_area.get("height") if isinstance(
                grab_area, dict) else None
            if isinstance(_want_w, int) and isinstance(
                    _want_h, int) and _want_w > 0 \
                    and _want_h > 0 and (
                    raw_w != _want_w or raw_h != _want_h):
                self.last_error = (
                    "capture frame size does not match "
                    "requested area")
                return None
            rgb = bytes(rgb[:raw_w * raw_h * 3])
            capture_ms = (time.perf_counter() - start) * 1000

            # Compute hash from raw pixels
            pixel_hash = hashlib.sha256(rgb).hexdigest()[:16]

            # Convert to PIL Image if available
            image = None
            width = raw.width
            height = raw.height
            if PIL_AVAILABLE:
                image = Image.frombytes("RGB", (width, height), rgb)
            else:
                image = raw

            return Screenshot(
                image=image,
                width=width,
                height=height,
                pixel_hash=pixel_hash,
                timestamp=time.time(),
                monitor_index=monitor,
                capture_ms=capture_ms,
            )
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"capture failed: "
                               f"{exc_note(exc)}")
            logger.warning("screen %s", self.last_error)
            return None

    def _grab_pil(
        self,
        region: Optional[Tuple[int, int, int, int]],
        start: float,
    ) -> Optional[Screenshot]:
        """Capture using PIL.ImageGrab (fallback)."""
        try:
            from PIL import ImageGrab

            if region:
                left, top, width, height = region
                bbox = (left, top, left + width, top + height)
                # all_screens: without it PIL clips to the
                # primary monitor, so a region on a left/top
                # monitor (negative origin) silently returns
                # primary-monitor pixels as that region.
                try:
                    image = ImageGrab.grab(
                        bbox=bbox, all_screens=True)
                except TypeError:
                    image = ImageGrab.grab(bbox=bbox)
            else:
                try:
                    image = ImageGrab.grab(all_screens=True)
                except TypeError:
                    image = ImageGrab.grab()

            if not getattr(image, "width", 0) or \
                    not getattr(image, "height", 0):
                self.last_error = "capture returned empty frame"
                return None
            if region and (image.width != region[2]
                           or image.height != region[3]):
                # Same fence as the MSS lane: a different-
                # sized frame is clipped/wrong-monitor
                # evidence, never the requested capture.
                self.last_error = (
                    "capture frame size does not match "
                    "requested area")
                return None
            capture_ms = (time.perf_counter() - start) * 1000

            # Compute hash
            pixel_hash = hashlib.sha256(image.tobytes()).hexdigest()[:16]

            return Screenshot(
                image=image,
                width=image.width,
                height=image.height,
                pixel_hash=pixel_hash,
                timestamp=time.time(),
                monitor_index=0,
                capture_ms=capture_ms,
            )
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"capture failed: "
                               f"{exc_note(exc)}")
            logger.warning("screen %s", self.last_error)
            return None

    def close(self) -> None:
        """Release MSS resources."""
        if self._sct and hasattr(self._sct, 'close'):
            try:
                self._sct.close()
            except Exception as exc:  # noqa: BLE001
                self.last_error = (f"MSS close failed: "
                                   f"{exc_note(exc)}")
                logger.warning("screen %s", self.last_error)
            self._sct = None
