"""Round-2 T10/T03 holdouts: host-targeted dialog verification.

Smoke shape, generalised: the exact file was written and no
stale modal was showing, yet verification reported
"dialog scan incomplete: 0 windows truncated, 0 scanned"
after 76s, reopen exceeded its budget before reopening,
T03 was UNVERIFIED only on first-progress measurement, and
evidence redaction blacked the whole safe editor.

Varied editors/files/tabs/modal wordings throughout; full
UIA enumeration is forbidden in the fast paths, so a fix
that only special-cases one editor or filename fails here.
"""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

import pc_text20_tasks as harness
from friday.human.surfaces import DesktopSurface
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
                 on_click=None, value="", handle=0):
        self.element_info = _Info(name, role, handle=handle)
        self._children = children or []
        self._on_click = on_click
        self.clicked = 0

        class _Iface:
            CurrentValue = value
        self.iface_value = _Iface() if value else None

    def children(self):
        return list(self._children)

    def descendants(self):
        raise AssertionError(
            "descendants() must not be used in bounded scans")

    def click_input(self):
        self.clicked += 1
        if self._on_click:
            self._on_click()

    def select(self):
        self.clicked += 1
        if self._on_click:
            self._on_click()

    def invoke(self):
        self.clicked += 1
        if self._on_click:
            self._on_click()


class _Editor:
    """Tabbed editor; launch adds a tab without activating it.
    Full enumeration (desktop.windows) is counted and must
    stay unused on host-targeted paths."""

    def __init__(self, tabs, active, suffix="Notepad",
                 exe="notepad.exe", others=18, modal=None):
        self.tabs = list(tabs)
        self.active = active
        self.suffix = suffix
        self.exe = exe
        self.others = others
        self.modal = modal          # (texts, [(button, fn)])
        self.enumeration_calls = 0
        self.handle_calls = []
        editor = self

        class _Window(_Ctrl):
            def __init__(self):
                super().__init__("editor", "Window", handle=5)

            def window_text(self):
                return (f"{editor.active} - {editor.suffix}"
                        if editor.active else editor.suffix)

            def children(self):
                return editor._controls()

            def exists(self, timeout=0):
                return True

            def set_focus(self):
                pass

            def type_keys(self, keys, with_spaces=False):
                if keys == "^W" and editor.active in editor.tabs:
                    editor.tabs.remove(editor.active)
                    editor.active = (editor.tabs[-1]
                                     if editor.tabs else "")
        self.window = _Window()

    def _controls(self):
        controls = []
        for name in self.tabs:
            def _activate(n=name):
                self.active = n

            def _close(n=name):
                if n in self.tabs:
                    self.tabs.remove(n)
                    if self.active == n:
                        self.active = (self.tabs[-1]
                                       if self.tabs else "")
            controls.append(_Ctrl(
                name, "TabItem", on_click=_activate,
                children=[_Ctrl("Close", "Button",
                                on_click=_close)]))
        controls.append(_Ctrl("Text editor", "Document",
                              value="alpha line"))
        if self.modal is not None:
            texts, buttons = self.modal
            kids = [_Ctrl(t, "Text") for t in texts]
            kids += [_Ctrl(n, "Button", on_click=fn)
                     for n, fn in buttons]
            controls.append(_Ctrl(
                "Pop-up", "Pane",
                children=[_Ctrl("", "Group", children=kids)]))
        return controls

    def desktop(self):
        editor = self

        class _Desktop:
            def windows(self):
                editor.enumeration_calls += 1
                return [editor.window]

            def window(self, handle=None, title_re=None):
                editor.handle_calls.append(handle)
                if handle == 5:
                    return editor.window
                raise RuntimeError("no such window")

            def active(self):
                return editor.window
        return _Desktop()

    def infos(self):
        title = (f"{self.active} - {self.suffix}"
                 if self.active else self.suffix)
        infos = [WindowInfoLite(
            100 + i, f"Other {i}", 50 + i, "someapp.exe",
            rect=(0, 0, 800, 600)) for i in range(self.others)]
        infos.append(WindowInfoLite(
            5, title, 7, self.exe, foreground=True,
            rect=(100, 100, 900, 700)))
        return infos


def _surface(editor, launched=None, **kwargs):
    launched = launched if launched is not None else []

    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        name = (argument or target).replace("\\", "/") \
            .rsplit("/", 1)[-1]
        if "." in name and name not in editor.tabs:
            editor.tabs.append(name)   # added, NOT activated
        return "opened"

    return DesktopSurface(
        desktop_factory=editor.desktop, launcher=launcher,
        window_lister=editor.infos, sleeper=lambda s: None,
        open_timeout_s=2.0,
        window_focuser=lambda hwnd: True, **kwargs)


