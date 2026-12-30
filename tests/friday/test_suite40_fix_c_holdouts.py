"""suite40 fix lane C holdouts (base 7ffbf443).

Unseen shapes beyond the five exact suite40 failures:
(1) Boot argv: a programmatic main() inherited the host
    process's sys.argv (pytest/supervisor/daemon wrapper),
    so env bad-port / occupied-port guidance was masked by
    "unknown argument(s)". argv=None now means no
    arguments; every CLI launcher passes sys.argv[1:]
    explicitly, so command-line validation is unchanged.
(2) Closed stores: typed _ClosedConnection semantics
    (prod3-a) across distinct/mixed aliases, attribute
    writes, and reopen-by-replacement.
(3) Panel race: decide-always rollback removed its minted
    standing rule outside the profile lock, so a concurrent
    toggle save's merge-on-save reassigned its stale merged
    list afterwards and resurrected the rule while the
    approval returned to pending with a 409 (reproduced
    2/12 isolated on the base). Removal+save are atomic
    under the profile lock, and merge-on-save drops local
    rules removed from the live list while it computed.

Synthetic tmp data only; voice off, dry-run, no PC.
"""
from __future__ import annotations

import os
import socket
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[2]
H = {"X-API-Key": "testkey123"}


def _child_env(tmp_path, **overrides):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("JARVIS_", "FRIDAY_"))
           and not any(tag in k.upper() for tag in (
               "API_KEY", "TOKEN", "SECRET", "GROQ",
               "NVIDIA", "OPENROUTER"))}
    env.update(
        HOME=str(tmp_path / "home"),
        JARVIS_PROFILES_ROOT=str(tmp_path / "profiles"),
        JARVIS_DRY_RUN="1", FRIDAY_DRY_RUN="1",
        JARVIS_NO_SURFACE="1",
        JARVIS_DISABLE_VOICE_AUTOSTART="1",
        JARVIS_ENV_FILE=str(tmp_path / "nonexistent.env"),
        PYTHONDONTWRITEBYTECODE="1",
        FRIDAY_STATE_DIR=str(tmp_path / "state"),
        FRIDAY_REQUIRE_REAL_CHROME="0")
    env.update(overrides)
    (tmp_path / "home").mkdir(parents=True, exist_ok=True)
    return env


def _run_child(tmp_path, argv, **env_overrides):
    return subprocess.run(
        [sys.executable, *argv], cwd=str(ROOT),
        env=_child_env(tmp_path, **env_overrides),
        capture_output=True, text=True, timeout=120,
        encoding="utf-8", errors="replace")


def _occupied():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    return sock, sock.getsockname()[1]


# ------------------------------------------------- argv: programmatic

def test_programmatic_main_ignores_host_argv_bad_port(
        tmp_path, monkeypatch, capsys):
    from friday.api import server
    # Host process argv (pytest/supervisor flags) is not
    # JARVIS's command line and must not mask env guidance.
    monkeypatch.setattr(sys, "argv", [
        "pytest", "-q", "tests/friday/test_x.py",
        "--host-flag-that-is-not-jarvis"])
    monkeypatch.setenv("JARVIS_PORT", "notaport")
    monkeypatch.setenv(
        "JARVIS_ENV_FILE", str(tmp_path / "nonexistent.env"))
    assert server.main() == 2
    out = capsys.readouterr().out
    assert "not a valid port" in out
    assert "unknown argument" not in out


def test_programmatic_main_ignores_host_argv_occupied(
        tmp_path, monkeypatch, capsys):
    from friday.api import server
    sock, port = _occupied()
    try:
        monkeypatch.setattr(
            sys, "argv", ["supervisor", "--config", "x.toml"])
        monkeypatch.setenv("JARVIS_HOST", "127.0.0.1")
        monkeypatch.setenv("JARVIS_PORT", str(port))
        monkeypatch.setenv(
            "JARVIS_ENV_FILE",
            str(tmp_path / "nonexistent.env"))
        assert server.main() == 2
        out = capsys.readouterr().out
        assert "already in use" in out
        assert "unknown argument" not in out
    finally:
        sock.close()


