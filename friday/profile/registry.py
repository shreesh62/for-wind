"""Settings registry: modules declare settings, UI auto-renders them.

One declaration per setting (type, default, plain-language description)
drives validation, layering (defaults -> profile) and the JSON schema
the frontend uses to build toggle pages. Adding a capability never
means hand-building a settings screen, and the user-facing surface
stays minimal: broad toggles plus profile essentials.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

_TYPES = {"bool", "int", "float", "str", "choice"}


def _is_finite_bound(value) -> bool:
    try:
        return math.isfinite(float(value))
    except (OverflowError, TypeError, ValueError):
        return False

# Settings that used to be registered but duplicated a real, more
# specific mechanism. They are no longer offered in the UI; saved
# values are migrated (see migrate_settings) instead of breaking
# profile load or silently doing nothing.
REMOVED_SETTINGS = frozenset({
    # Duplicated browser.chrome_profile_mode +
    # browser.allow_dedicated_fallback, the explicit selector that
    # every Chrome consumer actually reads.
    "background.dedicated_chrome_enabled",
    # Download consent is deliberately per-start (every start,
    # including resume, needs an explicit tap); a stored toggle
    # either duplicates that or weakens it, so it is removed.
    "onboarding.voice_models_consented",
})


def migrate_settings(
        settings: Optional[Dict[str, Any]],
) -> "tuple[Dict[str, Any], List[str]]":
    """Migrate removed/legacy setting keys in a saved profile.

    Returns ``(settings, notes)``; the input dict is not mutated.
    Old saved values must never break load: unknown-to-the-registry
    legacy keys are converted to their modern equivalent or dropped
    with a note. Only an explicit boolean True counts as opt-in to
    the dedicated Chrome fallback -- a corrupt/truthy value must
    never silently switch the user off their real profile.
    """
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")
    migrated = dict(settings)
    notes: List[str] = []
    if "background.dedicated_chrome_enabled" in migrated:
        legacy = migrated.pop("background.dedicated_chrome_enabled")
        mode = str(migrated.get("browser.chrome_profile_mode")
                   or "").strip().lower()
        # An explicit modern opt-out wins over the legacy
        # toggle: migration must never flip allow=false to
        # true behind the user's back.
        # Only an exact True is a modern opt-in; a corrupt
        # present value ("false"/1) must not be flipped to
        # True by the legacy toggle either.
        explicit_opt_out = migrated.get(
            "browser.allow_dedicated_fallback") is not True \
            and "browser.allow_dedicated_fallback" in migrated
        if legacy is True and not explicit_opt_out and mode in (
                "", "dedicated", "dedicated_fallback", "jarvis"):
            migrated["browser.chrome_profile_mode"] = \
                "dedicated_fallback"
            migrated["browser.allow_dedicated_fallback"] = True
            notes.append(
                "background.dedicated_chrome_enabled=true migrated "
                "to browser.chrome_profile_mode=dedicated_fallback "
                "+ browser.allow_dedicated_fallback=true (the "
                "explicit Chrome selector every consumer reads)")
        elif legacy is True:
            notes.append(
                "background.dedicated_chrome_enabled=true dropped: "
                "an explicit modern Chrome choice already chosen "
                "wins over the removed toggle")
        else:
            notes.append(
                "background.dedicated_chrome_enabled removed "
                "(use the Chrome profile selector); no opt-in "
                "was recorded")
    if "voice.stt_engine" in migrated:
        _engine = migrated["voice.stt_engine"]
        if not (isinstance(_engine, str)
                and _engine.strip().lower() == "tinyasr"):
            # TinyASR is the only STT engine now. A saved
            # legacy choice migrates visibly (note surfaces
            # in the settings view), never silently: the
            # previous engine is gone, not a fallback. The
            # saved value is caller data; never echo it.
            migrated["voice.stt_engine"] = "tinyasr"
            notes.append(
                "voice.stt_engine migrated to tinyasr: "
                "TinyASR is now the only speech recognition "
                "engine, so the previous saved engine choice "
                "was removed and no fallback engine will "
                "be used")
        else:
            migrated["voice.stt_engine"] = "tinyasr"
    if "onboarding.voice_models_consented" in migrated:
        migrated.pop("onboarding.voice_models_consented")
        notes.append(
            "onboarding.voice_models_consented removed: voice "
            "model downloads ask for explicit consent on every "
            "start, so no stored consent is kept")
    return migrated, notes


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

    # Settings round-trip through JSON/TOML and the panel's JS
    # numbers: cap magnitudes to the exactly-representable range
    # and string length so a corrupt/imported profile cannot carry
    # values that silently change meaning or bloat every save.
    MAX_STR_CHARS = 8192
    MAX_INT_ABS = 2 ** 53

    def validate(self, value: Any) -> Any:
        if self.type not in _TYPES:
            # Post-construction mutation to a bogus type must
            # fail closed, never validate anything through.
            raise ValueError("unknown setting type")
        if self.type == "bool":
            if not isinstance(value, bool):
                raise ValueError(f"{self.key}: expected bool")
        elif self.type == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{self.key}: expected int")
            if abs(value) > self.MAX_INT_ABS:
                raise ValueError(f"{self.key}: int out of range")
        elif self.type == "float":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{self.key}: expected number")
            try:
                value = float(value)
            except OverflowError:
                raise ValueError(
                    f"{self.key}: number out of range") from None
            # NaN defeats every min/max comparison below and inf
            # passes any one-sided bound: reject non-finite always.
            if not math.isfinite(value):
                raise ValueError(f"{self.key}: expected finite number")
        elif self.type == "str":
            if not isinstance(value, str):
                raise ValueError(f"{self.key}: expected str")
            if len(value) > self.MAX_STR_CHARS:
                raise ValueError(
                    f"{self.key}: longer than {self.MAX_STR_CHARS} chars")
        elif self.type == "choice":
            if not isinstance(self.choices, list) or not (
                    1 <= len(self.choices) <= 128):
                # Mutated choices ("ab") must not validate
                # through as character choices.
                raise ValueError(f"{self.key}: invalid choice")
            # Exact type match: 1 must not satisfy a True choice
            # (bool/int equality) or vice versa.
            if not any(
                    type(value) is type(c) and value == c
                    for c in self.choices):
                raise ValueError(f"{self.key}: invalid choice")
        if self.type in ("int", "float"):
            for _bound in (self.minimum, self.maximum):
                if _bound is not None and (
                        isinstance(_bound, bool)
                        or not isinstance(_bound, (int, float))
                        or not _is_finite_bound(_bound)):
                    # A mutated NaN bound defeats every
                    # comparison and would pass any value.
                    raise ValueError(
                        f"{self.key}: bound must be finite")
            if self.minimum is not None and value < self.minimum:
                raise ValueError(f"{self.key}: below minimum {self.minimum}")
            if self.maximum is not None and value > self.maximum:
                raise ValueError(f"{self.key}: above maximum {self.maximum}")
        return value

    def validate_spec(self) -> None:
        """A malformed declaration is a programming error: fail at
        registration, not on the user's first save."""
        if not isinstance(self.key, str) or not self.key.strip() \
                or len(self.key) > 128 \
                or any(c.isspace() for c in self.key):
            raise ValueError("setting key must be a short string")
        if self.type not in _TYPES:
            raise ValueError("unknown setting type")
        if not isinstance(self.description, str) \
                or len(self.description) > 1000:
            raise ValueError(
                f"{self.key}: description must be short text")
        if not isinstance(self.secret, bool):
            # secret="false" is truthy and would hide/exclude a
            # setting (or, inverted elsewhere, expose one).
            raise ValueError(f"{self.key}: secret must be a bool")
        if self.choices is not None:
            # A string is iterable: choices="ab" must not become
            # the two choices "a"/"b".
            if not isinstance(self.choices, list) \
                    or not (1 <= len(self.choices) <= 128) \
                    or any(isinstance(c, (dict, list, tuple))
                           or (isinstance(c, str)
                               and len(c) > 500)
                           or (isinstance(c, float)
                               and not math.isfinite(c))
                           for c in self.choices):
                raise ValueError(
                    f"{self.key}: choices must be a bounded list")
        if self.choices is not None and self.type != "choice":
            raise ValueError(
                f"{self.key}: choices need the choice type")
        for bound in (self.minimum, self.maximum):
            if bound is not None:
                if self.type not in ("int", "float"):
                    raise ValueError(
                        f"{self.key}: bounds need a numeric type")
                if isinstance(bound, bool) or not isinstance(
                        bound, (int, float)):
                    raise ValueError(
                        f"{self.key}: bound must be finite")
                try:
                    finite = math.isfinite(float(bound))
                except OverflowError:
                    finite = False
                if not finite:
                    raise ValueError(
                        f"{self.key}: bound must be finite")
        if self.minimum is not None and self.maximum is not None \
                and self.minimum > self.maximum:
            raise ValueError(f"{self.key}: minimum above maximum")
        if self.type == "choice" and not self.choices:
            raise ValueError(f"{self.key}: choice needs choices")

    def json_schema(self) -> Dict[str, Any]:
        import copy
        schema: Dict[str, Any] = {
            "key": self.key,
            "type": self.type,
            # A secret spec's default is credential-shaped data;
            # the UI schema must never carry it.
            # Only an exact False is known non-secret; a
            # corrupt "false"/1 must not expose the default.
            "default": copy.deepcopy(self.default)
            if self.secret is False else None,
            "description": self.description
            if isinstance(self.description, str) else "",
            "secret": self.secret is True,
        }
        if isinstance(self.choices, list) \
                and self.secret is False:
            # Choices of a secret spec are credential-shaped
            # data exactly like its default.
            import copy
            schema["choices"] = copy.deepcopy(
                self.choices[:128])
        for name in ("minimum", "maximum"):
            bound = getattr(self, name)
            if bound is None:
                continue
            clean = None
            if isinstance(bound, (int, float)) \
                    and not isinstance(bound, bool):
                try:
                    clean = float(bound)
                except OverflowError:
                    clean = None
                if clean is not None and not math.isfinite(clean):
                    clean = None
            schema[name] = clean
        # Re-type the identity fields too (mutation).
        schema["key"] = self.key[:128] \
            if isinstance(self.key, str) else ""
        schema["type"] = self.type if self.type in _TYPES \
            else "str"
        schema["description"] = schema["description"][:1000]
        return schema


