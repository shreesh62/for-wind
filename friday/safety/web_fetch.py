"""Pinned, capped HTTP fetch for untrusted web targets (SSRF guard).

Server-side fetching of search-result / user-supplied URLs is the
classic SSRF + DNS-rebinding surface: a hostname that looks public
can resolve (or rebind between check and connect) to loopback, a
LAN address, or the cloud-metadata endpoint. Checking the literal
host string is not enough, and checking DNS then letting a generic
HTTP client re-resolve leaves a TOCTOU window.

This module closes that window for every fetch it performs:

1. The URL is validated (http/https only, no userinfo, real host).
2. The host is resolved ONCE per hop and EVERY returned address
   must be globally routable. A mixed public+private answer is
   refused outright (that is what a rebinding answer looks like).
   IPv4-mapped / 6to4 / Teredo / NAT64-embedded IPv4 addresses are
   unwrapped and judged by the embedded address.
3. The TCP connection is opened to one of those validated IPs
   (pinned). TLS still verifies against the original hostname
   (SNI + certificate hostname), and the Host header carries the
   original host, so pinning does not weaken TLS or vhost routing.
4. Redirects are followed manually (bounded hops); every hop
   repeats resolve+validate+pin, credentials headers are stripped
   on cross-host hops, and https->http downgrades are refused.
5. The body is read in chunks under a hard cap on BOTH the wire
   (compressed) bytes and the decoded bytes. ``Accept-Encoding:
   identity`` is sent; a server that still sends gzip/deflate is
   decoded incrementally with bounded output per step, so a
   decompression bomb cannot expand past the cap in memory. When
   the cap is hit the connection is closed and the capped prefix
   is returned with ``truncated=True`` -- memory stays bounded
   regardless of what the server sends.

Residuals, honestly: this pinning covers fetches made through this
module (web search + page gather). Navigation inside the user's
real Chrome cannot be pinned from here -- Chrome resolves DNS
itself -- so browser opens keep the literal-host guard
(``friday.human.surfaces.ssrf_refusal``) and a hostname rebinding
to a private address inside Chrome remains possible; that is a
user-directed navigation in their own browser, not a server-side
fetch, and is documented rather than claimed fixed. Direct pinned
connections also ignore proxy environment variables by
construction; a network that requires a proxy will fail these
fetches closed instead of silently bypassing the pin.
"""

from __future__ import annotations

import http.client
import logging
import ipaddress
import math
import re
import socket
import ssl
import time
import unicodedata
import zlib
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlencode, urljoin, urlparse
from friday.exc_note import exc_note

__all__ = [
    "FetchError", "SSRFRefusal", "FetchResult", "pinned_fetch",
    "resolve_validated", 
    "resolved_private_refusal", "literal_ssrf_refusal",
    "DEFAULT_MAX_BYTES", "MAX_REDIRECTS", "capped_read",
]

logger = logging.getLogger(__name__)

DEFAULT_MAX_BYTES = 2_000_000
MAX_REDIRECTS = 5
_CHUNK = 16_384
_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".home.arpa",
                          ".metadata.google.internal", ".home",
                          ".corp", ".intranet", ".private",
                          ".localdomain")
_BLOCKED_HOSTS = ("metadata.google.internal", "metadata",
                  "metadata.google.com")
# Headers never forwarded across a redirect to a different host.
_SENSITIVE_HEADERS = ("authorization", "cookie",
                      "proxy-authorization")
_SENSITIVE_HEADER_TOKENS = frozenset({
    "authorization", "auth", "cookie", "token", "secret",
    "password", "passwd", "credential", "credentials",
    "session", "bearer", "key", "apikey", "otp", "pin",
    "csrf", "xsrf", "jwt", "authentication", "signature",
    "hmac", "authz", "verification", "totp", "mfa", "2fa",
    "passcode", "recovery", "backup", "seed", "mnemonic",
    "ssn", "aadhaar", "passport", "iban"})


def _is_sensitive_header(name: str) -> bool:
    """Credential-shaped header names (x-api-key, x-auth-token,
    session-id...) must not ride a cross-host redirect just
    because they are not literally Authorization/Cookie."""
    low = name.lower()
    tokens = {t for t in re.split(r"[^a-z0-9]+", low) if t}
    compact = re.sub(r"[^a-z0-9]", "", low)
    return bool(tokens & _SENSITIVE_HEADER_TOKENS) or any(
        t.startswith(("cookie", "auth")) for t in tokens) or any(
        marker in compact for marker in (
            "apikey", "accesskey", "privatekey", "authtoken",
            "accesstoken", "sessionid", "csrftoken"))


class FetchError(RuntimeError):
    """Transport/protocol failure (caller degrades, never raises
    past the search/gather boundary)."""


class SSRFRefusal(FetchError):
    """Target refused before any connection was opened."""


