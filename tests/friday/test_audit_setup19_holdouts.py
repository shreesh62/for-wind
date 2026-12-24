"""Audit setup19 holdouts: first-run/setup backend honesty.

Fresh install in spaced temp dirs, interrupted wizard, corrupt
profile, second-profile isolation, placeholder/cross-provider
keys, stale green, stale Chrome pin, truncated voice models.
No network (fake transport), voice never starts, no real keys.
"""
from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.placeholder_keys import is_placeholder_key
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)
from friday.router import ProviderRegistry, TransportResponse
from friday.router.vault import KeyInputError, KeyVault

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def make_panel(tmp_path, name="Test User"):
    profile = Profile(user_name=name)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def client_for(panel, api_key=""):
    return TestClient(create_jarvis_api(api_key=api_key, panel=panel))


def load_first_run():
    spec = importlib.util.spec_from_file_location(
        "first_run_setup19", ROOT / "packaging" / "first_run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------- placeholders
@pytest.mark.parametrize("value", [
    "", "change-me", "ChangeMe", "your-key-here", "<your key>",
    "${NVIDIA_API_KEY}", "nvapi-xxxx", "sk-or-your-key-here",
    "placeholder", "xxxxxx", "...",
])
def test_placeholder_keys_recognised(value):
    assert is_placeholder_key(value)


@pytest.mark.parametrize("value", [
    "nvapi-abc123def456", "sk-or-v1-abc123", "a-long-random-panel-key",
    "test-key-123",
])
def test_real_looking_keys_not_placeholders(value):
    assert not is_placeholder_key(value)


def test_placeholder_panel_key_never_authenticates(
        tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL",
                       raising=False)
    panel = make_panel(tmp_path)
    with client_for(panel, api_key="change-me") as c:
        r = c.get("/api/panel/setup",
                  headers={"X-API-Key": "change-me"})
    assert r.status_code == 401


def test_stale_placeholder_export_does_not_mask_env_file(
        tmp_path, monkeypatch):
    from friday.api.server import load_env
    env = tmp_path / "my env.env"
    env.write_text("REMOTE_API_KEY=real-generated-key-123\n",
                   encoding="utf-8")
    monkeypatch.setenv("JARVIS_ENV_FILE", str(env))
    monkeypatch.setenv("REMOTE_API_KEY", "change-me")
    load_env()
    import os
    assert os.environ["REMOTE_API_KEY"] == "real-generated-key-123"
    # A real exported value still wins over the file.
    monkeypatch.setenv("REMOTE_API_KEY", "exported-real-key")
    load_env()
    assert os.environ["REMOTE_API_KEY"] == "exported-real-key"


def test_placeholder_env_key_not_seeded_or_resolved(monkeypatch):
    from friday.models.credentials import (
        resolve_secret, seed_vault_from_env)
    from friday.safety.vault import SecretVault
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    vault = SecretVault(service="setup19-test")
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-xxxx")
    assert seed_vault_from_env(("NVIDIA_API_KEY",), vault=vault) == 0
    assert resolve_secret("NVIDIA_API_KEY", vault=vault) == ""


# ---------------------------------------------------------- first_run.py
def test_first_run_spaced_equals_preserves_real_key(tmp_path):
    first_run = load_first_run()
    first_run.ROOT = tmp_path
    env = tmp_path / ".env"
    env.write_text("REMOTE_API_KEY = my-real-panel-key\n"
                   "NVIDIA_API_KEY = nvapi-xxxx # template\n",
                   encoding="utf-8")
    assert first_run.prompt_keys(env, interactive=False) is True
    assert "my-real-panel-key" in env.read_text(encoding="utf-8")
    assert first_run.test_connectivity()["any_provider"] is False


def test_first_run_placeholder_variants_generate_and_idempotent(
        tmp_path):
    first_run = load_first_run()
    first_run.ROOT = tmp_path
    env = tmp_path / ".env"
    env.write_text('REMOTE_API_KEY="<paste yours>"\n',
                   encoding="utf-8")
    assert first_run.prompt_keys(env, interactive=False) is True
    first = first_run._env_value(
        env.read_text(encoding="utf-8"), "REMOTE_API_KEY")
    assert first and not first_run._is_placeholder(first)
    # Re-running setup keeps the generated key (idempotent).
    assert first_run.prompt_keys(env, interactive=False) is True
    assert first_run._env_value(
        env.read_text(encoding="utf-8"),
        "REMOTE_API_KEY") == first


def test_first_run_tmp_symlink_not_followed_and_env_dir(tmp_path):
    first_run = load_first_run()
    first_run.ROOT = tmp_path
    target = tmp_path / "elsewhere.txt"
    target.write_text("keep me", encoding="utf-8")
    (tmp_path / ".env.tmp").symlink_to(target)
    first_run._write_env(tmp_path / ".env", "REMOTE_API_KEY=x\n")
    assert target.read_text(encoding="utf-8") == "keep me"
    (tmp_path / "direnv").mkdir()
    with pytest.raises(OSError, match="folder"):
        first_run._write_env(tmp_path / "direnv", "x=1\n")


# ---------------------------------------------------------- fresh boot
def test_fresh_spaced_path_wizard_restart_idempotent(tmp_path):
    root = tmp_path / "My Jarvis Profiles"
    root.mkdir()
    store = ProfileStore(root)
    panel = PanelState(store=store, broker=CredentialBroker(
        Profile(user_name="default"), InMemoryBackend()))
    assert panel.profile.user_name == "default"
    assert panel.onboarded is False
    with client_for(panel) as c:
        r = c.put("/api/panel/profile",
                  json={"user_name": "Friend Example"})
        assert r.status_code == 200, r.text
        # Interrupted here: name saved, wizard not finished.
        assert c.get("/api/panel/profile").json()["onboarded"] \
            is False
    # Restart resumes unfinished, same folder, nothing wiped.
    panel2 = PanelState(store=ProfileStore(root))
    assert panel2.profile.user_name == "Friend Example"
    assert panel2.onboarded is False
    marker = panel2.profile_dir / "memory" / "keep.txt"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("keep", encoding="utf-8")
    with client_for(panel2) as c:
        assert c.post(
            "/api/panel/onboarding/complete").status_code == 200
        # Idempotent re-run.
        assert c.post(
            "/api/panel/onboarding/complete").status_code == 200
    panel3 = PanelState(store=ProfileStore(root))
    assert panel3.onboarded is True
    assert marker.read_text(encoding="utf-8") == "keep"
    setup = panel3.setup_checklist()
    item = {i["id"]: i for i in setup["items"]}["profile"]
    assert item["done"] is True
    # Voice is separate: fully_ready never claims it.
    assert setup["voice_ready"] is False
    assert setup["fully_ready"] is False


def test_corrupt_profile_quarantined_not_onboarded(tmp_path):
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="Friend Example"))
    target = root / "friend-example" / "profile.toml"
    target.write_text("not [valid toml", encoding="utf-8")
    panel = PanelState(store=ProfileStore(root))
    assert panel.onboarded is False
    assert any("corrupt" in n for n in panel.degraded_notices)
    kept = list((root / "friend-example").glob(
        "profile.toml.corrupt-*"))
    assert len(kept) == 1
    assert "not [valid" in kept[0].read_text(encoding="utf-8")
    setup = panel.setup_checklist()
    assert setup["ready"] is False


