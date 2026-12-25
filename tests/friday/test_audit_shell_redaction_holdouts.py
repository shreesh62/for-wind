"""Audit P1 holdouts: shell wiring + redaction/auth boundaries."""
import json
import logging
from pathlib import Path

from friday.api.dependencies import (
    _is_loopback_client, _unauthenticated_local_allowed)
from friday.daemon.logs import redact, setup_daemon_logging
from friday.profile.credentials import origin_matches
from friday.verification.screenshot_evidence import capture_screenshot

ROOT = Path(__file__).resolve().parents[2]


def test_shell_csp_allows_daemon_iframe_only():
    conf = json.loads((ROOT / "shell/src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))
    csp = conf["app"]["security"]["csp"]
    assert "frame-src http://127.0.0.1:8801" in csp
    assert "frame-src *" not in csp
    panel_src = (ROOT / "friday/api/routes/panel.py").read_text(
        encoding="utf-8")
    assert "frame-ancestors 'self' " in panel_src
    assert "tauri://localhost" in panel_src
    assert "http://tauri.localhost" in panel_src


def test_shell_key_session_only_and_daemon_spawn_wired():
    bridge = (ROOT / "shell/src/bridge.js").read_text(
        encoding="utf-8")
    assert 'sessionStorage.getItem(KEY_SLOT)' in bridge
    assert 'localStorage.getItem' not in bridge
    assert 'localStorage.setItem' not in bridge
    panel = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    assert 'id="key"' in panel and "setPanelKey" in panel
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    assert "spawn_daemon" in lib
    assert "JARVIS_DAEMON_EXE" in lib
    assert "ExitRequested" in lib
    assert "JARVIS_SHELL_AUTOSTART" in lib
    # Silent env-triggered update install was removed on
    # purpose: updates prompt via check/install commands.
    assert "JARVIS_SHELL_UPDATE_CHECK" not in lib
    assert "check_for_update" in lib
    assert "install_pending_update" in lib


def test_unauth_local_requires_loopback_client(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    assert _unauthenticated_local_allowed("127.0.0.1")
    assert _unauthenticated_local_allowed("::1")
    assert _unauthenticated_local_allowed("testclient")
    assert not _unauthenticated_local_allowed("192.168.1.50")
    assert not _unauthenticated_local_allowed("8.8.8.8")
    assert not _unauthenticated_local_allowed("evil.example")
    assert not _is_loopback_client("127.0.0.1.evil.example")
    monkeypatch.delenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL")
    monkeypatch.delenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL",
                       raising=False)
    assert not _unauthenticated_local_allowed("127.0.0.1")


def test_credential_origin_exact_or_www_only():
    assert origin_matches("https://instagram.com",
                          "https://instagram.com/login")
    assert origin_matches("https://instagram.com",
                          "https://www.instagram.com/login")
    assert not origin_matches(
        "https://example.com", "https://evil.example.com/login")
    assert not origin_matches(
        "https://example.com",
        "https://user-content.example.com/login")
    # Exact subdomain binding still works via origin sets.
    assert origin_matches(
        "https://accounts.example.com",
        "https://accounts.example.com/signin")


def test_log_redaction_covers_jarvis_hierarchy(tmp_path):
    setup_daemon_logging(tmp_path)
    secret = "nvapi-" + "A" * 24
    logging.getLogger("jarvis.voice").info(
        "transcript password=hunter2value key %s", secret)
    logging.getLogger("jarvis.panel").info(
        "mail someone@example.com bearer abcdefgh12345678")
    for handler in logging.getLogger("jarvis").handlers:
        handler.flush()
    text = (tmp_path / "daemon.log").read_text(encoding="utf-8")
    assert secret not in text
    assert "hunter2value" not in text
    assert "someone@example.com" not in text
    assert "abcdefgh12345678" not in text
    assert "[redacted]" in text or "[email]" in text
    assert secret not in redact(f"key {secret}")


def test_screenshot_evidence_unguessable_private(tmp_path,
                                                  monkeypatch):
    monkeypatch.setenv("FRIDAY_EVIDENCE_DIR", str(tmp_path))

    class Shot:
        def save(self, path):
            Path(path).write_bytes(b"\x89PNG\r\n\x1a\nfake")

    class Capture:
        def grab(self):
            return Shot()

    a = capture_screenshot("after", screen_capture=Capture())
    b = capture_screenshot("after", screen_capture=Capture())
    assert a.captured and b.captured
    assert a.path != b.path
    name = Path(a.path).name
    # timestamp_token_label: token segment is 16 hex chars
    token = name.split("_")[1]
    assert len(token) == 16
    int(token, 16)
