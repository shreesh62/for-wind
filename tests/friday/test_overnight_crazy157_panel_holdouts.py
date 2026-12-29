"""Overnight crazy157 holdouts: panel round4.

Unseen shapes probed at base 7e858e08 (~217 probe checks):
concurrent identical task submits each passed the duplicate
check before any inserted, queueing N copies that would all
execute; daemon resume under a tripped kill cleared the
pause, so a later reset-kill silently resumed paused work;
per-task progress resume flipped a card to running under
global pause; the settings "<redacted>" placeholder pasted
back with whitespace/case or in "[redacted]" spelling
clobbered a stored secret; an approval expiring at/before
its creation was not expired, and approval dedupe returned
an over-long-lifetime card that listing expires and decide
refuses, losing the fresh request; a line-wrapped base64
backup archive was refused; panel sign-in/sign-out clicks
never sent approved=true, so an ASK toggle wedged on
needs_approval with no inbox entry; the download bar showed
a static 38% for unknown percent and the task bar rendered
corrupt float step counts ("1/2.5 steps"). Fakes only.
"""
from __future__ import annotations

import base64
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
H = {"X-API-Key": "testkey123"}
SECRET = "sk-pro" + "j-1234567890abcdefghijklmnopqrstuv"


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


def _pay(client, amount=500):
    return client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments",
        "action": "pay 500 to alice",
        "detail": "alice@example.com", "amount": amount})


# -- double-submit: task / approval / queue / job ----------------

def test_task_sequential_double_same_id(tmp_path):
    panel, client = _mk(tmp_path)
    r1 = client.post("/api/panel/tasks", headers=H,
                     json={"text": "open notepad157"})
    r2 = client.post("/api/panel/tasks", headers=H,
                     json={"text": "  open notepad157  "})
    assert r1.json()["task"]["id"] == r2.json()["task"]["id"]
    assert client.get("/api/panel/tasks",
                      headers=H).json()["total"] == 1


def test_task_concurrent_double_one_task(tmp_path):
    panel, client = _mk(tmp_path)
    ids = []

    def post():
        ids.append(client.post(
            "/api/panel/tasks", headers=H,
            json={"text": "concurrent goal157"}
        ).json()["task"]["id"])
    threads = [threading.Thread(target=post) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(ids)) == 1, ids
    assert client.get("/api/panel/tasks",
                      headers=H).json()["total"] == 1


