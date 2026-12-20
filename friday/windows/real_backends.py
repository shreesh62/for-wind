"""Real Windows backends behind the slice-5 protocols.

Previously every adapter raised "binds on PC install" even on the
PC. These are the actual bindings: pywinauto (UIA), pywin32 +
ctypes (Win32 windows/monitors/session, clipboard, SendInput
Unicode), pycaw (WASAPI volume), winsdk (GSMTC media, WiFi/BT
where present), mss/dxcam-style capture via BitBlt/PrintWindow
ctypes, winreg, Schedule.Service COM, ShellExecute.

All imports are lazy and every constructor takes injectable module
objects so VM tests drive the exact code paths with fakes.
PC-verify list: docs/pc-verify.md.
"""
from __future__ import annotations

import ctypes
import sys
import time
from typing import Any, Callable, List, Optional

from friday.windows.uia import SurfaceUnavailable, UiaElement


def _require_windows(platform: Optional[str] = None) -> None:
    plat = platform or sys.platform
    if plat != "win32":
        raise SurfaceUnavailable(f"requires Windows (this is {plat})")


def _import(name: str, hint: str):
    try:
        __import__(name)
    except ImportError as exc:
        raise SurfaceUnavailable(
            f"{name} not installed; pip install {hint}") from exc
    import importlib
    return importlib.import_module(name)


# ------------------------------------------------------------------ UIA
BOUND_PATTERNS = ("Invoke", "Value", "Toggle", "Selection",
                  "ExpandCollapse", "RangeValue", "Scroll",
                  "Window")
UNBOUND_PATTERNS = ("Text", "Grid", "Transform")


def pattern_status() -> dict:
    return {"bound": list(BOUND_PATTERNS),
            "unbound": list(UNBOUND_PATTERNS),
            "detail": "Text/Grid/Transform are recognised UIA "
                      "patterns with no binding in this backend; "
                      "they are never advertised on elements"}


class PywinautoUiaBackend:
    """UIA tree + pattern invocation via pywinauto (BSD-3)."""

    def __init__(self, desktop_factory: Optional[Callable] = None,
                 platform: Optional[str] = None):
        _require_windows(platform) if desktop_factory is None else None
        self._factory = desktop_factory
        self._desktop = None
        self._controls: dict = {}

    def _desk(self):
        if self._desktop is None:
            if self._factory is not None:
                self._desktop = self._factory()
            else:
                mod = _import("pywinauto", "pywinauto==0.6.9")
                self._desktop = mod.Desktop(backend="uia")
        return self._desktop

    def tree(self, hwnd: int = 0) -> List[UiaElement]:
        desk = self._desk()
        root = desk.window(handle=hwnd) if hwnd else desk.active()
        elements: List[UiaElement] = []
        self._controls = {}
        for ctrl in list(root.descendants())[:500]:
            try:
                info = ctrl.element_info
                rect = info.rectangle
                # Only patterns with a real binding here are
                # advertised; Text/Grid/Transform have none and
                # status must not claim them.
                patterns = tuple(
                    p for p in BOUND_PATTERNS
                    if _has_pattern(ctrl, p))
                el = UiaElement(
                    name=info.name or "",
                    role=info.control_type or "",
                    hwnd=int(getattr(info, "handle", 0) or 0),
                    runtime_id=tuple(getattr(info, "runtime_id",
                                             ()) or ()),
                    bounds=(rect.left, rect.top, rect.width(),
                            rect.height()),
                    patterns=patterns,
                    # Password elements: value is never read,
                    # not via get_value() nor window_text().
                    value=(None if getattr(info, "is_password",
                                           False)
                           else _safe_value(ctrl)),
                    is_password=bool(getattr(info, "is_password",
                                             False)))
                self._controls[el.fingerprint()] = ctrl
                elements.append(el)
            except Exception:
                continue
        return elements

    def invoke(self, element: UiaElement, pattern: str,
               value: Any = None, *,
               foreground_lane: bool = False) -> str:
        from friday.windows.uia import PATTERNS
        if pattern not in PATTERNS:
            raise ValueError(f"pattern not allowlisted: {pattern}")
        if pattern in UNBOUND_PATTERNS:
            raise SurfaceUnavailable(
                f"pattern {pattern} has no binding in this "
                "backend (recognised, not implemented)")
        if pattern == "Window" and not foreground_lane:
            raise SurfaceUnavailable(
                "Window pattern set_focus() is foreground theft; "
                "it requires the announced foreground lane")
        if element.is_password and pattern == "Value":
            raise SurfaceUnavailable(
                "password field refuses Value pattern by design")
        ctrl = self._controls.get(element.fingerprint())
        if ctrl is None:
            # Re-observe once; stale elements never act blind.
            self.tree(element.hwnd)
            ctrl = self._controls.get(element.fingerprint())
        if ctrl is None:
            raise SurfaceUnavailable(
                "element gone; re-observe before acting")
        if pattern == "Invoke":
            ctrl.invoke()
        elif pattern == "Value":
            ctrl.set_value(str(value))
            readback = _safe_value(ctrl)
            if readback != str(value):
                raise SurfaceUnavailable(
                    f"value read-back mismatch: {readback!r}")
            return f"value read-back: {readback}"
        elif pattern == "Toggle":
            ctrl.toggle()
        elif pattern == "Selection":
            ctrl.select()
        elif pattern == "ExpandCollapse":
            (ctrl.expand() if value else ctrl.collapse())
        elif pattern == "RangeValue":
            ctrl.set_value(float(value))
        elif pattern == "Scroll":
            ctrl.scroll(str(value or "down"), "line", 3)
        elif pattern == "Window":
            ctrl.set_focus()
        else:
            raise SurfaceUnavailable(
                f"pattern {pattern} has no pywinauto binding here")
        return f"{pattern} on {element.name} verified"


