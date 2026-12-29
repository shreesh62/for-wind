"""Core perception types used across the perception layer."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Tuple


_MAX_TEXT = 4000
_SECRET_KEYS = ("password", "passwd", "secret", "token", "api_key",
                "apikey", "credential", "otp", "cvv", "pin",
                "passphrase", "passcode", "pwd", "auth", "session",
                "cookie", "private", "bearer", "signingkey",
                "accesskey", "masterkey", "sshkey", "clientsecret",
                "seed", "mnemonic", "ssn", "iban", "passport",
                "jwt", "verificationcode", "recoverycode",
                "passkey", "csrf", "xsrf", "dateofbirth")


def _normalised_key(key: str) -> str:
    """Key shape for secret-marker matching: zero-width/format
    characters and separators cannot disguise a secret name
    ("pass\u200bword", "signing-key", "signingKey")."""
    import unicodedata
    cleaned = "".join(
        c for c in unicodedata.normalize("NFKC", key)
        if unicodedata.category(c) != "Cf")
    # Homoglyphs (Cyrillic/Greek look-alikes) cannot disguise
    # a secret name either: "p\u0430ssword" is "password".
    _conf = str.maketrans({
        "\u0430": "a", "\u0435": "e", "\u043e": "o",
        "\u0440": "p", "\u0441": "c", "\u0445": "x",
        "\u0443": "y", "\u0456": "i", "\u0458": "j",
        "\u0455": "s", "\u04bb": "h", "\u0410": "a",
        "\u0412": "b", "\u0415": "e", "\u041a": "k",
        "\u041c": "m", "\u041d": "h", "\u041e": "o",
        "\u0420": "p", "\u0421": "c", "\u0422": "t",
        "\u0425": "x", "\u03b1": "a", "\u03b5": "e",
        "\u03b9": "i", "\u03bf": "o", "\u03c1": "p",
        "\u03c4": "t", "\u03c7": "x", "\u03bd": "v",
        "\u03ba": "k"})
    return re.sub(r"[^a-z0-9]", "",
                  cleaned.lower().translate(_conf))


def _strict_bool(value) -> bool:
    """Only a real True is true: "false"/1 never enable/verify."""
    return value is True


def _finite_confidence(value) -> float:
    # A 0..1 fraction: out-of-range/string/bool/NaN is unknown
    # (0), never clamped to a fabricated perfect 1.0.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    if isinstance(value, int) and not (0 <= value <= 1):
        return 0.0
    number = float(value)
    if not math.isfinite(number) or not (0.0 <= number <= 1.0):
        return 0.0
    return number


def _bounded_text(value, limit=_MAX_TEXT) -> str:
    # Non-string identity is unknown, never its repr: a dict
    # label's repr routinely embeds labelled secrets verbatim.
    return value[:limit] if isinstance(value, str) else ""


def _safe_int(value, *, minimum=None, maximum=10 ** 9) -> int:
    if isinstance(value, bool):
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    if not math.isfinite(number):
        return 0
    result = int(number)
    if minimum is not None:
        result = max(minimum, result)
    return min(maximum, result)


def _redact_text(value, limit=1000) -> str:
    if not isinstance(value, str):
        return ""
    try:
        from friday.secrets_text import redact
        return redact(value)[:limit]
    except Exception:
        return "[withheld]"


# Bounded cache of labels redaction left unchanged (crazy72):
# control types, class names and the same screen's labels are
# re-redacted for every element of every snapshot (~70us per
# element, 140ms for a 2,000-element state).  Only unchanged
# results are cached, so a cached key carries no secret shape
# by construction; a changed label is always re-scanned.
_LABEL_CACHE: dict = {}
_LABEL_CACHE_MAX = 2048


def _redact_label(value, limit=_MAX_TEXT) -> str:
    """Bounded element/window label with credential shapes
    withheld but benign identity (incl. plain email labels and
    internal whitespace) preserved: a label routinely echoes a
    typed secret or a userinfo/query URL, and labels travel
    into logs/prompts exactly like diagnostics do."""
    if not isinstance(value, str) or not value:
        return ""
    cacheable = len(value) <= 1000 and isinstance(limit, int) \
        and not isinstance(limit, bool)
    if cacheable:
        hit = _LABEL_CACHE.get((value, limit))
        if hit is not None:
            return hit
    try:
        from friday.browser_unknown import _strip_url_secrets
        from friday.secrets_text import redact
        out = _strip_url_secrets(value[:max(20000, limit)])
        out = _strip_url_secrets(redact(out))
        result = out[:limit]
    except Exception:
        return "[withheld]"
    if cacheable and result == value[:limit]:
        try:
            if len(_LABEL_CACHE) >= _LABEL_CACHE_MAX:
                _LABEL_CACHE.pop(
                    next(iter(_LABEL_CACHE)), None)
            _LABEL_CACHE[(value, limit)] = result
        except Exception:  # noqa: BLE001 - cache is optional
            pass
    return result


def _coerce_source(value, default):
    """A valid source spelling keeps its identity ("vision" is
    not UIA); only corrupt/unknown values fall back."""
    if isinstance(value, PerceptionSource):
        return value
    if isinstance(value, str):
        try:
            return PerceptionSource(value.strip().lower())
        except ValueError:
            return default
    return default


def _canonical_kind(value) -> str:
    """Generic control-kind identity across producer spellings:
    "ButtonControl" / "button control" / "ControlType.Button"
    / "menu item" are the same kind as "button"/"menuitem"."""
    if not isinstance(value, str):
        return ""
    kind = value.strip().lower()
    if "." in kind:
        kind = kind.rsplit(".", 1)[-1]
    kind = re.sub(r"[^a-z0-9]", "", kind)
    if kind.endswith("control") and len(kind) > len("control"):
        kind = kind[:-len("control")]
    return kind


def _bind_hash(value, limit=256) -> str:
    """A hash field carrying a credential shape (labelled
    secret, userinfo/query URL) or an over-long value is
    digest-bound so distinct values stay distinct without
    the raw value riding into evidence or truncating into
    an alias.  Plain hash-shaped identity is preserved."""
    if not isinstance(value, str) or not value:
        return ""
    if len(value) <= limit and _redact_label(value, limit) == value:
        return value
    import hashlib
    return "sha256:" + hashlib.sha256(
        value.encode("utf-8", "replace")).hexdigest()


def _safe_attributes(value) -> dict:
    """Bounded attribute copy; secret-bearing values withheld."""
    if not isinstance(value, dict):
        return {}
    out = {}
    for key, item in list(value.items())[:64]:
        if not isinstance(key, str):
            continue
        name = "[redacted]" if ("=" in key or "@" in key
                                or any(c.isspace() for c in key)) \
            else _redact_text(key, 128)
        if name in out:
            # Truncated/redacted-name collision must not
            # overwrite an earlier attribute identity.
            continue
        normalised = _normalised_key(key)
        if any(_normalised_key(marker) in normalised
               for marker in _SECRET_KEYS) \
                or normalised in ("value", "textvalue") \
                or "=" in key or "@" in key \
                or any(c.isspace() for c in key):
            out[name] = "[redacted]"
        elif isinstance(item, str):
            # A secret under an innocuous key is still a secret.
            out[name] = _redact_label(item, 1000)
        elif isinstance(item, int) and not isinstance(item, bool) \
                and abs(item) <= 10 ** 15:
            out[name] = item
        elif isinstance(item, float) and math.isfinite(item):
            out[name] = item
        elif isinstance(item, bool) or item is None:
            out[name] = item
        else:
            # Nested containers are summarised by type only; their
            # repr routinely embeds labelled secrets unboundedly.
            out[name] = f"{type(item).__name__} (omitted)"
    return out


class PerceptionSource(str, Enum):
    """Identifies the source of a perception signal."""

    UIA = "uia"
    OCR = "ocr"
    VISION = "vision"
    BROWSER = "browser"
    SCREEN = "screen"
    PROCESS = "process"


@dataclass(frozen=True)
class BoundingBox:
    """Screen-space bounding box (x, y, width, height)."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        # NaN/inf/negative geometry is unknown geometry, never a
        # real rect a click could land in.
        object.__setattr__(self, "x", _safe_int(self.x))
        object.__setattr__(self, "y", _safe_int(self.y))
        object.__setattr__(self, "width",
                           _safe_int(self.width, minimum=0))
        object.__setattr__(self, "height",
                           _safe_int(self.height, minimum=0))

    @property
    def center(self) -> Tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    @property
    def area(self) -> int:
        return self.width * self.height

    def contains(self, px: int, py: int) -> bool:
        for point in (px, py):
            if isinstance(point, bool) or not isinstance(
                    point, (int, float)):
                return False
            if isinstance(point, int):
                if not (-10 ** 9 <= point <= 10 ** 9):
                    return False
            elif not math.isfinite(point):
                return False
        return (self.x <= px < self.x + self.width and
                self.y <= py < self.y + self.height)

    def overlaps(self, other: "BoundingBox") -> bool:
        if not isinstance(other, BoundingBox):
            return False
        return not (
            self.x + self.width <= other.x or
            other.x + other.width <= self.x or
            self.y + self.height <= other.y or
            other.y + other.height <= self.y
        )