def test_approval_double_and_concurrent_one(tmp_path):
    panel, client = _mk(tmp_path)
    a1 = _pay(client).json()["approval"]["id"]
    assert _pay(client).json()["approval"]["id"] == a1
    assert _pay(client, 500.0).json()["approval"]["id"] == a1
    ids = []

    def post():
        ids.append(_pay(client).json()["approval"]["id"])
    threads = [threading.Thread(target=post) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert set(ids) == {a1}
    assert client.get("/api/panel/approvals",
                      headers=H).json()["total"] == 1


def test_always_concurrent_one_rule(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    codes = []

    def decide():
        codes.append(client.post(
            f"/api/panel/approvals/{aid}/decide", headers=H,
            json={"decision": "always"}).status_code)
    threads = [threading.Thread(target=decide) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200, 404, 404, 404]
    assert len(client.get("/api/panel/standing-rules",
                          headers=H).json()["rules"]) == 1


def test_queue_double_submit_dedupes(tmp_path):
    panel, client = _mk(tmp_path)
    q1 = client.post("/api/panel/queue", headers=H,
                     json={"goal": "research x157"})
    q2 = client.post("/api/panel/queue", headers=H,
                     json={"goal": "  research x157 "})
    assert q2.json()["task"]["duplicate"] is True
    assert q1.json()["task"]["idempotency_key"] == \
        q2.json()["task"]["idempotency_key"]
    p1 = client.post("/api/panel/queue", headers=H, json={
        "goal": "payload157", "payload": {"b": 1, "a": 2}})
    p2 = client.post("/api/panel/queue", headers=H, json={
        "goal": "payload157", "payload": {"a": 2, "b": 1}})
    assert p1.json()["task"]["idempotency_key"] == \
        p2.json()["task"]["idempotency_key"]


@pytest.mark.parametrize("body", [
    {"goal": "x", "extra": 1},
    {"goal": "   "},
    {"goal": "x", "ttl_seconds": "60"},
    {"goal": "x", "idempotency_key": "  "},
    {"goal": "x", "kind": "GUI"},
])
def test_queue_malformed_refused(tmp_path, body):
    panel, client = _mk(tmp_path)
    assert client.post("/api/panel/queue", headers=H,
                       json=body).status_code == 422


def test_job_double_click_dedupes(tmp_path):
    panel, client = _mk(tmp_path)
    job = {"goal": "remind157", "kind": "once",
           "run_at": time.time() + 3600}
    j1 = client.post("/api/panel/jobs", headers=H, json=job)
    j2 = client.post("/api/panel/jobs", headers=H, json=job)
    assert j1.json()["job"]["id"] == j2.json()["job"]["id"]


# -- orb truth, voice off ----------------------------------------

def _agg(raw="idle", snap="idle", paused=False,
         voice="absent", bg=None, kill=False):
    from friday.api.routes.panel import _orb_aggregate
    panel = NS(kill=NS(tripped=kill), paused=paused,
               orb_state=NS(value=raw),
               progress=NS(snapshot=lambda: {"orb_state": snap}),
               background=None if bg is None
               else NS(status=lambda: bg))
    if voice != "absent":
        panel.voice = NS(enabled=voice)
    return _orb_aggregate(panel)


@pytest.mark.parametrize("raw", [
    "thinking", "acting", "error", "offline", "background_busy"])
def test_orb_raw_under_pause_is_paused(raw):
    assert _agg(raw=raw, paused=True) == "paused"


def test_orb_voice_off_variants():
    assert _agg(raw="listening", voice=False,
                bg={"busy": True}) == "background_busy"
    assert _agg(raw="listening", voice=True,
                paused=True) == "paused"
    assert _agg(raw="listening", snap="paused",
                voice=True) == "paused"
    assert _agg(raw="waiting", snap="waiting",
                kill=True) == "killed"
    assert _agg(raw="error", snap="thinking") == "error"


@pytest.mark.parametrize("state", [
    "LISTENING", " listening", "listening ", "unknown",
    "killed", ""])
def test_orb_post_bad_state_refused(tmp_path, state):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/orb", headers=H,
                       json={"state": state})
    assert resp.status_code in (409, 422), resp.text
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] != "listening"


def test_orb_post_extra_and_int_refused(tmp_path):
    panel, client = _mk(tmp_path)
    assert client.post("/api/panel/orb", headers=H, json={
        "state": "idle", "extra": 1}).status_code == 422
    assert client.post("/api/panel/orb", headers=H, json={
        "state": 123}).status_code == 422


# -- daemon status, pause/kill/resume races ----------------------

@pytest.mark.parametrize("action", [
    "PAUSE", "pause ", "stop", "start", "kill-reset", "reset"])
def test_daemon_unknown_action_404(tmp_path, action):
    panel, client = _mk(tmp_path)
    assert client.post(f"/api/panel/daemon/{action}",
                       headers=H).status_code == 404


