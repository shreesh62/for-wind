"""Blind/pass-only handler holdouts (audit stream C).

Failure must not read as success/empty/clean/verified/
remembered/scheduled/locked/unlocked; unknown != empty/perfect;
diagnostics name the exception type; secrets never logged.
Unseen names/values throughout.
"""
from __future__ import annotations

import json
import logging
import math
import os
import sys
import types

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")


# ---------------------------------------------------------------- logs
def test_redaction_failure_is_placeholder_not_weak_text(monkeypatch):
    import friday.daemon.logs as logs
    import friday.secrets_text as secrets_text

    def boom(_text):
        raise RuntimeError("quux-redactor-down")

    monkeypatch.setattr(secrets_text, "redact", boom)
    out = logs.redact("token=quuxsecretvalue123")
    assert out == "[redaction unavailable: RuntimeError]"
    assert "quuxsecretvalue123" not in out


def test_redacting_filter_drops_record_on_failure(monkeypatch):
    import friday.daemon.logs as logs

    monkeypatch.setattr(
        logs, "redact",
        lambda _t: (_ for _ in ()).throw(ValueError("quux")))
    record = logging.LogRecord(
        "quux", logging.INFO, __file__, 1, "hello %s",
        ("world",), None)
    assert logs.RedactingFilter().filter(record) is False


# ---------------------------------------------------------------- lock
def test_pid_alive_unknown_oserror_fails_closed(monkeypatch):
    import friday.daemon.lock as lock

    def boom(_pid, _sig=None):
        raise PermissionError("quux")

    if os.name == "nt":
        # Windows probe is OpenProcess, not os.kill (which
        # would terminate): an exploding probe is unknown.
        import ctypes
        monkeypatch.setattr(
            ctypes, "WinDLL",
            lambda *a, **k: (_ for _ in ()).throw(
                PermissionError("quux")))
    else:
        monkeypatch.setattr(lock.os, "kill", boom)
    assert lock._pid_alive(424242) is True


def test_lock_corrupt_holder_recorded(tmp_path):
    from friday.daemon.lock import SingleInstanceLock

    path = tmp_path / "quux.lock"
    path.write_text("{not json", encoding="utf-8")
    lock = SingleInstanceLock(path)
    assert lock._read_holder() == {}
    assert "JSONDecodeError" in lock.last_error


def test_lock_release_failure_returns_false(tmp_path):
    from friday.daemon.lock import SingleInstanceLock

    lock = SingleInstanceLock(tmp_path / "quux2.lock")
    lock.acquire()
    real_fd = lock._fh

    class BadFd:
        def close(self):
            raise OSError("quux-close")

    lock._fh = BadFd()
    assert lock.release() is False
    assert "OSError" in lock.last_error
    real_fd.close()


# ------------------------------------------------------------ supervisor
def test_supervisor_emit_failure_recorded():
    from friday.daemon.supervisor import LoopSupervisor

    def boom(_event):
        raise RuntimeError("quux-emit")

    sup = LoopSupervisor(on_event=boom)
    loop = sup.add("quuxloop", lambda: None, 60.0)
    sup._emit(loop, "quux-event")
    assert "RuntimeError" in sup.last_emit_error


def test_supervisor_start_failure_trips_and_raises():
    from friday.daemon.supervisor import LoopSupervisor

    sup = LoopSupervisor()
    loop = sup.add("quuxloop", lambda: None, 60.0)

    class BadThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("quux-thread")
    import friday.daemon.supervisor as sup_mod
    orig = sup_mod.threading.Thread
    sup_mod.threading.Thread = lambda *a, **k: BadThread()
    try:
        with pytest.raises(RuntimeError, match="quuxloop"):
            sup.start(first_tick_delay=False)
    finally:
        sup_mod.threading.Thread = orig
    assert loop.state == "tripped"
    assert "RuntimeError" in loop.last_error


# ------------------------------------------------------------ credentials
class _MismatchBackend:
    def __init__(self):
        self.store = {}
        self.deleted = []

    def set(self, key, username, value):
        self.store[(key, username)] = "different-quux"

    def get(self, key, username):
        return self.store.get((key, username))

    def delete(self, key, username):
        self.deleted.append((key, username))
        self.store.pop((key, username), None)


