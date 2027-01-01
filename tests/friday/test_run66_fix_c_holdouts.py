"""Run66 fix-c holdouts: shell URL query encoding,
installer dot-components, panel junction links.

(1) Shell launch refused every percent-encoded https
query (%20/%2F read as batch-arg expansion), while a
local %VAR%/${}/!VAR! spelling must stay refused and
SSRF/userinfo judgement must not move.
(2) Installer _forbidden_shipped judged only the
whole stem/final suffix, so a.oci.txt / a.token.txt /
x.env.txt shipped; every dot-component is judged,
component-exact (ancestry-guide/ocio/social/notes
stay payload), code-suffix exemption preserved.
(3) Panel link contracts keyed on the symlink check
alone, which is False for a Windows junction:
profile folder, boot sweep, inbox read/load, pause
marker and profile.toml now judge is_link_like.
Junctions are created for real where the host can
(Windows mklink /J); elsewhere the same verdict is
simulated by patching friday.atomic_io.is_link_like
for the exact path, which is the seam panel calls.

Synthetic tmp data only; no PC, no sends, no secrets.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv(
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv(
        "JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


# -- (1) shell launch -----------------------------------

@pytest.mark.parametrize("target", [
    "https://example.com/search?q=hello%20world",
    "https://example.com/cb?next=%2Fhome%3Fx%3D1",
    "http://example.com/search?q=a%20b&lang=en%2DUS",
    "https://example.com/search?q=%TEMP%",
    "https://example.com/search?q=${HOME}",
    "https://example.com/search?q=!HOME!",
    "https://example.com/mail#search/a%2Fb%20c",
    "https://example.com/notes",
])
def test_launch_percent_encoded_query_allowed(target):
    from friday.windows.shell import validate_launch_target
    assert validate_launch_target(target) == target


@pytest.mark.parametrize("target", [
    # Pre-query env spellings still name another object.
    "https://example.com/%TEMP%/notes",
    "https://%HOST%.example.com/notes",
    "https://example.com/${HOME}/notes",
    "https://example.com/!HOME!/notes",
    "https://example.com/$(whoami)",
    # Local expansion spellings unchanged.
    r"%TEMP%\notes.txt",
    r"C:\Users\bob\%TEMP%\notes.txt",
    "${HOME}/notes.txt",
    "!HOME!/notes.txt",
    "$HOME/notes.txt",
    "~/notes.txt",
    # SSRF / userinfo unchanged, query encoding or not.
    "https://127.0.0.1/admin?q=hello%20world",
    "https://user:pass@example.com/?q=hello%20world",
])
def test_launch_env_ssrf_userinfo_still_refused(target):
    from friday.windows.shell import validate_launch_target
    with pytest.raises(Exception):
        validate_launch_target(target)


# -- (2) installer dot-components -----------------------

def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_run66c",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("name", [
    "a.oci.txt", "a.token.txt", "x.env.txt",
    "a.ancestry.txt", "a.db.txt", "a.credentials.txt",
    "a.profile.toml.txt", "a.id_rsa.txt",
    "a.docker-password.txt", "a.auth.txt",
    "a.service-account.json.txt", "a.license.txt",
    "deep/a.oci.txt", "a.token2.txt", "x.env2.txt",
    "a.docker.txt",
])
def test_installer_dot_component_forbidden(name):
    bi = _installer()
    assert bi._forbidden_shipped(
        tuple(name.split("/"))), name


@pytest.mark.parametrize("name", [
    "ancestry-guide.txt", "ocio.txt", "social.txt",
    "notes.txt", "faith-guide.txt", "data.csv",
    "readme.md", "panel.html", "tokenizer.py",
    "secretary.txt", "password-guide.txt",
    "LICENSE.txt", "media/foo", "docker.txt",
    "env.txt", "aws-guide.txt", "nginx.conf",
    # Code-suffix exemption preserved per component.
    "vault.py", "oci.py", "a.oci.py", "a.vault.py",
    "auth.py", "a.auth.py", "env.py", "a.env.py",
    "cookies.py", "a.spo2.py",
])
def test_installer_dot_component_payload(name):
    bi = _installer()
    assert not bi._forbidden_shipped(
        tuple(name.split("/"))), name


@pytest.mark.parametrize("name", [
    # No code exemption where none existed.
    "token.py", "a.token.py",
    "credentials.py", "a.credentials.py",
])
def test_installer_code_suffix_no_new_exemption(name):
    bi = _installer()
    assert bi._forbidden_shipped((name,)), name


# -- (3) panel junctions --------------------------------

def _make_junction(link: Path, target: Path) -> bool:
    """Real Windows junction if creatable here."""
    if sys.platform != "win32":
        return False
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J",
         str(link), str(target)],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=30)
    if result.returncode != 0:
        return False
    from friday.atomic_io import is_link_like
    return is_link_like(link) and not link.is_symlink()


def _simulate_junction(monkeypatch, *paths):
    """is_link_like True for exactly these paths (the
    junction verdict on a host that cannot create
    one); every other path keeps the real verdict."""
    import friday.atomic_io as atomic_io
    real = atomic_io.is_link_like
    marked = {
        os.path.normcase(os.path.abspath(str(p)))
        for p in paths}

    def fake(path, result=None):
        if os.path.normcase(
                os.path.abspath(str(path))) in marked:
            return True
        return real(path, result)

    monkeypatch.setattr(atomic_io, "is_link_like", fake)


def _panel(root, **kwargs):
    from friday.api.routes.panel import PanelState
    from friday.profile.store import ProfileStore
    return PanelState(store=ProfileStore(root), **kwargs)


def _saved_panel_root(tmp_path, name="Hal"):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(
        user_name=name, autonomy_preset="limitless"))
    return root, store.profile_dir(name)


def test_panel_profile_folder_junction_diverted(
        tmp_path, monkeypatch):
    root, folder = _saved_panel_root(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    for entry in folder.iterdir():
        if entry.is_file():
            shutil.copy2(entry, outside / entry.name)
    (outside / "keep.txt").write_text(
        "keep", encoding="utf-8")
    shutil.rmtree(folder)
    if not _make_junction(folder, outside):
        # Simulated junction: the real folder stands,
        # judged link-like exactly as a junction is.
        folder.mkdir()
        for entry in outside.iterdir():
            if entry.is_file():
                shutil.copy2(entry, folder / entry.name)
        _simulate_junction(monkeypatch, folder)
    panel = _panel(root)
    try:
        assert panel.profile_dir == (
            root / "recovered-profile")
        assert any(
            "symlink/junction" in notice
            for notice in panel.degraded_notices)
        # State landed in the recovered folder, never
        # through the junction into the outside one.
        assert (outside / "keep.txt").read_text(
            encoding="utf-8") == "keep"
        assert not (outside / "kill-switch.state").exists()
        assert not (
            outside / "approvals-tasks.json").exists()
    finally:
        panel.close()


def test_panel_inbox_junction_not_loaded(
        tmp_path, monkeypatch):
    root, folder = _saved_panel_root(tmp_path)
    inbox = folder / "approvals-tasks.json"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text(
        "keep", encoding="utf-8")
    if inbox.exists():
        inbox.unlink()
    if not _make_junction(inbox, outside):
        inbox.write_text(json.dumps({
            "approvals": [],
            "tasks": [{
                "id": "foreign1", "goal": "foreign",
                "status": "queued"}]}),
            encoding="utf-8")
        _simulate_junction(monkeypatch, inbox)
    panel = _panel(root)
    try:
        assert "foreign1" not in panel.tasks
        assert any(
            "inbox was not a regular file" in notice
            for notice in panel.degraded_notices)
        assert (outside / "keep.txt").read_text(
            encoding="utf-8") == "keep"
    finally:
        panel.close()


def test_panel_inbox_read_refuses_link(
        tmp_path, monkeypatch):
    root, folder = _saved_panel_root(tmp_path)
    panel = _panel(root)
    try:
        inbox = folder / "approvals-tasks.json"
        inbox.write_text(
            '{"approvals": [], "tasks": []}',
            encoding="utf-8")
        _simulate_junction(monkeypatch, inbox)
        with pytest.raises(ValueError, match="junction"):
            panel._read_disk_inbox()
        assert inbox.read_text(
            encoding="utf-8") == (
                '{"approvals": [], "tasks": []}')
    finally:
        panel.close()


def test_panel_boot_sweep_skips_junction(
        tmp_path, monkeypatch):
    from friday.api.routes.panel import PanelState
    profile_dir = tmp_path / "profile"
    linked_child = profile_dir / "kernel-memory"
    linked_child.mkdir(parents=True)
    (linked_child / "events.jsonl").mkdir()
    linked_entry = profile_dir / "state.json"
    linked_entry.mkdir()
    (linked_entry / "keep.txt").write_text(
        "keep", encoding="utf-8")
    wrong_type = profile_dir / "routines.json"
    wrong_type.mkdir()
    _simulate_junction(
        monkeypatch, linked_child, linked_entry)
    panel = PanelState.__new__(PanelState)
    panel.degraded_notices = []
    panel._recover_wrong_type_state(profile_dir)
    # Junction child/entry left exactly as found;
    # the ordinary wrong-type entry still recovers.
    assert (linked_child / "events.jsonl").is_dir()
    assert (linked_entry / "keep.txt").read_text(
        encoding="utf-8") == "keep"
    assert not wrong_type.is_dir()
    assert list(profile_dir.glob(
        "routines.json.corrupt-*"))


def test_panel_pause_marker_link_refused(
        tmp_path, monkeypatch):
    from friday.api.routes.panel import PanelState
    folder = tmp_path / "profile"
    folder.mkdir()
    marker = folder / "pause.state"
    marker.write_text("foreign", encoding="utf-8")
    panel = PanelState.__new__(PanelState)
    panel.degraded_notices = []
    panel._pause_state_path = marker
    panel._paused_value = False
    panel._pause_persist_error = ""
    _simulate_junction(monkeypatch, marker)
    panel.paused = True
    # In-memory pause stands, marker not written
    # through the link, failure is visible.
    assert panel._paused_value is True
    assert panel._pause_persist_error
    assert marker.read_text(
        encoding="utf-8") == "foreign"
    panel.paused = False
    # Resume cannot clear through the link either:
    # stays paused, marker untouched.
    assert panel._paused_value is True
    assert marker.read_text(
        encoding="utf-8") == "foreign"


def test_panel_pause_folder_junction_refused(
        tmp_path, monkeypatch):
    from friday.api.routes.panel import PanelState
    folder = tmp_path / "profile"
    folder.mkdir()
    panel = PanelState.__new__(PanelState)
    panel.degraded_notices = []
    panel._pause_state_path = folder / "pause.state"
    panel._paused_value = False
    panel._pause_persist_error = ""
    _simulate_junction(monkeypatch, folder)
    panel.paused = True
    assert panel._paused_value is True
    assert panel._pause_persist_error
    assert not (folder / "pause.state").exists()


def test_panel_profile_toml_link_not_merged(
        tmp_path, monkeypatch):
    from friday.api.routes.panel import PanelState
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root, folder = _saved_panel_root(tmp_path)
    disk_file = folder / "profile.toml"
    text = disk_file.read_text(encoding="utf-8")
    assert 'assistant_name = "Jarvis"' in text
    disk_file.write_text(
        text.replace(
            'assistant_name = "Jarvis"',
            'assistant_name = "Foreign"'),
        encoding="utf-8")
    panel = PanelState.__new__(PanelState)
    panel.profile = Profile(
        user_name="Hal", autonomy_preset="limitless")
    panel.store = ProfileStore(root)
    panel._settings_baseline = dict(
        panel.profile.settings or {})
    panel._toggles_baseline = dict(
        panel.profile.toggle_levels or {})
    panel._identity_baseline = {
        "assistant_name":
            panel.profile.assistant_name,
        "wake_phrase": panel.profile.wake_phrase,
        "language": panel.profile.language}
    panel._preset_baseline = "limitless"
    panel._rules_baseline = []
    panel._onboarded_baseline = False
    # Control: unlinked, the disk identity merges.
    panel._merge_disk_profile_locked(folder)
    assert panel.profile.assistant_name == "Foreign"
    panel.profile.assistant_name = "Jarvis"
    _simulate_junction(monkeypatch, disk_file)
    panel._merge_disk_profile_locked(folder)
    assert panel.profile.user_name == "Hal"
    assert panel.profile.assistant_name == "Jarvis"
