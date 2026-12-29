"""T10 latency/modal holdouts with unseen shapes.

Pre-existing editor foreground, stale missing-file modal nested
deep with split text, dozens of tabs, many irrelevant top-level
windows, a modal that blocks the new tab, registry resurrection,
scan deadlines, working-phase cursor animation, first-cursor
anchoring and progress-first single-card panel commands.
"""
from __future__ import annotations

import time

from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.perception import Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface
from friday.overlay.cursor import VirtualCursor
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.progress import ProgressTracker
from friday.overlay.win32_overlay import Win32OverlayService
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
        self.clicked = 0
        if on_invoke is not None:
            def _invoke(_fn=on_invoke):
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
    """Many tabs + toolbar, modal nested last, split text."""

    def __init__(self, tabs, modal_texts=None, buttons=None):
        self.tabs = list(tabs)
        self.active = tabs[-1] if tabs else ""
        self.modal_texts = modal_texts
        self.buttons = buttons or []
        self.keys = []
        self.other_children_calls = 0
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
        self.others = []
        for i in range(12):
            other = _Ctrl(f"Other {i}", "Window",
                          children=[_Ctrl(f"row {j}", "Pane")
                                    for j in range(50)])
            other.element_info = _Info(
                f"Other {i}", "Window", handle=100 + i)
            orig_children = other.children

            def counted(_orig=orig_children):
                editor.other_children_calls += 1
                return _orig()
            other.children = counted
            other.window_text = lambda i=i: f"Other {i}"
            self.others.append(other)

    @property
    def modal_present(self):
        return self.modal_texts is not None

    def _controls(self):
        toolbar = _Ctrl("Toolbar", "ToolBar", children=[
            _Ctrl(f"Tool {i}", "Button") for i in range(60)])
        controls = [toolbar]
        for name in self.tabs:
            def _close(n=name):
                if n in self.tabs:
                    self.tabs.remove(n)
                    self.active = (self.tabs[-1]
                                   if self.tabs else "")
            controls.append(_Ctrl(
                name, "TabItem",
                on_click=lambda n=name: setattr(
                    self, "active", n),
                children=[_Ctrl("Close", "Button",
                                on_click=_close),
                          _Ctrl("", "Image")]))
        controls.append(_Ctrl(
            "Text editor", "Document",
            value="pay delete password save changes"))
        if self.modal_texts is not None:
            kids = [_Ctrl(text, "Text")
                    for text in self.modal_texts]
            for name, handler in self.buttons:
                kids.append(_Ctrl(name, "Button",
                                  on_invoke=handler))
            modal = _Ctrl("Pop-up", "Pane", children=[
                _Ctrl("", "Group", children=[
                    _Ctrl("", "Custom", children=[
                        _Ctrl("", "Pane", children=kids)])])])
            controls.append(modal)
        return controls

    def desktop(self):
        editor = self

        class _Desktop:
            def windows(self):
                # Irrelevant windows first: tiering, not list
                # order, must find the editor modal fast.
                return list(editor.others) + [editor.window]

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
        # A modal editor does not add the new tab.
        if name.endswith(".txt") and not editor.modal_present \
                and name not in editor.tabs:
            editor.tabs.append(name)
            editor.active = name
        return "opened"

    def window_lister():
        title = (f"{editor.active} - Editor"
                 if editor.active else "Editor")
        infos = [WindowInfoLite(
            100 + i, f"Other {i}", 50 + i, "someapp.exe",
            rect=(0, 0, 800, 600)) for i in range(12)]
        infos.append(WindowInfoLite(
            5, title, 7, "notepad.exe", foreground=True,
            rect=(100, 100, 900, 700)))
        return infos

    return DesktopSurface(
        desktop_factory=editor.desktop, launcher=launcher,
        window_lister=window_lister, sleeper=lambda s: None,
        open_timeout_s=2.0, **kwargs)


