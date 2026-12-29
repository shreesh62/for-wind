"""OS toast lane: notification creation -> Windows toast.

Governance, in order: settings toggle off -> disabled;
kill tripped or unreadable -> blocked; known quiet presence
(fullscreen / mic-camera / OS busy-presentation-quiet) ->
suppressed (the panel/orb inbox still holds the notice).
Unknown presence does not suppress: Windows Focus Assist /
Do Not Disturb is the OS-level backstop, and suppressing on
a failed probe would silently eat every notice. The result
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
    "unavailable", "failed"))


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
    panel wiring reads live settings/kill/presence."""

    def __init__(
            self, *,
            enabled_fn: Optional[Callable[[], Any]] = None,
            kill_fn: Optional[Callable[[], Any]] = None,
            presence_fn: Optional[Callable[[], Any]] = None,
            app_id_fn: Optional[Callable[[], Any]] = None,
            backend: Optional[Callable[..., Any]] = None,
            platform: Optional[str] = None,
            timeout_s: float = 10.0) -> None:
        self.enabled_fn = enabled_fn
        self.kill_fn = kill_fn
        self.presence_fn = presence_fn
        self.app_id_fn = app_id_fn
        self.backend = backend
        self.platform = platform if isinstance(
            platform, str) else sys.platform
        self.timeout_s = timeout_s \
            if isinstance(timeout_s, (int, float)) \
            and not isinstance(timeout_s, bool) \
            and 0 < float(timeout_s) <= 60 else 10.0
        self.last_result: Optional[ToastResult] = None

    def _finish(self, result: ToastResult) -> ToastResult:
        self.last_result = result
        return result

    def send(self, title: Any, body: Any = "") -> ToastResult:
        # Toggle: only a real True enables. Corrupt/missing
        # governor reads disabled, never consent.
        try:
            enabled = self.enabled_fn() \
                if self.enabled_fn is not None else True
        except Exception:
            enabled = None
        if enabled is not True:
            return self._finish(ToastResult(
                "disabled",
                "OS toast toggle off or unreadable; "
                "notice kept in panel inbox"))
        # Kill: True blocks, unreadable (non-bool/raising)
        # blocks exactly like tripped.
        if self.kill_fn is not None:
            try:
                killed = self.kill_fn()
            except Exception:
                killed = None
            if killed is not False:
                return self._finish(ToastResult(
                    "blocked",
                    "kill switch tripped or unreadable; "
                    "toast not sent"))
        # Presence/quiet: suppress only on positive busy
        # evidence; unknown is labelled, not suppressing.
        quiet_note = ""
        if self.presence_fn is not None:
            try:
                snapshot = self.presence_fn()
                quiet = getattr(snapshot, "quiet", None)
            except Exception:
                quiet = None
            if quiet is True:
                return self._finish(ToastResult(
                    "suppressed",
                    "quiet presence (fullscreen/meeting/OS "
                    "busy); notice kept in panel inbox"))
            if quiet is not False:
                quiet_note = ("presence unknown; OS Focus "
                              "Assist is the backstop")
        clean_title = _clean_text(title, _TITLE_CAP) \
            or "JARVIS"
        clean_body = _clean_text(body, _BODY_CAP)
        app_id = _DEFAULT_APP_ID
        if self.app_id_fn is not None:
            try:
                candidate = self.app_id_fn()
            except Exception:
                candidate = None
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
