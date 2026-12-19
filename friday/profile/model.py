"""Profile model: one user, one profile, nothing personal hard-coded.

The engine ships generic. Everything personal -- who you are, what you call
the assistant, your wake phrase, language, autonomy preset and the nine
broad capability toggles -- lives in a profile folder the user owns.
A friend installs the identical software, runs onboarding, and gets
*their* JARVIS. No names, paths or keys exist in code.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Dict, List, Optional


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
# presets are just a sane starting point. Payments stay ASK in every
# preset: that is a hard floor, not a preference.
PRESETS: Dict[str, Dict[str, AutonomyLevel]] = {
    "cautious": {
        "browser": AutonomyLevel.NOTIFY,
        "email": AutonomyLevel.ASK,
        "files": AutonomyLevel.NOTIFY,
        "messaging": AutonomyLevel.ASK,
        "coding": AutonomyLevel.ASK,
        "shopping_payments": AutonomyLevel.ASK,
        "voice_listening": AutonomyLevel.NOTIFY,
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
        "voice_listening": AutonomyLevel.FREE,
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
        "voice_listening": AutonomyLevel.FREE,
        "proactive_scheduled": AutonomyLevel.FREE,
        "system_control": AutonomyLevel.NOTIFY,
    },
}

DEFAULT_PRESET = "balanced"
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(name: str) -> str:
    slug = _SLUG_RE.sub("-", name.strip().lower()).strip("-")
    if slug:
        return slug
    import hashlib
    digest = hashlib.sha256(name.strip().encode()).hexdigest()[:8]
    return f"profile-{digest}"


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

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "id": self.id,
            "toggle": self.toggle,
            "action_pattern": self.action_pattern,
        }
        if self.cap is not None:
            d["cap"] = self.cap
        if self.expires_at:
            d["expires_at"] = self.expires_at
        if self.note:
            d["note"] = self.note
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "StandingRule":
        return cls(
            toggle=str(d["toggle"]),
            action_pattern=str(d.get("action_pattern", "*")),
            cap=(float(d["cap"]) if d.get("cap") is not None else None),
            expires_at=d.get("expires_at"),
            note=str(d.get("note", "")),
            id=str(d.get("id") or uuid.uuid4().hex[:12]),
        )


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

    # -- toggles ---------------------------------------------------------
    def level(self, toggle: str) -> AutonomyLevel:
        if toggle not in TOGGLES:
            raise KeyError(f"unknown toggle: {toggle!r}")
        if toggle in self.toggle_levels:
            return AutonomyLevel(int(self.toggle_levels[toggle]))
        preset = PRESETS.get(self.autonomy_preset, PRESETS[DEFAULT_PRESET])
        return preset[toggle]

    def is_enabled(self, toggle: str) -> bool:
        return self.level(toggle) > AutonomyLevel.OFF

    def set_level(self, toggle: str, level: AutonomyLevel) -> None:
        if toggle not in TOGGLES:
            raise KeyError(f"unknown toggle: {toggle!r}")
        self.toggle_levels[toggle] = int(AutonomyLevel(level))

    def set_enabled(self, toggle: str, enabled: bool) -> None:
        """The simple on/off the UI shows; on = preset level (or NOTIFY)."""
        if enabled:
            preset = PRESETS.get(self.autonomy_preset, PRESETS[DEFAULT_PRESET])
            lvl = preset[toggle]
            self.set_level(toggle, lvl if lvl > AutonomyLevel.OFF
                           else AutonomyLevel.NOTIFY)
        else:
            self.set_level(toggle, AutonomyLevel.OFF)

    def apply_preset(self, preset: str) -> None:
        if preset not in PRESETS:
            raise ValueError(f"unknown preset: {preset!r}")
        self.autonomy_preset = preset
        self.toggle_levels = {}

    # -- serialisation ---------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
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
            "settings": dict(self.settings),
            "standing_rules": [r.to_dict() for r in self.standing_rules],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Profile":
        identity = d.get("identity", {}) or {}
        autonomy = d.get("autonomy", {}) or {}
        preset = str(autonomy.get("preset", DEFAULT_PRESET))
        if preset not in PRESETS:
            raise ValueError(f"unknown autonomy preset in profile: {preset!r}")
        toggles = {}
        for k, v in (autonomy.get("toggles", {}) or {}).items():
            if k not in TOGGLES:
                raise ValueError(f"unknown toggle in profile: {k!r}")
            toggles[k] = int(AutonomyLevel(int(v)))  # validates range
        return cls(
            user_name=str(identity.get("user_name", "")),
            assistant_name=str(identity.get("assistant_name", "Jarvis")),
            wake_phrase=str(identity.get("wake_phrase", "Hey Jarvis")),
            language=str(identity.get("language", "en")),
            autonomy_preset=preset,
            toggle_levels=toggles,
            settings=dict(d.get("settings", {}) or {}),
            standing_rules=[StandingRule.from_dict(r)
                            for r in d.get("standing_rules", []) or []],
            schema_version=int(d.get("schema_version", 1)),
        )

    def validate(self) -> List[str]:
        """Human-readable problems; empty list means valid."""
        problems: List[str] = []
        if self.user_name != self.user_name.strip() or \
                any(c in self.user_name for c in "<>\\/") or \
                ".." in self.user_name:
            problems.append("user_name contains invalid characters")
        if len(self.user_name) > 80 or len(self.assistant_name) > 80 \
                or len(self.wake_phrase) > 80:
            problems.append("names and wake phrase must be <= 80 chars")
        if self.language not in ("en", "hi", "mr", "hinglish"):
            problems.append(f"unknown language: {self.language}")
        if not self.assistant_name.strip():
            problems.append("assistant_name must not be empty")
        if not self.wake_phrase.strip():
            problems.append("wake_phrase must not be empty")
        if self.autonomy_preset not in PRESETS:
            problems.append(f"unknown autonomy preset: {self.autonomy_preset}")
        for toggle in self.toggle_levels:
            if toggle not in TOGGLES:
                problems.append(f"unknown toggle: {toggle}")
        for rule in self.standing_rules:
            if rule.toggle not in TOGGLES:
                problems.append(f"standing rule for unknown toggle: {rule.toggle}")
            if rule.cap is not None and rule.cap <= 0:
                problems.append("standing rule cap must be positive")
            if rule.toggle == "shopping_payments" and \
                    (rule.cap is None or rule.cap <= 0):
                problems.append(
                    "payment standing rule needs a positive cap")
        return problems