@dataclass
class FetchResult:
    status: int
    # Headers/body/final URL can carry cookies, tokens and
    # page secrets: never in repr/log output.
    headers: Dict[str, str] = field(default_factory=dict, repr=False)
    body: bytes = field(default=b"", repr=False)
    final_url: str = field(default="", repr=False)
    truncated: bool = False
    pinned_ip: str = ""

    def __post_init__(self) -> None:
        # "false"/1/None never read as a truncation state, and a
        # non-int status never reads as a real HTTP status.
        self.truncated = self.truncated is True
        if isinstance(self.status, bool) or not isinstance(
                self.status, int) or not 100 <= self.status <= 599:
            self.status = 0
            self.truncated = True
        if not isinstance(self.headers, dict):
            self.headers = {}
            self.truncated = True
        else:
            # Bounded like the wire path. Anything dropped,
            # truncated or colliding after normalisation is
            # flagged truncated, never presented as the whole
            # header set; non-strings are dropped, not invented.
            items = list(self.headers.items())
            cleaned = {}
            if len(items) > 100:
                self.truncated = True
            for k, v in items[:100]:
                if not isinstance(k, str) or not isinstance(v, str):
                    self.truncated = True
                    continue
                key = k.strip().lower()
                if not re.fullmatch(
                        r"[!#$%&'*+\-.^_`|~0-9a-z]{1,100}", key):
                    # A malformed/secret-shaped header name is
                    # dropped and flagged, never stored as-is.
                    self.truncated = True
                    continue
                if len(v) > 8192 or key in cleaned:
                    self.truncated = True
                cleaned[key] = v[:8192]
            self.headers = cleaned
        if not isinstance(self.body, (bytes, bytearray)):
            self.body = b""
            self.truncated = True
        elif len(self.body) > 100_000_000:
            self.body = bytes(self.body[:100_000_000])
            self.truncated = True
        else:
            # Copy: a bytearray alias must not mutate the result
            # after construction.
            self.body = bytes(self.body)
        if not isinstance(self.final_url, str):
            self.final_url = ""
            self.truncated = True
        elif len(self.final_url) > 8192:
            # A truncated URL is a different URL: withhold it
            # and flag, never present the prefix as final.
            self.final_url = ""
            self.truncated = True
        if not isinstance(self.pinned_ip, str):
            self.pinned_ip = ""
        else:
            try:
                self.pinned_ip = str(ipaddress.ip_address(
                    self.pinned_ip.strip()))
            except ValueError:
                # A fabricated pin is worse than no pin claim.
                if self.pinned_ip.strip():
                    self.truncated = True
                self.pinned_ip = ""

    @property
    def text(self) -> str:
        charset = "utf-8"
        headers = self.headers if isinstance(self.headers, dict) else {}
        ctype = headers.get("content-type", "")
        if not isinstance(ctype, str):
            ctype = ""
        ctype = ctype[:1000]
        for part in ctype.split(";")[1:]:
            part = part.strip()
            if part.lower().startswith("charset="):
                charset = part.split("=", 1)[1].strip().strip('"') \
                    or "utf-8"
        body = self.body if isinstance(
            self.body, (bytes, bytearray)) else b""
        if len(body) > DEFAULT_MAX_BYTES:
            # .text is a capped view; say so on the result
            # instead of presenting the prefix as the body.
            self.truncated = True
        body = bytes(body[:DEFAULT_MAX_BYTES])
        try:
            return body.decode(charset[:50], "replace")
        except (LookupError, UnicodeError):
            return body.decode("utf-8", "replace")


# ------------------------------------------------------------------ #
# Address validation
# ------------------------------------------------------------------ #

def _parse_numeric_ipv4(host: str):
    """Every IPv4 spelling inet_aton accepts (127.1, 2130706433,
    0x7f000001, 0177.0.0.1). IPv4Address or None."""
    host = (host or "").strip().lower().rstrip(".")
    if not host or ":" in host:
        return None
    parts = host.split(".")
    if len(parts) > 4:
        return None
    values = []
    for part in parts:
        if not part:
            return None
        try:
            if part.startswith("0x"):
                value = int(part, 16)
            elif len(part) > 1 and part.startswith("0") \
                    and part.isdigit():
                value = int(part, 8)
            elif part.isdigit():
                value = int(part, 10)
            else:
                return None
        except ValueError:
            return None
        values.append(value)
    if any(v > 255 for v in values[:-1]):
        return None
    if values[-1] >= (1 << (8 * (5 - len(values)))):
        return None
    addr = values[-1]
    for i, value in enumerate(values[:-1]):
        addr |= value << (24 - 8 * i)
    return ipaddress.IPv4Address(addr)


def _numeric_looking(host: str) -> bool:
    parts = host.rstrip(".").split(".")
    return bool(parts) and all(
        p and (p.isdigit() or p.startswith("0x")) for p in parts)