class SettingsRegistry:
    def __init__(self) -> None:
        self._specs: Dict[str, SettingSpec] = {}

    def register(self, spec: SettingSpec) -> None:
        spec.validate_spec()
        if spec.key in self._specs:
            raise ValueError(f"duplicate setting: {spec.key}")
        if len(self._specs) >= 1000:
            raise ValueError("settings registry full (1000)")
        spec.validate(spec.default)
        self._specs[spec.key] = spec

    def register_many(self, specs: List[SettingSpec]) -> None:
        # Atomic: a duplicate/invalid later spec must not
        # leave the earlier ones half-registered.
        before = dict(self._specs)
        try:
            for spec in specs:
                self.register(spec)
        except Exception:
            self._specs = before
            raise

    def spec(self, key: str) -> SettingSpec:
        return self._specs[key]

    def has(self, key: str) -> bool:
        return key in self._specs

    def keys(self) -> List[str]:
        return sorted(self._specs)

    def defaults(self) -> Dict[str, Any]:
        import copy
        # Deepcopy: a mutable default shared between callers
        # lets one profile's edit rewrite every other profile.
        return {k: copy.deepcopy(s.default)
                for k, s in self._specs.items()
                if s.secret is False}

    def resolve(self, profile_settings: Dict[str, Any]) -> Dict[str, Any]:
        """Layer profile values over defaults, validating everything.

        Unknown keys and secret keys in profile data are rejected: a
        profile file must never silently carry a credential or a typo'd
        setting that does nothing.
        """
        if profile_settings is None:
            profile_settings = {}
        if not isinstance(profile_settings, dict):
            raise ValueError("profile settings must be an object")
        resolved = self.defaults()
        # Removed toggles in an old profile migrate instead of
        # raising "unknown setting" and bricking load.
        migrated, _notes = migrate_settings(profile_settings)
        for key, value in migrated.items():
            spec = self._specs.get(key)
            if spec is None:
                # Key is submitted data and may be secret-
                # shaped: never echo any of it into errors.
                raise ValueError("unknown setting")
            if spec.secret is not False:
                # Only an exact False is known non-secret; a
                # corrupt secret flag fails closed here too.
                raise ValueError(
                    f"{key} is a secret; it belongs in the credential "
                    "broker / OS keychain, not the profile")
            value = spec.validate(value)
            if key == "terminal.protected_roots":
                # Path-list setting: canonicalise strictly so
                # a relative/ambiguous root never resolves as
                # if it protected something (crazy119).
                from friday.protected_roots import (
                    validate_protected_roots_setting)
                value = validate_protected_roots_setting(value)
            resolved[key] = value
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
        SettingSpec("voice.stt_engine", "choice", "tinyasr",
                    "Speech recognition engine: TinyASR only "
                    "(no fallback engine)",
                    choices=["tinyasr"]),
        SettingSpec("apps.file_manager", "str", "",
                    "Preferred file manager app for folder tasks; "
                    "empty = operating system default"),
        SettingSpec("apps.browser", "str", "",
                    "Preferred browser app for generic browser "
                    "tasks; empty = operating system default"),
        SettingSpec("apps.media_player", "str", "",
                    "Preferred media/music app for generic media "
                    "tasks; empty = operating system default"),
        SettingSpec("apps.text_editor", "str", "",
                    "Preferred text editor app for generic editor "
                    "tasks; empty = operating system default"),
        SettingSpec("ui.orb_always_visible", "bool", True,
                    "Show the avatar orb while JARVIS is running"),
        SettingSpec("shell.autostart", "bool", False,
                    "Start the JARVIS shell at logon "
                    "(per-user autostart, synced by the shell "
                    "when it runs; off by default)"),
        SettingSpec("shell.update_check", "bool", False,
                    "Check for a signed JARVIS update when the "
                    "panel opens and ask before installing "
                    "(never installs silently; off by default)"),
        SettingSpec("memory.learn_preferences", "bool", True,
                    "Learn preferences from how you work (visible and "
                    "editable in the Memory screen)"),
        SettingSpec("models.local_model", "str", "",
                    "Preferred local model name (pinned first "
                    "when detected); empty = auto"),
        SettingSpec("files.allowed_roots", "str", "",
                    "Extra folders FileTool may use, separated "
                    "by ';' (empty = JARVIS output folder only)"),
        SettingSpec("cloud.queue_enabled", "bool", False,
                    "Queue work in the cloud while the laptop is off"),
        # Brain provider slots (slice 4): personal data goes to the
        # personal slot (local / no-train free tier), public research
        # to the public slot. Keys live in the credential broker.
        SettingSpec("brain.personal_provider", "str", "local",
                    "Provider for personal tasks. Default local: "
                    "if no local model is configured, personal "
                    "work auto-routes to personal-eligible "
                    "providers only (privacy deny preserved). "
                    "Any other value is honoured strictly and "
                    "errors if not configured/keyed; empty = auto"),
        SettingSpec("brain.public_provider", "str", "gemini",
                    "Provider for public research tasks. Default "
                    "gemini: if not keyed, public work "
                    "auto-routes to available free NVIDIA / "
                    "OpenRouter :free. Any other value is "
                    "honoured strictly and errors if not "
                    "configured/keyed; empty = auto"),
        SettingSpec("brain.personal_model", "str", "",
                    "Personal-slot model pin; empty = router "
                    "picks. A pinned model is honoured strictly "
                    "(OpenRouter pins must be :free)"),
        SettingSpec("brain.public_model", "str", "",
                    "Public-slot model pin; empty = router "
                    "picks. A pinned model is honoured strictly "
                    "(OpenRouter pins must be :free)"),
        SettingSpec("brain.personal_daily_quota", "int", 200,
                    "Personal provider requests per day (free tier)",
                    minimum=1, maximum=100000),
        # Model router (slice 6): privacy toggles are explicit and
        # default off; provider keys are secrets and never settings.
        SettingSpec("router.allow_personal_gemini", "bool", False,
                    "Allow personal data to Gemini free tier (may "
                    "train on inputs). Default off."),
        SettingSpec("router.cloudflare_account_id", "str", "",
                    "Cloudflare account id for Workers AI URL; "
                    "required with the API token or Cloudflare "
                    "stays not ready (letters, digits, '-' and "
                    "'_' only, max 64 chars; not a secret)"),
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
                    "Ask before testing or promoting "
                    "consequential self-repair patches "
                    "(safety/credentials/deletions)"),
        SettingSpec("files.output_dir", "str", "",
                    "Folder JARVIS-created files go to by "
                    "default (empty = Documents/FRIDAY)"),
        SettingSpec("files.workspace_roots", "str", "",
                    "Extra folders JARVIS file tasks may use, "
                    "separated by ; (absolute paths outside "
                    "these and the output folder are refused)"),
        SettingSpec("repair.model_lane_enabled", "bool", True,
                    "Let a model propose a bounded repair diff "
                    "for shown code files (redacted context; "
                    "the patch still needs the test gate and, "
                    "when consequential, your approval)"),
        SettingSpec("repair.max_attempts_per_error", "int", 3,
                    "Self-repair attempts per error before asking "
                    "you", minimum=1, maximum=10),
        SettingSpec("cloud.queue_url", "str", "",
                    "Your Cloudflare Worker queue URL "
                    "(workers.dev); empty = laptop-off queue off"),
        # onboarding.voice_models_consented was removed: voice
        # model downloads require explicit consent on every
        # start, so a stored consent toggle would duplicate or
        # weaken that. Saved values migrate away.
        # New requirements (interfaces slice 7, full build 8/9):
        # Default on preserves the behaviour users already had
        # while this toggle was unwired; every import still needs
        # explicit per-import consent. Turning it off blocks the
        # import write path entirely.
        SettingSpec("memory.import_enabled", "bool", True,
                    "Allow importing memory exports (ChatGPT/"
                    "Gemini/Muse/Claude) you pick, on-device "
                    "only; each import still asks for consent"),
        SettingSpec("people.learning_enabled", "bool", False,
                    "Learn who your people are and what was said, "
                    "from messaging apps you enable; local only"),
        SettingSpec("background.virtual_desktop_enabled", "bool",
                    False,
                    "Place JARVIS windows on a dedicated virtual "
                    "desktop you created (off = never park "
                    "windows there)"),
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
        # Real-Chrome profile selector: primary by default, never
        # Chromium, dedicated only as explicit labelled fallback.
        # (background.dedicated_chrome_enabled was removed: it
        # duplicated this selector and no consumer read it; saved
        # values migrate via migrate_settings.)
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
        SettingSpec("perception.vision_closed_loop", "bool", True,
                    "JARVIS looks at the target window crop "
                    "before/after consequential clicks and media "
                    "actions whenever structure is ambiguous; "
                    "conclusive structure stays instant"),
        SettingSpec("perception.ocr_fallback", "bool", True,
                    "Local OCR fallback for surfaces with little "
                    "accessibility structure"),
        SettingSpec("perception.vision_grounding", "bool", True,
                    "When structure and OCR cannot find a click "
                    "target, JARVIS looks at the target window "
                    "crop (secret rows blacked out locally "
                    "first) and locates it by sight with the "
                    "free/local vision model; needs the OCR "
                    "privacy scan, so it withholds when OCR "
                    "fallback is off"),
        SettingSpec("perception.vision_max_calls", "int", 2,
                    "Maximum vision-model calls per consequential "
                    "action (before + after verification)",
                    minimum=0, maximum=6),
        SettingSpec("desktop.awareness_enabled", "bool", True,
                    "JARVIS keeps a persistent inventory of "
                    "windows and a cleanup ledger of files, tabs "
                    "and apps it created/launched, and tidies "
                    "only proven stale clutter (session-restore "
                    "modals, deleted-file tabs, duplicate "
                    "windows it launched) at startup, wake and "
                    "task start; your own, Untitled and modified "
                    "tabs are always preserved"),
        SettingSpec("hardening.offline_drill_enabled", "bool", True,
                    "Periodically verify what still works offline"),
        # Audit-dead 2026-12-23: keys production already consumed
        # but the UI could not set (unknown keys are rejected by
        # update_settings) while a hand-edited/imported profile
        # could carry them. Defaults match the consumers' prior
        # implicit defaults exactly, so registering changes no
        # behaviour for profiles that never set them.
        SettingSpec("browser.cdp_endpoint", "str", "",
                    "Explicit Chrome DevTools endpoint for your "
                    "real profile; empty = auto-connect. An "
                    "endpoint that does not match the selected "
                    "profile is refused"),
        SettingSpec("browser.adopt_existing_tab", "bool", False,
                    "Let JARVIS work in a Chrome tab you already "
                    "have open instead of opening its own tab; "
                    "off = your focused tab is never overwritten"),
        SettingSpec("browser.extension_lane", "bool", False,
                    "Report the browser extension lane as "
                    "enabled in surface status"),
        SettingSpec("cloud.device_id", "str", "",
                    "Device id for the laptop-off cloud queue; "
                    "empty = jarvis-pc"),
        SettingSpec("notifications.os_toast_enabled", "bool",
                    True,
                    "Show a Windows toast when JARVIS creates "
                    "a notification (scheduled/proactive "
                    "results); held and shown on resume while "
                    "paused/killed, during fullscreen, "
                    "meeting/mic use and OS quiet states, "
                    "while urgent safety/kill confirmations "
                    "still show; the panel inbox always "
                    "keeps the notice"),
        SettingSpec("notifications.toast_app_id", "str", "",
                    "Registered Windows app id (AUMID) toasts "
                    "are sent under; empty = PowerShell route "
                    "until packaging registers JARVIS itself"),
        SettingSpec("perception.unknown_ui_research", "bool", True,
                    "Research unknown UI on-device (cached "
                    "observations) instead of guessing"),
        SettingSpec("terminal.root", "str", "",
                    "Folder terminal commands start in and file "
                    "tasks may use; empty = profile folder"),
        SettingSpec("terminal.protected_roots", "str", "",
                    "Extra canonical folders destructive git "
                    "and file delete/move/rename must never "
                    "touch, even approved, separated by ';' "
                    "(absolute paths; the JARVIS install "
                    "folder is always protected; empty = "
                    "install folder only). Profile import "
                    "never sets terminal.* keys"),
        SettingSpec("router.allow_personal_providers", "str", "",
                    "Comma-separated provider ids allowed to "
                    "receive personal data despite being "
                    "public-only by default (hard-blocked "
                    "providers stay blocked); empty = none. "
                    "Profile import never sets router.* keys"),
        # Deliberately NOT registered (guard test pins this):
        # router.custom_providers is a list of provider dicts --
        # the registry has no list type and import strips
        # router.* authority keys, so it stays managed outside
        # the settings UI rather than as a fake text field.
        # router.allow_personal_nvidia is hard-blocked/stripped
        # and payments.exact_approval is audit-only legacy
        # detection (exact approval is a hard floor); offering
        # either as a toggle would imply it can weaken that.
    ])
    return reg
