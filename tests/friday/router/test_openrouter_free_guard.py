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
    p = _adapter().build_chat_payload(
        "nvidia/nemotron-3.5-lightning:free",
        [{"role": "user", "content": "hi"}],
        role=Role.CLASSIFIER)
    assert p["reasoning"] == {"effort": "none"}

def test_all_openrouter_seeds_free_and_no_groq():
    reg = ProviderRegistry()
    assert all(m.id.endswith(":free")
               for m in reg.get("openrouter").models)
    assert "groq" not in [p.id for p in reg.all()]
