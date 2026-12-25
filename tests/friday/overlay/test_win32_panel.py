"""Win32 overlay construction (fake DLLs) + panel API + rendering."""
import json
import os
import time

import pytest

os.environ.setdefault("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_NO_SURFACE", "1")

from friday.overlay import ProgressTracker, VirtualCursor
from friday.overlay.geometry import Monitor, Rect
from friday.overlay.render import (
    draw_commands, estimate_text_width, label_pill_rect,
    progress_card_commands, render_preview_png)
from friday.overlay.win32_overlay import (
    HTTRANSPARENT, MAX_MESSAGES_PER_FRAME, SW_SHOWNOACTIVATE,
    WDA_EXCLUDEFROMCAPTURE, WDA_NONE,
    WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST,
    WS_EX_TRANSPARENT, Win32OverlayService, _LayeredWindow,
    commands_bbox, hit_test_result, overlay_ex_style)


class FakeDll:
    """Records every call; returns plausible handles/values."""

    def __init__(self, name="dll"):
        self.name = name
        self.calls = []
        self._next = 1000
        self._visible = {}

    def __getattr__(self, attr):
        def call(*args):
            self.calls.append((attr, args))
            if attr in ("CreateWindowExW", "CreateCompatibleDC",
                        "CreateDIBSection", "SelectObject",
                        "CreatePen", "CreateSolidBrush", "CreateFontW",
                        "GetDC", "GetStockObject",
                        "GetModuleHandleW"):
                self._next += 1
                return self._next
            if attr == "GetSystemMetrics":
                return {76: -1920, 77: 0, 78: 4480, 79: 1440}[args[0]]
            if attr == "ShowWindow":
                self._visible[args[0]] = args[1] != 0
                return 1
            if attr == "IsWindowVisible":
                return 1 if self._visible.get(args[0]) else 0
            return 1
        return call

    def called(self, name):
        return [args for attr, args in self.calls if attr == name]


def make_window(capture_excluded=True):
    user32, gdi32, kernel32 = FakeDll("user32"), FakeDll("gdi32"), \
        FakeDll("kernel32")
    window = _LayeredWindow(user32, gdi32, kernel32,
                            "JarvisVirtualCursor",
                            capture_excluded=capture_excluded)
    assert window.create(None)
    return window, user32, gdi32, kernel32


def test_overlay_style_click_through_no_activate_topmost():
    style = overlay_ex_style()
    for flag in (WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOPMOST,
                 WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE):
        assert style & flag
    assert hit_test_result() == HTTRANSPARENT


def test_window_create_affinity_and_show_noactivate():
    window, user32, _gdi, _kernel = make_window()
    create = user32.called("CreateWindowExW")[0]
    assert create[0] == overlay_ex_style()
    affinity = user32.called("SetWindowDisplayAffinity")[0]
    assert affinity[1] == WDA_EXCLUDEFROMCAPTURE
    assert window.affinity_applied is True
    window.show()
    show = user32.called("ShowWindow")[0]
    assert show[1] == SW_SHOWNOACTIVATE
    # Focus theft would need one of these; none may ever be called.
    for forbidden in ("SetFocus", "SetForegroundWindow",
                      "BringWindowToTop", "SetActiveWindow",
                      "SetCursorPos"):
        assert not user32.called(forbidden)


def test_window_render_uses_layered_update_small_bbox():
    window, user32, gdi32, _kernel = make_window()
    commands = draw_commands(
        {"visible": True, "x": 500, "y": 400, "phase": "click",
         "color": "#2ee6a8", "glyph": "arrow",
         "label": "Clicking Compose", "opacity": 1.0, "scale": 1.0,
         "angle_deg": -35,
         "highlight": {"x": 430, "y": 380, "w": 140, "h": 44},
         "trail": [{"x": 450, "y": 360, "radius": 5,
                    "opacity": 0.2}],
         "pulse": {"radius": 20, "opacity": 0.5}},
        bounds=Rect(0, 0, 1920, 1080))
    assert window.render(commands)
    updates = user32.called("UpdateLayeredWindow")
    assert len(updates) == 1
    dib = gdi32.called("CreateDIBSection")[0]
    header = dib[1]._obj.bmi_header
    assert header.bi_width < 700 and abs(header.bi_height) < 400
    assert gdi32.called("Polygon")      # cursor glyph
    assert gdi32.called("RoundRect")    # highlight + label pill
    assert gdi32.called("TextOutW")     # label text
    assert window.visible is True
    window.hide()
    assert window.visible is False


