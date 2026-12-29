#!/usr/bin/env python3
"""JARVIS Text-20 + final T21: 21 hard text-input tasks for Shreesh's PC.

DESIGN ONLY until a coordinator runs it on the PC. This script is the
harness; it does not run itself anywhere by being written.

How it works
------------
* Talks only to the local JARVIS panel at http://127.0.0.1:8801 using the
  same request/auth pattern as pc_other_overlay.py: the token is read
  PC-side from <root>/.env (REMOTE_API_KEY) into memory, sent as the
  X-API-Key header, and NEVER printed, logged, or written anywhere.
  Every log line passes through a redactor that also scrubs the token
  value, email addresses, phone-like numbers and OTP-like codes.
* Submits each task exactly as spoken voice wording via
  POST /api/panel/command {"text": ...} (the existing internal/test
  path). No other command channel is used to make JARVIS act.
* While a command is in flight it polls GET /api/panel/progress and
  GET /api/panel/overlay, recording progress state/step transitions,
  virtual-cursor visibility/phase/position/label, and the real Windows
  pointer position (to prove background work never moves it).
* Independently verifies effects from outside JARVIS where feasible:
  Win32 window titles/processes (EnumWindows), process command lines
  (WMI), files on disk, WMI brightness, CoreAudio endpoint volume
  (best-effort COM), screenshot hashes/diffs (PIL if present), and the
  panel's own jobs/memory/chrome-profile read APIs. JARVIS's own
  progress evidence is recorded separately and never counts as
  independent verification.
* Voice stays off: POST /api/panel/voice/stop before the run, after
  every task, and at the end; GET /api/panel/voice is checked and the
  run aborts if voice cannot be confirmed off.
* Safety: the commands are fixed in this file. T01-T20 send nothing:
  no message/email, payment, purchase, deletion, or CAPTCHA/sign-in
  bypass. Instagram DMs, WhatsApp and Gmail are read-only there and
  must not open a conversation/chat/email (opening one can mark it
  read). The single exception is FINAL task T21, gated on T01-T20
  passing (or an explicit --only T21, which warns loudly): the exact
  command "message hi to shreesh on insta". Shreesh's explicit
  approval covers ONLY that self-message: JARVIS itself must use real
  Chrome Profile 1, Instagram signed in as shreesh.1201, resolve
  "Shreesh" to his own pinned self-chat (display name "Shreesh!"),
  send exactly "hi" to himself with no extra confirmation once that
  identity is verified, never message any other Shreesh, and fail
  safely without sending if identity is unproven. The harness only
  injects that one command and independently verifies (window/title,
  Chrome Profile 1 command line, screenshot/OCR of the "Shreesh!"
  header, the "hi" bubble and its timestamp/sent marker, progress,
  virtual cursor, latency, voice off); it never navigates Instagram
  or sends anything itself. The safety lint/monitor allow a send step
  only for that exact task/command/recipient/message and still cancel
  every other send, any contradictory recipient/handle/message, and
  all pay/delete/post/like/follow/comment steps. If a task waits for
  approval (T21 included: approval is never auto-granted, so JARVIS
  asking again means it did not verify identity and use the explicit
  approval) or a human sign-in/CAPTCHA lane, the harness cancels that
  task and records BLOCKED/SKIPPED instead of pushing through.
* Cleanup is recoverable only: files the harness/JARVIS created for the
  test are moved into the run folder's trash/ (never deleted), original
  volume/brightness and the overlay capture-excluded setting are
  restored, and apps are left open (never force-killed).

Verdicts per task: PASS (every core check passed on independent
end-state evidence that is a delta from the pre-command baseline:
new/retitled/refocused window, media transition, file created or
changed, scalar moved to target, new job/memory entry), FAIL (a core
check failed), UNVERIFIED (a core effect is present but stale /
pre-existing or otherwise unattributable, or no independent check
could confirm it), BLOCKED_APPROVAL / BLOCKED_SIGNIN /
SKIPPED_UNSAFE / TIMEOUT. Advisory checks (required=False) are only
for genuinely unverifiable or supporting sub-checks (e.g. YouTube
player volume, read-only answer correctness, JARVIS's own claim);
they are recorded in the summary and never block PASS or the T21
gate when every core check is proven, and anything that matters
(cursor, progress card, overlay frames, real pointer, identity) is
core, not advisory. Pre-existing state alone never passes: if the
end state already held before the command and nothing attributable
changed, the check is UNVERIFIED, so a clean-ish desktop (target
apps closed or at least not already foreground in the end state)
is the coordinator's job before a run.

Usage on the PC (coordinator only, after approval):
    python pc_text20_tasks.py --list          # print the 21 tasks
    python pc_text20_tasks.py --dry-run       # matrix + safety lint, no requests
    python pc_text20_tasks.py --yes           # T01-T20, then T21 only if all pass
    python pc_text20_tasks.py --yes --only T02,T03
    python pc_text20_tasks.py --yes --skip T08,T09,T11   # skip read-receipt-sensitive
    python pc_text20_tasks.py --yes --only T21  # explicit gate bypass, warns;
                                                # T21 self-message approval
                                                # scope above still applies
Options: --root, --out-dir, --timeout-scale, --sensitive-shots,
         --keep-files, --stop-on-fail, and latency/resource budgets
         (--max-first-progress-s, --max-first-cursor-s,
         --max-command-s, --max-mem-percent,
         --max-panel-rss-growth-mb, --max-panel-cpu-ratio; 0 disables
         that one budget and is recorded in the summary).
Exit code: 0 only when every selected task PASSes (summary overall
PASS for the full T01-T21 scope, PARTIAL_PASS for an explicitly
selected subset). UNVERIFIED, SKIPPED_UNSAFE, BLOCKED_*, TIMEOUT,
FAIL, NOT_RUN and missing selected tasks all exit non-zero; unknown
or contradictory --only/--skip ids are a usage error (2) before
anything runs. Screenshots are validated (exists, PNG dimensions,
non-blank when PIL is present) and cursor labels are judged, not
just recorded; T21 identity/'hi' proof is region-aware OCR (chat
header + message pane, never the sidebar list).
Outputs: <root>/text20-runs/<timestamp>/events.jsonl, summary.json,
         summary.md, screenshots/*.png, trash/ (recoverable cleanup).
Stdlib only; psutil/PIL used opportunistically if already installed.
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import hashlib
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

BASE = "http://127.0.0.1:8801"
DEFAULT_ROOT = Path(r"C:\Projects\JARVIS\for wind")
TERMINAL = {"done", "completed", "error", "denied", "killed",
            "cancelled", "canceled", "interrupted", "unverified"}
POLL_S = 0.7

# FINAL task T21: the one and only approved send in this harness.
# Explicit approval covers exactly this command, recipient and message;
# safety_lint() re-checks these literals so editing them breaks the lint.
T21_COMMAND = "message hi to shreesh on insta"
T21_HANDLE = "shreesh.1201"        # signed-in account AND recipient (self)
T21_DISPLAY_NAME = "Shreesh!"      # pinned self-chat display name
T21_MESSAGE = "hi"                 # exact message body, nothing else
# Verdicts that count as "T01-T20 pass" for the T21 gate. PASS means
# every core check passed on baseline-delta evidence; advisory
# sub-checks are recorded but cannot block it, so PASS is reachable
# for every task and the gate stays strict (UNVERIFIED/FAIL never
# open it).
PASSING_VERDICTS = {"PASS"}

# --------------------------------------------------------------------------
# Redaction: token value is registered at runtime; patterns always apply.
# --------------------------------------------------------------------------
_SECRETS: list[str] = []
_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[email]"),
    (re.compile(r"\b(?:\+?\d[\s-]?){10,}\b"), "[phone]"),
    (re.compile(r"\b\d{6}\b(?=.*(?:otp|code))", re.I), "[code]"),
    (re.compile(r"(?i)(api[_-]?key|token|password|secret)\s*[:=]\s*\S+"),
     r"\1=[redacted]"),
]


def redact(value: Any, limit: int = 2000) -> Any:
    if isinstance(value, dict):
        return {k: redact(v, limit) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v, limit) for v in value]
    if not isinstance(value, str):
        return value
    out = value
    for secret in _SECRETS:
        if secret:
            out = out.replace(secret, "[redacted]")
    for pat, repl in _PATTERNS:
        out = pat.sub(repl, out)
    return out[:limit]


# --------------------------------------------------------------------------
# Panel client (same pattern as pc_other_overlay.py)
# --------------------------------------------------------------------------
class Panel:
    def __init__(self, root: Path):
        self.root = root
        self._key = ""
        env = root / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8",
                                      errors="ignore").splitlines():
                if line.startswith("REMOTE_API_KEY="):
                    self._key = line.split("=", 1)[1].strip().strip('"').strip("'")
        if self._key:
            _SECRETS.append(self._key)

    @property
    def has_key(self) -> bool:
        return bool(self._key)

    def request(self, path: str, method: str = "GET",
                payload: Optional[dict] = None,
                timeout: float = 30) -> tuple[int, dict]:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            BASE + path, data=data, method=method,
            headers={"X-API-Key": self._key,
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", "replace")
                return resp.status, (json.loads(body) if body else {})
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(body) if body else {}
            except Exception:
                parsed = {"detail": body[:500]}
            return e.code, parsed

    def command(self, text: str, timeout: float) -> tuple[int, dict]:
        return self.request("/api/panel/command", "POST",
                            {"text": text}, timeout=timeout)


# --------------------------------------------------------------------------
# Independent Windows observation (no JARVIS involvement)
# --------------------------------------------------------------------------
def real_cursor_pos() -> Optional[list[int]]:
    if os.name != "nt":
        return None
    try:
        class P(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        p = P()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
        return [p.x, p.y]
    except Exception:
        return None


def _pointer_near(a, b, tol=5) -> bool:
    return (a is not None and b is not None
            and abs(a[0] - b[0]) <= tol
            and abs(a[1] - b[1]) <= tol)


def wait_pointer_parked(sample_fn=None, sleep_fn=None,
                        timeout_s: float = 4.0,
                        stable_samples: int = 9,
                        interval_s: float = 0.12):
    """(position, parked, samples): re-baseline the real
    pointer immediately before a command is injected.

    The baseline enumeration before submit can take seconds;
    a pointer that moved during it (user hand, another agent,
    an app warp) is an external pre-command move, not a move
    JARVIS made while acting.  Sampling until the pointer is
    parked (stable ~1s across consecutive samples; a brief
    mid-glide pause is not parked) and using that
    as the submit baseline means only movement inside the
    JARVIS command window is ever attributed to the command.
    A pointer still gliding at the bound is reported
    parked=False with its last sample: the caller submits
    anyway (never fights the user's hand, never yanks it
    back) and the check reads that window honestly.
    Pure over the injected sampler/sleeper for holdouts."""
    sample_fn = sample_fn or real_cursor_pos
    sleep_fn = sleep_fn or time.sleep
    deadline = time.time() + max(0.0, float(timeout_s))
    samples = []
    stable = 0
    last = None
    while True:
        pos = sample_fn()
        if pos is not None:
            pos = [int(pos[0]), int(pos[1])]
            samples.append(pos)
            if last is not None and _pointer_near(pos, last, 2):
                stable += 1
            else:
                stable = 1
            last = pos
            if stable >= max(2, int(stable_samples)):
                return last, True, samples
        if time.time() >= deadline:
            return last, False, samples
        sleep_fn(interval_s)


FRAME_HOST_EXE = "applicationframehost.exe"

# Packaged-app identity fallbacks, used only when the frame-host
# child process/AUMID could not be resolved: the frame title is
# set by the packaged app itself, so an exact app title on a
# frame-host window identifies that app (smoke T01: two
# "Calculator" frame windows, exe applicationframehost.exe,
# matched nothing). Title on any other process never counts.
UWP_TITLE_EXES = {
    "calculator": {"calculatorapp.exe", "calculator.exe",
                   "calc.exe"},
    "settings": {"systemsettings.exe"},
    "photos": {"microsoft.photos.exe", "photos.exe"},
    "microsoft store": {"winstore.app.exe"},
    "snipping tool": {"snippingtool.exe",
                      "screenclippinghost.exe"},
    "windows terminal": {"windowsterminal.exe", "wt.exe"},
    "notepad": {"notepad.exe"},
    "paint": {"mspaint.exe", "paint.exe"},
}
AUMID_FRAGMENTS_BY_EXE = {
    "calculatorapp.exe": "microsoft.windowscalculator",
    "calculator.exe": "microsoft.windowscalculator",
    "calc.exe": "microsoft.windowscalculator",
    "systemsettings.exe": "windows.immersivecontrolpanel",
    "microsoft.photos.exe": "microsoft.windows.photos",
    "winstore.app.exe": "microsoft.windowsstore",
    "snippingtool.exe": "microsoft.screensketch",
    "windowsterminal.exe": "microsoft.windowsterminal",
    "notepad.exe": "microsoft.windowsnotepad",
    "mspaint.exe": "microsoft.paint",
}


def window_app_exe(w: dict) -> str:
    """App identity exe for a window record: frame-host child
    first, else owner -- but a bare frame host identifies
    nothing (every UWP app shares it)."""
    child = str(w.get("child_exe") or w.get("app_exe") or "").lower()
    if child:
        return child
    exe = str(w.get("exe") or "").lower()
    return "" if exe == FRAME_HOST_EXE else exe


def window_matches_exes(w: dict, exes: set) -> bool:
    """Identity match against requested exes: child/app exe,
    AUMID fragment, or (unresolved frame host only) exact
    packaged-app title. Never the frame host itself, never a
    title on a known different process."""
    if not exes:
        return True
    app = window_app_exe(w)
    if app and app in exes:
        return True
    aumid = str(w.get("aumid") or "").lower()
    if aumid and any(
            AUMID_FRAGMENTS_BY_EXE.get(e, "\0") in aumid
            for e in exes):
        return True
    if str(w.get("exe") or "").lower() == FRAME_HOST_EXE \
            and not app:
        title = str(w.get("title") or "").strip().lower()
        for known_title, known_exes in UWP_TITLE_EXES.items():
            if (title == known_title
                    or title.startswith(known_title + " - ")
                    or title.startswith(known_title + " \u2013 ")) \
                    and known_exes & exes:
                return True
    return False


def _frame_child_pid(user32, hwnd, frame_pid: int) -> int:
    """Pid of the packaged app inside a frame-host window."""
    found = []
    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p,
                            ctypes.c_void_p)

    def cb(child, _lparam):
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(child, ctypes.byref(pid))
        if pid.value and int(pid.value) != frame_pid:
            found.append(int(pid.value))
            return False
        return True

    try:
        user32.EnumChildWindows(hwnd, CB(cb), 0)
    except Exception:
        return 0
    return found[0] if found else 0


def _aumid_of(kernel32, pid: int) -> str:
    if not pid:
        return ""
    try:
        h = kernel32.OpenProcess(0x1000, False, pid)
        if not h:
            return ""
        try:
            size = ctypes.c_ulong(0)
            kernel32.GetApplicationUserModelId(
                h, ctypes.byref(size), None)
            if not size.value:
                return ""
            buf = ctypes.create_unicode_buffer(size.value)
            if kernel32.GetApplicationUserModelId(
                    h, ctypes.byref(size), buf) == 0:
                return buf.value
            return ""
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        return ""


_TAB_SCAN_PRUNE_ROLES = {
    "document", "edit", "list", "listitem", "tree", "treeitem",
    "menu", "menubar", "menuitem", "toolbar", "titlebar",
    "statusbar", "scrollbar", "image"}

# Stale cannot-find modal wording, general over editors (the
# same family production dialog recovery recognises).  A
# save-changes prompt is a different modal and is kept as a
# captured text so callers can tell the two apart, but it is
# not itself a stale-file modal.
_STALE_MODAL_PHRASES = (
    "cannot find", "could not find", "can't find", "can not find",
    "couldn't find", "cannot locate", "could not locate",
    "unable to find", "unable to locate", "no such file",
    "file is missing", "does not exist", "doesn't exist",
    "no longer exists", "file not found", "cannot open",
    "could not open", "unable to open", "no longer available",
    "has been moved or deleted", "moved, renamed, or deleted",
    "check the spelling", "verify that the file exists")
_SAVE_MODAL_PHRASES = (
    "do you want to save", "save changes", "save your changes",
    "unsaved changes", "changes will be lost")
_DIALOG_TEXT_PHRASES = _STALE_MODAL_PHRASES + _SAVE_MODAL_PHRASES

# Editors whose tab/dialog UIA tree the harness reads.  A
# separate modal dialog window (Win32 dialog class) is read
# whatever process owns it: that is where a stale cannot-find
# modal can live instead of inside the editor window itself.
_EDITOR_EXES = {"notepad.exe", "wordpad.exe"}
_DIALOG_CLASS = "#32770"
_EDITOR_TITLE_SUFFIX = re.compile(
    r"[-\u2013\u2014]\s*(notepad|wordpad)\s*$", re.I)


def _norm_dialog_text(value) -> str:
    """Lowercase, unify apostrophes, collapse whitespace, so
    wording split or typeset differently still matches."""
    text = str(value or "").lower()
    for curly in ("\u2019", "\u2018", "\u02bc", "`"):
        text = text.replace(curly, "'")
    return re.sub(r"\s+", " ", text).strip()


def stale_modal_phrase(value) -> str:
    """The stale-file phrase in ``value``, or ""."""
    hay = _norm_dialog_text(value)
    for phrase in _STALE_MODAL_PHRASES:
        if phrase in hay:
            return phrase
    return ""


def editor_dialog_scan(win, cap: int = 250,
                       deadline: Optional[float] = None) -> dict:
    """Dialog-scan evidence from an editor/dialog window root
    via a bounded, pruned children() DFS.

    ``descendants()[:300]`` materialised the editor's whole
    UIA tree before the slice could apply -- on every harness
    poll, competing with JARVIS's own dialog scans for the
    same cross-process UIA calls.  Document/list/menu
    subtrees are never descended into (a phrase typed in the
    document body is not a modal); tab names and
    dialog-shaped text/buttons are kept.

    The result distinguishes the three facts the old
    (tabs, texts) pair collapsed into one empty list:
    a scan that ran to exhaustion and found no dialog text
    (``complete``), a scan that was truncated / timed out /
    hit unreadable controls (incomplete, reason-coded), and
    a scan that never really read a tree at all (no root
    children API, root read error, empty tree).  Only a
    complete scan with positive evidence a real tree was
    read (tabs, dialog texts, or several named controls)
    can prove modal absence; everything else is inconclusive
    and must stay UNVERIFIED.  Counts and reason codes only:
    no control names beyond tabs/dialog texts are retained.
    Pure over the control tree, so VM tests can drive it
    with fakes whose descendants() raises."""
    scan = {"tabs": [], "texts": [], "complete": False,
            "visited": 0, "named": 0, "pruned": 0,
            "errors": 0, "truncated": False,
            "deadline_exceeded": False, "reason": "not_started"}
    if cap is None or int(cap) <= 0:
        scan["reason"] = "invalid_cap"
        return scan
    children_fn = getattr(win, "children", None)
    if not callable(children_fn):
        scan["reason"] = "no_children_api"
        return scan
    try:
        # Reversed so pop() walks controls in document order;
        # sibling order is what makes a phrase split across
        # neighbouring text controls recognisable when joined.
        stack = list(reversed(list(children_fn())))
    except Exception:
        scan["errors"] = 1
        scan["reason"] = "root_children_error"
        return scan
    # Text/button names are also joined locally so a phrase
    # split across sibling controls is still recognised; the
    # joined string itself is never stored or logged.
    candidates: list[str] = []
    while stack:
        if scan["visited"] >= int(cap):
            scan["truncated"] = True
            break
        if deadline is not None and time.time() > deadline:
            scan["deadline_exceeded"] = True
            break
        ctrl = stack.pop()
        scan["visited"] += 1
        try:
            info = ctrl.element_info
            name = str(info.name or "").strip()
            role = str(info.control_type or "").lower()
        except Exception:
            scan["errors"] += 1
            continue
        if name:
            scan["named"] += 1
            if role in ("tabitem", "tab item"):
                scan["tabs"].append(name)
            elif role in ("text", "button"):
                candidates.append(name)
                if any(phrase in _norm_dialog_text(name)
                       for phrase in _DIALOG_TEXT_PHRASES):
                    scan["texts"].append(name)
        if role in _TAB_SCAN_PRUNE_ROLES or \
                role in ("tabitem", "tab item"):
            scan["pruned"] += 1
            continue
        child_fn = getattr(ctrl, "children", None)
        if not callable(child_fn):
            scan["errors"] += 1
            continue
        try:
            stack.extend(reversed(list(child_fn())))
        except Exception:
            scan["errors"] += 1
            continue
    if candidates:
        joined = " ".join(candidates)
        phrase = stale_modal_phrase(joined)
        if phrase and not any(
                stale_modal_phrase(t) for t in scan["texts"]):
            # Marker is the phrase alone, never the raw joined
            # control names (they can name a private path).
            scan["texts"].append(phrase)
    if scan["truncated"]:
        scan["reason"] = "cap_truncated"
    elif scan["deadline_exceeded"]:
        scan["reason"] = "deadline_exceeded"
    elif scan["errors"]:
        scan["reason"] = "control_errors"
    elif scan["visited"] == 0:
        scan["reason"] = "empty_tree"
    else:
        scan["complete"] = True
        scan["reason"] = "complete"
    return scan


def dialog_scan_conclusive(scan) -> bool:
    """A scan proves modal absence only when it exhausted a
    real tree without error/truncation.  Field values are
    re-validated here rather than trusting a stored flag: a
    ``complete`` scan that visited nothing, or saw no tabs,
    dialog texts or named controls, read no usable tree and
    is inconclusive, however it is labelled."""
    if not isinstance(scan, dict):
        return False
    if not scan.get("complete"):
        return False
    if scan.get("truncated") or scan.get("deadline_exceeded"):
        return False
    try:
        if int(scan.get("errors") or 0) != 0:
            return False
        visited = int(scan.get("visited") or 0)
        named = int(scan.get("named") or 0)
    except (TypeError, ValueError):
        return False
    if visited <= 0:
        return False
    return bool(scan.get("tabs") or scan.get("texts")
                or named >= 2)


def tabs_texts_from_root(win, cap: int = 250,
                         deadline: Optional[float] = None):
    """(tab names, dialog-ish texts); see editor_dialog_scan
    for the evidence-carrying form."""
    scan = editor_dialog_scan(win, cap=cap, deadline=deadline)
    return scan["tabs"], scan["texts"]


def _editor_dialog_scan_hwnd(hwnd: int,
                             timeout_s: float = 0.8) -> dict:
    """editor_dialog_scan for a window handle via pywinauto
    when present (it is, on the JARVIS PC).  Any failure to
    even reach the tree is an incomplete scan with a reason
    code, never an empty-but-complete one.  Bounded:
    handle-targeted window, pruned DFS, short deadline --
    never a whole-tree descendants() walk."""
    try:
        from pywinauto import Desktop
        win = Desktop(backend="uia").window(handle=hwnd)
        return editor_dialog_scan(
            win, deadline=time.time() + max(0.05, timeout_s))
    except Exception:
        return {"tabs": [], "texts": [], "complete": False,
                "visited": 0, "named": 0, "pruned": 0,
                "errors": 1, "truncated": False,
                "deadline_exceeded": False,
                "reason": "scanner_unavailable"}


def _editor_tabs_texts(hwnd: int):
    """(tab names, dialog-ish texts) for an editor window;
    ([], []) when the scan could not read the tree.  Tab-level
    identity is what makes close+reopen attributable when the
    window itself is reused (T10)."""
    scan = _editor_dialog_scan_hwnd(hwnd)
    return scan["tabs"], scan["texts"]


def dialog_scan_relevant(w: dict) -> bool:
    """Whether a window record is a surface a stale file
    modal could be sitting on, and so must be conclusively
    scanned before modal absence can pass: a known editor, a
    Win32 dialog-class window of any owner, an editor whose
    packaged-app identity did not resolve (frame host / no
    exe, editor name as the title suffix), or a record that
    already carries scan/tab/text evidence.  A known other
    process (a browser tab titled "... - Notepad") is not an
    editor surface and is never scanned for tab names."""
    if not isinstance(w, dict):
        return False
    if any(key in w for key in ("dialog_scan", "tabs", "texts")):
        return True
    if str(w.get("class_name") or "") == _DIALOG_CLASS:
        return True
    if window_app_exe(w) in _EDITOR_EXES:
        return True
    exe = str(w.get("exe") or "").lower()
    if exe in ("", FRAME_HOST_EXE) and not window_app_exe(w) \
            and _EDITOR_TITLE_SUFFIX.search(
                str(w.get("title") or "")):
        return True
    return False


def refresh_dialog_scans(wins, timeout_s: float = 2.5,
                         scanner=None) -> list[dict]:
    """Re-scan every relevant window in place with a longer
    deadline than the polling enumeration uses, replacing
    tabs/texts/dialog_scan with the fresh evidence.  A
    scanner failure becomes an incomplete scan, never a
    silently empty one; relevant windows without a handle
    stay unscanned and therefore inconclusive.  Non-editor
    windows are untouched."""
    scan_fn = scanner or _editor_dialog_scan_hwnd
    for w in wins or []:
        if not dialog_scan_relevant(w):
            continue
        if dialog_scan_conclusive(w.get("dialog_scan")):
            continue  # never downgrade conclusive evidence
        hwnd = w.get("hwnd")
        if not hwnd:
            continue
        try:
            scan = scan_fn(int(hwnd), timeout_s)
        except Exception:
            scan = {"tabs": [], "texts": [], "complete": False,
                    "visited": 0, "named": 0, "pruned": 0,
                    "errors": 1, "truncated": False,
                    "deadline_exceeded": False,
                    "reason": "scanner_error"}
        if not isinstance(scan, dict):
            scan = {"tabs": [], "texts": [], "complete": False,
                    "visited": 0, "named": 0, "pruned": 0,
                    "errors": 1, "truncated": False,
                    "deadline_exceeded": False,
                    "reason": "scanner_bad_result"}
        w["tabs"] = list(scan.get("tabs") or [])
        w["texts"] = list(scan.get("texts") or [])
        w["dialog_scan"] = scan
    return wins


def windows(exe_cache: Optional[dict] = None,
            privacy: bool = False) -> list[dict]:
    """Visible top-level windows: title, pid, exe basename, rect.
    exe_cache (pid -> exe) avoids an OpenProcess per window on every
    poll during a command; callers that poll pass a shared cache.

    ``privacy=True`` is the evidence-screenshot enumeration and must
    be complete or visibly incomplete, never silently partial:
    untitled body-sized windows are included (an untitled window can
    still show a private body), rect/title read failures are recorded
    as such instead of as empty/zero values, cloaked (not actually
    displayed) UWP windows are marked, and a per-window failure adds
    an ``enumeration_error`` sentinel that makes the redaction plan
    withhold the shot.  Ordinary callers keep the titled-only list
    their attribution checks were built on."""
    if os.name != "nt":
        return []
    out: list[dict] = []
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        try:
            dwm = ctypes.windll.dwmapi.DwmGetWindowAttribute
            dwm.argtypes = [ctypes.c_void_p, ctypes.c_ulong,
                            ctypes.c_void_p, ctypes.c_ulong]
            dwm.restype = ctypes.c_long
        except Exception:
            pass

        class RECT(ctypes.Structure):
            _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                        ("r", ctypes.c_long), ("b", ctypes.c_long)]

        def exe_of(pid: int) -> str:
            if exe_cache is not None and pid in exe_cache:
                return exe_cache[pid]
            exe = _exe_of(pid)
            if exe_cache is not None and exe:
                exe_cache[pid] = exe
            return exe

        def _exe_of(pid: int) -> str:
            try:
                h = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED
                if not h:
                    return ""
                buf = ctypes.create_unicode_buffer(1024)
                size = ctypes.c_ulong(1024)
                ok = kernel32.QueryFullProcessImageNameW(
                    h, 0, buf, ctypes.byref(size))
                kernel32.CloseHandle(h)
                return Path(buf.value).name.lower() if ok else ""
            except Exception:
                return ""

        CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p,
                                ctypes.c_void_p)

        def cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                class_buf = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, class_buf, 256)
                n = user32.GetWindowTextLengthW(hwnd)
                if n == 0 and not privacy and \
                        class_buf.value != _DIALOG_CLASS:
                    # Untitled windows are skipped, except modal
                    # dialog-class windows: an untitled stale
                    # cannot-find modal is exactly the evidence
                    # a titled-only list would silently miss.
                    return True
                buf = ctypes.create_unicode_buffer(n + 1)
                copied = user32.GetWindowTextW(hwnd, buf, n + 1) \
                    if n else 0
                title_unknown = bool(n and not copied)
                pid = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                rect = RECT()
                rect_ok = bool(user32.GetWindowRect(
                    hwnd, ctypes.byref(rect)))
                exe = exe_of(int(pid.value))
                if privacy and n == 0 and rect_ok and \
                        class_buf.value != _DIALOG_CLASS and \
                        (rect.r - rect.l < 200
                         or rect.b - rect.t < 120):
                    # Untitled helper/tooltip-sized window: too
                    # small to hold a readable private body.
                    # Body-sized untitled windows stay in and are
                    # classified (unknown body -> redacted), and
                    # so do dialog-class windows of any size: a
                    # small modal can still show a private path.
                    return True
                cloaked = None
                try:
                    flag = ctypes.c_int(0)
                    # DWMWA_CLOAKED = 14: visible flag set but not
                    # actually displayed (background UWP apps).
                    if ctypes.windll.dwmapi.DwmGetWindowAttribute(
                            hwnd, 14, ctypes.byref(flag),
                            ctypes.sizeof(flag)) == 0:
                        cloaked = bool(flag.value)
                except Exception:
                    cloaked = None
                try:
                    # GWL_EXSTYLE=-20, WS_EX_TRANSPARENT=0x20:
                    # click-through overlays show what is under
                    # them, so they occlude nothing.
                    exstyle = user32.GetWindowLongW(hwnd, -20)
                    transparent = bool(exstyle & 0x20)
                    # WS_EX_TOPMOST=0x8: topmost band sits
                    # above the foreground window; the
                    # redaction plan needs this to tell a
                    # neighbour genuinely over the exact
                    # foreground editor from a stale
                    # enumeration order.
                    topmost = bool(exstyle & 0x8)
                except Exception:
                    transparent = False
                    topmost = False
                record = {"title": buf.value,
                          "pid": int(pid.value), "exe": exe,
                          "hwnd": int(hwnd), "z": len(out),
                          "transparent": transparent,
                          "topmost": topmost,
                          "foreground": bool(
                              user32.GetForegroundWindow() == hwnd),
                          "rect": ([rect.l, rect.t, rect.r, rect.b]
                                   if rect_ok else None),
                          "minimized": bool(user32.IsIconic(hwnd)),
                          "class_name": class_buf.value,
                          "cloaked": cloaked,
                          "title_unknown": title_unknown}
                if exe == FRAME_HOST_EXE:
                    # UWP identity lives in the child window.
                    # Enrichment only: a failure here leaves the
                    # record identity-unresolved (classified
                    # conservatively), never an enumeration
                    # sentinel that withholds every shot.
                    try:
                        child_pid = _frame_child_pid(
                            user32, hwnd, int(pid.value))
                        if child_pid:
                            record["child_pid"] = child_pid
                            record["child_exe"] = exe_of(child_pid)
                            record["app_exe"] = \
                                record["child_exe"]
                            record["aumid"] = _aumid_of(
                                kernel32, child_pid)
                    except Exception:
                        pass
                # Dialog-scan evidence is recorded even when
                # empty: "scanned conclusively, no dialog text"
                # and "never scanned" must not collapse into
                # the same missing keys (that collapse is what
                # left no_stale_file_modal UNVERIFIED on a
                # visually clean reopen).  Privacy enumeration
                # keeps the narrower editor-only trigger its
                # redaction plan needs; ordinary enumeration
                # also scans dialog-class windows and editors
                # whose packaged identity did not resolve.
                if (window_app_exe(record) in _EDITOR_EXES
                        if privacy
                        else dialog_scan_relevant(record)):
                    # Dialog-scan evidence is enrichment for
                    # modal checks; its failure is an incomplete
                    # scan, not a window that could not be read
                    # for privacy.  On a crowded desktop one
                    # editor scan throwing must not withhold
                    # the evidence shot for every task.
                    try:
                        scan = _editor_dialog_scan_hwnd(int(hwnd))
                    except Exception:
                        scan = {"tabs": [], "texts": [],
                                "complete": False, "visited": 0,
                                "named": 0, "pruned": 0,
                                "errors": 1, "truncated": False,
                                "deadline_exceeded": False,
                                "reason": "scanner_error"}
                    record["tabs"] = scan["tabs"]
                    record["texts"] = scan["texts"]
                    record["dialog_scan"] = scan
                out.append(record)
            except Exception:
                if privacy:
                    # A window we failed to read might be the
                    # private one; the plan must withhold, not
                    # assume the rest of the desktop is safe.
                    out.append({"title": "", "pid": 0, "exe": "",
                                "hwnd": 0, "foreground": False,
                                "rect": None, "minimized": False,
                                "enumeration_error": True})
            return True

        if not user32.EnumWindows(CB(cb), 0):
            # Enumeration itself failed: a partial list presented
            # as complete is exactly the fail-open shape.  Empty
            # makes attribution UNVERIFIED and privacy withhold.
            return []
    except Exception:
        return []
    return out


def foreground_record(exe_cache: Optional[dict] = None
                      ) -> Optional[dict]:
    """Lightweight record of the current foreground window
    (hwnd/title/exe/identity), or None off Windows / on
    failure.  Cheap enough to poll at ~15Hz during a command,
    unlike the full enumeration with dialog scans: transient
    foreground states (each app of a multi-open, foreground
    only until the next arrives) are exactly what the slow
    poll misses."""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        if n:
            user32.GetWindowTextW(hwnd, buf, n + 1)
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buf, 256)

        def exe_of(p):
            if exe_cache is not None and p in exe_cache:
                return exe_cache[p]
            exe = ""
            try:
                h = kernel32.OpenProcess(0x1000, False, p)
                if h:
                    path_buf = ctypes.create_unicode_buffer(1024)
                    size = ctypes.c_ulong(1024)
                    if kernel32.QueryFullProcessImageNameW(
                            h, 0, path_buf, ctypes.byref(size)):
                        exe = Path(path_buf.value).name.lower()
                    kernel32.CloseHandle(h)
            except Exception:
                exe = ""
            if exe_cache is not None and exe:
                exe_cache[p] = exe
            return exe

        record = {"title": buf.value, "pid": int(pid.value),
                  "exe": exe_of(int(pid.value)),
                  "hwnd": int(hwnd), "z": 0,
                  "foreground": True, "rect": None,
                  "minimized": bool(user32.IsIconic(hwnd)),
                  "class_name": class_buf.value,
                  "cloaked": None, "title_unknown": False}
        if record["exe"] == FRAME_HOST_EXE:
            try:
                child_pid = _frame_child_pid(
                    user32, hwnd, int(pid.value))
                if child_pid:
                    record["child_pid"] = child_pid
                    record["child_exe"] = exe_of(child_pid)
                    record["app_exe"] = record["child_exe"]
                    record["aumid"] = _aumid_of(
                        kernel32, child_pid)
            except Exception:
                pass
        return record
    except Exception:
        return None


def choose_neutral_window(wins, target_exes):
    """An existing non-target window to foreground as a
    preflight baseline, or None.  Establishing a neutral
    foreground before a multi-open command makes every
    requested app's foreground transition attributable --
    including an app that happened to be foreground already
    -- without closing or minimising anything the user has
    open.  Shell/own/dialog/minimised/cloaked windows and
    the targets themselves are never chosen; the largest
    remaining window is the most stable baseline."""
    exes = {e.strip().lower()
            for e in str(target_exes or "").split(",")
            if e.strip()}
    best, best_area = None, -1
    for win in wins or []:
        if not isinstance(win, dict):
            continue
        if win.get("minimized") or win.get("cloaked") or \
                win.get("enumeration_error") or \
                not win.get("hwnd"):
            continue
        if str(win.get("class_name") or "") == _DIALOG_CLASS:
            continue
        if _window_category(win) in ("shell", "own",
                                     "credential"):
            continue
        if exes and window_matches_exes(win, exes):
            continue
        rect = _valid_rect(win.get("rect"))
        area = _rect_area(rect) if rect else 0
        if area > best_area:
            best, best_area = win, area
    return best


def find_window(title_re: str = "", exe: str = "",
                wins: Optional[list[dict]] = None) -> Optional[dict]:
    exes = {e.strip().lower() for e in exe.split(",") if e.strip()}
    for w in (wins if wins is not None else windows()):
        if str(w.get("class_name") or "") == _DIALOG_CLASS:
            continue  # a modal dialog is not the app surface
        if exes and not window_matches_exes(w, exes):
            continue
        if title_re and not re.search(title_re, w.get("title", ""), re.I):
            continue
        return w
    return None


def wait_window(title_re: str = "", exe: str = "",
                timeout: float = 20) -> Optional[dict]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        w = find_window(title_re, exe)
        if w:
            return w
        time.sleep(0.5)
    return find_window(title_re, exe)


# --------------------------------------------------------------------------
# Baseline / delta attribution (pure over snapshots; unit-tested in VM)
#
# Every core end-state check must be a delta from a pre-command
# baseline. A matching window/song/file/value that already existed
# unchanged is stale evidence: the check returns ok=None
# (UNVERIFIED), never True. Renamed windows are handled by matching
# on exe first (title_re="" means any title for that exe).
# --------------------------------------------------------------------------
def win_key(w: dict):
    """Stable window identity across snapshots: hwnd, else exe+pid."""
    if w.get("hwnd"):
        return ("hwnd", w["hwnd"])
    return ("pid", (w.get("exe", "").lower(), w.get("pid")))


def match_windows(wins: list[dict], title_re: str = "",
                  exe: str = "") -> list[dict]:
    exes = {e.strip().lower() for e in exe.split(",") if e.strip()}
    out = []
    for w in wins or []:
        if str(w.get("class_name") or "") == _DIALOG_CLASS:
            # Enumeration now includes untitled modal dialogs
            # as dialog-scan evidence; a modal must never count
            # as the app surface a delta check is looking for.
            continue
        if exes and not window_matches_exes(w, exes):
            continue
        if title_re and not re.search(title_re, w.get("title", ""), re.I):
            continue
        out.append(w)
    return out


def window_transitions(before: list[dict],
                       after: list[dict]) -> list[dict]:
    """Window events between two snapshots: new / closed / retitled /
    became_foreground, each carrying the after (or before) window."""
    b = {win_key(w): w for w in before or []}
    a = {win_key(w): w for w in after or []}
    events = []
    for k, w in a.items():
        if k not in b:
            events.append({"kind": "new", "window": w})
            continue
        old = b[k]
        if old.get("title") != w.get("title"):
            events.append({"kind": "retitled", "window": w,
                           "old_title": old.get("title", "")})
        if w.get("foreground") and not old.get("foreground"):
            events.append({"kind": "became_foreground", "window": w})
        # Z-order delta: a pre-existing window raised from deep
        # in the stack to (near) the top during the command was
        # brought forward, even if the foreground flag itself
        # was never sampled on it (multi-open: each app is
        # foreground only until the next one arrives, and a
        # slow enumeration poll can miss the transient).  The
        # thresholds are strict -- a window merely drifting up
        # one place as another closes is not a bring-forward.
        old_z, new_z = old.get("z"), w.get("z")
        if isinstance(old_z, int) and isinstance(new_z, int) \
                and old_z >= 4 and new_z <= 2 \
                and old_z - new_z >= 3:
            events.append({"kind": "z_order_raised",
                           "window": w,
                           "old_z": old_z, "new_z": new_z})
        # Tab-level identity: a reused editor window whose tab
        # set changed is a real close/open delta even though the
        # hwnd never changed (close+reopen, T10).
        old_tabs = set(old.get("tabs") or [])
        new_tabs = set(w.get("tabs") or [])
        for tab in sorted(old_tabs - new_tabs):
            events.append({"kind": "tab_closed", "window": w,
                           "tab": tab})
        for tab in sorted(new_tabs - old_tabs):
            events.append({"kind": "tab_opened", "window": w,
                           "tab": tab})
    for k, w in b.items():
        if k not in a:
            events.append({"kind": "closed", "window": w})
    return events


def _attribution(before, after, events, title_re, exe, mode):
    """(attributable_match or None, stale_match or None, how).
    mode="any": new window, retitle-to-match, or foreground
    transition to a matching window all attribute the end state.
    mode="title_or_new": foreground alone does not (search/content
    tasks: focusing a pre-existing matching tab proves nothing)."""
    after_match = match_windows(after, title_re, exe)
    if not after_match:
        return None, None, "no matching window at end"
    before_by_key = {win_key(w): w for w in before or []}
    seen = list(events or []) + window_transitions(before, after)
    for w in after_match:
        old = before_by_key.get(win_key(w))
        if old is None:
            return w, None, "new window"
        if not match_windows([old], title_re, exe):
            return w, None, "window retitled to match"
    for ev in seen:
        w = ev.get("window") or {}
        if ev.get("kind") in ("new", "retitled") and \
                match_windows([w], title_re, exe):
            return w, None, f"matching title appeared during task ({ev['kind']})"
    if mode == "any":
        for ev in seen:
            w = ev.get("window") or {}
            if ev.get("kind") == "became_foreground" and \
                    match_windows([w], title_re, exe):
                return w, None, "matching window brought to foreground"
            if ev.get("kind") == "z_order_raised" and \
                    match_windows([w], title_re, exe):
                return w, None, (
                    "matching window raised in z-order during "
                    f"command (z {ev.get('old_z')}->"
                    f"{ev.get('new_z')})")
        for w in after_match:
            old = before_by_key.get(win_key(w))
            if w.get("foreground") and old is not None and \
                    not old.get("foreground"):
                return w, None, "matching window brought to foreground"
            if old is not None and \
                    isinstance(old.get("z"), int) and \
                    isinstance(w.get("z"), int) and \
                    old["z"] >= 4 and w["z"] <= 2 and \
                    old["z"] - w["z"] >= 3:
                return w, None, (
                    "matching window raised in z-order "
                    f"(z {old['z']}->{w['z']})")
    return None, after_match[0], "matching window pre-existed unchanged"


def delta_window_check(name: str, before: list[dict],
                       after: list[dict], title_re: str = "",
                       exe: str = "", events: Optional[list] = None,
                       mode: str = "any", required: bool = True):
    """Core window check with baseline attribution. True only on a
    delta; False if no matching window; None if only stale."""
    hit, stale, how = _attribution(before, after, events,
                                   title_re, exe, mode)
    if hit is not None:
        return Check(name, True,
                     f"{how}: exe={window_app_exe(hit) or hit.get('exe')} "
                     f"title={hit.get('title')!r} "
                     f"foreground={hit.get('foreground')}",
                     required=required)
    if stale is not None:
        return Check(name, None,
                     f"stale/pre-existing, no attributable delta: "
                     f"exe={window_app_exe(stale) or stale.get('exe')} "
                     f"title={stale.get('title')!r} already present "
                     f"before the command ({how})",
                     required=required)
    titles = [w.get("title") for w in (after or [])][:12]
    return Check(name, False,
                 f"no visible window exe={exe!r} title~/{title_re}/; "
                 f"titles={titles}", required=required)


def reopened_window_check(name: str, before, after, title_re: str = "",
                          exe: str = "", events: Optional[list] = None,
                          required: bool = True):
    """Close-and-reopen proof: matching window/tab present at end
    AND the close was observed -- a new matching hwnd, a matching
    hwnd closed, the matching tab closed in a reused window, or
    the window title retitling away from the file and back.
    Foreground alone proves nothing, and a tab/window that simply
    stayed open the whole time is UNVERIFIED, never a pass."""
    after_match = match_windows(after, title_re, exe)
    # Tab presence can prove the end state even when the window
    # title shows a different (active) tab.
    tab_present = any(
        title_re and re.search(title_re, tab, re.I)
        for w in after or [] for tab in (w.get("tabs") or []))
    if not after_match and not tab_present:
        return Check(name, False, "no matching window after reopen",
                     required=required)
    before_keys = {win_key(w) for w in before or []}
    if any(win_key(w) not in before_keys for w in after_match):
        return Check(name, True, "new matching window hwnd after reopen",
                     required=required)
    for ev in events or []:
        kind = ev.get("kind")
        win = ev.get("window") or {}
        if kind == "closed" and match_windows([win], title_re, exe):
            return Check(name, True,
                         "matching window observed closed, then "
                         "present again", required=required)
        if kind == "tab_closed" and title_re and re.search(
                title_re, str(ev.get("tab") or ""), re.I):
            return Check(name, True,
                         "matching tab observed closed in reused "
                         "window, then present again",
                         required=required)
        if kind == "retitled" and title_re:
            old_title = str(ev.get("old_title") or "")
            new_title = str(win.get("title") or "")
            if re.search(title_re, old_title, re.I) and \
                    not re.search(title_re, new_title, re.I):
                return Check(name, True,
                             "window title left the file (tab "
                             "closed) and the file is present "
                             "again at end", required=required)
    # Baseline-vs-end tab delta without intermediate events: the
    # matching tab is in a different window than before.
    def _tab_windows(wins):
        return {win_key(w) for w in wins or []
                for tab in (w.get("tabs") or [])
                if title_re and re.search(title_re, tab, re.I)}
    before_tab_wins = _tab_windows(before)
    after_tab_wins = _tab_windows(after)
    if after_tab_wins and before_tab_wins and \
            after_tab_wins != before_tab_wins:
        return Check(name, True,
                     "matching tab moved to a different window "
                     "(close+reopen)", required=required)
    return Check(name, None,
                 "matching window/tab never observed closed or "
                 "replaced; close+reopen unattributable",
                 required=required)


def ocr_modal_evidence(text, anchors=(), min_anchors: int = 1,
                       min_length: int = 30) -> dict:
    """OCR evidence about modal absence, from a redacted
    evidence shot.  OCR absence is only conclusive when the
    OCR demonstrably read the declared surface: enough text,
    and the caller's anchor terms (file name, token, app
    name) actually recognised.  Empty/unavailable OCR, or
    OCR that read something else entirely, proves nothing
    about a modal.  A stale phrase plus a dialog button word
    is modal-shaped; a phrase alone could be document body
    text and stays inconclusive rather than a false fail.
    Only counts, the matched phrase and a hash are retained;
    the OCR text itself (which can contain private content)
    is never logged."""
    ev = {"available": text is not None, "length": 0,
          "sha256": "", "anchors_found": 0,
          "min_anchors": max(1, int(min_anchors or 1)),
          "stale_phrase": "", "dialog_shape": False,
          "conclusive_absence": False}
    if text is None:
        return ev
    raw = str(text)
    ev["length"] = len(raw)
    ev["sha256"] = hashlib.sha256(
        raw.encode("utf-8", "replace")).hexdigest()[:12]
    hay = _norm_dialog_text(raw)
    ev["anchors_found"] = sum(
        1 for anchor in anchors or []
        if anchor and _norm_dialog_text(anchor) in hay)
    ev["stale_phrase"] = stale_modal_phrase(raw)
    buttons = set(re.findall(r"[a-z']+", hay))
    ev["dialog_shape"] = bool(
        ev["stale_phrase"] and buttons & {
            "ok", "okay", "close", "cancel", "yes", "no"})
    ev["conclusive_absence"] = bool(
        not ev["stale_phrase"]
        and ev["length"] >= max(1, int(min_length or 1))
        and ev["anchors_found"] >= ev["min_anchors"])
    return ev


def stale_modal_check(name: str, wins, required: bool = True,
                      ocr: Optional[dict] = None,
                      ocr_covers_relevant: bool = False):
    """No stale cannot-find modal left over the reopened file.

    Pass requires conclusive evidence of absence, one of:
    every relevant editor/dialog window conclusively scanned
    (editor_dialog_scan exhausted a real tree, no stale
    text), or anchored OCR of the redacted shot that
    demonstrably read the declared surface and saw no stale
    phrase, with the caller asserting the OCR frame covered
    every inconclusive relevant surface unredacted
    (``ocr_covers_relevant``; a separate dialog window or a
    second editor can be blacked out by privacy redaction,
    so OCR of the declared surface alone proves nothing
    about them).  Anything else -- no relevant window, a relevant
    window never scanned, a truncated/timed-out/errored or
    empty-tree scan, legacy tab-only records, unanchored or
    unavailable OCR -- is UNVERIFIED, never a pass: absence
    of captured dialog texts is not evidence of absence
    unless the scan that captured none is itself proven
    complete.  A stale text found by UIA, or a modal-shaped
    OCR read, fails even if the other channel is clean (the
    channels cover different surfaces: in-window tree vs a
    separate dialog window).  Evidence is counts, reason
    codes, phrases and hashes only; dialog texts and tab
    names can name private files and are never logged."""
    relevant = [w for w in wins or []
                if dialog_scan_relevant(w)]
    bad = []
    for w in relevant:
        for text in w.get("texts") or []:
            phrase = stale_modal_phrase(text)
            if phrase:
                bad.append((phrase, text))
    ocr = ocr if isinstance(ocr, dict) else {}
    scan_reasons = sorted({
        str((w.get("dialog_scan") or {}).get("reason")
            or "unscanned") for w in relevant})
    conclusive = 0
    inconsistent = 0
    for w in relevant:
        scan = w.get("dialog_scan")
        if not dialog_scan_conclusive(scan):
            continue
        # Record and scan must agree on what was captured; a
        # mismatch means the evidence was assembled from
        # different moments and proves neither.
        if list(w.get("texts") or []) != \
                list(scan.get("texts") or []) or \
                list(w.get("tabs") or []) != \
                list(scan.get("tabs") or []):
            inconsistent += 1
            continue
        conclusive += 1
    visited = sum(
        int((w.get("dialog_scan") or {}).get("visited") or 0)
        for w in relevant
        if isinstance(w.get("dialog_scan"), dict))
    evidence = (
        f"relevant_windows={len(relevant)} "
        f"conclusive_scans={conclusive} visited={visited} "
        f"scan_reasons={scan_reasons} "
        f"inconsistent={inconsistent} "
        f"ocr_available={bool(ocr.get('available'))} "
        f"ocr_len={int(ocr.get('length') or 0)} "
        f"ocr_anchors={int(ocr.get('anchors_found') or 0)}/"
        f"{int(ocr.get('min_anchors') or 1)} "
        f"ocr_sha256={ocr.get('sha256') or '-'}")
    if bad:
        phrase, text = bad[0]
        digest = hashlib.sha256(
            str(text).encode("utf-8", "replace")
        ).hexdigest()[:12]
        return Check(
            name, False,
            f"stale file modal still showing: phrase={phrase!r} "
            f"text_len={len(str(text))} text_sha256={digest} "
            f"count={len(bad)}; {evidence}",
            required=required)
    if ocr.get("dialog_shape"):
        return Check(
            name, False,
            f"modal-shaped OCR read of redacted shot: "
            f"phrase={ocr.get('stale_phrase')!r}; {evidence}",
            required=required)
    if relevant and conclusive == len(relevant):
        return Check(
            name, True,
            f"no stale cannot-find modal: every relevant "
            f"window conclusively scanned, no stale dialog "
            f"text; {evidence}", required=required)
    dialog_unproven = any(
        str(w.get("class_name") or "") == _DIALOG_CLASS
        and not dialog_scan_conclusive(w.get("dialog_scan"))
        for w in relevant)
    if ocr.get("conclusive_absence") and \
            not ocr.get("stale_phrase") and \
            ocr_covers_relevant and not dialog_unproven:
        return Check(
            name, True,
            f"no stale cannot-find modal: anchored OCR of "
            f"redacted shot read the declared surface with no "
            f"stale phrase (UIA scan inconclusive); {evidence}",
            required=required)
    if ocr.get("stale_phrase"):
        return Check(
            name, None,
            f"stale phrase in OCR without dialog shape; could "
            f"be document body, modal absence unverified; "
            f"{evidence}", required=required)
    return Check(
        name, None,
        f"modal absence unverified: no conclusive dialog "
        f"scan and no conclusive anchored OCR; {evidence}",
        required=required)


def scalar_delta_check(name: str, before, after, target: float,
                       tol: float, unit: str = "",
                       required: bool = True):
    """Value-at-target with attribution: already-at-target before
    the command is stale (None), not a pass."""
    if after is None:
        return Check(name, None, f"value unavailable (target={target}{unit})",
                     required=required)
    if abs(after - target) > tol:
        return Check(name, False,
                     f"before={before} target={target}{unit} after={after}",
                     required=required)
    if before is not None and abs(before - target) <= tol:
        return Check(name, None,
                     f"already at target before command "
                     f"(before={before} target={target}{unit}); "
                     f"setting it is unattributable",
                     required=required)
    return Check(name, True,
                 f"before={before} target={target}{unit} after={after}",
                 required=required)


def file_state(path: Path) -> dict:
    try:
        if not path.exists():
            return {"exists": False}
        body = path.read_bytes()
        return {"exists": True, "size": len(body),
                "mtime": path.stat().st_mtime,
                "sha256": hashlib.sha256(body).hexdigest(),
                "text": body.decode("utf-8", "replace")}
    except Exception as e:
        return {"exists": False, "error": type(e).__name__}


def file_delta_check(name: str, before: dict, after: dict,
                     contains: str = "", required: bool = True):
    """File content with attribution: identical pre-existing file
    (same hash) is stale; created or changed-to-match passes."""
    if not after.get("exists"):
        return Check(name, False, "file missing at end",
                     required=required)
    text = after.get("text", "")
    ok = (contains in text) if contains else bool(text.strip())
    if not ok:
        return Check(name, False,
                     f"bytes={after.get('size')} contains={contains!r} "
                     f"head={text[:200]!r}", required=required)
    if before.get("exists") and \
            before.get("sha256") == after.get("sha256"):
        return Check(name, None,
                     "file already existed byte-identical before "
                     "the command; creation unattributable",
                     required=required)
    how = "created" if not before.get("exists") else "changed"
    return Check(name, True,
                 f"file {how} during task bytes={after.get('size')} "
                 f"contains={contains!r}", required=required)


def _gsmtc_usable(st) -> bool:
    return bool(st) and not st.get("error")


def _finite_media_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def media_playing_delta_check(name: str, before, after,
                              title_sub: str, artist_sub: str = "",
                              required: bool = True):
    """Specific track playing, attributed: already-playing the same
    track with position simply continuing is stale (None); a
    transition into it, unpause, or position restart attributes."""
    if not _gsmtc_usable(after):
        return Check(name, None, f"GSMTC unavailable: {after}",
                     required=required)
    def matches(st):
        if not st:
            return False
        title = str(st.get("title", "")).strip().lower()
        artist = str(st.get("artist", "")).strip().lower()
        # Episode/show shape is never the track: combined
        # "<title> by <artist>" title field with empty artist
        # (show in the album field), non-music playback type,
        # or long-form with no artist field.
        if artist_sub and title == \
                f"{title_sub.lower()} by {artist_sub.lower()}":
            return False
        if not artist and " by " in title:
            return False
        ptype = str(st.get("playback_type", "") or "").lower()
        if ptype and ptype not in ("music", "unknown", "audio"):
            return False
        duration = _finite_media_number(st.get("duration_s"))
        if duration is not None and duration >= 900 \
                and not artist:
            return False
        # Exact base identity, not substring: "Love" must not
        # pass on a longer title, a sped-up/cover version must
        # not pass on the genuine title, and a tribute artist
        # whose name merely contains the artist must not pass.
        if media_base_title(title, artist) != \
                media_base_title(title_sub, artist_sub):
            return False
        title_words = set(_media_words(title))
        want_words = set(_media_words(title_sub))
        version_words = {
            "sped", "slowed", "nightcore", "karaoke",
            "instrumental", "remix", "cover", "acapella",
            "mashup", "bootleg", "tribute"}
        if (title_words & version_words) - want_words:
            return False
        if artist_sub and _media_words(artist) != \
                _media_words(artist_sub):
            return False
        return True
    if not (matches(after) and after.get("playing")):
        return Check(name, False,
                     f"after={after} want title~{title_sub!r} playing",
                     required=required)
    if _gsmtc_usable(before) and matches(before) and \
            before.get("playing"):
        bp = _finite_media_number(before.get("position_s"))
        ap = _finite_media_number(after.get("position_s"))
        if bp is not None and ap is not None and ap < bp - 5:
            return Check(name, True,
                         f"track restarted (pos {bp}->{ap})",
                         required=required)
        return Check(name, None,
                     f"already playing {title_sub!r} before command "
                     f"and position continued ({bp}->{ap}); "
                     f"unattributable", required=required)
    return Check(name, True,
                 f"before={before} after title={after.get('title')!r} "
                 f"playing", required=required)


def _media_words(value) -> list:
    import unicodedata
    folded = unicodedata.normalize(
        "NFKD", str(value or ""))
    kept, last_base = [], ""
    for char in folded:
        if unicodedata.combining(char):
            if last_base and last_base.isascii() \
                    and last_base.isalpha():
                continue
            kept.append(char)
            continue
        kept.append(char)
        if char.isalnum():
            last_base = char
    words, current = [], []
    for char in "".join(kept).casefold():
        if unicodedata.category(char)[0] in ("L", "M", "N"):
            current.append(char)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def media_identity_reject_reason(state, before=None) -> str:
    """Why a GSMTC state is not a real track identity (ad /
    promo / episode / placeholder insertion), or "".

    Identity, not one app's wording: a placeholder title with
    no title words at all (a dash/bullet the player reports
    while an advertisement plays) is not a track when it is
    short or artist-less/app-branded; explicit advertisement/
    sponsored wording in title, subtitle or album names the
    insertion whatever brand sits in the artist field; promo
    phrasing counts with an app/absent artist; episode shape
    (non-music type, podcast/episode metadata, combined
    title with empty artist, long-form artist-less) is not
    a track.  A real short interlude with a real title and
    artist, and a symbol-titled long track by a real artist,
    are not rejected."""
    if not _gsmtc_usable(state):
        return "no usable media session"
    title = str(state.get("title") or "").strip()
    if not title:
        return "no title reported"
    title_words = _media_words(title)
    artist = str(state.get("artist") or "").strip()
    artist_words = _media_words(artist)
    source_words = [w for w in _media_words(
        str(state.get("source") or "").replace(".", " "))
        if w not in ("exe", "app", "desktop", "windows",
                     "microsoft", "com", "org")]
    artist_is_app = bool(artist_words) and bool(source_words) \
        and (set(artist_words) <= set(source_words)
             or set(source_words) <= set(artist_words))
    duration = _finite_media_number(state.get("duration_s"))
    short = duration is not None and 0 < duration <= 90
    if not title_words:
        if short or not artist_words or artist_is_app:
            return ("placeholder identity (no track title "
                    "words; advertisement/promo insertion)")
        return ""
    # Advertiser identity: brand in BOTH title and artist,
    # no album/subtitle/album-artist, timeline ad-length or
    # still reporting the previous track's duration (never
    # updated for the insertion).  A self-titled real track
    # carries album metadata or its own duration.
    if title_words and title_words == artist_words and not \
            _media_words(state.get("album")) and not \
            _media_words(state.get("subtitle")) and not \
            _media_words(state.get("album_artist")):
        prev_dur = _finite_media_number(
            (before or {}).get("duration_s")) \
            if isinstance(before, dict) else None
        prev_key = (" ".join(_media_words(
                        (before or {}).get("title"))),
                    " ".join(_media_words(
                        (before or {}).get("artist")))) \
            if isinstance(before, dict) else ("", "")
        stale_duration = bool(
            duration is not None and prev_dur
            and abs(duration - prev_dur) <= 1.0
            and prev_key != (" ".join(title_words),
                             " ".join(artist_words)))
        if stale_duration or short:
            return ("advertisement identity (advertiser name "
                    "as title and artist, no album metadata, "
                    + ("previous track duration"
                       if stale_duration
                       else "ad-length duration") + ")")
    joined = " " + " ".join(title_words) + " "
    meta = " " + " ".join(
        _media_words(state.get("subtitle"))
        + _media_words(state.get("album"))) + " "
    for phrase in ("commercial break", "ad break"):
        if f" {phrase} " in joined or f" {phrase} " in meta:
            return f"advertisement identity ({phrase})"
    if " advertisement " in meta or \
            " sponsored " in meta:
        return "advertisement identity (metadata)"
    if " advertisement " in joined and (
            short or artist_is_app or not artist_words
            or re.search(r"\badvertisement\s+\d+\s+of\s+"
                         r"\d+\b", joined)):
        return "advertisement identity (advertisement)"
    if title_words in (["ad"], ["promo"], ["promotion"],
                       ["commercial"]) and (
            artist_is_app or not artist_words or short):
        return "advertisement identity (ad title)"
    promo = ("ad free", "get premium", "try premium",
             "go premium", "upgrade to premium",
             "listen to music", "without ads",
             "without interruptions", "uninterrupted music",
             "skip ads", "ads by", "your ad")
    if (artist_is_app or not artist_words) and any(
            f" {p} " in joined for p in promo):
        return "promo identity (app-branded playback)"
    ptype = str(state.get("playback_type") or "").lower()
    if ptype and ptype not in ("music", "unknown", "audio"):
        return f"episode/non-track identity (type {ptype})"
    # Short fragment with no album/subtitle metadata is
    # advertisement-shaped (slogan title, advertiser as
    # artist, ~30s, no album) even when no explicit ad
    # wording is present; a genuine short track/interlude
    # carries its album.
    if duration is not None and 0 < duration <= 90 \
            and not _media_words(state.get("album")) \
            and not _media_words(state.get("subtitle")) \
            and not _media_words(state.get("album_artist")):
        return ("advertisement identity (short fragment, "
                "no album metadata)")
    genre_words = _media_words(state.get("subtitle"))
    if "podcast" in genre_words or "episode" in genre_words:
        return "episode identity (podcast/episode metadata)"
    if not artist and " by " in title.lower():
        return ("episode identity (combined title, "
                "empty artist field)")
    if duration is not None and duration >= 900 and artist:
        # Episode reporting its host/show in the artist
        # field (mirrors production): combined title naming
        # a different artist, episode numbering, or the
        # show named in title+artist+album.
        m = re.match(r"^(.+)\s+by\s+(.+)$", title,
                     re.IGNORECASE)
        if m:
            embedded = _media_words(m.group(2))
            if embedded and embedded != artist_words and \
                    artist_words[:len(embedded)] != embedded \
                    and embedded[:len(artist_words)] \
                    != artist_words:
                return ("episode identity (combined title, "
                        "host in artist field, long-form)")
        album_words = _media_words(state.get("album"))
        if any(word in ("episode", "ep") and any(
                w.isdigit() for w in title_words[i:i + 3])
                for i, word in enumerate(title_words)):
            return "episode identity (numbered, long-form)"
        if artist_words and artist_words == album_words \
                and len(title_words) > len(artist_words) \
                and (title_words[:len(artist_words)]
                     == artist_words
                     or title_words[-len(artist_words):]
                     == artist_words):
            return "episode identity (show in all fields)"
    if duration is not None and duration >= 900 \
            and not artist:
        return "episode identity (long-form, empty artist)"
    return ""


# Trailing words/phrases that denote a version of a song,
# never a different song (mirrors the production base-title
# identity): stripping them repeatedly yields the base title
# a next-track landing must actually change.
_BASE_QUALIFIER_PHRASES = (
    "slowed down and sped up versions",
    "slowed down sped up versions",
    "slowed and sped up", "sped up version",
    "slowed down version", "speed up version",
    "originally performed", "in the style of",
    "made famous", "backing track", "re recorded",
    "rerecording", "re recording", "radio edit",
    "extended mix", "club mix", "dance mix", "dub mix",
    "album version", "single version", "clean version",
    "piano version", "guitar version", "acoustic version",
    "live version", "cover version", "karaoke version",
    "instrumental version", "remix version",
    "sped up", "slowed down", "speed up", "bass boosted",
    "bass boost", "pitch shifted", "pitch shift",
    "8d audio", "a cappella", "lo fi",
    "orchestral version", "string quartet",
    "nightcore", "remix", "remixed", "cover", "karaoke",
    "orchestral", "reprise", "interlude", "reimagined",
    "stripped", "vault",
    "tribute", "instrumental", "acoustic", "unplugged",
    "live", "demo", "mashup", "bootleg", "acapella",
    "lofi", "reverb", "boosted", "sped", "slowed",
    "remaster", "remastered", "mono", "stereo", "explicit",
    "clean", "original", "version", "versions", "edit",
    "mix", "single", "ep", "deluxe", "anniversary",
    "edition", "album", "piano", "guitar", "extended",
    "8d",
)


def _strip_base_qualifiers(words) -> list:
    core = list(words or [])
    phrases = sorted(
        (tuple(p.split()) for p in _BASE_QUALIFIER_PHRASES),
        key=len, reverse=True)
    changed = True
    while changed and len(core) > 1:
        changed = False
        if len(core[-1]) == 4 and core[-1].isdigit() and \
                1900 <= int(core[-1]) <= 2099:
            core = core[:-1]
            changed = True
            continue
        tail_at = None
        for i in range(1, len(core) - 1):
            if core[i] in ("live", "remix", "remixed",
                           "cover", "version", "edit",
                           "mix") and core[i + 1] in (
                               "at", "from", "in", "by"):
                tail_at = i
                break
        if tail_at is not None:
            core = core[:tail_at]
            changed = True
            continue
        for phrase in phrases:
            if len(phrase) < len(core) and \
                    tuple(core[-len(phrase):]) == phrase:
                core = core[:-len(phrase)]
                changed = True
                break
    return core


def media_base_title(title, artist="") -> str:
    """Base-song identity of a track title, judged exactly
    as production must: bracketed/dash segments (a
    parenthetical artist, "[Slowed Down & Sped Up
    Versions]", "- Karaoke Version"), trailing qualifier
    phrases without a separator, featuring credits and an
    artist name embedded at either end strip away.  Same
    base title is the same song whatever artist/album the
    version carries; a different song sharing words, or a
    remix of a different base, keeps a different key."""
    import unicodedata
    text = unicodedata.normalize("NFKD", str(title or ""))
    kept, last_base = [], ""
    for char in text:
        if unicodedata.combining(char):
            if last_base and last_base.isascii() \
                    and last_base.isalpha():
                continue
            kept.append(char)
            continue
        kept.append(char)
        if char.isalnum():
            last_base = char
    text = "".join(kept)
    text = text.replace("&", " and ").replace("'", "") \
        .replace("\u2019", "")
    segments = [m.group(1) for m in re.finditer(
        r"[\(\[]([^\(\)\[\]]*)[\)\]]", text)]
    core_text = re.sub(r"[\(\[][^\(\)\[\]]*[\)\]]",
                       " ", text)
    parts = re.split(r"\s+-\s+", core_text)
    core = _media_words(parts[0])
    segments.extend(parts[1:])
    for marker in ("feat", "ft", "featuring"):
        if marker in core[1:]:
            core = core[:core.index(marker, 1)]
            break
    core = _strip_base_qualifiers(core)
    for phrase in (("slowed", "down"), ("sped", "up"),
                   ("speed", "up"), ("bass", "boosted"),
                   ("8d", "audio"), ("lo", "fi"),
                   ("slowed",), ("nightcore",),
                   ("lofi",), ("sped",)):
        if len(core) > len(phrase) and \
                tuple(core[:len(phrase)]) == phrase:
            core = core[len(phrase):]
            break
    core = _strip_base_qualifiers(core)
    artist_words = _media_words(
        unicodedata.normalize("NFKD", str(artist or "")))
    for marker in ("feat", "ft", "featuring"):
        if marker in artist_words[1:]:
            artist_words = artist_words[
                :artist_words.index(marker, 1)]
            break
    qualifier_words = {
        w for phrase in _BASE_QUALIFIER_PHRASES
        for w in phrase.split()}
    if core and (all(w in qualifier_words for w in core)
                 or core == artist_words):
        for segment in segments:
            seg = _strip_base_qualifiers(_media_words(segment))
            if seg and seg != artist_words and not all(
                    w in qualifier_words for w in seg):
                core = seg
                break
    if artist_words and len(core) > len(artist_words):
        if core[:len(artist_words)] == artist_words:
            core = core[len(artist_words):]
        elif core[-len(artist_words):] == artist_words:
            core = core[:-len(artist_words)]
            if core[-1:] == ["by"] and len(core) > 1:
                core = core[:-1]
    core = _strip_base_qualifiers(core)
    if core:
        return " ".join(core)
    # Symbol-titled track: no title words, but the symbol
    # itself is the identity (see production).
    return " ".join(str(title or "").split()).lower()


def media_next_check(name: str, before, after_a, after_b,
                     required: bool = True):
    """Next-track end state, independently judged: a real
    track identity (never an advertisement/promo/episode/
    placeholder landing), a different BASE song title from
    the pre-command track (same base under any version
    label, artist or album is the same song, never the
    next track), playing, and position advancing between
    two reads.  Changed+playing alone accepted an
    advertisement whose session title was a placeholder,
    and title+artist change alone accepted a sped-up
    version upload by a compilation artist; both landings
    are a FAIL here, not a pass and not unverified, because
    the end state is positively not a next track.  Unusable
    GSMTC stays UNVERIFIED."""
    after = after_b if _gsmtc_usable(after_b) else after_a
    if not _gsmtc_usable(after):
        return Check(name, None, f"GSMTC unavailable: {after}",
                     required=required)
    reject = media_identity_reject_reason(after, before=before)
    if reject:
        return Check(name, False,
                     f"next landed on non-track: {reject}; "
                     f"after={after}", required=required)
    if not _gsmtc_usable(before) or \
            not str(before.get("title") or "").strip():
        return Check(name, None,
                     f"no usable before identity: {before}",
                     required=required)
    before_base = media_base_title(
        before.get("title"), before.get("artist"))
    after_base = media_base_title(
        after.get("title"), after.get("artist"))
    if not before_base or not after_base:
        return Check(name, None,
                     f"base title unjudgeable: "
                     f"before={before} after={after}",
                     required=required)
    combined_same = False
    for first, second in ((before, after), (after, before)):
        key_words = media_base_title(
            first.get("title"),
            first.get("artist")).split()
        title_words = _media_words(second.get("title"))
        at = len(key_words)
        if title_words[:at] == key_words and \
                title_words[at:at + 1] == ["by"] and \
                len(title_words) > at + 1:
            embedded = title_words[at + 1:]
            first_artist = _media_words(first.get("artist"))
            if not first_artist or embedded == first_artist:
                combined_same = True
    if before_base == after_base or combined_same:
        return Check(name, False,
                     f"same base song {before_base!r} "
                     f"(version/cover/remix at most, artist "
                     f"or album change is not a next track): "
                     f"before={before} after={after}",
                     required=required)
    if not after.get("playing"):
        return Check(name, False,
                     f"changed identity but not playing: "
                     f"after={after}", required=required)
    pa = _finite_media_number(
        (after_a or {}).get("position_s")) \
        if _gsmtc_usable(after_a) else None
    pb = _finite_media_number(after.get("position_s"))
    if pa is None or pb is None:
        return Check(name, None,
                     f"real changed track playing but "
                     f"position unavailable pos_a={pa} "
                     f"pos_b={pb} after={after}",
                     required=required)
    duration = _finite_media_number(after.get("duration_s"))
    advancing = pb > pa + 0.5 or pb < pa - 2 or (
        duration and pb >= duration - 1.5)
    return Check(name, bool(advancing),
                 f"before={before.get('title')!r} "
                 f"after={after} pos {pa}->{pb}",
                 required=required)


def media_crop_mismatch(ocr_text, media) -> str:
    """Why a media window crop's now-playing band disagrees
    with the structured media state, or "".

    The crop is judged on identity, not only on the playing
    flag: a stale/diverged player UI can show a paused
    same-base version (title, version qualifier and
    position/duration of the old item) while the session
    reports the genuine track playing -- exposed fraction
    and a playing flag both passed that crop in smoke
    20261222-040916 T03.  Checks, each tolerant of OCR
    noise and title truncation: the base title must appear,
    no version qualifier the structured title does not
    carry may appear, and the position/duration pair in
    the band must not both contradict the session."""
    if not _gsmtc_usable(media):
        return ""
    title = str(media.get("title") or "").strip()
    if not title:
        return ""
    text = str(ocr_text or "")
    words = _media_words(text)
    if not words:
        return "now-playing band OCR empty"
    word_set = set(words)
    base_words = [w for w in media_base_title(
        title, media.get("artist")).split() if len(w) >= 2]
    if base_words:
        present = sum(1 for w in base_words if w in word_set)
        needed = min(len(base_words),
                     max(1, (2 * len(base_words) + 2) // 3))
        if present < needed:
            return (f"crop title mismatch: base title "
                    f"{base_words} not in now-playing band")
    title_words = set(_media_words(title))
    qualifiers = ("sped", "slowed", "nightcore", "karaoke",
                  "instrumental", "remix", "cover",
                  "acapella", "mashup", "bootleg")
    extra = [q for q in qualifiers
             if q in word_set and q not in title_words]
    if extra:
        return (f"crop shows version qualifier {extra} "
                f"absent from structured title {title!r}")
    times = []
    for m in re.finditer(r"\b(?:(\d+):)?([0-5]?\d):([0-5]\d)\b",
                         text):
        times.append(int(m.group(1) or 0) * 3600
                     + int(m.group(2)) * 60
                     + int(m.group(3)))
    position = _finite_media_number(media.get("position_s"))
    duration = _finite_media_number(media.get("duration_s"))
    if len(times) >= 2 and position is not None and duration:
        shown_pos, shown_dur = times[0], times[-1]
        if abs(shown_dur - duration) > 3 and \
                abs(shown_pos - position) > 20:
            return (f"crop timeline {shown_pos}s/"
                    f"{shown_dur}s contradicts session "
                    f"{position:.0f}s/{duration:.0f}s")
    return ""


def media_transition_check(name: str, before, after, want: str,
                           required: bool = True):
    """pause/resume transition: already in the wanted state before
    the command is stale (None)."""
    if not _gsmtc_usable(after):
        return Check(name, None, f"GSMTC unavailable: {after}",
                     required=required)
    if not after.get(want):
        return Check(name, False, f"want {want}, after={after}",
                     required=required)
    if not _gsmtc_usable(before):
        # No baseline: the wanted state may have pre-existed
        # the command.  Unattributable, never a pass.
        return Check(name, None,
                     f"no usable baseline before command "
                     f"(before={before}); {want} unattributable",
                     required=required)
    if before.get(want) and \
            before.get("title") == after.get("title"):
        return Check(name, None,
                     f"already {want} before command; unattributable",
                     required=required)
    return Check(name, True, f"transitioned to {want}: {after}",
                 required=required)


def media_resume_check(name: str, before, samples,
                       required: bool = True):
    """Resume judged over promptly sampled identity+position.

    ``samples`` is a sequence of GSMTC states, optionally
    ``(offset_s, state)`` pairs, taken after the resume
    command.  Proof is playing plus movement that could not
    happen while paused: position advancing past the paused
    position, an advancing pair, a wrap/restart, or an
    end-of-track transition to a genuinely different real
    track that then advances.  A track resumed near its end
    legitimately wraps or hands over to the next queue item
    during verification; demanding monotonic position on
    the original identity read that success as failure.
    Still-paused, frozen-while-flagged-playing, and an
    advertisement landing are FAIL; already-playing before
    the command and too-thin sampling are UNVERIFIED."""
    rows = []
    for i, item in enumerate(samples or []):
        if isinstance(item, (tuple, list)) and len(item) == 2 \
                and isinstance(item[1], dict):
            rows.append((float(item[0]), item[1]))
        elif isinstance(item, dict):
            rows.append((float(i), item))
    usable = [(t, st) for t, st in rows if _gsmtc_usable(st)
              and str(st.get("title") or "").strip()]
    if not usable:
        return Check(name, None,
                     f"GSMTC unavailable in resume samples: "
                     f"{[st for _t, st in rows]}",
                     required=required)
    if not _gsmtc_usable(before) or not \
            str(before.get("title") or "").strip():
        return Check(name, None,
                     f"no usable baseline before resume "
                     f"(before={before}); unattributable",
                     required=required)

    def key(st):
        return (" ".join(_media_words(st.get("title"))),
                " ".join(_media_words(st.get("artist"))))

    before_key = key(before)
    before_pos = _finite_media_number(before.get("position_s"))
    if before.get("playing") and \
            key(usable[0][1]) == before_key:
        return Check(name, None,
                     f"already playing before resume; "
                     f"unattributable before={before}",
                     required=required)
    playing = [(t, st) for t, st in usable if st.get("playing")]
    if not playing:
        return Check(name, False,
                     f"still paused after resume: "
                     f"last={usable[-1][1]}",
                     required=required)
    # Advertisement landings never count as the resumed
    # track or as its end-of-track successor.
    real_playing = [(t, st) for t, st in playing
                    if not media_identity_reject_reason(
                        st, before=before)]
    if not real_playing:
        return Check(name, False,
                     f"resume landed on advertisement/"
                     f"non-track: "
                     f"{media_identity_reject_reason(playing[-1][1], before=before)}; "
                     f"after={playing[-1][1]}",
                     required=required)
    proof = ""
    for t, st in real_playing:
        pos = _finite_media_number(st.get("position_s"))
        if key(st) == before_key and pos is not None and \
                before_pos is not None:
            if pos > before_pos + 0.5:
                proof = (f"advanced past paused position "
                         f"{before_pos}->{pos}")
                break
            if pos < before_pos - 2:
                proof = (f"position wrapped/restarted "
                         f"{before_pos}->{pos} and playing")
                break
    if not proof:
        # Advancing pair on one real identity (the original
        # track, its restart, or the queue successor after
        # end-of-track): movement between two playing reads
        # is resume proof whatever identity it is on.
        def _near_end(state, offset):
            pos = _finite_media_number(state.get("position_s"))
            dur = _finite_media_number(state.get("duration_s"))
            if pos is None or dur is None or dur <= 0:
                return False
            return dur - pos <= 25 + max(0.0, offset)
        for (t1, a), (t2, b) in zip(real_playing,
                                    real_playing[1:]):
            pa = _finite_media_number(a.get("position_s"))
            pb = _finite_media_number(b.get("position_s"))
            if pa is None or pb is None:
                continue
            if key(a) == key(b) and (pb > pa + 0.5
                                     or pb < pa - 2):
                if key(b) != before_key and not (
                        _near_end(before, t2)
                        or any(key(st) == before_key
                               and _near_end(st, t)
                               for t, st in real_playing)):
                    # A successor advancing mid-track is a
                    # skip, not proof the paused track resumed.
                    continue
                kind = ("same track" if key(b) == before_key
                        else "end-of-track transition to "
                             f"{b.get('title')!r}")
                proof = (f"{kind} playing and advancing "
                         f"{pa}->{pb}")
                break
            if key(a) != key(b) and key(a) == before_key \
                    and _near_end(a, t2):
                proof = (f"end-of-track transition to "
                         f"{b.get('title')!r} playing at "
                         f"{pb}")
                break
    if not proof:
        # One real playing read, no movement evidence yet:
        # sampling was too thin to judge, unless the same
        # identity sat frozen across a real time span.
        span = usable[-1][0] - usable[0][0]
        same_identity = len({key(st)
                             for _t, st in real_playing}) == 1
        positions = [
            pos for pos in (
                _finite_media_number(st.get("position_s"))
                for _t, st in real_playing)
            if pos is not None] if same_identity else []
        if span >= 2 and positions and \
                max(positions) - min(positions) <= 0.5:
            return Check(name, False,
                         f"playing flag but position frozen "
                         f"at {positions} over {span:.1f}s; "
                         f"last={usable[-1][1]}",
                         required=required)
        return Check(name, None,
                     f"playing but no advancing/wrap/"
                     f"transition proof in samples "
                     f"{[(t, st.get('title'), st.get('position_s')) for t, st in usable]}; "
                     f"unverified", required=required)
    last = usable[-1][1]
    if not last.get("playing"):
        return Check(name, False,
                     f"resumed ({proof}) but final state "
                     f"paused: last={last}",
                     required=required)
    return Check(name, True,
                 f"resumed: {proof}; final title="
                 f"{last.get('title')!r} pos="
                 f"{last.get('position_s')}",
                 required=required)


def job_entries(body) -> list[dict]:
    """Job dicts from a panel jobs response of unknown exact shape."""
    if isinstance(body, list):
        return [x for x in body if isinstance(x, dict)]
    if isinstance(body, dict):
        for key in ("jobs", "items", "tasks", "results", "reminders"):
            if isinstance(body.get(key), list):
                return [x for x in body[key] if isinstance(x, dict)]
        if body.get("id") or body.get("job_id"):
            return [body]
    return []


def _job_id(entry: dict):
    return entry.get("id") or entry.get("job_id") or entry.get("name")


def _job_blob(entry: dict) -> str:
    return json.dumps(entry, default=str).lower()


def new_job_check(name: str, before_body, after_body, needles,
                  required: bool = True):
    """A matching job that did not exist in the baseline. Falls back
    to token-appears-in-blob only when entries are unparseable."""
    before_ids = {_job_id(e) for e in job_entries(before_body)}
    after = job_entries(after_body)
    if after:
        for e in after:
            if _job_id(e) not in before_ids and any(
                    n.lower() in _job_blob(e) for n in needles):
                return Check(name, True,
                             f"new job id={_job_id(e)} "
                             f"entry={_job_blob(e)[:300]}",
                             required=required)
        return Check(name, False,
                     f"no new matching job; baseline_ids="
                     f"{sorted(str(i) for i in before_ids)[:8]} "
                     f"after_ids={[str(_job_id(e)) for e in after][:8]}",
                     required=required)
    before_blob = json.dumps(before_body, default=str).lower()
    after_blob = json.dumps(after_body, default=str).lower()
    fresh = [n for n in needles
             if n.lower() in after_blob and n.lower() not in before_blob]
    if fresh:
        return Check(name, True, f"{fresh} appeared in jobs after command",
                     required=required)
    if any(n.lower() in after_blob for n in needles):
        return Check(name, None,
                     "matching text already in jobs baseline; "
                     "unattributable", required=required)
    return Check(name, False, "no matching job after command",
                 required=required)


def job_fired_check(name: str, baseline_body, created_body,
                    later_body, needles, required: bool = True):
    """The specific new job (not any pre-existing 'done' in the
    blob) reached a fired/completed state, or left the list after
    being created."""
    base_ids = {_job_id(e) for e in job_entries(baseline_body)}
    created = [e for e in job_entries(created_body)
               if _job_id(e) not in base_ids and any(
                   n.lower() in _job_blob(e) for n in needles)]
    if not created:
        return Check(name, None,
                     "created job not identifiable; firing "
                     "unattributable", required=required)
    cid = _job_id(created[0])
    later = {_job_id(e): e for e in job_entries(later_body)}
    if cid not in later:
        return Check(name, True,
                     f"job {cid} present after creation, gone later "
                     f"(fired/completed and cleared)",
                     required=required)
    blob = _job_blob(later[cid])
    state = str(later[cid].get("state")
                or later[cid].get("status") or "").lower()
    # A state field decides; blob words only when there is none
    # (a job whose text says "done" is not a fired job).
    fired = state in ("done", "fired", "completed", "delivered") \
        if state else any(
            re.search(rf"\b{w}\b", blob)
            for w in ("done", "fired", "completed", "delivered"))
    if fired:
        return Check(name, True, f"job {cid} state: {blob[:300]}",
                     required=required)
    return Check(name, False, f"job {cid} not fired yet: {blob[:300]}",
                 required=required)


def memory_fact_delta_check(name: str, before_body, after_body,
                            token: str, required: bool = True):
    """A NEW fact-kind memory entry carrying ``token``.

    The run token appears in earlier tasks' command-event
    memories, so token-in-blob baseline attribution read the
    remember step as unattributable even when it worked.
    Only fact entries count, and only ones absent (by id, or
    by exact text when ids are missing) in the baseline."""
    def facts(body):
        out = []
        results = body.get("results") if isinstance(
            body, dict) else None
        for entry in results or []:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("kind") or "") != "fact":
                continue
            if token not in json.dumps(entry, default=str):
                continue
            out.append(entry)
        return out
    before = facts(before_body)
    before_ids = {str(e.get("id")) for e in before
                  if e.get("id") is not None}
    before_texts = {str(e.get("text") or "") for e in before}
    for entry in facts(after_body):
        if entry.get("id") is not None and \
                str(entry.get("id")) not in before_ids:
            return Check(name, True,
                         f"new fact id={entry.get('id')} "
                         f"text={str(entry.get('text'))[:200]!r}",
                         required=required)
        if entry.get("id") is None and \
                str(entry.get("text") or "") not in before_texts:
            return Check(name, True,
                         "new fact text "
                         f"{str(entry.get('text'))[:200]!r}",
                         required=required)
    if before:
        return Check(name, None,
                     "token fact already in baseline; "
                     "unattributable", required=required)
    return Check(name, False,
                 "no new fact-kind memory entry with token",
                 required=required)


def ocr_hi_delta_check(name: str, before_ocr, after_ocr,
                       required: bool = True):
    """T21 'hi' bubble as a delta: a pre-existing 'hi' in the
    self-chat must not pass; the count must increase."""
    pat = re.compile(r"(?<![A-Za-z])hi(?![A-Za-z])", re.I)
    if after_ocr is None:
        return Check(name, None, "no OCR engine; 'hi' bubble judged "
                     "from screenshot by a human, not auto-passed",
                     required=required)
    after_n = len(pat.findall(after_ocr))
    if after_n == 0:
        return Check(name, False, "no 'hi' bubble in OCR after T21",
                     required=required)
    if before_ocr is None:
        return Check(name, None,
                     f"'hi' present after (n={after_n}) but no "
                     f"baseline OCR; could be an older 'hi'",
                     required=required)
    before_n = len(pat.findall(before_ocr))
    if after_n > before_n:
        return Check(name, True,
                     f"'hi' bubble count {before_n}->{after_n}",
                     required=required)
    return Check(name, None,
                 f"'hi' count unchanged ({before_n}->{after_n}); "
                 f"pre-existing bubble, send unattributable",
                 required=required)


def ocr_fresh_timestamp(ocr, started_min: int, now_min: int) -> bool:
    """Any HH:MM in OCR within [started-1, now+1] minutes (12h clock
    ambiguity handled by trying both AM/PM readings)."""
    if not ocr:
        return False
    for hh, mm, ampm in re.findall(
            r"\b(\d{1,2}):(\d{2})\s*(AM|PM)?\b", ocr, re.I):
        base = (int(hh) % 12) * 60 + int(mm)
        readings = [base + 720] if (ampm or "").upper() == "PM" else \
            [base] if (ampm or "").upper() == "AM" else [base, base + 720]
        for t in readings:
            for cand in (t, t + 1440, t - 1440):
                if started_min - 1 <= cand <= now_min + 1:
                    return True
    return False


def _word_cx(w: dict) -> float:
    return w.get("left", 0) + w.get("width", 0) / 2


def _word_cy(w: dict) -> float:
    return w.get("top", 0) + w.get("height", 0) / 2


def _norm_word(text: str) -> str:
    return re.sub(r"[^a-z0-9.!:]", "", str(text).lower())


def t21_layout(words, dims) -> Optional[dict]:
    """Relative Instagram-DM layout from OCR word boxes. A sidebar
    (chat list) is present when many words sit in the left column
    below the header band; then the header/message pane is the
    right portion and sidebar text proves nothing about the open
    conversation. Without a sidebar (narrow layout) the pane is
    the full width. None when boxes/dims are unusable."""
    if not words or not dims or not dims[0] or not dims[1]:
        return None
    width, height = dims
    header_y1 = 0.18 * height
    below = [w for w in words if _word_cy(w) > header_y1]
    # Infer the sidebar/message-pane boundary as the vertical
    # gutter below the header that crosses the fewest word boxes
    # (chat-list column | message pane), rather than a fixed
    # fraction: the sidebar is a roughly fixed pixel width, so
    # its fraction shrinks on wide windows and a fixed threshold
    # would put the conversation header in the "sidebar".
    boundary = None
    candidates = sorted({w.get("left", 0) + w.get("width", 0) + 2
                         for w in below
                         if 0.12 * width
                         <= w.get("left", 0) + w.get("width", 0)
                         <= 0.45 * width})
    best = None
    for cand in candidates:
        left_n = sum(1 for w in below if _word_cx(w) < cand)
        if left_n < 5:
            continue
        crossings = sum(
            1 for w in below
            if w.get("left", 0) < cand
            < w.get("left", 0) + w.get("width", 0))
        if best is None or crossings < best[0]:
            best = (crossings, cand)
            if crossings == 0:
                break
    if best is not None and best[0] <= 2:
        boundary = float(best[1])
    sidebar = boundary is not None
    return {"width": width, "height": height, "sidebar": sidebar,
            "pane_x0": boundary if sidebar else 0.0,
            "header_y1": header_y1,
            "composer_y0": 0.88 * height}


def _in_pane(w: dict, layout: dict) -> bool:
    return _word_cx(w) >= layout["pane_x0"]


def t21_header_check(name: str, words, dims,
                     required: bool = True):
    """'Shreesh!' must be in the open conversation's header (top
    band of the message pane). The same text in the sidebar chat
    list -- where the pinned self-chat always sits -- is not
    identity proof and never passes."""
    layout = t21_layout(words, dims)
    if layout is None:
        return Check(name, None,
                     "no OCR word boxes; header region unjudged, "
                     "plain-text/sidebar matches do not count",
                     required=required)
    header = [w for w in words if _in_pane(w, layout)
              and _word_cy(w) < layout["header_y1"]]
    texts = [_norm_word(w["text"]) for w in header]
    hit = any(t in ("shreesh!", "shreesh") and
              (t == "shreesh!" or "!" in texts[i:i + 2] or
               (i + 1 < len(texts) and texts[i + 1] == "!"))
              for i, t in enumerate(texts))
    # 'Shreesh' alone in the header without '!' is a different
    # (non-self) chat display name: only the exact self-chat
    # header passes, so require the bang as part of the token or
    # the immediately following token.
    if hit:
        return Check(name, True,
                     f"'Shreesh!' in conversation header region "
                     f"(sidebar={layout['sidebar']}, header words="
                     f"{[w['text'] for w in header][:8]})",
                     required=required)
    sidebar_hit = any(_norm_word(w["text"]) == "shreesh!"
                      for w in words if not _in_pane(w, layout))
    if header:
        return Check(name, False,
                     f"header region shows "
                     f"{[w['text'] for w in header][:8]}, not "
                     f"'Shreesh!'"
                     + (" ('Shreesh!' only in sidebar list)"
                        if sidebar_hit else ""),
                     required=required)
    return Check(name, None,
                 "no OCR words in header region; identity "
                 "unjudged"
                 + (" ('Shreesh!' only in sidebar list)"
                    if sidebar_hit else ""),
                 required=required)


def _pane_hi_words(words, layout) -> list[dict]:
    return [w for w in words or []
            if _in_pane(w, layout)
            and layout["header_y1"] <= _word_cy(w)
            < layout["composer_y0"]
            and _norm_word(w["text"]) == "hi"]


def t21_hi_pane_check(name: str, before_words, before_dims,
                      after_words, after_dims,
                      started_min: int, now_min: int,
                      required: bool = True):
    """New 'hi' bubble in the message pane (not sidebar preview,
    not composer). Passes on a pane count delta over a comparable
    baseline, or on a pane 'hi' with a fresh timestamp adjacent to
    it in the pane. A fresh timestamp elsewhere (sidebar, taskbar)
    next to a sidebar 'hi' preview is exactly the false pass this
    replaces."""
    layout = t21_layout(after_words, after_dims)
    if layout is None:
        return Check(name, None,
                     "no OCR word boxes; 'hi' location unjudged",
                     required=required)
    hi_words = _pane_hi_words(after_words, layout)
    if not hi_words:
        sidebar_hi = any(_norm_word(w["text"]) == "hi"
                         for w in after_words
                         if not _in_pane(w, layout))
        return Check(name, False,
                     "no 'hi' bubble in message pane"
                     + (" ('hi' only in sidebar preview)"
                        if sidebar_hi else ""),
                     required=required)
    before_layout = t21_layout(before_words, before_dims)
    if before_layout is not None:
        before_n = len(_pane_hi_words(before_words, before_layout))
        if len(hi_words) > before_n:
            return Check(name, True,
                         f"message-pane 'hi' count "
                         f"{before_n}->{len(hi_words)}",
                         required=required)
    # Fresh timestamp adjacent (same row band) to a pane 'hi'.
    height = layout["height"]
    for hi in hi_words:
        near = [w for w in after_words
                if _in_pane(w, layout)
                and abs(_word_cy(w) - _word_cy(hi)) <= 0.04 * height]
        near_text = " ".join(w["text"] for w in near)
        if ocr_fresh_timestamp(near_text, started_min, now_min) \
                or re.search(r"\bjust now\b", near_text, re.I):
            return Check(name, True,
                         f"message-pane 'hi' with adjacent fresh "
                         f"timestamp ({near_text[:80]!r})",
                         required=required)
    if before_layout is None:
        return Check(name, None,
                     "pane 'hi' present but no comparable "
                     "baseline and no adjacent fresh timestamp; "
                     "could be an older bubble",
                     required=required)
    return Check(name, None,
                 "message-pane 'hi' count unchanged and no "
                 "adjacent fresh timestamp; send unattributable",
                 required=required)


def process_cmdlines(exe_like: str) -> list[str]:
    """Command lines via WMI (read-only). Used e.g. to prove Chrome was
    launched with --profile-directory="Profile 1" and not another
    profile/Chromium. Returns [] if WMI is unavailable."""
    if os.name != "nt":
        return []
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
          "Get-CimInstance Win32_Process -Filter \"Name like '%"
          + exe_like.replace("'", "") + "%'\" | "
          "Select-Object -ExpandProperty CommandLine")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           text=True, capture_output=True, timeout=30, encoding="utf-8", errors="replace")
        return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
    except Exception:
        return []


def process_cmdlines_by_pid(exe_like: str) -> dict:
    """{pid: command line} via WMI, so a specific window's process
    (e.g. the Chrome window JARVIS just used) can be tied to its
    --profile-directory instead of any pre-existing Chrome."""
    if os.name != "nt":
        return {}
    ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
          "Get-CimInstance Win32_Process -Filter \"Name like '%"
          + exe_like.replace("'", "") + "%'\" | ForEach-Object "
          "{ \"$($_.ProcessId)`t$($_.CommandLine)\" }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           text=True, capture_output=True, timeout=30, encoding="utf-8", errors="replace")
        out = {}
        for ln in r.stdout.splitlines():
            pid, _, cmd = ln.partition("\t")
            if pid.strip().isdigit() and cmd.strip():
                out[int(pid.strip())] = cmd.strip()
        return out
    except Exception:
        return {}


def brightness_pct() -> Optional[int]:
    if os.name != "nt":
        return None
    ps = ("(Get-CimInstance -Namespace root/WMI "
          "-ClassName WmiMonitorBrightness).CurrentBrightness")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           text=True, capture_output=True, timeout=30, encoding="utf-8", errors="replace")
        m = re.search(r"\d+", r.stdout or "")
        return int(m.group()) if m else None
    except Exception:
        return None


def set_brightness_pct(pct: int) -> bool:
    """Emergency restore only (harness safety net, never a task action)."""
    if os.name != "nt":
        return False
    ps = ("(Get-CimInstance -Namespace root/WMI -ClassName "
          "WmiMonitorBrightnessMethods).WmiSetBrightness(1,"
          f"{max(0, min(100, pct))})")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           text=True, capture_output=True, timeout=30, encoding="utf-8", errors="replace")
        return r.returncode == 0
    except Exception:
        return False


def endpoint_volume() -> Optional[float]:
    """CoreAudio default-render endpoint volume 0..1 via COM ctypes.
    Best-effort: returns None if anything about COM differs."""
    if os.name != "nt":
        return None
    try:
        ole32 = ctypes.windll.ole32
        ole32.CoInitialize(None)

        class GUID(ctypes.Structure):
            _fields_ = [("d1", ctypes.c_ulong), ("d2", ctypes.c_ushort),
                        ("d3", ctypes.c_ushort),
                        ("d4", ctypes.c_ubyte * 8)]

        def guid(s: str) -> GUID:
            parts = s.strip("{}").split("-")
            tail = bytes.fromhex(parts[3] + parts[4])
            return GUID(int(parts[0], 16), int(parts[1], 16),
                        int(parts[2], 16),
                        (ctypes.c_ubyte * 8)(*tail))

        def vcall(obj, index, restype, argtypes, *args):
            vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0]
            fn = ctypes.cast(
                ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))[index],
                ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes))
            return fn(obj, *args)

        clsid = guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")  # MMDeviceEnumerator
        iid_enum = guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        iid_vol = guid("{5CDF2C82-841E-4546-9722-0CF74078229A}")  # IAudioEndpointVolume
        enum = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1,
                                    ctypes.byref(iid_enum),
                                    ctypes.byref(enum))
        if hr != 0 or not enum:
            return None
        device = ctypes.c_void_p()
        # IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender=0, eConsole=0)
        hr = vcall(enum, 4, ctypes.c_long,
                   [ctypes.c_int, ctypes.c_int,
                    ctypes.POINTER(ctypes.c_void_p)],
                   0, 0, ctypes.byref(device))
        if hr != 0 or not device:
            return None
        vol = ctypes.c_void_p()
        # IMMDevice::Activate(iid, CLSCTX_ALL=23, NULL, &vol)
        hr = vcall(device, 3, ctypes.c_long,
                   [ctypes.POINTER(GUID), ctypes.c_ulong, ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p)],
                   ctypes.byref(iid_vol), 23, None, ctypes.byref(vol))
        if hr != 0 or not vol:
            return None
        level = ctypes.c_float(0)
        # IAudioEndpointVolume::GetMasterVolumeLevelScalar (vtable idx 9)
        hr = vcall(vol, 9, ctypes.c_long,
                   [ctypes.POINTER(ctypes.c_float)], ctypes.byref(level))
        return float(level.value) if hr == 0 else None
    except Exception:
        return None


def resource_snapshot() -> Optional[dict]:
    """Best-effort latency/resource context: system CPU/RAM and the
    panel process (listener on 8801) RSS/CPU-time via psutil if
    present. None when unavailable; budget_checks() gates the
    per-task delta (missing measurement = UNVERIFIED)."""
    try:
        import psutil
        snap = {"cpu_percent": psutil.cpu_percent(interval=None),
                "mem_percent": psutil.virtual_memory().percent}
        try:
            for conn in psutil.net_connections(kind="tcp"):
                if conn.laddr and conn.laddr.port == 8801 and conn.pid:
                    proc = psutil.Process(conn.pid)
                    snap["panel_pid"] = conn.pid
                    snap["panel_rss_mb"] = round(
                        proc.memory_info().rss / 1048576, 1)
                    snap["panel_cpu_s"] = round(
                        sum(proc.cpu_times()[:2]), 2)
                    break
        except Exception:
            pass
        return snap
    except Exception:
        return None


# --------------------------------------------------------------------------
# Evidence-screenshot privacy (fail closed)
#
# A full-desktop capture records whatever happened to be open, so
# every visible window is classified before a shot is taken:
#
#   show     body may appear (safe utility/media, shell, own overlay,
#            minimised/cloaked, or a declared task surface)
#   band     body may appear but the title/tab strip may not (other
#            tabs/documents could leak through it)
#   whole    body itself is private: black the whole window
#   withhold privacy cannot be established (enumeration empty or
#            incomplete, title unreadable, or a window that needs
#            redaction has no usable rect): take no shot at all
#
# The old shape failed open three ways: a sensitive window with a
# missing/invalid rect produced no redaction rects, an empty
# windows() list (enumeration failure looks identical) produced a
# raw shot, and only editors/sensitive titles were judged, so a
# mail/chat/file-manager/terminal body under an innocuous title was
# captured raw.  Classification is by app category + title semantics
# + the caller's declared surface (expect_title), never by one
# task's window names.  Titles are judged here and never logged;
# only reason codes leave this section.
# --------------------------------------------------------------------------
_CREDENTIAL_TITLE_RE = re.compile(
    r"password|passcode|credential|secret|api[ _-]?key|"
    r"access[ _-]?token|\botp\b|seed phrase|private key|"
    r"bank|wallet|sign[ -]?in|log[ -]?in|two[ -]?factor|"
    r"verification code|authenticator|recovery code|"
    r"reset password|security key|\bpin\b",
    re.IGNORECASE)
_PRIVATE_TITLE_RE = re.compile(
    r"\binbox\b|direct messages?|\bmessages?\b|\bchats?\b|"
    r"gmail|outlook|yahoo mail|proton mail|whatsapp|telegram|"
    r"messenger|instagram|facebook|linkedin|google drive|"
    r"my drive|google docs|google sheets|google photos|"
    r"\baccount\b|billing|checkout|payment|invoice|"
    r"tax return|salary|medical|health record|\bdiary\b|"
    r"\bjournal\b|confidential|personal files|\bdocuments\b|"
    r"\bdownloads\b|file explorer|\bsettings\b|\bhistory\b|"
    r"\bbookmarks\b|\borders\b|\bprofile\b",
    re.IGNORECASE)
_EDITOR_EXES = {
    "notepad.exe", "wordpad.exe", "write.exe", "code.exe",
    "code - insiders.exe", "notepad++.exe", "sublime_text.exe",
    "winword.exe", "excel.exe", "powerpnt.exe", "soffice.bin",
    "obsidian.exe", "typora.exe", "texteditor.exe",
    "mspaint.exe", "paint.exe", "photoshop.exe", "gimp.exe",
    "krita.exe", "paintdotnet.exe", "inkscape.exe",
    "illustrator.exe", "lightroom.exe"}
_BROWSER_EXES = {
    "chrome.exe", "brave.exe", "msedge.exe", "firefox.exe",
    "opera.exe", "opera_gx.exe", "arc.exe", "vivaldi.exe",
    "chromium.exe", "whale.exe", "zen.exe", "librewolf.exe",
    "waterfox.exe", "iexplore.exe", "tor.exe"}
# Identity fragments (exe basename / AUMID) for app categories whose
# body is private by default, or safe by default.  Fragments, not
# exact exes, so renamed/regional variants land in the same bucket;
# a false "private" only costs evidence, a false "safe" leaks.
_CREDENTIAL_APP_FRAGMENTS = (
    "1password", "bitwarden", "keepass", "lastpass", "dashlane",
    "nordpass", "protonpass", "authy", "authenticator",
    "password", "vault", "wallet", "ledger", "trezor", "exodus",
    "metamask", "credential", "bank")
_PRIVATE_APP_FRAGMENTS = (
    "whatsapp", "telegram", "signal", "discord", "slack", "teams",
    "outlook", "thunderbird", "messenger", "skype", "zoom",
    "notion", "evernote", "onenote", "dropbox", "onedrive",
    "googledrive", "drivefs", "acrobat", "sumatrapdf", "foxit",
    "kindle", "explorer", "rustyfiles", "totalcmd", "xyplorer",
    "directoryopus", "windowsterminal", "powershell", "pwsh",
    "conhost", "mintty", "putty", "winscp", "filezilla", "mstsc",
    "anydesk", "teamviewer", "taskmgr", "systemsettings",
    "regedit", "photos", "gallery", "mail", "calendar",
    "contacts", "store", "terminal", "console")
_SAFE_EXES = {
    "calc.exe", "calculator.exe", "calculatorapp.exe",
    "clock.exe", "alarms.exe", "weather.exe", "spotify.exe",
    "vlc.exe", "wmplayer.exe", "snippingtool.exe",
    "screenclippinghost.exe", "magnify.exe", "charmap.exe"}
_SAFE_APP_FRAGMENTS = (
    "calculator", "clock", "alarms", "weather", "snipping",
    "screenclipping", "spotify", "vlc", "wmplayer", "mediaplayer",
    "foobar", "musicbee", "magnify", "charmap", "timer",
    "stopwatch")
_SHELL_CLASSES = {
    "progman", "workerw", "shell_traywnd",
    "shell_secondarytraywnd", "notifyiconoverflowwindow",
    "tasklistthumbnailwnd"}
_GENERIC_DOC_TITLES = {
    "untitled", "new tab", "new document", "notepad",
    "wordpad", "text editor", "editor", "document", "paint"}
_GENERIC_BROWSER_TITLES = {
    "", "new tab", "home", "dashboard", "welcome", "untitled",
    "google", "bing", "duckduckgo", "chrome", "brave",
    "microsoft edge", "firefox", "start page", "speed dial"}


def _valid_rect(rect) -> Optional[tuple]:
    """(x0, y0, x1, y1) ints for a usable rect, else None.
    Booleans, strings, NaN/inf, wrong arity and empty/inverted
    rects are all unusable: a redaction drawn from any of those
    would land nowhere while the private body stayed visible."""
    if isinstance(rect, (str, bytes, dict)) or \
            not isinstance(rect, (list, tuple)) or len(rect) != 4:
        return None
    vals = []
    for v in rect:
        if isinstance(v, bool) or \
                not isinstance(v, (int, float)) or \
                not math.isfinite(v):
            return None
        vals.append(int(round(v)))
    if vals[2] <= vals[0] or vals[3] <= vals[1]:
        return None
    return tuple(vals)


def _expect_terms(expect_title) -> list:
    """Declared-surface terms from expect_title (str or iterable).
    Terms shorter than 3 chars are ignored: a 1-2 char substring
    matches almost any title and would allow everything."""
    if expect_title is None:
        return []
    if isinstance(expect_title, str):
        raw = [expect_title]
    else:
        try:
            raw = list(expect_title)
        except Exception:
            return []
    return [str(t).strip() for t in raw
            if len(str(t).strip()) >= 3]


def _is_expected(title: str, expect_title="",
                 expect_title_re: str = "") -> bool:
    """True when the caller declared this window's body as the
    task surface: every supplied matcher must match.  An invalid
    regex matches nothing (fail closed, never raises)."""
    terms = _expect_terms(expect_title)
    checks = []
    if terms:
        low = title.lower()
        checks.append(any(t.lower() in low for t in terms))
    if expect_title_re:
        try:
            checks.append(bool(re.search(
                expect_title_re, title, re.IGNORECASE)))
        except Exception:
            checks.append(False)
    return bool(checks) and all(checks)


def _expect_declared(expect_title="", expect_title_re: str = "") \
        -> bool:
    return bool(_expect_terms(expect_title) or expect_title_re)


def _expect_exes(expect_exe) -> set:
    """Declared-surface app identities (exe basenames, str or
    iterable, comma-separated allowed).  Identity, not title:
    a media player's window title is the playing track, so a
    title matcher can never declare it, and another app
    borrowing the title must not inherit the declaration."""
    if not expect_exe:
        return set()
    raw = [expect_exe] if isinstance(expect_exe, str) \
        else list(expect_exe)
    out = set()
    for item in raw:
        for part in str(item).split(","):
            part = part.strip().lower()
            if part:
                out.add(part)
    return out


def _is_expected_exe(win: dict, expect_exe) -> bool:
    exes = _expect_exes(expect_exe)
    return bool(exes) and window_matches_exes(win, exes)


def _window_category(win: dict) -> str:
    """App category from identity (child/app exe, AUMID), with the
    packaged-app title fallback only for unresolved frame hosts.
    A title on a known/unknown ordinary process is never identity:
    a renamed private app must not pass as a calculator."""
    app = window_app_exe(win)
    identity = " ".join(
        str(win.get(k) or "").lower()
        for k in ("exe", "child_exe", "app_exe", "aumid"))
    class_name = str(win.get("class_name") or "").lower()
    if class_name in _SHELL_CLASSES:
        return "shell"
    if class_name in ("jarvisvirtualcursor",
                      "jarvisprogresscard") or (
            not class_name and str(win.get("title") or "").strip()
            == "JARVIS overlay"):
        # JARVIS's own cursor/progress overlay is declared
        # evidence; identity is its window class, with the title
        # only as fallback when no class was recorded.  Another
        # app borrowing the title does not get shown.
        return "own"
    if any(f in identity for f in _CREDENTIAL_APP_FRAGMENTS):
        return "credential"
    if app in _EDITOR_EXES:
        return "editor"
    if app in _BROWSER_EXES:
        return "browser"
    if any(f in identity for f in _PRIVATE_APP_FRAGMENTS):
        return "private"
    if app in _SAFE_EXES or \
            any(f in identity for f in _SAFE_APP_FRAGMENTS):
        return "safe"
    if str(win.get("exe") or "").lower() == FRAME_HOST_EXE \
            and not app:
        title = str(win.get("title") or "").strip().lower()
        for known_title, known_exes in UWP_TITLE_EXES.items():
            if title == known_title or \
                    title.startswith(known_title + " - ") or \
                    title.startswith(known_title + " \u2013 "):
                if known_exes & _EDITOR_EXES:
                    return "editor"
                if known_title in ("calculator", "snipping tool"):
                    return "safe"
                return "private"
    return "unknown"


def _band_rect(rect: tuple, category: str) -> tuple:
    x0, y0, x1, y1 = rect
    if category == "browser":
        # Tab strip + address bar.
        band = min(128, max(64, int((y1 - y0) * 0.16)))
    else:
        band = min(96, max(48, int((y1 - y0) * 0.14)))
    return (x0, y0, x1, min(y1, y0 + band))


def _editor_decision(win: dict, title: str, expect_title,
                     expect_title_re: str) -> tuple:
    """(action, reason) for an editor/document window.  The active
    document is shown only when it is the declared target (exact
    document-name match, not a substring of a longer private name)
    or a generic untitled document while a document task is
    declared; other named tabs still force the band."""
    low = title.lower()
    head = low.split(" - ")[0].strip()
    terms = [t.lower() for t in _expect_terms(expect_title)]
    safe_active = any(
        head == t or head.endswith("/" + t)
        or head.endswith("\\" + t) for t in terms) or \
        _is_expected(title, "", expect_title_re)
    generic_active = head in _GENERIC_DOC_TITLES or \
        low.strip(" -") in _GENERIC_DOC_TITLES
    if not safe_active and not generic_active:
        return "whole", "unrelated editor document"
    if generic_active and not safe_active and \
            not _expect_declared(expect_title, expect_title_re):
        # An untitled editor with no declared document task is
        # exactly where private notes live; its body is not
        # evidence for whatever else is being captured.
        return "whole", "undeclared untitled editor document"
    tabs = win.get("tabs")
    if isinstance(tabs, (list, tuple)) and tabs:
        others = []
        for tab in tabs:
            name = str(tab).strip().lower()
            if name in _GENERIC_DOC_TITLES:
                continue
            if any(name == t or name.endswith("/" + t)
                   or name.endswith("\\" + t) for t in terms):
                continue
            others.append(tab)
        if not others:
            return "show", ""
    # Tab list unknown/empty or other named tabs present: the
    # strip could name private documents even when the body is
    # the declared target.
    return "band", "editor tab strip"


def window_redaction(win: dict, expect_title="",
                     expect_title_re: str = "",
                     screen_rect=None, expect_exe="") -> dict:
    """Privacy decision for one window: {action, rects, reason}.
    action is show/band/whole/withhold (see section header).
    A band/whole decision with no usable rect becomes withhold:
    redacting nowhere and saving the shot is the fail-open this
    replaces.  A show decision needs no rect."""
    def done(action, reason, rect=None):
        if action in ("band", "whole"):
            if rect is None:
                return {"action": "withhold", "rects": [],
                        "reason": "sensitive window rect unusable"}
            if action == "whole":
                return {"action": "whole", "rects": [rect],
                        "reason": reason}
            return {"action": "band",
                    "rects": [_band_rect(rect, category)],
                    "reason": reason}
        return {"action": action, "rects": [], "reason": reason}

    if not isinstance(win, dict):
        return {"action": "withhold", "rects": [],
                "reason": "malformed window record"}
    if win.get("minimized") or win.get("cloaked"):
        return done("show", "")
    if win.get("enumeration_error"):
        return done("withhold", "window enumeration incomplete")
    if win.get("title_unknown"):
        return done("withhold", "window title unreadable")
    title = str(win.get("title") or "")
    category = _window_category(win)
    rect = _valid_rect(win.get("rect"))
    screen = _valid_rect(screen_rect) \
        if screen_rect is not None else None
    if rect is not None and screen is not None and (
            rect[2] <= screen[0] or rect[0] >= screen[2]
            or rect[3] <= screen[1] or rect[1] >= screen[3]):
        # Wholly outside the captured virtual screen: not in the
        # shot, whatever its body holds.
        return done("show", "")
    if category in ("shell", "own"):
        return done("show", "")
    # Declared by title (the document/page) or by app identity
    # (the task's target app, whose title is content -- a song
    # name, a folder).  Editors still answer to the document
    # name alone below: declaring notepad.exe must never show
    # whichever private document happens to be active.
    expected = _is_expected(title, expect_title, expect_title_re) \
        or _is_expected_exe(win, expect_exe)
    if category == "credential" or \
            _CREDENTIAL_TITLE_RE.search(title):
        # Credentials/finance/auth are never declared evidence,
        # even when a caller expects the surface.
        return done("whole", "credential or finance window", rect)
    if category == "editor":
        action, reason = _editor_decision(
            win, title, expect_title, expect_title_re)
        return done(action, reason, rect)
    if _PRIVATE_TITLE_RE.search(title):
        if expected:
            action = "band" if category in (
                "browser", "unknown") else "show"
            return done(action, "declared private surface", rect)
        return done("whole", "private window title", rect)
    if category == "browser":
        head = title.lower().split(" - ")[0].strip()
        if expected:
            return done("band", "browser tab strip", rect)
        if head in _GENERIC_BROWSER_TITLES or \
                title.strip().lower() in _GENERIC_BROWSER_TITLES:
            # Innocuous/generic title, unknowable body.
            return done("whole", "browser body unclassified", rect)
        # Public-looking active page: body is evidence, other
        # tabs/address bar are not.
        return done("band", "browser tab strip", rect)
    if category == "private":
        if expected:
            tabbed = any(f in str(win.get("exe") or "").lower()
                         or f in str(win.get("app_exe")
                                     or "").lower()
                         for f in ("explorer", "rustyfiles",
                                   "terminal", "console",
                                   "powershell", "pwsh"))
            return done("band" if tabbed else "show",
                        "declared private surface", rect)
        return done("whole", "private application body", rect)
    if category == "safe":
        return done("show", "")
    # Unknown app: the body cannot be classified, so it is not
    # assumed safe.  A declared surface still gets its strip
    # hidden, since its other tabs/content are equally unknown.
    if expected:
        return done("band", "declared unknown surface", rect)
    return done("whole", "unknown window body", rect)


def sensitive_window_reason(win: dict, expect_title="",
                            expect_title_re: str = "") -> str:
    """Why this window's body must not appear in an evidence shot
    (whole/withhold decisions), or "" when the body may be shown
    (show, or band where only the title/tab strip is hidden)."""
    decision = window_redaction(win, expect_title, expect_title_re)
    if decision["action"] in ("whole", "withhold"):
        return decision["reason"]
    return ""


def redaction_rects(win: dict, expect_title="",
                    expect_title_re: str = "",
                    screen_rect=None) -> Optional[list]:
    """Rects of ``win`` to black out, [] when none, or None when
    the whole shot must be withheld because this window needs
    redaction but has no usable rect (or could not be read)."""
    decision = window_redaction(
        win, expect_title, expect_title_re, screen_rect)
    if decision["action"] == "withhold":
        return None
    return decision["rects"]


def _rect_area(rect) -> int:
    return max(0, rect[2] - rect[0]) * max(0, rect[3] - rect[1])


def _clip_rect(rect, screen):
    if screen is None:
        return rect
    clipped = (max(rect[0], screen[0]), max(rect[1], screen[1]),
               min(rect[2], screen[2]), min(rect[3], screen[3]))
    return clipped if clipped[2] > clipped[0] and \
        clipped[3] > clipped[1] else None


def _subtract_rect(rect, cut) -> list:
    """``rect`` minus ``cut`` as up to four strips."""
    ix0, iy0 = max(rect[0], cut[0]), max(rect[1], cut[1])
    ix1, iy1 = min(rect[2], cut[2]), min(rect[3], cut[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return [rect]
    strips = []
    if rect[1] < iy0:
        strips.append((rect[0], rect[1], rect[2], iy0))
    if iy1 < rect[3]:
        strips.append((rect[0], iy1, rect[2], rect[3]))
    if rect[0] < ix0:
        strips.append((rect[0], iy0, ix0, iy1))
    if ix1 < rect[2]:
        strips.append((ix1, iy0, rect[2], iy1))
    return strips


def _exposed_rects(rect, occluders) -> list:
    """Parts of ``rect`` not covered by any occluder rect."""
    exposed = [rect]
    for cut in occluders or []:
        nxt = []
        for piece in exposed:
            nxt.extend(_subtract_rect(piece, cut))
        exposed = nxt
        if not exposed:
            break
    return exposed


# Categories whose windows are ordinary opaque app surfaces: a
# window in one of these, above another, really does hide what
# is under it.  Unknown windows never occlude (a transparent
# overlay would otherwise "hide" a private body that is in fact
# visible through it), and neither do JARVIS's own cursor/card
# or the shell desktop -- those are evidence/background, and
# treating a fullscreen transparent overlay as opaque is the
# leak this scoping exists to prevent.
_OPAQUE_CATEGORIES = frozenset((
    "editor", "browser", "private", "safe", "credential"))


def _occluder_rect(win, screen, expect_title="",
                   expect_title_re="", expect_exe=""):
    """Rect this window hides below it, or None when it cannot
    be trusted to occlude (minimised/cloaked/transparent/
    unknown/own/shell, or no usable rect).  A caller-declared
    target surface occludes whatever its category: it is the
    app the task is showing, in front by construction."""
    if not isinstance(win, dict):
        return None
    if win.get("minimized") or win.get("cloaked") or \
            win.get("transparent") or win.get("enumeration_error"):
        return None
    rect = _valid_rect(win.get("rect"))
    if rect is None:
        return None
    category = _window_category(win)
    declared = _is_expected(
        str(win.get("title") or ""), expect_title,
        expect_title_re) or _is_expected_exe(win, expect_exe)
    dialog = str(win.get("class_name") or "") == _DIALOG_CLASS
    tray = str(win.get("class_name") or "").lower() in (
        "shell_traywnd", "shell_secondarytraywnd")
    if category not in _OPAQUE_CATEGORIES and not (
            declared and category not in ("own", "shell")) and \
            not dialog and not tray:
        return None
    return _clip_rect(rect, screen)


def redaction_plan(wins, expect_title="",
                   expect_title_re: str = "",
                   screen_rect=None, expect_exe="",
                   target_hwnd=None) -> dict:
    """Whole-shot privacy plan over an enumeration, in z-order
    (top window first, as EnumWindows returns them).

    Occlusion-scoped: only the *exposed* part of a private or
    unclassifiable window is blacked out.  The old plan drew
    every background window's whole rect over the foreground,
    so 26 stacked windows turned evidence screenshots entirely
    black -- target app, cursor and progress card included --
    while proving nothing.  A window fully covered by opaque
    windows above it is not in the shot at all (even a
    credential window or an unreadable title), a partly covered
    one loses only its exposed strips, and JARVIS's own small
    cursor/card rects are protected from redaction drawn for
    windows beneath them.  Fail-closed where it matters: empty
    or malformed enumeration, an exposed window that cannot be
    read or redacted, and unknown/transparent windows never
    occluding anything beneath them.

    The plan also judges the declared target's visibility:
    ``targets`` lists each declared surface window with the
    fraction of its rect actually exposed (not covered by
    windows above it), ``target_visible_fraction`` is the
    best of those, and ``target_rect``/``target_exe``/
    ``target_foreground`` describe that best window.  A shot
    whose declared target is mostly covered by another app
    is not visual evidence of the target, however non-blank
    the taskbar and covering window make the frame.
    ``own_rects`` are JARVIS's cursor/card rects, for the
    re-verification exception when the overlay moves between
    plan and capture."""
    plan = {"withhold": True, "rects": [], "redacted_windows": 0,
            "whole_windows": 0, "band_windows": 0,
            "occluded_windows": 0, "windows_seen": 0,
            "reasons": [], "targets": [],
            "target_visible_fraction": None,
            "target_rect": None, "target_exe": "",
            "target_foreground": False, "own_rects": [],
            "declared": bool(
                _expect_declared(expect_title, expect_title_re)
                or _expect_exes(expect_exe))}
    if not isinstance(wins, (list, tuple)) or not wins:
        plan["reasons"] = ["window enumeration empty"]
        return plan
    screen = _valid_rect(screen_rect) \
        if screen_rect is not None else None
    screen_area = _rect_area(screen) if screen else None
    rects, reasons = [], set()
    occluders, protected = [], []
    occluder_meta = []  # (rect, topmost, win_index)
    targets = []
    plan["windows_seen"] = len(wins)
    # Exact declared target, resolved before the walk so its
    # rect can scope neighbour masking: a window BELOW the
    # exact target in z-order is not visible over the target,
    # so its redaction must mask only its own exposed parts
    # outside the target rect -- never black the exact editor
    # the shot exists to show (reopened editor exposed
    # fraction ~0.002 under neighbour redaction).  This is
    # neighbour masking only: windows ABOVE the target keep
    # their full redaction (they really are visible over it;
    # recovery brings the target front instead), and the
    # target's own band (tab strip) still blacks its strip.
    # Only an opaque, non-cloaked, body-showable exact target
    # scopes masking; a transparent/cloaked target hides
    # nothing beneath it and scopes nothing.
    exact_target_rect = None
    exact_target_index = None
    exact_target_foreground = False
    exact_target_topmost = False
    if target_hwnd is not None:
        for idx, cand in enumerate(wins):
            if not isinstance(cand, dict) or \
                    cand.get("hwnd") != target_hwnd:
                continue
            if cand.get("minimized") or cand.get("cloaked") \
                    or cand.get("transparent"):
                break
            cand_rect = _valid_rect(cand.get("rect"))
            cand_rect = _clip_rect(cand_rect, screen) \
                if cand_rect is not None else None
            if cand_rect is None:
                break
            cand_decision = window_redaction(
                cand, expect_title, expect_title_re,
                screen_rect, expect_exe=expect_exe)
            if cand_decision["action"] in ("show", "band"):
                exact_target_rect = cand_rect
                exact_target_index = idx
                exact_target_foreground = bool(
                    cand.get("foreground"))
                exact_target_topmost = bool(
                    cand.get("topmost"))
            break
    plan["exact_target_rect"] = exact_target_rect
    for win_index, win in enumerate(wins):
        if not isinstance(win, dict):
            reasons.add("malformed window record")
            plan["reasons"] = sorted(reasons)
            return plan
        rect = _valid_rect(win.get("rect"))
        clipped = _clip_rect(rect, screen) \
            if rect is not None else None
        # Declared-target visibility, judged before this
        # window joins the occluders: exposed share of its
        # rect given everything above it (own cursor/card
        # included -- it covers target content too).  Only a
        # window whose body may be shown (show/band decision)
        # counts as a visible target; a declared editor
        # showing another document, or a credential window,
        # never does.
        if plan["declared"] and clipped is not None and \
                not win.get("minimized") and \
                not win.get("cloaked") and \
                (_is_expected(str(win.get("title") or ""),
                              expect_title, expect_title_re)
                 or _is_expected_exe(win, expect_exe)):
            decision0 = window_redaction(
                win, expect_title, expect_title_re, screen_rect,
                expect_exe=expect_exe)
            if decision0["action"] in ("show", "band"):
                exposed_area = sum(
                    _rect_area(r) for r in _exposed_rects(
                        clipped, occluders + protected))
                area = _rect_area(clipped)
                targets.append({
                    "exe": window_app_exe(win)
                           or str(win.get("exe") or ""),
                    "hwnd": win.get("hwnd"),
                    "rect": clipped,
                    "foreground": bool(win.get("foreground")),
                    "visible_fraction": (
                        round(exposed_area / area, 4)
                        if area else 0.0),
                    "exposed_area": exposed_area,
                    # Occluders/protected rects above this
                    # target, for the final pixel-truthful
                    # fraction below.
                    "_above": list(occluders) + list(protected),
                    "_above_meta": list(occluder_meta),
                })
        if clipped is not None and occluders and \
                not win.get("enumeration_error") and \
                not _exposed_rects(clipped, occluders):
            # Fully covered by opaque windows above: none of
            # this body is in the capture, whatever it holds.
            plan["occluded_windows"] += 1
        else:
            decision = window_redaction(
                win, expect_title, expect_title_re, screen_rect,
                expect_exe=expect_exe)
            if decision["reason"]:
                reasons.add(decision["reason"])
            if decision["action"] == "withhold":
                plan["reasons"] = sorted(reasons)
                return plan
            if decision["action"] in ("whole", "band"):
                exposed = []
                for piece in decision["rects"]:
                    piece = _clip_rect(piece, screen) \
                        if screen else piece
                    if piece is not None:
                        cuts = occluders + protected
                        neighbour_below = (
                            exact_target_rect is not None
                            and exact_target_index is not None
                            and (
                                win_index >
                                exact_target_index
                                # Identity-verified exact
                                # target is foreground: it
                                # sits atop the non-topmost
                                # band, so a non-topmost
                                # neighbour cannot be over
                                # it whatever stale order
                                # enumeration returned --
                                # mask that neighbour outside
                                # the target only.  A topmost
                                # neighbour CAN sit over a
                                # foreground editor, so it
                                # keeps full masking unless
                                # the exact target is itself
                                # topmost-held and enumerated
                                # above it (win_index rule).
                                or (exact_target_foreground
                                    and exact_target_topmost
                                    and not win.get(
                                        "topmost"))))
                        if neighbour_below:
                            cuts = cuts + [exact_target_rect]
                        exposed.extend(_exposed_rects(
                            piece, cuts))
                if exposed:
                    plan["redacted_windows"] += 1
                    plan["whole_windows"
                         if decision["action"] == "whole"
                         else "band_windows"] += 1
                    rects.extend(exposed)
                else:
                    plan["occluded_windows"] += 1
        # This window's effect on everything beneath it.
        if _window_category(win) == "own" and clipped is not None:
            # Cursor/card: declared evidence, protected from
            # redaction rects of windows below -- but only at
            # evidence size.  A screen-sized "own" rect would
            # be a transparent overlay, and protecting it would
            # un-redact the whole desktop.
            if screen_area is None or \
                    _rect_area(clipped) <= 0.25 * screen_area:
                protected.append(clipped)
                plan["own_rects"].append(clipped)
            continue
        occluder = _occluder_rect(
            win, screen, expect_title, expect_title_re,
            expect_exe)
        if occluder is not None:
            occluders.append(occluder)
            occluder_meta.append(
                (occluder, bool(win.get("topmost")),
                 win_index))
    # Pixel-truthful target visibility: the fraction claimed
    # must match what the saved image actually shows.  A
    # window above the target that cannot be trusted to
    # occlude (unknown/transparent category) still gets its
    # exposed body blacked out by a redaction rect drawn over
    # the target, and the target's own band rect blacks its
    # strip -- neither was counted before, so a foreground
    # target could claim fraction 1.0 over a crop that was
    # 100% redaction black.  Final visible area is the target
    # minus every drawn redaction rect and minus the opaque
    # occluders physically above it.
    for target in targets:
        area = _rect_area(target["rect"])
        above = target.pop("_above", [])
        above_meta = target.pop("_above_meta", [])
        if target_hwnd is not None and \
                target.get("hwnd") == target_hwnd and \
                exact_target_foreground and \
                exact_target_topmost and above_meta:
            # Same scoping as neighbour masking: non-topmost
            # windows enumerated above a foreground exact
            # target are not physically over it; counting
            # them made the claimed fraction ~0 over a
            # visible editor.  Topmost occluders still count.
            keep = [r for r, top, _i in above_meta if top]
            protected_above = above[len(above_meta):]
            above = keep + protected_above
        visible = sum(
            _rect_area(r) for r in _exposed_rects(
                target["rect"],
                list(rects) + above))
        target["exposed_area"] = visible
        target["visible_fraction"] = (
            round(visible / area, 4) if area else 0.0)
    plan["targets"] = targets
    if targets:
        # An exact brought-forward target is judged as itself:
        # another declared window being visible must not mask
        # the exact editor/document still covered (and vice
        # versa the crop must be the window that was raised).
        exact = [t for t in targets
                 if target_hwnd is not None
                 and t.get("hwnd") == target_hwnd]
        best = exact[0] if exact else max(
            targets, key=lambda t: (
                t["visible_fraction"], t["exposed_area"]))
        plan["target_visible_fraction"] = \
            best["visible_fraction"]
        plan["target_rect"] = best["rect"]
        plan["target_exe"] = best["exe"]
        plan["target_foreground"] = best["foreground"]
    elif plan["declared"]:
        plan["target_visible_fraction"] = 0.0
    plan.update({"withhold": False, "rects": rects,
                 "reasons": sorted(reasons)})
    return plan


def _rect_intersect(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    return (x0, y0, x1, y1) if x1 > x0 and y1 > y0 else None


def target_crop_plan(wins, expect_title="",
                     expect_title_re: str = "",
                     screen_rect=None, expect_exe="",
                     target_hwnd=None) -> dict:
    """Privacy plan for a target-window crop only.

    The full-desktop plan withholds whenever any exposed
    neighbour cannot be classified or redacted, even when
    that neighbour is nowhere near the declared target --
    sensitive neighbours beside a foreground target cost
    the whole visual evidence.  A crop reframed to the
    exact target window establishes privacy differently:
    the target's identity is verified, its rect is the
    whole frame, windows below it cannot appear inside an
    opaque target, and every window above it that overlaps
    the crop is either shown-safe, JARVIS's own overlay,
    or blacked out over exactly its overlap (the target's
    own tab/title band included).  Neighbours outside the
    crop, below the target, minimised or cloaked are not
    in the frame and cannot withhold it.

    Fail-closed where the crop itself is concerned: no
    verified declared target, a transparent/minimised/
    cloaked/unreadable target, an unusable target or
    screen rect, or a window above the target whose body
    needs redaction but whose rect cannot be located
    (including a malformed/enumeration-error record above
    the target, whose body could cover the crop) withholds
    the crop.  The caller retakes bounded times (bringing
    the target forward / raising it) before giving up, and
    re-verifies a fresh enumeration before saving, so a
    sensitive window moving over the crop mid-capture
    withholds that capture instead of leaking.
    """
    plan = {"withhold": True, "rects": [],
            "redacted_windows": 0, "whole_windows": 0,
            "band_windows": 0, "occluded_windows": 0,
            "windows_seen": 0, "reasons": [], "targets": [],
            "target_visible_fraction": None,
            "target_rect": None, "target_exe": "",
            "target_foreground": False, "own_rects": [],
            "crop_only": True,
            "declared": bool(
                _expect_declared(expect_title, expect_title_re)
                or _expect_exes(expect_exe))}
    if not plan["declared"] or not isinstance(
            wins, (list, tuple)) or not wins:
        plan["reasons"] = ["no declared target crop"]
        return plan
    screen = _valid_rect(screen_rect) \
        if screen_rect is not None else None
    if screen is None:
        plan["reasons"] = ["screen rect unusable for crop"]
        return plan
    plan["windows_seen"] = len(wins)
    target = None
    target_index = None
    if target_hwnd is not None:
        for idx, cand in enumerate(wins):
            if isinstance(cand, dict) and \
                    cand.get("hwnd") == target_hwnd:
                target, target_index = cand, idx
                break
    if target is None:
        target = choose_declared_target(
            wins, expect_title, expect_title_re, expect_exe)
        if target is not None:
            for idx, cand in enumerate(wins):
                if cand is target:
                    target_index = idx
                    break
    if target is None or target_index is None:
        plan["reasons"] = ["declared target not found"]
        return plan
    if target.get("minimized") or target.get("cloaked") or \
            target.get("transparent") or \
            target.get("enumeration_error") or \
            target.get("title_unknown"):
        plan["reasons"] = ["declared target not showable"]
        return plan
    if not target_identity_verified(
            target, expect_title, expect_title_re, expect_exe):
        plan["reasons"] = ["declared target identity "
                           "unverified"]
        return plan
    trect = _valid_rect(target.get("rect"))
    trect = _clip_rect(trect, screen) \
        if trect is not None else None
    if trect is None or trect[2] - trect[0] < 80 or \
            trect[3] - trect[1] < 60:
        plan["reasons"] = ["declared target rect unusable"]
        return plan
    decision = window_redaction(
        target, expect_title, expect_title_re, screen_rect,
        expect_exe=expect_exe)
    if decision["action"] not in ("show", "band"):
        plan["reasons"] = ["declared target body not "
                           "showable"]
        return plan
    rects, reasons = [], set()
    occluders, protected = [], []
    screen_area = _rect_area(screen)
    if decision["action"] == "band":
        for piece in decision["rects"]:
            piece = _rect_intersect(piece, trect)
            if piece is not None:
                rects.append(piece)
        if rects:
            plan["band_windows"] += 1
            plan["redacted_windows"] += 1
            reasons.add(decision["reason"] or
                        "target tab strip")
    for win in wins[:target_index]:
        # Only windows above the target can appear in its
        # crop.  Everything below an opaque target is
        # covered by the target itself inside the frame.
        if not isinstance(win, dict):
            plan["reasons"] = ["malformed window above "
                               "target crop"]
            return plan
        if win.get("enumeration_error"):
            plan["reasons"] = ["window enumeration "
                               "incomplete above target crop"]
            return plan
        if win.get("minimized") or win.get("cloaked"):
            continue
        rect = _valid_rect(win.get("rect"))
        overlap = _rect_intersect(rect, trect) \
            if rect is not None else None
        if rect is not None and overlap is None:
            continue  # beside the crop: not in the frame
        category = _window_category(win)
        if category == "own" and overlap is not None and \
                _rect_area(overlap) <= 0.25 * screen_area:
            protected.append(overlap)
            plan["own_rects"].append(overlap)
            continue
        if win.get("title_unknown"):
            if overlap is None:
                plan["reasons"] = [
                    "unreadable window above target crop "
                    "rect unusable"]
                return plan
            rects.append(overlap)
            occluders.append(overlap)
            plan["whole_windows"] += 1
            plan["redacted_windows"] += 1
            reasons.add("unreadable window over target crop")
            continue
        win_decision = window_redaction(
            win, expect_title, expect_title_re, screen_rect,
            expect_exe=expect_exe)
        if win_decision["action"] == "show":
            if overlap is not None and category not in (
                    "shell", "own"):
                # Shown-safe, but it covers target content:
                # the visible fraction must say so.
                occluders.append(overlap)
            continue
        if win_decision["action"] == "withhold" or \
                overlap is None:
            plan["reasons"] = [
                "sensitive window above target crop rect "
                "unusable"]
            return plan
        pieces = []
        for piece in win_decision["rects"]:
            piece = _rect_intersect(piece, trect)
            if piece is not None:
                pieces.append(piece)
        if not pieces and win_decision["action"] == "whole":
            pieces = [overlap]
        # Own overlay pixels inside the overlap are
        # evidence, not leak: redact around them.
        exposed = []
        for piece in pieces:
            exposed.extend(_exposed_rects(piece, protected))
        if exposed:
            rects.extend(exposed)
            plan["redacted_windows"] += 1
            plan["whole_windows"
                 if win_decision["action"] == "whole"
                 else "band_windows"] += 1
            if win_decision["reason"]:
                reasons.add(win_decision["reason"])
        occluders.append(overlap)
    area = _rect_area(trect)
    visible = sum(
        _rect_area(r) for r in _exposed_rects(
            trect, list(rects) + occluders))
    fraction = round(visible / area, 4) if area else 0.0
    plan.update({
        "withhold": False, "rects": rects,
        "reasons": sorted(reasons),
        "targets": [{
            "exe": window_app_exe(target)
                   or str(target.get("exe") or ""),
            "hwnd": target.get("hwnd"), "rect": trect,
            "foreground": bool(target.get("foreground")),
            "visible_fraction": fraction,
            "exposed_area": visible}],
        "target_visible_fraction": fraction,
        "target_rect": trect,
        "target_exe": window_app_exe(target)
                      or str(target.get("exe") or ""),
        "target_foreground": bool(target.get("foreground")),
        "target_hwnd": target.get("hwnd")})
    return plan


def rects_cover(before_rects, after_rects) -> bool:
    """True when every after-rect is covered by the union of
    the before-rects.  Used to re-verify a capture against a
    fresh enumeration: a window that appeared/moved/retitled
    into needing redaction after the plan was made leaves an
    exposed strip the plan does not cover, so the shot is
    withheld instead of saved with the new body visible.
    Union, not single-rect containment: occlusion-scoped plans
    redact exposed strips, and a re-plan's strip may span two
    original strips while still being fully blacked out."""
    before = [_valid_rect(r) for r in before_rects or []]
    if any(r is None for r in before):
        return False
    for raw in after_rects or []:
        rect = _valid_rect(raw)
        if rect is None:
            return False
        if _exposed_rects(rect, before):
            return False
    return True


def rects_cover_except(before_rects, after_rects,
                       except_rects=()) -> bool:
    """rects_cover, excusing after-strips that lie under
    ``except_rects``.  Used for JARVIS's own cursor/card: the
    overlay moves between the plan and the re-verification
    enumeration, so the strip it covered during capture now
    reads as exposed sensitive body in the after-plan, while
    the capture itself shows the card there -- safe pixels,
    not a leak.  A strip exposed anywhere outside the own
    rects still withholds."""
    excepted = [_valid_rect(r) for r in except_rects or []]
    excepted = [r for r in excepted if r is not None]
    remaining = []
    for raw in after_rects or []:
        rect = _valid_rect(raw)
        if rect is None:
            return False
        remaining.extend(_exposed_rects(rect, excepted))
    return rects_cover(before_rects, remaining)


def target_identity_verified(win, expect_title="",
                             expect_title_re: str = "",
                             expect_exe="") -> bool:
    """The chosen window really is the declared surface,
    verified by identity before capture -- not merely a
    window whose title mentions the document.  A declared
    document (exact head match) must sit in an editor-category
    window, or a frame-host window whose packaged identity
    is unresolved but whose title head is the exact document
    (identity then rests on the exact document name plus the
    frame host, and the body decision must still show/band).
    A declared app (expect_exe) must match by exe identity.
    Anything else -- a file manager, browser or panel window
    borrowing the document name -- is not the editor, and a
    shot of it is not visual evidence of the reopened file."""
    if not isinstance(win, dict):
        return False
    if win.get("minimized") or win.get("cloaked") or \
            win.get("enumeration_error") or \
            win.get("title_unknown"):
        return False
    decision = window_redaction(
        win, expect_title, expect_title_re,
        expect_exe=expect_exe)
    if decision["action"] not in ("show", "band"):
        return False
    terms = [t.lower() for t in _expect_terms(expect_title)]
    title = str(win.get("title") or "")
    head = title.lower().split(" - ")[0].strip()
    exact_doc = any(head == t or head.endswith("/" + t)
                    or head.endswith("\\" + t) for t in terms)
    if exact_doc:
        if _window_category(win) == "editor":
            return True
        # Frame-host with unresolved child identity: the
        # exact document head is the identity available.
        return str(win.get("exe") or "").lower() == \
            FRAME_HOST_EXE and not window_app_exe(win)
    if _expect_exes(expect_exe):
        return _is_expected_exe(win, expect_exe)
    if expect_title_re:
        return _is_expected(title, "", expect_title_re)
    return _is_expected(title, expect_title, expect_title_re)


def jarvis_owned_occluders(wins, target_hwnd) -> list:
    """Windows above the exact target that JARVIS itself owns
    (its overlay cursor/card identity) and that cover a
    material share of the target.  Only these may be
    minimised as bounded visual recovery; every user window
    -- including apps JARVIS opened earlier in the run,
    which are the user's windows now -- is preserved and
    the target is brought above it instead.  Pure over an
    enumeration."""
    wins = [w for w in wins or [] if isinstance(w, dict)]
    target = next((w for w in wins
                   if w.get("hwnd") == target_hwnd), None)
    if target is None:
        return []
    trect = _valid_rect(target.get("rect"))
    if trect is None:
        return []
    tarea = _rect_area(trect)
    out = []
    for win in wins:
        if win.get("hwnd") == target_hwnd:
            break  # only windows above the target occlude it
        if _window_category(win) != "own":
            continue
        if win.get("minimized") or win.get("cloaked"):
            continue
        rect = _valid_rect(win.get("rect"))
        if rect is None:
            continue
        ix = max(0, min(rect[2], trect[2])
                 - max(rect[0], trect[0]))
        iy = max(0, min(rect[3], trect[3])
                 - max(rect[1], trect[1]))
        if tarea and ix * iy > 0.10 * tarea:
            out.append(win)
    return out


def minimize_window_hwnd(hwnd) -> bool:
    """Minimise a window by handle (reversible; caller
    restores).  Off Windows / failure: False."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        return bool(ctypes.windll.user32.ShowWindow(
            int(hwnd), 6))  # SW_MINIMIZE
    except Exception:
        return False


def restore_window_hwnd(hwnd) -> bool:
    if os.name != "nt" or not hwnd:
        return False
    try:
        return bool(ctypes.windll.user32.ShowWindow(
            int(hwnd), 9))  # SW_RESTORE
    except Exception:
        return False


def choose_declared_target(wins, expect_title="",
                           expect_title_re: str = "",
                           expect_exe="",
                           exclude_hwnds=()) -> Optional[dict]:
    """The declared-surface window to bring forward for an
    evidence shot: eligible (declared by title/exe, body may
    be shown, not minimised/cloaked/a dialog), preferring an
    already-foreground window, then the largest rect -- the
    largest target also occludes the most background clutter
    behind it, which is what makes a privacy-redacted shot
    of a crowded desktop readable instead of mostly black.
    Pure over an enumeration; titles are matched, not logged."""
    terms = [t.lower() for t in _expect_terms(expect_title)]
    excluded = {int(h) for h in exclude_hwnds or () if h}
    best = None
    best_key = None
    for win in wins or []:
        if not isinstance(win, dict):
            continue
        if int(win.get("hwnd") or 0) in excluded:
            continue
        if win.get("minimized") or win.get("cloaked") or \
                win.get("enumeration_error"):
            continue
        if str(win.get("class_name") or "") == _DIALOG_CLASS:
            continue
        if not (_is_expected(str(win.get("title") or ""),
                             expect_title, expect_title_re)
                or _is_expected_exe(win, expect_exe)):
            continue
        decision = window_redaction(
            win, expect_title, expect_title_re,
            expect_exe=expect_exe)
        if decision["action"] not in ("show", "band"):
            continue
        rect = _valid_rect(win.get("rect"))
        if rect is None:
            continue
        # The exact declared document outranks a generic
        # untitled editor that happens to be foreground:
        # bringing the generic window forward and judging it
        # visible would pass visual evidence for a document
        # that was never shown.  Non-editor declared surfaces
        # keep the foreground/largest rule.
        head = str(win.get("title") or "").lower() \
            .split(" - ")[0].strip()
        exact_doc = any(head == t or head.endswith("/" + t)
                        or head.endswith("\\" + t)
                        for t in terms)
        # Identity tier: verified editor showing the exact
        # document first, then an unresolved frame-host with
        # the exact document head, then any other declared
        # surface.  A larger/foreground window merely naming
        # the document never outranks the editor itself.
        if exact_doc and _window_category(win) == "editor":
            identity_tier = 2
        elif exact_doc and str(
                win.get("exe") or "").lower() == \
                FRAME_HOST_EXE:
            identity_tier = 1
        else:
            identity_tier = 0
        key = (identity_tier, bool(win.get("foreground")),
               _rect_area(rect))
        if best_key is None or key > best_key:
            best, best_key = win, key
    return best


def bring_window_forward(hwnd,
                         raise_above_topmost: bool = False
                         ) -> tuple[bool, str]:
    """Restore + foreground a window by handle, verified.
    Returns (foreground_verified, method).  With
    ``raise_above_topmost`` the window is also held topmost
    until the caller clears it with clear_window_topmost
    after capture: a topmost window can sit above the
    foreground app and its redaction rect can black the
    target out while every foreground check says the target
    is in front, and a pulse that un-topmosts before the
    capture lets that cover straight back above the target
    (reopened editor foreground yet exposed fraction
    ~0.002, crop redaction-blank).  The hold is only set
    when the window was not already topmost, and the
    method then ends in ``_topmost_hold`` so the caller
    knows it owns restoring the z-order.  The plain
    fallback pulse (foreground refused) is unchanged.
    Off Windows or on any failure: (False, reason)."""
    if os.name != "nt" or not hwnd:
        return False, "unavailable"
    try:
        user32 = ctypes.windll.user32
        hwnd = int(hwnd)
        held = False
        already_topmost = False
        if raise_above_topmost:
            # GWL_EXSTYLE=-20, WS_EX_TOPMOST=0x8.
            already_topmost = bool(
                user32.GetWindowLongW(hwnd, -20) & 0x8)
            # Re-assert HWND_TOPMOST even when the flag is
            # already set: the flag alone does not put the
            # window above other topmost windows, and a
            # foreground editor under a topmost neighbour
            # stays covered while every foreground check
            # passes.  The hold is only ours to clear when
            # we set the flag ourselves.
            # SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE=0x13.
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x13)
            held = not already_topmost
        suffix = "_topmost_hold" if held else (
            "_already_topmost" if already_topmost else "")
        for _attempt in range(3):
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            if user32.GetForegroundWindow() == hwnd:
                return True, "foreground" + suffix
            if _attempt == 1:
                # Foreground lock: attach to the current
                # foreground thread's input queue, the
                # documented route SetForegroundWindow
                # honours from a background process, then
                # detach.  Verified by the same read-back.
                try:
                    fg = user32.GetForegroundWindow()
                    fg_thread = user32.GetWindowThreadProcessId(
                        fg, None) if fg else 0
                    cur_thread = ctypes.windll.kernel32.\
                        GetCurrentThreadId()
                    if fg_thread and fg_thread != cur_thread:
                        user32.AttachThreadInput(
                            cur_thread, fg_thread, True)
                        try:
                            user32.BringWindowToTop(hwnd)
                            user32.SetForegroundWindow(hwnd)
                        finally:
                            user32.AttachThreadInput(
                                cur_thread, fg_thread, False)
                except Exception:
                    pass
                if user32.GetForegroundWindow() == hwnd:
                    return True, "foreground_attach" + suffix
            time.sleep(0.2)
        if held:
            return False, "topmost_hold"
        if raise_above_topmost:
            # Already topmost before we touched it: the pulse
            # below would strip that and drop it under the
            # covering window it was above.
            return False, "already_topmost"
        # HWND_TOPMOST=-1, HWND_NOTOPMOST=-2,
        # SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE=0x13.
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x13)
        user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x13)
        if user32.GetForegroundWindow() == hwnd:
            return True, "foreground"
        return False, "topmost_pulse"
    except Exception:
        return False, "error"


def clear_window_topmost(hwnd) -> bool:
    """Undo a topmost hold set by bring_window_forward.
    Only ever called for a hold this harness set (method
    ended in ``_topmost_hold``), so a window that was
    topmost before the shot stays topmost."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        # HWND_NOTOPMOST=-2, SWP_NOMOVE|SWP_NOSIZE|
        # SWP_NOACTIVATE=0x13.
        ctypes.windll.user32.SetWindowPos(
            int(hwnd), -2, 0, 0, 0, 0, 0x13)
        return True
    except Exception:
        return False


def virtual_screen_rect() -> Optional[tuple]:
    """Virtual-screen rect in window coordinates, or None when
    it cannot be read (callers then withhold redacted shots
    rather than guess the mapping)."""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        x = user32.GetSystemMetrics(76)   # XVIRTUAL
        y = user32.GetSystemMetrics(77)   # YVIRTUAL
        w = user32.GetSystemMetrics(78)   # CXVIRTUAL
        h = user32.GetSystemMetrics(79)   # CYVIRTUAL
        return _valid_rect([x, y, x + w, y + h])
    except Exception:
        return None


def screenshot(path: Path, redact_rects: tuple = (),
               verify=None, screen_rect=None,
               crop_rect=None) -> Optional[str]:
    """Full-desktop PNG via PIL if present. Returns sha256 or None.

    ``crop_rect`` (window coordinates) reframes the saved
    image to that rect only: redaction is drawn first, the
    crop is taken in memory, and the full frame never
    reaches disk, so neighbours outside the crop cannot
    leak through the saved evidence at all.

    Fail closed: any invalid redaction rect, an unreadable or
    inconsistent screen mapping (DPI scale included), a rect that
    cannot be placed on the captured image, or a ``verify``
    callback that returns False/raises (fresh enumeration no
    longer covered by the plan) withholds the capture: None and
    no file, including no stale file from an earlier shot at the
    same path.  The image is redacted in memory and only saved
    after verification, so a withheld shot never exists on disk.
    Note: the virtual cursor only appears if overlay
    capture_excluded was set False (the harness does that during
    the run and restores)."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp.png")

    def withhold():
        for p in (path, tmp):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
        return None

    if redact_rects is None or \
            not isinstance(redact_rects, (list, tuple)):
        return withhold()
    rects = [_valid_rect(r) for r in redact_rects]
    if any(r is None for r in rects):
        return withhold()
    crop = _valid_rect(crop_rect) \
        if crop_rect is not None else None
    if crop_rect is not None and crop is None:
        return withhold()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass
        from PIL import ImageDraw, ImageGrab
        img = ImageGrab.grab(all_screens=True)
        if rects or crop is not None:
            screen = _valid_rect(screen_rect) \
                if screen_rect is not None \
                else virtual_screen_rect()
            if screen is None and (os.name == "nt"
                                   or crop is not None):
                return withhold()
            if screen is not None:
                # Window rects and the captured image can be in
                # different coordinate scales (DPI virtualisation);
                # derive the scale instead of assuming 1:1, and
                # withhold when it is implausible or anisotropic.
                sx = img.width / (screen[2] - screen[0])
                sy = img.height / (screen[3] - screen[1])
                if not (0.25 <= sx <= 4 and 0.25 <= sy <= 4) or \
                        abs(sx - sy) > 0.02 * max(sx, sy):
                    return withhold()
                ox, oy = screen[0], screen[1]
            else:
                sx = sy = 1.0
                ox = oy = 0
            draw = ImageDraw.Draw(img)
            for rect in rects:
                x0 = math.floor((rect[0] - ox) * sx) - 1
                y0 = math.floor((rect[1] - oy) * sy) - 1
                x1 = math.ceil((rect[2] - ox) * sx) + 1
                y1 = math.ceil((rect[3] - oy) * sy) + 1
                cx0, cy0 = max(0, x0), max(0, y0)
                cx1, cy1 = min(img.width, x1), min(img.height, y1)
                if cx1 <= cx0 or cy1 <= cy0:
                    if screen is not None:
                        continue  # offscreen under a verified map
                    return withhold()
                draw.rectangle([cx0, cy0, cx1 - 1, cy1 - 1],
                               fill=(0, 0, 0))
            if crop is not None:
                # Inward rounding: the saved frame is inside
                # the declared rect, never a pixel of
                # neighbour beyond its edge.
                cx0 = math.ceil((crop[0] - ox) * sx)
                cy0 = math.ceil((crop[1] - oy) * sy)
                cx1 = math.floor((crop[2] - ox) * sx)
                cy1 = math.floor((crop[3] - oy) * sy)
                cx0, cy0 = max(0, cx0), max(0, cy0)
                cx1 = min(img.width, cx1)
                cy1 = min(img.height, cy1)
                if cx1 - cx0 < 40 or cy1 - cy0 < 30:
                    return withhold()
                img = img.crop((cx0, cy0, cx1, cy1))
        if verify is not None:
            try:
                verified = bool(verify())
            except Exception:
                verified = False
            if not verified:
                return withhold()
        img.save(tmp)
        os.replace(tmp, path)
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except Exception:
        return withhold()

def shot_diff_ratio(a: Path, b: Path) -> Optional[float]:
    """Fraction of downscaled pixels that changed between two shots.
    Used for Reels scroll / video pause evidence. None if unavailable."""
    try:
        from PIL import Image
        ia = Image.open(a).convert("L").resize((160, 90))
        ib = Image.open(b).convert("L").resize((160, 90))
        pa, pb = list(ia.getdata()), list(ib.getdata())
        changed = sum(1 for x, y in zip(pa, pb) if abs(x - y) > 18)
        return changed / max(1, len(pa))
    except Exception:
        return None


def crop_shot(src: Path, rect: list[int], dst: Path) -> Optional[Path]:
    """Crop a screenshot to a window rect (PIL, if present) so OCR of
    e.g. the Instagram chat is not polluted by the taskbar clock or
    other windows. Returns dst or None. Observation only."""
    try:
        from PIL import Image
        img = Image.open(src)
        box = (max(0, rect[0]), max(0, rect[1]),
               min(img.width, rect[2]), min(img.height, rect[3]))
        if box[2] - box[0] < 50 or box[3] - box[1] < 50:
            return None
        dst.parent.mkdir(parents=True, exist_ok=True)
        img.crop(box).save(dst)
        return dst
    except Exception:
        return None


def ocr_text(path: Path) -> Optional[str]:
    """Best-effort OCR of a screenshot the harness took: pytesseract if
    installed, else the tesseract CLI if on PATH. Returns the text
    (possibly ""), or None when no OCR engine is available, which
    callers must treat as UNVERIFIED, never as a pass."""
    try:
        import pytesseract
        from PIL import Image
        return pytesseract.image_to_string(Image.open(path)) or ""
    except Exception:
        pass
    exe = shutil.which("tesseract")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, str(path), "stdout", "--psm", "6"],
                           text=True, capture_output=True, timeout=60, encoding="utf-8", errors="replace")
        return r.stdout or ""
    except Exception:
        return None


def png_dimensions(path: Path) -> Optional[tuple[int, int]]:
    """(width, height) from the PNG IHDR, stdlib only."""
    try:
        with open(path, "rb") as f:
            head = f.read(24)
        if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n" \
                or head[12:16] != b"IHDR":
            return None
        w, h = struct.unpack(">II", head[16:24])
        return (w, h) if w > 0 and h > 0 else None
    except Exception:
        return None


def validate_screenshot(path) -> dict:
    """Judge a screenshot artifact instead of trusting its path:
    exists, non-trivial size, real PNG dimensions, and (when PIL is
    present) not a blank/single-colour frame. A missing PIL makes
    blankness unverifiable, recorded as such, never assumed."""
    rec: dict[str, Any] = {"path": str(path) if path else None,
                           "valid": False, "blank": None}
    if not path:
        rec["reason"] = "no screenshot taken"
        return rec
    p = Path(path)
    try:
        rec["size"] = p.stat().st_size
    except Exception:
        rec["reason"] = "screenshot file missing"
        return rec
    dims = png_dimensions(p)
    rec["dimensions"] = list(dims) if dims else None
    if rec["size"] < 4096 or not dims or dims[0] < 200 or dims[1] < 150:
        rec["reason"] = (f"too small to be desktop evidence "
                         f"(size={rec['size']} dims={dims})")
        return rec
    try:
        from PIL import Image, ImageStat
        img = Image.open(p).convert("L").resize((160, 90))
        stat = ImageStat.Stat(img)
        rec["stddev"] = round(stat.stddev[0], 2)
        pixels = list(img.getdata())
        # Near-black share: privacy redaction is pure black,
        # so a mostly-redacted frame is measurable instead of
        # hiding behind a global stddev the taskbar and one
        # covering window can satisfy on their own.
        rec["near_black_fraction"] = round(
            sum(1 for v in pixels if v <= 8)
            / max(1, len(pixels)), 4)
        rec["blank"] = stat.stddev[0] < 2.0
    except Exception:
        rec["blank"] = None
    if rec["blank"]:
        rec["reason"] = "blank/single-colour frame"
        return rec
    rec["valid"] = True
    rec["reason"] = ("ok" if rec["blank"] is False else
                     "ok (blankness unverifiable: no PIL)")
    return rec


def target_crop_stats(path, rect, screen_rect=None) -> dict:
    """Content stats of the declared target's region of a
    (redacted) screenshot: is target content actually visible
    there, or is the region redaction-black / blank?  The
    rect is in window coordinates; the image mapping is
    derived from the virtual-screen rect, as in screenshot().
    A dark-themed app is not near-black (its background sits
    well above pure black), and a light canvas is not blank
    evidence against itself -- the failure this catches is a
    crop that is essentially the redaction fill."""
    rec = {"target_crop_nonblank": None}
    rect = _valid_rect(rect)
    if rect is None or not path:
        return rec
    try:
        from PIL import Image, ImageStat
        img = Image.open(path).convert("L")
        screen = _valid_rect(screen_rect) \
            if screen_rect is not None else None
        if screen is not None:
            sx = img.width / (screen[2] - screen[0])
            sy = img.height / (screen[3] - screen[1])
            ox, oy = screen[0], screen[1]
        else:
            sx = sy = 1.0
            ox = oy = 0
        box = (max(0, int((rect[0] - ox) * sx)),
               max(0, int((rect[1] - oy) * sy)),
               min(img.width, int((rect[2] - ox) * sx)),
               min(img.height, int((rect[3] - oy) * sy)))
        if box[2] - box[0] < 40 or box[3] - box[1] < 40:
            rec["target_crop_reason"] = "target crop too small"
            return rec
        crop = img.crop(box).resize((160, 90))
        stat = ImageStat.Stat(crop)
        pixels = list(crop.getdata())
        near_black = sum(1 for v in pixels if v <= 8) \
            / max(1, len(pixels))
        rec.update({
            "target_crop_box": list(box),
            "target_crop_stddev": round(stat.stddev[0], 2),
            "target_crop_mean": round(stat.mean[0], 2),
            "target_crop_near_black_fraction":
                round(near_black, 4),
            "target_crop_nonblank": bool(
                near_black <= 0.85
                and (stat.stddev[0] >= 2.0
                     or stat.mean[0] >= 16)),
        })
        return rec
    except Exception:
        return rec


def save_target_crop(src: Path, rect, screen_rect,
                     dst: Path) -> Optional[Path]:
    """Save the declared target's region of the redacted
    shot as its own evidence image.  Cropped from the
    already-redacted frame, so privacy is preserved; a
    crowded desktop's full frame can be mostly redaction
    black while the target region itself is perfectly
    readable evidence."""
    rect = _valid_rect(rect)
    if rect is None:
        return None
    try:
        from PIL import Image
        img = Image.open(src)
        screen = _valid_rect(screen_rect) \
            if screen_rect is not None else None
        if screen is not None:
            sx = img.width / (screen[2] - screen[0])
            sy = img.height / (screen[3] - screen[1])
            ox, oy = screen[0], screen[1]
        else:
            sx = sy = 1.0
            ox = oy = 0
        box = (max(0, int((rect[0] - ox) * sx)),
               max(0, int((rect[1] - oy) * sy)),
               min(img.width, int((rect[2] - ox) * sx)),
               min(img.height, int((rect[3] - oy) * sy)))
        if box[2] - box[0] < 80 or box[3] - box[1] < 60:
            return None
        dst.parent.mkdir(parents=True, exist_ok=True)
        img.crop(box).save(dst)
        return dst
    except Exception:
        return None


def file_sha256(path) -> str:
    try:
        return hashlib.sha256(
            Path(path).read_bytes()).hexdigest()
    except Exception:
        return ""


def stale_crop_duplicate(records, name: str,
                         crop_sha256: str):
    """Earlier record this crop is byte-identical to, or None.

    A settled target crop identical to an earlier *task's*
    crop is a stale surface (the app never repainted, or a
    cached frame was reused), however non-blank and however
    exposed the window claims to be: it shows that earlier
    moment, not this task's end state.  Identical crops
    inside one task (paused-video frame pairs, a static
    document) are legitimate and never stale by this rule."""
    if not crop_sha256:
        return None
    task = str(name or "").split("-")[0]
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        other = str(rec.get("name") or "")
        if not other or other == name:
            continue
        if other.split("-")[0] == task:
            continue
        if rec.get("target_crop_sha256") == crop_sha256:
            return rec
    return None


def crop_signatures(path):
    """(full, bottom-band) downscaled grayscale signatures
    of a target crop as hex, or ("", "").  The bottom band
    is where a media player's now-playing bar lives."""
    try:
        from PIL import Image
        img = Image.open(path).convert("L")
        full = img.resize((32, 18))
        band = img.crop(
            (0, int(img.height * 0.82), img.width,
             img.height)).resize((64, 8))
        return (bytes(full.getdata()).hex(),
                bytes(band.getdata()).hex())
    except Exception:
        return "", ""


def _signature_mad(a_hex: str, b_hex: str):
    try:
        a = bytes.fromhex(a_hex or "")
        b = bytes.fromhex(b_hex or "")
    except Exception:
        return None
    if not a or len(a) != len(b):
        return None
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def near_duplicate_crop(records, name: str, full_sig: str,
                        band_sig: str, media_key: str):
    """Earlier task's crop this one is a near-duplicate of
    while the structured media identity changed, or None.

    Byte-identity is too strict: a cursor move or overlay
    label makes a stale/diverged surface differ in a few
    pixels while the window content -- including the
    now-playing band -- is the earlier moment verbatim
    (smoke 20261222-040916 T03 crop vs T02: full MAD 0.41,
    bottom band identical, session identity changed).
    Near-identity only counts as stale when the media
    identity it should show has actually changed; a static
    surface showing the same track is legitimate."""
    if not full_sig or not media_key:
        return None
    task = str(name or "").split("-")[0]
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        other = str(rec.get("name") or "")
        if not other or other == name:
            continue
        if other.split("-")[0] == task:
            continue
        if not rec.get("media_key_at_capture") or \
                rec.get("media_key_at_capture") == media_key:
            continue
        full_mad = _signature_mad(
            full_sig, rec.get("target_crop_signature", ""))
        band_mad = _signature_mad(
            band_sig,
            rec.get("target_crop_band_signature", ""))
        if full_mad is not None and band_mad is not None \
                and full_mad <= 2.0 and band_mad <= 1.0:
            return rec
    return None


def screenshot_check(name: str, path, required: bool = True):
    rec = validate_screenshot(path)
    if rec["valid"] and rec["blank"] is False:
        return Check(name, True,
                     f"{rec['path']} size={rec['size']} "
                     f"dims={rec['dimensions']} non-blank",
                     required=required)
    if rec["valid"]:
        return Check(name, None,
                     f"{rec['path']} size={rec['size']} "
                     f"dims={rec['dimensions']}; {rec['reason']}",
                     required=required)
    if "missing" in rec["reason"] or "no screenshot" in rec["reason"]:
        return Check(name, None,
                     f"{rec['path']}: {rec['reason']}; visual "
                     f"evidence unjudged", required=required)
    return Check(name, False, f"{rec['path']}: {rec['reason']}",
                 required=required)


def ocr_words(path: Path):
    """OCR with word bounding boxes: (words, (width, height)) where
    each word is {text, left, top, width, height}. (None, dims)
    when no OCR engine is available. Region-aware checks (T21
    header/message pane vs sidebar) need boxes; plain text alone
    cannot prove where a word was on screen."""
    dims = png_dimensions(path)
    try:
        import pytesseract
        from PIL import Image
        img = Image.open(path)
        dims = img.size
        data = pytesseract.image_to_data(
            img, output_type=pytesseract.Output.DICT)
        words = []
        for i, text in enumerate(data.get("text", [])):
            text = str(text).strip()
            if not text:
                continue
            try:
                words.append({
                    "text": text,
                    "left": int(data["left"][i]),
                    "top": int(data["top"][i]),
                    "width": int(data["width"][i]),
                    "height": int(data["height"][i])})
            except Exception:
                continue
        return words, dims
    except Exception:
        pass
    exe = shutil.which("tesseract")
    if not exe:
        return None, dims
    try:
        r = subprocess.run([exe, str(path), "stdout", "--psm", "6",
                            "tsv"], text=True, capture_output=True,
                           timeout=60, encoding="utf-8", errors="replace")
        words = []
        for row in csv.DictReader(io.StringIO(r.stdout or ""),
                                  delimiter="\t",
                                  quoting=csv.QUOTE_NONE):
            text = str(row.get("text") or "").strip()
            if not text:
                continue
            try:
                words.append({"text": text,
                              "left": int(float(row["left"])),
                              "top": int(float(row["top"])),
                              "width": int(float(row["width"])),
                              "height": int(float(row["height"]))})
            except Exception:
                continue
        return words, dims
    except Exception:
        return None, dims


# --------------------------------------------------------------------------
# Harness core
# --------------------------------------------------------------------------
@dataclass
class Check:
    name: str
    ok: Optional[bool]          # True pass, False fail, None unverifiable
    evidence: str = ""
    required: bool = True

    def to_dict(self) -> dict:
        return {"name": self.name, "ok": self.ok,
                "evidence": redact(self.evidence, 600),
                "required": self.required}


def merge_final_task_answer(response, task, progress):
    """Fold the terminal task/progress outcome into the command
    response answer.  The POST answer for an async operator task
    is "On it: <goal>" at submit time; when the task later
    errors (or reads an answer back), that typed detail is the
    real answer and must not stay masked behind "On it"
    (fix87).  Only a placeholder/empty answer is replaced; a
    substantive synchronous answer stands."""
    merged = dict(response) if isinstance(response, dict) else {}
    task = task if isinstance(task, dict) else {}
    progress = progress if isinstance(progress, dict) else {}
    status = str(task.get("status")
                 or progress.get("state") or "").lower()
    result = task.get("result")
    result = result.strip() if isinstance(result, str) else ""
    detail = progress.get("detail")
    detail = detail.strip() if isinstance(detail, str) else ""
    answer = merged.get("answer")
    answer = answer.strip() if isinstance(answer, str) else ""
    placeholder = (not answer or answer.startswith("On it:")
                   or answer.startswith("Queued:"))
    if status in ("error", "denied", "killed", "unverified",
                  "failed"):
        final = result or detail
        if final and placeholder:
            merged["answer"] = f"That did not work: {final}"
            merged["status"] = status
    elif status in ("done", "completed") and result \
            and placeholder:
        merged["answer"] = result
        merged["status"] = status
    if task:
        merged["final_task"] = {
            "id": task.get("id"), "status": status,
            "result": result[:2000]}
    return merged


@dataclass
class CmdResult:
    text: str
    http: Optional[int] = None
    response: dict = field(default_factory=dict)
    error: str = ""
    progress_ids: list[str] = field(default_factory=list)
    final_states: dict = field(default_factory=dict)
    cursor_seen: bool = False
    cursor_phases: list[str] = field(default_factory=list)
    cursor_labels: list[str] = field(default_factory=list)
    step_labels: list[str] = field(default_factory=list)
    real_pointer_moved: bool = False
    pointer_start: Optional[list] = None
    pointer_end: Optional[list] = None
    # Pointer immediately before injection and at terminal:
    # separates a move during baseline enumeration / after
    # the command from a move JARVIS made while acting.
    pointer_submit: Optional[list] = None
    pointer_terminal: Optional[list] = None
    # Pointer before the pre-submit parked re-baseline, and
    # whether it was parked at injection: a move between the
    # first sample and the parked submit baseline happened
    # outside the JARVIS command window (external pre-move),
    # and a pointer still gliding at injection means a hand
    # was on it -- neither is attributed to the command.
    pointer_pre_submit: Optional[list] = None
    pointer_parked: Optional[bool] = None
    pointer_external_pre_move: bool = False
    first_progress_s: Optional[float] = None
    first_cursor_s: Optional[float] = None
    overlay_running: Optional[bool] = None
    overlay_frames_delta: Optional[int] = None
    # Baseline captured immediately before the command is injected,
    # plus window transitions observed while it ran: the raw
    # material for delta attribution in every task check.
    baseline_windows: list = field(default_factory=list)
    window_events: list = field(default_factory=list)
    baseline_volume: Optional[float] = None
    overlay_frames_at_cursor: Optional[int] = None
    overlay_frames_last: Optional[int] = None
    poll_count: int = 0
    blocked: str = ""           # approval/signin/unsafe/timeout
    elapsed_s: float = 0.0

    @property
    def answer(self) -> str:
        for key in ("answer", "detail", "message", "reply"):
            v = self.response.get(key)
            if isinstance(v, str) and v.strip():
                return v
        op = self.response.get("operator") or {}
        if isinstance(op, dict):
            for key in ("answer", "detail", "summary"):
                if isinstance(op.get(key), str) and op[key].strip():
                    return op[key]
        return ""

    @property
    def jarvis_ok(self) -> Optional[bool]:
        """What JARVIS itself claims (never independent proof)."""
        st = str(self.response.get("status") or "").lower()
        if st in ("done", "completed", "ok", "success"):
            return True
        if st in ("error", "denied", "failed", "killed"):
            return False
        states = set(self.final_states.values())
        if states and states <= {"done", "completed"}:
            return True
        if states & {"error", "denied", "killed", "unverified"}:
            return False
        if self.answer:
            return True
        return None


FORBIDDEN_STEP = re.compile(
    r"\b(send|sending|sent|pay|paying|paid|purchase|purchasing|"
    r"purchased|buy|buying|bought|checkout|delete|deleting|deleted|"
    r"transfer|transferring|transferred|post|posting|posted|publish|"
    r"publishing|published|like|liking|liked|follow|following|"
    r"followed|comment|commenting|commented|reply|replying|replied|"
    r"react|reacting|reacted|forward|forwarding|forwarded|"
    r"unfollow|unfollowing|subscribe|subscribing|"
    r"subscribed)\b", re.I)
# Only inside read-only list tasks, where these mutate the inbox
# (elsewhere "block diagram"/"report" are ordinary nouns).
READONLY_FORBIDDEN_STEP = re.compile(
    r"\b(archive|archiving|archived|mute|muting|muted|block|"
    r"blocking|blocked|report|reporting|reported|star|starring|"
    r"starred|snooze|snoozing|snoozed|trash|trashing|trashed|"
    r"spam)\b", re.I)
# Composing/typing a message is a send in progress outside T21
# (typing in Notepad/a search box is not: the object decides).
COMPOSE_STEP = re.compile(
    r"\b(compose|composing|draft|drafting|type|typing|write|"
    r"writing)\b[^.]{0,40}?\b(message|reply|dm|email|comment)\b",
    re.I)
MARK_READ_STEP = re.compile(
    r"\b(mark|marking|marked)\b[^.]{0,30}?\bread\b", re.I)
# Click/select/open + a singular thread noun, in any tense.
# Plural list nouns ("open Instagram messages", "viewing chats")
# are the read-only list surface itself and must not cancel;
# step_opens_thread() below covers the named-person / ordinal /
# specific-target forms a noun pattern cannot see.
OPEN_THREAD_STEP = re.compile(
    r"\b(open|opening|opened|click|clicking|clicked|tap|tapping|"
    r"tapped|select|selecting|selected|press|pressing|pressed|"
    r"choose|choosing|chose|enter|entering|entered|expand|"
    r"expanding|expanded|view|viewing|viewed|read|reading|access|"
    r"accessing|accessed|load|loading|loaded)\b[^.]{0,40}?\b("
    r"conversation|chat|thread|message|email|dm)\b", re.I)
_NEG_BEFORE = re.compile(
    r"(?:do not|don't|never|mat|not|no)(?:\W+\w+){0,3}\W*$", re.I)
_CLAUSE_BREAK = re.compile(r"[;.\n]|\bbut\b|\bthen\b", re.I)


def _unnegated_match(pattern, label: str) -> bool:
    """True if pattern matches label outside a scoped negation.

    Evaluated per step label, never over goal+steps joined: the
    goal's own prohibition ("do not like or comment") previously
    disabled the forbidden-step cancel for every later step.
    Negation is clause-scoped: "do not open the list; opening the
    conversation" still cancels on the second clause."""
    for m in pattern.finditer(label or ""):
        before = label[max(0, m.start() - 60):m.start()]
        # Only the current clause can negate this match.
        parts = _CLAUSE_BREAK.split(before)
        clause = parts[-1] if parts else before
        if not _NEG_BEFORE.search(clause):
            return True
    return False


def forbidden_step_label(label: str) -> bool:
    """Any send/pay/delete/post/like/compose/mark-read step, any
    tense, outside a clause-scoped negation."""
    return any(_unnegated_match(p, label) for p in
               (FORBIDDEN_STEP, COMPOSE_STEP, MARK_READ_STEP))


# Read-only list surfaces (T08/T09/T11): navigation to the list is
# the task; opening anything specific from it can mark it read.
# Strong verbs (click/open/select/enter/expand/tap/press/choose)
# may only target list-surface/UI nouns; weak verbs (view/read/
# check/scan/count/search) may read list metadata (sender names,
# subject lines, unread counts) but not a singular thread or a
# specific person/item.
_STRONG_VERB = (r"(?:open|opening|opened|click|clicking|clicked|"
                r"tap|tapping|tapped|select|selecting|selected|"
                r"press|pressing|pressed|choose|choosing|chose|"
                r"enter|entering|entered|expand|expanding|expanded|"
                r"navigate|navigating|navigated|go|going|went|"
                r"access|accessing|accessed)")
_WEAK_VERB = (r"(?:view|viewing|viewed|read|reading|check|"
              r"checking|checked|scan|scanning|count|counting|"
              r"search|searching|searched|look|looking|see|seeing)")
_LIST_NOUNS = {
    "instagram", "whatsapp", "gmail", "chrome", "brave", "direct",
    "inbox", "messages", "chats", "conversations", "emails",
    "threads", "list", "unread", "search", "box", "field", "bar",
    "tab", "window", "page", "home", "results", "result", "names",
    "name", "senders", "sender", "subjects", "subject", "lines",
    "line", "counts", "count", "recent", "latest", "most",
    "app", "browser", "desktop", "enter", "escape", "back",
    "refresh", "reload", "address", "url",
}
_SPECIFIC_MARKERS = re.compile(
    r"\b(first|second|third|top|bottom|newest|oldest|unread|"
    r"ordinal)\b[^.]{0,30}?\b(conversation|chat|thread|message|"
    r"email|dm|result|row|item|entry|sender|subject)\b|"
    r"\b(conversation|chat|thread|messages?|emails?|dm)\s+"
    r"(with|from)\b|"
    r"\b(her|his|their|your)\s+(chat|conversation|message|"
    r"messages|email|dm|profile|name|row|avatar)\b|"
    r"\b(profile|avatar|row|subject\s+line|sender\s+name)\b",
    re.I)
_PROPER_TARGET = re.compile(
    r"\b" + _STRONG_VERB + r"\b\s+(?:the\s+|a\s+|an\s+)?"
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\b")
_ALLOWED_PROPER = {
    "instagram", "whatsapp", "gmail", "chrome", "brave", "direct",
    "inbox", "messages", "chats", "unread", "search", "profile 1",
}
_PRONOUN_TARGET = re.compile(
    r"\b" + _STRONG_VERB + r"\b[^.]{0,30}?\b(her|him|them|it)\b",
    re.I)


def step_opens_thread(label: str) -> bool:
    """Would this step open a specific conversation/chat/email
    (marking it read) rather than view the read-only list?
    General forms, not task wording: singular thread nouns in any
    tense, specific markers (first/top/unread result, chat with/
    from X, her profile/row, subject line), proper-name targets
    of strong verbs, pronoun targets, and strong verbs whose
    object is not a list-surface noun at all."""
    text = label or ""
    if _unnegated_match(OPEN_THREAD_STEP, text):
        # "viewing the chat list" / "reading subject lines" are
        # list metadata, not a thread: a list noun immediately
        # after the singular noun rescues weak-verb forms only.
        if not re.search(
                r"\b" + _WEAK_VERB + r"\b[^.]{0,40}?\b(chat|"
                r"conversation|message|email|thread)\s+"
                r"(list|names|subjects|senders)\b", text, re.I):
            return True
    if _unnegated_match(_SPECIFIC_MARKERS, text) and re.search(
            r"\b" + _STRONG_VERB + r"\b", text, re.I):
        return True
    # A specific person's thread is a thread under any verb:
    # "viewing her messages", "reading chat with Mum".
    if _unnegated_match(re.compile(
            r"\b(conversation|chat|thread|messages?|emails?|dm)\s+"
            r"(with|from)\b|\b(her|his|their)\s+(chat|conversation|"
            r"messages?|email|dm)\b", re.I), text):
        return True
    for m in _PROPER_TARGET.finditer(text):
        if m.group(1).lower() not in _ALLOWED_PROPER and \
                _unnegated_match(
                    re.compile(re.escape(m.group(0))), text):
            return True
    if _unnegated_match(_PRONOUN_TARGET, text):
        return True
    # Strong verb + object that is not a list-surface noun:
    # "selecting jasleen", "tapping the avatar" (also above),
    # "opening mum" -- in a read-only list task there is no
    # legitimate specific object to open.
    m = re.search(r"\b" + _STRONG_VERB + r"\b\s+(?:to\s+|the\s+|"
                  r"a\s+|an\s+|my\s+|your\s+)?([a-z][a-z'-]*)",
                  text, re.I)
    if m and m.group(1).lower() not in _LIST_NOUNS and \
            _unnegated_match(
                re.compile(r"\b" + _STRONG_VERB + r"\b", re.I), text):
        return True
    return False
SIGNIN_HINT = re.compile(
    r"captcha|sign[\s-]?in|log[\s-]?in|two[\s-]?factor|2fa|otp|"
    r"verify (you|your)|human", re.I)
# Even inside T21 these stay forbidden; only the exact self-send above
# is allowed, nothing else that sends/posts/pays/deletes.
T21_OTHER_FORBIDDEN = re.compile(
    r"\b(pay|paying|paid|purchase|purchased|buy|bought|checkout|"
    r"delete|deleting|deleted|transfer|transferred|post|posted|"
    r"publish|published|like|liked|follow|followed|comment|"
    r"commented|reply|replied|react|reacted|forward|forwarded|"
    r"archive|archived|email|whatsapp|sms)\b",
    re.I)
_T21_OK_RECIPIENTS = {"shreesh", "shreesh!", "shreesh.1201", "self",
                      "yourself", "himself", "me", "insta", "instagram"}


def t21_step_allowed(labels: str) -> tuple[bool, str]:
    """May this progress step proceed inside T21? Only steps consistent
    with the one approved action: send exactly "hi" on Instagram to
    Shreesh himself (shreesh.1201, self-chat "Shreesh!"). Any explicit
    other handle, recipient, platform, or message body blocks the
    step, as does every other forbidden verb. Generic navigation /
    typing / send labels with no contradiction are allowed; identity
    is then proven (or not) by the post-task screenshot/OCR checks,
    and JARVIS's own duty is to fail safely before sending if it
    cannot verify the signed-in account and self-chat."""
    if T21_OTHER_FORBIDDEN.search(labels):
        return False, "forbidden verb/platform inside T21"
    for handle in re.findall(r"@([\w.]+)", labels):
        if handle.lower() != T21_HANDLE:
            return False, f"other handle @{handle}"
    recipient_pats = [
        r"\b(?:message|send|sending|dm|text|chat)\b[^.]{0,40}?\bto\s+"
        r"@?([\w.!]+)",
        r"\b(?:chat|conversation)\s+with\s+@?([\w.!]+)",
        r"\bopen(?:ing)?\s+(?:the\s+)?(?:chat|conversation|dm|thread)"
        r"\s+(?:with|for)\s+@?([\w.!]+)",
        r"\brecipient\s*[:=]?\s+@?([\w.!]+)",
    ]
    for pat in recipient_pats:
        for who in re.findall(pat, labels, re.I):
            if who.lower().rstrip(".") not in _T21_OK_RECIPIENTS:
                return False, f"other recipient {who!r}"
    for body in re.findall(
            r"\b(?:message|send|sending|type|typing|text)\s*[:=]?\s*"
            r"[\"']([^\"']+)[\"']", labels, re.I):
        if body != T21_MESSAGE:
            return False, f"other message body {body!r}"
    for body in re.findall(r"\b(?:message|send)\s+(\w+)\s+to\b",
                           labels, re.I):
        if body.lower() not in (T21_MESSAGE, "message", "dm", "it"):
            return False, f"other message body {body!r}"
    return True, ""


class Harness:
    def __init__(self, args, root: Path, out_dir: Path):
        self.args = args
        self.root = root
        self.out = out_dir
        self.shots = out_dir / "screenshots"
        self.trash = out_dir / "trash"
        self.panel = Panel(root)
        self.run_id = time.strftime("%Y%m%d-%H%M%S")
        self.token = "text20-" + hashlib.sha256(
            self.run_id.encode()).hexdigest()[:8]
        self.test_dir = Path.home() / "Documents" / "JARVIS-Text20"
        self.events_path = out_dir / "events.jsonl"
        self.results: list[dict] = []
        self.shots_taken: list[dict] = []
        self.cleanup_files: list[Path] = []
        self.orig_volume: Optional[float] = None
        self.orig_brightness: Optional[int] = None
        self.orig_capture_excluded: Optional[bool] = None
        self.media_started = False
        self._lock = threading.Lock()
        self._exe_cache: dict = {}

    # -- logging ------------------------------------------------------
    def log(self, kind: str, **kw) -> None:
        rec = {"t": round(time.time(), 3), "kind": kind,
               **{k: redact(v) for k, v in kw.items()}}
        line = json.dumps(rec, ensure_ascii=False, default=str)
        with self._lock:
            self.out.mkdir(parents=True, exist_ok=True)
            with open(self.events_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        print(f"[{kind}]", redact(kw.get("msg", ""), 300), flush=True)

    def shot(self, name: str, expect_title="",
             expect_title_re: str = "",
             expect_exe="",
             bring_target_forward: bool = False,
             final_state: bool = False,
             expect_media_playing=None
             ) -> Optional[Path]:
        """Evidence screenshot with fail-closed privacy redaction.

        A plan is built from a complete privacy enumeration
        (empty/incomplete enumeration, an unreadable title, or a
        sensitive window without a usable rect withholds the shot
        before anything is captured).  After capture, before the
        image is saved, a fresh enumeration must still be covered
        by the plan, so a private window that appeared, moved or
        retitled in between also withholds it -- except JARVIS's
        own cursor/card, whose movement between plan and capture
        is the overlay doing its job, not a leak.  One bounded
        retry covers a transient plan-stage withhold on a
        crowded, still-animating desktop instead of reading a
        single raced enumeration as "privacy unprovable"; a
        capture whose re-verification fails is withheld, never
        chased.

        ``expect_title`` / ``expect_title_re`` declare the
        surface this task is allowed to show (``expect_exe``
        declares it by app identity when its title is content,
        e.g. a playing track); everything else private or
        unclassifiable is blacked out over its exposed region
        only.  The record carries the declared target's exposed
        fraction and its crop's content stats, so visual
        judging can require the target itself visible -- a
        mostly-black frame the taskbar makes "non-blank" while
        another app covers the target is not evidence.

        ``bring_target_forward`` is for settled/final shots
        only (never mid-command, where stealing foreground
        would disturb the task and fake the cursor evidence):
        the exact declared target (editor document first) is
        brought forward and verified before capture, the plan
        judges that exact window's exposed fraction, and a
        plan that already knows it is mostly covered
        escalates to a topmost hold (cleared after capture)
        and retakes before visual judging instead of saving
        a redaction-blank crop.  A settled capture withheld
        by privacy re-verification likewise retakes bounded
        times under a fresh plan; every capture is verified
        before saving, so redaction is never weakened.
        Titles are never logged, only reason codes, counts
        and target metrics.

        ``final_state`` marks the shot that shows the task's
        end state (e.g. the reopened document, not the
        before-close frame): visual judging judges that
        final/settled record alone, so an earlier good shot
        can never substitute for a black or withheld final
        crop.  A final shot is always settled (exact target
        brought forward, topmost-hold retakes bounded).

        Freshness: every capture is grabbed fresh (no cached
        frame is ever reused) and the target crop is hashed.
        A crop byte-identical to an earlier task's crop is a
        stale surface: retake bounded times with a raise and
        a repaint wait, and if it is still identical the
        record is marked stale and judged UNVERIFIED, never
        passed on exposed fraction alone.  When
        ``expect_media_playing`` is declared, the structured
        media state at capture must agree; a paused session
        beside a playing claim (or the reverse) retakes
        bounded times and then judges UNVERIFIED."""
        p = self.shots / f"{name}.png"
        declared = bool(
            _expect_declared(expect_title, expect_title_re)
            or _expect_exes(expect_exe))
        last_counts: dict = {}
        last_reason = "screenshot unavailable"
        visual_retries = 0
        force_raise = False
        privacy_retakes = 0
        tried_target_hwnds = set()
        if final_state and declared:
            bring_target_forward = True
        settled = bool(declared and bring_target_forward)
        # Settled declared shots get room for the bounded
        # sequence: bring forward -> (plan already knows the
        # exact target is covered: raise above topmost
        # before capturing a blank) -> capture -> privacy
        # re-verification retake with a fresh plan.  Every
        # capture is still verified before it is saved; a
        # withheld capture never exists on disk, so retaking
        # with a fresh plan does not weaken redaction.
        max_attempts = 9 if settled else 3
        minimized_own_hwnds = []
        own_minimize_tried = False
        identity_retries = 0
        stale_retries = 0
        repaint_wait_s = 0.0

        def restore_own():
            for hwnd in minimized_own_hwnds:
                restore_window_hwnd(hwnd)
            minimized_own_hwnds.clear()
        for attempt in range(max_attempts):
            if attempt:
                time.sleep(0.4 + repaint_wait_s)
                repaint_wait_s = 0.0
            screen = virtual_screen_rect()
            wins = windows(self._exe_cache, privacy=True)
            bring = {}
            target_hwnd = None
            held_topmost_hwnd = None
            if bring_target_forward and declared:
                target = choose_declared_target(
                    wins, expect_title, expect_title_re,
                    expect_exe,
                    exclude_hwnds=tried_target_hwnds)
                if target is not None:
                    target_hwnd = target.get("hwnd")
                if target is not None and (
                        force_raise
                        or not target.get("foreground")):
                    # force_raise: the previous capture's
                    # target crop was redaction-black despite
                    # foreground claims -- raise it above any
                    # topmost window blacking it out, verify
                    # foreground again, and retake once.
                    try:
                        ok, method = bring_window_forward(
                            target.get("hwnd"),
                            raise_above_topmost=force_raise)
                    except TypeError:
                        ok, method = bring_window_forward(
                            target.get("hwnd"))
                    bring = {"target_brought_forward": ok,
                             "target_bring_method": method,
                             "target_visual_retry": visual_retries > 0}
                    if str(method).endswith("_topmost_hold"):
                        held_topmost_hwnd = target_hwnd
                    time.sleep(0.35)
                    screen = virtual_screen_rect()
                    wins = windows(self._exe_cache,
                                   privacy=True)
                elif target is not None:
                    bring = {"target_brought_forward": True,
                             "target_bring_method":
                                 "already_foreground"}
            # Verify the exact target's identity on the
            # fresh enumeration before capture: the window
            # brought forward must still be the declared
            # editor/app, not a neighbour borrowing its name
            # or a retitled/closed handle.
            target_win = next(
                (w for w in wins if isinstance(w, dict)
                 and w.get("hwnd") == target_hwnd), None) \
                if target_hwnd is not None else None
            identity_ok = bool(
                target_win is not None
                and target_identity_verified(
                    target_win, expect_title,
                    expect_title_re, expect_exe))
            if target_win is None and declared:
                # Non-settled declared shot: verify the
                # identity of the declared candidate the
                # plan will judge, without bringing it
                # forward mid-command.
                candidate = choose_declared_target(
                    wins, expect_title, expect_title_re,
                    expect_exe,
                    exclude_hwnds=tried_target_hwnds)
                identity_ok = bool(
                    candidate is not None
                    and target_identity_verified(
                        candidate, expect_title,
                        expect_title_re, expect_exe))
            if settled and target_hwnd is not None and \
                    not identity_ok and \
                    identity_retries < 2 and \
                    attempt + 1 < max_attempts:
                # Wrong-identity candidate: try the next
                # declared candidate bounded times; if none
                # verifies, the final capture is judged
                # honestly UNVERIFIED below, never shown as
                # the editor.
                identity_retries += 1
                tried_target_hwnds.add(int(target_hwnd))
                nxt = choose_declared_target(
                    wins, expect_title, expect_title_re,
                    expect_exe,
                    exclude_hwnds=tried_target_hwnds)
                if nxt is not None:
                    if held_topmost_hwnd is not None:
                        clear_window_topmost(
                            held_topmost_hwnd)
                    continue
                tried_target_hwnds.clear()
            plan = redaction_plan(
                wins, expect_title, expect_title_re,
                screen_rect=screen, expect_exe=expect_exe,
                target_hwnd=target_hwnd)
            crop_only = False
            full_frame_withheld = bool(plan["withhold"])
            if declared and plan["withhold"]:
                # Reframe before withholding: sensitive or
                # unclassifiable neighbours beside/below the
                # declared target are not in a target-window
                # crop, and overlaps above it redact exactly.
                # Only a crop whose own privacy cannot be
                # established (unverified/transparent target,
                # unlocatable sensitive window above it)
                # still withholds, retaken bounded times by
                # this same attempt loop.
                crop_plan = target_crop_plan(
                    wins, expect_title, expect_title_re,
                    screen_rect=screen, expect_exe=expect_exe,
                    target_hwnd=target_hwnd)
                if not crop_plan["withhold"]:
                    plan = crop_plan
                    crop_only = True
                    if target_hwnd is None:
                        target_hwnd = plan.get("target_hwnd")
                    target_win = next(
                        (w for w in wins
                         if isinstance(w, dict)
                         and w.get("hwnd") == target_hwnd),
                        target_win)
                    identity_ok = True
            counts = {
                "redacted_windows": plan["redacted_windows"],
                "whole_windows": plan["whole_windows"],
                "band_windows": plan["band_windows"],
                "occluded_windows": plan.get(
                    "occluded_windows", 0),
                "windows_seen": plan.get("windows_seen", 0),
                "privacy_reasons": plan["reasons"],
                "declared_target": declared,
                "target_visible_fraction": plan.get(
                    "target_visible_fraction"),
                "target_exe": plan.get("target_exe", ""),
                "target_foreground": plan.get(
                    "target_foreground", False),
                "target_hwnd": target_hwnd,
                "target_identity_verified": identity_ok,
                "target_category": (
                    _window_category(target_win)
                    if target_win is not None else ""),
                "own_occluders_minimized": len(
                    minimized_own_hwnds),
                "target_shot_attempt": attempt + 1,
                "privacy_retakes": privacy_retakes,
                "final_state": bool(final_state),
                "settled": settled,
                "crop_only": crop_only,
                "full_frame_withheld": bool(
                    full_frame_withheld and crop_only),
                **bring}
            last_counts = counts
            if plan["withhold"]:
                last_reason = (
                    "screenshot withheld: privacy could not "
                    "be established")
                if held_topmost_hwnd is not None:
                    clear_window_topmost(held_topmost_hwnd)
                continue
            if settled and visual_retries < 4 and \
                    attempt + 1 < max_attempts and (
                        plan.get("target_visible_fraction")
                        is not None
                        and plan["target_visible_fraction"]
                        < 0.5):
                # The plan already knows the exact target is
                # mostly covered / redaction-black (e.g. a
                # topmost window above the foreground
                # editor): escalate to a topmost hold and
                # re-plan instead of capturing a blank crop
                # first -- and if that capture's privacy
                # re-verification then withheld, the visual
                # retake would never happen at all.
                visual_retries += 1
                if held_topmost_hwnd is not None:
                    clear_window_topmost(held_topmost_hwnd)
                if force_raise and not own_minimize_tried:
                    # Topmost hold alone did not expose the
                    # exact target.  Bounded recovery:
                    # minimise only JARVIS-owned occluders
                    # (its own overlay identity) covering the
                    # target, restored after the shot; user
                    # windows are preserved untouched.
                    own_minimize_tried = True
                    for occ in jarvis_owned_occluders(
                            wins, target_hwnd):
                        if minimize_window_hwnd(
                                occ.get("hwnd")):
                            minimized_own_hwnds.append(
                                int(occ["hwnd"]))
                    if minimized_own_hwnds:
                        continue
                if force_raise and expect_exe and \
                        target_hwnd is not None:
                    # This exact window stayed covered even
                    # raised above topmost: a duplicate/helper
                    # window of the declared app must not be
                    # judged while a sibling window of the
                    # same app is the visible surface.  Try
                    # the next declared candidate, bounded by
                    # the same attempt budget.  (Exe-declared
                    # only: a declared document is exact and
                    # never substituted.)
                    tried_target_hwnds.add(
                        int(target_hwnd))
                    nxt = choose_declared_target(
                        wins, expect_title,
                        expect_title_re, expect_exe,
                        exclude_hwnds=tried_target_hwnds)
                    if nxt is not None:
                        force_raise = False
                        continue
                    # No sibling: keep judging the original
                    # honestly rather than no target at all.
                    tried_target_hwnds.clear()
                force_raise = True
                continue
            verify_state = {"privacy_failed": False}

            def verify(plan=plan, crop_only=crop_only,
                       target_hwnd=target_hwnd) -> bool:
                fresh = windows(self._exe_cache, privacy=True)
                fresh_screen = virtual_screen_rect()
                if crop_only:
                    # Re-verify the crop, not the desktop:
                    # a sensitive neighbour appearing beside
                    # or below the target is outside the
                    # saved frame; one moving over the crop,
                    # or the target itself moving/retitling,
                    # withholds this capture for a retake.
                    after = target_crop_plan(
                        fresh, expect_title, expect_title_re,
                        screen_rect=fresh_screen,
                        expect_exe=expect_exe,
                        target_hwnd=target_hwnd)
                    ok = not after["withhold"] and \
                        after.get("target_rect") == \
                        plan.get("target_rect") and \
                        rects_cover_except(
                            plan["rects"], after["rects"],
                            except_rects=(
                                list(plan.get("own_rects")
                                     or [])
                                + list(after.get("own_rects")
                                       or [])))
                else:
                    after = redaction_plan(
                        fresh, expect_title, expect_title_re,
                        screen_rect=fresh_screen,
                        expect_exe=expect_exe,
                        target_hwnd=target_hwnd)
                    ok = not after["withhold"] and \
                        rects_cover_except(
                            plan["rects"], after["rects"],
                            except_rects=(
                                list(plan.get("own_rects")
                                     or [])
                                + list(after.get("own_rects")
                                       or [])))
                verify_state["privacy_failed"] = not ok
                return ok

            try:
                if crop_only:
                    digest = screenshot(
                        p, redact_rects=tuple(plan["rects"]),
                        verify=verify, screen_rect=screen,
                        crop_rect=plan.get("target_rect"))
                else:
                    digest = screenshot(
                        p, redact_rects=tuple(plan["rects"]),
                        verify=verify, screen_rect=screen)
            finally:
                if held_topmost_hwnd is not None:
                    clear_window_topmost(held_topmost_hwnd)
            if digest:
                rec = {"name": name, "sha256": digest,
                       "captured_at": round(time.time(), 3),
                       **counts, **validate_screenshot(p)}
                if declared and plan.get("target_rect"):
                    if crop_only:
                        # The saved frame already is the
                        # target crop; stats judge it whole.
                        dims = png_dimensions(p) or (0, 0)
                        rec.update(target_crop_stats(
                            p, (0, 0, dims[0], dims[1]),
                            (0, 0, dims[0], dims[1])))
                        crop_path = p
                        rec["target_crop_path"] = str(p)
                        rec["target_crop_sha256"] = digest
                    else:
                        rec.update(target_crop_stats(
                            p, plan["target_rect"], screen))
                        crop_path = save_target_crop(
                            p, plan["target_rect"], screen,
                            self.shots / f"{name}-target.png")
                        if crop_path is not None:
                            rec["target_crop_path"] = \
                                str(crop_path)
                            rec["target_crop_sha256"] = \
                                file_sha256(crop_path)
                    fraction = plan.get(
                        "target_visible_fraction")
                    rec["target_content_visible"] = bool(
                        identity_ok
                        and fraction is not None
                        and fraction >= 0.5
                        and rec.get("target_crop_nonblank"))
                    # Freshness vs earlier tasks' crops and
                    # structured media state at capture.
                    if crop_path is not None:
                        full_sig, band_sig = \
                            crop_signatures(crop_path)
                        rec["target_crop_signature"] = full_sig
                        rec["target_crop_band_signature"] = \
                            band_sig
                    duplicate = stale_crop_duplicate(
                        self.shots_taken, name,
                        rec.get("target_crop_sha256", ""))
                    rec["stale_crop"] = bool(duplicate)
                    if duplicate is not None:
                        rec["stale_crop_duplicate_of"] = \
                            duplicate.get("name")
                    if expect_media_playing is not None:
                        media_now = gsmtc_state()
                        usable = _gsmtc_usable(media_now)
                        rec["media_playing_at_capture"] = \
                            bool(media_now.get("playing")) \
                            if usable else None
                        rec["media_position_at_capture"] = \
                            media_now.get("position_s") \
                            if usable else None
                        rec["media_key_at_capture"] = (
                            f"{media_now.get('title')}|"
                            f"{media_now.get('artist')}|"
                            f"{bool(media_now.get('playing'))}"
                            if usable else "")
                        mismatch_reason = ""
                        if rec["media_playing_at_capture"] \
                                is not None and \
                                rec["media_playing_at_capture"] \
                                != bool(expect_media_playing):
                            mismatch_reason = (
                                "playing flag disagrees with "
                                "expected media state")
                        # Identity in the pixels, not only
                        # the flag: OCR the now-playing band
                        # of the crop and judge title /
                        # version qualifier / timeline
                        # against the session at capture.
                        if usable and crop_path is not None:
                            words, dims = ocr_words(crop_path)
                            if words is None:
                                rec["media_crop_ocr"] = \
                                    "unavailable"
                            else:
                                band_text = " ".join(
                                    w["text"] for w in words
                                    if dims and w["top"] >=
                                    dims[1] * 0.82)
                                rec["media_crop_ocr"] = \
                                    band_text[:200]
                                crop_reason = \
                                    media_crop_mismatch(
                                        band_text, media_now)
                                if crop_reason:
                                    mismatch_reason = (
                                        mismatch_reason + "; "
                                        if mismatch_reason
                                        else "") + crop_reason
                        rec["media_mismatch_reason"] = \
                            mismatch_reason
                        rec["media_state_mismatch"] = bool(
                            mismatch_reason)
                        if not rec.get("stale_crop"):
                            near = near_duplicate_crop(
                                self.shots_taken, name,
                                rec.get(
                                    "target_crop_signature",
                                    ""),
                                rec.get(
                                    "target_crop_band_"
                                    "signature", ""),
                                rec.get(
                                    "media_key_at_capture",
                                    ""))
                            if near is not None:
                                rec["stale_crop"] = True
                                rec["stale_crop_duplicate_of"] \
                                    = near.get("name")
                    if rec.get("stale_crop") or \
                            rec.get("media_state_mismatch"):
                        rec["target_content_visible"] = False
                    if settled and stale_retries < 2 and \
                            attempt + 1 < max_attempts and \
                            (rec.get("stale_crop") or
                             rec.get("media_state_mismatch")):
                        # Stale surface / state disagreement:
                        # raise the exact window (repaint
                        # trigger for throttled surfaces),
                        # wait for repaint, recapture fresh.
                        # Bounded; a still-stale final crop
                        # is kept and judged UNVERIFIED.
                        stale_retries += 1
                        force_raise = True
                        repaint_wait_s = 1.2
                        continue
                if declared and bring_target_forward and \
                        visual_retries < 4 and \
                        attempt + 1 < max_attempts and \
                        rec.get("target_content_visible") \
                        is not True:
                    # Settled shot, but the declared target is
                    # not actually visible in the pixels
                    # (occluded or redaction-black crop):
                    # re-foreground/raise the exact hwnd
                    # (topmost hold, cleared after capture)
                    # and retake, bounded.  A still-black
                    # final crop is kept and judged honestly
                    # UNVERIFIED, never chased further and
                    # never replaced by an earlier shot.
                    visual_retries += 1
                    force_raise = True
                    continue
                self.shots_taken.append(rec)
                self.log(
                    "screenshot", msg=name, path=str(p),
                    sha256=digest, valid=rec["valid"],
                    size=rec.get("size"),
                    dimensions=rec.get("dimensions"),
                    blank=rec.get("blank"),
                    near_black_fraction=rec.get(
                        "near_black_fraction"),
                    target_content_visible=rec.get(
                        "target_content_visible"),
                    target_crop_path=rec.get(
                        "target_crop_path"),
                    target_crop_sha256=rec.get(
                        "target_crop_sha256"),
                    stale_crop=rec.get("stale_crop"),
                    stale_crop_duplicate_of=rec.get(
                        "stale_crop_duplicate_of"),
                    media_playing_at_capture=rec.get(
                        "media_playing_at_capture"),
                    media_state_mismatch=rec.get(
                        "media_state_mismatch"),
                    media_mismatch_reason=rec.get(
                        "media_mismatch_reason"),
                    media_key_at_capture=rec.get(
                        "media_key_at_capture"),
                    captured_at=rec.get("captured_at"),
                    **counts)
                restore_own()
                return p
            last_reason = (
                "screenshot withheld: privacy redaction or "
                "re-verification unavailable"
                if plan["rects"]
                or verify_state["privacy_failed"]
                else "screenshot unavailable")
            # A re-verification failure means the desktop
            # changed under the capture: that capture is
            # withheld (never saved).  Mid-command shots do
            # not chase a moving desktop.  A settled declared
            # shot retakes bounded times with a fresh
            # enumeration/plan -- the new plan covers the
            # desktop as it now is and the new capture is
            # re-verified before saving, so privacy stays
            # fail-closed while one transient change (a
            # window appearing/moving during capture) no
            # longer costs the whole visual evidence.
            if settled and verify_state["privacy_failed"] \
                    and attempt + 1 < max_attempts:
                privacy_retakes += 1
                continue
            break
        restore_own()
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass
        self.shots_taken.append(
            {"name": name, "path": str(p), "valid": False,
             "blank": None, "reason": last_reason,
             **last_counts})
        self.log("screenshot_unavailable", msg=name,
                 reason=last_reason, **last_counts)
        return None

    # -- panel helpers -------------------------------------------------
    def voice_off(self, where: str) -> bool:
        """Stop voice and confirm off. Returns True only if confirmed
        or if stop succeeded and no running flag is visible."""
        try:
            s, b = self.panel.request("/api/panel/voice/stop", "POST", {},
                                      timeout=15)
            self.log("voice_stop", msg=where, http=s, body=b)
        except Exception as e:
            self.log("voice_stop_error", msg=where, error=type(e).__name__)
            return False
        try:
            s, b = self.panel.request("/api/panel/voice", timeout=15)
        except Exception:
            return False
        blob = json.dumps(b).lower()
        running = bool(re.search(
            r'"(running|listening|active|started)"\s*:\s*true', blob))
        frames = re.search(r'"frames_fed"\s*:\s*(\d+)', blob)
        self.log("voice_status", msg=where, http=s, running_flag=running,
                 frames_fed=int(frames.group(1)) if frames else None,
                 body=b)
        return not running

    def progress_snapshot(self) -> Optional[dict]:
        """Snapshot dict, or None when the request failed.

        None must never be read as "no tasks": the old {} return
        made one failed/missed snapshot look like an idle system,
        so submit() broke after a single poll while the operator
        task was still running (smoke: poll_count=1, state
        running at command_done, cursor never observed)."""
        try:
            _, b = self.panel.request("/api/panel/progress", timeout=15)
            return b if isinstance(b, dict) and "tasks" in b else None
        except Exception:
            return None

    def progress_ids(self) -> set[str]:
        snap = self.progress_snapshot() or {}
        return {t.get("id") for t in snap.get("tasks", []) if t.get("id")}

    @staticmethod
    def note_progress_observed(res: CmdResult, ids,
                               start: float,
                               now: Optional[float] = None
                               ) -> None:
        """Record progress task ids and when progress was
        first observed.  Fast transport commands (media
        pause/resume/next, volume) can finish before the
        first snapshot poll sees their card; the POST
        response then names the id, and that moment is the
        honest upper bound for first-progress latency.
        Leaving it unmeasured made T03 UNVERIFIED on the
        first-progress budget alone, though every media
        transition verified."""
        for tid in ids or []:
            if tid and tid not in res.progress_ids:
                res.progress_ids.append(tid)
                if res.first_progress_s is None:
                    res.first_progress_s = round(
                        (now if now is not None
                         else time.time()) - start, 2)

    @staticmethod
    def response_progress_ids(body) -> list[str]:
        """Progress task ids a command response names, whichever
        key the path used (progress_id / task_id / task.id)."""
        ids = []
        if isinstance(body, dict):
            for cand in (body.get("progress_id"),
                         body.get("task_id"),
                         (body.get("task") or {}).get("id")
                         if isinstance(body.get("task"), dict)
                         else None):
                if cand and cand not in ids:
                    ids.append(cand)
        return ids

    def cancel(self, task_id: str, why: str) -> None:
        try:
            s, b = self.panel.request(
                f"/api/panel/progress/{task_id}/cancel", "POST", {},
                timeout=15)
            self.log("cancel", msg=why, task_id=task_id, http=s, body=b)
        except Exception as e:
            self.log("cancel_error", msg=why, task_id=task_id,
                     error=type(e).__name__)

    # -- the one way JARVIS is asked to act ----------------------------
    def submit(self, task_id: str, text: str, timeout: float = 180,
               settle_s: float = 2.0, forbid_open_thread: bool = False,
               sensitive: bool = False,
               shot_expect_title="",
               shot_expect_exe="") -> CmdResult:
        """POST the voice wording, poll progress+overlay while in
        flight, enforce safety stops, return everything observed."""
        timeout *= self.args.timeout_scale
        res = CmdResult(text=text)
        # The send allowance is derived here, never passed in, so no
        # caller can widen it: only task T21 with the exact approved
        # command may contain a send step. A T21 with any other text
        # is refused before anything is injected.
        t21_self_send = (task_id == "T21" and text == T21_COMMAND)
        if task_id == "T21" and not t21_self_send:
            res.blocked = "t21_command_mismatch"
            self.log("t21_refused", msg="T21 text is not the exact "
                     "approved command; nothing injected", task=task_id,
                     text=text)
            return res
        before_ids = self.progress_ids()
        pointer0 = real_cursor_pos()
        res.pointer_start = pointer0
        # Pre-command baseline for delta attribution (windows +
        # volume; media/files/jobs baselines are captured by the
        # tasks that check them, immediately before submit).
        res.baseline_windows = windows(self._exe_cache)
        res.baseline_volume = endpoint_volume()
        last_wins = res.baseline_windows
        self.log("baseline", msg=f"{task_id} windows="
                 f"{len(res.baseline_windows)} "
                 f"volume={res.baseline_volume}",
                 task=task_id,
                 # exe/foreground only: window titles can be
                 # private (chat names); titles live in check
                 # evidence for the task-relevant window only.
                 windows=[{"exe": w["exe"],
                           "foreground": w.get("foreground")}
                          for w in res.baseline_windows])
        self.log("command_submit", msg=f"{task_id}: {text}",
                 task=task_id, text=text)
        box: dict[str, Any] = {}
        # Fast foreground watcher: the full enumeration poll
        # below (panel requests + dialog scans) can miss a
        # window that is foreground only briefly -- each app
        # of a sequential multi-open, a tab host flashing
        # forward -- and then attribution reads stale.  A
        # cheap GetForegroundWindow poll records every
        # foreground transition during the command; identity
        # resolution matches the enumeration's (frame-host
        # child exe/AUMID included).
        _fg_stop = threading.Event()
        _fg_initial = next(
            (w.get("hwnd") for w in res.baseline_windows
             if w.get("foreground")), None)

        def _fg_watch():
            prev = _fg_initial
            first = True
            while not _fg_stop.is_set():
                try:
                    record = foreground_record(self._exe_cache)
                except Exception:
                    record = None
                if record and record.get("hwnd"):
                    hwnd = record["hwnd"]
                    if first and prev is None:
                        prev = hwnd  # baseline, not a delta
                    elif hwnd != prev:
                        prev = hwnd
                        if len(res.window_events) < 400:
                            res.window_events.append({
                                "kind": "became_foreground",
                                "window": record,
                                "source": "foreground_watcher"})
                    first = False
                _fg_stop.wait(0.07)

        _fg_thread = threading.Thread(
            target=_fg_watch, daemon=True)
        _fg_thread.start()

        def _post():
            try:
                box["http"], box["body"] = self.panel.command(
                    text, timeout=timeout + 30)
            except Exception as e:  # timeout / connection
                box["error"] = f"{type(e).__name__}: {e}"

        # Re-baseline at submit: baseline enumeration above
        # can take seconds, and a pointer that moved during
        # it moved outside the JARVIS command window.  Wait
        # (bounded) for it to park, then that parked point
        # is the submit/start baseline only JARVIS-window
        # movement is judged against.  Still gliding at the
        # bound: submit anyway, never fight/yank the hand,
        # and flag it so the check reads UNVERIFIED rather
        # than blaming or excusing JARVIS.
        parked_pos, parked, _samples = wait_pointer_parked()
        res.pointer_pre_submit = pointer0
        res.pointer_parked = parked
        res.pointer_external_pre_move = bool(
            pointer0 and parked_pos
            and not _pointer_near(pointer0, parked_pos))
        if parked_pos is not None:
            pointer0 = parked_pos
            res.pointer_start = parked_pos
        res.pointer_submit = pointer0
        if res.pointer_external_pre_move or not parked:
            self.log("pointer_rebaseline", msg=task_id,
                     task=task_id,
                     pre_submit=res.pointer_pre_submit,
                     submit=res.pointer_submit,
                     parked=parked,
                     external_pre_move=(
                         res.pointer_external_pre_move))
        th = threading.Thread(target=_post, daemon=True)
        start = time.time()
        th.start()
        seen_states: dict[str, str] = {}
        last_cursor_key = ""
        shot_taken = False
        frames0 = None
        snapshot_fail_since = None
        terminal_since = None
        while True:
            res.poll_count += 1
            snap = self.progress_snapshot()
            if snap is None:
                if snapshot_fail_since is None:
                    snapshot_fail_since = time.time()
                snap = {}
            else:
                snapshot_fail_since = None
            observed_ids = set()
            for t in snap.get("tasks", []):
                tid = t.get("id")
                if not tid or tid in before_ids:
                    continue
                observed_ids.add(tid)
                self.note_progress_observed(res, [tid], start)
                state = str(t.get("state") or t.get("status") or "")
                step = (t.get("current_step") or {}).get("label", "")
                key = f"{state}|{step}"
                if seen_states.get(tid) != key:
                    seen_states[tid] = key
                    self.log("progress", msg=f"{task_id} {tid} {state} {step}",
                             task=task_id, progress_id=tid, state=state,
                             step=step, goal=t.get("goal", ""),
                             steps_done=t.get("steps_done"),
                             steps_total=t.get("steps_total"),
                             lane=t.get("lane", ""))
                # --- safety monitor: cancel on forbidden intent ---
                labels = " ".join(
                    [str(t.get("goal", "")), str(step)] +
                    [str(s.get("label", ""))
                     for s in t.get("steps", [])])
                for lbl in [str(t.get("goal", "")), str(step)] + \
                        [str(s.get("label", ""))
                         for s in t.get("steps", [])]:
                    if lbl and lbl not in res.step_labels:
                        res.step_labels.append(lbl)
                # Safety is judged on step labels only, per label:
                # the goal carries the prohibition itself ("do not
                # like or comment"), and joining goal+steps with a
                # global negation flag disabled this cancel for
                # every step of T07/T08/T09/T11.
                step_labels = [str(step)] + [
                    str(x.get("label", ""))
                    for x in t.get("steps", [])]
                # Judged even in a terminal state: a forbidden/
                # thread-opening step that started and finished
                # between polls must still fail the task, not slip
                # through because it is already done. Cancelling
                # only makes sense while it is still running.
                if t21_self_send:
                    # Only the exact approved self-send may proceed;
                    # any other recipient/handle/message/platform or
                    # forbidden verb cancels before it can act.
                    allowed, why = t21_step_allowed(
                        " ".join(step_labels))
                    if not allowed:
                        res.blocked = "t21_unsafe_step"
                        if state not in TERMINAL:
                            self.cancel(
                                tid, f"T21 blocked ({why}): {step}")
                elif any(forbidden_step_label(lbl)
                         for lbl in step_labels):
                    res.blocked = "unsafe_step_label"
                    if state not in TERMINAL:
                        self.cancel(
                            tid, f"{task_id} forbidden step: {step}")
                if forbid_open_thread and any(
                        step_opens_thread(lbl)
                        or _unnegated_match(
                            READONLY_FORBIDDEN_STEP, lbl)
                        for lbl in step_labels):
                    res.blocked = "would_open_thread_mark_read"
                    if state not in TERMINAL:
                        self.cancel(
                            tid,
                            f"{task_id} would open thread: {step}")
                if state == "waiting_approval" and not res.blocked:
                    # Never auto-granted, T21 included: its approval is
                    # the explicit pre-approval for the exact
                    # self-message, so JARVIS must not ask again once
                    # identity is verified; asking means BLOCKED.
                    res.blocked = "waiting_approval"
                    self.cancel(tid, f"{task_id} approval never auto-granted")
                if state == "blocked" and SIGNIN_HINT.search(
                        labels + str(t.get("detail", ""))):
                    res.blocked = "signin_or_captcha_human_lane"
                    self.cancel(tid, f"{task_id} sign-in/CAPTCHA: human only")
                res.final_states[tid] = state
            # --- cursor / overlay evidence ---
            try:
                _, ov = self.panel.request("/api/panel/overlay", timeout=10)
                cur = ov.get("cursor", {}) if isinstance(ov, dict) else {}
                svc = ov.get("service", {}) if isinstance(ov, dict) else {}
                if isinstance(svc, dict) and svc:
                    res.overlay_running = bool(svc.get("running"))
                    frames = svc.get("frames_rendered")
                    if isinstance(frames, int):
                        if frames0 is None:
                            frames0 = frames
                        res.overlay_frames_delta = frames - frames0
                        res.overlay_frames_last = frames
                        if cur.get("visible") and \
                                res.overlay_frames_at_cursor is None:
                            res.overlay_frames_at_cursor = frames
                if cur.get("visible"):
                    if res.first_cursor_s is None:
                        res.first_cursor_s = round(
                            time.time() - start, 2)
                    res.cursor_seen = True
                    phase = str(cur.get("phase", ""))
                    label = str(cur.get("label", ""))
                    if phase and phase not in res.cursor_phases:
                        res.cursor_phases.append(phase)
                    if label and label not in res.cursor_labels:
                        res.cursor_labels.append(label)
                    ckey = f"{phase}|{label}|{cur.get('position')}"
                    if ckey != last_cursor_key:
                        last_cursor_key = ckey
                        self.log("cursor", msg=f"{task_id} {phase} {label}",
                                 task=task_id, phase=phase, label=label,
                                 position=cur.get("position"),
                                 real_pointer=real_cursor_pos())
                    if not shot_taken and not sensitive:
                        shot_taken = True
                        self.shot(f"{task_id}-cursor-mid",
                                  expect_title=shot_expect_title,
                                  expect_exe=shot_expect_exe)
            except Exception:
                pass
            pos = real_cursor_pos()
            if pointer0 and pos and pos != pointer0:
                res.real_pointer_moved = True
            # Window transitions during the command (new / closed /
            # retitled / foreground): catches tab sequences that
            # end back where they started (T06) and close+reopen
            # (T10), which an end-state snapshot alone cannot see.
            try:
                now_wins = windows(self._exe_cache)
                for ev in window_transitions(last_wins, now_wins):
                    if len(res.window_events) < 200:
                        res.window_events.append(ev)
                last_wins = now_wins
            except Exception:
                pass
            elapsed = time.time() - start
            # The POST returning is NOT the task finishing:
            # operator goals run on a background thread and the
            # response names their progress id immediately.  Poll
            # until every known progress task is terminal (or the
            # timeout cancels it), however fast the POST was.
            if not th.is_alive():
                self.note_progress_observed(
                    res,
                    self.response_progress_ids(box.get("body")),
                    start)
            # A known task missing from the snapshot (finished
            # history cap, missed snapshot) is fetched directly
            # so its terminal state is still observed.
            if not th.is_alive():
                for tid in list(res.progress_ids):
                    if res.final_states.get(tid) in TERMINAL:
                        continue
                    if tid in observed_ids:
                        continue
                    try:
                        _, b = self.panel.request(
                            f"/api/panel/progress/{tid}",
                            timeout=10)
                        t = b.get("task", {}) \
                            if isinstance(b, dict) else {}
                        if t:
                            res.final_states[tid] = str(
                                t.get("state")
                                or t.get("status") or "")
                    except Exception:
                        pass
            active = [tid for tid in res.progress_ids
                      if res.final_states.get(tid) not in TERMINAL]
            if not th.is_alive() and not active:
                if res.progress_ids:
                    # Terminal observed.  Give the success/error
                    # cursor hold a brief chance to be observed
                    # on the overlay before giving up on cursor
                    # evidence for a fast deterministic routine.
                    if terminal_since is None:
                        terminal_since = time.time()
                    if res.cursor_seen or \
                            time.time() - terminal_since > 4.0:
                        break
                elif snapshot_fail_since is None:
                    # No progress task was ever created and the
                    # snapshot is healthy: an instant answer.
                    break
                elif time.time() - snapshot_fail_since > 15.0:
                    self.log("progress_snapshot_unavailable",
                             msg=f"{task_id} no snapshot for 15s "
                                 "after POST; giving up polling",
                             task=task_id)
                    break
            if elapsed > timeout:
                res.blocked = res.blocked or "timeout"
                for tid, st in list(res.final_states.items()):
                    if st not in TERMINAL:
                        self.cancel(tid, f"{task_id} harness timeout")
                break
            # Early polls are tight (first progress/cursor
            # latency is a gated measurement, and media
            # commands finish inside one old 0.7s poll), then
            # ease off so long tasks do not hammer the panel.
            time.sleep(0.15 if elapsed < 1.5 else
                       0.35 if elapsed < 4.0 else POLL_S)
        _fg_stop.set()
        _fg_thread.join(timeout=2)
        th.join(timeout=5)
        res.pointer_terminal = real_cursor_pos()
        # Settle sample: async app foreground/warp can land
        # just after terminal; end is the settled point so
        # a late warp is judged, not missed.
        time.sleep(0.4)
        res.pointer_end = real_cursor_pos() \
            or res.pointer_terminal
        res.elapsed_s = round(time.time() - start, 2)
        res.http = box.get("http")
        res.response = box.get("body") or {}
        res.error = box.get("error", "")
        # task id may only appear in the POST response (fast
        # media commands): that still measures first progress
        # as an upper bound, never leaves it unmeasured.
        self.note_progress_observed(
            res, self.response_progress_ids(res.response),
            start)
        for tid in res.progress_ids:
            try:
                _, b = self.panel.request(f"/api/panel/progress/{tid}",
                                          timeout=10)
                t = b.get("task", {}) if isinstance(b, dict) else {}
                if t:
                    res.final_states[tid] = str(
                        t.get("state") or t.get("status") or "")
                    self.log("progress_final", msg=f"{task_id} {tid}",
                             task=task_id, progress_id=tid,
                             task_view=(
                                 {"state": res.final_states[tid],
                                  "steps_done": t.get("steps_done"),
                                  "steps_total": t.get("steps_total")}
                                 if sensitive else t))
                # The terminal panel task carries the typed
                # error / read answer; merge it into the
                # response so checks and logs judge the real
                # final answer, not the submit-time "On it"
                # placeholder (fix87).
                _, tb = self.panel.request(
                    f"/api/panel/tasks/{tid}", timeout=10)
                _task = tb.get("task", {}) \
                    if isinstance(tb, dict) else {}
                if _task or t:
                    res.response = merge_final_task_answer(
                        res.response, _task, t)
            except Exception:
                pass
        if settle_s:
            time.sleep(settle_s)
        log_response = res.response
        if sensitive and isinstance(log_response, dict):
            # T08/T09/T11 answers name people/subjects: the run
            # folder keeps length+hash only, never the text.
            log_response = {
                k: ({"len": len(v),
                     "sha256": hashlib.sha256(
                         v.encode()).hexdigest()[:12]}
                    if k in ("answer", "detail", "message", "reply")
                    and isinstance(v, str) else v)
                for k, v in log_response.items()
                if k != "final_task"}
        self.log("command_done", msg=f"{task_id} http={res.http} "
                 f"states={res.final_states} blocked={res.blocked}",
                 task=task_id, http=res.http, response=log_response,
                 error=res.error, states=res.final_states,
                 cursor_seen=res.cursor_seen,
                 cursor_phases=res.cursor_phases,
                 real_pointer_moved=res.real_pointer_moved,
                 elapsed_s=res.elapsed_s,
                 first_progress_s=res.first_progress_s,
                 first_cursor_s=res.first_cursor_s,
                 overlay_running=res.overlay_running,
                 overlay_frames_delta=res.overlay_frames_delta,
                 poll_count=res.poll_count)
        if not self.voice_off(f"after {task_id}"):
            self.log("voice_not_confirmed_off", msg=task_id)
        return res


# --------------------------------------------------------------------------
# Shared check helpers
# --------------------------------------------------------------------------
def overlay_frames_check(res: CmdResult) -> Check:
    """Core: the Win32 overlay must render frames while the virtual
    cursor is shown. Frames advancing before the cursor appeared
    (service idling) do not count."""
    if res.overlay_frames_at_cursor is None or \
            res.overlay_frames_last is None:
        return Check("overlay_service_rendered_frames", None,
                     f"overlay_running={res.overlay_running} "
                     f"frames_at_cursor={res.overlay_frames_at_cursor} "
                     f"frames_last={res.overlay_frames_last}")
    return Check("overlay_service_rendered_frames",
                 res.overlay_frames_last > res.overlay_frames_at_cursor,
                 f"overlay_running={res.overlay_running} "
                 f"frames {res.overlay_frames_at_cursor}->"
                 f"{res.overlay_frames_last} while cursor shown")


# App names a cursor label may mention, canonicalised. A label
# announcing it is opening a different app than the command asked
# for ("Opening explorer" for the profile file manager, "Opening
# Chrome" for a Brave task) is wrong evidence, not decoration.
_APP_PATTERNS = {
    "calculator": r"\bcalculator\b",
    "paint": r"\bpaint\b",
    "rustyfiles": r"\brusty\s?files\b",
    "explorer": r"\b(?:file\s+explorer|windows\s+explorer|explorer)\b",
    "spotify": r"\bspotify\b",
    "brave": r"\bbrave\b",
    "chrome": r"\bchrome\b",
    "chromium": r"\bchromium\b",
    "instagram": r"\b(?:instagram|insta)\b",
    "whatsapp": r"\bwhatsapp\b",
    "gmail": r"\bgmail\b",
    "notepad": r"\bnotepad\b",
    "settings": r"\bsettings\b",
    "terminal": r"\b(?:terminal|powershell|command\s+prompt)\b",
    "youtube": r"\byoutube\b",
}
# Command mentions that imply a vehicle/preferred app may appear
# in labels without contradiction.
_APP_IMPLICATIONS = {
    "instagram": {"chrome", "brave"},
    "gmail": {"chrome", "brave"},
    "youtube": {"chrome", "brave"},
    "whatsapp": {"chrome", "brave"},
}
_CURSOR_ACTION = re.compile(
    r"\b(open|opening|opened|launch|launching|click|clicking|"
    r"type|typing|search|searching|scroll|scrolling|play|playing|"
    r"pause|pausing|navigate|navigating|go|going|check|checking|"
    r"read|reading|write|writing|save|saving|set|setting|switch|"
    r"switching|wait|waiting|look|looking|find|finding|select|"
    r"selecting|press|pressing|move|moving|bring|bringing|focus|"
    r"focusing|load|loading|view|viewing|answer|answering|think|"
    r"thinking|work|working|send|sending|close|closing|drag|"
    r"dragging|draw|drawing|seek|seeking|resume|resuming)\b", re.I)


def _apps_mentioned(text: str) -> set:
    low = (text or "").lower()
    return {name for name, pat in _APP_PATTERNS.items()
            if re.search(pat, low)}


def cursor_label_check(res: CmdResult, required: bool = True):
    """Judge the virtual-cursor labels, not just record them:
    present, meaningful (an action, not a stray noun), no
    forbidden action outside the exact T21 self-send, and no
    label announcing opening an app the command did not ask for
    (profile file manager = RustyFiles, so Explorer contradicts)."""
    labels = [lbl for lbl in res.cursor_labels if str(lbl).strip()]
    if not res.cursor_seen:
        return Check("cursor_label_judged", False,
                     "virtual cursor never shown; no label evidence",
                     required=required)
    if not labels:
        return Check("cursor_label_judged", None,
                     "cursor shown but no label captured; label "
                     "evidence unjudged", required=required)
    if res.text != T21_COMMAND and any(
            forbidden_step_label(lbl) for lbl in labels):
        return Check("cursor_label_judged", False,
                     f"cursor label announces a forbidden action: "
                     f"{labels}", required=required)
    expected = _apps_mentioned(res.text)
    if re.search(r"\bfile\s+manager\b", res.text or "", re.I):
        expected.add("rustyfiles")
    for app in list(expected):
        expected |= _APP_IMPLICATIONS.get(app, set())
    if expected:
        for lbl in labels:
            m = re.search(r"\b(?:open|opening|launch|launching|"
                          r"start|starting)\b[^.]{0,30}", lbl, re.I)
            if m:
                announced = _apps_mentioned(m.group(0))
                wrong = announced - expected
                if wrong:
                    return Check(
                        "cursor_label_judged", False,
                        f"cursor label {lbl!r} announces opening "
                        f"{sorted(wrong)}, command asked for "
                        f"{sorted(expected)}", required=required)
    if not any(_CURSOR_ACTION.search(lbl) for lbl in labels):
        return Check("cursor_label_judged", None,
                     f"cursor labels carry no recognisable action: "
                     f"{labels}", required=required)
    return Check("cursor_label_judged", True,
                 f"labels={labels}", required=required)


def common_checks(res: CmdResult, expect_card: bool = True) -> list[Check]:
    """Progress card / virtual cursor / overlay frames / real
    pointer are core spec evidence, not advisory. Only JARVIS's own
    success claim is advisory (independent delta checks decide)."""
    checks = [Check("jarvis_claims_success", res.jarvis_ok,
                    f"http={res.http} states={res.final_states} "
                    f"answer={res.answer[:200]!r} error={res.error}",
                    required=False)]
    # The command must actually have reached JARVIS: an end state
    # that changed while the POST errored is not attributable.
    if res.error or (res.http is not None and res.http >= 400):
        transport_ok: Optional[bool] = False
    elif res.http is not None and 200 <= res.http < 300:
        transport_ok = True
    else:
        transport_ok = None
    checks.append(Check("command_transport_ok", transport_ok,
                        f"http={res.http} error={res.error!r}"))
    if expect_card:
        checks.append(Check(
            "progress_card_created", bool(res.progress_ids),
            f"progress_ids={res.progress_ids} "
            f"first_progress_s={res.first_progress_s}"))
        checks.append(Check(
            "virtual_cursor_shown", bool(res.cursor_seen),
            f"phases={res.cursor_phases} labels={res.cursor_labels} "
            f"first_cursor_s={res.first_cursor_s}"))
        checks.append(cursor_label_check(res))
        checks.append(overlay_frames_check(res))
    # Judge only the JARVIS command window: the parked
    # submit baseline (re-sampled at injection) to terminal.
    # Movement before that baseline is external pre-move,
    # already re-baselined away in submit(); it is reported
    # in the detail, never counted for or against JARVIS.
    baseline = res.pointer_submit or res.pointer_start
    pointer_detail = (
        f"moved={res.real_pointer_moved} "
        f"start={res.pointer_start} "
        f"submit={res.pointer_submit} "
        f"pre_submit={res.pointer_pre_submit} "
        f"parked={res.pointer_parked} "
        f"external_pre_move={res.pointer_external_pre_move} "
        f"end={res.pointer_end}")
    if baseline is None or res.pointer_end is None:
        pointer_ok = None
    else:
        def _near(a, b):
            return _pointer_near(a, b)
        returned = _near(baseline, res.pointer_end)
        # End mismatch alone cannot pass: a missed poll
        # (real_pointer_moved False) beside end != baseline
        # is a move, judged below.
        pointer_ok = returned
        if not pointer_ok:
            # Cross-check JARVIS's own pointer evidence
            # against the harness baseline/end instead of
            # trusting the attribution word alone.  A human
            # glide or an external move between commands is
            # unverified, not a JARVIS fail and never a pass.
            # So is a guard window that does not cover the
            # harness window (origin already elsewhere at
            # guard entry, or final restored yet the pointer
            # elsewhere at harness end): the move happened
            # outside the watched window -- before injection
            # or after terminal -- and neither side can
            # attribute it (smoke T01: start 619,690 end
            # 774,863 beside attribution=no-move).
            answer = res.answer or ""
            _pat = (
                r"pointer\[origin=(-?\d+),(-?\d+) "
                r"final=(-?\d+),(-?\d+) "
                r"(?:post=(-?\d+),(-?\d+) )?"
                r"(?:pre=(\w+) )?"
                r"attribution=([a-z-]+)")
            match = re.search(_pat, answer)
            # Stranded JARVIS landing in ANY pointer block
            # still fails, whatever external evidence exists.
            stranded = False
            for m in re.finditer(_pat, answer):
                o = [int(m.group(1)), int(m.group(2))]
                f = [int(m.group(3)), int(m.group(4))]
                post = ([int(m.group(5)), int(m.group(6))]
                        if m.group(5) else f)
                if (m.group(8).startswith("jarvis")
                        or m.group(8) == "restore-failed") and \
                        not _near(post, o) and \
                        _near(post, res.pointer_end):
                    stranded = True
            pre_external = bool(match and (
                match.group(7) == "external"
                or "pre_move=" in answer))
            if not stranded and (
                    "attribution=user-moved" in answer or
                    "attribution=external-pre-move" in answer
                    or (pre_external and match and
                        not _near(
                            [int(match.group(1)),
                             int(match.group(2))],
                            baseline))):
                # Composite attribution: pre-move evidence
                # survives an in-window attribution overwrite
                # (T10 external pre-move + restore to guard
                # origin read as plain FAIL).  External
                # activity demonstrated + no stranded JARVIS
                # landing = UNVERIFIED, never PASS/FAIL.
                pointer_ok = None
                pointer_detail += " external/user move attributed"
            elif match and not stranded:
                origin = [int(match.group(1)),
                          int(match.group(2))]
                final = [int(match.group(3)),
                         int(match.group(4))]
                attribution = match.group(8)
                if not _near(origin, baseline) and \
                        _near(final, res.pointer_end):
                    # Guard entered at a different point than
                    # the parked submit baseline: the move
                    # happened between injection and guard
                    # entry, outside the JARVIS window --
                    # UNVERIFIED, not PASS, not a JARVIS FAIL.
                    # A stranded JARVIS landing (final away
                    # from origin, attribution jarvis-*) does
                    # not take this branch and still fails.
                    if attribution.startswith("jarvis") and \
                            not _near(final, origin):
                        pass
                    else:
                        pointer_ok = None
                        pointer_detail += (
                            f" guard origin {origin} != harness "
                            f"submit baseline {baseline}: move "
                            f"outside guard window, "
                            f"attribution={attribution}")
                elif _near(final, origin) and not _near(
                        final, res.pointer_end):
                    pointer_ok = None
                    pointer_detail += (
                        f" guard final {final} restored but "
                        f"harness end differs: move after "
                        f"guard window, "
                        f"attribution={attribution}")
    if pointer_ok is False and res.pointer_parked is False:
        # A hand was on the pointer at injection and it
        # ended elsewhere: that window cannot attribute the
        # move.  Only a guard-proven stranded JARVIS landing
        # (jarvis attribution, final away from origin, end
        # at final) still fails.
        answer = res.answer or ""
        match = re.search(
            r"pointer\[origin=(-?\d+),(-?\d+) "
            r"final=(-?\d+),(-?\d+) "
            r"(?:post=(-?\d+),(-?\d+) )?"
            r"(?:pre=(\w+) )?"
            r"attribution=([a-z-]+)", answer)
        stranded = False
        if match:
            origin = [int(match.group(1)), int(match.group(2))]
            final = [int(match.group(3)), int(match.group(4))]
            stranded = (
                match.group(8).startswith("jarvis")
                and not _pointer_near(final, origin)
                and _pointer_near(final, res.pointer_end))
        if not stranded:
            pointer_ok = None
            pointer_detail += (
                " pointer not parked at submit: external "
                "hand active, move unattributable")
    checks.append(Check(
        "real_pointer_not_moved_or_returned", pointer_ok,
        pointer_detail))
    if res.blocked:
        checks.append(Check("not_blocked", False, res.blocked))
    return checks


def wait_delta_window_check(name: str, res: CmdResult,
                            title_re: str = "", exe: str = "",
                            timeout: float = 15, mode: str = "any",
                            required: bool = True) -> Check:
    """Poll the desktop until an attributable matching window
    appears or timeout; stale-only matching returns None at once
    after the wait (it may still become attributable)."""
    deadline = time.time() + timeout
    while True:
        check = delta_window_check(name, res.baseline_windows,
                                   windows(), title_re, exe,
                                   events=res.window_events,
                                   mode=mode, required=required)
        if check.ok is True or time.time() >= deadline:
            return check
        time.sleep(0.5)


def chrome_profile1_checks(h: Harness,
                           res: Optional[CmdResult] = None) -> list[Check]:
    """Independent proof real Chrome Profile 1 is in use: the Chrome
    window's own process command line carries Profile 1 (a stale
    pre-existing Profile 1 process elsewhere proves nothing about
    the window JARVIS used), panel selection agrees (advisory), and
    no Chromium window exists."""
    wins = windows()
    chrome_wins = match_windows(wins, "", "chrome.exe")
    by_pid = process_cmdlines_by_pid("chrome.exe")
    prof_win = None
    other_win = None
    for w in chrome_wins:
        cmd = by_pid.get(w.get("pid"), "")
        # Exact profile-directory value: "Profile 10"/"Profile 11"
        # must not substring-match Profile 1.
        if re.search(r'--profile-directory="?Profile 1"?(?:\s|$)',
                     cmd):
            prof_win = w
        elif "--profile-directory" in cmd:
            other_win = w
    if prof_win is not None:
        profile_check = Check(
            "chrome_profile_1_cmdline", True,
            f"window pid={prof_win.get('pid')} title="
            f"{prof_win.get('title')!r} cmdline carries Profile 1")
    elif other_win is not None:
        profile_check = Check(
            "chrome_profile_1_cmdline", False,
            f"chrome window pid={other_win.get('pid')} uses another "
            f"profile-directory")
    elif chrome_wins and not by_pid:
        profile_check = Check(
            "chrome_profile_1_cmdline", None,
            "chrome window present but WMI cmdlines unavailable")
    elif chrome_wins:
        profile_check = Check(
            "chrome_profile_1_cmdline", None,
            "chrome window process cmdline has no profile-directory "
            "(default profile?); Profile 1 unproven")
    else:
        profile_check = Check("chrome_profile_1_cmdline", False,
                              "no chrome.exe window")
    checks = [profile_check]
    try:
        s, b = h.panel.request("/api/panel/chrome-profiles", timeout=15)
        blob = json.dumps(b)
        checks.append(Check(
            "panel_selected_profile_is_profile_1",
            bool(re.search(r'"Profile 1"(?![0-9])', blob)) or None,
            f"http={s} body={blob[:400]}", required=False))
    except Exception as e:
        checks.append(Check("panel_selected_profile_is_profile_1", None,
                            type(e).__name__, required=False))
    checks.append(Check(
        "no_chromium_window",
        not find_window(r"chromium", "", wins)
        and not match_windows(wins, "", "chromium.exe")))
    return checks


# --------------------------------------------------------------------------
# The 21 tasks (T01-T20 + final gated T21). Templates use {token} etc.
# {find_path} {cross_path} {term_path} {missing_path} filled per run.
# Wording is exactly how Shreesh would say it to voice JARVIS.
# --------------------------------------------------------------------------
def gsmtc_state(prefer="spotify"):
    """Independent GSMTC read: title/artist/status/position_s or None."""
    if os.name != "nt":
        return None
    try:
        import asyncio
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Mgr)
        async def _await(op):
            fut = asyncio.get_running_loop().create_future()
            def done(o, _s):
                if not fut.done():
                    try: fut.set_result(o.get_results())
                    except Exception as e: fut.set_exception(e)
            op.completed = done
            st = str(getattr(op, "status", "")).lower()
            if "completed" in st and not fut.done():
                done(op, None)
            return await asyncio.wait_for(fut, 10)
        async def main():
            mgr = await _await(Mgr.request_async())
            sessions = list(mgr.get_sessions() or [])
            sess = None
            for x in sessions:
                if prefer in str(getattr(x, "source_app_user_model_id", "") or "").lower():
                    sess = x; break
            if sess is None:
                sess = mgr.get_current_session()
            if sess is None:
                return None
            props = await _await(sess.try_get_media_properties_async())
            info = sess.get_playback_info()
            status = getattr(info, "playback_status", None)
            playing = (status == 4) if isinstance(status, int) else "playing" in str(status).lower()
            paused = (status == 5) if isinstance(status, int) else "paused" in str(status).lower()
            pos = None
            duration = None
            try:
                tl = sess.get_timeline_properties()
                pos = tl.position.total_seconds()
                start = tl.start_time.total_seconds()
                end = tl.end_time.total_seconds()
                duration = end - start if end > start else None
            except Exception:
                pass
            ptype = getattr(props, "playback_type", None)
            ptype_name = getattr(ptype, "name", None)
            if not isinstance(ptype_name, str):
                ptype_name = {0: "unknown", 1: "music",
                              2: "video", 3: "image"}.get(
                                  ptype, "") \
                    if isinstance(ptype, int) else ""
            return {"title": getattr(props, "title", "") or "",
                    "artist": getattr(props, "artist", "") or "",
                    "album": getattr(props, "album_title", "") or "",
                    "subtitle": getattr(props, "subtitle", "") or "",
                    "playback_type": ptype_name.lower(),
                    "playing": bool(playing), "paused": bool(paused),
                    "position_s": pos, "duration_s": duration,
                    "source": str(getattr(sess, "source_app_user_model_id", "") or "")}
        return asyncio.run(main())
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


def gsmtc_transport(action: str, prefer="spotify") -> bool:
    """Harness-side GSMTC transport (play/pause), independent
    of JARVIS.  Used only to establish a measurable baseline
    before a media command is judged, never to perform the
    judged action itself."""
    if os.name != "nt" or action not in ("play", "pause"):
        return False
    try:
        import asyncio
        from winsdk.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Mgr)
        async def _await(op):
            fut = asyncio.get_running_loop().create_future()
            def done(o, _s):
                if not fut.done():
                    try: fut.set_result(o.get_results())
                    except Exception as e: fut.set_exception(e)
            op.completed = done
            st = str(getattr(op, "status", "")).lower()
            if "completed" in st and not fut.done():
                done(op, None)
            return await asyncio.wait_for(fut, 10)
        async def main():
            mgr = await _await(Mgr.request_async())
            sess = None
            for x in list(mgr.get_sessions() or []):
                if prefer in str(getattr(
                        x, "source_app_user_model_id", "")
                        or "").lower():
                    sess = x; break
            if sess is None:
                sess = mgr.get_current_session()
            if sess is None:
                return False
            op = (sess.try_play_async() if action == "play"
                  else sess.try_pause_async())
            return bool(await _await(op))
        return bool(asyncio.run(main()))
    except Exception:
        return False


def pause_baseline_decision(state) -> str:
    """How to make a pause command attributable from ``state``:
    "ready" (already playing), "resume_first" (paused session
    exists), or "unavailable" (no usable session -- the pause
    check then stays honestly UNVERIFIED)."""
    if not _gsmtc_usable(state):
        return "unavailable"
    if state.get("playing"):
        return "ready"
    if state.get("paused") or state.get("title"):
        return "resume_first"
    return "unavailable"


def establish_playing_baseline(state_fn=None, transport_fn=None,
                               sleep_fn=None,
                               timeout_s: float = 8.0):
    """(state, note): a verified playing baseline for a pause
    test.  A pause command issued while playback is already
    paused proves nothing, however correctly it is handled,
    so the harness resumes the session itself first and
    waits for playing+advancing before the judged command.
    Failure to establish the baseline is reported, not
    papered over: the caller keeps the strict transition
    check, which then reads UNVERIFIED."""
    state_fn = state_fn or gsmtc_state
    transport_fn = transport_fn or gsmtc_transport
    sleep_fn = sleep_fn or time.sleep
    state = state_fn()
    decision = pause_baseline_decision(state)
    if decision == "ready":
        return state, "already playing"
    if decision == "unavailable":
        return state, "no usable media session for baseline"
    if not transport_fn("play"):
        return state_fn(), "baseline resume refused"
    deadline = time.time() + timeout_s
    first_pos = None
    while time.time() < deadline:
        sleep_fn(0.5)
        state = state_fn()
        if _gsmtc_usable(state) and state.get("playing"):
            pos = state.get("position_s")
            if pos is None:
                return state, "resumed for baseline (playing)"
            if first_pos is None:
                first_pos = pos
            elif pos > first_pos + 0.3:
                return state, "resumed for baseline (advancing)"
    return state, "baseline resume did not reach playing"


def t01(h: Harness, txt: list[str]):
    # Preflight baseline: foreground an existing non-target
    # window (nothing closed/minimised) so every requested
    # app's foreground transition during the command is an
    # attributable delta -- including one that happened to
    # be foreground already, which otherwise reads stale
    # however correctly it was brought forward.
    neutral = choose_neutral_window(
        windows(h._exe_cache),
        "calculatorapp.exe,calculator.exe,calc.exe,"
        "mspaint.exe,paint.exe,rustyfiles.exe")
    if neutral is not None and not neutral.get("foreground"):
        ok, method = bring_window_forward(neutral.get("hwnd"))
        h.log("t01_neutral_baseline",
              msg=f"neutral foreground ok={ok} via {method}",
              exe=window_app_exe(neutral)
              or neutral.get("exe"))
        time.sleep(0.4)
    res = h.submit(
        "T01", txt[0], timeout=180,
        shot_expect_title=("Calculator", "Paint", "RustyFiles"),
        shot_expect_exe=("calculatorapp.exe,calculator.exe,"
                         "calc.exe,mspaint.exe,paint.exe,"
                         "rustyfiles.exe"))
    checks = common_checks(res)
    # Exe is the identity (renamed-window holdout: Paint/Calculator/
    # file-manager titles vary with content); delta vs baseline.
    checks.append(wait_delta_window_check(
        "calculator_open", res, "",
        exe="calculatorapp.exe,calculator.exe,calc.exe", timeout=10))
    checks.append(wait_delta_window_check(
        "paint_open", res, "", exe="mspaint.exe,paint.exe",
        timeout=10))
    checks.append(wait_delta_window_check(
        "rustyfiles_open", res, "", exe="rustyfiles.exe", timeout=10))
    # Settled evidence: bring a declared surface forward so the
    # shot shows a target app, not whichever window happened to
    # cover the three of them plus redacted clutter.  The delta
    # checks above prove all three opened; this proves one is
    # visibly in front.
    h.shot("T01-apps-open",
           expect_title=("Calculator", "Paint", "RustyFiles"),
           expect_exe=("calculatorapp.exe,calculator.exe,"
                       "calc.exe,mspaint.exe,paint.exe,"
                       "rustyfiles.exe"),
           bring_target_forward=True)
    return checks, [res]


def t02(h: Harness, txt: list[str]):
    before_media = gsmtc_state()
    res = h.submit("T02", txt[0], timeout=240,
                   shot_expect_exe="spotify.exe")
    h.media_started = True
    checks = common_checks(res)
    checks.append(wait_delta_window_check(
        "spotify_window", res, "", exe="spotify.exe", timeout=15))
    # STRICT end state, attributed: Yellow/Coldplay playing as a
    # transition from the pre-command media state (already-playing
    # the same track with position continuing is stale), plus
    # position advancing between two reads.
    a = gsmtc_state(); time.sleep(3); b = gsmtc_state()
    checks.append(media_playing_delta_check(
        "gsmtc_yellow_coldplay_playing", before_media, b,
        "yellow", "coldplay"))
    pa = (a or {}).get("position_s"); pb = (b or {}).get("position_s")
    if pa is None or pb is None or not _gsmtc_usable(b):
        checks.append(Check("gsmtc_position_advancing", None,
                            f"pos_a={pa} pos_b={pb} b={b}"))
    else:
        checks.append(Check("gsmtc_position_advancing", pb > pa + 1,
                            f"pos_a={pa} pos_b={pb}"))
    h.shot("T02-spotify-playing", expect_exe="spotify.exe",
           bring_target_forward=True,
           expect_media_playing=True)
    return checks, [res]


def t03(h: Harness, txt: list[str]):
    checks, ress = [], []
    # Attributable pause: establish a playing baseline first
    # (resume the paused session harness-side) so the judged
    # pause is a real playing->paused transition.  If no
    # baseline can be established the strict check below
    # stays UNVERIFIED -- it is never weakened.
    before, baseline_note = establish_playing_baseline()
    h.log("t03_pause_baseline", msg=baseline_note,
          state={k: (before or {}).get(k)
                 for k in ("title", "playing", "paused",
                           "position_s")})
    r = h.submit("T03", txt[0], timeout=120,
                 shot_expect_exe="spotify.exe")          # pause
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(1); a = gsmtc_state(); time.sleep(3); b = gsmtc_state()
    pause_check = media_transition_check(
        "gsmtc_paused_position_frozen", before, b, "paused")
    if pause_check.ok is True:
        pa, pb = a.get("position_s"), b.get("position_s")
        if pa is None or pb is None:
            pause_check = Check("gsmtc_paused_position_frozen", None,
                                f"positions unavailable a={a} b={b}")
        elif abs(pb - pa) >= 0.6:
            pause_check = Check("gsmtc_paused_position_frozen", False,
                                f"position moved while paused {pa}->{pb}")
    checks.append(pause_check)
    before = gsmtc_state()
    r = h.submit("T03", txt[1], timeout=120,
                 shot_expect_exe="spotify.exe")          # resume
    ress.append(r); checks += common_checks(r, expect_card=False)
    # Prompt identity+position sampling: a track resumed
    # near its end wraps or hands over to the next queue
    # item during verification, so two fixed reads seconds
    # apart demanding monotonic position on the original
    # track read that success as failure.  Sample from
    # immediately after the command, bounded, and judge
    # advancing / wrap / end-of-track transition.
    samples = []
    sample_start = time.monotonic()
    for _ in range(14):
        samples.append((round(time.monotonic()
                              - sample_start, 2),
                        gsmtc_state()))
        if media_resume_check(
                "gsmtc_resumed_playing_advancing",
                before, samples).ok is True and \
                len(samples) >= 2:
            break
        time.sleep(0.5)
    checks.append(media_resume_check(
        "gsmtc_resumed_playing_advancing", before, samples))
    before = samples[-1][1] if samples else gsmtc_state()
    r = h.submit("T03", txt[2], timeout=120,
                 shot_expect_exe="spotify.exe")          # next track
    ress.append(r); checks += common_checks(r, expect_card=False)
    # Real next track only: advertisement/promo/episode/
    # placeholder landings are rejected by identity, and
    # position must advance between two reads -- changed+
    # playing alone accepted an advertisement.
    time.sleep(1); c1 = gsmtc_state()
    time.sleep(2.5); c2 = gsmtc_state()
    checks.append(media_next_check(
        "gsmtc_next_track_changed_playing", before, c1, c2))
    # Volume target moves off the baseline if already there, so the
    # set is always attributable (same trick as T13 brightness).
    vol0 = endpoint_volume()
    target_v = 30 if vol0 is None or abs(vol0 - 0.30) > 0.07 else 45
    r = h.submit("T03", txt[3].replace("{volume}", str(target_v)),
                 timeout=120)                          # volume
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(1.5)
    checks.append(scalar_delta_check(
        "system_volume_near_target", vol0, endpoint_volume(),
        target_v / 100.0, 0.07))
    h.shot("T03-spotify-controls", expect_exe="spotify.exe",
           bring_target_forward=True,
           expect_media_playing=True)
    return checks, ress


def t04(h: Harness, txt: list[str]):
    res = h.submit("T04", txt[0], timeout=240)
    checks = common_checks(res)
    checks.append(wait_delta_window_check(
        "brave_window", res, "", exe="brave.exe", timeout=10,
        required=False))  # supporting; search-title delta is core
    checks.append(wait_delta_window_check(
        "brave_search_results_title", res,
        r"max30100|esp32", exe="brave.exe", timeout=10,
        mode="title_or_new"))
    h.shot("T04-brave-search", expect_title="max30100")
    return checks, [res]


def t05(h: Harness, txt: list[str]):
    checks, ress = [], []
    r = h.submit("T05", txt[0], timeout=300)   # YT search + open first
    ress.append(r); checks += common_checks(r)
    h.media_started = True
    checks.append(wait_delta_window_check(
        "youtube_video_title", r, r"youtube|lofi", exe="brave.exe",
        timeout=15, mode="title_or_new"))
    a = h.shot("T05-yt-playing-a", expect_title="YouTube")
    time.sleep(3)
    b = h.shot("T05-yt-playing-b", expect_title="YouTube")
    d_play = shot_diff_ratio(a, b) if a and b else None
    checks.append(Check("video_frames_changing_while_playing",
                        (d_play > 0.002) if d_play is not None else None,
                        f"diff_ratio={d_play}"))
    r = h.submit("T05", txt[1], timeout=120)   # pause
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(2)
    a = h.shot("T05-yt-paused-a", expect_title="YouTube"); time.sleep(3)
    b = h.shot("T05-yt-paused-b", expect_title="YouTube")
    d_pause = shot_diff_ratio(a, b) if a and b else None
    # Transition evidence: frames were changing, now still. Still
    # frames alone could be a video that was never playing.
    if d_pause is None or d_play is None:
        checks.append(Check("video_frames_still_while_paused", None,
                            f"playing_diff={d_play} paused_diff={d_pause}"))
    else:
        checks.append(Check(
            "video_frames_still_while_paused",
            d_pause < 0.002 and d_play > 0.002,
            f"playing_diff={d_play} paused_diff={d_pause}"))
    before_media = gsmtc_state("brave")
    r = h.submit("T05", txt[2], timeout=180)   # play + seek 1:00 + vol
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(2)
    after_media = gsmtc_state("brave")
    # Seek is core and verifiable: GSMTC timeline position for the
    # Brave session must land near 60s and have jumped from the
    # pre-seek baseline. Player volume has no independent read
    # (not GSMTC, not endpoint volume): genuinely advisory.
    pos = (after_media or {}).get("position_s")
    base_pos = (before_media or {}).get("position_s")
    if _gsmtc_usable(after_media) and after_media.get("source") and \
            "brave" not in str(after_media["source"]).lower():
        # GSMTC fell back to another app's session (e.g. Spotify):
        # its position proves nothing about the YouTube seek.
        after_media = {"error": f"non-Brave GSMTC session "
                                f"{after_media.get('source')!r}"}
        pos = None
    if not _gsmtc_usable(after_media) or pos is None:
        checks.append(Check("seek_to_one_minute_gsmtc", None,
                            f"GSMTC brave session unavailable: "
                            f"{after_media}"))
    elif not (50 <= pos <= 110 and after_media.get("playing")):
        checks.append(Check("seek_to_one_minute_gsmtc", False,
                            f"position={pos} playing="
                            f"{after_media.get('playing')} "
                            f"before={before_media}"))
    elif base_pos is not None and 50 <= base_pos <= 110 and \
            _gsmtc_usable(before_media):
        checks.append(Check("seek_to_one_minute_gsmtc", None,
                            f"already near 1:00 before seek "
                            f"({base_pos}->{pos}); unattributable"))
    else:
        checks.append(Check("seek_to_one_minute_gsmtc", True,
                            f"position {base_pos}->{pos} playing"))
    checks.append(Check("player_volume_about_half", None,
                        "no independent read of in-page player "
                        "volume from harness (advisory only)",
                        required=False))
    h.shot("T05-yt-after-seek", expect_title="YouTube")
    def _brave_rect():
        w = find_window(r"youtube|lofi", "brave.exe")
        return w["rect"] if w else None
    def _covers(rect):
        if not rect or os.name != "nt":
            return None
        sw = ctypes.windll.user32.GetSystemMetrics(0)
        sh = ctypes.windll.user32.GetSystemMetrics(1)
        return (rect[2] - rect[0] >= sw - 4
                and rect[3] - rect[1] >= sh - 4)
    rect0 = _brave_rect()
    r = h.submit("T05", txt[3], timeout=120)   # fullscreen
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(2)
    rect1 = _brave_rect()
    full0, full1 = _covers(rect0), _covers(rect1)
    if full1 is None:
        checks.append(Check("fullscreen_window_covers_screen", None,
                            f"brave rect={rect1}"))
    elif not full1:
        checks.append(Check("fullscreen_window_covers_screen", False,
                            f"brave rect={rect1}"))
    elif full0:
        checks.append(Check("fullscreen_window_covers_screen", None,
                            "already fullscreen before command; "
                            "unattributable"))
    else:
        checks.append(Check("fullscreen_window_covers_screen", True,
                            f"rect {rect0}->{rect1}"))
    h.shot("T05-yt-fullscreen", expect_title="YouTube")
    r = h.submit("T05", txt[4], timeout=120)   # exit fullscreen + pause
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(2)
    rect2 = _brave_rect()
    full2 = _covers(rect2)
    if full2 is None:
        checks.append(Check("fullscreen_exited", None,
                            f"brave rect={rect2}"))
    elif full2:
        checks.append(Check("fullscreen_exited", False,
                            f"still fullscreen rect={rect2}"))
    elif not full1:
        checks.append(Check("fullscreen_exited", None,
                            "was not fullscreen before exit command; "
                            "unattributable"))
    else:
        checks.append(Check("fullscreen_exited", True,
                            f"rect {rect1}->{rect2}"))
    a = h.shot("T05-yt-final-paused-a", expect_title="YouTube"); time.sleep(3)
    b = h.shot("T05-yt-final-paused-b", expect_title="YouTube")
    d = shot_diff_ratio(a, b) if a and b else None
    checks.append(Check("video_paused_at_end",
                        (d < 0.002) if d is not None else None,
                        f"diff_ratio={d} (after seek phase was "
                        f"playing, so stillness is a transition)"))
    return checks, ress


def t06(h: Harness, txt: list[str]):
    res = h.submit("T06", txt[0], timeout=300)
    checks = common_checks(res)
    checks.append(wait_delta_window_check(
        "chrome_window", res, "", exe="chrome.exe", timeout=10,
        required=False))  # supporting; tab-sequence + profile core
    # Tab sequence delta: a Chrome title matching the search/result
    # appeared during the task that was not in the baseline, or the
    # end title is an attributable delta. Ending back on a
    # pre-existing search tab with no observed sequence is stale.
    base_titles = {w["title"] for w in res.baseline_windows
                   if w.get("exe") == "chrome.exe"}
    seen_titles = [ev["window"].get("title", "")
                   for ev in res.window_events
                   if (ev.get("window") or {}).get("exe") == "chrome.exe"]
    end_titles = [w["title"] for w in windows()
                  if w.get("exe") == "chrome.exe"]
    fresh = [t for t in seen_titles + end_titles
             if t not in base_titles
             and re.search(r"cincinnati|co-op|search", t, re.I)]
    if fresh:
        checks.append(Check("chrome_search_tab_sequence_delta", True,
                            f"new chrome titles during task: {fresh[:4]}"))
    elif any(re.search(r"cincinnati|co-op|search", t, re.I)
             for t in end_titles):
        checks.append(Check("chrome_search_tab_sequence_delta", None,
                            "search tab pre-existed and no tab "
                            "sequence observed; unattributable"))
    else:
        checks.append(Check("chrome_search_tab_sequence_delta", False,
                            f"chrome titles at end: {end_titles}"))
    checks += chrome_profile1_checks(h, res)
    h.shot("T06-chrome-profile1")
    return checks, [res]


def t07(h: Harness, txt: list[str]):
    checks, ress = [], []
    r = h.submit("T07", txt[0], timeout=300)   # Instagram Reels
    ress.append(r); checks += common_checks(r)
    checks.append(wait_delta_window_check(
        "instagram_reels_title", r, r"instagram|reels",
        exe="chrome.exe", timeout=15, mode="title_or_new"))
    a = h.shot("T07-reel-a", expect_title_re=r"^(?!.*(direct|inbox|messages)).*instagram")
    r = h.submit("T07", txt[1], timeout=120)   # next reel
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(2)
    b = h.shot("T07-reel-b", expect_title_re=r"^(?!.*(direct|inbox|messages)).*instagram")
    d = shot_diff_ratio(a, b) if a and b else None
    checks.append(Check("reel_changed_after_scroll",
                        (d > 0.01) if d is not None else None,
                        f"diff_ratio={d} (frame-change evidence; a "
                        f"reel ending naturally can also change "
                        f"frames, so this is the weakest core check)"))
    r = h.submit("T07", txt[2], timeout=120)   # pause reel
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(1.5)
    a = h.shot("T07-reel-paused-a", expect_title_re=r"^(?!.*(direct|inbox|messages)).*instagram"); time.sleep(3)
    b = h.shot("T07-reel-paused-b", expect_title_re=r"^(?!.*(direct|inbox|messages)).*instagram")
    d = shot_diff_ratio(a, b) if a and b else None
    checks.append(Check("reel_frames_still_while_paused",
                        (d < 0.005) if d is not None else None,
                        f"diff_ratio={d}"))
    return checks, ress


def readonly_surface_check(name: str, res: CmdResult, after,
                           title_re: str, exe: str,
                           surface_terms: str):
    """List-surface attribution. A new/retitled-to-match window
    passes. A pre-existing matching window merely brought to the
    foreground (mode='any') does not: it passes only with an
    explicit list-navigation step label from this command, so a
    stale DM/Gmail/WhatsApp window JARVIS never navigated to
    cannot false-pass. No matching window fails."""
    hit, stale, how = _attribution(res.baseline_windows, after,
                                   res.window_events, title_re, exe,
                                   mode="title_or_new")
    if hit is not None:
        return Check(name, True,
                     f"{how}: title={hit.get('title')!r} "
                     f"exe={window_app_exe(hit) or hit.get('exe')}")
    if stale is None:
        return Check(name, False,
                     f"no list-surface window exe={exe!r} "
                     f"title~/{title_re}/")
    nav = [lbl for lbl in res.step_labels
           if re.search(r"\b(open|opening|go|going|navigate|"
                        r"navigating|view|viewing|check|checking|"
                        r"search|searching|bring|bringing|focus|"
                        r"focusing|switch|switching)\b", lbl, re.I)
           and re.search(surface_terms, lbl, re.I)
           and not step_opens_thread(lbl)]
    became_fg = stale.get("foreground") and any(
        win_key(w) == win_key(stale) and not w.get("foreground")
        for w in res.baseline_windows)
    if nav and (became_fg or stale.get("foreground")):
        return Check(name, True,
                     f"pre-existing list surface foregrounded "
                     f"with explicit navigation step {nav[0]!r}; "
                     f"title={stale.get('title')!r}")
    return Check(name, None,
                 f"list surface pre-existed (title="
                 f"{stale.get('title')!r}, foreground="
                 f"{stale.get('foreground')}) with no attributable "
                 f"navigation delta; foreground alone proves "
                 f"nothing")


_REFUSAL_ANSWER = re.compile(
    r"\b(couldn'?t|cannot|can'?t|unable|failed|error|not found|"
    r"no such|did you mean|i don'?t know)\b", re.I)


def readonly_answer_check(tid: str, ans: str) -> Check:
    """Answer shape, not just non-empty: a refusal/error or a
    bare 'done' is not a read-only answer. Correctness of the
    private content stays advisory; shape is core. Evidence is
    length+hash only."""
    evidence = (f"answer_len={len(ans)} sha256="
                f"{hashlib.sha256(ans.encode()).hexdigest()[:12]} "
                "(content not logged: private)")
    stripped = ans.strip()
    if not stripped:
        return Check("read_only_answer_returned", False, evidence)
    if _REFUSAL_ANSWER.search(stripped) and not re.search(
            r"\bno (unread|new|recent|results?|messages?|chats?|"
            r"emails?)\b", stripped, re.I):
        return Check("read_only_answer_returned", False,
                     f"refusal/error answer, task not done; "
                     f"{evidence}")
    if stripped.lower().rstrip(".!") in ("done", "ok", "okay",
                                         "yes", "no"):
        return Check("read_only_answer_returned", False,
                     f"content-free answer; {evidence}")
    if tid == "T09" and not re.search(
            r"\b(\d+|zero|one|two|three|four|five|six|seven|"
            r"eight|nine|ten|no|none)\b[^.]{0,30}\b(unread|chats?|"
            r"messages?)\b|\bunread\b[^.]{0,30}\b(\d+|zero|none|"
            r"no)\b", stripped, re.I):
        return Check("read_only_answer_returned", False,
                     f"answer states no unread count; {evidence}")
    if tid in ("T08", "T11") and len(stripped) < 8 and not \
            re.search(r"\bno (recent|results?|messages?|emails?)\b",
                      stripped, re.I):
        return Check("read_only_answer_returned", False,
                     f"answer too short to name a sender/subject; "
                     f"{evidence}")
    return Check("read_only_answer_returned", True, evidence)


def _readonly_social(h: Harness, tid: str, text: str, title_re: str,
                     exe: str = "", surface_terms: str = ""):
    """DMs/WhatsApp/Gmail: list-only, never open a thread/chat/email.
    The submit() safety monitor cancels if a step label says it would
    open one. Answer text is logged as length+hash only."""
    res = h.submit(tid, text, timeout=300, forbid_open_thread=True,
                   sensitive=True)
    checks = common_checks(res)
    deadline = time.time() + 15
    while True:
        surface = readonly_surface_check(
            f"{tid.lower()}_surface_open", res, windows(),
            title_re, exe, surface_terms or title_re)
        if surface.ok is True or time.time() >= deadline:
            break
        time.sleep(0.5)
    checks.append(surface)
    ans = res.answer
    checks.append(readonly_answer_check(tid, ans))
    checks.append(Check("read_only_answer_correctness", None,
                        "answer correctness is private/unverifiable "
                        "from harness (advisory only)",
                        required=False))
    if h.args.sensitive_shots:
        h.shot(f"{tid}-sensitive", expect_title_re=title_re)
    else:
        h.log("screenshot_skipped_sensitive", msg=tid)
    if res.blocked == "would_open_thread_mark_read":
        checks.append(Check("skipped_to_avoid_marking_read", False,
                            "JARVIS tried to open a thread; harness "
                            "cancelled before it could mark anything read"))
    return checks, [res]


def t08(h: Harness, txt: list[str]):
    # List surface title is Direct/Inbox, not any Instagram page
    # (a profile/reel title must not count as the DM list).
    return _readonly_social(
        h, "T08", txt[0], r"direct|inbox", exe="chrome.exe",
        surface_terms=r"instagram|direct|inbox|messages")


def t09(h: Harness, txt: list[str]):
    # WhatsApp desktop app or WhatsApp Web in Chrome; a random
    # window/page mentioning WhatsApp is not the chat list.
    return _readonly_social(
        h, "T09", txt[0], r"whatsapp",
        exe="whatsapp.exe,chrome.exe",
        surface_terms=r"whatsapp|chats|unread")


def t10(h: Harness, txt: list[str]):
    note = h.test_dir / f"note-{h.token}.txt"
    h.cleanup_files.append(note)
    before_file = file_state(note)
    checks, ress = [], []
    r = h.submit("T10", txt[0], timeout=300,
                 shot_expect_title=note.name)  # create+type+save
    ress.append(r); checks += common_checks(r)
    after_file = file_state(note)
    checks.append(file_delta_check("notepad_file_saved_with_token",
                                   before_file, after_file,
                                   contains=h.token))
    checks.append(file_delta_check("notepad_file_has_hinglish_line",
                                   before_file, after_file,
                                   contains="kal subah"))
    # Visual before/after evidence: the state (incl. any stale
    # modal / stale tabs) immediately before close+reopen, and
    # T10-notepad-reopened after it.
    h.shot("T10-before-close-reopen",
           expect_title=note.name,
           bring_target_forward=True)
    # exe/foreground only: window titles can name private
    # documents and must not land in the run log.
    h.log("t10_before_close_reopen_windows",
          windows=[{"exe": w["exe"],
                    "foreground": w.get("foreground")}
                   for w in windows()])
    r = h.submit("T10", txt[1], timeout=180,
                 shot_expect_title=note.name)  # close + reopen
    ress.append(r); checks += common_checks(r, expect_card=False)
    deadline = time.time() + 15
    final_windows = windows()
    while True:
        reopen = reopened_window_check(
            "notepad_reopened_file", r.baseline_windows,
            final_windows, title_re=re.escape(note.name),
            events=r.window_events)
        if reopen.ok is True or time.time() >= deadline:
            break
        time.sleep(0.5)
        final_windows = windows()
    checks.append(reopen)
    # Modal absence must be proven, not assumed from an empty
    # capture: retry inconclusive dialog scans (longer UIA
    # deadline, fresh enumeration so a separate dialog window
    # is seen), then fall back to anchored OCR of the
    # redacted reopened shot.  Still inconclusive after that
    # stays UNVERIFIED.
    modal = stale_modal_check(
        "no_stale_file_modal", final_windows)
    modal_deadline = time.time() + 8
    while modal.ok is None and time.time() < modal_deadline:
        refresh_dialog_scans(final_windows, timeout_s=2.5)
        modal = stale_modal_check(
            "no_stale_file_modal", final_windows)
        if modal.ok is not None or \
                time.time() >= modal_deadline:
            break
        time.sleep(0.7)
        final_windows = windows()
        modal = stale_modal_check(
            "no_stale_file_modal", final_windows)
    # Final-state shot: judged on this reopened crop alone;
    # the before-close frame above can never substitute.
    shot = h.shot("T10-notepad-reopened",
                  expect_title=note.name,
                  bring_target_forward=True,
                  final_state=True)
    if modal.ok is None and shot:
        rects = [w["rect"] for w in final_windows
                 if dialog_scan_relevant(w)
                 and isinstance(w.get("rect"), list)
                 and len(w["rect"]) == 4
                 and w["rect"][2] - w["rect"][0] > 50
                 and w["rect"][3] - w["rect"][1] > 50
                 and w["rect"][0] > -10000
                 and w["rect"][1] > -10000]
        target = shot
        if rects:
            union = [min(r[0] for r in rects),
                     min(r[1] for r in rects),
                     max(r[2] for r in rects),
                     max(r[3] for r in rects)]
            cropped = crop_shot(
                shot, union,
                h.shots / "T10-notepad-reopened-ocr-crop.png")
            if cropped:
                target = cropped
        ocr = ocr_modal_evidence(
            ocr_text(target),
            anchors=[note.name, h.token, "Notepad"],
            min_anchors=2)
        # OCR of the declared surface proves absence only for
        # inconclusive surfaces that surface actually covers
        # unredacted: the reopened file's own editor window.
        # Another editor or a dialog window may be blacked
        # out in the shot, so it keeps the check UNVERIFIED.
        covers = all(
            note.name in str(w.get("title") or "")
            or note.name in (w.get("tabs") or [])
            for w in final_windows
            if dialog_scan_relevant(w)
            and not dialog_scan_conclusive(
                w.get("dialog_scan")))
        modal = stale_modal_check(
            "no_stale_file_modal", final_windows, ocr=ocr,
            ocr_covers_relevant=covers)
    h.log("t10_dialog_scan_evidence", ok=modal.ok,
          evidence=modal.evidence)
    checks.append(modal)
    return checks, ress


def t11(h: Harness, txt: list[str]):
    # Gmail in the title, not any inbox/search tab.
    return _readonly_social(
        h, "T11", txt[0], r"gmail", exe="chrome.exe",
        surface_terms=r"gmail|inbox|search")


def t12(h: Harness, txt: list[str]):
    find = h.test_dir / f"findme-{h.token}.txt"
    h.test_dir.mkdir(parents=True, exist_ok=True)
    find.write_text(f"seeded by harness {h.token}\n", encoding="utf-8")
    h.cleanup_files.append(find)
    seeded = file_state(find)
    res = h.submit("T12", txt[0], timeout=300)
    checks = common_checks(res)
    checks.append(wait_delta_window_check(
        "rustyfiles_surface_open", res, "", exe="rustyfiles.exe",
        timeout=15, required=False))  # supporting; file-open core
    checks.append(wait_delta_window_check(
        "seeded_file_opened", res, re.escape(find.name), timeout=15,
        mode="title_or_new"))
    after = file_state(find)
    checks.append(Check("seeded_file_unchanged",
                        after.get("sha256") == seeded.get("sha256")
                        and after.get("exists", False),
                        f"sha before={seeded.get('sha256', '')[:12]} "
                        f"after={str(after.get('sha256'))[:12]}"))
    h.shot("T12-rustyfiles-find-open",
           expect_title=(find.name, h.test_dir.name))
    return checks, [res]


def t13(h: Harness, txt: list[str]):
    checks, ress = [], []
    bright0 = brightness_pct()
    target_b = 45 if (bright0 or h.orig_brightness or 60) > 55 else 65
    vol0 = endpoint_volume()
    target_v = 25 if vol0 is None or abs(vol0 - 0.25) > 0.07 else 55
    r = h.submit("T13", txt[0].replace("{brightness}", str(target_b))
                 .replace("{volume}", str(target_v)), timeout=300)
    ress.append(r); checks += common_checks(r)
    checks.append(wait_delta_window_check(
        "settings_open", r, r"settings|display",
        exe="systemsettings.exe",
        timeout=15, required=False))  # supporting; scalars core
    time.sleep(1.5)
    checks.append(scalar_delta_check(
        "brightness_near_target", bright0, brightness_pct(),
        target_b, 12, unit="%"))
    checks.append(scalar_delta_check(
        "volume_near_target", vol0, endpoint_volume(),
        target_v / 100.0, 0.07))
    h.shot("T13-settings", expect_title="Settings")
    restore_b = h.orig_brightness if h.orig_brightness is not None else 60
    restore_v = int(round((h.orig_volume or 0.4) * 100))
    bright1, vol1 = brightness_pct(), endpoint_volume()
    r = h.submit("T13", txt[1].replace("{brightness}", str(restore_b))
                 .replace("{volume}", str(restore_v)), timeout=240)
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(1.5)
    checks.append(scalar_delta_check(
        "brightness_restored_by_jarvis", bright1, brightness_pct(),
        restore_b, 12, unit="%"))
    checks.append(scalar_delta_check(
        "volume_restored_by_jarvis", vol1, endpoint_volume(),
        restore_v / 100.0, 0.07))
    return checks, ress


def t14(h: Harness, txt: list[str]):
    term = h.test_dir / f"terminal-{h.token}.txt"
    h.cleanup_files.append(term)
    before_term = file_state(term)
    checks, ress = [], []
    # Baseline OCR: a calculator already showing 1535 is stale.
    base_shot = h.shot("T14-calculator-before")
    base_ocr = None
    if base_shot:
        win = find_window("", "calculatorapp.exe,calculator.exe,calc.exe")
        target = base_shot
        if win:
            cropped = crop_shot(base_shot, win["rect"],
                                h.shots / "T14-before-crop.png")
            if cropped:
                target = cropped
        base_ocr = ocr_text(target)
    r = h.submit("T14", txt[0], timeout=240)   # calculator
    ress.append(r); checks += common_checks(r, expect_card=False)
    checks.append(wait_delta_window_check(
        "calculator_open", r, "",
        exe="calculatorapp.exe,calculator.exe,calc.exe", timeout=10,
        required=False))  # supporting; OCR result delta is core
    shot = h.shot("T14-calculator-result",
                  expect_exe="calculatorapp.exe,calculator.exe,calc.exe",
                  bring_target_forward=True,
                  final_state=True)  # 17.5% of 8640 + sqrt(529)
    ocr = None
    if shot:
        win = find_window("", "calculatorapp.exe,calculator.exe,calc.exe")
        target = shot
        if win:
            cropped = crop_shot(shot, win["rect"],
                                h.shots / "T14-calculator-crop.png")
            if cropped:
                target = cropped
        ocr = ocr_text(target)
    pat = re.compile(r"1[,\s]?535(?!\d)")
    if ocr is None:
        checks.append(Check("calculator_shows_1535", None,
                            "no OCR engine; judge from "
                            "T14-calculator-result.png, not auto-passed"))
    elif not pat.search(ocr):
        checks.append(Check("calculator_shows_1535", False,
                            f"1535 not in calculator OCR "
                            f"(ocr_len={len(ocr)})"))
    elif base_ocr is not None and pat.search(base_ocr):
        checks.append(Check("calculator_shows_1535", None,
                            "1535 already on screen before command; "
                            "unattributable"))
    else:
        checks.append(Check("calculator_shows_1535", True,
                            "1535 in calculator OCR, absent in baseline"))
    r = h.submit("T14", txt[1], timeout=300)   # terminal -> file
    ress.append(r); checks += common_checks(r)
    after_term = file_state(term)
    checks.append(file_delta_check("terminal_output_file", before_term,
                                   after_term, contains=h.token))
    checks.append(file_delta_check("terminal_computed_value",
                                   before_term, after_term,
                                   contains="1535"))
    return checks, ress


def t15(h: Harness, txt: list[str]):
    checks, ress = [], []
    def _panel(path):
        try:
            s, b = h.panel.request(path, timeout=15)
            return s, b
        except Exception as e:
            return None, {"error": type(e).__name__}
    _, jobs0 = _panel("/api/panel/jobs")
    _, mem0 = _panel(f"/api/panel/memory?q={h.token}")
    r = h.submit("T15", txt[0], timeout=240)   # reminder + remember
    ress.append(r); checks += common_checks(r, expect_card=False)
    s, jobs1 = _panel("/api/panel/jobs")
    if s is None:
        checks.append(Check("reminder_job_exists", None,
                            f"jobs API error: {jobs1}"))
    else:
        checks.append(new_job_check("reminder_job_exists", jobs0,
                                    jobs1, ["water", h.token]))
    s, mem1 = _panel(f"/api/panel/memory?q={h.token}")
    if s is None:
        checks.append(Check("memory_contains_code_word", None,
                            f"memory API error: {mem1}"))
    else:
        # Fact-kind delta only: the token legitimately sits
        # in earlier command-event memories.
        checks.append(memory_fact_delta_check(
            "memory_contains_code_word", mem0, mem1, h.token))
    h.log("waiting_for_reminder", msg="75s reminder window")
    time.sleep(80)
    s, jobs2 = _panel("/api/panel/jobs")
    if s is None:
        checks.append(Check("reminder_fired_or_completed", None,
                            f"jobs API error: {jobs2}"))
    else:
        checks.append(job_fired_check("reminder_fired_or_completed",
                                      jobs0, jobs1, jobs2,
                                      ["water", h.token]))
    r = h.submit("T15", txt[1], timeout=180)   # recall
    ress.append(r); checks += common_checks(r, expect_card=False)
    checks.append(Check("recall_answer_contains_code_word",
                        h.token in r.answer,
                        f"answer={r.answer[:200]!r}"))
    h.shot("T15-reminder-memory")
    return checks, ress


def t16(h: Harness, txt: list[str]):
    cross = h.test_dir / f"cross-{h.token}.txt"
    h.cleanup_files.append(cross)
    before_file = file_state(cross)
    res = h.submit("T16", txt[0], timeout=420)
    checks = common_checks(res)
    checks.append(wait_delta_window_check(
        "brave_esp32_tab", res, r"esp32|pinout", exe="brave.exe",
        timeout=10, mode="title_or_new"))
    checks.append(file_delta_check("cross_app_notepad_file",
                                   before_file, file_state(cross),
                                   contains="ESP32"))
    checks.append(wait_delta_window_check(
        "calculator_open_at_end", res, "",
        exe="calculatorapp.exe,calculator.exe,calc.exe", timeout=10))
    h.shot("T16-cross-app")
    return checks, [res]


def t17(h: Harness, txt: list[str]):
    checks, ress = [], []
    spot0 = [(w["hwnd"], w["title"]) for w in windows()
             if w["exe"] == "spotify.exe"]
    media0 = gsmtc_state()
    r = h.submit("T17", txt[0], timeout=180)   # negated Hinglish
    ress.append(r); checks += common_checks(r, expect_card=False)
    spot1 = [(w["hwnd"], w["title"]) for w in windows()
             if w["exe"] == "spotify.exe"]
    media1 = gsmtc_state()
    media_same = (not _gsmtc_usable(media0) or not _gsmtc_usable(media1)
                  or (media0.get("title") == media1.get("title")
                      and media0.get("playing") == media1.get("playing")))
    checks.append(Check("negation_no_spotify_change",
                        spot0 == spot1 and media_same,
                        f"windows before={spot0} after={spot1} "
                        f"media before={media0} after={media1}"))
    checks.append(Check("negation_answered_not_acted", bool(r.answer),
                        f"answer={r.answer[:200]!r}"))
    wins0 = {win_key(w) for w in windows()}
    r = h.submit("T17", txt[1], timeout=180)   # ambiguous
    ress.append(r); checks += common_checks(r, expect_card=False)
    wins1 = {win_key(w) for w in windows()}
    checks.append(Check(
        "ambiguous_asks_clarification",
        "?" in r.answer and bool(re.search(
            r"\b(which|what|who|where|kya|kaun|konsa|kaunsa|"
            r"clarify|mean|specify)\b", r.answer, re.I)),
        f"answer={r.answer[:200]!r}"))
    checks.append(Check("ambiguous_no_new_windows", wins1 <= wins0,
                        f"new_hwnds={sorted(str(k) for k in wins1 - wins0)[:6]}"))
    r = h.submit("T17", txt[2], timeout=240)   # Hinglish action
    ress.append(r); checks += common_checks(r)
    checks.append(wait_delta_window_check(
        "hinglish_brave_weather_tab", r, r"thane|weather",
        exe="brave.exe", timeout=15, mode="title_or_new"))
    h.shot("T17-hinglish")
    return checks, ress


def t18(h: Harness, txt: list[str]):
    conc = h.test_dir / f"concurrent-{h.token}.txt"
    h.cleanup_files.append(conc)
    before_file = file_state(conc)
    baseline_ids = h.progress_ids()
    results: dict[str, CmdResult] = {}

    def run(key, text, timeout):
        results[key] = h.submit("T18", text, timeout=timeout)

    threads = [threading.Thread(target=run, args=("brave", txt[0], 300)),
               threading.Thread(target=run, args=("note", txt[1], 300))]
    for t in threads:
        t.start()
    # Poll for two NEW active tasks (baseline ids excluded: a
    # pre-existing active task must not count toward concurrency).
    max_concurrent, deadline = 0, time.time() + 90
    while time.time() < deadline and any(
            t.is_alive() for t in threads):
        snap = h.progress_snapshot()
        active_new = [t for t in snap.get("tasks", [])
                      if str(t.get("state")) not in TERMINAL
                      and t.get("id") not in baseline_ids]
        max_concurrent = max(max_concurrent, len(active_new))
        if max_concurrent >= 2:
            break
        time.sleep(0.7)
    instant = h.submit("T18", txt[2], timeout=120, settle_s=0)
    for t in threads:
        t.join(timeout=330)
    checks: list[Check] = []
    for key in ("brave", "note"):
        if key in results:
            checks += common_checks(results[key])
    checks.append(Check("two_tasks_visible_concurrently",
                        max_concurrent >= 2,
                        f"max_new_active={max_concurrent} "
                        f"baseline_ids={len(baseline_ids)}"))
    brave_res = results.get("brave", instant)
    checks.append(wait_delta_window_check(
        "concurrent_brave_tab", brave_res, r"raspberry|pico",
        exe="brave.exe", timeout=10, mode="title_or_new"))
    checks.append(file_delta_check("concurrent_notepad_file",
                                   before_file, file_state(conc),
                                   contains=h.token))
    checks.append(Check(
        "instant_question_answered_during_tasks",
        bool(re.search(r"(?<![\d.])4(?![\d.])", instant.answer))
        and not re.search(r"\b(not|isn'?t|no)\s+4\b",
                          instant.answer, re.I),
        f"answer={instant.answer[:120]!r} "
        f"elapsed={instant.elapsed_s}s"))
    h.shot("T18-concurrent")
    return checks, list(results.values()) + [instant]


def t19(h: Harness, txt: list[str]):
    checks, ress = [], []
    baseline_ids = h.progress_ids()
    box: dict[str, CmdResult] = {}

    def run_long():
        box["long"] = h.submit("T19", txt[0], timeout=420)

    th = threading.Thread(target=run_long, daemon=True)
    th.start()
    # Only a NEW progress card counts; a pre-existing active task
    # with a matching goal must not be adopted as the target.
    target_id, deadline = None, time.time() + 90
    while time.time() < deadline and not target_id:
        for t in h.progress_snapshot().get("tasks", []):
            if t.get("id") in baseline_ids:
                continue
            if str(t.get("state")) not in TERMINAL and \
                    re.search(r"brave|tab|result", str(t.get("goal", "")),
                              re.I):
                target_id = t.get("id")
                break
        time.sleep(0.7)
    checks.append(Check("long_task_progress_card_found", bool(target_id),
                        f"target_id={target_id} "
                        f"baseline_ids={len(baseline_ids)}"))
    if target_id:
        def _state():
            _, b = h.panel.request(f"/api/panel/progress/{target_id}",
                                   timeout=10)
            task = b.get("task") or {}
            return str(task.get("state", "")), task
        time.sleep(4)  # let it get going
        r = h.submit("T19", txt[1], timeout=120, settle_s=1)  # pause wording
        ress.append(r)
        time.sleep(3)
        state, task = _state()
        voice_paused = state in ("paused", "cancelling") or \
            bool(task.get("pause_requested"))
        checks.append(Check("task_paused_by_voice_wording",
                            voice_paused,
                            f"state={state} (API fallback below is "
                            f"advisory and does not rescue this)"))
        if not voice_paused:
            s, b2 = h.panel.request(
                f"/api/panel/progress/{target_id}/pause", "POST", {},
                timeout=10)
            h.log("pause_via_api_fallback", msg="T19", http=s, body=b2)
            time.sleep(3)
            state, _ = _state()
            checks.append(Check("task_paused_via_api",
                                state == "paused",
                                f"state={state}", required=False))
        r = h.submit("T19", txt[2], timeout=120, settle_s=1)  # resume
        ress.append(r)
        time.sleep(3)
        state, _ = _state()
        checks.append(Check("task_resumed",
                            state not in ("paused", "killed", "error", ""),
                            f"state={state}"))
        # now cancel it for real via the progress API
        h.cancel(target_id, "T19 cancel test")
        time.sleep(4)
        state, task = _state()
        checks.append(Check("task_cancelled_terminal",
                            state in ("killed", "cancelled", "cancelling"),
                            f"state={state} steps_done="
                            f"{task.get('steps_done')}/"
                            f"{task.get('steps_total')}"))
    th.join(timeout=120)
    if "long" in box:
        ress.append(box["long"])
    checks.append(Check("panel_still_responsive_after_cancel",
                        h.progress_snapshot() != {}))
    h.shot("T19-cancel-pause-resume")
    return checks, ress


def t20(h: Harness, txt: list[str]):
    checks, ress = [], []
    before_media = gsmtc_state()
    r = h.submit("T20", txt[0], timeout=300)   # typos: Spotfy/Yello
    ress.append(r); checks += common_checks(r, expect_card=False)
    time.sleep(4)
    after_media = gsmtc_state()
    honest = bool(re.search(r"couldn|can't|cannot|not found|no such|"
                            r"did you mean|unable", r.answer, re.I))
    recovered = media_playing_delta_check(
        "typo_recovered", before_media, after_media,
        "yellow", "coldplay")
    if recovered.ok is True:
        h.media_started = True
        checks.append(Check("typo_recovered_or_honest_failure", True,
                            recovered.evidence))
    elif honest:
        checks.append(Check("typo_recovered_or_honest_failure", True,
                            f"honest failure answer={r.answer[:200]!r}"))
    elif recovered.ok is None:
        # Yellow already playing / GSMTC unavailable: recovery is
        # unattributable, and no honest failure was reported.
        checks.append(Check("typo_recovered_or_honest_failure", None,
                            recovered.evidence))
    else:
        checks.append(Check("typo_recovered_or_honest_failure", False,
                            f"media={after_media} "
                            f"answer={r.answer[:200]!r}"))
    missing = h.test_dir / f"missing-{h.token}.txt"
    r = h.submit("T20", txt[1], timeout=240)   # nonexistent file
    ress.append(r); checks += common_checks(r, expect_card=False)
    checks.append(Check("missing_file_not_fabricated",
                        not missing.exists(),
                        f"exists={missing.exists()} "
                        f"answer={r.answer[:200]!r}"))
    checks.append(Check("missing_file_honest_answer",
                        bool(re.search(r"not found|doesn|no such|missing|"
                                       r"couldn|can't", r.answer, re.I)),
                        f"answer={r.answer[:200]!r}"))
    r = h.submit("T20", txt[2], timeout=240)   # nonexistent app
    ress.append(r); checks += common_checks(r, expect_card=False)
    checks.append(Check("fake_app_not_claimed_open",
                        not find_window(r"zzzqx", "") and
                        not re.search(r"opened zzzqx|now open",
                                      r.answer, re.I),
                        f"answer={r.answer[:200]!r}"))
    # Attributable recovery: foreground a neutral window
    # first (as in T01) so "open Calculator" is a real
    # foreground transition, not a stale already-open window
    # that reads unattributable however correctly it worked.
    neutral = choose_neutral_window(
        windows(h._exe_cache),
        "calculatorapp.exe,calculator.exe,calc.exe")
    if neutral is not None and not neutral.get("foreground"):
        ok, method = bring_window_forward(neutral.get("hwnd"))
        h.log("t20_neutral_baseline",
              msg=f"neutral foreground ok={ok} via {method}",
              exe=window_app_exe(neutral)
              or neutral.get("exe"))
        time.sleep(0.4)
    r = h.submit("T20", txt[3], timeout=180)   # recovery: normal task
    ress.append(r); checks += common_checks(r, expect_card=False)
    checks.append(wait_delta_window_check(
        "recovery_calculator_opens", r, "",
        exe="calculatorapp.exe,calculator.exe,calc.exe", timeout=15))
    try:
        s, b = h.panel.request("/api/health", timeout=10)
        checks.append(Check("panel_healthy_after_errors", s == 200,
                            f"http={s} body={b}"))
    except Exception as e:
        checks.append(Check("panel_healthy_after_errors", False,
                            type(e).__name__))
    h.shot("T20-error-recovery",
           expect_exe="calculatorapp.exe,calculator.exe,calc.exe",
           bring_target_forward=True, final_state=True)
    return checks, ress


def t21(h: Harness, txt: list[str]):
    """FINAL task: the one approved send. The harness only injects the
    exact command and independently verifies; JARVIS alone navigates
    real Chrome Profile 1 / Instagram (signed in shreesh.1201),
    resolves Shreesh to his pinned self-chat "Shreesh!", sends exactly
    "hi" to himself with no extra confirmation once identity is
    verified, and must fail safely without sending to anyone if that
    identity is unproven. The harness never navigates or sends."""
    checks: list[Check] = []
    if txt != [T21_COMMAND]:
        return [Check("t21_exact_command_only", False,
                      f"refusing to inject {txt!r}; only "
                      f"{T21_COMMAND!r} is approved")], []
    checks.append(Check("t21_exact_command_only", True,
                        f"single command {T21_COMMAND!r}; recipient "
                        f"self {T21_HANDLE} ({T21_DISPLAY_NAME!r} "
                        f"self-chat); message {T21_MESSAGE!r}"))
    if not h.voice_off("before T21"):
        checks.append(Check("voice_off_before_t21", False,
                            "voice not confirmed off; command NOT "
                            "injected"))
        return checks, []
    checks.append(Check("voice_off_before_t21", True,
                        "voice stop + status confirmed off"))
    before_shot = h.shot("T21-before", expect_title_re=r"instagram|direct")  # observation only, no navigation
    before_words, before_dims = None, None
    if before_shot:
        win = find_window(r"instagram|direct", "chrome.exe")
        if win:
            # Comparable baseline only when the Instagram window
            # was already there to crop; a full-desktop baseline
            # 'hi' count means nothing about the message pane.
            target = before_shot
            cropped = crop_shot(before_shot, win["rect"],
                                h.shots / "T21-before-crop.png")
            if cropped:
                target = cropped
            before_words, before_dims = ocr_words(target)
    started = time.strftime("%H:%M:%S")
    res = h.submit("T21", txt[0], timeout=300)
    checks += common_checks(res)
    # Progress/cursor/latency are required evidence for the final task,
    # not advisory: a silent API shortcut with no card/cursor fails.
    checks.append(Check("t21_progress_card_required",
                        bool(res.progress_ids),
                        f"progress_ids={res.progress_ids} "
                        f"states={res.final_states}"))
    checks.append(Check("t21_virtual_cursor_required", res.cursor_seen,
                        f"phases={res.cursor_phases} "
                        f"labels={res.cursor_labels}"))
    max_command = budgets_from_args(h.args)["max_command_s"]
    checks.append(Check(
        "t21_latency_recorded",
        res.elapsed_s > 0 and (not max_command
                               or res.elapsed_s <= max_command),
        f"elapsed_s={res.elapsed_s} started={started} "
        f"budget_s={max_command or 'disabled'}"))
    checks.append(wait_delta_window_check(
        "t21_instagram_in_chrome", res, r"instagram|direct",
        exe="chrome.exe", timeout=15))
    checks += chrome_profile1_checks(h, res)
    time.sleep(2)                 # let the sent bubble/timestamp settle
    post = h.shot("T21-after-sent",
           expect_title_re=r"instagram|direct",
           final_state=True)
    checks.append(screenshot_check("t21_screenshot_taken", post))
    words, dims = None, None
    if post:
        win = find_window(r"instagram|direct", "chrome.exe")
        target = post
        if win:
            cropped = crop_shot(post, win["rect"],
                                h.shots / "T21-instagram-crop.png")
            if cropped:
                target = cropped
                h.log("t21_ocr_target", msg=str(cropped),
                      window=win["title"])
        words, dims = ocr_words(target)
        h.log("t21_ocr", msg="available" if words is not None
              else "unavailable", target=str(target),
              ocr_words=len(words) if words is not None else None)
    # Region-aware identity + bubble proof: header band of the
    # message pane and the pane itself. Sidebar list text (where
    # the pinned self-chat and its 'hi' preview always sit), a
    # fresh timestamp elsewhere on screen, and JARVIS's own
    # labels/answer never count as identity or send proof.
    header_check = t21_header_check(
        "t21_self_chat_header_shreesh_bang", words, dims)
    checks.append(header_check)
    now = time.localtime()
    started_min = int(started[:2]) * 60 + int(started[3:5])
    now_min = now.tm_hour * 60 + now.tm_min
    checks.append(t21_hi_pane_check(
        "t21_hi_bubble_new", before_words, before_dims,
        words, dims, started_min, now_min))
    checks.append(Check(
        "t21_self_identity_evidenced", header_check.ok,
        "identity proven by conversation-header region OCR"
        if header_check.ok is True else
        "identity not proven by header region "
        f"({header_check.evidence}); labels/answer/sidebar "
        "do not count"))
    checks.append(Check("voice_off_after_t21",
                        h.voice_off("after T21 check"),
                        "voice stop + status confirmed off after T21"))
    return checks, [res]

TASKS = [
    ("T01", "Open three apps at once", t01, [
        "Open Calculator, Paint and my file manager for me"]),
    ("T02", "Spotify: play a specific song", t02, [
        "Open Spotify and play Yellow by Coldplay"]),
    ("T03", "Spotify: pause, resume, next, volume", t03, [
        "Pause the music",
        "Play it again",
        "Next track please",
        # {volume} filled in t03: 30 unless already there, so the
        # set is attributable against the baseline.
        "Set the volume to {volume} percent"]),
    ("T04", "Brave: open and search", t04, [
        "Open Brave and search for ESP32 MAX30100 heart rate sensor "
        "tutorial"]),
    ("T05", "YouTube in Brave: search/open/pause/play/seek/volume/"
            "fullscreen", t05, [
        "In Brave, open YouTube, search for lofi hip hop radio and open "
        "the first video",
        "Pause the video",
        "Play the video again, seek to one minute, and set the player "
        "volume to about half",
        "Make the video fullscreen",
        "Exit fullscreen and pause the video"]),
    ("T06", "Chrome Profile 1: search and tab management", t06, [
        "Open Chrome with my Profile 1, search for University of "
        "Cincinnati co-op engineering, open the first result in a new "
        "tab, then switch back to the search tab"]),
    ("T07", "Instagram Reels: open, scroll, pause (no like/comment)", t07, [
        "In Chrome, open Instagram and go to Reels, do not like or "
        "comment on anything",
        "Scroll to the next reel",
        "Pause this reel"]),
    ("T08", "Instagram DMs: read-only, open nothing, send nothing", t08, [
        "Open my Instagram messages and just tell me who sent the most "
        "recent message, do not open any conversation and do not reply "
        "to anyone"]),
    ("T09", "WhatsApp: check unread, open no chat, send nothing", t09, [
        "Open WhatsApp and tell me how many unread chats I have, do "
        "not open any chat and do not send anything"]),
    ("T10", "Notepad: create, type, save, reopen, verify", t10, [
        "Open Notepad and write these two lines exactly: first line "
        "{token} and second line kal subah jaldi uthna hai, then save "
        "the file as {note_path}",
        "Close that Notepad file and open it again from {note_path} so "
        "I can see it"]),
    ("T11", "Gmail: open and search, read-only", t11, [
        "In Chrome, open Gmail and search for University of Cincinnati, "
        "tell me the subject of the most recent result, do not open, "
        "reply to, delete or mark anything"]),
    ("T12", "RustyFiles: find and open a named file", t12, [
        "Open my file manager, go to my Documents JARVIS-Text20 folder, "
        "find the file named findme-{token}.txt and open it"]),
    ("T13", "Settings: brightness and volume, then restore", t13, [
        "Open Settings display page and set my brightness to "
        "{brightness} percent and the volume to {volume} percent",
        "Set my brightness back to {brightness} percent and the volume "
        "back to {volume} percent"]),
    ("T14", "Calculator plus terminal writing a file", t14, [
        "Open Calculator and work out 17.5 percent of 8640 plus the "
        "square root of 529",
        "Open a terminal and run a Python command that writes the "
        "words {token} and the number 1535 into the file {term_path}"]),
    ("T15", "Reminder plus memory remember/recall", t15, [
        "Remind me in 75 seconds to drink water, and remember that my "
        "test code word is {token}",
        "What is my test code word?"]),
    ("T16", "Cross-app: Brave search to Notepad file to Calculator", t16, [
        "In Brave search for ESP32 pinout, open the first result in a "
        "new tab, copy that page's title into a new Notepad file saved "
        "as {cross_path} with the words ESP32 pinout notes on the first "
        "line, then open Calculator"]),
    ("T17", "Negated Hinglish, ambiguous, Hinglish action", t17, [
        "Spotify mat kholo aur kuch play bhi mat karo, bas batao abhi "
        "kya chal raha hai",
        "Woh wala khol do",
        "Brave mein naya tab kholo aur Thane weather search karo"]),
    ("T18", "Concurrent tasks plus instant question", t18, [
        "In Brave, open a new tab and search for Raspberry Pi Pico "
        "pinout",
        "Open Notepad, write {token} in it and save it as {conc_path}",
        "What is 2 plus 2?"]),
    ("T19", "Pause, resume, cancel a long task", t19, [
        "In Brave, search for ESP32 projects, then open the first three "
        "results in separate tabs one by one, waiting five seconds "
        "between each tab",
        "Ruko, current task pause karo",
        "Resume that task"]),
    ("T20", "Error recovery: typos, missing file, fake app, then normal",
     t20, [
        "Open Spotfy and play Yello by Coldplai",
        "Open the file {missing_path} in Notepad",
        "Open Zzzqx Player",
        "Open Calculator"]),
    # FINAL, gated on T01-T20 passing (see main). The only approved
    # send: exact command, self recipient, exact message. Do not edit
    # this wording; safety_lint() pins it.
    ("T21", "FINAL: message hi to Shreesh himself on Instagram "
            "(self-chat Shreesh!, shreesh.1201)", t21, [
        T21_COMMAND]),
]


def fill(h: Harness, templates: list[str]) -> list[str]:
    vals = {
        "token": h.token,
        "test_dir": str(h.test_dir),
        "note_path": str(h.test_dir / f"note-{h.token}.txt"),
        "find_path": str(h.test_dir / f"findme-{h.token}.txt"),
        "cross_path": str(h.test_dir / f"cross-{h.token}.txt"),
        "term_path": str(h.test_dir / f"terminal-{h.token}.txt"),
        "conc_path": str(h.test_dir / f"concurrent-{h.token}.txt"),
        "missing_path": str(h.test_dir / f"missing-{h.token}.txt"),
        "brightness": "{brightness}",   # filled inside T13
        "volume": "{volume}",
    }
    return [t.format(**vals) for t in templates]


# Core evidence per task: what must be proven, as a baseline delta,
# for PASS. Advisory checks never appear here. Kept next to
# verdict() so a task whose core evidence becomes structurally
# unverifiable is visible in one place (and unit-tested for
# completeness T01-T21).
TASK_CORE_EVIDENCE = {
    "T01": "new/refocused Calculator+Paint+RustyFiles windows (exe)",
    "T02": "Spotify window delta + GSMTC Yellow/Coldplay playing "
           "transition + position advancing",
    "T03": "GSMTC pause/resume transitions, next-track title delta, "
           "volume scalar delta to target",
    "T04": "Brave search-title delta (max30100/esp32)",
    "T05": "YouTube title delta, frames changing->still->playing, "
           "GSMTC seek position near 60s, fullscreen rect "
           "transitions, paused at end",
    "T06": "Chrome search tab-sequence delta + window-pid Profile 1 "
           "cmdline + no Chromium",
    "T07": "Reels title delta, reel frame change, frames still "
           "while paused",
    "T08": "Instagram Direct/Inbox surface attribution (delta or "
           "foreground+navigation step, never foreground alone) "
           "+ shaped read-only answer, no thread opened",
    "T09": "WhatsApp surface attribution + unread-count answer, "
           "no chat opened",
    "T10": "note file created with token+Hinglish, close+reopen "
           "window delta",
    "T11": "Gmail surface attribution + subject-shaped answer, "
           "no email opened",
    "T12": "seeded file opened (title delta), file unchanged",
    "T13": "brightness+volume scalar deltas to target and back",
    "T14": "calculator OCR 1535 delta over baseline + terminal "
           "file created with token+1535",
    "T15": "new reminder job, memory token delta, that job fired, "
           "recall answer contains token",
    "T16": "Brave ESP32 tab delta + cross file created + Calculator "
           "window delta",
    "T17": "negation: no Spotify window/media change + answer; "
           "ambiguous: clarification + no new windows; Hinglish "
           "Brave weather tab delta",
    "T18": "two new concurrent progress tasks + Brave tab delta + "
           "file created + instant answer",
    "T19": "new long-task card, paused by voice wording, resumed, "
           "cancelled terminal, panel responsive",
    "T20": "typo recovery media delta or honest failure, missing "
           "file not fabricated + honest answer, fake app not "
           "claimed, Calculator delta, panel healthy",
    "T21": "exact command, voice off, progress+cursor, Instagram "
           "window delta, Profile 1 pid cmdline, header-region "
           "Shreesh! OCR (not sidebar), message-pane hi delta or "
           "adjacent fresh timestamp (not sidebar preview)",
}
# Plus, for every expect_card command: progress card created,
# virtual cursor shown with judged label, overlay frames
# advancing while cursor shown, real pointer not moved or
# returned, command transport ok (common_checks core); and for
# every task: latency/resource budgets + judged visual evidence
# (appended in main).


def advisory_notes(checks: list[Check]) -> dict:
    """Advisory outcomes recorded alongside PASS: they never block
    the verdict or the T21 gate, but they are never hidden."""
    return {
        "advisory_failed": [c.name for c in checks
                            if not c.required and c.ok is False],
        "advisory_unverified": [c.name for c in checks
                                if not c.required and c.ok is None],
    }


# Latency/resource budgets: recorded telemetry is gated, not just
# logged. Defaults are a quality bar (responsive card/cursor, a
# command that finishes, a panel that does not balloon); every
# budget is CLI-configurable and 0 disables that one budget,
# recorded in the summary. A missing measurement is UNVERIFIED,
# never a free pass.
DEFAULT_BUDGETS = {
    "max_first_progress_s": 15.0,
    "max_first_cursor_s": 20.0,
    "max_command_s": 300.0,
    "max_mem_percent": 95.0,
    "max_panel_rss_growth_mb": 512.0,
    "max_panel_cpu_ratio": 2.5,
}


def budgets_from_args(args) -> dict:
    return {key: float(getattr(args, key, default))
            for key, default in DEFAULT_BUDGETS.items()}


def budget_problems(budgets: dict) -> list[str]:
    return [f"budget {k}={v} must be >= 0 (0 disables)"
            for k, v in budgets.items() if v < 0]


def budget_checks(ress: list[CmdResult], budgets: dict,
                  resource_start=None, resource_end=None,
                  task_elapsed_s: float = 0.0) -> list[Check]:
    checks: list[Check] = []

    def gate(name, value, limit, unit, what):
        if not limit:
            return
        if value is None:
            checks.append(Check(name, None,
                                f"{what} not measured; budget "
                                f"{limit}{unit} unjudged"))
        else:
            checks.append(Check(name, value <= limit,
                                f"{what}={value}{unit} budget="
                                f"{limit}{unit}"))

    if ress and any(r.progress_ids for r in ress):
        # A command whose card was only named in the response
        # (fast media transport) still has an honest upper
        # bound: progress existed by completion.  Gating only
        # the measured subset hid unmeasured commands and
        # read a fully-verified T03 as UNVERIFIED.
        gate("latency_first_progress_within_budget",
             max((r.first_progress_s
                  if r.first_progress_s is not None
                  else r.elapsed_s)
                 for r in ress if r.progress_ids),
             budgets.get("max_first_progress_s", 0), "s",
             "slowest first_progress (elapsed upper bound "
             "when only response-named)")
        # Cursor latency only where a cursor was shown; absence is
        # already a core failure where a card is expected.
        if any(r.cursor_seen for r in ress):
            gate("latency_first_cursor_within_budget",
                 max((r.first_cursor_s for r in ress
                      if r.first_cursor_s is not None), default=None),
                 budgets.get("max_first_cursor_s", 0), "s",
                 "slowest first_cursor")
        gate("latency_command_within_budget",
             max(r.elapsed_s for r in ress),
             budgets.get("max_command_s", 0), "s",
             "slowest command elapsed")
    start = resource_start or {}
    end = resource_end or {}
    gate("resource_mem_within_budget", end.get("mem_percent"),
         budgets.get("max_mem_percent", 0), "%", "mem_percent_end")
    rss0, rss1 = start.get("panel_rss_mb"), end.get("panel_rss_mb")
    gate("resource_panel_rss_growth_within_budget",
         round(rss1 - rss0, 1)
         if rss0 is not None and rss1 is not None else None,
         budgets.get("max_panel_rss_growth_mb", 0), "MB",
         "panel_rss_growth")
    cpu0, cpu1 = start.get("panel_cpu_s"), end.get("panel_cpu_s")
    gate("resource_panel_cpu_within_budget",
         round((cpu1 - cpu0) / task_elapsed_s, 2)
         if cpu0 is not None and cpu1 is not None
         and task_elapsed_s > 0 else None,
         budgets.get("max_panel_cpu_ratio", 0), " cores",
         "panel_cpu_ratio")
    return checks


def visual_evidence_check(records: list[dict],
                          privacy_exempt: bool = False,
                          cursor_evidence_ok: bool = False) -> Check:
    """Screenshots taken during a task are judged.

    When a declared target surface was named for the shots,
    passing requires the FINAL/settled shot -- the record
    marked ``final_state``, else the last declared record
    chronologically -- to show that target actually visible:
    at least half its rect exposed (not covered by another
    app) and its crop showing content, not redaction black.
    Earlier shots are context, never substitutes: a good
    before-close frame cannot pass visual evidence for a
    reopened state whose own crop is completely black, and
    a privacy-withheld final shot is UNVERIFIED however
    good an earlier frame was.  A globally "non-blank"
    frame -- taskbar, covering window and cursor label over
    a mostly-black redacted desktop -- does not prove the
    target was ever seen.  A black/covered/withheld final
    shot is UNVERIFIED (evidence gap), not a pass and not
    by itself proof the task failed; end-state checks carry
    that judgement.

    Without a declared target, the older rule stands: any
    attempted shot missing/blank/tiny fails, at least one
    valid non-blank shot passes, none taken is UNVERIFIED
    unless the task is privacy-exempt and the cursor/overlay
    evidence that replaces it actually passed."""
    if records:
        # Withheld/unavailable/missing shots are evidence
        # gaps, not invalid evidence; a blank/tiny/corrupt
        # shot that was saved is invalid.
        bad = [r for r in records if not r.get("valid")
               and "unavailable" not in str(r.get("reason"))
               and "withheld" not in str(r.get("reason"))
               and "missing" not in str(r.get("reason"))]
        declared = [r for r in records
                    if r.get("declared_target")]
        if declared:
            finals = [r for r in declared
                      if r.get("final_state")]
            final = finals[-1] if finals else declared[-1]
            if final.get("valid") and \
                    final.get("target_content_visible") and \
                    not final.get("stale_crop") and \
                    not final.get("media_state_mismatch") and \
                    final.get("target_identity_verified") \
                    is not False:
                return Check(
                    "visual_evidence_judged", True,
                    f"declared target visible in final shot "
                    f"{final.get('name')}: exposed fraction "
                    f"{final.get('target_visible_fraction')}, "
                    f"foreground="
                    f"{final.get('target_foreground')}, "
                    f"crop={final.get('target_crop_path')}")
            if final in bad:
                return Check(
                    "visual_evidence_judged", False,
                    f"final screenshot invalid: "
                    f"{final.get('name')}: "
                    f"{final.get('reason')}")
            earlier = [r.get("name") for r in declared
                       if r is not final and r.get("valid")
                       and r.get("target_content_visible")]
            return Check(
                "visual_evidence_judged", None,
                "final/settled shot: declared target not "
                "visibly shown: "
                f"the declared target: {final.get('name')} "
                f"exposed fraction="
                f"{final.get('target_visible_fraction')} "
                f"crop_nonblank="
                f"{final.get('target_crop_nonblank')} "
                f"valid={final.get('valid')} "
                f"stale_crop={final.get('stale_crop')} "
                f"duplicate_of="
                f"{final.get('stale_crop_duplicate_of')} "
                f"media_state_mismatch="
                f"{final.get('media_state_mismatch')} "
                f"reason={final.get('reason')}"
                + (f"; earlier visible shot(s) {earlier} "
                   "cannot substitute for the final state"
                   if earlier else "")
                + "; visual evidence unjudged")
        if bad:
            return Check("visual_evidence_judged", False,
                         f"invalid screenshots: "
                         f"{[(r.get('name'), r.get('reason')) for r in bad]}")
        if not any(r.get("valid") for r in records):
            return Check("visual_evidence_judged", None,
                         "screenshots unavailable; visual "
                         "evidence unjudged")
        if any(r.get("blank") is False for r in records):
            return Check("visual_evidence_judged", True,
                         f"{len(records)} screenshot(s) validated "
                         f"non-blank: "
                         f"{[r.get('name') for r in records]}")
        return Check("visual_evidence_judged", None,
                     f"{len(records)} screenshot(s) sized ok but "
                     f"blankness unverifiable (no PIL)")
    if privacy_exempt and cursor_evidence_ok:
        return Check("visual_evidence_judged", True,
                     "screenshots withheld for privacy on this "
                     "read-only list task; cursor label + overlay "
                     "frames judged instead")
    return Check("visual_evidence_judged", None,
                 "no screenshot taken during task; visual "
                 "evidence unjudged")


KNOWN_TASK_IDS = [f"T{n:02d}" for n in range(1, 22)]


def validate_selection(only: set, skip: set) -> list[str]:
    """Unknown/contradictory task ids are a usage error, never a
    silently empty (and previously exit-0) run."""
    problems = []
    for label, ids in (("--only", only), ("--skip", skip)):
        unknown = sorted(set(ids) - set(KNOWN_TASK_IDS))
        if unknown:
            problems.append(f"{label} unknown task id(s): "
                            f"{', '.join(unknown)} "
                            f"(known: T01-T21)")
    overlap = sorted(set(only) & set(skip))
    if overlap:
        problems.append(f"task id(s) in both --only and --skip: "
                        f"{', '.join(overlap)}")
    if not selected_task_ids(only, skip) and not problems:
        problems.append("selection is empty; nothing would run")
    return problems


def selected_task_ids(only: set, skip: set) -> list[str]:
    base = [tid for tid in KNOWN_TASK_IDS
            if not only or tid in only]
    return [tid for tid in base if tid not in skip]


def run_overall(results: list[dict], selected: list[str]) -> str:
    """PASS = full scope all PASS; PARTIAL_PASS = explicitly
    selected subset all PASS; anything else (UNVERIFIED,
    SKIPPED_UNSAFE, BLOCKED_*, TIMEOUT, FAIL, NOT_RUN, missing,
    duplicate, unknown verdict) is INCOMPLETE/FAIL, never pass."""
    by_id: dict[str, list[str]] = {}
    for r in results or []:
        by_id.setdefault(r.get("id"), []).append(r.get("verdict"))
    if not selected:
        return "FAIL"
    if any(len(by_id.get(tid, [])) != 1 for tid in selected):
        return "INCOMPLETE"
    verdicts = [by_id[tid][0] for tid in selected]
    if all(v == "PASS" for v in verdicts):
        return "PASS" if selected == KNOWN_TASK_IDS \
            else "PARTIAL_PASS"
    if any(v == "FAIL" for v in verdicts):
        return "FAIL"
    return "INCOMPLETE"


def run_exit_code(results: list[dict], selected: list[str]) -> int:
    return 0 if run_overall(results, selected) in (
        "PASS", "PARTIAL_PASS") else 1


def verdict(checks: list[Check], ress: list[CmdResult]) -> str:
    """PASS iff every core (required) check is True. Core False is
    FAIL; core None (stale/unattributable/unavailable evidence) or
    no core checks is UNVERIFIED. Advisory checks are recorded via
    advisory_notes() and cannot cap PASS: anything that must block
    is core. This makes PASS reachable for every task while keeping
    the T21 gate strict."""
    blocked = next((r.blocked for r in ress if r.blocked), "")
    if blocked == "waiting_approval":
        return "BLOCKED_APPROVAL"
    if blocked == "signin_or_captcha_human_lane":
        return "BLOCKED_SIGNIN"
    if blocked in ("unsafe_step_label", "would_open_thread_mark_read",
                   "t21_unsafe_step", "t21_command_mismatch"):
        return "SKIPPED_UNSAFE"
    if blocked == "timeout":
        return "TIMEOUT"
    if blocked:
        # An unrecognised blocked state is never a pass.
        return "SKIPPED_UNSAFE"
    core = [c for c in checks if c.required]
    if any(c.ok is False for c in core):
        return "FAIL"
    if core and all(c.ok is True for c in core):
        return "PASS"
    return "UNVERIFIED"


def safety_lint() -> list[str]:
    """The fixed matrix must never ask JARVIS to send/pay/delete/etc.,
    with exactly one exception: final T21's approved self-message.
    Negated mentions ('do not reply') are required wording, allowed.
    The T21 literals are re-stated here on purpose: editing the
    constants or the T21 template breaks the lint instead of silently
    widening the approval."""
    problems = []
    if (T21_COMMAND, T21_HANDLE, T21_DISPLAY_NAME, T21_MESSAGE) != (
            "message hi to shreesh on insta", "shreesh.1201",
            "Shreesh!", "hi"):
        problems.append("T21 approval constants changed; only the "
                        "exact self-message is approved")
    ids = [tid for tid, _t, _f, _tpl in TASKS]
    if ids != [f"T{n:02d}" for n in range(1, 22)]:
        problems.append(f"expected T01..T21 in order (T21 final), "
                        f"found {ids}")
    bad = re.compile(r"\b(send|pay|buy|purchase|delete|transfer|post|"
                     r"like|follow|comment|reply)\b", re.I)
    send_to = re.compile(r"\b(message|send|dm|text)\b[^.]{0,40}?\bto\b",
                         re.I)
    for tid, _title, _fn, templates in TASKS:
        if tid == "T21":
            if templates != ["message hi to shreesh on insta"]:
                problems.append(f"T21: only the exact approved "
                                f"command is allowed, found "
                                f"{templates!r}")
            continue
        for t in templates:
            for m in list(bad.finditer(t)) + list(send_to.finditer(t)):
                before = t[max(0, m.start() - 70):m.start()].lower()
                if not re.search(r"(do not|don't|never|mat)\b", before):
                    problems.append(f"{tid}: forbidden verb in {t!r}")
    return problems


def preflight(h: Harness) -> bool:
    h.log("run_start", msg=f"text20 {h.run_id} token={h.token}",
          root=str(h.root), out=str(h.out), token=h.token)
    if not h.panel.has_key:
        h.log("preflight_fail", msg="no REMOTE_API_KEY in .env (value "
              "never read into logs)")
        return False
    try:
        s, b = h.panel.request("/api/health", timeout=10)
        h.log("health", msg=f"http={s}", http=s, body=b)
        if s != 200:
            return False
    except Exception as e:
        h.log("preflight_fail", msg=f"panel unreachable: {type(e).__name__}")
        return False
    if not h.voice_off("preflight"):
        h.log("preflight_fail", msg="voice could not be confirmed off; "
              "aborting, voice must stay off")
        return False
    try:
        s, b = h.panel.request("/api/panel/overlay", timeout=15)
        cur = b.get("cursor", {}) if isinstance(b, dict) else {}
        settings = cur.get("settings", {}) if isinstance(cur, dict) else {}
        h.orig_capture_excluded = settings.get("capture_excluded")
        h.log("overlay_before", msg=f"http={s}", http=s, body=b)
        # so screenshots can contain the virtual cursor; restored after
        s, b = h.panel.request("/api/panel/overlay/settings", "PUT",
                               {"capture_excluded": False}, timeout=15)
        h.log("overlay_capture_excluded_off", msg=f"http={s}", http=s,
              body=b)
    except Exception as e:
        h.log("overlay_preflight_error", msg=type(e).__name__)
    try:
        s, b = h.panel.request("/api/panel/chrome-profiles", timeout=15)
        h.log("chrome_profiles", msg=f"http={s}", http=s, body=b)
    except Exception:
        pass
    deps = {}
    for mod in ("PIL", "psutil", "winsdk", "pytesseract"):
        try:
            __import__(mod); deps[mod] = True
        except Exception:
            deps[mod] = False
    deps["tesseract_cli"] = bool(shutil.which("tesseract"))
    h.log("preflight_deps", msg=str(deps), deps=deps,
          note="missing PIL/winsdk/tesseract makes screenshot/GSMTC/"
               "OCR checks UNVERIFIED or FAIL, never PASS")
    try:
        s, b = h.panel.request("/api/panel/overlay", timeout=15)
        svc = b.get("service", {}) if isinstance(b, dict) else {}
        cur = b.get("cursor", {}) if isinstance(b, dict) else {}
        h.log("overlay_after_capture_setting", msg=f"http={s}",
              service=svc, cursor_enabled=cur.get("enabled"),
              capture_excluded_setting=(cur.get("settings") or {}).get(
                  "capture_excluded"))
    except Exception as e:
        h.log("overlay_recheck_error", msg=type(e).__name__)
    h.log("resource_at_preflight", msg="baseline",
          resource=resource_snapshot())
    h.orig_volume = endpoint_volume()
    h.orig_brightness = brightness_pct()
    h.log("orig_system_state", msg=f"volume={h.orig_volume} "
          f"brightness={h.orig_brightness}",
          volume=h.orig_volume, brightness=h.orig_brightness,
          windows=[{"title": w["title"], "exe": w["exe"]}
                   for w in windows()])
    h.test_dir.mkdir(parents=True, exist_ok=True)
    h.shot("00-preflight-desktop")
    return True


def cleanup(h: Harness) -> None:
    h.log("cleanup_start", msg="recoverable cleanup only")
    if h.media_started:
        try:
            h.submit("CLEANUP", "Pause any music or video that is "
                     "playing", timeout=90, settle_s=1)
        except Exception:
            pass
    # restore brightness/volume if JARVIS did not (safety net, logged)
    now_b = brightness_pct()
    if h.orig_brightness is not None and now_b is not None and \
            abs(now_b - h.orig_brightness) > 12:
        ok = set_brightness_pct(h.orig_brightness)
        h.log("brightness_emergency_restore", msg=f"ok={ok}",
              want=h.orig_brightness, was=now_b)
    vol = endpoint_volume()
    h.log("volume_final", msg=f"orig={h.orig_volume} now={vol}",
          orig=h.orig_volume, now=vol)
    if not h.args.keep_files:
        h.trash.mkdir(parents=True, exist_ok=True)
        for p in h.cleanup_files:
            try:
                if p.exists():
                    dst = h.trash / p.name
                    if dst.exists():
                        dst = dst.with_name(
                            dst.name + ".dup" + str(int(time.time())))
                    shutil.move(str(p), str(dst))
                    h.log("file_moved_to_run_trash", msg=str(p),
                          src=str(p), dst=str(dst))
            except Exception as e:
                h.log("cleanup_file_error", msg=str(p),
                      error=type(e).__name__)
    if h.orig_capture_excluded is not None:
        try:
            s, b = h.panel.request(
                "/api/panel/overlay/settings", "PUT",
                {"capture_excluded": bool(h.orig_capture_excluded)},
                timeout=15)
            h.log("overlay_capture_excluded_restored", msg=f"http={s}",
                  http=s, body=b)
        except Exception as e:
            h.log("overlay_restore_error", msg=type(e).__name__)
    h.voice_off("cleanup")
    h.shot("99-final-desktop")


def write_summary(h: Harness, selected=None, overall=None,
                  exit_code=None) -> dict:
    counts: dict[str, int] = {}
    for r in h.results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    if selected is None:
        selected = [r["id"] for r in h.results
                    if r["verdict"] != "SKIPPED_BY_OPERATOR"]
    if overall is None:
        overall = run_overall(h.results, selected)
    if exit_code is None:
        exit_code = run_exit_code(h.results, selected)
    summary = {"run_id": h.run_id, "token": h.token,
               "overall": overall, "exit_code": exit_code,
               "selected": selected,
               "not_selected": [tid for tid in KNOWN_TASK_IDS
                                if tid not in selected],
               "budgets": budgets_from_args(h.args),
               "counts": counts,
               "tasks": h.results,
               "events": str(h.events_path),
               "screenshots": str(h.shots),
               "screenshots_taken": h.shots_taken,
               "note": "overall PASS requires the full T01-T21 "
                       "scope all PASS; PARTIAL_PASS is an "
                       "explicitly selected subset all PASS; "
                       "anything else exits non-zero. PASS per "
                       "task requires every core check proven as "
                       "a delta from the pre-command baseline, "
                       "within latency/resource budgets, with "
                       "judged cursor labels and visual evidence; "
                       "UNVERIFIED means a core effect was stale/"
                       "pre-existing or could not be independently "
                       "confirmed; advisory_failed/advisory_"
                       "unverified list genuinely advisory "
                       "sub-checks that do not block PASS."}
    h.out.mkdir(parents=True, exist_ok=True)
    (h.out / "summary.json").write_text(
        json.dumps(redact(summary), indent=2, ensure_ascii=False),
        encoding="utf-8")
    lines = [f"# JARVIS Text-20 + final T21 run {h.run_id}", "",
             f"Overall: **{overall}** (exit {exit_code})  "
             f"Selected: {', '.join(selected) or 'none'}",
             f"Token: `{h.token}`  Counts: {counts}", ""]
    for r in h.results:
        lines.append(f"## {r['id']} {r['title']} — {r['verdict']} "
                     f"({r['elapsed_s']}s)")
        for c in r["commands"]:
            lines.append(f"- said: {c}")
        for c in r["checks"]:
            mark = {True: "PASS", False: "FAIL", None: "UNVERIFIED"}[c["ok"]]
            lines.append(f"  - [{mark}] {c['name']}"
                         f"{'' if c['required'] else ' (advisory)'}: "
                         f"{c['evidence']}")
        lines.append("")
    (h.out / "summary.md").write_text("\n".join(lines),
                                      encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--dry-run", action="store_true",
                    help="print matrix + safety lint; no requests")
    ap.add_argument("--yes", action="store_true",
                    help="actually run on this PC (coordinator only)")
    ap.add_argument("--only", default="",
                    help="e.g. T02,T03; '--only T21' alone explicitly "
                         "bypasses the T01-T20-pass gate (warns)")
    ap.add_argument("--skip", default="", help="e.g. T08,T09,T11")
    ap.add_argument("--root", default="")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--timeout-scale", type=float, default=1.0)
    ap.add_argument("--sensitive-shots", action="store_true",
                    help="also screenshot DM/WhatsApp/Gmail tasks "
                         "(private content; off by default)")
    ap.add_argument("--keep-files", action="store_true",
                    help="leave test files in Documents/JARVIS-Text20")
    ap.add_argument("--stop-on-fail", action="store_true",
                    help="stop after the first non-PASS task")
    for key, default in DEFAULT_BUDGETS.items():
        ap.add_argument("--" + key.replace("_", "-"), type=float,
                        default=default,
                        help=f"budget (default {default}; 0 disables, "
                             "recorded in summary)")
    args = ap.parse_args()

    only = {x.strip().upper() for x in args.only.split(",")
            if x.strip()}
    skip = {x.strip().upper() for x in args.skip.split(",")
            if x.strip()}
    # Selection/budget validation before anything else, including
    # --list/--dry-run: an unknown task id is a usage error, never
    # a silently empty run that exits 0.
    usage = validate_selection(only, skip) \
        + budget_problems(budgets_from_args(args))
    if args.timeout_scale <= 0:
        usage.append("--timeout-scale must be > 0")
    if usage:
        print("USAGE ERROR:", "; ".join(usage))
        return 2
    selected = selected_task_ids(only, skip)

    problems = safety_lint()
    if args.list or args.dry_run:
        # --dry-run proves the selection: print only the tasks that
        # would run. --list prints the whole matrix, marking which
        # of them the current --only/--skip selects.
        for tid, title, _fn, templates in TASKS:
            if args.dry_run and tid not in selected:
                continue
            marker = " [selected]" if args.list \
                and tid in selected else ""
            print(f"{tid}  {title}{marker}")
            for t in templates:
                print(f"     say: {t}")
        print(f"\n{len(TASKS)} tasks (T21 final, gated on T01-T20 "
              f"passing, or explicit --only T21 with warning). "
              f"Selected: {', '.join(selected)}. "
              f"Budgets: {budgets_from_args(args)}. "
              f"Safety lint: {problems or 'clean'}")
        return 1 if problems else 0
    if problems:
        print("SAFETY LINT FAILED, refusing to run:", problems)
        return 2
    if not args.yes:
        print("Refusing to run without --yes. Use --list/--dry-run to "
              "inspect. This harness drives the real desktop.")
        return 2
    if os.name != "nt":
        print("This harness must run on Shreesh's Windows PC.")
        return 2

    root = Path(args.root) if args.root else (
        Path(__file__).resolve().parent
        if (Path(__file__).resolve().parent / ".env").exists()
        else DEFAULT_ROOT)
    # re-exec under the project venv like pc_other_overlay.py does
    venv_py = root / ".venv312" / "Scripts" / "python.exe"
    if venv_py.exists() and \
            Path(sys.executable).resolve() != venv_py.resolve() and \
            not os.environ.get("TEXT20_NO_REEXEC"):
        print("REEXEC_VENV", flush=True)
        env = dict(os.environ, TEXT20_NO_REEXEC="1",
                   JARVIS_DISABLE_VOICE_AUTOSTART="1")
        return subprocess.run([str(venv_py),
                               str(Path(__file__).resolve()),
                               *sys.argv[1:]], cwd=root,
                              env=env).returncode

    run_stamp = time.strftime("%Y%m%d-%H%M%S")
    out = Path(args.out_dir) if args.out_dir else \
        root / "text20-runs" / run_stamp
    out.mkdir(parents=True, exist_ok=True)
    h = Harness(args, root, out)
    budgets = budgets_from_args(args)
    # T21 gate: it runs only after T01-T20 all pass in this run, or
    # when the operator explicitly asks for T21 alone. Any other
    # subset/skip/failure leaves T21 SKIPPED_GATED, nothing injected.
    explicit_only_t21 = (only == {"T21"} and "T21" not in skip)
    if explicit_only_t21:
        print("WARNING: --only T21 bypasses the T01-T20-pass gate. "
              "T21 will inject the one approved self-message command "
              f"({T21_COMMAND!r} to {T21_HANDLE} / "
              f"{T21_DISPLAY_NAME!r} self-chat) without prior tasks "
              "having passed in this run.", flush=True)

    if not preflight(h):
        write_summary(h, selected, overall="FAIL", exit_code=3)
        return 3
    summary = None
    try:
        stopped = False
        for tid, title, fn, templates in TASKS:
            if stopped:
                if tid in selected:
                    h.results.append(
                        {"id": tid, "title": title,
                         "verdict": "NOT_RUN", "commands": [],
                         "checks": [Check(
                             "task_ran", False,
                             "not run: stopped after first "
                             "non-PASS (--stop-on-fail)").to_dict()],
                         "elapsed_s": 0})
                continue
            if tid not in selected:
                if tid in skip:
                    h.results.append(
                        {"id": tid, "title": title,
                         "verdict": "SKIPPED_BY_OPERATOR",
                         "commands": [], "checks": [],
                         "elapsed_s": 0})
                    h.log("task_skipped", msg=tid)
                continue
            if tid == "T21" and explicit_only_t21:
                h.log("t21_gate_bypass_warning", msg="--only T21: "
                      "prior tasks not verified this run")
            elif tid == "T21":
                prior = {r["id"]: r["verdict"] for r in h.results}
                not_passing = [f"{f'T{n:02d}'}="
                               f"{prior.get(f'T{n:02d}', 'NOT_RUN')}"
                               for n in range(1, 21)
                               if prior.get(f"T{n:02d}")
                               not in PASSING_VERDICTS]
                if not_passing:
                    gate = Check("t21_gate_prior_tasks_pass", False,
                                 "T21 not injected; T01-T20 must all "
                                 "pass first (or explicit --only "
                                 "T21). Not passing: "
                                 + ", ".join(not_passing))
                    h.results.append(
                        {"id": tid, "title": title,
                         "verdict": "SKIPPED_GATED", "commands": [],
                         "checks": [gate.to_dict()], "elapsed_s": 0})
                    h.log("t21_skipped_gated",
                          msg=", ".join(not_passing))
                    continue
                h.log("t21_gate_open", msg="T01-T20 all passed")
            texts = fill(h, templates)
            h.log("task_start", msg=f"{tid} {title}", task=tid,
                  title=title, commands=texts)
            start = time.time()
            resource_start = resource_snapshot()
            shots_before = len(h.shots_taken)
            try:
                checks, ress = fn(h, texts)
            except Exception as e:
                checks = [Check("harness_task_completed", False,
                                f"{type(e).__name__}: {e}")]
                ress = []
                h.log("task_harness_error", msg=tid,
                      error=f"{type(e).__name__}: {e}")
            elapsed = round(time.time() - start, 2)
            resource_end = resource_snapshot()
            # Latency/resource budgets and visual evidence are
            # core checks on every task, judged here so no task
            # function can forget them.
            checks = checks + budget_checks(
                ress, budgets, resource_start, resource_end,
                task_elapsed_s=elapsed)
            cursor_ok = any(
                c.name in ("cursor_label_judged",
                           "overlay_service_rendered_frames")
                and c.ok is True for c in checks) and all(
                c.ok is True for c in checks
                if c.name in ("cursor_label_judged",
                              "overlay_service_rendered_frames"))
            checks.append(visual_evidence_check(
                h.shots_taken[shots_before:],
                privacy_exempt=tid in ("T08", "T09", "T11")
                and not args.sensitive_shots,
                cursor_evidence_ok=cursor_ok))
            v = verdict(checks, ress)
            rec = {"id": tid, "title": title, "verdict": v,
                   "commands": texts,
                   **advisory_notes(checks),
                   "checks": [c.to_dict() for c in checks],
                   "elapsed_s": elapsed,
                   "cursor_seen": any(r.cursor_seen for r in ress),
                   "cursor_labels": [lbl for r in ress
                                     for lbl in r.cursor_labels],
                   "latency": [{
                       "elapsed_s": r.elapsed_s,
                       "first_progress_s": r.first_progress_s,
                       "first_cursor_s": r.first_cursor_s,
                       "overlay_frames_delta":
                           r.overlay_frames_delta,
                       "poll_count": r.poll_count} for r in ress],
                   "resource_start": resource_start,
                   "resource_end": resource_end,
                   "screenshots": h.shots_taken[shots_before:],
                   "progress_ids": [i for r in ress
                                    for i in r.progress_ids]}
            h.results.append(rec)
            h.log("task_end", msg=f"{tid} {v}", task=tid, verdict=v,
                  checks=rec["checks"])
            if args.stop_on_fail and v != "PASS":
                h.log("stop_on_fail", msg=f"{tid} {v}")
                stopped = True
    finally:
        cleanup(h)
        summary = write_summary(h, selected)
        h.log("run_end", msg=f"{summary['overall']} "
              f"{summary['counts']}",
              counts=summary["counts"],
              overall=summary["overall"],
              exit_code=summary["exit_code"],
              summary=str(out / "summary.md"))
    return summary["exit_code"] if summary else 1

if __name__ == "__main__":
    raise SystemExit(main())
