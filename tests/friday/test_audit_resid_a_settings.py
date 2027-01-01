"""Audit residuals stream A: dead toggles, orb visibility,
settings live-apply, executor settings via legacy Operator.

Each test drives the real mechanism (panel routes, planner,
poller, router chains, profile load) in general form -- no
test-specific production branches exist for any of this.
"""
import os

os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)
from friday.profile.registry import core_registry, migrate_settings

DEAD_TOGGLES = [
    "background.dedicated_chrome_enabled",
    "background.virtual_desktop_enabled",
    "hardening.offline_drill_enabled",
    "memory.import_enabled",
    "memory.learn_preferences",
    "models.local_model",
    "onboarding.voice_models_consented",
    "people.observation_mode",
    "router.registry_auto_refresh",
]


def make_panel(tmp_path, settings=None, **kw):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless",
                      settings=dict(settings or {}))
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()), **kw)


def client_for(panel):
    return TestClient(create_jarvis_api(api_key="", panel=panel))


def put(c, **settings):
    r = c.put("/api/panel/settings", json={"settings": settings})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------- registry
def test_no_dead_toggle_is_registered_without_consumer():
    """Every registered setting is read by real code (directly or
    via a documented dynamic key pattern)."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    src = ""
    for path in (root / "friday").rglob("*.py"):
        if "profile/registry" in path.as_posix():
            continue
        src += path.read_text(encoding="utf-8", errors="ignore")
    src += (root / "friday/ui/panel.html").read_text(
        encoding="utf-8")
    # Dynamic consumers: apps.<role> in wiring/surfaces,
    # memory.domain_<domain> in memory_brain.sync_consent,
    # router.allow_personal_<provider> in ProviderRegistry.
    dynamic = ("apps.", "memory.domain_",
               "router.allow_personal_")
    for key in core_registry().keys():
        assert key in src or key.startswith(dynamic), key


def test_dedicated_chrome_toggle_removed_not_dead():
    assert not core_registry().has(
        "background.dedicated_chrome_enabled")
    assert "background.dedicated_chrome_enabled" not in \
        core_registry().defaults()


# ---------------------------------------------------------- migration
@pytest.mark.parametrize("legacy,mode,expect_mode,expect_allow", [
    (True, None, "dedicated_fallback", True),
    (True, "", "dedicated_fallback", True),
    (True, "dedicated_fallback", "dedicated_fallback", True),
    (True, "primary", "primary", None),
    (True, "selected", "selected", None),
    (False, None, None, None),
    ("true", None, None, None),      # corrupt: never opt-in
    (1, None, None, None),           # truthy is not explicit
    (None, None, None, None),
])
def test_migrate_dedicated_chrome(legacy, mode, expect_mode,
                                  expect_allow):
    settings = {"background.dedicated_chrome_enabled": legacy}
    if mode is not None:
        settings["browser.chrome_profile_mode"] = mode
    migrated, notes = migrate_settings(settings)
    assert "background.dedicated_chrome_enabled" not in migrated
    assert migrated.get("browser.chrome_profile_mode") == \
        expect_mode
    assert migrated.get(
        "browser.allow_dedicated_fallback") == expect_allow
    assert notes
    # Input not mutated.
    assert settings["background.dedicated_chrome_enabled"] \
        is legacy


def test_migration_preserves_unrelated_and_internal_keys():
    settings = {"onboarded": True, "overlay": {"enabled": True},
                "timezone": "Asia/Kolkata",
                "background.dedicated_chrome_enabled": False}
    migrated, _ = migrate_settings(settings)
    assert migrated == {"onboarded": True,
                        "overlay": {"enabled": True},
                        "timezone": "Asia/Kolkata"}


def test_old_profile_toml_loads_and_migrates(tmp_path):
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Old User", settings={
        "background.dedicated_chrome_enabled": True,
        "memory.import_enabled": False})
    store.create(profile)
    loaded = store.load("Old User")
    assert "background.dedicated_chrome_enabled" not in \
        loaded.settings
    assert loaded.settings["browser.chrome_profile_mode"] == \
        "dedicated_fallback"
    assert loaded.settings[
        "browser.allow_dedicated_fallback"] is True
    assert loaded.settings["memory.import_enabled"] is False


def test_registry_resolve_accepts_legacy_value():
    resolved = core_registry().resolve(
        {"background.dedicated_chrome_enabled": True})
    assert resolved["browser.chrome_profile_mode"] == \
        "dedicated_fallback"
    with pytest.raises(ValueError):
        core_registry().resolve({"totally.unknown": 1})


def test_selection_from_settings_honours_legacy_only_without_mode():
    from friday.actions.chrome_profiles import (
        selection_from_settings)
    sel = selection_from_settings(
        {"background.dedicated_chrome_enabled": True})
    assert sel.is_dedicated_fallback and sel.explicit_fallback
    # Explicit primary wins over the legacy flag.
    sel = selection_from_settings(
        {"background.dedicated_chrome_enabled": True,
         "browser.chrome_profile_mode": "primary"},
        profiles=[])
    assert sel.mode == "primary"
    # Corrupt legacy value never switches profiles.
    sel = selection_from_settings(
        {"background.dedicated_chrome_enabled": "yes"},
        profiles=[])
    assert sel.mode == "primary"


def test_panel_init_migrates_and_persists(tmp_path):
    panel = make_panel(tmp_path, settings={
        "background.dedicated_chrome_enabled": True})
    assert panel.settings_migration_notes
    assert panel.chrome_profile_summary()[
        "is_dedicated_fallback"] is True
    reloaded = ProfileStore(tmp_path).load("Test User")
    assert "background.dedicated_chrome_enabled" not in \
        reloaded.settings


# ------------------------------------------------- settings endpoint
def test_settings_view_schema_and_values(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        view = c.get("/api/panel/settings").json()
    keys = {s["key"] for s in view["settings"]}
    assert "background.dedicated_chrome_enabled" not in keys
    for key in DEAD_TOGGLES:
        if key in ("background.dedicated_chrome_enabled",
                   "onboarding.voice_models_consented"):
            assert key not in keys, key  # removed + migrated
        else:
            assert key in keys, key
    assert view["values"]["ui.orb_always_visible"] is True
    assert view["values"]["memory.import_enabled"] is True
    assert all("value" in s and "description" in s
               for s in view["settings"])


@pytest.mark.parametrize("bad", [
    {"unknown.key": True},
    {"ui.orb_always_visible": "yes"},
    {"voice.speed": 99},
    {"voice.speed": "fast"},
    {"repair.max_attempts_per_error": True},   # bool is not int
    {"people.observation_mode": "open_everything"},
    {"browser.chrome_profile_mode": "dedicated_fallback"},
    {"voice.voice": "no_such_voice"},
    {},
])
def test_settings_update_rejects_atomically(tmp_path, bad):
    panel = make_panel(tmp_path, settings={
        "ui.orb_always_visible": True})
    with client_for(panel) as c:
        r = c.put("/api/panel/settings",
                  json={"settings": bad})
        assert r.status_code == 422, r.text
        # Nothing saved, live state untouched.
        assert panel.profile.settings.get(
            "ui.orb_always_visible") is True
        assert c.get("/api/panel/orb").json()[
            "always_visible"] is True


def test_settings_update_mixed_batch_rejects_all(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        r = c.put("/api/panel/settings", json={"settings": {
            "ui.orb_always_visible": False,
            "bogus.key": 1}})
        assert r.status_code == 422
        assert c.get("/api/panel/orb").json()[
            "always_visible"] is True


def test_settings_update_legacy_key_migrates(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        view = put(c, **{
            "background.dedicated_chrome_enabled": True})
        assert view["values"]["browser.chrome_profile_mode"] \
            == "dedicated_fallback"
        assert view["migration_notes"]
        # Choosing primary again revokes the dedicated opt-in.
        view = put(c, **{
            "browser.chrome_profile_mode": "primary"})
        assert view["values"][
            "browser.allow_dedicated_fallback"] is False


def test_settings_persist_across_reload(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        put(c, **{"memory.learn_preferences": False,
                  "models.local_model": "some-local-model"})
    reloaded = ProfileStore(tmp_path).load("Test User")
    assert reloaded.settings["memory.learn_preferences"] is False
    assert reloaded.settings["models.local_model"] == \
        "some-local-model"
    # Internal keys survive a settings save.
    assert "onboarded" in reloaded.settings


def test_settings_invalid_saved_value_reported_not_crash(tmp_path):
    panel = make_panel(tmp_path, settings={
        "voice.speed": "warp", "ui.orb_always_visible": False})
    view = panel.settings_view()
    assert "voice.speed" in view["invalid"]
    assert view["values"]["voice.speed"] == 0.95
    assert view["values"]["ui.orb_always_visible"] is False


# ------------------------------------------------------ live apply
def test_live_apply_repair_escalator_brain_router(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        view = put(c, **{
            "repair.max_attempts_per_error": 7,
            "repair.require_approval_consequential": False,
            "escalation.allow_personal_context": True,
            "memory.domain_whatsapp": True,
            "router.allow_personal_gemini": True,
        })
    assert panel.repair.max_attempts == 7
    assert panel.repair.require_approval is False
    assert panel.escalator.allow_personal is True
    assert panel.memory_brain.consent["whatsapp"] is True
    assert panel.router_service.registry.personal_allowed(
        "gemini") is True
    assert "errors" not in view["applied"]
    # And back off again, still no restart.
    with client_for(panel) as c:
        put(c, **{"memory.domain_whatsapp": False,
                  "router.allow_personal_gemini": False})
    assert panel.memory_brain.consent["whatsapp"] is False
    assert panel.router_service.registry.personal_allowed(
        "gemini") is False


def test_live_apply_surface_apps_vision_ocr(tmp_path):
    from friday.human.surfaces import DesktopSurface
    surface = DesktopSurface(
        desktop_factory=lambda: None, launcher=lambda *a: None,
        window_lister=lambda: [])
    panel = make_panel(tmp_path, surface=surface)
    with client_for(panel) as c:
        put(c, **{"apps.file_manager": "RustyFiles",
                  "perception.vision_closed_loop": False,
                  "perception.vision_max_calls": 0,
                  "perception.ocr_fallback": False})
    assert surface.preferred_apps.get("file_manager") == \
        "RustyFiles"
    assert surface._vision_loop.enabled is False
    assert surface._vision_loop.max_vision_calls == 0
    assert surface._ocr_fallback is None
    with client_for(panel) as c:
        put(c, **{"perception.ocr_fallback": True,
                  "perception.vision_closed_loop": True})
    assert surface._ocr_fallback is not None
    assert surface._vision_loop.enabled is True


def test_live_apply_chrome_bridge_settings(tmp_path):
    panel = make_panel(tmp_path)
    assert panel.chrome_bridge is not None
    with client_for(panel) as c:
        put(c, **{"browser.chrome_profile_directory": "Profile 9",
                  "browser.chrome_profile_mode": "selected",
                  "browser.chrome_profile_name": "Work"})
    assert panel.chrome_bridge.settings[
        "browser.chrome_profile_directory"] == "Profile 9"


# ------------------------------------------------------------ orb
def test_orb_always_visible_live_and_frontend_consumer(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        assert c.get("/api/panel/orb").json()[
            "always_visible"] is True
        put(c, **{"ui.orb_always_visible": False})
        assert c.get("/api/panel/orb").json()[
            "always_visible"] is False
        put(c, **{"ui.orb_always_visible": True})
        assert c.get("/api/panel/orb").json()[
            "always_visible"] is True
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    panel_html = (root / "friday/ui/panel.html").read_text(
        encoding="utf-8")
    assert "setOrbVisible(r.always_visible)" in panel_html
    assert '$("orb").style.display' in panel_html
    assert 'id="settingsList"' in panel_html
    assert "/api/panel/settings" in panel_html
    orb_html = (root / "shell/src/orb.html").read_text(
        encoding="utf-8")
    assert "always_visible" in orb_html
    assert "pointerEvents" in orb_html


# ------------------------------------------- virtual desktop toggle
def test_virtual_desktop_toggle_gates_manager(tmp_path):
    from friday.human.lanes import (
        FakeDesktopBackend, VirtualDesktopManager)
    backend = FakeDesktopBackend()
    manager = VirtualDesktopManager(backend=backend,
                                    enabled=False)
    assert manager.status()["state"] == "disabled"
    assert manager.bootstrap(42)["status"] == "disabled"
    assert manager.park_own_window(42)["status"] == "disabled"
    assert manager.is_on_current_desktop(42) is None
    assert backend.moved == []
    manager.apply_settings(
        {"background.virtual_desktop_enabled": True})
    assert manager.status()["state"] == "ritual_needed"
    assert manager.bootstrap(42)["status"] == "ok"
    assert manager.park_own_window(42)["status"] == "ok"
    # Turning off again stops further parking immediately.
    manager.apply_settings(
        {"background.virtual_desktop_enabled": False})
    assert manager.park_own_window(42)["status"] == "disabled"
    assert len(backend.moved) == 1


def test_virtual_desktop_panel_live(tmp_path):
    panel = make_panel(tmp_path)
    assert panel.task_view.status()["state"] == "disabled"
    assert panel.lanes.desktop is panel.task_view
    with client_for(panel) as c:
        put(c, **{"background.virtual_desktop_enabled": True})
        lanes = c.get("/api/panel/background/lanes").json()
        assert lanes["lanes"]["desktop"]["state"] == \
            "ritual_needed"
        assert c.get("/api/panel/wiring").json()["wiring"][
            "task_view"]["state"] == "ritual_needed"
        put(c, **{"background.virtual_desktop_enabled": False})
        lanes = c.get("/api/panel/background/lanes").json()
        assert lanes["lanes"]["desktop"]["state"] == "disabled"


# ------------------------------------------------ offline drill
def test_offline_drill_toggle_route_doctor_status(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        drill = c.post(
            "/api/panel/hardening/offline-drill").json()["drill"]
        assert drill["offline"] is True
        # Real facts: no local model detected, no queue client.
        checks = {x["capability"]: x["works"]
                  for x in drill["checks"]}
        assert checks["local model reasoning"] is False
        put(c, **{"hardening.offline_drill_enabled": False})
        drill = c.post(
            "/api/panel/hardening/offline-drill").json()["drill"]
        assert drill["status"] == "disabled"
        hardening = c.get("/api/panel/hardening").json()[
            "hardening"]
        assert hardening["offline_drill"]["status"] == "disabled"
    doctor = panel.doctor_view()
    assert not any(x["name"] == "offline_drill"
                   for x in doctor["checks"])
    panel.update_settings(
        {"hardening.offline_drill_enabled": True})
    doctor = panel.doctor_view()
    assert any(x["name"] == "offline_drill"
               for x in doctor["checks"])


def test_offline_drill_daemon_periodic_gate(tmp_path):
    panel = make_panel(tmp_path)
    result = panel.hardening.run_offline_drill()
    assert result["offline"] is True
    assert panel.hardening.last_drill_at > 0
    panel.update_settings(
        {"hardening.offline_drill_enabled": False})
    assert panel.hardening.run_offline_drill()[
        "status"] == "disabled"
    import inspect
    from friday.daemon import core as daemon_core
    assert "run_offline_drill" in inspect.getsource(
        daemon_core.JarvisDaemon._maintenance_tick)


# ------------------------------------------------ memory import
WA = ("12/01/2026, 10:00 am - Test User: hello there\n"
      "12/01/2026, 10:01 am - Friend One: hi back\n")


def test_memory_import_toggle_gates_write_not_preview(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        put(c, **{"memory.import_enabled": False})
        r = c.post("/api/panel/memory-import/import", json={
            "filename": "WhatsApp Chat with Friend One.txt",
            "content_text": WA, "consent": True}).json()
        assert r["status"] == "import_disabled"
        assert panel.memory_import.counts()["messages"] == 0
        # Preview is read-only and still available.
        preview = c.post("/api/panel/memory-import/preview",
                         json={"filename": "MEMORY.md",
                               "content_text":
                                   "- I prefer morning study\n"})
        assert preview.json()["preview"]["messages"] == 1
        # Re-enable live: import works, consent still required.
        put(c, **{"memory.import_enabled": True})
        r = c.post("/api/panel/memory-import/import", json={
            "filename": "WhatsApp Chat with Friend One.txt",
            "content_text": WA, "consent": False}).json()
        assert r["status"] == "needs_consent"
        r = c.post("/api/panel/memory-import/import", json={
            "filename": "WhatsApp Chat with Friend One.txt",
            "content_text": WA, "consent": True}).json()
        assert r["import"]["imported"] == 2


# --------------------------------------------- learn preferences
def test_learn_preferences_gates_extraction(tmp_path):
    panel = make_panel(tmp_path)
    text = "I prefer morning study sessions every day."
    with client_for(panel) as c:
        put(c, **{"memory.learn_preferences": False})
        r = c.post("/api/panel/memory-brain/extract",
                   json={"text": text}).json()
        assert r["status"] == "disabled" and r["added"] == []
        put(c, **{"memory.learn_preferences": True})
        r = c.post("/api/panel/memory-brain/extract",
                   json={"text": text}).json()
        assert r["added"], r


def test_learn_preferences_gates_curator_not_explicit(tmp_path):
    panel = make_panel(tmp_path)
    panel.update_settings({"memory.learn_preferences": False})
    before = panel.memory_brain.counts()
    # Drive the real curator closure wired into the agent runtime.
    panel.agents.curator("some goal", {"verified": True})
    after = panel.memory_brain.counts()
    assert after == before
    # Explicit remember still works while learning is off.
    out = panel.memory_brain.remember(
        "explicit fact the user asked to keep",
        tier="semantic", domain="personal", source="user")
    assert out["status"] == "active"


# --------------------------------------------------- local model
def _local_chain_entries(panel, role="answer"):
    from friday.router.providers import Role
    return panel.router_service.lifecycle.chains[Role(role)]


def test_local_model_preference_pins_detected_only(tmp_path):
    panel = make_panel(tmp_path)
    # Unknown name: unresolved, no phantom pin inserted.
    view = panel.update_settings(
        {"models.local_model": "no-such-model-xyz"})
    local = view["applied"]["router"]["local_model"]
    assert local["unresolved"] is True
    assert not any(e.model == "no-such-model-xyz"
                   for e in _local_chain_entries(panel))
    # Detect a real local model, then preference pins it.
    from friday.wiring import detect_local_models
    import json as _json

    def opener(url, timeout):
        if "11434" in url or "ollama" in url:
            return 200, _json.dumps({"data": [
                {"id": "my-local-7b"}, {"id": "embed-x"}]})
        return 404, "{}"
    panel.update_settings({"models.local_model": "my-local-7b"})
    result = detect_local_models(panel.router_service,
                                 opener=opener)
    assert result["available"] is True
    pinned = [e for e in _local_chain_entries(panel) if e.pinned]
    assert pinned and pinned[0].model == "my-local-7b"
    # Clearing the preference unpins live.
    panel.update_settings({"models.local_model": ""})
    assert not any(e.pinned and e.provider.startswith("local-")
                   for e in _local_chain_entries(panel))


def test_local_model_explicit_pin_wins(tmp_path):
    panel = make_panel(tmp_path, settings={
        "router.pin_answer": "openrouter/some-model",
        "models.local_model": "local-chat"})
    entries = _local_chain_entries(panel)
    pinned = [e for e in entries if e.pinned]
    assert pinned and pinned[0].provider == "openrouter"


def test_explicit_pin_removal_unpins_live(tmp_path):
    panel = make_panel(tmp_path, settings={
        "router.pin_answer": "openrouter/some-model"})
    assert any(e.pinned for e in _local_chain_entries(panel))
    panel.router_service.apply_settings({})
    assert not any(e.pinned for e in _local_chain_entries(panel))


# ------------------------------------------- voice consent record
def _fake_downloads(panel):
    """Instant-install downloader: consent logic is under test,
    not the network."""
    from friday.onboarding import DownloadManager, DownloadResult

    class Fake:
        def state(self, spec):
            return {"status": "missing", "partial_bytes": 0}

        def download(self, spec, *, consent,
                     allow_unverified=False, progress=None,
                     cancel=None):
            return DownloadResult(
                "installed", path="models/" + spec.filename,
                bytes_downloaded=spec.exact_bytes or 100)
    panel.downloads = DownloadManager(
        panel.profile_dir / "models",
        downloader_factory=lambda: Fake(),
        on_complete=panel._after_model_download)
    return panel


def test_voice_models_consented_removed_per_start_consent(tmp_path):
    """Stored consent toggle removed: it would duplicate or
    weaken the deliberate per-start consent. An old profile
    value migrates away and never substitutes for the tap."""
    assert not core_registry().has(
        "onboarding.voice_models_consented")
    migrated, notes = migrate_settings(
        {"onboarding.voice_models_consented": True})
    assert migrated == {} and notes
    panel = _fake_downloads(make_panel(tmp_path, settings={
        "onboarding.voice_models_consented": True}))
    assert "onboarding.voice_models_consented" not in \
        panel.profile.settings
    with client_for(panel) as c:
        # Legacy PUT migrates instead of erroring or storing.
        view = put(c, **{
            "onboarding.voice_models_consented": True})
        assert "onboarding.voice_models_consented" not in \
            view["values"]
        # No tap, no download -- every start, even after a
        # previous consented download completed.
        r = c.post("/api/panel/voice/download",
                   json={"consent": False}).json()
        assert r["job"]["status"] == "needs_consent"
        r = c.post("/api/panel/voice/download",
                   json={"consent": True}).json()
        assert r["consented"] is True
        panel.downloads.wait(timeout=10)
        r = c.post("/api/panel/voice/download/retry",
                   json={"consent": False}).json()
        assert r["job"]["status"] == "needs_consent"


# ---------------------------------------------- observation mode
def test_observation_mode_drives_planner(tmp_path):
    panel = make_panel(tmp_path, settings={
        "people.learning_enabled": True,
        "people.gui_observation_risk_accepted": True,
        "people.observation_mode": "preview_only"})
    with client_for(panel) as c:
        r = c.post("/api/panel/observer/run-once").json()
        assert r["status"] == "plan_only"  # no observation ran
        assert r["plan"]["mode"] == "preview_only"
        actions = [s["action"] for s in r["plan"]["steps"]]
        assert "open_changed_chat" not in actions
        put(c, **{"people.observation_mode": "open_changed"})
        r = c.post("/api/panel/observer/run-once").json()
        assert r["plan"]["mode"] == "open_changed"
        # Consent gates still refuse, with the plan attached.
        put(c, **{"people.learning_enabled": False})
        r = c.post("/api/panel/observer/run-once").json()
        assert r["status"] == "consent_off"
        assert r["plan"]["allowed"] is False


def test_observation_mode_invalid_saved_value_refused(tmp_path):
    panel = make_panel(tmp_path, settings={
        "people.learning_enabled": True,
        "people.gui_observation_risk_accepted": True,
        "people.observation_mode": "open_everything"})
    with client_for(panel) as c:
        r = c.post("/api/panel/observer/run-once").json()
        assert r["status"] == "refused"
        assert r["plan"]["allowed"] is False


# ------------------------------------------- registry auto refresh
def test_registry_auto_refresh_gates_poller_live(tmp_path):
    panel = make_panel(tmp_path)
    poller = panel.lifecycle_poller
    calls = []
    panel.router_service.poll_catalogue = (
        lambda pid: calls.append(pid) or {"ok": True})
    # Force a due provider.
    poller.due_providers = lambda now=None: ["openrouter"]
    assert poller.poll_once()["status"] == "polled"
    assert calls == ["openrouter"]
    panel.update_settings(
        {"router.registry_auto_refresh": False})
    result = poller.poll_once()
    assert result["status"] == "disabled"
    assert calls == ["openrouter"]  # no new poll
    panel.update_settings(
        {"router.registry_auto_refresh": True})
    assert poller.poll_once()["status"] == "polled"
    assert len(calls) == 2


def test_lifecycle_poller_standalone_gate():
    from friday.wiring import LifecyclePoller

    class Service:
        def providers_view(self):
            return [{"id": "x", "key": {"saved": True}}]

        def poll_catalogue(self, pid):
            return {"ok": True}
    poller = LifecyclePoller(Service(), enabled_fn=lambda: False)
    assert poller.poll_once()["status"] == "disabled"
    poller.enabled_fn = lambda: True
    assert poller.poll_once()["status"] == "polled"


# --------------------------------- executor settings via Operator
def test_operator_passes_settings_to_executor():
    from friday.operator import Operator
    op = Operator(model_router=None, browser_controller=None,
                  settings={"browser.chrome_profile_directory":
                            "Profile 3"})
    assert op._executor._settings[
        "browser.chrome_profile_directory"] == "Profile 3"


def test_operator_settings_provider_is_live():
    from friday.operator import Operator
    live = {"browser.chrome_profile_directory": "Profile 1"}
    op = Operator(model_router=None, browser_controller=None,
                  settings_provider=lambda: dict(live))
    assert op._executor._settings[
        "browser.chrome_profile_directory"] == "Profile 1"
    live["browser.chrome_profile_directory"] = "Profile 7"
    assert op._executor._settings[
        "browser.chrome_profile_directory"] == "Profile 7"


def test_executor_settings_snapshot_and_setter():
    from friday.executor import GoalExecutor
    ex = GoalExecutor(settings={"a": 1})
    assert ex._settings == {"a": 1}
    ex._settings = {"b": 2}
    assert ex._settings == {"b": 2}
    # Provider failure degrades to snapshot, never raises.
    ex2 = GoalExecutor(
        settings={"a": 1},
        settings_provider=lambda: (_ for _ in ()).throw(
            RuntimeError("boom")))
    assert ex2._settings == {"a": 1}


def test_bridge_settings_provider_live():
    from friday.bridge import FridayBridge
    live = {"browser.chrome_profile_mode": "selected",
            "browser.chrome_profile_directory": "Profile 2"}
    bridge = FridayBridge(
        settings_provider=lambda: dict(live))
    assert bridge._profile_settings[
        "browser.chrome_profile_directory"] == "Profile 2"
    live["browser.chrome_profile_directory"] = "Profile 5"
    assert bridge._profile_settings[
        "browser.chrome_profile_directory"] == "Profile 5"
    # No settings wired: honest None, not a crash.
    assert FridayBridge()._profile_settings is None
    assert FridayBridge(
        settings={"x": 1})._profile_settings == {"x": 1}


def test_server_wires_settings_provider():
    import inspect
    from friday.api import server
    src = inspect.getsource(server)
    assert src.count("settings_provider=lambda") >= 2


# ------------------------------------------------------ holdouts
def test_settings_roundtrip_every_registry_key(tmp_path):
    """Holdout: every key can be set to a non-default valid
    value through the endpoint and reads back."""
    panel = make_panel(tmp_path)
    samples = {"bool": lambda d: not d, "str": lambda d: "x-val",
               "int": lambda d: d + 1 if d else 1,
               "float": lambda d: 0.5, "choice": None}
    with client_for(panel) as c:
        view = c.get("/api/panel/settings").json()
        for entry in view["settings"]:
            key, typ = entry["key"], entry["type"]
            if typ == "choice":
                # A single-choice setting (only one engine)
                # round-trips its sole value.
                others = [x for x in entry["choices"]
                          if x != entry["default"]]
                value = others[0] if others else entry["default"]
                if key == "browser.chrome_profile_mode":
                    continue  # cross-field guard tested above
            elif typ == "float":
                value = entry["minimum"] if entry.get(
                    "minimum") is not None else 0.5
                if value == entry["default"]:
                    value = entry["maximum"]
            elif typ == "int":
                value = entry["default"] + 1
                if entry.get("maximum") is not None and \
                        value > entry["maximum"]:
                    value = entry["default"] - 1
            elif key == "voice.voice":
                continue  # validated against voice catalogue
            elif key == "terminal.protected_roots":
                # Domain-validated absolute path list
                # (crazy119); a bare sample string is refused.
                value = str(tmp_path / "canon")
            else:
                value = samples[typ](entry["default"])
            r = c.put("/api/panel/settings",
                      json={"settings": {key: value}})
            assert r.status_code == 200, (key, r.text)
            assert r.json()["values"][key] == value, key


def test_dead_toggles_all_have_behavioural_consumer():
    """Meta-holdout: the nine audited toggles are either wired
    (registered + read outside the registry) or removed with
    migration."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    src = ""
    for path in (root / "friday").rglob("*.py"):
        if "profile/registry" in path.as_posix():
            continue
        src += path.read_text(encoding="utf-8", errors="ignore")
    registry = core_registry()
    for key in DEAD_TOGGLES:
        if registry.has(key):
            assert key in src, f"{key} registered but unread"
        else:
            migrated, notes = migrate_settings({key: True})
            assert key not in migrated and notes, key


def test_bridge_refreshes_persistent_controller_settings():
    from friday.bridge import FridayBridge
    live = {"browser.chrome_profile_directory": "Profile 1"}
    bridge = FridayBridge(settings_provider=lambda: dict(live))

    class Controller:
        available = True
        _profile_settings = {"browser.chrome_profile_directory":
                             "Profile 0"}
    bridge._browser_controller = Controller()
    assert bridge._get_browser_controller() is \
        bridge._browser_controller
    assert bridge._browser_controller._profile_settings[
        "browser.chrome_profile_directory"] == "Profile 1"
    live["browser.chrome_profile_directory"] = "Profile 8"
    bridge._get_browser_controller()
    assert bridge._browser_controller._profile_settings[
        "browser.chrome_profile_directory"] == "Profile 8"


def test_executor_settings_partial_construction_safe():
    from friday.executor import GoalExecutor
    ex = GoalExecutor.__new__(GoalExecutor)
    assert ex._settings == {}
