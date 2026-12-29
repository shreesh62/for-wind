"""Overnight crazy104 speed/lightweight round-2 holdouts.

Equivalence first: every optimisation must return byte-identical
results on the corpora below.  Shape pins count operations
(redactions built, norms computed, cache size) instead of
wall-clock, so they are not flaky under sibling-stream load.
"""
from __future__ import annotations

import unicodedata

import pytest

from friday.conversation.live_lookup import LiveLookupLane
from friday.conversation.parser import (
    explicit_language_request, parse)
from friday.human import forms, perception
from friday.human.perception import Element, Observation
from friday.human.unknown_ui import UnknownUiHook, _CacheEntry
from friday.secrets_text import (
    _any_literal, _bare_gate_open, _compound_secret_key,
    _is_secret_key, contains_secret, redact, redact_obj)


def _ref_norm(text):
    cleaned = "".join(
        c for c in unicodedata.normalize("NFKC", str(text or ""))
        if unicodedata.category(c) != "Cf")
    return " ".join(cleaned.lower().split())


# --- _norm / _fold ASCII fast path equivalence -------------------

@pytest.mark.parametrize("text", [
    "Open Chrome", "  multiple   spaces\tand\nlines ",
    "BUTTON 123", "a", "", "   ", "MixedCASE Label!",
    "कृपया क्रोम खोलो", "ｆｕｌｌｗｉｄｔｈ", "zero\u200bwidth",
    "café Über", "ＡＢＣ １２３", None, 42,
])
def test_norm_matches_reference(text):
    assert perception._norm(text) == _ref_norm(text)


@pytest.mark.parametrize("text", [
    "India", "  New   Delhi ", "OPTION 9", "मराठी", "ｆｕｌｌ",
    "zero\u200bwidth", None, "",
])
def test_fold_matches_reference(text):
    assert forms._fold(text) == _ref_norm(text)


# --- candidates: ordering equivalence + deferred redaction -------

def _obs(rows):
    return Observation(surface="fake", title="T", elements=[
        Element(ref=f"e{i}", role=role, name=name, text=text,
                bounds=bounds, enabled=enabled, attrs=attrs)
        for i, (role, name, text, bounds, enabled, attrs)
        in enumerate(rows)])


def _row(name, **kw):
    return (kw.get("role", "button"), name, kw.get("text", ""),
            kw.get("bounds", (0, 0, 10, 10)),
            kw.get("enabled", True), kw.get("attrs", {}))


def test_candidates_exact_prefix_substring_order():
    obs = _obs([_row("Send message"), _row("Send"),
                _row("Resend"), _row("Send all"),
                _row("Sponsored Send"), _row("Other")])
    got = obs.candidates("send", limit=10)
    assert [c["label"] for c in got] == [
        "Send", "Send message", "Resend",
        "Send all", "Sponsored Send"]
    scores = {c["label"]: c["score"] for c in got}
    assert scores["Send"] == 1.0
    assert scores["Send message"] == 0.9
    assert scores["Send all"] == 0.6  # scope-widened cap
    assert scores["Resend"] == 0.75


def test_candidates_limit_slice_and_bounds_order():
    obs = _obs([_row(f"Item {i}", bounds=(i, 100 - i, 10, 10))
                for i in range(50)])
    got = obs.candidates("item", limit=5)
    assert [c["label"] for c in got] == [
        "Item 0", "Item 1", "Item 10", "Item 11", "Item 12"]


def test_candidates_ocr_confidence_cap():
    obs = _obs([
        _row("Save", attrs={"source": "ocr",
                            "confidence": 0.5}),
        _row("Save as")])
    got = obs.candidates("save", limit=5)
    assert got[0]["label"] == "Save as"
    assert got[1]["score"] == 0.5
    assert got[1]["source"] == "ocr"


def test_candidates_deferred_redaction_shape(monkeypatch):
    # 200 exact + 800 prefix matches, limit 5: only the exact
    # bucket (200) may be built/redacted, never all 1000.
    obs = _obs([_row("Target")] * 200
               + [_row(f"Target {i}") for i in range(800)])
    calls = []
    real = perception.redacted_cap

    def counting(value, cap=2000):
        calls.append(value)
        return real(value, cap)

    monkeypatch.setattr(perception, "redacted_cap", counting)
    got = obs.candidates("target", limit=5)
    assert len(got) == 5
    assert len(calls) <= 200


def test_candidates_fuzzy_only_when_needed():
    obs = _obs([_row("Compose"), _row("Compost"),
                _row("Settings")])
    got = obs.candidates("compse", limit=2)
    assert got and got[0]["label"] in ("Compose", "Compost")


