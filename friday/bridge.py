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

import concurrent.futures
import logging
import os
import asyncio
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from friday.core import FridayEngine, EngineConfig
from friday.router.classifier import ComplexityLevel, RequestMode
from friday.router.request_router import RequestRouter, RouteResult
from friday.models.router import ModelCapability, ModelRouter
from friday.actions.result import ActionResult

logger = logging.getLogger(__name__)


def _run_async_bounded(coro_factory: Callable[[], Any], timeout: float = 45.0):
    """Run a coroutine synchronously under a hard timeout.

    The coroutine is always executed on a dedicated worker thread with its own
    event loop, so this is safe whether or not the caller is already inside a
    running loop — and critically it never blocks the caller's loop thread
    waiting on work scheduled *into* that same loop.

    ``coro_factory`` is a callable rather than a coroutine so nothing is created
    unless it is actually going to be awaited (an un-awaited coroutine would emit
    ``RuntimeWarning``). On timeout the task is cancelled and the pool is
    released without waiting, so ``timeout`` genuinely bounds the call — a plain
    ``with ThreadPoolExecutor()`` block would re-block on shutdown and make the
    timeout meaningless.
    """
    _loop: Optional[asyncio.AbstractEventLoop] = None
    _task: Optional[asyncio.Task] = None

    async def _guarded():
        nonlocal _task
        _task = asyncio.current_task()
        return await asyncio.wait_for(coro_factory(), timeout=timeout)

    def _worker():
        nonlocal _loop
        _loop = asyncio.new_event_loop()
        asyncio.set_event_loop(_loop)
        try:
            return _loop.run_until_complete(_guarded())
        finally:
            try:
                _loop.run_until_complete(_loop.shutdown_asyncgens())
            except Exception as exc:  # noqa: BLE001 — cleanup only, never fatal
                logger.debug("asyncgen shutdown failed: %s", exc)
            _loop.close()

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        future = pool.submit(_worker)
        return future.result(timeout=timeout)
    except (concurrent.futures.TimeoutError, TimeoutError):
        if _loop is not None and _task is not None and not _task.done():
            _loop.call_soon_threadsafe(_task.cancel)
        raise
    finally:
        pool.shutdown(wait=False)


