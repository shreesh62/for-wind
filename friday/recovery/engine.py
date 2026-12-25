"""Ch 34 — RecoveryEngine: the full failure→recovery loop.

Generalizes the existing RepairDiagnoser (``friday/planner/repair.py``) into the
full Ch 34.4 loop:

    Failure → Observe → Classify → Collect Evidence → Generate Alternatives →
    Estimate Utility → Execute Recovery → Verify → Continue.

It adds the Ch 34.3 failure taxonomy, the Ch 34.5 recovery-level ladder, and the
Ch 34.9 Action Rollback Contracts (Undo/Rollback/Compensation/None), where an
irreversible action raises the confidence required to attempt recovery.

The RepairDiagnoser is **wrapped, never rewritten**: this engine delegates
diagnosis to ``RepairDiagnoser.diagnose`` and maps the resulting ``RepairCause``
into the richer ``FailureClass`` taxonomy.

Recovery **preserves the goal id and changes strategy** (Ch 34.1): its output
references the same ``goal_id`` and proposes a different approach, published as a
``recovery.proposed`` kernel event for the planner to re-enter.

This module MUST NOT import ``friday.memory.controller`` (Req 5.3): subsystems
communicate only through kernel events (Ch 52).
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Any, Dict, List, Optional

from friday.events.bus import _result_failed
from friday.events.event import make_event
from friday.exc_note import exc_note
from friday.planner.repair import RepairCause, RepairDiagnoser, RepairDiagnosis


class FailureClass(str, Enum):
    """Ch 34.3 — the failure taxonomy (superset mapping ``RepairCause``)."""

    TRANSIENT = "transient"            # retry may succeed (timeouts, flakiness)
    PRECONDITION = "precondition"      # required state absent (no sources/content)
    CAPABILITY = "capability"          # capability not competent here
    ENVIRONMENTAL = "environmental"    # environment changed/unavailable
    BLOCKED = "blocked"                # captcha/verification/human wall
    IRRECOVERABLE = "irrecoverable"    # no viable alternative
    UNKNOWN = "unknown"


class RecoveryLevel(IntEnum):
    """Ch 34.5 — escalating recovery levels (lower tried first)."""

    MICRO = 0          # retry the same action
    LOCAL = 1          # different capability, same plan step
    ENVIRONMENTAL = 2  # change environment/session
    STRATEGIC = 3      # replan the approach (new strategy, same goal)
    HUMAN = 4          # request human help
    ARCHITECTURAL = 5  # capability/architecture gap — escalate


class RollbackKind(str, Enum):
    """Ch 34.9 — Action Rollback Contract kinds."""

    UNDO = "undo"                  # exact inverse exists
    ROLLBACK = "rollback"          # restore a prior checkpoint
    COMPENSATION = "compensation"  # semantically offset (no exact inverse)
    NONE = "none"                  # irreversible — nothing can undo it


@dataclass(frozen=True)
class RecoveryAlternative:
    """One candidate recovery approach, with an estimated utility."""

    level: RecoveryLevel
    description: str
    capability: str
    estimated_utility: float
    required_confidence: float     # raised for irreversible actions (Ch 34.9)


@dataclass(frozen=True)
class RecoveryPlan:
    """Ch 34 — the recovery decision for one failure (audit-grade, pure).

    ``goal_id`` is preserved verbatim from the input (Ch 34.1). When ``reversible``
    is False the chosen alternative's ``required_confidence`` is at least
    ``IRREVERSIBLE_CONFIDENCE_FLOOR``; otherwise ``chosen`` is None and ``level``
    is escalated.
    """

    goal_id: str                   # PRESERVED — same goal (Ch 34.1)
    failure_class: FailureClass
    level: RecoveryLevel
    rollback: RollbackKind
    alternatives: tuple            # ordered RecoveryAlternative by utility desc
    chosen: Optional[RecoveryAlternative]
    reversible: bool
    note: str = ""

    def to_payload(self) -> Dict[str, Any]:
        """Project into a JSON-serializable ``recovery.proposed`` payload."""
        reversible = self.reversible is True
        floor = (
            RecoveryEngine.REVERSIBLE_CONFIDENCE_FLOOR
            if reversible
            else RecoveryEngine.IRREVERSIBLE_CONFIDENCE_FLOOR
        )
        _chosen_conf = getattr(
            self.chosen, "required_confidence", None) \
            if self.chosen else None
        # The floor is a floor: a chosen alternative claiming
        # lower required confidence than the reversibility
        # class demands must not understate it in the payload.
        required = max(floor, float(_chosen_conf)) if isinstance(
            _chosen_conf, (int, float)) and not isinstance(
            _chosen_conf, bool) and math.isfinite(
            float(_chosen_conf)) and 0.0 <= float(
            _chosen_conf) <= 1.0 else floor

        def _clean(value, limit):
            try:
                from friday.secrets_text import redact
                text = value if isinstance(value, str) else str(
                    value or "")
                return redact(text[:4000])[:limit]
            except Exception:  # noqa: BLE001 - withhold raw
                return "[withheld]"

        def _unit(value):
            # Corrupt numeric fields (NaN/inf/str/bool) must
            # not ride into a JSON payload as fabricated
            # utility/confidence; unknown is 0 / floor.
            if isinstance(value, bool) or not isinstance(
                    value, (int, float)):
                return None
            try:
                number = float(value)
            except OverflowError:
                return None
            return number if math.isfinite(number) \
                and 0.0 <= number <= 1.0 else None

        def _alt(alt):
            try:
                level = int(alt.level)
            except (TypeError, ValueError, OverflowError):
                level = int(RecoveryLevel.HUMAN)
            if isinstance(alt.level, bool) or not 0 <= level <= 5:
                level = int(RecoveryLevel.HUMAN)
            utility = _unit(getattr(alt, "estimated_utility", None))
            confidence = _unit(
                getattr(alt, "required_confidence", None))
            return {
                "level": level,
                "description": _clean(
                    getattr(alt, "description", ""), 500),
                "capability": _clean(
                    getattr(alt, "capability", ""), 100),
                "estimated_utility": utility
                if utility is not None else 0.0,
                "required_confidence": max(floor, confidence)
                if confidence is not None else floor,
            }

        alternatives = self.alternatives if isinstance(
            self.alternatives, (list, tuple)) else []
        return {
            "goal_id": _clean(self.goal_id, 200),
            # A corrupt enum-like value is unknown, never
            # arbitrary (possibly secret-shaped) text
            # riding into the published payload.
            "failure_class": getattr(
                self.failure_class, "value", "unknown")
            if getattr(self.failure_class, "value", None)
            in {c.value for c in FailureClass}
            else "unknown",
            "level": int(self.level) if isinstance(
                self.level, int) and not isinstance(
                self.level, bool) and 0 <= int(self.level) <= 5
            else int(RecoveryLevel.HUMAN),
            "rollback": getattr(self.rollback, "value", "none")
            if getattr(self.rollback, "value", None)
            in {c.value for c in RollbackKind} else "none",
            "alternatives": [_alt(alt)
                             for alt in list(alternatives)[:20]],
            "chosen": _alt(self.chosen) if self.chosen else None,
            "reversible": reversible,
            "required_confidence": required,
            # The diagnosis note is part of the audit record;
            # dropping it left the proposal unexplained.
            "note": _clean(getattr(self, "note", ""), 500),
        }


def _redact_note(value) -> str:
    try:
        from friday.secrets_text import redact
        text = value if isinstance(value, str) else str(value or "")
        return redact(text[:4000])[:500]
    except Exception:  # noqa: BLE001 - withhold raw
        return "[withheld]"


class RecoveryEngine:
    """Kernel-driven recovery built on top of ``RepairDiagnoser``."""

    # Irreversible actions demand more confidence before we act (Ch 34.9).
    IRREVERSIBLE_CONFIDENCE_FLOOR: float = 0.85
    REVERSIBLE_CONFIDENCE_FLOOR: float = 0.3

    def __init__(self, diagnoser: Optional[RepairDiagnoser] = None) -> None:
        self._diagnoser = diagnoser if diagnoser is not None \
            else RepairDiagnoser()
        self._kernel: Any = None
        self._attached_kernels = []
        self.last_error = ""

    # --------------------------------------------------------- classification

    def _classify(self, diagnosis: RepairDiagnosis) -> FailureClass:
        """Map ``RepairCause`` → ``FailureClass`` (wrap, don't rewrite).

        If the diagnosis is not repairable and the cause is UNKNOWN, the failure
        is IRRECOVERABLE (no viable alternative).
        """
        cause = diagnosis.cause
        mapping = {
            RepairCause.NO_SOURCES: FailureClass.PRECONDITION,
            RepairCause.NO_CONTENT: FailureClass.PRECONDITION,
            RepairCause.FILE_NOT_WRITTEN: FailureClass.CAPABILITY,
            RepairCause.NOT_NAVIGATED: FailureClass.ENVIRONMENTAL,
            RepairCause.DELIVERY_UNCONFIRMED: FailureClass.BLOCKED,
            RepairCause.BLOCKED: FailureClass.BLOCKED,
            RepairCause.UNKNOWN: FailureClass.UNKNOWN,
        }
        failure_class = mapping.get(cause, FailureClass.UNKNOWN)
        if getattr(diagnosis, 'repairable', None) is not True and cause == RepairCause.UNKNOWN:
            return FailureClass.IRRECOVERABLE
        return failure_class

    def _required_confidence(self, reversible: bool) -> float:
        """Confidence required to attempt recovery (irreversible ≥ reversible)."""
        return (
            self.REVERSIBLE_CONFIDENCE_FLOOR
            if reversible is True
            else self.IRREVERSIBLE_CONFIDENCE_FLOOR
        )

    # ------------------------------------------------------------- pure core

    def recover(
        self,
        *,
        goal_id: str,
        requirement: str,
        evidence: Any,
        reversible: bool = True,
        blocked: bool = False,
        competence: float = 1.0,
    ) -> RecoveryPlan:
        """Pure core: diagnose, classify, generate alternatives, choose one.

        Preserves ``goal_id`` verbatim (Ch 34.1). Irreversible failures require
        ``competence >= IRREVERSIBLE_CONFIDENCE_FLOOR`` before an alternative is
        chosen; otherwise recovery escalates to a higher ``RecoveryLevel`` (e.g.
        HUMAN).
        """
        reversible = reversible is True
        blocked = blocked is True
        try:
            competence_value = float(competence)
        except (TypeError, ValueError, OverflowError):
            competence_value = float("nan")
        if isinstance(competence, bool) or not isinstance(
                competence, (int, float)) or not math.isfinite(
                competence_value) or not 0.0 <= competence_value <= 1.0:
            # Out-of-range is unknown competence, not perfect.
            competence = 0.0
        else:
            competence = competence_value
        # Goal identity is preserved, never truncated into an
        # alias of a different goal: overlong/secret-shaped
        # ids hash (same shape as belief/provenance ids).
        goal_text = goal_id if isinstance(goal_id, str) \
            else str(goal_id or "")
        try:
            from friday.secrets_text import redact as _redact
            _clean_goal = _redact(goal_text) == goal_text
        except Exception:  # noqa: BLE001
            _clean_goal = False
        goal_id = goal_text if len(goal_text) <= 200 \
            and _clean_goal else "id-sha256:" + \
            hashlib.sha256(goal_text.encode(
                "utf-8", "surrogatepass")).hexdigest()[:32]
        requirement = requirement[:4000] if isinstance(
            requirement, str) else ""
        diagnosis = self._diagnoser.diagnose(requirement, evidence, blocked=blocked)
        failure_class = self._classify(diagnosis)
        required = self._required_confidence(reversible)

        rollback = RollbackKind.UNDO if reversible else RollbackKind.NONE

        alternatives = self._build_alternatives(
            diagnosis, failure_class, required
        )

        # Choose the recovery level / alternative.
        chosen: Optional[RecoveryAlternative] = None
        if failure_class is FailureClass.BLOCKED:
            level = RecoveryLevel.HUMAN
        elif failure_class is FailureClass.IRRECOVERABLE:
            level = RecoveryLevel.ARCHITECTURAL
        elif (not reversible) and competence < self.IRREVERSIBLE_CONFIDENCE_FLOOR:
            # Req 4.2 — irreversible action we are not competent to attempt.
            level = RecoveryLevel.HUMAN
        else:
            # Highest-utility alternative whose required confidence we can meet.
            for alt in alternatives:
                if alt.required_confidence <= competence:
                    chosen = alt
                    break
            level = chosen.level if chosen else RecoveryLevel.HUMAN

        return RecoveryPlan(
            goal_id=goal_id,
            failure_class=failure_class,
            level=level,
            rollback=rollback,
            alternatives=tuple(alternatives),
            chosen=chosen,
            reversible=reversible,
            note=_redact_note(getattr(diagnosis, "note", ""))
        )

    def _build_alternatives(
        self,
        diagnosis: RepairDiagnosis,
        failure_class: FailureClass,
        required: float,
    ) -> List[RecoveryAlternative]:
        """Generate recovery alternatives ordered by estimated utility desc.

        Each ``RepairAction`` becomes one ``RecoveryAlternative`` at a
        ``RecoveryLevel`` that escalates slightly for later actions. A BLOCKED
        failure escalates to HUMAN; a TRANSIENT failure stays at MICRO.
        """
        alternatives: List[RecoveryAlternative] = []
        raw_actions = getattr(diagnosis, "actions", [])
        if not isinstance(raw_actions, (list, tuple)):
            raw_actions = []
        for index, action in enumerate(list(raw_actions)[:20]):
            level = self._alternative_level(failure_class, index)
            utility = max(0.0, 1.0 - 0.1 * index)
            alternatives.append(
                RecoveryAlternative(
                    level=level,
                    description=str(action.description)[:500],
                    capability=str(getattr(
                        action.capability, "value", action.capability)
                    )[:100],
                    estimated_utility=utility,
                    required_confidence=required,
                )
            )
        # Already ordered by construction (utility decreasing), but sort to be safe.
        alternatives.sort(key=lambda a: a.estimated_utility, reverse=True)
        return alternatives

    def _alternative_level(
        self, failure_class: FailureClass, index: int
    ) -> RecoveryLevel:
        """Pick a ``RecoveryLevel`` for the ``index``-th alternative."""
        if failure_class is FailureClass.BLOCKED:
            return RecoveryLevel.HUMAN
        if failure_class is FailureClass.TRANSIENT:
            return RecoveryLevel.MICRO
        # First action stays LOCAL; later actions escalate slightly.
        if index <= 0:
            return RecoveryLevel.LOCAL
        if index == 1:
            return RecoveryLevel.ENVIRONMENTAL
        return RecoveryLevel.STRATEGIC

    # --------------------------------------------------------------- wiring

    def attach(self, kernel: Any) -> None:
        """Subscribe to ``verification.completed`` (Ch 52 — kernel-driven)."""
        # Identity, holding a reference: a bare id() set
        # aliases a new kernel that reuses a dead kernel's id
        # and silently never subscribes.
        if any(kernel is seen for seen in self._attached_kernels):
            return  # duplicate attach = duplicate recovery events
        if kernel.subscribe(
                "verification.completed",
                self._on_verification) is False:
            self.last_error = "recovery subscribe refused"
            return
        self._attached_kernels.append(kernel)
        self._kernel = kernel

    def _on_verification(self, event: Any) -> None:
        """React to a failure event, run ``recover()``, publish ``recovery.proposed``.

        Reads payload fields defensively and never raises into the kernel tick
        loop. Only failures (falsy ``satisfied``) are acted on; a missing
        ``goal_id`` skips recovery entirely.
        """
        try:
            payload = getattr(event, "payload", {}) or {}
            if not isinstance(payload, dict):
                payload = {}

            # Only a real True is satisfied; "false"/unknown
            # recovers. Satisfied beside any failure verdict
            # (success=False, ok="false", status=fail, an
            # error count, timed_out, a non-zero exit code)
            # is contradictory, not satisfied: it skipped
            # recovery for a failed requirement.
            if payload.get("satisfied") is True and not \
                    _result_failed(payload):
                return

            goal_id = payload.get("goal_id")
            if not isinstance(goal_id, str) or not goal_id:
                self.last_error = "recovery event skipped: no goal_id"
                return

            requirement = payload.get("requirement") or payload.get("description") or ""

            evidence = payload.get("evidence")
            if evidence is None:
                # Local import to keep the module import graph clean.
                from friday.verification.evidence_law import ExecutionEvidence

                evidence = ExecutionEvidence()

            reversible = payload.get("reversible") is True
            blocked = payload.get("blocked") is True
            competence = payload.get("competence", 0.0)
            if isinstance(competence, str):
                try:
                    competence = float(competence)
                except ValueError:
                    self.last_error = ("recovery event failed: "
                                       "ValueError: competence "
                                       "not a number")
                    return

            plan = self.recover(
                goal_id=goal_id,
                requirement=requirement,
                evidence=evidence,
                reversible=reversible,
                blocked=blocked,
                competence=competence,
            )

            if self._kernel is not None:
                tick = 0
                try:
                    raw_tick = self._kernel.health().get("tick", 0)
                    tick = raw_tick if isinstance(raw_tick, int) and not \
                        isinstance(raw_tick, bool) and \
                        0 <= raw_tick <= 2 ** 53 else 0
                except Exception:  # noqa: BLE001 — health must never break the loop
                    tick = 0
                proposed = make_event(
                    event_type="recovery.proposed",
                    source="recovery",
                    logical_time=tick + 1,
                    payload=plan.to_payload(),
                )
                delivered = self._kernel.publish_event(proposed)
                _count = None
                if isinstance(delivered, dict):
                    for _key in ("delivered", "count",
                                 "deliveries"):
                        if isinstance(delivered.get(_key),
                                      (int, float)) and not \
                                isinstance(delivered.get(_key),
                                           bool):
                            _count = delivered[_key]
                            break
                if delivered is False or (
                        isinstance(delivered, (int, float))
                        and not isinstance(delivered, bool)
                        and delivered <= 0) or (
                        _count is not None and _count <= 0) or \
                        _result_failed(delivered):
                    # A refused/undelivered proposal is not a
                    # recovery in flight; say so.
                    self.last_error = (
                        "recovery proposal was not delivered")
                else:
                    self.last_error = ""
        except Exception as exc:  # noqa: BLE001 - never break loop
            self.last_error = f"recovery event failed: {exc_note(exc)}"
            return
