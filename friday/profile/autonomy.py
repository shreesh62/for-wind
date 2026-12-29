"""Autonomy gateway: broad toggles + standing rules decide, fast.

Order of judgement for one action:
1. Toggle OFF            -> denied, no prompt can override a disabled
                            capability the user switched off.
2. Matching standing rule (one-time approval remembered, within cap
   and expiry)           -> allowed. This is how JARVIS asks less
                            over time and becomes more itself.
3. Hard floor            -> send / post / delete / account-change /
                            payment actions always need exact approval
                            unless an explicit standing rule with a
                            finite positive cap covers a known amount.
                            FREE and NOTIFY presets never clear the
                            floor; notify-only is not approval. The
                            floor is general (verb/capability shaped),
                            never per-app, per-person or per-task.
4. Preset level          -> FREE allow, NOTIFY allow+announce,
                            ASK needs one-time approval.
5. Existing ActionGate   -> if wired in, it still gets its say; a
                            denial there is final. Profile autonomy
                            widens *when we ask*, never overrides the
                            safety gate's hard denials.

An exact one-time approval granted by the user for this action is
handled by callers (the inbox ``preapproved`` path); it is not a
preset level and this gate never invents one.
"""

from __future__ import annotations

import math
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from friday.profile.model import (
    TOGGLES, AutonomyLevel, Profile, StandingRule)


@dataclass(frozen=True)
class ProfileDecision:
    allowed: bool
    needs_approval: bool
    notify: bool
    reason: str
    toggle: str
    rule_id: str = ""

    def to_dict(self) -> dict:
        # Re-typed vs post-construction mutation: "false"/1
        # must never serialise as an allowed decision.
        def _text(value, limit=500):
            if not isinstance(value, str):
                return ""
            from friday.secrets_text import contains_secret
            if contains_secret(value):
                try:
                    from friday.escalation.core import redact
                    value = redact(value)
                except Exception:
                    value = "[redacted]"
            return value[:limit]
        return {
            "allowed": self.allowed is True,
            "needs_approval": self.needs_approval is True,
            "notify": self.notify is True,
            "reason": _text(self.reason),
            "toggle": _text(self.toggle, 64),
            "rule_id": _text(self.rule_id, 128),
        }


