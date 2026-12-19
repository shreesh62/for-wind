"""Toast notifications wired to the approvals inbox.

Toasts mirror, panel inbox is source of truth. Approval payloads
are HMAC-signed and expiring; irreversible actions are never
approved from a toast alone. Focus Assist is respected.
"""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Dict, Optional

from friday.windows.uia import SurfaceUnavailable


@dataclass
class ToastApproval:
    approval_id: str
    title: str
    body: str
    expires_at: float
    signature: str
    irreversible: bool = False


class ToastNotifier:
    def __init__(self, secret: bytes,
                 sender: Optional[Callable[[dict], str]] = None,
                 ttl_seconds: float = 300.0):
        if not secret:
            raise ValueError("toast signing secret required")
        self._secret = secret
        self._sender = sender
        self.ttl = ttl_seconds
        self.pending: Dict[str, ToastApproval] = {}
        self.focus_assist = False

    def _sign(self, approval_id: str, expires_at: float) -> str:
        msg = f"{approval_id}:{expires_at}".encode()
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()

    def ask(self, title: str, body: str, *,
            irreversible: bool = False) -> ToastApproval:
        approval_id = uuid.uuid4().hex[:12]
        expires = time.time() + self.ttl
        toast = ToastApproval(approval_id, title, body, expires,
                              self._sign(approval_id, expires),
                              irreversible)
        self.pending[approval_id] = toast
        if self._sender is not None and not self.focus_assist:
            self._sender({"title": title, "body": body,
                          "approval_id": approval_id,
                          "actions": ["approve", "deny"]})
        return toast

    def respond(self, approval_id: str, signature: str,
                approved: bool, *, via_toast: bool = True) -> str:
        toast = self.pending.pop(approval_id, None)
        if toast is None:
            raise SurfaceUnavailable("unknown or already-answered toast")
        if time.time() > toast.expires_at:
            raise SurfaceUnavailable("approval expired; ask again")
        expected = self._sign(approval_id, toast.expires_at)
        if not hmac.compare_digest(signature, expected):
            raise SurfaceUnavailable("bad approval signature")
        if approved and toast.irreversible and via_toast:
            raise SurfaceUnavailable(
                "irreversible actions confirm in panel, not toast")
        return "approved" if approved else "denied"
