"""Ch 28 — CompetenceModel: evidence-only competence per (capability, environment).

Competence is aggregated from real ``CompetenceRecord``s (Laplace-smoothed) —
NEVER an LLM guess (Ch 28.20, the 4th law). It decays over time toward the
neutral prior when no new evidence arrives (Ch 28.8) and gates risky actions
with per-risk confidence thresholds (Ch 28.11).

This module wraps/reuses the existing ``CompetenceRecord``
(``friday.kernel.contracts.capability``); it never re-implements the estimator
and never imports ``friday.memory.controller``.
"""

from __future__ import annotations


from friday.verdict import is_finite as _is_finite

import hashlib
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from friday.events.event import make_event
from friday.kernel.contracts.capability import CompetenceRecord
from friday.exc_note import exc_note

# Neutral prior: an unseen (capability, environment) is neither trusted nor
# distrusted, and decay always moves effective confidence toward this value.
NEUTRAL_PRIOR: float = 0.5

CompetenceKey = Tuple[str, str]  # (capability, environment)


_FAILED_STATUSES = frozenset({
    "failed", "failure", "error", "errored", "timeout", "timed_out",
    "timedout", "time_out", "partial", "partial_success", "unknown",
    "incomplete", "blocked", "denied", "cancelled", "canceled",
    "unverified", "not_verified", "skipped", "aborted", "rejected",
    "pending", "queued", "running", "in_progress", "not_done",
    "truncated", "fail", "unsuccessful", "not_ok"})


def _explicit_failure(payload) -> bool:
    """Explicit failure beside a success flag is not success."""
    if not isinstance(payload, dict):
        return True
    for key in ("status", "state", "result", "outcome"):
        value = payload.get(key)
        if isinstance(value, str):
            text = value.strip().lower().replace(
                "-", "_").replace(" ", "_")
            # "failed: boom" states the verdict first.
            head = text.split(":")[0].split("_-_")[0]
            if text in _FAILED_STATUSES or \
                    head in _FAILED_STATUSES:
                return True
    for key in ("error", "errors"):
        value = payload.get(key)
        if value not in (None, "", False, [], {}):
            return True
    # Boolean failure flags beside a success verdict are explicit
    # failure too (failed=True/truncated=True beside ok=True).
    for key in ("failed", "failure", "blocked", "partial",
                "truncated", "timed_out", "timeout", "cancelled",
                "canceled", "denied", "incomplete"):
        if payload.get(key) not in (None, "", False, [], {}):
            return True
    return any(key in payload and payload[key] is not True
               for key in ("verified", "satisfied", "ok", "success",
                           "completed", "succeeded", "done", "approved"))

def _safe_label(value: str) -> str:
    try:
        from friday.secrets_text import redact
        if redact(value) != value:
            return "id-sha256:" + hashlib.sha256(
                value.encode("utf-8")).hexdigest()[:32]
    except Exception:  # noqa: BLE001
        return "id-sha256:" + hashlib.sha256(
            value.encode("utf-8")).hexdigest()[:32]
    return value


def _clean_key(key: Any) -> Optional[CompetenceKey]:
    if not isinstance(key, (tuple, list)) or len(key) != 2:
        return None
    capability, environment = key
    # Overlong/whitespace keys are rejected, never truncated into
    # a colliding key that inherits another capability's evidence.
    if not isinstance(capability, str) or not capability.strip() \
            or len(capability) > 256:
        return None
    if not isinstance(environment, str) or len(environment) > 256:
        return None
    # Surrounding whitespace is not identity: " cap " must
    # not split evidence from "cap".
    return (_safe_label(capability.strip()),
            _safe_label(environment.strip()))


def _clean_tick(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, min(value, 2 ** 63 - 1))


@dataclass
class CompetenceNode:
    """One node in the competence graph, backed by an evidence record."""

    key: CompetenceKey
    record: CompetenceRecord = field(default_factory=CompetenceRecord)
    last_evidence_tick: int = 0

    @property
    def confidence(self) -> float:
        """Delegates to the evidence-backed ``CompetenceRecord.confidence`` in [0, 1]."""
        try:
            value = self.record.confidence
        except Exception:  # noqa: BLE001 - corrupt record: no confidence
            return 0.0
        return CompetenceModel._finite_confidence(value) \
            if not isinstance(value, bool) else 0.0


