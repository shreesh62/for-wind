"""Run64 (Windows proof67) unseen holdouts: audit/ledger
symlink, junction, directory and duplicate-key semantics.

Suite57 already flipped the known directory/broken-link
verdicts to quarantine-recovery with a visible notice.
These pin the rest of the class generally: a junction is
not a symlink to Path.is_symlink(), a broken junction is
present evidence rather than absence, a verify call must
never quarantine the evidence and report the restarted
empty chain intact, and both hash chains (repair audit,
task ledger) judge wrong-type/linked shapes the same.
"""
import os
import stat as stat_mod

import pytest

from friday.atomic_io import is_link_like
from friday.mechanisms import TaskLedger
from friday.repair.core import AuditTrail


class _FakeStat:
    def __init__(self, mode, attrs=0, tag=0):
        self.st_mode = mode
        self.st_file_attributes = attrs
        self.st_reparse_tag = tag


def test_is_link_like_junction_cloud_and_plain():
    # Junction: directory mode + reparse attr + junction
    # tag -- is_symlink() says False, link-like says True.
    junction = _FakeStat(stat_mod.S_IFDIR | 0o755,
                         attrs=0x400, tag=0xA0000003)
    assert is_link_like("x", junction) is True
    # Directory symlink tag and AppExecLink redirect too.
    for tag in (0xA000000C, 0x8000001B):
        fake = _FakeStat(stat_mod.S_IFREG | 0o644,
                         attrs=0x400, tag=tag)
        assert is_link_like("x", fake) is True
    # Cloud placeholder / dedup reparse names the object
    # itself, not a redirect.
    for tag in (0x9000001A, 0x80000013, 0x80000018):
        fake = _FakeStat(stat_mod.S_IFREG | 0o644,
                         attrs=0x400, tag=tag)
        assert is_link_like("x", fake) is False
    # Plain file/dir and a real symlink mode.
    assert is_link_like(
        "x", _FakeStat(stat_mod.S_IFREG | 0o644)) is False
    assert is_link_like(
        "x", _FakeStat(stat_mod.S_IFDIR | 0o755)) is False
    assert is_link_like(
        "x", _FakeStat(stat_mod.S_IFLNK | 0o777)) is True


def test_verify_audit_chain_directory_not_intact_preserved(
        tmp_path):
    from friday.hardening.core import verify_audit_chain
    folder = tmp_path / "repair-audit.jsonl"
    folder.mkdir()
    (folder / "keep.txt").write_text("keep", encoding="utf-8")
    result = verify_audit_chain(folder)
    assert result["ok"] is False
    assert result["entries"] == 0
    # A verify call is a read: the evidence stands exactly
    # where it was, nothing quarantined or restarted.
    assert (folder / "keep.txt").read_text(
        encoding="utf-8") == "keep"
    assert list(tmp_path.glob("repair-audit.jsonl.corrupt-*")) == []


def test_verify_audit_chain_links_not_ok_target_untouched(
        tmp_path):
    from friday.hardening.core import verify_audit_chain
    real = tmp_path / "real.jsonl"
    AuditTrail(real).record("one")
    before = real.read_bytes()
    link = tmp_path / "link.jsonl"
    link.symlink_to(real)
    assert verify_audit_chain(link)["ok"] is False
    broken = tmp_path / "broken.jsonl"
    broken.symlink_to(tmp_path / "missing.jsonl")
    assert verify_audit_chain(broken)["ok"] is False
    assert real.read_bytes() == before
    assert not (tmp_path / "missing.jsonl").exists()


def test_audit_duplicate_keys_and_bad_digest_never_verify(
        tmp_path):
    dup = tmp_path / "dup.jsonl"
    dup.write_text(
        '{"ts": 1, "event": "x", "event": "y", '
        '"prev": "genesis", "hash": "abc"}\n',
        encoding="utf-8")
    trail = AuditTrail(dup)
    assert trail.verify() is False
    with pytest.raises(ValueError):
        trail.record("next")
    bad = tmp_path / "bad.jsonl"
    AuditTrail(bad).record("one")
    text = bad.read_text(encoding="utf-8")
    bad.write_text(text.replace('"one"', '"two"'),
                   encoding="utf-8")
    assert AuditTrail(bad).verify() is False


