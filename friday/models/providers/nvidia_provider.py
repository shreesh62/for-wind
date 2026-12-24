"""NVIDIA NIM provider — wraps NVIDIA NIM free API endpoints.

NVIDIA NIM provides free inference for many models. The registry below lists only
models VERIFIED responsive on the free tier (latency-probed); catalog membership
alone is not enough — some listed models hang, return HTTP 410/404, or emit empty
content via a separate reasoning channel. Representative verified models:
- Primary general (reasoning/coding/prose, clean+fast): qwen/qwen3.5-397b-a17b
- General failover: mistralai/mistral-medium-3.5-128b
- Reasoning models (failover only; empty content on small budgets): openai/gpt-oss-120b, openai/gpt-oss-20b
- Vision: meta/llama-3.2-90b-vision-instruct
- Safety: meta/llama-guard-4-12b
- Embedding: nvidia/nv-embed-v1

All accessed via OpenAI-compatible API at integrate.api.nvidia.com.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, List, Optional

try:
    import httpx
except ImportError:
    httpx = None  # type: ignore

from friday.models.router import ModelCapability, ModelInfo, ModelResponse
from friday.exc_note import exc_note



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

def _is_finite_number(value) -> bool:
    """math.isfinite that survives huge ints (10**400 raises
    OverflowError in float conversion, crashing the caller)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


async def _post_capped(client, url, *, payload, headers, cap):
    """POST with a streaming hard cap on the response body.

    Returns (status, headers, body_prefix_bytes). Reading stops
    at ``cap``; a truncated JSON body then fails parse honestly
    instead of buffering an unbounded response.
    """
    if isinstance(cap, bool) or not isinstance(cap, int) \
            or cap <= 0:
        cap = 4_000_000
    cap = min(cap, 16_000_000)
    headers = {**headers, "Accept-Encoding": "identity"}
    async with client.stream(
            "POST", url, json=payload, headers=headers) as resp:
        out = bytearray()
        async for chunk in resp.aiter_raw():
            if len(out) >= cap:
                break
            if isinstance(chunk, (bytes, bytearray)):
                out += chunk[:cap - len(out)]
        return resp.status_code, resp.headers, bytes(out)


NVIDIA_API_BASE = "https://integrate.api.nvidia.com/v1"


