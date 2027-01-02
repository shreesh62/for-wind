"""Learned routines: muscle memory for the human operator.

A successful task trajectory -- goal, steps, layout hashes seen -- is
saved in the user's profile. Next time the same goal arrives, JARVIS
replays it fast, verifying each step against a fresh observation. If
the layout changed, the routine invalidates itself and the full
operator re-plans. First time careful, tenth time instant -- like a
human, and it is how speed comes without service connectors.
"""

from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

# The nine broad toggles (friday.profile.model.TOGGLES). A corrupt
# or unknown toggle must never default to a governing toggle the
# user may have left on while the real one is off.
def _password_target(target) -> bool:
    """Password-field identity in any spelling (fullwidth /
    zero-width / case): the typed text must never persist."""
    if not isinstance(target, str):
        return False
    import unicodedata
    norm = unicodedata.normalize("NFKC", target)
    norm = "".join(c for c in norm
                   if unicodedata.category(c) != "Cf")
    return "password" in norm.lower()


_KNOWN_TOGGLES = frozenset({
    "browser", "email", "files", "messaging", "coding",
    "shopping_payments", "voice_listening",
    "proactive_scheduled", "system_control"})


@dataclass
class RoutineStep:
    action: str                    # open|click|type|key|scroll|wait|read
    target: str = ""               # URL/app, or element description
    text: str = ""                 # typed text (never secrets)
    expect: str = ""               # text that must appear after the step
    layout_hash: str = ""          # layout seen before the step
    exact: bool = False            # identity target: exact label only
    preserve_draft: bool = False   # refuse to overwrite existing value
    selector: str = ""             # resolved DOM selector (Stagehand
                                   # shape); never secret/DM text
    aria_label: str = ""           # visible/aria label evidence for
                                   # the frozen gate; absence plus an
                                   # opaque selector means ASK
    selector_healed: bool = False  # runtime: self-heal already used
    allow_submit_keys: bool = False  # explicit opt-in: newline/tab
    # in text act as Enter/Tab (confirm-gated steps only)
    only_if_value: Optional[str] = None  # runtime only:
    # type/clear only when the field still holds exactly this
    # (DM decline cleanup must not erase a user-edited draft)
    optional: bool = False       # dialog-confirmation steps that
    # may not appear (overwrite prompt, Play button); failure
    # skips the step instead of failing the whole task

    def __post_init__(self):
        # Direct construction gets the same strict semantics as
        # from_dict: "false"/1 never grants a safety flag, and
        # non-text fields never reach the operator as objects.
        for name in ("exact", "preserve_draft", "selector_healed",
                     "allow_submit_keys", "optional"):
            setattr(self, name, getattr(self, name) is True)
        for name, cap in (("action", 60), ("layout_hash", 200)):
            value = getattr(self, name)
            # Overlong action/hash truncated is a different
            # action/layout proof: invalid, never a prefix.
            # Action identity is canonical: " Type " is the
            # type action (a respelled action must not slip
            # past the DM/password persistence fences, which
            # compare the canonical spelling).
            if name == "action" and isinstance(value, str):
                value = value.strip().lower()
            setattr(self, name,
                    value if isinstance(value, str)
                    and len(value) <= cap else "")
        # Identity fields are not truncated: a truncated
        # target/selector is a different control.  Bounds are
        # enforced by validation/storage, which refuse.
        for name in ("target", "expect", "selector",
                     "aria_label"):
            if not isinstance(getattr(self, name), str):
                setattr(self, name, "")
        if not isinstance(self.text, str):
            self.text = ""
        # None = no value fence; "" = fence on an empty field.
        # Collapsing them would let a clear step erase a draft.
        # Never truncate the value fence: a prefix fence would
        # clear a longer user draft sharing the prefix. The
        # executor refuses overlong fences at validation.
        self.only_if_value = self.only_if_value \
            if isinstance(self.only_if_value, str) else None

    def to_dict(self) -> dict:
        # Re-typed vs mutation: "false" flags never serialise
        # as granted, secret-shaped text never persists, and
        # overlong identity fields refuse instead of trimming
        # into a different control/message.
        from friday.human.perception import (
            contains_secret_shape, redact_secret_shapes)
        from friday.secrets_text import contains_secret
        redact = redact_secret_shapes
        caps = {"action": 60, "target": 4000, "text": 20000,
                "expect": 4000, "layout_hash": 200,
                "selector": 4000, "aria_label": 4000}
        out = {}
        for name, cap in caps.items():
            value = getattr(self, name, "")
            if not isinstance(value, str) or len(value) > cap:
                raise ValueError(
                    f"routine step {name} is corrupt/overlong")
            out[name] = redact(value) if name in (
                "action", "target", "expect", "selector",
                "aria_label", "layout_hash") else value
        if contains_secret(out["text"]) or \
                contains_secret_shape(out["text"]) or \
                _password_target(out["target"]):
            out["text"] = ""
            out["selector"] = ""
        for name in ("exact", "preserve_draft",
                     "allow_submit_keys", "optional"):
            out[name] = getattr(self, name, False) is True
        return out

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "RoutineStep":
        if not isinstance(d, dict) \
                or not isinstance(d.get("action"), str) \
                or not d["action"].strip():
            raise ValueError("routine step needs an action string")

        def _s(key: str, cap: int = 4000) -> str:
            if key not in d:
                return ""
            value = d.get(key, "")
            if not isinstance(value, str):
                # Corrupt field present is not an empty field:
                # a click with target=123 must not replay as a
                # click on "".
                raise ValueError(f"routine step {key} must be text")
            if len(value) > cap:
                # A truncated target/text/selector is a
                # different control/message: refuse, never trim.
                raise ValueError(f"routine step {key} too long")
            return value

        # Only exact True sets a flag: bool("false") is True,
        # and allow_submit_keys/exact/preserve_draft are
        # safety gates that corrupt storage must never grant.
        if len(d["action"].strip()) > 60:
            raise ValueError("routine step action too long")
        return cls(action=d["action"].strip(),
                   target=_s("target"), text=_s("text", 20000),
                   expect=_s("expect"),
                   layout_hash=_s("layout_hash", 200),
                   exact=d.get("exact") is True,
                   preserve_draft=d.get("preserve_draft") is True,
                   allow_submit_keys=d.get("allow_submit_keys") is True,
                   optional=d.get("optional") is True,
                   selector=_s("selector"), aria_label=_s("aria_label"))