def _embedded_ipv4(ip):
    """Unwrap transition forms that embed an IPv4 address, so the
    embedded address is what gets judged: v4-mapped, 6to4, Teredo,
    and the NAT64 well-known prefix 64:ff9b::/96."""
    if not isinstance(ip, ipaddress.IPv6Address):
        return None
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]
    if ip in ipaddress.ip_network("64:ff9b::/96"):
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if ip in ipaddress.ip_network("::ffff:0:0:0/96") or (
            ip in ipaddress.ip_network("::/96")
            and int(ip) > 1):
        # IPv4-translated / v4-compatible forms embed the
        # address ipaddress judges "global" by spelling.
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def _ip_refusal(ip, *, allow_loopback: bool) -> Optional[str]:
    embedded = _embedded_ipv4(ip)
    judged = embedded if embedded is not None else ip
    if allow_loopback and judged.is_loopback:
        return None
    if isinstance(judged, ipaddress.IPv6Address) and judged in \
            ipaddress.ip_network("fec0::/10"):
        return f"site-local address {ip}"
    if isinstance(judged, ipaddress.IPv6Address) and (
            judged in ipaddress.ip_network("5f00::/16")
            or judged in ipaddress.ip_network("3fff::/20")):
        # SRv6 SIDs and documentation space: ipaddress judges
        # both "global" by spelling, neither is a public host.
        return f"special-use address {ip}"
    if judged.is_global:
        return None
    kind = ("loopback" if judged.is_loopback else
            "link-local/metadata" if judged.is_link_local else
            "private" if judged.is_private else
            "multicast" if judged.is_multicast else
            "reserved/unspecified")
    return f"{kind} address {ip}"


def _literal_ip(host: str):
    ip = _parse_numeric_ipv4(host)
    if ip is not None:
        return ip
    try:
        return ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return None


def _bounded_infos(infos):
    """Resolver answer as a list of at most 64 entries, or None.

    Truncating a longer answer would ignore a private address
    past the cap (fabricated-clean), and materialising an
    unbounded iterable is a memory DoS, so >64 refuses and the
    iterable is only ever pulled 65 deep. A string/bytes/dict
    answer is malformed, never iterated per character/key.
    """
    if isinstance(infos, (str, bytes, dict)) or infos is None:
        return None
    try:
        iterator = iter(infos)
    except TypeError:
        return None
    out = []
    try:
        for info in iterator:
            out.append(info)
            if len(out) > 64:
                return None
    except Exception:  # noqa: BLE001 - malformed resolver answer
        return None
    return out


def _sockaddr(info):
    """IP string from a getaddrinfo tuple, or None if malformed."""
    if not isinstance(info, (tuple, list)) or len(info) <= 4:
        return None
    sockaddr = info[4]
    if not isinstance(sockaddr, (tuple, list)) or not sockaddr:
        return None
    raw = sockaddr[0]
    if not isinstance(raw, str) or not raw or len(raw) > 100:
        return None
    return raw


def _host_labels_ok(host: str) -> bool:
    """DNS label shape: format/control characters, underscores,
    trailing hyphens and overlong labels are parser-confusion
    spellings a resolver/browser may map to a different host
    than the one validated here."""
    if not host or len(host) > 253 or ".." in host or \
            host.startswith((".", "-")):
        return False
    for label in host.split("."):
        if not label or len(label) > 63 \
                or label.startswith("-") \
                or label.endswith("-") \
                or any(unicodedata.category(c) == "Cf"
                       for c in label) \
                or not all(c.isalnum() or c == "-"
                           for c in label):
            return False
        try:
            label.encode("idna")
        except (UnicodeError, ValueError):
            return False
    return True


def resolve_validated(host: str, port: int, *,
                      resolver: Optional[Callable] = None,
                      allow_loopback: bool = False
                      ) -> Tuple[str, ...]:
    """Resolve ``host`` once; return validated IP strings to pin.

    Raises SSRFRefusal if the host is a blocked name, a literal
    non-global address, resolves to ANY non-global address, or
    does not resolve at all (fail closed). ``allow_loopback`` is a
    hermetic-test gate: it permits loopback literals/localhost
    only, never private/metadata addresses.
    """
    allow_loopback = allow_loopback is True
    if isinstance(port, bool) or not isinstance(port, int) \
            or not 1 <= port <= 65535:
        raise SSRFRefusal("URL port invalid")
    if not isinstance(host, str) or len(host) > 253:
        raise SSRFRefusal("URL host invalid or too long")
    host = host.strip().lower().rstrip(".")
    if not host:
        raise SSRFRefusal("URL has no host")
    if any(ord(c) < 33 or ord(c) == 127 for c in host) \
            or "%" in host \
            or any(c in host for c in "@/\\#?[]") \
            or ".." in host or host.startswith((".", "-")):
        raise SSRFRefusal("URL host invalid")
    if ":" not in host and _literal_ip(host) is None \
            and not _host_labels_ok(host):
        raise SSRFRefusal("URL host invalid")
    if host in _BLOCKED_HOSTS or host.endswith(
            _BLOCKED_HOST_SUFFIXES):
        raise SSRFRefusal(
            f"refusing metadata/intranet host {host[:100]} (SSRF guard)")
    is_localhost = host == "localhost" or host.endswith(".localhost")
    literal = _literal_ip(host)
    if literal is None and _numeric_looking(host):
        raise SSRFRefusal(
            f"refusing malformed numeric host {host[:100]} (SSRF guard)")
    if is_localhost:
        if not allow_loopback:
            raise SSRFRefusal(
                "refusing localhost/loopback target (SSRF guard)")
        return ("127.0.0.1",)
    if literal is not None:
        refusal = _ip_refusal(literal, allow_loopback=allow_loopback)
        if refusal:
            raise SSRFRefusal(
                f"refusing non-global target {host}: {refusal} "
                "(SSRF guard)")
        return (str(literal),)
    resolve = resolver or socket.getaddrinfo
    try:
        infos = resolve(host, port, proto=socket.IPPROTO_TCP)
    except Exception as exc:
        raise SSRFRefusal(
            f"cannot resolve {host} ({type(exc).__name__}); "
            "refusing to fetch unvalidated target") from exc
    ips: List[str] = []
    infos = _bounded_infos(infos)
    if infos is None:
        raise SSRFRefusal("resolver returned a malformed answer")
    for info in infos:
        sockaddr = _sockaddr(info)
        if sockaddr is None:
            raise SSRFRefusal(
                "resolver returned a malformed answer; refusing")
        raw = sockaddr.split("%")[0]
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            raise SSRFRefusal(
                f"resolver returned unparseable address {raw[:64]!r} "
                f"for {host}; refusing")
        refusal = _ip_refusal(ip, allow_loopback=allow_loopback)
        if refusal:
            # One bad address poisons the whole answer: a client
            # free to pick could be steered to the private one.
            raise SSRFRefusal(
                f"{host} resolves to {refusal}; refusing "
                "(DNS-rebinding SSRF guard)")
        if str(ip) not in ips:
            ips.append(str(ip))
    if not ips:
        raise SSRFRefusal(
            f"{host} resolved to no addresses; refusing")
    return tuple(ips)


