"""OS toast lane: notification creation -> Windows toast.

Governance, in order: settings toggle off -> disabled
(the toggle governs even urgent notices; the panel/orb
inbox still holds them). While JARVIS is paused or killed
(or that state is unreadable), and during known quiet
presence (fullscreen / mic-camera / OS
busy-presentation-quiet), a non-urgent toast is *deferred*:
queued in the lane, not shown and not lost, and surfaced
exactly once on resume / quiet-end via flush_deferred()
(or opportunistically before the next clear send). The
queue is bounded and deduplicated; overflow coalesces into
one summary toast and the inbox always keeps every notice.
Urgent safety/kill confirmations (urgent=True, only a real
True counts) bypass pause/kill/quiet so a kill can always
confirm itself, but never the settings toggle. Unknown
presence does not suppress: Windows Focus Assist / Do Not
Disturb is the OS-level backstop, and suppressing on a
failed probe would silently eat every notice. The result
says so instead of pretending certainty.

Honesty: a toast handed to the Windows notification manager
is "submitted", never "shown" -- Focus Assist, per-app
settings or a locked session may still hide it. Backend
failure, timeout, malformed backend evidence, and
non-Windows are reported as failed/unavailable, never as
success. No secret text reaches the toast: title/body are
redacted, control-stripped and capped before the backend,
and the PowerShell route carries them base64-encoded with
XML text-node assignment, so no quoting/XML injection is
possible from notification text.

Stdlib only: PowerShell + WinRT via subprocess on Windows.
"""

from __future__ import annotations

import base64
import re
import subprocess
import sys
import threading
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Optional, Tuple

_TITLE_CAP = 120
_BODY_CAP = 300
# Unregistered apps cannot toast under their own identity;
# the PowerShell AUMID is the documented stdlib-only route
# and the toast is labelled as coming from PowerShell. A
# registered app id can be set in profile settings
# (notifications.toast_app_id) once packaging provides one.
_DEFAULT_APP_ID = (
    "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}"
    r"\WindowsPowerShell\v1.0\powershell.exe")

_STATUSES = frozenset((
    "submitted", "disabled", "blocked", "suppressed",
    "deferred", "unavailable", "failed"))


def _strip_spoof(text: str) -> str:
    """Drop bidi/invisible format characters.

    A toast is an OS surface the user reads as JARVIS saying
    something; U+202E and friends can reverse/spoof that
    text (the shell already refuses such characters in
    update consent text). Format (Cf), line/paragraph
    separators and C1 controls never carry meaning here.
    """
    return "".join(
        ch for ch in text
        if unicodedata.category(ch) not in ("Cf", "Zl", "Zp")
        and not (0x80 <= ord(ch) <= 0x9F))


@dataclass
class ToastResult:
    status: str
    detail: str = ""

    def __post_init__(self) -> None:
        if self.status not in _STATUSES:
            self.status = "failed"
            self.detail = "toast lane returned unknown status"
        if not isinstance(self.detail, str):
            self.detail = ""
        from friday.secrets_text import redact
        self.detail = _strip_spoof(
            redact(self.detail[:20000]))[:300]

    @property
    def submitted(self) -> bool:
        return self.status == "submitted"

    def to_dict(self) -> dict:
        return {"status": self.status, "detail": self.detail}


def _clean_text(value: Any, cap: int) -> str:
    if not isinstance(value, str):
        return ""
    from friday.secrets_text import redact
    # Redact a wider window than shown so truncation cannot
    # split a secret and leak its first half.
    text = _strip_spoof(redact(value[:20000]))
    text = "".join(
        ch if (ch >= " " and ch != "\x7f") else " "
        for ch in text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:cap]


def build_powershell_script(title: str, body: str,
                            app_id: str) -> str:
    """WinRT toast script with injection-proof text transport.

    Title/body/app-id travel base64-encoded (safe alphabet,
    no quoting) and land in XML via InnerText (escaped by
    the DOM), so notification text can never break out into
    PowerShell or XML, whatever it contains.
    """
    def b64(text: str) -> str:
        return base64.b64encode(
            text.encode("utf-8")).decode("ascii")

    return (
        "$ErrorActionPreference='Stop';"
        "function D($s){[Text.Encoding]::UTF8.GetString("
        "[Convert]::FromBase64String($s))};"
        f"$title=D('{b64(title)}');"
        f"$body=D('{b64(body)}');"
        f"$appId=D('{b64(app_id)}');"
        "[Windows.UI.Notifications.ToastNotificationManager,"
        "Windows.UI.Notifications,ContentType=WindowsRuntime]"
        ">$null;"
        "$tpl=[Windows.UI.Notifications.ToastTemplateType]"
        "::ToastText02;"
        "$xml=[Windows.UI.Notifications."
        "ToastNotificationManager]::GetTemplateContent($tpl);"
        "$texts=$xml.GetElementsByTagName('text');"
        "$texts.Item(0).InnerText=$title;"
        "$texts.Item(1).InnerText=$body;"
        "$toast=New-Object Windows.UI.Notifications."
        "ToastNotification $xml;"
        "[Windows.UI.Notifications.ToastNotificationManager]"
        "::CreateToastNotifier($appId).Show($toast);"
    )


