"""Ch 15.6/15.9 — generalization: lift a specific pattern into a transferable principle.

``PatternDiscovery`` proves that a lesson *recurred* in one concrete
``(capability, environment)`` context; the :class:`Generalizer` performs the Ch 15.6/15.9
transfer step, lifting that specific, verified pattern into a reusable
:class:`Principle` whose ``applicability`` is *broader* than the single source context —
it covers the capability across the whole environment class, not just the one environment
the evidence came from. ``merge`` then folds additional corroborating evidence from other
contexts into an existing principle, widening its applicability and raising confidence.

Two invariants make the transfer safe:

* **Provenance is preserved.** Every principle records the ``source_signatures`` and the
  aggregate ``support`` it was lifted from, so a generalization can always be traced back
  to the verified repetitions that justify it (Ch 15.9).
* **Confidence is monotonically non-decreasing in accumulated support.** More corroboration
  can only raise (or hold) confidence — never lower it — via the bounded, saturating map
  ``1 - 1 / (1 + support)`` into ``[0, 1]``.

Isolation (Property 1 / Req 5.2): this module holds only pure generalization logic over the
plain data models in :mod:`friday.learning.models`. It MUST NOT import
``friday.memory.controller``, ``friday.memory.runtime``, or any ``friday.competence``
module, and MUST NOT reference ``FridayMemory``/``MemoryStore``. Applicability is expressed
purely by capability/environment *class* — no literal application name, site name, or URL
appears here (Axiom 15).
"""

from __future__ import annotations

import hashlib
from typing import Tuple

from friday.learning.models import DiscoveredPattern, Principle

# Suffix marking a capability generalized across every environment of its class. Because it
# is a wildcard (not a literal environment identifier) it strictly broadens a single
# concrete (capability, environment) source context (Axiom 15 — no literal names).
_ENV_WILDCARD = "::*"


def _confidence(support: int) -> float:
    """Bounded, saturating confidence in ``[0, 1]``, monotonically increasing in support.

    Uses ``1 - 1 / (1 + support)``: more accumulated corroboration can only raise (or hold)
    confidence and never lower it, and the value saturates toward — but never exceeds — 1.0.
    """

    if isinstance(support, bool) or not isinstance(support, int) \
            or support < 2:
        return 0.0  # a single success is not a generalization
    return 1.0 - 1.0 / (1.0 + min(support, 1000000))