@dataclass
class UIElement:
    """A UI element detected via Windows UI Automation."""

    text: str
    control_type: str
    bbox: BoundingBox
    focused: bool = False
    enabled: bool = True
    automation_id: str = ""
    class_name: str = ""
    confidence: float = 1.0
    source: PerceptionSource = PerceptionSource.UIA

    def __post_init__(self) -> None:
        self.text = _redact_label(self.text)
        self.control_type = _redact_label(self.control_type, 256)
        self.focused = _strict_bool(self.focused)
        self.enabled = _strict_bool(self.enabled)
        self.automation_id = _redact_label(self.automation_id, 512)
        self.class_name = _redact_label(self.class_name, 512)
        self.confidence = _finite_confidence(self.confidence)
        if not isinstance(self.bbox, BoundingBox):
            self.bbox = BoundingBox(0, 0, 0, 0)
        self.source = _coerce_source(
            self.source, PerceptionSource.UIA)


@dataclass
class OCRRegion:
    """A text region detected via OCR."""

    text: str
    bbox: BoundingBox
    confidence: float
    language: str = "en"
    source: PerceptionSource = PerceptionSource.OCR

    def __post_init__(self) -> None:
        self.text = _redact_label(self.text)
        self.confidence = _finite_confidence(self.confidence)
        # A language tag, never an option string.
        self.language = self.language.strip() if isinstance(
            self.language, str) and re.fullmatch(
            r"[A-Za-z0-9]+(?:[+_.-][A-Za-z0-9]+)*",
            self.language.strip()) and len(
            self.language.strip()) <= 32 else "en"
        if not isinstance(self.bbox, BoundingBox):
            self.bbox = BoundingBox(0, 0, 0, 0)
        self.source = _coerce_source(
            self.source, PerceptionSource.OCR)