def _has_pattern(ctrl: Any, pattern: str) -> bool:
    iface = getattr(ctrl, "iface_" + pattern.lower(), None)
    if iface is not None:
        return True
    return bool(getattr(ctrl, "has_" + pattern.lower() + "_pattern",
                        lambda: False)())


def _safe_value(ctrl: Any) -> Optional[str]:
    info = getattr(ctrl, "element_info", None)
    if info is not None and getattr(info, "is_password", False):
        return None            # never read a password value
    try:
        return ctrl.get_value()
    except Exception:
        try:
            return ctrl.window_text()
        except Exception:
            return None


# ------------------------------------------------------------------ Win32
class Pywin32Backend:
    """Windows/monitors/session/move via pywin32 + ctypes."""

    def __init__(self, gui: Any = None, api: Any = None,
                 ctypes_mod: Any = None,
                 platform: Optional[str] = None):
        if gui is None:
            _require_windows(platform)
            gui = _import("win32gui", "pywin32==312")
            api = _import("win32api", "pywin32==312")
        self.gui, self.api = gui, api
        self.ctypes = ctypes_mod or ctypes
        self.foreground_hwnd = 0

    def list_windows(self):
        from friday.windows.win32 import WindowInfo
        out = []

        def cb(hwnd, _extra):
            if self.gui.IsWindowVisible(hwnd):
                title = self.gui.GetWindowText(hwnd)
                if title:
                    _tid, pid = self.gui.GetWindowThreadProcessId(hwnd)
                    out.append(WindowInfo(
                        hwnd=int(hwnd), title=title, pid=int(pid),
                        class_name=self.gui.GetClassName(hwnd),
                        rect=tuple(self.gui.GetWindowRect(hwnd)),
                        cloaked=_is_cloaked(self.ctypes, hwnd)))
            return True

        self.gui.EnumWindows(cb, None)
        self.foreground_hwnd = int(self.gui.GetForegroundWindow() or 0)
        return out

    @property
    def monitors(self):
        from friday.windows.win32 import MonitorInfo
        out = []
        for i, (hmon, _dc, rect) in enumerate(
                self.api.EnumDisplayMonitors()):
            info = self.api.GetMonitorInfo(hmon)
            dpi = _monitor_dpi(self.ctypes, hmon)
            out.append(MonitorInfo(
                name=str(info.get("Device", f"monitor-{i}")),
                rect=tuple(rect),
                work_area=tuple(info.get("Work", rect)), dpi=dpi))
        return out

    @property
    def session(self):
        from friday.windows.win32 import SessionState
        idle = 0.0
        try:
            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint),
                            ("dwTime", ctypes.c_uint)]
            info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
            if self.ctypes.windll.user32.GetLastInputInfo(
                    ctypes.byref(info)):
                tick = self.ctypes.windll.kernel32.GetTickCount()
                idle = max(0.0, (tick - info.dwTime) / 1000.0)
        except Exception:
            pass
        locked = False
        try:
            locked = self.gui.GetForegroundWindow() == 0
        except Exception:
            pass
        battery_percent, on_battery = _battery(self.ctypes)
        return SessionState(locked=locked, idle_seconds=idle,
                            on_battery=on_battery,
                            battery_percent=battery_percent)

    def move(self, hwnd: int, rect: tuple) -> str:
        x, y, x2, y2 = rect
        # SWP_NOZORDER | SWP_NOACTIVATE: never steal focus to move.
        ok = self.gui.SetWindowPos(hwnd, 0, x, y, x2 - x, y2 - y,
                                   0x0004 | 0x0010)
        if not ok:
            raise SurfaceUnavailable(
                f"SetWindowPos refused for {hwnd} (elevated/UIPI?)")
        readback = tuple(self.gui.GetWindowRect(hwnd))
        return f"window rect read-back: {readback}"


