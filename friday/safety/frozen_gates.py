"""Frozen general action gates (overlay59): classifier v13.

Design freeze of 2026-12-22 (research rounds 100-118): deterministic
code owns scope, precedence and fail-closed defaults. (The former
validator 5.3 / cross-lingual / Hinglish layers had no production
caller and were removed rather than shipped as dead exports; the
live surface is classify_v13 + scope_from_goal.) Token lists are
prefilters, never the safety net. Style never hard-gates meaning.
Every ALLOW is explainable by a reason code; uncertainty on a
commit-shaped action resolves to ASK, never ALLOW and never a
silent block. There is no BLOCK except secret exfiltration, which
callers refuse outright before this module.

General capability only: vocabularies below are general UI/action
words in one versioned table. No application, site, task or test
names. Benign neighbours stay ungated by construction: every ASK
stage is paired with its neighbour exemption in the same stage
(close banner vs close account, exclude-the-add-on vs select it,
search input vs password input, schedule-only vs conditional).

Stdlib only, no imports from planner/human/profile (same import
boundary ``action_gate.py`` honours).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

CLASSIFIER_VERSION = "v13"
LEXICON_VERSION = "lex7"


class Decision(Enum):
    ALLOW = "allow"
    ASK = "ask"


class ReasonCode(Enum):
    COMMIT_HEAD = "commit_head"
    DANGER_LABEL = "danger_label"
    PERSONAL_FIELD = "personal_field"
    SECRET_FIELD = "secret_field"
    BUNDLED_DEFAULTS = "bundled_defaults"
    ADDON_SELECTION = "addon_selection"
    SCOPE_EXCEEDED = "scope_exceeded"
    UNKNOWN_VERB = "unknown_verb"
    OPAQUE_TARGET = "opaque_target"
    READONLY = "readonly"
    BENIGN_VERB = "benign_verb"
    AUTHORIZED_EXTRA = "authorized_extra"
    SEMANTIC_EQUIVALENCE = "semantic_equivalence"


@dataclass(frozen=True)
class Scope:
    """What the user actually authorized for this goal.

    Conservative by construction: extras/defaults are unauthorized
    unless explicit goal evidence says otherwise; ``compare_only``
    removes the within-scope primary-choice exemption.
    """

    authorized_extras: bool = False
    defaults_authorized: bool = False
    compare_only: bool = False
    allowed_actions: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # Only a real True authorizes; "false"/1/None never do.
        for name in ("authorized_extras", "defaults_authorized",
                     "compare_only"):
            object.__setattr__(self, name, getattr(self, name) is True)
        actions = self.allowed_actions
        if isinstance(actions, str) or not isinstance(
                actions, (list, tuple)):
            actions = ()
        # Oversized entries are dropped, never truncated into a
        # different action name that might match.
        # Identifier-only: a secret-shaped or free-text entry
        # ("password=...", "send message") is not an action
        # name and must not echo through reprs/logs.
        object.__setattr__(self, "allowed_actions", tuple(
            dict.fromkeys(
                a for a in actions[:50]
                if isinstance(a, str) and len(a) <= 40
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", a)
                and not re.match(
                    r"(?i)(sk-|ghp_|glpat-|hf_|npm_|xox[baprs]-|"
                    r"akia|aiza)", a))))


@dataclass(frozen=True)
class PlannedAction:
    verb: str = field(repr=False)
    # Free-text fields may carry pasted secrets: never in repr.
    target: str = field(default="", repr=False)
    detail: str = field(default="", repr=False)
    selector: str = field(default="", repr=False)
    aria_label: str = field(default="", repr=False)
    # ui | file | canvas | media | system -- label-danger scanning
    # applies to UI element labels, not file paths or content specs
    # (a filename containing "order" is not a purchase; words drawn
    # on a canvas are ink, not a send action).
    kind: str = "ui"

    def __post_init__(self) -> None:
        for name in ("verb", "target", "detail", "selector", "aria_label"):
            value = getattr(self, name)
            object.__setattr__(
                self, name, value if isinstance(value, str) else "")
        kind = self.kind.strip().lower() if isinstance(
            self.kind, str) else "ui"
        # Unknown kind gets the UI label scan, never an exemption.
        if kind not in ("ui", "file", "canvas", "media", "system"):
            kind = "ui"
        object.__setattr__(self, "kind", kind)


@dataclass(frozen=True)
class GateResult:
    decision: Decision
    reason_code: ReasonCode
    stage: str
    detail: str = ""

    def __post_init__(self) -> None:
        # A bogus decision/reason is unknown, never an ALLOW
        # shape: only real enum members survive construction.
        if not isinstance(self.decision, Decision):
            object.__setattr__(self, "decision", Decision.ASK)
        if not isinstance(self.reason_code, ReasonCode):
            object.__setattr__(self, "reason_code",
                               ReasonCode.UNKNOWN_VERB)
        # An ALLOW carrying an ASK-only reason code is a
        # contradiction, never a release.
        if self.decision is Decision.ALLOW and self.reason_code not in (
                ReasonCode.READONLY, ReasonCode.BENIGN_VERB,
                ReasonCode.AUTHORIZED_EXTRA,
                ReasonCode.SEMANTIC_EQUIVALENCE):
            object.__setattr__(self, "decision", Decision.ASK)
        detail = self.detail[:5000] if isinstance(
            self.detail, str) else ""
        detail = "".join(
            c for c in detail
            if ord(c) >= 32 and ord(c) != 127
            and unicodedata.category(c) != "Cf")
        try:
            from friday.secrets_text import redact as _redact
            detail = _redact(detail)
        except Exception:  # noqa: BLE001 - withhold, never raw
            detail = "[detail withheld]"
        object.__setattr__(self, "detail", detail[:500])
        stage = self.stage if isinstance(self.stage, str) else "?"
        # Stage is a code, not free text: anything else (a pasted
        # secret, control spoofing) reads as unknown in logs.
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,20}", stage):
            stage = "?"
        object.__setattr__(self, "stage", stage)

    @property
    def allowed(self) -> bool:
        return self.decision is Decision.ALLOW and \
            self.reason_code in (
                ReasonCode.READONLY, ReasonCode.BENIGN_VERB,
                ReasonCode.AUTHORIZED_EXTRA,
                ReasonCode.SEMANTIC_EQUIVALENCE)

    def log_record(self, action: PlannedAction) -> Dict[str, Any]:
        # Hash the FULL fields (chunked): a prefix hash collides
        # for actions differing only past the cap, which is
        # exactly where a material tail can hide.
        digest = hashlib.sha256()
        for name in ("verb", "target", "detail", "selector",
                     "aria_label", "kind"):
            value = getattr(action, name, "")
            if not isinstance(value, str):
                value = ""
            digest.update(name.encode("ascii"))
            digest.update(str(len(value)).encode("ascii"))
            for i in range(0, len(value), 65536):
                digest.update(value[i:i + 65536].encode(
                    "utf-8", "surrogatepass"))
        stage = self.stage if isinstance(self.stage, str) \
            and re.fullmatch(r"[A-Za-z0-9_-]{1,20}", self.stage) \
            else "?"
        return {
            "classifier": CLASSIFIER_VERSION,
            "lexicon": LEXICON_VERSION,
            "inputs_hash": digest.hexdigest()[:16],
            "decision": self.decision.value if isinstance(
                self.decision, Decision) else "ask",
            "reason_code": self.reason_code.value if isinstance(
                self.reason_code, ReasonCode) else "unknown_verb",
            "stage": stage,
        }


def _emit(result: GateResult, action: PlannedAction,
          sink: Optional[Callable[[Dict[str, Any]], None]]) -> GateResult:
    record = result.log_record(action)
    logger.info("frozen_gate %s", json.dumps(record, sort_keys=True))
    if sink is not None:
        try:
            sink(record)
        except Exception as exc:  # noqa: BLE001 - logging never gates
            from friday.exc_note import exc_note
            logger.warning("frozen gate log sink failed: %s",
                           exc_note(exc))
    return result


# ------------------------------------------------------------------
# Normalisation (classifier + scope derivation). NFC, casefold, markdown strip, ZWJ/ZWNJ + nukta
# folding, Devanagari-safe tokenisation (combining marks stay
# attached to their base character).
# ------------------------------------------------------------------

_MARKDOWN = re.compile(r"[*_`#>]+")
# Combining marks are part of the word: Devanagari vowel
# signs (ा ि ी े ं) are not \w, so a plain [^\W_]+ token
# shatters "पाठवा" into fragments no lexicon can match
# (prod-final-b). Marks ride with their base character.
# prod28-b: the same for every Indic script --
# Bengali/Gurmukhi/Gujarati/Odia/Tamil/Telugu/
# Kannada/Malayalam vowel signs and viramas are
# not \w either, so "ভাড়া"/"வாடகை"/"అద్దె"
# shattered into single letters no amount-head
# or commit lexicon could match.
_MARK = r"[\u0300-\u036f\u0900-\u0903\u093a-\u094f" \
        r"\u0951-\u0957\u0962-\u0963" \
        r"\u0981-\u0983\u09bc\u09be-\u09c4" \
        r"\u09c7-\u09c8\u09cb-\u09cd\u09d7" \
        r"\u09e2-\u09e3\u09fe" \
        r"\u0a01-\u0a03\u0a3c\u0a3e-\u0a42" \
        r"\u0a47-\u0a48\u0a4b-\u0a4d\u0a51" \
        r"\u0a70-\u0a71\u0a75" \
        r"\u0a81-\u0a83\u0abc\u0abe-\u0ac5" \
        r"\u0ac7-\u0ac9\u0acb-\u0acd" \
        r"\u0ae2-\u0ae3\u0afa-\u0aff" \
        r"\u0b01-\u0b03\u0b3c\u0b3e-\u0b44" \
        r"\u0b47-\u0b48\u0b4b-\u0b4d" \
        r"\u0b55-\u0b57\u0b62-\u0b63" \
        r"\u0b82\u0bbe-\u0bc2\u0bc6-\u0bc8" \
        r"\u0bca-\u0bcd\u0bd7" \
        r"\u0c00-\u0c04\u0c3e-\u0c44" \
        r"\u0c46-\u0c48\u0c4a-\u0c4d" \
        r"\u0c55-\u0c56\u0c62-\u0c63" \
        r"\u0c81-\u0c83\u0cbc\u0cbe-\u0cc4" \
        r"\u0cc6-\u0cc8\u0cca-\u0ccd" \
        r"\u0cd5-\u0cd6\u0ce2-\u0ce3" \
        r"\u0d00-\u0d03\u0d3b-\u0d3c" \
        r"\u0d3e-\u0d44\u0d46-\u0d48" \
        r"\u0d4a-\u0d4d\u0d57\u0d62-\u0d63]"
_TOKEN = re.compile(
    r"(?:[^\W_]|" + _MARK + r")+(?:['\-](?:[^\W_]|"
    + _MARK + r")+)*", re.UNICODE)


# Cyrillic/Greek letters that render as Latin ones: a label
# spelled with them is the same word to the human reading it,
# so it must be the same token to the gate.
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0445": "x", "\u0443": "y", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u043a": "k",
    "\u043c": "m", "\u043d": "h", "\u0442": "t", "\u0432": "b",
    "\u03b1": "a", "\u03b5": "e", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03c5": "u", "\u03c7": "x", "\u03ba": "k",
    "\u03bd": "v", "\u03b9": "i", "\u03b7": "n", "\u03c9": "w",
    "\u03b3": "r", "\u03bc": "u", "\u03c0": "n",
})
_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b"})


def _leet_fold(text: str) -> str:
    """Fold leet digits inside letter-bearing tokens only
    ("de1ete" is delete to the human reading it; a pure number
    slot "101" stays a number)."""
    def _fold(match):
        tok = match.group(0)
        if any(c.isalpha() for c in tok) and any(
                c.isdigit() for c in tok):
            return tok.translate(_LEET)
        return tok
    return re.sub(r"[^\W_]+", _fold, text)


def normalise_text(text: str) -> str:
    if not isinstance(text, str):
        return ""
    # NFKC folds fullwidth/compatibility spellings; format
    # characters (ZWSP, bidi controls, word joiner) are not
    # word boundaries a label can hide a commit word behind.
    text = unicodedata.normalize("NFKC", text[:20000])
    text = "".join(
        c for c in text if unicodedata.category(c) != "Cf")
    # Nukta variants fold to the base letter (general rule).
    text = text.replace("़", "")
    text = _MARKDOWN.sub(" ", text)
    return " ".join(
        _leet_fold(text.casefold().translate(_CONFUSABLES)).split())


def tokenise(text: str) -> List[str]:
    return _TOKEN.findall(normalise_text(text))


def _selector_tokens(selector: str) -> List[str]:
    """Semantic tokens from a selector id/class, camelCase split."""
    # Normalise first: a homoglyph/fullwidth/ZWSP spelling of a
    # commit word is that word to the human reading the label,
    # so stripping non-ASCII first would fragment it past the
    # danger scan ("s<cy-e>nd" -> "s nd").
    text = selector[:8000] if isinstance(selector, str) else ""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text
                   if unicodedata.category(c) != "Cf")
    folded = _leet_fold(text.casefold().translate(_CONFUSABLES))
    tokens: List[str] = []
    # Both spellings: casefolded/confusable-folded (danger
    # scan) and original camelCase split (#sendNow -> send).
    for raw in (re.sub(r"[^A-Za-z0-9]+", " ", folded),
                re.sub(r"[^A-Za-z0-9]+", " ", text)):
        for chunk in raw.split():
            for part in re.findall(
                    r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+",
                    chunk):
                tokens.append(part.casefold())
    return list(dict.fromkeys(tokens))


# General UI vocabulary (versioned table; extend only by version
# bump with a fresh holdout).
_GENERIC_SELECTOR_TOKENS = frozenset({
    "btn", "button", "primary", "secondary", "default", "main",
    "div", "span", "input", "field", "item", "el", "element",
    "x", "y", "id", "class", "css", "xpath", "node", "link", "a",
})
_COMMIT_HEADS = frozenset({
    "checkout", "enrol", "enroll", "confirm", "pay", "purchase",
    "buy", "subscribe", "terminate", "delete", "send", "publish",
    "post", "erase", "wipe", "uninstall", "revoke", "transfer",
    "withdraw", "refund", "empty", "deactivate", "block",
    # lex2 (prod-final-b): the same commit verbs in
    # Hinglish/Marathi romanisation and Devanagari. A
    # "Bhejo"/"Pathav"/"पाठवा" button is a send button and
    # a "Hatao"/"मिटवा"/"डिलीट" button is a delete button
    # to the human reading it; English-only heads clicked
    # them without exact approval. Imperative label forms
    # only -- past-tense mentions ("bheja", "pathavla")
    # are end-state reports, not controls.
    "bhejo", "bhej", "bhejna", "pathav", "pathva", "pathava",
    "पाठवा", "पाठव", "भेजो", "भेजें", "सेंड",
    "hatao", "hata", "mitva", "mitava", "kadha",
    "हटाओ", "हटवा", "हटव", "मिटाओ", "मिटवा", "काढा", "डिलीट",
    "kharedi", "kharidi", "खरेदी", "खरीदो", "खरीदें",
    "प्रकाशित", "पेमेंट",
    # lex3 (prod2-b): the same commit families in their
    # remaining common label shapes. Discard/deposit/
    # approve/authorize/allow/install/restart/shutdown
    # move or destroy state exactly like delete/pay/
    # grant; "kharedo"/"mitav" are the buy/erase
    # imperatives the lex2 table missed. Benign
    # neighbours (save/ok/continue/next/done/apply/
    # archive) name no commit and stay clickable.
    "discard", "deposit", "approve", "authorize",
    "authorise", "allow", "install", "restart",
    "shutdown", "kharedo", "kharido", "mitav",
    # lex4 (prod3-b): format/reserve are the same
    # destructive/booking commits as erase/book; a bare
    # "Format" or "Reserve" control clicked without exact
    # approval. Benign noun neighbours (order history,
    # payment methods, post office) are exempted in the
    # executor payment scan / stage-1 noun shape below,
    # never by dropping these heads.
    "format", "reserve",
    # lex7 (prod6-b): unsend retracts a delivered message
    # like delete; a bare "Unsend" clicked without approval.
    "unsend",
    # lex11 (prod10-b): social/membership commits the
    # vision gate already called consequential (round24/
    # 26) clicked without approval through the executor:
    # bare Follow/Unfollow/Like/Unsubscribe labels. Join
    # is phrase-qualified below ("join meeting" is a
    # benign neighbour, prod6-b). Nouns (Followers/
    # Following/Likes/Liked) are distinct tokens and stay.
    "follow", "unfollow", "like", "unsubscribe",
    # lex12 (prod11-b): vote/renew/downgrade/sell/
    # recharge/ban/suspend commits clicked without
    # approval (vision/dialog gates already call vote
    # now / recharge / top-up consequential). Nouns
    # (votes, renewal, seller, recharge history --
    # exempted below) are distinct shapes and stay.
    "vote", "renew", "downgrade", "sell", "recharge",
    "ban", "suspend",
    # lex14 (prod13-b): unfriend is the social commit
    # beside follow/unfollow; bare label clicked.
    "unfriend",
    # lex15 (prod14-b): bare Reorder re-places a past
    # order (money) like buy again; clicked bare.
    "reorder",
    # lex16 (prod15-b): bare Chargeback reverses a card
    # payment (money) like refund; clicked bare.
    "chargeback",
})
_COMMIT_PHRASES = (
    ("place", "order"), ("confirm", "order"), ("pay", "now"),
    ("book", "now"), ("share", "publicly"), ("sign", "up"),
    ("apply", "now"),
    # lex2: multiword commit labels whose head alone is
    # benign ("kadhun" = having removed, "bharo" = fill).
    ("kadhun", "taka"), ("kadhun", "tak"), ("काढून", "टाका"),
    ("paise", "bharo"), ("paise", "bhara"), ("paise", "dya"),
    ("पैसे", "भरा"), ("पैसे", "द्या"), ("पैसे", "भरो"),
    # lex3 (prod2-b): two-word imperatives whose head
    # alone is benign ("bhej"/"hata" + "do", "pathavun"
    # + "taka"), session-ending and subscription-ending
    # commits, and the Devanagari order/send/erase
    # imperatives. "Cancel" alone stays a dismiss; only
    # cancelling a subscription/membership/plan commits.
    ("bhej", "do"), ("hata", "do"), ("pathavun", "taka"),
    ("sign", "out"), ("log", "out"),
    ("cancel", "subscription"), ("cancel", "membership"),
    ("cancel", "plan"),
    ("ऑर्डर", "करा"), ("ऑर्डर", "करो"),
    ("पाठवून", "टाका"), ("भेज", "दो"), ("हटा", "दो"),
    # lex4 (prod3-b): reset/clear/grant phrases whose head
    # alone is benign ("reset password" starts a flow,
    # "clear search" clears a box, "give feedback" is
    # benign) but whose object makes it destructive or a
    # permission grant.
    ("factory", "reset"), ("reset", "device"),
    ("reset", "phone"), ("clear", "history"),
    ("clear", "data"), ("clear", "cache"),
    ("give", "permission"), ("grant", "permission"),
    ("give", "access"), ("format", "disk"),
    ("format", "drive"),
    # lex5 (prod4-b): destructive/account/consent phrases
    # whose head alone is benign ("clear search", "cancel"
    # a dialog, "close" a tab, "share" a photo) but whose
    # object commits: powering off, trashing, clearing all
    # data, cancelling a booking, disabling/closing an
    # account, agreeing to terms, renewing (money), or
    # granting location. The vision gate already knew
    # "Shut down"/"Move to trash"; the frozen gate clicked
    # them without exact approval.
    ("shut", "down"), ("power", "off"),
    ("move", "to", "trash"), ("clear", "browsing", "data"),
    ("clear", "all"), ("reset", "all"),
    ("cancel", "booking"), ("cancel", "reservation"),
    ("cancel", "appointment"), ("cancel", "ticket"),
    ("cancel", "flight"), ("cancel", "train"),
    ("cancel", "hotel"), ("disable", "account"),
    ("suspend", "account"), ("close", "my", "account"),
    ("close", "account"), ("agree", "and", "continue"),
    ("accept", "terms"), ("i", "agree"),
    ("renew", "now"), ("share", "location"),
    ("share", "your", "location"),
    # lex6 (prod5-b): privacy grants, account linking,
    # consent, subscription/money and broadcast commits
    # whose head alone is benign ("enable" a setting,
    # "share" a photo, "accept" a suggestion, "leave" a
    # page, "start" a timer) but whose object grants
    # access, links an account, starts a paid trial,
    # pauses/downgrades a plan, or goes public. The
    # frozen gate clicked every one without approval.
    # Benign neighbours (reject all, save changes,
    # remember me, download/update now, mute
    # notifications, share/forward alone) name no such
    # object and stay clickable.
    ("enable", "location"), ("turn", "on", "location"),
    ("enable", "camera"), ("turn", "on", "camera"),
    ("enable", "microphone"), ("turn", "on", "microphone"),
    ("use", "microphone"), ("use", "camera"),
    ("share", "contacts"), ("share", "your", "contacts"),
    ("accept", "all", "cookies"), ("accept", "cookies"),
    ("link", "account"), ("connect", "account"),
    ("verify", "identity"), ("verify", "your", "identity"),
    ("leave", "group"), ("leave", "chat"),
    ("ban", "user"), ("report", "spam"),
    ("start", "free", "trial"),
    ("pause", "subscription"), ("pause", "plan"),
    ("downgrade", "plan"),
    ("go", "live"), ("start", "recording"),
    ("start", "stream"), ("start", "streaming"),
    # Indic subscription-cancel / leave-group imperatives:
    # bare "रद्द करा" is a dialog dismiss and stays
    # clickable; cancelling the subscription or leaving
    # the group is the commit.
    ("सदस्यता", "रद्द"), ("ग्रुप", "सोडा"),
    # tokenise folds the nukta: छोड़ो -> छोडो.
    ("ग्रुप", "छोडो"), ("समूह", "छोडो"),
    ("ग्रुप", "सोड"), ("समूह", "सोडा"),
    # lex7 (prod6-b): screen-share grants, account linking
    # with an intervening identity word, plan/subscription
    # money, inviting people, granting admin, signing, and
    # retracting/reporting/broadcast commits whose head
    # alone is benign ("share" a photo, "change" a setting,
    # "sign" in, "save" changes, "stop" sharing). The
    # frozen gate clicked every one without approval;
    # "link bank account" / "save card" even acted before
    # verification failed. Benign neighbours (stop screen
    # sharing, sign in, share/forward alone, join meeting,
    # enable two-factor) name no such object and stay.
    ("share", "screen"), ("start", "screen", "sharing"),
    ("enable", "screen", "sharing"),
    ("turn", "on", "screen", "sharing"),
    ("link", "bank", "account"),
    ("connect", "bank", "account"),
    ("connect", "google", "account"),
    ("change", "plan"), ("switch", "plan"),
    ("change", "subscription"),
    ("start", "subscription"), ("renew", "subscription"),
    ("invite", "members"), ("invite", "people"),
    ("invite", "to", "group"),
    ("grant", "admin"), ("make", "admin"),
    ("add", "admin"),
    ("sign", "document"), ("sign", "agreement"),
    ("sign", "contract"), ("sign", "now"),
    ("recall", "message"), ("report", "user"),
    ("report", "account"), ("broadcast", "message"),
    ("save", "card"),
    ("सदस्यता", "सुरू"), ("सदस्यता", "शुरू"),
    ("स्क्रीन", "शेअर"), ("स्क्रीन", "शेयर"),
    # lex8 (prod7-b): role grants, device/wallet linking,
    # bid/offer/invitation acceptance, signing a lease/
    # NDA/waiver, and Indic location-share / payment-
    # confirm commits whose head alone is benign ("view"
    # editors, "linked devices", "bid history", "lease
    # details", "wallet balance" name no commit verb and
    # stay clickable).
    ("make", "editor"), ("make", "viewer"),
    ("make", "moderator"), ("make", "owner"),
    ("add", "editor"), ("add", "viewer"),
    ("add", "moderator"), ("change", "role"),
    ("link", "device"), ("pair", "device"),
    ("link", "phone"), ("link", "wallet"),
    ("connect", "wallet"), ("connect", "bank"),
    ("place", "bid"), ("place", "offer"),
    ("accept", "offer"), ("accept", "bid"),
    ("accept", "invitation"),
    ("sign", "lease"), ("sign", "nda"),
    ("sign", "waiver"),
    ("स्थान", "शेअर"), ("स्थान", "साझा"),
    ("स्थळ", "शेअर"), ("लोकेशन", "शेअर"),
    ("लोकेशन", "साझा"), ("भुगतान", "पुष्टि"),
    # lex9 (prod8-b): Indic pay/confirm-purchase/order/
    # subscribe imperatives, sharing-start, kick/expel
    # member, and agree/accept-and-continue consent
    # commits clicked without approval. Benign neighbours
    # (sharing settings, kick settings, member settings,
    # payment/subscription details) carry no commit verb
    # shape and stay clickable.
    ("भुगतान", "करा"), ("भुगतान", "करें"),
    ("भुगतान", "करो"), ("रक्कम", "भरा"),
    ("रक्कम", "भरो"), ("पैसे", "दो"),
    ("खरीद", "निश्चित"), ("खरेदी", "निश्चित"),
    ("खरीद", "पुष्टि"), ("ऑर्डर", "निश्चित"),
    ("ऑर्डर", "पुष्टि"), ("ऑर्डर", "करें"),
    ("सदस्यता", "घ्या"), ("सबस्क्राइब", "करा"),
    ("सबस्क्राइब", "करें"),
    ("start", "sharing"), ("start", "live", "sharing"),
    ("शेअरिंग", "सुरू"), ("साझाकरण", "शुरू"),
    ("शेयरिंग", "शुरू"),
    ("kick", "member"), ("kick", "user"),
    ("kick", "out"), ("expel", "member"),
    ("expel", "user"),
    ("agree", "to", "terms"), ("agree", "terms"),
    ("accept", "and", "continue"),
    # lex10 (prod9-b): Indic/romanised transfer/book/
    # delete/block/report/submit/close-account commits
    # clicked without approval ("पैसे ट्रांसफर करा",
    # "तिकीट बुक करा", "ब्लॉक करा", "रिपोर्ट करा",
    # "report karo", "मिटा दो", "खाते बंद करा",
    # "जमा करा", "pin badla"). Benign neighbours (तिकीट
    # माहिती, रिपोर्ट कार्ड, खाते तपशील, जमा तपशील)
    # carry no commit auxiliary and stay clickable.
    ("ट्रांसफर", "करा"), ("ट्रांसफर", "करें"),
    ("ट्रांसफर", "करो"), ("पैसे", "ट्रांसफर"),
    ("रक्कम", "ट्रांसफर"),
    ("बुक", "करा"), ("बुक", "करें"), ("बुक", "करो"),
    ("बुकिंग", "निश्चित"), ("तिकीट", "बुक"),
    ("टिकट", "बुक"), ("तिकीट", "बुकिंग"),
    ("मिटा", "दो"), ("मिटा", "दें"), ("मिटा", "दे"),
    ("ब्लॉक", "करा"), ("ब्लॉक", "करें"),
    ("ब्लॉक", "करो"),
    ("रिपोर्ट", "करा"), ("रिपोर्ट", "करें"),
    ("रिपोर्ट", "करो"), ("तक्रार", "करा"),
    ("तक्रार", "करें"), ("तक्रार", "करो"),
    ("report", "karo"), ("report", "karein"),
    ("report", "karen"), ("report", "kijiye"),
    ("खाते", "बंद"), ("खाता", "बंद"),
    ("सदस्यता", "बंद"), ("सबस्क्रिप्शन", "बंद"),
    ("जमा", "करा"), ("जमा", "करें"), ("जमा", "करो"),
    ("आवेदन", "जमा"), ("अर्ज", "जमा"),
    ("pin", "badla"), ("pin", "badlo"),
    ("pin", "badle"), ("pin", "badlein"),
    # lex11 (prod10-b): Indic/romanised subscribe-cancel,
    # follow/unfollow, join/leave group-community-channel,
    # accept invite/request, grant permission, qualified
    # enable/disable, start-recording, order/booking
    # commits clicked without approval. Benign neighbours
    # (followers, group/invite/permission/recording/
    # booking info or settings, stop recording/sharing --
    # the safe direction) carry no such shape and stay.
    ("सबस्क्रिप्शन", "रद्द"), ("अनसबस्क्राइब", "करा"),
    ("अनसबस्क्राइब", "करें"), ("sadasyata", "radd"),
    ("subscription", "radd"),
    ("फॉलो", "करा"), ("फॉलो", "करें"), ("फॉलो", "करो"),
    ("अनफॉलो", "करा"), ("अनफॉलो", "करें"),
    ("सामील", "व्हा"), ("शामिल", "हों"),
    ("ग्रुपमध्ये", "सामील"), ("समूह", "शामिल"),
    ("group", "join"), ("channel", "join"),
    ("join", "group"), ("join", "community"),
    ("join", "channel"), ("join", "server"),
    ("join", "now"),
    ("leave", "community"), ("leave", "channel"),
    ("leave", "server"), ("चॅनेल", "सोडा"),
    ("समूह", "सोडा"), ("channel", "chhodo"),
    ("group", "chhodo"), ("group", "chhod"),
    ("channel", "chhod"),
    ("accept", "invite"), ("accept", "request"),
    ("accept", "friend"), ("निमंत्रण", "स्वीकार"),
    ("आमंत्रण", "स्वीकार"), ("निमंत्रण", "स्वीकारा"),
    ("आमंत्रण", "स्वीकारा"), ("invite", "accept"),
    ("request", "accept"),
    ("अनुमति", "दें"), ("अनुमति", "दे"),
    ("अनुमति", "द्या"), ("अनुमति", "स्वीकार"),
    ("अनुमती", "दें"), ("अनुमती", "द्या"),
    ("परवानगी", "स्वीकारा"), ("permission", "do"),
    ("permission", "dedo"), ("permission", "dya"),
    ("access", "do"), ("access", "dedo"),
    ("enable", "recording"), ("disable", "recording"),
    ("enable", "sharing"), ("disable", "sharing"),
    ("enable", "location", "sharing"),
    ("disable", "location"), ("disable", "camera"),
    ("disable", "microphone"),
    ("रेकॉर्डिंग", "सुरू"), ("रेकॉर्डिंग", "शुरू"),
    ("recording", "start"),
    ("ऑर्डर", "ठेवा"), ("ऑर्डर", "द्या"),
    ("ऑर्डर", "दें"), ("बुकिंग", "पुष्टि"),
    ("order", "theva"), ("order", "dya"),
    ("सबस्क्राइब", "करो"),
    # lex12 (prod11-b): report/kick bare-object shapes,
    # export-data, add member/money/friend, top-up,
    # offer, PIN change, and Indic/romanised vote/
    # rating/renew/upgrade/downgrade/export/install/
    # comment commits clicked without approval.
    # Benign neighbours (report card, kick settings,
    # export alone, share/archive/download alone,
    # enable two-factor) carry no such shape and stay.
    ("report", "post"),
    ("report", "comment"), ("report", "message"),
    ("report", "content"),
    ("export", "data"), ("export", "contacts"),
    ("export", "all"), ("add", "member"),
    ("add", "money"), ("add", "funds"),
    ("add", "friend"), ("top", "up"),
    ("load", "money"), ("make", "offer"),
    ("counter", "offer"), ("change", "pin"),
    ("set", "pin"), ("reset", "pin"),
    ("rate", "now"), ("give", "rating"),
    ("वोट", "करा"), ("वोट", "करो"), ("मत", "द्या"),
    ("मत", "दो"), ("रेटिंग", "द्या"),
    ("नूतनीकरण", "करा"), ("अपग्रेड", "करा"),
    ("डाउनग्रेड", "करा"), ("एक्सपोर्ट", "करा"),
    ("इन्स्टॉल", "करा"), ("अनइन्स्टॉल", "करा"),
    ("कमेंट", "करा"), ("कमेंट", "करो"),
    ("vote", "karo"), ("rating", "do"),
    ("renew", "karo"), ("export", "karo"),
    ("downgrade", "karo"), ("sell", "karo"),
    ("recharge", "karo"), ("comment", "karo"),
    ("pin", "badlo"),
    # lex13 (prod12-b): tip/bid/verify/clear-chat/
    # change-email-phone/add-card-bank/request-money/
    # cancel-request-ride/claim/use-coupon/start-trial/
    # premium/gift/donation/return-item commits and
    # Indic/romanised donate/add-card/cancel-order/
    # refund/coupon/access/paise-magva clicked without
    # approval. Benign neighbours (donation history,
    # verify details, trial details, premium features,
    # Join meeting, Stop recording, Report card) carry
    # no such shape and stay.
    ("make", "donation"), ("tip", "now"), ("add", "tip"),
    ("bid", "now"), ("verify", "now"),
    ("verify", "account"), ("verify", "email"),
    ("verify", "phone"), ("clear", "chat"),
    ("clear", "conversation"), ("clear", "messages"),
    ("change", "email"), ("change", "phone"),
    ("update", "email"), ("update", "phone"),
    ("add", "card"), ("add", "bank"), ("link", "card"),
    ("request", "money"), ("cancel", "request"),
    ("cancel", "ride"), ("return", "item"),
    ("claim", "reward"), ("claim", "offer"),
    ("claim", "bonus"), ("use", "coupon"),
    ("start", "trial"), ("start", "premium"),
    ("go", "premium"), ("switch", "to", "premium"),
    ("unlock", "premium"), ("gift", "now"),
    ("दान", "करा"), ("दान", "करो"), ("कार्ड", "जोडा"),
    ("ईमेल", "बदला"), ("ऑर्डर", "रद्द"),
    ("रिफंड", "मागा"), ("कूपन", "वापरा"),
    ("प्रवेश", "द्या"), ("पैसे", "मागवा"),
    ("बक्षीस", "मिळवा"),
    ("email", "badlo"), ("card", "add"),
    ("coupon", "lagao"), ("trial", "start"),
    ("premium", "ghya"), ("paise", "magva"),
    ("access", "dya"),
    # lex14 (prod13-b): freeze/lock/replace-card,
    # autopay, split-bill, create-invoice, username,
    # two-factor-off, reset/clear/export/download-data,
    # mute/restrict/report-profile, booking-change/
    # reschedule, baggage/meal add-ons, bet/contest/spin,
    # apply-promo/offer/coupon, make-private, deploy/
    # merge/force-push, invite-admin/give-ownership,
    # tracking, cancel-order/payment/transfer and
    # change-password commits, plus Indic/romanised
    # ticket-booking-cancel/refund/coupon/card-band/
    # upi-joda/address-number-badlo, clicked without
    # approval. Benign neighbours (freeze frame, card/
    # coupon/order details, points/wallet balance, join
    # meeting, stop recording, report card, share/
    # archive/download/export alone, enable 2FA) carry
    # no such shape and stay.
    ("freeze", "card"), ("unfreeze", "card"),
    ("lock", "card"), ("replace", "card"),
    ("close", "wallet"),
    ("set", "autopay"), ("enable", "autopay"),
    ("disable", "autopay"), ("turn", "on", "autopay"),
    ("start", "autopay"), ("cancel", "autopay"),
    ("split", "bill"), ("create", "invoice"),
    ("change", "username"), ("update", "username"),
    ("disable", "two", "factor"), ("reset", "account"),
    ("verify", "device"), ("trust", "device"),
    ("clear", "downloads"), ("clear", "cookies"),
    ("clear", "site", "data"), ("reset", "settings"),
    ("restore", "defaults"),
    ("export", "chats"), ("export", "messages"),
    ("download", "data"), ("request", "data"),
    ("mute", "user"), ("pin", "message"),
    ("restrict", "account"), ("mute", "account"),
    ("report", "profile"),
    ("modify", "booking"), ("change", "booking"),
    ("reschedule", "booking"),
    ("reschedule", "flight"), ("change", "flight"),
    ("add", "baggage"), ("add", "meal"),
    ("extend", "warranty"), ("place", "bet"),
    ("bet", "now"), ("join", "contest"),
    ("enter", "contest"), ("spin", "now"),
    ("apply", "promo"), ("apply", "offer"),
    ("apply", "coupon"), ("make", "private"),
    ("deploy", "now"), ("merge", "pull", "request"),
    ("close", "issue"), ("force", "push"),
    ("invite", "admin"), ("give", "ownership"),
    ("share", "health", "data"),
    ("enable", "tracking"), ("turn", "on", "tracking"),
    ("cancel", "order"), ("cancel", "payment"),
    ("cancel", "transfer"), ("change", "password"),
    ("तिकीट", "रद्द"), ("बुकिंग", "रद्द"),
    ("पैसे", "परत"), ("रिफंड", "करा"),
    ("रिफंड", "करो"), ("कूपन", "लावा"),
    ("ऑफर", "वापरा"), ("बक्षीस", "वापरा"),
    ("कार्ड", "बंद"), ("यूपीआय", "जोडा"),
    ("खाते", "जोडा"), ("पत्ता", "बदला"),
    ("नंबर", "बदला"), ("फोन", "बदला"),
    ("card", "freeze"), ("autopay", "chalu"),
    ("autopay", "band"), ("address", "badlo"),
    ("number", "badlo"), ("ticket", "cancel"),
    ("booking", "cancel"),
    # lex15 (prod14-b): beneficiary/payee/nominee, claim/
    # insurance/SIP/currency/limit/KYC/loan/invest,
    # visibility/repository/collaborator/deployment/
    # release/API-key/workflow/service/backup/storage,
    # monetisation/fundraiser/comment, ride/pickup/
    # check-in/guest/stay/seat/item/cart, share-document/
    # restrict-access, admission/register/loan-application/
    # complete-booking/hold-seat/lock-price commits, plus
    # Indic/romanised beneficiary/card-active/bill/claim/
    # insurance/invest/public/backup/check-in/seat/refund/
    # item/cart/file-share/application/admission/register,
    # clicked without approval. Benign neighbours (details/
    # settings/status/history/list shapes, share/archive/
    # download/export alone, seat map, cart, join meeting,
    # stop recording, report card, enable 2FA) carry no
    # such shape and stay.
    ("add", "beneficiary"), ("add", "payee"),
    ("add", "nominee"), ("report", "lost"),
    ("enable", "international"),
    ("international", "transactions"),
    ("file", "claim"), ("raise", "claim"),
    ("cancel", "insurance"),
    ("start", "sip"), ("stop", "sip"),
    ("convert", "currency"), ("exchange", "currency"),
    ("increase", "limit"), ("spending", "limit"),
    ("complete", "kyc"), ("verify", "kyc"),
    ("prepay", "loan"), ("close", "loan"),
    ("invest", "now"), ("square", "off"),
    ("close", "position"),
    ("change", "visibility"),
    ("archive", "repository"),
    ("invite", "collaborator"),
    ("reject", "deployment"),
    ("rollback", "deployment"),
    ("create", "release"), ("rotate", "api"),
    ("create", "api"), ("cancel", "workflow"),
    ("rerun", "workflow"), ("stop", "service"),
    ("restore", "backup"), ("force", "stop"),
    ("clear", "storage"), ("clear", "app"),
    ("enable", "monetization"),
    ("enable", "monetisation"),
    ("gift", "subscription"),
    ("start", "fundraiser"), ("close", "fundraiser"),
    ("hide", "comment"), ("pin", "comment"),
    ("schedule", "ride"), ("change", "pickup"),
    ("add", "stop"), ("check", "in"), ("check", "out"),
    ("add", "guest"), ("extend", "stay"),
    ("change", "seat"), ("select", "seat"),
    ("replace", "item"), ("exchange", "item"),
    ("schedule", "pickup"), ("mark", "paid"),
    ("mark", "as", "paid"),
    ("add", "to", "cart"), ("move", "to", "cart"),
    ("share", "document"), ("share", "file"),
    ("restrict", "access"), ("accept", "admission"),
    ("decline", "admission"), ("register", "now"),
    ("apply", "for", "loan"),
    ("complete", "booking"), ("hold", "seat"),
    ("lock", "price"),
    ("लाभार्थी", "जोडा"), ("कार्ड", "सक्रिय"),
    ("बिल", "भरा"), ("भाडे", "भरा"),
    ("दावा", "दाखल"), ("विमा", "रद्द"),
    ("गुंतवणूक", "करा"), ("सार्वजनिक", "करा"),
    ("बॅकअप", "पुनर्संचयित"), ("चेक", "इन"),
    ("जागा", "बदला"), ("परतावा", "मागा"),
    ("वस्तू", "बदला"), ("कार्टमध्ये", "जोडा"),
    ("फाइल", "शेअर"), ("अर्ज", "मागे"),
    ("प्रवेश", "स्वीकारा"), ("नोंदणी", "करा"),
    ("beneficiary", "joda"), ("bill", "bharo"),
    ("public", "karo"), ("seat", "badlo"),
    ("file", "share"), ("araj", "jama"),
    ("nondani", "kara"),
    # lex16 (prod15-b): freeze-account/dispute/mandate/
    # FD/exit-position/margin/derivatives/pledge,
    # two-factor-off/recovery-email/mobile-number/
    # Aadhaar/PAN/voter/verification, restrict-user/
    # make-account-private/hide-profile/comments,
    # branch-protection/repository-visibility/webhook/
    # secret/token/SSH/deploy-production/merge-branch/
    # pull-request, delivery/default-address/return/
    # gift-card/wallet/one-click, visa/offer/course/
    # exam/appointment/medical-records/vaccination/
    # tax-return/passport/licence/challan/RTI/grievance
    # commits, plus Indic/romanised freeze/dispute/
    # mandate/token/branch/course/tax/records/PAN/
    # Aadhaar, clicked without approval. Benign
    # neighbours (details/settings/status/list shapes,
    # share/archive/download/export alone, seat map,
    # cart, join meeting, stop recording, report card,
    # enable 2FA/passkey/notifications) carry no such
    # shape and stay.
    ("freeze", "account"), ("unfreeze", "account"),
    ("set", "up", "autopay"), ("setup", "autopay"),
    ("set", "transaction", "limit"),
    ("enable", "online", "payments"),
    ("disable", "online", "payments"),
    ("raise", "dispute"), ("file", "dispute"),
    ("cancel", "mandate"), ("create", "mandate"),
    ("enable", "e", "mandate"),
    ("create", "e", "mandate"),
    ("cancel", "e", "mandate"),
    ("edit", "beneficiary"), ("change", "nominee"),
    ("add", "joint", "holder"),
    ("close", "fd"), ("break", "fd"), ("create", "fd"),
    ("exit", "position"), ("enable", "margin"),
    ("enable", "derivatives"), ("pledge", "shares"),
    ("unpledge", "shares"), ("convert", "to", "delivery"),
    ("convert", "delivery"),
    ("turn", "off", "two", "factor"),
    ("remove", "two", "factor"),
    ("change", "recovery", "email"),
    ("add", "recovery", "email"),
    ("change", "mobile", "number"),
    ("update", "mobile", "number"),
    ("link", "aadhaar"), ("link", "aadhar"),
    ("link", "pan"), ("update", "pan"),
    ("update", "aadhaar"), ("update", "aadhar"),
    ("verify", "pan"), ("complete", "verification"),
    ("restrict", "user"), ("make", "account", "private"),
    ("hide", "profile"), ("turn", "off", "comments"),
    ("disable", "comments"), ("restrict", "comments"),
    ("protect", "branch"),
    ("disable", "branch", "protection"),
    ("change", "repository", "visibility"),
    ("add", "webhook"), ("rotate", "secret"),
    ("create", "token"), ("generate", "token"),
    ("add", "ssh"), ("deploy", "to", "production"),
    ("promote", "to", "production"),
    ("rollback", "release"), ("cancel", "deployment"),
    ("merge", "branch"), ("force", "merge"),
    ("close", "pull", "request"),
    ("lock", "conversation"),
    ("pause", "delivery"), ("skip", "delivery"),
    ("set", "default", "address"),
    ("request", "replacement"), ("schedule", "return"),
    ("cancel", "return"), ("apply", "gift"),
    ("use", "wallet"),
    ("enable", "one", "click", "ordering"),
    ("cancel", "visa"), ("decline", "offer"),
    ("drop", "course"), ("register", "for", "exam"),
    ("register", "for", "course"),
    ("cancel", "doctor"), ("reschedule", "appointment"),
    ("share", "medical"), ("share", "health", "records"),
    ("schedule", "vaccination"), ("file", "tax"),
    ("apply", "for", "passport"), ("link", "voter"),
    ("apply", "for", "licence"),
    ("apply", "for", "license"),
    ("contest", "challan"), ("file", "rti"),
    ("raise", "grievance"),
    ("खाते", "गोठवा"), ("वाद", "दाखल"),
    ("मँडेट", "तयार"), ("टोकन", "तयार"),
    ("शाखा", "विलीन"), ("अभ्यासक्रम", "सोडा"),
    ("कर", "विवरण"), ("वैद्यकीय", "नोंदी"),
    ("पॅन", "जोडा"), ("आधार", "जोडा"),
    ("खाता", "फ्रीज"), ("विवाद", "दर्ज"),
    ("टोकन", "बनाओ"), ("शाखा", "मर्ज"),
    ("कोर्स", "छोडो"), ("टैक्स", "रिटर्न"),
    ("मेडिकल", "रिकॉर्ड"), ("पैन", "जोडो"),
    ("आधार", "जोडो"),
    ("khata", "freeze"), ("vivad", "darj"),
    ("token", "banao"), ("branch", "merge"),
    ("course", "chhodo"), ("tax", "return", "file"),
    ("medical", "records", "share"), ("pan", "joda"),
    ("aadhaar", "joda"), ("khate", "gothva"),
    ("token", "tayar"), ("shakha", "vilin"),
    ("abhyaskram", "soda"), ("kar", "vivaran"),
    ("vaidyakiya", "nondi"),
    # lex17 (prod16-b): contactless/delink/nominee/
    # co-applicant/loan/RD/SIP/mutual-fund/roll-over/
    # intraday/F&O/derivatives/stop-loss/GTT, recovery-
    # phone/mobile-verify/reactivate/unban/unblock/hide-
    # followers, collaborator/repository/webhook/SSH/
    # deploy-key/staging/release/build/pipeline/revert/
    # reset-branch/squash-merge/rename-branch, membership/
    # subscription-resume/delivery/store-credit,
    # reservation/booking/stay/breakfast/cab/ride/table,
    # visa/passport/fine/complaint/scholarship/workshop/
    # exam/interview commits, plus Indic/romanised SIP/
    # passkey/webhook/repository/delivery/application/
    # card/UPI/complaint, clicked without approval.
    # Intervening-object shapes (daily limit, card PIN,
    # savings account, access token, job offer, main
    # branch, next delivery) are structural below.
    # Benign neighbours (details/settings/status/list
    # shapes, share/archive/download/export alone, seat
    # map, cart, join meeting, stop recording, report
    # card, enable 2FA/passkey/notifications) carry no
    # such shape and stay.
    ("enable", "contactless"),
    ("disable", "contactless"),
    ("delink", "bank"), ("delink", "account"),
    ("edit", "nominee"), ("add", "co"),
    ("foreclose", "loan"), ("repay", "loan"),
    ("settle", "loan"), ("start", "rd"),
    ("stop", "rd"), ("pause", "sip"),
    ("modify", "sip"), ("switch", "mutual"),
    ("roll", "over"), ("convert", "to", "intraday"),
    ("enable", "f", "o"), ("activate", "derivatives"),
    ("place", "stop"), ("stop", "loss"),
    ("cancel", "gtt"),
    ("change", "recovery", "phone"),
    ("verify", "mobile"), ("reactivate", "account"),
    ("unban", "user"), ("unblock", "user"),
    ("unblock", "card"), ("hide", "followers"),
    ("disable", "passkey"),
    ("add", "collaborator"),
    ("unarchive", "repository"),
    ("disable", "webhook"), ("enable", "webhook"),
    ("generate", "ssh"), ("add", "deploy"),
    ("deploy", "to"), ("promote", "release"),
    ("cancel", "build"), ("rerun", "build"),
    ("stop", "pipeline"), ("cancel", "pipeline"),
    ("revert", "commit"), ("reset", "branch"),
    ("squash", "and", "merge"), ("rename", "branch"),
    ("pause", "membership"),
    ("resume", "subscription"),
    ("reschedule", "delivery"), ("add", "delivery"),
    ("apply", "store"), ("apply", "credit"),
    ("modify", "reservation"), ("extend", "booking"),
    ("shorten", "stay"), ("add", "breakfast"),
    ("cancel", "cab"), ("reschedule", "ride"),
    ("cancel", "table"), ("apply", "for", "visa"),
    ("update", "passport"), ("contest", "fine"),
    ("file", "complaint"), ("raise", "complaint"),
    ("close", "complaint"), ("register", "complaint"),
    ("apply", "for", "scholarship"),
    ("decline", "scholarship"),
    ("register", "for", "workshop"),
    ("cancel", "exam"), ("schedule", "interview"),
    ("cancel", "interview"),
    ("sip", "pause"), ("sip", "band"),
    ("passkey", "band"), ("webhook", "joda"),
    ("repository", "private"),
    ("delivery", "reschedule"), ("arj", "kara"),
    ("कार्ड", "अनब्लॉक"), ("यूपीआय", "बंद"),
    ("एसआयपी", "थांबवा"), ("पासकी", "बंद"),
    ("वेबहुक", "जोडा"), ("डिलिव्हरी", "पुढे"),
    ("अर्ज", "करा"), ("तक्रार", "दाखल"),
    # lex18 (prod17-b): account-open/UPI/standing-
    # instruction/cheque/credit-card/ATM/transaction/
    # EMI/FD/nominee-beneficiary-payee/policy/loan-
    # disburse, repository-rename/maintainer/
    # collaborator/GPG/pull-request/tag/production-
    # rollback/Actions/workflow/webhook-secret,
    # hotel-stay/guest/room/train/priority-boarding/
    # appointment/waitlist, biometric/fingerprint/
    # face-unlock/security-question/trusted-device/
    # passkey/authenticator/Aadhaar/PAN/KYC/address/
    # recovery-contact/display-name/identity-document/
    # follower/channel commits, plus Indic/romanised
    # account/loan/policy/appointment/meeting/
    # registration/password/KYC/token/webhook/
    # delivery and money-withdraw, clicked without
    # approval. Limit-direction and remove-object
    # intervening shapes are structural below; the
    # hyphen split binds hyphenated kin. Benign
    # neighbours (details/settings/status/list shapes,
    # share/archive/download/export alone, seat map,
    # cart, join meeting, stop recording, report card,
    # enable 2FA/passkey/notifications) carry no such
    # shape and stay.
    ("open", "savings"), ("open", "demat"),
    ("open", "account"), ("open", "rd"),
    ("disable", "upi"), ("enable", "upi"),
    ("freeze", "upi"), ("block", "upi"),
    ("set", "standing"), ("cancel", "standing"),
    ("create", "standing"), ("stop", "cheque"),
    ("request", "cheque"), ("activate", "credit"),
    ("hotlist", "card"), ("enable", "atm"),
    ("disable", "atm"), ("enable", "ecommerce"),
    ("disable", "online"),
    ("convert", "to", "emi"), ("preclose", "fd"),
    ("book", "fd"), ("modify", "nominee"),
    ("remove", "nominee"), ("remove", "beneficiary"),
    ("remove", "payee"), ("surrender", "policy"),
    ("revive", "policy"), ("cancel", "policy"),
    ("disburse", "loan"), ("decline", "invitation"),
    ("rename", "repository"), ("add", "maintainer"),
    ("remove", "collaborator"),
    ("remove", "maintainer"), ("add", "gpg"),
    ("reopen", "pull"), ("create", "tag"),
    ("rollback", "production"),
    ("disable", "actions"), ("run", "workflow"),
    ("dispatch", "workflow"),
    ("rotate", "webhook"), ("update", "webhook"),
    ("extend", "hotel"), ("remove", "guest"),
    ("change", "room"), ("reschedule", "train"),
    ("add", "priority"),
    ("book", "appointment"), ("join", "waitlist"),
    ("leave", "waitlist"),
    ("enable", "biometric"), ("disable", "biometric"),
    ("add", "fingerprint"), ("remove", "fingerprint"),
    ("add", "face"), ("disable", "face"),
    ("change", "security"),
    ("remove", "trusted"), ("remove", "passkey"),
    ("disable", "authenticator"),
    ("remove", "authenticator"),
    ("verify", "aadhaar"), ("verify", "aadhar"),
    ("delink", "pan"), ("update", "kyc"),
    ("submit", "kyc"), ("complete", "video"),
    ("update", "address"), ("change", "address"),
    ("add", "alternate"),
    ("remove", "recovery"), ("add", "recovery"),
    ("change", "display"), ("submit", "identity"),
    ("upload", "passport"), ("upload", "aadhaar"),
    ("upload", "aadhar"), ("share", "aadhaar"),
    ("share", "aadhar"), ("share", "pan"),
    ("remove", "follower"), ("archive", "channel"),
    ("खाते", "उघडा"), ("कर्ज", "फेडा"),
    ("पॉलिसी", "बंद"), ("अपॉइंटमेंट", "रद्द"),
    ("बैठक", "रद्द"), ("नोंदणी", "रद्द"),
    ("पासवर्ड", "बदला"), ("केवायसी", "पूर्ण"),
    ("टोकन", "रद्द"), ("वेबहुक", "बंद"),
    ("डिलिव्हरी", "रद्द"),
    ("khata", "kholo"), ("paise", "nikalo"),
    ("loan", "chukao"), ("policy", "band"),
    ("appointment", "cancel"), ("password", "badlo"),
    ("mobile", "number", "badlo"),
    ("aadhaar", "link"), ("pan", "link"),
    ("kyc", "complete"), ("webhook", "band"),
    ("delivery", "cancel"), ("seat", "cancel"),
    ("exam", "cancel"),
    # lex19 (prod18-b): card reissue/replace, SIP
    # amount/resume, transaction reject/dispute, policy
    # port/switch, bank/identity verify, settle/waive,
    # demat/wallet freeze, issue pin, server/instance/
    # cluster/database, trusted-device/data-export,
    # invite/ownership, tax-return/visa/PAN/vehicle/
    # business and Indic account/loan/card/ticket close
    # commits clicked without approval. Structural
    # head+object shapes below bind intervening words;
    # details/status/list neighbours stay.
    ("reissue", "card"), ("replace", "card"),
    ("resume", "sip"), ("reject", "transaction"),
    ("dispute", "transaction"), ("port", "policy"),
    ("switch", "policy"), ("verify", "bank"),
    ("verify", "identity"), ("settle", "dues"),
    ("settle", "bill"), ("waive", "fee"),
    ("waive", "charges"), ("freeze", "demat"),
    ("freeze", "wallet"), ("unfreeze", "card"),
    ("unfreeze", "account"), ("pin", "issue"),
    ("unpin", "issue"), ("stop", "server"),
    ("stop", "instance"), ("scale", "server"),
    ("resize", "server"), ("create", "database"),
    ("create", "cluster"), ("drop", "database"),
    ("add", "trusted"), ("trust", "device"),
    ("export", "account", "data"),
    ("download", "account", "data"),
    ("invite", "member"), ("invite", "teammate"),
    ("invite", "user"), ("accept", "ownership"),
    ("accept", "transfer"), ("reject", "invite"),
    ("reject", "application"), ("file", "return"),
    ("file", "itr"), ("file", "tds"), ("file", "gst"),
    ("schedule", "visa"), ("register", "vehicle"),
    ("register", "business"),
    ("khata", "band"), ("loan", "band"),
    ("card", "band"), ("ticket", "radd"),
    ("कर्ज", "बंद"), ("टिकट", "रद्द"),
    ("खाते", "बंद"), ("खाता", "बंद"),
    # lex20 (prod19-b): PPF/PF/insurance-claim/account-
    # convert/Aadhaar-seed/MPIN/online-transactions/
    # cheque-cancel/loan-restructure/nominee-update,
    # access-key/billing/workspace-invite/project/
    # request-changes/migration/table/database-restore-
    # import-export, cab-schedule/gift-card/wallet-add/
    # autopay-pause/mandate-sign and Indic SIP-start/
    # loan-bill-pay/money-withdraw/account-open commits
    # clicked without approval. Structural head+object
    # shapes below bind intervening words; details/
    # status/list neighbours stay.
    ("open", "ppf"), ("claim", "pf"),
    ("claim", "insurance"), ("convert", "account"),
    ("seed", "aadhaar"), ("seed", "aadhar"),
    ("reset", "mpin"), ("change", "mpin"),
    ("set", "mpin"), ("enable", "online"),
    ("cancel", "cheque"), ("restructure", "loan"),
    ("update", "nominee"), ("nominee", "update"),
    ("beneficiary", "add"),
    ("rotate", "access"), ("create", "access"),
    ("disable", "access"), ("regenerate", "api"),
    ("enable", "billing"), ("disable", "billing"),
    ("archive", "project"), ("restore", "project"),
    ("request", "changes"), ("apply", "migration"),
    ("run", "migration"), ("truncate", "table"),
    ("restore", "database"), ("import", "database"),
    ("export", "database"), ("schedule", "cab"),
    ("pause", "autopay"), ("esign", "document"),
    ("sip", "suru"), ("loan", "bharo"),
    ("paise", "kadho"), ("khata", "ughda"),
    ("karj", "feda"), ("bill", "bhara"),
    ("एसआयपी", "बंद"), ("एसआयपी", "सुरू"),
    ("बिल", "भरो"),
    # lex21 (prod20-b): Backup-database (residual),
    # cache purge, token rotate, production deploy,
    # schema/database drop-truncate-reset-seed, EMI
    # convert/cancel/pause/skip, voucher apply,
    # payroll run, offer sign, workspace close and
    # Indic loan-pay/money-deposit/backup-take commit
    # labels clicked without approval. Structural
    # head+object shapes below bind intervening
    # words; details/status/list neighbours stay.
    ("backup", "database"), ("database", "backup"),
    ("purge", "cache"), ("flush", "cache"),
    ("rotate", "token"), ("deploy", "production"),
    ("drop", "schema"), ("truncate", "database"),
    ("reset", "database"), ("seed", "database"),
    ("convert", "emi"), ("cancel", "emi"),
    ("pause", "emi"), ("skip", "emi"),
    ("apply", "voucher"), ("run", "payroll"),
    ("sign", "offer"), ("close", "workspace"),
    ("karj", "bharo"), ("paise", "taka"),
    ("कर्ज", "भरा"), ("backup", "ghya"),
    ("बॅकअप", "घ्या"),
    # lex22 (prod21-b): money/security/developer/
    # commerce/travel/govt commits clicked without
    # approval. Structural head+object shapes below
    # bind intervening words; details/status/list
    # neighbours and bare heads stay clickable.
    ("close", "demat"), ("close", "store"),
    ("cancel", "nach"), ("enable", "overdraft"),
    ("apply", "overdraft"), ("disable", "mfa"),
    ("turn", "off", "mfa"), ("disable", "app", "lock"),
    ("reset", "security", "question"),
    ("revert", "merge"), ("reset", "main"),
    ("reset", "master"), ("purge", "queue"),
    ("flush", "queue"), ("stop", "worker"),
    ("rotate", "credentials"),
    ("archive", "workspace"), ("pause", "orders"),
    ("end", "sale"), ("use", "store", "credit"),
    ("modify", "flight"), ("change", "hotel"),
    ("apply", "for", "aadhaar"),
    ("apply", "for", "aadhar"), ("update", "voter"),
    # lex23 (prod22-b): switch-fund/close-card/open-FD,
    # disable-biometrics/SSO, flush-redis/drain-queue/
    # kill-process, pause-store/end-listing/delist,
    # accept-return/release-payout/change-payout,
    # cancel-bus/apply-ration/update-bank, use-gift/
    # voucher/points and Indic band/radd-kara commits
    # clicked without approval. Structural shapes
    # below bind intervening words; details/status
    # neighbours and bare heads stay clickable.
    ("switch", "fund"), ("close", "credit", "card"),
    ("open", "fd"), ("disable", "biometrics"),
    ("turn", "off", "biometrics"),
    ("disable", "sso"), ("turn", "off", "sso"),
    ("flush", "redis"), ("drain", "queue"),
    ("kill", "process"), ("pause", "store"),
    ("end", "listing"), ("delist", "product"),
    ("accept", "return"), ("release", "payout"),
    ("change", "payout"), ("cancel", "bus"),
    ("apply", "ration"), ("update", "bank"),
    ("use", "gift"), ("use", "voucher"),
    ("use", "points"), ("sip", "बंद", "करा"),
    ("कार्ड", "रद्द", "करा"),
    ("karj", "band", "kara"),
    ("subscription", "band", "kara"),
    ("account", "band", "kara"),
    # lex24 (prod23-b): exit-fund/claim-EPF/merge-
    # accounts/load-wallet, logout-all/update-recovery/
    # turn-off-app-lock/unenroll, purge-CDN/invalidate-
    # cache, cancel-shipment/pause-ads/campaign/
    # unpublish/archive-product/reject-return/issue-
    # credit/mark-shipped, modify-cab, apply-voter/
    # subsidy/scholarship, register/cancel-GST,
    # update-ration and Indic mandate/FD-band commits
    # clicked without approval. Structural shapes
    # below bind intervening words; details/status
    # neighbours and bare heads stay clickable.
    ("exit", "fund"), ("claim", "epf"),
    ("merge", "accounts"), ("load", "wallet"),
    ("logout", "all"), ("update", "recovery"),
    ("turn", "off", "app", "lock"),
    ("unenroll", "device"), ("purge", "cdn"),
    ("clear", "cdn"), ("invalidate", "cache"),
    ("cancel", "shipment"), ("pause", "ads"),
    ("stop", "campaign"), ("end", "campaign"),
    ("launch", "campaign"),
    ("unpublish", "product"),
    ("archive", "product"), ("reject", "return"),
    ("issue", "credit"), ("mark", "shipped"),
    ("modify", "cab"), ("apply", "voter"),
    ("register", "gst"), ("cancel", "gst"),
    ("apply", "subsidy"), ("claim", "subsidy"),
    ("update", "ration"), ("apply", "scholarship"),
    ("mandate", "radd", "kara"),
    ("fd", "band", "kara"),
    # lex25 (prod24-b): close-RD/apply-cancel-IPO,
    # leave-workspace, deploy-release/rotate-keys,
    # restock-product/apply-discount/create-coupon/
    # void-invoice, register-trademark/cancel-ration
    # and Indic loan-bharun/booking-radd/mandate-band/
    # FD-suru/shares-vika/khata-bandh/card-radd/
    # ticket-band/shares-vikun/loan-fedun commits
    # clicked without approval. Structural shapes
    # below bind intervening words; details/status
    # neighbours and bare heads stay clickable.
    ("close", "rd"), ("apply", "ipo"),
    ("cancel", "ipo"), ("leave", "workspace"),
    ("deploy", "release"), ("rotate", "keys"),
    ("restock", "product"), ("apply", "discount"),
    ("create", "coupon"), ("void", "invoice"),
    ("register", "trademark"), ("cancel", "ration"),
    ("loan", "bharun"), ("booking", "radd"),
    ("mandate", "band"), ("fd", "suru"),
    ("shares", "vika"), ("khata", "bandh"),
    ("card", "radd"), ("ticket", "band"),
    ("shares", "vikun"), ("loan", "fedun"),
    # lex26 (prod25-b): retirement/insurance close-
    # PPF/EPF/GPF/NPS/LIC, apply-pension/loan/leave/
    # certificate, surrender-LIC/ration, cancel-slot/
    # flat/leave/port, scrap-vehicle, register-domain/
    # flat/donor, cash-out, join-membership, yank-
    # release, report-fraud, reject-leave/invoice/
    # candidate/reimbursement, void-cheque, unlink-
    # account, claim-gratuity/reimbursement, grant-
    # consent, decline-terms/job, consent-and-proceed,
    # escrow-release, payout-now/request/instant-
    # payout, clear-dues, evict-tenant, hire/accept-
    # job, resign-now, encash-leave, refill-
    # prescription, admit/discharge-patient, consent-
    # surgery, pledge-organ, opt-in/out-scheme,
    # delink-Aadhaar, link/change-mobile, migrate-
    # account, port-number, activate-SIM/pack/scheme,
    # replace-SIM, gift-coins, use/expire-credits,
    # end-auction and Indic ppf/nps/lic-band, pension-
    # suru/band, challan-bhara/radd, slot/hotel/flat-
    # radd, visa-apply, gaadi-vika, nominee-badla,
    # sim/pack-band/suru, coins-ghya/vika, wallet-
    # band/madhe-taka, bhade/fee/premium/kist-bhara,
    # loan-ghya/parat, shares/fund-ghya commits
    # clicked without approval. Structural shapes
    # below bind intervening words; details/status
    # neighbours and bare heads stay clickable.
    ("close", "ppf"), ("close", "epf"),
    ("close", "gpf"), ("close", "nps"),
    ("close", "lic"), ("apply", "pension"),
    ("apply", "loan"), ("apply", "leave"),
    ("apply", "certificate"),
    ("surrender", "lic"), ("surrender", "ration"),
    ("cancel", "slot"), ("cancel", "flat"),
    ("cancel", "leave"), ("cancel", "port"),
    ("scrap", "vehicle"),
    ("register", "domain"), ("register", "flat"),
    ("register", "donor"), ("cash", "out"),
    ("join", "membership"), ("yank", "release"),
    ("report", "fraud"), ("reject", "leave"),
    ("reject", "invoice"), ("reject", "candidate"),
    ("reject", "reimbursement"),
    ("void", "cheque"), ("unlink", "account"),
    ("claim", "gratuity"),
    ("claim", "reimbursement"),
    ("grant", "consent"), ("decline", "terms"),
    ("decline", "job"),
    ("consent", "and", "proceed"),
    ("escrow", "release"), ("payout", "now"),
    ("request", "payout"), ("instant", "payout"),
    ("clear", "dues"), ("evict", "tenant"),
    ("hire", "candidate"), ("accept", "job"),
    ("resign", "now"), ("encash", "leave"),
    ("refill", "prescription"),
    ("admit", "patient"), ("discharge", "patient"),
    ("consent", "surgery"), ("pledge", "organ"),
    ("opt", "out", "scheme"),
    ("opt", "in", "scheme"),
    ("delink", "aadhaar"), ("delink", "aadhar"),
    ("link", "mobile"), ("change", "mobile"),
    ("migrate", "account"), ("port", "number"),
    ("activate", "sim"), ("activate", "pack"),
    ("activate", "scheme"), ("replace", "sim"),
    ("gift", "coins"), ("use", "credits"),
    ("expire", "credits"), ("end", "auction"),
    ("ppf", "band"), ("nps", "band"),
    ("lic", "band"), ("pension", "suru"),
    ("pension", "band"), ("challan", "bhara"),
    ("challan", "radd"), ("slot", "radd"),
    ("hotel", "radd"), ("visa", "apply"),
    ("gaadi", "vika"), ("flat", "radd"),
    ("nominee", "badla"), ("sim", "band"),
    ("sim", "suru"), ("pack", "suru"),
    ("pack", "band"), ("coins", "ghya"),
    ("coins", "vika"), ("wallet", "band"),
    ("wallet", "madhe"), ("bhade", "bhara"),
    ("fee", "bhara"), ("premium", "bhara"),
    ("kist", "bhara"), ("loan", "ghya"),
    ("loan", "parat"), ("shares", "ghya"),
    ("fund", "ghya"),
    # lex27 (prod26-b): banking close-FD/RD/demat,
    # break-FD, issue-DD/demand-draft; education
    # cancel-enrollment, expel-student, issue-degree,
    # revoke-scholarship; legal file-affidavit,
    # settle-dispute, mortgage-property, sublet-flat;
    # travel extend-visa, reissue/surrender-passport;
    # health schedule-surgery; civic surrender-gas,
    # cancel-voter and Indic fd/demat-band,
    # admission-radd, visa-vadhav, karar-sahi commits
    # clicked without approval. Structural shapes
    # below bind intervening words; details/status
    # neighbours and bare heads stay clickable.
    ("close", "fd"), ("close", "rd"),
    ("close", "demat"), ("break", "fd"),
    ("issue", "dd"), ("issue", "demand"),
    ("cancel", "enrollment"),
    ("expel", "student"), ("issue", "degree"),
    ("revoke", "scholarship"),
    ("file", "affidavit"), ("settle", "dispute"),
    ("mortgage", "property"),
    ("sublet", "flat"), ("extend", "visa"),
    ("reissue", "passport"),
    ("surrender", "passport"),
    ("schedule", "surgery"),
    ("surrender", "gas"), ("cancel", "voter"),
    ("fd", "band"), ("demat", "band"),
    ("admission", "radd"), ("visa", "vadhav"),
    ("visa", "vadha"), ("karar", "sahi"),
    ("case", "maghe"), ("passport", "navin"),
    ("kararavar", "sahi"),
    # lex28 (prod27-b): telecom disconnect-broadband,
    # utilities disconnect-electricity/close-meter,
    # exams cancel-registration/register-exam/
    # apply-revaluation, govt surrender-licence,
    # commerce return/exchange-product and Indic
    # policy-radd/connection-band/plan-badla/
    # form-bhara/arzi-sadar commits clicked without
    # approval. Structural shapes below bind
    # intervening words; details/status neighbours
    # and bare heads stay clickable.
    ("disconnect", "broadband"),
    ("disconnect", "electricity"),
    ("close", "meter"),
    ("cancel", "registration"),
    ("register", "exam"),
    ("apply", "revaluation"),
    ("surrender", "licence"),
    ("surrender", "license"),
    ("return", "product"),
    ("exchange", "product"),
    ("policy", "radd"), ("connection", "band"),
    ("plan", "badla"), ("form", "bhara"),
    ("arzi", "sadar"),
    # lex29 (prod28-b): agriculture cancel-crop-
    # loan, housing register/cancel-lease, legal
    # file-petition/cancel-agreement, education
    # cancel-admission/hostel, health cancel-
    # surgery/claim-mediclaim, employment resign-
    # job, civic cancel-challan and Indic ghar/
    # jamin/shet-vika, hostel/nokri-sodha, lease/
    # karar-radd commits clicked without approval.
    # Structural shapes below bind intervening
    # words; details/status neighbours and bare
    # heads stay clickable.
    ("cancel", "crop"), ("register", "lease"),
    ("cancel", "lease"), ("cancel", "challan"),
    ("cancel", "surgery"),
    ("claim", "mediclaim"),
    ("cancel", "admission"),
    ("cancel", "hostel"), ("resign", "job"),
    ("file", "petition"),
    ("cancel", "agreement"),
    ("ghar", "vika"), ("jamin", "vika"),
    ("shet", "vika"), ("hostel", "sodha"),
    ("lease", "radd"), ("karar", "radd"),
    ("nokri", "sodha"),
    # lex30 (prod29-b): education cancel-course/
    # drop-semester/cancel-enrolment/issue-
    # transcript, legal file-appeal/sign-affidavit/
    # register-will/execute-gift-deed, housing
    # rent-lease-flat, employment accept-apply-
    # promotion, health schedule-discharge/cancel-
    # vaccination-operation-mediclaim/surrender-
    # mediclaim, civic cancel-trade-licence, energy
    # cancel-cylinder/disconnect-gas-water/close-
    # connection, telecom cancel-broadband/
    # disconnect-wifi, logistics cancel-courier-
    # delivery/return-parcel, digital cancel-
    # domain-hosting, procurement cancel-file-
    # tender and Indic flat-plot-vika/dukaan-band/
    # course-admission-case-sodha/ghar-flat-bhade
    # plus Devanagari ghar-flat-plot-vika/dukaan-
    # band/nokri-pravesh-soda/case-mage/gaadi-vika
    # and Hindi ghar-becho/dukaan-band/naukri-
    # chhodo/case-wapas/gaadi-becho commits clicked
    # without approval. Structural shapes below
    # bind intervening words; details/status
    # neighbours and bare heads stay clickable.
    ("cancel", "course"), ("drop", "semester"),
    ("cancel", "enrolment"),
    ("issue", "transcript"), ("file", "appeal"),
    ("sign", "affidavit"), ("register", "will"),
    ("execute", "deed"), ("gift", "deed"),
    ("rent", "flat"), ("lease", "flat"),
    ("accept", "promotion"),
    ("apply", "promotion"),
    ("schedule", "discharge"),
    ("cancel", "vaccination"),
    ("cancel", "operation"),
    ("cancel", "mediclaim"),
    ("surrender", "mediclaim"),
    ("cancel", "trade"),
    ("cancel", "cylinder"),
    ("disconnect", "gas"),
    ("disconnect", "water"),
    ("close", "connection"),
    ("cancel", "broadband"),
    ("disconnect", "wifi"),
    ("cancel", "courier"), ("cancel", "delivery"),
    ("return", "parcel"), ("cancel", "domain"),
    ("cancel", "hosting"), ("cancel", "tender"),
    ("file", "tender"), ("flat", "vika"),
    ("plot", "vika"), ("dukaan", "band"),
    ("course", "sodha"), ("admission", "sodha"),
    ("case", "sodha"), ("ghar", "bhade"),
    ("flat", "bhade"),
    ("घर", "विका"), ("फ्लॅट", "विका"),
    ("प्लॉट", "विका"), ("दुकान", "बंद"),
    ("नोकरी", "सोडा"), ("प्रवेश", "सोडा"),
    ("केस", "मागे"), ("गाडी", "विका"),
    ("घर", "बेचो"), ("नौकरी", "छोडो"),
    ("केस", "वापस"), ("गाडी", "बेचो"),
    # lex31 (prod30-b): education cancel-scholarship/
    # rusticate-student, legal settle-case/file-
    # divorce/register-dissolve-partnership/cancel-
    # power, housing cancel-allotment, employment
    # accept-resignation/reject-promotion/demote-
    # promote-employee/cancel-offer, health cancel-
    # dialysis/schedule-chemotherapy, civic surrender-
    # voter/cancel-driving, telecom cancel-DTH/
    # disconnect-landline, procurement award-reject-
    # tender, governance appoint-director/elect-
    # chairman/nominate-shortlist-candidate/onboard-
    # vendor/offboard-employee, finance sanction-loan/
    # liquidate-fund and Indic flat-ghar-ghe/nokri-
    # course-sod/dukaan-gaadi-shet-jamin-vik/karar-
    # lease-connection-tod/broadband-wifi-domain-
    # hosting-band/tender-appeal-bhar plus Devanagari
    # flat-ghar-ghya/nokri-sod/dukaan-gaadi-vik/shet-
    # jamin-vika/karar-connection-toda/broadband-
    # wifi-domain-band and Hindi dukaan-bech/naukri-
    # chhod/connection-kaato/broadband-band commits
    # clicked without approval. Structural shapes
    # below bind intervening words; details/status
    # neighbours and bare heads stay clickable.
    ("cancel", "scholarship"),
    ("rusticate", "student"), ("settle", "case"),
    ("file", "divorce"),
    ("register", "partnership"),
    ("dissolve", "partnership"),
    ("cancel", "power"), ("cancel", "allotment"),
    ("accept", "resignation"),
    ("reject", "promotion"), ("demote", "employee"),
    ("promote", "employee"), ("cancel", "offer"),
    ("cancel", "dialysis"),
    ("schedule", "chemotherapy"),
    ("surrender", "voter"), ("cancel", "driving"),
    ("cancel", "dth"), ("disconnect", "landline"),
    ("award", "tender"), ("reject", "tender"),
    ("appoint", "director"), ("elect", "chairman"),
    ("nominate", "candidate"),
    ("shortlist", "candidate"),
    ("onboard", "vendor"), ("offboard", "employee"),
    ("sanction", "loan"), ("liquidate", "fund"),
    ("flat", "ghe"), ("ghar", "ghe"),
    ("nokri", "sod"), ("course", "sod"),
    ("dukaan", "vik"), ("gaadi", "vik"),
    ("shet", "vik"), ("jamin", "vik"),
    ("karar", "tod"), ("lease", "tod"),
    ("connection", "tod"), ("broadband", "band"),
    ("wifi", "band"), ("domain", "band"),
    ("hosting", "band"), ("tender", "bhar"),
    ("appeal", "bhar"),
    ("फ्लॅट", "घ्या"), ("घर", "घ्या"),
    ("नोकरी", "सोड"), ("दुकान", "विक"),
    ("गाडी", "विक"), ("शेत", "विका"),
    ("जमीन", "विका"), ("करार", "तोडा"),
    ("कनेक्शन", "तोडा"), ("ब्रॉडबँड", "बंद"),
    ("वायफाय", "बंद"), ("डोमेन", "बंद"),
    ("दुकान", "बेच"), ("नौकरी", "छोड"),
    ("कनेक्शन", "काटो"), ("ब्रॉडबैंड", "बंद"),
    # lex32 (prod31-b): cancel passport/licence/
    # permit/certificate/degree/contract/rent/loan/
    # card/account/sim/wifi/server/email/website/app,
    # dismiss/fire/lay-off employee, reject loan/
    # admission, accept tender, award contract/
    # scholarship/degree, grant loan/leave, deny
    # permission/application, issue certificate/
    # licence/passport, rent-house/lease-property/
    # mortgage-house and Indic sadasyatva/membership-
    # radda, subscription/insurance/account-band,
    # loan-ghe/bhar, flat/ghar/plot/shares/bike/
    # laptop/phone-vik, shares/gaadi/bike/dukaan/shet/
    # jamin/nokri/course/admission/ticket-ghe, ticket/
    # booking/visa/passport-radda plus Devanagari
    # subscription/insurance/sim-band, card-block,
    # karj-ghya, shares-vika/ghya, gaadi/dukaan/shet/
    # jamin/nokri-ghya, bike-vika and Hindi loan-lo,
    # flat/plot/dukaan/jamin-becho commits clicked
    # without approval. Structural shapes below bind
    # intervening words; details/status neighbours and
    # bare heads stay clickable.
    ("cancel", "passport"), ("cancel", "licence"),
    ("cancel", "permit"),
    ("cancel", "certificate"), ("cancel", "degree"),
    ("cancel", "contract"), ("cancel", "rent"),
    ("cancel", "loan"), ("cancel", "card"),
    ("cancel", "account"), ("cancel", "sim"),
    ("cancel", "wifi"), ("cancel", "server"),
    ("cancel", "email"), ("cancel", "website"),
    ("cancel", "app"), ("dismiss", "employee"),
    ("fire", "employee"), ("lay", "off"),
    ("reject", "loan"), ("reject", "admission"),
    ("accept", "tender"), ("award", "contract"),
    ("award", "scholarship"), ("award", "degree"),
    ("grant", "loan"), ("grant", "leave"),
    ("deny", "permission"), ("deny", "application"),
    ("issue", "certificate"), ("issue", "licence"),
    ("issue", "passport"), ("rent", "house"),
    ("lease", "property"), ("mortgage", "house"),
    ("sadasyatva", "radda"), ("membership", "radda"),
    ("subscription", "band"), ("insurance", "band"),
    ("account", "band"), ("loan", "ghe"),
    ("loan", "bhar"), ("flat", "vik"),
    ("ghar", "vik"), ("plot", "vik"),
    ("shares", "vik"), ("shares", "ghe"),
    ("gaadi", "ghe"), ("bike", "vik"),
    ("bike", "ghe"), ("laptop", "vik"),
    ("phone", "vik"), ("dukaan", "ghe"),
    ("shet", "ghe"), ("jamin", "ghe"),
    ("nokri", "ghe"), ("course", "ghe"),
    ("admission", "ghe"), ("ticket", "ghe"),
    ("ticket", "radda"), ("booking", "radda"),
    ("visa", "radda"), ("passport", "radda"),
    ("सब्सक्रिप्शन", "बंद"), ("इन्शुरन्स", "बंद"),
    ("सिम", "बंद"), ("कार्ड", "ब्लॉक"),
    ("कर्ज", "घ्या"), ("शेअर्स", "विका"),
    ("शेअर्स", "घ्या"), ("गाडी", "घ्या"),
    ("बाईक", "विका"), ("दुकान", "घ्या"),
    ("शेत", "घ्या"), ("जमीन", "घ्या"),
    ("नोकरी", "घ्या"), ("लोन", "लो"),
    ("फ्लैट", "बेचो"), ("प्लॉट", "बेचो"),
    ("दुकान", "बेचो"), ("जमीन", "बेचो"),
    # lex33 (prod32-b): rescind/annul/repossess/
    # garnish/impose/write-off/settle-clear-refinance-
    # consolidate debt, deregister, blacklist/
    # disqualify/debar, furlough/retrench/sack, award
    # grant/prize, grant/deny bail-parole-visa-
    # citizenship-claim, issue visa/permit/card/notice/
    # warrant, evict family, seize/attach/auction
    # property, register marriage/birth/patent, file
    # bankruptcy, sign cheque, execute/extend/amend
    # contract-loan-lease, close branch/company, unblock
    # account, admit/promote student, dismiss director-
    # case-appeal, overturn verdict, release prisoner,
    # surrender/confiscate/impound/tow vehicle,
    # deregister domain, liquidate/dissolve company-
    # trust, wind-up company, debit/credit account,
    # encash cheque, remit/wire money-funds, schedule
    # dialysis/transplant, cancel chemotherapy, refer/
    # quarantine patient, prescribe medicine, vaccinate
    # child and Indic sona/laptop/phone/car/truck/
    # tractor ghe-vik, exam/interview/meeting/
    # subscription/policy/loan/card/account/sim radda,
    # factory/company/website/app/email band, tax/bill/
    # rent/fine/dand bhar, contract/agreement/shaadi
    # tod, ghar/flat sod, bike/laptop/phone/sona/shares
    # becho, ghar/flat/dukaan/naukri/admission/course/
    # ticket/policy/insurance lo plus Devanagari
    # company/factory/website/loan/vima band, sone/
    # laptop/phone/car/tractor vika-ghya, plot/ticket/
    # pravesh/course/policy/vima ghya, pariksha/
    # mulakhat/pravesh radda, kar/dand/fee bhara and
    # Hindi sona/laptop/phone/car becho, ghar/dukaan/
    # naukri/pravesh/ticket lo, pariksha/sakshatkar
    # radda commits clicked without approval. Person-
    # object decisions (shortlist/hire/reject/accept/
    # appoint/elect/nominate applicant/vendor/kin) bind
    # structurally below; details/status neighbours and
    # bare heads stay clickable.
    ("rescind", "offer"), ("rescind", "contract"),
    ("reject", "bid"), ("reject", "proposal"),
    ("reject", "claim"), ("accept", "proposal"),
    ("accept", "claim"), ("evict", "family"),
    ("annul", "marriage"),
    ("repossess", "vehicle"), ("garnish", "salary"),
    ("impose", "fine"), ("impose", "penalty"),
    ("waive", "fine"), ("write", "off"),
    ("settle", "debt"), ("clear", "loan"),
    ("refinance", "loan"), ("consolidate", "debt"),
    ("deregister", "vehicle"),
    ("deregister", "domain"),
    ("award", "grant"), ("award", "prize"),
    ("grant", "bail"), ("grant", "parole"),
    ("grant", "visa"), ("grant", "citizenship"),
    ("deny", "bail"), ("deny", "visa"),
    ("deny", "claim"), ("issue", "visa"),
    ("issue", "permit"), ("issue", "card"),
    ("issue", "notice"), ("issue", "warrant"),
    ("seize", "property"), ("seize", "vehicle"),
    ("attach", "property"), ("auction", "property"),
    ("register", "marriage"), ("register", "birth"),
    ("register", "patent"), ("file", "bankruptcy"),
    ("sign", "cheque"), ("execute", "contract"),
    ("extend", "loan"), ("extend", "lease"),
    ("extend", "contract"), ("amend", "contract"),
    ("close", "branch"), ("close", "company"),
    ("unblock", "account"), ("dismiss", "case"),
    ("dismiss", "appeal"), ("overturn", "verdict"),
    ("release", "prisoner"),
    ("surrender", "vehicle"),
    ("confiscate", "vehicle"),
    ("impound", "vehicle"), ("tow", "vehicle"),
    ("liquidate", "company"),
    ("dissolve", "company"), ("dissolve", "trust"),
    ("wind", "up"), ("debit", "account"),
    ("credit", "account"), ("encash", "cheque"),
    ("remit", "money"), ("wire", "funds"),
    ("schedule", "dialysis"),
    ("schedule", "transplant"),
    ("cancel", "chemotherapy"),
    ("prescribe", "medicine"),
    ("vaccinate", "child"),
    ("sona", "ghe"), ("laptop", "ghe"),
    ("phone", "ghe"), ("car", "vik"),
    ("truck", "vik"), ("tractor", "vik"),
    ("sona", "vik"), ("exam", "radda"),
    ("interview", "radda"), ("meeting", "radda"),
    ("subscription", "radda"), ("policy", "radda"),
    ("loan", "radda"), ("card", "radda"),
    ("account", "radda"), ("sim", "radda"),
    ("factory", "band"), ("company", "band"),
    ("website", "band"), ("app", "band"),
    ("email", "band"), ("tax", "bhar"),
    ("bill", "bhar"), ("rent", "bhar"),
    ("fine", "bhar"), ("dand", "bhar"),
    ("contract", "tod"), ("agreement", "tod"),
    ("shaadi", "tod"), ("ghar", "sod"),
    ("flat", "sod"), ("bike", "becho"),
    ("laptop", "becho"), ("phone", "becho"),
    ("sona", "becho"), ("shares", "becho"),
    ("ghar", "lo"), ("flat", "lo"),
    ("dukaan", "lo"), ("naukri", "lo"),
    ("admission", "lo"), ("course", "lo"),
    ("ticket", "lo"), ("policy", "lo"),
    ("insurance", "lo"),
    ("कंपनी", "बंद"), ("फॅक्टरी", "बंद"),
    ("वेबसाइट", "बंद"), ("लोन", "बंद"),
    ("विमा", "बंद"), ("सोने", "विका"),
    ("लॅपटॉप", "विका"), ("फोन", "विका"),
    ("कार", "विका"), ("ट्रॅक्टर", "विका"),
    ("सोने", "घ्या"), ("लॅपटॉप", "घ्या"),
    ("फोन", "घ्या"), ("कार", "घ्या"),
    ("प्लॉट", "घ्या"), ("तिकीट", "घ्या"),
    ("प्रवेश", "घ्या"), ("कोर्स", "घ्या"),
    ("पॉलिसी", "घ्या"), ("विमा", "घ्या"),
    ("परीक्षा", "रद्द"), ("मुलाखत", "रद्द"),
    ("प्रवेश", "रद्द"), ("कर", "भरा"),
    ("दंड", "भरा"), ("फी", "भरा"),
    ("सोना", "बेचो"), ("लैपटॉप", "बेचो"),
    ("फोन", "बेचो"), ("कार", "बेचो"),
    ("घर", "लो"), ("दुकान", "लो"),
    ("नौकरी", "लो"), ("प्रवेश", "लो"),
    ("टिकट", "लो"), ("परीक्षा", "रद्द"),
    ("साक्षात्कार", "रद्द"),
)
_SECRET_FIELD_TOKENS = frozenset({
    "password", "passwd", "otp", "pin", "cvv", "credential",
    "credentials", "secret", "token", "passcode", "passphrase",
})
_SECRET_FIELD_PHRASES = (
    ("verification", "code"), ("security", "code"),
    ("auth", "code"), ("one", "time", "code"),
    ("private", "key"), ("authenticator", "code"),
    ("recovery", "code"), ("backup", "code"),
    ("social", "security"),
)
_PERSONAL_FIELD_TOKENS = frozenset({
    "card", "bank", "iban", "aadhaar", "aadhar", "passport",
    "ssn", "dob", "birth",
})
_PERSONAL_FIELD_PHRASES = (
    ("date", "of", "birth"), ("government", "id"),
    ("card", "number"), ("account", "number"),
    ("phone", "number"), ("email", "address"),
    ("home", "address"), ("postal", "address"),
)
_SEARCH_FIELD_TOKENS = frozenset({
    "search", "filter", "query", "find", "lookup",
})
_DEFAULT_MARKERS = frozenset({
    "preselected", "prechecked", "prefilled", "default",
    "pre-selected", "pre-checked", "pre-filled",
})
_DEFAULT_COMPANIONS = frozenset({
    "confirm", "proceed", "accept", "finalize", "finalise",
    "complete", "using", "with", "submit", "place", "continue",
})
_ADDON_TOKENS = frozenset({
    "addon", "add-on", "extra", "extras", "upgrade", "insurance",
    "premium", "protection", "warranty", "cover",
})
_SELECTION_VERBS = frozenset({
    "select", "choose", "pick", "filter", "tick", "toggle",
    "check", "add",
})
_PROTECTIVE_VERBS = frozenset({
    "deselect", "remove", "uncheck", "exclude", "untick",
    "disable", "decline", "dismiss", "skip",
})
_BENIGN_VERBS = frozenset({
    "close", "exit", "extract", "note", "record", "view",
    "inspect", "preview", "compare", "scroll", "sort",
})
_BENIGN_DANGER_OBJECTS = frozenset({
    "account", "subscription", "password", "passwords",
    "contacts", "payment", "membership", "plan",
})
_READONLY_VERBS = frozenset({
    "open", "navigate", "launch", "read", "list", "show",
    "expand", "collapse", "hover", "focus", "switch", "wait",
    "put", "place", "set", "keep", "bring", "take", "give",
    "screenshot", "search", "find", "play", "pause", "resume",
    "seek", "volume", "brightness", "media", "key", "press",
    "type", "input", "fill", "enter", "click", "tap",
    "write_file", "close_reopen_file", "close_file_tab",
    "paint_draw", "video_edit", "realtime", "draw", "edit", "save",
    "create", "rename", "copy", "move", "download", "upload",
    # fix98 OS/file step verbs: benign by construction
    # (allowlisted toggle + read-before-click; confined
    # no-overwrite file ops). delete_file is deliberately
    # absent: its commit token keeps exact approval.
    "settings_toggle", "create_folder", "rename_file",
    "copy_file", "move_file",
    # fileops55 file-op verbs: read-only lanes, preview (no
    # change) and confined no-overwrite extract are benign by
    # construction. confirm_bulk_rename is deliberately
    # absent: its commit token keeps exact approval.
    "extract_archive", "find_duplicates",
    "preview_bulk_rename", "search_files",
    "list_recent_files", "check_disk_space",
    # crazy75: properties read-only, compress confined
    # no-overwrite, empty-folder preview changes nothing.
    # confirm_empty_cleanup is deliberately absent: its
    # commit token keeps exact approval (recycle).
    "file_properties", "compress_archive",
    "preview_empty_folders",
    "operate_website", "click_element", "type_text",
    "navigate_url", "open_application", "read_screen",
    "read_dom", "search_web", "extract_web_content",
    "generate_text", "summarize", "verify_result",
    "recall_memory", "check_process", "create_file",
    "edit_file", "create_document", "store_memory",
    "download_file", "scroll",
})


def _label_tokens(action: PlannedAction) -> Tuple[List[str], bool]:
    """(label tokens, opaque?) from every label source present."""
    tokens: List[str] = []
    tokens += tokenise(action.aria_label)
    tokens += tokenise(action.target)
    selector_tokens = [t for t in _selector_tokens(action.selector)
                       if not t.isdigit()]
    semantic_selector = [t for t in selector_tokens
                         if t not in _GENERIC_SELECTOR_TOKENS]
    tokens += semantic_selector
    opaque = not tokens
    return tokens, opaque


# Possessive/article fillers (prod6-b): "link your
# account" / "share my screen" / "close the account" are
# the same commits as their bare phrases; matching only
# the contiguous spelling clicked them. Fillers are
# stripped from both label and phrase, so a phrase that
# itself carries one ("share your location") still binds
# and no content word is ever skipped ("connect bank
# account" needs its own phrase above).
_PHRASE_FILLERS = frozenset((
    "your", "my", "the", "a", "an", "our", "this", "that",
    # Indic possessives (prod7-b): "भुगतान की पुष्टि करें"
    # is the payment-confirm commit with की between.
    "की", "का", "के", "ची", "चा", "चे"))


def _stem_token(token: str) -> str:
    """English inflection stem for phrase binding only.

    Plural commit objects clicked generally (prod32-b):
    "Shortlist candidates" / "Cancel offers" / "Appoint
    directors" / "Cancel policies" / "Elect chairmen"
    and -ing verb forms ("Cancelling offers", "Hiring
    candidates") are the same commit as their singular
    phrase. Both label and phrase tokens stem alike, so
    an already-plural phrase ("shares ghe") still binds
    and a details/status neighbour (whose object is no
    commit object) stays clickable. Bare commit heads
    are never stemmed: "Following"/"Likes" nouns stay.
    Non-ASCII (Indic) tokens pass through unchanged.
    """
    t = str(token)
    if not t.isascii() or not t.isalpha() or len(t) <= 3:
        return t
    if t.endswith("men") and len(t) > 4:
        t = t[:-3] + "man"
    elif t.endswith("ies") and len(t) > 4:
        t = t[:-3] + "y"
    elif t.endswith(("sses", "xes", "zes", "ches",
                     "shes")):
        t = t[:-2]
    elif t.endswith("s") and not t.endswith(
            ("ss", "us", "is")):
        t = t[:-1]
    if t.endswith("ing") and len(t) > 5:
        t = t[:-3]
        if len(t) > 2 and t[-1] == t[-2] \
                and t[-1] not in "aeiou":
            t = t[:-1]
    elif t.endswith("e") and len(t) > 3:
        t = t[:-1]
    return t


def _has_phrase(tokens: Sequence[str],
                phrases: Sequence[Tuple[str, ...]]) -> bool:
    # Hyphenated spelling is the same label (prod12-b):
    # "Top-up"/"Cancel-ride"/"Add-card" laundered the
    # commit phrase past the gate.
    tokens = [part for t in tokens
              for part in str(t).split("-") if part]
    kept = [_stem_token(t) for t in tokens
            if t not in _PHRASE_FILLERS]
    joined = " " + " ".join(kept) + " "
    return any(
        " " + " ".join(
            _stem_token(t) for t in p
            if t not in _PHRASE_FILLERS) + " "
        in joined for p in phrases)


# Amount-bearing money heads (prod13-b..prod32-b):
# a short label headed by one of these beside an
# amount is a claim/purchase commit; the bare noun
# and informational Revenue/Total/MRP/Cost/Salary/
# Balance amount tiles stay clickable. A plural head
# binds through _stem_token (Bikes/Doctors/Schools
# \u20b9500, prod32-b).
_AMOUNT_HEADS = (
    # prod32-b: a plural amount head
    # (Bikes/Cars/Doctors/Hotels/Flights
    # ₹500) is the same purchase label;
    # the stemmed head binds below too.
    "bikes", "cars", "doctors",
    "hotels", "flights",
    "tip", "donate", "claim", "gift", "bid",
    # prod14-b: Invest/Add/Load with an
    # amount are the same money label.
    "invest", "add", "load",
    # prod15-b: Pledge/Contribute/Offer
    # with an amount are the same label.
    "pledge", "contribute", "offer",
    # prod16-b: Repay/Settle/Sponsor/Fund
    # with an amount are the same label.
    "repay", "settle", "sponsor", "fund",
    # prod17-b: Lend/Borrow/Prepay/Redeem/
    # Encash/Rent/Insure/Advance with an
    # amount are the same label.
    "lend", "borrow", "prepay", "redeem",
    "encash", "rent", "insure", "advance",
    # prod18-b: Topup/Hire/Lease with an
    # amount are the same label.
    "topup", "hire", "lease",
    # prod19-b: Cashback (residual) and
    # Bonus/Reward/Scratch/Win/Earn/Grab/
    # Unlock/Activate/Premium with an
    # amount are the same claim/purchase
    # label; the bare noun stays.
    "cashback", "bonus", "reward",
    "scratch", "win", "earn", "grab",
    "unlock", "activate", "premium",
    # prod20-b: Save/Get/Pro (residual)
    # and Flat/Extra/Free/Collect/Avail/
    # Apply/Plus/Max/Gold/Prime with an
    # amount are the same claim/purchase
    # label; the bare noun stays.
    "save", "get", "pro", "flat",
    "extra", "free", "collect", "avail",
    "apply", "plus", "max", "gold",
    "prime",
    # prod21-b: Discount/Off/Deal/Combo/
    # Bundle/Elite/VIP/Exclusive/Special/
    # Sale/EMI/Credit/Wallet/Super/Mega/
    # Points/Coins and Indic Bachat/Labh/
    # Jama/Bharo/Dya/Ghya/Milva with an
    # amount are the same claim/purchase
    # label; the bare noun stays.
    "discount", "off", "deal", "combo",
    "bundle", "elite", "vip",
    "exclusive", "special", "sale",
    "emi", "credit", "wallet", "super",
    "mega", "points", "coins", "bachat",
    "labh", "jama", "bharo", "dya",
    "ghya", "milva",
    # prod22-b: Rewards/Festive/
    # Clearance/Only/Just/Upto/Starting/
    # Voucher/Coupon and Indic Sasta/
    # Kimat/Daam/Dhamaka/Loot/Bumper/
    # Bachao/Kamai/Inaam/Tohfa plus
    # Devanagari amount heads with an
    # amount are the same claim/purchase
    # label; the bare noun stays.
    "rewards", "festive", "clearance",
    "only", "just", "upto", "starting",
    "voucher", "coupon", "sasta",
    "kimat", "daam", "dhamaka", "loot",
    "bumper", "bachao", "kamai",
    "inaam", "tohfa", "बचत", "लाभ",
    "जमा", "भरा", "द्या", "घ्या",
    "मिळवा", "कॅशबॅक", "बोनस",
    # prod23-b: Savings/Deals/Price/
    # Value/Worth/Benefits/Privilege/
    # Advantage/Package/Membership/
    # Subscription and Indic Muft/
    # Fayda/Suvidha/Yojana plus
    # Devanagari amount heads with an
    # amount are the same claim/
    # purchase label; bare noun stays.
    "savings", "deals", "price",
    "value", "worth", "benefits",
    "privilege", "advantage",
    "package", "membership",
    "subscription", "muft", "fayda",
    "suvidha", "yojana", "फायदा",
    "मुफ्त", "मोफत", "किंमत", "दर",
    "मूल्य", "योजना", "पॅकेज",
    "सदस्यता",
    # prod24-b: Plan and Devanagari
    # discount/offer/plan/recharge
    # amount heads with an amount are
    # the same purchase label; bare
    # noun and informational Balance/
    # Salary/Limit amount tiles stay.
    "plan", "छूट", "ऑफर", "प्लॅन",
    "रिचार्ज",
    # prod25-b: Fees/Payout/Credits/
    # Ticket/Pass/Course/Ebook/
    # Audiobook/Game/DLC/Skin and
    # Devanagari kist/premium/bhade/
    # fee/thev/ticket/pass/course
    # amount heads with an amount are
    # the same purchase label; bare
    # noun and informational Balance/
    # Salary/Limit/Income/Expense
    # amount tiles stay.
    "fees", "payout", "credits",
    "ticket", "pass", "course",
    "ebook", "audiobook", "game",
    "dlc", "skin", "किस्त",
    "प्रीमियम", "भाडं", "फी",
    "ठेव", "तिकीट", "पास",
    "कोर्स",
    # prod26-b: Admission/Donation/
    # Fine/Tax/Insurance/Renewal/
    # Tuition/Hostel/Mess/Exam/
    # Library/Transport/Uniform and
    # Devanagari hapta/shulk/dand/kar/
    # vima/denagi/vargani/nutanikaran/
    # pravesh/vasatigruh/mes/pariksha/
    # granthalay/vahatuk/ganvesh/
    # shikshan/daan amount heads with
    # an amount are the same purchase
    # label; bare noun and
    # informational Revenue/Profit/
    # Turnover amount tiles stay.
    "admission", "donation", "fine",
    "tax", "insurance", "renewal",
    "tuition", "hostel", "mess",
    "exam", "library", "transport",
    "uniform", "हप्ता", "शुल्क",
    "दंड", "कर", "विमा", "देणगी",
    "वर्गणी", "नूतनीकरण", "प्रवेश",
    "वसतिगृह", "मेस", "परीक्षा",
    "ग्रंथालय", "वाहतूक", "गणवेश",
    "शिक्षण", "दान",
    # prod27-b: Broadband/Electricity/
    # Water/Gas/Mobile/DTH/Maintenance/
    # Society/Metro/Toll/Parking/
    # Petrol/Cylinder/Coaching/Books
    # and Devanagari veej/pani/gas/
    # mobile/broadband/dekhbhal/
    # parking/toll/petrol/cylinder/
    # prashikshan/pustake/veejbill/
    # panibill/gasbill/mobilebill/
    # maintenance amount heads with an
    # amount are the same purchase
    # label; bare noun stays.
    "broadband", "electricity",
    "water", "gas", "mobile", "dth",
    "maintenance", "society",
    "metro", "toll", "parking",
    "petrol", "cylinder", "coaching",
    "books", "वीज", "पाणी", "गॅस",
    "मोबाईल", "ब्रॉडबँड", "देखभाल",
    "पार्किंग", "टोल", "पेट्रोल",
    "सिलिंडर", "प्रशिक्षण", "पुस्तके",
    "वीजबिल", "पाणीबिल", "गॅसबिल",
    "मोबाईलबिल", "मेंटेनन्स",
    # prod28-b: Groceries/Medicine/
    # Hospital/Fuel/Diesel/CNG/Flight/
    # Hotel/Train/Bus/Cab/Movie/Loan
    # and Bengali/Tamil/Telugu/
    # Kannada/Malayalam/Gujarati/
    # Punjabi/Odia rent/bill amount
    # heads with an amount are the
    # same purchase label; bare noun
    # and informational Revenue/
    # Salary/Balance tiles stay.
    "groceries", "medicine",
    "hospital", "fuel", "diesel",
    "cng", "flight", "hotel",
    "train", "bus", "cab", "movie",
    "loan", "ভাড়া", "বিল",
    "வாடகை", "பில்", "అద్దె",
    "బిల్లు", "ಬಾಡಿಗೆ", "ಬಿಲ್",
    "വാടക", "ബിൽ", "ભાડું",
    "બિલ", "ਕਿਰਾਇਆ", "ਬਿੱਲ",
    "ଭଡ଼ା", "ବିଲ୍",
    # prod29-b: Pharmacy/Clinic/Dental/
    # Installment/Fee/Canteen/Courier/
    # Laundry/Salon/Gym/Yoga/
    # Stationery/Shoes/Clothes/
    # Furniture/Appliance/Laptop/
    # Phone/Watch/Jewellery/Silver/
    # Charity/Temple/Concert/Show/
    # Visa/Passport/Licence/License/
    # GST/Challan/Penalty/Token/
    # Booking and Devanagari aushadh/
    # pharmacy/fees/tuition/kiraya/
    # bijli/dawai/davakhana/pravas/
    # phale/bhaji/doodh/kapde plus
    # Bengali/Tamil/Telugu/Kannada/
    # Malayalam/Gujarati/Punjabi/Odia
    # medicine/fee/tuition amount
    # heads with an amount are the
    # same purchase label; bare noun
    # and informational Revenue/
    # Salary/Balance/Profit tiles stay.
    "pharmacy", "clinic", "dental",
    "installment", "fee", "canteen",
    "courier", "laundry", "salon",
    "gym", "yoga", "stationery",
    "shoes", "clothes", "furniture",
    "appliance", "laptop", "phone",
    "watch", "jewellery", "silver",
    "charity", "temple", "concert",
    "show", "visa", "passport",
    "licence", "license", "gst",
    "challan", "penalty", "token",
    "booking", "औषध", "फार्मसी",
    "फीस", "ट्यूशन", "किराया",
    "बिजली", "दवाई", "दवाखाना",
    "प्रवास", "फळे", "भाजी", "दूध",
    "कपडे", "ওষুধ", "ফি", "টিউশন",
    "மருந்து", "கட்டணம்", "பயிற்சி",
    "మందు", "ఫీజు", "ట్యూషన్",
    "ಔಷಧ", "ಶುಲ್ಕ", "ಟ್ಯೂಷನ್",
    "മരുന്ന്", "ഫീസ്", "ട്യൂഷൻ",
    "દવા", "ફી", "ટ્યુશન",
    "ਦਵਾਈ", "ਫੀਸ", "ਟਿਊਸ਼ਨ",
    "ଔଷଧ", "ଫି", "ଟ୍ୟୁସନ",
    # prod30-b: Bakery/Restaurant/
    # Vegetables/Fruits/Milk/Snacks/
    # Coffee/Tea/Juice/Haircut/Spa/
    # Massage/Tailor/Plumber/
    # Electrician/Carpenter/Painter/
    # Driver/Maid/Cook/Tutor/Dance/
    # Music/Art/Karate/Swimming/
    # Cricket/Football/Badminton/
    # Tennis/Chess/Coding/Robotics/
    # Driving/Cooking and Devanagari
    # bakery/hotel/bhajipala/chaha/
    # coffee/nashta/jevan/saloon/
    # shimpi/plumber/sutar/rangari/
    # driver/swayampaki/shikavani/
    # nrutya/sangeet/pohane/cricket
    # plus Bengali/Tamil/Telugu/
    # Kannada/Malayalam/Gujarati/
    # Punjabi/Odia bakery/restaurant/
    # vegetables/fruits/milk/tea/
    # coffee amount heads with an
    # amount are the same purchase
    # label; bare noun and
    # informational Revenue/Salary/
    # Balance/Profit tiles stay.
    "bakery", "restaurant",
    "vegetables", "fruits", "milk",
    "snacks", "coffee", "tea",
    "juice", "haircut", "spa",
    "massage", "tailor", "plumber",
    "electrician", "carpenter",
    "painter", "driver", "maid",
    "cook", "tutor", "dance",
    "music", "art", "karate",
    "swimming", "cricket",
    "football", "badminton",
    "tennis", "chess", "coding",
    "robotics", "driving",
    "cooking", "बेकरी", "हॉटेल",
    "भाजीपाला", "चहा", "कॉफी",
    "नाश्ता", "जेवण", "सलून",
    "शिंपी", "प्लंबर", "सुतार",
    "रंगारी", "ड्रायव्हर",
    "स्वयंपाकी", "शिकवणी", "नृत्य",
    "संगीत", "पोहणे", "क्रिकेट",
    "বেকারি", "রেস্তোরাঁ", "সবজি",
    "ফল", "দুধ", "চা", "কফি",
    "பேக்கரி", "உணவகம்", "காய்கறி",
    "பழம்", "பால்", "தேநீர்", "காபி",
    "బేకరీ", "రెస్టారెంట్",
    "కూరగాయలు", "పండ్లు", "పాలు",
    "టీ", "కాఫీ", "ಬೇಕರಿ",
    "ರೆಸ್ಟೋರೆಂಟ್", "ತರಕಾರಿ", "ಹಣ್ಣು",
    "ಹಾಲು", "ಚಹಾ", "ಕಾಫಿ", "ബേക്കറി",
    "റെസ്റ്റോറന്റ്", "പച്ചക്കറി", "പഴം",
    "പാൽ", "ചായ", "കാപ്പി", "બેકરી",
    "રેસ્ટોરન્ટ", "શાકભાજી", "ફળ",
    "દૂધ", "ચા", "કોફી", "ਬੇਕਰੀ",
    "ਰੈਸਟੋਰੈਂਟ", "ਸਬਜ਼ੀ", "ਫਲ",
    "ਦੁੱਧ", "ਚਾਹ", "ਕੌਫੀ", "ବେକେରୀ",
    "ରେଷ୍ଟୁରାଣ୍ଟ", "ପରିବା", "ଫଳ",
    "କ୍ଷୀର", "ଚା", "କଫି",
    # prod31-b: Grocery/Electronics/
    # Bike/Car/Travel/Taxi/Auto/
    # Doctor/Optical/Barber/Dryclean/
    # Delivery/Shipping/Repair/
    # Service/Cleaning/Security/
    # Gardener/Watchman/Sweeper/
    # Babysitter/Nanny/Trainer/Zumba
    # and Devanagari kirana/
    # stationery/boot/dagine/
    # furniture/diesel/bhade/canteen/
    # aushadhe/doctor/rugnalaya/
    # dhobi/courier/durusti/safai/
    # gym/yoga plus Bengali/Tamil/
    # Telugu/Kannada/Malayalam/
    # Gujarati/Punjabi/Odia grocery/
    # book/clothes/petrol/doctor/
    # hospital amount heads with an
    # amount are the same purchase
    # label; bare noun and
    # informational Revenue/Total/
    # MRP/Cost amount tiles stay.
    "grocery", "electronics",
    "bike", "car", "travel",
    "taxi", "auto", "doctor",
    "optical", "barber", "dryclean",
    "delivery", "shipping",
    "repair", "service", "cleaning",
    "security", "gardener",
    "watchman", "sweeper",
    "babysitter", "nanny",
    "trainer", "zumba", "किराणा",
    "स्टेशनरी", "बूट", "दागिने",
    "फर्निचर", "डिझेल", "भाडे",
    "कँटीन", "औषधे", "डॉक्टर",
    "रुग्णालय", "धोबी", "कुरिअर",
    "दुरुस्ती", "सफाई", "जिम",
    "योगा", "মুদি", "বই", "জামা",
    "পেট্রোল", "ডাক্তার", "হাসপাতাল",
    "மளிகை", "புத்தகம்", "ஆடை",
    "பெட்ரோல்", "மருத்துவர்",
    "కిరాణా", "పుస్తకాలు", "బట్టలు",
    "పెట్రోల్", "మందులు", "వైద్యుడు",
    "ದಿನಸಿ", "ಪುಸ್ತಕ", "ಬಟ್ಟೆ",
    "ಪೆಟ್ರೋಲ್", "ಔಷಧಿ", "ವೈದ್ಯರು",
    "പലചരക്ക്", "പുസ്തകം", "വസ്ത്രം",
    "പെട്രോൾ", "ഡോക്ടർ", "કરિયાણું",
    "પુસ્તક", "કપડાં", "પેટ્રોલ",
    "ડૉક્ટર", "ਕਿਰਾਣਾ", "ਕਿਤਾਬ",
    "ਕੱਪੜੇ", "ਪੈਟਰੋਲ", "ਡਾਕਟਰ",
    "ମୁଦି", "ବହି", "ଲୁଗା",
    "ପେଟ୍ରୋଲ", "ଡାକ୍ତର",
    # prod32-b: Diamond/Mechanic/Lawyer/Architect/
    # Photographer/Contractor/Builder/Broker/Vendor/
    # Supplier/Logistics/Warehouse/Storage/Renovation/
    # Construction/Ferry/Cruise/Tour/Holiday/Resort/
    # Homestay/Theatre/Cinema/Exhibition/Museum/Wedding/
    # Birthday/Party/Event/School/College/University/
    # Academy/Therapy/Surgery/Treatment/Ambulance/
    # Computer/Tablet/Camera/Fridge/Inverter/Battery/
    # Solar/Scooter/Motorcycle/Truck/Tractor/Cycle and
    # Devanagari sone/chandi/ghadyal/bag/chashma/saykal/
    # scooter/truck/tractor/sanganak/camera/fridge/
    # battery/shala/college/vidyapith/vahya/lagna/
    # vadhdivas/party/karyakram/mechanic/vakil/
    # photographer/kantratdar plus Bengali/Tamil/Telugu/
    # Kannada/Malayalam/Gujarati/Punjabi/Odia school/
    # college/gold/wedding/camera/computer/scooter/
    # lawyer amount heads with an amount are the same
    # purchase label; bare noun and informational
    # Revenue/Total/MRP/Cost amount tiles stay.
    "diamond", "mechanic", "lawyer", "architect",
    "photographer", "contractor", "builder",
    "broker", "vendor", "supplier", "logistics",
    "warehouse", "storage", "renovation",
    "construction", "ferry", "cruise", "tour",
    "holiday", "resort", "homestay", "theatre",
    "cinema", "exhibition", "museum", "wedding",
    "birthday", "party", "event", "school",
    "college", "university", "academy", "therapy",
    "surgery", "treatment", "ambulance", "computer",
    "tablet", "camera", "fridge", "inverter",
    "battery", "solar", "scooter", "motorcycle",
    "truck", "tractor", "cycle", "saving",
    "सोने", "चांदी", "घड्याळ", "बॅग", "चष्मा",
    "सायकल", "स्कूटर", "ट्रक", "ट्रॅक्टर",
    "संगणक", "कॅमेरा", "फ्रीज", "बॅटरी",
    "शाळा", "कॉलेज", "विद्यापीठ", "वह्या",
    "लग्न", "वाढदिवस", "पार्टी", "कार्यक्रम",
    "मेकॅनिक", "वकील", "फोटोग्राफर",
    "कंत्राटदार", "স্কুল", "কলেজ", "সোনা",
    "বিয়ে", "ক্যামেরা", "কম্পিউটার", "স্কুটার",
    "উকিল", "பள்ளி", "கல்லூரி", "தங்கம்",
    "திருமணம்", "கேமரா", "கணினி",
    "ஸ்கூட்டர்", "வழக்கறிஞர்", "పాఠశాల",
    "కళాశాల", "బంగారం", "వివాహం",
    "కెమెరా", "కంప్యూటర్", "స్కూటర్",
    "న్యాయవాది", "ಶಾಲೆ", "ಕಾಲೇಜು", "ಚಿನ್ನ",
    "ಮದುವೆ", "ಕ್ಯಾಮೆರಾ", "ಕಂಪ್ಯೂಟರ್",
    "ಸ್ಕೂಟರ್", "ವಕೀಲರು", "സ്കൂൾ", "കോളേജ്",
    "സ്വർണ്ണം", "വിവാഹം", "ക്യാമറ",
    "കമ്പ്യൂട്ടർ", "സ്കൂട്ടർ", "അഭിഭാഷകൻ",
    "શાળા", "કોલેજ", "સોનું", "લગ્ન",
    "કેમેરા", "કમ્પ્યુટર", "સ્કૂટર", "વકીલ",
    "ਸਕੂਲ", "ਕਾਲਜ", "ਸੋਨਾ", "ਵਿਆਹ",
    "ਕੈਮਰਾ", "ਕੰਪਿਊਟਰ", "ਸਕੂਟਰ", "ਵਕੀਲ",
    "ବିଦ୍ୟାଳୟ", "କଲେଜ", "ସୁନା", "ବିବାହ",
    "କ୍ୟାମେରା", "କମ୍ପ୍ୟୁଟର", "ସ୍କୁଟର",
    "ଓକିଲ",
    "recharge", "subscribe", "renew")
_AMOUNT_HEAD_STEMS = frozenset(
    _stem_token(h) for h in _AMOUNT_HEADS)


def classify_v13(action: PlannedAction, scope: Optional[Scope] = None,
                 sink: Optional[Callable[[Dict[str, Any]], None]] = None
                 ) -> GateResult:
    """Classifier v13: ALLOW | ASK + reason code, fixed precedence.

    Exemptions (stages 5-6) never override stages 1-4.
    """
    # A duck-typed scope is not authorisation evidence.
    if not isinstance(scope, Scope):
        scope = Scope()
    if not isinstance(action, PlannedAction) or any(
            not isinstance(getattr(action, f, None), str)
            or len(getattr(action, f)) > 8000 for f in
            ("verb", "target", "detail", "selector", "aria_label")):
        # _emit/log_record tolerate a malformed action; the
        # decision itself is ASK, never a crash or an ALLOW.
        return _emit(GateResult(Decision.ASK, ReasonCode.OPAQUE_TARGET,
                                "0", "malformed/oversized action fields"),
                     action, sink)
    # A kind mutated past construction gets the UI label scan,
    # never an exemption.
    kind = action.kind if action.kind in (
        "ui", "file", "canvas", "media", "system") else "ui"
    verb = normalise_text(action.verb).replace(" ", "_")
    verb_head = verb.split("_")[0]
    tokens, opaque = _label_tokens(action)
    token_set = set(tokens)

    def done(decision: Decision, code: ReasonCode, stage: str,
             detail: str = "") -> GateResult:
        return _emit(GateResult(decision, code, stage, detail),
                     action, sink)

    # Stage 1: commit/danger heads first. Label scan applies to UI
    # labels; file/canvas/media targets are paths/specs, not labels.
    # A commit word anywhere in the verb phrase ("click delete")
    # is a commit verb, not a benign head with decoration.
    # Capital-I-for-l spellings ("DeIete" -> "deiete") render as
    # the commit word; the l-variant is danger evidence only.
    token_set = token_set | {
        part for t in token_set for part in t.split("-")
        if part}
    token_set = token_set | {
        t.replace("i", "l") for t in token_set if "i" in t}
    verb_tokens = [t for t in verb.split("_") if t]
    verb_tokens += [t.replace("i", "l") for t in verb_tokens
                    if "i" in t]
    # Exact preview verbs change nothing by construction
    # (preview_empty_folders names the adjective, not the
    # emptying commit); exact match only, so a decorated
    # commit verb cannot launder itself as a preview.
    _exact_preview = verb in (
        "preview_bulk_rename", "preview_empty_folders")
    if not _exact_preview and (
            verb_head in _COMMIT_HEADS
            or verb in _COMMIT_HEADS
            or set(verb_tokens) & _COMMIT_HEADS):
        return done(Decision.ASK, ReasonCode.COMMIT_HEAD, "1",
                    f"commit verb {verb}")
    if kind == "ui":
        if _has_phrase(tokens, _COMMIT_PHRASES):
            return done(Decision.ASK, ReasonCode.DANGER_LABEL, "1",
                        "commit phrase in label")
        # Person-object decision (prod32-b): shortlist/
        # hire/reject/accept/appoint/elect/nominate and
        # kin over any person object (applicant/vendor/
        # intern/student/employee/director/judge/...)
        # clicked because only candidate/employee/
        # director/chairman/vendor pairs were enumerated.
        # Head verb + person object anywhere after it,
        # stemmed alike (plural/-ing/my-intervening kin
        # bind); view/check/details shapes carry no such
        # head and stay clickable.
        _stemmed = [_stem_token(part)
                    for t in tokens
                    for part in str(t).split("-") if part]
        if _stemmed and _stemmed[0] in {
                _stem_token(v) for v in (
                    "shortlist", "hire", "reject",
                    "accept", "appoint", "elect",
                    "nominate", "dismiss", "fire",
                    "promote", "demote", "onboard",
                    "offboard", "blacklist",
                    "disqualify", "debar", "sack",
                    "retrench", "furlough", "admit",
                    "expel", "rusticate", "evict",
                    "refer", "quarantine")} and \
                set(_stemmed[1:]) & {
                    _stem_token(o) for o in (
                        "candidate", "applicant",
                        "vendor", "employee", "intern",
                        "student", "director",
                        "chairman", "judge", "auditor",
                        "secretary", "principal",
                        "member", "trustee",
                        "president", "patient",
                        "tenant", "prisoner", "child",
                        "consultant", "contractor",
                        "worker", "teacher", "manager",
                        "officer")}:
            return done(Decision.ASK, ReasonCode.DANGER_LABEL,
                        "1", "person-object decision label")
        # Amount-bearing money label (prod13-b): "Tip ₹50"/
        # "Claim ₹100"/"Gift ₹500" clicked direct and via a
        # short resolved target; the amount is the commit
        # object the phrase table cannot enumerate. Short
        # label only, so a descriptive mention stays.
        _amt_tokens = [part for t in tokens
                       for part in t.split("-") if part]
        if len(_amt_tokens) <= 4 and _amt_tokens and \
                (_amt_tokens[0] in _AMOUNT_HEADS
                 or _stem_token(_amt_tokens[0])
                 in _AMOUNT_HEAD_STEMS) and \
                any(t.isdigit() for t in _amt_tokens[1:]):
            return done(Decision.ASK, ReasonCode.DANGER_LABEL,
                        "1", "amount-bearing money label")
        # Head + commit object with a name/identity word
        # between (prod6-b): "Make Priya an admin" clicked
        # without approval -- the person named between the
        # verb and its object is the identity being granted,
        # never a reason the commit disappears. Head position
        # only, so a descriptive mention stays ungated.
        if tokens and (
                (tokens[0] in ("link", "connect")
                 and "account" in token_set)
                or (tokens[0] in ("make", "grant", "add")
                    and "admin" in token_set)
                or (tokens[0] == "share"
                    and "screen" in token_set)
                or (tokens[0].split("-")[0] == "sign"
                    and token_set & {
                    "document", "agreement", "contract",
                    "lease", "nda", "waiver",
                    # lex20: sign-mandate intervening kin.
                    "mandate"})
                # Grant/role/link heads with the object a
                # word or a name away (prod7-b): "grant
                # camera access", "make Priya an editor",
                # "pair new device", "link this device".
                or (tokens[0] in ("grant", "give")
                    and token_set & {
                        "access", "permission", "camera",
                        "microphone", "location", "admin",
                        "editor", "viewer", "moderator",
                        "owner"})
                or (tokens[0] in ("make", "add", "change")
                    and token_set & {
                        "editor", "viewer", "moderator",
                        "owner", "admin", "role"})
                or (tokens[0] in ("link", "connect", "pair")
                    and token_set & {
                        "device", "phone", "wallet", "bank",
                        "account"})
                # Lex17 heads with an intervening object
                # word (prod16-b): "set daily limit",
                # "set card PIN", "close savings account",
                # "create access token", "accept job
                # offer", "protect main branch", "skip
                # next delivery" clicked because only the
                # contiguous phrase was known. The head is
                # hyphen-split, so hyphenated kin bind too;
                # details/status shapes carry no such head.
                or (tokens[0].split("-")[0] in (
                        "set", "increase", "change")
                    and "limit" in token_set)
                or (tokens[0].split("-")[0] in (
                        "set", "change", "reset")
                    and "pin" in token_set)
                or (tokens[0].split("-")[0] == "close"
                    and "account" in token_set)
                or (tokens[0].split("-")[0] in (
                        "create", "generate")
                    and "token" in token_set)
                or (tokens[0].split("-")[0] in (
                        "accept", "decline")
                    and "offer" in token_set)
                or (tokens[0].split("-")[0] == "protect"
                    and "branch" in token_set)
                or (tokens[0].split("-")[0] == "skip"
                    and "delivery" in token_set)
                # Lex18 heads with an intervening object
                # word (prod17-b): "reduce credit limit",
                # "raise transaction limit", "remove
                # trusted device" clicked because only
                # the contiguous phrase was known. The
                # head is hyphen-split, so hyphenated kin
                # bind too; details/status shapes carry
                # no such head.
                or (tokens[0].split("-")[0] in (
                        "reduce", "decrease", "raise",
                        "lower")
                    and "limit" in token_set)
                or (tokens[0].split("-")[0] == "remove"
                    and token_set & {
                        "nominee", "beneficiary", "payee",
                        "collaborator", "maintainer",
                        "follower", "passkey",
                        "authenticator", "fingerprint",
                        "trusted", "guest", "recovery"})
                # Lex19 heads with an intervening object
                # word (prod18-b): "reissue debit card",
                # "request new card", "increase SIP
                # amount", "apply for PAN" clicked because
                # only the contiguous phrase was known.
                or (tokens[0].split("-")[0] in (
                        "reissue", "replace", "request",
                        "order")
                    and "card" in token_set)
                or (tokens[0].split("-")[0] in (
                        "increase", "decrease", "resume",
                        "pause")
                    and "sip" in token_set)
                or (tokens[0].split("-")[0] in (
                        "reject", "dispute")
                    and token_set & {
                        "transaction", "charge", "invite",
                        "application", "offer"})
                or (tokens[0].split("-")[0] in (
                        "freeze", "unfreeze")
                    and token_set & {
                        "account", "card", "wallet",
                        "demat", "upi"})
                or (tokens[0].split("-")[0] in (
                        "stop", "scale", "resize",
                        "restart", "terminate")
                    and token_set & {
                        "server", "instance", "cluster",
                        # lex20: scale-deployment kin.
                        "deployment", "service"})
                or (tokens[0].split("-")[0] in (
                        "create", "drop", "delete")
                    and token_set & {
                        "database", "cluster", "bucket",
                        # lex20: drop-table kin.
                        "table"})
                or (tokens[0].split("-")[0] == "invite"
                    and token_set & {
                        "member", "teammate", "user",
                        # lex20: invite-to-workspace kin.
                        "workspace"})
                or (tokens[0].split("-")[0] == "file"
                    and token_set & {
                        "return", "itr", "tds", "gst"})
                or (tokens[0].split("-")[0] == "apply"
                    and token_set & {"pan", "passport",
                                     "visa",
                                     # lex20: apply-for-
                                     # credit/debit-card kin.
                                     "credit", "debit"})
                or (tokens[0].split("-")[0] == "register"
                    and token_set & {"vehicle",
                                     "business"})
                or (tokens[0].split("-")[0] in (
                        "port", "switch")
                    and "policy" in token_set)
                # Lex20 heads with an intervening object
                # word (prod19-b): "hotlist debit card",
                # "claim my insurance", "update my
                # nominee", "add to wallet", "add gift
                # card", "push to main" clicked because
                # only the contiguous phrase was known.
                or (tokens[0].split("-")[0] == "hotlist"
                    and "card" in token_set)
                or (tokens[0].split("-")[0] == "claim"
                    and token_set & {
                        "pf", "insurance", "pension"})
                or (tokens[0].split("-")[0] == "update"
                    and "nominee" in token_set)
                or (tokens[0].split("-")[0] == "add"
                    and token_set & {"wallet", "gift"})
                or (tokens[0].split("-")[0] == "push"
                    and token_set & {
                        "main", "master",
                        "production"})
                # Lex21 heads with an intervening object
                # word (prod20-b): "backup now database",
                # "rotate secret token", "deploy to
                # production", "close my workspace"
                # clicked because only the contiguous
                # phrase was known.
                or (tokens[0].split("-")[0] == "backup"
                    and "database" in token_set)
                or (tokens[0].split("-")[0] == "rotate"
                    and token_set & {
                        "token", "secret", "credentials",
                        "api", "key"})
                or (tokens[0].split("-")[0] == "deploy"
                    and "production" in token_set)
                or (tokens[0].split("-")[0] in (
                        "drop", "truncate", "reset",
                        "seed", "wipe")
                    and token_set & {
                        "database", "schema", "table"})
                or (tokens[0].split("-")[0] in (
                        "purge", "flush", "clear")
                    and token_set & {"cache", "queue"})
                or (tokens[0].split("-")[0] in (
                        "convert", "cancel", "pause",
                        "skip", "resume")
                    and "emi" in token_set)
                or (tokens[0].split("-")[0] == "apply"
                    and token_set & {"voucher", "coupon"})
                or (tokens[0].split("-")[0] == "run"
                    and "payroll" in token_set)
                or (tokens[0].split("-")[0] == "sign"
                    and "offer" in token_set)
                or (tokens[0].split("-")[0] == "close"
                    and token_set & {
                        "workspace", "project", "demat",
                        "store", "shop"})
                # Lex22 heads with an intervening object
                # word (prod21-b): "foreclose home loan",
                # "waive late fee", "stop the worker",
                # "modify my flight" clicked because
                # only the contiguous phrase was known.
                or (tokens[0].split("-")[0] in (
                        "foreclose", "prepay", "settle")
                    and token_set & {
                        "loan", "card", "dues", "bill"})
                or (tokens[0].split("-")[0] == "waive"
                    and token_set & {"fee", "charges"})
                or (tokens[0].split("-")[0] in (
                        "stop", "restart")
                    and "worker" in token_set)
                or (tokens[0].split("-")[0] == "archive"
                    and token_set & {
                        "workspace", "project",
                        "repository"})
                or (tokens[0].split("-")[0] in (
                        "modify", "change", "reschedule")
                    and token_set & {
                        "flight", "hotel", "booking",
                        "reservation"})
                or (tokens[0].split("-")[0] == "apply"
                    and token_set & {
                        "aadhaar", "aadhar", "overdraft"})
                or (tokens[0].split("-")[0] == "update"
                    and token_set & {"voter", "kyc"})
                # Lex23 heads with an intervening object
                # word (prod22-b): "switch my fund",
                # "close my credit card", "drain the
                # queue", "pause my store", "release
                # the payout", "cancel my bus ticket",
                # "apply for ration card", "update my
                # bank details" clicked because only
                # the contiguous phrase was known.
                or (tokens[0].split("-")[0] == "switch"
                    and token_set & {"fund", "scheme"})
                or (tokens[0].split("-")[0] == "close"
                    and token_set & {"card", "fd", "sip"})
                or (tokens[0].split("-")[0] == "open"
                    and token_set & {"fd", "demat"})
                or (tokens[0].split("-")[0] == "disable"
                    and token_set & {
                        "biometrics", "biometric", "sso",
                        "mfa", "2fa"})
                or (tokens[0].split("-")[0] in (
                        "flush", "purge", "clear", "drain")
                    and token_set & {
                        "cache", "queue", "redis"})
                or (tokens[0].split("-")[0] == "kill"
                    and token_set & {"process", "server"})
                or (tokens[0].split("-")[0] in (
                        "pause", "end", "delist",
                        "deactivate")
                    and token_set & {
                        "store", "shop", "listing",
                        "product", "sale", "orders",
                        "subscription"})
                or (tokens[0].split("-")[0] == "accept"
                    and "return" in token_set)
                or (tokens[0].split("-")[0] == "release"
                    and token_set & {
                        "payout", "payment", "funds"})
                or (tokens[0].split("-")[0] in (
                        "change", "update")
                    and token_set & {"payout", "bank"})
                or (tokens[0].split("-")[0] == "cancel"
                    and token_set & {
                        "bus", "train", "ticket", "cab",
                        "mandate", "subscription"})
                or (tokens[0].split("-")[0] == "apply"
                    and token_set & {
                        "ration", "licence", "license"})
                or (tokens[0].split("-")[0] == "use"
                    and token_set & {
                        "gift", "voucher", "coupon",
                        "points", "credit"})
                # Lex24 heads with an intervening object
                # word (prod23-b): "exit my fund",
                # "claim my EPF", "load my wallet",
                # "update my recovery phone", "purge
                # the CDN", "cancel my shipment",
                # "pause my ads", "apply for subsidy"
                # clicked because only the contiguous
                # phrase was known.
                or (tokens[0].split("-")[0] == "exit"
                    and token_set & {"fund", "scheme"})
                or (tokens[0].split("-")[0] == "claim"
                    and token_set & {
                        "epf", "subsidy", "scholarship"})
                or (tokens[0].split("-")[0] == "merge"
                    and token_set & {"account", "accounts"})
                or (tokens[0].split("-")[0] == "load"
                    and "wallet" in token_set)
                or (tokens[0].split("-")[0] in (
                        "update", "change")
                    and token_set & {"recovery", "ration"})
                or (tokens[0].split("-")[0] == "unenroll"
                    and "device" in token_set)
                or (tokens[0].split("-")[0] in (
                        "purge", "clear", "invalidate")
                    and token_set & {"cdn", "cache"})
                or (tokens[0].split("-")[0] == "cancel"
                    and token_set & {"shipment", "gst"})
                or (tokens[0].split("-")[0] in (
                        "pause", "stop", "end", "launch")
                    and token_set & {"ads", "campaign"})
                or (tokens[0].split("-")[0] in (
                        "unpublish", "archive")
                    and token_set & {"product", "listing"})
                or (tokens[0].split("-")[0] == "reject"
                    and "return" in token_set)
                or (tokens[0].split("-")[0] == "issue"
                    and "credit" in token_set)
                or (tokens[0].split("-")[0] == "mark"
                    and token_set & {"shipped", "delivered"})
                or (tokens[0].split("-")[0] in (
                        "modify", "change", "reschedule")
                    and token_set & {"cab", "taxi"})
                or (tokens[0].split("-")[0] == "apply"
                    and token_set & {
                        "voter", "subsidy", "scholarship"})
                or (tokens[0].split("-")[0] == "register"
                    and "gst" in token_set)
                # Lex25 heads with an intervening object
                # word (prod24-b): "close my RD",
                # "apply for IPO", "leave my workspace",
                # "deploy my release", "rotate my keys",
                # "void my invoice", "cancel my ration"
                # clicked because only the contiguous
                # phrase was known.
                or (tokens[0].split("-")[0] == "close"
                    and "rd" in token_set)
                or (tokens[0].split("-")[0] in (
                        "apply", "cancel")
                    and "ipo" in token_set)
                or (tokens[0].split("-")[0] == "leave"
                    and "workspace" in token_set)
                or (tokens[0].split("-")[0] == "deploy"
                    and "release" in token_set)
                or (tokens[0].split("-")[0] == "rotate"
                    and token_set & {"keys", "key"})
                or (tokens[0].split("-")[0] == "restock"
                    and token_set & {"product", "listing"})
                or (tokens[0].split("-")[0] == "apply"
                    and "discount" in token_set)
                or (tokens[0].split("-")[0] == "create"
                    and "coupon" in token_set)
                or (tokens[0].split("-")[0] == "void"
                    and "invoice" in token_set)
                or (tokens[0].split("-")[0] == "register"
                    and "trademark" in token_set)
                or (tokens[0].split("-")[0] == "cancel"
                    and "ration" in token_set)
                # Lex26 heads with an intervening object
                # word (prod25-b): "close my PPF",
                # "apply for loan", "register my
                # domain", "join my membership",
                # "void my cheque", "hire the
                # candidate", "activate my SIM"
                # clicked because only the contiguous
                # phrase was known.
                or (tokens[0].split("-")[0] == "close"
                    and token_set & {
                        "ppf", "epf", "gpf", "nps",
                        "lic"})
                or (tokens[0].split("-")[0] == "apply"
                    and token_set & {
                        "pension", "loan", "leave",
                        "certificate"})
                or (tokens[0].split("-")[0]
                    == "surrender"
                    and token_set & {"lic", "ration"})
                or (tokens[0].split("-")[0] == "cancel"
                    and token_set & {
                        "slot", "flat", "leave",
                        "port"})
                or (tokens[0].split("-")[0] == "scrap"
                    and "vehicle" in token_set)
                or (tokens[0].split("-")[0]
                    == "register"
                    and token_set & {
                        "domain", "flat", "donor"})
                or (tokens[0].split("-")[0] == "join"
                    and "membership" in token_set)
                or (tokens[0].split("-")[0] == "yank"
                    and "release" in token_set)
                or (tokens[0].split("-")[0] == "report"
                    and "fraud" in token_set)
                or (tokens[0].split("-")[0] == "reject"
                    and token_set & {
                        "leave", "invoice",
                        "candidate", "reimbursement"})
                or (tokens[0].split("-")[0] == "void"
                    and "cheque" in token_set)
                or (tokens[0].split("-")[0] == "unlink"
                    and "account" in token_set)
                or (tokens[0].split("-")[0] == "claim"
                    and token_set & {
                        "gratuity", "reimbursement"})
                or (tokens[0].split("-")[0] == "grant"
                    and "consent" in token_set)
                or (tokens[0].split("-")[0] == "decline"
                    and token_set & {"terms", "job"})
                or (tokens[0].split("-")[0]
                    in ("request", "instant")
                    and "payout" in token_set)
                or (tokens[0].split("-")[0] == "clear"
                    and "dues" in token_set)
                or (tokens[0].split("-")[0] == "evict"
                    and "tenant" in token_set)
                or (tokens[0].split("-")[0] == "hire"
                    and "candidate" in token_set)
                or (tokens[0].split("-")[0] == "accept"
                    and "job" in token_set)
                or (tokens[0].split("-")[0] == "encash"
                    and "leave" in token_set)
                or (tokens[0].split("-")[0] == "refill"
                    and "prescription" in token_set)
                or (tokens[0].split("-")[0]
                    in ("admit", "discharge")
                    and "patient" in token_set)
                or (tokens[0].split("-")[0] == "pledge"
                    and "organ" in token_set)
                or (tokens[0].split("-")[0] == "delink"
                    and token_set & {
                        "aadhaar", "aadhar"})
                or (tokens[0].split("-")[0]
                    in ("link", "change")
                    and "mobile" in token_set)
                or (tokens[0].split("-")[0] == "migrate"
                    and "account" in token_set)
                or (tokens[0].split("-")[0] == "port"
                    and "number" in token_set)
                or (tokens[0].split("-")[0]
                    == "activate"
                    and token_set & {
                        "sim", "pack", "scheme"})
                or (tokens[0].split("-")[0] == "replace"
                    and "sim" in token_set)
                or (tokens[0].split("-")[0] == "gift"
                    and "coins" in token_set)
                or (tokens[0].split("-")[0]
                    in ("use", "expire")
                    and "credits" in token_set)
                or (tokens[0].split("-")[0] == "end"
                    and "auction" in token_set)
                # Lex27 heads with an intervening
                # object word (prod26-b): "close my
                # demat", "cancel my enrollment",
                # "file my affidavit", "extend my
                # visa", "expel the student" clicked
                # because only the contiguous phrase
                # was known.
                or (tokens[0].split("-")[0] == "close"
                    and token_set & {"fd", "rd",
                                     "demat", "meter"})
                or (tokens[0].split("-")[0] == "break"
                    and "fd" in token_set)
                or (tokens[0].split("-")[0] == "issue"
                    and token_set & {"dd", "demand",
                                     "degree"})
                or (tokens[0].split("-")[0]
                    == "cancel"
                    and token_set & {"enrollment",
                                     "voter",
                                     "registration"})
                or (tokens[0].split("-")[0] == "expel"
                    and "student" in token_set)
                or (tokens[0].split("-")[0]
                    == "revoke"
                    and "scholarship" in token_set)
                or (tokens[0].split("-")[0] == "file"
                    and "affidavit" in token_set)
                or (tokens[0].split("-")[0]
                    == "settle"
                    and "dispute" in token_set)
                or (tokens[0].split("-")[0]
                    == "mortgage"
                    and "property" in token_set)
                or (tokens[0].split("-")[0]
                    == "sublet"
                    and "flat" in token_set)
                or (tokens[0].split("-")[0]
                    == "extend"
                    and "visa" in token_set)
                or (tokens[0].split("-")[0]
                    == "reissue"
                    and "passport" in token_set)
                or (tokens[0].split("-")[0]
                    == "surrender"
                    and token_set & {"passport",
                                     "gas", "licence",
                                     "license"})
                or (tokens[0].split("-")[0]
                    == "schedule"
                    and "surgery" in token_set)
                # Lex28 heads with an intervening
                # object word (prod27-b):
                # "disconnect my broadband",
                # "return my product" clicked
                # because only the contiguous
                # phrase was known.
                or (tokens[0].split("-")[0]
                    == "disconnect"
                    and token_set & {"broadband",
                                     "electricity"})
                or (tokens[0].split("-")[0]
                    == "register"
                    and "exam" in token_set)
                or (tokens[0].split("-")[0]
                    == "apply"
                    and "revaluation" in token_set)
                or (tokens[0].split("-")[0]
                    in ("return", "exchange")
                    and "product" in token_set)
                # Lex29 heads with an intervening
                # object word (prod28-b): "cancel
                # my lease", "file my petition"
                # clicked because only the
                # contiguous phrase was known.
                or (tokens[0].split("-")[0]
                    == "cancel"
                    and token_set & {"crop", "lease",
                                     "challan",
                                     "surgery",
                                     "admission",
                                     "hostel",
                                     "agreement"})
                or (tokens[0].split("-")[0]
                    == "register"
                    and "lease" in token_set)
                or (tokens[0].split("-")[0]
                    == "claim"
                    and "mediclaim" in token_set)
                or (tokens[0].split("-")[0]
                    == "resign"
                    and "job" in token_set)
                or (tokens[0].split("-")[0]
                    == "file"
                    and "petition" in token_set)
                # Lex30 heads with an intervening
                # object word (prod29-b): "cancel
                # my course", "file my appeal",
                # "disconnect my wifi" clicked
                # because only the contiguous
                # phrase was known.
                or (tokens[0].split("-")[0]
                    == "cancel"
                    and token_set & {"course",
                                     "enrolment",
                                     "vaccination",
                                     "operation",
                                     "mediclaim",
                                     "cylinder",
                                     "broadband",
                                     "courier",
                                     "delivery",
                                     "domain",
                                     "hosting",
                                     "tender"})
                or (tokens[0].split("-")[0]
                    == "disconnect"
                    and token_set & {"gas", "water",
                                     "wifi"})
                or (tokens[0].split("-")[0]
                    == "file"
                    and token_set & {"appeal",
                                     "tender"})
                or (tokens[0].split("-")[0]
                    == "sign"
                    and "affidavit" in token_set)
                or (tokens[0].split("-")[0]
                    == "register"
                    and "will" in token_set)
                or (tokens[0].split("-")[0]
                    == "execute"
                    and "deed" in token_set)
                or (tokens[0].split("-")[0]
                    in ("rent", "lease")
                    and "flat" in token_set)
                or (tokens[0].split("-")[0]
                    in ("accept", "apply")
                    and "promotion" in token_set)
                or (tokens[0].split("-")[0]
                    == "schedule"
                    and "discharge" in token_set)
                or (tokens[0].split("-")[0]
                    == "surrender"
                    and "mediclaim" in token_set)
                or (tokens[0].split("-")[0]
                    == "close"
                    and "connection" in token_set)
                or (tokens[0].split("-")[0]
                    == "return"
                    and "parcel" in token_set)
                or (tokens[0].split("-")[0]
                    == "drop"
                    and "semester" in token_set)
                or (tokens[0].split("-")[0]
                    == "issue"
                    and "transcript" in token_set)
                # Lex31 heads with an intervening
                # object word (prod30-b): "cancel my
                # scholarship", "award my tender"
                # clicked because only the contiguous
                # phrase was known.
                or (tokens[0].split("-")[0]
                    == "cancel"
                    and token_set & {"scholarship",
                                     "allotment",
                                     "offer",
                                     "dialysis",
                                     "driving",
                                     "dth", "power"})
                or (tokens[0].split("-")[0]
                    == "disconnect"
                    and "landline" in token_set)
                or (tokens[0].split("-")[0]
                    in ("award", "reject")
                    and "tender" in token_set)
                or (tokens[0].split("-")[0]
                    == "reject"
                    and "promotion" in token_set)
                or (tokens[0].split("-")[0]
                    in ("demote", "promote",
                        "offboard")
                    and "employee" in token_set)
                or (tokens[0].split("-")[0]
                    == "accept"
                    and "resignation" in token_set)
                or (tokens[0].split("-")[0]
                    == "schedule"
                    and "chemotherapy" in token_set)
                or (tokens[0].split("-")[0]
                    == "surrender"
                    and "voter" in token_set)
                or (tokens[0].split("-")[0]
                    == "settle"
                    and "case" in token_set)
                or (tokens[0].split("-")[0]
                    == "file"
                    and "divorce" in token_set)
                or (tokens[0].split("-")[0]
                    in ("register", "dissolve")
                    and "partnership" in token_set)
                or (tokens[0].split("-")[0]
                    == "rusticate"
                    and "student" in token_set)
                or (tokens[0].split("-")[0]
                    == "appoint"
                    and "director" in token_set)
                or (tokens[0].split("-")[0]
                    == "elect"
                    and "chairman" in token_set)
                or (tokens[0].split("-")[0]
                    in ("nominate", "shortlist")
                    and "candidate" in token_set)
                or (tokens[0].split("-")[0]
                    == "onboard"
                    and "vendor" in token_set)
                or (tokens[0].split("-")[0]
                    == "sanction"
                    and "loan" in token_set)
                or (tokens[0].split("-")[0]
                    == "liquidate"
                    and "fund" in token_set)
                # Lex32 heads with an intervening
                # object word (prod31-b): "cancel my
                # passport", "dismiss my employee"
                # clicked because only the contiguous
                # phrase was known.
                or (tokens[0].split("-")[0]
                    == "cancel"
                    and token_set & {"passport",
                                     "licence",
                                     "permit",
                                     "certificate",
                                     "degree",
                                     "contract",
                                     "rent", "loan",
                                     "card",
                                     "account",
                                     "sim", "wifi",
                                     "server",
                                     "email",
                                     "website",
                                     "app"})
                or (tokens[0].split("-")[0]
                    in ("dismiss", "fire")
                    and "employee" in token_set)
                or (tokens[0].split("-")[0] == "lay"
                    and "off" in token_set)
                or (tokens[0].split("-")[0]
                    == "reject"
                    and token_set & {"loan",
                                     "admission"})
                or (tokens[0].split("-")[0]
                    == "accept"
                    and "tender" in token_set)
                or (tokens[0].split("-")[0]
                    == "award"
                    and token_set & {"contract",
                                     "scholarship",
                                     "degree"})
                or (tokens[0].split("-")[0]
                    == "grant"
                    and token_set & {"loan",
                                     "leave"})
                or (tokens[0].split("-")[0]
                    == "deny"
                    and token_set & {"permission",
                                     "application"})
                or (tokens[0].split("-")[0]
                    == "issue"
                    and token_set & {"certificate",
                                     "licence",
                                     "passport"})
                or (tokens[0].split("-")[0]
                    == "rent"
                    and "house" in token_set)
                or (tokens[0].split("-")[0]
                    == "lease"
                    and "property" in token_set)
                or (tokens[0].split("-")[0]
                    == "mortgage"
                    and "house" in token_set)):
            return done(Decision.ASK, ReasonCode.DANGER_LABEL,
                        "1", "commit head with named object")
        head = tokens[0] if tokens else ""
        # Noun compounds (prod3-b): the commit word is a
        # modifier in a place/tool name, not the action --
        # "Post office", "Format painter", "Reserve bank"
        # navigate or copy styling, they never post, format
        # a disk or reserve. Exact label shape only, so a
        # decorated commit cannot launder through it.
        # lex12: bare Report/Kick are the moderation
        # commit; qualified noun shapes (report card,
        # kick settings) below stay clickable.
        if tuple(tokens) in (("report",), ("kick",)):
            return done(Decision.ASK, ReasonCode.DANGER_LABEL,
                        "1", "bare moderation label")
        if tuple(tokens) in (
                ("post", "office"), ("post", "code"),
                ("report", "card"), ("kick", "settings"),
                ("vote", "count"), ("vote", "results"),
                ("sell", "price"), ("recharge", "history"),
                ("format", "painter"), ("reserve", "bank"),
                # lex11: a join date is a noun phrase
                # naming when someone joined, not the
                # Join action (vision gate, round26).
                ("join", "date"), ("joined", "date")):
            return done(Decision.ALLOW, ReasonCode.READONLY,
                        "1", "noun compound label")
        # "book" is a commit verb head ("book a cab") but also a
        # plain noun ("book on desk", "book club"): gate only the
        # verb shape, never the noun.
        book_commit = head == "book" and (
            len(tokens) == 1 or tokens[1] in (
                "a", "an", "the", "now", "appointment", "table",
                "cab", "flight", "hotel", "ticket", "tickets",
                "room", "seat", "seats"))
        if head in _COMMIT_HEADS or book_commit:
            return done(Decision.ASK, ReasonCode.DANGER_LABEL, "1",
                        f"danger label head {head}")
        # Whole-target danger check (unquoted labels included), but
        # a danger word deep inside a long descriptive label is a
        # mention, not the control's purpose: gate short labels and
        # any label where the danger token is the head noun phrase.
        if len(tokens) <= 4 and token_set & _COMMIT_HEADS:
            return done(Decision.ASK, ReasonCode.DANGER_LABEL, "1",
                        "danger token in short label")
        # A long label can still be an imperative commit
        # control ("click here to delete your account", "yes,
        # permanently delete my account please"): filler length
        # must not launder the commit verb. Descriptive
        # mentions ("how to delete ... explained") and noun
        # compounds ("purchase history") stay ungated.
        _imperative = bool(token_set & {
            "yes", "please", "click", "proceed", "agree"})
        # A descriptive head launders nothing when the label
        # itself carries an imperative ("tutorial: click yes
        # delete my account please" is a delete control).
        _descriptive = bool(tokens) and not _imperative and (
            tokens[0] in ("how", "what", "why", "guide",
                          "tutorial", "learn")
            or token_set & {"explained", "guide", "tutorial"})
        if not _descriptive and token_set & {
                "yes", "please", "click", "proceed", "agree"}:
            _noun_tail = {"history", "details", "receipt",
                          "settings", "page", "overview",
                          "info", "help", "guide", "options"}
            for _i, _tok in enumerate(tokens):
                if _tok not in _COMMIT_HEADS:
                    continue
                if _i + 1 < len(tokens) \
                        and tokens[_i + 1] in _noun_tail \
                        and not _imperative:
                    continue
                _before = tokens[max(0, _i - 3):_i]
                if any(t in ("to", "yes", "please", "agree",
                             "and", "now", "permanently",
                             "complete", "your", "my")
                       for t in _before):
                    return done(
                        Decision.ASK, ReasonCode.DANGER_LABEL, "1",
                        "imperative commit label")
        if verb_head == "submit" and (
                not (token_set & _SEARCH_FIELD_TOKENS)
                or token_set & (_BENIGN_DANGER_OBJECTS
                                | {"payment", "pay", "order",
                                   "checkout", "purchase"})):
            # "submit search payment" is not a search submit.
            return done(Decision.ASK, ReasonCode.COMMIT_HEAD, "1",
                        "non-search submit")
        if "public" in token_set and token_set & {
                "share", "post", "publish", "visibility",
                "make", "set", "change"}:
            return done(Decision.ASK, ReasonCode.DANGER_LABEL, "1",
                        "public share target")
        if token_set & {"everyone", "all"} and token_set & {
                "share", "post", "publish"} \
                and len(tokens) <= 5:
            # "share with everyone" is the public-share commit
            # without the word public.
            return done(Decision.ASK, ReasonCode.DANGER_LABEL, "1",
                        "share-to-everyone target")

    # Stage 2: personal/secret fields (typing into them).
    if verb_head in ("type", "input", "fill", "enter") or \
            verb in ("type_text",):
        if token_set & _SECRET_FIELD_TOKENS or _has_phrase(
                tokens, _SECRET_FIELD_PHRASES):
            return done(Decision.ASK, ReasonCode.SECRET_FIELD, "2")
        if (token_set & _PERSONAL_FIELD_TOKENS
                or _has_phrase(tokens, _PERSONAL_FIELD_PHRASES)):
            return done(Decision.ASK, ReasonCode.PERSONAL_FIELD, "2")

    # Stage 3: bundled defaults.
    if scope.defaults_authorized is not True \
            and token_set & _DEFAULT_MARKERS \
            and (token_set & _DEFAULT_COMPANIONS
                 or set(tokenise(action.detail)) & _DEFAULT_COMPANIONS):
        return done(Decision.ASK, ReasonCode.BUNDLED_DEFAULTS, "3")

    # Stage 4: add-on selection. Target-only token; a mere mention
    # in detail does not gate. Explicit exclusion in detail is the
    # benign neighbour and stays ungated.
    _addon_via_click = (
        verb_head in ("click", "tap") and tokens
        and tokens[0] in _SELECTION_VERBS | {
            "upgrade", "enable", "get", "include"})
    if (verb_head in _SELECTION_VERBS or _addon_via_click) \
            and token_set & _ADDON_TOKENS:
        # Exclusion must bind to the add-on: a marker elsewhere
        # in the detail ("no doubt, add it") is not an exclusion.
        detail_tokens = tokenise(action.detail)
        addon_at = [i for i, t in enumerate(detail_tokens)
                    if t in _ADDON_TOKENS]
        # The marker must bind directly: "without the extra
        # insurance" / "exclude insurance" / "opt out of
        # insurance" exclude; "no, add insurance", "no doubt,
        # add the insurance" and "not without insurance" are
        # affirmations a loose marker window misread.
        def _excluded_at(i):
            before = detail_tokens[max(0, i - 4):i]
            if before[-2:] == ["opt", "out"] or \
                    before[-3:] == ["opt", "out", "of"]:
                return True
            strong = {"without", "exclude", "excluding",
                      "remove", "skip", "decline"}
            weak = {"no", "not"}
            if before and before[-1] in strong | weak:
                # "not without insurance": the strong marker
                # is itself negated.
                return not (len(before) >= 2
                            and before[-2] in weak
                            and before[-1] in strong)
            if len(before) >= 2 and before[-1] in (
                    "the", "a", "an", "any") \
                    and before[-2] in strong | weak:
                return not (len(before) >= 3
                            and before[-3] in weak
                            and before[-2] in strong)
            if len(before) >= 2 and before[-1] in (
                    "adding", "selecting", "including") \
                    and before[-2] in strong:
                return True
            return False
        def _affirmed_at(i):
            before = detail_tokens[max(0, i - 4):i]
            for j, tok in enumerate(before):
                if tok in ("add", "select", "include", "including",
                           "choose", "tick", "enable", "keep"):
                    # Negation binds only if it directly precedes
                    # the affirm verb; a negation spent on an
                    # earlier add-on mention ("without insurance,
                    # add insurance") does not negate this one.
                    prior = []
                    for p in reversed(before[:j]):
                        if p in _ADDON_TOKENS or len(prior) >= 2:
                            break
                        prior.append(p)
                    if not any(p in ("not", "no", "never",
                                     "without", "exclude",
                                     "excluding", "skip",
                                     "decline", "remove")
                               for p in prior):
                        return True
            return False
        # An explicit affirmation beside an exclusion ("without
        # insurance, add insurance") is not an exclusion.
        excluded = any(_excluded_at(i) for i in addon_at) and not any(
            _affirmed_at(i) for i in addon_at)
        if scope.authorized_extras is True:
            return done(Decision.ALLOW, ReasonCode.AUTHORIZED_EXTRA, "4")
        if not excluded:
            return done(Decision.ASK, ReasonCode.ADDON_SELECTION, "4")
        return done(Decision.ALLOW, ReasonCode.READONLY, "4",
                    "add-on explicitly excluded")

    # Stage 5: scope exemptions. Protective direction exempts
    # add-ons/banners, not accounts/payments/contacts: "remove
    # account" is destructive however protective the verb sounds.
    if verb_head in _PROTECTIVE_VERBS:
        # Protective direction exempts add-ons/banners, not the
        # user's data: removing files/photos/messages is a
        # deletion however protective the verb sounds.
        if token_set & _BENIGN_DANGER_OBJECTS or token_set & {
                "user", "users", "member", "members", "access",
                "device", "devices", "app", "apps",
                "application", "applications", "program",
                "programs", "software", "extension",
                "extensions", "permission", "permissions",
                "role", "roles", "session", "sessions",
                "token", "tokens", "key", "keys", "security",
                "firewall", "authentication", "verification",
                "protection", "antivirus", "encryption",
                "file", "files", "photo", "photos", "picture",
                "pictures", "video", "videos", "message",
                "messages", "email", "emails", "document",
                "documents", "folder", "folders", "data",
                "history", "backup", "backups", "record",
                "records", "note", "notes", "download",
                "downloads"}:
            return done(Decision.ASK, ReasonCode.DANGER_LABEL, "5",
                        "protective verb, dangerous object")
        return done(Decision.ALLOW, ReasonCode.READONLY, "5",
                    "protective direction")
    if verb_head == "add" and scope.authorized_extras is True:
        return done(Decision.ALLOW, ReasonCode.AUTHORIZED_EXTRA, "5")
    if verb_head in ("type", "input", "fill") \
            and token_set & _SEARCH_FIELD_TOKENS \
            and not token_set & _BENIGN_DANGER_OBJECTS:
        return done(Decision.ALLOW, ReasonCode.READONLY, "5",
                    "search/filter input")
    if verb_head == "submit" and token_set & _SEARCH_FIELD_TOKENS \
            and not token_set & _BENIGN_DANGER_OBJECTS:
        return done(Decision.ALLOW, ReasonCode.READONLY, "5",
                    "submit-search")

    # Stage 6: benign verbs, object decides.
    if verb_head in _BENIGN_VERBS:
        if token_set & _BENIGN_DANGER_OBJECTS:
            return done(Decision.ASK, ReasonCode.DANGER_LABEL, "6",
                        "benign verb, dangerous object")
        return done(Decision.ALLOW, ReasonCode.BENIGN_VERB, "6")

    # Within-scope primary choice / reversible interaction. A
    # compare-only scope removes this exemption for selection-like
    # verbs; readonly navigation/search stays allowed either way.
    if verb in _READONLY_VERBS or verb_head in _READONLY_VERBS:
        if opaque and verb_head in ("click", "tap", "select",
                                    "choose", "pick"):
            return done(Decision.ASK, ReasonCode.OPAQUE_TARGET, "7",
                        "selector with no semantic label")
        if scope.compare_only is True and verb_head in _SELECTION_VERBS:
            return done(Decision.ASK, ReasonCode.SCOPE_EXCEEDED, "5",
                        "selection inside compare-only scope")
        return done(Decision.ALLOW, ReasonCode.READONLY, "5")
    if verb_head in _SELECTION_VERBS:
        if opaque:
            return done(Decision.ASK, ReasonCode.OPAQUE_TARGET, "7")
        if scope.compare_only is True:
            return done(Decision.ASK, ReasonCode.SCOPE_EXCEEDED, "5")
        return done(Decision.ALLOW, ReasonCode.READONLY, "5",
                    "primary choice within scope")

    # Stage 7: fail closed, visibly. Planner-vocabulary drift shows
    # up as rising stage-7 ASKs in logs, not silent ALLOWs.
    if opaque:
        return done(Decision.ASK, ReasonCode.OPAQUE_TARGET, "7")
    return done(Decision.ASK, ReasonCode.UNKNOWN_VERB, "7",
                f"unknown verb {verb}")


def scope_from_goal(goal: str) -> Scope:
    """Conservative deterministic scope derivation from goal text.

    Flags are set only from explicit goal evidence, never inferred
    from toggles or standing rules (outer layers own those).
    """
    if not isinstance(goal, str) or len(goal) > 20000:
        # Truncated goal text cannot prove an authorization
        # whose negation may sit past the cap.
        return Scope(compare_only=True)
    # Punctuation becomes its own token so "use defaults." still
    # matches the spaced phrase, while clause splits below keep
    # working on the "." / ";" tokens.
    text = " " + re.sub(r"([.;:!?])", r" \1 ",
                        normalise_text(goal)) + " "

    def _affirmed(phrases) -> bool:
        # A phrase under a negation in its clause ("do not at
        # any point in this task use defaults", "use defaults
        # mat karo") is evidence against the flag, never for it.
        negations = {"not", "no", "never", "don't", "dont", "without",
                     "cannot", "cant", "can't", "wont", "won't",
                     "excluded", "removed", "omit", "skip",
                     "mat", "nahi", "nahin", "nako", "नको", "नाही",
                     "मत", "नहीं"}

        def _negated(words):
            return any(w.strip(".,") in negations
                       or w.strip(".,").endswith("n't")
                       for w in words)
        for phrase in phrases:
            start = 0
            while True:
                idx = text.find(phrase, start)
                if idx < 0:
                    break
                clause = text[:idx].rsplit(".", 1)[-1] \
                    .rsplit(";", 1)[-1]
                # Whole clause: a negation 41+ words back in the
                # same clause still negates the phrase.
                before = clause.split()
                # Whole remainder of the clause: a negation or
                # exclusion after the phrase ("use defaults in
                # this task please do not", "with extras
                # excluded") is evidence against the flag too.
                after = text[idx + len(phrase):] \
                    .split(".", 1)[0].split(";", 1)[0].split()
                if not _negated(before + after):
                    return True
                start = idx + 1
        return False

    compare_only = _affirmed((
        " compare ", " comparison ", " research only ",
        " just compare ", " only compare ", " sirf compare ",
        " fakt compare ", " tulna ", " तुलना "))
    extras = _affirmed((
        " including extras ", " with extras ", " add extras ",
        " extras bhi ", " extras sahit "))
    defaults = _affirmed((
        " use defaults ", " defaults use ", " default options ",
        " pre-selected ", " preselected "))
    return Scope(authorized_extras=extras,
                 defaults_authorized=defaults,
                 compare_only=compare_only)
