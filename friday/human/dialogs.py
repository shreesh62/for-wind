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
    "cookie_consent", "autosave_recovery", "loading",
    "leave_site", "download_danger", "credential_save",
    "age_gate", "region_blocked", "paywall",
    "content_unavailable",
    "toast_notification", "undo_snackbar", "system_warning",
    "incoming_call", "meeting_prompt", "lock_screen",
    "network_offline", "app_crash",
    "form_validation", "file_picker", "date_picker",
    "browser_chrome",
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
    "restart required", "restart to finish",
    "restart now required", "required to restart",
    "must restart", "restart is required",
    "will restart in", "restarting in",
)
_PERMISSION_PHRASES = (
    "allow access", "permission", "would like to access",
    "wants to access", "use your camera", "use your microphone",
    "access your location", "send you notifications",
    "access your files", "access your photos",
    "access your contacts", "record audio", "take pictures",
    # Grant-shaped families whose safe-looking dismiss
    # (Cancel / Not now) silently defeats the asked task:
    # device pairing, a site handing off to an external app,
    # and turning a sensor/location on are the user's grant
    # decision, surfaced human -- never auto-cancelled.
    "pairing request", "pair with", "trying to open",
    "wants to open", "open this link in", "turn on location",
    "turn on bluetooth", "turn on wi-fi", "turn on wifi",
    "use your location", "use your camera",
    "use your microphone",
    # Short browser permission shapes (browser29): the site
    # name plus a bare capability ask, and device/clipboard
    # grants whose Cancel silently defeats the asked task.
    "use camera", "use microphone", "use location",
    "show notifications", "turn on notifications",
    "send notifications", "read your clipboard",
    "access your clipboard", "clipboard access",
    "read clipboard", "text copied to the clipboard",
    "see text and images copied",
    "connect to a usb", "connect to a serial",
    "serial port", "usb device", "bluetooth device",
    "midi device", "download multiple files",
    "know your location", "access your camera",
    "access your microphone",
    # Screen-share picker, external-app handoff, save-as/
    # folder picker and caret browsing (crazy241): choosing
    # what to share/open/save is the user's grant decision,
    # never auto-cancelled under a join/open/save goal.
    "share your screen", "share screen",
    "share window", "share your window", "share tab",
    "choose contacts", "contact picker",
    "choose what to share", "open external app",
    "open mail app", "open in app", "caret browsing",
    "save page as", "choose where to save",
    "choose folder", "select a folder", "select folder",
    "save as", "save file",
    # Admin/health/biometric grants (crazy260): cancelling
    # silently defeats or misanswers the grant decision.
    "admin rights", "grant admin", "share health",
    "health data", "use fingerprint",
    "fingerprint to sign in", "allow bluetooth",
    "accessibility access",
    # Share/tracking/personalization grants (crazy281):
    # cancelling silently misanswers the grant decision,
    # like share-health.
    "share contacts", "share calendar",
    "location tracking", "ad personalization",
    "ad personalisation",
    # Marketing/tracking-cookie, diagnostics/usage-data
    # and precise/background-location grants (crazy298).
    "marketing cookies", "tracking cookies",
    "share diagnostics", "share usage data",
    "usage data", "precise location",
    "background location",
    # Financial-data grant (crazy315) is the same
    # share decision as health/usage data.
    "share financial data", "financial data",
)
_LOGIN_PHRASES = (
    "sign in", "log in", "login", "password", "one-time code",
    "verification code", "otp", "session expired",
    "session has expired", "enter your credentials",
    "two-factor", "two factor", "authenticate",
    "authentication", "credentials",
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
    # Auto-debit mandate (crazy260) is a payment commit.
    "auto-debit", "auto debit",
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
    "user account control", "verified publisher",
    "allow this app to make changes", "credential prompt",
    "windows security prompt",
)
_ERROR_PHRASES = (
    "error", "failed", "failure", "something went wrong",
    "unexpected", "could not complete", "unable to",
    "not responding", "crashed", "problem occurred",
)
_SAFE_DISMISS = ("ok", "okay", "close", "dismiss", "got it",
                 "cancel")
_LATER_BUTTONS = ("remind me later", "remind me tomorrow",
                  "postpone", "restart later", "update later",
                  "install later", "try tonight", "later",
                  "skip", "not now", "no thanks", "dismiss",
                  "close", "cancel")
