"""Overnight paneljobs22 holdouts: panel API yearly jobs +
truthful restart-queued wording.

Fakes/TestClient only; voice off, no network/Windows/PC.
Memory20 added the scheduler ``yearly`` kind, but the panel
job schema had no ``month`` field, so panel create/edit/list
could not represent a yearly job. Panel19 flag: restart-queued
inbox tasks claimed "queued again, not lost" while never being
auto-executed.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState, PanelTask
from friday.brain.scheduler import Job
from friday.profile import Profile, ProfileStore


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _panel(tmp_path):
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(profile=profile, store=store)
    return panel


def _client(panel):
    return TestClient(create_jarvis_api(panel=panel, api_key=""),
                      raise_server_exceptions=False)


YEARLY = {"goal": "renew passport", "kind": "yearly", "month": 2,
          "month_day": 29, "daily_time": "09:00"}


def test_panel_create_yearly_round_trip(tmp_path):
    panel = _panel(tmp_path)
    with _client(panel) as c:
        r = c.post("/api/panel/jobs", json=YEARLY)
        assert r.status_code == 200, r.text
        job = r.json()["job"]
        assert job["kind"] == "yearly"
        assert job["month"] == 2 and job["month_day"] == 29
        assert job["daily_time"] == "09:00"
        assert job["next_run"] is not None
        listed = c.get("/api/panel/jobs").json()["jobs"]
        mine = [j for j in listed if j["id"] == job["id"]]
        assert len(mine) == 1
        assert mine[0]["month"] == 2
        assert mine[0]["month_day"] == 29
        assert mine[0]["kind"] == "yearly"


def test_panel_yearly_dedupe_matches_scheduler(tmp_path):
    # A yearly job created directly in the scheduler (the
    # conversation path) and the same job via the panel API
    # are one identity, not two reminders.
    panel = _panel(tmp_path)
    direct = panel.scheduler.create(Job(
        goal="Renew passport.", kind="yearly", month=2,
        month_day=29, daily_time="9:00"))
    with _client(panel) as c:
        r = c.post("/api/panel/jobs", json=YEARLY)
        assert r.status_code == 200, r.text
        assert r.json()["job"]["id"] == direct.id
        # A different month is a different job.
        r2 = c.post("/api/panel/jobs",
                    json={**YEARLY, "month": 3, "month_day": 29})
        assert r2.status_code == 200, r2.text
        assert r2.json()["job"]["id"] != direct.id
    active = [j for j in panel.scheduler.list()
              if j.kind == "yearly"]
    assert len(active) == 2


@pytest.mark.parametrize("patch", [
    {"month": 2, "month_day": 30},    # Feb 30 never exists
    {"month": 4, "month_day": 31},    # Apr 31 never exists
    {"month": 13, "month_day": 1},
    {"month": 0, "month_day": 1},
    {"month": "2", "month_day": 29},  # strict int, no coercion
    {"month": 2.0, "month_day": 29},
    {"month": True, "month_day": 29},
    {"month_day": 29},                # month missing entirely
    {"month": 2},                     # month_day missing
    {"month": 2, "month_day": 29, "daily_time": ""},
    {"month": 2, "month_day": 29, "daily_time": "25:00"},
])
def test_panel_yearly_invalid_rejected(tmp_path, patch):
    panel = _panel(tmp_path)
    body = {"goal": "bad yearly", "kind": "yearly",
            "daily_time": "09:00"}
    body.update(patch)
    if "month" not in patch and "month_day" in patch:
        body.pop("month", None)
    with _client(panel) as c:
        r = c.post("/api/panel/jobs", json=body)
        assert r.status_code == 422, r.text
    assert panel.scheduler.list() == []


def test_panel_edit_to_and_within_yearly(tmp_path):
    panel = _panel(tmp_path)
    with _client(panel) as c:
        r = c.post("/api/panel/jobs", json={
            "goal": "file taxes", "kind": "monthly",
            "month_day": 15, "daily_time": "10:00"})
        assert r.status_code == 200, r.text
        job_id = r.json()["job"]["id"]
        # monthly -> yearly needs the month supplied.
        r = c.patch(f"/api/panel/jobs/{job_id}", json={
            "kind": "yearly", "month": 7, "month_day": 31})
        assert r.status_code == 200, r.text
        job = r.json()["job"]
        assert job["kind"] == "yearly" and job["month"] == 7
        assert job["month_day"] == 31
        # Editing only the month revalidates the whole date:
        # Jul 31 -> Feb 31 does not exist.
        r = c.patch(f"/api/panel/jobs/{job_id}",
                    json={"month": 2})
        assert r.status_code == 422, r.text
        # Strict types on edit too.
        r = c.patch(f"/api/panel/jobs/{job_id}",
                    json={"month": "3"})
        assert r.status_code == 422, r.text
        # A valid month-only edit lands and lists back.
        r = c.patch(f"/api/panel/jobs/{job_id}",
                    json={"month": 3})
        assert r.status_code == 200, r.text
        assert r.json()["job"]["month"] == 3
        listed = c.get("/api/panel/jobs").json()["jobs"]
        assert listed[0]["month"] == 3
        assert listed[0]["kind"] == "yearly"


def test_panel_yearly_tz_round_trip(tmp_path):
    # Yearly (and other recurring) jobs may carry an explicit
    # timezone from conversation; the panel must represent it
    # on create/edit, not silently drop or strand it.
    panel = _panel(tmp_path)
    with _client(panel) as c:
        r = c.post("/api/panel/jobs", json={
            **YEARLY, "goal": "call mum", "month": 5,
            "month_day": 10, "tz_name": "UTC"})
        assert r.status_code == 200, r.text
        job = r.json()["job"]
        assert job["tz_name"] == "UTC"
        r = c.patch(f"/api/panel/jobs/{job['id']}",
                    json={"tz_name": "Not/AZone"})
        assert r.status_code == 422, r.text
        r = c.patch(f"/api/panel/jobs/{job['id']}",
                    json={"tz_name": ""})
        assert r.status_code == 200, r.text
        assert r.json()["job"]["tz_name"] == ""


def test_panel_html_renders_yearly_detail():
    root = Path(__file__).resolve().parents[2]
    html = (root / "friday/ui/panel.html").read_text(
        encoding="utf-8")
    # The job list must show which date a yearly/monthly job
    # fires on, and the create form must be able to send a
    # yearly job (month + month_day), not just daily/once.
    assert "jobWhen" in html
    assert "month_day" in html
    assert '"yearly"' in html or "'yearly'" in html


def test_docs_enumerate_yearly_kind():
    root = Path(__file__).resolve().parents[2]
    brain = (root / "docs/brain.md").read_text(encoding="utf-8")
    assert "yearly" in brain


def _restart_panel(tmp_path, tasks):
    panel = _panel(tmp_path)
    for task in tasks:
        panel._add_task(task)
    assert panel.persist_inbox() is True
    # Fresh PanelState over the same store = a restart.
    store = ProfileStore(tmp_path)
    return PanelState(profile=store.load("Test User"),
                      store=store)


def test_restart_running_task_wording_truthful(tmp_path):
    task = PanelTask("t-run", "open gmail", status="running",
                     result="")
    panel = _restart_panel(tmp_path, [task])
    loaded = panel.tasks["t-run"]
    # Safety posture unchanged: still queued, never
    # auto-executed (no paused_queued marker to re-drive).
    assert loaded.status == "queued"
    assert loaded.evidence.get("paused_queued") is not True
    assert panel.resume_paused_tasks() == 0
    # Wording must not promise execution that never happens.
    text = loaded.result.lower()
    assert "not lost" not in text
    assert "queued again" not in text
    assert "not run automatically" in text
    assert "re-issue" in text


def test_restart_queued_task_wording_truthful(tmp_path):
    # Was paused-queued before the restart: its marker is
    # stripped on load, so "queued until resume" would lie.
    task = PanelTask(
        "t-q", "send report", status="queued",
        result="paused; task queued until resume",
        evidence={"paused_queued": True})
    panel = _restart_panel(tmp_path, [task])
    loaded = panel.tasks["t-q"]
    assert loaded.status == "queued"
    assert loaded.evidence.get("paused_queued") is not True
    assert panel.resume_paused_tasks() == 0
    text = loaded.result.lower()
    assert "until resume" not in text
    assert "not run automatically" in text
    assert "re-issue" in text


def test_restart_waiting_approval_untouched(tmp_path):
    # Adjudicated in crazy73: this task has NO approval record
    # (approval_id=""), so nothing can ever be decided for it.
    # Staying waiting_approval would wedge it active forever;
    # auto-running would spend a grant never given. Correct
    # semantics: held queued, never auto-run, never silently
    # lost, wording says the approval record is missing. A
    # waiting task WITH its linked pending approval is the
    # untouched case (crazy73 holdouts pin that).
    task = PanelTask("t-w", "pay bill",
                     status="waiting_approval",
                     result="waiting for approval")
    panel = _restart_panel(tmp_path, [task])
    loaded = panel.tasks["t-w"]
    assert loaded.status == "queued"
    assert "approval record missing" in loaded.result
    assert "not run automatically" in loaded.result
    assert "re-issue" in loaded.result
    assert panel.resume_paused_tasks() == 0


def test_inbox_file_shape_unchanged(tmp_path):
    # The wording change is load-time only; the persisted
    # record keeps its original status/result.
    panel = _panel(tmp_path)
    panel._add_task(PanelTask("t1", "goal", status="running"))
    assert panel.persist_inbox() is True
    data = json.loads(panel._inbox_path().read_text(
        encoding="utf-8"))
    assert data["tasks"][0]["status"] == "running"
