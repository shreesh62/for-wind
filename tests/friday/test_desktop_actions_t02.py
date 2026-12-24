"""T02 regression: basic desktop/media/app commands must execute.

Simulated Windows install (fake environ/exists/which/registry/
Start Menu, fake window list, fake GSMTC/WASAPI) driving the
real resolution, surface, operator and panel code.  Pins:
- "Open Spotify and play Yellow by Coldplay" is a compound
  routine, not an app named "spotify and play yellow by coldplay"
- app names resolve to real targets (calculator/paint/brave/
  file explorer/downloads/spotify/chrome/notepad)
- observe failures become structured errors with terminal
  progress, never HTTP 500 / stuck running
- planner-empty basic commands run deterministically
- media/volume controls execute with read-back evidence
- approval-once actually executes (gate does not re-ask)
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.human.desktop_routines import match_desktop_command
from friday.human.surfaces import DesktopSurface
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)
from friday.windows.app_launch import (
    AppNotFound, WindowInfoLite, resolve_app, resolve_folder)
from friday.windows.audio import MediaState
from friday.wiring import CompositeSurface


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


# ------------------------------------------------------- simulated PC
class FakeElement:
    def __init__(self, name, role=""):
        self.selected = False

        class Info:
            pass
        self.element_info = Info()
        self.element_info.name = name
        self.element_info.control_type = role

        class Rect:
            left, top = 0, 100
            def width(self): return 200
            def height(self): return 40
        self.element_info.rectangle = Rect()


class _FakeAudioBackend:
    """Test-local WASAPI/GSMTC double (production FakeAudioBackend
    retired 2026-12-23; test doubles belong in tests)."""

    def __init__(self):
        self.volume = 0.5
        self.muted = False
        self.media = MediaState("Song", "Artist", True, "Spotify")
        self.actions = []

    def _record(self, action):
        self.actions.append(action)

    def set_volume(self, level):
        self.volume = max(0.0, min(1.0, float(level)))
        if self.volume > 0:
            self.muted = False
        self._record(f"volume:{self.volume}")
        return (f"evidence: volume {round(self.volume * 100)}% "
                f"(endpoint read-back {self.volume:.2f})")

    def volume_control(self, action, value=""):
        if action == "set":
            return self.set_volume(float(value or 0) / 100.0)
        if action == "up":
            return self.set_volume(self.volume + float(value or 10) / 100.0)
        if action == "down":
            return self.set_volume(self.volume - float(value or 10) / 100.0)
        if action in ("mute", "unmute"):
            self.muted = action == "mute"
            self._record(f"mute:{self.muted}")
            return (f"evidence: volume "
                    f"{'muted' if self.muted else 'unmuted'} at "
                    f"{round(self.volume * 100)}% (endpoint read-back)")
        raise ValueError("unknown volume action")

    def now_playing(self, prefer_app=""):
        if self.media.playing is True:
            self.media.position_s = min(
                (self.media.position_s or 0.0) + 0.5, 86400.0)
        return self.media

    def status(self):
        return {"volume": round(self.volume * 100),
                "muted": self.muted is True,
                "media": {"title": self.media.title,
                          "artist": self.media.artist,
                          "playing": self.media.playing is True,
                          "source_app": self.media.source_app},
                "errors": []}

    def media_control(self, action, prefer_app="", text=""):
        if action == "now_playing":
            pass
        elif action == "pause":
            self.media.playing = False
        elif action == "play":
            self.media.playing = True
        elif action in ("next", "previous"):
            if self.media.title != "Next Song":
                self.media = MediaState(
                    "Next Song", "Next Artist", True,
                    self.media.source_app or "Spotify",
                    position_s=0.0, duration_s=200.0)
            else:
                self.media = MediaState(
                    "Song", "Artist", True,
                    self.media.source_app or "Spotify",
                    position_s=0.0, duration_s=210.0)
        elif action in ("seek_back", "seek_forward"):
            secs = float(text)
            pos = self.media.position_s or 0.0
            self.media.position_s = max(
                0.0, pos + (-secs if action == "seek_back" else secs))
            self._record(f"media:{action}:{secs:g}")
            return (f"evidence: playback "
                    f"{'playing' if self.media.playing else 'paused'}"
                    f": {self.media.title} by {self.media.artist}; "
                    f"position {self.media.position_s:g}s ({action} {secs:g}s)")
        else:
            raise ValueError("unknown media action")
        if action != "now_playing":
            self._record(f"media:{action}")
        return (f"evidence: playback "
                f"{'playing' if self.media.playing else 'paused'}"
                f": {self.media.title} by {self.media.artist} "
                f"({self.media.source_app})")


class FakeWindow:
    """pywinauto-window stand-in: records keys/typed text."""

    def __init__(self, audio=None):
        self.keys = []
        self.typed = []
        self.audio = audio
        self.title = "Spotify"

    def exists(self, timeout=0):
        return True

    def window_text(self):
        return self.title

    def descendants(self):
        # Quick-search overlay rows, as the real client
        # exposes them: exact track highlighted first.
        track = FakeElement("Yellow Coldplay Track", "ListItem")
        track.selected = True
        return [FakeElement("What do you want to play?",
                            "ComboBox"), track]

    def rectangle(self):
        class R:
            left, top = 0, 0
            def width(self): return 1200
            def height(self): return 800
        return R()

    def set_focus(self):
        pass

    def type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if keys == "+{ENTER}" and self.audio is not None \
                and any("Yellow" in t for t in self.typed):
            self.audio.media = MediaState(
                "Yellow", "Coldplay", True, "Spotify")
        elif not keys.startswith("{") and "^" not in keys \
                and "%" not in keys and "+" not in keys:
            self.typed.append(keys)


class SimulatedPC:
    """A Windows install that exists only in dictionaries."""

    def __init__(self, tmp_path):
        self.env = {
            "ProgramFiles": r"C:\Program Files",
            "ProgramFiles(x86)": r"C:\Program Files (x86)",
            "LOCALAPPDATA": r"C:\Users\Test\AppData\Local",
            "APPDATA": r"C:\Users\Test\AppData\Roaming",
            "SystemRoot": r"C:\Windows",
            "ProgramData": r"C:\ProgramData",
        }
        self.files = {
            r"C:\Users\Test\AppData\Roaming\Spotify\Spotify.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files\BraveSoftware\Brave-Browser"
            r"\Application\brave.exe",
            r"C:\Windows\System32\notepad.exe",
            r"C:\Windows\System32\calc.exe",
            r"C:\Windows\System32\mspaint.exe",
            r"C:\Windows\explorer.exe",
        }
        self.path_apps = {}
        self.registry = {}
        self.start_menu = tmp_path / "Programs"
        self.start_menu.mkdir(parents=True, exist_ok=True)
        self.launched = []          # (target, argument)
        self.windows = [WindowInfoLite(
            1, "JARVIS", 10, "jarvis.exe", foreground=True,
            rect=(0, 0, 800, 600))]
        self.audio = _FakeAudioBackend()
        self.audio.media = MediaState(
            "Old Song", "Someone", True, "Spotify")
        self.window = FakeWindow(self.audio)
        self.home = tmp_path / "home"
        (self.home / "Downloads").mkdir(parents=True)

    # -- resolution fakes (paths are Windows strings; compare
    #    after normalising separators the way resolve_app does)
    def exists(self, path):
        norm = str(path).replace("/", "\\")
        return norm in self.files

    def which(self, name):
        return self.path_apps.get(name.lower())

    def registry_lookup(self, exe):
        return self.registry.get(exe.lower())

    def resolver(self, raw):
        folder = resolve_folder(raw, home=self.home)
        if folder is not None:
            return folder
        return resolve_app(
            raw, environ=self.env, exists=self.exists,
            which=self.which,
            registry_lookup=self.registry_lookup,
            start_menu_roots=[self.start_menu], scan=False)

    def launcher(self, target, argument="",
                 approved_target=None):
        self.launched.append((target, argument))
        # The launched app's window appears.
        titles = {
            "spotify.exe": ("Spotify", "spotify.exe"),
            "chrome.exe": ("New Tab - Google Chrome",
                           "chrome.exe"),
            "brave.exe": ("New Tab - Brave", "brave.exe"),
            "notepad.exe": ("Untitled - Notepad", "notepad.exe"),
            "calc.exe": ("Calculator", "calculatorapp.exe"),
            "mspaint.exe": ("Untitled - Paint", "mspaint.exe"),
            "explorer.exe": ("File Explorer", "explorer.exe"),
        }
        name = Path(str(target).replace("\\", "/")).name.lower()
        if name in titles:
            title, proc = titles[name]
            if argument and "google.com/search" in argument:
                title = "cats - Google Search - Brave" \
                    if name == "brave.exe" else title
            # Launched app comes to the foreground, exposed:
            # enumeration carries foreground + rect like the
            # real OS list, or final-visual proof is unknown.
            from dataclasses import replace as _replace
            self.windows = [_replace(w, foreground=False)
                            for w in self.windows]
            self.windows.insert(0, WindowInfoLite(
                100 + len(self.windows), title, 200, proc,
                foreground=True, rect=(0, 0, 1200, 800)))
        elif "Downloads" in str(target):
            from dataclasses import replace as _replace
            self.windows = [_replace(w, foreground=False)
                            for w in self.windows]
            self.windows.insert(0, WindowInfoLite(
                300, "Downloads", 200, "explorer.exe",
                foreground=True, rect=(0, 0, 1200, 800)))
        return f"ShellExecute opened {target}"

    def surface(self):
        desktop = DesktopSurface(
            desktop_factory=lambda: _FakeDesktop(self.window),
            launcher=self.launcher,
            window_lister=lambda: list(self.windows),
            audio=_AudioAdapter(self.audio),
            app_resolver=self.resolver,
            sleeper=lambda s: None,
            open_timeout_s=1.0, poll_s=0.01)
        return CompositeSurface(browser=None, desktop=desktop)


class _FakeDesktop:
    def __init__(self, window):
        self._window = window

    def active(self):
        return self._window

    def window(self, title_re=""):
        return self._window


class _AudioAdapter:
    """AudioAdapter shape over the fake backend."""

    def __init__(self, backend):
        self._b = backend

    def media(self, action, prefer_app=""):
        return self._b.media_control(action, prefer_app=prefer_app)

    def volume_control(self, action, value=""):
        return self._b.volume_control(action, value)

    def now_playing(self, prefer_app=""):
        return self._b.now_playing(prefer_app)

    def status(self):
        return self._b.status()


def make_panel(tmp_path, pc, preset="limitless"):
    profile = Profile(user_name="Test", autonomy_preset=preset)
    store = ProfileStore(tmp_path / "profile")
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        surface=pc.surface())
    panel.operator.pace = 0
    return panel


def command(client, text):
    r = client.post("/api/panel/command", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------- matcher
@pytest.mark.parametrize("text,routine", [
    ("Open Spotify and play Yellow by Coldplay", "spotify_play"),
    ("play Yellow by Coldplay on Spotify", "spotify_play"),
    ("please open notepad", "open_app"),
    ("Open File Explorer", "open_app"),
    ("open downloads folder", "open_folder"),
    ("pause music", "media_control"),
    ("next song", "media_control"),
    ("mute", "volume"),
    ("turn the volume up", "volume"),
    ("set volume to 40%", "volume"),
    ("open brave and search for cats", "open_app_search"),
    ("open notepad and type hello world", "open_app_type"),
])
def test_desktop_matcher(text, routine):
    plan = match_desktop_command(text)
    assert plan is not None and plan.routine == routine


@pytest.mark.parametrize("text", [
    "don't open spotify",
    "open spotify but don't play anything",
    "what is the capital of France",
    "open gmail",
    "send a message to mom saying hi",
])
def test_desktop_matcher_rejects(text):
    assert match_desktop_command(text) is None


# ------------------------------------------------------- resolution
def test_app_resolution(tmp_path):
    pc = SimulatedPC(tmp_path)
    cases = {
        "calculator": "calc.exe",
        "paint": "mspaint.exe",
        "brave": "brave.exe",
        "chrome": "chrome.exe",
        "spotify": "Spotify.exe",
        "notepad": "notepad.exe",
        "file explorer": "explorer.exe",
    }
    for raw, exe in cases.items():
        spec = pc.resolver(raw)
        assert spec.target.replace("\\", "/").endswith(exe), raw
    folder = pc.resolver("downloads folder")
    assert folder.kind == "folder"
    assert folder.target.endswith("Downloads")
    with pytest.raises(AppNotFound):
        pc.resolver("definitely not installed app xyz")


def test_app_resolution_start_menu_and_registry(tmp_path):
    pc = SimulatedPC(tmp_path)
    (pc.start_menu / "Some Editor.lnk").write_text(
        "x", encoding="utf-8", newline="")
    spec = pc.resolver("some editor")
    assert spec.kind == "shortcut"
    pc.files.add(r"C:\Apps\thing.exe")
    pc.registry["thing.exe"] = r"C:\Apps\thing.exe"
    spec = pc.resolver("thing")
    assert spec.source == "App Paths registry"


# ------------------------------------------------------- panel E2E
def test_spotify_play_end_to_end(tmp_path):
    pc = SimulatedPC(tmp_path)
    panel = make_panel(tmp_path, pc)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        out = command(c, "Open Spotify and play Yellow by Coldplay")
        assert out["path"] == "desktop"
        assert out["status"] == "done", out
        assert pc.launched and "Spotify.exe" in pc.launched[0][0]
        assert pc.audio.media.title == "Yellow"
        assert pc.audio.media.playing is True
        progress = c.get("/api/panel/progress").json()
        task = [t for t in progress["tasks"]
                if t["id"] == out["progress_id"]][0]
        assert task["state"] == "done"
        assert task["steps_done"] == 2
        events = c.get("/api/panel/progress/events").json()
        kinds = [e["kind"] for e in events["events"]
                 if e["task_id"] == out["progress_id"]]
        assert "task_queued" in kinds
        assert "plan_ready" in kinds
        assert "cursor_intent" in kinds
        assert "task_done" in kinds


@pytest.mark.parametrize("text,exe", [
    ("Open Brave", "brave.exe"),
    ("Open Chrome", "chrome.exe"),
    ("Open Notepad", "notepad.exe"),
    ("Open Calculator", "calc.exe"),
    ("Open Paint", "mspaint.exe"),
    ("Open Explorer", "explorer.exe"),
    ("Open File Explorer", "explorer.exe"),
    ("please open notepad", "notepad.exe"),
])
def test_open_apps_end_to_end(tmp_path, text, exe):
    pc = SimulatedPC(tmp_path)
    panel = make_panel(tmp_path, pc)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        out = command(c, text)
        assert out["status"] == "done", out
        assert any(exe in t for t, _a in pc.launched), pc.launched


def test_open_downloads_and_brave_search(tmp_path):
    pc = SimulatedPC(tmp_path)
    panel = make_panel(tmp_path, pc)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        out = command(c, "open downloads folder")
        assert out["status"] == "done", out
        out = command(c, "open brave and search for cats")
        assert out["status"] == "done", out
        assert any("google.com/search?q=cats" in arg
                   for _t, arg in pc.launched)


def test_media_and_volume_end_to_end(tmp_path):
    pc = SimulatedPC(tmp_path)
    panel = make_panel(tmp_path, pc)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        out = command(c, "pause music")
        assert out["status"] == "done", out
        assert pc.audio.media.playing is False
        out = command(c, "play music")
        assert out["status"] == "done", out
        assert pc.audio.media.playing is True
        out = command(c, "set volume to 40%")
        assert out["status"] == "done", out
        assert pc.audio.volume == pytest.approx(0.4)
        out = command(c, "mute")
        assert out["status"] == "done", out
        assert pc.audio.muted is True
        out = command(c, "next song")
        assert out["status"] == "done", out
        assert "media:next" in pc.audio.actions


def test_observe_failure_is_not_500(tmp_path):
    """The T02 traceback path: desktop observe raises."""
    pc = SimulatedPC(tmp_path)

    class ExplodingDesktop:
        name = "desktop"
        def observe(self):
            raise RuntimeError("active window gone")
        def open(self, target, argument=""):
            raise RuntimeError("active window gone")
        def click(self, e): pass
        def type_text(self, e, t, **k): pass
        def press_key(self, k): pass
        def scroll(self, d="down", a=3): pass
        def screenshot(self): return "x"

    profile = Profile(user_name="Test", autonomy_preset="limitless")
    store = ProfileStore(tmp_path / "profile")
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        surface=CompositeSurface(browser=None,
                                 desktop=ExplodingDesktop()))
    panel.operator.pace = 0
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as c:
        r = c.post("/api/panel/command", json={
            "text": "Open Spotify and play Yellow by Coldplay"})
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["status"] in ("failed", "error")
        assert out["progress_id"]
        progress = c.get("/api/panel/progress").json()
        task = [t for t in progress["tasks"]
                if t["id"] == out["progress_id"]][0]
        # Terminal, not stuck running.
        assert task["state"] in ("error", "unverified")


def test_approval_once_executes(tmp_path):
    """Balanced preset: system_control asks first; approving once
    must actually run the routine (gate must not re-ask)."""
    pc = SimulatedPC(tmp_path)
    panel = make_panel(tmp_path, pc, preset="balanced")
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        out = command(c, "Open Notepad")
        assert out["status"] == "waiting_approval", out
        task_id = out["task"]["id"]
        approvals = c.get("/api/panel/approvals").json()
        pending = [a for a in approvals["approvals"]
                   if a["status"] == "pending"]
        assert pending
        r = c.post(f"/api/panel/approvals/{pending[0]["id"]}/decide",
                   json={"decision": "once"})
        assert r.status_code == 200, r.text
        deadline = time.time() + 5
        status = ""
        while time.time() < deadline:
            task = c.get(f"/api/panel/tasks/{task_id}").json()["task"]
            status = task["status"]
            if status in ("done", "error", "unverified"):
                break
            time.sleep(0.05)
        assert status == "done", task
        assert any("notepad.exe" in t for t, _a in pc.launched)
        progress = c.get("/api/panel/progress").json()
        mine = [t for t in progress["tasks"] if t["id"] == task_id]
        assert len(mine) == 1 and mine[0]["state"] == "done"


def test_uninstalled_app_honest_error(tmp_path):
    pc = SimulatedPC(tmp_path)
    panel = make_panel(tmp_path, pc)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        out = command(c, "open zzznotinstalled")
        assert out["status"] == "failed", out
        assert "couldn't find" in out["operator"]["detail"]
        # Non-retryable: exactly one attempt, no relaunch loop.
        assert out["operator"]["steps"][0]["attempts"] == 1
