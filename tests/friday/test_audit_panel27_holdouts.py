"""Audit panel27 holdouts: strict-bool coercion, highest-risk lane,
approval decide atomicity/kill, fabricated success, unbounded inputs,
secret echo, and rollback on unpersisted mutations in panel.py.

Synthetic state only; voice off; no real API/desktop contact.
"""
from __future__ import annotations

import asyncio
import json
import math
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import (
    Approval, PanelState, PanelTask, _decide_approval, _execute_task,
    _submit_task,
)
from friday.mechanisms import exact_approval_binding
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore,
)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def make_panel(tmp_path, profile=None):
    profile = profile or Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def client_for(panel, **kw):
    return TestClient(create_jarvis_api(api_key="", panel=panel),
                      raise_server_exceptions=False, **kw)


def set_setting(panel, key, value):
    panel.profile.settings = dict(panel.profile.settings or {})
    panel.profile.settings[key] = value


# ------------------------------------------------ strict-bool settings
def test_escalation_enabled_false_string_is_off(tmp_path):
    panel = make_panel(tmp_path)
    set_setting(panel, "escalation.enabled", "false")
    ran = []
    panel.escalator = SimpleNamespace(
        run=lambda *a, **k: ran.append(a))
    with client_for(panel) as c:
        r = c.post("/api/panel/escalation/run",
                   json={"goal": "research x"})
    assert r.json()["status"] == "disabled"
    assert ran == []


def test_repair_enabled_false_string_is_off(tmp_path):
    panel = make_panel(tmp_path)
    set_setting(panel, "repair.enabled", "false")
    with client_for(panel) as c:
        r = c.post("/api/panel/repair/propose",
                   json={"error_text": "boom"})
        r2 = c.post("/api/panel/repair/rollback/abc")
    assert r.status_code == 409
    assert r2.status_code == 409


def test_queue_and_orb_false_string_is_off(tmp_path):
    panel = make_panel(tmp_path)
    set_setting(panel, "cloud.queue_enabled", "false")
    set_setting(panel, "ui.orb_always_visible", "false")
    with client_for(panel) as c:
        assert c.get("/api/panel/queue").json()["enabled"] is False
        assert c.get("/api/panel/orb").json()["always_visible"] is False


def test_observer_consent_false_string_is_off(tmp_path):
    panel = make_panel(tmp_path)
    panel.profile.set_enabled("messaging", True)
    set_setting(panel, "people.learning_enabled", "false")
    set_setting(panel, "people.gui_observation_risk_accepted", 1)
    with client_for(panel) as c:
        body = c.post("/api/panel/observer/run-once").json()
    assert body["status"] in ("consent_off", "risk_not_accepted",
                              "refused")
    assert body["status"] != "done"


def test_memory_import_and_learn_false_string_is_off(tmp_path):
    panel = make_panel(tmp_path)
    set_setting(panel, "memory.import_enabled", "false")
    set_setting(panel, "memory.learn_preferences", "false")
    with client_for(panel) as c:
        body = c.post("/api/panel/memory-import/import", json={
            "content_text": "{}", "consent": True}).json()
        body2 = c.post("/api/panel/memory-brain/extract",
                       json={"text": "I like tea"}).json()
    assert body["status"] == "import_disabled"
    assert body2["status"] == "disabled"


def test_apply_settings_live_strict_bool_and_numbers(tmp_path):
    panel = make_panel(tmp_path)
    set_setting(panel, "escalation.allow_personal_context", "false")
    set_setting(panel, "repair.require_approval_consequential", 0)
    set_setting(panel, "repair.max_attempts_per_error", "many")
    applied = panel.apply_settings_live([])
    assert panel.escalator.allow_personal is False
    # Only an explicit False disables the approval requirement.
    assert panel.repair.require_approval is True
    assert 1 <= panel.repair.max_attempts <= 10
    assert "errors" not in applied
    assert applied["repair"] == {
        "max_attempts": 3, "require_approval": True}


