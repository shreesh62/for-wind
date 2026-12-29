"""PC smoke 20261221-052909 defects, fixed generally.

T01 apps opened but virtual_cursor_shown FAIL phases=[]; T10 file
exact but cursor FAIL, stale Notepad "Cannot find" modal over the
reopened file, reopen unattributable; progress card clipped at
the right edge and stale at 0/1 steps.  T02/T03 (slow media)
passed -- fast deterministic routines were invisible.

Holdouts throughout: other app combinations, other modal
wordings/buttons, embedded dialogs, other monitor layouts,
long/wide card text, terminal error cards.
"""
from __future__ import annotations

import time

import pytest

from friday.human.desktop_routines import match_desktop_command
from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import (
    DesktopSurface, SurfaceUnavailable,
    stale_dialog_dismiss_button, stale_dialog_missing_path)
from friday.overlay.cursor import OverlaySettings, VirtualCursor
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.progress import ProgressTracker
from friday.overlay.render import (
    estimate_text_width, progress_card_commands)
from friday.overlay.win32_overlay import Win32OverlayService
from friday.profile import Profile, ProfileGate
from friday.windows.app_launch import WindowInfoLite


# ------------------------------------------------------- multi-open
@pytest.mark.parametrize("command,apps", [
    ("Open Calculator, Paint and my file manager for me",
     ["calculator", "paint", "explorer"]),
    ("Open Calculator and Paint", ["calculator", "paint"]),
    ("launch notepad, calculator and paint please",
     ["notepad", "calculator", "paint"]),
    ("open my browser and my file manager",
     ["browser", "explorer"]),
    ("Open Discord and Telegram at once",
     ["discord", "telegram"]),
    ("Open Downloads and Documents", ["downloads", "documents"]),
    ("start task manager, settings and terminal",
     ["task manager", "settings", "terminal"]),
])
def test_multi_open_deterministic(command, apps):
    plan = match_desktop_command(command)
    assert plan is not None, command
    assert plan.routine == "open_apps"
    assert [s.target for s in plan.steps] == apps
    assert all(s.action == "open" and s.expect for s in plan.steps)


@pytest.mark.parametrize("command,routine", [
    ("Open Calculator and calculate 2+2", "open_app_calculate"),
    ("Open Brave and search for ESP32 sensors",
     "open_app_search"),
    ("Open Notepad and type hello", "open_app_type"),
    ("Open Spotify and play Yellow by Coldplay", "spotify_play"),
])
def test_compound_commands_not_multi_open(command, routine):
    plan = match_desktop_command(command)
    assert plan is not None and plan.routine == routine


def test_multi_open_negation_never_matches():
    assert match_desktop_command(
        "don't open calculator and paint") is None


# ------------------------------------------------- cursor visibility
class _FastDesktop:
    """Already-open apps / instant file write: the fast shape
    that produced phases=[] on the PC."""

    name = "desktop"

    def __init__(self):
        self.actions = []
        self.last_target_rect = (300.0, 200.0, 900.0, 600.0)

    def observe(self):
        return Observation(surface="desktop", title="Desktop")

    def open(self, target, argument=""):
        self.actions.append(("open", target))
        return f"evidence: {target} window is open"

    def write_file(self, path, content):
        self.actions.append(("write_file", path))
        return ("evidence: wrote "
                + path.replace("\\", "/").rsplit("/", 1)[-1]
                + " exactly; Notepad window is open")

    def close_and_reopen_file(self, path):
        self.actions.append(("close_reopen_file", path))
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        return (f"evidence: closed tab and reopened {name}; "
                "exact tab selected, editor content exact "
                "against disk, no blocking dialog")


def _operator(surface, tracker, cursor):
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    return HumanOperator(
        surface, ProfileGate(profile), pace_seconds=0,
        sleeper=lambda s: None, progress=tracker, cursor=cursor)


