"""Primitives — Universal Action Layer public API.

Every higher-level capability composes from these atomic primitives.
Callers describe WHAT (Target) and the layer resolves HOW (adapter selection).
All primitives are async and return ActionResult.

Usage:
    from friday.actions.primitives import init_primitives, click, type_text
    from friday.actions.target import Target

    init_primitives(browser_controller=my_controller)
    result = await click(Target(text="Submit"), world_state)
"""

from __future__ import annotations

import asyncio
import math
import time
from typing import Callable, List, Optional

from friday.actions.adapters.resolver import AdapterResolver
from friday.actions.adapters.browser import BrowserAdapter
from friday.actions.adapters.desktop import DesktopAdapter
from friday.actions.adapters.desktop_actions import DesktopActionsAdapter
from friday.actions.adapters.vision import VisionAdapter
from friday.actions.result import (
    ActionResult, ActionEvidence, ActionStatus, ActionTimer,
    metadata_safety_flag)
from friday.actions.target import Target
from friday.perception.world_state import WorldState


# Moved from the retired friday.actions.browser module
# (dead-kernel retirement 2026-12-23); semantics unchanged.
def _explicit_failure(result) -> Optional[str]:
    """Error text if an automation call explicitly reported failure.

    The wrapped services commonly return {"ok": False, "error": ...}
    (the BrowserController contract) or False instead of raising.
    Ignoring that and claiming success is illusion success. Legacy
    None/str returns carry no verdict and are not treated as failure.
    """
    if result is False or (isinstance(result, (int, float))
                           and result == 0) or result in ([], {}):
        # 0 / empty container is a failure shape, not the
        # legacy None/str no-verdict return (pinned).
        return "automation returned an empty/failure shape"
    if isinstance(result, dict):
        # Key spelling is not a loophole: OK / isSuccess /
        # errorCode name the same verdicts as ok / is_success.
        from friday.actions.result import canonical_key as _ck
        _canon = {}
        for _k, _v in result.items():
            _canon.setdefault(_ck(_k), []).append(_v)
        result = {k: (v[0] if len(v) == 1 else
                      (False if any(x is not True for x in v)
                       and k in ("ok", "success", "succeeded",
                                 "is_success", "successful",
                                 "complete", "completed", "done")
                       else v[-1]))
                  for k, v in _canon.items()}
        # Nested outcome dicts carry the real verdict.
        for _nest in ("result", "data", "outcome", "response"):
            _inner = result.get(_nest)
            if isinstance(_inner, dict) and _inner:
                _inner_failure = _explicit_failure(_inner)
                if _inner_failure:
                    return _inner_failure
        # A verdict key that is not exactly True ("false"/0/1/None)
        # is a failed/unknown verdict, never success. Dicts with
        # no verdict key keep the legacy no-verdict contract.
        for key in ("ok", "success", "succeeded", "is_success",
                    "successful"):
            if key in result and result.get(key) is not True:
                err = result.get("error") or result.get("message") or ""
                from friday.browser_unknown import _bounded_note
                return _bounded_note(err, 300) or \
                    f"automation reported {key} not true"
        # ok:True beside an error / failed status is contradictory:
        # never dress it as clean success.
        for key in ("error", "exception", "error_message"):
            if result.get(key) not in (None, "", False):
                from friday.browser_unknown import _bounded_note
                return _bounded_note(result.get(key), 300) or \
                    "automation reported an error"
        errors = result.get("errors")
        if isinstance(errors, (list, tuple, dict)) and errors:
            return "automation reported errors"
        if isinstance(errors, str) and errors.strip():
            from friday.browser_unknown import _bounded_note
            return _bounded_note(errors, 300) or \
                "automation reported errors"
        # Action-verb verdicts explicitly false beside ok: the
        # click/submit/landing did not happen, however ok reads.
        # (verified/settled False stays pinned landed-unknown.)
        for key in ("landed", "clicked", "submitted", "sent",
                    "handled", "navigated", "typed", "uploaded",
                    "downloaded", "pressed"):
            if key in result and result.get(key) in (
                    False, "false", "no", "0"):
                return f"automation reported {key} false"
        for key in ("error_code", "exit_code", "returncode",
                    "return_code", "rc"):
            code = result.get(key)
            if code is True or (
                    isinstance(code, (int, float))
                    and not isinstance(code, bool) and code != 0) or (
                    isinstance(code, str)
                    and code.strip() not in ("", "0")):
                return f"automation reported {key} not zero"
        status = result.get("status")
        if isinstance(status, str):
            norm = status.strip().lower().replace(
                "-", "_").replace(" ", "_")
            if norm in (
                    "pending", "queued", "draft", "scheduled",
                    "processing", "in_progress", "waiting",
                    "awaiting", "not_sent", "undelivered",
                    "needs_approval", "needs_repair",
                    "failed", "failure", "error", "errored",
                    "timeout", "timed_out", "cancelled", "canceled",
                    "refused", "blocked", "unknown", "partial",
                    "landed_unknown", "captcha", "needs_human",
                    "human_required", "ambiguous", "denied",
                    "not_ok", "unsuccessful", "incomplete",
                    "aborted", "rejected", "expired", "invalid",
                    "not_found", "unavailable", "offline",
                    "disconnected", "missing", "stale", "empty",
                    "no_match", "not_started", "unhandled"):
                return f"automation reported status {norm}"
        elif status is not None and isinstance(
                status, (bool, int, float, list, dict)):
            # A corrupt status beside ok is not a clean verdict.
            return "automation reported corrupt status"
        for key in ("http_status", "status_code"):
            code = result.get(key)
            if code is not None and not (
                    isinstance(code, (int, float))
                    and not isinstance(code, bool)
                    and 100 <= code < 400):
                return f"automation reported {key} not success"
        for key in ("state", "outcome", "verdict"):
            value = result.get(key)
            if isinstance(value, str) and value.strip().lower() \
                    .replace("-", "_").replace(" ", "_") in (
                    "failed", "failure", "error", "pending",
                    "queued", "draft", "scheduled", "processing",
                    "in_progress", "unknown", "partial",
                    "blocked", "cancelled", "canceled",
                    "not_sent", "undelivered", "incomplete"):
                return f"automation reported {key} not success"
        # verified/settled False beside ok is the pinned
        # landed-unknown success shape (metadata carries
        # do-not-retry), not an explicit failure.
        for key in ("complete", "completed", "done"):
            if key in result and result.get(key) is not True:
                return f"automation reported {key} not true"
        for key in ("failed", "failure", "errored", "captcha",
                    "human_required", "needs_human", "ambiguous",
                    "blocked"):
            if key in result and result.get(key) not in (
                    False, "false", "no", "0", "", None):
                return f"automation reported {key}"
        # truncated/partial beside ok is likewise landed-
        # unknown success via result_notes metadata.
        return None
    # No ok attribute is not a free pass: a scalar success/
    # status/error verdict on the object still counts (legacy
    # handles/mocks carry non-scalar attributes, ignored below).
    ok = getattr(result, "ok", None)
    # A scalar/container verdict that is not exactly True
    # (including ["false"]) is failure/unknown, never
    # success.  An arbitrary object attribute (legacy
    # service handle / mock) carries no verdict.
    if isinstance(ok, (bool, str, int, float, list, tuple,
                       dict, set)) and ok is not True:
        err = getattr(result, "error", "") or ""
        from friday.browser_unknown import _bounded_note
        return _bounded_note(err, 300) or "automation reported ok not true"
    for key in ("success", "succeeded", "is_success",
                "complete", "completed", "done"):
        value = getattr(result, key, None)
        if isinstance(value, (bool, str, int, float, list,
                              tuple, dict, set)) and \
                value is not True:
            return f"automation reported {key} not true"
    _status = getattr(result, "status", None)
    if isinstance(_status, str) and _status.strip().lower() \
            .replace("-", "_").replace(" ", "_") in (
                "failed", "failure", "error", "errored",
                "timeout", "timed_out", "cancelled", "canceled",
                "refused", "blocked", "unknown", "partial",
                "landed_unknown", "denied", "not_ok",
                "unsuccessful", "incomplete", "aborted",
                "rejected", "expired", "invalid"):
        return "automation reported failed status"
    for key in ("landed", "clicked", "submitted", "sent",
                "handled", "navigated", "typed"):
        value = getattr(result, key, None)
        if isinstance(value, (bool, str, int, float)) and \
                value in (False, "false", "no", "0"):
            return f"automation reported {key} false"
    _errors = getattr(result, "errors", None)
    if (isinstance(_errors, str) and _errors.strip()) or (
            isinstance(_errors, (list, tuple, dict)) and _errors):
        return "automation reported errors"
    for key in ("failed", "failure"):
        value = getattr(result, key, None)
        if isinstance(value, (bool, str, int, float)) and \
                value not in (False, "false", "no", "0", ""):
            return f"automation reported {key}"
    _err = getattr(result, "error", None)
    if isinstance(_err, (str, int, float, list, dict)) and \
            _err not in (None, ""):
        from friday.browser_unknown import _bounded_note
        return _bounded_note(
            getattr(result, "error"), 300) or \
            "automation reported an error"
    return None


