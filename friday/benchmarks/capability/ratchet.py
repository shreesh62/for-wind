"""M14 — the competence ratchet: baselines + a must-improve regression gate.

Persists per-domain competence baselines and gates regressions: a milestone that
drops a MEASURED domain below its baseline (minus tolerance) fails the ratchet.
Unmeasured baselines never block — the first real-machine run establishes them.
The ratchet fabricates nothing: a domain is `measured` only when a real score is
recorded.
"""

from __future__ import annotations

import json

from friday.verdict import is_finite as _is_finite

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple


def _clean(value, limit=512):
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value)[:limit]
    except Exception:
        return "[withheld]"


def _valid_score(value):
    return isinstance(value, (int, float)) and not isinstance(
        value, bool) and _is_finite(value) \
        and 0.0 <= value <= 1.0


@dataclass(frozen=True)
class DomainScore:
    """A per-domain competence score; `measured` is False until a real run."""

    domain: str
    score: float
    measured: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "domain", _clean(self.domain, 128))
        valid = _valid_score(self.score)
        object.__setattr__(self, "score", float(self.score)
                           if valid else 0.0)
        # A corrupt score is unmeasured, never a measured 0.0
        # that blocks / anchors the ratchet.
        object.__setattr__(self, "measured",
                           self.measured is True and valid)


@dataclass(frozen=True)
class RatchetVerdict:
    """Outcome of a ratchet check."""

    passed: bool
    regressions: Tuple[str, ...] = ()
    improvements: Tuple[str, ...] = ()
    detail: str = ""

    def __post_init__(self) -> None:
        # A verdict carrying regressions cannot also pass.
        has_regressions = isinstance(
            self.regressions, (tuple, list)) and any(
            isinstance(v, str) and v
            for v in list(self.regressions)[:10000])
        object.__setattr__(self, "passed",
                           self.passed is True and not has_regressions)
        for name in ("regressions", "improvements"):
            value = getattr(self, name)
            items = value if isinstance(value, (tuple, list)) else ()
            # Collect the first 64 *valid* entries scanning past an
            # empty prefix; truncating first hid real regressions.
            cleaned = []
            for v in list(items)[:10000]:
                if isinstance(v, str) and v:
                    cleaned.append(_clean(v, 128))
                    if len(cleaned) >= 64:
                        break
            object.__setattr__(self, name, tuple(cleaned))
        object.__setattr__(self, "detail", _clean(self.detail, 512))