def test_credential_store_mismatch_purges_and_raises():
    from friday.profile.credentials import (
        CredentialBackendUnavailable, CredentialBroker)
    from friday.profile.model import Profile

    backend = _MismatchBackend()
    broker = CredentialBroker(Profile(user_name="Quux Person"),
                              backend=backend)
    with pytest.raises(CredentialBackendUnavailable):
        broker._set_verified("quux-svc", "quux-user", "quux-secret")
    assert backend.store == {}
    assert backend.deleted
    assert "quux-secret" not in broker.last_error


def test_credential_presence_unknown_is_typed():
    from friday.profile.credentials import (
        CredentialBackendUnavailable, CredentialBroker)
    from friday.profile.model import Profile

    class Exploding:
        def get(self, key, username):
            raise RuntimeError("quux-backend-down")

        def set(self, *a):
            raise RuntimeError("quux")

        def delete(self, *a):
            raise RuntimeError("quux")

    broker = CredentialBroker(Profile(user_name="Quux Two"),
                              backend=Exploding())
    handle = types.SimpleNamespace(
        id="quux-h", service="quuxsvc", username="quuxuser",
        origin="", profile="", label="", kind="api_key")
    broker._handles["quux-h"] = handle
    with pytest.raises(CredentialBackendUnavailable):
        broker.presence(handle)


def test_safety_vault_session_only_not_persisted(monkeypatch):
    from friday.safety.vault import SecretVault

    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    vault = SecretVault(service="quux-test")
    assert vault.set("quux_key", "quux-value") is False
    assert vault.persisted("quux_key") is False
    assert vault.persisted("never-set-quux") is None
    assert vault.get("quux_key") == "quux-value"


# ------------------------------------------------------------ router
def test_quota_unknown_timezone_recorded():
    import friday.router.quota as quota

    quota._tz("Quux/Nowhere_Zone")
    assert quota._last_tz_error == (
        "unknown reset timezone 'Quux/Nowhere_Zone': "
        "ZoneInfoNotFoundError; using UTC")


def test_health_store_corrupt_state_recorded(tmp_path):
    from friday.router.quota import HealthStore

    path = tmp_path / "quux-health.json"
    path.write_text("{corrupt", encoding="utf-8")
    store = HealthStore(state_path=path)
    assert "JSONDecodeError" in store.last_error


def test_router_vault_delete_failure_keeps_saved_unknown():
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault

    backend = InMemoryBackend()
    broker = CredentialBroker(Profile(user_name="Quux Three"),
                              backend=backend)
    vault = KeyVault(ProviderRegistry(), broker, lambda *a: None)
    vault.store_key("nvidia", "nvapi-quuxvalue123")
    assert vault.has_key("nvidia")

    def boom(*a, **k):
        raise RuntimeError("quux-delete-down")

    broker.delete = boom
    assert vault.delete_key("nvidia") is False
    status = vault.status("nvidia")
    assert status.saved is True
    assert status.state == "unknown"
    assert "quuxvalue" not in json.dumps(status.to_dict())


# ------------------------------------------------- preference / skill
def test_preference_store_failure_no_learned_event():
    from friday.deliberation.preference_resolver import (
        PreferenceResolver)

    events = []
    resolver = PreferenceResolver()
    resolver._kernel = types.SimpleNamespace(
        publish=lambda topic, payload: events.append(topic),
        subscribe=lambda *a, **k: None)
    resolver._preference_memory = types.SimpleNamespace(
        record_preference=lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("quux-store")))
    resolver.learn_preference("quux.topic", "quux-value")
    assert not any("learned" in e for e in events)
    assert "RuntimeError" in resolver.last_error


def test_skill_candidate_false_and_malformed_evidence():
    from friday.learning.skill_pipeline import SkillEvolutionPipeline

    pipe = SkillEvolutionPipeline()
    pipe._on_skill(types.SimpleNamespace(payload={"capability": "quux-skill",
                    "environment": "quux-env", "candidate": False,
                    "evidence": "not-a-dict-quux"}))
    assert pipe._skills == {}
    pipe._on_skill(types.SimpleNamespace(payload={"capability": "quux-skill2",
                    "environment": "quux-env",
                    "verified_rate": float("nan")}))
    # Malformed evidence is not a candidate signal at all: no
    # record is created and the error is named on the pipeline.
    assert pipe._skills == {}
    assert pipe.last_error


