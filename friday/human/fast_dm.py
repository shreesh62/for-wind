"""Deterministic fast path for "message X on Instagram/Gmail/WhatsApp".

Adopted mechanisms (licence-clean reimplementation, 2026-12-20
Gemini-claims research): Opensky/localdive exact-command fast path
(zero model calls for known shapes), openSkydive checked batching
(never batch through send), DeskDive confirm gate that synthetic
input cannot approve. JARVIS already had the confirm gate and
observation-bound operator; what was missing was a slot-parsed
macro, so every DM paid an LLM round-trip and a blind plan.

Shape: parse slots -> speculative pre-open steps (safe, reversible:
open inbox, search recipient, open thread, type draft) run while
the confirm turn is pending -> send step only after exact confirm,
fresh re-grounding, submit-guard idempotency in the operator.
Ambiguous recipient (multiple exact matches) refuses and asks;
never guesses a person. Message text is a slot, so the routine
key is stable across messages (slot-parameterised muscle memory).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional
from urllib.parse import quote

from friday.human.routines import RoutineStep

APPS = {
    "instagram": {
        "inbox": "https://www.instagram.com/direct/inbox/",
        "search_label": "Search",
        "composer_label": "Message...",
        "send_label": "Send",
        "toggle": "messaging",
    },
    "whatsapp": {
        "inbox": "https://web.whatsapp.com/",
        "search_label": "Search or start new chat",
        "composer_label": "Type a message",
        "send_label": "Send",
        "toggle": "messaging",
    },
    "gmail": {
        "inbox": "https://mail.google.com/mail/u/0/#inbox",
        "search_label": "Search mail",
        "composer_label": "Message Body",
        "send_label": "Send",
        "toggle": "email",
    },
}

# "message jasleen on instagram saying hi" / "instagram pe jasleen
# ko message karo: hi" / "send 'hi' to jasleen on whatsapp"
_PATTERNS = [
    # Quoted message first: send 'meet at 5 to discuss' to <person> on
    # whatsapp -- the unquoted pattern would split at the "to" inside
    # the quotes and invent a recipient out of the message tail.
    re.compile(
        r"^send\s+(?P<q>['\"])(?P<msg>.+?)(?P=q)\s+to\s+"
        r"(?P<who>.+?)\s+on\s+"
        r"(?P<app>instagram|insta|ig|whatsapp|wa|gmail)$", re.IGNORECASE),
    re.compile(
        r"^(?:message|dm|text)\s+(?P<who>.+?)\s+on\s+"
        r"(?P<app>instagram|insta|ig|whatsapp|wa|gmail)(?:\s+"
        r"(?:saying|that)|\s*:)\s*(?P<msg>.+)$", re.IGNORECASE),
    re.compile(
        r"^send\s+(?P<msg>.+?)\s+to\s+(?P<who>.+?)\s+on\s+"
        r"(?P<app>instagram|insta|ig|whatsapp|wa|gmail)$", re.IGNORECASE),
    re.compile(
        r"^(?P<app>instagram|insta|ig|whatsapp|wa|gmail)\s+(?:pe|par)\s+"
        r"(?P<who>.+?)\s+ko\s+(?:message|dm)\s+"
        r"(?:karo|kar|bhejo|bhej)\s*(?:saying|:)?\s*(?P<msg>.+)$",
        re.IGNORECASE),
    re.compile(
        r"^(?P<who>.+?)\s+ko\s+(?P<app>instagram|insta|ig|whatsapp|wa|gmail)\s+"
        r"(?:pe|par)\s+(?:message|dm)\s+(?:karo|kar|bhejo|bhej)\s*"
        r"(?:saying|:)?\s*(?P<msg>.+)$", re.IGNORECASE),
]


@dataclass
class DmPlan:
    app: str
    recipient: str
    message: str
    toggle: str
    pre_confirm_steps: List[RoutineStep] = field(default_factory=list)
    send_steps: List[RoutineStep] = field(default_factory=list)

    def __post_init__(self):
        if not isinstance(self.app, str) or self.app not in APPS \
                or not isinstance(self.recipient, str) \
                or not self.recipient.strip() \
                or len(self.recipient) > 60 \
                or "@" in self.recipient or "/" in self.recipient \
                or "\\" in self.recipient \
                or any(ord(c) < 32 or ord(c) == 127
                       for c in self.recipient) \
                or not isinstance(self.message, str) \
                or not self.message.strip() \
                or len(self.message) > 4000:
            raise ValueError("invalid DM plan")
        self.recipient = self.recipient.strip()
        self.toggle = APPS[self.app]["toggle"]
        for name in ("pre_confirm_steps", "send_steps"):
            steps = getattr(self, name)
            if steps is None:
                steps = []
            if not isinstance(steps, (list, tuple)) \
                    or len(steps) > 50 or not all(
                        isinstance(s, RoutineStep) for s in steps):
                raise ValueError("invalid DM plan steps")
            setattr(self, name, list(steps))


    def _valid_identity(self) -> bool:
        if not (self.app in APPS
                and self.toggle == APPS[self.app]["toggle"]
                and isinstance(self.recipient, str)
                and bool(self.recipient.strip())
                and len(self.recipient) <= 60
                and not any(ord(c) < 32 or ord(c) == 127
                            for c in self.recipient)
                and not any(c in self.recipient
                            for c in "@/\\")
                and isinstance(self.message, str)
                and bool(self.message.strip())
                and len(self.message) <= 4000):
            return False
        # Steps are bound to the identity: a mutated step
        # list (recipient click swapped, send target
        # changed, draft text altered) is not the plan the
        # confirm prompt names, however valid the identity
        # fields still read.  Runtime layout hashes and the
        # selector-heal flag are execution state, not
        # identity, and are ignored.
        try:
            expected = build_dm_plan(
                self.app, self.recipient.strip(),
                self.message)
        except ValueError:
            return False

        def _shape(steps):
            if not isinstance(steps, (list, tuple)):
                return None
            out = []
            for step in steps:
                if not isinstance(step, RoutineStep):
                    return None
                out.append((
                    step.action, step.target, step.text,
                    step.expect, step.exact is True,
                    step.preserve_draft is True,
                    step.allow_submit_keys is True,
                    step.optional is True, step.selector,
                    step.aria_label, step.only_if_value))
            return out

        return _shape(self.pre_confirm_steps) == \
            _shape(expected.pre_confirm_steps) \
            and _shape(self.send_steps) == \
            _shape(expected.send_steps)

    @property
    def routine_key(self) -> str:
        """Stable across message text: muscle memory per app+person."""
        if not self._valid_identity():
            return "dm:invalid"
        return f"dm:{self.app}:{self.recipient.strip().lower()}"

    @property
    def clear_steps(self) -> List[RoutineStep]:
        """Decline cleanup: empty the speculative draft. Only run
        when the pre-confirm draft actually landed (preserve_draft
        refusal means the composer holds the user's own draft,
        which must never be cleared)."""
        if not self._valid_identity():
            return []  # mutated plan clears nothing
        cfg = APPS[self.app]
        return [RoutineStep("type", cfg["composer_label"], text="",
                            exact=True,
                            only_if_value=self.message)]

    @property
    def confirm_prompt(self) -> str:
        if not self._valid_identity():
            return "Invalid message plan; nothing to confirm."
        return (f"Send on {self.app} to {self.recipient}: "
                f"{self.message!r}? (yes/no)")


# Unquoted instruction tails that are NOT message content:
# negation ("don't send", "bhejo mat"), deferral ("later",
# "at 9pm"), draft-only and a second send instruction.  The
# fast lane used to swallow these into the message text and
# would have sent them; refusing sends the shape to the
# general lane, which honours the constraint.  Quoted message
# content is literal and exempt.
_TAIL_REFUSAL = re.compile(
    r"(?:^|[,;]\s*|\s+but\s+|\s+par\s+|\s+pan\s+|\s+and\s+also\s+)"
    r"(?:don'?t|do\s+not|never|mat|nahi|nahin|nako)\b"
    r"[^.!?]*\b(?:send|bhej\w*|pathav\w*|press|enter)\b"
    r"|\b(?:bhejo|bhej\w*|send|pathav\w*|pathvu)\s+"
    r"(?:mat|nako|nahi|nahin)\b"
    r"|\band\s+\w+(?:\s+\w+)?\s+saying\b"
    r"|^(?:hi|hello|hey|namaste|namaskar|suprabhat|"
    r"shubh\s+(?:sakal|ratri|sandhyakal|dipawali|diwali)|"
    r"happy\s+(?:birthday|anniversary|new\s+year)|"
    r"vaddivasachya\s+shubhechha|shubhechha|abhinandan|"
    r"eid\s+mubarak|congratulations|congrats|"
    r"all\s+the\s+best|best\s+wishes|"
    r"good\s+(?:morning|evening|afternoon|night))[,\s]+"
    r"(?:tomorrow\s+morning|next\s+(?:week|month|year)|"
    r"(?:kal|udya|parva)(?:\s+(?:pathav|bhejo|send))?|"
    r"(?:birthday|vaddivas\w*)\s+(?:la|ko)|"
    r"\d{1,2}\s+tarikh\s+(?:la|ko)|"
    r"(?:kal|udya)\s+(?:subah|sakali|shaam|sandhyakali)|"
    r"aaj\s+(?:shaam|sham)\s+ko|month\s+end(?:\s+la)?|"
    r"\w+(?:\s+madhe)?\s+(?:aalyavar|alyavar|"
    r"pohchlyavar|baslyavar|gelyavar)|"
    r"(?:ratri|subah|sakali|shaam|sham)\s+\d{1,2}"
    r"(?::\d{2})?\s*(?:baje|vajta|la|ko)|"
    r"(?:somvar|mangalvar|budhvar|guruvar|shukravar|"
    r"shanivar|ravivar)i?\s+(?:sakali|subah|morning)|"
    r"(?:monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday)\s+(?:morning|evening|night)|"
    r"pudhchya\s+\w+|agle\s+\w+|"
    r"(?:in|after)\s+(?:\d+|one|two|three|four|five|six|"
    r"seven|few)\s+(?:days?|weeks?|months?)|"
    r"\w+\s+(?:divsani|divasani|din\s+baad|dino\s+baad)|"
    r"after\s+college|"
    r"after\s+school|when\s+free|in\s+an?\s+hour|"
    r"(?:this\s+)?weekend(?:\s+(?:la|ko))?|"
    r"\w+\s+(?:minitani|minutani|taasane|tasane)|"
    r"\w+\s+(?:minute|ghante)\s+baad|"
    r"\w+\s+zal[ay]avar|\w+nantar|"
    r"on\s+(?:monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday)|sham\s+ko|shaam\s+ko|sandhyakali|"
    r"aaj\s+sandhyakali|aaj\s+raat\s+ko|ratri|sakali|"
    r"subah|parva|jevlyavar|ghari\s+gelyavar|"
    r"baad\s+me(?:in)?|if\s+possible|"
    r"at\s+\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?|"
    r"\d{1,2}(?::\d{2})?\s*(?:baje|vajta|la)|"
    r"after\s+\d+\s+(?:minutes?|mins?|hours?)|"
    r"(?:next\s+)?(?:monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday)(?:\s+ko)?|"
    r"(?:somvar|mangalvar|budhvar|guruvar|shukravar|"
    r"shanivar|ravivar)i?)"
    r"(?:[,;]?\s*(?:pathav|bhejo|send))?\s*\.?$"
    r"|^(?:hi|hello|hey|namaste|good\s+(?:morning|evening|"
    r"afternoon|night))[,;]\s*"
    r"(?:send\s+(?:it\s+)?)?"
    r"(?:ratri|sakali|jevlyavar|ghari\s+gelyavar|tomorrow|"
    r"at\s+\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?)\s*"
    r"(?:pathav|bhejo|send)?\s*\.?$"
    r"|[,;]\s*(?:preview\s+first|show\s+preview\s+first|"
    r"pehle\s+preview\s+dikhao|aadhi\s+preview\s+dakhav|"
    r"(?:aadhi\s+mala|mala\s+aadhi)\s+dakhav"
    r"(?:\s+magach\s+pathav)?|"
    r"(?:pehle\s+mujhe|mujhe\s+pehle)\s+dikhao"
    r"(?:\s+phir\s+bhejo)?|"
    r"dakhavlyashivay\s+(?:pathvu|pathav)\s+nako|"
    r"dikhaye\s+bina\s+(?:mat\s+bhejo|bhejna\s+mat)|"
    r"(?:approval|manjuri|permission)\s+milalyashivay\s+"
    r"(?:pathvu|pathav)\s+nako|"
    r"(?:approval|manjuri|permission)\s+ke\s+bina\s+"
    r"(?:mat\s+bhejo|bhejna\s+mat)|"
    r"ho\s+mhanalyavarach\s+pathav|"
    r"haan\s+bolne\s+par\s+hi\s+bhejo|"
    r"hold\s+it|wait\s+before\s+sending|"
    r"send\s+(?:it\s+)?after\s+i\s+(?:confirm|say|approve)|"
    r"mi\s+sanglyavar\s+pathav|main\s+bolu\s+tab\s+bhejo|"
    r"confirm\s+(?:kelyavar|karne\s+ke\s+baad)\s+"
    r"(?:pathav|bhejo)|show\s+me\s+before\s+sending|"
    r"(?:dikha|dekh)\s+ke\s+bhejo|"
    r"(?:dakhavun|baghun|check\s+karun|vicharun|"
    r"confirm\s+karun)\s+pathav|"
    r"(?:check|confirm|puchh)\s+(?:karke|ke)\s+bhejo|"
    r"(?:approval|manjuri|permission)\s+"
    r"(?:gheun\s+pathav|milalyavar\s+pathav|"
    r"milne\s+par\s+bhejo)|thevun\s+de|rakho\s+abhi|"
    r"save\s+(?:karun\s+thev\w*|karke\s+rakho)|"
    r"aadhi\s+dakhav\s+mag\s+pathav|"
    r"pehle\s+dikha\s+phir\s+bhejna|"
    r"pathavnyapurvi\s+dakhav|"
    r"bhejne\s+se\s+pehle\s+dikhana|"
    r"edit\s+karun\s+dakhav|badal\s+kar\s+dikhao|"
    r"mi\s+(?:ok|hoy)\s+mhanalyavar\s+pathav|"
    r"main\s+haan\s+bolu\s+tab\s+bhejo|"
    r"(?:approval|manjuri|permission)\s+shivay\s+"
    r"pathvu\s+nako|"
    r"bina\s+(?:approval|manjuri|permission)\s+"
    r"(?:bhejna\s+mat|mat\s+bhejo|bhejo\s+mat))\s*\.?$"
    # Compound tail: a second consequential act after
    # and/ani/aur is not message content.
    r"|\b(?:and|ani|aur|mag|phir)\s+(?:also\s+)?"
    r"(?:delete|block|report|archive|pin|star|mute|"
    r"forward|edit|unsend|email|message|dm|send|call|"
    r"phone|remind|pay)\b"
    r"|\b(?:ani|aur|mag|phir)\b[^.]*\b"
    r"(?:delete|block|report|archive|mute|call|phone|"
    r"remind)\s+"
    r"(?:kar|karo)\b"
    r"|[,;]\s*also\s+(?:call|phone|remind|pay|message|"
    r"email|send|delete|block)\b"
    r"|\b(?:ani|aur)\b[^.]*\b\d+\s*(?:rupees?|rs\.?)?\s*"
    r"(?:pathav|bhejo|bhej\s+do)\b"
    r"|\b(?:ani|aur)\b[^.]*\b(?:email|message|dm)\s+"
    r"(?:kar|karo)\b"
    r"|[,;]\s*also\s+book\b"
    r"|\b(?:aadhi\s+baghayla\s+de|pehle\s+padh\s+ke\s+sunao|"
    r"vachun\s+dakhav|check\s+karun\s+dakhav|"
    r"(?:fakt|sirf)\s+draft\s+(?:thev\w*|rakho)|"
    r"(?:majhi|meri)\s+(?:parvangi|ijazat)\b|"
    r"confirm\s+(?:kelyashivay|kiye\s+bina))\b"
    r"|[,;]\s*(?:dupari|dopahar\s+ko|pahate)\s+"
    r"(?:pathav|bhejo)\b"
    r"|[,;]\s*(?:diwali|deepavali|christmas|rakhi|"
    r"raksha\s+bandhan|onam|pongal|ugadi|gudi\s+padw\w*|"
    r"anniversary|eid)\b[^.]*\b(?:pathav|bhejo)\b"
    r"|[,;]\s*(?:raat|dupari|dopahar)\s+\d{1,2}"
    r"(?::\d{2})?\s*(?:baje|vajta|la|ko)\s+"
    r"(?:pathav|bhejo)\b"
    r"|[,;]\s*khane\s+ke\s+baad\s+(?:pathav|bhejo)\b"
    r"|\baadhi\s+dakhavun\s+ghe\b"
    r"|\b(?:ani|aur)\b[^.]*\b(?:torch|wifi|volume|"
    r"timer|flight|train|khana|food|ticket)\b"
    r"|\b(?:fakt|sirf)\s+masuda\b"
    r"|\b(?:majhi|meri)\s+(?:sahi|haan)\b"
    r"|\b(?:ani|aur)\b[^.]*\b(?:photo|music|gaana|"
    r"reminder|browser|youtube|note)\b"
    r"|[,;]\s*also\s+(?:play|open)\b"
    r"|\b(?:abhi\s+)?mat\s+(?:bhejo|bhej\w*|pathav\w*)\b"
    r"|(?:^|[,;]\s*|\s+but\s+)(?:wait|ruko|thamba|hold\s+on)\b"
    r"|\b(?:draft\s+only|just\s+draft|only\s+draft|"
    r"draft\s+rakho|draft\s+kar\s*(?:do|karo)?\s*$|"
    r"likh\s*(?:ke|kar)?\s+rakho)\b"
    r"|\band\s+also\s+(?:message|dm|text|send|email)\b"
    r"|(?:^|[,;.]\s*|\s+but\s+)(?:cancel\s+that|"
    r"cancel\s+kar\s+do|cancel\s+karo|never\s+mind|"
    r"actually\s+don'?t|forget\s+it|rehne\s+do)\s*\.?$"
    r"|\b(?:ask\s+me\s+first|show\s+me\s+first|"
    r"preview\s+dikhao|draft\s+dikhao|preview\s+only|"
    r"only\s+preview|fakt\s+dakhav\w*|sirf\s+dikhao)\b"
    r"|(?:^|[,;]\s*|\s+)(?:draft\s+it\s+first|"
    r"save\s+as\s+draft|draft\s+first|"
    r"draft\s+madhe\s+thev\w*|draft\s+me(?:in)?\s+rakho|"
    r"draft\s+karun\s+thev\w*|masudyat\s+thev\w*|"
    r"मसुद्यात\s+ठेव\w*)\s*\.?$"
    r"|\b(?:unless|when)\s+(?:he|she|they|it)\b",
    re.IGNORECASE)
# Deferral/scheduling words trailing an unquoted message or
# sitting in the recipient slot ("Aarav later", "hi tomorrow"):
# a scheduled send is not an immediate send.
_DEFER_TAIL = re.compile(
    r"\b(?:later|tomorrow|tonight|kal|udya|parso|"
    r"next\s+(?:week|month|year)|pudhchya\s+\w+|agle\s+\w+|"
    r"(?:in|after)\s+(?:\d+|one|two|three|four|five|six|"
    r"seven|few)\s+(?:days?|weeks?|months?)|"
    r"\w+\s+(?:divsani|divasani|din\s+baad|dino\s+baad)|"
    r"kal\s+(?:subah|shaam|raat)|"
    r"in\s+\d+\s+(?:minutes?|hours?|mins?)|"
    r"after\s+(?:lunch|dinner|class|meeting|breakfast)|"
    r"at\s+\d{1,2}(?::\d{2}\s*(?:am|pm|baje)?|"
    r"\s*(?:am|pm|baje))|"
    r"\d{1,2}\s*(?:am|pm|baje))\s*$", re.IGNORECASE)
_BROADCAST = frozenset({
    "everyone", "everybody", "all", "all contacts",
    "all chats", "sabko", "sab", "saglyanna", "broadcast",
    "sagle", "sarva", "sare", "each", "kadachit", "shayad",
    "my contacts", "mailing list", "all friends",
    "subscribers", "followers", "audience", "every",
    "me", "you", "us", "community", "channel",
    "contacts list", "broadcast list",
    "tyala", "tila", "tyanna", "hila", "hyala", "usko",
    "unko", "isko", "inko", "tyna", "donhinna", "saglya",
    "tyana", "tilach", "tyalach", "doghinna",
    "tya doghinna", "tya doghanna", "un dono",
    "in dono", "ye dono", "woh dono"})
# Attachment nouns are file identity, not message text.
_ATTACHMENT_MSG = re.compile(
    r"^(?:the|a|an|ye|yeh|woh|wo)?\s*"
    r"(?:photo|picture|image|file|document|doc|pdf|video|"
    r"audio|voice\s+note|attachment|screenshot)\b"
    r"|\.\w{2,5}\s*$", re.IGNORECASE)


# Recipient/message identity guards, compiled once: the
# inline re.search/re.match forms paid a stdlib cache
# lookup per parse on the zero-model fast lane.
_ALTERNATIVE_WHO = re.compile(
    r"\S+\s+(?:kinva|kivha|kiva|athava|"
    r"athva|athwa|nahitar|varna|ya|or)\s+\S+"
    r"|\S+\s+(?:nahi\s+(?:tar|to)|"
    r"ya\s+phir|varna\s+to)\s+\S+", re.IGNORECASE)
_POSSESSIVE_WHO = re.compile(
    r"(?:tichya|tyachya|uski|uske|unki|unke)\s+\w+",
    re.IGNORECASE)
_GROUP_WHO = re.compile(
    r"(?:all|both|every|each|sare|sagle|sarva|"
    r"sabhi|kadachit|shayad|group)\s+\w+", re.IGNORECASE)
_FROM_WHO = re.compile(r"\s+from\s+\w+$", re.IGNORECASE)
_TRAILING_DIGITS_WHO = re.compile(r"\s+\d+$")
_RELATIVE_WHO = re.compile(
    r"\b(?:cha|chi|che|ka|ki|ke|chya)\s+"
    r"(?:aai|amma|mummy|mom|mother|papa|"
    r"baba|father|vadil|vadeel|bhau|bhai|"
    r"brother|bahin|behen|sister|tai|dada|"
    r"aaji|ajji|aajoba|ajoba|kaka|kaki|"
    r"mama|mami|mitra|maitrin|dost|friend|"
    r"mavshi|mausi|chacha|chachi|atya|bua|"
    r"fufa|jija|bhabhi|vahini|aunt|uncle)$", re.IGNORECASE)
_AND_WHO = re.compile(r"\s+(?:and|aur|ani)\s+", re.IGNORECASE)
_GREET_LED = re.compile(
    r"(?:hi|hello|hey|namaste|thanks|bye|dhanyavaad)\b",
    re.IGNORECASE)
_HANDLE = re.compile(r"[A-Za-z0-9._]+")

def parse_dm_command(text: str) -> Optional[DmPlan]:
    """Exact-shape parse only. Anything fuzzier returns None and
    the general planner handles it -- the fast path never guesses."""
    if not isinstance(text, str) or len(text) > 10000:
        return None
    # Strip only: collapsing internal whitespace would alter
    # the exact message the user asked to send.
    cleaned = text.strip()
    for pattern in _PATTERNS:
        m = pattern.match(cleaned)
        if not m:
            continue
        app = m.group("app").lower()
        if app in ("insta", "ig"):
            app = "instagram"
        elif app == "wa":
            app = "whatsapp"
        raw_who = " ".join(m.group("who").split())
        # @handle is exact identity only on instagram; on
        # whatsapp/gmail stripping it invents a display name.
        if raw_who.startswith("@") and app != "instagram":
            return None
        # "@handle Name" names two identities; neither may
        # be guessed as the exact thread.
        if raw_who.startswith("@") and " " in raw_who:
            return None
        if _ALTERNATIVE_WHO.search(raw_who):
            return None
        if _POSSESSIVE_WHO.match(raw_who):
            return None
        who = raw_who.strip(" @'\"")
        msg = m.group("msg").strip()
        # Strip one matching quote pair only, never characters
        # that are part of the message itself.
        quoted = "q" in m.groupdict() and bool(m.group("q"))
        if len(msg) >= 2 and msg[0] == msg[-1] \
                and msg[0] in "'\"":
            quoted = True
            msg = msg[1:-1]
        if not who or not msg or len(who) > 60 or len(msg) > 4000 \
                or "@" in who or "/" in who or "\\" in who \
                or any(ord(c) < 32 or ord(c) == 127 for c in who):
            return None
        # Ambiguous identity: broadcast, a list of people, or a
        # deferral swallowed into the recipient slot.  A group
        # name is one exact thread; "X and Y" is two people.
        if who.lower() in _BROADCAST or "," in who \
                or who.lower().startswith(
                    ("everyone ", "everybody ", "whole ",
                     "entire ")) \
                or who.lower().endswith(
                    (" channel", " community",
                     " broadcast list", " group members",
                     " members")) \
                or _GROUP_WHO.match(who) \
                or _FROM_WHO.search(who) \
                or "(" in who or ")" in who \
                or _TRAILING_DIGITS_WHO.search(who) \
                or who.lower().endswith(("'s", "’s")) \
                or _RELATIVE_WHO.search(who) \
                or _AND_WHO.search(who) \
                or _DEFER_TAIL.search(who):
            return None
        # A trailing time word defers only a greeting
        # ("hi later"); content mentioning a time
        # ("call me later") is the exact message.
        _greet_led = bool(_GREET_LED.match(msg))
        if not quoted and (_TAIL_REFUSAL.search(msg)
                           or (_greet_led
                               and _DEFER_TAIL.search(msg))
                           or _ATTACHMENT_MSG.search(msg)):
            return None
        # Secret-shaped content never enters a speculative
        # draft or a confirm prompt in this lane (the send
        # lane refuses it too); fail closed if unsure.
        try:
            from friday.secrets_text import contains_secret
            if contains_secret(msg):
                return None
        except Exception:  # noqa: BLE001
            return None
        return build_dm_plan(app, who, msg)
    return None


def build_dm_plan(app: str, recipient: str, message: str) -> DmPlan:
    if not isinstance(app, str) or app not in APPS:
        raise ValueError("unknown messaging app")
    if not isinstance(recipient, str) or not recipient.strip() \
            or len(recipient) > 60 \
            or any(ord(c) < 32 or ord(c) == 127 for c in recipient) \
            or "@" in recipient or "/" in recipient \
            or "\\" in recipient:
        raise ValueError("recipient must be a non-empty name")
    if not isinstance(message, str) or not message.strip() \
            or len(message) > 4000:
        raise ValueError("message must be non-empty text")
    recipient = recipient.strip()
    cfg = APPS[app]
    pre = [
        RoutineStep("open", cfg["inbox"],
                    expect="Messages" if app == "instagram" else ""),
        # Type straight into search: a focus click produces no
        # observable change and would fail verification.
        RoutineStep("type", cfg["search_label"], text=recipient,
                    exact=True),
        # Exact-recipient click: operator find() is exact-first;
        # ambiguity surfaces as repair/ask, never a guessed person.
        # exact=True: 'jasleen.k' is not 'jasleen'. A substring
        # neighbour must fail the draft (ask), never open the wrong
        # person's thread.
        RoutineStep("click", recipient, exact=True),
        # preserve_draft: speculative draft must never overwrite
        # an existing unsent composer draft (Stream C residual).
        RoutineStep("type", cfg["composer_label"], text=message,
                    expect=message, exact=True,
                    preserve_draft=True),
    ]
    send = [
        # Fresh observation + confirm gate + submit guard in the
        # operator govern this step; it is never batched or replayed
        # without a new exact confirm.
        # Layout change (draft bubble -> sent bubble, composer
        # clears) is the evidence; expect=message would be
        # "already present" as the draft and prove nothing.
        RoutineStep("click", cfg["send_label"], exact=True),
        RoutineStep("read", ""),
    ]
    return DmPlan(app=app, recipient=recipient, message=message,
                  toggle=cfg["toggle"], pre_confirm_steps=pre,
                  send_steps=send)


def instagram_thread_url(username: str) -> str:
    """Deep link when the handle is known: skips inbox+search."""
    if not isinstance(username, str):
        return ""
    handle = username.strip().lstrip("@")
    if not _HANDLE.fullmatch(handle or ""):
        return ""
    if not handle or len(handle) > 60 \
            or handle.strip(".") == "" \
            or handle.startswith(".") or handle.endswith(".") \
            or ".." in handle \
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127
                   for c in handle):
        return ""
    return "https://www.instagram.com/direct/t/" + quote(
        handle, safe="") + "/"
