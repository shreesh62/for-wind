"""VisionAdapter — Coordinate-based fallback using OCR/pixel bounding boxes.

This is the LAST-RESORT adapter. It only activates when Browser, DesktopUIA,
and DesktopActions adapters all cannot handle the target. It resolves targets
via OCR text regions or raw coordinates and executes actions through pyautogui.

Priority: 30 (lowest among all adapters)
Sources: PerceptionSource.OCR (text match), PerceptionSource.SCREEN (coordinates)
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from typing import List, Optional

from friday._lazy_pyautogui import pyautogui
from friday.human.pointer_layout import (
    pyautogui_pointer_return)  # lazy: headless-safe

from friday.actions.result import ActionEvidence, ActionResult
from friday.actions.target import Target
from friday.perception.priority import ResolvedElement
from friday.perception.types import OCRRegion, PerceptionSource
from friday.perception.world_state import WorldState
from friday.exc_note import exc_note
from friday.actions.adapters._validate import (
    bounded_items, geometry_invalid, invalid, safe_text, target_text, valid_coordinates,
    valid_index, valid_key, valid_keys, valid_point,
    valid_scroll, valid_typed_text)


class VisionAdapter:
    """Coordinate-based fallback adapter using OCR regions and raw coordinates.

    Resolution strategy:
      1. Search world_state.ocr_regions for a case-insensitive text match
      2. If not found but target has explicit coordinates, use those
      3. Otherwise, cannot handle

    All pyautogui calls are dispatched via asyncio.to_thread to avoid
    blocking the event loop.
    """

    @property
    def name(self) -> str:
        return "vision"

    @property
    def priority(self) -> int:
        return 30

    # ------------------------------------------------------------------
    # Resolution
    # ------------------------------------------------------------------

    @staticmethod
    def _text_matches(text: str, region_text) -> bool:
        """Exact or word-boundary OCR identity.

        A bare substring match resolves "Play" to the
        "Playlists" region and clicks the wrong element;
        "Play" inside "Play now" is the same control label.
        """
        if not isinstance(region_text, str):
            return False
        # OCR labels carry zero-width/format chars and odd
        # spacing (NBSP, runs of spaces); identity must see
        # through them or the named control is missed.
        def norm(s):
            s = "".join(c for c in s
                        if unicodedata.category(c) != "Cf")
            return " ".join(s.split()).lower()
        needle = norm(text)
        hay = norm(region_text)
        if not needle or not hay:
            return False
        if needle == hay:
            return True
        return re.search(
            r"(?<!\w)" + re.escape(needle) + r"(?!\w)",
            hay) is not None

    def can_handle(self, target: Target, world_state: WorldState) -> bool:
        # Capability must agree with resolution: a text match
        # on a zero/corrupt-geometry region resolves to None,
        # so claiming it here steals the target from adapters
        # that could actually act and then fails.
        return self.resolve_element(target, world_state) is not None

    def resolve_element(
        self, target: Target, world_state: WorldState
    ) -> Optional[ResolvedElement]:
        """Resolve target to a ResolvedElement from OCR or raw coordinates."""
        text = target_text(target, "text")
        if text:
            matches = []
            for region in bounded_items(
                    getattr(world_state, "ocr_regions", [])):
                if self._text_matches(
                        text, getattr(region, "text", "")):
                    matches.append(region)
            if matches:
                exact = [r for r in matches
                         if isinstance(getattr(r, "text", None), str)
                         and self._text_matches(text, r.text)
                         and " ".join(
                             "".join(c for c in r.text
                                     if unicodedata.category(c)
                                     != "Cf").split()).lower()
                         == " ".join(
                             "".join(c for c in text
                                     if unicodedata.category(c)
                                     != "Cf").split()).lower()]
                if exact:
                    matches = exact
                index = valid_index(
                    getattr(target, "index", None), len(matches))
                if index is None:
                    return None
                region = matches[index]
                bb = getattr(region, "bbox", None)
                bbox = (getattr(bb, "x", None),
                        getattr(bb, "y", None),
                        getattr(bb, "width", None),
                        getattr(bb, "height", None)) if bb else None
                if valid_point(bbox) is None:
                    return None
                conf = getattr(region, "confidence", 0.0)
                conf = float(conf) if isinstance(conf, (int, float)) \
                    and not isinstance(conf, bool) \
                    and abs(conf) <= 1 else 0.0
                return ResolvedElement(
                    text=(region.text[:500]
                          if isinstance(region.text, str) else ""),
                    source=PerceptionSource.OCR,
                    priority=30, confidence=max(0.0, min(1.0, conf)),
                    clickable=False, bbox=bbox, raw_element=region)

        if text:
            return None
        # Explicit coordinates only for an unnamed target.
        coords = valid_coordinates(
            getattr(target, "coordinates", None))
        if coords is not None:
            x, y = coords
            return ResolvedElement(
                text=f"({x}, {y})",
                source=PerceptionSource.SCREEN,
                priority=10,
                confidence=1.0,
                clickable=False,
                bbox=(x, y, 1, 1),
                raw_element=None,
            )

        return None

    # ------------------------------------------------------------------
    # Helper
    # ------------------------------------------------------------------

    def _get_click_point(self, element: ResolvedElement) -> tuple[int, int]:
        raw = getattr(element, "raw_element", None)
        if isinstance(raw, OCRRegion):
            bb = raw.bbox
            pt = valid_point((bb.x, bb.y, bb.width, bb.height))
        else:
            pt = valid_point(getattr(element, "bbox", None))
        if pt is None:
            raise ValueError("Element has no measured positional information")
        return pt

    # ------------------------------------------------------------------
    # Async action methods
    # ------------------------------------------------------------------

    async def click(self, element: ResolvedElement) -> ActionResult:
        """Execute a single click at the resolved element's center."""
        try:
            x, y = self._get_click_point(element)
        except Exception:
            return geometry_invalid("click", safe_text(element))
        try:
            # Real pointer returns to the user after
            # this foreground action (even on failure).
            with pyautogui_pointer_return(
                    pyautogui) as _guard:
                _guard.expect((x, y))
                await asyncio.to_thread(pyautogui.click, x, y)
            return ActionResult.success(
                action="click",
                target=safe_text(element),
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="click",
                target=safe_text(element),
                error=exc_note(exc),
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def double_click(self, element: ResolvedElement) -> ActionResult:
        """Execute a double click at the resolved element's center."""
        try:
            x, y = self._get_click_point(element)
        except Exception:
            return geometry_invalid("double_click",
                                    safe_text(element))
        try:
            # Real pointer returns to the user after
            # this foreground action (even on failure).
            with pyautogui_pointer_return(
                    pyautogui) as _guard:
                _guard.expect((x, y))
                await asyncio.to_thread(pyautogui.doubleClick, x, y)
            return ActionResult.success(
                action="double_click",
                target=safe_text(element),
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="double_click",
                target=safe_text(element),
                error=exc_note(exc),
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def right_click(self, element: ResolvedElement) -> ActionResult:
        """Execute a right click at the resolved element's center."""
        try:
            x, y = self._get_click_point(element)
        except Exception:
            return geometry_invalid("right_click",
                                    safe_text(element))
        try:
            # Real pointer returns to the user after
            # this foreground action (even on failure).
            with pyautogui_pointer_return(
                    pyautogui) as _guard:
                _guard.expect((x, y))
                await asyncio.to_thread(pyautogui.rightClick, x, y)
            return ActionResult.success(
                action="right_click",
                target=safe_text(element),
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="right_click",
                target=safe_text(element),
                error=exc_note(exc),
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def type_text(
        self, text: str, element: Optional[ResolvedElement] = None
    ) -> ActionResult:
        if not valid_typed_text(text, ascii_only=True):
            return invalid("type_text", "focused element", "text")
        if element is not None:
            # A named element must be focused first: typing
            # into whatever happens to be focused can put the
            # text (or a secret) in the wrong field/window.
            try:
                x, y = self._get_click_point(element)
            except (ValueError, AttributeError, TypeError):
                return geometry_invalid(
                    "type_text", safe_text(element))
            try:
                with pyautogui_pointer_return(
                        pyautogui) as _guard:
                    _guard.expect((x, y))
                    await asyncio.to_thread(pyautogui.click, x, y)
            except Exception as exc:
                return ActionResult.failed(
                    action="type_text",
                    target=safe_text(element),
                    error=exc_note(exc),
                    error_category="adapter_failed",
                    repair_hints=["re_observe", "click_target_first"],
                    metadata={"landed_unknown": True,
                              "do_not_retry": True},
                )
        try:
            await asyncio.to_thread(pyautogui.write, text)
            return ActionResult.success(
                action="type_text",
                target="focused element",
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="type_text",
                target="focused element",
                error=exc_note(exc),
                error_category="adapter_failed",
                repair_hints=["re_observe", "click_target_first"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def press_key(self, key: str) -> ActionResult:
        key = valid_key(key)
        if key is None:
            return invalid("press_key", "", "key")
        try:
            await asyncio.to_thread(pyautogui.press, key)
            return ActionResult.success(
                action="press_key",
                target=key,
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="press_key",
                target=key,
                error=exc_note(exc),
                error_category="adapter_failed",
                repair_hints=["re_observe"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def press_hotkey(self, keys: List[str]) -> ActionResult:
        keys = valid_keys(keys)
        if keys is None:
            return invalid("press_hotkey", "", "keys")
        try:
            await asyncio.to_thread(pyautogui.hotkey, *keys)
            return ActionResult.success(
                action="press_hotkey",
                target="+".join(keys),
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="press_hotkey",
                target="+".join(keys),
                error=exc_note(exc),
                error_category="adapter_failed",
                repair_hints=["re_observe"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def scroll(
        self,
        direction: str,
        amount: int,
        element: Optional[ResolvedElement] = None,
    ) -> ActionResult:
        spec = valid_scroll(direction, amount)
        if spec is None or spec[0] in ("left", "right", "l", "r"):
            return invalid("scroll", f"{direction} {amount}", "scroll")
        direction, amount = spec
        point = None
        if element is not None:
            try:
                point = self._get_click_point(element)
            except Exception:
                # Pre-dispatch: nothing sent, so no
                # landed-unknown/do-not-retry claim.
                return geometry_invalid(
                    "scroll", f"{direction} {amount}")
        try:
            scroll_amount = amount if direction in ("up", "u") else -amount

            if point is not None:
                x, y = point
                # Real pointer returns to the user after
                # this foreground action (even on failure).
                with pyautogui_pointer_return(
                        pyautogui) as _guard:
                    _guard.expect((x, y))
                    await asyncio.to_thread(pyautogui.scroll, scroll_amount, x, y)
            else:
                await asyncio.to_thread(pyautogui.scroll, scroll_amount)

            return ActionResult.success(
                action="scroll",
                target=f"{direction} {amount}",
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="scroll",
                target=f"{direction} {amount}",
                error=exc_note(exc),
                error_category="adapter_failed",
                repair_hints=["re_observe"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def drag(
        self, source: ResolvedElement, dest: ResolvedElement
    ) -> ActionResult:
        """Drag from source element to destination element via coordinates."""
        try:
            sx, sy = self._get_click_point(source)
            dx, dy = self._get_click_point(dest)
        except Exception:
            return geometry_invalid(
                "drag",
                f"{safe_text(source)} -> {safe_text(dest)}")
        try:
            # Real pointer returns to the user after
            # this foreground action (even on failure).
            with pyautogui_pointer_return(
                    pyautogui) as _guard:
                _guard.expect((dx, dy))
                await asyncio.to_thread(pyautogui.moveTo, sx, sy)
                await asyncio.to_thread(pyautogui.drag, dx - sx, dy - sy, duration=0.5)
            return ActionResult.success(
                action="drag",
                target=f"{safe_text(source)} -> {safe_text(dest)}",
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="drag",
                target=f"{safe_text(source)} -> {safe_text(dest)}",
                error=exc_note(exc),
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def focus_window(self, target: Target) -> ActionResult:
        """Vision adapter cannot switch windows semantically — always fails."""
        return ActionResult.failed(
            action="focus_window",
            target=target_text(target, "text")
            or target_text(target, "window_title"),
            error="Vision adapter cannot switch windows semantically",
            error_category="adapter_failed",
            repair_hints=["try_alternative_adapter", "use_desktop_adapter"],
        )
