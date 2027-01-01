"""Big-AI escalation + memory bridge (slice 8).

JARVIS escalates to a big AI (ChatGPT / Claude / Gemini via
their sanctioned vendor CLIs) ONLY when its own models realistically cannot do
the task: image/video generation it lacks, critical reasoning well
above its own ceiling, long research beyond its context/source
budget, or code beyond local ability. Everything else stays home:
escalation costs latency, quota and privacy, so the assessment is
threshold-based, cost/latency aware, and always gives an honest
reason either way.

Delegation is the sanctioned CLI handoff, never consumer-web GUI
automation and never a connector/API: an adapter receives a
minimal, privacy-filtered prompt packet and runs the vendor CLI
already signed in by the user. There is no Muse/meta.ai lane (no
sanctioned CLI exists for it), so it is not listed as a service.
Tests use fakes; no real login happens here. If sign-in
is needed the state is reported explicitly (flagged for a WhatsApp
message to the user) and the fallback chain tries the next big AI;
the result is never blank. Results are verified before JARVIS
takes over and continues the original task, and facts/results land
in the memory bridge with provenance.
"""
from __future__ import annotations

import hashlib

from friday.verdict import is_finite as _is_finite

import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence
from friday.exc_note import exc_note

KINDS = ("image_gen", "video_gen", "critical_reasoning",
         "long_research", "code", "general")
SENSITIVITIES = ("public", "personal", "secret")
# Personal-class spellings, one source: assess() normalises
# private/confidential to personal and build_packet() drops
# their context, so every consent gate (panel confirm_personal
# included) must read the same set -- a gate listing only
# personal/private let a "confidential" goal leave unconfirmed.
PERSONAL_SENSITIVITIES = frozenset(
    {"personal", "private", "confidential"})


def is_personal_sensitivity(value) -> bool:
    return isinstance(value, str) and \
        value.strip().lower() in PERSONAL_SENSITIVITIES


def _num(value, default=0.0, lo=None, hi=None):
    """Finite real number (never bool/str/NaN/inf), else default."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        value = float(value)
    except OverflowError:  # huge int is corrupt, not a crash
        return default
    if not _is_finite(value):
        return default
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def _score(value) -> int:
    return int(_num(value, 0.0, 0, 100))

# ---------------------------------------------------------------- services
@dataclass(frozen=True)
class BigAIService:
    id: str
    name: str
    url: str
    strengths: Dict[str, int]          # kind -> 0..100
    sign_in_hint: str
    typical_latency_s: float = 60.0

    def strength(self, kind: str) -> int:
        strengths = self.strengths if isinstance(self.strengths, dict) else {}
        return _score(strengths.get(kind, strengths.get("general", 50)))


SERVICES: Dict[str, BigAIService] = {
    "chatgpt": BigAIService(
        "chatgpt", "ChatGPT", "https://chatgpt.com",
        {"image_gen": 95, "video_gen": 70, "critical_reasoning": 92,
         "long_research": 90, "code": 90, "general": 90},
        "Sign in to the Codex CLI (ChatGPT) on this machine", 75.0),
    "claude": BigAIService(
        "claude", "Claude", "https://claude.ai",
        {"image_gen": 20, "video_gen": 10, "critical_reasoning": 95,
         "long_research": 88, "code": 96, "general": 92},
        "Sign in to the Claude CLI on this machine", 70.0),
    "gemini": BigAIService(
        "gemini", "Gemini", "https://gemini.google.com",
        {"image_gen": 90, "video_gen": 95, "critical_reasoning": 88,
         "long_research": 94, "code": 85, "general": 88},
        "Sign in to the Gemini CLI on this machine",
        65.0),
}


# ---------------------------------------------------------------- assessment
@dataclass
class OwnCapabilities:
    """What JARVIS's own (local + free-tier) models can realistically do."""
    image_gen: bool = False
    image_quality: int = 0             # 0..100 if image_gen
    video_gen: bool = False
    video_quality: int = 0
    reasoning_score: int = 65          # 0..100 ceiling
    code_score: int = 65
    max_context_tokens: int = 128_000
    max_research_sources: int = 12
    local_available: bool = True       # offline-capable local model
    cloud_available: bool = True       # free-tier APIs reachable
    typical_latency_s: float = 8.0

    @property
    def any_available(self) -> bool:
        return self.local_available is True or \
            self.cloud_available is True


@dataclass
class ContextItem:
    label: str
    text: str
    sensitivity: str = "public"        # public | personal | secret
    relevance: float = 0.5             # 0..1, packet keeps most relevant


@dataclass
class EscalationRequest:
    goal: str
    kind: str = "general"
    difficulty: int = 50               # 0..100 honest estimate
    quality_needed: int = 70           # for image/video
    context_tokens: int = 4_000
    sources_needed: int = 0
    stakes: str = "normal"             # low | normal | high | critical
    deadline_s: float = 600.0
    sensitivity: str = "public"
    context: List[ContextItem] = field(default_factory=list)
    expected_output: str = ""
    verify_terms: List[str] = field(default_factory=list)
    continuation: str = ""             # what JARVIS does with the result
    user_forced: bool = False          # user explicitly asked for big AI


@dataclass
class Assessment:
    escalate: bool
    reason: str
    own_score: int = 0
    margin: int = 0
    estimated_own_latency_s: float = 0.0
    estimated_big_latency_s: float = 0.0
    impossible_locally: bool = False

    def to_dict(self) -> dict:
        return {"escalate": self.escalate is True,
                "reason": redact(self.reason)[:500]
                if isinstance(self.reason, str) else "",
                "own_score": _score(self.own_score),
                "margin": int(_num(self.margin, 0, -100, 100)),
                "estimated_own_latency_s": _num(
                    self.estimated_own_latency_s, 0, 0, 86400),
                "estimated_big_latency_s": _num(
                    self.estimated_big_latency_s, 0, 0, 86400),
                "impossible_locally": self.impossible_locally is True}


# Thresholds: escalate only on a real gap, not a marginal one.
REASONING_MARGIN = 12
CODE_MARGIN = 12
REASONING_FLOOR = 72
CODE_FLOOR = 75


