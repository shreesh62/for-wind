"""Ch 13 — ReflectionEngine: compare prediction to reality, propose learning.

Reflection proposes; Memory decides (Ch 13.16 / 14.8). This engine NEVER writes
long-term memory directly — it only emits ``memory.candidate`` kernel events. It
subscribes to action/verification/goal events, computes prediction error against
the M4 ``PredictedOutcome``, answers the FAS Ch 13.5 "5 Questions" at four scales
(Ch 13.13), calibrates confidence, and stays purely reactive (never raising into
the kernel tick loop).

Isolation (Property 1 / Req 1.1, 5.2): this module MUST NOT import
``friday.memory.*``, ``friday.competence.*``, or ``friday.recovery.*``, and MUST
NOT reference ``FridayMemory``/``MemoryStore``. The ONLY way it touches memory is
by emitting the ``memory.candidate`` kernel event.
"""

from __future__ import annotations

import logging

import hashlib

from friday.verdict import is_finite as _is_finite

import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from friday.deliberation.candidate import PredictedOutcome
from friday.events.event import make_event
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


def _clamp01(value: Any, fallback: float = 0.0) -> float:
    """Clamp to [0, 1]; bool/str/non-finite -> ``fallback`` (never 1)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return fallback
    return max(0.0, min(1.0, number)) if _is_finite(number) else fallback


def _clean_text(value: Any, limit: int = 512) -> str:
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value)[:limit]
    except Exception:  # noqa: BLE001
        return "[withheld]"


def _safe_id(value: Any, limit: int = 512) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        from friday.secrets_text import redact
        clean = redact(value)
    except Exception:  # noqa: BLE001
        clean = ""
    if len(value) <= limit and clean == value:
        return value
    return "id-sha256:" + hashlib.sha256(
        value.encode("utf-8")).hexdigest()[:32]


def _clean_reason_text(value: Any) -> str:
    text = value[:256] if isinstance(value, str) else ""
    try:
        from friday.secrets_text import redact
        return redact(text)[:256]
    except Exception:  # noqa: BLE001
        return "[withheld]"


def _clean_beliefs(value: Any, limit: int = 512) -> Tuple[str, ...]:
    """Bounded tuple of belief strings; a bare string is ONE belief."""
    if isinstance(value, str):
        return (_clean_text(value),) if value else ()
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(_clean_text(v) for v in value[:limit]
                 if isinstance(v, str))


_FAILED_STATUSES = frozenset({
    "failed", "failure", "error", "timeout", "timed_out", "partial",
    "unknown", "incomplete", "blocked", "denied", "cancelled", "canceled"})


def _explicit_failure(payload) -> bool:
    if not isinstance(payload, dict):
        return True
    for key in ("status", "state", "result", "outcome"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip().lower().replace(
                "-", "_").replace(" ", "_") in _FAILED_STATUSES:
            return True
    for key in ("error", "errors"):
        if payload.get(key) not in (None, "", False, [], {}):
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

class ReflectionScale(str, Enum):
    """Ch 13.13 — the four scales at which reflection happens."""

    MICRO = "micro"      # per action
    TASK = "task"        # per task (group of actions)
    GOAL = "goal"        # per goal
    SESSION = "session"  # per session


@dataclass(frozen=True)
class FiveQuestions:
    """Ch 13.5 — the five reflection questions, as booleans/scores."""

    reality_changed_as_expected: bool      # Q1 did reality change as predicted?
    progress_increased: bool               # Q2 did progress toward the goal increase?
    assumptions_wrong: bool                # Q3 were any assumptions wrong?
    new_knowledge: Tuple[str, ...]         # Q4 what new knowledge was gained?
    should_change_behavior: bool           # Q5 should behavior change next time?

    def __post_init__(self) -> None:
        for name in ("reality_changed_as_expected", "progress_increased",
                     "assumptions_wrong", "should_change_behavior"):
            object.__setattr__(self, name, getattr(self, name) is True)
        object.__setattr__(
            self, "new_knowledge", _clean_beliefs(self.new_knowledge, 32))


@dataclass(frozen=True)
class ReflectionRecord:
    """Ch 13 — an immutable record of one reflection (audit-grade)."""

    goal_id: str
    scale: ReflectionScale
    capability: str
    environment: str
    predicted_beliefs: Tuple[str, ...]
    observed_beliefs: Tuple[str, ...]
    predicted_confidence: float
    prediction_error: float                # 0..1 — 0 = perfect prediction
    questions: FiveQuestions
    verified: bool                         # was the triggering experience verified?
    calibration_delta: float = 0.0         # signed: predicted_conf - observed_accuracy
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        object.__setattr__(self, "goal_id", _safe_id(self.goal_id))
        if not isinstance(self.scale, ReflectionScale):
            object.__setattr__(self, "scale", ReflectionScale.MICRO)
        if not isinstance(self.questions, FiveQuestions):
            object.__setattr__(self, "questions", FiveQuestions(
                reality_changed_as_expected=False,
                progress_increased=False, assumptions_wrong=True,
                new_knowledge=(), should_change_behavior=True))
        object.__setattr__(self, "capability", _clean_text(self.capability, 256))
        object.__setattr__(self, "environment", _clean_text(self.environment, 256))
        object.__setattr__(self, "predicted_beliefs",
                           _clean_beliefs(self.predicted_beliefs))
        object.__setattr__(self, "observed_beliefs",
                           _clean_beliefs(self.observed_beliefs))
        object.__setattr__(
            self, "predicted_confidence",
            _clamp01(self.predicted_confidence))
        object.__setattr__(
            self, "prediction_error",
            _clamp01(self.prediction_error, fallback=1.0))
        # "false"/1/None are not verified, ever.
        object.__setattr__(self, "verified", self.verified is True)
        object.__setattr__(
            self, "id",
            _safe_id(self.id) if isinstance(self.id, str) and self.id.strip()
            else uuid.uuid4().hex)
        delta = self.calibration_delta
        object.__setattr__(
            self, "calibration_delta",
            float(max(-1.0, min(1.0, delta)))
            if isinstance(delta, (int, float))
            and not isinstance(delta, bool)
            and _is_finite(delta) else 0.0)

    def to_candidate_payload(self) -> Dict[str, Any]:
        """Project into a ``memory.candidate`` payload (verified-only downstream gate).

        ``verified`` is copied verbatim so Memory's hard gate (Ch 14.22) sees the
        exact triggering-experience flag. ``kind`` is ``pattern`` when behavior
        should change, otherwise ``turn``. ``competence_delta`` is a small signed
        nudge derived from whether the experience was verified and how large the
        prediction error was.
        """
        should_change = self.questions.should_change_behavior is True
        kind = "pattern" if should_change else "turn"

        # Small signed competence nudge: reward verified low-error experience,
        # penalize high-error experience. Bounded and evidence-shaped, not an
        # authoritative competence value (that lives in the CompetenceModel).
        error_value = _clamp01(self.prediction_error, fallback=1.0)
        if self.verified is True and error_value < 0.5:
            competence_delta = 0.05 * (1.0 - error_value)
        elif error_value > 0.5:
            competence_delta = -0.05 * error_value
        else:
            competence_delta = 0.0

        def _safe(value):
            text = value[:256] if isinstance(value, str) else ""
            try:
                from friday.secrets_text import redact
                return redact(text)[:256]
            except Exception:  # noqa: BLE001
                return "<withheld>"
        capability = _safe(self.capability)
        environment = _safe(self.environment)
        scale = self.scale if isinstance(
            self.scale, ReflectionScale) else ReflectionScale.MICRO
        error = _clamp01(self.prediction_error, fallback=1.0)
        content = (
            f"[{scale.value}] capability={capability or '-'} "
            f"environment={environment or '-'} "
            f"prediction_error={error:.2f} "
            f"verified={self.verified is True}"
        )

        material = f"{capability}\x00{environment}"
        context_hash = hashlib.sha256(material.encode("utf-8")).hexdigest()

        return {
            "verified": self.verified is True,
            "kind": kind,
            "content": content,
            "context_hash": context_hash,
            "competence_delta": float(competence_delta),
            "source_goal_id": _safe(self.goal_id),
            "capability": capability,
            "environment": environment,
        }


class ConfidenceCalibrator:
    """Ch 13 — tracks predicted-confidence vs observed-accuracy over time."""

    def __init__(self) -> None:
        # Each sample is (predicted_confidence in [0,1], accuracy 1.0/0.0).
        # Bounded: calibration is a recent-window statistic.
        self._samples: "deque[Tuple[float, float]]" = deque(maxlen=1000)

    def observe(self, predicted_confidence: float, was_accurate: bool) -> None:
        """Record one (predicted_confidence, accuracy) sample."""
        if isinstance(predicted_confidence, bool) or not isinstance(
                predicted_confidence, (int, float)) \
                or not _is_finite(predicted_confidence) \
                or not 0.0 <= predicted_confidence <= 1.0:
            return  # corrupt confidence is not a calibration sample
        pc = float(predicted_confidence)
        accuracy = 1.0 if was_accurate is True else 0.0
        self._samples.append((pc, accuracy))

    @property
    def calibration_error(self) -> float:
        """Mean |predicted_confidence - observed_accuracy|, in [0, 1].

        Returns ``1.0`` when there are no samples: unknown calibration
        is maximally uncertain, never perfect.
        """
        samples = [s for s in list(self._samples)[:1000]
                   if isinstance(s, (list, tuple)) and len(s) == 2
                   and all(isinstance(x, (int, float))
                           and not isinstance(x, bool)
                           and _is_finite(x) and 0.0 <= x <= 1.0
                           for x in s)]
        if not samples:
            return 1.0
        total = sum(abs(pc - accuracy) for pc, accuracy in samples)
        error = total / len(samples)
        return _clamp01(error, fallback=1.0)


def _prediction_error(expected: List[str], observed: List[str]) -> float:
    """Jaccard-distance prediction error in [0, 1].

    - Empty expected → 0.0 (nothing predicted, nothing to be wrong about).
    - Exact set match → 0.0.
    - Non-empty expected with ZERO overlap → 1.0.
    - Otherwise 1 - |intersection| / |union| (Jaccard distance), clamped [0, 1].
    """
    expected_set = set(expected)
    observed_set = set(observed)
    if not expected_set:
        return 0.0
    if expected_set == observed_set:
        return 0.0
    intersection = expected_set & observed_set
    if not intersection:
        return 1.0
    union = expected_set | observed_set
    error = 1.0 - (len(intersection) / len(union))
    return _clamp01(error, fallback=1.0)


class ReflectionEngine:
    """Kernel-driven reflection. Subscribes to events; emits memory candidates."""

    def __init__(self, calibrator: Optional[ConfidenceCalibrator] = None) -> None:
        self._calibrator = calibrator
        self._kernel: Any = None
        self.last_error: str = ""
        self._last_tick: int = 0
        # Cache of the last PredictedOutcome seen per goal_id (from action.executed)
        # so a later verification.completed without an inline prediction can reflect.
        self._seen_events: "OrderedDict[str, None]" = OrderedDict()
        self._predictions: "OrderedDict[str, PredictedOutcome]" = OrderedDict()
        # Cache of the last (capability, environment) seen per goal_id.
        self._contexts: "OrderedDict[str, Tuple[str, str]]" = OrderedDict()

    def attach(self, kernel: Any) -> None:
        """Subscribe to action/verification/goal events (Ch 52 — kernel-driven)."""
        if kernel is None:
            return
        self._kernel = kernel
        for topic, handler in (
                ("verification.completed", self._on_verification),
                ("action.executed", self._on_action),
                ("goal.state_changed", self._on_goal_state)):
            try:
                kernel.subscribe(topic, handler)
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"subscribe {topic} failed: {exc_note(exc)}"
                logger.warning("reflection %s", self.last_error)

    # --- pure core ---------------------------------------------------------
    def reflect(
        self,
        *,
        goal_id: str,
        scale: ReflectionScale,
        prediction: PredictedOutcome,
        observed_beliefs: List[str],
        verified: bool,
        capability: str = "",
        environment: str = "",
    ) -> ReflectionRecord:
        """Pure core: build a ReflectionRecord from a prediction/observation pair.

        Deterministic and side-effect free with respect to its returned record
        (no I/O, no memory writes) so it is directly unit- and property-testable
        under DRY_RUN. The engine's own ``ConfidenceCalibrator`` (if present) is
        updated as engine-owned state, but ``calibration_delta`` is derived from
        the signed formula below — not from calibrator internals — so the record
        stays a pure function of the inputs.
        """
        expected = list(_clean_beliefs(
            getattr(prediction, "expected_beliefs", ())))
        observed = list(_clean_beliefs(observed_beliefs))
        verified = verified is True

        error = _prediction_error(expected, observed)
        # Lossy observation OR prediction (truncated/dropped
        # entries) cannot read as a perfect prediction against
        # the surviving subset.
        raw_expected = getattr(prediction, "expected_beliefs", ())
        def _lossy(raw):
            return (not isinstance(raw, (str, list, tuple))) or (
                isinstance(raw, str) and len(raw) > 512) or (
                isinstance(raw, (list, tuple)) and (
                    len(raw) > 512
                    or any(not isinstance(v, str) or len(v) > 512
                           for v in raw[:512])))
        if _lossy(observed_beliefs) or _lossy(raw_expected):
            error = max(error, 0.5)

        # Ch 13.5 — the 5 Questions.
        reality_changed_as_expected = error == 0.0
        progress_increased = verified and error < 0.5
        assumptions_wrong = error > 0.5
        new_knowledge = tuple(sorted(set(observed) - set(expected)))[:5]
        should_change_behavior = error > 0.5 or not verified

        questions = FiveQuestions(
            reality_changed_as_expected=reality_changed_as_expected,
            progress_increased=progress_increased,
            assumptions_wrong=assumptions_wrong,
            new_knowledge=new_knowledge,
            should_change_behavior=should_change_behavior,
        )

        predicted_confidence = _clamp01(
            getattr(prediction, "confidence", None))

        # Signed calibration delta: predicted confidence minus observed accuracy,
        # where accuracy is 1.0 for a perfect prediction (error 0) else 0.0.
        observed_accuracy = 1.0 if error == 0.0 else 0.0
        calibration_delta = predicted_confidence - observed_accuracy

        # Feed the engine-owned calibrator (mutation of engine state is fine; the
        # returned record is unaffected by calibrator internals).
        if self._calibrator is not None:
            self._calibrator.observe(predicted_confidence, error < 0.5)

        return ReflectionRecord(
            goal_id=_safe_id(goal_id),
            scale=scale,
            capability=_clean_text(capability, 256),
            environment=_clean_text(environment, 256),
            predicted_beliefs=tuple(expected),
            observed_beliefs=tuple(observed),
            predicted_confidence=predicted_confidence,
            prediction_error=error,
            questions=questions,
            verified=verified,
            calibration_delta=calibration_delta,
        )

    def _is_duplicate_event(self, event: Any) -> bool:
        """Duplicate delivery (any id length) is not new evidence."""
        event_id = getattr(event, "id", None)
        if not isinstance(event_id, str) or not event_id:
            return False
        key = hashlib.sha256(event_id.encode("utf-8")).hexdigest()
        seen = getattr(self, "_seen_events", None)
        if not isinstance(seen, OrderedDict):
            seen = OrderedDict()
            self._seen_events = seen
        if key in seen:
            return True
        seen[key] = None
        while len(seen) > 4096:
            seen.popitem(last=False)
        return False

    # --- event handlers: reflect() then publish memory.candidate -----------
    def _on_verification(self, event: Any) -> None:
        """React to a verification.completed event; reflect and emit a candidate.

        ``verification.completed`` is itself the verification-backed signal, so the
        emitted candidate is ``verified=True`` when the event reports ``satisfied``
        (Ch 13/14 — verified only when the triggering experience was
        verification-backed). Reads all fields defensively; if ``goal_id``,
        prediction, or observed beliefs are absent it skips (never raises).
        """
        try:
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                return
            goal_id = _safe_id(payload.get("goal_id"))
            if not goal_id:
                return

            if "observed_beliefs" not in payload:
                return
            # Pass raw: reflect() cleans and applies the lossy check;
            # pre-cleaning here hid truncation from that check.
            observed_beliefs = payload.get("observed_beliefs")

            capability = _clean_text(payload.get("capability", ""), 256)
            environment = _clean_text(payload.get("environment", ""), 256)
            # Fall back to cached context from a prior action.executed.
            if not capability and goal_id in self._contexts:
                capability, cached_env = self._contexts[goal_id]
                environment = environment or cached_env
            elif not environment and goal_id in self._contexts:
                environment = self._contexts[goal_id][1]

            prediction = self._extract_prediction(payload, goal_id)
            if prediction is None:
                return
            if self._is_duplicate_event(event):
                return

            satisfied = payload.get("satisfied") is True \
                and not _explicit_failure(payload)
            # This IS the verification-backed path; the candidate is verified only
            # when the triggering experience was genuinely satisfied.
            verified = satisfied

            record = self.reflect(
                goal_id=goal_id,
                scale=ReflectionScale.TASK,
                prediction=prediction,
                observed_beliefs=observed_beliefs,
                verified=verified,
                capability=capability,
                environment=environment,
            )

            self._emit_candidate(record)
            self._emit_reflection_completed(record)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection %s", self.last_error)
            return

    def _on_action(self, event: Any) -> None:
        """Cache the PredictedOutcome from an action.executed payload by goal_id.

        A later verification.completed can then reflect even if it does not carry
        its own prediction. Caching is the key job here; never raises.
        """
        try:
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                return
            goal_id = _safe_id(payload.get("goal_id"))
            if not goal_id:
                return

            capability = _clean_text(payload.get("capability", ""), 256)
            environment = _clean_text(payload.get("environment", ""), 256)
            self._cache(self._contexts, goal_id,
                        (capability, environment))

            prediction = self._extract_prediction(payload, goal_id)
            if prediction is not None:
                self._cache(self._predictions, goal_id, prediction)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection %s", self.last_error)
            return

    def _on_goal_state(self, event: Any) -> None:
        """Optional GOAL/SESSION-scale reflection hook.

        Minimal by design: skips when there is insufficient data (no cached
        prediction or no observed beliefs on the event). Never raises.
        """
        try:
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                return
            goal_id = _safe_id(payload.get("goal_id"))
            if not goal_id:
                return

            if "observed_beliefs" not in payload:
                return
            observed_beliefs = payload.get("observed_beliefs")

            prediction = self._extract_prediction(payload, goal_id)
            if prediction is None:
                return
            if self._is_duplicate_event(event):
                return

            capability, environment = self._contexts.get(goal_id, ("", ""))
            record = self.reflect(
                goal_id=goal_id,
                scale=ReflectionScale.GOAL,
                prediction=prediction,
                observed_beliefs=observed_beliefs,
                verified=payload.get("satisfied") is True
                and not _explicit_failure(payload),
                capability=_clean_text(
                    payload.get("capability", capability), 256),
                environment=_clean_text(
                    payload.get("environment", environment), 256),
            )
            self._emit_candidate(record)
            self._emit_reflection_completed(record)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection %s", self.last_error)
            return

    _MAX_CACHED_GOALS = 512

    @classmethod
    def _cache(cls, store, goal_id, value) -> None:
        """LRU-bounded per-goal cache (was unbounded by goal_id)."""
        store[goal_id] = value
        store.move_to_end(goal_id)
        while len(store) > cls._MAX_CACHED_GOALS:
            store.popitem(last=False)

    # --- helpers -----------------------------------------------------------
    def _extract_prediction(
        self, payload: Dict[str, Any], goal_id: str
    ) -> Optional[PredictedOutcome]:
        """Build a PredictedOutcome from the payload, else from the cache.

        The payload's ``prediction`` may be a dict ``{expected_beliefs, confidence,
        reversible}`` or an actual ``PredictedOutcome``. Falls back to the cached
        prediction from a matching action.executed. Returns ``None`` if neither is
        available.
        """
        raw = payload.get("prediction")
        if isinstance(raw, PredictedOutcome):
            return raw
        if isinstance(raw, dict) and "expected_beliefs" in raw:
            try:
                return PredictedOutcome(
                    expected_beliefs=raw.get("expected_beliefs"),
                    confidence=_clamp01(raw.get("confidence", 0.0)),
                    # Unknown reversibility is NOT reversible.
                    reversible=raw.get("reversible") is True,
                )
            except Exception as exc:  # noqa: BLE001
                self.last_error = (f"malformed prediction: "
                                   f"{exc_note(exc)}")
                logger.warning("reflection %s", self.last_error)
        return self._predictions.get(goal_id)

    def _emit_candidate(self, record: ReflectionRecord) -> None:
        """Publish a ``memory.candidate`` — the ONLY way Reflection touches memory."""
        if self._kernel is None:
            return False
        tick = self._next_tick()
        event = make_event(
            event_type="memory.candidate",
            source="reflection",
            logical_time=tick,
            payload=record.to_candidate_payload(),
        )
        try:
            self._kernel.publish_event(event)
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"emit failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection %s", self.last_error)
            return False

    def _emit_reflection_completed(self, record: ReflectionRecord) -> None:
        """Publish a ``reflection.completed`` audit event."""
        if self._kernel is None:
            return False
        tick = self._next_tick()
        calibration = (
            self._calibrator.calibration_error
            if self._calibrator is not None else 1.0
        )
        # Learning keys repetition on outcome_signature and
        # validation on competence_delta: emit both from the
        # record that actually observed the outcome, or real
        # reflection events can never enter learning. The
        # signature hashes observed beliefs only (no belief
        # text leaves), and is empty when nothing was observed
        # rather than fabricated from context.
        observed = sorted(
            b.strip().lower() for b in record.observed_beliefs
            if isinstance(b, str) and b.strip())
        outcome_signature = (
            "obs-" + hashlib.sha256(
                "\x00".join(observed).encode("utf-8")
            ).hexdigest()[:32] if observed else "")
        competence_delta = record.to_candidate_payload().get(
            "competence_delta", 0.0)
        event = make_event(
            event_type="reflection.completed",
            source="reflection",
            logical_time=tick,
            payload={
                "goal_id": _clean_reason_text(record.goal_id),
                "scale": record.scale.value
                if isinstance(record.scale, ReflectionScale) else "micro",
                "prediction_error": _clamp01(
                    record.prediction_error, fallback=1.0),
                "calibration": _clamp01(calibration, fallback=1.0),
                "verified": record.verified is True,
                "capability": _clean_reason_text(record.capability),
                "environment": _clean_reason_text(record.environment),
                "outcome_signature": outcome_signature,
                "competence_delta": competence_delta,
            },
        )
        try:
            self._kernel.publish_event(event)
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"emit failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection %s", self.last_error)
            return False

    def _next_tick(self) -> int:
        """Monotonic logical time; health failure never rewinds."""
        try:
            raw_tick = self._kernel.health().get("tick", 0)
            tick = (raw_tick + 1 if isinstance(raw_tick, int)
                    and not isinstance(raw_tick, bool) and raw_tick >= 0
                    else self._last_tick + 1)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"kernel health failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection %s", self.last_error)
            tick = self._last_tick + 1
        self._last_tick = max(self._last_tick + 1, tick)
        return self._last_tick
