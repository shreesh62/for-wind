"""Slice 5 golden tests: Windows-native layer with fakes.

Every adapter is fake-backed off-Windows; routing logic, ladder,
human lane, toggles, evidence and buddy budgets are the real code.
"""

import time
from pathlib import Path

import pytest

from friday.human.executor import KillSwitch
from friday.profile.autonomy import ProfileGate
from friday.profile.model import AutonomyLevel, Profile
from friday.windows import (
    MATRIX, AudioAdapter, BuddyBudget, Capability, CapabilityRegistry,
    CaptureAdapter, ChromeBridge, DevicesAdapter, FakeAudioBackend,
    FakeClipboard, FakeUiaBackend, FakeWin32Backend, FileOperator,
    Frame, HumanLane, HumanLaneReason, InputAdapter, OfficeAdapter,
    PowerShellWorker, RegistryJournal, Rung, ScheduledTaskSpec,
    StaPool, SurfaceUnavailable, TaskClass, TaskSchedulerAdapter,
    ToastNotifier, UiaAdapter, UiaElement, Win32Adapter, WindowInfo,
    WindowsOperator, WindowsPlanner, WingetAdapter, classify_goal,
    known_folder, settings_uri, walk_ladder)
from friday.windows.input import clipboard_fingerprint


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
    for entry in MATRIX:
        assert entry.official_route and entry.gui_route
        assert entry.evidence and entry.toggle
    service = [e for e in MATRIX if e.task_class is TaskClass.SERVICE]
    # Service tasks stay human: no connector anywhere in routes.
    for entry in service:
        assert "connector" not in entry.official_route.lower() or \
            "no connector" in entry.official_route.lower()


def test_gmail_is_chrome_never_connector():
    entry = classify_goal("check my gmail inbox")
    assert entry.task == "mail"
    assert "Chrome" in entry.official_route
    assert ChromeBridge.gmail_url().startswith(
        "https://mail.google.com")
    assert "search" in ChromeBridge.gmail_url("invoice")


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
    for entry in MATRIX:
        decision = planner.route(goals.get(entry.task, entry.task))
        if decision is None:
            continue
        assert decision.evidence_required
        assert decision.route in ("official", "gui", "ask",
                                  "human_lane", "denied")
    routed = {classify_goal(g).task for g in goals.values()
              if classify_goal(g)}
    assert len(routed) >= 20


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
    planner = WindowsPlanner(gate=gate)  # real probes: off-Windows
    decision = planner.route("mute volume")
    assert decision.route in ("official", "gui")
    assert decision.evidence_required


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
    assert budget.check_idle(2.0, 140)
    assert not budget.check_idle(50.0, 140)
    assert not budget.check_idle(2.0, 900)


def test_sta_pool_watchdog_timeout():
    pool = StaPool()
    assert pool.call("uia", lambda: 42) == 42
    with pytest.raises(TimeoutError):
        pool.call("uia", lambda: time.sleep(0.5), timeout=0.05)
    pool.stop_all()


# -- adapters ----------------------------------------------------------------

def test_uia_observation_bound_and_password():
    el = UiaElement("OK", "Button", hwnd=1, runtime_id=(1, 2),
                    patterns=("Invoke",))
    pw = UiaElement("Password", "Edit", is_password=True)
    adapter = UiaAdapter(backend=FakeUiaBackend([el, pw]))
    assert adapter.find("ok") is el
    assert "verified" in adapter.act(
        el, "Invoke", observed_fingerprint=el.fingerprint())
    with pytest.raises(SurfaceUnavailable):
        adapter.act(el, "Invoke", observed_fingerprint="stale")
    with pytest.raises(SurfaceUnavailable):
        adapter.act(pw, "Value", "secret")


def test_win32_dpi_and_elevated():
    backend = FakeWin32Backend()
    backend.windows = [WindowInfo(1, "App", rect=(0, 0, 100, 100)),
                       WindowInfo(2, "Admin", elevated=True)]
    adapter = Win32Adapter(backend=backend)
    monitor = adapter.monitors()[0]
    assert monitor.logical_to_physical(100, 50) == (100, 50)
    assert "read-back" in adapter.move_window(1, (0, 0, 200, 200))
    with pytest.raises(SurfaceUnavailable):
        adapter.move_window(2, (0, 0, 1, 1))


