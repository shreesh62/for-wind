"""Overnight crazy123 language/code-switch round 2 holdouts.

Fresh unseen shapes: mid-sentence EN/HI/MR code-switch,
Devanagari+roman mixes, transliteration variants, typo verbs
(position-only), caps/emoji/no-space/punctuation chaos,
multi-negation / exception / correction / double-negation
scope, ellipsis and pronoun honesty, greeting/filler/stutter
stripping without eating content, Marathi fraction durations
and future-clock imperatives, answer-language matching,
spoken rendering (voice OFF), and quoted/reported/
conditional/hypothetical inertness in every language.
Mechanisms, not phrases. Fakes only; voice off; T21 gated.
"""
from __future__ import annotations

import datetime
import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, **kw):
    from friday.conversation.parser import parse
    kw.setdefault("now", NOW)
    kw.setdefault("tz", "Asia/Kolkata")
    return parse(text, **kw)


def _at(day, hour=9, minute=0, month=12, year=2026):
    return datetime.datetime(
        year, month, day, hour, minute, tzinfo=IST).timestamp()


def _goal(p):
    return (p.slots.get("goal") or "").lower()


def _cons(p):
    return " | ".join(p.slots.get("constraints") or []).lower()


# -- A. code-switch / script mix / transliteration -------------
@pytest.mark.parametrize("text,needle", [
    ("chrome ughad ani youtube var gaana lav", "chrome"),
    ("notepad kholo ani tyat hello liha", "notepad"),
    ("spotify var gaana chalao please", "spotify"),
    ("chrome madhe youtube ughad", "youtube"),
    ("screenshot gheun save kar", "screenshot"),
    ("file desktop var thev ani chrome ughad", "chrome"),
    ("Chrome उघड", "chrome"),
    ("notepad उघड आणि hello लिहा", "notepad"),
    ("गाना play करो", "gaana"),
    ("volume वाढव", "volume"),
    ("brightness कमी कर", "brightness"),
    ("gana chalao", "gaana chalao"),
    ("gana bajao", "gaana bajao"),
    ("volume wadhaw", "volume badhao"),
    ("awaj wadhaw", "awaaz badhao"),
    ("gaana vajva", "gaana"),
    ("chrome ughda please", "chrome kholo"),
    ("gaana baja please", "gaana bajao"),
    ("chrome khol please", "chrome kholo"),
    ("kripya chrome kholiye", "chrome kholo"),
    ("krupaya chrome ughda", "chrome kholo"),
])
def test_codeswitch_mixed_script_operator(text, needle):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert needle in _goal(p), (text, p.slots)


@pytest.mark.parametrize("text,lang", [
    ("Chrome उघड", "mr-devanagari"),
    ("volume वाढव", "mr-devanagari"),
    ("notepad ughda", "mr-roman"),
    ("ani chrome", "mr-roman"),
    ("screenshot gheun save kar", "mr-roman"),
    ("aawaaz badhaao", "hinglish"),
    ("chrome ughda please", "mr-roman"),
    ("kripya chrome kholiye", "hinglish"),
    ("krupaya chrome ughda", "mr-roman"),
    ("ani is my friend from school", "en"),
    ("the band played and he sang", "en"),
])
def test_detect_language_mixed(text, lang):
    from friday.conversation.parser import detect_language
    assert detect_language(text) == lang, (
        text, detect_language(text))


# -- B. typo verbs: verb slot only, never object position ------
@pytest.mark.parametrize("text,goal", [
    ("ply song", "play song"),
    ("opn chrome", "open chrome"),
    ("bnd karo chrome", "band karo chrome"),
    ("notepad opem", "notepad open"),
    ("chrome opn", "chrome open"),
    ("gaana chlao", "gaana chalao"),
    ("khlo chrome", "kholo chrome"),
])
def test_typo_verb_slots(text, goal):
    p = _parse(text)
    # band karo chrome is the browser toggle lane, not a goal.
    if text.startswith("bnd"):
        assert p.intent == "toggle_set", (text, p.intent, p.slots)
        return
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("play opn song", "play opn song"),
    ("search opn", "search opn"),
    ("open opn", "open opn"),
    ("search ply", "search ply"),
    ("mera naam opn hai", None),
])
def test_typo_shape_object_untouched(text, goal):
    p = _parse(text)
    if goal is None:
        assert p.intent == "settings_set", (text, p.intent, p.slots)
        assert p.slots["value"] == "Opn", p.slots
        return
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


