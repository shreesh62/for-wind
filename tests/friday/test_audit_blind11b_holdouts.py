"""Blind/pass-only handler holdouts (audit stream B).

Fakes raise in previously swallowed spots; failure must not
read as success/empty/clean/verified/foreground/idle.
"""
import json
import os

import pytest


def boom(*_a, **_k):
    raise RuntimeError()  # empty str(exc): type must survive


# ---------------------------------------------------------- active window
def test_active_window_sensor_failures_are_named_not_empty():
    from friday.perception.active_window import (
        observe_active_window)

    class Desktop:
        get_active_window = boom
        get_ui_elements = boom
        get_cursor_position = boom
        get_focused_element = boom

    class Screen:
        grab = boom

    class Ocr:
        available = False

    state = observe_active_window(
        desktop=Desktop(), screen=Screen(), ocr=Ocr(),
        want_vision=True)
    errors = state.sensor_errors
    joined = " | ".join(errors)
    assert "active window read failed: RuntimeError" in joined
    assert "UI element read failed: RuntimeError" in joined
    assert "screen capture failed: RuntimeError" in joined
    assert "vision requested but not run" in joined


def test_active_window_ocr_unavailable_is_unknown_not_empty():
    from friday.perception.active_window import (
        populate_active_window)
    from friday.perception.world_state import WorldStateBuilder

    class Shot:
        pixel_hash = "abc"
        image = object()

    class Screen:
        def grab(self):
            return Shot()

    class Ocr:
        available = False

    builder = populate_active_window(
        WorldStateBuilder(), desktop=object(),
        screen=Screen(), ocr=Ocr())
    assert any("text regions unknown" in e
               for e in builder.sensor_errors)


# ---------------------------------------------------------- pointer
def test_pointer_unknown_user_move_yields():
    from friday.human.pointer_layout import PointerCommandGuard

    guard = PointerCommandGuard(lambda: None, lambda p: None)
    guard.origin = None
    # Inert guard (no pointer backend): not user movement,
    # but the unknown is named, never clean.
    assert guard.user_moved_now() is False
    assert "origin unknown" in guard.last_pointer_error

    guard2 = PointerCommandGuard(boom, lambda p: None)
    guard2.origin = (10, 10)
    assert guard2.user_moved_now() is True
    assert "RuntimeError" in guard2.last_pointer_error


def test_pointer_unreadable_current_does_not_yank():
    from friday.human.pointer_layout import PointerReturn

    sets = []
    state = {"point": (5, 5), "fail": False}

    def get():
        if state["fail"]:
            raise RuntimeError()
        return state["point"]

    guard = PointerReturn(get, sets.append)
    with guard:
        state["fail"] = True
    assert sets == []
    assert guard.restored is False
    assert "RuntimeError" in guard.restore_error


def test_pointer_poll_errors_block_os_warp_attribution():
    from friday.human.pointer_layout import PointerCommandGuard

    state = {"point": (0, 0)}
    guard = PointerCommandGuard(
        lambda: state["point"], lambda p: state.update(point=p),
        poll_s=0.01)
    with guard:
        guard.poll_errors = 3
        guard.last_poll_error = "RuntimeError"
        state["point"] = (500, 500)
    assert guard.attribution == "unknown"
    assert state["point"] == (500, 500)  # left alone
    assert "poll_errors=3" in guard.evidence


def test_pointer_focus_restore_requires_readback():
    from friday.human.pointer_layout import PointerReturn

    focus = {"hwnd": 111}
    guard = PointerReturn(
        lambda: (0, 0), lambda p: None, restore_focus=True,
        focus_get=lambda: focus["hwnd"],
        focus_set=lambda hwnd: None)  # setter does nothing
    with guard:
        focus["hwnd"] = 222
    assert guard.focus_restored is False
    assert "readback mismatch" in guard.focus_error


def test_animate_pointer_abort_on_direct_set_path():
    from friday.human.pointer_layout import animate_pointer

    sets = []
    out = animate_pointer(
        boom, sets.append, (100, 100), abort=lambda: True)
    assert out == []
    assert sets == []