def literal_ssrf_refusal(url: str) -> Optional[str]:
    """No-DNS refusal for a URL whose host is *itself* private,
    loopback, metadata, intranet-named or a malformed numeric
    spelling. For config-time validation (e.g. a saved cloud
    queue URL) where resolving at boot would block or fail
    offline; the actual fetch must still resolve+pin via
    pinned_fetch, which catches DNS answers pointing private.
    Returns the refusal reason or None."""
    try:
        parsed = _validate_url(url)
    except SSRFRefusal as exc:
        return (str(exc).strip()[:500]
                or "SSRF refusal (no detail)")
    host = (parsed.hostname or "").lower().rstrip(".")
    if "%" in host:
        # Percent-encoded host spellings (%31%32%37.0.0.1) are
        # parser-confusion shapes a browser may decode to a
        # loopback literal this check never saw.
        return "refusing percent-encoded host (SSRF guard)"
    if host in _BLOCKED_HOSTS or host.endswith(
            _BLOCKED_HOST_SUFFIXES) or host == "localhost" \
            or host.endswith(".localhost"):
        return f"refusing metadata/intranet host {host} (SSRF guard)"
    literal = _literal_ip(host)
    if literal is not None:
        refusal = _ip_refusal(literal, allow_loopback=False)
        return (f"refusing non-global target {host}: {refusal} "
                "(SSRF guard)") if refusal else None
    if _numeric_looking(host):
        return f"refusing malformed numeric host {host} (SSRF guard)"
    if ":" not in host and not _host_labels_ok(host):
        # The literal check must not read a malformed-label host
        # clean that resolve_validated would refuse.
        return "refusing malformed host labels (SSRF guard)"
    return None


