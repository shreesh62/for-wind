"""Production E2E holdouts (lane A): real panel/API subprocess.

Not unit counts: boot `python -m friday.api.server` on an
ephemeral port with an isolated HOME/profile root, drive it
over real HTTP, and verify final end states independently
(files on disk, process exit, port freed). Voice stays off,
dry-run stays on, no sends/payments/deletes: approvals are
created and denied, commands are read-only answers.

Defects these pin (reproduced before the fix):
- immediate same-port restart refused its own port while the
  previous connections sat in TIME_WAIT (probe bind without
  SO_REUSEADDR, unlike uvicorn);
- installer dry-run passed with .env/db/log planted in the
  dist tree NSIS ships wholesale, and the build manifest
  carried no hashes to verify inputs/shipped files against;
- the server subprocess inherited JARVIS_*/FRIDAY_* from
  the pytest process, so a JARVIS_PROFILE_DIR pin leaked
  by an earlier full-suite test silently redirected the
  dry-run server to a temp store (suite26);
- the crash-recovery leg named signal.SIGKILL at the call
  site, which does not exist on Windows, so the restart
  test died with AttributeError before stopping anything
  (run32).  Hard kill is proc.kill(): SIGKILL on POSIX,
  TerminateProcess on Windows, same uncatchable death.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
KEY = "e2e-holdout-key-not-a-real-secret-0123456789"
AUTH = {"X-API-Key": KEY}


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def req(port, method, path, body=None, headers=None, raw=None,
        timeout=20):
    data = raw if raw is not None else (
        json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request,
                                    timeout=timeout) as resp:
            return resp.status, resp.read().decode(
                errors="replace"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(
            errors="replace"), dict(exc.headers)


def _isolated_env(**overrides):
    """Child env with no inherited JARVIS_*/FRIDAY_* config.

    Production semantics stay untouched: an explicit
    JARVIS_PROFILE_DIR pin beats JARVIS_PROFILES_ROOT, and
    dry-run + pin boots a throwaway temp store. That is
    correct for a daemon launch and fatal for this harness
    when the pin leaks into the pytest process (an earlier
    daemon-CLI test sets it in os.environ directly, where
    monkeypatch cannot undo it): the server then persists
    profile/kill/approval state in a temp store, never
    under tmp/profiles/default, and restart loses it. The
    same leak class covers JARVIS_ALLOW_UNAUTHENTICATED_
    LOCAL (auth negatives would pass open), CORS origins,
    CHROME_*/DESKTOP_AWARENESS/WARMUP/OVERLAY (real surface
    in a dry-run test) and every future JARVIS_* knob, so
    strip the whole namespaces and let only the explicit
    overrides below reach the child.
    """
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("JARVIS_", "FRIDAY_"))
           and not any(tag in k.upper() for tag in (
               "API_KEY", "TOKEN", "SECRET", "GROQ",
               "NVIDIA", "OPENROUTER"))}
    env.update(overrides)
    return env


class Server:
    """One real server subprocess over an isolated profile."""

    def __init__(self, tmp: Path, port: int | None = None):
        self.tmp = tmp
        self.port = port or _free_port()
        env = _isolated_env(
            HOME=str(tmp / "home"),
            JARVIS_PROFILES_ROOT=str(tmp / "profiles"),
            JARVIS_DRY_RUN="1", FRIDAY_DRY_RUN="1",
            JARVIS_NO_SURFACE="1",
            JARVIS_DISABLE_VOICE_AUTOSTART="1",
            JARVIS_ENV_FILE=str(tmp / "nonexistent.env"),
            REMOTE_API_KEY=KEY,
            JARVIS_HOST="127.0.0.1",
            JARVIS_PORT=str(self.port),
            PYTHONDONTWRITEBYTECODE="1",
            FRIDAY_STATE_DIR=str(tmp / "friday-state"),
            FRIDAY_REQUIRE_REAL_CHROME="0",
            XDG_DATA_HOME=str(tmp / "xdg-data"),
            XDG_CONFIG_HOME=str(tmp / "xdg-config"),
            XDG_CACHE_HOME=str(tmp / "xdg-cache"))
        (tmp / "home").mkdir(parents=True, exist_ok=True)
        self.env = env
        self.proc = None
        self.boot_s = None

    def start(self, timeout=90):
        started = time.time()
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "friday.api.server"],
            cwd=str(ROOT), env=self.env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace")
        while time.time() - started < timeout:
            if self.proc.poll() is not None:
                break
            try:
                status, body, _ = req(
                    self.port, "GET", "/api/health", timeout=2)
            except Exception:
                status, body = None, ""
            if status == 200:
                self.boot_s = time.time() - started
                return json.loads(body)
            time.sleep(0.2)
        out = self.stop()[1]
        raise AssertionError(
            f"server did not become healthy on {self.port}: "
            f"{out[-2000:]}")

    def stop(self, hard=False):
        # hard=True is the crash leg: proc.kill() is SIGKILL
        # on POSIX and TerminateProcess on Windows.  Naming
        # signal.SIGKILL here (or at the call site) raises
        # AttributeError on Windows before anything stops.
        if self.proc is None:
            return None, ""
        if self.proc.poll() is None:
            if hard:
                self.proc.kill()
            else:
                self.proc.terminate()
        try:
            out, _ = self.proc.communicate(timeout=25)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            out, _ = self.proc.communicate(timeout=25)
        return self.proc.returncode, out or ""

    def profile_dir(self) -> Path:
        return self.tmp / "profiles" / "default"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    srv = Server(tmp_path_factory.mktemp("prod-e2e-a"))
    health = srv.start()
    assert health["status"] == "ok", health
    yield srv
    srv.stop()
    # Independent end state: nothing accepts on the port now.
    sock = socket.socket()
    sock.settimeout(2)
    with pytest.raises(OSError):
        sock.connect(("127.0.0.1", srv.port))
    sock.close()


def test_health_status_and_panel_html(server):
    status, body, headers = req(server.port, "GET", "/api/health")
    assert status == 200
    health = json.loads(body)
    assert health["status"] == "ok" and health["degraded"] is False
    lowered = {k.lower(): v for k, v in headers.items()}
    assert lowered.get("x-content-type-options") == "nosniff"
    status, body, _ = req(server.port, "GET", "/api/status",
                          headers=AUTH)
    assert status == 200
    payload = json.loads(body)
    assert payload["online"] is True and payload["mode"] == "idle"
    status, body, _ = req(server.port, "GET", "/panel")
    assert status == 200 and "<title>Jarvis</title>" in body


def test_auth_and_csrf_negatives(server):
    for headers in (None, {"X-API-Key": "wrong"},
                    {"X-API-Key": ""}):
        status, _, _ = req(server.port, "GET", "/api/status",
                           headers=headers)
        assert status == 401
    # Cross-origin / cross-site state change refused even with
    # a valid key, and the kill switch must NOT have tripped.
    status, _, _ = req(server.port, "POST", "/api/panel/kill",
                       {}, dict(AUTH,
                                Origin="https://evil.example"))
    assert status == 403
    status, _, _ = req(
        server.port, "POST", "/api/panel/kill", {},
        dict(AUTH, **{"Sec-Fetch-Site": "cross-site"}))
    assert status == 403
    status, body, _ = req(server.port, "GET", "/api/health")
    assert json.loads(body)["status"] == "ok"


def test_malformed_and_oversized_payloads(server):
    cases = [
        (b"{not json", 422),
        (b'{"enabled":true,"enabled":false}', 422),  # dup keys
        (b'{"toggle":"files","action":"x","amount":NaN}', 422),
        (b'{"text":"' + b"x" * 1_100_000 + b'"}', 413),
    ]
    for raw, want in cases:
        path = ("/api/panel/command" if len(raw) > 1000
                else "/api/panel/toggles/files")
        status, _, _ = req(server.port, "POST", path, raw=raw,
                           headers=AUTH)
        assert status == want, (raw[:40], status)
    # Chunked upload without Content-Length is capped too.
    conn = http.client.HTTPConnection(
        "127.0.0.1", server.port, timeout=20)
    conn.putrequest("POST", "/api/panel/command")
    conn.putheader("X-API-Key", KEY)
    conn.putheader("Content-Type", "application/json")
    conn.putheader("Transfer-Encoding", "chunked")
    conn.endheaders()
    chunk = b'{"text":"' + b"y" * 1_100_000 + b'"}'
    try:
        for i in range(0, len(chunk), 100_000):
            part = chunk[i:i + 100_000]
            conn.send(b"%x\r\n%s\r\n" % (len(part), part))
        conn.send(b"0\r\n\r\n")
        resp = conn.getresponse()
        resp.read()
        assert resp.status == 413
    except (BrokenPipeError, ConnectionResetError):
        pass  # server refused mid-stream: also a hard cap
    finally:
        conn.close()
    status, body, _ = req(server.port, "GET", "/api/health")
    assert status == 200 and json.loads(body)["status"] == "ok"


def test_command_dry_run_and_voice_off_floor(server):
    status, body, _ = req(
        server.port, "POST", "/api/panel/command",
        {"text": "what time is it"}, AUTH)
    assert status == 200
    payload = json.loads(body)
    assert payload["status"] == "done" and payload["answer"]
    status, body, _ = req(server.port, "POST", "/api/command",
                          {"text": "what time is it"}, AUTH)
    assert status == 200 and json.loads(body)["ok"] is True
    # No preset may open the microphone.
    status, body, _ = req(server.port, "POST", "/api/panel/preset",
                          {"preset": "limitless"}, AUTH)
    assert status == 200
    toggles = {t["key"]: t for t in json.loads(body)["toggles"]}
    assert toggles["voice_listening"]["level"] == 0
    assert toggles["voice_listening"]["enabled"] is False
    assert toggles["shopping_payments"]["level"] == 1  # ASK floor
    status, _, _ = req(server.port, "POST",
                       "/api/panel/voice/start", {}, AUTH)
    assert status == 409
    status, body, _ = req(server.port, "GET", "/api/panel/voice",
                          headers=AUTH)
    assert json.loads(body)["voice"]["enabled"] is False
    status, _, _ = req(server.port, "POST", "/api/panel/orb",
                       {"state": "listening"}, AUTH)
    assert status == 409  # orb must not claim a live mic


def test_toggles_and_concurrent_requests(server):
    status, _, _ = req(server.port, "POST",
                       "/api/panel/toggles/nope",
                       {"enabled": True}, AUTH)
    assert status == 404
    status, _, _ = req(server.port, "POST",
                       "/api/panel/toggles/files",
                       {"enabled": True, "level": 2}, AUTH)
    assert status == 422
    status, _, _ = req(server.port, "POST",
                       "/api/panel/toggles/files",
                       {"enabled": "yes"}, AUTH)
    assert status == 422

    def toggle(name):
        return req(server.port, "POST",
                   f"/api/panel/toggles/{name}",
                   {"level": 2}, AUTH)[0]

    names = ["browser", "email", "files", "messaging"] * 4
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        assert list(pool.map(toggle, names)) == [200] * 16
    with concurrent.futures.ThreadPoolExecutor(16) as pool:
        codes = list(pool.map(
            lambda _i: req(server.port, "GET",
                           "/api/health")[0], range(32)))
    assert codes == [200] * 32
    status, body, _ = req(server.port, "GET",
                          "/api/panel/profile", headers=AUTH)
    toggles = {t["key"]: t["level"]
               for t in json.loads(body)["toggles"]}
    for name in ("browser", "email", "files", "messaging"):
        assert toggles[name] == 2
    # Persisted on disk, not just in memory.
    profile_toml = (server.profile_dir()
                    / "profile.toml").read_text(encoding="utf-8")
    assert "browser" in profile_toml


def test_approvals_create_and_concurrent_decide(server):
    status, body, _ = req(
        server.port, "POST", "/api/panel/approvals",
        {"toggle": "shopping_payments",
         "action": "pay for a holdout item", "amount": 5}, AUTH)
    assert status == 200
    payload = json.loads(body)
    assert payload["decision"]["needs_approval"] is True
    approval_id = payload["approval"]["id"]
    assert payload["persisted"] is True

    def decide(_i):
        return req(server.port, "POST",
                   f"/api/panel/approvals/{approval_id}/decide",
                   {"decision": "deny"}, AUTH)[0]

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(decide, range(8)))
    assert codes.count(200) == 1, codes  # exactly one decider
    status, body, _ = req(server.port, "GET",
                          "/api/panel/approvals", headers=AUTH)
    assert json.loads(body)["total"] == 0


def test_pause_kill_and_reset(server):
    status, body, _ = req(server.port, "POST",
                          "/api/panel/daemon/pause", {}, AUTH)
    assert status == 200
    assert json.loads(body)["daemon"]["paused"] is True
    status, body, _ = req(server.port, "GET", "/api/health")
    assert json.loads(body)["status"] == "paused"
    # An allowed-by-rule verdict is a licence to execute now;
    # under pause it must not be handed out.
    status, _, _ = req(server.port, "POST",
                       "/api/panel/approvals",
                       {"toggle": "files",
                        "action": "read a file"}, AUTH)
    assert status == 409
    status, _, _ = req(server.port, "POST",
                       "/api/panel/daemon/resume", {}, AUTH)
    assert status == 200
    status, body, _ = req(server.port, "POST",
                          "/api/panel/kill", {}, AUTH)
    assert status == 200 and json.loads(body)["killed"] is True
    status, body, _ = req(server.port, "GET", "/api/health")
    health = json.loads(body)
    assert health["status"] == "killed"
    assert health["degraded"] is True
    assert (server.profile_dir()
            / "kill-switch.state").exists()
    status, _, _ = req(server.port, "POST",
                       "/api/panel/approvals",
                       {"toggle": "shopping_payments",
                        "action": "pay x", "amount": 1}, AUTH)
    assert status == 409
    status, body, _ = req(server.port, "POST",
                          "/api/panel/kill/reset", {}, AUTH)
    assert status == 200 and json.loads(body)["killed"] is False
    status, body, _ = req(server.port, "GET", "/api/health")
    assert json.loads(body)["status"] == "ok"


def test_port_collision_live_listener(server):
    # A second process on the live port fails fast and clean;
    # the first server is untouched.
    other = Server(server.tmp, port=server.port)
    proc = subprocess.Popen(
        [sys.executable, "-m", "friday.api.server"],
        cwd=str(ROOT), env=other.env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    out, _ = proc.communicate(timeout=60)
    assert proc.returncode == 2, out[-1000:]
    assert "already in use" in out
    status, body, _ = req(server.port, "GET", "/api/health")
    assert status == 200 and json.loads(body)["status"] == "ok"


def test_restart_same_port_persistence_and_corruption(tmp_path):
    srv = Server(tmp_path)
    srv.start()
    port = srv.port
    status, _, _ = req(port, "POST", "/api/panel/toggles/coding",
                       {"enabled": False}, AUTH)
    assert status == 200
    status, body, _ = req(
        port, "POST", "/api/panel/approvals",
        {"toggle": "shopping_payments",
         "action": "pay restart item", "amount": 7}, AUTH)
    approval_id = json.loads(body)["approval"]["id"]
    status, _, _ = req(port, "POST", "/api/panel/kill", {}, AUTH)
    assert status == 200
    for _ in range(5):  # leave TIME_WAIT sockets behind
        req(port, "GET", "/api/health")
    srv.stop()

    # Immediate restart on the SAME port: TIME_WAIT from the
    # previous process must not read as "port in use", and
    # kill/toggle/approval state must survive.
    srv2 = Server(tmp_path, port=port)
    health = srv2.start()
    assert health["status"] == "killed", health
    status, body, _ = req(port, "GET", "/api/panel/profile",
                          headers=AUTH)
    toggles = {t["key"]: t["level"]
               for t in json.loads(body)["toggles"]}
    assert toggles["coding"] == 0
    assert toggles["voice_listening"] == 0
    status, body, _ = req(port, "GET", "/api/panel/approvals",
                          headers=AUTH)
    pending = json.loads(body)["approvals"]
    assert [a["id"] for a in pending] == [approval_id]
    status, _, _ = req(port, "POST", "/api/panel/kill/reset",
                       {}, AUTH)
    assert status == 200
    # Hard kill mid-flight (SIGKILL/TerminateProcess):
    # process dies, next boot recovers the stale daemon
    # lock instead of wedging.
    srv2.stop(hard=True)
    srv3 = Server(tmp_path)
    health = srv3.start()
    if health["status"] != "ok":
        # Name the degraded reason in the failure (run33:
        # health alone could not say whether the daemon
        # lock, a quarantine notice or a tick error did it).
        _s, daemon_body, _h = req(
            srv3.port, "GET", "/api/panel/daemon",
            headers=AUTH)
        raise AssertionError(
            f"restart health {health}; daemon {daemon_body}")
    srv3.stop()

    # Corrupt profile + corrupt memory db: boot degraded and
    # honest, quarantine the evidence, never claim ok.
    profile_dir = tmp_path / "profiles" / "default"
    (profile_dir / "profile.toml").write_text(
        "this is [not toml", encoding="utf-8")
    db = profile_dir / "memory" / "memory.db"
    if db.exists():
        db.write_bytes(b"GARBAGE" * 1000)
        for suffix in ("-wal", "-shm"):
            Path(str(db) + suffix).unlink(missing_ok=True)
    srv4 = Server(tmp_path)
    health = srv4.start()
    assert health["status"] in ("degraded", "unknown"), health
    assert health["degraded"] is True
    assert list(profile_dir.glob("profile.toml.corrupt-*"))
    status, body, _ = req(srv4.port, "POST",
                          "/api/panel/command",
                          {"text": "what time is it"}, AUTH)
    assert status == 200  # read-only lane still answers
    srv4.stop()


def test_server_env_isolated_from_leaked_profile_pin(
        tmp_path, monkeypatch):
    # Suite26: a pin leaked into the pytest process (daemon
    # CLI sets JARVIS_PROFILE_DIR in os.environ directly)
    # reached this harness's subprocess, where dry-run + pin
    # boots a temp store: profile.toml/kill-switch.state
    # never landed under tmp/profiles/default and a same-
    # port restart came back "ok" instead of "killed".
    # Production pin-wins semantics are unchanged; the
    # harness must simply never inherit the pin (or the
    # unauthenticated-local opt-in) from its parent env.
    leaked = tmp_path / "leaked" / "default"
    leaked.mkdir(parents=True)
    (leaked / "profile.toml").write_text(
        'user_name = "Leaked"\n', encoding="utf-8")
    monkeypatch.setenv("JARVIS_PROFILE_DIR", str(leaked))
    monkeypatch.setenv("FRIDAY_PROFILE_DIR", str(leaked))
    monkeypatch.setenv("JARVIS_PROFILES_ROOT",
                       str(tmp_path / "leaked"))
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL",
                       "1")
    srv = Server(tmp_path / "srv")
    assert "JARVIS_PROFILE_DIR" not in srv.env
    assert "FRIDAY_PROFILE_DIR" not in srv.env
    assert "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL" not in srv.env
    assert srv.env["JARVIS_PROFILES_ROOT"] == str(
        tmp_path / "srv" / "profiles")
    health = srv.start()
    try:
        assert health["status"] == "ok", health
        # Unauth opt-in did not leak: auth still enforced.
        status, _, _ = req(srv.port, "GET", "/api/status")
        assert status == 401
        status, _, _ = req(srv.port, "POST",
                           "/api/panel/toggles/files",
                           {"level": 2}, AUTH)
        assert status == 200
        # Persisted under THIS harness's profile root, not
        # the leaked pin and not a throwaway temp store.
        profile_toml = (srv.profile_dir()
                        / "profile.toml").read_text(encoding="utf-8")
        assert "files" in profile_toml
        assert "Leaked" not in profile_toml
    finally:
        srv.stop()


def test_installer_dry_run_manifest_and_dist_gate():
    dist = ROOT / "dist"
    if dist.exists():
        pytest.skip("dist/ exists in this tree; not clobbering")
    env = _isolated_env(FRIDAY_DRY_RUN="1", JARVIS_DRY_RUN="1")

    def dry_run(*extra):
        return subprocess.run(
            [sys.executable, "scripts/build_installer.py",
             "--dry-run", *extra],
            cwd=str(ROOT), env=env, capture_output=True,
            text=True, timeout=300, encoding="utf-8",
            errors="replace")

    result = dry_run()
    assert result.returncode == 0, result.stdout[-2000:]
    manifest = json.loads(
        (ROOT / "packaging" / "build-manifest.json")
        .read_text(encoding="utf-8"))
    assert manifest["ok"] is True
    # Honest not-ready warnings, never silent passes.
    warnings = " ".join(manifest["warnings"]).lower()
    assert "unsigned" in warnings
    assert "updater pubkey is a placeholder" in warnings
    assert manifest["distribution_ok"] is False
    # Manifest hashes verify independently against the tree.
    hashes = manifest["input_sha256"]
    assert hashes, "manifest carries no input hashes"
    for rel, digest in hashes.items():
        actual = hashlib.sha256(
            (ROOT / rel).read_bytes()).hexdigest()
        assert actual == digest, rel
    # Strict/distribution gates fail while warnings remain.
    assert dry_run("--strict-release").returncode != 0
    assert dry_run("--for-distribution").returncode != 0

    # Planted runtime/secret files in the shipped dist tree
    # fail the dry run by name; contents never leak.
    sidecar = dist / "jarvis-daemon"
    (sidecar / "sub").mkdir(parents=True)
    (sidecar / ".env").write_text(
        "REMOTE_API_KEY=fake-planted-value\n",
        encoding="utf-8")
    (sidecar / "memory.db").write_bytes(b"db")
    (sidecar / "sub" / "daemon.log").write_text(
        "log", encoding="utf-8")
    (sidecar / "jarvis-daemon.exe").write_bytes(b"MZ-fake")
    try:
        result = dry_run()
        assert result.returncode != 0
        assert "fake-planted-value" not in result.stdout
        manifest = json.loads(
            (ROOT / "packaging"
             / "build-manifest.json").read_text(encoding="utf-8"))
        assert manifest["ok"] is False
        failed = [c for c in manifest["checks"] if not c["ok"]]
        assert any("dist" in c["check"] for c in failed), failed
        assert manifest["dist_sha256"]["jarvis-daemon.exe"] == \
            hashlib.sha256(b"MZ-fake").hexdigest()
        assert not any(".env" in name or name.endswith(".db")
                       for name in manifest["dist_sha256"])
    finally:
        shutil.rmtree(dist)
    # Clean tree passes again (end state restored).
    assert dry_run().returncode == 0