def test_clipboard_snapshot_restore_and_unicode():
    clip = FakeClipboard("user text")
    adapter = InputAdapter(clipboard=clip)
    seen = {}
    def paste():
        seen["during"] = clip.get()
        return "pasted"
    assert adapter.paste_text("नमस्ते", paste) == "pasted"
    assert seen["during"] == "नमस्ते"
    assert clip.get() == "user text"  # byte-identical restore
    assert InputAdapter.needs_unicode_path("नमस्ते")
    assert "len=" in clipboard_fingerprint("x")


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


def test_powershell_allowlist_and_registry_journal():
    worker = PowerShellWorker(
        runner=lambda script: '[{"Name":"Printer"}]')
    assert worker.query("printers")[0]["Name"] == "Printer"
    with pytest.raises(KeyError):
        worker.query("rm_rf_everything")
    journal = RegistryJournal(backend={})
    assert "read-back" in journal.write(
        r"HKCU\Software\Jarvis", "Autostart", "1")
    with pytest.raises(SurfaceUnavailable):
        journal.write(r"HKLM\Software\Jarvis", "X", "1")
    assert "restored" in journal.undo_last()


def test_task_scheduler_interactive_only():
    adapter = TaskSchedulerAdapter(runner=lambda spec: "registered")
    assert adapter.register(ScheduledTaskSpec()) == "registered"
    with pytest.raises(ValueError):
        adapter.register(ScheduledTaskSpec(
            run_only_when_logged_on=False))


def test_devices_audio_capture():
    devices = DevicesAdapter(
        powershell=PowerShellWorker(runner=lambda s: "[]"),
        winrt=lambda what: [{"ssid": "Home"}])
    assert devices.wifi_scan()[0]["ssid"] == "Home"
    with pytest.raises(SurfaceUnavailable):
        devices.pair_device("Headphones")
    audio = AudioAdapter(backend=FakeAudioBackend())
    assert "0.20" in audio.set_volume(0.2)
    assert "paused" in audio.media("pause")
    capture = CaptureAdapter(backends={
        "dxgi": lambda region: Frame(1920, 1080, "dxgi", region)})
    assert capture.capture(occluded=True).source == "dxgi"
    assert capture.read_screen_text(tree_text="Inbox") == "Inbox"


def test_toast_signed_expiring_irreversible():
    sent = []
    notifier = ToastNotifier(b"test-secret", sender=sent.append)
    toast = notifier.ask("Approve?", "Send mail")
    assert sent and sent[0]["actions"] == ["approve", "deny"]
    with pytest.raises(SurfaceUnavailable):
        notifier.respond(toast.approval_id, "bad-sig", True)
    toast2 = notifier.ask("Pay?", "Checkout", irreversible=True)
    with pytest.raises(SurfaceUnavailable):
        notifier.respond(toast2.approval_id, toast2.signature, True)


def test_winget_exact_id_approval_evidence():
    installed = {"set": False}
    def runner(args):
        if args[0] == "list":
            return (0, "VideoLAN.VLC") if installed["set"] else (1, "")
        if args[0] == "install":
            installed["set"] = True
            return (0, "installed")
        return (0, "")
    winget = WingetAdapter(runner=runner)
    with pytest.raises(SurfaceUnavailable):
        winget.install("VideoLAN.VLC")  # not approved
    assert "verified" in winget.install("VideoLAN.VLC", approved=True)
    assert "already" in winget.install("VideoLAN.VLC", approved=True)
    with pytest.raises(ValueError):
        winget.install("bad; rm -rf", approved=True)


def test_chrome_real_vs_dedicated_and_office(tmp_path):
    from friday.windows import ChromeSession
    bridge = ChromeBridge(
        profile_dir=tmp_path / "dedicated",
        connector=lambda mode: ChromeSession(mode, connected=True))
    assert bridge.connect_real_profile().mode == "real_profile"
    with pytest.raises(SurfaceUnavailable):
        bridge.connect_real_profile(user_present=False)
    with pytest.raises(SurfaceUnavailable):
        bridge.connect_dedicated_profile()  # explicit fallback only
    dedicated = bridge.connect_dedicated_profile(
        explicit_fallback=True)
    assert dedicated.connected and dedicated.is_dedicated_fallback
    assert "explicit fallback" in dedicated.profile_label
    office = OfficeAdapter(factory=lambda progid: type(
        "Fake", (), {"AutomationSecurity": 0})())
    instance = office.open_private_instance("excel")
    assert instance.AutomationSecurity == 3  # macros force-disabled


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
