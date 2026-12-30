"""Run50 fix lane A holdouts (2026-12-30).

Windows panel budgets failed across memory / open chrome /
open file manager / reminder / greeting / status: every
command paid duplicate full parses (panel tz=None vs engine
profile tz memo miss), a ~450-regex explicit-timezone scan
per schedule parse, full redaction of every stored fact
per recall, relation/preference re-judgement of unchanged
facts, daemon status re-redaction of identical labels, and
a vault state-file stat per provider per operator command.
Fixes are general (memo sharing, substring prefilters that
only prove absence, hash-keyed pure-function memos, one
batch refresh); budgets/batch/verdicts unchanged.  These
holdouts pin the semantics each optimisation must not
change, on phrasings none of the earlier lanes used.
Dry-run, voice off, synthetic profile only.
"""
import os

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DISABLE_VOICE_AUTOSTART", "1")


def test_explicit_tz_prefilter_keeps_every_zone_shape():
    from friday.conversation.parser import parse_when
    now = 1_800_000_000.0
    # City / region / abbreviation / offset / IANA shapes
    # still resolve to their named zone.
    assert parse_when("kal 9 baje london time par uthana",
                      now=now, tz="Asia/Kolkata"
                      )["tz_name"] == "Europe/London"
    assert parse_when("tomorrow 9 am eastern time call",
                      now=now, tz="Asia/Kolkata"
                      )["tz_name"] == "America/New_York"
    assert parse_when("tomorrow 9 am pst call",
                      now=now, tz="Asia/Kolkata"
                      )["tz_name"] == "Etc/GMT+8"
    assert parse_when("tomorrow 9 am utc+05:30 call",
                      now=now, tz="Asia/Kolkata"
                      )["tz_name"] == "UTC+05:30"
    assert parse_when("tomorrow 9 am america/new_york call",
                      now=now, tz="Asia/Kolkata"
                      )["tz_name"] == "America/New_York"
    # A city as the goal is not a zone; no zone named at
    # all stays in the profile zone.
    trip = parse_when("tomorrow 9 am london trip plan",
                      now=now, tz="Asia/Kolkata")
    assert trip.get("tz_name") in (None, "Asia/Kolkata")
    plain = parse_when("remind me tomorrow at 9:41 am to "
                       "water the tulsi",
                       now=now, tz="Asia/Kolkata")
    assert plain["kind"] == "once"
    assert plain.get("tz_name") in (None, "Asia/Kolkata")


def test_panel_parse_shares_engine_memo_and_profile_tz():
    from types import SimpleNamespace

    from friday.api.routes.panel import _panel_parse_tz
    from friday.conversation import parser as parser_mod
    panel = SimpleNamespace(profile=SimpleNamespace(
        timezone="America/New_York", settings={}))
    assert _panel_parse_tz(panel) == "America/New_York"
    assert _panel_parse_tz(SimpleNamespace(profile=None)) \
        == "Asia/Kolkata"
    # Slot/inner parse in the profile zone is the parse the
    # engine memo-hits: one uncached parse for the text.
    text = "remind me tomorrow at 9:43 am to feed the cat"
    calls = []
    real = parser_mod._parse_uncached

    def counting(t, *, now=None, tz=None):
        calls.append((t, tz))
        return real(t, now=now, tz=tz)

    parser_mod._parse_uncached = counting
    try:
        tz = _panel_parse_tz(panel)
        first = parser_mod.parse(text, tz=tz)
        second = parser_mod.parse(text, tz=tz)
    finally:
        parser_mod._parse_uncached = real
    assert first.intent == second.intent == "schedule_create"
    assert len(calls) == 1 and calls[0][1] == "America/New_York"


def test_safe_row_cache_redacts_and_keys_by_cap():
    from friday.brain.memory import _safe_row_text
    secret = "mera password hunter2secretvalue hai"
    first = _safe_row_text(secret, 5000)
    assert "hunter2secretvalue" not in first
    assert _safe_row_text(secret, 5000) == first
    # A different cap is a different entry, not a truncated
    # or over-long hit.
    long_fact = "project note about " + "electronics " * 40
    assert len(_safe_row_text(long_fact, 50)) <= 50
    assert len(_safe_row_text(long_fact, 5000)) > 50
    # Edited text never serves the old row's output.
    assert _safe_row_text("mera rang teal hai", 5000) \
        != _safe_row_text("mera rang laal hai", 5000)


