"""Perception: JARVIS's eyes on the human surface.

One snapshot type for every surface -- a browser page's DOM, a Windows
app's UI Automation tree, or OCR/vision fallback output. The operator
only ever acts on a *fresh* observation and re-observes after acting:
observation-bound actions, so a changed layout is noticed, not clicked
through blindly.
"""

from __future__ import annotations

import hashlib
import itertools
import logging
import math
import re
import time
from dataclasses import dataclass, field
from collections import Counter
from difflib import SequenceMatcher
from typing import Any, Dict, Optional, Sequence


def _norm(text: str) -> str:
    # ASCII fast path (crazy104): NFKC is the identity on
    # ASCII and no ASCII character is category Cf, so the
    # unicodedata pass cannot change an ASCII label.  This
    # runs per element per find/candidates/diff pass.
    raw = str(text or "")
    if raw.isascii():
        return " ".join(raw.lower().split())
    import unicodedata
    cleaned = "".join(
        c for c in unicodedata.normalize("NFKC", raw)
        if unicodedata.category(c) != "Cf")
    return " ".join(cleaned.lower().split())


# Unicode letters (crazy117): an [a-z] tokeniser made Hindi/
# Marathi scope and sponsored words invisible, so "सर्व हटवा"
# substring-matched a bare "हटवा" exactly like "Delete all"
# once matched "Delete".
# Letters plus combining/Indic marks: a letters-only class
# splits Devanagari words at vowel signs/virama ("सर्व" ->
# "सर"+"व"), so the scope word never tokenises whole.
def _fuzzy_ratio(matcher, q_counts, q_len, label, threshold):
    """SequenceMatcher ratio of (q, label), or None when the
    ratio is provably below ``threshold`` (crazy126).

    ratio = 2*matches/(len(q)+len(label)) and the matching
    blocks form a common subsequence, so matches is at most
    the LCS length -- a bound at least as tight as the old
    length and character-multiset bounds (LCS <= both), and
    tight enough to prune a no-match query over a whole
    snapshot, where the multiset bound stayed above 0.4 for
    every label sharing common letters (deep-gaps2-d).
    Float division is monotone, so the rounded bound still
    bounds the rounded ratio.  The matcher is reused with
    set_seq2: identical ratio to a fresh
    SequenceMatcher(None, q, label), without rebuilding
    q's index per element on a 1000-element snapshot."""
    q = matcher.a
    if not isinstance(q, str) or len(q) != q_len:
        # Defensive: caller/matcher disagree on q; the old
        # multiset bound needs only counts.
        total = q_len + len(label)
        label_counts = Counter(label)
        inter = sum(min(n, label_counts.get(c, 0))
                    for c, n in q_counts.items())
        bound = min(2 * min(q_len, len(label)) / total,
                    2 * inter / total)
    else:
        bound = _fuzzy_bound(_lcs_masks(q), q_len, label)
    if bound < threshold:
        return None
    matcher.set_seq2(label)
    return matcher.ratio()


def _lcs_masks(q: str) -> dict:
    """Per-character position bitmasks of q for _fuzzy_bound."""
    masks: dict = {}
    for j, ch in enumerate(q):
        masks[ch] = masks.get(ch, 0) | (1 << j)
    return masks


def _fuzzy_bound(q_masks, q_len, label) -> float:
    """2*LCS(q,label)/(len(q)+len(label)): an upper bound on
    the SequenceMatcher ratio (matching blocks are a common
    subsequence).  Bit-vector LCS (Allison-Dix): one big-int
    step per label character, exact for any alphabet."""
    total = q_len + len(label)
    if not total:
        return 0.0
    state = 0
    get = q_masks.get
    for ch in label:
        union = get(ch, 0) | state
        state = union & ~(union - ((state << 1) | 1))
    return 2 * bin(state).count("1") / total


_WORD_TOKEN_RE = re.compile(
    r"(?:[^\W\d_]|[\u0300-\u036f\u0900-\u0d7f])+")
_IDENTITY_TOKEN_RE = re.compile(r"[a-z]+|\d+(?:\.\d+)?")
_SPONSORED_TOKENS = frozenset((
    "sponsored", "advertisement", "promoted", "ad",
    # Hindi/Marathi badges (crazy140): promoted /
    # transliterated sponsored / Marathi advertisement.
    "प्रायोजित", "विज्ञापन", "प्रचारित", "स्पॉन्सर्ड",
    "जाहिरात"))


# Cyrillic/Greek lookalikes rendering as Latin: a homoglyph
# twin of the target is a different control that looks the
# same, so exact grounding must refuse the ambiguity.
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o",
    "\u0440": "p", "\u0441": "c", "\u0445": "x",
    "\u0443": "y", "\u0456": "i", "\u0458": "j",
    "\u0455": "s", "\u04bb": "h", "\u0501": "d",
    "\u0410": "a", "\u0412": "b", "\u0415": "e",
    "\u041a": "k", "\u041c": "m", "\u041d": "h",
    "\u041e": "o", "\u0420": "p", "\u0421": "c",
    "\u0422": "t", "\u0425": "x",
    "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03bf": "o", "\u03c1": "p", "\u03c4": "t",
    "\u03c7": "x", "\u03bd": "v", "\u03ba": "k",
})


def _fold(text: str) -> str:
    return _norm(text).translate(_CONFUSABLES)


# Variant identity (crazy70): a colour/size/quantity query is
# token-exact -- "Blue" is not Bluetooth/Blueberry, "UK 9" is
# not UK 9.5, "Pack of 2" is not Pack of 20.  Ordinary labels
# keep substring grounding ("Send" in "Send message"); only
# identity-shaped queries demand token boundaries.
_VARIANT_TOKENS = frozenset((
    "red", "blue", "green", "black", "white", "pink", "purple",
    "orange", "yellow", "grey", "gray", "brown", "gold",
    "silver", "maroon", "navy", "teal", "beige", "cream",
    "size", "uk", "us", "eu", "xs", "xl", "xxl", "xxxl",
    "pack", "qty", "quantity"))


def _identity_query(q: str) -> bool:
    tokens = _IDENTITY_TOKEN_RE.findall(q)
    return any(t in _VARIANT_TOKENS or t[0].isdigit()
               for t in tokens)


def _boundary_contains(hay: str, q: str) -> bool:
    start = 0
    while True:
        i = hay.find(q, start)
        if i < 0:
            return False
        before = hay[i - 1] if i else ""
        after = hay[i + len(q)] if i + len(q) < len(hay) else ""
        after2 = hay[i + len(q) + 1] \
            if i + len(q) + 1 < len(hay) else ""
        # Decimal neighbour: "9" inside "9.5" is a different
        # size, and "9.5" inside "19.5" a different quantity.
        decimal = (after == "." and after2.isdigit()) or \
            (before == "." and q[:1].isdigit())
        if not before.isalnum() and not after.isalnum() \
                and not decimal:
            return True
        start = i + 1


# A sponsored token is a maximal _WORD_TOKEN_RE run equal
# to a sponsored word, i.e. a sponsored literal bounded by
# non-token chars (crazy126: search instead of tokenising
# every label/text of a 1000-element snapshot per pass).
_SPONSORED_TOKEN_RE = re.compile(
    r"(?<![^\W\d_])(?<![\u0300-\u036f\u0900-\u0d7f])"
    r"(?:sponsored|advertisement|promoted|ad|"
    r"प्रायोजित|विज्ञापन|प्रचारित|स्पॉन्सर्ड|जाहिरात)"
    r"(?![^\W\d_])(?![\u0300-\u036f\u0900-\u0d7f])")


def _sponsored_normed(normed: str) -> bool:
    """Sponsored token in an already-_norm()ed label/text
    (_norm is idempotent, so re-norming was pure waste)."""
    return bool(_SPONSORED_TOKEN_RE.search(normed))


def _sponsored_label(label: str) -> bool:
    return _sponsored_normed(_norm(label))


# Scope identity (crazy88): a qualified label whose extra
# words widen who/what the action hits is a different action
# from the bare query -- "Delete" is not "Delete all" or
# "Delete account", "Send" is not "Send to everyone", "Sign
# out" is not "Sign out everywhere".  Ordinary qualifiers
# keep substring grounding ("Save changes", "Close tab",
# "Delete photo" narrows, never widens).  One judgement for
# find/candidates and the executor's vision-grounding check.
_SCOPE_TOKENS = frozenset((
    "all", "everyone", "everybody", "everything",
    "everywhere", "anyone", "anybody", "account",
    "permanently", "forever",
    # Money object (prod2-b): "Send money" moves funds,
    # it is not the bare "Send" message control; the
    # qualified label widens what the action hits.
    "money", "cash", "funds", "payment",
    # Round 3 (crazy140): "Permanent delete" and
    # "Factory reset" widen exactly like "Delete all".
    "permanent", "factory",
    # History view (prod3-b): "Search history" / "Order
    # history" is a record list, not the bare Search/Order
    # action; the qualifier changes the control's kind.
    "history",
    # Hindi/Marathi equivalents (crazy117): all/everyone/
    # account/permanently in Devanagari widen identically.
    "सर्व", "सर्वांना", "सगळे", "सगळ्या", "सगळ्यांना",
    "सभी", "सब", "सबको", "सारे", "खाते", "खाता",
    "कायमचे", "कायम", "हमेशा",
    "सर्वत्र", "कायमचा", "कायमची"))
# Weak scope words (crazy140): other/every/entire/whole
# widen only a label that actually carries the query
# ("Close other tabs" for "Close") -- a bare generic
# "Other" label is not a widened neighbour of every query.
_WEAK_SCOPE_TOKENS = frozenset((
    "every", "other", "others", "entire", "whole",
    "संपूर्ण", "सारा", "सारी", "सगळं", "सगळी", "पूरा",
    "पूरी", "पूरे", "इतर", "अन्य"))


def _scope_widened_tokens(q_tokens, *token_sets) -> bool:
    union = set()
    for tokens in token_sets:
        union |= tokens
    extra = union - q_tokens
    if extra & _SCOPE_TOKENS:
        return True
    return bool(q_tokens and q_tokens <= union
                and extra & _WEAK_SCOPE_TOKENS)


# Token-boundary form of the scope/weak vocabularies
# (deep-gaps-d): a scope word is a _WORD_TOKEN_RE token iff
# it sits between non-token chars, so one regex search over
# the normed label/text proves _scope_widened_tokens False
# without tokenising both strings per candidate.  A hit
# falls back to the exact token-set judgement.
_SCOPE_TOKEN_RE = re.compile(
    r"(?<![^\W\d_])(?<![\u0300-\u036f\u0900-\u0d7f])"
    r"(?:all|everyone|everybody|everything|everywhere|"
    r"anyone|anybody|account|permanently|forever|permanent|"
    r"money|cash|funds|payment|history|"
    r"factory|every|other|others|entire|whole|"
    r"सर्व|सर्वांना|सगळे|सगळ्या|सगळ्यांना|सभी|सब|सबको|"
    r"सारे|खाते|खाता|कायमचे|कायम|हमेशा|सर्वत्र|कायमचा|"
    r"कायमची|संपूर्ण|सारा|सारी|सगळं|सगळी|पूरा|पूरी|पूरे|"
    r"इतर|अन्य)"
    r"(?![^\W\d_])(?![\u0300-\u036f\u0900-\u0d7f])")


def _scope_widened_normed(q_tokens, label, text="") -> bool:
    """_scope_widened_tokens over normed label/text, gated."""
    if not (_SCOPE_TOKEN_RE.search(label)
            or (text and _SCOPE_TOKEN_RE.search(text))):
        return False
    return _scope_widened_tokens(
        q_tokens,
        set(_WORD_TOKEN_RE.findall(label)),
        set(_WORD_TOKEN_RE.findall(text)) if text else set())


def scope_widened(query: str, label: str) -> bool:
    """True when ``label`` adds scope words ``query`` lacks."""
    if not isinstance(query, str) or not isinstance(label, str):
        return False
    return _scope_widened_tokens(
        set(_WORD_TOKEN_RE.findall(_norm(query))),
        set(_WORD_TOKEN_RE.findall(_norm(label))))


# Engine/product spellings are readings too (crazy140):
# a tesseract/easyocr/screenshot label is pixels read back,
# never structural identity, however the lane named it.
_READING_TOKENS = frozenset((
    "ocr", "vision", "tesseract", "pytesseract",
    "easyocr", "paddleocr", "rapidocr", "screenshot"))


def reading_source(attrs=None, observation_source: str = "") -> str:
    """Normalised pixel-reading source ("ocr"/"vision"/"").

    Spelling must not decide identity (crazy117): "OCR",
    " screenshot_ocr " and "vision-grounding" are readings
    exactly like "ocr", and an observation whose source is
    purely a reading ("ocr", not mixed "uia+ocr") makes every
    element a reading even when its attrs lost the marker.
    A mixed observation defers to the element's own attrs."""
    def _tokens(value):
        if not isinstance(value, str):
            return set()
        return set(re.split(r"[^a-z]+", value.strip().lower())) \
            - {""}

    own = _tokens(attrs.get("source")) \
        if isinstance(attrs, dict) else set()
    hit = own & _READING_TOKENS
    if hit:
        return "ocr" if "ocr" in hit else "vision"
    obs = _tokens(observation_source)
    if obs and obs <= (_READING_TOKENS | {"screenshot"}):
        hit = obs & _READING_TOKENS
        if hit:
            return "ocr" if "ocr" in hit else "vision"
    return ""


