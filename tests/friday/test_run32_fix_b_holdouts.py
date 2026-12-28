"""Run32 fix lane B coldboot holdouts (unseen).

Defects reproduced on held 5e749510 before the fix:
- Warmup held GC disabled across every foreground yield
  (142/142 yield sleeps saw gc disabled under continuous
  foreground; worst case yield-cap x shapes with no
  collection during the first real command).
- A warmup-thread crash outside the per-shape guards left
  warmup_status() == "running" forever.
- Boot stdout through a pipe was block-buffered: the
  panel URL / "API: ready" lines never arrived before
  healthy and were lost on terminate (READY semantics).
- Warmup spawned at create_app return, before uvicorn
  bind, still competing with bind + first health.
- EACCES bind refusal (Windows reserved/excluded port
  range) was reported as "already in use".

Real subprocess final output is asserted (healthy, panel,
status, first command answer 42), including a path with
spaces, a CRLF .env, and a second boot on the same
profile.  Voice off, dry-run, no surface, no sends.
"""
from __future__ import annotations

import gc
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
KEY = "run32b-holdout-key-not-a-real-secret-0123456789"


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("FRIDAY_PROFILE_DIR", raising=False)
    monkeypatch.delenv("JARVIS_PROFILES_ROOT", raising=False)


def _settle_warmup(timeout=30.0):
    from friday import warmup
    deadline = time.monotonic() + timeout
    while warmup.warmup_status().get("state") == "running" \
            and time.monotonic() < deadline:
        time.sleep(0.02)
    return warmup.warmup_status()


# ------------------------------------------------ warmup honesty
def test_warmup_crash_lands_failed_not_running(monkeypatch):
    from friday import warmup
    _settle_warmup()
    warmup._reset_for_tests()

    def boom(sleep=time.sleep):
        raise RuntimeError("simulated import failure")

    monkeypatch.setattr(warmup, "warm_deterministic_lanes", boom)
    try:
        assert warmup.start_warmup_once() is True
        status = _settle_warmup(timeout=10.0)
        assert status["state"] == "failed", status
        assert status["failed"] == ["warmup:RuntimeError"]
    finally:
        monkeypatch.undo()
        _settle_warmup(timeout=10.0)
        warmup._reset_for_tests()


def test_gc_restored_during_foreground_yields():
    from friday import warmup
    from friday.conversation import parser as parser_mod
    was_enabled = gc.isenabled()
    if not was_enabled:
        gc.enable()
    shape_gc = []
    real_parse = parser_mod.parse

    def spying_parse(*args, **kwargs):
        shape_gc.append(gc.isenabled())
        return real_parse(*args, **kwargs)

    yield_gc = []
    stop = time.monotonic() + 1.0

    def keep_foreground():
        while time.monotonic() < stop:
            warmup.note_foreground_activity()
            time.sleep(0.05)

    keeper = threading.Thread(target=keep_foreground)
    parser_mod.parse = spying_parse
    try:
        warmup.note_foreground_activity()
        keeper.start()
        out = warmup.warm_deterministic_lanes(
            sleep=lambda s: (yield_gc.append(gc.isenabled()),
                             time.sleep(s)))
        keeper.join()
    finally:
        parser_mod.parse = real_parse
        if not was_enabled:
            gc.disable()
    assert out["state"] in ("done", "partial"), out
    # Shapes execute with GC suspended (warmup thread never
    # triggers collection); yields restore it.
    assert shape_gc and not any(shape_gc)
    assert yield_gc and all(yield_gc)


def test_warmup_deferred_until_lifespan(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from friday import warmup
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)

    monkeypatch.setenv("JARVIS_WARMUP", "1")
    _settle_warmup()
    warmup._reset_for_tests()
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        defer_warmup=True)
    try:
        # Construction and app wiring must not spawn warmup.
        assert panel.warmup_started is False
        assert warmup.warmup_status()["state"] == "not_started"
        app = create_jarvis_api(panel=panel)
        assert warmup.warmup_status()["state"] == "not_started"
        with TestClient(app) as client:
            assert client.get("/api/health").status_code == 200
            # Lifespan startup (post-bind in production)
            # spawned it; honest state, never not_started.
            assert panel.warmup_started is True
            assert warmup.warmup_status()["state"] in (
                "running", "done", "partial")
    finally:
        panel.close()
        _settle_warmup()
        warmup._reset_for_tests()


# ------------------------------------------------ port refusal
def test_port_refusal_message_distinguishes_reserved():
    import errno

    from friday.api.server import _port_refusal_message
    reserved = _port_refusal_message(
        "127.0.0.1", 8801, OSError(errno.EACCES, "denied"))
    assert "reserved" in reserved
    assert "already in use" not in reserved
    assert "JARVIS_PORT=8802" in reserved
    in_use = _port_refusal_message(
        "127.0.0.1", 8801, OSError(errno.EADDRINUSE, "busy"))
    assert "already in use" in in_use


