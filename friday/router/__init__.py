"""Router package.

Two routers, one coherent surface:

- Request router (original): classifies intent, JARVIS vs FRIDAY
  mode, complexity levels. Default to JARVIS.
- Model router (slice 6): which thinking model serves a role --
  provider registry (NVIDIA, Gemini, Cloudflare, OpenRouter,
  SambaNova, local llama.cpp/Ollama), paste-key vault via the
  credential broker, quota ledger, circuit breaker, privacy ->
  capability -> quota -> score routing, auto model lifecycle, and
  buddy CPU/RAM budgets. GUI-first human operation is unchanged:
  this chooses the brain, Gmail still opens in Chrome.
"""

from friday.router.classifier import RequestClassifier, ComplexityLevel, RequestMode
from friday.router.request_router import RequestRouter
from friday.router.providers import (
    ModelSpec, PrivacyClass, ProviderConfigError,
    ProviderRegistry, ProviderSpec,
    QuotaSpec, Role, Sensitivity,
)
from friday.router.adapter import (
    ChatResult, OpenAIAdapter, TransportResponse, redact,
    urllib_transport,
)
from friday.router.vault import KeyStatus, KeyVault
from friday.router.quota import Breaker, Health, HealthStore, QuotaLedger
from friday.router.lifecycle import (
    CanaryResult, ChainEntry, Lifecycle, classify_error,
    diff_catalogue, parse_deprecation_headers, run_canary,
)
from friday.router.buddy import BuddyBudgets, LocalModelCaps, Presence, WindowsQoS, background_decision, local_model_caps
from friday.router.routing import (
    Candidate, ExecuteResult, ModelRouter, RouteDecision, RouteRequest,
)
from friday.router.service import RouterService
from friday.router.answer_verification import (
    Verification, isolated_prompt, solve, split_subtasks,
    verify_answer)

__all__ = [
    "RequestClassifier", "ComplexityLevel", "RequestMode",
    "RequestRouter",
    "ModelSpec", "PrivacyClass", "ProviderConfigError",
    "ProviderRegistry", "ProviderSpec",
    "QuotaSpec", "Role", "Sensitivity",
    "ChatResult", "OpenAIAdapter", "TransportResponse", "redact",
    "urllib_transport",
    "KeyStatus", "KeyVault",
    "Breaker", "Health", "HealthStore", "QuotaLedger",
    "CanaryResult", "ChainEntry", "Lifecycle", "classify_error",
    "diff_catalogue", "parse_deprecation_headers", "run_canary",
    "BuddyBudgets", "LocalModelCaps", 
    "Presence", "WindowsQoS", "background_decision",
    "local_model_caps",
    "Candidate", "ExecuteResult", "ModelRouter", "RouteDecision",
    "RouteRequest", "RouterService",
    "Verification", "isolated_prompt", "solve",
    "split_subtasks", "verify_answer",
]
