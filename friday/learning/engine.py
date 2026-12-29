"""Ch 15 — the LearningEngine: orchestrate discover → generalize → validate over verified experience.

The :class:`LearningEngine` is the kernel-attached orchestrator of the M9 learning pipeline. It folds
one :class:`VerifiedExperience` at a time through :class:`PatternDiscovery` (patterns emerge from
*repeated* verified experience, never a single success — Ch 15.5), :class:`Generalizer` (lift a
specific pattern into a transferable :class:`Principle` — Ch 15.6/15.9), and
:class:`LearningValidator` (promote only after measurable, verified improvement — Ch 15.4/15.19),
returning a :class:`LearningStep` audit record of what the pipeline did.

This module implements the *pure core* of that orchestration: :meth:`LearningEngine.ingest` is
deterministic and side-effect free with respect to its return value, so it is directly unit- and
property-testable. Kernel wiring (``attach`` + event handlers + emissions), improvement tracking, and
unlearning are layered on in later tasks; the class is structured so they slot in without disturbing
the pure pipeline.

Isolation (Property 1 / Req 5.2): this module holds only pure orchestration logic over the plain data
models in :mod:`friday.learning.models` and its sibling collaborators. It MUST NOT import
``friday.memory.controller``, ``friday.memory.runtime``, or any ``friday.competence`` module, and MUST
NOT reference ``FridayMemory``/``MemoryStore`` — like M8 Reflection, it proposes procedural writes only
by emitting ``memory.candidate`` events, never by touching memory directly. No literal application
name, site name, or URL appears here (Axiom 15).
"""

from __future__ import annotations

import logging

import hashlib

from friday.verdict import strict_number as _strict_number

from collections import OrderedDict
from typing import Any, Dict, List, Optional

from friday.secrets_text import redact as _redact_text


def _clean_text(value: Any, limit: int = 512) -> str:
    if not isinstance(value, str):
        return ""
    try:
        return _redact_text(value)[:limit]
    except Exception:  # noqa: BLE001
        return "[withheld]"


