"""General modal/dialog recovery: classify, choose a safe action
from goal context, or hand to the human lane.

A modal dialog is not app-specific trivia.  Editors, browsers,
media apps and installers all interrupt work with the same
families: a file that is gone, unsaved changes, an update prompt,
a permission ask, a plain error, a sign-in wall, and the
consequential ones (payment, delete, security) that must never be
answered blind.  This module is the pure classifier: title/body/
buttons in (from UIA or OCR), a decision out.  The surface layer
executes a safe decision and verifies the dialog is actually
gone; anything consequential, security-related or ambiguous is
``human`` -- approval/human lane, never a blind OK.

Decision rules, in order (first match wins, safest first):
1. Hard payment (confirm/checkout/billing/card) / destructive /
   security-install wording -> human, never clicked at all.
2. Sign-in / password / OTP -> human when the goal involves an
   account, else a plain Cancel/Close dismiss if offered.
3. Save-changes -> Save only when the goal says save, Don't Save
   only when the goal explicitly says discard, Cancel to step
   back, otherwise human.
4. Missing file -> OK/Close, or No/Don't-create for the
   "create a new file?" shape (never Yes/Create).
5. Permission (camera/mic/location/notifications/access) ->
   human; Allow is never chosen automatically, and Deny is only
   recorded as the safe dismiss for the approval UI.
6. Promo / upsell / subscription offer -> its Dismiss / No
   thanks / Not now / Maybe later / Close / X button, however
   the app labels it (visible text or an internal id such as
   ``tertiaryCtaDismiss``); the purchase CTA (``primaryCta``,
   Get Premium, Upgrade, Subscribe, Start trial, ...) is never
   chosen.  A promo with no safe dismiss is human-lane.
7. Update available -> Later/Skip/Not now/Close; never
   Update/Install/Restart unless the goal asked to update.
8. Plain error -> OK/Close; Retry only when context allows it.
9. Anything else with Yes/No or unknown buttons -> human.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

DIALOG_KINDS = (
    "missing_file", "save_changes", "update_available",
    "permission", "error", "login_signin", "promo_upsell",
    "payment_destructive", "confirmation", "unknown",
    "cookie_consent", "autosave_recovery",
)

_MISSING_PHRASES = (
    "cannot find", "could not find", "can't find", "can not find",
    "couldn't find", "cannot locate", "could not locate",
    "unable to find", "unable to open", "no such file",
    "file is missing", "is missing or has been",
    "does not exist", "doesn't exist", "no longer exists",
    "file not found", "cannot open", "could not open",
    "no longer available", "has been moved or deleted",
    "has been moved, renamed", "moved, renamed, or deleted",
    "has been deleted or moved", "check the spelling",
    "verify that the file exists",
    "path does not exist", "folder does not exist",
)
# Container/accessibility names that carry no dialog meaning.
# A modal hosted in a generic container reports titles like
# these; classifying on them (or reporting them as the dialog
# body) hides the real text underneath.
GENERIC_DIALOG_LABELS = frozenset({
    "pop-up", "popup", "pop up", "dialog", "modal",
    "text editor", "message", "message box", "alert",
    "content dialog", "window", "pane", "group",
})
_CREATE_PHRASES = (
    "create a new file", "create the file", "create it",
    "create a new one", "create it now", "create a new",
    "create new file", "create this file",
    "would you like to create", "do you want to create",
    "want to create", "like to create",
)
_SAVE_PHRASES = (
    "do you want to save", "save changes", "save your changes",
    "unsaved changes", "changes will be lost",
    "save before closing", "save before quitting",
)
_UPDATE_PHRASES = (
    "update available", "a new version", "new version is",
    "update is available", "software update", "restart to update",
    "update now", "upgrade available", "a newer version",
)
_PERMISSION_PHRASES = (
    "allow access", "permission", "would like to access",
    "wants to access", "use your camera", "use your microphone",
    "access your location", "send you notifications",
    "access your files", "access your photos",
    "access your contacts", "record audio", "take pictures",
)
_LOGIN_PHRASES = (
    "sign in", "log in", "login", "password", "one-time code",
    "verification code", "otp", "session expired",
    "session has expired", "enter your credentials",
    "two-factor", "two factor", "authenticate",
)
_PAYMENT_PHRASES = (
    "pay ", "payment", "purchase", "checkout", "buy now",
    "confirm order", "place order", "subscribe", "transfer",
    "send money", "billing", "credit card", "debit card",
)
# A real payment step (money is about to move): never answered
# blind, not even with its Cancel.  Distinct from a promo /
# upsell offer, which merely advertises a paid tier and is
# safely dismissed -- conflating the two left a Premium upsell
# modal blocking the task behind it (PC smoke T02).
_HARD_PAYMENT_PHRASES = (
    "confirm payment", "payment to continue",
    "complete your payment", "complete payment",
    "payment method", "payment details", "billing",
    "credit card", "debit card", "card number", "checkout",
    "confirm order", "place order", "place your order",
    "send money", "transfer money", "pay now", "pay with",
    "amount due", "total due", "charge your card",
    "charge the card", "charge card", "charge your account",
    "amount to charge",
)
# Promo / upsell / subscription-offer wording.  Any of these in
# the body, or a purchase CTA among the buttons, makes the
# dialog an advertisement to dismiss rather than a decision.
_PROMO_PHRASES = (
    "premium", "upgrade to", "upgrade now", "go premium",
    "get premium", "try premium", "subscription", "subscribe",
    "ad-free", "ad free", "limited time", "limited-time",
    "special offer", "exclusive offer", "offer ends",
    "last chance", "months free", "month free", "free trial",
    "start your trial", "trial ends", "% off", "percent off",
    "discount", "in-app message", "in app message",
    "welcome back offer", "redeemable", "plan for",
    "join now", "claim your", "don't miss out",
    "do not miss out", "unlock unlimited", "go ad",
    "plus plan", "pro plan", "paid plan", "upgrade your",
)
_DESTRUCTIVE_PHRASES = (
    "delete", "erase", "format", "permanently remove",
    "remove permanently", "wipe", "factory reset",
    "uninstall", "discard all", "overwrite",
)
_SECURITY_PHRASES = (
    "run anyway", "install anyway", "disable security",
    "turn off protection", "allow this app to make changes",
    "administrator permission", "elevated", "unknown publisher",
    "windows protected your pc", "smartScreen".lower(),
    "grant access", "give access to your account",
)
_ERROR_PHRASES = (
    "error", "failed", "failure", "something went wrong",
    "unexpected", "could not complete", "unable to",
    "not responding", "crashed", "problem occurred",
)
_SAFE_DISMISS = ("ok", "okay", "close", "dismiss", "got it",
                 "cancel")
_LATER_BUTTONS = ("remind me later", "later", "skip",
                  "not now", "no thanks", "dismiss", "close",
                  "cancel")


# Cyrillic/Greek lookalikes rendering as Latin: a homoglyph
# "B\u0443y" is a purchase CTA and "Cl\u043ese" a dismiss to
# a human eye; classification folds them, identity counts in
# classify_dialog then see homoglyph duplicates as duplicates.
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


def _fold_text(text: str) -> str:
    import unicodedata
    cleaned = "".join(
        c for c in unicodedata.normalize("NFKC", text)
        if unicodedata.category(c) != "Cf")
    return cleaned.translate(_CONFUSABLES)


def button_words(name) -> List[str]:
    """Words of a button label or internal accessibility id.

    Apps label modal buttons with visible text ("No thanks",
    "DISMISS") or with internal ids (``tertiaryCtaDismiss``,
    ``primaryCta``, ``btn_close_icon``); both must read as the
    same words or the safe button is invisible to the
    classifier while the purchase CTA sits next to it."""
    if not isinstance(name, str) or len(name) > 500:
        return []  # overlong label: consequential tail may
        # hide past the cap; never read the prefix as clean
    text = _fold_text(name.strip()).replace("&", " ")
    text = re.sub(r"[\u2715\u2716\u00d7\u2573]", " x ", text)
    # Accelerator hints are not identity, but a parenthetical
    # qualifier is: "Close (delete account)" is not Close.
    # Strip only shortcut-shaped parentheticals.
    text = re.sub(
        r"\s*\((?:[A-Za-z0-9]|F\d{1,2}|Esc|Escape|Enter|"
        r"Ctrl\+[^)]{1,12}|Alt\+[^)]{1,12})\)\s*$",
        "", text, flags=re.IGNORECASE)
    # camelCase / PascalCase boundaries, incl. acronym runs
    # ("CTAButton" -> "CTA Button", "tertiaryCtaDismiss" ->
    # "tertiary Cta Dismiss").
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    return [w for w in re.split(r"[^A-Za-z0-9'₹$€£]+",
                                text.lower()) if w]


def norm_button(name) -> str:
    return " ".join(button_words(name))


# Words that make a button a purchase / upsell CTA.  Such a
# button is never the safe answer to any dialog.
_PURCHASE_WORDS = frozenset({
    "pay", "buy", "purchase", "checkout", "subscribe",
    "upgrade", "premium", "trial", "redeem", "claim",
    "join", "order",
})
# Dismissal wordings, most explicit first.  A button qualifies
# when its words are exactly one of these, or carry a dismiss /
# close / skip token as a whole word (internal ids such as
# "tertiary cta dismiss", "dismiss button", "close icon").
_DISMISS_PHRASES = (
    "dismiss", "no thanks", "no thank you", "not now",
    "maybe later", "remind me later", "later", "skip",
    "close", "x", "✕", "×", "cancel", "got it", "ok", "okay",
)
_DISMISS_TOKENS = frozenset({"dismiss", "close", "skip"})
# Words that may accompany a dismiss token in an internal id /
# short label without changing what the button does.  Anything
# else ("close account", "dismiss and delete data",
# "close without saving", "skip payment") is a different,
# consequential action wearing a dismiss word.
_DISMISS_FILLER = frozenset({
    "dismiss", "close", "skip", "button", "icon", "cta",
    "tertiary", "secondary", "ad", "ads", "advertisement",
    "this", "now", "for", "thanks", "thank", "you", "please",
    "btn", "x", "popup", "dialog", "banner", "offer",
})


def is_purchase_cta(name) -> bool:
    """A button that starts a purchase / subscription / upsell
    flow: ``primaryCta``, "Get Premium", "GET 2 MONTHS FOR
    ₹69", "Upgrade now", "Start free trial", ...  Never
    clicked by dialog recovery, whatever the dialog is."""
    words = button_words(name)
    if not words:
        return False
    if words[:2] == ["primary", "cta"] or \
            words == ["cta"] or "primarycta" in words:
        return True
    if set(words) & _PURCHASE_WORDS:
        # "Try again" / "order" in a track row is not a CTA;
        # purchase words only count with a CTA shape.  A bare
        # "order" alongside another purchase word still counts.
        if set(words) & _PURCHASE_WORDS == {"order"} and not (
                set(words) & {"place", "confirm", "buy", "pay"}):
            pass
        else:
            return True
    if words[0] in ("get", "try", "start", "go") and any(
            w in words for w in (
                "premium", "plus", "pro", "months", "month",
                "offer", "trial", "free", "unlimited",
                "ad")):
        return True
    # A price in the label is an offer CTA, not a dismiss.
    if any(any(sym in w for sym in "₹$€£") for w in words):
        return True
    return False


def safe_dismiss_button(buttons) -> str:
    """Normalised name of the safest dismissal button among
    ``buttons``, or "".  Purchase CTAs are excluded first, so
    a promo's primary CTA can never be picked by mistake."""
    if not isinstance(buttons, (list, tuple)) \
            or len(buttons) > 128 or any(
                not isinstance(b, str) for b in buttons):
        return ""  # hidden duplicate/consequential button
    btns = [norm_button(b) for b in buttons]
    btns = [b for b in btns if b and not is_purchase_cta(b)]
    # Two controls carrying the same dismiss core under
    # different spellings ("close icon" + "close button",
    # "Dismiss" + "tertiaryCtaDismiss", "OK" + "Okay") are
    # duplicate identity, not one safe button: which one
    # acts is a guess.  Distinct cores (Close + Cancel)
    # keep the priority order below.
    _cores = []
    for btn in btns:
        words = btn.split()
        core = ""
        if btn in _DISMISS_PHRASES:
            core = {"okay": "ok", "no thank you": "no thanks",
                    "remind me later": "later",
                    "maybe later": "later"}.get(btn, btn)
        elif set(words) <= _DISMISS_FILLER and \
                set(words) & _DISMISS_TOKENS:
            core = next(w for w in ("dismiss", "skip", "close")
                        if w in words)
        if core:
            _cores.append(core)
    if len(_cores) != len(set(_cores)):
        return ""
    for phrase in _DISMISS_PHRASES:
        if btns.count(phrase) > 1:
            return ""  # duplicate dismiss buttons are ambiguous
        if phrase in btns:
            return phrase
    # Internal-id shapes: a dismiss/close/skip token anywhere
    # ("tertiary cta dismiss"), explicit dismissals first.
    for token in ("dismiss", "skip", "close"):
        for btn in btns:
            words = btn.split()
            if token in words and \
                    set(words) <= _DISMISS_FILLER:
                if btns.count(btn) > 1:
                    return ""  # duplicate dismiss: ambiguous
                return btn
    return ""