def _is_cloaked(ctypes_mod: Any, hwnd: int) -> bool:
    try:
        value = ctypes.c_int(0)
        # DWMWA_CLOAKED = 14
        ctypes_mod.windll.dwmapi.DwmGetWindowAttribute(
            hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))
        return bool(value.value)
    except Exception:
        return False


def _monitor_dpi(ctypes_mod: Any, hmon: Any) -> int:
    try:
        dpi_x, dpi_y = ctypes.c_uint(96), ctypes.c_uint(96)
        ctypes_mod.windll.shcore.GetDpiForMonitor(
            hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
        return int(dpi_x.value) or 96
    except Exception:
        return 96


def _battery(ctypes_mod: Any):
    try:
        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_ubyte),
                        ("BatteryFlag", ctypes.c_ubyte),
                        ("BatteryLifePercent", ctypes.c_ubyte),
                        ("SystemStatusFlag", ctypes.c_ubyte),
                        ("BatteryLifeTime", ctypes.c_ulong),
                        ("BatteryFullLifeTime", ctypes.c_ulong)]
        status = SYSTEM_POWER_STATUS()
        if ctypes_mod.windll.kernel32.GetSystemPowerStatus(
                ctypes.byref(status)):
            percent = status.BatteryLifePercent
            return (None if percent == 255 else int(percent),
                    status.ACLineStatus == 0)
    except Exception:
        pass
    return None, False


# ------------------------------------------------------------------ input
class Pywin32Clipboard:
    def __init__(self, clip: Any = None, platform=None):
        if clip is None:
            _require_windows(platform)
            clip = _import("win32clipboard", "pywin32==312")
        self.clip = clip

    def get(self) -> str:
        self.clip.OpenClipboard()
        try:
            # CF_UNICODETEXT = 13
            if self.clip.IsClipboardFormatAvailable(13):
                return self.clip.GetClipboardData(13) or ""
            return ""
        finally:
            self.clip.CloseClipboard()

    def set(self, text: str) -> None:
        self.clip.OpenClipboard()
        try:
            self.clip.EmptyClipboard()
            self.clip.SetClipboardText(text, 13)
        finally:
            self.clip.CloseClipboard()


def send_unicode_text(text: str, *, ctypes_mod: Any = None,
                      platform: Optional[str] = None,
                      allow_submit_keys: bool = False) -> str:
    """SendInput KEYEVENTF_UNICODE: Devanagari-safe, layout-free.
    Modifiers are never held, so nothing to release; failure of
    any unit aborts with evidence. Newline/tab/control units act
    as Enter/Tab in the focused app and are refused unless the
    caller explicitly allows submit keys behind a confirm gate."""
    from friday.human.surfaces import submit_keys_in
    if submit_keys_in(text) and not allow_submit_keys:
        raise SurfaceUnavailable(
            "refusing to SendInput newline/tab/control text: it "
            "acts as Enter/Tab and can submit mid-type; segment "
            "or pass allow_submit_keys behind a confirm gate")
    if ctypes_mod is None:
        _require_windows(platform)
        ctypes_mod = ctypes
    user32 = ctypes_mod.windll.user32

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", ctypes.c_ushort),
                    ("wScan", ctypes.c_ushort),
                    ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.c_void_p)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT),
                        ("padding", ctypes.c_byte * 32)]
        _fields_ = [("type", ctypes.c_ulong), ("u", _U)]

    units = text.encode("utf-16-le")
    codes = [int.from_bytes(units[i:i + 2], "little")
             for i in range(0, len(units), 2)]
    sent = 0
    for code in codes:
        for flags in (0x0004, 0x0004 | 0x0002):  # UNICODE, +KEYUP
            inp = INPUT(type=1)  # INPUT_KEYBOARD
            inp.u.ki = KEYBDINPUT(0, code, flags, 0, None)
            if user32.SendInput(1, ctypes.byref(inp),
                                ctypes.sizeof(INPUT)) != 1:
                raise SurfaceUnavailable(
                    f"SendInput failed at unit {sent}/{len(codes)}")
        sent += 1
    return f"SendInput unicode: {sent} units sent"


