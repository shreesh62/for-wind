"""Model Router — intelligent task-to-model routing.

All LLM/AI inference in FRIDAY goes through this router.
No direct provider calls from agent logic.

The router:
1. Classifies the task (reasoning, vision, coding, memory, summarization)
2. Selects the best available provider/model
3. Handles failover if primary is unavailable
4. Tracks usage and rate limits
5. Returns standardized responses
"""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Protocol
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)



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
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _clean_int(value, default=0, lo=None, hi=None):
    if not _is_finite_number(value):
        return default
    out = int(value)
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


def _clean_float(value, default=0.0, lo=None, hi=None):
    if not _is_finite_number(value):
        return default
    out = float(value)
    if lo is not None:
        out = max(lo, out)
    if hi is not None:
        out = min(hi, out)
    return out


def _name_has_token(name, token) -> bool:
    """Alias-aware provider identity: my-groq-proxy,
    openrouter2 and nvidia_nim carry the same hard rules
    as the canonical name; exact-name checks fail open."""
    if not isinstance(name, str):
        return False
    import unicodedata as _ud
    name = "".join(
        ch for ch in _ud.normalize("NFKC", name)
        if _ud.category(ch) != "Cf")
    parts = [p for p in re.split(r"[^a-z0-9]+", name.lower()) if p]
    # Separator-split aliases (open-router, open_router) are
    # the same identity as the joined canonical name.
    compact = "".join(parts)
    return token in compact or any(
        p == token or p.startswith(token) for p in parts)


def _norm_option_key(key) -> str:
    if not isinstance(key, str):
        return ""
    import unicodedata as _ud
    folded = "".join(
        ch for ch in _ud.normalize("NFKC", key)
        if _ud.category(ch) != "Cf")
    return re.sub(r"[^a-z]", "", folded.lower())


def _clean_text(value, cap=256):
    return value.strip()[:cap] if isinstance(value, str) else ""


class ModelCapability(str, Enum):
    """Task categories for model routing."""

    REASONING = "reasoning"         # General reasoning, planning, analysis
    VISION = "vision"               # Image understanding, screenshot analysis
    CODING = "coding"               # Code generation, debugging
    SUMMARIZATION = "summarization" # Text summarization, distillation
    MEMORY = "memory"               # Memory retrieval, knowledge queries
    CLASSIFICATION = "classification"  # Intent classification, routing
    CONVERSATION = "conversation"   # Conversational responses
    EMBEDDING = "embedding"         # Text embeddings for similarity


@dataclass
class ModelInfo:
    """Information about an available model."""

    provider: str
    model_id: str
    capabilities: List[ModelCapability]
    max_tokens: int = 4096
    supports_streaming: bool = False
    supports_vision: bool = False
    cost_per_1k_tokens: float = 0.0  # 0 = free
    priority: int = 0  # Higher = preferred
    rate_limit_rpm: int = 60
    rate_limit_tpm: int = 100000
    # Per-capability priority overrides. A single global priority cannot express
    # "best for reasoning, but do not lead classification": a small fast model
    # should win the high-frequency, low-difficulty capabilities without displacing
    # a larger model on synthesis. Falls back to `priority` for any capability not
    # listed, so existing models keep their exact ordering.
    capability_priority: Dict[ModelCapability, int] = field(default_factory=dict)

    def __post_init__(self):
        self.provider = _clean_text(self.provider, 128)
        self.model_id = _clean_text(self.model_id, 256)
        caps = []
        if isinstance(self.capabilities, (list, tuple)):
            for cap in list(self.capabilities)[:32]:
                if isinstance(cap, ModelCapability):
                    caps.append(cap)
                elif isinstance(cap, str):
                    try:
                        caps.append(ModelCapability(cap.strip().lower()))
                    except ValueError:
                        pass
        self.capabilities = list(dict.fromkeys(caps))
        self.max_tokens = _clean_int(self.max_tokens, 4096, 1, 1_000_000)
        self.supports_streaming = self.supports_streaming is True
        self.supports_vision = self.supports_vision is True
        self.cost_per_1k_tokens = _clean_float(
            self.cost_per_1k_tokens, 0.0, 0.0, 1_000_000.0)
        self.priority = _clean_int(self.priority, 0, -1000, 1000)
        self.rate_limit_rpm = _clean_int(
            self.rate_limit_rpm, 60, 0, 1_000_000)
        self.rate_limit_tpm = _clean_int(
            self.rate_limit_tpm, 100000, 0, 100_000_000)
        clean_prio = {}
        if isinstance(self.capability_priority, dict):
            for key, value in list(
                    self.capability_priority.items())[:32]:
                if isinstance(key, str) and not isinstance(
                        key, ModelCapability):
                    try:
                        key = ModelCapability(key.strip().lower())
                    except ValueError:
                        continue
                if isinstance(key, ModelCapability):
                    clean_prio[key] = _clean_int(value, 0, -1000, 1000)
        self.capability_priority = clean_prio

    def priority_for(self, capability: ModelCapability) -> int:
        """Effective priority of this model for ``capability``."""
        prio = self.capability_priority \
            if isinstance(self.capability_priority, dict) else {}
        return _clean_int(prio.get(capability, self.priority),
                          0, -1000, 1000)


