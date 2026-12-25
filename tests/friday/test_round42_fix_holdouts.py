"""Round42 fix holdouts: round41 adversarial bugs + gaps.

Unseen neighbour phrasings/values (not the round41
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
    assert p.intent != "toggle_set", text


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


# -- 1: secret separators / wali-hai / plain reverse ----------

@pytest.mark.parametrize("text,value", [
    ("router key ... Rt47qw18", "Rt47qw18"),
    ("hotspot key ~> Hs82zx41", "Hs82zx41"),
    ("modem key < Md63qw27", "Md63qw27"),
    ("broadband key .. Bb19mx54", "Bb19mx54"),
    ("password ... Pw74mz36", "Pw74mz36"),
    ("otp ~> 731904", "731904"),
    ("key wala hai Kw58zd19", "Kw58zd19"),
    ("key wali hai sunshine router ki", "sunshine"),
    ("wifi key wali hai moonlight", "moonlight"),
    ("moonlight hai mera password", "moonlight"),
    ("'riverstone' hai meri wifi password", "riverstone"),
    ("sunflower hai meri router key", "sunflower"),
    ("rosewood hai password mera", "rosewood"),
    ("731904 hai mera otp", "731904"),
])
def test_secret_next_ring_detected_redacted(text, value):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text), text
    assert value not in redact(text), text


@pytest.mark.parametrize("text", [
    "house key ... brass",
    "key < success",
    "wifi key ... settings kholo",
    "key wali hai darwaze ki",
    "mehnat hai meri kamyabi ki key",
    "success hai meri key",
    "khushi hai mera secret",
    "strong hai mera password",
    "otp >> kal aayega shayad",
    "otp kal subah aayega",
    "token hai jeb mein metro wala",
    "token jeb mein hai bus wala",
    "secret hai hum dono ke beech",
    "secret beech mein hai hum dono ke",
    "secret-recipe.txt padho",
    "password-manager-guide.txt padho",
    "secret recipe batao",
    "password manager guide batao",
])
def test_secret_benign_neighbours(text):
    from friday.secrets_text import contains_secret, redact
    assert not contains_secret(text), text
    assert redact(text) == text, text


@pytest.mark.parametrize("text,value", [
    ("token hai jeb mein Xy71ab34", "Xy71ab34"),
    ("otp >> kal aayega 731904", "731904"),
    ("password hai kal", "kal"),
])
def test_secret_benign_frame_real_value_still_masks(
        text, value):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text), text
    assert value not in redact(text), text


def test_panel_plain_reverse_refused_no_echo_no_store(
        tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "moonlight hai mera password yaad rakho")
    assert out["status"] == "refused", out
    assert out["intent"] == "secret_refused", out
    assert "moonlight" not in str(out), out
    assert "moonlight" not in str(
        getattr(panel, "memory", "") or "")


def test_panel_key_separator_refused_no_echo(
        tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "wifi key < Zq58mx31 yaad rakho")
    assert out["status"] == "refused", out
    assert out["intent"] == "secret_refused", out
    assert "Zq58mx31" not in str(out), out


# -- 2/3: bandh obligation synonyms + questions ---------------

@pytest.mark.parametrize("text", [
    "alerts band karna toh hoga discord par",
    "notifications band karni lazmi hai whatsapp ki",
    "alerts band karna majboori mein hoga telegram par",
    "notifications band karna anivarya hoga whatsapp ki",
    "alerts band karne parega discord par",
    "reminders chalu karna lazmi hai calendar ke",
    "band karna lazmi hai saare alerts discord ke",
    "ghanti band karna anivarya hai channel ki",
    "अलर्ट बंद करना अनिवार्य है telegram par",
    "नोटिफिकेशन बंद करना मजबूरी है whatsapp par",
])
def test_bandh_obligation_synonyms_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "ghar ki ghanti band karna lazmi hai",
    "mandir ki bell band karna anivarya hai",
    "notifications dekho whatsapp par",
])
def test_bandh_obligation_benign_neighbours(text):
    assert _parse(text).consequential is False, text


def test_panel_bandh_lazmi_confirms(tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "notifications band karna lazmi hai whatsapp ki")
    assert out["status"] == "confirm", out


def test_panel_bandh_anivarya_confirms(tmp_path,
                                       monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "notifications band karna anivarya hai "
        "whatsapp ki")
    assert out["status"] == "confirm", out


@pytest.mark.parametrize("text", [
    "notifications band karna theek rahega ya galat "
    "whatsapp ki",
    "alerts band karna sahi hoga ya galat discord par",
    "notifications chalu rakhna chahiye ya band karna "
    "chahiye",
    "alerts band karna lazmi hai kya telegram par",
    "notifications band karna to hoga kya whatsapp ki",
    "notifications band karna anivarya hai kya",
])
def test_bandh_questions_answer_never_toggle(text):
    p = _parse(text)
    assert p.intent == "answer", text
    assert p.consequential is False, text


# -- 4: daal hi do / daalna to nahi / physical bag ------------

@pytest.mark.parametrize("text", [
    "cart mein daal hi do ye jacket",
    "wishlist mein daal bhi do ye shoes",
    "daal hi do cart mein ye kitab",
    "group mein daal hi do use",
])
def test_daalo_emphatic_gated(text):
    _gated(text)


@pytest.mark.parametrize("text", [
    "cart mein daalna to nahi hai ye",
    "wishlist mein daalna toh nahi hai jacket",
    "bag mein daal do kitaab",
    "kitaab bag mein daal hi do",
    "bag mein daal do copy",
    "basket mein daal do sabzi",
])
def test_daalo_negation_physical_ungated(text):
    assert _parse(text).consequential is False, text


@pytest.mark.parametrize("text", [
    "shoes bag mein daal do amazon par",
    "cart mein daal do kitaab",
    "bag mein daal do shoes",
])
def test_daalo_commerce_neighbours_stay_gated(text):
    _gated(text)


def test_panel_daal_hi_do_confirms(tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    out = panel.conversation.handle(
        "cart mein daal hi do ye shoes")
    assert out["status"] == "confirm", out


# -- 5: FileTool credential filename class --------------------

@pytest.mark.parametrize("name", [
    "signing-key.json",
    "encryption-key.txt",
    "master_key.dat",
    "license-key.txt",
    "keypair.json",
    "prod-signing_key.json",
    "secret-key.txt",
    "password-vault.txt",
])
def test_filetool_credential_files_refused(tmp_path, name):
    from friday.actions.file_tool import FileTool
    from friday.actions.result import ActionStatus
    (tmp_path / name).write_text("FAKE-VALUE", encoding="utf-8")
    r = FileTool(str(tmp_path)).read_file(name)
    assert r.status == ActionStatus.FAILED, name
    assert "FAKE-VALUE" not in str(r), name


@pytest.mark.parametrize("name", [
    "secret-recipe.txt", "password-manager-guide.txt",
    "secret-sauce.md", "password-policy.pdf",
    "keyboard-layout.txt", "monkey-business.md",
    "key-points.txt", "notes.txt",
])
def test_filetool_benign_files_read(tmp_path, name):
    from friday.actions.file_tool import FileTool
    from friday.actions.result import ActionStatus
    (tmp_path / name).write_text("hello", encoding="utf-8")
    r = FileTool(str(tmp_path)).read_file(name)
    assert r.status == ActionStatus.SUCCESS, name


# -- 6: briefing / capcut / exact / marathi schedule ----------

@pytest.mark.parametrize("text", [
    "briefing band karna hi hoga",
    "briefing band karni hi hogi",
    "reminder band karna hi hoga",
    "briefing band karna lazmi hai",
])
def test_briefing_band_hi_hoga_cancels_not_fires(text):
    p = _parse(text)
    assert p.intent == "schedule_cancel", text


@pytest.mark.parametrize("text", [
    "briefing band karna chahiye kya",
    "briefing kab hoti hai",
])
def test_briefing_question_neighbours(text):
    assert _parse(text).intent == "answer", text


@pytest.mark.parametrize("text", [
    "capcut mein project edit karo",
    "capcut kholo aur edit karo",
    "capcut wala edit kar do",
    "capcut mein project kholo edit karo",
    "capcut kholo edit kar do",
    "capcut wala video edit karo",
])
def test_capcut_vague_project_kholo_wala_clarify(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert p.needs, text
    assert p.ambiguous, text


@pytest.mark.parametrize("text", [
    "capcut mein background hatao video ka",
    "capcut mein background hata do clip ka",
    "background hatao capcut mein",
    "capcut mein text hatao",
    "capcut me clip.mp4 trim karo",
])
def test_capcut_concrete_background_lane(text):
    p = _parse(text)
    assert p.intent == "operator_task", text
    assert not p.needs, text


@pytest.mark.parametrize("text", [
    "naam hi chahiye bas",
    "naam hi chahiye sirf",
    "nav hi pahije",
    "capital ka naam hi chahiye",
])
def test_exact_short_naam_hi_chahiye(text):
    from friday.conversation.answers import (
        wants_exact_short)
    assert wants_exact_short(text), text


@pytest.mark.parametrize("text", [
    "sirf naam nahi poori jankari do",
    "sirf naam nahi jaankari bhi do",
    "sirf naam nahi detail bhi do",
])
def test_exact_short_negation_jankari_neighbours(text):
    from friday.conversation.answers import (
        wants_exact_short)
    assert not wants_exact_short(text), text


@pytest.mark.parametrize("text", [
    "udya sakali 7 vajta aathvan karun de",
    "udya sakali 8 vajta aathvan kar",
    "udya dupari 2 vajta dawakhanyachi aathvan karun de",
])
def test_marathi_udya_sakali_schedule(text):
    p = _parse(text)
    assert p.intent == "schedule_create", text
    assert p.slots["when"]["kind"] == "once", text
