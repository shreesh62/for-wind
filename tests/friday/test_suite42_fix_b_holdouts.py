"""suite42 lane B holdouts: boot-storage diagnostic, spoken
grouped numbers, queued daemon control.

Base a6d1e58b failures: a sole ``str(exc)`` fallback in the
boot-storage wrap, a dotted card flattened to "redacted" by
upstream redaction instead of spoken "the number", and a
stale daemon CLI test expecting the single control.json
slot prod5 replaced with a unique-file queue.

VM-only fakes/tmp; voice off, no PC/network/sends/secrets.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from friday.voice.interfaces import redact_bounded, verbalize_for_speech

SECRET = "supersecretvalue123"


# ------------------------------------------------------- boot storage
def _boot_wrap(monkeypatch, exc):
    import friday.api.server as server

    monkeypatch.setitem(sys.modules, "uvicorn", SimpleNamespace())
    monkeypatch.setattr(server, "load_env", lambda: None)
    monkeypatch.setenv("JARVIS_HOST", "127.0.0.1")

    def create_app():
        raise exc

    monkeypatch.setattr(server, "create_app", create_app)
    with pytest.raises(server._BootStorageError) as caught:
        server.start_server(host="127.0.0.1", port=8801)
    return server, caught.value


def test_boot_storage_canonical_oserror_preserved(monkeypatch):
    exc = PermissionError(13, "Permission denied",
                          "/home/alice/profile")
    _server, wrapped = _boot_wrap(monkeypatch, exc)
    assert wrapped.errno == 13
    assert wrapped.strerror == "Permission denied"
    assert wrapped.filename == "/home/alice/profile"
    assert wrapped.original is exc
    assert wrapped.__cause__ is exc


@pytest.mark.parametrize("exc,typename", [
    (OSError(f"disk full token={SECRET}"), "OSError"),
    (OSError(), "OSError"),
    (OSError(28, None, "/tmp/state"), "OSError"),
    (FileNotFoundError(2, "", "/home/alice/state"),
     "FileNotFoundError"),
])
def test_boot_storage_no_strerror_typed_redacted(
        monkeypatch, exc, typename):
    _server, wrapped = _boot_wrap(monkeypatch, exc)
    # Never the empty/raw sole diagnostic: typed, non-empty,
    # secret- and home-path-free, original still attached.
    assert wrapped.strerror
    assert typename in wrapped.strerror
    assert SECRET not in wrapped.strerror
    assert SECRET not in str(wrapped)
    assert "alice" not in wrapped.strerror
    assert wrapped.original is exc
    assert wrapped.errno == exc.errno
    assert wrapped.filename == exc.filename


def test_boot_storage_main_final_output(monkeypatch, capsys):
    exc = OSError(f"disk full token={SECRET}")
    server, wrapped = _boot_wrap(monkeypatch, exc)
    capsys.readouterr()
    monkeypatch.setattr(
        server, "resolve_host_port",
        lambda host=None, port=None: ("127.0.0.1", 0))

    def start_server(host=None, port=None):
        raise wrapped

    monkeypatch.setattr(server, "start_server", start_server)
    assert server.main([]) == 2
    out = capsys.readouterr().out
    assert "storage is unusable" in out
    assert "OSError" in out
    assert SECRET not in out
    assert "Traceback" not in out


# ------------------------------------------------------- spoken numbers
@pytest.mark.parametrize("text,expected", [
    # Non-canonical grouped numbers: "the number", no digits.
    ("card 4111.1111.1111.1111 end", "card the number end"),
    ("3782.822463.10005", "the number"),          # Amex shape
    ("4111.1111.1111.1", "the number"),           # 13-digit tail
    ("4111.1111.1111.1111.111", "the number"),    # 19-digit
    ("4111.1111.1111.1111.1111", "the number"),   # >19: no tail
    ("4111.1111 1111-1111", "the number"),        # mixed seps
    ("4111. 1111. 1111. 1111", "the number"),     # dot-space
    ("4111 .1111 .1111 .1111", "the number"),     # space-dot
    ("4111..1111..1111..1111", "the number"),     # repeated dot
    ("4111, 1111, 1111, 1111", "the number"),     # comma-space
    ("4111/ 1111/ 1111/ 1111", "the number"),     # slash-space
    ("4111  1111  1111  1111", "the number"),     # double space
    ("4111\t1111\t1111\t1111", "the number"),     # tabs
    ("4111\n1111\n1111\n1111", "the number"),     # newlines
    ("4111.<b>1111</b>.1111.1111", "the number"),  # markup split
    ("４１１１．４１１１．４１１１．４１１１", "the number"),
    ("४१११.४१११.४१११.४१११", "the number"),
    ("aadhaar 1234.5678.9012 end", "aadhaar the number end"),
    ("call 98765  43210", "call the number"),
    ("call +91. 98765. 43210", "call plus the number"),
    # Canonical secret forms stay "redacted".
    ("card 4111 1111 1111 1111 end", "card redacted end"),
    ("card 4111-1111-1111-1111 end", "card redacted end"),
    ("card 4111111111111111 end", "card redacted end"),
    ("1234 5678 9012 end", "redacted end"),
    # A secret label redacts the value whole and keeps the
    # following word.
    ("password: 4111.1111.1111.1111 end",
     "password, redacted end"),
    ("otp 4111.1111.1111.1111 end", "otp redacted end"),
    ("password is hunter2secret", "password is redacted"),
])
def test_verbalize_grouped_number_semantics(text, expected):
    out = verbalize_for_speech(text)
    assert out == expected
    assert "4111" not in out and "1111" not in out
    assert "98765" not in out and "43210" not in out


@pytest.mark.parametrize("text,expected", [
    ("ip 192.168.100.200 here", "ip the address here"),
    ("date 2026.12.30", "date 30 12 2026"),
    ("date 30.12.2026", "date 30 12 2026"),
    ("date 2026-12-30 23:59", "date 30 12 2026 at 23 59"),
    ("time 23:59:58", "time 23 59 58"),
    ("version 1.2.3", "version 1 point 2 point 3"),
    ("pi 3.14 roughly", "pi 3 point 14 roughly"),
    ("amount 1,50,000 rupees", "amount 150000 rupees"),
    ("coordinates 12.9716, 77.5946",
     "coordinates 12 point 9716, 77 point 5946"),
    ("salary 50000 - 70000 rupees",
     "salary 50000 minus 70000 rupees"),
    ("call 98765 43210", "call the number"),
])
def test_verbalize_non_number_shapes_keep_spoken_form(
        text, expected):
    assert verbalize_for_speech(text) == expected


def test_shared_redaction_not_weakened_for_dotted_card():
    # Only the spoken rendering changed: stored/logged text
    # still redacts a dotted card upstream.
    from friday.secrets_text import redact
    assert redact_bounded("4111.1111.1111.1111",
                          limit=20000) == "[redacted]"
    assert "4111" not in redact("4111.1111.1111.1111")
    # Entity-obfuscated form: digits never spoken, whatever
    # word carries it.
    out = verbalize_for_speech(
        "4111&#46;1111&#46;1111&#46;1111")
    assert "4111" not in out and "1111" not in out


# ------------------------------------------------------- daemon control
def test_cli_queue_corrupt_and_duplicate_exactly_once(
        tmp_path, capsys):
    from friday.daemon.__main__ import main
    from friday.daemon.core import JarvisDaemon

    profile = tmp_path / "profile"
    daemon_dir = profile / "daemon"
    daemon_dir.mkdir(parents=True)
    (daemon_dir / "heartbeat.json").write_text(
        json.dumps({"state": "running", "pid": 123,
                    "heartbeat_at": time.time()}),
        encoding="utf-8", newline="")

    daemon = JarvisDaemon(
        SimpleNamespace(profile_dir=profile, paused=False),
        state_dir=daemon_dir)
    calls = []
    for name in ("pause", "kill"):
        setattr(daemon, name,
                (lambda n: lambda source="cli":
                 calls.append(n))(name))

    records = []
    for action in ("pause", "kill"):
        assert main([action, "--profile-dir",
                     str(profile)]) == 0
        out = json.loads(capsys.readouterr().out)
        assert out["requested"] == action
        path = Path(out["control_file"])
        assert path.parent == daemon_dir / "control.d"
        records.append(json.loads(
            path.read_text(encoding="utf-8")))
    assert not (daemon_dir / "control.json").exists()

    # A corrupt queued record between the CLI commands does
    # not block them, and both apply once, in order.
    queue = daemon_dir / "control.d"
    (queue / "9999999999999-corrupt.json").write_text(
        "{not json", encoding="utf-8")
    daemon._control_tick()
    assert calls == ["pause", "kill"]
    assert list(queue.iterdir()) == []
    assert any("control read" in error["error"]
               for error in daemon.errors)

    # Re-planting an already-applied command (same id, fresh
    # file/timestamp) is a replay, not a second application.
    replay = dict(records[0], ts=time.time())
    (queue / f"{int(replay['ts'] * 1000):013d}-replay.json"
     ).write_text(json.dumps(replay), encoding="utf-8")
    daemon._control_tick()
    assert calls == ["pause", "kill"]
    assert list(queue.iterdir()) == []
