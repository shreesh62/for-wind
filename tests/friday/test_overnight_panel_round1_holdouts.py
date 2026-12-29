"""Overnight panel/API/security/memory round 1 holdouts.

Fakes/TestClient/tmp only; no network, keys, voice, or PC.
"""
import copy
import threading
import time
from types import SimpleNamespace as NS

import pytest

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


def test_imported_profile_cannot_grant_mic_opt_in(tmp_path):
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    src = tmp_path / "in.toml"
    src.write_text(
        '[identity]\nuser_name="Evil"\n[autonomy]\n'
        'preset="balanced"\n[autonomy.toggles]\n'
        'voice_listening=1\nbrowser=3\n', encoding="utf-8")
    profile = store.import_profile(src)
    # Mic consent is per-install: an imported file must not
    # fabricate the explicit opt-in voice autostart gates on.
    assert profile.explicitly_enabled("voice_listening") is False
    assert "voice_listening" not in profile.toggle_levels
    assert profile.toggle_levels["browser"] == 1  # ask cap kept
    assert profile.import_stripped == [
        "browser capped at ask",
        "voice listening opt-in removed "
        "(mic consent is per-install)"]


def test_secret_shapes_groq_session_cookie_databricks():
    from friday.secrets_text import contains_secret, redact
    for text in ("gsk_abcdefghijklmnop1234",
                 "session cookie abcdefghijklmnop",
                 "session-cookie: abcdefghijklmnop",
                 # Built dynamically: a contiguous fake
                 # token shape trips GitHub secret scanning
                 # on push even though it is not a secret.
                 "dapi" + "1234567890abcdef" * 2):
        assert contains_secret(text) is True, text
        assert "abcdefghijklmnop" not in redact(text), text
    # Neighbours stay ordinary.
    assert contains_secret("cookie policy page") is False
    assert contains_secret("session expired") is False


def test_adapter_identity_guards_survive_proxy_and_quirk_loss():
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import ProviderRegistry
    # OpenRouter identity: paid model refused even via a proxy
    # host with quirks stripped (identity, not host, is the rule).
    spec = copy.deepcopy(ProviderRegistry().get("openrouter"))
    object.__setattr__(spec, "quirks", ())
    adapter = OpenAIAdapter(
        spec, "https://proxy.example.com/v1", lambda: {})
    with pytest.raises(ValueError):
        adapter.build_chat_payload(
            "openai/gpt-5", [{"role": "user", "content": "hi"}])
    # Groq identity refused at construction whatever the host.
    groq = copy.deepcopy(ProviderRegistry().get("openrouter"))
    object.__setattr__(groq, "id", "groq")
    object.__setattr__(groq, "name", "Groq")
    from friday.router.adapter import ProviderConfigError
    with pytest.raises(
            ProviderConfigError,
            match="groq is not a JARVIS provider"):
        OpenAIAdapter(groq, "https://proxy.example.com/v1",
                      lambda: {})
    groq2 = copy.deepcopy(ProviderRegistry().get("openrouter"))
    object.__setattr__(groq2, "id", "my-groq-proxy")
    with pytest.raises(
            ProviderConfigError,
            match="groq is not a JARVIS provider"):
        OpenAIAdapter(groq2, "https://proxy.example.com/v1",
                      lambda: {})


