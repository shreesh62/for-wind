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

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from friday.profile.fastpath import FastPathRouter
from friday.router.adapter import ChatResult
from friday.router.lifecycle import Lifecycle, classify_error
from friday.router.providers import (ModelSpec, ProviderRegistry,
                                     ProviderSpec, Role, ROLE_BUDGETS,
                                     Sensitivity)
from friday.router.quota import HealthStore, QuotaLedger
from friday.router.vault import KeyVault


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


@dataclass
class Candidate:
    provider: str
    model: str
    score: float
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"provider": self.provider, "model": self.model,
                "score": round(self.score, 4),
                "reasons": self.reasons}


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
        return self.bypass or self.primary is not None

    def to_dict(self) -> dict:
        return {"bypass": self.bypass,
                "bypass_routine": self.bypass_routine,
                "primary": self.primary.to_dict()
                if self.primary else None,
                "fallback": self.fallback.to_dict()
                if self.fallback else None,
                "rejected": self.rejected,
                "deadline_s": self.deadline_s,
                "decision_ms": round(self.decision_ms, 3),
                "explain": self.explain}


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

    def to_dict(self) -> dict:
        return {"ok": self.ok, "text": self.text,
                "provider": self.provider, "model": self.model,
                "tool_calls": self.tool_calls,
                "used_fallback": self.used_fallback,
                "bypass": self.bypass, "detail": self.detail,
                "verified": self.verified,
                "corrected": self.corrected,
                "decision": self.decision.to_dict()
                if self.decision else None}