def test_quarantine_failure_leaves_corrupt_file_untouched(
        tmp_path, monkeypatch):
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="Friend Example"))
    target = root / "friend-example" / "profile.toml"
    target.write_text("broken", encoding="utf-8")
    store2 = ProfileStore(root)

    def boom(name):
        raise OSError("read-only folder")

    monkeypatch.setattr(store2, "quarantine", boom)
    panel = PanelState(store=store2)
    assert panel.onboarded is False
    assert target.read_text(encoding="utf-8") == "broken"
    assert any("left untouched" in n
               for n in panel.degraded_notices)


def test_quarantine_names_unique(tmp_path):
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="Friend"))
    target = tmp_path / "friend" / "profile.toml"
    first = store.quarantine("Friend")
    target.write_text("again", encoding="utf-8")
    second = store.quarantine("Friend")
    assert first != second
    assert first.is_file() and second.is_file()


# ---------------------------------------------------------- isolation
def test_import_second_profile_does_not_steal_active(tmp_path):
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="Owner One"))
    assert store.active_profile() == "owner-one"
    src = tmp_path / "import.toml"
    other = ProfileStore(tmp_path / "elsewhere")
    other.create(Profile(user_name="Friend Two"))
    other.export_profile("Friend Two", src)
    store.import_profile(src)
    assert store.active_profile() == "owner-one"
    assert "friend-two" in store.list_profiles()


