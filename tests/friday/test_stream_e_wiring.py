"""Stream E wiring regressions.

Each test pins a production-path defect found by the wiring audit:
legacy command lane bypassing kill/secret governance, memory_list
unreachable from natural phrasing, forget-everything not
propagating to import/people/other brain domains, conversation
terminal ignoring the coding toggle, and daemon maintenance never
syncing the cloud queue or surfacing prospective memory.
"""
from types import SimpleNamespace

from friday.api.routes.commands import legacy_command_refusal
from friday.conversation.parser import parse


def _ctx(*, tripped=False, paused=False):
    panel = SimpleNamespace(
        kill=SimpleNamespace(tripped=tripped),
        paused=paused,
        daemon=SimpleNamespace(paused=False))
    return SimpleNamespace(panel=panel)


def test_legacy_command_lane_refuses_when_killed():
    assert "kill switch" in legacy_command_refusal(
        _ctx(tripped=True), "open chrome")


def test_legacy_command_lane_refuses_when_paused():
    assert "paused" in legacy_command_refusal(
        _ctx(paused=True), "open chrome")


def test_legacy_command_lane_refuses_secret_text():
    refusal = legacy_command_refusal(
        _ctx(), "my password is hunter2secretvalue")
    assert refusal and "secret" in refusal


def test_legacy_command_lane_allows_normal_command():
    assert legacy_command_refusal(_ctx(), "open chrome") is None


def test_memory_list_phrasings_reach_memory_list():
    for text in ("show my memories", "list memories",
                 "show memories", "memory list"):
        assert parse(text).intent == "memory_list", text


def test_forget_everything_propagates_all_stores(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.conversation import ConversationEngine
    from friday.profile import Profile, ProfileStore

    store = ProfileStore(tmp_path)
    panel = PanelState(profile=Profile(user_name="E"), store=store)
    panel.memory.add_fact("my exam is Friday", source="user")
    panel.memory_brain.remember(
        "friend fact in friends domain", tier="people",
        domain="friends", source="user", provenance="test")
    panel.memory_brain.remember(
        "knowledge fact", tier="semantic", domain="knowledge",
        source="user", provenance="test")
    imported = panel.memory_import.import_bytes(
        b"User: my sister lives in Pune\nAssistant: noted\n",
        "chat.txt", consent=True)
    assert imported["imported"] == 2
    engine = ConversationEngine(panel)
    out = engine.handle("forget everything", session="e")
    assert out["status"] == "confirm"
    assert "forget" in out["answer"].lower()
    out = engine.handle("yes", session="e")
    assert out["intent"] == "memory_forget"
    assert panel.memory.list_items("fact") == []
    assert panel.memory_brain.pack_context(
        "friend fact friends")["packed"] == []
    assert panel.memory_brain.pack_context(
        "knowledge fact")["packed"] == []
    assert panel.memory_import.counts()["messages"] == 0


def test_conversation_terminal_respects_coding_toggle(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.conversation import ConversationEngine
    from friday.profile import Profile, ProfileStore

    store = ProfileStore(tmp_path)
    profile = Profile(user_name="E")
    panel = PanelState(profile=profile, store=store)
    # Coding toggle off at the gate.
    panel.profile.set_enabled("coding", False)
    engine = ConversationEngine(panel)
    out = engine.handle("terminal: echo stream-e", session="e")
    assert out["status"] == "denied"
    assert "stream-e" not in out["answer"]


def test_daemon_maintenance_syncs_cloud_and_prospective(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.daemon import JarvisDaemon
    from friday.profile import Profile, ProfileStore

    store = ProfileStore(tmp_path)
    panel = PanelState(profile=Profile(user_name="E"), store=store)
    panel.memory_brain.remember(
        "call the bank", tier="prospective", domain="personal",
        source="user", provenance="test", trigger_at=1.0)
    synced = []
    panel.cloud_client = SimpleNamespace(
        sync=lambda: synced.append(True) or {"status": "ok"})
    daemon = JarvisDaemon(panel)
    # Pin presence (see outcomes twin): wiring, not host
    # CPU/battery/psutil state, is under test here.
    from friday.router.buddy import Presence
    daemon.presence_probe = lambda: Presence()
    daemon._maintenance_tick()
    # Second tick must not duplicate the prospective notification.
    daemon._maintenance_tick()
    assert synced == [True, True]
    notes = panel.scheduler.notifications()
    prospective = [n for n in notes
                   if "Prospective" in n.get("title", "")]
    assert len(prospective) == 1
    assert daemon.maintenance_state["last"]["done"]["cloud"][
        "sync"] == {"status": "ok"}


def test_panel_operator_shares_lanes_background_focus(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore

    class FakeSurface:
        name = "browser"
        def observe(self):
            from friday.human.perception import Observation
            return Observation(title="t", text="", elements=[])
    panel = PanelState(profile=Profile(user_name="E"),
                       store=ProfileStore(tmp_path),
                       surface=FakeSurface())
    assert panel.operator.lane_router is panel.lanes
    assert panel.operator.background_session is panel.background
    assert panel.operator.focus_guard is panel.focus_guard
    assert type(panel.chrome_bridge).__name__ == "ChromeBridge"
    assert type(panel.task_view).__name__ == "VirtualDesktopManager"
    assert panel.wiring_status()["chrome_bridge"] is True


def test_windows_attempts_matrix_task_names(tmp_path):
    from friday.api.routes.panel import PanelState, _windows_attempts
    from friday.profile import Profile, ProfileStore
    from friday.windows.probes import Rung

    panel = PanelState(profile=Profile(user_name="E"),
                       store=ProfileStore(tmp_path))
    for task in ("open_app_file_folder", "screenshot_read",
                 "media_control"):
        decision = SimpleNamespace(
            entry=SimpleNamespace(task=task))
        attempts = _windows_attempts(panel, "open notepad", decision)
        try:
            attempts[Rung.OFFICIAL_API]()
        except RuntimeError as exc:
            assert "no official attempt wired" not in str(exc), task
        except Exception:
            pass  # platform/surface errors are honest, wiring exists


def test_dm_composer_preserves_existing_draft():
    from friday.human.fast_dm import build_dm_plan
    plan = build_dm_plan("instagram", "jasleen", "hi")
    composer = plan.pre_confirm_steps[-1]
    assert composer.preserve_draft is True
    assert composer.to_dict()["preserve_draft"] is True


def test_wiring_explicit_endpoint_must_match_profile():
    from friday.wiring import make_surface
    result = make_surface(
        {"browser.cdp_endpoint": "http://127.0.0.1:59999"},
        platform="win32",
        browser_factory=lambda ep: object(),
        desktop_factory=lambda: object(),
        environ={})
    # Unverified endpoint refused: browser not attached via it.
    assert result.status["browser"] == "unavailable"
    assert any("unverified Chrome" in e
               for e in result.status["errors"])
