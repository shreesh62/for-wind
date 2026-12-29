"""Suite7 stream-B holdouts (2026-12-27).

Three root-caused flakes, fixed generally:
1. All-digit uuid fact id redacted as a card in list_items,
   so delete-by-listed-id silently missed and retraction
   falsely reported success.  Ids now round-trip verbatim
   (bounded); user text keeps card redaction; negation/
   correction lanes report delete failures honestly.
2. Huge-memory pack_context latency: hashing rescore
   re-embedded the query per candidate and parsed/cosined
   stored vectors it then discarded; candidate union and
   PPR seed scans had no indexes.
3. Routing decision latency: per-model quota SQL with a
   prune commit per candidate, triple base-url resolution
   per provider, per-candidate lifecycle chain scans.
   Per-decision quota snapshot + single gate resolution +
   blocked map; reserve() atomic enforcement unchanged.
"""
from __future__ import annotations

import time
import uuid as _uuid

import pytest

NOW = 1798000000.0
DIGITS_ID = "1234567890123456"


# ---------------------------------------------------------- 1. ids
def _force_digit_uuid(monkeypatch):
    import friday.brain.memory as memory_mod

    class _FakeUUID:
        hex = DIGITS_ID + "0" * 16

    monkeypatch.setattr(
        memory_mod.uuid, "uuid4", lambda: _FakeUUID())


def test_all_digit_fact_id_round_trips(tmp_path, monkeypatch):
    from friday.brain.memory import ProfileMemory
    _force_digit_uuid(monkeypatch)
    mem = ProfileMemory(tmp_path / "a")
    ref = mem.add_fact("my favourite colour is green")
    assert ref == DIGITS_ID
    listed = mem.list_items("fact")
    assert [i["id"] for i in listed] == [DIGITS_ID]
    found = mem.search("favourite colour green")
    assert found and found[0]["id"] == DIGITS_ID
    got = mem.get_item("fact", listed[0]["id"])
    assert got is not None and got["id"] == DIGITS_ID
    assert mem.delete("fact", listed[0]["id"]) is True
    assert mem.list_items("fact") == []


def test_all_digit_event_and_preference_ids_round_trip(
        tmp_path, monkeypatch):
    from friday.brain.memory import ProfileMemory
    _force_digit_uuid(monkeypatch)
    mem = ProfileMemory(tmp_path / "a")
    ref = mem.add_event("dentist appointment tomorrow")
    assert ref == DIGITS_ID
    listed = mem.list_items("event")
    assert listed[0]["id"] == DIGITS_ID
    assert mem.delete("event", listed[0]["id"]) is True
    # Legacy preference row whose key is a digit run (the
    # write path rejects secret-shaped keys today, but a
    # listed ref must still round-trip to delete it).
    mem._conn.execute(
        "INSERT INTO preferences VALUES(?,?,?,?)",
        (DIGITS_ID, "legacy value", time.time(), "user"))
    mem._conn.commit()
    prefs = mem.list_items("preference")
    assert prefs[0]["id"] == DIGITS_ID
    assert mem.get_item("preference", DIGITS_ID)["id"] \
        == DIGITS_ID
    assert mem.delete("preference", prefs[0]["id"]) is True
    assert mem.list_items("preference") == []


def test_card_number_in_user_text_still_redacted(tmp_path):
    from friday.brain.memory import ProfileMemory
    mem = ProfileMemory(tmp_path / "a")
    mem._conn.execute(
        "INSERT INTO facts VALUES(?,?,?,?,?,?)",
        ("legacy1", time.time(),
         "card 4111 1111 1111 1111 on file", "user", 1.0,
         "card on file"))
    mem._conn.commit()
    listed = mem.list_items("fact")
    assert listed and "4111" not in listed[0]["text"]
    assert "[redacted]" in listed[0]["text"]
    # The handle itself is not user text and stays verbatim.
    assert listed[0]["id"] == "legacy1"


@pytest.fixture()
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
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


def _facts(panel):
    return [i["text"] for i in
            panel.memory.list_items("fact", limit=50)]


def test_bare_negation_with_all_digit_id_retracts(
        panel, monkeypatch):
    _force_digit_uuid(monkeypatch)
    panel.conversation.handle(
        "remember that my favourite colour is green")
    assert _facts(panel) == ["my favourite colour is green"]
    out = panel.conversation.handle(
        "remember that my favourite colour is not green")
    assert out["intent"] == "memory_remember", out
    assert out.get("status") in (None, "done"), out
    assert out.get("retracted") == 1, out
    assert _facts(panel) == []


