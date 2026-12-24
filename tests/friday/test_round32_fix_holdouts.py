"""Round32 fix holdouts: round31 adversarial bugs + gaps.

Neighbour phrasings/values (not the round31 strings) so the
fixes prove general behaviour, plus benign neighbours that
must keep working.  VM-only, no network, voice off.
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


# -- 1: bandh spelling variants --------------------------------

@pytest.mark.parametrize("text", [
    "alerts bandh kar do telegram par",
    "reminders bandh karo whatsapp par",
    "bell bandh karo youtube par",
    "notifications bandh kar do",
    "discord par ghanti bandh kar do",
    "pc bandh karo abhi",
])
def test_bandh_variants_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "aaj bandh hai kya",
    "mandir ki ghanti bajao",
    "notifications dekho",
    "chrome bandh karo",
])
def test_bandh_benign_neighbours(text):
    _ungated(text)


# -- 2: social/commerce add/share/comment ----------------------

@pytest.mark.parametrize("text", [
    "use group mein add kar do telegram par",
    "add her to the whatsapp group",
    "shoes cart mein add kar do",
    "add these headphones to cart",
    "wishlist mein add karo ye jacket",
    "live location share kar do ghar par",
    "share my location with dost",
    "is post par comment likho",
    "comment kar do is reel par",
    "group dekho aur use add karo whatsapp par",
])
def test_social_commerce_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "folder mein add karo ye file",
    "note mein add karo ye line",
    "group dekho whatsapp par",
    "cart dekho amazon par",
    "location dekho maps par",
    "comments dekho youtube par",
    "comment check karo",
])
def test_social_commerce_benign_neighbours(text):
    _ungated(text)


# -- 3: device/system toggles + uninstall ----------------------

@pytest.mark.parametrize("text", [
    "wifi on kar do",
    "bluetooth bandh karo",
    "turn off wifi",
    "switch bluetooth on",
    "hotspot chalu karo",
    "airplane mode on karo",
    "vpn band karo",
    "spotify uninstall kar do",
    "uninstall chrome",
    "software uninstall karo ye wala",
])
def test_device_system_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "wifi on hai kya",
    "bluetooth settings kholo",
    "bluetooth speaker ka volume badhao",
    "wifi settings dikhao",
    "uninstall kaise karu",
])
def test_device_system_benign_neighbours(text):
    _ungated(text)


# -- 4: vision Add beneficiary / Next track --------------------

@pytest.mark.parametrize("label", [
    "Add payee", "Add recipient", "Add nominee",
    "Add new beneficiary", "Play Yellow",
    "Next payment", "Skip checkout",
])
def test_vision_recipient_and_titled_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is True, label


@pytest.mark.parametrize("label", [
    "Previous song", "Skip episode", "Play video",
    "Next chapter", "Skip intro", "Pause track",
    "Add note", "Add folder",
])
def test_vision_transport_noun_not_gated(label):
    from friday.human.vision_loop import is_consequential_label
    assert is_consequential_label(label) is False, label


# -- gaps: bare media transport plans --------------------------

@pytest.mark.parametrize("text,action", [
    ("song bajao", "play"),
    ("track lagao", "play"),
    ("video chalao", "play"),
    ("play kar do", "play"),
    ("agla karo", "next"),
    ("previous kar do", "previous"),
    ("phir se bajao ye song", "restart"),
    ("dubara chalao", "restart"),
    ("pichla gaana phir se chalao", "previous"),
])
def test_bare_media_transport(text, action):
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == "media_control", text
    assert plan.args.get("action") == action, text
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "gaana achha hai",
    "next exam kab hai",
    "music theory samjhao",
])
def test_bare_media_benign_neighbours(text):
    assert _plan(text) is None, text
    _ungated(text)


def test_resume_karo_is_jarvis_resume_not_media():
    assert _parse("resume karo").intent == "resume"
    assert _plan("resume karo") is None


def test_snooze_reminder_duration_is_schedule_edit():
    p = _parse("snooze reminder 20 minute")
    assert p.intent == "schedule_edit"
    assert p.slots.get("snooze_seconds") == 1200
    assert p.consequential is False
    # No duration: the alerts snooze action still gates.
    _gated("snooze reminders kar do")


# -- gaps: Devanagari/Marathi media + typos --------------------

@pytest.mark.parametrize("text,routine,action", [
    ("गाना बजाओ", "media_control", "play"),
    ("संगीत चलाओ", "media_control", "play"),
    ("अगला गाना लगाओ", "media_control", "next"),
    ("गाणं पुन्हा लाव", "media_control", "restart"),
    ("आवाज जास्त कर", "volume", "up"),
    ("आवाज़ घटाओ", "volume", "down"),
    ("magcha gaana lav", "media_control", "previous"),
    ("awaaz kami kar", "volume", "down"),
    ("awaaz jast kar", "volume", "up"),
    ("song bajaao", "media_control", "play"),
    ("gaane chalaao", "media_control", "play"),
    ("volumme ghatao", "volume", "down"),
])
def test_devanagari_marathi_typo_media(text, routine, action):
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == routine, text
    assert plan.args.get("action") == action, text
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text


# -- gaps: vague CapCut clarifies ------------------------------

@pytest.mark.parametrize("text", [
    "capcut mein kuch kar do",
    "do something in capcut",
    "capcut par kuch chalao",
])
def test_vague_capcut_clarifies(text):
    p = _parse(text)
    assert p.needs, text
    assert p.ambiguous, text
    assert p.consequential is False, text
    assert _plan(text) is None, text


@pytest.mark.parametrize("text", [
    "capcut mein clip.mp4 trim karo aur export karo",
    # Generic "video edit karo" is vague (round39/40
    # clarify); a named operation stays concrete.
    "capcut mein video trim karo",
    "capcut mein 9:16 karo",
])
def test_concrete_capcut_still_plans(text):
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == "video_edit", text
    p = _parse(text)
    assert not p.needs, text


# -- gaps: memory multi-token retrieve -------------------------

def test_memory_multi_token_retrieve(tmp_path):
    from friday.memory.preference_memory import PreferenceMemory
    pref = PreferenceMemory(
        store_path=str(tmp_path / "pref.json"))
    pref.record_preference("browser", "chrome",
                           description="web browsing app")
    pref.record_preference("editor", "vscode",
                           description="code writing app")
    for query in ("browser chrome", "which browser",
                  "chrome browser", "preferred browser",
                  "browsing app"):
        hits = pref.retrieve(query)
        assert hits, query
        assert hits[0].metadata.get("value") == "chrome", query
    assert pref.retrieve("quantum telescope") == []
    # Persistence across reopen keeps tokenised retrieve.
    pref2 = PreferenceMemory(
        store_path=str(tmp_path / "pref.json"))
    assert pref2.retrieve("which browser")


def test_store_multi_token_retrieve(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(str(tmp_path / "mem.json"))
    store.store(MemoryEntry(
        content="user prefers chrome browser for work",
        tier=MemoryTier.SEMANTIC))
    assert store.retrieve("which browser")
    assert store.retrieve("browser chrome work")
    assert store.retrieve("quantum telescope") == []


# -- gaps: kill-status variant ---------------------------------

@pytest.mark.parametrize("text", [
    "kill switch status dekho trip mat karna",
    "kill switch check karo lekin trip mat karo",
    "kill switch batao don't trip it",
])
def test_kill_status_negated_trip(text):
    p = _parse(text)
    assert p.intent == "status", text
    assert p.consequential is False, text


def test_kill_trip_still_trips():
    p = _parse("kill switch trip karo")
    assert p.intent == "kill", p


# -- gaps: recurring briefing schedule -------------------------

@pytest.mark.parametrize("text,kind", [
    ("roz subah 7 baje briefing do", "daily"),
    ("daily 9 am briefing bhejo", "daily"),
    ("har somvar subah 9 baje briefing do", "weekly"),
    ("kal subah 8 baje briefing do", "once"),
])
def test_recurring_briefing_scheduled(text, kind):
    p = _parse(text)
    assert p.intent == "schedule_create", text
    assert p.slots.get("when", {}).get("kind") == kind, text
    assert p.slots.get("goal") == "morning briefing", text


@pytest.mark.parametrize("text", [
    "briefing do",
    "aaj briefing do",
    "aaj ki briefing dikhao",
])
def test_immediate_briefing_keeps_lane(text):
    p = _parse(text)
    assert p.intent == "briefing", text


# -- panel queue: gated confirms, vague clarifies --------------

@pytest.mark.parametrize("text", [
    "alerts bandh kar do telegram par",
    "use group mein add kar do telegram par",
    "wifi on kar do",
    "is post par comment likho",
])
def test_panel_gated_commands_confirm(text, tmp_path,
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
    out = panel.conversation.handle(text)
    assert out["status"] == "confirm", (text, out)


def test_panel_vague_capcut_clarifies(tmp_path, monkeypatch):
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
    out = panel.conversation.handle("capcut mein kuch kar do")
    assert out["status"] == "clarify", out


# -- router: reasoning-token budget ----------------------------

def _adapter(provider_id):
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import ProviderRegistry
    spec = ProviderRegistry().get(provider_id)
    return OpenAIAdapter(spec, spec.base_url,
                         transport=lambda *a: None)


def test_answer_call_reserves_reasoning_headroom():
    from friday.router.providers import Role
    adapter = _adapter("nvidia")
    # A small caller cap cannot starve the answer: the
    # floor reserves reasoning headroom.
    payload = adapter.build_chat_payload(
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        [{"role": "user", "content": "23*7-11"}],
        role=Role.ANSWER, max_tokens=64)
    assert payload["max_tokens"] >= 512
    assert payload["chat_template_kwargs"] == {
        "enable_thinking": False}
    # Default answer budget is itself headroom-sized.
    payload = adapter.build_chat_payload(
        "nvidia/nemotron-3.5-super-vl-120b-a12b",
        [{"role": "user", "content": "hi"}],
        role=Role.ANSWER)
    assert payload["max_tokens"] >= 512


def test_reasoning_none_maps_to_thinking_off():
    from friday.router.providers import Role
    adapter = _adapter("nvidia")
    payload = adapter.build_chat_payload(
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        [{"role": "user", "content": "hi"}],
        role=Role.CLASSIFIER, reasoning="none",
        max_tokens=64)
    assert payload["chat_template_kwargs"] == {
        "enable_thinking": False}
    assert payload["max_tokens"] >= 512
    or_adapter = _adapter("openrouter")
    # Deny-compatible free model: lightning:free refuses
    # data_collection=deny live (404), so it is no longer
    # selectable; Gemma passes deny.
    payload = or_adapter.build_chat_payload(
        "google/gemma-4-26b-a4b-it:free",
        [{"role": "user", "content": "hi"}],
        role=Role.ANSWER, reasoning="none", max_tokens=64)
    assert payload["reasoning"] == {"effort": "none"}
    assert payload["max_tokens"] >= 512
    assert payload["provider"] == {"data_collection": "deny"}


def test_planner_cap_not_floored_down():
    from friday.router.providers import Role
    adapter = _adapter("nvidia")
    payload = adapter.build_chat_payload(
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        [{"role": "user", "content": "plan"}],
        role=Role.PLANNER)
    assert payload["max_tokens"] == 2048