def test_daemon_pause_double_idempotent(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    resp = client.post("/api/panel/daemon/pause", headers=H)
    assert resp.json()["daemon"]["paused"] is True


def test_daemon_resume_while_killed_keeps_pause(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    client.post("/api/panel/daemon/kill", headers=H)
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "killed"
    client.post("/api/panel/daemon/resume", headers=H)
    daemon = client.get("/api/panel/daemon",
                        headers=H).json()["daemon"]
    # Resume is not a kill reset and must not clear the pause.
    assert daemon["killed"] is True
    assert daemon["paused"] is True, daemon
    assert client.post("/api/panel/tasks", headers=H, json={
        "text": "after resume killed157"}).status_code == 409
    client.post("/api/panel/daemon/reset-kill", headers=H)
    # The pre-kill pause still stands after reset-kill.
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "paused"
    assert client.get("/api/panel/daemon", headers=H
                      ).json()["orb"]["orb"] == "paused"
    client.post("/api/panel/daemon/resume", headers=H)
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "idle"


def test_panel_kill_daemon_resume_still_killed(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/kill", headers=H)
    client.post("/api/panel/daemon/resume", headers=H)
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "killed"
    client.post("/api/panel/kill/reset", headers=H)
    client.post("/api/panel/kill/reset", headers=H)
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "idle"


def test_approve_after_kill_409_deny_clears(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    client.post("/api/panel/kill", headers=H)
    assert client.post(
        f"/api/panel/approvals/{aid}/decide", headers=H,
        json={"decision": "once"}).status_code == 409
    assert client.post(
        f"/api/panel/approvals/{aid}/decide", headers=H,
        json={"decision": "deny"}).status_code == 200


def test_daemon_corrupt_pause_unknown_degraded(tmp_path):
    panel, client = _mk(tmp_path)
    panel.paused = "false"
    body = client.get("/api/panel/daemon", headers=H).json()
    assert body["daemon"]["health"] == "degraded"
    assert body["orb"]["orb"] == "unknown"


# -- settings secret placeholder ---------------------------------

@pytest.mark.parametrize("value", [
    "<redacted>", " <redacted> ", "<REDACTED>", "[redacted]"])
def test_settings_placeholder_spellings_keep_secret(
        tmp_path, value):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    resp = client.put("/api/panel/settings", headers=H,
                      json={"settings": {"apps.browser": value}})
    assert resp.status_code == 200, resp.text
    assert panel.profile.settings["apps.browser"] == SECRET
    assert resp.json()["changed"] == []
    assert SECRET not in resp.text


def test_settings_placeholder_non_secret_rejected(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": "brave"}})
    resp = client.put("/api/panel/settings", headers=H, json={
        "settings": {"apps.browser": " <redacted> "}})
    assert resp.status_code == 422
    assert panel.profile.settings["apps.browser"] == "brave"


def test_settings_clear_secret_with_empty(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    resp = client.put("/api/panel/settings", headers=H,
                      json={"settings": {"apps.browser": ""}})
    assert resp.status_code == 200
    assert panel.profile.settings["apps.browser"] == ""
    assert "apps.browser" in resp.json()["changed"]


def test_settings_duplicate_top_key_refused(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.put(
        "/api/panel/settings",
        headers={**H, "Content-Type": "application/json"},
        content='{"settings":{"apps.browser":"brave"},'
                '"settings":{"apps.browser":"chrome"}}')
    assert resp.status_code == 422


# -- backup / restore UI routes ----------------------------------

def _backup(client):
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    resp = client.get("/api/panel/profiles/backup", headers=H)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_backup_restore_collision_and_rename(tmp_path):
    panel, client = _mk(tmp_path)
    backup = _backup(client)
    assert SECRET not in json.dumps(backup)
    resp = client.post("/api/panel/profiles/restore", headers=H,
                       json={"content_base64":
                             backup["content_base64"],
                             "on_collision": "refuse"})
    assert resp.status_code == 409, resp.text
    resp = client.post("/api/panel/profiles/restore", headers=H,
                       json={"content_base64":
                             backup["content_base64"],
                             "on_collision": "rename"})
    assert resp.status_code == 200, resp.text


def test_restore_wrapped_base64_accepted(tmp_path):
    panel, client = _mk(tmp_path)
    backup = _backup(client)
    b64 = backup["content_base64"]
    wrapped = "\n".join(
        b64[i:i + 64] for i in range(0, len(b64), 64))
    resp = client.post("/api/panel/profiles/restore", headers=H,
                       json={"content_base64": wrapped,
                             "on_collision": "rename"})
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("body", [
    {"content_base64": "!!!notb64"},
    {"content_base64": base64.b64encode(b"not zip").decode()},
    {"content_base64": "", },
    {"content_base64": 123},
])
def test_restore_malformed_refused(tmp_path, body):
    panel, client = _mk(tmp_path)
    assert client.post("/api/panel/profiles/restore",
                       headers=H, json=body).status_code == 422


def test_restore_collision_variants_refused(tmp_path):
    panel, client = _mk(tmp_path)
    backup = _backup(client)
    for collision in ("RENAME", "overwrite", "rename "):
        resp = client.post(
            "/api/panel/profiles/restore", headers=H, json={
                "content_base64": backup["content_base64"],
                "on_collision": collision})
        assert resp.status_code == 422, (collision, resp.text)
    resp = client.post("/api/panel/profiles/restore", headers=H,
                       json={"content_base64":
                             backup["content_base64"],
                             "extra": 1})
    assert resp.status_code == 422


def test_frontend_backup_restore_single_flight():
    assert '$("profileBackup").onclick = once' in HTML
    assert '$("profileRestore").onclick = once' in HTML
    assert 'value="refuse"' in HTML
    assert 'value="rename"' in HTML


# -- selector clarify / frontend status truth --------------------

def test_frontend_clarify_statuses_waiting():
    seg = HTML.split("const status = typeof r.status", 1)[1]
    seg = seg[:4000]
    for status in ('"clarify"', '"clarify_unknown"', '"confirm"',
                   '"needs_approval"'):
        assert status in seg
    assert "sent no question" in seg
    assert "Outcome unknown" in seg
    assert seg.index("Outcome unknown") > seg.index('"queued"')


# -- memory import consent ---------------------------------------

@pytest.mark.parametrize("body", [
    {"content_text": "[]", "filename": "export.json"},
    {"content_text": "[]", "filename": "export.json",
     "consent": False},
    {"content_text": "[]", "filename": "export.json",
     "consent": "yes"},
    {"content_text": "[]", "filename": "export.json",
     "consent": 1},
])
def test_memory_import_without_consent_no_write(tmp_path, body):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/memory-import/import",
                       headers=H, json=body)
    assert resp.status_code in (200, 422)
    if resp.status_code == 200:
        assert resp.json().get("imported", 0) == 0
    assert client.get("/api/panel/memory-import/candidates",
                      headers=H).json()["candidates"] == []


def test_memory_import_disabled_and_extra(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H, json={
        "settings": {"memory.import_enabled": False}})
    resp = client.post("/api/panel/memory-import/import",
                       headers=H, json={
                           "content_text": "[]",
                           "filename": "export.json",
                           "consent": True})
    assert resp.json().get("status") == "import_disabled"
    resp = client.post("/api/panel/memory-import/import",
                       headers=H, json={
                           "content_text": "[]",
                           "filename": "export.json",
                           "consent": True, "extra": 1})
    assert resp.status_code == 422


@pytest.mark.parametrize("decision", ["APPROVE", "approve ",
                                      "", "yes"])
def test_candidate_review_malformed(tmp_path, decision):
    panel, client = _mk(tmp_path)
    resp = client.post(
        "/api/panel/memory-import/candidates/nope/review",
        headers=H, json={"decision": decision})
    assert resp.status_code == 422


def test_frontend_import_confirm_and_consent():
    seg = HTML.split('$("importRun").onclick', 1)[1][:600]
    assert "confirm(" in seg
    assert "consent: true" in seg


# -- credential sign-out -----------------------------------------

def test_signout_no_surface_and_secret_no_echo(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/signout", headers=H, json={
        "service": "gmail", "username": "a@example.com"})
    assert resp.json().get("status") == "needs_surface"
    resp = client.post("/api/panel/signout", headers=H, json={
        "service": "gmail with password hunter2hunter2"})
    assert "hunter2hunter2" not in resp.text
    assert resp.json().get("status") in (
        "refused", "needs_surface")


def test_signout_malformed_and_killed(tmp_path):
    panel, client = _mk(tmp_path)
    assert client.post("/api/panel/signout", headers=H, json={
        "service": "gmail",
        "approved": "yes"}).status_code == 422
    assert client.post("/api/panel/signout", headers=H, json={
        "service": "gmail", "extra": 1}).status_code == 422
    client.post("/api/panel/kill", headers=H)
    assert client.post("/api/panel/signout", headers=H, json={
        "service": "gmail"}).status_code == 409


def test_frontend_signin_signout_send_approval():
    signin = HTML.split('querySelectorAll("[data-signin]")',
                        1)[1][:700]
    signout = HTML.split('querySelectorAll("[data-signout]")',
                         1)[1][:700]
    assert "approved: true" in signin, signin
    assert "confirm(" in signout
    assert "approved: true" in signout, signout


def test_credential_delete_missing_404(tmp_path):
    panel, client = _mk(tmp_path)
    assert client.delete("/api/panel/credentials/nope",
                         headers=H).status_code == 404


# -- WS malformed / extra ----------------------------------------

@pytest.mark.parametrize("frame", [
    '{"type":123}', '{"type":null}', "[]", '"ping"', "123",
    "null", '{"type":"ping","type":"ping"}',
    '{"type":"command","text":"hi","speak":null}',
    '{"type":"command","text":123}',
    '{"type":"command","text":"hi","extra":1}',
    '{"type":"unknown","secret":"hunter2hunter2"}',
    "not json", '{"type":"ping",}',
])
def test_ws_malformed_frames_error_socket_usable(tmp_path, frame):
    panel, client = _mk(tmp_path)
    with client.websocket_connect("/api/ws", headers=H) as ws:
        ws.send_text(frame)
        resp = ws.receive_text()
        assert "error" in resp, resp
        assert "hunter2hunter2" not in resp
        ws.send_text('{"type":"ping"}')
        assert "pong" in ws.receive_text()


def test_ws_binary_frame_error_socket_usable(tmp_path):
    panel, client = _mk(tmp_path)
    with client.websocket_connect("/api/ws", headers=H) as ws:
        ws.send_bytes(b"\x00\x01binary")
        assert "error" in ws.receive_text()
        ws.send_text('{"type":"ping"}')
        assert "pong" in ws.receive_text()


# -- progress wedges, pause/kill/resume --------------------------

def _tracker(steps=2):
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("job")
    tr.task_started(tid)
    tr.plan_ready(tid, [{"action": chr(97 + i)}
                        for i in range(steps)])
    return tr, tid


def test_progress_pause_resume_cancel_cycle():
    tr, tid = _tracker()
    assert tr.request_pause(tid) is True
    assert tr.request_pause(tid) is True
    tr.mark_paused(tid)
    assert tr.get(tid)["state"] == "paused"
    assert tr.request_resume(tid) is True
    assert tr.get(tid)["state"] == "running"
    assert tr.request_resume(tid) is False
    tr.request_pause(tid)
    tr.mark_paused(tid)
    assert tr.request_cancel(tid) is True
    assert tr.get(tid)["state"] == "killed"
    assert tr.request_resume(tid) is False
    assert tr.request_pause(tid) is False


def test_progress_queued_pause_resume_requeues():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("q")
    assert tr.request_pause(tid) is True
    tr.mark_paused(tid)
    assert tr.get(tid)["state"] == "paused"
    assert tr.request_resume(tid) is True
    assert tr.get(tid)["state"] == "queued"


def test_progress_cancel_done_refused():
    tr, tid = _tracker()
    tr.task_done(tid, verified=True)
    assert tr.request_cancel(tid) is False
    assert tr.get(tid)["state"] == "done"


@pytest.mark.parametrize("state", [
    "cancelling", "paused", "blocked", "planning",
    "verifying", "retrying", "repairing"])
def test_progress_restore_midflight_interrupted(state):
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tr.restore_state({"tasks": [
        {"id": "x", "goal": "g", "state": state,
         "approval_id": "ap1"}]})
    assert tr.get("x")["state"] == "interrupted"


def test_api_progress_resume_under_global_pause_409(tmp_path):
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("api job")
    panel.progress.task_started(tid)
    assert client.post(f"/api/panel/progress/{tid}/pause",
                       headers=H).json()["pause_requested"]
    panel.progress.mark_paused(tid)
    client.post("/api/panel/daemon/pause", headers=H)
    resp = client.post(f"/api/panel/progress/{tid}/resume",
                       headers=H)
    assert resp.status_code == 409, resp.text
    assert panel.progress.get(tid)["state"] == "paused"
    client.post("/api/panel/daemon/resume", headers=H)
    resp = client.post(f"/api/panel/progress/{tid}/resume",
                       headers=H)
    assert resp.json()["resumed"] is True
    resp = client.post(f"/api/panel/progress/{tid}/resume",
                       headers=H)
    assert resp.json()["resumed"] is False


def test_api_progress_unknown_and_killed(tmp_path):
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("api job")
    panel.progress.task_started(tid)
    assert client.post("/api/panel/progress/nope/cancel",
                       headers=H).status_code == 404
    client.post("/api/panel/kill", headers=H)
    assert client.post(f"/api/panel/progress/{tid}/resume",
                       headers=H).status_code == 409


# -- approval expiry lifetime ------------------------------------

def _appr(created, expires):
    from friday.api.routes.panel import Approval
    approval = Approval("x", "coding", "act", "det", None,
                        binding="b")
    approval.created_at = created
    approval.expires_at = expires
    return approval


def test_expiry_lifetime_boundaries():
    from friday.api.routes.panel import _approval_expired
    now = 1000000.0
    assert _approval_expired(_appr(now, now + 86400), now) \
        is False
    assert _approval_expired(
        _appr(now, now + 86400 + 300), now) is False
    assert _approval_expired(
        _appr(now, now + 86400 + 301), now) is True
    assert _approval_expired(
        _appr(now + 300, now + 3900), now) is False
    assert _approval_expired(
        _appr(now + 301, now + 3901), now) is True
    assert _approval_expired(_appr(now - 86400, now), now) is True


@pytest.mark.parametrize("value", [
    float("nan"), float("inf"), "tomorrow", None, True])
def test_expiry_corrupt_fields_expired(value):
    from friday.api.routes.panel import _approval_expired
    now = 1000000.0
    approval = _appr(now, now + 3600)
    approval.expires_at = value
    assert _approval_expired(approval, now) is True
    approval = _appr(now, now + 3600)
    approval.created_at = value
    assert _approval_expired(approval, now) is True


def test_expiry_at_or_before_creation_expired():
    from friday.api.routes.panel import _approval_expired
    now = 1000000.0
    assert _approval_expired(_appr(now + 100, now + 50), now)
    assert _approval_expired(_appr(now, now), now)
    assert _approval_expired(_appr(-5, now + 3600), now)


def test_approval_double_after_lifetime_mutation_fresh(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    panel.approvals[aid].expires_at = \
        time.time() + 10 * 365 * 86400
    fresh = _pay(client).json()["approval"]["id"]
    assert fresh != aid
    listed = client.get("/api/panel/approvals", headers=H).json()
    assert listed["total"] == 1
    assert listed["approvals"][0]["id"] == fresh


# -- frontend truth bars -----------------------------------------

def test_frontend_task_bar_integer_steps_and_cap():
    seg = HTML.split("function renderProgress", 1)[1][:8000]
    assert "Number.isInteger(stepsTotalRaw)" in seg
    assert "Number.isInteger(stepsDoneRaw)" in seg
    assert "99" in seg
    assert "frac != null" in seg
    assert 'aria-valuenow="${stepsDone}"' in seg


def test_frontend_download_unknown_percent_indeterminate():
    assert ".progress.indeterminate>div" in HTML
    seg = HTML.split("function renderDownload", 1)[1][:5000]
    assert "indeterminate" in seg
    assert "amount unknown" in seg
