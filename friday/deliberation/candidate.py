"""Ch 10 — CandidateAction: an option under consideration, with its
predicted outcome. Axiom: every significant action has a predicted outcome
before it is taken.
"""

from __future__ import annotations

import math

def _is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False

import hashlib
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from friday.deliberation.recovery_contract import RecoveryContract


def _finite(value: Any, fallback: float, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return fallback
    return max(low, min(high, number)) if _is_finite(number) else fallback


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


def _clean_beliefs(value: Any) -> tuple:
    if isinstance(value, str):
        return (_clean_text(value),) if value else ()
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(_clean_text(v) for v in value[:512]
                 if isinstance(v, str))


_SECRET_KEY_PARTS = ("password", "passwd", "secret", "token", "api_key",
                     "apikey", "private_key", "credential", "authorization",
                     "cookie", "session_id", "otp", "cvv", "pin", "auth",
                     "bearer", "passphrase", "pwd")


def _is_secret_key(key: Any) -> bool:
    if not isinstance(key, str):
        return True
    # Normalise camelCase / separators so authToken,
    # my_password_value and clientSecretValue cannot slip a
    # plain secret past the credential-key redaction.
    import re as _re
    spaced = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key.strip())
    norm = _re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")
    compact = norm.replace("_", "")
    strong = ("password", "passwd", "secret", "token", "apikey",
              "privatekey", "credential", "authorization", "cookie",
              "sessionid", "otp", "cvv", "passphrase", "bearer",
              "signingkey", "encryptionkey", "accesskey", "sshkey")
    if any(part in compact for part in strong):
        return True
    return any(part == norm or norm.endswith("_" + part)
               or norm.startswith(part + "_") for part in _SECRET_KEY_PARTS)


def _clean_param(value: Any, depth: int = 0) -> Any:
    """Bounded JSON-safe param value; secret-key values never stored raw.

    Params ride in reprs/logs/events, so a plain value under a
    credential-named key is redacted even when it matches no known
    token shape, and nested containers are bounded by depth/size.
    """
    if depth > 4:
        return "<truncated>"
    if isinstance(value, str):
        try:
            from friday.secrets_text import redact
            return redact(value)[:512]
        except Exception:  # noqa: BLE001
            return "[withheld]"
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value if _is_finite(value) \
            and abs(value) <= 10 ** 18 else None
    if isinstance(value, dict):
        out = {}
        for k, v in list(value.items())[:32]:
            if not isinstance(k, str):
                continue
            clean_key = _clean_text(k, 128)
            # Keys colliding after cleaning are ambiguous identity:
            # the later value must not silently overwrite the first.
            if clean_key not in out:
                out[clean_key] = ("[redacted]" if _is_secret_key(k)
                                  else _clean_param(v, depth + 1))
        return out
    if isinstance(value, (list, tuple)):
        return [_clean_param(v, depth + 1) for v in list(value)[:32]]
    return f"<{type(value).__name__} omitted>"


@dataclass(frozen=True)
class PredictedOutcome:
    """What the operator expects the world to look like after the action."""

    expected_beliefs: tuple  # descriptions expected to become true
    confidence: float  # 0..1 — how likely the prediction is
    reversible: bool = True

    def __post_init__(self) -> None:
        raw = self.expected_beliefs
        # Truncating/dropping expected beliefs could fabricate a
        # perfect prediction against the surviving subset: a lossy
        # belief list is unknown confidence, never reversible.
        lossy = (not isinstance(raw, (str, list, tuple))) or (
            isinstance(raw, str) and len(raw) > 512) or (
            isinstance(raw, (list, tuple)) and (
                len(raw) > 512
                or any(not isinstance(v, str) or len(v) > 512
                       for v in raw[:512])))
        object.__setattr__(
            self, "expected_beliefs", _clean_beliefs(raw))
        # Bool/str/NaN confidence is unknown (0), never perfect (1).
        object.__setattr__(
            self, "confidence",
            0.0 if lossy else _finite(self.confidence, 0.0, 0.0, 1.0))
        object.__setattr__(self, "reversible",
                           self.reversible is True and not lossy)