def test_bare_negation_delete_failure_is_honest(
        panel, monkeypatch):
    panel.conversation.handle(
        "remember that my favourite colour is green")
    monkeypatch.setattr(
        panel.memory, "delete", lambda kind, ref: False)
    out = panel.conversation.handle(
        "remember that my favourite colour is not green")
    assert out.get("status") == "error", out
    assert out.get("retracted") == 0, out
    assert out.get("delete_failed") == 1, out
    assert _facts(panel) == ["my favourite colour is green"]


def test_correction_delete_failure_is_partial(
        panel, monkeypatch):
    panel.conversation.handle(
        "remember that my city is Pune")
    monkeypatch.setattr(
        panel.memory, "delete", lambda kind, ref: False)
    out = panel.conversation.handle(
        "remember that my city is not Pune, it is Mumbai")
    assert out.get("status") == "partial", out
    assert out.get("delete_failed", 0) >= 1, out
    assert "my city is Mumbai" in _facts(panel)


# ------------------------------------------------- 2. memory brain
def test_embed_tokens_cache_and_token_equivalence():
    from friday.memory_brain.core import (
        _embed_tokens, embed, tokenize)
    samples = [
        "zebra quantum needle",
        "mera sheher Pune hai, favourite rang neela",
        "मुझे सुबह पढ़ना पसंद है",
        "note 2999 about topic49 alpha6",
        "",
        "a",
    ]
    for text in samples:
        tokens = sorted(set(tokenize(text)))
        assert _embed_tokens(tokens) == embed(
            " ".join(tokens)), text
        cache = {}
        assert _embed_tokens(tokens, cache) == embed(
            " ".join(tokens)), text
        # Second pass through the warm cache is identical.
        assert _embed_tokens(tokens, cache) == embed(
            " ".join(tokens)), text


def test_cosine_extreme_magnitudes_still_exact():
    from friday.memory_brain.core import cosine
    assert cosine([1e308], [1e308]) == pytest.approx(1.0)
    assert cosine([1e-300], [1e-300]) == pytest.approx(1.0)
    assert cosine([float("nan")], [1.0]) == 0.0
    assert cosine([True], [1]) == 0.0


def test_no_overlap_spelling_variant_still_recalls(tmp_path):
    # Exercises the hashing-fallback rescore path (zero
    # content-token overlap): near-duplicate spelling must
    # still clear the semantic floor.
    from friday.memory_brain import MemoryBrain
    b = MemoryBrain(tmp_path)
    b.remember("zebra quantum needle",
               importance=1.0)
    for i in range(300):
        b.remember(f"note {i} about topic{i % 50} alpha{i % 7}",
                   tier="episodic", importance=0.3)
    out = b.recall("zebraa quantumm needlee")
    texts = [i["text"] for i in out["items"]]
    assert any("zebra" in t for t in texts), texts


# ------------------------------------------------------ 3. routing
def _spec(pid="qprov", quota=None, models=None):
    from friday.router.providers import (
        ModelSpec, ProviderSpec, QuotaSpec, Role)
    return ProviderSpec(
        id=pid, name=pid,
        base_url="https://q.example.invalid/v1",
        quota=quota or QuotaSpec(),
        models=models or (ModelSpec(
            id="vendor/alpha-1", roles=(Role.PLANNER,)),))


def _usage(ledger, provider, model, day, ts, counted=1,
           tin=0, tout=0):
    ledger._conn.execute(
        "INSERT INTO router_usage VALUES (?,?,?,?,?,?,?,?,?)",
        (ts, day, provider, model, "planner", 1, counted,
         tin, tout))


def _reservation(ledger, token, provider, model, day, ts,
                 est=0, neurons=0):
    ledger._conn.execute(
        "INSERT INTO router_reservations VALUES (?,?,?,?,?,?,?)",
        (token, provider, model, day, ts, est, neurons))


def _assert_snapshot_matches(ledger, spec, role, est=0,
                             model_id="vendor/alpha-1",
                             now=NOW):
    snap = ledger.snapshot([spec], now=now)
    # Snapshot first: the live path prunes corrupt
    # reservation rows, the snapshot must count the same
    # without deleting anything.
    snap_head = snap.headroom(
        spec, role, est_tokens=est, model_id=model_id)
    snap_scarcity = snap.scarcity(spec, model_id=model_id)
    live_head = ledger.headroom(
        spec, role, est_tokens=est, model_id=model_id,
        now=now)
    live_scarcity = ledger.scarcity(
        spec, now, model_id=model_id)
    assert snap_head == live_head, (snap_head, live_head)
    assert snap_scarcity == live_scarcity
    return snap_head


