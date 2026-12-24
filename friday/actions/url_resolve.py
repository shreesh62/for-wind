"""Ch 39/Axiom 15 — generic target→URL resolution (NO hardcoded site map).

FRIDAY must never carry a table of application/site names → URLs (that is the
"Gmail Agent" anti-pattern, FAS Ch 39/Ch 63, and a direct Axiom 15 violation).
A target is resolved to a URL ONLY when it is *already* a URL or a bare host
name (something containing a dotted domain). A bare app/site word like
"instagram" or "gmail" resolves to ``None`` on purpose: the runtime then
discovers the right environment generically (search / exploration) rather than
looking it up in a hardcoded map.

Host validation is real, not a loose dotted-token regex: labels must be
valid DNS labels (no leading/trailing hyphen, no underscores, 1-63 chars),
the TLD must be alphabetic and 2+ chars (or a punycode label), ports must
be in range, and a full URL must actually carry a valid host. Malformed
input like ``www.``, ``-bad-.com``, ``a.b``, ``123.456`` or ``https://``
resolves to ``None`` instead of a fabricated URL.

This module is a pure function with no application identity anywhere.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Optional
from urllib.parse import urlsplit

_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
_TLD_RE = re.compile(r"^([a-z]{2,}|xn--[a-z0-9-]+)$")
_AUTHORITY_END_RE = re.compile(r"[/?#]")


def _valid_host(host: Optional[str], *, allow_localhost: bool = False) -> bool:
    """True iff ``host`` is an IP literal or a well-formed dotted DNS name."""
    if not host or host.endswith("..") or "%" in host or any(
            ch in host for ch in "。．｡"):
        # Percent/zone-id and unicode-dot spellings are parser
        # confusion: one parser's host is another's path/label.
        return False
    host = host.rstrip(".")
    if not host or len(host) > 253:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if allow_localhost and host.lower() == "localhost":
        return True
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError):
        return False
    labels = ascii_host.split(".")
    if len(labels) < 2:
        return False
    if not _TLD_RE.match(labels[-1]):
        return False
    return all(
        1 <= len(label) <= 63 and _LABEL_RE.match(label) for label in labels
    )


def _valid_authority(authority: str, *, require_www_domain: bool = False) -> bool:
    """Validate a ``host[:port]`` authority (no userinfo in bare form)."""
    if not authority or "@" in authority:
        return False
    try:
        parts = urlsplit(f"//{authority}")
        # raises ValueError for out-of-range/non-numeric port
        if parts.port == 0:
            return False
        host = parts.hostname
    except ValueError:
        return False
    if require_www_domain:
        # "www.foo" / "www." name no domain under the www label;
        # require www.<label>.<tld> at minimum, never an IP.
        if not host or not host.lower().startswith("www."):
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
        if len(host.rstrip(".").split(".")) < 3:
            return False
    return _valid_host(host)


def resolve_target_url(target: str) -> Optional[str]:
    """Return an ``https``/``http`` URL for ``target`` iff it is already a URL
    or a bare host name; otherwise ``None`` (Axiom 15 — no site lookup table).

    - ``"https://x.example/y"`` / ``"http://..."`` → returned unchanged
      (only when the URL carries a valid host and port).
    - ``"www.example.com"`` → ``"https://www.example.com"``.
    - ``"example.com"`` / ``"docs.example.org"`` / ``"example.com:8443/p"``
      → ``"https://..."``.
    - ``"instagram"`` / ``"open my mail"`` / ``"notepad"`` → ``None``.
    - Malformed hosts (``"www."``, ``"-bad-.com"``, ``"a.b"``,
      ``"https://"``) → ``None``.
    """
    if not target or not isinstance(target, str) or len(target) > 8192:
        return None
    t = target.strip()
    # Backslash is a path separator to browsers but not to urlsplit:
    # "https://good\@evil" parses with host=good yet navigates as a
    # path on good -- origin confusion, refused. DEL/control too.
    import unicodedata
    if not t or "\\" in t or any(
            ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7f
            or unicodedata.category(ch) in ("Cf", "Cc")
            for ch in t):
        # Zero-width/bidi format chars render as one host and
        # navigate as another.
        return None
    lowered = t.lower()

    if lowered.startswith(("http://", "https://")):
        try:
            parts = urlsplit(t)
            port = parts.port
        except ValueError:
            return None
        # Embedded credentials leak into logs/results and confuse
        # origin checks; port 0 is not a real destination.
        if "@" in parts.netloc or port == 0:
            return None
        if _valid_host(parts.hostname, allow_localhost=True):
            return t
        return None

    authority = _AUTHORITY_END_RE.split(t, maxsplit=1)[0]
    if lowered.startswith("www."):
        if _valid_authority(authority, require_www_domain=True):
            return f"https://{t}"
        return None
    if _valid_authority(authority):
        return f"https://{t}"
    return None
