import pytest

def test_browser_unknown_alias_contradiction():
    from friday.browser_unknown import result_notes, landed_unknown
    assert result_notes({"settle_error": None, "settleError": "boom unseen"})
    assert landed_unknown({"OK": True, "settleError": "boom unseen"}) is True
    assert result_notes({"ok": True, "OK": False})

def test_self_awareness_capabilities_honest_ready():
    from friday.self_awareness import decide
    d = decide("what can you do", surface_attached=False)
    assert "not ready" in d.answer.lower()
    # surrogate wiring key must not crash registry
    from friday.self_awareness import capability_registry
    reg = capability_registry(wiring={"bad\ud800key": True})
    assert isinstance(reg["wiring"], dict)

def test_placeholder_wrapper_unwrapped():
    from friday.placeholder_keys import real_key_or_empty
    assert real_key_or_empty("Bearer nvapi-abc123realvalue") == "nvapi-abc123realvalue"
    assert real_key_or_empty("api_key=sk-or-abc123realvalue") == "sk-or-abc123realvalue"

def test_bounded_io_cap_checked_immediately(tmp_path):
    from friday.bounded_io import iter_lines_capped
    p = tmp_path / "x.txt"; p.write_text("a\n", encoding="utf-8")
    with pytest.raises(ValueError):
        iter_lines_capped(p, max_line_bytes=0)

def test_core_explicit_failure_alias_status_http():
    from friday.core import _explicit_failure
    assert _explicit_failure({"status": "failed: unseen reason"}) is True
    assert _explicit_failure({"http_status": 503}) is True
    assert _explicit_failure({"okFlag": False}) is False  # unknown key, not verdict
    assert _explicit_failure({"OK": False}) is True

def test_model_router_unavailable_case_identity():
    from friday.models.router import ModelRouter, ModelInfo, ModelCapability
    class P:
        name = "nvidia"
        available = True
        models = [ModelInfo(provider="nvidia", model_id="m1",
                            capabilities=[ModelCapability.REASONING])]
    r = ModelRouter(); r.register_provider(P())
    # registered key is "nvidia"; simulate case-variant registration path
    r._providers["NVIDIA"] = r._providers.pop("nvidia")
    r._fallback_order = ["NVIDIA"]
    r._note_model_failure("NVIDIA", "m1", "404 not found")
    # only candidate marked: _models_for returns ranked anyway (pinned),
    # so check the unavailable key is found via a second live model
    P.models = P.models + [ModelInfo(provider="nvidia", model_id="m2",
                            capabilities=[ModelCapability.REASONING], priority=-1)]
    assert r._models_for(P(), ModelCapability.REASONING) == ["m2"]