def test_snapshot_provider_boundaries(tmp_path):
    from friday.router.providers import QuotaSpec, Role
    from friday.router.quota import QuotaLedger, day_key
    ledger = QuotaLedger(tmp_path)
    spec = _spec(quota=QuotaSpec(rpd=4, rpm=2, tpm=1000))
    day = day_key("UTC", NOW)
    # rpd-1 used today, one in the last minute.
    for i in range(3):
        _usage(ledger, "qprov", "vendor/alpha-1", day,
               NOW - 3600 - i, tin=10, tout=10)
    _usage(ledger, "qprov", "vendor/alpha-1", day,
           NOW - 10, tin=400, tout=400)
    ledger._conn.commit()
    # Planner: 4/4 daily spent -> refused.  (4 rows today.)
    allowed, _why = _assert_snapshot_matches(
        ledger, spec, Role.PLANNER)
    assert allowed is False
    # Fresh ledger at the exact boundaries.
    ledger2 = QuotaLedger(tmp_path / "b")
    for i in range(3):
        _usage(ledger2, "qprov", "vendor/alpha-1", day,
               NOW - 3600 - i, tin=10, tout=10)
    ledger2._conn.commit()
    allowed, _ = _assert_snapshot_matches(
        ledger2, spec, Role.PLANNER)
    assert allowed is True  # 3 < 4
    # Role reserve: classifier ceiling is below rpd.
    allowed, why = _assert_snapshot_matches(
        ledger2, spec, Role.CLASSIFIER)
    assert allowed is False and "reserved" in why
    # rpm boundary: 2 counted in the last minute.
    _usage(ledger2, "qprov", "vendor/alpha-1", day, NOW - 5)
    _usage(ledger2, "qprov", "vendor/alpha-1", day, NOW - 6)
    ledger2._conn.commit()
    spec_rpm = _spec(quota=QuotaSpec(rpm=2))
    allowed, why = _assert_snapshot_matches(
        ledger2, spec_rpm, Role.PLANNER)
    assert allowed is False and "rpm" in why
    # tpm boundary: minute tokens + estimate over the cap.
    spec_tpm = _spec(quota=QuotaSpec(tpm=100))
    _usage(ledger2, "qprov", "vendor/alpha-1", day, NOW - 5,
           tin=60, tout=30)
    ledger2._conn.commit()
    allowed, why = _assert_snapshot_matches(
        ledger2, spec_tpm, Role.PLANNER, est=11)
    assert allowed is False and "tpm" in why
    allowed, _ = _assert_snapshot_matches(
        ledger2, spec_tpm, Role.PLANNER, est=10)
    assert allowed is True


def test_snapshot_model_boundaries(tmp_path):
    from friday.router.providers import (
        ModelSpec, QuotaSpec, Role)
    from friday.router.quota import QuotaLedger, day_key
    ledger = QuotaLedger(tmp_path)
    model = ModelSpec(
        id="vendor/alpha-1", roles=(Role.PLANNER,),
        rpm=2, rpd=3, tokens_per_day=100)
    spec = _spec(models=(model,))
    day = day_key("UTC", NOW)
    for i in range(2):
        _usage(ledger, "qprov", "vendor/alpha-1", day,
               NOW - 3600 - i, tin=30, tout=10)
    ledger._conn.commit()
    allowed, _ = _assert_snapshot_matches(
        ledger, spec, Role.PLANNER, est=20)
    assert allowed is True  # 80 + 20 == cap, not over
    allowed, why = _assert_snapshot_matches(
        ledger, spec, Role.PLANNER, est=21)
    assert allowed is False and "token" in why
    # Model rpm: two in the last minute (also fills rpd).
    _usage(ledger, "qprov", "vendor/alpha-1", day, NOW - 5)
    ledger._conn.commit()
    allowed, why = _assert_snapshot_matches(
        ledger, spec, Role.PLANNER)
    assert allowed is False  # rpd 3/3 reached first
    # A reservation counts toward model day/minute too.
    ledger2 = QuotaLedger(tmp_path / "b")
    _reservation(ledger2, "t1", "qprov", "vendor/alpha-1",
                 day, NOW - 5, est=50)
    _reservation(ledger2, "t2", "qprov", "vendor/alpha-1",
                 day, NOW - 6, est=50)
    ledger2._conn.commit()
    allowed, why = _assert_snapshot_matches(
        ledger2, spec, Role.PLANNER, est=1)
    assert allowed is False and "token" in why