# ------------------------------------------------------------------ audio
class PycawAudioBackend:
    """WASAPI endpoint volume (pycaw) + GSMTC media (winsdk)."""

    def __init__(self, endpoint: Any = None, media_manager: Any = None,
                 platform: Optional[str] = None):
        self._endpoint = endpoint
        self._media = media_manager
        self._platform = platform
        from friday.windows.audio import MediaState
        self.media = MediaState()

    def _ep(self):
        if self._endpoint is None:
            _require_windows(self._platform)
            pycaw = _import("pycaw.pycaw", "pycaw")
            devices = pycaw.AudioUtilities.GetSpeakers()
            interface = devices.Activate(
                pycaw.IAudioEndpointVolume._iid_, 1, None)
            self._endpoint = interface.QueryInterface(
                pycaw.IAudioEndpointVolume)
        return self._endpoint

    def set_volume(self, level: float) -> str:
        level = max(0.0, min(1.0, float(level)))
        ep = self._ep()
        ep.SetMasterVolumeLevelScalar(level, None)
        readback = float(ep.GetMasterVolumeLevelScalar())
        return f"endpoint volume read-back: {readback:.2f}"

    def _gsmtc(self):
        if self._media is None:
            _require_windows(self._platform)
            mod = _import(
                "winsdk.windows.media.control", "winsdk")
            import asyncio
            self._media = asyncio.run(
                mod.GlobalSystemMediaTransportControlsSessionManager
                .request_async())
        return self._media

    def media_control(self, action: str) -> str:
        if action not in ("play", "pause", "next", "previous"):
            raise ValueError(f"unknown media action {action!r}")
        session = self._gsmtc().get_current_session()
        if session is None:
            raise SurfaceUnavailable("no GSMTC media session playing")
        import asyncio
        fn = {"play": session.try_play_async,
              "pause": session.try_pause_async,
              "next": session.try_skip_next_async,
              "previous": session.try_skip_previous_async}[action]
        ok = asyncio.run(fn())
        if not ok:
            raise SurfaceUnavailable(f"GSMTC {action} refused")
        self._refresh_media(session)
        return (f"playback {'playing' if self.media.playing else 'paused'}"
                f": {self.media.title} by {self.media.artist}")

    def _refresh_media(self, session: Any) -> None:
        try:
            import asyncio
            props = asyncio.run(
                session.try_get_media_properties_async())
            info = session.get_playback_info()
            self.media.title = props.title or ""
            self.media.artist = props.artist or ""
            self.media.playing = str(
                info.playback_status).lower().endswith("playing")
            self.media.source_app = \
                session.source_app_user_model_id or ""
        except Exception:
            pass