def test_main_occupied_port_refuses_cleanly(tmp_path, monkeypatch,
                                            capsys):
    from friday.api import server
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    port = sock.getsockname()[1]
    try:
        monkeypatch.setenv("JARVIS_HOST", "127.0.0.1")
        monkeypatch.setenv("JARVIS_PORT", str(port))
        monkeypatch.setenv(
            "JARVIS_ENV_FILE", str(tmp_path / "nonexistent.env"))
        assert server.main() == 2
        out = capsys.readouterr().out
        assert "already in use" in out
    finally:
        sock.close()


# ------------------------------------------------ real subprocess
def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _req(port, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    request.add_header("X-API-Key", KEY)
    try:
        with urllib.request.urlopen(request, timeout=30) as resp:
            return resp.status, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")


class _PortTaken(Exception):
    pass


def _boot(tmp_path, command, expect_in_answer):
    """One real boot from a cwd with spaces, CRLF .env key,
    profiles root with spaces. Returns drained boot lines."""
    launch_dir = tmp_path / "launch dir"
    launch_dir.mkdir(parents=True, exist_ok=True)
    env_file = tmp_path / "config dir" / ".env"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_bytes(
        f"REMOTE_API_KEY={KEY}\r\n".encode("utf-8"))
    port = _free_port()
    env = dict(
        os.environ,
        PYTHONPATH=str(ROOT),
        JARVIS_PROFILES_ROOT=str(tmp_path / "profiles root"),
        JARVIS_DRY_RUN="1", FRIDAY_DRY_RUN="1",
        JARVIS_NO_SURFACE="1",
        JARVIS_ENV_FILE=str(env_file),
        JARVIS_HOST="127.0.0.1", JARVIS_PORT=str(port))
    env.pop("REMOTE_API_KEY", None)
    for name in list(env):
        if "NVIDIA" in name or "OPENROUTER" in name:
            del env[name]
    started = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, "-m", "friday.api.server"],
        cwd=launch_dir, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        errors="replace")
    lines = []

    def _drain():
        try:
            for line in proc.stdout:
                lines.append(line)
        except Exception:
            pass

    drainer = threading.Thread(target=_drain, daemon=True)
    drainer.start()
    try:
        healthy_s = None
        while time.perf_counter() - started < 60:
            if proc.poll() is not None:
                drainer.join(timeout=5)
                output = "".join(lines)
                if "already in use" in output:
                    raise _PortTaken(output)
                raise AssertionError(
                    "server exited early: " + output)
            try:
                status, body = _req(port, "GET", "/api/health")
                if status == 200:
                    assert json.loads(body)["status"] == "ok", body
                    healthy_s = time.perf_counter() - started
                    break
            except Exception:
                pass
            time.sleep(0.05)
        assert healthy_s is not None, "never became healthy"
        assert healthy_s < 30.0, healthy_s
        # READY + panel URL observable through the pipe.
        deadline = time.perf_counter() + 5
        while time.perf_counter() < deadline and not any(
                "API: ready" in line for line in lines):
            time.sleep(0.02)
        assert any("API: ready" in line for line in lines), lines
        assert any("/panel" in line for line in lines), lines
        status, body = _req(port, "GET", "/panel")
        assert status == 200 and len(body) > 1000
        status, body = _req(port, "GET", "/api/status")
        assert status == 200, body
        assert json.loads(body)["online"] is True
        cmd_started = time.perf_counter()
        status, body = _req(
            port, "POST", "/api/panel/command", {"text": command})
        assert status == 200, body
        assert time.perf_counter() - cmd_started < 20.0
        payload = json.loads(body)
        assert payload.get("status") == "done", body
        assert expect_in_answer in str(
            payload.get("answer") or ""), body
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=15)
        drainer.join(timeout=5)
    return lines


def test_boot_spaces_crlf_ready_then_reboot_same_profile(tmp_path):
    # First boot: unseen arithmetic phrasing, final output 42.
    # Second boot on the same profile root (warm restart,
    # existing stores/lock files) must reach the same end
    # state.  Bounded retry only for the port-taken race.
    for command in ("what is 19 plus 23", "what is 6 times 7"):
        for attempt in range(3):
            try:
                lines = _boot(tmp_path, command, "42")
                break
            except _PortTaken:
                if attempt == 2:
                    raise
        # Boot diagnostics survive terminate (not lost in a
        # stdio buffer): panel URL was drained live.
        assert any("JARVIS panel:" in line for line in lines)
