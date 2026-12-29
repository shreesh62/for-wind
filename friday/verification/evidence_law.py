"""Evidence Law — makes false completion architecturally impossible.

THE CORE GUARANTEE (M0):
A requirement may be marked satisfied ONLY when a matching evidence artifact
exists. Generated text can satisfy a "produce content" requirement, but it can
NEVER satisfy a "gather / research / deliver" requirement. If there is no
evidence, the requirement is UNMET — no exceptions, no heuristics that paper
over missing work.

This replaces the previous heuristic verification in operator.py that marked
research/information requirements satisfied whenever ANY content was generated
(the false-positive engine identified in the Truth Report).

Design:
- RequirementKind classifies what a requirement actually demands.
- EvidenceArtifact is concrete proof that the demand was met.
- ExecutionEvidence is the bundle of artifacts produced by an execution.
- EvidenceVerifier maps each requirement to the evidence it requires and
  satisfies it ONLY if that specific evidence exists.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional


# --- Hard verification (M23: strong, non-fabricable evidence) -----------------
# Unfilled template/placeholder tokens that must NEVER count as real evidence or
# be acted upon (e.g. "<<topic>>", "<extracted URL>", "{{query}}", "[topic]").
# Structured tokens only (angle/brace/bracket wrappers) + a few unambiguous
# placeholder phrases — deliberately NOT natural-language words like "topic", so
# real queries are never misclassified. Detected only on SHORT identifier strings.
_PLACEHOLDER_RE = re.compile(
    r"<<.*?>>|\{\{.*?\}\}|<[a-zA-Z][^>]{0,60}>|^\[[^\]]{1,60}\]$|^\{[^}]{1,60}\}$"
)
_PLACEHOLDER_PHRASES = (
    "extracted url", "the url of", "placeholder", "insert url", "insert the",
    "<topic>", "<url>", "<query>", "todo:",
)


def looks_like_placeholder(text: Optional[str]) -> bool:
    """True if ``text`` is an unfilled template/placeholder (never real evidence).

    Applies only to SHORT identifier-like strings (targets, URLs, nav details) so
    genuine long page text or documents are never misclassified.
    """
    if not isinstance(text, str) or not text:
        return False
    t = text.strip()
    if not t:
        return False
    # Padding a placeholder past a length cap must not make it real:
    # scan the head (where a template token lives) at any length.
    head = t[:512]
    if _PLACEHOLDER_RE.search(head):
        return True
    tl = head.lower()
    return any(p in tl for p in _PLACEHOLDER_PHRASES)


def _looks_like_url(text: Optional[str]) -> bool:
    """True if ``text`` is a concrete URL (http/https/file), not a placeholder."""
    if not isinstance(text, str) or not text:
        return False
    t = text.strip().lower()
    if looks_like_placeholder(t):
        return False
    for scheme in ("http://", "https://", "file://"):
        if t.startswith(scheme):
            rest = t[len(scheme):].strip("/")
            # A bare scheme ("https://") names no host or path and
            # proves nothing was opened. Whitespace/control/
            # backslash spellings parse differently in browsers.
            if not rest or any(
                    ord(c) <= 32 or ord(c) == 127 for c in t) \
                    or "\\" in t:
                return False
            if scheme == "file://":
                return True
            # A private/loopback/credential-bearing URL is not
            # a public source that was read.
            import ipaddress
            from urllib.parse import urlsplit
            try:
                parts = urlsplit(t)
                port = parts.port
            except ValueError:
                return False
            host = (parts.hostname or "").lower().rstrip(".")
            if not host or parts.username or parts.password \
                    or "@" in parts.netloc or port == 0 \
                    or "%" in host or not host.isascii() \
                    or "_" in host:
                return False
            if host == "localhost" or host == "home.arpa" \
                    or host == "metadata.google.com" \
                    or host.endswith(
                        (".localhost", ".local", ".internal",
                         ".home.arpa", ".lan", ".home", ".corp",
                         ".intranet", ".private",
                         ".localdomain")):
                return False
            # Embedded non-global IPv4 quads in wildcard-DNS
            # names (127.0.0.1.nip.io, 10-0-0-1.sslip.io).
            _labels = host.split(".")
            for _i in range(len(_labels) - 3):
                _quad = _labels[_i:_i + 4]
                if all(part.isdigit() and len(part) <= 3
                       for part in _quad):
                    try:
                        if not ipaddress.IPv4Address(
                                ".".join(_quad)).is_global:
                            return False
                    except ValueError:
                        return False
            for _label in _labels:
                _dashed = _label.split("-")
                if len(_dashed) == 4 and all(
                        part.isdigit() and len(part) <= 3
                        for part in _dashed):
                    try:
                        if not ipaddress.IPv4Address(
                                ".".join(_dashed)).is_global:
                            return False
                    except ValueError:
                        return False
            try:
                ip = ipaddress.ip_address(host)
            except ValueError:
                ip = None
            if ip is not None:
                if not ip.is_global:
                    return False
                if isinstance(ip, ipaddress.IPv6Address) and (
                        ip in ipaddress.ip_network(
                            "64:ff9b::/96")
                        or ip in ipaddress.ip_network(
                            "::ffff:0:0:0/96")
                        or int(ip) >> 32 == 0):
                    return ipaddress.IPv4Address(
                        int(ip) & 0xFFFFFFFF).is_global
                if isinstance(ip, ipaddress.IPv6Address) and any(
                        ip in ipaddress.ip_network(_special)
                        for _special in ("5f00::/16", "3fff::/20",
                                         "fec0::/10")):
                    return False
                return True
            labels = host.split(".")
            # A public source is a well-formed FQDN: empty or
            # hyphen-edge labels and numeric TLDs are not one,
            # and encoded-IP spellings are not names.
            if len(labels) < 2 or len(host) > 253 \
                    or labels[-1].isdigit() or all(
                        label.isdigit()
                        or label.lower().startswith("0x")
                        for label in labels):
                return False
            return all(
                1 <= len(label) <= 63
                and not label.startswith("-")
                and not label.endswith("-")
                and all(c.isalnum() or c == "-" for c in label)
                for label in labels)
    return False


def _clean_evidence_text(value, limit=500):
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value)[:limit]
    except Exception:
        return "[withheld]"


class RequirementKind(str, Enum):
    """What a requirement actually demands to be considered complete."""

    GATHER = "gather"           # Real information must be collected from sources
    PRODUCE = "produce"         # Content must be synthesized/generated
    FILE = "file"               # A file/document must exist on disk
    NAVIGATE = "navigate"       # An environment must be reached (page/app open)
    DELIVER = "deliver"         # Something must be sent/delivered + confirmed
    GENERIC = "generic"         # Catch-all: some real activity must have occurred


class EvidenceKind(str, Enum):
    """Types of concrete evidence the system can collect."""

    GATHERED_INFO = "gathered_info"     # Real text read from a source/page
    SOURCE_URL = "source_url"           # A URL that was actually opened/read
    GENERATED_CONTENT = "generated_content"  # Synthesized text
    FILE_ARTIFACT = "file_artifact"     # A file on disk with byte size > 0
    NAVIGATION = "navigation"           # A confirmed navigation/open
    DELIVERY_CONFIRMATION = "delivery_confirmation"  # Observed "sent" state
    SCREENSHOT = "screenshot"           # A real screenshot file on disk (visual proof)


@dataclass
class EvidenceArtifact:
    """Concrete proof that some work actually happened."""

    kind: EvidenceKind
    detail: str = ""            # human-readable (e.g. filename, URL, snippet)
    value: int = 0              # numeric proof (e.g. byte size, char count)
    source: str = ""            # where it came from (URL, adapter, tool)

    @property
    def is_real(self) -> bool:
        """An artifact is real only if it carries non-trivial, non-placeholder proof.

        HARD verification (M23):
        - files/screenshots: real bytes on disk (> 0).
        - gathered/generated text: at least a minimum substance (no 1-char "reads").
        - source URLs: a concrete http(s) URL, never a placeholder.
        - navigation/delivery: a non-empty, non-placeholder detail.
        """
        detail = self.detail.strip() if isinstance(
            self.detail, str) else ""
        # Unknown kind is never real evidence (it used to fall
        # through to the navigation/delivery detail check).
        if not isinstance(self.kind, EvidenceKind):
            return False
        if self.kind in (EvidenceKind.FILE_ARTIFACT, EvidenceKind.GATHERED_INFO,
                         EvidenceKind.GENERATED_CONTENT, EvidenceKind.SCREENSHOT):
            # A bare number with no detail (no path, no text) is a
            # claim, not evidence; gathered/generated text needs
            # more than a single character of substance.
            minimum = 2 if self.kind in (
                EvidenceKind.GATHERED_INFO,
                EvidenceKind.GENERATED_CONTENT) else 1
            return bool(detail) and not looks_like_placeholder(detail) \
                and isinstance(self.value, int) and not isinstance(
                self.value, bool) and minimum <= self.value <= 10 ** 12
        if self.kind == EvidenceKind.SOURCE_URL:
            # A source must be a concrete URL that was actually opened/read —
            # never a bare host, a description, or a placeholder.
            return _looks_like_url(detail)
        # NAVIGATION / DELIVERY_CONFIRMATION: non-empty,
        # non-placeholder, and not an explicit negative:
        # "not sent" / "failed to open" is evidence of the
        # opposite outcome, never proof it happened.
        if not detail or looks_like_placeholder(detail):
            return False
        low = " " + re.sub(r"[^a-z0-9]+", " ",
                           detail.lower()).strip() + " "
        if any(marker in low for marker in (
                " not sent ", " not delivered ", " not opened ",
                " not navigated ", " failed ", " failure ",
                " error ", " undelivered ", " unsent ",
                " no confirmation ", " unconfirmed ",
                " not confirmed ", " blocked ", " denied ",
                " timeout ", " timed out ", " cancelled ",
                " canceled ", " unknown ", " unverified ")):
            return False
        return True


@dataclass
class ExecutionEvidence:
    """All evidence artifacts produced by one execution.

    The executor populates this from REAL outcomes only:
    - gathered_info: text actually read from pages/sources
    - source_urls: URLs actually opened and read
    - generated_content: synthesized text
    - files: real files on disk (with verified byte size)
    - navigations: confirmed navigations
    - delivery_confirmations: observed send/sent state
    """

    artifacts: List[EvidenceArtifact] = field(default_factory=list)

    MAX_ARTIFACTS = 1000

    def __post_init__(self) -> None:
        artifacts = self.artifacts if isinstance(
            self.artifacts, (list, tuple)) else []
        self.artifacts = list(artifacts)[:self.MAX_ARTIFACTS]

    def add(self, artifact: EvidenceArtifact) -> None:
        if not isinstance(artifact, EvidenceArtifact):
            return
        if len(self.artifacts) >= self.MAX_ARTIFACTS:
            return
        # Bound stored detail/source: evidence is logged/reported.
        artifact.detail = _clean_evidence_text(artifact.detail)
        artifact.source = _clean_evidence_text(artifact.source)
        self.artifacts.append(artifact)

    def of_kind(self, kind: EvidenceKind) -> List[EvidenceArtifact]:
        artifacts = self.artifacts if isinstance(
            self.artifacts, (list, tuple)) else []
        return [a for a in list(artifacts)[:1000]
                if getattr(a, "kind", None) is kind
                and getattr(a, "is_real", None) is True]

    def has(self, kind: EvidenceKind) -> bool:
        return len(self.of_kind(kind)) > 0

    # -- Convenience builders (used by the executor) --

    def add_gathered_info(self, text: str, source: str = "") -> None:
        if isinstance(text, str) and text.strip():
            self.add(EvidenceArtifact(
                kind=EvidenceKind.GATHERED_INFO,
                detail=text[:120],
                value=len(text),
                source=source,
            ))

    def add_source_url(self, url: str) -> None:
        if isinstance(url, str) and url.strip():
            self.add(EvidenceArtifact(
                kind=EvidenceKind.SOURCE_URL, detail=url, source=url,
            ))

    def add_generated_content(self, text: str) -> None:
        if isinstance(text, str) and text.strip():
            self.add(EvidenceArtifact(
                kind=EvidenceKind.GENERATED_CONTENT,
                detail=text[:120], value=len(text),
            ))

    def add_file(self, path: str, size: int) -> None:
        self.add(EvidenceArtifact(
            kind=EvidenceKind.FILE_ARTIFACT, detail=path, value=size, source=path,
        ))

    def add_navigation(self, where: str) -> None:
        if isinstance(where, str) and where.strip():
            self.add(EvidenceArtifact(
                kind=EvidenceKind.NAVIGATION, detail=where, source=where,
            ))

    def add_delivery_confirmation(self, detail: str) -> None:
        if isinstance(detail, str) and detail.strip():
            self.add(EvidenceArtifact(
                kind=EvidenceKind.DELIVERY_CONFIRMATION, detail=detail,
            ))

    def add_screenshot(self, path: str, size: int, label: str = "") -> None:
        """Record a screenshot file as visual evidence (size > 0 = real)."""
        if isinstance(size, int) and not isinstance(size, bool) \
                and size > 0:
            self.add(EvidenceArtifact(
                kind=EvidenceKind.SCREENSHOT,
                detail=label or path, value=size, source=path,
            ))


def classify_requirement(description: str) -> RequirementKind:
    """Classify a requirement by what it actually demands.

    Order matters: DELIVER and GATHER are checked before PRODUCE because
    "send the report" and "research X" must NOT be satisfiable by mere
    content generation.
    """
    # Scan beyond a short prefix: a delivery/gather keyword buried
    # after padding must not downgrade the requirement to GENERIC.
    # Overlong descriptions fail closed as DELIVER (highest scrutiny).
    if isinstance(description, str) and len(description) > 1000000:
        return RequirementKind.DELIVER
    d = description.lower() if isinstance(description, str) else ""
    # Fold homoglyphs / zero-width chars so "s\u0435nd" cannot
    # downgrade a delivery requirement to GENERIC.
    import unicodedata as _ud
    _conf = {"\u0430": "a", "\u0435": "e", "\u043e": "o",
             "\u0440": "p", "\u0441": "c", "\u0445": "x",
             "\u0456": "i", "\u0458": "j", "\u04bb": "h",
             "\u0455": "s", "\u0442": "t", "\u043c": "m",
             "\u043d": "h", "\u043a": "k", "\u0432": "b"}
    d = "".join(_conf.get(ch, ch) for ch in _ud.normalize("NFKC", d)
                if _ud.category(ch) != "Cf")

    # Delivery — highest scrutiny (real side effect + confirmation)
    if any(kw in d for kw in ["deliver", "email", "send", "sent",
                              "recipient", "share with", "pay ",
                              "payment", "checkout", "purchase",
                              "transfer money", "post ", "publish",
                              "delete", "wipe", "uninstall"]) \
            or re.search(r"\bmessage\b", d):
        # Consequential commits (pay/post/delete) need a
        # delivery-grade confirmation, never any-artifact
        # GENERIC activity.
        return RequirementKind.DELIVER

    # Gather / research — must come from real sources, NOT generation
    if any(kw in d for kw in ["gather", "research", "source", "find ",
                              "search", "collect", "look up", "information about",
                              "data must", "facts must", "evidence"]):
        return RequirementKind.GATHER

    # File / document artifact
    if any(kw in d for kw in ["document", "save", "saved", ".docx",
                              ".txt", ".md", ".pdf", "stored to disk"]) \
            or re.search(r"\bfiles?\b", d):
        return RequirementKind.FILE

    # Produce / synthesize content
    if any(kw in d for kw in ["synthes", "content", "report", "summary",
                              "paper", "written", "write", "generate", "compose",
                              "draft", "compare", "comparison", "extract"]):
        return RequirementKind.PRODUCE

    # Navigation / reaching an environment
    if any(kw in d for kw in ["navigat", "open", "access", "page", "visit",
                              "go to", "launch"]):
        return RequirementKind.NAVIGATE

    # Interaction / UI operations (click, type, submit, login) — require evidence
    # that the specific action was taken, not just that the page was reached
    if any(kw in d for kw in ["click", "press", "tap", "type", "enter",
                              "log in", "login", "sign in", "log out", "logout",
                              "submit", "select", "toggle", "check", "uncheck"]):
        return RequirementKind.NAVIGATE  # needs confirmed navigation/interaction evidence

    return RequirementKind.GENERIC


@dataclass
class RequirementVerdict:
    """Result of verifying one requirement against evidence."""

    description: str
    kind: RequirementKind
    satisfied: bool
    evidence_detail: str = ""
    reason: str = ""            # why UNMET, if unmet

    def __post_init__(self) -> None:
        # Satisfied beside a failure reason (or an unknown
        # requirement kind) is contradictory, never satisfied.
        self.satisfied = self.satisfied is True \
            and isinstance(self.kind, RequirementKind) \
            and not (isinstance(self.reason, str)
                     and self.reason.strip())
        self.description = _clean_evidence_text(self.description)
        try:
            from friday.secrets_text import redact
            self.evidence_detail = redact(
                self.evidence_detail if isinstance(
                    self.evidence_detail, str) else "")[:500]
            self.reason = redact(
                self.reason if isinstance(self.reason, str) else "")[:500]
        except Exception:  # noqa: BLE001
            self.evidence_detail = "[withheld]"
            self.reason = "[withheld]"


class EvidenceVerifier:
    """Verifies requirements against execution evidence using the Evidence Law.

    The Law: a requirement is satisfied ONLY by an evidence artifact whose
    kind matches the requirement's demand. No artifact ⇒ UNMET.
    """

    def verify_one(
        self, description: str, evidence: ExecutionEvidence
    ) -> RequirementVerdict:
        kind = classify_requirement(description)
        if not isinstance(evidence, ExecutionEvidence):
            return RequirementVerdict(
                description, kind, False,
                reason="evidence bundle unknown or malformed")

        if kind == RequirementKind.GATHER:
            arts = evidence.of_kind(EvidenceKind.GATHERED_INFO)
            srcs = evidence.of_kind(EvidenceKind.SOURCE_URL)
            if arts and srcs:
                # Duplicate reads/sources are one piece of
                # evidence, however often recorded or spelled.
                _reads = {a.detail.strip().lower()
                          for a in arts}
                _srcs = set()
                for a in srcs:
                    _u = a.detail.strip().lower()
                    _u = _u.split("#", 1)[0].rstrip("/")
                    _srcs.add(_u)
                detail = (f"{len(_reads)} real read(s), "
                          f"{len(_srcs)} source URL(s)")
                return RequirementVerdict(description, kind, True, detail)
            if arts and not srcs:
                return RequirementVerdict(
                    description, kind, False,
                    reason="Gathered text with zero source URLs "
                           "does not satisfy a research "
                           "requirement")
            return RequirementVerdict(
                description, kind, False,
                reason="No information was actually gathered from any source "
                       "(generated text does NOT satisfy a research requirement)",
            )

        if kind == RequirementKind.PRODUCE:
            arts = evidence.of_kind(EvidenceKind.GENERATED_CONTENT)
            if arts:
                return RequirementVerdict(
                    description, kind, True,
                    f"Content produced ({arts[0].value} chars)")
            return RequirementVerdict(
                description, kind, False, reason="No content was produced")

        if kind == RequirementKind.FILE:
            arts = evidence.of_kind(EvidenceKind.FILE_ARTIFACT)
            if arts:
                return RequirementVerdict(
                    description, kind, True,
                    f"File: {arts[0].detail} ({arts[0].value} bytes)")
            return RequirementVerdict(
                description, kind, False,
                reason="No file artifact exists on disk")

        if kind == RequirementKind.NAVIGATE:
            arts = evidence.of_kind(EvidenceKind.NAVIGATION)
            if arts:
                return RequirementVerdict(
                    description, kind, True, f"Navigated: {arts[0].detail}")
            return RequirementVerdict(
                description, kind, False,
                reason="No confirmed navigation occurred")

        if kind == RequirementKind.DELIVER:
            arts = evidence.of_kind(EvidenceKind.DELIVERY_CONFIRMATION)
            if arts:
                return RequirementVerdict(
                    description, kind, True, f"Delivered: {arts[0].detail}")
            return RequirementVerdict(
                description, kind, False,
                reason="Delivery not confirmed (no observed 'sent' state). "
                       "Send is gated and requires verified interaction")

        # GENERIC — any real artifact counts as activity
        artifacts = getattr(evidence, "artifacts", [])
        if isinstance(artifacts, (list, tuple)) and artifacts and any(
                getattr(a, "is_real", None) is True
                for a in list(artifacts)[:1000]):
            return RequirementVerdict(
                description, kind, True, "Real activity evidence present")
        return RequirementVerdict(
            description, kind, False, reason="No evidence of any real activity")