def _visible(tracker):
    return [e["data"] for e in tracker.events_since(0)["events"]
            if e["kind"] == "cursor_intent" and e["data"]["visible"]]


def test_fast_routine_cursor_anchored_without_monitors():
    # Monitor enumeration failed (no monitors known): the
    # post-step anchor from the real resulting window still
    # shows the cursor with phase + label + target.
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[])
    surface = _FastDesktop()
    result = _operator(surface, tracker, cursor).run(
        "Open Calculator, Paint and my file manager for me",
        "system_control",
        [RoutineStep("open", "calculator", expect="Calculator"),
         RoutineStep("open", "paint", expect="Paint"),
         RoutineStep("open", "explorer", expect="File Explorer")])
    assert result.ok, result.detail
    visible = _visible(tracker)
    phases = [i["phase"] for i in visible]
    labels = [i["label"] for i in visible]
    assert phases and "success" in phases
    assert any("Calculator" in label for label in labels)
    assert all(i["target"] for i in visible)
    # Anchored at the resulting window centre, not screen centre.
    assert any(i["target"] == {"x": 750.0, "y": 500.0}
               for i in visible)
    assert cursor.status()["visible"] is True
    assert cursor.status()["pending_phase"] == "success"


def test_write_file_cursor_phases_and_terminal_steps():
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080),
                work_rect=Rect(0, 0, 1920, 1040), primary=True)])
    result = _operator(_FastDesktop(), tracker, cursor).run(
        "write note", "files",
        [RoutineStep("write_file", r"C:\notes\note-x.txt",
                     text="alpha\nbeta", expect="note-x.txt")])
    assert result.ok, result.detail
    visible = _visible(tracker)
    assert [i["phase"] for i in visible][-1] == "success"
    assert any(i["phase"] == "type" for i in visible)
    task = tracker.get(result.task_id)
    assert task["state"] == "done"
    assert task["steps_done"] == task["steps_total"] == 1


def test_status_phase_holds_long_enough_to_be_seen():
    now = [100.0]
    cursor = VirtualCursor(
        OverlaySettings(idle_hide_s=1.0, status_hold_s=3.5),
        monitors=[Monitor(Rect(0, 0, 1920, 1080), primary=True)],
        clock=lambda: now[0])
    cursor.intent("t", "success", Rect(400, 300, 200, 100),
                  label="Done")
    now[0] += 2.0          # past idle hide, inside status hold
    frame = cursor.tick()
    assert frame["visible"] is True
    assert cursor.status()["visible"] is True
    assert cursor.active is True
    assert cursor.animating is False   # settled: no 60fps loop
    now[0] += 2.0          # past the hold
    assert cursor.tick()["visible"] is False


def test_set_monitors_never_wipes_known_geometry():
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    cursor.set_monitors([])      # failed re-enumeration
    assert len(cursor.monitors) == 1
    cursor.set_monitors([
        Monitor(Rect(-1920, 0, 1920, 1080), primary=False),
        Monitor(Rect(0, 0, 2560, 1440), primary=True)])
    assert len(cursor.monitors) == 2


