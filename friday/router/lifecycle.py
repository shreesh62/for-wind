"""Auto model lifecycle: models expire, JARVIS already moved.

Catalogues churn weekly and rotation can be silent, so detection
is layered, cheapest first:

1. Catalogue diff (daily, idle, off the task path): added, removed,
   free-mark lost. Presence in a catalogue is not proof of access;
   removal is a signal.
2. Per-model probe / real-call errors, classified by taxonomy:
   410 retired (blacklist now, forced migration), 404 not served
   (quarantine + probe), 429 rate limited (Retry-After), 400
   unsupported parameter (adapter quirk), 401/403 key problem
   (stop, notify, never retry-loop), 5xx/timeout (breaker).
3. Deprecation (RFC 9745) / Sunset (RFC 8594) / Link headers on
   every response: a sunset date schedules migration *before* it.
4. Behavioural drift: empty responses, tool-JSON breakage,
   latency doubling, golden-task score drop = soft deprecation.

Promotion path per role chain: active -> watch -> canary (golden
tasks, synthetic/public data only, idle) -> shadow (small share of
low-stakes public calls) -> promoted, previous kept as rollback.
Forced migration on 410 needs no approval to keep working;
approval is needed only if privacy class or cost would change
(free -> paid is never automatic). Embeddings never silent-swap:
a new index is built side-by-side and switched atomically.
User pins are respected until the pinned model dies, then the
user is notified and migration proceeds.

Notifications are plain language for the panel; history is kept.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from friday.router.providers import Role


# ---------------------------------------------------------------- taxonomy
@dataclass
class ErrorClass:
    kind: str            # retired|not_served|rate_limited|quirk|
                         # key_invalid|server|timeout|empty|malformed|ok
    action: str          # what the router does about it
    retry_after_s: Optional[float] = None
    sunset_at: Optional[float] = None
    successor: str = ""


def parse_deprecation_headers(headers: Dict[str, str],
                              now: Optional[float] = None) -> dict:
    """Deprecation/Sunset/Link/Retry-After, case-insensitive."""
    now = time.time() if now is None else now
    lowered = {k.lower(): v for k, v in (headers or {}).items()}
    out: Dict[str, Any] = {"deprecated_at": None, "sunset_at": None,
                           "successor": "", "retry_after_s": None}
    dep = lowered.get("deprecation", "").strip()
    if dep.startswith("@"):
        try:
            out["deprecated_at"] = float(dep[1:])
        except ValueError:
            pass
    elif dep.lower() == "true":
        out["deprecated_at"] = now
    sunset = lowered.get("sunset", "").strip()
    if sunset:
        try:
            dt = parsedate_to_datetime(sunset)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            out["sunset_at"] = dt.timestamp()
        except (TypeError, ValueError):
            try:
                out["sunset_at"] = datetime.fromisoformat(
                    sunset.replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
    link = lowered.get("link", "")
    for part in link.split(","):
        m = re.search(r"<([^>]+)>\s*;\s*rel=\"?([^\"]+)\"?", part)
        if m and m.group(2) in ("successor-version", "deprecation",
                                "sunset"):
            out["successor"] = m.group(1)
    retry = lowered.get("retry-after", "").strip()
    if retry:
        try:
            out["retry_after_s"] = min(3600.0, max(1.0, float(retry)))
        except ValueError:
            try:
                dt = parsedate_to_datetime(retry)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                out["retry_after_s"] = min(
                    3600.0, max(1.0, dt.timestamp() - now))
            except (TypeError, ValueError):
                pass
    return out


def classify_error(status: int, headers: Optional[Dict[str, str]] = None,
                   *, detail: str = "", empty: bool = False,
                   tool_valid: bool = True,
                   now: Optional[float] = None) -> ErrorClass:
    parsed = parse_deprecation_headers(headers or {}, now)
    sunset = parsed["sunset_at"]
    successor = parsed["successor"]
    if status == 200 and empty:
        return ErrorClass("empty", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 200 and not tool_valid:
        return ErrorClass("malformed", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 200:
        return ErrorClass("ok", "none", sunset_at=sunset,
                          successor=successor)
    if status == 410:
        return ErrorClass("retired", "blacklist_and_forced_migration",
                          sunset_at=sunset, successor=successor)
    if status == 404 and ("data policy" in detail.lower()
                          or "data_collection" in detail.lower()):
        # OpenRouter free endpoints refuse data_collection=deny
        # (verified live 2026-12-20: 404 "No endpoints found
        # matching your data policy"). Privacy is NOT weakened
        # to retry: quarantine this model and fall back (NVIDIA
        # direct preferred in routing), with the reason surfaced.
        return ErrorClass("privacy_policy_unavailable",
                          "quarantine_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 404:
        return ErrorClass("not_served", "quarantine_and_probe",
                          sunset_at=sunset, successor=successor)
    if status == 429:
        return ErrorClass("rate_limited", "cooldown",
                          retry_after_s=parsed["retry_after_s"],
                          sunset_at=sunset, successor=successor)
    if status == 400 and "degraded" in detail.lower():
        # Real NVIDIA test 2026-12-20: nemotron-3-ultra returned
        # 400 DEGRADED function cannot be invoked. Not a param
        # quirk; breaker + fallback, never strip-and-retry.
        return ErrorClass("degraded", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status == 400:
        return ErrorClass("quirk", "strip_param_once",
                          sunset_at=sunset, successor=successor)
    if status in (401, 403):
        return ErrorClass("key_invalid", "disable_until_key_change",
                          sunset_at=sunset, successor=successor)
    if status == 0:
        return ErrorClass("timeout", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    if status >= 500:
        return ErrorClass("server", "breaker_and_fallback",
                          sunset_at=sunset, successor=successor)
    return ErrorClass("server", "breaker_and_fallback",
                      sunset_at=sunset, successor=successor)


# ---------------------------------------------------------------- catalogue
@dataclass
class CatalogueDiff:
    provider: str
    added: List[str] = field(default_factory=list)
    removed: List[str] = field(default_factory=list)
    free_mark_lost: List[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed or self.free_mark_lost)

    def to_dict(self) -> dict:
        return {"provider": self.provider, "added": self.added,
                "removed": self.removed,
                "free_mark_lost": self.free_mark_lost}


def diff_catalogue(provider: str, previous: Sequence[str],
                   current: Sequence[str],
                   *, free_previous: Optional[Sequence[str]] = None,
                   free_current: Optional[Sequence[str]] = None
                   ) -> CatalogueDiff:
    prev, cur = set(previous), set(current)
    lost: List[str] = []
    if free_previous is not None and free_current is not None:
        lost = sorted((set(free_previous) - set(free_current)) & cur)
    return CatalogueDiff(provider, sorted(cur - prev),
                         sorted(prev - cur), lost)


# ---------------------------------------------------------------- canary
@dataclass
class GoldenTask:
    role: Role
    name: str
    prompt: str
    expect_contains: Sequence[str] = ()
    expect_tool: str = ""
    max_latency_s: float = 10.0


# Synthetic/public prompts only -- canary never touches user data.
GOLDEN_TASKS: List[GoldenTask] = [
    GoldenTask(Role.PLANNER, "decompose",
               "List 3 steps to plan a birthday party. Number them.",
               expect_contains=("1", "2", "3")),
    GoldenTask(Role.EXECUTOR, "tool_exact",
               "Call ping with ok=true.", expect_tool="ping"),
    GoldenTask(Role.CODER, "patch",
               "Write a Python function add(a,b) returning a+b.",
               expect_contains=("def add", "return")),
    GoldenTask(Role.VISION, "describe",
               "Describe this fixture image in one word: a red square.",
               expect_contains=("red",)),
    GoldenTask(Role.ANSWER, "answer_short",
               "Why is the sky blue? Answer in two short sentences.",
               expect_contains=("blue",)),
    GoldenTask(Role.CLASSIFIER, "intent_en",
               "Classify as email or research: check my inbox",
               expect_contains=("email",)),
    GoldenTask(Role.CLASSIFIER, "intent_hinglish",
               "Classify as email or research: mera inbox check karo",
               expect_contains=("email",)),
    GoldenTask(Role.EMBEDDINGS, "recall",
               "embed: the cat sat on the mat",
               expect_contains=("vector",)),
]


@dataclass
class CanaryResult:
    provider: str
    model: str
    role: Role
    passed: int
    total: int
    tool_valid: bool
    p95_latency_s: float
    score: float

    @property
    def ok(self) -> bool:
        return self.total > 0 and self.passed == self.total \
            and self.tool_valid

    def to_dict(self) -> dict:
        return {"provider": self.provider, "model": self.model,
                "role": self.role.value, "passed": self.passed,
                "total": self.total, "tool_valid": self.tool_valid,
                "p95_latency_s": round(self.p95_latency_s, 3),
                "score": round(self.score, 3), "ok": self.ok}


# Runner: (task) -> (text, tool_name, tool_valid, latency_s)
CanaryRunner = Callable[[GoldenTask], Tuple[str, str, bool, float]]


def run_canary(provider: str, model: str, role: Role,
               runner: CanaryRunner,
               tasks: Optional[Sequence[GoldenTask]] = None,
               runs: int = 1) -> CanaryResult:
    suite = [t for t in (tasks or GOLDEN_TASKS) if t.role is role]
    passed = 0
    total = 0
    tool_valid = True
    latencies: List[float] = []
    for _ in range(max(1, runs)):
        for task in suite:
            total += 1
            try:
                text, tool_name, valid, latency = runner(task)
            except Exception:
                valid, text, tool_name, latency = False, "", "", 99.0
            latencies.append(latency)
            tool_valid = tool_valid and valid
            ok = valid and latency <= task.max_latency_s
            if task.expect_tool:
                ok = ok and tool_name == task.expect_tool
            lowered = (text or "").lower()
            ok = ok and all(s.lower() in lowered
                            for s in task.expect_contains)
            if ok:
                passed += 1
    latencies.sort()
    p95 = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0.0
    score = passed / total if total else 0.0
    return CanaryResult(provider, model, role, passed, total,
                        tool_valid, p95, score)


# ---------------------------------------------------------------- lifecycle
@dataclass
class ChainEntry:
    provider: str
    model: str
    state: str = "active"   # active|watch|canary|shadow|retired
    quality: float = 0.5
    sunset_at: Optional[float] = None
    pinned: bool = False

    def key(self) -> Tuple[str, str]:
        return (self.provider, self.model)

    def to_dict(self) -> dict:
        return {"provider": self.provider, "model": self.model,
                "state": self.state, "quality": self.quality,
                "sunset_at": self.sunset_at, "pinned": self.pinned}


@dataclass
class Notification:
    text: str
    at: float = field(default_factory=time.time)
    kind: str = "lifecycle"

    def to_dict(self) -> dict:
        return {"text": self.text, "at": self.at, "kind": self.kind}


class Lifecycle:
    """Role chains + promotion state machine + notifications."""

    def __init__(self) -> None:
        self.chains: Dict[Role, List[ChainEntry]] = {
            role: [] for role in Role}
        self.rollback: Dict[Role, Optional[ChainEntry]] = {
            role: None for role in Role}
        self.notifications: List[Notification] = []
        self.catalogues: Dict[str, List[str]] = {}
        self._shadow: Dict[Tuple[Role, str, str], List[bool]] = {}

    # -- chain management ---------------------------------------------
    def set_chain(self, role: Role,
                  entries: Sequence[ChainEntry]) -> None:
        self.chains[role] = list(entries)

    def active(self, role: Role) -> Optional[ChainEntry]:
        for entry in self.chains[role]:
            if entry.state in ("active", "watch", "shadow"):
                return entry
        return None

    def pin(self, role: Role, provider: str, model: str) -> None:
        for entry in self.chains[role]:
            entry.pinned = entry.key() == (provider, model)
        if not any(e.key() == (provider, model)
                   for e in self.chains[role]):
            self.chains[role].insert(
                0, ChainEntry(provider, model, "active", pinned=True))

    def notify(self, text: str, kind: str = "lifecycle") -> None:
        self.notifications.append(Notification(text, kind=kind))

    # -- signals ---------------------------------------------------------
    def on_catalogue(self, diff: CatalogueDiff) -> List[str]:
        """Removed/free-lost active models go to watch; returns
        human-readable actions taken."""
        actions = []
        gone = set(diff.removed) | set(diff.free_mark_lost)
        for role, chain in self.chains.items():
            for entry in chain:
                if entry.provider == diff.provider \
                        and entry.model in gone \
                        and entry.state == "active":
                    entry.state = "watch"
                    actions.append(
                        f"{entry.model} left the {diff.provider} "
                        f"catalogue; {role.value} chain on watch, "
                        "canary successor scheduled")
                    self.notify(actions[-1])
        self.catalogues[diff.provider] = sorted(
            (set(self.catalogues.get(diff.provider, []))
             | set(diff.added)) - set(diff.removed))
        return actions

    def on_sunset(self, provider: str, model: str, sunset_at: float,
                  successor: str = "",
                  now: Optional[float] = None) -> str:
        now = time.time() if now is None else now
        for chain in self.chains.values():
            for entry in chain:
                if entry.key() == (provider, model):
                    entry.sunset_at = sunset_at
                    if entry.state == "active":
                        entry.state = "watch"
        when = datetime.fromtimestamp(
            sunset_at, tz=timezone.utc).date().isoformat()
        text = (f"{model} sunsets {when}; migration scheduled "
                f"before then"
                + (f" to {successor}" if successor else ""))
        self.notify(text)
        return text

    def on_retired(self, provider: str, model: str,
                   now: Optional[float] = None) -> Optional[ChainEntry]:
        """410: forced migration. Pin respected until death -- this
        is death, so the pin yields and the user is told."""
        promoted = None
        for role, chain in self.chains.items():
            for entry in chain:
                if entry.key() == (provider, model) \
                        and entry.state != "retired":
                    was_pinned = entry.pinned
                    entry.state = "retired"
                    entry.pinned = False
                    successor = next(
                        (e for e in chain
                         if e.state in ("canary", "shadow", "watch",
                                        "active")
                         and e.key() != (provider, model)), None)
                    if successor is not None:
                        self.rollback[role] = None  # old is dead
                        successor.state = "active"
                        promoted = successor
                        self.notify(
                            f"{model} retired by {provider}. Switched "
                            f"{role.value} to {successor.model}"
                            + (" (your pin died with it)" if was_pinned
                               else "")
                            + ". Undo in Settings -> Providers.")
                    else:
                        self.notify(
                            f"{model} retired by {provider} and no "
                            f"canaried successor exists for "
                            f"{role.value} yet; routing falls back "
                            "to the next provider chain.")
        return promoted

    # -- canary / shadow / promote / rollback ---------------------------
    def canary_candidate(self, role: Role, provider: str, model: str,
                         runner: CanaryRunner, *,
                         tolerance: float = 0.0,
                         active_score: Optional[float] = None,
                         index_plan: bool = False) -> CanaryResult:
        result = run_canary(provider, model, role, runner)
        entry = next((e for e in self.chains[role]
                      if e.key() == (provider, model)), None)
        if entry is None:
            entry = ChainEntry(provider, model, "canary")
            self.chains[role].append(entry)
        entry.quality = result.score
        bar = (active_score - tolerance
               if active_score is not None else 1.0)
        if role is Role.EMBEDDINGS and not index_plan:
            # Never silent-swap embeddings: side-by-side index first.
            entry.state = "canary"
            self.notify(
                f"Embeddings candidate {model} canaried "
                f"{result.passed}/{result.total}; promotion held "
                "until a side-by-side index plan exists.")
            return result
        if result.ok and result.score >= bar:
            entry.state = "shadow"
            self.notify(
                f"{model} passed {role.value} canary "
                f"{result.passed}/{result.total}; shadowing "
                "low-stakes calls before promotion.")
        else:
            entry.state = "canary"
            self.notify(
                f"{model} failed {role.value} canary "
                f"{result.passed}/{result.total}; not promoted.")
        return result

    def record_shadow(self, role: Role, provider: str, model: str,
                      agreed: bool) -> None:
        self._shadow.setdefault((role, provider, model),
                                []).append(bool(agreed))

    def shadow_agreement(self, role: Role, provider: str,
                         model: str) -> Tuple[int, float]:
        samples = self._shadow.get((role, provider, model), [])
        if not samples:
            return 0, 0.0
        return len(samples), sum(samples) / len(samples)

    def promote(self, role: Role, provider: str, model: str, *,
                min_shadow: int = 5,
                min_agreement: float = 0.8) -> bool:
        entry = next((e for e in self.chains[role]
                      if e.key() == (provider, model)), None)
        if entry is None or entry.state not in ("shadow", "canary",
                                                "watch"):
            return False
        current = self.active(role)
        if current is not None and current.pinned \
                and current.key() != (provider, model):
            self.notify(
                f"Promotion of {model} held: {current.model} is "
                "pinned by you and still alive.")
            return False
        count, agreement = self.shadow_agreement(role, provider, model)
        if count < min_shadow or agreement < min_agreement:
            return False
        if current is not None and current.key() != (provider, model):
            current.state = "watch"
            self.rollback[role] = current
        entry.state = "active"
        # Active first in chain order.
        self.chains[role].sort(
            key=lambda e: 0 if e.state == "active" else 1)
        self.notify(
            f"Promoted {model} for {role.value} after canary + "
            f"shadow ({count} calls, {agreement:.0%} agreement). "
            "Previous model kept as rollback.")
        return True

    def rollback_role(self, role: Role) -> bool:
        previous = self.rollback.get(role)
        if previous is None or previous.state == "retired":
            return False
        current = self.active(role)
        if current is not None and current.key() != previous.key():
            current.state = "canary"
        previous.state = "active"
        self.chains[role].sort(
            key=lambda e: 0 if e.state == "active" else 1)
        self.rollback[role] = None
        self.notify(f"Rolled {role.value} back to {previous.model}.")
        return True

    def status(self) -> dict:
        return {
            "chains": {role.value: [e.to_dict() for e in chain]
                       for role, chain in self.chains.items()},
            "rollback": {role.value: (e.to_dict() if e else None)
                         for role, e in self.rollback.items()},
            "notifications": [n.to_dict()
                              for n in self.notifications[-50:]],
            "catalogues": {k: len(v)
                           for k, v in self.catalogues.items()},
        }