@dataclass
class BrowserElement:
    """A DOM element in the active browser tab."""

    tag: str
    text: str
    role: str
    clickable: bool
    visible: bool = True
    bbox: Optional[BoundingBox] = None
    attributes: dict = field(default_factory=dict)
    selector: str = ""
    source: PerceptionSource = PerceptionSource.BROWSER

    def __post_init__(self) -> None:
        self.tag = _redact_label(self.tag, 128)
        self.text = _redact_label(self.text)
        self.role = _redact_label(self.role, 128)
        self.clickable = _strict_bool(self.clickable)
        self.visible = _strict_bool(self.visible)
        self.attributes = _safe_attributes(self.attributes)
        # Selector values can embed typed secrets
        # (input[value=...]); redact before bounding.
        if isinstance(self.selector, str):
            # Attribute *values* in a selector can be typed
            # secrets (input[value=...]); the attribute name
            # and structure are identity, the value is not.
            cleaned = re.sub(
                r"(\[[a-zA-Z-]+(?:\s*[*^$|~]?=\s*|\s+)"
                r")('[^']*'|\"[^\"]*\"|[^\]]+)(\])",
                r"\1'[redacted]'\3", self.selector)
            self.selector = _redact_text(cleaned, 1000)
        else:
            self.selector = ""
        if self.bbox is not None and not isinstance(
                self.bbox, BoundingBox):
            self.bbox = None
        self.source = _coerce_source(
            self.source, PerceptionSource.BROWSER)