# ---------------------------------------------------------- executor
def _operator(surface=None, **attrs):
    from friday.human.executor import HumanOperator

    op = HumanOperator.__new__(HumanOperator)
    op.surface = surface
    op.pace = 0.01
    op._sleep = lambda _s: None
    op._cursor_to = lambda *a, **k: None
    op._cursor_status = lambda *a, **k: None
    from types import SimpleNamespace
    op._ctx = SimpleNamespace(task_id="task-1")
    op.kill = SimpleNamespace(tripped=False)
    op.progress = None
    for name in ("last_progress_error", "last_cursor_error",
                 "last_cancel_check_error", "last_observe_error",
                 "last_dialog_recovery_error",
                 "last_vision_ground_error", "last_routine_error"):
        setattr(op, name, "")
    for key, value in attrs.items():
        setattr(op, key, value)
    return op


def test_executor_vision_ground_failure_is_not_a_clean_miss():
    from friday.human.perception import Observation
    from friday.human.routines import RoutineStep

    class Surface:
        ground_vision = staticmethod(boom)

    op = _operator(Surface())
    obs = Observation("desktop", "App", "", (), "")
    with pytest.raises(LookupError, match="RuntimeError"):
        op._resolve(RoutineStep("click", target="Play"), obs,
                    ("button",), fuzzy=False)
    assert "RuntimeError" in op.last_vision_ground_error


def test_executor_open_signature_unknown_keeps_argument():
    from friday.human.routines import RoutineStep

    def bad_open(target, argument=""):
        return "opened"
    bad_open.__signature__ = "not-a-signature"  # type: ignore

    class Surface:
        open = staticmethod(bad_open)

    surface = Surface()
    op = _operator(surface)
    with pytest.raises(RuntimeError, match="argument"):
        op._act(RoutineStep("open", target="spotify",
                            text="https://example.com"),
                obs=None, fuzzy=False)


def test_executor_media_signature_unknown_keeps_query():
    from friday.human.routines import RoutineStep

    def bad_media(action, text=""):
        return "played"
    bad_media.__signature__ = "bad"  # type: ignore

    class Surface:
        media_control = staticmethod(bad_media)

    surface = Surface()
    op = _operator(surface)
    with pytest.raises(RuntimeError, match="query"):
        op._act(RoutineStep("media", target="play",
                            text="Yellow"), obs=None, fuzzy=False)


def test_executor_cancel_install_failure_fails_closed():
    class Surface:
        set_cancel_check = staticmethod(boom)

    op = _operator(Surface())
    with pytest.raises(RuntimeError, match="RuntimeError"):
        op._install_cancel_check()
    assert "RuntimeError" in op.last_cancel_check_error


def test_executor_control_check_failure_reads_cancel():
    class Tracker:
        control_flags = staticmethod(boom)

    op = _operator(object(), progress=Tracker())
    assert op._control_check() == "cancel"
    assert "RuntimeError" in op.last_cancel_check_error


def test_executor_dialog_recovery_failure_is_not_clean():
    class Surface:
        recover_dialogs = staticmethod(boom)

    op = _operator(Surface())
    from friday.human.routines import RoutineStep
    result = op._recover_dialogs(
        RoutineStep("click", target="OK"), "goal")
    assert result["ok"] is False
    assert "RuntimeError" in result["error"]
    assert "RuntimeError" in op.last_dialog_recovery_error


def test_executor_video_spec_unparseable_fails_verify():
    from friday.human.perception import Observation
    from friday.human.routines import RoutineStep

    op = _operator(object())
    obs = Observation("desktop", "Editor", "", (), "")
    step = RoutineStep("video_edit", target="clip",
                       text="{not json")
    ok, evidence = op._verify(
        step, obs, obs,
        "evidence: exported clip.mp4; duration 5s; "
        "1920x1080 30fps; bytes 50000; checks 3/3 passed")
    assert ok is False
    assert "unparseable" in evidence


# ---------------------------------------------------------- real backends
def test_cloaked_unknown_reads_cloaked_not_visible():
    from friday.windows.real_backends import _is_cloaked

    class Dwm:
        DwmGetWindowAttribute = staticmethod(boom)

    class Windll:
        dwmapi = Dwm()

    class Ctypes:
        windll = Windll()

    assert _is_cloaked(Ctypes(), 123) is True


