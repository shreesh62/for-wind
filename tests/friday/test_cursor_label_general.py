"""Cursor/progress labels name what will actually open.

PC smoke T01 PASS but the label said "Opening explorer" while
the profile's preferred file manager (RustyFiles) opened.  The
fix is general: labels resolve through the profile's preferred
apps and canonical display names for any app / file-manager /
browser / media target -- never a stale planner token.
"""
from __future__ import annotations

import pytest

from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface
from friday.overlay.cursor import VirtualCursor
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.privacy import step_label
from friday.overlay.progress import ProgressTracker
from friday.overlay.render import draw_commands, progress_card_commands
from friday.profile import Profile, ProfileGate
from friday.windows.app_launch import (
    LaunchSpec, WindowInfoLite, resolved_display_name)
from friday.wiring import CompositeSurface


# ------------------------------------------------------- canonical ids
@pytest.mark.parametrize("target,label", [
    ("explorer", "Opening File Explorer"),
    ("file explorer", "Opening File Explorer"),
    ("file manager", "Opening File Explorer"),
    ("calc", "Opening Calculator"),
    ("mspaint", "Opening Paint"),
    ("msedge", "Opening Microsoft Edge"),
    ("chrome", "Opening Google Chrome"),
    ("brave", "Opening Brave"),
    ("spotify", "Opening Spotify"),
    ("wt", "Opening Windows Terminal"),
    ("taskmgr", "Opening Task Manager"),
    ("winword", "Opening Word"),
    ("code", "Opening Visual Studio Code"),
    ("downloads", "Opening Downloads"),
    ("ms-calculator:", "Opening Calculator"),
    ("https://mail.google.com/inbox?x=1",
     "Opening mail.google.com"),
    (r"C:\Users\Test\Documents\note.txt", "Opening note.txt"),
    ("YouTube", "Opening YouTube"),      # unknown casing kept
    ("SomeApp", "Opening SomeApp"),
])
def test_open_label_canonicalises_known_targets(target, label):
    assert step_label("open", target) == label


@pytest.mark.parametrize("action,target,label", [
    ("media", "pause", "Pausing music"),
    ("media", "play", "Playing music"),
    ("media", "next", "Next track"),
    ("media", "previous", "Previous track"),
    ("volume", "up", "Turning volume up"),
    ("volume", "mute", "Muting volume"),
    ("volume", "set", "Setting volume"),
    ("brightness", "down", "Turning brightness down"),
    ("paint_draw", "house", "Drawing house"),
    ("video_edit", "clip", "Editing clip"),
])
def test_media_volume_labels_are_plain_language(action, target,
                                                label):
    assert step_label(action, target) == label


# ------------------------------------------------- preferred app roles
@pytest.mark.parametrize("prefs,target,label", [
    # File-manager role: Explorer/folder tasks redirect, label
    # mirrors the redirect, whatever the chosen manager is.
    ({"file_manager": "RustyFiles"}, "explorer", "RustyFiles"),
    ({"file_manager": "RustyFiles"}, "file explorer", "RustyFiles"),
    ({"file_manager": "RustyFiles"}, "downloads",
     "Downloads in RustyFiles"),
    ({"apps.file_manager": "Files"}, "explorer", "Files"),
    ({"file_manager": "myFiles"}, "explorer", "myFiles"),
    ({}, "explorer", "File Explorer"),
    # Generic role targets resolve to the preferred app...
    ({"browser": "Brave"}, "browser", "Brave"),
    ({"browser": "Firefox"}, "web browser", "Firefox"),
    ({"media_player": "VLC"}, "music app", "VLC"),
    ({"text_editor": "Notepad++"}, "text editor", "Notepad++"),
    # ...but an explicitly named app keeps its own name.
    ({"browser": "Brave"}, "chrome", "Google Chrome"),
    ({"media_player": "VLC"}, "spotify", "Spotify"),
    ({"text_editor": "Notepad++"}, "notepad", "Notepad"),
    # Unrelated preferences never leak into a label.
    ({"file_manager": "RustyFiles"}, "spotify", "Spotify"),
    ({"file_manager": "RustyFiles"}, "brave", "Brave"),
])
def test_resolved_display_name_uses_profile_preferences(
        prefs, target, label):
    assert resolved_display_name(target, prefs) == label


# ------------------------------------------- surface label == launch
def _surface(prefs, launched, windows):
    def resolver(raw):
        name = resolved_display_name(raw)
        exe = name.lower().replace(" ", "") + ".exe"
        return LaunchSpec(name, rf"C:\Apps\{exe}", "exe",
                          (exe,), (name.lower(),), "fake")

    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        exe = target.replace("/", "\\").rsplit("\\", 1)[-1]
        windows.append(WindowInfoLite(
            len(windows) + 10, exe[:-4], 300, exe.lower()))
        return "ok"

    return DesktopSurface(
        desktop_factory=lambda: None, launcher=launcher,
        window_lister=lambda: list(windows),
        app_resolver=resolver, sleeper=lambda s: None,
        open_timeout_s=1.0, poll_s=0.01, preferred_apps=prefs)


