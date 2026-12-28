"""Boot/warmup contention holdouts (real subprocess).

Defect reproduced before fix: warmup spawned at PanelState
construction start; its imports/regex compiles held the
GIL/import locks while construction + kernel/app wiring
queued behind it.  Real server boot-to-healthy measured
16.3s/18.6s/40.4s on the shared VM; after deferring the
spawn until the app is built: 4.8s/5.7s/6.1s.  A real first
command must also preempt warmup between shapes, bounded so
warmup still finishes under continuous foreground work.

Run32 coldboot: warmup now spawns in the app lifespan
(after bind), boot stdout is line-buffered so the READY
line is observable through a pipe, and the first command
asserts final-output semantics (arithmetic answer 42),
not just a truthy payload.  Budgets unchanged.
"""
from __future__ import annotations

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

ROOT = Path(__file__).resolve().parents[2]
KEY = "boot-holdout-key-not-a-real-secret-0123456789"


def test_foreground_yield_is_bounded():
    from friday import warmup
    warmup.note_foreground_activity()
    slept = []
    start = time.monotonic()
    # Fake sleep that never advances quiet window by itself:
    # yield must still return at its cap, not hang warmup.
    warmup._yield_to_foreground(
        lambda s: (slept.append(s), time.sleep(0.001),
                   warmup.note_foreground_activity()))
    assert time.monotonic() - start < 5.0
    assert slept  # it did yield


def test_no_yield_when_foreground_quiet():
    from friday import warmup
    warmup._foreground_at = 0.0
    slept = []
    warmup._yield_to_foreground(slept.append)
    assert slept == []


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


def _boot_once(tmp_path):
    port = _free_port()
    env = dict(
        os.environ,
        JARVIS_PROFILES_ROOT=str(tmp_path / "profiles"),
        JARVIS_DRY_RUN="1", FRIDAY_DRY_RUN="1",
        JARVIS_NO_SURFACE="1",
        JARVIS_ENV_FILE=str(tmp_path / "nonexistent.env"),
        JARVIS_HOST="127.0.0.1", JARVIS_PORT=str(port),
        REMOTE_API_KEY=KEY)
    for name in list(env):
        if "NVIDIA" in name or "OPENROUTER" in name:
            del env[name]
    started = time.perf_counter()
    proc = subprocess.Popen(
        [sys.executable, "-m", "friday.api.server"], cwd=ROOT,
        env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        errors="replace")
    # Drain stdout continuously: an undrained pipe fills on
    # a verbose Windows boot and the server blocks writing
    # boot lines before it ever binds.  The drained lines
    # also prove READY semantics through a pipe.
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
                    # The free-port probe cannot reserve the
                    # port across the seconds-long app build;
                    # another process taking it meanwhile is
                    # a harness race, not a boot defect.
                    raise _PortTaken(output)
                raise AssertionError(
                    "server exited early: " + output)
            try:
                status, body = _req(port, "GET", "/api/health")
                if status == 200:
                    assert json.loads(body)["status"] == "ok"
                    healthy_s = time.perf_counter() - started
                    break
            except Exception:
                pass
            time.sleep(0.05)
        assert healthy_s is not None, "never became healthy"
        # Pre-fix boots measured 16-40s here; generous bound
        # for loaded CI while still catching the regression.
        assert healthy_s < 30.0, healthy_s
        # READY line observable through the pipe by the time
        # health answers (line-buffered boot stdout).
        deadline = time.perf_counter() + 5
        while time.perf_counter() < deadline and not any(
                "API: ready" in line for line in lines):
            time.sleep(0.02)
        assert any("API: ready" in line for line in lines), lines
        # First real command lands inside the warmup window:
        # final output must be the real answer, not an error
        # or a truthy placeholder payload.
        cmd_started = time.perf_counter()
        status, body = _req(
            port, "POST", "/api/panel/command",
            {"text": "what is 12 plus 30"})
        assert status == 200, body
        assert time.perf_counter() - cmd_started < 20.0
        payload = json.loads(body)
        assert payload.get("status") == "done", body
        assert "42" in str(payload.get("answer") or ""), body
        status, body = _req(port, "GET", "/panel")
        assert status == 200 and len(body) > 1000
        status, body = _req(port, "GET", "/api/status")
        assert status == 200, body
        assert json.loads(body)["online"] is True
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=15)
        drainer.join(timeout=5)


def test_real_boot_healthy_then_first_command(tmp_path):
    # Bounded retry only for the port-taken race above;
    # every attempt carries the full assertions/budgets.
    for attempt in range(3):
        try:
            _boot_once(tmp_path / f"attempt{attempt}")
            return
        except _PortTaken:
            if attempt == 2:
                raise
