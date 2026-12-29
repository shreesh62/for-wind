"""Run44 holdouts: oversized payload refusal must reach the client.

Defect (Windows run44, exact 1): the body guard returned 413
from the Content-Length header without consuming the body.
Closing a socket with unread bytes queued resets the
connection on Windows while the client is still sending, so
urllib saw ConnectionResetError instead of the 413 for a
just-over-limit payload.  The guard now drains-and-discards a
bounded amount past the limit before refusing; a body far
past the drain cap is refused at once with Connection: close.

Real server subprocess + raw sockets: the final output is the
bytes the client actually receives, not an in-process status.
Voice off, dry-run on, isolated profile, no sends/payments.
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
KEY = "run44-holdout-key-not-a-real-secret-0123456789"


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("run44")
    port = _free_port()
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("JARVIS_", "FRIDAY_"))
           and not any(tag in k.upper() for tag in (
               "API_KEY", "TOKEN", "SECRET", "GROQ",
               "NVIDIA", "OPENROUTER"))}
    env.update(
        HOME=str(tmp / "home"),
        JARVIS_PROFILES_ROOT=str(tmp / "profiles"),
        JARVIS_DRY_RUN="1", FRIDAY_DRY_RUN="1",
        JARVIS_NO_SURFACE="1",
        JARVIS_DISABLE_VOICE_AUTOSTART="1",
        JARVIS_ENV_FILE=str(tmp / "nonexistent.env"),
        REMOTE_API_KEY=KEY,
        JARVIS_HOST="127.0.0.1", JARVIS_PORT=str(port),
        PYTHONDONTWRITEBYTECODE="1")
    (tmp / "home").mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [sys.executable, "-m", "friday.api.server"],
        cwd=str(ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            assert proc.poll() is None, "server exited on boot"
            try:
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/health",
                        timeout=2) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.2)
        else:
            raise AssertionError("server never became healthy")
        yield port
    finally:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.communicate(timeout=25)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=25)


def _post_oversized(port, size):
    raw = b'{"text":"' + b"x" * size + b'"}'
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/panel/command",
        data=raw, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("X-API-Key", KEY)
    try:
        with urllib.request.urlopen(request, timeout=20) as resp:
            return resp.status, resp.read().decode(
                errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")


def test_just_over_limit_payload_gets_clean_413(server):
    # The run44 shape (1.1 MB) and a larger near-cap shape:
    # the client must read the refusal, never a reset.
    for size in (1_100_000, 1_900_000):
        status, body = _post_oversized(server, size)
        assert status == 413, (size, status, body[:200])
        assert "too large" in body


def test_no_response_until_oversized_body_drained(server):
    body = b'{"text":"' + b"y" * 1_100_000 + b'"}'
    sock = socket.create_connection(("127.0.0.1", server),
                                    timeout=10)
    try:
        sock.sendall(
            (f"POST /api/panel/command HTTP/1.1\r\n"
             f"Host: 127.0.0.1:{server}\r\n"
             f"X-API-Key: {KEY}\r\n"
             "Content-Type: application/json\r\n"
             f"Content-Length: {len(body)}\r\n\r\n"
             ).encode() + body[:100_000])
        sock.settimeout(1.5)
        with pytest.raises(socket.timeout):
            sock.recv(4096)
        sock.sendall(body[100_000:])
        sock.settimeout(10)
        data = b""
        while b"\r\n\r\n" not in data:
            part = sock.recv(4096)
            assert part, "connection closed without a response"
            data += part
        assert data.startswith(b"HTTP/1.1 413"), data[:120]
    finally:
        sock.close()


def test_chunked_oversized_gets_413_not_reset(server):
    conn = http.client.HTTPConnection("127.0.0.1", server,
                                      timeout=20)
    try:
        conn.putrequest("POST", "/api/panel/command")
        conn.putheader("X-API-Key", KEY)
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Transfer-Encoding", "chunked")
        conn.endheaders()
        chunk = b'{"text":"' + b"z" * 1_100_000 + b'"}'
        for i in range(0, len(chunk), 100_000):
            part = chunk[i:i + 100_000]
            conn.send(b"%x\r\n%s\r\n" % (len(part), part))
        conn.send(b"0\r\n\r\n")
        resp = conn.getresponse()
        resp.read()
        assert resp.status == 413
    finally:
        conn.close()


def test_huge_declared_length_refused_at_once(server):
    # Far past the drain cap: refuse from the header alone,
    # without waiting for a body that may never arrive.
    sock = socket.create_connection(("127.0.0.1", server),
                                    timeout=10)
    try:
        sock.sendall(
            (f"POST /api/panel/command HTTP/1.1\r\n"
             f"Host: 127.0.0.1:{server}\r\n"
             f"X-API-Key: {KEY}\r\n"
             "Content-Type: application/json\r\n"
             "Content-Length: 50000000\r\n\r\n").encode())
        sock.settimeout(10)
        data = b""
        while b"\r\n\r\n" not in data:
            part = sock.recv(4096)
            assert part, "connection closed without a response"
            data += part
        assert data.startswith(b"HTTP/1.1 413"), data[:120]
        assert b"connection: close" in data.lower()
    finally:
        sock.close()


def test_server_healthy_and_normal_request_after(server):
    with urllib.request.urlopen(
            f"http://127.0.0.1:{server}/api/health",
            timeout=10) as resp:
        assert resp.status == 200
        assert json.loads(resp.read())["status"] == "ok"
    request = urllib.request.Request(
        f"http://127.0.0.1:{server}/api/panel/command",
        data=b'{"text":"what time is it"}', method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("X-API-Key", KEY)
    with urllib.request.urlopen(request, timeout=20) as resp:
        assert resp.status == 200