@dataclass(frozen=True)
class CandidateAction:
    """One option for advancing a goal."""

    description: str
    capability: str  # abstract capability name, never app-specific
    prediction: PredictedOutcome
    goal_id: str
    params: Dict[str, Any] = field(default_factory=dict)
    expected_value: float = 1.0  # progress toward goal if prediction holds
    cost: float = 0.1  # time/resource estimate, same scale as value
    risk: float = 0.0  # 0..1 chance of harmful side effects
    # M16 — expanded-utility term inputs (evidence/estimates, never
    # self-asserted competence). All defaulted so construction + build(...)
    # are unaffected (Requirements 1.4, 2.4).
    information_gain: float = 0.0  # positive: knowledge the action yields
    future_optionality: float = 0.0  # positive: options it keeps open
    time_cost: float = 0.0  # negative: wall-clock estimate
    resource_cost: float = 0.0  # negative: resource estimate
    attention_cost: float = 0.0  # negative: attention/interruption estimate
    opportunity_cost: float = 0.0  # negative: value of the road not taken
    touches_protected: bool = False  # Ch 35 permission-boundary signal
    recovery_contract: Optional[RecoveryContract] = None  # walk-back plan
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self) -> None:
        object.__setattr__(self, "description", _clean_text(self.description))
        object.__setattr__(self, "capability", _clean_text(self.capability, 256))
        object.__setattr__(self, "goal_id", _safe_id(self.goal_id))
        if not isinstance(self.prediction, PredictedOutcome):
            object.__setattr__(self, "prediction", PredictedOutcome(
                expected_beliefs=(), confidence=0.0, reversible=False))
        params = self.params if isinstance(self.params, dict) else {}
        _params = {}
        for k, v in list(params.items())[:128]:
            if isinstance(k, str):
                clean_key = _clean_text(k, 128)
                if clean_key not in _params:
                    _params[clean_key] = ("[redacted]"
                                          if _is_secret_key(k)
                                          else _clean_param(v))
        object.__setattr__(self, "params", _params)
        # Gains invalid -> 0; risk invalid -> 1; costs cannot be negative
        # (a negative cost is a fabricated bonus). Magnitudes are bounded
        # so no single term dominates utility by construction.
        object.__setattr__(self, "expected_value",
                           _finite(self.expected_value, 0.0, -10.0, 10.0))
        cost = _finite(self.cost, 1.0, -1.0, 10.0)
        object.__setattr__(self, "cost", cost if cost >= 0 else 1.0)
        risk = _finite(self.risk, 1.0, -1.0, 1.0)
        object.__setattr__(self, "risk", risk if risk >= 0 else 1.0)
        for name in ("information_gain", "future_optionality"):
            object.__setattr__(self, name,
                               _finite(getattr(self, name), 0.0, 0.0, 10.0))
        for name in ("time_cost", "resource_cost", "attention_cost",
                     "opportunity_cost"):
            value = _finite(getattr(self, name), 1.0, -1.0, 10.0)
            object.__setattr__(self, name, value if value >= 0 else 1.0)
        object.__setattr__(self, "touches_protected",
                           self.touches_protected is True)
        if not isinstance(self.recovery_contract, RecoveryContract):
            object.__setattr__(self, "recovery_contract", None)
        if not isinstance(self.id, str) or not self.id.strip():
            object.__setattr__(self, "id", str(uuid.uuid4()))
        else:
            object.__setattr__(self, "id", _safe_id(self.id))

    @property
    def has_undo_path(self) -> bool:
        """A candidate has a declared undo path only when its prediction is
        reversible AND its recovery contract provides one; a missing contract
        means no declared undo path (conservative default — Requirement 1.3).
        """
        prediction = getattr(self, "prediction", None)
        return getattr(prediction, "reversible", None) is True and (
            self.recovery_contract.has_undo_path is True
            if isinstance(self.recovery_contract, RecoveryContract)
            else False
        )

    @staticmethod
    def build(
        description: str,
        capability: str,
        goal_id: str,
        expected_beliefs: List[str],
        confidence: float = 0.5,
        **kwargs: Any,
    ) -> "CandidateAction":
        return CandidateAction(
            description=description,
            capability=capability,
            goal_id=goal_id,
            # Pass raw beliefs: PredictedOutcome's lossy check must
            # see truncation, not a pre-cleaned subset.
            prediction=PredictedOutcome(
                expected_beliefs=expected_beliefs,
                confidence=confidence
            ),
            **kwargs,
        )