@dataclass
class ModelResponse:
    """Standardized response from any model provider."""

    text: str
    model_used: str
    provider: str
    tokens_used: int = 0
    latency_ms: float = 0.0
    cached: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        # Oversized text is a failed response, never a
        # silently truncated success.
        self.text = self.text if isinstance(self.text, str) \
            and len(self.text) <= 1_000_000 else ""
        self.model_used = _clean_text(self.model_used, 256)
        self.provider = _clean_text(self.provider, 128)
        self.tokens_used = _clean_int(
            self.tokens_used, 0, 0, 10_000_000)
        self.latency_ms = _clean_float(self.latency_ms, 0.0, 0.0, 3_600_000.0)
        self.cached = self.cached is True
        if not isinstance(self.metadata, dict):
            self.metadata = {}
        else:
            from friday.secrets_text import redact_obj as _redact_obj
            try:
                bounded = {
                    str(k)[:128]: (v[:10000]
                                   if isinstance(v, str) else v)
                    for k, v in list(self.metadata.items())[:32]}
                self.metadata = {
                    str(k)[:128]: v for k, v in
                    list(_redact_obj(bounded).items())[:32]}
            except Exception:
                self.metadata = {}

    def __repr__(self) -> str:
        from friday.secrets_text import redact as _redact
        return (f"ModelResponse(provider={_redact(str(self.provider))[:128]!r}, "
                f"model_used={_redact(str(self.model_used))[:256]!r}, "
                f"text_len={len(self.text) if isinstance(self.text, str) else 0}, "
                f"tokens_used={self.tokens_used!r}, "
                f"cached={self.cached is True!r})")


@dataclass
class UsageRecord:
    """Track model usage for analytics."""

    timestamp: float
    provider: str
    model_id: str
    capability: str
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: float = 0.0
    success: bool = True
    error: Optional[str] = None


    def __post_init__(self):
        # UsageRecord sanitisation (see ModelResponse above).
        self.timestamp = _clean_float(self.timestamp, 0.0, 0.0, 4102444800.0)
        self.provider = _clean_text(self.provider, 128)
        self.model_id = _clean_text(self.model_id, 256)
        self.capability = _clean_text(self.capability, 64)
        self.tokens_in = _clean_int(self.tokens_in, 0, 0, 10_000_000)
        self.tokens_out = _clean_int(self.tokens_out, 0, 0, 10_000_000)
        self.latency_ms = _clean_float(self.latency_ms, 0.0, 0.0, 3_600_000.0)
        self.success = self.success is True
        if self.error is not None and not (
                self.error is False or self.error == 0
                and isinstance(self.error, int)
                or isinstance(self.error, str)
                and _canon(self.error) in (
                    "", "none", "error_free", "no_error",
                    "not_failed", "failure_free", "0")):
            from friday.secrets_text import redact as _redact
            # Redact a wider window than shown so a secret
            # split by the cap does not leak its head.
            self.error = _redact(self.error[:20000])[:500] \
                if isinstance(self.error, str) else type(self.error).__name__
            if self.error:
                # Explicit error evidence beats a success claim.
                self.success = False

    def __repr__(self) -> str:
        from friday.secrets_text import redact as _redact
        return (f"UsageRecord(provider={_redact(str(self.provider))[:128]!r}, "
                f"model_id={_redact(str(self.model_id))[:256]!r}, "
                f"success={self.success is True!r})")