@dataclass
class Routine:
    goal_key: str                  # normalised goal, e.g. "open gmail"
    toggle: str = "browser"        # broad toggle governing replay
    steps: List[RoutineStep] = field(default_factory=list)
    successes: int = 0
    failures: int = 0
    valid: bool = True
    updated_at: float = field(default_factory=time.time)

    def __post_init__(self):
        _invalid = False
        if isinstance(self.goal_key, str) \
                and len(self.goal_key) > 500:
            _invalid = True  # truncated key collides goals
        self.goal_key = self.goal_key[:500] \
            if isinstance(self.goal_key, str) else ""
        if self.toggle not in _KNOWN_TOGGLES:
            _invalid = True  # unknown governance never defaults
            self.toggle = self.toggle[:60] \
                if isinstance(self.toggle, str) else ""
        _steps = self.steps if isinstance(
            self.steps, (list, tuple)) else []
        if len(_steps) > 200 or not all(
                isinstance(s, RoutineStep) for s in _steps):
            _invalid = True  # dropped steps are not a routine
        self.steps = list(_steps)[:200]
        self._invalid = _invalid
        for name in ("successes", "failures"):
            value = getattr(self, name)
            setattr(self, name, value if isinstance(value, int)
                    and not isinstance(value, bool)
                    and 0 <= value <= 1000000 else 0)
        self.valid = self.valid is True and not self._invalid
        if isinstance(self.updated_at, bool) \
                or not isinstance(self.updated_at, (int, float)) \
                or not 0 <= self.updated_at <= 4102444800 \
                or not math.isfinite(float(self.updated_at)):
            self.updated_at = 0.0

    def to_dict(self) -> dict:
        if not isinstance(self.steps, (list, tuple)) \
                or len(self.steps) > 200 or not all(
                    isinstance(s, RoutineStep)
                    for s in self.steps) \
                or not isinstance(self.goal_key, str) \
                or len(self.goal_key) > 500:
            raise ValueError("routine is corrupt/overlong")
        def _count(v):
            return v if isinstance(v, int) \
                and not isinstance(v, bool) \
                and 0 <= v <= 1000000 else 0
        updated = self.updated_at if isinstance(
            self.updated_at, (int, float)) \
            and not isinstance(self.updated_at, bool) \
            and 0 <= self.updated_at <= 4102444800 \
            and math.isfinite(float(self.updated_at)) else 0.0
        # Unknown toggle serialises as unknown (invalid on
        # reload), never as a governing toggle, and never
        # crashes a store save for other routines.
        from friday.human.perception import redact_secret_shapes
        return {"goal_key": redact_secret_shapes(self.goal_key),
                "toggle": self.toggle
                if self.toggle in _KNOWN_TOGGLES else "",
                "steps": [s.to_dict() for s in self.steps],
                "successes": _count(self.successes),
                "failures": _count(self.failures),
                "valid": self.valid is True
                and self.toggle in _KNOWN_TOGGLES,
                "updated_at": float(updated)}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Routine":
        if not isinstance(d, dict) \
                or not isinstance(d.get("goal_key"), str) \
                or not d["goal_key"].strip():
            raise ValueError("routine needs a goal_key string")
        raw_steps = d.get("steps", [])
        if not isinstance(raw_steps, (list, tuple)):
            raise ValueError("routine steps must be a list")

        def _count(key: str) -> int:
            value = d.get(key, 0)
            return value if isinstance(value, int) \
                and not isinstance(value, bool) \
                and 0 <= value <= 1000000 else 0

        if len(raw_steps) > 200:
            raise ValueError("routine has too many steps")
        updated = d.get("updated_at", 0)
        if isinstance(updated, bool) \
                or not isinstance(updated, (int, float)) \
                or not 0 <= updated <= 4102444800 \
                or not math.isfinite(float(updated)):
            updated = 0.0
        if len(d["goal_key"]) > 500:
            # Truncating an identity key collides distinct goals.
            raise ValueError("routine goal_key too long")
        # Missing governance is unknown governance: never
        # default a stored routine to the browser toggle or
        # to valid (post_init marks unknown toggle invalid).
        toggle = d.get("toggle", "")
        return cls(goal_key=d["goal_key"],
                   toggle=toggle if isinstance(toggle, str)
                   else "",
                   steps=[RoutineStep.from_dict(s)
                          for s in raw_steps],
                   successes=_count("successes"),
                   failures=_count("failures"),
                   # Only exact True is valid: "false" must not
                   # resurrect an invalidated routine.
                   valid=d.get("valid", False) is True,
                   updated_at=float(updated))


