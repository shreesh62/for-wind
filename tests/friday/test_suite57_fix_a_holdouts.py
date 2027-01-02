"""Suite57 fix lane A holdouts (unseen shapes).

Prod20 quarantine-recovery semantics pinned from the
security side: wrong-type state (folder/FIFO/broken or
folder-pointing link) is quarantined preserved exactly
once with a visible notice and never followed/imported;
a link to a regular ledger/audit/lock still refuses; a
genuinely unpersistable approval still never executes;
an audit swapped wrong-type after pipeline construction
still blocks repair before any patch code runs.
Fakes/tmp only; voice off, dry-run, no PC/network.
"""
from __future__ import annotations

import json
import logging
import os
import stat
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from friday.api.routes.panel import (
    Approval, PanelState, _decide_approval)
from friday.mechanisms import TaskLedger, exact_approval_binding
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)
from friday.repair.core import (
    AuditTrail, PatchProposal, RepairPipeline, TestResult)


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv(
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _quarantined(folder, name):
    return sorted(folder.glob(f"{name}.corrupt-*"))


# -- ledger / audit link boundaries -------------------------

def test_link_to_regular_audit_refused_ledger_heals(tmp_path):
    # suite66-b: a link to a regular AUDIT chain fails
    # closed (integrity evidence; removing the alias
    # restores the same chain), while the task ledger
    # still heals aside with a boot notice (prod29-a),
    # target untouched either way.
    real = tmp_path / "real.jsonl"
    AuditTrail(real).record("one")
    before = real.read_bytes()
    link = tmp_path / "link.jsonl"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    trail = AuditTrail(link)
    assert trail.recovered == ""
    assert trail.verify() is False
    assert trail.entries() == [{"event": "corrupt_line"}]
    with pytest.raises(ValueError):
        trail.record("two")
    assert real.read_bytes() == before
    assert link.is_symlink()
    assert _quarantined(tmp_path, "link.jsonl") == []

    led_real = tmp_path / "led.jsonl"
    TaskLedger(led_real).record("t", "done")
    led_before = led_real.read_bytes()
    led_link = tmp_path / "led-link.jsonl"
    led_link.symlink_to(led_real)
    ledger = TaskLedger(led_link)
    assert "not a regular file" in ledger.recovered
    assert ledger.verify() is True
    ledger.record("t2", "done")
    assert TaskLedger(led_link).verify() is True
    assert led_real.read_bytes() == led_before
    assert not led_link.is_symlink()


def test_ledger_link_to_directory_target_untouched(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text(
        "keep", encoding="utf-8")
    link = tmp_path / "ledger.jsonl"
    try:
        link.symlink_to(elsewhere, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    ledger = TaskLedger(link)
    assert "not a regular file" in ledger.recovered
    ledger.record("t", "done")
    assert ledger.verify() is True
    assert (elsewhere / "keep.txt").read_text(
        encoding="utf-8") == "keep"
    kept = _quarantined(tmp_path, "ledger.jsonl")
    assert len(kept) == 1 and kept[0].is_symlink()
    assert os.path.normcase(os.path.realpath(kept[0])) == os.path.normcase(os.path.realpath(elsewhere))  # win \?\ spelling


def test_audit_fifo_and_anchor_pair_quarantined(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("fifo unavailable")
    path = tmp_path / "repair-audit.jsonl"
    os.mkfifo(path)
    anchor = tmp_path / "repair-audit.jsonl.head.json"
    anchor.write_text('{"count": 9}', encoding="utf-8")
    trail = AuditTrail(path)
    assert "not a regular file" in trail.recovered
    assert "head anchor" in trail.recovered
    kept = _quarantined(tmp_path, "repair-audit.jsonl")
    assert len(kept) == 1
    assert stat.S_ISFIFO(kept[0].lstat().st_mode)
    kept_anchor = _quarantined(
        tmp_path, "repair-audit.jsonl.head.json")
    assert len(kept_anchor) == 1
    assert kept_anchor[0].read_text(
        encoding="utf-8") == '{"count": 9}'
    trail.record("boot")
    assert trail.verify() is True


def test_recovery_notices_accumulate_across_swaps(tmp_path):
    # First recovery at construction, second mid-run:
    # the first notice must not be overwritten.
    folder = tmp_path / "audit.jsonl"
    folder.mkdir()
    trail = AuditTrail(folder)
    first = trail.recovered
    assert "not a regular file" in first
    trail.record("one")
    anchor = tmp_path / "audit.jsonl.head.json"
    anchor.unlink()
    anchor.mkdir()
    (anchor / "keep").write_text("k", encoding="utf-8")
    trail.record("two")
    assert first in trail.recovered
    assert "head anchor" in trail.recovered
    assert trail.verify() is True
    kept = _quarantined(tmp_path, "audit.jsonl.head.json")
    assert len(kept) == 1
    assert (kept[0] / "keep").read_text(
        encoding="utf-8") == "k"


def test_concurrent_audit_construction_quarantines_once(tmp_path):
    folder = tmp_path / "audit.jsonl"
    folder.mkdir()
    (folder / "keep").write_text("k", encoding="utf-8")
    trails, errors = [], []

    def build():
        try:
            trails.append(AuditTrail(folder))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=build)
               for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    kept = _quarantined(tmp_path, "audit.jsonl")
    assert len(kept) == 1
    assert (kept[0] / "keep").read_text(
        encoding="utf-8") == "k"
    assert sum("not a regular file" in t.recovered
               for t in trails) == 1


# -- lock leaf link shapes -----------------------------------

def test_lock_linkdir_and_broken_link_recover_visibly(
        tmp_path, caplog):
    from friday.atomic_io import interprocess_lock
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep").write_text("k", encoding="utf-8")
    try:
        (tmp_path / "a.json.lock").symlink_to(
            elsewhere, target_is_directory=True)
        (tmp_path / "b.json.lock").symlink_to(
            tmp_path / "missing-target")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with caplog.at_level(logging.WARNING,
                         logger="friday.atomic_io"):
        with interprocess_lock(tmp_path / "a.json",
                               timeout_s=2):
            pass
        with interprocess_lock(tmp_path / "b.json",
                               timeout_s=2):
            pass
    assert (elsewhere / "keep").read_text(
        encoding="utf-8") == "k"
    assert not (tmp_path / "missing-target").exists()
    for name in ("a.json.lock", "b.json.lock"):
        kept = _quarantined(tmp_path, name)
        assert len(kept) == 1 and kept[0].is_symlink()
        assert (tmp_path / name).is_file()
        assert not (tmp_path / name).is_symlink()
    messages = [r.getMessage() for r in caplog.records]
    assert sum("quarantined" in m for m in messages) == 2


def test_lock_link_to_regular_file_refused(tmp_path):
    from friday.atomic_io import interprocess_lock
    victim = tmp_path / "victim.txt"
    victim.write_text("victim", encoding="utf-8")
    try:
        (tmp_path / "state.json.lock").symlink_to(victim)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(OSError, match="refusing"):
        with interprocess_lock(tmp_path / "state.json",
                               timeout_s=2):
            pass
    assert victim.read_text(encoding="utf-8") == "victim"
    assert (tmp_path / "state.json.lock").is_symlink()
    assert _quarantined(tmp_path, "state.json.lock") == []


# -- panel inbox shapes ---------------------------------------

def _panel(root):
    profile = Profile(user_name="Test User")
    store = ProfileStore(root)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def test_panel_fifo_inbox_persist_and_decision_once(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("fifo unavailable")
    panel = _panel(tmp_path)
    ran = []
    panel.terminal = SimpleNamespace(
        run=lambda *a, **k: ran.append(a) or SimpleNamespace(
            ok=True,
            classification=SimpleNamespace(level="safe"),
            to_dict=lambda: {"ok": True}))
    action = "terminal:echo hello"
    approval = Approval(
        "ap1", "coding", action, "echo hello", None,
        binding=exact_approval_binding(
            action, None, "echo hello", toggle="coding"))
    panel._add_approval(approval)
    path = panel._inbox_path()
    if path.is_file():
        path.unlink()
    os.mkfifo(path)
    out = _decide_approval(
        panel, SimpleNamespace(bridge=None), "ap1", "once")
    assert out["terminal_result"] == {"ok": True}
    assert len(ran) == 1
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert [(a["id"], a["status"])
            for a in disk["approvals"]] == [
                ("ap1", "approved")]
    kept = _quarantined(path.parent, "approvals-tasks.json")
    assert len(kept) == 1
    assert stat.S_ISFIFO(kept[0].lstat().st_mode)
    assert any("inbox was not a regular file" in n
               for n in panel._degraded_notices_view())


def test_panel_symlinked_inbox_midrun_not_imported(tmp_path):
    panel = _panel(tmp_path)
    assert panel.persist_inbox() is True
    path = panel._inbox_path()
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({
        "approvals": [],
        "tasks": [{"id": "x", "goal": "foreign",
                   "status": "done", "result": "r"}]}),
        encoding="utf-8")
    path.unlink()
    try:
        path.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert panel.persist_inbox() is True
    assert "x" not in panel.tasks
    assert "foreign" in outside.read_text(encoding="utf-8")
    assert path.is_file() and not path.is_symlink()
    kept = _quarantined(path.parent, "approvals-tasks.json")
    assert len(kept) == 1 and kept[0].is_symlink()
    assert os.path.normcase(os.path.realpath(kept[0])) == os.path.normcase(os.path.realpath(outside))  # win \?\ spelling
    assert any("inbox was not a regular file" in n
               for n in panel._degraded_notices_view())


# -- repair pipeline shapes -----------------------------------

ORIGINAL = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TB = "Traceback (most recent call last):\nValueError: boom\n"


def _tree(tmp_path):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text(
        ORIGINAL, encoding="utf-8")
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n",
        encoding="utf-8")
    return src


def _calc(src):
    return (src / "friday" / "calc.py").read_text(
        encoding="utf-8")


def test_repair_fifo_audit_promotes_with_visible_notice(
        tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("fifo unavailable")
    src = _tree(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    os.mkfifo(work / "repair-audit.jsonl")
    ran = []
    pipeline = RepairPipeline(
        src, work, golden_tests=["tests/test_golden.py"],
        test_runner=lambda c, t: (
            ran.append(True), TestResult(5, 0))[1])
    out = pipeline.repair(
        TB, PatchProposal({"friday/calc.py": FIXED}))
    assert out.status == "promoted", out
    assert ran == [True]
    assert _calc(src) == FIXED
    assert "audit trail was not a regular file" in out.detail
    assert "restarted empty" in out.detail
    kept = _quarantined(work, "repair-audit.jsonl")
    assert len(kept) == 1
    assert stat.S_ISFIFO(kept[0].lstat().st_mode)
    assert pipeline.audit.verify() is True


def test_repair_audit_swapped_after_construction_blocks(
        tmp_path):
    # Wrong-type swap after construction still fails
    # closed before patch code runs; the refusal itself
    # is audited on the recovered fresh chain and the
    # recovery is visible in the outcome detail.
    src = _tree(tmp_path)
    work = tmp_path / "work"
    ran = []
    pipeline = RepairPipeline(
        src, work, golden_tests=["tests/test_golden.py"],
        test_runner=lambda c, t: (
            ran.append(True), TestResult(5, 0))[1])
    audit = work / "repair-audit.jsonl"
    if audit.exists():
        audit.unlink()
    audit.mkdir()
    (audit / "keep").write_text("k", encoding="utf-8")
    out = pipeline.repair(
        TB, PatchProposal({"friday/calc.py": FIXED}))
    assert out.status != "promoted", out
    assert ran == []
    assert _calc(src) == ORIGINAL
    assert "not a regular file" in out.detail
    kept = _quarantined(work, "repair-audit.jsonl")
    assert len(kept) == 1 and kept[0].is_dir()
    assert (kept[0] / "keep").read_text(
        encoding="utf-8") == "k"
