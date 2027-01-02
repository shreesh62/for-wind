"""Profile model: one user, one profile, nothing personal hard-coded.

The engine ships generic. Everything personal -- who you are, what you call
the assistant, your wake phrase, language, autonomy preset and the nine
broad capability toggles -- lives in a profile folder the user owns.
A friend installs the identical software, runs onboarding, and gets
*their* JARVIS. No names, paths or keys exist in code.
"""

from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Dict, List, Optional


def _has_lone_surrogate(value: Any) -> bool:
    # A lone surrogate (JSON \ud800 escape from the panel
    # API) has no UTF-8/TOML form: validate() passed it
    # and save() then crashed raw mid-write with
    # UnicodeEncodeError instead of a typed problem
    # (prod26-a).
    return isinstance(value, str) and any(
        0xD800 <= ord(c) <= 0xDFFF for c in value)


def _strict_int(value: Any, what: str) -> int:
    """Profile numbers must already be numbers: a float 2.9 must
    not truncate to a toggle level, "2"/True must not coerce."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{what} must be an integer, got "
                         f"{type(value).__name__}")
    return value


def _strict_str(value: Any, what: str, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{what} must be a string, got "
                         f"{type(value).__name__}")
    return value


class AutonomyLevel(IntEnum):
    """How freely JARVIS may act inside one broad capability."""

    OFF = 0      # capability disabled entirely
    ASK = 1      # one-time approval, then a standing rule can be created
    NOTIFY = 2   # act, but announce what was done
    FREE = 3     # act without bothering the user


# The nine broad toggles. Deliberately coarse: "Should JARVIS use email?
# Yes." -- then it just works inside that yes. No per-site micro-toggles.
TOGGLES: Dict[str, str] = {
    "browser": "Use the web browser (real Chrome profile)",
    "email": "Use email (in the browser, like a human)",
    "files": "Read, create and organise files",
    "messaging": "Send and read messages",
    "coding": "Write and run code",
    "shopping_payments": "Shop and pay (payments always exact-approve)",
    "voice_listening": "Listen for the wake phrase",
    "proactive_scheduled": "Scheduled and proactive work",
    "system_control": "Control apps and system settings",
}

# Presets map each toggle to a level. Every cell is overridable in the UI;
# presets are just a sane starting point. Two hard floors, not
# preferences: payments stay ASK in every preset, and voice_listening
# stays OFF in every preset -- a preset (or a fresh profile) must never
# open the microphone. Listening starts only after the user explicitly
# turns the voice toggle on; that opt-in is persisted per profile.
PRESETS: Dict[str, Dict[str, AutonomyLevel]] = {
    "cautious": {
        "browser": AutonomyLevel.NOTIFY,
        "email": AutonomyLevel.ASK,
        "files": AutonomyLevel.NOTIFY,
        "messaging": AutonomyLevel.ASK,
        "coding": AutonomyLevel.ASK,
        "shopping_payments": AutonomyLevel.ASK,
        "voice_listening": AutonomyLevel.OFF,
        "proactive_scheduled": AutonomyLevel.ASK,
        "system_control": AutonomyLevel.ASK,
    },
    "balanced": {
        "browser": AutonomyLevel.FREE,
        "email": AutonomyLevel.NOTIFY,
        "files": AutonomyLevel.FREE,
        "messaging": AutonomyLevel.NOTIFY,
        "coding": AutonomyLevel.FREE,
        "shopping_payments": AutonomyLevel.ASK,
        "voice_listening": AutonomyLevel.OFF,
        "proactive_scheduled": AutonomyLevel.NOTIFY,
        "system_control": AutonomyLevel.ASK,
    },
    "limitless": {
        "browser": AutonomyLevel.FREE,
        "email": AutonomyLevel.FREE,
        "files": AutonomyLevel.FREE,
        "messaging": AutonomyLevel.FREE,
        "coding": AutonomyLevel.FREE,
        "shopping_payments": AutonomyLevel.ASK,
        "voice_listening": AutonomyLevel.OFF,
        "proactive_scheduled": AutonomyLevel.FREE,
        "system_control": AutonomyLevel.NOTIFY,
    },
}

DEFAULT_PRESET = "balanced"
# Highest profile schema this build understands. A newer file
# must refuse loudly instead of loading partially and then
# being re-saved with its unknown fields silently dropped.
CURRENT_SCHEMA_VERSION = 1


def _migrated_settings(raw: Any) -> "tuple[Dict[str, Any], list]":
    # Local import: registry imports nothing from model, but keep
    # the dependency one-way and lazy regardless.
    from friday.profile.registry import migrate_settings
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        # Silently treating a corrupt settings value as "no
        # settings" resets every preference without a trace.
        raise ValueError("profile settings must be an object")
    migrated, notes = migrate_settings(dict(raw))
    # One corrupt number (TOML nan/inf, a >64-bit int from an
    # import) must not brick every future save: validate()
    # rejects the whole profile, so a single bad setting made
    # even toggle flips fail forever. Drop just the corrupt
    # value; the registry default applies, exactly like a
    # corrupt toggle override failing safe on load.
    def _clean(value, depth=0):
        if depth > 8:
            return None, False
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                cleaned, keep = _clean(item, depth + 1)
                if keep:
                    out[key] = cleaned
            return out, True
        if isinstance(value, (list, tuple)):
            out = []
            for item in value:
                cleaned, keep = _clean(item, depth + 1)
                if keep:
                    out.append(cleaned)
            return out, True
        if isinstance(value, bool):
            return value, True
        if isinstance(value, float):
            return value, math.isfinite(value)
        if isinstance(value, int):
            return value, abs(value) <= 2 ** 63 - 1
        return value, True

    cleaned, _keep = _clean(migrated)
    return (cleaned if isinstance(cleaned, dict) else {}), notes
_SLUG_RE = re.compile(r"[^a-z0-9]+")


_RESERVED_SLUGS = frozenset(
    ("con", "prn", "aux", "nul")
    + tuple(f"com{i}" for i in range(1, 10))
    + tuple(f"lpt{i}" for i in range(1, 10)))


def slugify(name: str) -> str:
    if not isinstance(name, str):
        name = ""
    slug = _SLUG_RE.sub("-", name.strip().lower()).strip("-")
    if len(slug) > 64:
        # Bounded folder name; hash suffix keeps long names
        # that share a prefix in distinct folders.
        import hashlib
        digest = hashlib.sha256(
            name.strip().encode()).hexdigest()[:8]
        slug = slug[:55].strip("-") + "-" + digest
    if slug and slug not in _RESERVED_SLUGS:
        return slug
    import hashlib
    digest = hashlib.sha256(name.strip().encode()).hexdigest()[:8]
    return f"profile-{digest}"


def _expiry_problem(value: str) -> bool:
    from datetime import datetime
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return True
    return False


@dataclass
class StandingRule:
    """A one-time approval remembered: 'always allow this, within limits'.

    Created when the user approves an action and chooses "always allow".
    This is the autonomy engine: approvals make JARVIS *more* autonomous
    over time instead of asking forever.
    """

    toggle: str
    action_pattern: str = "*"          # fnmatch pattern over the action name
    cap: Optional[float] = None        # e.g. max payment amount, if relevant
    expires_at: Optional[str] = None   # ISO-8601, optional
    note: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    # Exact target/detail the approval was for (crazy195):
    # "always" for one recipient must not allow the same
    # action text to a different recipient named only in the
    # approval detail. Empty = no separate target was bound.
    target: str = ""

    def to_dict(self) -> Dict[str, Any]:
        # Re-typed vs post-construction mutation: a corrupt
        # cap/expiry/note must not serialise as a live rule.
        def _text(value, limit):
            if not isinstance(value, str):
                return ""
            # Serialisation boundary: a secret-shaped
            # action/note/id must not reach the panel,
            # export or profile.toml verbatim.
            from friday.secrets_text import contains_secret
            if contains_secret(value):
                try:
                    from friday.escalation.core import redact
                    value = redact(value)
                except Exception:  # noqa: BLE001
                    value = "[redacted]"
            return value[:limit]
        d: Dict[str, Any] = {
            "id": _text(self.id, 128),
            "toggle": _text(self.toggle, 64),
            "action_pattern": _text(self.action_pattern, 2000),
        }
        cap = self.cap
        if isinstance(cap, (int, float)) \
                and not isinstance(cap, bool):
            try:
                cap = float(cap)
            except OverflowError:
                cap = None
            if cap is not None and math.isfinite(cap) and cap > 0:
                d["cap"] = cap
        if isinstance(self.expires_at, str) \
                and len(self.expires_at) <= 64 \
                and not _expiry_problem(self.expires_at):
            d["expires_at"] = self.expires_at
        if isinstance(self.note, str) and self.note:
            d["note"] = _text(self.note, 500)
        if isinstance(self.target, str) and self.target:
            d["target"] = _text(self.target, 2000)
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "StandingRule":
        if not isinstance(d, dict):
            raise ValueError("standing rule must be an object")
        cap = d.get("cap")
        if cap is not None:
            # A cap is a money bound: "nan"/"5"/True must never
            # coerce into one (NaN compares false against every
            # amount, i.e. an unlimited rule).
            if isinstance(cap, bool) or not isinstance(
                    cap, (int, float)):
                raise ValueError("standing rule cap must be a number")
            try:
                cap = float(cap)
            except OverflowError:
                raise ValueError(
                    "standing rule cap out of range") from None
            if not math.isfinite(cap) or cap <= 0:
                raise ValueError(
                    "standing rule cap must be finite and positive")
        expires = d.get("expires_at")
        if expires is not None and (
                not isinstance(expires, str)
                or len(expires) > 64
                or _expiry_problem(expires)):
            raise ValueError("standing rule expires_at must be "
                             "an ISO string or null")
        toggle = _strict_str(d.get("toggle"),
                             "standing rule toggle")
        if toggle not in TOGGLES:
            raise ValueError("standing rule for unknown toggle")
        pattern = _strict_str(
            d.get("action_pattern", "*"), "action_pattern", "*")
        if not pattern.strip() or len(pattern) > 2000:
            raise ValueError(
                "standing rule action_pattern must be "
                "1..2000 chars")
        note = _strict_str(d.get("note", ""),
                           "standing rule note")
        rule_id = _strict_str(d.get("id"), "standing rule id")
        target = d.get("target", "")
        if not isinstance(target, str) or len(target) > 2000:
            raise ValueError(
                "standing rule target must be a string "
                "of at most 2000 chars")
        if len(note) > 500 or len(rule_id) > 128:
            raise ValueError("standing rule text field too long")
        return cls(
            toggle=toggle,
            action_pattern=pattern,
            cap=cap,
            expires_at=expires,
            note=note,
            id=rule_id or uuid.uuid4().hex[:12],
            target=target,
        )


def _settings_value_problem(value: Any, *, depth: int) -> str:
    """Settings round-trip through TOML: only finite, plainly
    typed values may be saved. NaN/inf defeat registry bounds,
    and arbitrary objects crash the TOML writer mid-save."""
    if depth > 8:
        return "settings nested too deeply"
    if isinstance(value, dict):
        if len(value) > 512:
            return "settings has too many keys"
        for k, v in value.items():
            if not isinstance(k, str) or len(k) > 200 \
                    or _has_lone_surrogate(k):
                return "settings keys must be short strings"
            bad = _settings_value_problem(v, depth=depth + 1)
            if bad:
                return bad
        return ""
    if isinstance(value, (list, tuple)):
        if len(value) > 512:
            return "settings list too long"
        for v in value:
            bad = _settings_value_problem(v, depth=depth + 1)
            if bad:
                return bad
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, str):
        if _has_lone_surrogate(value):
            return "settings string contains a lone surrogate"
        return "" if len(value) <= 20000 else \
            "settings string too long"
    if isinstance(value, int):
        return "" if abs(value) <= 2 ** 63 - 1 else \
            "settings integer out of TOML 64-bit range"
    if isinstance(value, float):
        return "" if math.isfinite(value) else \
            "settings numbers must be finite (no NaN/inf)"
    return f"settings value of type {type(value).__name__} " \
        "cannot be stored in a profile"


_IDENTITY_TEMPLATE_SEGMENTS = {
    "your", "insert", "enter", "add", "put", "replace",
    "name", "here", "unknown", "pending", "tbd", "tba",
    "tbc", "not", "configured", "awaiting", "placeholder",
    "change", "me", "unconfigured", "provided",
    # crazy246: fixme/nil/void/absent/in-progress are
    # the same not-yet-set identity as unknown.
    "fixme", "nil", "void", "absent", "in", "progress",
    # crazy264: not-applicable and secretkey likewise.
    "applicable", "secretkey",
    # crazy285: changethis/not-given/unspecified/omitted/
    # censored/concealed/zero are the same filler identity.
    "changethis", "given", "unspecified", "omitted",
    "censored", "concealed", "zero",
    # crazy302: incomplete/unfilled likewise.
    "incomplete", "unfilled",
    # crazy338: not-available/unavailable/to-be-decided
    # and obscured/withheld/suppressed/blacked-out are
    # the same filler identity.
    "available", "unavailable", "to", "be", "decided",
    "obscured", "withheld", "suppressed", "blacked",
    "out",
    # crazy356: not-known/not-disclosed/undisclosed/
    # removed are the same filler identity.
    "known", "disclosed", "undisclosed", "removed",
}


def _placeholder_identity(value) -> bool:
    """Template/not-yet-set words are not an identity
    (crazy230): "unknown", "not configured", "your name
    here" and a punctuation-only name slug into a folder
    and backup identity exactly like change-me did.
    Segment-anchored, so Penny/Pendington stay names."""
    import re as _re
    text = value.strip().lower()
    if not text:
        return False
    if not any(c.isalnum() for c in text):
        return True
    segments = [seg for seg in _re.split(r"[-_./ ]+", text)
                if seg]
    if len(segments) >= 3 and segments[0] in (
            "your", "insert", "enter") and \
            segments[-1] == "here":
        return True
    # Numbered weak-password templates (crazy264):
    # pass123 as a wake phrase is a placeholder, not
    # an identity.
    if _re.fullmatch(
            r"(?:pass|passwd|pwd|password|secret|admin|"
            # crazy285: world/computer/internet/baseball/
            # killer/donald/temporary numbered weak
            # passwords are the same placeholder identity.
            r"world|computer|internet|baseball|killer|"
            r"donald|temporary|mykey|"
            # crazy302: change/harley/ranger/buster/
            # soccer/hockey/george/tigger/andrew/joshua/
            # nicole/anthony/justin/andrea/pokemon/
            # naruto/lol/private numbered weak passwords
            # are the same placeholder identity.
            r"change|harley|ranger|buster|soccer|hockey|"
            r"george|tigger|andrew|joshua|nicole|anthony|"
            r"justin|andrea|pokemon|naruto|lol|private|"
            # crazy320: michelle/matthew/ginger/diamond/
            # golden/silver/season/weekday/place/cricket
            # numbered weak passwords likewise.
            r"michelle|matthew|ginger|diamond|golden|"
            r"silver|summer|winter|autumn|spring|monday|"
            r"tuesday|wednesday|thursday|friday|saturday|"
            r"sunday|india|mumbai|delhi|cricket|sachin|"
            r"virat|dhoni|"
            # crazy338: robert/james/john/mary, sports,
            # places, animals, colours and foods numbered
            # weak passwords likewise.
            r"robert|james|john|mary|tennis|golf|"
            r"kabaddi|pune|nashik|chennai|kolkata|"
            r"bangalore|kerala|tiger|panda|purple|"
            r"orange|pizza|coffee|chocolate|"
            # crazy356: sarah/ashley, badminton/
            # volleyball, more places, green/yellow,
            # brands and months likewise.
            r"sarah|ashley|taylor|badminton|volleyball|"
            r"ahmedabad|lucknow|surat|indore|bhopal|"
            r"patna|rabbit|green|yellow|samsung|iphone|"
            r"android|windows|google|yahoo|hotmail|"
            r"gmail|january|february|march|april|june|"
            r"july|august|september|october|november|"
            r"december)"
            r"\d+", text):
        return True
    return bool(segments) and all(
        seg in _IDENTITY_TEMPLATE_SEGMENTS
        for seg in segments)


@dataclass
class Profile:
    """Everything personal about one user's JARVIS. Pure data, no secrets.

    Secrets never live here: credentials go to the OS keychain through
    the credential broker (see credentials.py). Exporting a profile can
    therefore never leak a password.
    """

    user_name: str = ""
    assistant_name: str = "Jarvis"
    wake_phrase: str = "Hey Jarvis"
    language: str = "en"
    autonomy_preset: str = DEFAULT_PRESET
    # Per-toggle level overrides; absent = preset value.
    toggle_levels: Dict[str, int] = field(default_factory=dict)
    # Extra settings declared by modules through the settings registry.
    settings: Dict[str, Any] = field(default_factory=dict)
    standing_rules: List[StandingRule] = field(default_factory=list)
    schema_version: int = 1
    # Load-time settings migration notes, for the panel's
    # visible settings view. Never serialised: once saved, the
    # migrated settings themselves are the record.
    settings_migration_notes: List[str] = field(
        default_factory=list, repr=False, compare=False)

    # -- toggles ---------------------------------------------------------
    def _preset(self) -> Dict[str, AutonomyLevel]:
        # A corrupt preset (unhashable, non-string, unknown) must
        # not crash every gate check: fall back to the default
        # preset, whose voice_listening is OFF like every preset.
        preset = self.autonomy_preset
        if isinstance(preset, str) and preset in PRESETS:
            return PRESETS[preset]
        return PRESETS[DEFAULT_PRESET]

    def level(self, toggle: str) -> AutonomyLevel:
        if not isinstance(toggle, str) or toggle not in TOGGLES:
            raise KeyError("unknown toggle")  # caller data: never echo it (crazy246)
        levels = self.toggle_levels
        if isinstance(levels, dict) and toggle in levels:
            raw = levels[toggle]
            # A present-but-corrupt override ("false"/True/2.9/
            # 99/NaN/...) is not consent and must not crash the
            # gate: fail safe to OFF. Only a real int level in
            # range (AutonomyLevel included) counts.
            if isinstance(raw, bool) or not isinstance(raw, int):
                return AutonomyLevel.OFF
            try:
                return AutonomyLevel(raw)
            except ValueError:
                return AutonomyLevel.OFF
        return self._preset()[toggle]

    def is_enabled(self, toggle: str) -> bool:
        return self.level(toggle) > AutonomyLevel.OFF

    def explicitly_enabled(self, toggle: str) -> bool:
        """True only when the user personally turned this toggle on.

        The persisted per-toggle override is the opt-in record: a
        preset value alone never counts. Voice autostart gates on
        this, so a fresh profile (any preset) cannot open the mic
        before the user opts in through the panel/chat toggle.
        """
        if not isinstance(toggle, str) or toggle not in TOGGLES:
            raise KeyError("unknown toggle")  # caller data: never echo it (crazy246)
        levels = self.toggle_levels
        return isinstance(levels, dict) and toggle in levels and \
            self.level(toggle) > AutonomyLevel.OFF

    def set_level(self, toggle: str, level: AutonomyLevel) -> None:
        if not isinstance(toggle, str) or toggle not in TOGGLES:
            raise KeyError("unknown toggle")  # caller data: never echo it (crazy246)
        # bool is an int subclass: True must not become ASK, and
        # a float 2.9 must not truncate to NOTIFY.
        if isinstance(level, bool) or not isinstance(level, int):
            raise ValueError("toggle level must be an integer")
        if not isinstance(self.toggle_levels, dict):
            self.toggle_levels = {}
        self.toggle_levels[toggle] = int(AutonomyLevel(level))

    def set_enabled(self, toggle: str, enabled: bool) -> None:
        """The simple on/off the UI shows; on = preset level (or NOTIFY).

        Either way the choice is written as an explicit per-toggle
        override, so it persists across restarts -- for
        voice_listening that override is the mic opt-in record."""
        if not isinstance(enabled, bool):
            # "false"/1 must never read as consent/opt-in.
            raise ValueError("enabled must be a boolean")
        if enabled:
            if not isinstance(toggle, str) or toggle not in TOGGLES:
                raise KeyError("unknown toggle")  # caller data: never echo it (crazy246)
            if not isinstance(self.toggle_levels, dict):
                self.toggle_levels = {}
            lvl = self._preset()[toggle]
            self.set_level(toggle, lvl if lvl > AutonomyLevel.OFF
                           else AutonomyLevel.NOTIFY)
        else:
            self.set_level(toggle, AutonomyLevel.OFF)

    def apply_preset(self, preset: str) -> None:
        if not isinstance(preset, str) or preset not in PRESETS:
            raise ValueError("unknown preset")  # caller data: never echo it (crazy246)
        self.autonomy_preset = preset
        # A preset neither grants nor revokes mic consent: an
        # explicit voice_listening choice (on or off) survives a
        # preset switch; every other toggle resets to the preset.
        voice = self.toggle_levels.get("voice_listening") \
            if isinstance(self.toggle_levels, dict) else None
        # Corrupt voice value ("false"/True) is not an explicit
        # choice; dropping it fails closed to preset OFF.
        if isinstance(voice, bool) or not isinstance(voice, int) \
                or not (0 <= voice <= 3):
            voice = None
        self.toggle_levels = ({} if voice is None else
                              {"voice_listening": voice})

    # -- serialisation ---------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        problems = self.validate()
        if problems:
            # Never serialise corrupt consent (True -> ASK) or
            # crash on a non-dict section: refuse like save().
            raise ValueError("; ".join(problems[:5]))
        return {
            "schema_version": self.schema_version,
            "identity": {
                "user_name": self.user_name,
                "assistant_name": self.assistant_name,
                "wake_phrase": self.wake_phrase,
                "language": self.language,
            },
            "autonomy": {
                "preset": self.autonomy_preset,
                "toggles": {k: int(v) for k, v in self.toggle_levels.items()},
            },
            # Deep copy: mutating the exported dict must not
            # rewrite the live profile's nested settings.
            "settings": __import__("copy").deepcopy(self.settings),
            "standing_rules": [r.to_dict() for r in self.standing_rules],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Profile":
        if not isinstance(d, dict):
            raise ValueError("profile must be an object")
        identity = d.get("identity")
        autonomy = d.get("autonomy")
        # Corrupt falsy sections (0/"") are not "absent": only a
        # missing/null section defaults, anything else must be
        # an object or the profile is refused as corrupt.
        identity = {} if identity is None else identity
        autonomy = {} if autonomy is None else autonomy
        if not isinstance(identity, dict) or not isinstance(
                autonomy, dict):
            raise ValueError("profile identity/autonomy must be "
                             "objects")
        if not identity and any(k in d for k in (
                "user_name", "assistant_name", "wake_phrase",
                "language")):
            # Legacy flat shape (identity fields at top level):
            # migrate it instead of silently importing an
            # anonymous profile that load() then refuses.
            identity = {k: d[k] for k in (
                "user_name", "assistant_name", "wake_phrase",
                "language") if k in d}
        schema_version = _strict_int(
            d.get("schema_version", 1), "schema_version")
        if schema_version < 1 or \
                schema_version > CURRENT_SCHEMA_VERSION:
            raise ValueError(
                f"unsupported profile schema_version "
                f"{schema_version} (this build understands "
                f"1..{CURRENT_SCHEMA_VERSION}); refusing to load "
                "and silently drop unknown fields on re-save")
        preset = _strict_str(autonomy.get("preset", DEFAULT_PRESET),
                             "autonomy preset", DEFAULT_PRESET)
        if preset not in PRESETS:
            raise ValueError(f"unknown autonomy preset in profile: {preset!r}")
        raw_toggles = autonomy.get("toggles")
        raw_toggles = {} if raw_toggles is None else raw_toggles
        if not isinstance(raw_toggles, dict):
            raise ValueError("profile autonomy.toggles must be "
                             "an object")
        toggles = {}
        for k, v in raw_toggles.items():
            if not isinstance(k, str) or k not in TOGGLES:
                raise ValueError("unknown toggle in profile")
            toggles[k] = int(AutonomyLevel(
                _strict_int(v, f"toggle {k} level")))
        raw_rules = d.get("standing_rules")
        raw_rules = [] if raw_rules is None else raw_rules
        if isinstance(raw_rules, list) and len(raw_rules) > 256:
            raise ValueError("too many standing rules in profile")
        if not isinstance(raw_rules, list):
            raise ValueError("profile standing_rules must be a list")
        rules = [StandingRule.from_dict(r) for r in raw_rules]
        _settings, _notes = _migrated_settings(
            d.get("settings", {}))
        rule_ids = [r.id for r in rules]
        if len(set(rule_ids)) != len(rule_ids):
            raise ValueError("duplicate standing rule id")
        return cls(
            user_name=_strict_str(identity.get("user_name", ""),
                                  "user_name"),
            assistant_name=_strict_str(
                identity.get("assistant_name", "Jarvis"),
                "assistant_name", "Jarvis"),
            wake_phrase=_strict_str(
                identity.get("wake_phrase", "Hey Jarvis"),
                "wake_phrase", "Hey Jarvis"),
            language=_strict_str(identity.get("language", "en"),
                                 "language", "en"),
            autonomy_preset=preset,
            toggle_levels=toggles,
            settings=_settings,
            standing_rules=rules,
            schema_version=schema_version,
            settings_migration_notes=_notes,
        )

    def validate(self) -> List[str]:
        """Human-readable problems; empty list means valid.

        Everything save() writes must load() back: a profile
        that validates here but is refused on next boot (empty
        identity, out-of-range toggle, NaN setting) is a
        self-inflicted corrupt profile."""
        problems: List[str] = []
        for field_name in ("user_name", "assistant_name",
                           "wake_phrase", "language",
                           "autonomy_preset"):
            if not isinstance(getattr(self, field_name), str):
                problems.append(f"{field_name} must be a string")
        if problems:
            return problems
        for field_name in ("user_name", "assistant_name",
                           "wake_phrase", "language",
                           "autonomy_preset"):
            if _has_lone_surrogate(getattr(self, field_name)):
                problems.append(
                    f"{field_name} contains a lone surrogate")
        if not self.user_name.strip():
            problems.append("user_name must not be empty")
        if self.user_name != self.user_name.strip() or \
                any(c in self.user_name for c in "<>\\/") or \
                ".." in self.user_name or \
                any(ord(c) < 32 or ord(c) == 127
                    for c in self.user_name):
            problems.append("user_name contains invalid characters")
        if any(ord(c) < 32 or ord(c) == 127
               for c in (self.assistant_name + self.wake_phrase)):
            problems.append("assistant_name/wake_phrase contains "
                            "control characters")
        # A secret pasted as a name would leak through the
        # profile folder slug, backup manifest identity and
        # every profile view: names are labels, not values.
        from friday.secrets_text import contains_secret
        from friday.placeholder_keys import is_redacted_marker
        for field_name in ("user_name", "assistant_name",
                           "wake_phrase"):
            value = getattr(self, field_name)
            if contains_secret(value):
                problems.append(
                    f"{field_name} carries a secret value")
            elif is_redacted_marker(value) or \
                    _placeholder_identity(value):
                # A display marker / template placeholder is
                # not an identity (crazy210): it would slug
                # into a folder and backup identity.
                problems.append(
                    f"{field_name} is a placeholder, "
                    "not a name")
        if len(self.user_name) > 80 or len(self.assistant_name) > 80 \
                or len(self.wake_phrase) > 80:
            problems.append("names and wake phrase must be <= 80 chars")
        if self.language not in ("en", "hi", "mr", "hinglish"):
            problems.append("unknown language")
        if not self.assistant_name.strip():
            problems.append("assistant_name must not be empty")
        if not self.wake_phrase.strip():
            problems.append("wake_phrase must not be empty")
        if self.autonomy_preset not in PRESETS:
            problems.append("unknown autonomy preset")
        if isinstance(self.schema_version, bool) or not isinstance(
                self.schema_version, int) or not (
                1 <= self.schema_version <= CURRENT_SCHEMA_VERSION):
            problems.append("unsupported schema_version")
        if not isinstance(self.toggle_levels, dict):
            problems.append("toggle_levels must be an object")
        else:
            for toggle, level in self.toggle_levels.items():
                if toggle not in TOGGLES:
                    problems.append("unknown toggle")
                elif isinstance(level, bool) or not isinstance(
                        level, int) or not (
                        int(AutonomyLevel.OFF) <= level
                        <= int(AutonomyLevel.FREE)):
                    problems.append(
                        f"toggle {toggle} level must be an "
                        "integer 0..3")
        if not isinstance(self.settings, dict):
            problems.append("settings must be an object")
        else:
            bad = _settings_value_problem(self.settings, depth=0)
            if bad:
                problems.append(bad)
        if not isinstance(self.standing_rules, list):
            problems.append("standing_rules must be a list")
            return problems
        if len(self.standing_rules) > 256:
            problems.append("too many standing rules")
        seen_ids = set()
        for rule in self.standing_rules[:256]:
            if not isinstance(rule, StandingRule):
                problems.append(
                    "standing rule must be a StandingRule")
                continue
            if not isinstance(rule.toggle, str) \
                    or rule.toggle not in TOGGLES:
                problems.append(
                    "standing rule for unknown toggle")
            if not isinstance(rule.action_pattern, str) or \
                    not rule.action_pattern.strip() \
                    or len(rule.action_pattern) > 2000:
                problems.append(
                    "standing rule action_pattern must be "
                    "1..2000 chars")
            if _has_lone_surrogate(rule.action_pattern) \
                    or _has_lone_surrogate(
                        getattr(rule, "target", "")):
                problems.append(
                    "standing rule contains a lone surrogate")
            for text in (rule.id, rule.note, rule.expires_at):
                if text is not None and (
                        not isinstance(text, str)
                        or len(text) > 500
                        or _has_lone_surrogate(text)):
                    problems.append(
                        "standing rule text field too long")
                    break
            if isinstance(rule.expires_at, str) and (
                    len(rule.expires_at) > 64
                    or _expiry_problem(rule.expires_at)):
                problems.append(
                    "standing rule expires_at must be an "
                    "ISO time")
            if isinstance(rule.id, str) and rule.id:
                if rule.id in seen_ids:
                    problems.append(
                        "duplicate standing rule id")
                seen_ids.add(rule.id)
            cap_ok = False
            if isinstance(rule.cap, (int, float)) \
                    and not isinstance(rule.cap, bool):
                try:
                    cap_value = float(rule.cap)
                except (OverflowError, ValueError):
                    cap_value = math.nan
                cap_ok = math.isfinite(cap_value) \
                    and cap_value > 0
            if rule.cap is not None and not cap_ok:
                problems.append(
                    "standing rule cap must be finite and positive")
            if rule.toggle == "shopping_payments" and not cap_ok:
                problems.append(
                    "payment standing rule needs a positive cap")
        return problems
