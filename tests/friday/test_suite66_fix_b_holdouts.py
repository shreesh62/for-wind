"""Suite66 lane B holdouts (unseen variations).

Prod29-a linked-state heal defeated the older
fail-closed contracts in three places, and a BOM-
labelled non-ASCII display name read as a lying BOM:

(1) AuditTrail construction healed a symlink/hardlink
    trail aside into a silent empty restart, defeating
    verify()/entries()/record() link refusal. The
    trail is integrity evidence: a link to a regular
    trail/anchor fails closed and removing the alias
    restores the same chain; wrong-type entries
    (directory, broken link) still heal exactly once.
    The task ledger heal is unchanged.
(2) ToastLane healed a linked queue aside and
    imported held entries behind the link, breaking
    exactly-once claim semantics. A symlink queue is
    never read/moved/imported; a hardlinked queue is
    readable but no persist/claim/drop lands through
    the alias. Broken/folder-pointing links still heal.
(3) A short CJK display name in UTF-16 can be
    all-ASCII bytes plain-reading as a punctuation-
    broken token, so decode_state_text called the BOM
    a lie. The label is honoured when the plain
    reading is not word/slug/structured-shaped and
    the labelled reading is all letters/marks; lying
    BOMs over real plain text still refuse.
(4) No coding declarations (hygiene): the prod29-c
    holdouts file carried one.

Synthetic tmp data only; voice off (TinyASR only, no
whisper), no PC, no sends, no secrets.
"""
from __future__ import annotations

