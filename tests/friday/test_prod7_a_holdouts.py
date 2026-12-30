"""prod7-a holdouts: production final-output audit lane A
(boot/state), base d7ab2f88.

Reproduced first on the base, final end states only. The
owner + degraded second instance share one profile, and
prod6 serialised panel inbox/profile/conversation/memory;
the remaining whole-file state stores still saved their
boot snapshot over the other instance:

(1) Routines: a stale instance recording an unrelated
    routine resurrected an invalidated routine as valid
    (replay of a layout already proven broken) and erased
    newly learned routines. Mutations/reads now refresh
    from disk under the interprocess lock.
(2) Credential index: a stale instance storing another
    login resurrected a deleted credential handle and
    reset recorded lockout attempts. Saves now three-way
    merge against the loaded baseline (deletions win,
    concurrent lockouts keep the stronger lock), and
    reads refresh so a deleted/locked credential is seen.
(3) Router state: observing one route in the second
    instance erased the owner's breaker quarantine of
    another (dead/key-invalid route retried), and testing
    one provider erased another's green, while a stale
    persist could resurrect green onto a deleted key.
    Both files now merge the same way.
(4) Active profile: saving the booted profile checked
    then set the pointer, so a switch in another instance
    landing between was silently undone and the next
    restart booted the wrong person. Claim is atomic.
(5) First-run setup: two concurrent setup runs each
    generated a different panel key and the later write
    invalidated the first run's key. Setup now serialises
    and keeps the first real key.

Plus a real subprocess boot: owner health ok, second
instance degraded, restart ok. Synthetic tmp data only;
voice off, no surface, no PC, no sends, no real secrets.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _child_env(tmp_path, **overrides):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("JARVIS_", "FRIDAY_"))
           and not any(tag in k.upper() for tag in (
               "API_KEY", "TOKEN", "SECRET", "GROQ",
               "NVIDIA", "OPENROUTER"))}
    env.update(
        HOME=str(tmp_path / "home"),
        JARVIS_PROFILES_ROOT=str(tmp_path / "profiles"),
        JARVIS_NO_SURFACE="1",
        JARVIS_DISABLE_VOICE_AUTOSTART="1",
        JARVIS_ENV_FILE=str(tmp_path / "nonexistent.env"),
        PYTHONDONTWRITEBYTECODE="1",
        FRIDAY_STATE_DIR=str(tmp_path / "state"),
        FRIDAY_REQUIRE_REAL_CHROME="0",
        ROOT=str(ROOT))
    env.update(overrides)
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    return env


def _spawn(tmp_path, code, *args):
    return subprocess.Popen(
        [sys.executable, "-c", code, *args],
        cwd=str(ROOT), env=_child_env(tmp_path),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")


def _finish(proc, timeout=180):
    out, _ = proc.communicate(timeout=timeout)
    assert proc.returncode == 0, out
    return out


# ---------------------------------------------------------- routines
def _step():
    from friday.human.routines import RoutineStep
    return [RoutineStep(action="open", target="app")]


def test_invalidated_routine_never_resurrects(tmp_path):
    from friday.human.routines import RoutineStore
    owner = RoutineStore(tmp_path)
    owner.record("open mail", "browser", _step())
    stale = RoutineStore(tmp_path)
    owner.invalidate("open mail")
    # Stale instance neither replays it nor resurrects it
    # by recording something unrelated.
    assert stale.get("open mail") is None
    stale.record("open notes", "browser", _step())
    fresh = RoutineStore(tmp_path)
    assert [(r.goal_key, r.valid) for r in fresh.list()] == [
        ("open mail", False), ("open notes", True)]
    # Failure marks from one instance survive the other's
    # unrelated record, including the two-failure invalid.
    owner.record("open chat", "browser", _step())
    stale.mark("open chat", success=False)
    owner.mark("open chat", success=False)
    stale.record("open files", "files", _step())
    chat = next(r for r in RoutineStore(tmp_path).list()
                if r.goal_key == "open chat")
    assert chat.valid is False and chat.failures == 2


_ROUTINE_CHILD = r"""
import os, sys
sys.path.insert(0, os.environ["ROOT"])
from pathlib import Path
from friday.human.routines import RoutineStore, RoutineStep
store = RoutineStore(Path(sys.argv[1]))
for i in range(15):
    store.record(f"goal {sys.argv[2]} {i}", "browser",
                 [RoutineStep(action="open", target="app")])