def test_preexisting_nested_modal_dismissed_before_open(tmp_path):
    tabs = ["Untitled", "diary.txt"] + \
        [f"old-{i}.txt" for i in range(35)]
    editor = _Editor(tabs)
    answered = []

    def answer(name):
        def _fn():
            answered.append(name)
            if name == "No":
                editor.modal_texts = None
        return _fn

    editor.modal_texts = [
        "Cannot find",
        r"C:\Users\Test User\My Documents\vanished note.txt",
        "Create a new file?",
    ]
    editor.buttons = [("Yes", answer("Yes")),
                      ("No", answer("No"))]
    surface = _surface(editor)
    path = tmp_path / "fresh note.txt"
    started = time.monotonic()
    out = surface.write_file(str(path), "alpha\nkal subah")
    elapsed = time.monotonic() - started
    assert path.read_text(encoding="utf-8") == "alpha\nkal subah"
    assert answered == ["No"]          # never Yes/create
    assert not editor.modal_present
    assert editor.tabs == tabs + ["fresh note.txt"]
    assert "read back verified" in out
    # Targeted scan never paid irrelevant windows' trees.
    assert editor.other_children_calls == 0
    assert elapsed < 5.0


def test_registry_stale_tab_closed_not_resurrected(tmp_path):
    registry = tmp_path / "registry.json"
    old = tmp_path / "made-earlier.txt"
    editor1 = _Editor([])
    _surface(editor1, jarvis_registry_path=str(registry)) \
        .write_file(str(old), "earlier body")
    old.unlink()

    editor2 = _Editor(["Untitled", "made-earlier.txt",
                       "user-diary.txt"])
    editor2.active = "made-earlier.txt"

    def ok():
        editor2.modal_texts = None
    editor2.modal_texts = [f"Cannot find {old}"]
    editor2.buttons = [("OK", ok)]
    surface2 = _surface(
        editor2, jarvis_registry_path=str(registry))
    fresh = tmp_path / "fresh.txt"
    surface2.write_file(str(fresh), "new body")
    assert not old.exists()            # not resurrected
    assert not editor2.modal_present
    assert editor2.tabs == ["Untitled", "user-diary.txt",
                            "fresh.txt"]


def test_missing_yes_no_without_create_wording_declines():
    snap = DialogSnapshot(
        title="Pop-up",
        texts=["Cannot find",
               r"D:\archive\gone-abc123.txt"],
        buttons=["Yes", "No"])
    decision = classify_dialog(snap, goal="write a note")
    assert decision.is_safe_click
    assert decision.button == "no"
    assert decision.missing_path.endswith("gone-abc123.txt")
    # Retry wording stays human: Yes/No there is not create.
    retry = DialogSnapshot(
        title="Pop-up",
        texts=[r"Cannot find D:\archive\gone-abc123.txt. "
               "Try again?"],
        buttons=["Yes", "No"])
    assert classify_dialog(retry).action == "human"


def test_slow_window_scan_respects_budget():
    class _Slow:
        element_info = _Info("slow", "Window", handle=5)

        def window_text(self):
            return "Slow - Editor"

        def children(self):
            kids = []
            for i in range(400):
                kid = _Ctrl(f"pane {i}", "Pane")

                def slow_children():
                    time.sleep(0.01)
                    return [_Ctrl("x", "Text")]
                kid.children = slow_children
                kids.append(kid)
            return kids

    editor = _Editor(["Untitled"])
    editor.window = _Slow()
    surface = _surface(editor)
    started = time.monotonic()
    result = surface.recover_dialogs(
        purpose="write_file", budget_s=0.6,
        targeted_only=True)
    assert time.monotonic() - started < 3.0
    assert result["recovered"] == []


def test_type_phase_holds_pulses_and_frames_advance():
    now = [1000.0]
    cursor = VirtualCursor(
        monitors=[Monitor(Rect(0, 0, 1920, 1080),
                          primary=True)],
        clock=lambda: now[0])
    tracker = ProgressTracker()
    task_id = tracker.create_task("write note")
    tracker.task_started(task_id)
    cursor.intent(task_id, "type", Rect(100, 100, 900, 700),
                  label="Writing note.txt")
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
    pulses = []
    frames = []
    for step in range(6):
        now[0] = 1000.0 + step * 0.3
        frame = cursor.tick()
        assert frame["visible"] is True
        pulses.append(frame["pulse"])
        service._render_once()
        frames.append(service.frames_rendered)
    assert cursor.working is True
    assert cursor.active is True
    assert len({str(p) for p in pulses if p}) >= 3
    assert frames[-1] > frames[0]
    # Still held well past idle-hide during a long step.
    now[0] += 30.0
    assert cursor.tick()["visible"] is True
    assert cursor.tick()["phase"] == "type"