def _clean_id(value: Any, limit: int = 512) -> str:
    """Overlong/secret identity hashes, never truncates into an alias."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        secret = _redact_text(value) != value
    except Exception:  # noqa: BLE001
        secret = True
    if len(value) <= limit and not secret:
        return value
    return "id-sha256:" + hashlib.sha256(
        value.encode("utf-8")).hexdigest()[:32]


_FAILED_STATUSES = frozenset({
    "failed", "failure", "error", "timeout", "timed_out", "partial",
    "unknown", "incomplete", "blocked", "denied", "cancelled", "canceled"})


def _explicit_failure(payload) -> bool:
    if not isinstance(payload, dict):
        return True
    for key in ("status", "state", "result", "outcome"):
        value = payload.get(key)
        if isinstance(value, str):
            norm = value.strip().lower().replace(
                "-", "_").replace(" ", "_").strip("._:")
            tokens = [t for t in norm.split("_") if t]
            if norm in _FAILED_STATUSES or any(
                    t in _FAILED_STATUSES or t in (
                        "fail", "fails", "unverified",
                        "undelivered", "unsuccessful")
                    for t in tokens) or norm.startswith(
                        ("error_", "failed_", "not_")):
                return True
    for key in ("error", "errors"):
        _v = payload.get(key)
        # Exact empties only: error=0 is a present error
        # code, not False (0 == False hid it).
        if _v is not None and _v is not False and _v != "" \
                and _v != [] and _v != {}:
            return True
    # Boolean failure flags beside a success verdict are explicit
    # failure too (failed=True/truncated=True beside ok=True).
    for key in ("failed", "failure", "blocked", "partial",
                "truncated", "timed_out", "timeout", "cancelled",
                "canceled", "denied", "incomplete"):
        _v = payload.get(key)
        if _v is not None and _v is not False and _v != "" \
                and _v != [] and _v != {}:
            return True
    return any(key in payload and payload[key] is not True
               for key in ("verified", "satisfied", "ok", "success",
                           "completed", "succeeded", "done", "approved"))


def _bounded_put(store, key, value, cap=4096):
    store[key] = value
    if hasattr(store, "move_to_end"):
        store.move_to_end(key)
    while len(store) > cap:
        store.popitem(last=False)

from friday.events.event import make_event
from friday.learning.generalization import Generalizer
from friday.learning.models import (
    CompetenceKey,
    LearningStep,
    Principle,
    ValidationStatus,
    VerifiedExperience,
)
from friday.learning.patterns import PatternDiscovery
from friday.learning.validation import LearningValidator
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

# Neutral competence prior: an unseen (capability, environment) is neither trusted nor distrusted.
# Mirrors the M8 CompetenceModel ``NEUTRAL_PRIOR`` precedent WITHOUT importing it (import boundary,
# Req 5.2) — the pure ingest derives a deterministic baseline/observed pair from the experience's
# own signed ``competence_delta`` so ``observed - baseline`` equals that measured delta.
_NEUTRAL_PRIOR: float = 0.5


class LearningEngine:
    """Ch 15 — orchestrate pattern discovery, generalization, and validated promotion."""

    def __init__(
        self,
        discovery: Optional[PatternDiscovery] = None,
        generalizer: Optional[Generalizer] = None,
        validator: Optional[LearningValidator] = None,
        *,
        min_repetitions: int = 3,
    ) -> None:
        self._discovery = discovery if discovery is not None \
            else PatternDiscovery(min_repetitions=min_repetitions)
        self._generalizer = generalizer if generalizer is not None \
            else Generalizer()
        self._validator = validator if validator is not None \
            else LearningValidator()
        # Kernel handle, set on attach(); emissions are no-ops until then (mirrors M8 Reflection).
        self._kernel: Any = None
        self.last_error: str = ""
        self._last_tick: int = 0
        # Per-goal cached (capability, environment) context from competence.updated /
        # memory.integrated so a reflection.completed lacking inline context can still build a
        # VerifiedExperience. Purely engine-owned state; never touches memory (Property 1).
        self._contexts: "OrderedDict[str, CompetenceKey]" = OrderedDict()
        # Principles generalized so far, keyed by id. Populated as validated learnings accrue;
        # later tasks (improvement tracking / unlearning / kernel emissions) build on this state.
        self._principles: "OrderedDict[str, Principle]" = OrderedDict()
        # Retired principle ids (Ch 15 unlearning): a retired principle stays discoverable for audit
        # but is NEVER proposed for procedural promotion again.
        self._retired: "OrderedDict[str, None]" = OrderedDict()
        # Per-key ordered confidence history, populated ONLY from competence.updated evidence
        # (via ``_record_competence``). ``improvement`` reads latest - first from this — it is never
        # fabricated. Ordered by observation (insertion) order.
        # key -> [first, latest] aggregate; bounded keys, no list growth.
        self._competence_history: "OrderedDict[CompetenceKey, List[float]]" \
            = OrderedDict()
        self._seen_events: "OrderedDict[str, None]" = OrderedDict()

    def ingest(self, experience: VerifiedExperience) -> LearningStep:
        """Fold one verified experience through discover → generalize → validate; return the step.

        Learns ONLY from verified experience (Ch 15.19): an experience whose ``verified`` is not
        ``True`` is dropped and yields an empty :class:`LearningStep` (nothing discovered, generalized,
        or validated). A verified experience is observed by :class:`PatternDiscovery`; until the same
        ``(capability, environment, outcome_signature)`` has recurred at least ``min_repetitions``
        times no pattern emerges and the step stays empty. Once a :class:`DiscoveredPattern` is
        returned it is generalized into a :class:`Principle` and validated against the experience's own
        signed competence signal.

        Deterministic and side-effect free with respect to its return value.
        """

        # Hard gate (Ch 15.19): learn only from verified experience.
        if getattr(experience, "verified", None) is not True:
            return LearningStep(discovered=None, generalized=None, validation=None)

        # Discover: a pattern only emerges from repeated verified evidence (Ch 15.5).
        pattern = self._discovery.observe(experience)
        if pattern is None:
            return LearningStep(discovered=None, generalized=None, validation=None)

        # Generalize: lift the specific pattern into a transferable principle (Ch 15.6/15.9).
        principle = self._generalizer.generalize(pattern)
        _bounded_put(self._principles, principle.id, principle)
        if principle.id in self._retired:
            # A retired principle is never proposed again.
            from friday.learning.models import ValidationResult, ValidationStatus
            return LearningStep(
                discovered=pattern, generalized=principle,
                validation=ValidationResult(
                    status=ValidationStatus.REJECTED,
                    principle_id=principle.id, improvement=0.0,
                    reason="principle retired (unlearned)"))

        # Validate: promote only after measurable, verified improvement (Ch 15.4). The baseline is
        # the neutral prior; the observed value carries the experience's signed competence delta, so
        # the validator's improvement (observed - baseline) equals that measured delta.
        delta = _strict_number(getattr(experience, "competence_delta", None))
        delta = max(-1.0, min(1.0, delta)) if delta is not None else 0.0
        baseline = _NEUTRAL_PRIOR
        observed = _NEUTRAL_PRIOR + delta
        validation = self._validator.validate(
            principle,
            baseline=baseline,
            observed=observed,
            verified=experience.verified,
        )

        return LearningStep(discovered=pattern, generalized=principle, validation=validation)

    # ------------------------------------------------------------------ #
    # Improvement tracking (Req 1.11) — real, never fabricated.
    # ------------------------------------------------------------------ #
    def _record_competence(self, key: CompetenceKey, confidence: float) -> None:
        """Append one observed confidence for ``key`` in observation order (competence.updated only).

        This is the ONLY writer of competence history. The kernel ``competence.updated`` handler
        (task 2.3) calls it with the payload's ``(capability, environment)`` key and ``confidence``;
        ``improvement`` then reads latest - first from what was actually observed here — nothing is
        derived, inferred, or fabricated.
        """

        number = _strict_number(confidence)
        if number is None or not 0.0 <= number <= 1.0:
            # Out-of-range confidence is corrupt evidence, not a
            # clampable 0/1 that fabricates improvement.
            self.last_error = "competence confidence ignored: out of range"
            logger.warning("learning %s", self.last_error)
            return
        existing = self._competence_history.get(key)
        if existing is None:
            _bounded_put(self._competence_history, key, [number, number])
        else:
            existing[1] = number
            self._competence_history.move_to_end(key)

    def improvement(self, key: CompetenceKey) -> float:
        """Signed measured competence delta for ``key`` since its first observation (Ch 15 / Req 1.11).

        Returns ``0.0`` for an unseen key (never fabricated) and otherwise the signed difference
        between the latest and first observed confidence for that ``(capability, environment)`` key,
        derived only from ``competence.updated`` evidence recorded via :meth:`_record_competence`.
        """

        # Stored keys are cleaned identities (secret-shaped or
        # overlong parts hashed by the event handler); clean the
        # lookup key the same way or a secret-shaped environment
        # name would record evidence improvement() can never find.
        # _clean_id itself never raises (non-str -> ""); a
        # malformed key shape is simply unseen, never a crash
        # and never a two-character string aliasing a real key.
        if not isinstance(key, (tuple, list)) or len(key) != 2:
            return 0.0
        clean_key = (_clean_id(key[0], 256),
                     _clean_id(key[1], 256))
        history = self._competence_history.get(clean_key)
        if not history or len(history) != 2:
            return 0.0
        first = _strict_number(history[0])
        latest = _strict_number(history[1])
        if first is None or latest is None:
            return 0.0
        return max(-1.0, min(1.0, latest - first))

    # ------------------------------------------------------------------ #
    # Unlearning (Req 1.10) — retire a decayed validated principle.
    # ------------------------------------------------------------------ #
    def unlearn(self, principle_id: str, reason: str) -> Principle:
        """Retire a validated principle whose confidence dropped below the retire floor (Ch 15 unlearning).

        Confirms the principle's current confidence is at/below the validator's retire floor via
        :meth:`LearningValidator.should_unlearn`, then marks it retired so it is no longer proposed
        for procedural promotion, and returns the retired :class:`Principle`.

        Raises ``KeyError`` if ``principle_id`` is unknown, and ``ValueError`` if the principle's
        confidence has not decayed to/below the retire floor (retiring a still-confident principle
        would be unfounded).
        """

        if not isinstance(principle_id, str):
            raise KeyError("unknown principle")
        principle = self._principles[principle_id]  # KeyError on unknown id.

        if not self._validator.should_unlearn(principle, principle.confidence):
            # Never echo caller reason/id into an exception: it may
            # carry secret material into logs.
            raise ValueError(
                "principle confidence is above the retire floor; "
                "refusing to unlearn")

        # Mark retired: no longer proposed for procedural promotion.
        _bounded_put(self._retired, principle_id, None)
        try:
            reason = _redact_text(_clean_text(reason))[:512]
        except Exception:  # noqa: BLE001
            reason = "<reason withheld>"
        # Emit exactly one learning.unlearned when a kernel is attached (Req 1.12 / Property 9).
        self._emit(
            "learning.unlearned",
            {
                "principle_id": principle_id,
                "reason": reason,
                "confidence": _strict_number(principle.confidence) or 0.0,
            },
        )
        return principle

    # ------------------------------------------------------------------ #
    # Kernel wiring (Req 1.7/1.8/1.9/1.12/1.13, 5.1/5.2) — subscribe to the M8
    # stream, fold verified experience through ingest(), emit learning events.
    #
    # Every handler reads payload fields defensively via ``.get(...)`` and wraps
    # its body in try/except so a malformed or partial event is skipped WITHOUT
    # raising into the kernel tick loop (Req 1.13). Emissions flow only through
    # ``make_event`` + ``kernel.publish_event`` — the engine never touches memory
    # directly (Property 1); procedural writes are proposed via memory.candidate.
    # ------------------------------------------------------------------ #
    def attach(self, kernel: Any) -> None:
        """Subscribe to reflection.completed / memory.integrated / competence.updated."""
        if kernel is None:
            return
        if self._kernel is kernel and getattr(
                self, "_attached_kernel", None) is kernel:
            return  # re-attach must not double-subscribe
        self._kernel = kernel
        self._attached_kernel = kernel
        for topic, handler in (
                ("reflection.completed", self._on_reflection_completed),
                ("memory.integrated", self._on_memory_integrated),
                ("competence.updated", self._on_competence_updated)):
            try:
                kernel.subscribe(topic, handler)
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"subscribe {topic} failed: {exc_note(exc)}"
                logger.warning("learning %s", self.last_error)

    def _on_reflection_completed(self, event: Any) -> None:
        """Fold a reflection.completed event into ingest(); emit learning outcomes.

        Builds a :class:`VerifiedExperience` defensively from the payload plus any
        cached ``(capability, environment)`` context. Skips (never raises) when a
        required field is absent (Req 1.13). Only a ``verified is True`` experience
        can produce ``learning.validated`` + a procedural ``memory.candidate``
        (Property 1); ingest itself enforces the same hard gate.
        """
        try:
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                return
            goal_id = _clean_id(payload.get("goal_id"))
            if not goal_id:
                return
            prediction_error = _strict_number(payload.get("prediction_error"))
            if prediction_error is None:
                return

            capability, environment = self._resolve_context(payload, goal_id)
            outcome_signature = _clean_id(payload.get("outcome_signature"))
            if not outcome_signature.strip():
                # No outcome identity: deriving one from context
                # would aggregate unrelated outcomes into a pattern.
                return

            event_id = getattr(event, "id", None)
            if isinstance(event_id, str) and event_id:
                event_id = hashlib.sha256(
                    event_id.encode("utf-8")).hexdigest()
                if event_id in self._seen_events:
                    return  # duplicate delivery is not repetition
                _bounded_put(self._seen_events, event_id, None)
            verified = payload.get("verified") is True \
                and not _explicit_failure(payload)
            delta = _strict_number(payload.get("competence_delta", 0.0))
            logical = payload.get("logical_time")
            wall = _strict_number(payload.get("wall_time", 0.0))
            experience = VerifiedExperience(
                goal_id=goal_id,
                capability=capability,
                environment=environment,
                outcome_signature=outcome_signature,
                prediction_error=prediction_error,
                verified=verified,
                competence_delta=delta if delta is not None else 0.0,
                logical_time=logical if isinstance(logical, int)
                and not isinstance(logical, bool) and logical >= 0
                else self._next_tick(),
                wall_time=wall if wall is not None and wall >= 0 else 0.0,
            )

            self._ingest_and_emit(experience)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("learning %s", self.last_error)
            return

    def _on_memory_integrated(self, event: Any) -> None:
        """Cache any (capability, environment) context carried by memory.integrated.

        ``memory.integrated`` reports Memory's decision on a candidate; it may
        carry the capability/environment the candidate related to. Caching that
        context lets a later reflection.completed build a full experience. Reads
        defensively; never raises (Req 1.13).
        """
        try:
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                return
            goal_id = _clean_id(
                payload.get("goal_id") or payload.get("source_goal_id"))
            capability = payload.get("capability")
            environment = payload.get("environment")
            if goal_id and (capability is not None or environment is not None):
                cached = self._contexts.get(goal_id, ("", ""))
                _bounded_put(self._contexts, goal_id, (
                    _clean_id(capability, 256)
                    if capability is not None else cached[0],
                    _clean_id(environment, 256)
                    if environment is not None else cached[1],
                ))
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("learning %s", self.last_error)
            return

    def _on_competence_updated(self, event: Any) -> None:
        """Record observed competence per (capability, environment) from competence.updated.

        This is the sole feed for :meth:`improvement` (real, never fabricated). Also
        caches the context so reflection.completed can resolve capability/environment.
        Reads defensively; never raises (Req 1.13).
        """
        try:
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                return
            raw_cap = payload.get("capability")
            raw_env = payload.get("environment")
            if (isinstance(raw_cap, str) and len(raw_cap) > 256) or (
                    isinstance(raw_env, str) and len(raw_env) > 256):
                return
            capability = _clean_id(raw_cap, 256)
            environment = _clean_id(raw_env, 256)
            confidence = _strict_number(payload.get("confidence"))
            if not capability or confidence is None:
                return
            key: CompetenceKey = (capability, environment)
            self._record_competence(key, confidence)
            goal_id = _clean_id(
                payload.get("goal_id") or payload.get("source_goal_id"))
            if goal_id:
                _bounded_put(self._contexts, goal_id, key)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("learning %s", self.last_error)
            return

    # --- emission helpers --------------------------------------------------
    def _ingest_and_emit(self, experience: VerifiedExperience) -> None:
        """Run the pure pipeline and translate its LearningStep into kernel events."""
        step = self.ingest(experience)

        # A pattern crossing the repetition threshold (Req 1.7 / Property 2).
        if step.discovered is not None:
            self._emit(
                "learning.pattern_discovered",
                {
                    "signature": step.discovered.signature,
                    "support": step.discovered.support,
                    "capability": step.discovered.capability,
                    "environment": step.discovered.environment,
                },
            )

        validation = step.validation
        if validation is None:
            return

        delta = _strict_number(getattr(experience, "competence_delta", None))
        delta = max(-1.0, min(1.0, delta)) if delta is not None else 0.0
        baseline = _NEUTRAL_PRIOR
        observed = _NEUTRAL_PRIOR + delta

        if validation.status is ValidationStatus.VALIDATED:
            # Validated learning (Req 1.8 / Property 3): announce it AND propose a
            # verified procedural memory.candidate — the ONLY way the engine touches
            # memory (Property 1). NEVER emitted for an unverified experience.
            self._emit(
                "learning.validated",
                {
                    "principle_id": validation.principle_id,
                    "improvement": validation.improvement,
                    "baseline": baseline,
                    "observed": observed,
                    # Additive identity (M17): the (capability, environment) the
                    # SkillEvolutionPipeline keys on, so real learning events — not
                    # just synthetic ones — carry the skill identity. JSON-safe
                    # strings; "" when genuinely unavailable. Extra keys only;
                    # existing consumers are unaffected.
                    "capability": str(experience.capability),
                    "environment": str(experience.environment),
                },
            )
            material = f"{experience.capability}\x00{experience.environment}"
            context_hash = hashlib.sha256(material.encode("utf-8")).hexdigest()
            principle = self._principles.get(validation.principle_id)
            content = _clean_text(
                principle.statement, 2000) \
                if principle is not None else _clean_id(
                    validation.principle_id)
            self._emit(
                "memory.candidate",
                {
                    "verified": True,
                    "kind": "pattern",
                    "content": content,
                    "context_hash": context_hash,
                    "competence_delta": delta,
                    "capability": experience.capability,
                    "environment": experience.environment,
                },
            )
        elif validation.status is ValidationStatus.REJECTED:
            # Rejected learning (Req 1.9 / Property 3): announce ONLY — no procedural
            # memory.candidate is ever emitted for a rejected learning.
            self._emit(
                "learning.rejected",
                {
                    "principle_id": validation.principle_id,
                    "reason": validation.reason,
                    # Additive identity (M17): same (capability, environment) key the
                    # pipeline uses, so a rejected skill can be disqualified by real
                    # events too. JSON-safe strings; "" when unavailable. Extra keys
                    # only; existing consumers are unaffected.
                    "capability": str(experience.capability),
                    "environment": str(experience.environment),
                },
            )

    def _resolve_context(self, payload: Dict[str, Any], goal_id: Any) -> CompetenceKey:
        """Best (capability, environment) from the payload, else cached context, else empty."""
        capability = payload.get("capability")
        environment = payload.get("environment")
        cached = self._contexts.get(_clean_id(goal_id), ("", ""))

        def _label(value, fallback):
            if value is None:
                return fallback
            # Overlong labels are unknown, never truncated aliases.
            if not isinstance(value, str) or len(value) > 256:
                return ""
            return _clean_id(value, 256)

        return (_label(capability, cached[0]),
                _label(environment, cached[1]))

    def _emit(self, event_type: str, payload: Dict[str, Any]) -> bool:
        """Publish a learning event; True only when delivered."""
        if self._kernel is None:
            return False
        try:
            event = make_event(
                event_type=event_type,
                source="learning",
                logical_time=self._next_tick(),
                payload=payload,
            )
            self._kernel.publish_event(event)
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"emit {event_type} failed: "
                               f"{exc_note(exc)}")
            logger.warning("learning %s", self.last_error)
            return False

    def _next_tick(self) -> int:
        """Monotonic logical time; health failure never rewinds."""
        try:
            raw_tick = self._kernel.health().get("tick", 0)
            tick = raw_tick + 1 if isinstance(raw_tick, int) \
                and not isinstance(raw_tick, bool) and raw_tick >= 0 \
                else self._last_tick + 1
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"kernel health failed: "
                               f"{exc_note(exc)}")
            logger.warning("learning %s", self.last_error)
            tick = self._last_tick + 1
        self._last_tick = max(self._last_tick + 1, tick)
        return self._last_tick