def test_ledger_directory_mid_run_swap_honest_then_recovers(
        tmp_path):
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    ledger.record("t1", "done")
    assert ledger.verify() is True
    # Folder swapped in mid-run: verify/entries must say
    # corrupt, never empty-and-clean.
    path.unlink()
    path.mkdir()
    (path / "keep.txt").write_text("keep", encoding="utf-8")
    assert ledger.verify() is False
    assert ledger.entries() == [
        {"event": "corrupt_line", "status": "corrupt"}]
    # The next append recovers visibly, contents preserved.
    ledger.record("t2", "done")
    assert "not a regular file" in ledger.recovered
    assert ledger.verify() is True
    kept = list(tmp_path.glob("ledger.jsonl.corrupt-*"))
    assert len(kept) == 1
    assert (kept[0] / "keep.txt").read_text(
        encoding="utf-8") == "keep"


def test_audit_broken_link_mid_run_swap_honest_then_recovers(
        tmp_path):
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    trail.record("one")
    path.unlink()
    target = tmp_path / "outside.jsonl"
    path.symlink_to(target)
    assert trail.verify() is False
    assert trail.entries() == [{"event": "corrupt_line"}]
    trail.record("two")
    assert not target.exists()
    assert "not a regular file" in trail.recovered
    assert trail.verify() is True
    assert [e["event"] for e in trail.entries()] == ["two"]


def test_ledger_hardlink_heals_visibly(tmp_path):
    # prod29-a: a hardlinked ledger heals aside with a
    # boot notice instead of wedging verify/entries/
    # record forever; the other name keeps its data.
    path = tmp_path / "ledger.jsonl"
    TaskLedger(path).record("t1", "done")
    before = path.read_bytes()
    alias = tmp_path / "alias.jsonl"
    os.link(path, alias)
    ledger = TaskLedger(alias)
    assert "not a regular file" in ledger.recovered
    assert ledger.verify() is True
    assert ledger.entries() == []
    ledger.record("t2", "done")
    assert TaskLedger(alias).verify() is True
    assert path.read_bytes() == before


def test_anchor_directory_recovered_visibly(tmp_path):
    path = tmp_path / "ledger.jsonl"
    TaskLedger(path).record("t1", "done")
    anchor = tmp_path / "ledger.jsonl.head.json"
    anchor.unlink()
    anchor.mkdir()
    (anchor / "keep.txt").write_text("keep", encoding="utf-8")
    ledger = TaskLedger(path)
    assert "head anchor was not a regular file" in ledger.recovered
    ledger.record("t2", "done")
    assert ledger.verify() is True
    kept = list(tmp_path.glob("ledger.jsonl.head.json.corrupt-*"))
    assert len(kept) == 1
    assert (kept[0] / "keep.txt").read_text(
        encoding="utf-8") == "keep"


def test_audit_anchor_broken_link_recovered_visibly(tmp_path):
    path = tmp_path / "audit.jsonl"
    AuditTrail(path).record("one")
    anchor = tmp_path / "audit.jsonl.head.json"
    anchor.unlink()
    anchor.symlink_to(tmp_path / "missing-anchor.json")
    trail = AuditTrail(path)
    assert "head anchor was not a regular file" in trail.recovered
    trail.record("two")
    assert trail.verify() is True
    assert not (tmp_path / "missing-anchor.json").exists()


def test_ledger_duplicate_key_line_never_verifies(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text(
        '{"id": "a", "task": "t", "task": "u", '
        '"status": "done", "detail": "", "ts": 1, '
        '"prev": "", "hash": "abc"}\n',
        encoding="utf-8")
    ledger = TaskLedger(path)
    assert ledger.verify() is False
    with pytest.raises(ValueError):
        ledger.record("t2", "done")
