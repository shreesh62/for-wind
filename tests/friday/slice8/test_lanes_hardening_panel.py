"""Slice 8 lanes + hardening + panel scenario matrix."""
from pathlib import Path

from friday.hardening import LatencyBudgets, offline_drill, verify_audit_chain
from friday.human.lanes import (
    FakeDesktopBackend, FocusGuard, FocusSnapshot, LaneRouter,
    VirtualDesktopManager, dedicated_chrome_command,
)
from friday.repair import AuditTrail


def test_virtual_desktop_documented_only():
    manager = VirtualDesktopManager()
    assert manager.create_desktop()["status"] == \
        "background_unavailable"
    assert manager.switch_desktop("x")["status"] == \
        "background_unavailable"
    assert manager.pin_window(1)["status"] == "background_unavailable"
    assert manager.move_other_window(1, "g")["status"] == \
        "background_unavailable"
    assert manager.state.status()["state"] == "ritual_needed"
    backend = FakeDesktopBackend()
    manager2 = VirtualDesktopManager(backend=backend)
    assert manager2.bootstrap(own_hwnd=42)["status"] == "ok"
    assert manager2.park_own_window(42)["status"] == "ok"
    assert backend.moved == [(42, "{jarvis-desktop-guid}")]
    assert manager2.state.status()["state"] == "ready"


def test_dedicated_chrome_flags_and_default_refusal(tmp_path):
    refused = dedicated_chrome_command("chrome.exe", tmp_path)
    assert refused["status"] == "refused"  # explicit fallback only
    out = dedicated_chrome_command(
        "chrome.exe", tmp_path, explicit_fallback=True)
    assert out["status"] == "ok" and out["shell"] is False
    assert out["is_dedicated_fallback"] is True
    assert "explicit fallback" in out["label"]
    joined = " ".join(out["args"])
    assert "--user-data-dir=" in joined and "chrome-jarvis" in joined
    assert "--remote-debugging-address=127.0.0.1" in joined
    bad = dedicated_chrome_command(
        "chrome.exe",
        Path("C:/Users/x/AppData/Local/Google/Chrome/User Data/Default"),
        explicit_fallback=True)
    assert bad["status"] == "refused"


def test_lane_router_sendinput_never_background():
    router = LaneRouter()
    for action in ("send_input", "keystroke", "mouse_move",
                   "set_foreground_window", "clipboard_write",
                   "desktop_switch"):
        decision = router.route(action, presence="busy")
        assert decision.lane == "foreground"
        assert decision.status == "background_unavailable"
    assert router.route("cdp_dom").lane == "background"
    assert router.route("uia_pattern").lane == "background"
    assert router.route("cdp_dom", presence="locked").status == "locked"
    assert router.route("uia_pattern",
                        target_state="elevated").lane == "human"
    assert router.route("uia_pattern",
                        target_state="no_pattern").status == "no_pattern"
    assert router.route("cdp_dom",
                        target_state="cloaked").lane == "background"
    assert router.route("screenshot_wgc",
                        target_state="cloaked").status == "cloaked_stale"
    assert router.route("cdp_dom",
                        target_state="discarded").status == \
        "discarded_tab"
    assert router.route("mystery_action").lane == "foreground"
    assert router.route("mystery_action",
                        read_only=True).lane == "background"


def test_focus_guard_theft_detection():
    guard = FocusGuard()
    before = FocusSnapshot(1, (10, 10), "abc", "desktop-1", 100.0)
    same = FocusSnapshot(1, (10, 10), "abc", "desktop-1", 100.0)
    assert guard.check(before, same, app="Chrome")["ok"] is True
    stolen = FocusSnapshot(2, (50, 50), "abc", "desktop-1", 100.0)
    out = guard.check(before, stolen, app="Chrome")
    assert out["ok"] is False
    assert "foreground" in out["detail"]
    assert guard.capability["Chrome"] == "foreground_only"
    # User's own input explains the change.
    user_moved = FocusSnapshot(2, (50, 50), "abc", "desktop-1", 200.0)
    assert guard.check(before, user_moved, app="Other")["ok"] is True
    # Demoted app routes foreground afterwards.
    router = LaneRouter(guard=guard)
    assert router.route("cdp_dom", app="Chrome").lane == "foreground"


def test_hardening_budgets_offline_audit(tmp_path):
    budgets = LatencyBudgets()
    assert budgets.check("routing", 3)["ok"] is True
    assert budgets.check("routing", 500)["ok"] is False
    assert budgets.check_idle(2, 200)["ok"] is True
    assert budgets.check_idle(50, 900)["ok"] is False
    drill = offline_drill(local_model=True, queue_available=True,
                          escalation_needed=True)
    works = {c["capability"]: c["works"] for c in drill["checks"]}
    assert works["profile memory recall"] is True
    assert works["big-AI escalation"] is False
    trail = AuditTrail(tmp_path / "audit.jsonl")
    trail.record("start", detail="one")
    trail.record("done", detail="two")
    assert verify_audit_chain(tmp_path / "audit.jsonl")["ok"] is True
    text = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    (tmp_path / "audit.jsonl").write_text(
        text.replace('"one"', '"tampered"'), encoding="utf-8")
    assert verify_audit_chain(tmp_path / "audit.jsonl")["ok"] is False


def test_panel_slice8_apis(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_friday_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Tester")
    store.create(profile)
    panel = PanelState(profile=profile, store=store)
    client = TestClient(create_friday_api(panel=panel))
    esc = client.get("/api/panel/escalation")
    assert esc.status_code == 200
    assert len(esc.json()["escalation"]["services"]) == 3
    assess = client.post("/api/panel/escalation/assess", json={
        "goal": "make an image", "kind": "image_gen"})
    assert assess.json()["assessment"]["escalate"] is True
    assess2 = client.post("/api/panel/escalation/assess", json={
        "goal": "simple question", "kind": "general",
        "difficulty": 20})
    assert assess2.json()["assessment"]["escalate"] is False
    assert client.get("/api/panel/memory-import").status_code == 200
    preview = client.post("/api/panel/memory-import/preview", json={
        "filename": "MEMORY.md",
        "content_text": "- I prefer morning study\n"})
    assert preview.json()["preview"]["messages"] == 1
    assert client.get("/api/panel/memory-brain").status_code == 200
    recall = client.post("/api/panel/memory-brain/recall",
                         json={"query": "morning study"})
    assert recall.status_code == 200
    lanes = client.get("/api/panel/background/lanes")
    # background.virtual_desktop_enabled defaults off and is now
    # actually wired: parking reports disabled until enabled in
    # Settings (then ritual_needed). See audit-resid-A tests.
    assert lanes.json()["lanes"]["desktop"]["state"] == \
        "disabled"
    assert client.get("/api/panel/hardening").status_code == 200
    drill = client.post("/api/panel/hardening/offline-drill")
    assert drill.json()["drill"]["offline"] is True
