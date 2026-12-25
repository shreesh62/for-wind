"""Unseen-dialog / latency holdouts.

Shapes here are deliberately not the smoke's exact strings:
generic hosted containers, invoke-only buttons, editor content
that would contaminate classification, huge pruned subtrees,
registry proof across sessions, media stalls, label fit and
overlay frame advance.
"""
from __future__ import annotations

import time

import pytest

from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.overlay.cursor import VirtualCursor
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.progress import ProgressTracker
from friday.overlay.render import draw_commands, estimate_text_width
from friday.profile import Profile, ProfileGate
from friday.windows.app_launch import WindowInfoLite


# ------------------------------------------------------------ fakes
class _Info:
    def __init__(self, name, role, handle=0):
        self.name, self.control_type = name, role
        self.handle = handle
        self.enabled = True
        self.is_password = False

        class _R:
            left, top = 100, 100

            def width(self):
                return 200

            def height(self):
                return 60
        self.rectangle = _R()


class _Ctrl:
    def __init__(self, name, role="Button", children=None,
                 on_click=None, on_invoke=None, value=""):
        self.element_info = _Info(name, role)
        self._children = children or []
        self._on_click = on_click
        self.clicked = 0
        self.invoked = 0
        if on_invoke is not None:
            def _invoke(_fn=on_invoke):
                self.invoked += 1
                _fn()
            self.invoke = _invoke

        class _Iface:
            CurrentValue = value
        self.iface_value = _Iface() if value else None

    def children(self):
        return list(self._children)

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


class _Editor:
    """Tabbed editor, children()-based UIA, generic hosted modal."""

    def __init__(self, tabs, content=""):
        self.tabs = list(tabs)
        self.active = tabs[-1] if tabs else ""
        self.content = content
        self.modal = None        # (text, [(button, handler, mode)])
        self.keys = []
        self.doc_children_calls = 0
        self.windows_calls = 0
        editor = self

        class _Window:
            element_info = _Info("editor", "Window", handle=5)

            def window_text(self):
                return (f"{editor.active} - Editor"
                        if editor.active else "Editor")

            def children(self):
                return editor._controls()

            def descendants(self):
                out = []
                for ctrl in editor._controls():
                    out.append(ctrl)
                    out.extend(ctrl.descendants())
                return out

            def exists(self, timeout=0):
                return True

            def set_focus(self):
                pass

            def type_keys(self, keys, with_spaces=False):
                editor.keys.append(keys)
                if keys == "^W" and editor.active in editor.tabs:
                    editor.tabs.remove(editor.active)
                    editor.active = (editor.tabs[-1]
                                     if editor.tabs else "")
        self.window = _Window()

    def _controls(self):
        controls = [
            _Ctrl(name, "TabItem",
                  on_click=lambda n=name:
                  setattr(self, "active", n))
            for name in self.tabs]
        doc = _Ctrl("Text editor", "Document",
                    value=self.content)
        editor = self

        def _doc_children():
            editor.doc_children_calls += 1
            return [_Ctrl(f"line {i}", "Text")
                    for i in range(5000)]
        doc.children = _doc_children
        controls.append(doc)
        if self.modal is not None:
            text, buttons = self.modal
            kids = [_Ctrl(text, "Text")]
            for name, handler, mode in buttons:
                if mode == "invoke":
                    kids.append(_Ctrl(name, "Button",
                                      on_invoke=handler))
                elif mode == "click":
                    kids.append(_Ctrl(name, "Button",
                                      on_click=handler))
                else:  # inert: present, does nothing
                    kids.append(_Ctrl(name, "Button"))
            controls.append(_Ctrl("Pop-up", "Pane",
                                  children=kids))
        return controls

    def desktop(self):
        editor = self

        class _Desktop:
            def windows(self):
                editor.windows_calls += 1
                return [editor.window]

            def window(self, handle=None, title_re=None):
                return editor.window

            def active(self):
                return editor.window
        return _Desktop()


def _surface(editor, launched=None, **kwargs):
    launched = launched if launched is not None else []

    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        name = (argument or target).replace("\\", "/") \
            .rsplit("/", 1)[-1]
        if name.endswith(".txt") and name not in editor.tabs:
            editor.tabs.append(name)
            editor.active = name
        return "opened"

    def window_lister():
        title = (f"{editor.active} - Editor"
                 if editor.active else "Editor")
        return [WindowInfoLite(5, title, 7, "editor.exe",
                               foreground=True,
                               rect=(100, 100, 900, 700))]
    return DesktopSurface(
        desktop_factory=editor.desktop, launcher=launcher,
        window_lister=window_lister, sleeper=lambda s: None,
        **kwargs)