def is_promo_context(body: str, buttons) -> bool:
    """Promo/upsell shape: offer wording in the body or a
    purchase CTA among the buttons."""
    hay = _fold_text(str(body or "")[:20000]).lower()
    if _has(hay, _PROMO_PHRASES):
        return True
    if not isinstance(buttons, (list, tuple)):
        return False
    return any(is_purchase_cta(b) for b in buttons[:128]
               if isinstance(b, str))


@dataclass
class DialogSnapshot:
    title: str = ""
    texts: List[str] = field(default_factory=list)
    buttons: List[str] = field(default_factory=list)
    app: str = ""
    source: str = "uia"          # uia | screenshot_ocr
    rect: tuple = ()
    button_rects: dict = field(default_factory=dict)
    truncated: bool = False

    def __post_init__(self):
        # Dropped/overlong inventory may hide the consequential
        # phrase or button: mark truncated, classifier goes human.
        _truncated = self.truncated is True or (
            self.truncated is not True
            and self.truncated is not False)
        if isinstance(self.title, str) and len(self.title) > 1000:
            _truncated = True
        self.title = self.title[:1000] \
            if isinstance(self.title, str) else ""
        if isinstance(self.texts, (list, tuple)):
            if len(self.texts) > 64 or any(
                    not isinstance(t, str) or len(t) > 2000
                    for t in self.texts):
                _truncated = True
            self.texts = [t[:2000] for t in self.texts[:64]
                          if isinstance(t, str)]
        else:
            if self.texts:
                _truncated = True
            self.texts = []
        if isinstance(self.buttons, (list, tuple)):
            if len(self.buttons) > 128 or any(
                    not isinstance(b, str) or len(b) > 200
                    for b in self.buttons):
                _truncated = True
            self.buttons = [b[:200] for b in self.buttons[:128]
                            if isinstance(b, str)]
        else:
            if self.buttons:
                _truncated = True
            self.buttons = []
        self.truncated = _truncated
        self.app = self.app[:128] \
            if isinstance(self.app, str) else ""
        self.source = self.source[:64] \
            if isinstance(self.source, str) and self.source \
            else "unknown"
        rect = self.rect
        if isinstance(rect, (list, tuple)) and len(rect) == 4 \
                and all(isinstance(v, (int, float))
                        and not isinstance(v, bool)
                        and abs(v) <= 100000
                        and math.isfinite(float(v))
                        for v in rect) \
                and rect[2] > 0 and rect[3] > 0:
            self.rect = tuple(float(v) for v in rect)
        else:
            self.rect = ()
        rects = {}
        if isinstance(self.button_rects, dict):
            if len(self.button_rects) > 128:
                _truncated = True  # dropped rects are unknown
            for key, value in list(self.button_rects.items())[:128]:
                if isinstance(key, str) and len(key) <= 200 \
                        and isinstance(value, (list, tuple)) \
                        and len(value) == 4 \
                        and all(isinstance(v, (int, float))
                                and not isinstance(v, bool)
                                and abs(v) <= 100000
                                and math.isfinite(float(v))
                                for v in value) \
                        and value[2] > 0 and value[3] > 0:
                    if key in rects:
                        _truncated = True
                    rects[key] = tuple(float(v) for v in value)
                else:
                    # Overlong key truncated would collide two
                    # buttons into one rect identity.
                    _truncated = True
        elif self.button_rects:
            _truncated = True
        self.button_rects = rects
        self.truncated = _truncated

    @property
    def body(self) -> str:
        parts = [self.title] + list(self.texts)
        kept = [str(p) for p in parts
                if str(p or "").strip().lower()
                not in GENERIC_DIALOG_LABELS]
        return " ".join(kept).strip()

    def to_dict(self) -> dict:
        from friday.human.perception import redacted_cap
        def _t(v, cap):
            return redacted_cap(v, cap)
        texts = self.texts if isinstance(
            self.texts, (list, tuple)) else []
        buttons = self.buttons if isinstance(
            self.buttons, (list, tuple)) else []
        return {"title": _t(self.title, 1000),
                "texts": [_t(t, 2000) for t in texts[:64]],
                "buttons": [_t(b, 200) for b in buttons[:128]],
                "app": _t(self.app, 128),
                "source": _t(self.source, 64),
                "truncated": self.truncated is not False
                or len(texts) > 64 or len(buttons) > 128}


