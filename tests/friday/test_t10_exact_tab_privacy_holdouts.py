"""Exact-tab / privacy / latency holdouts for file create+reopen.

Smoke shape (generalised, varied editors/files/tabs): a tabbed
editor already open on an unrelated private document; launching
the target file adds its tab without activating it, the editor
window keeps naming the private document, and the old code
polled the title, foregrounded the private tab, captured it in
evidence, and stacked per-window tab scans into a ~100s reopen.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.executor import HumanOperator
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.overlay.cursor import VirtualCursor
from friday.overlay.geometry import Monitor, Rect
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
                 on_click=None, value=""):
        self.element_info = _Info(name, role)
        self._children = children or []
        self._on_click = on_click
        self.clicked = 0
        self.selected = 0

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

    def select(self):
        self.selected += 1
        if self._on_click:
            self._on_click()


class _Editor:
    """Tabbed editor; launch adds a tab WITHOUT activating it."""

    def __init__(self, tabs, active, suffix="Notepad",
                 exe="notepad.exe", select_works=True,
                 others=14):
        self.tabs = list(tabs)
        self.active = active
        self.suffix = suffix
        self.exe = exe
        self.select_works = select_works
        self.other_children_calls = 0
        self.tab_clicks = {}
        editor = self

        class _Window:
            element_info = _Info("editor", "Window", handle=5)

            def window_text(self):
                return (f"{editor.active} - {editor.suffix}"
                        if editor.active else editor.suffix)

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
        self.window = _Window()
        self.others = []
        for i in range(others):
            other = _Ctrl(f"Other {i}", "Window",
                          children=[_Ctrl(f"row {j}", "Pane")
                                    for j in range(40)])
            other.element_info = _Info(
                f"Other {i}", "Window", handle=100 + i)
            orig = other.children

            def counted(_orig=orig):
                editor.other_children_calls += 1
                return _orig()
            other.children = counted
            other.window_text = lambda i=i: f"Other {i}"
            self.others.append(other)

    def _controls(self):
        controls = []
        for name in self.tabs:
            def _activate(n=name):
                self.tab_clicks[n] = \
                    self.tab_clicks.get(n, 0) + 1
                if self.select_works:
                    self.active = n
            controls.append(_Ctrl(
                name, "TabItem", on_click=_activate,
                children=[_Ctrl("Close", "Button")]))
        controls.append(_Ctrl("Text editor", "Document",
                              value="alpha line"))
        return controls

    def desktop(self):
        editor = self

        class _Desktop:
            def windows(self):
                return list(editor.others) + [editor.window]

            def window(self, handle=None, title_re=None):
                return editor.window

            def active(self):
                return editor.window
        return _Desktop()


def _surface(editor, launched=None, focused=None):
    launched = launched if launched is not None else []
    focused = focused if focused is not None else []

    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        name = (argument or target).replace("\\", "/") \
            .rsplit("/", 1)[-1]
        if "." in name and name not in editor.tabs:
            editor.tabs.append(name)  # added, NOT activated
        return "opened"

    def window_lister():
        title = (f"{editor.active} - {editor.suffix}"
                 if editor.active else editor.suffix)
        infos = [WindowInfoLite(
            100 + i, f"Other {i}", 50 + i, "someapp.exe",
            rect=(0, 0, 800, 600))
            for i in range(len(editor.others))]
        infos.append(WindowInfoLite(
            5, title, 7, editor.exe, foreground=True,
            rect=(100, 100, 900, 700)))
        return infos

    return DesktopSurface(
        desktop_factory=editor.desktop, launcher=launcher,
        window_lister=window_lister, sleeper=lambda s: None,
        open_timeout_s=2.0,
        window_focuser=lambda hwnd: focused.append(hwnd)
        or True)


@pytest.mark.parametrize("private,filename,suffix,exe", [
    ("private-diary.md", "shopping-list.md", "Notepad",
     "notepad.exe"),
    ("credentials.txt", "build-notes.log", "Editor",
     "code.exe"),
    ("family-budget.csv", "idea-draft.txt", "Text Editor",
     "notepad++.exe"),
])
def test_write_file_selects_exact_tab_not_private_tab(
        tmp_path, private, filename, suffix, exe):
    editor = _Editor(["Untitled", private], active=private,
                     suffix=suffix, exe=exe)
    surface = _surface(editor)
    target = tmp_path / filename
    out = surface.write_file(str(target), "alpha line\nbeta\n")
    assert "evidence:" in out
    assert target.read_text(encoding="utf-8") == \
        "alpha line\nbeta\n"
    # Exact tab ended active; private tab untouched, still open.
    assert editor.active == filename
    assert private in editor.tabs
    assert editor.tab_clicks.get(private, 0) == 0
    # Tab lookup stayed inside the editor host.
    assert editor.other_children_calls == 0


def test_open_existing_unselected_tab_without_launch(tmp_path):
    editor = _Editor(["vault-notes.txt", "todo.md"],
                     active="vault-notes.txt")
    launched, focused = [], []
    surface = _surface(editor, launched, focused)
    target = tmp_path / "todo.md"
    target.write_text("x\n", encoding="utf-8", newline="")
    out = surface.open(str(target))
    assert "exact tab verified" in out
    assert launched == []
    assert editor.active == "todo.md"


def test_unselectable_tab_never_foregrounds_private_host(tmp_path):
    editor = _Editor(["secret-plans.txt", "report.md"],
                     active="secret-plans.txt",
                     select_works=False)
    launched, focused = [], []
    surface = _surface(editor, launched, focused)
    target = tmp_path / "report.md"
    target.write_text("x\n", encoding="utf-8", newline="")
    with pytest.raises(SurfaceUnavailable) as exc:
        surface.open(str(target))
    assert "not foregrounding" in str(exc.value)
    assert focused == []
    assert editor.active == "secret-plans.txt"


def test_close_reopen_exact_tab_among_many(tmp_path):
    editor = _Editor(
        ["Untitled", "private-diary.md", "note-a.txt",
         "other-b.txt"], active="note-a.txt")
    surface = _surface(editor)
    target = tmp_path / "note-a.txt"
    target.write_text("alpha line\n", encoding="utf-8", newline="")
    # Close path needs a close button handler; emulate by
    # removing via tab close child is not wired, so drive the
    # reopen half: tab present but private tab active.
    editor.active = "private-diary.md"
    out = surface.open(str(target))
    assert "note-a.txt" in out
    assert editor.active == "note-a.txt"
    assert editor.other_children_calls == 0


def test_editor_window_rect_privacy():
    editor = _Editor(["private-diary.md"],
                     active="private-diary.md")
    surface = _surface(editor)
    assert surface.editor_window_rect("new-note.txt") is None
    assert surface.editor_window_rect(
        "private-diary.md") == (100.0, 100.0, 900.0, 700.0)
    editor.active = "Untitled"
    assert surface.editor_window_rect("new-note.txt") == \
        (100.0, 100.0, 900.0, 700.0)


def test_sensitive_window_reason_varied():
    expect = "note-xyz.txt"
    assert harness.sensitive_window_reason(
        {"title": "Passwords - Browser", "exe": "chrome.exe"},
        expect)
    assert harness.sensitive_window_reason(
        {"title": "private-diary.md - Notepad",
         "exe": "notepad.exe"}, expect)
    # Safe/untitled editor bodies may be shown (band only for
    # the tab strip) when the window has a usable rect; without
    # one the band cannot be drawn and the shot is withheld.
    assert harness.sensitive_window_reason(
        {"title": "note-xyz.txt - Notepad",
         "exe": "notepad.exe", "rect": [0, 0, 900, 700]},
        expect) == ""
    assert harness.sensitive_window_reason(
        {"title": "Untitled - Notepad",
         "exe": "notepad.exe", "rect": [0, 0, 900, 700]},
        expect) == ""
    assert harness.sensitive_window_reason(
        {"title": "note-xyz.txt - Notepad",
         "exe": "notepad.exe"}, expect)
    assert harness.sensitive_window_reason(
        {"title": "Calculator", "exe": "calculatorapp.exe"},
        expect) == ""
    assert harness.sensitive_window_reason(
        {"title": "private-diary.md - Notepad",
         "exe": "notepad.exe", "minimized": True},
        expect) == ""


class _FailingFileSurface:
    name = "desktop"
    last_target_rect = None
    last_target_title = ""

    def write_file(self, path, content):
        raise RuntimeError("editor did not show the file")

    def observe(self):
        from friday.human.perception import Observation
        return Observation("desktop", "", "", (), "")


def test_immediate_cursor_label_and_named_terminal_error(tmp_path):
    tracker = ProgressTracker()
    cursor = VirtualCursor()
    cursor.set_monitors([Monitor(
        rect=Rect(0, 0, 1920, 1080), primary=True)])
    profile = Profile()
    profile.set_enabled("files", True)
    operator = HumanOperator(
        _FailingFileSurface(), ProfileGate(profile),
        progress=tracker, cursor=cursor,
        sleeper=lambda s: None)
    result = operator.run(
        "write a note", "files",
        [RoutineStep("write_file",
                     str(tmp_path / "morning-note.txt"),
                     text="hello")])
    assert not result.ok
    labels = [i.label for i in cursor.history if i.visible]
    assert labels, "cursor must be visible immediately"
    assert labels[0].startswith("Writing morning-note.txt")
    assert labels[-1].startswith("Problem: Writing")
    card = tracker.get(result.task_id)
    assert card["state"] == "error"