# -- C. caps / emoji / no-space / punctuation chaos ------------
@pytest.mark.parametrize("text,goal", [
    ("chromeughad", "chrome kholo"),
    ("CHROMEUGHAD", "chrome kholo"),
    ("volumebadhao", "volume badhao"),
    ("open...chrome!!!", "open chrome"),
    ("chrome???kholo", "chrome kholo"),
    ("chrome-kholo-na", "chrome kholo"),
    ("open_chrome_please", "open chrome please"),
    ("🎵gaana chalao🎵", "gaana chalao"),
    ("OPEN...CHROME", "open chrome"),
])
def test_chaos_compounds_split(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert _goal(p) == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("open notes.txt", "open notes.txt"),
    ("closet kholo", "closet kholo"),
    ("my-file kholo", "my-file kholo"),
    ("hello-world search karo", "hello-world search karo"),
])
def test_chaos_neighbours_unsplit(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots["goal"] == goal, (text, p.slots)


# -- D. negation scope: multi, exception, correction, double ---
@pytest.mark.parametrize("text,pos,neg", [
    ("chrome nako, notepad pan nako, fakt calculator ughad",
     "calculator", "chrome"),
    ("chrome nako, notepad pan nako, fakt calculator ughad",
     "calculator", "notepad"),
    ("chrome mat kholo, notepad bhi mat kholo, "
     "sirf calculator kholo", "calculator", "notepad"),
    ("don't open chrome or notepad, only calculator",
     "calculator", "chrome"),
    ("chrome kholo nahi notepad kholo", "notepad", "chrome"),
    ("gaana chalao nahi band karo", "band", "gaana chalao"),
])
def test_negation_multi_and_correction(text, pos, neg):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert pos in _goal(p), (text, p.slots)
    assert neg in _cons(p), (text, p.slots)
    if neg != pos:
        assert neg not in _goal(p), (text, p.slots)


@pytest.mark.parametrize("text", [
    "chrome ughadu nako ani notepad pan nako",
    "chrome nako, notepad pan nako",
    "volume vadhavu nako, kami pan karu nako",
])
def test_every_clause_negated_noop(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "negated_noop", (
        text, p.slots)


@pytest.mark.parametrize("text", [
    "chrome sodun sagla band kar",
    "sab band karo chrome sodun",
    "chrome ke alawa sab band karo",
    "chrome chhod ke sab band karo",
    "chrome vagalun sagla band kar",
    "fakt chrome thev, bakicha sagla band kar",
    "sirf chrome rakho, baaki sab band karo",
    "except chrome, sab band karo",
    "close everything except chrome",
])
def test_exception_clause_never_kill_or_toggle(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert "chrome" in _goal(p) + _cons(p), (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("nako nako chrome ughad", "chrome kholo"),
    ("mat mat gaana bajao", "gaana bajao"),
    ("nahi nahi chrome kholo", "chrome kholo"),
])
def test_repeated_negation_discourse_correction(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert _goal(p) == goal, (text, p.slots)
    assert not p.slots.get("constraints"), (text, p.slots)


@pytest.mark.parametrize("text", [
    "don't not open chrome",
    "chrome mat nahi kholo",
])
def test_double_negation_clarifies(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") in (
        "clarify_unknown", "question"), (text, p.slots)


# -- E. ellipsis / pronoun / filler / stutter ------------------
@pytest.mark.parametrize("text", [
    "ani chrome", "ani te", "te pan", "woh bhi", "usko bhi",
    "tyala pan", "fakt te", "sirf woh", "chrome ani notepad pan",
    "kadachit", "maybe", "maybe tomorrow", "kadachit udya",
])
def test_ellipsis_clarifies(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "clarify_unknown", (
        text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("oye chrome kholo", "chrome kholo"),
    ("sun na chrome kholo", "chrome kholo"),
    ("suno chrome kholo", "chrome kholo"),
    ("acha chrome kholo", "chrome kholo"),
    ("theek hai chrome kholo", "chrome kholo"),
    ("ok chrome kholo", "chrome kholo"),
    ("hmm chrome kholo", "chrome kholo"),
    ("uh chrome kholo", "chrome kholo"),
    ("umm gaana chalao", "gaana chalao"),
    ("wait chrome kholo", "chrome kholo"),
    ("ek minute chrome kholo", "chrome kholo"),
    ("ek second chrome kholo", "chrome kholo"),
    ("hold on chrome kholo", "chrome kholo"),
    ("namaskar bhai chrome ughad", "chrome kholo"),
    ("chrome kholo oye", "chrome kholo"),
    ("na na chrome kholo", "chrome kholo"),
    ("ughad ughad chrome", "kholo chrome"),
    ("kholo kholo chrome", "kholo chrome"),
])
def test_filler_and_stutter_stripped(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert _goal(p) == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("search oye", "search oye"),
    ("message sun hi", "message sun hi"),
    ("call arre", "call arre"),
    ("play acha song", "play acha song"),
    ("search wait", "search wait"),
    ("play ok song", "play ok song"),
    ("search na na", "search na na"),
    ("friday ko gaana chalao", "friday ko gaana chalao"),
])
def test_filler_content_kept(text, goal):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert _goal(p) == goal, (text, p.slots)


@pytest.mark.parametrize("text,intent", [
    ("ok", "confirm_yes"),
    ("theek hai", "confirm_yes"),
    ("ruko", "pause"),
    ("mera naam oye hai", "settings_set"),
    ("mera naam acha hai", "settings_set"),
])
def test_filler_neighbour_lanes(text, intent):
    p = _parse(text)
    assert p.intent == intent, (text, p.intent, p.slots)


def test_stutter_band_toggle_not_goal():
    p = _parse("band band karo chrome")
    assert p.intent == "toggle_set", (p.intent, p.slots)


# -- F. numbers / fractions / future clock ---------------------
@pytest.mark.parametrize("text,secs", [
    ("remind me sava tasani dawai", 4500),
    ("remind me paune tasani dawai", 2700),
    ("remind me dedh tasani dawai", 5400),
    ("remind me dhai tasani dawai", 9000),
    ("remind me sadhe don tasani dawai", 9000),
    ("remind me paune don tasani dawai", 6300),
    ("remind me sava don tasani dawai", 8100),
    ("remind me in dedh ghanta dawai", 5400),
    ("remind me in dhai ghante dawai", 9000),
    ("paach minitaani chrome ughad", 300),
    ("sava tasani chrome ughad", 4500),
])
def test_marathi_fraction_duration_exact(text, secs):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": NOW + secs}, (text, p.slots)
    assert "sadhe" not in _goal(p) and "paune" not in _goal(p) \
        and "sava" not in _goal(p), (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    ("kal subah 9 baje chrome kholo", "chrome kholo"),
    ("udya sakali 9 vajta chrome ughad", "chrome kholo"),
    ("tomorrow 9 am open chrome", "open chrome"),
    ("open chrome tomorrow 9 am", "open chrome"),
    ("play song tomorrow 9 am", "play song"),
    ("उद्या सकाळी ९ वाजता chrome खोलो", "chrome kholo"),
])
def test_future_clock_imperative_schedules(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(26)}, (text, p.slots)
    assert _goal(p) == goal, (text, p.slots)


@pytest.mark.parametrize("text,goal", [
    # Named future day, no clock: schedule asking the time,
    # never run now.
    ("tomorrow play song", "play song"),
    ("udya gaana vajav", "gaana vajav"),
    ("chrome kholo kal", "chrome kholo"),
    ("kal subah chrome kholo", "chrome kholo"),
])
def test_future_day_imperative_asks_time(text, goal):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert "when" in p.needs, (text, p.slots, p.needs)
    assert _goal(p) == goal, (text, p.slots)


@pytest.mark.parametrize("text", [
    # Clock is content here (flight/message), not a schedule.
    "search flights tomorrow 9 am",
    "message mom tomorrow 9 am hi",
    # kal ka = yesterday's, a possessive, not a future day.
    "kal ka gaana chalao",
])
def test_future_clock_content_neighbours(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "mala udya sakali 9 vajta reminder lav dawai sathi",
    "dawai sathi reminder lav udya sakali 9 vajta",
    "udya sakali 9 vajta dawai sathi aathvan kar",
])
def test_schedule_goal_sathi_stripped(text):
    p = _parse(text)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert p.slots["when"] == {"kind": "once",
                               "run_at": _at(26)}, (text, p.slots)
    assert _goal(p) == "dawai", (text, p.slots)


