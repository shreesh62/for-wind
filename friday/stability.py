"""Stable-for-N-samples waits (audit dom15).

Discovery code (DOM/UIA/OCR snapshots) must not act on the
first changed snapshot: a spinner, a half-rendered list or an
omnibox echo is a change, not a settled state.  ``poll_until``
answers "did the condition happen yet"; this module answers
"has the observed signature stopped changing", by sampling a
signature callable until ``stable_samples`` consecutive samples
hash identically, a bounded deadline expires, or cancellation
lands.  It is built on ``friday.polling`` so deadline/interval
sanitising (non-finite, negative, over-ceiling, backwards
clock, attempt cap) is inherited, never duplicated.

Privacy: only the SHA-256 of the last valid signature is kept
in the outcome -- never the signature itself, which may be
page text.  Signature/accept/hash failures are not-stable
samples (run resets) with a typed, redacted ``last_error`` via
``friday.exc_note``; they never count as stability and never
crash the wait.  ``cancelled``/clock/sleep failures propagate,
as in ``poll_until``.  A single signature call cannot be
preempted, so the deadline is honoured between samples.

Signature values are hashed canonically and length-prefixed
with a type tag per node, so separator injection cannot
collide (``("a|b", "c")`` != ``("a", "b|c")``) and identical
values of different types differ (``1`` != ``"1"`` != ``True``
!= ``1.0``; list != tuple; set != frozenset).  Dict/set order
does not matter.  Supported: None, bool, int, finite float,
str, bytes, bytearray, tuple, list, dict, set, frozenset,
nested to a bounded depth/node count.  Anything else -- and
non-finite floats, which mean "unknown", not a state -- is an
invalid signature: not-stable, typed in ``last_error``.
Huge str/bytes are hashed in chunks (bounded memory, tail
differences still detected); the outcome hash is 64 hex chars
regardless of signature size.
"""
from __future__ import annotations

import hashlib
import math
import struct
from dataclasses import dataclass
from enum import Enum
from typing import Any, Awaitable, Callable, Optional

from friday.exc_note import exc_note
from friday.polling import DEFAULT_INTERVAL_S, poll_until

Signature = Callable[[], Any]
AsyncSignature = Callable[[], Awaitable[Any]]
Accept = Callable[[Any], bool]

MAX_STABLE_SAMPLES = 10_000
_MAX_DEPTH = 32
_MAX_NODES = 100_000
_MAX_INT_BITS = 16_384
_CHUNK = 65_536
_DOMAIN = b"friday-stability-v1\x00"