def test_relation_and_pref_memos_keep_verdicts():
    from friday.brain.memory import _relation_identity_key
    from friday.conversation.engine import (
        _other_pref_parse, _pref_parse)
    for _ in range(2):  # second pass is the memo hit
        assert _relation_identity_key(
            "Kabir mera bhai hai") == ("kabir", "brother")
        assert _relation_identity_key(
            "Kabir mera dost nahi hai") is None
        assert _relation_identity_key(
            "mera favourite rang teal hai") is None
        assert _pref_parse("mujhe adrak wali chai pasand hai") \
            is not None
        assert _pref_parse("project note 9 about circuits") \
            is None
        assert _other_pref_parse("didi ko filter coffee "
                                 "pasand hai") is not None
        assert _other_pref_parse("mujhe chai pasand hai") \
            is None


def test_personal_and_daemon_safe_text_memos():
    from friday.conversation.answers import (
        contains_personal_content)
    from friday.daemon.core import _safe_text
    for _ in range(2):
        assert contains_personal_content(
            "mera exam 15 March ko hai") is True
        assert contains_personal_content(
            "capital of Japan kya hai") is False
        assert "hunter2secretvalue" not in _safe_text(
            "password hunter2secretvalue", cap=300)
        assert len(_safe_text("x" * 400, cap=50)) <= 65
        assert len(_safe_text("x" * 400, cap=300)) > 65


def test_vault_batch_status_matches_per_provider(tmp_path):
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    broker = CredentialBroker(
        Profile(user_name="t"), backend=InMemoryBackend())
    broker.attach_index(tmp_path / "credentials-index.json")
    vault = KeyVault(
        ProviderRegistry(), broker,
        lambda *a: None,
        state_path=tmp_path / "provider-status.json")
    batch = vault.statuses_by_id()
    assert batch
    for pid, status in batch.items():
        single = vault.status(pid)
        assert (status.saved, status.state) == \
            (single.saved, single.state), pid
    # Returned rows are copies: mutating one cannot poison
    # the vault's routing state.
    some = next(iter(batch.values()))
    some.state = "green"
    assert vault.status(some.provider).state != "green" \
        or some.saved is True


# Unseen phrasings for the six Windows-failed lanes,
# mapped onto the harness paths whose budgets they share.
HOLDOUTS = {
    "open_app": [
        "chrome kholo zara",
        "please launch google chrome",
        "file manager open karo",
        "mera files wala folder kholo",
    ],
    "open_folder": [
        "open the pictures folder please",
        "screenshots folder kholo",
    ],
    "reminder": [
        "remind me tomorrow at 7:{i:02d} am to take medicine",
        "kal subah 7:{i:02d} baje dawa lene ki yaad dilana",
    ],
    "memory_recall": [
        "mera pasandeeda rang batao",
        "mera favourite rang kya hai batao",
    ],
    "status_question": [
        "say hello jarvis",
        "namaste jarvis, status kya hai",
        "abhi samay kitna hua",
    ],
}


def test_panel_budgets_unseen_holdouts():
    from friday.benchmarks.first_action import (
        DECISION_BUDGETS_MS, FIRST_PROGRESS_BUDGET_MS,
        bench_panel_path)
    for path, phrasings in sorted(HOLDOUTS.items()):
        entry = bench_panel_path(
            path, reps=8, batches=16, phrasings=phrasings)
        assert entry["invalid_samples"] == 0, (
            path, entry["routes"])
        assert entry["first_progress_verdict"]["ok"], (
            path, entry["first_progress"],
            FIRST_PROGRESS_BUDGET_MS)
        assert entry["decision_verdict"]["ok"], (
            path, entry["decision"], DECISION_BUDGETS_MS[path])