def test_explicit_argv_still_validated(monkeypatch, capsys):
    from friday.api import server
    monkeypatch.setenv("JARVIS_PORT", "notaport")
    # Help answers before env validation, tuple argv too.
    assert server.main(["--help"]) == 0
    assert server.main(("-h",)) == 0
    out = capsys.readouterr().out
    assert out.count("usage:") == 2
    # Unknown explicit args refuse and are never echoed.
    assert server.main(["--prot", "8802"]) == 2
    out = capsys.readouterr().out
    assert "unknown argument" in out
    assert "--prot" not in out and "8802" not in out


# ------------------------------------------------- argv: CLI launchers

_LAUNCHERS = [
    ["start_jarvis.py"],
    ["main.py"],
    ["start_friday.py"],
    ["-m", "friday.api.server"],
    ["-m", "jarvis.api.server"],
]


@pytest.mark.parametrize("launcher", _LAUNCHERS)
def test_cli_launcher_bad_port_specific_message(
        tmp_path, launcher):
    result = _run_child(
        tmp_path, launcher, JARVIS_PORT="notaport")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "not a valid port" in result.stdout
    assert "unknown argument" not in result.stdout
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "profiles").exists()


@pytest.mark.parametrize("launcher", _LAUNCHERS)
def test_cli_launcher_unknown_arg_refused(tmp_path, launcher):
    result = _run_child(
        tmp_path, [*launcher, "--prot", "8802"],
        JARVIS_PORT="notaport")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "unknown argument" in result.stdout
    assert "--prot" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "profiles").exists()


@pytest.mark.parametrize("launcher", [
    ["start_jarvis.py"], ["main.py"],
    ["-m", "jarvis.api.server"]])
def test_cli_launcher_occupied_port_specific_message(
        tmp_path, launcher):
    sock, port = _occupied()
    try:
        result = _run_child(
            tmp_path, launcher,
            JARVIS_HOST="127.0.0.1", JARVIS_PORT=str(port))
    finally:
        sock.close()
    assert result.returncode == 2, result.stdout + result.stderr
    assert "already in use" in result.stdout
    assert "unknown argument" not in result.stdout
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "profiles").exists()


@pytest.mark.parametrize("launcher", _LAUNCHERS)
def test_cli_launcher_help_no_boot(tmp_path, launcher):
    result = _run_child(
        tmp_path, [*launcher, "--help"],
        JARVIS_PORT="notaport")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "usage:" in result.stdout
    assert not (tmp_path / "profiles").exists()


# ------------------------------------------------- closed stores

def test_close_store_distinct_alias_connections(tmp_path):
    from friday.sqlite_guard import (
        StoreClosedError, _ClosedConnection, close_store)
    a = sqlite3.connect(str(tmp_path / "a.db"))
    b = sqlite3.connect(str(tmp_path / "b.db"))
    store = NS(_conn=a, conn=b)
    assert close_store(store) is True
    assert isinstance(store._conn, _ClosedConnection)
    assert isinstance(store.conn, _ClosedConnection)
    for raw in (a, b):
        with pytest.raises(sqlite3.ProgrammingError):
            raw.execute("SELECT 1")
    for alias in (store._conn, store.conn):
        with pytest.raises(StoreClosedError):
            alias.cursor()
        with pytest.raises(StoreClosedError):
            alias.commit()
        with pytest.raises(StoreClosedError):
            alias.row_factory = None
        alias.close()
    assert close_store(store) is True


def test_close_store_mixed_and_reopen(tmp_path):
    from friday.sqlite_guard import (
        StoreClosedError, _ClosedConnection, close_store)
    raw = sqlite3.connect(str(tmp_path / "m.db"))
    store = NS(_conn=_ClosedConnection(), conn=raw)
    assert close_store(store) is True
    assert isinstance(store.conn, _ClosedConnection)
    with pytest.raises(StoreClosedError):
        store.conn.execute("SELECT 1")
    # Reopening replaces the stand-in with a real connection.
    store._conn = sqlite3.connect(str(tmp_path / "m.db"))
    store._conn.execute("CREATE TABLE t (x INTEGER)")
    store._conn.commit()
    assert close_store(store) is True
    assert isinstance(store._conn, _ClosedConnection)


