"""M20 — Reflection v2: the three higher reflection layers (consumers).

FAS §A2.10.1 defines five reflection layers. The existing
``friday/cognition/reflection.py::ReflectionEngine`` already covers the two lowest
layers (IMMEDIATE = its micro/action reflection; SESSION = its goal/session
reflection) and emits ``reflection.completed`` audit events. This module adds the
three higher **consumer** layers that subscribe to that stream and aggregate it:

    LongTermReflector       — across sessions, per (capability, environment)
    SkillReflector          — per capability (feeds the §A2.5 skill pipeline)
    ArchitecturalReflector  — meta / cross-capability, advisory only

plus a reusable wiring helper, :func:`attach_reflection_layers`, mirroring the M24
``attach_reactive_loop`` pattern.

Isolation invariant (Req 5.1/5.2 — "Reflection proposes; Memory decides"): this
module MUST NOT import ``friday.memory.*``, ``friday.competence.*`` or
``friday.recovery.*``, MUST NOT write long-term memory, and its ONLY side effect is
emitting JSON-safe ``reflection.*`` proposal events on the kernel bus via
``kernel.publish_event(make_event(...))``. Every handler is defensive and never
raises into the event bus (A2.14.2): it catches narrowly and degrades to a no-op.

The ``reflection.completed`` payload produced by the existing engine is:

    {"goal_id", "scale", "prediction_error" (0..1), "calibration" (0..1)}

It does NOT currently carry ``capability`` / ``environment`` / ``verified``, so the
layers read those defensively via ``payload.get(...)`` with documented fallbacks and
never assume they exist.
"""

from __future__ import annotations

import hashlib
import logging

from friday.verdict import is_finite as _is_finite

from collections import OrderedDict, deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, Optional, Tuple

from friday.events.event import make_event
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

# Default tuning knobs (all overridable via constructor / wiring kwargs).
_DEFAULT_WINDOW = 50          # bounded samples retained per aggregation key
_DEFAULT_MIN_SAMPLES = 5      # samples required before a proposal can fire
_DEFAULT_ERROR_THRESHOLD = 0.5   # long-term: mean error at/above → adverse trend
_DEFAULT_VERIFIED_THRESHOLD = 0.7  # skill: verified_rate at/above → mature
_DEFAULT_SKILL_ERROR_THRESHOLD = 0.3  # skill: mean error at/below → low-error
_DEFAULT_ARCH_MIN_CAPABILITIES = 3    # architectural: distinct hot capabilities
_DEFAULT_ARCH_ERROR_THRESHOLD = 0.5   # architectural: per-cap running-mean bound


