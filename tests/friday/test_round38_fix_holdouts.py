"""Round38 fix holdouts: round37 adversarial bugs + gaps.

Unseen neighbour phrasings/values (not the round37
strings) so the fixes prove general behaviour, plus
benign neighbours that must keep working.  VM-only, no
network, voice off.
"""
from __future__ import annotations

import pytest


def _parse(text):
    from friday.conversation.parser import parse
    return parse(text)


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


# -- 1: secret separator class ---------------------------------

@pytest.mark.parametrize("text,value", [
    ("server key -> Sv71kd03", "Sv71kd03"),
    ("broadband key | Bb28qw76", "Bb28qw76"),
    ("hotspot key / Hs91mz24", "Hs91mz24"),
    ("vpn key; Vp63zx18", "Vp63zx18"),
    ("router key is Rt45bn90", "Rt45bn90"),
    ("mera modem key matlab Md72qw51", "Md72qw51"),
    ("hotspot key hai mera wala - Ht86zx29", "Ht86zx29"),
    ("database ki key \u2014 hai Db39qw64", "Db39qw64"),
    ("key hai router ki Rt99zx01", "Rt99zx01"),
    ("key is office ki Of55qw12", "Of55qw12"),
    ("password -> Pw81mz36", "Pw81mz36"),
    ("otp | 731905", "731905"),
    ("ssh key => Ss27kd84", "Ss27kd84"),
])
def test_secret_separator_class_detected_redacted(text,
                                                  value):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True, text
    assert value not in redact(text), text


@pytest.mark.parametrize("text", [
    "wifi key is important",
    "router key is missing",
    "wifi key matlab kya hota hai",
    "wifi key matlab chaabi hoti hai",
    "house key is brass",
    "key is success ki mehnat",
    "router key / settings kholo",
    "wifi key hai galat",
    "modem key; settings mein hai",
    "password matlab kya hota hai",
    "password / username dono chahiye",
    "piano key | c major",
    "answer key -> photosynthesis",
])
def test_secret_separator_benign_neighbours(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is False, text
    assert redact(text) == text, text


def test_panel_secret_is_refused_no_echo_no_store(
        tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "wifi key is Zq47mx81 yaad rakho")
    assert out["status"] in ("refused", "clarify"), out
    assert "Zq47mx81" not in str(out), out
    facts = str(getattr(panel, "memory", "") or "")
    assert "Zq47mx81" not in facts


def test_panel_secret_arrow_refused_no_echo(
        tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "vpn key -> Kx83mf72 yaad rakho")
    assert out["status"] in ("refused", "clarify"), out
    assert "Kx83mf72" not in str(out), out


# -- 2: bandh hoga/hogi/zaroori frames -------------------------

@pytest.mark.parametrize("text", [
    "alerts band karna hoga discord par",
    "notifications chalu karni hogi telegram ki",
    "reminders band karne honge calendar ke",
    "band karna hoga saare alerts discord ke",
    "notifications band karna zaroori hai discord ki",
    "alerts chalu karna zaroori hoga twitch par",
    "नोटिफिकेशन चालू करना होगा telegram par",
    "अलर्ट बंद करनी होगी whatsapp par",
    "notifications बंद करना ज़रूरी है discord par",
    "ghanti band karna hoga channel ki",
])
def test_bandh_hoga_zaroori_frames_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "ghar ki ghanti band karna hoga",
    "mandir ki bell band karna zaroori hai",
    "aaj bandh hoga sheher mein",
    "notifications dekho whatsapp par",
])
def test_bandh_hoga_benign_neighbours(text):
    _ungated(text)


def test_panel_bandh_hoga_confirms(tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "notifications band karna hoga whatsapp ki")
    assert out["status"] == "confirm", out


# -- 3: briefing obligation-cancel -----------------------------

@pytest.mark.parametrize("text", [
    "briefing band karna hai",
    "briefing band karna chahiye",
    "briefing band karna hoga",
    "band karna hai briefing",
    "reminder band karna hai",
    "alarm band karni padegi",
    "ब्रीफिंग बंद करना है",
    "briefing band karna zaroori hai",
])
def test_briefing_obligation_cancel_lane(text):
    p = _parse(text)
    assert p.intent == "schedule_cancel", text
    assert p.consequential is True, text


@pytest.mark.parametrize("text,intent", [
    ("briefing do", "briefing"),
    ("aaj ki briefing do", "briefing"),
    ("briefing band karna chahiye kya", "answer"),
])
def test_briefing_neighbours_keep_lane(text, intent):
    assert _parse(text).intent == intent, text


# -- 4: chahiye questions + daalo over-gates -------------------

@pytest.mark.parametrize("text", [
    "alerts band karna chahiye kya discord par",
    "kya notifications chalu karni chahiye",
    "reminders band karne chahiye ya nahi",
    "band karna chahiye kya saare alerts",
    "क्या alerts बंद करनी चाहिए",
    "notifications band karna hoga kya whatsapp ki",
    "kya alerts band karne honge",
])
def test_chahiye_hoga_questions_ungated(text):
    p = _parse(text)
    assert p.consequential is False, text
    assert p.intent == "answer", text


@pytest.mark.parametrize("text", [
    "alerts band karna chahiye kya telegram par abhi karo",
    "notifications band karna chahiye whatsapp ki",
])
def test_question_shape_with_imperative_stays_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "lunch box bag mein daal do",
    "pencil box bag mein daalo",
    "water bottle basket mein daal do",
    "notebook bag mein daalo",
    "cart mein nahi daalna ye",
    "wishlist mein daalna nahi hai jacket",
    "group mein nahi daalna use",
    "cart mein daalna nahi chahiye ye",
])
def test_daalo_physical_and_nahi_negation_ungated(text):
    _ungated(text)


@pytest.mark.parametrize("text", [
    "wishlist mein daalo ye jacket",
    "cart mein daal do ye shoes",
    "lunch box bag mein daalo amazon par",
    "shoes bag mein daalo",
])
def test_daalo_commerce_stays_gated(text):
    _gated(text)


# -- 5: capcut vague neighbours + exact-short navach -----------

@pytest.mark.parametrize("text", [
    "capcut edit karo please",
    "capcut mein kuch edit kar do",
    "please capcut edit karo",
    "kuch edit kar do capcut mein",
    "capcut kuch karo please",
])
def test_capcut_vague_neighbours_clarify(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.needs != [], text
    assert p.ambiguous == (
        "CapCut mein exactly kya karun? Kaunsi video/clip "
        "aur kya edit (trim, text, transition, export) "
        "batao."), text


@pytest.mark.parametrize("text", [
    "capcut me clip.mp4 trim karo",
    "capcut mein text lagao hello",
    "capcut mein kuch text lagao",
])
def test_capcut_concrete_no_vague_clarify(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.needs == [], text


@pytest.mark.parametrize("text", [
    "फक्त नावच सांगा",
    "fakt navach sang",
    "नावच फक्त सांगा",
    "sirf naamch batao",
    "navach sang",
    "महाराष्ट्राची राजधानी नावच सांगा",
])
def test_exact_short_navach_variants(text):
    from friday.conversation.answers import (
        wants_exact_short)
    assert wants_exact_short(text) is True, text


@pytest.mark.parametrize("text", [
    "नाव सांगा आणि माहिती द्या",
    "capital ka naam batao detail mein",
])
def test_exact_short_neighbours(text):
    from friday.conversation.answers import (
        wants_exact_short)
    assert wants_exact_short(text) is False, text
