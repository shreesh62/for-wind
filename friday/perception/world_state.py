"""WorldState — Single source of truth for machine perception.

This is the authoritative snapshot of everything FRIDAY knows about
the current environment at a given moment. No action should be taken
without consulting a current WorldState.

Design principles:
- Immutable once built (use WorldStateBuilder to construct)
- Hash-based change detection for verification
- All perception sources feed into one unified object
- Derived facts are computed at build time
"""

from __future__ import annotations

import hashlib
import math
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from friday.perception.types import (
    BrowserElement,
    OCRRegion,
    PerceptionSource,
    ScreenRegion,
    UIElement,
    WindowInfo,
)


def _redact(value, limit=256):
    if not isinstance(value, str):
        return None
    try:
        from friday.secrets_text import redact
        return redact(value)[:limit]
    except Exception:
        return "[withheld]"


def _aria_hidden(elem) -> bool:
    """aria-hidden/hidden DOM node: present in markup, not
    perceivable, so its text/role is not screen evidence."""
    attrs = getattr(elem, "attributes", None)
    if not isinstance(attrs, dict):
        return False
    for key, value in attrs.items():
        if not isinstance(key, str):
            continue
        name = key.strip().lower().replace("_", "-")
        if name == "aria-hidden" and str(value).strip().lower() \
                in ("true", "1", "yes"):
            return True
        if name == "hidden" and str(value).strip().lower() \
                not in ("false", "0", "no"):
            return True
    return False


def _typed_list(value, kind, limit):
    if not isinstance(value, (list, tuple)):
        return []
    return [v for v in list(value)[:limit] if isinstance(v, kind)]


@dataclass
class DerivedFacts:
    """High-level facts derived from raw perception data."""

    possible_login_screen: bool = False
    possible_error_dialog: bool = False
    possible_profile_selection: bool = False
    possible_consent_dialog: bool = False
    possible_loading: bool = False
    has_text_input_focused: bool = False
    has_modal_overlay: bool = False

    def __post_init__(self) -> None:
        for name in ("possible_login_screen", "possible_error_dialog",
                     "possible_profile_selection", "possible_consent_dialog",
                     "possible_loading", "has_text_input_focused",
                     "has_modal_overlay"):
            setattr(self, name, getattr(self, name) is True)


