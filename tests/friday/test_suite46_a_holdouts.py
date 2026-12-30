"""Suite46 lane-A holdouts: audit-anchor refusals must
fail closed without crashing repair().

Unseen shapes beside the suite46 failures: a truncated
trail whose surviving attempt exhausts the budget, a
forked (internally valid, wrong-history) trail whose
surviving attempt loops, a fork-replaced trail refusing
record() byte-for-byte, a from-scratch historical trail
(entries + head anchor consistent, mixed-case event
spelling, near-boundary age) still counting toward the
budget, the same history aged outside the window
promoting, and an invalid patch on a corrupt trail
keeping its invalid_patch verdict. Fakes/tmp only;
voice off.
"""
from __future__ import annotations

import hashlib
import json
import time

import pytest

from friday.repair import core as repair_core
from friday.repair.core import (
    AuditTrail, PatchProposal, RepairPipeline, TestResult)

TB = "Traceback (most recent call last):\nValueError: boom\n"
ORIGINAL = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
FIX = PatchProposal({"friday/calc.py": FIXED})
OTHER = PatchProposal({"friday/calc.py": FIXED + "# other\n"})


def make_tree(tmp_path):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text(ORIGINAL,
                                            encoding="utf-8")
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    return src


def pipe(tmp_path, src, **kw):
    kw.setdefault("golden_tests", ["tests/test_golden.py"])
    kw.setdefault("test_runner", lambda c, t: TestResult(5, 0))
    return RepairPipeline(src, tmp_path / "work", **kw)


def calc(src):
    return (src / "friday" / "calc.py").read_text(
        encoding="utf-8")


def test_truncated_trail_budget_refusal_not_crash(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=1)
    fingerprint = repair_core.diagnose(TB).fingerprint
    # A different patch spent the budget; a later entry is
    # then truncated away, so the head anchor no longer
    # matches the surviving chain.
    p.audit.record(
        "attempt", repair_id="oldattempt01",
        fingerprint=fingerprint,
        patch_hash=OTHER.patch_hash,
        files_hash=OTHER.files_hash)
    p.audit.record("filler", repair_id="oldattempt01")
    lines = p.audit.path.read_text(
        encoding="utf-8").splitlines()
    p.audit.path.write_text(lines[0] + "\n", encoding="utf-8")
    assert p.audit.verify() is False
    before = p.audit.path.read_bytes()
    out = p.repair(TB, FIX)
    # Intended refusal, not a ValueError and not a
    # promotion past the spent budget; the audit failure
    # is surfaced in the outcome, nothing appended.
    assert out.status == "budget_exhausted", out
    assert "audit append refused" in out.detail, out
    assert calc(src) == ORIGINAL
    assert p.audit.path.read_bytes() == before


def test_forked_trail_loop_refusal_not_crash(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=3)
    fingerprint = repair_core.diagnose(TB).fingerprint
    p.audit.record(
        "attempt", repair_id="oldattempt01",
        fingerprint=fingerprint, patch_hash=FIX.patch_hash,
        files_hash=FIX.files_hash)
    # Rewrite the entry (new repair_id) and re-hash the
    # chain WITHOUT moving the head anchor: a fork.
    entry = json.loads(p.audit.path.read_text(
        encoding="utf-8").splitlines()[0])
    entry["repair_id"] = "forkedattempt"
    body = {k: v for k, v in entry.items() if k != "hash"}
    entry["hash"] = hashlib.sha256(
        json.dumps(body, sort_keys=True).encode()
    ).hexdigest()[:24]
    p.audit.path.write_text(json.dumps(entry) + "\n",
                            encoding="utf-8")
    assert p.audit.verify() is False
    before = p.audit.path.read_bytes()
    out = p.repair(TB, FIX)
    assert out.status == "loop_detected", out
    assert "audit append refused" in out.detail, out
    assert calc(src) == ORIGINAL
    assert p.audit.path.read_bytes() == before


def test_fork_replaced_trail_record_raises_unchanged(tmp_path):
    path = tmp_path / "repair-audit.jsonl"
    trail = AuditTrail(path)
    trail.record("real-one")
    trail.record("real-two")
    other = tmp_path / "other.jsonl"
    fork = AuditTrail(other)
    fork.record("fork-one")
    fork.record("fork-two")
    # Internally valid chain, wrong history: the anchor
    # still names the real head.
    path.write_bytes(other.read_bytes())
    assert trail.verify() is False
    before = path.read_bytes()
    with pytest.raises(ValueError):
        trail.record("real-three")
    assert path.read_bytes() == before
    assert trail.verify() is False


def _historical_attempt(p, *, event, age, proposal=OTHER):
    """Write a one-entry trail + consistent head anchor
    from scratch, as a pre-existing history would look."""
    from friday.atomic_io import write_chain_anchor
    fingerprint = repair_core.diagnose(TB).fingerprint
    entry = {
        "ts": time.time() - age,
        "event": event,
        "repair_id": "historical01",
        "fingerprint": fingerprint,
        "patch_hash": proposal.patch_hash,
        "files_hash": proposal.files_hash,
        "prev": "genesis",
    }
    entry["hash"] = hashlib.sha256(
        json.dumps(entry, sort_keys=True).encode()
    ).hexdigest()[:24]
    p.audit.path.parent.mkdir(parents=True, exist_ok=True)
    p.audit.path.write_text(json.dumps(entry) + "\n",
                            encoding="utf-8")
    write_chain_anchor(p.audit.path, 1, entry["hash"])


def test_historical_attempt_consistent_anchor_counts(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=1,
             budget_window_seconds=7200)
    # Unseen spelling/age variant: tab-padded mixed case,
    # inside the window but far from now.
    _historical_attempt(p, event="\tAtTeMpT ", age=7000)
    assert p.audit.verify() is True
    out = p.repair(TB, FIX)
    assert out.status == "budget_exhausted", out
    assert "audit append refused" not in out.detail, out
    assert calc(src) == ORIGINAL
    # The refusal itself is audited on the healthy chain
    # and the chain still verifies afterwards.
    events = [e["event"] for e in p.audit.entries()]
    assert events[-1] == "budget_exhausted", events
    assert p.audit.verify() is True


def test_historical_attempt_outside_window_promotes(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=1,
             budget_window_seconds=7200)
    _historical_attempt(p, event="ATTEMPT", age=7300)
    assert p.audit.verify() is True
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED
    assert p.audit.verify() is True


def test_invalid_patch_on_corrupt_trail_not_crash(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    p.audit.record("attempt", repair_id="oldattempt01",
                   fingerprint="x", patch_hash="y",
                   files_hash="z")
    with p.audit.path.open("a", encoding="utf-8") as fh:
        fh.write("{corrupt\n")
    assert p.audit.verify() is False
    before = p.audit.path.read_bytes()
    out = p.repair(TB, PatchProposal({}))
    assert out.status == "invalid_patch", out
    assert "audit append refused" in out.detail, out
    assert calc(src) == ORIGINAL
    assert p.audit.path.read_bytes() == before