@dataclass
class DialogDecision:
    kind: str
    action: str            # click | human | ignore
    button: str = ""       # normalised button to click
    reason: str = ""
    missing_path: str = ""
    safe_dismiss: str = ""  # recorded for approval UI on human

    def __post_init__(self):
        self.kind = self.kind[:64] \
            if isinstance(self.kind, str) else "unknown"
        if self.action not in ("click", "human", "ignore"):
            self.action = "human"
        for name, cap in (("button", 200), ("reason", 1000),
                          ("missing_path", 500),
                          ("safe_dismiss", 200)):
            value = getattr(self, name)
            setattr(self, name,
                    value[:cap] if isinstance(value, str) else "")
        if self.action == "click" and not self.button:
            self.action = "human"

    @property
    def is_safe_click(self) -> bool:
        # Re-validated: a mutated decision (action flipped to
        # click, button swapped for a purchase CTA) is not
        # the safe click the classifier chose.
        # A mutated decision may only click a button the
        # classifier itself could choose for that kind: a
        # swapped-in Delete/Yes/Allow/Replace is not safe
        # merely because it is not a purchase CTA.
        _allowed = {
            "missing_file": {"ok", "okay", "close", "cancel",
                             "no", "don't create",
                             "do not create"},
            "save_changes": {"save", "save changes",
                             "don't save", "do not save",
                             "discard", "discard changes",
                             "cancel"},
            "update_available": set(_LATER_BUTTONS) | {
                "update now", "install now", "download now",
                "upgrade now", "update", "install",
                "restart now", "restart"},
            "permission": set(),
            "error": set(_SAFE_DISMISS) | {"retry"},
            "login_signin": {"cancel", "close", "dismiss",
                             "no thanks", "not now", "skip",
                             "maybe later"},
            "promo_upsell": {"cancel", "close", "dismiss",
                             "no thanks", "not now", "skip",
                             "maybe later", "later",
                             "remind me later"},
            "payment_destructive": set(),
            "confirmation": set(),
            "unknown": {"cancel", "close", "dismiss",
                        "no thanks", "not now", "skip",
                        "maybe later", "later",
                        "remind me later"},
            "cookie_consent": {"reject all", "reject cookies",
                               "reject all cookies",
                               "only necessary",
                               "necessary only",
                               "essential only"},
            "autosave_recovery": {"recover", "restore",
                                  "recover document",
                                  "restore document",
                                  "discard"},
        }
        _btn = norm_button(self.button) \
            if isinstance(self.button, str) else ""
        _internal_dismiss = bool(_btn) and \
            set(_btn.split()) <= _DISMISS_FILLER and \
            bool(set(_btn.split()) & _DISMISS_TOKENS)
        return self.action == "click" \
            and isinstance(self.button, str) \
            and bool(self.button.strip()) \
            and len(self.button) <= 200 \
            and not is_purchase_cta(self.button) \
            and self.kind in DIALOG_KINDS \
            and (_btn in _allowed.get(self.kind, set())
                 or (_internal_dismiss and self.kind in (
                     "login_signin", "promo_upsell",
                     "unknown", "error", "missing_file")))

    def to_dict(self) -> dict:
        from friday.human.perception import redacted_cap
        def _t(v, cap):
            return redacted_cap(v, cap)
        action = self.action if self.action in (
            "click", "human", "ignore") else "human"
        if action == "click" and not self.is_safe_click:
            action = "human"
        return {"kind": self.kind if self.kind in DIALOG_KINDS
                else "unknown",
                "action": action,
                "button": _t(self.button, 200)
                if action == "click" else "",
                "reason": _t(self.reason, 1000),
                "missing_path": _t(self.missing_path, 500),
                "safe_dismiss": _t(self.safe_dismiss, 200)}