# ------------------------------------------------- generic container
def test_generic_popup_invoke_only_modal_dismissed_tabs_kept(tmp_path):
    editor = _Editor(
        ["Untitled", "Untitled", "diary.txt"],
        # Note content that must not contaminate classification.
        content="pay the payment, delete everything, password")
    dismissed = []

    def ok():
        dismissed.append("ok")
        editor.modal = None
    editor.modal = (
        r"Could not locate D:\archive\vanished-note.txt. "
        "It may have been moved, renamed, or deleted.",
        [("OK", ok, "invoke")])   # click_input does nothing
    surface = _surface(editor)
    path = tmp_path / "fresh-note.txt"
    started = time.monotonic()
    out = surface.write_file(str(path), "alpha\nbeta")
    elapsed = time.monotonic() - started
    assert path.read_text(encoding="utf-8") == "alpha\nbeta"
    assert dismissed == ["ok"]
    assert editor.modal is None
    # User/Untitled tabs preserved; new tab shown.
    assert editor.tabs == ["Untitled", "Untitled", "diary.txt",
                           "fresh-note.txt"]
    assert out.rsplit(" | ", 1)[1] == (
        "wrote fresh-note.txt exactly (10 chars, parent "
        "folder ensured, read back verified); evidence: "
        "fresh-note.txt window 'fresh-note.txt - Editor' "
        "is open (pid 7; identity delta: hwnd=5 pid=7 "
        "preexisting=1 new_window=0 foreground 1->1; "
        "final visual target foreground exposed=1.00 "
        "hwnd=5 retakes=0; resolved via local path)")
    # Bounded scan: document subtree never descended, few scans.
    assert editor.doc_children_calls == 0
    assert editor.windows_calls == 0
    assert elapsed < 5.0


def test_inert_modal_fails_fast_with_body_and_reason(tmp_path):
    editor = _Editor(["Untitled"])
    editor.modal = (
        r"Unable to open E:\gone\missing-thing.txt: "
        "no such file.",
        [("OK", None, "inert")])
    surface = _surface(editor)
    path = tmp_path / "new.txt"
    started = time.monotonic()
    with pytest.raises(SurfaceUnavailable) as excinfo:
        surface.write_file(str(path), "x")
    assert time.monotonic() - started < 5.0
    message = str(excinfo.value)
    # Body + reason, never generic container labels alone.
    assert message.rsplit(" | ", 1)[1] == (
        r"wrote new.txt exactly but a stale file dialog "
        r"is still showing over it: Unable to open "
        r"E:\gone\missing-thing.txt: no such file. "
        "(dialog did not dismiss via click_input; "
        "modal-recovery[phase=after-open found=1 "
        "method=click_input gone=0 hosts=1 complete=1 "
        "vision=0])")
    assert "['Text editor', 'Pop-up']" not in message
    assert editor.windows_calls == 0


def test_payment_popup_never_clicked(tmp_path):
    editor = _Editor(["Untitled"])
    clicked = []
    editor.modal = (
        "Confirm payment to continue?",
        [("Pay now", lambda: clicked.append("pay"), "invoke"),
         ("Cancel", lambda: clicked.append("cancel"), "invoke")])
    surface = _surface(editor)
    result = surface.recover_dialogs(goal="write a note",
                                     purpose="write_file")
    assert clicked == []
    assert result["human_lane"][0]["kind"] == \
        "payment_destructive"


def test_missing_keep_target_error_not_swallowed(tmp_path):
    editor = _Editor(["wanted.txt"])
    clicked = []
    wanted = tmp_path / "wanted.txt"
    editor.modal = (
        f"Cannot find {wanted}",
        [("OK", lambda: clicked.append("ok"), "invoke")])
    surface = _surface(editor)
    result = surface.recover_dialogs(
        goal="reopen", purpose="close_reopen_file",
        keep_path=str(wanted))
    assert clicked == []
    assert [h["kind"] for h in result["human_lane"]] == [
        "missing_file"]