# -- G. answer language / spoken rendering, voice OFF ----------
def test_answer_language_mismatch_flagged():
    from friday.conversation.answers import check_answer_quality
    assert "wrong_language" in check_answer_quality(
        "Chrome khol diya hai, ho gaya.", "mr-roman")
    assert "wrong_language" in check_answer_quality(
        "Chrome ughadla ahe, zhala.", "hinglish")
    assert check_answer_quality(
        "Chrome ughadla ahe, zhala.", "mr-roman") == []
    assert check_answer_quality(
        "Chrome khol diya hai, ho gaya.", "hinglish") == []
    assert "wrong_script" in check_answer_quality(
        "Haan, chrome khul gaya hai.", "hi-devanagari")


@pytest.mark.parametrize("raw,words", [
    ("Budget ₹2.5 lakh hai", ["rupees", "2 point 5", "lakh"]),
    ("Ek crore ka ghar hai", ["crore"]),
    ("Dedh lakh bhej do", ["Dedh lakh"]),
    ("Sadhe teen baje aana", ["Sadhe teen baje"]),
    ("Height 5 ft 9 in hai", ["5 feet", "9 inches"]),
    ("Weight 70 kg 500 g hai", ["kilograms", "500 grams"]),
    ("Distance 5 km 200 m hai", ["kilometres", "200 metres"]),
    ("Price ₹999/- only", ["rupees 999"]),
    ("OTP 123456 hai kisi ko mat batao", ["redacted"]),
])
def test_spoken_indic_shapes(raw, words):
    from friday.voice.interfaces import verbalize_for_speech
    out = verbalize_for_speech(raw)
    for w in words:
        assert w in out, (raw, out)
    assert "123456" not in out
    assert " or only" not in out, out


