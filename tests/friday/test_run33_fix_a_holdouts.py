"""Run33 lane A holdouts: matrix pins + blind-handler honesty.

Reproduced first at 100f19b7: blind13/crazy93/crazy120
failed (327 prod / 312 reachable after friday.process_kill
landed; docs already re-derived, pins stale).  Two new
blind pass handlers were the real defect class: lifespan
warmup start swallowed its failure, and process_kill's
own-group guard proceeded to killpg when getpgrp raised
(could kill JARVIS's own group).  Production now records
warmup_start_error (health degraded) and fails closed.
"""
from __future__ import annotations

import os
import signal
from types import SimpleNamespace
from unittest.mock import patch


class _Proc:
    pid = 424242

    def __init__(self):
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True


def test_getpgrp_failure_refuses_group_kill():
    from friday import process_kill
    proc = _Proc()
    killpg_calls = []
    with patch.object(process_kill.os, "name", "posix"), \
            patch.object(os, "getpgid", return_value=424242,
                         create=True), \
            patch.object(os, "getpgrp",
                         side_effect=OSError("no group"),
                         create=True), \
            patch.object(os, "killpg",
                         side_effect=lambda *a: killpg_calls.append(a),
                         create=True):
        note = process_kill._kill_tree_step(424242, proc, 1.0)
    assert note is not None and "getpgrp" in note
    assert killpg_calls == []


def test_own_group_still_refused():
    from friday import process_kill
    proc = _Proc()
    with patch.object(process_kill.os, "name", "posix"), \
            patch.object(os, "getpgid", return_value=777,
                         create=True), \
            patch.object(os, "getpgrp", return_value=777,
                         create=True):
        note = process_kill._kill_tree_step(424242, proc, 1.0)
    assert note == "refusing to kill own process group"


def test_warmup_start_error_degrades_health():
    from friday.api.routes.status import _health
    panel = SimpleNamespace(
        degraded_notices=[], daemon_lock_error="",
        warmup_start_error="RuntimeError: warmup boom",
        paused=False, daemon=None)
    ctx = SimpleNamespace(panel=panel, memory=None)
    with patch("friday.kill_control.kill_state",
               return_value=False):
        status, degraded = _health(ctx)
    assert degraded is True
    assert status != "ok"


def test_healthy_panel_still_ok():
    from friday.api.routes.status import _health
    panel = SimpleNamespace(
        degraded_notices=[], daemon_lock_error="",
        warmup_start_error="", paused=False, daemon=None)
    ctx = SimpleNamespace(panel=panel, memory=None)
    with patch("friday.kill_control.kill_state",
               return_value=False):
        assert _health(ctx) == ("ok", False)


def test_signal_module_has_sigkill_or_refusal_is_typed():
    # Windows has no SIGKILL/killpg: the lane must refuse
    # typed, never raise AttributeError into a kill path.
    from friday import process_kill
    proc = _Proc()
    with patch.object(process_kill.os, "name", "posix"), \
            patch.object(os, "killpg", None, create=True):
        note = process_kill._kill_tree_step(424242, proc, 1.0)
    assert note == "no process-group kill on this platform"