class ModelProvider(Protocol):
    """Protocol that all model providers must implement."""

    @property
    def name(self) -> str:
        """Provider name (e.g. 'nvidia_nim')."""
        ...

    @property
    def available(self) -> bool:
        """Whether this provider is currently available."""
        ...

    @property
    def models(self) -> List[ModelInfo]:
        """List of available models from this provider."""
        ...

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
        """Generate a completion."""
        ...

    async def check_health(self) -> bool:
        """Check if provider is responsive."""
        ...


class ModelRouter:
    """Routes inference requests to the best available model.

    Usage:
        router = ModelRouter()
        router.register_provider(nvidia_provider)

        response = await router.complete(
            prompt="Plan the steps to open Chrome",
            capability=ModelCapability.REASONING,
        )
    """

    def __init__(self) -> None:
        self._providers: Dict[str, ModelProvider] = {}
        self._usage_log: List[UsageRecord] = []
        self._rate_trackers: Dict[str, List[float]] = {}  # provider -> timestamps
        self._fallback_order: List[str] = []
        # "provider/model_id" -> reason, for models a provider reports as gone or
        # structurally unusable. Skipped on later requests so a retired id is not
        # re-attempted on every single call.
        self._unavailable_models: Dict[str, str] = {}
        self._failure_strikes: Dict[str, int] = {}

    @staticmethod
    def _is_available(provider) -> bool:
        try:
            return provider.available is True
        except Exception:
            return False

    @staticmethod
    def _provider_models(provider) -> List[ModelInfo]:
        try:
            models = provider.models
        except Exception:
            return []
        if not isinstance(models, (list, tuple)):
            return []
        out = []
        for model in list(models)[:256]:
            caps = getattr(model, "capabilities", None)
            if isinstance(caps, (list, tuple)) and isinstance(
                    getattr(model, "model_id", None), str) \
                    and model.model_id.strip():
                out.append(model)
        return out

    def register_provider(self, provider: ModelProvider) -> None:
        """Register a model provider (re-registering replaces,
        never duplicates failover attempts)."""
        name = getattr(provider, "name", None)
        if not isinstance(name, str) or not name.strip() \
                or len(name) > 128:
            raise ValueError("provider name must be bounded text")
        name = name.strip()
        # Case/separator variants are one provider identity:
        # registering both would duplicate failover attempts
        # (and quota burn) against the same endpoint.
        def _identity(v):
            import unicodedata as _ud
            folded = "".join(
                ch for ch in _ud.normalize("NFKC", v)
                if _ud.category(ch) != "Cf").lower()
            return re.sub(r"[^a-z0-9]+", "", folded)
        existing = next(
            (k for k in self._providers
             if _identity(k) == _identity(name)), None)
        if existing is None and len(self._providers) >= 64:
            raise ValueError("too many providers registered")
        key = existing if existing is not None else name
        self._providers[key] = provider
        if key not in self._fallback_order:
            self._fallback_order.append(key)

    def set_fallback_order(self, order: List[str]) -> None:
        """Set explicit failover order."""
        if not isinstance(order, (list, tuple)):
            raise TypeError("fallback order must be a list")
        seen = []
        for name in list(order)[:64]:
            if isinstance(name, str) and name in self._providers \
                    and name not in seen:
                seen.append(name)
        self._fallback_order = seen

    def get_available_providers(self) -> List[str]:
        """Get list of currently available providers."""
        return [name for name, p in self._providers.items()
                if self._is_available(p)]

    def get_models_for_capability(self, capability: ModelCapability) -> List[ModelInfo]:
        """Get all models that support a given capability, sorted by priority."""
        if not isinstance(capability, ModelCapability):
            raise TypeError("capability must be a ModelCapability")
        models: List[ModelInfo] = []
        seen_models = set()
        for provider in self._providers.values():
            if not self._is_available(provider):
                continue
            for model in self._provider_models(provider):
                if capability in model.capabilities:
                    identity = (
                        str(getattr(model, "provider", "")).lower(),
                        getattr(model, "model_id", ""))
                    if identity in seen_models:
                        continue  # duplicate evidence
                    seen_models.add(identity)
                    models.append(model)
        # Same ranking `complete()` actually uses, so this reporting surface cannot
        # disagree with real selection.
        def _prio(m):
            try:
                return _clean_int(m.priority_for(capability), 0, -1000, 1000)
            except Exception:
                return _clean_int(getattr(m, "priority", None), 0, -1000, 1000)
        models.sort(key=_prio, reverse=True)
        return models

    async def complete(
        self,
        prompt: str,
        *,
        capability: ModelCapability = ModelCapability.REASONING,
        model: Optional[str] = None,
        provider: Optional[str] = None,
        max_tokens: int = 1024,
        temperature: float = 0.7,
        system_prompt: Optional[str] = None,
        **kwargs: Any,
    ) -> ModelResponse:
        """Route a completion request to the best available model.

        Explicit provider/model pins are honoured exactly or
        error: never silently substituted. Privacy invariants
        hold in this legacy router too, not only in the adapter:
        personal/secret sensitivity never reaches NVIDIA/Groq,
        Groq is refused on any sensitivity-tagged call, and
        OpenRouter candidates must be :free. Empty/corrupt
        responses are failures that fail over, never success.
        Attempts are bounded so failover cannot burn free-tier
        quota (or duplicate a landed-unknown call) without limit.
        """
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must be a non-empty string")
        if len(prompt) > 200_000:
            raise ValueError("prompt too long (200000 char limit)")
        if not isinstance(capability, ModelCapability):
            raise TypeError("capability must be a ModelCapability")
        for label, value in (("model", model), ("provider", provider)):
            if value is not None and (
                    not isinstance(value, str) or not value.strip()
                    or len(value) > 256):
                raise ValueError(f"{label} must be bounded text")
        if isinstance(max_tokens, bool) or not isinstance(
                max_tokens, int) or not 1 <= max_tokens <= 32768:
            raise ValueError("max_tokens must be 1..32768")
        if isinstance(temperature, bool) or not isinstance(
                temperature, (int, float)) or not _is_finite_number(
                temperature) or not 0 <= float(temperature) <= 2:
            raise ValueError("temperature must be finite 0..2")
        if system_prompt is not None and (
                not isinstance(system_prompt, str)
                or len(system_prompt) > 20000):
            raise ValueError("system_prompt must be bounded text")
        if len(kwargs) > 16:
            raise ValueError("too many provider options")
        sensitivity = kwargs.get("sensitivity")
        for _k, _v in kwargs.items():
            _n = _norm_option_key(_k)
            if _n.startswith("sensitivity") and _k != "sensitivity":
                # A variant sensitivity tag is still a privacy
                # tag: honour it (fail closed on unknown).
                if sensitivity is None:
                    sensitivity = _v
                elif _v != sensitivity:
                    raise ValueError(
                        "conflicting sensitivity classes")
            if _n == "datacollection" and _v != "deny":
                raise ValueError(
                    "data_collection must be deny; refusing to "
                    "downgrade privacy routing")
        if sensitivity is not None and sensitivity not in (
                "public", "personal", "secret"):
            raise ValueError("unknown sensitivity class")
        for key in kwargs:
            _norm = _norm_option_key(key)
            if _norm in (
                    "apikey", "authorization", "password", "secret",
                    "token", "accesstoken", "refreshtoken",
                    "clientsecret", "privatekey", "cookie",
                    "xapikey", "auth", "credentials", "xauth",
                    "passwd", "pwd", "secretkey", "tokenvalue",
                    "secretvalue", "credentialvalue") or any(
                    w in _norm for w in (
                        "apikey", "authtoken", "accesstoken",
                        "refreshtoken", "password", "passwd",
                        "clientsecret", "secretkey", "tokenvalue",
                        "privatekey", "authorization", "bearer",
                        "sessionid", "cookie", "credential")):
                raise ValueError(
                    "credentials must not ride provider options")
        # Nested provider options ride the same request: an
        # extra_body/provider dict must not smuggle a
        # data_collection downgrade or a credential past the
        # top-level checks above.
        def _scan_options(value, depth=0, in_options=False):
            if depth > 4:
                raise ValueError("provider options nested too deep")
            if isinstance(value, dict):
                if len(value) > 32:
                    raise ValueError("provider options too large")
                for opt_key, opt_value in value.items():
                    if not isinstance(opt_key, str):
                        raise ValueError("provider option key must be text")
                    norm = _norm_option_key(opt_key)
                    if norm == "datacollection" \
                            and opt_value != "deny":
                        raise ValueError(
                            "data_collection must be deny; "
                            "refusing to downgrade privacy routing")
                    if in_options and norm in (
                            "apikey", "authorization", "password",
                            "secret", "token", "accesstoken",
                            "refreshtoken", "clientsecret",
                            "privatekey", "cookie", "xapikey",
                            "auth", "credentials", "xauth",
                            "passwd", "pwd", "secretkey",
                            "tokenvalue", "secretvalue") or any(
                            w in norm for w in (
                                "apikey", "authtoken",
                                "accesstoken", "refreshtoken",
                                "password", "passwd", "clientsecret",
                                "secretkey", "tokenvalue",
                                "privatekey", "authorization",
                                "bearer", "sessionid", "cookie",
                                "credential")):
                        raise ValueError(
                            "credentials must not ride provider options")
                    _scan_options(
                        opt_value, depth + 1,
                        in_options or norm in (
                            "extrabody", "provider",
                            "provideroptions", "options",
                            "config", "settings", "headers"))
            elif isinstance(value, (list, tuple)):
                if len(value) > 64:
                    raise ValueError("provider options too large")
                for item in value:
                    # Header pair shapes ([("Authorization", v)])
                    # carry the credential name in position 0.
                    if isinstance(item, (list, tuple)) \
                            and len(item) == 2 \
                            and isinstance(item[0], str):
                        _scan_options(
                            {item[0]: item[1]}, depth + 1,
                            in_options=True)
                    else:
                        _scan_options(item, depth + 1, in_options)
        for _opt_key, _opt_value in kwargs.items():
            _scan_options(
                _opt_value,
                in_options=_norm_option_key(_opt_key) in (
                        "extrabody", "provider",
                        "provideroptions", "options",
                        "config", "settings", "headers"))
        provider = provider.strip() if isinstance(provider, str) else None
        model = model.strip() if isinstance(model, str) else None
        if model and _name_has_token(model.split("/")[0], "groq"):
            raise RuntimeError("groq models are refused")
        if provider and _name_has_token(provider, "groq") \
                and sensitivity is not None:
            raise RuntimeError("groq is not a supported provider")
        if provider and _name_has_token(provider, "openrouter") \
                and model and not (model.endswith(":free")
                                   and len(model) > len(":free")):
            raise RuntimeError(
                "openrouter model must be a :free model; "
                "refusing a paid route")

        start = time.perf_counter()
        if provider:
            if provider not in self._providers:
                raise RuntimeError(
                    f"provider {provider!r} is not registered; "
                    "not substituting another provider")
            providers_to_try = [provider]
        else:
            providers_to_try = self._get_providers_for_capability(
                capability)
            if model:
                # A named model goes only to providers that
                # actually list it, never sprayed at every
                # provider (personal prompt included).
                listing = [
                    name for name in providers_to_try
                    if any(m.model_id == model for m in
                           self._provider_models(
                               self._providers[name]))]
                if not listing:
                    raise RuntimeError(
                        "named model is not listed by any "
                        "eligible provider; not spraying it")
                providers_to_try = listing

        last_error: Optional[str] = None
        attempts = 0
        skipped: List[str] = []
        for provider_name in providers_to_try:
            p = self._providers.get(provider_name)
            if not p or not self._is_available(p):
                skipped.append(f"{provider_name}: unavailable")
                continue
            lowered = provider_name.lower()
            if sensitivity is not None and \
                    _name_has_token(lowered, "groq"):
                # Alias-aware: my-groq-proxy is Groq too.
                # (Untagged legacy calls keep pinned behaviour;
                # every product path tags sensitivity, and the
                # registry/adapter refuse Groq hosts outright.)
                skipped.append(f"{provider_name}: groq refused")
                continue
            if sensitivity in ("personal", "secret") and \
                    _name_has_token(lowered, "nvidia"):
                skipped.append(
                    f"{provider_name}: not personal-eligible")
                continue
            if self._is_rate_limited(provider_name):
                skipped.append(f"{provider_name}: rate limited")
                continue
            if model:
                candidate_models = [model]
            else:
                candidate_models = self._models_for(
                    p, capability) or [None]
            if _name_has_token(lowered, "openrouter"):
                candidate_models = [
                    c for c in candidate_models
                    if isinstance(c, str) and c.endswith(":free")
                    and len(c) > len(":free")]
                if not candidate_models:
                    skipped.append(
                        "openrouter: no :free candidate")
                    continue
            for candidate in candidate_models:
                if attempts >= 16:
                    break
                attempts += 1
                try:
                    response = await p.complete(
                        prompt,
                        model=candidate,
                        max_tokens=max_tokens,
                        temperature=float(temperature),
                        system_prompt=system_prompt,
                        **kwargs,
                    )
                    text = getattr(response, "text", None)
                    if isinstance(text, str) and len(text) > 1_000_000:
                        raise RuntimeError(
                            "provider response too large; "
                            "not truncating it into success")
                    if isinstance(response, ModelResponse):
                        response.__post_init__()  # mutated metadata/cached
                    if not isinstance(text, str) or not text.strip():
                        raise RuntimeError(
                            "provider returned an empty response")
                    # Substitution is failure, not success to
                    # relabel: a response naming another
                    # provider/model than the candidate tried
                    # must fail over, never be overwritten.
                    resp_provider = _clean_text(
                        getattr(response, "provider", None), 128)
                    resp_model = _clean_text(
                        getattr(response, "model_used", None), 256)
                    if resp_provider.lower() \
                            != provider_name.lower():
                        raise RuntimeError(
                            "provider substitution detected")
                    if candidate and resp_model != candidate:
                        raise RuntimeError(
                            "model substitution detected")
                    metadata = getattr(response, "metadata", None)
                    def _explicit_failure(source) -> bool:
                        if not isinstance(source, dict):
                            record = {}
                            try:
                                record.update(vars(source))
                            except TypeError:
                                pass
                            for f in ("error", "failed", "ok",
                                      "success", "done",
                                      "verified", "completed",
                                      "passed", "finished",
                                      "complete", "truncated",
                                      "landed_unknown",
                                      "needs_approval", "refusal",
                                      "status", "finish_reason"):
                                if hasattr(source, f):
                                    record.setdefault(
                                        f, getattr(source, f))
                            source = record
                        return _record_failure(source)

                    _meta_failed = _explicit_failure(metadata) \
                        if isinstance(metadata, dict) else False
                    if _explicit_failure(response) or _meta_failed:
                        raise RuntimeError(
                            "provider returned an error response")
                    latency = (time.perf_counter() - start) * 1000
                    tokens = _clean_int(
                        getattr(response, "tokens_used", 0),
                        0, 0, 10_000_000)
                    model_used = _clean_text(
                        getattr(response, "model_used", None), 256) \
                        or (candidate or "unknown")
                    self._record_usage(UsageRecord(
                        timestamp=time.time(),
                        provider=provider_name,
                        model_id=model_used,
                        capability=capability.value,
                        tokens_in=0,
                        tokens_out=tokens,
                        latency_ms=latency,
                        success=True,
                    ))
                    try:
                        response.latency_ms = latency
                        response.tokens_used = tokens
                        response.provider = provider_name
                        response.model_used = model_used
                    except Exception:
                        pass
                    return response
                except Exception as exc:
                    last_error = exc_note(exc)
                    self._record_usage(UsageRecord(
                        timestamp=time.time(),
                        provider=provider_name,
                        model_id=candidate or "unknown",
                        capability=capability.value,
                        latency_ms=(time.perf_counter() - start) * 1000,
                        success=False,
                        error=last_error,
                    ))
                    logger.warning(
                        "model %s failed for capability=%s (%s); "
                        "trying next candidate",
                        _clean_text(candidate, 128),
                        capability.value, last_error,
                    )
                    self._note_model_failure(
                        provider_name, candidate or "", last_error)
                    continue
            if attempts >= 16:
                break

        if attempts == 0:
            reason = "; ".join(skipped[:8]) or \
                "no eligible provider configured"
            raise RuntimeError(
                f"All providers failed for "
                f"capability={capability.value}. "
                f"No provider was attempted: {reason}")
        raise RuntimeError(
            f"All providers failed for capability={capability.value}. "
            f"Last error: {last_error or 'unknown failure'}")

    def get_usage_stats(self, since: Optional[float] = None) -> Dict[str, Any]:
        """Get usage statistics."""
        if since is not None and (isinstance(since, bool)
                or not isinstance(since, (int, float))
                or not _is_finite_number(since)):
            raise ValueError("since must be a finite epoch time")
        records = list(self._usage_log)[-10000:]
        if since is not None:
            records = [r for r in records
                       if _clean_float(
                           getattr(r, "timestamp", None), 0.0, 0.0,
                           4102444800.0)
                       >= float(since)]

        if not records:
            return {"total_requests": 0}

        by_provider: Dict[str, int] = {}
        total_tokens = 0
        total_latency = 0.0
        failures = 0

        for r in records:
            name = _clean_text(getattr(r, "provider", None), 128) \
                or "unknown"
            by_provider[name] = by_provider.get(name, 0) + 1
            total_tokens += _clean_int(
                getattr(r, "tokens_out", None), 0, 0, 10_000_000)
            total_latency += _clean_float(
                getattr(r, "latency_ms", None), 0.0, 0.0,
                3600000.0)
            if getattr(r, "success", None) is not True:
                failures += 1

        return {
            "total_requests": len(records),
            "total_tokens": total_tokens,
            "avg_latency_ms": total_latency / len(records),
            "failure_rate": failures / len(records),
            "by_provider": by_provider,
        }

    def _best_model_for(self, provider: ModelProvider, capability: ModelCapability) -> Optional[str]:
        """Pick the highest-priority model from a provider for a capability."""
        ranked = self._models_for(provider, capability)
        return ranked[0] if ranked else None

    def _models_for(
        self, provider: ModelProvider, capability: ModelCapability
    ) -> List[str]:
        """All of ``provider``'s models for ``capability``, best priority first.

        Returning the full ranked list (not just the best) is what lets
        :meth:`complete` fail over *within* a provider. Previously only the single
        highest-priority model was attempted, so one retired model id made every
        request fail even though the same provider offered working alternatives.

        Models already found permanently unavailable this process are skipped, but
        never *all* of them: if every candidate has been marked, the ranked list is
        returned unchanged so the request still attempts something and reports a
        real error rather than a silent "no models" condition.
        """
        if not isinstance(capability, ModelCapability):
            return []
        candidates = [m for m in self._provider_models(provider)
                      if capability in m.capabilities]
        def _prio(m):
            try:
                return _clean_int(m.priority_for(capability),
                                  0, -1000, 1000)
            except Exception:
                return _clean_int(getattr(m, "priority", None),
                                  0, -1000, 1000)
        candidates.sort(key=_prio, reverse=True)
        ranked = list(dict.fromkeys(
            m.model_id for m in candidates))[:64]
        pname = _clean_text(getattr(provider, "name", None), 128)
        live = [
            mid for mid in ranked
            if f"{pname}/{mid}" not in self._unavailable_models
        ]
        return live or ranked

    # Response codes that mean "this model id will not work", as opposed to a
    # transient outage: gone/retired ids, and a request shape the model rejects
    # structurally. Marked per-process so it self-heals on restart rather than
    # hardcoding a dead-model list that would rot.
    _PERMANENT_MARKERS = ("404", "410", "not found", "gone", "400")
    # Any other failure is forgiven once — it may be transient — but a model that
    # keeps failing is unhealthy and re-attempting it on every request wastes real
    # time. Providers commonly retry internally before raising (so one router-level
    # failure can already represent several attempts) and may not preserve the
    # underlying reason, which is why this is deliberately reason-agnostic.
    _FAILURE_STRIKES = 2

    def _note_model_failure(self, provider_name: str, model_id: str, error: str) -> None:
        """Mark a model unavailable when it looks permanently or repeatedly broken."""
        if not model_id or model_id == "unknown":
            return
        provider_name = _clean_text(provider_name, 128)
        model_id = _clean_text(model_id, 256)
        if not provider_name or not model_id:
            return
        key = f"{provider_name}/{model_id}"
        if key in self._unavailable_models:
            return
        lowered = (error or "").lower()[:1000]

        if re.search(r"\b(404|410|400)\b|\bnot found\b|\bgone\b",
                     lowered):
            reason = error[:200]
        else:
            strikes = _clean_int(
                self._failure_strikes.get(key, 0), 0, 0, 1000) + 1
            if len(self._failure_strikes) >= 1000:
                self._failure_strikes.pop(
                    next(iter(self._failure_strikes)), None)
            self._failure_strikes[key] = strikes
            if strikes < self._FAILURE_STRIKES:
                return
            reason = f"failed {strikes} times: {error[:150]}"

        if len(self._unavailable_models) >= 1000:
            self._unavailable_models.pop(
                next(iter(self._unavailable_models)), None)
        self._unavailable_models[key] = reason[:300]
        logger.warning(
            "model %s marked unavailable for this process (%s); it will be skipped",
            key, reason[:120],
        )

    @property
    def unavailable_models(self) -> Dict[str, str]:
        """Models found permanently unavailable this process, with the reason.

        Observable degradation: a caller/operator can see WHICH models dropped out
        rather than only noticing higher latency.
        """
        return dict(self._unavailable_models)

    def _get_providers_for_capability(self, capability: ModelCapability) -> List[str]:
        """Get providers sorted by priority for a capability."""
        if not isinstance(capability, ModelCapability):
            return []
        scored: List[tuple] = []
        for name in list(dict.fromkeys(self._fallback_order))[:64]:
            p = self._providers.get(name)
            if not p or not self._is_available(p):
                continue
            _prios = []
            for m in self._provider_models(p):
                if capability not in m.capabilities:
                    continue
                try:
                    _prios.append(_clean_int(
                        m.priority_for(capability), 0, -1000, 1000))
                except Exception:
                    _prios.append(_clean_int(
                        getattr(m, "priority", None), 0, -1000, 1000))
            if _prios:
                # Negative priority deprioritises; it does not
                # make a listed model ineligible.
                scored.append((max(_prios), name))
        scored.sort(reverse=True)
        return [name for _, name in scored]

    def _is_rate_limited(self, provider_name: str) -> bool:
        """Check if provider is currently rate-limited."""
        timestamps = self._rate_trackers.get(provider_name, [])
        if not isinstance(timestamps, list):
            timestamps = []
        now = time.time()
        # Simple sliding window: max 60 requests per minute.
        # Future/NaN timestamps are corrupt, not a permanent
        # rate-limit (or a bypass).
        recent = [t for t in timestamps[-1000:]
                  if isinstance(t, (int, float))
                  and not isinstance(t, bool)
                  and _is_finite_number(t)
                  and 0 <= now - float(t) < 60]
        self._rate_trackers[provider_name] = recent
        return len(recent) >= 55  # Leave some headroom

    def _record_usage(self, record: UsageRecord) -> None:
        """Record a usage event (sanitised on the way in, so a
        corrupt record cannot poison stats/rate limiting)."""
        if not isinstance(record, UsageRecord):
            return
        record.__post_init__()
        self._usage_log.append(record)
        timestamps = self._rate_trackers.setdefault(
            record.provider, [])
        if not isinstance(timestamps, list):
            timestamps = self._rate_trackers[record.provider] = []
        timestamps.append(record.timestamp)
        del timestamps[:-1000]
        # Bound log size
        if len(self._usage_log) > 10000:
            self._usage_log = self._usage_log[-5000:]