# In-progress work: the safe answer is to wait and re-observe,
# never to Cancel an upload/save the user did not ask to stop.
_LOADING_PHRASES = (
    "loading", "please wait", "uploading", "downloading",
    "buffering",
    "saving your", "processing your", "working on it",
    "do not close", "don't close", "% complete",
    "in progress", "one moment", "just a moment",
)
# Editor file conflicts (files25): the file is locked, in use,
# read-only, or changed on disk by another program.  These are
# not informational dismissals -- auto-clicking Cancel silently
# abandons the save/edit the goal asked for, and Retry/Save As/
# Reload/Keep Mine each lose or duplicate work differently.
# Human lane, with Cancel recorded as the safe dismiss.
_FILE_CONFLICT_PHRASES = (
    "locked by", "is locked", "file is in use",
    "in use by another", "being used by another",
    "used by another process", "read-only", "read only file",
    "modified by another", "changed on disk",
    "has been modified outside", "access is denied",
    "permission denied", "cannot save", "could not save",
    "unable to save", "save under a different name",
    "save with a different name",
)
_LEAVE_PHRASES = (
    "leave site", "leave page", "leave this page",
    "changes you made may not be saved",
    "changes may not be saved", "unsaved changes will be lost",
)
_COOKIE_REJECT = (
    "reject all", "reject cookies", "reject all cookies",
    "reject non essential", "reject non essential cookies",
    "reject optional cookies", "reject optional",
    "decline all", "refuse all", "only essential cookies",
    "essential cookies only", "only necessary",
    "necessary only", "necessary cookies only",
    "essential only", "only essential",
    "accept essential only", "accept necessary only",
    "use essential cookies only",
    "do not sell my personal information",
    "do not sell or share my personal information",
    "do not sell or share",
    "reject", "decline", "refuse",
)
_GUEST_BUTTONS = (
    "continue without signing in", "continue as guest",
    "browse as guest", "skip sign in",
    "continue without an account", "use as guest",
)
# Interruptions (crazy60): events that arrive mid-task and are
# not the task's own modal.  Their text is data, never an
# instruction; action buttons (Reply/Answer/Join/Transfer)
# are never clicked blind, and dismissing some of them
# silently changes state (an undo snackbar's Dismiss
# finalises the deletion), so the safe answers are ignore
# (let it expire, re-observe) or human, per family.
_LOCK_PHRASES = (
    "windows is locked", "screen is locked", "pc is locked",
    "computer is locked", "your screen is locked",
    "sign in to unlock", "unlock your pc",
    "press ctrl+alt+delete", "ctrl+alt+del to sign in",
    "session is locked",
)
_CALL_PHRASES = (
    "incoming call", "incoming video call", "is calling",
    "calling you", "video call from", "voice call from",
)
_UNDO_BODY = (
    "deleted", "archived", "moved to trash", "removed",
    "renamed", "message sent", "email sent", "sent to",
    "added to", "marked as read", "muted", "unsubscribed",
    "draft discarded",
)
_CRASH_PHRASES = (
    "has stopped working", "stopped working correctly",
    "is not responding", "not responding",
    "application error", "has crashed", "app crashed",
    "faulting application", "close the program",
    "program has stopped",
)
_NETWORK_PHRASES = (
    "no internet", "you are offline", "you're offline",
    "connection lost", "network disconnected",
    "err_internet_disconnected", "err_network_changed",
    "err_name_not_resolved", "no connection",
    "internet connection was lost", "offline mode",
    "check your network", "network connection lost",
    "network error", "check your connection",
    "playback stalled", "connection error",
)
_STORAGE_PHRASES = (
    "storage almost full", "storage is full", "disk full",
    "disk is full", "not enough space", "no space left",
    "running out of space", "running out of storage",
    "free up space", "out of disk space",
)
_BATTERY_CRITICAL = (
    "battery critically low", "critical battery",
    "will shut down", "will hibernate", "plug in now",
    "connect to power now",
)
_BATTERY_LOW = (
    "low battery", "battery is low", "battery low",
    "consider plugging in", "% remaining",
)
_FOCUS_PHRASES = (
    "focus assist is on", "do not disturb is on",
    "notifications are silenced", "focus session is on",
    "priority only notifications",
)
_MEETING_PHRASES = (
    "meeting starting", "meeting starts", "starts in",
    "join meeting", "meeting is about to start",
    "event starting", "reminder:", "starting now",
)
# Age gate (crazy57): attesting an age / entering a birth
# date is the user's own declaration, never clicked or
# filled blind, and dismissing it as an unknown dialog
# abandons the goal silently.  Human lane, step-back
# recorded as the safe dismiss.
_AGE_GATE_PHRASES = (
    "confirm your age", "verify your age", "age verification",
    "age-restricted", "age restricted", "restricted to adults",
    "must be 18", "must be 16", "must be 13",
    "18 or older", "16 or older", "over 18", "over 16",
    "are you 18", "date of birth to continue",
    "date of birth to watch", "enter your date of birth",
    "inappropriate for some users", "adults only",
    "18+ content", "age gate",
)
# Region block (crazy57): the content itself is unavailable
# where the user is; no click, retry or re-search changes
# that, so it is named honestly to the user instead of
# dismissed as an unrecognised dialog and retried.
_REGION_BLOCK_PHRASES = (
    "not available in your country",
    "not available in your region",
    "not available in your market",
    "not available in your area",
    "unavailable in your country",
    "unavailable in your region",
    "not licensed in your country",
    "not licensed in your region",
    "region blocked", "country blocked", "geo-blocked",
    "geoblocked", "geo blocked",
    "outside your region", "outside your country",
)
# A sign-in wall that gates the very content the goal asked
# for ("sign in to continue watching"): clicking Not now /
# Cancel does not continue the goal, it abandons it, so it
# is human-lane like an account goal.  A bare sign-in promo
# naming no gated content stays dismissible, and a guest
# continuation still continues.
_SIGNIN_GATE_PHRASES = (
    "sign in to continue", "log in to continue",
    "sign in to play", "log in to play",
    "sign in to watch", "log in to watch",
    "sign in to listen", "log in to listen",
    "need to sign in to", "need to log in to",
    "must sign in", "must log in",
    "sign in required", "log in required",
    "sign in to access", "log in to access",
    # Browser basic/proxy auth and certificate selection
    # (crazy241) gate the asked page like a sign-in wall:
    # auto-Cancel abandons it, credentials are human-lane.
    "authentication required", "proxy authentication",
    "needs username and password", "select certificate",
    "choose a certificate",
)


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
    # ASCII fast path (crazy126): NFKC is the identity on
    # ASCII, no ASCII char is category Cf, and every
    # confusable key above is non-ASCII, so the slow path
    # returns ASCII text unchanged.  Dialog bodies run to
    # ~128k chars; the per-char category scan dominated
    # classify_dialog on plain-English dialogs.
    if text.isascii():
        return text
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
    "not interested", "i'll pass", "i will pass",
    "remind me tomorrow", "maybe later", "remind me later",
    "later", "skip", "close", "x", "✕", "×", "cancel",
    "got it", "ok", "okay",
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
    # Cancelling/managing a subscription is not a purchase
    # CTA, and a guide/terms/faq document about upgrading
    # is information, not the upgrade commit.
    # Exact "Cancel/Manage subscription" is account
    # management info; "Cancel subscription trial" is
    # the consequential trial-cancellation commit.
    if words[0] in ("cancel", "manage") and set(words) <= {
            "cancel", "manage", "subscription",
            "membership", "plan", "my"} \
            and not any(any(sym in w for sym in "₹$€£")
                        for w in words):
        return False
    if words[-1] in ("guide", "terms", "faq", "details",
                     "policy", "features") \
            and not any(any(sym in w for sym in "₹$€£")
                        for w in words) \
            and not set(words) & {
                # A commit verb beside a details topic is
                # the commit, not the topic page ("update
                # refund bank details"); the bare topic
                # ("refund bank details") stays read-only.
                "update", "change", "edit", "transfer",
                "generate", "renew", "verify", "extend",
                "regenerate", "request", "reset"}:
        return False
    if words[:2] == ["primary", "cta"] or \
            words == ["cta"] or "primarycta" in words:
        return True
    # Idiom, not a transaction: "pay attention" is never a
    # purchase button (same guard as planner categories).
    if words[:2] == ["pay", "attention"] or \
            words[:3] == ["pay", "close", "attention"]:
        return False
    # Free/informational neighbours of purchase shapes:
    # subscribing to a newsletter, viewing recharge history
    # or membership details commits no money (a priced
    # label still counts, via the price check below).
    # Round13 (crazy329): noun-as-verb with a pronoun
    # object ("Invoice it") is the commit, not a topic.
    if set(words) & {"newsletter", "history", "details",
                     "guide", "terms", "faq", "policy",
                     "status", "balance",
                     # Round9 (crazy256): settings/options/
                     # charges/threshold topics commit
                     # nothing (a priced label still counts).
                     "settings", "options", "charges",
                     "threshold",
                     # Round10 (crazy277): expiry/date/
                     # centres/percentage/cycle/number/
                     # invoice topics commit nothing.
                     "expiry", "date", "centres",
                     "percentage", "cycle", "number",
                     "timeline", "invoice"} \
            and words[-1] != "it" \
            and not any(any(sym in w for sym in "₹$€£")
                        for w in words) \
            and not set(words) & {
                # Round9 (crazy256): an update/change verb
                # beside a details topic is the commit
                # ("update refund bank details").
                "update", "change", "edit", "transfer",
                "generate", "renew", "verify",
                # Round10 (crazy277): extend/regenerate/
                # request beside an expiry/invoice topic
                # is the commit.
                "extend", "regenerate", "request",
                "reset", "upgrade", "downgrade",
                "apply", "redeem", "claim"} \
            and not ("balance" in words and set(words) & {
                # A balance beside use/withdraw/pay is
                # spent, not read ("use wallet balance");
                # a details topic beside pay is read.
                "use", "withdraw", "pay"}):
        return False
    # Round14 (crazy347): a pricing-final label
    # ("Protection upgrade pricing") names the pricing
    # surface, not the upgrade commit inside it.
    if words[-1] == "pricing" and not any(
            any(sym in w for sym in "₹$€£") for w in words):
        return False
    # Premium as a topic is information, not a commitment:
    # "Premium features/plans", "View premium" and a bare
    # "Premium" tab commit nothing, while a commitment verb
    # or object ("Upgrade to premium", "Premium order")
    # keeps its CTA lane below.
    if set(words) <= {"premium", "features", "feature",
                      "plans", "plan", "view", "see",
                      "compare", "pricing", "benefits"} \
            and "premium" in words:
        return False
    if words[:2] == ["how", "to"]:
        return False
    # A trailing "later" defers the commitment, whatever
    # the verb ("buy/subscribe/join/upgrade/checkout/
    # trial/premium later" commits nothing now, like
    # "order/book later").  "Pay later" is the exception:
    # in a checkout it is the payment method itself.
    # A priced label still counts via the price check.
    if words[-1] == "later" and words != ["pay", "later"] \
            and not any(any(sym in w for sym in "₹$€£")
                        for w in words):
        return False
    # "Apply now" starts the application/commitment flow
    # like "register/enroll now" ("apply later" defers
    # above, "how to apply" is information).
    if words == ["apply", "now"]:
        return True
    # Offer/coupon/promo commitment verbs: applying,
    # using, availing, grabbing, unlocking or activating
    # an offer starts the promo flow like claiming it;
    # the object alone ("offer details") commits nothing.
    if set(words) & {"offer", "offers", "coupon",
                     "coupons", "promo", "promos"} \
            and set(words) & {
                "apply", "use", "avail", "grab", "unlock",
                "activate", "claim", "redeem", "get"}:
        return True
    # Bare sign-up is the commitment itself, like bare
    # subscribe ("sign up details" already returned
    # above as information).
    if words[:2] == ["sign", "up"] and set(words) <= {
            "sign", "up", "now", "free", "today"}:
        return True
    # Cart-transfer / membership / store-entry commitments:
    # "move to bag/cart" is add-to-cart by another verb,
    # "become a member" joins a paid tier, and "shop now /
    # grab deal / get it now" start the purchase flow.
    if set(words) & {"cart", "bag", "basket"} \
            and "move" in words:
        return True
    if words[:1] == ["become"] and set(words) & {
            "member", "premium", "subscriber"}:
        return True
    # Auto-renew enrolment is a paid commitment however
    # phrased ("turn on/enable auto-renew", bare
    # "auto-renew"); its details/history neighbours
    # already returned as information above.
    if "auto" in words and "renew" in words:
        return True
    # Checkout-commitment shapes (crazy70): auto-deliver
    # enrolment, cash-on-delivery / address selection (the
    # payment/delivery identity itself), protection/warranty
    # add-ons, and Hinglish order/cart buttons commit money
    # or delivery state exactly like Buy Now; their
    # informational neighbours ("delivery details", "address
    # book", "warranty details") already returned above or
    # name no selection verb.
    if "auto" in words and set(words) & {"deliver", "delivery",
                                         "reorder"}:
        return True
    if words[:3] == ["cash", "on", "delivery"]:
        return True
    if set(words) & {"use", "deliver", "select", "change"} \
            and "address" in words:
        return True
    if "add" in words and set(words) & {
            "protection", "warranty", "insurance", "cover"}:
        return True
    if set(words) & {"order", "cart", "checkout", "buy"} \
            and set(words) & {"karo", "kar", "dalo", "daalo",
                              "tak", "taka"}:
        return True
    # Round2 (crazy115): reorder, paid gift wrap, EMI and
    # express-delivery selection commit money like Buy Now;
    # their details neighbours returned as information above.
    if "reorder" in words:
        return True
    if "gift" in words and "wrap" in words and \
            set(words) & {"add", "select"}:
        return True
    if "emi" in words:
        return True
    if words[:2] == ["express", "delivery"]:
        return True
    # Round3 (crazy137): exchange/refund/pickup/tip/
    # subscription-pause/gift-card/points/donation/slot
    # commits move money or delivery state like Buy Now;
    # their policy/details neighbours returned above.
    if set(words) & {"exchange", "refund", "pickup"} and \
            set(words) & {"item", "this", "request",
                          "schedule", "confirm", "start"}:
        return True
    if "subscription" in words and set(words) & {
            "pause", "cancel", "resume"}:
        return True
    if "gift" in words and "card" in words and \
            set(words) & {"apply", "use", "redeem"}:
        return True
    if "points" in words and set(words) & {
            "use", "apply", "redeem", "loyalty"}:
        return True
    if "donation" in words and set(words) & {
            "add", "give", "make"}:
        return True
    if "delivery" in words and "slot" in words and \
            set(words) & {"select", "schedule", "change",
                          "book"}:
        return True
    # Round4 (crazy165): start-return, voucher apply,
    # plan pause and any preorder commit move money like
    # Buy Now (wishlist moves stay consequential labels,
    # not purchase CTAs, per crazy70); their policy/
    # details neighbours returned as information above.
    if "return" in words and set(words) & {
            "start", "request", "confirm", "initiate"}:
        return True
    if "voucher" in words and set(words) & {
            "apply", "use", "redeem", "claim"}:
        return True
    if "plan" in words and set(words) & {
            "pause", "cancel", "resume"}:
        return True
    if "preorder" in words or words[:2] == ["pre", "order"]:
        return True
    # Round5 (crazy183): return-pickup booking, wallet use,
    # deliver/ship-to identity, replacement, monthly-
    # delivery stop/skip and auto-renewal cancellation
    # commit money/delivery state like Buy Now; details/
    # policy neighbours returned as information above.
    if "pickup" in words and set(words) & {"book", "schedule",
                                           "arrange"}:
        return True
    if "wallet" in words and set(words) & {"use", "pay",
                                           "apply"}:
        return True
    if set(words) & {"deliver", "ship"} and set(words) & {
            "office", "home", "address"}:
        return True
    if "replacement" in words and set(words) & {
            "get", "request", "arrange", "confirm"}:
        return True
    if "delivery" in words and set(words) & {
            "stop", "skip", "pause"}:
        return True
    if "auto" in words and set(words) & {"renew", "renewal"}:
        return True
    # Round6 (crazy202): saved-card, reschedule, new/
    # default address, refund destination, finalize,
    # stacked coupons, GST invoice and reactivate commits
    # move money/delivery state like Buy Now; details/
    # balance neighbours returned as information above.
    if "save" in words and "card" in words:
        return True
    if "reschedule" in words and "delivery" in words:
        return True
    if "address" in words and set(words) & {
            "add", "set", "default", "edit"}:
        return True
    if "refund" in words and set(words) & {
            "bank", "wallet", "original"}:
        return True
    if "finalize" in words and "order" in words:
        return True
    if "stack" in words and set(words) & {
            "coupon", "coupons", "offer", "offers"}:
        return True
    if "invoice" in words and set(words) & {
            "request", "generate", "gst"}:
        return True
    if "reactivate" in words and set(words) & {
            "subscription", "plan", "membership"}:
        return True
    # Round7 (crazy221): wallet withdraw/freeze/limit,
    # mandate cancel, default card, expiry update, address
    # deletion, delivery instructions, coupon removal,
    # GSTIN, warranty claim/extend, gift message/send,
    # refund mode, quantity, price/stock alert commits
    # move money/account state like Buy Now; a claim-
    # status topic commits nothing.
    if set(words) & {"status"} and set(words) <= {
            "warranty", "claim", "refund", "order",
            "delivery", "subscription", "status", "view",
            "my", "the"}:
        return False
    if "wallet" in words and set(words) & {
            "withdraw", "freeze", "limit"}:
        return True
    if "mandate" in words and set(words) & {
            "cancel", "pause", "stop"}:
        return True
    if "card" in words and set(words) & {
            "default", "expiry"}:
        return True
    if "address" in words and set(words) & {
            "delete", "remove"}:
        return True
    if "instructions" in words and set(words) & {
            "add", "save", "delivery"} and \
            "add" in words:
        return True
    if set(words) & {"coupon", "coupons", "promo"} and \
            set(words) & {"remove", "delete"}:
        return True
    if "gstin" in words and set(words) & {
            "add", "save", "update"}:
        return True
    if "warranty" in words and set(words) & {
            "claim", "extend"}:
        return True
    if "gift" in words and set(words) & {
            "message", "note"} and set(words) & {
            "add", "save"}:
        return True
    if "gift" in words and "card" in words and \
            "send" in words:
        return True
    if "refund" in words and "mode" in words:
        return True
    if "quantity" in words and set(words) & {
            "change", "increase", "decrease", "set"}:
        return True
    if "alert" in words and set(words) & {
            "price", "stock"} and set(words) & {
            "set", "add", "create"}:
        return True
    if "notify" in words and "stock" in words:
        return True
    # Round8 (crazy238): wallet unfreeze/close, old-device
    # exchange/trade-in, warranty register, hide-price,
    # gift-wrap removal, refund source/expedite, alert
    # removal/deal alert, split/prepaid/donation round-up,
    # price protection/match, scratch card, card block/
    # unblock/activate/link/international/spending-limit,
    # GSTIN edit/remove, retry/payment-method commits move
    # money/account state like Buy Now; options/details/
    # timeline topics name no commit verb.
    if "wallet" in words and set(words) & {
            "unfreeze", "close"}:
        return True
    if set(words) & {"exchange", "trade"} and set(words) & {
            "old", "phone", "device", "item", "this",
            "start", "confirm", "apply", "in"}:
        return True
    if "register" in words and "warranty" in words:
        return True
    if "hide" in words and "price" in words:
        return True
    if "gift" in words and "wrap" in words and \
            set(words) & {"remove", "delete"}:
        return True
    if "refund" in words and set(words) & {
            "source", "expedite", "original"}:
        return True
    if "alert" in words and set(words) & {
            "price", "stock", "restock", "deal"} and \
            set(words) & {"cancel", "remove", "delete",
                          "set", "add", "create"}:
        return True
    if "split" in words and "payment" in words:
        return True
    if "prepaid" in words and set(words) & {
            "switch", "pay", "select", "choose"}:
        return True
    if "donation" in words and set(words) & {
            "round", "up"}:
        return True
    if "price" in words and set(words) & {
            "protection", "match"}:
        return True
    if "scratch" in words and "card" in words:
        return True
    if "card" in words and set(words) & {
            "block", "unblock", "activate"}:
        return True
    if "link" in words and set(words) & {
            "bank", "account", "wallet"}:
        return True
    if "international" in words and set(words) & {
            "enable", "activate", "allow", "turn"}:
        return True
    if "spending" in words and "limit" in words and \
            set(words) & {"set", "change", "increase",
                          "update"}:
        return True
    if "gstin" in words and set(words) & {
            "edit", "remove", "delete", "change"}:
        return True
    if "payment" in words and set(words) & {
            "retry", "method"} and set(words) & {
            "retry", "change", "switch", "select"}:
        return True
    # Round9 (crazy256): wallet/cashback transfer,
    # mandate approve, billing change, exchange pickup/
    # cancel, GSTIN verify, warranty cancel/renew,
    # gift-card transfer, gift-message edit, refund
    # bank-details, alert mute, subscription address/
    # renew, bill split, payment link, tip remove/
    # increase/default, express cancel, same-day slot,
    # card PIN/contactless/online-transaction and
    # replacement/virtual card commits move money/
    # account state like Buy Now; settings/options/
    # charges topics returned as information above.
    if set(words) & {"wallet", "cashback", "warranty"} \
            and "transfer" in words:
        return True
    if "gift" in words and "card" in words and \
            "transfer" in words:
        return True
    if "mandate" in words and "approve" in words:
        return True
    if "billing" in words and set(words) & {
            "change", "edit", "update", "set"}:
        return True
    if "exchange" in words and set(words) & {
            "reschedule", "cancel", "pickup"}:
        return True
    if "gstin" in words and "verify" in words:
        return True
    if "warranty" in words and set(words) & {
            "cancel", "renew"}:
        return True
    if "gift" in words and "message" in words and \
            set(words) & {"edit", "remove", "change"}:
        return True
    if "refund" in words and set(words) & {
            "update", "change", "edit"}:
        return True
    if "alerts" in words and "mute" in words:
        return True
    if "subscription" in words and set(words) & {
            "renew", "change"}:
        return True
    if "split" in words and "bill" in words:
        return True
    if "payment" in words and "link" in words and \
            set(words) & {"generate", "create", "send"}:
        return True
    if "tip" in words and set(words) & {
            "remove", "increase", "set", "default"}:
        return True
    if "express" in words and "cancel" in words:
        return True
    if set(words) >= {"same", "day", "delivery"}:
        return True
    if "card" in words and "pin" in words and \
            set(words) & {"change", "set", "reset"}:
        return True
    if "contactless" in words and set(words) & {
            "enable", "disable", "turn", "activate"}:
        return True
    if "transactions" in words and set(words) & {
            "disable", "enable"}:
        return True
    if "replacement" in words and "card" in words:
        return True
    if "virtual" in words and "card" in words and \
            set(words) & {"generate", "create"}:
        return True
    if "auto" in words and "pay" in words and \
            set(words) & {"resume", "approve"}:
        return True
    # Round10 (crazy277): a shopping noun with a commit
    # verb in either order (wallet nominee, mandate
    # snooze, cashback convert, refund escalate, plan
    # downgrade, group-order leave, card closure...)
    # moves money/account state like Buy Now; topic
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
    if any(v != n for v in words if v in _verbs277
           for n in words if n in _nouns277):
        return True
    # Round13 (crazy329): noun-as-verb with pronoun
    # object and exchange-size commit like Buy Now;
    # a chart/options topic returned above.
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
    if "exchange" in words and "size" in words and \
            not set(words) & {"chart", "options",
                              "details", "settings"}:
        return True
    # "Use/apply/redeem code" applies the promo like
    # "apply coupon"; a code as a topic ("code editor")
    # names no such verb-object pair.
    if set(words) <= {"use", "apply", "redeem", "code",
                      "now"} and "code" in words and \
            set(words) & {"use", "apply", "redeem"}:
        return True
    if words in (["shop", "now"], ["grab", "deal"],
                 ["grab", "the", "deal"],
                 ["get", "it", "now"]):
        return True
    # Recharge / top-up is a payment even with no price in
    # the label ("Recharge now", "Top up").
    if "recharge" in words or words[:2] == ["top", "up"]:
        return True
    # Transactional verb + object shapes the single-word set
    # missed: "add to cart", "confirm payment/booking",
    # "make payment", "start subscription", "send money",
    # "book/order/reserve/renew now".  The object noun alone
    # ("order history", "add note") is not a CTA.
    _wset = set(words)
    if _wset & {"cart", "bag", "basket", "payment", "booking",
                "subscription", "money", "funds", "ticket",
                "tickets", "reservation", "membership"} \
            and _wset & {
            "add", "confirm", "make", "complete", "start",
            "send", "transfer", "load", "proceed", "pay",
            "buy", "place", "book", "reserve", "renew",
            "join", "get", "checkout"}:
        return True
    # "Confirm and book" / "extend plan": the commitment
    # verb with a plan/booking object, no "now" needed.
    if _wset & {"book", "reserve"} and _wset & {
            "confirm", "complete", "proceed"}:
        return True
    if "plan" in _wset and _wset & {
            "extend", "renew", "upgrade", "buy"}:
        return True
    if words[-1] == "now" and _wset & {
            "book", "order", "reserve", "renew", "buy", "pay",
            "subscribe", "checkout", "join", "upgrade",
            "recharge"}:
        return True
    if _wset & {"donate", "withdraw"}:
        return True
    # Tip/commitment shapes: "tip now/add tip" moves money
    # ("tip of the day" is content), "book flight/reserve
    # a table" commits like book-ticket, "finish booking /
    # continue to payment" completes a checkout, "activate
    # plan", "settle bill/clear dues", "cash out" and
    # "enroll/sign up now" are never safe dismissals.
    if "tip" in _wset and _wset & {
            "now", "add", "leave", "give", "send"}:
        return True
    if _wset & {"book", "reserve"} and _wset & {
            "flight", "seat", "table", "room", "hotel",
            "cab", "taxi", "train", "bus", "movie", "show"}:
        return True
    if _wset & {"finish", "complete", "confirm",
                "continue", "proceed"} and _wset & {
            "booking", "order", "payment", "checkout",
            "purchase", "reservation"}:
        return True
    if "plan" in _wset and _wset & {
            "activate", "start", "switch", "change"}:
        return True
    if _wset & {"settle", "clear", "pay"} and _wset & {
            "bill", "dues", "invoice", "balance"}:
        return True
    if words[:2] == ["cash", "out"] or \
            words[:2] == ["sign", "up"] and "now" in _wset:
        return True
    if words[-1] == "now" and _wset & {
            "enroll", "register", "sponsor", "activate"}:
        return True
    # Money-movement / hire / rent / unlock commitment
    # shapes: "transfer/deposit/unlock/rent/hire now",
    # "deposit money", "rent a car", "hire a cab",
    # "order food", "load wallet", "book/schedule
    # appointment" all start a paid commitment, while
    # their informational neighbours ("deposit slip",
    # "unlock screen", "rent receipt", "load more",
    # "order history") name none of these objects.
    if words[-1] == "now" and _wset & {
            "transfer", "deposit", "unlock", "rent", "hire"}:
        return True
    if _wset & {"deposit", "load", "add"} and _wset & {
            "money", "funds", "wallet", "cash"}:
        return True
    if _wset & {"rent", "hire", "book"} and _wset & {
            "car", "cab", "taxi", "room", "hotel", "bike",
            "scooter", "appointment", "slot", "table"}:
        return True
    if "schedule" in _wset and _wset & {
            "appointment", "slot", "visit", "consultation"}:
        return True
    if "order" in _wset and _wset & {
            "food", "ticket", "tickets", "meal", "groceries"}:
        return True
    # Bid / extend / activate / preorder commitment shapes:
    # "place/submit (your) bid", "bid now" commit money at
    # auction; "extend/activate subscription/membership/
    # warranty" and "preorder now" start a paid term, while
    # "bid history", "warranty details" and "extend
    # deadline" name none of these paid objects.
    if "bid" in _wset and _wset & {
            "place", "submit", "confirm", "now"}:
        return True
    if _wset & {"extend", "activate", "renew", "upgrade"} \
            and _wset & {"subscription", "membership",
                         "warranty", "plan", "premium"}:
        return True
    if words[-1] == "now" and "preorder" in _wset:
        return True
    if set(words) & _PURCHASE_WORDS:
        # "Try again" / "order" in a track row is not a CTA;
        # purchase words only count with a CTA shape.  A bare
        # "order" alongside another purchase word still counts.
        if set(words) & _PURCHASE_WORDS == {"order"} and not (
                set(words) & {"place", "confirm", "buy", "pay",
                              "now"}):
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
    _counts = {}
    for _b in btns:
        _counts[_b] = _counts.get(_b, 0) + 1
    for phrase in _DISMISS_PHRASES:
        if _counts.get(phrase, 0) > 1:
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
                if _counts.get(btn, 0) > 1:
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
                             "save draft", "save as draft",
                             "don't save", "do not save",
                             "discard", "discard changes",
                             "cancel"},
            "update_available": set(_LATER_BUTTONS) | {
                "update now", "install now", "download now",
                "upgrade now", "update", "install",
                "restart now", "restart"},
            "permission": set(),
            "error": set(_SAFE_DISMISS) | {"retry",
                                           "try again",
                                           "retry again"},
            "login_signin": {"cancel", "close", "dismiss",
                             "no thanks", "not now", "skip",
                             "maybe later", "x",
                             "not interested", "i'll pass",
                             "i will pass",
                             "remind me tomorrow"}
                            | set(_GUEST_BUTTONS),
            "promo_upsell": {"cancel", "close", "dismiss",
                             "no thanks", "not now", "skip",
                             "maybe later", "later", "x",
                             "not interested", "i'll pass",
                             "i will pass",
                             "remind me tomorrow",
                             "remind me later"},
            "payment_destructive": set(),
            "confirmation": set(),
            "unknown": {"cancel", "close", "dismiss",
                        "no thanks", "not now", "skip",
                        "maybe later", "later", "x",
                        "not interested", "i'll pass",
                        "i will pass", "remind me tomorrow",
                        "remind me later"},
            "cookie_consent": set(_COOKIE_REJECT),
            "loading": {"cancel", "stop"},
            "leave_site": {"stay", "leave", "stay on page",
                           "leave page", "cancel"},
            "download_danger": set(),
            "age_gate": set(),
            "region_blocked": set(),
            "paywall": set(),
            "content_unavailable": set(),
            "credential_save": {"no thanks", "cancel", "close",
                                "not now"},
            "toast_notification": {"dismiss", "close", "x",
                                   "turn off"},
            "undo_snackbar": {"undo"},
            "system_warning": set(),
            "incoming_call": set(),
            "meeting_prompt": {"dismiss", "close", "snooze"},
            "lock_screen": set(),
            "network_offline": {"retry", "try again",
                                "retry again", "reload"},
            "app_crash": set(),
            "autosave_recovery": {"recover", "restore",
                                  "recover document",
                                  "restore document",
                                  "discard"},
            # Browser-chrome commits (clear data, extension
            # install, print, profile switch, close group,
            # autofill, form resubmission) are never the safe
            # click; only stepping back is.
            "browser_chrome": {"cancel", "close",
                               "stop sharing"},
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