# ---------------------------------------------------- progress card
@pytest.mark.parametrize("bounds", [
    Rect(0, 0, 1920, 1040),          # primary work area
    Rect(-1920, 0, 1920, 1040),      # monitor left of primary
    Rect(1920, 120, 1280, 800),      # offset secondary
    Rect(0, 0, 800, 600),            # small display
    Rect(40, 30, 320, 200),          # tiny work area
    Rect(0, 0, 180, 90),             # degenerate
])
def test_progress_card_always_inside_work_area(bounds):
    card = {
        "goal": "Open Calculator, Paint and my file manager "
                "for me please right now",
        "state": "running",
        "current_step": {"label":
                         "Opening RustyFiles and checking the "
                         "window appeared in the foreground"},
        "steps_done": 0, "steps_total": 1, "elapsed_s": 754}
    commands = progress_card_commands(card, bounds)
    rect = commands[0]["rect"]
    assert rect["x"] >= bounds.x
    assert rect["y"] >= bounds.y
    assert rect["x"] + rect["w"] <= bounds.right + 0.01
    assert rect["y"] + rect["h"] <= bounds.bottom + 0.01
    for cmd in commands:
        if cmd["op"] == "text":
            width = estimate_text_width(cmd["text"], cmd["size"])
            assert width <= cmd["max_width"] + 1
            left = cmd["x"] - width if cmd["anchor"] == "rm" \
                else cmd["x"]
            assert left >= rect["x"] - 0.01
            assert left + width <= rect["x"] + rect["w"] + 0.01
        if cmd["op"] == "circle":
            assert rect["x"] <= cmd["x"] <= rect["x"] + rect["w"]


def test_progress_card_wraps_then_ellipsises():
    card = {"goal": "Summarise my unread emails and draft "
                    "replies to the important ones today",
            "state": "running",
            "current_step": {"label": "Reading the third message "
                                      "in the inbox thread now"},
            "steps_done": 2, "steps_total": 5, "elapsed_s": 9}
    commands = progress_card_commands(card, Rect(0, 0, 1920, 1040))
    goal = [c["text"] for c in commands if c["op"] == "text"
            and c["size"] == 14.5]
    assert len(goal) == 2
    assert " ".join(goal).startswith("Summarise my unread")
    # Terminal card: final counts, Done state word via accent.
    done = dict(card, state="done", steps_done=5,
                current_step=None, detail="Done")
    texts = [c["text"] for c in progress_card_commands(
        done, Rect(0, 0, 1920, 1040)) if c["op"] == "text"]
    assert "5/5 steps" in texts


def test_progress_card_many_steps_dots_fit():
    card = {"goal": "Long job", "state": "running",
            "current_step": {"label": "Step forty"},
            "steps_done": 40, "steps_total": 80, "elapsed_s": 60}
    commands = progress_card_commands(card, Rect(0, 0, 1920, 1040))
    rect = commands[0]["rect"]
    dots = [c for c in commands if c["op"] == "circle"]
    count = next(c for c in commands if c["op"] == "text"
                 and c["text"] == "40/80 steps")
    count_left = count["x"] - estimate_text_width(
        count["text"], count["size"])
    assert dots and all(c["x"] < count_left for c in dots)
    assert all(rect["x"] <= c["x"] <= rect["x"] + rect["w"]
               for c in dots)


def test_terminal_card_shown_then_hides():
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080),
                work_rect=Rect(0, 0, 1920, 1040), primary=True)])
    service = Win32OverlayService(cursor, tracker)
    tid = tracker.create_task("write note")
    tracker.task_started(tid)
    tracker.plan_ready(tid, [{"action": "write_file",
                              "label": "Writing note.txt"}])
    tracker.step_started(tid, 0, action="write_file",
                         label="Writing note.txt")
    assert service._current_card()["state"] == "running"
    tracker.step_done(tid, 0, evidence="exact")
    tracker.task_done(tid, detail="Done")
    card = service._current_card()
    assert card is not None and card["state"] == "done"
    assert card["steps_done"] == card["steps_total"] == 1
    assert service._card_visible() is True
    # After the terminal hold the desktop is uncluttered again.
    service._now = lambda: time.time() + service.terminal_hold_s + 1
    assert service._current_card() is None
    assert service._card_visible() is False


def test_terminal_error_card_shown():
    tracker = ProgressTracker()
    service = Win32OverlayService(VirtualCursor(), tracker)
    tid = tracker.create_task("open thing")
    tracker.task_started(tid)
    tracker.task_error(tid, error="window never appeared")
    card = service._current_card()
    assert card["state"] == "error"


