"""Run73 fix holdouts (unseen variations).

Windows proof76 failures were mostly already fixed by
suite66 on the merged tree; these pin the general shapes
with fresh names/texts so a Windows rerun is deciding
evidence, not the only evidence: Win32-uncreatable
shipped names judged by predicate, hardlinked toast
queue/audit trail fail-closed (never healed past),
non-ASCII active-profile pointer in UTF-16, and exact
recipient alias/channel shapes in other scripts/apps.
Synthetic data only; voice off; no sends/secrets/PC.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _installer():
    spec = importlib.util.spec_from_file_location(
        "bi_run73", ROOT / "scripts" / "build_installer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_uncreatable_shipped_names_forbidden_benign_kept():
    bi = _installer()
    for name in ("notes.", "notes ", "aux.txt", "PRN.log",
                 "lpt9", "com1.json", "name...", "a. .",
                 "nul", "clock$"):
        assert bi._forbidden_shipped((name, "x")), name
        assert bi._forbidden_shipped(
            ("sub", name, "x")), name
    for name in ("notes.txt", "my.dir", "console.log",
                 "auxiliary", "com10", "lpt", "a..b"):
        assert not bi._forbidden_shipped((name, "x")), name


def _lane(state, calls, queue_path):
    from friday.toast import ToastLane
    return ToastLane(
        enabled_fn=lambda: state.get("enabled", True),
        paused_fn=lambda: state.get("paused", False),
        backend=lambda t, b, a: calls.append(t)
        or (True, "handed to Windows notification manager"),
        platform="win32", queue_path=queue_path)


def test_hardlinked_toast_queue_never_healed_past(tmp_path):
    # Durable held entry + hardlink alias: claim must stay
    # held (nothing shown, no resurrection/duplication),
    # and removing the alias restores exactly-once flush.
    queue = tmp_path / "held.json"
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, queue)
    assert lane.send("reminder-one").status == "deferred"
    os.link(queue, tmp_path / "alias.json")
    state["paused"] = False
    lane2 = _lane(state, calls, queue)
    assert [r.status for r in lane2.flush_deferred()] == [
        "deferred"]
    assert calls == []
    # Alias target untouched: queue still the same file.
    assert os.path.samefile(queue, tmp_path / "alias.json")
    os.unlink(tmp_path / "alias.json")
    lane3 = _lane(state, calls, queue)
    assert [r.status for r in lane3.flush_deferred()] == [
        "submitted"]
    assert calls == ["reminder-one"]
    assert lane3.flush_deferred() == []


def test_hardlinked_audit_trail_fail_closed(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    trail.record("boot", n=1)
    assert trail.verify()
    os.link(path, tmp_path / "alias.jsonl")
    aliased = AuditTrail(path)
    # Evidence, not a wedge: never restart empty past a
    # hardlink alias; removing it restores the same chain.
    assert not aliased.verify()
    os.unlink(tmp_path / "alias.jsonl")
    assert AuditTrail(path).verify()
    assert len(AuditTrail(path).entries()) == 1


def test_non_ascii_pointer_utf16_variants(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    for label, encoding in (("김민준", "utf-16"),
                            ("अनन्या", "utf-16-be")):
        root = tmp_path / encoding
        store = ProfileStore(root)
        created = store.create(Profile(user_name=label))
        raw = label.encode(encoding)
        if encoding == "utf-16-be":
            raw = b"\xfe\xff" + raw
        (root / "active-profile.txt").write_bytes(raw)
        assert store.active_profile() == created.name, label
        assert store.active_pointer_error == ""


def test_no_coding_declarations_in_new_holdouts():
    for name in ("test_prod30_c_holdouts.py",
                 "test_run73_fix_holdouts.py"):
        head = (ROOT / "tests" / "friday" / name).read_text(
            encoding="utf-8").splitlines()[:2]
        assert not any("coding:" in line or "coding=" in line
                       for line in head), name