# ---------------------------------------------------------------------------
# Module-level resolver
# ---------------------------------------------------------------------------

_resolver: Optional[AdapterResolver] = None


def _timeout_ms(value, default=10000.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or (isinstance(value, float)
                and not math.isfinite(value)):
        return default
    if value > 300_000:
        return 300_000.0
    if value < 0:
        return 0.0
    return float(value)


def _measured_cursor(world_state):
    cursor = getattr(world_state, "cursor_position", None)
    if isinstance(cursor, (tuple, list)) and len(cursor) == 2 \
            and tuple(cursor) != (0, 0) and all(
                isinstance(v, int) and not isinstance(v, bool)
                and abs(v) <= 100_000 for v in cursor):
        return tuple(cursor)
    return None


def _invalid(action, target, what):
    return ActionResult.failed(
        action=action, target=target if isinstance(target, str) else "",
        error=f"invalid {what}: refusing to dispatch",
        error_category="invalid_input",
        repair_hints=["re_observe", "re_resolve_target"])


def _label(result, adapter, element, timer, excluded=None):
    """Stamp timing/source/adapter without crashing after the
    action may have landed (a corrupt element/adapter shape
    must not turn a landed outcome into an exception)."""
    timer.__exit__(None, None, None)
    result.started_at = timer.started_at
    result.completed_at = timer.completed_at
    result.duration_ms = timer.duration_ms
    if isinstance(result.metadata, dict):
        result.metadata["source"] = getattr(
            getattr(element, "source", None), "value", "unknown")
        name = getattr(adapter, "name", None)
        result.metadata["adapter"] = (
            name if isinstance(name, str) else "unknown")
        if excluded is not None:
            result.metadata["adapters_attempted"] = list(excluded)
    return result


def init_primitives(browser_controller=None) -> None:
    """Initialize the primitive layer with all available adapters.

    Args:
        browser_controller: Optional BrowserController instance. If provided,
            the BrowserAdapter (priority 100) is registered.
    """
    global _resolver
    adapters = []
    if browser_controller is not None:
        adapters.append(BrowserAdapter(browser_controller))
    adapters.append(DesktopAdapter())
    adapters.append(DesktopActionsAdapter())
    adapters.append(VisionAdapter())
    _resolver = AdapterResolver(adapters)


def get_resolver() -> Optional[AdapterResolver]:
    """Return the current resolver instance (None if not initialized)."""
    return _resolver


# ---------------------------------------------------------------------------
# Internal execution engine
# ---------------------------------------------------------------------------

async def _execute_with_fallback(
    action_name: str,
    target: Target,
    world_state: WorldState,
    execute_fn: Callable,
    timeout_ms: float,
) -> ActionResult:
    """Common execution pattern with adapter cascade and timeout.

    1. Start timer
    2. Loop: check elapsed time → resolve adapter → execute → on failure re-route
    3. Return ActionResult with timing and metadata
    """
    if not isinstance(target, Target):
        return _invalid(action_name, "", "target")
    if _resolver is None:
        return ActionResult.failed(
            action=action_name,
            target=target.text,
            error="Primitive layer not initialized. Call init_primitives() first.",
            error_category="not_initialized",
            repair_hints=["call_init_primitives"],
        )

    timeout_ms = _timeout_ms(timeout_ms)
    timer = ActionTimer()
    timer.__enter__()
    excluded: List[str] = []
    max_attempts = len(_resolver._adapters)

    for _ in range(max_attempts):
        # Check timeout
        elapsed = (time.perf_counter() - timer._perf_start) * 1000
        if elapsed >= timeout_ms:
            timer.__exit__(None, None, None)
            return ActionResult.timeout(
                action=action_name,
                target=target.text,
                duration_ms=elapsed,
                started_at=timer.started_at,
                metadata={"adapters_attempted": list(excluded)},
            )

        # Resolve adapter
        resolution = _resolver.resolve(target, world_state, exclude=excluded)
        if resolution is None:
            timer.__exit__(None, None, None)
            return ActionResult.failed(
                action=action_name,
                target=target.text,
                error=f"No adapter can handle target: {target.text}",
                error_category="target_not_found",
                repair_hints=["re_observe", "scroll_to_element", "wait_for_element", "switch_window"],
                started_at=timer.started_at,
                duration_ms=(time.perf_counter() - timer._perf_start) * 1000,
                metadata={"adapters_attempted": list(excluded)},
            )

        adapter, element = resolution

        # Execute via the selected adapter, deadline enforced
        # during execution (not only between attempts).
        try:
            remaining = timeout_ms - (
                time.perf_counter() - timer._perf_start) * 1000
            if remaining <= 0:
                raise asyncio.TimeoutError()
            result = await asyncio.wait_for(
                execute_fn(adapter, element),
                timeout=remaining / 1000.0)
        except asyncio.TimeoutError:
            timer.__exit__(None, None, None)
            return ActionResult.timeout(
                action=action_name, target=target.text,
                duration_ms=(time.perf_counter()
                             - timer._perf_start) * 1000,
                started_at=timer.started_at,
                metadata={"landed_unknown": True,
                          "do_not_retry": True,
                          "adapters_attempted": list(excluded)})
        except Exception as exc:  # noqa: BLE001 - may have landed
            from friday.browser_unknown import typed
            result = ActionResult.failed(
                action=action_name,
                target=target.text,
                error=f"outcome unknown: {typed(exc)}",
                error_category="adapter_failed",
                repair_hints=["re_observe", "re_resolve_target"],
                metadata={"landed_unknown": True, "do_not_retry": True},
            )

        if not isinstance(result, ActionResult):
            result = ActionResult.failed(
                action=action_name, target=target.text,
                error=f"outcome unknown: adapter returned "
                      f"{type(result).__name__}, not ActionResult",
                error_category="adapter_failed",
                repair_hints=["re_observe"],
                metadata={"landed_unknown": True, "do_not_retry": True})
        if result.is_success and (
                getattr(result, "error", None)
                or not isinstance(result.metadata, dict)
                or result.metadata.get("landed_unknown")
                is not None and result.metadata.get(
                    "landed_unknown") is not False):
            # Contradictory success (error / landed-unknown
            # beside SUCCESS) is unknown, never clean success,
            # and must not cascade into a duplicate.
            result = ActionResult.failed(
                action=action_name, target=target.text,
                error="outcome unknown: adapter reported "
                      "contradictory success",
                error_category="adapter_failed",
                repair_hints=["re_observe"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True})
        if result.is_success:
            return _label(result, adapter, element, timer)

        if not isinstance(result.metadata, dict):
            # Corrupt metadata on a failure: landed state is
            # unknown, so cascading could duplicate it.  Stop.
            result = ActionResult.failed(
                action=action_name, target=target.text,
                error="outcome unknown: adapter returned "
                      "corrupt metadata",
                error_category="adapter_failed",
                repair_hints=["re_observe"],
                metadata={"landed_unknown": True,
                          "do_not_retry": True})
        # A landed-but-unknown outcome must never cascade to
        # the next adapter: that would duplicate a click/
        # type/send.  Safety flags count under any spelling
        # or nesting, and a PARTIAL / TIMEOUT / BLOCKED /
        # NEEDS_REPAIR outcome may already have landed in
        # part -- only FAILED (clean) and SKIPPED (nothing
        # dispatched) may cascade.
        if metadata_safety_flag(result.metadata) or \
                result.status in (
                    ActionStatus.PARTIAL, ActionStatus.TIMEOUT,
                    ActionStatus.BLOCKED,
                    ActionStatus.NEEDS_REPAIR):
            return _label(result, adapter, element, timer,
                          excluded)

        # Failed — exclude this adapter and try the next one
        excluded.append(adapter.name)

    # All adapters exhausted
    timer.__exit__(None, None, None)
    return ActionResult.failed(
        action=action_name,
        target=target.text,
        error=f"All adapters failed for target: {target.text}",
        error_category="target_not_found",
        repair_hints=["re_observe", "scroll_to_element", "wait_for_element", "switch_window"],
        started_at=timer.started_at,
        duration_ms=timer.duration_ms,
        metadata={"adapters_attempted": list(excluded)},
    )


# ===========================================================================
# POINTER PRIMITIVES
# ===========================================================================

async def click(
    target: Target,
    world_state: WorldState,
    *,
    timeout_ms: float = 10000,
) -> ActionResult:
    """Click a target element. Resolves environment automatically."""
    return await _execute_with_fallback(
        "click",
        target,
        world_state,
        lambda adapter, element: adapter.click(element),
        timeout_ms,
    )


async def double_click(
    target: Target,
    world_state: WorldState,
    *,
    timeout_ms: float = 10000,
) -> ActionResult:
    """Double-click a target element."""
    return await _execute_with_fallback(
        "double_click",
        target,
        world_state,
        lambda adapter, element: adapter.double_click(element),
        timeout_ms,
    )


async def right_click(
    target: Target,
    world_state: WorldState,
    *,
    timeout_ms: float = 10000,
) -> ActionResult:
    """Right-click (context menu) a target element."""
    return await _execute_with_fallback(
        "right_click",
        target,
        world_state,
        lambda adapter, element: adapter.right_click(element),
        timeout_ms,
    )


async def scroll(
    direction: str,
    amount: int,
    world_state: WorldState,
    *,
    target: Optional[Target] = None,
    timeout_ms: float = 5000,
) -> ActionResult:
    """Scroll in the given direction by the specified amount.

    Args:
        direction: "up", "down", "left", or "right"
        amount: Number of scroll units
        world_state: Current perception snapshot
        target: Optional element to scroll within. If None, scrolls at
                screen center.
        timeout_ms: Maximum execution time in milliseconds
    """
    from friday.actions.adapters._validate import valid_scroll
    if valid_scroll(direction, amount) is None:
        return _invalid("scroll", f"{direction} {amount}", "scroll")
    if target is None:
        if getattr(world_state, "browser_connected", False) is True:
            # Browser wheel needs no coordinates; route semantically
            # to the focused page instead of fabricated screen-center.
            scroll_target = Target(text="scroll_viewport",
                                   selector="*:focus")
        else:
            measured = _measured_cursor(world_state)
            # No measured position: coordinates stay None (unknown),
            # never a fabricated (960, 540) real scroll location.
            scroll_target = Target(text="scroll_viewport",
                                   coordinates=measured)
    else:
        scroll_target = target

    return await _execute_with_fallback(
        "scroll",
        scroll_target,
        world_state,
        lambda adapter, element: adapter.scroll(direction, amount, element),
        timeout_ms,
    )


# ===========================================================================
# KEYBOARD PRIMITIVES
# ===========================================================================

async def type_text(
    text: str,
    world_state: WorldState,
    *,
    target: Optional[Target] = None,
    timeout_ms: float = 15000,
) -> ActionResult:
    """Type text into the focused element or a specified target.

    If no target is provided and no element is focused, returns FAILED
    with repair hints to establish focus first.
    """
    if not isinstance(text, str) or not text or len(text) > 100_000:
        return _invalid("type_text", "focused element", "text")
    if target is None:
        # No explicit target — require an existing focus
        has_focus = (
            getattr(world_state, "focused_element", None) is not None
            or getattr(world_state, 'browser_connected', False) is True
        )
        if not has_focus:
            return ActionResult.failed(
                action="type_text",
                target="focused element",
                error="No element is focused and no target specified",
                error_category="no_focus",
                repair_hints=["click_target_first", "focus_input", "tab_to_element"],
            )

        # Use a dummy target to route to the right adapter
        if getattr(world_state, 'browser_connected', False) is True:
            type_target = Target(text="focused_input", selector="*:focus")
        else:
            type_target = Target(
                text="focused_element",
                coordinates=_measured_cursor(world_state),
            )
    else:
        type_target = target

    return await _execute_with_fallback(
        "type_text",
        type_target,
        world_state,
        lambda adapter, element: adapter.type_text(text, element),
        timeout_ms,
    )


# ===========================================================================
# ENVIRONMENT PRIMITIVES
# ===========================================================================

async def navigate(
    url: str,
    world_state: WorldState,
    *,
    timeout_ms: float = 30000,
) -> ActionResult:
    """Navigate the browser to a URL.

    If a CDP-connected BrowserAdapter is available, uses Playwright goto.
    Otherwise falls through the adapter cascade (desktop controller can
    navigate via the omnibox as keyboard input).
    """
    from friday.actions.target import Target as _T
    from friday.actions.url_resolve import resolve_target_url
    from friday.safety.web_fetch import literal_ssrf_refusal
    resolved_url = resolve_target_url(url) \
        if isinstance(url, str) else None
    if resolved_url is None or literal_ssrf_refusal(resolved_url):
        return _invalid("navigate", "", "url")
    url = resolved_url
    nav_target = _T(text=url[:2000], selector=url[:2000])

    async def _do_navigate(adapter, element):
        from friday.browser_unknown import result_notes, typed
        # If the adapter is a BrowserAdapter with a real controller, use navigate.
        controller = getattr(adapter, "_controller", None)
        if controller and hasattr(controller, "navigate"):
            try:
                result = controller.navigate(url)
            except Exception as exc:  # noqa: BLE001 - may have landed
                return ActionResult.failed(
                    action="navigate", target=url,
                    error=f"navigation outcome unknown: {typed(exc)}",
                    error_category="adapter_failed",
                    repair_hints=["re_observe", "check_url"],
                    metadata={"landed_unknown": True,
                              "do_not_retry": True},
                )
            if isinstance(result, dict) \
                    and result.get("ok") is True \
                    and _explicit_failure(result) is None:
                landed = result.get("url") or url
                notes = result_notes(result)
                return ActionResult.success(
                    action="navigate", target=url,
                    message=(f"Navigated to {landed}"
                             + (f" ({'; '.join(notes)})" if notes else "")),
                    evidence=ActionEvidence(
                        state_changed=False, url_changed=False,
                        raw={"url": landed, "unknown_notes": notes},
                    ),
                    metadata=({"landed": True, "do_not_retry": True,
                               "unknown_notes": notes} if notes else {}),
                )
            err = (result.get("error") if isinstance(result, dict)
                   else f"{type(result).__name__}, not dict")
            return ActionResult.failed(
                action="navigate", target=url,
                error=err or "navigation failed: unknown",
                error_category="adapter_failed",
                repair_hints=["re_observe", "check_url"],
                metadata={"do_not_retry": True},
            )
        # Desktop fallback — type into the address bar.  Each step's
        # result is checked; a failed focus/type/Return is not a
        # navigation, and keyboard dispatch alone does not measure
        # a URL change.
        if hasattr(adapter, "type_text") and hasattr(adapter, "press_key"):
            import asyncio as _aio
            steps = (
                    ("focus address bar",
                     lambda: adapter.press_key("F6")),
                    ("type URL", lambda: adapter.type_text(url, element)),
                    ("press Return",
                     lambda: adapter.press_key("Return")))
            for step_index, (step_name, coro_factory) in enumerate(steps):
                try:
                    step_result = await coro_factory()
                except Exception as exc:  # noqa: BLE001 - may have landed
                    return ActionResult.failed(
                        action="navigate", target=url,
                        error=(f"navigate {step_name} outcome "
                               f"unknown: {typed(exc)}"),
                        error_category="adapter_failed",
                        repair_hints=["re_observe"],
                        metadata={"landed_unknown": True,
                                  "do_not_retry": True},
                    )
                if not isinstance(step_result, ActionResult) \
                        or step_result.is_success is not True:
                    return ActionResult.failed(
                        action="navigate", target=url,
                        error=(f"navigate {step_name} failed: "
                               f"{getattr(step_result, 'error', None) or 'unknown'}"),
                        error_category="adapter_failed",
                        repair_hints=["re_observe"],
                        metadata={"do_not_retry": True},
                    )
                # Pacing between keyboard steps only (focus must
                # land before typing); no sleep after Return --
                # this layer has no observable landing condition,
                # so a fixed 2s hope-sleep only delayed the
                # caller's re-observe/verify, which polls.
                if step_index + 1 < len(steps):
                    await _aio.sleep(0.2)
            return ActionResult.success(
                action="navigate", target=url,
                message=(f"Navigated to {url} (desktop keyboard, "
                         "landing not measured)"),
                evidence=ActionEvidence(
                    state_changed=False, url_changed=False,
                    raw={"url": url, "landing_measured": False,
                         "settle_waited": False}),
                metadata={"landed": True, "do_not_retry": True,
                          "unknown_notes": ["landing not measured"]},
            )
        return ActionResult.failed(
            action="navigate", target=url,
            error="No adapter could navigate",
            error_category="adapter_failed",
            repair_hints=["check_browser"],
        )

    return await _execute_with_fallback(
        "navigate", nav_target, world_state, _do_navigate, timeout_ms,
    )


async def switch_window(
    target: Target,
    world_state: WorldState,
    *,
    timeout_ms: float = 10000,
) -> ActionResult:
    """Bring a window matching the target to the foreground."""
    return await _execute_with_fallback(
        "switch_window",
        target,
        world_state,
        lambda adapter, element: adapter.focus_window(target),
        timeout_ms,
    )


async def observe(world_state: WorldState) -> ActionResult:
    """Observe the current environment state.

    Returns SUCCESS with a summary of the world state if perception
    sources are active, FAILED otherwise.
    """
    # Check that perception sources are active
    sources = getattr(world_state, "sources_used", None)
    if not isinstance(sources, (list, tuple)) or not sources \
            or len(sources) > 500 or not all(
                isinstance(getattr(src, "value", src), str)
                and getattr(src, "value", src).strip()
                for src in sources):
        return ActionResult.failed(
            action="observe",
            error="No perception sources active",
            error_category="perception_unavailable",
            repair_hints=["start_perception", "check_adapters", "restart_perception"],
        )

    # Check that we have meaningful data (semantic or OCR)
    def _count(field):
        v = getattr(world_state, field, None)
        return len(v) if isinstance(v, (list, tuple)) else 0
    has_semantic = _count("browser_elements") > 0 \
        or _count("ui_elements") > 0
    has_ocr = _count("ocr_regions") > 0

    if not has_semantic and not has_ocr:
        return ActionResult.failed(
            action="observe",
            error="Perception active but no semantic or OCR data available",
            error_category="perception_insufficient",
            repair_hints=["wait_for_page_load", "re_observe", "check_screen_visibility"],
        )

    # Build summary; a corrupt summary shape is unknown,
    # never a fabricated observation.
    try:
        summary = world_state.to_summary()
    except Exception:
        summary = None
    if not isinstance(summary, str):
        return ActionResult.failed(
            action="observe",
            error="Perception summary unavailable",
            error_category="perception_unavailable",
            repair_hints=["re_observe"])

    return ActionResult.success(
        action="observe",
        message="Environment observed successfully",
        evidence=ActionEvidence(
            state_changed=False,
            raw={"sources_used": [getattr(s, "value", s) for s in sources[:50]]},
        ),
        metadata={"world_state": summary,
                  "browser_connected": getattr(world_state, "browser_connected", False) is True},
    )


async def verify(condition: str, world_state: WorldState) -> ActionResult:
    """Verify that a condition holds in the current world state.

    Checks if the condition string is present in the perceivable text
    of the current world state.

    Args:
        condition: Text condition to verify (e.g. "Login successful")
        world_state: Current perception snapshot

    Returns:
        SUCCESS if condition is found, FAILED otherwise
    """
    if not isinstance(condition, str) or not condition.strip() \
            or len(condition) > 2000:
        return _invalid("verify", "", "condition")
    contains = getattr(world_state, "contains_text", None)
    try:
        found = contains(condition) is True \
            if callable(contains) else False
    except Exception:
        found = False
    if found:
        return ActionResult.success(
            action="verify",
            target=condition,
            message=f"Condition met: '{condition}' found in current state",
            evidence=ActionEvidence(
                state_changed=False,
                text_appeared=condition,
            ),
        )
    else:
        return ActionResult.failed(
            action="verify",
            target=condition,
            error=f"Condition not met: '{condition}' not found in current state",
            error_category="verification_failed",
            repair_hints=["wait_for_condition", "re_observe", "scroll_to_element"],
        )


# ===========================================================================
# TOOL REGISTRY INTEGRATION
# ===========================================================================


def register_primitives(registry) -> None:
    """Register universal primitives with the Tool_Registry.

    These replace environment-specific tools as the preferred
    composable implementations for interaction capabilities.
    Priority 10 ensures they're preferred over environment-specific tools.
    """
    from friday.tools.registry import Tool, ToolCapability

    registry.register(Tool(
        name="universal.click",
        description="Click a target element (environment-agnostic)",
        capabilities=[ToolCapability.CLICK_ELEMENT],
        environment="any",
        priority=10,
        handler=click,
    ))
    registry.register(Tool(
        name="universal.type_text",
        description="Type text into focused element (environment-agnostic)",
        capabilities=[ToolCapability.TYPE_TEXT],
        environment="any",
        priority=10,
        handler=type_text,
    ))
    registry.register(Tool(
        name="universal.scroll",
        description="Scroll in any environment",
        capabilities=[ToolCapability.SCROLL],
        environment="any",
        priority=10,
        handler=scroll,
    ))
    registry.register(Tool(
        name="universal.switch_window",
        description="Switch to a window (environment-agnostic)",
        capabilities=[ToolCapability.SWITCH_WINDOW],
        environment="any",
        priority=10,
        handler=switch_window,
    ))
    registry.register(Tool(
        name="universal.verify",
        description="Verify a condition in the current environment",
        capabilities=[ToolCapability.VERIFY_RESULT],
        environment="any",
        priority=10,
        handler=verify,
    ))
    registry.register(Tool(
        name="universal.observe",
        description="Observe current environment state",
        capabilities=[ToolCapability.READ_SCREEN],
        environment="any",
        priority=10,
        handler=observe,
    ))
    registry.register(Tool(
        name="universal.navigate",
        description="Navigate the browser to a URL (environment-agnostic)",
        capabilities=[ToolCapability.NAVIGATE_URL],
        environment="any",
        priority=10,
        handler=navigate,
    ))
