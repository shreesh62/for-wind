"""Windows-native layer (slice 5): Windows as a first-class surface.

Service tasks stay human (Gmail in real Chrome, no connectors);
OS tasks use the fastest official Windows route. Capability
probes, STA discipline, fallback ladder, evidence read-back,
human lane for UAC/lock/CAPTCHA/2FA/payment, buddy budgets.
Stdlib core; every Windows binding is lazy and optional.
"""

from friday.windows.audio import AudioAdapter, FakeAudioBackend, MediaState
from friday.windows.capture import CaptureAdapter, Frame
from friday.windows.chrome import ChromeBridge, ChromeSession
from friday.windows.credentials import windows_credential_broker
from friday.windows.devices import DevicesAdapter
from friday.windows.input import FakeClipboard, InputAdapter
from friday.windows.matrix import (
    MATRIX, HumanLane, HumanLaneReason, MatrixEntry, RouteDecision,
    TaskClass, WindowsPlanner, classify_goal, walk_ladder)
from friday.windows.notify import ToastNotifier
from friday.windows.office import OfficeAdapter
from friday.windows.operator import WindowsOperator, WindowsTaskResult
from friday.windows.packages import WingetAdapter
from friday.windows.probes import (
    BuddyBudget, Capability, CapabilityRegistry, Rung, is_windows)
from friday.windows.shell import (
    FileOperator, known_folder, launch, settings_uri)
from friday.windows.sta import ComTimeout, StaPool, StaWorker
from friday.windows.system import (
    PowerShellWorker, RegistryJournal, ScheduledTaskSpec,
    TaskSchedulerAdapter)
from friday.windows.uia import (
    FakeUiaBackend, SurfaceUnavailable, UiaAdapter, UiaElement)
from friday.windows.win32 import (
    FakeWin32Backend, MonitorInfo, SessionState, Win32Adapter,
    WindowInfo)

__all__ = [
    "MATRIX", "AudioAdapter", "BuddyBudget", "Capability",
    "CapabilityRegistry", "CaptureAdapter", "ChromeBridge",
    "ChromeSession", "ComTimeout", "DevicesAdapter", "FakeAudioBackend",
    "FakeClipboard", "FakeUiaBackend", "FakeWin32Backend",
    "FileOperator", "Frame", "HumanLane", "HumanLaneReason",
    "InputAdapter", "MatrixEntry", "MediaState", "MonitorInfo",
    "OfficeAdapter", "PowerShellWorker", "RegistryJournal",
    "RouteDecision", "Rung", "ScheduledTaskSpec", "SessionState",
    "StaPool", "StaWorker", "SurfaceUnavailable", "TaskClass",
    "TaskSchedulerAdapter", "ToastNotifier", "UiaAdapter",
    "UiaElement", "Win32Adapter", "WindowInfo", "WindowsOperator",
    "WindowsPlanner", "WindowsTaskResult", "WingetAdapter",
    "classify_goal", "is_windows", "known_folder", "launch",
    "settings_uri", "walk_ladder", "windows_credential_broker",
]