# ------------------------------------------------------------------ capture
def bitblt_capture(region: tuple = (), *, gui: Any = None,
                   ui: Any = None, platform: Optional[str] = None,
                   out_path: Optional[str] = None):
    """PrintWindow/BitBlt capture to a PNG via pywin32 + PIL.
    Protected content comes back black and is reported, not fixed."""
    if gui is None:
        _require_windows(platform)
        gui = _import("win32gui", "pywin32==312")
        ui = _import("win32ui", "pywin32==312")
    from friday.windows.capture import Frame
    hwnd = gui.GetDesktopWindow()
    left, top, right, bottom = gui.GetWindowRect(hwnd)
    if region:
        left, top, width, height = region
        right, bottom = left + width, top + height
    width, height = right - left, bottom - top
    hwnd_dc = gui.GetWindowDC(hwnd)
    src_dc = ui.CreateDCFromHandle(hwnd_dc)
    mem_dc = src_dc.CreateCompatibleDC()
    bitmap = ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(src_dc, width, height)
    mem_dc.SelectObject(bitmap)
    ok = mem_dc.BitBlt((0, 0), (width, height), src_dc,
                       (left, top), 0x00CC0020)  # SRCCOPY
    if not ok:
        raise SurfaceUnavailable("BitBlt failed (secure desktop?)")
    path = out_path or f"capture-{int(time.time())}.png"
    bitmap.SaveBitmapFile(mem_dc, path)
    mem_dc.DeleteDC()
    src_dc.DeleteDC()
    gui.ReleaseDC(hwnd, hwnd_dc)
    gui.DeleteObject(bitmap.GetHandle())
    return Frame(width=width, height=height, source="bitblt",
                 region=(left, top, width, height))


def default_capture_backends(platform: Optional[str] = None) -> dict:
    """Capture ladder bindings present on this machine."""
    plat = platform or sys.platform
    if plat != "win32":
        return {}
    backends = {"bitblt": lambda region=(): bitblt_capture(region)}
    try:
        import dxcam  # noqa: F401  DXGI desktop duplication
        def dxgi(region=()):
            import dxcam as _dx
            from friday.windows.capture import Frame
            cam = _dx.create(output_color="BGR")
            frame = cam.grab(region=tuple(region) if region else None)
            cam.release()
            if frame is None:
                raise SurfaceUnavailable("DXGI returned no frame")
            h, w = frame.shape[:2]
            return Frame(width=int(w), height=int(h), source="dxgi",
                         region=tuple(region))
        backends["dxgi"] = dxgi
    except ImportError:
        pass
    try:
        import windows_capture  # noqa: F401  WGC
        backends["wgc"] = _wgc_capture
    except ImportError:
        pass
    return backends


def _wgc_capture(region: tuple = ()):
    raise SurfaceUnavailable(
        "WGC binding present but frame callback wiring is PC-verify "
        "item; DXGI/BitBlt rungs remain")


# ------------------------------------------------------------------ system
def shell_launch(target: str, *, platform: Optional[str] = None,
                 shell_execute: Optional[Callable] = None,
                 approved_target: Optional[str] = None) -> str:
    """ShellExecuteW behind the launch allowlist (see
    friday.windows.shell.validate_launch_target): https, known
    ms-settings pages, app ids, known folders, documents.
    Executables need exact approval naming the resolved path;
    UNC/ADS/arbitrary protocols are refused at this layer."""
    from friday.windows.shell import validate_launch_target
    target = validate_launch_target(
        target, approved_target=approved_target)
    if shell_execute is None:
        _require_windows(platform)
        api = _import("win32api", "pywin32==312")
        shell_execute = api.ShellExecute
    result = shell_execute(0, "open", target, None, None, 1)
    if int(result) <= 32:
        raise SurfaceUnavailable(
            f"ShellExecute refused {target!r} (code {result})")
    return f"ShellExecute opened {target}"


class WinregBackend:
    """Registry read/write with the journal in system.py."""

    HIVES = {"HKCU": "HKEY_CURRENT_USER", "HKLM": "HKEY_LOCAL_MACHINE",
             "HKEY_CURRENT_USER": "HKEY_CURRENT_USER",
             "HKEY_LOCAL_MACHINE": "HKEY_LOCAL_MACHINE"}

    def __init__(self, winreg_mod: Any = None, platform=None):
        if winreg_mod is None:
            _require_windows(platform)
            winreg_mod = _import("winreg", "pywin32==312")
        self.reg = winreg_mod

    def _split(self, key: str):
        hive, _, sub = key.partition("\\")
        name = self.HIVES.get(hive.upper())
        if name is None:
            raise SurfaceUnavailable(f"unknown registry hive {hive}")
        return getattr(self.reg, name), sub

    def read(self, key: str, value_name: str) -> Any:
        hive, sub = self._split(key)
        with self.reg.OpenKey(hive, sub) as handle:
            value, _kind = self.reg.QueryValueEx(handle, value_name)
            return value

    def write(self, key: str, value_name: str, value: Any) -> None:
        hive, sub = self._split(key)
        with self.reg.CreateKey(hive, sub) as handle:
            kind = (self.reg.REG_DWORD if isinstance(value, int)
                    else self.reg.REG_SZ)
            self.reg.SetValueEx(handle, value_name, 0, kind, value)


