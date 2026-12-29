"""Stream C: panel download progress/cancel/resume/retry and
doctor wired to real facts. Voice stays off throughout: no test
starts listening, downloads use fake openers, doctor reads
injected/panel facts only."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.hardening.doctor import doctor_report, main as doctor_main
from friday.onboarding import (DownloadBusy, DownloadManager,
                               DownloadResult, ModelDownloader,
                               ModelSpec)
from friday.profile import (CredentialBroker, InMemoryBackend,
                            Profile, ProfileStore)

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
DATA = b"model-bytes-" * 1000
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    monkeypatch.delenv("JARVIS_HOST", raising=False)
    monkeypatch.delenv("FRIDAY_HOST", raising=False)


def spec(**kw):
    base = dict(id="t", role="wake", filename="m.onnx",
                url="https://example.invalid/m.onnx", licence="MIT",
                approx_bytes=len(DATA), exact_bytes=len(DATA),
                sha256=SHA, hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


def make_panel(tmp_path):
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def statuses(report):
    return {c["name"]: c["status"] for c in report["checks"]}


def check(report, name):
    return next(c for c in report["checks"] if c["name"] == name)


# ---------------------------------------------------------- downloader
def test_progress_cancel_then_resume_from_partial(tmp_path):
    cancel = threading.Event()
    seen = []

    def progress(done, total):
        seen.append((done, total))
        if done:
            cancel.set()          # cancel after first chunk

    def opener(url, headers):
        assert not headers        # fresh download
        return 200, {"Content-Length": str(len(DATA))}, \
            [DATA[:4000], DATA[4000:8000], DATA[8000:]]

    dl = ModelDownloader(tmp_path, opener=opener)
    out = dl.download(spec(), consent=True, progress=progress,
                      cancel=cancel)
    assert out.status == "cancelled"
    assert out.bytes_downloaded == 4000
    assert (tmp_path / "m.onnx.part").stat().st_size == 4000
    assert not (tmp_path / "m.onnx").exists()
    assert seen[0] == (0, len(DATA)) and seen[-1][0] == 4000
    state = dl.state(spec())
    assert state["status"] == "partial" and state["resumable"]
    assert state["partial_bytes"] == 4000

    resumed = []

    def resume_opener(url, headers):
        assert headers == {"Range": "bytes=4000-"}
        return 206, {"Content-Length": str(len(DATA) - 4000),
                     "Content-Range":
                         f"bytes 4000-{len(DATA) - 1}/{len(DATA)}"}, \
            [DATA[4000:]]

    dl2 = ModelDownloader(tmp_path, opener=resume_opener)
    out = dl2.download(
        spec(), consent=True,
        progress=lambda d, t: resumed.append(d))
    assert out.status == "installed"
    assert resumed[0] == 4000     # progress starts at the resume point
    assert (tmp_path / "m.onnx").read_bytes() == DATA
    assert dl2.state(spec(), verify=True)["hash_verified"] is True


def test_cancel_before_start_fetches_nothing(tmp_path):
    calls = []
    dl = ModelDownloader(
        tmp_path, opener=lambda u, h: calls.append(u) or (200, {}, []))
    cancel = threading.Event()
    cancel.set()
    out = dl.download(spec(), consent=True, cancel=cancel)
    assert out.status == "cancelled" and calls == []


def test_state_missing_partial_corrupt_quarantined_installed(tmp_path):
    dl = ModelDownloader(tmp_path, opener=lambda u, h: (200, {}, []))
    assert dl.state(spec())["status"] == "missing"
    (tmp_path / "m.onnx.part.bad").write_bytes(b"bad")
    state = dl.state(spec())
    assert state["status"] == "quarantined" and state["quarantined"]
    (tmp_path / "m.onnx").write_bytes(b"short")
    assert dl.state(spec())["status"] == "corrupt"
    # Same size, wrong bytes: stat-only cannot tell, verify can.
    (tmp_path / "m.onnx").write_bytes(b"x" * len(DATA))
    cheap = dl.state(spec())
    assert cheap["status"] == "installed"
    assert cheap["hash_verified"] is False
    assert dl.state(spec(), verify=True)["status"] == "corrupt"
    (tmp_path / "m.onnx").write_bytes(DATA)
    good = dl.state(spec(), verify=True)
    assert good["status"] == "installed" and good["percent"] == 100.0


def test_stream_and_opener_failures_are_interrupted_not_crashes(tmp_path):
    def broken_stream():
        yield DATA[:100]
        raise RuntimeError("connection reset by peer")

    dl = ModelDownloader(
        tmp_path,
        opener=lambda u, h: (200, {"Content-Length": str(len(DATA))},
                             broken_stream()))
    out = dl.download(spec(), consent=True)
    assert out.status == "interrupted"
    assert (tmp_path / "m.onnx.part").stat().st_size == 100

    dl2 = ModelDownloader(
        tmp_path,
        opener=lambda u, h: (_ for _ in ()).throw(
            ConnectionError("offline")))
    out = dl2.download(spec(), consent=True)
    assert out.status == "interrupted"
    assert out.bytes_downloaded == 100   # partial kept for resume


def test_http_failures_and_checksum_quarantine(tmp_path):
    dl = ModelDownloader(tmp_path, opener=lambda u, h: (503, {}, []))
    assert dl.download(spec(), consent=True).status == "interrupted"
    dl = ModelDownloader(tmp_path, opener=lambda u, h: (404, {}, []))
    assert dl.download(spec(), consent=True).status == "error"
    wrong = b"y" * len(DATA)
    dl = ModelDownloader(
        tmp_path,
        opener=lambda u, h: (200, {"Content-Length": str(len(DATA))},
                             [wrong]))
    out = dl.download(spec(), consent=True)
    assert out.status == "checksum_failed"
    assert dl.state(spec())["status"] == "quarantined"
    assert not (tmp_path / "m.onnx").exists()


# ------------------------------------------------------------- manager
def manager(tmp_path, opener, **kw):
    dl_kw = kw.pop("dl_kw", {})
    return DownloadManager(
        tmp_path,
        downloader_factory=lambda: ModelDownloader(
            tmp_path, opener=opener, **dl_kw),
        **kw)


def test_manager_consent_gate_and_success(tmp_path):
    calls = []
    done = []
    mgr = manager(
        tmp_path,
        lambda u, h: calls.append(u) or
        (200, {"Content-Length": str(len(DATA))}, [DATA]),
        on_complete=lambda results: done.append(results))
    job = mgr.start([spec()], consent=False)
    assert job["status"] == "needs_consent" and calls == []
    assert job["can_retry"] is True
    assert all(r["status"] == "needs_consent" for r in job["results"])

    job = mgr.start([spec()], consent=True)
    final = mgr.wait(timeout=10)
    assert final["status"] == "done" and final["percent"] == 100.0
    assert final["attempt"] == 2
    assert final["models"][0]["status"] == "installed"
    assert done and done[0][0]["status"] == "installed"
    assert mgr.snapshot()["can_cancel"] is False


def test_manager_busy_cancel_and_resume(tmp_path):
    release = threading.Event()
    ranges = []

    def opener(url, headers):
        ranges.append(headers.get("Range"))
        if headers.get("Range"):
            start = int(headers["Range"].split("=")[1].rstrip("-"))
            return 206, {"Content-Length": str(len(DATA) - start),
                         "Content-Range":
                             f"bytes {start}-{len(DATA) - 1}/"
                             f"{len(DATA)}"}, [DATA[start:]]

        def stream():
            yield DATA[:3000]
            release.wait(timeout=10)
            yield DATA[3000:6000]
            yield DATA[6000:]
        return 200, {"Content-Length": str(len(DATA))}, stream()

    mgr = manager(tmp_path, opener)
    mgr.start([spec()], consent=True)
    deadline = time.time() + 5
    while mgr.snapshot()["bytes_downloaded"] < 3000:
        assert time.time() < deadline
        time.sleep(0.01)
    with pytest.raises(DownloadBusy):
        mgr.start([spec()], consent=True)
    snap = mgr.cancel()
    assert snap["status"] in ("cancelling", "cancelled")
    release.set()
    final = mgr.wait(timeout=10)
    assert final["status"] == "cancelled"
    assert final["resumable"] is True and final["can_retry"] is True
    assert (tmp_path / "m.onnx.part").stat().st_size == 3000

    mgr.start([spec()], consent=True)     # retry == resume
    final = mgr.wait(timeout=10)
    assert final["status"] == "done"
    assert ranges[-1] == "bytes=3000-"
    assert (tmp_path / "m.onnx").read_bytes() == DATA


def test_manager_failure_kinds(tmp_path):
    # Checksum failure surfaces as its own job status.
    mgr = manager(tmp_path / "a",
                  lambda u, h: (200, {}, [b"y" * len(DATA)]))
    mgr.start([spec()], consent=True)
    final = mgr.wait(timeout=10)
    assert final["status"] == "checksum_failed"
    assert final["can_retry"] is True
    assert "checksum" in final["detail"]

    # Disk full pre-check.
    mgr = manager(tmp_path / "b", lambda u, h: (200, {}, [DATA]),
                  dl_kw={"free_space": lambda p: 0})
    mgr.start([spec()], consent=True)
    assert mgr.wait(timeout=10)["status"] == "disk_full"

    # Unverified hash needs the second explicit consent.
    unverified = spec(sha256=None, hash_verified=False)
    mgr = manager(tmp_path / "c",
                  lambda u, h: (200, {"Content-Length": str(len(DATA))},
                                [DATA]))
    mgr.start([unverified], consent=True)
    assert mgr.wait(timeout=10)["status"] == "unverified_hash"
    mgr.start([unverified], consent=True, allow_unverified=True)
    assert mgr.wait(timeout=10)["status"] == "done"


def test_manager_downloader_exception_does_not_lose_job(tmp_path):
    class Exploding:
        def state(self, s):
            return {"status": "missing", "partial_bytes": 0}

        def download(self, s, **kw):
            if s.id == "boom":
                raise RuntimeError("kaboom")
            return DownloadResult("installed", path="/tmp/x",
                                  bytes_downloaded=len(DATA))

    mgr = DownloadManager(tmp_path,
                          downloader_factory=lambda: Exploding())
    mgr.start([spec(id="boom"), spec(id="fine", filename="n.onnx")],
              consent=True)
    final = mgr.wait(timeout=10)
    assert final["status"] == "error"
    by_id = {m["id"]: m["status"] for m in final["models"]}
    assert by_id == {"boom": "error", "fine": "installed"}


def test_manager_idle_snapshot(tmp_path):
    snap = DownloadManager(tmp_path).snapshot()
    assert snap["status"] == "idle"
    assert snap["can_cancel"] is False and snap["can_retry"] is False


# ----------------------------------------------------------------- API
class FakeDownloader:
    """Blocks until released when mode=block; else installs."""

    def __init__(self, panel):
        self.panel = panel

    def state(self, s):
        return {"status": "missing", "partial_bytes": 0}

    def download(self, s, *, consent, allow_unverified=False,
                 progress=None, cancel=None):
        if progress:
            progress(10, s.exact_bytes or 100)
        if self.panel.fake_mode == "block":
            while not self.panel.fake_release.wait(timeout=0.02):
                if cancel is not None and cancel.is_set():
                    return DownloadResult(
                        "cancelled", "cancelled; partial kept",
                        bytes_downloaded=10)
        if cancel is not None and cancel.is_set():
            return DownloadResult("cancelled", "cancelled",
                                  bytes_downloaded=10)
        return DownloadResult(
            "installed", path="models/" + s.filename,
            bytes_downloaded=s.exact_bytes or 100)


def panel_with_fake_downloads(tmp_path, mode="install"):
    panel = make_panel(tmp_path)
    panel.fake_mode = mode
    panel.fake_release = threading.Event()
    panel.downloads = DownloadManager(
        panel.profile_dir / "models",
        downloader_factory=lambda: FakeDownloader(panel),
        on_complete=panel._after_model_download)
    return panel


def test_api_download_lifecycle_and_voice_stays_off(tmp_path):
    panel = panel_with_fake_downloads(tmp_path)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        r = c.post("/api/panel/voice/download",
                   json={"consent": False})
        assert r.status_code == 200
        assert all(x["status"] == "needs_consent"
                   for x in r.json()["results"])
        r = c.post("/api/panel/voice/download",
                   json={"consent": True, "model_id": "nope"})
        assert r.status_code == 404
        r = c.post("/api/panel/voice/download",
                   json={"consent": True})
        assert r.status_code == 200
        assert r.json()["job"]["status"] in ("running", "done")
        final = panel.downloads.wait(timeout=10)
        assert final["status"] == "done"
        r = c.get("/api/panel/voice/download")
        body = r.json()
        assert body["job"]["status"] == "done"
        assert body["job"]["percent"] == 100.0
        assert body["models"]           # per-model disk states
        assert all("resumable" in m for m in body["models"])
    # Downloading models never opened the microphone.
    assert panel.voice_loop.status()["running"] is False


def test_api_download_does_not_block_and_cancel_retry(tmp_path):
    panel = panel_with_fake_downloads(tmp_path, mode="block")
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        started = time.time()
        r = c.post("/api/panel/voice/download",
                   json={"consent": True})
        # Returns immediately although the download is blocked.
        assert time.time() - started < 5
        assert r.json()["job"]["status"] == "running"
        # Other endpoints stay responsive during the download.
        assert c.get("/api/panel/setup").status_code == 200
        assert c.get("/api/panel/voice/download").json(
        )["job"]["can_cancel"] is True
        # Second start is a clean 409, not a second writer.
        r = c.post("/api/panel/voice/download",
                   json={"consent": True})
        assert r.status_code == 409
        assert r.json()["job"]["status"] == "running"
        r = c.post("/api/panel/voice/download/cancel")
        assert r.json()["job"]["status"] in ("cancelling",
                                             "cancelled")
        final = panel.downloads.wait(timeout=10)
        assert final["status"] == "cancelled"
        assert final["can_retry"] is True
        # Retry with consent resumes and completes.
        panel.fake_mode = "install"
        r = c.post("/api/panel/voice/download/retry",
                   json={"consent": True})
        assert r.status_code == 200
        assert panel.downloads.wait(timeout=10)["status"] == "done"
        # Retry without consent fetches nothing.
        r = c.post("/api/panel/voice/download/retry",
                   json={"consent": False})
        assert r.json()["job"]["status"] == "needs_consent"
    assert panel.voice_loop.status()["running"] is False


def test_api_doctor_real_facts_no_secrets(tmp_path):
    panel = make_panel(tmp_path)
    secret = "supersecretvalue123"
    with TestClient(create_jarvis_api(api_key=secret,
                                      panel=panel)) as c:
        assert c.get("/api/panel/doctor").status_code == 401
        assert c.get("/api/panel/voice/download").status_code == 401
        r = c.get("/api/panel/doctor",
                  headers={"X-API-Key": secret})
        assert r.status_code == 200
        assert secret not in r.text
        report = r.json()["doctor"]
    names = statuses(report)
    for name in ("bind", "auth", "toggles", "providers", "chrome",
                 "voice_models", "install", "kill_switch",
                 "audit_chain", "installer_signing"):
        assert name in names, name
    assert names["bind"] == "ok"          # loopback by default
    assert names["auth"] == "ok"          # key is set
    assert names["audit_chain"] == "ok"   # fresh: no false warn
    assert names["installer_signing"] == "ok"   # source install
    assert names["kill_switch"] == "ok"
    # Honest degraded facts on a fresh profile.
    assert names["providers"] == "warn"   # no key saved yet
    assert names["voice_models"] == "warn"
    assert "optional" in check(report, "voice_models")["detail"]
    assert check(report, "providers")["next_step"]
    assert report["summary"]
    assert report["counts"]["fail"] == 0
    json.dumps(report)


def test_api_onboarding_models_carry_state(tmp_path):
    panel = make_panel(tmp_path)
    models_dir = panel.profile_dir / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    (models_dir / "hey_jarvis.onnx.part").write_bytes(b"x" * 100)
    (models_dir / "silero_vad.onnx").write_bytes(b"corrupt")
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        body = c.get("/api/panel/onboarding/models").json()
    by_id = {m["id"]: m for m in body["onboarding"]["models"]}
    assert by_id["hey_jarvis"]["state"] == "partial"
    assert by_id["hey_jarvis"]["resumable"] is True
    assert by_id["hey_jarvis"]["partial_bytes"] == 100
    assert by_id["silero_vad"]["state"] == "corrupt"
    assert by_id["silero_vad"]["installed"] is False


# -------------------------------------------------------------- doctor
HEALTHY = dict(
    bind_host="127.0.0.1", auth_mode="key", auth_enabled=True,
    toggles={"browser": True, "voice_listening": False},
    providers=[{"id": "nvidia", "needs_key": True,
                "key": {"state": "green", "saved": True}}],
    chrome={"mode": "primary", "label": "Primary real Chrome "
            "profile", "executable_found": True,
            "profiles_found": 2, "autoconnect_available": True},
    voice_models=[{"id": "hey_jarvis", "status": "installed",
                   "hash_verified": True, "bytes_present": 10,
                   "total_bytes": 10, "percent": 100}],
    downloads={"status": "idle", "resumable": False},
    kill_tripped=False,
    install={"kind": "source", "python_version": "3.12",
             "profile_writable": True, "degraded_notices": []},
)


def test_doctor_healthy_no_false_warn(tmp_path):
    report = doctor_report(
        audit_path=tmp_path / "repair" / "repair-audit.jsonl",
        **HEALTHY)
    assert report["status"] == "ok", report["checks"]
    assert report["counts"] == {
        "ok": len(report["checks"]), "warn": 0, "fail": 0}
    assert "healthy" in report["summary"]
    # Idle download produces no check at all.
    assert "downloads" not in statuses(report)
    for c in report["checks"]:
        assert c["label"] and c["detail"]


def test_doctor_degraded_plain_english_with_next_steps():
    facts = dict(HEALTHY)
    facts.update(
        auth_mode="unauthenticated_local", auth_enabled=False,
        providers=[{"id": "openrouter", "needs_key": True,
                    "key": {"state": "saved", "saved": True}}],
        chrome={"mode": "primary", "executable_found": False,
                "profiles_found": 0},
        voice_models=[{"id": "hey_jarvis", "status": "missing"}],
        downloads={"status": "cancelled", "resumable": True,
                   "detail": "download cancelled; partial kept"},
        kill_tripped=True)
    report = doctor_report(**facts)
    names = statuses(report)
    assert report["status"] == "warn"
    assert report["counts"]["fail"] == 0
    for name in ("auth", "providers", "chrome", "voice_models",
                 "downloads", "kill_switch"):
        assert names[name] == "warn", name
        assert check(report, name)["next_step"], name
    assert "saved key is not" in check(report, "providers")["detail"]
    assert "never substitutes Chromium" in check(
        report, "chrome")["detail"]
    assert "things need attention" in report["summary"]


def test_doctor_corrupt_and_unsafe_facts_fail(tmp_path):
    from friday.repair import AuditTrail
    path = tmp_path / "repair-audit.jsonl"
    trail = AuditTrail(path)
    trail.record("test", x=1)
    path.write_text(path.read_text(encoding="utf-8").replace(
        '"x": 1', '"x": 2'), encoding="utf-8")
    facts = dict(HEALTHY)
    facts.update(
        voice_models=[
            {"id": "hey_jarvis", "status": "corrupt"},
            {"id": "kokoro_82m", "status": "quarantined"}],
        install={"kind": "source", "profile_writable": False})
    report = doctor_report(audit_path=path, **facts)
    names = statuses(report)
    assert report["status"] == "fail"
    assert names["audit_chain"] == "fail"
    assert names["install"] == "fail"
    assert names["voice_models"] == "warn"   # repairable, not fake-ok
    assert "damaged" in check(report, "voice_models")["detail"]
    assert "quarantined" in check(report, "voice_models")["detail"]

    exposed = doctor_report(bind_host="0.0.0.0",
                            auth_enabled=False, toggles={})
    assert statuses(exposed)["bind"] == "fail"
    assert statuses(exposed)["auth"] == "fail"
    assert statuses(doctor_report(
        telemetry_enabled=True, toggles={}))["telemetry"] == "fail"


def test_doctor_no_false_ok_for_unknown_or_broken():
    assert statuses(doctor_report(toggles={}))["auth"] == "warn"
    assert statuses(doctor_report(
        auth_enabled=True))["toggles"] == "warn"
    chrome_cases = [
        {"mode": "unresolved", "selection_error": "bad mode"},
        {"mode": "dedicated_fallback"},
        {"mode": "primary", "executable_found": True,
         "profiles_found": 0},
    ]
    for chrome in chrome_cases:
        report = doctor_report(auth_enabled=True, toggles={},
                               chrome=chrome)
        assert statuses(report)["chrome"] == "warn", chrome
    red_only = doctor_report(
        auth_enabled=True, toggles={},
        providers=[{"id": "nvidia", "needs_key": True,
                    "key": {"state": "red", "saved": True}}])
    assert statuses(red_only)["providers"] == "warn"
    # A keyless local provider in the registry is not a working
    # route until it was actually detected on this machine.
    local_undetected = doctor_report(
        auth_enabled=True, toggles={},
        providers=[{"id": "ollama", "needs_key": False,
                    "local_present": None,
                    "key": {"state": "no_key", "saved": False}}])
    assert statuses(local_undetected)["providers"] == "warn"
    # Audit-probe23: a bare presence claim with no chat-model
    # evidence is unknown/not chat-ready, never ok.
    local_presence_only = doctor_report(
        auth_enabled=True, toggles={},
        providers=[{"id": "ollama", "needs_key": False,
                    "local_present": True,
                    "key": {"state": "no_key", "saved": False}}])
    assert statuses(local_presence_only)["providers"] == "warn"
    local_detected = doctor_report(
        auth_enabled=True, toggles={},
        providers=[{"id": "ollama", "needs_key": False,
                    "local_present": True,
                    "chat_available": True,
                    "models": [{"id": "chat-7b",
                                "roles": ["executor"],
                                "seed": False}],
                    "key": {"state": "no_key", "saved": False}}])
    assert statuses(local_detected)["providers"] == "ok"
    partial = doctor_report(
        auth_enabled=True, toggles={},
        voice_models=[{"id": "kokoro_82m", "status": "partial"}])
    assert statuses(partial)["voice_models"] == "warn"
    fail_closed = doctor_report(
        auth_mode="fail_closed_no_key", auth_enabled=False,
        toggles={})
    assert statuses(fail_closed)["auth"] == "warn"
    assert "fail closed" in check(fail_closed, "auth")["detail"]


def test_doctor_never_leaks_secret_values():
    report = doctor_report(
        auth_enabled=True,
        toggles={"password is hunter2secret": True},
        chrome={"mode": "primary",
                "label": "api_key=supersecretvalue123",
                "executable_found": True, "profiles_found": 1},
        providers=[{"id": "nvidia", "needs_key": True,
                    "key": {"state": "green", "saved": True,
                            "value": "supersecretvalue123"}}])
    blob = json.dumps(report)
    assert "hunter2secret" not in blob
    assert "supersecretvalue123" not in blob


def test_doctor_cli_reads_real_profile_facts(tmp_path, capsys):
    profile_dir = tmp_path / "tester"
    (profile_dir / "models").mkdir(parents=True)
    (profile_dir / "profile.toml").write_text(
        '[identity]\nuser_name = "Tester"\n'
        '[autonomy]\npreset = "cautious"\n'
        '[autonomy.toggles]\nvoice_listening = 0\n',
        encoding="utf-8")
    (profile_dir / "models" / "hey_jarvis.onnx").write_bytes(b"bad")
    rc = doctor_main(["--json", "--profile", str(profile_dir),
                      "--auth", "on"])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    names = statuses(report)
    assert names["toggles"] == "ok"        # read from profile.toml
    assert names["voice_models"] == "warn"  # corrupt file caught
    assert "damaged" in check(report, "voice_models")["detail"]
    assert names["audit_chain"] == "ok"    # fresh profile, no warn
    assert names["installer_signing"] == "ok"

    rc = doctor_main(["--profile", str(profile_dir),
                      "--auth", "on"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "Voice models" in out and "Next:" in out


# ------------------------------------------------------------------ UI
def test_panel_ui_download_progress_cancel_resume_doctor():
    for element in ('id="downloadOut"', 'id="voiceCancel"',
                    'id="voiceRetry"', 'id="doctorBtn"',
                    'id="doctorOut"'):
        assert element in HTML
    assert 'role="progressbar"' in HTML
    assert 'aria-valuenow' in HTML
    assert 'aria-label="Voice model download progress"' in HTML
    # a11y18: download/doctor containers re-render on polls, so
    # they are not live regions (that re-read byte counts every
    # second); terminal/summary announcements go via srStatus.
    assert 'id="downloadOut" aria-live' not in HTML
    assert 'id="doctorOut" class="muted" aria-live' not in HTML
    assert 'id="srStatus" class="sr-only" role="status"' in HTML
    assert "Voice models downloaded and checksum-verified." in HTML
    for endpoint in ("/api/panel/voice/download/cancel",
                     "/api/panel/doctor"):
        assert endpoint in HTML
    assert '$("voiceCancel").onclick' in HTML
    assert '$("voiceRetry").onclick' in HTML
    assert '$("doctorBtn").onclick' in HTML
    # Polls while running, recovers state after a page refresh,
    # disables Download while a job runs, shows rate and ETA.
    # (timers17: the 1s running cadence is the delay pollDownload
    # returns to the shared poller, not a raw setTimeout chain.)
    assert "makePoller(1500, pollDownload)" in HTML
    assert "return 1000;" in HTML
    assert '$("voiceDownload").disabled = running' in HTML
    assert "bytes_per_second" in HTML and "eta_seconds" in HTML
    assert "Resume download" in HTML
    # Doctor renders plain summary + next steps, not raw JSON.
    assert "function renderDoctor" in HTML
    assert "c.next_step" in HTML and "report.summary" in HTML


def test_panel_ui_mobile_layout():
    assert "@media (max-width:560px)" in HTML
    assert "button{min-height:44px}" in HTML   # touch target
    assert "#cmd{min-width:0;flex:1 1 100%}" in HTML
    assert ".progress{" in HTML