@dataclass
class NvidiaConfig:
    """Configuration for NVIDIA NIM provider."""

    api_key: str = field(default="", repr=False)
    base_url: str = NVIDIA_API_BASE
    # qwen3.5-397b-a17b is the responsive default: on the free NIM tier it answers
    # in ~1-2s with CLEAN content in `message.content`.
    #
    # NOTE (verified via latency probe): the gpt-oss family are *reasoning* models —
    # they emit chain-of-thought into `message.reasoning_content` FIRST, which is
    # billed against `max_tokens`. On the small token budgets the Operator loop uses,
    # reasoning consumes the whole budget and `message.content` comes back EMPTY
    # (finish_reason="length"). Empty content is not an exception, so the router
    # cannot fail over — the Operator just loops until the benchmark times out. They
    # are therefore demoted to failover priority and never lead a capability.
    default_model: str = "qwen/qwen3.5-397b-a17b"
    # 3 attempts (2 retries) absorbs the free tier's sporadic 5xx / rate-limit blips
    # without materially slowing genuine failures (successful calls return in ~2-4s).
    max_retries: int = 3
    timeout: float = 60.0

    def __post_init__(self):
        if not isinstance(self.api_key, str):
            self.api_key = ""
        else:
            # Whitespace/control inside a key would break or
            # smuggle into the auth header; a placeholder is
            # not a key. Either way it is absent, so the
            # vault/env fallback decides.
            from friday.placeholder_keys import is_placeholder_key
            key = self.api_key.strip()
            if (not key or len(key) > 8192
                    or key != self.api_key
                    or any(ch.isspace() or ord(ch) < 0x20
                           or ord(ch) == 0x7F for ch in key)
                    or is_placeholder_key(key)):
                self.api_key = ""
            else:
                self.api_key = key
        # Host-locked: the NVIDIA key + payload must never be
        # redirected by config to an arbitrary/userinfo host
        # (localhost.evil.example is not loopback). Local NIM
        # on exact loopback stays allowed.
        from urllib.parse import urlparse as _urlparse
        _url = self.base_url.strip()[:512] \
            if isinstance(self.base_url, str) else ""
        _parsed = _urlparse(_url)
        _host = (_parsed.hostname or "").lower().rstrip(".")
        try:
            _port = _parsed.port
        except ValueError:
            _port = -1
        _ok = not any(ch.isspace() or ord(ch) < 0x20
                      or ord(ch) == 0x7F or ch == "\\"
                      for ch in _url) \
            and (_port is None or 1 <= _port <= 65535) \
            and not _parsed.username and not _parsed.password \
            and not _parsed.query and not _parsed.fragment and (
                (_parsed.scheme == "https" and (
                    _host == "nvidia.com"
                    or _host.endswith(".nvidia.com")))
                or (_parsed.scheme in ("http", "https") and _host in (
                    "localhost", "127.0.0.1", "::1")))
        self.base_url = _url.rstrip("/") if _ok else NVIDIA_API_BASE
        if not isinstance(self.default_model, str) \
                or not self.default_model.strip():
            self.default_model = "qwen/qwen3.5-397b-a17b"
        self.default_model = self.default_model.strip()[:256]
        if isinstance(self.max_retries, bool) or not isinstance(
                self.max_retries, int):
            self.max_retries = 3
        self.max_retries = max(1, min(self.max_retries, 5))
        if isinstance(self.timeout, bool) or not isinstance(
                self.timeout, (int, float)) or not _is_finite_number(
                self.timeout):
            self.timeout = 60.0
        self.timeout = max(1.0, min(float(self.timeout), 300.0))