# ------------------------------------------------------------ repair
def test_repair_kill_tree_failure_typed(monkeypatch):
    import friday.repair.core as repair

    monkeypatch.setattr(
        repair.subprocess, "run",
        lambda *a, **k: (_ for _ in ()).throw(
            OSError("quux-taskkill")))
    monkeypatch.setattr(
        repair.os, "kill",
        lambda *a: (_ for _ in ()).throw(OSError("quux-kill")))
    assert repair._kill_tree(987654) is False


def test_repair_audit_corrupt_lines_not_crash(tmp_path):
    from friday.repair.core import AuditTrail

    path = tmp_path / "quux-audit.jsonl"
    path.write_text('{"event": "x"}\n[1,2,3]\nnot json\n',
                    encoding="utf-8")
    entries = AuditTrail(path).entries()
    assert any(e.get("event") == "corrupt_line" for e in entries)


# ------------------------------------------------------------ executor
def test_executor_generate_no_model_honest():
    from friday.executor import ExecutionContext, GoalExecutor

    executor = GoalExecutor.__new__(GoalExecutor)
    executor._model_router = None
    executor.last_settings_error = ""
    executor.last_perception_error = ""
    ctx = ExecutionContext(goal="quux goal")
    out = executor._generate("quux target", ctx)
    assert "Content about" not in out
    assert out == ("[Generation unavailable: no model router; "
                   "nothing was generated about quux target]")


def test_executor_file_size_unknown_negative(tmp_path):
    from friday.executor import GoalExecutor

    executor = GoalExecutor.__new__(GoalExecutor)
    executor.last_perception_error = ""
    assert executor._file_size(str(tmp_path / "missing-quux")) == -1
    assert executor.last_perception_error


# ------------------------------------------------------------ motor
def test_motor_release_failure_recorded():
    from friday.motor.executor import MotorExecutor

    class Backend:
        def button_up(self, button):
            raise RuntimeError("quux-release")

    motor = MotorExecutor.__new__(MotorExecutor)
    motor.backend = Backend()
    motor._release_failed = False
    motor.last_error = ""
    motor._held = "left"
    assert motor._release() is False
    assert "RuntimeError" in motor.last_error


# ------------------------------------------------------------ perception
def test_vision_empty_response_zero_confidence():
    from friday.perception.vision import VisionPerception

    vision = VisionPerception()
    analysis = vision._parse_response("")
    assert analysis.confidence == 0.0
    assert analysis.error
    free = vision._parse_response("some quux free text")
    assert free.confidence == 0.0
    structured = vision._parse_response(
        "APP: quuxapp | SCREEN: quuxscreen | DESC: quux desc")
    assert structured.confidence == 0.6
    lower = vision._parse_response("app: quuxapp | screen: quuxs")
    assert lower.app_type == "quuxapp"
    assert lower.confidence == 0.6


def test_vision_login_yes_word_boundary():
    from friday.perception.vision import VisionPerception

    import asyncio
    vision = VisionPerception()

    async def fake_analyze(shot, question=""):
        return types.SimpleNamespace(
            raw_response="yesterday was quux", error="")

    vision.analyze = fake_analyze
    assert asyncio.run(vision.is_login_screen(object())) is False

    async def fake_error(shot, question=""):
        return types.SimpleNamespace(
            raw_response="", error="RuntimeError: quux")

    vision.analyze = fake_error
    assert asyncio.run(vision.is_login_screen(object())) is False
    assert "RuntimeError" in vision.last_error


def test_ocr_unknown_and_nan_confidence_skipped(monkeypatch):
    import friday.perception.ocr as ocr

    data = {
        "text": ["quuxgood", "quuxunknown", "quuxnan"],
        "conf": ["95", "-1", "nan"],
        "left": [0, 10, 20], "top": [0, 0, 0],
        "width": [50, 50, 50], "height": [10, 10, 10],
    }
    fake = types.SimpleNamespace(
        image_to_data=lambda *a, **k: data,
        Output=types.SimpleNamespace(DICT="dict"))
    monkeypatch.setattr(ocr, "pytesseract", fake, raising=False)
    monkeypatch.setattr(ocr, "TESSERACT_AVAILABLE", True)
    regions = ocr.OCREngine().extract_regions(object())
    assert [r.text for r in regions] == ["quuxgood"]
    assert regions[0].confidence == pytest.approx(0.95)


