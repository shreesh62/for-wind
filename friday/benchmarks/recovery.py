"""M24 (activation) — recovery-rate benchmark (audit objective 5).

Measures the now-active failure→recovery loop deterministically and hermetically:
feed a fixed set of synthetic failure verdicts through a real kernel wired with the
reactive loop, and count how many produced an ACTIONABLE recovery proposal (a
`recovery.proposed` event whose plan has a chosen alternative). This exposes
recovery rate, failure-cause (domain) distribution, and proposal counts — the
"success/recovery-rate/failure-cause" metrics the audit asks every capability to
expose.

Deterministic: no LLM, no network, no wall-clock dependence. NOT part of the
5-domain competence scorecard and never recorded to the committed baseline
(mirrors the M23 web-independence suite policy).
"""

from __future__ import annotations


from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from friday.verification.failure import classify_error_category


@dataclass(frozen=True)
class RecoveryScenario:
    """One synthetic failure to feed through the loop (always an unmet verdict)."""

    id: str
    requirement: str          # drives RepairDiagnoser (gather/produce/file/navigate/deliver)
    category: str             # free-form error_category → FailureDomain (distribution)
    capability: str = ""
    environment: str = ""
    reversible: bool = True
    blocked: bool = False

    def __post_init__(self) -> None:
        def _clean(v, limit=512):
            if not isinstance(v, str):
                return ""
            try:
                from friday.secrets_text import redact
                return redact(v)[:limit]
            except Exception:  # noqa: BLE001
                return "[withheld]"
        object.__setattr__(self, "id", _clean(self.id, 200))
        object.__setattr__(self, "requirement", _clean(self.requirement))
        object.__setattr__(self, "category", _clean(self.category, 128))
        object.__setattr__(self, "capability", _clean(self.capability, 256))
        object.__setattr__(self, "environment", _clean(self.environment, 256))
        # "false"/1 is not reversible; unknown blocked is not blocked.
        object.__setattr__(self, "reversible", self.reversible is True)
        object.__setattr__(self, "blocked", self.blocked is True)



def _count(v):
    return v if isinstance(v, int) and not isinstance(v, bool) \
        and 0 <= v <= 10 ** 9 else None


def _clean_key(v):
    if not isinstance(v, str) or not v:
        return "unknown"
    try:
        from friday.secrets_text import redact
        return redact(v)[:64] or "unknown"
    except Exception:
        return "[withheld]"


def _clean_counts(value):
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, count in list(value.items())[:64]:
        cleaned = _clean_key(key)
        n = _count(count)
        if n is not None:
            out[cleaned] = out.get(cleaned, 0) + n
    return out

def _ratio(num, den):
    n, d = _count(num), _count(den)
    if n is None or d is None or d <= 0:
        return 0.0
    # More proposals than failures caps at 1.0, not 0.0
    # (which read as "no proposals at all").
    return min(n, d) / d

@dataclass
class RecoveryMetrics:
    """Aggregate outcome of a recovery benchmark run (JSON-projectable)."""

    total_failures: int = 0
    proposals: int = 0             # recovery.proposed events emitted
    actionable: int = 0            # proposals with a chosen alternative
    by_domain: Dict[str, int] = field(default_factory=dict)
    by_failure_class: Dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.total_failures = _count(self.total_failures) or 0
        self.proposals = min(_count(self.proposals) or 0,
                             self.total_failures)
        self.actionable = min(_count(self.actionable) or 0, self.proposals)
        self.by_domain = _clean_counts(self.by_domain)
        self.by_failure_class = _clean_counts(self.by_failure_class)

    @property
    def recovery_rate(self) -> float:
        """Fraction of failures that yielded an actionable recovery, in [0,1]."""
        return _ratio(self.actionable, self.total_failures)

    @property
    def proposal_rate(self) -> float:
        """Fraction of failures that produced any recovery proposal, in [0,1]."""
        return _ratio(self.proposals, self.total_failures)

    def to_payload(self) -> Dict[str, Any]:
        return {
            "total_failures": _count(self.total_failures) or 0,
            "proposals": min(_count(self.proposals) or 0,
                             _count(self.total_failures) or 0),
            "actionable": min(_count(self.actionable) or 0,
                              _count(self.proposals) or 0,
                              _count(self.total_failures) or 0),
            "recovery_rate": round(self.recovery_rate, 4),
            "proposal_rate": round(self.proposal_rate, 4),
            "by_domain": _clean_counts(self.by_domain),
            "by_failure_class": _clean_counts(self.by_failure_class),
        }

    def to_markdown(self) -> str:
        payload = self.to_payload()
        lines = [
            "# Recovery Benchmark",
            "",
            f"- Failures: {payload['total_failures']}",
            f"- Recovery proposals: {payload['proposals']} (proposal rate {self.proposal_rate:.4f})",
            f"- Actionable recoveries: {payload['actionable']} (recovery rate {self.recovery_rate:.4f})",
            "",
            "| Failure domain | count |",
            "|---|---|",
        ]
        for domain, count in sorted(_clean_counts(self.by_domain).items()):
            lines.append(f"| {domain} | {count} |")
        return "\n".join(lines)


