"""Modal-never-stall + cancel holdouts (unseen shapes).

PC smoke 20261221-141326 T10: exact file saved, stale
cannot-find modal still showing while JARVIS claimed Done;
reopen hung to the 180s harness timeout in "cancelling", and a
cleanup pause queued behind it.  Root causes pinned here with
shapes the earlier suites did not use (different editor,
wording, buttons, file types):

- a modal buried after hundreds of chrome rows was truncated
  out of the scan, and the truncated scan's silence was read
  as "no modal" (Done over a showing dialog);
- a human/unknown dialog in the foreground app ended the
  targeted scan before the editor host was ever checked;
- session-restore modals appearing after the post-open check,
  and a second stale tab's modal following the first dismissal;
- a modal swallowing the tab-close click, then verify polling
  forever without re-issuing the close;
- executor retries re-running the whole modal-blocked routine;
- cancel only checked between steps, a queued task ignoring
  cancel behind the surface lock, and a transport pause
  blocked behind a stuck GUI task.
"""
from __future__ import annotations

import threading
import time

import pytest

from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface, TaskCancelled
from friday.overlay.progress import ProgressTracker
from friday.profile import Profile, ProfileGate
from friday.windows.app_launch import WindowInfoLite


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
                 on_invoke=None, on_click=None, value=""):
        self.element_info = _Info(name, role)
        self._children = children or []
        self._on_click = on_click
        if on_invoke is not None:
            self.invoke = on_invoke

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
        if self._on_click:
            self._on_click()


class _Editor:
    """Tabbed editor fake: modal queue, modal blocks tab close."""

    def __init__(self, tabs, chrome_rows=0, process="wordpad.exe",
                 content="body"):
        self.content = content
        self.tabs = list(tabs)
        self.active = tabs[-1] if tabs else ""
        self.chrome_rows = chrome_rows
        self.process = process
        self.modals = []          # [(texts, [(button, handler)])]
        self.keys = []
        self.modal_on_tab_click = None
        editor = self

        class _Window:
            element_info = _Info("editor", "Window", handle=5)

            def window_text(self):
                return (f"{editor.active} - WordPad"
                        if editor.active else "WordPad")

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
                if keys == "^W" and not editor.modals \
                        and editor.active in editor.tabs:
                    editor.tabs.remove(editor.active)
                    editor.active = (editor.tabs[-1]
                                     if editor.tabs else "")
        self.window = _Window()
        self.extra_windows = []

    @property
    def modal_present(self):
        return bool(self.modals)

    def _controls(self):
        controls = []
        # Hundreds of irrelevant container rows BEFORE the modal
        # in document order: plain DFS spent its whole cap here.
        for i in range(self.chrome_rows):
            controls.append(_Ctrl(
                f"panel {i}", "Pane",
                children=[_Ctrl(f"label {i}", "Text")]))
        for name in self.tabs:
            def _close(n=name):
                if self.modals:
                    return      # modal swallows the close click
                if n in self.tabs:
                    self.tabs.remove(n)
                    self.active = (self.tabs[-1]
                                   if self.tabs else "")

            def _select(n=name):
                self.active = n
                if self.modal_on_tab_click is not None:
                    self.modals.append(self.modal_on_tab_click)
                    self.modal_on_tab_click = None
            controls.append(_Ctrl(
                name, "TabItem", on_click=_select,
                children=[_Ctrl("Close", "Button",
                                on_click=_close)]))
        controls.append(_Ctrl("Document", "Document",
                              value=self.content))
        if self.modals:
            texts, buttons = self.modals[0]
            kids = [_Ctrl(text, "Text") for text in texts]
            for name, handler in buttons:
                kids.append(_Ctrl(name, "Button",
                                  on_invoke=handler))
            controls.append(_Ctrl(
                "Content Dialog", "Pane",
                children=[_Ctrl("", "Group", children=kids)]))
        return controls

    def desktop(self):
        editor = self

        class _Desktop:
            def windows(self):
                return list(editor.extra_windows) + [editor.window]

            def window(self, handle=None, title_re=None):
                return editor.window

            def active(self):
                return editor.window
        return _Desktop()

    def window_infos(self):
        infos = []
        for i, win in enumerate(self.extra_windows):
            infos.append(WindowInfoLite(
                100 + i, win.window_text(), 50 + i,
                "clock.exe", foreground=(i == 0),
                rect=(0, 0, 800, 600)))
        infos.append(WindowInfoLite(
            5, self.window.window_text(), 7, self.process,
            foreground=not self.extra_windows,
            rect=(100, 100, 900, 700)))
        return infos


def _surface(editor, sleeper=None, **kwargs):
    def launcher(target, argument="", approved_target=None):
        name = (argument or target).replace("\\", "/") \
            .rsplit("/", 1)[-1]
        if "." in name and name not in editor.tabs:
            editor.tabs.append(name)
            editor.active = name
        return "opened"

    return DesktopSurface(
        desktop_factory=editor.desktop, launcher=launcher,
        window_lister=editor.window_infos,
        sleeper=sleeper or (lambda s: None),
        open_timeout_s=2.0, **kwargs)


