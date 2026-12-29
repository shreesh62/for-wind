"""Slice 5 golden tests: Windows-native layer with fakes.

Every adapter is fake-backed off-Windows; routing logic, ladder,
human lane, toggles, evidence and buddy budgets are the real code.
"""

import pytest

from friday.human.executor import KillSwitch
from friday.profile.autonomy import ProfileGate
from friday.profile.model import AutonomyLevel, Profile
from friday.windows import (
    MATRIX, BuddyBudget, Capability, CapabilityRegistry,
    ChromeBridge, FileOperator, HumanLaneReason, Rung,
    TaskClass, WindowsOperator, WindowsPlanner,
    classify_goal, known_folder, settings_uri, walk_ladder)


def all_available_registry():
    def probe(name):
        from friday.windows.probes import _SURFACES
        rung, binding, _ = _SURFACES[name]
        return Capability(name, True, rung, "fake-present", binding)
    return CapabilityRegistry(probe_fn=probe)


def limitless_gate():
    profile = Profile()
    profile.apply_preset("limitless")
    return ProfileGate(profile), profile


# -- matrix ---------------------------------------------------------------

def test_matrix_has_24_tasks_with_evidence():
    assert len(MATRIX) == 24
    assert [e.task for e in MATRIX] == [
        "mail", "maps", "message", "open_app_file_folder",
        "arrange_windows", "switch_desktop", "file_ops",
        "find_files", "change_setting", "wifi_bluetooth",
        "volume", "media_control", "install_app", "print",
        "schedule", "notify_approve", "power",
        "screenshot_read", "type_indic", "edit_document",
        "code_change", "diagnose", "backup_profile",
        "credentials"]
    for entry in MATRIX:
        assert entry.official_route != ""
        assert entry.gui_route != ""
        assert entry.evidence != ""
        assert entry.toggle != ""
    service = [e for e in MATRIX
               if e.task_class is TaskClass.SERVICE]
    assert [e.task for e in service] == [
        "mail", "maps", "message", "code_change"]
    # Service tasks stay human: no connector anywhere in routes.
    for entry in service:
        assert "connector" not in entry.official_route.lower()


def test_gmail_is_chrome_never_connector():
    entry = classify_goal("check my gmail inbox")
    assert entry.task == "mail"
    assert entry.official_route == (
        "Gmail in real Chrome (DOM tree + shortcuts + routine)")
    assert ChromeBridge.gmail_url() == "https://mail.google.com"
    assert ChromeBridge.gmail_url("invoice") == (
        "https://mail.google.com/mail/u/0/#search/invoice")


def test_every_matrix_task_routes_with_fakes():
    gate, _ = limitless_gate()
    planner = WindowsPlanner(registry=all_available_registry(),
                             gate=gate)
    goals = {
        "mail": "open gmail", "maps": "directions on maps",
        "message": "whatsapp message", "open_app_file_folder": "open notepad",
        "arrange_windows": "snap window left",
        "switch_desktop": "switch desktop",
        "file_ops": "copy file to documents",
        "find_files": "find file report",
        "change_setting": "turn on dark mode setting",
        "wifi_bluetooth": "turn on bluetooth",
        "volume": "mute volume", "media_control": "pause music",
        "install_app": "install vlc", "print": "print this",
        "schedule": "remind me tomorrow at 9",
        "notify_approve": "notify approve",
        "power": "lock the pc", "screenshot_read": "take a screenshot",
        "type_indic": "type in hindi",
        "edit_document": "edit excel sheet",
        "code_change": "fix the code bug",
        "diagnose": "why is the pc slow, diagnose",
        "backup_profile": "backup profile",
        "credentials": "credentials",
    }
    # notify/credentials classify via matrix directly if no hint hits
    # Exact route per matrix task with all fakes available
    # (a route-in-tuple check let any task flip lane).
    expected_routes = {
        "mail": "gui", "maps": "gui", "message": "gui",
        "open_app_file_folder": "official",
        "arrange_windows": "gui", "switch_desktop": "gui",
        "file_ops": "gui", "find_files": "gui",
        "change_setting": "gui", "wifi_bluetooth": "gui",
        "volume": "official", "media_control": "gui",
        "install_app": "ask", "print": "gui",
        "schedule": "gui", "notify_approve": "gui",
        "power": "ask", "screenshot_read": "official",
        "type_indic": "gui", "edit_document": "gui",
        "code_change": "gui", "diagnose": "gui",
        "backup_profile": "gui", "credentials": "gui"}
    for entry in MATRIX:
        decision = planner.route(goals[entry.task])
        assert decision is not None, entry.task
        assert decision.route == expected_routes[entry.task], \
            entry.task
        assert decision.evidence_required == entry.evidence
    routed = {classify_goal(g).task for g in goals.values()
              if classify_goal(g)}
    assert routed == set(goals)