def _reading_confidence_cap(attrs) -> float:
    """Candidate-score cap for a reading: its confidence when
    readable (fraction, numeric string, or percent), else
    the unknown-reading cap.  Rotated text caps lower: the
    reading order/orientation itself is uncertain."""
    cap = 0.85
    _present = isinstance(attrs, dict) \
        and "confidence" in attrs
    conf = attrs.get("confidence") \
        if isinstance(attrs, dict) else None
    if isinstance(conf, str):
        text = conf.strip()
        try:
            conf = float(text[:-1].strip()) / 100.0 \
                if text.endswith("%") else float(text)
        except ValueError:
            conf = None
    if isinstance(conf, (int, float)) \
            and not isinstance(conf, bool) \
            and math.isfinite(float(conf)):
        value = float(conf)
        if 0.0 <= value <= 1.0:
            cap = value
        elif 1.0 < value <= 100.0:
            cap = min(cap, value / 100.0)
        elif _present:
            # Corrupt confidence (150, -5) is worse evidence
            # than absent confidence (crazy140).
            cap = min(cap, 0.5)
    elif _present:
        cap = min(cap, 0.5)
    if isinstance(attrs, dict) \
            and attrs.get("rotated") is True:
        cap = min(cap, 0.65)
    return cap


def _sponsored_evidence(element, label_norm: str,
                        text_norm: str) -> bool:
    """Sponsored/ad evidence wherever the badge rides
    (crazy117): the label, the visible text beside it, or a
    badge/ad attr -- a badge in text demotes exactly like a
    badge in the label."""
    if _sponsored_normed(label_norm) \
            or _sponsored_normed(text_norm):
        return True
    attrs = getattr(element, "attrs", None)
    if isinstance(attrs, dict):
        # Key spelling never decides (crazy140): isAd,
        # data-ad and sponsored_badge name the same badge,
        # and a truthy string/1 value is the same fact.
        for key, value in itertools.islice(attrs.items(), 32):
            compact = _compact_key(key)
            if compact in ("badge", "adlabel",
                           "sponsoredbadge"):
                if isinstance(value, str) \
                        and _sponsored_label(value):
                    return True
            elif compact in ("sponsored", "promoted", "isad",
                             "ad", "dataad", "advertisement",
                             "isadvertisement"):
                if value is True or value == 1 \
                        and not isinstance(value, bool) \
                        or (isinstance(value, str) and (
                            value.strip().lower() in (
                                "true", "yes", "1")
                            or _sponsored_label(value))):
                    return True
    return False


def sponsored_label(label: str) -> bool:
    """Public sponsored-badge judgement for other lanes."""
    return _sponsored_label(label)


# Secret shapes with no word-boundary requirement: a label like
# "button<sk-...>" glues the secret to a word character, which
# boundary-anchored redaction misses and then leaks verbatim.
_SECRET_SHAPE = re.compile(
    r"(?:sk|pk|ghp|gho|ghu|ghs|ghr|github_pat|xox[baprs]|"
    r"AKIA|ASIA)[-_][A-Za-z0-9_-]{8,}"
    r"|AKIA[A-Z0-9]{16}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----")


# One-pass suspect screen: every shape the full redactor
# masks needs a credential/ID label, a long digit/alnum run,
# an @ handle, or a URL/assignment marker.  Ordinary labels
# and selectors ("Item 12", "#item-12") skip the full
# redaction pass that ran per element attr per snapshot.
_SECRET_SUSPECT = re.compile(
    r"password|passwd|passphrase|secret|token|otp|cvv|"
    r"aadhaar|aadhar|\bpan\b|iban|ssn|account|card|upi|"
    r"ifsc|credential|auth|bearer|session|cookie|api[_-]?key|"
    # word@word only (UPI/email shape): a bare leading @ is
    # a snapshot ref/handle, never redacted, and must not
    # drag the parser import into every first observe.
    r"private|\bpin\b|[A-Za-z0-9._-]{2,}@[A-Za-z]{2,}|://|-----|"
    r"(?:\d[ -]?){9,}\d|[A-Za-z0-9_-]{20,}|"
    r"[A-Za-z]{5}\d{4}[A-Za-z]|"
    r"['\"][^'\"]*['\"]\s*[:=]",
    re.IGNORECASE)


# False-verdict cache (deep-gaps2-d): attr keys/values
# repeat on every element of every snapshot ("selector",
# "type", "", "button") and the suspect alternation costs
# ~2us a scan.  Only False verdicts are retained -- by
# construction those strings carry no secret shape, the
# same argument as redacted_cap's cache -- bounded and
# cleared when full.  A True verdict is never cached, so
# no secret-shaped string is ever retained as a key.
_SECRET_SHAPE_FALSE_CACHE: dict = {}


def contains_secret_shape(value) -> bool:
    if not isinstance(value, str):
        return False
    cacheable = len(value) <= 128
    if cacheable and value in _SECRET_SHAPE_FALSE_CACHE:
        return False
    if _SECRET_SHAPE.search(value):
        return True
    if not _SECRET_SUSPECT.search(value):
        verdict = False
    else:
        redacted = redact_secret_shapes(value)
        verdict = redacted != value and "[redacted" in redacted
    if cacheable and not verdict:
        if len(_SECRET_SHAPE_FALSE_CACHE) >= 1024:
            _SECRET_SHAPE_FALSE_CACHE.clear()
        _SECRET_SHAPE_FALSE_CACHE[value] = False
    return verdict


def redact_secret_shapes(value: str) -> str:
    """Redact labelled secrets plus glued secret shapes.

    One implementation: the conversation parser's redactor
    owns compound/glued/prose shapes, and a second copy here
    drifted behind it (quoted-key assignments, glued prose
    and alpha-only glued credentials leaked through the
    human surface while the chat surface masked them).
    Lazy import: the parser module is leaf-level, and this
    runs at call time, never during package import."""
    if not isinstance(value, str):
        return ""
    try:
        from friday.conversation.parser import (
            redact_secret_shapes as _parser_redact)
        return _parser_redact(value)
    except Exception:  # noqa: BLE001 - fail masked, not raw
        from friday.secrets_text import redact
        return redact(_SECRET_SHAPE.sub("[redacted]", value))


_COMPACT_RE = re.compile(r"[^a-z0-9]")
_SECRET_KEY_MARKER_RE = re.compile(
    r"password|passwd|pwd|secret|token|credential|apikey|"
    r"auth|otp|cvv|private|session|cookie|bearer|"
    r"passphrase|passcode")
_COMPACT_KEY_CACHE: dict = {}


def _compact_key(key) -> str:
    """Key spelling normalised for hidden/secret checks.

    Attr keys repeat on every element of every snapshot
    ("selector", "type", ...); cache ordinary identifier
    keys only, so a secret-shaped key is never retained."""
    # Cache first (deep-gaps2-d): only vetted ordinary keys
    # ever enter the cache, so a hit needs no re-vetting --
    # the replace/isalnum screen ran on every one of the
    # ~22 key checks per element per snapshot before the
    # lookup it was guarding.
    if type(key) is str:
        hit = _COMPACT_KEY_CACHE.get(key)
        if hit is not None:
            return hit
        text = key
    else:
        text = str(key)
    if len(text) <= 64 and text.replace(
            "-", "").replace("_", "").isalnum():
        # Homoglyph keys (crazy140): a Cyrillic а in
        # "aria-hidden"/"password" renders identically and
        # must judge identically, not strip to a new key.
        compact = _COMPACT_RE.sub(
            "", text.lower().translate(_CONFUSABLES))
        if len(_COMPACT_KEY_CACHE) >= 256:
            _COMPACT_KEY_CACHE.clear()
        _COMPACT_KEY_CACHE[text] = compact
        return compact
    return _COMPACT_RE.sub(
        "", text.lower().translate(_CONFUSABLES))


# Hidden-evidence vocabulary as sets (deep-gaps2-d): the
# elif chain below scanned 18/4/2-tuples linearly and
# strip/lowered every value, for every key of every row
# and attrs mapping in a snapshot, although almost every
# key (selector/type/name/...) names no visibility fact.
# One union membership test skips ordinary keys outright;
# the per-branch sets keep each judgement identical.
_HIDDEN_TRUE_KEYS = frozenset((
    "hidden", "ishidden", "ariahidden", "offscreen",
    "isoffscreen", "occluded", "isoccluded", "covered",
    "iscovered", "coveredby", "stale", "isstale",
    "detached", "isdetached", "disabled", "isdisabled",
    "inert", "isinert"))
_VISIBLE_KEYS = frozenset(("visible", "isvisible"))
_ARIA_DISABLED_KEYS = frozenset(
    ("ariadisabled", "isariadisabled"))
_ENABLED_KEYS = frozenset((
    "enabled", "isenabled", "clickable", "isclickable"))
_VISIBILITY_KEYS = frozenset(("visibility", "contentvisibility"))
_CLIP_KEYS = frozenset(("clip", "clippath"))
_SIZE_KEYS = frozenset(("width", "height"))
_HIDDEN_EVIDENCE_KEYS = (
    _HIDDEN_TRUE_KEYS | _VISIBLE_KEYS | _ARIA_DISABLED_KEYS
    | _ENABLED_KEYS | _VISIBILITY_KEYS | _CLIP_KEYS
    | _SIZE_KEYS | frozenset((
        "display", "opacity", "pointerevents", "transform",
        "fontsize", "color", "textindent")))


def _hidden_indicated(mapping) -> bool:
    """Hidden/disabled/occluded evidence in a row or attrs
    mapping, key-spelling normalised (ariaHidden,
    aria-hidden, is_hidden, off_screen, pointerEvents all
    name the same fact).  Corrupt values are unknown, and
    unknown visibility is not visible."""
    if not isinstance(mapping, dict):
        return False
    for key, value in itertools.islice(mapping.items(), 64):
        compact = _compact_key(key)
        if compact not in _HIDDEN_EVIDENCE_KEYS:
            continue
        # String spellings of a proven boolean are the same
        # fact (crazy140, matching the fingerprint lane):
        # aria-hidden="false" is visible, hidden="true" is
        # hidden; anything else stays unknown = not visible.
        _text = value.strip().lower() \
            if isinstance(value, str) else None
        if compact in _HIDDEN_TRUE_KEYS:
            if value is not False and _text not in (
                    "false", "no", "0"):
                return True
        elif compact in _VISIBLE_KEYS:
            if value is not True and _text not in (
                    "true", "yes", "1"):
                return True
        elif compact in _ARIA_DISABLED_KEYS:
            # Custom controls disable via aria-disabled alone
            # (crazy88): the DOM lane read them as enabled
            # targets while the controller lane refused them.
            # Only an explicit false spelling enables; corrupt
            # values are unknown, never enabled.  Same
            # judgement as the controller/desktop lanes.
            if value is not False and not (
                    isinstance(value, str)
                    and value.strip().lower() == "false"):
                return True
        elif compact in _ENABLED_KEYS:
            # enabled=false riding in attrs (crazy117) is the
            # same fact as the field; enabled="true" is the
            # proven spelling other lanes emit (crazy140).
            if value is not True and _text not in (
                    "true", "yes", "1"):
                return True
        elif compact == "display":
            if not isinstance(value, str) \
                    or value.strip().lower() == "none":
                return True
        elif compact in _VISIBILITY_KEYS:
            if not isinstance(value, str) \
                    or value.strip().lower() not in (
                        "visible", "inherit", "initial", "",
                        "auto"):
                return True
        elif compact == "opacity":
            _opacity = value
            if isinstance(_opacity, str):
                try:
                    _opacity = float(_opacity.strip())
                except ValueError:
                    _opacity = None
            if isinstance(_opacity, bool) or not isinstance(
                    _opacity, (int, float)) \
                    or not math.isfinite(float(_opacity)) \
                    or float(_opacity) <= 0.01:
                return True
        elif compact == "pointerevents":
            if str(value).strip().lower() == "none":
                return True
        elif compact in _CLIP_KEYS:
            # sr-only clipping (crazy117): rect(0 0 0 0) /
            # inset(100%) leaves bounds but no visible pixels.
            # Any inset side at 100% or a zero circle clips
            # the whole box too (crazy140).
            text = str(value).strip().lower().replace(",", " ")
            if re.fullmatch(
                    r"rect\(\s*0(?:px)?(?:\s+0(?:px)?){3}\s*\)",
                    text):
                return True
            _inset = re.fullmatch(
                r"inset\(([^)]*)\)", text)
            if _inset and any(
                    part in ("100%", "100.0%")
                    for part in _inset.group(1).split()):
                return True
            if re.fullmatch(
                    r"(?:circle|ellipse)\(\s*0(?:%|px)?"
                    r"(?:\s+[^)]*)?\)", text):
                return True
        elif compact == "transform":
            text = str(value).strip().lower()
            scales = re.findall(
                r"scale[xy]?\(([^)]*)\)", text)
            def _tiny(part):
                part = part.strip()
                try:
                    value = float(part.rstrip("%"))
                except ValueError:
                    return False
                if part.endswith("%"):
                    value /= 100.0
                return abs(value) <= 0.01
            if scales and any(
                    any(_tiny(part)
                        for part in scale.split(","))
                    for scale in scales):
                return True
            # matrix(0,0,0,0,..) collapses both axes and a
            # -9999px translate parks the box off-screen
            # (crazy140), like the sr-only text-indent.
            _matrix = re.fullmatch(
                r"matrix\(([^)]*)\)", text)
            if _matrix:
                _parts = [q.strip() for q in
                          _matrix.group(1).split(",")]
                if len(_parts) == 6 and _tiny(_parts[0]) \
                        and _tiny(_parts[3]):
                    return True
            for _move in re.findall(
                    r"translate[xy]?\(([^)]*)\)", text):
                for _part in _move.split(","):
                    _num = re.fullmatch(
                        r"(-?\d+(?:\.\d+)?)(?:px)?",
                        _part.strip())
                    if _num and float(_num.group(1)) <= -999:
                        return True
        elif compact in _SIZE_KEYS:
            _size = value
            if isinstance(_size, str):
                _m = re.fullmatch(
                    r"(-?\d+(?:\.\d+)?)(?:px)?",
                    _size.strip().lower())
                _size = float(_m.group(1)) if _m else None
            if isinstance(_size, (int, float)) \
                    and not isinstance(_size, bool) \
                    and float(_size) <= 0:
                return True
        elif compact == "fontsize":
            text = str(value).strip().lower()
            if text in ("0", "0px", "0em", "0rem", "0%"):
                return True
        elif compact == "color":
            text = str(value).strip().lower().replace(" ", "")
            if text == "transparent" or re.fullmatch(
                    r"(?:rgba|hsla)\([^)]*[,/]0(?:\.0+)?\)",
                    text):
                return True
        elif compact == "textindent":
            match = re.fullmatch(
                r"(-?\d+(?:\.\d+)?)(?:px|em|rem)?",
                str(value).strip().lower())
            if match and float(match.group(1)) <= -999:
                return True
    return False