class StabilityStatus(str, Enum):
    STABLE = "stable"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class StabilityOutcome:
    status: StabilityStatus
    #: Signature samples taken (errors included).
    samples: int = 0
    #: Length of the final identical-signature run.
    consecutive: int = 0
    required_samples: int = 3
    elapsed_s: float = 0.0
    #: Hash of the last valid signature sample, or None if no
    #: sample ever produced a valid signature.  Never the
    #: signature value itself.
    last_signature_hash: Optional[str] = None
    #: Typed diagnostic of the most recent signature failure;
    #: cleared by the next valid sample.  ``signature_errors``
    #: keeps the count either way.
    last_error: Optional[str] = None
    signature_errors: int = 0
    #: True when timeout/interval/stable_samples were sanitised
    #: (see friday.polling): the wait that ran is not exactly
    #: the wait that was asked for.
    clamped: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.status, StabilityStatus):
            raise TypeError("StabilityOutcome.status is corrupt")
        for name in ("samples", "consecutive",
                     "required_samples", "signature_errors"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(
                    value, int) or value < 0 \
                    or value > 100_000:
                raise TypeError(
                    f"StabilityOutcome.{name} is not a count")
        if isinstance(self.clamped, bool) is False:
            raise TypeError("StabilityOutcome.clamped is not bool")
        if self.required_samples < 1 \
                or self.required_samples > MAX_STABLE_SAMPLES:
            raise TypeError(
                "StabilityOutcome.required_samples is not "
                "a positive count")
        if self.consecutive > self.samples:
            raise TypeError(
                "StabilityOutcome is contradictory: "
                "consecutive exceeds samples")
        # samples=0 is the default-constructed placeholder;
        # a sampled outcome claiming stable short of the
        # required run is contradictory.
        if self.status is StabilityStatus.STABLE and \
                self.samples > 0 and \
                self.consecutive < self.required_samples:
            raise TypeError(
                "StabilityOutcome is contradictory: stable "
                "without the required consecutive samples")
        if self.signature_errors > self.samples:
            raise TypeError(
                "StabilityOutcome is contradictory: more "
                "signature errors than samples")
        if self.status is StabilityStatus.STABLE \
                and self.last_error:
            # A recovered run clears last_error; stable beside
            # a live error is a fabricated verdict.
            raise TypeError(
                "StabilityOutcome is contradictory: stable "
                "beside last_error")
        if self.status is not StabilityStatus.STABLE \
                and self.samples > 0 \
                and self.consecutive >= self.required_samples:
            # Reaching the required run ends the wait stable;
            # timed-out/cancelled cannot also hold it.
            raise TypeError(
                "StabilityOutcome is contradictory: required "
                "run reached but not stable")
        if self.samples == 0 \
                and self.last_signature_hash is not None:
            raise TypeError(
                "StabilityOutcome is contradictory: signature "
                "hash without samples")
        if self.consecutive > 0 \
                and self.last_signature_hash is None:
            raise TypeError(
                "StabilityOutcome is contradictory: run "
                "without a signature hash")
        if self.last_error is not None \
                and (not isinstance(self.last_error, str)
                     or not self.last_error.strip()
                     or self.signature_errors < 1):
            raise TypeError(
                "StabilityOutcome.last_error is not a typed "
                "signature error")
        if self.last_signature_hash is not None and not (
                isinstance(self.last_signature_hash, str)
                and len(self.last_signature_hash) == 64
                and all(c in "0123456789abcdef"
                        for c in self.last_signature_hash)):
            raise TypeError(
                "StabilityOutcome.last_signature_hash is "
                "not a sha256 hex digest")
        if self.last_error is not None and not isinstance(
                self.last_error, str):
            raise TypeError(
                "StabilityOutcome.last_error is not text")
        try:
            elapsed = float(self.elapsed_s)
        except (TypeError, ValueError, OverflowError):
            elapsed = float("nan")
        if isinstance(self.elapsed_s, bool) or not math.isfinite(
                elapsed) or elapsed < 0:
            raise TypeError("StabilityOutcome.elapsed_s invalid")
        object.__setattr__(self, "elapsed_s", elapsed)

    @property
    def stable(self) -> bool:
        return self.status is StabilityStatus.STABLE

    @property
    def timed_out(self) -> bool:
        return self.status is StabilityStatus.TIMED_OUT

    @property
    def cancelled(self) -> bool:
        return self.status is StabilityStatus.CANCELLED


class _InvalidSignature(ValueError):
    """Signature cannot be canonically hashed (type named only)."""


# Precomputed encodings for the common small-int range
# (audit perf16): a signature that is a large list/dict of
# small ints/strings was spending several ms per sample in
# per-node function calls, abs()/bit_length()/to_bytes() and
# three hasher.update() calls per scalar -- at a 50-100ms
# poll interval that is a material slice of the interval,
# paid again on every sample.  The fast paths below feed
# byte-identical input to SHA-256 (same domain, tags, length
# prefixes and magnitudes), so hash values are unchanged;
# only the work to produce those bytes is reduced.  Exact
# types take the fast path; subclasses keep the original
# isinstance semantics via _feed_subclass.
_LEN1 = (1).to_bytes(8, "big")
_INT_ZERO = b"I+" + (0).to_bytes(8, "big")
_INT_POS_1 = tuple(
    _INT_ZERO if i == 0 else b"I+" + _LEN1 + bytes((i,))
    for i in range(256))
_INT_NEG_1 = tuple(
    b"" if i == 0 else b"I-" + _LEN1 + bytes((i,))
    for i in range(256))
_INT_POS_2 = b"I+" + (2).to_bytes(8, "big")
_INT_NEG_2 = b"I-" + (2).to_bytes(8, "big")
_DIGEST_LEN = (32).to_bytes(8, "big")


def _feed_int(update, value: int) -> None:
    if 0 <= value < 256:
        update(_INT_POS_1[value])
    elif -256 < value < 0:
        update(_INT_NEG_1[-value])
    elif 256 <= value < 65536:
        update(_INT_POS_2 + value.to_bytes(2, "big"))
    elif -65536 < value <= -256:
        update(_INT_NEG_2 + (-value).to_bytes(2, "big"))
    else:
        if value.bit_length() > _MAX_INT_BITS:
            raise _InvalidSignature("signature int too large")
        magnitude_int = value if value > 0 else -value
        magnitude = magnitude_int.to_bytes(
            (magnitude_int.bit_length() + 7) // 8, "big")
        update(b"I" + (b"+" if value > 0 else b"-")
               + len(magnitude).to_bytes(8, "big") + magnitude)


def _feed_str(update, value: str) -> None:
    length = len(value)
    update(b"S" + length.to_bytes(8, "big"))
    if length <= _CHUNK:
        update(value.encode("utf-8", "surrogatepass"))
    else:
        # Chunked so a huge signature is never copied whole;
        # tail differences are still hashed.
        for start in range(0, length, _CHUNK):
            update(value[start:start + _CHUNK].encode(
                "utf-8", "surrogatepass"))


class _Hasher:
    def __init__(self) -> None:
        self.nodes = 0

    def digest(self, value: Any) -> bytes:
        hasher = hashlib.sha256(_DOMAIN)
        self._feed(hasher, value, 0)
        return hasher.digest()

    def _feed(self, hasher, value: Any, depth: int,
              counted: bool = False) -> None:
        # ``counted``: the parent sequence already added this
        # node to the count in bulk (see tuple/list below).
        if not counted:
            self.nodes += 1
            if self.nodes > _MAX_NODES:
                raise _InvalidSignature(
                    f"signature exceeds {_MAX_NODES} nodes")
        if depth > _MAX_DEPTH:
            raise _InvalidSignature(
                f"signature nested deeper than {_MAX_DEPTH}")
        update = hasher.update
        kind = type(value)
        if kind is str:
            _feed_str(update, value)
        elif kind is int:
            _feed_int(update, value)
        elif kind is tuple or kind is list:
            update((b"T" if kind is tuple else b"L")
                   + len(value).to_bytes(8, "big"))
            if value and depth >= _MAX_DEPTH:
                raise _InvalidSignature(
                    f"signature nested deeper than {_MAX_DEPTH}")
            # Bulk-count direct children once instead of a
            # check per scalar; container children arrive
            # with counted=True and bulk-count their own.
            self.nodes += len(value)
            if self.nodes > _MAX_NODES:
                raise _InvalidSignature(
                    f"signature exceeds {_MAX_NODES} nodes")
            for item in value:
                item_kind = type(item)
                if item_kind is int:
                    _feed_int(update, item)
                elif item_kind is str:
                    _feed_str(update, item)
                else:
                    self._feed(hasher, item, depth + 1,
                               counted=True)
        elif kind is dict:
            update(b"D" + len(value).to_bytes(8, "big"))
            pairs = [self._subdigest((key, item), depth)
                     for key, item in value.items()]
            pairs.sort()
            for pair in pairs:
                update(_DIGEST_LEN + pair)
        elif kind is set or kind is frozenset:
            update((b"E" if kind is set else b"R")
                   + len(value).to_bytes(8, "big"))
            digests = [self._subdigest(item, depth)
                       for item in value]
            digests.sort()
            for item_digest in digests:
                update(_DIGEST_LEN + item_digest)
        elif value is None:
            update(b"N")
        elif kind is bool:
            update(b"B\x01" if value else b"B\x00")
        elif kind is float:
            if not math.isfinite(value):
                raise _InvalidSignature(
                    "signature float is not finite (unknown state)")
            # Normalise -0.0: numerically identical state.
            update(b"F" + struct.pack(
                ">d", 0.0 if value == 0 else value))
        elif kind is bytes or kind is bytearray:
            update((b"Y" if kind is bytes else b"A")
                   + len(value).to_bytes(8, "big"))
            # One update: hashlib reads the buffer in place,
            # so chunking bought no memory bound here.
            update(value)
        else:
            self._feed_subclass(hasher, value, depth)

    def _feed_subclass(self, hasher, value: Any,
                       depth: int) -> None:
        """Original isinstance path for subclass instances.

        Rare in signatures, so clarity over speed; the bytes
        fed are identical to the exact-type paths above.
        """
        update = hasher.update
        # Canonical VALUE identity: a str/int/list subclass
        # carrying the same value is the same measured
        # state as the base type (perf16 pin). Tagging by
        # type name also collided distinct classes that
        # share a name and split equal states.
        if isinstance(value, bool):
            update(b"B\x01" if value else b"B\x00")
        elif isinstance(value, int):
            _feed_int(update, int(value))
        elif isinstance(value, float):
            number = float(value)
            if not math.isfinite(number):
                raise _InvalidSignature(
                    "signature float is not finite (unknown state)")
            update(b"F" + struct.pack(
                ">d", 0.0 if number == 0 else number))
        elif isinstance(value, str):
            update(b"S" + len(value).to_bytes(8, "big"))
            for start in range(0, len(value), _CHUNK):
                update(value[start:start + _CHUNK].encode(
                    "utf-8", "surrogatepass"))
        elif isinstance(value, (bytes, bytearray)):
            update((b"Y" if isinstance(value, bytes) else b"A")
                   + len(value).to_bytes(8, "big"))
            update(memoryview(value))
        elif isinstance(value, (tuple, list)):
            update((b"T" if isinstance(value, tuple) else b"L")
                   + len(value).to_bytes(8, "big"))
            for item in value:
                self._feed(hasher, item, depth + 1)
        elif isinstance(value, dict):
            update(b"D" + len(value).to_bytes(8, "big"))
            pairs = [self._subdigest((key, item), depth)
                     for key, item in value.items()]
            pairs.sort()
            for pair in pairs:
                update(_DIGEST_LEN + pair)
        elif isinstance(value, (set, frozenset)):
            update((b"E" if isinstance(value, set) else b"R")
                   + len(value).to_bytes(8, "big"))
            digests = [self._subdigest(item, depth)
                       for item in value]
            digests.sort()
            for item_digest in digests:
                update(_DIGEST_LEN + item_digest)
        else:
            raise _InvalidSignature(
                f"signature contains {type(value).__name__}, "
                "not a hashable signature type")

    def _subdigest(self, value: Any, depth: int) -> bytes:
        hasher = hashlib.sha256(_DOMAIN)
        self._feed(hasher, value, depth + 1)
        return hasher.digest()


def signature_hash(value: Any) -> str:
    """Canonical length-prefixed hash of a signature value.

    Raises ``ValueError`` (type named, value never included)
    for unsupported/non-finite/over-deep/over-large signatures.
    """
    return _Hasher().digest(value).hex()


def _sanitise_required(stable_samples: int) -> tuple[int, bool]:
    if isinstance(stable_samples, bool) \
            or not isinstance(stable_samples, int):
        raise TypeError(
            f"stable_samples is {type(stable_samples).__name__}, "
            "not an int")
    if stable_samples < 1:
        return 1, True
    if stable_samples > MAX_STABLE_SAMPLES:
        return MAX_STABLE_SAMPLES, True
    return stable_samples, False


class _Tracker:
    """Consecutive-identical-run state; stores hashes only."""

    def __init__(self, required: int,
                 accept: Optional[Accept]) -> None:
        self.required = required
        self.accept = accept
        self.samples = 0
        self.consecutive = 0
        self.last_hash: Optional[str] = None
        self._run_hash: Optional[str] = None
        self.last_error: Optional[str] = None
        self.errors = 0

    def observe_error(self, exc: BaseException) -> bool:
        self.samples += 1
        self.errors += 1
        self.consecutive = 0
        self._run_hash = None
        self.last_error = exc_note(exc)
        return False

    def observe(self, value: Any) -> bool:
        """Feed one signature value; True when the run is stable.

        ``accept`` gates counting (e.g. changed-from-before and
        known, not a loading state): a rejected sample resets
        the run without being an error.  The value is passed to
        ``accept`` transiently and never retained.
        """
        try:
            digest = signature_hash(value)
            if self.accept is None:
                accepted = True
            else:
                accepted = self.accept(value)
                if not isinstance(accepted, bool):
                    raise _InvalidSignature(
                        "accept() returned "
                        f"{type(accepted).__name__}, not bool")
        except Exception as exc:  # noqa: BLE001 - not-stable sample
            return self.observe_error(exc)
        self.samples += 1
        self.last_hash = digest
        self.last_error = None
        if not accepted:
            self.consecutive = 0
            self._run_hash = None
            return False
        if digest == self._run_hash:
            self.consecutive += 1
        else:
            self._run_hash = digest
            self.consecutive = 1
        return self.consecutive >= self.required

    def outcome(self, poll, clamped: bool) -> StabilityOutcome:
        if poll.cancelled:
            status = StabilityStatus.CANCELLED
        elif poll.met:
            status = StabilityStatus.STABLE
        else:
            status = StabilityStatus.TIMED_OUT
        return StabilityOutcome(
            status=status,
            samples=self.samples,
            consecutive=self.consecutive,
            required_samples=self.required,
            elapsed_s=poll.elapsed_s,
            last_signature_hash=self.last_hash,
            last_error=self.last_error,
            signature_errors=self.errors,
            clamped=clamped or poll.clamped)


def wait_for_stable(
    signature: Signature,
    *,
    timeout_s: float,
    interval_s: float = DEFAULT_INTERVAL_S,
    stable_samples: int = 3,
    accept: Optional[Accept] = None,
    clock: Optional[Callable[[], float]] = None,
    sleep: Optional[Callable[[float], None]] = None,
    cancelled: Optional[Callable[[], bool]] = None,
) -> StabilityOutcome:
    """Sample ``signature`` until stable, deadline, or cancel.

    Samples immediately first, then at most ``interval_s``
    apart and never past the deadline (``poll_until`` bounds).
    A stable outcome means the last ``stable_samples`` accepted
    samples were identical; a timeout means stability was not
    observed in budget -- never read it as settled.
    """
    required, clamped = _sanitise_required(stable_samples)
    tracker = _Tracker(required, accept)

    def _check():
        try:
            value = signature()
        except Exception as exc:  # noqa: BLE001 - not-stable sample
            return tracker.observe_error(exc), None
        return tracker.observe(value), None

    poll = poll_until(
        _check, timeout_s=timeout_s, interval_s=interval_s,
        clock=clock, sleep=sleep, cancelled=cancelled)
    return tracker.outcome(poll, clamped)