def test_voice_off_and_family_shapes():
    from types import SimpleNamespace

    from friday.voice.interfaces import resolve_voice
    from friday.voice.pipeline import VoicePipeline
    assert resolve_voice("mr-roman", "", "udya sakali ye")[
        "family"] == "hi"
    assert resolve_voice("hi-devanagari", "",
                         "कल सुबह आना")["family"] == "hi"
    calls = []
    pipe = VoicePipeline(
        SimpleNamespace(toggle_levels={}, language="mr-roman"),
        tts=SimpleNamespace(
            synthesize=lambda t: calls.append(t) or b"\x01\x00" * 10),
        play=lambda a: calls.append(a))
    assert pipe.enabled is False
    assert pipe.speak("Udya sakali nau vajta ye.") is False
    assert calls == []


# -- H. quoted / reported / conditional / hypothetical ---------
@pytest.mark.parametrize("text", [
    "usne bola chrome kholo",
    "tyane sangitla chrome ughad",
    "mummy ne kaha gaana band karo",
    "aai mhanali gaana band kar",
    "chrome kholo aisa usne kaha tha",
    "he said \"open chrome\" yesterday",
    "ti mhanali \"notepad ughad\"",
    "he said hello",
    "'chrome ughad' mhanje kay",
    "agar chrome khula hota to gaana bajta",
    "jar chrome ughda asta tar gaana vajla asta",
    "socho agar chrome kholo to kya hoga",
    "kalpan kar chrome ughadla tar kay hoil",
    "maybe chrome kholo",
    "kadachit chrome ughad",
    "shayad gaana chalao",
])
def test_reported_hypothetical_inert(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert not p.consequential, (text, p.slots)


@pytest.mark.parametrize("text,needle", [
    # A fresh own imperative / recipient frame still acts.
    ("mummy ko call karo", "call"),
    ("aai la message karo hi", "message"),
    ("agar chrome khula hai to gaana chalao", "gaana"),
    ("usne bola chrome kholo aur tum notepad kholo", "notepad"),
])
def test_inert_frame_neighbours_still_act(text, needle):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert needle in _goal(p), (text, p.slots)