# ------------------------------------------------------- classifier
@pytest.mark.parametrize("snap,button", [
    (DialogSnapshot(
        title="Pop-up",
        texts=[r"Could not locate C:\a\b.txt. "
               "Create a new one?"],
        buttons=["Yes", "No"]), "no"),
    (DialogSnapshot(
        title="Text editor",
        texts=["Unable to open the document: file is missing."],
        buttons=["OK"]), "ok"),
    (DialogSnapshot(
        title="Dialog",
        texts=["A newer version is ready."],
        buttons=["Update now", "Not now"]), "not now"),
])
def test_classifier_unseen_wordings(snap, button):
    decision = classify_dialog(snap, goal="open my note")
    assert decision.is_safe_click is True
    assert decision.button == button


def test_classifier_generic_only_dialog_is_human():
    decision = classify_dialog(DialogSnapshot(
        title="Pop-up", texts=["Text editor"], buttons=["OK"]))
    assert decision.action == "human"
    assert decision.is_safe_click is False


# --------------------------------------------------------- registry
def test_registry_proves_jarvis_tab_across_sessions(tmp_path):
    registry = tmp_path / "registry.json"
    note = tmp_path / "made-earlier.txt"
    editor1 = _Editor([])
    surface1 = _surface(editor1,
                        jarvis_registry_path=str(registry))
    surface1.write_file(str(note), "secret body 123")
    # Registry proves provenance without storing content.
    assert "secret body" not in registry.read_text(
        encoding="utf-8")
    note.unlink()

    # New session: stale JARVIS tab cleaned, user tab kept.
    editor2 = _Editor(["Untitled", "made-earlier.txt",
                       "user-diary.txt"])
    editor2.active = "made-earlier.txt"
    surface2 = _surface(editor2,
                        jarvis_registry_path=str(registry))
    closed = surface2.cleanup_jarvis_test_tabs()
    assert closed == ["made-earlier.txt"]
    assert editor2.tabs == ["Untitled", "user-diary.txt"]


# ------------------------------------------------------------ media
class _MediaDesktop:
    name = "desktop"

    def __init__(self):
        self.media_calls = 0
        self.recover_calls = 0

    def observe(self):
        return Observation(surface="desktop", title="Desktop")

    def media_control(self, action, text=""):
        self.media_calls += 1
        raise RuntimeError("GSMTC wedged")

    def recover_dialogs(self, **kwargs):
        self.recover_calls += 1
        return {"recovered": [], "human_lane": [], "ok": True}


def test_media_pause_single_attempt_no_dialog_scan():
    surface = _MediaDesktop()
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    operator = HumanOperator(
        surface, ProfileGate(profile), pace_seconds=0,
        sleeper=lambda s: None, progress=ProgressTracker(),
        cursor=VirtualCursor(monitors=[]))
    result = operator.run("Pause any music or video", "system_control",
                          [RoutineStep("media", "pause")])
    assert result.ok is False
    assert surface.media_calls == 1
    assert surface.recover_calls == 0


# ----------------------------------------------------- cursor/label
def test_label_pill_fits_ordinary_label():
    frame = {"visible": True, "x": 900, "y": 500,
             "label": "Opening Calculator", "glyph": "arrow",
             "color": "#39d0ff", "opacity": 1.0}
    commands = draw_commands(
        frame, bounds=Rect(0, 0, 1920, 1080))
    pill = next(c for c in commands
                if c["op"] == "round_rect")
    text = next(c for c in commands if c["op"] == "text")
    assert text["text"] == "Opening Calculator"
    assert pill["rect"]["w"] == 197.6
    assert round(estimate_text_width(
        "Opening Calculator", 13.5), 2) == 123.39


def test_overlay_frames_advance_with_elapsed_card():
    from friday.overlay.win32_overlay import Win32OverlayService
    tracker = ProgressTracker()
    task_id = tracker.create_task("write note")
    tracker.task_started(task_id)
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    service = Win32OverlayService(cursor, tracker)
    service.monitors = list(cursor.monitors)

    class _Win:
        visible = False

        def set_capture_excluded(self, excluded):
            pass

        def render(self, commands):
            self.visible = True
            return True

        def hide(self):
            self.visible = False
    service._cursor_window = _Win()
    service._card_window = _Win()
    service._render_once()
    first = service.frames_rendered
    assert first == 1
    # Elapsed advances -> card signature changes -> new frame,
    # even with the cursor hidden.
    task = tracker._tasks[task_id]
    task.started_at -= 5
    service._render_once()
    assert service.frames_rendered == first + 1
