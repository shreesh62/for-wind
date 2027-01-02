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
import re
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from friday.profile.fastpath import FastPathRouter
from friday.router.adapter import ChatResult
from friday.router.lifecycle import Lifecycle, classify_error
from friday.router.providers import (ModelSpec, ProviderRegistry,
                                     ProviderSpec, Role, ROLE_BUDGETS,
                                     Sensitivity, is_free_model_id,
                                     model_id_is_groq, parse_bool,
                                     provider_identity_has)
from friday.router.quota import HealthStore, QuotaLedger
from friday.router.vault import KeyVault


from friday.verdict import FAILURE_STATUSES as _FAILURE_STATUSES  # noqa: F401  re-exported
from friday.verdict import canon as _canon
from friday.verdict import claim_ok as _claim_ok  # noqa: F401  re-exported
from friday.verdict import flag_set as _flag_set  # noqa: F401  re-exported
from friday.verdict import record_failure as _record_failure  # noqa: F401  re-exported
from friday.verdict import is_finite_number as _is_finite_number


# Printable-ASCII ids are _clean_id fixed points, so a
# lifecycle blocked_map keyed by raw chain ids answers for
# them exactly; anything else falls back to blocked_reason.
_ID_ASCII_RE = re.compile(r"[!-~]{1,256}")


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


def _is_image_data_url(value) -> bool:
    # Inline image bytes are not prose: scanning base64 as
    # text fabricates secret/PII shapes from the encoding
    # (live 2026-12-30 prod7-c: a synthetic JPEG button
    # image upgraded personal vision to secret, where no
    # model is eligible; wiring.upgrade_sensitivity already
    # excludes it, the router choke point did not). The
    # caller's sensitivity governs the image itself;
    # remote image URLs still scan.
    return isinstance(value, str) and bool(re.match(
        r"data:image/(?:png|jpe?g|webp|gif);base64,",
        value[:64], re.IGNORECASE))


def _messages_contain_secret(messages, tools=None) -> bool:
    """Secret-shaped payload scan at the routing choke point.

    Sensitivity is caller-tagged; a caller that tags PUBLIC
    while the prompt carries a key/password value must not
    send it to a cloud provider. Checker failure is not
    clean. Benign mentions ("how do I change my password")
    are not secret values and keep routing."""
    texts = []

    def collect(value, depth=0):
        if depth > 6 or len(texts) > 4096:
            return
        if isinstance(value, str):
            if not _is_image_data_url(value):
                texts.append(value)
        elif isinstance(value, dict):
            # Keys cross the wire too: a secret used as a dict
            # key in a message/tool is still sent to provider.
            for key, item in list(value.items())[:256]:
                collect(key, depth + 1)
                collect(item, depth + 1)
        elif isinstance(value, (list, tuple)):
            for item in list(value)[:256]:
                collect(item, depth + 1)

    collect(messages)
    collect(tools)
    if len(texts) > 1:
        # A secret split across messages/tool fields is one
        # payload to the provider; scan the join too.
        texts.append("\n".join(texts)[:200000])
    try:
        from friday.secrets_text import contains_secret

        def _hit(text):
            if contains_secret(text):
                return True
            # A secret spelled out with spaces between its
            # characters ("s k - o r - ...") is still the
            # secret crossing the wire; the model can read it
            # back together. Scan despaced forms too: whole
            # text, spaces around punctuation removed, and
            # runs of short tokens joined (a prose prefix must
            # not glue onto the secret and hide its shape).
            if len(text) <= 20000:
                import re as _re

                def _collapse(match):
                    # Separator run between single characters:
                    # a multi-char run carrying a hyphen was
                    # the secret's own hyphen spelled out
                    # ("s.k.-.o.r", "s-k---o-r"); a lone
                    # separator was just spelling.
                    sep = match.group(2)
                    return match.group(1) + (
                        "-" if "-" in sep and len(sep) > 1
                        else "")

                def _transforms(value):
                    yield "".join(value.split())
                    # Spaces/tabs only around punctuation: a
                    # newline is a structural boundary (screen
                    # element lists), and collapsing it glued
                    # "- button: Accept all cookies" onto the
                    # next "- textbox: Search" line, fabricating
                    # a "cookies-textbox:" credential assignment
                    # that upgraded every cookie-banner replan
                    # to secret and left no eligible model
                    # (prod3-c live). A spelled-out secret on
                    # one line still collapses; a key shape
                    # split across lines is caught despaced.
                    yield _re.sub(r"[ \t]*([\-/_.])[ \t]*", r"\1",
                                  value)
                    yield _re.sub(
                        r"(?<![A-Za-z0-9])([A-Za-z0-9])"
                        r"([.\-_ \t/]+)"
                        r"(?=[A-Za-z0-9](?![A-Za-z0-9]))",
                        _collapse, value)
                    yield _re.sub(r"(?<=\w)\.(?=\w)", "", value)
                    yield _re.sub(r"[. \t]+(?=-)|(?<=-)[. \t]+",
                                  "", value)
                    run = []
                    for token in value.split():
                        if len(token) <= 2:
                            run.append(token)
                        else:
                            if len(run) >= 2:
                                yield "".join(run)
                                yield "".join(run) + token
                            run = []
                    if len(run) >= 2:
                        yield "".join(run)

                # Closure over transforms: "s k -or-v1-..."
                # needs the short run joined AND the space
                # before the hyphen removed, in sequence.
                seen = {text}
                frontier = [text]
                for _round in range(3):
                    nxt = []
                    for value in frontier:
                        for variant in _transforms(value):
                            if variant not in seen:
                                seen.add(variant)
                                nxt.append(variant)
                                if contains_secret(variant):
                                    return True
                    frontier = nxt[:64]
                    if not frontier:
                        break
            return False

        for text in texts:
            if len(text) <= 60000:
                if _hit(text):
                    return True
            else:
                # Overlapping chunks: a secret split by a
                # chunk boundary is still a secret.
                for start in range(0, len(text), 50000):
                    if _hit(text[start:start + 60000]):
                        return True
    except Exception:
        return True
    return False


