"""Trusted delivery — confirmation + verified send for a PERSONAL agent.

Design philosophy (personal agent, not a corporate product):
- This is NOT content moderation. FRIDAY does NOT judge whether your message
  is "appropriate" or refuse based on a model's opinion. You operate your own
  accounts as yourself.
- This IS a correctness + confirmation layer: before an irreversible external
  action (send email/message, post), FRIDAY shows you EXACTLY what it will do
  (recipient, subject, body, attachment) and does it only after you confirm.
  This protects you from MISTAKES (wrong recipient, wrong file, hallucinated
  content), never from yourself.
- Full autonomy is one flag away: FRIDAY_AUTOCONFIRM=1 (or per-call
  auto_confirm=True) skips the prompt and sends immediately.

A delivery is only reported complete when its 'sent' state is observed —
honest verification, consistent with the Evidence Law.
"""

from __future__ import annotations

import os
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Optional

from friday.exc_note import exc_note


class DeliveryChannel(str, Enum):
    EMAIL = "email"
    MESSAGE = "message"     # WhatsApp / Instagram / generic chat
    POST = "post"           # social post


@dataclass
class DeliveryRequest:
    """A pending external delivery awaiting confirmation."""

    channel: DeliveryChannel
    recipient: str = field(default="", repr=False)
    subject: str = field(default="", repr=False)
    body: str = field(default="", repr=False)
    attachments: List[str] = field(default_factory=list)
    app: str = ""           # gmail / whatsapp / instagram / ...

    def preview(self) -> str:
        """Bounded preview; truncation is named, never silent."""
        def _s(v, n):
            v = v if isinstance(v, str) else ""
            return v if len(v) <= n else v[:n] + f"…[truncated {len(v)-n} chars]"
        chan = self.channel.value if isinstance(
            self.channel, DeliveryChannel) else "unknown"
        lines = [f"[{chan.upper()}] via {_s(self.app, 100) or 'auto'}"]
        if isinstance(self.recipient, str) and self.recipient:
            lines.append(f"To: {_s(self.recipient, 500)}")
        if isinstance(self.subject, str) and self.subject:
            lines.append(f"Subject: {_s(self.subject, 500)}")
        atts = self.attachments if isinstance(
            self.attachments, (list, tuple)) else []
        if atts:
            shown = [_s(a, 200) for a in list(atts)[:10]
                     if isinstance(a, str)]
            extra = f" (+{len(atts)-len(shown)} more)" \
                if len(atts) > len(shown) else ""
            lines.append(f"Attachments: {', '.join(shown)}{extra}")
        if isinstance(self.body, str) and self.body:
            lines.append(f"Body:\n{_s(self.body, 800)}")
        out = "\n".join(lines)
        if len(out) > 4000:
            # Confirmation must not silently hide the tail.
            return out[:3950] + "\n…[truncated preview]"
        return out


@dataclass
class DeliveryResult:
    """Outcome of a delivery attempt."""

    requested: bool = False
    confirmed: bool = False
    sent: bool = False
    confirmation_detail: str = ""   # observed 'sent' evidence
    reason: str = ""                # why not sent (declined / unverified / error)

    @property
    def success(self) -> bool:
        # Sent beside unrequested / unconfirmed / a failure
        # reason / missing or failure evidence is
        # contradictory, never clean success.  Corrupt field
        # types are unknown, not clean.
        if self.requested is not True \
                or self.sent is not True \
                or self.confirmed is not True:
            return False
        if self.reason not in ("", None):
            return False
        detail = self.confirmation_detail
        if not isinstance(detail, str) or not detail.strip():
            return False
        from friday.actions.result import failure_evidence_text
        return not failure_evidence_text(detail)


def _autoconfirm_enabled() -> bool:
    return os.environ.get("FRIDAY_AUTOCONFIRM", "0").strip().lower() in ("1", "true", "yes")