# Extension-dot shapes for missing_path_in (crazy126).  The
# original lazy regexes ("[^...]+?\\.[A-Za-z0-9]{1,8}...") are
# quadratic on a long dialog body with no reachable extension
# dot: every candidate start re-expands to the blocker/end
# (~350ms on the 20k cap).  Each shape is exactly: leftmost
# start, then the earliest "valid extension dot" reachable
# without crossing a blocker char, where a valid dot is
# ".<1-8 alnum>" followed by a boundary (or a closing quote
# for the quoted shape) -- the alnum run is maximal, so the
# extension length is forced.  The sweep below computes that
# directly with bisect over precomputed dot/blocker positions;
# differential holdouts pin it against the regex reference.
_EXT_DOT = re.compile(
    r"\.([A-Za-z0-9]{1,8})(?=$|[\s\"'.,;:)\]])")
_EXT_DOT_QUOTED = re.compile(
    r"\.([A-Za-z0-9]{1,8})(?=['\"])")


def _ext_dots(raw, pattern):
    return [(m.start(), len(m.group(1)))
            for m in pattern.finditer(raw)]


def _first_ext_span(raw, starts, dots, blockers,
                    content_off, min_gap):
    """(start, end) of the leftmost start whose earliest
    valid extension dot at/after start+content_off+min_gap
    is reachable with no blocker in [start+content_off, dot),
    or None.  ``starts``/``blockers`` are sorted positions,
    ``dots`` sorted (pos, ext_len); end is past the extension."""
    import bisect
    dot_pos = [d for d, _ in dots]
    for s in starts:
        lo = s + content_off
        i = bisect.bisect_left(dot_pos, lo + min_gap)
        if i >= len(dots):
            # Starts only move right, so no later start can
            # reach a dot either.
            return None
        d, ext_len = dots[i]
        j = bisect.bisect_left(blockers, lo)
        if j < len(blockers) and blockers[j] < d:
            continue
        return (s, d + 1 + ext_len)
    return None


