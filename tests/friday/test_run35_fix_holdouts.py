"""Run35 holdouts: SSE replay + own-group guard on Windows.

Run35 (windows-proof #35, candidate 51f56605) failed exact 2:

1. SSE reconnect same cursor: seqs [1, 2] vs [].  The stream
   deadline was checked before the first replay batch, so a
   slow snapshot/consumer under Windows load consumed the
   whole max_seconds span and the replay was silently
   dropped.  Reproduced on Linux with a 0.5s snapshot and
   max_seconds=0.3: snapshot only, zero seq lines.
   Semantics now: the first replay batch is unconditional;
   max_seconds bounds the live tail after it.

2. Own-group still refused: the run33 test fakes
   getpgid/getpgrp only, and real Windows has no killpg, so
   the capability check returned the generic note before
   the guard.  Semantics now: whenever the target group can
   be identified, the own-group guard (and missing-getpgrp
   fail-closed) runs before the killpg/SIGKILL capability
   judgement.

Voice off, TestClient/tmp only, no PC.
"""
from __future__ import annotations

import json
import os
import signal
import time

H = {"X-API-Key": "testkey123"}


def _mk(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    client = TestClient(
        create_jarvis_api(panel=panel, api_key="testkey123"),
        raise_server_exceptions=False)
    return panel, client


def _seqs(body):
    out = []
    for line in body.splitlines():
        if line.startswith("data: ") and '"seq"' in line:
            out.append(json.loads(line[6:])["seq"])
    return out


def test_sse_replay_survives_slow_snapshot(tmp_path):
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("job")
    panel.progress.note(tid, "one")
    orig = panel.progress.snapshot

    def slow():
        time.sleep(0.5)
        return orig()

    panel.progress.snapshot = slow
    with client.stream(
            "GET",
            "/api/panel/progress/stream?since=0"
            "&max_seconds=0.3", headers=H) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert _seqs(body) == [1, 2]


def test_sse_replay_cursor_midstream_slow_snapshot(tmp_path):
    # Unseen shape: reconnect from a mid cursor, slow
    # snapshot, only events after the cursor replay.
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("job")
    panel.progress.note(tid, "one")
    panel.progress.note(tid, "two")
    orig = panel.progress.snapshot
    panel.progress.snapshot = lambda: (
        time.sleep(0.5), orig())[1]
    with client.stream(
            "GET",
            "/api/panel/progress/stream?since=2"
            "&max_seconds=0.3", headers=H) as resp:
        body = "".join(resp.iter_text())
    assert _seqs(body) == [3]


def test_sse_gap_cursor_still_resyncs_slow_snapshot(tmp_path):
    # Cursor ahead of latest (daemon restart): gap snapshot
    # must still arrive even when the span already elapsed.
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("job")
    orig = panel.progress.snapshot
    panel.progress.snapshot = lambda: (
        time.sleep(0.5), orig())[1]
    with client.stream(
            "GET",
            "/api/panel/progress/stream?since=9999"
            "&max_seconds=0.3", headers=H) as resp:
        body = "".join(resp.iter_text())
    assert body.count("event: snapshot") >= 2
    assert _seqs(body) == []


class _Proc:
    pid = 424242

    def __init__(self):
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True


def _windows_leg(monkeypatch, *, pgid, own, getpgrp=True):
    """POSIX leg as on Windows: no killpg, no SIGKILL."""
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "getpgid", lambda pid: pgid,
                        raising=False)
    if getpgrp:
        monkeypatch.setattr(os, "getpgrp", lambda: own,
                            raising=False)
    else:
        monkeypatch.delattr(os, "getpgrp", raising=False)
    monkeypatch.delattr(os, "killpg", raising=False)
    monkeypatch.delattr(signal, "SIGKILL", raising=False)


def test_own_group_refused_without_killpg(monkeypatch):
    from friday.process_kill import hard_kill_tree
    _windows_leg(monkeypatch, pgid=777, own=777)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert proc.killed is True
    assert outcome.delivered is True and outcome.tree is False
    assert "refusing to kill own process group" \
        in outcome.errors


def test_missing_getpgrp_fails_closed_without_killpg(
        monkeypatch):
    from friday.process_kill import hard_kill_tree
    _windows_leg(monkeypatch, pgid=777, own=777,
                 getpgrp=False)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert proc.killed is True
    assert any("getpgrp" in e for e in outcome.errors)
    assert not any("no process-group kill" in e
                   for e in outcome.errors)


def test_foreign_group_without_killpg_capability_note(
        monkeypatch):
    # Guard passes, capability missing: generic note only.
    from friday.process_kill import hard_kill_tree
    _windows_leg(monkeypatch, pgid=888, own=777)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert proc.killed is True
    assert outcome.errors == (
        "no process-group kill on this platform",)


def test_dead_pid_without_killpg_capability_note(monkeypatch):
    # getpgid raises (dead pid) and no killpg: no provable
    # own-group target, so the capability note is honest.
    from friday.process_kill import hard_kill_tree
    monkeypatch.setattr(os, "name", "posix")

    def boom(pid):
        raise ProcessLookupError(pid)

    monkeypatch.setattr(os, "getpgid", boom, raising=False)
    monkeypatch.delattr(os, "killpg", raising=False)
    monkeypatch.delattr(signal, "SIGKILL", raising=False)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert proc.killed is True
    assert outcome.errors == (
        "no process-group kill on this platform",)


def test_unidentifiable_group_capability_note(monkeypatch):
    # No getpgid at all: group cannot be identified, generic
    # capability note, direct kill still delivered.
    from friday.process_kill import hard_kill_tree
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.delattr(os, "getpgid", raising=False)
    monkeypatch.delattr(os, "killpg", raising=False)
    monkeypatch.delattr(signal, "SIGKILL", raising=False)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert proc.killed is True
    assert outcome.errors == (
        "no process-group kill on this platform",)