def _messages_contain_personal(messages, tools=None) -> bool:
    """Strong-PII scan at the routing choke point.

    The wiring/answer layers own personal classification
    (possessive/stored-fact shapes, memory attachment); a
    direct router caller tagging PUBLIC while the prompt
    carries an unambiguous identifier -- phone, email, UPI
    handle, card/Aadhaar shape -- must still not reach a
    public-only (training) provider. Deliberately narrower
    than contains_personal_content: benign how-tos ("how do
    I change my password") and long public documents to
    summarise keep routing, as pinned. System instructions
    are not user data and are skipped. Tool definitions cross
    the wire too: a strong identifier embedded in a tool
    description/example is sent to the provider exactly like
    message content, so tools scan as well."""
    texts = []

    def collect(value, depth=0):
        if depth > 6 or len(texts) > 4096:
            return
        if isinstance(value, str):
            if not _is_image_data_url(value):
                texts.append(value)
        elif isinstance(value, dict):
            for key, item in list(value.items())[:256]:
                collect(key, depth + 1)
                collect(item, depth + 1)
        elif isinstance(value, (list, tuple)):
            for item in list(value)[:256]:
                collect(item, depth + 1)

    if isinstance(messages, (list, tuple)):
        for message in list(messages)[:1000]:
            if isinstance(message, dict) and \
                    message.get("role") in ("system", "developer"):
                continue
            collect(message)
    else:
        collect(messages)
    collect(tools)
    import re as _re
    # Bounded quantifiers only: an unbounded [\w.+-]+@ scan
    # over a 500k single-token prompt is quadratic.
    pii = _re.compile(
        r"[\w.+-]{1,64}@[\w-]{1,63}\.[\w.-]{1,63}"   # email
        r"|[\w.+-]{1,64}\s*[\[(]\s*at\s*[\])]\s*"
        r"[\w-]{1,63}\s*[\[(]\s*dot\s*[\])]\s*[\w-]{2,63}"
        r"|\b(?:\+?91[\s-]?|0)?[6-9]\d{9}\b"  # Indian mobile
        r"|\b(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]\d{5}\b"
        r"|\b\d{4}[\s-]\d{4}[\s-]\d{4}(?:[\s-]\d{4})?\b"
        r"|\b[\w.+-]{1,64}@(?:ok|paytm|ybl|upi|axl|ibl|sbi|"
        r"hdfc|icici)[\w.-]{0,32}\b"          # UPI handle
        r"|\b(?:date of birth|dob|born on|born)\b[^.\n]{0,24}\d"
        r"|\bmy (?:home )?address is\b"
        r"|\b(?:home )?address\s*[:\-]\s*\d"
        r"|\bhome address\s+\d"
        r"|\b[A-Z]{5}\d{4}[A-Z]\b"  # PAN shape
        r"|\bpassport\s*(?:number|no\.?|#)?\s*(?:is\s*)?"
        r"[A-Z]\d{7}\b"
        r"|\+\d{1,3}[\s-]\d{3}[\s-]\d{3}[\s-]\d{4}\b"
        r"|\b[6-9]\d[\s-]\d{4}[\s-]\d{4}\b"
        r"|\(\d{3}\)\s*\d{3}-\d{4}\b"
        r"|\b[\w.+-]{1,64}\s+at\s+[\w-]{1,63}\s+dot\s+"
        r"(?:com|in|org|net|co|io|edu|gov)\b"
        r"|\b(?:aadhaar|aadhar)\b[^.\n]{0,20}\d{12}\b"
        r"|\bvoter\s*(?:id|card)?\b[^.\n]{0,16}"
        r"[A-Z]{3}\d{7}\b"
        r"|\bdriving\s+licen[cs]e\b[^.\n]{0,16}"
        r"[A-Z]{2}\d{2}[\s-]?\d{6,}\b"
        r"|\b(?:bank\s+)?account\s*(?:number|no\.?|#)?"
        r"\s*(?:is\s*)?[:\-]?\s*\d{9,18}\b"
        r"|\bifsc\b[^.\n]{0,16}[A-Z]{4}0[A-Z0-9]{6}\b"
        r"|\+\d{1,3}[\s-]\d{2,4}[\s-]\d{3,4}"
        r"[\s-]\d{3,4}\b"
        r"|\b(?:i\s+live\s+at|my\s+(?:flat|home|house)"
        r"\s+is)\b"
        r"|\bpin\s?code\s*(?:is\s*)?[:\-]?\s*\d{6}\b"
        r"|\bbc1[ac-hj-np-z02-9]{11,71}\b"   # BTC wallet
        r"|\b0x[0-9a-f]{40}\b"               # ETH wallet
        r"|\b[a-z]{2}\d{2}[a-z]{1,2}\d{4}\b"  # IN plate
        r"|-?\d{1,3}\.\d{3,}\s*,\s*-?\d{1,3}\.\d{3,}"
        r"|\b(?:card\s+)?(?:expiry|expires|valid thru)\b"
        r"[^.\n]{0,12}\b\d{2}/\d{2}\b"
        r"|\bi\s+take\s+\w+(?:\s+\w+)?\s+"
        r"(?:daily|every day|twice|once)\b"
        r"|\b(?:kiraya|bhada|rent|salary|pagar)\b"
        r"[^.\n]{0,20}\d{3,}\b"
        r"|\bblood group\b[^.\n]{0,16}"
        r"(?:\b(?:a|b|ab|o)\s*(?:\+|-)"
        r"|\b(?:a|b|ab|o)\s+(?:positive|negative)\b"
        r"|\bpositive\b|\bnegative\b)"
        r"|\b(?:i have|i've got|mujhe|mala|diagnosed with)\b"
        r"[^.\n]{0,24}\b(?:diabetes|asthma|thyroid|cancer|"
        r"epilepsy|hypertension|blood pressure|depression|"
        r"anxiety|allergy)\b"
        r"|\b(?:my weight|mera wazan|meri wazan|weight is|"
        r"wazan)\b[^.\n]{0,16}\d"
        r"|\b(?:employee id|emp id|roll number|roll no\.?)\b"
        r"[^.\n]{0,16}[a-z0-9]*\d"
        r"|\b(?:mera|meri|majha|majhi|my)\b[^.\n]{0,24}"
        r"\b(?:pata|patta)\b"
        r"|\bseed phrase\b\s+(?:\w+\s+){5,}\w+"
        r"|\b(?:my|meri|majhi|mera)\s+height\b"
        r"[^.\n]{0,16}\d|\bheight\s+is\b[^.\n]{0,16}\d"
        r"|\b(?:student\s*id|prn\s*(?:number|no\.?)?|"
        r"seat\s*(?:number|no\.?))\b[^.\n]{0,16}"
        r"[a-z0-9]*\d"
        r"|\b(?:credit\s*score|bank\s*balance|"
        r"loan\s*emi|emi)\b[^.\n]{0,20}\d"
        r"|\b(?:mera|meri|my)\b[^.\n]{0,20}"
        r"\b(?:credit\s*score|bank\s*balance)\b"
        r"[^.\n]{0,16}\d"
        r"|\binsurance\s+policy\s*(?:number|no\.?)?\b"
        r"[^.\n]{0,16}[a-z0-9]*\d"
        r"|\buan\b[^.\n]{0,16}\d{8,}"
        r"|\bgstin\b[^.\n]{0,16}"
        r"[0-9]{2}[a-z]{5}[0-9]{4}[a-z][0-9a-z]{3}\b"
        r"|\bimei\b[^.\n]{0,16}\d{14,17}\b"
        r"|\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b"  # MAC
        r"|\b(?:my|mera|meri)\s+ip(?:\s+address)?\b"
        r"[^.\n]{0,16}\d{1,3}(?:\.\d{1,3}){3}\b"
        r"|\bip\s+address\s*(?:is\s*)?[:\-]?\s*"
        r"\d{1,3}(?:\.\d{1,3}){3}\b"
        r"|\b(?:otp|cvv)\b[^.\n]{0,16}\d{3,8}\b"
        r"|\bration\s+card\b[^.\n]{0,16}[a-z0-9]*\d"
        r"|\bhall\s+ticket\b[^.\n]{0,16}[a-z0-9]*\d"
        r"|\b(?:ghar\s+ka|mera|meri|majha|majhi)\s+"
        r"(?:pata|patta)\b[^.\n]{0,24}\d"
        r"|\b(?:ghar\s+ka|mera|meri|my)\s+address\b"
        r"[^.\n]{0,24}\d"
        r"|\b(?:esic|epfo)\b[^.\n]{0,20}[a-z0-9]*\d"
        r"|\bpf\s*(?:number|no\.?|id)?\s*(?:is\s*)?"
        r"[:\-]?\s*[a-z]{0,4}\d{6,}\b"
        r"|\b(?:gym\s+)?membership\s*(?:id|number|no\.?)?\b"
        r"[^.\n]{0,16}[a-z0-9]*\d"
        r"|\b(?:locker|alarm|gate|safe|unlock)\s+"
        r"(?:code|combination|pin)\b[^.\n]{0,16}\d"
        r"|\bsafe\s+combination\b[^.\n]{0,16}\d"
        r"|\bseed\s+words\b\s+(?:are\s+)?(?:\w+\s+){2,}\w+"
        r"|\bloan\s+amount\b[^.\n]{0,16}\d"
        r"|\b(?:medical\s+condition|diagnosis)\b"
        r"[^.\n]{0,20}\b(?:is|hai)\b"
        r"|मेरा\s+पता[^.\n]{0,24}\d"
        r"|\b[6-9]\d{4}\.\d{5}\b"  # dot-separated mobile
        r"|\b(?:blood\s+pressure|bp|sugar\s+level|"
        r"cholesterol|cibil\s+score|insurance\s+premium|"
        r"tankhwah|tankha)\b[^.\n]{0,20}\d"
        r"|\b(?:policy|pnr|case|fir|locker)\s+"
        r"(?:number|no\.?)\b[^.\n]{0,16}[a-z0-9]*\d"
        r"|\bemployee\s+code\b[^.\n]{0,16}[a-z0-9]*\d"
        r"|\b(?:mera|meri|majha|my)\s+janm\b[^.\n]{0,24}\d"
        r"|\b(?:anniversary|shaadi\s+ki\s+date)\b"
        r"[^.\n]{0,20}\d"
        r"|\b(?:my\s+allergies\s+are|my\s+allergy\s+is|"
        r"my\s+medication\s+is|medication\s+is)\b"
        r"|\b(?:roz\s+insulin|insulin\s+(?:leta|leti|"
        r"le\s+raha))\b"
        r"|\b(?:mother\s+)?maiden\s+name\b"
        r"[^.\n]{0,20}\b(?:is|hai)\b"
        r"|\bsecurity\s+answer\b[^.\n]{0,16}\b(?:is|hai)\b"
        r"|\b(?:mera|meri|my)\s+room\s+(?:number|no\.?)\b"
        r"[^.\n]{0,16}\d"
        r"|\b(?:khata|customer|consumer|gas\s+connection|"
        r"demat(?:\s+account)?)\s+"
        r"(?:number|no\.?|id)\b[^.\n]{0,16}[a-z0-9]*\d"
        r"|\b(?:mera|meri|my)\s+(?:khata|customer|consumer)"
        r"\b[^.\n]{0,20}\d"
        r"|\b(?:fd\s+amount|fixed\s+deposit|net\s+worth)"
        r"\b[^.\n]{0,20}\d"
        r"|\b(?:haemoglobin|hemoglobin|spo2|"
        r"oxygen\s+level|resting\s+heart\s+rate|"
        r"chashma\s+(?:number|power)|"
        r"spectacles\s+power)\b[^.\n]{0,20}\d"
        r"|\b(?:mera|meri|majha|my)\s+"
        r"(?:janamdin|janam\s+din)\b[^.\n]{0,20}\d"
        r"|\bwedding\s+date\b[^.\n]{0,20}\d"
        r"|\b(?:meri|mera|my)\s+shaadi\b"
        r"[^.\n]{0,24}\d[^.\n]{0,16}\b(?:hui|hua|thi|tha)\b"
        r"|\bblood\s+type\b[^.\n]{0,16}"
        r"(?:\b(?:a|b|ab|o)\s*(?:\+|-)"
        r"|\b(?:a|b|ab|o)\s+(?:positive|negative)\b)"
        r"|\b(?:my\s+religion|mera\s+dharm|my\s+caste|"
        r"meri\s+jaat)\b[^.\n]{0,16}\b(?:is|hai)\b"
        r"|\b(?:my|mera|meri|majha|majhi)\s+"
        r"(?:gotra|nakshatra|rashi|kundali)\b"
        r"|\b(?:bmi|platelet(?:\s+count)?|"
        r"wbc(?:\s+count)?|creatinine|"
        r"tsh(?:\s+level)?)\b[^.\n]{0,20}\d"
        r"|\b(?:mutual\s+fund|sip|ppf|nps)\b"
        r"[^.\n]{0,20}\d"
        r"|\[personal context\]",
        _re.IGNORECASE)
    def _candidate(text):
        low = text.lower()
        return ("@" in text
                or any(ch.isdigit() for ch in text)
                or "[personal" in low or "address" in low
                or "i take" in low or "[at]" in low
                or "(at)" in low or " dot " in low
                or any(word in low for word in (
                    "blood", "diabetes", "seed", "pata",
                    "patta", "wazan", "weight", "employee",
                    "roll", "diagnosed", "allergy",
                    "height", "student", "prn", "seat",
                    "credit", "balance", "emi", "policy",
                    "uan", "gstin", "imei", "mac", "ip",
                    "otp", "cvv", "ration", "hall",
                    "asthma", "diabetes", "diagnosis",
                    "medical", "esic", "epfo", "locker",
                    "alarm", "seed", "loan", "membership",
                    "allerg", "medication", "insulin",
                    "maiden", "security answer",
                    "anniversary", "shaadi", "janm",
                    "tankhwah", "cibil", "pnr",
                    "cholesterol", "sugar", "pressure",
                    "premium", "employee code", "room",
                    "khata", "customer", "consumer",
                    "demat", "deposit", "net worth",
                    "haemoglobin", "hemoglobin", "spo2",
                    "oxygen", "heart rate", "chashma",
                    "spectacles", "janam", "wedding",
                    "blood type", "religion", "dharm",
                    "caste", "jaat", "gotra",
                    "nakshatra", "rashi", "kundali",
                    "bmi", "platelet", "wbc",
                    "creatinine", "tsh", "mutual",
                    "sip", "ppf", "nps",
                    "पता")))

    # Devanagari digits are the same identifier spelled in
    # another script; fold them before the shape scan.
    _fold = str.maketrans("०१२३४५६७८९", "0123456789")
    return any(_candidate(text)
               and pii.search(text.translate(_fold))
               for text in texts)


