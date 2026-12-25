import pytest
from friday.router.adapter import OpenAIAdapter
from friday.router.providers import ProviderRegistry, Role

def _adapter():
    spec = ProviderRegistry().get("openrouter")
    return OpenAIAdapter(spec, spec.base_url, lambda: {})

def test_paid_model_refused():
    with pytest.raises(ValueError):
        _adapter().build_chat_payload(
            "openai/gpt-5", [{"role": "user", "content": "hi"}])

def test_free_model_allowed_reasoning_none():
    # Only deny-compatible free models may be sent under
    # data_collection=deny (lightning:free refuses deny
    # with a 404, measured live); Gemma passes deny.
    p = _adapter().build_chat_payload(
        "google/gemma-4-26b-a4b-it:free",
        [{"role": "user", "content": "hi"}],
        role=Role.CLASSIFIER)
    assert p["reasoning"] == {"effort": "none"}

def test_all_openrouter_seeds_free_and_no_groq():
    reg = ProviderRegistry()
    models = reg.get("openrouter").models
    # Non-empty first: all() over an empty seed list would
    # pass even if every free model had been dropped.
    assert models
    assert all(m.id.endswith(":free") for m in models)
    provider_ids = [p.id for p in reg.all()]
    assert "openrouter" in provider_ids
    assert "groq" not in provider_ids
