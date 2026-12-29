"""Audit panelapi17 holdouts: polled panel endpoints must not
re-pay expensive discovery or ship unbounded lists every few
seconds, and the bounds/caches must never hide state the user
still owes a decision on (pending approvals, active tasks/jobs,
kill).  Synthetic state only; voice stays off.
"""
from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import (
    Approval, PanelState, PanelTask,
)
from friday.brain import Job
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore,
)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_CHROME_USER_DATA_DIR", raising=False)
    monkeypatch.delenv("FRIDAY_CHROME_USER_DATA_DIR", raising=False)


class CountingBackend(InMemoryBackend):
    def __init__(self):
        super().__init__()
        self.gets = 0
        self.fail = False
        self.delay = 0.0
        self._count_lock = threading.Lock()

    def get(self, service, username):
        with self._count_lock:
            self.gets += 1
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("synthetic keychain failure")
        return super().get(service, username)


def make_panel(tmp_path, backend=None):
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, backend or InMemoryBackend()))
    now = [1000.0]
    panel._cache_clock = lambda: now[0]
    return panel, now


def client_for(panel, api_key=""):
    return TestClient(create_jarvis_api(api_key=api_key, panel=panel))


def store_login(panel, service="svc.example.invalid", user="user1"):
    return panel.broker.store(
        service, user, "synthetic-secret",
        origin=f"https://{service}", kind="password")


# ------------------------------------------------ credential presence
def test_presence_cached_coalesced_and_expires(tmp_path):
    backend = CountingBackend()
    panel, now = make_panel(tmp_path, backend)
    for i in range(3):
        store_login(panel, f"svc{i}.example.invalid", f"u{i}")
    backend.gets = 0
    with client_for(panel) as c:
        body = c.get("/api/panel/credentials").json()
        assert [h["present"] for h in body["handles"]] == [True] * 3
        assert backend.gets == 3  # one keychain read per handle
        c.get("/api/panel/credentials")
        c.get("/api/panel/credentials")
        assert backend.gets == 3  # polls inside TTL: no re-read
        now[0] += 31  # past the stated 30s staleness bound
        c.get("/api/panel/credentials")
        assert backend.gets == 6


def test_presence_external_change_lags_at_most_ttl(tmp_path):
    backend = CountingBackend()
    panel, now = make_panel(tmp_path, backend)
    handle = store_login(panel)
    with client_for(panel) as c:
        assert c.get("/api/panel/credentials").json(
        )["handles"][0]["present"] is True
        # External keychain deletion (not via the panel).
        backend.delete(panel.broker._scoped(handle.service),
                       handle.username)
        assert c.get("/api/panel/credentials").json(
        )["handles"][0]["present"] is True  # inside bound
        now[0] += 31
        assert c.get("/api/panel/credentials").json(
        )["handles"][0]["present"] is False  # bound honoured


def test_presence_mutations_invalidate_immediately(tmp_path):
    backend = CountingBackend()
    panel, now = make_panel(tmp_path, backend)
    handle = store_login(panel)
    with client_for(panel) as c:
        c.get("/api/panel/credentials")
        gets = backend.gets
        r = c.post(f"/api/panel/credentials/{handle.id}/rotate",
                   json={"secret": "synthetic-rotated"})
        assert r.status_code == 200
        body = c.get("/api/panel/credentials").json()
        assert body["handles"][0]["present"] is True
        assert backend.gets > gets  # rotate forced a fresh read
        r = c.post("/api/panel/credentials", json={
            "service": "other.example.invalid", "username": "u2",
            "secret": "synthetic-secret",
            "origin": "https://other.example.invalid"})
        assert r.status_code == 200, r.text
        body = c.get("/api/panel/credentials").json()
        assert {h["service"] for h in body["handles"]} == {
            "svc.example.invalid", "other.example.invalid"}
        assert all(h["present"] for h in body["handles"])
        r = c.delete(f"/api/panel/credentials/{handle.id}")
        assert r.status_code == 200
        body = c.get("/api/panel/credentials").json()
        assert [h["service"] for h in body["handles"]] == [
            "other.example.invalid"]
        # Deleted handle is pruned from the cache, not lingering.
        assert handle.id not in panel._presence_cache


