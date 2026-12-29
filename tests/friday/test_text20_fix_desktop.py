"""PC smoke 2026-12-21 desktop/file/cursor regressions.

T01: Calculator+Paint opened, "Opening explorer" errored, no
explorer.exe File Explorer window (a rustyfiles window was
present; explorer.exe is the shell).  T10: Notepad write+save
still 'running' at check, file missing, Untitled Notepad open;
reopen parsed "[path] so I can see it" as an app.  Virtual
cursor never shown in any task (phases=[] labels=[]) despite
progress cards.
"""
from __future__ import annotations

import time
from pathlib import Path as _Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.brain.planner import GoalPlanner
from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.overlay.cursor import VirtualCursor
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.progress import ProgressTracker
from friday.profile import (CredentialBroker, InMemoryBackend,
                            Profile, ProfileGate, ProfileStore)
from friday.windows.app_launch import (
    LaunchSpec, WindowInfoLite, match_new_window, resolve_app,
    resolve_folder)
from friday.windows.real_backends import shell_launch


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


# ------------------------------------------------------------ explorer
_HOME = _Path(r"C:\Users\Test")


def _resolver(raw):
    folder = resolve_folder(raw, home=_HOME)
    if folder is not None:
        return folder
    return resolve_app(
        raw,
        environ={"SystemRoot": r"C:\Windows",
                 "LOCALAPPDATA": r"C:\Users\Test\AppData\Local"},
        exists=lambda p: str(p).replace("/", "\\") in {
            r"C:\Windows\explorer.exe",
            r"C:\Windows\System32\notepad.exe",
            r"C:\Users\Test\AppData\Local\Programs\RustyFiles\rustyfiles.exe"},
        which=lambda name: None,
        registry_lookup=lambda name: None,
        start_menu_roots=[], scan=False)


def _surface(windows, launcher, timeout=1.0):
    return DesktopSurface(
        desktop_factory=lambda: None, launcher=launcher,
        window_lister=lambda: list(windows),
        app_resolver=_resolver, sleeper=lambda s: None,
        open_timeout_s=timeout, poll_s=0.01)


def test_explorer_opens_new_window_with_shell_argument():
    windows = [
        WindowInfoLite(1, "Program Manager", 100, "explorer.exe"),
        WindowInfoLite(2, "Downloads", 300, "rustyfiles.exe"),
        WindowInfoLite(3, "Documents", 100, "explorer.exe"),
    ]
    launched = []

    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        # Only an explicit folder/shell argument opens a window;
        # bare explorer.exe (the running shell) opens nothing.
        if argument:
            windows.append(WindowInfoLite(
                4, "This PC", 100, "explorer.exe"))
        return "ok"

    evidence = _surface(windows, launcher).open("explorer")
    assert launched[0][0].replace("/", "\\") == \
        r"C:\Windows\explorer.exe"
    assert launched[0][1] == "shell:MyComputerFolder"
    assert "new window" in evidence and "This PC" in evidence


def test_explorer_old_window_and_rustyfiles_do_not_prove_open():
    windows = [
        WindowInfoLite(1, "Program Manager", 100, "explorer.exe"),
        WindowInfoLite(3, "Documents", 100, "explorer.exe"),
    ]
    launched = []

    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        # A third-party file manager window is not Explorer.
        windows.append(WindowInfoLite(
            10 + len(launched), "Home", 300, "rustyfiles.exe"))
        return "ok"

    with pytest.raises(SurfaceUnavailable, match="no new"):
        _surface(windows, launcher, timeout=0.2).open("explorer")
    # One relaunch with the alternate (home folder) argument was
    # tried inside the same timeout before failing honestly.
    assert launched[0][1] == "shell:MyComputerFolder"
    assert len(launched) == 2
    assert launched[1][1] != "shell:MyComputerFolder"


def test_folder_opens_via_explorer_exe_not_default_file_manager():
    windows = [WindowInfoLite(2, "Downloads", 300,
                              "rustyfiles.exe")]
    launched = []

    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        windows.append(WindowInfoLite(
            5, "Downloads", 100, "explorer.exe"))
        return "ok"

    evidence = _surface(windows, launcher).open("downloads")
    assert launched[0][0].replace("/", "\\") == \
        r"C:\Windows\explorer.exe"
    assert launched[0][1].endswith("Downloads")
    assert "new window" in evidence


def test_match_new_window_rejects_shell_and_other_file_manager():
    spec = LaunchSpec("File Explorer", r"C:\Windows\explorer.exe",
                      "exe", ("explorer.exe",),
                      ("file explorer", "this pc", "home"))
    before = [WindowInfoLite(1, "Program Manager", 1,
                             "explorer.exe")]
    after = before + [
        WindowInfoLite(2, "Home", 2, "rustyfiles.exe"),
        WindowInfoLite(3, "Program Manager", 1, "explorer.exe"),
    ]
    assert match_new_window(spec, after, before) is None
    after.append(WindowInfoLite(4, "This PC", 1, "explorer.exe"))
    assert match_new_window(spec, after, before).hwnd == 4


