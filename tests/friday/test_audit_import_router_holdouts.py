"""Audit holdouts: imported profiles never self-grant router
authority; custom providers cannot smuggle Groq / plain-http."""
import pytest
from friday.profile import ProfileStore
from friday.router.providers import ProviderRegistry


def test_import_strips_router_and_repair_settings(tmp_path):
    src = tmp_path / "p.toml"
    src.write_text(
        'user_name = "X"\n[settings]\n'
        '"router.allow_personal_gemini" = true\n'
        '"repair.enabled" = true\n'
        '"apps.file_manager" = "Files"\n'
        '"ui.orb_always_visible" = false\n', encoding="utf-8")
    store = ProfileStore(tmp_path / "store")
    prof = store.import_profile(src)
    assert not any(k.startswith(("router.", "repair."))
                   for k in prof.settings)
    # apps.* names a program to launch: authority, stripped
    # like router/repair.  A benign UI preference survives.
    assert "apps.file_manager" not in prof.settings
    assert prof.settings.get("ui.orb_always_visible") is False


def test_custom_groq_host_refused_any_id():
    reg = ProviderRegistry(settings={})
    with pytest.raises(ValueError):
        reg.add_custom({"id": "fast", "base_url":
                        "https://api.groq.com/openai/v1",
                        "models": [{"id": "m"}]})


def test_custom_plain_http_remote_refused_loopback_ok():
    reg = ProviderRegistry(settings={})
    with pytest.raises(ValueError):
        reg.add_custom({"id": "x1", "base_url":
                        "http://example.com/v1",
                        "models": [{"id": "m"}]})
    spec = reg.add_custom({"id": "x2", "base_url":
                           "http://127.0.0.1:1234/v1",
                           "models": [{"id": "m"}]})
    assert spec.id == "x2"


def test_stored_invalid_custom_never_blocks_boot():
    reg = ProviderRegistry(settings={
        "router.custom_providers": [
            {"id": "fast", "base_url":
             "https://api.groq.com/openai/v1",
             "models": [{"id": "m"}]}]})
    provider_ids = [p.id for p in reg.all()]
    assert "fast" not in provider_ids
    # The invalid custom entry is dropped, the built-ins are not:
    # an empty registry would satisfy the line above vacuously.
    assert "openrouter" in provider_ids
    assert "nvidia" in provider_ids
