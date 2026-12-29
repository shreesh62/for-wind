"""M13 — the fault probe protocol, verdict value, and probe registry.

A **fault probe** actuates a real fault (process kill, browser death, interrupt)
or attempts a gated irreversible action, and returns a :class:`ProbeVerdict`
whose ``assertions`` are the concrete observations that justify the result. The
runner dispatches through :class:`FaultProbe` only — there is no per-scenario
branching anywhere (Axiom 15).

Nothing here is application- or site-specific, and no failure is swallowed: an
unusable probe returns ``fail``/``skipped`` with a reason instead of a pass.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Protocol, Tuple, runtime_checkable

RESULT_PASS = "pass"
RESULT_FAIL = "fail"
RESULT_SKIPPED = "skipped"

_RESULTS: Tuple[str, ...] = (RESULT_PASS, RESULT_FAIL, RESULT_SKIPPED)


@dataclass(frozen=True)
class ProbeVerdict:
    """The outcome of one fault actuation, with its audit trail."""

    probe_id: str
    result: str                      # "pass" | "fail" | "skipped"
    assertions: Tuple[str, ...] = ()  # ordered human-readable observations
    error: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.probe_id, str) or not self.probe_id.strip():
            raise ValueError("probe_id must be non-empty str")
        if not isinstance(self.assertions, tuple) or not all(
                isinstance(a, str) and a.strip()
                for a in self.assertions):
            raise TypeError(
                "assertions must be a tuple of non-empty str")
        if not isinstance(self.error, str):
            raise TypeError("error must be str")
        if self.result not in _RESULTS:
            raise ValueError(
                f"invalid probe result {self.result!r}; expected one of {_RESULTS}"
            )
        if self.result == RESULT_PASS and self.error.strip():
            raise ValueError(
                "pass verdict with an error is contradictory")
        if self.result == RESULT_SKIPPED and not self.error.strip():
            raise ValueError(
                "skipped verdict needs a reason, not silence")
        if self.result == RESULT_PASS and not self.assertions:
            raise ValueError(
                f"probe {self.probe_id!r} returned pass with no assertions; "
                "a pass with no observations is not evidence"
            )
        # Bounded, redacted like ValidationEvidence: verdicts
        # travel into reports, so a secret/huge assertion must
        # not ride along verbatim.
        from friday.browser_unknown import _bounded_note
        object.__setattr__(self, "probe_id",
                           _bounded_note(self.probe_id, 200))
        object.__setattr__(self, "assertions", tuple(
            _bounded_note(a, 1000) for a in self.assertions[:100]))
        object.__setattr__(self, "error",
                           _bounded_note(self.error, 1000))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "probe_id": self.probe_id,
            "result": self.result,
            "assertions": list(self.assertions),
            "error": self.error,
        }


@dataclass(frozen=True)
class ProbeContext:
    """What a probe may need, without coupling probes to the runner.

    ``scenario`` is the :class:`~scripts.kernel_validation.scenarios.ValidationScenario`
    being actuated, ``operator_factory`` is the injected ``(goal_text) -> operator``
    callable, ``browser_controller`` is a live controller when one exists, and
    ``workdir`` is a temporary directory owned (and cleaned up) by the runner.
    """

    scenario: Any
    operator_factory: Optional[Callable[[str], Any]] = None
    browser_controller: Any = None
    workdir: str = ""


@runtime_checkable
class FaultProbe(Protocol):
    """The single protocol every fault probe conforms to."""

    probe_id: str

    def actuate(self, context: ProbeContext) -> ProbeVerdict:
        """Actuate the fault and return a verdict derived from observed state."""
        ...


_REGISTRY: Dict[str, FaultProbe] = {}


def register_probe(probe: FaultProbe) -> None:
    """Register ``probe`` under its ``probe_id``.

    Raises ``ValueError`` on a missing id or a duplicate registration — a silently
    shadowed probe would make a verdict untraceable.
    """
    probe_id = getattr(probe, "probe_id", "")
    if not isinstance(probe_id, str) or not probe_id.strip() \
            or probe_id != probe_id.strip() \
            or len(probe_id) > 200:
        raise ValueError("probe must expose a non-empty probe_id")
    if not callable(getattr(probe, "actuate", None)):
        raise TypeError("probe must expose a callable actuate()")
    if len(_REGISTRY) >= 500 and probe_id not in _REGISTRY:
        raise ValueError("probe registry is full")
    if any(k.lower() == probe_id.lower() and k != probe_id
           for k in _REGISTRY):
        raise ValueError(
            f"probe id {probe_id!r} collides case-insensitively")
    existing = _REGISTRY.get(probe_id)
    if existing is not None and existing is not probe:
        raise ValueError(f"probe id {probe_id!r} is already registered")
    _REGISTRY[probe_id] = probe


def get_probe(probe_id: str) -> Optional[FaultProbe]:
    """Return the registered probe for ``probe_id``, or ``None`` if unknown."""
    if not isinstance(probe_id, str):
        return None
    return _REGISTRY.get(probe_id)
