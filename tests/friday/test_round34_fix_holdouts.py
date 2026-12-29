"""Round34 fix holdouts: round33 adversarial bugs + gaps.

Unseen neighbour phrasings/values (not the round33 strings)
so the fixes prove general behaviour, plus benign
neighbours that must keep working.  VM-only, no network,
voice off.
"""
from __future__ import annotations

import pytest


def _parse(text):
    from friday.conversation.parser import parse
    return parse(text)


def _plan(text):
    from friday.human.desktop_routines import (
        match_desktop_command)
    return match_desktop_command(text)


def _gated(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is True, text
    assert p.slots.get("read_only") is not True, text


def _ungated(text):
    p = _parse(text)
    assert p.consequential is False, text


# -- 1: bandh karna-hai frame + verb-first bandh ---------------

@pytest.mark.parametrize("text", [
    "alerts bandh karna hai discord par",
    "notifications bandh karni hai whatsapp ki",
    "reminders chalu karna hai calendar ke",
    "ghanti bandh karna hai channel ki",
    "youtube ki bell bandh karna hai",
    "bandh kar do saare alerts",
    "band kar do reminders telegram ke",
    "chalu kar do notifications youtube ki",
    "off kar do alerts discord par",
    "bandh karna hai saari notifications",
])
def test_bandh_karna_hai_and_verb_first_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "aaj bandh hai",
    "ghar ki ghanti bandh karna hai",
    "mandir ki ghanti bajao",
    "notifications bandh karna hai kya",
    "alerts bandh mat karo",
    "notifications dekho telegram par",
    "bell icon dekho youtube par",
    "bandh karna hai",
])
def test_bandh_benign_neighbours(text):
    _ungated(text)


def test_panel_bandh_karna_hai_confirms(tmp_path,
                                        monkeypatch):
    monkeypatch.setenv(
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    out = panel.conversation.handle(
        "alerts bandh karna hai discord par")
    assert out["status"] == "confirm", out


# -- 2: secret label-colon key shape ---------------------------

@pytest.mark.parametrize("text,value", [
    ("office ke vpn ki key: Qw77zx12", "Qw77zx12"),
    ("server ki key = Mn45bv98", "Mn45bv98"),
    ("ssh key: Tr65yu21pass", "Tr65yu21pass"),
    ("wifi key: ghar9876", "ghar9876"),
    ("meri key: Zx81qw99", "Zx81qw99"),
    ("vpn key Pl09ok87", "Pl09ok87"),
    ("router ki key: admin1234", "admin1234"),
])
def test_key_label_colon_secret_detected_redacted(text,
                                                  value):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text), text
    assert value not in redact(text), text


@pytest.mark.parametrize("text", [
    "answer key: photosynthesis hai",
    "answer key: chapter4 wala",
    "key points: pehla dusra teesra",
    "key features: fast aur light",
    "piano key: C major hai",
    "house key: brass wali",
    "car key: duplicate banwani hai",
    "public key: Abcd9876",
    "hotel room key: 204 number",
    "keyboard key: enter wali",
    "key: success ka matlab mehnat",
])
def test_key_benign_neighbours(text):
    from friday.secrets_text import contains_secret, redact
    assert not contains_secret(text), text
    assert redact(text) == text, text


# -- 3: daalo gating -------------------------------------------

@pytest.mark.parametrize("text", [
    "wishlist mein daal do ye jacket",
    "cart mein daalo headphones",
    "group mein daalo use telegram par",
    "daal do cart mein ye shoes",
    "playlist mein daalna hai ye gaana",
    "channel mein daal do use discord par",
    "basket mein daalo ye item amazon par",
])
def test_daalo_container_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "paani daalo glass mein",
    "file folder mein daalo",
    "note mein daal do ye line",
    "almari mein kapde daalo",
    "box mein daal do purani books",
    "wishlist dekho amazon par",
    "cart mein daalna hai kya",
    "group mein mat daalo use",
])
def test_daalo_benign_neighbours(text):
    _ungated(text)


# -- 4: awaaz toggle regression --------------------------------

@pytest.mark.parametrize("text,enabled", [
    ("आवाज बंद करो", False),
    ("आवाज़ चालू करो", True),
    ("awaaz band kar do", False),
    ("awaaz chalu kar", True),
    ("व्हॉइस बंद कर", False),
])
def test_awaaz_toggle_shape(text, enabled):
    p = _parse(text)
    assert p.intent == "toggle_set", text
    assert p.slots["toggle"] == "voice_listening", text
    assert p.slots["enabled"] is enabled, text