@dataclass
class ScreenRegion:
    """A region of interest on the screen."""

    bbox: BoundingBox
    pixel_hash: str = ""
    description: str = ""
    source: PerceptionSource = PerceptionSource.SCREEN

    def __post_init__(self) -> None:
        self.pixel_hash = _bind_hash(self.pixel_hash)
        self.description = _redact_text(self.description, _MAX_TEXT) \
            if isinstance(self.description, str) else ""
        if not isinstance(self.bbox, BoundingBox):
            self.bbox = BoundingBox(0, 0, 0, 0)
        self.source = _coerce_source(
            self.source, PerceptionSource.SCREEN)


@dataclass
class WindowInfo:
    """Information about the active/focused window."""

    title: str
    process_name: str
    pid: int
    class_name: str = ""
    handle: int = 0
    is_foreground: bool = True
    source: PerceptionSource = PerceptionSource.PROCESS

    def __post_init__(self) -> None:
        self.title = _redact_label(self.title)
        self.process_name = _redact_label(self.process_name, 512)
        self.pid = _safe_int(self.pid, minimum=0)
        self.class_name = _redact_label(self.class_name, 512)
        self.handle = _safe_int(self.handle, minimum=0)
        self.is_foreground = _strict_bool(self.is_foreground)
        self.source = _coerce_source(
            self.source, PerceptionSource.PROCESS)


def _element_hidden_disabled(attrs, *, include_disabled=True) -> bool:
    """Hidden/disabled verdict across producer spellings.

    Keys are canonicalised (aria-hidden / aria_hidden /
    ariaHidden are one flag); recognised false spellings are
    only False and case-insensitive "false" -- a corrupt or
    empty hidden flag is hidden, never visible-by-default.
    visibility/display/opacity shapes count too."""
    if not isinstance(attrs, dict):
        return False
    # Duplicate spellings of one flag (aria-hidden /
    # aria_hidden) are one flag with possibly contradictory
    # values: collect every value, the unsafe reading wins.
    # First-wins let a "false" spelling hide a True twin.
    canon = {}
    for key, value in attrs.items():
        if isinstance(key, str):
            # Homoglyph/fullwidth spellings are the same flag:
            # "aria-hidden" with a Cyrillic a must not read
            # as a different, visible attribute.
            canon.setdefault(_normalised_key(key), []).append(value)

    def _false_spelling(value):
        return value is False or (
            isinstance(value, str)
            and value.strip().lower() == "false")

    if include_disabled:
        if any(v is not True for v in canon.get("enabled", ())):
            return True
        for _k in ("disabled", "ariadisabled"):
            if any(not _false_spelling(v)
                   for v in canon.get(_k, ())):
                return True
        if any(isinstance(v, str)
               and v.strip().lower() == "none"
               for v in canon.get("pointerevents", ())):
            return True
    for key in ("hidden", "ariahidden", "ishidden", "inert",
                "occluded", "isoccluded", "offscreen",
                "isoffscreen"):
        if any(not _false_spelling(v) for v in canon.get(key, ())):
            return True
    for key in ("visible", "isvisible"):
        if any(v is not True for v in canon.get(key, ())):
            return True
    for value in canon.get("visibility", ()):
        if not (isinstance(value, str) and value.strip().lower()
                in ("visible", "inherit", "initial", "")):
            return True
    for value in canon.get("display", ()):
        # Corrupt display shape is unknown visibility, never
        # visible-by-default (same rule as visibility above).
        if not isinstance(value, str) or \
                value.strip().lower() == "none":
            return True
    for value in canon.get("opacity", ()):
        try:
            if isinstance(value, bool):
                raise ValueError
            if float(value) <= 0:
                return True
        except (TypeError, ValueError, OverflowError):
            return True
    return False
