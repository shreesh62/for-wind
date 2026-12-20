"""Provider registry: paste a free key, it works (slice 6).

One generic OpenAI-compatible adapter (adapter.py) plus config. A
provider is data, not code: base URL, auth style, privacy class,
quota envelope, quirk flags and seed models per role. Adding a
provider is a registry entry; a custom OpenAI-compatible endpoint
the user finds later is a form, defaulting to public-only until the
user classifies it.

Privacy defaults are honest about free tiers (research 2026-12-20):
NVIDIA hosted endpoints are trial/prototyping and record input and
output to improve NVIDIA products; Gemini free tier may train on
inputs. Both are therefore PUBLIC-ONLY by default. Personal data
defaults to local models or Cloudflare Workers AI (no-train). The
user can explicitly allow personal data to a named provider in
profile settings (``router.allow_personal_<provider>`` or
``router.allow_personal_providers`` list); the router then obeys,
after the panel has shown the warning. Secret data never leaves
the machine, toggle or not.

Seed model ids are only a starting point: catalogues churn weekly,
so the lifecycle engine (lifecycle.py) owns truth after install --
catalogue diff, probes, canary, promotion. A hard-coded model id
that is never re-checked would be a bug waiting for a date.

Nothing personal is hard-coded here: no names, paths or keys.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence


class Role(str, Enum):
    PLANNER = "planner"
    EXECUTOR = "executor"
    ANSWER = "answer"
    CODER = "coder"
    VISION = "vision"
    CLASSIFIER = "classifier"
    EMBEDDINGS = "embeddings"


class Sensitivity(str, Enum):
    """How private the prompt payload is."""

    SECRET = "secret"        # passwords, OTPs, keys: local only, ever
    PERSONAL = "personal"    # screen, files, mail, memory, messages
    PUBLIC = "public"        # research, general knowledge, synthetic


class PrivacyClass(str, Enum):
    """What a provider may be trusted with by default."""

    LOCAL = "local"                  # on this machine
    PERSONAL_OK = "personal-ok"      # no-train / ZDR class cloud
    PUBLIC_ONLY = "public"           # trains or trial terms


# Per-role execution budgets: deadline, output cap, reasoning effort.
# Reasoning stays low for steps; planner medium; high only when a
# caller explicitly asks for a hard task.
ROLE_BUDGETS: Dict[Role, Dict[str, Any]] = {
    Role.PLANNER: {"deadline_s": 60.0, "max_tokens": 2048,
                   "reasoning": "medium", "quality_weight": 1.0},
    Role.EXECUTOR: {"deadline_s": 30.0, "max_tokens": 1024,
                    "reasoning": "low", "quality_weight": 0.8},
    # Spoken/typed Q&A: short answer, fast. 320 tokens is safe
    # only because thinking-off quirks are pinned in adapter.py;
    # reasoning-on free models eat the whole cap and return
    # empty (verified live 2026-12-20).
    Role.ANSWER: {"deadline_s": 15.0, "max_tokens": 320,
                  "reasoning": "low", "quality_weight": 0.8},
    Role.CODER: {"deadline_s": 180.0, "max_tokens": 4096,
                 "reasoning": "medium", "quality_weight": 1.0},
    Role.VISION: {"deadline_s": 30.0, "max_tokens": 1024,
                  "reasoning": "low", "quality_weight": 0.9},
    Role.CLASSIFIER: {"deadline_s": 5.0, "max_tokens": 256,
                      "reasoning": "low", "quality_weight": 0.4},
    Role.EMBEDDINGS: {"deadline_s": 10.0, "max_tokens": 0,
                      "reasoning": "low", "quality_weight": 0.6},
}

# Fraction of a provider's daily quota held back for these roles, so
# classifier spam can never starve planning. Other roles may only
# spend the unreserved slice; reserve roles may spend everything.
ROLE_RESERVES: Dict[Role, float] = {
    Role.PLANNER: 0.25,
    Role.CODER: 0.10,
}


@dataclass(frozen=True)
class ModelSpec:
    id: str
    roles: Sequence[Role] = ()
    context: int = 32768
    modalities: Sequence[str] = ("text",)
    tools: bool = True
    structured: bool = True
    quality: float = 0.5        # prior 0..1, canary scores update it
    seed: bool = True           # shipped seed; lifecycle verifies live
    # Per-model free quota (Gemini/SambaNova per-model, Dec 2026).
    rpm: Optional[int] = None
    rpd: Optional[int] = None
    tpm: Optional[int] = None
    tokens_per_day: Optional[int] = None
    neurons_per_1k_in: float = 0.0
    neurons_per_1k_out: float = 0.0

    def to_dict(self) -> dict:
        return {"id": self.id, "roles": [r.value for r in self.roles],
                "context": self.context,
                "modalities": list(self.modalities),
                "tools": self.tools, "structured": self.structured,
                "quality": self.quality, "seed": self.seed,
                "rpm": self.rpm, "rpd": self.rpd, "tpm": self.tpm,
                "tokens_per_day": self.tokens_per_day}


@dataclass(frozen=True)
class QuotaSpec:
    rpm: Optional[int] = None
    rpd: Optional[int] = None
    tpm: Optional[int] = None
    reset_tz: str = "UTC"       # IANA zone the daily window resets in
    failed_counts: bool = True  # failed attempts burn quota here?
    concurrency: int = 2
    neurons_per_day: Optional[int] = None  # Cloudflare Workers AI


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    base_url: str               # may contain {account_id} template
    auth: str = "bearer"        # bearer | x-api-key | query | none-local
    key_hint: str = ""          # expected prefix, warning only
    privacy: PrivacyClass = PrivacyClass.PUBLIC_ONLY
    trains_on_data: bool = False
    terms_note: str = ""
    quota: QuotaSpec = field(default_factory=QuotaSpec)
    quirks: Sequence[str] = ()
    models: Sequence[ModelSpec] = ()
    needs_key: bool = True
    catalogue_path: str = "/models"
    poll_hours: int = 24

    def model(self, model_id: str) -> Optional[ModelSpec]:
        for m in self.models:
            if m.id == model_id:
                return m
        return None

    def models_for(self, role: Role) -> List[ModelSpec]:
        # ANSWER rides executor-capable models with its own
        # deadline/token budget; no separate seed list to rot.
        if role is Role.ANSWER:
            return [m for m in self.models
                    if Role.EXECUTOR in m.roles
                    or Role.ANSWER in m.roles]
        return [m for m in self.models if role in m.roles]

    def resolve_base_url(self, config: Optional[Dict[str, str]] = None) -> str:
        url = self.base_url
        for key, value in (config or {}).items():
            url = url.replace("{" + key + "}", value)
        return url.rstrip("/")

    def to_dict(self) -> dict:
        """Panel-safe view: no keys, ever (there are none here)."""
        return {
            "id": self.id, "name": self.name,
            "base_url": self.base_url, "auth": self.auth,
            "privacy": self.privacy.value,
            "trains_on_data": self.trains_on_data,
            "terms_note": self.terms_note,
            "needs_key": self.needs_key,
            "quirks": list(self.quirks),
            "quota": {"rpm": self.quota.rpm, "rpd": self.quota.rpd,
                      "tpm": self.quota.tpm,
                      "reset_tz": self.quota.reset_tz,
                      "failed_counts": self.quota.failed_counts,
                      "concurrency": self.quota.concurrency,
                      "neurons_per_day": self.quota.neurons_per_day},
            "models": [m.to_dict() for m in self.models],
        }


def _m(mid, roles, ctx=131072, modalities=("text",), quality=0.6,
       tools=True, rpm=None, rpd=None, tpm=None, tokens_per_day=None,
       neurons_in=0.0, neurons_out=0.0):
    return ModelSpec(mid, tuple(roles), ctx, tuple(modalities),
                     tools=tools, quality=quality, rpm=rpm, rpd=rpd,
                     tpm=tpm, tokens_per_day=tokens_per_day,
                     neurons_per_1k_in=neurons_in,
                     neurons_per_1k_out=neurons_out)


# Cloudflare frontier models requiring paid billing: hard blocklist.
CLOUDFLARE_PAID_BLOCKLIST = ("glm-5.3", "deepseek-v4", "kimi",
                             "inkling-2")
LOCAL_MODEL_TIERS = (
    (32, "qwen3.8:27b", 32768), (24, "gemma4:26b", 32768),
    (16, "qwen3.5:9b", 16384), (8, "qwen3.5:4b", 8192))
LOCAL_EMBEDDING_MODELS = ("embeddinggemma-2", "qwen3-embedding",
                          "bge-m3")
LOCAL_RERANKER = "qwen3-reranker"
# P0: personal data NEVER goes to NVIDIA (trial terms + recording),
# no toggle can unlock it. Same for secret everywhere cloud.
PERSONAL_HARD_BLOCK = frozenset({"nvidia"})


# Groq is intentionally not a JARVIS provider (owner decision
# 2026-12-20): no seed, no key UI, existing groq config ignored.
# Seed registry. NVIDIA role winners are the verified free-endpoint
# probe of 2026-12-17/18; other providers carry conservative seeds
# that the lifecycle engine re-verifies against the live catalogue
# before trusting. Local slots ship empty of model ids: the model
# is whatever onboarding/hardware tuning installed, discovered via
# the local catalogue endpoint.
SEED_PROVIDERS: List[ProviderSpec] = [
    ProviderSpec(
        id="nvidia", name="NVIDIA NIM (free trial)",
        base_url="https://integrate.api.nvidia.com/v1",
        auth="bearer", key_hint="nvapi-",
        privacy=PrivacyClass.PUBLIC_ONLY, trains_on_data=True,
        terms_note=("Trial/prototyping only. Input and output are "
                    "recorded to improve NVIDIA products, so personal "
                    "data stays off NVIDIA unless you allow it."),
        quota=QuotaSpec(rpm=40, rpd=None, reset_tz="UTC",  # no published daily cap
                        failed_counts=True, concurrency=2),
        quirks=("reasoning_effort_per_model",
                "named_tool_choice_unenforced",
                "input_type_embeddings",
                "catalogue_overreports",
                "chat_template_thinking_off", "degraded_400"),
        models=[
            # Verified live 2026-12-20 with a real key (see
            # research real-nvidia-test): lightning is the fast
            # winner, ultra was DEGRADED, bolt/minimax/kimi timed
            # out >120s, GLM/Qwen correct but 64-77s queue.
            _m("nvidia/nemotron-3.5-lightning-30b-a3b",
               [Role.CLASSIFIER, Role.EXECUTOR, Role.PLANNER,
                Role.CODER],
               1048576, quality=0.9),
            # Image 503 live, text ok. Measured 2026-12-20
            # language eval: Super-VL is the only fast free
            # route that answers Hinglish/Marathi (both
            # scripts) correctly; Lightning garbles them.
            # ANSWER role + router Indic bonus use it there.
            _m("nvidia/nemotron-3.5-super-vl-120b-a12b",
               [Role.VISION, Role.ANSWER], 1048576,
               ("text", "image", "video"), 0.85),
            _m("qwen/qwen4-35b-a3b",
               [Role.CODER, Role.PLANNER, Role.VISION,
                Role.ANSWER],
               1048576, ("text", "image"), quality=0.88),
            _m("z-ai/glm-5.3-flash",
               [Role.EXECUTOR, Role.PLANNER], 1048576,
               ("text", "image"), 0.75),
            _m("nvidia/nemotron-3-ultra-550b-a55b",
               [Role.PLANNER], 1048576, quality=0.4),
            _m("minimaxai/minimax-m3.1-flash",
               [Role.CODER, Role.VISION], 1048576,
               ("text", "image"), 0.5),
            _m("moonshotai/kimi-k3.1-pro",
               [Role.CODER, Role.PLANNER], 1048576, quality=0.5),
            _m("nvidia/nemotron-3.5-bolt-e4b",
               [Role.CLASSIFIER], 65536, quality=0.3),
            _m("poolside/laguna-xs-2.1", [Role.CODER], 262144,
               quality=0.7),
            _m("nvidia/nemotron-3.5-embed-1b", [Role.EMBEDDINGS],
               10240, ("text", "image"), 0.3, tools=False),  # DEGRADED live
        ]),
    ProviderSpec(
        id="gemini", name="Google Gemini (free tier)",
        base_url=("https://generativelanguage.googleapis.com"
                  "/v1beta/openai"),
        auth="bearer",
        privacy=PrivacyClass.PUBLIC_ONLY, trains_on_data=True,
        terms_note=("Unpaid tier may improve Google products and "
                    "human reviewers may read it; public only. "
                    "Never link billing. Per-model quotas, reset "
                    "midnight Pacific (Dec 2026 report)."),
        quota=QuotaSpec(rpm=None, rpd=None,
                        reset_tz="America/Los_Angeles",
                        failed_counts=True, concurrency=2),
        quirks=("reasoning_effort_per_model",
                "silent_reroute_detect"),
        models=[
            _m("gemini-3.5-flash-lite",
               [Role.EXECUTOR, Role.CLASSIFIER, Role.VISION],
               1048576, ("text", "image"), quality=0.85,
               rpm=15, rpd=500, tpm=250000),
            _m("gemini-helium", [Role.PLANNER, Role.CODER],
               1048576, ("text", "image"), quality=0.92,
               rpm=5, rpd=20, tpm=250000),
            _m("gemini-3.8-flash",
               [Role.PLANNER, Role.CODER, Role.EXECUTOR],
               1048576, ("text", "image"), quality=0.88,
               rpm=5, rpd=20, tpm=250000),
            _m("gemma-4-31b-it", [Role.CLASSIFIER, Role.EXECUTOR],
               262144, ("text", "image"), quality=0.72,
               rpm=30, rpd=14400, tpm=16000),
            _m("gemma-4-26b-a4b-it",
               [Role.CLASSIFIER, Role.EXECUTOR],
               262144, ("text", "image"), quality=0.70,
               rpm=30, rpd=14400, tpm=16000),
        ]),
    ProviderSpec(
        id="cloudflare", name="Cloudflare Workers AI",
        base_url=("https://api.cloudflare.com/client/v4/accounts"
                  "/{account_id}/ai/v1"),
        auth="bearer",
        privacy=PrivacyClass.PERSONAL_OK, trains_on_data=False,
        terms_note=("No training on Customer Content, zero "
                    "retention standard inference. No AI Gateway "
                    "(logs prompts). Account id + API token. "
                    "Paid frontier models blocklisted."),
        quota=QuotaSpec(rpm=300, rpd=None, reset_tz="UTC",
                        failed_counts=False, concurrency=2,
                        neurons_per_day=10000),
        quirks=("account_id_in_url", "neuron_ledger",
                "paid_frontier_blocklist"),
        models=[
            _m("@cf/google/gemma-4-26b-a4b-it",
               [Role.PLANNER, Role.EXECUTOR, Role.VISION],
               262144, ("text", "image"), quality=0.84,
               neurons_in=4.0, neurons_out=25.0),
            _m("@cf/zai-org/glm-4.7-flash",
               [Role.EXECUTOR, Role.CLASSIFIER],
               131072, quality=0.78,
               neurons_in=4.5, neurons_out=27.0),
            _m("@cf/openai/gpt-oss-120b",
               [Role.PLANNER, Role.CODER],
               131072, quality=0.82,
               neurons_in=12.0, neurons_out=75.0),
            _m("@cf/meta/llama-3.1-8b-instruct-fp8-fast",
               [Role.CLASSIFIER], quality=0.62,
               neurons_in=4.0, neurons_out=24.0),
            _m("@cf/meta/llama-3.3-70b-instruct-fp8-fast",
               [Role.PLANNER], 24576, quality=0.45,
               neurons_in=26.0, neurons_out=204.0),
            _m("@cf/google/embeddinggemma-2", [Role.EMBEDDINGS],
               8192, ("text", "image"), quality=0.8, tools=False,
               neurons_in=0.154),
            _m("@cf/baai/bge-m3", [Role.EMBEDDINGS], 8192,
               quality=0.75, tools=False, neurons_in=1.075),
        ]),
    ProviderSpec(
        id="openrouter", name="OpenRouter (free models)",
        base_url="https://openrouter.ai/api/v1",
        auth="bearer", key_hint="sk-or-",
        privacy=PrivacyClass.PUBLIC_ONLY, trains_on_data=True,
        terms_note=("Upstream free hosts may retain/train "
                    "(privacy unknown): public-only, "
                    "data_collection=deny on every request. "
                    "Failed attempts count against 50/day."),
        quota=QuotaSpec(rpm=20, rpd=50, reset_tz="UTC",
                        failed_counts=True, concurrency=1),
        quirks=("free_suffix_models", "data_collection_deny",
                "openrouter_reasoning_none"),
        models=[
            # Verified live 2026-12-20 with a real key:
            # NVIDIA is integrated on OpenRouter. Lightning
            # reasoning=none classifier 0.54s/planner 1.65s/
            # coder 1.82s; Ultra DEGRADED 400 (same upstream);
            # Super VL text ok, image 503 safety screening;
            # GLM/Gemma free 429 upstream shared pool.
            _m("nvidia/nemotron-3.5-lightning:free",
               [Role.CLASSIFIER, Role.EXECUTOR, Role.PLANNER,
                Role.CODER], 1048576, quality=0.9),
            _m("nvidia/nemotron-3.5-super-vl:free",
               [Role.VISION, Role.ANSWER], 1048576,
               ("text", "image"), 0.85),
            _m("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
               [Role.CLASSIFIER], quality=0.35),
            _m("google/gemma-4-26b-a4b-it:free",
               [Role.EXECUTOR, Role.CLASSIFIER], 262144,
               ("text", "image"), quality=0.72),
            _m("prime-intellect/intellect-4:free",
               [Role.PLANNER, Role.CODER], 262144, quality=0.6),
            _m("z-ai/glm-5.3:free",
               [Role.CODER, Role.PLANNER], quality=0.6),
            _m("google/gemma-4-31b-it:free",
               [Role.PLANNER, Role.EXECUTOR], quality=0.6),
            _m("nvidia/nemotron-3-ultra-550b-a55b:free",
               [Role.PLANNER], 1048576, quality=0.4),
        ]),
    ProviderSpec(
        id="sambanova", name="SambaNova (free, no card linked)",
        base_url="https://api.sambanova.ai/v1",
        auth="bearer",
        privacy=PrivacyClass.PUBLIC_ONLY, trains_on_data=True,
        terms_note=("Free table only, never link a card. Preview "
                    "models. DPA 30-day retention: public-only. "
                    "20 RPD per model."),
        quota=QuotaSpec(rpm=20, rpd=None, reset_tz="UTC",
                        failed_counts=True, concurrency=1),
        quirks=("no_payment_method_guard",),
        models=[
            _m("gpt-oss-120b", [Role.PLANNER, Role.CODER],
               131072, quality=0.8, rpm=20, rpd=20,
               tokens_per_day=200000),
            _m("gemma-4-31B-it", [Role.VISION, Role.EXECUTOR],
               262144, ("text", "image"), quality=0.74,
               rpm=20, rpd=20, tokens_per_day=200000),
        ]),
    ProviderSpec(
        id="local-llamacpp", name="Local model (llama.cpp)",
        base_url="http://127.0.0.1:8080/v1",
        auth="none-local", needs_key=False,
        privacy=PrivacyClass.LOCAL, trains_on_data=False,
        terms_note=("On this machine. Personal and secret data "
                    "default here. Model is picked by hardware "
                    "tuning and discovered from the local server."),
        quota=QuotaSpec(concurrency=1),
        quirks=("sleep_idle_unload",),
        models=[
            _m("local", [Role.PLANNER, Role.EXECUTOR, Role.CODER,
                         Role.CLASSIFIER], 32768, quality=0.7),
            _m("local-embed", [Role.EMBEDDINGS], 8192, quality=0.7,
               tools=False),
        ]),
    ProviderSpec(
        id="local-ollama", name="Local model (Ollama)",
        base_url="http://127.0.0.1:11434/v1",
        auth="none-local", needs_key=False,
        privacy=PrivacyClass.LOCAL, trains_on_data=False,
        terms_note=("On this machine, day-1 local runtime. Context "
                    "is raised above Ollama's small default by the "
                    "runtime config, not assumed here."),
        quota=QuotaSpec(concurrency=1),
        quirks=("keep_alive_short", "max_loaded_1"),
        models=[
            _m("local", [Role.PLANNER, Role.EXECUTOR, Role.CODER,
                         Role.CLASSIFIER, Role.VISION], 32768,
               ("text", "image"), 0.7),
            _m("local-embed", [Role.EMBEDDINGS], 8192, quality=0.7,
               tools=False),
        ]),
]


class ProviderRegistry:
    """Config-driven registry; profile settings can add custom
    providers and override base URLs / account ids, never keys."""

    def __init__(self, providers: Optional[Sequence[ProviderSpec]] = None,
                 settings: Optional[Dict[str, Any]] = None) -> None:
        self._providers: Dict[str, ProviderSpec] = {}
        for p in (providers if providers is not None
                  else SEED_PROVIDERS):
            if p.id == "groq":
                continue  # removed provider: ignore legacy config
            self._providers[p.id] = p
        # Migration-safe: strip any existing groq settings/pins so
        # an old profile loads cleanly without resurrecting it.
        self.settings = {k: v for k, v in dict(settings or {}).items()
                         if str(k).lower() != "router.allow_personal_nvidia"
                         and "groq" not in str(k).lower()
                         and str(v).lower() != "groq"
                         and not str(v).lower().startswith("groq/")}
        for custom in self.settings.get("router.custom_providers",
                                        []) or []:
            if str(custom.get("id", "")).strip().lower() == "groq":
                continue
            self.add_custom(custom)

    def add_custom(self, cfg: Dict[str, Any]) -> ProviderSpec:
        """User-added OpenAI-compatible endpoint. Defaults to
        public-only until the user classifies it otherwise."""
        pid = str(cfg["id"]).strip().lower()
        if pid == "groq":
            raise ValueError("groq is not a JARVIS provider")
        if not pid or pid in self._providers:
            raise ValueError(f"bad or duplicate provider id: {pid!r}")
        privacy = PrivacyClass(str(cfg.get("privacy", "public")))
        from urllib.parse import urlparse as _up
        _host = (_up(str(cfg.get("base_url", ""))).hostname
                 or "").lower()
        if privacy is PrivacyClass.LOCAL and _host not in (
                "127.0.0.1", "localhost", "::1"):
            privacy = PrivacyClass.PUBLIC_ONLY
        if _host in ("integrate.api.nvidia.com",) or \
                _host.endswith(".nvidia.com"):
            privacy = PrivacyClass.PUBLIC_ONLY
        models = []
        for m in cfg.get("models", []) or []:
            roles = [Role(r) for r in m.get("roles", ["executor"])]
            models.append(ModelSpec(
                id=str(m["id"]), roles=tuple(roles),
                context=int(m.get("context", 32768)),
                modalities=tuple(m.get("modalities", ["text"])),
                tools=bool(m.get("tools", True)),
                quality=float(m.get("quality", 0.5)), seed=False))
        spec = ProviderSpec(
            id=pid, name=str(cfg.get("name", pid)),
            base_url=str(cfg["base_url"]),
            auth=str(cfg.get("auth", "bearer")),
            privacy=privacy,
            trains_on_data=bool(cfg.get("trains_on_data", False)),
            terms_note=str(cfg.get("terms_note",
                                   "Custom provider added by you.")),
            quirks=tuple(cfg.get("quirks", []) or []),
            models=tuple(models),
            needs_key=bool(cfg.get("needs_key", True)))
        self._providers[pid] = spec
        return spec

    def get(self, provider_id: str) -> ProviderSpec:
        try:
            return self._providers[provider_id]
        except KeyError:
            raise KeyError(f"unknown provider: {provider_id!r}")

    def all(self) -> List[ProviderSpec]:
        return list(self._providers.values())

    def ids(self) -> List[str]:
        return list(self._providers)

    def replace_models(self, provider_id: str,
                       models: Sequence[ModelSpec]) -> None:
        """Lifecycle catalogue truth replaces seed models."""
        spec = self.get(provider_id)
        self._providers[provider_id] = replace(
            spec, models=tuple(models))

    def url_config(self, provider_id: str) -> Dict[str, str]:
        cfg: Dict[str, str] = {}
        account = self.settings.get("router.cloudflare_account_id")
        if account:
            cfg["account_id"] = str(account)
        override = self.settings.get(
            f"router.{provider_id}_base_url")
        if override:
            cfg["__base_url__"] = str(override)
        return cfg

    def base_url(self, provider_id: str) -> str:
        cfg = self.url_config(provider_id)
        if "__base_url__" in cfg and not provider_id.startswith("local-"):
            # Cloud key must never be pointed at an arbitrary host.
            from urllib.parse import urlparse as _up
            _want = (_up(self.get(provider_id).base_url).hostname
                     or "").lower()
            _got = (_up(cfg["__base_url__"]).hostname or "").lower()
            if _want and _got != _want:
                raise ValueError(
                    f"base_url override host {_got!r} does not match "
                    f"provider host {_want!r}; refusing to send key")
        if provider_id.startswith("local-") and "__base_url__" in cfg:
            from urllib.parse import urlparse
            host = urlparse(cfg["__base_url__"]).hostname or ""
            if host not in ("127.0.0.1", "localhost", "::1"):
                raise ValueError(
                    "local model endpoint must be loopback-only; "
                    "llama.cpp socket exposure is disabled")
        if "__base_url__" in cfg:
            return cfg["__base_url__"].rstrip("/")
        return self.get(provider_id).resolve_base_url(cfg)

    def personal_allowed(self, provider_id: str) -> bool:
        if provider_id in PERSONAL_HARD_BLOCK:
            return False  # P0 hard block, toggle removed
        """Explicit profile toggle allowing personal data to a
        provider that is public-only by default."""
        if bool(self.settings.get(
                f"router.allow_personal_{provider_id}", False)):
            return True
        allowed = self.settings.get(
            "router.allow_personal_providers", []) or []
        if isinstance(allowed, str):
            allowed = [a.strip() for a in allowed.split(",")]
        return provider_id in allowed

    def privacy_allows(self, provider_id: str,
                       sensitivity: Sensitivity) -> bool:
        spec = self.get(provider_id)
        # Host-bound hard blocks, not id spelling (C-C9).
        from urllib.parse import urlparse as _up
        try:
            _host = (_up(self.base_url(provider_id)).hostname
                     or "").lower()
        except Exception:
            return sensitivity is Sensitivity.PUBLIC
        if sensitivity is Sensitivity.SECRET:
            return _host in ("127.0.0.1", "localhost", "::1")
        if sensitivity is Sensitivity.PERSONAL and (
                _host.endswith(".nvidia.com")
                or _host == "integrate.api.nvidia.com"):
            return False
        if sensitivity is Sensitivity.PUBLIC:
            return True
        if sensitivity is Sensitivity.SECRET:
            return spec.privacy is PrivacyClass.LOCAL
        # personal: NVIDIA hard-blocked, no toggle unlocks it.
        if provider_id in PERSONAL_HARD_BLOCK:
            return False
        if spec.privacy in (PrivacyClass.LOCAL,
                            PrivacyClass.PERSONAL_OK):
            return True
        return self.personal_allowed(provider_id)
