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
from friday.exc_note import exc_note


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
        from friday.secrets_text import redact as _redact
        return {"reason": self.reason.value
                if isinstance(self.reason, HumanLaneReason)
                else "unknown",
                "prompt": _redact(self.prompt)[:500]
                if isinstance(self.prompt, str) else "",
                "resume_token": self.resume_token[:200]
                if isinstance(self.resume_token, str) else "",
                "prepared": _redact(self.prepared)[:500]
                if isinstance(self.prepared, str) else ""}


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
    # Honest wiring: True only where an official-route attempt
    # is actually wired (panel _windows_attempts: desktop
    # routine / screenshot / volume-status).  Stub rows route
    # GUI/human, never claim an official route that does not
    # exist yet.
    official_wired: bool = False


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
                "Start search, profile file manager (RustyFiles when preferred) double-click",
                "Window exists, UIA title", ("com_shell", "win32", "uia"), official_wired=True),
    MatrixEntry("arrange_windows", TaskClass.OS, "system_control",
                "Win32 window APIs", "Win+Arrow shortcuts, drag",
                "Window rect read-back", ("win32", "uia")),
    MatrixEntry("switch_desktop", TaskClass.OS, "system_control",
                "Ctrl+Win+Arrow (documented-interface limits)",
                "Task View GUI", "Window-on-current check",
                ("win32", "sendinput")),
    MatrixEntry("file_ops", TaskClass.OS, "files",
                "Journaled file ops (hash-verified, recycle bin)", "Profile file manager GUI (RustyFiles when preferred)",
                "Hash/existence + recycle entry", ("com_shell", "uia")),
    MatrixEntry("find_files", TaskClass.OS, "files",
                "Windows Search index COM / own profile index",
                "Profile file manager search GUI (RustyFiles when preferred)", "Result paths verified on disk",
                ("com_shell", "powershell_cim")),
    MatrixEntry("change_setting", TaskClass.OS, "system_control",
                "Documented API/CIM/registry-with-backup",
                "ms-settings: page + UIA routine", "Value read-back",
                ("powershell_cim", "registry", "uia")),
    MatrixEntry("wifi_bluetooth", TaskClass.OS, "system_control",
                "WinRT WiFi/Radios", "Settings GUI",
                "Connection state read",
                ("winrt_radios", "powershell_cim", "uia")),
    MatrixEntry("volume", TaskClass.OS, "system_control",
                "WASAPI endpoint (pycaw)", "Taskbar volume GUI, media keys",
                "Endpoint volume read-back", ("wasapi", "sendinput"), official_wired=True),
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
                "BitBlt/PrintWindow capture -> OCR/vision; UIA/DOM tree first",
                "Snipping Tool GUI (rarely)", "Image + extracted text",
                ("uia", "capture_wgc", "capture_dxgi"), official_wired=True),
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
                "Secret-free profile backup archive (secret-stripped profile.toml, hash manifest) + restore into a fresh profile",
                "Panel backup/restore", "Restore drill",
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
    ("notify_approve", ("pending approvals", "approvals",
                        "approval", "notification",
                        "notify approve")),
    ("credentials", ("credentials", "credential",
                     "saved password", "password manager")),
    ("open_app_file_folder", ("open", "launch", "start")),
)


def classify_goal(goal: str) -> Optional[MatrixEntry]:
    if not isinstance(goal, str) or not goal.strip() \
            or len(goal) > 20000:
        # Beyond the scan cap the tail is unexamined; a prefix
        # classification would present a partial goal as whole.
        return None
    text = goal.lower()
    if re.match(r"\s*(?:do not|don't|dont|never|no)\b", text):
        return None  # a prohibition is not a task to route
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
        from friday.secrets_text import redact as _redact
        def _t(value, limit=500):
            return _redact(value)[:limit] \
                if isinstance(value, str) else ""
        entry = self.entry if isinstance(
            self.entry, MatrixEntry) else None
        return {"task": _t(entry.task, 200) if entry else "",
                "task_class": entry.task_class.value
                if entry and isinstance(entry.task_class, TaskClass)
                else "unknown",
                "toggle": _t(entry.toggle, 200) if entry else "",
                "route": self.route if self.route in (
                    "official", "gui", "human_lane", "denied",
                    "ask") else "denied",
                "rung": self.rung.name
                if isinstance(self.rung, Rung) else "HUMAN_LANE",
                "reason": _t(self.reason),
                "evidence_required": _t(self.evidence_required),
                "surface": _t(self.surface, 200) or None,
                "human_lane": (self.human_lane.to_dict()
                               if isinstance(self.human_lane,
                                             HumanLane) else None),
                "notify": self.notify is True}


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
        # Corrupt human-lane flags are restrictive, never a
        # bypass: only exactly False clears each lane.
        payment = payment is not False
        captcha = captcha is not False
        locked = locked is not False
        elevated_target = elevated_target is not False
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
            reason = decision.reason[:500] if isinstance(
                getattr(decision, "reason", None), str) else ""
            if getattr(decision, "allowed", None) is not True:
                # Corrupt allowed ("false"/1) is not permission.
                if getattr(decision, "needs_approval",
                           None) is True:
                    return RouteDecision(
                        entry, "ask", Rung.UI_TREE,
                        reason, entry.evidence)
                return RouteDecision(
                    entry, "denied", Rung.UI_TREE,
                    reason, entry.evidence)
            notify = getattr(decision, "notify", None) is True
            if entry.consequential and not (
                    isinstance(getattr(decision, "rule_id", None),
                               str) and decision.rule_id):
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
        potential_lane = None
        if isinstance(entry.human_lane, HumanLaneReason):
            potential_lane = HumanLane(
                entry.human_lane,
                "Human step may be needed to finish: "
                + entry.human_lane.value.replace("_", " "),
                prepared=f"routed: {entry.official_route}")
        best = self.registry.best_rung(list(entry.surfaces))
        if best is not None and entry.official_wired is True:
            return RouteDecision(
                entry, "official", best.rung,
                f"{best.name} available: {entry.official_route}",
                entry.evidence, surface=best.name, notify=notify,
                human_lane=potential_lane)
        if best is not None:
            # Stub row: surface exists but no official attempt
            # is wired for this task yet.  Route GUI/human and
            # say so; never claim the unwired official route.
            return RouteDecision(
                entry, "gui", Rung.UI_TREE,
                f"official route not wired yet for "
                f"{entry.task} ({entry.official_route}); "
                f"GUI route: {entry.gui_route}",
                entry.evidence, surface=best.name, notify=notify,
                human_lane=potential_lane)
        # No probed surface: GUI route is still a route, not a refusal.
        return RouteDecision(
            entry, "gui", Rung.UI_TREE,
            f"official surfaces unavailable here; GUI route: "
            f"{entry.gui_route}", entry.evidence, notify=notify,
            human_lane=potential_lane)


