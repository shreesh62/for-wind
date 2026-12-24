"""M25 — PreferenceResolver: the preference resolution pipeline coordinator.

A kernel-attached coordinator that resolves ``DecisionPoint``s by querying
existing Preference Memory via the Retrieval Router, evaluating contextual
confidence + reversibility + freshness, and either applying a preference
autonomously or escalating to the user. Emits ``decision.resolved`` and
``preference.*`` lifecycle events.

Isolation invariant (Axiom 15 / Requirement 9):
- This module MUST NOT import application-specific modules.
- It imports ONLY: ``friday.events.event``, ``friday.memory.interfaces``,
  ``friday.deliberation.decision_point``, ``friday.exc_note`` (redacted
  diagnostics), math, logging, and stdlib.
- Collaborators (preference_memory, retrieval_router, cognitive_state,
  failure_memory) are accessed through the interfaces passed at ``attach`` time.
- Its ONLY persistence side effect is calling
  ``preference_memory.record_preference(...)`` (the existing API).
- Its ONLY bus side effects are emitting ``decision.resolved`` and ``preference.*``
  events via ``kernel.publish_event(make_event(...))``.

Error handling (A2.14.2):
- Every handler catches narrowly, degrades to a no-op, never raises into the bus.
- ``BaseException`` (KeyboardInterrupt/SystemExit) propagates.
"""

from __future__ import annotations

import logging
import math

def _is_finite(value) -> bool:
    """math.isfinite without OverflowError on huge ints."""
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False

import hashlib
import re
import time
from typing import Any, Dict, Optional

from friday.deliberation.decision_point import DecisionPoint
from friday.events.event import make_event
from friday.memory.interfaces import MemoryTier
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


def _strict_number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return None
    return number if _is_finite(number) else None


def _clamp01(value: Any, fallback: float) -> float:
    number = _strict_number(value)
    return max(0.0, min(1.0, number)) if number is not None else fallback


def _threshold(value: Any, fallback: float) -> float:
    number = _strict_number(value)
    return number if number is not None and 0.0 <= number <= 1.0 else fallback


def _clean_text(value: Any, limit: int = 512) -> str:
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        # Redact BEFORE truncating: ids/context/provenance ride in
        # events and stored records, and a truncated-first secret
        # prefix would leak unrecognised.
        result = redact(value[:limit + 1024])[:limit]
    except Exception:  # noqa: BLE001 - withhold on redactor failure
        return "<withheld>"
    if len(value) > limit and result and not result[-1].isspace():
        tail = result.rsplit(None, 1)[-1]
        if any(ch.isdigit() for ch in tail) or \
                any(ch in tail for ch in "-_=/+:@["):
            result = result[:len(result) - len(tail)].rstrip()
    return result


def _clean_decision_id(value: Any) -> str:
    """Identity cleaning for a decision/preference key.

    A key is an opaque identifier, not prose: a bare numeric id
    (``1234567890123``) must round-trip, so the prose redactor
    (which masks long digit runs as card/phone-shaped) must not
    rewrite it into ``[redacted]`` and then reject it as secret
    material. Labelled/token secret shapes are still rejected
    by ``contains_secret_material`` at the call sites.
    """
    if not isinstance(value, str):
        return ""
    return value.strip()[:512]