def test_muted_unknown_raises_not_unmuted():
    from friday.windows.real_backends import PycawAudioBackend
    from friday.windows.uia import SurfaceUnavailable

    class Endpoint:
        GetMute = boom
        GetMasterVolumeLevelScalar = lambda self: 0.5

    backend = PycawAudioBackend(endpoint=Endpoint())
    with pytest.raises(SurfaceUnavailable, match="RuntimeError"):
        backend.is_muted()
    status = backend.status()
    assert status["muted"] is None
    assert status["volume"] == 50
    assert any("muted:" in e for e in status["errors"])


def test_set_volume_still_muted_is_failure():
    from friday.windows.real_backends import PycawAudioBackend
    from friday.windows.uia import SurfaceUnavailable

    class Endpoint:
        def SetMasterVolumeLevelScalar(self, level, _ctx):
            self.level = level

        def SetMute(self, muted, _ctx):
            raise RuntimeError()

        def GetMute(self):
            return 1

        def GetMasterVolumeLevelScalar(self):
            return 0.5

    backend = PycawAudioBackend(endpoint=Endpoint())
    with pytest.raises(SurfaceUnavailable, match="still muted"):
        backend.set_volume(0.5)


class _FakeSession:
    def __init__(self, source, title="Song", playing=True):
        self.source_app_user_model_id = source
        self._title = title
        self._playing = playing
        self.skipped = False

    def get_playback_info(self):
        from types import SimpleNamespace
        return SimpleNamespace(
            playback_status=4 if self._playing else 5)

    def try_get_media_properties_async(self):
        from types import SimpleNamespace
        return SimpleNamespace(
            title=self._title, artist="Artist",
            album_title="", album_artist="", subtitle="",
            playback_type=1, genres=())

    def get_timeline_properties(self):
        raise RuntimeError()

    def try_skip_next_async(self):
        self.skipped = True
        return True


def test_media_enumeration_failure_never_controls_wrong_app():
    from friday.windows.real_backends import PycawAudioBackend

    other = _FakeSession("otherapp.exe")

    class Manager:
        get_sessions = boom

        def get_current_session(self):
            return other

    backend = PycawAudioBackend(media_manager=Manager())
    assert backend._session("spotify") is None
    assert "RuntimeError" in backend.last_media_error


def test_media_skip_without_before_identity_refused():
    from friday.windows.real_backends import PycawAudioBackend
    from friday.windows.uia import SurfaceUnavailable

    session = _FakeSession("spotify.exe")
    session.try_get_media_properties_async = boom

    class Manager:
        def get_sessions(self):
            return [session]

        def get_current_session(self):
            return session

    backend = PycawAudioBackend(media_manager=Manager())
    with pytest.raises(SurfaceUnavailable, match="refusing next"):
        backend.media_control("next", prefer_app="spotify")
    assert session.skipped is False


def test_bitblt_unmeasured_luma_refuses(tmp_path):
    from friday.windows.real_backends import bitblt_capture
    from friday.windows.uia import SurfaceUnavailable

    class Gui:
        def GetDesktopWindow(self):
            return 1

        def GetWindowRect(self, _hwnd):
            return (0, 0, 10, 10)

        def GetWindowDC(self, _hwnd):
            return 2

        def ReleaseDC(self, *_a):
            pass

        def DeleteObject(self, _h):
            pass

    class Dc:
        def CreateCompatibleDC(self):
            return self

        def SelectObject(self, _b):
            pass

        def BitBlt(self, *_a):
            return True

        def DeleteDC(self):
            pass

    class Bitmap:
        def CreateCompatibleBitmap(self, *_a):
            pass

        def SaveBitmapFile(self, _dc, path):
            with open(path, "wb") as fh:
                fh.write(b"not a png")

        def GetHandle(self):
            return 3

    class Ui:
        def CreateDCFromHandle(self, _dc):
            return Dc()

        def CreateBitmap(self):
            return Bitmap()

    with pytest.raises(SurfaceUnavailable, match="unmeasured"):
        bitblt_capture(gui=Gui(), ui=Ui(),
                       out_path=str(tmp_path / "x.png"))