def test_window_render_empty_hides_and_huge_refused():
    window, user32, _gdi, _kernel = make_window()
    assert window.render([]) is True
    huge = [{"op": "round_rect",
             "rect": {"x": 0, "y": 0, "w": 9000, "h": 9000},
             "radius": 10, "fill": "#10162b", "fill_opacity": 1.0}]
    assert window.render(huge) is False
    assert "too large" in window.last_error


def test_service_with_fake_dlls_runs_and_stops():
    tracker = ProgressTracker()
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    service = Win32OverlayService(
        cursor, tracker, user32=FakeDll("user32"),
        gdi32=FakeDll("gdi32"), kernel32=FakeDll("kernel32"))
    status = service.start()
    assert status["running"] is True, status
    tid = tracker.create_task("demo job")
    tracker.task_started(tid)
    cursor.intent(tid, "click", Rect(400, 300, 120, 40),
                  label="Clicking OK")
    service.wake()
    time.sleep(0.25)
    assert service.frames_rendered >= 1
    service.stop()
    assert service.running is False


def test_pump_messages_bounded_when_peek_always_truthy():
    # Regression: FakeDll.PeekMessageW returns 1 forever (real Win32
    # returns 0 on an empty queue); the unbounded pump hung the
    # overlay thread on Windows for 20m.  One frame must dispatch at
    # most MAX_MESSAGES_PER_FRAME and return.
    service = Win32OverlayService(VirtualCursor(), ProgressTracker())
    user32 = FakeDll("user32")
    dispatched = service._pump_messages(user32)
    assert dispatched == MAX_MESSAGES_PER_FRAME
    assert len(user32.called("PeekMessageW")) == MAX_MESSAGES_PER_FRAME
    assert len(user32.called("DispatchMessageW")) == \
        MAX_MESSAGES_PER_FRAME


def test_pump_messages_stops_when_queue_empty():
    class FiniteDll(FakeDll):
        def __init__(self, pending):
            super().__init__("user32")
            self.pending = pending

        def PeekMessageW(self, *args):
            self.calls.append(("PeekMessageW", args))
            if self.pending:
                self.pending -= 1
                return 1
            return 0

    service = Win32OverlayService(VirtualCursor(), ProgressTracker())
    user32 = FiniteDll(3)
    assert service._pump_messages(user32) == 3
    assert len(user32.called("DispatchMessageW")) == 3
    assert service._pump_messages(FiniteDll(0)) == 0


def test_capture_affinity_toggle_reapplies_once():
    window, user32, _gdi, _kernel = make_window(capture_excluded=True)
    assert [a[1] for a in user32.called("SetWindowDisplayAffinity")] == \
        [WDA_EXCLUDEFROMCAPTURE]
    # Demo mode: screenshots must actually see the cursor.
    window.set_capture_excluded(False)
    assert [a[1] for a in user32.called("SetWindowDisplayAffinity")] == \
        [WDA_EXCLUDEFROMCAPTURE, WDA_NONE]
    assert window.affinity_applied is False
    # Unchanged setting: no per-frame API spam.
    window.set_capture_excluded(False)
    assert len(user32.called("SetWindowDisplayAffinity")) == 2
    window.set_capture_excluded(True)
    assert user32.called("SetWindowDisplayAffinity")[-1][1] == \
        WDA_EXCLUDEFROMCAPTURE
    assert window.affinity_applied is True


def test_render_once_reapplies_affinity_to_both_windows():
    cursor = VirtualCursor(monitors=[
        Monitor(Rect(0, 0, 1920, 1080), primary=True)])
    service = Win32OverlayService(cursor, ProgressTracker())
    cursor_window, cursor_user32, _g, _k = make_window()
    card_window, card_user32, _g2, _k2 = make_window()
    service._cursor_window = cursor_window
    service._card_window = card_window
    cursor.settings.capture_excluded = False
    service._render_once()
    for dll in (cursor_user32, card_user32):
        affinities = [a[1] for a in
                      dll.called("SetWindowDisplayAffinity")]
        assert affinities == [WDA_EXCLUDEFROMCAPTURE, WDA_NONE]
    service._render_once()  # unchanged: still no extra calls
    for dll in (cursor_user32, card_user32):
        assert len(dll.called("SetWindowDisplayAffinity")) == 2
    cursor.settings.capture_excluded = True
    service._render_once()
    for dll in (cursor_user32, card_user32):
        assert dll.called("SetWindowDisplayAffinity")[-1][1] == \
            WDA_EXCLUDEFROMCAPTURE


def test_service_off_windows_honest_status(monkeypatch):
    import friday.overlay.win32_overlay as overlay_mod
    monkeypatch.setattr(overlay_mod.sys, "platform", "linux")
    service = Win32OverlayService(VirtualCursor(), ProgressTracker())
    status = service.start()
    assert status["running"] is False
    assert "unavailable" in status["detail"]