@pytest.mark.parametrize("private,filename,suffix,exe", [
    ("private-diary.md", "shopping-list.md", "Notepad",
     "notepad.exe"),
    ("credentials.txt", "build-notes.log", "Editor",
     "code.exe"),
    ("family-budget.csv", "idea-draft.txt", "Text Editor",
     "notepad++.exe"),
    ("Untitled", "field-notes.txt", "WordPad", "wordpad.exe"),
])
def test_write_never_enumerates_desktop(
        tmp_path, private, filename, suffix, exe):
    editor = _Editor(["Untitled", private], active=private,
                     suffix=suffix, exe=exe)
    surface = _surface(editor)
    target = tmp_path / filename
    started = time.monotonic()
    out = surface.write_file(str(target), "alpha line\nbeta\n")
    elapsed = time.monotonic() - started
    assert "evidence:" in out
    assert target.read_text(encoding="utf-8") == \
        "alpha line\nbeta\n"
    assert editor.active == filename
    assert private in editor.tabs
    assert editor.enumeration_calls == 0
    assert elapsed < 5.0


@pytest.mark.parametrize("private,filename,suffix,exe", [
    ("diary.md", "note-a.txt", "Notepad", "notepad.exe"),
    ("vault.txt", "report.md", "Editor", "code.exe"),
    ("budget.csv", "draft.log", "Text Editor",
     "notepad++.exe"),
])
def test_close_reopen_exact_tab_in_seconds(
        tmp_path, private, filename, suffix, exe):
    editor = _Editor(
        ["Untitled", private, filename, "other-b.txt"],
        active=filename, suffix=suffix, exe=exe)
    surface = _surface(editor)
    target = tmp_path / filename
    target.write_text("alpha line\n", encoding="utf-8", newline="")
    started = time.monotonic()
    out = surface.close_and_reopen_file(str(target))
    elapsed = time.monotonic() - started
    assert "closed tab and reopened" in out
    assert editor.active == filename
    assert private in editor.tabs
    assert editor.tabs.count(filename) == 1
    assert editor.enumeration_calls == 0
    assert elapsed < 5.0


def _bare_surface(infos, desktop_window, **kwargs):
    class _Desktop:
        def windows(self):
            raise AssertionError("enumeration forbidden")

        def window(self, handle=None, title_re=None):
            return desktop_window(handle)

        def active(self):
            raise RuntimeError("no active window")
    return DesktopSurface(
        desktop_factory=lambda: _Desktop(),
        launcher=lambda *a, **k: "opened",
        window_lister=lambda: list(infos),
        sleeper=lambda s: None, open_timeout_s=1.0, **kwargs)


@pytest.mark.parametrize("keep", [
    r"C:\notes\morning.txt", r"D:\work\report.md",
    r"C:\Users\Test\idea.log"])
def test_no_host_window_is_conclusively_clean(keep):
    infos = [
        WindowInfoLite(11, "News - Brave", 3, "brave.exe",
                       rect=(0, 0, 900, 700)),
        WindowInfoLite(12, "Files", 4, "rustyfiles.exe",
                       rect=(0, 0, 900, 700)),
        WindowInfoLite(13, "Music", 5, "spotify.exe",
                       rect=(0, 0, 900, 700)),
    ]

    def _no_window(handle):
        raise AssertionError("no host to materialise")
    surface = _bare_surface(infos, _no_window)
    started = time.monotonic()
    assert surface._blocking_dialog_after(
        keep, budget_s=3.0, settle_s=0) == ""
    assert time.monotonic() - started < 2.0
    result = surface.recover_dialogs(
        purpose="dismiss_stale", keep_path=keep,
        budget_s=3.0, targeted_only=True)
    assert result["scan"]["complete"] is True
    assert result["scan"]["scanned"] == 0
    assert result["scan"]["host_candidates"] == 0
    assert "no dialog host" in result["scan"]["reason"]