@dataclass
class BridgeConfig:
    """Configuration for the bridge layer."""

    allow_legacy_fallback: bool = False
    use_nvidia_primary: bool = True
    verify_actions: bool = True
    allow_unverified: bool = False
    # M12: opt-in kernel-backed execution for multi-step goals. When True, the
    # Operator is driven through the kernel's GoalExecutionRuntime (event log,
    # suspend/resume, memory sink) instead of inline. The env flag
    # FRIDAY_USE_KERNEL_EXECUTION=0 is an instant rollback kill switch (zero code
    # change, no redeploy).
    use_kernel_execution: bool = True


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
        if self.metadata is None:
            self.metadata = {}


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
    return not (getattr(strategy, "needs_user_session", False)
                or getattr(strategy, "is_dedicated_fallback", False))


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

        # Initialize FRIDAY engine
        engine_config = EngineConfig(
            verify_all_actions=self._config.verify_actions,
            allow_unverified_success=self._config.allow_unverified,
        )
        self._engine = FridayEngine(state_cache=state_cache, config=engine_config)

        # Initialize request router
        self._router = RequestRouter(
            jarvis_handler=self._handle_jarvis,
            friday_handler=self._handle_friday,
        )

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
        ctx = context or {}
        ctx["automation"] = self._automation
        ctx["state_cache"] = self._state_cache

        route_result = self._router.route(command, wake_word=wake_word, context=ctx)

        return BridgeResult(
            response=route_result.response,
            mode=route_result.mode,
            complexity=route_result.complexity,
            handled=bool(route_result.response),
            action_result=route_result.action_result,
            metadata={
                "classification": {
                    "mode": route_result.mode.value,
                    "complexity": int(route_result.complexity),
                    "reasoning": route_result.classification.reasoning if route_result.classification else "",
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
                return response.text
            except Exception as exc:  # noqa: BLE001 — degrade to the legacy path
                # Observable degradation: the router failed, so fall through to the
                # legacy callable below instead of silently swallowing the reason.
                logger.warning("model router completion failed, using legacy LLM: %r", exc)

        # Legacy fallback
        if self._llm_callable:
            try:
                return self._llm_callable(text)
            except Exception as exc:
                return f"I encountered an error: {exc}"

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
        automation = context.get("automation")

        # M12: opt-in kernel-backed execution for multi-step / complex goals.
        # Default (flag off or no kernel) keeps the exact legacy Operator path.
        kernel_execution = (
            getattr(self._config, "use_kernel_execution", False)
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

        # Fallback
        return self._execute_simple_action(text, automation)

    def _execute_via_kernel(self, text: str) -> str:
        """M12: run a multi-step goal through the kernel's GoalExecutionRuntime.

        Submits the goal, awaits the ``goal.completed`` / ``goal.failed``
        lifecycle event, and formats the same style of human-readable string the
        legacy path returns. Falls back to the legacy Operator path when no
        kernel is wired (never raises, never returns None).
        """
        if self._kernel is None:
            return self._execute_multi_step(text, None)

        outcome_holder: Dict[str, Any] = {}

        def _capture(event) -> None:
            payload = getattr(event, "payload", None) or {}
            if not outcome_holder:
                outcome_holder.update(
                    {"event_type": getattr(event, "event_type", ""), "payload": dict(payload)}
                )

        try:
            self._kernel.subscribe("goal.completed", _capture)
            self._kernel.subscribe("goal.failed", _capture)
            self._kernel.submit_goal(text)
        except Exception as exc:  # noqa: BLE001 — degrade to the legacy path on any wiring error
            return self._execute_multi_step(text, None)

        if not outcome_holder:
            # The runtime executes synchronously on goal.created in-process; if
            # no lifecycle event was captured, fall back to the legacy path.
            return self._execute_multi_step(text, None)

        payload = outcome_holder.get("payload", {})
        if outcome_holder.get("event_type") == "goal.completed":
            summary = payload.get("summary", "") or "Done."
            msg = f"Completed: {summary}"
            files = payload.get("created_files") or []
            if files:
                msg += f"\n\nFiles: {', '.join(files)}"
            return msg
        return f"Partial: {payload.get('error', 'goal did not complete')}"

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

        if result.is_success:
            return result.message or "Done."
        elif result.needs_repair:
            # Try legacy fallback if repair fails
            if self._config.allow_legacy_fallback and automation:
                return self._legacy_execute(text, automation)
            return f"Action needs repair: {result.error}"
        else:
            return f"Action failed: {result.error}"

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
        if strategy.uses_cdp:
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
        if strategy.uses_desktop:
            try:
                from friday.actions.desktop_browser import DesktopBrowserController
                dctrl = DesktopBrowserController()
                if dctrl.available and dctrl.start():
                    controller = dctrl
            except Exception as exc:
                self._last_browser_error = str(exc)

        operator = Operator(
            model_router=self._model_router,
            browser_controller=controller,
            max_iterations=2,
            browser_strategy=strategy,
            state_cache=self._state_cache,
            memory=self._memory,
        )
        outcome = operator.run(text)

        status = "Completed" if outcome.completed else "Partial"
        msg = f"{status}: {outcome.summary}"
        if strategy.uses_desktop:
            msg += f"\n\n(Operated the browser via desktop control: {strategy.reason})"
        if outcome.created_files:
            msg += f"\n\nFiles: {', '.join(outcome.created_files)}"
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
        if getattr(self, '_browser_controller', None) is not None:
            if self._browser_controller.available:
                return self._browser_controller

        try:
            import os
            from friday.actions.browser_controller import BrowserController
            from friday.actions.chrome_launcher import ensure_chrome_debug
            from friday.config.browser_config import resolve_browser_choice

            port = int(os.getenv("CHROME_REMOTE_DEBUG_PORT", "9222"))
            explicit_dedicated = os.getenv(
                "JARVIS_ALLOW_DEDICATED_CHROME_FALLBACK", "0") == "1"
            settings = getattr(self, "_profile_settings", None)
            choice = resolve_browser_choice(
                settings=settings,
                explicit_dedicated_fallback=explicit_dedicated)
            if choice.source == "none" and not explicit_dedicated:
                self._last_browser_error = choice.label
                return None
            launch = ensure_chrome_debug(
                port=port,
                user_data_dir=choice.user_data_dir,
                profile_directory=choice.profile_directory,
                force_dedicated=choice.is_dedicated_fallback,
                explicit_dedicated_fallback=explicit_dedicated
                or choice.is_dedicated_fallback,
            )
            if not launch.ok:
                # Honest failure — do not fake a session.
                self._last_browser_error = launch.error
                return None
            logger.info("Browser profile: %s", launch.profile_label)
            controller = BrowserController(
                chrome_user_data_dir=choice.user_data_dir,
                remote_debug_port=launch.port,
                require_real_chrome=True,
                profile_directory=choice.profile_directory,
                profile_settings=settings,
                dedicated_fallback_explicit=explicit_dedicated
                or choice.is_dedicated_fallback,
                trusted_cdp_port=launch.port,
            )
            if controller.start():
                self._browser_controller = controller
                return controller
            self._last_browser_error = controller.last_error
        except Exception as exc:
            self._last_browser_error = str(exc)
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

    def _legacy_execute(self, text: str, automation) -> str:
        """Retired legacy automation planner: never resurrect
        the quarantined automation/ tree. Honest failure."""
        if self._llm_callable:
            return self._llm_callable(text)
        return "Could not execute command."

    def _dispatch_to_automation(self, text: str, automation) -> str:
        """Dispatch a simple action to system actions or browser session."""
        from friday.actions.system import SystemActions

        text_lower = text.lower().strip()
        sys_actions = SystemActions()

        # Open/launch app or navigate to URL
        if "open" in text_lower or "launch" in text_lower or "go to" in text_lower:
            # Check if target is a known URL/site
            url = self._target_to_url(text_lower)
            if url:
                # Use webbrowser (opens in default browser, always works)
                import webbrowser
                webbrowser.open(url)
                return f"Opened {url}"

            # Extract app name from known apps
            for app in ["chrome", "spotify", "notepad", "terminal", "explorer",
                        "edge", "firefox", "calculator", "vscode", "settings", "paint"]:
                if app in text_lower:
                    result = sys_actions.launch_app(app)
                    return result.message if result.is_success else f"Failed: {result.error}"

        # Screenshot
        if "screenshot" in text_lower:
            if automation and hasattr(automation, 'take_screenshot'):
                try:
                    return automation.take_screenshot()
                except Exception:
                    pass

        # Focus window
        if "focus" in text_lower or "switch to" in text_lower:
            target = text_lower.replace("focus", "").replace("switch to", "").strip()
            result = sys_actions.focus_window(target)
            return result.message if result.is_success else f"Failed: {result.error}"

        # Generic: try existing automation execute
        if automation and hasattr(automation, 'execute'):
            return automation.execute(text)

        return f"Executed: {text}"

    def _infer_action_type(self, text: str) -> str:
        """Infer the action type from command text."""
        text_lower = text.lower()
        if "open" in text_lower or "launch" in text_lower:
            return "open_app"
        if "click" in text_lower:
            return "click"
        if "type" in text_lower or "enter" in text_lower:
            return "type"
        if "scroll" in text_lower:
            return "scroll"
        if "focus" in text_lower or "switch" in text_lower:
            return "focus"
        if "search" in text_lower or "navigate" in text_lower:
            return "navigate"
        if "screenshot" in text_lower:
            return "screenshot"
        return "generic"