# --- find: equivalence + norm-once shape -------------------------

def test_find_exact_and_ambiguity():
    obs = _obs([_row("Save"), _row("Save as")])
    assert obs.find("save").label == "Save"
    obs2 = _obs([_row("Save"), _row("Save")])
    with pytest.raises(LookupError):
        obs2.find("save")


def test_find_substring_shortest_and_widened():
    obs = _obs([_row("Delete account"), _row("Delete photo")])
    assert obs.find("delete").label == "Delete photo"
    obs2 = _obs([_row("Delete all")])
    with pytest.raises(LookupError):
        obs2.find("delete")


def test_find_disabled_exact_refuses_neighbour():
    obs = _obs([_row("Save", enabled=False), _row("Save as")])
    with pytest.raises(LookupError):
        obs.find("save")


def test_find_identity_variant():
    obs = _obs([_row("Blueberry"), _row("Blue")])
    assert obs.find("blue").label == "Blue"
    obs2 = _obs([_row("UK 9.5"), _row("UK 9")])
    assert obs2.find("uk 9").label == "UK 9"


def test_find_fuzzy():
    obs = _obs([_row("Compose"), _row("Settings")])
    assert obs.find("compse", fuzzy=True).label == "Compose"
    assert obs.find("zzqq", fuzzy=True) is None


def test_find_norm_once_shape(monkeypatch):
    obs = _obs([_row(f"Button {i}") for i in range(200)])
    calls = []
    real = perception._norm

    def counting(text):
        calls.append(text)
        return real(text)

    monkeypatch.setattr(perception, "_norm", counting)
    assert obs.find("nonexistent xyz") is None
    # query + one label norm + one text norm per element,
    # plus the disabled-exact scan only norms disabled rows
    # (none here).  Base re-normed each element ~6 times.
    assert len(calls) <= 2 * 200 + 2


# --- forms fold-once ---------------------------------------------

@pytest.mark.parametrize("want,options,expected", [
    ("india", [("India", True), ("Indiana", True)],
     ("exact", "India")),
    ("ind", [("India", True), ("Indiana", True)],
     ("ambiguous", None)),
    ("ind", [("India", True), ("Pakistan", True)],
     ("unique_prefix", "India")),
    ("india", [("India", False), ("Indiana", True)],
     ("disabled", "India")),
    ("zz", [("India", True)], ("no_match", None)),
    ("india", [("India", True), ("INDIA", True)],
     ("ambiguous", None)),
])
def test_match_option_equivalence(want, options, expected):
    assert forms.match_option(want, options) == expected


def test_match_option_fold_once_shape(monkeypatch):
    calls = []
    real = forms._fold

    def counting(text):
        calls.append(text)
        return real(text)

    monkeypatch.setattr(forms, "_fold", counting)
    opts = [(f"Option {i}", True) for i in range(200)]
    assert forms.match_option("zzqq", opts) == ("no_match", None)
    assert len(calls) <= 201  # want + one fold per label


def test_judge_radio_group_equivalence():
    group = [("A", "false", True), ("B", "true", True)]
    assert forms.judge_radio_group("b", group) == "exact"
    assert forms.judge_radio_group("a", group) == "mismatch"
    assert forms.judge_radio_group("c", group) == "unknown"


# --- live lookup cache bounds ------------------------------------

class _Surface:
    def __init__(self):
        self.calls = 0

    def search_web(self, query):
        self.calls += 1
        return {"ok": True, "url": "https://www.google.com/search",
                "text": f"Weather in {query} is 30 degrees today"}


def test_live_cache_bounded_and_hit_preserved():
    surface = _Surface()
    lane = LiveLookupLane(surface_provider=lambda: surface,
                          clock=lambda: 1000.0)
    for i in range(300):
        lane(f"weather in city{i}", category="weather")
    assert len(lane._cache) <= 128
    # Most recent query still hits without a new fetch.
    calls = surface.calls
    lane("weather in city299", category="weather")
    assert surface.calls == calls


def test_live_cache_expired_purged():
    surface = _Surface()
    now = [1000.0]
    lane = LiveLookupLane(surface_provider=lambda: surface,
                          clock=lambda: now[0])
    lane("weather in thane", category="weather")
    assert len(lane._cache) == 1
    now[0] += 10 * 24 * 3600  # past every freshness window
    lane("weather in mumbai", category="weather")
    assert len(lane._cache) == 1  # stale entry evicted


# --- unknown-ui trim ---------------------------------------------

