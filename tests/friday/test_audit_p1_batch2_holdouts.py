"""Audit P1 batch2 holdouts from exploration handoffs."""
import logging
from pathlib import Path

import pytest

from friday.api.dependencies import _is_loopback_client
from friday.brain.agents import CheckpointStore
from friday.brain.scheduler import Job, Scheduler
from friday.daemon.autostart import default_spec
from friday.daemon.logs import RedactingFilter
from friday.mechanisms import TaskLedger
from friday.profile.credentials import validate_origin
from friday.profile.autonomy import ProfileGate
from friday.profile.model import Profile
from friday.repair.core import _IGNORE, PatchProposal
from friday.shell.validate import validate_tauri_config
from friday.signin.core import is_phishing_host

SECRET = "nvapi-" + "B" * 24


def test_repair_copy_excludes_secrets_and_conftest_consequential():
    names = [".env", ".env.local", "brain.db", "x.sqlite3",
             "credentials.dat", "security", "friday_data",
             "jarvis_memory", "app.log", "keep.py"]
    ignored = _IGNORE("/src", names)
    assert "keep.py" not in ignored
    for name in names[:-1]:
        assert name in ignored, name
    for name in ("conftest.py", "pytest.ini",
                 "tests/conftest.py"):
        assert PatchProposal({name: "# x"}).is_consequential()


def test_daemon_run_delegates_to_production_server():
    src = (Path(__file__).resolve().parents[2]
           / "friday/daemon/__main__.py").read_text(
               encoding="utf-8")
    assert "from friday.api.server import main as serve" in src
    assert "run_forever" not in src


def test_autostart_finds_installer_nested_frozen(tmp_path):
    nested = tmp_path / "jarvis-daemon"
    nested.mkdir()
    exe = nested / "jarvis-daemon.exe"
    exe.write_bytes(b"MZ")
    spec = default_spec(tmp_path)
    assert spec.command == str(exe)


def test_validator_flags_frame_src_and_placeholder_endpoint():
    conf = {
        "app": {"windows": [
            {"label": "orb", "alwaysOnTop": True,
             "decorations": False, "transparent": True,
             "skipTaskbar": True},
            {"label": "panel", "visible": False}],
            "security": {"csp": "default-src 'self'"}},
        "bundle": {"createUpdaterArtifacts": True,
                   "targets": ["nsis"]},
        "plugins": {"updater": {
            "endpoints": ["https://github.com/OWNER/REPO/"
                          "releases/latest/download/latest.json"],
            "pubkey": "REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY"}},
        "identifier": "ai.jarvis.shell",
    }
    problems = validate_tauri_config(conf)
    assert any("frame-src" in p for p in problems)
    assert any("OWNER/REPO" in p for p in problems)


def test_signin_exact_host_and_public_suffix():
    assert not is_phishing_host("www.instagram.com",
                                ["instagram.com"])
    # arbitrary subdomain no longer counts as the real host:
    assert is_phishing_host("evil.instagram.com",
                            ["instagram.com"])
    with pytest.raises(ValueError):
        validate_origin("https://github.io")
    with pytest.raises(ValueError):
        validate_origin("https://co.uk")
    assert validate_origin("https://example.com") == \
        "https://example.com"


def test_loopback_ipv4_mapped():
    assert _is_loopback_client("::ffff:127.0.0.1")
    assert not _is_loopback_client("::ffff:8.8.8.8")


def test_log_filter_scrubs_exc_text():
    record = logging.LogRecord(
        "jarvis.voice", logging.ERROR, __file__, 1,
        "boom %s", (SECRET,), None)
    record.exc_text = f"Traceback ... {SECRET}"
    assert RedactingFilter().filter(record)
    assert SECRET not in record.msg
    assert SECRET not in record.exc_text


def test_scheduler_refuses_secret_goal(tmp_path):
    sched = Scheduler(tmp_path, ProfileGate(
        Profile(user_name="T", autonomy_preset="limitless")))
    with pytest.raises(ValueError):
        sched.create(Job(goal=f"remind me password={SECRET}",
                         kind="daily", daily_time="09:00"))
    assert sched.list() == []


def test_ledger_and_checkpoint_redact(tmp_path):
    ledger = TaskLedger(tmp_path / "ledger.jsonl")
    entry = ledger.record("t1", "done", f"goal key {SECRET}")
    assert SECRET not in entry["detail"]
    assert SECRET not in (tmp_path / "ledger.jsonl").read_text(
        encoding="utf-8")
    store = CheckpointStore(tmp_path)
    ref = store.create(f"do thing {SECRET}")
    store.checkpoint(ref, "s1", {"note": SECRET})
    got = store.get(ref)
    assert SECRET not in got["goal"]
    assert SECRET not in str(got["state"])