def default_recovery_scenarios() -> Tuple[RecoveryScenario, ...]:
    """A fixed, domain-general scenario set (no app/site identity — Axiom 15)."""
    return (
        RecoveryScenario("gather", "information about the topic must be gathered",
                         category="target_not_found", capability="research", environment="web"),
        RecoveryScenario("produce", "a written summary must be produced",
                         category="adapter_failed", capability="synthesize"),
        RecoveryScenario("file", "the document must be saved to a file",
                         category="desktop_error", capability="write_file"),
        RecoveryScenario("navigate", "the page must be navigated to and opened",
                         category="window_not_found", capability="navigate", environment="web"),
        RecoveryScenario("gather2", "sources must be collected and read",
                         category="perception_unavailable", capability="research", environment="web"),
        RecoveryScenario("produce2", "content must be synthesized from the sources",
                         category="verification_failed", capability="synthesize"),
    )


class RecoveryBenchmark:
    """Runs recovery scenarios through a kernel wired with the reactive loop."""

    def __init__(self, kernel: Any, *, reactive_loop: Any = None) -> None:
        from friday.kernel.reactive_loop import attach_reactive_loop
        from friday.verification.publisher import VerificationEventPublisher

        self._kernel = kernel
        # Reuse an already-attached loop if provided; otherwise wire one (logging off
        # to keep the benchmark quiet). Recovery is the component we measure.
        self._loop = reactive_loop or attach_reactive_loop(kernel, enable_logging=False)
        self._publisher = VerificationEventPublisher(kernel=kernel)
        self._proposals: List[dict] = []
        kernel.subscribe("recovery.proposed", self._capture)

    def _capture(self, event: Any) -> None:
        payload = getattr(event, "payload", {}) or {}
        if isinstance(payload, dict):
            chosen = payload.get("chosen")
            # Retain only actionability, never the raw chosen text
            # (it may carry secret material into retained state).
            description = chosen.get("description") if isinstance(
                chosen, dict) else None
            from friday.verification.evidence_law import (
                looks_like_placeholder)
            keep = {
                "failure_class": _clean_key(payload.get("failure_class")),
                "chosen": {"description": "alternative"}
                if isinstance(description, str)
                and description.strip()
                and not looks_like_placeholder(description) else None,
            }
        else:
            keep = {}
        self._proposals.append(keep)
        del self._proposals[:-10000]

    def run(self, scenarios: Optional[Tuple[RecoveryScenario, ...]] = None) -> RecoveryMetrics:
        """Publish each scenario as a failed verdict and aggregate the outcome."""
        from friday.verification.evidence_law import ExecutionEvidence

        if scenarios is None:
            scenarios = default_recovery_scenarios()
        if not isinstance(scenarios, (tuple, list)):
            scenarios = ()
        metrics = RecoveryMetrics()
        if len(scenarios) > 1000:
            # Oversized suite is unrun, not scored over a subset.
            metrics.total_failures = len(scenarios)
            return metrics
        seen_ids = set()
        for sc in list(scenarios)[:1000]:
            if not isinstance(sc, RecoveryScenario):
                metrics.total_failures += 1
                continue
            if isinstance(sc.id, str) and sc.id in seen_ids:
                metrics.total_failures += 1
                continue  # duplicate id: counted, not re-published
            if isinstance(sc.id, str):
                seen_ids.add(sc.id)
            metrics.total_failures += 1
            domain = classify_error_category(sc.category).value
            metrics.by_domain[domain] = metrics.by_domain.get(domain, 0) + 1

            before = len(self._proposals)
            self._publisher.publish_verdict(
                goal_id=f"recovery-bench:{sc.id}",
                requirement=sc.requirement,
                satisfied=False,
                evidence=ExecutionEvidence(),
                capability=sc.capability,
                environment=sc.environment,
                reversible=sc.reversible is True,
                blocked=sc.blocked is True,
            )
            # Recovery reacts synchronously on the same thread (kernel bus.publish).
            new = self._proposals[before:]
            _actionable_counted = False
            if new:
                metrics.proposals += len(new)
                for payload in new:
                    fclass = _clean_key(payload.get("failure_class"))
                    if fclass in metrics.by_failure_class or len(
                            metrics.by_failure_class) < 64:
                        metrics.by_failure_class[fclass] = (
                            metrics.by_failure_class.get(fclass, 0) + 1
                        )
                    chosen = payload.get("chosen")
                    # Actionable means a real alternative dict with a
                    # description; "false"/{}/[] prove nothing.
                    # Counted once per failure: several proposals for
                    # one failure are not several recoveries.
                    if isinstance(chosen, dict) and isinstance(
                            chosen.get("description"), str) and chosen[
                            "description"].strip() and not _actionable_counted:
                        metrics.actionable += 1
                        _actionable_counted = True

        return metrics
