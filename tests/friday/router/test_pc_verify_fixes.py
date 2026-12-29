"""PC verify 2026-12-20 defects: public question privacy-blocked,
misleading no-key message, single-probe-model red."""
from friday.api.routes.panel import PanelState


class _Result:
    ok = True
    text = "answer"


class _Adapter:
    def __init__(self):
        self.calls = []

    def complete_text(self, prompt="", role=None,
                      sensitivity=None, messages=None,
                      language=""):
        joined = "\n".join(m["content"] for m in messages or [])
        self.calls.append((joined or prompt, sensitivity))
        self.messages = messages
        return _Result()

    def keyed_providers(self):
        return ["nvidia", "openrouter"]


def _service():
    svc = PanelState.__new__(PanelState)
    svc.router_adapter = _Adapter()
    svc.recall_context = lambda text: "MEMORY FACT deadline-june"
    return svc


def test_public_question_routes_public_without_memory():
    svc = _service()
    assert svc._model_answer(
        "Explain in two short lines why the sky is blue.") == "answer"
    prompt, sensitivity = svc.router_adapter.calls[0]
    assert sensitivity == "public"
    assert "MEMORY FACT" not in prompt
    assert svc.router_adapter.messages[0]["role"] == "system"


def test_personal_question_stays_personal_with_memory():
    svc = _service()
    svc._model_answer("What is my university deadline?")
    prompt, sensitivity = svc.router_adapter.calls[0]
    assert sensitivity == "personal"
    assert "MEMORY FACT deadline-june" in prompt


def test_probe_models_deduped_seed_order():
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import _probe_models
    reg = ProviderRegistry()
    for pid in ("nvidia", "openrouter"):
        spec = reg.get(pid)
        ids = [m.id for m in spec.models]
        probes = _probe_models(spec, ids)
        assert probes and len(probes) == len(set(probes))
        assert all(p in ids for p in probes)
    # OpenRouter probes must stay :free
    spec = reg.get("openrouter")
    assert all(p.endswith(":free")
               for p in _probe_models(spec, [m.id for m in spec.models]))
