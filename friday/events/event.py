"""Ch 21 — Event System: the immutable Event record.

Every occurrence inside FRIDAY is represented as an Event. Events are
frozen, signed, and causally linked via parent_id/correlation_id.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional


class FrozenDict(dict):
    """Immutable dict for use inside frozen dataclasses."""

    def __init__(self, *args, **kwargs):
        if getattr(self, "_frozen_ready", False):
            raise TypeError("FrozenDict is immutable")
        super().__init__(*args, **kwargs)
        object.__setattr__(self, "_frozen_ready", True)

    def __ior__(self, *_: Any) -> Any:
        raise TypeError("FrozenDict is immutable")

    def __setitem__(self, *_: Any) -> None:
        raise TypeError("FrozenDict is immutable")

    def __delitem__(self, *_: Any) -> None:
        raise TypeError("FrozenDict is immutable")

    def clear(self) -> None:
        raise TypeError("FrozenDict is immutable")

    def pop(self, *_: Any) -> Any:
        raise TypeError("FrozenDict is immutable")

    def popitem(self) -> Any:
        raise TypeError("FrozenDict is immutable")

    def setdefault(self, *_: Any) -> Any:
        raise TypeError("FrozenDict is immutable")

    def update(self, *_: Any, **__: Any) -> None:
        raise TypeError("FrozenDict is immutable")

    def __hash__(self) -> int:  # type: ignore[override]
        # Consistent with dict equality: {1: "a"} == {True: "a"}
        # must hash alike, and so must values that compare
        # equal across numeric types ({"a": 1} == {"a": True}
        # == {"a": 1.0}); repr-based hashing broke that.
        return hash(frozenset(
            (_canonical_key(k), _canonical_key(v))
            for k, v in self.items()))


def _canonical_key(value):
    """Hashable canonical form honouring Python equality:
    bool/int/float values that compare equal canonicalise
    alike (exact rationals, so huge ints stay exact)."""
    from fractions import Fraction
    from decimal import Decimal
    if isinstance(value, Decimal):
        # Decimal(1) == 1 == Fraction(1): equal values must
        # hash alike or FrozenDict breaks the hash contract.
        if value.is_nan():
            return ("nan",)
        if value.is_infinite():
            return ("inf", value > 0)
        return ("num", Fraction(value))
    if isinstance(value, Fraction):
        return ("num", value)
    if isinstance(value, bool):
        return ("num", Fraction(int(value)))
    if isinstance(value, int):
        return ("num", Fraction(value))
    if isinstance(value, float):
        if value != value:  # NaN: equal to nothing, stable tag
            return ("nan",)
        if value in (float("inf"), float("-inf")):
            # Fraction(inf) raises: a FrozenDict holding inf
            # compared equal to itself but could not hash.
            return ("inf", value > 0)
        return ("num", Fraction(value))
    if isinstance(value, Mapping):
        return ("map", frozenset(
            (_canonical_key(k), _canonical_key(v))
            for k, v in value.items()))
    if isinstance(value, (list, tuple)):
        return ("seq", tuple(_canonical_key(v) for v in value))
    if isinstance(value, (set, frozenset)):
        return ("set", frozenset(
            _canonical_key(v) for v in value))
    return ("val", type(value).__name__, value)


class FrozenList(list):
    """Immutable list for nested payload values."""

    def _blocked(self, *_a, **_k):
        raise TypeError("FrozenList is immutable")

    __setitem__ = _blocked
    __delitem__ = _blocked
    __iadd__ = _blocked
    __imul__ = _blocked
    append = _blocked
    clear = _blocked
    extend = _blocked
    insert = _blocked
    pop = _blocked
    remove = _blocked
    reverse = _blocked
    sort = _blocked


def _has_surrogate(text: str) -> bool:
    # Lone surrogates have no canonical JSON/UTF-8 form:
    # signing encoded them with surrogatepass-free utf-8
    # and raised, or the store wrote a line no strict
    # parser could read back.
    return any(0xD800 <= ord(c) <= 0xDFFF for c in text)


def _deep_freeze(value, depth=0, counter=None):
    """Recursively freeze payload containers; bound depth and
    node count so a huge/deep payload cannot exist as a
    plausible event (signature/store would choke on it)."""
    if counter is None:
        counter = [0, 0]
    counter[0] += 1
    if counter[0] > 10000 or depth > 32:
        raise ValueError("event payload too large/deep")
    if isinstance(value, Mapping):
        if len(value) > 1000:
            raise ValueError("event payload object too large")
        frozen = {}
        for k, v in value.items():
            # JSON object keys are strings: an int key silently
            # changed type across store/replay, and a huge key
            # bloats the signed record.
            if not isinstance(k, str) or len(k) > 512 \
                    or _has_surrogate(k):
                raise ValueError(
                    "event payload key is not a bounded string")
            counter[1] += len(k)
            if counter[1] > 2_000_000:
                raise ValueError("event payload too large")
            frozen[k] = _deep_freeze(v, depth + 1, counter)
        return FrozenDict(frozen)
    if isinstance(value, (list, tuple)):
        if len(value) > 10000:
            raise ValueError("event payload list too large")
        return FrozenList(
            _deep_freeze(v, depth + 1, counter) for v in value)
    if isinstance(value, str):
        if len(value) > 1_000_000 or _has_surrogate(value):
            raise ValueError("event payload string too large")
        # Node count alone let 1000 keys carry ~1GB of
        # strings into signing/store; total text is bounded
        # too (the store line cap is 4MB).
        counter[1] += len(value)
        if counter[1] > 2_000_000:
            raise ValueError("event payload too large")
        return value
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        # A huge int crashes canonical signing (int->str digit
        # cap) and no JSON consumer can read it back exactly.
        if value.bit_length() > 127:
            raise ValueError("event payload int too large")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("event payload float is not finite")
        return value
    # bytes/set/custom objects have no canonical JSON form:
    # signing fell back to repr (order/identity-dependent) and
    # the store then refused or replay skipped the event.
    raise ValueError(
        f"event payload value is not JSON data: "
        f"{type(value).__name__}")


def _deep_thaw(value):
    if isinstance(value, Mapping):
        return {k: _deep_thaw(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_deep_thaw(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return {_deep_thaw(v) for v in value}
    return value


def _compute_signature(
    event_id: str, event_type: str, payload: Mapping[str, Any], parent_id: Optional[str]
) -> str:
    """Legacy (v1) signature, kept only to verify stored events."""
    material = event_id + event_type + repr(sorted(payload.items())) + str(parent_id)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _compute_signature_v2(event: "Event") -> str:
    """Length-prefixed canonical signature over every field.

    v1 concatenated id+type (transplantable across the boundary),
    stringified parent_id (None == "None") and ignored source,
    correlation and both clocks, so those could be tampered
    undetected.  v2 signs a canonical JSON document; the "v2:"
    prefix means a v2 event never falls back to v1 checking.
    """
    material = json.dumps(
        {
            "id": event.id,
            "logical_time": event.logical_time,
            "wall_time": event.wall_time,
            "event_type": event.event_type,
            "source": event.source,
            "payload": dict(event.payload),
            "correlation_id": event.correlation_id,
            "parent_id": event.parent_id,
        },
        sort_keys=True, separators=(",", ":"), allow_nan=False,
        default=repr)
    return "v2:" + hashlib.sha256(
        material.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Event:
    """A single immutable occurrence within the cognitive system."""

    id: str
    logical_time: int
    wall_time: float
    event_type: str  # dot-namespaced, e.g. "goal.created"
    source: str  # runtime name that emitted this
    payload: FrozenDict = field(default_factory=FrozenDict)
    correlation_id: str = ""
    parent_id: Optional[str] = None
    signature: str = ""

    def __post_init__(self) -> None:
        # Direct construction gets the same validation as
        # from_dict/make_event: a corrupt Event must not exist
        # as a plausible record downstream.
        for field_name in ("id", "event_type", "source"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value \
                    or len(value) > 512 \
                    or _has_surrogate(value):
                raise ValueError(
                    f"event {field_name} is not a non-empty string")
        if isinstance(self.logical_time, bool) or not isinstance(
                self.logical_time, int) \
                or self.logical_time < 0 \
                or self.logical_time > 2 ** 62:
            raise ValueError("event logical_time is not a valid int")
        try:
            wall = float(self.wall_time)
        except (TypeError, ValueError, OverflowError):
            wall = float("nan")
        if isinstance(self.wall_time, bool) or not isinstance(
                self.wall_time, (int, float)) \
                or not math.isfinite(wall) \
                or not 0 <= wall <= 4102444800:
            raise ValueError("event wall_time is not a valid time")
        object.__setattr__(self, "wall_time", wall)
        if not isinstance(self.payload, Mapping) \
                or len(self.payload) > 1000:
            raise ValueError("event payload is not an object")
        if not isinstance(self.correlation_id, str) \
                or len(self.correlation_id) > 512 \
                or _has_surrogate(self.correlation_id):
            raise ValueError("event correlation_id is not a string")
        if self.parent_id is not None and (
                not isinstance(self.parent_id, str)
                or len(self.parent_id) > 512
                or _has_surrogate(self.parent_id)):
            raise ValueError("event parent_id is not a string")
        if not isinstance(self.signature, str) \
                or len(self.signature) > 512 \
                or _has_surrogate(self.signature):
            raise ValueError("event signature is not a string")
        # A plain dict payload would stay mutable inside the
        # frozen event; deep-freeze a copy whatever the
        # caller passed (nested dict/list mutation after
        # signing silently changed the signed record).
        object.__setattr__(
            self, "payload", _deep_freeze(dict(self.payload)))

    def verify(self) -> bool:
        """Return True if the signature matches the event contents."""
        if not isinstance(self.signature, str) or not self.signature:
            return False
        try:
            if self.signature.startswith("v2:"):
                return self.signature == _compute_signature_v2(self)
            return self.signature == _compute_signature(
                self.id, self.event_type, self.payload,
                self.parent_id)
        except Exception:
            return False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "logical_time": self.logical_time,
            "wall_time": self.wall_time,
            "event_type": self.event_type,
            "source": self.source,
            "payload": _deep_thaw(self.payload),
            "correlation_id": self.correlation_id,
            "parent_id": self.parent_id,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Event":
        """Strict deserialisation: corrupt fields raise instead
        of truncating/coercing into a plausible event (bool
        logical_time, NaN wall_time, list payload, int id)."""
        if not isinstance(data, Mapping):
            raise TypeError("event data is not an object")
        for field_name in ("id", "event_type", "source"):
            if not isinstance(data.get(field_name), str) \
                    or not data[field_name] \
                    or len(data[field_name]) > 512:
                raise ValueError(
                    f"event {field_name} is not a non-empty string")
        logical = data.get("logical_time")
        if isinstance(logical, bool) or not isinstance(logical, int) \
                or logical < 0 or logical > 2 ** 62:
            raise ValueError("event logical_time is not a valid int")
        wall = data.get("wall_time")
        try:
            _wall_ok = isinstance(wall, (int, float)) and \
                math.isfinite(float(wall))
        except OverflowError:
            _wall_ok = False
        if isinstance(wall, bool) or not _wall_ok:
            raise ValueError("event wall_time is not finite")
        # A present-but-corrupt payload ([]/""/0) is not an empty
        # payload: only a missing/null payload defaults to {}.
        payload = data.get("payload")
        if payload is None:
            payload = {}
        if not isinstance(payload, Mapping) or len(payload) > 1000:
            raise ValueError("event payload is not an object")
        correlation = data.get("correlation_id", "")
        if not isinstance(correlation, str) or len(correlation) > 512:
            raise ValueError("event correlation_id is not a string")
        parent = data.get("parent_id")
        if parent is not None and (not isinstance(parent, str)
                                   or len(parent) > 512):
            raise ValueError("event parent_id is not a string")
        signature = data.get("signature", "")
        if not isinstance(signature, str) or len(signature) > 512:
            raise ValueError("event signature is not a string")
        return cls(
            id=data["id"],
            logical_time=logical,
            wall_time=float(wall),
            event_type=data["event_type"],
            source=data["source"],
            payload=FrozenDict(payload),
            correlation_id=correlation,
            parent_id=parent,
            signature=signature,
        )


def make_event(
    event_type: str,
    source: str,
    logical_time: int,
    payload: Optional[Mapping[str, Any]] = None,
    correlation_id: str = "",
    parent_id: Optional[str] = None,
    wall_time: Optional[float] = None,
) -> Event:
    """Construct a signed, immutable Event."""
    if not isinstance(event_type, str) or not event_type \
            or len(event_type) > 512:
        raise ValueError("event_type is not a non-empty string")
    if not isinstance(source, str) or not source or len(source) > 512:
        raise ValueError("source is not a non-empty string")
    if isinstance(logical_time, bool) \
            or not isinstance(logical_time, int) \
            or logical_time < 0 or logical_time > 2 ** 62:
        raise ValueError("logical_time is not a valid int")
    try:
        _wall_ok = wall_time is None or (
            isinstance(wall_time, (int, float))
            and math.isfinite(float(wall_time)))
    except OverflowError:
        _wall_ok = False
    if isinstance(wall_time, bool) or not _wall_ok:
        raise ValueError("wall_time is not finite")
    if payload is not None and (not isinstance(payload, Mapping)
                                or len(payload) > 1000):
        raise ValueError("payload is not a mapping")
    if not isinstance(correlation_id, str) or len(correlation_id) > 512:
        raise ValueError("correlation_id is not a string")
    if parent_id is not None and (not isinstance(parent_id, str)
                                  or len(parent_id) > 512):
        raise ValueError("parent_id is not a string")
    event_id = str(uuid.uuid4())
    frozen_payload = FrozenDict(payload or {})
    event = Event(
        id=event_id,
        logical_time=logical_time,
        wall_time=float(wall_time) if wall_time is not None
        else time.time(),
        event_type=event_type,
        source=source,
        payload=frozen_payload,
        correlation_id=correlation_id or event_id,
        parent_id=parent_id,
        signature="",
    )
    object.__setattr__(
        event, "signature", _compute_signature_v2(event))
    return event


def verify_signature(event: Event) -> bool:
    # A corrupt/missing event is unverified, never a crash
    # into a caller checking provenance defensively.
    try:
        return event.verify() is True
    except Exception:  # noqa: BLE001
        return False