def test_switch_then_unrelated_save_does_not_undo_switch(tmp_path):
    panel = make_panel(tmp_path, "Owner One")
    panel.store.create(Profile(user_name="Friend Two"))
    with client_for(panel) as c:
        r = c.post("/api/panel/profiles/switch",
                   json={"name": "friend-two"})
        assert r.status_code == 200, r.text
        r = c.post("/api/panel/toggles/browser",
                   json={"enabled": True})
        assert r.status_code == 200, r.text
    assert panel.store.active_profile() == "friend-two"


def test_rename_onto_other_profile_refused(tmp_path):
    panel = make_panel(tmp_path, "Owner One")
    panel.store.create(Profile(user_name="Friend Two"))
    with client_for(panel) as c:
        r = c.put("/api/panel/profile",
                  json={"user_name": "Friend Two"})
    assert r.status_code == 422
    assert "another profile" in r.json()["detail"]
    assert panel.profile.user_name == "Owner One"


# ---------------------------------------------------------- save rollback
def test_onboarding_and_voice_toggle_save_failure_rolls_back(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path, "Friend Example")
    panel.onboarded = False

    def boom():
        raise OSError("disk full")

    monkeypatch.setattr(panel, "save", boom)
    with client_for(panel) as c:
        r = c.post("/api/panel/onboarding/complete")
        assert r.status_code == 503
        assert panel.onboarded is False
        r = c.post("/api/panel/toggles/voice_listening",
                   json={"enabled": True})
        assert r.status_code == 503
    assert not panel.profile.explicitly_enabled("voice_listening")
    assert panel.voice_loop.status().get("running") is not True


# ---------------------------------------------------------- checklist
def test_setup_stale_chrome_selection_not_done(tmp_path, monkeypatch):
    panel = make_panel(tmp_path)
    panel.onboarded = True
    panel.profile.settings["browser.chrome_profile_mode"] = \
        "selected"
    panel.profile.settings[
        "browser.chrome_profile_directory"] = "Profile 9"
    monkeypatch.setattr(panel, "chrome_profile_view", lambda: {
        "profiles": [{"directory": "Default"}],
        "chrome_executable_found": True,
        "selection": {"mode": "selected",
                      "profile_directory": "Profile 9"},
        "selection_error": "Selected Chrome profile 'Profile 9' "
                           "was not found in your real Chrome",
    })
    setup = panel.setup_checklist()
    item = {i["id"]: i for i in setup["items"]}["chrome"]
    assert item["done"] is False
    assert item["code"] == "chrome_selection_stale"
    assert setup["ready"] is False


def test_setup_truncated_voice_and_broker_failure_honest(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path)
    panel.voice_components = {"ready": True, "files": {}}
    models = panel.profile_dir / "models"
    models.mkdir(parents=True, exist_ok=True)
    (models / "hey_jarvis.onnx").write_bytes(b"tiny")
    monkeypatch.setattr(
        panel.broker, "handles",
        lambda: (_ for _ in ()).throw(RuntimeError("locked")))
    setup = panel.setup_checklist()
    items = {i["id"]: i for i in setup["items"]}
    assert items["voice"]["done"] is False
    assert items["credentials"]["done"] is False
    assert items["credentials"]["code"] == "credentials_unknown"
    assert setup["fully_ready"] is False


# ---------------------------------------------------------- key paste
def make_vault(tmp_path):
    profile = Profile(user_name="Test User")
    broker = CredentialBroker(profile, InMemoryBackend())
    calls = []

    def transport(method, url, headers, payload, timeout):
        calls.append((method, url))
        if method == "GET":
            return TransportResponse(
                200, {}, {"data": [
                    {"id": "nvidia/nemotron-3.5-lightning-30b-a3b"}]},
                latency_s=0.01)
        return TransportResponse(
            401, {}, {"error": "invalid"}, latency_s=0.01)

    vault = KeyVault(ProviderRegistry(), broker, transport,
                     state_path=tmp_path / "provider-status.json")
    return vault, broker, calls


@pytest.mark.parametrize("provider,key", [
    ("nvidia", "nvapi-xxxx"),
    ("nvidia", "change-me"),
    ("nvidia", "sk-or-v1-real-looking-key"),
    ("openrouter", "nvapi-real-looking-key"),
    ("nvidia", "gsk_real-looking-key"),
    ("nvidia", "nvapi-abc def"),
    ("nvidia", "x" * 600),
])
def test_bad_key_pastes_refused_nothing_saved(tmp_path, provider, key):
    vault, _broker, calls = make_vault(tmp_path)
    with pytest.raises(KeyInputError) as caught:
        vault.store_key(provider, key)
    assert key not in str(caught.value)
    assert vault.status(provider).saved is False
    assert calls == []