# ---------------------------------------------------------- overlay
def test_overlay_destroy_failure_keeps_hwnd():
    from friday.overlay.win32_overlay import _LayeredWindow

    class User32:
        DestroyWindow = staticmethod(boom)

    window = _LayeredWindow(User32(), object(), object(), "Cls")
    window.hwnd = 42
    window.visible = True
    assert window.destroy() is False
    assert window.hwnd == 42
    assert "RuntimeError" in window.last_destroy_error


def test_overlay_affinity_failure_named():
    from friday.overlay.win32_overlay import _LayeredWindow

    class User32:
        SetWindowDisplayAffinity = staticmethod(boom)

    window = _LayeredWindow(User32(), object(), object(), "Cls")
    window.hwnd = 42
    assert window.apply_capture_affinity() is False
    assert window.affinity_applied is False
    assert "RuntimeError" in window.last_affinity_error


def test_overlay_stop_alive_thread_not_invented_stopped():
    from types import SimpleNamespace

    from friday.overlay.win32_overlay import Win32OverlayService

    cursor = SimpleNamespace(settings=SimpleNamespace())
    service = Win32OverlayService(cursor)

    class AliveThread:
        def join(self, timeout=None):
            pass

        def is_alive(self):
            return True

    service._thread = AliveThread()
    service.running = True
    assert service.stop() is False
    assert service._thread is not None
    assert "still alive" in service.last_stop_error


def test_overlay_pump_failure_named():
    from types import SimpleNamespace

    from friday.overlay.win32_overlay import Win32OverlayService

    service = Win32OverlayService(
        SimpleNamespace(settings=SimpleNamespace()))

    class User32:
        PeekMessageW = staticmethod(boom)

    assert service._pump_messages(User32()) == 0
    assert "RuntimeError" in service.last_pump_error


def test_overlay_monitor_enumeration_errors_collected():
    from friday.overlay.win32_overlay import enumerate_monitors

    class User32:
        EnumDisplayMonitors = staticmethod(boom)
        SetThreadDpiAwarenessContext = staticmethod(
            lambda *_a: None)

    errors = []
    monitors = enumerate_monitors(
        User32(), shcore=object(), errors=errors)
    assert monitors == []
    assert errors  # typed, not a proven-empty desktop


# ---------------------------------------------------------- terminal
def _runner(tmp_path, **kwargs):
    from friday.terminal.runner import TerminalRunner
    return TerminalRunner(tmp_path, **kwargs)


def test_terminal_search_unresolvable_target_not_safe_read(
        tmp_path, monkeypatch):
    from pathlib import Path

    runner = _runner(tmp_path)
    real_resolve = Path.resolve

    def bad_resolve(self, *args, **kwargs):
        if "target.txt" in str(self):
            raise RuntimeError()
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", bad_resolve)
    cls = runner.classify(["grep", "needle", "target.txt"])
    assert cls.level != "safe_read"
    assert "RuntimeError" in runner.last_confine_error
    cls = runner.classify(["findstr", "needle", "target.txt"])
    assert cls.level != "safe_read"


def test_terminal_kill_check_failure_refuses(tmp_path):
    runner = _runner(tmp_path, kill_check=boom)
    result = runner.run(["echo", "hi"])
    assert result.ok is False
    assert "kill" in result.detail
    assert "RuntimeError" in result.detail


def test_terminal_classify_failure_refused_typed(tmp_path,
                                                  monkeypatch):
    runner = _runner(tmp_path)
    monkeypatch.setattr(runner, "classify", boom)
    result = runner.run(["echo", "hi"])
    assert result.ok is False
    assert result.classification == "refused"
    assert "RuntimeError" in result.detail


def test_terminal_audit_failure_named_on_result(tmp_path):
    runner = _runner(tmp_path, audit=boom)
    result = runner.run(["echo", "hi"])
    assert "audit failed" in result.detail
    assert "RuntimeError" in runner.last_audit_error


def test_terminal_reader_failure_not_ok(tmp_path):
    import io

    class Proc:
        pid = 999999
        returncode = 0
        stdin = None

        def __init__(self):
            self.stdout = io.StringIO("hello\n")
            self.stderr = io.StringIO("")

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    class BadStream:
        def read(self, _n):
            raise RuntimeError()

    proc = Proc()
    proc.stdout = BadStream()
    runner = _runner(
        tmp_path, popen_factory=lambda *a, **k: proc)
    result = runner.run(["git", "--version"])
    assert result.ok is False
    assert "reader failed" in result.detail
    assert "RuntimeError" in result.detail