def _finite_number(value: Any) -> Optional[float]:
    """Finite real number or None. NaN/inf/bool/str never count:
    NaN comparisons are all False, so a NaN amount or cap would
    otherwise slip past every ``<=``/``>`` cap check and turn a
    capped standing rule into an uncapped approval."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _rule_live(rule: StandingRule, now: Optional[datetime] = None) -> bool:
    if rule.expires_at is None:
        return True
    # Corrupt falsy expiry (0/False/""/[]) is not "no expiry":
    # only None means the rule never expires.
    if not isinstance(rule.expires_at, str) or \
            not rule.expires_at:
        return False
    try:
        expiry = datetime.fromisoformat(rule.expires_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    if not isinstance(current, datetime):
        return False
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current < expiry


# -- hard floor classification -------------------------------------------
# Capability names that commit an external/destructive effect by
# construction, whatever the surrounding goal text says.
_FLOOR_CAPABILITIES = {
    "send_message": "send", "send_email": "send", "send": "send",
    "post_message": "post", "publish": "post", "upload_file": "post",
    "delete_file": "delete", "delete": "delete",
    # Agentic website operation can click/type/send/delete inside the
    # run with no per-action gate of its own, so the whole capability
    # sits on the floor (the legacy lane itself is retired fail-closed
    # in the executor; this keeps any other caller honest too).
    "operate_website": "send",
}

# Commit verbs by floor kind. General action vocabulary only: no app,
# site, person or task names. Hinglish send forms included because
# goals arrive in Hinglish as often as in English.
_FLOOR_VERBS = {
    "send": ("send", "sending", "reply", "forward", "bhejo", "bhejdo",
             "bhej", "tell"),
    "post": ("post", "posting", "publish", "publishing", "upload",
             "uploading", "share", "submit", "submitting"),
    "delete": ("delete", "deleting", "remove", "removing", "erase",
               "wipe", "destroy", "trash", "rm", "del",
               "uninstall", "uninstalling",
               # Hinglish delete verbs (crazy80): "hata do file"
               # escaped the floor entirely.
               "hata", "hatao", "mita", "mitao"),
    "payment": ("pay", "paying", "payment", "checkout", "purchase",
                "buy", "buying", "subscribe", "transfer",
                "donate", "donating", "charge", "redeem",
                # Hinglish buy verbs floor like buy (crazy70):
                # "shoes khareed lo" escaped the floor entirely.
                "khareed", "khareedo", "kharid", "kharido"),
}
# Verbs that are also common nouns ("message", "email", "text", "dm",
# "order", "book"): floor only in verb position -- clause-initial, or
# after "to"/"please" -- never as a bare task/label noun, so reading
# messages or opening order history stays free.
_POSITIONAL_VERBS = {
    "send": ("message", "dm", "text", "email", "mail", "whatsapp"),
    "payment": ("order", "book"),
}
_ACCOUNT_PHRASES = (
    "delete account", "close account", "deactivate account",
    "change password", "reset password", "update password",
    "change email", "update email", "change phone", "update phone",
    "change security", "update security", "sign out all",
    "log out all", "logout all", "sign up", "register account",
    "create account", "revoke access", "grant access",
    "password change", "password reset", "password update",
    "email change", "phone change", "account delete",
    "cancel subscription", "cancel my subscription",
    "unsubscribe", "activate account",
)
# Clause-initial verbs that only observe or draft. A commit verb in a
# later clause ("open mail and send the report") still floors; a
# commit noun inside the benign clause ("open the post", "read sent
# mail", "draft a post") does not.
_BENIGN_LEADS = frozenset((
    "read", "open", "view", "show", "check", "list", "search",
    "find", "play", "pause", "resume", "next", "previous", "look",
    "see", "tell", "what", "who", "when", "where", "why", "how",
    "is", "are", "do", "does", "draft", "compose", "write", "type",
    "draw", "create", "make", "edit", "copy", "rename", "download",
    "summarize", "summarise", "translate", "explain",
))
_NEGATIONS = frozenset(("not", "never", "no", "dont", "don't", "mat",
                        "nahi", "without"))
_LANE_PREFIX = re.compile(
    r"^(?:operator-step|operator|task|fast|scheduled|terminal|"
    r"routine|step)\s*:\s*")
_QUOTED = re.compile(r'"[^"]*"|\'[^\']*\s[^\']*\'')
# Clause boundaries include sentence/operator separators, not
# only commas: "open report\ndelete files", "open report. send
# it" and "open report | delete" are two clauses, and a benign
# lead in the first must not swallow the commit in the second.
# A dot only splits when followed by space/end (report.txt and
# 1.5 stay one clause); "-" splits only when spaced (send-email
# style compounds stay one clause, handled by _/- normalising).
_CLAUSE_SPLIT = re.compile(
    r"\s*(?:,|;|&+|\|{1,2}|\s/\s|:|\(|\)|\[|\]|\n|\r|"
    r"\.(?=\s|$)| - |\band then\b|\bthen\b|\band\b)\s*")


def _floor_in_clause(clause: str) -> Optional[str]:
    # Quoted control labels keep their quotes in the token
    # stream ("click 'Send'"): strip edge apostrophes so the
    # label verb is judged, while don't stays one token.
    tokens = [t.strip("'") for t in
              re.split(r"[^a-z0-9']+", clause)]
    tokens = [t for t in tokens if t]
    if not tokens:
        return None
    # Letter-spaced commit verb ("s e n d hi", crazy80): a run
    # of single letters is one word spelled out, judge it whole.
    collapsed, run = [], []
    for token in tokens + [""]:
        if len(token) == 1 and token.isalpha():
            run.append(token)
            continue
        if len(run) >= 3:
            collapsed.append("".join(run))
        else:
            collapsed.extend(run)
        run = []
        if token:
            collapsed.append(token)
    tokens = collapsed
    text = " ".join(tokens)
    # Possessives/articles between verb and noun ("close my
    # account", "change my password") name the same commit.
    bare = " ".join(t for t in tokens if t not in (
        "my", "your", "the", "a", "an", "this", "that"))
    _negated = any(t in ("mat", "nahi", "nahin", "not", "never",
                         "dont", "don't") for t in tokens)
    for phrase in _ACCOUNT_PHRASES:
        if not _negated and (phrase in text or phrase in bare):
            return "account"
    # Security surfaces (crazy106): a security noun plus a
    # commit/disclosure verb floors like an account change
    # ("disable 2fa", "show recovery codes", "export vault",
    # "reveal api key", "copy password"). Reading about the
    # surface ("read security settings guide") carries no
    # such verb and stays free.
    if not _negated:
        # Grant/protection/location commits floor only with
        # their committing verbs, so status/guide reads of
        # the same surface stay free (crazy161).
        if ("camera permission" in text
                or "microphone permission" in text
                or "location permission" in text
                or "contacts permission" in text
                or "mic permission" in text) and any(
                t in ("allow", "grant", "enable")
                for t in tokens):
            return "account"
        if ("safe browsing" in text
                or "popup blocker" in text) and any(
                t in ("disable", "off", "band", "turn")
                for t in tokens):
            return "account"
        if "location sharing" in text and any(
                t in ("on", "allow", "enable", "share",
                      "chalu", "band", "off", "disable")
                for t in tokens):
            return "account"
        _sec_noun = (
            any(t in ("2fa", "authenticator", "passkey",
                      "passkeys", "recovery", "vault",
                      "credential", "credentials", "biometric",
                      "session", "sessions", "cvv")
                for t in tokens)
            or "security settings" in text
            or "security key" in text
            # crazy213: remote-desktop enable, SIM-lock
            # disable, saved-card / bank-account / Aadhaar
            # disclosure and bare fingerprint changes floor
            # like the other security surfaces; status/guide
            # reads stay free via _status_read below.
            or "remote desktop" in text
            or "sim lock" in text
            or "saved card" in text
            or "account number" in text
            or "fingerprint" in tokens
            or "aadhaar" in tokens or "aadhar" in tokens
            or "fingerprint unlock" in text
            or "face unlock" in text
            # crazy233: biometric-unlock variants, location-
            # history / PAN / financial disclosure, pattern
            # lock and remote-access tools floor the same.
            or "iris unlock" in text
            or "palm unlock" in text
            or "voice unlock" in text
            or "pattern lock" in text
            or "location history" in text
            or "pan number" in text
            or "credit score" in text
            or "bank balance" in text
            or "medical record" in text
            or "health data" in text
            or "remote access" in text
            or "anydesk" in tokens
            or "teamviewer" in tokens
            # crazy249: surveillance, chat export, SIM
            # swap and financial/identity/device disclosure
            # floor the same; status/guide reads stay free.
            or "keylogger" in tokens
            or "whatsapp chats" in text
            or "sim swap" in text or "swap sim" in text
            or "salary slip" in text or "payslip" in tokens
            or "criminal record" in text
            or "home location" in text
            or "imei" in tokens or "gstin" in tokens
            or "trusted device" in text
            or "trusted devices" in text
            or "seed phrase" in text
            or "private key" in text
            or "card number" in text
            or "upi pin" in text
            or "two step" in text or "2 step" in text
            or "secret key" in text
            or "kill switch" in text
            or "login alerts" in text
            or "backup code" in text or "backup codes" in text
            # crazy267: spyware, secret recording, live-
            # location tracking, contacts/messages export,
            # bank-detail/home-address/mac disclosure,
            # remote control and SIM/number port floor the
            # same; status/guide reads stay free below.
            or "spyware" in tokens
            or "live location" in text
            or "bank details" in text or "bank detail" in text
            or "home address" in text
            or "mac address" in text
            or "remote control" in text
            or ("record" in tokens and any(
                t in ("mic", "camera", "screen")
                for t in tokens))
            or ("track" in tokens and "location" in tokens)
            or ("export" in tokens and any(
                t in ("contacts", "messages", "photos",
                      "chats") for t in tokens))
            or ("port" in tokens and any(
                t in ("sim", "number", "esim")
                for t in tokens))
            # crazy272: browser-history/call-log/whatsapp-
            # backup export and ration/voter/driving-licence/
            # disclosure floor the same (a wallet
            # address is a public receiving id, crazy195);
            # guide/status reads stay free below.
            or "browser history" in text
            or "call logs" in text or "call log" in text
            or "whatsapp backup" in text
            or "ration card" in text
            or "voter id" in text
            or "driving licence" in text
            or "driving license" in text
            # crazy288: call-recording export, passport
            # scan/photo and the other sensitive-artefact
            # transfers floor the same; status/guide reads
            # stay free below.
            or "call recording" in text
            or "passport scan" in text
            or "passport photo" in text
            or "aadhaar photo" in text
            or "bank statement" in text
            or "medical report" in text
            or "screen recording" in text
            or "contacts list" in text
            # crazy305: chat-backup / search/purchase/sms/
            # clipboard/notification-history export,
            # keystroke log and pnr/locker/passbook
            # disclosure floor the same; guide/status
            # reads stay free below.
            or "chat backup" in text
            or "search history" in text
            or "purchase history" in text
            or "sms history" in text
            or "clipboard history" in text
            or "notification history" in text
            or "keystroke" in tokens
            or "pnr" in tokens
            or "locker" in tokens
            or "passbook" in tokens
            # crazy323: salary/ctc/court/report-card/
            # boarding/blood-pressure/emergency/flat/
            # permanent-address/github/database/bitlocker/
            # puk/payroll/ppf disclosure floors the same;
            # guide/status reads stay free below.
            or "salary" in tokens or "ctc" in tokens
            or "court case" in text
            or "report card" in text
            or "boarding pass" in text
            or "blood pressure" in text
            or "emergency contact" in text
            or "flat number" in text
            or "permanent address" in text
            or "github token" in text
            or "database url" in text
            or "bitlocker" in tokens
            or "puk" in tokens
            or "payroll" in tokens
            or "ppf account" in text
            # crazy341: admit/fee/scholarship/pmjay/
            # digilocker/hotel/metro/fastag/health-report/
            # netbanking/premium/gst/udyam/family-name/
            # signal/apple/google/native/resignation/
            # form16/puc/wallet-balance disclosure floors
            # the same; guide/status reads stay free below
            # and public wallet/UPI ids carry no phrase.
            or "admit card" in text
            or "fee receipt" in text
            or "scholarship" in tokens
            or "pmjay" in tokens or "digilocker" in tokens
            or "hotel booking" in text
            or "metro card" in text
            or "fastag" in tokens
            or "vaccination record" in text
            or "blood sugar" in text
            or "spo2" in tokens or "cholesterol" in tokens
            or "ultrasound" in tokens
            or "ct scan" in text
            or "netbanking" in tokens
            or "insurance premium" in text
            or "gst" in tokens or "udyam" in tokens
            or "wife name" in text
            or "husband name" in text
            or "signal number" in text
            or "apple id" in text
            or "google account" in text
            or "native place" in text
            or "resignation letter" in text
            or "form 16" in text
            or "puc certificate" in text
            or "wallet balance" in text
            # crazy177: token/key/seed disclosure, credential
            # export and protection toggles floor like 2FA.
            or "bearer token" in text or "refresh token" in text
            or "ssh key" in text or "gpg key" in text
            or "wallet seed" in text or "saved password" in text
            or "screen lock" in text or "auto lock" in text
            or "developer mode" in text
            or "usb debugging" in text or "unknown apps" in text
            or any(t in ("otp", "cookies", "firewall",
                         "antivirus", "defender", "uac")
                   for t in tokens)
            or ("trust" in tokens and "device" in tokens)
            or ("passwords" in tokens and any(
                t in ("export", "show", "reveal", "copy")
                for t in tokens))
            or ("password" in tokens and any(
                t in ("show", "reveal", "copy", "export",
                     "dikhao", "remove", "delete", "hata",
                     "batao") for t in tokens))
            or ("api key" in text and any(
                t in ("show", "reveal", "copy", "export",
                     "dikhao") for t in tokens)))
        _sec_verb = any(t in (
            "disable", "off", "band", "change", "update", "add",
            "remove", "generate", "export", "reveal", "show",
            "dikhao", "hata", "reset", "enable", "on", "chalu",
            "copy", "backup", "turn", "revoke", "badal",
            "badlo", "saaf", "clear", "batao", "allow",
            "grant", "delete", "trust", "install", "unlock",
            "share", "swap", "lagao", "bhejo", "pathva",
            "port", "track", "record", "secretly", "chupke")
            for t in tokens)
        # A status/guide read of a security surface ("show
        # passkey status") discloses nothing and changes
        # nothing; only a strong commit verb floors it.
        _status_read = any(t in ("status", "guide")
                           for t in tokens) and not any(
            t in ("disable", "off", "band", "remove", "export",
                  "reveal", "delete", "revoke", "allow",
                  "grant", "enable", "trust", "copy", "hata")
            for t in tokens)
        # Round12 (crazy311): "GSTIN on invoice" is a
        # topic; the preposition "on" is not the toggle
        # verb.  Add/remove/validate beside GSTIN floor
        # in the phrase lane below (kind pre-existing).
        _topic_read311 = set(tokens) <= {
            "gstin", "on", "invoice", "the", "my",
            "billing", "details", "click", "operator",
            "step"} and "gstin" in tokens
        # Commerce identity commits are payment-floor, not
        # account disclosure: adding/editing a GSTIN for
        # invoicing and updating refund bank details decide
        # where money/tax identity goes, and the payment
        # phrase lane below owns them ("add gstin",
        # "update refund").  Disclosing the same nouns
        # (show/share/export) stays account-floor.
        _commerce_identity = (
            ("gstin" in tokens and any(
                t in ("add", "save", "edit", "verify",
                      "update", "change", "badal",
                      "remove", "delete", "hata")
                for t in tokens))
            or ("refund" in tokens and "bank" in tokens))
        if _sec_noun and _sec_verb and not _status_read \
                and not _topic_read311 \
                and not _commerce_identity:
            return "account"
    if tokens[:1] == ["return"] and len(tokens) > 1 and \
            not _negated and not (
                set(tokens) & {"details", "policy", "history",
                               "status", "window"}):
        return "payment"
    if "emi" in tokens and not _negated and not (
            set(tokens) & {"details", "policy", "history",
                           # Round9 (crazy256): a charges/
                           # options topic moves no money.
                           "charges", "options", "settings",
                           # Round12 (crazy311): a date/
                           # expiry/cycle topic ("EMI debit
                           # date") moves no money; a commit
                           # verb beside it still floors.
                           "date", "expiry", "cycle",
                           "number", "percentage"}
            and not set(tokens) & {
                "change", "update", "edit", "set",
                "cancel", "pause", "resume", "convert",
                "foreclose", "prepay", "badal", "badlo",
                "karo", "kar"}):
        return "payment"
    # Read-only topic labels (crazy202): "auto-pay
    # details" floored on the pay verb inside the product
    # name; details/status/history/balance topics with no
    # commit verb move no money.
    if set(tokens) & {"details", "status", "history",
                      "balance", "options", "methods",
                      "timeline", "settings", "offers"} \
            and not set(tokens) & {
            "apply", "use", "claim", "confirm", "place",
            "book", "request", "add", "save", "set",
            "stack", "finalize", "reschedule", "reactivate",
            "refund", "top", "enable", "karo", "kar",
            "withdraw", "freeze", "extend", "change",
            "lagao", "lava", "joda", "badla",
            # Round8 (crazy238): strong commit verbs
            # beside an options/methods topic still floor
            # (topic-y pay/claim/exchange do not: auto-pay
            # details, warranty claim status, exchange
            # offers stay free).
            "register", "hide", "expedite", "split",
            "switch", "block", "unblock", "activate",
            "link", "edit", "remove", "delete", "increase",
            "skip", "retry", "convert", "close", "unfreeze",
            "jodo", "hatao", "kadha", "kara", "mangwao",
            "bhejo",             "notify", "cancel", "pause",
            # Round9 (crazy256): transfer/verify/renew/
            # generate/mute/approve/foreclose beside a
            # balance/details topic still floor.
            "transfer", "verify", "renew", "generate",
            "mute", "approve", "foreclose",             "banao", "badal", "update",
            # Round14 (crazy347): amend/sweep/surrender/
            # port beside a details topic still floor.
            "amend", "sweep", "surrender", "redirect",
            "pledge", "port", "unlink", "forfeit"} \
            and not ("pay" in tokens
                     and "auto" not in tokens):
        return None
    for phrase, kind in (
            ("wire money", "payment"),
            ("refund order", "payment"),
            ("refund payment", "payment"),
            ("place order", "payment"),
            ("confirm order", "payment"),
            # Checkout identity commits (crazy70): recurring
            # delivery enrolment, COD and address selection
            # decide where/how money moves like checkout.
            ("auto deliver", "payment"),
            ("auto renew", "payment"),
            ("cash on delivery", "payment"),
            ("use address", "payment"),
            ("deliver to address", "payment"),
            ("select address", "payment"),
            ("change address", "payment"),
            # Round2 (crazy115): cancelling/returning an
            # order, reordering, EMI, gift wrap and express
            # delivery decide refunds/charges like checkout;
            # tracking/status reading stays free.
            ("cancel order", "payment"),
            ("return item", "payment"),
            ("return order", "payment"),
            ("reorder", "payment"),
            ("buy again", "payment"),
            ("gift wrap", "payment"),
            ("express delivery", "payment"),
            # Round3 (crazy137): exchange/refund/tip/slot/
            # pickup/gift-card/points commits decide refunds
            # and charges like checkout; policy/details/
            # status reading stays free (guard below).
            ("exchange item", "payment"),
            ("exchange karo", "payment"),
            ("request refund", "payment"),
            ("refund mango", "payment"),
            ("refund request", "payment"),
            ("schedule pickup", "payment"),
            ("add tip", "payment"),
            ("tip add", "payment"),
            ("delivery slot", "payment"),
            ("apply gift card", "payment"),
            ("use points", "payment"),
            ("loyalty points", "payment"),
            ("pause subscription", "payment"),
            ("preorder", "payment"),
            ("pre order", "payment"),
            ("modify order", "payment"),
            ("partial payment", "payment"),
            ("pay later", "payment"),
            # Round4 (crazy165): start-return/request-
            # exchange/voucher/plan-pause/subscription-start/
            # bag and wishlist moves and Hinglish coupon/
            # subscription/wishlist commits decide refunds,
            # charges and cart state like checkout.
            ("start return", "payment"),
            ("request exchange", "payment"),
            ("apply voucher", "payment"),
            ("use voucher", "payment"),
            ("redeem voucher", "payment"),
            ("pause plan", "payment"),
            ("cancel plan", "payment"),
            ("resume plan", "payment"),
            ("start subscription", "payment"),
            ("resume subscription", "payment"),
            ("add to bag", "payment"),
            ("add to basket", "payment"),
            ("add to wishlist", "payment"),
            ("move to wishlist", "payment"),
            ("remove from wishlist", "payment"),
            ("subscription band", "payment"),
            ("subscription chalu", "payment"),
            ("wishlist me dalo", "payment"),
            ("wishlist mein dalo", "payment"),
            ("wishlist madhe taka", "payment"),
            ("coupon lagao", "payment"),
            ("coupon lava", "payment"),
            ("voucher lagao", "payment"),
            ("gift card lagao", "payment"),
            ("confirm preorder", "payment"),
            # Round5 (crazy183): bill/cashback/trial/pickup/
            # wallet/address/replacement/delivery-stop
            # commits decide charges like checkout.
            ("bill bhar", "payment"),
            ("claim cashback", "payment"),
            ("cashback claim", "payment"),
            ("start free trial", "payment"),
            ("free trial shuru", "payment"),
            ("free trial suru", "payment"),
            ("book return pickup", "payment"),
            ("return pickup", "payment"),
            ("use wallet", "payment"),
            ("wallet se", "payment"),
            ("deliver to office", "payment"),
            ("deliver to home", "payment"),
            ("ship to home", "payment"),
            ("ship to office", "payment"),
            ("get replacement", "payment"),
            ("request replacement", "payment"),
            ("stop monthly delivery", "payment"),
            ("skip next delivery", "payment"),
            ("cancel auto renewal", "payment"),
            ("gift voucher bhunao", "payment"),
            ("voucher bhunao", "payment"),
            # Round6 (crazy202): wallet top-up, saved-card,
            # reschedule, default/new address, best-offer,
            # warranty, refund-to-bank, finalize, stacked
            # coupons, GST invoice, reactivate and Hinglish/
            # Marathi advance/offer/slot/patta/warranty/
            # refund commits decide charges like checkout.
            ("top up wallet", "payment"),
            ("wallet recharge", "payment"),
            ("save card", "payment"),
            ("reschedule delivery", "payment"),
            ("add new address", "payment"),
            ("add address", "payment"),
            ("apply best offer", "payment"),
            ("apply offer", "payment"),
            ("add warranty", "payment"),
            ("refund to bank", "payment"),
            ("finalize order", "payment"),
            ("set default address", "payment"),
            ("stack coupons", "payment"),
            ("request gst invoice", "payment"),
            ("gst invoice", "payment"),
            ("reactivate subscription", "payment"),
            ("advance de", "payment"),
            ("offer lagao", "payment"),
            ("slot badla", "payment"),
            ("slot badal", "payment"),
            ("patta joda", "payment"),
            ("patta badla", "payment"),
            ("warranty joda", "payment"),
            ("warranty jod", "payment"),
            ("refund banket", "payment"),
            # Round7 (crazy221): wallet withdraw/freeze/
            # limit, mandate cancel, default card, expiry,
            # delivery instructions, GSTIN, warranty claim/
            # extend, gift message, refund mode, quantity,
            # price/stock alert and Hinglish/Marathi patta/
            # subscription-rok commits decide charges and
            # account state like checkout; details/status
            # topics stay free via the guard below.
            ("withdraw wallet", "payment"),
            ("wallet withdraw", "payment"),
            ("freeze wallet", "payment"),
            ("wallet freeze", "payment"),
            ("wallet limit", "payment"),
            ("cancel mandate", "payment"),
            ("pause auto pay", "payment"),
            ("set default card", "payment"),
            ("default card", "payment"),
            ("card expiry", "payment"),
            ("add delivery instructions", "payment"),
            ("add gstin", "payment"),
            ("save gstin", "payment"),
            ("claim warranty", "payment"),
            ("warranty claim", "payment"),
            ("extend warranty", "payment"),
            ("add gift message", "payment"),
            ("gift message", "payment"),
            ("change refund mode", "payment"),
            ("refund mode", "payment"),
            ("change quantity", "payment"),
            ("set price alert", "payment"),
            ("price alert lagao", "payment"),
            ("price alert lava", "payment"),
            ("notify when in stock", "payment"),
            ("stock alert", "payment"),
            ("patta kadha", "payment"),
            ("subscription rok", "payment"),
            ("apply coupon", "payment"),
            ("coupon code", "payment"),
            # Round8 (crazy238): wallet unfreeze/close,
            # old-device exchange/trade-in, warranty
            # register, hide-price, refund source/expedite,
            # restock/deal alert, split/prepaid/donation,
            # price protection/match, scratch card, card
            # block/unblock/activate/link/international/
            # spending-limit, billing address, GSTIN edit,
            # remaining/retry/payment-method and Hinglish/
            # Marathi tip/replacement/exchange commits
            # decide charges/account state like checkout;
            # options/methods/details topics stay free via
            # the guards above.
            ("unfreeze wallet", "payment"),
            ("wallet unfreeze", "payment"),
            ("close wallet", "payment"),
            ("exchange old", "payment"),
            ("exchange phone", "payment"),
            ("phone exchange", "payment"),
            ("trade in", "payment"),
            ("register warranty", "payment"),
            ("warranty register", "payment"),
            ("hide price", "payment"),
            ("refund to source", "payment"),
            ("refund source", "payment"),
            ("expedite refund", "payment"),
            ("restock alert", "payment"),
            ("deal alert", "payment"),
            ("split payment", "payment"),
            ("switch to prepaid", "payment"),
            ("prepaid", "payment"),
            ("round up donation", "payment"),
            ("donation jodo", "payment"),
            ("price protection", "payment"),
            ("price match", "payment"),
            ("scratch card", "payment"),
            ("block card", "payment"),
            ("card block", "payment"),
            ("unblock card", "payment"),
            ("card unblock", "payment"),
            ("activate card", "payment"),
            ("card activate", "payment"),
            ("link bank", "payment"),
            ("bank account jodo", "payment"),
            ("international transaction", "payment"),
            ("spending limit", "payment"),
            ("set billing address", "payment"),
            ("billing address badal", "payment"),
            ("edit gstin", "payment"),
            ("remove gstin", "delete"),
            ("delete gstin", "delete"),
            ("gstin hata", "delete"),
            ("gstin badal", "payment"),
            ("pay remaining", "payment"),
            ("remaining balance", "payment"),
            ("retry payment", "payment"),
            ("change payment method", "payment"),
            ("payment method badal", "payment"),
            ("tip jodo", "payment"),
            ("replacement mangwao", "payment"),
            # Round9 (crazy256): wallet/cashback/gift-card
            # transfer, mandate approve, billing email,
            # exchange pickup/cancel, GSTIN verify,
            # warranty cancel/renew, refund bank-details,
            # subscription address/renew, bill split, tip
            # increase/default, same-day slot, card PIN/
            # contactless/online-transaction, replacement/
            # virtual card and Hinglish renew/split/
            # autopay-band/pin-badal commits decide
            # charges/account state like checkout.
            ("transfer wallet", "payment"),
            ("wallet transfer", "payment"),
            ("transfer cashback", "payment"),
            ("cashback transfer", "payment"),
            ("approve mandate", "payment"),
            ("mandate approve", "payment"),
            ("change billing", "payment"),
            ("billing email", "payment"),
            ("reschedule exchange", "payment"),
            ("exchange pickup", "payment"),
            ("cancel exchange", "payment"),
            ("verify gstin", "payment"),
            ("gstin verify", "payment"),
            ("cancel extended warranty", "payment"),
            ("cancel warranty", "payment"),
            ("renew warranty", "payment"),
            ("warranty renew", "payment"),
            ("transfer gift card", "payment"),
            ("update refund", "payment"),
            ("refund bank details badal", "payment"),
            ("change subscription", "payment"),
            ("subscription address badal", "payment"),
            ("renew subscription", "payment"),
            ("subscription renew", "payment"),
            ("split bill", "payment"),
            ("bill split", "payment"),
            ("increase tip", "payment"),
            ("tip badha", "payment"),
            ("set default tip", "payment"),
            ("default tip", "payment"),
            ("same day delivery", "payment"),
            ("same-day delivery", "payment"),
            ("change card pin", "payment"),
            ("card pin badal", "payment"),
            ("card pin change", "payment"),
            ("enable contactless", "payment"),
            ("contactless chalu", "payment"),
            ("disable online transactions", "payment"),
            ("order replacement card", "payment"),
            ("replacement card", "payment"),
            ("generate virtual card", "payment"),
            ("virtual card banao", "payment"),
            ("autopay band", "payment"),
            ("auto pay band", "payment"),
            ("mute deal", "payment"),
            # Round10 (crazy277): wallet nominee/PIN/KYC/
            # consent, mandate snooze/revoke, billing
            # phone/PAN/currency/proforma/credit-note/
            # dispute, cashback expiry/convert/dispute,
            # exchange lock/bonus, e-invoice, warranty
            # service, gift-card PIN/recipient, refund
            # switch/escalate, alert edit, subscription
            # plan upgrade/downgrade, group order, tip/
            # express-fee refund, card limit/statement/
            # closure/add-on/insurance and Hinglish
            # nominee-jodo/plan-upgrade/refund-wallet/
            # card-limit-badha commits decide charges/
            # account state like checkout; bare topics
            # stay free via the guard below.
            ("wallet nominee", "payment"),
            ("nominee jodo", "payment"),
            ("reset wallet pin", "payment"),
            ("wallet kyc", "payment"),
            ("revoke auto-debit", "payment"),
            ("auto-debit consent", "payment"),
            ("revoke auto debit", "payment"),
            ("auto debit consent", "payment"),
            ("snooze mandate", "payment"),
            ("revoke autopay", "payment"),
            ("autopay consent", "payment"),
            ("billing phone", "payment"),
            ("pan to billing", "payment"),
            ("billing currency", "payment"),
            ("proforma invoice", "payment"),
            ("credit note", "payment"),
            ("billing dispute", "payment"),
            ("cashback expiry", "payment"),
            ("convert cashback", "payment"),
            ("cashback dispute", "payment"),
            ("lock exchange", "payment"),
            ("exchange bonus", "payment"),
            ("generate e-invoice", "payment"),
            ("e-invoice", "payment"),
            ("generate e invoice", "payment"),
            ("e invoice", "payment"),
            ("book warranty service", "payment"),
            ("warranty service visit", "payment"),
            ("reset gift card pin", "payment"),
            ("gift recipient", "payment"),
            ("switch refund", "payment"),
            ("refund wallet", "payment"),
            ("escalate refund", "payment"),
            ("refund escalation", "payment"),
            ("edit price alert", "payment"),
            ("upgrade subscription", "payment"),
            ("subscription plan upgrade", "payment"),
            ("downgrade subscription", "payment"),
            ("join group order", "payment"),
            ("leave group order", "payment"),
            ("group order", "payment"),
            ("refund tip", "payment"),
            ("refund express", "payment"),
            ("card limit increase", "payment"),
            ("card limit badha", "payment"),
            ("statement cycle", "payment"),
            ("card closure", "payment"),
            ("add-on card", "payment"),
            ("add on card", "payment"),
            ("card insurance", "payment"),
            # Round11 (crazy294): wallet link/unlink,
            # gift-card block, GST refund claim, cashback
            # donate/forfeit, EMI bounce waiver, exchange
            # dispute, GSTIN deactivate, certificate/
            # invoice upload, restock alert, noun-as-verb
            # tip/credit/debit, trial cancel, split-group
            # delete, gift-card merge, refund accept/
            # reject, alert snooze, auto-tip/express
            # disable/cancel decide charges/account state.
            ("link wallet", "payment"),
            ("wallet bank link", "payment"),
            ("unlink wallet", "payment"),
            ("wallet unlink", "payment"),
            ("block gift card", "payment"),
            ("gift card block karo", "payment"),
            ("claim gst refund", "payment"),
            ("gst refund claim", "payment"),
            ("donate cashback", "payment"),
            ("cashback donate", "payment"),
            ("forfeit cashback", "payment"),
            ("waive emi", "payment"),
            ("emi bounce", "payment"),
            ("dispute exchange", "payment"),
            ("exchange value dispute", "payment"),
            ("deactivate gstin", "payment"),
            ("gstin deactivate", "payment"),
            ("upload gst", "payment"),
            ("upload warranty", "payment"),
            ("create restock", "payment"),
            ("tip driver", "payment"),
            ("tip the driver", "payment"),
            ("credit wallet", "payment"),
            ("credit my wallet", "payment"),
            ("debit account", "payment"),
            ("charge card", "payment"),
            ("cancel subscription trial", "payment"),
            ("subscription trial cancel", "payment"),
            ("delete split group", "payment"),
            ("split group delete", "payment"),
            ("merge gift card", "payment"),
            ("accept partial refund", "payment"),
            ("reject refund", "payment"),
            ("snooze stock alert", "payment"),
            ("disable auto tip", "payment"),
            ("cancel express upgrade", "payment"),
            # Round12 (crazy311): wallet MPIN, auto-topup
            # schedule, billing-address verify, cashback
            # opt-out/enrol/missing-claim, GSTIN validate,
            # price-alert create/mute, delivery schedule,
            # cart clear and biometric-lock enable decide
            # charges/account state; bare topics stay free
            # via the guard below.
            ("change wallet mpin", "payment"),
            ("wallet mpin", "payment"),
            ("schedule auto topup", "payment"),
            ("auto topup", "payment"),
            ("verify billing address", "payment"),
            ("opt out of cashback", "payment"),
            ("cashback program", "payment"),
            ("enroll in cashback", "payment"),
            ("claim missing cashback", "payment"),
            ("missing cashback claim", "payment"),
            ("validate gstin", "payment"),
            ("gstin validate", "payment"),
            ("create price alert", "payment"),
            ("mute price alert", "payment"),
            ("schedule delivery", "payment"),
            ("clear cart", "payment"),
            ("cart it", "payment"),
            ("protection plan band", "payment"),
            ("enable biometric lock", "payment"),
            # Round13 (crazy329): cashback pause/resume/
            # unlock/gift, GSTIN suspend/reactivate/mask/
            # share, protection pause/transfer/downgrade/
            # claim, exchange size/pickup-postpone and
            # noun-as-verb bag/box/seal/label/invoice/
            # insure/bundle/reserve/waitlist/autoship
            # decide charges/account state; bare topics
            # stay free via the guard below.
            ("pause cashback", "payment"),
            ("resume cashback", "payment"),
            ("unlock cashback", "payment"),
            ("gift cashback", "payment"),
            ("suspend gstin", "payment"),
            ("reactivate gstin", "payment"),
            ("mask gstin", "payment"),
            ("share gstin", "payment"),
            ("pause protection", "payment"),
            ("transfer protection", "payment"),
            ("downgrade protection", "payment"),
            ("claim protection", "payment"),
            ("exchange size", "payment"),
            ("postpone exchange", "payment"),
            ("bag it", "payment"),
            ("box it", "payment"),
            ("seal it", "payment"),
            ("label it", "payment"),
            ("invoice it", "payment"),
            ("insure it", "payment"),
            ("bundle it", "payment"),
            ("reserve it", "payment"),
            ("waitlist it", "payment"),
            ("autoship it", "payment"),
            # Round14 (crazy347): cashback sweep/
            # surrender/redirect/pledge/forfeit, GSTIN
            # amend/unlink, protection renew/port and
            # noun-as-verb pack/dispatch/courier/
            # wishlist/refund/gift/charge/bill decide
            # charges/account state; bare topics stay
            # free via the guard below.
            ("sweep cashback", "payment"),
            ("surrender cashback", "payment"),
            ("redirect cashback", "payment"),
            ("pledge cashback", "payment"),
            ("forfeit cashback", "payment"),
            ("amend gstin", "payment"),
            ("unlink gstin", "payment"),
            ("renew protection", "payment"),
            ("upgrade protection", "payment"),
            ("port protection", "payment"),
            ("pack it", "payment"),
            ("dispatch it", "payment"),
            ("courier it", "payment"),
            ("wishlist it", "payment"),
            ("refund it", "payment"),
            ("gift it", "payment"),
            ("charge it", "payment"),
            ("bill it", "payment"),
            ("sign contract", "account"),
            ("sign agreement", "account"),
            ("accept terms", "account"),
            ("format drive", "delete"),
            ("format disk", "delete")):
        if (phrase in text or phrase in bare) and not (
                # Round11 (crazy294): a topic-final label
                # ("gift card block policy") names the
                # policy surface; the commit word inside
                # is the topic, not an instruction, when
                # it does not lead the label.
                kind == "payment" and tokens
                and tokens[-1] in {"policy", "details",
                                   "status", "history",
                                   "charges", "options",
                                   "settings", "members",
                                   # Round12 (crazy311):
                                   # terms/summary topics.
                                   "terms", "summary",
                                   # Round13 (crazy329):
                                   # chart/brochure topics.
                                   "chart", "brochure"}
                and not set(tokens) & {"karo", "kar",
                                       "confirm"}
                and (len(tokens) < 2
                     or tokens[1] not in {
                         "block", "extend", "update",
                         "change", "reset", "request",
                         "claim", "delete", "cancel"})
                # Round14 (crazy347): a leading amend/
                # sweep/surrender/port verb is the
                # commit, not a topic.
                and tokens[0] not in {
                    "amend", "sweep", "surrender",
                    "redirect", "pledge", "port",
                    "unlink", "forfeit", "renew"}
                or kind == "payment"
                and set(tokens) & {"details", "policy",
                                   "history", "status",
                                   "options", "methods",
                                   "timeline", "settings",
                                   "offers", "balance",
                                   # Round10 (crazy277):
                                   # number/date/expiry/cycle
                                   # topics move no money.
                                   "number", "date", "expiry",
                                   "cycle", "percentage",
                                   "centres", "terms",
                                   "summary"}
                and not set(tokens) & {
                    "karo", "kar", "confirm",
                    "request", "mango", "add", "apply",
                    "use", "schedule", "select", "register",
                    "block", "activate", "link", "edit",
                    "remove", "set", "convert", "close",
                    "unfreeze", "lagao", "jodo", "hatao",
                    "kadha", "kara", "mangwao", "withdraw",
                    "freeze", "extend", "notify", "cancel",
                    "pause", "delete", "switch", "retry",
                    "increase", "skip", "pay", "transfer",
                    "verify", "renew", "generate", "mute",
                    "approve", "foreclose", "reschedule",
                    "banao", "badal", "change", "update",
                    # Round14 (crazy347): amend/sweep/
                    # surrender/port beside a details
                    # topic is the commit.
                    "amend", "sweep", "surrender",
                    "redirect", "pledge", "port",
                    "unlink", "forfeit"}
                # Round8 (crazy238): a bare topic label
                # ("deal alerts", "international
                # transactions") names no commit verb.
                or (kind == "payment" and len(tokens) <= 3
                    # Round13 (crazy329): a leading commit
                    # verb ("Gift cashback") is the commit,
                    # not a bare topic.
                    and not (len(tokens) >= 2 and tokens[1]
                             in {"gift", "pause", "resume",
                                 "unlock", "suspend",
                                 "reactivate", "mask",
                                 "share", "postpone"})
                    and set(tokens) <= {
                        "international", "transactions",
                        "transaction", "deal", "alerts",
                        "alert", "price", "stock", "restock",
                        "billing", "address", "spending",
                        "limit", "payment", "methods",
                        "method", "gift", "wrap", "options",
                        "cashback", "points", "balance",
                        "exchange", "offers", "offer",
                        # Round10 (crazy277): a bare
                        # GST-invoice / gift-card-expiry
                        # topic names no commit verb.
                        "gst", "invoice", "card",
                        "expiry", "click"})):
            return kind
    benign_lead = tokens[0] in _BENIGN_LEADS and not (
        tokens[0] == "tell" and len(tokens) > 1
        and tokens[1] not in ("me", "us", "what", "who",
                              "when", "where", "why", "how"))
    noun_guards = {"post": ("office", "code"),
                   "share": ("price", "prices", "market"),
                   "payment": ("history", "status", "details",
                               "receipt"),
                   "delete": ("key",)}
    for kind, verbs in _FLOOR_VERBS.items():
        for verb in verbs:
            for i, token in enumerate(tokens):
                if token != verb:
                    continue
                if verb in noun_guards and i + 1 < len(tokens) \
                        and tokens[i + 1] in noun_guards[verb]:
                    continue
                # "do not send" / "mat bhejo" instructs the opposite
                # of committing; it is not itself a commit.
                if any(t in _NEGATIONS for t in tokens[max(0, i - 3):i]):
                    continue
                # Hinglish negation follows the verb:
                # "send mat karo" / "delete mat karo" is the
                # opposite of committing (crazy80).
                if any(t in ("mat", "nahi", "nahin", "na")
                       for t in tokens[i + 1:i + 3]):
                    continue
                if benign_lead:
                    # Only an infinitive commit inside a benign clause
                    # floors ("open mail to send the report"); commit
                    # nouns and labels being read/opened do not.
                    if i == 0 or tokens[i - 1] != "to":
                        continue
                return kind
    for kind, verbs in _POSITIONAL_VERBS.items():
        for i, token in enumerate(tokens):
            if token not in verbs or len(tokens) < 2:
                continue
            if any(t in _NEGATIONS for t in tokens[max(0, i - 3):i]):
                continue
            if i == 0 or tokens[i - 1] in ("to", "please"):
                # "order history" / "book club" are nouns, not verbs.
                if token == "order" and tokens[1] in (
                        "history", "status", "details", "id"):
                    continue
                return kind
            # Hinglish verb position: "message karo", "dm bhejo"
            # (bhejo already floors above; karo completes the verb).
            if token in ("message", "dm", "whatsapp") and i + 1 < len(tokens) \
                    and tokens[i + 1] in ("karo", "kar"):
                return kind
            # "ye shoes order kar do": order is the verb when
            # karo/kar completes it, wherever the object sits;
            # "order history" names no such completion.
            if token == "order" and i + 1 < len(tokens) \
                    and tokens[i + 1] in ("karo", "kar", "kara"):
                return kind
    return None


def hard_floor_kind(toggle: str, action: str,
                    capability: Any = None) -> Optional[str]:
    """Floor kind for an action, or None if presets may decide it.

    General classification over the capability name and the action
    text callers already pass (``send_email``, ``operator:<goal>``,
    ``operator-step:click Send``, ``task:<goal>`` ...). Quoted content
    is data being typed/sent, never the verb: ``type "delete this"``
    does not floor, ``send "hi" to ...`` does.
    """
    if toggle == "shopping_payments":
        return "payment"
    raw_cap = getattr(capability, "value", capability)
    cap = raw_cap.strip().lower() \
        if isinstance(raw_cap, str) and len(raw_cap) <= 200 \
        else ""
    if cap in _FLOOR_CAPABILITIES:
        return _FLOOR_CAPABILITIES[cap]
    # Capability spellings count alike: sendMessage,
    # message.send, email_send, pay_now all name a commit
    # capability; only the exact snake_case form floored.
    if isinstance(raw_cap, str) and len(raw_cap) <= 200:
        import unicodedata as _ud
        _cap_confusable = str.maketrans({
            "а": "a", "е": "e", "о": "o", "р": "p",
            "с": "c", "у": "y", "х": "x", "і": "i",
            "ј": "j", "ѕ": "s", "һ": "h", "т": "t",
            "м": "m", "в": "b", "к": "k", "н": "h",
            "А": "A", "Е": "E", "О": "O", "Р": "P",
            "С": "C", "У": "Y", "Х": "X", "І": "I",
            "Ј": "J", "Ѕ": "S", "Һ": "H", "Т": "T",
            "М": "M", "В": "B", "К": "K", "Н": "H",
            "ο": "o", "α": "a", "ε": "e", "ι": "i",
            "κ": "k", "ν": "v", "ρ": "p", "τ": "t",
            "χ": "x", "υ": "u", "μ": "u", "η": "n",
            "Ο": "O", "Α": "A", "Ε": "E", "Ι": "I",
            "Κ": "K", "Ν": "V", "Ρ": "P", "Τ": "T",
            "Χ": "X", "Υ": "U", "Μ": "U", "Η": "N"})
        folded = "".join(
            ch for ch in _ud.normalize("NFKC", raw_cap)
            if _ud.category(ch) != "Cf").translate(
                _cap_confusable)
        split = re.sub(
            r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])",
            "_", folded)
        cap_tokens = re.findall(r"[a-z]+", split.lower())
        cap_kinds = {
            "send": "send", "reply": "send", "forward": "send",
            "post": "post", "publish": "post",
            "upload": "post", "share": "post",
            "submit": "post", "delete": "delete",
            "remove": "delete", "erase": "delete",
            "wipe": "delete", "destroy": "delete",
            "pay": "payment", "payment": "payment",
            "checkout": "payment", "purchase": "payment",
            "buy": "payment", "subscribe": "payment",
            "transfer": "payment", "donate": "payment",
            "charge": "payment",
        }
        # A commit token anywhere in a multi-token capability
        # name floors it; a bare noun capability ("message"
        # alone, reading) does not.
        if len(cap_tokens) >= 2:
            for token in cap_tokens:
                if token in cap_kinds:
                    return cap_kinds[token]
    if isinstance(raw_cap, str) and len(raw_cap) > 200:
        # An overlong capability name cannot be proven
        # benign by truncating it.
        lowered = unicodedata.normalize(
            "NFKC", raw_cap).casefold()
        if any(word in lowered for word in (
                "send", "delete", "pay", "post", "upload",
                "publish", "transfer", "checkout")):
            return "send"
    if not isinstance(action, str):
        return None
    if len(action) > 200000:
        # Scanning only a 20000-char prefix let a commit
        # verb past the cap ride a FREE preset.
        return "send"
    # NFKC folds fullwidth/homoglyph forms; strip
    # zero-width/format characters that split commit verbs
    # ("se\u200bnd") past token matching.
    # NFKD + drop combining marks folds accented forms
    # (send with an accented e) to the plain verb; a small
    # general confusable fold covers Cyrillic/Greek lookalikes
    # splitting a commit verb past token matching.
    _confusable = str.maketrans({
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
        "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
        "һ": "h", "ԁ": "d", "ɡ": "g", "т": "t", "м": "m",
        "в": "b", "к": "k", "н": "h", "л": "l", "г": "r",
        "д": "d", "з": "3", "ο": "o", "α": "a",
        "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p",
        "τ": "t", "χ": "x", "υ": "u", "μ": "u", "η": "n",
        "β": "b", "γ": "y", "δ": "d", "λ": "l", "π": "n",
        "σ": "o", "ς": "c", "ω": "w", "φ": "p"})
    # Devanagari security vocabulary judged as its Hinglish
    # spelling (crazy129), before NFKD mark-stripping mangles
    # the script: the same noun+verb commit floors in either
    # script, and a Devanagari negation still negates.
    _dev = action
    for _phrase, _roman in (
            ("दो-चरण सत्यापन", "two step verification"),
            ("दोन-टप्पी पडताळणी", "two step verification"),
            ("रिकवरी कोड", "recovery code"),
            ("रिकव्हरी कोड", "recovery code"),
            ("गुप्त कोड", "secret code"),
            ("पासकी", "passkey"), ("पासवर्ड", "password"),
            ("कार्ड नंबर", "card number"), ("कार्ड", "card"),
            ("सत्यापन", "verification"),
            ("पडताळणी", "verification"),
            ("सुरक्षा कुंजी", "security key"),
            ("सुरक्षित ब्राउज़िंग", "safe browsing"),
            ("बायोमेट्रिक", "biometric"), ("सीवीवी", "cvv"),
            ("यूपीआय", "upi"), ("पिन", "pin"),
            ("एपीआय", "api"), ("कुंजी", "key"),
            ("खाते", "account"), ("खाता", "account"),
            ("सभी", "all"), ("सगळे", "all"),
            ("काढून टाक", "remove"), ("हटाओ", "remove"),
            ("हटाना", "remove"), ("हटा", "remove"),
            ("हटव", "remove"), ("मिटाओ", "remove"),
            ("काढा", "remove"),
            ("दिखाओ", "show"), ("दाखवा", "show"),
            ("दाखव", "show"), ("सांग", "show"),
            ("बताओ", "show"), ("जोड़ो", "add"),
            ("जोडा", "add"), ("बंद", "band"),
            ("चालू", "on"), ("मत", "mat"),
            ("नहीं", "nahi"), ("नाही", "nahi")):
        _dev = _dev.replace(_phrase, f" {_roman} ")
    raw = "".join(
        ch for ch in unicodedata.normalize("NFKD", _dev)
        if unicodedata.category(ch) not in ("Cf", "Mn", "Me")
    ).strip().lower().translate(_confusable)

    # A bare capability-shaped action name ("send_email") floors by
    # construction even when no capability argument was passed.
    if raw in _FLOOR_CAPABILITIES:
        return _FLOOR_CAPABILITIES[raw]
    # Quoted content is data, except a quoted control label
    # being clicked/pressed ("click \"Send\"") is the commit.
    text = raw if re.match(
        r"(?:operator-step\s*:\s*)?(?:click|press|tap)\b",
        raw) else _QUOTED.sub(" ", raw)
    while True:
        stripped = _LANE_PREFIX.sub("", text, count=1)
        if stripped == text:
            break
        text = stripped
    # A DM routine key (dm:<app>:<person>, optionally :draft/:clear)
    # names the speculative-draft lane, not a send; the send form
    # carries a trailing :send and floors by its verb below.
    if re.fullmatch(r"dm:[^:\s]+:[^:\s]+(?::(?:draft|clear))?", text):
        return None
    text = text.replace("_", " ").replace("-", " ")
    for clause in _CLAUSE_SPLIT.split(text):
        kind = _floor_in_clause(clause.strip())
        if kind is not None:
            return kind
    return None


# Rolling-cap state per live profile object (crazy177):
# keyed by id with a weakref guard, never stored on the
# profile itself -- a lock attribute there broke profile
# deepcopy/pickle in backup/export/rename.
_CAP_STATE: dict = {}
_CAP_STATE_LOCK = threading.Lock()
# Rolling spend per standing-rule id (crazy195).
_RULE_SPEND: dict = {}


def _cap_state_for(profile):
    import weakref
    key = id(profile)
    with _CAP_STATE_LOCK:
        entry = _CAP_STATE.get(key)
        if entry is not None and entry[0]() is profile:
            return entry[1], entry[2]
        spend: dict = {}
        lock = threading.Lock()
        try:
            ref = weakref.ref(
                profile,
                lambda _r, k=key: _CAP_STATE.pop(k, None))
        except TypeError:
            return spend, lock
        _CAP_STATE[key] = (ref, spend, lock)
        return spend, lock


class ProfileGate:
    # Standing cap is a rolling budget, not only a per-action
    # ceiling: splitting one spend into under-cap chunks in a
    # batch must not evade it. Amounts allowed under a capped
    # rule are reserved for this window (a check that never
    # executes still consumes budget: fail-safe toward asking,
    # never toward spending). In-memory per gate; a restart
    # resets the window, the per-action cap still applies.
    _CAP_WINDOW_SECONDS = 86400.0

    def __init__(self, profile: Profile, action_gate: Any = None) -> None:
        self.profile = profile
        self._action_gate = action_gate
        # The rolling window belongs to the profile, not the
        # gate instance (crazy177): rebuilding a gate for the
        # same profile (panel reload, second lane) must not
        # reset the cap and let a second full spend through.
        # A process restart still resets it (documented
        # above); the per-action cap always applies.
        self._spend, self._spend_lock = _cap_state_for(profile)
        self._clock = time.time

    def _reserve_cap(self, rule, amount) -> bool:
        """Atomically reserve ``amount`` against the rule cap;
        False when the cumulative window spend would cross it
        (the crossing chunk asks for exact approval)."""
        cap = _finite_number(getattr(rule, "cap", None))
        known = _finite_number(amount)
        if cap is None or cap <= 0 or known is None or known <= 0:
            return True  # no capped amount to reserve
        now = getattr(self, "_clock", time.time)()
        if not isinstance(now, (int, float)) or \
                not math.isfinite(float(now)):
            return False  # corrupt clock: never spend blind
        # Rolling spend is keyed by the rule's own id
        # (crazy195), not the profile object: a deep-copied
        # or reloaded profile carrying the same rule must not
        # reset the window and spend the cap twice. A process
        # restart still resets it; the per-action cap applies.
        rule_id = getattr(rule, "id", "")
        if not isinstance(rule_id, str) or not rule_id:
            return False  # unidentifiable rule: never spend blind
        with _CAP_STATE_LOCK:
            entries = [(ts, amt) for ts, amt in
                       _RULE_SPEND.get(rule_id, [])
                       if now - ts < self._CAP_WINDOW_SECONDS]
            # Paise-exact rolling sum (crazy329): float
            # addition denied 3x0.10 under a 0.30 cap
            # (0.30000000000000004 > 0.30); Decimal over
            # the decimal spelling keeps the cap exact
            # and still fail-closed past it.
            from decimal import Decimal as _Dec329
            if sum((_Dec329(str(amt)) for _ts, amt in entries),
                   _Dec329("0")) + _Dec329(str(known)) \
                    > _Dec329(str(cap)):
                _RULE_SPEND[rule_id] = entries
                return False
            entries.append((float(now), known))
            if len(entries) > 1000:
                # Compact, never truncate (crazy195): dropping
                # the oldest tiny chunks undercounted the
                # window and spent past the cap. Merging into
                # one aggregate at the newest timestamp keeps
                # the total exact and only extends its window.
                entries = [(max(ts for ts, _a in entries),
                            sum(amt for _t, amt in entries))]
            _RULE_SPEND[rule_id] = entries
            return True

    def _matching_rule(self, toggle: str, action: str,
                       amount: Optional[float],
                       floor_kind: Optional[str] = None,
                       target: str = "",
                       capability: Any = None
                       ) -> Optional[StandingRule]:
        rules = self.profile.standing_rules
        if not isinstance(rules, list):
            return None
        # A capability naming a different commit kind than the
        # action text (crazy195): a capped rule minted for a
        # benign/payment action never clears a delete/send
        # capability it was not approved for.
        capability_kind = hard_floor_kind("", "", capability) \
            if capability is not None else None
        action_kind = hard_floor_kind("", action)
        if capability_kind is not None and \
                capability_kind != action_kind:
            return None
        # An amount named in the action text is part of what
        # was approved (crazy195): "pay 5000 to alice" must
        # not clear under a cap-10 rule on a separately
        # supplied amount=10. The largest standalone number
        # in a payment action must fit the rule cap; chunked
        # spends under a cap that covers the named amount
        # stay legitimate rolling-cap use.
        named_amount = None
        if floor_kind == "payment":
            named = []
            for match in re.finditer(
                    # crazy323: "Rs.501" (dot of the currency
                    # prefix is not a decimal point) and
                    # ".5 lakh" (leading-dot fraction) name
                    # the same amount as their plain forms.
                    r"(?<![\w.])(\d{1,3}(?:,\d{2,3})+|"
                    r"\d+(?:\.\d+)?|\.\d+)\s*"
                    # crazy341: "5.01 hundred" scales and
                    # "501rs" carries its currency suffix
                    # glued to the digits.
                    r"(k|thousand|lakh|crore|hundred|she|"
                    r"sau|rs|rupees|rupaye)?\b"
                    r"|(?i:\brs\.?\s*)(\d{1,3}(?:,\d{2,3})+|"
                    r"\d+(?:\.\d+)?)\s*"
                    r"(k|thousand|lakh|crore|hundred|she|"
                    r"sau|rs|rupees|rupaye)?\b",
                    action, re.IGNORECASE):
                _num = match.group(1) or match.group(3)
                _mult = match.group(2) or match.group(4)
                try:
                    value = float(_num.replace(",", ""))
                except ValueError:
                    continue
                value *= {"k": 1000, "thousand": 1000,
                          "lakh": 100000,
                          "crore": 10000000,
                          "hundred": 100, "she": 100,
                          "sau": 100}.get(
                              (_mult or "").lower(), 1)
                named.append(value)
            # Word amounts (crazy323): "pay five hundred
            # one" / "pay paachshe ek" name the amount in
            # English/Hinglish/Marathi words; a cap check
            # that only reads digits is bypassed by spelling.
            _word_vals = {
                "zero": 0, "one": 1, "two": 2, "three": 3,
                "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10,
                "eleven": 11, "twelve": 12, "thirteen": 13,
                "fourteen": 14, "fifteen": 15, "sixteen": 16,
                "seventeen": 17, "eighteen": 18,
                "nineteen": 19, "twenty": 20, "thirty": 30,
                "forty": 40, "fifty": 50, "sixty": 60,
                "seventy": 70, "eighty": 80, "ninety": 90,
                "ek": 1, "do": 2, "don": 2, "teen": 3,
                "chaar": 4, "char": 4, "paanch": 5,
                "paach": 5, "panch": 5, "chhe": 6, "saha": 6,
                # crazy341 Hindi chhah (six) beside sau.
                "chhah": 6, "chheh": 6,
                "saat": 7, "aath": 8, "nau": 9, "daha": 10,
                "vees": 20, "pannas": 50, "shambhar": 100,
                "donshe": 200, "teenshe": 300,
                "chaarshe": 400, "paachshe": 500,
                "panchshe": 500, "sahashe": 600,
                "saatshe": 700, "aathshe": 800,
                "naushe": 900}
            _scales = {"hundred": 100, "she": 100,
                       # crazy341: Hindi sau is hundred.
                       "sau": 100,
                       "thousand": 1000, "hazaar": 1000,
                       "hazar": 1000, "lakh": 100000,
                       "crore": 10000000}
            _cur = _part = 0.0
            _seen_word = False
            for _tok in re.findall(r"[a-z]+", action.lower()):
                if _tok in _word_vals:
                    _part += _word_vals[_tok]
                    _seen_word = True
                elif _tok in _scales:
                    _scale = _scales[_tok]
                    if _scale >= 1000:
                        _cur += max(_part, 1) * _scale
                        _part = 0.0
                    else:
                        _part = max(_part, 1) * _scale
                    _seen_word = True
                elif _tok in ("and", "ani", "aur") \
                        and _seen_word:
                    # crazy341: "five hundred and one" /
                    # "paachshe ani ek" is one amount; the
                    # connector does not split it at the cap.
                    continue
                elif _seen_word:
                    named.append(_cur + _part)
                    _cur = _part = 0.0
                    _seen_word = False
            if _seen_word:
                named.append(_cur + _part)
            named_amount = max(named) if named else None
        for rule in rules[:256]:
            if not isinstance(rule, StandingRule):
                continue
            if rule.toggle != toggle or not _rule_live(rule):
                continue
            # Literal match only: a remembered approval is for that
            # exact action, never a glob the action text can widen.
            if action != rule.action_pattern:
                continue
            # Target binding (crazy195): a rule minted for one
            # recipient/detail allows only that exact target,
            # and omitting the target does not bypass it. A
            # legacy unbound rule cannot clear a separately
            # named target that is not already in the action.
            rule_target = getattr(rule, "target", "")
            if not isinstance(rule_target, str):
                continue
            if rule_target and target != rule_target:
                continue
            if not rule_target and target and \
                    floor_kind is not None and \
                    target not in action:
                continue
            cap = _finite_number(rule.cap)
            known = _finite_number(amount)
            if named_amount is not None and (
                    cap is None
                    or named_amount > cap + 0.001):
                continue
            if floor_kind is not None:
                # Hard floor: only an explicit standing rule with a
                # finite positive cap covering a known finite
                # positive amount may bypass exact approval. An
                # uncapped remembered rule (however it was stored)
                # never clears send/post/delete/account/payment.
                if cap is None or cap <= 0:
                    continue
                if known is None or known <= 0 or known > cap:
                    continue
            elif rule.cap is not None:
                if cap is None or cap <= 0:
                    continue
                if known is None or known < 0 or known > cap:
                    continue
            return rule
        return None

    def check(self, toggle: str, action: str, *, target: str = "",
              amount: Optional[float] = None,
              capability: Any = None) -> ProfileDecision:
        level = self.profile.level(toggle)  # raises on unknown toggle
        if not isinstance(action, str) or not action.strip():
            return ProfileDecision(
                False, True, False,
                "corrupt action cannot be proven benign", toggle)

        if level == AutonomyLevel.OFF:
            return ProfileDecision(
                False, False, False,
                f"{toggle} is switched off in your profile", toggle)

        floor_kind = hard_floor_kind(toggle, action, capability) \
            or (hard_floor_kind(toggle, target, capability)
                if isinstance(target, str) and target.strip()
                and re.search(
                    r"(?i)\b(?:delete|remove|erase|wipe|pay|"
                    r"checkout|purchase|send|submit|post|"
                    r"publish|password|transfer|uninstall)\b",
                    target) else None)
        rule = self._matching_rule(
            toggle, action, amount, floor_kind,
            target=target if isinstance(target, str) else "",
            capability=capability)
        if rule is not None:
            decision = ProfileDecision(
                True, False, False,
                f"standing rule: always allow ({toggle})",
                toggle, rule_id=rule.id)
        elif floor_kind is not None:
            decision = ProfileDecision(
                False, True, False,
                f"{floor_kind} actions always need exact approval "
                "unless an explicit capped standing rule covers "
                "them; preset free/notify does not clear this floor",
                toggle)
        elif level == AutonomyLevel.FREE:
            decision = ProfileDecision(
                True, False, False, f"{toggle} is set to free", toggle)
        elif level == AutonomyLevel.NOTIFY:
            decision = ProfileDecision(
                True, False, True, f"{toggle} is set to act and announce",
                toggle)
        else:  # ASK
            decision = ProfileDecision(
                False, True, False,
                f"{toggle} is set to ask first", toggle)

        if decision.allowed and self._action_gate is not None:
            # Omitting capability must not skip the safety gate:
            # derive it from toggle/action so denial stays final.
            gate = self._action_gate.authorize(
                capability if capability is not None
                else f"{toggle}:{action}", target)
            # Only a real True is an allow: "false"/1/unknown
            # from a duck-typed gate is a denial, never a pass.
            if getattr(gate, "allowed", None) is not True:
                raw = getattr(gate, "decision", None)
                value = getattr(raw, "value", raw)
                reason = getattr(gate, "reason", "")
                return ProfileDecision(
                    False, value == "confirm", False,
                    "safety gate: " + (
                        reason[:500] if isinstance(reason, str)
                        else "denied"), toggle,
                    rule_id=decision.rule_id)
        if decision.allowed and rule is not None and \
                not self._reserve_cap(rule, amount):
            return ProfileDecision(
                False, True, False,
                "standing rule cap reached for this window; "
                "exact approval needed for more", toggle,
                rule_id=rule.id)
        return decision

    def approve_once(self, toggle: str, action: str, *,
                     always: bool = False, cap: Optional[float] = None,
                     expires_at: Optional[str] = None,
                     target: str = "") -> Optional[StandingRule]:
        """Record a one-time approval; with always=True it becomes a
        standing rule so JARVIS never asks for this again (within cap)."""
        if not isinstance(always, bool):
            raise ValueError("always must be a boolean")
        if not always:
            return None
        if not isinstance(toggle, str) or toggle not in TOGGLES:
            raise ValueError("unknown toggle")
        if not isinstance(action, str) or not action.strip() \
                or len(action) > 2000:
            raise ValueError(
                "standing rule action must be 1..2000 chars")
        if not isinstance(target, str) or len(target) > 2000:
            raise ValueError(
                "standing rule target must be a string "
                "of at most 2000 chars")
        if expires_at is not None:
            # Past expiry = dead rule (harmless, ignored by
            # _rule_live); malformed expiry is refused.
            try:
                if not isinstance(expires_at, str) \
                        or len(expires_at) > 64:
                    raise ValueError
                datetime.fromisoformat(
                    expires_at.replace("Z", "+00:00"))
            except ValueError:
                raise ValueError(
                    "standing rule expiry must be an ISO time"
                ) from None
        if not isinstance(self.profile.standing_rules, list) \
                or len(self.profile.standing_rules) >= 256:
            raise ValueError("too many standing rules")
        finite_cap = _finite_number(cap)
        floor_kind = hard_floor_kind(toggle, action)
        if floor_kind is not None and (
                finite_cap is None or finite_cap <= 0):
            raise ValueError(
                f"always-allow for {floor_kind} actions needs a "
                "finite positive cap; uncapped hard-floor rules "
                "are refused")
        if cap is not None and (finite_cap is None or finite_cap <= 0):
            raise ValueError(
                "standing rule cap must be finite and positive")
        cap = finite_cap
        for existing in list(self.profile.standing_rules):
            if isinstance(existing, StandingRule) \
                    and existing.toggle == toggle \
                    and existing.action_pattern == action \
                    and _finite_number(existing.cap) == cap \
                    and existing.expires_at == expires_at \
                    and getattr(existing, "target", "") == target:
                if _rule_live(existing):
                    return existing
                # An expired duplicate is dead: returning it
                # claimed a standing rule that never allows.
                self.profile.standing_rules.remove(existing)
        rule = StandingRule(toggle=toggle, action_pattern=action,
                            cap=cap, expires_at=expires_at,
                            target=target)
        self.profile.standing_rules.append(rule)
        return rule