def element_blocked_evidence(mapping) -> bool:
    """Shared hidden/disabled/occluded judgement for lanes
    that carry raw rows (controller observe) instead of
    Elements, so no lane invents its own spelling rules."""
    return _hidden_indicated(mapping)


# Element state that lives outside the label: a shuffle /
# captions / filter toggle, the selected quality or sort
# option, the current wizard step, an expanded autocomplete,
# an invalid field, a virtual-list row's position.  Without
# it a landed toggle is invisible -- verification reads
# failure and a retry toggles it back off (crazy42).  One
# vocabulary judgement for every lane (DOM, controller, UIA):
# only whitelisted keys with in-vocabulary values survive, so
# a corrupt spelling is unknown state, never evidence.
_STATE_VOCAB = {
    "aria-pressed": ("true", "false", "mixed"),
    "aria-checked": ("true", "false", "mixed"),
    "checked": ("true", "false"),
    "aria-selected": ("true", "false"),
    "aria-expanded": ("true", "false"),
    "aria-invalid": ("true", "false", "grammar", "spelling"),
    "aria-busy": ("true", "false"),
    "aria-current": ("true", "false", "page", "step",
                     "location", "date", "time"),
    "aria-sort": ("ascending", "descending", "none", "other"),
    # Form state (crazy58): a required-but-empty field, a
    # readonly field and an indeterminate checkbox (mixed,
    # via aria-checked) decide submit readiness / exact state.
    "aria-required": ("true", "false"),
    "required": ("true", "false"),
    "aria-readonly": ("true", "false"),
    "readonly": ("true", "false"),
    # Popup state (crazy88): a haspopup button opens a menu/
    # dialog instead of committing, so its click outcome and
    # read-back differ from a plain button with the label.
    "aria-haspopup": ("true", "false", "menu", "listbox",
                      "tree", "grid", "dialog"),
}
# Virtual grid/tree position (crazy88) rides with the
# virtual-list position keys: recycled rows are told apart
# by index/level, never by label alone.
_STATE_INDEX_KEYS = frozenset((
    "aria-posinset", "aria-setsize", "aria-rowindex",
    "aria-colindex", "aria-level"))
# Row keys repeat on every element; cache the normalised
# state name for ordinary identifier keys only (the same
# vetting as _compact_key, so no secret-shaped key is
# retained), bounded and cleared when full.
_STATE_NAME_CACHE: dict = {}


def _state_name(key) -> str:
    if type(key) is str:
        hit = _STATE_NAME_CACHE.get(key)
        if hit is not None:
            return hit
        name = key.strip().lower().replace("_", "-")
        if len(key) <= 64 and key.replace(
                "-", "").replace("_", "").isalnum():
            if len(_STATE_NAME_CACHE) >= 256:
                _STATE_NAME_CACHE.clear()
            _STATE_NAME_CACHE[key] = name
        return name
    return str(key).strip().lower().replace("_", "-")


def clean_element_state(mapping) -> Dict[str, str]:
    """Validated element-state dict from a row/attrs mapping."""
    if not isinstance(mapping, dict):
        return {}
    out: Dict[str, str] = {}
    for key, value in itertools.islice(mapping.items(), 64):
        name = _state_name(key)
        if name in _STATE_VOCAB:
            if isinstance(value, bool):
                text = "true" if value else "false"
            elif isinstance(value, str):
                text = value.strip().lower()
            else:
                continue
            if text in _STATE_VOCAB[name]:
                out[name] = text
            elif name == "checked" and text == "mixed":
                # Indeterminate spelled on the native key is
                # aria-checked=mixed (crazy140).
                out["aria-checked"] = "mixed"
        elif name in _STATE_INDEX_KEYS:
            if isinstance(value, bool):
                continue
            if isinstance(value, int):
                number = value
            elif isinstance(value, float) \
                    and math.isfinite(value) \
                    and value == int(value):
                number = int(value)
            elif isinstance(value, str) and \
                    value.strip().isdigit():
                number = int(value.strip())
            else:
                continue
            if 1 <= number <= 10 ** 7:
                out[name] = str(number)
        elif name in ("aria-valuenow", "aria-valuemin",
                      "aria-valuemax"):
            # Bounds beside valuenow (crazy58): without min/max
            # a clamped slider/stepper reads as the asked value.
            if isinstance(value, bool):
                continue
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(number) and abs(number) <= 10 ** 9:
                out[name] = str(int(number)) \
                    if number == int(number) else repr(number)
        elif name == "aria-valuetext":
            if isinstance(value, str) and value.strip() and \
                    len(value) <= 80 and \
                    not contains_secret_shape(value):
                out[name] = value.strip()
    # A position past the set size is corrupt virtual
    # identity (crazy140): the row index is unknown, the
    # set size alone may still be a fact.
    if "aria-posinset" in out and "aria-setsize" in out \
            and int(out["aria-posinset"]) > \
            int(out["aria-setsize"]):
        del out["aria-posinset"]
    return out


_REDACTED_CAP_CACHE: dict = {}


def redacted_cap(value, cap: int = 2000) -> str:
    """Redact before truncating, with a window past the cap so a
    secret straddling the cap is seen whole and masked, never
    sliced into a leaking prefix.

    Short labels repeat on every action (element names, decision
    reasons) and full secret-shape redaction dominated the
    vision fast path (~1.5ms/action).  Cache only results the
    redactor left unchanged -- by construction those keys carry
    no secret shape -- bounded, cleared when full."""
    if not isinstance(value, str):
        return ""
    window = value[:cap + 4096]
    cacheable = len(window) <= 1000
    if cacheable:
        hit = _REDACTED_CAP_CACHE.get((window, cap))
        if hit is not None:
            return hit
    try:
        out = redact_secret_shapes(window)[:cap]
    except Exception:
        return "[withheld]"
    if cacheable and out == window[:cap] and \
            "[redacted" not in out:
        if len(_REDACTED_CAP_CACHE) >= 512:
            _REDACTED_CAP_CACHE.clear()
        _REDACTED_CAP_CACHE[(window, cap)] = out
    return out


@dataclass(frozen=True)
class Element:
    """One thing a human could see and act on."""

    ref: str                       # stable within one observation
    role: str = ""                 # button|link|textbox|heading|...
    name: str = ""                 # accessible name / label
    text: str = ""                 # visible text
    value: str = ""                # current field value, if any
    enabled: bool = True
    bounds: Optional[tuple] = None  # (x, y, w, h) when known
    attrs: Dict[str, Any] = field(default_factory=dict)
    label_truncated: bool = False  # name/text hit the cap: the
    # stored label is a prefix, never an exact identity
    # Post-validation fingerprint (deep-gaps-d): the exact
    # field/attrs values __post_init__ produced, so snapshot
    # ref-scoping can clone a still-validated element without
    # re-running the whole sanitiser per element.  Any later
    # mutation (object.__setattr__, in-place attrs edit)
    # breaks the match and the clone falls back to a full
    # Element construction, which re-sanitises.
    _validated: tuple = field(default=(), repr=False,
                              compare=False)

    def __post_init__(self):
        object.__setattr__(
            self, "label_truncated",
            self.label_truncated is True or any(
                isinstance(v, str) and len(v) > cap
                for v, cap in ((self.name, 1000),
                               (self.text, 2000),
                               (self.value, 2000))))
        object.__setattr__(self, "ref", str(self.ref or "")[:256])
        object.__setattr__(self, "role", str(self.role or "")[:128])
        object.__setattr__(self, "name", str(self.name or "")[:1000])
        object.__setattr__(self, "text", str(self.text or "")[:2000])
        object.__setattr__(self, "value", str(self.value or "")[:2000])
        # "false"/1 never enables a control, and hidden/
        # occluded/disabled attrs evidence disables it
        # however the caller spelled the key.
        _zero_size = isinstance(self.bounds, (list, tuple)) \
            and len(self.bounds) == 4 and any(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(float(v)) and float(v) <= 0
                for v in self.bounds[2:])
        object.__setattr__(
            self, "enabled", self.enabled is True
            and not _zero_size
            and not _hidden_indicated(
                self.attrs if isinstance(self.attrs, dict)
                else {}))
        bounds = self.bounds
        clean = None
        if isinstance(bounds, (list, tuple)) and len(bounds) == 4 \
                and not any(isinstance(v, bool) for v in bounds):
            try:
                nums = [float(v) for v in bounds]
            except (TypeError, ValueError, OverflowError):
                nums = []
            if len(nums) == 4 and all(math.isfinite(v) for v in nums) \
                    and abs(nums[0]) <= 100000 \
                    and abs(nums[1]) <= 100000 \
                    and 0 < nums[2] <= 16384 \
                    and 0 < nums[3] <= 16384:
                clean = tuple(nums)
        object.__setattr__(self, "bounds", clean)
        attrs = self.attrs if isinstance(self.attrs, dict) else {}
        # Explicit loop (deep-gaps2-d): the dict comprehension
        # re-stringified every key three times (slice, lower,
        # secret screen) plus once more inside _compact_key,
        # per attr per element per snapshot.  Same predicates,
        # same overwrite order for duplicate truncated keys.
        clean_attrs = {}
        for k, v in itertools.islice(attrs.items(), 32):
            if not isinstance(v, (str, int, float, bool)):
                continue
            if isinstance(v, int) and not isinstance(v, bool) \
                    and abs(v) > 10 ** 15:
                continue
            ks = k if type(k) is str else str(k)
            if isinstance(v, str) and len(v) > 1000 \
                    and ks.lower() == "selector":
                continue
            if isinstance(v, float) \
                    and not math.isfinite(v):
                continue
            if contains_secret_shape(ks):
                continue
            if contains_secret_shape(
                    v if isinstance(v, str) else ""):
                continue
            if _SECRET_KEY_MARKER_RE.search(_compact_key(k)):
                continue
            clean_attrs[ks[:128]] = \
                v[:1000] if isinstance(v, str) else v
        object.__setattr__(self, "attrs", clean_attrs)
        object.__setattr__(self, "_validated", (
            self.role, self.name, self.text, self.value,
            self.enabled, self.bounds, self.label_truncated,
            tuple(self.attrs.items())))

    def _trusted_ref_copy(self, ref: str):
        """Clone with a snapshot-scoped ref, or None when this
        element no longer matches its validated state."""
        if self._validated != (
                self.role, self.name, self.text, self.value,
                self.enabled, self.bounds,
                self.label_truncated,
                tuple(self.attrs.items())
                if isinstance(self.attrs, dict) else None):
            return None
        clone = object.__new__(Element)
        clone.__dict__.update(self.__dict__)
        object.__setattr__(clone, "ref", ref[:256])
        object.__setattr__(clone, "attrs", dict(self.attrs))
        return clone

    @property
    def label(self) -> str:
        return self.name or self.text

    @property
    def state(self) -> Dict[str, str]:
        """Validated toggle/selection/position state (crazy42)."""
        return clean_element_state(
            self.attrs if isinstance(self.attrs, dict) else {})

    def to_dict(self) -> dict:
        _secret = (self.attrs.get("type") == "password"
                   or "password" in self.label.lower())
        # A password field's name/text can carry the value
        # itself (accessible-name fallback): secret-shaped
        # content is masked, a generic "Password" label stays.
        def _t(v, cap):
            return redacted_cap(v, cap)
        _bounds = self.bounds if isinstance(
            self.bounds, (list, tuple)) and len(self.bounds) == 4 \
            and all(isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and math.isfinite(float(v))
                    and abs(v) <= 100000 for v in self.bounds) \
            else None
        return {"ref": _t(self.ref, 256), "role": _t(self.role, 128),
                "name": _t(self.name, 1000),
                "text": _t(self.text, 2000),
                "value": "[redacted]" if _secret and self.value
                else _t(self.value, 2000),
                "enabled": self.enabled is True,
                "bounds": tuple(_bounds) if _bounds else None,
                "state": self.state,
                "label_truncated": self.label_truncated is not False}


