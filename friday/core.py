"""FRIDAY Core Engine — the Observe → Act → Verify loop.

This is the central coordination layer that ties together:
- Perception (WorldState from multiple sources)
- Actions (execute with ActionResult contract)
- Verification (confirm outcomes via state diff)
- Learning (record successful patterns)

The engine ensures NO action returns unverified success.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace as _dc_replace
from typing import Any, Callable, Dict, Optional

from friday.exc_note import exc_note as _exc_note

from friday.actions.result import ActionResult, ActionStatus, ActionTimer
from friday.perception.world_state import WorldState, WorldStateBuilder
from friday.perception.screen import ScreenCapture
from friday.perception.desktop import DesktopPerception
from friday.perception.browser import BrowserPerception
from friday.perception.priority import PerceptionResolver
from friday.verification.verifier import ActionVerifier, VerificationVerdict


def _safe_raw(value: Any) -> Optional[str]:
    """Bounded, redacted raw-result note; a hostile __str__
    or a secret in the result must not crash/leak post-action."""
    try:
        if not value:
            return None
    except Exception:
        pass
    try:
        from friday.browser_unknown import _bounded_note
        return _bounded_note(value, limit=200)
    except Exception:
        return f"{type(value).__name__} (unprintable)"


_VERDICT_KEYS = ("ok", "success", "verified", "approved",
                 "completed", "succeeded", "done")
_FAILURE_STATUSES = (
    "failed", "failure", "error", "errored", "timeout",
    "timed_out", "cancelled", "canceled", "denied", "blocked",
    "partial", "partial_success", "unverified", "not_verified",
    "skipped", "aborted", "rejected",
    # Unknown/incomplete/pending beside ok=True is a
    # contradictory verdict, not a completed outcome.
    "unknown", "incomplete", "pending", "queued", "running",
    "in_progress", "not_done", "truncated")


def _error_present(error: Any) -> bool:
    if error is True:
        return True
    if isinstance(error, str):
        return bool(error.strip())
    if isinstance(error, (list, tuple, set, dict)):
        return bool(error)
    if isinstance(error, bool) or error is None:
        return False
    if isinstance(error, (int, float)):
        return error != 0
    if callable(error):
        return False
    # An exception/object in the error slot is an error.
    return True


def _code_present(value: Any) -> bool:
    """Non-zero exit/return/error code is a failure verdict."""
    return isinstance(value, int) \
        and not isinstance(value, bool) and value != 0


def _status_is_failure(status: str) -> bool:
    # "failed: <reason>", "partial-success", "timed-out" and
    # "failed_retry" are the same failure words with detail /
    # separator spellings, for dict and object verdicts alike.
    word = status.strip().lower().replace("-", "_")
    head = word.split(":", 1)[0].split(" ", 1)[0]
    return word in _FAILURE_STATUSES or head in _FAILURE_STATUSES \
        or any(head.startswith(f + "_") for f in _FAILURE_STATUSES)


def _simulated_marker(value: Any) -> bool:
    """True when a result/metadata mapping says the action was
    only simulated (dry-run): nothing observably happened, so
    ambient desktop churn must never verify it as done.  On a
    real Windows desktop the screenshot/cursor hash changes
    between snapshots on its own (win4); a simulated launch
    riding that change was reported 'completed successfully'."""
    if not isinstance(value, dict):
        return False
    for key, item in value.items():
        if not isinstance(key, str):
            continue
        canon = re.sub(r"[^a-z0-9]", "", key.lower())
        if canon in ("simulated", "dryrun") and item is True:
            return True
        if canon in ("metadata", "raw", "evidence") and \
                _simulated_marker(item):
            return True
    return False


# Failure/simulated-headed dispatch strings: the bridge's
# simple-action lane reports outcomes as text ("Failed: ...",
# "Not executed: ...", "[DRY-RUN] Would launch ...",
# "Opened ... (unconfirmed)").  Head-anchored so a success
# message merely mentioning a failure later is untouched.
_FAILURE_STRING_RE = re.compile(
    r"^\s*(?:\[dry[- ]run\]|dry[- ]run\b|simulated\b|"
    r"failed\b|failure\b|not executed\b|action failed\b|"
    r"action needs repair\b|unverified\b|error\s*[:\-])"
    r"|\boutcome unknown\b|\(unconfirmed\)\s*$",
    re.IGNORECASE)


def _explicit_failure(raw: Any) -> bool:
    """True when the action's own return verdict is failure:
    bare False, a dict/object whose verdict field (ok/success/
    verified/approved/completed/succeeded/done) is present and
    not exactly True, a failure status, a non-empty error(s),
    a failed ActionResult, a simulated/dry-run result (nothing
    actually ran), or a failure-headed outcome string."""
    if raw is False:
        return True
    if isinstance(raw, str):
        return bool(_FAILURE_STRING_RE.search(raw[:2000]))
    if isinstance(raw, ActionResult):
        if raw.is_success is not True:
            return True
        if _simulated_marker(getattr(raw, "metadata", None)):
            return True
        evidence = getattr(raw, "evidence", None)
        return _simulated_marker(
            getattr(evidence, "raw", None))
    if isinstance(raw, dict):
        try:
            # Alias spellings (OK, settleError-style camelCase)
            # are the same verdict fields; exact-key-only
            # reading let OK=False ride beside a clean result.
            from friday.browser_unknown import _canonical_result
            if _simulated_marker(raw):
                return True
            raw = _canonical_result(raw)
            if _simulated_marker(raw):
                return True
            if any(key in raw and raw[key] is not True
                   for key in _VERDICT_KEYS):
                return True
            if raw.get("truncated") is True:
                return True
            if any(_code_present(raw.get(key)) for key in (
                    "exit_code", "returncode", "error_code")):
                return True
            for key in ("http_status", "status_code"):
                code = raw.get(key)
                if key in raw and not (
                        type(code) is int and 100 <= code < 400):
                    return True
            status = raw.get("status")
            if status is False or _code_present(status):
                return True
            if isinstance(status, str):
                if _status_is_failure(status):
                    return True
            return _error_present(raw.get("error")) or \
                _error_present(raw.get("errors"))
        except Exception:  # noqa: BLE001 - corrupt verdict
            return True
    # Check every verdict attribute present: ok=True beside
    # verified=False (or a failed status/error) is a failure,
    # not whichever attribute happens to be read first.
    for attr in _VERDICT_KEYS:
        if hasattr(raw, attr):
            try:
                value = getattr(raw, attr)
            except Exception:  # noqa: BLE001 - corrupt verdict
                return True
            if callable(value):
                # A verdict method is a verdict: ok() returning
                # False (or raising) is failure, not a field to
                # skip on the way to success.
                try:
                    value = value()
                except Exception:
                    return True
            if value is not True:
                return True
    try:
        if getattr(raw, "simulated", None) is True or \
                getattr(raw, "dry_run", None) is True or \
                _simulated_marker(
                    getattr(raw, "metadata", None)):
            return True
        if getattr(raw, "truncated", None) is True:
            return True
        if any(_code_present(getattr(raw, key, None))
               for key in ("exit_code", "returncode",
                           "error_code")):
            return True
        status = getattr(raw, "status", None)
        if status is False or _code_present(status):
            return True
        if isinstance(status, str) and _status_is_failure(status):
            return True
        return _error_present(getattr(raw, "error", None)) or \
            _error_present(getattr(raw, "errors", None))
    except Exception:  # noqa: BLE001 - corrupt verdict
        return True


@dataclass
class EngineConfig:
    """Configuration for the FRIDAY cognitive engine."""

    verify_all_actions: bool = True
    max_repair_attempts: int = 3
    perception_timeout_ms: float = 2000.0
    allow_unverified_success: bool = False  # When False, unverified = needs_repair


class FridayEngine:
    """Core cognitive engine implementing the Observe → Act → Verify loop.

    This is the single entry point for all automation in FRIDAY.
    Every action goes through this engine to ensure verification.

    Usage:
        engine = FridayEngine(state_cache=awareness_controller.state_cache)

        # Execute an action with full verification
        result = engine.execute_verified(
            action_fn=lambda: automation.click(element),
            action_type="click",
            target="Submit button",
        )

        if result.verified:
            print("Action confirmed successful")
        elif result.needs_repair:
            print(f"Needs repair: {result.repair_hints}")
    """

    @staticmethod
    def _sanitise_config(config: Optional[EngineConfig]
                         ) -> EngineConfig:
        """Corrupt config fails safe, never permissive.

        A settings round-trip can hand back "false" strings:
        truthiness would read allow_unverified_success="false"
        as permission for unverified success, and an unbounded
        max_repair_attempts would re-run a consequential action
        without limit.  Only real bools count; repair attempts
        clamp to 1..10; the perception timeout stays finite.
        """
        cfg = config if isinstance(config, EngineConfig) \
            else EngineConfig()
        verify = cfg.verify_all_actions \
            if isinstance(cfg.verify_all_actions, bool) else True
        allow = cfg.allow_unverified_success \
            if isinstance(cfg.allow_unverified_success, bool) \
            else False
        attempts = cfg.max_repair_attempts
        if isinstance(attempts, bool) \
                or not isinstance(attempts, int):
            attempts = 3
        attempts = max(1, min(attempts, 10))
        timeout = cfg.perception_timeout_ms
        try:
            timeout_value = float(timeout)
        except (TypeError, ValueError, OverflowError):
            timeout_value = float("nan")
        if isinstance(timeout, bool) or not isinstance(
                timeout, (int, float)) \
                or not math.isfinite(timeout_value) \
                or timeout_value <= 0:
            timeout_value = 2000.0
        return _dc_replace(
            cfg, verify_all_actions=verify,
            allow_unverified_success=allow,
            max_repair_attempts=attempts,
            perception_timeout_ms=min(timeout_value, 60000.0))

    def __init__(
        self,
        state_cache=None,
        config: Optional[EngineConfig] = None,
    ) -> None:
        self._config = self._sanitise_config(config)
        self._screen = ScreenCapture()
        self._desktop = DesktopPerception(state_cache=state_cache)
        self._browser = BrowserPerception(state_cache=state_cache)
        self._verifier = ActionVerifier()
        self._resolver = PerceptionResolver()
        self._state_cache = state_cache
        # Last browser-perception unknown diagnostic (summary
        # unreadable / elements dropped), for perceive_as_dict.
        self._browser_unknown = None
        self._browser_dropped_elements = 0

    @property
    def verifier(self) -> ActionVerifier:
        """Access the action verifier (for custom strategies)."""
        return self._verifier

    @property
    def resolver(self) -> PerceptionResolver:
        """Access the perception resolver (semantic-first element resolution)."""
        return self._resolver

    def perceive_as_dict(self) -> dict:
        """Perceive and return the WorldState as an API-friendly dict.

        Includes semantic_coverage (how much perception is semantic vs visual).
        Used by the /api/worldstate endpoint and debugging.
        """
        state = self.perceive()
        summary = state.to_summary()
        try:
            quality = self._resolver.get_perception_quality(state)
            summary["semantic_coverage"] = quality.get("semantic_coverage", 0.0)
        except Exception as exc:
            # Unknown coverage is not measured 0% coverage.
            summary["semantic_coverage"] = None
            summary["semantic_coverage_error"] = type(exc).__name__
        # Browser unknown-vs-empty: an unreadable summary is not a
        # connected browser with zero elements, and dropped elements
        # make the element list partial, not complete.
        summary["browser_connected"] = state.browser_connected
        summary["browser_unknown"] = self._browser_unknown
        summary["browser_dropped_elements"] = (
            self._browser_dropped_elements)
        # Normalize cursor to list for JSON
        cursor = summary.get("cursor")
        if isinstance(cursor, tuple):
            summary["cursor"] = list(cursor)
        return summary

    def perceive(self) -> WorldState:
        """Build a fresh WorldState from all available perception sources.

        This is the 'Observe' step. Call before any action.

        Returns:
            Current WorldState snapshot
        """
        builder = WorldStateBuilder()

        # Desktop perception
        window = self._desktop.get_active_window()
        if window:
            builder.set_window_info(window)

        cursor = self._desktop.get_cursor_position()
        builder.set_cursor_position(*cursor)

        elements = self._desktop.get_ui_elements()
        if elements:
            builder.add_ui_elements(elements)

        focused = self._desktop.get_focused_element()
        if focused:
            builder.set_focused_element(focused)

        # Screen capture (hash only for speed)
        screen_hash = self._screen.grab_hash_only()
        if screen_hash:
            builder.set_screenshot_hash(screen_hash)

        # Browser perception.  ``connected`` only probes summary
        # presence; each getter re-reads it.  If the summary became
        # unreadable (summary_known False), the None/[] shapes are
        # UNKNOWN, not a connected browser on an empty page.
        self._browser_unknown = None
        self._browser_dropped_elements = 0
        if self._browser.connected:
            # Capture last_error after EACH getter: a clean later
            # read clears it, so checking only at the end would
            # erase an earlier field partial (url/title) and a
            # bbox-only partial with nothing dropped.
            notes = []

            def _capture():
                err = getattr(self._browser, "last_error", None)
                if err:
                    from friday.browser_unknown import _bounded_note
                    note = _bounded_note(err)
                    if note and note not in notes:
                        notes.append(note)

            url = self._browser.get_current_url()
            _capture()
            title = self._browser.get_page_title()
            _capture()
            browser_elements = self._browser.get_visible_elements()
            _capture()
            if getattr(self._browser, "summary_known", True) is not True:
                self._browser_unknown = (
                    "; ".join(notes) or "browser summary unknown")
                builder.set_browser_state(
                    url=None, title=None, elements=[],
                    connected=False,
                )
            else:
                dropped = getattr(
                    self._browser, "dropped_elements", 0)
                if isinstance(dropped, bool) or not isinstance(
                        dropped, int) or dropped < 0:
                    self._browser_dropped_elements = 0
                    if dropped:
                        notes.append(
                            "dropped element count unknown")
                else:
                    self._browser_dropped_elements = dropped
                if self._browser_dropped_elements:
                    notes.append(
                        f"{self._browser_dropped_elements} browser "
                        "element(s) dropped as unconvertible; element "
                        "list is partial")
                if notes:
                    self._browser_unknown = "; ".join(
                        dict.fromkeys(notes))
                builder.set_browser_state(
                    url=url,
                    title=title,
                    elements=browser_elements,
                    connected=True,
                )
        elif getattr(self._browser, "last_error", None):
            from friday.browser_unknown import _bounded_note
            self._browser_unknown = _bounded_note(
                self._browser.last_error)

        return builder.build()

    def execute_verified(
        self,
        action_fn: Callable[[], Any],
        action_type: str,
        target: str = "",
        expected: Optional[Dict[str, Any]] = None,
        skip_perception: bool = False,
    ) -> ActionResult:
        """Execute an action with full perception → verification loop.

        1. Capture WorldState BEFORE
        2. Execute the action
        3. Capture WorldState AFTER
        4. Verify the outcome
        5. Return verified ActionResult

        Args:
            action_fn: Callable that performs the action (returns any)
            action_type: Type of action for verification strategy selection
            target: What the action targets (for logging/verification)
            expected: Optional expected postconditions
            skip_perception: Skip before/after perception (for testing)

        Returns:
            ActionResult with verification evidence
        """
        skip_perception = skip_perception is True
        with ActionTimer() as timer:
            # OBSERVE (before)
            before_state = None
            before_error = None
            if not skip_perception:
                try:
                    before_state = self.perceive()
                except Exception as exc:
                    before_error = type(exc).__name__
            if before_error is not None:
                # Blind execution is not a fallback: without a
                # before-state the action's preconditions and
                # outcome are both unknown, so do not run it.
                return ActionResult(
                    status=ActionStatus.NEEDS_REPAIR,
                    action_type=action_type, target=target,
                    message=(f"{action_type} not executed: "
                             f"perception failed before acting "
                             f"({before_error})"),
                    error=f"perception_unavailable:{before_error}",
                    error_category="perception_unavailable",
                    repair_hints=["retry_perception",
                                  "check_preconditions"],
                    started_at=timer.started_at,
                    completed_at=timer.completed_at,
                    duration_ms=timer.duration_ms,
                    metadata={"executed": False,
                              "perception_error": before_error})

            # ACT
            action_error = None
            action_raw_result = None
            try:
                action_raw_result = action_fn()
            except Exception as exc:
                action_error = _exc_note(exc)
            if action_error is None and _explicit_failure(
                    action_raw_result):
                # An explicit False / ok-not-True return is a
                # failure verdict from the action itself;
                # perception or skipped verification must not
                # relabel it success.
                action_error = (
                    "action reported failure: "
                    + str(_safe_raw(action_raw_result)
                          or type(action_raw_result).__name__))

        # Handle action failure
        if action_error:
            return ActionResult.failed(
                action=action_type,
                error=action_error,
                target=target,
                error_category="action_exception",
                repair_hints=["retry", "check_preconditions"],
                started_at=timer.started_at,
                duration_ms=timer.duration_ms,
            )

        # OBSERVE (after)
        after_state = None
        after_error = None
        after_poll_timed_out = False
        if not skip_perception and before_state is not None:
            try:
                # Poll perceive+verify until VERIFIED within the
                # old fixed 0.1s settle deadline: early exit when
                # the outcome is already measurable, same worst
                # case, and the final snapshot is never earlier
                # than the old settle when unverified.
                from friday.polling import poll_until

                def _check_after():
                    state = self.perceive()
                    if self._config.verify_all_actions:
                        verdict = self._verifier.verify(
                            action_type, target, before_state,
                            state, expected).verdict
                        return (verdict
                                == VerificationVerdict.VERIFIED), state
                    return (state.state_hash
                            != before_state.state_hash), state

                _outcome = poll_until(
                    _check_after, timeout_s=0.1, interval_s=0.02)
                after_state = _outcome.value
                # A settle timeout is evidence the outcome was
                # NOT observed in budget; it rides the result
                # metadata instead of being dropped (poll14).
                # Verification below still decides success.
                after_poll_timed_out = _outcome.timed_out
            except Exception as exc:
                after_error = type(exc).__name__
        if after_error is not None:
            # The action landed but its outcome is unknown:
            # never unverified success (unless explicitly
            # configured) and never an automatic retry, which
            # could duplicate a consequential action.
            if self._config.allow_unverified_success:
                return ActionResult.success(
                    action=action_type, target=target,
                    message=(f"{action_type} executed but "
                             f"unverified: perception failed "
                             f"after acting ({after_error})"),
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                    metadata={"executed": True, "verified": False,
                              "do_not_retry": True,
                              "perception_error": after_error})
            return ActionResult(
                status=ActionStatus.NEEDS_REPAIR,
                action_type=action_type, target=target,
                message=(f"{action_type} executed but outcome "
                         f"unknown: perception failed after "
                         f"acting ({after_error}); do not retry "
                         f"blindly"),
                error=f"perception_unavailable:{after_error}",
                error_category="outcome_unknown",
                repair_hints=["reobserve_before_retry"],
                started_at=timer.started_at,
                completed_at=timer.completed_at,
                duration_ms=timer.duration_ms,
                metadata={"executed": True, "verified": False,
                          "do_not_retry": True,
                          "perception_error": after_error})

        # VERIFY
        if before_state is not None and after_state is not None \
                and self._config.verify_all_actions:
            verification = self._verifier.verify(
                action_type=action_type,
                target=target,
                before=before_state,
                after=after_state,
                expected=expected,
            )

            if verification.verdict == VerificationVerdict.VERIFIED:
                return ActionResult.success(
                    action=action_type,
                    target=target,
                    evidence=verification.evidence,
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                    metadata={"raw_result": _safe_raw(action_raw_result),
                              "settle_timed_out": after_poll_timed_out},
                )
            elif verification.verdict == VerificationVerdict.FAILED:
                return ActionResult.failed(
                    action=action_type,
                    error=verification.reason,
                    target=target,
                    error_category="verification_failed",
                    repair_hints=verification.repair_hints,
                    evidence=verification.evidence,
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )
            else:
                # UNVERIFIED or INCONCLUSIVE
                if self._config.allow_unverified_success:
                    return ActionResult.success(
                        action=action_type,
                        target=target,
                        evidence=verification.evidence,
                        started_at=timer.started_at,
                        duration_ms=timer.duration_ms,
                    )
                else:
                    result = ActionResult(
                        status=ActionStatus.NEEDS_REPAIR,
                        action_type=action_type,
                        target=target,
                        message=f"{action_type} completed but unverified: {verification.reason}",
                        evidence=verification.evidence,
                        error=verification.reason,
                        repair_hints=verification.repair_hints,
                        started_at=timer.started_at,
                        completed_at=timer.completed_at,
                        duration_ms=timer.duration_ms,
                        metadata={"settle_timed_out":
                                  after_poll_timed_out},
                    )
                    return result

        # Verification was explicitly skipped/disabled by the
        # caller or config: report execution honestly as
        # unverified, never as perception-backed success.
        why = ("perception skipped by caller" if skip_perception
               else "verification disabled by config")
        return ActionResult.success(
            action=action_type,
            target=target,
            message=f"{action_type} completed unverified ({why})",
            started_at=timer.started_at,
            duration_ms=timer.duration_ms,
            metadata={"executed": True, "verified": False,
                      "settle_timed_out": after_poll_timed_out,
                      "raw_result": _safe_raw(action_raw_result)},
        )

    def execute_with_repair(
        self,
        action_fn: Callable[[], Any],
        action_type: str,
        target: str = "",
        expected: Optional[Dict[str, Any]] = None,
        repair_fn: Optional[Callable[[ActionResult], Any]] = None,
    ) -> ActionResult:
        """Execute an action with automatic repair on failure.

        Tries the action up to max_repair_attempts times,
        calling repair_fn between attempts if provided.

        Args:
            action_fn: Action to execute
            action_type: Type of action
            target: Action target
            expected: Expected postconditions
            repair_fn: Optional function to call with failed result before retry

        Returns:
            Final ActionResult (success or last failure)
        """
        last_result = None

        for attempt in range(self._config.max_repair_attempts):
            result = self.execute_verified(
                action_fn=action_fn,
                action_type=action_type,
                target=target,
                expected=expected,
            )

            if result.is_success is True \
                    and result.verified is True:
                return result

            last_result = result

            if result.needs_repair is not True:
                return result  # Hard failure, don't retry
            if (result.metadata or {}).get("do_not_retry"):
                # Outcome unknown: re-running could duplicate a
                # landed consequential action.
                return result

            # Attempt repair
            if callable(repair_fn) and attempt < self._config.max_repair_attempts - 1:
                try:
                    repair_raw = repair_fn(result)
                    if _explicit_failure(repair_raw):
                        # A repair that reports failure did not
                        # restore preconditions; retrying blind
                        # could duplicate the action.
                        result.metadata = {
                            **(result.metadata or {}),
                            "repair_error": "repair reported failure",
                            "do_not_retry": True}
                        result.message = (
                            f"{result.message}; repair reported "
                            "failure, not retrying")
                        return result
                except Exception as exc:
                    # A failed repair means preconditions were
                    # not restored; retrying blind is unsafe.
                    result.metadata = {
                        **(result.metadata or {}),
                        "repair_error": type(exc).__name__,
                        "do_not_retry": True}
                    result.message = (
                        f"{result.message}; repair failed "
                        f"({type(exc).__name__}), not retrying")
                    return result

        return last_result or ActionResult.failed(
            action=action_type,
            error="Max repair attempts exceeded",
            target=target,
        )
