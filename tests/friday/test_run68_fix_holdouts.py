"""Run68 mechanism holdouts (unseen): API keys travel in
headers only, never URL query; TTS/model fallback routing is
honest about substitution. Run68's named ids were absent from
the candidate (unverified); these pin the mechanisms directly.
Fake transport only, no real keys."""
import pytest

from friday.profile import CredentialBroker, InMemoryBackend, Profile
from friday.router import RouterService, TransportResponse
from friday.router.adapter import _credential_query_key
from friday.router.providers import ProviderSpec


class Transport:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append((method, url, dict(headers)))
        return TransportResponse(200, {}, {"data": [{"id": "m-a"}]})


def _adapter(tmp_path):
    profile = Profile(user_name="Test User")
    broker = CredentialBroker(profile, InMemoryBackend())
    transport = Transport()
    svc = RouterService(profile, broker, tmp_path,
                        transport=transport)
    return svc.vault.adapter("nvidia"), transport


@pytest.mark.parametrize("query", [
    "api_key=abc", "after=x&token=abc", "KEY=abc",
    "access%5Ftoken=abc", "x-api-key=abc", "signature=abc",
    "page=2&secret=abc",
])
def test_credential_query_keys_detected(query):
    assert _credential_query_key(query)


@pytest.mark.parametrize("query", [
    "after=m-a", "page=2", "cursor=abc", "limit=50",
    "keyword=keys", "monkey=see",
])
def test_benign_query_keys_allowed(query):
    assert not _credential_query_key(query)


def test_catalogue_next_link_with_key_refused_unsent(tmp_path):
    adapter, transport = _adapter(tmp_path)
    for bad in ("/v1/models?api_key=abc",
                "/v1/models?after=x&token=abc",
                "https://integrate.api.nvidia.com/v1/models"
                "?key=abc"):
        with pytest.raises(ValueError):
            adapter.list_models(url=bad)
    assert transport.calls == []


def test_catalogue_caller_query_with_key_refused_unsent(tmp_path):
    adapter, transport = _adapter(tmp_path)
    with pytest.raises(ValueError):
        adapter.list_models(query={"api_key": "abc"})
    with pytest.raises(ValueError):
        adapter.list_models(query={"page": "2", "token": "abc"})
    assert transport.calls == []
    resp = adapter.list_models(query={"page": "2"})
    assert resp.status == 200
    assert transport.calls[0][1].endswith("?page=2")


def test_query_auth_style_never_key_in_url():
    spec = ProviderSpec(id="x", name="X",
                        base_url="https://api.example.com/v1",
                        auth="query")
    assert spec.auth == "x-api-key"


def test_custom_provider_query_auth_refused():
    from friday.router.providers import ProviderRegistry
    with pytest.raises(ValueError, match="header"):
        ProviderRegistry(providers=[]).add_custom({
            "id": "custom1", "name": "Custom",
            "base_url": "https://api.example.com/v1",
            "auth": "query", "models": []})


def test_tts_voice_substitution_is_visible():
    from friday.voice.interfaces import resolve_voice
    # Hindi voice selected for English text: substituted, said so.
    r = resolve_voice("en", "hf_alpha", "hello there")
    assert r["id"] == "af_heart"
    assert r["substituted"] is True
    assert r["requested"] == "hf_alpha"
    # Matching selection: honoured, no substitution claimed.
    r = resolve_voice("en", "af_bella", "hello there")
    assert r["id"] == "af_bella" and r["substituted"] is False
    # No selection: default, not a substitution.
    r = resolve_voice("hi", "", "नमस्ते")
    assert r["id"] == "hf_alpha" and r["substituted"] is False
    # Unknown id: substituted, unknown never echoed as requested.
    r = resolve_voice("en", "not_a_voice", "hello")
    assert r["substituted"] is True and r["requested"] == ""


def test_model_fallback_detail_names_primary_and_fallback():
    # Source-level pin plus behaviour via existing router fakes
    # is covered by neighbours; here the detail contract: a
    # fallback success detail must not be empty/silent.
    import inspect
    from friday.router import routing
    src = inspect.getsource(routing)
    assert "answered via {candidate.provider}" in src
    assert "primary {attempts[0].provider}" in src
