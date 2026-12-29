"""Operator — the closed-loop General Operator engine.

Per ADR-021: ties together the full cycle for ARBITRARY goals:

    Goal
      ↓
    Requirements Discovery   (what must be true?)
      ↓
    Capability Planning      (compose capabilities)
      ↓
    Execution                (data flows between steps)
      ↓
    Verification             (are requirements satisfied?)
      ↓
    Repair / Replan          (unmet requirements → new plan)
      ↓
    Completion

This is NOT a workflow. The same loop handles any goal because it reasons
about requirements and verifies completion, then self-corrects.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, List
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


@dataclass
class OperatorOutcome:
    """Final outcome of operating toward a goal."""

    goal: str
    completed: bool
    summary: str
    requirements_total: int = 0
    requirements_met: int = 0
    iterations: int = 0
    created_files: List[str] = field(default_factory=list)
    final_content: str = ""
    trace: List[str] = field(default_factory=list)
    # M14: the ExecutionEvidence bundle from the final execution, exposed so
    # capability benchmarks can score against the Evidence Law. Optional and
    # defaulted so all existing construction sites/behavior are unchanged.
    evidence: Any = None

    def __post_init__(self):
        # Only exact True completes; a bare string is not a file
        # list / trace (per-character fabrication).
        self.completed = self.completed is True
        for attr, cap in (("goal", 4000), ("summary", 200000),
                          ("final_content", 200000)):
            value = getattr(self, attr)
            setattr(self, attr, value[:cap]
                    if isinstance(value, str) else "")
        self.created_files = [f[:1000] for f in self.created_files
                              if isinstance(f, str)][:200] \
            if isinstance(self.created_files, (list, tuple)) else []
        _raw_trace = [line[:1000] for line in self.trace
                      if isinstance(line, str)][:200] \
            if isinstance(self.trace, (list, tuple)) else []
        try:
            from friday.secrets_text import redact as _redact_t
            self.trace = [_redact_t(line)[:1000]
                          for line in _raw_trace]
        except Exception:  # noqa: BLE001
            self.trace = ["[trace withheld]"] if _raw_trace \
                else []
        for attr in ("requirements_total", "requirements_met",
                     "iterations"):
            value = getattr(self, attr)
            setattr(self, attr, min(value, 10 ** 6)
                    if isinstance(value, int)
                    and not isinstance(value, bool) and value >= 0 else 0)
        # Completed beside unmet blocking requirements
        # contradicts itself (total 0 stays pinned/unknown);
        # met > total is corrupt counting, not completion.
        if self.requirements_total > 0 and \
                self.requirements_met != self.requirements_total:
            self.completed = False

    @property
    def completion_ratio(self) -> float:
        total = self.requirements_total
        met = self.requirements_met
        if isinstance(total, bool) or not isinstance(total, int) \
                or isinstance(met, bool) \
                or not isinstance(met, int) or total <= 0:
            return 1.0 if self.completed is True and total == 0 \
                else 0.0
        # Clamp before dividing: a mutated huge-int count must
        # not OverflowError the ratio.
        return max(0.0, min(1.0, min(met, total) / total))


class Operator:
    """Closed-loop General Operator.

    Usage:
        operator = Operator(
            model_router=router,
            browser_controller=controller,
        )
        outcome = operator.run("Research X, write a report, save it")

        if outcome.completed:
            print(outcome.summary)
        else:
            print(f"Partial: {outcome.requirements_met}/{outcome.requirements_total}")
    """

    def __init__(
        self,
        model_router=None,
        browser_controller=None,
        max_iterations: int = 3,
        browser_strategy=None,
        state_cache=None,
        kernel=None,
        memory=None,
        settings=None,
        settings_provider=None,
    ) -> None:
        self._model_router = model_router
        self._browser = browser_controller
        # Bounded loop: huge/typed-wrong iteration counts must
        # not hang the operator or crash range().
        self._max_iterations = max_iterations \
            if isinstance(max_iterations, int) \
            and not isinstance(max_iterations, bool) else 3
        self._max_iterations = max(
            1, min(10, self._max_iterations))
        self._browser_strategy = browser_strategy
        # Memory (duck-typed, optional). Without it the operator has no continuity
        # between tasks: preferences and prior facts are re-derived every run. Any
        # object exposing get_context(query) -> obj.to_prompt_string() works; the
        # production wiring passes FridayMemory. Every use is best-effort so memory
        # can never break execution (Reflection proposes; Memory decides).
        self._memory = memory
        # M24 — verification-event producer. When a kernel is injected, requirement
        # verdicts are published as `verification.completed` events, activating the
        # (otherwise dormant) recovery/competence/reflection subscribers. Absent a
        # kernel this is inert: no events, behavior identical to pre-M24.
        self._kernel = kernel
        from friday.verification.publisher import VerificationEventPublisher
        self._verdict_publisher = VerificationEventPublisher(kernel=kernel)
        # Awareness UIA state cache (production path). When present, the executor's
        # Universal Perception fills the Accessibility/UIA tier from it; when absent
        # (e.g. the standalone benchmark runner) perception degrades to OCR+pixels.
        self._state_cache = state_cache
        # Profile settings for the executor (Chrome profile
        # selection etc.). Previously accepted nowhere, so the
        # executor always ran with empty settings on this legacy
        # path. Provider = live, dict = snapshot.
        self._settings = settings
        self._settings_provider = settings_provider

        # Lazy imports to keep construction light
        from friday.planner.requirements import RequirementsDiscovery
        from friday.planner.operator_planner import OperatorPlanner
        from friday.tools.registry import build_default_registry
        from friday.executor import GoalExecutor
        from friday.perception.environment import EnvironmentObserver

        self._discovery = RequirementsDiscovery(model_router=model_router)
        self._registry = build_default_registry()

        # M1: make the Universal Action Layer LIVE (was orphaned per audit).
        # Initialize primitives with the real browser controller and register
        # them in the registry so they are discoverable + usable.
        try:
            from friday.actions import primitives as _primitives
            _primitives.init_primitives(browser_controller=browser_controller)
            _primitives.register_primitives(self._registry)
            self._primitives_ready = True
        except Exception as exc:  # noqa: BLE001
            from friday.browser_unknown import typed
            logger.warning("primitives init unknown/failed: %s",
                           typed(exc))
            self._primitives_ready = False

        self._planner = OperatorPlanner(registry=self._registry, model_router=model_router)
        self._executor = GoalExecutor(
            model_router=model_router,
            browser_controller=browser_controller,
            state_cache=state_cache,
            # Same registry the planner selects from, so a tool the planner can
            # choose is a tool the executor can actually run.
            registry=self._registry,
            settings=settings,
            settings_provider=settings_provider,
        )
        self._observer = EnvironmentObserver(
            browser_session=browser_controller)

    def run(self, goal: str) -> OperatorOutcome:
        """Run the full operator cycle toward a goal.

        Returns OperatorOutcome describing what was accomplished.
        """
        trace: List[str] = []
        import unicodedata as _ud
        if not isinstance(goal, str) or not "".join(
                c for c in goal
                if _ud.category(c) != "Cf").strip():
            return OperatorOutcome(
                goal if isinstance(goal, str) else "", False,
                "empty goal refused; nothing was executed",
                trace=["empty goal refused"])
        try:
            return self._run_inner(goal, trace)
        except Exception as exc:
            # Planner/executor/observer failures are a failed
            # outcome with evidence, never a bare crash and
            # never a fabricated completion.
            from friday.exc_note import exc_note as _note
            trace.append(f"operator failed: {_note(exc)}")
            try:
                from friday.secrets_text import redact as _redact
                _goal_log = _redact(goal)[:120]
            except Exception:
                _goal_log = goal[:40]
            logger.exception("operator run failed for goal %r",
                             _goal_log)
            return OperatorOutcome(
                goal, False,
                f"Requirements: 0/0 met | failed: {_note(exc)}",
                trace=trace[-200:])

    def _run_inner(self, goal: str, trace: List[str]) -> OperatorOutcome:
        if self._browser_strategy is not None:
            trace.append(f"Browser strategy: {self._browser_strategy.mode.value} "
                         f"({self._browser_strategy.reason})")

        # LATENCY OPT: requirements discovery and the first capability plan are
        # independent LLM calls (both only need the goal text). On the free-tier
        # NVIDIA endpoint each can cold-start ~20-30s; running them sequentially
        # is the 60-90s bottleneck. Fire both in parallel for the first iteration.
        import concurrent.futures as _cf
        env_state_pre = self._observer.snapshot()

        # RECALL — bring prior context (preferences, facts, recent turns) into both
        # requirements discovery and planning. Without this the agent restarts from
        # zero on every goal.
        memory_context = self._recall_context(goal)
        if memory_context:
            trace.append(f"Recalled {len(memory_context)} chars of memory context")
        else:
            trace.append("No memory context available (no memory wired or nothing recalled)")
        self._begin_goal(goal)

        # Shared prefetch deadline + shutdown(wait=False):
        # sequential result(timeout=60) calls could stack to
        # 120s, and the old ``with`` pool then waited
        # indefinitely for a hung worker, defeating both
        # timeouts. Orphaned discovery/plan calls are
        # read-only model calls; their results are discarded.
        import time as _time
        _prefetch_budget = getattr(
            self, "_prefetch_timeout_s", 60.0)
        try:
            _prefetch_budget = float(_prefetch_budget)
        except (TypeError, ValueError, OverflowError):
            _prefetch_budget = 60.0
        if not (_prefetch_budget > 0) or \
                _prefetch_budget == float("inf"):
            _prefetch_budget = 60.0
        _deadline = _time.monotonic() + min(_prefetch_budget, 3600.0)
        _pool = _cf.ThreadPoolExecutor(max_workers=2)
        try:
            _fut_req = _pool.submit(self._discovery.discover, goal, memory_context)
            _fut_plan = _pool.submit(
                self._planner.plan, goal, env_state_pre, memory_context
            )
            discovery_error = ""
            try:
                req_set = _fut_req.result(timeout=max(
                    0.0, _deadline - _time.monotonic()))
            except Exception as exc:
                discovery_error = type(exc).__name__
                req_set = self._discovery._fallback(goal)
                req_set.reasoning = (
                    f"discovery failed ({discovery_error}); "
                    f"fallback requirements may be "
                    f"incomplete; " + req_set.reasoning)
            try:
                _prefetched_plan = _fut_plan.result(timeout=max(
                    0.0, _deadline - _time.monotonic()))
            except Exception as exc:
                _prefetched_plan = None
                trace.append(
                    f"Prefetched plan failed "
                    f"({type(exc).__name__}); replanning "
                    f"in loop")
        finally:
            _pool.shutdown(wait=False, cancel_futures=True)

        if not isinstance(getattr(req_set, "requirements", None),
                          list):
            raise RuntimeError(
                "requirements discovery returned no requirement "
                "list; completion is unknown")
        # Cap requirement count from an unbounded model reply.
        # Slicing past the cap drops requirements: the set is
        # incomplete and can never read as all-satisfied.
        if len(req_set.requirements) > 50:
            req_set.incomplete = True
        req_set.requirements = req_set.requirements[:50]
        trace.append(f"Discovered {len(req_set.requirements)} requirements "
                     f"({'LLM' if req_set.from_llm else 'fallback'}) "
                     f"[discovery+plan ran in parallel]")
        for r in req_set.requirements:
            trace.append(f"  - {str(r.description)[:200]}")

        all_created_files: List[str] = []
        final_content = ""
        iterations = 0
        prev_met = -1
        exec_result = None
        blocked = False

        # 2-5. PLAN → EXECUTE → VERIFY → REPLAN loop
        for iteration in range(self._max_iterations):
            iterations = iteration + 1

            # OBSERVE environment (reuse existing state)
            env_state = self._observer.snapshot()

            # PLAN capabilities (LLM-decomposed, requirements-aware).
            # First iteration reuses the plan prefetched in parallel with
            # discovery (avoids a second sequential cold-start LLM call).
            if iteration == 0 and _prefetched_plan is not None:
                plan = _prefetched_plan
            else:
                plan = self._planner.plan(
                    goal, env_state=env_state, memory_context=memory_context
                )
            trace.append(f"Iteration {iterations}: planned {plan.total_steps} steps "
                         f"({plan.skipped_steps} skipped)")

            # EXECUTE with data flow
            exec_result = self._executor.execute_plan(plan, goal)
            _files = getattr(exec_result, "created_files", [])
            if isinstance(_files, (list, tuple)):
                all_created_files.extend(
                    f[:1000] for f in _files[:200]
                    if isinstance(f, str) and f)
            if isinstance(getattr(exec_result, "final_content", ""),
                          str) and exec_result.final_content:
                final_content = exec_result.final_content[:200000]
            _log = getattr(exec_result, "step_log", [])
            if isinstance(_log, (list, tuple)):
                trace.extend(str(line)[:500] for line in _log[:200])

            # BLOCKED STATE: a captcha/verification wall was hit. Do NOT keep
            # re-running the same path (that caused the captcha tab-spam loop).
            # Stop, surface it honestly, let a higher layer/human intervene.
            if getattr(exec_result, "blocked", False) is not False:
                blocked = True
                trace.append("BLOCKED: verification/captcha wall encountered — "
                             "halting retries to avoid a tab-spam loop")
                self._verify_requirements(req_set, exec_result)
                break

            # VERIFY requirements against what was produced
            self._verify_requirements(req_set, exec_result)
            met = sum(1 for r in req_set.requirements
                      if getattr(r, "satisfied", False) is True
                      and getattr(r, "blocking", True) is not False)
            total = sum(1 for r in req_set.requirements
                        if getattr(r, "blocking", True) is not False)
            trace.append(f"Iteration {iterations}: {met}/{total} requirements met")

            # COMPLETE if all requirements satisfied
            if req_set.all_satisfied is True:
                trace.append("All requirements satisfied — goal complete")
                break

            # PER-REQUIREMENT REPAIR (M4): instead of re-running the whole plan,
            # diagnose each unmet requirement and run a TARGETED repair for it.
            unmet = [r for r in req_set.requirements
                     if getattr(r, "satisfied", False) is not True
                     and getattr(r, "blocking", True) is not False]
            if unmet and iteration < self._max_iterations - 1:
                repaired_any = self._repair_unmet(unmet, exec_result, goal, trace)
                if repaired_any:
                    # Re-verify after the targeted repair.
                    self._verify_requirements(req_set, exec_result)
                    met = sum(1 for r in req_set.requirements
                              if getattr(r, "satisfied", False) is True
                              and getattr(r, "blocking", True) is not False)
                    trace.append(f"Iteration {iterations}: after repair {met}/{total} met")
                    if req_set.all_satisfied is True:
                        trace.append("All requirements satisfied after repair")
                        _fc = getattr(exec_result, "final_content", "")
                        if isinstance(_fc, str) and _fc:
                            final_content = _fc[:200000]
                        _cf = getattr(exec_result, "created_files", [])
                        if isinstance(_cf, (list, tuple)):
                            all_created_files.extend(
                                f[:1000] for f in _cf[:200]
                                if isinstance(f, str) and f)
                        break

            # Accept partial success ONLY on the final iteration. Earlier
            # iterations must keep trying to satisfy MORE requirements via
            # repair/replan. Previously `steps_executed > 0` was always true,
            # so the loop broke after iteration 1 and self-correction was dead.
            is_last_iteration = iteration >= self._max_iterations - 1
            _cf = getattr(exec_result, "created_files", [])
            _fc = getattr(exec_result, "final_content", "")
            made_real_artifact = bool(
                (isinstance(_cf, (list, tuple)) and any(
                    isinstance(f, str) and f for f in _cf[:200]))
                or (isinstance(_fc, str) and _fc.strip()))
            improved = met > prev_met  # satisfied more requirements than before

            if is_last_iteration:
                if made_real_artifact or met > 0:
                    trace.append(f"Iteration {iterations}: final iteration, accepting "
                                 f"partial success ({met}/{total} requirements)")
                else:
                    trace.append("Max iterations reached")
                break

            if improved:
                # Real progress was made — keep iterating to satisfy the rest.
                trace.append(f"Iteration {iterations}: progress "
                             f"({met}/{total} met), continuing to repair the rest")
                prev_met = met
                continue

            # No improvement this iteration. If we at least produced an
            # artifact, accept it; otherwise replan once more.
            if made_real_artifact:
                trace.append(f"Iteration {iterations}: no new requirements met but "
                             f"artifact produced, accepting ({met}/{total})")
                break
            trace.append("No progress — replanning")
            prev_met = met

        met = sum(1 for r in req_set.requirements
                  if getattr(r, "satisfied", False) is True
                  and getattr(r, "blocking", True) is not False)
        total = sum(1 for r in req_set.requirements
                    if getattr(r, "blocking", True) is not False)

        # Deduplicate created files (iterations may recreate the same file)
        unique_files = list(dict.fromkeys(all_created_files))

        # Vacuous truth is not completion: no blocking
        # requirements, a blocked wall, or a discovery failure
        # (fallback requirements may be incomplete) can never
        # read as goal-complete.
        completed = bool(total > 0
                         and req_set.all_satisfied is True
                         and not blocked and not discovery_error
                         and getattr(req_set, "incomplete", False)
                         is False)
        outcome = OperatorOutcome(
            goal=goal,
            completed=completed,
            summary=self._build_summary(goal, req_set, unique_files, final_content),
            requirements_total=total,
            requirements_met=met,
            iterations=iterations,
            created_files=unique_files,
            final_content=final_content,
            trace=trace[-200:],
            evidence=getattr(exec_result, "evidence", None),
        )

        # RECORD — close the loop so the next goal can recall this one.
        self._remember_outcome(outcome)
        return outcome

    # --- memory seams (all best-effort: memory never breaks execution) --------

    def _recall_context(self, goal: str) -> str:
        """Recalled context for ``goal`` as a prompt string ("" when unavailable).

        Duck-typed against FridayMemory: ``get_context(query)`` returning an object
        with ``to_prompt_string()``. A memory failure degrades to no context (and is
        traced by the caller) rather than failing the goal.
        """
        memory = self._memory
        if memory is None:
            return ""
        try:
            context = memory.get_context(goal)
            render = getattr(context, "to_prompt_string", None)
            text = render() if callable(render) else (
                context if isinstance(context, str) else "")
            if not isinstance(text, str):
                return ""
            return text[:16000].strip()[:8000]
        except Exception as exc:  # noqa: BLE001 — recall is advisory, never fatal
            logger.warning("memory recall failed: %s", exc_note(exc))
            return ""

    def _begin_goal(self, goal: str) -> None:
        """Mark ``goal`` active in working memory, when memory supports it."""
        memory = self._memory
        if memory is None:
            return
        setter = getattr(memory, "set_active_goal", None)
        if not callable(setter):
            return
        try:
            setter(goal)
        except Exception as exc:  # noqa: BLE001 — bookkeeping, never fatal
            logger.warning("could not set active goal in memory: %s", exc_note(exc))

    def _remember_outcome(self, outcome: "OperatorOutcome") -> None:
        """Record the completed goal so later goals can build on it."""
        memory = self._memory
        if memory is None:
            return
        # Reuse the kernel's fail-safe recording adapter rather than duplicating its
        # duck-typed fallback chain.
        from friday.kernel.memory_sink import MemorySink

        try:
            MemorySink(memory).record_episode({
                "goal": outcome.goal,
                "summary": outcome.summary,
                "completed": outcome.completed is True,
                "created_files": list(outcome.created_files),
                "requirements_met": outcome.requirements_met,
                "requirements_total": outcome.requirements_total,
            })
            complete = getattr(memory, "complete_goal", None)
            if outcome.completed is True and callable(complete):
                complete()
        except Exception as exc:  # noqa: BLE001 — recording must never fail a goal
            logger.warning("could not record goal outcome in memory: %s", exc_note(exc))

    def _repair_unmet(self, unmet, exec_result, goal, trace) -> bool:
        """Diagnose each unmet requirement and run a TARGETED repair (M4).

        Returns True if any repair action was executed. Repairs reuse the
        existing execution evidence so we don't redo satisfied work.
        """
        from friday.planner.repair import RepairDiagnoser

        diagnoser = RepairDiagnoser()
        evidence = getattr(exec_result, "evidence", None)
        if evidence is None:
            return False

        repaired_any = False
        for req in unmet[:20]:
            diagnosis = diagnoser.diagnose(
                req.description, evidence,
                blocked=getattr(exec_result, "blocked", False)
                is not False,
            )
            if getattr(diagnosis, "repairable", False) is not True \
                    or not diagnosis.actions:
                trace.append(f"Repair skipped for '{req.description[:40]}': {diagnosis.note}")
                continue

            trace.append(f"Repairing '{req.description[:40]}' "
                         f"(cause={diagnosis.cause.value}): {diagnosis.note}")
            ran = self._executor.execute_repair(diagnosis.actions, goal, exec_result)
            if ran is True:
                repaired_any = True
                trace.append(f"  repair ran {len(diagnosis.actions)} action(s)")

        return repaired_any

    def _verify_requirements(self, req_set, exec_result) -> None:
        """Mark requirements satisfied using the EVIDENCE LAW (M0).

        A requirement is satisfied ONLY when a matching evidence artifact
        exists in exec_result.evidence. Generated text can satisfy a
        "produce content" requirement but NEVER a "gather/research/deliver"
        requirement. No evidence ⇒ requirement stays UNMET.

        This replaces the previous heuristic that marked research satisfied
        whenever any content was generated (the false-positive engine).
        """
        from friday.verification.evidence_law import (
            EvidenceVerifier, RequirementKind,
        )

        evidence = getattr(exec_result, "evidence", None)
        if evidence is None:
            from friday.verification.evidence_law import ExecutionEvidence
            evidence = ExecutionEvidence()

        verifier = EvidenceVerifier()

        for req in req_set.requirements:
            verdict = verifier.verify_one(req.description, evidence)

            # Delivery requirements remain non-blocking (send is safety-gated),
            # but they are NEVER marked satisfied without a real confirmation.
            if verdict.kind == RequirementKind.DELIVER:
                req.blocking = False

            # Only exact True satisfies, whatever the verifier
            # (or a duck-typed stand-in) returned; a satisfied
            # verdict beside error/blocked/failed status is
            # contradictory, never satisfied.
            from friday.planner._constraints import (
                explicit_failure, redacted_bounded)
            satisfied = getattr(verdict, "satisfied", False) is True \
                and not explicit_failure(verdict)
            req.satisfied = satisfied
            detail = getattr(verdict, "evidence_detail", "")
            req.evidence = redacted_bounded(detail, 1000) \
                if satisfied else ""
            if not satisfied:
                _reason = getattr(verdict, "reason", "")
                req.evidence = "UNMET: " + (
                    redacted_bounded(_reason, 900) or "unverified")

            # M24 — publish the verdict so the recovery/competence/reflection loop
            # can react. Inert (no-op) when no kernel is attached; never raises.
            self._verdict_publisher.publish_verdict(
                goal_id=getattr(req_set, "goal_id", "") or getattr(req_set, "goal", ""),
                requirement=req.description,
                satisfied=satisfied,
                evidence=evidence,
                reversible=True,
                blocked=getattr(exec_result, "blocked", False)
                is not False,
            )

    def _build_summary(self, goal, req_set, files, content) -> str:
        """Build a human-readable outcome summary."""
        met = sum(1 for r in req_set.requirements
                  if getattr(r, "satisfied", False) is True)
        total = len(req_set.requirements)
        parts = [f"Requirements: {met}/{total} met"]

        if files:
            parts.append(f"Files: {', '.join(files)}")
        if content:
            parts.append(f"Content:\n{content[:500]}")

        # List unmet requirements
        unmet = [str(getattr(r, "description", ""))[:200]
                 for r in req_set.requirements
                 if getattr(r, "satisfied", False) is not True
                 and getattr(r, "blocking", True) is not False]
        if unmet:
            parts.append(f"Unmet: {'; '.join(unmet[:3])}")

        return " | ".join(parts)
