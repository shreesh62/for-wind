"""NVIDIA registry ordering — the measured latency/reliability decisions.

Each assertion here encodes an observation from probing the live endpoint, so a
future registry edit that silently reintroduces a known-bad lead will fail:

* a moderation model led general classification and rejected every plain chat
  request with HTTP 400;
* a model that times out (and is retried 3x by the provider before raising) sat
  ahead of fast working models on the interactive capabilities;
* the top working reasoning model cost ~25s per call and was the one that
  rate-limited out mid-run.

These are ordering assertions only — no network access.
"""

from __future__ import annotations

import pytest

from friday.models.router import ModelCapability, ModelRouter
from friday.models.providers.nvidia_provider import NvidiaProvider


@pytest.fixture(scope="module")
def provider():
    return NvidiaProvider()


@pytest.fixture(scope="module")
def router(provider):
    r = ModelRouter()
    # Registered directly so ordering is testable without an API key.
    r._providers["nvidia"] = provider
    return r


def _order(router, provider, capability):
    return router._models_for(provider, capability)


def test_classification_is_led_by_a_fast_model(router, provider):
    order = _order(router, provider, ModelCapability.CLASSIFICATION)
    assert order[0] == "nvidia/nemotron-3.5-lightning-30b-a3b"


def test_no_stale_catalogue_models_registered(provider):
    # Live 2026-12-28: previous registry absent from NIM catalogue.
    ids = {m.model_id for m in provider.models}
    assert ids == {
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "qwen/qwen4-35b-a3b",
        "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "nvidia/nemotron-3.5-embed-1b",
    }


def test_conversation_is_led_by_super_vl(router, provider):
    order = _order(router, provider, ModelCapability.CONVERSATION)
    assert order[0] == "nvidia/nemotron-3.5-super-vl-120b-a12b"


def test_coding_is_led_by_qwen(router, provider):
    order = _order(router, provider, ModelCapability.CODING)
    assert order[0] == "qwen/qwen4-35b-a3b"


def test_reasoning_is_led_by_lightning(router, provider):
    order = _order(router, provider, ModelCapability.REASONING)
    assert order[0] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert "qwen/qwen4-35b-a3b" in order, "failover must remain"


def test_summarization_led_by_lightning(router, provider):
    """Summarization is user-facing prose; a 4B model is the wrong trade there."""
    order = _order(router, provider, ModelCapability.SUMMARIZATION)
    assert order[0] == "nvidia/nemotron-3.5-lightning-30b-a3b"


def test_embedding_stays_isolated_from_chat_capabilities(provider):
    # Live 2026-12-28 rerun: embed-1b/8b DEGRADED, other
    # catalogue embedders 404; no embedding capability is
    # claimed until a live canary proves a route.
    embed = next(m for m in provider.models if m.model_id == "nvidia/nemotron-3.5-embed-1b")
    assert embed.capabilities == []


def test_every_text_capability_has_more_than_one_candidate(router, provider):
    """Failover is meaningless with a single candidate."""
    for capability in (
        ModelCapability.CLASSIFICATION,
        ModelCapability.CONVERSATION,
        ModelCapability.REASONING,
        ModelCapability.SUMMARIZATION,
    ):
        order = _order(router, provider, capability)
        assert len(order) >= 2, f"{capability.value} has no failover candidate"
