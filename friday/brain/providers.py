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
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from friday.models.router import (
    ModelCapability,
    ModelInfo,
    ModelResponse,
    ModelRouter,
)
from friday.profile.model import Profile


class PrivacyClass(str, Enum):
    PERSONAL = "personal"
    PUBLIC = "public"


class QuotaExceeded(RuntimeError):
    pass


_PERSONAL_HINTS = (
    "email", "gmail", "inbox", "password", "whatsapp", "message",
    "my file", "my download", "my document", "my photo", "bank",
    "payment", "pay ", "address", "phone", "calendar", "appointment",
    "my account", "login", "otp", "invoice", "salary", "medical",
)
_PUBLIC_HINTS = (
    "research", "what is", "who is", "news", "weather", "translate",
    "explain", "summarise this article", "summarize this article",
    "compare", "history of", "meaning of",
)


def classify_privacy(goal: str) -> PrivacyClass:
    """Safe default: personal unless clearly public research."""
    text = " " + goal.strip().lower() + " "
    if any(h in text for h in _PERSONAL_HINTS):
        return PrivacyClass.PERSONAL
    if any(h in text for h in _PUBLIC_HINTS):
        return PrivacyClass.PUBLIC
    return PrivacyClass.PERSONAL


@dataclass(frozen=True)
class ProviderSlot:
    privacy: PrivacyClass
    provider: str                 # registered provider name
    daily_quota: int = 200        # requests/day, free-tier envelope
    model: str = ""               # empty = router picks best


def slots_from_profile(profile: Profile) -> Dict[PrivacyClass, ProviderSlot]:
    s = profile.settings or {}
    return {
        PrivacyClass.PERSONAL: ProviderSlot(
            PrivacyClass.PERSONAL,
            str(s.get("brain.personal_provider", "local")),
            int(s.get("brain.personal_daily_quota", 200)),
            str(s.get("brain.personal_model", "")),
        ),
        PrivacyClass.PUBLIC: ProviderSlot(
            PrivacyClass.PUBLIC,
            str(s.get("brain.public_provider", "gemini")),
            int(s.get("brain.public_daily_quota", 500)),
            str(s.get("brain.public_model", "")),
        ),
    }


class QuotaLedger:
    """Per-provider daily request counts in the profile folder."""

    def __init__(self, profile_dir: Path) -> None:
        self.path = Path(profile_dir) / "brain.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.path),
                                     check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS quota_usage ("
            " day TEXT, provider TEXT, requests INTEGER DEFAULT 0,"
            " tokens INTEGER DEFAULT 0, PRIMARY KEY(day, provider))")
        self._conn.commit()

    @staticmethod
    def _day(now: Optional[float] = None) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(now or time.time()))

    def used_today(self, provider: str,
                   now: Optional[float] = None) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT requests FROM quota_usage WHERE day=? AND provider=?",
                (self._day(now), provider)).fetchone()
        return int(row[0]) if row else 0

    def remaining(self, slot: ProviderSlot,
                  now: Optional[float] = None) -> int:
        return max(0, slot.daily_quota
                   - self.used_today(slot.provider, now))

    def check(self, slot: ProviderSlot,
              now: Optional[float] = None) -> None:
        if self.remaining(slot, now) <= 0:
            raise QuotaExceeded(
                f"daily free quota spent for {slot.provider} "
                f"({slot.daily_quota}/day); resets tomorrow or raise "
                "the quota in profile settings")

    def record(self, provider: str, tokens: int = 0,
               now: Optional[float] = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO quota_usage(day, provider, requests, tokens)"
                " VALUES(?,?,1,?) ON CONFLICT(day, provider) DO UPDATE"
                " SET requests=requests+1, tokens=tokens+excluded.tokens",
                (self._day(now), provider, int(tokens)))
            self._conn.commit()

    def view(self, slots: Dict[PrivacyClass, ProviderSlot]) -> dict:
        return {p.value: {"provider": s.provider,
                          "daily_quota": s.daily_quota,
                          "used_today": self.used_today(s.provider),
                          "remaining": self.remaining(s)}
                for p, s in slots.items()}


class FakeProvider:
    """Deterministic provider for tests and offline demos.

    Implements the existing ModelProvider protocol, so planner code
    cannot tell it apart from Groq/Gemini/local. Responses may be a
    list (consumed in order), a callable(prompt)->str, or one string.
    """

    def __init__(self, name: str = "fake",
                 responses: Union[str, List[str],
                                  Callable[[str], str]] = "ok",
                 *, model_id: str = "fake-1") -> None:
        self._name = name
        self._responses = responses
        self._model_id = model_id
        self.calls: List[Dict[str, Any]] = []

    @property
    def name(self) -> str:
        return self._name

    @property
    def available(self) -> bool:
        return True

    @property
    def models(self) -> List[ModelInfo]:
        return [ModelInfo(provider=self._name, model_id=self._model_id,
                          capabilities=list(ModelCapability),
                          priority=1)]

    async def complete(self, prompt: str, *, model: Optional[str] = None,
                       max_tokens: int = 1024, temperature: float = 0.7,
                       system_prompt: Optional[str] = None,
                       **kwargs: Any) -> ModelResponse:
        self.calls.append({"prompt": prompt, "model": model,
                           "system_prompt": system_prompt})
        if callable(self._responses):
            text = self._responses(prompt)
        elif isinstance(self._responses, list):
            text = (self._responses.pop(0) if self._responses else "ok")
        else:
            text = self._responses
        return ModelResponse(text=text, model_used=model or self._model_id,
                             provider=self._name,
                             tokens_used=max(1, len(text) // 4))

    async def check_health(self) -> bool:
        return True


class PrivacyRouter:
    """ModelRouter + privacy slots + quota. The only model door."""

    def __init__(self, router: ModelRouter, profile: Profile,
                 ledger: QuotaLedger) -> None:
        self.router = router
        self.profile = profile
        self.ledger = ledger

    @property
    def slots(self) -> Dict[PrivacyClass, ProviderSlot]:
        return slots_from_profile(self.profile)

    async def complete(self, prompt: str, *,
                       privacy: PrivacyClass = PrivacyClass.PERSONAL,
                       capability: ModelCapability =
                       ModelCapability.REASONING,
                       system_prompt: Optional[str] = None,
                       max_tokens: int = 1024) -> ModelResponse:
        slot = self.slots[privacy]
        self.ledger.check(slot)
        if slot.provider not in self.router.get_available_providers():
            raise RuntimeError(
                f"{privacy.value} provider {slot.provider!r} is not "
                "configured on this machine yet (add its key in "
                "onboarding or change brain."
                f"{privacy.value}_provider in profile settings)")
        response = await self.router.complete(
            prompt, capability=capability, provider=slot.provider,
            model=slot.model or None, max_tokens=max_tokens,
            system_prompt=system_prompt)
        self.ledger.record(slot.provider, response.tokens_used)
        return response

    def complete_sync(self, prompt: str, **kwargs: Any) -> ModelResponse:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.complete(prompt, **kwargs))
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
        thread.join()
        if "error" in box:
            raise box["error"]
        return box["value"]