@dataclass
class LadderResult:
    ok: bool
    rung: Optional[Rung] = None
    evidence: str = ""
    attempts: List[str] = field(default_factory=list)
    human_lane: Optional[HumanLane] = None


_UNKNOWN_MARKERS = ("outcome unknown", "do not retry",
                    "do not re-", "may have landed",
                    "not retrying blind", "unknown",
                    "not verified", "unverified", "no evidence")


def _redact_note(text: str) -> str:
    from friday.secrets_text import redact as _redact
    return _redact(text)[:200]


def _outcome_unknown(text: str) -> bool:
    low = text.lower() if isinstance(text, str) else ""
    return any(m in low for m in _UNKNOWN_MARKERS)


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
    if not isinstance(attempts, dict):
        result.attempts.append("ladder: malformed attempts")
        result.human_lane = human_lane
        return result
    rungs = [r for r in attempts if isinstance(r, Rung)]
    for rung in sorted(rungs, key=lambda r: r.value):
        if rung is Rung.HUMAN_LANE:
            continue
        stop = False
        if should_stop is not None:
            try:
                stop = should_stop() is not False
            except Exception as exc:
                result.attempts.append(
                    f"{rung.name}: stop check failed "
                    f"({exc_note(exc)}); stopped")
                break
        if stop:
            # Kill switch between rungs: stop means stop, the next
            # (possibly foreground) rung must not run.
            result.attempts.append(f"{rung.name}: stopped (kill)")
            break
        if not callable(attempts[rung]):
            result.attempts.append(f"{rung.name}: not callable")
            continue
        try:
            evidence = attempts[rung]()
        except Exception as exc:
            note = exc_note(exc)
            result.attempts.append(f"{rung.name}: {note}")
            if _outcome_unknown(note):
                # The attempt may have landed; escalating to the
                # next rung could duplicate a send/click/paste.
                result.attempts.append(
                    "ladder: outcome unknown; not escalating")
                break
            continue
        if isinstance(evidence, str) and _outcome_unknown(evidence):
            result.attempts.append(
                f"{rung.name}: outcome unknown; not escalating")
            break
        if isinstance(evidence, str) and evidence.strip() \
                .lower().startswith(("unknown", "not done",
                                     "outcome unknown")):
            result.attempts.append(
                f"{rung.name}: outcome unknown; not escalating")
            break
        from friday.actions.result import failure_evidence_text
        if isinstance(evidence, str) and evidence.strip() \
                and failure_evidence_text(evidence):
            # Explicit failure evidence is not success; escalate
            # to the next rung like a raised failure.  (Unknown
            # evidence stopped above: it may have landed.)
            result.attempts.append(
                f"{rung.name}: {_redact_note(evidence)}")
            continue
        if isinstance(evidence, str) and evidence.strip():
            result.ok = True
            result.rung = rung
            result.evidence = _redact_note(evidence)[:1000]
            result.attempts.append(f"{rung.name}: ok")
            return result
        result.attempts.append(f"{rung.name}: no evidence")
    result.human_lane = human_lane
    return result


_PAYMENT_RE = re.compile(
    r"\b(pay(?!\s+(?:close\s+|full\s+|careful\s+)?attention)|"
    r"payment|checkout|buy now|place order|purchase|"
    r"transfer money|send money|paytm|upi payment|card payment)\b",
    re.I)


def needs_human_lane(goal: str) -> Optional[HumanLaneReason]:
    if isinstance(goal, str) and len(goal) > 20000:
        # Unexamined tail could carry the payment wording;
        # unknown fails closed to the human lane.
        return HumanLaneReason.PAYMENT
    if isinstance(goal, str) and _PAYMENT_RE.search(goal):
        return HumanLaneReason.PAYMENT
    return None
