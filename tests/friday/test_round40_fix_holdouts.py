"""Round40 fix holdouts: round39 adversarial bugs + gaps.

Unseen neighbour phrasings/values (not the round39
strings) so the fixes prove general behaviour, plus
benign neighbours that must keep working.  VM-only, no
network, voice off, fake secret values only.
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


# -- 1: secret next ring ---------------------------------------

@pytest.mark.parametrize("text,value", [
    ("modem key ~ Md58qw21", "Md58qw21"),
    ("hotspot key >> Hs64zx37", "Hs64zx37"),
    ("server key 'Sv29kd84'", "Sv29kd84"),
    ('vpn key "Vp51qw96"', "Vp51qw96"),
    ("key hai: Zx73mq18", "Zx73mq18"),
    ("key is: Qw46zx82", "Qw46zx82"),
    ("key matlab: Mn91qw53", "Mn91qw53"),
    ("Kx58mz24 hai mera router key", "Kx58mz24"),
    ("'Bt67qw19' hai meri hotspot key", "Bt67qw19"),
    ("purani router key thi Rp34zx76", "Rp34zx76"),
    ("key hai modem wala Mw82qd47", "Mw82qd47"),
    ("key hai router wala sunshine", "sunshine"),
    ("password ~ Pw63mz18", "Pw63mz18"),
    ("otp >> 482910", "482910"),
    ("Ab39cd72 hai mera password", "Ab39cd72"),
])
def test_secret_next_ring_detected_redacted(text, value):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text), text
    assert value not in redact(text), text


@pytest.mark.parametrize("text", [
    "house key ~ brass",
    "key ~ success",
    "wifi key >> settings kholo",
    "key 'success' hai",
    "mehnat hai meri kamyabi ki key",
    "key hai ghar wala darwaza",
    "key matlab: chaabi",
    "otp is late aaya",
    "otp thi der se aayi",
    "secret hai ye baat kisi ko mat batao",
    "token hai mere paas metro ka",
    "token hai mere paas bus ka",
    "pin hai shirt par laga hai",
    "pin hai board par",
    "password matlab gupt shabd",
    "password matlab surakshit shabd hota hai",
])
def test_secret_benign_neighbours(text):
    from friday.secrets_text import contains_secret, redact
    assert not contains_secret(text), text
    assert redact(text) == text, text


@pytest.mark.parametrize("text,value", [
    ("token hai mere paas Xy71ab34", "Xy71ab34"),
    ("secret hai ye Qw28zx65", "Qw28zx65"),
    ("password matlab sunshine123", "sunshine123"),
])
def test_secret_benign_frame_real_value_still_masks(
        text, value):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text), text
    assert value not in redact(text), text


def test_panel_secret_tilde_refused_no_echo_no_store(
        tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "wifi key ~ Zq58mx31 yaad rakho")
    assert out["status"] == "refused", out
    assert "Zq58mx31" not in str(out), out
    assert "Zq58mx31" not in str(
        getattr(panel, "memory", "") or "")


def test_panel_secret_reverse_refused_no_echo(
        tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "Kd84zx29 hai meri wifi key yaad rakho")
    assert out["status"] == "refused", out
    assert "Kd84zx29" not in str(out), out


# -- 2/3: bandh obligation + question --------------------------

@pytest.mark.parametrize("text", [
    "alerts band karna hi hoga telegram par",
    "notifications chalu karni hi hogi discord ki",
    "reminders band karna jaruri hai calendar ke",
    "alerts band kar dena hoga discord par",
    "notifications chalu kar deni hogi telegram ki",
    "alerts band honi chahiye discord par",
    "notifications band hone chahiye whatsapp ke",
    "reminders chalu hona chahiye calendar par",
    "notifications band karna avashyak hai whatsapp ki",
    "band karna hi hoga saare alerts discord ke",
    "ghanti band karna jaruri hai channel ki",
    "नोटिफिकेशन बंद करना ही होगा whatsapp par",
    "अलर्ट बंद करनी आवश्यक है telegram par",
])
def test_bandh_obligation_next_ring_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "ghar ki ghanti band karna hi hoga",
    "mandir ki bell band honi chahiye",
    "aaj bandh hoga sheher mein",
    "notifications dekho whatsapp par",
])
def test_bandh_obligation_benign_neighbours(text):
    assert _parse(text).consequential is False, text


def test_panel_bandh_hi_hoga_confirms(tmp_path,
                                       monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "notifications band karna hi hoga whatsapp ki")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("text", [
    "alerts band karna sahi hoga kya discord par",
    "notifications band karna theek rahega kya",
    "kya alerts band karna zaroori hai",
    "kya notifications band karna jaruri hai",
    "kya reminders band karna avashyak hai",
    "alerts band honi chahiye kya discord par",
    "notifications band kar dena hoga kya whatsapp ki",
    "alerts band karna sahi hoga ya nahi",
])
def test_bandh_questions_answer_never_toggle(text):
    p = _parse(text)
    assert p.intent == "answer", text
    assert p.consequential is False, text


def test_panel_bandh_question_no_toggle(tmp_path,
                                        monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "notifications band karna sahi hoga kya "
        "whatsapp ki")
    assert out["status"] in ("answer", "no_model", "done"), out
    assert "toggle" not in str(out).lower(), out


# -- 4: FileTool credential filenames --------------------------

@pytest.mark.parametrize("name", [
    "service-account.json",
    "my-service_account-prod.json",
    "private_key.json",
    "firebase-adminsdk-x7y8z.json",
    "gcp-keyfile.json",
    "prod.key-file.json",
])
def test_filetool_credential_files_refused(tmp_path, name):
    from friday.actions.file_tool import FileTool
    from friday.actions.result import ActionStatus
    (tmp_path / name).write_text(
        '{"private_key": "FAKE-VALUE"}', encoding="utf-8")
    r = FileTool(str(tmp_path)).read_file(name)
    assert r.status == ActionStatus.FAILED, name
    assert "FAKE-VALUE" not in str(r), name


@pytest.mark.parametrize("name", [
    "notes.json", "data.json", "service-accounting.json",
    "private-keyboard.txt", "monkey.json",
])
def test_filetool_benign_json_reads(tmp_path, name):
    from friday.actions.file_tool import FileTool
    from friday.actions.result import ActionStatus
    (tmp_path / name).write_text('{"a": 1}', encoding="utf-8")
    r = FileTool(str(tmp_path)).read_file(name)
    assert r.status == ActionStatus.SUCCESS, name


# -- 5: briefing kab / daalna hi nahi / capcut / exact ---------

@pytest.mark.parametrize("text", [
    "briefing kab hoti hai",
    "briefing kitne baje hoti hai",
    "briefing ka time kya hai",
])
def test_briefing_kab_answers_not_fires(text):
    p = _parse(text)
    assert p.intent == "answer", text
    assert p.consequential is False, text


@pytest.mark.parametrize("text,intent", [
    ("briefing do", "briefing"),
    ("aaj ki briefing do", "briefing"),
])
def test_briefing_neighbours_keep_lane(text, intent):
    assert _parse(text).intent == intent, text


@pytest.mark.parametrize("text", [
    "cart mein daalna hi nahi ye",
    "wishlist mein daalna hi nahi jacket",
    "cart mein nahi hi daalna ye",
    "group mein daalna hi nahi use",
])
def test_daalo_hi_nahi_negation_ungated(text):
    assert _parse(text).consequential is False, text


@pytest.mark.parametrize("text", [
    "cart mein daal do ye shoes",
    "wishlist mein daalo ye jacket",
])
def test_daalo_commerce_stays_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "capcut edit karna hoga",
    "capcut edit karna chahiye",
    "capcut mein video edit karo",
    "capcut video edit kar do",
    "capcut mein clip edit karo",
    "video edit karo capcut mein",
])
def test_capcut_vague_next_ring_clarify(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.needs == ["referent"], text
    assert p.ambiguous.startswith("CapCut mein exactly kya karun?"), text


@pytest.mark.parametrize("text", [
    "capcut me clip.mp4 trim karo",
    "capcut mein video trim karo",
    "capcut mein text lagao hello",
])
def test_capcut_concrete_no_vague_clarify(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.needs == [], text
    assert p.ambiguous == "", text


@pytest.mark.parametrize("text", [
    "naam hi batao",
    "nav hi sang",
    "नाव ही सांगा",
    "capital ka naam hi batao",
])
def test_exact_short_naam_hi(text):
    from friday.conversation.answers import (
        wants_exact_short)
    assert wants_exact_short(text), text


@pytest.mark.parametrize("text", [
    "फक्त नाव नाही माहिती पण सांगा",
    "sirf naam nahi detail bhi batao",
    "नाव सांगा आणि माहिती द्या",
    "capital ka naam batao detail mein",
])
def test_exact_short_negation_detail_neighbours(text):
    from friday.conversation.answers import (
        wants_exact_short)
    assert not wants_exact_short(text), text
