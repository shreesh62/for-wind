"""Chaos/spec-audit holdouts (2026-12-24): duplicate/race claims.

Deterministic interleavings, fakes only: no PC, network, browser,
real sends or secrets. Each test fails on the pre-fix base.
"""
import threading
from types import SimpleNamespace


def _engine():
    from friday.conversation.engine import ConversationEngine
    panel = SimpleNamespace(
        profile_dir=None, paused=False,
        kill=SimpleNamespace(tripped=False),
        memory=SimpleNamespace(add_event=lambda *a, **k: None),
        profile=SimpleNamespace(settings={}, timezone="Asia/Kolkata"),
        approvals={}, tasks={})
    return ConversationEngine(panel, clock=lambda: 1_000_000.0)


def _confirm(engine, calls, cancels):
    from friday.conversation.parser import Parsed
    engine._confirm(
        "chat", Parsed("operator_task"), "do it?",
        lambda: calls.append(1) or {
            "intent": "operator_task", "answer": "done",
            "status": "done", "task": None},
        on_cancel=lambda: cancels.append(1))
    return engine._pending["chat"]


def test_duplicate_confirm_race_executes_action_once():
    engine, calls, cancels = _engine(), [], []
    pending = _confirm(engine, calls, cancels)
    parsed = engine._parse("haan")
    # Two threads snapshot the same pending before either resolves:
    # the second resolve is the losing interleaving.
    first = engine._resolve_pending("chat", pending, "haan", parsed)
    second = engine._resolve_pending("chat", pending, "haan", parsed)
    assert first["status"] == "done"
    assert calls == [1]
    assert second == {
        "path": "conversation", "mode": "act",
        "intent": "operator_task",
        "answer": "Nothing pending to confirm. "
                  "Koi command bolo.",
        "status": "idle", "task": None}
    assert cancels == []


def test_cancel_then_stale_confirm_never_executes():
    engine, calls, cancels = _engine(), [], []
    pending = _confirm(engine, calls, cancels)
    engine._resolve_pending(
        "chat", pending, "nahi", engine._parse("nahi"))
    engine._resolve_pending(
        "chat", pending, "haan", engine._parse("haan"))
    assert calls == []
    assert cancels == [1]


def test_confirm_then_stale_cancel_never_cleans_up():
    engine, calls, cancels = _engine(), [], []
    pending = _confirm(engine, calls, cancels)
    engine._resolve_pending(
        "chat", pending, "haan", engine._parse("haan"))
    engine._resolve_pending(
        "chat", pending, "nahi", engine._parse("nahi"))
    assert calls == [1]
    assert cancels == []


def test_stale_pending_does_not_clobber_newer_pending():
    engine, calls, cancels = _engine(), [], []
    stale = _confirm(engine, calls, cancels)
    newer_calls, newer_cancels = [], []
    _confirm(engine, newer_calls, newer_cancels)
    assert cancels == [1]  # replaced confirm cleaned up once
    engine._resolve_pending(
        "chat", stale, "haan", engine._parse("haan"))
    assert calls == [] and newer_calls == []
    # The newer confirm is still the live one and resolves once.
    out = engine.handle("haan", session="chat")
    assert out["status"] == "done"
    assert newer_calls == [1]


def test_missing_kill_switch_state_fails_closed_not_crash():
    engine, calls, cancels = _engine(), [], []
    _confirm(engine, calls, cancels)
    del engine.panel.kill  # corrupt panel: unknown, never "not killed"
    out = engine.handle("haan", session="chat")
    assert calls == []
    assert out["status"] == "killed"


def test_async_and_generator_handlers_are_not_delivered():
    from friday.events.bus import EventBus
    from friday.events.event import make_event
    ran = []

    async def async_handler(event):
        ran.append("async")

    def gen_handler(event):
        ran.append("gen")
        yield

    for handler in (async_handler, gen_handler):
        bus = EventBus()
        bus.subscribe("x.*", handler)
        delivered = bus.publish(
            make_event("x.y", source="t", logical_time=1))
        assert delivered == 0
        assert bus.error_count == 1
    assert ran == []


def test_permission_attach_concurrent_never_double_subscribes():
    from friday.safety.permission import PermissionManager
    manager = PermissionManager()
    subscribed = []

    class Kernel:
        def __init__(self, name):
            self.name = name

        def subscribe(self, pattern, handler):
            subscribed.append(self.name)
            # Hold subscribe open so a racing attach can enter
            # the unattached check too (pre-fix interleaving).
            threading.Event().wait(0.3)
            return "sub-" + self.name

        def health(self):
            return {"tick": 0}

    results = []
    threads = [threading.Thread(
        target=lambda k=Kernel(str(i)): results.append(
            manager.attach(k))) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(subscribed) == 1
    assert sorted(results) == [False, True]


def test_vault_delete_set_race_never_resurrects_or_hides(tmp_path,
                                                        monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    from friday.safety.vault import SecretVault
    vault = SecretVault()
    vault.set("API_KEY", "first-value")
    # Serialised operations: whatever order delete/set land in,
    # keys()/persisted()/get() must agree afterwards.
    threads = [
        threading.Thread(target=vault.delete, args=("API_KEY",)),
        threading.Thread(target=vault.set,
                         args=("API_KEY", "second-value")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    value = vault.get("API_KEY")
    if value is None:
        assert vault.keys() == []
        assert vault.persisted("API_KEY") is None
    else:
        assert value == "second-value"
        assert vault.keys() == ["API_KEY"]
        assert vault.persisted("API_KEY") is False
    import threading as _threading
    assert isinstance(vault._lock,
                      type(_threading.RLock()))


def test_goal_runtime_second_kernel_initialize_refused():
    from friday.kernel.execution import GoalExecutionRuntime
    runtime = GoalExecutionRuntime(
        lambda text: SimpleNamespace(run=lambda t: None))
    subscriptions = []

    class Kernel:
        def __init__(self, name):
            self.name = name

        def subscribe(self, pattern, handler):
            subscriptions.append(self.name)
            return "sub-" + self.name

    runtime.initialize(Kernel("one"))
    runtime.initialize(Kernel("two"))
    # The first subscription is still live; subscribing the
    # second kernel would double-deliver every goal.
    assert subscriptions == ["one"]
    assert runtime._kernel.name == "one"


def test_repair_promote_refuses_when_source_changed_during_proof(
        tmp_path):
    from friday.repair.core import (
        PatchProposal, RepairPipeline, TestResult)
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text(
        "def add(a, b):\n    return a - b\n", encoding="utf-8")
    (src / "tests" / "test_calc.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")

    def runner(cwd, targets):
        # A concurrent edit lands in the real source while the
        # isolated copy is being proven.
        (src / "friday" / "calc.py").write_text(
            "def add(a, b):\n    return a * b  # human edit\n",
            encoding="utf-8")
        return TestResult(5, 0)

    pipe = RepairPipeline(
        src, tmp_path / "work",
        golden_tests=["tests/test_calc.py"], test_runner=runner)
    out = pipe.repair(
        "Traceback (most recent call last):\nValueError: boom",
        PatchProposal(
            {"friday/calc.py": "def add(a, b):\n    return a + b\n"}))
    assert out.status == "failed_rolled_back"
    assert out.detail == (
        "source changed during proof (friday/calc.py); "
        "promotion refused and the intervening edit kept, "
        "original not rolled back over it")
    # The intervening human edit is neither clobbered by the
    # promotion nor by a rollback to the stale snapshot.
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == \
        "def add(a, b):\n    return a * b  # human edit\n"