def test_desktop_cursor_unknown_flagged(monkeypatch):
    import friday.perception.desktop as desktop

    fake = types.ModuleType("pyautogui")
    fake.position = lambda: (_ for _ in ()).throw(
        RuntimeError("quux-cursor"))
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    perc = desktop.DesktopPerception.__new__(
        desktop.DesktopPerception)
    perc.last_error = ""
    perc.cursor_known = True
    assert perc.get_cursor_position() == (0, 0)
    assert perc.cursor_known is False
    assert "RuntimeError" in perc.last_error


def test_screen_wrong_monitor_and_save_failure():
    from friday.perception.screen import ScreenCapture, Screenshot

    capture = ScreenCapture.__new__(ScreenCapture)
    capture.last_error = ""
    capture._sct = types.SimpleNamespace(
        monitors=[{"left": 0, "top": 0, "width": 10, "height": 10}])
    assert capture._grab_mss(7, None, 0.0) is None
    assert "out of range" in capture.last_error
    shot = Screenshot(image=object(), width=1, height=1,
                      pixel_hash="quux", timestamp=0.0)
    with pytest.raises(TypeError):
        shot.save("/tmp/quux-shot.png")


def test_fingerprint_partial_iteration_kept():
    from friday.perception.fingerprint import _iter_ui_elements

    def gen():
        yield {"name": "quux-a"}
        yield {"name": "quux-b"}
        raise RuntimeError("quux-iter")

    state = types.SimpleNamespace(ui_elements=gen())
    assert len(_iter_ui_elements(state)) == 2


# --------------------------------------------------- screenshot evidence
def test_screenshot_is_real_requires_hash():
    from friday.verification.screenshot_evidence import ScreenshotResult

    unverified = ScreenshotResult(
        captured=True, path="/tmp/quux.png", size=100, sha256="")
    assert unverified.is_real is False
    verified = ScreenshotResult(
        captured=True, path="/tmp/quux.png", size=100,
        sha256="ab" * 32, captured_at=1700000000.0)
    assert verified.is_real is True


def test_blocked_reason_malformed_url_fails_closed():
    from friday.verification.screenshot_evidence import blocked_reason

    assert blocked_reason("hello quux", "http://[::1") is not None


# ------------------------------------------------------------ web search
def test_web_provider_failure_not_no_results():
    from friday.capabilities.web_search import (
        SearchProviderError, _search_html_ddg)

    def fetch(*a, **k):
        return types.SimpleNamespace(status=503, text="quux down")

    with pytest.raises(SearchProviderError):
        _search_html_ddg("quux query", timeout=1.0,
                         max_results=3, fetch=fetch)


# ------------------------------------------------------------ adapters
def test_adapter_scanner_unparseable_not_clean():
    from friday.abilities.adapters import SecurityScannerAdapter

    adapter = SecurityScannerAdapter("gitleaks")
    runner = types.SimpleNamespace(run=lambda *a, **k:
        types.SimpleNamespace(ok=True, returncode=0,
                              stdout="not json quux", stderr="",
                              detail=""))
    import friday.abilities.adapters as adapters
    orig = adapters.shutil.which
    adapters.shutil.which = lambda _n: "/usr/bin/gitleaks"
    try:
        result = adapter.scan(".", runner=runner)
    finally:
        adapters.shutil.which = orig
    assert result["ok"] is False
    assert "unparseable" in result["detail"]


def test_adapter_csv_nonfinite_not_numeric(tmp_path):
    from friday.abilities.adapters import DataAdapter

    path = tmp_path / "quux.csv"
    path.write_text("name,amount\nquux-a,10\nquux-b,nan\n",
                    encoding="utf-8")
    result = DataAdapter().csv_summary(path)
    assert "amount" not in result.get("numeric", {})