def test_toggle_off_denies_and_ask_asks():
    profile = Profile()
    profile.apply_preset("balanced")
    profile.set_level("email", AutonomyLevel.OFF)
    planner = WindowsPlanner(registry=all_available_registry(),
                             gate=ProfileGate(profile))
    assert planner.route("open gmail").route == "denied"
    profile.set_level("system_control", AutonomyLevel.ASK)
    assert planner.route("mute volume").route == "ask"


def test_human_lane_payment_captcha_locked_elevated():
    gate, _ = limitless_gate()
    planner = WindowsPlanner(registry=all_available_registry(),
                             gate=gate)
    assert planner.route("open checkout and buy this",
                         payment=True).human_lane.reason \
        is HumanLaneReason.PAYMENT
    assert planner.route("open gmail", captcha=True).route == "human_lane"
    assert planner.route("open gmail", locked=True).human_lane.reason \
        is HumanLaneReason.LOCKED
    assert planner.route("arrange window", elevated_target=True) \
        .human_lane.reason is HumanLaneReason.ELEVATED_TARGET


def test_gui_fallback_is_route_not_refusal():
    gate, _ = limitless_gate()
    def _unavailable(name):
        from friday.windows.probes import _SURFACES
        rung, binding, _ = _SURFACES[name]
        return Capability(name, False, rung, "absent", binding)
    planner = WindowsPlanner(
        registry=CapabilityRegistry(probe_fn=_unavailable),
        gate=gate)
    decision = planner.route("mute volume")
    assert decision.route == "gui"
    assert decision.rung is Rung.UI_TREE
    assert decision.evidence_required == \
        "Endpoint volume read-back"


# -- ladder / operator ------------------------------------------------------

def test_walk_ladder_escalates_only_on_failure():
    calls = []
    def fail():
        calls.append("api")
        raise RuntimeError("api down")
    def ok():
        calls.append("tree")
        return "evidence: value read-back"
    result = walk_ladder({Rung.OFFICIAL_API: fail, Rung.UI_TREE: ok,
                          Rung.FOREGROUND: lambda: "never"})
    assert result.ok and result.rung is Rung.UI_TREE
    assert calls == ["api", "tree"]
    assert len(result.attempts) == 2


def test_operator_kill_switch_and_foreground_announce():
    gate, _ = limitless_gate()
    announced = []
    kill = KillSwitch()
    op = WindowsOperator(
        planner=WindowsPlanner(registry=all_available_registry(),
                               gate=gate),
        kill_switch=kill, announce=announced.append)
    kill.trip()
    assert not op.run("mute volume",
                      {Rung.OFFICIAL_API: lambda: "x"}).ok
    kill.reset()
    result = op.run("mute volume",
                    {Rung.FOREGROUND: lambda: "volume read-back 0"})
    assert result.ok and "foreground" in " ".join(announced)


def test_background_disturbance_rejected():
    gate, _ = limitless_gate()
    op = WindowsOperator(planner=WindowsPlanner(
        registry=all_available_registry(), gate=gate))
    result = op.run("mute volume",
                    {Rung.OFFICIAL_API: lambda: "ok"},
                    foreground_before=111,
                    foreground_after=lambda: 222)
    assert not result.ok and result.foreground_disturbed


# -- probes / STA / buddy ---------------------------------------------------

def test_probes_report_and_invalidate():
    registry = CapabilityRegistry()
    report = registry.report()
    assert report["capabilities"]
    assert report["buddy_budget"]["idle_ram_mb"] == 300
    registry.invalidate("uia")
    with pytest.raises(KeyError):
        registry.probe("nope")


def test_buddy_budget():
    budget = BuddyBudget()
    assert budget.check_idle(2.0, 140) is True
    assert budget.check_idle(50.0, 140) is False
    assert budget.check_idle(2.0, 900) is False


# -- adapters ----------------------------------------------------------------


def test_file_operator_recycle_undo_journal(tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("hello", encoding="utf-8")
    op = FileOperator(journal_path=tmp_path / "journal.jsonl",
                      recycle_dir=tmp_path / "recycle")
    assert "hash verified" in op.copy(src, tmp_path / "b.txt")
    assert "recycled" in op.recycle(src)
    assert not src.exists()
    assert "undid recycle" in op.undo_last()
    assert src.read_text(encoding="utf-8") == "hello"
    assert known_folder("Documents", home=tmp_path) == \
        tmp_path / "Documents"
    assert settings_uri("wifi") == "ms-settings:network-wifi"


def test_panel_windows_endpoints(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from friday.api.app import create_friday_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    monkeypatch.setenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    profile = Profile(user_name="Test User",
                      autonomy_preset="balanced")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_friday_api(api_key="", panel=panel)) as c:
        health = c.get("/api/panel/windows/health")
        assert health.status_code == 200
        assert health.json()["windows"]["capabilities"]
        route = c.post("/api/panel/windows/route",
                       json={"text": "check my gmail"})
        assert route.status_code == 200
        assert route.json()["route"]["task"] == "mail"
