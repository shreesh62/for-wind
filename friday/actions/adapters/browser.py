"""BrowserAdapter — Executes primitives via BrowserController's Playwright session.

Wraps the existing BrowserController (persistent Playwright on a dedicated
event loop) to implement AdapterProtocol. Priority 100 — highest fidelity
source for in-browser interactions.

All async methods are thin wrappers: BrowserController already provides
synchronous methods that internally submit coroutines to its dedicated loop.
The adapter wraps those sync calls in async methods to satisfy the protocol.
"""

from __future__ import annotations

from typing import List, Optional

from friday.actions.browser_controller import BrowserController
from friday.actions.result import ActionEvidence, ActionResult
from friday.actions.target import Target
from friday.perception.priority import ResolvedElement
from friday.perception.types import BrowserElement, PerceptionSource
from friday.perception.world_state import WorldState
from friday.browser_unknown import result_notes, typed, url_unknown
from friday.dom_settle import settle_page
from friday.actions.adapters._validate import (
    bounded_items, invalid, target_text, text_of, valid_index,
    valid_key, valid_keys, valid_point, valid_scroll, valid_text)
from friday.browser_unknown import _bounded_note


async def _unique_locator(base):
    """The single matching locator; ambiguous text refuses
    instead of clicking ``.first`` of many. Legacy fakes with
    no count() anywhere keep their seam."""
    count_fn = getattr(base, "count", None)
    first = getattr(base, "first", base)
    if not callable(count_fn):
        count_fn = getattr(first, "count", None)
        if not callable(count_fn):
            return first
    count = await count_fn()
    if isinstance(count, bool) or not isinstance(count, int) \
            or count != 1:
        raise ValueError(
            f"ambiguous/missing text match: count={count!r}")
    return first


