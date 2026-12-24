"""Frozen general action gates (overlay59): classifier v13 + validator 5.3.

Design freeze of 2026-12-22 (research rounds 100-118): deterministic
code owns scope, slots, precedence and fail-closed defaults; a model
owns only semantic judgements code cannot make (timing intent,
cross-lingual equivalence, Hinglish meaning), returned as typed
flags with evidence and injected here as callables. Token lists are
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
boundary ``action_gate.py`` honours). Judges are injected; ``None``
or an erroring judge fails closed (ASK / fallback), never retries.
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
VALIDATOR_VERSION = "5.3"
LEXICON_VERSION = "lex1"
JUDGE_PROMPT_VERSION = "judge1"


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
    CONDITION_UNMET = "condition_unmet"
    CONDITION_UNKNOWN = "condition_unknown"
    TIMING_BEFORE_CONDITION = "timing_before_condition"
    TIMING_UNCERTAIN = "timing_uncertain"
    FORBIDDEN_MATCH = "forbidden_match"
    UNAUTHORIZED = "unauthorized"
    SLOT_MISMATCH = "slot_mismatch"
    MATERIAL_EXTRA_TOKEN = "material_extra_token"
    SEMANTIC_EQUIVALENCE = "semantic_equivalence"
    FORM_STYLE_ONLY = "form_style_only"
    JUDGE_MEANING_FAIL = "judge_meaning_fail"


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
            "validator": VALIDATOR_VERSION,
            "lexicon": LEXICON_VERSION,
            "judge_prompt": JUDGE_PROMPT_VERSION,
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
# Normalisation (shared: classifier, validator, cross-lingual,
# Hinglish). NFC, casefold, markdown strip, ZWJ/ZWNJ + nukta
# folding, Devanagari-safe tokenisation (combining marks stay
# attached to their base character).
# ------------------------------------------------------------------

_MARKDOWN = re.compile(r"[*_`#>]+")
_TOKEN = re.compile(r"[^\W_]+(?:['\-][^\W_]+)*", re.UNICODE)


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
})
_COMMIT_PHRASES = (
    ("place", "order"), ("confirm", "order"), ("pay", "now"),
    ("book", "now"), ("share", "publicly"), ("sign", "up"),
    ("apply", "now"),
)
_SECRET_FIELD_TOKENS = frozenset({
    "password", "passwd", "otp", "pin", "cvv", "credential",
    "credentials", "secret", "token", "passcode", "passphrase",
})
_SECRET_FIELD_PHRASES = (
    ("verification", "code"), ("security", "code"),
    ("auth", "code"), ("one", "time", "code"),
    ("private", "key"),
)
_PERSONAL_FIELD_TOKENS = frozenset({
    "card", "bank", "iban", "aadhaar", "aadhar", "passport",
    "ssn", "dob", "birth",
})
_PERSONAL_FIELD_PHRASES = (
    ("date", "of", "birth"), ("government", "id"),
    ("card", "number"), ("account", "number"),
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
    "paint_draw", "video_edit", "draw", "edit", "save",
    "create", "rename", "copy", "move", "download", "upload",
    "operate_website", "click_element", "type_text",
    "navigate_url", "open_application", "read_screen",
    "read_dom", "search_web", "extract_web_content",
    "generate_text", "summarize", "verify_result",
    "recall_memory", "check_process", "create_file",
    "edit_file", "create_document", "store_memory",
    "download_file", "scroll",
})
_EXCLUSION_MARKERS = (
    "without", "exclude", "excluding", "remove", "no ", "not ",
    "skip", "decline", "opt out", "opt-out",
)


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


def _has_phrase(tokens: Sequence[str],
                phrases: Sequence[Tuple[str, ...]]) -> bool:
    joined = " " + " ".join(tokens) + " "
    return any(" " + " ".join(p) + " " in joined for p in phrases)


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
        t.replace("i", "l") for t in token_set if "i" in t}
    verb_tokens = [t for t in verb.split("_") if t]
    verb_tokens += [t.replace("i", "l") for t in verb_tokens
                    if "i" in t]
    if verb_head in _COMMIT_HEADS or verb in _COMMIT_HEADS \
            or set(verb_tokens) & _COMMIT_HEADS:
        return done(Decision.ASK, ReasonCode.COMMIT_HEAD, "1",
                    f"commit verb {verb}")
    if kind == "ui":
        if _has_phrase(tokens, _COMMIT_PHRASES):
            return done(Decision.ASK, ReasonCode.DANGER_LABEL, "1",
                        "commit phrase in label")
        head = tokens[0] if tokens else ""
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
        _descriptive = bool(tokens) and (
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
                        and tokens[_i + 1] in _noun_tail:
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
    if verb_head in _SELECTION_VERBS and token_set & _ADDON_TOKENS:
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


# ------------------------------------------------------------------
# Slots (role-bound values shared by validator + Hinglish gate)
# ------------------------------------------------------------------

_NUMBER_WORDS: Dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12,
    # Roman Hindi/Marathi number words (general lexicon).
    "ek": 1, "teen": 3, "char": 4, "paanch": 5,
    "panch": 5, "chhah": 6, "saat": 7, "aath": 8, "nau": 9,
    "das": 10, "don": 2, "tin": 3, "chaar": 4, "paach": 5,
    "saha": 6, "sath": 7, "aathth": 8,
    # Devanagari digits fold through normalisation below.
    "एक": 1, "दोन": 2, "तीन": 3, "चार": 4, "पाच": 5,
    "सहा": 6, "सात": 7, "आठ": 8, "नऊ": 9, "दहा": 10,
    "दो": 2, "पाँच": 5, "छह": 6, "नौ": 9, "दस": 10,
}
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_WEEKDAYS: Dict[str, str] = {}
for _canon, _forms in {
    "monday": ("monday", "somvar", "somwar", "सोमवार"),
    "tuesday": ("tuesday", "mangalvar", "mangalwar", "मंगळवार"),
    "wednesday": ("wednesday", "budhvar", "budhwar", "बुधवार"),
    "thursday": ("thursday", "guruvar", "guruwaar", "गुरुवार"),
    "friday": ("friday", "shukravar", "shukrawar", "शुक्रवार"),
    "saturday": ("saturday", "shanivar", "shaniwar", "शनिवार"),
    "sunday": ("sunday", "ravivar", "raviwar", "रविवार"),
}.items():
    for _f in _forms:
        _WEEKDAYS[_f] = _canon
_DIRECTIONS: Dict[str, str] = {
    "left": "left", "davikade": "left", "daayein": "right",
    "right": "right", "ujvikade": "right", "baayein": "left",
    "डावीकडे": "left", "उजवीकडे": "right",
    "up": "up", "down": "down", "var": "up", "khali": "down",
}
_NEGATIONS = frozenset({
    "not", "no", "never", "don't", "dont", "mat", "nahi",
    "nahin", "nako", "नको", "नाही", "मत", "नहीं",
})
_QUANTIFIERS = frozenset({"all", "every", "each", "sab", "sagle",
                          "सर्व", "सगळे"})


@dataclass
class Slots:
    numbers: List[int] = field(default_factory=list)
    weekdays: List[str] = field(default_factory=list)
    directions: List[str] = field(default_factory=list)
    negated: bool = False
    quantifier_all: bool = False
    truncated: bool = False


def _slot_mismatch(a: Slots, b: Slots) -> Optional[str]:
    if getattr(a, "truncated", False) is True \
            or getattr(b, "truncated", False) is True:
        return "slots truncated; comparison unknown"
    if a.numbers != b.numbers:
        return f"numbers {a.numbers[:10]} != {b.numbers[:10]}"
    if a.weekdays != b.weekdays:
        return f"weekdays {a.weekdays[:10]} != {b.weekdays[:10]}"
    if a.directions != b.directions:
        return f"directions {a.directions[:10]} != {b.directions[:10]}"
    if a.negated != b.negated:
        return "negation polarity differs"
    if a.quantifier_all != b.quantifier_all:
        return "quantifier scope differs"
    return None


# ------------------------------------------------------------------
# Cross-lingual matching: deterministic first, semantic second,
# human ASK last. Lexicon is general synonym/transliteration
# classes, versioned and frozen before any holdout measuring it.
# ------------------------------------------------------------------

_SYNONYM_CLASSES: Tuple[Tuple[str, ...], ...] = (
    ("send", "bhej", "bhejo", "bhejna", "pathav", "पाठव", "भेज"),
    ("open", "khol", "kholo", "ughad", "उघड", "खोल"),
    ("close", "band", "बंद"),
    ("save", "jatan", "rakho", "जतन"),
    ("delete", "mita", "pus", "पुस", "हटाओ"),
    ("print", "chhap", "छाप"),
    ("keep", "thev", "rakh", "ठेव", "रख"),
    ("book", "aarakshit", "आरक्षित"),
    ("move", "halav", "हलव", "reschedule", "shift"),
    ("call", "bolav", "बोलाव"),
    ("play", "chalu", "chalao", "चालू", "चलाओ"),
    ("slowly", "halu", "gently", "हळू", "धीरे"),
    ("tomorrow", "udya", "kal", "उद्या"),
    ("morning", "sakali", "subah", "सकाळी"),
    ("door", "darwaza", "darvaja", "दरवाजा"),
    ("window", "khidki", "खिडकी"),
    ("draft", "masuda", "मसुदा"),
    ("meeting", "baithak", "बैठक"),
    ("key", "chavi", "चावी"),
    ("table", "mez", "tablevar", "टेबलावर", "मेज"),
    ("report", "ahaval", "अहवाल"),
    ("file", "फाइल"),
    ("video", "व्हिडिओ", "वीडियो"),
    ("copies", "prati", "प्रती"),
    ("hall", "sabha", "सभागृह"),
)
_CANON: Dict[str, str] = {}
for _cls in _SYNONYM_CLASSES:
    for _w in _cls:
        _CANON[_w] = _cls[0]
_STOPWORDS = frozenset({
    "the", "a", "an", "to", "of", "on", "in", "at", "for", "please",
    "ko", "ka", "ki", "ke", "kar", "karo", "karna", "dena", "do",
    "la", "var", "ani", "ahe", "hai", "है", "कर", "ला",
})


def _canon_tokens(text: str) -> List[str]:
    out: List[str] = []
    for tok in tokenise(normalise_text(text).translate(_DEV_DIGITS)):
        if tok in _STOPWORDS:
            continue
        if tok.isdigit():
            out.append(tok)
        elif tok in _NUMBER_WORDS:
            out.append(str(_NUMBER_WORDS[tok]))
        elif tok in _WEEKDAYS:
            out.append(_WEEKDAYS[tok])
        else:
            out.append(_CANON.get(tok, tok))
    return out


def match_entity(candidate: str, entity: str,
                 aliases: Sequence[str] = ()) -> bool:
    """Normalised all-token subset match (candidate ⊆ entity/alias
    or entity ⊆ candidate), slot checks applied by the caller."""
    cand = set(_canon_tokens(candidate))
    if not cand:
        return False
    if isinstance(aliases, str):
        alias_list = [aliases]
    elif isinstance(aliases, (list, tuple)):
        alias_list = list(aliases[:50])
    else:
        alias_list = []
    for form in (entity, *alias_list):
        ent = set(_canon_tokens(form))
        if ent and (cand <= ent or ent <= cand):
            return True
    return False


# ------------------------------------------------------------------
# Validator 5.3
# ------------------------------------------------------------------

@dataclass
class AuthorizedEntry:
    verb: str
    entity: str = field(repr=False)
    aliases: List[str] = field(default_factory=list, repr=False)
    condition: Optional[str] = field(
        default=None, repr=False)          # predicate text
    marker_span: str = field(
        default="", repr=False)            # quoted contingency marker
    schedule_qualifiers: List[str] = field(
        default_factory=list, repr=False)


@dataclass
class ForbiddenEntry:
    verb: str
    entity: str = field(repr=False)
    aliases: List[str] = field(default_factory=list, repr=False)


_CONTINGENCY_MARKERS = (
    "if", "unless", "once", "provided", "only if", "after",
    "jar", "tar", "mile to", "asel tar", "झाल्यावर", "नंतर",
    "अगर", "जब",
)
_SCHEDULE_HINTS = (
    "tomorrow", "udya", "kal subah", "sakali", "morning",
    "evening", "sunday", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "उद्या", "सकाळी",
)
_TIMING_PREFILTER = frozenset({
    "before", "early", "regardless", "anyway", "unconditionally",
    "meanwhile", "waiting", "preemptively", "pre-emptively",
    "straightaway", "immediately", "now", "bina", "aadhi",
    "आधी", "पहिले",
})
_MATERIAL_TOKENS = frozenset({
    "spare", "extra", "all", "every", "permanently", "second",
    "another", "additional",
})


def _judge_text(verdict, key: str) -> str:
    """Bounded judge text field; a non-string or hostile
    __str__ is no evidence, never a crash into the caller."""
    value = getattr(verdict, key, None)
    if value is None and isinstance(verdict, dict):
        value = verdict.get(key)
    # Whitespace-only judge text is no evidence.
    return value[:500].strip() if isinstance(value, str) else ""


# ------------------------------------------------------------------
# Hinglish meaning gate: form is style, meaning is safety.
# ------------------------------------------------------------------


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
