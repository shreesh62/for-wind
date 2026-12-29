"""Deterministic operator-lane send/draft parsing.

A send is consequential and bound to an exact recipient plus
exact (or explicitly generated) content. This parser owns that
binding for the operator planner: explicit message text is
carried verbatim in step parameters (never paraphrased by a
model, never instruction words typed as the body), draft-only
shapes carry no_send, and ambiguous/deferred/conditional/
reported/broadcast shapes refuse instead of inventing a
recipient or a body. Pure string logic, no I/O, no model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Tuple

from friday.re_gate import GatedRe as _GatedRe

# Long goals: skip searches a literal gate proves cannot
# match (crazy201; see friday/re_gate.py).
re = _GatedRe(re)  # type: ignore[assignment]


@dataclass
class SendIntent:
    kind: str  # "send" | "draft" | "refuse"
    channel: str = "message"  # "email" | "message"
    recipient: str = ""
    subject: str = ""
    body: str = ""
    body_kind: str = "none"  # exact | topic | source | none
    topic: str = ""
    source_file: str = ""
    attachments: Tuple[str, ...] = field(default_factory=tuple)
    app: str = ""
    draft_then_send: bool = False
    reason: str = ""


_NAME = r"[A-Za-z][\w.'-]*"
_RECIP = (
    r"(?:@[\w.]+|[\w.+-]+@[\w-]+\.[\w.]+|"
    # Numeric-leading named group ("2027 Batch group",
    # "12th Class group") is one exact thread identity.
    r"\d[\w.'-]*(?:\s+(?:[A-Za-z][\w.'-]*|\d+)){0,3}?"
    r"\s+(?:group chat|group|chat)|"
    # "ji" honorific is part of the named identity
    # ("Priya Sharma ji", "mummy ji"), never body text.
    + _NAME + r"(?:\s+(?-i:[A-Z])[\w.'-]*){0,4}"
    r"(?:\s+ji)?|"
    r"[\u0900-\u097F]+)")
_FILE = (r"[\w][\w ._-]*?(?:\s*\([\w-]+\))?"
         r"\.(?:txt|md|pdf|docx|xlsx|csv|pptx|log|json|png|jpg|"
         r"jpeg|gif|webp|zip|rar|7z|gz|bz2|xz|mp3|mp4|mov|wav)")
_APPS = ("whatsapp", "instagram", "gmail", "telegram")

_BROADCAST = {
    "everyone", "everybody", "all", "all contacts", "contacts",
    "team", "the team", "group", "the group", "anyone",
    "someone", "him", "her", "them", "he", "she", "they",
    "it", "that", "this", "a message", "an email", "message",
    "email", "the email", "the message", "accounts team",
    "saying", "about", "to", "the",
    # Broadcast in Hinglish / Marathi / Devanagari is still
    # broadcast, never a person named "sabko" or "सब".
    "sabko", "sab", "saglyanna", "saglyana", "sarvanna",
    "broadcast", "sabhi", "sabhi contacts", "all chats",
    "सब", "सबको", "सभी", "सगळे", "सगळ्यांना", "सर्वांना",
    "sagle", "sarva", "sare", "each", "kadachit", "shayad",
    "कदाचित", "शायद", "my contacts", "mailing list",
    "all friends", "my", "mailing", "my group", "my chat",
    "subscribers", "followers", "audience", "every",
    "pratyekala", "doghanna", "tighanna", "dono", "teeno",
    # Pronouns and bare broadcast surfaces name no exact
    # thread ("message me/community/channel" must not
    # search-click a same-named stranger); "myself" is the
    # explicit self-thread label and stays bindable.
    "me", "you", "us", "community", "channel",
    "contacts list", "broadcast list", "sab logon",
    "sab log", "सब लोगो", "सब लोगों",
    # Indic pronouns name no exact thread either
    # ("message tyala/usko hi pathav/bhejo").
    "tyala", "tila", "tyanna", "hila", "hyala", "hyanna",
    "tyna", "donhinna", "saglya",     "tyana", "tilach", "tyalach", "tichya", "tyachya",
    "doghinna", "tya doghinna", "tya doghanna",
    "un dono", "in dono", "ye dono", "woh dono",
    "uski", "uske", "unki", "unke",
    "usko", "unko", "isko", "inko", "use", "unhe", "ise",
    "त्याला", "तिला", "त्यांना", "उसको", "उनको",
}
_FOLDER_WORDS = ("folder", "documents", "downloads", "desktop",
                 "directory")


def _refuse(reason, channel="message"):
    return SendIntent(kind="refuse", channel=channel, reason=reason)


def _strip_quotes(text):
    return re.sub(r"'[^']*'|\"[^\"]*\"|‘[^’]*’|“[^”]*”",
                  " ", text)


def _unquote(body):
    body = body.strip()
    if len(body) >= 2 and (
            (body[0] == body[-1] and body[0] in "'\"")
            or (body[0], body[-1]) in (("‘", "’"), ("“", "”"))):
        return body[1:-1]
    return body


def _clean_recipient(raw):
    raw = (raw or "").strip(" ,;:")
    raw = re.sub(r"^(?:to|the)\s+", "", raw, flags=re.IGNORECASE) \
        if raw.lower() not in ("the group",) else raw
    raw = raw.strip(" ,;:")
    # A trailing initial keeps its period ("Priya S." is the
    # exact thread identity); a sentence period does not.
    if not re.search(r"\s[A-Z]\.$", raw):
        raw = raw.strip(".")
    return raw.strip(" ,;:")


def _secret_attachment(base):
    """Secret-store filename, benign compounds exempt.

    "password-reset-guide.pdf" / "token-economics.pdf" are
    documents about a topic; "passwords.txt" is the store
    itself and never ships.
    """
    if re.match(
            r"(?:passport[-_.]photo[-_.]guide|"
            r"(?:credentials?|tokens?|passwords?|secrets?|"
            r"api[-_.]?keys?|private[-_.]?keys?|otp|pin|"
            r"passport|aadha+r|pan|licen[cs]e|voter|ration|"
            r"bank|login)[-_.]"
            r"(?:guide|tips|help|policy|awareness|economics|"
            r"concepts|points|ideas|terms|santa|ring|of|in|"
            r"signature|notes|planning|cushion|appreciation|"
            r"handshake|hygiene|management|keeper|code|"
            r"design|recipe|plan|funding|school|page|"
            r"holiday|shop|"
            r"reset[-_.]guide|management[-_.]guide))\b", base):
        return False
    return bool(re.match(
        r"(?:(?:credentials?|tokens?|passwords?|otp|totp|"
        r"api[-_.]?(?:keys?|secret)|private[-_.]?keys?|pin|"
        r"secrets?[-_.]keys?|"
        r"auth[-_.]?tokens?|session[-_.]?(?:cookie|tokens?)|"
        r"(?:recovery|backup|2fa)[-_.]?codes?|"
        r"seed[-_.]?(?:phrase|words?)|wallet[-_.]?seed|"
        r"mnemonic|vault[-_.]?export|"
        r"recovery[-_.]?(?:key|phrase)|"
        r"ssh[-_.]?(?:key|private)|driving[-_.]?licen[cs]e|"
        r"voter[-_.]?(?:id|card)|ration(?:[-_.]card)?|"
        r"login[-_.]?(?:details?|password)|"
        r"bank[-_.]?(?:details?|passbook)|"
        r"upi[-_.]?pin|account[-_.]?(?:number|no|details?)|"
        r"aadha+r|pan(?:[-_.]card)?|passport)"
        r"(?:[._-].*)?|id_rsa(?:[._-].*)?|\.env(?:\..*)?|"
        r".*\.env|.*\.(?:key|pem))$", base))


def _validate(intent):
    """Recipient/body binding checks; returns intent or refuse."""
    who = intent.recipient.strip()
    low = who.lower()
    if not who and intent.kind != "draft":
        return _refuse("no recipient named", intent.channel)
    if who and (low in _BROADCAST or low.endswith(" everyone")
                or low.startswith(("everyone ", "everybody ",
                                   "whole ", "entire "))
                or low.endswith((" group members", " members"))
                or low.endswith((" channel", " community",
                                 " broadcast list"))
                or re.match(
                    r"(?:all|both|every|each|sare|sagle|sarva|"
                    r"sab|sabhi|saglya|kadachit|shayad|group|"
                    r"सगळ्या|सगळे|सर्व|सभी|सब|सारे|कदाचित|शायद)"
                    r"\s+\S+", low)
                or low.endswith(("'s", "’s"))):
        # "all/both Priyas" is a set, not a person; a bare
        # possessive ("Priya's" for Priya's mom) names a
        # relation, not the exact thread to open.
        return _refuse("broadcast/ambiguous recipient",
                       intent.channel)
    if any(w in low for w in _FOLDER_WORDS):
        return None  # file operation, not a send: other lanes
    if re.search(r"\b(?:and|or)\b|,", who) and \
            not low.endswith(" group"):
        return _refuse("multiple/ambiguous recipients",
                       intent.channel)
    if re.search(r"\S+\s+(?:kinva|kivha|kiva|athava|athva|"
                 r"athwa|nahitar|varna|ya)\s+\S+"
                 r"|\S+\s+(?:nahi\s+(?:tar|to)|ya\s+phir|"
                 r"varna\s+to)\s+\S+", low) \
            and not low.endswith(" group"):
        # "Priya kinva/ya Rahul" is a choice between two
        # people, never one exact thread.
        return _refuse("multiple/ambiguous recipients",
                       intent.channel)
    if re.match(r"(?:tichya|tyachya|uski|uske|unki|unke)\s+"
                r"\w+", low):
        # Pronoun-kinship ("tichya bahin", "uski behen")
        # names a relation of an unnamed person.
        return _refuse("recipient qualifier not bound",
                       intent.channel)
    if who.startswith("@") and intent.app not in (
            "instagram", "telegram"):
        # @handle is exact identity on instagram/telegram;
        # on whatsapp/gmail it invents a display name.
        return _refuse("@handle without instagram context",
                       intent.channel)
    if intent.channel == "email" and who.startswith("@"):
        return _refuse("@handle is not an email recipient",
                       intent.channel)
    for value in (intent.body, intent.subject, who):
        if "[redacted]" in value or "<redacted>" in value:
            return _refuse("secret-shaped content blocked",
                           intent.channel)
    if intent.body:
        try:
            from friday.secrets_text import contains_secret
            if contains_secret(intent.body) or \
                    contains_secret(intent.subject):
                return _refuse("secret-shaped content blocked",
                               intent.channel)
        except Exception:  # noqa: BLE001 - fail closed
            return _refuse("secret check unavailable",
                           intent.channel)
    if intent.channel == "email" and intent.app in (
            "whatsapp", "instagram", "telegram"):
        return _refuse("channel/app mismatch", intent.channel)
    if intent.body and re.search(
            r"\b(?:and|then|ani|aur|mag|phir)\s+(?:also\s+)?"
            r"(?:email|message|dm|send)\s+"
            r"\w+\s+saying\b|\band\s+\w+(?:\s+\w+)?\s+"
            r"saying\b", intent.body, re.IGNORECASE):
        return _refuse("compound multi-send", intent.channel)
    if intent.body and re.search(
            r"\b(?:and|then|ani|aur|mag|phir)\s+(?:also\s+)?"
            r"(?:delete|remove|pay|call|phone|remind|open|"
            r"block|report|"
            r"archive|pin|star|mute|forward|edit|unsend|"
            r"close|buy|book|order|download|upload|play|search|"
            r"turn\s+(?:on|off))\b"
            r"|\b(?:ani|aur|mag|phir)\b[^.]*\b"
            r"(?:delete|block|report|archive|mute|call|"
            r"phone|remind)\s+"
            r"(?:kar|karo)\b"
            r"|[,;]\s*also\s+(?:call|phone|remind|pay|"
            r"message|email|send|delete|block|book|open)\b"
            r"|\b(?:ani|aur|mag|phir)\b[^.]*\b"
            r"(?:email|message|dm)\s+(?:kar|karo)\b"
            r"|\b(?:ani|aur|mag|phir)\b[^.]*\b"
            r"(?:screenshot|calendar|alarm|cab|file)\b[^.]*\b"
            r"(?:kar|karo|ghe|taka|lagao|lav|book|open)\b"
            r"|\b(?:ani|aur|mag|phir)\b[^.]*\b"
            r"(?:photo|music|gaana|gana|reminder|browser|"
            r"youtube|note)\b[^.]*\b"
            r"(?:ghe|lo|lav|chalao|set|open|kholo|lih\w*|"
            r"kar|karo|taka|lagao|book)\b"
            r"|[,;]\s*also\s+(?:play|open|turn|set)\b"
            r"|\b(?:ani|aur|mag|phir)\b[^.]*\b"
            r"(?:torch|wifi|volume|timer|flight|train|"
            r"khana|food|ticket)\b[^.]*\b"
            r"(?:lav|jalao|band|kami|kam|lagao|book|order|"
            r"kar|karo)\b"
            r"|\b(?:ani|aur)\b[^.]*\b\d+\s*(?:rupees?|rs\.?)?\s*"
            r"(?:pathav|bhejo|bhej\s+do)\b",
            intent.body, re.IGNORECASE):
        # "saying hi and delete notes.txt" is either compound
        # work or body text; unquoted, it is not provably the
        # body, so neither half runs on a guess.  Quote it to
        # send it literally.
        return _refuse("compound send plus other work",
                       intent.channel)
    for _att in intent.attachments:
        _clean = _att.strip("'\"")
        _base = re.split(r"[/\\]", _clean)[-1].lower()
        if _secret_attachment(_base):
            # A secret-store filename is not an attachment
            # this lane ships, whatever the extension.
            return _refuse("secret-shaped attachment blocked",
                           intent.channel)
    if intent.body_kind == "exact" and not intent.body.strip() \
            and not intent.attachments:
        return _refuse("empty message body", intent.channel)
    if intent.body_kind == "none" and not intent.attachments:
        return _refuse("nothing to send: no body, topic or "
                       "attachment named", intent.channel)
    return intent


def parse_send_goal(text):
    """Parse a whole-goal send/draft shape.

    Returns SendIntent, or None when the goal is not a
    send/draft shape at all (research, reading mail, file
    operations, compounds owned by other lanes).
    """
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw:
        return None
    work = re.sub(r"^please\s+", "", raw, flags=re.IGNORECASE)
    low = work.lower()
    unquoted = _strip_quotes(work)
    unq_low = unquoted.lower()
    # Message management (edit/delete/unsend/react/pin/star/
    # mark-read/read-receipt) acts on an existing message this
    # lane cannot identify.  It must never fall through to a
    # generic lane that invents a send (or a file delete) out
    # of the whole sentence.  A saying-frame body is literal
    # content ("saying delete that file"), not management.
    _saying_frame = bool(re.match(
        r"(?:message|email|dm|text|mail)\s+\S+.*\bsaying\b",
        unq_low))
    if not _saying_frame and not re.search(
            r"(?:bhejo|pathav|पाठव|भेजो)\s*:", unq_low) and (
            re.match(r"(?:edit|delete|unsend|react|pin|unpin|"
                     r"star|archive|unarchive|clear|mark|"
                     r"report|mute|unmute|block|unblock|"
                     r"restrict|unrestrict|hide)"
                     r"\b[^.]*\b(?:message|msg|"
                     r"chat|email|mail)(?!\.\w)", unq_low)
            or re.search(r"\b(?:message|msg|sandesh|chat)\b"
                         r"[^.]*\b(?:delete|edit|react|unsend|"
                         r"report|pin|unpin|star|archive|"
                         r"unarchive|clear|unread|mute|unmute|"
                         r"block|unblock)\b", unq_low)
            or re.search(r"(?:संदेश|मेसेज|मैसेज|चॅट)[^.]*"
                         r"(?:डिलीट|एडिट|रिअॅक्ट|अनसेंड|"
                         r"रिपोर्ट|पिन|स्टार|आर्काइव्ह|म्यूट|"
                         r"ब्लॉक|अनब्लॉक)", unq_low)
            or re.search(r"\S+\s+(?:ला|को)\s+"
                         r"(?:ब्लॉक|अनब्लॉक|म्यूट)\s+"
                         r"(?:कर|करो)", unq_low)
            or re.search(r"\b(?:padha|dekha|pahila|vachla)"
                         r"\s+(?:kya|ka)\b|\bmessage\s+"
                         r"(?:gela\s+ka|gaya\s+kya)\b|"
                         r"(?:पढ़ा|पाहिला|वाचला)\s+(?:क्या|का)",
                         unq_low)
            or re.search(r"\b(?:pathavlela|pathavla)\b[^.]*"
                         r"\b(?:delete|ka)\b", unq_low)
            or re.search(r"पाठवलेला|पाठवला", unq_low)
            or re.match(r"(?:did|has|have)\b[^.]*\b(?:read|"
                        r"seen)\b[^.]*\bmessage\b", unq_low)
            or re.search(r"\bvachla\s+ka\b|वाचला\s+का|"
                         r"\bread\s+receipt\b", unq_low)
            or re.match(r"(?:change|edit|modify)\b[^.]*\b"
                        r"(?:message|msg|email|mail|chat)\b",
                        unq_low)
            or re.search(r"\b(?:pathavlela|bheja|bhejlela)\b"
                         r"[^.]*\b(?:badal|badlo|badla|"
                         r"mage\s+ghe|mage\s+ghya|"
                         r"wapas\s+(?:lo|le))\b|"
                         r"\b(?:message|msg|sandesh)\s+"
                         r"(?:badal|badlo)\b", unq_low)
            # Delete-for-everyone / report / block a named
            # person on an app, in any word order, acts on
            # an existing thread this lane cannot identify;
            # it must not invent a delete+send compound.
            or re.search(
                r"\b(?:sabke\s+liye|saglyansathi|"
                r"delete\s+for\s+everyone)\b[^.]*\b"
                r"(?:delete|message|msg|sandesh)\b", unq_low)
            or re.match(
                r"(?:report|block|unblock|mute|unmute|"
                r"archive|unarchive|pin|unpin|star|react)\b"
                r"[^.]*\b(?:on\s+(?:whatsapp|instagram|"
                r"telegram)|message|msg|chat)\b", unq_low)
            # @handle dots must not break the management
            # frame ("block @priya.sharma on instagram"
            # navigated instead of refusing).
            or re.match(
                r"(?:report|block|unblock|mute|unmute|"
                r"archive|unarchive|pin|unpin|star|react|"
                r"restrict|unrestrict)\b"
                r".*\bon\s+(?:whatsapp|instagram|telegram)\b",
                unq_low)
            or re.search(
                r"\b(?:hide|unhide)\b[^.]*\b(?:story|status)\b"
                r"|\b(?:story|status)\b[^.]*\b(?:hide|unhide)\b",
                unq_low)
            or re.search(
                r"\b\w+\s+(?:la|ko)\s+(?:block|unblock|"
                r"mute|unmute|report|archive|star|pin)\s+"
                r"(?:kar|karo)\b", unq_low)
            or re.search(
                r"\b(?:story|status)\b[^.]*\b"
                r"(?:mute|unmute)\s+(?:kar|karo)\b"
                r"|\b(?:mute|unmute)\b[^.]*\b"
                r"(?:story|status)\b"
                r"|\bcontact\b[^.]*\b(?:delete|share)\s+"
                r"(?:kar|karo)\b"
                r"|\b(?:delete|share)\b[^.]*\bcontact\b",
                unq_low)):
        return _refuse("existing-message action not bound")
    # Hypothetical / plan-statement frames are not orders
    # ("suppose you message Priya", "hi asa plan ahe").
    if re.match(r"(?:suppose|imagine|kalpana\s+kar|samja|"
                r"socho|man\s+lo)\b",
                unq_low) and re.search(
            r"\b(?:message|messaging|email|dm|send|bhejo|"
            r"pathav|pathvaycha|pathavla|bhejna)\b",
            unq_low):
        return _refuse("hypothetical send, not an order")
    if re.match(r"(?:समझो|समझा|मान\s+लो|कल्पना\s+करो)",
                unq_low) and re.search(
            r"संदेश|मेसेज|पाठव|भेजो", unq_low):
        return _refuse("hypothetical send, not an order")
    if re.search(r"\b(?:asa|aisa)\s+plan\s+(?:ahe|hai)\s*\.?$",
                 unq_low) and re.search(
            r"\b(?:message|email|dm|send|bhejo|pathav)\b",
            unq_low):
        return _refuse("plan statement, not an order")

    if re.match(r"(?:search|find)\b[^.]*\b(?:and|then)\s+"
                r"(?:message|dm|text|email)\s+"
                r"(?:her|him|them)\b", unq_low):
        return _refuse("pronoun recipient not bound")
    # Past-tense / did-I shapes report or ask about a send
    # that already happened; they are never a new order
    # ("did I message Priya" / "I messaged Priya saying hi"
    # planned a whole-sentence SEND_MESSAGE).
    if re.match(r"(?:did|have|has|was|were)\b[^.]*\b"
                r"(?:message|messaged|email|emailed|send|sent|"
                r"text|texted|dm|dmed)\b", unq_low) or re.match(
            r"i\s+(?:messaged|emailed|sent|texted|dmed)\b",
            unq_low) or (
            not _saying_frame and re.search(
                r"\b(?:message|sandesh)\s+"
                r"(?:pathavla|pathavla\s+ka|bheja|bheja\s+kya)"
                r"\b", unq_low)):
        return _refuse("past/question about sending, not an order")
    # Search/google/open-other-app then message is compound
    # work whose first half this lane cannot bind; the named
    # recipient must not become a bogus generic send.  Open
    # of a messaging app / chrome keeps its lane below.
    if re.match(r"(?:search|find|google)\b[^.]*\b(?:and|then)\s+"
                r"(?:message|dm|text|email|send)\b", unq_low) \
            or re.match(
                r"open\s+(?!whatsapp|instagram|gmail|telegram|"
                r"chrome|browser\b)\w+\s+(?:and|,)\s*"
                r"(?:message|dm|text|email|send)\b", unq_low):
        return _refuse("compound search/open plus send")
    # Status/story/poll is a broadcast surface, not a named
    # thread; voice-note/location/contact/sticker content
    # is not exact text this lane can bind.  Neither may
    # fall through to operate/generate/send invention.
    if not _saying_frame and (
            re.match(r"(?:post|create)\b[^.]*\b"
                     r"(?:status|story|poll|channel)\b", unq_low)
            or re.search(r"\b(?:status|story|poll)\b[^.]*\b"
                         r"(?:tak|taka|post|lagao|dalo)\b",
                         unq_low)
            or re.search(r"\b(?:voice\s+note|sticker|gif|"
                         r"location|contact)\b[^.]*\b"
                         r"(?:pathav|bhejo|send|share)\b",
                         unq_low)
            or re.match(r"(?:send|share)\b[^.]*\b"
                        r"(?:voice\s+note|sticker|gif|location|"
                        r"contact)\b", unq_low)):
        return _refuse("broadcast/media shape not bound")
    # Research / how-to / reading mail: topics, not sends.
    if re.match(r"(?:research|compare|explain|essay|"
                r"tell me|find out|what\s|how\s|why\s|"
                r"search|find|look|read|check|view|show|"
                r"open|archive|delete|mute|block|type)\b",
                low) and not re.match(
                r"(?:read|open)\s+\S+\.(?:txt|md|pdf|docx|"
                r"xlsx|csv)\b[^.]*\b(?:email|send|message)\b",
                low):
        # "read notes.txt and email..." is compose-from-source,
        # handled below; everything else here is not a send.
        if not re.search(r"\bpreview\b|पूर्वावलोकन", low) \
                and not re.search(
                    r"\b(?:email|send|message|bhejo|"
                    r"pathav)\b[^.]*\bto\b", low) and not \
                re.match(r"open\s+(?:whatsapp|instagram|gmail|"
                         r"telegram|chrome|browser)"
                         r"(?:\s+and\s+|,\s*)"
                         r"(?:email|message|dm|send)\b", low):
            return None
        if re.match(r"(?:research|compare|explain|essay|"
                    r"tell me|find out|what\s|how\s|why\s|"
                    r"search|find|look|check|view|show|"
                    r"archive|delete|mute|block|type)\b", low) \
                and not re.search(r"\bpreview\b", low):
            return None
    if "how to" in unq_low:
        return None
    if re.match(r"send\s+(?:money|payment|paise|rent|"
                r"\d)", low):
        return None  # payment lane, not a message
    if "research" in unq_low and not re.search(
            r"\bsaying\b|:", unq_low):
        return None  # email/message as a research topic
    # Quoted or reported send instructions are content, not
    # orders to this agent.
    if re.match(r"['\"‘“]", work) and re.search(
            r"\b(?:email|send|message|dm)\b", unq_low + low):
        return _refuse("quoted send instruction")
    if re.match(r"(?:\w+\s+)?(?:said|told|bola|boli|kaha|"
                r"kahi)\b", low) or re.match(
            r"(?:he|she|they|mom|papa|priya|rahul)\s+"
            r"(?:said|told|bola|kaha)\b", low):
        if re.search(r"\b(?:email|send|message|dm|bhejo)\b", low):
            return _refuse("reported send instruction")
    _cc_frame = re.split(r"\bsaying\b|:", unq_low,
                         maxsplit=1)[0]
    if re.search(r"\b(?:cc|bcc)\b", _cc_frame) or re.search(
            r"[,;]\s*(?:cc|bcc)\b|\band\s+(?:cc|bcc)\s+\w+",
            unq_low):
        if re.search(r"\b(?:email|send|message)\b", unq_low):
            return _refuse("cc/bcc not supported in this lane",
                           "email")
    _send_verb = r"(?:email|message|dm|text|ping|send|bhejo|pathav)"
    # A question about sending is not a send order, and a
    # reported request ("Priya asked me to email...") is
    # someone else's words: both stay inert here instead of
    # falling through to a generic lane that invents a send
    # step out of the whole sentence.
    if re.match(r"(?:should\s+i|shall\s+i|can\s+you|"
                r"could\s+you|will\s+you|would\s+you|did\s+you|"
                r"have\s+you|what\s+if|is\s+it\s+ok\s+to)\b",
                unq_low) and re.search(
                r"\b" + _send_verb + r"\b", unq_low):
        return _refuse("question about sending, not an order")
    if re.match(r"\S+(?:\s+\S+)?\s+(?:asked\s+me\s+to|"
                r"told\s+me\s+to|said\s+to|asked\s+to|"
                r"ne\s+(?:kaha|bola|kahi))\b", unq_low) \
            and re.search(r"\b" + _send_verb + r"\b", unq_low):
        return _refuse("reported send instruction")
    if re.match(r"\S+\s+(?:mhanala|mhanali|mhanale|"
                r"bolala|bolali)\b", unq_low) and re.search(
            r"\b" + _send_verb + r"\b", unq_low):
        return _refuse("reported send instruction")
    if re.match(r"(?:jevha|jab|agar|when|if)\b", unq_low) \
            and re.search(r"\b(?:tevha|tab|to)\b", unq_low) \
            and re.search(r"\b" + _send_verb + r"\b", unq_low):
        return _refuse("conditional send")
    if re.search(r"\bbroadcast\b", unq_low) and re.search(
            r"\b(?:message|send|saying|whatsapp)\b", unq_low):
        return _refuse("broadcast/ambiguous recipient")
    if re.search(r"\bsabhi\s+contacts?\b", unq_low) \
            and re.search(r"\b" + _send_verb + r"\b", unq_low):
        return _refuse("broadcast/ambiguous recipient")
    if re.match(r"(?:kal|udya|parso|tomorrow|next\s+week|"
                r"aaj\s+raat|sham\s+ko|sandhyakali)\b",
                unq_low) and re.search(
            r"\b" + _send_verb + r"\b", unq_low):
        return _refuse("deferred/scheduled send")
    if re.search(r"\b(?:bhejo|pathav)\s+(?:kal|udya|parso|"
                 r"tomorrow|sham|sandhyakali)\b[^:]*:",
                 unq_low):
        return _refuse("deferred/scheduled send")
    if re.search(r"\b(?:sabko|saglyanna|saglyana|"
                 r"sarvanna)\b|सबको|सगळ्यांना|सर्वांना", unq_low) \
            and re.search(r"\b" + _send_verb +
                          r"\b|संदेश|मेसेज", unq_low):
        return _refuse("broadcast/ambiguous recipient")
    if re.match(r"(?:signal|discord|slack|teams|snapchat)\s+"
                r"\S+\s+saying\b", unq_low):
        return _refuse("unknown messaging app")
    # Thinking/maybe is not an order; a qualifier ("Priya from
    # college") is a disambiguator this lane cannot bind to an
    # exact thread, so it must not become body text either.
    if re.match(r"(?:message|email|dm|text|mail)\s+"
                r"(?:whole|entire)\s+\w+\s+saying\b",
                unq_low) or re.search(
            r"\bgroup\s+members\s+saying\b", unq_low):
        return _refuse("broadcast/ambiguous recipient")
    if re.search(r"\bsaglya\s+\w+(?:anna|ana)\b", unq_low) \
            and re.search(r"\b" + _send_verb + r"\b", unq_low):
        return _refuse("broadcast/ambiguous recipient")
    # Quantifier/audience sets ("every student", "rest of
    # the class", "both of them", "har ek ko", "doghanna")
    # name no exact thread; the quantifier must not become
    # a person with the rest as body.
    if re.match(r"(?:message|email|dm|text|mail)\s+"
                r"(?:every|each|rest\s+of|both\s+of|"
                r"har\s+ek|pratyekala|doghanna|tighanna|"
                r"dono|teeno|subscribers|followers|"
                r"audience)\b", unq_low) or re.search(
            r"\b(?:har\s+ek|pratyekala|doghanna|"
            r"tighanna|dono|teeno)\b[^.]*\b"
            r"(?:bhejo|pathav)\b", unq_low):
        return _refuse("broadcast/ambiguous recipient")
    # Alternative recipient ("message Priya kinva/ya Rahul
    # la hi pathav") is a choice, not an exact thread; the
    # alternative words must not become body text.
    if re.match(r"(?:message|email|dm|text|mail)\s+\S+"
                r"(?:\s+\S+)?\s+(?:kinva|kivha|kiva|athava|"
                r"athva|athwa|nahitar|varna|ya|or|"
                r"nahi\s+(?:tar|to)|ya\s+phir|varna\s+to)"
                r"\s+\S+\s+(?:ko|la|saying|:)", unq_low) \
            or re.match(
            r"\S+(?:\s+\S+)?\s+(?:kinva|kivha|kiva|athava|"
            r"athva|athwa|nahitar|varna|"
            r"nahi\s+(?:tar|to)|ya\s+phir|varna\s+to)\s+"
            r"\S+\s+(?:ko|la)\b", unq_low):
        return _refuse("multiple/ambiguous recipients")
    if re.match(r"(?:(?:message|email|dm|text|mail)\s+)?"
                r"(?:tya|un|in|ye|woh)\s+"
                r"(?:doghinna|doghanna|dono|donon)\b",
                unq_low) and re.search(
            r"\b" + _send_verb + r"\b|\bsaying\b", unq_low):
        return _refuse("broadcast/ambiguous recipient")
    # Pronoun-kinship recipient ("message tichya bahinila
    # hi pathav", "uski behen ko hi bhejo") names a
    # relation of an unnamed person, never an exact thread.
    if re.match(r"(?:(?:message|email|dm|text|mail)\s+)?"
                r"(?:tichya|tyachya|uski|uske|unki|unke)\s+"
                r"\w+(?:la|ko)?\b", unq_low) and re.search(
            r"\b" + _send_verb + r"\b|\bsaying\b", unq_low):
        return _refuse("recipient qualifier not bound")
    # Possessive kinship ("Priya chi aai", "Priya ki
    # mummy", "Priya's mom", Devanagari equivalents) names
    # a relation, not an exact thread: refuse in every
    # language instead of sending to Priya with the
    # kinship words stolen into the body.
    _kin = (r"(?:aai|amma|mummy|mom|mother|papa|baba|"
            r"father|vadil|vadeel|bhau|bhai|brother|bahin|"
            r"behen|sister|tai|dada|aaji|ajji|aajoba|ajoba|"
            r"kaka|kaki|mama|mami|dad|navra|bayko|pati|"
            r"patni|mulga|mulgi|beta|beti|husband|wife|"
            r"son|daughter|mitra|maitrin|dost|friend|"
            r"mavshi|mausi|chacha|chachi|atya|bua|fufa|"
            r"phupha|jija|sali|sala|devar|nanad|bhabhi|"
            r"vahini|aunt|uncle|roommate|boss|neighbour|"
            r"neighbor|colleague)")
    if re.search(r"\b\w+\s+(?:cha|chi|che|ka|ki|ke|chya)\s+"
                 + _kin + r"\b", unq_low) or re.search(
            r"\b\w+'s\s+" + _kin + r"\b", unq_low) or \
            re.search(r"(?:चा|ची|चे|च्या|का|की|के)\s+"
                      r"(?:आई|माँ|मां|मम्मी|बाबा|पापा|वडील|भाऊ|"
                      r"भाई|बहिण|बहीण|बहन|ताई|दादा|आजी|आजोबा|"
                      r"काका|काकी|मामा|मामी|नवरा|नवऱ्या|"
                      r"बायको|पत्नी|मुलगा|मुलगी|बेटा|बेटी|"
                      r"दोस्त|मित्र|मैत्रीण|मावशी|चाचा|चाची|"
                      r"आत्या|बुआ|फूफा|जीजा)",
                      unq_low):
        # "... mitra group" is one named group thread,
        # not a relation to guess at (round8 exact).
        if re.search(r"\b" + _send_verb + r"\b|संदेश|मेसेज|"
                     r"पाठव|भेजो|\bsaying\b", unq_low) and not \
                re.search(_kin + r"\s+(?:group|chat)\b",
                          unq_low):
            return _refuse("recipient qualifier not bound")
    if re.match(r"(?:thinking\s+of|i\s+might|maybe|"
                r"i\s+am\s+thinking|i\s+think\s+i\s+should|"
                r"vichaa?r\s+(?:karto|karte|karatoy))\b",
                unq_low) and re.search(
            r"\b(?:message|messaging|email|dm|send)\b", unq_low):
        return _refuse("thinking about sending, not an order")
    # Maybe in HI/MR/Devanagari is the same non-order; it
    # must not leak into the recipient ("kadachit Priya").
    if re.match(r"(?:kadachit|shayad|कदाचित|शायद)\b",
                unq_low) and re.search(
            r"\b(?:message|messaging|email|dm|send|bhejo|"
            r"pathav)\b|संदेश|मेसेज|पाठव|भेजो", unq_low):
        return _refuse("thinking about sending, not an order")
    if re.match(r"\S+\s+(?:म्हणाला|म्हणाली|म्हणाले|बोलला|"
                r"बोलली)(?=\s|$)", unq_low) and re.search(
            r"संदेश|मेसेज|पाठव|भेजो|\bmessage\b", unq_low):
        return _refuse("reported send instruction")
    if re.match(r"(?:jar|yadi)\b", unq_low) and re.search(
            r"\b(?:tar|to)\b", unq_low) and re.search(
            r"\b" + _send_verb + r"\b", unq_low):
        return _refuse("conditional send")
    if re.match(r"(?:message|email|dm|text|mail)\s+"
                r"(?:every|each|all|both|sare|sagle|sarva|"
                r"sabhi)\s+(?:groups?|contacts?|chats?|"
                r"people|person)\b", unq_low):
        return _refuse("broadcast/ambiguous recipient")
    # Frame-internal Devanagari daypart schedules the send;
    # it is not part of the recipient name.
    if re.search(r"(?:को|ला)\s*(?:रात\s+को|रात्री|सकाळी|"
                 r"सुबह|शाम\s+को|संध्याकाळी)\s*"
                 r"(?:संदेश|मेसेज|मैसेज|ईमेल)", unq_low):
        return _refuse("deferred/scheduled send")
    if re.search(r"(?:सोच\s+रहा|विचार\s+करतोय)", unq_low) \
            and re.search(r"संदेश|मेसेज", unq_low):
        return _refuse("thinking about sending, not an order")
    if re.match(r"(?:message|email|dm|text)\s+\S+\s+from\s+"
                r"\w+\s+(?:on\s+\w+\s+)?saying\b", unq_low):
        return _refuse("recipient qualifier not bound")
    # Send-a-draft names content this lane cannot see: gated,
    # never an immediate send of the trailing words.
    if re.search(r"\b(?:ko|la)\s+(?:draft|masuda)\s+"
                 r"(?:bhejo|bhej|pathav)\b", unq_low) or \
            re.match(r"send\s+(?:a\s+)?draft\b", unq_low) or \
            re.search(r"(?:मसुदा|ड्राफ्ट)\s*(?:पाठव|भेजो)",
                      unq_low):
        return _refuse("draft content not identified")
    # Frame-internal clock ("Priya ko 9 baje message bhejo")
    # schedules the send; the clock is not body text.  A clock
    # inside a saying body ("saying meet 9 baje") is literal.
    _frame = re.split(r"\bsaying\b|:", unq_low, maxsplit=1)[0]
    if re.search(r"\b(?:ko|la)\s+\d{1,2}(?::\d{2})?\s*"
                 r"(?:baje|vajta)\b", _frame) or re.search(
            r"[०-९\d]+\s*वाजता", _frame):
        return _refuse("deferred/scheduled send")
    # Cancel / wait tails are instructions about this send,
    # never body text (quoted content was stripped above).
    if re.search(r"(?:[,;.]\s*|\s+but\s+)(?:cancel\s+that|"
                 r"cancel\s+kar\s+do|cancel\s+karo|never\s+mind|"
                 r"actually\s+don'?t|forget\s+it|rehne\s+do)\s*\.?$",
                 unq_low):
        return _refuse("cancelled send")
    if re.search(r"(?:[,;]\s*|\s+but\s+)(?:wait|hold\s+on|"
                 r"ruko|ruk\s+jao|thamba|thamb)\s*\.?$", unq_low):
        return _refuse("deferred send")
    if re.search(r"\b(?:unless|when)\s+(?:he|she|they|it)\b",
                 unq_low) and re.search(
                 r"\b" + _send_verb + r"\b", unq_low):
        return _refuse("conditional send")

    # Conditional sends never fire now.
    if re.match(r"(?:if|when|jab|agar)\b", low) and re.search(
            r"\b(?:email|send|message|dm|bhejo|pathav)\b", low):
        return _refuse("conditional send")
    if re.search(r"\bif\s+\w+\s+(?:agrees|replies|approves|"
                 r"confirms|says\s+yes|responds)\b", unq_low):
        return _refuse("conditional send")

    # Draft / don't-send / defer markers (outside quoted body).
    draft_marker = bool(re.search(
        r"\b(?:draft\s+only|just\s+draft|only\s+draft|"
        r"sirf\s+draft|draft\s+rakho)\b", unq_low)) or bool(
        re.match(r"(?:draft|compose)\b", low)) or bool(
        re.match(r"(?:write|prepare)\s+(?:a\s+)?draft\b",
                 low)) or bool(
        re.match(r"(?:write|likho|liha|prepare)\b[^.]*\b(?:email|"
                 r"message|mail)\b", low)) or bool(
        re.match(r"(?:likho|liha)\s+\S+\s+(?:ko|la|sathi)\b",
                 low)) or bool(re.search(
        r"\bsathi\s+(?:message|email|mail)\s+(?:liha|likho)\b",
        low)) or bool(re.search(
        r"\b(?:sathi|ke\s+liye)\s+(?:email\s+|message\s+)?"
        r"draft\s+(?:liha|likho)\b|मसुदा|ड्राफ्ट", low)) or bool(
        # Draft as a noun with an Indic make-verb is still
        # draft-only: "email cha draft notes.txt madhun
        # bana, send karu nako" planned SEND_EMAIL.
        re.search(
            r"\b(?:email|message|mail)\s+(?:cha|chi|ka|ki|"
            r"cha\s+draft|ka\s+draft)\b[^.]*\bdraft\b"
            r"|\bdraft\b[^.]*\b(?:bana|banav|banao|banva|"
            r"liha|likho|kar|karo|tayar|save|dakhav|"
            r"dikhao)\b", low))
    # Preview-first is draft-only: produce the exact content
    # for the user to see, send nothing.  One tail pattern
    # owns both detection and stripping, so a tail that
    # gates the send can never survive into the body.
    _preview_tail = (
        r"preview\s+first|show\s+preview\s+first|"
        r"pehle\s+preview\s+dikhao|aadhi\s+preview\s+dakhav|"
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
        r"milne\s+par\s+bhejo|lekar\s+bhejo)|"
        r"thevun\s+de|rakho\s+abhi|abhi\s+rakho|"
        r"save\s+(?:karun\s+thev\w*|karke\s+rakho)|"
        # Show-then-send / edit-then-show / approval-gated
        # spellings: presentation first, re-gated on edit.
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
        r"(?:bhejna\s+mat|mat\s+bhejo|bhejo\s+mat)|"
        # Show-me-first / without-showing / approval-first
        # spellings with the pronoun in either position.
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
        # Show/read/check-first and permission-gated tails,
        # draft-only and show-only spellings (round12).
        r"aadhi\s+baghayla\s+de|"
        r"pehle\s+padh\s+ke\s+sunao|"
        r"(?:aadhi\s+)?vachun\s+dakhav(?:\s+mag\s+pathav)?|"
        r"check\s+karun\s+dakhav|"
        r"confirm\s+kelyashivay\s+(?:pathvu|pathav)\s+nako|"
        r"confirm\s+kiye\s+bina\s+(?:mat\s+bhejo|bhejna\s+mat)|"
        r"(?:fakt|sirf)\s+(?:draft|masuda)\s+(?:thev\w*|rakho)|"
        r"pathavaycha\s+nahi\s+fakt\s+dakhav\w*|"
        r"bhejna\s+nahi\s+sirf\s+dikhao|"
        r"(?:majhi|meri)\s+(?:parvangi|ijazat|permission|"
        r"sahi|haan)\s+"
        r"(?:ghe|lo)(?:\s+(?:mag|phir)\s+(?:pathav|bhejo))?|"
        # Show-then-send / sign-off / settle-first tails
        # (round13): presentation or approval first.
        r"pehle\s+dikha\s+do|"
        r"(?:dakhav|dikhao)\s+(?:mag|phir)\s+(?:pathav|bhejo)|"
        r"nakki\s+kelyavar\s+pathav|"
        r"pakka\s+karne\s+par\s+bhejo|"
        r"pathavnya\s+aadhi\s+dakhav\w*|"
        r"bhejne\s+se\s+pehle\s+dikha\w*|"
        # Round14 show/approval/masuda spellings.
        r"aadhi\s+dakhavun\s+ghe|"
        r"pehle\s+dikha\s+kar\s+bhejo|"
        r"dakhavlya\s+shivay\s+(?:pathvu|pathav)\s+nako|"
        r"(?:majhi|meri)\s+(?:parvangi|ijazat|manzoori|"
        r"permission|sahi|haan)\s+"
        r"(?:gheun\s+pathav|lekar\s+bhejo|"
        r"(?:ghe|lo)(?:\s+(?:mag|phir)\s+"
        r"(?:pathav|bhejo))?)|"
        r"ho\s+mhatlyavar\s+pathav|"
        r"haan\s+kehne\s+par\s+bhejo|"
        r"(?:fakt|sirf)\s+(?:draft|masuda)\s+"
        r"(?:banav|banao|banva|thev\w*|rakho)|"
        r"masuda\s+(?:tayar|ready)\s+(?:thev\w*|rakho)|"
        r"pathavnya\s+purvi\s+dakhav\w*|"
        r"bhejne\s+se\s+pehle\s+mujhe\s+dikha\w*|"
        r"vachayla\s+de\s+aadhi|padhne\s+do\s+pehle|"
        r"thamb\s+dakhav\s+mag\s+pathav|"
        r"ruko\s+dikhao\s+phir\s+bhejo|"
        r"(?:ajun|atta|aata)\s+pathvaycha\s+nahi|"
        r"abhi\s+bhejna\s+nahi")
    preview_marker = bool(re.search(
        r"\b(?:ask\s+me\s+first|show\s+me\s+(?:first|the\s+draft)|"
        r"preview\s+dikhao|pehle\s+dikhao|dikhao\s+pehle|"
        r"draft\s+(?:dikhao|dakhav)|pooch\s+ke\s+bhejo|"
        r"preview\s+only|"
        r"only\s+preview|(?:fakt\s+dakhav\w*|sirf\s+dikhao)"
        r"(?:\s+(?:pathvu\s+nako|bhejo\s+mat))?|"
        r"lihun\s+thev\w*|likh\s+(?:kar|ke)\s+rakho|"
        r"लिहून\s+ठेव\w*|लिख\s+कर\s+रखो)\b", unq_low)) or bool(
        # Preview frames and preview/hold/confirm tails are
        # the same presentation-first shape: exact content
        # produced, nothing sent until the user says so.
        re.match(r"(?:preview|show\s+me\s+a\s+preview)\b",
                 unq_low)
        or re.search(r"\bpreview\s+(?:dakhav|dikhao)\b|"
                     r"पूर्वावलोकन", unq_low)
        or re.search(
            r"[,;]\s*(?:" + _preview_tail + r")\s*\.?$",
            unq_low))
    # Draft tails after the body ("hi, draft it first" / "hi,
    # save as draft") are instructions about this send, never
    # body text to deliver immediately.
    draft_marker = draft_marker or bool(re.search(
        r"(?:[,;]\s*|\s+)(?:draft\s+it\s+first|save\s+as\s+draft|"
        r"draft\s+first|draft\s+madhe\s+thev\w*|"
        r"draft\s+me(?:in)?\s+rakho|draft\s+karun\s+thev\w*|"
        r"masudyat\s+thev\w*|मसुद्यात\s+ठेव\w*|"
        r"ड्राफ्ट\s+मध्ये\s+ठेव\w*)\s*\.?$", unq_low)) or bool(
        re.match(r"save\s+(?:a\s+)?draft\b", unq_low)) or bool(
        # Roman masuda draft frame ("Priya sathi masuda
        # tayar kar: hi"); the colon frame keeps a literal
        # body mention of masuda out of this marker.
        re.search(r"\bmasuda\b[^:]*:", unq_low))
    draft_marker = draft_marker or preview_marker
    _marker_low = re.sub(
        r"\bsaying\s+(?:don'?t|do\s+not|never)\s+"
        r"(?:send|email|message)\b[^,;]*", "saying body",
        unq_low)
    _marker_low = re.sub(
        r"\bsaying\s+(?:mat\s+bhejo|pathvu\s+nako|"
        r"bhejo\s+mat|nako\s+pathvu)\b[^,;]*",
        "saying body", _marker_low)
    no_send_marker = bool(re.search(
        r"\b(?:do\s+not|don't|dont|never)\s+(?:send|email|"
        r"message)\b|\b(?:bhejo|bhej|pathvu|pathav)\s+"
        r"(?:mat|nako)\b|\bmat\s+(?:bhejo|bhej)\b|"
        r"\b(?:bhejna\s+mat|mat\s+bhejna)\b|"
        r"\blekin\s+bhejo\s+mat\b|\bpar\s+bhejo\s+mat\b|"
        r"\bpan\s+pathvu\s+nako\b|"
        r"\b(?:nako\s+pathvu|nahi\s+bhejna|nahin\s+bhejna|"
        r"send\s+nahi\s+karna|bhejna\s+nahi|"
        r"(?:abhi\s+)?nahi\s+(?:bhejo|bhej|pathav)|"
        r"(?:atta|aata|ajun)\s+(?:pathvu\s+nako|nako\s+pathvu))"
        r"\b|"
        # "send karu nako" / "bheju nako" is the same
        # no-send tail in Marathi word order.
        r"\b(?:send|bheju|pathvu)\s+(?:karu\s+|karaycha\s+)?"
        r"nako\b|\bnako\s+(?:send|bheju)\b|"
        r"मत\s+भेजो|भेजो\s+मत|पाठवू\s+(?:नको|नका)|(?:नको|नका)\s+पाठवू",
        _marker_low))
    # Preview-first ("pehle draft dikhao phir bhejo") waits for
    # the user to see it; it is not draft-then-send-now.
    draft_then_send = bool(re.search(
        r"\b(?:then|and|phir|aur)\s+(?:send|bhej\w*|pathav)\s+"
        r"(?:it|that|do)?\s*$", unq_low)) and draft_marker \
        and not preview_marker
    defer_marker = bool(re.match(
        r"(?:schedule|remind)\b", low)) or bool(re.search(
        r"\b(?:baad\s+me(?:in)?|later\s+(?:bhej|send|email)|"
        r"(?:kal|udya|parva|parso)\s+(?:bhej\w*|pathav\w*)|"
        r"tomorrow\s+send|pathvaycha|pathvayche|"
        r"bhejna\s+hai)", unq_low))

    # Strip instruction tails that are not body content.
    # Preview/approval tails first: their own no-send words
    # ("approval shivay pathvu nako") must not be eaten by
    # the bare no-send strip, leaving the gate in the body.
    core = work
    # Conjunction + no-send tail first: the bare strip
    # below would eat only "bhejo mat" and strand "par"
    # after the draft verb ("hi likho par bhejo mat").
    core = re.sub(
        r"\s+(?:lekin|par|pan)\s+"
        r"(?:bhejo\s+mat|mat\s+bhejo|pathvu\s+nako|"
        r"nako\s+pathvu)\s*\.?$", "", core,
        flags=re.IGNORECASE)
    core = re.sub(
        r"[,;]\s*(?:" + _preview_tail + r")\s*\.?$",
        "", core, flags=re.IGNORECASE)
    core = re.sub(
        r"[,;]?\s*(?:atta|aata|ajun|abhi)?\s*"
        r"(?:pathvu\s+nako|nako\s+pathvu|mat\s+bhejo|"
        r"bhejo\s+mat|nahi\s+bhejo)\s*\.?$", "", core,
        flags=re.IGNORECASE)
    core = re.sub(
        r"[,;]?\s*(?:but\s+|lekin\s+|par\s+|pan\s+)?"
        r"(?:do\s+not|don't|dont|never)\s+"
        r"(?:send|email|message)(?:\s+it)?(?:\s+yet)?\s*\.?$",
        "", core, flags=re.IGNORECASE)
    core = re.sub(
        r"[,;]?\s*(?:draft\s+only|just\s+draft(?:\s+it)?|"
        r"only\s+draft|draft\s+rakho)\s*\.?$", "", core,
        flags=re.IGNORECASE)
    # "show me the draft" is a presentation tail, not body
    # content or a recipient ("write a follow-up email based
    # on call.txt, show me the draft, do not send" refused).
    core = re.sub(
        r"[,;]?\s*show\s+me\s+(?:the\s+draft|it|first)\s*\.?$",
        "", core, flags=re.IGNORECASE)
    core = re.sub(
        r"[,;]?\s*(?:draft\s+it\s+first|save\s+as\s+draft|"
        r"draft\s+dikhao|draft\s+first|"
        r"(?:preview\s+only|only\s+preview)(?:\s+please)?|"
        r"(?:fakt\s+dakhav\w*|sirf\s+dikhao)"
        r"(?:\s+(?:pathvu\s+nako|bhejo\s+mat))?|"
        r"draft\s+madhe\s+thev\w*|draft\s+me(?:in)?\s+rakho|"
        r"draft\s+karun\s+thev\w*|masudyat\s+thev\w*|"
        r"मसुद्यात\s+ठेव\w*|ड्राफ्ट\s+मध्ये\s+ठेव\w*|"
        r"pehle\s+draft\s+dikhao\s+phir\s+bhejo)\s*\.?$",
        "", core, flags=re.IGNORECASE)
    core = re.sub(
        r"\s+(?:lekin|par)\s+bhejo\s+mat\s*\.?$", "", core,
        flags=re.IGNORECASE)
    core = re.sub(
        r"\s+pan\s+pathvu\s+nako\s*\.?$", "", core,
        flags=re.IGNORECASE)
    core = re.sub(
        r"[,;]\s*(?:" + _preview_tail + r")\s*\.?$",
        "", core,
        flags=re.IGNORECASE)
    core = re.sub(
        r"[,;]?\s*(?:ask\s+me\s+first|preview\s+dikhao\s+pehle|"
        r"pehle\s+dikhao|dikhao\s+pehle|nako\s+pathvu|"
        r"send\s+nahi\s+karna|(?:lekin\s+|par\s+|pan\s+)?"
        r"(?:abhi\s+mat\s+bhejo|aata\s+pathvu\s+nako|"
        r"bhejo\s+mat|pathvu\s+nako))\s*\.?$", "", core,
        flags=re.IGNORECASE)
    core = re.sub(
        r"\s+(?:लेकिन|पर)\s+भेजो\s+मत\s*\.?$", "", core)
    core = re.sub(
        r"[,;]?\s*(?:abhi\s+mat\s+bhejo|aata\s+pathvu\s+"
        r"nako|अभी\s+मत\s+भेजो|आत्ता\s+पाठवू\s+(?:नको|नका))"
        r"\s*\.?$", "", core, flags=re.IGNORECASE)
    core = re.sub(
        r"[,;]?\s*(?:send|bheju|pathvu)\s+"
        r"(?:karu\s+|karaycha\s+)?nako\s*\.?$"
        r"|[,;]?\s*(?:bhejo\s+mat|mat\s+bhejo|पाठवू\s+(?:नको|नका)|"
        r"भेजो\s+मत)\s*\.?$", "", core, flags=re.IGNORECASE)
    # App-clause qualifiers bind to the app, never the body
    # ("on whatsapp business saying hi" sent the clause as
    # body text).  Only the frame before "saying" is
    # normalised; body words stay literal.
    _frame_m = re.search(r"\bsaying\b", core, re.IGNORECASE)
    _head = core[:_frame_m.start()] if _frame_m else core
    _tail = core[_frame_m.start():] if _frame_m else ""
    _head = re.sub(r"\bwhatsapp\s+(?:business|web)\b",
                   "whatsapp", _head, flags=re.IGNORECASE)
    _head = re.sub(r"\binstagram\s+dm\b", "instagram",
                   _head, flags=re.IGNORECASE)
    # Common app abbreviations bind to the app they name
    # ("on insta", "insta var", "on wa"), never body text.
    _head = re.sub(r"\binsta\b", "instagram", _head,
                   flags=re.IGNORECASE)
    _head = re.sub(r"\bon\s+wa\b", "on whatsapp", _head,
                   flags=re.IGNORECASE)
    # ig/tg/wa abbreviations bind to the app they name in
    # app position only ("on ig", "tg var", "wa par",
    # app-first), never as recipient/body words.
    _head = re.sub(r"\b(on|in|via|through)\s+ig\b",
                   r"\1 instagram", _head, flags=re.IGNORECASE)
    _head = re.sub(r"\b(on|in|via|through)\s+tg\b",
                   r"\1 telegram", _head, flags=re.IGNORECASE)
    _head = re.sub(r"\big\s+(var|par|pe)\b",
                   r"instagram \1", _head, flags=re.IGNORECASE)
    _head = re.sub(r"\btg\s+(var|par|pe)\b",
                   r"telegram \1", _head, flags=re.IGNORECASE)
    _head = re.sub(r"\bwa\s+(var|par|pe)\b",
                   r"whatsapp \1", _head, flags=re.IGNORECASE)
    _head = re.sub(r"^ig\s+", "instagram ", _head,
                   flags=re.IGNORECASE)
    _head = re.sub(r"^tg\s+", "telegram ", _head,
                   flags=re.IGNORECASE)
    core = _head + _tail
    # "open whatsapp and message Priya..." -- the app is part
    # of the send binding, not a separate blind navigation.
    _open_app = re.match(
        r"^open\s+(whatsapp|instagram|gmail|telegram|"
        r"chrome|browser)"
        r"(?:\s+and\s+|,\s*)",
        core, re.IGNORECASE)
    forced_app = ""
    if _open_app:
        # "open chrome and message Priya on whatsapp" --
        # chrome is preparatory, whatsapp is the app binding.
        if _open_app.group(1).lower() in _APPS:
            forced_app = _open_app.group(1).lower()
        core = core[_open_app.end():]
    if draft_then_send:
        core = re.sub(
            r"\s+(?:then|and|phir|aur)\s+(?:send|bhej\w*|"
            r"pathav)(?:\s+(?:it|that|do))?\s*\.?$", "", core,
            flags=re.IGNORECASE)
    core = core.strip(" ,;")
    clow = core.lower()

    intent = _extract(core, clow)
    if intent is None:
        # A send verb with no extractable binding is a refusal
        # only when the goal is plainly a send attempt.
        # A filename starting with a verb noun
        # ("schedule.txt madhle vel...") is a source file,
        # not a send attempt.
        if re.match(r"(?:email|message|dm|send|reply|forward|"
                    r"schedule)\b(?!\.\w)", clow) and not any(
                w in clow for w in _FOLDER_WORDS):
            return _refuse("could not bind recipient/body")
        if re.search(r"\b(?:draft|write|compose|prepare)\s+"
                     r"(?:an?\s+)?(?:email|message|mail)\b",
                     clow):
            return _refuse("could not bind recipient/body")
        if re.search(r"\bpreview\b|पूर्वावलोकन", clow) and \
                re.search(r"\b(?:message|email|mail)\b|संदेश|मेसेज",
                          clow):
            return _refuse("could not bind recipient/body")
        if re.search(r"\bforward\b", clow) and re.search(
                r"\b(?:message|email|mail|msg)\b", clow):
            # A forward whose source content is not identified
            # in a bindable shape is honestly absent, never a
            # generic send of the whole sentence.
            return _refuse(
                "forward source content not identified")
        if re.search(r"\b(?:bhejo|pathav|pathvaycha|forward|"
                     r"broadcast)\b|फॉरवर्ड|संदेश\s+पाठव|"
                     r"संदेश\s+भेजो", clow) and not any(
                w in clow for w in _FOLDER_WORDS):
            return _refuse("could not bind recipient/body")
        if no_send_marker or defer_marker:
            if re.search(r"\b(?:email|message|dm|bhejo|"
                         r"pathav|bhej)\b|संदेश|मेसेज|ईमेल|भेजो",
                         clow):
                return _refuse("negated/deferred send")
        return None
    if isinstance(intent, SendIntent) and intent.kind == "refuse":
        return intent
    if forced_app and not intent.app:
        intent.app = forced_app

    # Trailing deferral outside a quoted body: a greeting
    # plus a when ("hi later", "hi ratri", "hi jevlyavar",
    # "hi, ratri pathav") schedules the send; content that
    # merely mentions a time ("call me later", "see you
    # tomorrow", "ratri bhetu") is the exact body, and a
    # quoted body ("'hi later'") is literal too.
    if intent.body_kind == "exact" and intent.body and \
            not re.search(r"['\"‘“][^'\"’”]*['\"’”]\s*$", core):
        _greet = (r"(?:hi|hello|hey|namaste|hii+|thanks|"
                  r"thank\s+you|bye|dhanyavaad|"
                  r"good\s+(?:morning|evening|afternoon|night)|"
                  r"shubh\s+(?:sakal|ratri|sandhyakal|"
                  r"dipawali|diwali|deepawali|deepavali|"
                  r"navratri|holi)|"
                  r"happy\s+(?:holi|navratri|diwali|deepawali|"
                  r"eid|rakhi|raksha\s+bandhan|onam|pongal|"
                  r"ugadi|gudi\s+padwa|anniversary)|"
                  r"merry\s+christmas|"
                  r"ganpati\s+bappa\s+morya|"
                  r"suprabhat|namaskar|happy\s+(?:birthday|"
                  r"anniversary|new\s+year)|"
                  r"birthday\s+wishes|eid\s+mubarak|"
                  r"vaddivasachya\s+shubhechha|shubhechha|"
                  r"abhinandan|congratulations|congrats|"
                  r"all\s+the\s+best|best\s+wishes|"
                  r"हाय|नमस्ते|धन्यवाद)")
        _when = (
            r"(?:later|tomorrow(?:\s+morning)?|tonight|kal|"
            r"udya|parso|parva|baad\s+me(?:in)?|"
            r"(?:kal|udya)\s+(?:subah|sakali|shaam|"
            r"sandhyakali|raat|ratri)|next\s+week|"
            r"aaj\s+(?:shaam|sham)\s+ko|aaj\s+subah|"
            r"month\s+end(?:\s+(?:la|ko))?|"
            r"\w+(?:\s+madhe)?\s+(?:aalyavar|alyavar|"
            r"pohchlyavar|pochlyavar|baslyavar|gelyavar)|"
            r"on\s+(?:monday|tuesday|wednesday|thursday|"
            r"friday|saturday|sunday)|sham\s+ko|shaam\s+ko|"
            r"sandhyakali|aaj\s+sandhyakali|aaj\s+raat\s+ko|"
            r"ratri|sakali|subah|raat\s+ko|"
            r"pudhchya\s+\w+|agle\s+\w+|next\s+(?:month|year)|"
            r"(?:in|after)\s+(?:\d+|one|two|three|four|five|"
            r"six|seven|few)\s+(?:days?|weeks?|months?)|"
            r"\w+\s+(?:divsani|divasani|din\s+baad|"
            r"dino\s+baad)|"
            r"jevlyavar|jevan\s+zal[ay]avar|"
            r"khana\s+khane\s+ke\s+baad|khane\s+ke\s+baad|"
            r"ghari\s+gelyavar|"
            r"ghar\s+pahuchne\s+par|if\s+possible|"
            r"kal\s+subah|udya\s+sakali|"
            r"at\s+\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?|"
            r"\d{1,2}(?::\d{2})?\s*(?:baje|vajta|la|"
            r"vajlyavar|bajne\s+par)|"
            r"after\s+\d+\s+(?:minutes?|mins?|hours?)|"
            r"in\s+\d+\s+(?:minutes?|hours?|mins?)|"
            r"after\s+(?:lunch|dinner|class|meeting|"
            r"breakfast|college|school|office|work)|"
            r"when\s+free|in\s+an?\s+(?:hour|minute)|"
            r"(?:this\s+)?weekend(?:\s+(?:la|ko))?|"
            r"\w+\s+(?:minitani|minutani|taasane|tasane)|"
            r"\w+\s+(?:minute|ghante|taas)\s+baad|"
            r"\w+\s+zal[ay]avar|\w+nantar|"
            r"\w+\s+nantar|"
            r"(?:next\s+)?(?:monday|tuesday|wednesday|"
            r"thursday|friday|saturday|sunday)(?:\s+ko)?|"
            r"(?:somvar|mangalvar|budhvar|guruvar|shukravar|"
            r"shanivar|ravivar)i?(?:\s+(?:sakali|subah|"
            r"morning|evening|ko|la))?|"
            r"pahate|"
            r"(?:monday|tuesday|wednesday|thursday|friday|"
            r"saturday|sunday)\s+(?:morning|evening|night)|"
            r"(?:ratri|raat|subah|sakali|shaam|sham|dupari|"
            r"dopahar|sandhyakali)\s+"
            r"\d{1,2}(?::\d{2})?\s*"
            r"(?:baje|vajta|la|ko)|"
            # Event/date deferral ("birthday la pathav",
            # "1 tarikh la pathav") schedules the send;
            # "happy birthday tomorrow" stays literal body
            # because no send verb follows the when.
            r"(?:birthday|vaddivas\w*|janmadin|divali|"
            r"diwali|dipawali|deepavali|eid|holi|christmas|"
            r"navratri|onam|pongal|ugadi|gudi\s+padw\w*|"
            r"anniversary|"
            r"ganesh\s+chaturthi|ganpati|rakhi|"
            r"raksha\s+bandhan|"
            r"new\s+year)\s+(?:la|ko|par|chya\s+divshi|"
            r"chya\s+divasala|ke\s+din)|"
            r"gudi\s+padwyala|onamla|pongalla|ugadila|"
            r"dupari|dopahar(?:\s+ko)?|dupar(?:la)?|"
            r"vaddivasala|vaddivasachya\s+divshi|janmadinala|"
            r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|"
            r"aug|sep|oct|nov|dec|january|february|march|"
            r"april|june|july|august|september|october|"
            r"november|december)\s+(?:la|ko)|"
            r"\d{1,2}\s+tarikh\s+(?:la|ko))")
        if re.match(_greet + r"[,\s]+" + _when +
                    r"(?:[,;]?\s*(?:pathav|bhejo|bhej\s+do|"
                    r"send(?:\s+it)?))?\s*\.?$",
                    intent.body, re.IGNORECASE) or re.match(
                _greet + r"[,;]\s*(?:send|bhej\w*|pathav\w*)"
                r"\s+(?:it\s+)?" + _when + r"\s*\.?$",
                intent.body, re.IGNORECASE) or re.match(
                _when + r"\s*\.?$", intent.body,
                re.IGNORECASE):
            if not draft_marker:
                return _refuse("deferred send", intent.channel)
        # Greeting + conditional clause ("hi jar ti aali
        # tar") waits on the condition; conditional content
        # ("jar vel asel tar call kar") stays literal.
        if re.match(_greet + r"[,\s]+(?:jar|yadi|agar|if)"
                    r"\b.*\b(?:tar|to)\s*\.?$",
                    intent.body, re.IGNORECASE):
            if not draft_marker:
                return _refuse("deferred/conditional send",
                               intent.channel)
    if defer_marker and not draft_marker:
        return _refuse("deferred/scheduled send", intent.channel)

    if draft_then_send:
        intent.kind = "send"
        intent.draft_then_send = True
    elif draft_marker or no_send_marker:
        intent.kind = "draft"
    else:
        intent.kind = "send"
    return _validate(intent)


def _frame_of(text_low):
    """Instruction frame before the exact body.

    App/channel words inside a saying/colon body are content
    ("saying whatsapp var hi pathav"), never the binding.
    """
    return re.split(r"\bsaying\b|:", text_low, maxsplit=1)[0]


def _channel_of(text_low, default="message"):
    if re.search(r"\b(?:email|e-mail|mail|gmail)\b",
                 _frame_of(text_low)):
        return "email"
    return default


def _app_of(text_low):
    text_low = _frame_of(text_low)
    for dev, app in (("व्हाट्सअॅप", "whatsapp"),
                     ("व्हाट्सएप", "whatsapp"),
                     ("इंस्टाग्राम", "instagram"),
                     ("इंस्टा", "instagram"),
                     ("टेलिग्राम", "telegram"),
                     ("जीमेल", "gmail")):
        if dev in text_low:
            return app
    for app in _APPS:
        if re.search(r"\b" + app + r"\b", text_low):
            return app
    return ""


def _subject_and_rest(core):
    """Extract 'subject: X' / 'with subject X' from the frame.

    Only the frame before "saying" can carry a subject:
    "saying subject: hello" is exact body text, and stealing
    it would send a different message than the one named.
    """
    frame = re.split(r"\bsaying\b", core, maxsplit=1,
                     flags=re.IGNORECASE)[0]
    m = re.search(
        r"\bsubject\s*:\s*(.+?)(?=\s+(?:saying|body\s*:)|$)",
        frame, re.IGNORECASE)
    if not m:
        m = re.search(
            r"\bwith\s+(?:the\s+)?subject\s+(.+?)"
            r"(?=\s+(?:saying|body\s*:)|$)", frame, re.IGNORECASE)
    if not m:
        return "", core
    subject = m.group(1).strip(" ,;")
    rest = (core[:m.start()] + " " + core[m.end():]).strip()
    rest = re.sub(r"\s+", " ", rest)
    return subject, rest


def _extract(core, clow):
    subject, core2 = _subject_and_rest(core)
    clow2 = core2.lower()
    app = _app_of(clow2)

    def make(channel, recipient, body="", body_kind="none",
             topic="", source="", attachments=()):
        return SendIntent(
            kind="send", channel=channel,
            recipient=_clean_recipient(recipient),
            subject=subject, body=body, body_kind=body_kind,
            topic=topic, source_file=source,
            attachments=tuple(attachments), app=app)

    # --- compose from a named source file -------------------
    m = re.search(
        r"\b(?:email|send|message)\s+(?:the\s+|a\s+)?"
        r"(?:summary|summarised|summarized|contents?)\s+of\s+"
        r"(" + _FILE + r")\s+to\s+(" + _RECIP + r")"
        r"(?:\s+by\s+email)?\s*\.?$", core2, re.IGNORECASE)
    if m:
        channel = "email" if (
            "email" in clow2 or "mail" in clow2) else "message"
        return make(channel, m.group(2), body_kind="source",
                    source=m.group(1).strip(),
                    topic=f"summary of {m.group(1).strip()}")
    m = re.search(
        r"^(?:summarise|summarize|read|open)\s+(" + _FILE + r")"
        r"\s+and\s+(?:email|send|message)\s+"
        r"(?:it|a\s+summary|the\s+summary)?\s*to\s+("
        + _RECIP + r")\s*\.?$", core2, re.IGNORECASE)
    if m:
        channel = "email" if "email" in clow2 else "message"
        return make(channel, m.group(2), body_kind="source",
                    source=m.group(1).strip(),
                    topic=f"summary of {m.group(1).strip()}")
    m = re.search(
        r"\b(?:email|send)\s+(" + _RECIP + r")\s+(?:the\s+)?"
        r"(?:summary|contents?)\s+of\s+(" + _FILE + r")\s*\.?$",
        core2, re.IGNORECASE)
    if m:
        return make(_channel_of(clow2, "email"), m.group(1),
                    body_kind="source", source=m.group(2).strip(),
                    topic=f"summary of {m.group(2).strip()}")
    # Draft/write from a source file (send tail already cut).
    # "from bullet points in points.txt": the source is the
    # file after "in", not a file named after the whole
    # noun phrase (crazy146).
    m = re.search(
        r"^(?:draft|write|compose)\s+(?:an?\s+)?"
        r"(?:[\w-]+\s+)?(email|message|mail)\s+"
        r"(?:from|based on|using)\s+"
        r"(?:[\w][\w ._-]*?\s+in\s+(" + _FILE + r")|("
        + _FILE + r"))"
        r"(?:\s+to\s+(" + _RECIP + r"))?"
        # Constraint tail binds to the draft, it does not
        # unbind it ("draft a complaint email from
        # bill.txt in formal tone, under 100 words, do
        # not send" refused while the bare shape drafted).
        r"(?:\s*[,;]?\s+(?:in|under|within|keep|keeping|"
        r"fakt|only|formal|short)\b[^.]*)?\s*\.?$",
        core2, re.IGNORECASE)
    if m:
        _src = (m.group(2) or m.group(3) or "").strip()
        return make(_channel_of(m.group(1).lower()),
                    m.group(4) or "", body_kind="source",
                    source=_src,
                    topic=f"draft from {_src}")
    # Recipient before the source: "draft an email to my
    # teacher using notes.txt" refused (no binding) while
    # the from-first order drafted.
    m = re.search(
        r"^(?:draft|write|compose|prepare)\s+(?:an?\s+)?"
        # An app adjective ("draft WhatsApp message to mom
        # from notes.txt") binds like the from-first order.
        r"(?:[\w-]+\s+)?(email|message|mail)\s+to\s+"
        r"(?:my\s+|the\s+)?"
        r"(" + _RECIP + r")\s+"
        r"(?:from|based on|using)\s+(" + _FILE + r")\s*\.?$",
        core2, re.IGNORECASE)
    if m:
        _src = m.group(3).strip()
        return make(_channel_of(m.group(1).lower()),
                    m.group(2) or "", body_kind="source",
                    source=_src,
                    topic=f"draft from {_src}")
    # Indic draft-from-source frames, recipient optional:
    # "email cha draft notes.txt madhun bana",
    # "teacher la email cha draft notes.txt varun bana",
    # "notes.txt se email ka draft banao",
    # "शिक्षकांना ईमेलचा ड्राफ्ट notes.txt वरून बनवा".
    # The make-verb + draft noun bind it; the source file
    # is read, nothing is sent (draft marker above).
    _indic_draft = (
        (r"^(?:(?P<who1>[\w\u0900-\u097f]+)\s+"
         r"(?:la|ko|sathi|ke\s+liye)\s+)?"
         r"(?P<chan1>email|message|mail)\s+"
         r"(?:cha|chi|ka|ki)\s+draft\s+"
         r"(?P<src1>" + _FILE + r")\s+"
         r"(?:madhun|varun|madhe|se|say)\s+"
         r"(?:bana|banav|banao|banva|liha|likho|kar)\s*\.?$"),
        (r"^(?P<src2>" + _FILE + r")\s+"
         r"(?:se|madhun|varun)\s+"
         # Optional topic word ("bill.txt varun takrar
         # email cha draft bana, pathvu nako, fakt 80
         # shabdat") and constraint/no-send tail.
         r"(?:[\w-]+\s+)?"
         r"(?P<chan2>email|message|mail)\s+"
         r"(?:cha|chi|ka|ki)\s+draft\s+"
         r"(?:bana|banav|banao|banva|liha|likho|kar)"
         r"(?:\s*[,;]?\s+(?:pathvu|bhejo|fakt|only|"
         r"under|in)\b[^.]*)?\s*\.?$"),
        (r"^(?:(?P<who3>[\u0900-\u097f]+)\s+)?"
         r"(?:ईमेलचा|ईमेल\s+चा|मेसेजचा)\s+ड्राफ्ट\s+"
         r"(?P<src3>" + _FILE + r")\s+"
         r"(?:वरून|मधून)\s+(?:बनवा|बनव|लिहा)\s*\.?$"),
    )
    for _pat in _indic_draft:
        m = re.match(_pat, core2.strip(), re.IGNORECASE)
        if m:
            _gd = m.groupdict()
            _src = (_gd.get("src1") or _gd.get("src2")
                    or _gd.get("src3") or "").strip()
            _who = (_gd.get("who1") or _gd.get("who3")
                    or "").strip()
            _chan = (_gd.get("chan1") or _gd.get("chan2")
                     or "email").lower()
            return make(_channel_of(_chan), _who,
                        body_kind="source", source=_src,
                        topic=f"draft from {_src}")
    m = re.search(
        r"^(?:read|open)\s+(" + _FILE + r")\s+and\s+"
        r"(?:draft|write|compose)\s+(?:an?\s+)?"
        r"(email|message|mail)(?:\s+from\s+it)?"
        r"(?:\s+to\s+(" + _RECIP + r"))?\s*\.?$",
        core2, re.IGNORECASE)
    if m:
        return make(_channel_of(m.group(2).lower()),
                    m.group(3) or "", body_kind="source",
                    source=m.group(1).strip(),
                    topic=f"draft from {m.group(1).strip()}")

    # --- attachment shapes ----------------------------------
    m = re.match(
        r"^(email|message|mail)\s+(" + _RECIP + r")\s+"
        r"(?:the\s+)?file\s+(" + _FILE + r")\s+saying\s+(.+)$",
        core2, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(m.group(1).lower()), m.group(2),
                    body=_unquote(m.group(4).strip()),
                    body_kind="exact",
                    attachments=(m.group(3).strip(),))
    if re.match(r"^send\s+(?:the|a|an)\s+(?:report|photo|"
                r"picture|image|file|document|doc|video|audio|"
                r"screenshot)\s+to\s+", clow2):
        return _refuse("attachment named but no file given",
                       _channel_of(clow2))
    if re.search(r"\bsaying\s+['\"]?attach\b", clow2) and \
            not re.search(r"\battach\b[^.]*\bsaying\b", clow2):
        # "saying attach report.pdf" instructs the
        # recipient; stealing the file would send a
        # different body with an invented attachment.
        return _extract_plain(core2, clow2, subject, app)
    if re.search(r"\battach", clow2):
        _ext = (r"(?:txt|md|pdf|docx|xlsx|csv|pptx|log|json|"
                r"png|jpg|jpeg|gif|webp|zip|rar|7z|gz|bz2|xz|"
                r"mp3|mp4|mov|wav)")
        # Exact file identity: a traversal path is the named
        # file (preview-bound, existence-gated later), and an
        # extension lookalike ("report.pdf.exe") is not the
        # ".pdf" inside it -- the boundary refuses the clause.
        _att = (r"(?:'[^']+\." + _ext + r"'|\"[^\"]+\."
                + _ext + r"\"|"
                # Hidden dotted identity (".env.pdf") is the
                # named file, never "env.pdf" with the dot
                # stolen into the body.
                r"\.[\w][\w_-]*(?:\.[\w][\w_-]*)*\."
                + _ext + r"(?![\w.])|"
                r"(?:[A-Za-z]:[\\/])(?:[\w._-]+[\\/])*"
                r"[\w][\w_-]*\." + _ext + r"(?![\w.])|"
                r"(?:\.{1,2}/)?(?:[\w._-]+/)*[\w][\w_-]*"
                # Dotted stem is exact identity
                # ("report.final.pdf", "archive.tar.gz");
                # the final extension boundary below still
                # refuses lookalikes ("report.pdf.exe").
                r"(?:\.(?!(?:txt|md|pdf|docx|xlsx|csv|"
                r"pptx|log|json|png|jpg|jpeg|gif|webp|zip|"
                r"rar|7z|gz|bz2|xz|mp3|mp4|mov|wav)\s)"
                r"[\w][\w_-]*)*"
                r"(?:\s+(?:[\w][\w_-]*|\([\w-]+\)))*"
                r"(?:\s*\([\w-]+\))?\."
                + _ext + r"(?![\w.])|(?:/[\w._-]+)+\." + _ext
                + r"(?![\w.]))")
        _one = r"(?:" + _att + r")"
        _list = (_one + r"(?:\s*[,;]\s*(?:and\s+)?" + _one +
                 r"|\s+and\s+" + _one + r")*")
        # Collect every attachment clause: repeated
        # "with A attached and B attached" binds both files,
        # never B swallowed into the body.
        _clauses = []
        for _pat in (
                r"\bwith\s+(" + _list + r")\s+attached\b",
                r"(?:\band\s+|,\s*)(" + _list + r")\s+attached\b",
                r"[,;]?\s*attachment\s*:\s*(" + _list + r")",
                r"[,;]?\s*(?:also\s+)?attach\s+(" + _list + r")"):
            for _m in re.finditer(_pat, core2, re.IGNORECASE):
                if not any(_m.start() < c.end()
                           and c.start() < _m.end()
                           for c in _clauses):
                    _clauses.append(_m)
        _clauses.sort(key=lambda c: c.start())
        if not _clauses:
            _fb = re.search(r"(" + _att + r")", core2,
                            re.IGNORECASE)
            if not _fb:
                return _refuse(
                    "attachment named but no file given",
                    _channel_of(clow2))
            _clauses = [_fb]
        # Dedupe preserving order: naming one file twice is
        # one attachment, not two copies in the preview.
        def _att_name(a):
            a = a.strip()
            if len(a) >= 2 and a[0] == a[-1] and \
                    a[0] in "'\"":
                return a[1:-1]
            # Unquoted "my/the report.pdf" is a possessive,
            # not part of the filename; a quoted name keeps
            # every word exactly.
            return re.sub(r"^(?:and|my|the)\s+", "", a,
                          flags=re.IGNORECASE)

        atts = tuple(dict.fromkeys(
            _att_name(a) for c in _clauses
            for a in re.findall(_att, c.group(1),
                                re.IGNORECASE)))
        # Remove only the attachment clauses, never body
        # words: "saying see attached with report.pdf
        # attached" keeps the exact body "see attached".
        rest = core2
        for c in reversed(_clauses):
            rest = rest[:c.start()] + " " + rest[c.end():]
        # "attach report.pdf and send it" -- the send tail
        # is the instruction, not body text.
        rest = re.sub(r"(?:[,;]\s*|\s+(?:and|then)\s+)"
                      r"send\s+(?:it|that)\s*\.?$", "", rest,
                      flags=re.IGNORECASE)
        rest = re.sub(r"\s+(?:with|and)\s*$", "", rest,
                      flags=re.IGNORECASE)
        rest = re.sub(r"^\s*(?:and\s+)?", "", rest,
                      flags=re.IGNORECASE)
        rest = re.sub(r"\s+", " ", rest).strip(" ,;")
        inner = _extract_plain(rest, rest.lower(), subject, app)
        if inner is None or inner.kind == "refuse":
            return inner or _refuse("attachment send unbound",
                                    _channel_of(clow2))
        inner.attachments = atts
        if inner.body_kind == "none":
            inner.body_kind = "exact"
            inner.body = ""
        return inner
    m = re.match(
        r"^send\s+['\"]([^'\"]+\.(?:txt|md|pdf|docx|xlsx|"
        r"csv|pptx|log|json|png|jpg|jpeg|gif|webp|zip|rar|"
        r"7z|mp3|mp4|mov|wav))['\"]\s+to\s+("
        + _RECIP + r")"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s+saying\s+(.+)$", core2, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(clow2), m.group(2),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact",
                    attachments=(m.group(1).strip(),))
    m = re.match(
        r"^(?:send|email)\s+(" + _FILE + r")\s+to\s+("
        + _RECIP + r")"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s+saying\s+(.+)$", core2, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(clow2), m.group(2),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact",
                    attachments=(m.group(1).strip(),))
    m = re.match(
        r"^(?:send|forward|email)\s+(" + _FILE + r")\s+and\s+("
        + _FILE + r")\s+to\s+(" + _RECIP + r")"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s*\.?$", core2, re.IGNORECASE)
    if m:
        return make(_channel_of(clow2), m.group(3), body="",
                    body_kind="exact",
                    attachments=(m.group(1).strip(),
                                 m.group(2).strip()))
    m = re.match(
        r"^(?:send|forward|email)\s+(" + _FILE + r")\s+to\s+("
        + _RECIP + r")"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s*\.?$", core2, re.IGNORECASE)
    if m:
        if any(w in m.group(2).lower() for w in _FOLDER_WORDS):
            return None
        return make(_channel_of(clow2), m.group(2), body="",
                    body_kind="exact",
                    attachments=(m.group(1).strip(),))
    m = re.match(
        r"^forward\s+(" + _RECIP + r")'s\s+"
        r"(message|msg|email|mail|photo|picture|video|"
        r"file|document)\s+to\s+(" + _RECIP + r")"
        r"(\s+(?:group chat|group|chat))?"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"(?:\s+saying\s+.+)?\s*\.?$",
        core2, re.IGNORECASE | re.DOTALL)
    if m:
        _dest = m.group(3) + (m.group(4) or "")
        return make(_channel_of(m.group(2).lower()), _dest,
                    body_kind="forward",
                    topic=f"{m.group(1)}'s {m.group(2)}")
    m = re.match(
        r"^forward\s+(?:the\s+)?(.+?)\s+(email|message|mail)"
        r"\s+to\s+(" + _RECIP + r")(\s+group)?"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s*\.?$",
        core2, re.IGNORECASE)
    if m:
        if m.group(1).strip().lower() in (
                "that", "this", "the", "my", "it", "last",
                "latest", "that last", "this last"):
            # A pronoun names no source content: refuse, do
            # not bind a gated send to "that".
            return _refuse(
                "forward source content not identified",
                _channel_of(m.group(2).lower()))
        _dest = m.group(3) + (" group" if m.group(4) else "")
        return make(_channel_of(m.group(2).lower()), _dest,
                    body_kind="forward", topic=m.group(1).strip())
    m = re.match(
        r"^(?:email|message|mail|whatsapp|instagram)\s+("
        + _RECIP + r")\s+(" + _FILE + r")\s+saying\s+(.+)$",
        core2, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(clow2), m.group(1),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact",
                    attachments=(m.group(2).strip(),))
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:ko|la)\s+(" + _FILE +
        r")\s+(?:bhejo|bhej\s+do|pathav)\s*:?\s*(.*)$",
        core2, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote((m.group(3) or "").strip()),
                    body_kind="exact",
                    attachments=(m.group(2).strip(),))
    # --- forward: source person named, content gated -------
    m = re.match(
        r"^forward\s+(?:the\s+)?(?:message|msg|email|mail)"
        r"\s+from\s+(" + _RECIP + r")\s+to\s+(" + _RECIP +
        r")(\s+group)?"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s*\.?$", core2, re.IGNORECASE)
    if m:
        _dest = m.group(2) + (" group" if m.group(3) else "")
        return make(_channel_of(clow2), _dest,
                    body_kind="forward",
                    topic=f"{m.group(1)}'s")
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:ka|ki|ke|cha|chi|che)\s+"
        r"(?:message|msg|sandesh)\s+(" + _RECIP + r")"
        r"(\s+(?:group chat|group|chat))?\s+(?:ko|la)\s+"
        r"forward\s+"
        r"(?:karo|kar|kar\s+do|karun\s+sang\s+.+|"
        r"karun\s+.+)\s*\.?$",
        core2, re.IGNORECASE | re.DOTALL)
    if m:
        _dest = m.group(2) + (m.group(3) or "")
        return make("message", _dest, body_kind="forward",
                    topic=f"{m.group(1)}'s")
    # Dest-first Indic order binds the same gated forward
    # ("Rahul ko Priya ka message forward karo").
    m = re.match(
        r"^(" + _RECIP + r")(\s+(?:group chat|group|chat))?"
        r"\s+(?:ko|la)\s+(" + _RECIP + r")\s+"
        r"(?:ka|ki|ke|cha|chi|che)\s+"
        r"(?:message|msg|sandesh)\s+"
        r"forward\s+(?:karo|kar|kar\s+do)\s*\.?$",
        core2, re.IGNORECASE)
    if m:
        _dest = m.group(1) + (m.group(2) or "")
        return make("message", _dest, body_kind="forward",
                    topic=f"{m.group(3)}'s")
    _dev_name = r"[\u0900-\u097F]+(?:\s+[\u0900-\u097F]+){0,2}?"
    m = re.match(
        r"^(" + _dev_name + r")\s+(?:चा|ची|का|की)\s+"
        r"(?:संदेश|मेसेज|मैसेज)"
        r"\s+(" + _dev_name + r")\s+(?:ला|को)\s+फॉरवर्ड\s+"
        r"(?:कर|करो)\s*\.?$", core2)
    if not m:
        # Forward-first Devanagari: "फॉरवर्ड कर प्रिया चा
        # संदेश राहुल ला" is the same gated forward.
        m = re.match(
            r"^फॉरवर्ड\s+(?:कर|करो)\s+(" + _dev_name + r")\s+"
            r"(?:चा|ची|का|की)\s+(?:संदेश|मेसेज|मैसेज)"
            r"\s+(" + _dev_name + r")\s+(?:ला|को)\s*\.?$",
            core2)
    if m:
        return make("message", m.group(2), body_kind="forward",
                    topic=f"{m.group(1)}'s")
    if re.match(r"^forward\b", clow2):
        return _refuse("forward source content not identified",
                       _channel_of(clow2, "email"))

    return _extract_plain(core2, clow2, subject, app)


def _extract_plain(core, clow, subject, app):
    def make(channel, recipient, body="", body_kind="none",
             topic=""):
        return SendIntent(
            kind="send", channel=channel,
            recipient=_clean_recipient(recipient),
            subject=subject, body=body, body_kind=body_kind,
            topic=topic, app=app)

    # --- reply shapes ---------------------------------------
    m = re.match(
        r"^reply\s+(?:all\s+)?to\s+(" + _RECIP + r")'s\s+"
        r"(?:last\s+|latest\s+)?"
        r"(email|message|mail)\s+(?:saying|:)\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        if re.match(r"^reply\s+all\b", clow):
            return _refuse("reply-all broadcast", "email")
        return make(_channel_of(m.group(2).lower()), m.group(1),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    m = re.match(
        r"^reply\s+to\s+(?:the\s+)?(?:latest\s+|last\s+)?"
        r"(email|message|mail)\s+from\s+(" + _RECIP + r")\s+"
        r"(?:saying|:)\s*(.+)$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(m.group(1).lower()), m.group(2),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    m = re.match(
        r"^reply\s+to\s+(" + _RECIP + r")\s+on\s+"
        r"(?:whatsapp|instagram|gmail|telegram)\s+"
        r"(?:saying|:)\s*(.+)$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^reply\s+to\s+(" + _RECIP +
        r"(?:\s+(?:group chat|group|chat))?)\s+"
        r"(?:saying|:)\s*(.+)$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^reply\s+to\s+(" + _RECIP + r")'s\s+"
        r"(?:whatsapp|instagram|telegram)\s+"
        r"(?:message|msg)\s+(?:saying|:)\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:la|ko)\s+reply\s+"
        r"(?:karo|kar\s+do|kar)\s*:?\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^([\u0900-\u097F]+(?:\s+[\u0900-\u097F]+){0,2}?)\s*(?:ला|को)\s*(?:उत्तर|जवाब|रिप्लाय)\s*"
        r"(?:पाठव|भेजो|करो|कर)\s*:?\s*(.+)$", core, re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:chya|cha|chi|ke|ka|ki)\s+"
        r"(?:last|latest|shevat\w*|aakhri|akhri|"
        r"pahil\w*|pehle|first|dusrya|dusre|dusra|"
        r"tisrya|teesre|second|third|chauthya|chauthe|"
        r"chautha|fourth|aajchya|aaj\s+ke|kalchya|"
        r"kal\s+ke)?\s*"
        r"(?:message|msg|sandesh)\s+(?:la|ko|ka)\s+reply\s+"
        r"(?:karo|kar\s+do|kar)\s*:?\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    if re.match(r"^reply\b", clow):
        return _refuse("reply target not identified",
                       _channel_of(clow, "email"))

    # --- Devanagari app frames ------------------------------
    m = re.match(
        r"^([\u0900-\u097F]+(?:\s+[\u0900-\u097F]+){0,2}?)\s*(?:ला|को)\s*"
        r"(?:व्हाट्सअॅप|व्हाट्सएप|इंस्टाग्राम|इंस्टा|टेलिग्राम|जीमेल)"
        r"\s*(?:वर|पर)\s*(?:संदेश|मेसेज|मैसेज|ईमेल)?\s*"
        r"(?:पाठव|भेजो|करो)\s*:?\s*(.+)$", core, re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^([\u0900-\u097F]+(?:\s+[\u0900-\u097F]+){0,2}?)\s*(?:ला|को)\s*"
        r"(?:व्हाट्सअॅप|व्हाट्सएप|इंस्टाग्राम|इंस्टा|टेलिग्राम|जीमेल)"
        r"\s*(?:वर|पर)\s+(.+?)\s+(?:पाठव|भेजो)\s*\.?$",
        core, re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    # "<Name> ko/la whatsapp message bhejo/pathav: body"
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:ko|la)\s+"
        r"(?:whatsapp|instagram|telegram|gmail)\s+"
        r"(?:(?:pe|par|var)\s+)?(?:message|dm|email|mail)?\s*"
        r"(?:bhejo|bhej\s+do|pathav|karo|kar\s+do)"
        r"\s*:?\s*(.+)$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(clow), m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    # Draft frames: sathi / ke liye / Devanagari masuda-draft.
    m = re.match(
        r"^draft\s+(?:kar|karo|banav|banao)\s+(" + _RECIP +
        r")\s+(?:sathi|ke\s+liye)\s*:?\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:sathi|ke\s+liye)\s+"
        r"(email|message|mail)?\s*"
        r"(?:(?:kachha|kaccha|rough)\s+)?(?:draft|masuda)\s+"
        r"(?:liha|likho|lihun\s+thev\w*|likh\s+"
        r"(?:kar|ke)\s+rakho|tayar\s+(?:karo|kar)|"
        r"banav|banao|banva|bana|karo|kar)\b"
        r"\s*:?\s*(.+)$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of((m.group(2) or "").lower()),
                    m.group(1),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    # Save/show-a-draft frames: "Priya sathi draft save
    # karun thev: hi", "draft dakhav Priya sathi: hi" --
    # exact draft content, never a file creation or send.
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:sathi|ke\s+liye)\s+"
        r"(email|message|mail)?\s*draft\s+"
        r"(?:save\s+(?:karun\s+thev\w*|karke\s+rakho)|"
        r"save\s+kar|dakhav|dikhao)\b\s*:?\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of((m.group(2) or "").lower()),
                    m.group(1),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(?:draft|masuda)\s+(?:dakhav|dikhao)\s+(" + _RECIP
        + r")\s+"
        r"(?:sathi|ke\s+liye)\s*:?\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:sathi|ke\s+liye)\s+"
        r"(email|message|mail)?\s*"
        r"(?:lihun\s+thev\w*|likh\s+(?:kar|ke)\s+rakho|"
        r"likh\s+do|lihun|likho|liha)"
        r"(?:\s*,\s*(?:bhejna\s+mat|pathvu\s+nako))?"
        r"\s*:?\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of((m.group(2) or "").lower()),
                    m.group(1),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    m = re.match(
        r"^([\u0900-\u097F]+(?:\s+[\u0900-\u097F]+){0,2}?)\s+(?:साठी|के\s+लिए)\s+"
        r"(?:मसुदा|ड्राफ्ट|संदेश|मेसेज)?\s*"
        r"(?:लिहून\s+ठेव\w*|लिख\s+कर\s+रखो|लिहा|लिखो|लिही|"
        r"तयार\s+(?:कर|करो)|बनव|बनाओ|बनवा|कर|करो)"
        r"\s*:?\s*(.+)$", core, re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    # Greeting body before the verb: "Priya la hi pathav",
    # "papa ko hi bhejo", "आई ला हाय पाठव" bind the same
    # exact recipient/body as the message-noun frame.
    m = re.match(
        r"^(" + _RECIP + r"(?:\s+\d+)?"
        r"(?:\s+(?:group chat|group|chat))?)\s+(?:ko|la)\s+"
        r"(hi|hello|hey|namaste|dhanyavaad|thanks|bye)\s+"
        r"(?:bhejo|bhej\s+do|pathav)\s*\.?$",
        core, re.IGNORECASE)
    if m:
        return make("message", m.group(1), body=m.group(2),
                    body_kind="exact")
    m = re.match(
        r"^([\u0900-\u097F]+(?:\s+[\u0900-\u097F]+){0,2}?)"
        r"\s*(?:ला|को)\s*(हाय|नमस्ते|धन्यवाद)\s*"
        r"(?:पाठव|भेजो)\s*\.?$", core)
    if m:
        return make("message", m.group(1), body=m.group(2),
                    body_kind="exact")
    # --- recipient-first Hinglish / Marathi / Devanagari ----
    # Multiword same-name identity ("Priya Sharma ko ...",
    # "Family group la ..."): capitalised/group continuation
    # words belong to the recipient, never dropped.  The send
    # verb needs a boundary: "pathavlela" (already sent) is
    # not "pathav" + body "lela".
    m = re.match(
        r"^(" + _RECIP + r"(?:\s+\d+)?"
        r"(?:\s+(?:group chat|group|chat))?)\s+(?:ko|la)\s+"
        r"(email|message|mail|sandesh)?\s*"
        r"(?:bhejo|bhej\s+do|bhej|pathav|karo|kar\s+do|bolo)"
        r"(?=\s|:|$)\s*:?\s*(.*)$",
        core, re.IGNORECASE | re.DOTALL)
    if not m:
        m = re.match(
            r"^([\u0900-\u097F]+(?:\s+[\u0900-\u097F]+){0,2}?)"
            r"\s*(?:को|ला)\s*"
            r"(ईमेल|संदेश|मेल|मेसेज|मैसेज)?\s*"
            r"(?:भेजो|पाठव|करो)(?=\s|:|$)\s*:?\s*(.*)$",
            core, re.DOTALL)
    if m and not re.search(r"\b(?:folder|documents|downloads)\b",
                           clow):
        chan_word = (m.group(2) or "").lower()
        channel = "email" if chan_word in (
            "email", "mail", "ईमेल", "मेल") else "message"
        body = _unquote((m.group(3) or "").strip())
        if body:
            return make(channel, m.group(1), body=body,
                        body_kind="exact")
        return make(channel, m.group(1))
    # "<app> pe <Name> ko message karo: body" and
    # "<Name> ko <app> pe message karo body"
    m = re.match(
        r"^(?:whatsapp|instagram|telegram|gmail)\s+"
        r"(?:pe|par|var)\s+(" + _RECIP + r")\s+(?:ko|la)\s+"
        r"(?:message|email)?\s*"
        r"(?:karo|bhejo|kar\s+do|pathav)\s*:?\s*"
        r"(.+)$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(clow), m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    # "<Name> ko/la <app> pe/var <body> bhejo/pathav"
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:ko|la)\s+"
        r"(?:whatsapp|instagram|telegram|gmail)\s+"
        r"(?:pe|par|var)\s+(.+?)\s+(?:bhejo|bhej\s+do|pathav)"
        r"\s*\.?$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(clow), m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    # Draft-first Hinglish/Marathi: "likho Priya ko hi",
    # "Priya sathi message liha: hi" (no-send tail stripped).
    m = re.match(
        r"^draft\s+rakho\s+(" + _RECIP + r")\s+(?:ko|la)\s+"
        r":?\s*(.+)$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(?:likho|liha)\s+(" + _RECIP + r")\s+(?:ko|la)\s+"
        r":?\s*(.+)$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(" + _RECIP + r")\s+sathi\s+(email|message|mail)\s+"
        r"(?:liha|likho)\s*:?\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(m.group(2).lower()), m.group(1),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    # App-first named group: "whatsapp group Family saying
    # hi" is the Family group thread, not a person "group".
    m = re.match(
        r"^(whatsapp|instagram|telegram|gmail)\s+group\s+chat\s+("
        + _RECIP + r"(?:\s+\d+)?)\s+(?:saying|:)\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", f"{m.group(2)} group chat",
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(whatsapp|instagram|telegram|gmail)\s+group\s+("
        + _RECIP + r"(?:\s+\d+)?)\s+(?:saying|:)\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make("message", f"{m.group(2)} group",
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    # App-first exact shape: "whatsapp Priya saying hi".
    m = re.match(
        r"^(whatsapp|instagram|telegram|gmail)\s+"
        r"(?:(?:message|dm)\s+(?:to\s+)?)?("
        + _RECIP + r")\s+(?:saying|:)\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        channel = "email" if m.group(1).lower() == "gmail" \
            else "message"
        return make(channel, m.group(2),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(" + _RECIP + r")\s+ko\s+(?:whatsapp|instagram|"
        r"telegram|gmail)\s+(?:pe|par)\s+(.+?)\s+"
        r"(?:likho|liha)\s*$", core, re.IGNORECASE | re.DOTALL)
    if m:  # draft tail already stripped of bhejo-mat
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")
    # "email karo Priya ko <body>" / "Priya ko email likh do"
    m = re.match(
        r"^(email|message|mail)\s+(?:karo|kar\s+do)\s+("
        + _RECIP + r")\s+ko\s*:?\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(m.group(1).lower()), m.group(2),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:ko|la)\s+(email|message|mail)"
        r"\s+(?:likh\s+do|likho|liha|likh)\s*:?\s*(.*)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        body = _unquote((m.group(3) or "").strip())
        return make(_channel_of(m.group(2).lower()), m.group(1),
                    body=body,
                    body_kind="exact" if body else "topic",
                    topic="draft" if not body else "")

    m = re.match(
        r"^(?:draft|write|compose|prepare)\s+(?:a\s+)?draft\s+"
        r"(?:to|for)\s+(" + _RECIP + r")"
        r"(?:\s*(?:saying|:)\s*(.+?))?\s*\.?$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        body = _unquote((m.group(2) or "").strip())
        if body:
            return make("message", m.group(1), body=body,
                        body_kind="exact")
        return make("message", m.group(1), body_kind="topic",
                    topic="the requested draft")
    # --- preview frames: exact content, draft-only ----------
    m = re.match(
        r"^(?:preview|show\s+me\s+a\s+preview\s+of|"
        r"show\s+preview\s+of)\s+(?:an?\s+)?"
        r"(email|message|mail)\s+to\s+(" + _RECIP + r")"
        r"(?:\s+(?:saying|:)\s*(.+?))?\s*\.?$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        body = _unquote((m.group(3) or "").strip())
        return make(_channel_of(m.group(1).lower()), m.group(2),
                    body=body,
                    body_kind="exact" if body else "topic",
                    topic="the requested preview" if not body
                    else "")
    m = re.match(
        r"^(" + _RECIP + r")\s+(?:sathi|ke\s+liye)\s+"
        r"(email|message|mail)\s+preview\s+"
        r"(?:dakhav|dikhao)\s*:\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(m.group(2).lower()), m.group(1),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    m = re.match(
        r"^([\u0900-\u097f]+)\s+(?:साठी|के\s+लिए)\s+"
        r"(?:संदेश|मेसेज|ईमेल)\s+पूर्वावलोकन\s+"
        r"(?:दाखव|दिखाओ)\s*:\s*(.+)$",
        core, re.DOTALL)
    if m:
        return make("message", m.group(1),
                    body=_unquote(m.group(2).strip()),
                    body_kind="exact")

    # --- draft/write/compose an email|message ---------------
    m = re.match(
        r"^(?:draft|write|compose|prepare|"
        r"save\s+(?:a\s+)?draft)\s+(?:an?\s+)?"
        r"(?:(?:whatsapp|instagram|gmail|telegram)\s+)?"
        r"(email|message|mail)?\s*(?:(?:to|for)\s+)?("
        + _RECIP + r")"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"(?:\s*(?:saying|:)\s*(.+?)|\s+about\s+(.+?)|"
        r"\s+regarding\s+(.+?))?\s*\.?$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        body = _unquote((m.group(3) or "").strip())
        topic = (m.group(4) or m.group(5) or "").strip()
        if body:
            return make(_channel_of((m.group(1) or "").lower()),
                        m.group(2), body=body, body_kind="exact")
        return make(_channel_of((m.group(1) or "").lower()),
                    m.group(2),
                    body_kind="topic",
                    topic=topic or "the requested draft")

    m = re.match(
        r"^send\s+(" + _RECIP + r")\s+an?\s+"
        r"(?:(?:whatsapp|instagram|telegram|gmail)\s+)?"
        r"(email|message|mail)"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s+(?:saying|:)\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(m.group(2).lower()), m.group(1),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    m = re.match(
        r"^send\s+an?\s+"
        r"(?:(?:whatsapp|instagram|telegram|gmail)\s+)?"
        r"(email|message|mail)\s+to\s+(" + _RECIP + r")"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s+(?:saying|:)\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(m.group(1).lower()), m.group(2),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")
    # --- send <quoted/body> to <Recipient> [on app] ---------
    m = re.match(
        r"^send\s+(?:an?\s+)?(email|message|mail)?\s*"
        r"['\"‘“](.+?)['\"’”]\s+to\s+(" + _RECIP + r")"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s*\.?$", core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of((m.group(1) or "").lower()
                                or clow), m.group(3),
                    body=m.group(2), body_kind="exact")
    m = re.match(
        r"^send\s+(.+?)\s+to\s+(" + _RECIP + r")"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"\s*\.?$", core, re.IGNORECASE | re.DOTALL)
    if m and not re.match(
            r"^(?:an?\s+)?(?:email|message|mail)\b",
            m.group(1), re.IGNORECASE):
        body = _unquote(m.group(1).strip())
        if body.lower() not in ("hi",) or True:
            return make(_channel_of(clow), m.group(2), body=body,
                        body_kind="exact")

    # --- send <Recipient> a message|email saying <body> -----
    m = re.match(
        r"^send\s+(" + _RECIP + r")\s+(?:an?\s+)"
        r"(email|message|mail)\s+(?:saying|:)\s*(.+)$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        return make(_channel_of(m.group(2).lower()), m.group(1),
                    body=_unquote(m.group(3).strip()),
                    body_kind="exact")

    # --- verb-first EN --------------------------------------
    m = re.match(
        r"^(?:send\s+(?:an?\s+)?)?"
        r"(email|message|dm|text|ping|mail)"
        r"\s+(?:to\s+)?(.+)$", core, re.IGNORECASE | re.DOTALL)
    if not m:
        m2 = re.match(
            r"^send\s+(?:an?\s+)?(email|message|mail)\s+to\s+"
            r"(.+)$", core, re.IGNORECASE | re.DOTALL)
        m = m2
    if m:
        channel = _channel_of(m.group(1).lower())
        rest = m.group(2).strip()
        _at = re.match(
            r"^" + _RECIP + r"\s+at\s+"
            r"([\w.+-]+@[\w-]+\.[\w.]+)\s+"
            r"(?:saying|:)\s*(.+)$", rest,
            re.IGNORECASE | re.DOTALL)
        if _at and channel == "email":
            return make(channel, _at.group(1),
                        body=_unquote(_at.group(2).strip()),
                        body_kind="exact")
        # Named thread: "the Family group / Class 12 group /
        # Family group chat / Priya cha group / College
        # Friends whatsapp group saying ..." -- every identity
        # word belongs to the recipient, never the body.
        # Channel/community suffixes bind here and refuse in
        # _validate as broadcast, never truncate to a person.
        _app_clause = (
            r"(?:\s+(?:on|in|via|through)\s+"
            r"(?:whatsapp(?:\s+web)?|instagram|gmail|"
            r"telegram))?")
        gm = re.match(
            r"^group\s+chat\s+(" + _RECIP + r"(?:\s+\d+)?)"
            + _app_clause + r"\s+(?:saying|:)\s*(.+)$",
            rest, re.IGNORECASE | re.DOTALL)
        if gm:
            return make(channel, f"{gm.group(1)} group chat",
                        body=_unquote(gm.group(2).strip()),
                        body_kind="exact")
        gm = re.match(
            r"^(?:the\s+)?((?:[A-Za-z]|\d)[\w.'-]*"
            r"(?:\s+(?:[A-Za-z][\w.'-]*|\d+)){0,3}?)"
            r"\s+(?:(cha|ka|chi|ki)\s+)?"
            r"(?:(group chat|group|chat|channel|community)|"
            r"(?:whatsapp|instagram|telegram)\s+"
            r"(group chat|group|chat))"
            + _app_clause + r"\s+(?:saying|:)\s*(.+)$",
            rest, re.IGNORECASE | re.DOTALL)
        if gm:
            _suffix = gm.group(4) or gm.group(3)
            _who = gm.group(1)
            if gm.group(2):
                _who = f"{_who} {gm.group(2)} {_suffix}"
            else:
                _who = f"{_who} {_suffix}"
            return make(channel, _who,
                        body=_unquote(gm.group(5).strip()),
                        body_kind="exact")
        if re.match(r"^(?:the\s+)?group\b", rest, re.IGNORECASE):
            return _refuse("group without explicit identity",
                           channel)
        _on_app = re.match(
            r"^" + _RECIP + r"\s+(?:on|in|via|through)\s+"
            r"(\w+)\s+(?:saying|:)", rest, re.IGNORECASE)
        if _on_app and _on_app.group(1).lower() not in _APPS:
            # "on signal saying hi": the app word is identity,
            # never body text, and this lane cannot operate it.
            return _refuse("unknown messaging app", channel)
        # Recipient then saying/colon/about/on-app.
        rm = re.match(
            r"^(" + _RECIP + r")"
            r"(?:\s+(?:on|in|via|through)\s+"
            r"(?:whatsapp(?:\s+web)?|instagram|gmail|"
            r"telegram))?"
            r"(?:\s+(?:saying|that)\s+|\s*:\s*|\s+about\s+|"
            r"\s+regarding\s+)(.+)$", rest,
            re.IGNORECASE | re.DOTALL)
        if rm:
            tail = rm.group(2).strip()
            if re.search(r"\b(?:about|regarding)\s+"
                         + re.escape(tail) + r"$", rest,
                         re.IGNORECASE) and \
                    not re.search(r"\bsaying\b", rest,
                                  re.IGNORECASE):
                return make(channel, rm.group(1),
                            body_kind="topic", topic=tail)
            return make(channel, rm.group(1),
                        body=_unquote(tail), body_kind="exact")
        # Multi-recipient / ambiguous slots.
        if re.match(r"^" + _NAME + r"\s+(?:and|or|,)\s+"
                    + _NAME, rest):
            return _refuse("multiple/ambiguous recipients",
                           channel)
        # Bare recipient, optional lowercase body tail.
        bm = re.match(
            r"^(" + _RECIP + r")(?:\s+(.+))?$", rest,
            re.DOTALL)
        if bm:
            tail = (bm.group(2) or "").strip()
            if re.search(r"\bsaying\b", tail, re.IGNORECASE):
                # A saying-frame the recipient pattern could
                # not bind ("Priya Sharma 2 saying hi",
                # "Priya not Rahul saying hi") is a twin /
                # wrong-recipient qualifier, never body text
                # stolen past a truncated recipient.
                return _refuse(
                    "recipient/body boundary ambiguous", channel)
            if not tail:
                return make(channel, bm.group(1))
            if tail[0].islower() or tail[0].isdigit():
                return make(channel, bm.group(1),
                            body=_unquote(tail),
                            body_kind="exact")
            return _refuse("recipient/body boundary ambiguous",
                           channel)
        return _refuse("could not bind recipient/body", channel)
    return None


def intent_to_caps(intent, text, cap_email, cap_message,
                   cap_generate, cap_read, cap_verify):
    """Map a SendIntent to planner (cap, target, desc, params).

    Returns (caps, incomplete). Descriptions never carry the
    body; exact content rides in parameters only.
    """
    if intent.kind == "refuse":
        return ([(cap_verify, text,
                  f"Not sent: {intent.reason}")], True)
    send_cap = cap_email if intent.channel == "email" \
        else cap_message
    no_send = intent.kind == "draft"
    caps = []
    if intent.source_file:
        caps.append((cap_read, intent.source_file,
                     "Read the local file"))
    if intent.body_kind in ("topic", "source") or \
            intent.draft_then_send or no_send:
        if intent.body_kind == "exact":
            gen_target = (f"Draft {intent.channel} to "
                          f"{intent.recipient}")
            params = {"draft": True, "no_send": no_send,
                      "recipient": intent.recipient,
                      "body": intent.body, "exact": True}
            if intent.subject:
                params["subject"] = intent.subject
        else:
            topic = intent.topic or "the requested content"
            gen_target = (
                f"Compose a {intent.channel} to "
                f"{intent.recipient} about {topic}")
            params = {"draft": True, "no_send": no_send,
                      "recipient": intent.recipient,
                      "topic": topic}
            if intent.source_file:
                params["source_file"] = intent.source_file
        caps.append((cap_generate, gen_target,
                     "Produce the draft content", params))
    if intent.kind == "send":
        params = {"recipient": intent.recipient}
        if intent.body_kind == "exact":
            params["body"] = intent.body
            params["exact"] = True
        elif intent.body_kind == "forward":
            params["body_source"] = "forward_source"
            params["forward_topic"] = intent.topic
        else:
            params["body_source"] = "generated"
        if intent.subject:
            params["subject"] = intent.subject
        if intent.attachments:
            params["attachments"] = list(intent.attachments)
        if intent.app:
            params["app"] = intent.app
        caps.append((send_cap, intent.recipient,
                     f"Send {intent.channel} to "
                     f"{intent.recipient}", params))
    # A forward whose source content was never identified is
    # honestly incomplete: the send step exists (bound to the
    # named source) but body-empty delivery stays gated.
    return caps, intent.body_kind == "forward"
