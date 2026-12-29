"""M17 — the SkillEvolutionPipeline: formalize FAS §A2.5.1 as a kernel coordinator.

This module is a thin, additive **coordinator** over mechanisms that already exist.
It does NOT re-implement pattern discovery, generalization, promotion, or the
capability lifecycle. It consumes the events those subsystems already emit — M9
``learning.validated`` (a skill has generalized) and M20 ``reflection.skill`` (a
capability accrued verified low-error experience) — tracks each skill's stage, and
when a skill carries BOTH signals it emits a single ``skill.candidate`` **proposal**
event. There is no promotion consumer: the chapter evolution pipeline
was retired unwired, so candidates are recorded on the kernel event
log for review, never auto-promoted.

Isolation invariant (Req 4.1/4.2, mirroring the M9/M20 rule): this module MUST NOT
import ``friday.memory.*`` or ``friday.competence.*``, MUST
NOT reference ``FridayMemory``/``MemoryStore``, and MUST NOT call any
lifecycle/promotion API. Its ONLY side effect is emitting ``skill.candidate`` events
via ``kernel.publish_event(make_event(...))``. Every handler is defensive and never
raises into the event bus (A2.14.2): it catches narrowly and degrades to a no-op;
``BaseException`` (e.g. cancellation) is allowed to propagate.

The consumed payloads are read defensively (fields may be absent → skip, never raise):

- ``learning.validated`` (from :class:`friday.learning.engine.LearningEngine`) carries
  ``{principle_id, improvement, baseline, observed}`` — it does NOT currently carry
  ``capability``/``environment``, so both are read via ``.get(...)`` and default to "".
- ``reflection.skill`` (from :class:`friday.cognition.reflection_layers.SkillReflector`)
  carries ``{capability, sample_count, mean_error, verified_rate, candidate}`` — it has
  ``capability`` but NOT ``environment`` (defaults to "").
- ``learning.rejected`` carries ``{principle_id, reason}``.

A skill is keyed only by generic ``(capability, environment)`` strings — no
application/site/window identity ever appears here (Axiom 15).
"""

from __future__ import annotations



from friday.verdict import is_finite as _is_finite

import hashlib
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, Tuple

from friday.events.event import make_event
from friday.learning.skill_stage import SkillStage
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

# Snapshot key separator for the ``skills()`` projection (a non-printable unit
# separator keeps the flattened "capability\x1fenvironment" key unambiguous).
_KEY_SEP = "\x1f"