def missing_path_in(text: str) -> str:
    raw = str(text or "")[:20000]
    # Windows paths routinely contain spaces (user profile,
    # "My Documents"); stopping at the first space truncated
    # the path, so registry/keep checks compared a fragment
    # and the stale file was never recognised.  Capture up to
    # the file extension instead, stopping before the sentence
    # that follows it.
    match = re.search(
        r"\\\\[^\"'<>|\r\n]+?\.[A-Za-z0-9]{1,8}"
        r"(?=$|[\s\"'.,;:)\]])", raw)
    if match:
        return match.group(0).rstrip(".,;:)")
    match = re.search(
        r"[A-Za-z]:\\[^\"'<>|\r\n]+?\.[A-Za-z0-9]{1,8}"
        r"(?=$|[\s\"'.,;:)\]])", raw)
    if match:
        return match.group(0).rstrip(".,;:)")
    match = re.search(r"[A-Za-z]:\\[^\s\"'<>|]+", raw)
    if match:
        return match.group(0).rstrip(".,;:)")
    match = re.search(r"(?<![\w.])/[\w.\-/ ]+?\.[A-Za-z0-9]{1,8}"
                      r"(?=$|[\s\"'.,;:)\]])", raw)
    if match:
        return match.group(0).strip().rstrip(".,;:)")
    match = re.search(r"['\"]([^'\"]+\.[A-Za-z0-9]{1,8})['\"]",
                      raw)
    if match:
        return match.group(1)
    # Unquoted bare file name ("Cannot find note-abc123.txt"):
    # enough identity for keep/registry comparisons.
    match = re.search(
        r"(?<![\w.\-])([\w][\w.\- ]*?\.[A-Za-z0-9]{1,8})"
        r"(?=$|[\s\"'.,;:)\]])", raw)
    return match.group(1).strip() if match else ""


