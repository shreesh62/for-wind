"""DesktopActionsAdapter — OS-level desktop control via pyautogui.

This adapter sits between DesktopAdapter (UIA, priority 80) and
VisionAdapter (OCR/pixel, priority 30). It handles cases where UIA
elements aren't available but we still need desktop control:

- Browser dialogs (file pickers, permission prompts)
- OS-level hotkeys (Ctrl+S, Alt+Tab, etc.)
- Explicit coordinate-based clicks
- Window management

Priority: 60
"""

from __future__ import annotations

import asyncio
from typing import List, Optional

from friday._lazy_pyautogui import pyautogui
from friday.human.pointer_layout import (
    pyautogui_pointer_return)  # lazy: headless-safe

from friday.actions.result import ActionEvidence, ActionResult
from friday.actions.target import Target
from friday.perception.priority import ResolvedElement
from friday.perception.types import PerceptionSource
from friday.perception.world_state import WorldState
from friday.exc_note import exc_note
from friday.actions.adapters._validate import (
    bounded_items, geometry_invalid, invalid, safe_text, inventory_truncated, target_text,
    valid_coordinates, valid_key, valid_keys, valid_point,
    valid_scroll, valid_typed_text)


def _semantic_hint(target) -> bool:
    try:
        return getattr(target, "has_semantic_hint", False) is True
    except Exception:  # noqa: BLE001 - unreadable is unknown
        return True  # fail closed: not an OS-level generic


def _title_matches(window, title) -> bool:
    """The returned window must still be the named window:
    a stale/changed title is a different window, however the
    inventory query matched it a moment ago."""
    actual = getattr(window, "title", None)
    return isinstance(actual, str) and isinstance(title, str) \
        and bool(title.strip()) \
        and title.strip().lower() in actual.strip().lower()