def _upgrade_for_secret(request, messages, tools=None):
    clean, invalid = _sanitize_request(request)
    if invalid or clean.sensitivity is Sensitivity.SECRET:
        return request
    if _messages_contain_secret(messages, tools):
        return replace(clean, sensitivity=Sensitivity.SECRET)
    if clean.sensitivity is Sensitivity.PUBLIC and \
            _messages_contain_personal(messages, tools):
        return replace(clean, sensitivity=Sensitivity.PERSONAL)
    return request


def _estimate_payload_tokens(messages, tools=None) -> int:
    """Conservative token estimate of what will actually be
    sent. The caller's est_context_tokens is a hint (default
    4096); a 200k-char prompt routed on that hint to an 8k
    model is silent provider-side truncation, not a fit.
    ASCII ~4 chars/token, non-ASCII ~1 char/token (Indic/CJK
    tokenise far denser than English)."""
    chars = 0
    non_ascii = 0
    seen = [0]

    def collect(value, depth=0):
        nonlocal chars, non_ascii
        if depth > 8 or seen[0] > 8192:
            return
        seen[0] += 1
        if isinstance(value, str):
            chars += len(value)
            non_ascii += sum(1 for ch in value if ord(ch) > 127)
        elif isinstance(value, dict):
            for key, item in list(value.items())[:256]:
                collect(key, depth + 1)
                collect(item, depth + 1)
        elif isinstance(value, (list, tuple)):
            for item in list(value)[:256]:
                collect(item, depth + 1)

    collect(messages)
    collect(tools)
    ascii_chars = max(0, chars - non_ascii)
    return ascii_chars // 4 + non_ascii + 16