@dataclass
class WorldState:
    """Complete snapshot of the observable machine state.

    This is the single authoritative source of truth for all perception.
    The cognitive loop must always build a fresh WorldState before planning.
    """

    # Metadata
    timestamp: float
    build_duration_ms: float = 0.0
    sources_used: List[PerceptionSource] = field(default_factory=list)

    # Desktop perception
    active_window: Optional[WindowInfo] = None
    cursor_position: Tuple[int, int] = (0, 0)
    focused_element: Optional[UIElement] = None
    ui_elements: List[UIElement] = field(default_factory=list)

    # Visual perception
    screenshot_hash: str = ""
    ocr_regions: List[OCRRegion] = field(default_factory=list)
    screen_regions: List[ScreenRegion] = field(default_factory=list)

    # Browser perception
    browser_url: Optional[str] = None
    browser_title: Optional[str] = None
    browser_elements: List[BrowserElement] = field(default_factory=list)
    browser_connected: bool = False

    # Derived facts (computed at build time)
    derived: DerivedFacts = field(default_factory=DerivedFacts)

    # State hash for change detection
    _hash: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        # Bounded snapshot, strict flags, finite timestamp: an
        # unbounded/NaN snapshot is unknown, not authoritative.
        # A bare string is not an element list (no char iteration),
        # and only real element types enter the snapshot.
        self.ui_elements = _typed_list(self.ui_elements, UIElement, 2000)
        self.ocr_regions = _typed_list(self.ocr_regions, OCRRegion, 2000)
        self.screen_regions = _typed_list(
            self.screen_regions, ScreenRegion, 512)
        self.browser_elements = _typed_list(
            self.browser_elements, BrowserElement, 2000)
        self.sources_used = _typed_list(
            self.sources_used, PerceptionSource, 32)
        self.browser_connected = self.browser_connected is True
        def _bounded_number(value, high):
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)):
                return 0.0
            if isinstance(value, int):
                return float(value) if 0 <= value <= high else 0.0
            return value if math.isfinite(value) \
                and 0.0 <= value <= high else 0.0
        self.timestamp = _bounded_number(self.timestamp, 4102444800)
        self.build_duration_ms = _bounded_number(
            self.build_duration_ms, 3600000)
        if not isinstance(self.active_window, WindowInfo):
            self.active_window = None
        if not isinstance(self.focused_element, UIElement):
            self.focused_element = None
        cursor = self.cursor_position
        if isinstance(cursor, (list, tuple)) and len(cursor) == 2 and all(
                isinstance(v, (int, float)) and not isinstance(v, bool)
                and -10 ** 7 <= v <= 10 ** 7
                and (isinstance(v, int) or math.isfinite(v))
                for v in cursor):
            self.cursor_position = (int(cursor[0]), int(cursor[1]))
        else:
            self.cursor_position = (0, 0)
        from friday.perception.types import _bind_hash, _redact_label
        self.screenshot_hash = _bind_hash(self.screenshot_hash)
        if isinstance(self.browser_url, str) and self.browser_url:
            try:
                from friday.browser_unknown import _bounded_note
                self.browser_url = _bounded_note(
                    self.browser_url, 2048) or None
            except Exception:
                self.browser_url = None
        else:
            self.browser_url = None
        self.browser_title = _redact_label(
            self.browser_title, 512) if isinstance(
            self.browser_title, str) else None
        if not isinstance(self.derived, DerivedFacts):
            self.derived = DerivedFacts()
        # A supplied hash is never trusted identity: it is
        # recomputed from content, so a fake/stale hash cannot
        # make changed state read as unchanged.
        self._hash = self._compute_hash()

    @property
    def state_hash(self) -> str:
        """Hash of current content (recomputed: elements are
        mutable, and a stale hash would hide real change)."""
        try:
            return self._compute_hash()
        except Exception:
            return self._hash if isinstance(self._hash, str) else ""

    @property
    def browser_open(self) -> bool:
        """Whether a browser tab is detected."""
        return self.browser_connected is True and bool(self.browser_url)

    @property
    def all_text(self) -> str:
        """All perceivable text combined (for keyword searches)."""
        parts: List[str] = []
        # Hidden/disabled text is not perceivable text: it
        # must not drive keyword/derived/contains verdicts.
        for collection, flag in (
                (self.ui_elements, "enabled"),
                (self.ocr_regions, None),
                (self.browser_elements, "visible")):
            if not isinstance(collection, (list, tuple)):
                continue
            for elem in list(collection)[:2000]:
                if flag and getattr(elem, flag, None) is not True:
                    continue
                if flag is None:
                    # OCR: zero/NaN-confidence text is a guess
                    # the sensor itself disowns, not evidence.
                    conf = getattr(elem, "confidence", None)
                    if not (isinstance(conf, (int, float))
                            and not isinstance(conf, bool)
                            and math.isfinite(float(conf))
                            and conf > 0):
                        continue
                if _aria_hidden(elem):
                    continue
                text = getattr(elem, "text", None)
                if isinstance(text, str) and text:
                    parts.append(text[:4000])
        return " ".join(parts)[:50000]

    def _find_unique(self, collection, text, extra_ok):
        """Exact-text match wins over substring; duplicate exact
        matches are ambiguous identity, never first-match."""
        target = str(text or "").strip().lower() \
            if isinstance(text, str) else ""
        if not target:
            return None
        exact, partial = [], []
        items = collection if isinstance(
            collection, (list, tuple)) else []
        for elem in list(items)[:2000]:
            etext = getattr(elem, "text", None)
            if not isinstance(etext, str) or not extra_ok(elem):
                continue
            lowered = etext.strip().lower()
            if lowered == target:
                exact.append(elem)
            elif target in lowered:
                partial.append(elem)
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            return None
        return partial[0] if len(partial) == 1 else None

    def find_ui_element(
        self, text: str, *, control_type: Optional[str] = None
    ) -> Optional[UIElement]:
        """Find a UI element by text match (case-insensitive)."""
        def _ok(elem):
            if getattr(elem, "enabled", None) is not True:
                return False
            if control_type is None or control_type == "":
                return True
            if not isinstance(control_type, str):
                return False
            from friday.perception.types import _canonical_kind
            return _canonical_kind(
                getattr(elem, "control_type", "")) == \
                _canonical_kind(control_type)
        return self._find_unique(self.ui_elements, text, _ok)

    def find_ocr_text(self, text: str) -> Optional[OCRRegion]:
        """Find an OCR region containing the given text."""
        return self._find_unique(
            self.ocr_regions, text,
            lambda elem: isinstance(
                getattr(elem, "confidence", None), (int, float))
            and not isinstance(
                getattr(elem, "confidence", None), bool)
            and getattr(elem, "confidence", 0) > 0)

    def find_browser_element(
        self, text: str, *, tag: Optional[str] = None,
        clickable_only: bool = False
    ) -> Optional[BrowserElement]:
        """Find a browser element by text match."""
        def _ok(elem):
            if getattr(elem, "visible", None) is not True:
                return False
            if tag is not None and tag != "":
                if not isinstance(tag, str):
                    return False
                etag = getattr(elem, "tag", "")
                if not isinstance(etag, str) or \
                        etag.strip().lower() != tag.strip().lower():
                    return False
            if clickable_only is True and getattr(
                    elem, "clickable", None) is not True:
                return False
            return True
        return self._find_unique(self.browser_elements, text, _ok)

    def contains_text(self, text: str) -> bool:
        """Check if any perception source contains the given text."""
        if not isinstance(text, str):
            return False
        needle = text.strip().lower()
        if not needle:
            return False
        # Per-element: a phrase spanning two unrelated
        # elements' joined text was never on screen.
        for collection, flag in (
                (self.ui_elements, "enabled"),
                (self.ocr_regions, None),
                (self.browser_elements, "visible")):
            if not isinstance(collection, (list, tuple)):
                continue
            for elem in list(collection)[:2000]:
                if flag and getattr(elem, flag, None) is not True:
                    continue
                if flag is None:
                    conf = getattr(elem, "confidence", None)
                    if not (isinstance(conf, (int, float))
                            and not isinstance(conf, bool)
                            and math.isfinite(float(conf))
                            and conf > 0):
                        continue
                if _aria_hidden(elem):
                    continue
                etext = getattr(elem, "text", None)
                if isinstance(etext, str) and \
                        needle in etext[:4000].lower():
                    return True
        return False

    def diff_from(self, previous: "WorldState") -> Dict[str, bool]:
        """Compute what changed between two world states."""
        if not isinstance(previous, WorldState):
            # No previous snapshot: everything is changed/unknown,
            # never "nothing changed".
            return {"window_changed": True, "url_changed": True,
                    "screenshot_changed": True, "focus_changed": True,
                    "element_count_changed": True, "hash_changed": True}
        return {
            "window_changed": (
                (self.active_window and previous.active_window and
                 (self.active_window.title,
                  self.active_window.process_name,
                  getattr(self.active_window, "class_name", ""),
                  getattr(self.active_window, "pid", 0),
                  getattr(self.active_window, "handle", 0),
                  getattr(self.active_window,
                          "is_foreground", False))
                 != (previous.active_window.title,
                     previous.active_window.process_name,
                     getattr(previous.active_window,
                             "class_name", ""),
                     getattr(previous.active_window, "pid", 0),
                     getattr(previous.active_window,
                             "handle", 0),
                     getattr(previous.active_window,
                             "is_foreground", False)))
                or (self.active_window is None) != (previous.active_window is None)
            ),
            "url_changed": self.browser_url != previous.browser_url,
            "screenshot_changed": self.screenshot_hash != previous.screenshot_hash,
            "focus_changed": (
                (self.focused_element and previous.focused_element and
                 (self.focused_element.text,
                  getattr(self.focused_element,
                          "control_type", ""),
                  getattr(self.focused_element,
                          "automation_id", ""))
                 != (previous.focused_element.text,
                     getattr(previous.focused_element,
                             "control_type", ""),
                     getattr(previous.focused_element,
                             "automation_id", "")))
                or (self.focused_element is None) != (previous.focused_element is None)
            ),
            "element_count_changed": any(
                len(getattr(self, name)) != len(
                    getattr(previous, name))
                if isinstance(getattr(self, name), (list, tuple))
                and isinstance(getattr(previous, name),
                               (list, tuple)) else True
                for name in ("ui_elements", "ocr_regions",
                             "browser_elements",
                             "screen_regions")),
            "hash_changed": self.state_hash != previous.state_hash,
        }

    def to_summary(self) -> Dict:
        """Compact summary for logging and LLM context.

        URL query/fragment (tokens) and unbounded titles never
        ride into logs/model context."""
        safe_url = None
        if isinstance(self.browser_url, str) and self.browser_url:
            try:
                from friday.browser_unknown import _bounded_note
                safe_url = _bounded_note(self.browser_url, 512)
            except Exception:
                safe_url = "[withheld]"
        return {
            "timestamp": self.timestamp,
            "window": (_redact(self.active_window.title)
                       if self.active_window else None),
            "app": (_redact(self.active_window.process_name)
                    if self.active_window else None),
            "cursor": self.cursor_position,
            "focused": (_redact(self.focused_element.text)
                        if self.focused_element else None),
            "ui_elements": len(self.ui_elements) if isinstance(self.ui_elements, (list, tuple)) else 0,
            "ocr_regions": len(self.ocr_regions) if isinstance(self.ocr_regions, (list, tuple)) else 0,
            "browser_url": safe_url,
            "browser_title": _redact(self.browser_title),
            "browser_elements": len(self.browser_elements) if isinstance(self.browser_elements, (list, tuple)) else 0,
            "derived": {
                "login": getattr(self.derived, "possible_login_screen",
                                 None) is True,
                "error": getattr(self.derived, "possible_error_dialog",
                                 None) is True,
                "loading": getattr(self.derived, "possible_loading",
                                   None) is True,
                "modal": getattr(self.derived, "has_modal_overlay",
                                 None) is True,
            },
            "state_hash": self.state_hash,
            "sources": [s.value for s in self.sources_used if isinstance(s, PerceptionSource)] if isinstance(self.sources_used, (list, tuple)) else [],
        }

    def _compute_hash(self) -> str:
        """Compute a stable hash for change detection.

        Length-prefixed canonical parts: separator characters
        inside a label can never forge another state's
        serialization, and geometry/flags are identity: a
        moved or disabled element is a changed state.
        """
        def _txt(value):
            return value if isinstance(value, str) else ""
        def _elems(value):
            return list(value)[:2000] if isinstance(
                value, (list, tuple)) else []
        def _bbox(elem):
            box = getattr(elem, "bbox", None)
            values = [getattr(box, name, None)
                      for name in ("x", "y", "width", "height")]
            return ",".join(
                str(v) if isinstance(v, int)
                and not isinstance(v, bool) else "?"
                for v in values)
        def _flag(elem, name):
            return "1" if getattr(elem, name, None) is True else "0"
        def _canon(parts):
            return "|".join(f"{len(part)}:{part}" for part in parts)
        components = [
            _txt(getattr(self.active_window, "title", ""))
            if self.active_window else "",
            _txt(getattr(self.active_window, "process_name", ""))
            if self.active_window else "",
            _txt(self.screenshot_hash),
            _txt(self.browser_url),
            _txt(self.browser_title),
            "1" if self.browser_connected is True else "0",
            _canon(sorted(
                _canon([_txt(getattr(e, "control_type", "")),
                        _txt(getattr(e, "text", "")),
                        _bbox(e), _flag(e, "enabled"),
                        _flag(e, "focused"),
                        _txt(getattr(e, "automation_id", "")),
                        _txt(getattr(e, "class_name", "")),
                        repr(getattr(e, "confidence", ""))])
                for e in _elems(self.ui_elements))),
            _canon(sorted(
                _canon([_txt(getattr(r, "text", "")), _bbox(r),
                        repr(getattr(r, "confidence", "")),
                        _txt(getattr(r, "language", ""))])
                for r in _elems(self.ocr_regions))),
            _canon(sorted(
                _canon([_txt(getattr(e, "tag", "")),
                        _txt(getattr(e, "text", "")),
                        _txt(getattr(e, "role", "")),
                        _txt(getattr(e, "selector", "")),
                        _canon(sorted(
                            f"{k}={v!r}"[:512] for k, v in
                            (getattr(e, "attributes", {}) or {}
                             ).items()
                            if isinstance(k, str))
                            if isinstance(
                                getattr(e, "attributes", None),
                                dict) else []),
                        _bbox(e), _flag(e, "clickable"),
                        _flag(e, "visible")])
                for e in _elems(self.browser_elements))),
            _canon(sorted(
                _canon([_bbox(r),
                        _txt(getattr(r, "pixel_hash", "")),
                        _txt(getattr(r, "description", ""))])
                for r in _elems(self.screen_regions)
                if True)),
            _canon([
                str(getattr(self.active_window, "pid", ""))
                if self.active_window else "",
                str(getattr(self.active_window, "handle", ""))
                if self.active_window else "",
                _txt(getattr(self.active_window,
                             "class_name", ""))
                if self.active_window else "",
                _flag(self.active_window, "is_foreground")
                if self.active_window else "0",
                _canon(sorted(
                    s.value for s in self.sources_used
                    if isinstance(s, PerceptionSource))
                    if isinstance(self.sources_used,
                                  (list, tuple)) else []),
                _canon([
                    _flag(self.derived, name) for name in (
                        "possible_login_screen",
                        "possible_error_dialog",
                        "possible_profile_selection",
                        "possible_consent_dialog",
                        "possible_loading",
                        "has_text_input_focused",
                        "has_modal_overlay")])
                if isinstance(self.derived, DerivedFacts)
                else "",
            ]),
            _canon([
                _txt(getattr(self.focused_element, "text", "")),
                _txt(getattr(self.focused_element,
                             "control_type", "")),
                _txt(getattr(self.focused_element,
                             "automation_id", "")),
                _bbox(self.focused_element)])
            if self.focused_element else "",
            ",".join(str(v) for v in self.cursor_position)
            if isinstance(self.cursor_position, (list, tuple))
            else "?",
        ]
        combined = _canon(components)
        return hashlib.sha256(
            combined.encode("utf-8", "replace")).hexdigest()[:16]


