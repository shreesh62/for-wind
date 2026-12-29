"""Stream A language/script quality regressions.

Corpus-driven: detection (83), answer routing for all 53 eval
cases, quality gate, transliteration salvage, engine retry,
Indic model routing, adapter temperature, spoken separation.
Fake transports/models only; no keys, no network. Live numbers
are in the research report, not asserted here.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from language_corpus import ANSWER_CASES, DETECTION_CASES  # noqa: E402

from friday.conversation.answers import (  # noqa: E402
    answer_language_for, build_answer_messages,
    check_answer_quality, clean_display_text,
    correction_instruction, is_identity_claim,
    is_personal_question, transliterate_devanagari_to_roman)
from friday.conversation.parser import (  # noqa: E402
    detect_language, explicit_language_request, parse)


def test_corpus_shape_exact_no_duplicates():
    assert len(DETECTION_CASES) == 83
    assert len(ANSWER_CASES) == 53
    assert len({t for t, _ in DETECTION_CASES}) == 83
    assert len({c["id"] for c in ANSWER_CASES}) == 53
    assert {lang for _, lang in DETECTION_CASES} == {
        "en", "hinglish", "hi-devanagari", "mr-devanagari", "mr-roman"}
    # Joke cases intentionally have no keyword groups (any joke
    # in the right language passes); every other case must.
    assert {c["id"] for c in ANSWER_CASES if not c["groups"]} == {
        "hg-joke", "hi-joke", "mr-joke", "mrr-joke"}
    assert all(all(g for g in c["groups"]) for c in ANSWER_CASES)


@pytest.mark.parametrize("text,expected", DETECTION_CASES)
def test_detection_corpus(text, expected):
    assert detect_language(text) == expected


@pytest.mark.parametrize("case", ANSWER_CASES,
                         ids=[c["id"] for c in ANSWER_CASES])
def test_answer_cases_route_to_answer_lane(case):
    p = parse(case["text"])
    assert p.intent == "answer", (case["id"], p.intent, p.slots)
    assert p.language == case["lang"], (case["id"], p.language)
    if case["cat"] == "followup":
        assert p.slots.get("followup") is True, case["id"]


def test_explicit_request_beats_question_language():
    assert explicit_language_request(
        "english mein batao, aasmaan neela kyun hai") == "en"
    assert explicit_language_request(
        "devanagari madhe sang, aakash nila ka asta") == \
        "mr-devanagari"
    assert explicit_language_request(
        "roman madhe sang, आकाश निळं का असतं") == "mr-roman"
    assert explicit_language_request("why is the sky blue") is None


def test_per_answer_language_is_not_a_setting():
    p = parse("hindi mein jawab do, aakash nila ka asta")
    assert p.intent == "answer"
    p = parse("marathi madhe sang, why is the sky blue")
    assert p.intent == "answer"
    # Standing instructions still set the profile language.
    assert parse("hindi mein baat karo").intent == "settings_set"
    assert parse("marathi madhe bol").intent == "settings_set"
    assert parse("language marathi kar do").intent == \
        "settings_set"


def test_bare_followup_inherits_previous_language():
    prev = ("aakash nila ka asta", "Aakash nila dista.")
    assert answer_language_for("mag?", prev=prev) == "mr-roman"
    assert answer_language_for("aur?", prev=prev) == "hinglish"
    assert answer_language_for("ankhi sang tyabaddal",
                               prev=prev) == "mr-roman"
    prev_en = ("why is the sky blue", "Scattering.")
    assert answer_language_for("more?", prev=prev_en) == "en"


def test_personal_public_boundary_indic():
    # Generic advice with a possessive stays public (free route).
    for text in ("mera phone bahut slow hai, kya karu",
                 "majha phone slow ahe, kay karu",
                 "माझा फोन खूप मंद आहे, काय करू",
                 "मेरा फोन बहुत धीमा है, क्या करूँ",
                 "majhi pariksha javal ahe, abhyas kasa karu"):
        assert is_personal_question(text) is False, text
        assert parse(text).intent == "answer", text
    # Stored-fact questions stay personal.
    for text in ("mera exam kab hai", "majhi pariksha kevha ahe",
                 "माझी परीक्षा केव्हा आहे"):
        assert is_personal_question(text) is True, text


def test_build_answer_messages_structure():
    msgs, sens, lang = build_answer_messages("aakash nila ka asta")
    assert lang == "mr-roman" and sens == "public"
    assert msgs[0]["role"] == "system"
    assert "Roman Marathi" in msgs[0]["content"]
    assert "Uttar fakt Roman Marathi" in msgs[0]["content"]
    assert msgs[-1] == {"role": "user",
                        "content": "aakash nila ka asta"}
    msgs, sens, lang = build_answer_messages(
        "ankhi sang tyabaddal",
        prev=("aakash nila ka asta", "Aakash nila dista."))
    assert [m["role"] for m in msgs] == [
        "system", "user", "assistant", "user"]
    assert lang == "mr-roman"


@pytest.mark.parametrize("answer,lang,problem", [
    ("मी नेमोट्रॉन आहे, एनवीडिया द्वारा प्रशिक्षित आहे.",
     "mr-devanagari", "identity_claim"),
    ("मैं नेमोट्रॉन हूं, एक भाषा मॉडल जिसे NVIDIA के शोधकर्ताओं "
     "द्वारा प्रशिक्षित किया गया है।", "hi-devanagari",
     "identity_claim"),
    ("I cannot understand this language. Please answer in "
     "English so I can help you.", "mr-roman",
     "refusal_language"),
    ("आकाश निळं दिसतं कारण सूर्यप्रकाश हवेत विखुरतो.",
     "mr-roman", "wrong_script"),
    ("Aakash nila dista karan surya prakash havet vikhurto.",
     "mr-devanagari", "wrong_script"),
    ("Suraj ki roshni hawa mein phailti hai aur neela rang "
     "sabse zyada bikharta hai, isliye aasmaan neela dikhta "
     "hai aur yeh bahut accha lagta hai.", "mr-roman",
     "wrong_language"),
    ("", "en", "empty"),
    ("**Answer:** the sky is blue.\n- scattering\n- blue light",
     "en", "markdown"),
])
def test_quality_gate_catches_measured_failures(answer, lang,
                                                problem):
    assert problem in check_answer_quality(answer, lang)


@pytest.mark.parametrize("answer,lang", [
    ("Suryacha prakash havet vikhurto ani nila rang sarvat "
     "jast vikhurto, mhanun aakash nila dista.", "mr-roman"),
    ("Suraj ki roshni hawa mein phailti hai, isliye aasmaan "
     "neela dikhta hai.", "hinglish"),
    ("आकाश निळं दिसतं कारण निळा रंग सर्वात जास्त विखुरतो.",
     "mr-devanagari"),
    ("आकाश नीला दिखता है क्योंकि नीला रंग सबसे ज़्यादा "
     "बिखरता है।", "hi-devanagari"),
    ("The sky is blue because air scatters sunlight, and blue "
     "light scatters most.", "en"),
    # Topical mention of a company is not an identity claim.
    ("NVIDIA makes graphics cards used for gaming and AI.",
     "en"),
    ("Mi tumcha personal assistant JARVIS aahes.", "mr-roman"),
])
def test_quality_gate_passes_good_answers(answer, lang):
    assert check_answer_quality(answer, lang) == []


def test_identity_claim_variants():
    assert is_identity_claim("I am Nemotron, trained by NVIDIA") is True
    assert is_identity_claim("मेरा नाम नेमोट्रॉन है") is True
    assert is_identity_claim("JARVIS is your assistant") is False
    assert is_identity_claim(
        "Photosynthesis happens in leaves.") is False


def test_transliteration_salvage_readable():
    roman = transliterate_devanagari_to_roman(
        "आकाश निळं दिसतं कारण सूर्यप्रकाश हवेत विखुरतो.")
    assert roman == ("aakaash nilan distan kaaran "
                     "sooryaprakaash havet vikhurto.")
    assert check_answer_quality(roman, "mr-roman") == []


def test_correction_instruction_names_failure_and_language():
    text = correction_instruction(["wrong_script"], "mr-roman")
    assert text.startswith("That answer was not usable: you used "
                           "the wrong script.")
    assert "only in Marathi in Roman script" in text
    assert "Uttar fakt Roman Marathi madhe de." in text
    assert "Devanagari ajibaat vapru nako." in text


def test_clean_display_text_strips_markdown_only_when_short():
    assert clean_display_text("**Sky** is blue.\n- reason") == \
        "Sky is blue.\nreason"
    assert "**Sky**" in clean_display_text(
        "**Sky** is blue.", detail=True)


def _engine(tmp_path, answers):
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    calls = []

    def model_answer(text, *, prev=None, correction="",
                     previous_answer=""):
        calls.append((text, prev, correction))
        return answers[min(len(calls) - 1, len(answers) - 1)]

    panel.conversation.model_answer = model_answer
    return panel.conversation, calls


def test_engine_retries_identity_claim_once(tmp_path):
    engine, calls = _engine(tmp_path, [
        "मी नेमोट्रॉन आहे, एनवीडिया द्वारा प्रशिक्षित आहे.",
        "आकाश निळं दिसतं कारण निळा रंग सर्वात जास्त विखुरतो."])
    out = engine.handle("आकाश निळं का असतं", session="s1")
    assert "विखुरतो" in out["answer"]
    assert len(calls) == 2
    assert calls[0][2] == ""
    assert calls[1][2].startswith(
        "That answer was not usable: you introduced yourself "
        "as another model instead of answering")


def test_engine_transliterates_wrong_script_without_retry(tmp_path):
    engine, calls = _engine(tmp_path, [
        "आकाश निळं दिसतं कारण सूर्यप्रकाश हवेत विखुरतो "
        "आणि निळा रंग सर्वात जास्त विखुरतो."])
    out = engine.handle("aakash nila ka asta", session="s2")
    assert "vikhurto" in out["answer"]
    assert len(calls) == 1


def test_engine_double_identity_is_honest_no_answer(tmp_path):
    engine, calls = _engine(tmp_path, [
        "I am Nemotron, trained by NVIDIA.",
        "I am Nemotron, trained by NVIDIA."])
    out = engine.handle("why is the sky blue", session="s3")
    assert "Nemotron" not in out["answer"]
    assert len(calls) == 2


def test_indic_answer_routing_prefers_super_vl(tmp_path):
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile)
    from friday.router import RouterService, TransportResponse
    from friday.router.providers import Role, Sensitivity
    from friday.router.routing import RouteRequest

    def fake(method, url, headers, payload, timeout):
        return TransportResponse(200, {}, {"data": []})

    profile = Profile(user_name="Test")
    svc = RouterService(
        profile, CredentialBroker(profile, InMemoryBackend()),
        tmp_path, transport=fake)
    svc.vault.store_key("nvidia", "nvapi-Ab3dEf6hIjKlMnOpQrStUvWx")
    svc.vault.store_key("openrouter", "sk-or-" + "Ab3dEf6hIjKlMnOpQrStUvWx")
    for lang in ("hinglish", "mr-roman", "mr-devanagari",
                 "hi-devanagari"):
        d = svc.router.route(RouteRequest(
            role=Role.ANSWER, sensitivity=Sensitivity.PUBLIC,
            language=lang))
        assert "super-vl" in d.primary.model, (lang, d.primary)
        assert any(k in d.fallback.model for k in
                   ("super-vl", "qwen", "gemma")), (lang, d.fallback)
    d = svc.router.route(RouteRequest(
        role=Role.ANSWER, sensitivity=Sensitivity.PUBLIC,
        language="en"))
    assert "lightning" in d.primary.model
    # Personal Indic never routes to NVIDIA (hard block).
    d = svc.router.route(RouteRequest(
        role=Role.ANSWER, sensitivity=Sensitivity.PERSONAL,
        language="mr-roman"))
    assert d.primary is None or d.primary.provider != "nvidia"
    if d.primary is not None:
        assert "nvidia" not in d.primary.model.lower()


def test_answer_role_samples_cool():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import ProviderRegistry, Role
    spec = ProviderRegistry().get("nvidia")
    adapter = OpenAIAdapter(spec, spec.base_url,
                            transport=lambda *a: None)
    payload = adapter.build_chat_payload(
        "nvidia/nemotron-3.5-super-vl-120b-a12b",
        [{"role": "user", "content": "aakash nila ka asta"}],
        role=Role.ANSWER)
    assert payload["temperature"] == 0.2
    payload = adapter.build_chat_payload(
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        [{"role": "user", "content": "plan this"}],
        role=Role.PLANNER)
    assert "temperature" not in payload


def test_spoken_form_separation_indic():
    from friday.voice.interfaces import verbalize_for_speech
    spoken = verbalize_for_speech(
        "**आकाश** निळं दिसतं — 50% जास्त विखुरतो, किंमत ₹500.")
    assert spoken == ("आकाश निळं दिसतं 50 percent जास्त "
                      "विखुरतो, किंमत rupees 500.")
    spoken = verbalize_for_speech(
        "Bank sakali 9:30 te 3:30 paryant ughade.")
    assert spoken == "Bank sakali 9 30 te 3 30 paryant ughade."