# ------------------------------------------------- stale modal/tabs
@pytest.mark.parametrize("title,texts,buttons,safe", [
    ("Notepad", [r"Cannot find C:\notes\old.txt"], ["OK"], "ok"),
    ("Notepad",
     [r"Cannot find the C:\notes\old.txt file. "
      "Do you want to create a new file?"],
     ["Yes", "No"], "no"),
    ("Editor", ["file not found: gone.md"],
     ["Create", "Don't create"], "don't create"),
    ("Word", ["The file D:\\old\\gone.docx does not exist"],
     ["Close"], "close"),
    ("Notepad", ["Do you want to save changes to note.txt?"],
     ["Save", "Don't Save", "Cancel"], None),
    ("Notepad", [r"Cannot find C:\x\y.txt. Try again?"],
     ["Yes", "No"], None),          # ambiguous Yes/No: hands off
    ("Notepad", ["Cannot find x.txt"], ["Yes"], None),
])
def test_stale_dialog_safe_button(title, texts, buttons, safe):
    assert stale_dialog_dismiss_button(
        title, texts, buttons) == safe


def test_stale_dialog_missing_path_extraction():
    assert stale_dialog_missing_path(
        "Notepad",
        [r"Cannot find C:\Users\Test\Documents\note-old.txt. "
         "Do you want to create a new file?"]) == \
        r"C:\Users\Test\Documents\note-old.txt"


class _Rect:
    left, top = 400, 300

    def width(self):
        return 500

    def height(self):
        return 400


class _Info:
    def __init__(self, name, role):
        self.name, self.control_type = name, role
        self.rectangle = _Rect()
        self.enabled = True
        self.is_password = False
        self.handle = 0


class _Ctrl:
    def __init__(self, name, role="Button", on_click=None,
                 children=None, value=""):
        self.element_info = _Info(name, role)
        self._on_click = on_click
        self._children = children or []
        self.clicked = 0

        class _Iface:
            CurrentValue = value
        self.iface_value = _Iface() if value else None
        self._value = value

    def descendants(self):
        out = []
        for child in self._children:
            out.append(child)
            out.extend(child.descendants())
        return out

    def click_input(self):
        self.clicked += 1
        if self._on_click:
            self._on_click()

    double_click_input = click_input


class _Window:
    def __init__(self, title, controls):
        self._title = title
        self.controls = controls

    def window_text(self):
        return self._title() if callable(self._title) \
            else self._title

    def descendants(self, control_type=None):
        controls = self.controls() if callable(self.controls) \
            else self.controls
        out = []
        for ctrl in controls:
            out.append(ctrl)
            out.extend(ctrl.descendants())
        return out

    def exists(self, timeout=0):
        return True

    def rectangle(self):
        return _Rect()

    def set_focus(self):
        pass


class _Editor:
    """Tabbed editor with an embedded modal dialog subtree."""

    def __init__(self, tabs, content=""):
        self.tabs = list(tabs)
        self.active = tabs[-1] if tabs else ""
        self.content = content
        self.modal = None          # list of dialog controls
        self.extra_windows = []
        self.keys = []
        self.window = _Window(
            lambda: f"{self.active} - Notepad" if self.active
            else "Notepad",
            lambda: self._controls())
        self.window.type_keys = self._type_keys

    def _controls(self):
        controls = [
            _Ctrl(name, "TabItem",
                  on_click=lambda n=name:
                  setattr(self, "active", n))
            for name in self.tabs]
        if self.content:
            controls.append(_Ctrl("", "Document",
                                  value=self.content))
        if self.modal is not None:
            controls.append(_Ctrl("Notepad", "Window",
                                  children=self.modal))
        return controls

    def _type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if keys == "^W" and self.active:
            self.tabs.remove(self.active)
            self.active = self.tabs[-1] if self.tabs else ""

    def desktop(self):
        editor = self

        class _Desktop:
            def windows(self):
                return [editor.window] + editor.extra_windows

            def window(self, handle=None, title_re=None):
                return editor.window

            def active(self):
                return editor.window
        return _Desktop()