class BrowserAdapter:
    """Environment adapter for browser interactions via BrowserController.

    Priority: 100 (Browser DOM — highest fidelity semantic source).

    Delegates execution to BrowserController which manages a persistent
    Playwright session on a dedicated event loop thread.
    """

    def __init__(self, controller: BrowserController) -> None:
        self._controller = controller

    @property
    def name(self) -> str:
        return "browser"

    @property
    def priority(self) -> int:
        return 100

    def can_handle(self, target: Target, world_state: WorldState) -> bool:
        """Return True when browser is connected and target has text, selector, or role."""
        if getattr(world_state, "browser_connected", False) is not True:
            return False
        return bool(target_text(target, "text")
                    or target_text(target, "selector")
                    or target_text(target, "role"))

    def resolve_element(
        self, target: Target, world_state: WorldState
    ) -> Optional[ResolvedElement]:
        """Search world_state.browser_elements for a matching element.

        Match order: selector (exact), text (case-insensitive), role (exact).
        """
        # Focused-element sentinel (type/press/scroll routing):
        # known-connected browser, geometry unknown (bbox=None),
        # never a fabricated position.
        if target_text(target, "selector") == "*:focus" and getattr(world_state, "browser_connected", False) is True:
            return ResolvedElement(
                text=target_text(target, "text") or "focused element",
                source=PerceptionSource.BROWSER,
                priority=100,
                confidence=0.9,
                clickable=False,
                bbox=None,
                raw_element=None,
            )

        elems = bounded_items(
            getattr(world_state, "browser_elements", []))
        # Hidden/disabled controls are not resolvable targets:
        # clicking one is a guess at an invisible surface.
        from friday.perception.types import (
            _element_hidden_disabled)
        def _usable(e):
            if getattr(e, "visible", True) is not True:
                return False
            if getattr(e, "enabled", True) is not True:
                return False
            attrs = getattr(e, "attributes", None)
            return not _element_hidden_disabled(
                attrs if isinstance(attrs, dict) else {})
        elems = [e for e in elems if _usable(e)]
        def _f(e, name):
            if name == "text":
                # Password/corrupt-flag fields never match or
                # leak their text through resolution.
                return text_of(e)
            v = getattr(e, name, "")
            return v if isinstance(v, str) else ""
        selector = target_text(target, "selector")
        text = target_text(target, "text")
        role = target_text(target, "role")
        # Identity fields are conjunctive: a selector match
        # with different text/role is a different element,
        # however strong the selector stage alone looks.
        def _identity(e, *, exact_text):
            if selector and _f(e, "selector") != selector:
                return False
            if role and _f(e, "role") != role:
                return False
            if text:
                actual = _f(e, "text")
                if exact_text:
                    return actual.strip().lower() == \
                        text.strip().lower()
                return text.lower() in actual.lower()
            return True
        stages = []
        if text:
            # Exact identity before substring: "Play" must not
            # resolve to an earlier "Playlists".
            stages.append([e for e in elems
                           if _identity(e, exact_text=True)])
            stages.append([e for e in elems
                           if _identity(e, exact_text=False)])
        elif selector or role:
            stages.append([e for e in elems
                           if _identity(e, exact_text=True)])
        match = None
        for stage in stages:
            if stage:
                index = valid_index(
                    getattr(target, "index", None), len(stage))
                if index is None:
                    return None
                match = stage[index]
                break
        if match is None:
            return None
        bbox_tuple = None
        bb = getattr(match, "bbox", None)
        if bb is not None:
            bt = (getattr(bb, "x", None), getattr(bb, "y", None),
                  getattr(bb, "width", None),
                  getattr(bb, "height", None))
            bbox_tuple = bt if valid_point(bt) is not None else None
        return ResolvedElement(
            text=_f(match, 'text')[:500],
            source=PerceptionSource.BROWSER,
            priority=100,
            confidence=0.95,
            clickable=getattr(match, 'clickable', False) is True,
            bbox=bbox_tuple,
            raw_element=match,
        )

    # ------------------------------------------------------------------
    # Helper: get page URL safely
    # ------------------------------------------------------------------

    def _get_current_url(self, preserve_error=False):
        """(url, unknown_reason).  ""+last_error/exception is UNKNOWN,
        never a known-empty URL to diff against.

        With ``preserve_error`` (the after-action read), a clean url
        read must not erase the action's recorded failure/partial:
        current_url() is itself a clean operation and clears
        last_error, which would make a landed-but-unmeasured or
        failed action look clean to last_error readers.
        """
        before_error = getattr(self._controller, "last_error", None)
        try:
            url = self._controller.current_url() or ""
        except Exception as exc:  # noqa: BLE001
            return "", f"url unknown: {typed(exc)}"
        unknown = url_unknown(self._controller, url)
        if preserve_error and before_error and \
                not getattr(self._controller, "last_error", None):
            try:
                self._controller._error = before_error
            except Exception:  # noqa: BLE001 - diagnostic only
                pass
        return url, unknown

    def _build_evidence(self, before, after) -> ActionEvidence:
        """URL-diff evidence only when BOTH urls are known.

        Unknown before/after must not fabricate state_changed=True
        (known -> unknown) or False (unknown -> unknown).
        """
        before_url, before_err = before
        after_url, after_err = after
        known = not before_err and not after_err
        changed = bool(known and before_url != after_url)
        raw = {}
        if before_err:
            raw["before_url_unknown"] = before_err
        if after_err:
            raw["after_url_unknown"] = after_err
        return ActionEvidence(
            before_hash=before_url if not before_err else "",
            after_hash=after_url if not after_err else "",
            state_changed=changed,
            url_changed=changed,
            raw=raw,
        )

    @staticmethod
    def _success(action, target, message, evidence, result=None):
        notes = result_notes(result) if isinstance(result, dict) else []
        # Dispatched input landed; a caller retry could duplicate
        # it even when settle/verify came back clean.
        metadata = {"landed": True, "do_not_retry": True}
        if notes:
            # Landed but settle/verify unknown: success (retrying
            # would duplicate), with the unknown named and an
            # explicit do-not-retry marker for fallback cascades.
            message += (f" ({'; '.join(notes)}; landed, "
                        "do not retry)")
            metadata = {"landed": True, "do_not_retry": True,
                        "unknown_notes": notes}
        return ActionResult.success(
            action=action, target=target, message=message,
            evidence=evidence, metadata=metadata)

    @staticmethod
    def _settle_fields(submitted) -> dict:
        """Typed settle fields from a submitted action+settle.

        A non-dict return means the settle outcome is unknown
        (never clean success); the action itself landed, so
        this rides ``settle_error``/do-not-retry, not failure.
        """
        if isinstance(submitted, dict):
            return submitted
        return {"settled": False, "settle_timed_out": False,
                "settle_error": (
                    "settle result unknown: "
                    f"{type(submitted).__name__}, not dict")}

    # ------------------------------------------------------------------
    # Action methods
    # ------------------------------------------------------------------

    async def click(self, element: ResolvedElement) -> ActionResult:
        """Execute a single click on the resolved element."""
        try:
            before_url = self._get_current_url()
            result = self._controller.click(element.text)
            after_url = self._get_current_url(preserve_error=True)
            evidence = self._build_evidence(before_url, after_url)

            if isinstance(result, dict) and result.get("ok") is True:
                return self._success(
                    "click", element.text,
                    f"Clicked '{element.text}' in browser",
                    evidence, result)
            err = (_bounded_note(result.get("error"), 500)
                   if isinstance(result, dict) and result.get("error")
                   else f"{type(result).__name__}, not dict"
                   if not isinstance(result, dict) else "")
            return ActionResult.failed(
                action="click",
                target=element.text,
                error=err or "Click failed: unknown",
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target"],
                evidence=evidence,
                metadata={"do_not_retry": True},
            )
        except Exception as exc:  # noqa: BLE001 - may have landed
            return ActionResult.failed(
                action="click",
                target=element.text,
                error=f"outcome unknown: {typed(exc)}",
                error_category="browser_unavailable",
                repair_hints=["re_observe", "check_browser_connection"],
                metadata={"landed_unknown": True, "do_not_retry": True},
            )

    async def double_click(self, element: ResolvedElement) -> ActionResult:
        """Execute a double click via Playwright dblclick."""
        try:
            before_url = self._get_current_url()

            async def _dblclick():
                page = self._controller._page
                base = page.get_by_text(element.text, exact=False)
                locator = await _unique_locator(base)
                await locator.dblclick(timeout=10000)
                # DOM-stability settle, old 800ms as deadline;
                # timeout is typed fields, never a re-click.
                return (await settle_page(page, 0.8)).fields()

            submitted = self._controller._submit(_dblclick())
            after_url = self._get_current_url(preserve_error=True)
            evidence = self._build_evidence(before_url, after_url)
            result = {"ok": True}
            result.update(self._settle_fields(submitted))
            return self._success(
                "double_click", element.text,
                f"Double-clicked '{element.text}' in browser",
                evidence, result)
        except Exception as exc:  # noqa: BLE001 - may have landed
            return ActionResult.failed(
                action="double_click",
                target=element.text,
                error=f"outcome unknown: {typed(exc)}",
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True, "do_not_retry": True},
            )

    async def right_click(self, element: ResolvedElement) -> ActionResult:
        """Execute a right click (context menu) via Playwright."""
        try:
            before_url = self._get_current_url()

            async def _right_click():
                page = self._controller._page
                base = page.get_by_text(element.text, exact=False)
                locator = await _unique_locator(base)
                await locator.click(button="right", timeout=10000)
                return (await settle_page(page, 0.8)).fields()

            submitted = self._controller._submit(_right_click())
            after_url = self._get_current_url(preserve_error=True)
            evidence = self._build_evidence(before_url, after_url)
            result = {"ok": True}
            result.update(self._settle_fields(submitted))
            return self._success(
                "right_click", element.text,
                f"Right-clicked '{element.text}' in browser",
                evidence, result)
        except Exception as exc:  # noqa: BLE001 - may have landed
            return ActionResult.failed(
                action="right_click",
                target=element.text,
                error=f"outcome unknown: {typed(exc)}",
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True, "do_not_retry": True},
            )

    async def type_text(
        self, text: str, element: Optional[ResolvedElement] = None
    ) -> ActionResult:
        if not valid_text(text):
            return invalid("type_text", "focused element", "text")
        try:
            before_url = self._get_current_url()
            selector = None
            target_name = "focused element"

            if element and element.raw_element:
                raw: BrowserElement = element.raw_element
                raw_selector = getattr(raw, "selector", None)
                if isinstance(raw_selector, str) and raw_selector:
                    selector = raw_selector
                target_name = (element.text
                               if isinstance(element.text, str)
                               and element.text else None) \
                    or selector or "focused element"

            result = self._controller.type_text(text, selector)
            after_url = self._get_current_url(preserve_error=True)
            evidence = self._build_evidence(before_url, after_url)

            if isinstance(result, dict) and result.get("ok") is True:
                msg = f"Typed text into '{target_name}' in browser"
                if result.get("verified") is not True:
                    msg += " (landed value not verified)"
                    result = dict(result)
                    result.setdefault(
                        "verify_error",
                        "landed value not confirmed")
                return self._success(
                    "type_text", target_name, msg, evidence, result)
            err = (_bounded_note(result.get("error"), 500)
                   if isinstance(result, dict) and result.get("error")
                   else f"{type(result).__name__}, not dict"
                   if not isinstance(result, dict) else "")
            return ActionResult.failed(
                action="type_text",
                target=target_name,
                error=err or "Type failed: unknown",
                error_category="adapter_failed",
                repair_hints=["re_observe", "click_target_first"],
                evidence=evidence,
                metadata={"do_not_retry": True},
            )
        except Exception as exc:  # noqa: BLE001 - may have landed
            return ActionResult.failed(
                action="type_text",
                target="focused element",
                error=f"outcome unknown: {typed(exc)}",
                error_category="browser_unavailable",
                repair_hints=["re_observe", "check_browser_connection"],
                metadata={"landed_unknown": True, "do_not_retry": True},
            )

    async def press_key(self, key: str) -> ActionResult:
        key = valid_key(key)
        if key is None:
            return invalid("press_key", "", "key")
        try:
            before_url = self._get_current_url()

            async def _press():
                await self._controller._page.keyboard.press(key)

            self._controller._submit(_press())
            after_url = self._get_current_url(preserve_error=True)
            evidence = self._build_evidence(before_url, after_url)

            return ActionResult.success(
                action="press_key",
                target=key,
                message=f"Pressed key '{key}' in browser",
                evidence=evidence,
                metadata={"landed": True, "do_not_retry": True,
                          "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:  # noqa: BLE001 - may have landed
            return ActionResult.failed(
                action="press_key",
                target=key,
                error=f"outcome unknown: {typed(exc)}",
                error_category="adapter_failed",
                repair_hints=["re_observe", "check_browser_connection"],
                metadata={"landed_unknown": True, "do_not_retry": True},
            )

    async def press_hotkey(self, keys: List[str]) -> ActionResult:
        keys = valid_keys(keys)
        if keys is None:
            return invalid("press_hotkey", "", "keys")
        try:
            before_url = self._get_current_url()
            combo = "+".join(keys)

            async def _hotkey():
                await self._controller._page.keyboard.press(combo)

            self._controller._submit(_hotkey())
            after_url = self._get_current_url(preserve_error=True)
            evidence = self._build_evidence(before_url, after_url)

            return ActionResult.success(
                action="press_hotkey",
                target=combo,
                message=f"Pressed hotkey '{combo}' in browser",
                evidence=evidence,
                metadata={"landed": True, "do_not_retry": True,
                          "unknown_notes": ["effect not measured"]},
            )
        except Exception as exc:  # noqa: BLE001 - may have landed
            return ActionResult.failed(
                action="press_hotkey",
                target="+".join(keys),
                error=f"outcome unknown: {typed(exc)}",
                error_category="adapter_failed",
                repair_hints=["re_observe", "check_browser_connection"],
                metadata={"landed_unknown": True, "do_not_retry": True},
            )

    async def scroll(
        self,
        direction: str,
        amount: int,
        element: Optional[ResolvedElement] = None,
    ) -> ActionResult:
        spec = valid_scroll(direction, amount)
        if spec is None:
            return invalid("scroll", f"{direction} {amount}", "scroll")
        direction, amount = spec
        try:
            before_url = self._get_current_url()

            # Convert direction to delta_x, delta_y
            delta_x = 0
            delta_y = 0
            if direction in ("down", "d"):
                delta_y = amount * 100
            elif direction in ("up", "u"):
                delta_y = -(amount * 100)
            elif direction in ("right", "r"):
                delta_x = amount * 100
            elif direction in ("left", "l"):
                delta_x = -(amount * 100)

            async def _scroll():
                page = self._controller._page
                await page.mouse.wheel(delta_x, delta_y)
                return (await settle_page(page, 0.3)).fields()

            submitted = self._controller._submit(_scroll())
            after_url = self._get_current_url(preserve_error=True)
            evidence = self._build_evidence(before_url, after_url)
            # A dispatched wheel is not measured state change; only
            # the known URL diff above may claim state_changed.
            result = {"ok": True}
            result.update(self._settle_fields(submitted))
            return self._success(
                "scroll", f"{direction} x{amount}",
                f"Scrolled {direction} by {amount} in browser "
                "(effect not measured)",
                evidence, result)
        except Exception as exc:  # noqa: BLE001 - may have landed
            return ActionResult.failed(
                action="scroll",
                target=f"{direction} x{amount}",
                error=f"outcome unknown: {typed(exc)}",
                error_category="adapter_failed",
                repair_hints=["re_observe", "check_browser_connection"],
                metadata={"landed_unknown": True, "do_not_retry": True},
            )

    async def drag(
        self, source: ResolvedElement, dest: ResolvedElement
    ) -> ActionResult:
        """Drag from source element to destination element using Playwright."""
        try:
            before_url = self._get_current_url()

            # Get bounding box centers for source and destination
            src_x, src_y = self._get_element_center(source)
            dst_x, dst_y = self._get_element_center(dest)

            async def _drag():
                page = self._controller._page
                await page.mouse.move(src_x, src_y)
                await page.mouse.down()
                await page.mouse.move(dst_x, dst_y, steps=10)
                await page.mouse.up()
                return (await settle_page(page, 0.5)).fields()

            submitted = self._controller._submit(_drag())
            after_url = self._get_current_url(preserve_error=True)
            evidence = self._build_evidence(before_url, after_url)
            result = {"ok": True}
            result.update(self._settle_fields(submitted))
            return self._success(
                "drag", f"{source.text} -> {dest.text}",
                f"Dragged '{source.text}' to '{dest.text}' in browser "
                "(effect not measured)",
                evidence, result)
        except Exception as exc:  # noqa: BLE001 - may have landed
            return ActionResult.failed(
                action="drag",
                target=f"{source.text} -> {dest.text}",
                error=f"outcome unknown: {typed(exc)}",
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True, "do_not_retry": True},
            )

    async def focus_window(self, target: Target) -> ActionResult:
        """Browser adapter cannot switch OS windows — always returns failed."""
        return ActionResult.failed(
            action="focus_window",
            target=target.window_title or target.text,
            error="Browser adapter cannot switch OS windows",
            error_category="adapter_failed",
            repair_hints=["try_alternative_adapter", "use_desktop_adapter"],
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_element_center(self, element: ResolvedElement) -> tuple:
        """Center from a measured bbox only.

        bbox=None is unknown geometry; dragging from a fabricated
        page-center (the old 960,540 fallback) is a real mouse
        action at guessed coordinates, so refuse instead.
        """
        pt = valid_point(getattr(element, "bbox", None))
        if pt is not None:
            return pt
        raise ValueError(
            "element bbox unknown: no measured geometry for drag")