def test_shell_launch_shell_folder_argument_allowlist():
    calls = []

    def fake_execute(hwnd, op, target, params, cwd, show):
        calls.append((target, params))
        return 42

    shell_launch(r"C:\Windows\explorer.exe",
                 shell_execute=fake_execute,
                 approved_target=r"C:\Windows\explorer.exe",
                 argument="shell:MyComputerFolder")
    assert calls == [(r"C:\Windows\explorer.exe",
                      "shell:MyComputerFolder")]
    with pytest.raises(RuntimeError, match="refusing"):
        shell_launch(r"C:\Windows\explorer.exe",
                     shell_execute=fake_execute,
                     approved_target=r"C:\Windows\explorer.exe",
                     argument="shell:Startup")


# ------------------------------------------------------------ notepad
def test_write_file_creates_parent_exact_lines_opens_notepad(tmp_path):
    windows = [WindowInfoLite(1, "Untitled - Notepad", 7,
                              "notepad.exe")]
    launched = []

    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        name = argument.replace("\\", "/").rsplit("/", 1)[-1]
        windows.append(WindowInfoLite(
            2, f"{name} - Notepad", 7, "notepad.exe"))
        return "ok"

    path = tmp_path / "JARVIS-Text20" / "note-abc123.txt"
    evidence = _surface(windows, launcher).write_file(
        str(path), "first line alpha\nsecond line beta")
    assert path.read_text(encoding="utf-8") == \
        "first line alpha\nsecond line beta"
    assert path.read_text(encoding="utf-8").splitlines() == [
        "first line alpha", "second line beta"]
    assert launched[0][0].endswith("notepad.exe")
    assert launched[0][1] == str(path)
    assert "read back verified" in evidence
    assert "note-abc123.txt - Notepad" in evidence


def test_write_file_refuses_unc_and_ads(tmp_path):
    surface = _surface([], lambda *a, **k: "ok")
    with pytest.raises(SurfaceUnavailable):
        surface.write_file(r"\\server\share\note.txt", "x")
    with pytest.raises(SurfaceUnavailable):
        surface.write_file(str(tmp_path / "note.txt") + ":ads", "x")


def test_planner_reopen_extracts_path_from_sentence():
    path = (r"C:\Users\Test\Documents\JARVIS-Text20"
            r"\note-abc123.txt")
    for goal in (
            f"Close that file and open it again from {path} "
            "so I can see it",
            f"Open {path} so I can see it",
            f"reopen {path} please",
            f"open the file {path} in notepad",
            f"Open {path}"):
        plan = GoalPlanner().plan_sync(goal)
        # Close/reopen wording emits a real close+reopen step
        # (smoke T10); plain open wording stays an open. Either
        # way the extracted target is exactly the path.
        opens = [s.target for s in plan.steps
                 if s.action in ("open", "close_reopen_file")]
        assert opens == [path], (goal, plan.steps)
        if goal.lower().startswith(("close", "reopen")):
            assert [s.action for s in plan.steps] == [
                "close_reopen_file"], (goal, plan.steps)


def test_planner_write_save_trailing_clause_not_in_path():
    path = r"C:\Users\Test\My Documents\note.txt"
    plan = GoalPlanner().plan_sync(
        "Open Notepad and write these two lines exactly: "
        "first line alpha and second line beta, "
        f"then save the file as {path} please")
    assert [(s.action, s.target) for s in plan.steps] == [
        ("write_file", path)]
    assert plan.steps[0].text == "alpha\nbeta"


# ------------------------------------------------------------ cursor
class _FakeDesktop:
    name = "desktop"

    def __init__(self):
        self.title = "Desktop"
        self.actions = []

    def observe(self):
        return Observation(
            surface="desktop", title=self.title, text=self.title,
            geometry={"window_rect_screen": [100, 100, 1000, 700],
                      "window_minimized": False,
                      "page_visible": True})

    def open(self, target, argument=""):
        self.actions.append(("open", target))
        self.title = {"calc": "Calculator", "mspaint": "Paint",
                      "explorer": "This PC"}.get(target, target)
        return f"evidence: {self.title} window is open"

    def close_and_reopen_file(self, path):
        self.actions.append(("close_reopen_file", path))
        name = path.rsplit("\\", 1)[-1]
        self.title = name + " - Notepad"
        return (f"evidence: closed tab and reopened {name}; "
                "exact tab selected, editor content exact "
                "against disk, no blocking dialog")

    def write_file(self, path, content):
        self.actions.append(("write_file", path))
        name = path.rsplit("\\", 1)[-1]
        self.title = name + " - Notepad"
        return (f"evidence: wrote {name} exactly; "
                f"{name} - Notepad window is open")

    def click(self, element):
        self.actions.append(("click", element))

    def type_text(self, element, text, **kwargs):
        self.actions.append(("type", text))

    def press_key(self, key):
        self.actions.append(("key", key))
        return "key sent"

    def scroll(self, direction="down", amount=3):
        pass

    def screenshot(self):
        return "/tmp/fake.png"


