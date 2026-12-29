"""Overnight crazy103 holdouts: panel/orb/avatar truth round2.

Unseen shapes probed at base 0fce888c: a panel double-click
created two identical queued tasks, two identical active
jobs, two identical queued cloud tasks and three identical
pending approvals (approving one left the others live);
approving an approval whose task was already killed
consumed it and reported "approved" though nothing could
run (and "always" would mint a standing rule); the panel
could POST the orb to "listening" while voice was off, so
the avatar claimed a live mic; the daemon/tray orb read
"idle" while paused or waiting on an approval; a long
approval action/detail was head-truncated in to_dict,
dropping the recipient/constraint at the tail from the
card the user approves; websocket ping silently ignored
extra fields while command refused them. Fakes/TestClient/
tmp only; voice off, no sends, no PC.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
H = {"X-API-Key": "testkey123"}


def _mk(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    client = TestClient(
        create_jarvis_api(panel=panel, api_key="testkey123"),
        raise_server_exceptions=False)
    return panel, client


def _pay(client, amount=500, who="alice"):
    return client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments",
        "action": f"pay {amount} to {who}",
        "detail": f"{who}@example.com", "amount": amount})


# -- task lifecycle truth (progress tracker) ---------------------

def test_cancel_queued_is_terminal_no_resurrect():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("job")
    assert tr.request_cancel(tid) is True
    assert tr.get(tid)["state"] == "killed"
    assert tr.request_resume(tid) is False
    assert tr.request_pause(tid) is False
    tr.task_done(tid, verified=True)
    card = tr.get(tid)
    assert card["state"] == "killed" and card["fraction"] != 1.0
    assert card["can_cancel"] is False
    assert card["can_resume"] is False


def test_terminal_done_refuses_cancel_pause_error():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("job")
    tr.task_started(tid)
    tr.plan_ready(tid, [{"action": "click"}])
    tr.step_done(tid, 0)
    tr.task_done(tid, verified=True)
    assert tr.request_cancel(tid) is False
    assert tr.request_pause(tid) is False
    tr.task_error(tid, error="late failure")
    card = tr.get(tid)
    assert card["state"] == "done" and card["fraction"] == 1.0
    assert card["error"] == ""


def test_pause_requested_is_not_paused_until_confirmed():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("job")
    tr.task_started(tid)
    assert tr.request_pause(tid) is True
    card = tr.get(tid)
    # Requested, not yet holding: state must not claim paused.
    assert card["state"] == "running"
    assert card["pause_requested"] is True
    assert card["can_pause"] is False and card["can_resume"] is True
    assert tr.request_resume(tid) is True
    assert tr.get(tid)["pause_requested"] is False
    assert tr.request_resume(tid) is False


def test_step_done_out_of_range_counts_nothing():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("job")
    tr.task_started(tid)
    tr.step_done(tid, 5)          # no plan yet
    tr.plan_ready(tid, [{"action": "a"}, {"action": "b"}])
    tr.step_done(tid, -1)
    tr.step_done(tid, 2)
    card = tr.get(tid)
    assert card["steps_done"] == 0 and card["steps_verified"] == 0
    assert card["fraction"] == 0.0


def test_replan_dropping_steps_total_unknown_not_fabricated():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("job")
    tr.task_started(tid)
    tr.plan_ready(tid, [{"action": "a"}, {"action": "b"}])
    tr.step_done(tid, 0)
    assert tr.get(tid)["fraction"] == 0.5
    tr.plan_ready(tid, [{"action": "c"}])   # drops declared work
    card = tr.get(tid)
    assert card["steps_total"] is None
    assert card["fraction"] is None


def test_concurrent_tasks_step_counts_exact():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tids = []
    for i in range(5):
        tid = tr.create_task(f"job{i}")
        tr.task_started(tid)
        tr.plan_ready(tid, [{"action": f"s{j}"} for j in range(10)])
        tids.append(tid)

    def done(tid):
        for j in range(10):
            tr.step_done(tid, j)
    threads = [threading.Thread(target=done, args=(t,))
               for t in tids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for tid in tids:
        card = tr.get(tid)
        assert card["steps_done"] == 10
        assert card["steps_verified"] == 10
        assert card["fraction"] < 1.0   # running, not verified done
    snap = tr.snapshot()
    assert snap["active"] == 5 and snap["total"] == 5
    assert snap["finished_total"] == 0 and snap["truncated"] is False


def test_events_cursor_ahead_is_gap_with_events_present():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("job")
    tr.task_started(tid)
    page = tr.events_since(999999)
    assert page["gap"] is True and page["events"] == []
    assert page["latest_seq"] >= 2
    page = tr.events_since(page["latest_seq"])
    assert page["gap"] is False and page["events"] == []


def test_snapshot_mixed_states_exact_counts():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    a = tr.create_task("queued one")
    b = tr.create_task("running one")
    tr.task_started(b)
    c = tr.create_task("done one")
    tr.task_done(c, verified=True)
    d = tr.create_task("error one")
    tr.task_error(d, error="boom")
    snap = tr.snapshot()
    assert snap["total"] == 4 and snap["finished_total"] == 2
    assert snap["active"] == 2
    states = {t["id"]: t["state"] for t in snap["tasks"]}
    assert states[a] == "queued" and states[b] == "running"
    assert snap["orb_state"] == "acting"


# -- panel task submit / stale ids / kill / pause ----------------

def test_duplicate_task_submit_active_dedupes(tmp_path):
    panel, client = _mk(tmp_path)
    r1 = client.post("/api/panel/tasks", headers=H,
                     json={"text": "open notepad and type hello"})
    r2 = client.post("/api/panel/tasks", headers=H,
                     json={"text": "open notepad and type hello"})
    assert r1.status_code == r2.status_code == 200
    # Double-click: one active task, not two queued copies.
    assert r1.json()["task"]["id"] == r2.json()["task"]["id"]
    body = client.get("/api/panel/tasks", headers=H).json()
    assert body["total"] == 1 and body["active_total"] == 1


def test_repeat_task_after_terminal_is_new_task(tmp_path):
    panel, client = _mk(tmp_path)
    r1 = client.post("/api/panel/tasks", headers=H,
                     json={"text": "open notepad and type hello"})
    tid = r1.json()["task"]["id"]
    panel.tasks[tid].status = "done"     # first run finished
    r2 = client.post("/api/panel/tasks", headers=H,
                     json={"text": "open notepad and type hello"})
    assert r2.json()["task"]["id"] != tid
    assert client.get("/api/panel/tasks",
                      headers=H).json()["total"] == 2


def test_stale_task_ids_404_every_verb(tmp_path):
    panel, client = _mk(tmp_path)
    for method, path in [
            ("GET", "/api/panel/tasks/nope"),
            ("GET", "/api/panel/progress/nope"),
            ("POST", "/api/panel/progress/nope/cancel"),
            ("POST", "/api/panel/progress/nope/pause"),
            ("POST", "/api/panel/progress/nope/resume"),
            ("DELETE", "/api/panel/jobs/nope"),
            ("POST", "/api/panel/notifications/nope/read")]:
        resp = client.request(method, path, headers=H)
        assert resp.status_code == 404, (method, path, resp.text)


def test_kill_blocks_submit_and_orb_health_say_killed(tmp_path):
    panel, client = _mk(tmp_path)
    assert client.post("/api/panel/kill",
                       headers=H).json()["killed"] is True
    assert client.post("/api/panel/kill",
                       headers=H).json()["killed"] is True
    assert client.post("/api/panel/tasks", headers=H,
                       json={"text": "open notepad"}
                       ).status_code == 409
    assert client.post("/api/panel/command", headers=H,
                       json={"text": "open notepad"}
                       ).status_code == 409
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "killed"
    health = client.get("/api/health", headers=H).json()
    assert health["status"] == "killed" and health["degraded"] is True
    assert client.post("/api/panel/kill/reset",
                       headers=H).json()["killed"] is False
    assert client.post("/api/panel/kill/reset",
                       headers=H).json()["killed"] is False


def test_paused_submit_queues_honestly_not_run(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    resp = client.post("/api/panel/tasks", headers=H,
                       json={"text": "open notepad"})
    assert resp.status_code == 200
    assert resp.json()["task"]["status"] == "queued"
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "paused"
    client.post("/api/panel/daemon/resume", headers=H)
    tasks = client.get("/api/panel/tasks", headers=H).json()
    # No surface on VM: still honestly queued, never "done".
    assert tasks["tasks"][0]["status"] == "queued"


def test_command_secret_refused_not_stored(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/command", headers=H, json={
        "text": "my api key is sk-proj-1234567890abcdefghijklmnop"})
    assert resp.status_code == 200
    assert "sk-proj" not in resp.text
    assert client.get("/api/panel/tasks",
                      headers=H).json()["total"] == 0


# -- approvals ----------------------------------------------------

def test_duplicate_approval_create_dedupes(tmp_path):
    panel, client = _mk(tmp_path)
    ids = {_pay(client).json()["approval"]["id"] for _ in range(3)}
    assert len(ids) == 1, ids
    body = client.get("/api/panel/approvals", headers=H).json()
    assert body["total"] == 1


def test_distinct_approvals_not_deduped(tmp_path):
    panel, client = _mk(tmp_path)
    a = _pay(client, 500, "alice").json()["approval"]["id"]
    b = _pay(client, 700, "alice").json()["approval"]["id"]
    c = _pay(client, 500, "bob").json()["approval"]["id"]
    assert len({a, b, c}) == 3
    assert client.get("/api/panel/approvals",
                      headers=H).json()["total"] == 3


def test_deny_creates_nothing_and_cannot_redecide(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "deny"})
    assert resp.status_code == 200
    assert resp.json()["approval"]["status"] == "denied"
    assert client.get("/api/panel/standing-rules",
                      headers=H).json()["rules"] == []
    assert client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"}
                       ).status_code == 404


def test_approval_for_a_cannot_decide_b(tmp_path):
    from friday.api.routes.panel import Approval, PanelTask
    from friday.mechanisms import exact_approval_binding
    panel, client = _mk(tmp_path)
    for tid, who, amt in [("taskA", "alice", 500),
                          ("taskB", "bob", 700)]:
        act, det = f"pay {amt} to {who}", f"{who}@example.com"
        panel.tasks[tid] = PanelTask(
            id=tid, goal=act, status="waiting_approval",
            approval_id=f"ap{tid[-1]}", toggle="shopping_payments")
        panel._add_approval(Approval(
            f"ap{tid[-1]}", "shopping_payments", act, det,
            float(amt), task_id=tid,
            binding=exact_approval_binding(act, float(amt), det)))
    resp = client.post("/api/panel/approvals/apA/decide",
                       headers=H, json={"decision": "deny"})
    assert resp.status_code == 200
    assert panel.tasks["taskA"].status == "denied"
    assert panel.tasks["taskB"].status == "waiting_approval"
    pending = client.get("/api/panel/approvals",
                         headers=H).json()["approvals"]
    assert [a["id"] for a in pending] == ["apB"]


def _killed_task_approval(panel):
    from friday.api.routes.panel import Approval, PanelTask
    from friday.mechanisms import exact_approval_binding
    act, det = "pay 500 to alice", "alice@example.com"
    panel.tasks["taskA"] = PanelTask(
        id="taskA", goal=act, status="killed", approval_id="apA",
        toggle="shopping_payments")
    panel._add_approval(Approval(
        "apA", "shopping_payments", act, det, 500.0,
        task_id="taskA",
        binding=exact_approval_binding(act, 500.0, det)))


def test_approve_after_task_killed_refused_not_consumed(tmp_path):
    panel, client = _mk(tmp_path)
    _killed_task_approval(panel)
    resp = client.post("/api/panel/approvals/apA/decide",
                       headers=H, json={"decision": "once"})
    # Nothing can run: refuse, never report "approved".
    assert resp.status_code == 409, resp.text
    assert panel.approvals["apA"].status == "pending"
    assert panel.tasks["taskA"].status == "killed"
    # Deny still clears it.
    resp = client.post("/api/panel/approvals/apA/decide",
                       headers=H, json={"decision": "deny"})
    assert resp.status_code == 200
    assert panel.tasks["taskA"].status == "killed"


def test_always_after_task_killed_mints_no_rule(tmp_path):
    panel, client = _mk(tmp_path)
    _killed_task_approval(panel)
    resp = client.post("/api/panel/approvals/apA/decide",
                       headers=H, json={"decision": "always"})
    assert resp.status_code == 409, resp.text
    assert client.get("/api/panel/standing-rules",
                      headers=H).json()["rules"] == []


def test_expired_approval_not_listed_not_decidable(tmp_path):
    from friday.api.routes.panel import Approval
    from friday.mechanisms import exact_approval_binding
    panel, client = _mk(tmp_path)
    act, det = "pay 9 to eve", "eve@example.com"
    panel._add_approval(Approval(
        "exp1", "shopping_payments", act, det, 9.0,
        binding=exact_approval_binding(act, 9.0, det),
        expires_at=time.time() - 10))
    resp = client.post("/api/panel/approvals/exp1/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code in (404, 410), resp.text
    assert client.get("/api/panel/approvals",
                      headers=H).json()["total"] == 0
    assert client.get("/api/panel/standing-rules",
                      headers=H).json()["rules"] == []


def test_cap_only_for_always_and_refusal_keeps_pending(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    for decision in ("once", "deny"):
        resp = client.post(f"/api/panel/approvals/{aid}/decide",
                           headers=H,
                           json={"decision": decision, "cap": 100})
        assert resp.status_code == 422, resp.text
    assert client.get("/api/panel/approvals",
                      headers=H).json()["total"] == 1


def test_always_cap_below_amount_rule_cap_exact(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client, 500).json()["approval"]["id"]
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H,
                       json={"decision": "always", "cap": 100})
    assert resp.status_code == 200
    rules = client.get("/api/panel/standing-rules",
                       headers=H).json()["rules"]
    assert len(rules) == 1 and rules[0]["cap"] == 100.0


def test_payment_floor_at_free_level_still_asks(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/toggles/shopping_payments",
                headers=H, json={"level": 3})
    resp = _pay(client)
    assert resp.json()["decision"]["allowed"] is False
    assert resp.json()["decision"]["needs_approval"] is True
    assert resp.json()["approval"]["status"] == "pending"


def test_approval_card_never_truncates_away_tail():
    from friday.api.routes.panel import Approval
    detail = "x" * 5000 + " TO: alice@example.com LIMIT 500 ONLY"
    card = Approval("long1", "messaging", "send message", detail,
                    500.0, binding="b").to_dict()
    assert "alice@example.com" in card["detail"], card["detail"][-200:]
    assert "LIMIT 500 ONLY" in card["detail"]
    action = "y" * 3000 + " pay alice@example.com"
    card = Approval("long2", "messaging", action, "", None,
                    binding="b").to_dict()
    assert "alice@example.com" in card["action"]


def test_approval_secret_detail_redacted_in_list(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments", "action": "pay 5 to alice",
        "detail": "key sk-proj-1234567890abcdefghijklmnop",
        "amount": 5})
    assert "sk-proj" not in resp.text
    listed = client.get("/api/panel/approvals", headers=H)
    assert "sk-proj" not in listed.text


def test_binding_mutation_refused_not_consumed(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client, 500).json()["approval"]["id"]
    panel.approvals[aid].amount = 99999.0   # mutate after creation
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 409, resp.text
    assert panel.approvals[aid].status == "pending"


def test_approval_invalid_amounts_refused(tmp_path):
    panel, client = _mk(tmp_path)
    for amount in (-5, 0, "500", True):
        resp = client.post("/api/panel/approvals", headers=H, json={
            "toggle": "shopping_payments", "action": "pay",
            "amount": amount})
        assert resp.status_code == 422, (amount, resp.text)
    assert client.get("/api/panel/approvals",
                      headers=H).json()["total"] == 0


# -- orb / avatar --------------------------------------------------

def test_orb_cannot_claim_listening_while_voice_off(tmp_path):
    panel, client = _mk(tmp_path)
    assert panel.voice.enabled is False
    resp = client.post("/api/panel/orb", headers=H,
                       json={"state": "listening"})
    assert resp.status_code in (409, 422), resp.text
    orb = client.get("/api/panel/orb", headers=H).json()
    assert orb["state"] != "listening"
    assert orb["voice"]["enabled"] is False


def test_orb_post_unknown_states_refused(tmp_path):
    panel, client = _mk(tmp_path)
    for state in ("banana", "paused", "killed", "unknown", ""):
        resp = client.post("/api/panel/orb", headers=H,
                           json={"state": state})
        assert resp.status_code == 422, (state, resp.text)


def _orb_panel(snap, raw="idle", paused=False, killed=False,
               bg=None):
    from friday.api.routes.panel import _orb_aggregate
    panel = NS(kill=NS(tripped=killed), paused=paused,
               orb_state=NS(value=raw),
               progress=NS(snapshot=lambda: snap),
               background=None if bg is None
               else NS(status=lambda: bg))
    return _orb_aggregate(panel)


def test_orb_aggregate_priority_matrix():
    assert _orb_panel({"orb_state": "acting"},
                      raw="waiting") == "waiting"
    assert _orb_panel({"orb_state": "waiting"},
                      raw="acting") == "waiting"
    assert _orb_panel({"orb_state": "waiting"},
                      killed=True) == "killed"
    assert _orb_panel({"orb_state": "idle"},
                      paused=True) == "paused"
    assert _orb_panel({"orb_state": "idle"},
                      bg={"busy": True}) == "background_busy"
    assert _orb_panel({"orb_state": "idle"},
                      raw="error") == "error"
    assert _orb_panel({"orb_state": "paused"}) == "paused"
    assert _orb_panel({"orb_state": "idle"},
                      raw="banana") == "unknown"


def test_daemon_orb_paused_and_waiting_not_idle(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    daemon = client.get("/api/panel/daemon",
                        headers=H).json()["daemon"]
    assert daemon["state"] == "paused"
    assert daemon["orb"] == "paused", daemon["orb"]
    client.post("/api/panel/daemon/resume", headers=H)
    _pay(client)
    daemon = client.get("/api/panel/daemon",
                        headers=H).json()["daemon"]
    assert daemon["pending_approvals"] == 1
    assert daemon["orb"] == "waiting", daemon["orb"]


def test_voice_toggle_on_nonprod_orb_not_listening(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/toggles/voice_listening",
                headers=H, json={"enabled": True})
    orb = client.get("/api/panel/orb", headers=H).json()
    assert orb["voice"]["enabled"] is True
    assert orb["state"] != "listening"
    assert client.post("/api/panel/voice/start", headers=H,
                       json={}).status_code == 409


def test_overlay_reduced_motion_roundtrip_invalid_refused(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/overlay/settings", headers=H,
                      json={"reduced_motion": True})
    assert resp.status_code == 200
    assert resp.json()["settings"]["reduced_motion"] is True
    overlay = client.get("/api/panel/overlay", headers=H).json()
    assert overlay["cursor"]["settings"]["reduced_motion"] is True
    for body in ({"reduced_motion": "yes"}, {"fps": 0},
                 {"fps": 9999}, {"fps": 60.5},
                 {"idle_hide_s": -1}, {"unknown": 1}):
        resp = client.put("/api/panel/overlay/settings",
                          headers=H, json=body)
        assert resp.status_code == 422, (body, resp.text)
    overlay = client.get("/api/panel/overlay", headers=H).json()
    assert overlay["cursor"]["settings"]["fps"] == 60


# -- settings / toggles -------------------------------------------

def test_all_nine_toggles_off_gate_denies_and_roundtrip(tmp_path):
    from friday.profile.model import TOGGLES
    assert len(TOGGLES) == 9
    panel, client = _mk(tmp_path)
    for toggle in TOGGLES:
        resp = client.post(f"/api/panel/toggles/{toggle}",
                           headers=H, json={"enabled": False})
        assert resp.status_code == 200, (toggle, resp.text)
        decision = panel.gate.check(toggle, "do the thing")
        assert decision.allowed is False
        assert decision.needs_approval is False
        resp = client.post(f"/api/panel/toggles/{toggle}",
                           headers=H, json={"level": 2})
        assert resp.status_code == 200
        prof = client.get("/api/panel/profile", headers=H).json()
        level = [t["level"] for t in prof["toggles"]
                 if t["key"] == toggle][0]
        assert level == 2, toggle


def test_toggle_invalid_shapes_refused(tmp_path):
    panel, client = _mk(tmp_path)
    for body in ({"enabled": "yes"}, {"enabled": 1},
                 {"level": True}, {"level": 4}, {"level": -1},
                 {"level": 1.5}, {"enabled": True, "level": 2},
                 {}, {"enabled": True, "extra": 1}):
        resp = client.post("/api/panel/toggles/browser",
                           headers=H, json=body)
        assert resp.status_code == 422, (body, resp.text)
    assert client.post("/api/panel/toggles/nope", headers=H,
                       json={"enabled": True}).status_code == 404
    assert client.post("/api/panel/toggles/Browser", headers=H,
                       json={"enabled": True}).status_code == 404


def test_preset_floors_voice_off_payments_ask(tmp_path):
    panel, client = _mk(tmp_path)
    assert client.post("/api/panel/preset", headers=H,
                       json={"preset": "banana"}).status_code == 422
    resp = client.post("/api/panel/preset", headers=H,
                       json={"preset": "limitless"})
    assert resp.status_code == 200
    levels = {t["key"]: t["level"] for t in resp.json()["toggles"]}
    assert levels["voice_listening"] == 0
    assert levels["shopping_payments"] == 1


def test_settings_invalid_per_type_refused_unchanged(tmp_path):
    panel, client = _mk(tmp_path)
    before = {s["key"]: s["value"] for s in
              client.get("/api/panel/settings",
                         headers=H).json()["settings"]}
    for key, bad in [("apps.browser", 123),
                     ("ui.orb_always_visible", "yes"),
                     ("brain.personal_daily_quota", 999999999),
                     ("brain.personal_daily_quota", True),
                     ("browser.chrome_profile_mode", "banana"),
                     ("voice.speed", 99.0),
                     ("voice.speed", "fast"),
                     ("unknown.key", 1)]:
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {key: bad}})
        assert resp.status_code == 422, (key, bad, resp.text)
    after = {s["key"]: s["value"] for s in
             client.get("/api/panel/settings",
                        headers=H).json()["settings"]}
    assert after == before


def test_settings_mixed_valid_unknown_atomic(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/settings", headers=H, json={
        "settings": {"apps.browser": "brave", "unknown.key": 1}})
    assert resp.status_code == 422
    values = {s["key"]: s["value"] for s in
              client.get("/api/panel/settings",
                         headers=H).json()["settings"]}
    assert values["apps.browser"] == ""   # valid half not applied


def test_concurrent_settings_edits_all_persist(tmp_path):
    panel, client = _mk(tmp_path)
    edits = [("apps.browser", "brave"),
             ("apps.file_manager", "rusty"),
             ("brain.personal_daily_quota", 321),
             ("voice.speed", 1.25),
             ("ui.orb_always_visible", False)]
    errors = []

    def put(key, value):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {key: value}})
        if resp.status_code != 200:
            errors.append((key, resp.status_code))
    threads = [threading.Thread(target=put, args=e) for e in edits]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    values = {s["key"]: s["value"] for s in
              client.get("/api/panel/settings",
                         headers=H).json()["settings"]}
    for key, value in edits:
        assert values[key] == value, key


def test_secret_shaped_setting_never_echoed_or_exported(tmp_path):
    panel, client = _mk(tmp_path)
    secret = "sk-pro" + "j-1234567890abcdefghijklmnopqrstuv"
    resp = client.put("/api/panel/settings", headers=H,
                      json={"settings": {"apps.browser": secret}})
    assert secret not in resp.text
    assert secret not in client.get(
        "/api/panel/settings", headers=H).text
    assert secret not in client.get(
        "/api/panel/profiles/export", headers=H).text


def test_profile_invalid_shapes_refused(tmp_path):
    panel, client = _mk(tmp_path)
    for body in ({"user_name": ""}, {"user_name": "   "},
                 {"user_name": "x" * 121},
                 {"language": "xx-invalid!"},
                 {"assistant_name": ""}, {"unknown": 1},
                 {"user_name": 123}):
        resp = client.put("/api/panel/profile", headers=H, json=body)
        assert resp.status_code == 422, (body, resp.text)
    assert client.get("/api/panel/profile",
                      headers=H).json()["user_name"] == "T"


# -- memory / profile routes ---------------------------------------

def test_memory_delete_scoped_by_kind(tmp_path):
    panel, client = _mk(tmp_path)
    mid = client.post("/api/panel/memory", headers=H, json={
        "kind": "fact", "text": "likes tea"}).json()["id"]
    assert client.delete(f"/api/panel/memory/preference/{mid}",
                         headers=H).status_code == 404
    items = client.get("/api/panel/memory", headers=H).json()
    assert items["total"] == 1          # wrong-kind delete scoped
    assert client.delete(f"/api/panel/memory/fact/{mid}",
                         headers=H).status_code == 200
    assert client.delete(f"/api/panel/memory/fact/{mid}",
                         headers=H).status_code == 404
    assert client.delete("/api/panel/memory/banana/x",
                         headers=H).status_code == 422


def test_memory_import_consent_gate(tmp_path):
    panel, client = _mk(tmp_path)
    base = {"content_text": "I like tea.", "filename": "chat.txt"}
    for body in (dict(base), dict(base, consent=False)):
        resp = client.post("/api/panel/memory-import/import",
                           headers=H, json=body)
        assert resp.json()["status"] == "needs_consent"
        assert resp.json()["imported"] == 0
    resp = client.post("/api/panel/memory-import/import",
                       headers=H, json=dict(base, consent="yes"))
    assert resp.status_code == 422
    assert client.get("/api/panel/memory",
                      headers=H).json()["total"] == 0


def test_backup_restore_garbage_refused_honestly(tmp_path):
    import base64
    panel, client = _mk(tmp_path)
    backup = client.get("/api/panel/profiles/backup", headers=H)
    assert backup.status_code == 200
    assert backup.json()["content_base64"]
    garbage = base64.b64encode(b"not a backup").decode()
    resp = client.post("/api/panel/profiles/restore", headers=H,
                       json={"content_base64": garbage})
    assert resp.status_code in (409, 422), resp.text
    assert client.get("/api/panel/profile",
                      headers=H).json()["user_name"] == "T"


def test_profile_switch_stale_refused(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/profiles/switch", headers=H,
                       json={"name": "no-such-profile"})
    assert resp.status_code in (404, 422), resp.text
    assert client.get("/api/panel/profile",
                      headers=H).json()["user_name"] == "T"


# -- health / status ------------------------------------------------

def test_health_shapes_and_no_key_leak(tmp_path):
    panel, client = _mk(tmp_path)
    health = client.get("/api/health", headers=H).json()
    assert health["status"] == "ok" and health["degraded"] is False
    assert health["version"]
    client.post("/api/panel/daemon/pause", headers=H)
    health = client.get("/api/health", headers=H).json()
    assert health["status"] == "paused"
    client.post("/api/panel/daemon/resume", headers=H)
    for path in ("/api/panel/settings", "/api/panel/profile",
                 "/api/panel/orb", "/api/status", "/api/health",
                 "/api/panel/wiring", "/api/panel/capabilities",
                 "/api/panel/daemon", "/api/panel/doctor"):
        resp = client.get(path, headers=H)
        assert resp.status_code == 200, path
        assert "testkey123" not in resp.text, path


def test_doctor_names_degraded_components(tmp_path):
    panel, client = _mk(tmp_path)
    doctor = client.get("/api/panel/doctor",
                        headers=H).json()["doctor"]
    checks = {c["name"]: c["status"] for c in doctor["checks"]}
    # No model key / Chrome / voice models on VM: named warns,
    # never a blanket ok.
    assert doctor["status"] != "ok"
    assert checks["providers"] == "warn"
    assert checks["voice_models"] == "warn"
    assert checks["bind"] == "ok" and checks["auth"] == "ok"


def test_daemon_unknown_action_and_auth(tmp_path):
    panel, client = _mk(tmp_path)
    assert client.post("/api/panel/daemon/banana",
                       headers=H).status_code == 404
    assert client.get("/api/panel/settings").status_code == 401
    assert client.get("/api/panel/settings", headers={
        "X-API-Key": "wrong"}).status_code == 401
    assert client.get(
        "/api/panel/settings?token=testkey123").status_code == 401


# -- websocket / SSE / etag -----------------------------------------

def test_ws_malformed_frames_refused_socket_stays_usable(tmp_path):
    panel, client = _mk(tmp_path)
    with client.websocket_connect("/api/ws", headers=H) as ws:
        ws.send_text("not json")
        assert "error" in ws.receive_text()
        ws.send_bytes(b"\x00\x01")
        assert "error" in ws.receive_text()
        ws.send_text('{"type":"command","text":"hi","text":"bye"}')
        assert "error" in ws.receive_text()
        ws.send_text('{"type":"unknown_secret_type_xyz"}')
        frame = ws.receive_text()
        assert "error" in frame
        assert "unknown_secret_type_xyz" not in frame
        ws.send_text('{"type":"command","text":"hi","speak":"yes"}')
        assert "error" in ws.receive_text()
        ws.send_text('{"type":"ping"}')
        assert "pong" in ws.receive_text()


def test_ws_ping_extra_field_refused(tmp_path):
    panel, client = _mk(tmp_path)
    with client.websocket_connect("/api/ws", headers=H) as ws:
        ws.send_text('{"type":"ping","extra":1}')
        frame = ws.receive_text()
        assert "error" in frame, frame
        ws.send_text('{"type":"ping"}')
        assert "pong" in ws.receive_text()


def test_ws_no_auth_refused(tmp_path):
    panel, client = _mk(tmp_path)
    try:
        with client.websocket_connect("/api/ws") as ws:
            ws.receive_text()
        raise AssertionError("unauthenticated ws connected")
    except Exception:
        pass


def test_sse_cursor_ahead_gap_snapshot(tmp_path):
    panel, client = _mk(tmp_path)
    with client.stream(
            "GET",
            "/api/panel/progress/stream?since=999999"
            "&max_seconds=0.2", headers=H) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        lines = [line for line in resp.iter_lines() if line]
    snapshots = [line for line in lines
                 if line.startswith("event: snapshot")]
    # Initial snapshot + gap resnapshot for the stale cursor.
    assert len(snapshots) >= 2, lines


def test_progress_etag_conditional(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.get("/api/panel/progress", headers=H)
    etag = resp.headers.get("etag")
    assert etag
    assert client.get("/api/panel/progress", headers={
        **H, "If-None-Match": etag}).status_code == 304
    assert client.get("/api/panel/progress", headers={
        **H, "If-None-Match": '"bogus"'}).status_code == 200
    page = client.get("/api/panel/progress/events?since=999999",
                      headers=H).json()
    assert page["gap"] is True


# -- queue / jobs -----------------------------------------------------

def test_queue_duplicate_without_key_dedupes(tmp_path):
    panel, client = _mk(tmp_path)
    r1 = client.post("/api/panel/queue", headers=H,
                     json={"goal": "later thing"})
    r2 = client.post("/api/panel/queue", headers=H,
                     json={"goal": "later thing"})
    t1, t2 = r1.json()["task"], r2.json()["task"]
    assert t1["idempotency_key"] == t2["idempotency_key"]
    assert t2["duplicate"] is True
    queue = client.get("/api/panel/queue", headers=H).json()
    assert queue["queue"]["counts"] == {"queued_local": 1}


def test_queue_explicit_key_dedupe_and_conflict(tmp_path):
    panel, client = _mk(tmp_path)
    body = {"goal": "later", "idempotency_key": "k1"}
    assert client.post("/api/panel/queue", headers=H,
                       json=body).json()["task"]["duplicate"] is False
    assert client.post("/api/panel/queue", headers=H,
                       json=body).json()["task"]["duplicate"] is True
    resp = client.post("/api/panel/queue", headers=H, json={
        "goal": "different", "idempotency_key": "k1"})
    assert resp.status_code == 409


def test_job_duplicate_active_identical_dedupes(tmp_path):
    panel, client = _mk(tmp_path)
    body = {"goal": "remind me", "kind": "once",
            "run_at": time.time() + 3600}
    r1 = client.post("/api/panel/jobs", headers=H, json=body)
    r2 = client.post("/api/panel/jobs", headers=H, json=body)
    assert r1.status_code == r2.status_code == 200
    assert r1.json()["job"]["id"] == r2.json()["job"]["id"]
    assert client.get("/api/panel/jobs",
                      headers=H).json()["total"] == 1


def test_job_invalid_shapes_refused(tmp_path):
    panel, client = _mk(tmp_path)
    for body in ({"goal": "x", "kind": "banana"},
                 {"goal": "x", "toggle": "banana"},
                 {"goal": "x", "kind": "once"}):
        resp = client.post("/api/panel/jobs", headers=H, json=body)
        assert resp.status_code == 422, (body, resp.text)
    assert client.get("/api/panel/jobs",
                      headers=H).json()["total"] == 0


# -- live lookup neighbour pin (one integration) ----------------------

def test_live_question_no_surface_honest_needs_check(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/conversation", headers=H, json={
        "text": "what is the weather in Thane today?"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "needs_live_check", body
    # No fabricated figure without a source.
    assert "°" not in body["answer"]


# -- frontend static contract -----------------------------------------

def test_frontend_approval_card_untruncated_fields():
    card = HTML.split('class="approval"', 1)[1][:900]
    for field in ("a.action", "a.detail", "a.amount",
                  "a.binding", "a.expires_at"):
        assert field in card, field
    assert "a.action.slice" not in HTML
    assert "a.detail.slice" not in HTML


def test_frontend_orb_states_all_rendered():
    for state in ("killed", "paused", "waiting", "unknown",
                  "background_busy"):
        assert state in HTML, state