def test_unknown_trim_keeps_most_recent():
    hook = UnknownUiHook(researcher=lambda q: ("", ()))
    hook._cache = {
        f"k{i}": _CacheEntry(candidate="A", suggestion="",
                             sources=(), learned_at=float(i))
        for i in range(2000)}
    hook._trim_cache()
    assert len(hook._cache) == 512
    assert "k1999" in hook._cache
    assert "k0" not in hook._cache
    assert min(e.learned_at for e in hook._cache.values()) == 1488


def test_unknown_trim_ties_keep_dict_order():
    hook = UnknownUiHook(researcher=lambda q: ("", ()))
    hook._cache = {
        f"k{i}": _CacheEntry(candidate="A", suggestion="",
                             sources=(), learned_at=1.0)
        for i in range(600)}
    hook._trim_cache()
    assert len(hook._cache) == 512
    assert "k0" not in hook._cache
    assert "k599" in hook._cache


# --- secrets gates / key judgement equivalence -------------------

@pytest.mark.parametrize("low,literals", [
    ("button 3", ("pass", "secret", "token")),
    ("my password here", ("pass", "secret")),
    ("sk-live", ("sk-", "ghp_")),
    ("nothing", ()),
    ("a.b", ("a.b", "c")),
    ("connect.sid=x", ("connect.sid=",)),
])
def test_any_literal_matches_reference(low, literals):
    assert _any_literal(low, literals) == any(
        lit in low for lit in literals)


@pytest.mark.parametrize("gate,low", [
    (("sk-", "ghp_"), "button"),
    (("sk-", "ghp_"), "sk-abc"),
    (("<digit>",), "button"),
    (("<digit>",), "button 3"),
    (("<digit>",), "कृपया"),
    (None, "anything"),
    (("=",), "a=b"),
])
def test_bare_gate_matches_reference(gate, low):
    if gate is None:
        expected = True
    else:
        expected = any(
            (not low.isascii() or any(c.isdigit() for c in low))
            if lit == "<digit>" else lit in low
            for lit in gate)
    assert _bare_gate_open(gate, low) == expected


@pytest.mark.parametrize("key,expected", [
    ("password", True), ("accessToken", True),
    ("api_key", True), ("token_count", False),
    ("name", False), ("otp_code", True), ("sessionId", True),
    ("password_length", False), ("title", False),
    ("refresh_token2", True),
])
def test_is_secret_key_equivalence(key, expected):
    assert _is_secret_key(key) == expected


@pytest.mark.parametrize("key,expected", [
    ("passwordValue", True), ("tokenCount", False),
    ("otp123", True), ("username", False),
    ("clientSecret", True), ("displayName", False),
])
def test_compound_secret_key_equivalence(key, expected):
    assert _compound_secret_key(key) == expected


def test_redact_and_contains_equivalence():
    assert redact("Button 3") == "Button 3"
    assert contains_secret("Button 3") is False
    assert contains_secret("password: hunter2value") is True
    out = redact_obj({"name": "item1", "password": "x",
                      "nested": [{"title": "hello"}]})
    assert out["name"] == "item1"
    assert out["password"] == "[redacted]"
    assert out["nested"][0]["title"] == "hello"


# --- parser equivalence ------------------------------------------

@pytest.mark.parametrize("text,intent", [
    ("open chrome", None),  # intent pinned loosely below
])
def test_parse_smoke(text, intent):
    assert parse(text) is not None


@pytest.mark.parametrize("text", [
    "open chrome", "chrome kholo", "chrome-kholo",
    "open_chrome", "play yellow on spotify",
    "spotify pe yellow chalao", "my-file open karo",
    "hello-world", "openchrome", "gaanachalao",
    "what is the weather in thane",
    "remind me at 5pm to call mom",
    "कृपया क्रोम खोलो", "turn off voice",
    "enable system control", "nvidia api key status",
    "openrouter key check karo", "gemini key hai kya",
    "marathi madhe sang", "english mein batao",
    "devanagari madhe sang", "हिंदी में बताओ",
])
def test_parse_corpus_stable(text):
    first = parse(text)
    second = parse(text)
    assert (first.intent, first.slots, first.confidence) == \
        (second.intent, second.slots, second.confidence)


def test_explicit_language_request_equivalence():
    assert explicit_language_request(
        "english mein batao") == "en"
    assert explicit_language_request(
        "marathi madhe sang") == "mr-roman"
    assert explicit_language_request(
        "हिंदी में बताओ") == "hi-devanagari"
    assert explicit_language_request("open chrome") is None


def test_provider_lane_stable():
    got = parse("nvidia api key status")
    assert got.intent in ("key_status", "key_test")
    assert got.slots.get("provider") == "nvidia"