def _payload_of(event: Any) -> Dict[str, Any]:
    """Return the event payload as a plain dict, defensively (never raises)."""
    payload = getattr(event, "payload", None)
    if isinstance(payload, dict):
        return payload
    try:
        return dict(payload) if payload else {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("reflection_layers malformed payload: %s",
                       type(exc).__name__)
        return {}


def _as_float(value: Any, default: float = 0.0) -> float:
    """Clamped [0, 1] float; bool/str/NaN/inf -> caller-chosen fallback."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return default
    return number if _is_finite(number) and 0.0 <= number <= 1.0 \
        else default


def _window_entries(window) -> list:
    """Corrupt window entries read as maximal error, never perfect."""
    if isinstance(window, (str, bytes, dict)) or window is None:
        return []
    try:
        from itertools import islice
        raw = list(islice(iter(window), 10000))
    except TypeError:
        return []
    entries = []
    for entry in raw:
        if isinstance(entry, (list, tuple)) and len(entry) == 2:
            entries.append((_as_float(entry[0], 1.0), entry[1]))
        else:
            entries.append((1.0, None))
    return entries


def _mean_error(window) -> float:
    entries = _window_entries(window)
    return sum(e for e, _ in entries) / len(entries) if entries else 1.0


def _mean_second(window) -> float:
    entries = _window_entries(window)
    return (sum(_as_float(c, 1.0) for _, c in entries) / len(entries)
            if entries else 1.0)


def _verified_rate(window) -> float:
    entries = _window_entries(window)
    return (sum(1 for _, v in entries if v is True) / len(entries)
            if entries else 0.0)


def _bounded_int(value: Any, default: int, high: int = 10000) -> int:
    if isinstance(value, bool) or not isinstance(value, int) \
            or value < 1:
        return default  # invalid size is not a 1-sample maturity bar
    return min(high, value)


def _clean_label(value: Any) -> str:
    # Overlong labels are unknown, never truncated aliases that
    # merge distinct capabilities into one aggregate. Secret-shaped
    # labels hash so summaries/emissions never leak them.
    if not isinstance(value, str) or len(value) > 256:
        return ""
    try:
        from friday.secrets_text import redact
        if redact(value) != value:
            return "id-sha256:" + hashlib.sha256(
                value.encode("utf-8")).hexdigest()[:32]
    except Exception:  # noqa: BLE001
        return "id-sha256:" + hashlib.sha256(
            value.encode("utf-8")).hexdigest()[:32]
    return value


def _is_duplicate_event(owner: Any, event: Any) -> bool:
    """True when this exact event id was already aggregated."""
    event_id = getattr(event, "id", None)
    if not isinstance(event_id, str) or not event_id:
        return False
    event_id = hashlib.sha256(event_id.encode("utf-8")).hexdigest()
    seen = getattr(owner, "_seen_events", None)
    if not isinstance(seen, OrderedDict):
        seen = OrderedDict()
        owner._seen_events = seen
    if event_id in seen:
        return True
    seen[event_id] = None
    while len(seen) > 4096:
        seen.popitem(last=False)
    return False


_FAILED_STATUSES = frozenset({
    "failed", "failure", "error", "timeout", "timed_out", "partial",
    "unknown", "incomplete", "blocked", "denied", "cancelled", "canceled"})


def _explicit_failure(payload, *, verdicts: bool = True) -> bool:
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
    keys = ("ok", "success", "completed", "succeeded", "done", "approved")
    if verdicts:
        keys = ("verified", "satisfied") + keys
    return any(key in payload and payload[key] is not True for key in keys)


def _read_verified(payload: Dict[str, Any], prediction_error: float) -> bool:
    """Verified only when the payload says exactly ``True``.

    Low prediction error is not verification; absent/"false"/1 must
    never fabricate a verified rate (the engine now emits ``verified``).
    """
    return payload.get("verified") is True \
        and not _explicit_failure(payload)


def _next_tick(kernel: Any) -> int:
    """Best-effort next logical time from kernel health; defaults to 1.

    Mirrors ``ReflectionEngine._next_tick`` so emissions stay ordered on the bus.
    """
    try:
        tick = kernel.health().get("tick", 0)
        return tick + 1 if isinstance(tick, int) \
            and not isinstance(tick, bool) and tick >= 0 else 1
    except Exception as exc:  # noqa: BLE001
        logger.warning("reflection_layers kernel health failed: %s",
                       type(exc).__name__)
        return 1


_MAX_KEYS = 512  # aggregation keys retained per reflector (LRU evict)


def _window_for(samples, key, window_size):
    """Bounded deque for ``key``; evict least-recently-used keys.

    Per-key windows were already bounded, but the key dict itself
    grew forever on distinct capability/environment strings.
    """
    window = samples.get(key)
    if window is not None:
        samples.move_to_end(key)
        return window
    while len(samples) >= _MAX_KEYS:
        samples.popitem(last=False)
    window = deque(maxlen=window_size)
    samples[key] = window
    return window


# ---------------------------------------------------------------------------
# C2 — Long-Term layer (across sessions)
# ---------------------------------------------------------------------------
class LongTermReflector:
    """Across-sessions reflection: recurring per-(capability, environment) trends.

    Consumes ``reflection.completed`` and keeps a bounded window of recent
    ``(prediction_error, calibration)`` samples per ``(capability, environment)``
    key. When a key has ``>= min_samples`` and its mean prediction error is
    ``>= error_threshold`` it emits a ``reflection.longterm`` proposal describing
    the adverse trend. Never writes memory; never raises into the bus.
    """

    def __init__(
        self,
        *,
        window: int = _DEFAULT_WINDOW,
        min_samples: int = _DEFAULT_MIN_SAMPLES,
        error_threshold: float = _DEFAULT_ERROR_THRESHOLD,
    ) -> None:
        self._window = _bounded_int(window, _DEFAULT_WINDOW)
        self._min_samples = _bounded_int(min_samples, _DEFAULT_MIN_SAMPLES)
        _et = _as_float(error_threshold, _DEFAULT_ERROR_THRESHOLD)
        self._error_threshold = _et if _et > 0 else _DEFAULT_ERROR_THRESHOLD
        self._kernel: Any = None
        self.last_error: str = ""
        # key=(capability, environment) → bounded deque of (error, calibration).
        self._samples: "OrderedDict[Tuple[str, str], Deque[Tuple[float, float]]]" = OrderedDict()
        self._latched: set = set()

    def attach(self, kernel: Any) -> None:
        """Subscribe to ``reflection.completed`` (no-op without a kernel)."""
        if kernel is None or getattr(self, "_kernel", None) is kernel:
            return  # double-attach would double-count samples
        self._kernel = kernel
        kernel.subscribe("reflection.completed", self._on_reflection)

    def _on_reflection(self, event: Any) -> None:
        """Append the sample; emit a trend proposal when the threshold is crossed."""
        try:
            payload = _payload_of(event)
            prediction_error = 1.0 if _explicit_failure(payload, verdicts=False) else \
                _as_float(payload.get("prediction_error"), 1.0)
            # Missing/corrupt calibration is maximally uncertain.
            calibration = _as_float(payload.get("calibration"), 1.0)
            capability = _clean_label(payload.get("capability", ""))
            if not capability.strip():
                return  # no identity: never aggregate under ""
            raw_env = payload.get("environment", "")
            if isinstance(raw_env, str) and len(raw_env) > 256:
                return
            environment = _clean_label(raw_env)
            key = (capability, environment)

            if _is_duplicate_event(self, event):
                return
            window = _window_for(self._samples, key, self._window)
            window.append((prediction_error, calibration))

            if len(window) < self._min_samples:
                return
            mean_error = _mean_error(window)
            if mean_error < self._error_threshold:
                self._latched.discard(key)
                return
            if key in self._latched:
                return  # one proposal per crossing, not per sample
            mean_calibration = _mean_second(window)
            if self._emit(
                capability=capability,
                environment=environment,
                sample_count=len(window),
                mean_error=mean_error,
                mean_calibration=mean_calibration,
            ):
                # Latch only once the proposal actually landed;
                # a bus failure must retry on the next sample.
                self._latched.add(key)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection_layers %s", self.last_error)
            return

    def _emit(
        self,
        *,
        capability: str,
        environment: str,
        sample_count: int,
        mean_error: float,
        mean_calibration: float,
    ) -> None:
        """Publish a JSON-safe ``reflection.longterm`` proposal (never memory)."""
        if self._kernel is None:
            return False
        event = make_event(
            event_type="reflection.longterm",
            source="reflection",
            logical_time=_next_tick(self._kernel),
            payload={
                "capability": capability,
                "environment": environment,
                "sample_count": int(sample_count),
                "mean_error": float(mean_error),
                "mean_calibration": float(mean_calibration),
            },
        )
        try:
            self._kernel.publish_event(event)
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"emit failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection_layers %s", self.last_error)
            return False

    def trend(self, capability: str, environment: str) -> Dict[str, Any]:
        """Return the current aggregate for a ``(capability, environment)`` key."""
        key = (_clean_label(capability), _clean_label(environment))
        samples = self._samples if isinstance(self._samples, dict) else {}
        window = samples.get(key)
        if not _window_entries(window):
            return {
                "capability": key[0],
                "environment": key[1],
                "sample_count": 0,
                "mean_error": 1.0,
                "mean_calibration": 1.0,
            }
        count = len(_window_entries(window))
        return {
            "capability": key[0],
            "environment": key[1],
            "sample_count": count,
            "mean_error": _mean_error(window),
            "mean_calibration": _mean_second(window),
        }


# ---------------------------------------------------------------------------
# C3 — Skill layer (per capability)
# ---------------------------------------------------------------------------
class SkillReflector:
    """Per-capability reflection feeding the §A2.5 skill-evolution pipeline.

    Consumes ``reflection.completed`` and aggregates, per capability, a bounded
    window of ``(prediction_error, verified)`` samples. When a capability reaches
    ``>= min_samples`` with ``verified_rate >= v_thresh`` AND
    ``mean_error <= e_thresh`` it emits a ``reflection.skill`` proposal flagging a
    skill-pipeline candidate. This is a PROPOSAL only — promotion remains the
    pipeline's/Memory's decision. Never writes memory; never raises into the bus.
    """

    def __init__(
        self,
        *,
        window: int = _DEFAULT_WINDOW,
        min_samples: int = _DEFAULT_MIN_SAMPLES,
        verified_threshold: float = _DEFAULT_VERIFIED_THRESHOLD,
        error_threshold: float = _DEFAULT_SKILL_ERROR_THRESHOLD,
    ) -> None:
        self._window = _bounded_int(window, _DEFAULT_WINDOW)
        self._min_samples = _bounded_int(min_samples, _DEFAULT_MIN_SAMPLES)
        _vt = _as_float(verified_threshold, _DEFAULT_VERIFIED_THRESHOLD)
        self._verified_threshold = _vt if _vt > 0 else _DEFAULT_VERIFIED_THRESHOLD
        self._error_threshold = _as_float(error_threshold, _DEFAULT_SKILL_ERROR_THRESHOLD)
        self._kernel: Any = None
        self.last_error: str = ""
        # (capability, environment) → bounded deque of
        # (prediction_error, verified_bool). Environment is
        # part of identity: the skill pipeline keys on it, so
        # a proposal without it never matches validated
        # learning from a named environment.
        self._samples: "OrderedDict[Tuple[str, str], Deque[Tuple[float, bool]]]" = OrderedDict()
        self._latched: set = set()

    def attach(self, kernel: Any) -> None:
        """Subscribe to ``reflection.completed`` (no-op without a kernel)."""
        if kernel is None or getattr(self, "_kernel", None) is kernel:
            return  # double-attach would double-count samples
        self._kernel = kernel
        kernel.subscribe("reflection.completed", self._on_reflection)

    def _on_reflection(self, event: Any) -> None:
        """Aggregate per capability; emit a candidate proposal when mature."""
        try:
            payload = _payload_of(event)
            prediction_error = 1.0 if _explicit_failure(payload, verdicts=False) else \
                _as_float(payload.get("prediction_error"), 1.0)
            capability = _clean_label(payload.get("capability", ""))
            if not capability.strip():
                return
            raw_env = payload.get("environment", "")
            if isinstance(raw_env, str) and len(raw_env) > 256:
                return
            environment = _clean_label(raw_env)
            verified = _read_verified(payload, prediction_error)

            if _is_duplicate_event(self, event):
                return
            key = (capability, environment)
            window = _window_for(
                self._samples, key, self._window)
            window.append((prediction_error, verified))

            if len(window) < self._min_samples:
                return
            count = len(window)
            mean_error = _mean_error(window)
            verified_rate = _verified_rate(window)
            if verified_rate < self._verified_threshold or \
                    mean_error > self._error_threshold:
                self._latched.discard(key)
                return
            if key in self._latched:
                return  # one proposal per crossing, not per sample
            if self._emit(
                capability=capability,
                environment=environment,
                sample_count=count,
                mean_error=mean_error,
                verified_rate=verified_rate,
            ):
                self._latched.add(key)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection_layers %s", self.last_error)
            return

    def _emit(
        self,
        *,
        capability: str,
        environment: str = "",
        sample_count: int,
        mean_error: float,
        verified_rate: float,
    ) -> None:
        """Publish a JSON-safe ``reflection.skill`` candidate proposal."""
        if self._kernel is None:
            return False
        event = make_event(
            event_type="reflection.skill",
            source="reflection",
            logical_time=_next_tick(self._kernel),
            payload={
                "capability": capability,
                "environment": environment,
                "sample_count": int(sample_count),
                "mean_error": float(mean_error),
                "verified_rate": float(verified_rate),
                "candidate": True,
            },
        )
        try:
            self._kernel.publish_event(event)
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"emit failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection_layers %s", self.last_error)
            return False

    def summaries(self) -> Dict[str, Dict[str, Any]]:
        """Return the current per-capability summary (count, mean error, rate)."""
        result: Dict[str, Dict[str, Any]] = {}
        samples = self._samples if isinstance(self._samples, dict) else {}
        for key, window in list(samples.items())[:512]:
            capability = key[0] if isinstance(key, tuple) else key
            if not isinstance(capability, str):
                continue
            # Same capability in two environments is two
            # aggregates; keying by capability alone silently
            # overwrote one environment's summary.
            if isinstance(key, tuple) and len(key) > 1 and key[1]:
                capability = f"{capability}@{key[1]}"
            if capability in result:
                continue
            count = len(_window_entries(window))
            if count == 0:
                result[capability] = {
                    "sample_count": 0,
                    "mean_error": 1.0,
                    "verified_rate": 0.0,
                }
                continue
            result[capability] = {
                "sample_count": count,
                "mean_error": _mean_error(window),
                "verified_rate": _verified_rate(window),
            }
        return result


# ---------------------------------------------------------------------------
# C4 — Architectural layer (meta / cross-capability)
# ---------------------------------------------------------------------------
class ArchitecturalReflector:
    """Meta-reflection: is the architecture still serving the user?

    Consumes ``reflection.completed`` and tracks, per capability, a bounded window
    of prediction errors. The cross-capability meta-signal is the count of distinct
    capabilities whose running mean error is high (``>= error_threshold`` over
    ``>= min_samples``). When that count reaches ``min_capabilities`` it emits ONE
    advisory ``reflection.architectural`` proposal and latches, so it does not
    re-emit until the condition clears and re-crosses. Advisory only: mutates
    nothing, writes no memory, never raises into the bus.
    """

    def __init__(
        self,
        *,
        window: int = _DEFAULT_WINDOW,
        min_samples: int = _DEFAULT_MIN_SAMPLES,
        error_threshold: float = _DEFAULT_ARCH_ERROR_THRESHOLD,
        min_capabilities: int = _DEFAULT_ARCH_MIN_CAPABILITIES,
    ) -> None:
        self._window = _bounded_int(window, _DEFAULT_WINDOW)
        self._min_samples = _bounded_int(min_samples, _DEFAULT_MIN_SAMPLES)
        _et = _as_float(error_threshold, _DEFAULT_ARCH_ERROR_THRESHOLD)
        self._error_threshold = _et if _et > 0 else _DEFAULT_ARCH_ERROR_THRESHOLD
        self._min_capabilities = _bounded_int(min_capabilities, _DEFAULT_ARCH_MIN_CAPABILITIES, 512)
        self._kernel: Any = None
        self.last_error: str = ""
        # capability → bounded deque of prediction_error.
        self._samples: "OrderedDict[str, Deque[float]]" = OrderedDict()
        # Latch: True once a proposal was emitted; cleared when condition clears.
        self._latched = False

    def attach(self, kernel: Any) -> None:
        """Subscribe to ``reflection.completed`` (no-op without a kernel)."""
        if kernel is None or getattr(self, "_kernel", None) is kernel:
            return  # double-attach would double-count samples
        self._kernel = kernel
        kernel.subscribe("reflection.completed", self._on_reflection)

    def _hot_capabilities(self) -> Tuple[str, ...]:
        """Capabilities whose running mean error is high over enough samples."""
        hot = []
        samples = self._samples if isinstance(self._samples, dict) else {}
        for capability, window in list(samples.items())[:512]:
            if not isinstance(capability, str) \
                    or isinstance(window, (str, bytes, dict)) \
                    or window is None:
                continue
            try:
                from itertools import islice
                values = list(islice(iter(window), 10000))
            except TypeError:
                continue
            if len(values) < self._min_samples:
                continue
            mean_error = sum(_as_float(v, 1.0) for v in values) \
                / len(values)
            if mean_error >= self._error_threshold:
                hot.append(capability)
        return tuple(sorted(hot))

    def _on_reflection(self, event: Any) -> None:
        """Update the meta-signal; emit one deduplicated advisory proposal."""
        try:
            payload = _payload_of(event)
            prediction_error = 1.0 if _explicit_failure(payload, verdicts=False) else \
                _as_float(payload.get("prediction_error"), 1.0)
            capability = _clean_label(payload.get("capability", ""))
            if not capability.strip():
                return

            if _is_duplicate_event(self, event):
                return
            window = _window_for(
                self._samples, capability, self._window)
            window.append(prediction_error)

            hot = self._hot_capabilities()
            crossed = len(hot) >= self._min_capabilities

            if not crossed:
                # Condition cleared — reset the latch so a future crossing re-emits.
                self._latched = False
                return
            if self._latched:
                # Already advised for this crossing; do not spam the bus.
                return

            if self._emit(capabilities_affected=hot,
                          metric=len(hot)):
                self._latched = True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection_layers %s", self.last_error)
            return

    def _emit(self, *, capabilities_affected: Tuple[str, ...], metric: int) -> None:
        """Publish a JSON-safe advisory ``reflection.architectural`` proposal."""
        if self._kernel is None:
            return False
        event = make_event(
            event_type="reflection.architectural",
            source="reflection",
            logical_time=_next_tick(self._kernel),
            payload={
                "reason": "persistent_miscalibration_across_capabilities",
                "capabilities_affected": list(capabilities_affected),
                "metric": int(metric),
            },
        )
        try:
            self._kernel.publish_event(event)
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"emit failed: "
                               f"{exc_note(exc)}")
            logger.warning("reflection_layers %s", self.last_error)
            return False


# ---------------------------------------------------------------------------
# C5 — Wiring helper
# ---------------------------------------------------------------------------
@dataclass
class ReflectionLayers:
    """Holder for the attached higher reflection layers (inspectable by callers)."""

    longterm: Optional[LongTermReflector]
    skill: Optional[SkillReflector]
    architectural: Optional[ArchitecturalReflector]


def attach_reflection_layers(
    kernel: Any,
    *,
    longterm: Optional[LongTermReflector] = None,
    skill: Optional[SkillReflector] = None,
    architectural: Optional[ArchitecturalReflector] = None,
    **thresholds: Any,
) -> ReflectionLayers:
    """Attach the three higher reflection layers to ``kernel`` in one place.

    Mirrors the M24 ``attach_reactive_loop`` pattern: any bootstrap gets the same
    wired layers instead of duplicating the subscription dance. Passing an existing
    layer reuses it; otherwise a fresh one is constructed. ``**thresholds`` are
    forwarded to freshly-constructed layers (unknown kwargs are ignored per layer).

    Inert without a kernel (no-op, returns a holder of the given/None layers). Each
    layer isolates its own ``attach`` exception so one failing layer never prevents
    the others from wiring and never crashes bootstrap (Req 6.3).
    """
    if kernel is None:
        # Inert: return whatever was injected (or None) without attaching.
        return ReflectionLayers(longterm=longterm, skill=skill, architectural=architectural)

    lt = longterm if longterm is not None else _make(LongTermReflector, thresholds)
    sk = skill if skill is not None else _make(SkillReflector, thresholds)
    arch = (
        architectural
        if architectural is not None
        else _make(ArchitecturalReflector, thresholds)
    )

    for layer in (lt, sk, arch):
        try:
            layer.attach(kernel)
        except Exception as exc:  # noqa: BLE001
            layer.last_error = (f"attach failed: "
                                f"{exc_note(exc)}")
            logger.warning("reflection_layers %s", layer.last_error)
            continue

    return ReflectionLayers(longterm=lt, skill=sk, architectural=arch)


def _make(cls: Any, thresholds: Dict[str, Any]) -> Any:
    """Construct ``cls`` forwarding only the kwargs it accepts (ignore the rest)."""
    try:
        import inspect

        accepted = set(inspect.signature(cls.__init__).parameters) - {"self"}
        kwargs = {k: v for k, v in thresholds.items() if k in accepted}
        return cls(**kwargs)
    except Exception as exc:  # noqa: BLE001
        layer = cls()
        layer.last_error = (f"construction failed, defaults "
                            f"used: {exc_note(exc)}")
        logger.warning("reflection_layers %s", layer.last_error)
        return layer