def assess(req: EscalationRequest,
           own: Optional[OwnCapabilities] = None) -> Assessment:
    # Sanitisation happens on copies: assess() must never
    # mutate the caller's request/capabilities (a normalised
    # sensitivity or coerced flag written back would change
    # what later layers believe the caller asked for).
    from dataclasses import replace as _replace
    if isinstance(req, EscalationRequest):
        req = _replace(
            req,
            context=list(req.context)
            if isinstance(req.context, list) else req.context,
            verify_terms=list(req.verify_terms)
            if isinstance(req.verify_terms, list)
            else req.verify_terms)
    own = _replace(own) if isinstance(
        own, OwnCapabilities) else OwnCapabilities()
    # Sanitise capability claims: only real True / finite scores count.
    own.image_gen = own.image_gen is True
    own.video_gen = own.video_gen is True
    own.local_available = own.local_available is True
    own.cloud_available = own.cloud_available is True
    own.image_quality = _score(own.image_quality)
    own.video_quality = _score(own.video_quality)
    own.reasoning_score = _score(own.reasoning_score)
    own.code_score = _score(own.code_score)
    own.max_context_tokens = int(_num(own.max_context_tokens, 0, 0, 10 ** 9))
    own.max_research_sources = int(_num(own.max_research_sources, 0, 0, 100000))
    own.typical_latency_s = _num(own.typical_latency_s, 8.0, 0, 86400)
    req.user_forced = req.user_forced is True
    if req.kind not in KINDS:
        raise ValueError("unknown escalation kind")
    req.sensitivity = str(req.sensitivity).strip().lower()
    if req.sensitivity in ("private", "confidential"):
        req.sensitivity = "personal"
    if req.sensitivity not in SENSITIVITIES:
        # Unknown = treat as secret (fail closed), never public.
        req.sensitivity = "secret"
    if req.stakes not in ("low", "normal", "high", "critical"):
        raise ValueError("unknown stakes")
    for name, value in (("difficulty", req.difficulty),
                        ("quality_needed", req.quality_needed)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not _is_finite(value) \
                or not 0 <= value <= 100:
            raise ValueError(f"{name} must be 0..100")
    for name in ("context_tokens", "sources_needed", "deadline_s"):
        value = getattr(req, name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not _is_finite(value):
            raise ValueError(f"{name} must be a finite number")
    if req.context_tokens < 0 or req.sources_needed < 0 \
            or req.deadline_s <= 0 or req.deadline_s > 86400:
        raise ValueError("context/sources/deadline must be positive")
    if not isinstance(req.goal, str) or not req.goal.strip():
        raise ValueError("goal must not be empty")
    big_latency = min(s.typical_latency_s for s in SERVICES.values())
    base = dict(estimated_own_latency_s=own.typical_latency_s,
                estimated_big_latency_s=big_latency)
    if req.sensitivity == "secret":
        # Secret data never leaves the machine, forced or not.
        return Assessment(
            False, "secret sensitivity: never escalated to a big AI; "
            "handled locally only or refused honestly", **base)
    if req.deadline_s < big_latency and not req.user_forced:
        return Assessment(
            False, f"deadline {req.deadline_s:.0f}s is below typical "
            f"big-AI latency {big_latency:.0f}s; own models or an "
            "honest miss, not a doomed escalation", **base)
    if req.user_forced:
        return Assessment(True, "you explicitly asked for a big AI",
                          impossible_locally=False, **base)
    if not own.any_available:
        if req.kind == "general" and req.difficulty < 50:
            # A simple question with no model keyed is an honest
            # no-model/memory answer, not a big-AI escalation.
            return Assessment(
                False, "no own model keyed/detected yet, but this "
                "is simple: answer from memory/routines or say "
                "no model route honestly; escalation would be "
                "disproportionate", **base)
        return Assessment(
            True, "own models are unavailable (offline and no local "
            "model), so a big AI is the only route if reachable",
            impossible_locally=True, **base)
    if req.kind == "image_gen":
        if not own.image_gen:
            return Assessment(True, "own models cannot generate images",
                              own_score=0, impossible_locally=True, **base)
        if own.image_quality + 10 < req.quality_needed:
            return Assessment(
                True, f"own image quality {own.image_quality} is well "
                f"below the {req.quality_needed} this needs",
                own_score=own.image_quality, **base)
        return Assessment(False, "own image generation is good enough; "
                          "escalating would only add latency",
                          own_score=own.image_quality, **base)
    if req.kind == "video_gen":
        if not own.video_gen:
            return Assessment(True, "own models cannot generate video",
                              own_score=0, impossible_locally=True, **base)
        if own.video_quality + 10 < req.quality_needed:
            return Assessment(
                True, f"own video quality {own.video_quality} is well "
                f"below the {req.quality_needed} this needs",
                own_score=own.video_quality, **base)
        return Assessment(False, "own video generation is good enough",
                          own_score=own.video_quality, **base)
    if req.kind == "critical_reasoning":
        gap = req.difficulty - own.reasoning_score
        if req.difficulty >= REASONING_FLOOR and gap > REASONING_MARGIN:
            if req.stakes == "low":
                return Assessment(
                    False, "hard, but low stakes: own model answer is "
                    "proportionate and far faster",
                    own_score=own.reasoning_score, margin=gap, **base)
            return Assessment(
                True, f"critical reasoning difficulty {req.difficulty} "
                f"is {gap} points above own ceiling "
                f"{own.reasoning_score}; own answer would be a guess",
                own_score=own.reasoning_score, margin=gap, **base)
        return Assessment(
            False, f"own reasoning ceiling {own.reasoning_score} "
            f"covers difficulty {req.difficulty}; no escalation needed",
            own_score=own.reasoning_score, margin=gap, **base)
    if req.kind == "code":
        gap = req.difficulty - own.code_score
        if req.difficulty >= CODE_FLOOR and gap > CODE_MARGIN:
            return Assessment(
                True, f"code difficulty {req.difficulty} is {gap} "
                f"points above own coding ceiling {own.code_score}",
                own_score=own.code_score, margin=gap, **base)
        return Assessment(
            False, f"own coding ceiling {own.code_score} covers "
            f"difficulty {req.difficulty}",
            own_score=own.code_score, margin=gap, **base)
    if req.kind == "long_research":
        over_ctx = req.context_tokens > own.max_context_tokens
        over_src = req.sources_needed > own.max_research_sources
        if over_ctx or over_src:
            why = []
            if over_ctx:
                why.append(f"context {req.context_tokens} tokens "
                           f"exceeds own {own.max_context_tokens}")
            if over_src:
                why.append(f"{req.sources_needed} sources needed, own "
                           f"budget is {own.max_research_sources}")
            return Assessment(True, "long research beyond own budget: "
                              + "; ".join(why), **base)
        return Assessment(False, "research fits own context/source "
                          "budget; own models can do this", **base)
    # general
    gap = req.difficulty - max(own.reasoning_score, own.code_score)
    if req.difficulty >= 85 and gap > 15 and req.stakes in (
            "high", "critical"):
        return Assessment(True, f"general task difficulty "
                          f"{req.difficulty} at {req.stakes} stakes is "
                          "beyond own ceiling", margin=gap, **base)
    return Assessment(False, "own models can realistically do this; "
                      "escalation would waste time and quota",
                      margin=gap, **base)


def service_order(kind: str,
                  health: Optional[Dict[str, str]] = None,
                  preferred: Optional[Sequence[str]] = None) -> List[str]:
    """Fallback chain: strongest for the kind first, down/sign-in last."""
    health = health if isinstance(health, dict) else {}
    if isinstance(preferred, str):
        preferred = [preferred]
    raw_preferred = list(preferred)[:20] if isinstance(
        preferred, (list, tuple)) else []
    ids = []
    for sid in raw_preferred:
        if isinstance(sid, str) and sid in SERVICES \
                and sid not in ids:
            ids.append(sid)
    for sid in SERVICES:
        if sid not in ids:
            ids.append(sid)
    penalty = {"ok": 0, "unknown": 5, "slow": 25,
               "sign_in_needed": 60, "down": 100}
    def _penalty(sid):
        value = health.get(sid, "unknown")
        return penalty.get(value, 5) if isinstance(value, str) else 5
    return sorted(ids, key=lambda sid: (
        _penalty(sid) - SERVICES[sid].strength(kind)))


# ---------------------------------------------------------------- privacy
# Credential redaction delegates to the canonical
# friday.secrets_text policy (deep-gaps C): this module's old
# private pattern list leaked plural/compound labels
# (passwords/api_keys/ssh_key_data) and leet labels
# (p455w0rd/t0ken) that the canonical lane already judged,
# and its label pattern masked benign state words the
# canonical lane keeps ("password is important").
# secrets_text imports only friday.re_gate, so the lazy
# import below cannot cycle back into escalation.
# What stays local is only what canonical policy does not
# own: escalation packets also strip email/phone PII, a
# bare 6-digit code before its label, and credential
# prefixes glued to other characters (xxxxsk-...), which
# boundary-based canonical shapes miss.
_EXTRA_PATTERNS = [
    (re.compile(r"(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}"
                r"|AKIA[0-9A-Z]{12,}|xox[baprs]-[A-Za-z0-9-]{8,}"
                r"|nvapi-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,}"
                r"|hf_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9_-]{12,}"
                r"|npm_[A-Za-z0-9]{16,}|pypi-[A-Za-z0-9_-]{16,}"
                r"|xai-[A-Za-z0-9]{16,}|pplx-[A-Za-z0-9]{16,}"
                r"|dop_v1_[a-f0-9]{32,}|shpat_[a-f0-9]{16,}"
                r"|sq0atp-[A-Za-z0-9_-]{16,}|ya29\.[A-Za-z0-9_-]{16,})"),
     "[redacted-key]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
     "[redacted-email]"),
    # A phone stands alone (space/colon/paren before it);
    # a 10-digit run glued into a filename/identifier token
    # ("profiles.corrupt-<ts>-<rand>", "backup-<ts>.zip") is
    # that artifact's name, not a phone.  Labelled glued
    # forms ("phone-<number>") are caught by canonical
    # policy below.
    (re.compile(r"(?<![0-9A-Za-z._\-/\\])"
                r"(?:\+?\d{1,3}[\s-]?)?\d{10}"
                r"(?!\d)(?![-.]\d)"),
     "[redacted-phone]"),
    (re.compile(r"(?i)\b\d{6}\b(?=\s*(?:is your|otp|code))"),
     "[redacted-code]"),
]
_FORBIDDEN_WORDS = ()  # redacted forms are safe to send


_SECRET_KEY_PARTS = ("password", "passwd", "secret", "token", "api_key",
                     "apikey", "private_key", "credential", "authorization",
                     "cookie", "session_id", "otp", "cvv", "pin", "auth",
                     "bearer", "passphrase", "pwd")


def _is_secret_key(key: Any) -> bool:
    from friday.secrets_text import is_secret_key, secret_key_by_parts
    return is_secret_key(key) or secret_key_by_parts(
        key, _SECRET_KEY_PARTS)


def redact(text: str, *,
           keep_code_word_values: bool = False) -> str:
    if not isinstance(text, str):
        return ""
    # Redact BEFORE truncating (bounded window past the cap):
    # truncating first cuts a secret token straddling the cap in
    # half and leaks the prefix no pattern recognises.
    # Local email/phone/glued extras first (their
    # [redacted-key]/[redacted-email] placeholders are the
    # established packet spelling), then canonical
    # credential policy for everything else.
    from friday.secrets_text import redact as _canonical_redact
    out = text[:200000 + 1024]
    for pattern, repl in _EXTRA_PATTERNS:
        out = pattern.sub(repl, out)
    out = _canonical_redact(
        out, keep_code_word_values=keep_code_word_values)
    # Established packet spelling for a labelled credential
    # is label=[redacted], whatever separator the goal used
    # ("password is hunter2secret" -> "password=[redacted]").
    out = re.sub(
        r"(?i)\b(?P<label>[A-Za-z0-9_-]*"
        r"(?:password|passwd|passcode|passphrase|secret|"
        r"token|otp|pin|cvv|cvc|api[_-]?key|credential)"
        r"[A-Za-z0-9_-]*)\s*(?:is|hai|:|=)\s*\[redacted\]",
        r"\g<label>=[redacted]", out)
    # Spaced/cookie/session label frames the compound lane
    # above cannot spell (suite19); only fires once the
    # value is already [redacted], so benign frames stay.
    out = re.sub(
        r"(?i)\b(api key|session id|cookie)\b"
        r"\s*(?:is|hai|[:=])\s*\[redacted\]",
        r"\1=[redacted]", out)
    out = out[:200000]
    if len(text) > 200000 and out and not out[-1].isspace():
        tail = out.rsplit(None, 1)[-1]
        if any(ch.isdigit() for ch in tail) or \
                any(ch in tail for ch in "-_=/+:@["):
            out = out[:len(out) - len(tail)].rstrip()
    return out


def leak_scan(text: str,
              forbidden: Sequence[str] = ()) -> List[str]:
    """Return leak descriptions; empty means the packet is clean."""
    leaks = []
    if not isinstance(text, str):
        return ["non-text packet"]
    if len(text) > 200000:
        return ["packet too large to leak-scan fully"]
    if forbidden is not None and not isinstance(
            forbidden, (list, tuple, set, frozenset, str)):
        return ["forbidden list malformed"]
    if isinstance(forbidden, (list, tuple, set, frozenset)) \
            and len(forbidden) > 100:
        return ["forbidden list too large to scan fully"]
    # Same canonical judgement redact() delegates to, so a
    # plural/compound/leet label leak_scan once missed is
    # flagged here and a benign frame redact() kept is not.
    from friday.secrets_text import contains_secret
    if contains_secret(text):
        leaks.append("secret-like pattern: canonical")
    # Broken frames canonical policy misses: a secret tail
    # after a credential placeholder, or a raw reversed /
    # use-as frame.  Assignment mentions and topic frames
    # stay clean (see _credential_residual).
    if _credential_residual(text):
        leaks.append("secret-like pattern: credential residual")
    for pattern, _ in _EXTRA_PATTERNS:
        for match in pattern.finditer(text):
            match = match.group(0)
            token = match if isinstance(match, str) else match[0]
            if "redacted" not in str(token):
                leaks.append(f"secret-like pattern: {pattern.pattern[:40]}")
                break
    lowered = text.lower()
    for word in _FORBIDDEN_WORDS:
        if word in lowered:
            leaks.append(f"forbidden phrase: {word}")
    if isinstance(forbidden, str):
        forbidden = (forbidden,)
    for item in list(forbidden)[:100]:
        if not isinstance(item, str) or not item:
            leaks.append("forbidden entry malformed")
        elif item.lower() in lowered:
            leaks.append("forbidden substring present")
    return leaks


@dataclass
class PromptPacket:
    service: str
    prompt: str
    goal: str
    kind: str
    expected_output: str
    verify_terms: List[str]
    context_labels: List[str]
    dropped: List[str]                 # what privacy filter removed
    packet_hash: str

    def to_dict(self) -> dict:
        # Cleaned copy: mutated fields must not leak secrets, and
        # returned lists must not alias the packet's own lists.
        def _text(value, limit):
            return _packet_text(value, limit=limit) \
                if isinstance(value, str) else ""

        def _list(value, limit=200):
            items = value if isinstance(value, (list, tuple)) else []
            return [t for t in (
                _packet_text(v, limit=500)
                for v in list(items)[:limit]
                if isinstance(v, str)) if t]
        return {
            "service": _text(self.service, 128),
            "prompt": _text(self.prompt, 200000),
            "goal": _packet_text(
                self.goal, keep_placeholder=True, limit=4000)
            if isinstance(self.goal, str) else "",
            "kind": _text(self.kind, 128),
            "expected_output": _text(self.expected_output, 1000),
            "verify_terms": _list(self.verify_terms, 50),
            "context_labels": _list(self.context_labels),
            "dropped": _list(self.dropped),
            "packet_hash": _text(self.packet_hash, 128),
        }


# Credential-assignment mentions in packet-bound text.
#
# Live 2026-12-29 prod2-c: a packet goal retaining "my code
# word is [redacted] and password=[redacted]" made the model
# refuse the whole task over credentials it was never meant
# to see, and revealed that secrets exist at all.  The value
# was already redacted; the mention itself is the derailer.
# So packet text excises the assignment mention and keeps
# the surrounding topic ("fix bug, password is X" -> "fix
# bug").  redact() itself still spells label=[redacted];
# only the external packet drops the mention.
#
# Suite35 fix-A: the old clause-drop only recognised a few
# label+connector spellings, so compound/plural/leet labels,
# bare juxtaposition ("mera password [redacted] hai"),
# reversed frames and every non-goal packet field retained
# the mention -- and broken frames where redact() ate the
# connector/descriptor word ("password equals X" ->
# "password [redacted] X", "secret phrase is X" keeping the
# phrase tail) retained the secret itself while leak_scan
# stayed clean.  The scrub below therefore treats words
# after a credential placeholder in the same clause as
# suspect residual unless they plainly continue the topic,
# and fail-closed excises to the clause end.  Topic frames
# where redact() ate a concept word ("explain password
# [redacted] and salting", "explain private key
# [redacted]") keep their clause: the credential noun is
# the topic there, not an assignment.
_CRED_LABEL_CORE = (
    r"(?:code\s*words?|codewords?|sanket\s+(?:shabd|code)|"
    r"secret\s+phrase|seed\s+phrase|recovery\s+phrase|"
    r"pass\s+phrase|private\s+key|secret\s+key|access\s+key|"
    r"encryption\s+key|ssh\s+key|api[\s_-]?keys?|"
    r"access\s+token|auth\s+token|bearer\s+token|"
    r"session\s+(?:cookie|id|token)|client\s+secret|"
    r"locker\s+code|tijori\s+code|verification\s+code|"
    r"security\s+code|p[a4][s5][s5]w[o0]rds?|passwd|passcode|"
    r"passphrase|pwd|s[e3]crets?|t[o0]kens?|otp|pin|cvv|"
    r"cvc|credentials?|cookie|bearer|authorization|key|"
    r"पासवर्ड|टोकन|ओटीपी|पिन|सीक्रेट)")
# Compound labels (client_secret, ssh_key_data, api_keys)
# and camelCase (authToken) count; a label glued inside a
# longer word (monkey, tokenizer) does not.
_CRED_LABEL = (
    r"(?<![A-Za-z0-9_-])(?:[A-Za-z0-9]+[_-])*"
    + _CRED_LABEL_CORE
    + r"s?(?:[_-][A-Za-z0-9]+)*(?![A-Za-z0-9_-])"
    r"|(?<![A-Za-z0-9_-])[a-z]+"
    r"(?:Token|Secret|Password|Passphrase|Credential|Key)s?"
    r"(?![A-Za-z0-9_-])")
_CRED_LABEL_RE = re.compile(_CRED_LABEL, re.IGNORECASE)
_PLACEHOLDER_RE = re.compile(
    r"\[redacted(?:-(?:key|code))?\]")
_COPULA = {"is", "hai", "hain", "ahe", "aahe",
           "है", "हैं", "आहे"}
_TOPIC_WORDS = {
    "explain", "describe", "summarise", "summarize", "tell",
    "show", "teach", "discuss", "compare", "define", "how",
    "what", "why", "when", "where", "which", "samjhao",
    "batao", "fix", "debug", "help", "write", "create",
    "generate", "translate", "analyse", "analyze", "review",
    "check", "list", "give", "provide", "make", "build",
    "design", "implement", "solve", "calculate", "find",
    "search", "research", "draft", "plan", "remind",
    "please", "then", "phir", "also"}
_STATE_WORDS = {
    "correct", "wrong", "important", "missing", "galat",
    "sahi", "expired", "invalid", "empty", "changed",
    "reset", "forgot", "required", "pending", "failed"}
_FILLER_WORDS = _TOPIC_WORDS | _STATE_WORDS | {
    "my", "mera", "meri", "mere", "the", "a", "an", "our",
    "your", "his", "her", "their", "and", "or", "aur",
    "ani", "where", "when", "with", "for", "to", "of",
    "on", "about", "note", "notes", "using", "use", "used",
    "as", "in", "at", "by", "from", "this", "that", "it",
    "its", "is", "hai", "hain", "ahe", "aahe", "है", "हैं",
    "आहे", "मेरा", "मेरी", "मेरे", "task", "return",
    "context", "general", "kya", "kay"}
_PHRASE_LABEL_WORDS = ("phrase", "passphrase", "code word",
                       "codeword", "sanket")


def _words(text: str):
    return [w.strip(".,;:!?()[]{}\"'“”‘’").lower()
            for w in text.split() if w.strip(".,;:!?()[]{}\"'“”‘’")]


def _secret_like(word: str) -> bool:
    token = word.strip(".,;:!?()[]{}\"'“”‘’")
    if any(c.isdigit() for c in token) and (
            any(c.isalpha() for c in token)
            or len([c for c in token if c.isdigit()]) >= 4):
        return True
    return len(token) >= 16 and any(c.isalpha() for c in token)


def _clause_bounds(text: str, start: int, end: int):
    left = max(text.rfind(c, 0, start)
               for c in ",;.!?\n") + 1
    rights = [i for i in (text.find(c, end)
                          for c in ",;.!?\n") if i != -1]
    return left, (min(rights) if rights else len(text))


def _mention_action(text: str):
    """First actionable credential mention in redacted text.

    Returns (start, end, label, residual) -- excise
    text[start:end]; residual means words after the
    placeholder may be the secret tail, so end is the
    clause end -- or None when only topic frames remain.
    """
    for ph in _PLACEHOLDER_RE.finditer(text):
        left, right = _clause_bounds(text, ph.start(), ph.end())
        clause = text[left:right]
        rel = ph.start() - left
        # Reversed: "[redacted] is my password" / hai tail.
        after = clause[rel + len(ph.group(0)):]
        rev = re.match(
            r"\s*(?:is|hai|hain|ahe|aahe|है|हैं|आहे)?\s*"
            r"(?:(?:mera|meri|mere|my|your|his|her|our|"
            r"their|the|मेरा|मेरी|मेरे)\s+)?"
            r"(?P<label>" + _CRED_LABEL + r")"
            r"(?:\s+(?:hai|hain|ahe|aahe|है|हैं|आहे)(?![A-Za-z0-9]))?",
            after, re.IGNORECASE)
        before = clause[:rel]
        labels = list(_CRED_LABEL_RE.finditer(before))
        label = labels[-1] if labels else None
        gap = before[label.end():] if label else ""
        if label is None or len(gap) > 40 or \
                len(_words(gap)) > 4:
            if rev and rev.group("label"):
                end = ph.end() + rev.end()
                trailing = text[end:right]
                residual = bool(_words(trailing)) and not (
                    _words(trailing)[0] in _TOPIC_WORDS
                    or _words(trailing)[0] in _STATE_WORDS
                    or _words(trailing)[0]
                    in ("and", "or", "aur", "ani"))
                return (ph.start(),
                        right if residual else end,
                        rev.group("label"), residual)
            continue
        gap_words = _words(gap)
        gap_clean = gap.strip(" \t\"'“”‘’()[]")
        # Whitespace-only gap is bare juxtaposition, which
        # is also how an eaten concept word looks; a glued,
        # symbol or copula gap is a definite assignment.
        bare = gap != "" and gap_clean == ""
        definite = (
            gap == ""
            or (gap_clean
                and not gap_clean.strip(":=->|/\\#@`*_+"))
            or (gap_words and gap_words[-1] in _COPULA)
            or (gap_words and set(gap_words) <= {
                "of", "for", "to", "mera", "meri", "my",
                "kya", "the", "a", "an"}))
        if not definite and not bare:
            continue
        start = left + label.start()
        end = ph.end()
        # A trailing copula belongs to the assignment
        # ("mera password [redacted] hai").
        tail = re.match(
            r"\s+(?:hai|hain|ahe|aahe|है|हैं|आहे)(?![A-Za-z0-9])",
            text[end:right], re.IGNORECASE)
        if tail:
            end += tail.end()
        trailing = text[end:right]
        twords = _words(trailing)
        prefix_words = _words(clause[:label.start()])
        topic_prefix = any(w in _TOPIC_WORDS
                           for w in prefix_words)
        phrase_label = any(w in label.group(0).lower()
                           for w in _PHRASE_LABEL_WORDS)
        if bare:
            if not twords:
                if topic_prefix:
                    continue  # topic: "explain private key …"
                return start, end, label.group(0), False
            if twords[0] in ("and", "or", "aur", "ani") and \
                    not any(_secret_like(w)
                            for w in trailing.split()):
                continue  # topic: "password … and salting"
            if twords[0] in _TOPIC_WORDS and not any(
                    _secret_like(w) for w in trailing.split()):
                # Assignment mention before the topic:
                # "password [redacted] explain sorting".
                return start, end, label.group(0), False
            if topic_prefix and not any(
                    _secret_like(w) for w in trailing.split()):
                continue  # topic: "bearer … authentication"
            return start, right, label.group(0), True
        # Definite assignment: trailing words are residual
        # secret tail unless they plainly continue the topic.
        if not twords or twords[0] in _STATE_WORDS or \
                twords[0] in _TOPIC_WORDS or (
                    twords[0] in ("and", "or", "aur", "ani")
                    and len(twords) > 1
                    and (twords[1] in _TOPIC_WORDS
                         or not phrase_label)):
            return start, end, label.group(0), False
        return start, right, label.group(0), True
    return None


def _clean_excision(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"([,;])(\s*[,;])+", r"\1", text)
    text = re.sub(r"\b(?:where|when|with)\s+(and|or)\b",
                  r"\1", text, flags=re.IGNORECASE)
    # Orphan punctuation only: never strip brackets, a
    # trailing "[redacted]" is a later mention to excise.
    text = re.sub(r"^[\s,;:()\"']+", "", text)
    text = re.sub(r"[\s,;:()\"']+$", "", text)
    text = re.sub(r"(?:^[\s,;]+|\s+)(?:and|or|aur|ani)"
                  r"(?=$|[\s,;.])", " ", text,
                  flags=re.IGNORECASE) \
        if re.search(r"(?:^|[\s,;])(?:and|or|aur|ani)"
                     r"[\s,;.]*$", text, re.IGNORECASE) \
        else text
    text = re.sub(r"^[\s,;]+(?:and|or|aur|ani)\s+", "",
                  text, flags=re.IGNORECASE)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"^[\s,;:()\"']+", "", text)
    text = re.sub(r"[\s,;:()\"']+$", "", text)
    text = re.sub(r",\s*([.!?\n])", r"\1", text)
    text = re.sub(r"([.!?])\s*[,;]", r"\1", text)
    return text.strip()


def _scrub_credential_mentions(text: str, *,
                               keep_placeholder: bool = False
                               ) -> str:
    """Excise credential-assignment mentions from redacted
    packet text, keeping the topic.  With keep_placeholder,
    a text that is only a credential assignment becomes
    "label=[redacted]" (honest refusal beats an empty task,
    and residual secret words never ride as the fallback).
    Otherwise such a text becomes empty so the field drops.
    """
    if not isinstance(text, str) or "[redacted" not in text:
        return text if isinstance(text, str) else ""
    out = text
    first_label = ""
    for _ in range(16):
        action = _mention_action(out)
        if action is None:
            break
        start, end, label, _residual = action
        first_label = first_label or label
        out = _clean_excision(out[:start] + " " + out[end:])
        if not out:
            break
    if out == text:
        return text
    if not out or all(w in _FILLER_WORDS
                      for w in _words(out)):
        if keep_placeholder and first_label:
            return f"{first_label}=[redacted]"
        return ""
    return out


# Raw frames canonical redact() misses entirely: the value
# precedes the label with a trailing copula ("X mera
# password hai") or rides in a use-as frame ("use X as the
# password").  Packet text drops those clauses before
# redaction; leak_scan flags them so other callers fail
# closed too.
_RAW_REVERSED_RE = re.compile(
    r"(?i)[^\s,;.!?()\[\]{}<>\"']{2,}\s+"
    r"(?:(?:mera|meri|mere|my|your|his|her|our|their|the|"
    r"मेरा|मेरी|मेरे)\s+)?"
    r"(?:" + _CRED_LABEL + r")"
    r"\s+(?:hai|hain|ahe|aahe|है|हैं|आहे)(?![A-Za-z0-9])")
_RAW_USE_AS_RE = re.compile(
    r"(?i)\buse\s+.+?\s+as\s+"
    r"(?:(?:the|my|mera|meri)\s+)?"
    r"(?:" + _CRED_LABEL + r")\b")
_RAW_VALUE_FILLER = _FILLER_WORDS | {
    "yeh", "ye", "woh", "wo", "koi", "kuch", "mera",
    "meri", "mere", "uska", "uski", "iska", "iski"}


def _raw_reversed_search(text: str):
    for m in _RAW_REVERSED_RE.finditer(text):
        value = m.group(0).split()[0].strip(
            ".,;:!?()[]{}\"'").lower()
        if value not in _RAW_VALUE_FILLER:
            return m
    return None


def _raw_use_as_search(text: str):
    for m in _RAW_USE_AS_RE.finditer(text):
        trailing = _words(text[m.end():].split(",")[0]
                          .split(";")[0].split(".")[0])
        # "use hashing as password protection" names a
        # practice; a stated value ends the clause or is
        # followed by the topic it serves.
        if not trailing or trailing[0] in _TOPIC_WORDS or \
                trailing[0] in ("to", "and", "or", "aur",
                                 "ani", "for", "hai", "is"):
            return m
    return None


def _scrub_raw_credential_frames(text: str) -> str:
    if not isinstance(text, str):
        return ""
    if not (_raw_reversed_search(text)
            or _raw_use_as_search(text)):
        return text
    parts = re.split(r"([,;.!?\n]+)", text)
    kept = []
    for part in parts:
        if not part or re.fullmatch(r"[,;.!?\n]+", part):
            kept.append(part)
            continue
        segment = part
        use_as = _raw_use_as_search(segment)
        if use_as:
            segment = _clean_excision(
                segment[:use_as.start()] + " "
                + segment[use_as.end():])
            if not segment or all(
                    w in _FILLER_WORDS
                    for w in _words(segment)):
                continue
            kept.append(segment)
            continue
        if _raw_reversed_search(segment):
            # A conjunction before the frame separates the
            # topic from the value ("explain sorting and X
            # mera password hai"); without one the value
            # boundary is unknowable, so the clause drops.
            conj = None
            for m in re.finditer(
                    r"\s+(?:and|aur|ani)\s+", segment,
                    re.IGNORECASE):
                if _raw_reversed_search(segment[m.end():]):
                    conj = m
            if conj is not None:
                kept.append(segment[:conj.start()])
            continue
        kept.append(segment)
    out = "".join(kept)
    out = re.sub(r"([,;.!?])(\s*[,;.!?])+", r"\1", out)
    return _clean_excision(out) if out.strip(" ,;.!?\n") \
        else ""


def _packet_text(raw, *, keep_placeholder: bool = False,
                 limit: int = 0) -> str:
    """Packet-bound text: drop raw credential frames,
    redact, excise assignment mentions, then truncate
    without leaving a partial placeholder or residual."""
    if not isinstance(raw, str):
        return ""
    text = _scrub_credential_mentions(
        redact(_scrub_raw_credential_frames(raw.strip())),
        keep_placeholder=keep_placeholder)
    if limit and len(text) > limit:
        cut = text[:limit]
        if cut.rfind("[") > cut.rfind("]"):
            cut = cut[:cut.rfind("[")]
        text = _scrub_credential_mentions(
            cut, keep_placeholder=keep_placeholder)
    return text


def _credential_residual(text: str) -> bool:
    """True when redacted text still carries a secret tail
    after a credential placeholder, or a raw frame
    canonical policy misses.  A bare assignment mention
    ("password=[redacted]") and topic frames are clean."""
    if _raw_reversed_search(text) or \
            _raw_use_as_search(text):
        return True
    action = _mention_action(text)
    return bool(action and action[3])


def build_packet(req: EscalationRequest, service: str, *,
                 allow_personal: bool = False,
                 max_context_chars: int = 6000,
                 bridge_context: Sequence[str] = ()) -> PromptPacket:
    """Minimal-context packet: goal + most relevant safe context only.

    Secret items never leave. Personal items leave only when the
    profile toggle allows it, and even then secret-looking spans are
    redacted. The packet is leak-scanned before it can be sent.
    """
    allow_personal = allow_personal is True
    if isinstance(max_context_chars, bool) or not isinstance(
            max_context_chars, int) or not 0 <= max_context_chars <= 100000:
        raise ValueError("max_context_chars must be a bounded int")
    if not isinstance(service, str) or service not in SERVICES:
        raise ValueError("unknown big AI service")
    if getattr(req, "kind", None) not in KINDS:
        raise ValueError("unknown escalation kind")
    if not isinstance(getattr(req, "goal", None), str) \
            or not req.goal.strip():
        raise ValueError("goal must not be empty")
    _sens = str(req.sensitivity).strip().lower()
    if _sens in ("secret",) or _sens not in (
            "public", "personal", "private", "confidential"):
        raise ValueError(
            "secret/unknown sensitivity: prompt packet refused")
    dropped: List[str] = []
    kept: List[str] = []

    def _label(item) -> str:
        # A label that is only a credential assignment
        # genericises instead of mentioning the secret.
        return _packet_text(str(getattr(item, "label", "")),
                            limit=80) or "context"
    labels: List[str] = []
    budget = max_context_chars
    context = req.context if isinstance(req.context, (list, tuple)) else []
    if len(context) > 200:
        dropped.append(
            f"{len(context) - 200} context item(s) over cap: truncated")
    items = sorted(list(context)[:200],
                   key=lambda i: -_num(getattr(i, "relevance", 0), 0, -1, 1))
    for item in items:
        if not hasattr(item, "sensitivity") or not hasattr(item, "text"):
            dropped.append("corrupt context item: dropped")
            continue
        _isens = str(item.sensitivity).strip().lower()
        if _isens not in ("public", "personal", "private",
                          "confidential"):
            dropped.append(
                f"{_label(item)}: secret/unknown, never sent")
            continue
        if _isens in PERSONAL_SENSITIVITIES \
                and not allow_personal:
            dropped.append(
                f"{_label(item)}: personal, toggle off")
            continue
        text = _packet_text(item.text) if isinstance(
            item.text, str) else ""
        if not text:
            continue
        if len(text) > budget:
            if budget < 200:
                dropped.append(f"{_label(item)}: over budget")
                continue
            text = _packet_text(text, limit=budget) \
                + " …[truncated]"
        label = _label(item)
        _line = f"[{label}] {text}"
        if _line in kept:
            # Duplicate context is duplicate evidence in the
            # packet (and wasted budget), not corroboration.
            dropped.append(f"{label}: duplicate context dropped")
            continue
        budget -= len(text)
        kept.append(_line)
        labels.append(label)
    bridge = bridge_context
    if isinstance(bridge, str):
        bridge = (bridge,)
    bridge_list = list(bridge) if isinstance(
        bridge, (list, tuple)) else []
    if allow_personal and len(bridge_list) > 50:
        dropped.append(
            f"{len(bridge_list) - 50} shared-memory fact(s) over "
            "cap: truncated")
    for fact in (bridge_list[:50] if allow_personal else ()):
        text = _packet_text(fact, limit=500) \
            if isinstance(fact, str) else ""
        if text and f"[shared memory] {text}" in kept:
            dropped.append("shared-memory fact: duplicate dropped")
        elif text and len(text) <= budget:
            kept.append(f"[shared memory] {text}")
            labels.append("shared memory")
            budget -= len(text)
        elif text:
            dropped.append("shared-memory fact: over budget")
    # Truncating the goal/expected-output silently changes the
    # task the big AI is asked to do: note it in dropped.
    if len(req.goal.strip()) > 4000:
        dropped.append("goal over cap: truncated in packet")
    goal = _packet_text(req.goal, keep_placeholder=True,
                        limit=4000)
    lines = [f"Task ({req.kind}): {goal}"]
    if kept:
        lines.append("\nContext (only what is needed):\n" + "\n".join(kept))
    if isinstance(req.expected_output, str) \
            and len(req.expected_output) > 1000:
        dropped.append("expected_output over cap: truncated in packet")
    expected = _packet_text(req.expected_output, limit=1000) \
        if isinstance(req.expected_output, str) else ""
    if expected:
        lines.append(f"\nReturn: {expected}")
    raw_terms = [req.verify_terms] if isinstance(
        req.verify_terms, str) else list(req.verify_terms) \
        if isinstance(req.verify_terms, (list, tuple)) else []
    if len(raw_terms) > 12:
        dropped.append(
            f"{len(raw_terms) - 12} verify term(s) over cap: "
            "not in packet")
    clean_terms = []
    for t in raw_terms[:12]:
        if isinstance(t, str) and t.strip():
            if len(t.strip()) > 100:
                dropped.append(
                    "verify term over cap: truncated in packet")
            term = _packet_text(t, limit=100)
            if term and term.lower() not in \
                    [c.lower() for c in clean_terms]:
                clean_terms.append(term)
    if clean_terms:
        lines.append("Make sure the answer covers: "
                     + ", ".join(clean_terms))
    lines.append("\nAnswer directly and completely. If you cannot do "
                 "this, say so plainly instead of guessing.")
    prompt = "\n".join(lines)
    leaks = leak_scan(prompt)
    if leaks:  # last-resort scrub; a leaking packet must never ship
        prompt = _packet_text(prompt)
        leaks = leak_scan(prompt)
        if leaks:
            raise ValueError(f"prompt packet failed privacy scan: {leaks}")
    return PromptPacket(
        service=service, prompt=prompt, goal=goal, kind=req.kind,
        expected_output=expected,
        verify_terms=clean_terms,
        context_labels=labels[:200],
        dropped=dropped[:200],
        packet_hash=hashlib.sha256(prompt.encode()).hexdigest()[:16])


# ---------------------------------------------------------------- adapters
@dataclass
class AdapterResult:
    status: str            # ok | sign_in_needed | down | timeout |
    #                        bad_result | background_unavailable |
    #                        killed | kill_failed (reap unproven)
    text: str = ""
    artifacts: List[dict] = field(default_factory=list)
    conversation_ref: str = ""
    detail: str = ""
    elapsed_s: float = 0.0


def _clean_artifact(value: dict, depth: int = 0) -> dict:
    """Bounded artifact dict; secret-key values never stored raw."""
    out = {}
    for k, v in list(value.items())[:32]:
        if not isinstance(k, str):
            continue
        key = redact(k)[:128]
        if key in out:
            continue
        if _is_secret_key(k):
            out[key] = "[redacted]"
        elif isinstance(v, str):
            out[key] = redact(v)[:1000]
        elif isinstance(v, dict) and depth < 3:
            out[key] = _clean_artifact(v, depth + 1)
        elif isinstance(v, (list, tuple)) and depth < 3:
            out[key] = [redact(x)[:500] if isinstance(x, str) else x
                        for x in list(v)[:20]
                        if isinstance(x, (str, int, float, bool))
                        or x is None]
        elif isinstance(v, bool) or v is None or (
                isinstance(v, (int, float)) and _is_finite(v)
                and abs(v) <= 10 ** 18):
            out[key] = v
    return out


class CliDelegationAdapter:
    """Sanctioned big-AI handoff via official CLIs (P0).

    Consumer-web GUI automation of ChatGPT/Claude/Gemini is demoted:
    it risks account terms. The sanctioned lane is the vendor CLI
    (claude / codex / gemini) already signed in by the user, prompt
    on stdin, argv list, no shell, deadline + kill honoured.
    Missing CLI = honest down, never a GUI fallback by default.
    """

    COMMANDS = {"claude": ["claude", "-p"],
                "chatgpt": ["codex", "exec", "-"],
                "gemini": ["gemini", "-p", ""],
                "copilot": []}

    def __init__(self, runner=None, which=None) -> None:
        self._runner = runner
        self._which = which

    def available(self, service: str) -> bool:
        cmd = self.COMMANDS.get(service) or []
        if not cmd:
            return False
        if self._which is not None:
            return bool(self._which(cmd[0]))
        # Absolute PATH entries only: shutil.which searches
        # cwd first on Windows, where a planted claude.exe
        # would receive the escalation prompt.
        from friday.bounded_subprocess import resolve_executable
        return resolve_executable(cmd[0]) is not None

    @staticmethod
    def _run_cli(cmd, prompt, deadline_s, kill):
        """Run the vendor CLI bounded, in its own tree.

        Returns (text, returncode) or ("", sentinel) where
        sentinel is "killed"|"timeout"|"kill_failed"|
        "overflow": the first two only over a tree provably
        reaped afterwards, never over a reap that delivered
        nothing (run33). Bounded streaming (prod3-d): the
        answer cap is enforced while reading instead of
        buffering a spewing CLI whole, the child environment
        is scrubbed of JARVIS provider keys, a bare CLI name
        resolves from absolute PATH entries only, and a CLI
        that exits after spawning a pipe-holding helper is
        judged on its completed answer instead of losing it
        to a deadline while communicate() waited for EOF.
        """
        from friday.bounded_subprocess import run_bounded
        result = run_bounded(
            cmd, input_text=prompt,
            timeout_s=max(0.05, _num(deadline_s, 60, 0, 3600)),
            max_stdout_chars=1_000_000, max_stderr_chars=262_144,
            overflow_kill_chars=1_065_536, kill_fn=kill,
            eof_grace_s=0.05)
        if result.overflow_killed or result.stdout_total > 1_065_536 \
                or result.stderr_total > 1_065_536:
            return "", ("kill_failed" if result.kill_failed
                        else "overflow")
        if result.killed:
            return "", ("kill_failed" if result.kill_failed
                        else "killed")
        if result.timed_out:
            return "", ("kill_failed" if result.kill_failed
                        else "timeout")
        text = result.stdout or ""
        if result.returncode != 0 and not text.strip():
            text = result.stderr or ""
        return text, result.returncode

    def submit(self, packet: PromptPacket, *, deadline_s: float,
               kill: Optional[Callable[[], bool]] = None
               ) -> AdapterResult:
        if isinstance(deadline_s, bool) or not isinstance(
                deadline_s, (int, float)) \
                or not _is_finite(deadline_s) or deadline_s <= 0:
            return AdapterResult("timeout", detail="invalid deadline")
        if kill and kill():
            return AdapterResult("killed",
                                 detail="kill switch tripped")
        cmd = self.COMMANDS.get(packet.service) or []
        if not cmd or not self.available(packet.service):
            return AdapterResult(
                "down",
                detail=f"no sanctioned CLI for {packet.service} "
                       "installed/signed in; consumer GUI "
                       "automation is not used")
        started = time.monotonic()
        try:
            if self._runner is not None:
                out = self._runner(cmd, packet.prompt, deadline_s)
                text, code = (out if isinstance(out, tuple)
                              else (str(out), 0))
            else:
                text, code = self._run_cli(
                    cmd, packet.prompt, deadline_s, kill)
                if isinstance(code, str):
                    # "killed"/"timeout"/"kill_failed" sentinel
                    # from _run_cli; kill_failed means the CLI
                    # could not be proven dead and may still
                    # be running, never a clean kill.
                    return AdapterResult(
                        "down" if code == "overflow" else code,
                        detail={
                            "killed": "kill switch tripped",
                            "kill_failed": (
                                "CLI could not be reaped and "
                                "may still be running"),
                            "overflow": (
                                "CLI output exceeded the cap; "
                                "answer incomplete"),
                        }.get(code, "CLI exceeded deadline"),
                        elapsed_s=time.monotonic() - started)
        except Exception as exc:
            return AdapterResult(
                "timeout" if "Timeout" in type(exc).__name__
                else "down",
                detail=f"CLI handoff failed: {exc_note(exc)}"[:300],
                elapsed_s=time.monotonic() - started)
        elapsed = time.monotonic() - started
        if elapsed > deadline_s:
            return AdapterResult("timeout",
                                 detail="CLI exceeded deadline",
                                 elapsed_s=elapsed)
        if kill and kill():
            return AdapterResult("killed",
                                 detail="kill switch tripped",
                                 elapsed_s=elapsed)
        if isinstance(code, bool) or not isinstance(code, int):
            code = 1
        if code != 0 or not str(text).strip():
            return AdapterResult(
                "down", detail=f"CLI exited {code}: "
                               f"{redact(str(text))[:200]}",
                elapsed_s=elapsed)
        return AdapterResult("ok", text=str(text)[:200_000],
                             conversation_ref=f"cli:{cmd[0]}",
                             elapsed_s=elapsed)


def _explicit_failure(record: dict) -> bool:
    """True when a result/artifact dict contradicts its ok claim.

    Compound/punctuated statuses ("failed.", "partial_failure"),
    false-form verdicts (ok/success/done/verified), failure flags
    (truncated/partial/failed/captcha), non-empty errors and
    nonzero error/exit codes beside an ok status are not ok."""
    if not isinstance(record, dict):
        return True
    _status = record.get("status")
    if isinstance(_status, str):
        _norm = re.sub(r"[^a-z]+", "_",
                       _status.strip().lower()).strip("_")
        if _norm not in ("error_free", "no_error", "without_error",
                         "no_failure", "not_failed") and any(
                tok in ("failed", "failure", "error", "unknown",
                        "partial", "timeout", "blocked", "denied",
                        "refused", "cancelled", "canceled",
                        "incomplete", "unverified", "rejected",
                        "aborted", "expired", "pending", "running",
                        "queued", "skipped", "invalid", "unavailable",
                        "down", "superseded", "contradicted")
                for tok in _norm.split("_")):
            return True
        if _norm in ("not_sent", "not_delivered", "undelivered",
                     "unsuccessful", "not_done", "not_completed"):
            return True
    for name in ("ok", "success", "is_success", "completed", "done",
                 "complete", "finished", "sent", "verified",
                 "delivered"):
        if name not in record or record[name] is None \
                or record[name] is True:
            continue
        value = record[name]
        if isinstance(value, str) and value.strip().lower().strip(".!") \
                in ("true", "yes", "1", "ok", "success", "done",
                    "completed", "verified"):
            continue
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool) and value == 1:
            continue
        return True
    for name in ("blocked", "needs_repair", "truncated", "timed_out",
                 "partial", "failed", "captcha", "superseded",
                 "contradicted"):
        if name in record and record[name] is not False:
            return True
    for name in ("error", "errors", "failure", "exception",
                 "error_message", "error_detail"):
        value = record.get(name)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, (list, tuple, dict, set)) and value:
            return True
        if value is True:
            return True
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool) and value != 0:
            return True
    for name in ("error_code", "exit_code", "return_code"):
        if name not in record or record[name] is None \
                or record[name] is False:
            continue
        value = record[name]
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool):
            if value != 0:
                return True
            continue
        if isinstance(value, str) and value.strip().lower() \
                in ("", "0", "ok", "none", "success"):
            continue
        return True
    return False


