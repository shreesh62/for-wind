"""Privacy-routed model access with a free-tier quota ledger.

One coherent JARVIS on the surface; underneath, exactly two provider
slots chosen by privacy, not a menu of twenty:

- PERSONAL goals (email, files, messages, anything with "my" in it)
  go to the personal slot: local model first, or a no-train free tier
  (Cloudflare Workers AI class). Personal data never goes to a
  provider whose free tier trains on inputs.
- PUBLIC goals (research, news, general knowledge) go to the public
  slot: Gemini-class free tier, where training-on-inputs does not
  matter because nothing personal is in the prompt.

Slots are profile settings (brain.personal_provider /
brain.public_provider), so a friend's JARVIS uses their accounts.
Keys live in the credential broker / environment, never here.
The quota ledger keeps free tiers honest: when today's budget for a
slot is spent, JARVIS says so instead of silently failing or
quietly billing someone.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional

from friday.models.router import ModelCapability, ModelResponse, ModelRouter
from friday.profile.model import Profile
from friday.exc_note import exc_note
from friday.verdict import is_finite_number as _is_finite_number

log = logging.getLogger("jarvis.providers")


class PrivacyClass(str, Enum):
    PERSONAL = "personal"
    PUBLIC = "public"


class QuotaExceeded(RuntimeError):
    pass


class BrainSlotError(RuntimeError):
    """A brain.* provider/model pin cannot be honoured.

    Typed so callers can distinguish "your explicit pin is not
    configured/keyed/allowed" from a generic model failure.
    ``kind`` is one of provider_refused,
    provider_not_configured, pinned_route_failed. The pin is
    never silently substituted with another provider/model.
    """

    def __init__(self, message: str, *, kind: str,
                 privacy: str = "", provider: str = "",
                 model: str = "") -> None:
        from friday.secrets_text import redact as _redact
        def _field(v, cap=256):
            return _redact(v[:20000])[:cap] if isinstance(v, str) else ""
        super().__init__(_field(message, 1000))
        self.kind = _field(kind, 64)
        self.privacy = _field(privacy, 64)
        self.provider = _field(provider, 128)
        self.model = _field(model, 256)


# Registry defaults for the two slots. A slot still at its
# default whose provider is not configured/keyed falls back to
# privacy-gated auto-routing (available free NVIDIA/OpenRouter
# for public; personal-eligible providers only for personal,
# data_collection=deny preserved) instead of failing the
# planner. Any other provider value -- or a pinned model -- is
# an explicit choice and is honoured strictly or errors typed.
DEFAULT_SLOT_PROVIDER = {
    PrivacyClass.PERSONAL: "local",
    PrivacyClass.PUBLIC: "gemini",
}


_PERSONAL_HINTS = (
    "email", "gmail", "inbox", "password", "whatsapp", "message",
    "my file", "my download", "my document", "my photo", "bank",
    "payment", "pay ", "address", "phone", "calendar", "appointment",
    "my account", "login", "otp", "invoice", "salary", "medical",
    # Devanagari spellings of the same surfaces: without them
    # "माझा ईमेल शोधा" carried no hint at all and only the
    # personal default kept it off public providers.
    "ईमेल", "इनबॉक्स", "पासवर्ड", "व्हाट्सएप", "व्हॉट्सॲप", "संदेश",
    "बँक", "बैंक", "पगार", "वेतन", "पत्ता", "पता", "फोन",
    "कॅलेंडर", "कैलेंडर", "खाते", "खाता", "लॉगिन", "इनव्हॉइस",
    "चालान", "वैद्यकीय", "चिकित्सा", "अपॉइंटमेंट",
)
def _hint_hit(text: str, hints) -> bool:
    """Hint match on word boundaries for ASCII hints.

    Substring matching read "headphones" as the personal
    surface "phone" (live prod10-c: a public research goal
    routed personal, where no free provider is eligible,
    so planning died), and "profile" as "file". ASCII
    hints match whole words (plural s allowed); Devanagari
    hints keep substring matching, where word boundaries
    do not delimit the same way.
    """
    import re as _re
    for hint in hints:
        hint = hint.strip()
        if not hint:
            continue
        if hint.isascii():
            if _re.search(
                    r"(?<![a-z])" + _re.escape(hint)
                    + r"s?(?![a-z])", text):
                return True
        elif hint in text:
            return True
    return False


# Public only for clearly public research shapes. A bare "what
# is" is NOT enough: "what is the deadline / wifi password /
# salary" is dictated personal content without a possessive.
_PUBLIC_HINTS = (
    "research", "news", "weather", "translate", "explain",
    "summarise this article", "summarize this article",
    "compare", "history of", "meaning of", "what is a ",
    "what is an ", "who was ", "when was ", "how does ",
    "how do ", "why is ", "why does ",
)


def classify_privacy(goal: str) -> PrivacyClass:
    """Safe default: personal unless clearly public research.

    Shares the answer-lane classifier so dictated personal
    content without a possessive ("exam kab hai", "ghar ka
    address", "kal meeting hai") can never route public here
    while routing personal there, or vice versa.
    """
    if not isinstance(goal, str) or not goal.strip():
        return PrivacyClass.PERSONAL
    if len(goal) > 250000:
        return PrivacyClass.PERSONAL
    # Normalise before hint scans: zero-width/fullwidth
    # spellings ("em\u200bail", fullwidth letters) are the
    # same personal surface, not a public research shape.
    import unicodedata as _ud
    goal = "".join(
        ch for ch in _ud.normalize("NFKC", goal)
        if _ud.category(ch) != "Cf")
    # Prefix for the shared classifier, but secret/personal
    # scans below see the whole goal: a public hint in the
    # prefix must not classify a personal tail (pinned:
    # huge plain research stays public).
    full_goal = goal
    goal = goal[:8000]
    # A prohibited surface is not touched data: "search for
    # kettle care, save tips, do not send any message" (and
    # its Hinglish/Hindi/Marathi forms, "कोणालाही संदेश पाठवू
    # नका") is public research, but the bare message/संदेश
    # mention upgraded it to personal, where no free
    # provider is eligible and planning died (live
    # 2026-12-30 prod4-c). The personal-question and
    # surface-hint scans therefore see only what is actually
    # requested; secret/credential/digit/address scans below
    # still see the whole goal, so personal content parked
    # in a negated clause cannot ride public either.
    try:
        from friday.planner._constraints import positive_text
        _positive = positive_text(goal)
    except Exception as exc:
        # Fail closed: whole-goal scan is the stricter reading.
        log.warning(
            "positive-text extraction failed, scanning whole "
            "goal: %s", exc_note(exc))
        _positive = goal
    if not isinstance(_positive, str) or not _positive.strip():
        _positive = goal
    # Public research about a personal-domain topic is not
    # personal content (live prod11-c: "research best budget
    # smartphones under 20000, compare cameras", "compare
    # email clients", "research how banks calculate home
    # loan interest", "compare password managers" all routed
    # personal, where no free provider is eligible). The
    # shape must be research/compare/explain with no
    # possessive, no account-access imperative, no dictated
    # content and no long digit run; secret scans below
    # still run on the whole goal for every other shape,
    # and this branch re-checks them before returning.
    import re as _re0
    _low = " " + _positive.strip().lower() + " "
    _research_shape = bool(_re0.search(
        r"\b(?:research|compare|comparison|explain|"
        r"how does|how do|why does|why is|history of|"
        r"best|top|review|reviews)\b", _low)) and not _re0.search(
        r"\b(?:my|mera|meri|mere|majha|maza|mazi|"
        r"माझा|माझी|मेरा|मेरी)\b", _low) and not _re0.search(
        r"\b(?:check|open|read|show|dikhao|kholo|ughad|"
        r"padho|bagh)\b[^.]{0,40}\b(?:inbox|email|gmail|"
        r"whatsapp|message|bank|account|calendar|"
        r"downloads?|documents?|photos?|balance|"
        r"statement)\b", _low) and not _re0.search(
        r"\b(?:remind|note karo|likho|bhejo|send|"
        r"message karo)\b", _low) and not _re0.search(
        # Bounded email shape: an unbounded local part
        # retried at every offset in one long word
        # backtracks quadratically looking for "@".
        r"\d{7,}|(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}"
        r"(?:\.[\w-]{1,63})+", _low)
    # Personal CONTENT anywhere in the goal is personal,
    # whatever the shape: secret/personal content inside a
    # how-to ("how do I change my password, it is <value>"),
    # a street address inside research ("research route to
    # 123 MG Road"), and a phone/key/inbox parked in the
    # tail beyond the inspected prefix must not ride the
    # public research path below (suite48: the research
    # branch returned PUBLIC before the tail/address scans
    # ever ran, and the secret/digit scans saw only the
    # 8000-char prefix). These scans therefore see the
    # WHOLE goal and run BEFORE any public return; benign
    # research about a personal-domain topic carries none
    # of these signals and still routes public.
    try:
        from friday.secrets_text import contains_secret
        # Bounded overlapping chunks: chunking keeps secret
        # regexes off one huge word, overlap keeps a secret
        # straddling a chunk boundary visible.
        for _i in range(0, len(full_goal), 7000):
            if contains_secret(full_goal[_i:_i + 8000]):
                return PrivacyClass.PERSONAL
    except Exception:
        return PrivacyClass.PERSONAL  # checker failure is not clean
    if _re0.search(
            r"\b(password|passwd|otp|pin|secret|token|api[\s_-]?key|"
            r"verification code)\b[^.]{0,40}?\b(is|hai|:|=)\s*\S{3,}",
            full_goal, _re0.I) or _re0.search(
            r"\b(password|otp|secret|token)\b[^.]{0,60}?"
            r"\bit is\s+\S{3,}", full_goal, _re0.I) or (
            "@" in full_goal and _re0.search(
                r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}"
                r"(?:\.[\w-]{1,63})+", full_goal)) or _re0.search(
            r"\b\d{10,}\b", full_goal) or any(
            sum(ch.isdigit() for ch in m.group(0)) >= 10
            for m in _re0.finditer(
                r"\b\d{2,}(?:[ ./-]\d{2,}){1,}\b|\b(?:\d[ .-]){9,}\d\b",
                full_goal)):
        # Grouped digit runs (phone/Aadhaar/card shapes with
        # spaces or dashes) are personal content too.
        return PrivacyClass.PERSONAL
    # A street address / where-I-live statement is personal
    # content even without the word "address", and even in
    # a negated clause ("do not save where i live ..."):
    # this scan sees the whole goal, not just the positive.
    if _re0.search(
            r"\b(i live|i stay|my home|home is|residing|"
            r"i reside|live at|stay at|lives at|reside at)\b"
            r"|\b\d{1,6}[a-z]?\s+(?:[\w]+\s+){0,4}"
            r"(?:road|street|lane|nagar|marg|avenue|society|"
            r"apartment|flat|building|chowk|wadi|colony|"
            r"enclave|residency|chawl|galli|peth)\b",
            " " + full_goal.strip().lower() + " "):
        return PrivacyClass.PERSONAL
    # Tail beyond the inspected prefix: a personal surface,
    # possessive or credential word there is personal
    # content exactly as in the prefix ("research history
    # of Rome <9000 chars> my email inbox"). The shared
    # classifier and positive-text extraction only see the
    # prefix, so the tail gets the crude safe-side scan;
    # huge plain research with no such signal stays public.
    if len(full_goal) > len(goal):
        tail_low = full_goal[len(goal):].lower()
        if _hint_hit(tail_low, _PERSONAL_HINTS) or any(
                w in tail_low for w in ("password", "passwd", "otp",
                                        "secret", "token", "api key",
                                        "api_key", "@")) or _re0.search(
                r"\b(?:my|mera|meri|mere|majha|maza|mazi|"
                r"माझा|माझी|मेरा|मेरी)\b", tail_low):
            return PrivacyClass.PERSONAL
    if _research_shape:
        # Whole-goal content scans above already cleared
        # every personal signal; the topic noun alone does
        # not make public research personal.
        return PrivacyClass.PUBLIC
    from friday.conversation.answers import is_personal_question
    if is_personal_question(_positive):
        return PrivacyClass.PERSONAL
    text = " " + _positive.strip().lower() + " "
    if _hint_hit(text, _PERSONAL_HINTS):
        # Generic how-to about a personal-domain topic ("how do
        # I write an email", "how to change a password") carries
        # no personal content; the classifier above already
        # cleared it. Anything else mentioning these surfaces is
        # treated as touching the user's accounts/data.
        if any(h in text for h in ("how do", "how to", "kaise",
                                   "kasa", "kashi")):
            # But "how do I read my inbox / latest message"
            # asks for the user's own content, not a generic
            # procedure: possessive + account-content surface
            # (or latest/recent/unread) stays personal.
            possessive = any(w in text for w in (
                " my ", " mera ", " meri ", " maza ", " majha "))
            content_surface = _hint_hit(text, (
                "email", "gmail", "inbox", "whatsapp", "message",
                "calendar", "bank", "payment", "invoice",
                "salary", "medical", "photo", "document",
                "file", "latest", "recent", "unread", "phone",
                "address", "account", "password", "otp", "login",
                "appointment", "download", "home"))
            if possessive and content_surface:
                return PrivacyClass.PERSONAL
            return PrivacyClass.PUBLIC
        return PrivacyClass.PERSONAL
    # Public web navigation (live prod11-c: "in chrome, open
    # the Wikipedia page for the Indian monsoon, click the
    # Contents link, read the heading" routed personal by
    # default). A named browser plus a public page/site
    # shape, with personal hints and possessives already
    # excluded above, carries no personal content.
    if _re0.search(
            r"\b(?:chrome|brave|edge|firefox)\b", text) \
            and _re0.search(
                r"\b(?:wikipedia|website|web ?page|site|"
                r"page)\b|\b[\w-]+\.(?:com|org|net|in|io)\b",
                text) and not _re0.search(
                r"\b(?:my|mera|meri|majha|balance|statement|"
                r"checkout|cart|orders?|inbox|account|login)\b",
                text):
        return PrivacyClass.PUBLIC
    if any(h in text for h in _PUBLIC_HINTS):
        return PrivacyClass.PUBLIC
    # Imperative research shapes are the same public request
    # in every supported language: "search for kettle care
    # and save tips", "cycle care search karo, file me save
    # karo", "तुलसी की देखभाल खोजो", "छत्रीची काळजी शोधा".
    # Personal surfaces above already claimed anything
    # touching the user's accounts/data ("search my inbox",
    # "माझा ईमेल शोधा"), so a remaining search imperative
    # is research on a public topic, not personal content.
    if _re0.search(
            r"\b(?:search|google|look\s+up|find\s+out)\b"
            r"|(?:खोजो|खोजें|खोजकर|ढूंढो|ढूँढो|शोधा|शोधून|शोध)"
            r"|\bsearch\s+(?:karo|kar|karke)\b", text):
        return PrivacyClass.PUBLIC
    # The shared classifier already cleared personal content;
    # a remaining question/research shape is public factual
    # routing ("world cup kab hai", "aakash nila ka asta",
    # "laptop slow hai kya karu"). Non-question goals keep the
    # personal default ("do the thing", "open chrome").
    import re as _re
    if _re.search(
            r"\b(what|why|how|who|when|where|which|explain|"
            r"define|translate|research|compare|tell me|joke|"
            r"news|weather|mausam|score|kya|kaise|kab|kyun|kyu|"
            r"kasa|kashi|kevha|kay|ka asta|ka ahe|hoti hai|"
            r"hota hai|mhanje)\b", text) or _re.search(
            r"(क्या|कैसे|कब|क्यों|केव्हा|काय|कसे|कशी|म्हणजे|"
            r"चुटकुला|जोक)", text):
        return PrivacyClass.PUBLIC
    return PrivacyClass.PERSONAL


@dataclass(frozen=True)
class ProviderSlot:
    privacy: PrivacyClass
    provider: str                 # registered provider name
    daily_quota: int = 200        # requests/day, free-tier envelope
    model: str = ""               # empty = router picks best
    # True when brain.*_provider was present in profile
    # settings (an explicit choice, even if it equals the
    # default value): honoured strictly, never auto-fallback.
    explicit: bool = False

    def __post_init__(self):
        # Corrupt slot fields fail closed, never truthy-coerce:
        # explicit="false" is not an explicit pin, a NaN quota
        # is not an unlimited one, a dict provider is not a name.
        privacy = self.privacy
        if isinstance(privacy, str) and not isinstance(
                privacy, PrivacyClass):
            try:
                privacy = PrivacyClass(privacy.strip().lower())
            except ValueError:
                privacy = PrivacyClass.PERSONAL
        elif not isinstance(privacy, PrivacyClass):
            privacy = PrivacyClass.PERSONAL
        object.__setattr__(self, "privacy", privacy)
        import unicodedata as _ud
        def _fold(v, cap, lower=False):
            if not isinstance(v, str):
                return ""
            text = "".join(
                ch for ch in _ud.normalize("NFKC", v.strip())
                if _ud.category(ch) != "Cf")
            return (text.lower() if lower else text)[:cap]
        object.__setattr__(self, "provider",
                           _fold(self.provider, 128, lower=True))
        object.__setattr__(self, "model",
                           _fold(self.model, 256))
        object.__setattr__(self, "daily_quota",
                           _quota_value(self.daily_quota, 200))
        object.__setattr__(self, "explicit",
                           self.explicit is True)


    def __repr__(self) -> str:
        from friday.secrets_text import redact as _redact
        return (f"ProviderSlot(privacy={self.privacy!r}, "
                f"provider={_redact(str(self.provider))[:128]!r}, "
                f"model={_redact(str(self.model))[:256]!r}, "
                f"daily_quota={self.daily_quota!r}, "
                f"explicit={self.explicit is True!r})")


# Every brain.* registry key, named literally so the settings
# audit can see the consumer and a renamed registry key breaks
# loudly here instead of silently unwiring a slot. (Building
# these keys by f-string is what made brain.personal_daily_quota
# look like a dead toggle after the brain-wiring commit.)
SLOT_SETTING_KEYS = {
    PrivacyClass.PERSONAL: {
        "provider": "brain.personal_provider",
        "model": "brain.personal_model",
        "daily_quota": "brain.personal_daily_quota",
    },
    PrivacyClass.PUBLIC: {
        "provider": "brain.public_provider",
        "model": "brain.public_model",
        "daily_quota": "brain.public_daily_quota",
    },
}
_SLOT_QUOTA_DEFAULT = {
    PrivacyClass.PERSONAL: 200,
    PrivacyClass.PUBLIC: 500,
}


def _quota_value(raw: Any, default: int) -> int:
    """Registry-valid quota (int, 1..100000) or the default.

    A corrupt saved value (string, bool, float, out of range)
    must not crash the planner or silently disable/expand the
    cap: the settings surface already reports it invalid and
    shows the default, so the consumer uses that same default.
    """
    if isinstance(raw, bool) or not isinstance(raw, int):
        return default
    if raw < 1 or raw > 100000:
        return default
    return raw


def slots_from_profile(profile: Profile) -> Dict[PrivacyClass, ProviderSlot]:
    s = getattr(profile, "settings", None)
    if not isinstance(s, dict):
        s = {}

    def _lookup(wanted):
        # Canonical setting-key identity: a camelCase/fullwidth
        # pin is still an explicit pin, never auto-route past it.
        import re as _re
        import unicodedata as _ud
        def _fold(k):
            if not isinstance(k, str):
                return ""
            text = "".join(
                ch for ch in _ud.normalize("NFKC", k)
                if _ud.category(ch) != "Cf")
            text = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
            return _re.sub(r"[^a-z0-9]+", "_",
                           text.lower()).strip("_")
        target = _fold(wanted)
        found = [v for k, v in s.items() if _fold(k) == target]
        if not found:
            return False, None
        if any(v != found[0] for v in found[1:]):
            # Two spellings pinning different values: ambiguous
            # pin, never silently honour the first.
            return True, _AMBIGUOUS
        return True, found[0]

    _AMBIGUOUS = object()

    def _slot(privacy: PrivacyClass):
        keys = SLOT_SETTING_KEYS[privacy]
        present, raw_provider = _lookup(keys["provider"])
        if not present:
            raw_provider = DEFAULT_SLOT_PROVIDER[privacy]
        provider = raw_provider.strip().lower()[:128] \
            if isinstance(raw_provider, str) else ""
        _mp, raw_model = _lookup(keys["model"])
        if raw_model is _AMBIGUOUS:
            model = "ambiguous-model-pin"
        else:
            model = raw_model.strip()[:256] \
                if isinstance(raw_model, str) else ""
        _qp, raw_quota = _lookup(keys["daily_quota"])
        return ProviderSlot(
            privacy, provider,
            _quota_value(raw_quota,
                         _SLOT_QUOTA_DEFAULT[privacy]),
            model,
            explicit=present,
        )

    return {
        PrivacyClass.PERSONAL: _slot(PrivacyClass.PERSONAL),
        PrivacyClass.PUBLIC: _slot(PrivacyClass.PUBLIC),
    }


class QuotaLedger:
    """Per-provider daily request counts in the profile folder."""

    def __init__(self, profile_dir: Path) -> None:
        self.path = Path(profile_dir) / "brain.db"
        from friday.atomic_io import ensure_state_dir
        self.state_dir_recovered = ensure_state_dir(
            self.path.parent)
        self._lock = threading.RLock()
        from friday.sqlite_guard import open_resilient
        def _init(conn):
            conn.execute("PRAGMA journal_mode=WAL")
            # WAL + NORMAL: commits survive an app crash;
            # only OS crash/power loss may drop the last
            # transaction (never corruption).  FULL fsynced
            # every write (~10ms) on the command path.
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS quota_usage ("
                " day TEXT, provider TEXT, requests INTEGER DEFAULT 0,"
                " tokens INTEGER DEFAULT 0, PRIMARY KEY(day, provider))")
            # In-flight slot reservations, persisted so a second
            # process sharing the profile sees the claim against
            # the daily slot cap before the call records.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS quota_reservations ("
                " token TEXT PRIMARY KEY, day TEXT, slot_key TEXT,"
                " quota_key TEXT, ts REAL)")
            conn.commit()
        self._conn, _q, _p = open_resilient(self.path, _init)
        self.quarantined = getattr(self, 'quarantined', None) or _q

    @staticmethod
    def _day(now: Optional[float] = None) -> str:
        if now is None:
            now = time.time()
        if isinstance(now, bool) or not isinstance(now, (int, float)) \
                or not _is_finite_number(now) \
                or not 0 <= float(now) <= 4102444800:
            raise ValueError("now must be a finite epoch time")
        return time.strftime("%Y-%m-%d", time.localtime(float(now)))

    @staticmethod
    def _key(provider) -> str:
        import unicodedata as _ud
        if not isinstance(provider, str):
            return ""
        return "".join(
            ch for ch in _ud.normalize("NFKC", provider.strip())
            if _ud.category(ch) != "Cf").lower()[:128]

    def used_today(self, provider: str,
                   now: Optional[float] = None) -> int:
        provider = self._key(provider)
        with self._lock:
            row = self._conn.execute(
                "SELECT requests FROM quota_usage WHERE day=? AND provider=?",
                (self._day(now), provider)).fetchone()
        if not row:
            return 0
        value = row[0]
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int) \
                or value < 0:
            # Corrupt count: unknown spend must not mint a
            # fresh allowance.
            return 1_000_000
        return value

    @staticmethod
    def slot_key(privacy: PrivacyClass) -> str:
        return f"slot:{privacy.value}"

    def slot_used_today(self, slot: ProviderSlot,
                        now: Optional[float] = None,
                        quota_key: Optional[str] = None) -> int:
        """Requests counted against this slot's daily cap.

        The cap is per slot (brain.personal_daily_quota /
        brain.public_daily_quota), not per provider: switching
        the pinned provider, or falling back to auto-routing,
        must not mint a fresh allowance. New calls record both
        the provider/auto key and the slot key; taking the max
        also honours counts recorded before slot keys existed
        (provider/auto key only) instead of resetting them.
        """
        keys = {self.slot_key(slot.privacy), slot.provider,
                f"auto-{slot.privacy.value}"}
        if quota_key:
            keys.add(quota_key)
        return max((self.used_today(k, now) for k in keys if k),
                   default=0)

    def remaining(self, slot: ProviderSlot,
                  now: Optional[float] = None,
                  quota_key: Optional[str] = None) -> int:
        quota = _quota_value(getattr(slot, "daily_quota", None), 0)
        return max(0, quota
                   - self.slot_used_today(slot, now, quota_key))

    def check(self, slot: ProviderSlot,
              now: Optional[float] = None,
              quota_key: Optional[str] = None) -> None:
        if self.remaining(slot, now, quota_key) <= 0:
            raise QuotaExceeded(
                f"daily free quota spent for the "
                f"{slot.privacy.value} slot "
                f"({slot.daily_quota}/day); resets tomorrow or "
                "raise the quota in profile settings")

    def reserve_slot(self, slot: ProviderSlot,
                     quota_key: Optional[str] = None,
                     now: Optional[float] = None) -> Optional[str]:
        """Atomically claim one in-flight slot request, or None.

        BEGIN IMMEDIATE serialises check+insert across
        processes; stale reservations (>1h, crashed caller)
        are pruned and never hold the slot forever."""
        day = self._day(now)
        ts = time.time() if now is None else float(now)
        slot_key = self.slot_key(slot.privacy)
        with self._lock:
            began = False
            try:
                if not self._conn.in_transaction:
                    self._conn.execute("BEGIN IMMEDIATE")
                    began = True
                self._conn.execute(
                    "DELETE FROM quota_reservations WHERE "
                    "typeof(ts) NOT IN ('integer','real') OR ts<=?",
                    (ts - 3600.0,))
                row = self._conn.execute(
                    "SELECT count(*) FROM quota_reservations "
                    "WHERE day=? AND slot_key=? AND ts>?",
                    (day, slot_key, ts - 3600.0)).fetchone()
                reserved = int(row[0]) if row else 0
                quota = _quota_value(
                    getattr(slot, "daily_quota", None), 0)
                used = self.slot_used_today(slot, now, quota_key)
                if quota <= 0 or used + reserved >= quota:
                    if began:
                        self._conn.rollback()
                    return None
                token = uuid.uuid4().hex
                self._conn.execute(
                    "INSERT INTO quota_reservations VALUES "
                    "(?,?,?,?,?)",
                    (token, day, slot_key,
                     self._key(quota_key or ""), ts))
                self._conn.commit()
                return token
            except Exception:
                if began and self._conn.in_transaction:
                    self._conn.rollback()
                raise

    def release_reservation(self, token) -> None:
        if not isinstance(token, str) or not token:
            return
        with self._lock:
            self._conn.execute(
                "DELETE FROM quota_reservations WHERE token=?",
                (token[:128],))
            self._conn.commit()

    def _record_keys(self, keys, tokens: int,
                     now: Optional[float] = None) -> None:
        if isinstance(tokens, bool) or not isinstance(
                tokens, (int, float)) or not _is_finite_number(tokens):
            tokens = 0
        tokens = max(0, min(int(tokens), 1_000_000))
        if isinstance(keys, (str, bytes)) or keys is None:
            keys = [keys] if isinstance(keys, str) else []
        try:
            key_list = list(keys)[:8]
        except TypeError:
            key_list = []
        clean_keys = []
        for key in key_list:
            cleaned = self._key(key)
            if cleaned:
                clean_keys.append(cleaned)
        with self._lock:
            for provider in dict.fromkeys(clean_keys):
                self._conn.execute(
                    "INSERT INTO quota_usage(day, provider, "
                    "requests, tokens) VALUES(?,?,1,?) "
                    "ON CONFLICT(day, provider) DO UPDATE SET "
                    "requests=requests+1, "
                    "tokens=tokens+excluded.tokens",
                    (self._day(now), provider, tokens))
            self._conn.commit()

    def record(self, provider: str, tokens: int = 0,
               now: Optional[float] = None) -> None:
        self._record_keys([provider], tokens, now)

    def record_slot(self, privacy: PrivacyClass, quota_key: str,
                    tokens: int = 0,
                    now: Optional[float] = None) -> None:
        """Count one served request against its slot and its
        provider/auto key, atomically under the ledger lock."""
        keys = {quota_key, self.slot_key(privacy)}
        self._record_keys(sorted(keys), tokens, now)

    def view(self, slots: Dict[PrivacyClass, ProviderSlot]) -> dict:
        # used_today counts the pinned/default provider key;
        # auto_used_today counts default-slot auto-routed calls
        # (provider not configured/keyed); slot_used_today is
        # what the daily cap actually binds.
        return {p.value: {"provider": s.provider,
                          "model": s.model,
                          "daily_quota": s.daily_quota,
                          "used_today": self.used_today(s.provider),
                          "auto_used_today": self.used_today(
                              f"auto-{p.value}"),
                          "slot_used_today":
                              self.slot_used_today(s),
                          "remaining": self.remaining(s)}
                for p, s in slots.items()}


class PrivacyRouter:
    """ModelRouter + privacy slots + quota. The only model door."""

    def __init__(self, router: ModelRouter, profile: Profile,
                 ledger: QuotaLedger) -> None:
        self.router = router
        self.profile = profile
        self.ledger = ledger
        self._inflight: Dict[str, int] = {}
        # complete() runs on multiple loops/threads
        # (complete_sync spawns one): the quota check and the
        # in-flight claim must be one atomic step.
        self._inflight_lock = threading.Lock()
        self.last_ledger_error = ""

    @property
    def slots(self) -> Dict[PrivacyClass, ProviderSlot]:
        return slots_from_profile(self.profile)

    async def complete(self, prompt: str, *,
                       privacy: PrivacyClass = PrivacyClass.PERSONAL,
                       capability: ModelCapability =
                       ModelCapability.REASONING,
                       system_prompt: Optional[str] = None,
                       max_tokens: int = 1024,
                       temperature: float = 0.2) -> ModelResponse:
        # Structured planner JSON samples cool, like the
        # answer/classifier roles: at the legacy 0.7 default
        # the free planner model varied its step field
        # shapes run to run (live prod10-c). Callers may
        # still ask for a warmer sample explicitly.
        if not isinstance(privacy, PrivacyClass):
            raise TypeError("privacy must be a PrivacyClass")
        if not isinstance(capability, ModelCapability):
            raise TypeError("capability must be a ModelCapability")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt must be a non-empty string")
        if len(prompt) > 200_000:
            raise ValueError("prompt too long (200000 char limit)")
        if system_prompt is not None and (
                not isinstance(system_prompt, str)
                or len(system_prompt) > 20000):
            raise ValueError("system_prompt must be bounded text")
        if isinstance(max_tokens, bool) or not isinstance(
                max_tokens, int) or not 1 <= max_tokens <= 32768:
            raise ValueError("max_tokens must be 1..32768")
        if isinstance(temperature, bool) or not isinstance(
                temperature, (int, float)) \
                or not _is_finite_number(temperature) \
                or not 0 <= float(temperature) <= 2:
            raise ValueError("temperature must be finite 0..2")
        slot = self.slots[privacy]
        provider = (slot.provider or "").strip().lower()
        model = (slot.model or "").strip()
        if provider.startswith("groq") or model.lower().startswith(
                "groq/"):
            raise BrainSlotError(
                f"{privacy.value} provider 'groq' is refused: "
                "groq is not a supported provider (free NVIDIA / "
                "OpenRouter :free / local only); change brain."
                f"{privacy.value}_provider in profile settings",
                kind="provider_refused", privacy=privacy.value,
                provider=provider, model=model)
        if slot.explicit and not provider:
            raise BrainSlotError(
                f"{privacy.value} provider pin is blank/corrupt; "
                "not auto-routing a personal/public slot on a "
                "guess (change brain."
                f"{privacy.value}_provider in profile settings)",
                kind="provider_not_configured",
                privacy=privacy.value, provider=provider,
                model=model)
        try:
            available = self.router.get_available_providers()
        except Exception:
            available = []
        if not isinstance(available, (list, tuple, set)):
            available = []
        available = [a for a in available if isinstance(a, str)]
        is_default = (provider == DEFAULT_SLOT_PROVIDER[privacy]
                      and not slot.explicit)
        if provider and provider not in available:
            if is_default and not model:
                # Default slot, provider not configured/keyed:
                # auto-route through the privacy-gated router
                # (public -> available free NVIDIA/OpenRouter;
                # personal -> personal-eligible only, NVIDIA
                # hard-blocked, OpenRouter deny preserved).
                provider = ""
            else:
                raise BrainSlotError(
                    f"{privacy.value} provider {provider!r} is "
                    "not configured on this machine yet (add "
                    "its key in onboarding or change brain."
                    f"{privacy.value}_provider in profile "
                    "settings); not substituting another "
                    "provider",
                    kind="provider_not_configured",
                    privacy=privacy.value, provider=provider,
                    model=model)
        # Quota binds per slot (brain.personal_daily_quota /
        # brain.public_daily_quota): the ledger checks the slot
        # total, so switching provider or auto-routing cannot
        # mint a fresh daily allowance. The provider/auto key
        # is recorded alongside for the quota view.
        quota_key = provider or f"auto-{privacy.value}"
        inflight_key = QuotaLedger.slot_key(privacy)
        # Persisted reservation first: an in-memory in-flight
        # count is invisible to a second process sharing the
        # profile, which could spend the same last slot.
        # Ledger doubles without reserve_slot keep the local
        # in-flight claim.
        reserve_slot = getattr(self.ledger, "reserve_slot", None)
        reservation = None
        if callable(reserve_slot):
            reservation = reserve_slot(slot, quota_key=quota_key)
            if reservation is None:
                raise QuotaExceeded(
                    f"daily free quota spent for the "
                    f"{privacy.value} slot (in-flight calls "
                    "included)")
        else:
            with self._inflight_lock:
                self.ledger.check(slot, quota_key=quota_key)
                if self.ledger.remaining(
                        slot, quota_key=quota_key) \
                        <= self._inflight.get(inflight_key, 0):
                    raise QuotaExceeded(
                        f"daily free quota spent for the "
                        f"{privacy.value} slot (in-flight calls "
                        "included)")
                self._inflight[inflight_key] = \
                    self._inflight.get(inflight_key, 0) + 1

        def _release_claim():
            if reservation is not None:
                release = getattr(
                    self.ledger, "release_reservation", None)
                if callable(release):
                    try:
                        release(reservation)
                    except Exception as exc:  # noqa: BLE001
                        self.last_ledger_error = exc_note(exc)
            else:
                self._release_inflight(inflight_key)
        try:
            response = await self.router.complete(
                prompt, capability=capability,
                provider=provider or None,
                model=model or None, max_tokens=max_tokens,
                temperature=float(temperature),
                system_prompt=system_prompt,
                sensitivity=privacy.value)
        except BrainSlotError:
            _release_claim()
            raise
        except BaseException as exc:
            _release_claim()
            if not isinstance(exc, Exception):
                raise
            if provider or model:
                raise BrainSlotError(
                    f"pinned {privacy.value} route "
                    f"{provider or 'auto'}/{model or 'auto'} "
                    f"failed: {exc_note(exc)}; not substituting another "
                    "provider/model",
                    kind="pinned_route_failed",
                    privacy=privacy.value, provider=provider,
                    model=model) from exc
            raise BrainSlotError(
                f"no eligible {privacy.value} provider "
                f"configured/keyed for auto-routing: {exc_note(exc)}",
                kind="no_eligible_provider",
                privacy=privacy.value, provider=provider,
                model=model) from exc
        text = getattr(response, "text", None)
        tokens = getattr(response, "tokens_used", 0)
        if isinstance(tokens, bool) or not isinstance(
                tokens, (int, float)) or not _is_finite_number(tokens):
            tokens = 0
        try:
            self.ledger.record_slot(
                privacy, quota_key,
                max(0, min(int(tokens), 1_000_000)))
            self.last_ledger_error = ""
        except Exception as exc:
            # The call already landed: surfacing a ledger
            # failure as a call failure invites a duplicate
            # retry. Record it visibly, return the response.
            self.last_ledger_error = exc_note(exc)
        finally:
            # Record before releasing the claim: releasing
            # first opened a window where a concurrent call
            # saw neither the reservation nor the usage.
            _release_claim()
        if not isinstance(text, str) or not text.strip():
            raise BrainSlotError(
                f"{privacy.value} provider returned an empty "
                "response; not treating it as success",
                kind="empty_response", privacy=privacy.value,
                provider=provider, model=model)
        # A pin is never silently substituted: a response
        # naming a different provider/model than pinned, or
        # carrying an explicit error, is a failed route.
        resp_provider = getattr(response, "provider", "")
        resp_model = getattr(response, "model_used", "")
        metadata = getattr(response, "metadata", None)
        # Canonical verdict evidence in metadata/attrs, and a
        # pinned route whose response names no provider/model
        # is unknown substitution, not proof it served.
        from friday.brain.agents import _record_failure
        _meta_failed = _record_failure(metadata) \
            if isinstance(metadata, dict) else False
        _attr_record = {}
        try:
            _attr_record.update(vars(response))
        except TypeError:
            pass
        for _f in ("error", "failed", "ok", "success", "done",
                   "verified", "truncated", "landed_unknown",
                   "needs_approval", "status", "finish_reason"):
            if hasattr(response, _f):
                _attr_record.setdefault(_f, getattr(response, _f))
        explicit_error = _meta_failed or _record_failure(
            _attr_record)
        if explicit_error or (
                provider and not (
                    isinstance(resp_provider, str)
                    and resp_provider.strip().lower() == provider)
                ) or (
                model and not (
                    isinstance(resp_model, str)
                    and resp_model.strip() == model)):
            raise BrainSlotError(
                f"pinned {privacy.value} route "
                f"{provider or 'auto'}/{model or 'auto'} "
                "returned a substituted or error response; "
                "not accepting it",
                kind="pinned_route_failed",
                privacy=privacy.value, provider=provider,
                model=model)
        return response

    def _release_inflight(self, inflight_key: str) -> None:
        with self._inflight_lock:
            self._inflight[inflight_key] = max(
                0, self._inflight.get(inflight_key, 0) - 1)

    def complete_sync(self, prompt: str, *,
                      timeout_s: float = 600.0,
                      **kwargs: Any) -> ModelResponse:
        if isinstance(timeout_s, bool) or not isinstance(
                timeout_s, (int, float)) or not _is_finite_number(timeout_s) or float(timeout_s) <= 0:
            timeout_s = 600.0
        timeout_s = min(float(timeout_s), 3600.0)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            async def _bounded():
                return await asyncio.wait_for(
                    self.complete(prompt, **kwargs),
                    timeout=timeout_s)
            return asyncio.run(_bounded())
        # Called from inside a loop (panel API): run in a helper thread
        # so we never deadlock the event loop.
        box: Dict[str, Any] = {}

        def run() -> None:
            try:
                box["value"] = asyncio.run(self.complete(prompt, **kwargs))
            except BaseException as exc:  # surfaced to caller below
                box["error"] = exc

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(timeout=timeout_s)
        if thread.is_alive():
            raise TimeoutError(
                "model call did not finish in time; outcome "
                "unknown, not retrying blindly")
        if "error" in box:
            raise box["error"]
        return box["value"]
