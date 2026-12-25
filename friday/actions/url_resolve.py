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


_CONFUSABLE_SCRIPTS = ("CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE")


def _mixed_script_spoof(host: str) -> bool:
    """True when one label mixes Latin with a confusable script
    (Cyrillic/Greek/...), in unicode or punycode spelling: it
    renders as a familiar Latin name and navigates elsewhere.
    A pure single-script IDN label is a real name, not a spoof."""
    import unicodedata
    for label in host.rstrip(".").split("."):
        text = label
        if label.lower().startswith("xn--"):
            try:
                text = label.encode("ascii").decode("idna")
            except (UnicodeError, ValueError):
                return True  # undecodable punycode: unprovable
        scripts = set()
        for ch in text:
            if not ch.isalpha() or ord(ch) < 128:
                if ch.isascii() and ch.isalpha():
                    scripts.add("LATIN")
                continue
            name = unicodedata.name(ch, "")
            for script in _CONFUSABLE_SCRIPTS + ("LATIN",):
                if name.startswith(script):
                    scripts.add(script)
                    break
        if "LATIN" in scripts and len(scripts) > 1:
            return True
    return False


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
    if _mixed_script_spoof(host):
        return False
    if host.lower() in ("metadata.google.internal", "metadata",
                        "instance-data", "instance-data.internal",
                        "instance-data-compute"):
        # Cloud metadata endpoint is never a navigation target
        # a user task names; page text pointing here is SSRF
        # laundering through the browser lane (crazy80).
        return False
    try:
        addr = ipaddress.ip_address(host)
        # An IPv4-mapped/6to4/Teredo spelling is judged by
        # the IPv4 it embeds: ::ffff:127.0.0.1 is loopback
        # and ::ffff:a9fe:a9fe is link-local metadata, however
        # global the v6 spelling looks.
        judged = addr
        if isinstance(addr, ipaddress.IPv6Address):
            embedded = (addr.ipv4_mapped or addr.sixtofour
                        or (addr.teredo[1] if addr.teredo
                            else None)
                        or (ipaddress.IPv4Address(
                                int(addr) & 0xFFFFFFFF)
                            if addr in ipaddress.ip_network(
                                "64:ff9b::/96") else None))
            if embedded is not None:
                judged = embedded
        # Link-local/metadata, unspecified, multicast and
        # CGNAT shared space are never legitimate browser
        # destinations (LAN/localhost stay allowed: router
        # and dev-server tasks name them directly). Reserved,
        # documentation, benchmarking and broadcast space is
        # not a real destination either; the cloud metadata
        # ULA is metadata, not a LAN address.
        _special = (
            "100.64.0.0/10", "192.0.0.0/24", "192.0.2.0/24",
            "198.18.0.0/15", "198.51.100.0/24",
            "203.0.113.0/24", "240.0.0.0/4",
            "2001:db8::/32", "fec0::/10", "5f00::/16",
            "3fff::/20",
            # Local-use NAT64, discard-only, benchmarking and
            # ORCHID space (crazy129): special-use, never a
            # real destination, however global the spelling.
            "64:ff9b:1::/48", "100::/64", "2001:2::/48",
            "2001:10::/28", "2001:20::/28")
        if judged.is_link_local or judged.is_unspecified \
                or judged.is_multicast or (
                    judged is not addr and judged.is_loopback) \
                or str(addr) == "fd00:ec2::254" or any(
                    judged in ipaddress.ip_network(net)
                    for net in _special
                    if judged.version
                    == ipaddress.ip_network(net).version):
            return False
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