def _with_actual_context(request, messages, tools=None):
    clean, invalid = _sanitize_request(request)
    if invalid:
        return request
    actual = _estimate_payload_tokens(messages, tools)
    if actual > clean.est_context_tokens:
        return replace(clean, est_context_tokens=actual)
    return request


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

        # One lifecycle pass per decision (blocked_map)
        # instead of a chain scan per candidate.  A broken
        # lifecycle signal fails closed for every candidate,
        # exactly as _lifecycle_blocked does per model.
        _blocked_map = None
        _blocked_failed = False
        _blocked_map_fn = getattr(
            self.lifecycle, "blocked_map", None)
        if callable(_blocked_map_fn) and \
                "blocked_reason" not in getattr(
                    self.lifecycle, "__dict__", {}):
            try:
                _blocked_map = _blocked_map_fn(
                    request.role, now)
            except Exception:
                _blocked_failed = True
            if not isinstance(_blocked_map, dict):
                _blocked_map = None
                _blocked_failed = True

        def _blocked(provider, model):
            if _blocked_failed:
                return "lifecycle signal unavailable"
            if _blocked_map is not None and \
                    _ID_ASCII_RE.fullmatch(provider or "") \
                    and _ID_ASCII_RE.fullmatch(model or ""):
                reason = _blocked_map.get((provider, model),
                                          "")
                return reason[:200] \
                    if isinstance(reason, str) else \
                    "lifecycle signal unavailable"
            return self._lifecycle_blocked(
                request.role, provider, model, now)

        pins = self._pins(request.role, blocked=_blocked)
        pin_provider = (request.pinned_provider or "").strip().lower()
        pin_model = (request.pinned_model or "").strip()

        def _provider_matches(spec_id: str) -> bool:
            return (not pin_provider or spec_id == pin_provider
                    or (pin_provider == "local"
                        and spec_id.startswith("local-")))

        if provider_identity_has("groq", pin_provider):
            decision.rejected.append({
                "provider": pin_provider, "model": pin_model or "*",
                "reason": "pinned provider refused: groq is not "
                          "a supported provider (free NVIDIA / "
                          "OpenRouter :free / local only)"})
            decision.explain = self._explain(request, decision)
            decision.decision_ms = \
                (time.perf_counter() - started) * 1000
            return decision
        # One registry snapshot per decision: pin checks,
        # the candidate loop and the quota snapshot all see
        # the same provider set.
        _specs = self.registry.all()
        if pin_provider and not any(
                _provider_matches(spec.id)
                for spec in _specs):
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
            for spec in _specs
            if _provider_matches(spec.id))
        # Per-decision quota snapshot, built lazily on the
        # first candidate that reaches the quota gate: one
        # set of aggregate reads for every model, instead
        # of per-model SQL + prune commits.  Enforcement
        # stays in reserve()'s atomic live re-check.
        _quota_snapshot = None
        # An overridden headroom/scarcity is the contract;
        # the snapshot must not bypass it.
        _snapshot_fn = getattr(self.ledger, "snapshot", None) \
            if not any(name in getattr(
                self.ledger, "__dict__", {})
                for name in ("headroom", "scarcity")) else None
        _presence_map = getattr(
            self.vault, "local_present", {})
        _candidate_latency = {}
        for spec in _specs:
            if not _provider_matches(spec.id):
                continue
            # 1b. endpoint config gate: an unresolved URL
            # template (Cloudflare key without a valid
            # account id, or any provider template) is
            # saved-but-not-ready, never a candidate -- and
            # the rejection names the typed reason instead of
            # masquerading as a privacy/no-key refusal.
            # One gate resolution per provider: config +
            # privacy verdicts over a single resolved URL
            # (registry.gate), falling back to the separate
            # calls for a registry without it.  Same gates,
            # same order, same rejection reasons.
            _config_error = None
            _config_known = False
            _privacy_ok = None
            _gate = getattr(self.registry, "gate", None)
            if callable(_gate):
                try:
                    _config_error, _privacy_ok = _gate(
                        spec.id, request.sensitivity)
                    _config_known = True
                except Exception as exc:
                    # Unknown config is not ready config.
                    decision.rejected.append({
                        "provider": spec.id, "model": "*",
                        "reason": "config: config_check_failed: "
                                  "configuration could not be "
                                  f"verified ({type(exc).__name__})"})
                    continue
            else:
                _config_check = getattr(
                    self.registry, "config_error", None)
                if callable(_config_check):
                    try:
                        _config_error = _config_check(spec.id)
                        _config_known = True
                    except Exception as exc:
                        decision.rejected.append({
                            "provider": spec.id, "model": "*",
                            "reason": "config: "
                                      "config_check_failed: "
                                      "configuration could not "
                                      "be verified "
                                      f"({type(exc).__name__})"})
                        continue
            if _config_error is not None:
                decision.rejected.append({
                    "provider": spec.id, "model": "*",
                    "reason": "config: "
                              f"{_config_error.code}: "
                              f"{_config_error}"})
                continue
            # 2. privacy gate
            if _privacy_ok is None:
                _privacy_ok = self.registry.privacy_allows(
                    spec.id, request.sensitivity)
            if not _privacy_ok:
                decision.rejected.append({
                    "provider": spec.id, "model": "*",
                    "reason": f"privacy: {request.sensitivity.value} "
                              f"data not allowed on "
                              f"{spec.privacy.value} provider"})
                continue
            presence = _presence_map.get(spec.id) \
                if isinstance(_presence_map, dict) else None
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
            _has_key_checked = getattr(
                self.vault, "has_key_checked", None) \
                if "has_key" not in getattr(
                    self.vault, "__dict__", {}) else None
            if spec.needs_key is not False and (
                    _has_key_checked(spec.id, _config_error)
                    if _config_known
                    and callable(_has_key_checked)
                    else self.vault.has_key(spec.id)
            ) is not True:
                decision.rejected.append({
                    "provider": spec.id, "model": "*",
                    "reason": "no key saved"})
                continue
            if pin_model:
                if ("free_suffix_models" in spec.quirks
                        or provider_identity_has(
                            "openrouter", spec.id, spec.name,
                            spec.base_url)) and not \
                        is_free_model_id(pin_model):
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
            _or_identity = provider_identity_has(
                "openrouter", spec.id, spec.name,
                spec.base_url)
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
                # Catalogue mutants never become candidates:
                # a groq model, a paid id on a free-suffix
                # provider, or a non-deny model on a deny
                # provider is refused at decision time, not
                # discovered after quota was reserved.
                if model_id_is_groq(model.id):
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": "groq model refused"})
                    continue
                if ("free_suffix_models" in spec.quirks
                        or _or_identity) and not \
                        is_free_model_id(model.id):
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": "non-free model refused "
                                  "(:free guard)"})
                    continue
                if ("data_collection_deny" in spec.quirks
                        or _or_identity) and \
                        model.deny_compatible is not True:
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": "model not deny-compatible; "
                                  "data_collection=deny kept"})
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
                blocked = _blocked(spec.id, model.id)
                if blocked:
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": f"lifecycle: {blocked}"})
                    continue
                if _quota_snapshot is None \
                        and callable(_snapshot_fn):
                    _quota_snapshot = _snapshot_fn(
                        [sp for sp in _specs
                         if _provider_matches(sp.id)],
                        now=now)
                if _quota_snapshot is not None:
                    headroom, why = _quota_snapshot.headroom(
                        spec, request.role,
                        est_tokens=request.est_context_tokens,
                        model_id=model.id)
                else:
                    headroom, why = self.ledger.headroom(
                        spec, request.role,
                        est_tokens=request.est_context_tokens,
                        model_id=model.id, now=now)
                if headroom is not True:
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": f"quota: {why}"})
                    continue
                _health = self.health.health(
                    spec.id, model.id)
                _candidate_latency[(spec.id, model.id)] = \
                    _health_latency(_health)
                candidates.append(self._score(
                    spec, model, request, pins, now,
                    quota_snapshot=_quota_snapshot,
                    health=_health))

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
            _candidate_latency.get(
                (c.provider, c.model),
                _health_latency(self.health.health(
                    c.provider, c.model))),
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

    def _chain_snapshot(self, role: Role) -> list:
        snapshot = getattr(self.lifecycle, "chain_snapshot", None)
        if callable(snapshot):
            return list(snapshot(role))
        return list(self.lifecycle.chains.get(role, []))

    def _pins(self, role: Role, blocked=None) -> set:
        if blocked is None:
            def blocked(provider, model):
                return self._lifecycle_blocked(
                    role, provider, model)
        return {e.key() for e in self._chain_snapshot(role)
                if e.pinned is True
                and not blocked(e.provider, e.model)}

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
               for e in self._chain_snapshot(role)):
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
               now: float, quota_snapshot=None,
               health=None) -> Candidate:
        if health is None:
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
            quota_snapshot.scarcity(spec, model_id=model.id)
            if quota_snapshot is not None
            else self.ledger.scarcity(
                spec, now, model_id=model.id),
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
            # Say why candidates were refused (context /
            # privacy / quota / pin), not just that routing
            # found nothing: "add a key" is the wrong fix for
            # an over-context prompt.
            reasons = "; ".join(
                f"{r['provider']}/{r['model']}: {r['reason']}"
                for r in decision.rejected[:3]
                if isinstance(r, dict) and r.get("reason"))
            if reasons:
                label = "pinned route rejected" if (
                    request.pinned_provider
                    or request.pinned_model) else "rejected"
                text += f"; {label}: {reasons}"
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
        request = _with_actual_context(request, messages, tools)
        request = _upgrade_for_secret(request, messages, tools)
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
                if index > 0:
                    # Fallback success is never silent: detail
                    # names the primary failure and who answered,
                    # not only the used_fallback flag.
                    detail = (
                        f"primary {attempts[0].provider}/"
                        f"{attempts[0].model} failed"
                        + (f" ({primary_error_kind})"
                           if primary_error_kind else "")
                        + f"; answered via {candidate.provider}/"
                          f"{candidate.model} fallback instead.")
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
        request = _with_actual_context(request, messages)
        request = _upgrade_for_secret(request, messages)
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
            quota_token, quota_refused = self._reserve_quota(
                spec, candidate, request, now)
            if quota_refused:
                semaphore.release()
                breaker.release_probe()
                last = "quota reservation refused"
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
                    from friday.router.adapter import \
                        _clean_answer_text
                    delta = _clean_answer_text(delta)
                    if not delta:
                        continue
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
                    self._release_quota(quota_token)
                    raise
                last = self._record_stream_failure(
                    spec, candidate, request, exc,
                    latency_s=time.monotonic() - started, now=now)
                self._release_quota(quota_token)
                continue
            finally:
                semaphore.release()
                # Consumer abandonment (GeneratorExit at a
                # yield) and bookkeeping failures land here
                # too: the reservation and half-open probe
                # must never leak until the stale prune.
                # Release is idempotent (token delete).
                self._release_quota(quota_token)
                breaker.release_probe()
            if not yielded or not "".join(yielded).strip():
                last = self._record_stream_failure(
                    spec, candidate, request,
                    RuntimeError("empty stream"),
                    latency_s=time.monotonic() - started, now=now,
                    empty=True)
                self._release_quota(quota_token)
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
            self._release_quota(quota_token)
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

    def _reserve_quota(self, spec, candidate, request, now):
        # (token, refused): token None + refused False means the
        # ledger has no reservation support (test doubles).
        reserve = getattr(self.ledger, "reserve", None)
        if not callable(reserve):
            return None, False
        try:
            token = reserve(
                spec, request.role,
                est_tokens=request.est_context_tokens,
                model_id=candidate.model, now=now)
        except Exception as exc:  # noqa: BLE001
            self.last_bookkeeping_error = type(exc).__name__
            return None, True
        return token, token is None

    def _release_quota(self, token) -> None:
        release = getattr(self.ledger, "release_reservation", None)
        if token is not None and callable(release):
            try:
                release(token)
            except Exception as exc:  # noqa: BLE001
                self.last_bookkeeping_error = type(exc).__name__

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
        quota_token, quota_refused = self._reserve_quota(
            spec, candidate, request, now)
        if quota_refused:
            semaphore.release()
            breaker.release_probe()
            return ChatResult(ok=False, status=0,
                              error_kind="quota",
                              detail="quota reservation refused: "
                                     "concurrent attempts hold "
                                     "the remaining quota")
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
        except BaseException:
            # Cancel/interrupt is not a transport failure to
            # swallow, but it must not leak the quota
            # reservation or the half-open probe either.
            self._release_quota(quota_token)
            breaker.release_probe()
            raise
        finally:
            semaphore.release()
        # Router choke-point revalidation (adapter output is
        # not trusted shape): unoffered/named-mismatch tool
        # calls and non-object structured output fail the
        # attempt so routing falls back, never executes.
        if isinstance(result, ChatResult) and result.ok:
            from friday.router.adapter import tool_calls_allowed
            if result.tool_calls and not tool_calls_allowed(
                    result.tool_calls, tools, tool_choice):
                result.ok = False
                result.tool_json_valid = False
                result.error_kind = "malformed_tool_call"
                result.detail = ("tool call for a tool that "
                                 "was not offered")
            elif structured and result.text.strip() \
                    and not result.tool_calls:
                from friday.router.adapter import (
                    _json_depth_ok, parse_strict_json)
                try:
                    shape = parse_strict_json(result.text.strip())
                except (ValueError, TypeError, RecursionError):
                    shape = None
                if isinstance(shape, dict) \
                        and not _json_depth_ok(shape):
                    shape = None
                if not isinstance(shape, dict):
                    result.ok = False
                    result.error_kind = "malformed_structured"
                    result.detail = ("structured output was "
                                     "not a JSON object")
        try:
            return self._finish_attempt(
                spec, candidate, request, result, quota_token,
                breaker, now)
        finally:
            # classify/sanitize/bookkeeping failure must not
            # leak the reservation either (idempotent).
            self._release_quota(quota_token)

    def _finish_attempt(self, spec, candidate, request, result,
                        quota_token, breaker, now) -> ChatResult:
        result = _sanitize_chat_result(result)
        # Deadline honesty: a slow success past deadline counts as a
        # miss for health purposes but is still returned if usable.
        error = classify_error(
            result.status, result.headers,
            detail=result.detail,
            empty=(result.status == 200 and not result.ok),
            tool_valid=result.tool_json_valid, now=now)
        # A 200 carrying refusal/truncation/reroute/malformed
        # evidence has a precise adapter kind; classifying by
        # status alone overwrote it with "ok"/"empty" and the
        # breaker then counted a policy refusal as an outage.
        _adapter_kind = result.error_kind \
            if isinstance(result.error_kind, str) else ""
        if result.status == 200 and not result.ok \
                and _adapter_kind in (
                    "provider_refusal", "incomplete",
                    "silent_reroute", "provider_error",
                    "malformed_tool_call", "malformed_structured",
                    "malformed_response", "oversized_response"):
            from friday.router.lifecycle import ErrorClass
            error = ErrorClass(_adapter_kind,
                               "breaker_and_fallback")
        result.error_kind = error.kind if not result.ok else ""
        # Bookkeeping must never lose a landed result: an
        # exception here propagated to the caller, who could
        # retry and duplicate the provider call (quota burn).
        try:
            # Every request that left counts (strip-retry = 2):
            # earlier requests are failed attempts, tokens are
            # recorded once on the final result.
            requests_made = result.requests_made \
                if isinstance(getattr(result, "requests_made", 1),
                              int) \
                and not isinstance(result.requests_made, bool) \
                else 1
            for _ in range(max(0, min(requests_made, 8) - 1)):
                self.ledger.record(
                    spec, candidate.model, request.role,
                    ok=False, now=now)
            self.ledger.record(spec, candidate.model, request.role,
                               ok=result.ok,
                               tokens_in=result.tokens_in,
                               tokens_out=result.tokens_out, now=now)
        except Exception as exc:  # noqa: BLE001
            self.last_bookkeeping_error = type(exc).__name__
        finally:
            self._release_quota(quota_token)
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
    from friday.router.adapter import _clean_answer_text
    result.text = _clean_answer_text(text[:1000000])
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
    requests_made = getattr(result, "requests_made", 1)
    result.requests_made = max(1, min(requests_made, 8)) \
        if isinstance(requests_made, int) \
        and not isinstance(requests_made, bool) else 1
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