def test_commands_bbox_and_label_flip():
    commands = draw_commands(
        {"visible": True, "x": 1900, "y": 1060, "phase": "click",
         "color": "#39d0ff", "glyph": "arrow",
         "label": "Clicking the very long labelled button",
         "opacity": 1.0, "scale": 1.0, "angle_deg": -35,
         "highlight": None, "trail": [], "pulse": None},
        bounds=Rect(0, 0, 1920, 1080))
    pill = next(c for c in commands if c["op"] == "round_rect")
    assert pill["rect"]["x"] + pill["rect"]["w"] <= 1920
    assert pill["rect"]["y"] + pill["rect"]["h"] <= 1080
    bbox = commands_bbox(commands)
    assert bbox is not None and bbox.w < 800
    rect = label_pill_rect(10, 10, "Hi", Rect(0, 0, 1920, 1080))
    assert rect.x > 10  # normal side when space allows


def test_progress_card_commands_honest():
    card = {"goal": "Find invoice", "state": "running",
            "detail": "", "current_step": {"label": "Clicking Search"},
            "steps_done": 1, "steps_total": 3, "elapsed_s": 42}
    commands = progress_card_commands(card, Rect(0, 0, 1920, 1080))
    texts = [c["text"] for c in commands if c["op"] == "text"]
    assert "1/3 steps" in texts
    assert not any("%" in t for t in texts)
    card2 = dict(card, steps_total=None, steps_done=0)
    texts2 = [c["text"] for c in
              progress_card_commands(card2, Rect(0, 0, 1920, 1080))
              if c["op"] == "text"]
    assert not any("%" in t or "/3" in t for t in texts2)


def test_progress_card_text_fits_card():
    # Goal/subtitle must fit the 360px card beside the orb and
    # (goal row) clear of the elapsed label; wide glyphs and a
    # long elapsed value shrink the budget further.
    cases = [
        ("Open Gmail and find the invoice from the electricity "
         "board and download it",
         "Clicking the search box and typing the sender name "
         "to filter the messages", 42),
        ("W" * 80, "M" * 80, 754),
        ("Summarise my unread emails and draft replies to the "
         "important ones",
         "Reading the third message in the inbox thread", None),
        ("Find invoice", "Clicking Search", 42),
    ]
    for goal, subtitle, elapsed in cases:
        card = {"goal": goal, "state": "running",
                "current_step": {"label": subtitle},
                "steps_done": 1, "steps_total": 3,
                "elapsed_s": elapsed}
        commands = progress_card_commands(
            card, Rect(0, 0, 1920, 1080))
        rect = commands[0]["rect"]
        right = rect["x"] + rect["w"] - 18  # right padding
        # Goal/subtitle wrap to at most two lines; every line
        # fits inside the right padding and carries max_width
        # for the GDI renderer's measured ellipsising.
        goal_cmds = [c for c in commands if c["op"] == "text"
                     and c["anchor"] == "lm" and c["size"] == 14.5]
        sub_cmds = [c for c in commands if c["op"] == "text"
                    and c["anchor"] == "lm" and c["size"] == 12.5]
        assert 1 <= len(goal_cmds) <= 2
        assert 1 <= len(sub_cmds) <= 2
        for cmd in goal_cmds + sub_cmds:
            assert cmd["x"] + estimate_text_width(
                cmd["text"], cmd["size"]) <= right
            assert estimate_text_width(
                cmd["text"], cmd["size"]) <= cmd["max_width"] + 1
        if elapsed is not None:
            elapsed_cmd = next(
                c for c in commands if c["op"] == "text"
                and c["anchor"] == "rm"
                and c["y"] == rect["y"] + 24)
            elapsed_start = elapsed_cmd["x"] - \
                estimate_text_width(elapsed_cmd["text"], 12)
            assert goal_cmds[0]["x"] + estimate_text_width(
                goal_cmds[0]["text"], 14.5) <= elapsed_start - 8
    # Short text is shown verbatim, long text ends in ellipsis.
    commands = progress_card_commands(
        {"goal": "Find invoice", "state": "running",
         "current_step": {"label": "Clicking Search"},
         "elapsed_s": 42}, Rect(0, 0, 1920, 1080))
    texts = [c["text"] for c in commands if c["op"] == "text"]
    assert "Find invoice" in texts
    long_cmds = progress_card_commands(
        {"goal": "x" * 80, "state": "running",
         "current_step": {"label": "y" * 80},
         "elapsed_s": 42}, Rect(0, 0, 1920, 1080))
    long_texts = [c["text"] for c in long_cmds
                  if c["op"] == "text" and c["anchor"] == "lm"]
    # Wrapped: the last line of each block ellipsises.
    assert long_texts[1].endswith("…")
    assert long_texts[-1].endswith("…")