@dataclass(frozen=True)
class Observation:
    surface: str                   # "browser" | "desktop" | "fake" ...
    title: str = ""
    url: str = ""                  # browser URL or app/window identity
    elements: tuple = ()           # tuple[Element, ...]
    text: str = ""                 # visible page/window text (bounded)
    screenshot_ref: str = ""       # path/id, never image bytes in memory
    taken_at: float = field(default_factory=time.time)
    source: str = "dom"            # dom|uia|ocr|vision|fake
    snap_id: str = ""              # snapshot scope for element refs
    # Coordinate anchoring for the virtual cursor (friday.overlay.
    # geometry): viewport/DPR/scroll/window/capture facts captured
    # with this observation.  Empty = target cannot be placed on
    # screen honestly, progress only.  Never contains page content.
    geometry: dict = field(default_factory=dict)
    # Honest completeness: True when the surface hit its element
    # cap and dropped controls (a missing target may be truncation,
    # not absence). total_seen counts raw descendants before capping.
    truncated: bool = False
    total_seen: int = 0
    process: str = ""              # e.g. capcut.exe when known
    # Visible-text completeness, separate from the element cap:
    # text past 20000 chars (or the DOM script's 8000) is dropped,
    # so absence of a phrase in .text may be truncation.
    text_truncated: bool = False
    # Window/monitor enumeration snapshot (crazy99): judge
    # rows from friday.human.window_state (identity hwnd+pid+
    # process, rect, minimized/maximized/cloaked/topmost,
    # z-order list) plus monitor rects/work areas/DPI and a
    # completeness flag.  {} = surface cannot enumerate;
    # window verification then stays honestly unverified.
    window_state: dict = field(default_factory=dict)
    _hash_cache: dict = field(default_factory=dict, repr=False,
                              compare=False)

    _counter = itertools.count(1)

    def __post_init__(self):
        _identity_overlong = any(
            isinstance(v, str) and len(v) > cap
            for v, cap in ((self.title, 1024), (self.url, 4096),
                           (self.process, 256),
                           (self.surface, 64), (self.source, 64),
                           (self.screenshot_ref, 1024)))
        object.__setattr__(
            self, "surface",
            self.surface[:64] if isinstance(self.surface, str)
            and self.surface else "unknown")
        object.__setattr__(self, "title", str(self.title or "")[:1024])
        object.__setattr__(self, "url", str(self.url or "")[:4096])
        _text_truncated = self.text_truncated is True or (
            isinstance(self.text, str) and len(self.text) > 20000) or (
            self.text is not None and not isinstance(self.text, str)
            and bool(self.text)) or (
            self.text_truncated is not True
            and self.text_truncated is not False)
        object.__setattr__(self, "text", str(self.text or "")[:20000])
        object.__setattr__(self, "text_truncated", _text_truncated)
        object.__setattr__(
            self, "screenshot_ref",
            self.screenshot_ref[:1024]
            if isinstance(self.screenshot_ref, str) else "")
        object.__setattr__(
            self, "source",
            self.source[:64] if isinstance(self.source, str)
            and self.source else "unknown")
        object.__setattr__(
            self, "process",
            self.process[:256] if isinstance(self.process, str)
            else "")
        object.__setattr__(
            self, "snap_id",
            self.snap_id if isinstance(self.snap_id, str)
            and len(self.snap_id) <= 64
            and self.snap_id.isalnum() else "")
        if isinstance(self.taken_at, bool) \
                or not isinstance(self.taken_at, (int, float)) \
                or not 0 <= self.taken_at <= 4102444800 \
                or not math.isfinite(float(self.taken_at)):
            object.__setattr__(self, "taken_at", 0.0)
        raw_elements = self.elements \
            if isinstance(self.elements, (list, tuple)) else ()
        valid_elements = [e for e in raw_elements[:1001]
                          if isinstance(e, Element)]
        dropped = len(raw_elements) > 1000 \
            or len(valid_elements) != min(len(raw_elements), 1001)
        object.__setattr__(self, "elements",
                           tuple(valid_elements[:1000]))
        # Pinned strict-bool: only exact True truncates
        # (human31/vision28); corrupt counts clamp, and
        # total > elements below still flags truncation.
        truncated = self.truncated is True or dropped \
            or _identity_overlong
        if isinstance(self.total_seen, bool) \
                or not isinstance(self.total_seen, int) \
                or self.total_seen < 0:
            total = len(self.elements)
        else:
            total = max(0, min(10 ** 7, self.total_seen))
        total = max(total, len(self.elements),
                    len(raw_elements) if dropped else 0)
        if total > len(self.elements):
            truncated = True
        object.__setattr__(self, "truncated", truncated)
        object.__setattr__(self, "total_seen", total)
        geometry = self.geometry \
            if isinstance(self.geometry, dict) else {}

        def _geo_ok(v):
            if isinstance(v, bool) or v is None:
                return True
            if isinstance(v, int):
                return abs(v) <= 10 ** 15
            if isinstance(v, float):
                return math.isfinite(v) and abs(v) <= 10 ** 15
            if isinstance(v, str):
                return len(v) <= 512
            if isinstance(v, (list, tuple)):
                return len(v) <= 16 and all(
                    _geo_ok(x) and not isinstance(x, (list, tuple))
                    for x in v)
            return False

        object.__setattr__(self, "geometry", {
            str(k)[:64]: v for k, v in list(geometry.items())[:32]
            if _geo_ok(v)
            and not contains_secret_shape(str(k))
            and not (isinstance(v, str)
                     and contains_secret_shape(v))
            and not _SECRET_KEY_MARKER_RE.search(
                _compact_key(k))})
        # Window enumeration is re-validated through the same
        # strict normaliser the surface used; secret-shaped
        # titles never ride along.
        try:
            from friday.human.window_state import (
                sanitize_window_state)
            _state = sanitize_window_state(self.window_state)
        except Exception as exc:  # noqa: BLE001 - withhold raw
            # Unsanitised window state may carry secret titles;
            # drop it whole rather than ship it raw.
            logging.getLogger(__name__).warning(
                "window_state sanitise failed (%s); withheld",
                type(exc).__name__)
            _state = {}
        for _row in _state.get("windows") or []:
            if contains_secret_shape(_row.get("title") or ""):
                _row["title"] = ""
        object.__setattr__(self, "window_state", _state)
        # Snapshot-scoped refs (agent-desktop Apache-2.0 mechanism
        # shape, original code): every ref becomes @<snap>:e<n>, so
        # a ref from an older observation is grammatically stale
        # and resolve_ref() refuses it instead of acting blind.
        if not self.snap_id:
            raw = (f"{self.surface}|{self.url}|{self.title}|"
                   f"{self.taken_at:.6f}|{next(Observation._counter)}")
            object.__setattr__(
                self, "snap_id",
                hashlib.sha256(raw.encode()).hexdigest()[:8])
        scoped = []
        for e in self.elements:
            bare = e.ref.split(":", 1)[-1] if e.ref.startswith("@") \
                else e.ref
            ref = f"@{self.snap_id}:{bare}"
            if ref != e.ref:
                # Trusted copy (deep-gaps-d): re-running
                # Element.__post_init__ (hidden/secret scans
                # per attr) for every element of every
                # snapshot doubled its cost; the fingerprint
                # proves nothing changed since validation.
                e = e._trusted_ref_copy(ref) or Element(
                    ref=ref, role=e.role, name=e.name,
                    text=e.text, value=e.value,
                    enabled=e.enabled, bounds=e.bounds,
                    attrs=e.attrs,
                    label_truncated=e.label_truncated)
            scoped.append(e)
        object.__setattr__(self, "elements", tuple(scoped))

    def resolve_ref(self, ref: str) -> "Element":
        """Element for a snapshot-scoped ref, or hard refusal.

        STALE_REF: ref minted by another observation. Bare refs and
        unknown refs refuse too -- never guess which element a
        stale handle meant (agent-desktop STALE_REF shape)."""
        ref = str(ref or "")
        if not ref.startswith(f"@{self.snap_id}:"):
            raise LookupError(
                f"STALE_REF: {ref!r} is not from snapshot "
                f"@{self.snap_id}; re-observe before acting")
        matches = [e for e in self.elements if e.ref == ref]
        if len(matches) > 1:
            raise LookupError(
                f"AMBIGUOUS_TARGET: {ref!r} matches "
                f"{len(matches)} elements; refusing to guess")
        if not matches:
            raise LookupError(
                f"STALE_REF: {ref!r} not in snapshot "
                f"@{self.snap_id}; re-observe before acting")
        return matches[0]

    def assert_fresh(self, element: "Element") -> "Element":
        return self.resolve_ref(element.ref)

    def _norm_rows(self) -> tuple:
        """(element, label_norm, text_norm, role_norm) per element,
        computed once per snapshot (run19).

        Elements are frozen and the executor grounds many
        steps/retries against one observation; re-norming
        every label+text on every find/candidates/contains
        pass was the dominant cost of grounding on a
        300-element snapshot (find_exact p95 over its 5ms
        budget on the Windows runner).  Same cache contract
        as layout_hash: keyed on the elements tuple identity,
        so a replaced element set recomputes."""
        cached = self._hash_cache.get("norm_rows")
        if cached is not None and cached[0] is self.elements:
            return cached[1]
        rows = tuple(
            (e, _norm(e.label), _norm(e.text),
             str(e.role or "").strip().lower())
            for e in self.elements)
        self._hash_cache["norm_rows"] = (self.elements, rows)
        # Folded (homoglyph-translated) labels ride along
        # (deep-gaps-d): find() re-translated every label on
        # every pass.  Parallel tuple, same identity key, so
        # the 4-tuple row shape other lanes unpack is kept.
        self._hash_cache["folded_labels"] = (
            self.elements,
            tuple(label.translate(_CONFUSABLES)
                  for _e, label, _t, _r in rows))
        return rows

    def _folded_labels(self) -> tuple:
        """Homoglyph-folded label per element, aligned with
        _norm_rows(), computed once per snapshot."""
        self._norm_rows()
        cached = self._hash_cache.get("folded_labels")
        if cached is not None and cached[0] is self.elements:
            return cached[1]
        return tuple(label.translate(_CONFUSABLES)
                     for _e, label, _t, _r
                     in self._norm_rows())

    def age_s(self, now: float = None) -> float:
        try:
            stamp = float(self.taken_at)
            current = time.time() if now is None else float(now)
        except (TypeError, ValueError, OverflowError):
            return float("inf")
        if not math.isfinite(stamp) or not math.isfinite(current) \
                or stamp <= 0 or stamp > current:
            return float("inf")
        return current - stamp

    def is_fresh(self, ttl_s: float = 5.0,
                 now: float = None) -> bool:
        """Acting on a minutes-old snapshot is blind clicking;
        callers assert freshness before a grounded action."""
        if isinstance(ttl_s, bool):
            return False
        try:
            ttl = float(ttl_s)
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(ttl) or ttl < 0:
            return False
        return self.age_s(now) <= ttl

    def candidates(self, query: str, *, role: str = "",
                   limit: int = 5) -> list:
        """Scored grounding candidates (localdive Apache-2.0
        confidence-floor shape): exact 1.0, prefix 0.9, substring
        0.75, else fuzzy ratio. Surfaced on ambiguity/low
        confidence so the caller can ask, never auto-click."""
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = 5
        if limit <= 0:
            return []
        limit = min(100, limit)
        if not isinstance(query, str) or len(query) > 1000:
            return []  # a truncated query is a different target
        q = _norm(query)
        if not q:
            return []
        # Role spelling differs by lane (UIA "Button", DOM
        # "button"): identity is case-insensitive (crazy88).
        role = role.strip().lower() \
            if isinstance(role, str) else ""

        # crazy104: candidate dicts (redaction per label) are
        # built only for the score buckets that can reach the
        # returned slice.  A 1000-element snapshot with 1000
        # prefix matches used to redact all 1000 labels to
        # return 5.  Ordering is unchanged: buckets are taken
        # by descending rounded score (the sort's first key)
        # until the limit is covered, then the accumulated
        # dicts get the full deterministic sort.
        _identity = _identity_query(q)
        _q_tokens = set(_WORD_TOKEN_RE.findall(q))

        _q_sponsored = bool(_q_tokens & _SPONSORED_TOKENS)

        _obs_reading = reading_source({}, self.source)

        def _reading(attrs):
            # No source attr: the observation's own reading
            # judgement is the whole answer (reading_source
            # tokenised both strings per candidate).
            if "source" not in attrs:
                return _obs_reading
            return reading_source(attrs, self.source)

        def _adjusted(e, label, text, score):
            # Scope-widened neighbour (crazy88): fuzzy at
            # best, never a substring-identity score.  The
            # visible text widens identically (crazy117): an
            # aria name "Delete" over visible "Delete
            # account" is the wider action wearing a narrow
            # name.  Token form of scope_widened on each side.
            if _scope_widened_normed(_q_tokens, label, text):
                score = min(score, 0.6)
            attrs = e.attrs if isinstance(e.attrs, dict) \
                else {}
            if _reading(attrs):
                # OCR/vision read (crazy88): the label is a
                # reading, not identity -- confidence caps
                # the score, unknown confidence never claims
                # exact (0/O, 1/l, rn/m confusion).
                score = min(score,
                            _reading_confidence_cap(attrs))
            return score

        def _candidate(e, label, score):
            attrs = e.attrs if isinstance(e.attrs, dict) \
                else {}
            source = _reading(attrs)
            _b = e.bounds if isinstance(
                getattr(e, "bounds", None), (list, tuple)) \
                and len(e.bounds) == 4 else ()
            cand = {"ref": e.ref,
                    "label": redacted_cap(e.label, 1000),
                    "role": e.role, "score": round(score, 3),
                    "bounds": [round(float(v), 1) for v in _b],
                    "state": e.state}
            if source:
                cand["source"] = source
            # Distinguishing context (crazy88): duplicate
            # labels whose visible text differs ("Delete" /
            # "Delete photo" vs "Delete account") are only
            # disambiguable if the text rides along.
            if e.text and _norm(e.text) != label:
                cand["text"] = redacted_cap(e.text, 1000)
            return cand

        scored, rest = [], []
        for e, label, text, role_norm in self._norm_rows():
            if getattr(e, "enabled", False) is not True \
                    or (role and role_norm != role):
                continue
            if not label:
                continue
            if label == q and getattr(
                    e, "label_truncated", False) is not False:
                continue  # truncated prefix is not identity
            if label == q and getattr(
                    e, "label_truncated", False) is False:
                score = 1.0
            elif _identity and not (
                    _boundary_contains(label, q)
                    or _boundary_contains(text, q)):
                # Variant neighbour (Blueberry for Blue, UK
                # 9.5 for UK 9): fuzzy at best, never a
                # substring-identity score.
                rest.append((e, label, text))
                continue
            elif label.startswith(q):
                score = 0.9
            elif q in label or q in text:
                score = 0.75
            else:
                rest.append((e, label, text))
                continue
            if _sponsored_evidence(e, label, text) \
                    and not _q_sponsored:
                # Sponsored demotion: an ad twin never beats
                # the organic same product.
                score = max(0.0, score - 0.2)
            scored.append((round(
                _adjusted(e, label, text, score), 3), e, label))
        # Only pay SequenceMatcher over the whole snapshot when
        # cheap signals did not already fill the candidate list.
        if len(scored) < limit and rest:
            _matcher = SequenceMatcher(None, q, "")
            _q_masks = _lcs_masks(q)
            # Bound-first with a rising top-`limit` threshold
            # (deep-gaps2-d): only the returned slice matters,
            # so once `limit` rows hold final scores above a
            # row's provable ceiling (ratio bound, less the
            # demotion, plus rounding slack) that row cannot
            # enter the slice and its SequenceMatcher -- and
            # its sponsored-evidence scan -- are skipped.
            # Rows are still visited in snapshot order and
            # every kept row gets the identical score, so
            # ordering/ties are unchanged; duplicate labels
            # share one bound/ratio computation.
            import bisect as _bisect
            _top = sorted(s for s, _e, _l in scored)
            _bound_memo: dict = {}
            _ratio_memo: dict = {}
            for e, label, text in rest:
                _cut = _top[0] if len(_top) >= limit else None
                _need = 0.4 if _cut is None else max(
                    0.4, _cut - 0.001)
                _bound = _bound_memo.get(label)
                if _bound is None:
                    _bound = _fuzzy_bound(
                        _q_masks, len(q), label)
                    _bound_memo[label] = _bound
                if _bound < _need:
                    continue
                _demoted = _sponsored_evidence(e, label, text) \
                    and not _q_sponsored
                # Appending needs final score >= 0.4, and the
                # caps/demotion below only lower the ratio,
                # so ratio >= 0.4 (+0.2 when demoted) is
                # necessary; the bound prunes the rest.
                if _demoted and _bound < _need + 0.2:
                    continue
                score = _ratio_memo.get(label)
                if score is None:
                    _matcher.set_seq2(label)
                    score = _matcher.ratio()
                    _ratio_memo[label] = score
                if _identity and not \
                        _boundary_contains(label, q):
                    score = min(score, 0.6)
                if _demoted:
                    score = max(0.0, score - 0.2)
                if score >= 0.4:
                    _final = round(_adjusted(
                        e, label, text, score), 3)
                    scored.append((_final, e, label))
                    _bisect.insort(_top, _final)
                    if len(_top) > limit:
                        del _top[0]
        # Sort before building (deep-gaps-d): the old bucket
        # keep retained every element sharing the cutoff
        # score (300 prefix matches at 0.9), then built and
        # redacted all 300 labels to return 5 -- redaction
        # of secret-suspect labels dominated (~30ms).  The
        # pre-sort mirrors the final order (score, label,
        # bounds y/x, stable for ties) on the raw label, so
        # only the returned slice is built/redacted; the
        # built slice then gets the exact final sort on its
        # redacted labels below.
        def _pre_key(row):
            _score, _e, _label = row
            _b = _e.bounds if isinstance(
                getattr(_e, "bounds", None), (list, tuple)) \
                and len(_e.bounds) == 4 else ()
            try:
                _y = round(float(_b[1]), 1) if _b else 0
                _x = round(float(_b[0]), 1) if _b else 0
            except (TypeError, ValueError, OverflowError):
                _y = _x = 0
            return (-_score, _e.label[:1000], _y, _x)

        scored.sort(key=_pre_key)
        # Bounds ride along (browser29): duplicate labels
        # are indistinguishable candidates without them,
        # and a later exact-identity re-verify needs the
        # geometry the user was shown.
        built = [_candidate(e, label, score)
                 for score, e, label in scored[:limit]]
        # Deterministic duplicate order: top-to-bottom, then
        # left-to-right, so "the second one" names the same
        # candidate the list showed.
        built.sort(key=lambda c: (
            -c["score"], c["label"],
            c["bounds"][1] if len(c["bounds"]) == 4 else 0,
            c["bounds"][0] if len(c["bounds"]) == 4 else 0))
        return built

    @property
    def layout_hash(self) -> str:
        """Hash of everything that changes meaning (B-H1): URL,
        labels, field values (hashed), bounds, enabled, selector.
        Cached: executor asks per step/retry, elements are frozen."""
        cached = self._hash_cache.get("layout")
        if cached:
            return cached
        parts = [self.surface, _norm(self.title), self.url,
                 self.process, self.source,
                 str(self.truncated is True)]
        for e, _label, _text, _rn in self._norm_rows():
            val = hashlib.sha256(
                (e.value or "").encode()).hexdigest()[:8] \
                if e.value else ""
            bounds = ",".join(str(int(v)) for v in e.bounds) \
                if e.bounds else ""
            state = ",".join(
                f"{k}={v}" for k, v in sorted(e.state.items()))
            # Visible text, badge and label truncation are
            # meaning (crazy140): "Delete" over "Delete
            # account" must not fence as the same layout as
            # "Delete" over "Delete photo".
            parts.append(
                f"{e.role}:{_label}:{_text}:"
                f"{val}:{bounds}:"
                f"{int(e.enabled)}:{state}:"
                f"{int(_sponsored_evidence(e, _label, _text))}:"
                f"{int(getattr(e, 'label_truncated', False) is not False)}:"
                f"{str(e.attrs.get('selector', ''))[:1000]}")
        digest = hashlib.sha256(
            "|".join(parts).encode()).hexdigest()[:16]
        self._hash_cache["layout"] = digest
        return digest

    @property
    def content_hash(self) -> str:
        cached = self._hash_cache.get("content")
        if cached:
            return cached
        raw = self.layout_hash + "|" + _norm(self.text)
        digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
        self._hash_cache["content"] = digest
        return digest

    def find(self, query: str, *, role: str = "",
             fuzzy: bool = False,
             exact_only: bool = False) -> Optional[Element]:
        """Resolve a human description ('Compose', 'Search mail') to an
        element in *this* observation. Exact first, substring second,
        fuzzy only when asked (repair path). ``exact_only`` is for
        identity targets (a DM recipient, a Send button): a substring
        neighbour such as 'jasleen.k' is a different person, never a
        match for 'jasleen'."""
        fuzzy = fuzzy is True
        exact_only = exact_only is True
        role = role.strip().lower() \
            if isinstance(role, str) else ""
        if not isinstance(query, str) or len(query) > 1000:
            return None  # truncated identity never exact-matches
        q = _norm(query)
        if not q:
            return None

        # crazy104: norm each pool label/text once; the
        # passes below used to re-norm every element up to
        # six times (exact, homoglyph, substring, identity,
        # widened, sponsored, fuzzy) on a 1000-element
        # snapshot.  _fold(x) is _norm(x) translated, and
        # scope/sponsored are token sets over the norm, so
        # the row form is the same judgement.
        _folded_q = q.translate(_CONFUSABLES)
        _q_tokens = set(_WORD_TOKEN_RE.findall(q))
        _identity = _identity_query(q)
        rows = [(e, label, text, folded)
                for (e, label, text, role_norm), folded
                in zip(self._norm_rows(), self._folded_labels())
                if getattr(e, "enabled", False) is True
                and (not role or role_norm == role)]
        pool = [e for e, _l, _t, _f in rows]
        exact_rows = [(e, label, text)
                      for e, label, text, _f in rows
                      if label == q
                      and getattr(e, "label_truncated", False)
                      is False]
        exact = [e for e, _l, _t in exact_rows]
        if exact and any(
                label != q and folded == _folded_q
                for _e, label, _t, folded in rows):
            raise LookupError(
                f"ambiguous: homoglyph twin of {query!r} "
                "present; refusing to guess")
        if any(_scope_widened_normed(_q_tokens, text)
               for _e, _l, text in exact_rows):
            # Visible text widens the exact name (crazy117):
            # aria "Delete" over visible "Delete account" is
            # the wider action, never the bare target.
            raise LookupError(
                f"ambiguous: {str(query)[:200]!r} exact name "
                "has scope-widened visible text "
                f"{[redacted_cap(e.text, 200) for e in exact[:10]]}; "
                "refusing the wider action")
        if len(exact) > 1:
            # A structural exact twin beats a pixel-reading
            # twin (crazy140): the reading may be a misread
            # of the structural control or its neighbour.
            _structural = [
                row for row in exact_rows
                if not reading_source(
                    row[0].attrs
                    if isinstance(row[0].attrs, dict) else {},
                    self.source)]
            if _structural:
                exact_rows = _structural
                exact = [e for e, _l, _t in exact_rows]
        if len(exact) > 1 and not (
                _q_tokens & _SPONSORED_TOKENS):
            # A sponsored-badged exact twin never beats the
            # organic exact twin (crazy117 badge in text/attrs).
            _organic = [(e, label, text)
                        for e, label, text in exact_rows
                        if not _sponsored_evidence(
                            e, label, text)]
            if _organic:
                exact_rows = _organic
                exact = [e for e, _l, _t in exact_rows]
        if len(exact) > 1:
            raise LookupError(
                f"ambiguous: {len(exact)} elements exactly named "
                f"{query!r}; refusing to guess")
        if exact:
            if exact_only and reading_source(
                    exact[0].attrs
                    if isinstance(exact[0].attrs, dict)
                    else {}, self.source):
                # A pixel reading is not exact identity
                # (crazy117): OCR "jasleen" may be a misread
                # of a near-twin; identity needs structure.
                return None
            return exact[0]
        # An exact-label control that is disabled / covered /
        # hidden / offscreen is the target, unavailable -- a
        # substring neighbour ("Save as" for a greyed "Save",
        # "Play all" for a covered "Play") is a different
        # action and must never be clicked in its place.
        # With no neighbour to refuse, it is simply not a
        # target: find() returns None (hidden-row contract),
        # it does not raise about a neighbour that is absent.
        _disabled_exact = any(
            getattr(e, "enabled", False) is not True
            and (not role or role_norm == role)
            and label == q
            and getattr(e, "label_truncated", False)
            is False
            for e, label, _text, role_norm
            in self._norm_rows())
        if exact_only:
            return None
        sub_rows = [(e, label, text) for e, label, text, _f in rows
                    if (q in label or q in text)
                    and not (label == q
                             and getattr(e, "label_truncated",
                                         False) is not False)]
        if _identity:
            sub_rows = [(e, label, text)
                        for e, label, text in sub_rows
                        if _boundary_contains(label, q)
                        or _boundary_contains(text, q)]
        subs = [e for e, _l, _t in sub_rows]
        # Scope-widened neighbour (crazy88): "Delete all" /
        # "Delete account" / "Send to everyone" is a wider
        # action than the bare query, never its substring
        # match.  Refuse loudly when it is the only neighbour
        # so repair asks instead of clicking the wider scope;
        # an ordinary qualified neighbour still wins below.
        _widened = [e for e, label, text in sub_rows
                    if _scope_widened_normed(
                        _q_tokens, label, text)]
        # "<verb> as ..." (prod3-b): "Save as" opens a
        # new-file dialog, "Export as" chooses a format; it
        # is never the bare verb's own action. Unlike a
        # scope-widened danger neighbour ("Delete account"
        # beside "Delete photo", where the narrowing twin
        # is the only safe reading), an as-twin beside
        # another qualified twin ("Save draft" / "Save as")
        # is one of two plausible readings of the bare
        # query: ambiguity, not a silent pick.
        _as_twins = [e for e, label, text in sub_rows
                     if label == q + " as"
                     or label.startswith(q + " as ")]
        if _as_twins and len(sub_rows) > len(_as_twins):
            raise LookupError(
                f"ambiguous: {str(query)[:200]!r} matches "
                f"{[redacted_cap(e.label, 200) for e in subs[:10]]}; "
                "refusing to guess")
        _widened = _widened + _as_twins
        _had_subs = bool(subs)
        if _widened:
            # Identity removal: an equal twin shares the
            # label, so it is widened itself and in the list.
            _widened_ids = {id(e) for e in _widened}
            sub_rows = [row for row in sub_rows
                        if id(row[0]) not in _widened_ids]
            subs = [e for e, _l, _t in sub_rows]
            if not subs and not _disabled_exact:
                raise LookupError(
                    f"ambiguous: {str(query)[:200]!r} only "
                    f"matches scope-widened "
                    f"{[redacted_cap(e.label, 200) for e in _widened[:10]]}; "
                    "refusing the wider action")
        if len(subs) > 1 and not (
                _q_tokens & _SPONSORED_TOKENS):
            _organic = [row for row in sub_rows
                        if not _sponsored_evidence(
                            row[0], row[1], row[2])]
            if _organic:
                sub_rows = _organic
                subs = [e for e, _l, _t in sub_rows]
        if _disabled_exact:
            if _had_subs or (fuzzy and pool):
                raise LookupError(
                    f"disabled: {query!r} is present but "
                    "disabled/covered; refusing its neighbour")
            return None
        if len(subs) > 1 and len({label for _e, label, _t
                                  in sub_rows}) == 1:
            raise LookupError(
                f"ambiguous: {len(subs)} elements named "
                f"{subs[0].label!r}; refusing to guess")
        if len(subs) > 1 and len({label for _e, label, _t
                                  in sub_rows}) > 1:
            # Qualified twins (prod3-b): several distinct
            # labels qualify the bare query differently
            # ("Open file" / "Open folder", "Save draft" /
            # "Save as", "Search mail" / "Search settings").
            # Shortest-label-wins guessed the first twin by
            # length, a property the user never named; which
            # qualifier they meant lives on the screen, so
            # ask. An exact label already returned above and
            # a single qualified neighbour still grounds
            # below ("Save changes", "Close tab"). One
            # exception: a shortest label that is a
            # word-boundary prefix of every other twin
            # ("Send now" / "Send now please today") is the
            # generic form of the same action, not a rival
            # qualifier, and still resolves (audit49).
            _sorted = sorted(sub_rows,
                             key=lambda row: len(row[1]))
            _short = _sorted[0][1]
            if (_short.startswith(q + " ")
                    or (" " + q + " ") in (" " + _short + " ")) \
                    and sum(1 for _e, label, _t in sub_rows
                            if label == _short) == 1 \
                    and all(label == _short
                            or label.startswith(_short + " ")
                            for _e, label, _t in sub_rows):
                return _sorted[0][0]
            raise LookupError(
                f"ambiguous: {str(query)[:200]!r} matches "
                f"{[redacted_cap(e.label, 200) for e in subs[:10]]}; "
                "refusing to guess")
        if subs:
            return subs[0]
        if fuzzy and pool:
            # A homoglyph twin or a truncated prefix is not
            # fuzzy identity evidence for the target.
            _fuzzy_rows = [
                (e, label) for e, label, text, folded in rows
                if getattr(e, "label_truncated", False) is False
                and not (label != q and folded == _folded_q)
                # Fuzzy never resurrects a variant neighbour
                # the boundary rule just refused.
                and not (_identity and not
                         _boundary_contains(label, q))
                and not _scope_widened_normed(
                    _q_tokens, label, text)]
            # Only the top ratio and a possible tie at
            # >= 0.6 matter below; a ratio provably under
            # 0.6 - 1e-9 can be neither (crazy126 prune).
            _matcher = SequenceMatcher(None, q, "")
            _q_masks = _lcs_masks(q)
            _fuzzy_scored = []
            # Rising threshold (deep-gaps2-d): once a best
            # ratio exists, a row whose bound is below
            # best-1e-9 can neither win nor tie, so its
            # SequenceMatcher is skipped; duplicate labels
            # share one computation.  Kept rows and ratios
            # are identical, in snapshot order.
            _best = 0.6 - 1e-9
            _bound_memo = {}
            _ratio_memo = {}
            for e, label in _fuzzy_rows:
                _bound = _bound_memo.get(label)
                if _bound is None:
                    _bound = _fuzzy_bound(
                        _q_masks, len(q), label)
                    _bound_memo[label] = _bound
                if _bound < _best:
                    continue
                _ratio = _ratio_memo.get(label)
                if _ratio is None:
                    _matcher.set_seq2(label)
                    _ratio = _matcher.ratio()
                    _ratio_memo[label] = _ratio
                if _ratio >= 0.6 - 1e-9:
                    _fuzzy_scored.append((_ratio, e))
                    if _ratio - 1e-9 > _best:
                        _best = _ratio - 1e-9
            scored = sorted(
                _fuzzy_scored,
                key=lambda item: item[0], reverse=True)
            if scored and scored[0][0] >= 0.6:
                if len(scored) > 1 and scored[1][0] >= \
                        scored[0][0] - 1e-9:
                    # Equal fuzzy evidence for two controls is
                    # ambiguity, never a guessed first match.
                    raise LookupError(
                        "ambiguous: fuzzy target matches "
                        f"{len(_fuzzy_rows)} elements equally; "
                        "refusing to guess")
                return scored[0][1]
        return None

    def contains(self, text: str) -> bool:
        if not isinstance(text, str):
            return False
        t = _norm(text)
        if not t:
            return False
        if t in _norm(self.text) or t in _norm(self.title):
            return True
        for e, label, text, _rn in self._norm_rows():
            # Hidden/offscreen/occluded elements are not
            # presence evidence: a display:none "Sent" node
            # must not verify a send.  Disabled-but-visible
            # text stays present (it is on screen); only
            # visibility evidence excludes.
            _attrs = e.attrs if isinstance(
                getattr(e, "attrs", None), dict) else {}
            _vis = {
                k: v for k, v in _attrs.items()
                if _compact_key(k) not in (
                    "disabled", "isdisabled", "ariadisabled",
                    "isariadisabled", "enabled", "isenabled",
                    "clickable", "isclickable", "pointerevents",
                    "stale", "isstale", "detached", "isdetached",
                    "inert", "isinert")}
            if _hidden_indicated(_vis):
                continue
            if t in label or t in text:
                return True
            # A password field's value is never a presence
            # oracle (crazy140), however it was captured.
            _secret = (isinstance(e.attrs, dict)
                       and e.attrs.get("type") == "password") \
                or "password" in e.label.lower()
            if not _secret and t in _norm(e.value):
                return True
        return False

    def summary(self, limit: int = 60) -> str:
        """Compact text form for a planner prompt: structure, not pixels."""
        cap = limit if isinstance(limit, int) \
            and not isinstance(limit, bool) else 60
        cap = max(0, min(500, cap))
        safe_url = re.split(r"[?#]", self.url or "")[0][:512]
        safe_url = re.sub(r"^(\w[\w+.-]*://)[^/@]*@",
                          r"\1", safe_url)
        # Completeness/visibility honesty (crazy117): a
        # truncated inventory or hidden page must not read
        # as a clean complete screen in the planner prompt.
        _flags = []
        if self.truncated is True:
            _flags.append("[truncated]")
        if self.text_truncated is True:
            _flags.append("[text-truncated]")
        _geo = self.geometry if isinstance(
            self.geometry, dict) else {}
        # Corrupt visibility is not visible (crazy140):
        # page_visible="false"/window_minimized=1 must not
        # read as a clean foreground screen.
        if "page_visible" in _geo \
                and _geo.get("page_visible") is not True:
            _flags.append("[not-visible]")
        if "window_minimized" in _geo \
                and _geo.get("window_minimized") is not False:
            _flags.append("[minimized]")
        _partial = _geo.get("partial_reasons")
        if isinstance(_partial, str) and _partial.strip():
            _flags.append(
                "[partial: "
                + redacted_cap(_partial.strip(), 200) + "]")
        lines = [(f"[{redacted_cap(self.surface, 64)}] "
                  f"{redacted_cap(self.title, 256)} "
                  f"{redacted_cap(safe_url, 512)}"
                  + (" " + " ".join(_flags) if _flags else "")
                  ).strip()]
        for e in self.elements[:cap]:
            _secret = (e.attrs.get("type") == "password"
                       or "password" in e.label.lower())
            _label = redacted_cap(e.label, 1000)
            _state = ",".join(
                f"{k}={v}" for k, v in sorted(e.state.items()))
            # Visible text that differs from the accessible
            # name is the context that tells duplicate labels
            # apart (crazy88); identical text stays omitted.
            _text = redacted_cap(e.text, 1000) \
                if e.text and _norm(e.text) != _norm(e.label) \
                else ""
            lines.append(f"- {redacted_cap(e.role, 128) or 'element'}: {_label!r}"
                         + (f" text={_text!r}" if _text else "")
                         + (f" value={'[redacted]' if _secret else redacted_cap(e.value, 2000)!r}"
                            if e.value else "")
                         + (f" state={_state}" if _state else "")
                         # A disabled control listed without a
                         # marker reads as available (crazy117).
                         + (" disabled"
                            if e.enabled is not True else "")
                         # A pixel reading / truncated label
                         # listed bare reads as exact identity
                         # (crazy140).
                         + (f" [{_reading}]" if (
                             _reading := reading_source(
                                 e.attrs if isinstance(
                                     e.attrs, dict) else {},
                                 self.source)) else "")
                         + (" [label-truncated]" if getattr(
                             e, "label_truncated", False)
                             is not False else ""))
        if len(self.elements) > cap:
            lines.append(
                f"- [+{len(self.elements) - cap} more "
                "elements not shown]")
        return "\n".join(lines)