class WorldStateBuilder:
    """Constructs a WorldState from multiple perception sources.

    Usage:
        builder = WorldStateBuilder()
        builder.set_window_info(...)
        builder.add_ui_elements(...)
        builder.set_browser_state(...)
        builder.set_screenshot_hash(...)
        builder.add_ocr_regions(...)
        world_state = builder.build()
    """

    def __init__(self) -> None:
        self.sensor_errors: List[str] = []
        self._start_time = time.perf_counter()
        self._sources: List[PerceptionSource] = []
        self._active_window: Optional[WindowInfo] = None
        self._cursor_position: Tuple[int, int] = (0, 0)
        self._focused_element: Optional[UIElement] = None
        self._ui_elements: List[UIElement] = []
        self._screenshot_hash: str = ""
        self._ocr_regions: List[OCRRegion] = []
        self._screen_regions: List[ScreenRegion] = []
        self._browser_url: Optional[str] = None
        self._browser_title: Optional[str] = None
        self._browser_elements: List[BrowserElement] = []
        self._browser_connected: bool = False

    def set_window_info(self, window: WindowInfo) -> "WorldStateBuilder":
        """Set active window information."""
        self._active_window = window if isinstance(window, WindowInfo) else None
        if self._active_window is not None and \
                PerceptionSource.PROCESS not in self._sources:
            self._sources.append(PerceptionSource.PROCESS)
        return self

    def set_cursor_position(self, x: int, y: int) -> "WorldStateBuilder":
        """Set current cursor position."""
        if all(isinstance(v, int) and not isinstance(v, bool)
               and -10 ** 7 <= v <= 10 ** 7 for v in (x, y)):
            self._cursor_position = (x, y)
        else:
            note = "cursor position unknown: corrupt shape"
            if note not in self.sensor_errors and \
                    len(self.sensor_errors) < 32:
                self.sensor_errors.append(note)
        return self

    def set_focused_element(self, element: UIElement) -> "WorldStateBuilder":
        """Set the currently focused UI element."""
        self._focused_element = element if isinstance(element, UIElement) else None
        return self

    def _extend_capped(self, attr, elements, kind, cap, label):
        typed = _typed_list(elements, kind, cap + 1)
        raw_count = len(elements) if isinstance(
            elements, (list, tuple)) else 0
        if raw_count > cap or len(getattr(self, attr)) + len(typed) > cap:
            note = f"{label} truncated at {cap}"
            if note not in self.sensor_errors:
                self.sensor_errors.append(note)
        if isinstance(elements, (list, tuple)) and \
                len(typed) < min(raw_count, cap + 1):
            note = f"{label} partial: malformed rows dropped"
            if note not in self.sensor_errors:
                self.sensor_errors.append(note)
        getattr(self, attr).extend(typed)
        del getattr(self, attr)[cap:]

    def add_ui_elements(self, elements: List[UIElement]) -> "WorldStateBuilder":
        """Add UI elements from Windows UI Automation."""
        self._extend_capped("_ui_elements", elements, UIElement,
                            2000, "UI elements")
        if isinstance(elements, (list, tuple)) and \
                PerceptionSource.UIA not in self._sources:
            self._sources.append(PerceptionSource.UIA)
        return self

    def set_screenshot_hash(self, hash_value: str) -> "WorldStateBuilder":
        """Set the hash of the current screenshot."""
        from friday.perception.types import _bind_hash
        self._screenshot_hash = _bind_hash(hash_value)
        if self._screenshot_hash and \
                PerceptionSource.SCREEN not in self._sources:
            self._sources.append(PerceptionSource.SCREEN)
        return self

    def add_ocr_regions(self, regions: List[OCRRegion]) -> "WorldStateBuilder":
        """Add OCR-detected text regions."""
        self._extend_capped("_ocr_regions", regions, OCRRegion,
                            2000, "OCR regions")
        if isinstance(regions, (list, tuple)) and \
                PerceptionSource.OCR not in self._sources:
            self._sources.append(PerceptionSource.OCR)
        return self

    def add_screen_regions(self, regions: List[ScreenRegion]) -> "WorldStateBuilder":
        """Add screen regions of interest."""
        self._extend_capped("_screen_regions", regions,
                            ScreenRegion, 512, "screen regions")
        return self

    def set_browser_state(
        self,
        url: Optional[str],
        title: Optional[str],
        elements: List[BrowserElement],
        connected: bool = True,
    ) -> "WorldStateBuilder":
        """Set browser perception state."""
        self._browser_url = url if isinstance(url, str) else None
        self._browser_title = title if isinstance(title, str) else None
        if isinstance(elements, (list, tuple)) and len(elements) > 2000:
            note = "browser elements truncated at 2000"
            if note not in self.sensor_errors:
                self.sensor_errors.append(note)
        self._browser_elements = _typed_list(elements, BrowserElement, 2000)
        # Dropped malformed rows / corrupt url-title shapes are
        # partial perception, never silently complete (same
        # honesty as _extend_capped for the other sources).
        malformed = (
            (url is not None and not isinstance(url, str))
            or (title is not None and not isinstance(title, str))
            or not isinstance(elements, (list, tuple))
            or len(self._browser_elements) < min(
                len(elements) if isinstance(
                    elements, (list, tuple)) else 0, 2000))
        if malformed:
            note = "browser state partial: malformed rows dropped"
            if note not in self.sensor_errors:
                self.sensor_errors.append(note)
        self._browser_connected = connected is True
        if (self._browser_connected or self._browser_elements) \
                and PerceptionSource.BROWSER not in self._sources:
            self._sources.append(PerceptionSource.BROWSER)
        return self

    def build(self) -> WorldState:
        """Build the final WorldState with derived facts computed."""
        build_duration = (time.perf_counter() - self._start_time) * 1000

        state = WorldState(
            timestamp=time.time(),
            build_duration_ms=build_duration,
            sources_used=list(self._sources),
            active_window=self._active_window,
            cursor_position=self._cursor_position,
            focused_element=self._focused_element,
            ui_elements=self._ui_elements,
            screenshot_hash=self._screenshot_hash,
            ocr_regions=self._ocr_regions,
            screen_regions=self._screen_regions,
            browser_url=self._browser_url,
            browser_title=self._browser_title,
            browser_elements=self._browser_elements,
            browser_connected=self._browser_connected,
        )

        # Compute derived facts
        state.derived = self._compute_derived_facts(state)
        if self.sensor_errors:
            state.sensor_errors = list(  # type: ignore[attr-defined]
                self.sensor_errors[:32])

        return state

    @staticmethod
    def _has_modal_overlay(state: WorldState) -> bool:
        """Real modal evidence from element identity, not text.

        Browser: visible dialog/alertdialog role, <dialog>
        tag, or aria-modal=true.  Desktop: UIA Window/Dialog
        control with a dialog class (#32770 is the Win32
        dialog class) or dialog/modal class name.  An article
        mentioning "modal" is content, never an overlay.
        Hidden/disabled elements do not count.
        """
        for elem in state.browser_elements[:2000]:
            if getattr(elem, "visible", None) is not True \
                    or _aria_hidden(elem):
                continue
            role = str(getattr(elem, "role", "") or "").strip().lower()
            tag = str(getattr(elem, "tag", "") or "").strip().lower()
            attrs = getattr(elem, "attributes", None)
            aria_modal = ""
            if isinstance(attrs, dict):
                for key, value in attrs.items():
                    if isinstance(key, str) and key.strip().lower() \
                            .replace("_", "-") == "aria-modal":
                        aria_modal = str(value).strip().lower()
            if role in ("dialog", "alertdialog") or tag == "dialog" \
                    or aria_modal == "true":
                return True
        for elem in state.ui_elements[:2000]:
            if getattr(elem, "enabled", None) is not True:
                continue
            from friday.perception.types import _canonical_kind
            kind = _canonical_kind(
                getattr(elem, "control_type", ""))
            cls = str(getattr(elem, "class_name", "") or "") \
                .strip().lower()
            if cls == "#32770":
                return True
            if kind in ("dialog", "modal") or (
                    kind == "window" and any(
                        token in cls for token in (
                            "dialog", "modal", "popup"))):
                return True
        return False

    def _compute_derived_facts(self, state: WorldState) -> DerivedFacts:
        """Analyze raw perception to derive high-level facts."""
        all_text_lower = state.all_text.lower()

        login_keywords = {"login", "sign in", "password", "username", "log in"}
        error_keywords = {"error", "failed", "unable", "cannot", "problem", "retry", "exception"}
        profile_keywords = {"profile", "choose account", "select account", "which profile"}
        consent_keywords = {"accept", "consent", "agree", "cookies", "privacy policy", "terms"}
        loading_keywords = {"loading", "please wait", "spinner", "processing"}

        from friday.perception.types import _canonical_kind
        has_text_input = any(
            _canonical_kind(getattr(elem, "control_type", ""))
            in ("edit", "textbox", "input", "textarea")
            and getattr(elem, "focused", None) is True
            and getattr(elem, "enabled", None) is True
            for elem in state.ui_elements
            if isinstance(elem, UIElement)
        )

        import re as _re

        def _has(keywords):
            # Whole-word/phrase evidence: "acceptable" is not
            # consent, "errorless" is not an error dialog.
            # Negated mentions ("no error", "not loading",
            # "error-free") are evidence of absence.
            for kw in keywords:
                for match in _re.finditer(
                        r"(?<![a-z0-9])" + _re.escape(kw)
                        + r"(?![a-z0-9])", all_text_lower):
                    after = all_text_lower[
                        match.end():match.end() + 6]
                    if after.startswith("-free") or \
                            after.startswith(" free"):
                        continue
                    before = all_text_lower[
                        max(0, match.start() - 32):match.start()]
                    if _re.search(
                            r"\b(not|no|never|without|isn't|isnt)"
                            r"\b[^.]{0,24}$", before):
                        continue
                    return True
            return False

        return DerivedFacts(
            possible_login_screen=_has(login_keywords),
            possible_error_dialog=_has(error_keywords),
            possible_profile_selection=_has(profile_keywords),
            possible_consent_dialog=_has(consent_keywords),
            possible_loading=_has(loading_keywords),
            has_text_input_focused=has_text_input,
            has_modal_overlay=self._has_modal_overlay(state),
        )