class CompetenceRatchet:
    """Per-domain baselines + a regression gate (the must-improve mechanism)."""

    _DOMAINS = ("browser", "desktop", "research", "coding", "long_horizon")

    def __init__(self, baseline_path: str, local_path: Optional[str] = None) -> None:
        # The seed is the COMMITTED baseline (guarded pristine / all-unmeasured so
        # we never ship fabricated competence numbers). Real recorded baselines
        # persist to a local, gitignored sibling; load() overlays local over seed
        # and record() writes ONLY the local file.
        self._seed_path = Path(baseline_path)
        self._local_path = (
            Path(local_path)
            if local_path is not None
            else self._seed_path.with_name(self._seed_path.stem + ".local.json")
        )
        # Back-compat alias (some callers referenced ._path as the seed location).
        self._path = self._seed_path
        self.last_overlay_error = ""

    def _overlay(self, path: Path, result: Dict[str, DomainScore]) -> None:
        """Overlay per-domain scores from ``path`` onto ``result`` (in place).

        A missing/corrupt file is a no-op (fail-safe: never blocks, never raises).
        """
        if not path.exists():
            return
        try:
            if path.stat().st_size > 1_000_000:
                raise ValueError("baseline file too large")
            def _no_duplicates(pairs):
                obj = {}
                for key, value in pairs:
                    if key in obj:
                        raise ValueError("duplicate baseline key")
                    obj[key] = value
                return obj
            # Duplicate keys (last-wins) and NaN/Infinity
            # constants are corrupt, not a lower gate.
            data = json.loads(
                path.read_text(encoding="utf-8"),
                object_pairs_hook=_no_duplicates,
                parse_constant=lambda c: (_ for _ in ()).throw(
                    ValueError(f"non-finite constant {c}")))
            if not isinstance(data, dict):
                raise ValueError("baseline root is not an object")
        except Exception as exc:  # noqa: BLE001 - never blocks
            # Corrupt baseline stays unmeasured (never fabricated
            # competence), but the loss is typed, not silent.
            self.last_overlay_error = (
                f"baseline overlay {path.name} failed: "
                f"{type(exc).__name__}")
            return
        for d in self._DOMAINS:
            entry = data.get(d)
            if isinstance(entry, dict) and "score" in entry:
                score = entry["score"]
                if isinstance(score, bool) or not isinstance(
                        score, (int, float)) or not _is_finite(score) or not (0.0 <= score <= 1.0):
                    continue  # corrupt score stays unmeasured
                incoming = DomainScore(
                    d, float(score), entry.get("measured") is True)
                existing = result.get(d)
                # High-water mark: an overlay never lowers a
                # measured baseline or un-measures it.
                if existing is not None and existing.measured \
                        and (not incoming.measured or
                             incoming.score < existing.score):
                    continue
                result[d] = incoming

    def load(self) -> Dict[str, DomainScore]:
        """Load baselines: all-unmeasured defaults, then the committed seed, then
        the local recorded file overlaid on top (local wins per domain)."""
        result: Dict[str, DomainScore] = {
            d: DomainScore(d, 0.0, False) for d in self._DOMAINS
        }
        self._overlay(self._seed_path, result)
        self._overlay(self._local_path, result)
        return result

    def check(
        self, new_scores: Dict[str, float], *, tolerance: float = 0.05
    ) -> RatchetVerdict:
        """PASS iff no MEASURED domain regressed below baseline - tolerance.

        Unmeasured baselines never block (the new score establishes them).
        """
        if not isinstance(new_scores, dict):
            return RatchetVerdict(passed=False, detail="scores unknown: not a mapping")
        if isinstance(tolerance, bool) or not isinstance(
                tolerance, (int, float)) or not _is_finite(tolerance) or not (0.0 <= tolerance <= 1.0):
            return RatchetVerdict(passed=False, detail="tolerance corrupt")
        tolerance = float(tolerance)
        baselines = self.load()
        regressions = []
        improvements = []
        # A measured domain absent from a supplied scorecard is
        # unmeasured now, not silently still passing at its old
        # baseline. (An empty mapping is the inventory no-op: no
        # scores were supplied to gate at all.)
        if new_scores:
            for domain, base in baselines.items():
                if base.measured is True and domain not in new_scores:
                    regressions.append(domain)
        for domain, new_score in new_scores.items():
            base = baselines.get(domain)
            if base is None or base.measured is not True:
                continue
            if isinstance(new_score, bool) or not isinstance(
                    new_score, (int, float)) or not _is_finite(new_score) or not (0.0 <= new_score <= 1.0):
                regressions.append(domain)
            elif new_score < base.score - tolerance:
                regressions.append(domain)
            elif new_score > base.score:
                improvements.append(domain)
        passed = not regressions
        detail = (
            "no regressions" if passed
            else f"regressed: {', '.join(sorted(regressions))}"
        )
        return RatchetVerdict(
            passed=passed,
            regressions=tuple(sorted(regressions)),
            improvements=tuple(sorted(improvements)),
            detail=detail,
        )

    def record(self, new_scores: Dict[str, float]) -> None:
        """Persist new baselines. A domain is marked measured=True only when a
        real score is supplied here; existing higher baselines are not lowered."""
        if not isinstance(new_scores, dict):
            return  # corrupt input records nothing, fabricates nothing
        current = self.load()
        out: Dict[str, Dict] = {}
        for domain in self._DOMAINS:
            base = current.get(domain, DomainScore(domain, 0.0, False))
            if domain in new_scores and isinstance(
                    new_scores[domain], (int, float)) and not isinstance(
                    new_scores[domain], bool) \
                    and _is_finite(new_scores[domain]) \
                    and 0.0 <= new_scores[domain] <= 1.0:
                new_score = float(new_scores[domain])
                # Ratchet upward: never record a lower baseline than an existing
                # measured one (the gate protects the high-water mark).
                if base.measured is True and new_score < base.score:
                    out[domain] = {"score": base.score, "measured": True}
                else:
                    out[domain] = {"score": new_score, "measured": True}
            else:
                out[domain] = {"score": float(base.score) if _valid_score(base.score) else 0.0, "measured": base.measured is True}
        # Write to the LOCAL file only — the committed seed stays pristine.
        self._local_path.parent.mkdir(parents=True, exist_ok=True)
        self._local_path.write_text(json.dumps(out, indent=2), encoding="utf-8")