def test_bearer_quoted_key_paste_normalised_never_echoed(tmp_path):
    vault, _broker, _calls = make_vault(tmp_path)
    status = vault.store_key("nvidia", ' "Bearer nvapi-abc123" ')
    assert status.saved is True
    assert "nvapi-abc123" not in json.dumps(status.to_dict())


def test_stale_green_cleared_on_replace_and_delete(tmp_path):
    vault, broker, _calls = make_vault(tmp_path)
    vault.store_key("nvidia", "nvapi-first-key")
    state = tmp_path / "provider-status.json"
    state.write_text(json.dumps({"nvidia": {
        "state": "green", "checked_at": time.time(),
        "detail": "working"}}), encoding="utf-8")
    # Replace: persisted green must be cleared immediately.
    vault.store_key("nvidia", "nvapi-second-key")
    assert "green" not in state.read_text(encoding="utf-8")
    vault2 = KeyVault(ProviderRegistry(), broker,
                      vault.transport, state_path=state)
    assert vault2.status("nvidia").state == "saved"
    # Delete then re-add: still not green.
    state.write_text(json.dumps({"nvidia": {
        "state": "green", "checked_at": time.time()}}),
        encoding="utf-8")
    assert vault.delete_key("nvidia") is True
    assert "green" not in state.read_text(encoding="utf-8")


def test_persisted_key_state_future_and_corrupt_rows_ignored(tmp_path):
    vault, broker, _calls = make_vault(tmp_path)
    vault.store_key("nvidia", "nvapi-real-key")
    state = tmp_path / "provider-status.json"
    state.write_text(json.dumps({"nvidia": {
        "state": "green", "checked_at": time.time() + 86400,
        "models_seen": "lots", "latency_s": "fast",
        "detail": "nvapi-secret-leak"}}), encoding="utf-8")
    vault2 = KeyVault(ProviderRegistry(), broker,
                      vault.transport, state_path=state)
    assert vault2.status("nvidia").state != "green"
    assert "nvapi-secret-leak" not in json.dumps(
        vault2.status("nvidia").to_dict())


def test_probe_auth_failure_stops_and_is_actionable(tmp_path):
    vault, _broker, calls = make_vault(tmp_path)
    vault.store_key("nvidia", "nvapi-wrong-key")
    status = vault.test_key("nvidia")
    assert status.state == "red"
    assert "rejected" in status.detail
    assert "nvapi-wrong-key" not in status.detail
    chats = [c for c in calls if c[0] == "POST"]
    assert len(chats) == 1  # no seed-hopping on a bad key


# ---------------------------------------------------------- API bounds
def test_setup_api_bounds_and_strict_consent(tmp_path):
    panel = make_panel(tmp_path)
    secret = "nvapi-do-not-echo-me"
    with client_for(panel) as c:
        r = c.post("/api/panel/router/providers/nvidia/key",
                   json={"api_key": [secret]})
        assert r.status_code == 422
        assert secret not in r.text
        r = c.post("/api/panel/router/providers/nvidia/key",
                   json={"api_key": "nvapi-xxxx", "extra": 1})
        assert r.status_code == 422
        r = c.post("/api/panel/router/providers/groq/key",
                   json={"api_key": "gsk_whatever"})
        assert r.status_code == 404
        r = c.post("/api/panel/voice/download",
                   json={"consent": "yes"})
        assert r.status_code == 422
        r = c.post("/api/panel/chrome-profile", json={
            "mode": "dedicated_fallback",
            "explicit_fallback": "yes"})
        assert r.status_code == 422
        r = c.put("/api/panel/profile", json={
            "user_name": "Friend", "onboarded": True})
        assert r.status_code == 422
        # No consent: nothing fetched, honest job state.
        r = c.post("/api/panel/voice/download",
                   json={"consent": False})
        assert r.status_code == 200
        assert r.json()["job"]["status"] == "needs_consent"
    assert panel.voice_loop.status().get("running") is not True


def test_download_manager_empty_and_duplicate_specs(tmp_path):
    from friday.onboarding import DownloadManager, MANIFEST
    manager = DownloadManager(tmp_path / "models")
    with pytest.raises(ValueError):
        manager.start([], consent=True)
    job = manager.start([MANIFEST[0], MANIFEST[0]], consent=False)
    assert len(job["models"]) == 1
    assert job["status"] == "needs_consent"