@dataclass(frozen=True)
class ObservationDiff:
    appeared: tuple = ()           # labels only in the new observation
    disappeared: tuple = ()
    title_changed: bool = False
    url_changed: bool = False
    value_changed: bool = False    # a field value changed in place
    # Bounds-aware: same labels, different geometry. A dragged
    # clip / moved slider / scrubbed playhead is a real change
    # editing verification must see (label-set diff missed it).
    moved: tuple = ()              # labels whose x/y moved > tol
    resized: tuple = ()            # labels whose w/h changed > tol
    enabled_changed: tuple = ()    # labels whose enabled flipped
    state_changed: tuple = ()      # labels whose toggle/
    # selection/current/position state flipped (crazy42)
    text_changed: tuple = ()       # labels whose visible text
    # changed in place ("Delete photo" -> "Delete account")
    role_changed: tuple = ()       # labels whose role changed
    content_changed: bool = False  # page/window text changed
    # (a toast that rides in text, not as an element)
    truncated: bool = False        # either inventory was capped:
    # appeared/disappeared may be truncation, not real change;
    # consumers must not read this diff as complete evidence.

    def __post_init__(self):
        for name in ("appeared", "disappeared", "moved",
                     "resized", "enabled_changed",
                     "state_changed", "text_changed",
                     "role_changed"):
            value = getattr(self, name)
            object.__setattr__(
                self, name,
                tuple(str(v)[:1000] for v in value[:1000]
                      if isinstance(v, str))
                if isinstance(value, (list, tuple)) else ())
        for name in ("title_changed", "url_changed",
                     "value_changed", "content_changed",
                     "truncated"):
            object.__setattr__(self, name,
                               getattr(self, name) is True)

    @property
    def changed(self) -> bool:
        # Mutated corrupt flags ("false") are not evidence.
        return bool(
            (self.appeared if isinstance(
                self.appeared, (list, tuple)) else ())
            or (self.disappeared if isinstance(
                self.disappeared, (list, tuple)) else ())
            or self.title_changed is True
            or self.url_changed is True
            or self.value_changed is True
            or (self.moved if isinstance(
                self.moved, (list, tuple)) else ())
            or (self.resized if isinstance(
                self.resized, (list, tuple)) else ())
            or (self.enabled_changed if isinstance(
                self.enabled_changed, (list, tuple)) else ())
            or (self.state_changed if isinstance(
                self.state_changed, (list, tuple)) else ())
            or (self.text_changed if isinstance(
                self.text_changed, (list, tuple)) else ())
            or (self.role_changed if isinstance(
                self.role_changed, (list, tuple)) else ())
            or self.content_changed is True)