def _clean_count(value: Any, fallback: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return fallback
    return max(0, min(value, 1000000))


# ---------------------------------------------------------------------------
# C3 — compute_preference_confidence (pure function)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# C4 — contains_secret_material (pure function)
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
            or (_is_secret_key(k) and bool(v))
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


_SECRET_KEY_PARTS = ("password", "passwd", "secret", "token", "api_key",
                     "apikey", "private_key", "credential", "authorization",
                     "cookie", "session_id", "otp", "cvv", "pin", "auth",
                     "bearer", "passphrase", "pwd")


def _is_secret_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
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


def _bounded_json_value(value: Any, depth: int = 0) -> bool:
    """True only for a small JSON-safe preference value.

    An unbounded string/container or a non-JSON object would be
    stored and emitted verbatim (repr leaks, event bloat); such a
    chosen value is refused, never truncated into a different one.
    """
    if depth > 4:
        return False
    if isinstance(value, str):
        return len(value) <= 4096
    if isinstance(value, bool) or value is None:
        return True
    if isinstance(value, (int, float)):
        return _is_finite(value) and abs(value) <= 10 ** 18
    if isinstance(value, dict):
        return len(value) <= 32 and all(
            isinstance(k, str) and len(k) <= 128
            and _bounded_json_value(v, depth + 1)
            for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return len(value) <= 32 and all(
            _bounded_json_value(v, depth + 1) for v in value)
    return False


# Keep backward compat alias used internally
_is_secret_material = contains_secret_material


# ---------------------------------------------------------------------------
# C2 — PreferenceResolver
# ---------------------------------------------------------------------------

class PreferenceResolver:
    """Coordinate the preference resolution pipeline over existing subsystems.

    Resolves ``DecisionPoint``s via contextual preference recall + confidence +
    reversibility gating; emits ``decision.resolved`` + ``preference.*`` lifecycle
    events. Never raises into the bus.
    """

    def __init__(
        self,
        *,
        autonomous_threshold: float = 0.75,
        ask_threshold: float = 0.4,
    ) -> None:
        self._autonomous_threshold = _threshold(autonomous_threshold, 0.75)
        self._ask_threshold = min(
            self._autonomous_threshold, _threshold(ask_threshold, 0.4))
        self._kernel: Any = None
        self._preference_memory: Any = None
        self._retrieval_router: Any = None
        self._cognitive_state: Any = None
        self._failure_memory: Any = None
        self._resolving: bool = False  # re-entry guard
        self.last_error: str = ""
        self._last_tick: int = 0
        self._seen_events: Dict[str, None] = {}

    # ------------------------------------------------------------------ attach

    def attach(
        self,
        kernel: Any,
        *,
        preference_memory: Any = None,
        retrieval_router: Any = None,
        cognitive_state: Any = None,
        failure_memory: Any = None,
    ) -> None:
        """Store collaborator references; subscribe to ``decision.required``.

        No-op if kernel is None. Defensive — never raises into bootstrap.
        """
        if kernel is None:
            return
        self._kernel = kernel
        self._preference_memory = preference_memory
        self._retrieval_router = retrieval_router
        self._cognitive_state = cognitive_state
        self._failure_memory = failure_memory
        try:
            kernel.subscribe("decision.required", self._on_decision_required)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"subscribe failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)

    # ------------------------------------------------------------------ event handler

    def _on_decision_required(self, event: Any) -> None:
        """Handle a decision.required event from the bus. Never raises (A2.14.2)."""
        if self._resolving:
            return  # prevent re-entry from our own emitted events
        event_id = getattr(event, "id", None)
        if isinstance(event_id, str) and event_id:
            key = hashlib.sha256(event_id.encode("utf-8")).hexdigest()
            seen = getattr(self, "_seen_events", None)
            if not isinstance(seen, dict):
                seen = {}
                self._seen_events = seen
            if key in seen:
                return  # duplicate delivery is not a new decision
            seen[key] = None
            while len(seen) > 4096:
                seen.pop(next(iter(seen)))
        try:
            payload = getattr(event, "payload", None)
            if not payload or not isinstance(payload, dict):
                return
            if isinstance(payload.get("decision_id"), str) and len(
                    payload["decision_id"]) > 512:
                return  # overlong key would alias another decision
            decision_id = _clean_decision_id(payload.get("decision_id", ""))
            options = payload.get("options", ())
            if not decision_id or not options:
                return
            dp = DecisionPoint(
                decision_id=decision_id,
                goal_context=payload.get("goal_context", ""),
                environment=payload.get("environment", ""),
                options=options,
                risk=payload.get("risk", 1.0),
                reversible=payload.get("reversible") is True,
                category=payload.get("category", ""),
                candidates=payload.get("candidates", ()),
                metadata=payload.get("metadata"),
            )
            self.resolve_sync(dp)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"decision handler failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
            return

    # ------------------------------------------------------------------ resolution pipeline

    def resolve_sync(self, decision_point: DecisionPoint) -> Dict[str, Any]:
        """Full resolution pipeline (synchronous entry point).

        Stages:
        1. Emit decision.required event.
        2. Query preference memory via retrieval router.
        3. Evaluate candidates: context match × confidence × freshness.
        4. Check failure memory.
        5. Gate: reversibility + confidence + risk → apply / infer / ask.
        6. Consult cognitive_state.should_interrupt if asking.
        7. Emit decision.resolved event.
        8. Return resolution dict.
        """
        dp = decision_point
        previous = self._resolving
        self._resolving = True
        try:
            return self._resolve_inner(dp)
        finally:
            self._resolving = previous

    def _resolve_inner(self, dp: DecisionPoint) -> Dict[str, Any]:
        """Inner resolution logic (separated for re-entry guard)."""

        # Re-validate the (mutable/fake) decision point: options must
        # be a real tuple/list of strings, never a bare string whose
        # substring test would pass for a non-option value.
        raw_options = getattr(dp, "options", ())
        options_ok = isinstance(raw_options, (list, tuple)) and bool(
            raw_options) and len(raw_options) <= 128 and all(
            isinstance(o, str) and o for o in raw_options)
        # 1. Emit decision.required event.
        self._emit("decision.required", {
            "decision_id": _clean_text(getattr(dp, "decision_id", "")),
            "goal_context": _clean_text(getattr(dp, "goal_context", "")),
            "environment": _clean_text(getattr(dp, "environment", ""), 256),
            "options": list(raw_options)[:128] if options_ok else [],
            "risk": _clamp01(getattr(dp, "risk", None), 1.0),
            "reversible": getattr(dp, "reversible", None) is True,
            "category": _clean_text(getattr(dp, "category", ""), 256),
        })

        # 2. Query: retrieve candidate preferences from memory via router.
        candidates = self._query_preferences(dp)

        # 3. Evaluate: score candidates by context similarity + confidence + freshness.
        best_candidate, best_confidence = self._evaluate_candidates(dp, candidates)

        # 4. Check failure memory for past failures (penalty).
        if self._failure_memory is not None and best_confidence > 0:
            try:
                failed = self._failure_memory.has_failed_before(dp.decision_id)
                if failed is True:
                    best_confidence = max(0.0, best_confidence * 0.5)
                elif failed is not False:
                    # Unknown failure history is not a clean one.
                    best_confidence = max(0.0, best_confidence * 0.5)
                    self.last_error = "failure memory returned unknown result"
                    logger.warning("preference_resolver %s", self.last_error)
            except Exception as exc:  # noqa: BLE001
                # Unknown failure history is not a clean one:
                # apply the same penalty as a known failure so
                # autonomous apply never rides on a broken check.
                best_confidence = max(0.0, best_confidence * 0.5)
                self.last_error = (f"failure memory check failed: "
                                   f"{exc_note(exc)}")
                logger.warning("preference_resolver %s",
                               self.last_error)

        # 5. Gate: decide whether to apply, infer, or ask. A chosen
        # value that is not one of the offered options (or is secret
        # material) can never be applied autonomously.
        gate = self._gate_decision(dp, best_confidence)
        if not options_ok:
            gate = "ask"
            best_confidence = 0.0
        if gate in ("apply", "infer") and (
                best_candidate is None
                or best_candidate.get("value") not in list(raw_options)[:128]
                or contains_secret_material(best_candidate.get("value"))):
            gate = "ask"
            best_confidence = 0.0

        # 6. Build result based on gate.
        if gate == "apply" and best_candidate is not None:
            chosen = best_candidate.get("value", "")
            self._try_apply_preference(
                dp.decision_id, chosen,
                reuse_count=_clean_count(best_candidate.get("reuse_count", 0)),
                confidence=best_confidence,
            )
            result = self._make_result(
                dp, chosen, best_confidence, source="memory", autonomous=True,
                explanation=self._build_explanation(best_candidate, gate),
            )
        elif gate == "infer" and best_candidate is not None:
            chosen = best_candidate.get("value", "")
            result = self._make_result(
                dp, chosen, best_confidence * 0.8, source="inferred", autonomous=True,
                explanation=self._build_explanation(best_candidate, gate),
            )
        else:
            # "ask" path — check should_interrupt for deferral.
            deferred = False
            if gate == "ask" and self._cognitive_state is not None:
                try:
                    if self._cognitive_state.should_interrupt(dp.risk) is False:
                        deferred = True
                except Exception as exc:  # noqa: BLE001
                    # Degrade to always-ask (fail-closed), recorded.
                    self.last_error = (
                        f"should_interrupt failed: "
                        f"{exc_note(exc)}")
                    logger.warning("preference_resolver %s",
                                   self.last_error)
            result = self._make_result(
                dp, "", 0.0, source="user_required", autonomous=False,
                needs_user_input=True,
                explanation="Insufficient confidence or high risk; user input required.",
            )
            if deferred:
                result["deferred"] = True

        # 7. Emit decision.resolved event.
        self._emit("decision.resolved", result)

        # 8. Return result.
        return result

    # ------------------------------------------------------------------ query

    def _query_preferences(self, dp: DecisionPoint) -> list:
        """Query the retrieval router (or preference memory directly) for candidates."""
        if self._retrieval_router is not None:
            try:
                items = self._retrieval_router.route(
                    dp.decision_id,
                    tiers={MemoryTier.PREFERENCE},
                    top_k=5,
                )
                return list(items)[:100] if isinstance(
                    items, (list, tuple)) else []
            except Exception as exc:  # noqa: BLE001
                self.last_error = (f"preference router failed: "
                                   f"{exc_note(exc)}")
                logger.warning("preference_resolver %s",
                               self.last_error)
        # Fallback: query preference memory directly if available.
        if self._preference_memory is not None:
            try:
                items = self._preference_memory.retrieve(dp.decision_id, top_k=5)
                return list(items)[:100] if isinstance(
                    items, (list, tuple)) else []
            except Exception as exc:  # noqa: BLE001
                # No candidates here means unknown, not none
                # stored; gate falls to ask, and last_error
                # carries the distinction.
                self.last_error = (f"preference memory query "
                                   f"failed: {exc_note(exc)}")
                logger.warning("preference_resolver %s",
                               self.last_error)
        return []

    # ------------------------------------------------------------------ evaluate

    def _evaluate_candidates(
        self, dp: DecisionPoint, candidates: list
    ) -> tuple:
        """Score candidates by context similarity × confidence × freshness.

        Returns (best_candidate_metadata_dict | None, best_confidence).
        """
        if not candidates:
            return None, 0.0

        best: Optional[Dict[str, Any]] = None
        best_score = -1.0
        _scored = []

        now = time.time()
        for item in list(candidates)[:100]:
            meta = getattr(item, "metadata", None)
            if not isinstance(meta, dict):
                continue
            # A candidate explicitly marked failed/superseded/
            # contradicted/expired (or carrying an error) is not
            # evidence for autonomous apply, however confident.
            # Compound/punctuated forms ("failed.",
            # "partial_failure") and false-form flags beside a
            # confident value are the same explicit failure.
            _status = meta.get("status")
            _norm = re.sub(r"[^a-z]+", "_",
                           _status.strip().lower()).strip("_") \
                if isinstance(_status, str) else ""
            _false_form = lambda v: v is False or (
                isinstance(v, str)
                and v.strip().lower().strip(".!")
                in ("false", "no", "0", "failed", "error")) or (
                isinstance(v, (int, float))
                and not isinstance(v, bool) and v == 0)
            if any(tok in ("failed", "failure", "error",
                           "superseded", "contradicted", "expired",
                           "rejected", "unknown", "partial",
                           "blocked", "incomplete")
                   for tok in _norm.split("_")) \
                    or _false_form(meta.get("ok")) \
                    or _false_form(meta.get("verified")) \
                    or _false_form(meta.get("success")) \
                    or meta.get("superseded") not in (None, False) \
                    or meta.get("contradicted") not in (None, False) \
                    or meta.get("truncated") not in (None, False) \
                    or meta.get("partial") not in (None, False) \
                    or (isinstance(meta.get("error"), str)
                        and meta["error"].strip()) \
                    or (isinstance(meta.get("errors"),
                                   (list, tuple, dict, set))
                        and bool(meta["errors"])) \
                    or (isinstance(meta.get("error_code"),
                                   (int, float))
                        and not isinstance(meta.get("error_code"), bool)
                        and meta["error_code"] != 0):
                continue
            # (meta["key"] is store-encoded, so it cannot be compared
            # to the raw decision_id here. Option/secret validation of
            # the chosen value happens at the gate in _resolve_inner.)
            # Corrupt metadata must neither crash resolution nor
            # score as perfect: float("nan")/inf confidence
            # previously clamped to 1.0 (autonomous apply), and
            # a non-numeric value raised out of the resolver.
            raw_conf = _strict_number(meta.get("confidence"))
            confidence = raw_conf if raw_conf is not None \
                and 0.0 <= raw_conf <= 1.0 else 0.0
            # Freshness decay: reduce score for very old preferences.
            raw_ts = meta.get("last_verified")
            if _strict_number(raw_ts) is None:
                raw_ts = getattr(item, "timestamp", None)
            ts = _strict_number(raw_ts)
            if ts is None or ts <= 0 or ts > now + 300.0:
                # Missing/future verification time is unknown age,
                # never perfectly fresh.
                age_days = 30.0
            else:
                age_days = max(0.0, (now - ts) / 86400.0)
            freshness = 1.0 / (1.0 + age_days / 30.0)
            # Context match: heuristic based on scope overlap.
            context_match = self._context_match_score(dp, meta)
            score = confidence * freshness * context_match
            if _is_finite(score):
                _scored.append((score, meta.get("value")))
            if _is_finite(score) and score > best_score:
                best_score = score
                best = dict(meta)

        if best is not None and best_score > 0:
            # Contradictory preferences at near-equal strength
            # are ambiguity, not a winner: resolving autonomously
            # would pick by retrieval order/timestamp noise.
            _rivals = [s for s, v in _scored
                       if v != best.get("value")
                       and s >= best_score - 0.05]
            if _rivals:
                return None, 0.0
        final_confidence = (min(1.0, max(0.0, best_score))
                            if best and _is_finite(best_score)
                            else 0.0)
        return best, final_confidence

    def _context_match_score(self, dp: DecisionPoint, meta: Dict[str, Any]) -> float:
        """Simple context similarity between DecisionPoint and a stored preference.

        Returns a value in [0.1, 1.0] — never zero (so a generalized preference
        still contributes).
        """
        scope = _clean_text(meta.get("context_scope", ""), 1024)
        if not scope:
            return 0.5  # generalized (no scope) → moderate match

        score = 0.1
        clauses = re.split(r"[,;]|\bbut\b|\bexcept\b", scope.lower())
        for field in ("goal_context", "environment", "category"):
            value = _clean_text(getattr(dp, field, ""), 512)
            if not value:
                continue
            needle = value.lower()
            # "never for work, only personal" must not match the
            # work context it explicitly excludes; matching is at
            # a word boundary ("work" is not in "network"), and
            # trailing exclusions ("work is excluded") count too.
            _needle_re = re.compile(
                r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])")
            if any(_needle_re.search(clause) and not re.search(
                    r"\b(?:not|never|no|without|except|exclude|"
                    r"excluded|excluding|avoid|forbidden|prohibited)\b",
                    clause)
                   for clause in clauses):
                score += 0.3
        return min(1.0, score)

    # ------------------------------------------------------------------ gating (C5)

    def _gate_decision(self, dp: DecisionPoint, confidence: float) -> str:
        """Reversibility gating: determine whether to apply, infer, or ask.

        - Reversible + high confidence + low risk → "apply"
        - Irreversible / high risk / low confidence → "ask"
        - Middle ground → "infer"
        """
        autonomous = _threshold(self._autonomous_threshold, 0.75)
        ask = min(autonomous, _threshold(self._ask_threshold, 0.4))
        raw_conf = _strict_number(confidence)
        conf = raw_conf if raw_conf is not None \
            and 0.0 <= raw_conf <= 1.0 else 0.0
        raw_risk = _strict_number(getattr(dp, "risk", None))
        risk = raw_risk if raw_risk is not None \
            and 0.0 <= raw_risk <= 1.0 else 1.0
        if conf <= 0.0:
            return "ask"
        if getattr(dp, "reversible", None) is True \
                and conf >= autonomous and risk < 0.3:
            return "apply"
        if getattr(dp, "reversible", None) is not True \
                or risk >= 0.7 or conf < ask:
            return "ask"
        return "infer"

    # ------------------------------------------------------------------ lifecycle

    def learn_preference(
        self,
        decision_id: str,
        chosen: Any,
        *,
        context_scope: str = "",
        preference_class: str = "contextual",
        provenance: str = "explicit",
    ) -> None:
        """Learn a new preference: store + emit ``preference.learned``.

        Rejects secret material (hard boundary — logs warning, does not store).
        """
        if isinstance(decision_id, str) and len(decision_id) > 512:
            self.last_error = "preference key overlong: rejected"
            return
        decision_id = _clean_decision_id(decision_id)
        context_scope = _clean_text(context_scope, 1024)
        preference_class = _clean_text(preference_class, 128) or "contextual"
        provenance = provenance if provenance in (
            "explicit", "repeated", "inferred") else "inferred"
        if not decision_id or contains_secret_material(decision_id) \
                or contains_secret_material(chosen) \
                or not _bounded_json_value(chosen) \
                or contains_secret_material(context_scope) \
                or contains_secret_material(preference_class):
            logger.warning(
                "preference_resolver: rejecting learn_preference — "
                "missing id or secret material")
            self.last_error = "learn_preference rejected: secret or missing id"
            return
        if self._preference_memory is None:
            return
        try:
            self._preference_memory.record_preference(
                key=decision_id,
                value=chosen,
                description=context_scope,
                context_scope=context_scope,
                preference_class=preference_class,
                confidence=0.9 if provenance == "explicit" else 0.5,
                provenance=provenance,
            )
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"learn_preference store failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
            return  # never emit learned for an unstored preference
        self._emit("preference.learned", {
            "key": decision_id,
            "value": chosen,
            "context_scope": context_scope,
            "preference_class": preference_class,
            "confidence": 0.9 if provenance == "explicit" else 0.5,
            "provenance": provenance,
        })

    def apply_preference(
        self,
        decision_id: str,
        chosen: Any,
        *,
        reuse_count: int = 0,
        confidence: float = 0.5,
    ) -> None:
        """Reapply a stored preference: increment reuse_count, emit ``preference.applied``."""
        self._try_apply_preference(decision_id, chosen, reuse_count=reuse_count, confidence=confidence)

    def _try_apply_preference(
        self,
        decision_id: str,
        chosen: Any,
        *,
        reuse_count: int = 0,
        confidence: float = 0.5,
    ) -> None:
        """Internal: re-store with incremented reuse_count; emit ``preference.applied``."""
        if isinstance(decision_id, str) and len(decision_id) > 512:
            self.last_error = "preference key overlong: rejected"
            return
        decision_id = _clean_decision_id(decision_id)
        if not decision_id or contains_secret_material(decision_id) \
                or contains_secret_material(chosen) \
                or not _bounded_json_value(chosen):
            self.last_error = "apply_preference rejected: secret or missing id"
            logger.warning("preference_resolver %s", self.last_error)
            return
        if self._preference_memory is None:
            return
        confidence = _clamp01(confidence, 0.0)
        existing = None
        try:
            existing = self._preference_memory.get(decision_id)
        except Exception as exc:  # noqa: BLE001
            # Unknown existing state: overwriting would destroy its
            # corrections/context/provenance. Fail closed, no store.
            self.last_error = (f"preference get failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
            return
        # Reuse history comes from the stored record, never a
        # caller-claimed count that fabricates familiarity.
        new_reuse = (_clean_count(getattr(existing, "reuse_count", 0)) + 1
                     if existing else 1)
        try:
            self._preference_memory.record_preference(
                key=decision_id,
                value=chosen,
                description=f"Reapplied (reuse_count={new_reuse})",
                context_scope=_clean_text(
                    getattr(existing, "context_scope", ""), 1024)
                if existing else "",
                preference_class=_clean_text(
                    getattr(existing, "preference_class", ""), 128)
                or "contextual" if existing else "contextual",
                confidence=confidence,
                provenance=_clean_text(
                    getattr(existing, "provenance", ""), 128)
                if existing else "",
                reuse_count=new_reuse,
                corrections=_clean_count(
                    getattr(existing, "corrections", 0)) if existing else 0,
            )
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"apply_preference store failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
            return
        self._emit("preference.applied", {
            "key": decision_id,
            "value": chosen,
            "decision_id": decision_id,
            "reuse_count": new_reuse,
            "confidence": confidence,
        })

    def correct_preference(
        self,
        decision_id: str,
        old_value: Any,
        new_value: Any,
        *,
        context_scope: str = "",
    ) -> None:
        """Correct a preference: refine scope, increment corrections, emit ``preference.corrected``."""
        if isinstance(decision_id, str) and len(decision_id) > 512:
            self.last_error = "preference key overlong: rejected"
            return
        decision_id = _clean_decision_id(decision_id)
        context_scope = _clean_text(context_scope, 1024)
        if not decision_id or contains_secret_material(decision_id) \
                or contains_secret_material(new_value) \
                or not _bounded_json_value(new_value) \
                or contains_secret_material(context_scope):
            logger.warning(
                "preference_resolver: rejecting correct_preference — "
                "missing id or secret material")
            self.last_error = "correct_preference rejected: secret or missing id"
            return
        if self._preference_memory is None:
            return
        existing = None
        try:
            existing = self._preference_memory.get(decision_id)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"preference get failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
            return  # unknown existing state: do not overwrite
        corrections = (_clean_count(getattr(existing, "corrections", 0)) + 1) \
            if existing else 1
        safe_old = "<redacted>" if contains_secret_material(old_value) \
            or not _bounded_json_value(old_value) else old_value
        try:
            self._preference_memory.record_preference(
                key=decision_id,
                value=new_value,
                description=context_scope or (
                    f"Corrected from {safe_old!r} "
                    f"(corrections={corrections})")[:512],
                context_scope=context_scope or (
                    _clean_text(getattr(existing, "context_scope", ""), 1024)
                    if existing else ""),
                preference_class=(
                    _clean_text(getattr(existing, "preference_class", ""), 128)
                    or "contextual" if existing else "contextual"),
                confidence=_clamp01(
                    getattr(existing, "confidence", None), 0.5)
                if existing else 0.5,
                provenance=_clean_text(
                    getattr(existing, "provenance", ""), 128)
                if existing else "",
                reuse_count=_clean_count(
                    getattr(existing, "reuse_count", 0)) if existing else 0,
                corrections=corrections,
            )
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"correct_preference store failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
            return
        self._emit("preference.corrected", {
            "key": decision_id,
            "old_value": safe_old,
            "new_value": new_value,
            "context_scope": context_scope,
            "corrections": corrections,
        })

    def supersede_preference(
        self,
        old_key: str,
        new_key: str,
        new_value: Any,
    ) -> None:
        """Supersede an old preference with a new one; emit ``preference.superseded``."""
        if (isinstance(old_key, str) and len(old_key) > 512) or (
                isinstance(new_key, str) and len(new_key) > 512):
            self.last_error = "preference key overlong: rejected"
            return
        old_key = _clean_text(old_key)
        new_key = _clean_text(new_key)
        if not old_key or not new_key or old_key == new_key \
                or contains_secret_material(old_key) \
                or contains_secret_material(new_key) \
                or contains_secret_material(new_value) \
                or not _bounded_json_value(new_value):
            logger.warning(
                "preference_resolver: rejecting supersede_preference — "
                "missing key or secret material")
            self.last_error = "supersede_preference rejected: secret or missing key"
            return
        if self._preference_memory is None:
            return
        old_record = None
        try:
            old_record = self._preference_memory.get(old_key)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"preference get failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
            return  # unknown old state: do not supersede blind
        if old_record is not None:
            try:
                self._preference_memory.record_preference(
                    key=old_key,
                    value=old_record.value,
                    description=f"Superseded by {new_key}",
                )
            except Exception as exc:  # noqa: BLE001
                self.last_error = (f"supersede old-record store "
                                   f"failed: {exc_note(exc)}")
                logger.warning("preference_resolver %s",
                               self.last_error)
                return
        try:
            self._preference_memory.record_preference(
                key=new_key,
                value=new_value,
                description=f"Supersedes {old_key}",
            )
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"supersede store failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
            return
        old_value = getattr(old_record, "value", "") if old_record else ""
        if contains_secret_material(old_value) or not _bounded_json_value(
                old_value):
            old_value = "<redacted>"
        self._emit("preference.superseded", {
            "key": old_key,
            "old_value": old_value,
            "new_key": new_key,
            "new_value": new_value,
        })

    # ------------------------------------------------------------------ explainability

    def explain(self, decision_id: str) -> Dict[str, Any]:
        """Return a provenance summary for the given decision_id."""
        if not isinstance(decision_id, str) \
                or len(decision_id) > 512:
            return {}
        # Same identity cleaning as learn/apply/correct: a key
        # stored cleaned ("0 " -> "0") must be found by the
        # same raw id the caller learned it under.
        decision_id = _clean_decision_id(decision_id)
        if not decision_id \
                or contains_secret_material(decision_id):
            return {}
        if self._preference_memory is None:
            return {}
        try:
            record = self._preference_memory.get(decision_id)
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"explain get failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
            return {"source": "unknown",
                    "error": f"{exc_note(exc)}"}
        if record is None:
            return {}
        def _redacted(value, limit):
            return _clean_text(value, limit)
        return {
            "source": _redacted(getattr(record, "provenance", ""), 128)
            or "unknown",
            "when_learned": _strict_number(getattr(record, "timestamp", None)),
            "context": _redacted(getattr(record, "context_scope", ""), 1024),
            "confidence": _clamp01(getattr(record, "confidence", None), 0.0),
            "reuse_count": _clean_count(getattr(record, "reuse_count", 0)),
            "corrections": _clean_count(getattr(record, "corrections", 0)),
            "last_verified": _strict_number(
                getattr(record, "last_verified", None)),
        }

    # ------------------------------------------------------------------ event emission

    def _emit(self, event_type: str, payload: Dict[str, Any]) -> bool:
        """Publish a JSON-safe event through the kernel; return True if published."""
        if self._kernel is None:
            return False
        try:
            event = make_event(
                event_type=event_type,
                source="preference_resolver",
                logical_time=self._next_tick(),
                payload=payload,
            )
            self._kernel.publish_event(event)
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"emit {event_type} failed: "
                               f"{exc_note(exc)}")
            logger.warning("preference_resolver %s", self.last_error)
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

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _make_result(
        dp: DecisionPoint,
        chosen: Any,
        confidence: float,
        *,
        source: str = "",
        autonomous: bool = False,
        needs_user_input: bool = False,
        explanation: str = "",
    ) -> Dict[str, Any]:
        """Build a JSON-safe resolution result dict."""
        return {
            "decision_id": _clean_text(getattr(dp, "decision_id", "")),
            "chosen_option": chosen,
            "confidence": round(_clamp01(confidence, 0.0), 6),
            "source": _clean_text(source, 128),
            "explanation": _clean_text(explanation, 512),
            "autonomous": autonomous is True,
            "needs_user_input": needs_user_input is True,
        }

    @staticmethod
    def _build_explanation(candidate_meta: Optional[Dict[str, Any]], gate: str) -> str:
        """Build a human-readable explanation from candidate metadata."""
        if candidate_meta is None:
            return f"Gate decision: {gate}; no candidate matched."
        conf = _clamp01(candidate_meta.get("confidence"), 0.0)
        reuse = _clean_count(candidate_meta.get("reuse_count", 0))
        prov = _clean_text(candidate_meta.get("provenance", ""), 128) \
            or "unknown"
        return (
            f"Applied preference (confidence={conf}, reuse_count={reuse}, "
            f"provenance={prov}, gate={_clean_text(gate, 32)})."
        )


# ---------------------------------------------------------------------------
# C7 — Wiring helper (module-level)
# ---------------------------------------------------------------------------

def attach_preference_resolver(
    kernel: Any,
    *,
    resolver: Optional["PreferenceResolver"] = None,
    preference_memory: Any = None,
    retrieval_router: Any = None,
    cognitive_state: Any = None,
    failure_memory: Any = None,
    **kwargs: Any,
) -> PreferenceResolver:
    """Attach a PreferenceResolver to ``kernel`` (reusable wiring helper).

    Mirrors ``attach_skill_pipeline``: constructs or reuses a resolver, attaches it,
    and returns it. Inert without a kernel (returns the given/fresh resolver without
    attaching).
    """
    res = resolver if resolver is not None else _make_resolver(kwargs)
    if kernel is None:
        return res
    try:
        res.attach(
            kernel,
            preference_memory=preference_memory,
            retrieval_router=retrieval_router,
            cognitive_state=cognitive_state,
            failure_memory=failure_memory,
        )
    except Exception as exc:  # noqa: BLE001
        res.last_error = (f"attach failed: {exc_note(exc)}")
        logger.warning("preference_resolver %s", res.last_error)
    return res


def _make_resolver(kwargs: Dict[str, Any]) -> PreferenceResolver:
    """Construct a resolver forwarding only the kwargs it accepts."""
    try:
        import inspect
        accepted = set(inspect.signature(PreferenceResolver.__init__).parameters) - {"self"}
        accepted_kwargs = {k: v for k, v in kwargs.items() if k in accepted}
        return PreferenceResolver(**accepted_kwargs)
    except Exception as exc:  # noqa: BLE001
        # Requested thresholds were NOT applied; say so on the
        # returned resolver instead of silently using defaults.
        res = PreferenceResolver()
        res.last_error = (f"resolver construction failed, "
                          f"defaults used: {exc_note(exc)}")
        logger.warning("preference_resolver %s", res.last_error)
        return res