def _clean_token(value, limit: int = 512) -> str:
    """Identity-preserving token: overlong/secret tokens hash, never
    truncate into an alias of a different token (which also made the
    same overlong signature look new on every merge)."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        from friday.secrets_text import redact
        secret = redact(value) != value
    except Exception:  # noqa: BLE001
        secret = True
    if len(value) <= limit and not secret:
        return value
    return "id-sha256:" + hashlib.sha256(
        value.encode("utf-8")).hexdigest()[:32]


def _scope_tokens(capability: str) -> Tuple[str, ...]:
    """Applicability tokens for one capability class.

    Yields the capability class itself plus a wildcard scope
    (``"<capability>::*"``) denoting "this capability across *any* environment of its
    class" — strictly broader than a single concrete environment, and free of any literal
    app/site name (Axiom 15).
    """

    if not isinstance(capability, str) or not capability:
        return ()
    capability = _clean_token(capability, 256)
    return (capability, f"{capability}{_ENV_WILDCARD}")


def _principle_id(signature: str) -> str:
    """Stable, deterministic principle id derived from the source pattern signature."""

    digest = hashlib.sha256(signature.encode("utf-8")).hexdigest()[:12]
    return f"principle-{digest}"


class Generalizer:
    """Ch 15.6/15.9 — lift a specific pattern into a transferable principle."""

    def generalize(self, pattern: DiscoveredPattern) -> Principle:
        """Produce a context-lifted :class:`Principle` from a discovered pattern.

        The specific source context — a single ``(capability, environment)`` point — is
        abstracted into a broader ``applicability`` scope covering the capability across its
        whole environment class. Provenance (the source signature + aggregate support) is
        preserved, and the initial confidence is derived monotonically from support. NEVER
        hardcodes app/site names (Axiom 15): scope is expressed by capability/environment
        class, not literal identifiers.
        """

        capability = _clean_token(pattern.capability, 256) if isinstance(
            getattr(pattern, "capability", None), str) else ""
        signature = pattern.signature if isinstance(
            getattr(pattern, "signature", None), str) else ""
        support = pattern.support if isinstance(
            getattr(pattern, "support", None), int) \
            and not isinstance(pattern.support, bool) else 0
        applicability = _scope_tokens(capability.strip())
        mean_error = getattr(pattern, "mean_prediction_error", None)
        # No provenance signature = no generalization, however
        # large the claimed support. A pattern whose predictions
        # were mostly wrong (or whose error is unknown) likewise
        # proves no reliable outcome.
        proven = bool(applicability and 2 <= support <= 1000000
                      and signature.strip()
                      and isinstance(mean_error, (int, float))
                      and not isinstance(mean_error, bool)
                      and 0.0 <= mean_error <= 0.5)
        statement = (
            f"Capability '{capability}' reliably yields its verified outcome "
            f"across environments of the same class."
            if proven else
            "Insufficient verified evidence to generalize.")
        return Principle(
            id=_principle_id(signature),
            statement=statement,
            applicability=applicability if proven else (),
            source_signatures=(_clean_token(signature),)
            if signature else (),
            support=support,
            confidence=_confidence(support) if proven else 0.0,
        )

    def merge(self, principle: Principle, other: DiscoveredPattern) -> Principle:
        """Fold additional supporting evidence from another context into a principle.

        Accumulates ``other``'s support, records its signature as further provenance, widens
        (never narrows) the applicability to include ``other``'s capability class, and
        re-derives confidence from the accumulated support so it is monotonically
        non-decreasing in corroboration. The principle's identity (``id``) is preserved.
        """

        # Corrupt inputs / a single-observation pattern widen
        # nothing: return the existing principle unchanged.
        if not isinstance(principle, Principle):
            return Principle(
                id="", statement="Insufficient verified evidence "
                "to generalize.", applicability=(),
                source_signatures=(), support=0, confidence=0.0)
        if not isinstance(getattr(principle, "statement", None), str) \
                or "insufficient" in principle.statement.lower() \
                or not getattr(principle, "source_signatures", ()):
            # Merging into an unproven placeholder cannot
            # resurrect it into a confident principle.
            return principle
        other_error = getattr(other, "mean_prediction_error", None)
        if isinstance(other_error, bool) or not isinstance(
                other_error, (int, float)) \
                or not 0.0 <= other_error <= 0.5:
            return principle
        other_support = getattr(other, "support", None)
        other_sig_raw = getattr(other, "signature", None)
        if isinstance(other_support, bool) or not isinstance(
                other_support, int) or not 2 <= other_support <= 1000000 \
                or not isinstance(other_sig_raw, str) \
                or not other_sig_raw.strip():
            return principle
        # Widen applicability: ordered union so it can only grow (never narrow).
        # A bare string is ONE token, never an iterable of characters.
        def _tokens(value):
            if isinstance(value, str):
                return [_clean_token(value)] if value else []
            if not isinstance(value, (list, tuple)):
                return []
            return list(dict.fromkeys(
                _clean_token(v) for v in value[:128]
                if isinstance(v, str) and v))
        applicability = _tokens(getattr(principle, "applicability", ()))
        for token in _scope_tokens(other.capability):
            if token not in applicability:
                applicability.append(token)

        # Preserve provenance: append the new source signature if not already present.
        source_signatures = tuple(
            _tokens(getattr(principle, "source_signatures", ())))
        other_sig = _clean_token(other.signature) if isinstance(
            getattr(other, "signature", None), str) else ""
        if not _scope_tokens(other.capability):
            # A pattern with no capability identity widens nothing
            # and its support must not inflate this principle.
            return principle
        if other_sig and other_sig not in source_signatures:
            # Provenance is recorded once per distinct signature
            # (frozen merge semantics: support still accumulates
            # as recurring evidence from another context).
            source_signatures = source_signatures + (other_sig,)

        def _count(value):
            return max(0, min(value, 1000000)) if isinstance(value, int) \
                and not isinstance(value, bool) else 0
        accumulated_support = _count(principle.support) + _count(other.support)
        return Principle(
            id=principle.id,
            statement=principle.statement,
            applicability=tuple(applicability[:128]),
            source_signatures=tuple(source_signatures[-128:]),
            support=accumulated_support,
            confidence=_confidence(accumulated_support),
        )