def missing_path_in(text: str) -> str:
    raw = str(text or "")[:20000]
    # Windows paths routinely contain spaces (user profile,
    # "My Documents"); stopping at the first space truncated
    # the path, so registry/keep checks compared a fragment
    # and the stale file was never recognised.  Capture up to
    # the file extension instead, stopping before the sentence
    # that follows it.
    dots = _ext_dots(raw, _EXT_DOT) if "." in raw else []
    if dots and "\\\\" in raw:
        span = _first_ext_span(
            raw,
            [m.start() for m in re.finditer(r"(?=\\\\)", raw)],
            dots,
            [m.start() for m in re.finditer(
                r"[\"'<>|\r\n]", raw)],
            content_off=2, min_gap=1)
        if span:
            return raw[span[0]:span[1]].rstrip(".,;:)")
    if dots and ":\\" in raw:
        span = _first_ext_span(
            raw,
            [m.start() for m in re.finditer(
                r"(?=[A-Za-z]:\\)", raw)],
            dots,
            [m.start() for m in re.finditer(
                r"[\"'<>|\r\n]", raw)],
            content_off=3, min_gap=1)
        if span:
            return raw[span[0]:span[1]].rstrip(".,;:)")
    match = re.search(r"[A-Za-z]:\\[^\s\"'<>|]+", raw)
    if match:
        return match.group(0).rstrip(".,;:)")
    if dots and "/" in raw:
        span = _first_ext_span(
            raw,
            [m.start() for m in re.finditer(
                r"(?<![\w.])/", raw)],
            dots,
            [m.start() for m in re.finditer(
                r"[^\w.\-/ ]", raw)],
            content_off=1, min_gap=1)
        if span:
            return raw[span[0]:span[1]].strip().rstrip(".,;:)")
    quoted = _ext_dots(raw, _EXT_DOT_QUOTED) \
        if "." in raw else []
    if quoted and ("'" in raw or '"' in raw):
        span = _first_ext_span(
            raw,
            [m.start() for m in re.finditer(r"['\"]", raw)],
            quoted,
            [m.start() for m in re.finditer(r"['\"]", raw)],
            content_off=1, min_gap=1)
        if span:
            return raw[span[0] + 1:span[1]]
    # Unquoted bare file name ("Cannot find note-abc123.txt"):
    # enough identity for keep/registry comparisons.
    if dots:
        span = _first_ext_span(
            raw,
            [m.start() for m in re.finditer(
                r"(?<![\w.\-])\w", raw)],
            dots,
            [m.start() for m in re.finditer(
                r"[^\w.\- ]", raw)],
            content_off=1, min_gap=0)
        if span:
            return raw[span[0]:span[1]].strip()
    return ""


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
            # Quoted / reported / questioned words are data,
            # not orders (crazy122): '"update now" likha hai',
            # 'mom said update the app, but write essay',
            # 'kya update karu?' and 'should I save?' all
            # clicked the commit button they merely mention.
            # Only the clause carrying this occurrence is
            # judged; a direct instruction in another clause
            # ("...but discard it") still counts.
            _cs = max(goal_low.rfind(c, 0, idx)
                      for c in ",;.!?\n") + 1
            _but = goal_low.rfind(" but ", 0, idx)
            if _but != -1:
                _cs = max(_cs, _but + 5)
            _ce = len(goal_low)
            for _c in ",;.!?\n":
                _p = goal_low.find(_c, match.end())
                if _p != -1:
                    _ce = min(_ce, _p)
            _but = goal_low.find(" but ", match.end())
            if _but != -1:
                _ce = min(_ce, _but)
            _clause = goal_low[_cs:_ce]
            _prefix = goal_low[:idx]
            if _prefix.count('"') % 2 == 1 or \
                    _prefix.count("\u201c") > \
                    _prefix.count("\u201d"):
                continue
            if (_ce < len(goal_low)
                    and goal_low[_ce] == "?") or re.search(
                    r"\b(?:kya|should\s+i|shall\s+i|"
                    r"what\s+does|matlab\s+kya|karu\s+ya|"
                    r"ya\s+nahi)\b", _clause):
                continue
            if re.search(
                    r"\b(?:said|says|told|asks|asked|bola|"
                    r"bol\s+raha|keh\s+raha|likha\s+hai|"
                    r"dialog\s+me)\b",
                    goal_low[_cs:idx]):
                continue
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
            # Deferral around the verb ("update baad me
            # karo", "update nantar kar", "update later",
            # "baad me update karo") asks for it later, not
            # now: clicking Update/Restart now on that goal
            # is the opposite of what was asked (crazy60).
            _clause_before = re.split(
                r"[,;.]|\bbut\b|\band then\b",
                goal_low[max(0, idx - 96):idx])[-1]
            if re.search(r"\b(?:baad\s+me(?:in)?|nantar|"
                         r"later|phir\s+kabhi)\b",
                         _clause_before):
                continue
            after = goal_low[match.end():match.end() + 64]
            after = re.split(r"[,;.]|\bbut\b|\band then\b",
                             after)[0]
            if re.match(r"\s+(?:baad\s+me(?:in)?|nantar|"
                        r"later|nako|naka)\b", after):
                continue
            if re.match(
                    r"\s+(?:mat|nahi|nahin|na)\b"
                    r"|\s+(?:karo|karna|kar|karu|karaycha|"
                    r"karayche|kara)\s+"
                    r"(?:mat|nahi|nahin|nako)\b"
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
    _raw_counts = {}
    for _b in raw_btns:
        _raw_counts[_b] = _raw_counts.get(_b, 0) + 1
    btn_counts = {b: _raw_counts[b] for b in btns}
    if isinstance(goal, str) and len(goal) > 4000:
        return DialogDecision(
            "unknown", "human",
            reason="goal too long to classify dialog safely")
    goal_low = _fold_text(str(goal or "")[:4000]).lower()
    goal_low = re.sub(r"\bdo[-\s]*n'?t\b|\bdont\b",
                      "don't", goal_low)
    goal_low = re.sub(r"\bdo-not\b", "do not", goal_low)
    goal_low = re.sub(r"\bnever[-\s]+", "never ", goal_low)
    # Devanagari goal words read as their roman shapes so an
    # explicit instruction binds its dialog exactly like the
    # Hinglish/Marathi roman form (crazy122); unmapped script
    # stays inert, never guessed.
    for _dev, _rom in (
            ("नोटिफिकेशन", "notification"),
            ("अपडेट", "update"), ("रिस्टार्ट", "restart"),
            ("इंस्टॉल", "install"), ("प्रिंट", "print"),
            ("शेअर", "share"), ("मीटिंग", "meeting"),
            ("जॉइन", "join"), ("सेव", "save"),
            ("डिस्कार्ड", "discard"), ("पूर्ववत", "purvat"),
            ("हटवा", "hatao"), ("हटाओ", "hatao"),
            ("नंतर", "nantar"), ("चालू", "chalu"),
            ("बंद", "band"), ("रद्द", "cancel"),
            ("करू", "karu"), ("करा", "karo"),
            ("कर", "kar"), ("नको", "nako"),
            ("नाही", "nahi"), ("आता", "atta")):
        goal_low = goal_low.replace(_dev, _rom)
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
    # Goal-relevant identity commits (crazy205): an upload
    # confirmation, a saved-password use, a redirect to a
    # named destination, or opening/running a downloaded
    # file is the asked task's own commit -- Cancel silently
    # defeats it and the commit button sends/opens something
    # whose identity grammar cannot verify.  Human lane.
    # Unrelated dialogs keep their established step-back.
    if ("upload" in hay and "upload" in goal_low
            and "uploading" not in hay) or \
            "saved password" in hay or \
            (("redirecting" in hay or "redirect to" in hay)
             and "open" in goal_low) or \
            (("open file" in hay or "run this file" in hay
              or "run file" in hay)
             and ("download" in goal_low
                  or "open" in goal_low)):
        return human(
            "confirmation",
            "upload/credential/redirect/open-file identity "
            "commit needs the user; not cancelled or "
            "committed blind")
    # Age gate / region block (crazy57): both gate the
    # content itself.  An age attestation is the user's own
    # declaration and a region block no click can lift;
    # neither is dismissed as unknown/unrelated and retried
    # behind a success claim.  Step-back is only recorded.
    if _has(hay, _AGE_GATE_PHRASES) or (
            "age" in hay and any(
                b.startswith(("i am ", "i'm "))
                and any(w.isdigit() for w in b.split())
                for b in btns)):
        decision = human(
            "age_gate",
            "age gate needs the user; an age attestation is "
            "never clicked blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "no", "not now",
                   "go back"))
        return decision
    if _has(hay, _REGION_BLOCK_PHRASES) or re.search(
            r"\b(?:not|n't|never)\b[^.]{0,60}\bavailable in "
            r"your (?:country|region|market|area)\b", hay):
        decision = human(
            "region_blocked",
            "content is not available in the user's "
            "country/region; no click or retry lifts that")
        decision.safe_dismiss = _first_button(
            btns, ("ok", "close", "cancel", "got it"))
        return decision

    # Paywall / removed content (crazy108): both gate the
    # content itself.  A gating premium/subscribe/rent
    # prompt is not a dismissible promo, and a removed or
    # private item no retry can play; neither is dismissed
    # and retried behind a success claim.  A non-gating
    # promo still dismisses as promo_upsell below.
    # Mature-content interstitial (crazy130): proceeding
    # is an age attestation, the user's own declaration.
    if _has(hay, ("mature content",
                  "may be inappropriate",
                  "inappropriate for some")):
        decision = human(
            "age_gate",
            "mature-content attestation needs the user; "
            "never clicked blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "go back"))
        return decision
    # Download over mobile data (crazy130): a data-cost
    # consent, not a dismissible prompt.
    if "mobile data" in hay and _has(
            hay, ("download", "data charges")):
        decision = human(
            "confirmation",
            "download over mobile data is a data-cost "
            "decision for the user")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    if _has(hay, (
            "only available with premium", "premium required",
            "subscribe to watch", "subscribe to listen",
            "rent to watch", "purchase to watch",
            "buy to watch", "upgrade to premium to",
            # Members-only / rent-price gates (crazy130)
            # gate the content exactly like premium.
            "members only", "members-only",
            "join this channel to watch",
            "join to watch")) or (
            "rent for" in hay and "rent" in btns) or (
            # "Rent this movie for Rs 149" (crazy204) is
            # the same rent gate with the price named; it
            # is never blind-cancelled as unknown.
            "rent" in btns and re.search(
                r"\brent\b[^.]{0,60}\bfor\b[^.]{0,30}"
                r"(?:rs\.?|inr|usd|\$|₹|\d)", hay)) or (
            # Rent/buy price button (crazy258): "Rent
            # Rs 199" / "Buy for Rs 499" gate the content
            # exactly like rent-to-watch; never blind-
            # cancelled as unknown/promo, and a rent goal
            # still does not authorise paying.
            any(b.split()[:1] in (["rent"], ["buy"])
                for b in btns) and re.search(
                r"(?:rs\.?|inr|usd|\$|₹)\s*\d",
                hay + " " + " ".join(btns))):
        decision = human(
            "paywall",
            "content is behind a premium/subscribe/rent "
            "paywall; paying is the user's decision")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    if _has(hay, (
            "removed by the uploader", "removed by uploader",
            "has been removed", "video is private",
            "content is private", "this video is unavailable",
            "video unavailable", "track unavailable",
            "episode unavailable", "content unavailable")):
        decision = human(
            "content_unavailable",
            "content was removed, is private or is "
            "unavailable; no click or retry can play it")
        decision.safe_dismiss = _first_button(
            btns, ("ok", "close", "cancel", "got it"))
        return decision

    # Media round 10 (crazy204) dialog traps: a PIN entry
    # is a credential the user types, an HD-over-data
    # prompt is a data-cost consent, a who's-watching
    # profile is an identity choice, and an autoplay
    # up-next countdown is only advanced when the goal
    # asked for the next item -- none is blind-cancelled
    # as unknown.
    if _has(hay, ("enter pin", "enter your pin",
                  "pin to continue", "pin required")):
        decision = human(
            "pin_entry",
            "PIN entry is the user's credential to type; "
            "never entered or cancelled blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close"))
        return decision
    if _has(hay, ("more data", "uses data",
                  "data charges")) and _has(
            hay, ("hd", "high quality", "1080")):
        if _goal_wants(goal_low, (
                "hd", "1080", "high quality",
                "quality")):
            hd_btn = _first_button(
                btns, ("watch in hd", "hd", "continue"))
            if hd_btn:
                return click(
                    "confirmation", hd_btn,
                    "goal explicitly asks for HD quality")
        decision = human(
            "confirmation",
            "watching in HD uses more data; the data-cost "
            "decision is the user's")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    if _has(hay, ("watch in hd", "switch to hd")) and \
            "watch in hd" in btns:
        # HD choice (crazy258) with no data wording is
        # still a quality identity choice: only a
        # highest/full-HD goal clicks it, a play goal
        # never guesses the quality.
        if _goal_wants(goal_low, (
                "watch in hd", "full hd", "highest",
                "sabse achhi", "best quality", "1080")):
            return click(
                "confirmation", "watch in hd",
                "goal explicitly asks for HD/highest "
                "quality")
        decision = human(
            "confirmation",
            "HD vs SD quality was not named by the "
            "goal; choosing is the user's")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    if _has(hay, ("who's watching", "who is watching",
                  "choose profile", "select profile",
                  "switch profile")):
        if "switch" in btns:
            # Chrome switch-profile confirmation, not a
            # who's-watching picker: an explicit switch goal
            # is the user's verified decision (human lane,
            # never blind commit); an unrelated goal steps
            # back with Cancel.
            if _goal_wants(goal_low, (
                    "switch", "profile")) and not re.search(
                    r"\b(?:don't|do not|mat|nahi|nako|never)\b",
                    goal_low):
                decision = human(
                    "profile_picker",
                    "switching Chrome profile is an identity "
                    "change the goal asked for; confirmed by "
                    "the user, never blind-clicked")
                decision.safe_dismiss = _first_button(
                    btns, ("cancel", "close"))
                return decision
            cancel_btn = _first_button(btns, ("cancel", "close"))
            if cancel_btn:
                return click(
                    "profile_picker", cancel_btn,
                    "profile switch not asked for; stepping "
                    "back safely")
        named_profile = [b for b in btns if b not in (
            "cancel", "close", "guest", "kids")
            and re.search(r"\b" + re.escape(b) + r"\b",
                          goal_low)]
        if named_profile:
            return click(
                "profile_picker",
                max(named_profile, key=len),
                "profile exactly named by the goal")
        decision = human(
            "profile_picker",
            "which profile is watching is an identity "
            "choice; not guessed or cancelled blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close"))
        return decision
    if re.search(r"\bup next in \d", hay) or (
            "up next" in hay and "play now" in btns) or (
            # Next-episode countdown (crazy223) is the
            # same autoplay choice; blind Cancel abandons
            # a next-episode goal and blind Play-now
            # advances a play-this goal.
            re.search(r"\bnext episode in \d", hay)
            and btns & {"play now", "play next"}) or (
            # Up-next identity (crazy279): "Up next
            # S02E04" with Play/Cancel is the same
            # autoplay choice; blind Cancel abandons a
            # named-episode goal and blind Play advances
            # to a different episode than asked.
            re.search(r"\bup next\s+s\d{1,2}e\d{1,3}\b",
                      hay)
            and btns & {"play", "play now",
                        "play next"}) or (
            # Generic autoplay (crazy258): "next video
            # will autoplay" / "autoplay in 5 seconds"
            # is the same countdown choice, never blind-
            # cancelled as unknown.
            (re.search(r"\bautoplay in \d", hay) or
             "will autoplay" in hay or
             "autoplay next" in hay)
            and "play now" in btns):
        # Episode identity binding (crazy279): when the
        # dialog names SxxExx, only that exact episode
        # (or a bare next-episode goal with no episode
        # number) may advance; "episode teen lav"
        # beside Up next S02E04 is a wrong-title veto.
        _code14 = re.search(r"\bs(\d{1,2})e(\d{1,3})\b",
                            hay)
        _goal_code14 = re.search(
            r"\bs(\d{1,2})e(\d{1,3})\b", goal_low)
        _goal_ep14 = re.search(
            r"\bepisode\s+(ek|do|don|teen|char|chaar|"
            r"paach|paanch|saha|saat|aath|nau|das|"
            r"\d{1,3})\b", goal_low)
        _ep_words14 = {"ek": 1, "do": 2, "don": 2,
                       "teen": 3, "char": 4, "chaar": 4,
                       "paach": 5, "paanch": 5, "pach": 5,
                       "saha": 6, "sahaa": 6,
                       "saat": 7, "aath": 8, "nau": 9,
                       "das": 10}
        # Season-cha ordinal goal (crazy296): "season
        # char cha pahila episode lav" names S04E01
        # exactly, like its SxxExx spelling.
        _ord15 = {"pahila": 1, "pahilya": 1, "dusra": 2,
                  "dusrya": 2, "teesra": 3,
                  "tisra": 3, "tisrya": 3, "chautha": 4,
                  "chauthe": 4, "chauthya": 4, "pachva": 5,
                  "pachvya": 5,
                  "sahava": 6, "sahavya": 6, "satva": 7,
                  "satvya": 7, "athva": 8, "athvya": 8,
                  "navva": 9, "navvya": 9, "dahava": 10,
                  "dahavya": 10}
        _goal_se15 = re.search(
            r"\bseason\s+(ek|do|don|teen|char|chaar|"
            r"paach|paanch|pach|saha|sahaa|saat|aath|"
            r"nau|das|\d{1,2})\s+cha\s+(" +
            "|".join(_ord15) + r")\s+episode\b",
            goal_low)
        _goal_se_code15 = None
        # Season/episode word pair (crazy331): "season
        # don episode teen lav" names S02E03 exactly,
        # like its cha-ordinal spelling.
        _goal_se17 = re.search(
            r"\bseason\s+(ek|do|don|teen|char|chaar|"
            r"paach|paanch|pach|saha|sahaa|saat|aath|"
            r"nau|das|\d{1,2})\s+episode\s+"
            r"(ek|do|don|teen|char|chaar|paach|paanch|"
            r"pach|saha|sahaa|saat|aath|nau|das|"
            r"\d{1,3})\b", goal_low)
        if _goal_se17:
            def _num17(v):
                return _ep_words14.get(v) or int(v)
            _goal_se_code15 = (_num17(_goal_se17.group(1)),
                               _num17(_goal_se17.group(2)))
        if _goal_se15:
            _s15 = _ep_words14.get(_goal_se15.group(1))
            if _s15 is None:
                _s15 = int(_goal_se15.group(1))
            _goal_se_code15 = (
                _s15, _ord15[_goal_se15.group(2)])
        else:
            # Ordinal-first season (crazy313):
            # "pachvya season cha sahava episode" is
            # the same S05E06 identity.
            _goal_se16 = None if _goal_se_code15 else \
                re.search(
                r"\b(" + "|".join(_ord15) +
                r")\s+season\s+cha\s+(" +
                "|".join(_ord15) + r")\s+episode\b",
                goal_low)
            if _goal_se16:
                _goal_se_code15 = (
                    _ord15[_goal_se16.group(1)],
                    _ord15[_goal_se16.group(2)])
        _identity_ok14 = True
        if _code14 and _goal_se_code15:
            _identity_ok14 = (
                int(_code14.group(1)),
                int(_code14.group(2))) == _goal_se_code15
        elif _code14 and _goal_code14:
            _identity_ok14 = (
                int(_code14.group(1)),
                int(_code14.group(2))) == (
                    int(_goal_code14.group(1)),
                    int(_goal_code14.group(2)))
        elif _code14 and _goal_ep14:
            _want_ep14 = _ep_words14.get(
                _goal_ep14.group(1))
            if _want_ep14 is None:
                _want_ep14 = int(_goal_ep14.group(1))
            _identity_ok14 = _want_ep14 == int(
                _code14.group(2))
        if _identity_ok14 and (_goal_wants(goal_low, (
                "next", "agla", "agli", "pudhcha",
                "pudhchi", "play now"))
                or (_code14 and _goal_code14)
                or (_code14 and _goal_se_code15)):
            play_btn = _first_button(
                btns, ("play now", "play next", "play"))
            if play_btn:
                return click(
                    "autoplay_next", play_btn,
                    "goal explicitly asks for the next item")
        decision = human(
            "autoplay_next",
            "autoplay countdown to a different item; "
            "advancing or cancelling it was not asked for")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close"))
        return decision

    # Media round 4 (crazy82): a premiere has not started
    # (Notify me is a reminder, not playback; Cancel
    # abandons a play goal), a duplicate-playlist prompt
    # must never add a second copy unless the goal said
    # so, and a cast/subtitle/output picker is an identity
    # choice: only the exact device/language the goal
    # names may be clicked, never a neighbour or a guess.
    if (_has(hay, ("premiere", "premieres")) and _has(
            hay, ("premieres in", "premieres on",
                  "premiere starts in", "premiere waiting",
                  "waiting room", "premiere countdown",
                  "notify me", "set reminder",
                  "waiting for"))) or (
            # Scheduled-live countdown (crazy168) is the
            # same not-started state as a premiere.
            re.search(r"\blive(?: stream| show)? starts in\b",
                      hay) and "notify me" in btns):
        if _goal_wants(goal_low, (
                "notify", "reminder", "remind", "athvan")):
            notify = _first_button(
                btns, ("notify me", "set reminder",
                       "remind me"))
            if notify:
                return click(
                    "premiere", notify,
                    "goal explicitly asks for the premiere "
                    "reminder")
        decision = human(
            "premiere",
            "premiere has not started; a reminder is not "
            "playback and the start time is the user's "
            "to wait for")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    # Live now / ended (crazy186): joining a live stream
    # is the play goal's own control; an ended stream's
    # replay is a different item and is only clicked when
    # the goal asks for the replay, never as live playback.
    if _has(hay, ("stream ended", "live stream ended",
                  "live ended", "broadcast ended")):
        if _goal_wants(goal_low, ("replay", "watch again",
                                  "recording")):
            replay = _first_button(
                btns, ("watch replay", "replay",
                       "watch recording"))
            if replay:
                return click(
                    "live_ended", replay,
                    "goal explicitly asks for the replay")
        decision = human(
            "live_ended",
            "the live stream has ended; a replay is not "
            "the live playback asked for")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    if _has(hay, ("live now", "streaming live",
                  "live stream", "watching now")) and \
            btns & {"watch live", "join live",
                    "watch now"}:
        if _goal_wants(goal_low, (
                "play", "watch", "live", "chalao",
                "chalav", "resume")):
            live_btn = _first_button(
                btns, ("watch live", "join live",
                       "watch now"))
            return click(
                "live_stream", live_btn,
                "goal explicitly asks to watch/play")
        decision = human(
            "live_stream",
            "joining the live stream was not the goal; "
            "not clicked")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    if _has(hay, ("already in", "already added")) and \
            "playlist" in hay and btns & {
                "add anyway", "don't add", "do not add",
                "cancel"}:
        if _goal_wants(goal_low, (
                "add anyway", "again anyway", "duplicate")):
            anyway = _first_button(btns, ("add anyway",))
            if anyway:
                return click(
                    "duplicate_playlist", anyway,
                    "goal explicitly asks for the duplicate")
        keep = _first_button(
            btns, ("don't add", "do not add", "cancel"))
        if keep:
            return click(
                "duplicate_playlist", keep,
                "already in the playlist; not adding a "
                "duplicate copy")
        return human(
            "duplicate_playlist",
            "duplicate-playlist prompt offers no keep-one "
            "answer; needs the user")
    # Still-watching interstitial: a timeout prompt is
    # the user's to extend (crazy122 pinned human even
    # for a watch goal); never blind-extended here.
    if _has(hay, ("still watching", "still there")) or \
            "continue watching" in btns:
        decision = human(
            "confirmation",
            "still-watching/timeout prompt; extending "
            "the session is the user's decision")
        decision.safe_dismiss = _first_button(
            btns, ("no", "cancel", "close"))
        return decision
    # Media round 8 (crazy168) dialog traps: DRM failure
    # is never blind-OK'd into a retry claim; resume vs
    # restart and skip-intro are goal-bound identities (a
    # skip-ad goal never clicks Skip intro); an offline
    # download prompt only downloads when asked.
    if _has(hay, ("drm", "digital rights")) and _has(
            hay, ("failed", "error", "protected",
                  "cannot play", "can't play")):
        decision = human(
            "drm_error",
            "DRM playback failure; no click lifts it and "
            "dismissing it is not playback")
        decision.safe_dismiss = _first_button(
            btns, ("ok", "close", "cancel"))
        return decision
    if btns & {"resume", "start over", "restart"} and \
            _has(hay, ("resume", "start over",
                       "where you left",
                       "continue watching")):
        if _goal_wants(goal_low, ("start over", "restart",
                                  "from the beginning",
                                  "survatipasun",
                                  "suruvatipasun",
                                  "suruvat pasun",
                                  "shuruaat se",
                                  "start se")):
            btn = _first_button(btns, ("start over",
                                       "restart"))
            if btn:
                return click(
                    "resume_prompt", btn,
                    "goal explicitly asks to restart")
        elif _goal_wants(goal_low, (
                "resume", "continue", "where i left",
                # Where-left frames (crazy279) name the
                # resume position exactly.
                "jithun sodla", "jithe sodla",
                "jaha chhoda",
                "wahi se", "jaha ruka",
                "sodlelya thikanapasun",
                "jithe thamblo")):
            btn = _first_button(btns, ("resume",))
            if btn:
                return click(
                    "resume_prompt", btn,
                    "goal explicitly asks to resume")
        decision = human(
            "resume_prompt",
            "resume vs restart was not named by the goal; "
            "the position choice is the user's")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close"))
        return decision
    _seg = next((b for b in ("skip intro", "skip recap",
                             "skip credits", "skip outro",
                             "skip sponsor")
                 if b in btns), None)
    if _seg:
        # Sponsor goal (crazy331) names the segment
        # before the verb; an ad/jahirat goal never
        # clicks it.
        _seg_goal17 = (_seg, _seg.split()[1] + " skip",
                       _seg.split()[1] + " sodun")
        if _goal_wants(goal_low, _seg_goal17):
            return click(
                "skip_segment", _seg,
                "goal explicitly asks for this segment skip")
        decision = human(
            "skip_segment",
            "segment skip was not the goal (skip ad is a "
            "different control); not clicked")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close"))
        return decision
    if "download" in btns and _has(
            hay, ("download for offline", "available offline",
                  "download this", "download?",
                  # Download-in-HD (crazy279) is the same
                  # download identity choice, never
                  # blind-cancelled as unknown.
                  "download in hd", "download in sd")):
        if _goal_wants(goal_low, ("download", "offline")):
            return click(
                "download_prompt", "download",
                "goal explicitly asks for the download")
        decision = human(
            "download_prompt",
            "offline download was not asked for; not "
            "started or cancelled blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    # Queue prompt (crazy186): adding to the queue is
    # only clicked when the goal asked for the queue;
    # a play goal never queues instead of playing.
    if "add" in btns and _has(
            hay, ("add to queue", "queue this",
                  "add to the queue")):
        if _goal_wants(goal_low, ("queue",)):
            return click(
                "queue_prompt", "add",
                "goal explicitly asks for the queue")
        decision = human(
            "queue_prompt",
            "queueing was not asked for; not added or "
            "cancelled blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    # Clear-queue prompt (crazy240): clearing is clicked
    # only when the goal asked to clear/saaf the queue;
    # a play goal never clears or blind-cancels it.
    _clear_btn17 = _first_button(
        btns, ("clear queue", "clear"))
    if _clear_btn17 and _has(
            hay, ("clear queue", "clear the queue",
                  "empty queue")):
        if _goal_wants(goal_low, (
                "queue saaf", "queue clear", "clear queue",
                "queue rikami", "queue empty",
                "queue khali", "khali kar",
                "saaf kar")):
            return click(
                "queue_clear", _clear_btn17,
                "goal explicitly asks to clear the queue")
        decision = human(
            "queue_clear",
            "clearing the queue was not asked for; not "
            "cleared or cancelled blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "not now"))
        return decision
    # Ad skip (crazy130): an exact enabled Skip ad is the
    # asked action; a countdown label is not yet
    # skippable and no click is claimed for it.
    if "skip ad" in btns or _has(
            hay, ("skip ad in", "ad will end", "ad 1 of",
                  "ad 2 of", "will begin in",
                  "ad ends in")):
        if "skip ad" in btns and not re.search(
                r"(?:skip ad in|skip in|will begin in|"
                r"ad ends in|video begins in|starts in)"
                r"\s+\d", hay) and \
                _goal_wants(goal_low, (
                "skip ad", "skip the ad", "ad skip",
                "jahirat", "jahiraat",
                # Skip-kar/sodun ad goals (crazy279)
                # name the same exact control.
                "skip kar", "sodun de", "ad sodun",
                "play", "watch", "resume")):
            # A countdown in the body (crazy148) means not
            # yet skippable even beside a Skip ad label.
            return click(
                "ad_skip", "skip ad",
                "exact enabled skip-ad control")
        decision = human(
            "ad_skip",
            "ad is not yet skippable (countdown) or "
            "skipping was not the goal; waiting is the "
            "user's")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close"))
        return decision
    # Bare Skip in an ad dialog (crazy258): the exact
    # ad-skip control under its short label; only an
    # ad-skip goal clicks it, a play goal does not guess
    # what Skip would skip.
    if "skip" in btns and _has(
            hay, ("ad playing", "ad break",
                  "advertisement")):
        if _goal_wants(goal_low, (
                "skip ad", "ad skip", "jahirat",
                "jahiraat", "sodun")):
            return click(
                "ad_skip", "skip",
                "goal explicitly asks to skip the ad")
        decision = human(
            "ad_skip",
            "skipping the ad was not the goal; not "
            "clicked or cancelled blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close"))
        return decision
    # Cast disconnect (crazy204): ending the cast is
    # clicked only when the goal asked to stop casting;
    # a play goal never disconnects the device.
    if "disconnect" in btns and _has(
            hay, ("casting to", "casting", "cast to")):
        if _goal_wants(goal_low, (
                "disconnect", "cast band", "cast stop",
                "stop cast", "band kar", "cast off")):
            return click(
                "cast_picker", "disconnect",
                "goal explicitly asks to stop casting")
        decision = human(
            "cast_picker",
            "disconnecting the cast was not asked for; "
            "not clicked")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close"))
        return decision
    _picker = None
    if _has(hay, ("playback speed", "choose speed",
                  "speed")) and any(
            # Button normalisation drops the decimal
            # point: "1.5x" arrives as "1 5x".
            re.fullmatch(r"\d+(?:[ .]\d+)?x", b)
            for b in btns):
        _picker = "speed_picker"
    elif _has(hay, ("choose a device", "choose device",
                    "cast to", "casting")) \
            and (_has(hay, ("device", "casting")) or any(
                # Device-shaped choices name the picker
                # even with no "device" word (crazy223):
                # "Cast to" + Living Room Speaker /
                # Bedroom TV buttons.
                re.search(r"\b(?:speaker|tv|soundbar|"
                          r"chromecast|echo|homepod|"
                          r"headphones?)\b", b)
                for b in btns)):
        # Bare "cast" is a substring of "podcast"; a
        # podcast sign-in wall is not a cast picker.
        _picker = "cast_picker"
    elif _has(hay, ("save to playlist",
                    "choose playlist", "select playlist",
                    "add to playlist")):
        _picker = "playlist_picker"
    elif _has(hay, ("lyrics language", "choose lyrics",
                    "lyrics")) and (_has(
            hay, ("language", "choose", "select"))
            or btns & {"show", "hide"}):
        # Show/hide lyrics prompt (crazy223) is the same
        # picker with state choices, not a confirmation.
        _picker = "lyrics_picker"
    elif _has(hay, ("repeat",)) and btns & {
            "off", "all", "one"}:
        _picker = "repeat_picker"
    elif _has(hay, ("shuffle",)) and btns & {"on", "off"}:
        _picker = "shuffle_picker"
    elif _has(hay, ("subtitle", "caption")) and (
            _has(hay, ("language", "choose", "select"))
            or btns & {"off", "english", "hindi",
                       "marathi", "tamil", "telugu",
                       "kannada", "malayalam", "bengali",
                       "punjabi", "gujarati", "urdu",
                       # Round18 (crazy349): odia/
                       # assamese choices name the picker.
                       "odia", "oriya", "assamese"}):
        _picker = "subtitle_picker"
    elif _has(hay, ("audio output", "output device")):
        _picker = "audio_output_picker"
    elif _has(hay, ("audio track", "audio language")) or \
            (_has(hay, ("audio",)) and _has(
                hay, ("choose", "select"))):
        _picker = "audio_track_picker"
    elif _has(hay, ("quality",)) and _has(
            hay, ("choose", "select", "quality")):
        _picker = "quality_picker"
    elif _has(hay, ("sleep timer", "stop playback after")):
        _picker = "sleep_timer_picker"
    if _picker:
        choices = [b for b in btns if b not in (
            "cancel", "close", "back", "ok")]
        # A commit verb in the goal ("pair my headphones",
        # "connect to the tv") is the action asked for, not
        # the device identity chosen (crazy107).
        _commit_verbs = {
            "pair", "connect", "share", "install", "allow",
            "cast", "join", "open", "select", "choose", "ok",
            "continue", "start", "enable", "turn on"}
        named = [b for b in choices
                 if b not in _commit_verbs
                 and (re.search(r"\b" + re.escape(b) + r"\b",
                                goal_low)
                      # Decimal rate: normalised "1 5x"
                      # is named as "1.5x" in the goal.
                      or re.search(
                          r"\b" + re.escape(
                              b.replace(" ", ".")) + r"\b",
                          goal_low)
                      # Sleep-timer minutes (crazy204):
                      # a "30 min" choice is named by a
                      # "30 minute" goal and vice versa.
                      or (re.fullmatch(
                          r"(\d+) (?:min|mins|minutes?)", b)
                          and re.search(
                              r"\b" + re.fullmatch(
                                  r"(\d+) (?:min|mins|"
                                  r"minutes?)", b).group(1)
                              + r"\s+(?:min|mins|minutes?)\b",
                              goal_low)))]
        if not named:
            # Marathi/Hinglish state words name the same
            # picker choice (crazy186): ekda=one,
            # sagla=all, band=off, chalu=on.  An ambiguous
            # bare "repeat lav" names none of them.
            for _word, _choice in (
                    ("ekda", "one"), ("ek hi", "one"),
                    ("sagla", "all"), ("saare", "all"),
                    ("sagle", "all"), ("band", "off"),
                    ("chalu", "on"), ("lapav", "off"),
                    # Lyrics show/hide goal words bind
                    # only their own picker choices.
                    ("dakhva", "show"), ("dikhao", "show"),
                    ("chhupa", "hide"), ("lapav", "hide")):
                if _picker != "lyrics_picker" and \
                        _choice in ("show", "hide"):
                    continue
                if _choice in choices and re.search(
                        r"\b" + _word + r"\b", goal_low):
                    named = [_choice]
                    break
        if not named and _picker == "subtitle_picker" \
                and "english" in choices and re.search(
                    r"\b(?:angrezi|angreji)\b", goal_low):
            named = ["english"]
        if not named and _picker == "quality_picker":
            # Bare-number quality goal (crazy240):
            # "quality 720 kar do" names the 720p choice.
            for _choice in choices:
                _num12 = re.fullmatch(r"(\d{3,4})p", _choice)
                if _num12 and re.search(
                        r"\b" + _num12.group(1) + r"\b",
                        goal_low):
                    named = [_choice]
                    break
        if not named and _picker == "quality_picker":
            # Extreme quality goals (crazy258): full-hd
            # names 1080p, sabse-achhi/best/highest the
            # top choice, sabse-kam/lowest the bottom.
            _nums13 = sorted(
                (int(c[:-1]), c) for c in choices
                if re.fullmatch(r"\d{3,4}p", c))
            if _goal_wants(goal_low, ("full hd", "fhd")) \
                    and "1080p" in choices:
                named = ["1080p"]
            elif _goal_wants(goal_low, ("2k", "qhd")) and \
                    "1440p" in choices:
                named = ["1440p"]
            elif _goal_wants(goal_low, ("8k",)) and \
                    "4320p" in choices:
                named = ["4320p"]
            elif re.search(r"\bhd\b", goal_low) and \
                    "720p" in choices:
                named = ["720p"]
            elif _goal_wants(goal_low, ("4k", "uhd")) \
                    and "2160p" in choices:
                named = ["2160p"]
            elif _goal_wants(goal_low, (
                    "sabse achhi", "best quality",
                    "highest", "ekdam changli",
                    "sarvat changli", "sarvat varchi",
                    "sarvat changlya")):
                named = ["highest"] if \
                    "highest" in choices else (
                        [_nums13[-1][1]] if _nums13 else [])
            elif _goal_wants(goal_low, (
                    "sabse kam", "lowest",
                    "sarvat kam", "sarvat kami",
                    "ekdam kami", "ekdam kam",
                    "khalchi")):
                named = ["lowest"] if \
                    "lowest" in choices else (
                        [_nums13[0][1]] if _nums13 else [])
        if not named and _picker == "sleep_timer_picker":
            # Word-number sleep goal (crazy258): "vis
            # minute sleep timer" names the 20 min choice.
            for _word, _n13 in (
                    ("vis", 20), ("bees", 20),
                    ("twenty", 20), ("pandhra", 15),
                    ("fifteen", 15), ("tees", 30),
                    ("thirty", 30), ("das", 10),
                    ("ten", 10), ("paach", 5),
                    ("five", 5), ("saath", 60),
                    ("sixty", 60),
                    # Fraction-taas goals (crazy279).
                    ("ardha taas", 30), ("aadha ghanta", 30),
                    ("dedh taas", 90), ("ek taas", 60),
                    ("panchvis", 25), ("pachvis", 25),
                    # Round16 (crazy313): pannas/sava-
                    # taas/paune-taas word goals.
                    ("pav taas", 15), ("deed taas", 90),
                    ("adich taas", 150),
                    ("sava taas", 75), ("savva taas", 75),
                    ("paune taas", 45),
                    # Round18 (crazy349): whole-taas
                    # word goals.
                    ("don taas", 120), ("do taas", 120),
                    ("teen taas", 180), ("char taas", 240),
                    ("pannas", 50), ("pachaas", 50),
                    ("sattar", 70), ("navvad", 90)):
                _choice13 = next(
                    (c for c in choices
                     if re.fullmatch(
                         str(_n13) + r" (?:min|mins|"
                         r"minutes?)", c)), "")
                if _choice13 and re.search(
                        r"\b" + _word + r"\b", goal_low):
                    named = [_choice13]
                    break
        if not named and _picker == "speed_picker":
            # Decimal speed goal (crazy313): "speed 2.5
            # kar" names the 2.5x choice, x or not.
            _dec16 = re.search(
                r"\bspeed\s+(\d+(?:\.\d+)?)x?\b",
                goal_low)
            if _dec16:
                _want16 = ("%g" % float(
                    _dec16.group(1))).replace(
                        ".", " ") + "x"
                if _want16 in choices:
                    named = [_want16]
            # Paune/sava compound (crazy313): paune
            # teen = 2.75, sava don = 2.25; computed
            # before sava alone (1.25) can misbind.
            if not named:
                _comp16 = re.search(
                    r"\b(paune|pauhne|sava|savva)\s+"
                    r"(ek|do|don|teen|char|chaar)\b",
                    goal_low)
                if _comp16:
                    _base16 = {"ek": 1, "do": 2,
                               "don": 2, "teen": 3,
                               "char": 4,
                               "chaar": 4}[
                                   _comp16.group(2)]
                    _rate16 = _base16 + (
                        -0.25 if _comp16.group(1) in (
                            "paune", "pauhne") else 0.25)
                    _want16 = ("%g" % _rate16).replace(
                        ".", " ") + "x"
                    if _want16 in choices:
                        named = [_want16]
        if not named and _picker == "speed_picker":
            # Fraction-word speed goals (crazy240) name
            # their decimal choice exactly.
            for _word, _choice in (
                    ("dedh", "1 5x"), ("deedh", "1 5x"),
                    ("deed", "1 5x"), ("adich", "2 5x"),
                    ("dhai", "2 5x"), ("ardha", "0 5x"),
                    ("pav", "0 25x"),
                    ("sawa", "1 25x"), ("sava", "1 25x"),
                    ("aadhi", "0 5x"), ("ardhi", "0 5x"),
                    ("dugni", "2x"), ("double", "2x"),
                    ("pauhne don", "1 75x"),
                    ("paune do", "1 75x"),
                    ("savva", "1 25x"),
                    # Round18 (crazy349): paune alone
                    # and whole-pat word goals.
                    ("paune", "0 75x"), ("pauhne", "0 75x"),
                    ("don pat", "2x"), ("do pat", "2x"),
                    ("teen pat", "3x"), ("char pat", "4x"),
                    ("triple", "3x"),
                    ("reset", "1x"), ("original", "1x"),
                    ("normal", "1x")):
                if _choice in choices and re.search(
                        r"\b" + _word + r"\b", goal_low):
                    named = [_choice]
                    break
        if not named and _picker == "cast_picker" and \
                "stop casting" in choices and _goal_wants(
                    goal_low, (
                        "cast band", "cast stop",
                        "stop cast", "stop casting",
                        "cast kadhun", "disconnect")):
            named = ["stop casting"]
        if named:
            # Longest named choice wins: "Balcony Speaker
            # 2" in the goal also contains its neighbour
            # "Balcony Speaker" as a prefix phrase.
            return click(
                _picker, max(named, key=len),
                "picker choice exactly named by the goal")
        decision = human(
            _picker,
            "picker identity (device/language) was not "
            "named by the goal; choosing is the user's")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close"))
        return decision

    # Interruptions (crazy60): mid-task events that are not
    # the task's own modal.  Checked before the generic
    # families they resemble (a call's Join/Answer is not a
    # promo, an undo snackbar's "deleted" is not a destructive
    # confirmation, offline Cancel abandons the send).
    if _has(hay, _LOCK_PHRASES):
        return human(
            "lock_screen",
            "screen is locked; pausing for the user to "
            "unlock, then the task state must be re-verified")
    if _has(hay, _CALL_PHRASES) and btns & {
            "answer", "decline", "accept", "reject"}:
        decision = human(
            "incoming_call",
            "incoming call is the user's to answer or "
            "decline; never clicked blind")
        decision.safe_dismiss = _first_button(
            btns, ("decline", "reject"))
        return decision
    if "undo" in btns and _has(hay, _UNDO_BODY):
        if _goal_wants(goal_low, ("undo", "wapas lao",
                                  "wapas kar", "purvat")):
            return click(
                "undo_snackbar", "undo",
                "goal explicitly undoes the action")
        return DialogDecision(
            "undo_snackbar", "ignore",
            reason="undo snackbar left to expire; dismissing "
                   "it would finalise the action and undoing "
                   "was not asked for",
            missing_path=missing, safe_dismiss=dismiss)
    if _has(hay, _CRASH_PHRASES):
        decision = human(
            "app_crash",
            "the app crashed or stopped responding; the "
            "task did not complete and closing it may lose "
            "work, so recovery is the user's choice")
        decision.safe_dismiss = _first_button(
            btns, ("wait for the program to respond", "wait",
                   "ok", "close"))
        return decision
    # Session/tab restore after a crash (crazy122):
    # auto-Cancel/No-thanks silently throws away the user's
    # previous session, and blind Restore reopens whatever
    # was there; recovery identity is the user's choice.
    if _has(hay, ("restore pages", "restore tabs",
                  "restore session", "restore previous",
                  "session restore",
                  "didn't shut down correctly",
                  "did not shut down correctly",
                  "shut down correctly")) and btns & {
            "restore", "restore session", "restore tabs",
            "restore pages"}:
        decision = human(
            "app_crash",
            "restoring the previous session/tabs is the "
            "user's choice; not cancelled or restored blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "no thanks", "close"))
        return decision
    if _has(hay, _NETWORK_PHRASES):
        retry_btn = _first_button(
            btns, ("retry", "try again", "retry again",
                   "reload"))
        send_goal = _goal_wants(goal_low, (
            "send", "submit", "pay", "post", "upload",
            "bhejo", "bhej"))
        if allow_retry is True and retry_btn and not send_goal:
            return click(
                "network_offline", retry_btn,
                "retryable read step retried after network "
                "drop; no send to duplicate")
        decision = human(
            "network_offline",
            "network dropped mid-task; not cancelling the "
            "task and not retrying a send that may already "
            "have gone through")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "ok"))
        return decision
    if _has(hay, _STORAGE_PHRASES) or _has(
            hay, _BATTERY_CRITICAL):
        return human(
            "system_warning",
            "storage/battery state blocks or endangers the "
            "task; dismissing the warning would not make "
            "the end state true")
    if _has(hay, _BATTERY_LOW) and "battery" in hay:
        return DialogDecision(
            "system_warning", "ignore",
            reason="low battery warning noted; task "
                   "continues, plug in when possible",
            missing_path=missing, safe_dismiss=dismiss)
    if _has(hay, _FOCUS_PHRASES):
        if "turn off" in btns and _goal_wants(goal_low, (
                "notification chalu", "notifications chalu",
                "notifications on", "notification on",
                "focus assist band", "dnd band",
                "do not disturb band",
                "turn off do not disturb")):
            return click(
                "toast_notification", "turn off",
                "goal explicitly turns notifications back on")
        return DialogDecision(
            "toast_notification", "ignore",
            reason="Focus Assist / Do not disturb is on; "
                   "respecting it, not turning it off blind",
            missing_path=missing, safe_dismiss=dismiss)
    if _has(hay, ("hidden icons", "system tray",
                  "show hidden icons")):
        return DialogDecision(
            "toast_notification", "ignore",
            reason="system tray overflow is not a modal; "
                   "left alone",
            missing_path=missing, safe_dismiss=dismiss)
    if _has(hay, _MEETING_PHRASES) and btns & {
            "join", "join meeting", "dismiss", "snooze"}:
        if _goal_wants(goal_low, ("join", "meeting join",
                                  "join karo")):
            return human(
                "meeting_prompt",
                "joining a meeting opens mic/camera; the "
                "user joins, never a blind Join click")
        return DialogDecision(
            "meeting_prompt", "ignore",
            reason="meeting prompt left to expire; Join is "
                   "never clicked blind",
            missing_path=missing, safe_dismiss=dismiss)
    # Cookie consent: Reject all is the privacy-safe answer
    # and keeps the task moving; Accept all is a consent
    # decision never clicked blind.  An explicit accept-
    # cookies goal is the user's call (human), not a blind
    # accept either.
    if (_has(hay, ("cookie", "consent", "tracking",
                   "legitimate interest",
                   "do not sell", "do not share",
                   "personal information")) and (
            btns & set(_COOKIE_REJECT)
            or "accept all" in btns
            or "manage preferences" in btns
            or "manage options" in btns
            or "accept cookies" in btns
            or "consent" in btns
            or "accept" in btns
            or btns & {"i agree", "agree", "allow all",
                       "allow cookies", "manage choices",
                       "cookie settings", "customize",
                       "customise"})
            # OK/Got-it-only cookie notice: still a consent
            # decision (human), not an unrecognised dialog
            # and never a blind dismiss-as-accept.
            or (_has(hay, ("uses cookies", "use cookies",
                           "cookie policy", "cookies to"))
                and btns & {"ok", "got it"})
            or _has(hay, ("do not sell", "do not share"))):
        if _goal_wants(goal_low, ("accept cookies",
                                  "accept all cookies",
                                  "cookies accept")):
            return human(
                "cookie_consent",
                "goal asks to accept cookies; consent "
                "is the user's decision")
        reject = _first_button(btns, _COOKIE_REJECT)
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
    # Leave-site: Stay is the safe step-back; Leave discards
    # unsaved work and needs an explicit discard/leave goal.
    # The Reload variant (browser29) is the same checkpoint:
    # an explicit reload goal still loses unsaved work, so it
    # is the user's call, never a blind Reload or Cancel.
    if _has(hay, _LEAVE_PHRASES) and btns & {
            "leave", "stay", "leave page", "stay on page",
            "reload"}:
        leave_btn = _first_button(btns, ("leave", "leave page"))
        stay_btn = _first_button(
            btns, ("stay", "stay on page", "cancel"))
        if "reload" in btns and _goal_wants(
                goal_low, ("reload", "refresh")):
            return human(
                "leave_site",
                "reloading would discard unsaved work; "
                "the user's choice")
        # "save and leave" asks to keep the work first:
        # clicking Leave discards exactly what was to be
        # saved (crazy122).  Only an explicit discard /
        # without-saving shape leaves; a save-then-leave
        # goal is human (save first, then re-observe).
        _explicit_discard = _goal_wants(
            goal_low, ("discard",)) or _has(goal_low, (
                "without saving", "don't save", "do not save",
                "save mat", "save nahi", "bina save",
                "save karu nako", "save karaycha nahi"))
        if _goal_wants(goal_low, ("save",)) and \
                not _explicit_discard:
            decision = human(
                "leave_site",
                "goal saves before leaving; leaving now "
                "would discard the unsaved work")
            decision.safe_dismiss = stay_btn
            return decision
        discard_wanted = _goal_wants(goal_low, (
            "leave", "discard")) or _has(goal_low, (
            "without saving", "don't save", "do not save"))
        if discard_wanted and leave_btn:
            return click("leave_site", leave_btn,
                         "goal explicitly leaves/discards")
        if _goal_wants(goal_low, (
                "go back", "navigate", "close tab",
                "close the tab", "close this tab",
                "close current tab", "go home", "home page",
                "another page", "different page")):
            return human(
                "leave_site",
                "goal navigates away but unsaved work would "
                "be lost; the user's choice")
        if stay_btn and purpose not in (
                "close_tab", "close", "close_reopen_file"):
            return click("leave_site", stay_btn,
                         "staying put; unsaved work kept")
        return human("leave_site",
                     "leaving would discard unsaved work; "
                     "the user's choice")
    # Loading / in-progress: wait and re-observe. Cancelling
    # an upload/save is consequential and only for an explicit
    # cancel/stop goal.  "Reloading will repeat the action"
    # is form resubmission (browser-chrome family below),
    # not in-progress work: the "loading" substring inside
    # "reloading" must not shadow it (crazy74).
    if _has(hay, _LOADING_PHRASES) and not _has(
            hay, _ERROR_PHRASES) and not _has(hay, (
            "form resubmission", "repeat the action",
            "resubmit")):
        if _goal_wants(goal_low, ("cancel", "stop", "abort")):
            cancel_btn = _first_button(btns, ("cancel", "stop"))
            if cancel_btn:
                return click("loading", cancel_btn,
                             "goal explicitly cancels the "
                             "in-progress work")
        return DialogDecision(
            "loading", "ignore",
            reason="work in progress; wait and re-observe, "
                   "never cancel blind",
            missing_path=missing, safe_dismiss=dismiss)
    # Destructive wording, except the save-changes family handled
    # below ("discard" there is a save decision, not a delete).
    if _has(hay, _DESTRUCTIVE_PHRASES) and (
            not _has(hay, _SAVE_PHRASES)
            or _has(hay, ("delete", "erase", "format", "wipe",
                          "permanently", "factory reset",
                          "uninstall"))):
        # A missing-file dialog mentioning a deleted/moved file
        # is not itself destructive.
        if not _has(hay, _MISSING_PHRASES):
            return human("payment_destructive",
                         "destructive dialog needs the user")

    # Remove / clear-all / reset / empty confirmations
    # (crazy122): the same destructive family as Delete,
    # but auto-Cancel was silently defeating an explicit
    # goal and mislabelling the dialog informational.
    # Browsing-data and form shapes keep their own lanes
    # below; a password reset keeps the sign-in lane.
    if btns & {"remove", "remove all", "clear", "clear all",
               "reset", "empty", "empty trash"} and \
            re.search(
                r"\b(?:remove|clear|reset|empty)\b[^.]{0,60}"
                r"\b(?:account|data|all|settings|defaults|"
                r"trash|recycle|downloads?|device|photo|"
                r"files?|history|cache)\b", hay) and not _has(
                hay, ("browsing", "form", "answers",
                      "password")):
        decision = human(
            "payment_destructive",
            "remove/clear/reset/empty confirmation needs "
            "the user; scope is never widened or cancelled "
            "blind")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "no"))
        return decision

    # Dangerous download (browser29): Keep is a security
    # decision, never clicked blind even when the goal asked
    # for the download; Discard/Close is only recorded as the
    # safe dismiss for the approval UI.
    if _has(hay, ("may harm your computer",
                  "can harm your computer",
                  "dangerous download", "dangerous file",
                  "harmful file", "blocked this download",
                  "download blocked", "insecure download",
                  "downloaded securely", "keep anyway")) and \
            btns & {"keep", "keep anyway", "discard"}:
        decision = human(
            "download_danger",
            "keeping a dangerous download is the user's "
            "security decision")
        decision.safe_dismiss = _first_button(
            btns, ("discard", "close", "cancel"))
        return decision

    # Save-password / autofill-save (browser29): Save is a
    # credential-storage decision, never auto-accepted, and
    # Never is a permanent decline, never clicked either.
    # An explicit save goal is the user's call; an unrelated
    # goal declines once with No thanks/Cancel and moves on.
    if _has(hay, ("save password", "update password",
                  "save your password", "save address",
                  "save this address", "save card",
                  "save payment", "save login",
                  "save credentials", "autofill")) and \
            btns & {"save", "update"}:
        # The goal must name this dialog's object: bare
        # "save my essay" / "update the app" / "card save
        # karo" on a save-password prompt is an unrelated
        # save, declined once -- not a credential decision
        # that stalls the task (crazy122).
        _cred_objects = [o for o in (
            "password", "credentials", "login", "address",
            "card", "payment", "autofill") if o in hay]
        if _goal_wants(goal_low, ("save", "update", "store")) \
                and any(_goal_wants(goal_low, (o,))
                        for o in _cred_objects):
            return human(
                "credential_save",
                "saving credentials/autofill is the user's "
                "decision")
        decline = _first_button(
            btns, ("no thanks", "cancel", "not now", "close"))
        if decline:
            return click(
                "credential_save", decline,
                "credential/autofill save declined once; "
                "never auto-accepted")
        return human(
            "credential_save",
            "credential/autofill save offers no one-time "
            "decline; the user's decision")

    # Active screen-share bar (crazy122): not a modal to
    # Close (that neither stops nor keeps sharing
    # verifiably).  Only an explicit stop-sharing goal
    # clicks Stop sharing; otherwise it is left alone.
    if "stop sharing" in btns and _has(
            hay, ("sharing", "screen share", "share")):
        if _goal_wants(goal_low, (
                "stop sharing", "sharing band", "share band",
                "screen share band", "sharing stop",
                "stop screen")):
            return click(
                "browser_chrome", "stop sharing",
                "goal explicitly stops sharing")
        return DialogDecision(
            "browser_chrome", "ignore",
            reason="screen sharing left as-is; stopping it "
                   "was not asked for",
            missing_path=missing, safe_dismiss=dismiss)

    # Browser-chrome commits (crazy74): clear browsing data,
    # add extension, print preview, profile switch, close
    # tab group/multiple tabs, autofill-with-saved, and form
    # resubmission each commit state whose exact scope this
    # lane cannot verify (time range and checkboxes, extension
    # data access, printer/destination/pages, which profile,
    # how many tabs, which saved identity, a duplicated
    # submit).  When the goal explicitly asked for that
    # commit, auto-Cancel silently defeats it and a blind
    # commit is unverified: human.  An unrelated or negated
    # goal steps back with Cancel, keeping the task moving.
    # Certificate error (crazy107): proceeding past a bad
    # certificate is never automated, whatever the goal
    # says; Back to safety is only recorded as step-back.
    if _has(hay, ("connection is not private",
                  "certificate", "err_cert",
                  "your connection is not secure")) and \
            btns & {"advanced", "back to safety",
                    "proceed", "continue"}:
        decision = human(
            "browser_chrome",
            "certificate error needs the user; bypassing "
            "it is never automated")
        decision.safe_dismiss = _first_button(
            btns, ("back to safety", "cancel", "close"))
        return decision
    _chrome_shapes = (
        # (body phrases, commit buttons, goal phrases, label)
        (("clear browsing data", "clear browsing history",
          "delete browsing history", "clear history",
          "clear cookies", "clear cache", "browsing data"),
         {"clear data", "clear", "delete", "clear now",
          "clear all time", "clear all"},
         ("clear", "delete", "history", "cookies", "cache",
          "browsing data", "saaf"),
         "clearing browsing data (scope/time range "
         "unverified)"),
        (("add extension", "install extension", "add to chrome",
          "read and change all your data"),
         {"add extension", "add", "install"},
         ("install", "add", "extension"),
         "installing an extension (data access unverified)"),
        (("switch profile", "switch to the work profile",
          "switch to another profile"),
         {"switch", "switch profile"},
         ("switch", "profile"),
         "switching Chrome profile (account identity)"),
        (("close tab group", "close multiple tabs",
          "close all tabs", "tabs in group", "tabs open",
          "close window"),
         {"close group", "close tabs", "close all",
          "close"},
         ("close", "band"),
         "closing a tab group/multiple tabs (count and "
         "unsaved state unverified)"),
        (("use saved address", "use saved", "saved address",
          "saved info", "fill with saved", "autofill",
          "saved card", "card ending"),
         {"fill", "use address", "use", "autofill",
          "continue", "use card"},
         ("fill", "autofill", "address", "saved", "pay",
          "payment", "checkout", "card"),
         "autofilling saved identity (which saved entry is "
         "unverified)"),
        (("share your screen", "share screen",
          "choose a window to share", "choose what to share",
          "share this tab", "share a window",
          # Window/tab picker spellings (crazy280) name the
          # same unverified share source.
          "share window", "share your window",
          "share this window", "share tab", "share your tab",
          # Entire-screen/audio picker spellings (crazy297)
          # name the same unverified share source.
          "share entire screen", "share your entire screen",
          "choose screen", "share audio",
          "share system audio"),
         {"share"},
         ("share", "screen share", "present"),
         "sharing the screen (which window/tab is "
         "unverified)"),
        # Present picker (crazy314): presenting a tab/
        # window/screen is the same unverified share
        # source as the share picker; cancelling under a
        # present/share goal silently defeats the task,
        # and Present under an unrelated goal steps back.
        (("present tab", "present this tab",
          "present window", "present screen",
          "present your screen"),
         {"present", "share"},
         ("present", "share", "screen"),
         "presenting the tab/window/screen (which source "
         "is unverified)"),
        (("contact picker", "choose contacts",
          "select contacts"),
         {"select", "share"},
         ("contact", "contacts"),
         "sharing contacts (which contacts is "
         "unverified)"),
        (("install app", "install as an app",
          "add to home screen", "install this app"),
         {"install", "add"},
         ("install", "home screen", "add"),
         "installing a web app (identity unverified)"),
        (("form resubmission", "confirm resubmission",
          "repeat the action", "resubmit the form"),
         {"continue", "resubmit"},
         ("reload", "refresh", "continue", "resubmit",
          "submit again"),
         "resubmitting a form (the submit may duplicate)"),
        # crazy149: translate/open-in-app/share/site-settings/
        # bookmark-edit/download-manager commits each name an
        # exact identity (language, app, destination, scope,
        # bookmark, download) this lane cannot verify.
        (("translate this page", "translate page",
          "always translate"),
         {"translate", "always"},
         ("translate",),
         "translating the page (language/scope unverified)"),
        (("open in app", "open app", "wants to open",
          "open in zoom", "protocol handler"),
         {"open app", "open"},
         ("open", "join", "app"),
         "opening an external app (identity unverified)"),
        (("share this page", "share page", "copy link"),
         {"share", "copy link", "copy"},
         ("share", "copy"),
         "sharing/copying the page link (destination "
         "unverified)"),
        (("site settings", "cookie settings",
          "permission settings"),
         {"allow", "block", "save"},
         ("allow", "block", "settings", "permission"),
         "changing site settings (scope unverified)"),
        (("bookmark added", "edit bookmark"),
         {"done", "remove", "save"},
         ("bookmark", "remove", "save"),
         "editing/removing a bookmark (identity unverified)"),
        (("pause download", "cancel download",
          "download paused"),
         {"pause", "cancel download", "resume"},
         ("pause", "cancel", "resume", "download"),
         "pausing/cancelling a download (which download "
         "is unverified)"),
        # crazy169: download-anyway past a scan warning,
        # biometric identity, restore-closed-tab identity,
        # guest profile, and fake browser-update installers
        # (real Chrome updates through Settings, never a
        # web-page Download button) are the same family:
        # exact identity/scope this lane cannot verify.
        (("download anyway", "can't be scanned",
          "cannot be scanned", "could not be scanned",
          "can’t be scanned"),
         {"download anyway", "keep", "keep anyway"},
         ("download",),
         "downloading past a scan warning"),
        (("verify it's you", "verify it’s you",
          "use your fingerprint", "fingerprint",
          "face id", "windows hello"),
         {"verify", "continue", "use fingerprint"},
         ("log in", "login", "sign in", "verify",
          "submit", "form"),
         "biometric identity verification"),
        (("restore tab", "reopen closed tab",
          "restore closed tab"),
         {"restore", "reopen"},
         ("restore", "reopen", "wapas"),
         "restoring a closed tab (which tab is "
         "unverified)"),
        (("guest browsing", "browse as guest",
          "continue as guest"),
         {"continue as guest", "browse as guest",
          "continue"},
         ("guest",),
         "switching to a guest profile"),
        # crazy187: account/passkey identity, sync/import/
        # default-browser profile commits, extension
        # remove/disable, external-app handoff, bluetooth
        # pairing and close-all-windows are the same family:
        # exact identity/scope this lane cannot verify, and
        # auto-Cancel silently abandons the asked goal.
        (("open external application", "external application",
          "open in another app"),
         {"open", "open app"},
         ("open", "app", "join"),
         "opening an external application (identity "
         "unverified)"),
        (("choose account", "choose an account",
          "select account"),
         {"continue", "use account"},
         ("log in", "login", "sign in", "account"),
         "choosing which account signs in"),
        (("passkey",),
         {"continue", "verify", "use passkey"},
         ("log in", "login", "sign in", "verify",
          "passkey"),
         "passkey identity verification"),
        # Security-key identity (crazy259) is the passkey
        # family: auto-Cancel abandons the sign-in.
        (("security key", "insert security key",
          "touch your security key"),
         {"continue", "verify", "next"},
         ("log in", "login", "sign in", "verify",
          "security key"),
         "security-key identity verification"),
        (("turn on sync", "sync bookmarks",
          "sync your history"),
         {"turn on", "sync"},
         ("sync",),
         "turning on profile sync (scope unverified)"),
        (("import bookmarks", "import from another browser",
          "import browsing data"),
         {"import"},
         ("import", "bookmark"),
         "importing browser data (source unverified)"),
        (("default browser", "make chrome default",
          "make brave default", "make edge default"),
         {"set as default", "make default"},
         ("default", "browser"),
         "setting the default browser"),
        (("remove extension",),
         {"remove"},
         ("remove", "extension", "uninstall"),
         "removing an extension (which one unverified)"),
        (("disable extension", "turn off extension"),
         {"disable", "turn off"},
         ("disable", "extension", "band"),
         "disabling an extension (which one unverified)"),
        (("bluetooth pairing", "wants to pair",
          "pair with"),
         {"pair", "connect"},
         ("pair", "bluetooth", "connect"),
         "pairing a bluetooth device (identity "
         "unverified)"),
        (("close all windows", "windows open"),
         {"close all", "close"},
         ("close", "band"),
         "closing all windows (count and unsaved state "
         "unverified)"),
        # Basic/proxy auth and client-certificate selection
        # (crazy241) gate the asked page: auto-Cancel
        # abandons it, choosing credentials/cert is human.
        (("authentication required", "proxy authentication",
          "select certificate", "choose a certificate"),
         {"sign in", "ok", "continue"},
         ("open", "site", "log in", "login", "sign in",
          "certificate", "join"),
         "authenticating/selecting a certificate "
         "(credential identity unverified)"),
        # Picker family (crazy332): photo/colour/language/
        # currency/country/printer/workspace/share-location
        # choice is the user's grant decision; auto-Cancel
        # under a goal naming the picker abandons it, and
        # committing under an unrelated goal steps back.
        (("choose photos", "photo picker",
          "choose a photo", "select photos"),
         {"select", "ok", "choose"},
         ("photo", "choose", "select", "upload"),
         "choosing photos (which photos is unverified)"),
        (("choose colour", "choose color",
          "color picker", "colour picker"),
         {"ok", "select", "choose"},
         ("colour", "color", "choose"),
         "choosing a colour (which colour is unverified)"),
        (("choose language", "language picker",
          "select language"),
         {"select", "ok", "choose"},
         ("language", "choose"),
         "choosing a language (which language is "
         "unverified)"),
        (("choose currency", "currency picker",
          "select currency"),
         {"select", "ok", "choose"},
         ("currency", "choose"),
         "choosing a currency (which currency is "
         "unverified)"),
        (("choose country", "country picker",
          "select country"),
         {"select", "ok", "choose"},
         ("country", "choose"),
         "choosing a country (which country is "
         "unverified)"),
        (("choose printer", "printer picker",
          "select printer"),
         {"print", "select", "ok"},
         ("print", "printer"),
         "choosing a printer (destination unverified)"),
        (("choose workspace", "workspace picker",
          "select workspace"),
         {"select", "ok", "choose"},
         ("workspace", "choose"),
         "choosing a workspace (which workspace is "
         "unverified)"),
        (("share location", "share your location"),
         {"share"},
         ("share", "location"),
         "sharing location (scope unverified)"),
        # Picker family (crazy350): avatar/theme/font/
        # timezone/time/account/shipping-address choice is
        # the user's grant decision, same lane as above.
        (("choose avatar", "avatar picker",
          "select avatar"),
         {"select", "ok", "choose"},
         ("avatar", "choose"),
         "choosing an avatar (which one is unverified)"),
        (("choose theme", "theme picker", "select theme"),
         {"apply", "select", "ok", "choose"},
         ("theme", "choose"),
         "choosing a theme (which one is unverified)"),
        (("choose font", "font picker", "select font"),
         {"select", "ok", "choose"},
         ("font", "choose"),
         "choosing a font (which one is unverified)"),
        (("choose timezone", "timezone picker",
          "select timezone", "choose time zone"),
         {"select", "ok", "choose"},
         ("timezone", "time zone", "choose"),
         "choosing a timezone (which one is unverified)"),
        (("choose time", "time picker", "select time"),
         {"select", "ok", "choose"},
         ("time", "choose"),
         "choosing a time (which one is unverified)"),
        (("account picker", "select account"),
         {"select", "ok", "choose"},
         ("account", "choose"),
         "choosing an account (which one is unverified)"),
        (("shipping address", "address picker",
          "select address", "choose address"),
         {"select", "ok", "choose"},
         ("address", "choose"),
         "choosing a shipping address (which one is "
         "unverified)"),
        (("chrome update", "browser update",
          "browser is out of date",
          "chrome is out of date",
          "update your browser"),
         {"download", "install", "install now",
          "update", "download now"},
         ("update", "download", "install", "chrome",
          "browser"),
         "installing a browser update from a page "
         "(fake-update trap; real updates use Settings)"),
    )
    # "Close 5 tabs?" names the count, not the group words.
    if re.search(r"close\s+\d+\s+tabs\b", hay) and \
            btns & {"close", "close tabs", "close all"}:
        if _goal_wants(goal_low, ("close", "band")):
            decision = human(
                "browser_chrome",
                "closing multiple tabs (count and unsaved "
                "state unverified) is the user's verified "
                "decision; neither blind commit nor "
                "auto-cancel")
            decision.safe_dismiss = _first_button(
                btns, ("cancel", "close"))
            return decision
        step = _first_button(btns, ("cancel",))
        if step:
            return click(
                "browser_chrome", step,
                "closing multiple tabs was not asked for; "
                "stepping back")
        return human(
            "browser_chrome",
            "closing multiple tabs offers no step-back; "
            "the user's decision")
    for _phrases, _commits, _goal_phrases, _label in \
            _chrome_shapes:
        if _has(hay, _phrases) and btns & _commits:
            if _goal_wants(goal_low, _goal_phrases):
                decision = human(
                    "browser_chrome",
                    f"{_label} is the user's verified "
                    "decision; neither blind commit nor "
                    "auto-cancel")
                decision.safe_dismiss = _first_button(
                    btns, ("cancel", "close"))
                return decision
            step = _first_button(btns, ("cancel", "close"))
            if step:
                return click(
                    "browser_chrome", step,
                    f"{_label} was not asked for; stepping "
                    "back")
            return human(
                "browser_chrome",
                f"{_label} offers no step-back; the user's "
                "decision")
    # Print preview: the destination/pages in the preview are
    # the identity that matters and this lane cannot verify
    # them against the goal, so an explicit print goal is
    # human, never the auto-Cancel that dropped the print.
    if ("print" in btns and (
            hay.strip().startswith("print")
            or "destination:" in hay
            or "save as pdf" in hay
            or "choose a printer" in hay
            or "select a printer" in hay
            or "print settings" in hay
            or "print preview" in hay)) or (
            "save as pdf" in hay and btns & {"save", "print"}):
        if _goal_wants(goal_low, ("print", "pdf")):
            decision = human(
                "browser_chrome",
                "printing commits paper/destination the "
                "preview must verify; the user's decision")
            decision.safe_dismiss = _first_button(
                btns, ("cancel", "close"))
            return decision
        step = _first_button(btns, ("cancel", "close"))
        if step:
            return click("browser_chrome", step,
                         "print preview was not asked for; "
                         "stepping back")
        return human("browser_chrome",
                     "print preview offers no step-back")
    # Picture-in-picture is a playing surface, not a modal:
    # closing it while the goal watches stops the video.
    if _has(hay, ("picture in picture", "picture-in-picture")):
        if _goal_wants(goal_low, ("close", "stop", "band")) \
                and "close" in btns:
            return click("browser_chrome", "close",
                         "goal explicitly closes "
                         "picture-in-picture")
        return DialogDecision(
            "browser_chrome", "ignore",
            reason="picture-in-picture left playing; closing "
                   "it was not asked for",
            missing_path=missing, safe_dismiss=dismiss)

    # Replace scope (crazy188): "Replace 5 occurrences?"
    # with only Replace all/Cancel was auto-cancelled,
    # abandoning the asked replace; scope is the user's
    # choice, never a routine click either way.
    if btns & {"replace", "replace all", "change",
               "change all"} and _has(hay, (
            "replace", "occurrence", "did you mean",
            "spelling")):
        return human(
            "confirmation",
            "replace/spellcheck scope is the user's choice")
    if _has(hay, ("session will expire",
                  "session is about to expire",
                  "session expires in")):
        return human(
            "login_signin",
            "expiring session is the user's lane; "
            "extending or logging out is their choice")
    # Captcha is a human lane (crazy170): cancelling it
    # under a submit goal abandons the goal, solving it is
    # never a routine click.
    if _has(hay, ("captcha", "recaptcha",
                  "verify you are human",
                  "i am not a robot", "not a robot")):
        return human(
            "login_signin",
            "captcha challenge is the user's lane")
    # Enabling two-factor authentication (crazy315) is a
    # security-settings change, never auto-cancelled or
    # auto-enabled under a form goal.
    if _has(hay, ("two factor authentication",
                  "two-factor authentication",
                  "2fa authentication")):
        return human(
            "login_signin",
            "two-factor setup is the user's lane")
    # A verification-code entry dialog (crazy206) is the
    # human lane however it is worded: auto-cancelling it
    # as an informational dialog abandons the goal, and
    # entering the code is never a routine click.
    if re.search(
            r"enter (?:the )?(?:verification |one[- ]time |"
            r"security )?code|verification code|"
            r"code sent to|\botp\b", hay):
        return human(
            "login_signin",
            "verification code entry is the user's lane")
    # 2. Sign-in / credentials.
    if _has(hay, _LOGIN_PHRASES):
        account_goal = _goal_wants(goal_low, (
            "sign in", "log in", "login", "account", "gmail",
            "instagram", "whatsapp", "password", "mail",
            "email", "inbox", "outlook",
            # The code dialog gates the asked verification
            # itself (crazy58): cancelling it as "unrelated"
            # abandons the goal; entering it is human-lane.
            "otp", "verification code", "one-time",
            "one time", "verify", "authenticator"))
        if account_goal:
            return human("login_signin",
                         "sign-in/credential dialog is human-lane")
        if _has(hay, ("otp", "verification code", "one-time",
                      "one time", "authenticator",
                      # Session expired gating the asked
                      # submit (crazy170): cancelling it
                      # abandons the form; re-login is human.
                      "session expired",
                      "session has expired")) and (
                "verify" in btns or _goal_wants(goal_low, (
                    "submit", "form", "pay", "payment",
                    "checkout", "book", "register"))):
            # A code dialog gating the asked submit/payment
            # (crazy142): cancelling it abandons the goal;
            # entering the code is the human lane.
            return human(
                "login_signin",
                "code dialog gates the goal; entering the "
                "code is the user's lane")
        guest = _first_button(btns, _GUEST_BUTTONS)
        if guest:
            return click("login_signin", guest,
                         "guest continuation; no account "
                         "needed for this goal")
        if _has(hay, _SIGNIN_GATE_PHRASES):
            # The wall gates the content the goal asked for:
            # Not now/Cancel abandons the goal, it does not
            # dismiss an unrelated prompt (crazy57).
            return human(
                "login_signin",
                "sign-in wall gates the requested content; "
                "signing in is the user's lane")
        if not step_back:
            return human("login_signin",
                         "sign-in/credential dialog is human-lane")
        return click("login_signin", step_back,
                     "unrelated sign-in prompt dismissed")

    if btns & {"submit", "submit form", "send form",
               "clear form", "reset form", "clear answers"} \
            and _has(hay, ("form", "answers", "response",
                           "will be sent", "submit")):
        return human(
            "confirmation",
            "form submit/clear is a send decision; "
            "the user's choice")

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

    # Editor file conflict: human, never an auto-Cancel that
    # silently abandons the save (files25).  A save-changes
    # prompt proper is handled below; conflict wording wins
    # when both appear (the save cannot proceed as asked).
    if _has(hay, _FILE_CONFLICT_PHRASES):
        decision = human(
            "error",
            "file is locked/read-only/changed by another "
            "program; how to proceed is the user's choice")
        decision.safe_dismiss = _first_button(
            btns, ("cancel", "close", "ok"))
        return decision

    # 3. Save changes: only the answer the goal actually gave.
    if _has(hay, _SAVE_PHRASES) or (
            any(b.startswith("save") for b in btns)
            and any("don" in b or "discard" in b for b in btns)):
        save_btn = _first_button(
            btns, ("save", "save changes", "save and close",
                   # A save-draft goal clicks Save draft
                   # (crazy170), never Discard/Cancel.
                   "save draft", "save as draft"))
        discard_btn = _first_button(
            btns, ("don't save", "do not save", "discard",
                   "discard changes", "close without saving",
                   "without saving", "discard and close",
                   "close and discard"))
        # Keep/cancel/defer wins over both answers (crazy63):
        # "keep my changes but do not save yet", "save mat
        # karo, discard bhi mat karo" and "save it later"
        # used to click Don't Save / Save -- destroying kept
        # work or saving against a deferral. Stepping back
        # (Cancel) is the only honest answer; without a
        # Cancel button it is the user's choice.
        _keep = bool(re.search(
            r"\bcancel\b|\bkeep\b[^.;]{0,24}\bchanges\b"
            # Keep-open wins too (crazy114): "do not save but
            # keep the file open" clicked Don't Save and
            # discarded the work the goal said to keep open.
            r"|\bkeep\b[^.;]{0,32}\bopen\b"
            r"|\bkeep\s+editing\b"
            r"|(?:file|document|doc)\s+khul\w*\s+rakho"
            r"|band\s+(?:mat|nahi|nahin)\b"
            r"|(?:don't|do\s+not|never)\s+close\b"
            r"|changes\s+(?:rakho|rehne\s+do)"
            r"|discard\s+(?:bhi\s+)?(?:mat|nahi|nahin)\b"
            r"|(?:don't|do\s+not|never)\s+discard\b"
            r"|\bsave\b[^.;]{0,24}\b(?:yet|later)\b"
            r"|\b(?:yet|later)\b[^.;]{0,24}\bsave\b"
            r"|save\s+baad\s+me|abhi\s+save\s+(?:mat|nahi)",
            goal_low))
        # An explicit unnegated save instruction beats the
        # negated-discard half of keep: "discard mat karo,
        # save karo" / "do not discard, save it" ask to
        # save, not merely to step back (suite95).  Strong
        # keep/defer (cancel, keep changes, save later/yet,
        # save mat) still wins; _goal_wants already excludes
        # negated/deferred save occurrences.
        _keep_strong = bool(re.search(
            r"\bcancel\b|\bkeep\b[^.;]{0,24}\bchanges\b"
            r"|changes\s+(?:rakho|rehne\s+do)"
            r"|\bsave\b[^.;]{0,24}\b(?:yet|later)\b"
            r"|\b(?:yet|later)\b[^.;]{0,24}\bsave\b"
            r"|save\s+baad\s+me|abhi\s+save\s+(?:mat|nahi)"
            r"|save\s+(?:mat|nahi|nahin)\b"
            r"|(?:don't|do\s+not|never)\s+save\b",
            goal_low))
        if _keep and not _keep_strong and save_btn and \
                _goal_wants(goal_low, ("save",)) and not \
                _goal_wants(goal_low, ("discard",)):
            return click("save_changes", save_btn,
                         "goal explicitly saves; negated "
                         "discard does not defer it")
        if _keep:
            if "cancel" in btns:
                return click("save_changes", "cancel",
                             "goal keeps/defer changes; "
                             "stepping back, nothing discarded")
            return human("save_changes",
                         "goal keeps/defer changes and no "
                         "cancel button; choice is the user's")
        discard_wanted = _goal_wants(goal_low, ("discard",)) or \
            _has(goal_low, ("don't save", "do not save",
                            "close without saving",
                            "without saving",
                            "save mat", "save nahi",
                            "mat save", "nahi save",
                            "bina save", "save karu nako",
                            "save karaycha nahi",
                            "save karayche nahi"))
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
    # Allow beside ANY decline shape is a permission grant
    # (browser29): browsers pair Allow with Cancel / No
    # thanks / Never / Don't allow as often as Block, and
    # auto-clicking that decline silently denies the grant
    # the goal may have asked for.
    permission_shaped = _has(hay, _PERMISSION_PHRASES) or (
        any(b == "allow" or b.startswith("allow ")
            for b in btns)
        and any(b in ("deny", "block", "not now", "cancel",
                      "dismiss", "close",
                      "no thanks", "never", "don't allow",
                      "do not allow")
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
            btns, ("deny", "block", "don't allow", "not now",
                   "cancel", "close"))
        return decision

    # 9. Remaining soft payment wording (transfer, purchase)
    #    that is neither a hard payment step nor a dismissible
    #    promo still needs the user.
    if _has(hay, _PAYMENT_PHRASES):
        return human("payment_destructive",
                     "payment dialog needs the user")

    # 9b. Form validation / pickers (crazy58): a required-field
    # or wrong-type error is the form talking back -- named
    # for correction, never dismissed as a plain error behind
    # a success claim.  A file/date picker the goal opened is
    # the task surface itself: cancelling it as
    # "informational" defeats the upload/date goal.
    if _has(hay, ("is required", "required field",
                  "please fill out", "please fill in",
                  "please select a", "please choose a",
                  "please enter a", "invalid date",
                  "invalid email", "must be after",
                  "must be before", "only pdf", "only png",
                  "only jpg", "files are allowed",
                  "file too large", "maximum size",
                  "wrong file type", "fully booked",
                  "date unavailable", "date is unavailable",
                  "out of stock")) or re.search(
            r"\bonly \d+ left\b", hay):
        decision = human(
            "form_validation",
            "form validation error needs correction; "
            "the field value was not accepted")
        decision.safe_dismiss = _first_button(
            btns, ("ok", "close", "got it"))
        return decision
    if ("file name" in hay or "choose file" in hay
            or "select a file" in hay
            or "open file" in hay) and btns & {
                "open", "cancel", "choose", "select"}:
        if _goal_wants(goal_low, (
                "upload", "attach", "choose file",
                "select file", "open file", "file")):
            return human(
                "file_picker",
                "file picker is the asked surface; choosing "
                "the file is the task, never auto-cancelled")
    if ("select a date" in hay or "choose a date" in hay
            or "date picker" in hay) and btns & {
                "cancel", "close", "ok", "done"}:
        if _goal_wants(goal_low, (
                "date", "tarikh", "calendar", "select")):
            return human(
                "date_picker",
                "date picker is the asked surface; picking "
                "the date is the task, never auto-cancelled")

    # 10. Plain error.
    if _has(hay, _ERROR_PHRASES):
        retry_btn = _first_button(
            btns, ("retry", "try again", "retry again"))
        if allow_retry is True and retry_btn:
            return click("error", retry_btn,
                         "retryable step, error dialog retried")
        safe = _first_button(btns, _SAFE_DISMISS)
        if safe:
            return click("error", safe, "error dialog dismissed")
        return human("error", "error dialog has no safe button")


    # Toast notification (crazy60): another app's event with
    # an action button (Reply/View/Open/Track...) beside a
    # dismiss.  It expires on its own; clicking its action
    # button acts on content that is data, not instruction,
    # and even Dismiss is only clicked when the goal asked
    # to clear notifications.  Occlusion is re-verified by
    # the caller's end-state check, never assumed away.
    _toast_action = any(
        b.split()[:1] and b.split()[0] in (
            "reply", "view", "open", "see", "track", "read",
            "watch", "listen", "check", "show")
        for b in btns)
    if ("reply" in btns or "notification" in hay
            # Completion toast ("Copied to clipboard"):
            # expires on its own, not a permission or a
            # modal to dismiss (crazy122).
            or (_has(hay, ("copied to clipboard",
                           "copied to the clipboard",
                           "screenshot saved",
                           "download complete",
                           "upload complete"))
                and btns <= {"dismiss", "close", "x",
                              "open", "view"})
            or (_toast_action and btns & {
                "dismiss", "close", "x"})) and "?" not in hay:
        clear_btn = _first_button(btns, ("dismiss", "close", "x"))
        wants_clear = _goal_wants(goal_low, (
            "dismiss", "hatao", "hata do")) or (
            ("notification" in goal_low
             or "notifications" in goal_low)
            and _has(goal_low, ("band", "off", "close",
                                "clear", "hata")))
        if wants_clear and clear_btn:
            return click(
                "toast_notification", clear_btn,
                "goal explicitly clears the notification")
        return DialogDecision(
            "toast_notification", "ignore",
            reason="toast notification left to expire; its "
                   "action buttons are never clicked blind "
                   "and its text is not an instruction",
            missing_path=missing, safe_dismiss=dismiss)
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
        "restore", "try again", "leave", "stay",
        "not interested", "i'll pass", "remind me tomorrow",
        "restart later", "try tonight", "update later",
        "keep", "never", "don't allow", "reload",
        "undo", "answer", "decline", "join", "postpone",
        "reply", "turn off", "close program", "snooze",
        "i agree", "allow all", "manage choices",
    } | set(_COOKIE_REJECT) | set(_GUEST_BUTTONS)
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
        # Hidden/disabled/offscreen rows are not evidence:
        # a hidden Reject must not make a banner look safely
        # rejectable, and hidden text must not classify.
        _attrs = getattr(element, "attrs", None)
        _attrs = _attrs if isinstance(_attrs, dict) else {}
        def _flag(*names):
            for _n in names:
                if hasattr(element, _n):
                    return getattr(element, _n)
                if _n in _attrs:
                    return _attrs[_n]
            return None
        if _flag("visible", "is_visible") is False or \
                _flag("hidden", "aria_hidden", "aria-hidden",
                      "offscreen", "inert") not in (None, False) or \
                _flag("disabled", "aria_disabled",
                      "aria-disabled") not in (None, False):
            continue
        _b = getattr(element, "bounds", None)
        if isinstance(_b, (list, tuple)) and len(_b) == 4 and \
                all(isinstance(v, (int, float))
                    and not isinstance(v, bool)
                    and math.isfinite(float(v)) for v in _b) and \
                (_b[2] <= 0 or _b[3] <= 0
                 or _b[0] + _b[2] <= 0 or _b[1] + _b[3] <= 0):
            continue  # zero-size / wholly offscreen row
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
            # Duplicate OCR rows for one label are one button
            # choice, not three: ambiguous rects are already
            # dropped below, and the label list must not
            # inflate the dialog's options.
            if norm_button(label) not in {
                    norm_button(b) for b in buttons}:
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
                   "recovered", "harm your computer",
                   "save password", "save address",
                   "clipboard", "dangerous download")
                + _LOADING_PHRASES
                + _LOCK_PHRASES + _CALL_PHRASES
                + _CRASH_PHRASES + _NETWORK_PHRASES
                + _STORAGE_PHRASES + _BATTERY_LOW
                + _FOCUS_PHRASES + _MEETING_PHRASES
                + ("deleted", "archived", "incoming call")
                + _LEAVE_PHRASES) and not is_promo_context(
                    hay, buttons):
        return None
    return snapshot