def _has(hay: str, phrases: Sequence[str]) -> bool:
    return any(phrase in hay for phrase in phrases)


def _first_button(btns, names) -> str:
    for name in names:
        if name in btns:
            return name
    return ""


_NEGATORS = ("don't", "do not", "doesn't", "never", "not",
             "no", "without", "avoid", "stop")


def _goal_wants(goal_low: str, phrases) -> bool:
    """True when the goal asks for a phrase unnegated.

    "check for updates but do not install" and "do not
    discard, save it" contain the action words while asking
    for the opposite; substring matching clicked Update /
    Don't Save on exactly those goals.  An occurrence counts
    only when no negator sits in the few words before it
    (a later unnegated occurrence still counts)."""
    for phrase in phrases:
        pattern = re.compile(
            r"\b" + re.escape(phrase.strip()) + r"\b")
        for match in pattern.finditer(goal_low):
            idx = match.start()
            before = goal_low[max(0, idx - 96):idx]
            # Only the current clause can negate it.
            before = re.split(r"[,;.]|\bbut\b|\band then\b",
                              before)[-1]
            words = before.split()
            window = " ".join(words)
            if any(neg == window or
                   window.endswith(" " + neg) or
                   f" {neg} " in f" {window} "
                   for neg in _NEGATORS):
                continue
            # Hinglish negation follows the verb: "update
            # mat karo", "save nahi karna", "recover mat
            # karo" ask for the opposite of the phrase, in
            # the same clause.  A later clause's negation
            # ("save karo, discard mat karo") does not
            # negate this occurrence.
            after = goal_low[match.end():match.end() + 64]
            after = re.split(r"[,;.]|\bbut\b|\band then\b",
                             after)[0]
            if re.match(
                    r"\s+(?:mat|nahi|nahin|na)\b"
                    r"|\s+(?:karo|karna|kar)\s+"
                    r"(?:mat|nahi|nahin)\b"
                    r"|\s+(?:nahi|nahin)\s+"
                    r"(?:karna|karni|hai|chahiye)\b",
                    after):
                continue
            return True
    return False