def goal_key(goal: str) -> str:
    # Keep punctuation/amounts: "login to bank!" != "login to bank".
    if not isinstance(goal, str):
        return ""
    return " ".join(goal.strip().lower().split())[:500]


class RoutineStore:
    """Routines live in the profile folder: personal, portable, visible."""

    def __init__(self, profile_dir: Path) -> None:
        self.path = Path(profile_dir) / "routines.json"
        self._routines: Dict[str, Routine] = {}
        self._lock = threading.RLock()
        # Corrupt-store honesty, same contract as the inbox/
        # profile/DB stores: quarantine the only copy and
        # surface a degraded notice, never silently start
        # empty and let the next save overwrite the evidence.
        self.load_error = ""
        self.quarantined = ""
        self._quarantine_failed = False
        self._disk_sig = None
        # Profile folder restored as a file (prod20-a):
        # standalone construction read routines as absent
        # and every record failed against the blocker;
        # only the panel sweep recovered it. Same
        # quarantine-preserve contract as other stores.
        self.state_dir_recovered = []
        try:
            from friday.atomic_io import ensure_state_dir
            self.state_dir_recovered = ensure_state_dir(
                self.path.parent)
        except Exception as exc:  # noqa: BLE001
            self.load_error = (
                "routines folder is not usable "
                f"({type(exc).__name__}); learned routines "
                "may not persist")
        self._load()

    def _sig(self):
        from friday.atomic_io import file_signature
        return file_signature(self.path)

    def _refresh_locked(self) -> None:
        """Adopt another instance's routines before reading
        or mutating. Owner + degraded second instance share
        routines.json; each used to save its boot snapshot
        whole, so a stale instance resurrecting an
        invalidated routine (replay of a layout already
        proven broken) or erasing a newly learned one was
        one unrelated record/mark away (prod7-a). Caller
        holds _lock; the interprocess lock serialises the
        reload against the other instance's save."""
        if self._quarantine_failed:
            return
        if self._sig() == self._disk_sig:
            return
        # Mid-run link/wrong-type swap (prod30-a): the
        # per-file lock refuses a hardlinked leaf and
        # resolves through a symlink, so healing inside
        # _load must run before that lock is taken; it
        # re-saves the in-memory routines over the
        # healed path instead of importing foreign ones.
        from friday.atomic_io import (
            is_hardlinked_file, is_link_like)
        if is_link_like(self.path) \
                or is_hardlinked_file(self.path) \
                or (self.path.exists()
                    and not self.path.is_file()):
            self._load()
            return
        from friday.atomic_io import interprocess_lock
        with interprocess_lock(self.path):
            if self._sig() != self._disk_sig:
                self._load()

    def _quarantine_corrupt(self, exc: BaseException,
                            expected_sig) -> bool:
        """False when the corrupt file is no longer on
        disk (peer instance quarantined it and may have
        recorded fresh routines): moving that fresh store
        aside erased them, and wedging quarantine-failed
        over an absent file refused every later record
        (prod11-a). Caller reloads."""
        self._routines = {}   # corrupt store never blocks JARVIS
        try:
            from friday.atomic_io import quarantine_move
            # A link is foreign state here (never read
            # through it): moving the link aside is the
            # recovery, its target stands untouched.
            dest = quarantine_move(
                self.path, expected_sig, allow_symlink=True) \
                if self.path.is_symlink() else \
                quarantine_move(self.path, expected_sig)
        except Exception as q_exc:  # noqa: BLE001
            self._quarantine_failed = True
            self.load_error = (
                f"routines.json was corrupt "
                f"({type(exc).__name__}) and could not be "
                f"quarantined ({type(q_exc).__name__}); "
                "started with no learned routines and "
                "refusing to overwrite the corrupt file")
            return True
        if dest is None:
            return False
        self._quarantine_failed = False
        self._disk_sig = None
        self.quarantined = dest.name
        self.load_error = (
            f"routines.json was corrupt "
            f"({type(exc).__name__}); quarantined to "
            f"{dest.name} and started with no learned "
            "routines; other profile data untouched")
        return True

    def _load(self, _attempt: int = 0) -> None:
        # Wrong-type/linked routines file (prod20-a): a
        # folder/FIFO/link restored over routines.json
        # read as absent standalone (silent empty, every
        # record failing raw), a link to a file imported
        # foreign routines and then refused every save,
        # and a mid-run swap silently erased the learned
        # routines in memory on refresh. Quarantine the
        # blocker (preserved, target untouched) exactly
        # once; a mid-run swap re-saves the in-memory
        # routines so they survive the recovery.
        try:
            from friday.atomic_io import (
                recover_linked_or_wrong_type_state_file)
            dest = recover_linked_or_wrong_type_state_file(
                self.path)
        except Exception as exc:  # noqa: BLE001
            self._quarantine_failed = True
            self.load_error = (
                "routines.json is not a regular file and "
                "could not be quarantined "
                f"({type(exc).__name__}); refusing to "
                "overwrite it")
            self._disk_sig = self._sig()
            return
        if dest is not None:
            self._quarantine_failed = False
            self.quarantined = dest.name
            self.load_error = (
                "routines.json was not a regular file; "
                f"quarantined to {dest.name} (contents "
                "preserved) so routines can persist again")
            if self._routines:
                try:
                    self._save()
                except Exception as exc:  # noqa: BLE001
                    self.load_error += (
                        "; learned routines kept in memory "
                        "but could not be re-saved "
                        f"({type(exc).__name__})")
                    self._disk_sig = self._sig()
            else:
                self._disk_sig = None
            return
        if not self.path.is_file():
            self._routines = {}
            self._disk_sig = None
            return
        sig = self._sig()
        try:
            if self.path.is_symlink():
                raise OSError(
                    "routines.json is a symlink; refusing "
                    "to load routines from outside the "
                    "profile")
            from friday.bounded_io import read_text_capped

            class _DupDict(dict):
                """Object carrying duplicate keys (prod27-a):
                plain json.loads last-wins silently, so a
                merge/restore duplicate could resurrect an
                invalidated routine (valid:false then a
                second "valid":true) or swap its steps,
                with no notice -- every other state loader
                already refuses duplicate keys. Flag the
                object and let per-routine salvage drop
                exactly the poisoned entry."""
                dup_keys = frozenset()

            def _pairs(pairs):
                obj = _DupDict()
                seen = set()
                dups = set()
                for k, v in pairs:
                    if k in seen:
                        dups.add(k)
                    seen.add(k)
                    obj[k] = v
                obj.dup_keys = frozenset(dups)
                return obj

            class _BadNumber:
                pass

            def _has_dup(value, depth=0):
                if depth > 32:
                    return True
                if isinstance(value, _BadNumber):
                    return True
                if isinstance(value, _DupDict) \
                        and value.dup_keys:
                    return True
                if isinstance(value, dict):
                    return any(
                        _has_dup(v, depth + 1)
                        for v in value.values())
                if isinstance(value, list):
                    return any(
                        _has_dup(v, depth + 1) for v in value)
                return False

            def _parse_int(text):
                # A >4300-digit int raised in json.loads
                # and quarantined every routine with the
                # poisoned one (prod28-a); mark absurd
                # numbers so per-routine salvage drops
                # exactly that entry.
                return int(text) \
                    if len(text.lstrip("-")) <= 19 \
                    else _BadNumber()

            def _parse_float(text):
                value = float(text)
                return value if value == value \
                    and abs(value) != float("inf") \
                    else _BadNumber()

            _hooks = dict(
                object_pairs_hook=_pairs,
                parse_constant=lambda _c: _BadNumber(),
                parse_int=_parse_int,
                parse_float=_parse_float)
            _text = read_text_capped(self.path, 4194304)
            self._prefix_salvaged = False
            try:
                data = json.loads(_text, **_hooks)
                self._dup_routine_keys = frozenset(
                    getattr(data, "dup_keys", ())) \
                    if isinstance(data, dict) else frozenset()
            except (ValueError, RecursionError):
                # Truncated object (restore/copy cut
                # mid-entry): complete routines before
                # the cut survive, the torn tail is the
                # only loss, and the original is preserved
                # below before any heal/save (prod28-a).
                # A non-object shape re-raises into the
                # whole-file quarantine.
                if not _text.lstrip(
                        " \t\r\n\ufeff").startswith("{"):
                    raise
                from friday.bounded_io import (
                    salvage_json_object_prefix)
                data, _dups, _complete = \
                    salvage_json_object_prefix(
                        _text, **_hooks)
                if not data and not _complete:
                    # Zero complete entries salvaged is
                    # not a truncated store, it is a
                    # corrupt one ("{not json"): the
                    # copy+heal salvage path overwrote
                    # the live file beside a copy and
                    # bypassed the quarantine-move
                    # refusal when the move failed
                    # (suite65). Whole-file quarantine
                    # decides, fail-closed: a failed
                    # move refuses overwrite and the
                    # corrupt file stands as found.
                    raise
                self._dup_routine_keys = frozenset(_dups)
                self._prefix_salvaged = not _complete
            self._routine_has_dup = _has_dup
        except (ValueError, KeyError, TypeError, OSError) as exc:
            if not self._quarantine_corrupt(exc, sig) \
                    and _attempt < 2:
                self._load(_attempt + 1)
            return
        if not isinstance(data, dict):
            if not self._quarantine_corrupt(
                    ValueError(
                        "routines store is not an object"),
                    sig) and _attempt < 2:
                self._load(_attempt + 1)
            return
        # Salvage per routine: one corrupt entry must not
        # wipe every learned routine.
        self.load_error = ""
        routines: Dict[str, Routine] = {}
        dropped = 0
        for key, value in list(data.items())[:1000]:
            if key in self._dup_routine_keys \
                    or self._routine_has_dup(value):
                dropped += 1
                continue  # duplicate-key entry: ambiguous
            try:
                routine = Routine.from_dict(value)
            except (ValueError, KeyError, TypeError):
                dropped += 1
                continue
            if key != routine.goal_key:
                dropped += 1
                continue  # poisoned/mismatched identity mapping
            routines[routine.goal_key] = routine
        if len(data) > 1000:
            dropped += len(data) - 1000
        if getattr(self, "_prefix_salvaged", False):
            dropped += 1
        if dropped:
            # The next save rewrites the file without the
            # dropped entries: say so instead of letting
            # learned routines vanish silently.
            self.load_error = (
                f"{dropped} corrupt routine entr"
                f"{'y was' if dropped == 1 else 'ies were'} "
                "dropped on load; the remaining "
                f"{len(routines)} routine(s) were kept")
        self._routines = routines
        self._disk_sig = self._sig()
        if getattr(self, "_prefix_salvaged", False):
            # Preserve the truncated original before the
            # heal rewrites the live file, exactly once:
            # leaving it live re-salvaged and re-noticed
            # on every boot, and the next record would
            # have overwritten the torn tail's only copy.
            self._prefix_salvaged = False
            from friday.atomic_io import quarantine_copy
            _kept = quarantine_copy(self.path, 4194304)
            if _kept is None:
                self._quarantine_failed = True
                self.load_error += (
                    "; the truncated routines.json could "
                    "not be preserved, so routines will "
                    "not overwrite it")
            else:
                self.quarantined = _kept.name
                self.load_error += (
                    "; routines.json was truncated, the "
                    f"original was preserved as "
                    f"{_kept.name}")
                if self._sig() == sig:
                    try:
                        self._save()
                    except Exception as exc:  # noqa: BLE001
                        self.load_error += (
                            "; salvaged routines kept in "
                            "memory but could not be "
                            f"re-saved ({type(exc).__name__})")
                        self._disk_sig = self._sig()

    def _save(self) -> None:
        if self._quarantine_failed:
            raise OSError(
                "routines.json is corrupt and could not be "
                "quarantined; refusing to overwrite it")
        # Swapped to a folder/link between refresh and
        # save (prod20-a): recover the blocker instead
        # of failing the record raw against it.
        from friday.atomic_io import (
            recover_linked_or_wrong_type_state_file,
            write_text_atomic)
        dest = recover_linked_or_wrong_type_state_file(
            self.path)
        if dest is not None:
            self.quarantined = dest.name
            self.load_error = (
                "routines.json was not a regular file; "
                f"quarantined to {dest.name} (contents "
                "preserved) so routines can persist again")
        write_text_atomic(self.path, json.dumps(
            {k: r.to_dict() for k, r in self._routines.items()},
            indent=1))
        self._disk_sig = self._sig()

    @staticmethod
    def _key(goal: str):
        # record() stores the redacted goal; lookups must redact the
        # same way or a secret-bearing goal could never be found,
        # marked or invalidated again. An overlong goal has no
        # key: its truncated prefix could collide with a
        # different routine's goal (get/mark/invalidate).
        from friday.human.perception import (
            redact_secret_shapes as redact)
        if not isinstance(goal, str):
            return None
        normalised = " ".join(
            redact(goal).strip().lower().split())
        return normalised if len(normalised) <= 500 else None

    def get(self, goal: str) -> Optional[Routine]:
        with self._lock:
            self._refresh_locked()
            key = self._key(goal)
            routine = self._routines.get(key) if key else None
            if routine is None or routine.valid is not True \
                    or not isinstance(routine.steps, (list, tuple)) \
                    or not routine.steps:
                return None
            # Hand out a copy: replay mutates step layout hashes,
            # and that must not rewrite the stored routine in place.
            try:
                _copy = Routine.from_dict(routine.to_dict())
            except ValueError:
                return None  # corrupt stored routine: no replay
            # A mutated toggle/valid flag must not hand out a
            # routine whose copy is invalid or ungoverned.
            if _copy.valid is not True \
                    or _copy.toggle not in _KNOWN_TOGGLES:
                return None
            return _copy

    def record(self, goal: str, toggle: str,
               steps: List[RoutineStep]) -> Routine:
        from friday.human.perception import (
            contains_secret_shape,
            redact_secret_shapes as redact)
        from friday.secrets_text import contains_secret
        if not isinstance(goal, str) or not goal.strip() \
                or len(goal) > 20000 \
                or not isinstance(steps, (list, tuple)) or not steps \
                or len(steps) > 200 \
                or toggle not in _KNOWN_TOGGLES:
            raise ValueError("record needs a goal and bounded steps")
        if len(goal_key(redact(goal))) >= 500 \
                and len(" ".join(redact(goal).strip().lower()
                                 .split())) > 500:
            raise ValueError("goal too long to key a routine safely")
        clean = []
        for step in steps:
            if not all(isinstance(getattr(step, f, None), str)
                       for f in ("action", "target", "text",
                                 "expect")):
                raise ValueError("routine step fields must be text")
            _selector = getattr(step, "selector", "")
            _aria = getattr(step, "aria_label", "")
            if not step.action.strip() or len(step.action) > 60 \
                    or len(step.target) > 4000 \
                    or len(step.expect) > 4000 \
                    or len(step.text) > 20000 \
                    or (isinstance(_aria, str)
                        and len(_aria) > 4000) \
                    or (isinstance(_selector, str)
                        and len(_selector) > 4000):
                raise ValueError("routine step field too long")
            text = redact(step.text)
            if contains_secret(step.text) or \
                    contains_secret_shape(step.text) or \
                    _password_target(step.target):
                text = ""  # secrets never persist in routines
            if goal_key(goal).startswith("dm:") \
                    and str(step.action).strip().lower() == "type":
                # A DM message is a slot, not muscle memory: the
                # draft/send trajectory may be learned, the private
                # message text never persists in routines.json.
                text = ""
            selector = getattr(step, "selector", "") or ""
            if not isinstance(selector, str):
                selector = ""
            if contains_secret(selector) or \
                    contains_secret_shape(selector) or \
                    _password_target(step.target) or (
                    goal_key(goal).startswith("dm:")
                    and str(step.action).strip().lower() == "type"):
                selector = ""  # selector must never encode a secret
            else:
                selector = redact(selector)
                if len(selector) > 4000:
                    raise ValueError("routine selector too long")
            aria = getattr(step, "aria_label", "") or ""
            if not isinstance(aria, str) or contains_secret(aria) \
                    or contains_secret_shape(aria):
                aria = ""
            if len(redact(step.target)) > 4000 \
                    or len(redact(step.expect)) > 4000 \
                    or len(text) > 20000 \
                    or len(redact(aria)) > 4000:
                # Redaction expansion past a cap must refuse,
                # never persist a truncated identity.
                raise ValueError("routine step field too long")
            clean.append(RoutineStep(
                action=str(step.action).strip().lower(), target=redact(step.target),
                text=text, expect="" if goal_key(goal).startswith(
                    "dm:") and str(step.action).strip().lower() == "type"
                else redact(step.expect),
                layout_hash=(step.layout_hash
                             if isinstance(step.layout_hash, str)
                             and len(step.layout_hash) <= 200
                             else ""),
                exact=getattr(step, "exact", False) is True,
                preserve_draft=getattr(
                    step, "preserve_draft", False) is True,
                # Preserve the frozen-gate evidence + step
                # semantics: dropping aria_label/optional
                # silently changed what replay would do.
                aria_label=redact(aria),
                allow_submit_keys=getattr(
                    step, "allow_submit_keys", False) is True,
                optional=getattr(step, "optional", False) is True,
                selector=selector))
        with self._lock:
            from friday.atomic_io import interprocess_lock
            with interprocess_lock(self.path):
                self._refresh_locked()
                return self._record_locked(goal, clean, toggle)

    def _record_locked(self, goal, clean, toggle) -> Routine:
        key = self._key(goal)
        prior = self._routines.get(key)
        _evicted = None
        if key not in self._routines \
                and len(self._routines) >= 1000:
            oldest = min(
                self._routines.values(),
                key=lambda r: r.updated_at
                if isinstance(r.updated_at, (int, float))
                and not isinstance(r.updated_at, bool)
                and math.isfinite(float(r.updated_at))
                else 0.0)
            _evicted = self._routines.pop(
                oldest.goal_key, None)
        routine = Routine(
            goal_key=key,
            toggle=toggle,
            steps=clean,
            successes=(min(1000000, prior.successes + 1)
                       if prior and isinstance(
                           prior.successes, int)
                       and not isinstance(
                           prior.successes, bool)
                       and prior.successes >= 0 else 1),
            failures=0)
        self._routines[routine.goal_key] = routine
        try:
            self._save()
        except Exception:
            # Disk and memory must not diverge silently.
            if prior is not None:
                self._routines[key] = prior
            else:
                self._routines.pop(key, None)
            if _evicted is not None:
                self._routines[_evicted.goal_key] = _evicted
            raise
        return Routine.from_dict(routine.to_dict())

    def mark(self, goal: str, *, success: bool) -> None:
        with self._lock:
            from friday.atomic_io import interprocess_lock
            with interprocess_lock(self.path):
                self._refresh_locked()
                return self._mark_locked(goal, success=success)

    def _mark_locked(self, goal: str, *, success: bool) -> None:
        if success is not True and success is not False:
            return  # malformed verdict changes nothing
        key = self._key(goal)
        routine = self._routines.get(key) if key else None
        if routine is None:
            return
        _snapshot = Routine.from_dict(routine.to_dict())
        if success:
            routine.successes = min(1000000, routine.successes + 1) \
                if isinstance(routine.successes, int) \
                and not isinstance(routine.successes, bool) \
                and routine.successes >= 0 else 1
            routine.failures = 0
        else:
            routine.failures = min(1000000, routine.failures + 1) \
                if isinstance(routine.failures, int) \
                and not isinstance(routine.failures, bool) \
                and routine.failures >= 0 else 1
            # Two straight failures = layout probably changed for good.
            if routine.failures >= 2:
                routine.valid = False
        routine.updated_at = time.time()
        try:
            self._save()
        except Exception:
            self._routines[routine.goal_key] = _snapshot
            raise

    def invalidate(self, goal: str) -> None:
        with self._lock:
            from friday.atomic_io import interprocess_lock
            with interprocess_lock(self.path):
                self._refresh_locked()
                return self._invalidate_locked(goal)

    def _invalidate_locked(self, goal: str) -> None:
        key = self._key(goal)
        routine = self._routines.get(key) if key else None
        if routine is not None:
            _snapshot = Routine.from_dict(routine.to_dict())
            routine.valid = False
            routine.updated_at = time.time()
            try:
                self._save()
            except Exception:
                self._routines[routine.goal_key] = _snapshot
                raise

    def list(self) -> List[Routine]:
        with self._lock:
            self._refresh_locked()
            # Copies: callers must not mutate stored routines.
            copies = []
            for r in self._routines.values():
                try:
                    copies.append(Routine.from_dict(r.to_dict()))
                except ValueError:
                    continue  # corrupt entry listed as absent
            return sorted(copies, key=lambda r: r.goal_key)