def _visible_intents(tracker):
    return [e["data"] for e in tracker.events_since(0)["events"]
            if e["kind"] == "cursor_intent" and e["data"]["visible"]]


def test_desktop_steps_show_virtual_cursor_phases_and_labels():
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    operator = HumanOperator(
        _FakeDesktop(), ProfileGate(profile), pace_seconds=0,
        sleeper=lambda s: None, progress=tracker, cursor=cursor)
    result = operator.run(
        "Open Calculator, Paint and File Explorer for me",
        "files",
        [RoutineStep("open", "calc", expect="Calculator"),
         RoutineStep("open", "mspaint", expect="Paint"),
         RoutineStep("open", "explorer", expect="File Explorer")])
    assert result.ok, result.detail
    visible = _visible_intents(tracker)
    phases = [i["phase"] for i in visible]
    labels = [i["label"] for i in visible]
    assert phases.count("moving") >= 3, visible
    assert "success" in phases
    assert any("File Explorer" in label for label in labels), labels
    assert not any(label == "Opening explorer" for label in labels), labels
    assert all(i["target"] for i in visible)

    tracker2 = ProgressTracker()
    cursor2 = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    operator2 = HumanOperator(
        _FakeDesktop(), ProfileGate(profile), pace_seconds=0,
        sleeper=lambda s: None, progress=tracker2, cursor=cursor2)
    result = operator2.run(
        "write note", "files",
        [RoutineStep(
            "write_file",
            r"C:\Users\Test\Documents\JARVIS-Text20\note-x.txt",
            text="alpha\nbeta", expect="note-x.txt")])
    assert result.ok, result.detail
    visible = _visible_intents(tracker2)
    # Round6 decision: docked status type (no editor yet,
    # delivery none) then the post-step anchored type at the
    # real editor window is the intentional observable move,
    # not a duplicate -- different target/delivery/reason.
    assert [i["phase"] for i in visible] == [
        "type", "type", "success"]
    assert visible[0]["delivery"] == "none"
    assert visible[1]["delivery"] == "foreground"
    assert visible[0]["target"] != visible[1]["target"]
    assert visible[0]["label"] == "Writing note-x.txt"


def test_panel_t01_t10_sequence_cursor_visible(tmp_path):
    surface = _FakeDesktop()
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        surface=surface)
    panel.operator.pace = 0
    panel.cursor.set_monitors([
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    path = (r"C:\Users\Test\Documents\JARVIS-Text20"
            r"\note-abc123.txt")
    commands = [
        "Open Calculator, Paint and File Explorer for me",
        ("Open Notepad and write these two lines exactly: "
         "first line TOKEN123 and second line beta, "
         f"then save the file as {path}"),
        f"Close that file and open it again from {path} "
        "so I can see it",
    ]
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as client:
        for command in commands:
            response = client.post("/api/panel/command",
                                   json={"text": command})
            assert response.status_code == 200, response.text
            deadline = time.time() + 10
            while time.time() < deadline:
                tasks = [t for t in panel.tasks.values()
                         if t.goal == command]
                if not tasks or tasks[-1].status not in (
                        "queued", "running"):
                    break
                time.sleep(0.02)
            tasks = [t for t in panel.tasks.values()
                     if t.goal == command]
            if tasks:
                assert tasks[-1].status == "done", (
                    command, tasks[-1].result)
    assert ("open", "explorer") in surface.actions
    assert ("write_file", path) in surface.actions
    # Close+reopen acted on the extracted path, not
    # path+purpose clause, as a real close+reopen.
    assert ("close_reopen_file", path) in surface.actions
    assert not any("so I can see it" in str(target)
                   for _action, target in surface.actions)
    visible = _visible_intents(panel.progress)
    phases = [i["phase"] for i in visible]
    labels = [i["label"] for i in visible]
    assert phases and labels, visible
    assert "moving" in phases and "type" in phases
    assert any("File Explorer" in label for label in labels), labels
    assert not any(label == "Opening explorer" for label in labels), labels


def test_preferred_file_manager_replaces_explorer():
    """Profile apps.file_manager=RustyFiles: file-manager and folder
    tasks launch RustyFiles, never forced Explorer."""
    windows = []
    launched = []
    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        windows.append(WindowInfoLite(9, "Home", 300, "rustyfiles.exe"))
        return "ok"
    surf = DesktopSurface(
        desktop_factory=lambda: None, launcher=launcher,
        window_lister=lambda: list(windows), app_resolver=_resolver,
        sleeper=lambda s: None, open_timeout_s=1.0, poll_s=0.01,
        file_manager="RustyFiles")
    evidence = surf.open("file manager")
    assert launched[0][0].replace("/", "\\").endswith("rustyfiles.exe")
    assert "RustyFiles" in evidence
    launched.clear()
    evidence = surf.open("downloads")
    assert launched[0][0].replace("/", "\\").endswith("rustyfiles.exe")
    assert launched[0][1].endswith("Downloads")
