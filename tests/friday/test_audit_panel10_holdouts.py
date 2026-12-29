"""Audit panel10 holdouts: blind/pass-only except handlers in
friday/api/routes/panel.py must not turn a failure into fake
success, stale state presented as fresh, or an empty diagnostic.

Unseen shapes: a directory where the inbox file belongs, a bare
``ValueError()``, a secret-bearing broker error, a ledger that
raises during kill cleanup, discovery that raises instead of
returning empty.  Voice stays off; nothing leaves the VM.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import (
    Approval, PanelState, PanelTask, _decide_approval,
    _exc_detail, _submit_task, _typed_error,
)
from friday.mechanisms import exact_approval_binding
from friday.profile import (
    AutonomyLevel, CredentialBroker, InMemoryBackend, Profile,
    ProfileStore,
)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def make_panel(tmp_path):
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def client_for(panel):
    return TestClient(create_jarvis_api(api_key="", panel=panel))


def break_inbox(panel):
    """A directory where the inbox file belongs: every persist
    fails with a real OSError, no mocking of the code under test."""
    path = panel._inbox_path()
    if path.is_file():
        path.unlink()
    path.mkdir(exist_ok=True)


# ---------------------------------------------------------- helpers

def test_typed_detail_never_erases():
    assert _exc_detail(ValueError()) == "ValueError"
    assert _typed_error(RuntimeError()) == "RuntimeError"
    assert _typed_error(KeyError("x")) == "KeyError: 'x'"
    assert _exc_detail(ValueError("s3cr3t-value"),
                       include_message=False) == "ValueError"
    long = _exc_detail(ValueError("y" * 900))
    assert len(long) == 300


# ---------------------------------------------------------- inbox

def test_persist_inbox_failure_is_visible(tmp_path):
    panel = make_panel(tmp_path)
    break_inbox(panel)
    assert panel.persist_inbox() is False
    # Directory-as-file: IsADirectoryError on POSIX,
    # PermissionError (WinError 5) on Windows.
    assert panel._inbox_persist_error.startswith(
        ("IsADirectoryError:", "PermissionError:"))
    notices = panel._degraded_notices_view()
    assert len(notices) == 1
    assert notices[0].startswith((
        "approvals/tasks inbox could not be saved "
        "(IsADirectoryError:",
        "approvals/tasks inbox could not be saved "
        "(PermissionError:"))
    assert notices[0].endswith(
        "decisions and tasks are held in memory only and "
        "would not survive a restart")


def test_create_approval_reports_unpersisted(tmp_path):
    panel = make_panel(tmp_path)
    panel.profile.set_level("browser", AutonomyLevel.ASK)
    break_inbox(panel)
    with client_for(panel) as c:
        r = c.post("/api/panel/approvals", json={
            "toggle": "browser", "action": "open example"})
    assert r.status_code == 200
    body = r.json()
    assert body["approval"]["toggle"] == "browser"
    assert body["approval"]["action"] == "open example"
    assert body["approval"]["status"] == "pending"
    assert len(body["approval"]["id"]) == 12
    assert body["decision"] == {
        "allowed": False, "needs_approval": True,
        "notify": False,
        "reason": "browser is set to ask first",
        "toggle": "browser", "rule_id": ""}
    assert body["persisted"] is False
    assert body["ok"] is False
    assert body["detail"].startswith((
        "approval is held in memory only; saving it failed "
        "(IsADirectoryError:",
        "approval is held in memory only; saving it failed "
        "(PermissionError:"))
    assert body["detail"].endswith(
        "and it would be lost on restart")


def test_approval_decision_not_executed_when_unpersistable(tmp_path):
    panel = make_panel(tmp_path)
    ran = []
    panel.terminal = SimpleNamespace(
        run=lambda *a, **k: ran.append(a))
    action = "terminal:echo hello"
    approval = Approval(
        "ap1", "coding", action, "echo hello", None,
        binding=exact_approval_binding(action, None, "echo hello",
                                       toggle="coding"))
    panel._add_approval(approval)
    break_inbox(panel)
    with pytest.raises(HTTPException) as caught:
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap1", "once")
    assert caught.value.status_code == 503
    assert caught.value.detail.startswith((
        "approval decision could not be saved (IsADirectoryError: ",
        "approval decision could not be saved (PermissionError: "))
    assert "; action not executed, ask again " in \
        caught.value.detail
    assert caught.value.detail.endswith(
        "once storage is fixed")
    assert ran == []  # fail closed: no execution, no resurrection
    assert approval.status == "approved"  # no re-decide this boot


def test_always_rule_rolled_back_when_save_fails(tmp_path,
                                                  monkeypatch):
    panel = make_panel(tmp_path)
    approval = Approval(
        "ap2", "browser", "open example", "", 5.0,
        binding=exact_approval_binding("open example", 5.0, "",
                                       toggle="browser"))
    panel._add_approval(approval)
    before = list(panel.profile.standing_rules)

    def boom():
        raise OSError()

    monkeypatch.setattr(panel, "save", boom)
    with pytest.raises(HTTPException) as caught:
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap2", "always")
    assert caught.value.status_code == 503
    assert caught.value.detail == (
        "standing rule could not be saved (OSError); approval "
        "left pending, nothing executed")
    assert approval.status == "pending"
    assert panel.profile.standing_rules == before


def test_load_inbox_partial_corruption_commits_nothing(tmp_path):
    panel = make_panel(tmp_path)
    panel.approvals.clear()
    panel.tasks.clear()
    data = {
        "approvals": [
            {"id": "good", "toggle": "browser",
             "action": "open", "status": "pending"},
            {"id": "bad"},  # missing toggle/action mid-file
        ],
        "tasks": [{"id": "t1", "goal": "research",
                   "status": "queued"}],
    }
    panel._inbox_path().write_text(json.dumps(data),
                                   encoding="utf-8")
    panel._load_inbox()
    assert panel.approvals == {}
    assert panel.tasks == {}
    # crazy73: the corrupt file is quarantined aside, not
    # left for the next persist to wipe.
    assert len(panel.degraded_notices) == 1
    assert panel.degraded_notices[0].startswith(
        "approvals/tasks inbox unreadable (KeyError: "
        "'approval id/toggle/action missing'); "
        "started with empty inbox; corrupt file "
        "quarantined to approvals-tasks.json.corrupt-")
    assert not panel._inbox_path().exists()


def test_waiting_approval_task_persisted_with_approval(tmp_path):
    panel = make_panel(tmp_path)
    panel.profile.set_level("browser", AutonomyLevel.ASK)
    task = _submit_task(panel, SimpleNamespace(bridge=None),
                        "research the thing", toggle="browser")
    assert task.status == "waiting_approval"
    on_disk = json.loads(panel._inbox_path().read_text(
        encoding="utf-8"))
    assert [a["id"] for a in on_disk["approvals"]] == [
        task.approval_id]
    saved = {t["id"]: t for t in on_disk["tasks"]}
    assert saved[task.id]["status"] == "waiting_approval"


# ---------------------------------------------------------- terminal

def test_terminal_parser_refusal_is_not_approvable(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        r = c.post("/api/panel/terminal", json={
            "command": "echo hi; echo bye", "approved": True})
    result = r.json()["result"]
    assert result["ok"] is False
    assert result["classification"] == "refused"
    assert panel.approvals == {}


def test_approved_terminal_parse_refusal_never_runs(tmp_path):
    panel = make_panel(tmp_path)
    ran = []
    panel.terminal = SimpleNamespace(
        run=lambda *a, **k: ran.append(a))
    command = "echo hi && echo bye"
    action = f"terminal:{command}"
    approval = Approval(
        "ap3", "coding", action, command, None,
        binding=exact_approval_binding(action, None, command,
                                       toggle="coding"))
    panel._add_approval(approval)
    out = _decide_approval(panel, SimpleNamespace(bridge=None),
                           "ap3", "once")
    assert out["terminal_result"]["ok"] is False
    assert out["terminal_result"]["classification"] == "refused"
    assert ran == []


# ---------------------------------------------------------- settings / kill

def test_overlay_settings_save_failure_is_503(tmp_path,
                                               monkeypatch):
    panel = make_panel(tmp_path)

    def boom():
        raise OSError()

    monkeypatch.setattr(panel, "save", boom)
    with client_for(panel) as c:
        r = c.put("/api/panel/overlay/settings",
                  json={"reduced_motion": True})
    assert r.status_code == 503
    assert r.json() == {"detail": (
        "overlay settings could not be saved (OSError); they "
        "were left as they were, so nothing would revert on "
        "restart")}


def test_kill_cleanup_isolated_and_honest(tmp_path, monkeypatch):
    panel = make_panel(tmp_path)
    task = PanelTask("killtask", "research x", status="queued")
    panel._add_task(task)
    stopped = []
    panel.voice_loop = SimpleNamespace(
        stop=lambda: stopped.append(True))

    def boom(*a, **k):
        raise RuntimeError()

    monkeypatch.setattr(panel.task_ledger, "record", boom)
    with client_for(panel) as c:
        r = c.post("/api/panel/kill")
    body = r.json()
    assert body == {"killed": True,
                    "cleanup_errors": ["RuntimeError"]}
    assert stopped == [True, True]  # kill + shutdown repeat
    assert task.status == "killed"
    on_disk = json.loads(panel._inbox_path().read_text(
        encoding="utf-8"))
    assert {t["id"]: t["status"]
            for t in on_disk["tasks"]}["killtask"] == "killed"


# ---------------------------------------------------------- discovery

def test_setup_route_check_failure_not_ready(tmp_path,
                                             monkeypatch):
    panel = make_panel(tmp_path)
    monkeypatch.setattr(
        panel.router_service, "providers_view",
        lambda: [{"id": "prov", "key": {
            "saved": True, "state": "green"}}])

    def boom(**kwargs):
        raise RuntimeError()

    monkeypatch.setattr(panel.router_service, "route_state", boom)
    setup = panel.setup_checklist()
    item = {i["id"]: i for i in setup["items"]}["model_key"]
    assert item["done"] is False
    assert item["code"] == "route_check_failed"
    assert item["next"] == (
        "key test is green (prov) but checking whether an answer "
        "route is usable failed (RuntimeError); setup is not "
        "confirmed ready")
    assert setup["diagnosis"]["discovery_errors"]["route"] == \
        "RuntimeError"


def test_setup_provider_discovery_failure_not_no_key(tmp_path,
                                                     monkeypatch):
    panel = make_panel(tmp_path)

    def boom():
        raise ValueError()

    monkeypatch.setattr(panel.router_service, "providers_view",
                        boom)
    setup = panel.setup_checklist()
    item = {i["id"]: i for i in setup["items"]}["model_key"]
    assert item["done"] is False
    assert item["code"] == "provider_discovery_failed"
    assert item["next"] == (
        "could not read model provider states (ValueError); "
        "whether a key is saved or a local chat model is "
        "detected is unknown, not absent. Check the Model "
        "providers section")


def test_doctor_provider_failure_named(tmp_path, monkeypatch):
    panel = make_panel(tmp_path)

    def boom():
        raise KeyError()

    monkeypatch.setattr(panel.router_service, "providers_view",
                        boom)
    report = panel.doctor_view()
    blob = json.dumps(report)
    assert blob.count("model provider discovery failed") == 1
    assert blob.count("KeyError") == 1
    # No fabricated top-level ok: status/counts carry the verdict.
    assert sorted(report) == [
        "checks", "counts", "generated_at", "status", "summary"]
    assert report["status"] == "warn"
    assert report["counts"] == {"ok": 9, "warn": 4, "fail": 0}
    install = {c["name"]: c for c in report["checks"]}["install"]
    assert install["status"] == "warn"
    assert install["detail"] == (
        "Jarvis started in a degraded state: model provider "
        "discovery failed (KeyError); provider key states are "
        "unknown, not absent")


def test_no_model_keyed_lookup_failure_not_no_key(tmp_path,
                                                  monkeypatch):
    panel = make_panel(tmp_path)
    monkeypatch.setattr(panel, "_run_desktop_command",
                        lambda text: None)
    monkeypatch.setattr(
        panel.conversation, "handle",
        lambda text, session="voice", source="voice",
        model_answer=None: {"status": "no_model",
                            "answer": "x"})

    def boom():
        raise RuntimeError()

    monkeypatch.setattr(panel.router_adapter, "keyed_providers",
                        boom)
    out = panel.handle_command_text("explain recursion")
    assert out["answer"] == (
        "Could not check which model providers are configured "
        "(RuntimeError); this does not mean no key is saved or "
        "no local chat model is detected. Check the Model "
        "providers section.")


# ---------------------------------------------------------- credentials

def test_credential_store_error_never_echoes_secret(tmp_path,
                                                    monkeypatch):
    panel = make_panel(tmp_path)
    secret = "hunter2-unseen-secret"

    def boom(*a, **k):
        raise ValueError(secret)

    monkeypatch.setattr(panel.broker, "store", boom)
    with client_for(panel) as c:
        r = c.post("/api/panel/credentials", json={
            "service": "example", "username": "someone",
            "origin": "https://example.com", "secret": secret})
    assert r.status_code == 422
    assert r.json()["detail"] == "ValueError"
    assert secret not in r.text


def test_empty_value_error_detail_is_typed(tmp_path, monkeypatch):
    panel = make_panel(tmp_path)

    def boom(updates):
        raise ValueError()

    monkeypatch.setattr(panel, "update_settings", boom)
    with client_for(panel) as c:
        r = c.put("/api/panel/settings",
                  json={"settings": {"voice.speed": 1.0}})
    assert r.status_code == 422
    assert r.json()["detail"] == "ValueError"


# ---------------------------------------------------------- progress

def test_command_progress_create_failure_named(tmp_path,
                                               monkeypatch):
    panel = make_panel(tmp_path)

    def boom(*a, **k):
        raise RuntimeError()

    monkeypatch.setattr(panel.progress, "create_task", boom)
    with client_for(panel) as c:
        r = c.post("/api/panel/command",
                   json={"text": "what time is it"})
    body = r.json()
    assert body["progress_error"] == "RuntimeError"
    assert "progress_id" not in body


def test_command_progress_note_failure_keeps_card(tmp_path,
                                                  monkeypatch):
    panel = make_panel(tmp_path)

    def boom():
        raise OSError()

    monkeypatch.setattr(panel.overlay, "wake", boom)
    with client_for(panel) as c:
        r = c.post("/api/panel/command",
                   json={"text": "what time is it"})
    body = r.json()
    assert len(body["progress_id"]) == 12
    assert all(c in "0123456789abcdef"
               for c in body["progress_id"])
    assert body["progress_error"] == "OSError"