def diff(before: Observation, after: Observation) -> ObservationDiff:
    from collections import Counter
    for _obs in (before, after):
        if not isinstance(getattr(_obs, "elements", None),
                          (list, tuple)) or not all(
                isinstance(e, Element) for e in _obs.elements) \
                or not isinstance(getattr(_obs, "title", None), str) \
                or not isinstance(getattr(_obs, "url", None), str):
            # Corrupt inventory is unknown, never a reliable
            # title/url/value change fabricated from bad types.
            return ObservationDiff(truncated=True)
    _bc = Counter(_norm(e.label) for e in before.elements if e.label)
    _ac = Counter(_norm(e.label) for e in after.elements if e.label)
    b = set(_bc)
    a = set(_ac)
    _dup_gone = {k for k in b & a if _ac[k] < _bc[k]}
    _dup_new = {k for k in b & a if _ac[k] > _bc[k]}

    def values(obs: Observation) -> list:
        # Values are compared hashed: a password field's value must
        # never need to sit in a diff/report to prove change. A
        # multiset, not label-keyed: editor controls are often
        # unlabeled, and typing/Enter changes only their value.
        return sorted(hashlib.sha256(
            (e.value or "").encode()).hexdigest()[:8]
            for e in obs.elements if e.value)
    # Match same-(role,label) groups for geometry comparison.
    # Duplicates pair by sorted bounds when counts are equal
    # (crazy117: one of two "Delete" rows moving/flipping was
    # invisible); unequal counts already read as appeared/
    # disappeared, so pairing there would guess which moved.
    def groups(obs):
        grouped = {}
        for e in obs.elements:
            key = (str(e.role or "").strip().lower(),
                   _norm(e.label))
            if key[1]:
                grouped.setdefault(key, []).append(e)
        for rows in grouped.values():
            rows.sort(key=lambda e: (
                e.bounds[1], e.bounds[0])
                if e.bounds and len(e.bounds) >= 4
                else (float("inf"), float("inf")))
        return grouped
    gb, ga = groups(before), groups(after)
    moved, resized, flipped, stateful, textful = \
        [], [], [], [], []
    for key in gb.keys() & ga.keys():
        if len(gb[key]) != len(ga[key]):
            continue
        for eb, ea in zip(gb[key], ga[key]):
            if eb.enabled != ea.enabled:
                flipped.append(key[1])
            if _norm(eb.text) != _norm(ea.text):
                textful.append(key[1])
            # A proven new state value (flip, or a state that
            # appears: aria-current landing on the wizard
            # step) is a change; a state merely vanishing may
            # be a corrupt read dropped by
            # clean_element_state, so disappearance alone is
            # not evidence.
            _sb, _sa = eb.state, ea.state
            if any(_sb.get(k) != v for k, v in _sa.items()):
                stateful.append(key[1])
            # Geometry only for unique labels: which duplicate
            # moved is ambiguous (pinned), while enabled/text/
            # state multisets above are pairing-independent.
            if len(gb[key]) == 1 and eb.bounds and ea.bounds \
                    and len(eb.bounds) >= 4 \
                    and len(ea.bounds) >= 4:
                if abs(eb.bounds[0] - ea.bounds[0]) > 2 \
                        or abs(eb.bounds[1] - ea.bounds[1]) > 2:
                    moved.append(key[1])
                if abs(eb.bounds[2] - ea.bounds[2]) > 2 \
                        or abs(eb.bounds[3] - ea.bounds[3]) > 2:
                    resized.append(key[1])
    # Role change under a unique label (button -> link): the
    # label set is identical, the control is not.
    def unique_labels(obs):
        seen, dup = {}, set()
        for e in obs.elements:
            label = _norm(e.label)
            if not label:
                continue
            if label in seen:
                dup.add(label)
            seen[label] = e
        return {k: v for k, v in seen.items() if k not in dup}
    lb, la = unique_labels(before), unique_labels(after)
    roleful = [label for label in lb.keys() & la.keys()
               if str(lb[label].role or "").strip().lower()
               != str(la[label].role or "").strip().lower()]
    # Diff labels are evidence text (crazy88): a secret-
    # shaped label (OCR of a key on screen) must be masked
    # here like every other surface, never carried verbatim
    # into reports/logs.  Comparison above used raw labels.
    def _safe(labels):
        # Diff labels are report evidence (crazy140): a
        # phone/email in a label is PII there even though
        # the planner summary may need the identity.
        def _mask(value):
            text = redacted_cap(str(value), 1000)
            text = re.sub(
                r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+"
                r"\.[A-Za-z]{2,}", "[redacted]", text)
            text = re.sub(
                r"\+?\d[\d -]{8,}\d",
                lambda m: "[redacted]" if sum(
                    c.isdigit() for c in m.group(0)) >= 10
                else m.group(0), text)
            return text
        return tuple(sorted(_mask(v) for v in labels))

    return ObservationDiff(
        appeared=_safe((a - b) | _dup_new),
        disappeared=_safe((b - a) | _dup_gone),
        title_changed=before.title != after.title,
        url_changed=before.url != after.url,
        value_changed=values(before) != values(after),
        moved=_safe(set(moved)),
        resized=_safe(set(resized)),
        enabled_changed=_safe(set(flipped)),
        state_changed=_safe(set(stateful)),
        text_changed=_safe(set(textful)),
        role_changed=_safe(set(roleful)),
        content_changed=(
            _norm(before.text) != _norm(after.text)
            if isinstance(getattr(before, "text", None), str)
            and isinstance(getattr(after, "text", None), str)
            else False),
        truncated=(getattr(before, "truncated", False) is not False
                   or getattr(after, "truncated", False) is not False
                   or getattr(before, "text_truncated", False)
                   is not False
                   or getattr(after, "text_truncated", False)
                   is not False),
    )