print("done", sys.argv[2])
"""


def test_routines_concurrent_processes_all_land(tmp_path):
    procs = [_spawn(tmp_path, _ROUTINE_CHILD,
                    str(tmp_path), tag)
             for tag in ("alpha", "beta")]
    for proc in procs:
        _finish(proc)
    from friday.human.routines import RoutineStore
    goals = [r.goal_key for r in RoutineStore(tmp_path).list()]
    assert len(goals) == 30
    assert sum(g.startswith("goal alpha") for g in goals) == 15
    assert sum(g.startswith("goal beta") for g in goals) == 15


# ---------------------------------------------------------- credentials
def _broker(index):
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    broker = CredentialBroker(
        Profile(user_name="t"), backend=InMemoryBackend())
    broker.attach_index(index)
    return broker


def test_deleted_credential_and_lockout_survive_stale_save(
        tmp_path):
    index = tmp_path / "credentials-index.json"
    owner = _broker(index)
    handle = owner.store(
        "example.com", "user1", "synthetic-pass-1",
        origin="https://example.com")
    stale = _broker(index)
    # Lockout recorded by the owner is seen by the stale
    # instance and not reset by its unrelated store.
    owner.record_auth_result(handle, False)
    owner.record_auth_result(handle, False)
    assert stale.locked_seconds(handle) > 0
    stale.store("other.example", "user2", "synthetic-pass-2",
                origin="https://other.example")
    data = json.loads(index.read_text(encoding="utf-8"))
    assert data["attempts"][handle.id]["failures"] == 2
    # Deletion by the owner is final: the stale instance
    # sees it gone and its next save cannot resurrect it.
    assert owner.delete(handle) is True
    assert stale.find("example.com", "user1") is None
    stale.store("third.example", "user3", "synthetic-pass-3",
                origin="https://third.example")
    data = json.loads(index.read_text(encoding="utf-8"))
    assert sorted(h["service"] for h in data["handles"]) == [
        "other.example", "third.example"]
    assert handle.id not in data["attempts"]
    # Neighbour: success still clears a lockout when no
    # other instance changed it concurrently.
    kept = stale.find("other.example", "user2")
    stale.record_auth_result(kept, False)
    assert stale.locked_seconds(kept) > 0
    stale.record_auth_result(kept, True)
    assert stale.locked_seconds(kept) == 0
    data = json.loads(index.read_text(encoding="utf-8"))
    assert kept.id not in data["attempts"]


_CRED_CHILD = r"""
import os, sys
sys.path.insert(0, os.environ["ROOT"])
from friday.profile.credentials import (
    CredentialBroker, InMemoryBackend)
from friday.profile.model import Profile
broker = CredentialBroker(
    Profile(user_name="t"), backend=InMemoryBackend())
broker.attach_index(sys.argv[1])
for i in range(10):
    broker.store(f"{sys.argv[2]}-{i}.example", "user",
                 "synthetic-pass-x",
                 origin=f"https://{sys.argv[2]}-{i}.example")