def test_close_store_non_sqlite_slot_untouched():
    from friday.sqlite_guard import close_store
    marker = object()
    store = NS(_conn=marker, conn=None)
    assert close_store(store) is False
    assert store._conn is marker


# ------------------------------------------------- panel race coherence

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


def _pay(client, action):
    return client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments", "action": action,
        "detail": "alice@example.com", "amount": 500})


def _decide(client, aid, decision):
    return client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": decision})


def test_merge_save_does_not_resurrect_removed_rule(
        tmp_path, monkeypatch):
    from friday.profile.model import StandingRule
    panel, _client = _mk(tmp_path)
    rule = StandingRule(
        id="rule-suite40c", toggle="shopping_payments",
        action_pattern="pay 500 to alice-suite40c", cap=500)
    panel.profile.standing_rules = [rule]
    panel.save()
    assert [r.id for r in panel.profile.standing_rules] == [
        "rule-suite40c"]

    # Remove the rule from the live list while the next
    # save's merge is computing its merged list (the exact
    # suite40 race window: rollback removal landing between
    # a concurrent save's merge snapshot and reassignment).
    # Merge serialises rules three times before assigning:
    # local index, disk index, merged-loop entry.
    orig_to_dict = StandingRule.to_dict
    calls = {"n": 0}

    def hooked(self):
        calls["n"] += 1
        if calls["n"] == 3:
            panel.profile.standing_rules = [
                r for r in panel.profile.standing_rules
                if r.id != "rule-suite40c"]
        return orig_to_dict(self)

    monkeypatch.setattr(StandingRule, "to_dict", hooked)
    panel.save()
    monkeypatch.undo()
    assert panel.profile.standing_rules == []
    panel2, _client2 = _mk(tmp_path)
    assert panel2.profile.standing_rules == []


def test_toggle_flip_during_mint_rolls_back_rule(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/toggles/shopping_payments",
                headers=H, json={"level": 1})
    aid = _pay(client, "pay 500 to alice-suite40c"
               ).json()["approval"]["id"]
    orig = panel.gate.approve_once

    def flip_after_mint(*args, **kwargs):
        rule = orig(*args, **kwargs)
        panel.profile.set_level("shopping_payments", 0)
        return rule

    panel.gate.approve_once = flip_after_mint
    resp = _decide(client, aid, "always")
    assert resp.status_code == 409, resp.text
    assert panel.approvals[aid].status == "pending"
    assert panel.profile.standing_rules == []
    panel2, _client2 = _mk(tmp_path)
    assert panel2.profile.standing_rules == []
    assert _decide(client, aid, "deny").status_code == 200


def test_race_decide_always_vs_toggle_off_stress(tmp_path):
    panel, client = _mk(tmp_path)
    for i in range(12):
        client.post("/api/panel/toggles/shopping_payments",
                    headers=H, json={"level": 1})
        panel.profile.standing_rules = []
        panel.save()
        aid = _pay(client, f"pay 500 to alice-suite40c-{i}"
                   ).json()["approval"]["id"]
        barrier = threading.Barrier(2)
        codes = []

        def decide():
            barrier.wait()
            codes.append(
                _decide(client, aid, "always").status_code)

        def toggle_off():
            barrier.wait()
            client.post(
                "/api/panel/toggles/shopping_payments",
                headers=H, json={"level": 0})

        threads = [threading.Thread(target=decide),
                   threading.Thread(target=toggle_off)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        status = panel.approvals[aid].status
        if status == "pending":
            assert codes == [409], (i, codes)
            assert panel.profile.standing_rules == [], i
            assert _decide(client, aid, "deny").status_code \
                == 200
        else:
            assert status == "always", (i, status)
            assert codes == [200], (i, codes)
            assert len(panel.profile.standing_rules) == 1, i
    # Memory and disk agree after the races.
    panel2, _client2 = _mk(tmp_path)
    assert [r.id for r in panel2.profile.standing_rules] == \
        [r.id for r in panel.profile.standing_rules]