class DesktopActionsAdapter:
    """OS-level desktop interaction adapter.

    Handles keystrokes, pointer moves, and window management when
    UIA elements are not available. Uses pyautogui directly with
    explicit coordinates or OS-level hotkey dispatch.
    """

    @property
    def name(self) -> str:
        return "desktop_actions"

    @property
    def priority(self) -> int:
        return 60

    def can_handle(self, target: Target, world_state: WorldState) -> bool:
        """Return True when target has window_title, coordinates, or is OS-level.

        OS-level actions include hotkeys without a specific element target
        (e.g. Ctrl+S, Alt+Tab) — detected when target has no semantic hint
        and no coordinates but has a window_title, or when target only has
        coordinates.
        """
        if valid_coordinates(
                getattr(target, "coordinates", None)) is not None:
            return True
        if target_text(target, "window_title"):
            return True

        # OS-level action: target has no semantic hint (text/role/selector/automation_id)
        # This means it's likely a hotkey or generic desktop action
        if not _semantic_hint(target):
            return True

        return False

    def resolve_element(
        self, target: Target, world_state: WorldState
    ) -> Optional[ResolvedElement]:
        """Resolve target to a ResolvedElement for desktop actions.

        - If target has coordinates, create element at those coordinates.
        - If target has window_title, find the window and create element.
        - Otherwise return None.
        """
        coords = valid_coordinates(
            getattr(target, "coordinates", None))
        if coords is not None:
            x, y = coords
            return ResolvedElement(
                text=target_text(target, "text") or f"({x}, {y})",
                source=PerceptionSource.UIA,
                priority=60,
                confidence=1.0,
                clickable=True,
                bbox=(x, y, 1, 1),
                raw_element=None,
            )

        title = target_text(target, "window_title")
        if title:
            # Check if we can find the window in world state
            if (
                getattr(world_state, "active_window", None)
                and isinstance(getattr(
                    world_state.active_window, "title", None), str)
                and title.lower()
                in world_state.active_window.title.lower()
            ):
                return ResolvedElement(
                    text=world_state.active_window.title[:500],
                    source=PerceptionSource.UIA,
                    priority=60,
                    confidence=0.9,
                    clickable=False,
                    bbox=None,
                    raw_element=None,
                )

            # Try to find via pyautogui (window may not be in world_state)
            try:
                windows = bounded_items(
                    pyautogui.getWindowsWithTitle(title), 1000)
                if len(windows) > 1:
                    exact = [w for w in windows
                             if isinstance(
                                 getattr(w, "title", None), str)
                             and w.title.strip().lower()
                             == title.strip().lower()]
                    windows = exact if len(exact) == 1 else []
                if len(windows) == 1 and not _title_matches(
                        windows[0], title):
                    windows = []
                if windows:
                    win = windows[0]
                    return ResolvedElement(
                        text=(win.title[:500]
                              if isinstance(win.title, str)
                              else title),
                        source=PerceptionSource.UIA,
                        priority=60,
                        confidence=0.8,
                        clickable=False,
                        bbox=(win.left, win.top, win.width, win.height)
                        if valid_point((getattr(win, "left", None),
                                        getattr(win, "top", None),
                                        getattr(win, "width", None),
                                        getattr(win, "height", None)))
                        else None,
                        raw_element=None,
                    )
            except Exception as exc:
                self.last_resolve_error = type(exc).__name__

            if _semantic_hint(target):
                # A semantic target may still resolve via a
                # later adapter; a placeholder must not block it.
                return None
            # Placeholder for window operations only: not
            # observed to exist, confidence 0, never a resolved
            # element claim.
            return ResolvedElement(
                text=title, source=PerceptionSource.UIA,
                priority=60, confidence=0.0, clickable=False,
                bbox=None, raw_element=None)

        # OS-level action (no semantic hint, no coordinates, no window_title)
        # Return a generic element so hotkeys/keyboard can proceed
        if not _semantic_hint(target):
            return ResolvedElement(
                text=target_text(target, "text") or "os_action",
                source=PerceptionSource.UIA,
                priority=60,
                confidence=0.7,
                clickable=False,
                bbox=None,
                raw_element=None,
            )

        return None

    # ------------------------------------------------------------------
    # Pointer actions
    # ------------------------------------------------------------------

    async def click(self, element: ResolvedElement) -> ActionResult:
        """Execute a single click at resolved coordinates."""
        try:
            x, y = self._get_coordinates(element)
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
                error=exc_note(exc),
                target=safe_text(element),
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target", "check_coordinates"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def double_click(self, element: ResolvedElement) -> ActionResult:
        """Execute a double click at resolved coordinates."""
        try:
            x, y = self._get_coordinates(element)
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
                error=exc_note(exc),
                target=safe_text(element),
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target", "check_coordinates"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def right_click(self, element: ResolvedElement) -> ActionResult:
        """Execute a right click at resolved coordinates."""
        try:
            x, y = self._get_coordinates(element)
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
                error=exc_note(exc),
                target=safe_text(element),
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target", "check_coordinates"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    # ------------------------------------------------------------------
    # Keyboard actions
    # ------------------------------------------------------------------

    async def type_text(
        self, text: str, element: Optional[ResolvedElement] = None
    ) -> ActionResult:
        if not valid_typed_text(text, ascii_only=True):
            return invalid("type_text", "focused element", "text")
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
                error=exc_note(exc),
                target="focused element",
                error_category="adapter_failed",
                repair_hints=["re_observe", "click_target_first", "focus_input"],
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
                error=exc_note(exc),
                target=key,
                error_category="adapter_failed",
                repair_hints=["re_observe", "check_key_name"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def press_hotkey(self, keys: List[str]) -> ActionResult:
        """Press a key combination (e.g. ['ctrl', 's']).

        This is the primary use case for OS-level shortcuts.
        """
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
                error=exc_note(exc),
                target="+".join(keys),
                error_category="adapter_failed",
                repair_hints=["re_observe", "check_key_names"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    # ------------------------------------------------------------------
    # Scroll
    # ------------------------------------------------------------------

    async def scroll(
        self,
        direction: str,
        amount: int,
        element: Optional[ResolvedElement] = None,
    ) -> ActionResult:
        """Scroll at coordinates or screen center."""
        spec = valid_scroll(direction, amount)
        if spec is None or spec[0] in ("left", "right", "l", "r"):
            return invalid("scroll", f"{direction} {amount}", "scroll")
        direction, amount = spec
        if element is not None and valid_point(
                getattr(element, "bbox", None)) is None:
            return invalid("scroll", safe_text(element),
                           "scroll element geometry")
        try:
            scroll_amount = amount if direction in ("up", "u") else -amount

            pt = valid_point(getattr(element, "bbox", None)) if element else None
            if pt is not None:
                x, y = pt
                # Real pointer returns to the user after
                # this foreground action (even on failure).
                with pyautogui_pointer_return(
                        pyautogui) as _guard:
                    _guard.expect((x, y))
                    await asyncio.to_thread(pyautogui.scroll, scroll_amount, x=x, y=y)
            else:
                # Scroll at screen center
                screen_w, screen_h = pyautogui.size()
                with pyautogui_pointer_return(
                        pyautogui) as _guard:
                    _guard.expect(
                        (screen_w // 2, screen_h // 2))
                    await asyncio.to_thread(
                        pyautogui.scroll,
                        scroll_amount,
                        x=screen_w // 2,
                        y=screen_h // 2,
                    )

            return ActionResult.success(
                action="scroll",
                target=f"{direction} {amount}",
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="scroll",
                error=exc_note(exc),
                target=f"{direction} {amount}",
                error_category="adapter_failed",
                repair_hints=["re_observe", "check_coordinates"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    # ------------------------------------------------------------------
    # Drag
    # ------------------------------------------------------------------

    async def drag(
        self, source: ResolvedElement, dest: ResolvedElement
    ) -> ActionResult:
        """Drag from source to destination using mouse down/move/up."""
        try:
            src_x, src_y = self._get_coordinates(source)
            dest_x, dest_y = self._get_coordinates(dest)
        except Exception:
            return geometry_invalid(
                "drag",
                f"{safe_text(source)} -> {safe_text(dest)}")
        try:

            # Real pointer returns to the user after
            # this foreground action (even on failure).
            with pyautogui_pointer_return(
                    pyautogui) as _guard:
                _guard.expect((dest_x, dest_y))
                await asyncio.to_thread(pyautogui.moveTo, src_x, src_y)
                await asyncio.to_thread(pyautogui.mouseDown)
                try:
                    await asyncio.to_thread(pyautogui.moveTo, dest_x, dest_y, duration=0.3)
                finally:
                    # Button always comes up, even on failure,
                    # before the pointer-return guard moves it.
                    await asyncio.to_thread(pyautogui.mouseUp)

            return ActionResult.success(
                action="drag",
                target=f"{safe_text(source)} -> {safe_text(dest)}",
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="drag",
                error=exc_note(exc),
                target=f"{safe_text(source)} -> {safe_text(dest)}",
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target", "check_coordinates"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    # ------------------------------------------------------------------
    # Window management
    # ------------------------------------------------------------------

    async def focus_window(self, target: Target) -> ActionResult:
        title = target_text(target, "window_title")
        if not title:
            return invalid("focus_window", "", "window title")
        try:
            raw_windows = await asyncio.to_thread(
                pyautogui.getWindowsWithTitle, title)
            if inventory_truncated(raw_windows, 1000):
                return ActionResult.failed(
                    action="focus_window",
                    error=("window inventory truncated at 1000; "
                           "a duplicate past the cap is "
                           "unproven, refusing ambiguous focus"),
                    target=title, error_category="ambiguous",
                    repair_hints=["re_observe"])
            windows = bounded_items(raw_windows, 1000)
            if not windows:
                return ActionResult.failed(
                    action="focus_window",
                    error=f"No window found with title: {title}",
                    target=title,
                    error_category="window_not_found",
                    repair_hints=[
                        "launch_application",
                        "check_window_title",
                        "list_windows",
                    ],
                )

            if len(windows) > 1:
                exact = [w for w in windows
                         if isinstance(getattr(w, "title", None), str)
                         and w.title.strip().lower()
                         == title.strip().lower()]
                if len(exact) != 1:
                    return ActionResult.failed(
                        action="focus_window",
                        error=(f"ambiguous: {len(windows)} windows "
                               "match; refusing to focus the first"),
                        target=title, error_category="ambiguous",
                        repair_hints=["re_observe"])
                windows = exact
            window = windows[0]
            if not _title_matches(window, title):
                return ActionResult.failed(
                    action="focus_window",
                    error="window title changed; refusing focus",
                    target=title, error_category="window_not_found",
                    repair_hints=["re_observe"])
            # Activate the window
            await asyncio.to_thread(self._activate_window, window)

            return ActionResult.success(
                action="focus_window",
                target=title,
                evidence=ActionEvidence(),
                metadata={"landed": True, "do_not_retry": True,
                          "unknown_notes": ["foreground not measured"]},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="focus_window",
                error=exc_note(exc),
                target=title,
                error_category="adapter_failed",
                repair_hints=["re_observe", "check_window_title", "launch_application"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _get_coordinates(self, element: ResolvedElement) -> tuple:
        """Extract (x, y) click coordinates from a ResolvedElement.

        Uses bbox center if available, otherwise raises ValueError.
        """
        pt = valid_point(getattr(element, "bbox", None))
        if pt is not None:
            return pt
        raise ValueError(
            f"Cannot determine coordinates for element: {safe_text(element)}"
        )

    @staticmethod
    def _activate_window(window) -> None:
        """Activate a pyautogui window object.

        Handles minimized windows by restoring them first.
        """
        if getattr(window, "isMinimized", False) is True:
            window.restore()
        activate = getattr(window, "activate", None)
        if not callable(activate):
            raise ValueError("window has no activate(); foreground unknown")
        activate()
