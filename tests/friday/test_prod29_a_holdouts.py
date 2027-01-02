"""prod29-a holdouts: boot/state audit, next ring.

Reproduced on 627a565c first:
(1) Linked scheduler brain.db degraded to a RANDOM
    recovered sibling each boot: jobs written in one
    boot were lost on the next and siblings
    accumulated forever.
(2) Hardlinked profile.toml imported a foreign
    identity silently (doctor included); only the
    symlink form refused.
(3) Linked deferred-toast queue wedged
    quarantine-failed forever; held toasts were lost
    on restart. (suite66-b: the heal this shipped
    broke exactly-once claim semantics and imported
    foreign held toasts, so a link to a regular queue
    fails closed again, honestly in-memory only; the
    audit trail likewise. The ledger heal stands.)
(4) Linked task ledger / head anchor wedged every
    append forever with no boot notice.
(5) Emoji/astral-heavy BOM-less UTF-16/32 state text
    quarantined (the 1% astral cap).
(6) cp1252 and double/mismatched-BOM profile
    quarantined or misdecoded.
(7) Ledger anchor mismatch booted silent while every
    append refused; memory rows carrying NUL/ANSI
    controls loaded clean.

Plus unseen neighbours: recovered sibling itself
linked, mid-run toast link swap, audit-trail link,
prefix anchor still passing, real panel+kernel
offline boot twice over the combined damage, and a
hard-killed child whose heal/job/ledger land and
whose linked toast queue stays refused
exactly once. Synthetic tmp data only; voice off
(TinyASR-only, no whisper), no PC, no sends, no
secrets.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _symlink(src, dst):
    try:
        os.symlink(src, dst)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")


def _hardlink(src, dst):
    try:
        os.link(src, dst)
    except (OSError, NotImplementedError):
        pytest.skip("hardlinks unavailable")


def _link(kind, src, dst):
    if kind == "symlink":
        _symlink(src, dst)
    else:
        _hardlink(src, dst)


_EMOJI = "\U0001F600" * 300


# -- (1) linked scheduler: deterministic recovered sibling --

def _scheduler(folder, ran=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    gate = ProfileGate(Profile(
        user_name="T", autonomy_preset="limitless"))
    return Scheduler(
        folder, gate,
        runner=lambda job: (
            ran.append(job.goal)
            if ran is not None else None)
        or {"status": "done"},
        clock=lambda: 1700000000.0)


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_scheduler_recovered_sibling_reused(
        tmp_path, kind):
    from friday.brain.scheduler import Job
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    sched = _scheduler(foreign)
    sched.create(Job(goal="foreign", kind="once",
                     run_at=1700000010))
    sched.close()
    folder = tmp_path / "linked"
    folder.mkdir()
    _link(kind, foreign / "brain.db", folder / "brain.db")
    for boot in (1, 2):
        sched = _scheduler(folder)
        try:
            if boot == 1:
                sched.create(Job(
                    goal="mine", kind="once",
                    run_at=1700000010))
            assert [job.goal for job in sched.list()] \
                == ["mine"]
            assert sched.quarantined == "unmovable"
            assert "brain.recovered.db" in sched.recovered
        finally:
            sched.close()
        assert sorted(
            path.name for path in folder.glob("*.db")) \
            == ["brain.db", "brain.recovered.db"]
    ran = []
    sched = _scheduler(folder, ran)
    try:
        outcomes = sched.run_due(1700000100.0)
        assert [o.get("status") for o in outcomes] \
            == ["done"]
        assert ran == ["mine"]
        assert sched.run_due(1700000100.0) == []
    finally:
        sched.close()
    ran = []
    sched = _scheduler(folder, ran)
    try:
        assert sched.run_due(1700000100.0) == []
        assert ran == []
    finally:
        sched.close()
    # Foreign bytes untouched (opening it directly
    # would itself see the hardlink alias in the
    # hardlink shape, so judge the bytes).
    assert b"foreign" in (
        foreign / "brain.db").read_bytes()
    assert b"mine" not in (
        foreign / "brain.db").read_bytes()


def test_recovered_sibling_itself_linked_steps_once(
        tmp_path):
    from friday.brain.scheduler import Job
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    sched = _scheduler(foreign)
    sched.create(Job(goal="foreign", kind="once",
                     run_at=1700000010))
    sched.close()
    folder = tmp_path / "linked"
    folder.mkdir()
    _symlink(foreign / "brain.db", folder / "brain.db")
    _symlink(foreign / "brain.db",
             folder / "brain.recovered.db")
    for boot in (1, 2):
        sched = _scheduler(folder)
        try:
            if boot == 1:
                sched.create(Job(
                    goal="mine", kind="once",
                    run_at=1700000010))
            assert [job.goal for job in sched.list()] \
                == ["mine"]
            assert "brain.recovered-2.db" \
                in sched.recovered
        finally:
            sched.close()
    assert sorted(
        path.name for path in folder.glob("*.db")) == [
            "brain.db", "brain.recovered-2.db",
            "brain.recovered.db"]
    sched = _scheduler(foreign)
    try:
        assert [job.goal for job in sched.list()] \
            == ["foreign"]
    finally:
        sched.close()


# -- (2) hardlinked profile.toml refuses like a symlink --

def _saved_profile(tmp_path, name="Hal"):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name=name,
                       autonomy_preset="limitless"))
    return root, store.profile_dir(name) / "profile.toml"


def _profile_store(root):
    from friday.profile.store import ProfileStore
    return ProfileStore(root)


def test_hardlinked_profile_refused_and_doctor_sees_it(
        tmp_path):
    from friday.hardening.doctor import _profile_facts
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root, toml = _saved_profile(tmp_path)
    original = toml.read_text(encoding="utf-8")
    outside = tmp_path / "outside.toml"
    outside.write_text(
        original.replace('"Hal"', '"Foreign"'),
        encoding="utf-8")
    toml.unlink()
    _hardlink(outside, toml)
    with pytest.raises(ValueError, match="hardlink"):
        ProfileStore(root).load("hal")
    facts = _profile_facts(toml.parent)
    notices = facts.get("install", {}).get(
        "degraded_notices", [])
    assert any("hardlinked" in note for note in notices)
    assert not facts.get("toggles")
    store = ProfileStore(root)
    kept = store.quarantine_folder(toml.parent.name)
    assert kept is not None and kept.exists()
    store.save_folder(toml.parent.name, Profile(
        user_name="hal", settings={"onboarded": False}))
    assert ProfileStore(root).load("hal").user_name \
        == "hal"
    assert outside.read_text(encoding="utf-8") \
        == original.replace('"Hal"', '"Foreign"')
    assert len(list(toml.parent.glob(
        "profile.toml.corrupt-*"))) == 1


# -- (3) linked toast queue fails closed (suite66-b) --

def _toast_lane(queue, paused=True, sent=None):
    from friday.toast import ToastLane
    return ToastLane(
        queue_path=queue, platform="linux",
        enabled_fn=lambda: True,
        paused_fn=lambda: paused,
        backend=(lambda title, body, app_id:
                 sent.append(title) or (True, "ok"))
        if sent is not None else None)


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_toast_queue_fails_closed(tmp_path, kind):
    queue = tmp_path / "deferred-toasts.json"
    outside = tmp_path / "outside.json"
    outside_text = json.dumps({
        "version": 1,
        "entries": [["foreign", "x"]], "overflow": 0})
    outside.write_text(outside_text, encoding="utf-8")
    _link(kind, outside, queue)
    lane = _toast_lane(queue)
    if kind == "symlink":
        # Never read through the link: the foreign held
        # toast is not imported, the link is not moved,
        # and the refusal is visible at boot.
        assert lane.deferred_count == 0
        assert "was a link" in lane.persistence_error
        assert lane._queue_quarantine_failed is True
    else:
        # A hardlinked queue is readable (the durable
        # copy a claim must not resurrect) but no
        # persist/claim may land through the alias.
        assert lane.deferred_count == 1
        assert "in memory only" in lane.persistence_error
    assert outside.read_text(encoding="utf-8") \
        == outside_text
    result = lane.send("new title", "new body")
    assert result.status == "deferred"
    assert "in memory only" in result.detail
    # Restart: nothing new was persisted through the
    # alias, nothing was quarantined aside, and the
    # outside file stands byte-identical.
    again = _toast_lane(queue)
    assert again.deferred_count == (
        0 if kind == "symlink" else 1)
    assert not list(tmp_path.glob(
        "deferred-toasts.json.corrupt-*"))
    assert outside.read_text(encoding="utf-8") \
        == outside_text
    if kind == "symlink":
        assert queue.is_symlink()


def test_toast_midrun_link_swap_keeps_held_in_memory(
        tmp_path):
    queue = tmp_path / "deferred-toasts.json"
    lane = _toast_lane(queue)
    assert lane.send("held", "body").status == "deferred"
    assert lane.deferred_count == 1
    outside = tmp_path / "outside.json"
    outside_text = json.dumps({
        "version": 1,
        "entries": [["foreign", "x"]], "overflow": 0})
    outside.write_text(outside_text, encoding="utf-8")
    queue.unlink()
    _symlink(outside, queue)
    # The swap is refused, not healed: held + second
    # stay in memory (honestly reported), the foreign
    # entry is never imported, target untouched.
    result = lane.send("second", "body")
    assert result.status == "deferred"
    assert "in memory only" in result.detail
    assert lane.deferred_count == 2
    assert outside.read_text(encoding="utf-8") \
        == outside_text
    again = _toast_lane(queue)
    assert again.deferred_count == 0
    assert "was a link" in again.persistence_error
    assert queue.is_symlink()


# -- (4) linked ledger/anchor heals exactly once --

@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_ledger_heals(tmp_path, kind):
    from friday.mechanisms import TaskLedger
    outside = tmp_path / "outside.jsonl"
    foreign = TaskLedger(outside)
    foreign.record("foreign", "done", "x")
    path = tmp_path / "ledger.jsonl"
    _link(kind, outside, path)
    ledger = TaskLedger(path)
    assert "not a regular file" in ledger.recovered
    assert ledger.verify() is True
    assert ledger.entries() == []
    ledger.record("mine", "done", "x")
    assert TaskLedger(path).verify() is True
    assert len(TaskLedger(path).entries()) == 1
    assert TaskLedger(path).recovered == ""
    assert len(list(tmp_path.glob(
        "ledger.jsonl.corrupt-*"))) == 1
    # Foreign bytes untouched (see scheduler note on
    # judging hardlink aliases by bytes).
    assert b'"foreign"' in outside.read_bytes()
    assert b'"mine"' not in outside.read_bytes()


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_ledger_anchor_heals(tmp_path, kind):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done", "x")
    anchor = Path(str(path) + ".head.json")
    original = anchor.read_bytes()
    anchor.unlink()
    outside = tmp_path / "outside-anchor.json"
    outside.write_bytes(original)
    _link(kind, outside, anchor)
    ledger = TaskLedger(path)
    assert "head anchor was not a regular file" \
        in ledger.recovered
    assert ledger.verify() is True
    assert len(ledger.entries()) == 1
    ledger.record("mine", "done", "x")
    assert TaskLedger(path).verify() is True
    assert len(TaskLedger(path).entries()) == 2
    assert outside.read_bytes() == original
    assert TaskLedger(path).recovered == ""
    assert len(list(tmp_path.glob(
        "ledger.jsonl.head.json.corrupt-*"))) == 1


def test_linked_audit_trail_fails_closed(tmp_path):
    # suite66-b: the audit trail is integrity
    # evidence -- a link to a regular trail is never
    # healed aside into a silent empty restart.
    from friday.repair.core import AuditTrail
    outside = tmp_path / "outside.jsonl"
    AuditTrail(outside).record("foreign")
    before = outside.read_bytes()
    path = tmp_path / "audit.jsonl"
    _symlink(outside, path)
    trail = AuditTrail(path)
    assert trail.recovered == ""
    assert trail.verify() is False
    assert trail.entries() == [{"event": "corrupt_line"}]
    with pytest.raises(ValueError):
        trail.record("mine")
    assert path.is_symlink()
    assert outside.read_bytes() == before
    assert AuditTrail(outside).verify() is True
    assert not list(tmp_path.glob("audit.jsonl.corrupt-*"))
    # Removing the link restores a clean own path.
    path.unlink()
    AuditTrail(path).record("mine")
    assert AuditTrail(path).verify() is True


# -- (5) emoji/astral BOM-less UTF-16/32 salvage --

@pytest.mark.parametrize("codec", [
    "utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be",
    "utf-16", "utf-32"])
def test_decode_emoji_heavy_bomless(codec):
    from friday.bounded_io import decode_state_text
    profile = ('[identity]\nuser_name = "' + _EMOJI
               + '"\nautonomy_preset = "limitless"\n')
    assert decode_state_text(profile.encode(codec)) \
        == profile
    memory = ('[{"content": "' + _EMOJI
              + '", "tier": "working"}]')
    assert decode_state_text(memory.encode(codec)) \
        == memory


def test_emoji_profile_and_memory_boot(tmp_path):
    from friday.memory.stores import JSONFileStore
    from friday.profile.store import ProfileStore
    root, toml = _saved_profile(tmp_path)
    text = toml.read_text(encoding="utf-8").replace(
        '"Hal"', '"' + _EMOJI + '"')
    toml.write_bytes(text.encode("utf-16-le"))
    for _boot in (1, 2):
        loaded = ProfileStore(root).load(toml.parent.name)
        assert loaded.user_name == _EMOJI
    assert not list(toml.parent.glob(
        "profile.toml.corrupt-*"))
    mem = tmp_path / "mem.json"
    mem.write_bytes(json.dumps(
        [{"content": _EMOJI, "tier": "working"}],
        ensure_ascii=False).encode("utf-32-be"))
    store = JSONFileStore(str(mem))
    assert [entry.content for entry in store._entries] \
        == [_EMOJI]
    assert store.quarantined is None


def test_decode_binary_still_fails_closed():
    from friday.bounded_io import decode_state_text
    rng = random.Random(29)
    for _trial in range(50):
        raw = bytes(rng.randrange(256) for _ in range(512))
        with pytest.raises(UnicodeDecodeError):
            decode_state_text(raw)
    for raw in (b'{"a": "\x93\x94", "b": 1}\x01\x02',
                b"\x93\x94\x95" * 50,
                # Lying BOM over plain text stays
                # undecodable; mismatched-BOM salvage
                # is structured state text only.
                b"\xff\xfe budget",
                bytes(range(256)) * 2):
        with pytest.raises(UnicodeDecodeError):
            decode_state_text(raw)


# -- (6) cp1252 + double/mismatched BOM salvage --

_CP1252_PROFILE = (
    '[identity]\nuser_name = "caf\u00e9 \u201cHal\u201d"\n'
    'autonomy_preset = "limitless"\n')


def test_cp1252_profile_boots(tmp_path):
    from friday.profile.store import ProfileStore
    root, toml = _saved_profile(tmp_path)
    text = toml.read_text(encoding="utf-8").replace(
        '"Hal"', '"caf\u00e9 \u201cHal\u201d"')
    toml.write_bytes(text.encode("cp1252"))
    for _boot in (1, 2):
        loaded = ProfileStore(root).load(toml.parent.name)
        assert loaded.user_name == "caf\u00e9 \u201cHal\u201d"
        assert loaded.autonomy_preset == "limitless"
    assert not list(toml.parent.glob(
        "profile.toml.corrupt-*"))


def test_cp1252_toast_memory_ledger(tmp_path):
    from friday.mechanisms import TaskLedger
    from friday.memory.stores import JSONFileStore
    queue = tmp_path / "deferred-toasts.json"
    queue.write_bytes(json.dumps({
        "version": 1,
        "entries": [["caf\u00e9", "\u201chi\u201d"]],
        "overflow": 0}, ensure_ascii=False).encode("cp1252"))
    lane = _toast_lane(queue)
    assert lane.deferred_count == 1
    assert lane.persistence_error == ""
    mem = tmp_path / "mem.json"
    mem.write_bytes(json.dumps(
        [{"content": "caf\u00e9 \u201chi\u201d",
          "tier": "working"}],
        ensure_ascii=False).encode("cp1252"))
    store = JSONFileStore(str(mem))
    assert [entry.content for entry in store._entries] \
        == ["caf\u00e9 \u201chi\u201d"]
    assert store.quarantined is None
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done", "caf\u00e9")
    # Literal accent byte, not the JSON \\u escape the
    # writer emits: that is the cp1252 restore shape.
    path.write_bytes(path.read_text(
        encoding="utf-8").replace(
            "\\u00e9", "\u00e9").encode("cp1252"))
    ledger = TaskLedger(path)
    assert "non-UTF-8" in ledger.recovered
    assert ledger.verify() is True
    ledger.record("mine", "done", "x")
    assert TaskLedger(path).verify() is True


@pytest.mark.parametrize("raw", [
    b"\xef\xbb\xbf\xef\xbb\xbf"
    + _CP1252_PROFILE.encode("utf-8"),
    b"\xef\xbb\xbf"
    + _CP1252_PROFILE.encode("utf-16-le"),
    b"\xff\xfe" + _CP1252_PROFILE.encode("utf-8"),
    b"\xff\xfe" + _CP1252_PROFILE.encode("cp1252"),
    b"\xff\xfe\x00\x00"
    + _CP1252_PROFILE.encode("utf-16-be"),
    b"\xfe\xff\xfe\xff"
    + _CP1252_PROFILE.encode("utf-16-be"),
    b"\xef\xbb\xbf\xff\xfe"
    + _CP1252_PROFILE.encode("utf-16-le"),
])
def test_double_and_mismatched_bom_profile(raw):
    from friday.bounded_io import loads_state_toml
    data = loads_state_toml(raw)
    assert data["identity"]["user_name"] \
        == "caf\u00e9 \u201cHal\u201d"


def test_bom_only_and_correct_bom_unchanged():
    from friday.bounded_io import decode_state_text
    assert decode_state_text(b"\xef\xbb\xbf") == ""
    assert decode_state_text(b"\xff\xfe") == ""
    text = '{"a": 1}\n'
    assert decode_state_text(text.encode("utf-16")) == text
    assert decode_state_text(text.encode("utf-32")) == text
    assert decode_state_text(
        b"\xef\xbb\xbf" + text.encode("utf-8")) == text


# -- (7) anchor mismatch notice; memory controls --

@pytest.mark.parametrize("anchor_data", [
    {"count": 10 ** 9, "head": "x"},
    {"count": 0, "head": "x"},
    {"count": 1, "head": "foreign-head"},
    {"count": 5, "head": "x"},
])
def test_ledger_anchor_mismatch_boot_notice(
        tmp_path, anchor_data):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done", "x")
    anchor = Path(str(path) + ".head.json")
    anchor.write_text(json.dumps(anchor_data),
                      encoding="utf-8")
    ledger = TaskLedger(path)
    assert "head anchor does not match" in ledger.recovered
    assert ledger.verify() is False
    with pytest.raises(ValueError):
        ledger.record("mine", "done", "x")


def test_ledger_prefix_anchor_still_passes(tmp_path):
    from friday.atomic_io import write_chain_anchor
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    first = ledger.record("t1", "done", "x")
    ledger.record("t2", "done", "x")
    write_chain_anchor(path, 1, first["hash"])
    ledger = TaskLedger(path)
    assert "does not match" not in ledger.recovered
    assert ledger.verify() is True
    ledger.record("t3", "done", "x")
    assert TaskLedger(path).verify() is True


def test_memory_nul_ansi_rows_cleaned_and_healed(tmp_path):
    from friday.memory.interfaces import (
        MemoryEntry, MemoryTier)
    from friday.memory.stores import JSONFileStore
    path = tmp_path / "mem.json"
    path.write_bytes(
        b'[{"content":"a\\u0000b\\u001b[31mred",'
        b'"tier":"working","tags":["x\\u0007y"],'
        b'"metadata":{"k":"v\\u0085w"}},'
        b'{"content":"good","tier":"working"}]')
    store = JSONFileStore(str(path))
    contents = [entry.content for entry in store._entries]
    assert contents == ["a b [31mred", "good"]
    assert store._entries[0].tags == ["x y"]
    assert store._entries[0].metadata == {"k": "v w"}
    assert store.quarantine_kind == "copy"
    assert len(list(tmp_path.glob(
        "mem.json.corrupt-*"))) == 1
    again = JSONFileStore(str(path))
    assert [entry.content for entry in again._entries] \
        == contents
    assert again.quarantined is None
    assert len(list(tmp_path.glob(
        "mem.json.corrupt-*"))) == 1
    store.store(MemoryEntry(
        content="live\x00\x1b[31m",
        tier=MemoryTier.WORKING))
    reloaded = JSONFileStore(str(path))
    assert all(
        "\x00" not in entry.content
        and "\x1b" not in entry.content
        for entry in reloaded._entries)


# -- neighbours: panel+kernel offline, hard-kill, voice --

def test_panel_kernel_offline_boot_twice_combined_damage(
        tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.api.server import _build_kernel
    root, toml = _saved_profile(tmp_path)
    folder = toml.parent
    original = toml.read_text(encoding="utf-8")
    panel = PanelState(store=_profile_store(root))
    panel.persist_inbox()
    panel.close()
    outside = tmp_path / "outside.toml"
    outside.write_text(
        original.replace('"Hal"', '"Foreign"'),
        encoding="utf-8")
    toml.unlink()
    _hardlink(outside, toml)
    queue = folder / "deferred-toasts.json"
    if queue.exists():
        queue.unlink()
    outside_queue = tmp_path / "outside.json"
    outside_queue.write_text(json.dumps({
        "version": 1,
        "entries": [["foreign", "x"]], "overflow": 0}),
        encoding="utf-8")
    _symlink(outside_queue, queue)
    ledger_path = folder / "task-ledger.jsonl"
    if ledger_path.exists():
        ledger_path.unlink()
    outside_ledger = tmp_path / "outside.jsonl"
    outside_ledger.write_text(
        '{"task": "foreign"}\n', encoding="utf-8")
    _symlink(outside_ledger, ledger_path)
    db = folder / "brain.db"
    outside_db = tmp_path / "foreign.db"
    outside_db.write_bytes(db.read_bytes())
    db.unlink()
    _symlink(outside_db, db)
    for boot in (1, 2):
        panel = PanelState(store=_profile_store(root))
        kernel = None
        try:
            kernel = _build_kernel(panel, panel.memory)
            assert kernel.health().get("status") == "ok"
            assert panel.profile.user_name != "Foreign"
            assert panel.profile.is_enabled(
                "voice_listening") is False
            notices = panel.degraded_notices
            if boot == 1:
                assert any("hardlink" in note
                           for note in notices)
                assert any("toast queue was a link"
                           in note for note in notices)
                assert any("task ledger was not a "
                           "regular file" in note
                           for note in notices)
            assert any("brain.recovered.db" in note
                       for note in notices)
            assert panel.doctor_view().get("status") \
                == "warn"
        finally:
            if kernel is not None:
                kernel.shutdown()
            panel.close()
    assert len(list(folder.glob(
        "profile.toml.corrupt-*"))) == 1
    # Linked toast queue stands refused, not healed
    # aside (suite66-b); its notice asserted above.
    assert list(folder.glob(
        "deferred-toasts.json.corrupt-*")) == []
    assert queue.is_symlink()
    assert len(list(folder.glob(
        "task-ledger.jsonl.corrupt-*"))) == 1
    assert (folder / "brain.recovered.db").exists()
    assert not list(folder.glob("brain.recovered-*.db"))
    assert "whisper" not in sys.modules


def test_hard_kill_heal_job_ledger_once_toast_refused(
        tmp_path):
    if os.name != "posix":
        pytest.skip("hard-kill shape is POSIX")
    from friday.brain.scheduler import Job
    folder = tmp_path / "profile"
    folder.mkdir()
    outside_queue = tmp_path / "outside.json"
    outside_queue.write_text(json.dumps({
        "version": 1,
        "entries": [["foreign", "x"]], "overflow": 0}),
        encoding="utf-8")
    _symlink(outside_queue,
             folder / "deferred-toasts.json")
    outside_ledger = tmp_path / "outside.jsonl"
    outside_ledger.write_text(
        '{"task": "foreign"}\n', encoding="utf-8")
    _symlink(outside_ledger, folder / "task-ledger.jsonl")
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    sched = _scheduler(foreign)
    sched.create(Job(goal="foreign", kind="once",
                     run_at=1700000010))
    sched.close()
    _symlink(foreign / "brain.db", folder / "brain.db")
    repo = Path(__file__).resolve().parents[2]
    child = (
        "import os, signal, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from pathlib import Path\n"
        "folder = Path(sys.argv[2])\n"
        "from friday.toast import ToastLane\n"
        "lane = ToastLane(queue_path=folder / "
        "'deferred-toasts.json', platform='linux', "
        "enabled_fn=lambda: True, "
        "paused_fn=lambda: True)\n"
        "assert lane.send('held', 'body').status "
        "== 'deferred'\n"
        "from friday.mechanisms import TaskLedger\n"
        "TaskLedger(folder / 'task-ledger.jsonl')"
        ".record('mine', 'done', 'x')\n"
        "from friday.brain.scheduler import Job, Scheduler\n"
        "from friday.profile import ProfileGate\n"
        "from friday.profile.model import Profile\n"
        "gate = ProfileGate(Profile(user_name='T', "
        "autonomy_preset='limitless'))\n"
        "sched = Scheduler(folder, gate, "
        "runner=lambda job: {'status': 'done'}, "
        "clock=lambda: 1700000000.0)\n"
        "sched.create(Job(goal='mine', kind='once', "
        "run_at=1700000010))\n"
        "sys.stdout.flush()\n"
        "os.kill(os.getpid(), signal.SIGKILL)\n")
    env = dict(os.environ)
    env.update({
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL": "1",
        "JARVIS_DRY_RUN": "1",
        "JARVIS_NO_SURFACE": "1",
        "JARVIS_DISABLE_VOICE_AUTOSTART": "1",
    })
    proc = subprocess.run(
        [sys.executable, "-c", child, str(repo),
         str(folder)],
        env=env, capture_output=True, text=True,
        encoding="utf-8", timeout=120)
    assert proc.returncode == -9, proc.stderr[-2000:]
    assert list(folder.glob(
        "deferred-toasts.json.corrupt-*")) == []
    assert len(list(folder.glob(
        "task-ledger.jsonl.corrupt-*"))) == 1
    assert sorted(
        path.name for path in folder.glob("*.db")) \
        == ["brain.db", "brain.recovered.db"]
    # The linked queue was refused in the child too:
    # its in-memory held toast died with the kill
    # (honestly reported there), the foreign entry
    # was never imported, and nothing resurrects.
    sent = []
    lane = _toast_lane(
        folder / "deferred-toasts.json",
        paused=False, sent=sent)
    assert lane.deferred_count == 0
    assert "was a link" in lane.persistence_error
    assert lane.flush_deferred() == []
    assert sent == []
    from friday.mechanisms import TaskLedger
    ledger = TaskLedger(folder / "task-ledger.jsonl")
    assert ledger.verify() is True
    assert len(ledger.entries()) == 1
    ran = []
    sched = _scheduler(folder, ran)
    try:
        assert [job.goal for job in sched.list()] \
            == ["mine"]
        outcomes = sched.run_due(1700000100.0)
        assert [o.get("status") for o in outcomes] \
            == ["done"]
        assert ran == ["mine"]
        assert sched.run_due(1700000100.0) == []
    finally:
        sched.close()


def test_voice_off_tinyasr_only_no_whisper():
    voice_dir = Path(__file__).resolve().parents[2] \
        / "friday" / "voice"
    sources = sorted(voice_dir.glob("*.py"))
    assert sources
    combined = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sources)
    assert "whisper" not in combined.lower()
    assert (voice_dir / "tinyasr.py").exists()
    assert "whisper" not in sys.modules