# DOM extraction script for the browser adapter: visible interactive
# elements with accessible names, bounded so snapshots stay fast.
DOM_SNAPSHOT_JS = r"""
() => {
  const els = [];
  const sel = 'a,button,input,textarea,select,[role],h1,h2,h3,[contenteditable]';
  const nodes = document.querySelectorAll(sel);
  let i = 0;
  let total_seen = 0;
  let scanned = 0;
  let truncated = false;
  for (const n of nodes) {
    // Count eligible elements past the 300 cap (bounded scan)
    // so a missing target reads as truncation, not absence.
    if (++scanned > 5000) { truncated = true; break; }
    const r = n.getBoundingClientRect();
    const style = getComputedStyle(n);
    // Ancestor opacity/clip hides the subtree (crazy117):
    // own opacity 1 inside an opacity-0 wrapper is invisible
    // furniture, not a target.  Bounded parent walk.
    let ancestorHidden = false;
    try {
      let opacityProduct = 1;
      for (let p = n, depth = 0;
           p && depth < 24;
           p = p.parentElement, depth++) {
        const ps = p === n ? style : getComputedStyle(p);
        opacityProduct *= parseFloat(ps.opacity || '1');
        if (opacityProduct <= 0.01
            || (ps.clipPath
                && /^inset\(\s*100%/.test(ps.clipPath))) {
          ancestorHidden = true;
          break;
        }
      }
    } catch (e) { /* visibility walk never breaks snapshot */ }
    if (r.width === 0 || r.height === 0 || (style.visibility === 'hidden' || style.visibility === 'collapse')
        || style.display === 'none' || ancestorHidden
        || n.getAttribute('aria-hidden') === 'true'
        || (n.closest && n.closest('[aria-hidden="true"],[inert]'))
        || r.bottom < 0 || r.right < 0
        || r.top > innerHeight * 3 || r.left > innerWidth * 3) continue;
    total_seen++;
    if (i >= 300) { truncated = true; continue; }
    // A <select>'s innerText is every option concatenated:
    // as a label it matches any option substring and proves
    // none selected (crazy58). Its identity is the aria-label/
    // name; the selected option's text rides separately.
    const isSelect = n.tagName === 'SELECT';
    const selectedText = isSelect && n.selectedOptions
      && n.selectedOptions.length
      ? (n.selectedOptions[0].text || '').trim() : '';
    // Accessible name (crazy88): aria-labelledby first, then
    // aria-label; an icon-only button may be named only by
    // its img alt / svg <title>.  No source = honestly
    // unnamed, never a guessed label.  aria-describedby is
    // context text, not identity, so it rides as text.
    const byIdText = (attr) => {
      const ids = (n.getAttribute(attr) || '').split(/\s+/);
      const parts = [];
      for (const id of ids) {
        const ref = id && document.getElementById(id);
        // A referenced hidden label still names the control
        // (accname): innerText drops it, textContent keeps it.
        if (ref) parts.push(
          (ref.innerText || ref.textContent || '').trim());
      }
      return parts.filter(Boolean).join(' ');
    };
    const iconName = () => {
      try {
        const img = n.querySelector
          && n.querySelector('img[alt]');
        if (img && img.getAttribute('alt'))
          return img.getAttribute('alt');
        const svgTitle = n.querySelector
          && n.querySelector('svg title');
        if (svgTitle && svgTitle.textContent)
          return svgTitle.textContent;
        const svgLabel = n.querySelector
          && n.querySelector(
            'svg[aria-label], [role="img"][aria-label]');
        if (svgLabel) return svgLabel.getAttribute('aria-label') || '';
      } catch (e) { /* naming never breaks the snapshot */ }
      return '';
    };
    const rawName = (byIdText('aria-labelledby')
      || n.getAttribute('aria-label') || n.placeholder
      || (isSelect ? (n.name || selectedText) : n.innerText)
      || iconName()
      || (n.type === 'password' ? '' : n.value)
      || n.title || '').trim();
    const name = rawName.slice(0, 120);
    const rawText = (isSelect ? selectedText
      : ((n.innerText || '').trim()
         || byIdText('aria-describedby'))).trim();
    // Toggle/selection/current/position state (crazy42):
    // shuffle, captions, quality, filter, sort, wizard step
    // and virtual-row identity live here, not in the label.
    const state = {};
    for (const k of ['aria-pressed', 'aria-checked',
        'aria-selected', 'aria-expanded', 'aria-current',
        'aria-invalid', 'aria-busy', 'aria-sort',
        'aria-posinset', 'aria-setsize', 'aria-valuenow',
        'aria-valuemin', 'aria-valuemax', 'aria-valuetext',
        'aria-required', 'aria-readonly', 'aria-haspopup',
        'aria-rowindex', 'aria-colindex', 'aria-level']) {
      const v = n.getAttribute(k);
      if (v !== null) state[k] = v;
    }
    if ((n.type === 'checkbox' || n.type === 'radio')
        && typeof n.checked === 'boolean')
      state.checked = n.checked ? 'true' : 'false';
    // Indeterminate is neither on nor off (crazy58).
    if (n.indeterminate === true)
      state['aria-checked'] = 'mixed';
    // Native form bounds/flags (crazy58): clamp, required,
    // readonly, accept and the selected option decide exact
    // read-back; absent stays absent, never invented.
    const formAttrs = {};
    for (const k of ['min', 'max', 'step', 'accept']) {
      const v = n.getAttribute && n.getAttribute(k);
      if (v !== null && v !== undefined && v !== '')
        formAttrs[k] = String(v).slice(0, 200);
    }
    if (n.required === true) formAttrs.required = 'true';
    if (n.readOnly === true) formAttrs.readonly = 'true';
    if (n.multiple === true) formAttrs.multiple = 'true';
    if (selectedText)
      formAttrs.selected_text = selectedText.slice(0, 200);
    // Chat/overlay covering the control centre: reported
    // occluded, never an enabled target (crazy42).
    let occluded = style.pointerEvents === 'none';
    const cx = r.x + r.width / 2, cy = r.y + r.height / 2;
    if (!occluded && cx >= 0 && cx < innerWidth
        && cy >= 0 && cy < innerHeight) {
      try {
        const hit = document.elementFromPoint(cx, cy);
        occluded = !!hit && hit !== n && !n.contains(hit)
          && !hit.contains(n);
      } catch (e) { /* hit-test never breaks the snapshot */ }
    }
    els.push({
      ref: 'e' + (i++),
      role: n.getAttribute('role') || n.tagName.toLowerCase(),
      name, label_truncated: rawName.length > 120
        || rawText.length > 200
        || (n.type !== 'password' && (n.value || '').length > 200),
      text: rawText.slice(0, 200),
      value: (n.type === 'password' ? '' : (n.value || '')).slice(0, 200),
      type: n.type || '',
      enabled: !n.disabled && !occluded
        && n.getAttribute('aria-disabled') !== 'true',
      occluded,
      ...state,
      ...formAttrs,
      bounds: [r.x, r.y, r.width, r.height],
      selector: n.id ? '#' + CSS.escape(n.id)
        : (n.getAttribute('data-testid')
           ? '[data-testid=' + JSON.stringify(
               n.getAttribute('data-testid')) + ']'
           : (n.name ? n.tagName.toLowerCase() + '[name='
               + JSON.stringify(n.name) + ']' : '')),
    });
  }
  const fullText = document.body ? document.body.innerText : '';
  // Partial-inventory detectors (browser29): a canvas-only,
  // skeleton-loading, shadow/iframe-hosted or virtualised
  // page must not read as a clean empty inventory -- the
  // missing target may live where this walk cannot see.
  const partial_reasons = [];
  try {
    if (document.readyState !== 'complete')
      partial_reasons.push('page still loading (readyState '
        + document.readyState + ')');
    if (document.contentType === 'application/pdf')
      partial_reasons.push('pdf viewer tab: content not in DOM');
    if (document.querySelector('[aria-busy="true"]')
        || document.querySelector(
          '[role="progressbar"]:not([aria-valuenow])'))
      partial_reasons.push(
        'loading indicators present; DOM may be partial');
    let bigCanvas = false;
    for (const cv of document.querySelectorAll('canvas')) {
      const cr = cv.getBoundingClientRect();
      if (cr.width * cr.height
          > innerWidth * innerHeight * 0.25) bigCanvas = true;
    }
    if (bigCanvas && els.length < 5)
      partial_reasons.push('canvas-only content not in DOM');
    if (document.querySelector('iframe'))
      partial_reasons.push('iframe content not walked');
    let shadowHosts = 0;
    for (const h of document.querySelectorAll('*')) {
      if (h.shadowRoot) shadowHosts++;
      if (shadowHosts > 3) break;
    }
    if (shadowHosts)
      partial_reasons.push('shadow DOM content not walked');
    let virtualTotal = 0;
    for (const v of document.querySelectorAll(
        '[aria-setsize],[aria-rowcount]')) {
      const n = parseInt(v.getAttribute('aria-setsize')
        || v.getAttribute('aria-rowcount') || '0', 10);
      if (n > virtualTotal) virtualTotal = n;
    }
    if (virtualTotal > els.length + 5)
      partial_reasons.push('virtualised list: only rendered '
        + 'rows observed of ' + virtualTotal);
  } catch (e) { /* detectors never break the snapshot */ }
  return {title: document.title, url: location.href, elements: els,
          truncated: truncated || partial_reasons.length > 0,
          partial_reasons, total_seen,
          text_truncated: fullText.length > 8000,
          text: fullText.slice(0, 8000),
          geometry: {
            viewport_css: [innerWidth, innerHeight],
            device_pixel_ratio: devicePixelRatio || 1,
            scroll_css: [scrollX || 0, scrollY || 0],
            screen_x: screenX, screen_y: screenY,
            outer_w: outerWidth, outer_h: outerHeight,
            page_visible: document.visibilityState === 'visible',
            page_focused: document.hasFocus(),
          }};
}
"""