def _editor_surface(editor, launched, sleeps=None):
    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        path = argument or target
        name = path.replace("\\", "/").rsplit("/", 1)[-1] \
            if path.endswith(".txt") else ""
        if name and name not in editor.tabs:
            editor.tabs.append(name)
            editor.active = name
        if name:
            # A real editor shows the opened file's content.
            from pathlib import Path as _P
            try:
                editor.content = _P(path).read_text(
                    encoding="utf-8")
            except OSError:
                pass
        return "opened"

    def window_lister():
        title = (f"{editor.active} - Notepad" if editor.active
                 else "Notepad")
        return [WindowInfoLite(5, title, 7, "notepad.exe",
                               foreground=True,
                               rect=(100, 100, 900, 700))]

    return DesktopSurface(
        desktop_factory=editor.desktop, launcher=launcher,
        window_lister=window_lister,
        sleeper=(sleeps.append if sleeps is not None
                 else lambda s: None))


def test_embedded_yes_no_modal_dismissed_no_user_tab_preserved(
        tmp_path):
    note = tmp_path / "note-new.txt"
    note.write_text("token\nkal subah", encoding="utf-8", newline="")
    editor = _Editor(["note-old.txt", "note-new.txt"],
                     content="token\nkal subah")
    clicked = []

    def answer(name):
        def _click():
            clicked.append(name)
            if name == "No":
                editor.modal = None
        return _click

    editor.modal = [
        _Ctrl(r"Cannot find the C:\notes\note-old.txt file. "
              "Do you want to create a new file?", "Text"),
        _Ctrl("Yes", "Button", on_click=answer("Yes")),
        _Ctrl("No", "Button", on_click=answer("No")),
    ]
    launched, sleeps = [], []
    surface = _editor_surface(editor, launched, sleeps)
    out = surface.close_and_reopen_file(str(note))
    assert clicked == ["No"]            # never Yes/create
    assert editor.modal is None
    # Modal dismissed with No; the stale tab is not proven
    # JARVIS-created, so it is preserved.  Exact file was
    # closed+reopened; close settle sleep present.
    assert editor.tabs == ["note-old.txt", "note-new.txt"]
    assert "closed tab and reopened note-new.txt" in out
    assert "dismissed 1 stale" in out
    assert 0.3 in sleeps
    assert surface.last_target_rect is not None