def test_onboarded_false_string_not_onboarded(tmp_path):
    profile = Profile(user_name="Named Person",
                      settings={"onboarded": "false"})
    panel = make_panel(tmp_path, profile)
    assert panel.onboarded is False


def test_domain_consent_false_string_not_consent(tmp_path):
    profile = Profile(user_name="Test User", settings={
        "memory.domain_instagram": "false",
        "memory.domain_gmail": 1})
    panel = make_panel(tmp_path, profile)
    assert panel.memory_brain.consent["instagram"] is False
    assert panel.memory_brain.consent["gmail"] is False


def test_dedicated_fallback_false_string_not_opt_in(tmp_path):
    panel = make_panel(tmp_path)
    set_setting(panel, "browser.chrome_profile_mode",
                "dedicated_fallback")
    set_setting(panel, "browser.allow_dedicated_fallback", "false")
    view = panel.chrome_profile_summary()
    assert view["mode"] == "unresolved"
    assert view["is_dedicated_fallback"] is False
    with pytest.raises(ValueError):
        panel.update_settings(
            {"browser.chrome_profile_mode": "dedicated_fallback"})


# ------------------------------------------------ steps / lane / preapproved
def test_executor_step_flags_lane_and_preapproved_strict(tmp_path):
    panel = make_panel(tmp_path)
    captured = {}

    class FakeOperator:
        def run(self, goal, toggle, steps, lane="foreground",
                task_id="", preapproved=False):
            captured.update(steps=steps, lane=lane,
                            preapproved=preapproved)
            return SimpleNamespace(
                to_dict=lambda: {"ok": True, "status": "done"})

    panel.operator = FakeOperator()
    panel._exec_ctx.preapproved = "false"
    plan = {"goal": "read then open", "toggle": "browser", "steps": [
        {"action": "read", "target": "page"},
        {"action": "open", "target": "https://example.invalid",
         "exact": 0, "preserve_draft": 0,
         "allow_submit_keys": "false", "optional": 1}]}
    asyncio.run(panel.agents.executor(plan))
    # Highest-risk step gates the lane: open is foreground even
    # though the first step is a background read.
    assert captured["lane"] == "foreground"
    assert captured["preapproved"] is False
    step = captured["steps"][1]
    assert step.allow_submit_keys is False
    assert step.optional is False
    # Corrupt protective flags fail safe, never loosen.
    assert step.exact is True
    assert step.preserve_draft is True


# ------------------------------------------------ model strictness / bounds
@pytest.mark.parametrize("path,payload", [
    ("/api/panel/terminal", {"command": "echo hi", "approved": "yes"}),
    ("/api/panel/signin", {"service": "gmail", "approved": 1}),
    ("/api/panel/signin", {"service": "gmail", "background": "false"}),
    ("/api/panel/escalation/run",
     {"goal": "x", "confirm_personal": "yes",
      "sensitivity": "personal"}),
    ("/api/panel/memory-import/import",
     {"content_text": "{}", "consent": 1}),
    ("/api/panel/cloud/settings", {"enabled": 1}),
    ("/api/panel/cloud/settings", {"enabled": True, "secret": 12345}),
])
def test_consent_bools_are_strict(tmp_path, path, payload):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        r = c.post(path, json=payload)
    assert r.status_code == 422, (path, r.text[:200])


