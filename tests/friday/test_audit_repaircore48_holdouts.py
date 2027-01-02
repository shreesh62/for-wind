"""audit-fixes48 repaircore48 holdouts: daemon-log chunk
overlap prose secrets, secret variants, contradictory
verdicts, canonical events/checkpoints, linked records,
backup/restore and approval-binding residuals."""
import hashlib
import json
import os

import pytest


def _pad_to_boundary(prefix, tail, after):
    """tail ends exactly at the 512-char chunk boundary."""
    return prefix + "y" * (512 - len(prefix) - len(tail)) \
        + tail + after


_A = "password is alpha123 "


# ---------------------------------------------------------- logs chunk overlap
def test_log_chunk_overlap_label_at_boundary():
    from friday.daemon.logs import redact
    text = _pad_to_boundary(
        _A, " password",
        " is sunshine99 and more benign padding words follow")
    out = redact(text)
    assert "sunshine99" not in out
    assert "alpha123" not in out


def test_log_chunk_overlap_split_label():
    from friday.daemon.logs import redact
    text = _pad_to_boundary(
        _A, " passwo",
        "rd is moonlight77 and more benign padding words")
    assert "moonlight77" not in redact(text)


def test_log_chunk_overlap_partial_value():
    from friday.daemon.logs import redact
    text = _pad_to_boundary(
        _A, " password is su",
        "nshine88 and more benign padding words follow here")
    out = redact(text)
    assert "nshine88" not in out
    assert "sunshine88" not in out


def test_log_chunk_overlap_reverse_and_quoted_and_key():
    from friday.daemon.logs import redact
    cases = [
        _pad_to_boundary(
            _A, " moonlight77 is my passwo",
            "rd and more benign padding words follow here"),
        _pad_to_boundary(
            _A, ' password is "correct horse',
            ' battery staple" and more benign padding words'),
        _pad_to_boundary(
            _A, " wifi key",
            " is sunshine99 and more benign padding words"),
        _pad_to_boundary(
            _A, " otp is 4 8",
            " 2 1 9 0 and more benign padding words follow"),
    ]
    for text in cases:
        out = redact(text)
        for secret in ("moonlight77", "correct", "horse",
                       "battery", "staple", "sunshine99",
                       "4 8 2 1", "9 0"):
            assert secret not in out, (secret, out[-160:])


def test_log_trigger_dense_huge_line_no_leak():
    from friday.daemon.logs import redact
    text = ("password is sunshine99 and some benign "
            "words here. " * 6000)[:262144]
    assert "sunshine99" not in redact(text)
    benign = "the quick brown fox jumps over the lazy dog. " * 100
    assert redact(benign) == benign


def test_log_strong_only_labels_trigger():
    from friday.daemon.logs import redact
    for text, secret in (
            ("pwd is sunshine99", "sunshine99"),
            ("one-time code 123456", "123456"),
            ("sign-in code 123456", "123456"),
            ("peeche wala code 123", "123")):
        assert secret not in redact(text), text


def test_log_assignment_filler_not_value():
    from friday.daemon.logs import redact
    assert "sunshine99" not in redact("password: is sunshine99")
    assert "sunshine99" not in redact("password: the sunshine99")
    assert "sunshine99" not in redact(
        "password: is my sunshine99")
    assert "abc123456" not in redact("xtoken: is abc123456")
    # Benign state after the copula stays usable.
    assert redact("password: is important") == \
        "password: is important"


# ---------------------------------------------------------- secrets variants
def test_secret_grouped_digit_codes():
    from friday.secrets_text import contains_secret, redact
    for text in ("otp 123 456", "pin 48 21", "cvv 12 3",
                 "auth code 123 456"):
        assert contains_secret(text), text
        assert not any(c.isdigit() for c in redact(text)), text
    # Postal pin code, grouped or plain, stays usable.
    assert not contains_secret("pin code 411 001")
    assert redact("pin code 411 001") == "pin code 411 001"
    assert not contains_secret("pin code 411001")


def test_secret_iban_and_account_grouped():
    from friday.secrets_text import contains_secret, redact
    for text in ("iban is DE89370400440532013000",
                 "iban: DE89 3704 0044 0532 0130 00",
                 "account 1234 5678 9012 3456"):
        assert contains_secret(text), text
        out = redact(text)
        assert "DE89" not in out and "0130" not in out
        assert "3456" not in out


