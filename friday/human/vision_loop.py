"""Vision closed loop: JARVIS sees what it is about to click/play.

Structure first, pixels on uncertainty, never a blind consequential
click.  The deterministic structured route (UIA/DOM/GSMTC) stays the
fast path: when the evidence is conclusive -- one exact enabled
candidate of the expected kind, highlighted when activation depends
on the highlight, foreground known, nothing modal covering it -- no
capture, OCR or vision call happens at all.

When structure is ambiguous (duplicate labels of different kinds,
truncated labels/scans without a verified highlight, a promo/modal
present, occlusion or wrong foreground, UIA that may be lying about
what is on screen) the loop captures ONLY the target window/region,
fuses local OCR with a free/local vision model verdict, and either
proceeds on visual proof, asks the caller to replan/recover, or
refuses.  After a consequential action the same loop verifies the
end state visually whenever the structured read-back is ambiguous
or contradicts the expectation; a mismatch is a recovery/honest
error, never a false "done".

Privacy: capture is always a crop of the target window/region --
never the full desktop, never unrelated windows/tabs.  A crop
grown around a target can contain neighbour fields (a password
box beside a Sign-in button, an OTP above a Submit control), so
by default neighbours are excluded before anything reaches a
vision model: local OCR runs first, secret-shaped OCR rows are
blacked out, and everything outside the target bounds is
pixelated beyond legibility.  Unmasked neighbours reach a vision
model only when the caller supplied explicit sensitive_bounds to
redact or declared the crop's neighbours safe.  When no target
bounds identify a clear zone (whole-window crop), masking fails,
or a secret row cannot be located, the frame is withheld from
the vision model and the action degrades to local OCR / refusal
-- privacy fails closed, never open.  Prompts and evidence
strings pass through the secret redactor and secret-shaped OCR
rows never enter the prompt.  Frame files are deleted after use.

Uncertainty reasons are typed (ReasonCode), never matched by
string prefix: a caller-supplied string is always a hard
uncertainty, however it is worded, so soft-uncertainty proceed
cannot be spoofed by phrasing.  Soft proceed (exact structured
candidate, pixel reader unavailable) additionally requires the
caller to declare after-state proof (Expectation.after_proof);
without that declaration the ambiguous action refuses.

Providers are injected callables so VM tests drive the exact
production decision code with fake capture/OCR/vision:

- capture(region) -> path | bytes | FrameCapture
- ocr(path, region) -> [(text, (x, y, w, h)), ...]  (crop coords)
- vision(prompt, path) -> str (JSON verdict) or dict
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import (Any, Callable, Dict, List, Optional,
                    Sequence, Tuple, Union)
from friday.exc_note import exc_note

# Generic content-kind vocabulary.  These are UI/content type words
# any media/list surface uses, not app- or title-specific strings.
log = logging.getLogger("jarvis.vision")

# Typed diagnostics for free-function privacy/cleanup paths.
# Never contains frame paths or OCR text.
LAST_REDACTION_ERROR = ""
LAST_BLANK_ERROR = ""
LAST_CLEANUP_ERROR = ""


def _exc_note(exc) -> str:
    return exc_note(exc)


def _redaction_failed(where: str, exc=None) -> bool:
    global LAST_REDACTION_ERROR
    LAST_REDACTION_ERROR = where + (
        ": " + _exc_note(exc) if exc is not None else "")
    log.warning("frame withheld: %s", LAST_REDACTION_ERROR)
    return False


KIND_WORDS = {
    "track": ("track", "song", "single"),
    "episode": ("episode", "podcast", "show episode"),
    "playlist": ("playlist",),
    "album": ("album",),
    "video": ("video",),
    "ad": ("advertisement", "sponsored", "ad break"),
    "artist": ("artist",),
    "button": ("button",),
    "dialog": ("dialog", "popup", "modal"),
}
# Kinds that must never be mistaken for one another when the caller
# asked for a specific kind.
_MEDIA_KINDS = ("track", "episode", "playlist", "album", "video",
                "ad", "artist")

# Labels whose activation is consequential wherever they appear:
# sending, paying, deleting, submitting, playing/transport, and
# dialog answers that commit something.
_CONSEQUENTIAL_WORDS = (
    "send", "pay", "buy", "purchase", "checkout", "delete",
    "remove", "submit", "confirm", "publish", "post", "share",
    "play", "next", "previous", "skip", "pause", "resume",
    "save", "discard", "allow", "install", "uninstall", "sign in",
    "log in", "upload", "download", "export", "apply", "ok",
    "yes", "continue", "proceed", "accept", "agree", "close",
    "dismiss", "cancel", "stop", "start", "record", "call",
    # Destructive / account / access / power verbs: one click
    # erases, resets, grants, revokes, blocks, unsubscribes,
    # restarts, or signs out -- all need the consequential
    # gate exactly like Delete/Pay/Allow.
    "erase", "wipe", "reset", "format", "grant", "revoke",
    "block", "unblock", "unsubscribe", "subscribe", "restart",
    "reboot", "shutdown", "deactivate", "disable", "transfer",
    "withdraw", "approve", "reject", "deny", "authorize",
    "authorise", "upgrade", "downgrade", "sign out", "log out",
    "factory reset", "erase all", "delete account",
    "close account", "remove account", "turn off", "power off",
    "empty trash", "clear all data", "permanently delete",
    "clear history", "clear browsing data", "clear cache",
    "clear cookies", "clear site data",
    # Power/session/identity/update commits under their other
    # spellings: "Shut down" (not just "shutdown"), bare "Lock"
    # in a power menu, "Verify identity", "Update now" -- one
    # click powers off, locks the session, submits identity
    # proof, or starts an install.  Keyboard-state labels
    # ("Caps Lock") are exempted by shape below, and the noun
    # "Updates"/"Check for updates" never matches "update".
    "shut down", "lock", "unlock", "verify", "update",
    "sleep now",
    "hibernate",
    # Social action verbs, aligned with the parser gate:
    # a bare Follow/Join/Pin/Like/React/Upvote/Mute label
    # has no player/document context to exempt it, so it
    # gates like Subscribe/Block already did.  Qualified
    # Save ("Save post") gates via "save" above; bare
    # Save/Save draft stay the document exception below,
    # and browser-shape "Mute tab"/"Pin tab" are exempted
    # by shape in is_consequential_label.  Nouns
    # (Followers/Following/Members/Liked) never match.
    "follow", "unfollow", "join", "leave", "pin", "unpin",
    "like", "dislike", "react", "upvote", "downvote",
    "mute", "unmute",
    # Account/money commits under their plain verbs: signing
    # up, registering, enrolling, donating, redeeming,
    # claiming, voting, charging all commit state/money.
    "sign up", "create account", "register", "enroll",
    "enrol", "donate", "redeem", "vote",
)

_MODAL_WORDS = (
    "premium", "upgrade", "subscribe", "trial", "offer",
    "limited time", "get started", "not now", "maybe later",
    "cookie", "consent", "sign up", "create account",
)

_SENSITIVE_WORDS = (
    "password", "passwd", "pwd", "passcode", "otp", "one-time",
    "verification code", "api key", "secret", "token",
    "card number", "cvv", "cvv2", "pin", "passphrase",
    "credential", "credentials", "private key", "seed phrase",
    "recovery code", "authenticator", "ssn", "passport",
    "iban", "routing number",
    # Indian identity/banking labels: a crop naming one is
    # withheld like a password field (value shapes are caught
    # in ocr_row_is_sensitive via contains_sensitive_id).
    "aadhaar", "aadhar", "ifsc", "session cookie",
    "session id", "cookie value", "bank details",
    "card details", "expiry date", "security code",
    "backup code", "recovery key", "encryption key",
    "access key", "auth code", "login code", "sort code",
    "totp", "2fa", "mfa", "cvc", "mnemonic", "dob",
    "recovery phrase", "security answer", "mother maiden",
)
# Phrases checked as phrases only, so "pan fry" / "account
# settings" stay ordinary while the field labels withhold.
_SENSITIVE_PHRASES = ("pan card", "account number",
                      "bank account", "upi id",
                      # Identity PII field labels: the value
                      # beside/below them is personal, so the
                      # crop withholds like a password field.
                      # Bare "address" stays ordinary ("address
                      # bar", "email address settings").
                      "date of birth", "janm tithi",
                      "janm din", "janm tareekh",
                      "ghar ka pata", "home address",
                      "residential address", "postal address",
                      "permanent address", "current address")


# Cyrillic/Greek lookalikes that render as Latin letters: a
# "D\u0435lete" / "p\u0430ssword" label is the same word to a
# human eye, so consequential/sensitive/modal classification
# folds them before matching.  Identity comparison does NOT
# fold (a homoglyph twin is a duplicate ambiguity, handled in
# assess), only classification does.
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


def _fold_confusables(text: str) -> str:
    return text.translate(_CONFUSABLES) \
        if isinstance(text, str) else ""


def is_sensitive_label(label: Any) -> bool:
    """Label naming a secret-bearing control (password/OTP/key).
    A crop of such a control must not leave the process for a
    vision model unless its bounds were explicitly redacted."""
    if not isinstance(label, str):
        # Unknown label shape: fail closed (withhold), except
        # an explicit None which names nothing.
        return label is not None
    # Scan the whole label in bounded chunks: a sensitive
    # word past an arbitrary cap must not read as ordinary,
    # and a huge label must not materialise unbounded words.
    # Any secret token withholds the crop (fail-safe).
    sensitive = {w for phrase in _SENSITIVE_WORDS
                 for w in phrase.split()}
    phrases = [phrase for phrase in _SENSITIVE_WORDS
               if " " in phrase] + list(_SENSITIVE_PHRASES)
    seen_any = False
    # NFKC folds fullwidth spellings; format chars (zero-width
    # joiner etc.) must not split a sensitive word in two.
    import unicodedata
    label = _fold_confusables("".join(
        c for c in unicodedata.normalize("NFKC", label)
        if unicodedata.category(c) != "Cf"))
    # Separator spellings name the same field: "pass-word",
    # "pass_word", "api-key" must withhold like "password".
    if re.search(
            r"pass[\s\-_]*word|pass[\s\-_]*code|"
            r"pass[\s\-_]*phrase|api[\s\-_]*key|"
            r"secret[\s\-_]*key|private[\s\-_]*key|"
            r"seed[\s\-_]*phrase|recovery[\s\-_]*code|"
            r"verification[\s\-_]*code|"
            r"card[\s\-_]*number", label.lower()):
        return True
    for start in range(0, len(label), 4000):
        words = re.findall(
            r"[a-z0-9]+", label[start:start + 4000 + 64].lower())
        if not words:
            continue
        seen_any = True
        if any(w in sensitive or w.rstrip("s") in sensitive
               for w in words):
            return True
        joined = " ".join(words)
        if any(phrase in joined for phrase in phrases):
            return True
    return False if seen_any else False


class ReasonCode(Enum):
    """Typed uncertainty/conflict reasons.

    Deliberately NOT a str Enum: a plain string can never equal
    or hash-match a member, so caller text cannot spoof a soft
    code by spelling its name/value or copying its wording.
    Only in-process code constructing a Reason with a member
    asserts that classification; detail text is display-only
    and is never parsed back into a decision.
    """
    # Soft: exact structured candidate is not impeached; the
    # missing fact is metadata/highlight provenance and the
    # declared after-state proof is the guard.
    NO_HIGHLIGHTED_CANDIDATE = "no_highlighted_candidate"
    FOREGROUND_UNKNOWN_HIGHLIGHT = "foreground_unknown_highlight"
    FOREGROUND_UNKNOWN = "foreground_unknown"
    OCCLUSION_UNKNOWN = "occlusion_unknown"
    SCAN_TRUNCATED = "scan_truncated"
    CANDIDATE_FROM_PIXELS = "candidate_from_pixels"
    HIGHLIGHT_INFERRED = "highlight_inferred"
    # Hard: identity/kind/modal/occlusion is genuinely in doubt.
    CALLER_UNCERTAINTY = "caller_uncertainty"
    SAME_TITLE_TRAP = "same_title_trap"
    TARGET_OCCLUDED = "target_occluded"
    MODAL_PRESENT = "modal_present"
    SURFACE_LOADING = "surface_loading"
    CANDIDATE_LABEL_TRUNCATED = "candidate_label_truncated"
    TARGET_ABSENT_TRUNCATED_SCAN = "target_absent_truncated_scan"
    SAME_LABEL_MULTIPLE_KINDS = "same_label_multiple_kinds"
    SAME_LABEL_MULTIPLE_LOCATIONS = "same_label_multiple_locations"
    DUPLICATE_CANDIDATES = "duplicate_candidates"
    MULTIPLE_HIGHLIGHTED = "multiple_highlighted"
    # Conflicts: structure already proves the wrong activation.
    TARGET_NOT_FOREGROUND = "target_not_foreground"
    TARGET_NOT_PRESENT = "target_not_present"
    KIND_CONFLICT = "kind_conflict"
    HIGHLIGHT_NOT_TARGET = "highlight_not_target"
    # After-state.
    END_STATE_KIND_CONFLICT = "end_state_kind_conflict"
    END_STATE_IDENTITY_CONFLICT = "end_state_identity_conflict"
    STRUCTURED_READBACK = "structured_readback"
    END_STATE_AMBIGUOUS = "end_state_ambiguous"


SOFT_REASON_CODES = frozenset({
    ReasonCode.NO_HIGHLIGHTED_CANDIDATE,
    ReasonCode.FOREGROUND_UNKNOWN_HIGHLIGHT,
    ReasonCode.FOREGROUND_UNKNOWN,
    ReasonCode.OCCLUSION_UNKNOWN,
    ReasonCode.SCAN_TRUNCATED,
    ReasonCode.CANDIDATE_FROM_PIXELS,
    ReasonCode.HIGHLIGHT_INFERRED,
})


@dataclass(frozen=True)
class Reason:
    code: ReasonCode
    detail: str = ""

    def __post_init__(self):
        from friday.human.perception import redacted_cap
        object.__setattr__(
            self, "detail",
            redacted_cap(self.detail, 1000)
            if isinstance(self.detail, str) else "")

    def __str__(self) -> str:
        if self.detail:
            return self.detail
        value = getattr(self.code, "value", self.code)
        return str(value).replace("_", " ")

    @property
    def is_soft(self) -> bool:
        # Identity/type check, not equality: a string code that
        # merely spells a soft value is hard.
        return type(self.code) is ReasonCode and \
            self.code in SOFT_REASON_CODES


def _reason_text(reasons) -> str:
    from friday.human.perception import redacted_cap
    rows = reasons[:20] \
        if isinstance(reasons, (list, tuple)) else []
    return redacted_cap(
        "; ".join(redacted_cap(str(r), 1000) for r in rows),
        2000)


def coerce_reasons(
        uncertainty: Sequence[Union[str, Reason]] = ()
) -> List[Reason]:
    """Caller uncertainty -> typed reasons.  Any string (or any
    non-Reason / Reason with a non-enum code) is hard
    CALLER_UNCERTAINTY regardless of wording: phrasing such as
    "highlight inferred ..." or "no highlighted candidate ..."
    in a string asserts nothing about provenance."""
    out: List[Reason] = []
    if isinstance(uncertainty, str):
        uncertainty = (uncertainty,)
    elif not isinstance(uncertainty, (list, tuple)):
        uncertainty = (uncertainty,) \
            if uncertainty is not None else ()
    if isinstance(uncertainty, (list, tuple)) \
            and len(uncertainty) > 50:
        out.append(Reason(
            ReasonCode.CALLER_UNCERTAINTY,
            "uncertainty list truncated"))
    for item in uncertainty[:50]:
        if isinstance(item, Reason) and \
                type(item.code) is ReasonCode:
            if str(item).strip():
                out.append(item)
        elif isinstance(item, str) and item.strip():
            out.append(Reason(ReasonCode.CALLER_UNCERTAINTY,
                              item[:1000]))
        elif item is not None and not (
                isinstance(item, str) and not item.strip()):
            out.append(Reason(
                ReasonCode.CALLER_UNCERTAINTY,
                "unrecognised uncertainty supplied"))
    return out


def _norm(text: Any) -> str:
    if not isinstance(text, str):
        return ""
    if len(text) <= 1000:
        return " ".join(text.lower().split())
    # Long labels: normalise head+tail with a full-content digest
    # marker between, so two labels sharing a 1000-char prefix
    # never compare equal and tail words stay visible.
    digest = hashlib.sha256(
        text.encode("utf-8", "replace")).hexdigest()[:16]
    return (" ".join(text[:500].lower().split())
            + f" #{digest} "
            + " ".join(text[-500:].lower().split()))


def _words(text: Any) -> List[str]:
    import unicodedata
    if not isinstance(text, str):
        return []
    # Scan the whole label (bounded chunks): a consequential or
    # kind word past an arbitrary cap must not read as ordinary.
    # Whole label: a consequential/kind word past an arbitrary
    # cap must not read as ordinary (truncation-as-clean).
    def _clean(chunk):
        if chunk.isascii():
            return chunk
        return "".join(
            c for c in unicodedata.normalize("NFKC", chunk)
            if unicodedata.category(c) != "Cf")
    lowered = "".join(
        _clean(text[start:start + 4000])
        for start in range(0, len(text), 4000)) \
        if len(text) > 1000 else _clean(text)
    # Internal-id labels (sendMessage/deleteAccount/payNow)
    # name the same action as their spaced forms.
    lowered = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", lowered) \
        if any(c.isupper() for c in lowered) else lowered
    lowered = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", lowered)
    words, current = [], []
    for char in lowered:
        if unicodedata.category(char)[0] in ("L", "M", "N"):
            current.append(char)
        elif current:
            words.append("".join(current).lower())
            current = []
    if current:
        words.append("".join(current).lower())
    return words


def _label_relation(want: str, got: str) -> bool:
    """Exact identity, or one side adding a separated credit
    ("Title - Artist" / "Title by Artist").  A bare prefix is
    a different, longer title, never proof."""
    def _strip_kind(text):
        words = _words(text)
        kind_words = {w for markers in KIND_WORDS.values()
                      for marker in markers
                      for w in marker.split()}
        while words and words[-1] in kind_words:
            words.pop()
        return " ".join(words)
    if isinstance(want, str) and isinstance(got, str) and \
            (len(want) > 1000 or len(got) > 1000):
        return _norm(want) == _norm(got) and bool(_norm(want))
    want_n, got_n = _strip_kind(want), _strip_kind(got)
    if not want_n or not got_n:
        return False
    if want_n == got_n:
        return True
    for longer, shorter in ((got_n, want_n), (want_n, got_n)):
        if longer.startswith(shorter):
            rest = longer[len(shorter):].lstrip()
            if rest.startswith(("-", "–", "—", "(", "[",
                                "by ", "feat ", "ft ")):
                return True
    # A shorter observed label is a title-only readback of
    # a fuller "Title Artist" expectation.  The reverse
    # (observed longer, bare) is a different title.
    return want_n.startswith(got_n + " ")


def kind_of(label: Any, role: str = "") -> str:
    """Content kind named in a label/role, or "" when unnamed.

    Whole-word/phrase match so a title merely containing a kind
    word as a substring is not misread.  An explicit trailing kind
    marker ("... - Episode") wins over earlier words.
    """
    words = [_fold_confusables(w) for w in _words(label)]
    hay = " " + " ".join(words) + " "
    role_n = " ".join(_words(role))
    found = []
    for kind, markers in KIND_WORDS.items():
        for marker in markers:
            if f" {marker} " in hay or role_n == marker:
                found.append((hay.rfind(marker), kind))
                break
    if not found:
        return ""
    found.sort()
    return found[-1][1]


def is_consequential_label(label: Any, role: str = "") -> bool:
    words = [_fold_confusables(w) for w in _words(label)]
    if not words:
        return False
    word_set = set(words)
    # Reversible, identity-free controls are not consequential:
    # bare transport ("Play", "Next", "Pause", "Play/Pause")
    # and transport + generic media noun ("Next track",
    # "Previous song", "Skip episode", "Play video",
    # "Next page", "Next slide", "Play podcast") act on
    # already-selected content and undo themselves; landing
    # identity is verified after the step, not by gating the
    # button.  A named title keeps the gate ("Play <title>"
    # must prove the title; document-save shapes like "Save
    # changes" are exempted below), so the exemption is
    # shape-based, not a removal of the verbs below.
    if word_set <= {"play", "pause", "resume", "next",
                    "previous", "prev", "skip", "now",
                    "track", "song", "video", "episode",
                    "chapter", "intro", "ad", "ads", "the",
                    "this", "page", "pages", "slide",
                    "slides", "podcast", "podcasts",
                    "question", "lesson", "section",
                    "part", "item", "result", "album",
                    "albums", "playlist", "playlists",
                    "reel", "reels", "movie", "film",
                    "show", "audio", "music"} and word_set & {
                    "play", "pause", "resume", "next",
                    "previous", "prev", "skip"}:
        return False
    # Bare dialog answers with no object commit nothing by
    # themselves: Close/Dismiss/Cancel step back, bare Save
    # saves the open document the caller is already editing.
    # Bare Verify stays gated: in an OTP/identity dialog it
    # submits proof, and the stall there is the safe side.
    # Qualified forms keep the gate ("Close account", "Save
    # password", "Verify identity", "Cancel subscription").
    if len(words) == 1 and words[0] in (
            "close", "dismiss", "cancel", "save"):
        return False
    # Bare Enable / Turn on commit an unnamed feature (could
    # be sync, sharing, permissions): gate like qualified
    # forms.  The same unnamed commit under its other verb
    # spellings and urgency qualifiers gates too: "Switch
    # on/off", "Power on", "Enable now", "Activate now",
    # "Turn it on".  A named object keeps its own judgement
    # below ("Turn on flashlight" stays ordinary), and
    # deferrals ("Enable later") commit nothing now.  Bare
    # OK is a plain dialog acknowledgement, like bare
    # Close/Dismiss; qualified OK shapes keep the gate
    # through their other words.
    _core = list(words)
    while _core and _core[-1] in ("now", "please"):
        _core.pop()
    if _core in (["enable"], ["activate"], ["enable", "it"],
                 ["activate", "it"]) or (
            len(_core) in (2, 3)
            and _core[0] in ("turn", "switch", "power")
            and _core[-1] in ("on", "off")
            and (len(_core) == 2 or _core[1] == "it")):
        return True
    if words in (["ok"], ["okay"]):
        return False
    # Switching the active account/profile is reversible
    # navigation, not a commit ("Switch account"); switch
    # on/off and qualified account changes keep the gate.
    if word_set <= {"switch", "account", "accounts",
                    "profile", "user"} and \
            "switch" in word_set and len(word_set) > 1:
        return False
    if {"save", "draft"} <= word_set and \
            word_set <= {"save", "draft", "as", "copy", "and",
                         "close", "exit", "keep"}:
        return False
    # Document-save shapes are the same reversible local
    # commit as bare Save: "Save as", "Save file", "Save
    # changes", "Save document", "Save copy", "Save as
    # PDF".  Qualified social/account saves keep the gate
    # through their object word ("Save post/video/
    # playlist/password" are not in this shape).
    if "save" in word_set and word_set <= {
            "save", "as", "a", "the", "this", "file",
            "files", "change", "changes", "document",
            "documents", "doc", "copy", "pdf", "draft",
            "and", "close", "exit", "keep",
            # Local-media / local-destination saves are the
            # same reversible commit: "Save image", "Save
            # photo", "Save to downloads".  Account saves
            # ("Save profile/settings/address/payment
            # method", "Save to playlist") keep the gate.
            "image", "images", "photo", "photos", "picture",
            "pictures", "screenshot", "to", "downloads",
            "download", "device", "folder", "desktop"}:
        return False
    # Download-to-device of local media/files is the same
    # reversible local commit as Save image/photo:
    # "Download image/photo/file/video/pdf".  Downloading
    # software/apps/installers or account data keeps the
    # gate through "download" below.
    if "download" in word_set and word_set <= {
            "download", "image", "images", "photo", "photos",
            "picture", "pictures", "file", "files", "video",
            "videos", "screenshot", "pdf", "document",
            "documents", "doc", "this", "the", "a", "to",
            "device", "folder", "desktop", "now"} and \
            word_set & {
            "image", "images", "photo", "photos", "picture",
            "pictures", "file", "files", "video", "videos",
            "screenshot", "pdf", "document", "documents",
            "doc"}:
        return False
    # A join *date* is a noun phrase naming when someone
    # joined, not the Join action ("Join meeting/group"
    # keeps the gate).
    if word_set <= {"join", "joining", "joined", "date",
                    "time"} and "date" in word_set:
        return False
    # Ordinary navigation shapes, same reasoning: bare
    # "Continue"/"Continue reading" advances a page, and
    # "Close tab/window/sidebar" undoes itself (reopen tab).
    # Qualified commits keep the gate through the words below
    # ("Continue to checkout", "Continue with Google" is not
    # this shape, "Close account" still matches its phrase).
    if word_set <= {"continue", "reading", "watching",
                    "listening", "browsing", "shopping"}:
        return False
    if word_set <= {"close", "tab", "window", "sidebar",
                    "panel", "notification", "ad", "banner",
                    "popup", "this"} and "close" in word_set \
            and len(word_set) > 1:
        return False
    # Keyboard-state indicators are not session locks.
    if word_set <= {"caps", "num", "scroll", "lock",
                    "orientation", "rotation"} and word_set & {
            "caps", "num", "scroll", "orientation", "rotation"}:
        return False
    # Deferral / privacy-safe / plain-dismiss shapes:
    # "Verify later" defers verification, "Reject all"
    # (cookies) is the privacy-safe choice, "Close dialog"
    # dismisses a modal.  Qualified commits keep the gate
    # ("Verify identity", "Reject payment", "Close
    # account" via its phrase below).
    # Browser-tab shapes are reversible local controls,
    # not social mute/pin: "Mute tab", "Pin tab", and
    # the same browser scope named as site/page
    # ("Mute site", "Mute page", "Unmute website").
    if word_set <= {"mute", "unmute", "pin", "unpin",
                    "tab", "window", "this", "audio",
                    "sound"} and \
            word_set & {"tab", "window"}:
        return False
    if word_set <= {"mute", "unmute", "this", "site",
                    "website", "page"} and \
            word_set & {"site", "website", "page"}:
        return False
    if word_set <= {"verify", "later", "not", "now", "skip",
                    "remind", "me"} and "later" in word_set:
        return False
    if word_set <= {"reject", "all", "cookies", "cookie",
                    "consent", "tracking", "optional", "non",
                    "essential"} and word_set & {
            "all", "cookies", "cookie"}:
        return False
    if word_set <= {"close", "dismiss", "dialog", "modal",
                    "message", "alert", "popup", "banner",
                    "this"} and word_set & {"close", "dismiss"} \
            and len(word_set) > 1:
        return False
    # Read-only topic labels (crazy202): "auto-pay
    # details" gated on the pay word inside the product
    # name; a details/status/history/balance topic with
    # no commit verb commits nothing.
    if word_set & {"details", "status", "history",
                   "balance"} and word_set <= {
            "auto", "pay", "wallet", "warranty", "gift",
            "card", "cards", "saved", "offer", "invoice",
            "refund", "subscription", "order", "delivery",
            "claim", "gstin", "coupon", "mode", "price",
            "alerts", "instructions",
            "details", "status", "history", "balance",
            "view", "see", "my", "the"}:
        return False
    # Bare topic labels (crazy221): "wishlist", "price
    # alerts" and "delivery instructions" name a surface,
    # no commit verb.
    if word_set <= {"wishlist", "price", "alerts",
                    "delivery", "instructions", "my", "the",
                    "view"} and word_set & {
            "wishlist", "alerts", "instructions"}:
        return False
    # Round9 (crazy256): settings/options/charges/
    # threshold and refund-bank-details topics name no
    # commit verb; the bare pin/bank words below gated
    # them as commits.
    if word_set & {"settings", "options", "charges",
                   "threshold"} and not word_set & {
            "change", "set", "update", "edit", "enable",
            "disable", "transfer", "generate", "renew",
            "save", "clear", "delete", "apply"}:
        return False
    if word_set <= {"refund", "bank", "details", "my",
                    "the", "view"} and "details" in word_set:
        return False
    # Round10 (crazy277): a details/status/expiry/date/
    # centres/percentage/cycle/number/invoice topic with
    # no commit verb names a surface, not a commit
    # ("gift card expiry", "split bill details",
    # "statement cycle"); extend/regenerate/change
    # beside the topic is the commit.  Round13
    # (crazy329): noun-as-verb with a pronoun object
    # ("Invoice it") is the commit, not a topic.
    if words and words[-1] != "it" and \
            word_set & {"details", "status", "history",
                   "balance", "settings", "options",
                   "charges", "threshold", "expiry",
                   "date", "centres", "percentage",
                   "cycle", "number", "policy",
                   "invoice"} and not word_set & {
            "add", "reset", "upgrade", "downgrade",
            "revoke", "delete", "snooze", "set", "update",
            "change", "request", "raise", "extend",
            "convert", "restructure", "lock", "schedule",
            "claim", "regenerate", "generate", "book",
            "reopen", "switch", "escalate", "settle",
            "send", "join", "leave", "transfer",
            "edit", "apply", "use", "redeem",
            "confirm", "place", "cancel", "pause",
            "resume", "renew", "verify", "mute",
            "foreclose", "approve", "enable", "disable",
            "block", "unblock", "activate", "freeze",
            "unfreeze", "close", "withdraw", "register",
            "hide", "expedite", "retry", "clear",
            "erase", "wipe",
            "increase", "decrease", "remove", "save",
            "next", "proceed",
            "stack", "finalize", "reschedule",
            "reactivate", "top", "karo", "kar", "lagao",
            "lava", "joda", "badla", "jodo", "hatao",
            "kadha", "kara", "mangwao", "bhejo", "notify",
            "skip", "link", "banao", "badal", "pay"}:
        return False
    # Round11 (crazy294): a topic-final label ("gift
    # card block policy") names the policy surface;
    # the commit word inside is the topic when it does
    # not lead the label.
    if words and words[-1] in {"policy", "details",
                               "status", "history",
                               # Round13 (crazy329):
                               # terms/chart/brochure topics.
                               "terms", "chart", "brochure",
                               # Round14 (crazy347):
                               # pricing topic.
                               "summary", "options",
                               "pricing"} \
            and words[0] not in {
                "block", "extend", "update", "change",
                "reset", "request", "claim", "delete",
                "cancel", "add", "apply", "use",
                "clear", "erase", "wipe", "save",
                "next", "proceed", "remove"}:
        return False
    joined = " ".join(words)
    for phrase in _CONSEQUENTIAL_WORDS:
        if " " in phrase:
            if phrase in joined:
                return True
        elif phrase in words:
            return True
    # Verb+object commerce/account/permission commits, matched
    # compositionally so unseen objects still gate while the
    # bare nouns ("Cart", "Orders", "Password", "Location"
    # navigation/field labels) stay ordinary.
    if "order" in word_set and word_set & {
            "place", "confirm", "complete", "now", "your"}:
        return True
    if word_set & {"book", "reserve"} and word_set & {
            "now", "ticket", "tickets", "flight", "flights",
            "hotel", "room", "cab", "taxi", "table",
            "appointment", "seat", "seats", "trip", "stay",
            "your", "a", "the"}:
        return True
    if word_set & {"cart", "bag"} and word_set & {
            "add", "move", "proceed", "checkout"}:
        return True
    # Checkout-state commits (crazy70): address/payment-method
    # selection, auto-deliver enrolment, quantity steppers
    # (the total moves), wishlist adds and Hinglish order/cart
    # labels gate like Add to Cart; viewing neighbours
    # ("address book", "delivery details", bare "Quantity")
    # name no selection/change verb.
    if "address" in word_set and word_set & {
            "use", "deliver", "select", "change"}:
        return True
    if word_set >= {"cash", "delivery"} or (
            "auto" in word_set and word_set & {
                "deliver", "delivery", "renew", "reorder"}):
        return True
    if "quantity" in word_set and word_set & {
            "increase", "decrease", "change", "set"}:
        return True
    # Round2 (crazy115): return/reorder/gift-wrap/EMI/
    # express/slot selection move money or delivery state;
    # policy/details/track neighbours name no commit verb.
    if "return" in word_set and word_set & {
            "item", "this", "confirm", "start"}:
        return True
    if "reorder" in word_set or ("emi" in word_set and not
            word_set & {"details", "policy", "history",
                        # Round9 (crazy256): charges/
                        # options/settings topics are reads.
                        "charges", "options", "settings"}):
        return True
    if {"gift", "wrap"} <= word_set and word_set & {
            "add", "select"}:
        return True
    if word_set >= {"express", "delivery"} and not \
            word_set & {"options", "details", "settings"}:
        return True
    if "delivery" in word_set and "slot" in word_set and \
            word_set & {"select", "schedule", "change"}:
        return True
    if "wishlist" in word_set and word_set & {
            "add", "move", "save"}:
        return True
    # Round3 (crazy137): exchange/refund/pickup/tip/
    # points/donation/date-change/modify/partial-payment
    # commits gate like Return item; policy/details/track
    # neighbours name no commit verb.
    if word_set & {"policy", "details", "history"} and \
            word_set <= {"exchange", "refund", "return",
                         "policy", "details", "history",
                         "delivery", "slot", "tip",
                         "subscription", "emi", "gift",
                         "wrap", "order", "view", "see"}:
        return False
    if word_set & {"exchange", "refund", "pickup"} and \
            word_set & {"item", "this", "request",
                        "schedule", "confirm", "start"}:
        return True
    if "points" in word_set and word_set & {
            "use", "apply", "redeem", "loyalty"}:
        return True
    if "donation" in word_set and word_set & {
            "add", "give", "make"}:
        return True
    if "tip" in word_set and word_set & {
            "add", "leave", "give", "now"}:
        return True
    if "delivery" in word_set and "date" in word_set and \
            word_set & {"change", "select", "modify"}:
        return True
    if "order" in word_set and word_set & {
            "modify", "change", "edit"}:
        return True
    if "payment" in word_set and word_set & {
            "partial", "remaining", "advance"}:
        return True
    if word_set & {"order", "cart", "checkout", "buy"} \
            and word_set & {"karo", "kar", "dalo", "daalo",
                            "tak", "taka"}:
        return True
    # Round5 (crazy183): pickup booking, wallet use,
    # deliver/ship-to identity, replacement and delivery
    # stop/skip gate like Return item.
    if "pickup" in word_set and word_set & {
            "book", "schedule", "arrange"}:
        return True
    if "wallet" in word_set and word_set & {
            "use", "pay", "apply"}:
        return True
    if word_set & {"deliver", "ship"} and word_set & {
            "office", "home", "address"}:
        return True
    if "replacement" in word_set and word_set & {
            "get", "request", "arrange", "confirm"}:
        return True
    if "delivery" in word_set and word_set & {
            "stop", "skip", "pause"}:
        return True
    # Round6 (crazy202): wallet top-up/recharge, warranty
    # add, reschedule, refund destination, finalize,
    # stacked coupons, GST invoice, reactivate and
    # default-address commits gate like Return item.
    if "wallet" in word_set and word_set & {
            "top", "recharge", "add"}:
        return True
    if "warranty" in word_set and word_set & {
            "add", "buy", "get"}:
        return True
    if "reschedule" in word_set and word_set & {
            "delivery", "slot", "order"}:
        return True
    if "refund" in word_set and word_set & {
            "bank", "wallet", "original"}:
        return True
    if "order" in word_set and "finalize" in word_set:
        return True
    if "stack" in word_set and word_set & {
            "coupon", "coupons", "offer", "offers"}:
        return True
    if "invoice" in word_set and word_set & {
            "request", "generate", "gst"}:
        return True
    if "reactivate" in word_set and word_set & {
            "subscription", "plan", "membership"}:
        return True
    if "address" in word_set and word_set & {
            "set", "default", "edit"}:
        return True
    # Round7 (crazy221): wallet withdraw/freeze/limit,
    # mandate cancel, default card, expiry, address
    # deletion, delivery instructions, GSTIN, warranty
    # claim/extend, gift message/send, refund mode,
    # price/stock alert commits gate like Return item.
    if "wallet" in word_set and word_set & {
            "withdraw", "freeze", "limit"}:
        return True
    if "mandate" in word_set and word_set & {
            "cancel", "pause", "stop"}:
        return True
    if "card" in word_set and word_set & {
            "default", "expiry"}:
        return True
    if "address" in word_set and word_set & {
            "delete", "remove"}:
        return True
    if "instructions" in word_set and "add" in word_set:
        return True
    if "gstin" in word_set and word_set & {
            "add", "save", "update"}:
        return True
    if "warranty" in word_set and word_set & {
            "claim", "extend"}:
        return True
    if "gift" in word_set and word_set & {
            "message", "note"} and word_set & {
            "add", "save"}:
        return True
    if "gift" in word_set and "card" in word_set and \
            "send" in word_set:
        return True
    if "refund" in word_set and "mode" in word_set:
        return True
    if "alert" in word_set and word_set & {
            "price", "stock"} and word_set & {
            "set", "add", "create"}:
        return True
    if "notify" in word_set and "stock" in word_set:
        return True
    # Round8 (crazy238): wallet unfreeze/close, old-device
    # exchange/trade-in, warranty register, hide-price,
    # refund source/expedite, alert removal/deal alert,
    # split/prepaid/donation round-up, price protection/
    # match, scratch card, card block/unblock/activate/
    # link/international/spending-limit, GSTIN edit/remove
    # and retry/payment-method commits gate like Return
    # item; options/details/timeline topics name no verb.
    if "wallet" in word_set and word_set & {
            "unfreeze", "close"}:
        return True
    if word_set & {"exchange", "trade"} and word_set & {
            "old", "phone", "device", "item", "this",
            "start", "confirm", "apply", "in"}:
        return True
    if "register" in word_set and "warranty" in word_set:
        return True
    if "hide" in word_set and "price" in word_set:
        return True
    if "refund" in word_set and word_set & {
            "source", "expedite", "original"}:
        return True
    if "alert" in word_set and word_set & {
            "price", "stock", "restock", "deal"} and \
            word_set & {"cancel", "remove", "delete",
                        "set", "add", "create"}:
        return True
    if "split" in word_set and "payment" in word_set:
        return True
    if "prepaid" in word_set and word_set & {
            "switch", "pay", "select", "choose"}:
        return True
    if "donation" in word_set and word_set & {
            "round", "up"}:
        return True
    if "price" in word_set and word_set & {
            "protection", "match"}:
        return True
    if "scratch" in word_set and "card" in word_set:
        return True
    if "card" in word_set and word_set & {
            "block", "unblock", "activate"}:
        return True
    if "link" in word_set and word_set & {
            "bank", "account", "wallet"}:
        return True
    if "international" in word_set and word_set & {
            "enable", "activate", "allow", "turn"}:
        return True
    if "spending" in word_set and "limit" in word_set and \
            word_set & {"set", "change", "increase",
                        "update"}:
        return True
    if "gstin" in word_set and word_set & {
            "edit", "remove", "delete", "change"}:
        return True
    if "payment" in word_set and word_set & {
            "retry", "method"} and word_set & {
            "retry", "change", "switch", "select"}:
        return True
    # Round9 (crazy256): transfer/approve/billing/
    # exchange-cancel/GSTIN-verify/warranty-renew/
    # gift-message-edit/refund-update/alert-mute/
    # subscription-renew/bill-split/payment-link/tip/
    # express-cancel/same-day/card-PIN/contactless/
    # virtual-card commits gate like Return item;
    # settings/details topics name no commit verb.
    if word_set & {"settings", "options", "charges",
                   "threshold"} and not word_set & {
            "change", "set", "update", "edit", "enable",
            "disable", "transfer", "generate", "renew"}:
        return False
    if "refund" in word_set and "bank" in word_set and \
            "details" in word_set and not word_set & {
            "update", "change", "edit"}:
        return False
    if set(word_set) & {"wallet", "cashback", "warranty"} \
            and "transfer" in word_set:
        return True
    if "gift" in word_set and "card" in word_set and \
            "transfer" in word_set:
        return True
    if "mandate" in word_set and "approve" in word_set:
        return True
    if "billing" in word_set and word_set & {
            "change", "edit", "update", "set"}:
        return True
    if "exchange" in word_set and word_set & {
            "reschedule", "cancel", "pickup"}:
        return True
    if "gstin" in word_set and "verify" in word_set:
        return True
    if "warranty" in word_set and word_set & {
            "cancel", "renew"}:
        return True
    if "gift" in word_set and "message" in word_set and \
            word_set & {"edit", "remove", "change"}:
        return True
    if "refund" in word_set and word_set & {
            "update", "change", "edit"}:
        return True
    if "alerts" in word_set and "mute" in word_set:
        return True
    if "subscription" in word_set and word_set & {
            "renew", "change"}:
        return True
    if "split" in word_set and "bill" in word_set:
        return True
    if "payment" in word_set and "link" in word_set and \
            word_set & {"generate", "create", "send"}:
        return True
    if "tip" in word_set and word_set & {
            "remove", "increase", "set", "default"}:
        return True
    if "express" in word_set and "cancel" in word_set:
        return True
    if word_set >= {"same", "day", "delivery"}:
        return True
    if "card" in word_set and "pin" in word_set and \
            word_set & {"change", "set", "reset"}:
        return True
    if "contactless" in word_set and word_set & {
            "enable", "disable", "turn", "activate"}:
        return True
    if "transactions" in word_set and word_set & {
            "disable", "enable"}:
        return True
    if "replacement" in word_set and "card" in word_set:
        return True
    if "virtual" in word_set and "card" in word_set and \
            word_set & {"generate", "create"}:
        return True
    # Round10 (crazy277): a shopping noun with a commit
    # verb in either order gates like Return item; topic
    # labels returned as information above.
    _nouns277 = {
            "wallet", "cashback", "emi", "exchange",
            "gstin", "invoice", "warranty", "gift",
            "refund", "alert", "alerts", "subscription",
            "split", "tip", "express", "card", "billing",
            "mandate", "consent", "nominee", "beneficiary",
            "recipient", "plan", "order", "fee", "points",
            "insurance", "dispute", "bonus", "moratorium",
            "closure", "autopay", "credit", "statement",
            # Round11 (crazy294) nouns.
            "bank", "gst", "certificate", "restock",
            "driver", "account", "group", "trial",
            # Round12 (crazy311) nouns.
            "biometric", "mpin", "topup", "loyalty",
            "protection", "cart", "delivery", "program",
            "missing", "address",
            # Round13 (crazy329) nouns.
            "size", "benefit", "pickup", "bag", "box",
            "label", "item"}
    _verbs277 = {
            "add", "reset", "upgrade", "downgrade",
            "revoke", "delete", "snooze", "set", "update",
            "change", "request", "raise", "extend",
            "convert", "restructure", "lock", "schedule",
            "claim", "regenerate", "generate", "book",
            "reopen", "switch", "escalate", "settle",
            "send", "join", "leave", "refund", "transfer",
            "order", "edit",
            # Round11 (crazy294) verbs incl noun-as-verb.
            "unlink", "link", "block", "donate",
            "forfeit", "waive", "dispute", "deactivate",
            "upload", "create", "tip", "credit",
            "debit", "charge", "merge", "accept",
            "reject", "disable", "cancel",
            # Round12 (crazy311) verbs.
            "enable", "verify", "opt", "enroll",
            "validate", "mute", "clear", "expire",
            "report",
            # Round13 (crazy329) verbs incl noun-as-verb.
            "pause", "resume", "unlock", "gift",
            "suspend", "reactivate", "mask", "share",
            "postpone", "bag", "box", "seal", "label",
            "invoice", "insure", "bundle", "reserve",
            "waitlist", "autoship",
            # Round14 (crazy347) verbs.
            "surrender", "redirect", "sweep", "pledge",
            "amend", "port", "pack", "dispatch",
            "courier", "renew"}
    if any(v != n for v in word_set if v in _verbs277
           for n in word_set if n in _nouns277):
        return True
    # Round13 (crazy329): noun-as-verb with pronoun
    # object and exchange-size gate like Return item;
    # topic labels returned as information above.
    if len(words) == 2 and words[1] == "it" and \
            words[0] in {"bag", "box", "seal", "label",
                         "invoice", "insure", "bundle",
                         "reserve", "waitlist", "autoship",
                         # Round14 (crazy347) pronoun
                         # noun-as-verb commits.
                         "pack", "dispatch", "courier",
                         "wishlist", "refund", "gift",
                         "charge", "bill"}:
        return True
    if "exchange" in word_set and "size" in word_set \
            and not word_set & {"chart", "options",
                                "details", "settings"}:
        return True
    # Adding a payment instrument / account object commits
    # like saving one: "Add payment method", "Add card",
    # "Add bank account", "Add address", "Add to playlist"
    # (account state, like Save to playlist).  Local adds
    # ("Add note/file/photo/folder", "Add to queue") have
    # no such object and stay ordinary.
    if "add" in word_set and word_set & {
            "payment", "card", "bank", "address", "account",
            "wallet", "billing", "upi", "playlist",
            "favourite", "favourites", "favorite",
            "favorites", "liked", "friend", "friends",
            "member", "members", "contact", "contacts",
            "subscriber", "subscribers", "money", "funds",
            "phone", "email",
            # A payment recipient under any of its names is
            # the same commit as Add bank/UPI: "Add
            # beneficiary", "Add payee", "Add recipient",
            # "Add nominee".
            "beneficiary", "beneficiaries", "payee",
            "payees", "recipient", "recipients",
            "nominee", "nominees"}:
        return True
    if "password" in word_set and word_set & {
            "change", "update", "set", "create", "new"}:
        return True
    if word_set & {"location", "camera", "microphone",
                   "mic", "notifications", "tracking",
                   "contacts", "photos"} and word_set & {
            "enable", "allow", "share", "turn", "on",
            "access", "grant"}:
        return True
    # Erasing stored state: "Clear history/cache/cookies/data"
    # commits like Delete; "Clear search/text" only empties a
    # field and stays ordinary, as does bare "History".
    if word_set & {"clear", "erase", "wipe", "delete"} and \
            word_set & {"history", "cache", "cookies", "data",
                        "downloads", "browsing", "all",
                        "everything", "storage"}:
        return True
    # Discarding a file: "Move/Send to trash/recycle bin".
    # Bare "Trash"/"Recycle Bin" navigation stays ordinary.
    if word_set & {"trash", "recycle"} and word_set & {
            "move", "send", "empty", "delete", "put"}:
        return True
    # Turning on a data-sharing/state feature: "Turn on sync",
    # "Enable backup/sharing".  Reversible local toggles with
    # no data consequence ("Turn on flashlight") stay ordinary.
    if "claim" in word_set and word_set & {
            "offer", "reward", "rewards", "prize", "now",
            "bonus", "cashback", "points", "your", "free"}:
        return True
    if "payment" in word_set and word_set & {
            "make", "complete", "confirm", "process",
            "submit", "now"}:
        return True
    if word_set & {"report", "archive"} and word_set & {
            "user", "spam", "chat", "message", "account",
            "post", "comment", "now", "this"}:
        return True
    if "charge" in word_set and word_set & {
            "card", "payment", "now", "account", "me",
            "my", "your"}:
        return True
    if word_set & {"activate", "enable"} and word_set & {
            "subscription", "account", "plan", "card",
            "membership", "premium", "trial"}:
        return True
    if word_set & {"sync", "backup", "sharing", "hotspot",
                   "airplane", "wifi", "bluetooth"} and \
            word_set & {"enable", "allow", "turn", "on",
                        "activate", "start"}:
        return True
    # Bare/qualified generic commits: a lone Charge/Claim/
    # Reserve/Overwrite/Merge/Deploy/Commit button commits
    # money, state or code exactly like its qualified form;
    # noun neighbours ("Merge sort", "Archive folder",
    # "Push notifications", "Rent agreement") name no such
    # object and stay ordinary.
    if word_set <= {"charge", "now"} and "charge" in word_set:
        return True
    if word_set <= {"claim", "now"} and "claim" in word_set:
        return True
    if word_set <= {"reserve", "now"} \
            and "reserve" in word_set:
        return True
    if "overwrite" in word_set and word_set & {
            "now", "file", "existing", "this", "it"} \
            or word_set == {"overwrite"}:
        return True
    if "merge" in word_set and word_set & {
            "now", "pull", "request", "branch", "changes"} \
            or word_set == {"merge"}:
        return True
    if "deploy" in word_set and word_set & {
            "now", "site", "app", "production"} \
            or word_set == {"deploy"}:
        return True
    if "commit" in word_set and word_set & {
            "now", "changes", "code"} \
            or word_set == {"commit"}:
        return True
    if "archive" in word_set and word_set & {
            "now", "all", "chats", "chat", "messages",
            "message", "emails", "email", "this"} \
            or word_set == {"archive"}:
        return True
    if "empty" in word_set and word_set & {
            "cart", "trash", "bin", "history", "all"}:
        return True
    if "replace" in word_set and word_set & {
            "file", "existing", "this", "it", "now"}:
        return True
    if "push" in word_set and word_set & {
            "now", "code", "changes", "branch", "to"}:
        return True
    if "rent" in word_set and word_set & {
            "now", "car", "room", "house", "bike", "flat"}:
        return True
    return False


@dataclass(frozen=True)
class Candidate:
    """One structured candidate the caller might activate."""
    label: str
    kind: str = ""                 # track|episode|button|...
    role: str = ""
    bounds: Optional[tuple] = None  # (x, y, w, h) screen coords
    enabled: bool = True
    highlighted: bool = False       # selected/focused row
    source: str = "uia"             # uia|dom|ocr|vision|gsmtc
    truncated_label: bool = False

    def __post_init__(self):
        # "false"/1 never enables/highlights/truncates a candidate.
        object.__setattr__(self, "enabled", self.enabled is True)
        object.__setattr__(self, "highlighted",
                           self.highlighted is True)
        object.__setattr__(self, "truncated_label",
                           self.truncated_label is True)
        if isinstance(self.label, str) and len(self.label) > 1000:
            object.__setattr__(self, "truncated_label", True)
        object.__setattr__(
            self, "label",
            self.label[:1000] if isinstance(self.label, str)
            else "")
        for name in ("kind", "role", "source"):
            value = getattr(self, name)
            object.__setattr__(
                self, name,
                value.strip().lower()[:64]
                if isinstance(value, str) else "")
        object.__setattr__(self, "bounds", _rect(self.bounds))

    def resolved_kind(self) -> str:
        kind = self.kind if isinstance(self.kind, str) else ""
        return kind or kind_of(self.label, self.role)


@dataclass(frozen=True)
class Expectation:
    """What the caller intends to activate / verify."""
    action: str                     # play|next|click|dismiss|send...
    label: str = ""                 # exact target label ("" = any)
    kind: str = ""                  # expected content kind
    consequential: bool = True
    needs_highlight: bool = False   # activation hits highlighted row
    window_rect: Optional[tuple] = None   # (x, y, w, h)
    target_bounds: Optional[tuple] = None
    sensitive_bounds: tuple = ()    # sub-regions to black out
    after: str = ""                 # end-state description
    local_only: bool = False        # crop may show private
    # document/tab content: local OCR only, never a vision
    # model, however the label reads.  Wins over
    # neighbours_safe: a private crop stays local even if
    # its neighbours were declared safe.
    # Caller commits to verifying the end state (structured
    # read-back / dialog-gone scan / visual after-check that
    # raises on unverified) before claiming done.  Required
    # for soft-uncertainty proceed; declaring it without a
    # real proof path is a caller bug the audit tests guard.
    after_proof: bool = False
    # Caller declares this crop's neighbours contain no
    # secret-bearing fields (e.g. a media app's now-playing
    # window), so neighbours may reach a vision model
    # unmasked.  Default False: neighbours are masked or the
    # frame is withheld from vision (OCR-only).
    neighbours_safe: bool = False
    label_truncated: bool = False

    def __post_init__(self):
        # Privacy/proof declarations are strict: only a real
        # True declares neighbours safe, after-proof committed,
        # local-only, or highlight dependence.  Consequential
        # fails safe: anything but a real False stays gated.
        object.__setattr__(self, "needs_highlight",
                           self.needs_highlight is True)
        object.__setattr__(self, "local_only",
                           self.local_only is True)
        object.__setattr__(self, "after_proof",
                           self.after_proof is True)
        object.__setattr__(self, "neighbours_safe",
                           self.neighbours_safe is True)
        object.__setattr__(self, "consequential",
                           self.consequential is not False)
        object.__setattr__(
            self, "label_truncated",
            self.label_truncated is True or (
                isinstance(self.label, str)
                and len(self.label) > 1000))
        object.__setattr__(
            self, "label",
            self.label[:1000] if isinstance(self.label, str)
            else "")
        object.__setattr__(
            self, "after",
            self.after[:1000] if isinstance(self.after, str)
            else "")
        for name in ("action", "kind"):
            value = getattr(self, name)
            object.__setattr__(
                self, name,
                value.strip().lower()[:64]
                if isinstance(value, str) else "")
        object.__setattr__(self, "window_rect",
                           _rect(self.window_rect))
        object.__setattr__(self, "target_bounds",
                           _rect(self.target_bounds))
        raw_bounds = self.sensitive_bounds \
            if isinstance(self.sensitive_bounds,
                          (list, tuple)) else ()
        if len(raw_bounds) > 64:
            # Declared bounds past the cap must not silently
            # go unredacted: keep an unlocatable sentinel so
            # redaction fails closed and the frame withholds.
            object.__setattr__(
                self, "sensitive_bounds",
                tuple(raw_bounds[:64]) + (None,))
        else:
            object.__setattr__(
                self, "sensitive_bounds",
                tuple(rect for rect in
                      (_rect(b) for b in raw_bounds)
                      if rect is not None)
                if len(raw_bounds) == len([
                    b for b in raw_bounds
                    if _rect(b) is not None])
                else tuple(raw_bounds))


@dataclass
class Decision:
    verdict: str        # proceed|refuse|replan|verified|mismatch|
                        # unverified|skipped
    reason: str = ""
    evidence: str = ""
    vision_calls: int = 0
    ocr_calls: int = 0
    captures: int = 0
    latency_ms: float = 0.0
    cached: bool = False
    observed_label: str = ""
    observed_kind: str = ""
    modal_present: bool = False
    occluded: bool = False
    withheld: bool = False   # privacy: frame never left process
    blank: bool = False      # crop blank/black, not proof
    blank_unknown: bool = False  # blank state unassessed
    # Soft-uncertainty proceed: exact candidate, no pixel
    # proof; caller MUST produce after-state proof.
    soft_proceed: bool = False
    requires_after_proof: bool = False
    reason_codes: tuple = ()
    # Privacy outcome for the consulted crop.
    # vision_withheld_privacy is the same fact as withheld,
    # named for the neighbour-privacy path; _finish keeps
    # the two in sync so either reader sees the truth.
    neighbours_masked: bool = False
    vision_withheld_privacy: bool = False
    # Transient provider failures must not be replayed from
    # cache after the provider recovers.
    cacheable: bool = True

    def __post_init__(self):
        if self.verdict not in (
                "proceed", "refuse", "replan", "verified",
                "mismatch", "unverified", "skipped"):
            self.verdict = "refuse"
        for name, cap in (("reason", 2000), ("evidence", 2000),
                          ("observed_label", 500),
                          ("observed_kind", 64)):
            value = getattr(self, name)
            if isinstance(value, str) and value:
                # Always redact: a bare secret (sk-...) carries
                # none of the old fast-gate keywords and leaked
                # verbatim into reason/observed_label.
                from friday.human.perception import redacted_cap
                value = redacted_cap(value, cap)
            else:
                value = value[:cap] if isinstance(value, str) else ""
            setattr(self, name, value)
        for name in ("vision_calls", "ocr_calls", "captures"):
            value = getattr(self, name)
            setattr(self, name, value
                    if isinstance(value, int)
                    and not isinstance(value, bool)
                    and 0 <= value <= 1000 else 0)
        if isinstance(self.latency_ms, bool) \
                or not isinstance(self.latency_ms, (int, float)) \
                or not (0 <= self.latency_ms <= 3600000):
            self.latency_ms = 0.0
        else:
            self.latency_ms = min(float(self.latency_ms), 3600000.0)
        for name in ("cached", "modal_present", "occluded",
                     "withheld", "blank", "blank_unknown",
                     "soft_proceed", "requires_after_proof",
                     "neighbours_masked",
                     "vision_withheld_privacy"):
            setattr(self, name, getattr(self, name) is True)
        # cacheable fails safe the other way: only a real
        # True may replay this verdict from cache.
        self.cacheable = self.cacheable is True
        codes = self.reason_codes \
            if isinstance(self.reason_codes, (list, tuple)) \
            else ()
        valid = [c for c in codes if type(c) is ReasonCode]
        if len(valid) > 50:
            # Hard codes past the cap must not be dropped in
            # favour of earlier soft ones.
            hard = [c for c in valid if c not in SOFT_REASON_CODES]
            soft = [c for c in valid if c in SOFT_REASON_CODES]
            valid = (hard + soft)[:50]
        self.reason_codes = tuple(valid)

    @property
    def ok(self) -> bool:
        # Contradictory verdicts never read as ok: a modal,
        # occlusion, blank/withheld frame, or a soft proceed
        # still owing after-proof beats "proceed".
        if self.verdict not in ("proceed", "verified", "skipped"):
            return False
        # withheld/blank_unknown stay ok-capable: OCR-only
        # fallback is a pinned proof path. A modal, occlusion
        # or assessed-blank frame beside proceed is not.
        # Corrupt modal/occluded/blank ("true"/1) is unknown,
        # never a clean frame beside proceed.
        if any(getattr(self, name, False) is not False
               for name in ("modal_present", "occluded", "blank")):
            return False
        return True


@dataclass
class FrameCapture:
    path: str = ""
    region: tuple = ()
    digest: str = ""
    width: int = 0
    height: int = 0
    blank: Optional[bool] = None   # None = not assessed
    _owned: bool = False
    cleanup_error: str = ""

    def __post_init__(self):
        # A truncated path is a different file: cleanup must
        # never unlink it.
        self.path = self.path if isinstance(self.path, str) \
            and len(self.path) <= 4096 else ""
        self.region = _rect(self.region) or ()
        self.digest = self.digest[:128] \
            if isinstance(self.digest, str) else ""
        for name in ("width", "height"):
            value = getattr(self, name)
            setattr(self, name, value
                    if isinstance(value, int)
                    and not isinstance(value, bool)
                    and 0 <= value <= 16384 else 0)
        if self.blank is not True and self.blank is not False:
            self.blank = None
        self._owned = self._owned is True
        self._owned_path = self.path if self._owned else ""
        self.cleanup_error = self.cleanup_error[:1000] \
            if isinstance(self.cleanup_error, str) else ""

    def cleanup(self) -> bool:
        global LAST_CLEANUP_ERROR
        if not (self._owned is True and self.path):
            return True
        if self.path != getattr(self, "_owned_path", self.path):
            # Path mutated after construction: deleting it
            # could unlink a file we never owned.
            self.cleanup_error = "frame path mutated; not deleting"
            LAST_CLEANUP_ERROR = self.cleanup_error
            return False
        error = ""
        for _attempt in range(2):
            try:
                os.unlink(self.path)
                error = ""
                break
            except FileNotFoundError:
                error = ""
                break
            except OSError as exc:
                error = _exc_note(exc)
        self.cleanup_error = error
        if error:
            # Screenshot file may remain: keep the path so
            # a retry can delete it; never invent deleted.
            LAST_CLEANUP_ERROR = (
                "frame cleanup failed: " + error)
            log.warning("%s", LAST_CLEANUP_ERROR)
            return False
        self.path = ""
        return True


def crop_region(window_rect, target_bounds, *,
                pad: int = 24,
                min_w: int = 320, min_h: int = 180) -> Optional[tuple]:
    """Region to capture: target neighbourhood clipped to its
    window.  Never the full desktop: with neither a window rect
    nor target bounds there is no safe crop and None is returned
    (the caller then refuses/degrades, it does not widen)."""
    win = _rect(window_rect)
    tgt = _rect(target_bounds)
    if win is None and tgt is None:
        return None
    if tgt is None:
        return win
    x, y, w, h = tgt
    def _int(value, default, low, high):
        return max(low, min(high, value)) \
            if isinstance(value, int) \
            and not isinstance(value, bool) else default
    pad = _int(pad, 24, 0, 512)
    min_w = _int(min_w, 320, 1, 4096)
    min_h = _int(min_h, 180, 1, 4096)
    # Grow around the target so kind labels / highlight / modal
    # edges beside it are visible, but stay inside the window.
    grow_x = max(pad, (min_w - w) // 2 if w < min_w else pad)
    grow_y = max(pad, (min_h - h) // 2 if h < min_h else pad)
    region = (x - grow_x, y - grow_y, w + 2 * grow_x,
              h + 2 * grow_y)
    if win is not None:
        region = _intersect(region, win)
        if region is None:
            # Target outside its own window: moved/stale UI or
            # wrong window.  Capture the window, not the stale
            # coordinates (which may now show another app).
            return win
    return region


def _rect(value) -> Optional[tuple]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if any(isinstance(v, bool)
           or not isinstance(v, (int, float))
           or not (-100000 <= v <= 100000) for v in value):
        return None
    x, y, w, h = (float(v) for v in value)
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        return None
    if w < 1 or h < 1 or w > 16384 or h > 16384 \
            or abs(x) > 100000 or abs(y) > 100000:
        return None
    # Minimized/off-screen sentinel coordinates are not a region.
    if x <= -30000 or y <= -30000:
        return None
    return (math.floor(x), math.floor(y),
            math.ceil(w), math.ceil(h))


def _intersect(a: tuple, b: tuple,
               min_size: int = 8) -> Optional[tuple]:
    a, b = _rect(a), _rect(b)
    if a is None or b is None:
        return None
    x = max(a[0], b[0])
    y = max(a[1], b[1])
    right = min(a[0] + a[2], b[0] + b[2])
    bottom = min(a[1] + a[3], b[1] + b[3])
    if right - x < min_size or bottom - y < min_size:
        return None
    return (x, y, right - x, bottom - y)


def frame_digest(data: bytes) -> str:
    if not isinstance(data, (bytes, bytearray)):
        return ""
    return hashlib.sha256(bytes(data)).hexdigest()


def assess_blank(path: str) -> Optional[bool]:
    """True when the crop is (near-)uniform: black/blank frame,
    protected content, or a window that did not paint.  None when
    it cannot be assessed (no PIL / unreadable)."""
    global LAST_BLANK_ERROR
    try:
        from PIL import Image
    except ImportError as exc:
        LAST_BLANK_ERROR = (
            "blank assessment unavailable: "
            + _exc_note(exc))
        return None
    try:
        with Image.open(path) as img:
            if img.size[0] > 16384 or img.size[1] > 16384 \
                    or img.size[0] * img.size[1] > 40000000:
                LAST_BLANK_ERROR = "frame dimensions oversized"
                return None
            # Alpha-weighted luminance (crazy117): fully
            # transparent pixels are invisible whatever RGB
            # they carry; convert("L") read a transparent
            # pattern as visible content.
            if img.mode in ("RGBA", "LA", "PA") or (
                    img.mode == "P"
                    and "transparency" in img.info):
                rgba = img.convert("RGBA")
                lum = rgba.convert("L")
                alpha = rgba.getchannel("A")
                from PIL import ImageChops
                small = ImageChops.multiply(
                    lum, alpha).resize((32, 32))
            else:
                small = img.convert("L").resize((32, 32))
            pixels = list(small.get_flattened_data()
                          if hasattr(small, "get_flattened_data")
                          else small.getdata())
    except Exception as exc:
        LAST_BLANK_ERROR = (
            "blank assessment failed: " + _exc_note(exc))
        log.warning("%s", LAST_BLANK_ERROR)
        return None
    LAST_BLANK_ERROR = ""
    if not pixels:
        return True
    lo, hi = min(pixels), max(pixels)
    mean = sum(pixels) / len(pixels)
    variance = sum((p - mean) ** 2 for p in pixels) / len(pixels)
    return (hi - lo) <= 6 or variance <= 4.0


def redact_regions(path: str, region: tuple,
                   sensitive_bounds: Sequence[tuple]) -> bool:
    """Black out sensitive sub-regions inside the crop in place.
    False when redaction was needed but could not be done -- the
    caller must then withhold the frame entirely."""
    region = _rect(region)
    if region is None:
        return _redaction_failed("redaction region invalid")
    if not isinstance(sensitive_bounds, (list, tuple)):
        return _redaction_failed(
            "sensitive bounds malformed") \
            if sensitive_bounds else True
    if len(sensitive_bounds) > 64:
        return _redaction_failed(
            "sensitive bounds exceed redaction cap")
    boxes = []
    for bounds in sensitive_bounds[:64]:
        rect = _rect(bounds)
        if rect is None:
            # A declared sensitive region we cannot locate is a
            # redaction failure, never a silent pass: the caller
            # withholds the frame.
            return _redaction_failed(
                "declared sensitive region unlocatable")
        clipped = _intersect(rect, region, min_size=1)
        if clipped is None and _intersect(
                rect, region, min_size=1) is None and (
                rect[0] < region[0] + region[2]
                and region[0] < rect[0] + rect[2]
                and rect[1] < region[1] + region[3]
                and region[1] < rect[1] + rect[3]):
            return _redaction_failed(
                "sensitive region overlap unclippable")
        if clipped is not None:
            boxes.append((clipped[0] - region[0],
                          clipped[1] - region[1],
                          clipped[0] - region[0] + clipped[2],
                          clipped[1] - region[1] + clipped[3]))
    if not boxes:
        return True
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        return _redaction_failed(
            "redaction unavailable (PIL missing)", exc)
    try:
        with Image.open(path) as img:
            if img.size[0] > 16384 or img.size[1] > 16384 \
                    or img.size[0] * img.size[1] > 40000000:
                return _redaction_failed(
                    "frame dimensions oversized")
            img = img.convert("RGB")
            # Boxes are crop/region coords; the captured image
            # may be scaled (HiDPI): scale before blacking or
            # the secret stays visible beside the black box.
            sx = img.size[0] / float(region[2])
            sy = img.size[1] / float(region[3])
            draw = ImageDraw.Draw(img)
            for box in boxes:
                draw.rectangle(
                    [int(box[0] * sx), int(box[1] * sy),
                     max(int(box[0] * sx),
                         math.ceil(box[2] * sx) - 1),
                     max(int(box[1] * sy),
                         math.ceil(box[3] * sy) - 1)],
                    fill=(0, 0, 0))
            img.save(path)
        return True
    except Exception as exc:
        return _redaction_failed("redaction failed", exc)


# -- neighbour-field privacy ---------------------------------------
# Secret shapes a neighbour OCR row can carry even without a
# label beside it.  Detection is deliberately over-inclusive:
# blacking a neighbour band costs context, leaking a credential
# to a cloud vision model costs the credential.
_MASKED_RUN = re.compile(r"[•●·*]{4,}")
_BARE_CODE = re.compile(r"^\d{4,8}$")
_CARD_LIKE = re.compile(r"^(?:\d[ -]?){12,19}$")
_LONG_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-+/=]{23,}$")
_HEX_TOKEN = re.compile(r"^[0-9a-fA-F]{32,}$")
_EMAIL_LIKE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Phone value: labelled, international, or Indian mobile shape.
# A bare 10-digit run starting 6-9 is masked as a possible
# mobile: blacking an order-id neighbour costs context,
# leaking a phone number to a vision model costs privacy.
_PHONE_LIKE = re.compile(
    r"(?:\b(?:phone|mobile|cell|contact|whatsapp|telephone|tel)\b"
    r"[^0-9+]{0,16}\+?\d[\d\s-]{6,}\d"
    r"|\+\d{1,3}[\s-]?\d{4,5}[\s-]?\d{4,6}\b"
    r"|\b0?[6-9]\d{4}[\s-]?\d{5}\b"
    r"|\b0[6-9]\d{9}\b)", re.IGNORECASE)
# Personal-finance label + amount in one row ("salary
# 1,50,000 rupees", "balance Rs 52,340", "EMI due 12,400").
# Label alone ("salary account", "balance check") and public
# price alone ("price Rs 999") stay ordinary.
_FIN_LABEL = re.compile(
    r"\b(?:salary|balance|income|earnings|ctc|savings|loan|"
    r"emi|outstanding|credit\s+limit|amount\s+due|"
    r"bank\s+balance|account\s+balance|monthly\s+pay|"
    r"take[-\s]home|net\s+pay|gross\s+pay)\b", re.IGNORECASE)
_AMOUNT_LIKE = re.compile(
    r"(?:(?:rs\.?|inr|₹|\$|€|£)\s*\d[\d,]*\.?\d*"
    r"|\d{1,3}(?:,\d{2,3})+(?:\.\d+)?"
    r"|\d{4,}(?:\.\d+)?"
    r"|\d+\s*(?:rupees?|rs\.?|inr|lakh|lakhs|crore|k)\b)",
    re.IGNORECASE)
# Identity PII label + value in one row.  A date alone is an
# ordinary calendar row and a street name alone is a place;
# labelled ("date of birth 01/01/2009", "address: 12 MG Road
# Thane", "DOB 1 Jan 2009") or house-number-shaped
# ("12 MG Road, Thane 400601") it is personal.
_DATE_LIKE = (
    r"(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}"
    r"|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}"
    r"|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|"
    r"nov|dec)[a-z]*\.?\s+\d{4}"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
    r"[a-z]*\.?\s+\d{1,2},?\s+\d{4})")
_DOB_VALUE = re.compile(
    r"\b(?:date\s+of\s+birth|d\.?o\.?b\.?|born\s+on|"
    r"birth\s*date|janm\s*(?:tithi|din|tareekh|tarikh|date)|"
    r"जन्म\s*(?:तिथि|दिन|तारीख))\b"
    r"[^0-9a-z]{0,12}" + _DATE_LIKE, re.IGNORECASE)
_STREET_SUFFIX = (
    r"(?:road|rd|street|st|avenue|ave|lane|ln|nagar|chowk|"
    r"marg|path|boulevard|blvd|drive|dr|court|ct|place|pl|"
    r"sector|block|phase|extension|extn|colony|society|"
    r"apartments?|residency|tower|building|bldg|floor|flat|"
    r"plot|house|bungalow|villa)")
_ADDRESS_VALUE = re.compile(
    r"(?:\b(?:home|residential|postal|permanent|current|"
    r"mailing|billing|shipping)?\s*address\b\s*[:\-]\s*\S"
    r"|\baddress\b[^0-9]{0,12}\d{1,5}\b[^;]{0,60}?\b"
    + _STREET_SUFFIX + r"\b"
    r"|\b\d{1,5}[a-z]?\s+(?:[a-z0-9.'-]+\s+){0,4}?"
    + _STREET_SUFFIX + r"\b[^0-9]{0,40}?\b\d{6}\b"
    r"|\bflat\s+(?:no\.?\s*)?\d+[a-z]?\b[^;]{0,60}?\b"
    + _STREET_SUFFIX + r"\b"
    # Hindi address label: "pata: 12 station road thane",
    # "mera pata 12 station road".  Bare "pata" is also
    # "know" ("pata hai kya"), so a colon or a house-number
    # + street shape is required.
    r"|\b(?:mera\s+|ghar\s+ka\s+|apna\s+)?pata\s*[:\-]\s*\S"
    r"|\bpata\s+\d{1,5}[a-z]?\b[^;]{0,60}?\b"
    + _STREET_SUFFIX + r"\b"
    r"|पता\s*[:\-]\s*\S)",
    re.IGNORECASE)


def ocr_row_is_sensitive(text: Any) -> bool:
    """One local-OCR row naming or carrying a secret value."""
    if not isinstance(text, str):
        # Unknown row shape: privacy fails closed.
        return True
    if len(text) > 1000:
        # Secret past the row cap: judge overlapping chunks,
        # never the truncated prefix alone.
        return any(ocr_row_is_sensitive(
            text[start:start + 1000])
            for start in range(0, len(text), 900))
    s = text[:1000].strip()
    if not s:
        return False
    if is_sensitive_label(s):
        return True
    try:
        from friday.secrets_text import (
            contains_secret, contains_sensitive_id,
            mentions_secret_label)
        if contains_secret(s) or contains_sensitive_id(s) \
                or mentions_secret_label(s):
            return True
    except Exception as exc:
        # Scanner failure is privacy fail-open if the row
        # is judged ordinary: treat it as sensitive. Log
        # the type only, never the row text.
        log.warning(
            "sensitive-row scanner failed (%s); row "
            "treated as sensitive", type(exc).__name__)
        return True
    if _MASKED_RUN.search(s):
        return True
    if _PHONE_LIKE.search(s):
        return True
    if _FIN_LABEL.search(s) and _AMOUNT_LIKE.search(s):
        return True
    if _DOB_VALUE.search(s) or _ADDRESS_VALUE.search(s):
        return True
    compact = s.replace(" ", "")
    digits_only = re.sub(r"[\s.\-]", "", s)
    if _BARE_CODE.match(compact) or _CARD_LIKE.match(s):
        return True
    if re.fullmatch(r"\d{4,8}", digits_only) and \
            any(c in s for c in " .-"):
        return True
    if re.fullmatch(r"\d{12,19}", digits_only):
        return True
    if _EMAIL_LIKE.match(compact) or re.search(
            r"[^@\s]+@[^@\s]+\.[^@\s]+", s):
        return True
    if _HEX_TOKEN.match(compact):
        return True
    if _LONG_TOKEN.match(compact) and \
            any(c.isdigit() for c in compact) and \
            any(c.isalpha() for c in compact):
        return True
    # Label+value in one row ("Password hunter2", "OTP 483920")
    # is already caught by the label check above; a value with
    # a credential prefix shape is caught by contains_secret.
    return False


_LABEL_FILLER = frozenset({
    "enter", "your", "the", "a", "an", "required", "field",
    "code", "number", "id", "please", "type", "input",
    "confirm", "new", "current", "old", "change", "reset",
    "forgot", "show", "hide", "visible", "hidden"})


def _label_only_sensitive(text) -> bool:
    """True when a sensitive row is only the field label, with
    no value riding along ("Password" vs "Password hunter2").
    Only the former may be exempted as the target control."""
    if not isinstance(text, str):
        return False
    words = _words(text[:1000])
    if not words:
        return False
    sensitive = {w for phrase in _SENSITIVE_WORDS
                 for w in phrase.split()} | {
        w for phrase in _SENSITIVE_PHRASES
        for w in phrase.split()}
    return all(w in sensitive or w in _LABEL_FILLER
               for w in words)


def _sensitive_ocr_regions(rows, *, target_label="",
                           crop_w=0, crop_h=0):
    """(own_boxes, band_boxes, unlocatable).  Own boxes are
    the secret rows themselves (blacked wherever they sit);
    band boxes are the precautionary value neighbourhood of a
    sensitive label (blacked except over the target interior,
    so a label beside the control does not blind the judge
    to the control itself)."""
    boxes = []
    band = []
    unlocatable = False
    want = _norm(target_label)
    if not isinstance(rows, (list, tuple)):
        return boxes, band, True
    if len(rows) > 1000:
        # A secret row past the cap would go unmasked.
        unlocatable = True
    if not (isinstance(crop_w, int)
            and not isinstance(crop_w, bool) and crop_w >= 0):
        crop_w = 0
    if not (isinstance(crop_h, int)
            and not isinstance(crop_h, bool) and crop_h >= 0):
        crop_h = 0
    for row in rows[:1000]:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            unlocatable = True
            continue
        text, bounds = row
        if not isinstance(text, str):
            unlocatable = True
            continue
        if not ocr_row_is_sensitive(text):
            continue
        if want and _norm(text) == want \
                and _label_only_sensitive(text):
            continue
        rect = _rect(bounds) if bounds else None
        if rect is None:
            unlocatable = True
            continue
        if crop_w > 0 and crop_h > 0 and (
                rect[0] >= crop_w or rect[1] >= crop_h
                or rect[0] + rect[2] <= 0
                or rect[1] + rect[3] <= 0):
            # Bounds outside the crop (e.g. screen coords from
            # a provider violating the crop-coord contract):
            # the secret cannot be located in this frame.
            unlocatable = True
            continue
        x, y, w, h = rect
        # Own box, expanded a little for OCR box slack.
        boxes.append((max(0, x - 4), max(0, y - 3),
                      w + 8, h + 6))
        if is_sensitive_label(text):
            band_w = crop_w if crop_w > 0 else x + w + 400
            # Same-row value (either side), field below the
            # label, and field above it (label-below-field /
            # floating-label layouts): band spans both.
            band.append((0, max(0, int(y - 2.2 * h)),
                         band_w, int(4.9 * h)))
    return boxes, band, unlocatable


def _clear_zone(region: tuple, target_bounds) -> Optional[tuple]:
    """Target box in crop coords worth keeping legible, or
    None when neighbours cannot be excluded around it: no
    target bounds, target outside the crop, or target covering
    (nearly) the whole crop (whole-window/editor shape)."""
    tgt = _rect(target_bounds)
    if tgt is None or not region:
        return None
    clipped = _intersect(tgt, region)
    if clipped is None:
        return None
    # A stale target mostly outside its crop is not a clear
    # zone anchor either.
    if clipped[2] * clipped[3] < 0.5 * tgt[2] * tgt[3]:
        return None
    if clipped[2] * clipped[3] >= 0.8 * region[2] * region[3]:
        return None
    margin = 6
    x = max(region[0], clipped[0] - margin)
    y = max(region[1], clipped[1] - margin)
    right = min(region[0] + region[2],
                clipped[0] + clipped[2] + margin)
    bottom = min(region[1] + region[3],
                 clipped[1] + clipped[3] + margin)
    if (right - x) * (bottom - y) >= \
            0.9 * region[2] * region[3]:
        return None
    return (x - region[0], y - region[1],
            right - x, bottom - y)


def mask_neighbour_regions(path: str, region: tuple,
                           target_bounds,
                           sensitive_boxes=(),
                           band_boxes=()) -> bool:
    """Pixelate everything outside the target clear zone and
    black out sensitive OCR boxes, in place.  False when
    masking cannot be performed (no PIL / unreadable / no
    clear zone): caller withholds the frame from vision.
    Pixelation (coarse blocks) preserves modal/highlight
    shapes for the vision judge while making neighbour text,
    codes and QR-like patterns illegible; secret-shaped rows
    are additionally blacked outright."""
    region = _rect(region)
    if region is None:
        return False
    if not isinstance(sensitive_boxes, (list, tuple)) \
            or not isinstance(band_boxes, (list, tuple)) \
            or len(sensitive_boxes) > 1000 \
            or len(band_boxes) > 1000:
        return False
    clear = _clear_zone(region, target_bounds)
    if clear is None:
        return False
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        return _redaction_failed(
            "redaction unavailable (PIL missing)", exc)
    try:
        with Image.open(path) as img:
            if img.size[0] > 16384 or img.size[1] > 16384 \
                    or img.size[0] * img.size[1] > 40000000:
                return False
            img = img.convert("RGB")
            img_w, img_h = img.size
            if img_w <= 0 or img_h <= 0:
                return False
            sx = img_w / float(region[2])
            sy = img_h / float(region[3])

            def scale(box):
                x, y, w, h = box
                return (max(0, int(x * sx)), max(0, int(y * sy)),
                        min(img_w, math.ceil((x + w) * sx)),
                        min(img_h, math.ceil((y + h) * sy)))

            block = max(16, int(32 * max(sx, sy)))
            small = img.resize(
                (max(1, img_w // block), max(1, img_h // block)),
                Image.BILINEAR)
            masked = small.resize((img_w, img_h), Image.NEAREST)
            cx0, cy0, cx1, cy1 = scale(clear)
            if cx1 <= cx0 or cy1 <= cy0:
                return False
            masked.paste(img.crop((cx0, cy0, cx1, cy1)),
                         (cx0, cy0))
            draw = ImageDraw.Draw(masked)
            for box in band_boxes[:1000]:
                rect = _rect(box)
                if rect is None:
                    return False
                x0, y0, x1, y1 = scale(rect)
                if x1 <= 0 or y1 <= 0 or x0 >= img_w or y0 >= img_h:
                    return False
                if x1 > x0 and y1 > y0:
                    draw.rectangle([x0, y0, x1 - 1, y1 - 1],
                                   fill=(0, 0, 0))
            # Restore the target interior (not the margin):
            # precautionary bands must not blind the judge to
            # the control being verified.  Own secret boxes
            # below still black wherever they sit.
            tgt = _rect(target_bounds)
            clipped = _intersect(tgt, region) if tgt else None
            if clipped is not None:
                inner = (clipped[0] - region[0],
                         clipped[1] - region[1],
                         clipped[2], clipped[3])
                ix0, iy0, ix1, iy1 = scale(inner)
                if ix1 > ix0 and iy1 > iy0:
                    masked.paste(
                        img.crop((ix0, iy0, ix1, iy1)),
                        (ix0, iy0))
                    draw = ImageDraw.Draw(masked)
            for box in sensitive_boxes[:1000]:
                rect = _rect(box)
                if rect is None:
                    return False
                x0, y0, x1, y1 = scale(rect)
                if x1 <= 0 or y1 <= 0 or x0 >= img_w or y0 >= img_h:
                    # Declared sensitive box outside the crop
                    # cannot be blacked: fail closed.
                    return False
                if x1 > x0 and y1 > y0:
                    draw.rectangle([x0, y0, x1 - 1, y1 - 1],
                                   fill=(0, 0, 0))
            masked.save(path)
        return True
    except Exception as exc:
        return _redaction_failed("neighbour masking failed", exc)


def black_out_boxes(path: str, region: tuple, boxes,
                    band_boxes=(), target_bounds=None) -> bool:
    """Black OCR sensitive boxes (crop coords) in an otherwise
    caller-cleared crop.  False = could not redact."""
    if not isinstance(boxes, (list, tuple)) \
            or not isinstance(band_boxes, (list, tuple)) \
            or len(boxes) > 1000 or len(band_boxes) > 1000:
        return False
    region = _rect(region)
    if region is None:
        return False
    if not boxes and not band_boxes:
        return True
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:
        return _redaction_failed(
            "redaction unavailable (PIL missing)", exc)
    try:
        with Image.open(path) as img:
            if img.size[0] > 16384 or img.size[1] > 16384 \
                    or img.size[0] * img.size[1] > 40000000:
                return False
            img = img.convert("RGB")
            img_w, img_h = img.size
            sx = img_w / float(region[2])
            sy = img_h / float(region[3])
            original = img.copy()
            draw = ImageDraw.Draw(img)

            def black(box):
                rect = _rect(box)
                if rect is None:
                    return False
                x, y, w, h = rect
                if x + w <= 0 or y + h <= 0 or \
                        x >= region[2] or y >= region[3]:
                    return False
                draw.rectangle(
                    [max(0, int(x * sx)), max(0, int(y * sy)),
                     min(img_w, math.ceil((x + w) * sx)) - 1,
                     min(img_h, math.ceil((y + h) * sy)) - 1],
                    fill=(0, 0, 0))
                return True

            for box in band_boxes[:1000]:
                if not black(box):
                    return False
            # Precautionary bands spare the target interior.
            tgt = _rect(target_bounds)
            clipped = _intersect(tgt, region) if tgt else None
            if clipped is not None:
                ix0 = max(0, int((clipped[0] - region[0]) * sx))
                iy0 = max(0, int((clipped[1] - region[1]) * sy))
                ix1 = min(img_w, int(
                    (clipped[0] - region[0] + clipped[2]) * sx))
                iy1 = min(img_h, int(
                    (clipped[1] - region[1] + clipped[3]) * sy))
                if ix1 > ix0 and iy1 > iy0:
                    img.paste(
                        original.crop((ix0, iy0, ix1, iy1)),
                        (ix0, iy0))
                    draw = ImageDraw.Draw(img)
            for box in boxes[:1000]:
                if not black(box):
                    return False
            img.save(path)
        return True
    except Exception as exc:
        return _redaction_failed("redaction failed", exc)


def parse_vision_verdict(raw: Any) -> Dict[str, Any]:
    """Tolerant JSON verdict parse; {} when unusable.  A model
    that answers prose instead of the schema proves nothing."""
    known = ("match", "observed_label", "observed_kind",
             "modal_present", "occluded", "confidence",
             "note")

    def _bounded(parsed):
        out = {}
        for k in known:
            if k not in parsed:
                continue
            value = parsed[k]
            if isinstance(value, str):
                out[k] = value[:1000]
            elif isinstance(value, bool) or value is None:
                out[k] = value
            elif isinstance(value, (int, float)) and \
                    abs(value) <= 1000:
                out[k] = value
            else:
                # Corrupt/huge verdict field: keep a marker
                # type so downstream strict checks reject it,
                # never the unbounded value itself.
                out[k] = type(value).__name__
        return out

    def _contradictory(parsed, _depth=0):
        # Key spellings normalise (timedOut / needs-approval /
        # OK name the same verdict fields as timed_out /
        # needs_approval / ok); a camelCase failure sibling
        # beside a match claim is still a contradiction.
        def _compact(key):
            return re.sub(r"[^a-z0-9]", "", str(key).lower())
        rows = {}
        for key, value in list(parsed.items())[:64]:
            rows.setdefault(_compact(key), value)
        if rows.get("error") not in (None, ""):
            return True
        # Explicit-failure / not-done siblings beside a match
        # claim: verified/done/visible/allowed/approved/
        # foreground present and not exactly True, or a
        # denied/blocked/failed flag not exactly False, is a
        # contradictory verdict, never proof.
        for key in ("ok", "success", "complete", "completed", "verified", "done", "visible", "allowed", "approved", "foreground", "passed", "succeeded", "ready", "landed", "executed", "applied", "sent", "played", "confirmed"):
            if key in rows and rows.get(key) is not True:
                return True
        for key in ("denied", "blocked", "failed", "failure", "cancelled", "canceled", "refused", "killed", "timedout", "timeout", "partial", "skipped", "incomplete", "unverified", "needsapproval", "needschoice", "unknown", "notfound", "captcha", "stale", "ambiguous", "hidden", "disabled", "offscreen", "aborted", "expired", "truncated"):
            if key in rows and rows.get(key) is not False:
                return True
        # Nonzero error/exit codes, HTTP failures and
        # failure counts beside a match are contradictions,
        # however the producer spelled the field.
        for key in ("errorcode", "exitcode", "returncode",
                    "rc", "failedcount", "failurecount",
                    "errorcount", "errors"):
            value = rows.get(key)
            if isinstance(value, (list, tuple)) and value:
                return True
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool) \
                    and value != 0:
                return True
        for key in ("httpstatus", "statuscode"):
            value = rows.get(key)
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool) \
                    and value >= 400:
                return True
        for _field in ("status", "result", "state",
                       "outcome", "verdict"):
            if _field in rows:
                _value = rows.get(_field)
                if isinstance(_value, dict):
                    if _depth < 2 and _contradictory(
                            _value, _depth + 1):
                        return True
                    continue
                if not isinstance(_value, str):
                    return True
                _norm = re.sub(r"[^a-z0-9]+", "_",
                               _value.strip().lower()
                               ).strip("_")
                if _norm in (
                        "failed", "failure", "error", "errored", "unknown", "partial", "cancelled", "canceled", "refused", "blocked", "captcha", "truncated", "pending", "incomplete", "in_progress", "not_ok", "unsuccessful", "timed_out", "timeout", "denied", "killed", "needs_approval", "needs_choice", "skipped", "unverified", "not_found", "stale", "ambiguous", "hidden", "disabled", "offscreen", "aborted", "expired", "awaiting_approval", "needs_human", "human", "ask", "not_confirmed", "unconfirmed", "not_visible", "fail", "undelivered", "not_sent", "partial_failure") \
                        or _norm.endswith(("_failed", "_failure")) \
                        or _norm.startswith("not_"):
                    return True
        # A nested detail/data/response verdict contradicting
        # the outer match is the same contradiction one
        # level down.
        if _depth < 2:
            for key in ("detail", "data", "response",
                        "payload"):
                value = rows.get(key)
                if isinstance(value, dict) and _contradictory(
                        value, _depth + 1):
                    return True
        return False

    if isinstance(raw, dict):
        return {} if _contradictory(raw) else _bounded(raw)
    if not isinstance(raw, str) or len(raw) > 20000:
        return {}
    text = raw.strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    # Exactly one JSON object: trailing/leading extra objects
    # or duplicate keys are an ambiguous verdict.
    candidate = text[start:end + 1]
    try:
        parsed = json.loads(
            candidate,
            object_pairs_hook=lambda pairs: (
                (_ for _ in ()).throw(ValueError("duplicate key"))
                if len({k for k, _v in pairs}) != len(pairs)
                else dict(pairs)))
    except ValueError:
        return {}
    if not isinstance(parsed, dict) or _contradictory(parsed):
        return {}
    # Reject a second object hiding in prose around the first.
    rest = (text[:start] + text[end + 1:]).strip()
    if "{" in rest or "}" in rest:
        return {}
    return _bounded(parsed)


_FAILURE_EVIDENCE = re.compile(
    r"\b(failed|failure|not found|unknown|unverified|"
    r"mismatch|cancelled|canceled|timed out|timeout|"
    r"refused|blocked|denied|not playing|did not|"
    r"could not|unable to|error)\b", re.IGNORECASE)
_FAILURE_NEGATED = re.compile(
    r"\b(no|without|zero)\s+(?:\w+\s+){0,2}error\b|"
    r"\berror\s+(?:dialog\s+)?"
    r"(?:gone|closed|dismissed|cleared)\b",
    re.IGNORECASE)


def _ocr_confidence_ok(value) -> bool:
    """OCR row confidence: a real number at/above the vision
    floor (0-1 or percent).  Bool/NaN/corrupt/low is not
    evidence a consequential click may rest on."""
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return False
    if not math.isfinite(float(value)):
        return False
    return 0.55 <= float(value) <= 1.0 \
        or 55.0 <= float(value) <= 100.0


def _failure_evidence_text(text) -> bool:
    """Explicit-failure wording in read-back evidence.  A
    negated error ("no error dialog", "error dialog gone")
    is the success shape, not a failure."""
    if not isinstance(text, str) or not text.strip():
        return False
    cleaned = _FAILURE_NEGATED.sub(" ", text[:2000])
    return bool(_FAILURE_EVIDENCE.search(cleaned))


class VisionClosedLoop:
    """Before/after visual verification for consequential actions."""

    def __init__(self, *, capture=None, ocr=None, vision=None,
                 enabled: bool = True,
                 max_vision_calls: int = 2,
                 vision_timeout_s: float = 12.0,
                 cache_size: int = 32,
                 clock: Callable[[], float] = time.monotonic):
        self._capture = capture
        self._ocr = ocr
        self._vision = vision
        self.enabled = enabled is True

        def _bounded_int(value, default, low, high):
            if isinstance(value, bool) \
                    or not isinstance(value, int):
                return default
            return max(low, min(high, value))

        self.max_vision_calls = _bounded_int(
            max_vision_calls, 2, 0, 20)
        if isinstance(vision_timeout_s, bool) \
                or not isinstance(vision_timeout_s, (int, float)) \
                or not 0 < vision_timeout_s <= 120:
            vision_timeout_s = 12.0
        self.vision_timeout_s = float(vision_timeout_s)
        self._clock = clock if callable(clock) \
            else time.monotonic
        self._cache: Dict[str, Decision] = {}
        self._cache_order: List[str] = []
        self._cache_size = _bounded_int(cache_size, 32, 0, 256)
        # Global provider concurrency bound. The per-action
        # budget is per-thread, so N concurrent tasks could
        # otherwise start N vision threads/provider calls at
        # once (measured: 32/32 concurrent, and the timed-out
        # orphan cap raced the same way). A slot is held by
        # the worker until the provider actually returns, so
        # timed-out orphans still count against the bound.
        self._vision_slots = threading.BoundedSemaphore(4)
        self._vision_orphans: list = []
        self._orphan_frame_paths: set = set()
        # Counters for latency/resource evidence; reset per action
        # by begin_action().
        self.stats = {"vision_calls": 0, "ocr_calls": 0,
                      "captures": 0, "cache_hits": 0,
                      "withheld": 0, "blank": 0,
                      "vision_ms": 0.0, "ocr_ms": 0.0,
                      "capture_ms": 0.0, "latency_ms": 0.0}
        self._action_vision_calls = 0
        self._local = threading.local()
        self._lock = threading.Lock()
        self.last_decision: Optional[Decision] = None
        self.last_capture_error = ""
        self.last_ocr_error = ""
        self.last_blank_error = ""
        self.last_cleanup_error = ""

    # -- wiring -----------------------------------------------------
    def attach_vision(self, vision) -> None:
        with self._lock:
            self._vision = vision
            self._cache.clear()
            self._cache_order.clear()

    def attach_ocr(self, ocr) -> None:
        with self._lock:
            self._ocr = ocr
            self._cache.clear()
            self._cache_order.clear()

    def attach_capture(self, capture) -> None:
        with self._lock:
            self._capture = capture
            self._cache.clear()
            self._cache_order.clear()

    @property
    def vision_available(self) -> bool:
        return self._vision is not None

    @property
    def ocr_available(self) -> bool:
        return self._ocr is not None

    @property
    def reader_available(self) -> bool:
        """Any pixel reader (vision model or local OCR).  OCR
        alone can judge a crop; gating visual checks on the
        vision model alone silently skipped them whenever the
        free model was absent/quota-exhausted."""
        return self._vision is not None or self._ocr is not None

    @property
    def capture_available(self) -> bool:
        return self._capture is not None

    def stats_snapshot(self) -> Dict[str, Any]:
        return dict(self.stats)

    @staticmethod
    def stats_delta(before: Dict[str, Any],
                    after: Dict[str, Any]) -> Dict[str, Any]:
        """Per-command counter delta from two snapshots."""
        def _num(mapping, key):
            if not isinstance(mapping, dict):
                return 0.0
            value = mapping.get(key, 0)
            if isinstance(value, bool) \
                    or not isinstance(value, (int, float)) \
                    or not (0 <= value <= 1e9):
                return 0.0
            return float(value)

        out = {}
        for key in ("captures", "ocr_calls", "vision_calls",
                    "cache_hits", "withheld", "blank"):
            out[key] = max(0, int(_num(after, key))
                           - int(_num(before, key)))
        out["latency_ms"] = round(max(
            0.0, _num(after, "latency_ms")
            - _num(before, "latency_ms")), 1)
        return out

    def begin_action(self) -> None:
        # Per-thread budget: concurrent tasks sharing one surface
        # must not consume/reset each other's vision allowance.
        self._local.action_vision_calls = 0
        self._action_vision_calls = 0

    @property
    def _budget_used(self) -> int:
        return int(getattr(self._local, "action_vision_calls", 0))

    @_budget_used.setter
    def _budget_used(self, value: int) -> None:
        self._local.action_vision_calls = int(value)
        self._action_vision_calls = int(value)

    # -- structured assessment --------------------------------------
    def assess(self, expect: Expectation,
               candidates: Sequence[Candidate], *,
               truncated: bool = False,
               modal_present: Optional[bool] = None,
               occluded: Optional[bool] = None,
               foreground: Optional[bool] = None,
               loading: bool = False,
               uncertainty: Sequence[Union[str, Reason]] = ()
               ) -> Tuple[str, List[Reason]]:
        """(conclusive|ambiguous|conflict, reasons) from structure
        alone.  Conflict = structure already proves the wrong
        thing would be activated; ambiguous = pixels must decide;
        conclusive = fast path, zero vision calls."""
        reasons: List[Reason] = coerce_reasons(uncertainty)
        if getattr(expect, "label_truncated", False) is not False:
            reasons.append(Reason(
                ReasonCode.CANDIDATE_LABEL_TRUNCATED,
                "expectation label truncated; identity unproven"))
        # Non-bool flags are unknown, never known-safe/known-
        # foreground: "false" must not read as foreground known,
        # occlusion absent, or modal absent.
        def _tri(value):
            return value if isinstance(value, bool) else None

        if any(v is not None and not isinstance(v, bool)
               for v in (modal_present, occluded, foreground,
                         loading, truncated)):
            # Corrupt (non-bool) flags are not the designed
            # None-unknown fast path: they impeach the caller
            # state itself and must not read as known-safe.
            reasons.append(Reason(
                ReasonCode.CALLER_UNCERTAINTY,
                "non-boolean perception flag supplied"))
        modal_present = _tri(modal_present)
        occluded = _tri(occluded)
        foreground = _tri(foreground)
        if not isinstance(loading, bool):
            loading = True
        if not isinstance(truncated, bool):
            truncated = True
        if not isinstance(candidates, (list, tuple)):
            reasons.append(Reason(
                ReasonCode.CALLER_UNCERTAINTY,
                "candidate list malformed"))
            candidates = ()
        if len(candidates) > 2000:
            reasons.append(Reason(
                ReasonCode.SCAN_TRUNCATED,
                "candidate scan truncated at 2000"))
            # A duplicate/malformed candidate past the cap
            # impeaches identity hard, not soft truncation.
            _want = _norm(expect.label)
            for _extra in candidates[2000:]:
                if not isinstance(_extra, Candidate):
                    reasons.append(Reason(
                        ReasonCode.CALLER_UNCERTAINTY,
                        "malformed candidate past scan cap"))
                    break
                if _want and _extra.enabled is True and \
                        _norm(_extra.label) == _want:
                    reasons.append(Reason(
                        ReasonCode.DUPLICATE_CANDIDATES,
                        "duplicate candidate past scan cap"))
                    break
        if any(not isinstance(c, Candidate)
               for c in candidates[:2000]):
            reasons.append(Reason(
                ReasonCode.CALLER_UNCERTAINTY,
                "malformed candidate in scan"))
        cands = [c for c in candidates[:2000]
                 if isinstance(c, Candidate)
                 and c.enabled is True]
        if foreground is False and expect.needs_highlight:
            # Keyboard activation lands on the foreground
            # window: a known-background target is a hard stop.
            # Coordinate/invoke activation activates its window;
            # occlusion (below) is the real risk there.
            return "conflict", [Reason(
                ReasonCode.TARGET_NOT_FOREGROUND,
                "target window is not foreground")]
        if occluded is True:
            reasons.append(Reason(
                ReasonCode.TARGET_OCCLUDED,
                "target may be covered by another window"))
        if modal_present is True:
            reasons.append(Reason(
                ReasonCode.MODAL_PRESENT,
                "a modal/promo is present over the target"))
        if loading:
            reasons.append(Reason(ReasonCode.SURFACE_LOADING,
                                  "surface is still loading"))
        # Unknown foreground for highlight/keyboard activation
        # is a typed soft uncertainty (below, once the chosen
        # candidate is known, pixel-sourced coordinate actions
        # get the same treatment for foreground/occlusion).
        # A UIA/DOM invoke candidate's identity does not depend
        # on z-order: occlusion cannot change which element
        # Invoke activates, so unknown occlusion does not
        # impeach it. Known-background / known-covered above
        # are hard signals.
        if foreground is None and expect.needs_highlight:
            reasons.append(Reason(
                ReasonCode.FOREGROUND_UNKNOWN_HIGHLIGHT,
                "foreground state unknown for "
                "highlight activation"))
        elif foreground is None and expect.action in (
                "key", "send", "submit"):
            reasons.append(Reason(
                ReasonCode.FOREGROUND_UNKNOWN,
                "foreground state unknown for "
                f"{expect.action} action"))

        want_label = _norm(expect.label)
        want_kind = _norm(expect.kind)
        if not want_label and not cands:
            # Empty target + empty scan proves nothing: never
            # a conclusive proceed on no candidate at all.
            reasons.append(Reason(
                ReasonCode.CALLER_UNCERTAINTY,
                "no target label and no candidate"))
        if foreground is False and expect.action in (
                "click", "type", "dismiss", "press", "activate",
                "key", "send", "submit"):
            reasons.append(Reason(
                ReasonCode.TARGET_NOT_FOREGROUND,
                "target window is not foreground"))
        if any(c.truncated_label is not True
               and c.truncated_label is not False
               for c in cands):
            # Mutated/corrupt truncation flag: identity of
            # that candidate is unknown, never exact.
            reasons.append(Reason(
                ReasonCode.CALLER_UNCERTAINTY,
                "candidate truncation flag corrupt"))
        if want_label and any(
                isinstance(c.label, str)
                and not c.label.isascii()
                and _norm(c.label) != want_label
                for c in cands):
            _fold_want = " ".join(
                _fold_confusables(w)
                for w in _words(expect.label))
            if any(_norm(c.label) != want_label
                   and " ".join(_fold_confusables(w)
                                for w in _words(c.label))
                   == _fold_want for c in cands):
                # A homoglyph twin renders as the target but
                # is a different control: duplicate ambiguity.
                reasons.append(Reason(
                    ReasonCode.DUPLICATE_CANDIDATES,
                    "homoglyph duplicate of the target label"))
        matches = []
        for cand in cands:
            label = _norm(cand.label)
            if want_label and label == want_label \
                    and cand.truncated_label is True:
                # Stored label is a prefix of the real one:
                # an exact-looking match is still unproven.
                reasons.append(Reason(
                    ReasonCode.CANDIDATE_LABEL_TRUNCATED,
                    "candidate label is truncated"))
            if want_label and label != want_label:
                # A truncated label that is a prefix of the target
                # (or vice versa) is a maybe, never a match.
                if cand.truncated_label is True or label.endswith("…") \
                        or label.endswith("..."):
                    core = label.rstrip(".… ").strip()
                    if core and (want_label.startswith(core)
                                 or core.startswith(want_label)):
                        reasons.append(Reason(
                            ReasonCode.CANDIDATE_LABEL_TRUNCATED,
                            "candidate label is truncated"))
                        matches.append(cand)
                continue
            matches.append(cand)
        if want_label and not matches:
            if truncated:
                reasons.append(Reason(
                    ReasonCode.TARGET_ABSENT_TRUNCATED_SCAN,
                    "target absent from a truncated scan"))
                return "ambiguous", reasons
            return "conflict", reasons + [Reason(
                ReasonCode.TARGET_NOT_PRESENT,
                "target not present in structured scan")]
        if len(matches) > 1:
            kinds = {c.resolved_kind() for c in matches
                     if isinstance(c.resolved_kind(), str)}
            bounds = {c.bounds for c in matches
                      if isinstance(c.bounds, tuple)}
            if len(kinds) > 1:
                reasons.append(Reason(
                    ReasonCode.SAME_LABEL_MULTIPLE_KINDS,
                    "same label exists as multiple kinds: "
                    + ", ".join(sorted(k for k in kinds if k))))
            elif len(bounds) > 1:
                reasons.append(Reason(
                    ReasonCode.SAME_LABEL_MULTIPLE_LOCATIONS,
                    "same label at multiple locations"))
            else:
                reasons.append(Reason(
                    ReasonCode.DUPLICATE_CANDIDATES,
                    "duplicate structured candidates"))
        chosen = matches[0] if matches else None
        if chosen is not None and not want_label \
                and is_consequential_label(chosen.label,
                                           chosen.role):
            # "Any" target plus a consequential candidate is
            # a blind commit: the caller never named what
            # would be activated.
            reasons.append(Reason(
                ReasonCode.CALLER_UNCERTAINTY,
                "consequential candidate without a named "
                "target label"))
        if chosen is not None and want_kind:
            got = chosen.resolved_kind()
            # Control kind (button) and content kind (track)
            # are different families: a Play button for a track
            # is not a kind conflict.  Only same-family
            # contradictions refuse.
            if got and got != want_kind and (
                    (got in _MEDIA_KINDS
                     and want_kind in _MEDIA_KINDS)
                    or (want_kind == "button"
                        and got == "dialog")):
                return "conflict", reasons + [Reason(
                    ReasonCode.KIND_CONFLICT,
                    f"candidate kind is {got}, expected "
                    f"{want_kind}")]
            # Kind unnamed in the row label is normal (exact
            # title+artist rows often carry no kind marker) and
            # does not alone impeach an exact unique candidate;
            # callers add uncertainty when a same-title trap of
            # another kind is present, and the after-state
            # identity check still verifies what started.
        if expect.needs_highlight:
            highlighted = [c for c in cands
                           if c.highlighted is True]
            if not highlighted:
                reasons.append(Reason(
                    ReasonCode.NO_HIGHLIGHTED_CANDIDATE,
                    "no highlighted candidate verified"))
            elif want_label and all(
                    _norm(c.label) != want_label
                    for c in highlighted):
                # Highlight sits on a different row: keyboard
                # activation would hit that row, not the target.
                return "conflict", reasons + [Reason(
                    ReasonCode.HIGHLIGHT_NOT_TARGET,
                    "highlighted candidate is not the target")]
            elif len(highlighted) > 1:
                reasons.append(Reason(
                    ReasonCode.MULTIPLE_HIGHLIGHTED,
                    "multiple highlighted candidates"))
        if chosen is not None and chosen.source not in (
                "uia", "dom", "gsmtc"):
            reasons.append(Reason(
                ReasonCode.CANDIDATE_FROM_PIXELS,
                "candidate did not come from structure"))
        # Coordinate activation (pixel-sourced candidate, or
        # no structured candidate at all) lands wherever the
        # pointer/foreground actually is: unknown foreground
        # or occlusion must not authorise it as conclusive.
        _coordinate = expect.action in (
            "click", "type", "dismiss", "press", "activate")
        # A pixel-sourced candidate already carries the
        # CANDIDATE_FROM_PIXELS soft reason, so it is never
        # conclusive; fg/occ codes are only needed when no
        # candidate impeaches the action at all.
        _pixel_or_none = chosen is None
        if _coordinate and _pixel_or_none:
            if foreground is None and not expect.needs_highlight:
                reasons.append(Reason(
                    ReasonCode.FOREGROUND_UNKNOWN,
                    "foreground state unknown for "
                    f"{expect.action} action"))
            if occluded is None:
                reasons.append(Reason(
                    ReasonCode.OCCLUSION_UNKNOWN,
                    "occlusion state unknown for "
                    f"{expect.action} action"))
        if truncated and not (chosen is not None
                              and chosen.highlighted is True
                              and len(matches) == 1):
            # Truncation alone does not impeach one exact,
            # highlighted, unique candidate (completeness of the
            # wider scan is not identity of this row, and the
            # after-state check still verifies identity).  Every
            # weaker shape needs pixels.
            reasons.append(Reason(
                ReasonCode.SCAN_TRUNCATED,
                "structured scan was truncated"))
        if reasons:
            return "ambiguous", reasons
        return "conclusive", []

    # -- before -------------------------------------------------------
    def verify_before(self, expect: Expectation,
                      candidates: Sequence[Candidate] = (), *,
                      truncated: bool = False,
                      modal_present: Optional[bool] = None,
                      occluded: Optional[bool] = None,
                      foreground: Optional[bool] = None,
                      loading: bool = False,
                      uncertainty: Sequence[Union[str, Reason]] = ()
                      ) -> Decision:
        started = self._clock()
        if not self.enabled or expect.consequential is False:
            return self._finish(Decision(
                "skipped", "vision loop off or action not "
                "consequential"), started)
        state, reasons = self.assess(
            expect, candidates, truncated=truncated,
            modal_present=modal_present, occluded=occluded,
            foreground=foreground, loading=loading,
            uncertainty=uncertainty)
        if state == "conclusive":
            return self._finish(Decision(
                "proceed",
                "structured evidence conclusive; no vision call",
                evidence=self._evidence(expect, "structured")),
                started)
        if state == "conflict":
            return self._finish(Decision(
                "refuse", _reason_text(reasons),
                evidence=self._evidence(expect, "structured "
                                        "conflict"),
                reason_codes=tuple(r.code for r in reasons)),
                started)
        # Soft only by typed code: every reason must be a soft
        # ReasonCode member.  Caller strings coerced to hard
        # CALLER_UNCERTAINTY above, whatever their wording, so
        # a same-title trap (or anything else) phrased like a
        # soft reason cannot proceed without pixel proof.
        # Even typed soft reasons proceed without pixels only
        # when the caller declared after-state proof.
        soft_only = bool(reasons) and \
            not is_sensitive_label(expect.label) and \
            all(r.is_soft for r in reasons)
        return self._consult(
            expect, phase="before", reasons=reasons,
            started=started, soft_only=soft_only)

    # -- after --------------------------------------------------------
    def verify_after(self, expect: Expectation, *,
                     structured_ok: Optional[bool] = None,
                     structured_reason: str = "",
                     observed_label: str = "",
                     observed_kind: str = "") -> Decision:
        """End-state check.  structured_ok True with matching
        identity = conclusive, zero vision calls.  False/None or
        an identity/kind contradiction consults pixels; a visual
        mismatch is reported for bounded recovery / honest error,
        never silently upgraded to done."""
        started = self._clock()
        # Corrupt read-back fields are unknown evidence, not
        # empty-but-clean: they must not ride beside a
        # structured_ok claim into "verified".
        _corrupt_readback = any(
            value is not None and not isinstance(value, str)
            for value in (observed_label, observed_kind,
                          structured_reason))
        observed_label = observed_label[:500] \
            if isinstance(observed_label, str) else ""
        observed_kind = observed_kind[:64] \
            if isinstance(observed_kind, str) else ""
        structured_reason = structured_reason[:1000] \
            if isinstance(structured_reason, str) else ""
        if structured_ok is True and (
                _corrupt_readback
                or _failure_evidence_text(structured_reason)):
            # Explicit failure beside structured_ok is a
            # contradiction: pixels decide, never verified.
            structured_ok = None
            if not structured_reason:
                structured_reason = (
                    "structured read-back corrupt or "
                    "contradictory")
        if not self.enabled or expect.consequential is False:
            return self._finish(Decision(
                "skipped", "vision loop off or action not "
                "consequential"), started)
        if not isinstance(structured_ok, bool):
            structured_ok = None
        want_label = _norm(expect.label)
        want_kind = _norm(expect.kind)
        got_label = _norm(observed_label)
        got_kind = _norm(observed_kind) or kind_of(observed_label)
        contradiction = None
        if want_kind and got_kind and got_kind != want_kind:
            contradiction = Reason(
                ReasonCode.END_STATE_KIND_CONFLICT,
                f"end state kind is {got_kind}, "
                f"expected {want_kind}")
        elif want_label and got_label and \
                not _label_relation(want_label, got_label):
            contradiction = Reason(
                ReasonCode.END_STATE_IDENTITY_CONFLICT,
                "end state identity differs from target")
        if structured_ok is True and not contradiction:
            return self._finish(Decision(
                "verified",
                structured_reason or
                "structured end state conclusive; no vision call",
                evidence=self._evidence(expect, "structured after"),
                observed_label=observed_label,
                observed_kind=got_kind), started)
        reasons = [r for r in (contradiction,) if r]
        if structured_reason:
            reasons.append(Reason(
                ReasonCode.STRUCTURED_READBACK, structured_reason))
        if structured_ok is False and contradiction:
            # Both structure and identity say wrong: pixels only
            # get a say when structure might be stale/lying, which
            # the caller signals with structured_ok=None.  A proven
            # wrong end state is a mismatch, not a maybe.
            return self._finish(Decision(
                "mismatch",
                _reason_text(reasons),
                evidence=self._evidence(expect, "after mismatch"),
                observed_label=observed_label,
                observed_kind=got_kind,
                reason_codes=tuple(r.code for r in reasons)),
                started)
        decision = self._consult(
            expect, phase="after",
            reasons=reasons or [Reason(
                ReasonCode.END_STATE_AMBIGUOUS,
                "structured end state ambiguous")],
            started=started)
        if decision.verdict == "proceed":
            decision.verdict = "verified"
        elif decision.verdict == "refuse":
            decision.verdict = "mismatch"
        elif decision.verdict == "replan":
            decision.verdict = "unverified"
        return decision

    # -- pixel consultation -------------------------------------------
    def _consult(self, expect: Expectation, *, phase: str,
                 reasons: List[Reason], started: float,
                 soft_only: bool = False) -> Decision:
        reason_text = _reason_text(reasons)
        codes = tuple(r.code for r in reasons)
        # Soft proceed is a contract: typed soft reasons AND a
        # caller-declared after-state proof.  Either missing
        # means pixels must decide or the action refuses.
        soft_ok = soft_only and phase == "before" and \
            expect.after_proof is True
        soft_note = ""
        if soft_only and phase == "before" and \
                not expect.after_proof:
            soft_note = ("; soft uncertainty without declared "
                         "after-state proof does not proceed")

        def soft_decision(detail: str, **kw) -> Decision:
            return Decision(
                "proceed",
                "exact structured candidate; " + detail +
                " (" + reason_text + "); caller-declared "
                "after-state proof is required before done",
                evidence=self._evidence(
                    expect, "structured soft-uncertainty"),
                soft_proceed=True, requires_after_proof=True,
                reason_codes=codes, **kw)

        region = crop_region(expect.window_rect,
                             expect.target_bounds)
        if region is None or self._capture is None:
            if phase == "after":
                return self._finish(Decision(
                    "replan",
                    "end state visually unverified: no safe "
                    "target-region capture available",
                    evidence=self._evidence(
                        expect, "after unverified"),
                    reason_codes=codes), started)
            if soft_ok:
                return self._finish(soft_decision(
                    "visual check unavailable"), started)
            return self._finish(Decision(
                "refuse",
                "ambiguous structure (" + reason_text +
                ") and no safe target-region capture available; "
                "refusing a blind consequential action" +
                soft_note,
                evidence=self._evidence(expect, "no capture"),
                reason_codes=codes), started)
        frame = self._grab(region)
        if frame is None or not frame.path:
            if phase == "after":
                return self._finish(Decision(
                    "replan",
                    "end state visually unverified: target "
                    "crop capture failed",
                    evidence=self._evidence(
                        expect, "after unverified"),
                    captures=1, reason_codes=codes), started)
            _withheld = "unreadable" in \
                self.last_capture_error
            if soft_ok:
                return self._finish(soft_decision(
                    "target crop capture unavailable"
                    + (f" ({self.last_capture_error})"
                       if self.last_capture_error else ""),
                    captures=1), started)
            return self._finish(Decision(
                "refuse",
                "ambiguous structure (" + reason_text +
                ") and target-region capture failed"
                + (f" ({self.last_capture_error})"
                   if self.last_capture_error else "")
                + "; refusing a blind consequential action"
                + soft_note,
                evidence=self._evidence(expect, "capture failed"),
                captures=1, reason_codes=codes,
                withheld=_withheld,
                vision_withheld_privacy=_withheld), started)
        try:
            if frame.blank is None:
                frame.blank = assess_blank(frame.path)
                self.last_blank_error = LAST_BLANK_ERROR
            blank_unknown = frame.blank is None
            if frame.blank is True:
                return self._finish(Decision(
                    "replan",
                    "target crop is blank/black (window not "
                    "painted, protected content, or wrong "
                    "foreground); re-observe before acting",
                    evidence=self._evidence(expect, "blank frame"),
                    captures=1, blank=True,
                    reason_codes=codes), started)
            if not redact_regions(frame.path, region,
                                  expect.sensitive_bounds):
                return self._finish(Decision(
                    "refuse",
                    "sensitive region in crop could not be "
                    "redacted; frame withheld and ambiguous "
                    "action refused",
                    evidence=self._evidence(expect, "withheld"),
                    captures=1, withheld=True,
                    reason_codes=codes,
                    vision_withheld_privacy=True), started)
            cache_key = self._cache_key(
                expect, phase, frame, reasons=reasons) \
                if frame.digest else ""
            cached = self._cache.get(cache_key) \
                if cache_key else None
            if cached is not None:
                self.stats["cache_hits"] += 1
                hit = Decision(**{**cached.__dict__})
                hit.cached = True
                hit.vision_calls = 0
                hit.ocr_calls = 0
                hit.captures = 1
                return self._finish(hit, started)
            # Local OCR first, on the full crop: it judges
            # locally and its rows drive neighbour-secret
            # detection before any pixel reaches a vision
            # model.  OCR text itself never leaves except as a
            # filtered, redacted prompt hint.
            ocr_rows, ocr_calls, ocr_ok = self._run_ocr(
                frame, region)
            ocr_texts = [t for t, _b in ocr_rows]
            ocr_decision = self._judge_ocr(
                expect, phase, ocr_texts, reasons)
            if ocr_decision is not None \
                    and ocr_decision.verdict == "proceed" \
                    and (ocr_ok is not True or getattr(
                        self, "_ocr_truncated", False)):
                # Truncated/malformed/low-confidence OCR
                # inventory: a duplicate or modal may hide in
                # the unseen part, so OCR cannot confirm.
                # (Refuse/replan OCR verdicts stay: they are
                # the safe direction.)
                ocr_decision = None
            vision = self._vision
            withheld = False
            neighbours_masked = False
            if vision is not None and getattr(
                    expect, "local_only", False) is True:
                # Private-surface crop (editor document/tabs):
                # local OCR judges, frame never leaves process.
                # Wins over neighbours_safe / sensitive_bounds:
                # the target itself is private, not just its
                # neighbours.
                vision = None
                withheld = True
            elif vision is not None:
                # Neighbour-field privacy (also covers the
                # secret-bearing-label withholding).
                vision, withheld, neighbours_masked = \
                    self._prepare_vision_frame(
                        expect, frame, region, ocr_rows,
                        ocr_ok=(ocr_ok is True
                                and not getattr(
                                    self, "_ocr_truncated", False))
                        or self._ocr is None)
            if vision is None:
                if ocr_decision is not None:
                    ocr_decision.blank_unknown = blank_unknown
                    ocr_decision.ocr_calls = ocr_calls
                    ocr_decision.captures = 1
                    ocr_decision.reason_codes = codes
                    ocr_decision.vision_withheld_privacy = withheld
                    ocr_decision.withheld = withheld
                    ocr_decision.neighbours_masked = \
                        neighbours_masked
                    if ocr_ok is not True:
                        # Malformed/truncated OCR is transient:
                        # never replay its verdict from cache.
                        ocr_decision.cacheable = False
                    self._store_cache(cache_key, ocr_decision)
                    return self._finish(ocr_decision, started)
                if soft_ok:
                    return self._finish(soft_decision(
                        "OCR inconclusive and no vision model "
                        "available for this crop",
                        ocr_calls=ocr_calls, captures=1,
                        vision_withheld_privacy=withheld,
                        withheld=withheld),
                        started)
                return self._finish(Decision(
                    "refuse",
                    "ambiguous structure (" + reason_text +
                    "), OCR inconclusive and " +
                    ("crop withheld from the vision model for "
                     "neighbour-field privacy (OCR-only "
                     "fallback inconclusive)"
                     if withheld else
                     "no free/local vision model available") +
                    "; refusing a blind consequential action" +
                    soft_note,
                    evidence=self._evidence(
                        expect,
                        "privacy-withheld" if withheld
                        else "offline"),
                    ocr_calls=ocr_calls, captures=1,
                    reason_codes=codes,
                    vision_withheld_privacy=withheld,
                    withheld=withheld), started)
            if self._budget_used >= self.max_vision_calls:
                if soft_ok:
                    # Budget spent on earlier ambiguity must
                    # not convert soft uncertainty with a
                    # declared after-state proof into a hard
                    # refusal: the after-proof is the guard,
                    # pixels are reserved for hard conflicts.
                    return self._finish(soft_decision(
                        "vision budget exhausted",
                        ocr_calls=ocr_calls, captures=1,
                        neighbours_masked=neighbours_masked),
                        started)
                return self._finish(Decision(
                    "refuse",
                    "vision call budget for this action is "
                    "exhausted and structure is still ambiguous; "
                    "refusing a blind consequential action",
                    evidence=self._evidence(expect, "budget"),
                    ocr_calls=ocr_calls, captures=1,
                    reason_codes=codes,
                    neighbours_masked=neighbours_masked), started)
            hint_texts = self._prompt_hint_texts(
                expect, region, ocr_rows)
            decision = self._run_vision(
                expect, phase, frame, region, hint_texts, reasons)
            decision.blank_unknown = blank_unknown
            decision.ocr_calls = ocr_calls
            decision.captures = 1
            decision.reason_codes = codes
            decision.neighbours_masked = neighbours_masked
            # OCR/vision conflict: pixels from two independent
            # readers disagreeing is itself a stop signal.
            if ocr_decision is not None and \
                    ocr_decision.verdict != decision.verdict and \
                    ocr_decision.verdict in ("proceed", "refuse") \
                    and decision.verdict in ("proceed", "refuse"):
                decision = Decision(
                    "replan",
                    "OCR and vision disagree on the target crop "
                    f"(ocr={ocr_decision.verdict}, "
                    f"vision={decision.verdict}); re-observe "
                    "instead of clicking through the conflict",
                    evidence=self._evidence(expect, "ocr/vision "
                                            "conflict"),
                    vision_calls=decision.vision_calls,
                    ocr_calls=ocr_calls, captures=1,
                    modal_present=decision.modal_present,
                    occluded=decision.occluded,
                    reason_codes=codes,
                    neighbours_masked=neighbours_masked)
            self._store_cache(cache_key, decision)
            return self._finish(decision, started)
        finally:
            if frame.path not in getattr(
                    self, "_orphan_frame_paths", set()):
                frame.cleanup()

    @staticmethod
    def _prompt_hint_texts(expect, region, ocr_rows):
        """OCR rows safe to hint to a vision model: never a
        secret row, and never a row inside a sensitive label's
        value band (the unlabelled value beside/above/below
        the label is exactly what must not leak as text)."""
        own, band, _unloc = _sensitive_ocr_regions(
            ocr_rows, target_label=expect.label,
            crop_w=region[2], crop_h=region[3])
        boxes = own + band
        want = _norm(expect.label)
        out = []
        if not isinstance(ocr_rows, (list, tuple)):
            return out
        region = _rect(region)
        if region is None:
            return out
        for row in ocr_rows[:1000]:
            if not isinstance(row, (list, tuple)) \
                    or len(row) != 2:
                continue
            text, bounds = row
            if not isinstance(text, str):
                continue
            exempt = _norm(text) == want \
                and _label_only_sensitive(text)
            if ocr_row_is_sensitive(text) and not exempt:
                continue
            text = text[:500]
            if boxes and not exempt:
                rect = _rect(bounds) if bounds else None
                if rect is None:
                    continue
                if any(rect[0] < box[0] + box[2]
                       and box[0] < rect[0] + rect[2]
                       and rect[1] < box[1] + box[3]
                       and box[1] < rect[1] + rect[3]
                       for box in boxes):
                    continue
            out.append(text)
            if len(out) >= 50:
                break
        return out

    def _prepare_vision_frame(self, expect: Expectation,
                              frame: FrameCapture, region: tuple,
                              ocr_rows, *, ocr_ok: bool = True):
        """(vision|None, withheld, neighbours_masked).

        Neighbour-field privacy, fail-closed.  The raw crop
        reaches a vision model only when the caller took
        responsibility for its neighbours (explicit
        sensitive_bounds already redacted, or neighbours_safe
        declared) -- and even then OCR-detected secret rows
        are blacked first.  Otherwise neighbours are masked
        around the target clear zone; with no clear zone, an
        unlocatable secret row, or a masking failure, vision
        is withheld and local OCR alone may judge.
        """
        region = _rect(region)
        boxes, band, unlocatable = _sensitive_ocr_regions(
            ocr_rows, target_label=expect.label,
            crop_w=region[2] if region else 0,
            crop_h=region[3] if region else 0)
        if region is None:
            return None, True, False
        if is_sensitive_label(expect.label) and \
                not expect.sensitive_bounds:
            # Secret-bearing control with no redacted bounds:
            # local OCR may judge, the crop never leaves.
            return None, True, False
        if expect.sensitive_bounds or expect.neighbours_safe is True:
            if unlocatable:
                return None, True, False
            if ocr_ok is not True:
                # OCR failure means secret rows were not
                # detected, so "no boxes" proves nothing:
                # mask neighbours or withhold the raw crop.
                if mask_neighbour_regions(
                        frame.path, region,
                        expect.target_bounds, boxes, band):
                    return self._vision, False, True
                return None, True, False
            if (boxes or band) and not black_out_boxes(
                    frame.path, region, boxes, band,
                    expect.target_bounds):
                return None, True, False
            return self._vision, False, bool(boxes or band)
        if unlocatable:
            return None, True, False
        if not mask_neighbour_regions(
                frame.path, region, expect.target_bounds, boxes,
                band):
            return None, True, False
        return self._vision, False, True

    def _discard_temp(self, path: str) -> None:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            self.last_cleanup_error = (
                "frame temp cleanup failed: "
                + _exc_note(exc))
            log.warning("%s", self.last_cleanup_error)

    def _grab(self, region: tuple) -> Optional[FrameCapture]:
        started = self._clock()
        self.last_capture_error = ""
        try:
            raw = self._capture(region)
        except Exception as exc:
            if getattr(exc, "cancelled", False) is True:
                raise
            self.last_capture_error = _exc_note(exc)
            log.warning("vision capture failed: %s",
                        self.last_capture_error)
            return None
        finally:
            self.stats["capture_ms"] += \
                (self._clock() - started) * 1000
            self.stats["captures"] += 1
        if raw is None:
            return None
        region = _rect(region)
        if region is None:
            self.last_capture_error = "capture region invalid"
            return None
        if isinstance(raw, FrameCapture):
            # Copy even a FrameCapture: redaction/masking
            # mutate the frame in place and must never alter
            # or delete a caller-owned file.  A supplied
            # digest/dimensions are claims, not proof.
            import shutil
            import tempfile
            if not raw.path:
                raw.cleanup()
                self.last_capture_error = (
                    "capture returned no frame path")
                return None
            if raw.region and _rect(raw.region) != region:
                # A frame declaring a different region than
                # requested is a stale/wrong-monitor capture
                # (e.g. origin shifted across a negative-
                # coordinate monitor): judging it would
                # verify pixels the click will not land on.
                # Refuse and let the caller re-observe.
                raw.cleanup()
                self.last_capture_error = (
                    "capture frame region does not match "
                    "requested region (stale frame)")
                return None
            try:
                raw_size = os.path.getsize(raw.path) \
                    if isinstance(raw.path, str) else -1
            except OSError:
                raw_size = -1
            if raw_size < 0 or raw_size > 20000000:
                raw.cleanup()
                self.last_capture_error = (
                    "capture frame oversized or malformed")
                return None
            fd, path = tempfile.mkstemp(
                prefix="jarvis-vision-", suffix=".png")
            os.close(fd)
            try:
                shutil.copyfile(raw.path, path)
            except OSError as exc:
                self.last_capture_error = (
                    "frame copy failed: " + _exc_note(exc))
                self._discard_temp(path)
                return None
            finally:
                # Ownership transferred with _owned: the
                # original crop must not outlive its copy
                # (it leaked on every vision consult).
                # A caller-owned frame (not _owned) is
                # untouched, per cleanup()'s own guard.
                raw.cleanup()
            # A supplied blank claim is not proof either:
            # assess the actual pixels in _consult.
            frame = FrameCapture(
                path=path, region=raw.region or region,
                blank=None, _owned=True)
        elif isinstance(raw, (bytes, bytearray)):
            if len(raw) > 20000000:
                self.last_capture_error = "capture frame oversized"
                return None
            import tempfile
            fd, path = tempfile.mkstemp(
                prefix="jarvis-vision-", suffix=".png")
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(bytes(raw))
            except OSError as exc:
                self.last_capture_error = (
                    "frame write failed: " + _exc_note(exc))
                self._discard_temp(path)
                return None
            frame = FrameCapture(path=path, region=region,
                                 digest=frame_digest(bytes(raw)),
                                 _owned=True)
        else:
            # A caller-supplied path is the caller's file: copy
            # it to an owned temp so redaction/cleanup can never
            # delete or mutate the caller's frame.
            import shutil
            import tempfile
            try:
                raw_size = os.path.getsize(raw) \
                    if isinstance(raw, (str, os.PathLike)) else -1
            except OSError:
                raw_size = -1
            if raw_size < 0 or raw_size > 20000000:
                self.last_capture_error = (
                    "capture frame oversized or malformed")
                return None
            fd, path = tempfile.mkstemp(
                prefix="jarvis-vision-", suffix=".png")
            os.close(fd)
            try:
                shutil.copyfile(str(raw), path)
            except OSError as exc:
                self.last_capture_error = (
                    "frame copy failed: " + _exc_note(exc))
                self._discard_temp(path)
                return None
            frame = FrameCapture(path=path, region=region,
                                 _owned=True)
        if frame.path:
            try:
                if os.path.getsize(frame.path) > 20000000:
                    raise OSError("frame oversized")
                digest = hashlib.sha256()
                with open(frame.path, "rb") as fh:
                    for chunk in iter(
                            lambda: fh.read(1048576), b""):
                        digest.update(chunk)
                frame.digest = digest.hexdigest()
            except OSError as exc:
                self.last_capture_error = (
                    "frame read failed: " + _exc_note(exc))
                frame.cleanup()
                return None
            # Actual pixels, not declared dimensions, decide
            # whether this is really the requested crop.
            try:
                from PIL import Image
            except ImportError as exc:
                # No PIL: dimensions unknown, oversize check
                # cannot run; name it (blank/redaction paths
                # also degrade honestly without PIL).
                self.last_capture_error = (
                    "frame dimensions unknown (PIL missing): "
                    + _exc_note(exc))
            else:
                try:
                    with Image.open(frame.path) as img:
                        frame.width, frame.height = img.size
                except Exception as exc:
                    # Corrupt/unreadable image: dimensions
                    # unknown must not skip the oversize/
                    # full-desktop check into vision.
                    self.last_capture_error = (
                        "frame image unreadable: "
                        + _exc_note(exc))
                    frame.cleanup()
                    return None
        # A capture that ignored the requested region and returned
        # something far larger is treated as untrusted: it may
        # contain unrelated windows.  (Injected fakes that return
        # synthetic frames declare their region honestly.)
        if frame.width and frame.height:
            if frame.width > region[2] * 2 + 64 or \
                    frame.height > region[3] * 2 + 64:
                frame.cleanup()
                return None
        return frame

    def _run_ocr(self, frame: FrameCapture,
                 region: tuple):
        """([(text, bounds|None)], calls, ok).  Bounds are crop
        coords when the OCR provider supplies them; a secret
        row without bounds is unlocatable and withholds vision
        rather than being dropped silently."""
        if self._ocr is None:
            self.last_ocr_error = "no OCR provider attached"
            return [], 0, False
        started = self._clock()
        try:
            raw_rows = self._ocr(frame.path, region)
            if raw_rows is None:
                raw_rows = []
            self.last_ocr_error = ""
        except Exception as exc:
            if getattr(exc, "cancelled", False) is True:
                raise
            self.last_ocr_error = _exc_note(exc)
            log.warning("vision OCR failed: %s",
                        self.last_ocr_error)
            return [], 1, False
        finally:
            self.stats["ocr_ms"] += (self._clock() - started) * 1000
            self.stats["ocr_calls"] += 1
        if not isinstance(raw_rows, (list, tuple)):
            self.last_ocr_error = "OCR rows malformed"
            return [], 1, False
        rows = []
        malformed = False
        self._ocr_truncated = len(raw_rows) > 1000
        if self._ocr_truncated:
            # A secret row past the cap would go unmasked:
            # rows are capped (pinned shape) but the privacy
            # path must treat detection as incomplete.
            self.last_ocr_error = "OCR rows truncated at 1000"
        for row in raw_rows[:1000]:
            text, bounds = "", None
            if isinstance(row, (list, tuple)) and row:
                if not isinstance(row[0], str):
                    malformed = True
                    continue
                text = row[0]
                if len(row) > 1:
                    bounds = row[1]
                if len(row) > 2 and not _ocr_confidence_ok(
                        row[2]):
                    malformed = True
                    continue
                if len(row) > 3:
                    malformed = True
                    continue
            elif isinstance(row, dict):
                raw_text = row.get("text") or row.get("label")
                if not isinstance(raw_text, str):
                    malformed = True
                    continue
                # Explicit failure / low or corrupt confidence
                # beside a row: that row is not evidence.
                if row.get("error") not in (None, "") \
                        or ("confidence" in row
                            and not _ocr_confidence_ok(
                                row.get("confidence"))) \
                        or str(row.get("status", "")).strip(
                        ).lower() in (
                            "failed", "error", "unknown",
                            "partial", "truncated", "pending",
                            "incomplete"):
                    malformed = True
                    continue
                text = raw_text
                bounds = row.get("bounds") or row.get("bbox")
            else:
                malformed = True
                continue
            if bounds is not None and _rect(bounds) is None:
                # Keep the row with unlocatable bounds: a
                # sensitive row must withhold, not vanish.
                bounds = None
            if text.strip():
                rows.append((text[:5000], bounds))
        if malformed:
            if not self.last_ocr_error:
                self.last_ocr_error = "OCR rows malformed"
            return rows, 1, False
        return rows, 1, True

    def _judge_ocr(self, expect: Expectation, phase: str,
                   texts: List[str],
                   reasons: List[Reason]) -> Optional[Decision]:
        """OCR-only verdict when it is decisive; None = inconclusive.
        OCR can prove a modal/kind conflict or confirm an exact
        label+kind; absence of text proves nothing (dark themes,
        small fonts), so absence never refuses by itself here."""
        if not isinstance(texts, (list, tuple)) or not texts:
            return None
        texts = [t[:1000] for t in texts[:1000]
                 if isinstance(t, str)]
        if not texts:
            return None
        joined = " \n ".join(texts)
        norm_joined = " ".join(
            _fold_confusables(w) for w in _words(joined))
        modal = any(
            f" {phrase} " in f" {norm_joined} "
            for phrase in _MODAL_WORDS)
        want_label = " ".join(_words(expect.label))
        want_kind = _norm(expect.kind)
        if phase == "after":
            def _after_row(text):
                if _label_relation(expect.label, text):
                    return True
                # "<label> action completed" is an end-state
                # report naming the target, not a longer
                # different title.
                words = _words(text)
                want = _words(expect.label)
                rest = words[len(want):]
                if any(w in rest for w in (
                        "failed", "failure",
                        "error", "cancelled", "canceled")):
                    return False
                # "not blank" affirms visibility; only a
                # negation of a positive state word ("not
                # visible/open/completed") is a failure.
                if any(rest[i] in ("not", "never") and
                       i + 1 < len(rest) and rest[i + 1] in (
                           "visible", "open", "opened",
                           "completed", "complete", "done",
                           "succeeded", "successful",
                           "finished")
                       for i in range(len(rest))):
                    return False
                return bool(want) and words[:len(want)] == want \
                    and any(w in rest for w in (
                        "completed", "complete", "done",
                        "succeeded", "successful", "finished",
                        "visible", "open", "opened"))
            label_rows = [t for t in texts
                          if want_label and _after_row(t)]
        else:
            # Before acting, a longer row is a different
            # item until vision proves otherwise ("Love"
            # vs a longer title); exact / separated-credit
            # rows only.
            label_rows = [t for t in texts
                          if want_label and _label_relation(
                              expect.label, t)]
        # Kind must come from the target's own row, not a
        # neighbouring playlist/episode label elsewhere.
        seen_kind = kind_of(" \n ".join(label_rows)) \
            if label_rows else ""
        label_seen = bool(label_rows)
        if phase == "before" and modal and \
                expect.action not in ("dismiss",):
            # A promo/modal in the crop: only decisive when the
            # target label is not also plainly visible beside it.
            if not label_seen:
                return Decision(
                    "replan",
                    "OCR sees a modal/promo in the target crop "
                    "and not the target; dismiss/re-observe first",
                    evidence=self._evidence(expect, "ocr modal"),
                    modal_present=True)
            return None
        if want_kind and seen_kind and seen_kind != want_kind \
                and seen_kind in _MEDIA_KINDS \
                and want_kind in _MEDIA_KINDS and label_seen:
            return Decision(
                "refuse",
                f"OCR reads the visible item as {seen_kind}, "
                f"expected {want_kind}",
                evidence=self._evidence(expect, "ocr kind"),
                observed_kind=seen_kind, modal_present=modal)
        if len(label_rows) > 1:
            # Duplicate exact rows: identity/location ambiguous.
            return None
        if label_seen and (not want_kind or seen_kind == want_kind
                           or not seen_kind):
            if phase == "after" and expect.after:
                # A state/completion word from the expected
                # end state must actually be visible: the
                # target noun alone ("Payment" for "payment
                # completed") is not after-proof.
                _state_vocab = {
                    "completed", "complete", "done",
                    "succeeded", "successful", "success",
                    "finished", "visible", "open", "opened",
                    "playing", "paused", "dismissed", "gone",
                    "closed", "placed", "sent", "saved",
                    "verified", "confirmed", "advancing",
                    "started", "loaded", "ready"}
                state_words = [w for w in _words(expect.after)
                               if w in _state_vocab]
                joined_words = set(norm_joined.split())
                if state_words and not any(
                        w in joined_words for w in state_words):
                    return None
            return Decision(
                "proceed",
                "OCR confirms the target label"
                + (f" as {seen_kind}" if seen_kind else "")
                + " in the target crop",
                evidence=self._evidence(expect, "ocr confirm"),
                observed_label=label_rows[0][:500],
                observed_kind=seen_kind or want_kind,
                # Dismissing the modal is the action: its
                # presence is the target, not a blocker.
                modal_present=modal
                and expect.action != "dismiss")
        return None

    def _run_vision(self, expect: Expectation, phase: str,
                    frame: FrameCapture, region: tuple,
                    ocr_texts: List[str],
                    reasons: List[Reason]) -> Decision:
        prompt = self._prompt(expect, phase, ocr_texts, reasons)
        self._budget_used = self._budget_used + 1
        with self._lock:
            self.stats["vision_calls"] += 1
        started = self._clock()
        try:
            raw = self._call_vision(prompt, frame.path)
        except Exception as exc:
            return Decision(
                "refuse",
                "vision model unavailable (" +
                type(exc).__name__ + ") and structure is "
                "ambiguous; refusing a blind consequential action",
                evidence=self._evidence(expect, "vision error"),
                vision_calls=1, cacheable=False)
        finally:
            self.stats["vision_ms"] += \
                (self._clock() - started) * 1000
        verdict = parse_vision_verdict(raw)
        if not verdict:
            return Decision(
                "refuse",
                "vision model returned no usable verdict and "
                "structure is ambiguous; refusing a blind "
                "consequential action",
                evidence=self._evidence(expect, "vision unusable"),
                vision_calls=1, cacheable=False)
        match = verdict.get("match")
        def _verdict_bool(value):
            return value is True
        modal = _verdict_bool(verdict.get("modal_present"))
        occluded = _verdict_bool(verdict.get("occluded"))
        # Missing modal/occluded is unknown, never known-
        # absent: the prompt asks for both, so a verdict
        # omitting them cannot authorise a proceed.
        corrupt_flags = any(
            key not in verdict
            or not isinstance(verdict.get(key), bool)
            for key in ("modal_present", "occluded"))
        from friday.human.perception import redacted_cap
        raw_label = verdict.get("observed_label")
        observed_label = redacted_cap(
            raw_label if isinstance(raw_label, str) else "",
            200)
        observed_kind = _norm(verdict.get("observed_kind")) or \
            kind_of(observed_label)
        if observed_kind not in (
                "track", "episode", "playlist", "album",
                "video", "ad", "artist", "button", "dialog",
                "other", ""):
            observed_kind = "other"
        raw_confidence = verdict.get("confidence")
        if isinstance(raw_confidence, bool) \
                or not isinstance(raw_confidence, (int, float)) \
                or not (0 <= raw_confidence <= 100):
            confidence = 0.0
        else:
            confidence = float(raw_confidence)
        if not math.isfinite(confidence) \
                or confidence < 0 or confidence > 100:
            confidence = 0.0
        elif confidence > 1.0:
            confidence /= 100.0
        raw_note = verdict.get("note")
        note = redacted_cap(
            raw_note if isinstance(raw_note, str) else "",
            200)
        base = dict(vision_calls=1, modal_present=modal,
                    occluded=occluded,
                    observed_label=observed_label,
                    observed_kind=observed_kind)
        if modal and phase == "before" and \
                expect.action not in ("dismiss",):
            return Decision(
                "replan",
                "vision sees a modal/promo covering or beside "
                "the target; dismiss/re-observe before acting"
                + (f" ({note})" if note else ""),
                evidence=self._evidence(expect, "vision modal"),
                **base)
        if occluded:
            return Decision(
                "replan",
                "vision sees the target occluded by another "
                "window; bring the target window forward and "
                "re-observe",
                evidence=self._evidence(expect, "vision occluded"),
                **base)
        want_kind = _norm(expect.kind)
        if want_kind and observed_kind and \
                observed_kind != want_kind and \
                observed_kind in _MEDIA_KINDS and \
                want_kind in _MEDIA_KINDS:
            return Decision(
                "refuse",
                f"vision reads the highlighted/visible item as "
                f"{observed_kind}, expected {want_kind}"
                + (f" ({note})" if note else ""),
                evidence=self._evidence(expect, "vision kind"),
                **base)
        if match is True and confidence >= 0.55 and \
                expect.label and observed_label and \
                not _label_relation(expect.label,
                                    observed_label) and \
                not " ".join(_words(observed_label)).startswith(
                    " ".join(_words(expect.label)) + " "):
            # Observed may add an artist credit after the
            # title ("Title Artist"); a wholly different
            # name still contradicts the match claim.
            return Decision(
                "replan",
                "vision claims a match but names a different "
                f"item ({observed_label!r}); re-observe "
                "instead of trusting the contradiction",
                evidence=self._evidence(
                    expect, "vision identity conflict"),
                **base)
        if corrupt_flags:
            # "true"/1 modal/occluded flags are unknown, never
            # known-absent: re-observe instead of proceeding.
            return Decision(
                "replan",
                "vision verdict flags malformed; re-observe "
                "instead of clicking through uncertainty",
                evidence=self._evidence(
                    expect, "vision malformed flags"),
                **base)
        if match is True and confidence >= 0.55 and (
                (phase == "before" and expect.label
                 and not observed_label)
                or (want_kind and not observed_kind)):
            # A match claim naming no item (or no kind for a
            # media target) is fabricated evidence: identity
            # and kind are exactly what pixels must prove.
            return Decision(
                "replan",
                "vision claims a match without naming the "
                "observed item/kind; re-observe instead of "
                "trusting the claim",
                evidence=self._evidence(
                    expect, "vision identity missing"),
                **base)
        if match is True and confidence >= 0.55:
            proceed_base = dict(base)
            if expect.action == "dismiss":
                # The modal is the dismissal target.
                proceed_base["modal_present"] = False
            return Decision(
                "proceed",
                "vision confirms the target in the crop"
                + (f" ({note})" if note else ""),
                evidence=self._evidence(expect, "vision confirm"),
                **proceed_base)
        if match is False:
            return Decision(
                "refuse",
                "vision does not see the expected target "
                "highlighted/visible in the crop"
                + (f" ({note})" if note else ""),
                evidence=self._evidence(expect, "vision mismatch"),
                **base)
        return Decision(
            "replan",
            "vision verdict is uncertain "
            f"(confidence {confidence:.2f}); re-observe instead "
            "of clicking through uncertainty",
            evidence=self._evidence(expect, "vision uncertain"),
            **base)

    def _call_vision(self, prompt: str, path: str):
        """Vision call bounded by vision_timeout_s.  The provider
        runs on a daemon thread; on timeout the action refuses
        instead of stalling the task (the orphan call's result is
        discarded, its budget slot stays spent)."""
        try:
            timeout = float(self.vision_timeout_s or 0)
        except (TypeError, ValueError, OverflowError) as exc:
            log.debug("vision timeout invalid: %s",
                      _exc_note(exc))
            timeout = 0.0
        import math
        if not math.isfinite(timeout) or timeout <= 0:
            timeout = 12.0  # never silently unbounded
        timeout = min(timeout, 120.0)
        slots = getattr(self, "_vision_slots", None)
        if slots is None:
            slots = self._vision_slots = \
                threading.BoundedSemaphore(4)
        # Queueing for a slot counts against the same budget:
        # a caller never waits longer than its vision timeout,
        # and refusal is unknown/refuse upstream, never a
        # blind proceed.
        deadline = time.monotonic() + timeout
        if not slots.acquire(timeout=timeout):
            raise TimeoutError(
                "vision concurrency budget exhausted; too many "
                "vision calls still running, refusing instead "
                "of piling up provider threads")
        orphans = getattr(self, "_vision_orphans", None)
        if orphans is None:
            orphans = self._vision_orphans = []
        box: Dict[str, Any] = {}

        def run() -> None:
            try:
                box["raw"] = self._vision(prompt, path)
            except Exception as exc:  # re-raised on caller
                box["exc"] = exc
            finally:
                # Released by the worker, not the caller: a
                # timed-out orphan keeps its slot until the
                # provider actually returns.
                slots.release()

        worker = threading.Thread(
            target=run, name="jarvis-vision-call", daemon=True)
        try:
            worker.start()
        except BaseException:
            slots.release()
            raise
        worker.join(max(0.0, deadline - time.monotonic()))
        if worker.is_alive():
            with self._lock:
                orphans[:] = [t for t in orphans if t.is_alive()]
                orphans.append(worker)
                if not hasattr(self, "_orphan_frame_paths"):
                    self._orphan_frame_paths = set()
                self._orphan_frame_paths.add(path)
            # Keep the frame file alive until the orphan is done
            # reading it; a watcher deletes it afterwards.
            def _watch(w=worker, fp=path):
                w.join()
                self._orphan_frame_paths.discard(fp)
                self._discard_temp(fp)
            threading.Thread(target=_watch, daemon=True,
                             name="jarvis-vision-frame-watch").start()
            raise TimeoutError(
                f"vision model exceeded {timeout:.1f}s budget")
        if "exc" in box:
            raise box["exc"]
        return box.get("raw")

    def _prompt(self, expect: Expectation, phase: str,
                ocr_texts: List[str], reasons: List[Reason]) -> str:
        from friday.human.perception import redacted_cap
        hint_rows = [redacted_cap(t, 500)
                     for t in ocr_texts[:50]
                     if isinstance(t, str)] \
            if isinstance(ocr_texts, (list, tuple)) else []
        ocr_hint = redacted_cap(" | ".join(hint_rows), 600)
        target = redacted_cap(expect.label, 500) \
            if isinstance(expect.label, str) \
            and expect.label else "(the intended control)"
        kind = redacted_cap(expect.kind, 64) \
            if isinstance(expect.kind, str) and expect.kind \
            else "the intended kind"
        after = redacted_cap(expect.after, 500) \
            if isinstance(expect.after, str) else ""
        question = (
            "Is the highlighted/selected item (or, if none is "
            "highlighted, the clearly visible target control) "
            f"exactly \"{target}\" of kind \"{kind}\"?"
            if phase == "before" else
            f"Does this crop show the completed end state: "
            f"{after or target} (kind \"{kind}\")?")
        return (
            "You are verifying one cropped region of a single "
            "application window before/after a consequential "
            "action. Answer ONLY with JSON, no prose:\n"
            "{\"match\": true|false, \"observed_label\": \"...\", "
            "\"observed_kind\": \"track|episode|playlist|album|"
            "video|ad|artist|button|dialog|other\", "
            "\"modal_present\": true|false, \"occluded\": "
            "true|false, \"confidence\": 0.0-1.0, "
            "\"note\": \"short\"}\n"
            f"Action: {redacted_cap(str(expect.action), 64)} "
            f"({phase}). {question}\n"
            "Rules: match=true only if the identity AND kind are "
            "exactly as asked; a same-title episode/playlist/"
            "cover/ad is match=false. modal_present=true if a "
            "promo/dialog/upsell covers or interrupts the target. "
            "occluded=true if another window covers the target. "
            "Surroundings may be pixelated/blacked for privacy: "
            "judge the legible target and coarse shapes only, "
            "never guess pixelated text. "
            "If you cannot tell, match=false with low confidence.\n"
            f"Why structure was ambiguous: "
            f"{redacted_cap('; '.join(str(r) for r in reasons), 300)}\n"
            f"OCR text in crop (may be wrong): {ocr_hint}")

    # -- bookkeeping ----------------------------------------------------
    def _cache_key(self, expect: Expectation, phase: str,
                   frame: FrameCapture, reasons=()) -> str:
        # Privacy-relevant shape is part of the key: a verdict
        # reached with declared-safe neighbours must not be
        # replayed for a different clear zone / declaration.
        raw = "|".join((phase, expect.action, _norm(expect.label),
                        _norm(expect.kind), _norm(expect.after),
                        frame.digest,
                        repr(_rect(expect.window_rect)),
                        repr(_rect(expect.target_bounds)),
                        repr(tuple(
                            _rect(b) for b in
                            expect.sensitive_bounds[:64])
                            if isinstance(
                                expect.sensitive_bounds,
                                (list, tuple)) else ()),
                        repr(expect.neighbours_safe is True),
                        repr(expect.needs_highlight is True),
                        repr(expect.consequential is not False),
                        repr(_rect(frame.region)),
                        repr(getattr(
                            expect, "local_only", False) is True),
                        repr(getattr(
                            expect, "label_truncated",
                            False) is True),
                        repr(getattr(
                            expect, "after_proof", False) is True),
                        repr(tuple(
                            (getattr(r, "code", r), str(r))
                            for r in reasons))))
        return hashlib.sha256(raw.encode()).hexdigest()

    def _store_cache(self, key: str, decision: Decision) -> None:
        if not key or self._cache_size <= 0 \
                or decision.cacheable is not True:
            return
        with self._lock:
            self._cache[key] = Decision(**{**decision.__dict__})
            if key in self._cache_order:
                self._cache_order.remove(key)
            self._cache_order.append(key)
            while len(self._cache_order) > self._cache_size:
                old = self._cache_order.pop(0)
                self._cache.pop(old, None)

    def _evidence(self, expect: Expectation, how: str) -> str:
        from friday.human.perception import redacted_cap
        # Redact the label with a window past its cap first:
        # truncating first slices a straddling secret into a
        # leaking prefix the redactor no longer recognises.
        raw_label = expect.label \
            if isinstance(expect.label, str) else ""
        # Fast path: a short ordinary label with no secret
        # label/shape/long token needs no redactor pass
        # (the structured fast path is latency-budgeted);
        # anything else gets redact-before-truncate.
        if len(raw_label) <= 200 and not re.search(
                r"password|passwd|secret|token|credential|"
                r"bearer|api[-_ ]?key|otp|passcode|"
                r"(?:sk|pk|ghp|github_pat|xox[baprs])[-_]|"
                r"[A-Za-z0-9_\-+/=]{24,}",
                raw_label, re.IGNORECASE):
            label = raw_label
        else:
            label = redacted_cap(raw_label, 200)
        return redacted_cap(
            f"vision-loop[{str(how)[:64]}] "
            f"action={str(expect.action)[:64]} "
            f"label={label!r} "
            f"kind={str(expect.kind)[:64] or '-'}", 1000)

    def _finish(self, decision: Decision,
                started: float) -> Decision:
        # Re-normalise: callers mutate verdict/flags after
        # construction (verify_after, blank_unknown, ...).
        decision.__post_init__()
        try:
            elapsed = (float(self._clock())
                       - float(started)) * 1000
        except Exception:
            elapsed = 0.0
        if not math.isfinite(elapsed) or elapsed < 0:
            elapsed = 0.0
        decision.latency_ms = min(elapsed, 3600000.0)
        with self._lock:
            current = self.stats.get("latency_ms", 0.0)
            self.stats["latency_ms"] = (
                float(current) if isinstance(
                    current, (int, float))
                and not isinstance(current, bool)
                and abs(current) <= 10 ** 15 else 0.0) \
                + decision.latency_ms
            def _bump(key):
                value = self.stats.get(key, 0)
                self.stats[key] = (value + 1
                                   if type(value) is int
                                   and 0 <= value <= 10 ** 9
                                   else 1)
            if decision.withheld is True or \
                    decision.vision_withheld_privacy is True:
                decision.withheld = True
                decision.vision_withheld_privacy = True
                _bump("withheld")
            if decision.blank is True:
                _bump("blank")
        self.last_decision = decision
        return decision

    def evidence_suffix(self, before: Dict[str, Any]) -> str:
        """Counters for one command, for its evidence string:
        captures/ocr/vision/latency/privacy-withhold must be
        visible in the answer, not only in internal state, so
        an independent observer can verify JARVIS saw."""
        d = self.stats_delta(before, self.stats)
        return (
            "vision-counters[captures={captures} "
            "ocr_calls={ocr_calls} vision_calls={vision_calls} "
            "cache_hits={cache_hits} withheld={withheld} "
            "blank={blank} latency_ms={latency_ms}]"
            .format(**d))