def test_presence_error_is_typed_unknown_and_short_cached(tmp_path):
    backend = CountingBackend()
    panel, now = make_panel(tmp_path, backend)
    store_login(panel)
    backend.fail = True
    backend.gets = 0
    with client_for(panel) as c:
        row = c.get("/api/panel/credentials").json()["handles"][0]
        assert row["present"] is None  # unknown, never False
        assert "CredentialBackendUnavailable" in row["present_error"]
        gets = backend.gets
        c.get("/api/panel/credentials")
        assert backend.gets == gets  # error cached briefly
        now[0] += 6  # past the 5s error bound: retry
        backend.fail = False
        row = c.get("/api/panel/credentials").json()["handles"][0]
        assert row["present"] is True
        assert "present_error" not in row


def test_presence_concurrent_polls_coalesce(tmp_path):
    backend = CountingBackend()
    backend.delay = 0.05
    panel, _now = make_panel(tmp_path, backend)
    handles = [store_login(panel, f"s{i}.example.invalid", f"u{i}")
               for i in range(3)]
    backend.gets = 0
    threads = [threading.Thread(
        target=panel.credential_presence_many, args=(handles,))
        for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert backend.gets == 3  # one sweep, seven cache hits


def test_lockout_seconds_stay_live_while_presence_cached(tmp_path):
    backend = CountingBackend()
    panel, _now = make_panel(tmp_path, backend)
    handle = store_login(panel)
    with client_for(panel) as c:
        c.get("/api/panel/credentials")
        gets = backend.gets
        panel.broker.record_auth_result(handle, False)
        row = c.get("/api/panel/credentials").json()["handles"][0]
        assert row["locked_seconds"] > 0
        assert backend.gets == gets


# ------------------------------------------------ chrome discovery
def _fake_chrome(tmp_path, monkeypatch):
    udd = tmp_path / "Chrome" / "User Data"
    (udd / "Default").mkdir(parents=True)
    (udd / "Local State").write_text(json.dumps({"profile": {
        "info_cache": {"Default": {
            "name": "P", "user_name": "u@example.invalid"}},
        "last_used": "Default"}}), encoding="utf-8")
    monkeypatch.setenv("JARVIS_CHROME_USER_DATA_DIR", str(udd))
    import friday.actions.chrome_profiles as cp
    calls = []
    real = cp.discover_profiles

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(cp, "discover_profiles", counting)
    return calls


def test_chrome_discovery_cached_keyed_and_doctor_fresh(
        tmp_path, monkeypatch):
    calls = _fake_chrome(tmp_path, monkeypatch)
    panel, now = make_panel(tmp_path / "prof")
    with client_for(panel) as c:
        assert c.get("/api/panel/chrome-profiles").status_code == 200
        c.get("/api/panel/chrome-profiles")
        c.get("/api/panel/setup")  # setup reuses, not re-discovers
        assert len(calls) == 1
        now[0] += 11  # past the 10s bound
        c.get("/api/panel/chrome-profiles")
        assert len(calls) == 2
        # Selection-settings change misses immediately.
        panel.profile.settings = {
            **(panel.profile.settings or {}),
            "browser.chrome_profile_mode": "selected",
            "browser.chrome_profile_name": "P",
            "browser.chrome_profile_directory": "Default"}
        c.get("/api/panel/chrome-profiles")
        assert len(calls) == 3
        # Doctor is an explicit diagnostic: always fresh.
        assert c.get("/api/panel/doctor").status_code == 200
        assert len(calls) == 4


def test_chrome_view_mutation_does_not_poison_cache(
        tmp_path, monkeypatch):
    _fake_chrome(tmp_path, monkeypatch)
    panel, _now = make_panel(tmp_path / "prof")
    view = panel.chrome_profile_view()
    view["profiles"].append({"bogus": True})
    view["selection_error"] = "poisoned"
    again = panel.chrome_profile_view()
    assert all("bogus" not in p for p in again["profiles"])
    assert again["selection_error"] != "poisoned"


# ------------------------------------------------ bounds + counts
def test_tasks_bounded_active_never_truncated(tmp_path):
    panel, _now = make_panel(tmp_path)
    for i in range(80):
        t = PanelTask(f"done{i}", f"goal {i}", status="done",
                      result="r" * 500)
        t.created_at = 1000 + i
        panel._add_task(t)
    for i in range(5):  # oldest of all, but active
        t = PanelTask(f"live{i}", f"live {i}", status="running")
        t.created_at = 10 + i
        panel._add_task(t)
    with client_for(panel) as c:
        body = c.get("/api/panel/tasks").json()
        assert body["total"] == 85 and body["returned"] == 55
        assert body["active_total"] == 5
        assert body["terminal_total"] == 80
        assert body["truncated"] is True
        ids = {t["id"] for t in body["tasks"]}
        assert {f"live{i}" for i in range(5)} <= ids
        assert "done79" in ids and "done0" not in ids
        body = c.get("/api/panel/tasks?terminal_limit=0").json()
        assert body["returned"] == 5
        body = c.get("/api/panel/tasks?terminal_limit=9999").json()
        assert body["returned"] == 85  # clamped, still complete
        # Single-task view keeps the full record.
        one = c.get("/api/panel/tasks/done0").json()["task"]
        assert one["result"] == "r" * 500


def test_jobs_bounded_active_never_truncated(tmp_path):
    panel, _now = make_panel(tmp_path)
    ids = []
    for i in range(70):
        job = panel.scheduler.create(Job(
            goal=f"job {i}", toggle="browser", kind="daily",
            daily_time="09:00"))
        ids.append(job.id)
    for job_id in ids[:60]:
        assert panel.scheduler.cancel(job_id)
    with client_for(panel) as c:
        body = c.get("/api/panel/jobs").json()
        assert body["total"] == 70 and body["returned"] == 60
        assert body["active_total"] == 10
        assert body["terminal_total"] == 60
        assert body["truncated"] is True
        returned = {j["id"] for j in body["jobs"]}
        assert set(ids[60:]) <= returned  # every active job


def test_notifications_and_memory_counts(tmp_path):
    panel, _now = make_panel(tmp_path)
    for i in range(70):
        panel.scheduler.add_notification(f"note {i}", "body")
    for i in range(120):
        panel.memory.add_fact(f"synthetic fact {i}")
    with client_for(panel) as c:
        body = c.get("/api/panel/notifications").json()
        assert body["returned"] == 50 and body["total"] == 70
        assert body["unread_total"] == 70
        assert body["truncated"] is True
        ref = body["notifications"][0]["id"]
        assert c.post(
            f"/api/panel/notifications/{ref}/read").status_code == 200
        body = c.get("/api/panel/notifications").json()
        assert body["unread_total"] == 69
        body = c.get("/api/panel/memory?kind=fact").json()
        assert body["returned"] == 100 and body["total"] == 120
        assert body["truncated"] is True
        body = c.get("/api/panel/memory?q=synthetic").json()
        assert body["returned"] == len(body["results"]) <= 20


def test_pending_approvals_never_truncated(tmp_path):
    panel, _now = make_panel(tmp_path)
    for i in range(75):
        panel._add_approval(Approval(f"a{i}", "browser", f"act {i}"))
    panel._add_approval(Approval("decided", "browser", "old",
                                 status="denied"))
    with client_for(panel) as c:
        body = c.get("/api/panel/approvals").json()
        assert body["returned"] == 75 and body["total"] == 75
        assert body["truncated"] is False


def test_orb_status_uses_aggregate_not_job_rows(tmp_path):
    panel, _now = make_panel(tmp_path)
    for i in range(30):
        panel.scheduler.create(Job(
            goal=f"job {i}", toggle="browser", kind="daily",
            daily_time="09:00"))
    # Pause the daemon so its scheduler tick (which
    # legitimately lists due job rows) cannot race the
    # trace; the orb endpoint itself must use the aggregate.
    # Real pause path: daemon+panel flags move together.
    # Setting daemon.paused alone is a diverged state the
    # orb honestly reports as unknown.
    panel.daemon.pause()
    stmts = []
    panel.scheduler._conn.set_trace_callback(stmts.append)
    try:
        with client_for(panel) as c:
            body = c.get("/api/panel/orb").json()
    finally:
        panel.scheduler._conn.set_trace_callback(None)
    assert body["daemon"]["state"] == "paused"
    assert not any(s.startswith("SELECT goal") for s in stmts), stmts
    status = panel.daemon.status()
    assert status["jobs"] == 30 and status["next_job_at"]


# ------------------------------------------------ etag / auth / kill
def test_etag_revalidation_still_requires_key(tmp_path):
    panel, _now = make_panel(tmp_path)
    key = "synthetic-test-key"
    with client_for(panel, api_key=key) as c:
        assert c.get("/api/panel/tasks").status_code == 401
        r = c.get("/api/panel/tasks", headers={"X-API-Key": key})
        assert r.status_code == 200
        etag = r.headers["etag"]
        assert r.headers["cache-control"] == "private, no-cache"
        r = c.get("/api/panel/tasks", headers={
            "X-API-Key": key, "If-None-Match": etag})
        assert r.status_code == 304 and r.content == b""
        # A matching validator without the key leaks nothing:
        # auth runs before the conditional answer.
        r = c.get("/api/panel/tasks",
                  headers={"If-None-Match": etag})
        assert r.status_code == 401
        r = c.get("/api/panel/tasks", headers={
            "X-API-Key": key, "If-None-Match": '"stale"'})
        assert r.status_code == 200
        r = c.get("/api/panel/tasks", headers={
            "X-API-Key": key, "If-None-Match": f"W/{etag}"})
        assert r.status_code == 304


def test_panel_page_conditional_get(tmp_path):
    panel, _now = make_panel(tmp_path)
    with client_for(panel) as c:
        r = c.get("/panel")
        assert r.status_code == 200 and len(r.content) > 1000
        etag = r.headers["etag"]
        assert r.headers["cache-control"] == "no-cache"
        assert "frame-ancestors" in r.headers[
            "content-security-policy"]
        r = c.get("/panel", headers={"If-None-Match": etag})
        assert r.status_code == 304 and r.content == b""
        assert "frame-ancestors" in r.headers[
            "content-security-policy"]
        r = c.get("/panel", headers={"If-None-Match": '"stale"'})
        assert r.status_code == 200 and len(r.content) > 1000


def test_kill_and_voice_state_never_served_stale(tmp_path):
    panel, _now = make_panel(tmp_path)
    with client_for(panel) as c:
        wiring = c.get("/api/panel/wiring")
        assert wiring.json()["wiring"]["kill_tripped"] is False
        etag = wiring.headers["etag"]
        assert c.post("/api/panel/kill").status_code == 200
        # Old validator must not 304 over the kill.
        r = c.get("/api/panel/wiring",
                  headers={"If-None-Match": etag})
        assert r.status_code == 200
        assert r.json()["wiring"]["kill_tripped"] is True
        orb = c.get("/api/panel/orb").json()
        assert orb["daemon"]["state"] == "killed"
        assert c.post("/api/panel/kill/reset").status_code == 200
        r = c.get("/api/panel/wiring")
        assert r.json()["wiring"]["kill_tripped"] is False
        # Voice component rewire (download finish) is immediate.
        voice = c.get("/api/panel/voice")
        vetag = voice.headers["etag"]
        ready = voice.json()["components"]["ready"]
        panel.voice_components = {
            **(panel.voice_components or {}), "ready": not ready}
        r = c.get("/api/panel/voice",
                  headers={"If-None-Match": vetag})
        assert r.status_code == 200
        assert r.json()["components"]["ready"] is (not ready)
        assert c.post("/api/panel/voice/stop").status_code == 200