def test_terminal_system_info_psutil_failure_named(
        tmp_path, monkeypatch):
    import sys
    import types

    fake = types.ModuleType("psutil")
    fake.virtual_memory = boom
    monkeypatch.setitem(sys.modules, "psutil", fake)
    runner = _runner(tmp_path)
    info = runner.system_info()
    assert info["ram_total_gb"] is None
    assert any("RuntimeError" in e for e in info["errors"])


def test_terminal_processes_failure_not_empty_clean(
        tmp_path, monkeypatch):
    import sys
    import types

    fake = types.ModuleType("psutil")
    fake.process_iter = boom
    monkeypatch.setitem(sys.modules, "psutil", fake)
    runner = _runner(tmp_path)
    assert runner.processes() == []
    assert "RuntimeError" in runner.last_processes_error


def test_terminal_builtin_listing_truncation_named(tmp_path):
    for i in range(5005):
        (tmp_path / f"f{i:05d}.txt").write_text("x", encoding="utf-8")
    runner = _runner(tmp_path)
    result = runner._run_builtin(
        ["ls"], runner.classify(["ls"]), tmp_path, 0.0)
    assert result.truncated is True
    assert "truncated at 5000" in result.stdout


# ---------------------------------------------------------- wiring
def test_composite_observe_fallback_named_and_cancel_reraised():
    from friday.wiring import CompositeSurface

    class Hand:
        def __init__(self, fail=False):
            self.fail = fail

        def observe(self):
            if self.fail:
                raise RuntimeError()
            return "obs"

    surface = CompositeSurface(browser=Hand(fail=True),
                               desktop=Hand())
    assert surface.observe() == "obs"
    assert "RuntimeError" in surface.last_observe_error

    class Cancelled(Exception):
        cancelled = True

    class CancelHand:
        def observe(self):
            raise Cancelled()

    surface2 = CompositeSurface(browser=CancelHand(),
                                desktop=Hand())
    with pytest.raises(Cancelled):
        surface2.observe()


def test_composite_cancel_setter_reaches_both_hands():
    from friday.wiring import CompositeSurface

    installed = []

    class BadHand:
        set_cancel_check = staticmethod(boom)

    class GoodHand:
        def set_cancel_check(self, check):
            installed.append(check)

    surface = CompositeSurface(browser=GoodHand(),
                               desktop=BadHand())
    with pytest.raises(RuntimeError, match="RuntimeError"):
        surface.set_cancel_check(lambda: False)
    assert installed  # second hand still got the predicate


def test_composite_missing_desktop_is_unknown_not_clean():
    from friday.wiring import CompositeSurface

    surface = CompositeSurface(browser=object(), desktop=None)
    result = surface.recover_dialogs()
    assert result["ok"] is False
    with pytest.raises(RuntimeError):
        surface.cleanup_jarvis_test_tabs()
    awareness = surface.desktop_awareness_startup()
    assert awareness["status"] == "no_desktop_surface"
    with pytest.raises(RuntimeError):
        surface.attach_vision_provider(object())


def test_composite_apply_settings_partial_named():
    from friday.wiring import CompositeSurface

    class BadHand:
        apply_settings = staticmethod(boom)

    class GoodHand:
        def apply_settings(self, _settings):
            return {"ok": True}

    surface = CompositeSurface(browser=GoodHand(),
                               desktop=BadHand())
    applied = surface.apply_settings({})
    assert applied["browser"] == {"ok": True}
    assert "RuntimeError" in applied["desktop"]["error"]


