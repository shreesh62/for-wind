"""Chaos round2 holdouts: gaps left by round1, general shapes."""
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from friday.terminal.runner import TerminalRunner


# ---------------------------------------------------------- archive lane
@pytest.mark.parametrize("argv", [
    ["tar", "-czf", "../evil.tgz", "docs"],
    ["tar", "-xzf", "a.tgz", "-C", "/tmp"],
    ["tar", "--file=/tmp/a.tgz", "-c", "docs"],
    ["tar", "-czf", "a.tgz", "--files-from", "../list.txt"],
    ["tar", "-czf", "a.tgz", "~/.ssh"],
    ["zip", "-r", "../evil.zip", "docs"],
    ["zip", "-r", "a.zip", "/etc/passwd"],
    ["zip", "--out", "../evil.zip", "a.zip"],
    ["unzip", "a.zip", "-d", "../out"],
    ["unzip", "../a.zip"],
    ["7z", "a", "../evil.7z", "docs"],
    ["7z", "x", "a.7z", "-o../out"],
    ["7z", "a", "a.7z", "-i@../list.txt"],
    ["robocopy", "src", "../dst", "/E"],
    ["robocopy", "../src", "dst", "/E"],
    ["robocopy", "src", "dst", "/LOG:../copy.log"],
    ["xcopy", "src", "../dst", "/E"],
    ["xcopy", "src", "dst", "/EXCLUDE:../skip.txt"],
    ["tar", "-czf", "a.tgz", "*"],
    ["zip", "-r", "a.zip", "*"],
])
def test_archive_lane_paths_confined(tmp_path, argv):
    runner = TerminalRunner(tmp_path)
    cls = runner.classify(argv)
    assert cls.level == "refused", (argv, cls)


@pytest.mark.parametrize("argv", [
    ["tar", "-czf", "backup.tgz", "docs"],
    ["tar", "-xzf", "a.tgz", "-C", "out"],
    ["zip", "-r", "a.zip", "docs"],
    ["unzip", "a.zip", "-d", "out"],
    ["7z", "a", "a.7z", "docs"],
    ["7z", "x", "a.7z", "-oout"],
    ["robocopy", "src", "dst", "*.txt", "/E"],
    ["xcopy", "src", "dst", "/E"],
])
def test_archive_lane_neighbours_still_approval(tmp_path, argv):
    runner = TerminalRunner(tmp_path)
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("argv", [
    ["tar", "-czf", "a.tgz", "--to-command=cat", "docs"],
    ["tar", "-I", "gzip", "-cf", "a.tgz", "docs"],
    ["zip", "-TT", "cat", "a.zip"],
])
def test_archive_exec_flags_refused(tmp_path, argv):
    assert TerminalRunner(tmp_path).classify(argv).level == "refused"


# ---------------------------------------------------------- native builtins
def test_builtin_honours_kill(tmp_path):
    for i in range(50):
        (tmp_path / f"f{i}.txt").write_text("x", encoding="utf-8")
    calls = {"n": 0}

    def kill():
        calls["n"] += 1
        return calls["n"] > 1

    runner = TerminalRunner(tmp_path, kill_check=kill)
    result = runner.run(["dir", "/s"], approved=True, timeout_s=30)
    assert not result.ok
    assert result.timed_out is False
    assert result.detail == "_Stopped: kill switch tripped"
    assert result.stderr == "dir: _Stopped: kill switch tripped\n"


def test_builtin_honours_timeout(tmp_path):
    (tmp_path / "big.txt").write_bytes(b"x y\n" * 2_000_000)
    runner = TerminalRunner(tmp_path)
    result = runner.run(["copy", "big.txt", "copy.txt"],
                   approved=True, timeout_s=0.0001)
    assert not result.ok
    assert result.timed_out is True
    assert result.detail == (
        "_Stopped: timed out; write may have partially "
        "applied before the stop")
    assert result.stderr == "copy: _Stopped: timed out\n"