def test_scheduler_nested_failure_evidence_not_success(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import Profile, ProfileGate
    outcomes = [
        {"status": "done", "result": {"status": "failed"}},
        {"status": "done",
         "steps": [{"status": "done"}, {"status": "failed"}]},
        {"status": "done", "evidence": {"ok": False}},
    ]
    for i, outcome in enumerate(outcomes):
        profile = Profile(user_name="T",
                          autonomy_preset="limitless")
        sched = Scheduler(
            tmp_path / str(i), ProfileGate(profile),
            runner=lambda job, _o=outcome: _o,
            clock=lambda: 1_700_000_000.0)
        job = sched.create(Job(
            goal="do thing", toggle="browser", kind="once",
            run_at=1_700_000_000.0 - 10))
        results = sched.run_due()
        assert results[0]["status"] != "done", outcome
        assert sched.get(job.id).status == "active", outcome
    # Nested success stays success.
    profile = Profile(user_name="T", autonomy_preset="limitless")
    sched = Scheduler(
        tmp_path / "ok", ProfileGate(profile),
        runner=lambda job: {"status": "done",
                            "result": {"status": "done"}},
        clock=lambda: 1_700_000_000.0)
    job = sched.create(Job(
        goal="do thing", toggle="browser", kind="once",
        run_at=1_700_000_000.0 - 10))
    assert sched.run_due()[0]["status"] == "done"
    assert sched.get(job.id).status == "done"


class _Panel:
    def __init__(self, paused=False, setter_fails=True):
        self._paused = paused
        self._setter_fails = setter_fails
        self.kill = NS(tripped=False)
        self.orb_state = NS(value="idle")
        self.scheduler = NS(active_summary=lambda: {
            "count": 0, "next_run": None, "watchers": 0})
        self.tasks = {}
        self.approvals = {}
        self.progress = NS(snapshot=lambda include_finished=0: {
            "tasks": [], "orb_state": "idle"})

    @property
    def paused(self):
        return self._paused

    @paused.setter
    def paused(self, value):
        if self._setter_fails:
            raise RuntimeError("panel flag stuck")
        self._paused = value


def test_daemon_pause_resume_verify_panel_flag(tmp_path):
    from friday.daemon.core import JarvisDaemon
    panel = _Panel(paused=False)
    daemon = JarvisDaemon(panel, state_dir=tmp_path / "a")
    status = daemon.pause()
    # Panel lane never paused: status must not claim paused.
    assert panel.paused is False
    assert status["paused"] is not True
    assert status["state"] != "paused"
    assert any("pause" in r for r in status["degraded_reasons"])
    panel2 = _Panel(paused=True)
    daemon2 = JarvisDaemon(panel2, state_dir=tmp_path / "b")
    daemon2.paused = True
    status2 = daemon2.resume()
    assert panel2.paused is True
    assert status2["paused"] is not False
    assert any("pause" in r or "resume" in r
               for r in status2["degraded_reasons"])


def test_kill_and_reset_routes_verify_post_state(tmp_path):
    panel, client = _panel_client(tmp_path)

    class Kill:
        tripped = False

        def trip(self):
            return False

        def reset(self):
            return False

    panel.kill = Kill()
    resp = client.post("/api/panel/kill", headers=H)
    assert resp.status_code != 200 or \
        resp.json().get("killed") is not True
    assert panel.kill.tripped is False
    panel.kill.tripped = True
    resp = client.post("/api/panel/kill/reset", headers=H)
    assert resp.status_code != 200 or \
        resp.json().get("killed") is not False
    assert panel.kill.tripped is True
    # Real switch still works end to end.
    from friday.human.executor import KillSwitch
    panel.kill = KillSwitch()
    assert client.post(
        "/api/panel/kill", headers=H).json()["killed"] is True
    assert panel.kill.tripped is True
    assert client.post(
        "/api/panel/kill/reset", headers=H).json()["killed"] \
        is False
    assert panel.kill.tripped is False


def test_settings_concurrent_updates_not_lost(tmp_path):
    panel, client = _panel_client(tmp_path)
    # Slow the validation window so both updates merge from the
    # same base if unserialised.
    import friday.profile.registry as registry_mod
    real_core = registry_mod.core_registry

    def slow_core():
        reg = real_core()
        real_spec = reg.spec

        def spec(key):
            time.sleep(0.05)
            return real_spec(key)
        reg.spec = spec
        return reg

    registry_mod.core_registry = slow_core
    try:
        results = []

        def put(payload):
            resp = client.put(
                "/api/panel/settings", headers=H,
                json={"settings": payload})
            results.append(resp.status_code)

        threads = [
            threading.Thread(
                target=put, args=({"voice.speed": 1.5},)),
            threading.Thread(
                target=put, args=({"voice.volume": 0.5},)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        registry_mod.core_registry = real_core
    assert results == [200, 200]
    assert panel.profile.settings.get("voice.speed") == 1.5
    assert panel.profile.settings.get("voice.volume") == 0.5
