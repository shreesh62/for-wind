"""Smoke 20261221-050227 defects, fixed generally (not test-trained).

T01: Calculator UWP window owned by ApplicationFrameHost matched
no exe; pre-existing app never foregrounded attributable.
T02: Spotify GUI click_input stranded the real pointer.
T10: close+reopen never actually closed the tab; a stale
cannot-find modal from a prior run sat over the reopened file.
Latency: fixed sleeps where event polling was possible.

Holdouts throughout: other UWP apps (Settings/Photos/Store),
other modal wordings, pointer return on failure/cancel/user-grab.
"""
import re

import pytest

import pc_text20_tasks as harness
from friday.human.pointer_layout import PointerReturn
from friday.human.surfaces import (
    DesktopSurface, SurfaceUnavailable, is_save_changes_dialog,
    is_stale_file_dialog)
from friday.motor.executor import MotorExecutor, RecordingBackend
from friday.motor.plan import AbortToken, MotorPlan, MotorStep
from friday.windows.app_launch import (
    WindowInfoLite, match_window, resolve_window_identity,
    spec_for_protocol)
from friday.windows.audio import MediaState

FRAME = "applicationframehost.exe"


# ------------------------------------------------------------- T01 UWP
@pytest.mark.parametrize("protocol,title,child,aumid", [
    ("ms-calculator:", "Calculator", "calculatorapp.exe",
     "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
    ("ms-settings:", "Settings", "systemsettings.exe",
     "windows.immersivecontrolpanel_cw5n1h2txyewy!"
     "microsoft.windows.immersivecontrolpanel"),
    ("ms-photos:", "Photos", "microsoft.photos.exe",
     "Microsoft.Windows.Photos_8wekyb3d8bbwe!App"),
    ("ms-windows-store:", "Microsoft Store", "winstore.app.exe",
     "Microsoft.WindowsStore_8wekyb3d8bbwe!App"),
])
def test_uwp_frame_window_matches_by_child_and_aumid(
        protocol, title, child, aumid):
    spec = spec_for_protocol(protocol)
    bare = WindowInfoLite(1, title, 100, FRAME)
    # Unresolved frame: exact packaged title identifies it.
    assert match_window(spec, [bare]).hwnd == 1
    # Resolved child process.
    resolved = resolve_window_identity(
        bare, child_process=child, child_pid=7)
    assert match_window(spec, [resolved]).hwnd == 1
    # AUMID alone (child exe unknown).
    by_aumid = resolve_window_identity(bare, aumid=aumid)
    assert match_window(spec, [by_aumid]).hwnd == 1
    # Harness identity agrees.
    record = {"title": title, "exe": FRAME, "hwnd": 1,
              "child_exe": child, "aumid": aumid}
    assert harness.window_matches_exes(
        record, set(spec.process_names))
    assert harness.window_matches_exes(
        {"title": title, "exe": FRAME, "hwnd": 1},
        set(spec.process_names))


def test_uwp_wrong_identity_and_browser_title_never_match():
    spec = spec_for_protocol("ms-calculator:")
    settings_frame = resolve_window_identity(
        WindowInfoLite(1, "Calculator", 100, FRAME),
        child_process="systemsettings.exe",
        aumid="windows.immersivecontrolpanel_x!App")
    assert match_window(spec, [settings_frame]) is None
    browser_tab = WindowInfoLite(2, "Calculator", 3, "brave.exe")
    assert match_window(spec, [browser_tab]) is None
    assert not harness.window_matches_exes(
        {"title": "Calculator", "exe": "brave.exe", "hwnd": 2},
        {"calculatorapp.exe"})
    # A different UWP app's frame title is not Calculator.
    assert not harness.window_matches_exes(
        {"title": "Settings", "exe": FRAME, "hwnd": 3},
        {"calculatorapp.exe"})


def test_harness_calculator_delta_foreground_vs_stale():
    before = [{"title": "Calculator", "exe": FRAME, "hwnd": 1,
               "foreground": False},
              {"title": "Calculator", "exe": FRAME, "hwnd": 2,
               "foreground": False}]
    after = [dict(before[0], foreground=True), before[1]]
    check = harness.delta_window_check(
        "calculator_open", before, after, "",
        exe="calculatorapp.exe,calculator.exe,calc.exe")
    assert check.ok is True
    # Stale rule intact: already foreground, nothing changed.
    stale = harness.delta_window_check(
        "calculator_open", after, [dict(w) for w in after], "",
        exe="calculatorapp.exe,calculator.exe,calc.exe")
    assert stale.ok is None


def _open_surface(windows, launched, focuser):
    return DesktopSurface(
        desktop_factory=lambda: object(),
        launcher=lambda target, argument="",
        approved_target=None: launched.append(target)
        or f"opened {target}",
        window_lister=lambda: list(windows),
        window_focuser=focuser, sleeper=lambda s: None)


def test_open_existing_uwp_app_foregrounds_without_relaunch():
    windows = [WindowInfoLite(9, "Calculator", 100, FRAME)]
    launched, focused = [], []

    def focuser(hwnd):
        focused.append(hwnd)
        windows[0] = WindowInfoLite(
            9, "Calculator", 100, FRAME, foreground=True)
        return True

    surface = _open_surface(windows, launched, focuser)
    out = surface.open("calculator")
    assert "brought to foreground" in out
    assert focused == [9] and launched == []


def test_open_existing_focus_refused_reuses_no_duplicate():
    windows = [WindowInfoLite(9, "Settings", 100, FRAME)]
    launched = []

    def launcher(target, argument="", approved_target=None):
        launched.append(target)
        windows[0] = WindowInfoLite(
            9, "Settings", 100, FRAME, foreground=True)
        return "opened"

    surface = DesktopSurface(
        desktop_factory=lambda: object(), launcher=launcher,
        window_lister=lambda: list(windows),
        window_focuser=lambda hwnd: False,
        sleeper=lambda s: None)
    out = surface.open("settings")
    # Focus refused: app is already open; launching a second
    # copy to chase foreground accumulates duplicates.
    assert launched == []
    assert "already open" in out
    assert "foreground not verified" in out


def test_open_already_foreground_is_honest_no_launch():
    windows = [WindowInfoLite(9, "Calculator", 100, FRAME,
                              foreground=True)]
    launched = []
    surface = _open_surface(windows, launched, lambda h: True)
    out = surface.open("calculator")
    assert "already open and foreground" in out
    assert launched == []


# ---------------------------------------------------------- T02 pointer
def test_pointer_return_user_grab_and_leave_cursor():
    pos = [(10, 20)]
    with PointerReturn(lambda: pos[-1],
                       lambda p: pos.append(p)) as guard:
        guard.expect((500, 500))
        pos.append((900, 900))  # user grabbed the mouse
    assert pos[-1] == (900, 900) and guard.user_moved

    pos = [(10, 20)]
    with PointerReturn(lambda: pos[-1], lambda p: pos.append(p),
                       leave_cursor=True) as guard:
        guard.expect((500, 500))
        pos.append((500, 500))
    assert pos[-1] == (500, 500)  # task explicitly leaves it


def test_pointer_return_restores_focus_and_on_failure():
    pos, focus = [(10, 20)], ["editor"]
    with pytest.raises(RuntimeError):
        with PointerReturn(
                lambda: pos[-1], lambda p: pos.append(p),
                restore_focus=True,
                focus_get=lambda: focus[-1],
                focus_set=lambda f: focus.append(f)) as guard:
            guard.expect((500, 500))
            pos.append((500, 500))
            focus.append("spotify")
            raise RuntimeError("click failed")
    assert pos[-1] == (10, 20)
    assert focus[-1] == "editor"


class _FakePointer:
    def __init__(self):
        self.pos = (1024, 257)

    def guard_factory(self, **kwargs):
        return PointerReturn(
            lambda: self.pos,
            lambda p: setattr(self, "pos", tuple(p)), **kwargs)


class _Rect:
    left, top = 400, 300

    def width(self):
        return 176

    def height(self):
        return 64


class _Info:
    def __init__(self, name, role="Button", handle=0):
        self.name, self.control_type = name, role
        self.handle = handle
        self.rectangle = _Rect()
        self.enabled = True
        self.is_password = False


class _Ctrl:
    def __init__(self, name, role="Button", on_click=None,
                 children=None, value=""):
        self.element_info = _Info(name, role)
        self._on_click = on_click
        self._children = children or []
        self.clicked = 0
        outer = self

        class _Iface:
            CurrentValue = value
        self.iface_value = _Iface() if value else None
        self._value = value

    def descendants(self):
        return list(self._children)

    def click_input(self):
        self.clicked += 1
        if self._on_click:
            self._on_click()

    double_click_input = click_input


def test_spotify_click_control_returns_pointer():
    pointer = _FakePointer()
    surface = DesktopSurface(
        desktop_factory=lambda: object(),
        launcher=lambda *a, **k: "ok",
        window_lister=lambda: [], sleeper=lambda s: None,
        pointer_guard_factory=pointer.guard_factory)
    # click_input lands the real pointer on the control centre.
    play = _Ctrl("Play Yellow by Coldplay",
                 on_click=lambda: setattr(
                     pointer, "pos", (488, 332)))
    assert surface._click_control(play) is True
    assert pointer.pos == (1024, 257)


def test_click_control_failure_still_returns_pointer():
    pointer = _FakePointer()
    surface = DesktopSurface(
        desktop_factory=lambda: object(),
        launcher=lambda *a, **k: "ok",
        window_lister=lambda: [], sleeper=lambda s: None,
        pointer_guard_factory=pointer.guard_factory)

    def boom():
        pointer.pos = (488, 332)
        raise RuntimeError("UIA died mid-click")

    assert surface._click_control(_Ctrl("Play", on_click=boom)) \
        is False
    assert pointer.pos == (1024, 257)


def _motor_plan():
    return MotorPlan(
        name="drag", delivery="foreground", space="screen",
        steps=[MotorStep("click", point=(500, 300),
                         label="drop")])


def test_motor_executor_returns_pointer_success_abort_failure():
    backend = RecordingBackend(start=(1024, 257))
    result = MotorExecutor(
        backend, sleeper=lambda s: None).execute(_motor_plan())
    assert result.ok and backend.position == (1024.0, 257.0)

    token = AbortToken()
    token.abort("user cancel")
    backend = RecordingBackend(start=(10, 20))
    result = MotorExecutor(
        backend, abort=token,
        sleeper=lambda s: None).execute(_motor_plan())
    assert result.aborted and backend.position == (10.0, 20.0)

    class Exploding(RecordingBackend):
        def click(self, button="left"):
            raise RuntimeError("device vanished")

    backend = Exploding(start=(10, 20))
    result = MotorExecutor(
        backend, sleeper=lambda s: None).execute(_motor_plan())
    assert not result.ok and backend.position == (10.0, 20.0)


def test_motor_executor_user_grab_and_leave_cursor():
    class Grabbed(RecordingBackend):
        def click(self, button="left"):
            super().click(button)
            self.position = (900.0, 900.0)  # user's hand

    backend = Grabbed(start=(10, 20))
    MotorExecutor(backend, sleeper=lambda s: None).execute(
        _motor_plan())
    assert backend.position == (900.0, 900.0)

    backend = RecordingBackend(start=(10, 20))
    MotorExecutor(backend, sleeper=lambda s: None,
                  leave_cursor=True).execute(_motor_plan())
    assert backend.position == (500.0, 300.0)


# ------------------------------------------------------------- T10 tabs
class _FakeWindow:
    def __init__(self, title, controls, handle=5):
        self._title = title
        self.controls = controls
        self.focused = 0
        self.element_info = _Info(
            title if isinstance(title, str) else "window",
            "Window", handle=handle)

    def window_text(self):
        return self._title() if callable(self._title) \
            else self._title

    def children(self):
        return list(self.controls() if callable(self.controls)
                    else self.controls)

    def descendants(self, control_type=None):
        return list(self.controls() if callable(self.controls)
                    else self.controls)

    def exists(self, timeout=0):
        return True

    def set_focus(self):
        self.focused += 1


class _FakeEditor:
    """Tabbed editor: tabs list, active tab, ctrl+w closes it,
    optional save dialog / stale modal windows alongside."""

    def __init__(self, tabs, content="", save_block=False):
        self.tabs = list(tabs)
        self.active = tabs[-1] if tabs else ""
        self.content = content
        self.save_block = save_block
        self.extra_windows = []
        self.keys = []
        self.window = _FakeWindow(
            lambda: f"{self.active} - Notepad" if self.active
            else "Notepad",
            lambda: self._controls())
        self.window.type_keys = self._type_keys
        self.window.rectangle = lambda: _Rect()

    def _controls(self):
        controls = []
        for name in self.tabs:
            tab = _Ctrl(name, "TabItem",
                        on_click=lambda n=name:
                        setattr(self, "active", n))
            controls.append(tab)
        if self.content:
            controls.append(_Ctrl("", "Document",
                                  value=self.content))
        return controls

    def _type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if keys == "^W" and self.active:
            if self.save_block:
                self.extra_windows.append(_save_dialog())
                return
            self.tabs.remove(self.active)
            self.active = self.tabs[-1] if self.tabs else ""

    def desktop(self):
        editor = self

        class _Desktop:
            def windows(self):
                return [editor.window] + editor.extra_windows

            def window(self, handle=None, title_re=None):
                for i, win in enumerate(editor.extra_windows):
                    win.element_info.handle = 50 + i
                    if handle == 50 + i:
                        return win
                return editor.window

            def active(self):
                return editor.window
        return _Desktop()


def _stale_modal(missing="note-old-run.txt", wording=None,
                 buttons=("OK",), on_dismiss=None):
    text = wording or f"Cannot find C:\\notes\\{missing}"
    holder = {}

    def dismiss():
        holder["gone"] = True
        if on_dismiss is not None:
            on_dismiss()

    win = _FakeWindow("Notepad", [_Ctrl(text, "Text")] + [
        _Ctrl(name, "Button",
              on_click=dismiss if name in (
                  "OK", "No", "Close", "Cancel") else None)
        for name in buttons])
    win.holder = holder
    return win


def _save_dialog():
    return _FakeWindow("Notepad", [
        _Ctrl("Do you want to save changes to note.txt?", "Text"),
        _Ctrl("Save", "Button"), _Ctrl("Don't Save", "Button"),
        _Ctrl("Cancel", "Button")])


def _editor_surface(editor, tmp_path, launched):
    pointer = _FakePointer()

    def launcher(target, argument="", approved_target=None):
        launched.append((target, argument))
        path = argument or target
        name = path.replace("\\", "/").rsplit("/", 1)[-1] \
            if path.endswith(".txt") else ""
        if name and name not in editor.tabs:
            editor.tabs.append(name)
            editor.active = name
        return "opened"

    def window_lister():
        title = (f"{editor.active} - Notepad" if editor.active
                 else "Notepad")
        infos = [WindowInfoLite(5, title, 7, "notepad.exe",
                                foreground=True)]
        # Visible titled modal/save windows are in the OS
        # window list in production, same editor process.
        for i, win in enumerate(editor.extra_windows):
            infos.append(WindowInfoLite(
                50 + i, win.window_text(), 7, "notepad.exe"))
        return infos

    return DesktopSurface(
        desktop_factory=editor.desktop, launcher=launcher,
        window_lister=window_lister, sleeper=lambda s: None,
        pointer_guard_factory=pointer.guard_factory)


def test_close_and_reopen_tab_with_stale_modal(tmp_path):
    note = tmp_path / "note-abc.txt"
    note.write_text("token123\nkal subah jaldi uthna hai",
                    encoding="utf-8", newline="")
    editor = _FakeEditor(
        ["other.txt", "note-abc.txt"],
        content="token123\nkal subah jaldi uthna hai")
    modal = _stale_modal(on_dismiss=lambda:
                         editor.extra_windows.remove(modal))
    editor.extra_windows.append(modal)
    launched = []
    surface = _editor_surface(editor, tmp_path, launched)
    out = surface.close_and_reopen_file(str(note))
    assert "closed tab and reopened note-abc.txt" in out
    assert "editor content exact against disk" in out
    assert "no blocking dialog" in out
    assert "dismissed 1 stale" in out
    assert modal.holder.get("gone") is True
    # Other tab untouched; exact file reopened once.
    assert editor.tabs == ["other.txt", "note-abc.txt"]
    assert editor.active == "note-abc.txt"
    assert len(launched) == 1


@pytest.mark.parametrize("wording", [
    "Cannot find D:\\old\\gone.txt",
    "The file D:\\old\\gone.txt does not exist",
    "Could not open 'gone.txt': file not found",
])
def test_stale_modal_wordings_dismissed(wording):
    assert is_stale_file_dialog("Editor", [wording], ["OK"])
    assert not is_stale_file_dialog(
        "Editor", [wording], ["Save", "Don't Save"])
    assert is_save_changes_dialog(
        "Editor", ["Do you want to save changes?"],
        ["Save", "Don't Save", "Cancel"])


def test_close_blocked_by_save_dialog_never_discards(tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("x", encoding="utf-8", newline="")
    editor = _FakeEditor(["note.txt"], save_block=True)
    surface = _editor_surface(editor, tmp_path, [])
    with pytest.raises(SurfaceUnavailable, match="unsaved"):
        surface.close_and_reopen_file(str(note))
    assert editor.tabs == ["note.txt"]  # nothing discarded


def test_reopen_missing_file_honest_and_modal_kept(tmp_path):
    missing = tmp_path / "missing.txt"
    editor = _FakeEditor(["other.txt"])
    modal = _stale_modal(missing="missing.txt")
    editor.extra_windows.append(modal)
    surface = _editor_surface(editor, tmp_path, [])
    # Dialog about the genuinely missing target is not swallowed.
    assert surface.dismiss_stale_file_dialogs(
        keep_path=str(missing)) == []
    assert not modal.holder.get("gone")
    with pytest.raises(SurfaceUnavailable, match="does not exist"):
        surface.close_and_reopen_file(str(missing))


def test_planner_close_reopen_emits_real_close_step():
    from friday.brain.planner import _plan_write_save
    planned = _plan_write_save(
        "Close that Notepad file and open it again from "
        "C:\\notes\\note-abc.txt so I can see it")
    assert planned is not None
    _toggle, steps, _why = planned
    assert [s.action for s in steps] == ["close_reopen_file"]
    assert steps[0].target.endswith("note-abc.txt")


def test_harness_reopen_tab_and_title_deltas():
    before = [{"title": "note-abc.txt - Notepad",
               "exe": "notepad.exe", "hwnd": 5,
               "tabs": ["other.txt", "note-abc.txt"]}]
    after = [dict(before[0])]
    tab_events = harness.window_transitions(
        before, [dict(before[0], title="other.txt - Notepad",
                      tabs=["other.txt"])])
    assert any(e["kind"] == "tab_closed"
               and e["tab"] == "note-abc.txt"
               for e in tab_events)
    check = harness.reopened_window_check(
        "reopen", before, after,
        title_re=re.escape("note-abc.txt"), events=tab_events)
    assert check.ok is True
    # Retitle away and back also attributes.
    retitle = [{"kind": "retitled",
                "old_title": "note-abc.txt - Notepad",
                "window": {"title": "other.txt - Notepad",
                           "exe": "notepad.exe", "hwnd": 5}}]
    assert harness.reopened_window_check(
        "reopen", before, after,
        title_re=re.escape("note-abc.txt"),
        events=retitle).ok is True
    # Stayed open the whole time: still UNVERIFIED.
    assert harness.reopened_window_check(
        "reopen", before, after,
        title_re=re.escape("note-abc.txt"),
        events=[]).ok is None
    # Stale modal check.
    assert harness.stale_modal_check(
        "modal", [{"texts": ["Cannot find C:\\x\\old.txt"],
                   "tabs": ["note-abc.txt"]}]).ok is False
    # Tabs alone no longer prove modal absence: the scan that
    # captured them may have been truncated before reaching a
    # dialog.  Only a conclusive scan (or anchored OCR) passes.
    assert harness.stale_modal_check(
        "modal", [{"tabs": ["note-abc.txt"]}]).ok is None
    scan = {"tabs": ["note-abc.txt"], "texts": [],
            "complete": True, "visited": 12, "named": 4,
            "pruned": 2, "errors": 0, "truncated": False,
            "deadline_exceeded": False, "reason": "complete"}
    assert harness.stale_modal_check(
        "modal", [{"tabs": ["note-abc.txt"], "texts": [],
                   "dialog_scan": scan}]).ok is True
    assert harness.stale_modal_check("modal", [{}]).ok is None


# -------------------------------------------------------------- latency
def test_spotify_playback_poll_checks_before_sleeping():
    sleeps = []

    class Audio:
        def now_playing(self, prefer_app=""):
            return MediaState("Yellow", "Coldplay", True,
                              "Spotify.exe")

    surface = DesktopSurface(
        desktop_factory=lambda: object(),
        launcher=lambda *a, **k: "ok", window_lister=lambda: [],
        sleeper=sleeps.append)
    media = surface._poll_spotify_playback(
        Audio(), "Yellow Coldplay")
    assert media is not None and media.playing
    assert sleeps == []  # no fixed sleep before first check