@dataclass
class SkillRecord:
    """Per-skill state keyed by ``(capability, environment)`` (Design C2).

    Tracks the highest stage reached plus the signals seen: ``generalized`` (a
    ``learning.validated`` was observed), ``candidate_flag`` (a ``reflection.skill``
    was observed), ``emitted`` (the ``skill.candidate`` dedup latch), and a small
    JSON-safe ``evidence`` summary drawn from the ``reflection.skill`` payload.
    """

    stage: SkillStage = SkillStage.OBSERVATION
    generalized: bool = False
    candidate_flag: bool = False
    emitted: bool = False
    evidence: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-safe projection (stage rendered as its ``.value``)."""
        stage = self.stage if isinstance(self.stage, SkillStage) \
            else SkillStage.OBSERVATION
        evidence = self.evidence if isinstance(self.evidence, dict) else {}
        clean_evidence = {}
        for key, value in list(evidence.items())[:16]:
            if isinstance(key, str) and isinstance(value, (int, float)) \
                    and not isinstance(value, bool) \
                    and value == value and abs(value) <= 10 ** 18:
                try:
                    from friday.secrets_text import redact as _redact
                    clean_key = _redact(key)[:64]
                except Exception:  # noqa: BLE001
                    clean_key = "[withheld]"
                clean_evidence[clean_key] = value
        return {
            "stage": stage.value,
            "generalized": self.generalized is True,
            "candidate_flag": self.candidate_flag is True,
            "emitted": self.emitted is True,
            "evidence": clean_evidence,
        }


class SkillEvolutionPipeline:
    """Coordinate skill maturation from existing events; propose promotion candidates.

    Attaches to a kernel, consumes ``learning.validated`` + ``reflection.skill`` (and
    observes ``learning.rejected``), maintains a bounded per-``(capability,
    environment)`` store, and emits exactly one deduplicated ``skill.candidate``
    proposal when a skill carries BOTH a validated generalization AND a skill-layer
    candidate signal. It never self-promotes, never writes memory, and never
    fabricates competence (Req 4.1/4.2).
    """

    def __init__(self, *, max_skills: int = 500) -> None:
        self._kernel: Any = None
        self._max_skills = max(1, min(max_skills, 10000)) \
            if isinstance(max_skills, int) \
            and not isinstance(max_skills, bool) else 500
        # Insertion-ordered store (plain dict is insertion-ordered) keyed by
        # (capability, environment); bounded — oldest evicted beyond the cap.
        self._skills: Dict[Tuple[str, str], SkillRecord] = {}
        self._seen_events: "OrderedDict[str, None]" = OrderedDict()
        self.last_error: str = ""
        self._last_tick: int = 0

    # ------------------------------------------------------------------ #
    # Wiring
    # ------------------------------------------------------------------ #
    def attach(self, kernel: Any) -> None:
        """Subscribe to the maturation signals (no-op without a kernel)."""
        if kernel is None:
            return
        if getattr(self, "_attached_kernel", None) is kernel:
            return  # re-attach must not double-consume
        self._attached_kernel = kernel
        self._kernel = kernel
        for topic, handler in (
                ("learning.validated", self._on_validated),
                ("reflection.skill", self._on_skill),
                ("learning.rejected", self._on_rejected)):
            try:
                if kernel.subscribe(topic, handler) is False:
                    raise RuntimeError("subscribe refused")
            except Exception as exc:  # noqa: BLE001
                self.last_error = (f"subscribe {topic} failed: "
                                   f"{exc_note(exc)}")
                logger.warning("skill_pipeline %s", self.last_error)

    # ------------------------------------------------------------------ #
    # Store helpers
    # ------------------------------------------------------------------ #
    def _key(self, payload: Dict[str, Any]) -> Tuple[str, str]:
        """Resolve a ``(capability, environment)`` key defensively from a payload.

        Both fields are read via ``.get(...)`` and coerced to strings; ``environment``
        defaults to "" (the ``reflection.skill`` payload has no environment).
        """
        capability = payload.get("capability", "")
        environment = payload.get("environment", "")
        # Overlong identities are rejected, never truncated into a
        # colliding key that merges two distinct skills' signals.
        if (isinstance(capability, str) and len(capability) > 256) or (
                isinstance(environment, str)
                and len(environment) > 256):
            return ("", "")
        return (capability if isinstance(capability, str) else "",
                environment if isinstance(environment, str) else "")

    def _get_or_create(self, key: Tuple[str, str]) -> SkillRecord:
        """Return the record for ``key``, creating (and bounding) it if new."""
        record = self._skills.get(key)
        if record is not None:
            # LRU: active skills are not the eviction victims.
            self._skills[key] = self._skills.pop(key)
            return record
        # New key: enforce the cap by evicting the oldest inserted entry first.
        if len(self._skills) >= self._max_skills:
            oldest = next(iter(self._skills))
            self._skills.pop(oldest, None)
        record = SkillRecord()
        self._skills[key] = record
        return record

    # ------------------------------------------------------------------ #
    # Handlers — defensive; never raise into the bus (A2.14.2).
    # ------------------------------------------------------------------ #
    def _on_validated(self, event: Any) -> None:
        """A ``learning.validated`` → mark generalized; advance to ≥ GENERALIZATION."""
        try:
            payload = self._payload_of(event)
            key = self._key(payload)
            if not self._has_identity(key):
                return  # no usable identity → skip, never create junk.
            if self._explicit_failure(payload):
                return
            if "improvement" in payload:
                improvement = payload.get("improvement")
                if isinstance(improvement, bool) or not isinstance(
                        improvement, (int, float)) \
                        or improvement != improvement \
                        or improvement in (float("inf"), float("-inf")) \
                        or not 0 < improvement <= 2.0:
                    return  # validated label with no improvement: skip
            if self._is_duplicate_event(event, "validated"):
                return
            record = self._get_or_create(key)
            record.generalized = True
            self._advance(record, SkillStage.GENERALIZATION)
            self._maybe_emit(key, record)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("skill_pipeline %s", self.last_error)
            return

    def _on_skill(self, event: Any) -> None:
        """A ``reflection.skill`` → set the candidate flag + record evidence summary.

        Does NOT set ``generalized`` — the skill signal alone must not fabricate a
        generalization (verified-only; Req 4.3).
        """
        try:
            payload = self._payload_of(event)
            key = self._key(payload)
            if not self._has_identity(key):
                return  # no usable identity → skip, never create junk.
            if self._explicit_failure(payload):
                return
            if "candidate" in payload and payload.get("candidate") is not True:
                # Explicit non-True ("false"/0/None) is not a candidate;
                # a missing flag means the event type itself is the signal
                # (the real SkillReflector always sets candidate=True).
                return
            evidence, evidence_error = self._evidence_of(payload)
            if not evidence_error and set(evidence) != {
                    "mean_error", "verified_rate", "sample_count"}:
                # Partial evidence reads missing fields as perfect
                # (verified_rate 1.0 / mean_error 0.0): not a signal.
                evidence_error = "incomplete skill evidence"
            if not evidence_error and evidence and (
                    evidence.get("sample_count", 1) < 2
                    or evidence.get("verified_rate", 1.0) < 0.5
                    or evidence.get("mean_error", 0.0) > 0.5):
                # Evidence that contradicts maturity is not a
                # candidate signal, whatever the flag claims.
                evidence_error = "evidence contradicts skill maturity"
            if evidence_error:
                # Malformed evidence is not a candidate signal at all:
                # it must not set the flag or ride into a proposal.
                self.last_error = evidence_error
                logger.warning("skill_pipeline %s", evidence_error)
                return
            if self._is_duplicate_event(event, "skill"):
                return
            record = self._get_or_create(key)
            record.candidate_flag = True
            record.evidence = evidence
            self._maybe_emit(key, record)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("skill_pipeline %s", self.last_error)
            return

    def _on_rejected(self, event: Any) -> None:
        """A ``learning.rejected`` disqualifies a skill: clear ``generalized`` (Req 4.3).

        Only touches an EXISTING record (a rejection never creates one) and never
        emits.
        """
        try:
            payload = self._payload_of(event)
            key = self._key(payload)
            if self._is_duplicate_event(event, "rejected"):
                return
            record = self._skills.get(key)
            if record is not None:
                # Rejection disqualifies: it must not keep reading
                # as a registry-stage emitted candidate.
                record.generalized = False
                record.candidate_flag = False
                record.emitted = False
                record.evidence = {}
                record.stage = SkillStage.OBSERVATION
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("skill_pipeline %s", self.last_error)
            return

    # ------------------------------------------------------------------ #
    # Emission
    # ------------------------------------------------------------------ #
    def _maybe_emit(self, key: Tuple[str, str], record: SkillRecord) -> None:
        """Emit one ``skill.candidate`` when both signals are present (dedup latch)."""
        if not (record.generalized is True
                and record.candidate_flag is True
                and record.emitted is not True):
            return
        capability, environment = key
        payload = {
            "capability": capability,
            "environment": environment,
            "stage": record.stage.value,
            "generalized": True,
            "candidate_flag": True,
            "evidence": dict(record.evidence),
        }
        if self._emit("skill.candidate", payload):
            # Dedup latch (Req 3.1): only latch once the emission actually happened,
            # then advance the skill to the registry stage (offered for promotion).
            record.emitted = True
            self._advance(record, SkillStage.REGISTRY)

    def _emit(self, event_type: str, payload: Dict[str, Any]) -> bool:
        """Publish an event through the kernel; return True if it was published."""
        if self._kernel is None:
            return False
        try:
            event = make_event(
                event_type=event_type,
                source="skill_pipeline",
                logical_time=self._next_tick(),
                payload=payload,
            )
            delivered = self._kernel.publish_event(event)
            if delivered is False:
                self.last_error = f"emit {event_type} refused"
                return False
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"emit {event_type} failed: "
                               f"{exc_note(exc)}")
            logger.warning("skill_pipeline %s", self.last_error)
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
            tick = self._last_tick + 1
        self._last_tick = max(self._last_tick + 1, tick)
        return self._last_tick

    # ------------------------------------------------------------------ #
    # Queries
    # ------------------------------------------------------------------ #
    def skill(self, capability: str, environment: str = "") -> Dict[str, Any]:
        """Return the record for a skill as a JSON-safe dict (default if unseen)."""
        if (isinstance(capability, str) and len(capability) > 256) or (
                isinstance(environment, str)
                and len(environment) > 256):
            return SkillRecord().to_dict()
        key = (capability if isinstance(capability, str) else "",
               environment if isinstance(environment, str) else "")
        record = self._skills.get(key)
        if record is None:
            return SkillRecord().to_dict()
        return record.to_dict()

    def skills(self) -> Dict[str, Dict[str, Any]]:
        """Snapshot mapping ``"capability\\x1fenvironment"`` → record dict."""
        return {
            f"{cap}{_KEY_SEP}{env}": record.to_dict()
            for (cap, env), record in self._skills.items()
        }

    # ------------------------------------------------------------------ #
    # Small pure helpers
    # ------------------------------------------------------------------ #
    def _is_duplicate_event(self, event: Any, topic: str = "") -> bool:
        """Keyed duplicate delivery counted once (unkeyed legacy
        replay preserved)."""
        event_id = getattr(event, "id", None)
        if not isinstance(event_id, str) or not event_id:
            return False
        key = hashlib.sha256((topic + "\x00" + event_id).encode("utf-8")).hexdigest()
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

    @staticmethod
    def _explicit_failure(payload: Dict[str, Any]) -> bool:
        for key in ("status", "state", "result", "outcome"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip().lower().replace(
                    "-", "_").replace(" ", "_") in (
                    "failed", "failure", "error", "timeout", "timed_out",
                    "partial", "unknown", "incomplete", "blocked",
                    "denied", "cancelled", "canceled"):
                return True
        for key in ("error", "errors"):
            if payload.get(key) not in (None, "", False, [], {}):
                return True
        for key in ("failed", "failure", "blocked", "partial",
                    "truncated", "timed_out", "timeout", "cancelled",
                    "canceled", "denied", "incomplete"):
            if payload.get(key) not in (None, "", False, [], {}):
                return True
        return any(key in payload and payload[key] is not True
                   for key in ("verified", "satisfied", "ok", "success",
                               "completed", "succeeded", "done", "approved"))

    @staticmethod
    def _payload_of(event: Any) -> Dict[str, Any]:
        """Return the event payload as a plain dict, defensively (never raises)."""
        payload = getattr(event, "payload", None)
        if isinstance(payload, dict):
            return payload
        try:
            return dict(payload) if payload else {}
        except Exception as exc:  # noqa: BLE001
            logger.warning("skill_pipeline malformed payload: %s",
                           type(exc).__name__)
            return {}

    @staticmethod
    def _has_identity(key: Tuple[str, str]) -> bool:
        """Capability is the identity; environment alone is not a skill."""
        return bool(key[0].strip())

    @staticmethod
    def _evidence_of(payload: Dict[str, Any]):
        """Evidence summary + typed error for malformed fields.

        Non-numeric/NaN evidence is named, never silently
        dropped into an empty-but-clean evidence dict."""
        evidence: Dict[str, Any] = {}
        errors = []
        for source_key in ("mean_error", "verified_rate", "sample_count"):
            if source_key in payload:
                value = payload.get(source_key)
                try:
                    if isinstance(value, bool):
                        raise ValueError("bool is not evidence")
                    if source_key == "sample_count":
                        if not isinstance(value, int) \
                                or not 0 <= value <= 1000000:
                            raise ValueError("sample_count out of range")
                        number = value
                    else:
                        if not isinstance(value, (int, float)):
                            raise ValueError("non-numeric evidence")
                        number = float(value)
                        if not _is_finite(number) \
                                or not 0.0 <= number <= 1.0:
                            raise ValueError("evidence out of [0, 1]")
                    evidence[source_key] = number
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{source_key}: "
                                  f"{type(exc).__name__}")
        return evidence, ("malformed evidence (" +
                          ", ".join(errors) + ")" if errors else "")

    @staticmethod
    def _advance(record: SkillRecord, target: SkillStage) -> None:
        """Advance ``record.stage`` toward ``target`` (only increase, never regress)."""
        current = record.stage if isinstance(
            record.stage, SkillStage) else SkillStage.OBSERVATION
        if target.ordinal > current.ordinal:
            record.stage = target


def attach_skill_pipeline(
    kernel: Any,
    *,
    pipeline: "SkillEvolutionPipeline | None" = None,
    **kwargs: Any,
) -> SkillEvolutionPipeline:
    """Attach a :class:`SkillEvolutionPipeline` to ``kernel`` (reusable wiring helper).

    Mirrors :func:`friday.cognition.reflection_layers.attach_reflection_layers`:
    constructs or reuses a pipeline, attaches it (isolating any attach exception so a
    wiring failure never crashes bootstrap), and returns it. Inert without a kernel
    (returns the given/fresh pipeline without attaching). ``**kwargs`` are forwarded
    only to a freshly-constructed pipeline (unknown kwargs are ignored).
    """
    pipe = pipeline if pipeline is not None else _make_pipeline(kwargs)
    if kernel is None:
        # Inert holder: return without attaching.
        return pipe
    try:
        pipe.attach(kernel)
    except Exception as exc:  # noqa: BLE001
        pipe.last_error = (f"attach failed: {exc_note(exc)}")
        logger.warning("skill_pipeline %s", pipe.last_error)
    return pipe


def _make_pipeline(kwargs: Dict[str, Any]) -> SkillEvolutionPipeline:
    """Construct a pipeline forwarding only the kwargs it accepts (ignore the rest)."""
    try:
        import inspect

        accepted = set(inspect.signature(SkillEvolutionPipeline.__init__).parameters) - {"self"}
        accepted_kwargs = {k: v for k, v in kwargs.items() if k in accepted}
        return SkillEvolutionPipeline(**accepted_kwargs)
    except Exception as exc:  # noqa: BLE001
        pipe = SkillEvolutionPipeline()
        pipe.last_error = (f"pipeline construction failed, "
                           f"defaults used: {exc_note(exc)}")
        logger.warning("skill_pipeline %s", pipe.last_error)
        return pipe