def test_make_surface_discovery_failure_named_desktop_tried(
        monkeypatch):
    import friday.actions.chrome_profiles as profiles
    from types import SimpleNamespace
    from friday.wiring import make_surface

    # Deterministic discovery: a selected primary profile with
    # no auto-connect endpoint (the old `errors or attached`
    # passed on any machine state, including all-green).
    selection = SimpleNamespace(
        user_data_dir="/nonexistent-profile",
        label="Primary profile", is_dedicated_fallback=False,
        to_dict=lambda: {"mode": "primary",
                         "label": "Primary profile",
                         "is_dedicated_fallback": False,
                         "never_chromium": True})
    monkeypatch.setattr(
        profiles, "selection_from_settings",
        lambda _settings: selection)
    monkeypatch.setattr(
        profiles, "devtools_active_port", lambda _dir: None)
    desktop = object()
    result = make_surface(
        {}, platform="win32", environ={},
        browser_factory=lambda _ep: object(),
        desktop_factory=lambda: desktop)
    assert result.status["browser"] == "unavailable"
    assert result.status["desktop"] == "attached"
    assert any("no auto-connect endpoint" in e
               for e in result.status["errors"])
    assert result.surface is not None
    assert result.surface.desktop is desktop


def test_detect_local_models_registration_failure_not_available():
    from types import SimpleNamespace

    from friday.wiring import detect_local_models

    class Registry:
        def base_url(self, _pid):
            return "http://127.0.0.1:9/v1"

        replace_models = boom

    class Vault:
        def __init__(self):
            self.present = {}

        def set_local_present(self, pid, present):
            self.present[pid] = present

    service = SimpleNamespace(
        registry=Registry(), vault=Vault(),
        apply_local_model_preference=None)
    body = json.dumps({"data": [{"id": "model-a"}]})
    result = detect_local_models(
        service, opener=lambda _url, _t: (200, body))
    assert result["available"] is False
    assert result["detected"] == {}
    assert any("RuntimeError" in e
               for e in result["errors"].values())


def test_detect_local_models_persistence_failure_named():
    from types import SimpleNamespace

    from friday.wiring import detect_local_models

    class Registry:
        def base_url(self, _pid):
            return "http://127.0.0.1:9/v1"

        def replace_models(self, _pid, _specs):
            pass

    class Vault:
        set_local_present = staticmethod(boom)

    service = SimpleNamespace(
        registry=Registry(), vault=Vault(),
        apply_local_model_preference=None)
    body = json.dumps({"data": [{"id": "model-a"}]})
    result = detect_local_models(
        service, opener=lambda _url, _t: (200, body))
    assert any("set_local_present" in k
               for k in result["errors"])


def test_embedder_failure_named_not_silent_hashing():
    from types import SimpleNamespace

    from friday.wiring import make_memory_embedder

    class Registry:
        base_url = staticmethod(boom)

    service = SimpleNamespace(registry=Registry())
    errors = {}
    result = make_memory_embedder(
        service,
        {"detected": {"local-ollama": ["embed-model"]}},
        errors=errors)
    assert result is None
    assert "RuntimeError" in errors["local-ollama"]


def test_sensitivity_scanner_failure_upgrades(monkeypatch):
    import friday.secrets_text as secrets_text
    from friday.wiring import upgrade_sensitivity

    monkeypatch.setattr(
        secrets_text, "contains_secret", boom)
    result = upgrade_sensitivity(
        "public", [{"role": "user", "content": "hello"}])
    assert result == "personal"


def test_lifecycle_poller_due_failure_is_error_result():
    from types import SimpleNamespace

    from friday.wiring import LifecyclePoller

    service = SimpleNamespace(providers_view=boom)
    poller = LifecyclePoller(service)
    result = poller.poll_once()
    assert result["status"] == "error"
    assert "RuntimeError" in result["result"]["detail"]


