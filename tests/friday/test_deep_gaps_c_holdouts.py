"""Deep-gaps lane C holdouts: secret plural/compound + leet
labels, pause bypass, partial-success verdicts.

Fakes only, dry-run, voice off, PC untouched.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

SECRET = "hunter2fakevalue"


# ---------------------------------------------------------- 1 secrets
@pytest.mark.parametrize("key", [
    "passwords", "tokens", "api_keys", "ssh_key_data",
    "my_passwords", "user_tokens", "apiKeys", "sshKeyData",
    "private_keys", "secret_keys",
])
def test_plural_compound_keys_redacted_obj_and_payload(key):
    from friday.secrets_text import payload_has_secret, redact_obj
    assert redact_obj({key: SECRET}) == {key: "[redacted]"}
    assert payload_has_secret({key: SECRET}) is True
    # Nested too.
    assert redact_obj({"outer": [{key: SECRET}]}) == \
        {"outer": [{key: "[redacted]"}]}


@pytest.mark.parametrize("key", [
    "token_count", "password_policy", "api_key_count",
    "password_length",
])
def test_metadata_keys_stay_usable(key):
    from friday.secrets_text import payload_has_secret, redact_obj
    assert redact_obj({key: 5}) == {key: 5}
    assert payload_has_secret({key: 5}) is False


@pytest.mark.parametrize("text", [
    f"passwords: {SECRET}", f"tokens: {SECRET}",
    f"api_keys: {SECRET}", f"ssh_key_data: {SECRET}",
    f"passwords {SECRET}", f"tokens {SECRET}",
    f"api_keys {SECRET}", f"ssh_key_data {SECRET}",
    f"api keys: {SECRET}", f"api keys {SECRET}",
    f"ssh key data: {SECRET}", f"secret keys: {SECRET}",
    f"private keys: {SECRET}",
])
def test_plural_compound_text_labels_redacted(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True
    assert SECRET not in redact(text)


@pytest.mark.parametrize("text", [
    f"p455w0rd: {SECRET}", f"t0ken: {SECRET}",
    f"s3cret: {SECRET}", f"api_k3y: {SECRET}",
    f"p455w0rd {SECRET}", f"t0ken {SECRET}",
    f"s3cret {SECRET}", f"api_k3y {SECRET}",
    f"api k3y: {SECRET}",
])
def test_leet_labels_redacted(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True
    assert SECRET not in redact(text)


@pytest.mark.parametrize("text", [
    "p455w0rd field", "t0ken count", "s3cret plan",
    "api_k3y guide", "passwords list dikhao",
    "tokens count 5", "api keys guide", "t0ken economy",
    "password field", "token economy",
])
def test_leet_and_plural_benign_guards(text):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is False
    assert redact(text) == text


def test_escalation_redact_delegates_canonical():
    from friday.escalation.core import leak_scan, redact
    for text in (f"passwords: {SECRET}", f"api_keys {SECRET}",
                 f"ssh_key_data: {SECRET}",
                 f"p455w0rd: {SECRET}", f"t0ken: {SECRET}"):
        assert SECRET not in redact(text)
        assert leak_scan(text) != []
    # Benign canonical guards survive delegation; the
    # escalation-only PII lane still redacts email/phone.
    assert redact("password is important") == \
        "password is important"
    assert leak_scan("password is important") == []
    assert "a@b.com" not in redact("mail a@b.com please")
    assert "9876543210" not in redact("call 9876543210")


def test_profile_strip_canonical_plural_compound_leet():
    from friday.profile.store import _strip_secrets
    out = _strip_secrets({
        "user_name": "Test",
        "passwords": SECRET, "tokens": SECRET,
        "api_keys": SECRET, "ssh_key_data": SECRET,
        "note": f"p455w0rd: {SECRET}",
        "nested": {"api_keys": SECRET, "theme": "dark"},
    })
    assert out["user_name"] == "Test"
    for key in ("passwords", "tokens", "api_keys",
                "ssh_key_data"):
        assert key not in out
    assert SECRET not in str(out)
    assert out["nested"] == {"theme": "dark"}


def test_profile_export_and_backup_strip_plural(tmp_path):
    import zipfile

    from friday.hardening.core import backup_profile
    from friday.profile import Profile, ProfileStore

    store = ProfileStore(tmp_path / "profiles")
    profile = Profile(user_name="Exporter")
    store.create(profile)
    folder = store.profile_dir("Exporter")
    # Plant plural/compound secret keys in profile.toml.
    toml = folder / "profile.toml"
    toml.write_text(
        toml.read_text(encoding="utf-8")
        + f'\n[planted]\npasswords = "{SECRET}"\n'
        + f'api_keys = "{SECRET}"\n'
        + f'ssh_key_data = "{SECRET}"\n',
        encoding="utf-8")
    dest = tmp_path / "out.toml"
    store.export_profile("Exporter", dest)
    assert SECRET not in dest.read_text(encoding="utf-8")
    archive = tmp_path / "backup.zip"
    backup_profile(folder, archive)
    with zipfile.ZipFile(archive) as zf:
        blob = b"".join(zf.read(name) for name in zf.namelist())
    assert SECRET.encode() not in blob


# ---------------------------------------------------------- 2 pause
def _panel(paused, tripped=False):
    return SimpleNamespace(
        kill=SimpleNamespace(tripped=tripped), paused=paused)


def test_execution_block_reason_includes_paused():
    from friday.kill_control import execution_block_reason
    assert "paused" in execution_block_reason(_panel(True))
    assert execution_block_reason(_panel(False)) == ""
    assert "unknown" in execution_block_reason(_panel(None))
    assert "kill" in execution_block_reason(
        _panel(True, tripped=True))


@pytest.fixture()
def _panel_client(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    from fastapi.testclient import TestClient

    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    client = TestClient(create_jarvis_api(api_key="", panel=panel),
                        raise_server_exceptions=False)
    return panel, client


def test_paused_terminal_refused_status_readonly_ok(_panel_client):
    panel, client = _panel_client
    panel.paused = True
    with client as c:
        # Read-only/status lanes still work while paused.
        assert c.get("/api/panel/tasks").status_code == 200
        assert c.get("/api/panel/orb").status_code == 200
        assert c.get("/api/panel/approvals").status_code == 200
        # Direct terminal execution is refused, not run.
        resp = c.post("/api/panel/terminal",
                      json={"command": "echo hi"})
        assert resp.status_code == 409, resp.text
        assert "paused" in resp.text
        # Approval-card creation queues pending under pause
        # (queueing is not execution); deciding it to
        # execute is refused with the card left pending.
        resp = c.post("/api/panel/approvals", json={
            "toggle": "shopping_payments",
            "action": "pay 500 to alice",
            "detail": "alice@example.com",
            "amount": 500})
        assert resp.status_code == 200, resp.text
        approval = resp.json()["approval"]
        assert approval["status"] == "pending"
        resp = c.post(
            f"/api/panel/approvals/{approval['id']}/decide",
            json={"decision": "once"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["ok"] is False
        assert "paused" in resp.text
        assert panel.approvals[approval["id"]].status == \
            "pending"


# ---------------------------------------------------------- 3 verdict
@pytest.mark.parametrize("word", [
    "partial success", "completed with errors",
    "done with errors", "partially successful",
    "partial_success", "completed_with_errors",
    "done_with_errors", "partially_successful",
    "success with errors", "finished with errors",
])
def test_partial_success_is_failure_every_lane(word):
    from friday.verdict import explicit_failure, record_failure
    assert explicit_failure(word) is True
    assert explicit_failure({"status": word}) is True
    assert explicit_failure({"state": word}) is True
    assert explicit_failure({"outcome": word}) is True
    assert explicit_failure({"verdict": word}) is True
    assert record_failure({"status": word}) is True
    assert record_failure({"state": word}) is True
    assert record_failure({"outcome": word}) is True
    assert record_failure({"verdict": word}) is True


@pytest.mark.parametrize("word", [
    "success", "completed", "done", "ok", "successful",
    "completed without errors", "done with no errors",
])
def test_clean_success_stays_clean(word):
    from friday.verdict import explicit_failure, record_failure
    assert explicit_failure(word) is False
    assert record_failure({"status": word}) is False
    assert record_failure({"outcome": word}) is False


def test_record_failure_state_outcome_verdict_exit_code():
    from friday.verdict import record_failure
    assert record_failure({"state": "failed"}) is True
    assert record_failure({"outcome": "failed"}) is True
    assert record_failure({"verdict": "failed"}) is True
    assert record_failure({"state": "completed"}) is False
    assert record_failure({"exit_code": 1}) is True
    assert record_failure({"exit_code": 0}) is False
    assert record_failure({"status": "success",
                           "exit_code": 2}) is True
    assert record_failure({"completed_with_errors": True}) is True
    assert record_failure({"completed_with_errors": False}) is False
    assert record_failure({"done_with_errors": True}) is True


def test_record_failure_fail_closed_past_scan_cap():
    from friday.verdict import record_failure
    big = {f"k{i}": i for i in range(300)}
    big["status"] = "failed"
    assert record_failure(big) is True
    # Even an all-clean record past the cap is uninspectable:
    # fail closed, never a silent partial scan reading clean.
    clean_big = {f"k{i}": i for i in range(300)}
    assert record_failure(clean_big) is True
    assert record_failure({"status": "completed"}) is False


def test_wiring_uses_verdict_leaf():
    from friday.wiring import _explicit_failure
    assert _explicit_failure("partial success") is True
    assert _explicit_failure(
        {"status": "completed with errors"}) is True
    assert _explicit_failure({"exit_code": 1}) is True
    assert _explicit_failure(
        {"completed_with_errors": True}) is True
    assert _explicit_failure("probing") is True
    assert _explicit_failure({"connected": False}) is True
    assert _explicit_failure({"connected": True}) is False
    assert _explicit_failure({"ok": True,
                              "status": "completed"}) is False
    assert _explicit_failure(None) is False
    assert _explicit_failure(True) is False