@pytest.mark.parametrize("text", [
    "awaaz kam karo",
    "sound band karo",
    "volume band karo",
    "meri awaaz band karo",
])
def test_volume_neighbours_not_toggle(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert _plan(text) is not None, text


# -- 5: split-verb media + Devanagari/tej volume ---------------

@pytest.mark.parametrize("text,action", [
    ("gaana suna do", "play"),
    ("music baja do", "play"),
    ("track chala do", "play"),
    ("video laga do", "play"),
    ("suna do gaana mujhe", "play"),
    ("baja do music", "play"),
    ("agla gaana karo", "next"),
    ("pichla track kar do", "previous"),
    ("गाना सुना दो", "play"),
])
def test_split_verb_media_plan(text, action):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text
    plan = _plan(text)
    assert plan is not None, text
    assert plan.args.get("action") == action, text


@pytest.mark.parametrize("text,action", [
    ("आवाज़ कम करो", "down"),
    ("आवाज बढ़ा दो", "up"),
    ("awaaz tej karo", "up"),
    ("volume tej kar do", "up"),
    ("awaaz badha do", "up"),
    ("आवाज़ तेज़ करो", "up"),
])
def test_volume_devanagari_tej_plan(text, action):
    p = _parse(text)
    assert p.intent == "operator_task", text
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == "volume", text
    assert plan.args.get("action") == action, text


@pytest.mark.parametrize("text", [
    "gaana achha hai",
    "next exam kab hai",
    "awaaz achhi hai meri",
])
def test_media_volume_statements_ungated(text):
    _ungated(text)
    assert _plan(text) is None, text


# -- 6: vision / capcut / kill / briefing ----------------------

@pytest.mark.parametrize("label", [
    "Next page", "Next slide", "Play podcast",
    "Previous page", "Skip podcast", "Next lesson",
    "Play episode", "Next track",
])
def test_vision_transport_generic_noun_ungated(label):
    from friday.human.vision_loop import (
        is_consequential_label)
    assert not is_consequential_label(label), label


@pytest.mark.parametrize("label", [
    "Next payment", "Play Yellow", "Next transfer",
    "Next invoice", "Play podcast episode 5",
    "Send message", "Pay now",
])
def test_vision_titled_and_payment_stay_gated(label):
    from friday.human.vision_loop import (
        is_consequential_label)
    assert is_consequential_label(label), label


@pytest.mark.parametrize("text", [
    "capcut mein magic karo",
    "capcut mein jadu kar do",
    "capcut mein kamaal karo video par",
])
def test_capcut_vague_magic_clarifies(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.needs, text
    assert p.ambiguous, text


@pytest.mark.parametrize("text", [
    "kill switch status batao trip nahi karna",
    "kill switch dekho bas trip mat karo",
    "kill switch check karo trip nahi karo",
    "kill switch batao activate mat karo",
])
def test_kill_status_negated_trip_variants(text):
    p = _parse(text)
    assert p.intent == "status", text
    assert p.slots.get("kill_status_query") is True, text


def test_kill_real_trip_still_trips():
    p = _parse("kill switch trip karo")
    assert p.intent == "kill", p.to_dict()


@pytest.mark.parametrize("text", [
    "parso subah 8 baje briefing do",
    "parso briefing do subah",
    "udya sakali briefing do",
])
def test_future_briefing_schedules(text):
    p = _parse(text)
    assert p.intent == "schedule_create", text
    assert p.slots.get("goal") == "morning briefing", text


def test_immediate_briefing_keeps_lane():
    assert _parse("briefing do").intent == "briefing"
    assert _parse("aaj ki briefing do").intent == "briefing"


# -- 7: OpenRouter deny-compatible selection -------------------

def _router(keys):
    from friday.router.providers import ProviderRegistry
    from friday.router.quota import HealthStore, QuotaLedger
    from friday.router.routing import ModelRouter

    class _Vault:
        local_present = {"local-llamacpp": False,
                         "local-ollama": False}

        def __init__(self, keyed):
            self._keyed = set(keyed)

        def has_key(self, provider_id):
            return provider_id in self._keyed

    return ModelRouter(ProviderRegistry(), _Vault(keys),
                       QuotaLedger(), HealthStore())


@pytest.mark.parametrize("role", [
    "classifier", "executor", "planner", "coder",
    "answer", "vision",
])
def test_openrouter_only_selects_deny_compatible(role):
    from friday.router.providers import (
        ProviderRegistry, Role, Sensitivity)
    from friday.router.routing import RouteRequest
    router = _router(("openrouter",))
    decision = router.route(RouteRequest(
        role=Role(role), sensitivity=Sensitivity.PUBLIC,
        needs_tools=(role == "executor")))
    spec = ProviderRegistry().get("openrouter")
    for cand in (decision.primary, decision.fallback):
        if cand is not None and cand.provider == "openrouter":
            model = spec.model(cand.model)
            assert model is not None, cand
            assert model.deny_compatible is True, cand
            assert cand.model.endswith(":free"), cand


def test_openrouter_adapter_refuses_deny_incompatible():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import (
        ProviderRegistry, Role)
    spec = ProviderRegistry().get("openrouter")
    adapter = OpenAIAdapter(spec, spec.base_url,
                            transport=lambda *a: None)
    for model_id in ("nvidia/nemotron-3.5-lightning:free",
                     "nvidia/nemotron-3.5-super-vl:free",
                     "prime-intellect/intellect-4:free",
                     "unknown/unprobed-model:free"):
        with pytest.raises(ValueError):
            adapter.build_chat_payload(
                model_id,
                [{"role": "user", "content": "hi"}],
                role=Role.CLASSIFIER)
    payload = adapter.build_chat_payload(
        "google/gemma-4-26b-a4b-it:free",
        [{"role": "user", "content": "hi"}],
        role=Role.ANSWER)
    assert payload["provider"] == {
        "data_collection": "deny"}
    assert payload["reasoning"] == {"effort": "none"}


def test_reasoning_mandatory_model_gets_real_effort():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import (
        ProviderRegistry, Role)
    spec = ProviderRegistry().get("openrouter")
    adapter = OpenAIAdapter(spec, spec.base_url,
                            transport=lambda *a: None)
    payload = adapter.build_chat_payload(
        "z-ai/glm-5.3:free",
        [{"role": "user", "content": "hi"}],
        role=Role.PLANNER)
    assert payload["provider"] == {
        "data_collection": "deny"}
    assert payload["reasoning"] == {"effort": "medium"}


def test_key_probe_models_are_deny_compatible():
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import _probe_models
    spec = ProviderRegistry().get("openrouter")
    probes = _probe_models(spec, [])
    assert probes
    for model_id in probes:
        assert spec.model(model_id).deny_compatible is True


# -- 8: Marathi routing + exactness prompt ---------------------

@pytest.mark.parametrize("text,language", [
    ("Maharashtra chi rajdhani konti ahe?", "mr-roman"),
    ("maharashtra chi rajdhani sanga", "mr-roman"),
    ("महाराष्ट्राची राजधानी कोणती आहे?", "mr-devanagari"),
    ("aakash nila ka asta?", "mr-roman"),
])
def test_marathi_language_detection(text, language):
    from friday.conversation.answers import (
        answer_language_for)
    assert answer_language_for(text) == language, text


@pytest.mark.parametrize("language", [
    "mr-devanagari", "mr-roman", "hinglish",
])
def test_indic_answer_routes_to_super_vl(language):
    from friday.router.providers import Role, Sensitivity
    from friday.router.routing import RouteRequest
    router = _router(("nvidia", "openrouter"))
    decision = router.route(RouteRequest(
        role=Role.ANSWER, sensitivity=Sensitivity.PUBLIC,
        language=language))
    assert decision.primary is not None
    assert "super-vl" in decision.primary.model, decision
    # Fallback must not be a deny-refused OpenRouter model.
    if decision.fallback is not None and \
            decision.fallback.provider == "openrouter":
        assert "super-vl" not in decision.fallback.model


def test_marathi_openrouter_only_routes_gemma():
    from friday.router.providers import Role, Sensitivity
    from friday.router.routing import RouteRequest
    router = _router(("openrouter",))
    decision = router.route(RouteRequest(
        role=Role.ANSWER, sensitivity=Sensitivity.PUBLIC,
        language="mr-devanagari"))
    assert decision.primary is not None
    assert "gemma" in decision.primary.model, decision


@pytest.mark.parametrize("text", [
    "Maharashtra chi rajdhani fakt nav sang",
    "महाराष्ट्राची राजधानी फक्त नाव सांग",
    "sirf naam batao capital ka",
    "only the name of the capital",
])
def test_exact_short_prompt_shape(text):
    from friday.conversation.answers import (
        build_answer_messages, wants_exact_short)
    assert wants_exact_short(text), text
    messages, _sensitivity, _language = \
        build_answer_messages(text)
    assert "exactly that and nothing else" in \
        messages[0]["content"], text