def test_modal_that_will_not_dismiss_fails_honestly(tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("x", encoding="utf-8", newline="")
    editor = _Editor(["note.txt"], content="x")
    # OK button that does nothing: modal stays.
    editor.modal = [
        _Ctrl(r"Cannot find C:\notes\gone.txt", "Text"),
        _Ctrl("OK", "Button", on_click=lambda: None),
    ]
    surface = _editor_surface(editor, [])
    with pytest.raises(SurfaceUnavailable,
                       match="stale file dialog is still showing"):
        surface.close_and_reopen_file(str(note))


def test_write_file_dismisses_stale_modal(tmp_path):
    editor = _Editor(["gone.txt"])
    editor.modal = [
        _Ctrl(r"Cannot find C:\notes\gone.txt", "Text"),
        _Ctrl("OK", "Button",
              on_click=lambda: setattr(editor, "modal", None)),
    ]
    launched = []
    surface = _editor_surface(editor, launched)
    path = tmp_path / "fresh.txt"
    out = surface.write_file(str(path), "exact lines")
    assert path.read_text(encoding="utf-8") == "exact lines"
    assert editor.modal is None
    # gone.txt is not proven JARVIS-created: tab preserved.
    assert "gone.txt" in editor.tabs
    assert "fresh.txt" in editor.tabs
    assert "read back verified" in out


# ------------------------------------- general dialog recovery
from friday.human.dialogs import (  # noqa: E402
    DialogSnapshot, classify_dialog, dialog_from_ocr_elements)


def _snap(title, body, buttons, app="someapp.exe"):
    return DialogSnapshot(title=title, texts=[body],
                          buttons=buttons, app=app)


@pytest.mark.parametrize("snap,goal,kind,button", [
    # Unseen apps/wordings per family.
    (_snap("Photo editor", "The file C:\\pics\\a.png does not "
           "exist.", ["OK"]), "", "missing_file", "ok"),
    (_snap("IDE", "Cannot open C:\\src\\gone.py. Create the "
           "file?", ["Create", "Cancel"]), "",
     "missing_file", "cancel"),
    (_snap("Updater", "A new version is available. Update now?",
           ["Update now", "Remind me later"]), "open paint",
     "update_available", "remind me later"),
    (_snap("Updater", "Software update ready.",
           ["Restart now", "Later"]), "open paint",
     "update_available", "later"),
    (_snap("Updater", "Update available.",
           ["Update now", "Later"]), "update the app",
     "update_available", "update now"),
    (_snap("Exporter", "Something went wrong while exporting.",
           ["OK"]), "", "error", "ok"),
    (_snap("Sync", "Unable to complete sync. Error 42.",
           ["Retry", "Close"]), "", "error", "close"),
    (_snap("Mail", "Your session expired. Sign in again.",
           ["Sign in", "Cancel"]), "open calculator",
     "login_signin", "cancel"),
    (_snap("Doc", "Do you want to save changes to draft?",
           ["Save", "Don't Save", "Cancel"]),
     "save and close the document", "save_changes", "save"),
    (_snap("Doc", "Unsaved changes will be lost.",
           ["Save", "Don't Save", "Cancel"]),
     "close without saving", "save_changes", "don't save"),
])
def test_dialog_classifier_safe_actions(snap, goal, kind, button):
    decision = classify_dialog(snap, goal=goal)
    assert decision.kind == kind
    assert decision.action == "click"
    assert decision.button == button


@pytest.mark.parametrize("snap,goal,kind", [
    (_snap("Checkout", "Confirm payment of Rs 499?",
           ["Pay now", "Cancel"]), "buy this",
     "payment_destructive"),
    (_snap("Files", "Permanently delete these 12 files?",
           ["Delete", "Cancel"]), "clean downloads",
     "payment_destructive"),
    (_snap("Security", "Windows protected your PC. Unknown "
           "publisher.", ["Run anyway", "Don't run"]), "",
     "payment_destructive"),
    (_snap("Camera", "App would like to access your camera.",
           ["Allow", "Deny"]), "take a photo", "permission"),
    (_snap("Sign in", "Enter your password to continue.",
           ["Sign in", "Cancel"]), "sign in to gmail",
     "login_signin"),
    (_snap("Doc", "Do you want to save changes?",
           ["Save", "Don't Save"]), "close the document",
     "save_changes"),
    (_snap("Mystery", "Are you sure?", ["Yes", "No"]), "",
     "confirmation"),
    (_snap("Updater", "A new version is available.",
           ["Update now"]), "open paint", "update_available"),
])
def test_dialog_classifier_human_lane(snap, goal, kind):
    decision = classify_dialog(snap, goal=goal)
    assert decision.kind == kind
    assert decision.action == "human"
    assert not decision.is_safe_click


def test_dialog_error_retry_only_when_allowed():
    snap = _snap("Sync", "Error: connection failed.",
                 ["Retry", "Close"])
    assert classify_dialog(snap).button == "close"
    assert classify_dialog(snap, allow_retry=True).button == \
        "retry"


def _modal_editor(tmp_path, modal_text, buttons, clicked,
                  tabs=("user-notes.txt",)):
    editor = _Editor(list(tabs), content="mine")

    def answer(name):
        def _click():
            clicked.append(name)
            editor.modal = None
        return _click

    editor.modal = [_Ctrl(modal_text, "Text")] + [
        _Ctrl(name, "Button", on_click=answer(name))
        for name in buttons]
    launched, sleeps = [], []
    return editor, _editor_surface(editor, launched, sleeps)


def test_recover_update_dialog_verified_gone_user_tab_kept(
        tmp_path):
    clicked = []
    editor, surface = _modal_editor(
        tmp_path, "A new version is available. Update now?",
        ["Update now", "Remind me later"], clicked)
    result = surface.recover_dialogs(goal="open paint",
                                     purpose="open")
    assert clicked == ["Remind me later"]
    assert editor.modal is None
    assert result["recovered"][0]["kind"] == "update_available"
    assert result["recovered"][0]["verified_gone"] is True
    assert editor.tabs == ["user-notes.txt"]   # preserved


def test_recover_permission_dialog_never_clicked(tmp_path):
    clicked = []
    editor, surface = _modal_editor(
        tmp_path, "This app would like to access your "
        "microphone.", ["Allow", "Deny"], clicked)
    result = surface.recover_dialogs(goal="record a voice note",
                                     purpose="click")
    assert clicked == []
    assert editor.modal is not None
    assert result["human_lane"][0]["kind"] == "permission"
    assert result["human_lane"][0]["safe_dismiss"] == "deny"


def test_recover_missing_jarvis_file_recreates_exact(tmp_path):
    note = tmp_path / "jarvis-note.txt"
    editor = _Editor(["jarvis-note.txt"], content="exact body")
    launched, sleeps = [], []
    surface = _editor_surface(editor, launched, sleeps)
    surface.write_file(str(note), "exact body")
    note.unlink()                      # deleted behind JARVIS
    clicked = []

    def answer(name):
        def _click():
            clicked.append(name)
            if name == "No":
                editor.modal = None
        return _click

    editor.modal = [
        _Ctrl(f"Cannot find the {note} file. Do you want to "
              "create a new file?", "Text"),
        _Ctrl("Yes", "Button", on_click=answer("Yes")),
        _Ctrl("No", "Button", on_click=answer("No")),
    ]
    result = surface.recover_dialogs(
        goal="reopen my note", purpose="close_reopen_file",
        keep_path=str(note))
    assert clicked == ["No"]
    assert result["recovered"][0]["kind"] == "missing_file"
    # Recreated exactly from the JARVIS registry and reopened;
    # the tab was not closed as stale.
    assert note.read_text(encoding="utf-8") == "exact body"
    assert "jarvis-note.txt" in editor.tabs


def test_close_reopen_recreates_jarvis_file_only(tmp_path):
    note = tmp_path / "made-by-jarvis.txt"
    editor = _Editor([], content="")
    launched, sleeps = [], []
    surface = _editor_surface(editor, launched, sleeps)
    surface.write_file(str(note), "body-123")
    note.unlink()
    out = surface.close_and_reopen_file(str(note))
    assert note.read_text(encoding="utf-8") == "body-123"
    assert "reopened" in out
    # A user file JARVIS never wrote is never recreated.
    user = tmp_path / "user-file.txt"
    with pytest.raises(SurfaceUnavailable):
        surface.close_and_reopen_file(str(user))
    assert not user.exists()


def test_cleanup_only_jarvis_missing_tabs(tmp_path):
    note = tmp_path / "test-note.txt"
    editor = _Editor(["user-diary.txt"], content="x")
    launched, sleeps = [], []
    surface = _editor_surface(editor, launched, sleeps)
    surface.write_file(str(note), "x")
    assert "test-note.txt" in editor.tabs
    # Existing JARVIS file: tab preserved.
    assert surface.cleanup_jarvis_test_tabs() == []
    note.unlink()
    closed = surface.cleanup_jarvis_test_tabs()
    assert closed == ["test-note.txt"]
    assert editor.tabs == ["user-diary.txt"]


def test_dialog_recovery_loop_cap_goes_human(tmp_path):
    clicked = []
    editor, surface = _modal_editor(
        tmp_path, "Error: export failed.", ["OK"], clicked)
    # Modal keeps returning after every dismissal.
    original = editor.modal

    def resurrect():
        editor.modal = original
    for _ in range(3):
        editor.modal = [
            _Ctrl("Error: export failed.", "Text"),
            _Ctrl("OK", "Button",
                  on_click=lambda: (clicked.append("OK"),
                                    setattr(editor, "modal",
                                            None))),
        ]
        surface.recover_dialogs(goal="export", purpose="click")
    editor.modal = [
        _Ctrl("Error: export failed.", "Text"),
        _Ctrl("OK", "Button",
              on_click=lambda: clicked.append("OK")),
    ]
    result = surface.recover_dialogs(goal="export",
                                     purpose="click")
    assert clicked == ["OK", "OK", "OK"]   # fourth not clicked
    assert result["human_lane"]
    assert "looping" in result["human_lane"][0]["reason"]


def test_ocr_dialog_snapshot_and_click(tmp_path):
    class _El:
        def __init__(self, label, bounds):
            self.label = label
            self.bounds = bounds
    elements = [
        _El("Cannot find C:\\notes\\gone.txt", (0, 0, 300, 20)),
        _El("OK", (100, 40, 160, 64)),
    ]
    snapshot = dialog_from_ocr_elements(elements)
    assert snapshot is not None
    assert snapshot.source == "screenshot_ocr"
    decision = classify_dialog(snapshot)
    assert decision.kind == "missing_file"
    assert decision.button == "ok"
    assert snapshot.button_rects["ok"] == (100, 40, 160, 64)
    # Non-dialog OCR text is not a dialog.
    assert dialog_from_ocr_elements(
        [_El("Hello world", (0, 0, 10, 10)),
         _El("OK", (0, 20, 10, 30))]) is None


class _DialogBlockedDesktop(_FastDesktop):
    """First open fails behind an update modal; recovery
    dismisses it and the retry succeeds.  Payment variant goes
    human instead."""

    def __init__(self, human=False):
        super().__init__()
        self.human = human
        self.blocked = True
        self.recover_calls = 0

    def open(self, target, argument=""):
        if self.blocked:
            raise RuntimeError("modal dialog blocking")
        return super().open(target, argument)

    def recover_dialogs(self, **kwargs):
        self.recover_calls += 1
        if self.human:
            return {"recovered": [], "ok": False,
                    "human_lane": [{
                        "kind": "payment_destructive",
                        "title": "Confirm payment",
                        "reason": "payment dialog needs the user",
                        "safe_dismiss": "cancel"}]}
        self.blocked = False
        return {"recovered": [{
                    "kind": "update_available",
                    "button": "later", "title": "Updater",
                    "verified_gone": True}],
                "human_lane": [], "ok": True}


def test_executor_recovers_dialog_then_retries():
    tracker, cursor = ProgressTracker(), VirtualCursor(
        monitors=[])
    surface = _DialogBlockedDesktop()
    result = _operator(surface, tracker, cursor).run(
        "Open Paint", "system_control",
        [RoutineStep("open", "paint", expect="Paint")])
    assert result.ok, result.detail
    assert surface.recover_calls == 1  # one recovery, one retry
    assert surface.actions == [("open", "paint")]


def test_executor_payment_dialog_human_lane_no_retry():
    tracker, cursor = ProgressTracker(), VirtualCursor(
        monitors=[])
    surface = _DialogBlockedDesktop(human=True)
    result = _operator(surface, tracker, cursor).run(
        "Open Paint", "system_control",
        [RoutineStep("open", "paint", expect="Paint")])
    assert not result.ok
    assert result.status == "needs_approval"
    assert "payment_destructive" in result.detail
    assert surface.actions == []       # never blind-retried
