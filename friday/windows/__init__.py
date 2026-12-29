"""Windows-native layer (slice 5): Windows as a first-class surface.

Service tasks stay human (Gmail in real Chrome, no connectors);
OS tasks use the fastest official Windows route. Capability
probes, STA discipline, fallback ladder, evidence read-back,
human lane for UAC/lock/CAPTCHA/2FA/payment, buddy budgets.
Stdlib core; every Windows binding is lazy and optional.
"""

from friday.windows.audio import AudioAdapter, MediaState
from friday.windows.capture import Frame
from friday.windows.chrome import ChromeBridge, ChromeSession
from friday.windows.matrix import (
    MATRIX, HumanLane, HumanLaneReason, MatrixEntry, RouteDecision,
    TaskClass, WindowsPlanner, classify_goal, walk_ladder)
from friday.windows.operator import WindowsOperator, WindowsTaskResult
from friday.windows.probes import (
    BuddyBudget, Capability, CapabilityRegistry, Rung, is_windows)
from friday.windows.shell import (
    FileOperator, known_folder, launch, settings_uri)
from friday.windows.uia import SurfaceUnavailable, UiaElement
from friday.windows.win32 import MonitorInfo, SessionState, Win32Adapter, WindowInfo

__all__ = [
    "MATRIX", "AudioAdapter", "BuddyBudget", "Capability",
    "CapabilityRegistry", "ChromeBridge",
    "ChromeSession", 

    "FileOperator", "Frame", "HumanLane", "HumanLaneReason",
    "MatrixEntry", "MediaState", "MonitorInfo",

    "RouteDecision", "Rung", "SessionState",
    "SurfaceUnavailable", "TaskClass",

    "UiaElement", "Win32Adapter", "WindowInfo", "WindowsOperator",
    "WindowsPlanner", "WindowsTaskResult", 
    "classify_goal", "is_windows", "known_folder", "launch",
    "settings_uri", "walk_ladder", 
]