def resolved_private_refusal(url: str, *,
                             resolver: Optional[Callable] = None
                             ) -> Optional[str]:
    """Browser-navigation pre-check: refuse only on a POSITIVE
    private/metadata resolution (or blocked/literal host).

    Chrome resolves DNS itself and cannot be pinned from here,
    and its resolver (DoH) may legitimately differ from the
    system one, so a system-DNS failure is not a refusal -- the
    navigation will fail or succeed on Chrome's own resolution.
    The remaining TOCTOU window (answer changes between this
    check and Chrome's lookup) is documented in the module
    docstring; server-side fetches use pinned_fetch instead and
    have no such window.
    """
    refusal = literal_ssrf_refusal(url)
    if refusal:
        return refusal
    parsed = _validate_url(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    resolve = resolver or socket.getaddrinfo
    try:
        infos = resolve(host, port, proto=socket.IPPROTO_TCP)
    except Exception as exc:  # noqa: BLE001 - see docstring
        # Not a refusal (Chrome/DoH decides), but typed in the
        # log: unknown resolution is not a clean resolution.
        logger.warning("SSRF pre-check resolver failed for %s: %s",
                       host[:100], exc_note(exc))
        return None
    infos = _bounded_infos(infos)
    if infos is None:
        return (f"{host[:100]} resolver returned a malformed "
                "or oversized answer; refusing navigation")
    if not infos:
        # Empty answer is unknown, not proof of a public host.
        return f"{host[:100]} resolved to no addresses; refusing"
    for info in infos:
        sockaddr = _sockaddr(info)
        if sockaddr is None:
            # A malformed answer is unknown, not proof the
            # host resolves publicly.
            return (f"{host[:100]} resolved to a malformed "
                    f"address; refusing navigation")
        try:
            ip = ipaddress.ip_address(sockaddr.split("%")[0])
        except ValueError:
            return f"{host} resolved to an unparseable address; refusing"
        refusal = _ip_refusal(ip, allow_loopback=False)
        if refusal:
            return (f"{host} resolves to {refusal}; refusing "
                    "navigation (DNS-rebinding SSRF guard)")
    return None


def _validate_url(url: str):
    if not isinstance(url, str) or not url.strip():
        raise SSRFRefusal("empty fetch target")
    if len(url) > 8192 or any(ord(c) < 32 or ord(c) == 127
                              for c in url) \
            or " " in url.strip() or "\\" in url:
        # Interior spaces/backslashes are browser-vs-parser
        # confusion shapes; a real target percent-encodes them.
        raise SSRFRefusal("fetch target too long or has control chars")
    parsed = urlparse(url.strip())
    if "@" in parsed.netloc:
        raise SSRFRefusal(
            "refusing URL with embedded credentials (SSRF guard)")
    if parsed.scheme.lower() not in ("http", "https"):
        raise SSRFRefusal(
            f"refusing {parsed.scheme or 'schemeless'}: target; "
            "http/https only")
    if parsed.username or parsed.password:
        raise SSRFRefusal(
            "refusing URL with embedded credentials (SSRF guard)")
    if not parsed.hostname:
        raise SSRFRefusal("URL has no host")
    try:
        port = parsed.port
    except ValueError as exc:
        raise SSRFRefusal(f"invalid port in URL: {exc_note(exc)}") from exc
    if port is not None and not (1 <= port <= 65535):
        raise SSRFRefusal("port out of range")
    return parsed


# ------------------------------------------------------------------ #
# Capped streaming body read
# ------------------------------------------------------------------ #

class _CappedDecoder:
    """Incremental content-decoding under a hard output cap.

    gzip/deflate are decoded with bounded ``max_length`` steps so
    one small compressed chunk can never expand into an unbounded
    allocation; identity passes through. Anything else (br, zstd)
    was never advertised and is refused rather than buffered.
    """

    def __init__(self, encoding: str, cap: int) -> None:
        if isinstance(cap, bool) or not isinstance(cap, int) \
                or not 0 < cap <= 100_000_000:
            raise ValueError("cap must be a bounded positive int")
        self.cap = cap
        self.out = bytearray()
        self.truncated = False
        if not isinstance(encoding, str):
            raise FetchError("content-encoding is not a string; refusing")
        enc = encoding.strip().lower()[:50]
        if enc in ("", "identity"):
            self._obj = None
        elif enc in ("gzip", "x-gzip"):
            self._obj = zlib.decompressobj(31)
        elif enc == "deflate":
            self._obj = zlib.decompressobj()
        else:
            raise FetchError(
                f"unsupported content-encoding {enc!r}; refusing "
                "to buffer it unbounded")

    def feed(self, chunk: bytes) -> bool:
        """Feed wire bytes; False when the cap is reached and the
        caller must stop reading (close the connection)."""
        if self.truncated:
            return False
        room = self.cap - len(self.out)
        if room <= 0:
            self.truncated = True
            return False
        if self._obj is None:
            if len(chunk) > room:
                self.out += chunk[:room]
                self.truncated = True
                return False
            self.out += chunk
            return len(self.out) < self.cap
        data = chunk
        while data:
            room = self.cap - len(self.out)
            if room <= 0:
                self.truncated = True
                return False
            try:
                piece = self._obj.decompress(data, room)
            except zlib.error as exc:
                raise FetchError(
                    f"corrupt compressed body: {exc_note(exc)}") from exc
            self.out += piece
            data = self._obj.unconsumed_tail
            if len(self.out) >= self.cap:
                # More may exist; we stop here regardless -- the
                # prefix is capped and the socket gets closed.
                self.truncated = True
                return False
            if not piece and not data:
                break
        return True

    def finish(self) -> bytes:
        if self._obj is not None and not self.truncated \
                and getattr(self._obj, "eof", None) is not True:
            # Truncated/corrupt compressed stream: a partial body
            # must never present as complete.
            raise FetchError("compressed body ended early; refusing "
                             "partial body as complete")
        if self._obj is not None and not self.truncated:
            room = self.cap - len(self.out)
            if room > 0:
                try:
                    self.out += self._obj.flush(room)
                except zlib.error as exc:
                    # A corrupt tail must not present a partial
                    # body as complete.
                    raise FetchError(
                        f"corrupt compressed body: {exc_note(exc)}"
                    ) from exc
        return bytes(self.out)


def read_capped_stream(chunks, *, encoding: str = "identity",
                       cap: int = DEFAULT_MAX_BYTES
                       ) -> Tuple[bytes, bool]:
    """Drain an iterable of wire chunks under wire+decoded caps.
    Returns (body_prefix, truncated). Stops pulling from the
    iterable as soon as either cap is hit."""
    if isinstance(chunks, (str, bytes, bytearray, dict)):
        raise FetchError("body chunks must be an iterable of bytes")
    decoder = _CappedDecoder(encoding, cap)
    wire = 0
    empty = 0
    iterator = iter(chunks)
    while True:
        try:
            chunk = next(iterator)
        except StopIteration:
            break
        except FetchError:
            raise
        except Exception as exc:  # noqa: BLE001 - typed failure
            raise FetchError(
                f"body stream failed: {exc_note(exc)}") from exc
        if not isinstance(chunk, (bytes, bytearray)):
            # A malformed chunk (0/False/"") is not EOF: a
            # partial body must never present as complete.
            raise FetchError("body chunk is not bytes")
        if not chunk:
            empty += 1
            if empty > 10000:
                raise FetchError(
                    "body stream made no progress; refusing")
            continue
        wire += len(chunk)
        if wire > cap:
            # Wire cap: feed only up to the cap, then stop. A
            # compressed stream bigger than the decoded cap is
            # not worth draining.
            keep = len(chunk) - (wire - cap)
            if keep > 0:
                decoder.feed(chunk[:keep])
            decoder.truncated = True
            break
        if not decoder.feed(chunk):
            if not decoder.truncated:
                # Exact-cap fill: the prefix is complete only if
                # nothing follows. Peek one more non-empty chunk
                # instead of reading a cut body as whole.
                peeked_empty = 0
                for _ in range(10001):
                    try:
                        more = next(iterator)
                    except StopIteration:
                        break
                    except FetchError:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        raise FetchError(
                            f"body stream failed: {exc_note(exc)}"
                        ) from exc
                    if not isinstance(more, (bytes, bytearray)):
                        raise FetchError("body chunk is not bytes")
                    if more:
                        decoder.truncated = True
                        break
                    peeked_empty += 1
                else:
                    # Peek budget exhausted on empty chunks with
                    # no EOF: the tail is unknown, not absent.
                    decoder.truncated = True
            break
    return decoder.finish(), decoder.truncated


def capped_read(stream, cap: int) -> bytes:
    """Chunked read of a file-like HTTP body under a hard cap.

    For the remaining API fetch sites (provider/router/queue
    responses) that do not go through pinned_fetch: memory stays
    bounded at ``cap`` and reading stops as soon as it is hit.
    Returns the capped prefix; JSON callers then fail parse on a
    truncated body instead of buffering an unbounded one.
    """
    if isinstance(cap, bool) or not isinstance(cap, int) \
            or not 0 < cap <= 100_000_000:
        raise ValueError("cap must be a bounded positive int")
    out = bytearray()
    while len(out) < cap:
        want = min(_CHUNK, cap - len(out))
        try:
            chunk = stream.read(want)
        except Exception as exc:  # noqa: BLE001 - typed failure
            raise FetchError(
                f"body read failed: {exc_note(exc)}") from exc
        if not isinstance(chunk, (bytes, bytearray)):
            raise FetchError("body chunk is not bytes")
        if not chunk:
            break
        # Pinned semantics: a stream returning more than asked
        # is sliced to the cap (the allocation already happened
        # inside the stream; the returned body stays bounded).
        out += chunk[:cap - len(out)]
    return bytes(out)


# ------------------------------------------------------------------ #
# Pinned fetch
# ------------------------------------------------------------------ #

def _host_header(host: str, port: int, scheme: str) -> str:
    shown = f"[{host}]" if ":" in host else host
    default = 443 if scheme == "https" else 80
    return shown if port == default else f"{shown}:{port}"


def _single_hop(method: str, url: str, headers: Dict[str, str],
                body: Optional[bytes], *, timeout: float,
                max_bytes: int, allow_loopback: bool,
                resolver, socket_factory, ssl_context_factory,
                deadline: float) -> FetchResult:
    parsed = _validate_url(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port or (443 if scheme == "https" else 80)
    ips = resolve_validated(host, port, resolver=resolver,
                            allow_loopback=allow_loopback)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query

    last_error: Optional[Exception] = None
    for ip in ips:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError("fetch deadline exceeded")
        sock = None
        request_sent = False
        try:
            connect = socket_factory or socket.create_connection
            sock = connect((ip, port),
                           timeout=min(timeout, remaining))
            # A factory socket may carry no timeout of its own;
            # the fetch deadline must still bound every recv.
            try:
                sock.settimeout(min(timeout, remaining))
            except Exception:  # noqa: BLE001 - best effort
                pass
            if scheme == "https":
                context = (ssl_context_factory()
                           if ssl_context_factory else
                           ssl.create_default_context())
                try:
                    context.set_alpn_protocols(["http/1.1"])
                except Exception as exc:  # noqa: BLE001 - ALPN optional
                    logger.warning("ALPN setup failed for %s: %s",
                                   host[:100], exc_note(exc))
                # SNI + certificate verification use the original
                # hostname, never the pinned IP.
                sock = context.wrap_socket(
                    sock, server_hostname=host.encode("idna")
                    .decode("ascii"))
            conn = http.client.HTTPConnection(
                host, port, timeout=min(timeout, remaining))
            conn.sock = sock
            send_headers = dict(headers)
            send_headers.setdefault(
                "Host", _host_header(
                    host.encode("idna").decode("ascii")
                    if ":" not in host else host, port, scheme))
            send_headers["Accept-Encoding"] = "identity"
            send_headers["Connection"] = "close"
            if body is not None:
                send_headers.setdefault(
                    "Content-Length", str(len(body)))
            request_sent = True
            conn.request(method, path, body=body,
                         headers=send_headers)
            resp = conn.getresponse()
            if isinstance(resp.status, bool) or not isinstance(
                    resp.status, int) or not 100 <= resp.status <= 599:
                raise FetchError(
                    "response status is not a real HTTP status; "
                    "refusing")
            raw_headers = resp.getheaders()
            if not isinstance(raw_headers, (list, tuple)) \
                    or len(raw_headers) > 100:
                raise FetchError(
                    "response headers oversized; refusing to "
                    "guess which ones matter")
            resp_headers = {}
            header_truncated = False
            for k, v in raw_headers:
                if not isinstance(k, str) or not isinstance(v, str):
                    raise FetchError(
                        "malformed response header; refusing")
                key = k.lower()
                if key in ("location", "content-encoding",
                           "content-length", "content-type") and (
                        len(str(v)) > 8192 or len(key) > 100):
                    # A truncated Location/Content-Length is a
                    # different instruction than the server sent.
                    raise FetchError(
                        f"oversized {key} response header; refusing")
                key = key[:100]
                if key in resp_headers and key in (
                        "location", "content-encoding",
                        "content-length", "content-type"):
                    raise FetchError(
                        f"duplicate {key} response header; refusing")
                if key in resp_headers or len(v) > 8192 \
                        or len(k) > 100:
                    # Dropped duplicate / truncated value: the
                    # header set is partial, flag it as such.
                    header_truncated = True
                resp_headers[key] = v[:8192]

            def wire_chunks(resp=resp):
                while True:
                    if time.monotonic() > deadline:
                        raise FetchError(
                            "fetch deadline exceeded "
                            "(slow body)")
                    chunk = resp.read(_CHUNK)
                    if not chunk:
                        return
                    yield chunk

            data, truncated = read_capped_stream(
                wire_chunks(),
                encoding=resp_headers.get("content-encoding",
                                          "identity"),
                cap=max_bytes)
            remaining = getattr(resp, "length", None)
            if not truncated and method != "HEAD" and isinstance(
                    remaining, int) and not isinstance(
                    remaining, bool) and remaining > 0:
                # Content-Length promised more wire bytes than
                # arrived before close: a partial body must
                # never present as complete (chunked already
                # raises IncompleteRead; length-framed did not).
                raise FetchError(
                    "response body ended early "
                    f"({remaining} bytes missing); refusing "
                    "partial body as complete")
            return FetchResult(
                status=resp.status, headers=resp_headers,
                body=data, final_url=url,
                truncated=truncated or header_truncated,
                pinned_ip=ip)
        except SSRFRefusal:
            raise
        except Exception as exc:
            if request_sent:
                # The request may have landed: retrying on
                # the next IP could duplicate a POST/send.
                raise FetchError(
                    f"fetch outcome unknown after request "
                    f"sent to {host[:100]} ({exc_note(exc)}); "
                    f"not retrying on another address"
                ) from exc
            last_error = exc  # connect-phase: try next IP
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception as exc:  # noqa: BLE001 - cleanup
                    logger.warning("socket close failed for %s: %s",
                                   host[:100], exc_note(exc))
    raise FetchError(
        f"connect to {host[:100]} failed: {exc_note(last_error)}")


def pinned_fetch(method: str, url: str, *,
                 headers: Optional[Dict[str, str]] = None,
                 data: Optional[dict] = None,
                 params: Optional[dict] = None,
                 body: Optional[bytes] = None,
                 timeout: float = 10.0,
                 max_bytes: int = DEFAULT_MAX_BYTES,
                 allow_loopback: bool = False,
                 resolver: Optional[Callable] = None,
                 socket_factory: Optional[Callable] = None,
                 ssl_context_factory: Optional[Callable] = None,
                 max_redirects: int = MAX_REDIRECTS
                 ) -> FetchResult:
    """Fetch ``url`` with resolve+validate+pin on every hop.

    ``data`` is form-encoded (POST), ``params`` query-encoded.
    Raises SSRFRefusal before connecting to a refused target and
    FetchError on transport failure; callers degrade gracefully.
    """
    if not isinstance(url, str):
        raise ValueError("url must be a string")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) \
            or not 0 < max_bytes <= 100_000_000:
        raise ValueError("max_bytes must be a bounded positive int")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) \
            or (isinstance(timeout, float)
                and not math.isfinite(timeout)) \
            or not 0 < timeout <= 300:
        raise ValueError("timeout must be finite and bounded")
    timeout = float(timeout)
    if isinstance(max_redirects, bool) or not isinstance(
            max_redirects, int) or not 0 <= max_redirects <= 10:
        raise ValueError("max_redirects must be a bounded int")
    if not isinstance(method, str) or method.upper() not in (
            "GET", "HEAD", "POST", "PUT", "PATCH", "DELETE",
            "OPTIONS"):
        # CONNECT/TRACE and invented verbs are tunnel/echo
        # shapes, not fetches this guard can reason about.
        raise ValueError("method must be a plain HTTP verb")
    method = method.upper()
    allow_loopback = allow_loopback is True
    if headers is not None and not isinstance(headers, dict):
        raise ValueError("headers must be a dict")
    if headers is not None and len(headers) > 50:
        raise ValueError("too many request headers")
    send_headers = {}
    seen_headers = set()
    for key, value in (headers or {}).items():
        if not isinstance(key, str) or not isinstance(value, str) \
                or not re.fullmatch(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,100}",
                                    key) \
                or len(value) > 8192 \
                or any(ord(c) < 32 or ord(c) == 127
                       or ord(c) > 255 for c in value) \
                or key.lower() in seen_headers \
                or key.lower() in ("host", "content-length",
                                   "transfer-encoding",
                                   "connection", "accept-encoding"):
            # Host/Content-Length/Transfer-Encoding are computed
            # from the validated URL/body here; a caller-supplied
            # copy is vhost confusion or request smuggling.
            raise ValueError("invalid request header")
        seen_headers.add(key.lower())
        send_headers[key] = value
    if body is not None and (not isinstance(body, (bytes, bytearray))
                             or len(body) > 10_000_000):
        raise ValueError("body must be bounded bytes")
    for mapping in (data, params):
        if mapping is not None and (not isinstance(mapping, dict)
                                    or len(mapping) > 200):
            raise ValueError("data/params must be bounded dicts")
        if mapping:
            total = 0
            for k, v in mapping.items():
                if not isinstance(k, str) or len(k) > 1000 or \
                        any(0xD800 <= ord(c) <= 0xDFFF for c in k) or \
                        not isinstance(v, (str, int, float)) \
                        or isinstance(v, bool) \
                        or (isinstance(v, float)
                            and not math.isfinite(v)) \
                        or (isinstance(v, int)
                            and not -10 ** 18 <= v <= 10 ** 18) \
                        or (isinstance(v, str)
                            and any(0xD800 <= ord(c) <= 0xDFFF
                                    for c in v)):
                    raise ValueError(
                        "data/params values must be plain scalars")
                total += len(k) + len(str(v))
                if total > 100000:
                    raise ValueError("data/params too large")
    if data is not None and body is not None:
        raise ValueError("pass data or body, not both")
    if params:
        _validate_url(url)
        base = url.split("#", 1)[0]
        sep = "&" if urlparse(base).query else "?"
        url = base + sep + urlencode(params)
    if data is not None:
        body = urlencode(data).encode("utf-8")
        if len(body) > 10_000_000:
            raise ValueError("body must be bounded bytes")
        send_headers.setdefault(
            "Content-Type", "application/x-www-form-urlencoded")
    deadline = time.monotonic() + max(timeout, 0.1) * (
        max_redirects + 1)
    current_url = url
    current_method = method
    current_body = body
    for hop in range(max_redirects + 1):
        result = _single_hop(
            current_method, current_url, send_headers,
            current_body, timeout=timeout, max_bytes=max_bytes,
            allow_loopback=allow_loopback, resolver=resolver,
            socket_factory=socket_factory,
            ssl_context_factory=ssl_context_factory,
            deadline=deadline)
        if result.status not in _REDIRECT_STATUSES:
            result.final_url = current_url
            return result
        location = result.headers.get("location", "")
        if isinstance(location, str) and len(location) > 8192:
            raise FetchError("oversized redirect location; refusing")
        location = location.strip() if isinstance(
            location, str) else ""
        if not location:
            result.final_url = current_url
            return result
        if hop >= max_redirects:
            raise FetchError(
                f"too many redirects (>{max_redirects})")
        next_url = urljoin(current_url, location)
        next_parsed = _validate_url(next_url)
        if urlparse(current_url).scheme == "https" and \
                next_parsed.scheme.lower() == "http":
            raise SSRFRefusal(
                "refusing https->http redirect downgrade")
        _cur = urlparse(current_url)
        if ((next_parsed.hostname or "").lower(),
                next_parsed.port, next_parsed.scheme.lower()) != \
                ((_cur.hostname or "").lower(), _cur.port,
                 _cur.scheme.lower()):
            if current_body:
                # A 307/308 (or non-POST 301/302) would replay
                # the request body -- form credentials included --
                # to a different origin. Refuse, never forward.
                raise FetchError(
                    "refusing cross-host redirect with a request body")
            send_headers = {
                k: v for k, v in send_headers.items()
                if not _is_sensitive_header(k)}
        if result.status == 303 or (
                result.status in (301, 302)
                and current_method == "POST"):
            current_method = "GET"
            current_body = None
            send_headers = {
                k: v for k, v in send_headers.items()
                if k.lower() not in ("content-length",
                                     "content-type")}
        current_url = next_url
    raise FetchError("redirect loop")  # pragma: no cover