def _stale_modal(editor, missing, button="Close",
                 wording="could not locate", then=None):
    def answer():
        editor.modals.pop(0)
        if then is not None:
            editor.modals.append(then)
    return ([f"{wording} {missing}"], [(button, answer)])


# ---------------------------------------------------------- buried modal
def test_modal_buried_after_hundreds_of_chrome_rows(tmp_path):
    editor = _Editor(["Untitled", "family-diary.md"],
                     chrome_rows=450)
    editor.modals.append(_stale_modal(
        editor, r"D:\old notes\vanished-ledger.md"))
    surface = _surface(editor)
    path = tmp_path / "fresh-log.md"
    out = surface.write_file(str(path), "alpha\nbeta")
    assert "read back verified" in out
    assert not editor.modal_present
    # User + Untitled tabs preserved; only the new tab added.
    assert editor.tabs == ["Untitled", "family-diary.md",
                           "fresh-log.md"]


def test_inconclusive_scan_never_reads_as_clean():
    # A huge relevant tree with no modal: the scan truncates,
    # so "nothing found" must not become "nothing blocking".
    editor = _Editor(["Untitled"], chrome_rows=2600)
    surface = _surface(editor)
    result = surface.recover_dialogs(
        purpose="dismiss_stale", budget_s=5.0,
        targeted_only=True)
    assert result["scan"]["complete"] is False
    blocking = surface._blocking_dialog_after(
        r"C:\notes\whatever.md", budget_s=5.0, settle_s=0)
    assert "could not verify" in blocking


# ------------------------------------------------- async / sequential
def test_async_and_sequential_modals_dismissed_before_done(
        tmp_path):
    editor = _Editor(["Untitled", "user-notes.md"])
    second = _stale_modal(editor, r"E:\gone\second-stale.log",
                          button="OK", wording="does not exist")
    first = _stale_modal(editor, r"E:\gone\first-stale.log",
                         button="OK", wording="cannot find",
                         then=second)
    state = {"armed": True}

    def sleeper(seconds):
        # Session-restore modal pops during the settle window,
        # after the first post-open scan already ran clean.
        if seconds >= 0.3 and state["armed"]:
            state["armed"] = False
            editor.modals.append(first)

    surface = _surface(editor, sleeper=sleeper)
    path = tmp_path / "async-note.md"
    out = surface.write_file(str(path), "exact body")
    assert "read back verified" in out
    assert not editor.modal_present      # both, sequentially
    assert editor.tabs == ["Untitled", "user-notes.md",
                           "async-note.md"]


def test_foreground_human_dialog_does_not_hide_editor_modal():
    editor = _Editor(["Untitled", "keep.md"])
    editor.modals.append(_stale_modal(
        editor, r"C:\old\stale-entry.md", button="OK",
        wording="cannot find"))
    # Foreground app with an unknown Yes/No confirmation: human
    # lane, and it must not end the scan before the editor.
    clock = _Ctrl("Clock", "Window", children=[
        _Ctrl("Pop-up", "Pane", children=[
            _Ctrl("Are you sure you want to reset the timer?",
                  "Text"),
            _Ctrl("Yes", "Button", on_invoke=lambda: None),
            _Ctrl("No", "Button", on_invoke=lambda: None),
        ])])
    clock.element_info = _Info("Clock", "Window", handle=100)
    clock.window_text = lambda: "Clock"
    editor.extra_windows.append(clock)
    surface = _surface(editor)
    result = surface.recover_dialogs(
        purpose="dismiss_stale", keep_path=r"C:\notes\keep.md",
        budget_s=5.0, targeted_only=True)
    assert not editor.modal_present
    assert [e["kind"] for e in result["recovered"]] == \
        ["missing_file"]
    assert any(e["kind"] == "confirmation"
               for e in result["human_lane"])


# ------------------------------------------------- modal eats the close
def test_modal_swallowing_close_click_reclosed_after_dismiss(
        tmp_path):
    note = tmp_path / "reopen-me.md"
    note.write_text("line one\nline two", encoding="utf-8", newline="")
    editor = _Editor(["Untitled", "user-diary.md",
                      "reopen-me.md"],
                     content="line one\nline two")
    editor.active = "reopen-me.md"
    # Selecting the tab raises the stale modal (session
    # restore), which swallows the first close click.
    editor.modal_on_tab_click = _stale_modal(
        editor, r"C:\old\other-stale.md", button="OK",
        wording="cannot find")
    surface = _surface(editor)
    started = time.monotonic()
    out = surface.close_and_reopen_file(str(note))
    assert time.monotonic() - started < 10.0
    assert "reopened reopen-me.md" in out
    assert not editor.modal_present
    assert editor.tabs == ["Untitled", "user-diary.md",
                           "reopen-me.md"]


