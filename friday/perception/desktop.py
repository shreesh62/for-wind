"""Desktop perception adapter — bridges Windows UIA to FRIDAY types.

Connects the existing awareness/state_cache and awareness/windows/uia_monitor
to the new WorldStateBuilder by converting their outputs to UIElement and
WindowInfo objects.
"""

from __future__ import annotations

import logging
from typing import List, Optional, Tuple

from friday.perception.types import BoundingBox, UIElement, WindowInfo, PerceptionSource
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


class DesktopPerception:
    """Adapts Windows desktop state into FRIDAY perception types.

    This bridges the existing awareness subsystem (state_cache, UIA monitor)
    to the new WorldState architecture without rewriting the working code.

    Usage:
        perception = DesktopPerception(state_cache=awareness_controller.state_cache)
        window = perception.get_active_window()
        elements = perception.get_ui_elements()
        cursor = perception.get_cursor_position()
    """

    def __init__(self, state_cache=None) -> None:
        """Initialize with optional state cache from awareness controller.

        Args:
            state_cache: The existing awareness.state_cache.StateCache instance
        """
        self._state_cache = state_cache
        self.last_error: str = ""
        self.cursor_known: bool = False

    @property
    def available(self) -> bool:
        """Whether desktop perception is available."""
        return self._state_cache is not None

    def get_active_window(self) -> Optional[WindowInfo]:
        """Get the currently active/foreground window.

        Returns:
            WindowInfo or None if unavailable
        """
        if not self._state_cache:
            return self._get_window_fallback()

        try:
            context = self._state_cache.get_window()
            if not context:
                return self._get_window_fallback()

            return WindowInfo(
                title=getattr(context, 'title', '') or '',
                process_name=getattr(context, 'app_exe', '') or '',
                pid=getattr(context, 'pid', 0) or 0,
                class_name=getattr(context, 'class_name', '') or '',
                handle=getattr(context, 'handle', 0) or 0,
                # Missing foreground flag is unknown, never a
                # fabricated foreground claim.
                is_foreground=getattr(context, 'is_foreground', False),
                source=PerceptionSource.PROCESS,
            )
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"active window read failed: "
                               f"{exc_note(exc)}")
            logger.warning("desktop %s", self.last_error)
            return self._get_window_fallback()

    def get_ui_elements(self) -> List[UIElement]:
        """Get visible UI elements from the UIA monitor.

        Returns:
            List of UIElement objects
        """
        if not self._state_cache:
            # Unknown elements are not an empty desktop.
            self.last_error = "UI elements unknown: no state cache"
            return []

        try:
            # The state cache may provide UIA elements via get_uia_elements(); the
            # real awareness StateCache instead exposes them on the current window
            # context (`get_window().elements`, each carrying a `bounding_rect`).
            # Read whichever is available so the Accessibility tier is actually
            # populated on the live path.
            raw_elements = None
            if hasattr(self._state_cache, 'get_uia_elements'):
                raw_elements = self._state_cache.get_uia_elements()
            elif hasattr(self._state_cache, '_uia_elements'):
                raw_elements = self._state_cache._uia_elements

            if not raw_elements and hasattr(self._state_cache, 'get_window'):
                window = self._state_cache.get_window()
                raw_elements = getattr(window, 'elements', None) if window else None

            if raw_elements is None:
                # Unknown inventory is not an empty desktop.
                self.last_error = (
                    "UI elements unknown: no element inventory")
                return []
            if isinstance(raw_elements, (str, bytes, dict)):
                self.last_error = (
                    "UI elements unknown: inventory is "
                    f"{type(raw_elements).__name__}, not a list")
                return []
            # Bounded materialisation: a huge/hostile
            # inventory iterable must not be consumed whole
            # to report a 2000-element truncation.
            if isinstance(raw_elements, (list, tuple)):
                raw_total = len(raw_elements)
                raw_list = list(raw_elements[:2001])
            else:
                raw_list = []
                for _item in raw_elements:
                    raw_list.append(_item)
                    if len(raw_list) > 2000:
                        break
                raw_total = len(raw_list)
            # A clean read clears stale errors; conversion and
            # truncation notes below re-set it for this read.
            self.last_error = ""

            elements: List[UIElement] = []
            dropped = 0
            convert_notes = []
            for raw in raw_list[:2000]:
                before = self.last_error
                elem = self._convert_uia_element(raw)
                if self.last_error and self.last_error != before:
                    if self.last_error not in convert_notes:
                        convert_notes.append(self.last_error)
                if elem:
                    elements.append(elem)
                else:
                    dropped += 1
            notes = []
            if raw_total > 2000:
                notes.append(
                    f"UI elements truncated at 2000 of "
                    f"{raw_total if isinstance(raw_elements, (list, tuple)) else 'more than 2000'}")
            if dropped:
                notes.append(
                    f"UI elements partial: {dropped} malformed "
                    "row(s) dropped")
            notes.extend(convert_notes)
            # Malformed/truncated rows survive the return: a
            # partial inventory is never a clean complete list.
            self.last_error = "; ".join(notes)[:1500]
            return elements
        except Exception as exc:  # noqa: BLE001
            # Unknown elements are not an empty desktop.
            self.last_error = (f"UI elements read failed: "
                               f"{exc_note(exc)}")
            logger.warning("desktop %s", self.last_error)
            return []

    def get_cursor_position(self) -> Tuple[int, int]:
        """Get current cursor position.

        Returns:
            (x, y) tuple
        """
        try:
            import pyautogui
            pos = pyautogui.position()
            x, y = pos.x, pos.y
            if any(isinstance(v, bool)
                   or not isinstance(v, (int, float))
                   or (isinstance(v, int)
                       and not (-10 ** 7 <= v <= 10 ** 7))
                   or (isinstance(v, float)
                       and not (-10 ** 7 <= v <= 10 ** 7))
                   for v in (x, y)):
                raise ValueError("cursor position corrupt")
            self.cursor_known = True
            return (int(x), int(y))
        except Exception as exc:  # noqa: BLE001
            # (0,0) is a real corner; cursor_known/last_error
            # carry that this tuple is unknown, not measured.
            self.cursor_known = False
            self.last_error = (f"cursor position unknown: "
                               f"{exc_note(exc)}")
            logger.warning("desktop %s", self.last_error)
            return (0, 0)

    def get_focused_element(self) -> Optional[UIElement]:
        """Get the currently focused UI element.

        Returns:
            UIElement or None
        """
        elements = self.get_ui_elements()
        focused = [elem for elem in elements if elem.focused]
        if len(focused) > 1:
            # Ambiguous focus identity: never first-match.
            self.last_error = (
                f"focused element ambiguous: {len(focused)} "
                "elements claim focus")
            return None
        return focused[0] if focused else None

    @staticmethod
    def _enabled_of(has, get) -> bool:
        """Explicit disabled/hidden/corrupt flags are not
        enabled, across producer spellings (aria_hidden,
        isHidden, visibility/display/opacity shapes)."""
        from friday.perception.types import (
            _element_hidden_disabled)
        keys = ("enabled", "disabled", "aria-disabled",
                "aria_disabled", "ariaDisabled", "hidden",
                "aria-hidden", "aria_hidden", "ariaHidden",
                "is_hidden", "isHidden", "inert", "occluded",
                "is_occluded", "offscreen", "is_offscreen",
                "visible", "is_visible", "isVisible",
                "visibility", "display", "opacity",
                "pointer-events", "pointerEvents")
        attrs = {k: get(k) for k in keys if has(k)}
        return not _element_hidden_disabled(attrs)

    def _bbox_of(self, bbox_data) -> BoundingBox:
        """Strict geometry: a string/dict/bool/sub-pixel bbox
        is unknown geometry (0x0, confidence 0), never digits
        of a string read as coordinates."""
        if bbox_data is None:
            return BoundingBox(x=0, y=0, width=0, height=0)
        import math
        if isinstance(bbox_data, (list, tuple)) and \
                len(bbox_data) == 4 and all(
                    isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and -10 ** 7 <= v <= 10 ** 7
                    and (isinstance(v, int) or math.isfinite(v))
                    for v in bbox_data) and \
                bbox_data[2] >= 0 and bbox_data[3] >= 0:
            # HiDPI float geometry: floor origin, ceil size so
            # the rect covers the element, never truncates it.
            return BoundingBox(
                x=math.floor(bbox_data[0]),
                y=math.floor(bbox_data[1]),
                width=math.ceil(bbox_data[2]),
                height=math.ceil(bbox_data[3]))
        self.last_error = "UI element bbox unknown: corrupt shape"
        return BoundingBox(x=0, y=0, width=0, height=0)

    def _convert_uia_element(self, raw) -> Optional[UIElement]:
        """Convert a raw UIA element to our UIElement type.

        Handles various formats that the existing UIA monitor might produce.
        """
        try:
            # Handle dict format
            if isinstance(raw, dict):
                text = raw.get('text', '') or raw.get('name', '') or ''
                control_type = raw.get('control_type', '') or raw.get('type', '') or ''
                if not isinstance(text, str) or \
                        not isinstance(control_type, str):
                    self.last_error = (
                        "UI element label unknown: non-string text/type")
                    text = text if isinstance(text, str) else ""
                    control_type = control_type if isinstance(
                        control_type, str) else ""
                bbox_data = (raw.get('bbox', None) or raw.get('bounding_box', None)
                             or raw.get('bounding_rect', None))

                bbox = self._bbox_of(bbox_data)

                return UIElement(
                    text=text,
                    control_type=control_type,
                    bbox=bbox,
                    focused=raw.get('focused', False),
                    enabled=self._enabled_of(raw.__contains__, raw.get),
                    automation_id=raw.get('automation_id', '') or '',
                    class_name=raw.get('class_name', '') or '',
                    confidence=(1.0 if bbox.width > 0
                                and bbox.height > 0
                                else 0.0),
                    source=PerceptionSource.UIA,
                )

            # Handle object format (dataclass or namedtuple)
            if hasattr(raw, 'text') or hasattr(raw, 'name'):
                text = getattr(raw, 'text', '') or getattr(raw, 'name', '') or ''
                control_type = getattr(raw, 'control_type', '') or getattr(raw, 'type', '') or ''

                bbox_data = (getattr(raw, 'bounding_box', None) or getattr(raw, 'bbox', None)
                             or getattr(raw, 'bounding_rect', None))
                bbox = self._bbox_of(bbox_data)

                return UIElement(
                    text=text,
                    control_type=control_type,
                    bbox=bbox,
                    focused=getattr(raw, 'focused', False),
                    enabled=self._enabled_of(
                        lambda k: hasattr(raw, k),
                        lambda k: getattr(raw, k, None)),
                    automation_id=getattr(raw, 'automation_id', '') or '',
                    class_name=getattr(raw, 'class_name', '') or '',
                    confidence=(1.0 if bbox.width > 0
                                and bbox.height > 0
                                else 0.0),
                    source=PerceptionSource.UIA,
                )

            return None
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"UI element convert failed: "
                               f"{exc_note(exc)}")
            logger.warning("desktop %s", self.last_error)
            return None

    def _get_window_fallback(self) -> Optional[WindowInfo]:
        """Fallback: get window info directly via pyautogui/win32."""
        try:
            import pyautogui
            active = pyautogui.getActiveWindow()
            if active:
                return WindowInfo(
                    title=active.title or '',
                    process_name='',
                    pid=0,
                    handle=0,
                    is_foreground=True,
                    source=PerceptionSource.PROCESS,
                )
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"window fallback failed: "
                               f"{exc_note(exc)}")
            logger.warning("desktop %s", self.last_error)
        return None
