"""Run32 fix lane A holdouts: Windows hard-kill + worker paths.

Windows is simulated on Linux exactly where the run32 classes
lived: signal.SIGKILL and os.killpg/os.getpgid deleted,
os.name="nt", taskkill faked at each exit code, and
PureWindowsPath strings (backslashes, spaces, unicode, UNC)
spliced into the node harness.  Final states are checked
independently: children provably dead or provably untouched,
JS literals decoding byte-for-byte, and the real worker.js
enqueue/ack round trip from a path with spaces/unicode/#.
Voice untouched, no sends, no secrets.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PureWindowsPath

import pytest

from friday.cloudqueue.core import payload_hash
from friday.process_kill import hard_kill_tree

ROOT = Path(__file__).resolve().parents[2]


class FakeProc:
    def __init__(self, pid=4242, returncode=None, kill_error=None,
                 poll_sequence=None):
        self.pid = pid
        self.returncode = returncode
        self.killed = False
        self.terminated = False
        self._kill_error = kill_error
        self._poll_sequence = list(poll_sequence or [])

    def poll(self):
        if self._poll_sequence:
            self.returncode = self._poll_sequence.pop(0)
        return self.returncode

    def kill(self):
        if self._kill_error is not None:
            raise self._kill_error
        self.killed = True
        self.returncode = -9

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def communicate(self, timeout=None):
        return "", ""


def _simulate_windows(monkeypatch, taskkill):
    """os.name=nt, no SIGKILL/killpg/getpgid, faked taskkill.

    ``taskkill(argv)`` returns an exit code or raises.
    Returns the list of taskkill argv lists seen.
    """
    calls = []
    # Prod3-d/suite40: taskkill resolves by absolute path
    # only (never bare, cwd-first on Windows) with a
    # scrubbed env. Give it a real absolute home on PATH.
    # String paths: this helper may run while a previous
    # simulation still has os.name="nt" (Path would become
    # WindowsPath, uninstantiable on POSIX).
    bindir = tempfile.mkdtemp(prefix="taskkill-bin-")
    tool = os.path.join(bindir, "taskkill.exe")
    with open(tool, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n")
    os.chmod(tool, 0o755)
    monkeypatch.setenv("PATH", bindir)
    monkeypatch.delenv("SYSTEMROOT", raising=False)
    monkeypatch.delenv("WINDIR", raising=False)

    def fake_run(argv, **kwargs):
        assert argv[0] == tool, argv
        assert "NVIDIA_API_KEY" not in kwargs.get("env", {})
        calls.append(list(argv))
        result = taskkill(argv)
        return subprocess.CompletedProcess(argv, result)

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.delattr(signal, "SIGKILL", raising=False)
    monkeypatch.delattr(os, "killpg", raising=False)
    monkeypatch.delattr(os, "getpgid", raising=False)
    monkeypatch.setattr(subprocess, "run", fake_run)
    assert not hasattr(signal, "SIGKILL")
    assert not hasattr(os, "killpg")
    return calls


# ------------------------------------------------------------------
# Hard-kill semantics under simulated Windows
# ------------------------------------------------------------------

def test_win_taskkill_success_is_tree_kill(monkeypatch):
    calls = _simulate_windows(monkeypatch, lambda argv: 0)
    proc = FakeProc(pid=4242)
    outcome = hard_kill_tree(proc)
    assert outcome.delivered and outcome.tree
    assert outcome.errors == ()
    assert not proc.killed            # tree kill sufficed
    assert len(calls) == 1
    assert os.path.isabs(calls[0][0])
    assert os.path.basename(calls[0][0]) == "taskkill.exe"
    assert calls[0][1:] == ["/PID", "4242", "/T", "/F"]


def test_win_taskkill_failure_falls_back_to_direct(monkeypatch):
    # Run32 escalation defect: taskkill exit 1 was read as
    # success and "killed" reported over a live child.
    _simulate_windows(monkeypatch, lambda argv: 1)
    proc = FakeProc()
    outcome = hard_kill_tree(proc)
    assert outcome.delivered and not outcome.tree
    assert proc.killed                # TerminateProcess leg
    assert any("taskkill exit 1" in e for e in outcome.errors)


def test_win_taskkill_128_live_child_still_direct_killed(
        monkeypatch):
    _simulate_windows(monkeypatch, lambda argv: 128)
    proc = FakeProc()                 # poll() stays None: alive
    outcome = hard_kill_tree(proc)
    assert outcome.delivered and not outcome.tree
    assert proc.killed


def test_win_taskkill_128_dead_child_is_tree_proven(monkeypatch):
    _simulate_windows(monkeypatch, lambda argv: 128)
    # Alive at entry, dead by the post-taskkill re-poll.
    proc = FakeProc(poll_sequence=[None, 0])
    outcome = hard_kill_tree(proc)
    assert outcome.delivered and outcome.tree
    assert not proc.killed


@pytest.mark.parametrize("failure", [
    FileNotFoundError("taskkill missing"),
    subprocess.TimeoutExpired("taskkill", 10),
    PermissionError("denied"),
])
def test_win_taskkill_unusable_falls_back(monkeypatch, failure):
    def taskkill(argv):
        raise failure
    _simulate_windows(monkeypatch, taskkill)
    proc = FakeProc()
    outcome = hard_kill_tree(proc)
    assert outcome.delivered and not outcome.tree
    assert proc.killed and outcome.errors


def test_win_all_kills_fail_is_honest_failure(monkeypatch):
    _simulate_windows(monkeypatch, lambda argv: 1)
    proc = FakeProc(kill_error=PermissionError("nope"))
    outcome = hard_kill_tree(proc)
    assert not outcome.delivered and not outcome.tree
    assert any("taskkill exit 1" in e for e in outcome.errors)
    assert any("proc.kill" in e for e in outcome.errors)


def test_already_dead_never_taskkilled_by_reused_pid(monkeypatch):
    calls = _simulate_windows(monkeypatch, lambda argv: 0)
    proc = FakeProc(returncode=0)
    outcome = hard_kill_tree(proc)
    assert outcome.delivered and outcome.tree
    assert calls == [] and not proc.killed


@pytest.mark.parametrize("pid", [True, 0, -5, "4242", None, 4.5])
def test_unusable_pid_skips_tree_kill(monkeypatch, pid):
    calls = _simulate_windows(monkeypatch, lambda argv: 0)
    proc = FakeProc(pid=pid)
    outcome = hard_kill_tree(proc)
    assert outcome.delivered and not outcome.tree
    assert calls == [] and proc.killed


def test_own_pid_refused(monkeypatch):
    calls = _simulate_windows(monkeypatch, lambda argv: 0)
    proc = FakeProc(pid=os.getpid())
    outcome = hard_kill_tree(proc)
    assert not outcome.delivered and not outcome.tree
    assert calls == [] and not proc.killed


def test_malformed_proc_is_typed_failure(monkeypatch):
    _simulate_windows(monkeypatch, lambda argv: 0)
    outcome = hard_kill_tree(987654)   # no pid/poll/kill at all
    assert not outcome.delivered and not outcome.tree
    assert outcome.errors


def test_terminal_and_repair_mappings_under_windows(monkeypatch):
    import friday.repair.core as repair
    from friday.terminal.runner import TerminalRunner

    _simulate_windows(monkeypatch, lambda argv: 0)
    assert TerminalRunner._kill_tree(FakeProc()) == ""
    assert repair._kill_tree(FakeProc()) is True

    _simulate_windows(monkeypatch, lambda argv: 1)
    proc = FakeProc()
    note = TerminalRunner._kill_tree(proc)
    # Direct-only kill stays a named error: helpers may live.
    assert "taskkill exit 1" in note and proc.killed
    assert repair._kill_tree(FakeProc()) is True

    _simulate_windows(monkeypatch, lambda argv: 128)
    assert TerminalRunner._kill_tree(FakeProc()) != ""


def test_escalation_reap_actually_kills_when_taskkill_fails(
        monkeypatch, tmp_path):
    """End state, not sentinel: _run_cli says "killed" only
    over a child that is provably dead afterwards."""
    from friday.escalation.core import CliDelegationAdapter

    pidfile = tmp_path / "child.pid"
    real_popen, real_run = subprocess.Popen, subprocess.run
    real_os_name = os.name
    spawned = []

    def fake_run(argv, **kwargs):
        if argv and os.path.basename(
                str(argv[0])).lower().startswith("taskkill"):
            return subprocess.CompletedProcess(argv, 1)
        return real_run(argv, **kwargs)

    def fake_popen(argv, **kwargs):
        kwargs.pop("creationflags", None)  # POSIX rejects it
        proc = real_popen(argv, **kwargs)
        spawned.append(proc)
        if real_os_name == "posix":
            # Windows Popen.kill() is TerminateProcess and
            # never names SIGKILL; POSIX Popen.kill() does,
            # and SIGKILL is deleted below, so emulate the
            # Windows leg with the numeric hard kill. On
            # real Windows os.kill(pid, 9) is NOT
            # TerminateProcess and raises, so the genuine
            # Popen.kill must stay (run33).
            proc.kill = lambda: os.kill(proc.pid, 9)
        return proc

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.delattr(signal, "SIGKILL", raising=False)
    monkeypatch.delattr(os, "killpg", raising=False)
    monkeypatch.delattr(os, "getpgid", raising=False)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    code = ("import os, time, pathlib;"
            f"pathlib.Path({str(pidfile)!r})"
            ".write_text(str(os.getpid()));time.sleep(60)")
    pid = None
    try:
        text, result = CliDelegationAdapter._run_cli(
            [sys.executable, "-c", code], "prompt", 60,
            kill=lambda: pidfile.exists())
        assert (text, result) == ("", "killed")
        pid = int(pidfile.read_text(encoding="utf-8"))
    finally:
        monkeypatch.undo()
    # Independent end state after simulation is torn down,
    # proven through the Popen handle: os.kill(pid, 0) is
    # not a liveness probe on Windows and signal.SIGKILL
    # does not exist there (run33 AttributeError).
    assert spawned and spawned[0].pid == pid
    proc = spawned[0]
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)
        raise AssertionError(f"child {pid} survived 'killed'")
    assert proc.returncode is not None


# ------------------------------------------------------------------
# POSIX tree kill: real processes, real end states
# ------------------------------------------------------------------

def _wait_dead(pid, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        time.sleep(0.05)
    return False


@pytest.mark.skipif(os.name != "posix", reason="POSIX leg")
def test_posix_tree_kill_reaps_grandchild(tmp_path):
    ready = tmp_path / "pids.txt"
    code = (
        "import os, subprocess, sys, time, pathlib\n"
        "g = subprocess.Popen([sys.executable, '-c',"
        " 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(ready)!r}).write_text("
        "f'{os.getpid()} {g.pid}')\n"
        "time.sleep(60)\n")
    proc = subprocess.Popen(
        [sys.executable, "-c", code], start_new_session=True)
    try:
        deadline = time.time() + 10
        while not ready.exists() and time.time() < deadline:
            time.sleep(0.05)
        child_pid, grandchild_pid = (
            int(x) for x in ready.read_text(encoding='utf-8').split())
        outcome = hard_kill_tree(proc)
        assert outcome.delivered and outcome.tree, outcome
        proc.wait(timeout=5)
        assert _wait_dead(child_pid)
        assert _wait_dead(grandchild_pid), "grandchild survived"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


@pytest.mark.skipif(os.name != "posix", reason="POSIX leg")
def test_posix_own_group_child_direct_killed_not_group():
    # No start_new_session: child shares our process group.
    # Group-killing it would kill the test runner too.
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert os.getpgid(proc.pid) == os.getpgrp()
        outcome = hard_kill_tree(proc)
        assert outcome.delivered and not outcome.tree
        assert any("own process group" in e
                   for e in outcome.errors)
        proc.wait(timeout=5)
        assert proc.returncode is not None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


@pytest.mark.skipif(os.name != "posix", reason="POSIX leg")
def test_posix_without_sigkill_or_killpg_direct_fallback(
        monkeypatch):
    monkeypatch.delattr(signal, "SIGKILL", raising=False)
    monkeypatch.delattr(os, "killpg", raising=False)
    monkeypatch.delattr(os, "getpgid", raising=False)
    proc = FakeProc()
    outcome = hard_kill_tree(proc)
    assert outcome.delivered and not outcome.tree
    assert proc.killed


# ------------------------------------------------------------------
# Test-harness legs: Server.stop(hard=) and node harness render
# ------------------------------------------------------------------

def _load_test_module(name):
    path = ROOT / "tests" / "friday" / name
    spec = importlib.util.spec_from_file_location(
        path.stem + "_run32", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_server_stop_hard_without_sigkill(monkeypatch, tmp_path):
    module = _load_test_module("test_prod_e2e_a_holdouts.py")
    monkeypatch.delattr(signal, "SIGKILL", raising=False)
    srv = module.Server(tmp_path)
    srv.proc = FakeProc()
    srv.stop(hard=True)
    assert srv.proc.killed and not srv.proc.terminated
    srv.proc = FakeProc()
    srv.stop()
    assert srv.proc.terminated and not srv.proc.killed


def _rendered_literals(rendered):
    worker = re.search(r'import worker from ("(?:[^"\\]|\\.)*");',
                       rendered).group(1)
    secret = re.search(r'const SECRET = ("(?:[^"\\]|\\.)*");',
                       rendered).group(1)
    schema = re.search(
        r'fs\.readFileSync\(("(?:[^"\\]|\\.)*"), "utf8"\)',
        rendered).group(1)
    return (json.loads(worker), json.loads(schema),
            json.loads(secret))


def test_node_harness_windows_paths_decode_exactly():
    module = _load_test_module("test_prod_e2e_c_holdouts.py")
    worker_uri = PureWindowsPath(
        r"C:\Users\runner admin\üser #1\repo"
        r"\cloudflare-queue\worker.js").as_uri()
    # \r, \t, \uXXXX and a literal placeholder segment are
    # the mangling/rewrite traps in one path.
    schema = str(PureWindowsPath(
        r"C:\Users\runner\__SECRET__\tab\cloudflare-queue"
        r"\schema.sql"))
    secret = 's3"cret\\with\nnewline __SCHEMA__'
    rendered = module._render_node_harness(
        worker_uri, schema, secret)
    assert _rendered_literals(rendered) == (
        worker_uri, schema, secret)
    # UNC worker URI and unicode/astral schema path too.
    unc_uri = PureWindowsPath(
        r"\\server\share dir\worker.js").as_uri()
    schema2 = str(PureWindowsPath(
        "D:\\données \U0001F600\\schema.sql"))
    rendered = module._render_node_harness(
        unc_uri, schema2, secret)
    assert _rendered_literals(rendered) == (
        unc_uri, schema2, secret)
    assert unc_uri == "file://server/share%20dir/worker.js"


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available")
def test_worker_round_trip_from_tricky_path(tmp_path):
    """Real worker.js + schema.sql copied under spaces,
    unicode and #: enqueue/ack final states still hold."""
    module = _load_test_module("test_prod_e2e_c_holdouts.py")
    tricky = tmp_path / "sp ace ü #1" / "cloudflare-queue"
    tricky.mkdir(parents=True)
    for name in ("worker.js", "schema.sql"):
        shutil.copyfile(ROOT / "cloudflare-queue" / name,
                        tricky / name)
    harness = tmp_path / "harness.mjs"
    harness.write_text(
        module._render_node_harness(
            (tricky / "worker.js").as_uri(),
            str(tricky / "schema.sql"), module.SECRET),
        encoding="utf-8")
    payload = {"note": "हिंदी"}
    task = {"idempotency_key": "k1", "goal": "Research!",
            "kind": "research", "payload": payload,
            "payload_hash": payload_hash(
                "Research!", "research", payload),
            "version": 1}
    gui = {"idempotency_key": "g1", "goal": "open gmail",
           "kind": "gui", "payload": {},
           "payload_hash": payload_hash("open gmail", "gui", {}),
           "version": 1}
    research = {"idempotency_key": "r1", "goal": "research x",
                "kind": "research", "payload": {},
                "payload_hash": payload_hash(
                    "research x", "research", {}),
                "version": 1}
    expiry = {"goal": "expiry probe", "kind": "gui",
              "payload": {},
              "payload_hash": payload_hash(
                  "expiry probe", "gui", {}),
              "version": 1}
    proc = subprocess.run(
        ["node", str(harness)],
        input=json.dumps({
            "task": task,
            "task_diff": {**task, "payload": {"a": 2},
                          "payload_hash": payload_hash(
                              "Research!", "research",
                              {"a": 2})},
            "gui": gui, "research": research,
            "expiry_task": expiry}),
        capture_output=True, text=True, encoding="utf-8",
        timeout=60, env=module._child_env())
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    for tag in ("new", "old"):
        assert out[tag + "_create"]["status"] == 201
        assert out[tag + "_ack"]["body"]["acked"] == ["k1"]
        assert out[tag + "_row"] == {"status": "done",
                                     "acked": True}
        assert out[tag + "_cron"]["g1"] == "ready_gui"