@pytest.mark.parametrize("prefs,target,launched_exe,label", [
    ({"file_manager": "RustyFiles"}, "explorer",
     "rustyfiles.exe", "RustyFiles"),
    ({"browser": "Brave"}, "browser", "brave.exe", "Brave"),
    ({"media_player": "VLC"}, "music app", "vlc.exe", "VLC"),
    ({"browser": "Brave"}, "chrome", "googlechrome.exe",
     "Google Chrome"),
])
def test_surface_label_matches_launched_app(
        prefs, target, launched_exe, label):
    launched, windows = [], []
    surf = _surface(prefs, launched, windows)
    assert surf.display_name_for(target) == label
    evidence = surf.open(target)
    assert launched[0][0].replace("/", "\\").endswith(launched_exe)
    assert label in evidence


def test_composite_surface_delegates_label_resolution():
    launched, windows = [], []
    desktop = _surface({"file_manager": "RustyFiles"},
                       launched, windows)
    composite = CompositeSurface(browser=None, desktop=desktop)
    assert composite.display_name_for("explorer") == "RustyFiles"
    assert composite.display_name_for("downloads") == \
        "Downloads in RustyFiles"
    assert composite.display_name_for(
        "https://www.youtube.com/watch?v=x") == "www.youtube.com"
    assert composite.display_name_for(
        "brave", "https://www.google.com/search?q=x") == "Brave"


# -------------------------------------- executor progress + cursor
class _FakeDesktop:
    name = "desktop"

    def __init__(self, prefs):
        self.prefs = prefs
        self.actions = []

    def display_name_for(self, target, argument=""):
        return resolved_display_name(target, self.prefs)

    def observe(self):
        return Observation(
            surface="desktop", title="Desktop", text="Desktop",
            geometry={"window_rect_screen": [100, 100, 1000, 700]})

    def open(self, target, argument=""):
        self.actions.append(("open", target))
        return f"evidence: {self.display_name_for(target)} " \
               "window is open"

    def click(self, element):
        pass

    def type_text(self, element, text, **kwargs):
        pass

    def press_key(self, key):
        return "key sent"

    def scroll(self, direction="down", amount=3):
        pass

    def screenshot(self):
        return "/tmp/fake.png"


@pytest.mark.parametrize("prefs,manager", [
    ({"file_manager": "RustyFiles"}, "RustyFiles"),
    ({"file_manager": "Files"}, "Files"),
    ({}, "File Explorer"),
])
def test_executor_labels_name_preferred_file_manager(prefs,
                                                     manager):
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    operator = HumanOperator(
        _FakeDesktop(prefs),
        ProfileGate(Profile(user_name="Test",
                            autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None,
        progress=tracker, cursor=cursor)
    result = operator.run(
        "Open Calculator, Paint and File Explorer for me",
        "files",
        [RoutineStep("open", "calc", expect="Calculator"),
         RoutineStep("open", "mspaint", expect="Paint"),
         RoutineStep("open", "explorer", expect="File Explorer"),
         RoutineStep("open", "downloads", expect="Downloads")])
    assert result.ok, result.detail
    events = tracker.events_since(0)["events"]
    plan = [e["data"]["steps"] for e in events
            if e["kind"] == "plan_ready"][0]
    started = [e["data"]["label"] for e in events
               if e["kind"] == "step_started"]
    cursor_labels = [e["data"]["label"] for e in events
                     if e["kind"] == "cursor_intent"
                     and e["data"]["visible"]]
    for labels in (plan, started, cursor_labels):
        assert f"Opening {manager}" in labels, labels
        assert "Opening Calculator" in labels, labels
        assert "Opening Paint" in labels, labels
        assert not any(
            label in ("Opening explorer", "Opening calc",
                      "Opening mspaint") for label in labels), labels
    if manager != "File Explorer":
        assert f"Opening Downloads in {manager}" in plan, plan
        assert not any("Explorer" in label for label in plan), plan


# ------------------------------------------------------ render clipping
def test_label_pill_text_truncates_inside_pill():
    frame = {"visible": True, "x": 900, "y": 500,
             "label": "Opening " + "VeryLongAppName" * 6,
             "color": "#39d0ff", "glyph": "arrow", "opacity": 1.0}
    commands = draw_commands(frame, bounds=Rect(0, 0, 1280, 800))
    pill = [c for c in commands if c["op"] == "round_rect"][0]
    text = [c for c in commands if c["op"] == "text"][0]
    assert text["text"].endswith("…")
    assert pill["rect"]["x"] + pill["rect"]["w"] <= 1280 - 6 + 1


def test_progress_card_clamps_to_small_bounds():
    card = {"goal": "Open Calculator, Paint and File Explorer",
            "state": "running", "steps_total": 3,
            "steps_done": 1, "elapsed_s": 5,
            "current_step": {"label": "Opening RustyFiles"}}
    commands = progress_card_commands(card, Rect(0, 0, 320, 200))
    rect = commands[0]["rect"]
    assert rect["x"] >= 0 and rect["y"] >= 0
    assert rect["x"] + rect["w"] <= 320
    assert rect["y"] + rect["h"] <= 200
