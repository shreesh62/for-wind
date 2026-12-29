"""Round36 fix holdouts: round35 adversarial bugs + gaps.

Unseen neighbour phrasings/values (not the round35
strings) so the fixes prove general behaviour, plus
benign neighbours that must keep working.  VM-only, no
network, voice off.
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


def _panel(tmp_path, monkeypatch):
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
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


# -- 1: secret dash/hai separators -----------------------------

@pytest.mark.parametrize("text,value", [
    ("office vpn key - Mn45bv98", "Mn45bv98"),
    ("broadband key - netpass77", "netpass77"),
    ("hotspot ki key hai Tr65yu21", "Tr65yu21"),
    ("apni key hai Pl09ok87", "Pl09ok87"),
    ("server key hai mera wala Zx81qw99", "Zx81qw99"),
    ("ssh key — Qw77zx12pass", "Qw77zx12pass"),
    ("modem key - admin9876 yaad rakho", "admin9876"),
])
def test_key_dash_hai_secret_detected_redacted(text, value):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text), text
    assert value not in redact(text), text


@pytest.mark.parametrize("text", [
    "house key - brass wali hai",
    "answer key - photosynthesis",
    "piano key hai c major mein",
    "meri key hai kho gayi kal",
    "key points - pehla aur dusra",
    "hotel key - reception par rakhi hai",
    "car key hai dashboard par",
    "key hai success ki mehnat",
    "public key - ssh-rsa wala text",
    "door key hai meri jeb mein",
    "keyboard key - enter wali",
    "meri key hai duplicate banwani",
])
def test_key_dash_hai_benign_neighbours(text):
    from friday.secrets_text import contains_secret, redact
    assert not contains_secret(text), text
    assert redact(text) == text, text


def test_panel_secret_dash_refused_no_echo(tmp_path,
                                           monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "meri vpn key - Qw12er34 yaad rakho")
    assert out["status"] == "refused", out
    assert out["intent"] == "secret_refused", out
    assert "Qw12er34" not in str(out), out


def test_panel_secret_hai_refused_no_echo(tmp_path,
                                          monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "wifi ki key hai Zx98cv76 yaad rakho")
    assert out["status"] == "refused", out
    assert out["intent"] == "secret_refused", out
    assert "Zx98cv76" not in str(out), out


# -- 2: bandh chahiye / Devanagari / mixed frames --------------

@pytest.mark.parametrize("text", [
    "alerts band karna chahiye discord par",
    "notifications chalu karna chahiye youtube ki",
    "reminders band karni chahiye calendar ke",
    "band karna chahiye saari notifications",
    "ghanti band karna chahiye channel ki",
    "नोटिफिकेशन चालू करना है telegram par",
    "अलर्ट बंद करना है whatsapp par",
    "notifications बंद करना चाहिए discord par",
    "reminders बंद करनी पड़ेगी",
    "alerts chalu karna padega twitch par",
])
def test_bandh_obligation_frames_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "ghar ki ghanti band karna chahiye",
    "mandir ki bell band karna hai",
    "aaj bandh hai sheher mein",
    "notifications dekho whatsapp par",
    "alerts band mat karo",
])
def test_bandh_obligation_benign_neighbours(text):
    _ungated(text)


def test_panel_bandh_chahiye_confirms(tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "notifications band karna chahiye whatsapp ki")
    assert out["status"] == "confirm", out


def test_panel_bandh_padegi_confirms_not_denied(
        tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "alerts band karni padegi telegram par")
    assert out["status"] == "confirm", out


# -- 3: question de-gate neighbours + daalo over-gates ---------

@pytest.mark.parametrize("text", [
    "alerts band karna hai kya discord par",
    "kya notifications band karni hai whatsapp ki",
    "reminders chalu karna hai ya nahi",
    "band karna hai kya saare alerts",
    "cart mein daalna hai kya ye shoes",
    "kya group mein daalna hai use",
    "क्या alerts बंद करने हैं",
])
def test_karna_hai_question_neighbours_ungated(text):
    p = _parse(text)
    assert p.consequential is False, text
    assert p.intent == "answer", text


@pytest.mark.parametrize("text", [
    "alerts band karna hai kya telegram par abhi karo",
    "notifications band karo whatsapp ki",
    "group mein daal do use",
])
def test_question_shape_with_imperative_stays_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "kapde bag mein daalo",
    "bag mein samaan daal do",
    "kitabein basket mein daalo",
    "group mein mat daalna use",
    "cart mein mat daalna ye",
    "wishlist mein daalna mat jacket",
])
def test_daalo_physical_and_negation_ungated(text):
    _ungated(text)


@pytest.mark.parametrize("text", [
    "samaan bag mein daalo amazon par",
    "shoes bag mein daalo",
    "wishlist mein daalo ye jacket",
    "basket mein daalo ye item flipkart par",
])
def test_daalo_commerce_stays_gated(text):
    _gated(text)


# -- 4: Devanagari split + media nouns, split-media class ------

@pytest.mark.parametrize("text,enabled", [
    ("आवाज़ बंद कर दो", False),
    ("माइक बंद कर दो", False),
    ("माइक चालू करो", True),
    ("mic band kar do", False),
])
def test_devanagari_split_toggle(text, enabled):
    p = _parse(text)
    assert p.intent == "toggle_set", text
    assert p.slots["toggle"] == "voice_listening", text
    assert p.slots["enabled"] is enabled, text


@pytest.mark.parametrize("text,action", [
    ("आवाज़ कम कर दो", "down"),
    ("आवाज़ तेज़ कर दो", "up"),
    ("volume kam kar do", "down"),
])
def test_devanagari_split_volume(text, action):
    p = _parse(text)
    assert p.intent == "operator_task", text
    plan = _plan(text)
    assert plan is not None, text
    assert plan.routine == "volume", text
    assert plan.args.get("action") == action, text


@pytest.mark.parametrize("text,action", [
    ("म्यूज़िक चला दो", "play"),
    ("पिछला ट्रैक करो", "previous"),
    ("अगला ट्रैक करो", "next"),
    ("पॉडकास्ट सुना दो", "play"),
    ("podcast baja do", "play"),
    ("album suna do mujhe", "play"),
    ("suna do album", "play"),
    ("reel dikha do", "play"),
    ("dikhao video mujhe", "play"),
    ("video band kar do", "pause"),
    ("podcast band karo", "pause"),
    ("album rok do", "pause"),
    ("agla podcast karo", "next"),
    ("pichla album karo", "previous"),
])
def test_media_object_class_plans(text, action):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.consequential is False, text
    plan = _plan(text)
    assert plan is not None, text
    assert plan.args.get("action") == action, text


@pytest.mark.parametrize("text", [
    "podcast achha hai",
    "album dekho spotify par",
    "reel banao instagram par",
    "दो गाने चलाओ",
])
def test_media_neighbours_not_transport(text):
    p = _parse(text)
    if "banao" in text:
        assert p.consequential is True, text
    else:
        assert p.consequential is False, text


# -- 5: vision album / capcut bare / briefing cancel / exact ---

@pytest.mark.parametrize("label", [
    "Play album", "Next album", "Play playlist",
    "Previous reel", "Play movie", "Skip show",
])
def test_vision_generic_media_noun_ungated(label):
    from friday.human.vision_loop import (
        is_consequential_label)
    assert not is_consequential_label(label), label


@pytest.mark.parametrize("label", [
    "Play Yellow album", "Next payment", "Play album 3",
    "Pay for album", "Send album",
])
def test_vision_titled_payment_stay_gated(label):
    from friday.human.vision_loop import (
        is_consequential_label)
    assert is_consequential_label(label), label


@pytest.mark.parametrize("text", [
    "capcut edit kar do",
    "capcut mein edit karo",
    "edit kar do capcut mein",
])
def test_capcut_bare_edit_clarifies(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.needs, text
    assert p.ambiguous, text


@pytest.mark.parametrize("text", [
    "capcut me clip.mp4 trim karo",
    "capcut mein text lagao hello",
])
def test_capcut_concrete_no_bare_clarify(text):
    p = _parse(text)
    assert p.intent == "operator_task", text


@pytest.mark.parametrize("text", [
    "briefing band kar do",
    "briefing cancel karo",
    "ब्रीफिंग बंद कर दो",
    "reminder band kar do",
    "alarm band karo",
])
def test_briefing_cancel_lane(text):
    p = _parse(text)
    assert p.intent == "schedule_cancel", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text,intent", [
    ("briefing do", "briefing"),
    ("aaj ki briefing do", "briefing"),
    ("kal subah briefing do", "schedule_create"),
])
def test_briefing_neighbours_keep_lane(text, intent):
    assert _parse(text).intent == intent, text


@pytest.mark.parametrize("text", [
    "केवळ नाव सांगा",
    "महाराष्ट्राची राजधानी केवळ नाव सांगा",
    "keval nav sang",
    "bas naam batao capital ka",
    "नाव केवळ सांगा",
])
def test_exact_short_keval_variants(text):
    from friday.conversation.answers import (
        wants_exact_short)
    assert wants_exact_short(text), text


@pytest.mark.parametrize("text", [
    "नाव सांगा आणि माहिती द्या",
    "capital ka naam batao detail mein",
])
def test_exact_short_neighbours(text):
    from friday.conversation.answers import (
        wants_exact_short)
    assert not wants_exact_short(text), text
