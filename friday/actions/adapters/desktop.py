"""DesktopAdapter — Windows UIA-based desktop interaction adapter.

Executes primitives against Windows desktop applications using element
coordinates from Windows UI Automation, dispatching actions through
pyautogui. Priority 80 (SourcePriority.UIA).

All async methods use `asyncio.to_thread()` to run blocking pyautogui
calls off the event loop.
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
from friday.perception.types import PerceptionSource, UIElement
from friday.perception.world_state import WorldState
from friday.exc_note import exc_note
from friday.actions.adapters._validate import (
    bounded_items, geometry_invalid, invalid, safe_text, inventory_truncated, target_text,
    text_of, valid_index, valid_key, valid_keys, valid_point,
    valid_scroll, valid_typed_text)


def _clipboard_has_nontext() -> bool:
    """True when the clipboard holds non-text formats (image,
    files) that a text snapshot cannot restore.  pyperclip
    paste() returns "" for those, indistinguishable from an
    empty clipboard -- restoring "" would destroy them.
    Unreadable format inventory is treated as non-text
    (fail closed) only when win32clipboard exists at all."""
    try:
        import win32clipboard
    except Exception:
        return False
    try:
        win32clipboard.OpenClipboard()
        try:
            fmt = win32clipboard.EnumClipboardFormats(0)
            while fmt:
                # CF_TEXT=1, CF_OEMTEXT=7, CF_UNICODETEXT=13,
                # CF_LOCALE=16 are the text family.
                if fmt not in (1, 7, 13, 16):
                    return True
                fmt = win32clipboard.EnumClipboardFormats(fmt)
            return False
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        return True


class DesktopAdapter:
    """Adapter for Windows desktop interaction via UIA element coordinates.

    Uses pyautogui to perform mouse/keyboard actions at coordinates
    resolved from UIElement bounding boxes in the WorldState.
    """

    @property
    def name(self) -> str:
        return "desktop"

    @property
    def priority(self) -> int:
        return 80

    def can_handle(self, target: Target, world_state: WorldState) -> bool:
        """Return True when world_state.ui_elements contains a match for target."""
        return self._find_matching_element(target, world_state) is not None

    def resolve_element(
        self, target: Target, world_state: WorldState
    ) -> Optional[ResolvedElement]:
        """Search world_state.ui_elements for a match and return ResolvedElement."""
        element = self._find_matching_element(target, world_state)
        if element is None:
            return None

        bbox = getattr(element, "bbox", None)
        bt = (getattr(bbox, "x", None), getattr(bbox, "y", None),
              getattr(bbox, "width", None),
              getattr(bbox, "height", None))
        if valid_point(bt) is None:
            return None
        conf = element.confidence
        conf = float(conf) if isinstance(conf, (int, float)) \
            and not isinstance(conf, bool) and abs(conf) <= 1 else 0.0
        ct = element.control_type.lower() if isinstance(
            element.control_type, str) else ""
        return ResolvedElement(
            text=text_of(element),
            source=PerceptionSource.UIA, priority=80,
            confidence=max(0.0, min(1.0, conf)),
            clickable=ct in ("button", "hyperlink", "link", "menuitem",
                             "tabitem", "listitem", "checkbox",
                             "radiobutton", "splitbutton"),
            bbox=bt, raw_element=element)

    async def click(self, element: ResolvedElement) -> ActionResult:
        """Execute a single click at the resolved element's center."""
        try:
            x, y = self._center(element.raw_element)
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
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def double_click(self, element: ResolvedElement) -> ActionResult:
        """Execute a double click at the resolved element's center."""
        try:
            x, y = self._center(element.raw_element)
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
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def right_click(self, element: ResolvedElement) -> ActionResult:
        """Execute a right click at the resolved element's center."""
        try:
            x, y = self._center(element.raw_element)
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
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def type_text(
        self, text: str, element: Optional[ResolvedElement] = None
    ) -> ActionResult:
        if not valid_typed_text(text):
            return invalid("type_text", "focused_element", "text")
        if element is not None:
            # A named element must be focused first: typing into
            # whatever happens to be focused can put the text
            # (or a secret) in the wrong field/window. Corrupt
            # geometry refuses pre-dispatch, never types blind.
            try:
                x, y = self._center(element.raw_element) \
                    if getattr(element, "raw_element", None) \
                    else (_ for _ in ()).throw(ValueError("no raw"))
            except Exception:
                # ResolvedElement bbox is measured geometry too.
                pt = valid_point(getattr(element, "bbox", None))
                if pt is None:
                    return geometry_invalid(
                        "type_text", safe_text(element))
                x, y = pt
            try:
                with pyautogui_pointer_return(
                        pyautogui) as _guard:
                    _guard.expect((x, y))
                    await asyncio.to_thread(pyautogui.click, x, y)
            except Exception as exc:
                return ActionResult.failed(
                    action="type_text", target=safe_text(element),
                    error=exc_note(exc),
                    error_category="adapter_failed",
                    repair_hints=["re_observe", "click_target_first"],
                    metadata={"landed_unknown": True,
                              "do_not_retry": True})
        try:
            # Check if text is pure ASCII
            if all(ord(c) < 128 for c in text):
                await asyncio.to_thread(pyautogui.write, text, interval=0.02)
            else:
                # Unicode: clipboard paste, snapshot/restore so
                # the user's clipboard (and the typed text, which
                # may be secret) is not left behind.
                from friday.secrets_text import contains_secret
                if contains_secret(text):
                    # Clipboard history (Win+V) retains the
                    # transport copy even after restore: a
                    # secret never rides the clipboard.
                    raise ValueError(
                        "refusing clipboard transport for "
                        "secret-bearing text")
                import pyperclip
                original = await asyncio.to_thread(pyperclip.paste)
                if isinstance(original, str) and len(original) > 100_000:
                    raise ValueError(
                        "clipboard too large to restore; refusing "
                        "to overwrite it")
                if isinstance(original, str) and original and \
                        contains_secret(original):
                    # Restoring would re-copy the secret into
                    # clipboard history (Win+V retains it).
                    raise ValueError(
                        "clipboard holds secret-bearing content; "
                        "refusing clipboard transport")
                if await asyncio.to_thread(
                        _clipboard_has_nontext):
                    # Text+rich/image/file formats: restoring
                    # plain text would destroy the rest of the
                    # payload, not just when text is empty.
                    raise ValueError(
                        "clipboard holds non-text content that "
                        "cannot be restored; refusing to "
                        "overwrite it")
                try:
                    await asyncio.to_thread(pyperclip.copy, text)
                    readback = await asyncio.to_thread(
                        pyperclip.paste)
                    if isinstance(readback, str) and \
                            readback != text:
                        # Clipboard changed under us (user copy
                        # or failed write): pasting now would
                        # insert the wrong payload. Abort and
                        # leave the newer clipboard untouched.
                        raise ValueError(
                            "clipboard changed during transport; "
                            "refusing to paste unverified payload")
                    await asyncio.to_thread(
                        pyautogui.hotkey, "ctrl", "v")
                finally:
                    # Restore only while the clipboard still
                    # holds our transport text; a newer user
                    # copy is theirs and must not be clobbered.
                    try:
                        current = await asyncio.to_thread(
                            pyperclip.paste)
                    except Exception:
                        current = None
                    if isinstance(original, str) and \
                            current == text:
                        await asyncio.to_thread(
                            pyperclip.copy, original)

            target_text = safe_text(element) if element else "focused_element"
            return ActionResult.success(
                action="type_text",
                target=target_text,
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            target_text = safe_text(element) if element else "focused_element"
            return ActionResult.failed(
                action="type_text",
                error=exc_note(exc),
                target=target_text,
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

    async def scroll(
        self,
        direction: str,
        amount: int,
        element: Optional[ResolvedElement] = None,
    ) -> ActionResult:
        """Scroll at element center or screen center.

        Positive amount scrolls up, negative scrolls down.
        Direction 'down' negates the amount.
        """
        spec = valid_scroll(direction, amount)
        if spec is None or spec[0] in ("left", "right", "l", "r"):
            return invalid("scroll", f"{direction} {amount}", "scroll")
        direction, amount = spec
        if element is not None and not getattr(
                element, "raw_element", None):
            # A named element with no measured geometry must
            # not silently scroll screen center instead.
            return invalid("scroll", safe_text(element),
                           "scroll element geometry")
        try:
            if element and element.raw_element:
                ui_elem: UIElement = element.raw_element
                x, y = self._center(ui_elem)
            else:
                # Screen center fallback
                screen_w, screen_h = pyautogui.size()
                x, y = screen_w // 2, screen_h // 2

            # Negate for down direction
            scroll_amount = -amount if direction in ("down", "d") else amount
            # Real pointer returns to the user after
            # this foreground action (even on failure).
            with pyautogui_pointer_return(
                    pyautogui) as _guard:
                _guard.expect((x, y))
                await asyncio.to_thread(pyautogui.scroll, scroll_amount, x=x, y=y)

            target_text = safe_text(element) if element else "screen_center"
            return ActionResult.success(
                action="scroll",
                target=target_text,
                evidence=ActionEvidence(), metadata={"landed": True, "do_not_retry": True, "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:
            target_text = safe_text(element) if element else "screen_center"
            return ActionResult.failed(
                action="scroll",
                error=exc_note(exc),
                target=target_text,
                error_category="adapter_failed",
                repair_hints=["re_observe"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def drag(
        self, source: ResolvedElement, dest: ResolvedElement
    ) -> ActionResult:
        """Drag from source element to destination element."""
        try:
            src_x, src_y = self._center(source.raw_element)
            dst_x, dst_y = self._center(dest.raw_element)
        except Exception:
            return geometry_invalid(
                "drag",
                f"{safe_text(source)} -> {safe_text(dest)}")
        if (src_x, src_y) == (dst_x, dst_y):
            # Same element/centre: a zero drag moves nothing
            # and must not report a drop that never happened.
            return invalid(
                "drag",
                f"{safe_text(source)} -> {safe_text(dest)}",
                "drag source and destination are the same")
        try:

            dx = dst_x - src_x
            dy = dst_y - src_y

            # Real pointer returns to the user after
            # this foreground action (even on failure).
            with pyautogui_pointer_return(
                    pyautogui) as _guard:
                _guard.expect((dst_x, dst_y))
                await asyncio.to_thread(pyautogui.moveTo, src_x, src_y)
                await asyncio.to_thread(pyautogui.drag, dx, dy, duration=0.5)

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
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    async def focus_window(self, target: Target) -> ActionResult:
        title = target_text(target, "window_title")
        if not title:
            return invalid("focus_window", "", "window title")
        try:
            raw_windows = await asyncio.to_thread(
                pyautogui.getWindowsWithTitle, title
            )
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
                    error=f"No window matching '{title}'",
                    target=title,
                    error_category="window_not_found",
                    repair_hints=["launch_application", "check_window_title", "list_windows"],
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

            def _active_title():
                probe = getattr(pyautogui, "getActiveWindow", None)
                if not callable(probe):
                    return None
                active = probe()
                active_title = getattr(active, "title", None)
                return active_title if isinstance(
                    active_title, str) else None

            try:
                before_title = await asyncio.to_thread(
                    _active_title)
            except Exception:
                before_title = None
            if getattr(window, 'isMinimized', False) is True:
                await asyncio.to_thread(window.restore)
            await asyncio.to_thread(window.activate)
            try:
                after_title = await asyncio.to_thread(
                    _active_title)
            except Exception:
                after_title = None
            # Measured, not assumed: window_changed only when
            # the foreground title actually moved to the
            # target; an unreadable foreground stays unknown.
            _want = title.strip().lower()
            _after = (after_title or "").strip().lower()
            _before = (before_title or "").strip().lower()
            window_changed = bool(
                _after and _after == _want and _before != _after)
            notes = [] if _after == _want else [
                "foreground not measured"]
            return ActionResult.success(
                action="focus_window",
                target=title,
                message=f"Focused window: {window.title}",
                evidence=ActionEvidence(
                    window_changed=window_changed,
                    focus_changed=window_changed,
                    raw={"window_title": str(window.title)[:200],
                         "foreground_title": (after_title or "")[:200]}),
                metadata={"landed": True, "do_not_retry": True,
                          "unknown_notes": notes},
            )
        except Exception as exc:
            return ActionResult.failed(
                action="focus_window",
                error=exc_note(exc),
                target=title,
                error_category="adapter_failed",
                repair_hints=["re_observe", "launch_application", "check_window_title"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True},
            )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _center(ui_elem):
        bb = getattr(ui_elem, "bbox", None)
        pt = valid_point((bb.x, bb.y, bb.width, bb.height)) if bb else None
        if pt is None:
            raise ValueError("element bbox unknown: no measured geometry")
        return pt

    def _find_matching_element(
        self, target: Target, world_state: WorldState
    ) -> Optional[UIElement]:
        """Search world_state.ui_elements for a match by text, role, or automation_id."""
        matches: List[UIElement] = []
        for elem in bounded_items(
                getattr(world_state, "ui_elements", [])):
            if self._element_matches(elem, target):
                matches.append(elem)
        # An exact-label match beats an earlier substring
        # neighbour ("Send" over "Sender"); index then
        # disambiguates within the exact tier.  With no
        # exact match the substring tier keeps its order
        # (substring fill is pinned behaviour).
        want = target_text(target, "text").strip().lower()
        if want:
            exact = [e for e in matches
                     if text_of(e).strip().lower() == want]
            if exact:
                matches = exact
        index = valid_index(getattr(target, "index", None),
                            len(matches))
        return matches[index] if index is not None else None

    def _element_matches(self, elem: UIElement, target: Target) -> bool:
        # A disabled/hidden element cannot receive the action;
        # dispatching at its coordinates and reporting success
        # is fabricated effect.  Absent flags (duck fakes)
        # keep the old behaviour; corrupt flags fail closed.
        if getattr(elem, "enabled", True) is not True:
            return False
        if getattr(elem, "visible", True) is not True:
            return False
        # Every specified criterion must match; an automation_id
        # match must not override a text mismatch (wrong element).
        text = text_of(elem)
        ct = elem.control_type if isinstance(
            getattr(elem, "control_type", None), str) else ""
        aid = elem.automation_id if isinstance(
            getattr(elem, "automation_id", None), str) else ""
        want_text = target_text(target, "text")
        want_role = target_text(target, "role")
        want_aid = target_text(target, "automation_id")
        if want_text and want_text.lower() not in text.lower():
            return False
        if want_role and ct.lower() != want_role.lower():
            return False
        if want_aid and aid.lower() != want_aid.lower():
            return False
        return bool(want_text or want_role or want_aid)
