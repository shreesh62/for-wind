"""Run53 fix holdouts (unseen shapes).

(1) A corrupt/forked repair audit chain refuses appends
(prod9-a); refusal outcomes (loop/invalid) and the panel
diagnosis route must fail closed with an outcome/503, not
crash with the append refusal escaping.
(2) Retry sleeps are bounded by cumulative requested
budget as well as the monotonic deadline: early-waking
sleeps / a coarse Windows monotonic tick must not let the
summed requested sleep overshoot the granted timeout, and
must not spin forever under a frozen clock.
Synthetic/tmp only; voice off.
"""
from __future__ import annotations

import hashlib
import json
import threading

import pytest

from friday.repair import core as repair_core
from friday.repair.core import (
    PatchProposal, RepairPipeline, TestResult)

TB = "Traceback (most recent call last):\nValueError: boom\n"
ORIGINAL = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
FIX = PatchProposal({"friday/calc.py": FIXED})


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


def fork_audit(p):
    """Rewrite the chain internally-valid but beside its
    head anchor: appends refuse, scans still read it."""
    lines = [json.loads(x) for x in
             p.audit.path.read_text(encoding="utf-8").splitlines()
             if x.strip()]
    prev = "genesis"
    for entry in lines:
        entry["note"] = "rewritten"
        entry["prev"] = prev
        body = {k: v for k, v in entry.items() if k != "hash"}
        entry["hash"] = hashlib.sha256(
            json.dumps(body, sort_keys=True).encode()
        ).hexdigest()[:24]
        prev = entry["hash"]
    p.audit.path.write_text(
        "\n".join(json.dumps(e) for e in lines) + "\n",
        encoding="utf-8")
    assert p.audit.verify() is False


def test_forked_audit_loop_refusal_is_outcome_not_crash(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=3)
    p.audit.record(
        "attempt", repair_id="oldattempt01",
        fingerprint=repair_core.diagnose(TB).fingerprint,
        patch_hash=FIX.patch_hash, files_hash=FIX.files_hash)
    fork_audit(p)
    out = p.repair(TB, FIX)
    assert out.status == "loop_detected", out
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == ORIGINAL


def test_corrupt_audit_invalid_patch_is_outcome_not_crash(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    p.audit.record("attempt", repair_id="oldattempt01")
    p.audit.path.write_text("not json\n", encoding="utf-8")
    out = p.repair(TB, PatchProposal({"../escape.py": "X = 1\n"}))
    assert out.status == "invalid_patch", out
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == ORIGINAL


def test_corrupt_audit_never_promotes(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    p.audit.record("attempt", repair_id="oldattempt01",
                   fingerprint="other",
                   patch_hash="0" * 32, files_hash="1" * 32)
    fork_audit(p)
    out = p.repair(TB, FIX)
    assert out.status == "failed_rolled_back", out
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == ORIGINAL


# ---------------------------------------------------------- sleep budget
def test_replace_atomic_early_wake_sleep_sum_bounded(
        tmp_path, monkeypatch):
    from friday import atomic_io
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("new", encoding="utf-8")
    slept = []
    # Early-waking sleep + frozen monotonic: the Windows
    # shape where remaining-time capping alone re-spends
    # the same window and the requested sum overshoots.
    monkeypatch.setattr(atomic_io, "_sleep", slept.append)
    monkeypatch.setattr(atomic_io.time, "monotonic",
                        lambda: 1000.0)

    def transient(a, b):
        err = OSError("sharing violation")
        err.winerror = 32
        raise err

    monkeypatch.setattr(atomic_io, "_os_replace", transient)
    with pytest.raises(OSError, match="sharing violation"):
        atomic_io.replace_atomic(src, dst, timeout_s=0.03)
    assert slept and all(s > 0 for s in slept)
    assert sum(slept) <= 0.03 + 1e-9


def test_interprocess_lock_early_wake_sleep_sum_bounded(
        tmp_path, monkeypatch):
    from friday import atomic_io
    target = tmp_path / "state.json"
    target.write_text("{}", encoding="utf-8")
    held = threading.Event()
    release = threading.Event()

    def holder():
        with atomic_io.interprocess_lock(target):
            held.set()
            release.wait(10)

    thread = threading.Thread(target=holder)
    thread.start()
    assert held.wait(10)
    slept = []
    monkeypatch.setattr(atomic_io, "_sleep", slept.append)
    monkeypatch.setattr(atomic_io.time, "monotonic",
                        lambda: 2000.0)
    try:
        with pytest.raises(TimeoutError):
            with atomic_io.interprocess_lock(
                    target, timeout_s=0.05):
                pass
    finally:
        monkeypatch.undo()
        release.set()
        thread.join(10)
    assert slept and all(s > 0 for s in slept)
    assert sum(slept) <= 0.05 + 1e-9


# ---------------------------------------------------------- panel route
@pytest.fixture()
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def test_panel_repair_propose_corrupt_audit_503(
        tmp_path, _local_auth):
    from fastapi.testclient import TestClient

    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)

    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.repair_audit.record("diagnosis", fingerprint="x")
    panel.repair_audit.path.write_text(
        "not json\n", encoding="utf-8")
    client = TestClient(create_jarvis_api(api_key="",
                                          panel=panel),
                        raise_server_exceptions=False)
    with client as c:
        r = c.post("/api/panel/repair/propose",
                   json={"error_text": "boom"})
    assert r.status_code == 503, r.text
    assert "audit" in r.text.lower()