# ---------------------------------------------------------------- verification
_REFUSALS = ("i can't", "i cannot", "as an ai", "sign in to continue",
             "log in to continue", "something went wrong",
             "rate limit", "try again later")
_MEDIA_EXT = {"image_gen": (".png", ".jpg", ".jpeg", ".webp"),
              "video_gen": (".mp4", ".webm", ".mov")}


@dataclass
class Verification:
    ok: bool
    score: float
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        reasons = self.reasons if isinstance(
            self.reasons, (list, tuple)) else []
        return {"ok": self.ok is True,
                "score": _num(self.score, 0, 0, 1),
                "reasons": [redact(r)[:300] for r in
                            list(reasons)[:20]
                            if isinstance(r, str)]}


def verify_result(req: EscalationRequest,
                  result: AdapterResult) -> Verification:
    reasons: List[str] = []
    if result.status != "ok":
        return Verification(False, 0.0, [f"status {result.status}"])
    text = result.text.strip()[:500000] if isinstance(
        result.text, str) else ""
    lowered = text.lower()
    if req.kind in _MEDIA_EXT:
        artifacts = result.artifacts if isinstance(
            result.artifacts, list) else []
        if len(artifacts) > 50:
            return Verification(
                False, 0.0,
                ["artifacts over cap: not fully verified"])
        good = []
        _seen_artifacts = set()
        for a in artifacts[:50]:
            if not isinstance(a, dict) \
                    or not isinstance(a.get("name"), str) \
                    or not a["name"].lower().endswith(
                        _MEDIA_EXT[req.kind]) \
                    or not isinstance(a.get("size_bytes"), int) \
                    or isinstance(a.get("size_bytes"), bool) \
                    or a["size_bytes"] <= 1024:
                continue
            # An artifact explicitly marked failed/error beside
            # its name+size is not a verified download, and the
            # same artifact listed twice is one artifact.
            if _explicit_failure(a):
                continue
            _key = (a["name"].lower(), a["size_bytes"])
            if _key not in _seen_artifacts:
                _seen_artifacts.add(_key)
                good.append(a)
        if not good:
            reasons.append(f"no usable {req.kind} artifact downloaded")
            return Verification(False, 0.1, reasons)
        return Verification(True, 0.95,
                            [f"{len(good)} artifact(s) verified"])
    min_len = {"critical_reasoning": 200, "long_research": 300,
               "code": 80}.get(req.kind, 40)
    if len(text) < min_len:
        reasons.append(f"answer too short ({len(text)} < {min_len} chars)")
    if any(r in lowered for r in _REFUSALS):
        reasons.append("answer looks like a refusal/error/login page")
    score = 1.0
    raw_terms = req.verify_terms if isinstance(
        req.verify_terms, (list, tuple)) else []
    if len(raw_terms) > 50:
        # Truncating the checklist could drop unmet terms and
        # fabricate a perfect coverage score.
        return Verification(False, 0.0,
                            ["verify_terms over cap: not fully checked"])
    if req.verify_terms and not isinstance(
            req.verify_terms, (list, tuple)):
        return Verification(False, 0.0,
                            ["verify_terms corrupt: not checked"])
    terms = []
    for t in list(raw_terms)[:50]:
        if not isinstance(t, str) or not t.strip():
            # A corrupt checklist entry dropped silently could
            # fabricate perfect coverage of the survivors.
            return Verification(
                False, 0.0,
                ["verify_terms corrupt entry: not fully checked"])
        # Duplicate terms must not inflate coverage: covering one
        # distinct point twice is not covering two.
        if t.strip().lower() not in [x.lower() for x in terms]:
            terms.append(t.strip())
    if terms:
        # LaTeX spellings are the same answer (live
        # prod15-c: correct pipe answer wrote every value
        # as $\\frac{1}{24}$ and $24 \\text{ hours}$; only a
        # plain restatement saved coverage). Normalise
        # frac/text/mathrm wrappers and math spacing in
        # the match text only; negation windows below read
        # the same normalised words.
        _match_text = re.sub(
            r"\\d?frac\{(\d+)\}\{(\d+)\}", r"\1/\2",
            lowered)
        _match_text = re.sub(
            r"\\(?:text|mathrm|operatorname)\{([^{}]*)\}",
            r" \1 ", _match_text)
        _match_text = re.sub(
            r"\\[,;:! ]|\$", " ", _match_text)
        _match_text = " ".join(_match_text.split())

        def _num_word(n: int) -> str:
            ones = ["zero", "one", "two", "three", "four",
                    "five", "six", "seven", "eight", "nine",
                    "ten", "eleven", "twelve", "thirteen",
                    "fourteen", "fifteen", "sixteen",
                    "seventeen", "eighteen", "nineteen"]
            tens = ["", "", "twenty", "thirty", "forty",
                    "fifty", "sixty", "seventy", "eighty",
                    "ninety"]
            if 0 <= n < 20:
                return ones[n]
            if 20 <= n < 100:
                return tens[n // 10] + (
                    "-" + ones[n % 10] if n % 10 else "")
            return ""

        def _den_word(d: int) -> str:
            base = {
                2: "half|halves", 3: "thirds?",
                4: "quarters?|fourths?", 5: "fifths?",
                6: "sixths?", 7: "sevenths?",
                8: "eighths?", 9: "ninths?",
                10: "tenths?", 11: "elevenths?",
                12: "twelfths?", 13: "thirteenths?",
                14: "fourteenths?", 15: "fifteenths?",
                16: "sixteenths?", 17: "seventeenths?",
                18: "eighteenths?", 19: "nineteenths?",
                20: "twentieths?"}
            if d in base:
                return base[d]
            if 20 < d < 100:
                ord_ones = ["", "first", "second", "third",
                            "fourth", "fifth", "sixth",
                            "seventh", "eighth", "ninth"]
                tens = ["", "", "twenty", "thirty",
                        "forty", "fifty", "sixty",
                        "seventy", "eighty", "ninety"]
                if d % 10:
                    return (tens[d // 10] + "-"
                            + ord_ones[d % 10] + "s?")
                return (tens[d // 10][:-1] + "ieths?")
            return ""

        def _covered(term: str) -> bool:
            # A negated mention ("not alpha") is not coverage;
            # "not only alpha" is. Inflected forms count
            # (live prod11-c: verify terms "millimetre" and
            # "empty" scored uncovered against a correct
            # answer saying "millimeters" and "emptied"):
            # match the term stem with a short inflection
            # suffix, never a different word sharing a prefix
            # beyond the suffix allowance.
            _t = term.lower().strip()
            # Fraction spellings are one point (live
            # prod13-c: verify term "1/18" scored uncovered
            # against a correct answer writing the LaTeX
            # \frac{1}{18}). Normalise both sides before
            # matching; the negated-mention guard below
            # still applies to every match.
            _frac = re.fullmatch(r"(\d+)\s*/\s*(\d+)", _t)
            if _frac:
                _n, _d = int(_frac.group(1)), int(_frac.group(2))
                _word = ""
                if _num_word(_n) and _den_word(_d):
                    # Compound spellings too (prod15-c:
                    # "one twenty-fourth" for 1/24 scored
                    # uncovered; maps stopped at twenty).
                    _word = (r"|" + _num_word(_n)
                             + r"[\s-]+(?:"
                             + _den_word(_d) + r")\b")
                _pat = (r"(?:\\d?frac\{" + _frac.group(1)
                        + r"\}\{" + _frac.group(2)
                        + r"\}|(?<!\d)" + _frac.group(1)
                        + r"\s*[/\u2044]\s*" + _frac.group(2)
                        + r"(?!\d)" + _word + r")")
                for match in re.finditer(_pat, _match_text):
                    _before = _match_text[max(
                        0, match.start() - 40):match.start()]
                    _words = re.findall(
                        r"[a-z']+", _before)[-3:]
                    if not any(w in (
                            "not", "no", "never", "without",
                            "isn't", "isnt", "don't", "dont")
                            for w in _words) \
                            or _words[-2:] == ["not", "only"]:
                        return True
                return False
            if _t.endswith("y") and len(_t) > 4:
                _stem, _sfx = _t[:-1], r"(?:y|ied|ies|ying)"
            elif _t.endswith("e") and len(_t) > 4:
                _stem, _sfx = _t[:-1], r"(?:e|es|ed|ing)?"
            else:
                _stem, _sfx = _t, r"(?:es|s|ed|d|ing)?"
            _pat = (re.escape(_t) if len(_stem) < 4 else
                    re.escape(_stem) + _sfx + r"\b")
            _lead = re.match(r"(\d{1,2})\s+(.+)$", _t)
            if _lead and _num_word(int(_lead.group(1))):
                # "twenty-four hours" covers "24 hours"
                # (prod15-c); exact number word only, the
                # rest of the term still matches literally.
                _pat = ("(?:" + _pat + r"|\b"
                        + _num_word(int(_lead.group(1)))
                        + r"\s+" + re.escape(_lead.group(2))
                        + r"(?:es|s)?\b)")
            for match in re.finditer(_pat, _match_text):
                _before = _match_text[max(0, match.start() - 40):
                                  match.start()]
                _words = re.findall(r"[a-z']+", _before)[-3:]
                if not any(w in ("not", "no", "never", "without",
                                 "isn't", "isnt", "don't", "dont")
                           for w in _words) \
                        or _words[-2:] == ["not", "only"]:
                    return True
            return False
        hits = sum(1 for t in terms if _covered(t))
        score = hits / len(terms)
        if score < 0.6:
            reasons.append(f"covers only {hits}/{len(terms)} "
                           "required points")
    if req.kind == "code" and not re.search(
            r"```|def |class |function |=>|import ", text):
        reasons.append("code answer contains no code")
    if req.kind == "long_research":
        urls = {u.rstrip(".,)") for u in re.findall(r"https?://\S+", text)}
        sources = int(_num(req.sources_needed, 0, 0, 100000))
        if sources and len(urls) < min(3, sources):
            reasons.append("research answer lacks source links")
    if reasons:
        return Verification(False, min(score, 0.4), reasons)
    return Verification(True, max(score, 0.8), ["verified"])


# ---------------------------------------------------------------- memory bridge
class MemoryBridge:
    """Shared context + per-service ledger + provenance facts.

    Facts carry subject/predicate/value with source provenance.
    Contradictions are kept side by side as contested (never silently
    overwritten); curated/user facts outrank big-AI claims. Import /
    export sync is hash-deduped and idempotent.
    """

    def __init__(self, profile_dir: Path) -> None:
        self.dir = Path(profile_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        from friday.sqlite_guard import quarantine_if_corrupt
        self.quarantined = quarantine_if_corrupt(
            self.dir / "escalation.db")
        from friday.sqlite_guard import open_resilient
        def _init(conn):
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS ledger (
                    id TEXT PRIMARY KEY, ts REAL, service TEXT, kind TEXT,
                    goal TEXT, packet_hash TEXT, status TEXT,
                    conversation_ref TEXT, detail TEXT);
                CREATE TABLE IF NOT EXISTS bridge_facts (
                    id TEXT PRIMARY KEY, ts REAL, subject TEXT, predicate TEXT,
                    value TEXT, source TEXT, provenance TEXT,
                    status TEXT DEFAULT 'active', hash TEXT UNIQUE);
                CREATE TABLE IF NOT EXISTS sync_seen (hash TEXT PRIMARY KEY);
            """)
            conn.commit()
        self._conn, _q, _p = open_resilient(self.dir / "escalation.db", _init)
        self.quarantined = getattr(self, 'quarantined', None) or _q

    # -- ledger ------------------------------------------------------
    def record(self, service: str, kind: str, goal: str, packet_hash: str,
               status: str, conversation_ref: str = "",
               detail: str = "") -> str:
        ref = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO ledger VALUES (?,?,?,?,?,?,?,?,?)",
                (ref, time.time(), str(service)[:50], str(kind)[:50],
                 redact(str(goal))[:500], str(packet_hash)[:64],
                 str(status)[:50], redact(str(conversation_ref))[:300],
                 redact(str(detail))[:500]))
            self._conn.commit()
        return ref

    def ledger(self, service: str = "", limit: int = 50) -> List[dict]:
        if not isinstance(service, str):
            return []
        limit = int(_num(limit, 50, 1, 200))
        with self._lock:
            if service:
                rows = self._conn.execute(
                    "SELECT ts,service,kind,goal,status,conversation_ref "
                    "FROM ledger WHERE service=? ORDER BY ts DESC LIMIT ?",
                    (service, limit)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT ts,service,kind,goal,status,conversation_ref "
                    "FROM ledger ORDER BY ts DESC LIMIT ?",
                    (limit,)).fetchall()
        keys = ("ts", "service", "kind", "goal", "status",
                "conversation_ref")
        return [dict(zip(keys, r)) for r in rows]

    # -- facts -------------------------------------------------------
    @staticmethod
    def _fact_hash(subject: str, predicate: str, value: str) -> str:
        return hashlib.sha256(
            f"{subject.lower()}|{predicate.lower()}|"
            f"{value.strip().lower()}".encode()).hexdigest()

    def add_fact(self, subject: str, predicate: str, value: str, *,
                 source: str, provenance: str = "") -> dict:
        if (isinstance(subject, str) and len(subject.strip()) > 200) \
                or (isinstance(predicate, str)
                    and len(predicate.strip()) > 200):
            return {"status": "rejected", "reason": "fact overlong"}
        subject = redact(str(subject).strip())[:200]
        predicate = redact(str(predicate).strip())[:200]
        source = redact(str(source))[:100]
        provenance = redact(str(provenance))[:500]
        raw_value = value.strip() if isinstance(value, str) else ""
        value = redact(raw_value)[:1000]
        if not subject or not predicate or not value:
            return {"status": "rejected", "reason": "empty fact"}
        if len(raw_value) > 1000:
            # Truncating identity/value would alias distinct facts
            # into duplicates of each other.
            return {"status": "rejected", "reason": "fact overlong"}
        digest = self._fact_hash(subject, predicate, value)
        with self._lock:
            existing = self._conn.execute(
                "SELECT id,status FROM bridge_facts WHERE hash=?",
                (digest,)).fetchone()
            if existing:
                return {"status": "duplicate", "id": existing[0]}
            conflicts = self._conn.execute(
                "SELECT id,value,source FROM bridge_facts WHERE "
                "lower(subject)=lower(?) AND lower(predicate)=lower(?) "
                "AND status IN ('active','contested')",
                (subject, predicate)).fetchall()
            status = "contested" if conflicts else "active"
            ref = uuid.uuid4().hex[:12]
            self._conn.execute(
                "INSERT INTO bridge_facts VALUES (?,?,?,?,?,?,?,?,?)",
                (ref, time.time(), subject, predicate, value,
                 source, provenance, status, digest))
            if conflicts:
                self._conn.execute(
                    "UPDATE bridge_facts SET status='contested' WHERE "
                    "lower(subject)=lower(?) AND "
                    "lower(predicate)=lower(?) AND status='active'",
                    (subject, predicate))
            self._conn.commit()
        return {"status": status, "id": ref,
                "conflicts_with": [c[0] for c in conflicts[:50]]}

    def facts(self, subject: str = "", limit: int = 1000) -> List[dict]:
        if not isinstance(subject, str):
            return []
        limit = int(_num(limit, 1000, 1, 5000))
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,subject,predicate,value,source,provenance,"
                "status FROM bridge_facts "
                + ("WHERE lower(subject)=lower(?) " if subject else "")
                + "ORDER BY ts LIMIT ?",
                ((subject, limit) if subject else (limit,))).fetchall()
        keys = ("id", "subject", "predicate", "value", "source",
                "provenance", "status")
        return [dict(zip(keys, r)) for r in rows]

    def resolve_contradiction(self, subject: str, predicate: str,
                              keep_id: str) -> bool:
        """User/curated resolution: keep one, supersede the rest."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM bridge_facts WHERE lower(subject)=lower(?)"
                " AND lower(predicate)=lower(?)", (subject, predicate)
            ).fetchall()
            if keep_id not in [r[0] for r in rows]:
                return False
            self._conn.execute(
                "UPDATE bridge_facts SET status='superseded' WHERE "
                "lower(subject)=lower(?) AND lower(predicate)=lower(?) "
                "AND id!=?", (subject, predicate, keep_id))
            self._conn.execute(
                "UPDATE bridge_facts SET status='active' WHERE id=?",
                (keep_id,))
            self._conn.commit()
        return True

    def forget_fact(self, fact_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM bridge_facts WHERE id=?", (fact_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def shared_context(self, topic: str = "", limit: int = 8) -> List[str]:
        """Privacy-filtered shared context packet lines for a big AI."""
        limit = int(_num(limit, 8, 0, 100))
        if limit == 0:
            return []
        out = []
        for fact in self.facts():
            if fact["status"] != "active":
                continue
            line = (f"{fact['subject']} {fact['predicate']} "
                    f"{fact['value']}")
            if topic and topic.lower() not in line.lower():
                continue
            if leak_scan(line):
                continue
            out.append(redact(line)[:400])
            if len(out) >= limit:
                break
        return out

    # -- sync --------------------------------------------------------
    def export_sync(self) -> dict:
        rows = self.facts(limit=5000)
        return {"version": 1,
                # A capped export must say so, never read complete.
                "truncated": len(rows) >= 5000,
                "facts": [
                    {k: f[k] for k in ("subject", "predicate", "value",
                                       "source", "provenance")}
                    for f in rows if f["status"] in ("active",
                                                      "contested")]}

    def import_sync(self, payload: dict) -> dict:
        added = duplicates = contested = 0
        if not isinstance(payload, dict) or (
                "version" in payload
                and (isinstance(payload.get("version"), bool)
                     or payload.get("version") != 1)):
            return {"added": 0, "duplicates": 0, "contested": 0,
                    "truncated": 0, "rejected": "unknown sync version"}
        facts_in = payload.get("facts", [])
        if not isinstance(facts_in, list):
            return {"added": 0, "duplicates": 0, "contested": 0,
                    "truncated": 0, "rejected": "facts not a list"}
        truncated = max(0, len(facts_in) - 500)
        for fact in facts_in[:500]:
            if not isinstance(fact, dict):
                continue
            # Non-string fields are corrupt, not facts to
            # fabricate via str() ("123", "{'nested': 1}").
            if not all(isinstance(fact.get(name, ""), str)
                       for name in ("subject", "predicate", "value",
                                    "source", "provenance")):
                continue
            out = self.add_fact(
                fact.get("subject", ""), fact.get("predicate", ""),
                fact.get("value", ""),
                source=fact.get("source", "sync"),
                provenance=fact.get("provenance", "sync import"))
            if out["status"] == "duplicate":
                duplicates += 1
            elif out["status"] == "contested":
                contested += 1
                added += 1
            elif out["status"] == "active":
                added += 1
        return {"added": added, "duplicates": duplicates,
                "contested": contested, "truncated": truncated}


# ---------------------------------------------------------------- orchestrator
@dataclass
class EscalationOutcome:
    status: str   # own | done | sign_in_needed | all_unavailable |
    #               killed | offline
    assessment: Assessment
    service: str = ""
    result_text: str = ""
    artifacts: List[dict] = field(default_factory=list)
    verification: Optional[Verification] = None
    attempts: List[dict] = field(default_factory=list)
    sign_in: List[dict] = field(default_factory=list)  # WhatsApp flags
    takeover: dict = field(default_factory=dict)
    detail: str = ""

    def to_dict(self) -> dict:
        # Outcome dicts are logged/reported: goal/result/artifact
        # text is redacted and bounded here, never raw.
        def _clean_obj(value, depth=0):
            if depth > 4:
                return "<truncated>"
            if isinstance(value, str):
                return redact(value)[:2000]
            if isinstance(value, dict):
                return {str(k)[:128]: ("[redacted]"
                                        if _is_secret_key(k)
                                        else _clean_obj(v, depth + 1))
                        for k, v in list(value.items())[:32]
                        if isinstance(k, str)}
            if isinstance(value, (list, tuple)):
                return [_clean_obj(v, depth + 1)
                        for v in list(value)[:32]]
            if isinstance(value, bool) or value is None:
                return value
            if isinstance(value, (int, float)) \
                    and _is_finite(value) and abs(value) <= 10 ** 18:
                return value
            return f"<{type(value).__name__} omitted>"
        return {
            "status": self.status if isinstance(self.status, str) else "",
            "assessment": self.assessment.to_dict()
            if isinstance(self.assessment, Assessment) else {},
            "service": redact(self.service)[:128]
            if isinstance(self.service, str) else "",
            "result_text": redact(self.result_text)[:20000]
            if isinstance(self.result_text, str) else "",
            "artifacts": _clean_obj(self.artifacts),
            "verification": (self.verification.to_dict()
                             if isinstance(self.verification, Verification)
                             else None),
            "attempts": _clean_obj(self.attempts),
            "sign_in": _clean_obj(self.sign_in),
            "takeover": _clean_obj(self.takeover),
            "detail": redact(self.detail)[:2000]
            if isinstance(self.detail, str) else "",
        }


class Escalator:
    def __init__(self, adapter: Any, bridge: Optional[MemoryBridge] = None,
                 own: Optional[OwnCapabilities] = None, *,
                 allow_personal: bool = False,
                 memory: Any = None,
                 health: Optional[Dict[str, str]] = None,
                 capabilities_provider: Optional[
                     Callable[[], OwnCapabilities]] = None) -> None:
        self.adapter = adapter
        self.bridge = bridge
        self.own = own or OwnCapabilities()
        # Live capability source: a key pasted/tested after boot
        # must change escalation scoring without a restart (the
        # boot snapshot went stale and escalated needlessly, or
        # claimed own-models that were never keyed).
        self.capabilities_provider = capabilities_provider
        self.allow_personal = allow_personal is True
        self.memory = memory          # ProfileMemory-like, optional
        self.health = health or {}
        self.last_refresh_error = ""

    def refresh_own(self) -> OwnCapabilities:
        if self.capabilities_provider is not None:
            try:
                fresh = self.capabilities_provider()
            except Exception as exc:
                # Stale own-capabilities could claim models
                # that are no longer keyed/available and
                # suppress needed escalation.
                self.last_refresh_error = type(exc).__name__
                self.own = OwnCapabilities(
                    reasoning_score=0, code_score=0,
                    local_available=False,
                    cloud_available=False)
                return self.own
            if fresh is not None:
                if not isinstance(fresh, OwnCapabilities):
                    # Corrupt capability claim: unavailable, never
                    # a crash or a fabricated own-model route.
                    self.last_refresh_error = "corrupt capabilities"
                    self.own = OwnCapabilities(
                        reasoning_score=0, code_score=0,
                        local_available=False, cloud_available=False)
                    return self.own
                self.last_refresh_error = ""
                self.own = fresh
        return self.own

    def run(self, req: EscalationRequest, *,
            kill: Optional[Callable[[], bool]] = None,
            online: bool = True) -> EscalationOutcome:
        self.last_memory_error = ""
        decision = assess(req, self.refresh_own())
        if not decision.escalate:
            return EscalationOutcome(
                "own", decision,
                detail="handled by own models: " + decision.reason,
                takeover={"continue_goal": req.goal,
                          "via": "own_models"})
        if online is not True:
            return EscalationOutcome(
                "offline", decision,
                detail="escalation needed but offline; queued honestly "
                "instead of pretending: " + decision.reason,
                takeover={"continue_goal": req.goal, "via": "queue",
                          "when": "back online"})
        if kill and kill():
            return EscalationOutcome("killed", decision,
                                     detail="kill switch tripped")
        chain = service_order(req.kind, self.health)
        # Media kinds: only services that can plausibly do them first;
        # a text-only service is a last resort, not a silent failure.
        if req.kind in _MEDIA_EXT:
            capable = [s for s in chain
                       if SERVICES[s].strength(req.kind) >= 50]
            chain = capable + [s for s in chain if s not in capable]
        attempts: List[dict] = []
        sign_in: List[dict] = []
        remaining = _num(req.deadline_s, 0.0, 0.0, 86400.0)
        for index, service in enumerate(chain):
            if kill and kill():
                return EscalationOutcome(
                    "killed", decision, attempts=attempts, sign_in=sign_in,
                    detail="kill switch tripped mid-escalation; "
                    "no result was taken over")
            slots_left = len(chain) - index
            if remaining <= 0:
                break
            per_service = remaining / slots_left
            bridge_ctx = (self.bridge.shared_context(req.goal[:60]) if self.allow_personal else []
                          if self.bridge else [])
            try:
                packet = build_packet(
                    req, service,
                    allow_personal=self.allow_personal,
                    bridge_context=bridge_ctx)
            except ValueError as exc:
                return EscalationOutcome(
                    "refused_privacy", decision, attempts=attempts,
                    detail=exc_note(exc),
                    takeover={"continue_goal": redact(req.goal),
                              "via": "own_models"})
            try:
                result = self.adapter.submit(packet, deadline_s=per_service,
                                             kill=kill)
            except Exception as exc:  # noqa: BLE001 - adapter is untrusted
                result = AdapterResult(
                    "down", detail=f"adapter error: {exc_note(exc)}")
            if not isinstance(result, AdapterResult):
                result = AdapterResult("down", detail="adapter malformed")
            result.elapsed_s = _num(result.elapsed_s, per_service,
                                    0, 86400)
            if not isinstance(result.text, str):
                result.text = ""
            result.text = result.text[:200_000]
            if not isinstance(result.detail, str):
                result.detail = ""
            if not isinstance(result.conversation_ref, str):
                result.conversation_ref = ""
            if not isinstance(result.artifacts, list):
                result.artifacts = []
            remaining -= min(max(result.elapsed_s, 0.0),
                             per_service)
            attempt = {"service": service, "status": result.status,
                       "detail": redact(result.detail)[:300],
                       "packet_hash": packet.packet_hash,
                       "dropped_context": packet.dropped}
            attempts.append(attempt)
            if self.bridge:
                self.bridge.record(service, req.kind, req.goal,
                                   packet.packet_hash, result.status,
                                   result.conversation_ref, result.detail)
            if result.status in ("killed", "kill_failed"):
                # kill_failed stops too: the previous CLI may
                # still be running, so starting another
                # service would compound it (and a tripped
                # kill switch must never be routed around).
                return EscalationOutcome(
                    "killed", decision, attempts=attempts, sign_in=sign_in,
                    detail=("kill switch tripped mid-escalation"
                            if result.status == "killed" else
                            "CLI could not be reaped and may "
                            "still be running; escalation stopped"))
            if result.status == "sign_in_needed":
                svc = SERVICES[service]
                sign_in.append({
                    "service": service, "whatsapp_notify": True,
                    "message": f"JARVIS needs sign-in help: "
                    f"{svc.sign_in_hint}. Task waiting: "
                    f"{redact(req.goal)[:120]}",
                    "hint": svc.sign_in_hint})
                continue
            if result.status != "ok":
                continue
            verification = verify_result(req, result)
            attempt["verification"] = verification.to_dict()
            if not verification.ok:
                attempt["status"] = "bad_result_rejected"
                if self.bridge:
                    self.bridge.record(
                        service, req.kind, req.goal, packet.packet_hash,
                        "bad_result_rejected", result.conversation_ref,
                        "; ".join(verification.reasons))
                continue
            # Take over: result + facts into memory with provenance,
            # then JARVIS continues the original task itself.
            provenance = (f"escalation:{service} "
                          f"conv={result.conversation_ref or 'n/a'} "
                          f"packet={packet.packet_hash}")
            if self.bridge:
                self.bridge.add_fact(
                    "task", f"escalated {req.kind} result",
                    (result.text or req.goal)[:400],
                    source=f"big-ai:{service}", provenance=provenance)
            if self.memory is not None:
                try:
                    self.memory.add_event(
                        f"Escalated {req.kind} to {service}: "
                        f"{redact(req.goal)[:200]} -> verified result",
                        kind="escalation", source=f"big-ai:{service}")
                    if result.text:
                        self.memory.add_fact(
                            f"[{service}] {redact(result.text)[:600]}",
                            source=f"big-ai:{service}")
                except Exception as exc:
                    # Result stands, but provenance memory loss
                    # must be named in the outcome detail.
                    self.last_memory_error = type(exc).__name__
            return EscalationOutcome(
                "done", decision, service=service,
                result_text=result.text, artifacts=result.artifacts,
                verification=verification, attempts=attempts,
                sign_in=sign_in,
                takeover={
                    "continue_goal": req.goal,
                    "continuation": req.continuation or
                    "use the verified result to finish the original task",
                    "result_summary": (result.text or "")[:1000],
                    "artifacts": result.artifacts,
                    "provenance": provenance},
                detail=f"{SERVICES[service].name} result verified; "
                "JARVIS takes over from here"
                + (f" (memory write failed: "
                   f"{self.last_memory_error})"
                   if getattr(self, "last_memory_error", "")
                   else ""))
        if sign_in and all(a["status"] in ("sign_in_needed", "down",
                                           "timeout",
                                           "background_unavailable")
                           for a in attempts):
            status = "sign_in_needed" if any(
                a["status"] == "sign_in_needed" for a in attempts) \
                else "all_unavailable"
        else:
            status = "all_unavailable"
        detail = ("every big AI was unavailable, slow, signed out or "
                  "returned an unusable result; nothing was taken over. "
                  + ("Sign-in help needed (WhatsApp flagged). "
                     if sign_in else "")
                  + "Retry later or let own models attempt a weaker "
                  "answer with that caveat stated.")
        return EscalationOutcome(
            status, decision, attempts=attempts, sign_in=sign_in,
            takeover={"continue_goal": req.goal, "via": "retry_or_own",
                      "caveat": detail},
            detail=detail)

    def status_view(self) -> dict:
        self.refresh_own()
        health = self.health if isinstance(self.health, dict) else {}
        return {
            "services": [
                {"id": s.id, "name": s.name, "url": s.url,
                 "health": health.get(s.id)
                 if health.get(s.id) in ("ok", "unknown", "slow",
                                         "sign_in_needed", "down")
                 else "unknown",
                 "sign_in_hint": s.sign_in_hint,
                 "strengths": {str(k)[:50]: _score(v)
                               for k, v in list(s.strengths.items())[:20]}
                 if isinstance(s.strengths, dict) else {}}
                for s in SERVICES.values()],
            "own": dict(vars(self.own))
            if isinstance(self.own, OwnCapabilities) else {},
            "allow_personal_context": self.allow_personal is True,
            "ledger": self.bridge.ledger(limit=20) if self.bridge else [],
            "policy": "escalate only when own models realistically "
                      "cannot; minimal privacy-filtered packet; "
                      "verified result before takeover",
        }
