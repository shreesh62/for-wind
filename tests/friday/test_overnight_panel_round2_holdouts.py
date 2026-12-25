"""Overnight panel round 2: concurrency + fabricated status.

Fakes/TestClient/tmp only; no network, keys, voice, or PC.
"""
import threading
import time

H = {"X-API-Key": "testkey123"}


def _panel_client(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    app = create_jarvis_api(panel=panel, api_key="testkey123")
    return panel, TestClient(app, raise_server_exceptions=False)


def test_voice_settings_not_lost_to_concurrent_settings(tmp_path):
    panel, client = _panel_client(tmp_path)
    import friday.profile.registry as registry_mod
    real_core = registry_mod.core_registry
    entered = threading.Event()

    def slow_core():
        reg = real_core()
        real_spec = reg.spec

        def spec(key):
            entered.set()
            time.sleep(0.15)
            return real_spec(key)
        reg.spec = spec
        return reg

    registry_mod.core_registry = slow_core
    results = {}
    try:
        def put_settings():
            resp = client.put(
                "/api/panel/settings", headers=H,
                json={"settings": {"voice.volume": 0.5}})
            results["settings"] = resp.status_code

        def put_voice():
            resp = client.post(
                "/api/panel/voice/settings", headers=H,
                json={"voice": "", "speed": 1.5, "volume": 0.9})
            results["voice"] = resp.status_code

        first = threading.Thread(target=put_settings)
        first.start()
        assert entered.wait(5)
        second = threading.Thread(target=put_voice)
        second.start()
        first.join()
        second.join()
    finally:
        registry_mod.core_registry = real_core
    assert results == {"settings": 200, "voice": 200}
    # Voice ran second (or waited): its speed must not be
    # overwritten by the settings merge from the older base.
    assert panel.profile.settings.get("voice.speed") == 1.5
    assert panel.profile.settings.get("voice.volume") == 0.9


def test_toggle_not_clobbered_by_concurrent_preset_rollback(tmp_path):
    panel, client = _panel_client(tmp_path)
    # Preset save fails slowly; a toggle landing meanwhile must
    # not be rolled back by the preset route restoring its
    # pre-preset toggle snapshot.
    real_save = panel.save
    calls = {"n": 0}
    entered = threading.Event()

    def flaky_save():
        calls["n"] += 1
        if calls["n"] == 1:
            entered.set()
            time.sleep(0.2)
            raise OSError("disk full (fake)")
        return real_save()

    panel.save = flaky_save
    results = {}
    try:
        def put_preset():
            resp = client.post(
                "/api/panel/preset", headers=H,
                json={"preset": "cautious"})
            results["preset"] = resp.status_code

        def put_toggle():
            resp = client.post(
                "/api/panel/toggles/browser", headers=H,
                json={"enabled": False})
            results["toggle"] = resp.status_code

        first = threading.Thread(target=put_preset)
        first.start()
        assert entered.wait(5)
        second = threading.Thread(target=put_toggle)
        second.start()
        first.join()
        second.join()
    finally:
        panel.save = real_save
    assert results["preset"] == 503
    assert results["toggle"] == 200
    assert panel.profile.toggle_levels.get("browser") == 0
    assert panel.profile.autonomy_preset == "balanced"


def test_observer_plan_only_is_not_done(tmp_path):
    panel, client = _panel_client(tmp_path)
    panel.profile.set_enabled("messaging", True)
    panel.profile.settings.update({
        "people.learning_enabled": True,
        "people.gui_observation_risk_accepted": True,
        "people.observation_mode": "preview_only"})
    body = client.post(
        "/api/panel/observer/run-once", headers=H).json()
    # No observation ran: status must say so, not "done".
    assert body["status"] == "plan_only"
    assert body["running"] is False
    assert "no observation was run" in body["last"]


def test_wiring_status_reports_actual_objects(tmp_path):
    panel, _client = _panel_client(tmp_path)
    panel.windows_operator = None
    panel.agents = None
    panel.repair = None
    status = panel.wiring_status()
    assert status["windows_operator"] is False
    assert status["agents"] is False
    assert status["repair"] is False