def test_render_preview_png_desktop_and_mobile(tmp_path):
    tracker = ProgressTracker()
    tid = tracker.create_task("Find the invoice in Gmail",
                              lane="background")
    tracker.task_started(tid)
    tracker.plan_ready(tid, [{"action": "open", "target": "mail"},
                             {"action": "click", "target": "Search"}])
    tracker.step_done(tid, 0, evidence="Inbox")
    tracker.step_started(tid, 1, action="click", target="Search")
    card = tracker.get(tid)
    for name, width, height in (("desktop.png", 1280, 800),
                                ("mobile.png", 390, 844)):
        commands = draw_commands(
            {"visible": True, "x": width * 0.4, "y": height * 0.4,
             "phase": "click", "color": "#39d0ff", "glyph": "arrow",
             "label": "Clicking Search mail", "opacity": 1.0,
             "scale": 1.0, "angle_deg": -35,
             "highlight": {"x": width * 0.4 - 70,
                           "y": height * 0.4 - 22, "w": 140, "h": 44},
             "trail": [], "pulse": {"radius": 24, "opacity": 0.6}},
            progress_card=card, bounds=Rect(0, 0, width, height))
        path = tmp_path / name
        render_preview_png(commands, str(path), width=width,
                           height=height)
        assert path.stat().st_size > 3000


# ---------------------------------------------------------------- panel API
@pytest.fixture()
def panel_client(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_jarvis_api(api_key="",
                                      panel=panel)) as client:
        yield client, panel


def test_panel_progress_endpoints(panel_client):
    client, panel = panel_client
    snap = client.get("/api/panel/progress").json()
    assert snap["schema"] == "jarvis.progress/1"
    tid = panel.progress.create_task("panel job")
    panel.progress.task_started(tid)
    got = client.get(f"/api/panel/progress/{tid}").json()
    assert got["task"]["goal"] == "panel job"
    assert client.post(
        f"/api/panel/progress/{tid}/pause").json()[
        "pause_requested"] is True
    assert client.post(
        f"/api/panel/progress/{tid}/resume").json()[
        "resumed"] is True
    assert client.post(
        f"/api/panel/progress/{tid}/cancel").json()[
        "cancel_requested"] is True
    assert client.get("/api/panel/progress/nope").status_code == 404
    events = client.get("/api/panel/progress/events?since=0").json()
    assert events["events"] and events["latest_seq"] >= 3


def test_panel_overlay_settings_and_demo(panel_client):
    client, panel = panel_client
    overlay = client.get("/api/panel/overlay").json()
    assert overlay["cursor"]["settings"]["enabled"] is True
    updated = client.put("/api/panel/overlay/settings", json={
        "reduced_motion": True, "show_labels": False}).json()
    assert updated["settings"]["reduced_motion"] is True
    assert panel.cursor.settings.show_labels is False
    bad = client.put("/api/panel/overlay/settings",
                     json={"nonsense": True})
    assert bad.status_code == 422
    demo = client.post("/api/panel/overlay/demo").json()
    assert demo["task_id"]
    deadline = time.time() + 8
    state = ""
    while time.time() < deadline:
        task = panel.progress.get(demo["task_id"])
        state = task["state"]
        if state == "done":
            break
        time.sleep(0.1)
    assert state == "done"
    assert "nothing was clicked" in json.dumps(
        panel.progress.get(demo["task_id"]))


def test_panel_sse_stream(panel_client):
    client, panel = panel_client
    panel.progress.create_task("stream job")
    response = client.get(
        "/api/panel/progress/stream?since=0&max_seconds=0.3")
    assert response.status_code == 200
    assert "event: snapshot" in response.text
    assert "stream job" in response.text


def test_panel_html_progress_ui(panel_client):
    client, _panel = panel_client
    html = client.get("/panel").text
    for marker in ("What Jarvis is doing", "renderProgress",
                   "ovEnabled", "ovReduced", "prefers-reduced-motion",
                   "data-cancel", "aria-live"):
        assert marker in html, marker
    # No fake percent in the progress renderer.
    # Bar width from the real (null-preserving) fraction only.
    # (Pin updated in a11y18: it named a pre-fixes7 expression
    # that no longer existed on bf03c9e, so it failed on base.)
    assert "const frac = num(t.fraction, null);" in html
    # Bar width is verified steps only, capped at 99 until
    # done; a raw fraction percent must not reappear.
    assert "Math.round(100 * stepsDone / stepsTotal)" in html
    assert "t.state === \"done\" ? 100 : 99" in html or \
        't.state === "done"? 100: 99' in html
    assert "Math.round(frac * 100)" not in html