def test_snapshot_neurons_and_corrupt_rate(tmp_path):
    from friday.router.providers import (
        ModelSpec, QuotaSpec, Role)
    from friday.router.quota import QuotaLedger, day_key
    ledger = QuotaLedger(tmp_path)
    model = ModelSpec(
        id="cf-model", roles=(Role.PLANNER,),
        neurons_per_1k_in=10.0, neurons_per_1k_out=20.0)
    spec = _spec(pid="cloudflare",
                 quota=QuotaSpec(neurons_per_day=100),
                 models=(model,))
    day = day_key("UTC", NOW)
    _usage(ledger, "cloudflare", "cf-model", day, NOW - 3600,
           tin=5000, tout=1000)  # 50 + 20 = 70 neurons
    _reservation(ledger, "n1", "cloudflare", "cf-model",
                 day, NOW - 5, est=1000, neurons=10.0)
    ledger._conn.commit()
    # 70 used + 10 reserved + est (500in/300out = 11) = 91.
    allowed, _ = _assert_snapshot_matches(
        ledger, spec, Role.PLANNER, model_id="cf-model")
    assert allowed is True
    _reservation(ledger, "n2", "cloudflare", "cf-model",
                 day, NOW - 6, est=1000, neurons=15.0)
    ledger._conn.commit()
    allowed, why = _assert_snapshot_matches(
        ledger, spec, Role.PLANNER, model_id="cf-model")
    assert allowed is False and "Neuron" in why
    # Corrupt neuron rate fails closed in both paths.
    object.__setattr__(model, "neurons_per_1k_in",
                       float("nan"))
    allowed, why = _assert_snapshot_matches(
        ledger, spec, Role.PLANNER, model_id="cf-model")
    assert allowed is False and "invalid" in why


def test_snapshot_corrupt_reservations(tmp_path):
    from friday.router.providers import QuotaSpec, Role
    from friday.router.quota import QuotaLedger, day_key
    ledger = QuotaLedger(tmp_path)
    spec = _spec(quota=QuotaSpec(rpd=1, tpm=1000))
    day = day_key("UTC", NOW)
    # Stale, future-dated, non-numeric ts, junk fields:
    # none may hold quota, in snapshot or live counting.
    _reservation(ledger, "stale", "qprov", "vendor/alpha-1",
                 day, NOW - 7200, est=900)
    _reservation(ledger, "future", "qprov", "vendor/alpha-1",
                 "2999-01-01", NOW + 10 * 365 * 86400, est=900)
    _reservation(ledger, "junk", "qprov", "vendor/alpha-1",
                 day, "not-a-time", est=-5, neurons="junk")
    ledger._conn.commit()
    before = ledger._conn.execute(
        "SELECT COUNT(*) FROM router_reservations"
    ).fetchone()[0]
    snap = ledger.snapshot([spec], now=NOW)
    after = ledger._conn.execute(
        "SELECT COUNT(*) FROM router_reservations"
    ).fetchone()[0]
    assert before == after == 3  # snapshot never writes
    allowed, _ = snap.headroom(
        spec, Role.PLANNER, est_tokens=500,
        model_id="vendor/alpha-1")
    assert allowed is True
    allowed, _ = _assert_snapshot_matches(
        ledger, spec, Role.PLANNER, est=500)
    assert allowed is True


def test_snapshot_corrupt_limits_fail_closed(tmp_path):
    from friday.router.providers import QuotaSpec, Role
    from friday.router.quota import QuotaLedger
    ledger = QuotaLedger(tmp_path)
    # Invalid limits are normalised to -1 by QuotaSpec and
    # must fail closed, never read as unlimited.
    spec = _spec(quota=QuotaSpec(rpd="lots"))
    allowed, why = _assert_snapshot_matches(
        ledger, spec, Role.PLANNER)
    assert allowed is False and "invalid" in why
    snap = ledger.snapshot([spec], now=NOW)
    assert snap.scarcity(spec, model_id="vendor/alpha-1") \
        == 1.0
    # Invalid estimate fails closed too.
    spec_ok = _spec(quota=QuotaSpec(rpd=10))
    snap = ledger.snapshot([spec_ok], now=NOW)
    allowed, _ = snap.headroom(
        spec_ok, Role.PLANNER, est_tokens=float("nan"),
        model_id="vendor/alpha-1")
    assert allowed is False


