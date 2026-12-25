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
    + _NAME + r"(?:\s+(?-i:[A-Z])[\w.'-]*){0,2}|"
    r"[\u0900-\u097F]+)")
_FILE = r"[\w][\w ._-]*\.(?:txt|md|pdf|docx|xlsx|csv|pptx|log|json)"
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
    "सब", "सबको", "सभी", "सगळे", "सगळ्यांना",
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
    raw = (raw or "").strip(" .,;:")
    raw = re.sub(r"^(?:to|the)\s+", "", raw, flags=re.IGNORECASE) \
        if raw.lower() not in ("the group",) else raw
    return raw.strip(" .,;:")


def _validate(intent):
    """Recipient/body binding checks; returns intent or refuse."""
    who = intent.recipient.strip()
    low = who.lower()
    if not who and intent.kind != "draft":
        return _refuse("no recipient named", intent.channel)
    if who and (low in _BROADCAST or low.endswith(" everyone")):
        return _refuse("broadcast/ambiguous recipient",
                       intent.channel)
    if any(w in low for w in _FOLDER_WORDS):
        return None  # file operation, not a send: other lanes
    if re.search(r"\b(?:and|or)\b|,", who) and \
            not low.endswith(" group"):
        return _refuse("multiple/ambiguous recipients",
                       intent.channel)
    if who.startswith("@") and intent.app != "instagram":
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
            r"\b(?:and|then)\s+(?:email|message|dm|send)\s+"
            r"\w+\s+saying\b", intent.body, re.IGNORECASE):
        return _refuse("compound multi-send", intent.channel)
    if intent.body and re.search(
            r"\b(?:and|then)\s+(?:delete|remove|pay|call|open|"
            r"close|buy|book|order|download|upload|play|search|"
            r"turn\s+(?:on|off))\b", intent.body, re.IGNORECASE):
        # "saying hi and delete notes.txt" is either compound
        # work or body text; unquoted, it is not provably the
        # body, so neither half runs on a guess.  Quote it to
        # send it literally.
        return _refuse("compound send plus other work",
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
        if not re.search(r"\b(?:email|send|message|bhejo|"
                         r"pathav)\b[^.]*\bto\b", low) and not \
                re.match(r"open\s+(?:whatsapp|instagram|gmail|"
                         r"telegram)\s+and\s+(?:email|message|"
                         r"dm|send)\b", low):
            return None
        if re.match(r"(?:research|compare|explain|essay|"
                    r"tell me|find out|what\s|how\s|why\s|"
                    r"search|find|look|check|view|show|"
                    r"archive|delete|mute|block|type)\b", low):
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
    if re.search(r"\b(?:cc|bcc)\b", unq_low):
        if re.search(r"\b(?:email|send|message)\b", unq_low):
            return _refuse("cc/bcc not supported in this lane",
                           "email")
    _send_verb = r"(?:email|message|dm|text|send|bhejo|pathav)"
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
    if re.search(r"\b(?:sabko|saglyanna|saglyana|"
                 r"sarvanna)\b|सबको|सगळ्यांना", unq_low) \
            and re.search(r"\b" + _send_verb +
                          r"\b|संदेश|मेसेज", unq_low):
        return _refuse("broadcast/ambiguous recipient")
    if re.match(r"(?:signal|discord|slack|teams|snapchat)\s+"
                r"\S+\s+saying\b", unq_low):
        return _refuse("unknown messaging app")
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
        re.match(r"(?:write|likho|liha|prepare)\b[^.]*\b(?:email|"
                 r"message|mail)\b", low)) or bool(
        re.match(r"(?:likho|liha)\s+\S+\s+(?:ko|la|sathi)\b",
                 low)) or bool(re.search(
        r"\bsathi\s+(?:message|email|mail)\s+(?:liha|likho)\b",
        low))
    # Preview-first is draft-only: produce the exact content
    # for the user to see, send nothing.
    preview_marker = bool(re.search(
        r"\b(?:ask\s+me\s+first|show\s+me\s+(?:first|the\s+draft)|"
        r"preview\s+dikhao|pehle\s+dikhao|dikhao\s+pehle|"
        r"pooch\s+ke\s+bhejo)\b", unq_low))
    draft_marker = draft_marker or preview_marker
    no_send_marker = bool(re.search(
        r"\b(?:do\s+not|don't|dont|never)\s+(?:send|email|"
        r"message)\b|\b(?:bhejo|bhej|pathvu|pathav)\s+"
        r"(?:mat|nako)\b|\bmat\s+(?:bhejo|bhej)\b|"
        r"\blekin\s+bhejo\s+mat\b|\bpar\s+bhejo\s+mat\b|"
        r"\bpan\s+pathvu\s+nako\b|"
        r"\b(?:nako\s+pathvu|nahi\s+bhejna|nahin\s+bhejna|"
        r"send\s+nahi\s+karna|bhejna\s+nahi)\b|"
        r"मत\s+भेजो|भेजो\s+मत|पाठवू\s+नको|नको\s+पाठवू",
        unq_low))
    draft_then_send = bool(re.search(
        r"\b(?:then|and|phir|aur)\s+(?:send|bhej\w*|pathav)\s+"
        r"(?:it|that|do)?\s*$", unq_low)) and draft_marker
    defer_marker = bool(re.match(
        r"(?:schedule|remind)\b", low)) or bool(re.search(
        r"\b(?:baad\s+me(?:in)?|later\s+(?:bhej|send|email)|"
        r"kal\s+(?:bhej|pathav))", unq_low))

    # Strip instruction tails that are not body content.
    core = work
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
        r"\s+(?:lekin|par)\s+bhejo\s+mat\s*\.?$", "", core,
        flags=re.IGNORECASE)
    core = re.sub(
        r"\s+pan\s+pathvu\s+nako\s*\.?$", "", core,
        flags=re.IGNORECASE)
    core = re.sub(
        r"[,;]?\s*(?:ask\s+me\s+first|preview\s+dikhao\s+pehle|"
        r"pehle\s+dikhao|dikhao\s+pehle|nako\s+pathvu|"
        r"send\s+nahi\s+karna|(?:lekin\s+|par\s+|pan\s+)?"
        r"(?:bhejo\s+mat|pathvu\s+nako))\s*\.?$", "", core,
        flags=re.IGNORECASE)
    core = re.sub(
        r"\s+(?:लेकिन|पर)\s+भेजो\s+मत\s*\.?$", "", core)
    # "open whatsapp and message Priya..." -- the app is part
    # of the send binding, not a separate blind navigation.
    _open_app = re.match(
        r"^open\s+(whatsapp|instagram|gmail|telegram)\s+and\s+",
        core, re.IGNORECASE)
    forced_app = ""
    if _open_app:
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
        if re.match(r"(?:email|message|dm|send|reply|forward|"
                    r"schedule)\b", clow) and not any(
                w in clow for w in _FOLDER_WORDS):
            return _refuse("could not bind recipient/body")
        if re.search(r"\b(?:draft|write|compose|prepare)\s+"
                     r"(?:an?\s+)?(?:email|message|mail)\b",
                     clow):
            return _refuse("could not bind recipient/body")
        if re.search(r"\bforward\b", clow) and re.search(
                r"\b(?:message|email|mail|msg)\b", clow):
            # A forward whose source content is not identified
            # in a bindable shape is honestly absent, never a
            # generic send of the whole sentence.
            return _refuse(
                "forward source content not identified")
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

    # Trailing deferral outside a quoted body: "saying hi
    # later" defers; "saying 'hi later'" is literal content.
    if intent.body_kind == "exact" and intent.body and \
            not re.search(r"['\"‘“][^'\"’”]*['\"’”]\s*$", core):
        if re.search(r"\b(?:later|tomorrow|tonight|kal|udya|"
                     r"parso|baad\s+me(?:in)?|"
                     r"kal\s+(?:subah|shaam|raat))\s*\.?$",
                     intent.body, re.IGNORECASE) or (
                re.search(
                    r"\b(?:at\s+\d{1,2}(?::\d{2}\s*(?:am|pm)?|"
                    r"\s*(?:am|pm))|in\s+\d+\s+(?:minutes?|"
                    r"hours?|mins?)|after\s+(?:lunch|dinner|"
                    r"class|meeting|breakfast))\s*\.?$",
                    intent.body, re.IGNORECASE)
                and len(intent.body.split()) <= 4):
            if not draft_marker:
                return _refuse("deferred send", intent.channel)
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