def test_close_blocked_by_undismissable_modal_errors_fast(
        tmp_path):
    note = tmp_path / "stuck.md"
    note.write_text("body", encoding="utf-8", newline="")
    editor = _Editor(["Untitled", "stuck.md"])
    editor.active = "stuck.md"
    # Modal whose button never dismisses it.
    editor.modal_on_tab_click = (
        [r"Cannot find C:\old\gone.md"],
        [("OK", lambda: None)])
    surface = _surface(editor)
    started = time.monotonic()
    with pytest.raises(Exception) as caught:
        surface.close_and_reopen_file(str(note))
    assert time.monotonic() - started < 20.0
    assert getattr(caught.value, "retryable", True) is False
    assert "stuck.md" in editor.tabs    # never force-closed


# ------------------------------------------------------------- cancel
def test_cancel_inside_close_reopen_stops_promptly(tmp_path):
    note = tmp_path / "cancel-me.md"
    note.write_text("body", encoding="utf-8", newline="")
    editor = _Editor(["Untitled", "cancel-me.md"])
    editor.active = "cancel-me.md"
    editor.modal_on_tab_click = (
        [r"Cannot find C:\old\gone.md"],
        [("OK", lambda: None)])
    surface = _surface(editor)
    checks = {"n": 0}

    def cancel_after_few():
        checks["n"] += 1
        return checks["n"] > 6
    surface.set_cancel_check(cancel_after_few)
    started = time.monotonic()
    with pytest.raises(TaskCancelled):
        surface.close_and_reopen_file(str(note))
    assert time.monotonic() - started < 10.0


class _FakeSurface:
    name = "desktop"

    def __init__(self):
        self.calls = []
        self._cancel_check = None
        self.block = threading.Event()
        self.entered = threading.Event()

    def set_cancel_check(self, check):
        self._cancel_check = check

    def observe(self):
        return Observation(surface="desktop", title="Editor")

    def editor_window_rect(self, filename=""):
        return (100, 100, 900, 700)

    def window_rect_for_title(self, fragment):
        return (100, 100, 900, 700)

    def write_file(self, path, content):
        self.calls.append(("write_file", path))
        raise RuntimeError("modal still showing")

    def close_and_reopen_file(self, path):
        self.calls.append(("close_and_reopen_file", path))
        self.entered.set()
        while not self.block.wait(0.02):
            if self._cancel_check and self._cancel_check():
                raise TaskCancelled("cancelled by user")
        return "evidence: reopened"

    def media_control(self, action, text=""):
        self.calls.append(("media", action))
        return "evidence: playback paused: Song by Artist"


def _operator(surface, tracker=None):
    return HumanOperator(
        surface, ProfileGate(Profile(
            user_name="Test", autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None,
        progress=tracker)


def test_file_routines_single_attempt_no_retry_multiplication():
    surface = _FakeSurface()
    result = _operator(surface).run(
        "write note", "files",
        [RoutineStep("write_file", r"C:\notes\n.md",
                     text="body")])
    assert not result.ok
    assert surface.calls == [("write_file", r"C:\notes\n.md")]


def test_cancel_during_reopen_confirms_killed():
    tracker = ProgressTracker()
    surface = _FakeSurface()
    operator = _operator(surface, tracker)
    box = {}

    def run():
        box["result"] = operator.run(
            "reopen", "files",
            [RoutineStep("close_reopen_file",
                         r"C:\notes\n.md")],
            task_id="reopen-task")
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert surface.entered.wait(5.0)
    tracker.request_cancel("reopen-task")
    thread.join(5.0)
    assert not thread.is_alive()
    assert box["result"].status == "killed"
    assert tracker.get("reopen-task")["state"] == "killed"


def test_queued_task_cancel_and_transport_pause_not_blocked():
    tracker = ProgressTracker()
    surface = _FakeSurface()
    operator = _operator(surface, tracker)
    results = {}

    def run(name, steps, task_id):
        results[name] = operator.run(
            name, "files", steps, task_id=task_id)

    gui = threading.Thread(
        target=run, daemon=True,
        args=("reopen",
              [RoutineStep("close_reopen_file",
                           r"C:\notes\n.md")], "gui-task"))
    gui.start()
    assert surface.entered.wait(5.0)
    queued = threading.Thread(
        target=run, daemon=True,
        args=("write",
              [RoutineStep("write_file", r"C:\notes\m.md",
                           text="body")], "queued-task"))
    queued.start()
    time.sleep(0.3)               # queued behind the GUI task
    tracker.request_cancel("queued-task")
    queued.join(5.0)
    assert not queued.is_alive()  # cancel abandoned the queue
    assert results["write"].status == "killed"
    assert ("write_file", r"C:\notes\m.md") not in surface.calls

    # Cleanup pause runs while the GUI task is still blocked.
    pause = threading.Thread(
        target=run, daemon=True,
        args=("pause", [RoutineStep("media", "pause")],
              "pause-task"))
    pause.start()
    pause.join(5.0)
    assert not pause.is_alive()
    assert results["pause"].ok, results["pause"].detail

    # The concurrent pause must not have overwritten the GUI
    # task's cancel predicate: cancelling the GUI task still
    # stops its in-flight routine.
    tracker.request_cancel("gui-task")
    gui.join(5.0)
    assert not gui.is_alive()
    assert results["reopen"].status == "killed"
