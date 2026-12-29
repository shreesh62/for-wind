"""Overnight tests11 holdouts: 536-627 line tier literal audit.

26 files / 15,177 lines smallest-first (routines.py 536 through
api/dependencies.py 627). General mechanisms, unseen shapes.
VM/fakes only, voice off, T21 gated.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


def test_routine_dm_respelled_action_and_password_target(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    rec = store.record(
        "dm:instagram:person", "messaging",
        [RoutineStep(action=" Type ", target="message box",
                     text="private hello", expect="private hello")])
    assert rec.steps[0].action == "type"
    assert rec.steps[0].text == "" and rec.steps[0].expect == ""
    assert "private hello" not in (
        tmp_path / "routines.json").read_text(encoding="utf-8")
    # Fullwidth password target: typed text never persists.
    step = RoutineStep(action="type", target="ｐａｓｓｗｏｒｄ field",
                       text="hunter2value")
    assert step.to_dict()["text"] == ""


def test_environment_app_path_and_encoded_tab_host():
    from friday.perception.environment import (
        BrowserTab, EnvironmentState, RunningApp)
    env = EnvironmentState(
        running_apps=[RunningApp("chrome.exe", 1)],
        browser_tabs=[
            BrowserTab("https://instagram%2ecom.evil.com/login", "x"),
            BrowserTab("https://www.instagram.com/direct/", "Inbox")])
    assert env.is_app_running(r"C:\Program Files\Chrome\chrome.exe")
    assert env.is_app_running('"chrome.exe"')
    assert not env.is_app_running("notchrome.exe")
    # Encoded-dot host must not match; the real tab still does.
    assert env.is_tab_open("instagram")
    env2 = EnvironmentState(browser_tabs=[
        BrowserTab("https://instagram%2ecom.evil.com/login", "x")])
    assert not env2.is_tab_open("instagram")
    assert env.find_tab("instagram.com/direct") is not None
    assert env.find_tab("instagram.com:443/direct") is not None
    assert env.is_tab_open("instagram.com:443/direct")


def test_constraints_word_spelling_and_error_object():
    from friday.planner._constraints import explicit_failure, has_word
    assert has_word("send email", ["Email"])
    assert has_word("send email", ["ＥＭＡＩＬ"])
    assert has_word("send email", ["e\u200bmail"])
    assert not has_word("send email", ["message"])
    assert explicit_failure({"ok": True, "error": RuntimeError("x")})
    assert explicit_failure({"ok": True, "error": object()})
    assert not explicit_failure({"ok": True, "error": ""})
    assert not explicit_failure({"ok": True, "error": []})
    assert not explicit_failure({"ok": True, "error": 0})


def test_desktop_actions_changed_window_title_refused(monkeypatch):
    import friday.actions.adapters.desktop_actions as mod
    win = SimpleNamespace(title="Bankrupt notes - Editor",
                          left=0, top=0, width=100, height=100,
                          isMinimized=False,
                          activate=lambda: setattr(win, "hit", True))
    fake = SimpleNamespace(
        getWindowsWithTitle=lambda title: [win])
    monkeypatch.setattr(mod, "pyautogui", fake)
    adapter = mod.DesktopActionsAdapter()
    target = SimpleNamespace(window_title="Bank statements",
                             text="", coordinates=None,
                             has_semantic_hint=False)
    resolved = adapter.resolve_element(
        target, SimpleNamespace(active_window=None))
    assert resolved is None or resolved.confidence == 0.0
    res = asyncio.run(adapter.focus_window(target))
    assert not res.is_success and not getattr(win, "hit", False)
    # Hostile semantic hint fails closed, never crashes.
    class Evil:
        window_title = ""
        text = ""
        coordinates = None
        @property
        def has_semantic_hint(self):
            raise RuntimeError("boom")
    assert adapter.can_handle(Evil(), None) is False


def test_system_dry_run_open_and_spawn_guards(monkeypatch, tmp_path):
    import friday.actions.system as mod
    note = tmp_path / "notes.txt"
    note.write_text("hi", encoding="utf-8")
    opened = []
    monkeypatch.setattr(mod.os, "startfile",
                        lambda p: opened.append(p), raising=False)
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    res = mod.SystemActions().open_file(str(note))
    assert res.is_success and res.metadata.get("dry_run") is True
    assert opened == []
    # Protocol / dropped-argument spawns refuse pre-dispatch.
    with pytest.raises(ValueError):
        mod.SystemActions()._spawn("javascript:alert(1)")
    with pytest.raises(ValueError):
        mod.SystemActions()._spawn("rustyfiles", (123,))
    # Changed window title is not focused.
    win = SimpleNamespace(title="Other window", isMinimized=False,
                          activate=lambda: setattr(win, "hit", True))
    monkeypatch.setattr(mod, "pyautogui", SimpleNamespace(
        getWindowsWithTitle=lambda t: [win]))
    res = mod.SystemActions().focus_window("Bank statements")
    assert not res.is_success and not getattr(win, "hit", False)


def test_arithmetic_adjacent_amounts_refuse():
    from friday.human.arithmetic import verbal_arithmetic as v
    for bad in ("five five", "one two three", "twenty twenty",
                "hundred hundred", "thousand thousand",
                "dozen dozen", "50 thousand 500 600",
                "2 thousand thousand", "five hundred five hundred"):
        assert v(bad) is None, bad
    assert v("twenty five") == ("25", "25")
    assert v("ek sau pachvis") == ("125", "125")
    assert v("do lakh pachaas hazaar") == ("250000", "250000")
    assert v("two hundred and fifty") == ("250", "250")
    assert v("0.00000000001 plus 0")[1] != "0"


def test_supervisor_status_collision_and_tail_redaction():
    import io
    from friday.daemon.supervisor import LoopSupervisor, _OutputTail
    sup = LoopSupervisor()
    # Two secret names redact to one key; a third loop owns
    # the naive "#2" suffix, which must not be overwritten.
    for name in ("password: aaa111",
                 "password: [redacted]#2",
                 "password: bbb222"):
        sup.add(name, lambda: None, 60)
    assert len(sup.status()) == 3
    sup2 = LoopSupervisor()
    sup2.add("password: hunter2secret", lambda: None, 60)
    status = sup2.status()
    assert "hunter2secret" not in str(status)
    tail = _OutputTail(io.BytesIO(b"token: hunter2secretvalue\n"))
    tail.join(2)
    assert "hunter2secretvalue" not in tail.tail_text()


def test_paths_arc_quadratic_telemetry_duration():
    from friday.motor.paths import (
        PathSample, arc_points, plan_samples, quadratic_bezier,
        telemetry)
    assert quadratic_bezier([0, 0], [1, 1], [2, 0], 0.5)[1] == 0.5
    with pytest.raises(ValueError):
        arc_points((0, 0), 1e308, 1)
    with pytest.raises(ValueError):
        arc_points((0, 0), 10, 10, end_deg=1e308)
    with pytest.raises(ValueError):
        plan_samples([(0, 0), (100, 0)], duration_ms=0)
    bad = [PathSample(100, 0, 0, 10), PathSample(50, 10, 0, 10)]
    assert telemetry(bad).samples == 0
    neg = [PathSample(0, 0, 0, -5), PathSample(100, 10, 0, -5)]
    assert telemetry(neg).samples == 0


def test_speed_frame_odd_and_stage_strictness(monkeypatch):
    from friday.benchmarks import speed
    assert len(speed._frame(8000, 5)) == 10
    assert len(speed._frame(8000, 1)) == 2
    # Strict stage verdicts via run_benchmarks plumbing:
    # a stage reporting ok="false" must not pass its target.
    entry = {"n": 3, "p95_ms": 1.0, "ok": "false"}
    stages = {name: dict(entry) for name in speed.TARGETS_MS}
    for fn in ("bench_voice_frontend", "bench_parser_fastpath",
               "bench_brain_stream", "bench_tts_first_audio",
               "bench_operator_dm", "bench_snapshot",
               "bench_terminal", "bench_memory", "bench_panel"):
        monkeypatch.setattr(speed, fn, lambda reps, s=stages: {})
    monkeypatch.setattr(speed, "bench_voice_frontend",
                        lambda reps: stages)
    monkeypatch.setattr(speed, "bench_stt_tiers", lambda: {})
    report = speed.run_benchmarks(reps=4)
    assert report["all_targets_ok"] is False
    assert not any(v["ok"] for v in report["targets"].values())


def test_fingerprint_unknown_kind_and_corrupt_component():
    from types import SimpleNamespace as NS
    from friday.perception.fingerprint import (
        compute_fingerprint, compute_ui_fingerprint)
    dict_ws = NS(ui_elements={"button": 1}, active_window=None,
                 screenshot_hash="")
    empty_ws = NS(ui_elements=[], active_window=None,
                  screenshot_hash="")
    assert compute_ui_fingerprint(dict_ws) != ""
    assert compute_ui_fingerprint(empty_ws) == ""
    a = compute_fingerprint(empty_ws, capability_version=123)
    b = compute_fingerprint(empty_ws, capability_version=456)
    assert a.digest != b.digest
    assert "123" not in str(a.components)


def test_registry_mutated_bounds_and_choices():
    from friday.profile.registry import SettingSpec
    spec = SettingSpec("x.y", "float", 1.0, "d",
                       minimum=0.0, maximum=2.0)
    object.__setattr__(spec, "maximum", float("nan"))
    with pytest.raises(ValueError):
        spec.validate(999.0)
    choice = SettingSpec("x.z", "choice", "a", "d",
                         choices=["a", "b"])
    object.__setattr__(choice, "choices", "ab")
    with pytest.raises(ValueError):
        choice.validate("a")


def test_learning_explicit_failure_compound_and_zero():
    from friday.learning.engine import LearningEngine, _explicit_failure
    assert _explicit_failure({"verified": True, "status": "send_failed"})
    assert _explicit_failure({"verified": True, "status": "not_done"})
    assert _explicit_failure({"verified": True, "error": 0})
    assert _explicit_failure({"verified": True, "failed": 0})
    assert not _explicit_failure({"verified": True, "error": ""})
    assert not _explicit_failure({"verified": True, "error": False})
    # Re-attach to same kernel does not double-subscribe.
    subs = []
    kernel = SimpleNamespace(
        subscribe=lambda t, h: subs.append(t),
        health=lambda: {"tick": 1}, publish_event=lambda e: None)
    eng = LearningEngine()
    eng.attach(kernel)
    eng.attach(kernel)
    assert len(subs) == 3


def test_execution_contradictory_outcome_not_completed():
    from friday.kernel.execution import GoalExecutionRuntime
    for outcome in (
            SimpleNamespace(completed=True, summary="x",
                            created_files=(), error="",
                            status="send_failed"),
            SimpleNamespace(completed=True, summary="x",
                            created_files=(), error="",
                            ok="banana"),
            SimpleNamespace(completed=True, summary="x",
                            created_files=(), error="",
                            error_obj=None, errors=[RuntimeError()])):
        rt = GoalExecutionRuntime(
            lambda goal, o=outcome: SimpleNamespace(
                run=lambda g: o))
        rt._stopped = False
        rec = rt.execute_goal("g1", "do thing")
        assert rec.completed is False, outcome
    rt = GoalExecutionRuntime(
        lambda goal: SimpleNamespace(run=lambda g: SimpleNamespace(
            completed=True, summary="x", created_files=(),
            error="", status="completed", ok=True)))
    rt._stopped = False
    assert rt.execute_goal("g2", "do thing").completed is True


def test_stores_retrieve_bounds_and_corrupt_rows(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    store = JSONFileStore(str(tmp_path / "m.json"))
    store.store(MemoryEntry(content="browser chrome notes",
                            tier=MemoryTier.WORKING))
    assert store.retrieve("browser")
    assert store.retrieve("x" * 10001) == []
    assert store.retrieve(123) == []
    store._entries[0].expires_at = "never"
    assert store.retrieve("browser") == []


def test_browser_resolve_identity_is_conjunctive():
    from friday.actions.adapters.browser import BrowserAdapter
    el = SimpleNamespace(
        text="Delete account", selector="#save", role="button",
        visible=True, enabled=True, attributes={}, bbox=None,
        clickable=True)
    ws = SimpleNamespace(browser_connected=True,
                         browser_elements=[el])
    adapter = BrowserAdapter(SimpleNamespace())
    target = SimpleNamespace(selector="#save", text="Save",
                             role="button", index=0)
    assert adapter.resolve_element(target, ws) is None
    target2 = SimpleNamespace(selector="#save",
                              text="Delete account",
                              role="link", index=0)
    assert adapter.resolve_element(target2, ws) is None
    target3 = SimpleNamespace(selector="#save",
                              text="Delete account",
                              role="button", index=0)
    assert adapter.resolve_element(target3, ws) is not None


def test_geometry_offscreen_and_nonfinite_transform():
    from friday.overlay.geometry import (
        GeometryRefusal, Monitor, Rect, sendinput_absolute)
    mons = [Monitor(Rect(0, 0, 1920, 1080), primary=True)]
    assert sendinput_absolute((0, 0), mons) == (0, 0)
    with pytest.raises(GeometryRefusal):
        sendinput_absolute((5000, 10), mons)
    with pytest.raises(GeometryRefusal):
        sendinput_absolute((-5, 10), mons)
    with pytest.raises(GeometryRefusal):
        Rect(0, 0, 10, 10).scaled(float("inf"))
    with pytest.raises(GeometryRefusal):
        Rect(0, 0, 10, 10).moved_by(float("nan"), 0)


def test_dom_settle_zero_samples_not_settled():
    from friday.dom_settle import SettleOutcome
    fields = SettleOutcome(settled=True, attempts=0,
                           samples=0).fields()
    assert fields["settled"] is False
    assert fields.get("settle_error")
    ok = SettleOutcome(settled=True, attempts=3,
                       samples=3).fields()
    assert ok == {"settled": True, "settle_timed_out": False}


def test_shell_overwrite_kind_and_journal_redaction(tmp_path):
    from friday.windows.shell import FileOperator
    from friday.windows.uia import SurfaceUnavailable
    src = tmp_path / "a.txt"
    src.write_text("hi", encoding="utf-8")
    dst_dir = tmp_path / "dest"
    dst_dir.mkdir()
    op = FileOperator(recycle_dir=tmp_path / "bin")
    with pytest.raises(SurfaceUnavailable):
        op.move(src, dst_dir, overwrite=True)
    assert src.exists()  # not moved inside the directory
    journal = tmp_path / "journal.jsonl"
    journal.write_text('{"op": "bogus", "source": '
                       '"password: hunter2secret"}\n',
                       encoding="utf-8")
    op2 = FileOperator(journal_path=journal)
    assert "hunter2secret" not in str(
        op2.quarantined_journal_lines)


def test_batch4_server_host_and_kernel_empty(monkeypatch):
    from friday.api.server import (_is_loopback_host, kernel_enabled,
                                   resolve_host_port)
    assert resolve_host_port("LOCALHOST.", 8801) == ("localhost", 8801)
    assert _is_loopback_host("localhost.") is True
    for bad in ("127.1", "2130706433", "999.1.1.1"):
        try:
            resolve_host_port(bad, 8801)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    monkeypatch.setenv("JARVIS_USE_KERNEL_EXECUTION", "")
    monkeypatch.setenv("FRIDAY_USE_KERNEL_EXECUTION", "0")
    assert kernel_enabled() is False


def test_batch4_research_count_and_ipv6_canonical():
    from friday.capabilities.research import ResearchResult, _canonical_url
    assert _canonical_url("https://[2001:db8::1]:443/a") == \
        "https://[2001:db8::1]/a"
    inflated = ResearchResult(
        query="q", sources_read=2,
        source_urls=["https://example.com/a"], gathered_text="x")
    assert inflated.success is False


def test_batch4_profile_control_identity():
    from friday.profile.model import Profile
    p = Profile(user_name="A", assistant_name="Jarvis\x7f",
                wake_phrase="Hey\x00Jarvis")
    assert p.validate()


def test_batch4_browser_del_and_trailing_alias():
    from friday.config.browser_config import (
        ResolvedBrowserChoice, _configured_value_corrupt,
        get_configured_profile)
    env = {"JARVIS_CHROME_PROFILE": "Profile\x7f1"}
    assert get_configured_profile(env) is None
    assert _configured_value_corrupt(env, None) is True
    choice = ResolvedBrowserChoice(
        "C:/Chrome/User Data", "Profile 1.", "x", "selected")
    assert choice.profile_directory is None
    assert choice.to_dict()["profile_directory"] is None


def test_batch4_memory_interfaces_shapes():
    from friday.memory.interfaces import MemoryEntry, MemoryTier, finite_float
    assert finite_float("x", float("nan")) == 0.0
    assert finite_float("x", 10 ** 400) == 0.0
    entry = MemoryEntry(b"hello", " Semantic ")
    assert entry.content == "hello"
    assert entry.tier is MemoryTier.SEMANTIC


def test_batch4_verifier_url_identity():
    from friday.verification.verifier import _url_matches_target
    assert _url_matches_target(
        "https://example.com:443/a?x=1",
        "https://example.com/a?x=1") is True
    assert _url_matches_target(
        "https://example.com/a?x=1",
        "https://example.com/a?x=2") is False
    assert _url_matches_target(
        "https://example.com/a",
        "https://user:pass@example.com/a") is False


def test_batch5_router_compound_status():
    from friday.router.service import _record_failure
    assert _record_failure({"status": "send_failed"}) is True
    assert _record_failure({"status": "completed"}) is False


def test_batch5_dependencies_corrupt_verdicts_and_bounds():
    from friday.api.dependencies import (
        AuthFailureLimiter, _is_loopback_client, _origin_allowed,
        finite_float, result_is_ok, strict_int)
    assert strict_int(5, lo=float("nan")) == 5
    assert finite_float(5, lo=float("nan")) == 5.0
    assert result_is_ok({"ok": True, "success": "banana"}) is False
    assert result_is_ok({"ok": True, "OK": False}) is False
    assert result_is_ok({"ok": True, "failed": "banana"}) is False
    assert result_is_ok({"ok": True, "status": "completed"}) is True
    assert _is_loopback_client("localhost.") is True
    assert _origin_allowed("http://localhost.:8801") is True
    assert AuthFailureLimiter().record_failure(["x"]) is False