def classify_dialog(snapshot: DialogSnapshot, *,
                    goal: str = "", purpose: str = "",
                    allow_retry: bool = False) -> DialogDecision:
    """Classify one dialog and choose a safe action from the
    goal/context.  ``purpose`` is the step being attempted
    (open/write_file/close_reopen_file/click/...)."""
    if not isinstance(snapshot, DialogSnapshot):
        return DialogDecision(
            "unknown", "human",
            reason="unrecognised dialog needs the user")
    _texts = getattr(snapshot, "texts", None)
    _buttons = getattr(snapshot, "buttons", None)
    _title = getattr(snapshot, "title", None)
    if getattr(snapshot, "truncated", False) is not False \
            or not isinstance(_title, str) or len(_title) > 1000 \
            or not isinstance(_texts, (list, tuple)) \
            or len(_texts) > 64 or any(
                not isinstance(t, str) or len(t) > 2000
                for t in _texts) \
            or not isinstance(_buttons, (list, tuple)) \
            or len(_buttons) > 128 or any(
                not isinstance(b, str) or len(b) > 200
                for b in _buttons):
        # Corrupt/mutated inventory: the hidden part may be
        # consequential. Only an exact False truncated flag
        # with in-cap inventory may be classified for a click.
        return DialogDecision(
            "unknown", "human",
            reason="dialog inventory truncated; the hidden part "
                   "may be consequential, needs the user")
    body = snapshot.body[:100000]
    hay = _fold_text(body).lower()
    raw_btns = [norm_button(b) for b in snapshot.buttons[:128]]
    btns = {b for b in raw_btns if b}
    btn_counts = {b: raw_btns.count(b) for b in btns}
    if isinstance(goal, str) and len(goal) > 4000:
        return DialogDecision(
            "unknown", "human",
            reason="goal too long to classify dialog safely")
    goal_low = _fold_text(str(goal or "")[:4000]).lower()
    goal_low = re.sub(r"\bdo[-\s]*n'?t\b|\bdont\b",
                      "don't", goal_low)
    goal_low = re.sub(r"\bdo-not\b", "do not", goal_low)
    goal_low = re.sub(r"\bnever[-\s]+", "never ", goal_low)
    purpose = purpose[:64] if isinstance(purpose, str) else ""
    missing = missing_path_in(body)
    dismiss = safe_dismiss_button(snapshot.buttons) or \
        _first_button(btns, _SAFE_DISMISS)
    # OK/Okay/Got it can submit a form or accept an offer;
    # only an explicit step-back button dismisses a sign-in,
    # promo or unknown dialog.
    step_back = dismiss if dismiss not in (
        "ok", "okay", "got it") else _first_button(
            btns, ("cancel", "close", "dismiss", "no thanks",
                   "not now", "skip", "maybe later"))

    def human(kind, reason):
        return DialogDecision(kind, "human", reason=reason,
                              missing_path=missing,
                              safe_dismiss=dismiss)

    def click(kind, button, reason):
        if btn_counts.get(button, 0) > 1:
            return human(
                kind,
                "duplicate dialog buttons are ambiguous; "
                "refusing to guess which one acts")
        return DialogDecision(kind, "click", button=button,
                              reason=reason,
                              missing_path=missing,
                              safe_dismiss=dismiss)

    # 1. Consequential: never blind-OK a real payment step,
    #    destructive or security dialog, whatever else it
    #    mentions.  A promo merely advertising a paid tier is
    #    not a payment step; it is handled as promo_upsell
    #    below and dismissed, never bought.
    if _has(hay, _HARD_PAYMENT_PHRASES) or any(
            b.split()[:1] in (["pay"], ["checkout"])
            for b in btns):
        return human("payment_destructive",
                     "payment dialog needs the user")
    if _has(hay, _SECURITY_PHRASES):
        return human("payment_destructive",
                     "security/install dialog needs the user")
    # Cookie consent: Reject all is the privacy-safe answer
    # and keeps the task moving; Accept all is a consent
    # decision never clicked blind.  An explicit accept-
    # cookies goal is the user's call (human), not a blind
    # accept either.
    if _has(hay, ("cookie", "consent", "tracking")) and (
            "reject all" in btns or "accept all" in btns
            or "manage preferences" in btns
            or "reject cookies" in btns
            or "accept cookies" in btns):
        if _goal_wants(goal_low, ("accept cookies",
                                  "accept all cookies",
                                  "cookies accept")):
            return human(
                "cookie_consent",
                "goal asks to accept cookies; consent "
                "is the user's decision")
        reject = _first_button(
            btns, ("reject all", "reject cookies",
                   "reject all cookies", "only necessary",
                   "necessary only", "essential only"))
        if reject:
            return click(
                "cookie_consent", reject,
                "cookie banner rejected (privacy-safe), "
                "task continues")
        return human(
            "cookie_consent",
            "cookie banner offers no reject option; "
            "accept is never clicked blind")
    # Autosave recovery: Recover/Restore vs Discard.  The
    # goal's own verb decides; neither named is human.
    if _has(hay, ("autosave", "auto-save", "recovered",
                  "recover unsaved", "unsaved document",
                  "restore unsaved")) and (
            btns & {"recover", "restore", "discard",
                    "recover document", "restore document"}):
        recover_btn = _first_button(
            btns, ("recover", "restore", "recover document",
                   "restore document"))
        discard_btn = _first_button(btns, ("discard",))
        if _goal_wants(goal_low, ("recover", "restore",
                                  "wapas lao")) and recover_btn:
            return click(
                "autosave_recovery", recover_btn,
                "goal explicitly recovers the document")
        if (_goal_wants(goal_low, ("discard", "start fresh",
                                   "naya shuru"))
                and discard_btn):
            return click(
                "autosave_recovery", discard_btn,
                "goal explicitly discards the autosave")
        return human(
            "autosave_recovery",
            "autosave recover/discard choice is the user's")
    # Destructive wording, except the save-changes family handled
    # below ("discard" there is a save decision, not a delete).
    if _has(hay, _DESTRUCTIVE_PHRASES) and not _has(
            hay, _SAVE_PHRASES):
        # A missing-file dialog mentioning a deleted/moved file
        # is not itself destructive.
        if not _has(hay, _MISSING_PHRASES):
            return human("payment_destructive",
                         "destructive dialog needs the user")

    # 2. Sign-in / credentials.
    if _has(hay, _LOGIN_PHRASES):
        account_goal = _goal_wants(goal_low, (
            "sign in", "log in", "login", "account", "gmail",
            "instagram", "whatsapp", "password", "mail",
            "email", "inbox", "outlook"))
        if account_goal or not step_back:
            return human("login_signin",
                         "sign-in/credential dialog is human-lane")
        return click("login_signin", step_back,
                     "unrelated sign-in prompt dismissed")

    # Replace/overwrite an existing file destroys the old
    # copy: human lane (Cancel recorded as safe dismiss),
    # never a blind Replace and never an unknown-dismiss.
    if _has(hay, ("already exists", "replace existing",
                  "replace the existing", "overwrite",
                  "replace it", "replace this file")) and \
            btns & {"replace", "overwrite", "yes"}:
        decision = human(
            "confirmation",
            "replacing an existing file needs the user")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "no", "keep both", "close"))
        return decision

    # 3. Save changes: only the answer the goal actually gave.
    if _has(hay, _SAVE_PHRASES) or (
            any(b.startswith("save") for b in btns)
            and any("don" in b or "discard" in b for b in btns)):
        save_btn = _first_button(btns, ("save", "save changes"))
        discard_btn = _first_button(
            btns, ("don't save", "do not save", "discard",
                   "discard changes"))
        discard_wanted = _goal_wants(goal_low, ("discard",)) or \
            _has(goal_low, ("don't save", "do not save",
                            "close without saving",
                            "without saving",
                            "save mat", "save nahi",
                            "mat save", "nahi save",
                            "bina save"))
        if discard_wanted and discard_btn:
            return click("save_changes", discard_btn,
                         "goal explicitly discards changes")
        if _goal_wants(goal_low, ("save",)) and save_btn and \
                not _has(goal_low, ("don't save", "do not save",
                                    "without saving", "without-saving")):
            return click("save_changes", save_btn,
                         "goal explicitly saves")
        if "cancel" in btns and purpose not in (
                "close_reopen_file", "close_tab", "close"):
            return click("save_changes", "cancel",
                         "stepping back from save prompt")
        return human("save_changes",
                     "unsaved-changes choice is the user's")

    # 4. Missing file.
    if _has(hay, _MISSING_PHRASES):
        if _has(hay, _CREATE_PHRASES):
            safe = _first_button(
                btns, ("no", "don't create", "do not create",
                       "cancel", "close"))
            if safe:
                return click(
                    "missing_file", safe,
                    "missing file; declining create-new")
            return human("missing_file",
                         "missing-file create prompt has no "
                         "safe decline button")
        safe = _first_button(
            btns, ("ok", "okay", "close", "cancel",
                   "don't create", "do not create"))
        if safe:
            return click("missing_file", safe,
                         "missing-file modal dismissed")
        # Yes/No shape with the gone file named but the create
        # wording split across elements / phrased differently
        # ("Cannot find <path>" + Yes/No is the session-restore
        # modal): No is the decline, Yes would create/open a
        # file nobody asked for.  Without a named file, or with
        # retry wording ("Try again?" -- Yes/No there is a
        # retry choice, not a create choice), it stays human.
        if missing and "no" in btns and "yes" in btns and \
                not _has(hay, ("try again", "retry",
                               "attempt again")):
            return click(
                "missing_file", "no",
                "missing file named; declining with No")
        return human("missing_file",
                     "missing-file dialog has no safe button")

    # 6. Promo / upsell / subscription offer: dismiss it and
    #    continue the task; the purchase CTA is never chosen.
    #    If the goal itself is to buy/upgrade/subscribe, that
    #    is the user's decision, not a dismissal either.
    permission_shaped = _has(hay, _PERMISSION_PHRASES) or (
        any(b == "allow" or b.startswith("allow ")
            for b in btns)
        and any(b in ("deny", "block", "not now")
                or b.startswith(("deny ", "block "))
                for b in btns))
    # Primary/defer button shapes: "Install now / Remind me
    # later" is the same update dialog as "Update now /
    # Later" -- the primary verb (update/install/download/
    # upgrade/restart, with or without "now") plus a defer
    # button.  Body wording or an explicit update goal
    # distinguishes it from a promo install offer.
    _update_primary = _first_button(btns, (
        "update now", "install now", "download now",
        "upgrade now", "restart now", "update", "install",
        "restart"))
    _update_shaped = _has(hay, _UPDATE_PHRASES) or (
        bool(_update_primary)
        and bool(btns & {"later", "skip", "not now",
                         "remind me later", "cancel", "close",
                         "maybe later", "no thanks"})
        and (_has(hay, ("update", "version", "upgrade",
                        "newer", "available"))
             or _goal_wants(goal_low, (
                 "update", "upgrade", "install",
                 "naya version", "new version"))))
    update_wanted = _update_shaped and _goal_wants(
        goal_low, ("update", "upgrade", "install",
                   "naya version", "new version"))
    if is_promo_context(body, snapshot.buttons) \
            and not permission_shaped and not update_wanted:
        if _goal_wants(goal_low, (
                "premium", "upgrade", "subscribe",
                "subscription", "purchase", "buy ",
                "checkout", "pay for")):
            return human(
                "promo_upsell",
                "goal involves the offered purchase; "
                "the user decides, nothing clicked")
        if step_back:
            return click(
                "promo_upsell", step_back,
                "promo/upsell modal dismissed; "
                "purchase CTA not clicked")
        return human(
            "promo_upsell",
            "promo/upsell modal offers no safe dismiss "
            "button; purchase CTA never clicked")

    # 7. Update available: later, never install/restart blind
    # -- unless the goal itself is the update, in which case
    # deferring with Later silently drops the asked task.
    if _update_shaped:
        if _goal_wants(goal_low,
                       ("update", "upgrade", "install",
                        "naya version", "new version")):
            update_btn = _first_button(
                btns, ("update now", "install now",
                       "download now", "upgrade now",
                       "update", "install",
                       "restart now", "restart"))
            if update_btn:
                return click("update_available", update_btn,
                             "goal explicitly updates")
            return human(
                "update_available",
                "goal asks to update but the dialog offers "
                "no update button; not deferring silently")
        later = _first_button(btns, _LATER_BUTTONS)
        if later:
            return click("update_available", later,
                         "update deferred, task continues")
        return human("update_available",
                     "update dialog offers no defer option")

    # 8. Permission: Allow is never automatic.
    if _has(hay, _PERMISSION_PHRASES) or permission_shaped:
        decision = human(
            "permission",
            "permission grant is the user's decision")
        decision.safe_dismiss = _first_button(
            btns, ("deny", "block", "not now", "cancel", "close"))
        return decision

    # 9. Remaining soft payment wording (transfer, purchase)
    #    that is neither a hard payment step nor a dismissible
    #    promo still needs the user.
    if _has(hay, _PAYMENT_PHRASES):
        return human("payment_destructive",
                     "payment dialog needs the user")

    # 10. Plain error.
    if _has(hay, _ERROR_PHRASES):
        if allow_retry is True and "retry" in btns:
            return click("error", "retry",
                         "retryable step, error dialog retried")
        safe = _first_button(btns, _SAFE_DISMISS)
        if safe:
            return click("error", safe, "error dialog dismissed")
        return human("error", "error dialog has no safe button")

    # 11. Unknown confirmation / anything else.
    if btns & {"yes", "no"}:
        return human("confirmation",
                     "unknown Yes/No confirmation needs the user")
    explicit_dismiss = bool(step_back) and (
        step_back in ("dismiss", "no thanks", "not now",
                      "maybe later", "skip")
        or "dismiss" in step_back.split())
    if step_back and len(hay.strip()) >= 12 and (
            len(btns) <= 2 or explicit_dismiss):
        return click("unknown", step_back,
                     "informational dialog dismissed")
    return human("unknown",
                 "unrecognised dialog needs the user")


