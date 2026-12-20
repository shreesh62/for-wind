"""Big-AI escalation + memory bridge (slice 8).

JARVIS escalates to a big AI (ChatGPT / Claude / Gemini / Muse in
real Chrome, operated like a human through the operator/background
lane abstractions) ONLY when its own models realistically cannot do
the task: image/video generation it lacks, critical reasoning well
above its own ceiling, long research beyond its context/source
budget, or code beyond local ability. Everything else stays home:
escalation costs latency, quota and privacy, so the assessment is
threshold-based, cost/latency aware, and always gives an honest
reason either way.

Delegation is GUI-human-like, never a connector/API: an adapter
receives a minimal, privacy-filtered prompt packet and drives the
service surface (open, check sign-in, paste, wait, extract,
download). Tests use fakes; no real login happens here. If sign-in
is needed the state is reported explicitly (flagged for a WhatsApp
message to the user) and the fallback chain tries the next big AI;
the result is never blank. Results are verified before JARVIS
takes over and continues the original task, and facts/results land
in the memory bridge with provenance.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

KINDS = ("image_gen", "video_gen", "critical_reasoning",
         "long_research", "code", "general")
SENSITIVITIES = ("public", "personal", "secret")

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
        return self.strengths.get(kind, self.strengths.get("general", 50))


SERVICES: Dict[str, BigAIService] = {
    "chatgpt": BigAIService(
        "chatgpt", "ChatGPT", "https://chatgpt.com",
        {"image_gen": 95, "video_gen": 70, "critical_reasoning": 92,
         "long_research": 90, "code": 90, "general": 90},
        "Sign in to ChatGPT in the JARVIS Chrome window", 75.0),
    "claude": BigAIService(
        "claude", "Claude", "https://claude.ai",
        {"image_gen": 20, "video_gen": 10, "critical_reasoning": 95,
         "long_research": 88, "code": 96, "general": 92},
        "Sign in to Claude in the JARVIS Chrome window", 70.0),
    "gemini": BigAIService(
        "gemini", "Gemini", "https://gemini.google.com",
        {"image_gen": 90, "video_gen": 95, "critical_reasoning": 88,
         "long_research": 94, "code": 85, "general": 88},
        "Sign in to Gemini (Google account) in the JARVIS Chrome window",
        65.0),
    "muse": BigAIService(
        "muse", "Muse", "https://www.meta.ai",
        {"image_gen": 85, "video_gen": 80, "critical_reasoning": 85,
         "long_research": 84, "code": 82, "general": 86},
        "Sign in to Muse in the JARVIS Chrome window", 60.0),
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
        return self.local_available or self.cloud_available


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
        return vars(self).copy()


# Thresholds: escalate only on a real gap, not a marginal one.
REASONING_MARGIN = 12
CODE_MARGIN = 12
REASONING_FLOOR = 72
CODE_FLOOR = 75


def assess(req: EscalationRequest,
           own: Optional[OwnCapabilities] = None) -> Assessment:
    own = own or OwnCapabilities()
    if req.kind not in KINDS:
        raise ValueError(f"unknown escalation kind: {req.kind}")
    req.sensitivity = str(req.sensitivity).strip().lower()
    if req.sensitivity in ("private", "confidential"):
        req.sensitivity = "personal"
    if req.sensitivity not in SENSITIVITIES:
        # Unknown = treat as secret (fail closed), never public.
        req.sensitivity = "secret"
    if req.stakes not in ("low", "normal", "high", "critical"):
        raise ValueError(f"unknown stakes: {req.stakes}")
    for name, value in (("difficulty", req.difficulty),
                        ("quality_needed", req.quality_needed)):
        if not 0 <= value <= 100:
            raise ValueError(f"{name} must be 0..100")
    if req.context_tokens < 0 or req.sources_needed < 0 \
            or req.deadline_s <= 0:
        raise ValueError("context/sources/deadline must be positive")
    if not (req.goal or "").strip():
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
    health = health or {}
    # Muse has no sanctioned CLI: never waste a deadline slot.
    ids = [s for s in (preferred or SERVICES)
           if s in SERVICES and s != "muse"]
    for sid in SERVICES:
        if sid == "muse":
            continue
        if sid not in ids:
            ids.append(sid)
    penalty = {"ok": 0, "unknown": 5, "slow": 25,
               "sign_in_needed": 60, "down": 100}
    return sorted(ids, key=lambda sid: (
        penalty.get(health.get(sid, "unknown"), 5)
        - SERVICES[sid].strength(kind)))


# ---------------------------------------------------------------- privacy
_SECRET_PATTERNS = [
    (re.compile(r"\b(?:sk|nvapi|ghp|gho|xox[baprs])[-_][A-Za-z0-9\-_]{8,}\b"),
     "[redacted-key]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted-key]"),
    (re.compile(r"(?i)\b(password|passwd|otp|pin|cvv|secret|api[_ ]?key|"
                r"access[_ ]?token)\b\s*(?:is|hai|[:=])\s*\S+"),
     r"\1=[redacted]"),
    (re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"),
     "[redacted-card]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
     "[redacted-email]"),
    (re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s-]?)?\d{10}(?!\d)"),
     "[redacted-phone]"),
    (re.compile(r"(?i)\b\d{6}\b(?=\s*(?:is your|otp|code))"),
     "[redacted-code]"),
]
_FORBIDDEN_WORDS = ()  # redacted forms are safe to send


def redact(text: str) -> str:
    out = text or ""
    for pattern, repl in _SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def leak_scan(text: str,
              forbidden: Sequence[str] = ()) -> List[str]:
    """Return leak descriptions; empty means the packet is clean."""
    leaks = []
    for pattern, _ in _SECRET_PATTERNS:
        for match in pattern.finditer(text or ""):
            match = match.group(0)
            token = match if isinstance(match, str) else match[0]
            if "redacted" not in str(token):
                leaks.append(f"secret-like pattern: {pattern.pattern[:40]}")
                break
    lowered = (text or "").lower()
    for word in _FORBIDDEN_WORDS:
        if word in lowered:
            leaks.append(f"forbidden phrase: {word}")
    for item in forbidden:
        if item and item in (text or ""):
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
        return vars(self).copy()


def build_packet(req: EscalationRequest, service: str, *,
                 allow_personal: bool = False,
                 max_context_chars: int = 6000,
                 bridge_context: Sequence[str] = ()) -> PromptPacket:
    """Minimal-context packet: goal + most relevant safe context only.

    Secret items never leave. Personal items leave only when the
    profile toggle allows it, and even then secret-looking spans are
    redacted. The packet is leak-scanned before it can be sent.
    """
    if service not in SERVICES:
        raise ValueError(f"unknown big AI service: {service}")
    _sens = str(req.sensitivity).strip().lower()
    if _sens in ("secret",) or _sens not in (
            "public", "personal", "private", "confidential"):
        raise ValueError(
            "secret/unknown sensitivity: prompt packet refused")
    dropped: List[str] = []
    kept: List[str] = []
    labels: List[str] = []
    budget = max_context_chars
    items = sorted(req.context, key=lambda i: -i.relevance)
    for item in items:
        _isens = str(item.sensitivity).strip().lower()
        if _isens not in ("public", "personal", "private",
                          "confidential"):
            dropped.append(f"{item.label}: secret/unknown, never sent")
            continue
        if _isens in ("personal", "private", "confidential") \
                and not allow_personal:
            dropped.append(f"{item.label}: personal, toggle off")
            continue
        text = redact(item.text.strip())
        if not text:
            continue
        if len(text) > budget:
            if budget < 200:
                dropped.append(f"{item.label}: over minimal-context budget")
                continue
            text = text[:budget] + " …[truncated]"
        budget -= len(text)
        kept.append(f"[{item.label}] {text}")
        labels.append(item.label)
    for fact in (bridge_context if allow_personal else ()):
        text = redact(str(fact).strip())[:500]
        if text and budget > 200:
            kept.append(f"[shared memory] {text}")
            labels.append("shared memory")
            budget -= len(text)
    goal = redact(req.goal.strip())[:4000]
    lines = [f"Task ({req.kind}): {goal}"]
    if kept:
        lines.append("\nContext (only what is needed):\n" + "\n".join(kept))
    if req.expected_output:
        lines.append(f"\nReturn: {redact(req.expected_output)[:1000]}")
    if req.verify_terms:
        lines.append("Make sure the answer covers: "
                     + ", ".join(redact(t) for t in req.verify_terms[:12]))
    lines.append("\nAnswer directly and completely. If you cannot do "
                 "this, say so plainly instead of guessing.")
    prompt = "\n".join(lines)
    leaks = leak_scan(prompt)
    if leaks:  # last-resort scrub; a leaking packet must never ship
        prompt = redact(prompt)
        leaks = leak_scan(prompt)
        if leaks:
            raise ValueError(f"prompt packet failed privacy scan: {leaks}")
    return PromptPacket(
        service=service, prompt=prompt, goal=goal, kind=req.kind,
        expected_output=req.expected_output,
        verify_terms=list(req.verify_terms), context_labels=labels,
        dropped=dropped,
        packet_hash=hashlib.sha256(prompt.encode()).hexdigest()[:16])


# ---------------------------------------------------------------- adapters
@dataclass
class AdapterResult:
    status: str            # ok | sign_in_needed | down | timeout |
    #                        bad_result | background_unavailable | killed
    text: str = ""
    artifacts: List[dict] = field(default_factory=list)
    conversation_ref: str = ""
    detail: str = ""
    elapsed_s: float = 0.0


class FakeAdapter:
    """Scripted adapter for tests: no browser, no login, no network."""

    def __init__(self, outcomes: Dict[str, Any]) -> None:
        self.outcomes = outcomes       # service -> AdapterResult|callable
        self.calls: List[PromptPacket] = []

    def submit(self, packet: PromptPacket, *, deadline_s: float,
               kill: Optional[Callable[[], bool]] = None) -> AdapterResult:
        self.calls.append(packet)
        if kill and kill():
            return AdapterResult("killed", detail="kill switch tripped")
        outcome = self.outcomes.get(packet.service)
        if outcome is None:
            return AdapterResult("down", detail="no fake outcome scripted")
        if callable(outcome):
            outcome = outcome(packet)
        if outcome.elapsed_s > deadline_s:
            return AdapterResult(
                "timeout", detail=f"{packet.service} exceeded "
                f"{deadline_s:.0f}s deadline",
                elapsed_s=outcome.elapsed_s)
        if kill and kill():
            return AdapterResult("killed",
                                 detail="kill switch tripped mid-task")
        return outcome


class GuiDelegationAdapter:
    """Human-like GUI delegation in real Chrome via an operator callable.

    The operator (slice 3 human operator / background lane on the PC)
    receives explicit human steps and returns what it saw. Without an
    operator attached this reports background_unavailable honestly
    instead of pretending. SendInput-style foreground actions are
    refused in the background lane.
    """

    def __init__(self, operator: Optional[Callable[[dict], dict]] = None,
                 lane: str = "background") -> None:
        self.operator = operator
        self.lane = lane

    def steps_for(self, packet: PromptPacket) -> List[dict]:
        svc = SERVICES[packet.service]
        action = "cdp_input" if self.lane == "background" else "keystroke"
        return [
            {"action": "open", "target": svc.url, "lane": self.lane,
             "expect": "chat input or sign-in page"},
            {"action": "check_sign_in", "target": svc.id,
             "lane": self.lane,
             "expect": "signed in; if sign-in page, stop and report"},
            {"action": action, "target": "chat input",
             "text": packet.prompt, "lane": self.lane,
             "expect": "prompt visible in input"},
            {"action": action, "target": "send button", "lane": self.lane,
             "expect": "generation started"},
            {"action": "wait_extract", "target": "latest answer",
             "lane": self.lane,
             "expect": "answer complete, not still generating"},
            {"action": "download_artifacts", "target": "generated media",
             "lane": self.lane,
             "expect": "image/video files downloaded if present"},
        ]

    def submit(self, packet: PromptPacket, *, deadline_s: float,
               kill: Optional[Callable[[], bool]] = None) -> AdapterResult:
        if self.lane == "background":
            for step in self.steps_for(packet):
                if step["action"] in ("send_input", "keystroke",
                                      "mouse_move", "foreground_click"):
                    return AdapterResult(
                        "background_unavailable",
                        detail="foreground input refused in background lane")
        if kill and kill():
            return AdapterResult("killed", detail="kill switch tripped")
        if self.operator is None:
            return AdapterResult(
                "background_unavailable",
                detail="no Chrome operator attached on this machine yet; "
                "attach the human operator/background lane on the PC")
        started = time.monotonic()
        try:
            seen = self.operator({
                "service": packet.service,
                "url": SERVICES[packet.service].url,
                "steps": self.steps_for(packet),
                "deadline_s": deadline_s,
                "kill": kill,
            }) or {}
        except Exception as exc:  # operator failure is data
            return AdapterResult("down",
                                 detail=f"operator error: {exc}"[:300],
                                 elapsed_s=time.monotonic() - started)
        elapsed = time.monotonic() - started
        if kill and kill():
            return AdapterResult("killed",
                                 detail="kill switch tripped mid-task",
                                 elapsed_s=elapsed)
        status = str(seen.get("status", "down"))
        if status not in ("ok", "sign_in_needed", "down", "timeout",
                          "background_unavailable"):
            status = "down"
        if elapsed > deadline_s and status == "ok":
            status = "timeout"
        return AdapterResult(
            status, text=str(seen.get("text", ""))[:200_000],
            artifacts=list(seen.get("artifacts", []))[:20],
            conversation_ref=str(seen.get("conversation_ref", "")),
            detail=str(seen.get("detail", ""))[:500], elapsed_s=elapsed)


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
        import shutil
        cmd = self.COMMANDS.get(service) or []
        if not cmd:
            return False
        return bool((self._which or shutil.which)(cmd[0]))

    def submit(self, packet: PromptPacket, *, deadline_s: float,
               kill: Optional[Callable[[], bool]] = None
               ) -> AdapterResult:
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
                import subprocess
                proc = subprocess.run(
                    cmd, input=packet.prompt, capture_output=True,
                    text=True, timeout=max(1.0, deadline_s))
                text, code = proc.stdout, proc.returncode
                if code != 0 and not text.strip():
                    text = proc.stderr
        except Exception as exc:
            return AdapterResult(
                "timeout" if "Timeout" in type(exc).__name__
                else "down",
                detail=f"CLI handoff failed: {exc}"[:300],
                elapsed_s=time.monotonic() - started)
        elapsed = time.monotonic() - started
        if kill and kill():
            return AdapterResult("killed",
                                 detail="kill switch tripped",
                                 elapsed_s=elapsed)
        if code != 0 or not str(text).strip():
            return AdapterResult(
                "down", detail=f"CLI exited {code}: "
                               f"{str(text)[:200]}",
                elapsed_s=elapsed)
        return AdapterResult("ok", text=str(text)[:200_000],
                             conversation_ref=f"cli:{cmd[0]}",
                             elapsed_s=elapsed)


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
        return vars(self).copy()


def verify_result(req: EscalationRequest,
                  result: AdapterResult) -> Verification:
    reasons: List[str] = []
    if result.status != "ok":
        return Verification(False, 0.0, [f"status {result.status}"])
    text = (result.text or "").strip()
    lowered = text.lower()
    if req.kind in _MEDIA_EXT:
        good = [a for a in result.artifacts
                if str(a.get("name", "")).lower().endswith(
                    _MEDIA_EXT[req.kind])
                and int(a.get("size_bytes", 0) or 0) > 1024]
        if not good:
            reasons.append(f"no usable {req.kind} artifact downloaded")
            return Verification(False, 0.1, reasons)
        return Verification(True, 0.95,
                            [f"{len(good)} artifact(s) verified"])
    min_len = {"critical_reasoning": 200, "long_research": 300,
               "code": 80}.get(req.kind, 40)
    if len(text) < min_len:
        reasons.append(f"answer too short ({len(text)} < {min_len} chars)")
    if any(r in lowered[:400] for r in _REFUSALS):
        reasons.append("answer looks like a refusal/error/login page")
    score = 1.0
    if req.verify_terms:
        hits = sum(1 for t in req.verify_terms
                   if t.lower() in lowered)
        score = hits / len(req.verify_terms)
        if score < 0.6:
            reasons.append(f"covers only {hits}/{len(req.verify_terms)} "
                           "required points")
    if req.kind == "code" and not re.search(
            r"```|def |class |function |=>|import ", text):
        reasons.append("code answer contains no code")
    if req.kind == "long_research":
        urls = re.findall(r"https?://\S+", text)
        if req.sources_needed and len(urls) < min(3, req.sources_needed):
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
        self._conn = sqlite3.connect(str(self.dir / "escalation.db"),
                                     check_same_thread=False)
        self._conn.executescript("""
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
        self._conn.commit()

    # -- ledger ------------------------------------------------------
    def record(self, service: str, kind: str, goal: str, packet_hash: str,
               status: str, conversation_ref: str = "",
               detail: str = "") -> str:
        ref = uuid.uuid4().hex[:12]
        with self._lock:
            self._conn.execute(
                "INSERT INTO ledger VALUES (?,?,?,?,?,?,?,?,?)",
                (ref, time.time(), service, kind, redact(goal)[:500], packet_hash,
                 status, conversation_ref[:300], detail[:500]))
            self._conn.commit()
        return ref

    def ledger(self, service: str = "", limit: int = 50) -> List[dict]:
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
        value = redact(value.strip())[:1000]
        if not subject or not predicate or not value:
            return {"status": "rejected", "reason": "empty fact"}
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
                (ref, time.time(), subject[:200], predicate[:200], value,
                 source[:100], provenance[:500], status, digest))
            if conflicts:
                self._conn.execute(
                    "UPDATE bridge_facts SET status='contested' WHERE "
                    "lower(subject)=lower(?) AND "
                    "lower(predicate)=lower(?) AND status='active'",
                    (subject, predicate))
            self._conn.commit()
        return {"status": status, "id": ref,
                "conflicts_with": [c[0] for c in conflicts]}

    def facts(self, subject: str = "") -> List[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,subject,predicate,value,source,provenance,"
                "status FROM bridge_facts "
                + ("WHERE lower(subject)=lower(?) " if subject else "")
                + "ORDER BY ts", (subject,) if subject else ()).fetchall()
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
        return {"version": 1, "facts": [
            {k: f[k] for k in ("subject", "predicate", "value", "source",
                               "provenance")}
            for f in self.facts() if f["status"] in ("active",
                                                      "contested")]}

    def import_sync(self, payload: dict) -> dict:
        added = duplicates = contested = 0
        for fact in (payload or {}).get("facts", [])[:5000]:
            if not isinstance(fact, dict):
                continue
            out = self.add_fact(
                str(fact.get("subject", "")), str(fact.get("predicate", "")),
                str(fact.get("value", "")),
                source=str(fact.get("source", "sync")),
                provenance=str(fact.get("provenance", "sync import")))
            if out["status"] == "duplicate":
                duplicates += 1
            elif out["status"] == "contested":
                contested += 1
                added += 1
            elif out["status"] == "active":
                added += 1
        return {"added": added, "duplicates": duplicates,
                "contested": contested}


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
        return {
            "status": self.status,
            "assessment": self.assessment.to_dict(),
            "service": self.service,
            "result_text": self.result_text[:20000],
            "artifacts": self.artifacts,
            "verification": (self.verification.to_dict()
                             if self.verification else None),
            "attempts": self.attempts, "sign_in": self.sign_in,
            "takeover": self.takeover, "detail": self.detail,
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
        self.allow_personal = allow_personal
        self.memory = memory          # ProfileMemory-like, optional
        self.health = health or {}

    def refresh_own(self) -> OwnCapabilities:
        if self.capabilities_provider is not None:
            try:
                fresh = self.capabilities_provider()
            except Exception:
                fresh = None
            if fresh is not None:
                self.own = fresh
        return self.own

    def run(self, req: EscalationRequest, *,
            kill: Optional[Callable[[], bool]] = None,
            online: bool = True) -> EscalationOutcome:
        decision = assess(req, self.refresh_own())
        if not decision.escalate:
            return EscalationOutcome(
                "own", decision,
                detail="handled by own models: " + decision.reason,
                takeover={"continue_goal": req.goal,
                          "via": "own_models"})
        if not online:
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
        remaining = float(req.deadline_s)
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
                    detail=str(exc),
                    takeover={"continue_goal": redact(req.goal),
                              "via": "own_models"})
            result = self.adapter.submit(packet, deadline_s=per_service,
                                         kill=kill)
            remaining -= min(max(result.elapsed_s, 0.0),
                             per_service)
            attempt = {"service": service, "status": result.status,
                       "detail": result.detail[:300],
                       "packet_hash": packet.packet_hash,
                       "dropped_context": packet.dropped}
            attempts.append(attempt)
            if self.bridge:
                self.bridge.record(service, req.kind, req.goal,
                                   packet.packet_hash, result.status,
                                   result.conversation_ref, result.detail)
            if result.status == "killed":
                return EscalationOutcome(
                    "killed", decision, attempts=attempts, sign_in=sign_in,
                    detail="kill switch tripped mid-escalation")
            if result.status == "sign_in_needed":
                svc = SERVICES[service]
                sign_in.append({
                    "service": service, "whatsapp_notify": True,
                    "message": f"JARVIS needs sign-in help: "
                    f"{svc.sign_in_hint}. Task waiting: "
                    f"{req.goal[:120]}",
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
                            f"[{service}] {result.text[:600]}",
                            source=f"big-ai:{service}")
                except Exception:
                    pass  # memory write failure never loses the result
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
                "JARVIS takes over from here")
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
        return {
            "services": [
                {"id": s.id, "name": s.name, "url": s.url,
                 "health": self.health.get(s.id, "unknown"),
                 "sign_in_hint": s.sign_in_hint,
                 "strengths": s.strengths}
                for s in SERVICES.values()],
            "own": vars(self.own),
            "allow_personal_context": self.allow_personal,
            "ledger": self.bridge.ledger(limit=20) if self.bridge else [],
            "policy": "escalate only when own models realistically "
                      "cannot; minimal privacy-filtered packet; "
                      "verified result before takeover",
        }