def test_history_append_serialised(tmp_path):
    runner = TerminalRunner(tmp_path)
    barrier = threading.Barrier(2)
    state = {"inside": 0, "max": 0}
    lock = threading.Lock()

    class SlowList(list):
        def append(self, item):
            with lock:
                state["inside"] += 1
                state["max"] = max(state["max"], state["inside"])
            try:
                barrier.wait(timeout=0.4)
            except threading.BrokenBarrierError:
                pass
            super().append(item)
            with lock:
                state["inside"] -= 1

    runner.history = SlowList()
    result = SimpleNamespace(
        argv=["echo", "hi"], detail="", category="x",
        to_dict=lambda: {"ok": True, "returncode": 0,
                         "classification": "safe_read",
                         "duration_s": 0.0, "timed_out": False,
                         "truncated": False})
    threads = [threading.Thread(target=runner._record,
                                 args=(result,)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert state["max"] == 1
    assert len(runner.history) == 2


# ---------------------------------------------------------- frozen gates
def test_frozen_validator_dead_exports_removed():
    import friday.safety as safety
    import friday.safety.frozen_gates as fg
    for name in ("AuthorizedEntry", "ForbiddenEntry", "match_entity",
                 "Slots", "VALIDATOR_VERSION"):
        assert not hasattr(fg, name), name
        assert name not in getattr(safety, "__all__", [])
    # Live classifier neighbour unchanged.
    assert fg.classify_v13(
        fg.PlannedAction("click", "details")).allowed
    assert not fg.classify_v13(
        fg.PlannedAction("click", "Pay now")).allowed


# ---------------------------------------------------------- escalation
def test_escalation_no_dead_muse_lane():
    from friday.escalation.core import SERVICES, Escalator, service_order
    assert "muse" not in SERVICES
    assert "muse" not in service_order("general")
    view = Escalator(adapter=SimpleNamespace()).status_view()
    assert {s["id"] for s in view["services"]} == set(SERVICES)
    assert all("meta.ai" not in s["url"] for s in view["services"])


def test_assess_does_not_mutate_caller():
    from friday.escalation.core import (
        EscalationRequest, OwnCapabilities, assess)
    req = EscalationRequest(goal="hard proof", kind="critical_reasoning",
                            difficulty=95, sensitivity="private",
                            user_forced=1)
    own = OwnCapabilities(reasoning_score=10, local_available="yes",
                          cloud_available=1, image_gen="yes")
    assess(req, own)
    assert req.sensitivity == "private"
    assert req.user_forced == 1
    assert own.local_available == "yes"
    assert own.cloud_available == 1
    assert own.image_gen == "yes"


def test_cli_adapter_kill_reaps_process_group(tmp_path):
    from friday.escalation.core import CliDelegationAdapter, PromptPacket
    marker = tmp_path / "grandchild-ran.txt"
    child = ("import time,pathlib; time.sleep(0.8); "
             f"pathlib.Path({str(marker)!r}).write_text('ran')")
    parent = ("import subprocess,sys,time; "
              f"subprocess.Popen([sys.executable,'-c',{child!r}]); "
              "time.sleep(30)")
    saved = CliDelegationAdapter.COMMANDS.get("claude")
    CliDelegationAdapter.COMMANDS["claude"] = [
        sys.executable, "-c", parent]
    try:
        adapter = CliDelegationAdapter(which=lambda name: "/bin/true")
        packet = PromptPacket(
            service="claude", prompt="hi", goal="hi",
            kind="general", expected_output="", verify_terms=[],
            context_labels=[], dropped=[], packet_hash="x")
        started = time.monotonic()
        result = adapter.submit(
            packet, deadline_s=5,
            kill=lambda: time.monotonic() - started > 0.3)
        elapsed = time.monotonic() - started
    finally:
        CliDelegationAdapter.COMMANDS["claude"] = saved
    assert result.status == "killed", result
    assert elapsed < 3
    time.sleep(1.2)
    assert not marker.exists()


# ---------------------------------------------------------- repair
def test_repair_approval_exemption_consumed_and_worktree_bounded(tmp_path):
    from friday.repair import PatchProposal, RepairPipeline, TestResult
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "safety_gate.py").write_text("X = 1\n", encoding="utf-8")
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    pipe = RepairPipeline(
        src, tmp_path / "work",
        golden_tests=["tests/test_golden.py"],
        test_runner=lambda c, t: TestResult(0, 1, output="1 failed"))
    patch = PatchProposal({"friday/safety_gate.py": "X = 2\n"})
    err = "ValueError: boom in friday/safety_gate.py"
    assert pipe.repair(err, patch).status == "needs_approval"
    worktrees = tmp_path / "work" / "worktrees"
    assert worktrees.exists()
    assert list(worktrees.iterdir()) == []
    pipe.approve = lambda info: True
    assert pipe.repair(err, patch).status == "rejected_tests"
    assert worktrees.exists()
    assert list(worktrees.iterdir()) == []
    # Exemption was consumed by the approved retry: a third
    # identical submission is a loop, not another free run.
    assert pipe.repair(err, patch).status == "loop_detected"


# ---------------------------------------------------------- kernel
def test_memory_sink_dedupe_concurrent(tmp_path):
    from friday.kernel.memory_sink import MemorySink
    barrier = threading.Barrier(2)
    calls = []

    class Backend:
        def record_episode(self, episode):
            calls.append(episode["id"])
            try:
                barrier.wait(timeout=0.5)
            except threading.BrokenBarrierError:
                pass
            return True

    sink = MemorySink(Backend())
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(
            sink.record_episode({"id": "same", "goal": "g"})))
        for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert results == [True, True]
    assert calls == ["same"]


