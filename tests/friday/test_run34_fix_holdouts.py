"""Run34 holdouts: process-group guard semantics on Windows.

Run34 (windows-proof #34, candidate dbae2e8c) failed exact 3,
all the same root: the run33 own-group guard tests simulate a
POSIX leg by faking os.name/killpg/getpgid/getpgrp, but real
Windows also has no signal.SIGKILL, and _kill_tree_step
checked capability before the guard -- so it returned the
generic "no process-group kill on this platform" instead of
the safety refusal.  Reproduced on Linux by deleting
signal.SIGKILL: all 3 failed identically.

Production semantics now: identify the target group and
prove it is not our own BEFORE the killpg/SIGKILL capability
check, and a missing getpgrp fails closed instead of
skipping the guard.  These holdouts simulate the Windows
absence (no SIGKILL) plus unseen guard shapes; every case
must refuse typed, never call killpg, and hard_kill_tree
must still deliver the direct kill.
"""
from __future__ import annotations

import os
import signal

import pytest


class _Proc:
    pid = 31337

    def __init__(self):
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True


def _windows_posix_leg(monkeypatch, *, pgid, own, killpg_calls,
                       sigkill=False, killpg=True, getpgrp=True):
    """POSIX leg as reached on Windows: no SIGKILL by default."""
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setattr(os, "getpgid", lambda pid: pgid,
                        raising=False)
    if getpgrp:
        if isinstance(own, Exception):
            def boom():
                raise own
            monkeypatch.setattr(os, "getpgrp", boom,
                                raising=False)
        else:
            monkeypatch.setattr(os, "getpgrp", lambda: own,
                                raising=False)
    else:
        monkeypatch.delattr(os, "getpgrp", raising=False)
    if killpg:
        monkeypatch.setattr(
            os, "killpg",
            lambda g, s: killpg_calls.append((g, s)),
            raising=False)
    else:
        monkeypatch.delattr(os, "killpg", raising=False)
    if sigkill:
        monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)
    else:
        monkeypatch.delattr(signal, "SIGKILL", raising=False)


def test_own_group_refused_without_sigkill(monkeypatch):
    from friday.process_kill import hard_kill_tree
    calls = []
    _windows_posix_leg(monkeypatch, pgid=777, own=777,
                       killpg_calls=calls)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert calls == []
    assert proc.killed is True
    assert outcome.delivered is True and outcome.tree is False
    assert any("own process group" in e
               for e in outcome.errors)


def test_getpgrp_raising_fails_closed_without_sigkill(
        monkeypatch):
    from friday.process_kill import hard_kill_tree
    calls = []
    _windows_posix_leg(monkeypatch, pgid=777,
                       own=OSError("no group"),
                       killpg_calls=calls)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert calls == []
    assert proc.killed is True
    assert outcome.delivered is True and outcome.tree is False
    assert any("getpgrp" in e for e in outcome.errors)


def test_missing_getpgrp_fails_closed_even_with_sigkill(
        monkeypatch):
    # Previously a missing getpgrp skipped the guard and
    # proceeded to killpg -- possibly our own group.
    from friday.process_kill import hard_kill_tree
    calls = []
    _windows_posix_leg(monkeypatch, pgid=777, own=777,
                       killpg_calls=calls, sigkill=True,
                       getpgrp=False)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert calls == []
    assert proc.killed is True
    assert outcome.delivered is True and outcome.tree is False
    assert any("getpgrp" in e for e in outcome.errors)


def test_foreign_group_without_sigkill_capability_note(
        monkeypatch):
    # Guard passes (foreign group), capability missing:
    # generic typed note, direct kill still delivered.
    from friday.process_kill import hard_kill_tree
    calls = []
    _windows_posix_leg(monkeypatch, pgid=888, own=777,
                       killpg_calls=calls)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert calls == []
    assert proc.killed is True
    assert outcome.delivered is True and outcome.tree is False
    assert any("no process-group kill" in e
               for e in outcome.errors)


def test_foreign_group_without_killpg_capability_note(
        monkeypatch):
    from friday.process_kill import hard_kill_tree
    calls = []
    _windows_posix_leg(monkeypatch, pgid=888, own=777,
                       killpg_calls=calls, sigkill=True,
                       killpg=False)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert calls == []
    assert proc.killed is True
    assert any("no process-group kill" in e
               for e in outcome.errors)


def test_foreign_group_with_capability_still_group_kills(
        monkeypatch):
    # The guard reorder must not break the real POSIX path.
    from friday.process_kill import hard_kill_tree
    calls = []
    _windows_posix_leg(monkeypatch, pgid=888, own=777,
                       killpg_calls=calls, sigkill=True)
    proc = _Proc()
    outcome = hard_kill_tree(proc)
    assert calls == [(888, 9)]
    assert proc.killed is False
    assert outcome.delivered is True and outcome.tree is True
    assert outcome.errors == ()


@pytest.mark.parametrize("pgid", [0, 1, -5, True, "777", None])
def test_unusable_pgid_refused_without_sigkill(monkeypatch,
                                               pgid):
    from friday import process_kill
    calls = []
    _windows_posix_leg(monkeypatch, pgid=pgid, own=777,
                       killpg_calls=calls)
    note = process_kill._kill_tree_step(31337, _Proc(), 1.0)
    assert note is not None and "unusable process group" in note
    assert calls == []