# ---------------------------------------------------------- vision
def _png_bytes(width=320, height=180):
    import io

    from PIL import Image
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), (200, 30, 30))
    for x in range(0, width, 16):
        for y in range(0, height, 16):
            if (x // 16 + y // 16) % 2:
                img.paste((20, 20, 220), (x, y, x + 16, y + 16))
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_vision_sensitive_scanner_failure_treats_row_sensitive(
        monkeypatch):
    import friday.secrets_text as secrets_text
    from friday.human.vision_loop import ocr_row_is_sensitive

    monkeypatch.setattr(
        secrets_text, "contains_secret", boom)
    assert ocr_row_is_sensitive("ordinary looking row") is True


def test_vision_unknown_foreground_occlusion_not_conclusive():
    from friday.human.vision_loop import (
        Expectation, VisionClosedLoop)

    loop = VisionClosedLoop()
    state, reasons = loop.assess(
        Expectation(action="click", label=""),
        [], foreground=None, occluded=None)
    assert state == "ambiguous"
    codes = {r.code.value for r in reasons}
    assert "foreground_unknown" in codes
    assert "occlusion_unknown" in codes


def test_vision_ocr_failure_masks_or_withholds_raw_crop():
    from friday.human.vision_loop import (
        Candidate, Expectation, VisionClosedLoop)

    seen = {}

    def vision(prompt, path):
        seen["called"] = True
        return json.dumps({
            "match": True, "observed_label": "Send",
            "observed_kind": "button", "modal_present": False,
            "occluded": False, "confidence": 0.9, "note": ""})

    loop = VisionClosedLoop(
        capture=lambda region: _png_bytes(),
        ocr=boom, vision=vision)
    decision = loop.verify_before(
        Expectation(
            action="click", label="Send", kind="button",
            window_rect=(0, 0, 320, 180),
            target_bounds=(100, 60, 80, 40),
            neighbours_safe=True),
        [Candidate(label="Send", kind="button"),
         Candidate(label="Send", kind="button")],
        foreground=True, occluded=False)
    # OCR died: the crop sent to vision is neighbours-masked
    # (exact lane, not masked-or-withheld-or-never-called).
    assert seen.get("called") is True
    assert decision.neighbours_masked is True
    assert decision.withheld is False
    assert decision.verdict == "proceed"
    assert "RuntimeError" in loop.last_ocr_error


def test_vision_capture_failure_named():
    from friday.human.vision_loop import (
        Candidate, Expectation, VisionClosedLoop)

    loop = VisionClosedLoop(capture=boom)
    decision = loop.verify_before(
        Expectation(
            action="click", label="Send",
            window_rect=(0, 0, 320, 180),
            target_bounds=(100, 60, 80, 40)),
        [Candidate(label="Send"), Candidate(label="Send")],
        foreground=True, occluded=False)
    assert decision.verdict == "refuse"
    assert "RuntimeError" in decision.reason
    assert "RuntimeError" in loop.last_capture_error


def test_frame_cleanup_failure_keeps_path(tmp_path, monkeypatch):
    from friday.human import vision_loop
    from friday.human.vision_loop import FrameCapture

    path = tmp_path / "frame.png"
    path.write_bytes(b"x")
    frame = FrameCapture(path=str(path), _owned=True)
    def os_boom(*_a, **_k):
        raise OSError()
    from types import SimpleNamespace
    monkeypatch.setattr(
        vision_loop, "os", SimpleNamespace(unlink=os_boom))
    assert frame.cleanup() is False
    assert frame.path == str(path)
    assert "OSError" in frame.cleanup_error


def test_vision_corrupt_frame_refused_not_dimension_unknown():
    from friday.human.vision_loop import VisionClosedLoop

    loop = VisionClosedLoop(
        capture=lambda region: b"not an image")
    frame = loop._grab((0, 0, 320, 180))
    assert frame is None
    assert "unreadable" in loop.last_capture_error


# ---------------------------------------------------------- app launch
def test_resolve_app_lane_failures_named_in_not_found():
    from friday.windows.app_launch import (
        AppNotFound, resolve_app)

    with pytest.raises(AppNotFound, match="discovery partial"):
        resolve_app(
            "some unknown app", environ={},
            exists=boom, which=boom, registry_lookup=boom,
            start_menu_roots=[], scan=False)


def test_resolve_app_protocol_fallback_notes_partial_discovery():
    from friday.windows.app_launch import resolve_app

    spec = resolve_app(
        "calculator", environ={}, exists=lambda _p: False,
        which=boom, registry_lookup=lambda _n: None,
        start_menu_roots=[], scan=False)
    assert spec.kind == "protocol"
    assert "discovery partial" in spec.source


def test_list_windows_off_windows_named():
    from friday.windows.app_launch import list_windows_ctypes

    errors = []
    windows = list_windows_ctypes(errors=errors)
    if os.name != "nt":
        assert windows == []
        assert errors and "unavailable" in errors[0]
    else:
        # On Windows the real desktop enumerates; identity
        # shapes only, never host window titles/counts.
        assert isinstance(windows, list)
        assert all(hasattr(w, "hwnd") for w in windows)