def dialog_from_ocr_elements(elements, *, app: str = ""
                             ) -> Optional[DialogSnapshot]:
    """Build a snapshot from OCR elements (label + bounds) when
    UIA exposes no dialog tree.  Button-shaped labels become
    buttons; everything else is body text.  Returns None when
    nothing dialog-like is present."""
    known_buttons = {
        "ok", "okay", "cancel", "close", "yes", "no", "save",
        "don't save", "discard", "retry", "later", "skip",
        "not now", "allow", "deny", "block", "update now",
        "install now", "download now", "upgrade now",
        "restart now",
        "remind me later", "dismiss", "got it", "create",
        "don't create", "no thanks", "maybe later", "x",
        "accept all", "reject all", "manage preferences",
        "accept cookies", "reject cookies", "recover",
        "restore",
    }
    texts, buttons, button_rects = [], [], {}
    _ambiguous_rects = set()
    _label_truncated = False
    if not isinstance(elements, (list, tuple)):
        return None
    for element in elements[:2000]:
        _raw_label = getattr(element, "label", "")
        if not hasattr(element, "label") or \
                not isinstance(_raw_label, str) or \
                getattr(element, "label_truncated", False) \
                is not False:
            # Corrupt rows / truncated labels: the hidden part
            # may be the consequential button or phrase.
            _label_truncated = True
        if isinstance(_raw_label, str) and len(_raw_label) > 500:
            _label_truncated = True
        label = str(_raw_label or "")[:500].strip()
        if not label:
            continue
        _role = str(getattr(element, "role", "") or "").lower()
        # OCR rows carry role="text" for every line, buttons
        # included, and may carry no enabled flag at all: a
        # button-shaped label is a candidate unless explicitly
        # disabled/corrupt (enabled present and not True) or a
        # heading/paragraph/label role.
        _enabled = getattr(element, "enabled", None)
        _buttonish = (_enabled is True or _enabled is None) \
            and _role not in ("heading", "paragraph",
                              "label", "statictext")
        if _buttonish and (norm_button(label) in known_buttons or \
                safe_dismiss_button([label]) or \
                is_purchase_cta(label)):
            buttons.append(label)
            bounds = getattr(element, "bounds", None)
            if isinstance(bounds, (list, tuple)) \
                    and len(bounds) == 4 \
                    and all(isinstance(v, (int, float))
                            and not isinstance(v, bool)
                            and abs(v) <= 100000
                            and math.isfinite(float(v))
                            for v in bounds):
                key = norm_button(label)
                rect = tuple(float(v) for v in bounds)
                if key in _ambiguous_rects:
                    pass  # a third sighting never un-ambiguates
                elif key in button_rects \
                        and button_rects[key] != rect:
                    # Same label, two places: rect is ambiguous.
                    button_rects.pop(key, None)
                    _ambiguous_rects.add(key)
                else:
                    button_rects[key] = rect
        else:
            texts.append(label)
    if not buttons or not texts:
        return None
    snapshot = DialogSnapshot(
        title=texts[0][:120], texts=texts, buttons=buttons,
        app=app[:128] if isinstance(app, str) else "",
        source="screenshot_ocr",
        button_rects=button_rects,
        truncated=len(elements) > 2000 or _label_truncated)
    hay = snapshot.body.lower()
    if not _has(hay, _MISSING_PHRASES + _SAVE_PHRASES
                + _UPDATE_PHRASES + _PERMISSION_PHRASES
                + _LOGIN_PHRASES + _ERROR_PHRASES
                + _PAYMENT_PHRASES + _DESTRUCTIVE_PHRASES
                + _PROMO_PHRASES
                + ("cookie", "consent", "autosave",
                   "recovered")) and not is_promo_context(
                    hay, buttons):
        return None
    return snapshot