# Routines the fast path can actually perform. An arbitrary string
# is not a known routine and must never report false success.
KNOWN_ROUTINES = frozenset({
    "open_gmail", "open_maps", "open_youtube", "open_app",
    "web_search", "tell_time", "tell_date", "screenshot",
    "lock_screen"})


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
        now = time.time() if now is None else now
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
            fast = self.fastpath.route(request.command)
            if fast.handled:
                decision.bypass = True
                decision.bypass_routine = fast.routine
                decision.explain = (
                    f"fast path {fast.routine!r}: deterministic GUI "
                    "routine, no model call")
                decision.decision_ms = \
                    (time.perf_counter() - started) * 1000
                return decision

        pins = self._pins(request.role)
        candidates: List[Candidate] = []
        for spec in self.registry.all():
            # 2. privacy gate
            if not self.registry.privacy_allows(
                    spec.id, request.sensitivity):
                decision.rejected.append({
                    "provider": spec.id, "model": "*",
                    "reason": f"privacy: {request.sensitivity.value} "
                              f"data not allowed on "
                              f"{spec.privacy.value} provider"})
                continue
            if spec.id.startswith("local-") and getattr(
                    self.vault, "local_present", {}).get(
                        spec.id) is False:
                decision.rejected.append({
                    "provider": spec.id, "model": "*",
                    "reason": "local model server not detected "
                              "(presence check); start llama.cpp/"
                              "Ollama or use a cloud provider"})
                continue
            if spec.needs_key and not self.vault.has_key(spec.id):
                decision.rejected.append({
                    "provider": spec.id, "model": "*",
                    "reason": "no key saved"})
                continue
            for model in spec.models_for(request.role):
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
                if not allowed:
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": f"breaker: {why}"})
                    continue
                if self._lifecycle_retired(request.role, spec.id,
                                           model.id):
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": "lifecycle: retired"})
                    continue
                headroom, why = self.ledger.headroom(
                    spec, request.role,
                    est_tokens=request.est_context_tokens,
                    model_id=model.id, now=now)
                if not headroom:
                    decision.rejected.append({
                        "provider": spec.id, "model": model.id,
                        "reason": f"quota: {why}"})
                    continue
                candidates.append(self._score(
                    spec, model, request, pins, now))

        candidates.sort(key=lambda c: (
            -c.score,
            self.health.health(c.provider, c.model).latency_ewma_s,
            c.provider, c.model))
        if candidates:
            decision.primary = candidates[0]
        if len(candidates) > 1:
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
                if e.pinned and e.state != "retired"}

    def _lifecycle_retired(self, role: Role, provider: str,
                           model: str) -> bool:
        return any(e.key() == (provider, model)
                   and e.state == "retired"
                   for e in self.lifecycle.chains.get(role, []))

    @staticmethod
    def _capability_reject(spec: ProviderSpec, model: ModelSpec,
                           request: RouteRequest) -> str:
        if request.est_context_tokens > model.context:
            return (f"context {request.est_context_tokens} exceeds "
                    f"model context {model.context}; compact first")
        for modality in request.modalities:
            if modality not in model.modalities:
                return f"modality {modality} not supported"
        if request.needs_tools and not model.tools:
            return "tool calling not supported"
        return ""

    def _score(self, spec: ProviderSpec, model: ModelSpec,
               request: RouteRequest, pins: set,
               now: float) -> Candidate:
        health = self.health.health(spec.id, model.id)
        budget = ROLE_BUDGETS[request.role]
        quality = model.quality * float(budget["quality_weight"])
        latency_penalty = min(
            0.5, health.latency_ewma_s
            / max(1.0, float(budget["deadline_s"])) * 0.5)
        scarcity = self.ledger.scarcity(
            spec, now, model_id=model.id) * 0.2
        failure = (1.0 - health.success_ewma) * 0.5
        tool_penalty = (1.0 - health.tool_valid_ewma) * 0.2 \
            if request.needs_tools else 0.0
        score = quality - latency_penalty - scarcity - failure \
            - tool_penalty
        reasons = [f"quality {quality:.2f}",
                   f"latency ewma {health.latency_ewma_s:.2f}s",
                   f"success ewma {health.success_ewma:.2f}"]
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
            return (f"no eligible model for {request.role.value} / "
                    f"{request.sensitivity.value}: "
                    f"{len(decision.rejected)} candidates rejected "
                    "(see rejected list); add a key, wait for quota "
                    "reset, or use a local model")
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
        with self._lock:
            return self._concurrency.setdefault(
                spec.id,
                threading.Semaphore(max(1, spec.quota.concurrency)))

    def execute(self, request: RouteRequest,
                messages: List[dict], *,
                tools: Optional[List[dict]] = None,
                tool_choice: Any = None,
                structured: bool = False,
                now: Optional[float] = None) -> ExecuteResult:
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
                    text = check.text
                    verified, corrected = check.verified, \
                        check.corrected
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
        decision = self.route(request, now=now)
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
            if not allowed:
                last = f"breaker {why}"
                continue
            semaphore = self._semaphore(spec)
            if not semaphore.acquire(timeout=timeout_s):
                breaker.release_probe()
                last = "provider concurrency cap reached"
                continue
            started = time.monotonic()
            yielded = []
            try:
                adapter = self.vault.adapter(spec.id)
                for delta in adapter.chat_stream(
                        candidate.model, messages,
                        role=request.role,
                        timeout_s=timeout_s):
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
            self.ledger.record(
                spec, candidate.model, request.role, ok=True,
                tokens_out=max(1, len("".join(yielded)) // 4),
                now=now)
            self.health.observe(
                spec.id, candidate.model, ok=True,
                latency_s=time.monotonic() - started, now=now)
            if question and request.role in (
                    Role.EXECUTOR, Role.PLANNER, Role.ANSWER):
                from friday.router.answer_verification import (
                    verify_answer)
                check = verify_answer(question, "".join(yielded))
                if check.corrected:
                    yield (" Correction: " + check.text)
            return
        raise RuntimeError(
            f"primary and fallback stream failed: {last}")

    def _record_stream_failure(self, spec, candidate, request,
                               exc, *, latency_s, now,
                               empty: bool = False) -> str:
        """Classify + ledger + breaker + lifecycle, sync parity."""
        status = int(getattr(exc, "status", 0) or 0)
        detail = str(getattr(exc, "detail", "") or exc)[:300]
        headers = getattr(exc, "headers", {}) or {}
        error = classify_error(status, headers, detail=detail,
                               empty=empty, now=now)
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
                f"{spec.name} rejected the saved key; check it in "
                "Settings -> Providers. Routing avoids it until "
                "the key changes.", kind="key")
        if error.kind == "privacy_policy_unavailable":
            return (f"{spec.id} refused under "
                    "data_collection=deny (privacy kept, not "
                    "weakened); model quarantined, fallback used")
        return detail or error.kind

    def _data_answer(self, question: str) -> Optional[ExecuteResult]:
        try:
            from friday.abilities.adapters import chat_data_answer
            data = chat_data_answer(question, self.data_roots)
        except Exception:
            return None
        if data is None:
            return None
        return ExecuteResult(
            ok=True, text=data.get("text", ""), bypass=True,
            provider="abilities", model=data.get("engine", "data"),
            detail=("exact data answer via "
                    + str(data.get("engine", "data"))
                    + ("; " + data["detail"] if data.get("detail")
                       else "")),
            verified=bool(data.get("ok")),
            corrected=not bool(data.get("ok")))

    def _execute_subtasks(self, request, messages, question, *,
                          now) -> Optional[ExecuteResult]:
        from friday.router.answer_verification import (
            isolated_prompt, split_subtasks)
        subtasks = split_subtasks(question)
        if len(subtasks) < 2:
            return None
        deadline = float(request.deadline_s
                         or ROLE_BUDGETS[request.role]["deadline_s"])
        share = max(5.0, deadline / len(subtasks))
        parts, failures = [], []
        for i, subtask in enumerate(subtasks, 1):
            sub_request = RouteRequest(
                role=request.role, sensitivity=request.sensitivity,
                est_context_tokens=request.est_context_tokens,
                needs_tools=request.needs_tools,
                modalities=request.modalities, hard=request.hard,
                deadline_s=share, isolated=True)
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
        timeout_s = decision_timeout(request) \
            if timeout_s is None else max(0.0, timeout_s)
        spec = self.registry.get(candidate.provider)
        breaker = self.health.breaker(spec.id, candidate.model)
        allowed, why = breaker.allows(now)
        if not allowed:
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
                text = "\n".join(str(m.get("content", ""))
                                 for m in messages)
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
        # Deadline honesty: a slow success past deadline counts as a
        # miss for health purposes but is still returned if usable.
        error = classify_error(
            result.status, result.headers,
            detail=result.detail,
            empty=(result.status == 200 and not result.ok),
            tool_valid=result.tool_json_valid, now=now)
        result.error_kind = error.kind
        self.ledger.record(spec, candidate.model, request.role,
                           ok=result.ok,
                           tokens_in=result.tokens_in,
                           tokens_out=result.tokens_out, now=now)
        self.health.observe(
            spec.id, candidate.model, ok=result.ok,
            latency_s=result.latency_s,
            tool_valid=result.tool_json_valid,
            error_kind="" if result.ok else error.kind,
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
                f"{spec.name} rejected the saved key; check it in "
                "Settings -> Providers. Routing avoids it until "
                "the key changes.", kind="key")
        return result


def decision_timeout(request: RouteRequest) -> float:
    return float(ROLE_BUDGETS[request.role]["deadline_s"])


def _model_family(model: str) -> str:
    """Upstream family key: same weights on two providers are the
    same outage, not a fallback."""
    import re as _re
    base = model.rsplit("/", 1)[-1].lower().replace(":free", "")
    base = _re.sub(r"-\d+(\.\d+)?b(-a\d+b)?$", "", base)
    return base


def _last_user_text(messages: List[dict]) -> str:
    """The user's actual question, without injected memory context
    (memory numbers must not pollute arithmetic verification)."""
    for message in reversed(messages or []):
        if message.get("role") != "user":
            continue
        content = message.get("content", "")
        if not isinstance(content, str):
            return ""
        if "\n\nUser: " in content:
            return content.rsplit("\n\nUser: ", 1)[1].strip()
        return content.strip()
    return ""
