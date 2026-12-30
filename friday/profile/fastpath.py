"""Fast path: common commands skip heavy planning entirely.

"Open Gmail" does not need a multi-agent plan. Deterministic intent
matching routes everyday commands straight to a routine in
microseconds; anything unmatched falls through to the full operator
brain. Speed where it is free, intelligence where it is needed --
multiple paths internally, one coherent JARVIS on the surface.

Routines are GUI routines (open the site in the real browser, like a
human), not service connectors. Handlers are injected by the runtime;
with no handler the router still reports the matched routine so the
executor can run its learned GUI trajectory.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Pattern


@dataclass(frozen=True)
class FastResult:
    handled: bool
    routine: str = ""
    args: Dict[str, Any] = field(default_factory=dict)
    output: Any = None

    def __post_init__(self):
        # Strict-bool + bounded copy: "false"/1 is not handled,
        # and a caller mutating args must not rewrite the
        # routine arguments another consumer already saw.
        object.__setattr__(self, "handled", self.handled is True)
        object.__setattr__(
            self, "routine",
            self.routine[:100] if isinstance(self.routine, str)
            else "")
        args = self.args if isinstance(self.args, dict) else {}

        def _bound(value, depth=0):
            if depth > 4:
                return None
            if isinstance(value, str):
                from friday.secrets_text import contains_secret
                if contains_secret(value[:8096]):
                    try:
                        from friday.escalation.core import redact
                        value = redact(value[:8096])
                    except Exception:
                        return "[redacted]"
                value = re.sub(
                    r"(?:sk-[A-Za-z0-9_-]{8,}"
                    r"|gh[pousr]_[A-Za-z0-9]{8,}"
                    r"|AKIA[0-9A-Z]{12,}"
                    r"|xox[baprs]-[A-Za-z0-9-]{8,})",
                    "[redacted]", value)
                return value[:4000]
            if isinstance(value, bool) or value is None:
                return value
            if isinstance(value, int):
                return value if abs(value) <= 10 ** 18 else None
            if isinstance(value, float):
                import math
                return value if math.isfinite(value) else None
            if isinstance(value, (list, tuple)):
                return [_bound(v, depth + 1)
                        for v in list(value)[:32]]
            if isinstance(value, dict):
                return {_key(k): _bound(v, depth + 1)
                        for k, v in list(value.items())[:32]}
            return f"<{type(value).__name__}>"

        def _key(k):
            # Never str() a huge int key (digit-cap crash)
            # or echo a secret-shaped key name.
            if not isinstance(k, str):
                return f"<{type(k).__name__} key>"
            from friday.secrets_text import contains_secret
            if contains_secret(k):
                return "<redacted key>"
            return k[:100]

        def _value(k, v):
            if isinstance(k, str):
                split = re.sub(
                    r"(?<=[a-z0-9])(?=[A-Z])"
                    r"|(?<=[A-Z])(?=[A-Z][a-z])", "_", k)
                tokens = re.findall(r"[a-z]+", split.lower())
                pairs = set(zip(tokens, tokens[1:]))
                if set(tokens) & {
                        "password", "passwd", "passphrase",
                        "passcode", "passkey", "secret",
                        "token", "session", "cookie", "otp",
                        "totp", "auth", "private", "credential",
                        "credentials", "bearer", "mnemonic",
                        "cvv", "cvc", "ssn", "iban", "jwt",
                        "signature", "pwd"} or pairs & {
                        ("api", "key"), ("access", "key"),
                        ("signing", "key"),
                        ("encryption", "key"),
                        ("decryption", "key"),
                        ("master", "key"), ("recovery", "key"),
                        ("security", "key"),
                        ("verification", "code"),
                        ("recovery", "code"),
                        ("backup", "code"), ("card", "number"),
                        ("seed", "phrase")} or any(
                        tag in k.lower().replace("_", "")
                        for tag in ("apikey", "password",
                                    "secret", "token",
                                    "credential")):
                    return "[redacted]"
            return _bound(v)
        object.__setattr__(self, "args", {
            _key(k): _value(k, v)
            for k, v in list(args.items())[:32]})


def _explicit_false(value: Any) -> bool:
    if value is False:
        return True
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return value == 0 or value != value
    return isinstance(value, str) and \
        value.strip().lower() in (
            "false", "failed", "failure", "error", "refused",
            "denied", "cancelled", "canceled", "killed",
            "incomplete", "no", "off", "0", "pending",
            "queued", "partial", "unknown")


def _explicit_true(value: Any) -> bool:
    if value is True:
        return True
    if isinstance(value, (int, float)) \
            and not isinstance(value, bool):
        return value == value and value != 0
    return isinstance(value, str) and \
        value.strip().lower() in ("true", "yes", "1", "on")


def _handler_failed(output: Any) -> bool:
    """Explicit failure shapes from a routine handler.

    A declared non-done status (partial/queued/pending/
    unknown/...) is not a handled routine, in dict or
    object form alike; no status keeps the legacy reading.
    """
    if output is False or _explicit_false(output) \
            and isinstance(output, (int, float, str)):
        return True
    if isinstance(output, dict):
        if any(_explicit_false(output.get(key)) for key in
               ("ok", "success", "handled", "verified",
                "done", "complete", "completed")):
            return True
        if any(_explicit_true(output.get(key)) for key in (
                "truncated", "partial", "failed", "failure",
                "refused", "denied", "cancelled", "canceled",
                "killed", "incomplete", "pending",
                "queued")) or output.get("errors"):
            return True
        if any(isinstance(output.get(key), str)
               and output[key].strip()
               and output[key].strip().lower() not in (
                   "done", "completed", "complete",
                   "success", "ok")
               for key in ("state", "outcome", "verdict")):
            return True
        status = output.get("status")
        if isinstance(status, str) and status.strip() \
                and status.strip().lower() not in (
                    "done", "completed", "complete",
                    "success", "ok"):
            return True
        return bool(output.get("error"))
    if output is None or isinstance(
            output, (bool, int, float, str, list, tuple)):
        return False
    if any(_explicit_false(getattr(output, key, None))
           for key in ("ok", "success", "handled",
                       "verified", "done", "complete",
                       "completed")):
        return True
    if any(_explicit_true(getattr(output, key, None))
           for key in ("truncated", "partial", "failed",
                       "failure", "refused", "denied",
                       "cancelled", "canceled", "killed",
                       "incomplete", "pending", "queued")) \
            or getattr(output, "errors", None):
        return True
    if any(isinstance(getattr(output, key, None), str)
           and getattr(output, key).strip()
           and getattr(output, key).strip().lower() not in (
               "done", "completed", "complete", "success",
               "ok")
           for key in ("state", "outcome", "verdict")):
        return True
    status = getattr(output, "status", None)
    if isinstance(status, str) and status.strip() \
            and status.strip().lower() not in (
                "done", "completed", "complete", "success",
                "ok"):
        return True
    return bool(getattr(output, "error", None))

@dataclass
class _Rule:
    pattern: Pattern[str]
    routine: str
    handler: Optional[Callable[[Dict[str, Any]], Any]] = None


# Everyday commands -> GUI routine names. URLs are where a human would
# go in the browser; there is no Gmail/Maps API anywhere in this path.
_BUILTIN: List[tuple] = [
    (r"^(?:open|check|show)(?: my)? (?:e-?mail|gmail|inbox)$", "open_gmail"),
    # Hinglish read-only service checks: "mera gmail check
    # karo", "gmail kholo", "youtube pe <q> chalao".  Anchored
    # on check/open verbs only, so send/compose/delete phrasing
    # never rides the read-only routine.
    (r"^(?:mera|meri|my)?\s*(?:gmail|inbox|e-?mail)\s+"
     r"(?:check karo|check kar do|check|kholo|khol do|"
     r"open karo|dikhao|dekho)$", "open_gmail"),
    (r"^(?:check karo|check kar do|kholo|khol do)\s+"
     r"(?:mera|meri|my)?\s*(?:gmail|inbox|e-?mail)$",
     "open_gmail"),
    (r"^(?:open|show)(?: google)? maps?(?: for (?P<query>.+))?$", "open_maps"),
    (r"^(?:google\s+)?maps?\s+(?:kholo|khol do|open karo|"
     r"dikhao)$", "open_maps"),
    (r"^(?:open|play)(?: on)? youtube(?: (?P<query>.+))?$", "open_youtube"),
    (r"^youtube\s+(?:kholo|khol do|open karo|chalao|dikhao)$",
     "open_youtube"),
    (r"^youtube\s+(?:pe|par|me|mein)\s+(?P<query>.+?)\s+"
     r"(?:chalao|bajao|lagao|dikhao|search karo)$",
     "open_youtube"),
    (r"^(?P<query>.+?)\s+youtube\s+(?:pe|par|me|mein)\s+"
     r"(?:chalao|bajao|lagao|dikhao)$", "open_youtube"),
    (r"^(?:open|launch) (?P<app>[a-z0-9 ._-]+)$", "open_app"),
    (r"^(?:search|google)(?: for)? (?P<query>.+)$", "web_search"),
    (r"^what(?:'s| is) the time$", "tell_time"),
    (r"^what time is it$", "tell_time"),
    (r"^what(?:'s| is) (?:the )?date(?: today)?$", "tell_date"),
    (r"^what(?:'s| is) today'?s date(?: and day)?$",
     "tell_date"),
    (r"^what day is it(?: today)?$", "tell_date"),
    # Local date/time under its everyday spellings, Hinglish
    # included; another city / yesterday / tomorrow are not
    # the local deterministic answer and stay unhandled.
    (r"^(?:what(?:'s| is) the time now|tell me the time|"
     r"(?:abhi )?time kya hai|samay kya hai|time batao|"
     r"current time)$", "tell_time"),
    (r"^(?:what day is today|which day is it(?: today)?|"
     r"tell me the date|aaj ki date kya hai|"
     r"aaj tarikh kya hai|aaj ki tarikh kya hai|"
     r"aaj tarikh kay ahe|aajchi tarikh|tarikh batao|"
     r"aaj kaun sa din hai|date batao|current date|"
     r"aaj tarikh kiti ahe|aajcha divas konta|"
     r"aajcha divas kay ahe|aaj kya tarikh hai|"
     r"tarikh kya hai aaj ki|date batao aaj ki|"
     r"din batao aaj ka|aaj ka din batao|"
     r"today date please|आजची तारीख|"
     r"आजची तारीख काय आहे|आज की तारीख क्या है|"
     r"आज का दिन)$",
     "tell_date"),
    (r"^(?:aajchi tarikh kay ahe|aaj konta divas ahe|"
     r"aaj divas konta ahe|aaj ki tarikh batao|"
     r"tarikh batao aaj|din kya hai aaj|"
     r"aaj kaun sa din|what date is it today|"
     r"todays date|date today|aaj date kya hai|"
     r"आज का दिन क्या है|आज तारीख क्या है)$",
     "tell_date"),
    # Compositional today-date: today-word + date noun +
    # optional ask word, in English/Hinglish/Marathi/
    # Devanagari orderings, instead of enumerating every
    # phrasing. Anchored whole-command, so another day
    # (kal/parso/tomorrow), another place (tokyo me ...)
    # or a named weekday (next monday date) never matches.
    (r"^(?:"
     r"(?:what(?:'s|s| is)?|which)(?: is)? (?:the )?"
     r"(?:today'?s |todays )?(?:day|date)(?: today| is it)?|"
     r"today'?s? (?:day|date)|todays (?:day|date)|"
     r"(?:aaj|aajchi|aajcha|aajche|ajchi|ajcha|ajche)"
     r"(?: (?:ka|ki|ke|cha|chi|che))?"
     r" (?:din|divas|tarikh|tareekh|date)"
     r"(?: (?:batao|bata|dikhao|kya hai|kay ahe|kay|konta|"
     r"kaun sa hai|kaun sa|kiti ahe|hai|ahe))?"
     r")$",
     "tell_date"),
    (r"^(?:(?:tarikh|tareekh|date|din) "
     r"(?:kya hai|kay ahe|batao|bata)|"
     r"आज(?:ची|चा|चे| का| की| के)? (?:दिन|तारीख|तारिख)"
     r"(?: (?:कौन सा है|कौन सा|क्या है|काय आहे|काय|बताओ|बता))?"
     r")$",
     "tell_date"),
    # Round11 date shapes, same compositional idea: var
    # (weekday) noun, konsa/konta question-first order,
    # sanga (tell) and aahe spellings, din-aur-tarikh
    # conjunction, noun-first aaj suffix, please/current/
    # abhi forms. Anchored, so kal/udya/exam-date/weather
    # and offset dates never match.
    (r"^(?:aaj|aajchi|aajcha|aajche|ajchi|ajcha|ajche)"
     r"(?: (?:ka|ki|ke|cha|chi|che))?"
     r"(?: (?:konsa|kaun sa|konta))?"
     r" (?:din|divas|tarikh|tareekh|date|var)"
     r"(?: (?:aur|and) (?:din|divas|tarikh|tareekh|date|var))?"
     r"(?: (?:batao|bata|sanga|dikhao|kya hai|kay aahe|"
     r"kay ahe|kay|konta|konsa|kaun sa hai|kaun sa|"
     r"kiti aahe|kiti ahe|hai|aahe|ahe))?$",
     "tell_date"),
    (r"^(?:(?:date|tarikh|tareekh|din|var|day)"
     r"(?: (?:kya hai|kay aahe|kay ahe|batao|bata|sanga))? aaj|"
     r"(?:day and date|date and day|date|day) today"
     r"(?: please)?|today'?s? (?:date|day) please|"
     r"todays (?:date|day) please|"
     r"current (?:date|day)"
     r"(?: (?:batao|bata|please|kya hai))?|"
     r"abhi(?: ki| ka| ke)? (?:date|tarikh|tareekh|din)"
     r"(?: (?:kya hai|batao|bata|please))?)$",
     "tell_date"),
    (r"^आज(?:चा|ची|चे| का| की| के)?"
     r"(?: (?:कोणता|कोणती|कौन सा|कौन सी))?"
     r" (?:वार|दिन|तारीख|तारिख)"
     r"(?: (?:आहे|काय आहे|क्या है|सांगा|बताओ))?$",
     "tell_date"),
    # Round12 date shapes: na/bhai particles, tell/batao/
    # sanga-first order, noun-first aaj-ki suffix, day-and-
    # date conjunction, Marathi divas-konta and Devanagari
    # divas noun. Anchored, so kal/udya/exam/weather and
    # offset dates never match.
    (r"^(?:(?:please )?(?:tell me|tell) (?:the )?"
     r"(?:today'?s |todays )?(?:date|day)"
     r"(?: and (?:date|day))?(?: today)?|"
     r"today'?s? (?:day|date) and (?:date|day)|"
     r"todays (?:day|date) and (?:date|day))$",
     "tell_date"),
    (r"^(?:(?:batao|bata|sanga) aaj(?:chi|cha|che| ki| ka| ke)?"
     r" (?:tarikh|tareekh|date|din|divas|var)|"
     r"(?:tarikh|tareekh|date|din|divas|var)"
     r" (?:batao|bata|sanga|kya hai|kay aahe)(?: na)?"
     r" aaj(?: ki| ka| ke| chi| cha)?)$",
     "tell_date"),
    (r"^(?:aaj|aajchi|aajcha|aajche)"
     r"(?: (?:ka|ki|ke|cha|chi|che))?"
     r" (?:din|divas|tarikh|tareekh|date|var)"
     r"(?: (?:batao|bata|sanga|kya hai|kay aahe|kay|"
     r"konta|konsa)(?: (?:aahe|ahe|hai))?)?"
     r"(?: (?:na|bhai))?$",
     "tell_date"),
    (r"^आज(?:चा|ची|चे| का| की)?"
     r" (?:दिवस|वार|दिन|तारीख|तारिख)"
     r"(?: (?:कोणता|कोणती|काय|आहे|काय आहे))?$",
     "tell_date"),
    # Round13 date shapes: bata-do/dijiye polite forms,
    # please-first, konta-aahe-sanga order, noun-first aaj
    # suffix, din-tarikh conjunction/dono, which-day-is-
    # today, Devanagari sanga-final. Anchored, so kal/udya/
    # exam/mausam/next-monday never match.
    (r"^(?:(?:please )?(?:batao|bata do|sanga|sanga na) "
     r"aaj(?:chi|cha|che| ki| ka| ke)? "
     r"(?:tarikh|tareekh|date|din|divas|var)|"
     r"(?:tarikh|tareekh|date|din|divas|var) bata do"
     r"(?: na)?(?: aaj(?: ki| ka| ke| chi| cha)?)?|"
     r"aaj(?: ki| ka| ke| chi| cha)? "
     r"(?:tarikh|tareekh|date|din|divas|var) "
     r"(?:bata do|bata dijiye|batao dijiye))$",
     "tell_date"),
    (r"^(?:aaj konta (?:divas|din|var) aahe sanga|"
     r"(?:divas|din|var) konta aahe aaj(?:cha|chi)?|"
     r"which day is today|"
     r"(?:date and day|day and date) "
     r"(?:batao|bata do|bata)|"
     r"din aur tarikh (?:bata do|batao|bata)|"
     r"aaj din tarikh dono (?:batao|bata do|bata))$",
     "tell_date"),
    (r"^(?:आज कोणता (?:दिवस|वार|दिन) आहे सांगा|"
     r"(?:तारीख|तारिख|दिवस|वार) सांगा आज(?:ची|चा|चे)?)$",
     "tell_date"),
    # Round14 date shapes: sanga-aajchi noun-first,
    # var/din sanga, please-sanga, abhi bata-do and
    # current-tarikh forms. Anchored, so kalchi/udya/
    # exam/mausam/next-var never match.
    (r"^(?:(?:tarikh|tareekh|date|din|divas|var) sanga"
     r"(?: na)? aaj(?:chi|cha|che| ki| ka| ke)?|"
     r"aaj(?:cha|chi|che)? (?:var|din|divas|tarikh|date)"
     r" sanga(?: na)?|please sanga aaj(?:chi|cha)?"
     r" (?:tarikh|date|din|var)|aaj date sanga|"
     r"abhi(?: ki| ka| ke)? (?:tarikh|tareekh|date|din|var)"
     r" bata do|current (?:tarikh|tareekh|date|din|var)"
     r"(?: batao| bata do| bata)?|aaj var konta sanga|"
     r"var konta sanga aaj(?:cha|chi)?)$",
     "tell_date"),
    (r"^(?:take a )?screenshot$", "screenshot"),
    (r"^(?P<action>pause|play|resume|next|previous|skip)"
     r"(?: the| this| any| all)? (?:music|song|track|playback|"
     r"video|episode|podcast|audio|media)"
     r"(?: or (?:music|video|audio|media))?"
     r"(?: that(?:'s| is) playing)?$", "media_control"),
    (r"^(?P<action>mute|unmute)(?: the)?(?: volume| sound| audio)?$",
     "volume"),
    (r"^volume (?P<action>up|down)$", "volume"),
    (r"^(?:please )?(?:open|launch) (?P<app>[a-z0-9 .+_-]+)$",
     "open_app"),
    (r"^(?:lock)(?: the)? (?:laptop|computer|screen)$", "lock_screen"),
]


_BUILTIN_COMPILED: Optional[tuple] = None


class FastPathRouter:
    def __init__(self, *, with_builtins: bool = True) -> None:
        self._rules: List[_Rule] = []
        # Strict: "false"/1 is not an opt-in to builtins.
        if with_builtins is True:
            # Compiled once, shared (suite44-fix-b): every
            # router construction recompiled all builtin
            # patterns, thrashing the stdlib 512-entry re
            # cache the planner lanes also depend on.
            # Patterns are immutable; each router still gets
            # its own rule list/objects for add().
            global _BUILTIN_COMPILED
            if _BUILTIN_COMPILED is None:
                _BUILTIN_COMPILED = tuple(
                    (re.compile(pattern, re.IGNORECASE), routine)
                    for pattern, routine in _BUILTIN)
            self._rules = [
                _Rule(pattern, routine)
                for pattern, routine in _BUILTIN_COMPILED]

    def add(self, pattern: str, routine: str,
            handler: Optional[Callable[[Dict[str, Any]], Any]] = None) -> None:
        if not isinstance(pattern, str) or len(pattern) > 500 \
                or not isinstance(routine, str) \
                or not routine or len(routine) > 100 \
                or (handler is not None and not callable(handler)) \
                or len(self._rules) >= 256:
            raise ValueError("invalid fast-path rule")
        self._rules.append(_Rule(re.compile(pattern, re.IGNORECASE),
                                 routine, handler))

    def route(self, command: str) -> FastResult:
        """Match a command. Unmatched -> handled=False, operator's turn."""
        if not isinstance(command, str) or len(command) > 20000:
            return FastResult(False)
        text = " ".join(command.strip().lower().split()).rstrip(".!?")
        # Strip a leading wake/name address: "jarvis, open gmail".
        # Only a real wake/name address is stripped: any
        # leading word ("no, open gmail", "delete, open
        # gmail") previously rode the read-only routine.
        text = re.sub(r"^(?:hey )?(?:jarvis|friday)[, ]+"
                      r"(?=(?:open|check|show|play|"
                      r"search|google|what|take|lock|gmail|youtube|"
                      r"mera|meri)\b)", "", text, count=1) \
            if "," in command else text
        for rule in self._rules:
            m = rule.pattern.match(text)
            if m:
                args = {k: v for k, v in m.groupdict().items() if v}
                # A compound command is not one routine: "open
                # spotify and play X" must reach the planner, not
                # be swallowed as an app literally named
                # "spotify and play X" (the text20 T02 failure).
                app = args.get("app", "")
                if rule.routine == "open_app" and (
                        "," in app or " and " in app
                        or " then " in app):
                    return FastResult(False)
                # A pronoun/generic is not an app identity:
                # "open it/that" has no antecedent on this
                # lane, so opening an app literally named
                # "it" is acting on a guess. The planner /
                # model lane owns reference resolution.
                if rule.routine == "open_app" and app.strip() \
                        .lower() in (
                            "it", "that", "this", "them", "him",
                            "her", "usko", "isko", "woh", "yeh",
                            "the app", "app", "the file", "file",
                            "the button", "button"):
                    return FastResult(False)
                query = args.get("query", "")
                if query.startswith(("and ", "then ")) or re.search(
                        r"\s+(?:and|then)\s+(?:open|play|pause|"
                        r"search|write|save|close|scroll|set|go|"
                        r"click|delete|remove|pay|buy|book|order|"
                        r"send|post|publish|upload|share|submit|"
                        r"forward|reply|message|email|dm|text|"
                        r"call|transfer|checkout|download|install|"
                        r"run|execute|kill|restart|shutdown)\b",
                        query):
                    return FastResult(False)
                # Prohibition and non-English compound tails
                # are instructions constraining/continuing
                # the task, never search text: "search
                # flights but do not book", "hotels, do not
                # pay", "monsoon search karo aur pehla
                # result kholo" swallowed whole here made
                # the prohibition/compound clause the query
                # and dropped the second action. Decline so
                # the clause planner (which strips trailing
                # prohibitions and splits compounds) owns it.
                if query and (
                        re.search(
                            r"(?:^|[\s,]+)(?:but\s+)?"
                            r"(?:do\s+not|don't|dont|never)\s+"
                            r"(?:\w+\s+){0,3}?(?:book|pay|buy|"
                            r"order|send|click|open|delete|"
                            r"submit|anything|it|that)\b",
                            query)
                        or re.search(
                            r"\s+(?:aur|ani|aani|phir|mag|"
                            r"nantar|but)\s+(?:\w+\s+){0,4}?"
                            r"(?:kholo|khol|ughad|ughda|karo|"
                            r"kara|bhejo|bhej|pathav|dabao|"
                            r"chalao|bajao|likho|open|play|"
                            r"pause|click|send|book|pay)\b",
                            query)
                        or re.search(
                            r"\b(?:mat|nako|naka)\s+"
                            r"(?:karo|karna|kar|kara)\b", query)
                        or re.search(
                            r"^(?:par|pe|mein|me|var)\s+"
                            r".*\b(?:search|kholo|karo|kara)\b",
                            query)):
                    return FastResult(False)
                if rule.handler is None:
                    return FastResult(True, rule.routine, args, None)
                try:
                    output = rule.handler(dict(args))
                except Exception:
                    # A crashed handler handled nothing; fall
                    # through to the planner instead of
                    # fabricating a handled routine.
                    return FastResult(False)
                if _handler_failed(output):
                    return FastResult(False)
                return FastResult(True, rule.routine, args, output)
        return FastResult(False)