class NvidiaProvider:
    """NVIDIA NIM API provider implementing the ModelProvider protocol.

    Uses OpenAI-compatible chat completions endpoint.
    Supports vision, reasoning, coding, summarization, and embedding.
    """

    AVAILABLE_MODELS: List[ModelInfo] = [
        # --- Reasoning / Decomposition (Tier 1: fast + accurate, verified) ---
        # NOTE (free-tier availability, verified 2024): three formerly-listed models
        # became unusable on the free NIM endpoint and were removed —
        #   * qwen/qwen3-next-80b-a3b-instruct  — hangs to timeout
        #   * meta/llama-3.3-70b-instruct       — hangs to timeout
        #   * qwen/qwen3-coder-480b-a35b-instruct — HTTP 410 Gone (retired)
        # The gpt-oss models below are the responsive general reasoning/coding tier
        # (~1-2s). gpt-oss-120b is the top general model (reasoning + coding + prose);
        # gpt-oss-20b is the fast lightweight option.
        # qwen3.5-397b-a17b — large sparse MoE (17B active), ~1.1-1.3s, CLEAN content
        # (no reasoning-channel trap). This is the PRIMARY general model: it leads
        # every text capability so the router never selects a gpt-oss reasoning model
        # (which returns empty content on small budgets — see NvidiaConfig note).
        ModelInfo(
            provider="nvidia",
            model_id="qwen/qwen3.5-397b-a17b",
            capabilities=[
                ModelCapability.REASONING,
                ModelCapability.CODING,
                ModelCapability.CONVERSATION,
                ModelCapability.SUMMARIZATION,
                ModelCapability.CLASSIFICATION,
            ],
            max_tokens=8192,
            supports_streaming=True,
            cost_per_1k_tokens=0.0,
            priority=12,
            rate_limit_rpm=20,
        ),
        # mistral-medium-3.5-128b — clean output, reliable general FAILOVER below
        # qwen. (Latency varies on the free tier: ~1-20s; kept as failover, not
        # primary, so its occasional slowness never gates the Operator loop.)
        ModelInfo(
            provider="nvidia",
            model_id="mistralai/mistral-medium-3.5-128b",
            capabilities=[
                ModelCapability.REASONING,
                ModelCapability.CONVERSATION,
                ModelCapability.SUMMARIZATION,
            ],
            max_tokens=8192,
            supports_streaming=True,
            cost_per_1k_tokens=0.0,
            priority=11,
            rate_limit_rpm=30,
        ),
        # gpt-oss-120b — strong reasoning + coding, but a REASONING model that returns
        # empty content on small token budgets (see NvidiaConfig note). Demoted to
        # failover priority so it never leads; the complete() empty-content guard
        # bumps the budget and retries if it is ever selected directly.
        ModelInfo(
            provider="nvidia",
            model_id="openai/gpt-oss-120b",
            capabilities=[
                ModelCapability.REASONING,
                ModelCapability.CODING,
                ModelCapability.CONVERSATION,
                ModelCapability.SUMMARIZATION,
                ModelCapability.CLASSIFICATION,
            ],
            max_tokens=8192,
            supports_streaming=True,
            cost_per_1k_tokens=0.0,
            priority=6,
            rate_limit_rpm=30,
            # Measured: times out (>45s) and the provider retries 3x before raising,
            # so being tried early cost ~135s of pure waste per process. Pushed to
            # last resort on the interactive capabilities; the runtime circuit
            # breaker also removes it after repeated failures, but ordering avoids
            # paying for it even once.
            capability_priority={
                ModelCapability.CONVERSATION: 1,
                ModelCapability.CLASSIFICATION: 1,
            },
        ),
        # gpt-oss-20b — fast lightweight reasoning model; same reasoning-channel
        # caveat as gpt-oss-120b. Failover only.
        ModelInfo(
            provider="nvidia",
            model_id="openai/gpt-oss-20b",
            capabilities=[
                ModelCapability.REASONING,
                ModelCapability.CLASSIFICATION,
                ModelCapability.SUMMARIZATION,
                ModelCapability.CONVERSATION,
            ],
            max_tokens=8192,
            supports_streaming=True,
            cost_per_1k_tokens=0.0,
            priority=5,
            rate_limit_rpm=40,
            # LEADS CONVERSATION (measured 1.0s vs ~25s for the next working model).
            # Conversational replies are interactive by definition, so latency is the
            # dominant quality factor there. Second for classification behind the
            # 4B model. Reasoning is deliberately left at the global priority: the
            # reasoning-channel empty-content caveat above makes it a poor lead for
            # synthesis, and failover still reaches it.
            capability_priority={
                ModelCapability.CONVERSATION: 18,
                ModelCapability.CLASSIFICATION: 16,
            },
        ),
        # NOTE: several catalog models were probed and rejected — they return EMPTY
        # `content` because they emit into a separate reasoning channel our extractor
        # does not read (minimaxai/minimax-m2.7, nvidia/llama-3.3-nemotron-super-49b-v1.5,
        # stepfun-ai/step-3.7-flash, nvidia/nvidia-nemotron-nano-9b-v2). Do not add them
        # to the general path without handling the reasoning-channel response shape.
        # --- Safety / Content Moderation (verified) ---
        # Used to gate risky actions (send/email/post) and screen generated
        # content before delivery. See ADR for the safety gate.
        ModelInfo(
            provider="nvidia",
            model_id="meta/llama-guard-4-12b",
            capabilities=[ModelCapability.CLASSIFICATION],
            # A moderation model, not a general classifier: it rejects a plain
            # single-turn chat shape with HTTP 400 ("roles must alternate"). At its
            # global priority of 10 it LED general classification and failed every
            # request before failover. Kept registered (it is the safety-gate model,
            # selected explicitly by name) but never the general lead.
            capability_priority={ModelCapability.CLASSIFICATION: 0},
            max_tokens=2048,
            supports_streaming=False,
            cost_per_1k_tokens=0.0,
            priority=10,
            rate_limit_rpm=40,
        ),
        ModelInfo(
            provider="nvidia",
            model_id="nvidia/nemotron-content-safety-reasoning-4b",
            capabilities=[ModelCapability.CLASSIFICATION],
            # Also a moderation model, and measured HTTP 410 Gone (end of life
            # 2026-07-15). Never lead general classification.
            capability_priority={ModelCapability.CLASSIFICATION: 0},
            max_tokens=2048,
            supports_streaming=False,
            cost_per_1k_tokens=0.0,
            priority=8,
            rate_limit_rpm=60,
        ),
        # --- Vision ---
        ModelInfo(
            provider="nvidia",
            model_id="meta/llama-3.2-90b-vision-instruct",
            capabilities=[ModelCapability.VISION, ModelCapability.REASONING],
            # LEADS REASONING. Measured 5.3s versus ~25s for mistral-medium, and
            # mistral-medium was the model that rate-limited out partway through the
            # parity run, taking scenarios down with it. This is a comparable-class
            # instruct model, so it keeps a large model on synthesis (the quality
            # requirement) while removing the 5x per-call cost and the observed
            # reliability risk. mistral-medium remains the immediate failover.
            capability_priority={ModelCapability.REASONING: 13},
            max_tokens=4096,
            supports_streaming=False,
            supports_vision=True,
            cost_per_1k_tokens=0.0,
            priority=10,
            rate_limit_rpm=20,
        ),
        ModelInfo(
            provider="nvidia",
            model_id="microsoft/phi-4-multimodal-instruct",
            capabilities=[ModelCapability.VISION, ModelCapability.REASONING],
            max_tokens=4096,
            supports_streaming=False,
            supports_vision=True,
            cost_per_1k_tokens=0.0,
            priority=7,
            rate_limit_rpm=20,
        ),
        # --- Coding ---
        # NOTE: qwen/qwen3-coder-480b-a35b-instruct was removed — the free NIM
        # endpoint returns HTTP 410 Gone. Coding is covered by gpt-oss-120b above
        # (which carries ModelCapability.CODING).
        # --- Fast/Light ---
        ModelInfo(
            provider="nvidia",
            model_id="nvidia/nemotron-mini-4b-instruct",
            capabilities=[
                ModelCapability.CLASSIFICATION,
                ModelCapability.SUMMARIZATION,
            ],
            max_tokens=4096,
            supports_streaming=True,
            cost_per_1k_tokens=0.0,
            priority=3,
            rate_limit_rpm=60,
            # LEADS CLASSIFICATION (measured 0.8s). Classification is the highest
            # frequency capability in the Operator loop (requirements discovery,
            # decomposition, routing) and the least difficult, so paying a large
            # model's per-call latency for it dominated goal time for no benefit.
            # It is an instruct model, so it has no reasoning-channel empty-content
            # caveat. Summarization is left at the global priority — that output is
            # user-facing prose where a 4B model is the wrong trade.
            capability_priority={ModelCapability.CLASSIFICATION: 20},
        ),
        # --- Embedding ---
        ModelInfo(
            provider="nvidia",
            model_id="nvidia/nv-embed-v1",
            capabilities=[ModelCapability.EMBEDDING],
            max_tokens=512,
            supports_streaming=False,
            cost_per_1k_tokens=0.0,
            priority=10,
            rate_limit_rpm=60,
        ),
    ]

    def __init__(self, config: Optional[NvidiaConfig] = None) -> None:
        self._config = config if config is not None else NvidiaConfig()
        self._available = False
        self._last_error: Optional[str] = None
        self._check_availability()

    @property
    def name(self) -> str:
        return "nvidia"

    @property
    def available(self) -> bool:
        return self._available is True

    @property
    def models(self) -> List[ModelInfo]:
        return list(self.AVAILABLE_MODELS)

    def _check_availability(self) -> None:
        """Check if provider can be used."""
        from friday.models.credentials import resolve_secret

        from friday.placeholder_keys import is_placeholder_key
        api_key = self._config.api_key or resolve_secret("NVIDIA_API_KEY")
        if not api_key or is_placeholder_key(api_key):
            self._available = False
            self._last_error = "NVIDIA_API_KEY not set"
            return

        if httpx is None:
            self._available = False
            self._last_error = "httpx package not installed"
            return

        self._available = True

    def _get_api_key(self) -> str:
        """Get API key from config or the SecretVault (env fallback)."""
        from friday.models.credentials import resolve_secret

        from friday.placeholder_keys import is_placeholder_key
        key = self._config.api_key or resolve_secret("NVIDIA_API_KEY")
        return "" if is_placeholder_key(key) else key

    async def complete(
        self,
        prompt: str,
        *,
        model: Optional[str] = None,
        max_tokens: int = 1024,
        temperature: float = 0.7,
        system_prompt: Optional[str] = None,
        **kwargs: Any,
    ) -> ModelResponse:
        """Generate a completion via NVIDIA NIM API.

        Uses OpenAI-compatible chat completions endpoint.
        """
        # Privacy invariant at the provider door: NVIDIA is a
        # public-only free tier in this system. Personal/secret
        # or unknown sensitivity never leaves for it, whatever
        # the caller (router, adapter, direct) believed.
        sensitivity = kwargs.get("sensitivity")
        for _k, _v in kwargs.items():
            if _canon(_k).startswith("sensitivity") \
                    and _k != "sensitivity":
                if sensitivity is None:
                    sensitivity = _v
                elif _v != sensitivity:
                    raise RuntimeError(
                        "conflicting sensitivity classes")
            if _canon(_k) == "data_collection" and _v != "deny":
                raise RuntimeError(
                    "data_collection must be deny; refusing downgrade")
        if sensitivity is not None and sensitivity != "public":
            raise RuntimeError(
                "nvidia provider refused for non-public "
                "sensitivity; personal data never goes to NVIDIA")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must be a non-empty string")
        if len(prompt) > 200_000:
            raise ValueError("prompt too long (200000 char limit)")
        if system_prompt is not None and (
                not isinstance(system_prompt, str)
                or len(system_prompt) > 20000):
            raise ValueError("system_prompt must be bounded text")
        if isinstance(max_tokens, bool) or not isinstance(
                max_tokens, int) or not 1 <= max_tokens <= 32768:
            raise ValueError("max_tokens must be 1..32768")
        if isinstance(temperature, bool) or not isinstance(
                temperature, (int, float)) or not _is_finite_number(
                temperature) or not 0 <= float(temperature) <= 2:
            raise ValueError("temperature must be finite 0..2")
        if model is not None and (not isinstance(model, str)
                or not model.strip() or len(model) > 256):
            raise ValueError("model must be bounded text")
        # Re-sanitise config mutated after construction.
        self._config.__post_init__()
        if not self.available:
            raise RuntimeError(f"NVIDIA provider unavailable: {self._last_error}")

        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError(
                "NVIDIA provider unavailable: no real API key")
        model_id = (model or self._config.default_model).strip()
        known = {m.model_id for m in self.AVAILABLE_MODELS}
        if model_id not in known:
            raise RuntimeError(
                f"nvidia model {model_id!r} is not in the "
                "verified free registry; refusing an "
                "unverified/paid route")

        sys_content = system_prompt or (
            "You are FRIDAY, an intelligent AI assistant. "
            "Be concise, accurate, and helpful."
        )

        messages = [
            {"role": "system", "content": sys_content},
            {"role": "user", "content": prompt},
        ]

        # Handle vision requests with image content
        if "image_url" in kwargs:
            image_url = kwargs["image_url"]
            _img_ok = isinstance(image_url, str) and (
                (image_url.startswith("https://")
                 and "@" not in image_url[8:].split("/", 1)[0]
                 and " " not in image_url)
                or re.match(r"data:image/(png|jpe?g|gif|webp);base64,",
                            image_url or ""))
            if not isinstance(image_url, str) \
                    or len(image_url) > 10_000_000 or not _img_ok \
                    or any(ord(c) <= 0x20 or ord(c) == 0x7f
                           for c in image_url):
                raise ValueError(
                    "image_url must be https or data:image, bounded")
            messages[-1] = {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": kwargs["image_url"]}},
                ],
            }

        # Reasoning models (gpt-oss family) emit chain-of-thought into a separate
        # `reasoning_content` channel that is billed against max_tokens. On a small
        # budget the reasoning consumes it all and `content` returns empty. Give
        # such models headroom up-front so the final answer still fits.
        is_reasoning_model = "gpt-oss" in (model_id or "")
        effective_max_tokens = min(
            8192, max(max_tokens, 2048)) if is_reasoning_model \
            else max_tokens

        payload = {
            "model": model_id,
            "messages": messages,
            "temperature": float(temperature),
            "max_tokens": effective_max_tokens,
        }
        # Backstop: if a reasoning model still returns empty content because the
        # budget was exhausted (finish_reason="length"), bump once and retry so we
        # never hand the caller an empty string (which the router cannot fail over).
        budget_bumped = False

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        url = f"{self._config.base_url}/chat/completions"

        last_error: Optional[str] = None
        # +1 slot solely for the empty-content budget bump, so
        # bumping on the final attempt cannot fall out of the
        # loop into a fabricated "failed after N attempts".
        for attempt in range(1, self._config.max_retries + 2):
            if attempt > self._config.max_retries \
                    and not budget_bumped:
                break
            try:
                start = time.perf_counter()
                async with httpx.AsyncClient(timeout=self._config.timeout) as client:
                    _status, _headers, _body = await _post_capped(
                        client, url, payload=payload,
                        headers=headers, cap=4_000_000)

                class _Resp:  # capped-body view of the response
                    status_code = _status
                    headers = _headers
                    text = _body.decode("utf-8", "replace")

                    @staticmethod
                    def json():
                        import json as _json
                        def _no_dupes(pairs):
                            obj = {}
                            for k, v in pairs:
                                if k in obj:
                                    raise ValueError(
                                        "duplicate response key")
                                obj[k] = v
                            return obj
                        return _json.loads(
                            _Resp.text,
                            object_pairs_hook=_no_dupes)

                response = _Resp

                latency = (time.perf_counter() - start) * 1000

                if response.status_code == 429:
                    # Rate limited — wait and retry.  The header
                    # is server-controlled: an inf/huge/HTTP-date
                    # value must not pin this caller forever or
                    # crash the parse into the generic retry path
                    # (poll14).  Bounded pacing, then retry.
                    from friday.polling import bounded_seconds
                    retry_after = bounded_seconds(
                        response.headers.get("Retry-After", "2"),
                        default=2.0, maximum=60.0)
                    if attempt < self._config.max_retries:
                        import asyncio
                        await asyncio.sleep(retry_after)
                        continue
                    raise RuntimeError("Rate limited by NVIDIA NIM API")

                if response.status_code >= 500:
                    # Transient server-side errors are common on the free NIM tier
                    # (e.g. sporadic 500 "Internal Server Error", 503 "workers busy").
                    # Retry with backoff instead of failing the whole request.
                    from friday.secrets_text import redact as _redact
                    error_body = _redact(response.text[:20000])[:200]
                    if attempt < self._config.max_retries:
                        import asyncio
                        await asyncio.sleep(1.0 * attempt)
                        continue
                    raise RuntimeError(
                        f"NVIDIA API returned {response.status_code}: {error_body}"
                    )

                if response.status_code != 200:
                    from friday.secrets_text import redact as _redact
                    error_body = _redact(response.text[:20000])[:200]
                    raise RuntimeError(
                        f"NVIDIA API returned {response.status_code}: {error_body}"
                    )

                data = response.json()
                if not isinstance(data, dict):
                    raise RuntimeError(
                        "NVIDIA API returned a non-object response")
                if _record_failure(data):
                    raise RuntimeError(
                        "NVIDIA API returned an error response")
                _resp_model = next(
                    (v for k, v in data.items()
                     if _canon(k) == "model"), None)
                if isinstance(_resp_model, str) \
                        and _resp_model.strip() \
                        and _resp_model.strip() != model_id:
                    raise RuntimeError(
                        "NVIDIA API returned a substituted model")
                choices = data.get("choices", [])
                if not isinstance(choices, list) or not choices \
                        or len(choices) > 1 \
                        or not isinstance(choices[0], dict):
                    raise RuntimeError("No choices returned from NVIDIA API")

                message = choices[0].get("message", {})
                if not isinstance(message, dict):
                    raise RuntimeError(
                        "NVIDIA API returned a malformed message")
                if any(_canon(k) == "refusal" and v
                       for k, v in message.items()):
                    raise RuntimeError(
                        "NVIDIA API refused the request")
                content = message.get("content", "")
                if not isinstance(content, str):
                    raise RuntimeError(
                        "NVIDIA API returned non-text content")
                text = content.strip()
                finish_reason = next(
                    (v for k, v in choices[0].items()
                     if _canon(k) == "finish_reason"), None)
                if finish_reason is not None and not isinstance(
                        finish_reason, str):
                    # Present-but-corrupt finish is not the
                    # pinned missing-finish case.
                    raise RuntimeError(
                        "NVIDIA API returned an incomplete "
                        "response (bad finish_reason)")
                if isinstance(finish_reason, str) and \
                        _canon(finish_reason) not in (
                            "stop", "tool_calls", "function_call",
                            "end_turn", "stop_sequence", "length",
                            "content_filter", "error",
                            "max_tokens"):
                    raise RuntimeError(
                        "NVIDIA API returned an incomplete "
                        "response (unknown finish_reason)")

                # Empty content from a reasoning model whose budget was consumed by
                # the reasoning channel: bump the budget once and retry (stay on NVIDIA).
                if (
                    not text
                    and finish_reason == "length"
                    and not budget_bumped
                    and (message.get("reasoning_content") or is_reasoning_model)
                ):
                    budget_bumped = True
                    payload["max_tokens"] = min(8192, max(effective_max_tokens * 3, 4096))
                    continue

                if finish_reason and _canon(finish_reason) \
                        in ("length", "content_filter", "error",
                            "max_tokens"):
                    raise RuntimeError(
                        "NVIDIA API returned an incomplete "
                        f"response ({_canon(finish_reason)}); "
                        "not treating partial output as success")
                if not text:
                    raise RuntimeError(
                        "NVIDIA API returned empty content; "
                        "not treating it as success")
                usage = data.get("usage", {})
                if not isinstance(usage, dict):
                    usage = {}
                clean_usage = {
                    str(k)[:64]: max(0, min(int(v), 10_000_000))
                    for k, v in list(usage.items())[:16]
                    if isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and _is_finite_number(v)}
                tokens_used = clean_usage.get("total_tokens", 0)

                return ModelResponse(
                    text=text,
                    model_used=model_id,
                    provider="nvidia",
                    tokens_used=tokens_used,
                    latency_ms=latency,
                    metadata={
                        "finish_reason": finish_reason,
                        "usage": clean_usage,
                    },
                )

            except RuntimeError:
                raise
            except Exception as exc:
                exc_str = str(exc)
                if "timed out" in exc_str.lower() or "timeout" in exc_str.lower() \
                        or isinstance(exc, TimeoutError):
                    # Landed-unknown: the request may already
                    # have been served/billed against quota.
                    # Retrying duplicates it.
                    raise RuntimeError(
                        "NVIDIA request timed out; outcome "
                        "unknown, not retrying blindly") from exc
                last_error = exc_note(exc)
                if attempt < self._config.max_retries:
                    import asyncio
                    await asyncio.sleep(1.0 * attempt)
                    continue

        raise RuntimeError(
            f"NVIDIA NIM API failed after {self._config.max_retries} attempts: {last_error}"
        )

    async def check_health(self) -> bool:
        """Check if NVIDIA NIM API is responsive."""
        if not self.available:
            return False
        try:
            # Use a lightweight model for health check
            resp = await self.complete(
                "Hi",
                model="nvidia/nemotron-mini-4b-instruct",
                max_tokens=5,
                temperature=0,
            )
            if not isinstance(getattr(resp, "text", None), str) \
                    or not resp.text.strip():
                self._last_error = "health check: empty response"
                return False
            self._last_error = None
            return True
        except Exception as exc:  # noqa: BLE001 - unhealthy, typed
            self._last_error = f"health check failed: {exc_note(exc)}"
            return False

    async def embed(self, text: str, model: Optional[str] = None,
                    *, sensitivity: Optional[str] = None) -> List[float]:
        """Generate embeddings via NVIDIA NIM embedding API.

        Args:
            text: Text to embed
            model: Embedding model (defaults to nv-embed-v1)

        Returns:
            List of floats (embedding vector)
        """
        if sensitivity is not None and sensitivity != "public":
            raise RuntimeError(
                "nvidia provider refused for non-public "
                "sensitivity; personal data never goes to NVIDIA")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("embed text must be non-empty")
        if len(text) > 100_000:
            raise ValueError("embed text too long (100000 limit)")
        if model is not None and (not isinstance(model, str)
                or not model.strip() or len(model) > 256):
            raise ValueError("model must be bounded text")
        self._config.__post_init__()
        if not self.available:
            raise RuntimeError(f"NVIDIA provider unavailable: {self._last_error}")

        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError(
                "NVIDIA provider unavailable: no real API key")
        model_id = (model or "nvidia/nv-embed-v1").strip()
        known = {m.model_id for m in self.AVAILABLE_MODELS
                 if ModelCapability.EMBEDDING in m.capabilities}
        if model_id not in known:
            raise RuntimeError(
                f"nvidia embedding model {model_id!r} is not "
                "in the verified free registry")

        payload = {
            "model": model_id,
            "input": [text],
            "input_type": "query",
        }

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        url = f"{self._config.base_url}/embeddings"

        async with httpx.AsyncClient(timeout=self._config.timeout) as client:
            _status, _headers, _body = await _post_capped(
                client, url, payload=payload, headers=headers,
                cap=8_000_000)

        class _Resp:  # capped-body view of the response
            status_code = _status
            headers = _headers
            text = _body.decode("utf-8", "replace")

            @staticmethod
            def json():
                import json as _json
                return _json.loads(_Resp.text)

        response = _Resp

        if response.status_code != 200:
            from friday.secrets_text import redact as _redact
            raise RuntimeError(
                f"NVIDIA embedding API returned "
                f"{response.status_code}: "
                f"{_redact(response.text[:20000])[:200]}"
            )

        data = response.json()
        if not isinstance(data, dict):
            raise RuntimeError(
                "NVIDIA embedding API returned non-object")
        if _record_failure(data):
            raise RuntimeError(
                "NVIDIA embedding API returned an error response")
        embeddings = data.get("data", [])
        if not isinstance(embeddings, list) \
                or len(embeddings) != 1 \
                or not isinstance(embeddings[0], dict) \
                or embeddings[0].get("index", 0) != 0:
            raise RuntimeError("No embeddings returned")
        vector = embeddings[0].get("embedding", [])
        if not isinstance(vector, list) or not vector \
                or len(vector) > 100_000 or any(
                    isinstance(v, bool)
                    or not isinstance(v, (int, float))
                    or not _is_finite_number(v) for v in vector):
            raise RuntimeError(
                "NVIDIA embedding API returned an empty/corrupt "
                "vector; not treating it as success")
        return [float(v) for v in vector]