def _windows_backend(title: str, body: str, app_id: str,
                     timeout_s: float) -> Tuple[bool, str]:
    script = build_powershell_script(title, body, app_id)
    try:
        # Script via stdin, not argv: notification text
        # (even base64) must not sit in the process list.
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", "-"],
            input=script, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return False, "toast subprocess timed out"
    except OSError as exc:
        from friday.exc_note import exc_note
        return False, ("toast subprocess unavailable: "
                       + exc_note(exc))
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return False, (
            f"toast subprocess exit {proc.returncode}: "
            f"{detail[:200]}")
    return True, ("handed to Windows notification manager; "
                  "display subject to Focus Assist/settings")


class ToastLane:
    """Governed toast sender. All governors are callables so
    panel wiring reads live settings/kill/pause/presence."""

    def __init__(
            self, *,
            enabled_fn: Optional[Callable[[], Any]] = None,
            kill_fn: Optional[Callable[[], Any]] = None,
            paused_fn: Optional[Callable[[], Any]] = None,
            presence_fn: Optional[Callable[[], Any]] = None,
            app_id_fn: Optional[Callable[[], Any]] = None,
            backend: Optional[Callable[..., Any]] = None,
            platform: Optional[str] = None,
            timeout_s: float = 10.0,
            max_deferred: int = 20) -> None:
        self.enabled_fn = enabled_fn
        self.kill_fn = kill_fn
        self.paused_fn = paused_fn
        self.presence_fn = presence_fn
        self.app_id_fn = app_id_fn
        self.backend = backend
        self.platform = platform if isinstance(
            platform, str) else sys.platform
        self.timeout_s = timeout_s \
            if isinstance(timeout_s, (int, float)) \
            and not isinstance(timeout_s, bool) \
            and 0 < float(timeout_s) <= 60 else 10.0
        self.max_deferred = max_deferred \
            if isinstance(max_deferred, int) \
            and not isinstance(max_deferred, bool) \
            and 1 <= max_deferred <= 100 else 20
        self.last_result: Optional[ToastResult] = None
        self._lock = threading.Lock()
        # Cleaned (redacted/capped) notices held while
        # paused/killed/quiet, plus a coalesced overflow
        # count. Raw title/body never sit in the queue.
        self._deferred: list = []
        self._deferred_overflow = 0

    def _finish(self, result: ToastResult) -> ToastResult:
        self.last_result = result
        return result

    @property
    def deferred_count(self) -> int:
        with self._lock:
            return len(self._deferred) \
                + self._deferred_overflow

    @staticmethod
    def _governor(fn) -> Any:
        """Governor value; a raising governor is unknown
        (None), never consent/clear."""
        if fn is None:
            return None
        try:
            return fn()
        except Exception as exc:
            # Unknown, labelled by callers via the tri-state;
            # the exception type is the diagnostic.
            _ = type(exc).__name__
            return None

    def _enabled(self) -> bool:
        if self.enabled_fn is None:
            return True
        return self._governor(self.enabled_fn) is True

    def _hold_reason(self) -> Optional[str]:
        """Why a non-urgent toast must defer, or None.

        Paused/killed and unreadable pause/kill state hold;
        known quiet presence holds. Unknown presence does
        not (OS Focus Assist is the backstop).
        """
        if self.kill_fn is not None and \
                self._governor(self.kill_fn) is not False:
            return "kill switch tripped or unreadable"
        if self.paused_fn is not None and \
                self._governor(self.paused_fn) is not False:
            return "JARVIS paused or pause state unreadable"
        if self.presence_fn is not None:
            snapshot = self._governor(self.presence_fn)
            quiet = getattr(snapshot, "quiet", None)
            if quiet is True:
                return ("quiet presence (fullscreen/meeting/"
                        "OS busy/presentation)")
        return None

    def _quiet_unknown(self) -> bool:
        if self.presence_fn is None:
            return False
        snapshot = self._governor(self.presence_fn)
        quiet = getattr(snapshot, "quiet", None)
        return quiet is not True and quiet is not False

    def _defer(self, clean_title: str, clean_body: str,
               reason: str) -> ToastResult:
        with self._lock:
            entry = (clean_title, clean_body)
            if entry in self._deferred:
                depth = len(self._deferred) \
                    + self._deferred_overflow
                note = "already queued"
            elif len(self._deferred) >= self.max_deferred:
                self._deferred_overflow += 1
                depth = len(self._deferred) \
                    + self._deferred_overflow
                note = "queue full; coalesced into summary"
            else:
                self._deferred.append(entry)
                depth = len(self._deferred) \
                    + self._deferred_overflow
                note = "queued"
        return self._finish(ToastResult(
            "deferred",
            f"{reason}; toast {note} for resume "
            f"({depth} held), notice kept in panel inbox"))

    def send(self, title: Any, body: Any = "",
             *, urgent: Any = False) -> ToastResult:
        # Toggle governs everything, urgent included: only
        # a real True enables, corrupt reads disabled.
        if not self._enabled():
            return self._finish(ToastResult(
                "disabled",
                "OS toast toggle off or unreadable; "
                "notice kept in panel inbox"))
        clean_title = _clean_text(title, _TITLE_CAP) \
            or "JARVIS"
        clean_body = _clean_text(body, _BODY_CAP)
        if urgent is not True:
            reason = self._hold_reason()
            if reason is not None:
                return self._defer(
                    clean_title, clean_body, reason)
            # Clear now: held notices surface first, in
            # order, exactly once, before this one.
            if self.deferred_count:
                self.flush_deferred()
                reason = self._hold_reason()
                if reason is not None:
                    return self._defer(
                        clean_title, clean_body, reason)
        return self._send_now(clean_title, clean_body)

    def flush_deferred(self) -> list:
        """Surface held toasts exactly once, if now clear.

        Still paused/killed/quiet: queue stands untouched.
        Toggle off: the user has refused toasts, so the
        queue is dropped (inbox keeps the notices) and
        reported disabled, never shown later by surprise.
        Claimed entries are attempted once each; a backend
        failure is reported, not retried into a possible
        duplicate. Returns the per-toast results.
        """
        if not self.deferred_count:
            return []
        if not self._enabled():
            with self._lock:
                self._deferred = []
                self._deferred_overflow = 0
            return [self._finish(ToastResult(
                "disabled",
                "OS toast toggle off or unreadable; held "
                "toasts dropped, notices kept in panel "
                "inbox"))]
        reason = self._hold_reason()
        if reason is not None:
            return [self._finish(ToastResult(
                "deferred",
                f"{reason}; {self.deferred_count} toast(s) "
                "still held for resume"))]
        with self._lock:
            entries = self._deferred
            overflow = self._deferred_overflow
            self._deferred = []
            self._deferred_overflow = 0
        results = []
        for index, (title, body) in enumerate(entries):
            # Pause/kill can re-trip mid-flush: unattempted
            # entries go back to the front, unshown, rather
            # than surfacing behind a fresh pause.
            reason = self._hold_reason()
            if reason is not None:
                with self._lock:
                    self._deferred = entries[index:] \
                        + self._deferred
                    self._deferred_overflow += overflow
                results.append(self._finish(ToastResult(
                    "deferred",
                    f"{reason}; remaining held toast(s) "
                    "re-queued for resume")))
                return results
            results.append(self._send_now(title, body))
        if overflow:
            results.append(self._send_now(
                "More JARVIS notices",
                f"{overflow} more notice(s) were held while "
                "paused/quiet; see the panel inbox"))
        return results

    def _send_now(self, clean_title: str,
                  clean_body: str) -> ToastResult:
        quiet_note = "presence unknown; OS Focus Assist " \
            "is the backstop" if self._quiet_unknown() else ""
        app_id = _DEFAULT_APP_ID
        if self.app_id_fn is not None:
            candidate = self._governor(self.app_id_fn)
            if isinstance(candidate, str) \
                    and candidate.strip() \
                    and len(candidate) <= 300 \
                    and candidate.strip() == _strip_spoof(
                        candidate.strip()) \
                    and not any(
                        ord(ch) < 0x20 or ord(ch) == 0x7F
                        for ch in candidate.strip()):
                # A corrupt/secret-shaped app id must not
                # become the identity a toast is sent under;
                # fall back to the documented PowerShell
                # route instead of impersonating/spoofing.
                from friday.secrets_text import contains_secret
                if not contains_secret(candidate.strip()):
                    app_id = candidate.strip()
        if self.backend is None and self.platform != "win32":
            return self._finish(ToastResult(
                "unavailable",
                f"OS toast unavailable on {self.platform}; "
                "notice kept in panel inbox"))
        backend = self.backend or (
            lambda t, b, a: _windows_backend(
                t, b, a, self.timeout_s))
        try:
            result = backend(clean_title, clean_body, app_id)
        except Exception as exc:
            return self._finish(ToastResult(
                "failed",
                f"toast backend failed: {type(exc).__name__}"))
        if not (isinstance(result, tuple) and len(result) == 2
                and isinstance(result[0], bool)
                and isinstance(result[1], str)):
            return self._finish(ToastResult(
                "failed", "toast backend returned malformed "
                          "result; submission unproven"))
        ok, detail = result
        if not ok:
            return self._finish(ToastResult(
                "failed", detail or "toast backend failed"))
        # Success beside failure vocabulary is not success.
        lowered = detail.strip().lower()
        if not lowered or re.search(
                r"\b(?:error|failed|failure|unknown|partial|"
                r"unavailable|denied|timeout|skipped|refused|"
                r"blocked|not[-_ ]?(?:sent|shown|submitted))\b",
                lowered):
            return self._finish(ToastResult(
                "failed",
                detail or "toast backend gave no evidence"))
        if quiet_note:
            detail = f"{detail}; {quiet_note}"
        return self._finish(ToastResult("submitted", detail))


__all__ = ["ToastLane", "ToastResult",
           "build_powershell_script"]