def _channel_of(text_low, default="message"):
    if re.search(r"\b(?:email|e-mail|mail|gmail)\b", text_low):
        return "email"
    return default


def _app_of(text_low):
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
    m = re.search(
        r"^(?:draft|write|compose)\s+(?:an?\s+)?"
        r"(?:[\w-]+\s+)?(email|message|mail)\s+"
        r"(?:from|based on|using)\s+("
        + _FILE + r")"
        r"(?:\s+to\s+(" + _RECIP + r"))?\s*\.?$",
        core2, re.IGNORECASE)
    if m:
        return make(_channel_of(m.group(1).lower()),
                    m.group(3) or "", body_kind="source",
                    source=m.group(2).strip(),
                    topic=f"draft from {m.group(2).strip()}")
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
    if re.search(r"\battach", clow2):
        _ext = r"(?:txt|md|pdf|docx|xlsx|csv|pptx|log|json|png|jpg)"
        _att = r"(?:/[\w._-]+)+|[\w][\w_-]*\." + _ext
        # Exact attachment list: "with A and B attached" is
        # two files, never one file named "A and B" and never
        # B swallowed into the body.
        multi = re.search(
            r"\bwith\s+(" + _att + r")\s+and\s+(" + _att +
            r")\s+attached\s*\.?$", core2, re.IGNORECASE)
        file_m = multi or re.search(
            r"\bwith\s+(" + _att + r")\s+attached\b",
            core2, re.IGNORECASE) or re.search(
            r"[,;]?\s*(?:also\s+)?attach\s+(" + _att +
            r")\s*\.?$", core2, re.IGNORECASE) or re.search(
            r"^attach\s+(" + _att + r")\b",
            core2, re.IGNORECASE) or re.search(
            r"(" + _att + r")", core2, re.IGNORECASE)
        if not file_m:
            return _refuse("attachment named but no file given",
                           _channel_of(clow2))
        atts = tuple(g.strip() for g in file_m.groups() if g)
        # Remove only the attachment clause, never body words:
        # "saying see attached with report.pdf attached" keeps
        # the exact body "see attached".
        rest = core2[:file_m.start()] + core2[file_m.end():]
        rest = re.sub(r"\s+with\s*$", "", rest,
                      flags=re.IGNORECASE)
        rest = re.sub(r"[,;]?\s*(?:also\s+)?attach\s*$", "",
                      rest, flags=re.IGNORECASE)
        rest = re.sub(r"^(?:attach\s+)?and\s+", "", rest,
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
        r"^(?:send|forward|email)\s+(" + _FILE + r")\s+and\s+("
        + _FILE + r")\s+to\s+(" + _RECIP + r")\s*\.?$",
        core2, re.IGNORECASE)
    if m:
        return make(_channel_of(clow2), m.group(3), body="",
                    body_kind="exact",
                    attachments=(m.group(1).strip(),
                                 m.group(2).strip()))
    m = re.match(
        r"^(?:send|forward|email)\s+(" + _FILE + r")\s+to\s+("
        + _RECIP + r")\s*\.?$", core2, re.IGNORECASE)
    if m:
        if any(w in m.group(2).lower() for w in _FOLDER_WORDS):
            return None
        return make(_channel_of(clow2), m.group(2), body="",
                    body_kind="exact",
                    attachments=(m.group(1).strip(),))
    m = re.match(
        r"^forward\s+(?:the\s+)?(.+?)\s+(email|message|mail)"
        r"\s+to\s+(" + _RECIP + r")\s*\.?$",
        core2, re.IGNORECASE)
    if m:
        return make(_channel_of(m.group(2).lower()), m.group(3),
                    body_kind="forward", topic=m.group(1).strip())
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
    if re.match(r"^reply\b", clow):
        return _refuse("reply target not identified",
                       _channel_of(clow, "email"))

    # --- recipient-first Hinglish / Marathi / Devanagari ----
    m = re.match(
        r"^(\S+)\s+(?:ko|la)\s+(email|message|mail|sandesh)?\s*"
        r"(?:bhejo|bhej\s+do|bhej|pathav|karo|kar\s+do|bolo)"
        r"\s*:?\s*(.*)$", core, re.IGNORECASE | re.DOTALL)
    if not m:
        m = re.match(
            r"^(\S+)\s*(?:को|ला)\s*"
            r"(ईमेल|संदेश|मेल|मेसेज|मैसेज)?\s*"
            r"(?:भेजो|पाठव|करो)\s*:?\s*(.*)$", core, re.DOTALL)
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
    # App-first exact shape: "whatsapp Priya saying hi".
    m = re.match(
        r"^(whatsapp|instagram|telegram|gmail)\s+("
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

    # --- draft/write/compose an email|message ---------------
    m = re.match(
        r"^(?:draft|write|compose|prepare)\s+(?:an?\s+)?"
        r"(?:(?:whatsapp|instagram|gmail|telegram)\s+)?"
        r"(email|message|mail)\s+(?:(?:to|for)\s+)?("
        + _RECIP + r")"
        r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
        r"(?:\s+(?:saying|:)\s*(.+?)|\s+about\s+(.+?)|"
        r"\s+regarding\s+(.+?))?\s*\.?$",
        core, re.IGNORECASE | re.DOTALL)
    if m:
        body = _unquote((m.group(3) or "").strip())
        topic = (m.group(4) or m.group(5) or "").strip()
        if body:
            return make(_channel_of(m.group(1).lower()),
                        m.group(2), body=body, body_kind="exact")
        return make(_channel_of(m.group(1).lower()), m.group(2),
                    body_kind="topic",
                    topic=topic or "the requested draft")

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
        r"^(?:send\s+(?:an?\s+)?)?(email|message|dm|text|mail)"
        r"\s+(?:to\s+)?(.+)$", core, re.IGNORECASE | re.DOTALL)
    if not m:
        m2 = re.match(
            r"^send\s+(?:an?\s+)?(email|message|mail)\s+to\s+"
            r"(.+)$", core, re.IGNORECASE | re.DOTALL)
        m = m2
    if m:
        channel = _channel_of(m.group(1).lower())
        rest = m.group(2).strip()
        # Named group: "the Family group saying ..."
        gm = re.match(
            r"^(?:the\s+)?((?-i:[A-Z])[\w.'-]*"
            r"(?:\s+(?-i:[A-Z])[\w.'-]*)?)"
            r"\s+group\s+(?:saying|:)\s*(.+)$", rest, re.DOTALL)
        if gm:
            return make(channel, f"{gm.group(1)} group",
                        body=_unquote(gm.group(2).strip()),
                        body_kind="exact")
        if re.match(r"^(?:the\s+)?group\b", rest, re.IGNORECASE):
            return _refuse("group without explicit identity",
                           channel)
        _on_app = re.match(
            r"^" + _RECIP + r"\s+on\s+(\w+)\s+"
            r"(?:saying|:)", rest, re.IGNORECASE)
        if _on_app and _on_app.group(1).lower() not in _APPS:
            # "on signal saying hi": the app word is identity,
            # never body text, and this lane cannot operate it.
            return _refuse("unknown messaging app", channel)
        # Recipient then saying/colon/about/on-app.
        rm = re.match(
            r"^(" + _RECIP + r")"
            r"(?:\s+on\s+(?:whatsapp|instagram|gmail|telegram))?"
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
