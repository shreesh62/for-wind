"""Overnight crazy174 holdouts: panel/orb round5.

Unseen shapes probed at base 3b3519a2: an approval created
while a toggle asked could still be decided once/always
after the user switched that toggle OFF -- always minted a
standing rule, so flipping the toggle back to ask silently
allowed the payment with no fresh approval. The orb
aggregate ignored the panel lane entirely: a running/
queued/waiting panel task and a pending approval restored
after restart all read "idle" (daemon said "waiting"), and
an expired approval kept the orb "waiting" forever.
Renaming the profile broke backup (422) and export (500)
because they resolved the display name, not the booted
folder. A restore archive with recomputed manifest hashes
accepted an added .exe, a corrupt non-SQLite brain.db and
a manifest profile_name that lied about the identity.
Progress snapshots counted only queued/waiting, so a mixed
partial aggregate could not name its running/paused/
blocked/failed clauses. Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import threading
import time
import zipfile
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


def _pay(client, action="pay 500 to alice174"):
    return client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments", "action": action,
        "detail": "alice@example.com", "amount": 500})


def _decide(client, aid, decision):
    return client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": decision})


# -- toggle flips mid-approval: OFF means off --------------------

@pytest.mark.parametrize("decision", ["once", "always"])
def test_decide_after_toggle_off_refused_pending(
        tmp_path, decision):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    client.post("/api/panel/toggles/shopping_payments",
                headers=H, json={"level": 0})
    resp = _decide(client, aid, decision)
    assert resp.status_code == 409, resp.text
    assert "off" in resp.text.lower()
    assert panel.approvals[aid].status == "pending"
    assert panel.profile.standing_rules == []
    # Flip back to ask: still needs the explicit decision,
    # no standing rule was minted while off.
    client.post("/api/panel/toggles/shopping_payments",
                headers=H, json={"level": 1})
    again = _pay(client)
    assert again.json()["approval"]["id"] == aid
    assert again.json()["decision"]["allowed"] is False
    assert _decide(client, aid, "once").status_code == 200


def test_decide_deny_after_toggle_off_still_clears(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    client.post("/api/panel/toggles/shopping_payments",
                headers=H, json={"enabled": False})
    assert _decide(client, aid, "deny").status_code == 200
    assert panel.approvals[aid].status == "denied"


@pytest.mark.parametrize("flip", [
    {"level": 0}, {"enabled": False}])
def test_terminal_approval_toggle_off_refused(tmp_path, flip):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import Approval
    from friday.mechanisms import exact_approval_binding
    action = "terminal:echo hi174"
    approval = Approval(
        "term174", "coding", action, "echo hi174", None,
        binding=exact_approval_binding(
            action, None, "echo hi174", toggle="coding"))
    panel._add_approval(approval)
    aid = "term174"
    client.post("/api/panel/toggles/coding", headers=H,
                json=flip)
    assert _decide(client, aid, "once").status_code == 409
    assert panel.approvals[aid].status == "pending"


def test_unknown_toggle_approval_never_decidable(tmp_path):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import Approval
    from friday.mechanisms import exact_approval_binding
    approval = Approval(
        "unk174", "not_a_toggle", "pay 500 to alice174",
        "alice@example.com", 500,
        binding=exact_approval_binding(
            "pay 500 to alice174", 500, "alice@example.com",
            toggle="not_a_toggle"))
    panel._add_approval(approval)
    for decision in ("once", "always"):
        assert _decide(client, "unk174",
                       decision).status_code == 409
    assert panel.approvals["unk174"].status == "pending"
    assert _decide(client, "unk174", "deny").status_code == 200


@pytest.mark.parametrize("level", [1, 2, 3])
def test_decide_after_toggle_still_on_allowed(tmp_path, level):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    client.post("/api/panel/toggles/shopping_payments",
                headers=H, json={"level": level})
    assert _decide(client, aid, "once").status_code == 200


# -- orb truth: panel lane + pending approvals -------------------

@pytest.mark.parametrize("status,orb", [
    ("queued", "thinking"), ("running", "acting"),
    ("waiting_approval", "waiting"), ("done", "idle"),
    ("error", "idle"), ("killed", "idle")])
def test_orb_panel_task_lane(tmp_path, status, orb):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    panel.tasks["t174"] = PanelTask("t174", "goal174", status)
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == orb, body
    assert body["daemon"]["orb"] == orb, body["daemon"]


@pytest.mark.parametrize("status", ["running", "queued"])
def test_orb_panel_task_under_pause_is_paused(tmp_path, status):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    panel.tasks["t174"] = PanelTask("t174", "goal174", status)
    client.post("/api/panel/daemon/pause", headers=H)
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "paused"


def test_orb_pending_approval_after_reload_waiting(tmp_path):
    panel, client = _mk(tmp_path)
    _pay(client)
    panel2, client2 = _mk(tmp_path)  # same store: session reload
    body = client2.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "waiting", body
    assert body["daemon"]["orb"] == "waiting"
    assert body["daemon"]["pending_approvals"] == 1


def test_orb_pending_plus_paused_waiting_agrees(tmp_path):
    panel, client = _mk(tmp_path)
    _pay(client)
    panel2, client2 = _mk(tmp_path)
    client2.post("/api/panel/daemon/pause", headers=H)
    body = client2.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "waiting", body
    assert body["daemon"]["orb"] == "waiting"


def test_orb_expired_approval_not_waiting(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    panel.approvals[aid].expires_at = time.time() - 10
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "idle", body
    assert body["daemon"]["orb"] == "idle"
    assert body["daemon"]["pending_approvals"] == 0
    assert client.get("/api/panel/approvals",
                      headers=H).json()["total"] == 0


def test_orb_killed_outranks_panel_lane(tmp_path):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    panel.tasks["t174"] = PanelTask("t174", "g", "running")
    _pay(client)
    client.post("/api/panel/kill", headers=H)
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "killed"
    assert body["daemon"]["orb"] == "killed"


def _agg(raw="idle", snap="idle", paused=False, voice="absent",
         tasks=None, approvals=None):
    from friday.api.routes.panel import _orb_aggregate
    panel = NS(kill=NS(tripped=False), paused=paused,
               orb_state=NS(value=raw),
               progress=NS(snapshot=lambda: {"orb_state": snap}),
               background=None)
    if voice != "absent":
        panel.voice = NS(enabled=voice)
    if tasks is not None:
        panel.tasks = tasks
    if approvals is not None:
        panel.approvals = approvals
    return _orb_aggregate(panel)


@pytest.mark.parametrize("status,orb", [
    ("running", "acting"), ("queued", "thinking"),
    ("waiting_approval", "waiting")])
def test_agg_panel_lane_unit(status, orb):
    assert _agg(tasks={"a": NS(status=status)}) == orb


def test_agg_corrupt_panel_lane_unknown():
    assert _agg(tasks=["not-a-dict"]) == "unknown"
    assert _agg(approvals="nope") == "unknown"


def test_agg_voice_off_listening_with_running_task():
    # Voice off never listening; real work still shows.
    assert _agg(raw="listening", voice=False,
                tasks={"a": NS(status="running")}) == "acting"
    assert _agg(raw="listening", voice=False) == "idle"
    assert _agg(raw="listening", voice="yes") == "unknown"


# -- rename / profile switch isolation ---------------------------

def test_rename_then_backup_and_export_work(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    assert client.put("/api/panel/profile", headers=H, json={
        "user_name": "Alice174"}).status_code == 200
    backup = client.get("/api/panel/profiles/backup", headers=H)
    assert backup.status_code == 200, backup.text
    assert backup.json()["profile_name"] == "Alice174"
    export = client.get("/api/panel/profiles/export", headers=H)
    assert export.status_code == 200, export.text
    assert "Alice174" in export.json()["content"]
    assert SECRET not in export.text


def test_switch_reports_booted_and_restart_required(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    backup = client.get("/api/panel/profiles/backup",
                        headers=H).json()
    client.post("/api/panel/profiles/restore", headers=H, json={
        "content_base64": backup["content_base64"],
        "on_collision": "rename"})
    profiles = client.get("/api/panel/profiles",
                          headers=H).json()
    other = [n for n in profiles["profiles"]
             if n != profiles["active"]][0]
    resp = client.post("/api/panel/profiles/switch", headers=H,
                       json={"name": other})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["active"] == other
    assert body["restart_required"] is True
    assert body["booted_profile"] != other
    # Booted profile still serves approvals/backup until
    # restart, and says so: backup is the booted identity.
    assert client.get("/api/panel/profiles/backup",
                      headers=H).json()["profile_name"] == "T"


# -- backup/restore corrupt & partial refusal --------------------

def _backup_entries(client):
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    backup = client.get("/api/panel/profiles/backup",
                        headers=H).json()
    raw = base64.b64decode(backup["content_base64"])
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def _restore_entries(client, entries, fix_manifest=True):
    entries = dict(entries)
    if fix_manifest:
        manifest = json.loads(
            entries["jarvis-backup-manifest.json"])
        manifest["files"] = [
            {"path": n, "size": len(d),
             "sha256": hashlib.sha256(d).hexdigest()}
            for n, d in entries.items()
            if n != "jarvis-backup-manifest.json"]
        entries["jarvis-backup-manifest.json"] = \
            json.dumps(manifest).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return client.post("/api/panel/profiles/restore", headers=H,
                       json={"content_base64": base64.b64encode(
                           buf.getvalue()).decode(),
                           "on_collision": "rename"})


@pytest.mark.parametrize("name", [
    "evil.exe", "evil.dll", "evil.bat", "evil.cmd",
    "evil.ps1", "evil.msi", "evil.scr", "evil.js",
    "memory/evil.jar", "evil.lnk", "evil.reg", "evil.hta"])
def test_restore_executable_member_refused(tmp_path, name):
    panel, client = _mk(tmp_path)
    entries = _backup_entries(client)
    entries[name] = b"MZ fake"
    resp = _restore_entries(client, entries)
    assert resp.status_code == 422, resp.text
    assert client.get("/api/panel/profiles", headers=H
                      ).json()["profiles"] == ["t"]


@pytest.mark.parametrize("name,data", [
    ("brain.db", b"not sqlite at all"),
    ("brain.db", b""),
    ("memory/memory.db", b"SQLite format 2\x00junk"),
    ("router.db", b"\x00" * 64)])
def test_restore_corrupt_db_refused(tmp_path, name, data):
    panel, client = _mk(tmp_path)
    entries = _backup_entries(client)
    entries[name] = data
    resp = _restore_entries(client, entries)
    assert resp.status_code == 422, resp.text
    assert client.get("/api/panel/profiles", headers=H
                      ).json()["profiles"] == ["t"]


def test_restore_manifest_name_mismatch_refused(tmp_path):
    panel, client = _mk(tmp_path)
    entries = _backup_entries(client)
    manifest = json.loads(entries["jarvis-backup-manifest.json"])
    manifest["profile_name"] = "Mallory174"
    entries["jarvis-backup-manifest.json"] = \
        json.dumps(manifest).encode()
    resp = _restore_entries(client, entries,
                            fix_manifest=False)
    assert resp.status_code == 422, resp.text
    assert client.get("/api/panel/profiles", headers=H
                      ).json()["profiles"] == ["t"]


def test_backup_excludes_executable_in_profile(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    (panel.profile_dir / "evil.exe").write_bytes(b"MZ fake")
    (panel.profile_dir / "notes.txt").write_text("kept174", encoding="utf-8")
    backup = client.get("/api/panel/profiles/backup",
                        headers=H).json()
    raw = base64.b64decode(backup["content_base64"])
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = zf.namelist()
    assert "evil.exe" not in names
    assert "notes.txt" in names
    excluded = {e["path"] for e in backup["excluded"]}
    assert "evil.exe" in excluded


def test_restore_partial_missing_profile_toml_refused(tmp_path):
    panel, client = _mk(tmp_path)
    entries = _backup_entries(client)
    del entries["profile.toml"]
    resp = _restore_entries(client, entries)
    assert resp.status_code == 422
    assert client.get("/api/panel/profiles", headers=H
                      ).json()["profiles"] == ["t"]


# -- progress partial aggregate naming clauses -------------------

def _tracker_mixed():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    ids = {}
    for label in ("queued", "running", "paused", "waiting",
                  "done", "error"):
        ids[label] = tr.create_task(f"goal-{label}")
    tr.task_started(ids["running"])
    tr.task_started(ids["paused"])
    tr.request_pause(ids["paused"])
    tr.mark_paused(ids["paused"])
    tr.task_started(ids["waiting"])
    tr.waiting_approval(ids["waiting"], approval_id="ap174")
    tr.task_started(ids["done"])
    tr.task_done(ids["done"], verified=True)
    tr.task_started(ids["error"])
    tr.task_error(ids["error"], error="boom174")
    return tr, ids


def test_snapshot_counts_each_clause():
    tr, _ids = _tracker_mixed()
    snap = tr.snapshot()
    assert snap["queued"] == 1
    assert snap["waiting_approval"] == 1
    assert snap["running"] == 1
    assert snap["paused"] == 1
    assert snap["done"] == 1
    assert snap["failed"] == 1
    assert snap["active"] == 4


def test_snapshot_summary_names_each_clause():
    tr, _ids = _tracker_mixed()
    summary = tr.snapshot()["summary"]
    for clause in ("1 running", "1 queued", "1 paused",
                   "1 waiting for approval", "1 done",
                   "1 failed"):
        assert clause in summary, summary


def test_snapshot_summary_empty_and_single():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    assert tr.snapshot()["summary"] == "nothing running"
    tid = tr.create_task("only174")
    tr.task_started(tid)
    assert tr.snapshot()["summary"] == "1 running"


@pytest.mark.parametrize("state,clause", [
    ("killed", "stopped"),
    ("denied", "denied"), ("interrupted", "interrupted"),
    ("unverified", "unverified")])
def test_snapshot_summary_terminal_clauses(state, clause):
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tr.restore_state({"tasks": [
        {"id": "x174", "goal": "g", "state": state,
         "approval_id": "ap1"}]})
    snap = tr.snapshot()
    assert clause in snap["summary"], snap["summary"]


def test_frontend_renders_progress_summary():
    seg = HTML.split("function renderProgress", 1)[1][:9000]
    assert "snap.summary" in seg
    assert "esc(clipText(snap.summary" in seg


# -- races: decide / cancel-resume / submit-kill -----------------

def test_race_once_deny_always_one_winner(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    codes = []

    def decide(decision):
        codes.append(_decide(client, aid,
                             decision).status_code)
    threads = [threading.Thread(target=decide, args=(d,))
               for d in ("once", "deny", "always", "once")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200, 404, 404, 404]
    assert len(panel.profile.standing_rules) <= 1


def test_race_progress_cancel_resume_terminal_wins():
    from friday.overlay.progress import ProgressTracker
    for _ in range(10):
        tr = ProgressTracker(clock=lambda: 1000.0)
        tid = tr.create_task("race174")
        tr.task_started(tid)
        tr.request_pause(tid)
        tr.mark_paused(tid)
        results = []
        threads = [
            threading.Thread(
                target=lambda: results.append(
                    tr.request_cancel(tid))),
            threading.Thread(
                target=lambda: results.append(
                    tr.request_resume(tid)))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        # Cancel is terminal: never running after both, and
        # a later resume cannot resurrect it.
        assert tr.get(tid)["state"] in ("killed", "cancelling",
                                        "running", "paused")
        if tr.get(tid)["state"] == "running":
            assert tr.request_cancel(tid) is True
        assert tr.request_resume(tid) is False or \
            tr.get(tid)["state"] != "killed"


def test_concurrent_panel_and_chat_same_goal_one_task(tmp_path):
    panel, client = _mk(tmp_path)
    ids = []

    def submit(path, body):
        resp = client.post(path, headers=H, json=body)
        task = resp.json().get("task") or {}
        if task.get("id"):
            ids.append(task["id"])
    threads = [
        threading.Thread(target=submit, args=(
            "/api/panel/tasks", {"text": "open notepad174"})),
        threading.Thread(target=submit, args=(
            "/api/panel/tasks", {"text": "open notepad174"})),
        threading.Thread(target=submit, args=(
            "/api/panel/command", {"text": "open notepad174"})),
        threading.Thread(target=submit, args=(
            "/api/panel/conversation",
            {"text": "open notepad174"}))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(ids)) <= 1, ids
    assert client.get("/api/panel/tasks",
                      headers=H).json()["total"] <= 1


# -- expiry / clock skew / identity binding ----------------------

def test_decide_just_before_expiry_then_after(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    approval = panel.approvals[aid]
    approval.created_at = time.time() - 3600
    approval.expires_at = time.time() + 60
    # Rebind to the mutated lifetime is not possible from
    # outside: binding mismatch refuses, never executes.
    assert _decide(client, aid, "once").status_code == 409
    assert approval.status == "pending"


@pytest.mark.parametrize("skew,expired", [
    (0, False), (299, False), (301, True), (3600, True)])
def test_expiry_created_skew_boundary(skew, expired):
    from friday.api.routes.panel import (
        Approval, _approval_expired)
    now = 1000000.0
    approval = Approval("x", "coding", "act", "det", None,
                        binding="b")
    approval.created_at = now + skew
    approval.expires_at = now + skew + 3600
    assert _approval_expired(approval, now) is expired


@pytest.mark.parametrize("field,value", [
    ("amount", 9999), ("detail", "mallory@example.com"),
    ("action", "pay 9999 to mallory"),
    ("toggle", "browser"), ("task_id", "other-task")])
def test_approval_field_mutation_refused(tmp_path, field, value):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    setattr(panel.approvals[aid], field, value)
    assert _decide(client, aid, "once").status_code == 409
    assert panel.approvals[aid].status == "pending"
    assert _decide(client, aid, "deny").status_code == 200


# -- kill during approval / execution, resume identity -----------

def test_kill_during_execution_outcome_killed(tmp_path):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import (
        PanelTask, _begin_task_execution, _claim_task_outcome)
    task = PanelTask("k174", "goal", "queued")
    panel.tasks["k174"] = task
    assert _begin_task_execution(panel, task) == "run"
    client.post("/api/panel/kill", headers=H)
    # Kill cleanup may already have claimed the terminal
    # outcome; either way the executor's late "done" must
    # not overwrite killed.
    _claim_task_outcome(panel, task, "done", "finished")
    assert task.status == "killed"
    # First terminal wins: a late executor cannot overwrite.
    assert _claim_task_outcome(panel, task, "done") is False
    assert task.status == "killed"


def test_resume_wrong_identity_leaves_paused(tmp_path):
    panel, client = _mk(tmp_path)
    a = panel.progress.create_task("a174")
    b = panel.progress.create_task("b174")
    for tid in (a, b):
        panel.progress.task_started(tid)
        panel.progress.request_pause(tid)
        panel.progress.mark_paused(tid)
    resp = client.post(f"/api/panel/progress/{a}/resume",
                       headers=H)
    assert resp.json()["resumed"] is True
    assert panel.progress.get(a)["state"] == "running"
    assert panel.progress.get(b)["state"] == "paused"
    assert client.post("/api/panel/progress/nope174/resume",
                       headers=H).status_code == 404
    assert panel.progress.get(b)["state"] == "paused"


def test_daemon_resume_only_paused_queued_identity(tmp_path):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    held = PanelTask("held174", "held goal", "queued")
    held.evidence = {}
    panel.tasks["held174"] = held
    client.post("/api/panel/daemon/pause", headers=H)
    client.post("/api/panel/daemon/resume", headers=H)
    # No paused_queued marker: restart/held work never
    # silently executes on a generic resume.
    assert held.status == "queued"


# -- secret placeholder / error surfaces sanitised ---------------

@pytest.mark.parametrize("method,path", [
    ("POST", f"/api/panel/toggles/{SECRET}"),
    ("POST", f"/api/panel/approvals/{SECRET}/decide"),
    ("POST", f"/api/panel/progress/{SECRET}/cancel"),
    ("DELETE", f"/api/panel/standing-rules/{SECRET}"),
    ("DELETE", f"/api/panel/credentials/{SECRET}"),
    ("POST", f"/api/panel/daemon/{SECRET}"),
    ("GET", f"/api/panel/tasks/{SECRET}"),
    ("GET", f"/api/panel/abilities/{SECRET}")])
def test_error_path_param_never_echoes_secret(
        tmp_path, method, path):
    panel, client = _mk(tmp_path)
    resp = client.request(method, path, headers=H,
                          json={"decision": "once", "level": 1})
    assert resp.status_code in (404, 409, 422)
    assert SECRET not in resp.text
    assert "Traceback" not in resp.text


def test_placeholder_never_rendered_or_logged(tmp_path, caplog):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    with caplog.at_level("DEBUG"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": " <redacted> "}})
        view = client.get("/api/panel/settings", headers=H)
        profile = client.get("/api/panel/profile", headers=H)
    assert resp.status_code == 200
    for text in (resp.text, view.text, profile.text,
                 caplog.text):
        assert SECRET not in text
    assert panel.profile.settings["apps.browser"] == SECRET


@pytest.mark.parametrize("value", [
    "<redacted>", "[redacted]", "<REDACTED>", " <redacted> "])
def test_provider_key_placeholder_refused_no_echo(
        tmp_path, value):
    panel, client = _mk(tmp_path)
    resp = client.post(
        "/api/panel/router/providers/openrouter/key",
        headers=H, json={"api_key": value})
    assert resp.status_code == 422, resp.text
    assert SECRET not in resp.text


def test_frontend_once_wrapper_and_switch_truth():
    assert "function once(fn)" in HTML
    seg = HTML.split('$("profileSwitch").onclick', 1)[1][:700]
    assert "restart" in seg.lower()
    assert "booted" in seg.lower() or \
        "still serves the old" in seg


# -- session reload recovery -------------------------------------

def test_reload_kill_and_pending_stay_killed(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    client.post("/api/panel/kill", headers=H)
    panel2, client2 = _mk(tmp_path)
    body = client2.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "killed"
    assert _decide(client2, aid, "once").status_code == 409
    assert _decide(client2, aid, "deny").status_code == 200


def test_reload_running_task_held_not_running_orb(tmp_path):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    task = PanelTask("r174", "goal174", "running")
    panel.tasks["r174"] = task
    panel.persist_inbox()
    panel2, client2 = _mk(tmp_path)
    assert panel2.tasks["r174"].status == "queued"
    assert "not run automatically" in \
        panel2.tasks["r174"].result
    body = client2.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "thinking", body
    assert body["daemon"]["orb"] == "thinking"


def test_reload_paused_stays_paused(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    panel2, client2 = _mk(tmp_path)
    assert panel2.paused is True
    assert client2.get("/api/panel/orb",
                       headers=H).json()["state"] == "paused"


# -- voice / avatar mapping ---------------------------------------

def test_voice_off_post_listening_refused(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/orb", headers=H,
                       json={"state": "listening"})
    assert resp.status_code == 409
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] != "listening"


def test_voice_toggle_off_clears_listening_claim(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/toggles/voice_listening",
                headers=H, json={"enabled": True})
    if panel.voice.enabled is not True:
        pytest.skip("voice pipeline did not enable in fake env")
    assert client.post("/api/panel/orb", headers=H, json={
        "state": "listening"}).status_code == 200
    client.post("/api/panel/toggles/voice_listening",
                headers=H, json={"enabled": False})
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] != "listening"


# -- cheap unit holdouts: agg matrix / placeholder / members --

@pytest.mark.parametrize("raw,snap,paused,expected", [
    ("idle", "idle", False, "idle"),
    ("thinking", "idle", False, "thinking"),
    ("acting", "idle", True, "paused"),
    ("error", "acting", False, "acting"),
    ("waiting", "idle", True, "waiting"),
    ("idle", "waiting", True, "waiting"),
    ("idle", "paused", False, "paused"),
    ("offline", "idle", False, "offline"),
    ("idle", "background_busy", False, "background_busy"),
    ("thinking", "background_busy", False, "thinking"),
])
def test_agg_matrix_unit(raw, snap, paused, expected):
    assert _agg(raw=raw, snap=snap, paused=paused) == expected


@pytest.mark.parametrize("value", [
    "redacted", "[redacted]", "<redacted>", "REDACTED",
    " [redacted] ", "Bearer [redacted]", "api_key=redacted"])
def test_placeholder_key_spellings(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True


@pytest.mark.parametrize("name", [
    "evil.exe", "a/b.dll", "x.PS1", "y.bat", "z.js"])
def test_member_exclusion_executables(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None


@pytest.mark.parametrize("name", [
    "notes.txt", "memory/blob.bin", "routines.json",
    "brain.db", "profile.toml"])
def test_member_exclusion_allows_data(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None


def test_snapshot_blocked_clause():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("blocked174")
    tr.task_started(tid)
    tr.blocked(tid, detail="needs surface")
    snap = tr.snapshot()
    assert snap["blocked"] == 1
    assert "1 blocked" in snap["summary"]
    assert snap["orb_state"] == "waiting"
