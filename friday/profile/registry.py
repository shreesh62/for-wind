"""Settings registry: modules declare settings, UI auto-renders them.

One declaration per setting (type, default, plain-language description)
drives validation, layering (defaults -> profile) and the JSON schema
the frontend uses to build toggle pages. Adding a capability never
means hand-building a settings screen, and the user-facing surface
stays minimal: broad toggles plus profile essentials.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

_TYPES = {"bool", "int", "float", "str", "choice"}


@dataclass(frozen=True)
class SettingSpec:
    key: str                    # dotted, e.g. "voice.speed"
    type: str                   # bool | int | float | str | choice
    default: Any
    description: str            # plain language, shown in UI
    choices: Optional[List[Any]] = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    secret: bool = False        # secrets are never stored in profile.toml

    def validate(self, value: Any) -> Any:
        if self.type == "bool":
            if not isinstance(value, bool):
                raise ValueError(f"{self.key}: expected bool")
        elif self.type == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{self.key}: expected int")
        elif self.type == "float":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{self.key}: expected number")
            value = float(value)
        elif self.type == "str":
            if not isinstance(value, str):
                raise ValueError(f"{self.key}: expected str")
        elif self.type == "choice":
            if self.choices is not None and value not in self.choices:
                raise ValueError(f"{self.key}: must be one of {self.choices}")
        if self.minimum is not None and value < self.minimum:
            raise ValueError(f"{self.key}: below minimum {self.minimum}")
        if self.maximum is not None and value > self.maximum:
            raise ValueError(f"{self.key}: above maximum {self.maximum}")
        return value

    def json_schema(self) -> Dict[str, Any]:
        schema: Dict[str, Any] = {
            "key": self.key,
            "type": self.type,
            "default": self.default,
            "description": self.description,
            "secret": self.secret,
        }
        if self.choices is not None:
            schema["choices"] = list(self.choices)
        if self.minimum is not None:
            schema["minimum"] = self.minimum
        if self.maximum is not None:
            schema["maximum"] = self.maximum
        return schema


class SettingsRegistry:
    def __init__(self) -> None:
        self._specs: Dict[str, SettingSpec] = {}

    def register(self, spec: SettingSpec) -> None:
        if spec.type not in _TYPES:
            raise ValueError(f"unknown setting type: {spec.type}")
        if spec.key in self._specs:
            raise ValueError(f"duplicate setting: {spec.key}")
        spec.validate(spec.default)
        self._specs[spec.key] = spec

    def register_many(self, specs: List[SettingSpec]) -> None:
        for spec in specs:
            self.register(spec)

    def spec(self, key: str) -> SettingSpec:
        return self._specs[key]

    def keys(self) -> List[str]:
        return sorted(self._specs)

    def defaults(self) -> Dict[str, Any]:
        return {k: s.default for k, s in self._specs.items() if not s.secret}

    def resolve(self, profile_settings: Dict[str, Any]) -> Dict[str, Any]:
        """Layer profile values over defaults, validating everything.

        Unknown keys and secret keys in profile data are rejected: a
        profile file must never silently carry a credential or a typo'd
        setting that does nothing.
        """
        resolved = self.defaults()
        for key, value in (profile_settings or {}).items():
            spec = self._specs.get(key)
            if spec is None:
                raise ValueError(f"unknown setting: {key}")
            if spec.secret:
                raise ValueError(
                    f"{key} is a secret; it belongs in the credential "
                    "broker / OS keychain, not the profile")
            resolved[key] = spec.validate(value)
        return resolved

    def json_schema(self) -> Dict[str, Any]:
        """Everything the UI needs to auto-render settings pages."""
        return {"settings": [self._specs[k].json_schema() for k in self.keys()]}


def core_registry() -> SettingsRegistry:
    """The minimal core settings. Modules add their own; the surface
    stays small on purpose -- broad toggles live in the profile itself."""
    reg = SettingsRegistry()
    reg.register_many([
        SettingSpec("voice.speed", "float", 0.95,
                    "How fast the assistant speaks", minimum=0.5, maximum=2.0),
        SettingSpec("voice.voice", "str", "",
                    "Speaking voice id; empty = normal clear auto "
                    "(af_heart English/Hinglish, hf_alpha Hindi)"),
        SettingSpec("voice.volume", "float", 1.0,
                    "Assistant voice volume", minimum=0.0, maximum=1.0),
        SettingSpec("ui.orb_always_visible", "bool", True,
                    "Show the avatar orb while JARVIS is running"),
        SettingSpec("memory.learn_preferences", "bool", True,
                    "Learn preferences from how you work (visible and "
                    "editable in the Memory screen)"),
        SettingSpec("models.local_model", "str", "",
                    "Local model name; empty = auto-tuned to this laptop"),
        SettingSpec("cloud.queue_enabled", "bool", False,
                    "Queue work in the cloud while the laptop is off"),
        # Brain provider slots (slice 4): personal data goes to the
        # personal slot (local / no-train free tier), public research
        # to the public slot. Keys live in the credential broker.
        SettingSpec("brain.personal_provider", "str", "local",
                    "Provider for personal tasks (local or no-train)"),
        SettingSpec("brain.public_provider", "str", "gemini",
                    "Provider for public research tasks"),
        SettingSpec("brain.personal_model", "str", "",
                    "Personal-slot model; empty = provider default"),
        SettingSpec("brain.public_model", "str", "",
                    "Public-slot model; empty = provider default"),
        SettingSpec("brain.personal_daily_quota", "int", 200,
                    "Personal provider requests per day (free tier)",
                    minimum=1, maximum=100000),
        # Model router (slice 6): privacy toggles are explicit and
        # default off; provider keys are secrets and never settings.
        SettingSpec("router.allow_personal_gemini", "bool", False,
                    "Allow personal data to Gemini free tier (may "
                    "train on inputs). Default off."),
        SettingSpec("router.cloudflare_account_id", "str", "",
                    "Cloudflare account id for Workers AI URL "
                    "(not a secret; the API token is the key)"),
        SettingSpec("router.registry_auto_refresh", "bool", True,
                    "Occasionally refresh model catalogue and "
                    "auto-migrate retired models"),
        SettingSpec("brain.public_daily_quota", "int", 500,
                    "Public provider requests per day (free tier)",
                    minimum=1, maximum=100000),
        # Slice 7: self-repair + laptop-off queue + onboarding.
        # The queue HMAC secret is a broker secret, never a setting.
        SettingSpec("repair.enabled", "bool", True,
                    "Let JARVIS diagnose and test-gate fixes to "
                    "its own code"),
        SettingSpec("repair.require_approval_consequential", "bool",
                    True,
                    "Ask before promoting consequential self-"
                    "repair patches (safety/credentials/deletions)"),
        SettingSpec("repair.max_attempts_per_error", "int", 3,
                    "Self-repair attempts per error before asking "
                    "you", minimum=1, maximum=10),
        SettingSpec("cloud.queue_url", "str", "",
                    "Your Cloudflare Worker queue URL "
                    "(workers.dev); empty = laptop-off queue off"),
        SettingSpec("onboarding.voice_models_consented", "bool",
                    False,
                    "You agreed to download the on-device voice "
                    "models during onboarding"),
        # New requirements (interfaces slice 7, full build 8/9):
        SettingSpec("memory.import_enabled", "bool", False,
                    "Import memory exports (ChatGPT/Gemini/Muse/"
                    "Claude) you pick, on-device only"),
        SettingSpec("people.learning_enabled", "bool", False,
                    "Learn who your people are and what was said, "
                    "from messaging apps you enable; local only"),
        SettingSpec("background.virtual_desktop_enabled", "bool",
                    False,
                    "Place JARVIS windows on a dedicated virtual "
                    "desktop you created"),
        # Slice 8: big-AI escalation, memory import/brain, lanes.
        SettingSpec("escalation.enabled", "bool", True,
                    "Ask a big AI via sanctioned CLI only when own models realistically "
                    "cannot do the task"),
        SettingSpec("escalation.allow_personal_context", "bool",
                    False,
                    "Allow personal context in the minimal packet "
                    "sent to a big AI (secrets never sent)"),
        SettingSpec("escalation.deadline_seconds", "int", 600,
                    "Total deadline across the big-AI fallback chain",
                    minimum=60, maximum=3600),
        SettingSpec("people.gui_observation_risk_accepted", "bool",
                    False,
                    "Accept WhatsApp/Instagram GUI observation risk "
                    "(seen receipts, account terms). Default off: "
                    "export-first import is the safe path"),
        SettingSpec("people.observation_mode", "choice",
                    "preview_only",
                    "GUI observation mode if risk accepted",
                    choices=["preview_only", "open_changed"]),
        SettingSpec("memory.domain_instagram", "bool", False,
                    "Remember Instagram knowledge (export/GUI only)"),
        SettingSpec("memory.domain_whatsapp", "bool", False,
                    "Remember WhatsApp knowledge (export/GUI only)"),
        SettingSpec("memory.domain_gmail", "bool", False,
                    "Remember Gmail knowledge (export/GUI only, "
                    "never a connector)"),
        SettingSpec("background.dedicated_chrome_enabled", "bool",
                    False,
                    "Explicit fallback only: use the dedicated "
                    "JARVIS Chrome profile (not your real profile) "
                    "for background work"),
        # Real-Chrome profile selector: primary by default, never
        # Chromium, dedicated only as explicit labelled fallback.
        SettingSpec("browser.chrome_profile_mode", "choice",
                    "primary",
                    "Which real Chrome profile JARVIS uses: your "
                    "primary profile, a selected profile, or the "
                    "dedicated JARVIS profile (explicit fallback "
                    "only, not your real profile)",
                    choices=["primary", "selected",
                             "dedicated_fallback"]),
        SettingSpec("browser.chrome_profile_directory", "str", "",
                    "Selected Chrome profile directory "
                    "(e.g. Profile 1); empty = primary"),
        SettingSpec("browser.chrome_profile_name", "str", "",
                    "Selected Chrome profile display name"),
        SettingSpec("browser.allow_dedicated_fallback", "bool",
                    False,
                    "You explicitly chose the dedicated JARVIS "
                    "Chrome profile fallback instead of your real "
                    "profile"),
        SettingSpec("hardening.offline_drill_enabled", "bool", True,
                    "Periodically verify what still works offline"),
    ])
    return reg
