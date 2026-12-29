"""Bridge — connects the new friday/ architecture to the existing runtime.

This is the integration layer that allows the existing main.py and
AssistantOrchestrator to use the new FRIDAY architecture without
requiring a full rewrite.

The bridge:
1. Wraps existing AutomationServices with FridayEngine (verified actions)
2. Paste-key router adapter powers LLM calls
3. Routes via RequestRouter (JARVIS vs FRIDAY mode)
4. Legacy automation fallback retired (quarantine)

Usage in main.py:
    from friday.bridge import FridayBridge

    bridge = FridayBridge(
        automation_services=automation_services,
        state_cache=awareness_controller.state_cache,
        llm_callable=router_adapter.llm_callable(),
    )

    # Replace orchestrator.process_command with:
    result = bridge.process(command, wake_word=detected_wake_word)
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from friday.core import FridayEngine, EngineConfig
from friday.router.classifier import ComplexityLevel, RequestMode
from friday.router.request_router import RequestRouter
from friday.models.router import ModelCapability, ModelRouter
from friday.actions.result import ActionResult
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


def _redacted(value, limit):
    from friday.planner._constraints import redacted_bounded
    return redacted_bounded(value, limit)


def _run_async_bounded(coro_factory: Callable[[], Any], timeout: float = 45.0):
    """Run a coroutine synchronously under a hard timeout.

    Delegates to friday.bounded_async: dedicated worker loop
    (safe inside a running loop), factory created only in the
    worker, timeout genuinely bounds the caller, and a global
    slot cap stops blocking-timeout orphans piling up threads.
    """
    from friday.bounded_async import run_async_bounded
    return run_async_bounded(coro_factory, timeout=timeout)


@dataclass
class BridgeConfig:
    """Configuration for the bridge layer."""

    use_nvidia_primary: bool = True
    verify_actions: bool = True
    allow_unverified: bool = False
    # M12: opt-in kernel-backed execution for multi-step goals. When True, the
    # Operator is driven through the kernel's GoalExecutionRuntime (event log,
    # suspend/resume, memory sink) instead of inline. The env flag
    # FRIDAY_USE_KERNEL_EXECUTION=0 is an instant rollback kill switch (zero code
    # change, no redeploy).
    use_kernel_execution: bool = True

    def __post_init__(self):
        # String/number "booleans" from config files must not
        # enable consequential lanes: only exact True enables,
        # and verification defaults back ON when malformed.
        self.use_nvidia_primary = self.use_nvidia_primary is True
        self.verify_actions = self.verify_actions is not False
        self.allow_unverified = self.allow_unverified is True
        self.use_kernel_execution = self.use_kernel_execution is True


@dataclass
class BridgeResult:
    """Unified result from the bridge, regardless of mode."""

    response: str
    mode: RequestMode
    complexity: ComplexityLevel
    handled: bool = True
    action_result: Optional[ActionResult] = None
    metadata: Dict[str, Any] = None

    def __post_init__(self):
        # Only exact True is handled; non-string response /
        # non-dict metadata are malformed, not content.
        self.handled = self.handled is True
        self.response = self.response[:200000] \
            if isinstance(self.response, str) else ""
        if not isinstance(self.mode, RequestMode):
            try:
                self.mode = RequestMode(self.mode)
            except Exception:  # noqa: BLE001 - corrupt mode
                self.mode = RequestMode.JARVIS
        if not isinstance(self.complexity, ComplexityLevel):
            try:
                self.complexity = ComplexityLevel(self.complexity)
            except Exception:  # noqa: BLE001 - corrupt complexity
                self.complexity = ComplexityLevel.SIMPLE_ACTION
        self.metadata = dict(list(self.metadata.items())[:50]) \
            if isinstance(self.metadata, dict) else {}


def desktop_fallback_allowed(strategy) -> bool:
    """May a failed CDP attach degrade to generic desktop control?

    Generic desktop control drives whatever browser window is in
    the foreground. For a goal that needs the user's logged-in
    session, or one bound to the dedicated fallback profile, that
    could silently operate the wrong browser/profile, so the
    fallback is refused and the failure is reported honestly
    instead. (Rule ported from the retired
    friday.actions.browser_factory; the bridge is the singular
    production caller.)
    """
    if strategy is None:
        # Unknown strategy is not permission to drive whatever
        # browser/profile is in the foreground.
        return False
    # Only exact False on both flags allows the fallback; a
    # malformed "false" string is unknown, hence refused.
    return (getattr(strategy, "needs_user_session", None) is False
            and getattr(strategy, "is_dedicated_fallback", None)
            is False)


class FridayBridge:
    """Bridges new friday/ architecture to existing Jarvis runtime.

    Integrates:
    - RequestRouter (JARVIS/FRIDAY mode classification)
    - FridayEngine (perception + verification for actions)
    - ModelRouter (NVIDIA-first inference)
    - No legacy LLM fallback; paste-key router only
    """

    def __init__(
        self,
        automation_services=None,
        state_cache=None,
        llm_callable: Optional[Callable] = None,
        model_router: Optional[ModelRouter] = None,
        config: Optional[BridgeConfig] = None,
        kernel: Optional[Any] = None,
        memory: Optional[Any] = None,
        settings: Optional[Dict[str, Any]] = None,
        settings_provider: Optional[Callable] = None,
    ) -> None:
        # Legacy automation fallback is retired: singular
        # operator/conversation paths only.
        self._config = config or BridgeConfig()
        self._automation = automation_services
        self._state_cache = state_cache
        self._llm_callable = llm_callable
        self._model_router = model_router
        # M12: optional kernel collaborator. When present AND
        # config.use_kernel_execution is True, multi-step goals run through the
        # kernel's GoalExecutionRuntime; otherwise the legacy path is used.
        self._kernel = kernel
        # Optional memory, forwarded to the Operator so multi-step goals recall
        # prior context instead of starting from zero each time.
        self._memory = memory
        # Profile settings for browser-choice + executor. This
        # used to be read via getattr(self, "_profile_settings")
        # which nothing ever set, so the bridge always resolved
        # the browser with empty settings. Provider = live.
        self._settings_snapshot = settings
        self._settings_provider = settings_provider
        self._browser_controller = None
        self._browser_controller_key = None
        self._browser_lock = threading.Lock()
        self._last_browser_error = ""
        self.last_settings_error = ""

        # Initialize FRIDAY engine
        engine_config = EngineConfig(
            verify_all_actions=getattr(
                self._config, "verify_actions", True) is not False,
            allow_unverified_success=getattr(
                self._config, "allow_unverified", False) is True,
        )
        self._engine = FridayEngine(state_cache=state_cache, config=engine_config)

        # Initialize request router
        self._router = RequestRouter(
            jarvis_handler=self._handle_jarvis,
            friday_handler=self._handle_friday,
        )

    @property
    def _profile_settings(self) -> Optional[Dict[str, Any]]:
        if self._settings_provider is not None:
            try:
                live = self._settings_provider()
            except Exception as exc:
                # Stale snapshot could resurrect toggles the
                # user has since turned off: unknown settings
                # must not silently revert to boot values.
                self.last_settings_error = type(exc).__name__
                return None
            if isinstance(live, dict):
                self.last_settings_error = ""
                return dict(live)
            self.last_settings_error = "provider_returned_non_dict"
            return None
        return (dict(self._settings_snapshot)
                if isinstance(self._settings_snapshot, dict)
                else None)

    @property
    def engine(self) -> FridayEngine:
        """Access the FRIDAY engine directly."""
        return self._engine

    @property
    def router(self) -> RequestRouter:
        """Access the request router."""
        return self._router

    def process(
        self,
        command: str,
        wake_word: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> BridgeResult:
        """Process a user command through the full JARVIS/FRIDAY pipeline.

        This is the main entry point that replaces orchestrator.process_command().

        Args:
            command: User's command text
            wake_word: Detected wake word ("jarvis" or "friday")
            context: Optional context (memory, state)

        Returns:
            BridgeResult with response and action data
        """
        # Copy: never mutate the caller's context dict.
        ctx = dict(context) if isinstance(context, dict) else {}
        ctx["automation"] = self._automation
        ctx["state_cache"] = self._state_cache
        if not isinstance(command, str) or not command.strip():
            command = command if isinstance(command, str) else ""
        if len(command) > 20000:
            # Unbounded command text is a router/LLM DoS and
            # silently truncating it would execute a different
            # instruction than the one given. Refuse honestly.
            return BridgeResult(
                response="Not executed: command too long "
                         "(20000 character limit)",
                mode=RequestMode.JARVIS,
                complexity=ComplexityLevel.SIMPLE_ACTION,
                handled=False, metadata={})

        route_result = self._router.route(command, wake_word=wake_word, context=ctx)

        # Extract defensively AFTER execution: a malformed
        # route result must not raise here and lose an outcome
        # that may already have landed (caller retry would
        # duplicate it).
        response = getattr(route_result, "response", "")
        if not isinstance(response, str):
            # A non-string response is malformed, not content to
            # repr (which can echo secrets/objects).
            response = ""
        mode = getattr(route_result, "mode", RequestMode.JARVIS)
        if not isinstance(mode, RequestMode):
            try:
                mode = RequestMode(mode)
            except Exception:  # noqa: BLE001
                mode = RequestMode.JARVIS
        complexity = getattr(route_result, "complexity",
                             ComplexityLevel.SIMPLE_ACTION)
        if not isinstance(complexity, ComplexityLevel):
            try:
                complexity = ComplexityLevel(complexity)
            except Exception:  # noqa: BLE001
                complexity = ComplexityLevel.SIMPLE_ACTION
        classification = getattr(route_result, "classification", None)
        _reasoning = getattr(classification, "reasoning", "")
        try:
            from friday.planner._constraints import redacted_bounded
            reasoning = redacted_bounded(_reasoning, 1000)
        except Exception:  # noqa: BLE001
            reasoning = ""
        # An explicit handled=False/unknown from the router is
        # not overridden by a non-empty response string.
        _handled = getattr(route_result, "handled", None)
        from friday.planner._constraints import explicit_failure
        handled = _handled is True if _handled is not None else (
            bool(response.strip())
            and not response.strip().lower().startswith(
                ("not executed", "could not execute",
                 "action failed", "partial:", "outcome unknown"))
            and not explicit_failure(route_result))
        return BridgeResult(
            response=response,
            mode=mode,
            complexity=complexity,
            handled=handled,
            action_result=getattr(route_result, "action_result", None),
            metadata={
                "classification": {
                    "mode": mode.value,
                    "complexity": int(complexity),
                    "reasoning": reasoning,
                },
            },
        )

    def _handle_jarvis(self, text: str, context: Dict) -> str:
        """JARVIS mode handler — fast conversational response.

        Uses the model router (NVIDIA-first) for LLM calls.
        Prefers fast models for low latency.
        """
        # Try model router first (NVIDIA-primary). One bounded helper covers both
        # the "already inside an event loop" and "no loop" cases, so this no longer
        # blocks a caller's running loop (which stalled every async request for the
        # duration of the LLM call) and the timeout actually bounds the work.
        if self._model_router:
            try:
                response = _run_async_bounded(
                    lambda: self._model_router.complete(
                        text,
                        capability=ModelCapability.CONVERSATION,
                        max_tokens=512,
                        system_prompt=(
                            "You are JARVIS, a personal AI assistant. "
                            "Be concise, helpful, and conversational. "
                            "Do not perform actions — only discuss, explain, and advise."
                        ),
                    ),
                    timeout=45.0,
                )
                _text = getattr(response, "text", None)
                _ok = getattr(response, "ok", None)
                _finish = getattr(response, "finish_reason", None)
                from friday.planner._constraints import \
                    explicit_failure
                if isinstance(_text, str) and _text.strip() \
                        and (_ok is None or _ok is True) \
                        and not explicit_failure(
                            response, ignore=("verified",)) \
                        and _finish not in ("length", "content_filter",
                                            "error"):
                    return _redacted(_text, 200000)
                logger.warning("model router returned empty/non-text")
                # fall through to legacy callable
            except Exception as exc:  # noqa: BLE001 — degrade to the legacy path
                # Observable degradation: the router failed, so fall through to the
                # legacy callable below instead of silently swallowing the reason.
                logger.warning("model router completion failed, using legacy LLM: %s", exc_note(exc))

        # Legacy fallback
        if self._llm_callable:
            try:
                _out = self._llm_callable(text)
                # A conversational reply can echo a secret the
                # user pasted; every other bridge lane redacts
                # before returning, this one must too.
                return _redacted(_out, 200000) \
                    if isinstance(_out, str) and _out.strip() \
                    else "I couldn't produce a response."
            except Exception as exc:
                # Type only: exception text can carry secrets.
                return f"I encountered an error ({type(exc).__name__})."

        return "I'm ready to help, but no language model is configured."

    def _handle_friday(
        self, text: str, context: Dict, complexity: ComplexityLevel
    ) -> Any:
        """FRIDAY mode handler — agent execution with verification.

        Routes based on complexity:
        - Level 1: Direct action via engine
        - Level 2: Mini plan via existing planner
        - Level 3: Full cognitive loop
        """
        if not isinstance(context, dict):
            context = {}
        automation = context.get("automation")

        # M12: opt-in kernel-backed execution for multi-step / complex goals.
        # Default (flag off or no kernel) keeps the exact legacy Operator path.
        kernel_execution = (
            getattr(self._config, "use_kernel_execution", False) is True
            and self._kernel is not None
        )

        if complexity == ComplexityLevel.SIMPLE_ACTION:
            return self._execute_simple_action(text, automation)
        elif complexity == ComplexityLevel.MULTI_STEP:
            if kernel_execution:
                return self._execute_via_kernel(text)
            return self._execute_multi_step(text, automation)
        elif complexity == ComplexityLevel.COMPLEX_GOAL:
            if kernel_execution:
                return self._execute_via_kernel(text)
            return self._execute_complex_goal(text, automation)

        # Unknown complexity is not permission to run a simple
        # action: refuse honestly instead of executing.
        return (f"Not executed: unknown complexity "
                f"{complexity!r} for this request")

    def _execute_via_kernel(self, text: str) -> str:
        """M12: run a multi-step goal through the kernel's GoalExecutionRuntime.

        Submits the goal, awaits the ``goal.completed`` / ``goal.failed``
        lifecycle event, and formats the same style of human-readable string the
        legacy path returns. Falls back to the legacy Operator path when no
        kernel is wired (never raises, never returns None).
        """
        if self._kernel is None:
            return self._execute_multi_step(text, None)

        # Buffer every lifecycle event, then select ONLY the
        # one whose goal_id matches this submission: another
        # goal's completion must never be claimed as ours.
        captured: list = []

        def _capture(event) -> None:
            payload = getattr(event, "payload", None)
            if isinstance(payload, dict) and len(captured) < 50:
                captured.append({
                    "event_type": getattr(event, "event_type", ""),
                    "payload": dict(payload)})

        subscription_ids = []
        try:
            for _pattern in ("goal.completed", "goal.failed"):
                _sid = self._kernel.subscribe(_pattern, _capture)
                if not _sid:
                    # Not actually subscribed: submitting would
                    # execute with no way to learn the outcome.
                    raise RuntimeError("kernel subscribe failed")
                subscription_ids.append(_sid)
        except Exception:  # noqa: BLE001 - nothing submitted yet
            self._unsubscribe_kernel(subscription_ids)
            # Wiring failed before submission: legacy path is
            # safe, the goal cannot have run.
            return self._execute_multi_step(text, None)
        try:
            goal_id = self._kernel.submit_goal(text)
        except Exception as exc:  # noqa: BLE001
            # Submission may have executed (synchronous runtime)
            # before raising: re-running via legacy could
            # duplicate side effects. Outcome unknown.
            return (f"Partial: kernel goal outcome unknown "
                    f"({type(exc).__name__}); not "
                    f"re-running via the legacy path to avoid "
                    f"duplicate execution")
        finally:
            # Subscriptions are per-call: leaving them installed
            # leaks a closure per goal and replays every future
            # lifecycle event into stale holders.
            self._unsubscribe_kernel(subscription_ids)
        _matching = [c for c in captured
                     if isinstance(goal_id, str)
                     and c["payload"].get("goal_id") == goal_id]
        if len({c["event_type"] for c in _matching}) > 1:
            # Both completed and failed for one goal: outcome
            # is contradictory, never claimed either way.
            return ("Partial: kernel goal outcome was "
                    "contradictory (completed and failed events); "
                    "not re-running to avoid duplicate execution")
        outcome_holder = _matching[0] if _matching else None
        if outcome_holder is None:
            # Submitted but no matching lifecycle event: the
            # goal may have run; legacy re-run could duplicate.
            return ("Partial: kernel goal submitted but its "
                    "outcome is unknown (no matching lifecycle "
                    "event); not re-running via the legacy path "
                    "to avoid duplicate execution")

        payload = outcome_holder.get("payload", {})
        if not isinstance(payload, dict):
            payload = {}
        if outcome_holder.get("event_type") == "goal.completed":
            from friday.planner._constraints import explicit_failure
            if payload.get("completed") is not True or \
                    explicit_failure(payload):
                # Lifecycle event contradicts its own payload:
                # outcome unknown, never claimed completed.
                return ("Partial: kernel goal completion was "
                        "contradictory/unverified; not re-running "
                        "to avoid duplicate execution")
            _summary = payload.get("summary", "")
            summary = _summary[:4000] if isinstance(_summary, str) \
                and _summary.strip() else "Done."
            try:
                from friday.secrets_text import redact as _redact
                summary = _redact(summary)
            except Exception:  # noqa: BLE001
                summary = "Done."
            msg = f"Completed: {summary}"
            _files = payload.get("created_files")
            try:
                files = [_redacted(f, 1000) for f in _files[:200]
                         if isinstance(f, str)] \
                    if isinstance(_files, (list, tuple)) else []
            except Exception:  # noqa: BLE001
                files = []
            if files:
                msg += f"\n\nFiles: {', '.join(files[:20])}"
            return msg
        _err = payload.get("error", "")
        if isinstance(_err, str) and _err:
            try:
                from friday.secrets_text import redact as _redact
                _err = _redacted(_err, 1000)
            except Exception:  # noqa: BLE001
                _err = "goal did not complete"
        else:
            _err = "goal did not complete"
        return f"Partial: {_err}"

    def _unsubscribe_kernel(self, subscription_ids) -> None:
        unsubscribe = getattr(self._kernel, "unsubscribe", None)
        if not callable(unsubscribe):
            return
        for sid in subscription_ids:
            if sid is None:
                continue
            try:
                _unsub = unsubscribe(sid)
                if _unsub is not True and _unsub is not None:
                    logger.warning("kernel unsubscribe failed")
            except Exception:  # noqa: BLE001
                logger.warning("kernel unsubscribe failed")

    def _execute_simple_action(self, text: str, automation) -> Any:
        """Level 1: Single action with verification.

        Uses SystemActions (our new action layer) which doesn't require
        legacy AutomationServices. Falls back to legacy only for complex actions.
        """
        # Use FridayEngine for verified execution with SystemActions
        def action_fn():
            return self._dispatch_to_automation(text, automation)

        result = self._engine.execute_verified(
            action_fn=action_fn,
            action_type=self._infer_action_type(text),
            target=text,
        )

        def _safe(value):
            if not isinstance(value, str) or not value.strip():
                return ""
            from friday.planner._constraints import redacted_bounded
            return redacted_bounded(value, 1000)
        from friday.planner._constraints import explicit_failure
        if getattr(result, "is_success", None) is True and \
                not explicit_failure(
                    result, ignore=("truncated", "verified")):
            return _safe(getattr(result, "message", "")) or "Done."
        elif getattr(result, "needs_repair", None) is True:
            # The action may have partially landed; re-running
            # it through a legacy lane could duplicate a
            # consequential effect. Report, never replay.
            return ("Action needs repair: "
                    + (_safe(getattr(result, "error", ""))
                       or "unverified"))
        else:
            return ("Action failed: "
                    + (_safe(getattr(result, "error", ""))
                       or "unverified"))

    def _execute_multi_step(self, text: str, automation) -> str:
        """Level 2-3: Closed-loop General Operator (ADR-021).

        Requirements Discovery → Plan → Execute → Verify → Replan.
        No workflows. Reasons about what must be true, then composes
        capabilities and self-corrects until requirements are met.
        """
        from friday.operator import Operator
        from friday.actions.browser_strategy import resolve_browser_strategy, BrowserMode

        # Decide HOW to operate the browser for THIS goal (goal-aware).
        strategy = resolve_browser_strategy(goal_text=text)

        controller = None
        if getattr(strategy, "uses_cdp", False) is True:
            controller = self._get_browser_controller(strategy=strategy)
            if controller is None:
                if not desktop_fallback_allowed(strategy):
                    # Never substitute generic desktop control for a
                    # logged-in-profile goal: it drives whatever
                    # window is foreground, which may be the wrong
                    # browser/profile. Fail honestly instead.
                    detail = getattr(self, "_last_browser_error", "")
                    return (
                        "Partial: could not attach to your real "
                        "Chrome profile for this goal, so I did not "
                        "fall back to generic desktop control (that "
                        "could drive the wrong browser or profile). "
                        "Open Chrome, or allow remote debugging at "
                        "chrome://inspect/#remote-debugging, then "
                        "retry."
                        + (f" Detail: {detail}" if detail else ""))
                # CDP is an optimization only for goals that do not
                # need a specific session: fall back to the desktop
                # pipeline (browser as a generic desktop app).
                strategy = strategy.__class__(
                    mode=BrowserMode.DESKTOP_CONTROL,
                    reason="CDP optimization unavailable — using the desktop "
                           "pipeline (browser as a generic desktop app)",
                    needs_user_session=strategy.needs_user_session,
                    profile_display_name=strategy.profile_display_name,
                )

        # DESKTOP_CONTROL: operate the active browser window like a human
        # (keyboard + mouse over the fused perception stack), browser-agnostic.
        if getattr(strategy, "uses_desktop", False) is True:
            try:
                from friday.actions.desktop_browser import DesktopBrowserController
                dctrl = DesktopBrowserController()
                if getattr(dctrl, "available", False) is True \
                        and dctrl.start() is True:
                    controller = dctrl
                    # Success supersedes any stale browser error;
                    # a partial start keeps its typed reason.
                    self._last_browser_error = dctrl.last_error
                else:
                    # Desktop controller refused/unavailable: surface
                    # its typed last_error instead of silently
                    # running the operator with no browser.
                    self._last_browser_error = (
                        dctrl.last_error
                        or "desktop browser controller unavailable")
            except Exception as exc:  # noqa: BLE001
                from friday.browser_unknown import typed
                self._last_browser_error = typed(exc)

        operator = Operator(
            model_router=self._model_router,
            browser_controller=controller,
            max_iterations=2,
            browser_strategy=strategy,
            state_cache=self._state_cache,
            memory=self._memory,
            settings_provider=lambda: self._profile_settings,
        )
        outcome = operator.run(text)

        from friday.planner._constraints import explicit_failure
        _total = getattr(outcome, "requirements_total", 0)
        _met = getattr(outcome, "requirements_met", 0)
        _counts_ok = isinstance(_total, int) and not isinstance(
            _total, bool) and isinstance(_met, int) and not isinstance(
            _met, bool) and _total > 0 and _met == _total
        status = ("Completed"
                  if getattr(outcome, "completed", None) is True
                  and _counts_ok
                  and not explicit_failure(outcome)
                  else "Partial")
        _summary = getattr(outcome, "summary", "")
        try:
            _summary = _redacted(_summary, 4000) \
                if isinstance(_summary, str) else ""
        except Exception:  # noqa: BLE001
            _summary = ""
        msg = f"{status}: {_summary}"
        if getattr(strategy, "uses_desktop", False) is True:
            _reason = getattr(strategy, "reason", "")
            try:
                _reason = _redacted(_reason, 500) \
                    if isinstance(_reason, str) else ""
            except Exception:  # noqa: BLE001
                _reason = ""
            msg += ("\n\n(Operated the browser via desktop control: "
                    + _reason + ")")
        _files = getattr(outcome, "created_files", None)
        try:
            files = [_redacted(f, 1000) for f in _files[:200]
                     if isinstance(f, str)] \
                if isinstance(_files, (list, tuple)) else []
        except Exception:  # noqa: BLE001
            files = []
        if files:
            msg += f"\n\nFiles: {', '.join(files[:20])}"
        return msg

    def _get_browser_controller(self, strategy=None):
        """Get or lazily create a persistent browser controller.

        Real Chrome, real (primary/selected) profile only: attach
        via auto-connect / verified CDP, or launch the installed
        Google Chrome on that profile. Never Chromium. The
        dedicated JARVIS profile is used only when explicitly
        enabled (JARVIS_ALLOW_DEDICATED_CHROME_FALLBACK=1) and is
        labelled in logs/errors.
        """
        # Serialised: two concurrent goals must not both launch
        # Chrome / build controllers and race the cached slot.
        # setdefault is atomic: a partially constructed bridge
        # (no __init__ lock yet) still gets one shared lock.
        with self.__dict__.setdefault(
                "_browser_lock", threading.Lock()):
            return self._get_browser_controller_locked(strategy)

    def _get_browser_controller_locked(self, strategy=None):

        try:
            import os
            from friday.actions.browser_controller import BrowserController
            from friday.actions.chrome_launcher import ensure_chrome_debug
            from friday.config.browser_config import resolve_browser_choice

            # No fixed CDP port by default: ensure_chrome_debug
            # auto-connects or launches on an ephemeral loopback
            # port. CHROME_REMOTE_DEBUG_PORT pins one explicitly.
            _port_env = os.getenv("CHROME_REMOTE_DEBUG_PORT", "")
            port = int(_port_env) if _port_env.strip() else None
            if port is not None and not (1024 <= port <= 65535):
                raise ValueError(
                    "CHROME_REMOTE_DEBUG_PORT out of range "
                    "1024-65535")
            explicit_dedicated = os.getenv(
                "JARVIS_ALLOW_DEDICATED_CHROME_FALLBACK", "0") == "1"
            settings = getattr(self, "_profile_settings", None)
            choice = resolve_browser_choice(
                settings=settings,
                explicit_dedicated_fallback=explicit_dedicated)
            # Cached controller reuse only when it is bound to
            # the SAME profile identity the live settings now
            # select. Updating _profile_settings on a controller
            # attached to another profile silently operated the
            # wrong logged-in session after a settings change.
            # Identity is the user-data dir + dedicated flag:
            # profile_directory inside the same UDD is
            # re-resolved by the controller from the live
            # settings refreshed below (pinned semantics).
            choice_key = (choice.user_data_dir,
                          choice.is_dedicated_fallback is True)
            cached = getattr(self, "_browser_controller", None)
            if cached is not None and getattr(
                    cached, "available", False) is True:
                # A controller with no recorded identity
                # (injected/legacy) is adopted and bound to
                # the current choice on first use; a recorded
                # identity that differs is never reused.
                if getattr(self, "_browser_controller_key",
                           None) in (None, choice_key):
                    self._browser_controller_key = choice_key
                    if settings is not None:
                        cached._profile_settings = settings
                    self._last_browser_error = getattr(
                        cached, "last_error", None)
                    return cached
                stop = getattr(cached, "stop", None)
                if callable(stop):
                    try:
                        stop()
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "stale browser controller stop "
                            "failed: %s", type(exc).__name__)
                self._browser_controller = None
                self._browser_controller_key = None
            if choice.source == "none" and not explicit_dedicated:
                # No launchable choice and no reusable cached
                # controller (reuse above already returned).
                self._last_browser_error = choice.label
                return None
            launch = ensure_chrome_debug(
                port=port,
                user_data_dir=choice.user_data_dir,
                profile_directory=choice.profile_directory,
                force_dedicated=choice.is_dedicated_fallback,
                explicit_dedicated_fallback=explicit_dedicated
                or choice.is_dedicated_fallback is True,
            )
            if getattr(launch, "ok", None) is not True:
                # Honest failure — do not fake a session.
                self._last_browser_error = launch.error
                return None
            logger.info("Browser profile: %s",
                        str(launch.profile_label)[:200])
            controller = BrowserController(
                chrome_user_data_dir=choice.user_data_dir,
                remote_debug_port=launch.port,
                require_real_chrome=True,
                profile_directory=choice.profile_directory,
                profile_settings=settings,
                dedicated_fallback_explicit=explicit_dedicated
                or choice.is_dedicated_fallback is True,
                trusted_cdp_port=launch.port,
            )
            if controller.start() is True:
                self._browser_controller = controller
                self._browser_controller_key = choice_key
                self._last_browser_error = controller.last_error
                return controller
            self._last_browser_error = controller.last_error
        except Exception as exc:  # noqa: BLE001
            from friday.browser_unknown import typed
            self._last_browser_error = typed(exc)
        return None

    def _target_to_url(self, target: str) -> Optional[str]:
        """Resolve a target to a URL ONLY if it is already a URL/host (Axiom 15).

        No hardcoded site map: a bare app/site word resolves to ``None`` so the
        environment is discovered generically rather than looked up by
        application name (FAS Ch 39/Ch 63).
        """
        from friday.actions.url_resolve import resolve_target_url

        return resolve_target_url(target)

    def _execute_complex_goal(self, text: str, automation) -> str:
        """Level 3: Full cognitive agent loop — same operator planner as Level 2.

        Per ADR-020: No distinction between Level 2 and 3 in terms of planning.
        Both use the OperatorPlanner. Level 3 just has more steps.
        """
        return self._execute_multi_step(text, automation)

    def _dispatch_to_automation(self, text: str, automation) -> str:
        """Dispatch a simple action to system actions or browser session.

        Anchored, word-boundary matching only: a substring
        ("edge" in "knowledge", "open" in "reopen the
        discussion") or a negated command ("don't open
        chrome") must never launch anything.
        """
        import re

        from friday.actions.system import SystemActions

        if not isinstance(text, str) or not text.strip() \
                or len(text) > 2000:
            return "Not executed: empty/oversized command"
        text_lower = " ".join(text.lower().strip().split())
        if re.search(r"\b(?:don'?t|do not|never|no longer|"
                     r"mat|nahi|nahin)\b", text_lower):
            return f"Not executed: negated command: {text[:120]}"
        from friday.human.desktop_routines import \
            preferred_apps_from_settings
        try:
            _settings = self._profile_settings
        except Exception:  # noqa: BLE001 - unknown settings
            _settings = None
        sys_actions = SystemActions(
            preferred_apps=preferred_apps_from_settings(
                _settings))

        def _outcome(result) -> str:
            if getattr(result, "is_success", None) is True:
                _m = getattr(result, "message", "")
                return _m[:1000] if isinstance(_m, str) \
                    and _m.strip() else "Done."
            _e = getattr(result, "error", "")
            if isinstance(_e, str) and _e.strip():
                try:
                    from friday.secrets_text import redact as _r
                    _e = _r(_e[:1000])
                except Exception:  # noqa: BLE001
                    _e = "unverified"
            else:
                _e = "unverified"
            return f"Failed: {_e}"

        # Open/launch app or navigate to URL (verb first).
        if re.match(r"^(?:open|launch|start|go to)\b", text_lower):
            url = self._target_to_url(text_lower)
            if url:
                import webbrowser
                try:
                    opened = webbrowser.open(url)
                except Exception as exc:  # noqa: BLE001
                    return (f"Open outcome unknown for {url}: "
                            f"{type(exc).__name__} (not retrying)")
                if opened is not True:
                    return f"Open unconfirmed for {url}"
                return f"Opened {url} (unconfirmed)"
            _apps = ["chrome", "spotify", "notepad", "terminal",
                     "explorer", "edge", "firefox", "calculator",
                     "vscode", "settings", "paint"]
            _mentioned = sorted(
                (m.start(), app) for app in _apps
                for m in [re.search(r"\b" + app + r"\b",
                                    text_lower)] if m)
            if len(_mentioned) > 1:
                # One simple lane cannot open two apps (or
                # settings-in-chrome) and claim the whole
                # command done after launching the first.
                return ("Not executed: multiple apps in one "
                        "simple command: "
                        + ", ".join(a for _pos, a in _mentioned))
            if _mentioned:
                return _outcome(
                    sys_actions.launch_app(_mentioned[0][1]))
            return f"Not executed: no known app in: {text[:120]}"

        # Screenshot
        if re.search(r"\bscreenshot\b", text_lower):
            if automation and hasattr(automation, 'take_screenshot'):
                try:
                    _shot = automation.take_screenshot()
                except Exception as exc:  # noqa: BLE001
                    return (f"Screenshot failed/unknown: "
                            f"{type(exc).__name__}")
                return _shot if isinstance(_shot, str) and _shot.strip() \
                    else "Screenshot outcome unknown"
            # No automation screenshot path: capture the real
            # screen as scoped evidence instead of refusing a
            # plain screenshot request outright.
            from friday.verification.screenshot_evidence import (
                capture_screenshot)
            _shot = capture_screenshot(label="bridge_screenshot")
            if getattr(_shot, "captured", False) is True \
                    and isinstance(getattr(_shot, "path", None), str) \
                    and _shot.path.strip():
                return ("Screenshot captured: "
                        + str(_shot.path).replace("\\", "/")
                        .rsplit("/", 1)[-1])
            _err = getattr(_shot, "error", "") or "unknown"
            return f"Screenshot failed/unknown: {_err}"

        # Focus window
        _focus = re.match(r"^(?:focus|switch to)\s+(.+)$", text_lower)
        if _focus:
            target = _focus.group(1).strip()
            if not target:
                return "Not executed: no focus target"
            return _outcome(sys_actions.focus_window(target))

        # Generic: try existing automation execute
        if automation and hasattr(automation, 'execute'):
            _out = automation.execute(text)
            return _out if isinstance(_out, str) and _out.strip() \
                else "Automation outcome unknown"

        # Nothing ran: never claim execution (audit fixes11).
        return f"Not executed: no automation path for: {text[:120]}"

    def _infer_action_type(self, text: str) -> str:
        """Infer the action type from command text."""
        import re

        text_lower = text.lower() if isinstance(text, str) else ""
        for action, words in (
                ("open_app", ("open", "launch")),
                ("click", ("click",)),
                ("type", ("type", "enter")),
                ("scroll", ("scroll",)),
                ("focus", ("focus", "switch")),
                ("navigate", ("search", "navigate")),
                ("screenshot", ("screenshot",))):
            if any(re.search(r"\b" + w + r"\b", text_lower)
                   for w in words):
                return action
        return "generic"
