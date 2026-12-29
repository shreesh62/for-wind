"""Run33 fix lane C unseen holdouts.

Owned failures: blind13 except-handler inventory drift,
surf12 silent-handler inventory 13 == 12 (14 at the vision
grounding head), and the prod_e2e_a restart-after-hard-kill
health reading degraded on Windows.

Windows restart root cause pinned here: a terminated process
whose parent still holds a handle keeps its pid openable, so
OpenProcess success is not liveness. _pid_alive must read the
wait state (signalled = exited) or the daemon lock holder
record of the hard-killed predecessor reads live, the restart
refuses the lock, and health is degraded until the heartbeat
goes stale. Simulated with a fake kernel32 on any host.
"""
from __future__ import annotations

import json
import os
import socket
import time
from types import SimpleNamespace

import pytest


# ---------------------------------------------------------- pid alive
class _FakeKernel32:
    """kernel32 double: OpenProcess/Wait/Close with a script."""

    def __init__(self, *, handle=0x1234, wait=0x102, error=0):
        self._handle = handle
        self._wait = wait
        self._error = error
        self.opened_with = None
        self.closed = []
        self.waited = []

        # Plain functions, not bound methods: production
        # sets restype/argtypes on them like real ctypes
        # function pointers, which bound methods refuse.
        def open_process(access, inherit, pid):
            self.opened_with = (access, inherit, pid)
            return self._handle

        def wait_for_single_object(handle, timeout_ms):
            self.waited.append((handle, timeout_ms))
            return self._wait

        def close_handle(handle):
            self.closed.append(handle)
            return 1

        self.OpenProcess = open_process
        self.WaitForSingleObject = wait_for_single_object
        self.CloseHandle = close_handle


def _pid_alive_windows(monkeypatch, kernel32, pid=4242):
    import ctypes

    import friday.daemon.lock as lock

    monkeypatch.setattr(lock.os, "name", "nt")
    monkeypatch.setattr(
        ctypes, "WinDLL", lambda *a, **k: kernel32,
        raising=False)
    monkeypatch.setattr(
        ctypes, "get_last_error",
        lambda: kernel32._error, raising=False)
    return lock._pid_alive(pid)


def test_pid_alive_terminated_but_handle_held_is_dead(
        monkeypatch):
    # The run33 restart shape: predecessor hard-killed, the
    # harness still holds its process handle, OpenProcess
    # succeeds, but the process object is signalled.
    kernel32 = _FakeKernel32(handle=0x99, wait=0)
    assert _pid_alive_windows(monkeypatch, kernel32) is False
    access, _inherit, pid = kernel32.opened_with
    assert pid == 4242
    # SYNCHRONIZE is required to wait on the handle at all.
    assert access & 0x00100000
    assert kernel32.waited == [(0x99, 0)]
    assert kernel32.closed == [0x99]


def test_pid_alive_running_process_still_alive(monkeypatch):
    kernel32 = _FakeKernel32(handle=0x99, wait=0x102)
    assert _pid_alive_windows(monkeypatch, kernel32) is True
    assert kernel32.closed == [0x99]


def test_pid_alive_wait_failure_is_unknown_alive(monkeypatch):
    # WAIT_FAILED / any non-signalled, non-timeout result is
    # unknown, never proof of death: fail closed.
    kernel32 = _FakeKernel32(handle=0x99, wait=0xFFFFFFFF)
    assert _pid_alive_windows(monkeypatch, kernel32) is True
    assert kernel32.closed == [0x99]


@pytest.mark.parametrize("error,alive", [(87, False), (5, True),
                                         (6, True)])
def test_pid_alive_open_failure_error_codes(monkeypatch,
                                            error, alive):
    kernel32 = _FakeKernel32(handle=0, error=error)
    assert _pid_alive_windows(monkeypatch, kernel32) is alive
    assert kernel32.closed == []


def test_lock_takeover_fresh_record_dead_pid(tmp_path,
                                              monkeypatch):
    # Fresh heartbeat must not resurrect a dead holder: the
    # hard-killed predecessor's record is stale the moment
    # its pid is provably dead, however fresh the beat is.
    import friday.daemon.lock as lock_mod
    from friday.daemon.lock import SingleInstanceLock

    path = tmp_path / "daemon.lock"
    path.write_text(json.dumps({
        "pid": 424242, "host": socket.gethostname(),
        "token": "predecessor", "heartbeat": time.time(),
        "started_epoch": time.time()}).ljust(4096),
        encoding="utf-8")
    monkeypatch.setattr(lock_mod, "_pid_alive",
                        lambda pid: False)
    lock = SingleInstanceLock(path)
    lock.acquire()
    try:
        assert lock.held
        assert lock.holder["pid"] == os.getpid()
    finally:
        lock.release()


# ------------------------------------------------------- process kill
def test_process_kill_own_group_guard_failure_fails_closed(
        monkeypatch):
    # getpgrp raising must not pass into a group kill that
    # could be our own group: typed tree error, direct kill
    # still delivered, killpg never called.
    from friday.process_kill import hard_kill_tree

    killed_groups = []
    monkeypatch.setattr(os, "killpg",
                        lambda pgid, sig: killed_groups.append(
                            pgid), raising=False)
    monkeypatch.setattr(os, "getpgid",
                        lambda pid: 777, raising=False)

    def boom():
        raise OSError("getpgrp unavailable")

    monkeypatch.setattr(os, "getpgrp", boom, raising=False)
    monkeypatch.setattr(os, "name", "posix")

    class Proc:
        pid = 31337

        def __init__(self):
            self.killed = False

        def poll(self):
            return None

        def kill(self):
            self.killed = True

    proc = Proc()
    outcome = hard_kill_tree(proc)
    assert killed_groups == []
    assert proc.killed is True
    assert outcome.delivered is True
    assert outcome.tree is False
    assert any("getpgrp" in e for e in outcome.errors)


# ------------------------------------------------------------ surfaces
def _bare_surface():
    from friday.human.surfaces import DesktopSurface

    return object.__new__(DesktopSurface)


def test_ocr_bounds_conversion_failure_recorded_not_silent(
        tmp_path):
    from PIL import Image

    surface = _bare_surface()

    class Hostile(float):
        def __float__(self):
            raise RuntimeError("hostile bounds")

    element = SimpleNamespace(
        label="Inbox", bounds=(Hostile(1.0), 2.0, 30.0, 10.0))
    surface._ocr_fallback = SimpleNamespace(
        read=lambda path: SimpleNamespace(elements=[element]))
    image = tmp_path / "frame.png"
    Image.new("RGB", (100, 50)).save(image)
    rows = surface._ocr_for_vision(str(image), (0, 0, 100, 50))
    # Fail-closed unlocatable row, label kept, failure named.
    assert rows == [("Inbox", None)]
    assert "bounds" in surface.last_vision_error
    assert "RuntimeError" in surface.last_vision_error


def test_media_vision_malformed_row_recorded_not_silent():
    surface = _bare_surface()
    out = surface._media_vision_candidates(
        [("only", "three", "fields"), None, 42])
    assert out == []
    assert "_media_vision_candidates" in \
        surface.last_vision_error