def test_adapter_licence_unknown_on_probe_failure():
    from friday.abilities.adapters import MediaAdapter
    import friday.abilities.adapters as adapters

    runner = types.SimpleNamespace(run=lambda *a, **k:
        types.SimpleNamespace(ok=False, returncode=1, stdout="",
                              stderr="", detail="quux"))
    orig = adapters.shutil.which
    adapters.shutil.which = lambda _n: "/usr/bin/ffmpeg"
    try:
        result = MediaAdapter().licence(runner=runner)
    finally:
        adapters.shutil.which = orig
    assert result["gpl_build"] is None
    assert "unknown" in result["detail"]


# ------------------------------------------------------------ sqlite
def test_sqlite_unknown_io_not_quarantined(tmp_path, monkeypatch):
    import friday.sqlite_guard as guard

    path = tmp_path / "quux.db"
    path.write_bytes(b"SQLite format 3\x00" + b"\x00" * 100)
    real_open = type(path).open

    def boom(self, *a, **k):
        raise PermissionError("quux-denied")

    monkeypatch.setattr(type(path), "open", boom)
    try:
        assert guard.quarantine_if_corrupt(path) is None
    finally:
        monkeypatch.setattr(type(path), "open", real_open)
    assert path.exists()


def test_sqlite_close_store_failure_false():
    from friday.sqlite_guard import close_store

    class Store:
        @property
        def _conn(self):
            raise RuntimeError("quux-conn")

        conn = None

    assert close_store(Store()) is False


# ------------------------------------------------------------ memory brain
def test_memory_brain_embedder_fallback_labelled(tmp_path):
    from friday.memory_brain.core import MemoryBrain

    class BadEmbedder:
        name = "quux-real-model"

        def embed(self, text):
            raise RuntimeError("quux-embed-down")

    brain = MemoryBrain(tmp_path, embedder=BadEmbedder())
    vec, name = brain._embed_with_name("quux text")
    assert vec
    assert name == "hashing-v1-fallback"
    assert "RuntimeError" in brain.last_error


def test_memory_brain_forget_vacuum_field(tmp_path):
    from friday.memory_brain.core import MemoryBrain

    brain = MemoryBrain(tmp_path)
    result = brain.forget(contains="quux-nothing-matches")
    assert result["vacuumed"] is True
    # Audit membrain25: no match = no tombstone written; claiming
    # tombstoned was fabricated success.
    assert result["tombstoned"] is False


# ------------------------------------------------------------ video
def test_video_probe_inf_duration_not_ok(tmp_path):
    from friday.motor.video_verify import probe_media

    media = tmp_path / "quux.mp4"
    media.write_bytes(b"\x00" * 64)
    payload = json.dumps({
        "format": {"duration": "inf"},
        "streams": [{"codec_type": "video", "codec_name": "h264",
                     "width": "wide-quux", "height": 720,
                     "avg_frame_rate": "30/1"}]})
    info = probe_media(media, runner=lambda argv: (0, payload, ""),
                       which=lambda _n: "/usr/bin/ffprobe")
    assert info.ok is False
    assert info.width == 0
    assert not math.isinf(info.duration_s)


def test_video_extract_failure_removes_stale(tmp_path):
    from friday.motor import video_verify

    out = tmp_path / "quux-frame.png"
    out.write_bytes(b"stale-quux")
    result = video_verify.extract_frame(
        tmp_path / "quux.mp4", 1.0, out,
        runner=lambda argv: (_ for _ in ()).throw(
            RuntimeError("quux-ffmpeg")),
        which=lambda _n: "/usr/bin/ffmpeg")
    assert result is None
    assert not out.exists()
    assert "RuntimeError" in video_verify.last_media_error


# ------------------------------------------------------------ signin
def test_signin_phishing_non_ascii_host():
    from friday.signin.core import is_phishing_host

    assert is_phishing_host("gооgle.example", ["google.com"]) is True
    assert is_phishing_host("www.google.com",
                            ["google.com"]) is False


def test_signin_lane_failure_unknown(monkeypatch):
    import friday.human.lanes as lanes
    from friday.signin.core import SignInExecutor

    class BadRouter:
        def route(self, *a, **k):
            raise RuntimeError("quux-lane")

    monkeypatch.setattr(lanes, "LaneRouter", BadRouter)
    executor = SignInExecutor.__new__(SignInExecutor)
    executor.last_lane_error = ""
    assert executor._lane(True) == "unknown"
    assert "RuntimeError" in executor.last_lane_error
    assert executor._lane(False) == "foreground"