def test_secret_are_and_plural_labels():
    from friday.secrets_text import contains_secret, redact
    for text in ("credentials are sunshine99",
                 "password are sunshine99",
                 "passwords are sunshine99",
                 "tokens are abc123456",
                 "secrets are sunshine99",
                 "sessions are abc123456"):
        assert contains_secret(text), text
        assert "sunshine99" not in redact(text)
        assert "abc123456" not in redact(text)
    assert not contains_secret("passwords are important")
    assert not contains_secret("tokens are expired")


def test_secret_compound_assignments():
    from friday.secrets_text import contains_secret, redact
    for text in ("xtoken=abc123456", "mytoken=abc123456",
                 "token2=abc123456", "password2=sunshine99",
                 "cookie_value=abc123456",
                 "apiKeyValue=abc123456"):
        assert contains_secret(text), text
        assert "abc123456" not in redact(text)
        assert "sunshine99" not in redact(text)
    for text, secret in (
            ("Authorization: HMAC abcdef123456", "abcdef"),
            ("Authorization: Basic dXNlcjpwYXNz", "dXNl"),
            ("token: Bearer abcdef123456", "abcdef"),
            ("xtoken: is abc123456", "abc123456")):
        assert secret not in redact(text), text
    for benign in ("token_count=5", "password_length=12",
                   "secretary=alice", "tokenizer=bert",
                   "author=shreesh"):
        assert not contains_secret(benign), benign
        assert redact(benign) == benign


def test_secret_unicode_hidden_labels():
    from friday.daemon.logs import redact as log_redact
    from friday.secrets_text import contains_secret, redact
    for text in ("pass\u200bword is sunshine99",
                 "\uff50\uff41\uff53\uff53\uff57\uff4f\uff52"
                 "\uff44 is sunshine99",
                 "p\u0430ssword is sunshine99"):
        assert contains_secret(text), repr(text)
        assert "sunshine99" not in redact(text)
        assert "sunshine99" not in log_redact(text)
    # Benign fullwidth text is not rewritten.
    benign = "\uff48\uff45\uff4c\uff4c\uff4f"
    assert not contains_secret(benign)
    assert redact(benign) == benign


def test_redact_obj_key_collision_not_overwritten():
    from friday.secrets_text import redact_obj
    out = redact_obj({"password is abc123": 1,
                      "password is xyz789": 2})
    assert sorted(out.values()) == [1, 2]
    assert len(out) == 2


# ---------------------------------------------------------- verdicts
def test_bus_failed_beside_ok_not_delivered():
    from friday.events.bus import EventBus
    from friday.events.event import make_event
    bus = EventBus()
    bus.subscribe("*", lambda e: {"ok": True, "failed": True})
    assert bus.publish(make_event("x.y", "s", 1)) == 0

    class Verdict:
        ok = True
        exit_code = 1.0
    bus2 = EventBus()
    bus2.subscribe("*", lambda e: Verdict())
    assert bus2.publish(make_event("x.y", "s", 1)) == 0


def test_sqlite_init_object_and_failed_verdicts():
    from friday.sqlite_guard import _init_failed

    class Verdict:
        ok = False
    assert _init_failed(Verdict()) is True
    assert _init_failed({"failed": True}) is True
    assert _init_failed({"status": "queued"}) is True
    assert _init_failed({"ok": True}) is False
    assert _init_failed(None) is False


def test_recovery_contradictory_satisfied_recovers():
    from friday.recovery.engine import RecoveryEngine
    engine = RecoveryEngine()
    published = []

    class Kernel:
        def subscribe(self, *_a):
            pass

        def health(self):
            return {"tick": 1}

        def publish_event(self, event):
            published.append(event)
            return 1
    engine.attach(Kernel())

    class Event:
        event_type = "verification.completed"
        payload = {"satisfied": True, "error": "boom",
                   "goal_id": "g1", "requirement": "x"}
    engine._on_verification(Event())
    assert len(published) == 1


def test_recovery_undelivered_proposal_reported():
    from friday.recovery.engine import RecoveryEngine
    engine = RecoveryEngine()

    class Kernel:
        def subscribe(self, *_a):
            pass

        def health(self):
            return {"tick": 1}

        def publish_event(self, _event):
            return 0
    engine.attach(Kernel())

    class Event:
        event_type = "verification.completed"
        payload = {"satisfied": False, "goal_id": "g1",
                   "requirement": "x"}
    engine._on_verification(Event())
    assert "not delivered" in engine.last_error