@pytest.mark.parametrize("title,exe,keep", [
    ("diary.md - Notepad", "notepad.exe",
     r"C:\notes\morning.txt"),
    ("report.md - Editor", "code.exe", r"D:\work\report.md"),
    ("draft.log - Text Editor", "notepad++.exe",
     r"C:\x\draft.log"),
])
def test_host_unscannable_is_inconclusive_fast(title, exe,
                                               keep):
    infos = [WindowInfoLite(5, title, 7, exe, foreground=True,
                            rect=(100, 100, 900, 700))]

    def _gone(handle):
        raise RuntimeError("window vanished")
    surface = _bare_surface(infos, _gone)
    started = time.monotonic()
    blocking = surface._blocking_dialog_after(
        keep, budget_s=4.0, settle_s=0)
    elapsed = time.monotonic() - started
    assert blocking.startswith("could not verify")
    assert "inconclusive: scanned 0 of 1 host" in blocking
    assert elapsed < 3.0


class _WarmOcr:
    """OCR engine already loaded; read() returns fixed text."""

    def __init__(self, labels):
        self.labels = labels
        self.reads = 0

    def read(self, shot):
        self.reads += 1
        return SimpleNamespace(elements=[
            SimpleNamespace(label=label,
                            bounds=(10, 10 + 30 * i, 200, 24))
            for i, label in enumerate(self.labels)])


def _host_gone_surface(ocr):
    infos = [WindowInfoLite(
        5, "diary.md - Notepad", 7, "notepad.exe",
        foreground=True, rect=(100, 100, 900, 700))]

    def _gone(handle):
        raise RuntimeError("window vanished")
    return _bare_surface(
        infos, _gone, ocr_fallback=ocr,
        screenshot_fn=lambda: "/tmp/fake-shot.png")


@pytest.mark.parametrize("labels", [
    ["alpha line", "beta line", "kal subah"],
    ["shopping list", "milk", "eggs"],
    ["build notes", "compile ok"],
])
def test_ocr_distinguishes_no_dialog(labels):
    ocr = _WarmOcr(labels)
    surface = _host_gone_surface(ocr)
    assert surface._blocking_dialog_after(
        r"C:\notes\morning.txt", budget_s=4.0,
        settle_s=0) == ""
    assert ocr.reads >= 1


@pytest.mark.parametrize("labels", [
    ["Cannot find", r"C:\old\vanished.txt", "OK"],
    ["The file D:\\old\\gone.md does not exist", "Close"],
    ["Could not open 'stale.log': file not found", "OK"],
])
def test_ocr_dialog_present_is_not_clean(labels):
    ocr = _WarmOcr(labels)
    surface = _host_gone_surface(ocr)

    def _click(element):
        raise RuntimeError("click unavailable in test")
    surface.click = _click
    blocking = surface._blocking_dialog_after(
        r"C:\notes\morning.txt", budget_s=4.0, settle_s=0)
    assert blocking
    assert not blocking.startswith("could not verify")


def test_slow_host_materialisation_stays_bounded():
    infos = [WindowInfoLite(
        200 + i, f"Panel {i}", 60 + i, "",
        rect=(0, 0, 800, 600)) for i in range(20)]

    def _slow(handle):
        time.sleep(0.2)
        return _Ctrl("panel", "Window", handle=handle)
    surface = _bare_surface(infos, _slow)
    started = time.monotonic()
    result = surface.recover_dialogs(
        purpose="dismiss_stale", budget_s=0.5,
        targeted_only=True)
    elapsed = time.monotonic() - started
    assert elapsed < 2.5
    assert result["scan"]["scanned"] <= 6


def test_top_level_modal_gone_from_os_list_is_verified():
    editor = _Editor(["note.txt"], active="note.txt")
    surface = _surface(editor)
    modal = _Ctrl("Notepad", "Window", handle=77)
    cand = {"win": modal, "top_win": modal}
    decision = SimpleNamespace(kind="missing_file",
                               missing_path=r"C:\old\gone.txt")
    snapshot = SimpleNamespace(body="cannot find gone.txt",
                               title="Notepad")
    assert surface._dialog_still_present(
        cand, decision, snapshot, goal="", purpose="") \
        is False
    assert editor.enumeration_calls == 0