class DeliveryGate:
    """Confirmation + verified delivery. You are in control, not a moderator.

    Usage:
        gate = DeliveryGate(confirm_fn=my_prompt, send_fn=my_sender,
                            verify_fn=my_sent_check)
        result = gate.deliver(request)

    - confirm_fn(preview:str) -> bool : ask the user (default: deny unless
      AUTOCONFIRM, so nothing is ever sent silently by accident).
    - send_fn(request) -> bool        : perform the actual send.
    - verify_fn(request) -> str       : return non-empty 'sent' evidence if the
      message is confirmed delivered (e.g. found in Sent folder), else "".
    """

    def __init__(
        self,
        confirm_fn: Optional[Callable[[str], bool]] = None,
        send_fn: Optional[Callable[[DeliveryRequest], bool]] = None,
        verify_fn: Optional[Callable[[DeliveryRequest], str]] = None,
    ) -> None:
        self._confirm_fn = confirm_fn
        self._send_fn = send_fn
        self._verify_fn = verify_fn

    def deliver(self, request: DeliveryRequest, *, auto_confirm: bool = False) -> DeliveryResult:
        result = DeliveryResult(requested=True)

        # 0. VALIDATE — a corrupt request never reaches confirm
        # or send (string-as-iterable attachments, non-text body,
        # unknown channel would send something other than shown).
        problem = None
        if not isinstance(request, DeliveryRequest):
            problem = "request is not a DeliveryRequest"
        elif not isinstance(request.channel, DeliveryChannel):
            problem = "unknown delivery channel"
        elif not all(isinstance(v, str) and len(v) <= 100000
                     for v in (request.recipient, request.subject,
                               request.body, request.app)):
            problem = "delivery fields must be bounded text"
        elif not isinstance(request.attachments, (list, tuple)) \
                or len(request.attachments) > 100 or not all(
                    isinstance(a, str) and 0 < len(a) <= 4096
                    for a in request.attachments):
            problem = "attachments must be a bounded list of paths"
        elif request.channel in (DeliveryChannel.EMAIL,
                                 DeliveryChannel.MESSAGE) \
                and not request.recipient.strip():
            # A verified send to nobody is fabricated success.
            problem = "email/message delivery needs a recipient"
        elif not request.body.strip() and not request.attachments:
            problem = "nothing to deliver (empty body, no attachments)"
        elif any(any(ord(c) < 0x20 or ord(c) == 0x7f
                     or unicodedata.category(c) == "Cf"
                     for c in v)
                 for v in (request.recipient, request.subject,
                           request.app,
                           *request.attachments)):
            # Header/preview injection: a newline or bidi/
            # zero-width control in recipient, subject or an
            # attachment name spoofs preview lines / mail
            # headers ("ok.txt\nTo: evil" confirms a lie).
            problem = ("recipient/subject/app/attachments "
                       "must be single-line visible text")
        elif any(c in request.body for c in
                 "\u202a\u202b\u202c\u202d\u202e"
                 "\u2066\u2067\u2068\u2069"):
            # Bidi overrides in the body make the confirm
            # preview read differently from the bytes sent.
            # (ZWJ emoji sequences stay legal.)
            problem = "body must not contain bidi controls"
        if problem is not None:
            result.reason = f"invalid delivery request: {problem}"
            return result

        # Snapshot: confirm/send callbacks must not mutate the
        # request between preview and send (approve A, send B).
        request = DeliveryRequest(
            channel=request.channel, recipient=request.recipient,
            subject=request.subject, body=request.body,
            attachments=list(request.attachments), app=request.app)
        # 1. CONFIRM — show exactly what will happen, get explicit go-ahead.
        if auto_confirm is not True and not _autoconfirm_enabled() \
                and self._confirm_fn is not None and (
                    len(request.app) > 100
                    or len(request.recipient) > 500
                    or len(request.subject) > 500
                    or len(request.body) > 800
                    or len(request.attachments) > 10
                    or any(len(a) > 200
                           for a in request.attachments)):
            result.reason = (
                "preview would truncate the delivery; refusing "
                "confirmation of a partial preview")
            return result
        if auto_confirm is True or _autoconfirm_enabled():
            result.confirmed = True
        elif self._confirm_fn is not None:
            try:
                result.confirmed = self._confirm_fn(request.preview()) is True
            except Exception as exc:
                result.reason = f"confirmation error: {exc_note(exc)}"
                return result
        else:
            # No confirmation mechanism and no autoconfirm: do NOT send.
            result.reason = ("not confirmed — no confirmation handler and "
                             "FRIDAY_AUTOCONFIRM is off (nothing sent by accident)")
            return result

        if not result.confirmed:
            result.reason = "user declined"
            return result

        # 2. SEND — perform the real action.
        if self._send_fn is None:
            result.reason = "no send handler wired for this channel/app"
            return result
        try:
            sent_ok = self._send_fn(DeliveryRequest(
                channel=request.channel,
                recipient=request.recipient,
                subject=request.subject, body=request.body,
                attachments=list(request.attachments),
                app=request.app)) is True
        except Exception as exc:
            # Send may have landed before raising: outcome
            # unknown, never invite a blind resend.
            result.reason = (f"send outcome unknown "
                             f"({exc_note(exc)}); do not resend blindly")
            return result
        if not sent_ok:
            result.reason = "send handler reported failure"
            return result

        # 3. VERIFY — only report success with observed 'sent' evidence.
        if self._verify_fn is not None:
            verify_error = None
            try:
                evidence = self._verify_fn(DeliveryRequest(
                    channel=request.channel,
                    recipient=request.recipient,
                    subject=request.subject, body=request.body,
                    attachments=list(request.attachments),
                    app=request.app))
            except Exception as exc:
                evidence = ""
                verify_error = type(exc).__name__
            from friday.actions.result import (
                failure_evidence_text)
            if isinstance(evidence, str) and evidence.strip() \
                    and not failure_evidence_text(evidence):
                from friday.browser_unknown import _bounded_note
                result.sent = True
                result.confirmation_detail = _bounded_note(evidence, 500)
            elif verify_error:
                result.reason = (
                    f"send issued but delivery unknown: "
                    f"verification failed ({verify_error}); "
                    f"do not resend blindly")
            else:
                result.reason = (
                    "send issued but delivery not verified; "
                    "do not resend blindly")
        else:
            # No verifier: accept the send handler's success but mark it as
            # unverified in the detail (honest).
            result.sent = True
            result.confirmation_detail = "sent (handler success; no independent verification)"

        return result