def test_overlay_bool_strict(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        r = c.put("/api/panel/overlay/settings",
                  json={"enabled": 1})
    assert r.status_code == 422


@pytest.mark.parametrize("path,payload", [
    ("/api/panel/operator/run",
     {"goal": "x", "steps": [{"action": "read"}] * 500}),
    ("/api/panel/operator/run",
     {"goal": "x", "steps": [{"action": "type",
                              "text": "y" * 50000}]}),
    ("/api/panel/repair/propose",
     {"error_text": "boom",
      "files": {f"f{i}.py": "x" for i in range(200)}}),
    ("/api/panel/memory-import/preview",
     {"content_text": "x" * 3000000}),
    ("/api/panel/queue",
     {"goal": "x", "idempotency_key": "k" * 5000}),
    ("/api/panel/jobs", {"goal": "x", "toggle": "t" * 5000}),
    ("/api/panel/memory", {"kind": "fact", "text": "hi",
                           "source": "s" * 5000}),
])
def test_unbounded_inputs_rejected(tmp_path, path, payload):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        r = c.post(path, json=payload)
    # 413 = app body cap, 422 = field bound: either refuses.
    assert r.status_code in (413, 422), \
        (path, r.status_code, r.text[:200])


def test_unknown_toggle_not_echoed(tmp_path):
    panel = make_panel(tmp_path)
    marker = "z" * 4000
    with client_for(panel) as c:
        r = c.post("/api/panel/approvals",
                   json={"toggle": marker, "action": "open x"})
        r2 = c.post(f"/api/panel/router/providers/{marker}/test")
    assert r.status_code in (404, 422) and marker not in r.text
    assert r2.status_code == 404 and marker not in r2.text


# ------------------------------------------------ approval decide
def _terminal_approval(panel, approval_id="ap1"):
    action = "terminal:echo hello"
    approval = Approval(
        approval_id, "coding", action, "echo hello", None,
        binding=exact_approval_binding(action, None, "echo hello",
                                       toggle="coding"))
    panel._add_approval(approval)
    return approval


def _fake_terminal(panel, ran):
    panel.terminal = SimpleNamespace(run=lambda argv, approved=False:
        ran.append(argv) or SimpleNamespace(
            ok=True, classification=SimpleNamespace(level="safe"),
            to_dict=lambda: {"ok": True}))


def test_decide_kill_blocks_terminal_and_stays_pending(tmp_path):
    panel = make_panel(tmp_path)
    approval = _terminal_approval(panel)
    ran = []
    _fake_terminal(panel, ran)
    panel.kill.trip()
    with pytest.raises(HTTPException) as caught:
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap1", "once")
    assert caught.value.status_code == 409
    assert approval.status == "pending"
    assert ran == []


def test_decide_concurrent_single_flight(tmp_path, monkeypatch):
    panel = make_panel(tmp_path)
    _terminal_approval(panel)
    ran = []
    _fake_terminal(panel, ran)
    import friday.mechanisms as mechanisms
    real = mechanisms.exact_approval_binding
    barrier = threading.Barrier(2)

    def slow_binding(*a, **k):
        try:
            barrier.wait(timeout=0.6)
        except threading.BrokenBarrierError:
            pass
        return real(*a, **k)

    monkeypatch.setattr(mechanisms, "exact_approval_binding",
                        slow_binding)
    outcomes = []

    def decide():
        try:
            _decide_approval(panel, SimpleNamespace(bridge=None),
                             "ap1", "once")
            outcomes.append("ok")
        except HTTPException as exc:
            outcomes.append(exc.status_code)

    threads = [threading.Thread(target=decide) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert outcomes.count("ok") == 1
    assert len(ran) == 1


@pytest.mark.parametrize("cap", [float("nan"), float("inf"), -5, True])
def test_decide_cap_must_be_finite_positive(tmp_path, cap):
    panel = make_panel(tmp_path)
    action = "open example"
    approval = Approval(
        "ap1", "browser", action, "", 10.0,
        binding=exact_approval_binding(action, 10.0, "",
                                       toggle="browser"))
    panel._add_approval(approval)
    with pytest.raises(HTTPException) as caught:
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap1", "always", cap=cap)
    assert caught.value.status_code == 422
    assert approval.status == "pending"
    assert panel.profile.standing_rules == []


def test_decide_repair_missing_pending_stays_pending(tmp_path):
    panel = make_panel(tmp_path)
    action = "repair:abc123"
    detail = "test and promote"
    approval = Approval(
        "ap1", "coding", action, detail, None,
        binding=exact_approval_binding(action, None, detail,
                                       toggle="coding"))
    panel._add_approval(approval)
    with pytest.raises(HTTPException) as caught:
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap1", "once")
    assert caught.value.status_code == 409
    assert approval.status == "pending"


def test_decide_invalid_decision_rejected_before_mutation(tmp_path):
    panel = make_panel(tmp_path)
    approval = _terminal_approval(panel)
    with pytest.raises(HTTPException) as caught:
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap1", "onse")
    assert caught.value.status_code == 422
    assert approval.status == "pending"


def test_consolidation_invalid_decision_not_a_deny(tmp_path):
    panel = make_panel(tmp_path)
    calls = []
    panel.memory_brain.decide_consolidation = (
        lambda diff_id, approved: calls.append(approved) or {})
    with client_for(panel) as c:
        r = c.post(
            "/api/panel/memory-brain/consolidation/d1/decide",
            json={"decision": "onse"})
    assert r.status_code == 422
    assert calls == []


# ------------------------------------------------ fabricated success
@pytest.mark.parametrize("status", ["failed", "mystery_status",
                                    "no_model", "unknown"])
def test_command_unknown_or_failed_status_not_verified_done(
        tmp_path, status):
    panel = make_panel(tmp_path)
    panel.conversation.handle = lambda *a, **k: {
        "answer": "could not", "status": status, "routine": "",
        "task": None}
    with client_for(panel) as c:
        body = c.post("/api/panel/command",
                      json={"text": "hello there friend"}).json()
        card = c.get(
            f"/api/panel/progress/{body['progress_id']}").json()["task"]
    assert card["state"] != "done"


def test_execute_verified_false_string_not_done(tmp_path):
    panel = make_panel(tmp_path)
    panel.operator = SimpleNamespace()  # non-None: agent path

    async def run_goal(goal, task_id=""):
        return {"status": "done", "verified": "false",
                "detail": "maybe", "state": {}}

    panel.agents.run_goal = run_goal
    # Desktop matcher must not claim this goal.
    task = PanelTask("t1", "research something obscure zzz")
    panel._add_task(task)
    _execute_task(panel, SimpleNamespace(bridge=None), task)
    deadline = time.time() + 10
    while task.status in ("queued", "running") \
            and time.time() < deadline:
        time.sleep(0.05)
    assert task.status != "done"


def test_windows_route_not_executed_when_result_failed(tmp_path):
    panel = make_panel(tmp_path)
    decision = SimpleNamespace(
        route="official", reason="",
        entry=SimpleNamespace(task="volume", toggle="system_control"),
        to_dict=lambda: {"route": "official"})
    panel.windows_operator = SimpleNamespace(
        planner=SimpleNamespace(route=lambda text: decision),
        run=lambda *a, **k: SimpleNamespace(
            ok=False, status="error",
            to_dict=lambda: {"ok": False, "status": "error"}))
    with client_for(panel) as c:
        body = c.post("/api/panel/windows/route",
                      json={"text": "volume up"}).json()
    assert body["executed"] is False


def test_queue_sync_kill_and_no_premature_complete(tmp_path):
    panel = make_panel(tmp_path)
    completed, failed = [], []
    queued = SimpleNamespace(goal="do a gui thing",
                             idempotency_key="k1")
    panel.cloud_client = SimpleNamespace(sync=lambda: {"ok": True})
    panel.cloud_queue = SimpleNamespace(
        claim_ready_gui=lambda allow_local=False: [queued],
        complete=lambda key, result: completed.append(key),
        fail=lambda key, why: failed.append(key))
    panel.operator = None  # submitted task stays queued
    with client_for(panel) as c:
        body = c.post("/api/panel/queue/sync").json()
    assert body["claimed_gui_tasks"][0]["status"] == "queued"
    assert completed == [] and failed == []
    # Kill tripped: no sync/claim at all.
    panel.kill.trip()
    synced = []
    panel.cloud_client = SimpleNamespace(
        sync=lambda: synced.append(1) or {"ok": True})
    with client_for(panel) as c:
        r = c.post("/api/panel/queue/sync")
    assert r.status_code != 200
    assert r.status_code == 409 or \
        r.json().get("sync", {}).get("status") == "killed"
    assert synced == []


# ------------------------------------------------ secret handling
def test_memory_update_refuses_secret(tmp_path):
    panel = make_panel(tmp_path)
    with client_for(panel) as c:
        ref = c.post("/api/panel/memory", json={
            "kind": "fact", "text": "likes tea"}).json()["id"]
        r = c.put(f"/api/panel/memory/fact/{ref}", json={
            "text": "password: hunter2secretvalue"})
        items = c.get("/api/panel/memory?kind=fact").json()["items"]
    assert r.status_code == 422
    assert "hunter2secretvalue" not in json.dumps(items)


def test_secret_task_progress_label_redacted(tmp_path):
    panel = make_panel(tmp_path)
    task = _submit_task(panel, SimpleNamespace(bridge=None),
                        "password: hunter2secretvalue")
    assert task.status == "denied"
    snapshot = json.dumps(panel.progress.snapshot())
    assert "hunter2secretvalue" not in snapshot


# ------------------------------------------------ rollback / persistence
def test_update_settings_rolls_back_on_save_failure(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path)
    before = dict(panel.profile.settings or {})

    def boom():
        raise OSError("disk full")

    monkeypatch.setattr(panel, "save", boom)
    with client_for(panel) as c:
        r = c.put("/api/panel/settings", json={
            "settings": {"ui.orb_always_visible": False}})
    assert r.status_code >= 400
    assert dict(panel.profile.settings or {}) == before


def test_delete_rule_rolls_back_on_save_failure(tmp_path, monkeypatch):
    panel = make_panel(tmp_path)
    from friday.profile import StandingRule
    rule = StandingRule(id="r1", toggle="browser",
                        action_pattern="open x")
    panel.profile.standing_rules = [rule]
    monkeypatch.setattr(
        panel, "save",
        lambda: (_ for _ in ()).throw(OSError("disk full")))
    with client_for(panel) as c:
        r = c.delete("/api/panel/standing-rules/r1")
    assert r.status_code >= 400
    assert panel.profile.standing_rules == [rule]


def test_overlay_settings_roll_back_on_save_failure(
        tmp_path, monkeypatch):
    panel = make_panel(tmp_path)
    before = panel.cursor.settings.to_dict()
    monkeypatch.setattr(
        panel, "save",
        lambda: (_ for _ in ()).throw(OSError("disk full")))
    with client_for(panel) as c:
        r = c.put("/api/panel/overlay/settings",
                  json={"enabled": not before["enabled"]})
    assert r.status_code == 503
    assert panel.cursor.settings.to_dict() == before


def test_voice_settings_no_restart_under_kill(tmp_path):
    panel = make_panel(tmp_path)
    starts = []
    panel.voice_loop = SimpleNamespace(
        status=lambda: {"running": True},
        stop=lambda: {"status": "stopped"},
        start=lambda: starts.append(1) or {"status": "running"})
    panel._wire_voice = lambda: None
    panel.kill.trip()
    with client_for(panel) as c:
        r = c.post("/api/panel/voice/settings",
                   json={"voice": "", "speed": 1.0, "volume": 1.0})
    assert r.status_code == 200
    assert starts == []


# ------------------------------------------------ inbox load sanitisation
def test_load_inbox_sanitises_corrupt_entries(tmp_path):
    panel = make_panel(tmp_path)
    now = time.time()
    data = {
        "approvals": [
            {"id": "good", "toggle": "browser", "action": "open x",
             "detail": "", "amount": 5, "status": "pending",
             "task_id": "", "binding": "",
             "created_at": now, "expires_at": now + 3600},
            {"id": "bad-amount", "toggle": "browser",
             "action": "pay", "detail": "", "amount": float("nan"),
             "status": "pending", "task_id": "", "binding": "",
             "created_at": now, "expires_at": float("inf")},
            {"id": "bad-status", "toggle": "browser",
             "action": "open y", "detail": "", "amount": None,
             "status": "pending-ish", "task_id": "", "binding": "",
             "created_at": now, "expires_at": now + 3600},
            {"id": "good", "toggle": "browser", "action": "dup",
             "detail": "", "amount": None, "status": "pending",
             "task_id": "", "binding": "",
             "created_at": now, "expires_at": now + 3600},
        ],
        "tasks": [
            {"id": "t1", "goal": "x", "status": "weird",
             "result": "", "toggle": "browser", "approval_id": "",
             "lane": "", "evidence": ["not", "a", "dict"],
             "created_at": float("nan")},
        ],
    }
    panel._inbox_path().write_text(json.dumps(data), encoding="utf-8")
    panel.approvals, panel.tasks = {}, {}
    panel._load_inbox()
    # All-or-nothing (prior panel10 semantics): the NaN-amount
    # / duplicate entries fail the whole load with a notice,
    # so no corrupt approval ever loads as a live decision
    # and no partial inbox masquerades as complete.
    assert panel.approvals == {}
    assert panel.tasks == {}
    assert any("empty inbox" in n
               for n in panel.degraded_notices)
    # Value-level corruption alone is sanitised, not fatal:
    data["approvals"] = [data["approvals"][0],
                         data["approvals"][2]]
    panel._inbox_path().write_text(json.dumps(data), encoding="utf-8")
    panel._load_inbox()
    assert panel.approvals["good"].status == "pending"
    assert panel.approvals["bad-status"].status == "expired"
    task = panel.tasks["t1"]
    assert isinstance(task.evidence, dict)
    assert math.isfinite(task.created_at)
    assert task.status == "error"


def test_submit_task_duplicate_id_and_unknown_toggle(tmp_path):
    panel = make_panel(tmp_path)
    panel.operator = None
    first = _submit_task(panel, SimpleNamespace(bridge=None),
                         "research alpha", task_id="dup1")
    second = _submit_task(panel, SimpleNamespace(bridge=None),
                          "research beta", task_id="dup1")
    assert second is first
    assert panel.tasks["dup1"].goal == "research alpha"
    denied = _submit_task(panel, SimpleNamespace(bridge=None),
                          "research gamma", toggle="not_a_toggle")
    assert denied.status == "denied"


def test_escalation_deadline_and_sensitivity_strict(tmp_path):
    panel = make_panel(tmp_path)
    set_setting(panel, "escalation.deadline_seconds", float("nan"))
    captured = {}

    def run(request, kill=None):
        captured["deadline"] = request.deadline_s
        return SimpleNamespace(to_dict=lambda: {"status": "ok"})

    panel.escalator.run = run
    with client_for(panel) as c:
        r = c.post("/api/panel/escalation/run", json={
            "goal": "x", "sensitivity": " Personal "})
        assert r.status_code == 422  # confirm_personal required
        r2 = c.post("/api/panel/escalation/run", json={
            "goal": "x", "sensitivity": "personal",
            "confirm_personal": True})
    assert r2.status_code == 200
    assert math.isfinite(captured["deadline"])
    assert 1 <= captured["deadline"] <= 86400


def test_export_is_booted_profile_not_active_pointer(tmp_path):
    panel = make_panel(tmp_path)
    other = Profile(user_name="Other Person")
    panel.store.create(other)
    panel.store.set_active(
        panel.store.profile_dir("Other Person").name)
    with client_for(panel) as c:
        body = c.get("/api/panel/profiles/export").json()
    assert "Test User" in body["content"]
    assert "Other Person" not in body["content"]


# ------------------------------------------------ auth / CSRF guards
def test_state_change_requires_auth_and_same_origin(tmp_path):
    panel = make_panel(tmp_path)
    app = create_jarvis_api(api_key="test-key-123", panel=panel)
    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.post("/api/panel/kill").status_code in (401, 403)
        r = c.post("/api/panel/kill",
                   headers={"X-API-Key": "test-key-123",
                            "Origin": "https://evil.example.invalid"})
        assert r.status_code == 403
        assert panel.kill.tripped is False