def test_success_intent_pulses_on_arrival():
    now = [50.0]
    cursor = VirtualCursor(
        monitors=[Monitor(Rect(0, 0, 1920, 1080),
                          primary=True)],
        clock=lambda: now[0])
    cursor.intent("t", "type", Rect(400, 300, 200, 100),
                  label="Writing")
    now[0] += 1.0
    assert cursor.tick()["phase"] == "type"
    cursor.intent("t", "success", Rect(400, 300, 200, 100),
                  label="Done")
    frame = cursor.tick()
    assert frame["phase"] == "success"
    assert frame["pulse"] is not None
    now[0] += 0.2
    later = cursor.tick()
    assert later["pulse"] != frame["pulse"]


class _FileDesktop:
    name = "desktop"

    def __init__(self, cursor):
        self.cursor = cursor
        self.cursor_at_write = None
        self.last_target_rect = (100, 100, 900, 700)

    def observe(self):
        return Observation(surface="desktop", title="Editor")

    def window_rect_for_title(self, fragment):
        return None

    def editor_window_rect(self, filename=""):
        return (100, 100, 900, 700)

    def write_file(self, path, content):
        status = self.cursor.status()
        self.cursor_at_write = (status["visible"],
                                status["pending_phase"],
                                status["label"])
        return ("evidence: wrote note.txt exactly; "
                    "window verified")


def test_file_step_cursor_visible_before_write():
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    surface = _FileDesktop(cursor)
    operator = HumanOperator(
        surface, ProfileGate(Profile(
            user_name="Test", autonomy_preset="limitless")),
        pace_seconds=0, sleeper=lambda s: None,
        progress=tracker, cursor=cursor)
    result = operator.run(
        "write note", "files",
        [RoutineStep("write_file", r"C:\notes\new-note.txt",
                     text="alpha")])
    assert result.ok, result.detail
    visible, phase, label = surface.cursor_at_write
    assert visible is True
    assert phase == "type"
    assert "new-note.txt" in label
    task = tracker.get(result.task_id)
    assert task["state"] == "done"
    assert task["cursor"]["phase"] == "success"


def test_panel_command_one_progress_card_from_entry(
        tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from fastapi.testclient import TestClient

    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                ProfileStore)

    class _Surface:
        name = "desktop"

        def observe(self):
            return Observation(surface="desktop", title="Desktop")

        def open(self, target, argument=""):
            return f"evidence: {target} window is open"

        def write_file(self, path, content):
            return ("evidence: wrote note.txt exactly; "
                    "window verified")

        def editor_window_rect(self, filename=""):
            return (100, 100, 900, 700)

        def window_rect_for_title(self, fragment):
            return (100, 100, 900, 700)

    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        surface=_Surface())
    panel.operator.pace = 0.01
    command = (
        "Open Notepad and write these two lines exactly: "
        "first line TOKEN123 and second line kal subah, "
        r"then save the file as C:\notes\note.txt")
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as client:
        response = client.post(
            "/api/panel/command", json={"text": command})
        assert response.status_code == 200, response.text
        body = response.json()
        deadline = time.time() + 10
        cards = []
        while time.time() < deadline:
            cards = panel.progress.snapshot(
                include_finished=30)["tasks"]
            if cards and cards[0]["state"] in (
                    "done", "error", "denied", "killed"):
                break
            time.sleep(0.02)
        assert len(cards) == 1, cards
        assert body["progress_id"] == cards[0]["id"]
        assert cards[0]["state"] == "done"
        # Answer path also gets exactly one finished card.
        response = client.post(
            "/api/panel/command", json={"text": "hello"})
        assert response.status_code == 200, response.text
        cards = panel.progress.snapshot(
            include_finished=30)["tasks"]
        assert len(cards) == 2, cards
        assert response.json()["progress_id"] == cards[0]["id"]
        assert cards[0]["state"] == "done"