def _row_text(row, key, cap=2000):
    value = row.get(key, "")
    return value[:cap] if isinstance(value, str) else ""


def _row_label_truncated(row) -> bool:
    if row.get("label_truncated") is True:
        return True
    return any(isinstance(row.get(k), str)
               and len(row[k]) > cap
               for k, cap in (("name", 1000), ("text", 2000),
                              ("value", 2000)))


def _row_bounds(row):
    bounds = row.get("bounds")
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
        return tuple(bounds)
    return None


def _row_enabled(row) -> bool:
    """Enabled only when visible and enabled are proven: a
    hidden/offscreen/corrupt-visibility row is not a target."""
    _enabled = row.get("enabled", True)
    if _enabled is not True and not (
            isinstance(_enabled, str)
            and _enabled.strip().lower() in (
                "true", "yes", "1")):
        return False
    if _hidden_indicated(row):
        return False
    # UIA rows carry visibility inside attrs, not top-level.
    if _hidden_indicated(row.get("attrs")):
        return False
    return True


def _dom_offviewport(row) -> bool:
    """DOM bounds are viewport CSS px (crazy88): a row wholly
    above/left of the viewport is off-screen furniture (the
    snapshot script drops it; a corrupt/legacy row must not
    resurrect it as a target).  Below/right is scrollable
    content and stays a target; desktop UIA coordinates are
    never judged here (negative = second monitor)."""
    bounds = _row_bounds(row)
    if bounds is None:
        return False
    try:
        x, y, w, h = (float(v) for v in bounds)
    except (TypeError, ValueError, OverflowError):
        return True  # corrupt geometry is not a click centre
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        return True
    return x + w <= 0 or y + h <= 0


def _is_password_row(row):
    return str(row.get("type", "")).lower() == "password" \
        or "password" in _row_text(row, "name").lower()


def _form_attrs(row) -> Dict[str, Any]:
    """Validated native form attrs from a DOM/UIA row (crazy58):
    bounds/step numeric, accept/selected_text bounded text,
    indeterminate as mixed checked state.  Corrupt spellings
    are dropped -- unknown bounds, never invented ones."""
    out: Dict[str, Any] = {}
    if not isinstance(row, dict):
        return out
    for key in ("min", "max", "step"):
        value = row.get(key)
        if isinstance(value, bool):
            continue
        # Date/time bounds are ISO strings, not numbers.
        if key in ("min", "max") and isinstance(value, str) \
                and re.fullmatch(
                    r"\d{4}-\d{2}-\d{2}|\d{2}:\d{2}",
                    value.strip()):
            out[key] = value.strip()
            continue
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(number) and abs(number) <= 10 ** 9:
            out[key] = str(int(number)) \
                if number == int(number) else repr(number)
    for key in ("accept", "selected_text"):
        value = row.get(key)
        if isinstance(value, str) and value.strip() and \
                len(value) <= 500 and \
                not contains_secret_shape(value):
            out[key] = value.strip()
    if row.get("multiple") is True or \
            row.get("multiple") == "true":
        out["multiple"] = "true"
    if row.get("indeterminate") is True:
        out["aria-checked"] = "mixed"
    return out


_SPONSORED_ATTR_KEYS = frozenset((
    "sponsored", "promoted", "isad", "dataad",
    "sponsoredbadge", "advertisement", "isadvertisement"))


def _evidence_attrs(row) -> Dict[str, Any]:
    """Badge/reading evidence from a raw row (crazy117):
    dropping a sponsored badge or OCR source/confidence at
    the lane boundary resurrects exact identity downstream.
    Only bounded, non-secret shapes survive."""
    out: Dict[str, Any] = {}
    if not isinstance(row, dict):
        return out
    for key in ("badge", "ad_label", "source"):
        value = row.get(key)
        if isinstance(value, str) and value.strip() \
                and len(value) <= 128 \
                and not contains_secret_shape(value):
            out[key] = value.strip()
    # Sponsored spellings (crazy140): dropping isAd /
    # sponsored=true at the lane boundary resurrects the
    # ad twin as an organic exact match downstream.
    for key, value in itertools.islice(row.items(), 64):
        if _compact_key(key) in _SPONSORED_ATTR_KEYS \
                and isinstance(value, (str, int, float, bool)) \
                and not (isinstance(value, str) and (
                    len(value) > 128
                    or contains_secret_shape(value))):
            out[str(key)[:128]] = value
    conf = row.get("confidence")
    if isinstance(conf, (int, float)) \
            and not isinstance(conf, bool) \
            and math.isfinite(float(conf)):
        out["confidence"] = float(conf)
    elif isinstance(conf, str) and len(conf) <= 32:
        out["confidence"] = conf.strip()
    if row.get("rotated") is True:
        out["rotated"] = True
    return out


def observation_from_dom(data: Dict[str, Any]) -> Observation:
    if not isinstance(data, dict):
        return Observation(surface="browser", source="dom",
                           truncated=True)
    raw_elements = data.get("elements")
    _inventory_unknown = not isinstance(raw_elements, (list, tuple))
    if _inventory_unknown:
        raw_elements = []
    _corrupt_rows = any(
        not isinstance(e, dict) for e in raw_elements[:1000])
    elements = tuple(
        Element(ref=_row_text(e, "ref", 256) or str(i),
                role=_row_text(e, "role", 128),
                name=_row_text(e, "name", 1000),
                text=_row_text(e, "text"),
                value=("" if _is_password_row(e)
                       else _row_text(e, "value")),
                enabled=_row_enabled(e)
                and not _dom_offviewport(e),
                bounds=_row_bounds(e),
                attrs={"selector": _row_text(e, "selector", 1000),
                       "type": _row_text(e, "type", 128),
                       **clean_element_state(e),
                       **_form_attrs(e),
                       **_evidence_attrs(e),
                       **({"occluded": True}
                          if e.get("occluded") is True else {})},
                label_truncated=_row_label_truncated(e))
        for i, e in enumerate(raw_elements[:1000])
        if isinstance(e, dict))
    raw_geo = data.get("geometry")
    geometry = {}
    if isinstance(raw_geo, dict) and raw_geo:
        from friday.overlay.geometry import dom_content_origin

        def _num(value):
            if isinstance(value, bool) \
                    or not isinstance(value, (int, float)):
                raise ValueError("geometry value is not numeric")
            if abs(value) > 100000:
                raise ValueError("geometry value out of range")
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("geometry value out of range")
            return number

        def _pair(value):
            if not isinstance(value, (list, tuple)) \
                    or len(value) != 2:
                raise ValueError("geometry pair malformed")
            return [_num(value[0]), _num(value[1])]

        try:
            dpr = _num(raw_geo.get("device_pixel_ratio", 1.0))
            if not 0 < dpr <= 8.0:
                raise ValueError("device pixel ratio out of range")
        except ValueError:
            # Unknown scale is unknown geometry: inventing
            # dpr=1 places clicks at wrong coordinates.
            return Observation(
                surface="browser",
                title=_row_text(data, "title", 1024),
                url=_row_text(data, "url", 4096),
                elements=elements,
                text=_row_text(data, "text", 20000), source="dom",
                geometry={"device_pixel_ratio": 1.0,
                          "page_visible": False,
                          "page_focused": False,
                          "geometry_error": "ValueError",
                          "window_minimized": True},
                truncated=True,
                total_seen=len(elements),
                text_truncated=True)
        geometry = {
            "device_pixel_ratio": dpr,
            # Unknown visibility is not visible.
            "page_visible": raw_geo.get("page_visible") is True,
            "page_focused": raw_geo.get("page_focused") is True,
        }
        try:
            viewport = _pair(raw_geo.get("viewport_css"))
            if viewport[0] <= 0 or viewport[1] <= 0:
                raise ValueError("viewport not positive")
            geometry["viewport_css"] = viewport
            geometry["scroll_css"] = _pair(
                raw_geo.get("scroll_css", [0, 0]))
            screen_x = _num(raw_geo["screen_x"])
            screen_y = _num(raw_geo["screen_y"])
            outer_w = _num(raw_geo["outer_w"])
            outer_h = _num(raw_geo["outer_h"])
            origin = dom_content_origin(
                screen_x, screen_y, outer_w, outer_h,
                viewport[0], viewport[1], dpr)
            if not all(math.isfinite(float(v)) for v in origin):
                raise ValueError("content origin non-finite")
            geometry["content_origin_screen"] = list(origin)
            geometry["window_rect_screen"] = [
                screen_x * dpr, screen_y * dpr,
                outer_w * dpr, outer_h * dpr]
            # Minimised Chrome reports a tiny/off-screen window.
            geometry["window_minimized"] = bool(
                outer_w <= 0 or outer_h <= 0
                or screen_x < -30000 or screen_y < -30000)
        except Exception as exc:
            geometry["geometry_error"] = type(exc).__name__
            geometry["window_minimized"] = True
    # Partial-inventory reasons from the snapshot script
    # (canvas/shadow/iframe/loading/virtualised, browser29):
    # the inventory is incomplete even when no cap was hit.
    _raw_partial = data.get("partial_reasons")
    _partial_reasons = [r[:200] for r in _raw_partial[:10]
                        if isinstance(r, str) and r] \
        if isinstance(_raw_partial, (list, tuple)) else []
    if _partial_reasons:
        geometry = {**geometry, "partial_reasons":
                    "; ".join(_partial_reasons)[:512]}
    _reported_trunc = data.get("truncated", False)
    _reported_total = data.get("total_seen", len(raw_elements))
    _reported_text_trunc = data.get("text_truncated", False)
    _flags_corrupt = (
        not isinstance(_reported_trunc, bool)
        or not isinstance(_reported_text_trunc, bool)
        or isinstance(_reported_total, bool)
        or not isinstance(_reported_total, int)
        or _reported_total < 0)
    return Observation(
        surface="browser", title=_row_text(data, "title", 1024),
        url=_row_text(data, "url", 4096), elements=elements,
        text=_row_text(data, "text", 20000), source="dom",
        geometry=geometry,
        truncated=(_inventory_unknown or _corrupt_rows
                   or bool(_partial_reasons)
                   or len(raw_elements) > 1000
                   or _reported_trunc is True or _flags_corrupt
                   or any(isinstance(data.get(k), str)
                          and len(data[k]) > cap
                          for k, cap in (("title", 1024),
                                         ("url", 4096)))),
        total_seen=(_reported_total
                    if isinstance(_reported_total, int)
                    and not isinstance(_reported_total, bool)
                    and _reported_total >= 0
                    else len(raw_elements)),
        text_truncated=(_reported_text_trunc is True
                        or not isinstance(
                            _reported_text_trunc, bool)
                        or (isinstance(data.get("text"), str)
                            and len(data["text"]) > 20000)))


def observation_from_uia(title: str, rows: Sequence[Dict[str, Any]],
                         geometry: Optional[Dict[str, Any]] = None,
                         *, truncated: bool = False,
                         total_seen: int = 0,
                         process: str = "",
                         window_state: Optional[Dict[str, Any]] = None
                         ) -> Observation:
    _inventory_unknown = not isinstance(rows, (list, tuple))
    raw_rows = rows if isinstance(rows, (list, tuple)) else ()
    _corrupt_rows = any(
        not isinstance(r, dict) for r in raw_rows[:1000])
    elements = tuple(
        Element(ref=_row_text(r, "ref", 256) or str(i),
                role=_row_text(r, "role", 128),
                name=_row_text(r, "name", 1000),
                text=_row_text(r, "text"),
                value=("" if _is_password_row(r)
                       else _row_text(r, "value")),
                enabled=_row_enabled(r),
                bounds=_row_bounds(r),
                attrs={**(r.get("attrs") if isinstance(
                    r.get("attrs"), dict) else {}),
                    **clean_element_state(r),
                    **clean_element_state(r.get("attrs")),
                    **_form_attrs(r),
                    **_form_attrs(r.get("attrs"))},
                label_truncated=_row_label_truncated(r))
        for i, r in enumerate(raw_rows[:1000])
        if isinstance(r, dict))
    return Observation(
        surface="desktop",
        title=title[:1024] if isinstance(title, str) else "",
        elements=elements,
        text=" ".join(e.label for e in elements)[:20000],
        source="uia",
        geometry=dict(geometry) if isinstance(geometry, dict)
        else {},
        truncated=truncated is True or _inventory_unknown
        or _corrupt_rows or len(raw_rows) > 1000
        or (isinstance(title, str) and len(title) > 1024)
        or (isinstance(process, str) and len(process) > 256),
        total_seen=total_seen,
        text_truncated=len(
            " ".join(e.label for e in elements)) > 20000,
        process=process[:256] if isinstance(process, str) else "",
        window_state=dict(window_state)
        if isinstance(window_state, dict) else {})
