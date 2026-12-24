"""Routing policy: smart, fast, never slower than a human.

Decision order, all local arithmetic, no LLM call to choose an
LLM, target <5ms:

1. Fast path / routine bypass: deterministic GUI steps and known
   routines need no model at all. Most commands end here.
2. Privacy gate: secret -> local only; personal -> local or
   Cloudflare-class no-train (NVIDIA/Gemini public-only unless the
   profile toggle explicitly allows them); public -> any.
3. Capability filter: role, modality, context fit, tools.
4. Quota/health filter: key saved, breaker closed, quota headroom
   including role reserves, lifecycle state not retired.
5. Score: quality prior - latency penalty - quota scarcity -
   failure rate; tie-break lower latency. Pins win while alive.

Execution streams under a per-role deadline; a deadline miss or
failure falls back exactly once to the next candidate, then
reports honestly. Hedging is never used for personal data or
scarce quota (and is off by default entirely in this slice).
GUI-first human operation is unchanged: this router only chooses
the thinking model; Gmail is still opened in Chrome, there are
no service connectors here.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from friday.profile.fastpath import FastPathRouter
from friday.router.adapter import ChatResult
from friday.router.lifecycle import Lifecycle, classify_error
from friday.router.providers import (ModelSpec, ProviderRegistry,
                                     ProviderSpec, Role, ROLE_BUDGETS,
                                     Sensitivity, parse_bool)
from friday.router.quota import HealthStore, QuotaLedger
from friday.router.vault import KeyVault



def _canon(value) -> str:
    """Canonical verdict/key spelling: fullwidth, zero-width,
    camelCase and separator variants are one identity."""
    if not isinstance(value, str):
        return ""
    import re as _re
    import unicodedata as _ud
    text = "".join(ch for ch in _ud.normalize("NFKC", value)
                   if _ud.category(ch) != "Cf")
    text = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return _re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _claim_ok(value) -> bool:
    return value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value == 1) or _canon(value) in (
                                 "true", "yes", "on", "1", "ok",
                                 "success", "done", "verified",
                                 "completed", "passed", "finished",
                                 "complete")


def _flag_set(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, int) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return _canon(value) not in (
            "", "false", "no", "off", "0", "none", "error_free",
            "no_error", "not_failed", "failure_free")
    return True


_FAILURE_STATUSES = frozenset({
    "failed", "failure", "error", "denied", "killed",
    "cancelled", "canceled", "partial", "incomplete", "unknown",
    "timeout", "timed_out", "refused", "landed_unknown",
    "needs_approval", "queued", "blocked", "paused",
    "human_lane", "waiting", "not_completed", "not_done",
    "pending", "running", "skipped", "unverified",
    "not_started", "in_progress", "needs_choice", "incomplete",
    "needs_choice", "awaiting_approval", "approval_needed"})


def _record_failure(record) -> bool:
    """Explicit failure evidence in a verdict record, under any
    canonical key/status spelling. Benign error_free/error_code=0
    and author/verification_status fields stay clean."""
    if not isinstance(record, dict):
        return True
    for key, value in list(record.items())[:256]:
        name = _canon(key)
        if name in ("error", "errors", "failed", "is_failed", "has_failed",
                    "truncated", "is_truncated", "landed_unknown",
                    "needs_approval", "refusal", "refused",
                    "blocked", "cancelled", "canceled"):
            if _flag_set(value):
                return True
        elif name in ("error_code", "status_code", "http_status",
                      "code"):
            if isinstance(value, bool) or value is None:
                if value is not None:
                    return True
            elif isinstance(value, (int, float)):
                if value not in (0, 200, 201, 202, 204) and not (
                        name == "code" and value == 0):
                    # error_code=0 is benign; a bare code is only
                    # failure evidence when it is an HTTP error.
                    if name != "code" or value >= 400:
                        return True
            elif _canon(value) not in ("", "0", "ok", "success",
                                       "none", "error_free"):
                return True
        elif name == "status":
            if value is not None and not isinstance(value, str):
                if isinstance(value, (int, float)) and not isinstance(
                        value, bool):
                    if value >= 400:
                        return True
                else:
                    return True
            elif _canon(value) in _FAILURE_STATUSES:
                return True
        elif name in ("ok", "success", "done", "verified",
                      "completed", "passed", "finished",
                      "complete", "is_done", "is_complete",
                      "is_success", "succeeded"):
            if not _claim_ok(value):
                return True
        elif name in ("finish_reason", "finishreason"):
            if _canon(value) in ("length", "content_filter",
                                 "error", "max_tokens", "refusal",
                                 "incomplete", "failed"):
                return True
    return False

def _redacted(value: Any, cap: int) -> str:
    """Redact a wider window than shown, then truncate: a
    secret split by the display cap must not leak its head."""
    if not isinstance(value, str):
        return ""
    from friday.secrets_text import redact as _redact
    return _redact(value[:20000])[:cap]


@dataclass
class RouteRequest:
    role: Role = Role.EXECUTOR
    sensitivity: Sensitivity = Sensitivity.PERSONAL
    command: str = ""              # for fastpath matching only
    routine: str = ""              # known routine -> bypass
    est_context_tokens: int = 4096
    needs_tools: bool = False
    modalities: Sequence[str] = ("text",)
    hard: bool = False             # explicit hard task: reasoning up
    deadline_s: Optional[float] = None   # override (subtask share)
    isolated: bool = False         # already an isolated subtask
    language: str = ""             # answer language/script, if any
    # Explicit user pin (brain.*_provider / brain.*_model):
    # honoured strictly -- privacy, key, quota, capability and
    # free-model guards still apply, and failure never silently
    # substitutes another provider/model. "" = auto-route.
    # "local" matches any detected local-* provider.
    pinned_provider: str = ""
    pinned_model: str = ""

    def __repr__(self) -> str:
        return (f"RouteRequest(role={self.role!r}, "
                f"sensitivity={self.sensitivity!r}, "
                f"command_len="
                f"{len(self.command) if isinstance(self.command, str) else 0}, "
                f"routine={_redacted(self.routine, 64)!r})")


@dataclass
class Candidate:
    provider: str
    model: str
    score: float
    reasons: List[str] = field(default_factory=list)

    def __repr__(self) -> str:
        return (f"Candidate(provider={_redacted(self.provider, 128)!r}, "
                f"model={_redacted(self.model, 256)!r}, "
                f"score={_finite(self.score, 0.0)!r})")

    def to_dict(self) -> dict:
        score = _finite(self.score, 0.0)
        return {"provider": _redacted(self.provider, 128),
                "model": _redacted(self.model, 256),
                "score": round(max(-1000.0, min(score, 1000.0)), 4),
                "reasons": [_redacted(r, 300)
                            for r in self.reasons[:16]
                            if isinstance(r, str)]
                if isinstance(self.reasons, (list, tuple)) else []}


@dataclass
class RouteDecision:
    bypass: bool = False
    bypass_routine: str = ""
    primary: Optional[Candidate] = None
    fallback: Optional[Candidate] = None
    rejected: List[Dict[str, str]] = field(default_factory=list)
    deadline_s: float = 0.0
    decision_ms: float = 0.0
    explain: str = ""

    @property
    def ok(self) -> bool:
        return (self.bypass is True
                and isinstance(self.bypass_routine, str)
                and self.bypass_routine in KNOWN_ROUTINES) \
            or (isinstance(self.primary, Candidate)
                and isinstance(self.primary.provider, str)
                and bool(self.primary.provider.strip())
                and isinstance(self.primary.model, str)
                and bool(self.primary.model.strip()))

    def __repr__(self) -> str:
        return (f"RouteDecision(ok={self.ok!r}, "
                f"bypass={self.bypass is True!r}, "
                f"primary={self.primary!r}, "
                f"fallback={self.fallback!r})")

    def to_dict(self) -> dict:
        return {"bypass": self.bypass is True
                and isinstance(self.bypass_routine, str)
                and self.bypass_routine in KNOWN_ROUTINES,
                "bypass_routine": _redacted(self.bypass_routine, 64),
                "primary": self.primary.to_dict()
                if isinstance(self.primary, Candidate) else None,
                "fallback": self.fallback.to_dict()
                if isinstance(self.fallback, Candidate) else None,
                "rejected": [
                    {_redacted(k, 64): _redacted(v, 300)
                     for k, v in list(r.items())[:8]
                     if isinstance(k, str) and isinstance(v, str)}
                    for r in self.rejected[:64] if isinstance(r, dict)]
                if isinstance(self.rejected, (list, tuple)) else [],
                "deadline_s": max(0.0, min(_finite(
                    self.deadline_s, 0.0), 600.0)),
                "decision_ms": round(max(0.0, min(_finite(
                    self.decision_ms, 0.0), 3600000.0)), 3),
                "explain": _redacted(self.explain, 2000)}


@dataclass
class ExecuteResult:
    ok: bool
    text: str = ""
    provider: str = ""
    model: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    used_fallback: bool = False
    bypass: bool = False
    detail: str = ""
    verified: bool = False         # figures checked deterministically
    corrected: bool = False        # model figures replaced/leak cut
    decision: Optional[RouteDecision] = None

    def __repr__(self) -> str:
        return (f"ExecuteResult(ok={self.ok is True!r}, "
                f"text_len={len(self.text) if isinstance(self.text, str) else 0}, "
                f"provider={_redacted(self.provider, 128)!r}, "
                f"model={_redacted(self.model, 256)!r}, "
                f"tool_calls="
                f"{len(self.tool_calls) if isinstance(self.tool_calls, (list, tuple)) else 0})")

    def to_dict(self) -> dict:
        from friday.secrets_text import redact_obj as _redact_obj
        try:
            calls = _redact_obj(self.tool_calls[:64]) \
                if isinstance(self.tool_calls, (list, tuple)) else []
        except Exception:
            calls = []
        _dc = _canon(self.detail)
        detail_failure = _dc.startswith((
            "error_", "failed", "failure", "not_completed",
            "incomplete", "unknown", "refused")) and not \
            _dc.startswith(("error_free", "failure_free",
                            "no_error", "not_failed"))
        has_evidence = bool(
            (isinstance(self.text, str) and self.text.strip())
            or calls or self.bypass is True)
        return {"ok": self.ok is True and has_evidence
                and not detail_failure,
                "text": self.text[:1000000]
                if isinstance(self.text, str) else "",
                "provider": _redacted(self.provider, 128),
                "model": _redacted(self.model, 256),
                "tool_calls": calls if isinstance(calls, list) else [],
                "used_fallback": self.used_fallback is True,
                "bypass": self.bypass is True,
                "detail": _redacted(self.detail, 2000),
                "verified": self.verified is True
                and self.corrected is not True,
                "corrected": self.corrected is True,
                "decision": self.decision.to_dict()
                if isinstance(self.decision, RouteDecision) else None}


# Routines the fast path can actually perform. An arbitrary string
# is not a known routine and must never report false success.
KNOWN_ROUTINES = frozenset({
    "open_gmail", "open_maps", "open_youtube", "open_app",
    "web_search", "tell_time", "tell_date", "screenshot",
    "lock_screen"})

_KNOWN_MODALITIES = frozenset({"text", "image", "video", "audio"})
# Seed placeholder ids for local providers: the real model is
# discovered by the presence probe, so these names alone are
# not evidence a local server exists.
_LOCAL_PLACEHOLDER_MODELS = frozenset({"local", "local-embed"})
_MAX_DEADLINE_S = 600.0


def _is_finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _finite(value: Any, default: float) -> float:
    """Finite float or the supplied safe default (bool is not
    a measurement)."""
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _sanitize_request(
        request: RouteRequest) -> Tuple[RouteRequest, str]:
    """Normalise a route request, or explain why it is invalid.

    Callers are internal, but a corrupt estimate must fail
    closed, not slip a gate: NaN est_context makes every
    ``est > context`` comparison False (any prompt "fits" any
    model), a NaN/inf deadline hangs execution forever, a
    bare-string modality char-splits into nonsense, and the
    string ``"false"`` for needs_tools is truthy.  Invalid
    size/modality/role/sensitivity refuses routing outright;
    an invalid deadline falls back to the bounded role budget.
    """
    role = request.role
    if isinstance(role, str):
        try:
            role = Role(_canon(role))
        except ValueError:
            return request, "unknown role"
    if not isinstance(role, Role):
        return request, "unknown role"
    sensitivity = request.sensitivity
    if isinstance(sensitivity, str):
        try:
            sensitivity = Sensitivity(_canon(sensitivity))
        except ValueError:
            return request, "unknown sensitivity"
    if not isinstance(sensitivity, Sensitivity):
        return request, "unknown sensitivity"
    est = request.est_context_tokens
    if isinstance(est, bool):
        return request, "invalid est_context_tokens (bool)"
    if isinstance(est, str) and est.strip().isdigit() \
            and len(est.strip()) <= 10:
        est = int(est.strip())
    if isinstance(est, float) and est.is_integer():
        est = int(est)
    if not isinstance(est, int) or not 0 <= est <= 10 ** 9:
        return request, "invalid est_context_tokens"
    modalities_raw = request.modalities
    if modalities_raw is None:
        modalities_raw = ("text",)
    elif isinstance(modalities_raw, str):
        modalities_raw = (modalities_raw,)
    if not isinstance(modalities_raw, (list, tuple)) or not all(
            isinstance(m, str) for m in modalities_raw):
        return request, "invalid modalities"
    modalities = tuple(dict.fromkeys(
        _canon(m) for m in modalities_raw if m.strip()))
    if not modalities:
        modalities = ("text",)
    if not set(modalities) <= _KNOWN_MODALITIES:
        return request, f"unknown modalities {modalities!r}"
    if isinstance(request.command, str) \
            and len(request.command) > 20000:
        # Fastpath matching on a truncated command could
        # bypass on text the router never saw.
        return request, "command too long"
    deadline = request.deadline_s
    if deadline is None or deadline == 0:
        deadline_s: Optional[float] = None
    else:
        parsed = _finite(deadline, -1.0)
        deadline_s = min(parsed, _MAX_DEADLINE_S) \
            if parsed > 0 else None
    clean = replace(
        request, role=role, sensitivity=sensitivity,
        command=request.command[:20000] if isinstance(
            request.command, str) else "",
        routine=request.routine[:128] if isinstance(
            request.routine, str) else "",
        est_context_tokens=est,
        # Unparseable needs_tools fails capability-closed: a
        # tool-less model must not win by corrupt flag.
        needs_tools=parse_bool(request.needs_tools,
                               default=True,
                               field_name="needs_tools"),
        modalities=modalities,
        hard=parse_bool(request.hard, default=False,
                        field_name="hard"),
        deadline_s=deadline_s,
        isolated=parse_bool(request.isolated, default=False,
                            field_name="isolated"),
        language=request.language.strip().lower()[:32]
        if isinstance(request.language, str) else "",
        pinned_provider=(
            request.pinned_provider.strip().lower()
            if isinstance(request.pinned_provider, str)
            and len(request.pinned_provider.strip()) <= 128
            else "\x00invalid-pin"
            if isinstance(request.pinned_provider, str)
            and request.pinned_provider.strip() else ""),
        pinned_model=(
            request.pinned_model.strip()
            if isinstance(request.pinned_model, str)
            and len(request.pinned_model.strip()) <= 256
            else "\x00invalid-pin"
            if isinstance(request.pinned_model, str)
            and request.pinned_model.strip() else ""))
    return clean, ""


def _model_modalities(model: ModelSpec) -> Tuple[str, ...]:
    raw = model.modalities
    if isinstance(raw, str):
        raw = (raw,)
    try:
        return tuple(str(m).strip().lower() for m in raw)
    except TypeError:
        return ()


def _health_latency(health: Any) -> float:
    """Sort-safe latency: poisoned EWMA demotes, never NaNs
    the ordering."""
    return max(0.0, _finite(
        getattr(health, "latency_ewma_s", None), 1e6))


class ModelRouter:
    def __init__(self, registry: ProviderRegistry, vault: KeyVault,
                 ledger: QuotaLedger, health: HealthStore,
                 lifecycle: Optional[Lifecycle] = None,
                 fastpath: Optional[FastPathRouter] = None,
                 data_roots: Sequence[Any] = ()) -> None:
        self.registry = registry
        self.vault = vault
        self.ledger = ledger
        self.health = health
        self.lifecycle = lifecycle or Lifecycle()
        self.fastpath = fastpath or FastPathRouter()
        # Learned routines register here explicitly; anything else
        # claiming to be a routine is not a bypass.
        self.known_routines = set(KNOWN_ROUTINES)
        self._concurrency: Dict[str, threading.Semaphore] = {}
        self._lock = threading.Lock()
        # Roots a chat data question may resolve data files under
        # (profile dir first; cwd is added by the data adapter).
        from pathlib import Path as _Path
        self.data_roots = [_Path(r) for r in data_roots]

    # -- decision -------------------------------------------------------
    def route(self, request: RouteRequest,
              now: Optional[float] = None) -> RouteDecision:
        started = time.perf_counter()
        if now is None or isinstance(now, bool) \
                or not _is_finite_number(_finite(now, float("nan"))) \
                or _finite(now, -1.0) < 0:
            now = time.time()
        now = float(now)
        request, invalid = _sanitize_request(request)
        if invalid:
            decision = RouteDecision(
                rejected=[{"provider": "*", "model": "*",
                           "reason": f"invalid route request: "
                                     f"{invalid}"}],
                explain=f"no eligible model: invalid route "
                        f"request ({invalid})")
            decision.decision_ms = \
                (time.perf_counter() - started) * 1000
            return decision
        decision = RouteDecision(deadline_s=float(
            request.deadline_s
            or ROLE_BUDGETS[request.role]["deadline_s"]))
        # 1. fastpath / routine bypass: no model at all.
        if request.routine and request.routine in self.known_routines:
            decision.bypass = True
            decision.bypass_routine = request.routine
            decision.explain = (
                f"known routine {request.routine!r}: no model call")
            decision.decision_ms = (time.perf_counter() - started) * 1000
            return decision
        if request.routine:
            decision.rejected.append({
                "provider": "*", "model": "*",
                "reason": f"unknown routine {request.routine!r}: "
                          "not a bypass, routing to a model"})
        if request.command:
            fast = self.fastpath.route(request.command[:20000])
            routine = getattr(fast, "routine", None)
            if getattr(fast, "handled", None) is True \
                    and isinstance(routine, str) \
                    and routine.strip() \
                    and len(routine.strip()) <= 128 \
                    and all(ch.isalnum() or ch in "_-."
                            for ch in routine.strip()):
                # A corrupt/secret-bearing routine name is
                # not a bypass and must not echo into explain.
                decision.bypass = True
                decision.bypass_routine = routine.strip()
                decision.explain = (
                    f"fast path {routine.strip()!r}: "
                    "deterministic GUI routine, no model call")
                decision.decision_ms = \
                    (time.perf_counter() - started) * 1000
                return decision

        pins = self._pins(request.role)
        pin_provider = (request.pinned_provider or "").strip().lower()
        pin_model = (request.pinned_model or "").strip()

        def _provider_matches(spec_id: str) -> bool:
            return (not pin_provider or spec_id == pin_provider
                    or (pin_provider == "local"
                        and spec_id.startswith("local-")))

        if pin_provider == "groq" or \
                pin_provider.startswith("groq/"):
            decision.rejected.append({
                "provider": pin_provider, "model": pin_model or "*",
                "reason": "pinned provider refused: groq is not "
                          "a supported provider (free NVIDIA / "
                          "OpenRouter :free / local only)"})
            decision.explain = self._explain(request, decision)
            decision.decision_ms = \
                (time.perf_counter() - started) * 1000
            return decision
        if pin_provider and not any(
                _provider_matches(spec.id)
                for spec in self.registry.all()):
            decision.rejected.append({
                "provider": pin_provider, "model": pin_model or "*",
                "reason": f"pinned provider {pin_provider!r} is "
                          "not a configured provider; not "
                          "substituting another provider"})
            decision.explain = self._explain(request, decision)
            decision.decision_ms = \
                (time.perf_counter() - started) * 1000
            return decision
        candidates: List[Candidate] = []
        pin_model_found = bool(pin_model) and any(
            spec.model(pin_model) is not None
            for spec in self.registry.all()
            if _provider_matches(spec.id))
        for spec in self.registry.all():
            if not _provider_matches(spec.id):
                continue
            # 1b. endpoint config gate: an unresolved URL
            # template (Cloudflare key without a valid
            # account id, or any provider template) is
            # saved-but-not-ready, never a candidate -- and
            # the rejection names the typed reason instead of
            # masquerading as a privacy/no-key refusal.
            _config_check = getattr(
                self.registry, "config_error", None)
            if callable(_config_check):
                try:
                    _config_error = _config_check(spec.id)
                except Exception as exc:
                    # Unknown config is not ready config.
                    decision.rejected.append({
                        "provider": spec.id, "model": "*",
                        "reason": "config: config_check_failed: "
                                  "configuration could not be "
                                  f"verified ({type(exc).__name__})"})
                    continue
                if _config_error is not None:
                    decision.rejected.append({
                        "provider": spec.id, "model": "*",
                        "reason": "config: "
                                  f"{_config_error.code}: "
                                  f"{_config_error}"})
                    continue
            # 2. privacy gate
            if not self.registry.privacy_allows(
                    spec.id, request.sensitivity):
                decision.rejected.append({
                    "provider": spec.id, "model": "*",
                    "reason": f"privacy: {request.sensitivity.value} "
                              f"data not allowed on "
                              f"{spec.privacy.value} provider"})
                continue
            presence_map = getattr(
                self.vault, "local_present", {})
            presence = presence_map.get(spec.id) \
                if isinstance(presence_map, dict) else None
            if (spec.id.startswith("local-")
                    or spec.needs_key is False) \
                    and presence is not None \
                    and presence is not True:
                decision.rejected.append({
                    "provider": spec.id, "model": "*",
                    "reason": "local model server not detected "
                              "(presence check); start llama.cpp/"
                              "Ollama or use a cloud provider"})
                continue
            if spec.needs_key is not False \
                    and self.vault.has_key(spec.id) is not True:
                decision.rejected.append({
                    "provider": spec.id, "model": "*",
                    "reason": "no key saved"})
                continue
            if pin_model:
                if ("free_suffix_models" in spec.quirks
                        or spec.id == "openrouter") and not (
                        pin_model.endswith(":free")
                        and len(pin_model) > len(":free")):
                    decision.rejected.append({
                        "provider": spec.id, "model": pin_model,
                        "reason": "pinned model refused: "
                                  "non-free model for "
                                  f"{spec.id} (:free guard)"})
                    continue
                pinned = spec.model(pin_model)
                if pinned is None:
                    if pin_provider:
                        decision.rejected.append({
                            "provider": spec.id,
                            "model": pin_model,
                            "reason": "pinned model not in "
                                      "provider catalogue; not "
                                      "substituting another model"})
                    continue
                if pinned not in spec.models_for(request.role):
                    decision.rejected.append({
                        "provider": spec.id, "model": pin_model,
                        "reason": f"pinned model does not serve "
                                  f"role {request.role.value}; "
                                  "not substituting another model"})
                    continue
                model_list = [pinned]
            else:
                model_list = spec.models_for(request.role)
            for model in model_list:
                if spec.id.startswith("local-") \
                        and presence is not True \
                        and model.seed \
                        and model.id in _LOCAL_PLACEHOLDER_MODELS \
                        and not pin_provider \
                        and pin_model != model.id:
                    # Presence unknown (probe has not run yet)
                    # is not presence: the seed placeholder is
                    # not a detected model, so auto-routing
                    # must not claim a phantom local route (or
                    # waste the fallback slot on it).  A
                    # genuinely detected local model (presence
                    # True, or a real catalogue id replacing
                    # the placeholder) and an explicit local
                    # pin are unaffected; probed-absent
                    # (False) already rejected above, pin or
                    # not.
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": "local model not detected yet "
                                  "(presence unknown); seed "
                                  "placeholder is not routable "
                                  "until the presence probe "
                                  "finds a server"})
                    continue
                reject = self._capability_reject(
                    spec, model, request)
                if reject:
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": reject})
                    continue
                # 4. quota / health / lifecycle
                allowed, why = self.health.breaker(
                    spec.id, model.id).peek(now)
                if allowed is not True:
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": f"breaker: {why}"})
                    continue
                blocked = self._lifecycle_blocked(
                    request.role, spec.id, model.id, now)
                if blocked:
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": f"lifecycle: {blocked}"})
                    continue
                headroom, why = self.ledger.headroom(
                    spec, request.role,
                    est_tokens=request.est_context_tokens,
                    model_id=model.id, now=now)
                if headroom is not True:
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": f"quota: {why}"})
                    continue
                candidates.append(self._score(
                    spec, model, request, pins, now))

        if pin_model and not pin_model_found and not pin_provider:
            decision.rejected.append({
                "provider": "*", "model": pin_model,
                "reason": "pinned model not in any configured "
                          "provider catalogue; not substituting "
                          "another model"})
        # A candidate is never its own fallback, and a
        # non-finite score never enters the ordering.
        deduped: List[Candidate] = []
        seen_candidates = set()
        for candidate in candidates:
            key = (candidate.provider, candidate.model)
            if key in seen_candidates \
                    or not _is_finite_number(candidate.score):
                if not _is_finite_number(candidate.score):
                    decision.rejected.append({
                        "provider": candidate.provider,
                        "model": candidate.model,
                        "reason": "invalid candidate score "
                                  "(non-finite); not routable"})
                continue
            seen_candidates.add(key)
            deduped.append(candidate)
        candidates = deduped
        candidates.sort(key=lambda c: (
            -c.score,
            _health_latency(
                self.health.health(c.provider, c.model)),
            c.provider, c.model))
        if candidates:
            decision.primary = candidates[0]
        if pin_model:
            # Strict model pin: no fallback to a different model.
            decision.fallback = None
        elif pin_provider and len(candidates) > 1:
            # Strict provider pin: fallback stays on that
            # provider (another of its models) or not at all.
            decision.fallback = next(
                (c for c in candidates[1:]
                 if _provider_matches(c.provider)), None)
        elif len(candidates) > 1:
            # OpenRouter primary: its free endpoints currently
            # refuse data_collection=deny with a 404, so the
            # fallback is NVIDIA direct (same weights, privacy
            # kept) ahead of any other provider. Never retry
            # OpenRouter without the deny filter.
            if candidates[0].provider == "openrouter":
                decision.fallback = next(
                    (c for c in candidates[1:]
                     if c.provider == "nvidia"), None)
            # Single fallback, prefer a different provider and a
            # different model family so one upstream outage (e.g.
            # Super-VL image 503 on two providers) cannot take both.
            if request.role is Role.ANSWER and request.language \
                    in ("hinglish", "hi-devanagari",
                        "mr-devanagari", "mr-roman", "hi-roman"):
                decision.fallback = next(
                    (c for c in candidates[1:]
                     if any(k in c.model.lower() for k in
                            ("super-vl", "qwen", "gemma"))), None)
            decision.fallback = decision.fallback or next(
                (c for c in candidates[1:]
                 if c.provider != candidates[0].provider
                 and _model_family(c.model)
                 != _model_family(candidates[0].model)),
                next((c for c in candidates[1:]
                      if c.provider != candidates[0].provider),
                     candidates[1]))
        decision.explain = self._explain(request, decision)
        decision.decision_ms = (time.perf_counter() - started) * 1000
        return decision

    def _pins(self, role: Role) -> set:
        return {e.key() for e in self.lifecycle.chains.get(role, [])
                if e.pinned is True
                and not self._lifecycle_blocked(
                    role, e.provider, e.model)}

    def _lifecycle_blocked(self, role: Role, provider: str,
                           model: str,
                           now: Optional[float] = None) -> str:
        """Retired, catalogue-removed, free-lost or past-sunset
        models are never candidates (a pricing-based free-loss
        is invisible to the adapter :free suffix guard, so the
        lifecycle signal must exclude here). Plain watch state
        stays routable as fallback."""
        blocked = getattr(self.lifecycle, "blocked_reason", None)
        if callable(blocked):
            try:
                reason = blocked(provider, model, role, now)
            except Exception:
                # A broken lifecycle signal is unknown, not
                # clear: catalogue-removed/free-lost state
                # lives behind this call, so fail closed.
                return "lifecycle signal unavailable"
            if reason is None or reason == "":
                return ""
            return reason[:200] if isinstance(reason, str) \
                else "lifecycle signal unavailable"
        if any(e.key() == (provider, model)
               and e.state == "retired"
               for e in self.lifecycle.chains.get(role, [])):
            return "retired"
        return ""

    @staticmethod
    def _capability_reject(spec: ProviderSpec, model: ModelSpec,
                           request: RouteRequest) -> str:
        context = model.context
        if isinstance(context, bool) \
                or not isinstance(context, (int, float)) \
                or not _is_finite_number(context) \
                or context <= 0:
            return "invalid model context"
        quality = model.quality
        if isinstance(quality, bool) \
                or not isinstance(quality, (int, float)) \
                or not _is_finite_number(quality) \
                or not 0.0 <= float(quality) <= 1.0:
            return "invalid model quality"
        if request.est_context_tokens > context:
            return (f"context {request.est_context_tokens} exceeds "
                    f"model context {model.context}; compact first")
        supported = _model_modalities(model)
        for modality in request.modalities:
            if modality not in supported:
                return f"modality {modality} not supported"
        tools = parse_bool(model.tools, default=False,
                           field_name="tools")
        tools_required = parse_bool(
            model.tools_required, default=True,
            field_name="tools_required")
        if request.needs_tools and not tools:
            return "tool calling not supported"
        if tools_required and not request.needs_tools:
            # Tool-only endpoint (400 without a tools array):
            # plain chat must never be routed to it, pin or not.
            return "tools required: tool-only model, plain " \
                "chat refused"
        if "data_collection_deny" in spec.quirks and \
                model.deny_compatible is not True:
            # Fail closed under deny: only models measured
            # deny-compatible may be selected.  A known
            # refusal (404 data policy) or an unprobed
            # catalogue model would burn scarce free quota
            # on a guaranteed failure; deny is never
            # weakened to make it serve, pin or not.
            return ("data_collection=deny: model not "
                    "deny-compatible (fail-closed)")
        return ""

    def _score(self, spec: ProviderSpec, model: ModelSpec,
               request: RouteRequest, pins: set,
               now: float) -> Candidate:
        health = self.health.health(spec.id, model.id)
        budget = ROLE_BUDGETS[request.role]
        # Poisoned health/scarcity values demote a candidate;
        # they must never NaN the score or promote it.
        latency = _health_latency(health)
        success = min(1.0, max(0.0, _finite(
            getattr(health, "success_ewma", None), 0.0)))
        tool_valid = min(1.0, max(0.0, _finite(
            getattr(health, "tool_valid_ewma", None), 0.0)))
        quality = float(model.quality) \
            * float(budget["quality_weight"])
        latency_penalty = min(
            0.5, latency
            / max(1.0, float(budget["deadline_s"])) * 0.5)
        scarcity = min(1.0, max(0.0, _finite(
            self.ledger.scarcity(spec, now, model_id=model.id),
            1.0))) * 0.2
        failure = (1.0 - success) * 0.5
        tool_penalty = (1.0 - tool_valid) * 0.2 \
            if request.needs_tools else 0.0
        score = quality - latency_penalty - scarcity - failure \
            - tool_penalty
        reasons = [f"quality {quality:.2f}",
                   f"latency ewma {latency:.2f}s",
                   f"success ewma {success:.2f}"]
        if (spec.id, model.id) in pins:
            score += 10.0     # pin wins while alive
            reasons.append("pinned by user")
        if spec.privacy.value == "local":
            reasons.append("local")
        if "image" in request.modalities and \
                "super-vl" in model.id.lower():
            # Verified live 2026-12-20: image calls 503 (content
            # safety screening) on both providers carrying it.
            score -= 1.0
            reasons.append("super-vl image 503 known; OCR/doc "
                           "fallback preferred")
        # Lightning is the verified fast primary (Dec 2026 live).
        if "lightning" in model.id.lower():
            score += 0.08
            reasons.append("lightning primary")
        # Coder quota routing: NVIDIA primary (no daily cap),
        # scarce 20/day reserves stay fallback.
        if request.role is Role.CODER and spec.id == "nvidia":
            score += 0.06
            reasons.append("coder: nvidia primary (no daily cap)")
        # Answer/executor/classifier: NVIDIA direct is the
        # verified working free route (no daily cap, thinking-
        # off pinned). OpenRouter free is per-model under
        # data_collection=deny: some endpoints refuse it (404
        # data policy, verified live), some serve (Gemma), and
        # every attempt burns the 50/day quota -- so it is
        # fallback, never primary while NVIDIA is keyed. A user
        # pin (+10) still wins; privacy is never weakened.
        if request.role in (Role.ANSWER, Role.EXECUTOR,
                            Role.CLASSIFIER):
            if spec.id == "nvidia":
                score += 0.06
                reasons.append("nvidia primary (verified free, "
                               "no daily cap)")
            elif spec.id == "openrouter":
                score -= 0.04
                reasons.append("openrouter fallback (deny "
                               "per-model, 50/day quota)")
        # Indic answer quality is model-bound, measured live
        # 2026-12-20 (53-case eval): Lightning garbles
        # Hinglish/Marathi and claims to be Nemotron in
        # Marathi; Super-VL answers all five language/scripts
        # correctly at ~1.7s median; Qwen is correct but
        # 7-23s. Route Indic answers accordingly; English
        # keeps the fast Lightning primary. A user pin (+10)
        # still wins; privacy/quota gates already applied.
        if request.role is Role.ANSWER and request.language \
                in ("hinglish", "hi-devanagari", "mr-devanagari",
                    "mr-roman", "hi-roman"):
            mid = model.id.lower()
            if "super-vl" in mid:
                score += 0.25
                reasons.append("indic answer quality (measured)")
            elif "qwen" in mid or "gemma" in mid:
                score += 0.10
                reasons.append("indic-capable fallback (measured)")
            elif "lightning" in mid:
                score -= 0.10
                reasons.append("lightning garbles indic (measured)")
        return Candidate(spec.id, model.id, score, reasons)

    @staticmethod
    def _explain(request: RouteRequest,
                 decision: RouteDecision) -> str:
        if decision.primary is None:
            text = (f"no eligible model for {request.role.value} / "
                    f"{request.sensitivity.value}: "
                    f"{len(decision.rejected)} candidates rejected "
                    "(see rejected list); add a key, wait for quota "
                    "reset, or use a local model")
            if request.pinned_provider or request.pinned_model:
                # A pin failure must say why the pin was refused
                # (privacy / :free / catalogue / no key), not
                # just that routing found nothing.
                reasons = "; ".join(
                    f"{r['provider']}/{r['model']}: {r['reason']}"
                    for r in decision.rejected[:3])
                if reasons:
                    text += f"; pinned route rejected: {reasons}"
            return text
        text = (f"{request.role.value}/{request.sensitivity.value} "
                f"-> {decision.primary.provider}/"
                f"{decision.primary.model} "
                f"(score {decision.primary.score:.3f}: "
                f"{', '.join(decision.primary.reasons)})")
        if decision.fallback:
            text += (f"; fallback {decision.fallback.provider}/"
                     f"{decision.fallback.model}")
        return text

    # -- execution --------------------------------------------------------
    def _semaphore(self, spec: ProviderSpec) -> threading.Semaphore:
        concurrency = spec.quota.concurrency
        if isinstance(concurrency, bool) or not isinstance(
                concurrency, (int, float)) \
                or not _is_finite_number(concurrency):
            concurrency = 1
        concurrency = max(1, min(int(concurrency), 64))
        with self._lock:
            return self._concurrency.setdefault(
                spec.id, threading.Semaphore(concurrency))

    def execute(self, request: RouteRequest,
                messages: List[dict], *,
                tools: Optional[List[dict]] = None,
                tool_choice: Any = None,
                structured: bool = False,
                now: Optional[float] = None) -> ExecuteResult:
        if tools is not None and not isinstance(tools, (list, tuple)):
            tools = None
        # Execute on the sanitised request: hard="false" /
        # isolated="false" / a modalities string must not
        # steer reasoning, subtask splitting or modality
        # checks by truthiness/substring on the raw shape.
        _clean, _invalid = _sanitize_request(request)
        if not _invalid:
            request = _clean
        if tools and not request.needs_tools:
            # The caller supplied a tools array: that is the
            # fact routing needs, even if the flag was forgotten.
            request = replace(request, needs_tools=True)
        question = _last_user_text(messages)
        # Chat data questions go to exact DuckDB/SQL when data is
        # present; a model never totals a CSV (tough-b D3). This is
        # the chat path: panel -> router adapter -> here.
        if request.role in (Role.EXECUTOR, Role.PLANNER,
                            Role.ANSWER) \
                and not tools and question:
            data = self._data_answer(question)
            if data is not None:
                return data
            # Multi-subtask prompts contaminate each other (a travel
            # budget leaked into shopping, tough-c): answer each
            # subtask isolated, with only its own constraints.
            if not request.isolated:
                split = self._execute_subtasks(
                    request, messages, question, now=now)
                if split is not None:
                    return split
            # Pure arithmetic over supplied numbers needs no model
            # (tough-c: finance queued/no-model offline). Computed
            # figures are authoritative; model narration is not
            # allowed to restate them wrong.
            from friday.router.answer_verification import solve
            solution = solve(question)
            if solution is not None:
                return ExecuteResult(
                    ok=True, text=solution.rendered, bypass=True,
                    provider="abilities",
                    model=f"deterministic-{solution.kind}",
                    detail="computed deterministically; no model "
                           "arithmetic trusted",
                    verified=True)
        decision = self.route(request, now=now)
        if decision.bypass:
            return ExecuteResult(
                ok=True, bypass=True, decision=decision,
                detail=decision.explain)
        if decision.primary is None:
            return ExecuteResult(ok=False, decision=decision,
                                 detail=decision.explain)
        attempts = [decision.primary]
        if decision.fallback is not None:
            attempts.append(decision.fallback)   # exactly one fallback
        last_detail = ""
        last_status = 0
        primary_error_kind = ""
        # One shared deadline for semaphore wait + primary +
        # fallback: never 4x the role deadline. The primary may use
        # at most 60% of it when a fallback exists, so a slow or
        # degraded primary (103s escalation, tough-b D6) cannot
        # starve the fallback; a fast 429/degraded/503 failure hands
        # the fallback everything that remains. Never sleep out a
        # Retry-After inside the deadline.
        budget_end = time.monotonic() + decision.deadline_s
        for index, candidate in enumerate(attempts):
            remaining = budget_end - time.monotonic()
            if remaining <= 0:
                last_detail = "role deadline exhausted"
                break
            timeout_s = remaining
            if index == 0 and len(attempts) > 1:
                timeout_s = min(remaining, decision.deadline_s * 0.6)
            result = self._attempt(candidate, request, messages,
                                   tools=tools,
                                   tool_choice=tool_choice,
                                   structured=structured, now=now,
                                   timeout_s=timeout_s)
            if result.ok:
                text, verified, corrected = result.text, False, False
                if request.role in (Role.EXECUTOR, Role.PLANNER,
                                    Role.ANSWER) \
                        and not result.tool_calls and question:
                    from friday.router.answer_verification import (
                        verify_answer)
                    check = verify_answer(question, text)
                    text = check.text if isinstance(
                        check.text, str) else text
                    verified = check.verified is True
                    corrected = check.corrected is True
                detail = ""
                if index > 0 and primary_error_kind == \
                        "privacy_policy_unavailable":
                    # Never silent: privacy was kept, provider
                    # changed. The deny filter stays on.
                    detail = (
                        "OpenRouter refused this request under "
                        "data_collection=deny (privacy kept, not "
                        f"weakened); answered via {candidate.provider} "
                        "fallback instead.")
                return ExecuteResult(
                    ok=True, text=text,
                    provider=candidate.provider,
                    model=candidate.model,
                    tool_calls=result.tool_calls,
                    used_fallback=index > 0, decision=decision,
                    detail=detail,
                    verified=verified, corrected=corrected)
            if index == 0:
                primary_error_kind = result.error_kind
            last_detail = result.detail or result.error_kind
            last_status = result.status
        detail = f"primary and fallback failed: {last_detail}"
        if primary_error_kind == "privacy_policy_unavailable":
            detail += ("; OpenRouter data_collection=deny was "
                       "kept (not weakened to retry) and the "
                       "fallback also failed")
        if request.role is Role.VISION or \
                "image" in request.modalities:
            detail += (
                "; vision lane unavailable"
                + (f" (HTTP {last_status})" if last_status else "")
                + ": use the OCR/document path instead (offline "
                  "RapidOCR, pip install rapidocr==3.10.0, or share "
                  "the PDF/DOCX/TXT version); no image text was "
                  "guessed")
        return ExecuteResult(ok=False, decision=decision,
                             detail=detail)

    def execute_stream(self, request: RouteRequest,
                       messages: List[dict], *,
                       now: Optional[float] = None):
        """Yield answer deltas for voice: first sentence can speak
        before the brain finishes. Deterministic bypasses yield
        whole. Fallback only before the first token (never speak
        two half-answers). Arithmetic verification runs at the
        end; a correction is yielded as a final sentence.

        Failures are classified/quarantined/ledgered exactly
        like sync attempts: a dead route (e.g. OpenRouter free
        refusing data_collection=deny) must not be retried on
        every question, burning quota."""
        question = _last_user_text(messages)
        if request.role in (Role.EXECUTOR, Role.PLANNER,
                            Role.ANSWER) and question:
            data = self._data_answer(question)
            if data is not None:
                yield data.text
                return
            from friday.router.answer_verification import solve
            solution = solve(question)
            if solution is not None:
                yield solution.rendered
                return
        # Streaming sends no tools array: tool-only models are
        # ineligible here whatever the caller flagged.
        decision = self.route(
            replace(request, needs_tools=False), now=now)
        if decision.primary is None:
            raise RuntimeError(decision.explain
                               or "no eligible model route")
        attempts = [decision.primary]
        if decision.fallback is not None:
            attempts.append(decision.fallback)
        last = ""
        budget_end = time.monotonic() + decision.deadline_s
        for index, candidate in enumerate(attempts):
            spec = self.registry.get(candidate.provider)
            remaining = budget_end - time.monotonic()
            if remaining <= 0:
                last = "role deadline exhausted"
                break
            timeout_s = remaining
            if index == 0 and len(attempts) > 1:
                timeout_s = min(remaining, decision.deadline_s * 0.6)
            breaker = self.health.breaker(spec.id, candidate.model)
            allowed, why = breaker.allows(now)
            if allowed is not True:
                last = f"breaker {why}"
                continue
            semaphore = self._semaphore(spec)
            if not semaphore.acquire(timeout=timeout_s):
                breaker.release_probe()
                last = "provider concurrency cap reached"
                continue
            started = time.monotonic()
            yielded = []
            yielded_chars = 0
            try:
                adapter = self.vault.adapter(spec.id)
                for delta in adapter.chat_stream(
                        candidate.model, messages,
                        role=request.role,
                        timeout_s=timeout_s):
                    if not isinstance(delta, str):
                        raise RuntimeError(
                            "malformed stream delta")
                    if time.monotonic() > budget_end:
                        raise RuntimeError(
                            "role deadline exhausted mid-stream")
                    yielded_chars += len(delta)
                    if yielded_chars > 1_000_000:
                        raise RuntimeError(
                            "stream exceeded size cap")
                    yielded.append(delta)
                    yield delta
            except Exception as exc:
                if yielded:
                    # Partial answer already spoken: record the
                    # failure honestly, never speak a second one.
                    self._record_stream_failure(
                        spec, candidate, request, exc,
                        latency_s=time.monotonic() - started,
                        now=now)
                    raise
                last = self._record_stream_failure(
                    spec, candidate, request, exc,
                    latency_s=time.monotonic() - started, now=now)
                continue
            finally:
                semaphore.release()
            if not yielded or not "".join(yielded).strip():
                last = self._record_stream_failure(
                    spec, candidate, request,
                    RuntimeError("empty stream"),
                    latency_s=time.monotonic() - started, now=now,
                    empty=True)
                continue
            # Landed stream: bookkeeping failure must not
            # turn success into a caller retry/duplicate.
            try:
                self.ledger.record(
                    spec, candidate.model, request.role, ok=True,
                    tokens_out=max(1, yielded_chars // 4),
                    now=now)
                self.health.observe(
                    spec.id, candidate.model, ok=True,
                    latency_s=time.monotonic() - started, now=now)
            except Exception as exc:  # noqa: BLE001
                self.last_bookkeeping_error = type(exc).__name__
            if question and request.role in (
                    Role.EXECUTOR, Role.PLANNER, Role.ANSWER):
                from friday.router.answer_verification import (
                    verify_answer)
                check = verify_answer(question, "".join(yielded))
                if check.corrected is True:
                    yield (" Correction: " + check.text)
            return
        raise RuntimeError(
            f"primary and fallback stream failed: {last}")

    def _record_stream_failure(self, spec, candidate, request,
                               exc, *, latency_s, now,
                               empty: bool = False) -> str:
        """Classify + ledger + breaker + lifecycle, sync parity."""
        raw_status = getattr(exc, "status", 0)
        status = raw_status if isinstance(raw_status, int) \
            and not isinstance(raw_status, bool) else 0
        raw_detail = getattr(exc, "detail", "")
        detail = raw_detail[:300] \
            if isinstance(raw_detail, str) and raw_detail \
            else type(exc).__name__
        from friday.router.adapter import redact as _redact
        detail = _redact(detail)[:300]
        headers = getattr(exc, "headers", {})
        if not isinstance(headers, dict):
            headers = {}
        error = classify_error(status, headers, detail=detail,
                               empty=empty is True, now=now)
        try:
            self.ledger.record(spec, candidate.model, request.role,
                               ok=False, now=now)
            self.health.observe(
                spec.id, candidate.model, ok=False,
                latency_s=latency_s, error_kind=error.kind,
                retry_after_s=error.retry_after_s, now=now)
            if error.sunset_at:
                self.lifecycle.on_sunset(spec.id, candidate.model,
                                         error.sunset_at,
                                         error.successor, now=now)
            if error.kind == "retired":
                self.lifecycle.on_retired(spec.id, candidate.model,
                                          now=now)
            if error.kind == "key_invalid":
                self.lifecycle.notify(
                    f"{spec.name} rejected the saved key; check it "
                    "in The Model providers section. Routing "
                    "avoids it until the key changes.", kind="key")
        except Exception as book_exc:  # noqa: BLE001
            self.last_bookkeeping_error = type(book_exc).__name__
        if error.kind == "privacy_policy_unavailable":
            return (f"{spec.id} refused under "
                    "data_collection=deny (privacy kept, not "
                    "weakened); model quarantined, fallback used")
        return detail or error.kind

    def _data_answer(self, question: str) -> Optional[ExecuteResult]:
        try:
            from friday.abilities.adapters import chat_data_answer
            data = chat_data_answer(question, self.data_roots)
        except Exception as exc:
            # Exact-data lane failed: falling through to an
            # LLM would invite a fabricated total. Only a
            # genuine not-a-data-question returns None.
            self.last_data_answer_error = type(exc).__name__
            return ExecuteResult(
                ok=False,
                text=("I could not compute that from your "
                      "data files "
                      f"({type(exc).__name__}), so I will "
                      "not guess a number."),
                bypass=True, provider="abilities",
                model="data",
                detail="exact data answer failed; "
                       "no model guess substituted",
                verified=False, corrected=True)
        if data is None:
            return None
        if isinstance(data, dict) and (
                ("ok" in data and data.get("ok") is not True)
                or data.get("error")):
            # Explicit failure beside answer text is failure:
            # presenting the text as a computed answer would
            # fabricate success from a failed exact lane.
            return ExecuteResult(
                ok=False,
                text=("I could not compute that from your data "
                      "files, so I will not guess a number."),
                bypass=True, provider="abilities", model="data",
                detail="exact data answer failed; no model "
                       "guess substituted",
                verified=False, corrected=True)
        if not isinstance(data, dict) \
                or not isinstance(data.get("text"), str) \
                or not data["text"].strip():
            return ExecuteResult(
                ok=False,
                text=("I could not compute that from your data "
                      "files, so I will not guess a number."),
                bypass=True, provider="abilities", model="data",
                detail="exact data answer malformed; no model "
                       "guess substituted",
                verified=False, corrected=True)
        engine = data.get("engine") \
            if isinstance(data.get("engine"), str) else "data"
        detail_text = data.get("detail") \
            if isinstance(data.get("detail"), str) else ""
        # Exact True only: ok="false" is not verified.
        verified = data.get("ok") is True
        return ExecuteResult(
            ok=True, text=data["text"][:100000], bypass=True,
            provider="abilities", model=engine[:64],
            detail=("exact data answer via " + engine[:64]
                    + ("; " + detail_text[:300]
                       if detail_text else "")),
            verified=verified, corrected=not verified)

    def _execute_subtasks(self, request, messages, question, *,
                          now) -> Optional[ExecuteResult]:
        from friday.router.answer_verification import (
            isolated_prompt, split_subtasks)
        subtasks = split_subtasks(question)
        if len(subtasks) < 2:
            return None
        clean, invalid = _sanitize_request(request)
        if invalid:
            return None  # route() reports it honestly
        request = clean
        deadline = float(request.deadline_s
                         or ROLE_BUDGETS[request.role]["deadline_s"])
        # Shares sum to the role deadline: a 5s floor per
        # subtask multiplied total latency past the deadline.
        share = deadline / len(subtasks)
        parts, failures = [], []
        for i, subtask in enumerate(subtasks, 1):
            sub_request = RouteRequest(
                role=request.role, sensitivity=request.sensitivity,
                est_context_tokens=request.est_context_tokens,
                needs_tools=request.needs_tools,
                modalities=request.modalities, hard=request.hard,
                deadline_s=share, isolated=True,
                language=request.language,
                # A strict pin binds subtasks too: splitting
                # must not silently route elsewhere.
                pinned_provider=request.pinned_provider,
                pinned_model=request.pinned_model)
            result = self.execute(
                sub_request,
                [{"role": "user",
                  "content": isolated_prompt(subtask)}],
                now=now)
            if result.ok:
                parts.append(f"{i}) {result.text}")
            else:
                failures.append(i)
                parts.append(
                    f"{i}) I could not complete this part: "
                    f"{result.detail}")
        return ExecuteResult(
            ok=not failures, text="\n\n".join(parts),
            provider="router", model="subtask-isolation",
            detail=(f"{len(subtasks)} subtasks answered in "
                    "isolation (constraints not shared)"
                    + (f"; failed parts: {failures}"
                       if failures else "")),
            corrected=bool(failures))

    def _attempt(self, candidate: Candidate, request: RouteRequest,
                 messages: List[dict], *, tools, tool_choice,
                 structured, now,
                 timeout_s: Optional[float] = None) -> ChatResult:
        if timeout_s is None or isinstance(timeout_s, bool) \
                or not isinstance(timeout_s, (int, float)) \
                or not _is_finite_number(timeout_s):
            timeout_s = decision_timeout(request)
        timeout_s = max(0.0, min(float(timeout_s), 600.0))
        spec = self.registry.get(candidate.provider)
        breaker = self.health.breaker(spec.id, candidate.model)
        allowed, why = breaker.allows(now)
        if allowed is not True:
            return ChatResult(ok=False, status=0, error_kind=why,
                              detail=f"breaker {why}")
        semaphore = self._semaphore(spec)
        wait_started = time.monotonic()
        if not semaphore.acquire(timeout=timeout_s):
            breaker.release_probe()
            return ChatResult(ok=False, status=0,
                              error_kind="concurrency",
                              detail="provider concurrency cap reached")
        timeout_s = max(0.0, timeout_s
                        - (time.monotonic() - wait_started))
        if timeout_s <= 0:
            semaphore.release()
            breaker.release_probe()
            return ChatResult(ok=False, status=0,
                              error_kind="deadline",
                              detail="role deadline exhausted waiting")
        try:
            adapter = self.vault.adapter(spec.id)
            reasoning = "high" if request.hard else None
            if request.role is Role.EMBEDDINGS:
                text = "\n".join(
                    m.get("content", "") for m in messages
                    if isinstance(m, dict)
                    and isinstance(m.get("content"), str))[:100000]
                result = adapter.embeddings(
                    candidate.model, [text], timeout_s=timeout_s)
            else:
                result = adapter.chat(
                    candidate.model, messages, role=request.role,
                    tools=tools, tool_choice=tool_choice,
                    reasoning=reasoning, structured=structured,
                    timeout_s=timeout_s)
        except Exception as exc:  # transport must never crash routing
            result = ChatResult(
                ok=False, status=0,
                detail=f"transport exception {type(exc).__name__}")
        finally:
            semaphore.release()
        result = _sanitize_chat_result(result)
        # Deadline honesty: a slow success past deadline counts as a
        # miss for health purposes but is still returned if usable.
        error = classify_error(
            result.status, result.headers,
            detail=result.detail,
            empty=(result.status == 200 and not result.ok),
            tool_valid=result.tool_json_valid, now=now)
        result.error_kind = error.kind
        # Bookkeeping must never lose a landed result: an
        # exception here propagated to the caller, who could
        # retry and duplicate the provider call (quota burn).
        try:
            self.ledger.record(spec, candidate.model, request.role,
                               ok=result.ok,
                               tokens_in=result.tokens_in,
                               tokens_out=result.tokens_out, now=now)
        except Exception as exc:  # noqa: BLE001
            self.last_bookkeeping_error = type(exc).__name__
        try:
            self.health.observe(
                spec.id, candidate.model, ok=result.ok,
                latency_s=result.latency_s,
                tool_valid=result.tool_json_valid,
                error_kind="" if result.ok else error.kind,
                retry_after_s=error.retry_after_s, now=now)
        except Exception as exc:  # noqa: BLE001
            self.last_bookkeeping_error = type(exc).__name__
        try:
            if error.sunset_at:
                self.lifecycle.on_sunset(spec.id, candidate.model,
                                         error.sunset_at,
                                         error.successor, now=now)
            if error.kind == "retired":
                self.lifecycle.on_retired(spec.id, candidate.model,
                                          now=now)
            if error.kind == "key_invalid":
                self.lifecycle.notify(
                    f"{spec.name} rejected the saved key; check it "
                    "in The Model providers section. Routing avoids "
                    "it until the key changes.", kind="key")
        except Exception as exc:  # noqa: BLE001
            self.last_bookkeeping_error = type(exc).__name__
        return result


def decision_timeout(request: RouteRequest) -> float:
    clean, invalid = _sanitize_request(request)
    if invalid:
        return float(ROLE_BUDGETS[Role.EXECUTOR]["deadline_s"])
    return float(clean.deadline_s
                 or ROLE_BUDGETS[clean.role]["deadline_s"])


def _model_family(model: str) -> str:
    """Upstream family key: same weights on two providers are the
    same outage, not a fallback."""
    import re as _re
    base = model.rsplit("/", 1)[-1].lower().replace(":free", "")
    base = _re.sub(r"-\d+(\.\d+)?b(-a\d+b)?$", "", base)
    return base


def _sanitize_chat_result(result: Any) -> ChatResult:
    """Adapter output is not trusted shape: ok="false" with
    empty text fabricated success, NaN tokens/latency crashed
    or poisoned bookkeeping after the call had landed."""
    if not isinstance(result, ChatResult):
        return ChatResult(ok=False, status=0,
                          detail="malformed adapter result")
    text = result.text if isinstance(result.text, str) else ""
    oversized = len(text) > 1000000
    tool_calls = result.tool_calls \
        if isinstance(result.tool_calls, list) else []
    tool_calls = [call for call in tool_calls[:64]
                  if isinstance(call, dict)
                  and isinstance(call.get("name"), str)
                  and call["name"].strip()
                  and isinstance(call.get("arguments"), dict)]
    result.text = text[:1000000]
    result.tool_calls = tool_calls
    if isinstance(result.status, bool) \
            or not isinstance(result.status, int):
        result.status = 0
    # Explicit failure evidence beats ok=True: a non-200
    # status, an error kind, invalid tool JSON, or an
    # oversized (would-be truncated) answer is not success.
    result.ok = result.ok is True and result.status == 200 \
        and not (isinstance(result.error_kind, str)
                 and result.error_kind.strip()) \
        and result.tool_json_valid is True \
        and not oversized \
        and bool(result.text.strip() or tool_calls)
    for attr in ("tokens_in", "tokens_out"):
        value = getattr(result, attr)
        setattr(result, attr, value if isinstance(value, int)
                and not isinstance(value, bool)
                and 0 <= value <= 10_000_000 else 0)
    latency = result.latency_s
    result.latency_s = max(0.0, min(float(latency), 3600.0)) \
        if isinstance(latency, (int, float)) \
        and not isinstance(latency, bool) \
        and _is_finite_number(latency) else 0.0
    from friday.router.adapter import _sanitize_headers
    result.headers = _sanitize_headers(result.headers)
    if not isinstance(result.detail, str):
        result.detail = ""
    from friday.router.adapter import redact as _redact_detail
    result.detail = _redact_detail(result.detail[:20000])[:2000]
    result.tool_json_valid = result.tool_json_valid is True
    return result


def _last_user_text(messages: List[dict]) -> str:
    """The user's actual question, without injected memory context
    (memory numbers must not pollute arithmetic verification)."""
    if not isinstance(messages, (list, tuple)):
        return ""
    for message in reversed(list(messages)[-1000:]):
        if not isinstance(message, dict) \
                or message.get("role") != "user":
            continue
        content = message.get("content", "")
        if not isinstance(content, str):
            return ""
        if "\n\nUser: " in content:
            return content.rsplit("\n\nUser: ", 1)[1].strip()
        return content.strip()
    return ""