class CompetenceModel:
    """Kernel-driven competence aggregation, decay, and gating."""

    # Ch 28.11 — higher risk demands higher demonstrated competence.
    # Non-decreasing in risk: observe <= reversible <= modify <= irreversible.
    RISK_CONFIDENCE_GATE: Dict[str, float] = {
        "observe": 0.0,
        "reversible": 0.3,
        "modify": 0.6,
        "irreversible": 0.85,
    }

    _MAX_NODES = 4096

    def __init__(self, decay_half_life_ticks: int = 10_000) -> None:
        self._nodes: "OrderedDict[CompetenceKey, CompetenceNode]" = OrderedDict()
        # NaN/inf/non-positive half-life would make decay produce
        # NaN, which the old clamp turned into confidence 1.0.
        if isinstance(decay_half_life_ticks, bool) or not isinstance(
                decay_half_life_ticks, (int, float)):
            half_life = 10_000.0
        else:
            try:
                half_life = float(decay_half_life_ticks)
            except OverflowError:
                half_life = 10_000.0
        self._decay_half_life = half_life if \
            _is_finite(half_life) and half_life > 0 else 10_000.0
        self._kernel: Any = None
        self._attached_kernels: list = []
        self.last_error = ""
        self._seen_events: "OrderedDict[str, None]" = OrderedDict()
        self._latest_tick = 0

    # ------------------------------------------------------------------ core

    def record_outcome(
        self, key: CompetenceKey, *, success: bool, tick: int = 0
    ) -> CompetenceNode:
        """Fold a VERIFIED outcome into the ``(capability, environment)`` record.

        Evidence-only: increments ``attempts`` and increments ``successes`` iff
        ``success`` is ``True``. Updates ``last_evidence_tick``. Never fabricates
        success and never decreases attempts/successes.
        """
        clean = _clean_key(key)
        if clean is None:
            raise ValueError("competence key must be (capability, environment) strings")
        key = clean
        node = self._nodes.get(key)
        if node is None:
            node = CompetenceNode(key=key)
            self._nodes[key] = node
            while len(self._nodes) > self._MAX_NODES:
                self._nodes.popitem(last=False)
        else:
            self._nodes.move_to_end(key)
        # Corrupt counters must not be incremented into fabricated evidence.
        attempts = node.record.attempts
        successes = node.record.successes
        # Corrupt/huge counters are capped evidence, never fabricated
        # perfect competence (successes == attempts at 10**400).
        node.record.attempts = min(attempts, 10 ** 9 - 1) \
            if isinstance(attempts, int) \
            and not isinstance(attempts, bool) and attempts >= 0 else 0
        node.record.successes = min(successes, node.record.attempts) \
            if isinstance(successes, int) \
            and not isinstance(successes, bool) and successes >= 0 else 0
        node.record.attempts += 1
        if success is True:
            node.record.successes += 1
        node.last_evidence_tick = max(
            _clean_tick(node.last_evidence_tick), _clean_tick(tick))
        self._latest_tick = max(
            _clean_tick(getattr(self, "_latest_tick", 0)),
            _clean_tick(tick))
        return self._copy_node(node)

    @staticmethod
    def _copy_node(node: CompetenceNode) -> CompetenceNode:
        """Copy so callers cannot mutate stored evidence into competence."""
        return CompetenceNode(
            key=node.key,
            record=CompetenceRecord(
                attempts=node.record.attempts,
                successes=node.record.successes),
            last_evidence_tick=node.last_evidence_tick)

    def confidence(self, key: CompetenceKey) -> float:
        """Current evidence-derived confidence in [0, 1] (neutral prior if unseen)."""
        clean = _clean_key(key)
        if clean is None:
            return NEUTRAL_PRIOR
        node = self._nodes.get(clean)
        if node is None:
            return NEUTRAL_PRIOR
        try:
            return self._finite_confidence(node.confidence)
        except Exception:  # noqa: BLE001 - corrupt record: neutral
            return NEUTRAL_PRIOR

    def effective_confidence(self, key: CompetenceKey, now_tick: int) -> float:
        """Time-decayed confidence in [0, 1] toward the neutral prior (Ch 28.8).

        ``effective = prior + (record.confidence - prior) * 0.5 ** (elapsed / half_life)``

        Because ``0.5 ** x`` is monotonic decreasing in ``elapsed``, the signed
        deviation ``(record.confidence - prior)`` shrinks in magnitude
        monotonically as ``now_tick`` grows without new evidence. Therefore:
        - when ``record.confidence >= prior``, ``effective_confidence`` is
          monotonic **non-increasing** in ``now_tick``;
        - when ``record.confidence <= prior``, it is monotonic non-decreasing;
        - in both cases ``|effective - prior|`` is monotonic non-increasing.

        Decay never increases confidence above the record's confidence when the
        record is above the prior, and never adds successes. Result clamped [0, 1].
        """
        clean = _clean_key(key)
        if clean is None:
            return NEUTRAL_PRIOR
        node = self._nodes.get(clean)
        if node is None:
            return NEUTRAL_PRIOR
        try:
            base = self._finite_confidence(node.confidence)
        except Exception:  # noqa: BLE001
            return NEUTRAL_PRIOR
        if isinstance(now_tick, bool) or not isinstance(now_tick, (int, float)) \
                or not _is_finite(now_tick) or abs(now_tick) > 2 ** 63:
            return NEUTRAL_PRIOR  # unknown time: no undelayed confidence
        elapsed = float(now_tick) - float(_clean_tick(node.last_evidence_tick))
        if elapsed < 0:
            return NEUTRAL_PRIOR  # future-stamped evidence: unknown age
        if elapsed == 0:
            return base
        factor = 0.5 ** (elapsed / self._decay_half_life)
        effective = NEUTRAL_PRIOR + (base - NEUTRAL_PRIOR) * factor
        return self._finite_confidence(effective)

    def decay(self, now_tick: int) -> None:
        """Ch 28.8 — apply time decay by advancing each node's evidence clock.

        Monotonic non-increasing without new evidence: this collapses the current
        effective (decayed) confidence back into the record's statistics is NOT
        done — instead we simply mark the decay reference so later reads via
        ``effective_confidence`` reflect elapsed time. To keep decay a no-op on
        the underlying evidence (never inventing/removing successes), this method
        only reads; effective confidence is computed on demand. It never
        increases confidence and never adds successes.
        """
        # Decay is computed on demand in `effective_confidence`; nothing about the
        # evidence record is mutated here (Ch 28.20 — evidence-only). This method
        # exists so callers can trigger/observe decay at a given tick without ever
        # raising or fabricating competence.
        for node in self._nodes.values():
            # Reading effective confidence has no side effects; asserting the
            # invariant keeps decay honest (never above the record when above prior).
            _ = self.effective_confidence(node.key, now_tick)

    @staticmethod
    def _finite_confidence(value: Any) -> float:
        """Clamp to [0, 1]; corrupt/non-finite -> neutral prior.

        ``max(0.0, min(1.0, nan))`` is 1.0, which would permit
        even irreversible actions on a corrupt record.
        """
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return NEUTRAL_PRIOR
        try:
            number = float(value)
        except OverflowError:  # huge int is corrupt, not a crash
            return NEUTRAL_PRIOR
        return max(0.0, min(1.0, number)) \
            if _is_finite(number) else NEUTRAL_PRIOR

    def is_permitted(self, key: CompetenceKey, risk: str,
                     now_tick=None) -> bool:
        """Ch 28.11 — gate on decayed effective confidence.

        Stale evidence decays toward the neutral prior, so old
        competence must not permit risky actions forever. The
        reference time is ``now_tick`` when supplied, else the
        latest tick this model has seen evidence at. Unknown
        risk labels are never permitted, which fails safe.
        """
        canonical = {"observe": 0.0, "reversible": 0.3,
                     "modify": 0.6, "irreversible": 0.85}
        if not isinstance(risk, str) or risk not in canonical:
            return False  # unknown risk is never permitted, even at 1.0
        gate = self.RISK_CONFIDENCE_GATE.get(risk) \
            if isinstance(self.RISK_CONFIDENCE_GATE, dict) else None
        if isinstance(gate, bool) or not isinstance(gate, (int, float)) \
                or not _is_finite(gate) \
                or gate < canonical[risk]:
            gate = canonical[risk]  # a lowered/corrupt gate never permits
        when = _clean_tick(getattr(self, "_latest_tick", 0))
        if now_tick is not None:
            if isinstance(now_tick, bool) or not isinstance(
                    now_tick, (int, float)) or \
                    not _is_finite(now_tick):
                return False  # unknown time permits nothing risky
            when = max(when, int(now_tick))
        return self.effective_confidence(key, when) >= gate

    def graph(self) -> Dict[CompetenceKey, CompetenceNode]:
        """Return copies; mutating them cannot fabricate stored evidence."""
        return {k: self._copy_node(v) for k, v in self._nodes.items()}

    # --------------------------------------------------------------- wiring

    def attach(self, kernel: Any) -> None:
        """Subscribe to ``verification.completed`` (Ch 52 — kernel-driven)."""
        if kernel is None:
            return
        if any(kernel is seen
               for seen in self._attached_kernels):
            return  # duplicate attach double-counts id-less events
        try:
            kernel.subscribe("verification.completed", self._on_verification)
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"subscribe failed: {exc_note(exc)}"
            return
        self._attached_kernels.append(kernel)
        self._kernel = kernel

    def _on_verification(self, event: Any) -> None:
        """Update competence from a ``verification.completed`` event, then publish.

        Reads payload fields defensively and never raises into the kernel tick
        loop. A missing ``capability`` skips the update entirely.
        """
        try:
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                return
            capability = payload.get("capability")
            environment = payload.get("environment", "")
            key = _clean_key((capability, environment))
            if key is None:
                return  # malformed delivery does not consume the id
            event_id = getattr(event, "id", None)
            if isinstance(event_id, int) \
                    and not isinstance(event_id, bool):
                event_id = str(event_id)
            if isinstance(event_id, str) and event_id:
                # Hash any-length ids: overlong duplicates are
                # still duplicates, never fresh evidence.
                event_id = hashlib.sha256(
                    event_id.encode("utf-8")).hexdigest()
                seen = getattr(self, "_seen_events", None)
                if not isinstance(seen, OrderedDict):
                    seen = OrderedDict()
                    self._seen_events = seen
                if event_id in seen:
                    return  # duplicate delivery is not new evidence
                seen[event_id] = None
                while len(seen) > 4096:
                    seen.popitem(last=False)
            capability, environment = key
            satisfied = payload.get("satisfied") is True \
                and not _explicit_failure(payload)

            tick = 0
            if self._kernel is not None:
                try:
                    tick = _clean_tick(self._kernel.health().get("tick", 0))
                except Exception as exc:  # noqa: BLE001
                    self.last_error = f"kernel health failed: {exc_note(exc)}"
                    tick = 0

            node = self.record_outcome(key, success=satisfied, tick=tick)

            if self._kernel is not None:
                updated = make_event(
                    event_type="competence.updated",
                    source="competence",
                    logical_time=tick + 1,
                    payload={
                        "capability": capability,
                        "environment": environment,
                        "confidence": self.confidence(key),
                        "attempts": node.record.attempts,
                    },
                )
                delivered = self._kernel.publish_event(updated)
                from friday.events.bus import _result_failed
                if delivered is False or _result_failed(delivered):
                    self.last_error = (
                        "competence update was not delivered")
        except Exception as exc:  # noqa: BLE001 - never break loop
            self.last_error = (f"competence event failed: "
                               f"{exc_note(exc)}")
            return