def test_snapshot_does_not_authorise_reserve(tmp_path):
    # Enforcement is reserve()'s atomic live re-check: a
    # snapshot saying "allowed" must not let two reserves
    # spend the last slot.
    from friday.router.providers import QuotaSpec, Role
    from friday.router.quota import QuotaLedger
    ledger = QuotaLedger(tmp_path)
    spec = _spec(quota=QuotaSpec(rpd=1))
    snap = ledger.snapshot([spec], now=NOW)
    allowed, _ = snap.headroom(
        spec, Role.PLANNER, model_id="vendor/alpha-1")
    assert allowed is True
    first = ledger.reserve(
        spec, Role.PLANNER, model_id="vendor/alpha-1",
        now=NOW)
    assert first
    second = ledger.reserve(
        spec, Role.PLANNER, model_id="vendor/alpha-1",
        now=NOW)
    assert second is None


def test_gate_matches_separate_verdicts_and_mutation():
    from friday.router.providers import (
        ProviderRegistry, Sensitivity)
    reg = ProviderRegistry(settings={})
    # Cloudflare without account id: config error, no privacy.
    error, privacy = reg.gate(
        "cloudflare", Sensitivity.PUBLIC)
    assert error is not None
    assert error.code == reg.config_error("cloudflare").code
    assert privacy is False
    reg2 = ProviderRegistry(settings={
        "router.cloudflare_account_id": "acct-test"})
    for pid in reg2.ids():
        for sensitivity in Sensitivity:
            error, privacy = reg2.gate(pid, sensitivity)
            live_error = reg2.config_error(pid)
            assert (error is None) == (live_error is None), pid
            if error is not None:
                assert error.code == live_error.code, pid
                assert privacy is False, pid
            else:
                assert privacy == reg2.privacy_allows(
                    pid, sensitivity), (pid, sensitivity)
    # Settings mutation takes effect on the next gate call:
    # nothing is cached across decisions.
    reg2.settings.pop("router.cloudflare_account_id")
    error, privacy = reg2.gate(
        "cloudflare", Sensitivity.PUBLIC)
    assert error is not None and privacy is False


def test_blocked_map_matches_blocked_reason():
    from friday.router.lifecycle import ChainEntry, Lifecycle
    from friday.router.providers import Role
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("a", "healthy", "active"),
        ChainEntry("a", "watching", "watch"),
        ChainEntry("a", "retired-one", "retired"),
        ChainEntry("a", "dup", "active"),
        ChainEntry("a", "dup", "retired"),
        ChainEntry("a", "sunset-one", "active",
                   sunset_at=NOW - 10),
        ChainEntry("a", "gone", "active"),
    ])
    life._unavailable[("a", "gone")] = "removed"
    life._unavailable[("a", "not-in-chain")] = "free_lost"
    blocked = life.blocked_map(Role.PLANNER, NOW)
    for model in ("healthy", "watching", "retired-one",
                  "dup", "sunset-one", "gone",
                  "not-in-chain", "unknown-model"):
        assert blocked.get(("a", model), "") == \
            life.blocked_reason("a", model, Role.PLANNER,
                                NOW), model


def test_canon_and_clean_id_fast_paths_exact():
    from friday.router.lifecycle import _clean_id
    from friday.verdict import canon
    assert canon("closed") == "closed"
    assert canon("half_open") == "half_open"
    assert canon("") == ""
    assert canon("HalfOpen") == "half_open"
    assert canon("half-open") == "half_open"
    assert canon("ＨａｌｆＯｐｅｎ") == "half_open"
    assert canon(None) == ""
    assert _clean_id("vendor/alpha-1:free") \
        == "vendor/alpha-1:free"
    assert _clean_id(" padded ") == "padded"
    assert _clean_id("has space") is None
    assert _clean_id("") is None
    assert _clean_id("x" * 300) is None
    assert _clean_id(None) is None


def test_gate_respects_overridden_checks():
    # An overridden config/privacy check is the contract:
    # the fused gate must not bypass it (exploding config
    # check fails closed through routing's catch).
    from friday.router.providers import (
        ProviderRegistry, Sensitivity)
    reg = ProviderRegistry(settings={
        "router.cloudflare_account_id": "acct-test"})
    reg.config_error = lambda pid: (_ for _ in ()).throw(
        RuntimeError("boom"))
    with pytest.raises(RuntimeError):
        reg.gate("nvidia", Sensitivity.PUBLIC)
    reg2 = ProviderRegistry(settings={
        "router.cloudflare_account_id": "acct-test"})
    reg2.privacy_allows = lambda pid, sens: False
    error, privacy = reg2.gate("nvidia", Sensitivity.PUBLIC)
    assert error is None and privacy is False