print("done", sys.argv[2])
"""


def test_credential_index_concurrent_processes_all_land(
        tmp_path):
    index = tmp_path / "credentials-index.json"
    procs = [_spawn(tmp_path, _CRED_CHILD, str(index), tag)
             for tag in ("alpha", "beta")]
    for proc in procs:
        _finish(proc)
    data = json.loads(index.read_text(encoding="utf-8"))
    services = [h["service"] for h in data["handles"]]
    assert len(services) == 20
    assert sum(s.startswith("alpha-") for s in services) == 10
    assert sum(s.startswith("beta-") for s in services) == 10


# ---------------------------------------------------------- router state
def test_breaker_quarantine_survives_other_instance(tmp_path):
    from friday.router.quota import HealthStore
    path = tmp_path / "router-health.json"
    owner = HealthStore(path)
    stale = HealthStore(path)
    owner.observe("nvidia", "model-a", ok=False,
                  latency_s=0.1, error_kind="key_invalid")
    # The stale instance sees the quarantine before routing
    # and its own observation cannot erase it.
    assert stale.breaker("nvidia", "model-a") \
        .disabled_reason == "key_invalid"
    stale.observe("openrouter", "model-b", ok=False,
                  latency_s=0.1, error_kind="rate_limited",
                  retry_after_s=3600)
    fresh = HealthStore(path)
    assert fresh.breaker("nvidia", "model-a") \
        .disabled_reason == "key_invalid"
    assert fresh.breaker("openrouter", "model-b") \
        .disabled_reason == "rate_limited"
    # A success observation from a stale instance does not
    # clear a permanent quarantine; an explicit provider
    # reset (key changed) from that instance does, and
    # only for that provider.
    stale.observe("nvidia", "model-a", ok=True, latency_s=0.1)
    assert HealthStore(path).breaker("nvidia", "model-a") \
        .disabled_reason == "key_invalid"
    stale.reset_provider("nvidia")
    fresh = HealthStore(path)
    assert fresh.breaker("nvidia", "model-a") \
        .disabled_reason == ""
    assert fresh.breaker("openrouter", "model-b") \
        .disabled_reason == "rate_limited"


class _ProbeTransport:
    """Models page scripted per provider seed; chat ok."""

    def __init__(self, pages):
        self.pages = list(pages)

    def __call__(self, method, url, headers, payload, timeout):
        from friday.router.adapter import TransportResponse
        if method == "GET":
            status, body = self.pages.pop(0)
            return TransportResponse(status, {}, body)
        if payload and payload.get("tools"):
            return TransportResponse(200, {}, {"choices": [
                {"message": {"content": "", "tool_calls": [
                    {"function": {"name": "ping",
                                  "arguments":
                                      '{"ok": true}'}}]}}]})
        return TransportResponse(200, {}, {"choices": [
            {"message": {"content": "ok"}}]})


def _vault(tmp_path, backend, transport):
    from friday.profile.credentials import CredentialBroker
    from friday.profile.model import Profile
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    broker = CredentialBroker(
        Profile(user_name="t"), backend=backend)
    broker.attach_index(tmp_path / "credentials-index.json")
    return KeyVault(
        ProviderRegistry(), broker, transport,
        state_path=tmp_path / "provider-status.json")


def test_provider_green_survives_and_deleted_key_stays_gone(
        tmp_path):
    from friday.profile.credentials import InMemoryBackend
    backend = InMemoryBackend()
    seed = "gemma-4-31B-it"  # sambanova executor seed
    owner = _vault(tmp_path, backend, _ProbeTransport([
        (200, {"data": [{"id": seed}]})]))
    stale = _vault(tmp_path, backend, _ProbeTransport([
        (401, {"error": "nope"})]))
    owner.store_key("sambanova", "fake-test-key-1234567890")
    assert owner.test_key("sambanova").state == "green"
    # Stale instance tests another provider (red): the
    # owner's green must survive its persist, and the
    # stale instance then reports the green truthfully.
    stale.store_key("gemini", "fake-test-key-1234567890")
    assert stale.test_key("gemini").state == "red"
    rows = json.loads(
        (tmp_path / "provider-status.json").read_text(
            encoding="utf-8"))
    assert rows["sambanova"]["state"] == "green"
    assert rows["gemini"]["state"] == "red"
    assert stale.status("sambanova").state == "green"
    # Deleting the key removes its green for good: a stale
    # persist for an unrelated provider cannot resurrect it.
    assert owner.delete_key("sambanova") is True
    stale.store_key("openrouter",
                    "sk-or-v1-" + "a" * 40)
    rows = json.loads(
        (tmp_path / "provider-status.json").read_text(
            encoding="utf-8"))
    assert "sambanova" not in rows
    assert rows["gemini"]["state"] == "red"
    assert stale.status("sambanova").state != "green"


# ---------------------------------------------------------- active profile
def test_stale_save_claim_never_undoes_switch(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="alice"))
    store.create(Profile(user_name="bob"), make_active=False)
    assert store.active_profile() == "alice"
    # Explicit switch in another instance, then the booted
    # profile's unrelated save claims: switch stands.
    ProfileStore(tmp_path).set_active("bob")
    assert store.claim_active("alice") is False
    assert ProfileStore(tmp_path).active_profile() == "bob"
    # Claim still works when unset or already pointing here.
    assert store.claim_active("bob") is True
    (tmp_path / "active-profile.txt").unlink()
    assert store.claim_active("alice") is True
    assert ProfileStore(tmp_path).active_profile() == "alice"


_CLAIM_CHILD = r"""
import os, sys
sys.path.insert(0, os.environ["ROOT"])
from pathlib import Path
from friday.profile.store import ProfileStore
print(ProfileStore(Path(sys.argv[1])).claim_active(sys.argv[2]))
"""


def test_concurrent_first_claims_exactly_one_wins(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="alice"), make_active=False)
    store.create(Profile(user_name="bob"), make_active=False)
    procs = [_spawn(tmp_path, _CLAIM_CHILD, str(tmp_path), name)
             for name in ("alice", "bob")]
    results = sorted(_finish(p).strip() for p in procs)
    assert results == ["False", "True"]
    assert ProfileStore(tmp_path).active_profile() in (
        "alice", "bob")


# ---------------------------------------------------------- first-run setup
_SETUP_CHILD = r"""
import importlib.util, os, sys
sys.path.insert(0, os.environ["ROOT"])
from pathlib import Path
spec = importlib.util.spec_from_file_location(
    "first_run_child", Path(os.environ["ROOT"])
    / "packaging" / "first_run.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.ROOT = Path(sys.argv[1])
env = mod.ensure_env()
print("prompt", mod.prompt_keys(env, interactive=False))
"""


def test_concurrent_setup_keeps_one_panel_key(tmp_path):
    (tmp_path / ".env.example").write_text(
        "REMOTE_API_KEY=change-me\nFRIDAY_SEARCH_ENGINE=google\n",
        encoding="utf-8")
    procs = [_spawn(tmp_path, _SETUP_CHILD, str(tmp_path))
             for _ in range(2)]
    outputs = [_finish(p) for p in procs]
    # Exactly one run generated the key; the other kept it
    # instead of silently rotating it.
    assert sum("Generated REMOTE_API_KEY" in o
               for o in outputs) == 1, outputs
    assert all("prompt True" in o for o in outputs)
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "FRIDAY_SEARCH_ENGINE=google" in text
    keys = [line for line in text.splitlines()
            if line.startswith("REMOTE_API_KEY=")]
    assert len(keys) == 1 and len(keys[0]) > 30
    assert "change-me" not in text


_SET_ENV_CHILD = r"""
import importlib.util, os, sys
sys.path.insert(0, os.environ["ROOT"])
from pathlib import Path
spec = importlib.util.spec_from_file_location(
    "first_run_child", Path(os.environ["ROOT"])
    / "packaging" / "first_run.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
env = Path(sys.argv[1])
for i in range(10):
    mod._set_env_value(env, f"KEY_{sys.argv[2]}_{i}", "value")
print("done")
"""


def test_concurrent_env_edits_all_land(tmp_path):
    env = tmp_path / ".env"
    env.write_text("BASE=keep\n", encoding="utf-8")
    procs = [_spawn(tmp_path, _SET_ENV_CHILD, str(env), tag)
             for tag in ("A", "B")]
    for proc in procs:
        _finish(proc)
    text = env.read_text(encoding="utf-8")
    assert "BASE=keep" in text
    for tag in ("A", "B"):
        for i in range(10):
            assert f"KEY_{tag}_{i}=value" in text


# ---------------------------------------------------------- real boot
def _free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _boot(tmp_path, port):
    proc = subprocess.Popen(
        [sys.executable, "start_jarvis.py"], cwd=str(ROOT),
        env=_child_env(tmp_path, JARVIS_PORT=str(port),
                       JARVIS_HOST="127.0.0.1"),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace")
    deadline = time.time() + 180
    last = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/health",
                    timeout=2) as resp:
                return proc, json.loads(resp.read())
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
            time.sleep(0.5)
    proc.kill()
    out, _ = proc.communicate(timeout=30)
    raise AssertionError(
        f"boot failed port={port} last={last}\n{out[-3000:]}")


def _stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=30)


def test_real_boot_second_instance_and_restart(tmp_path):
    port1, port2 = _free_port(), _free_port()
    owner, health = _boot(tmp_path, port1)
    try:
        assert health["status"] == "ok"
        assert health["degraded"] is False
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port1}/panel",
                timeout=10) as resp:
            assert resp.status == 200
            assert len(resp.read()) > 10000
        second, health2 = _boot(tmp_path, port2)
        try:
            # Second instance on one profile: degraded,
            # never a second owner of surface/scheduler.
            assert health2["degraded"] is True
        finally:
            _stop(second)
    finally:
        _stop(owner)
    # Restart on the same profile/state: healthy again,
    # profile persisted from the first boot.
    again, health3 = _boot(tmp_path, port1)
    try:
        assert health3["status"] == "ok"
        assert (tmp_path / "profiles" / "default"
                / "profile.toml").is_file()
    finally:
        _stop(again)