# ---------------------------------------------------------- harness
@pytest.mark.parametrize("win,expect,shape", [
    # Safe target active, private other tab: band only.
    ({"title": "note-1.txt - Notepad", "exe": "notepad.exe",
      "rect": [100, 100, 1000, 800],
      "tabs": ["private-diary.md", "note-1.txt"]},
     "note-1.txt", "band"),
    # Safe target, only tab: no redaction, full evidence.
    ({"title": "report.md - Editor", "exe": "code.exe",
      "rect": [0, 0, 1200, 900], "tabs": ["report.md"]},
     "report.md", "none"),
    # Unrelated editor document: whole window.
    ({"title": "private-diary.md - Notepad",
      "exe": "notepad.exe", "rect": [100, 100, 1000, 800],
      "tabs": ["private-diary.md", "note-1.txt"]},
     "note-1.txt", "whole"),
    # Sensitive browser window: whole window.
    ({"title": "Passwords - Brave", "exe": "brave.exe",
      "rect": [0, 0, 1000, 700]}, "note-1.txt", "whole"),
    # Untitled active with a private tab behind it: band.
    ({"title": "Untitled - Notepad", "exe": "notepad.exe",
      "rect": [50, 50, 950, 750],
      "tabs": ["Untitled", "credentials.txt"]},
     "note-1.txt", "band"),
    # Minimised: nothing visible to redact.
    ({"title": "private-diary.md - Notepad",
      "exe": "notepad.exe", "rect": [0, 0, 900, 700],
      "minimized": True}, "note-1.txt", "none"),
])
def test_redaction_only_sensitive_region(win, expect, shape):
    rects = harness.redaction_rects(win, expect)
    x0, y0, x1, y1 = win["rect"]
    if shape == "none":
        assert rects == []
    elif shape == "whole":
        assert rects == [(x0, y0, x1, y1)]
    else:
        assert len(rects) == 1
        rx0, ry0, rx1, ry1 = rects[0]
        assert (rx0, ry0, rx1) == (x0, y0, x1)
        # Body (the evidence) stays visible.
        assert ry1 - ry0 < (y1 - y0) * 0.25
        assert ry1 < y1


def test_tabs_texts_bounded_pruned_no_descendants():
    document = _Ctrl("doc", "Document", children=[
        _Ctrl("hidden-tab.txt", "TabItem"),
        _Ctrl("Cannot find secret.txt", "Text")])
    root = _Ctrl("editor", "Window", children=[
        _Ctrl("note-a.txt", "TabItem",
              children=[_Ctrl("Close", "Button")]),
        _Ctrl("diary.md", "TabItem"),
        document,
        _Ctrl("Pop-up", "Pane", children=[
            _Ctrl("Cannot find C:\\old\\gone.txt", "Text"),
            _Ctrl("OK", "Button")]),
    ])
    tabs, texts = harness.tabs_texts_from_root(root)
    assert tabs == ["note-a.txt", "diary.md"] or \
        set(tabs) == {"note-a.txt", "diary.md"}
    assert texts == ["Cannot find C:\\old\\gone.txt"]


def test_media_first_progress_measured_from_response():
    res = harness.CmdResult(text="pause the music")
    harness.Harness.note_progress_observed(
        res, ["task-1"], start=100.0, now=100.42)
    assert res.progress_ids == ["task-1"]
    assert res.first_progress_s == 0.42
    # Later observations never move the first measurement.
    harness.Harness.note_progress_observed(
        res, ["task-2"], start=100.0, now=105.0)
    assert res.first_progress_s == 0.42


@pytest.mark.parametrize("elapsed,ok", [(0.4, True),
                                        (3.0, True),
                                        (99.0, False)])
def test_budget_first_progress_elapsed_upper_bound(elapsed, ok):
    # Media shape: card named only in the response, so
    # first_progress_s was never polled; elapsed bounds it.
    res = harness.CmdResult(text="next track")
    res.progress_ids = ["task-9"]
    res.first_progress_s = None
    res.elapsed_s = elapsed
    checks = {c.name: c for c in harness.budget_checks(
        [res], dict(harness.DEFAULT_BUDGETS),
        {"mem_percent": 10}, {"mem_percent": 10},
        task_elapsed_s=10)}
    gate = checks["latency_first_progress_within_budget"]
    assert gate.ok is ok


def test_budget_unmeasured_command_not_hidden():
    fast = harness.CmdResult(text="pause")
    fast.progress_ids = ["a"]
    fast.first_progress_s = 0.2
    fast.elapsed_s = 0.5
    slow = harness.CmdResult(text="resume")
    slow.progress_ids = ["b"]
    slow.first_progress_s = None
    slow.elapsed_s = 60.0
    checks = {c.name: c for c in harness.budget_checks(
        [fast, slow], dict(harness.DEFAULT_BUDGETS),
        {"mem_percent": 10}, {"mem_percent": 10},
        task_elapsed_s=10)}
    assert checks[
        "latency_first_progress_within_budget"].ok is False
