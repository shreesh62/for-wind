"""Capability matrix + fallback ladder + human lane + planner hook.

Two task classes (windows-native.md section 1):
- service/world tasks stay human: mail = Gmail in real Chrome,
  never a connector;
- OS/machine tasks use the fastest official Windows route.

Every task walks the ladder until something works. "Impossible"
requires evidence all rungs failed. UAC / lock / CAPTCHA / 2FA /
payment are a designed human lane: pause, surface, resume -- never
a refusal, never a bypass.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Dict, List, Optional

from friday.profile.autonomy import ProfileGate
from friday.windows.probes import CapabilityRegistry, Rung


class TaskClass(Enum):
    SERVICE = "service"   # human surface: real Chrome / real app GUI
    OS = "os"             # fastest official Windows route


class HumanLaneReason(Enum):
    UAC = "uac_consent"
    LOCKED = "screen_locked"
    CAPTCHA = "captcha"
    TWO_FACTOR = "two_factor"
    PAYMENT = "payment_confirmation"
    ELEVATED_TARGET = "elevated_target"
    PAIRING = "device_pairing_confirmation"


@dataclass
class HumanLane:
    """Pause-and-resume state. Orb amber, toast, resume on human act."""

    reason: HumanLaneReason
    prompt: str
    resume_token: str = ""
    prepared: str = ""     # everything JARVIS already did before pausing

    def to_dict(self) -> dict:
        return {"reason": self.reason.value, "prompt": self.prompt,
                "resume_token": self.resume_token,
                "prepared": self.prepared}


@dataclass(frozen=True)
class MatrixEntry:
    task: str
    task_class: TaskClass
    toggle: str
    official_route: str
    gui_route: str
    evidence: str
    surfaces: tuple = ()          # probe names, cheapest first
    consequential: bool = False   # exact approval / standing rule
    human_lane: Optional[HumanLaneReason] = None


# The 24 human tasks from windows-native.md section 4.
MATRIX: List[MatrixEntry] = [
    MatrixEntry("mail", TaskClass.SERVICE, "email",
                "Gmail in real Chrome (DOM tree + shortcuts + routine)",
                "Gmail in Chrome, foreground if tab throttled",
                "Sent-folder row / thread state", ("chrome_cdp", "uia")),
    MatrixEntry("maps", TaskClass.SERVICE, "browser",
                "Google Maps in real Chrome", "Same, foreground",
                "Page text extracted", ("chrome_cdp", "uia")),
    MatrixEntry("message", TaskClass.SERVICE, "messaging",
                "WhatsApp Web / app GUI in Chrome or desktop",
                "Same, foreground", "Message tick/state in UI",
                ("chrome_cdp", "uia")),
    MatrixEntry("open_app_file_folder", TaskClass.OS, "system_control",
                "ShellExecute / protocol URI / known-folder + select",
                "Start search, Explorer double-click",
                "Window exists, UIA title", ("com_shell", "win32", "uia")),
    MatrixEntry("arrange_windows", TaskClass.OS, "system_control",
                "Win32 window APIs", "Win+Arrow shortcuts, drag",
                "Window rect read-back", ("win32", "uia")),
    MatrixEntry("switch_desktop", TaskClass.OS, "system_control",
                "Ctrl+Win+Arrow (documented-interface limits)",
                "Task View GUI", "Window-on-current check",
                ("win32", "sendinput")),
    MatrixEntry("file_ops", TaskClass.OS, "files",
                "IFileOperation with undo journal", "Explorer GUI",
                "Hash/existence + recycle entry", ("com_shell", "uia")),
    MatrixEntry("find_files", TaskClass.OS, "files",
                "Windows Search index COM / own profile index",
                "Explorer search GUI", "Result paths verified on disk",
                ("com_shell", "powershell_cim")),
    MatrixEntry("change_setting", TaskClass.OS, "system_control",
                "Documented API/CIM/registry-with-backup",
                "ms-settings: page + UIA routine", "Value read-back",
                ("powershell_cim", "registry", "uia")),
    MatrixEntry("wifi_bluetooth", TaskClass.OS, "system_control",
                "WinRT WiFi/Radios", "Settings GUI",
                "Connection state read", ("gsmtc", "powershell_cim", "uia")),
    MatrixEntry("volume", TaskClass.OS, "system_control",
                "WASAPI endpoint (pycaw)", "Taskbar volume GUI, media keys",
                "Endpoint volume read-back", ("wasapi", "sendinput")),
    MatrixEntry("media_control", TaskClass.OS, "system_control",
                "GSMTC media session", "Spotify app/web GUI",
                "Playback status + metadata", ("gsmtc", "uia")),
    MatrixEntry("install_app", TaskClass.OS, "system_control",
                "winget silent exact-id (approval)",
                "Store GUI / vendor installer GUI",
                "winget list entry + launch test", ("winget", "uia"),
                consequential=True, human_lane=HumanLaneReason.UAC),
    MatrixEntry("print", TaskClass.OS, "system_control",
                "Spooler / shell print verb", "App Ctrl+P dialog UIA",
                "Print job completes", ("powershell_cim", "com_shell", "uia")),
    MatrixEntry("schedule", TaskClass.OS, "proactive_scheduled",
                "Own SQLite jobs + Task Scheduler wake/logon",
                "Panel UI", "Job run record", ("powershell_cim",)),
    MatrixEntry("notify_approve", TaskClass.OS, "system_control",
                "Toast with actions + orb/panel inbox", "Voice prompt",
                "Signed approval callback", ("toast",)),
    MatrixEntry("power", TaskClass.OS, "system_control",
                "Win32 power APIs (standing rule)", "Start menu GUI",
                "Session state event", ("win32", "uia"),
                consequential=True),
    MatrixEntry("screenshot_read", TaskClass.OS, "system_control",
                "WGC/DXGI capture -> OCR/vision; UIA/DOM tree first",
                "Snipping Tool GUI (rarely)", "Image + extracted text",
                ("uia", "capture_wgc", "capture_dxgi")),
    MatrixEntry("type_indic", TaskClass.OS, "system_control",
                "Unicode injection / clipboard paste",
                "IME layout switch + type", "Exact codepoints read back",
                ("clipboard", "sendinput")),
    MatrixEntry("edit_document", TaskClass.OS, "files",
                "File libraries / LibreOffice; Office COM if installed",
                "Word/Excel GUI", "Re-read file values",
                ("office_com", "uia")),
    MatrixEntry("code_change", TaskClass.SERVICE, "coding",
                "Files + git CLI + terminal; editor GUI for review",
                "VS Code GUI", "Test output + diff", ("uia", "win32")),
    MatrixEntry("diagnose", TaskClass.OS, "system_control",
                "Event Log + CIM (process/disk/memory)",
                "Task Manager / Event Viewer GUI",
                "Event ids + metrics", ("powershell_cim", "uia")),
    MatrixEntry("backup_profile", TaskClass.OS, "files",
                "Profile folder copy + age-encrypted export",
                "Panel export button", "Restore drill",
                ("com_shell",)),
    MatrixEntry("credentials", TaskClass.OS, "browser",
                "Credential Manager via keyring/DPAPI broker inject",
                "Secure settings UI", "Audit event, never value",
                ("credential_manager",),
                human_lane=HumanLaneReason.TWO_FACTOR),
]

BY_TASK: Dict[str, MatrixEntry] = {e.task: e for e in MATRIX}

_HINTS = (
    ("mail", ("gmail", "email", "inbox", "mail", "send a mail")),
    ("maps", ("maps", "directions", "route to", "near me")),
    ("message", ("whatsapp", "message", "telegram", "dm ")),
    ("install_app", ("install", "uninstall", "update app", "winget")),
    ("volume", ("volume", "mute", "unmute", "louder", "quieter")),
    ("media_control", ("pause music", "play music", "next song",
                       "skip song", "spotify")),
    ("wifi_bluetooth", ("wifi", "wi-fi", "bluetooth", "airplane")),
    ("print", ("print", "printer")),
    ("power", ("lock the", "sleep", "shutdown", "shut down", "restart pc")),
    ("screenshot_read", ("screenshot", "read the screen", "what's on screen",
                         "whats on screen")),
    ("arrange_windows", ("snap", "arrange window", "move window",
                         "resize window")),
    ("switch_desktop", ("virtual desktop", "switch desktop")),
    ("find_files", ("find file", "search file", "where is the file")),
    ("file_ops", ("copy file", "move file", "rename", "delete file",
                  "organise", "organize")),
    ("change_setting", ("setting", "dark mode", "brightness", "display")),
    ("schedule", ("schedule", "remind", "every day", "tomorrow at")),
    ("diagnose", ("why is", "crash", "slow", "diagnose", "event log")),
    ("edit_document", ("word doc", "excel", "spreadsheet", "powerpoint")),
    ("code_change", ("code", "script", "bug", "github", "repo")),
    ("backup_profile", ("backup", "export profile")),
    ("type_indic", ("hindi", "marathi", "devanagari")),
    ("open_app_file_folder", ("open", "launch", "start")),
)


def classify_goal(goal: str) -> Optional[MatrixEntry]:
    text = goal.lower()
    for task, hints in _HINTS:
        for hint in hints:
            hint = hint.strip()
            if hint.replace("-", "").isalnum() and " " not in hint:
                # Word-boundary: "openai" is not "open", "mailbox"
                # is not a mail task.
                if re.search(rf"\b{re.escape(hint)}\b", text):
                    return BY_TASK[task]
            elif hint in text:
                return BY_TASK[task]
    return None


@dataclass
class RouteDecision:
    entry: MatrixEntry
    route: str                 # official | gui | human_lane | denied | ask
    rung: Rung
    reason: str
    evidence_required: str
    surface: Optional[str] = None
    human_lane: Optional[HumanLane] = None
    notify: bool = False

    def to_dict(self) -> dict:
        return {"task": self.entry.task,
                "task_class": self.entry.task_class.value,
                "toggle": self.entry.toggle, "route": self.route,
                "rung": self.rung.name, "reason": self.reason,
                "evidence_required": self.evidence_required,
                "surface": self.surface,
                "human_lane": (self.human_lane.to_dict()
                               if self.human_lane else None)}


class WindowsPlanner:
    """Matrix + probes + nine toggles -> one route decision.

    Service tasks never route to a connector: their official route
    IS the human GUI route in real Chrome / the real app.
    """

    def __init__(self, registry: Optional[CapabilityRegistry] = None,
                 gate: Optional[ProfileGate] = None):
        self.registry = registry or CapabilityRegistry()
        self.gate = gate

    def route(self, goal: str, *, locked: bool = False,
              captcha: bool = False, payment: bool = False,
              elevated_target: bool = False) -> Optional[RouteDecision]:
        entry = classify_goal(goal)
        if entry is None:
            return None
        # Human lane first: prepared everything, pause for the human.
        lane = None
        if payment or needs_human_lane(goal) is not None:
            # Payment wording in the goal itself is enough; callers
            # must not have to remember a flag for the human lane.
            lane = HumanLane(HumanLaneReason.PAYMENT,
                             "Confirm the payment to continue",
                             prepared=f"routed: {entry.official_route}")
        elif captcha:
            lane = HumanLane(HumanLaneReason.CAPTCHA,
                             "Solve the CAPTCHA in Chrome to continue",
                             prepared=f"routed: {entry.official_route}")
        elif locked and entry.task_class is TaskClass.SERVICE:
            lane = HumanLane(HumanLaneReason.LOCKED,
                             "Unlock the PC; GUI work is queued",
                             prepared="job queued, cloud-prepare continues")
        elif elevated_target:
            lane = HumanLane(HumanLaneReason.ELEVATED_TARGET,
                             "That window runs elevated; approve UAC "
                             "or bring it to normal integrity",
                             prepared=f"routed: {entry.official_route}")
        if lane is not None:
            return RouteDecision(entry, "human_lane", Rung.HUMAN_LANE,
                                 lane.prompt, entry.evidence,
                                 human_lane=lane)
        # Nine broad toggles govern, exactly as everywhere else.
        notify = False
        if self.gate is not None:
            decision = self.gate.check(entry.toggle, entry.task)
            if not decision.allowed and decision.needs_approval:
                return RouteDecision(
                    entry, "ask", Rung.UI_TREE,
                    decision.reason, entry.evidence)
            if not decision.allowed:
                return RouteDecision(
                    entry, "denied", Rung.UI_TREE,
                    decision.reason, entry.evidence)
            notify = decision.notify
            if entry.consequential and not decision.rule_id:
                # Install/power: a FREE toggle is not exact
                # approval. Only a standing rule (rule_id) or an
                # explicit ask clears a consequential entry.
                return RouteDecision(
                    entry, "ask", Rung.OFFICIAL_API,
                    "consequential action needs exact approval or "
                    "a standing rule", entry.evidence)
        if entry.consequential and self.gate is None:
            return RouteDecision(
                entry, "ask", Rung.OFFICIAL_API,
                "consequential action needs approval or standing rule",
                entry.evidence)
        best = self.registry.best_rung(list(entry.surfaces))
        if best is not None:
            return RouteDecision(
                entry, "official", best.rung,
                f"{best.name} available: {entry.official_route}",
                entry.evidence, surface=best.name, notify=notify)
        # No probed surface: GUI route is still a route, not a refusal.
        return RouteDecision(
            entry, "gui", Rung.UI_TREE,
            f"official surfaces unavailable here; GUI route: "
            f"{entry.gui_route}", entry.evidence, notify=notify)


@dataclass
class LadderResult:
    ok: bool
    rung: Optional[Rung] = None
    evidence: str = ""
    attempts: List[str] = field(default_factory=list)
    human_lane: Optional[HumanLane] = None


def walk_ladder(attempts: Dict[Rung, Callable[[], str]],
                *, human_lane: Optional[HumanLane] = None,
                should_stop: Optional[Callable[[], bool]] = None
                ) -> LadderResult:
    """Try rungs cheapest-first; each returns evidence or raises.

    Escalate only on observed failure, never silently: every attempt
    is recorded. Exhaustion with a human lane pauses; without one it
    reports honestly with the full attempt trail.
    """
    result = LadderResult(ok=False)
    for rung in sorted(attempts, key=lambda r: r.value):
        if rung is Rung.HUMAN_LANE:
            continue
        if should_stop is not None and should_stop():
            # Kill switch between rungs: stop means stop, the next
            # (possibly foreground) rung must not run.
            result.attempts.append(f"{rung.name}: stopped (kill)")
            break
        try:
            evidence = attempts[rung]()
        except Exception as exc:
            result.attempts.append(f"{rung.name}: {exc}")
            continue
        if evidence:
            result.ok = True
            result.rung = rung
            result.evidence = evidence
            result.attempts.append(f"{rung.name}: ok")
            return result
        result.attempts.append(f"{rung.name}: no evidence")
    result.human_lane = human_lane
    return result


_PAYMENT_RE = re.compile(r"\b(pay|checkout|buy now|place order)\b", re.I)


def needs_human_lane(goal: str) -> Optional[HumanLaneReason]:
    if _PAYMENT_RE.search(goal):
        return HumanLaneReason.PAYMENT
    return None