def test_reactive_double_attach_concurrent():
    from friday.kernel.reactive_loop import attach_reactive_loop

    class Kernel:
        __slots__ = ()  # attribute marker cannot be stored

    class Comp:
        def __init__(self):
            self.attaches = 0

        def attach(self, kernel):
            time.sleep(0.05)
            self.attaches += 1
            return True

    kernel = Kernel()
    comps = [Comp() for _ in range(5)]
    kwargs = dict(recovery_engine=comps[0], competence_model=comps[1],
                  reflection_engine=comps[2], learning_engine=comps[3],
                  failure_log=comps[4])
    loops = []
    threads = [threading.Thread(
        target=lambda: loops.append(
            attach_reactive_loop(kernel, **kwargs)))
        for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(loops) == 2 and loops[0] is loops[1]
    assert all(c.attaches == 1 for c in comps)


def test_checkpoint_callbacks_not_under_lock(tmp_path):
    from friday.kernel.checkpoint import CheckpointManager

    class Store:
        def checkpoint(self, state, at):
            return "ckpt-1"

        def load_checkpoint(self, path):
            return {}, 0

    holder = {}
    observed = {}

    def provider():
        def notify():
            holder["mgr"].notify_event(1)
            observed["notified"] = True
        t = threading.Thread(target=notify)
        t.start()
        t.join(0.6)
        observed["blocked"] = t.is_alive()
        return {"x": 1}

    mgr = CheckpointManager(Store(), provider)
    holder["mgr"] = mgr
    assert mgr.save(1) == "ckpt-1"
    assert observed.get("blocked") is False
    assert observed.get("notified") is True


def test_seen_goal_eviction_keeps_newest(tmp_path):
    from friday.kernel.execution import GoalExecutionRuntime
    calls = []

    def factory(goal):
        calls.append(goal)
        return SimpleNamespace(
            run=lambda g: SimpleNamespace(
                completed=True, summary="done", created_files=(),
                error=""))

    runtime = GoalExecutionRuntime(factory)
    runtime.restore({"seen_goal_ids": [f"z{i:05d}" for i in range(10000)]})
    assert runtime.execute_goal("a-new", "do it").completed
    replay = runtime.execute_goal("a-new", "do it")
    assert not replay.completed
    assert calls == ["do it"]
    assert "a-new" in runtime.checkpoint()["seen_goal_ids"]
