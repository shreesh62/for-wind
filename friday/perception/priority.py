"""Perception priority — semantic-first element resolution.

Enforces the core principle: prefer semantic information over visual.

Priority order (highest to lowest):
1. Browser DOM (Playwright/DevTools)
2. Windows UI Automation (UIA)
3. OCR (text extraction/verification)
4. Vision Models (page type, app ID, anomalies)
5. Raw pixel analysis

The planner reasons on WorldState. This module decides WHICH perception
source to trust when multiple sources report the same region/element.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import IntEnum
from typing import List, Optional, Union

from friday.perception.types import (
    BrowserElement,
    OCRRegion,
    PerceptionSource,
    UIElement,
)
from friday.perception.world_state import WorldState


class SourcePriority(IntEnum):
    """Numeric priority for perception sources (higher = more trusted)."""

    BROWSER_DOM = 100
    UIA = 80
    OCR = 50
    VISION = 30
    PIXEL = 10
    UNKNOWN = 0


# Map perception sources to priority
_SOURCE_PRIORITY = {
    PerceptionSource.BROWSER: SourcePriority.BROWSER_DOM,
    PerceptionSource.UIA: SourcePriority.UIA,
    PerceptionSource.OCR: SourcePriority.OCR,
    PerceptionSource.VISION: SourcePriority.VISION,
    PerceptionSource.SCREEN: SourcePriority.PIXEL,
    PerceptionSource.PROCESS: SourcePriority.UIA,  # window info is semantic
}


@dataclass
class ResolvedElement:
    """An element resolved from the highest-priority available source."""

    text: str
    source: PerceptionSource
    priority: int
    confidence: float
    clickable: bool = False
    bbox: Optional[tuple] = None
    raw_element: Union[UIElement, BrowserElement, OCRRegion, None] = None

    def __post_init__(self) -> None:
        if isinstance(self.confidence, bool) or not isinstance(
                self.confidence, (int, float)) or (
                isinstance(self.confidence, int)
                and not (0 <= self.confidence <= 1)):
            self.confidence = 0.0
        else:
            value = float(self.confidence)
            self.confidence = (value if math.isfinite(value)
                               and 0.0 <= value <= 1.0 else 0.0)
        self.clickable = self.clickable is True
        # Non-string text is unknown, never its repr;
        # credential shapes in a label are withheld.
        from friday.perception.types import _redact_label
        self.text = _redact_label(self.text, 4000)
        if not isinstance(self.source, PerceptionSource):
            self.source = PerceptionSource.SCREEN
        self.priority = self.priority if isinstance(
            self.priority, int) and not isinstance(
            self.priority, bool) and 0 <= self.priority <= 100 else 0
        if not (isinstance(self.bbox, (list, tuple))
                and len(self.bbox) == 4 and all(
                    isinstance(v, int) and not isinstance(v, bool)
                    and -10 ** 7 <= v <= 10 ** 7
                    for v in self.bbox)
                and self.bbox[2] > 0 and self.bbox[3] > 0):
            self.bbox = None
        else:
            self.bbox = tuple(self.bbox)

    @property
    def is_semantic(self) -> bool:
        """Whether this came from a semantic source (DOM or UIA)."""
        return self.source in (PerceptionSource.BROWSER, PerceptionSource.UIA)


class PerceptionResolver:
    """Resolves elements using semantic-first priority.

    When asked to find an element, searches sources in priority order
    and returns the highest-priority match. This ensures FRIDAY uses
    DOM/UIA before falling back to OCR/Vision.

    Usage:
        resolver = PerceptionResolver()

        # Find a clickable element by text — prefers DOM, then UIA, then OCR
        element = resolver.find_element(world_state, "Submit")
        if element and element.is_semantic:
            # High confidence — came from DOM or UIA
            click_at(element.bbox)
    """

    def find_element(
        self,
        world_state: WorldState,
        text: str,
        *,
        clickable_only: bool = False,
        prefer_browser: Optional[bool] = None,
    ) -> Optional[ResolvedElement]:
        """Find the best element matching text, semantic-first.

        Args:
            world_state: Current perception snapshot
            text: Text to match
            clickable_only: Only return clickable elements
            prefer_browser: Force browser-first (auto-detected if None)

        Returns:
            ResolvedElement from highest-priority source, or None
        """
        if not isinstance(text, str) or not text.strip() \
                or not isinstance(world_state, WorldState):
            return None
        # Strict flag: "false"/1 is corrupt, never clickable-only.
        clickable_only = clickable_only is True
        candidates: List[ResolvedElement] = []
        # prefer_browser=False means UIA first; True/None keep
        # the semantic browser-first default.  A corrupt flag
        # is not a preference either way.
        browser_first = prefer_browser is not False

        def _browser_candidate():
            browser_elem = world_state.find_browser_element(
                text, clickable_only=clickable_only)
            if browser_elem and browser_elem.visible is True:
                candidates.append(ResolvedElement(
                    text=browser_elem.text,
                    source=PerceptionSource.BROWSER,
                    priority=int(SourcePriority.BROWSER_DOM)
                    if browser_first else int(SourcePriority.UIA) - 1,
                    # No geometry is weaker evidence than a
                    # measured rect, never near-certain.
                    confidence=0.95 if self._bbox_tuple(
                        browser_elem.bbox) else 0.5,
                    clickable=browser_elem.clickable,
                    bbox=self._bbox_tuple(browser_elem.bbox),
                    raw_element=browser_elem))

        def _uia_candidate():
            ui_elem = world_state.find_ui_element(text)
            if ui_elem and ui_elem.enabled is True and (
                    not clickable_only
                    or self._is_clickable_control(ui_elem)):
                candidates.append(ResolvedElement(
                    text=ui_elem.text,
                    source=PerceptionSource.UIA,
                    priority=int(SourcePriority.UIA)
                    if browser_first
                    else int(SourcePriority.BROWSER_DOM),
                    confidence=ui_elem.confidence,
                    clickable=self._is_clickable_control(ui_elem),
                    bbox=self._bbox_tuple(ui_elem.bbox),
                    raw_element=ui_elem))

        if browser_first:
            _browser_candidate()
            _uia_candidate()
        else:
            _uia_candidate()
            _browser_candidate()

        # 3. OCR (text extraction — lower priority, not clickable-reliable)
        if not clickable_only:
            ocr_region = world_state.find_ocr_text(text)
            if ocr_region:
                candidates.append(ResolvedElement(
                    text=ocr_region.text,
                    source=PerceptionSource.OCR,
                    priority=int(SourcePriority.OCR),
                    confidence=ocr_region.confidence,
                    clickable=False,  # OCR can't confirm clickability
                    bbox=self._bbox_tuple(ocr_region.bbox),
                    raw_element=ocr_region,
                ))

        if not candidates:
            return None

        # Return highest priority, breaking ties by confidence
        candidates.sort(key=lambda c: (c.priority, c.confidence), reverse=True)
        return candidates[0]

    def read_text(self, world_state: WorldState, region_hint: str = "") -> str:
        """Read text using semantic-first priority.

        For reading content, prefer DOM/UIA text, fall back to OCR.

        Args:
            world_state: Current perception snapshot
            region_hint: Optional text to locate the region

        Returns:
            Best available text
        """
        if not isinstance(world_state, WorldState):
            return ""
        # Browser DOM text first
        if world_state.browser_elements:
            dom_text = " ".join(
                e.text for e in list(world_state.browser_elements)[:2000]
                if isinstance(getattr(e, "text", None), str) and e.text
                and getattr(e, "visible", None) is True
            ) if isinstance(world_state.browser_elements,
                            (list, tuple)) else ""
            if dom_text.strip():
                from friday.perception.types import _redact_label
                return _redact_label(dom_text, 50000)

        # UIA element text
        if world_state.ui_elements:
            uia_text = " ".join(
                e.text for e in list(world_state.ui_elements)[:2000]
                if isinstance(getattr(e, "text", None), str) and e.text
                and getattr(e, "enabled", None) is True
            ) if isinstance(world_state.ui_elements,
                            (list, tuple)) else ""
            if uia_text.strip():
                from friday.perception.types import _redact_label
                return _redact_label(uia_text, 50000)

        # OCR fallback
        if isinstance(world_state.ocr_regions, (list, tuple)) \
                and world_state.ocr_regions:
            from friday.perception.types import _redact_label
            return _redact_label(" ".join(
                r.text for r in list(world_state.ocr_regions)[:2000]
                if isinstance(getattr(r, "text", None), str)
                and r.text), 50000)

        return ""

    def determine_page_type(self, world_state: WorldState) -> str:
        """Determine page/screen type using derived facts (semantic) first.

        Vision would supplement this, but we use derived facts from
        DOM/UIA keywords first.
        """
        if not isinstance(world_state, WorldState):
            return "unknown"
        d = world_state.derived
        if getattr(d, "possible_login_screen", None) is True:
            return "login"
        if getattr(d, "possible_error_dialog", None) is True:
            return "error"
        if getattr(d, "possible_consent_dialog", None) is True:
            return "consent"
        if getattr(d, "possible_profile_selection", None) is True:
            return "profile_selection"
        if getattr(d, "possible_loading", None) is True:
            return "loading"
        if world_state.browser_open:
            return "browser_page"
        from friday.perception.types import WindowInfo
        if isinstance(world_state.active_window, WindowInfo):
            return "desktop_app"
        return "unknown"

    def get_perception_quality(self, world_state: WorldState) -> dict:
        """Report the quality/source distribution of current perception.

        Helps the planner know how much to trust the WorldState.
        """
        if not isinstance(world_state, WorldState):
            return {"has_browser_dom": False, "has_uia": False,
                    "has_ocr": False, "best_source": "UNKNOWN",
                    "semantic_coverage": 0.0, "sources_used": []}
        def _count(value):
            return len(value) if isinstance(
                value, (list, tuple)) else 0
        return {
            "has_browser_dom": _count(world_state.browser_elements) > 0,
            "has_uia": _count(world_state.ui_elements) > 0,
            "has_ocr": _count(world_state.ocr_regions) > 0,
            "best_source": self._best_available_source(world_state).name,
            "semantic_coverage": self._semantic_coverage(world_state),
            "sources_used": [s.value for s in world_state.sources_used
                             if isinstance(s, PerceptionSource)]
            if isinstance(world_state.sources_used, (list, tuple))
            else [],
        }

    def _best_available_source(self, world_state: WorldState) -> SourcePriority:
        """Determine the highest-priority source with data."""
        if not isinstance(world_state, WorldState):
            return SourcePriority.UNKNOWN
        def _has(value):
            return isinstance(value, (list, tuple)) and len(value) > 0
        if _has(world_state.browser_elements):
            return SourcePriority.BROWSER_DOM
        if _has(world_state.ui_elements):
            return SourcePriority.UIA
        if _has(world_state.ocr_regions):
            return SourcePriority.OCR
        if isinstance(world_state.screenshot_hash, str) \
                and world_state.screenshot_hash:
            return SourcePriority.PIXEL
        return SourcePriority.UNKNOWN

    def _semantic_coverage(self, world_state: WorldState) -> float:
        """Fraction of perception that is semantic (DOM/UIA) vs visual.

        1.0 = fully semantic, 0.0 = only pixels.
        """
        if not isinstance(world_state, WorldState):
            return 0.0
        def _count(value):
            return len(value) if isinstance(
                value, (list, tuple)) else 0
        semantic = _count(world_state.browser_elements) \
            + _count(world_state.ui_elements)
        visual = _count(world_state.ocr_regions)
        total = semantic + visual
        if total == 0:
            return 0.0
        return semantic / total

    def _is_clickable_control(self, elem: UIElement) -> bool:
        """Determine if a UIA control type is clickable."""
        clickable_types = {
            "button", "hyperlink", "link", "menuitem", "tabitem",
            "listitem", "checkbox", "radiobutton", "splitbutton",
        }
        from friday.perception.types import _canonical_kind
        return _canonical_kind(
            getattr(elem, "control_type", "")) in clickable_types

    def _bbox_tuple(self, bbox) -> Optional[tuple]:
        """Convert a BoundingBox to a tuple, or None."""
        values = [getattr(bbox, name, None)
                  for name in ("x", "y", "width", "height")]
        if any(isinstance(v, bool) or not isinstance(v, int)
               or not (-10 ** 7 <= v <= 10 ** 7) for v in values) \
                or values[2] <= 0 or values[3] <= 0:
            return None
        return tuple(values)