def test_failure_log_contradictory_satisfied_logs():
    from friday.observability.failure_log import (
        FailureLogSubscriber)
    records = []

    class Logger:
        def log(self, *args, **kwargs):
            records.append(args)
    sub = FailureLogSubscriber(logger=Logger())

    class Event:
        event_type = "verification.completed"
        source = "s"
        correlation_id = "c"
        logical_time = 1
        payload = {"satisfied": True, "status": "failed",
                   "requirement": "r"}
    sub._on_event(Event())
    assert len(records) == 1


# ---------------------------------------------------------- events/store
def test_event_surrogate_and_total_payload_bounded():
    from friday.events.event import FrozenDict, make_event
    with pytest.raises(ValueError):
        make_event("x.y", "s", 1, payload={"a": "\ud800bad"})
    with pytest.raises(ValueError):
        make_event("x.y", "s", 1,
                   payload={f"k{i}": "x" * 900_000
                            for i in range(20)})
    assert hash(FrozenDict({"a": float("inf")})) == \
        hash(FrozenDict({"a": float("inf")}))


def test_store_replay_and_checkpoint_linked_refused(tmp_path):
    # suite68-a: prod31-a superseded refuse-forever for
    # the kernel event log (ledger shape; audit/toast
    # still fail closed). A linked log path is refused as
    # a source: it is quarantined aside exactly once with
    # a notice and replay imports none of the foreign
    # rows; checkpoint then mints against the store's own
    # restarted log. Explicit restore through a linked
    # checkpoint still refuses (next test), as does any
    # operation when the heal cannot land
    # (test_suite68_fix_a_holdouts).
    from friday.events.event import make_event
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "ev.jsonl"))
    store.append(make_event("x.y", "s", 1))
    before = (tmp_path / "ev.jsonl").read_bytes()
    link = tmp_path / "link.jsonl"
    link.symlink_to(tmp_path / "ev.jsonl")
    linked = EventStore(str(link))
    assert "not a regular file" in linked.last_recovery
    assert list(linked.replay()) == []
    cp = linked.checkpoint({"x": 1}, 1)
    assert linked.load_checkpoint(cp) == ({"x": 1}, 1)
    hard = tmp_path / "hard.jsonl"
    os.link(tmp_path / "ev.jsonl", hard)
    aliased = EventStore(str(hard))
    assert "not a regular file" in aliased.last_recovery
    assert list(aliased.replay()) == []
    # Foreign log's bytes untouched at its own name. (The
    # quarantined alias is still a hardlink to that inode,
    # so the original name now also reads as linked and
    # would heal aside with its own notice on next use --
    # the shared ledger-shape recovery; history is
    # preserved in the quarantine, never silently lost
    # or imported here.)
    assert (tmp_path / "ev.jsonl").read_bytes() == before
    assert len(list(tmp_path.glob(
        "link.jsonl.corrupt-*"))) == 1
    assert len(list(tmp_path.glob(
        "hard.jsonl.corrupt-*"))) == 1
    assert EventStore(str(link)).last_recovery == ""
    assert EventStore(str(hard)).last_recovery == ""


def test_load_checkpoint_noncanonical_refused(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "ev.jsonl"))
    for body in (
            '{"logical_time": 1, "state": {"x": NaN}}',
            json.dumps({"logical_time": 1,
                        "state": {"big": 10 ** 100}}),
            json.dumps({"logical_time": 1,
                        "state": {"s": "\ud800"}})):
        cp = tmp_path / "cp.json"
        cp.write_text(body, encoding="utf-8")
        with pytest.raises(ValueError):
            store.load_checkpoint(str(cp))
    cp = tmp_path / "cp.json"
    cp.write_text(json.dumps(
        {"logical_time": 1, "state": {"x": 1}}), encoding="utf-8")
    assert store.load_checkpoint(str(cp)) == ({"x": 1}, 1)
    hard = tmp_path / "cph.json"
    os.link(cp, hard)
    with pytest.raises(ValueError):
        store.load_checkpoint(str(hard))


