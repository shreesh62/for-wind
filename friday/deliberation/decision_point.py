"""M25 — DecisionPoint: a first-class, immutable representation of a recurring choice.

A ``DecisionPoint`` is a frozen (immutable) dataclass that captures everything the
preference resolution pipeline needs to determine how to resolve a recurring choice:
an identity key, goal/environment context, available options, risk estimate,
reversibility flag, candidate preferences from memory, and generic metadata.

Design invariants:
- NO application-specific fields (Axiom 15): no ``app_name``, ``dialog_id``,
  ``site_url``, or window title. The ``decision_id`` is a semantic key
  (e.g. ``"default_browser_profile"``, ``"download_directory"``).
- Frozen (immutable) and JSON-projectable (``to_dict()``).
- Imports only stdlib + ``friday.events.event.FrozenDict`` (the
  secret-material detector below lazily reuses
  ``friday.secrets_text.secret_key_by_parts``).
"""

from __future__ import annotations


from friday.verdict import is_finite as _is_finite

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, Tuple


def _clamp01(value: float, fallback: float = 0.0) -> float:
    """Clamp into [0, 1]; bool/str/non-finite -> fallback."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return fallback
    if not _is_finite(number) or number < 0:
        return fallback
    return min(1.0, number)


def _clean_text(value: Any, limit: int = 512) -> str:
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value)[:limit]
    except Exception:  # noqa: BLE001
        return "<withheld>"


def _clean_options(value: Any) -> Tuple[str, ...]:
    if isinstance(value, str):
        return (_clean_text(value),) if value else ()
    if not isinstance(value, (list, tuple)):
        return ()
    # Keep one past the 128 cap as a sentinel: construction stays
    # permissive (pinned), but downstream gates see >128 and ask
    # instead of resolving among a silently truncated survivor set.
    cleaned = []
    for v in value[:129]:
        if isinstance(v, str) and v:
            text = _clean_text(v)
            if text and text not in cleaned:
                cleaned.append(text)
    return tuple(cleaned)


def _clean_value(value: Any, depth: int = 0) -> Any:
    """Bounded JSON-safe projection; secrets redacted, never raw nested."""
    if depth > 4:
        return "<truncated>"
    if isinstance(value, str):
        try:
            from friday.secrets_text import redact
            return redact(value[:256 + 1024])[:256]  # redact before truncating
        except Exception:  # noqa: BLE001 - withhold on redactor failure
            return "<withheld>"
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value if _is_finite(value) \
            and abs(value) <= 10 ** 18 else None
    if isinstance(value, dict):
        out = {}
        for k, v in list(value.items())[:16]:
            if isinstance(k, str):
                clean_key = _clean_text(k, 128)
                if clean_key not in out:
                    out[clean_key] = ("[redacted]" if _is_secret_key(k)
                                      else _clean_value(v, depth + 1))
        return out
    if isinstance(value, (list, tuple)):
        return [_clean_value(v, depth + 1) for v in list(value)[:8]]
    return "<unsupported>"


_SECRET_KEY_PARTS = ("password", "passwd", "secret", "token", "api_key",
                     "apikey", "private_key", "credential", "authorization",
                     "cookie", "session_id", "otp", "cvv", "pin", "auth",
                     "bearer", "passphrase", "pwd")


def _is_secret_key(key: Any) -> bool:
    from friday.secrets_text import secret_key_by_parts
    return secret_key_by_parts(key, _SECRET_KEY_PARTS)


def _clean_metadata(value: Any) -> dict:
    if not isinstance(value, dict):
        return {}
    cleaned = {}
    for key, item in list(value.items())[:128]:
        if not isinstance(key, str):
            continue
        clean_key = _clean_text(key, 128)
        if clean_key not in cleaned:  # collision: first wins, no overwrite
            cleaned[clean_key] = "[redacted]" if _is_secret_key(key) \
                else _clean_value(item)
    return cleaned


# ---------------------------------------------------------------------------
# Secret-material detection + canonical decision identity.
#
# A decision/preference id is an opaque identity key, not prose and
# not a value.  A secret-shaped id (labelled/token/high-entropy
# shape) is therefore never stored or emitted raw, but it is also
# not rejected: it canonicalises to an opaque ``id-sha256:...``
# form, consistently on every path that keys by it (learn, apply,
# correct, supersede, explain, resolve/query, DecisionPoint), so
# the same raw id always finds its own record.  Secret *values*
# are a different boundary and stay rejected by the resolver.
# A bare numeric id is not secret material and round-trips as-is
# (the prose redactor would mask it as card/phone-shaped).
# Overlong ids canonicalise to "" (rejected by callers), never
# truncated into an alias of another decision.
# ---------------------------------------------------------------------------

_SECRET_PREFIXES = ("sk-", "ghp_", "gho_", "glpat-", "xoxb-", "xoxp-", "Bearer ")
_PEM_MARKERS = ("-----BEGIN",)
_VAULT_RE = re.compile(r"^vault://")


def _shannon_entropy(s: str) -> float:
    """Compute Shannon entropy (bits per character) for a string."""
    if not s:
        return 0.0
    freq: Dict[str, int] = {}
    for ch in s:
        freq[ch] = freq.get(ch, 0) + 1
    length = len(s)
    entropy = 0.0
    for count in freq.values():
        p = count / length
        if p > 0:
            entropy -= p * math.log2(p)
    return entropy


_LABELLED_SECRET_RE = re.compile(
    r"(?i)\b(?:password|passwd|passphrase|pwd|api[_ -]?key|"
    r"access[_ -]?token|auth[_ -]?token|refresh[_ -]?token|secret|"
    r"private[_ -]?key|signing[_ -]?key|encryption[_ -]?key|"
    r"access[_ -]?key|ssh[_ -]?key|credential|cookie|session|"
    r"otp|pin|cvv|token|bearer|auth)\b\s*(?:[:=]|\bis\b|\bhain?\b)\s*\S+"
    r"|<\s*redacted\s*>|\[\s*redacted\s*\]")


def contains_secret_material(value: Any, _depth: int = 0) -> bool:
    """True if ``value`` looks like secret material (conservative).

    Scans nested dict/list/tuple/set values (bounded), known token
    prefixes anywhere in the text (case-insensitive), labelled
    ``password=...`` forms, PEM markers, and high-entropy base64
    blocks. Vault references (``vault://...``) are allowed only when
    the whole value is that opaque reference.
    """
    if _depth > 6:
        return True  # uninspectably nested: fail closed
    if isinstance(value, (bytes, bytearray)):
        if len(value) > 8192:
            return True  # beyond the scan window: fail closed
        try:
            value = bytes(value).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return True
    if isinstance(value, dict):
        if len(value) > 128:
            return True  # unscanned remainder: fail closed
        return any(
            contains_secret_material(k, _depth + 1)
            or (_is_secret_material_key(k) and bool(v))
            or contains_secret_material(v, _depth + 1)
            for k, v in list(value.items())[:128])
    if isinstance(value, (list, tuple, set, frozenset)):
        if len(value) > 128:
            return True
        return any(contains_secret_material(v, _depth + 1)
                   for v in list(value)[:128])
    if not isinstance(value, str):
        return False
    if len(value) > 8192:
        return True  # beyond the scan window: fail closed
    if _VAULT_RE.match(value) and not any(
            prefix.lower() in value.lower()
            for prefix in _SECRET_PREFIXES) and not _LABELLED_SECRET_RE.search(
            value):
        return False
    lowered = value.lower()
    for prefix in _SECRET_PREFIXES:
        if prefix.lower() in lowered:
            return True
    for marker in _PEM_MARKERS:
        if marker in value:
            return True
    if _LABELLED_SECRET_RE.search(value):
        return True
    b64_pattern = re.compile(r"[A-Za-z0-9+/=]{20,}")
    for match in b64_pattern.finditer(value[:8192]):
        if _shannon_entropy(match.group()) > 4.0:
            return True
    return False


_SECRET_MATERIAL_KEY_PARTS = ("password", "passwd", "secret", "token", "api_key",
                     "apikey", "private_key", "credential", "authorization",
                     "cookie", "session_id", "otp", "cvv", "pin", "auth",
                     "bearer", "passphrase", "pwd")


def _is_secret_material_key(key: Any) -> bool:
    from friday.secrets_text import secret_key_by_parts
    return secret_key_by_parts(key, _SECRET_MATERIAL_KEY_PARTS,
                               non_str=False)


def _clean_decision_id(value: Any) -> str:
    """Canonical identity form of a decision/preference key.

    Non-string, empty/whitespace-only, and overlong (>512) ids
    canonicalise to ``""``.  A secret-shaped id hashes to
    ``id-sha256:<32 hex>`` (idempotent: that form is not itself
    secret material).  Any other id, bare numeric included,
    round-trips stripped but otherwise verbatim.
    """
    if not isinstance(value, str) or len(value) > 512:
        return ""
    stripped = value.strip()
    if not stripped:
        return ""
    if contains_secret_material(stripped):
        return "id-sha256:" + hashlib.sha256(
            stripped.encode("utf-8", "surrogatepass")).hexdigest()[:32]
    return stripped


@dataclass(frozen=True)
class DecisionPoint:
    """An immutable representation of a recurring choice requiring resolution.

    Fields
    ------
    decision_id : str
        Semantic key identifying the type of decision (e.g. ``"download_directory"``).
    goal_context : str
        Goal identifier or description providing the purpose context.
    environment : str
        Environment fingerprint or name where the decision arises.
    options : tuple
        Available choices (tuple of strings for hashability/immutability).
    risk : float
        Estimated risk in [0, 1] (clamped on construction).
    reversible : bool
        Whether the choice can be easily undone.
    category : str
        Generic task/object category (never application-specific).
    candidates : tuple
        Candidate preferences retrieved from memory (may be empty).
    metadata : dict
        Additional JSON-safe context.
    """

    decision_id: str
    goal_context: str
    environment: str
    options: Tuple[str, ...]
    risk: float
    reversible: bool
    category: str
    candidates: Tuple[Any, ...]
    metadata: dict

    def __init__(
        self,
        *,
        decision_id: str = "",
        goal_context: str = "",
        environment: str = "",
        options: Any = (),
        risk: float = 0.0,
        reversible: bool = True,
        category: str = "",
        candidates: Any = (),
        metadata: Any = None,
    ) -> None:
        # Overlong identity/options are rejected, never truncated
        # into an alias of a different decision or choice.
        if isinstance(decision_id, str) and len(decision_id) > 512:
            raise ValueError("DecisionPoint decision_id overlong")
        _raw_options = options if isinstance(options, (list, tuple)) else (
            (options,) if isinstance(options, str) else ())
        if any(isinstance(o, str) and len(o) > 512
               for o in _raw_options[:128]):
            raise ValueError("DecisionPoint option overlong")
        # Use object.__setattr__ because the dataclass is frozen.
        # Unknown risk is maximal (1), never 0; "false" is not reversible.
        object.__setattr__(self, "decision_id",
                           _clean_decision_id(decision_id))
        object.__setattr__(self, "goal_context", _clean_text(goal_context))
        object.__setattr__(self, "environment", _clean_text(environment, 256))
        object.__setattr__(self, "options", _clean_options(options))
        object.__setattr__(self, "risk", _clamp01(risk, fallback=1.0))
        object.__setattr__(self, "reversible", reversible is True)
        object.__setattr__(self, "category", _clean_text(category, 256))
        # Candidates ride in reprs: store only the cleaned
        # projection, never the raw caller objects/dicts.
        object.__setattr__(
            self, "candidates",
            tuple(self._clean_candidate(c) for c in candidates[:129])
            if isinstance(candidates, (list, tuple)) else ())
        object.__setattr__(self, "metadata", _clean_metadata(metadata))
        # Fail-fast validation (Requirement 1.4).
        if not self.decision_id:
            raise ValueError("DecisionPoint requires a non-empty decision_id")
        if not self.options:
            raise ValueError("DecisionPoint requires at least one option")

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-safe projection of this DecisionPoint."""
        # Re-sanitise: frozen fields can be mutated via
        # object.__setattr__; never emit NaN risk, a truthy
        # "false", or secret options.
        candidates = self.candidates if isinstance(
            self.candidates, (list, tuple)) else ()
        return {
            "decision_id": _clean_decision_id(self.decision_id),
            "goal_context": _clean_text(self.goal_context),
            "environment": _clean_text(self.environment, 256),
            "options": list(_clean_options(self.options)),
            "risk": _clamp01(self.risk, fallback=1.0),
            "reversible": self.reversible is True,
            "category": _clean_text(self.category, 256),
            "candidates": [self._clean_candidate(c)
                           for c in candidates[:129]],
            "metadata": _clean_metadata(self.metadata),
        }

    @staticmethod
    def _clean_candidate(candidate: Any) -> Any:
        if hasattr(candidate, "to_dict"):
            try:
                candidate = candidate.to_dict()
            except Exception:  # noqa: BLE001 - never leak via exception
                return "<candidate withheld>"
        return _clean_value(candidate)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "DecisionPoint":
        """Reconstruct a DecisionPoint from a JSON-safe dict (best-effort)."""
        if not isinstance(data, dict):
            raise ValueError("DecisionPoint.from_dict requires a dict")
        return cls(
            decision_id=data.get("decision_id", ""),
            goal_context=data.get("goal_context", ""),
            environment=data.get("environment", ""),
            options=data.get("options", ()),
            # Missing risk/reversible in stored data is unknown:
            # maximal risk, not reversible (never fabricated safe).
            risk=data.get("risk", 1.0),
            reversible=data.get("reversible") is True,
            category=data.get("category", ""),
            candidates=data.get("candidates", ()),
            metadata=data.get("metadata"),
        )