import json
import os

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv(
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv(
        "JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR",
                       raising=False)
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


# -- (1) audit trail link boundaries -----------------------

def test_audit_anchor_link_to_regular_fails_closed(
        tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    AuditTrail(path).record("one")
    anchor = tmp_path / "audit.jsonl.head.json"
    original = anchor.read_bytes()
    outside = tmp_path / "outside-anchor.json"
    outside.write_bytes(original)
    anchor.unlink()
    _symlink(outside, anchor)
    trail = AuditTrail(path)
    assert trail.verify() is False
    with pytest.raises((ValueError, OSError)):
        trail.record("two")
    # Nothing moved, nothing written through the link.
    assert anchor.is_symlink()
    assert outside.read_bytes() == original
    assert not list(
        tmp_path.glob("audit.jsonl.head.json.corrupt-*"))
    # Removing the link and restoring the anchor
    # bytes restores the same chain.
    anchor.unlink()
    anchor.write_bytes(original)
    assert AuditTrail(path).verify() is True
    AuditTrail(path).record("two")
    assert AuditTrail(path).verify() is True


def test_audit_hardlinked_anchor_fails_closed(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    AuditTrail(path).record("one")
    anchor = tmp_path / "audit.jsonl.head.json"
    _hardlink(anchor, tmp_path / "anchor-alias.json")
    trail = AuditTrail(path)
    assert trail.verify() is False
    with pytest.raises((ValueError, OSError)):
        trail.record("two")
    (tmp_path / "anchor-alias.json").unlink()
    assert AuditTrail(path).verify() is True


def test_audit_broken_link_still_heals_once(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    _symlink(tmp_path / "missing.jsonl", path)
    trail = AuditTrail(path)
    assert "not a regular file" in trail.recovered
    trail.record("mine")
    assert AuditTrail(path).verify() is True
    assert [e["event"] for e in
            AuditTrail(path).entries()] == ["mine"]
    assert len(list(
        tmp_path.glob("audit.jsonl.corrupt-*"))) == 1
    assert not (tmp_path / "missing.jsonl").exists()


def test_audit_directory_with_linked_anchor_pair(
        tmp_path):
    # Wrong-type chain heals; its anchor (naming the
    # lost chain) moves with it even as a link, and
    # the link target stands untouched.
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    path.mkdir()
    (path / "keep.txt").write_text("keep",
                                   encoding="utf-8")
    outside = tmp_path / "outside-anchor.json"
    outside.write_text('{"count": 3}', encoding="utf-8")
    _symlink(outside,
             tmp_path / "audit.jsonl.head.json")
    trail = AuditTrail(path)
    assert "not a regular file" in trail.recovered
    trail.record("mine")
    assert AuditTrail(path).verify() is True
    assert outside.read_text(encoding="utf-8") == \
        '{"count": 3}'


def test_ledger_link_heal_unchanged(tmp_path):
    # The ledger is not integrity evidence of the same
    # class: prod29-a heal with boot notice stands.
    from friday.mechanisms import TaskLedger
    outside = tmp_path / "outside.jsonl"
    TaskLedger(outside).record("foreign", "done", "x")
    path = tmp_path / "ledger.jsonl"
    _symlink(outside, path)
    ledger = TaskLedger(path)
    assert "not a regular file" in ledger.recovered
    assert ledger.verify() is True
    assert ledger.entries() == []
    ledger.record("mine", "done", "x")
    assert TaskLedger(path).verify() is True
    assert b'"foreign"' in outside.read_bytes()
    assert b'"mine"' not in outside.read_bytes()


# -- (2) toast queue link boundaries -----------------------

def _lane(state, calls, queue_path):
    from friday.toast import ToastLane
    return ToastLane(
        enabled_fn=lambda: state.get("enabled", True),
        paused_fn=lambda: state.get("paused", False),
        backend=lambda t, b, a: calls.append(t)
        or (True, "handed to notification manager"),
        platform="win32", queue_path=queue_path)


def test_toast_symlink_queue_never_imported(tmp_path):
    queue = tmp_path / "q.json"
    outside = tmp_path / "outside.json"
    text = json.dumps({
        "version": 1,
        "entries": [["foreign", "x"]], "overflow": 0})
    outside.write_text(text, encoding="utf-8")
    _symlink(outside, queue)
    calls, state = [], {"paused": False}
    lane = _lane(state, calls, queue)
    assert lane.deferred_count == 0
    assert lane.flush_deferred() == []
    assert calls == []
    assert queue.is_symlink()
    assert outside.read_text(encoding="utf-8") == text
    # Removing the link restores a clean own queue.
    queue.unlink()
    state["paused"] = True
    lane2 = _lane(state, calls, queue)
    assert lane2.send("mine").status == "deferred"
    assert "in memory only" not in \
        lane2.last_result.detail
    state["paused"] = False
    assert [r.status for r in
            lane2.flush_deferred()] == ["submitted"]
    assert calls == ["mine"]


def test_toast_hardlink_alias_claim_and_drop_held(
        tmp_path):
    queue = tmp_path / "q.json"
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, queue)
    assert lane.send("held").status == "deferred"
    _hardlink(queue, tmp_path / "alias.json")
    # Claim cannot land through the alias: stays held,
    # nothing shown, restart does not duplicate.
    state["paused"] = False
    lane2 = _lane(state, calls, queue)
    assert [r.status for r in
            lane2.flush_deferred()] == ["deferred"]
    assert calls == []
    # Toggle-off drop likewise cannot land durably.
    state["enabled"] = False
    lane3 = _lane(state, calls, queue)
    results = lane3.flush_deferred()
    assert [r.status for r in results] == ["disabled"]
    assert "could not be dropped durably" in \
        results[0].detail
    assert lane3.deferred_count == 1
    assert calls == []
    # Alias removed: the same entry shows exactly once.
    (tmp_path / "alias.json").unlink()
    state["enabled"] = True
    lane4 = _lane(state, calls, queue)
    assert [r.status for r in
            lane4.flush_deferred()] == ["submitted"]
    assert calls == ["held"]
    lane5 = _lane(state, calls, queue)
    assert lane5.deferred_count == 0
    assert lane5.flush_deferred() == []
    assert calls == ["held"]


def test_toast_broken_and_dir_links_still_heal(
        tmp_path):
    for shape in ("broken", "linkdir"):
        folder = tmp_path / shape
        folder.mkdir()
        queue = folder / "q.json"
        if shape == "broken":
            _symlink(folder / "missing.json", queue)
        else:
            elsewhere = folder / "elsewhere"
            elsewhere.mkdir()
            (elsewhere / "keep.txt").write_text(
                "keep", encoding="utf-8")
            _symlink(elsewhere, queue)
        calls, state = [], {"paused": True}
        lane = _lane(state, calls, queue)
        assert lane.send("held").status == "deferred"
        assert "in memory only" not in \
            lane.last_result.detail
        state["paused"] = False
        lane2 = _lane(state, calls, queue)
        assert [r.status for r in
                lane2.flush_deferred()] == ["submitted"]
        assert calls == ["held"]
        if shape == "linkdir":
            assert (elsewhere / "keep.txt").read_text(
                encoding="utf-8") == "keep"


def test_toast_corrupt_hardlinked_queue_stands(
        tmp_path):
    queue = tmp_path / "q.json"
    queue.write_text("{corrupt", encoding="utf-8")
    _hardlink(queue, tmp_path / "alias.json")
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, queue)
    assert lane._queue_quarantine_failed is True
    assert lane.send("held").status == "deferred"
    assert "in memory only" in lane.last_result.detail
    # Corrupt bytes and both names stand untouched.
    assert queue.read_text(encoding="utf-8") == "{corrupt"
    assert (tmp_path / "alias.json").read_text(
        encoding="utf-8") == "{corrupt"
    assert not list(tmp_path.glob("q.json.corrupt-*"))


# -- (3) BOM-labelled non-ASCII word decode ----------------

@pytest.mark.parametrize("name", [
    "田中", "山田", "中村", "木村", "田中太郎",
    "山田花子", "李雷", "王小明", "あいう", "한글",
])
@pytest.mark.parametrize("codec", ["utf-16", "utf-32"])
def test_labelled_non_ascii_name_decodes(name, codec):
    from friday.bounded_io import decode_state_text
    assert decode_state_text(name.encode(codec)) == name


def test_labelled_non_ascii_name_be_decodes():
    from friday.bounded_io import decode_state_text
    raw = b"\xfe\xff" + "田中".encode("utf-16-be")
    assert decode_state_text(raw) == "田中"
    raw32 = b"\x00\x00\xfe\xff" + \
        "田中".encode("utf-32-be")
    assert decode_state_text(raw32) == "田中"


@pytest.mark.parametrize("raw", [
    b"\xff\xfe budget",
    b"\xff\xfehello world",
    b"\xff\xfebudgetnote",
    b"\xff\xfebudget",
    b"\xff\xfeabc123",
    b"\xff\xfefolder:bob",
    b"\xff\xfe" + bytes(range(256)) * 2,
])
def test_lying_bom_plain_text_still_refused(raw):
    from friday.bounded_io import decode_state_text
    with pytest.raises(UnicodeDecodeError):
        decode_state_text(raw, salvage_truncated=False)


def test_non_ascii_pointer_resolves_other_names(
        tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    for name in ("中村", "山田花子"):
        root = tmp_path / name
        store = ProfileStore(root)
        created = store.create(Profile(user_name=name))
        (root / "active-profile.txt").write_bytes(
            name.encode("utf-16"))
        assert store.active_profile() == created.name
        assert store.active_pointer_error == ""
        assert not list(
            root.glob("active-profile.txt.corrupt-*"))


# -- (4) hygiene -------------------------------------------

def test_no_coding_declaration_in_prod29_c():
    from pathlib import Path
    path = Path(__file__).with_name(
        "test_prod29_c_holdouts.py")
    first = path.read_text(
        encoding="utf-8").splitlines()[0]
    assert "coding:" not in first
    assert "coding=" not in first