# ---------------------------------------------------------- repair
def test_patch_hash_type_tagged():
    from friday.repair.core import PatchProposal
    assert PatchProposal({"a.py": 123}).patch_hash != \
        PatchProposal({"a.py": ""}).patch_hash
    assert PatchProposal({"a.py": b"x"}).patch_hash != \
        PatchProposal({"a.py": ""}).patch_hash
    assert PatchProposal({1: "x"}).patch_hash != \
        PatchProposal({"1": "x"}).patch_hash
    # Same patch, same hash (approval binding is stable).
    assert PatchProposal({"a.py": "x"}).patch_hash == \
        PatchProposal({"a.py": "x"}).patch_hash


def test_repair_copy_ignore_secret_data_names():
    from friday.repair.core import _IGNORE
    for name in ("secret.json", "passwords.txt", "apikey.txt",
                 "api_key.json", "session.json", "cookies.txt",
                 "seed_phrase.txt", "mnemonic.txt",
                 "wallet.json", "ssh_key", "keystore",
                 "private.json"):
        assert _IGNORE("/x", [name]), name
    assert not _IGNORE("/x", ["normal.py"])


def test_audit_torn_line_and_hardlink(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "a.jsonl"
    trail = AuditTrail(path)
    trail.record("one")
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"event":"torn"')  # crash mid-append
    trail.record("two")
    events = [e.get("event") for e in trail.entries()]
    assert "one" in events and "two" in events
    clean = tmp_path / "clean.jsonl"
    AuditTrail(clean).record("one")
    hard = tmp_path / "hard.jsonl"
    os.link(clean, hard)
    assert AuditTrail(hard).verify() is False
    assert AuditTrail(hard).entries() == [
        {"event": "corrupt_line"}]


def test_audit_nested_key_collision_flagged(tmp_path):
    from friday.repair.core import AuditTrail
    trail = AuditTrail(tmp_path / "a.jsonl")
    entry = trail.record(
        "x", nested={"password is abc123": 1,
                     "password is xyz789": 2})
    assert sorted(entry["nested"].values()) == [1, 2]
    assert entry.get("_truncated") is True


def test_rollback_duplicate_effective_paths_refused(tmp_path):
    from friday.repair.core import RepairPipeline
    source = tmp_path / "src"
    work = tmp_path / "work"
    source.mkdir()
    (source / "A.txt").write_text("orig-A", encoding="utf-8")
    (source / "a.txt").write_text("orig-a", encoding="utf-8")
    snap = work / "snapshots" / "snap1" / "files"
    snap.mkdir(parents=True)
    manifest = {}
    for name, body in (("A.txt", "snap-A"), ("a.txt", "snap-a")):
        (snap / name).write_text(body, encoding="utf-8")
        manifest[name] = {
            "existed": True,
            "sha256": hashlib.sha256(
                body.encode()).hexdigest()}
    (work / "snapshots" / "snap1" / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8")
    # On a case-insensitive filesystem A.txt/a.txt are one
    # file (last write wins in setup); the gate is that the
    # refused rollback leaves whatever is there untouched.
    _before = (source / "A.txt").read_text(encoding="utf-8")
    pipe = RepairPipeline(source, work)
    assert pipe.rollback("snap1") is False
    assert (source / "A.txt").read_text(
        encoding="utf-8") == _before
    if len(list(source.iterdir())) > 1:
        assert (source / "a.txt").read_text(
            encoding="utf-8") == "orig-a"


# ---------------------------------------------------------- hardening
def test_verify_audit_chain_hardlink_refused(tmp_path):
    from friday.hardening.core import verify_audit_chain
    from friday.repair.core import AuditTrail
    path = tmp_path / "a.jsonl"
    AuditTrail(path).record("one")
    assert verify_audit_chain(path)["ok"] is True
    hard = tmp_path / "hard.jsonl"
    os.link(path, hard)
    assert verify_audit_chain(hard)["ok"] is False


def test_controller_killed_unknown_fails_closed(tmp_path):
    from friday.hardening.core import HardeningController

    class Kill:
        tripped = "false"
    view = HardeningController(
        tmp_path, kill=Kill()).status_view()
    assert view["killed"] is True

    class KillOff:
        tripped = False
    view = HardeningController(
        tmp_path, kill=KillOff()).status_view()
    assert view["killed"] is False