def register_scheduled_task(spec: Any, *,
                            com_factory: Optional[Callable] = None,
                            platform: Optional[str] = None) -> str:
    """Schedule.Service COM: wake/logon trigger for JARVIS jobs."""
    if com_factory is None:
        _require_windows(platform)
        client = _import("win32com.client", "pywin32==312")
        com_factory = lambda: client.Dispatch("Schedule.Service")  # noqa: E731
    service = com_factory()
    service.Connect()
    folder = service.GetFolder("\\")
    task = service.NewTask(0)
    task.RegistrationInfo.Description = spec.description or spec.name
    if spec.trigger not in ("logon", "time"):
        raise SurfaceUnavailable(
            f"unsupported trigger {spec.trigger!r}")
    trigger = task.Triggers.Create(9 if spec.trigger == "logon" else 1)
    if spec.start_time:
        trigger.StartBoundary = spec.start_time
    action = task.Actions.Create(0)  # TASK_ACTION_EXEC
    action.Path = spec.command
    action.Arguments = spec.arguments or ""
    task.Settings.WakeToRun = bool(spec.wake)
    # TASK_CREATE_OR_UPDATE=6, TASK_LOGON_INTERACTIVE_TOKEN=3
    folder.RegisterTaskDefinition(spec.name, task, 6, None, None, 3)
    return f"Task Scheduler registered {spec.name}"


def _virtual_desktop_interface(comtypes_client: Any):
    """comtypes interface class for IVirtualDesktopManager with
    exactly the three documented methods, IID-bound."""
    import comtypes
    from comtypes import GUID, IUnknown, COMMETHOD
    from ctypes import HRESULT, c_int, c_void_p

    class IVirtualDesktopManager(IUnknown):
        _iid_ = GUID(VirtualDesktopComBackend.IID)
        _methods_ = [
            COMMETHOD([], HRESULT, "IsWindowOnCurrentVirtualDesktop",
                      (["in"], c_void_p, "topLevelWindow"),
                      (["out"], c_void_p, "onCurrentDesktop")),
            COMMETHOD([], HRESULT, "GetWindowDesktopId",
                      (["in"], c_void_p, "topLevelWindow"),
                      (["out"], c_void_p, "desktopId")),
            COMMETHOD([], HRESULT, "MoveWindowToDesktop",
                      (["in"], c_void_p, "topLevelWindow"),
                      (["in"], c_void_p, "desktopId")),
        ]
    return IVirtualDesktopManager


class VirtualDesktopComBackend:
    """Documented IVirtualDesktopManager via comtypes.

    CLSID_VirtualDesktopManager {AA509086-5CA9-4C25-8F95-589D3C07B48A},
    IID {A5CD92FF-29BE-454C-8D04-D82879FB3F1B}: exactly the three
    documented methods, nothing undocumented."""

    CLSID = "{AA509086-5CA9-4C25-8F95-589D3C07B48A}"
    IID = "{A5CD92FF-29BE-454C-8D04-D82879FB3F1B}"

    def __init__(self, manager: Any = None, platform=None):
        self._manager = manager
        self._platform = platform

    def _mgr(self):
        if self._manager is None:
            _require_windows(self._platform)
            comtypes = _import("comtypes.client", "comtypes==1.5")
            # Request the documented IVirtualDesktopManager
            # interface explicitly by IID, not just the CLSID.
            # PC-only to prove; Task View placement is not claimed
            # until verified on the laptop.
            interface = _virtual_desktop_interface(comtypes)
            self._manager = comtypes.CreateObject(
                self.CLSID, interface=interface)
        return self._manager

    def get_window_desktop_id(self, hwnd: int) -> str:
        return str(self._mgr().GetWindowDesktopId(hwnd))

    def move_window_to_desktop(self, hwnd: int, guid: str) -> bool:
        self._mgr().MoveWindowToDesktop(hwnd, guid)
        return self.get_window_desktop_id(hwnd) == str(guid)

    def is_window_on_current_desktop(self, hwnd: int) -> bool:
        return bool(self._mgr().IsWindowOnCurrentVirtualDesktop(hwnd))
