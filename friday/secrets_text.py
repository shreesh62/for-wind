"""Secret detection/redaction for text that must never be stored,
spoken, logged, queued, or sent to a model (round2 A-C2/B-C3/C-C5).

One place so conversation memory, task queue, terminal audit,
escalation ledger and cloud payloads share the same policy.
"""
from __future__ import annotations

import hashlib
import re
import threading
from typing import Any

# label + value forms: password is X, otp: 123456, api key = ...
_LABEL = (r"(?:passwords?|passwds?|pwd|passcode|pin|otp|one[- ]time code|पासवर्ड|"
          # Translated labels (crazy129): Hindi/Marathi OTP and
          # secret/verification-code names carry the same value
          # as their English forms; a Devanagari label must not
          # be a redaction bypass in logs/spoken/memory.
          r"ओटीपी|गुप्त\s*कोड|गुप्तशब्द|सत्यापन\s*कोड|"
          r"पडताळणी\s*कोड|सुरक्षा\s*कोड|रिकवरी\s*कोड|"
          r"बैकअप\s*कोड|"
          # "secret key <value>": the label is the
          # two-word noun; matching bare "secret" masked the
          # word "key" and left the value visible in redact().
          r"(?:secret|security)[ _-]?answer|"
          r"pass[ _-]?phrase|"
          r"secrets?(?:\s+(?:key|token|code))?|"
          r"(?:client|api|app)[ _-]?secret|"
          r"api[ _-]?key|access[ _-]?token|"
          r"auth[ _-]?token|bearer|private[ _-]?key|seed phrase|"
          r"mnemonic phrase|recovery phrase|passphrase|"
          # One-time codes under their other everyday names:
          # "auth code 998877", "verification code: 123456",
          # "login code 445566" are OTPs, not ordinary numbers.
          # The word "code" is required, so "login page",
          # "security guard" and "verification pending" stay
          # ordinary; benign values (field/expired/page) are
          # filtered by _BENIGN_VALUES as for other labels.
          r"(?:auth|authentication|verification|login|"
          r"sign[- ]?in|security|access|2fa|two[- ]?factor|mfa)"
          r"[ _-]?code|"
          # Bare one-time-code labels: "totp: 123456",
          # "2fa: 123456", "mfa: 123456" state the code;
          # state words (enabled/settings) stay benign.
          r"totp|2fa|mfa|"
          # Card-code labels under their other everyday names:
          # "card security number", "security number", "card
          # verification value", and the Hinglish description
          # "card ke peeche wala code" (the code on the back
          # of the card) are the CVV, not ordinary numbers.
          r"card[ _-]?(?:security|verification)[ _-]?"
          r"(?:code|number|value)|"
          r"security[ _-]?(?:number|value)|"
          r"(?:card\s+ke\s+)?(?:peeche|pichhe|back"
          r"(?:\s+side)?)(?:\s+(?:wala|wali|likha"
          r"(?:\s+hua)?|par\s+likha))?\s+(?:code|number)|"
          r"atm\s+pin|"
          r"(?:recovery|backup) codes?|cvv|cvc|card number|bank password|"
          # Bare labelled credential nouns: "token: abc...",
          # "session id: ...", "cookie: ...", "credentials: ..."
          # carry a value exactly like "api key: ...".  Benign
          # following words (token count/limit, session expired,
          # cookie policy) are filtered by _BENIGN_VALUES.
          r"tokens?|session[ _-]?cookies?|sessions?(?:[ _-]?id)?|"
          r"cookies?|credentials?)")
# The label must start a word of its own: a label buried in a
# longer identifier ("mytoken: ...") is part of that name.
_SECRET_VALUE = re.compile(
    r"(?<![A-Za-z0-9])(?P<label>" + _LABEL + r")"
    r"\s*(?P<sep>is|hai|hain|thi|tha|the|was|were|are|है|हैं|थी|था|matlab|मतलब|->|=>|~>|<<|<|\.{2,}|>>|:|=|~|-|\||/|;)?\s*"
    # Filler between label and value ("cvv number hai 381",
    # "cvc code 9021", "password batao X...", and possessive
    # shapes "password hai mera wala X", "password mera hai
    # X", "password is my X"): the filler is not the value,
    # so it must not be the token masked while the real
    # value stays visible.  A short sequence, any order.
    # Outer possessive ring: sabka-family, two-token
    # kisi-ka, and any noun+ka compound ("hamare ghar ka",
    # "office ka") are filler exactly like mera/hamara, so
    # the value token is masked, never the filler.  The
    # compound is multi-word: demonstrative+person
    # ("us ladke ka", "un logo ka"), plural-people
    # ("office walo ka"), adjective-interposed possessives
    # ("mere bade bhai ka") and adjective+wali ("purani
    # wali") are the same filler shape, so the value after
    # the copula is masked, never an adjective/person word.
    r"(?:(?P<filler>(?:(?:(?:[a-z]+\s+){1,4}"
    r"(?:ka|ki|ke|wala|wali|wale)|"
    r"number|code|value|num|batao|"
    r"bataiye|kya|mera|meri|mere|uska|uski|uske|iska|"
    r"iski|iske|tumhara|tumhari|tumhare|aapka|aapki|"
    r"aapke|tera|teri|tere|apna|apni|apne|hamara|"
    r"hamari|hamare|humara|humari|humare|unka|unki|"
    r"unke|inka|inki|inke|kiska|kiski|kiske|sabka|"
    r"sabki|sabke|kisi|ka|ki|ke|ghar|liye|my|your|"
    r"yours|mine|his|hers|ours|theirs|the|wala|wali|"
    r"wale|yeh|ye|woh|wo|paas|pass|hai|is|है|हैं)\s+){1,5}))?"
    r"\s*(?P<sep2>is|hai|hain|thi|tha|the|was|were|are|है|हैं|थी|था|matlab|मतलब|->|=>|~>|<<|<|\.{2,}|>>|:|=|~|-|\||/|;)?\s*['\"]?"
    r"(?P<val>[^\s'\"]{3,})",
    re.IGNORECASE)
_BENIGN_VALUES = {
    "field", "fields", "manager", "reset", "page", "screen",
    "box", "input", "required", "policy", "forgot", "change",
    # "wifi ka password badal do" is a change request, not a
    # disclosed value (round58 secret-refused it).
    "badal", "badlo", "badalna", "badal-do", "save", "saved-password",
    "the", "a", "my", "your", "is", "hai", "है", "हैं", "correct",
    "wrong", "empty", "saved", "set", "configured", "status",
    # "secret plan/mission/recipe" names a thing, not a value.
    "plan", "plans", "mission", "project", "recipe", "sauce",
    "ingredient", "ingredients", "weapon", "level", "room",
    # "token count/limit/budget", "session expired/ended",
    # "cookie policy/settings/consent", "credentials manager":
    # the label names a concept, the next word is not a value.
    "count", "counts", "limit", "limits", "budget", "usage",
    "price", "cost", "expired", "invalid", "refresh", "revoked",
    "ended", "started", "timeout", "settings",
    "consent", "banner", "notice", "store", "file",
    # "verification code pending/sent/failed", "auth code
    # attempts": the code's state, not its value.
    "pending", "failed", "sent", "received", "generated",
    "expires", "expiry", "attempts", "attempt", "screening",
    "bhool", "bhul", "yaad", "nahi", "nahin",
    # "secret key rotation/management/generation" names a
    # practice, not a value.
    "rotation", "management", "generation", "sharing",
    "id", "name", "naam", "type", "length", "window",
    "based", "auth",
    # Question/definition shapes: "cvv kya hota hai",
    # "security code wala page kholo", "cvv full form" ask
    # about the label; the next word is not a value.  A real
    # digit/word-digit value after such a word is still
    # caught by the labelled-code scanner below.
    "kya", "wala", "wali", "wale", "hota", "hoti", "hote",
    "kaise", "kahan", "kab", "kyun", "kyu", "matlab",
    "meaning", "definition", "full", "samjhao", "explain",
    "mera", "meri", "mere", "uska", "uski", "iska", "iski",
    "hamara", "hamari", "hamare", "humara", "humari",
    "humare", "unka", "unki", "unke", "inka", "inki",
    "inke", "kiska", "kiski", "kiske",
    # A possessive with no value after it ("password hai
    # tumhara", "password is mine") states no secret; the
    # same word as filler before a real value is consumed
    # by the filler lane above and the value still masks.
    "tumhara", "tumhari", "tumhare", "aapka", "aapki",
    "aapke", "tera", "teri", "tere", "apna", "apni",
    "apne", "yours", "mine", "his", "hers", "ours",
    "theirs", "sabka", "sabki", "sabke", "kisi",
    # Prohibition with no value ("password kisi ka mat
    # batao") states no secret.
    "mat",
    # UI nouns after the label name a control, not a value:
    # "password wala option kahan hai", "password option
    # kholo" ask about the setting, they disclose nothing.
    "option", "options", "button", "tab", "link", "menu",
    # "password guide padho" / "recovery code guide" name a
    # document about the label, not a disclosed value.
    "guide", "tutorial", "help", "manual", "documentation",
    # "passwords list dikhao" names a list to show, not a value.
    "list", "lists", "dikhao", "show",
    "icon", "section", "setting", "toggle", "checkbox",
    "prompt", "dialog",
    # State words after a prose separator describe the
    # credential, they are not its value ("password is
    # important/missing", "otp galat hai" shapes), and a
    # field name after a list separator is not a value
    # ("password / username dono chahiye").
    "important", "missing", "galat", "sahi", "zaroori",
    "batao", "bataiye", "bata",
    "zaruri", "username", "code",
    # "2fa enabled", "totp disabled", "mfa on/off" state
    # whether the factor exists, not its value.
    "enabled", "disabled", "on", "off", "active",
    "inactive"}
# Bare credential shapes regardless of label.
_BARE = [
    re.compile(r"\b(?:sk|nvapi|gh[pousr]|github_pat|xox[baprs]|glpat|dop_v1|pypi|npm|hf|whsec|rk_live|sk_live|xai|pplx|r8|gsk)[-_][A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bSG\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bya29\.[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bdapi[0-9a-fA-F]{32}\b"),  # Databricks PAT
    re.compile(r"\bAIza[A-Za-z0-9_\-]{20,}\b"),
    # JWT: three base64url segments, header starts eyJ.
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"
               r"\.[A-Za-z0-9_\-]{4,}\b"),
    # URL userinfo: scheme://user:password@host -- the password
    # is a credential wherever the URL travels.
    re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/@:]*:[^\s/@]+@",
               re.IGNORECASE),
    # Whole PEM block first: masking only the header left the
    # base64 key body visible.
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?"
               r"-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----", re.DOTALL),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{8,}", re.IGNORECASE),
    # HTTP Basic credentials are base64 user:password.
    re.compile(r"\bBasic\s+[A-Za-z0-9+/]{8,}={0,2}\b",
               re.IGNORECASE),
    # Signed-URL / callback query credentials under names the
    # label lane does not own (auth/sig/signature/...).
    re.compile(r"[?&#](?:auth|sig|signature|access[_-]?key|"
               r"secret[_-]?key|x-amz-signature|"
               r"x-goog-signature|secret|client[_-]?secret|"
               r"access[_-]?token|refresh[_-]?token|id[_-]?token|"
               r"auth[_-]?token|token|password|passwd|api[_-]?key|"
               r"apikey|session(?:[_-]?id)?|sid|connect\.sid|"
               r"code)=[^&\s#'\"]+", re.IGNORECASE),
    # Authorization schemes beyond Bearer/Basic (Digest params,
    # Negotiate/NTLM blobs, AWS SigV4 Signature=) are credentials
    # for the whole header line.
    re.compile(r"(?i)\b(?:proxy-)?authorization:\s*"
               r"(?:basic|bearer|digest|negotiate|ntlm|token|"
               r"apikey|aws4-hmac-sha256|hmac|oauth|signature|"
               r"sigv4|aws)\b[^\r\n]*"),
    # Glued credential assignment names with no label word
    # boundary to catch (Azure AccountKey/SharedAccessKey/
    # SharedAccessSignature, libpq sslpassword/sslkey,
    # camelCase accessKey/privateKey/clientSecret).
    re.compile(r"(?i)\b(?:accountkey|sharedaccesskey|"
               r"sharedaccesssignature|sslpassword|sslkey|"
               r"accesskey|privatekey|clientsecret|"
               r"connectionstring)\s*[:=]\s*[^\s,;]+"),
    re.compile(r"(?i)\b(?:secret[_-]?key[_-]?base|pgpassword|"
               r"mysql[_-]?pwd)\s*[:=]\s*[^\s,;]+"),
    # Command-line credential flags: curl -u/--user user:pass,
    # sshpass -p pass.
    re.compile(r"(?i)\bcurl\b[^\r\n]*?(?:--user(?:=|\s+)|-u\s*)"
               r"[^\s:]+:[^\s]+"),
    re.compile(r"(?i)\bsshpass\s+-p\s*[^\s]+"),
    re.compile(r"(?i)\bconnect\.sid=[^\s;,]+"),
    # A Cookie header carries every cookie, not just the first
    # label value.
    re.compile(r"(?i)\b(?:set-)?cookies?:\s*[^\r\n]+"),
    re.compile(r"\b(?:\d[ -]?){13,19}\b"),  # card-like digit runs
]
_PEM_BLOCK = next(p for p in _BARE if "PRIVATE KEY" in p.pattern
                  and ".*?" in p.pattern)
# Literal prefilter gates (speed28): every lane below
# requires a label/shape literal, so absence of all of a
# lane's literals is exactly "this lane cannot match" and
# its regex never scans the text.  Presence only ever
# falls through to the unchanged pattern -- a gate can
# skip work, never a verdict.  Long clean text otherwise
# paid ~7ms per contains_secret/redact across ~35 scans.
# crazy104: one compiled alternation scan per gate tuple
# instead of a Python `in` per literal (~120 checks per
# short label across the lanes).  any(lit in low) is
# exactly a search for the escaped alternation; presence
# still only falls through to the unchanged lane.
_GATE_RES: dict = {}


def _gate_re(literals):
    pattern = _GATE_RES.get(literals)
    if pattern is None:
        pattern = re.compile(
            "|".join(re.escape(lit) for lit in literals))
        if len(_GATE_RES) < 64:
            _GATE_RES[literals] = pattern
    return pattern


def _any_literal(low: str, literals) -> bool:
    if not literals:
        return False
    return _gate_re(literals).search(low) is not None


# One gate tuple per _BARE pattern, same order; a missing
# entry (pattern added without a gate) fails open.
_BARE_GATES = (
    ("sk-", "sk_", "nvapi", "ghp-", "ghp_", "gho-", "gho_",
     "ghu-", "ghu_", "ghs-", "ghs_", "ghr-", "ghr_",
     "github_pat", "xox", "glpat", "dop_v1", "pypi", "npm",
     "hf-", "hf_", "whsec", "rk_live", "sk_live", "xai",
     "pplx", "r8-", "r8_", "gsk"),
    ("sg.",), ("ya29.",), ("akia",), ("dapi",), ("aiza",),
    ("eyj",), ("://",), ("-----begin",), ("-----begin",),
    ("bearer",), ("basic",), ("=",), ("authorization:",),
    ("accountkey", "sharedaccess", "sslpassword", "sslkey",
     "accesskey", "privatekey", "clientsecret",
     "connectionstring"),
    ("secret_key_base", "secret-key-base", "secretkeybase",
     "pgpassword", "mysql_pwd", "mysql-pwd", "mysqlpwd"),
    ("curl",), ("sshpass",), ("connect.sid=",), ("cookie",),
    ("<digit>",),
)


def _bare_gate_open(gate, low) -> bool:
    # low is None for non-ASCII text (literal gates are
    # ASCII-only; IGNORECASE folds like long-s must not
    # close a gate): fail open, scan every pattern.
    if gate is None or low is None:
        return True
    if "<digit>" in gate:
        if not low.isascii() or _DIGIT_RE.search(low):
            return True
        gate = tuple(lit for lit in gate if lit != "<digit>")
        if not gate:
            return False
    return _gate_re(gate).search(low) is not None


_DIGIT_RE = re.compile(r"[0-9]")
# Every _LABEL alternative contains one of these.
_LABEL_GATE = (
    "pass", "pwd", "pin", "otp", "one-time", "one time",
    "\u092a\u093e\u0938\u0935\u0930\u094d\u0921",
    "secret", "security", "api", "access", "auth",
    "bearer", "private", "seed", "mnemonic", "recovery",
    "code", "totp", "2fa", "mfa", "card", "peeche",
    "pichhe", "back", "atm", "backup", "cvv", "cvc",
    "token", "session", "cookie", "credential",
    "ओटीपी", "गुप्त", "सत्यापन", "पडताळणी", "सुरक्षा",
    "रिकवरी", "बैकअप")
_PHRASE_GATE = ("seed", "mnemonic", "recovery", "pass",
                "secret", "security", "backup")
_SPACED_GATE = ("otp", "pin", "cvv", "cvc", "passcode",
                "one-time", "one time", "code")
_LABEL_ONLY = re.compile(
    r"(?<![A-Za-z0-9])" + _LABEL + r"(?![A-Za-z0-9])",
    re.IGNORECASE)
# Label-colon key shape: a context/possessive + key
# + colon/equals + value.  Bare "key" is
# not a secret label by itself ("answer key: ...",
# "piano key: C", "key points: ...", "house key: brass"
# name ordinary things), so this lane needs either a
# credential context noun (vpn/wifi/ssh/server/...) or a
# credential-shaped value (letter+digit, mixed case, or
# symbol-bearing) after a colon/equals, and known benign
# contexts (answer/piano/house/car/door/keyboard/music)
# never match however the value looks.
_KEY_BENIGN_CONTEXT = {
    "answer", "piano", "house", "car", "door", "room",
    "keyboard", "music", "song", "map", "legend", "hotel",
    "locker", "gate", "bike", "scooter", "public"}
_KEY_CRED_CONTEXT = {
    "vpn", "wifi", "wi-fi", "ssh", "gpg", "pgp",
    "encryption", "signing", "webhook", "security",
    "access", "auth", "login",
    "server", "master", "recovery", "private", "account",
    "admin", "database", "db", "aws", "azure", "github",
    "google", "api", "app", "client", "network", "router",
    "modem", "hotspot", "broadband", "internet"}
# Separators are the same disclosure in every spelling:
# colon/equals ("vpn key: X"), dash ("vpn key - X"), the
# copula frame ("wifi ki key hai X", "meri key hai X"),
# and the other separator class people actually type:
# arrow/pipe/slash/semicolon ("vpn key -> X", "wifi key
# | X", "router key / X", "modem key; X"), English copula
# and definition frames ("hotspot key is X", "wifi key
# matlab X"), and the mixed frames either side of the
# filler ("key hai mera wala - X", "key \u2014 hai X",
# "key hai wifi ki X": a surface+ki compound after the
# copula is filler, the value follows it).  Benign
# contexts and plain/state values are filtered by
# _key_value_is_secret exactly as for the colon shape
# ("house key - brass", "key hai success ki", "wifi key
# is important", "wifi key matlab kya hota hai", "meri
# key hai kho gayi" stay ordinary).
_KEY_SEP_SYMBOL = r"(?:->|=>|~>|<<|<|\.{2,}|>>|[:=~]|[-\u2013\u2014]|\||/|;)"
_KEY_SEP_WORD = (r"(?:hai|hain|thi|tha|the|is|was|were|are|matlab|"
                 r"\u0939\u0948|\u0939\u0948\u0902|\u092e\u0924\u0932\u092c)")
_KEY_LABEL_VALUE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?P<ctx>(?:[A-Za-z][A-Za-z0-9_-]*\s+){0,4}?)"
    r"key(?:\s+(?:wala|wali|wale))?(?:\s*(?P<sep>" + _KEY_SEP_SYMBOL + r")\s*"
    r"(?:" + _KEY_SEP_WORD + r"(?:\s+|\s*" + _KEY_SEP_SYMBOL
    + r"\s*))?"
    r"|\s+(?P<sepw>" + _KEY_SEP_WORD + r")"
    r"(?:\s+|\s*" + _KEY_SEP_SYMBOL + r"\s*)"
    r"(?:" + _KEY_SEP_SYMBOL + r"\s*)?"
    r"|\s+(?=['\"]))"
    # Filler: possessive/wala words, or a noun+ka/ki/ke
    # compound naming whose key it is ("key hai wifi ki
    # X", "key is office ki X"), then an optional second
    # separator ("key hai mera wala - X").
    r"(?P<filler>(?:(?:mera|meri|mere|uska|uski|iska|iski|tumhara|"
    r"tumhari|aapka|aapki|tera|teri|apna|apni|hamara|"
    r"hamari|wala|wali|wale|my|your|the)\s+"
    r"|[A-Za-z][A-Za-z0-9_-]*\s+(?:ka|ki|ke|wala|wali|wale)\s+){0,3})"
    r"(?:" + _KEY_SEP_SYMBOL + r"\s*)?"
    r"['\"]?(?P<val>[^\s'\",;|]{3,})",
    re.IGNORECASE)
# State/definition words after a key separator describe
# the key, they are not its value, however credential the
# context ("wifi key is important/missing", "wifi key
# hai galat", "key matlab chaabi").  A credential-shaped
# value is never one of these plain words.
_KEY_STATE_VALUES = {
    "important", "missing", "wrong", "correct", "valid",
    "invalid", "expired", "changed", "required", "needed",
    "necessary", "essential", "strong", "weak", "long",
    "short", "new", "old", "same", "different",
    "available", "unavailable", "working", "broken",
    "lost", "stolen", "duplicate", "original", "personal",
    "shared", "hidden", "visible", "safe", "secure",
    "easy", "hard", "simple", "complex", "secret",
    "private", "public", "galat", "sahi", "zaroori",
    "zaruri", "kho", "gayi", "gaya", "banwani", "chaabi",
    "chabi", "mehnat", "success", "username", "settings",
    "option", "options", "kya", "hota", "hoti", "matlab",
    "darwaza", "darwaja", "gate", "taala", "tala",
    "meaning", "password", "passcode", "code"}
_KEY_LABEL_BARE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?P<ctx>(?:[A-Za-z][A-Za-z0-9_-]*\s+){0,4}?)"
    r"key\s+(?P<val>[^\s'\",;]{6,})",
    re.IGNORECASE)


def _key_value_is_secret(m: re.Match, *, bare: bool) -> bool:
    ctx_words = [w.lower() for w in
                 re.findall(r"[A-Za-z][A-Za-z0-9_-]*",
                            m.group("ctx") or "")]
    if any(w in _KEY_BENIGN_CONTEXT for w in ctx_words):
        return False
    # "key points:" / "key features:" -- the word after
    # key is a noun heading, the colon belongs to it.
    val = m.group("val").strip(".,;")
    if val.lower() in _BENIGN_VALUES or val.lower() in (
            "points", "features", "benefits", "takeaways",
            "findings", "results", "words", "terms") or (
            not bare and val.lower() in _KEY_STATE_VALUES):
        return False
    # A surface named in the filler ties the value the
    # same way ("key hai router wala sunshine", "key hai
    # wifi ki sunshine"): the context need not precede
    # the word key.
    filler_words = [w.lower() for w in re.findall(
        r"[A-Za-z][A-Za-z0-9_-]*",
        m.groupdict().get("filler") or "")]
    # A surface trailing the value ties it too ("key wali
    # hai sunshine router ki").
    tail_words = [w.lower() for w in re.findall(
        r"[A-Za-z][A-Za-z0-9_-]*",
        m.string[m.end("val"):m.end("val") + 32])][:3]
    if any(w in _KEY_BENIGN_CONTEXT for w in tail_words):
        return False
    cred_ctx = any(w in _KEY_CRED_CONTEXT
                   for w in ctx_words + filler_words
                   + tail_words)
    if bare and not cred_ctx:
        return False
    if cred_ctx:
        return True
    # Generic/possessive context ("meri key: ...",
    # "office ki key: ..."): the value itself must look
    # like a credential, not a plain word.
    has_digit = any(c.isdigit() for c in val)
    has_alpha = any(c.isalpha() for c in val)
    mixed_case = any(c.islower() for c in val) and \
        any(c.isupper() for c in val)
    symbol = any(c in val for c in "!@#$%^&*_+.-")
    return len(val) >= 6 and (
        (has_digit and has_alpha)
        or (mixed_case and len(val) >= 8)
        or (symbol and has_alpha and len(val) >= 8))


# Reverse frame: the value comes first and the label
# closes the sentence ("<value> hai meri wifi key",
# "<value> thi purani router key", "<value> is my
# password").  A credential-shaped leading token tied by
# a possessive or credential context is a value, and so
# is a plain word tied to a strong label ("sunshine hai
# mera password", "'sunshine' hai mera wifi password",
# "moonlight hai meri wifi key"): the possessive/surface
# tie is what separates it from ordinary predications
# ("mehnat hai meri kamyabi ki key", "success hai meri
# key", "khushi hai mera secret") which stay prose.
_REVERSE_SECRET = re.compile(
    r"(?<![A-Za-z0-9])(?P<val>[A-Za-z0-9][A-Za-z0-9!@#$%^&*_+.-]{2,})"
    r"['\"]?\s+(?:hai|hain|thi|tha|the|is|was|were|are|"
    r"\u0939\u0948|\u0925\u0940|\u0925\u093e)\s+"
    r"(?P<ctx>(?:[A-Za-z][A-Za-z0-9_-]*\s+){0,4}?)"
    r"(?P<label>key|password|passwd|passcode|passphrase|"
    r"otp|pin|token|secret)(?![A-Za-z0-9])",
    re.IGNORECASE)
_REVERSE_POSSESSIVE = {
    "mera", "meri", "mere", "uska", "uski", "iska",
    "iski", "tumhara", "tumhari", "aapka", "aapki",
    "tera", "teri", "apna", "apni", "hamara", "hamari",
    "my", "your", "his", "her", "our", "their", "the",
    "purani", "purana", "nayi", "naya", "old", "new"}


def _reverse_spans(text: str):
    if not _any_literal(text.lower(), (
            "key", "password", "passwd", "passcode",
            "passphrase", "otp", "pin", "token", "secret")):
        return []
    spans = []
    for m in _REVERSE_SECRET.finditer(text):
        val = m.group("val").strip(".,;")
        ctx = [w.lower() for w in re.findall(
            r"[A-Za-z][A-Za-z0-9_-]*", m.group("ctx") or "")]
        if any(w in _KEY_BENIGN_CONTEXT for w in ctx):
            continue
        label = m.group("label").lower()
        # Possessive may also trail the label ("sunshine
        # hai password mera").
        tail = [w.lower() for w in re.findall(
            r"[A-Za-z][A-Za-z0-9_-]*",
            text[m.end("label"):m.end("label") + 24])]
        poss = any(w in _REVERSE_POSSESSIVE
                   for w in ctx + tail[:2])
        cred = any(w in _KEY_CRED_CONTEXT for w in ctx)
        tied = poss or cred or label != "key"
        if not tied:
            continue
        has_digit = any(c.isdigit() for c in val)
        has_alpha = any(c.isalpha() for c in val)
        mixed = any(c.islower() for c in val) and \
            any(c.isupper() for c in val)
        symbol = any(c in val for c in "!@#$%^&*_+.-")
        cred_shaped = len(val) >= 6 and (
            (has_digit and has_alpha)
            or (mixed and len(val) >= 8)
            or (symbol and has_alpha and len(val) >= 8)
            or (val.isdigit() and label in (
                "otp", "pin", "passcode")))
        # Plain-word value: only when a strong label or a
        # named surface ties it, and the word is not a
        # state/prose word describing the credential.
        plain = val.isalpha() and len(val) >= 3 and \
            val.lower() not in _KEY_STATE_VALUES and \
            val.lower() not in _BENIGN_VALUES and \
            val.lower() not in (
                "mehnat", "kamyabi", "success", "khushi",
                "pyaar", "mohabbat", "zindagi", "duniya",
                "yeh", "ye", "woh", "wo", "kya", "nahi",
                "bhool", "gaya", "gayi", "yaad", "mera",
                "meri", "tumhara", "uska", "iska") and (
                (label in ("password", "passwd",
                           "passcode", "passphrase")
                 and (poss or cred))
                or (label == "key" and cred))
        if cred_shaped or plain:
            spans.append((m.start("val"), m.end("val")))
    return spans


def _key_label_spans(text: str):
    spans = []
    if "key" in text.lower():
        for bare, pattern in ((False, _KEY_LABEL_VALUE),
                              (True, _KEY_LABEL_BARE)):
            for m in pattern.finditer(text):
                if _key_value_is_secret(m, bare=bare):
                    spans.append((m.start("val"),
                                  m.end("val")))
    spans.extend(_reverse_spans(text))
    return spans
# Labels whose value is a numeric code by definition: glued
# digits after one of these ("otp123456", "pin4821") are the
# code itself, unlike a glued identifier (see _match_is_benign).
_NUMERIC_CODE_LABELS = {"pin", "otp", "cvv", "cvc", "passcode",
                        "onetimecode", "authcode",
                        "authenticationcode", "verificationcode",
                        "logincode", "signincode", "securitycode",
                        "accesscode", "2facode", "twofactorcode",
                        "recoverycode", "secretcode",
                        "securitynumber", "securityvalue",
                        "cardsecuritycode",
                        "cardsecuritynumber",
                        "cardsecurityvalue",
                        "cardverificationcode",
                        "cardverificationnumber",
                        "cardverificationvalue", "atmpin"}


_BARE_NOUN_LABELS = ("token", "session", "cookie", "credential")


def _match_is_benign(m: re.Match) -> bool:
    """Label+word that names a concept, not a secret value.
    Shared by contains_secret and redact so they never drift."""
    sep, val = m.group("sep"), m.group("val")
    # "password length: 12": the value token carries the
    # colon that belongs to the metadata noun after it.
    clean = val.lower().strip(",.;:)]}>")
    if m.start("val") == m.end("label"):
        # Label and value glued into one word ("label123",
        # "secretary", "cookie123", "session2026") name a
        # thing/marker, they do not disclose a value: a real
        # disclosure separates label and value with space or
        # a separator ("token: abc...", "token abc...").
        # Exception: numeric-code labels, where glued digits
        # are the code ("otp123456", "pin4821", "cvv123").
        label_key = re.sub(r"[^a-z]", "", m.group("label").lower())
        if not (label_key in _NUMERIC_CODE_LABELS
                and clean.isdigit()):
            return True
    if clean in _BENIGN_VALUES:
        return True
    _label_low = m.group("label").lower()
    _tail = m.string[m.end():].strip().lower()
    if sep and sep.lower() in ("matlab", "\u092e\u0924\u0932\u092c") \
            and clean.isalpha() and (
                clean in ("gupt", "gupth", "surakshit",
                          "chhupa", "chupa", "rahasya")
                or re.match(r"(?:shabd|word|code|"
                            r"\u0936\u092c\u094d\u0926)\b",
                            _tail)):
        # Definition frame: "password matlab gupt shabd"
        # explains the word; it states no value.  A
        # digit/symbol-bearing token after matlab is
        # still a disclosed value.
        return True
    if clean in ("late", "der", "delayed", "jaldi",
                 "slow", "fast") and _label_low.startswith(
                     ("otp", "pin", "cvv", "cvc",
                      "passcode", "one")) or (
            clean in ("late", "delayed")
            and "code" in _label_low):
        # Arrival state of a code ("otp is late aaya"),
        # not its value.
        return True
    if clean in ("baat", "baatein", "raaz", "kahani",
                 "plan") and _label_low.startswith("secret"):
        # "secret hai ye baat" names the matter, no value.
        return True
    if clean in ("beech", "bich", "andar", "between") \
            and _label_low.startswith("secret"):
        # "secret hai hum dono ke beech" names where the
        # matter sits, no value is stated.
        return True
    if clean in ("kal", "parso", "parson", "tomorrow", "aayega", "aayegi",
                 "aayenge", "aayega.", "subah", "shaam",
                 "raat") and (
            _label_low.startswith(("otp", "pin", "cvv",
                                   "cvc", "passcode", "one"))
            or "code" in _label_low) and re.search(
            r"\b(?:aayega|aayegi|aayenge|aana|aa\s+raha|"
            r"aa\s+rahi|will\s+come|kal|tomorrow)\b",
            _tail + " " + clean) and not re.search(
            r"\b(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{6,}\b",
            _tail):
        # Future arrival of a code ("otp >> kal aayega
        # shayad", "otp kal subah aayega") states when it
        # comes, not its value.
        return True
    if clean in ("metro", "bus", "train", "railway",
                 "parking", "canteen", "game", "arcade",
                 "toll", "entry") and _label_low.startswith(
                     "token"):
        # Physical token ("token hai mere paas metro
        # ka"); a credential-shaped token after the
        # same filler still masks.
        return True
    if clean in ("jeb", "pocket", "bag", "purse",
                 "wallet", "ghar", "table", "desk") \
            and _label_low.startswith("token") \
            and re.search(r"\b(?:mein|me|par|metro|bus|"
                          r"train|wala|wali)\b", _tail) \
            and not re.search(
                r"\b(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{6,}\b",
                _tail):
        # Physical token location ("token hai jeb mein
        # metro wala") names where it sits, no value.
        return True
    # Hyphenated concept names ("secret-recipe.txt",
    # "password-manager-guide.txt", "token-count-report")
    # name a document/topic; the first component is a
    # benign concept noun and the rest is plain words.
    _compound = re.split(r"[-_.]", clean)
    if len(_compound) > 1 and _compound[0] in (
            "recipe", "sauce", "manager", "guide",
            "policy", "reset", "field", "count", "limit",
            "plan", "mission", "project", "level",
            "room", "ingredient", "ingredients") and all(
            part.isalpha() for part in _compound if part):
        return True
    if clean in ("shirt", "kapda", "kapde", "board",
                 "map", "kagaz", "paper", "wall", "diwar",
                 "notice", "cloth", "dress") and \
            _label_low.endswith("pin"):
        # Physical pin ("pin hai shirt par").
        return True
    _ftoks = (m.groupdict().get("filler") or "").split()
    if clean in ("film", "movie", "movies", "kahani",
                 "story", "stories", "kissa", "gaana",
                 "song", "book", "kitab") and _ftoks:
        # "secret unki film dekho", "secret unki kahani
        # sunao": a possessive + media/story noun names a
        # work, not a stated value.
        return True
    label = m.group(0)[:3].lower()
    _filler_tokens = (m.groupdict().get("filler") or "").split()
    # Possessive/article filler alone ("token mera wala
    # economy", "cookie mera wala chocolate") is prose; a
    # separator or a value-announcing filler (number/code/
    # batao) is what makes the next token a stated value
    # for the weak labels below.  Strong labels (password
    # and kin) need no such proof.
    _strong = bool(sep or m.groupdict().get("sep2")) or bool(
        set(_filler_tokens) & {"number", "code", "value",
                               "num", "batao", "bataiye"}) or (
        # "token hamara hai <value>": possessive + copula
        # filler announces the value exactly like a
        # separator, however short/plain the value looks.
        bool(set(_filler_tokens) & {"hai", "is", "है", "हैं"})
        and bool(set(_filler_tokens) & {
            "mera", "meri", "mere", "uska", "uski", "uske",
            "iska", "iski", "iske", "tumhara", "tumhari",
            "tumhare", "aapka", "aapki", "aapke", "tera",
            "teri", "tere", "apna", "apni", "apne", "hamara",
            "hamari", "hamare", "humara", "humari", "humare",
            "unka", "unki", "unke", "inka", "inki", "inke",
            "sabka", "sabki", "sabke", "kisi",
            "my", "your", "yours", "mine", "his", "hers",
            "ours", "theirs"})
        # Noun+ka compound + copula ("token ghar ka hai
        # <value>") announces the value the same way.
        or bool(set(_filler_tokens) & {"hai", "is", "है", "हैं"})
        and bool(set(_filler_tokens) & {"ka", "ki", "ke"}))
    if m.group("label").lower().endswith("pin") and \
            (clean == "code" or "code" in _filler_tokens
             and (re.fullmatch(r"\d{6}", clean)
                  or (re.fullmatch(r"\d{3}", clean)
                      and re.match(r"[ \-]\d{3}\b",
                                   m.string[m.end():])))):
        # Postal "pin code 411001" / "411 001" (also via
        # the filler lane) names an address field, not a
        # credential; masking only the first group would
        # also misstate it as one.
        return True
    if not _strong and not _filler_tokens \
            and label in ("pwd", "pin") and \
            not re.fullmatch(r"\d{3,}", val.strip(",.;")):
        # "env:PWD,cat:0" scope label; a bare numeric value
        # after pin/pwd ("pin 4821") is a credential.
        return True
    if not _strong and m.group("label").lower().startswith(
            _BARE_NOUN_LABELS):
        # Bare noun + ordinary word ("token economy",
        # "cookie chocolate", "session tomorrow") is prose.
        # Without a separator the value itself must look
        # credential-shaped: digits, length, or separators.
        v = val.strip(",.;")
        if not (any(c.isdigit() for c in v) or len(v) >= 10
                or (len(v) >= 8 and any(c in v for c in "._-"))):
            return True
    return False


# Multi-word secret values: a seed/mnemonic/recovery phrase or
# passphrase is every following word, not just the first one the
# single-token label rule would mask ("seed phrase alpha bravo
# charlie" must not leave "bravo charlie" behind).  The value
# runs to the end of the sentence; over-masking trailing prose
# after a stated phrase is the safe direction.  Its benign set
# is narrower than _BENIGN_VALUES: "passphrase correct horse"
# states a value even though "password correct" is a verdict.
_PHRASE_SECRET = re.compile(
    r"(?<![A-Za-z0-9])(?P<label>seed phrase|mnemonic(?: phrase)?|"
    r"recovery phrase|passphrase|pass[ _-]?phrase|"
    # Recovery/backup codes are multi-group values too:
    # "recovery codes are ABCD EFGH" masked only ABCD.
    r"(?:recovery|backup) codes?|"
    r"(?:secret|security)[ _-]?answer)"
    r"\s*(?:is|hai|are|है|हैं|:|=|-)?\s*['\"]?"
    r"(?P<val>[^\s'\".,;!?]{3,}(?:\s+[^\s'\".,;!?]+)*)",
    re.IGNORECASE)
_PHRASE_BENIGN = {
    "policy", "field", "fields", "manager", "reset", "page",
    "screen", "box", "input", "required", "forgot", "change",
    "settings", "status", "expired", "invalid", "the", "a",
    "important", "missing", "needed", "saved",
    "guide", "tutorial", "help", "manual", "documentation",
    "my", "your", "is", "hai", "है", "हैं"}


# Spaced-digit codes: "auth code <spaced digits>", "otp <spaced digits>".
# Dictation/OCR spaces the digits of a one-time code; the
# single-token label rule sees a 1-char value and misses it, so
# the code queued/displayed verbatim.  Labelled only (bare
# spaced digits are counting/a phone fragment), >=4 digits.
_SPACED_CODE = re.compile(
    r"(?<![A-Za-z0-9])(?P<label>otp|pin|cvv|cvc|passcode|"
    r"one[- ]time (?:code|password)|"
    r"(?:auth|authentication|verification|login|sign[- ]?in|"
    r"security|access|2fa|two[- ]?factor|recovery|secret)"
    r"[ _-]?code)"
    r"\s*(?:is|hai|are|है|हैं|:|=|-)?\s*"
    r"(?P<val>\d(?:[ .\-]\d){3,})",
    re.IGNORECASE)
# Card security codes are naturally 3 digits (4 for some
# cards): the >=4-digit spaced rule above missed exactly the
# common shape, so a dictated CVV queued/displayed verbatim.
# Scoped to the card-code labels only -- a 3-digit spaced run
# after otp/pin stays below the code threshold, and bare
# spaced digits are still counting, not a secret.
_SPACED_CARD_CODE = re.compile(
    r"(?<![A-Za-z0-9])(?P<label>cvv|cvc|security[ _-]?code|"
    r"card[ _-]?(?:security|verification)[ _-]?code)"
    r"\s*(?:is|hai|are|है|हैं|:|=|-)?\s*"
    r"(?P<val>\d(?:[ .\-]\d){2,3})(?![ .\-]\d)",
    re.IGNORECASE)
# Glued password value: "mera password<value> hai" discloses the
# value glued to the label.  Shape alone is not enough --
# "password<value> naam ki file" / a .txt name name a file,
# "passwords"/"passwordless" are ordinary words -- so a
# disclosure needs a possessive before it or a copula/end
# right after it, and never a filename context.
_GLUED_PASSWORD = re.compile(
    r"(?:(?P<poss>mera|meri|mere|my|uska|uski|iska|iski|"
    r"tumhara|tumhari|aapka|aapki|tera|teri|your|hamara|"
    r"hamari|hamare|humara|humari|humare|unka|unki|"
    r"inka|inki|sabka|sabki|sabke|"
    r"kisi\s+(?:ka|ki|ke)|"
    # Multi-word possessive before a glued value is the
    # same disclosure ("us ladke ka password<value> hai",
    # "mere bade bhai ka password<value>").
    r"(?:[a-z]+\s+){1,4}(?:ka|ki|ke)|"
    r"(?:hamare\s+)?ghar\s+ka|our|his|her|their)\s+)?"
    r"(?<![A-Za-z0-9])(?P<label>password|passwd|passphrase)"
    r"(?P<val>[A-Za-z0-9][A-Za-z0-9!@#$%^&*_\-]{1,})"
    r"(?P<tail>\s+(?:hai|hain|is|है|हैं)\b|\s*[:=]|\s*$)",
    re.IGNORECASE)
_GLUED_BENIGN_SUFFIX = (
    "s", "less", "manager", "field", "fields", "reset",
    "policy", "screen", "page", "box", "input", "required",
    "forgot", "change", "status", "length", "strength")


def _glued_password_match(text: str):
    # Literal gate (speed round): the pattern requires a
    # password/passwd/passphrase label, but its optional
    # possessive prefix backtracks quadratically over a long
    # unspaced token when no label exists (~0.6s on 5k chars).
    low = text.lower()
    if "password" not in low and "passwd" not in low \
            and "passphrase" not in low:
        return None
    for m in _GLUED_PASSWORD.finditer(text):
        val = m.group("val").lower()
        if val in _GLUED_BENIGN_SUFFIX or val.startswith(
                ("less", "manager")):
            continue
        if not (m.group("poss") or m.group("tail").strip()):
            continue
        return m
    return None


def _phrase_match_is_secret(m: re.Match) -> bool:
    first = m.group("val").split()[0].lower().strip(",.;")
    return first not in _PHRASE_BENIGN



# Labelled numeric codes in every dictated shape: spaced
# digits with any spacing ("cvv  2  4  6"), filler words
# between label and value ("cvv number hai 381", "pin batao
# 4821"), and word-digits ("pin nau aath saat chhe", "otp
# four eight two one", mixed "pin 4 aath 2 1").  Card-code
# labels accept 3+ digits (a CVV is 3); other code labels
# need 4+, so counting after a label stays ordinary.  The
# postal exception is preserved: "pin code 411001" (pin +
# code + 6 digits) is an address field, never a credential.
_CARD_CODE_LABEL = (
    r"cvv|cvc|card[ _-]?(?:security|verification)[ _-]?"
    r"(?:code|number|value)|security[ _-]?"
    r"(?:code|number|value)|"
    r"(?:card\s+ke\s+)?(?:peeche|pichhe|back"
    r"(?:\s+side)?)(?:\s+(?:wala|wali|likha"
    r"(?:\s+hua)?|par\s+likha))?\s+(?:code|number)")
_OTHER_CODE_LABEL = (
    r"atm\s+pin|pin|otp|passcode|one[- ]time "
    r"(?:code|password)|(?:auth|authentication|"
    r"verification|login|sign[- ]?in|access|2fa|"
    r"two[- ]?factor|recovery|secret)[ _-]?code|"
    # Bare "code <6 digits>" is an OTP shape (crazy129:
    # zero-width-split "code 482<zwsp>910" normalised to it);
    # the 6-digit floor + postal guard in the span scanner
    # keep years and pin codes ordinary.
    r"code")
_DIGIT_WORD = (
    r"zero|one|two|three|four|five|six|seven|eight|nine|"
    r"shunya|sifar|ek|do|teen|tin|chaar|char|paanch|panch|"
    r"chhe|chhah|saat|aath|nau|"
    r"शून्य|एक|दो|तीन|चार|पाँच|पांच|छह|सात|आठ|नौ")
_CODE_FILLER = (
    # Multi-word possessive compounds are filler for codes
    # too ("otp us ladke ka hai <digits>", "pin office
    # walo ka hai <digits>"), in sync with _SECRET_VALUE.
    r"(?:\s*(?::|=|-)\s*"
    r"|\s+(?:[a-z]+\s+){1,4}(?:ka|ki|ke|wala|wali|wale)\b"
    r"|\s+(?:number|code|value|num|"
    r"hai|is|are|है|हैं|kya|batao|bataiye|wala|wali|wale|"
    r"likha|hua|mera|meri|mere|uska|uski|iska|iski|"
    r"tumhara|tumhari|tumhare|aapka|aapki|aapke|tera|"
    r"teri|tere|apna|apni|apne|hamara|hamari|hamare|"
    r"humara|humari|humare|unka|unki|unke|inka|inki|"
    r"inke|sabka|sabki|sabke|kisi|ka|ki|ke|ghar|liye|"
    r"my|your|yours|mine|the)"
    r"\b){0,5}\s*")
_CODE_VALUE = (
    # Grouped digits ("otp 123 456", "pin 48 21", "cvv 12 3")
    # are the same code with dictation grouping; the plain
    # run masked only the first group and left the rest.
    r"(?:\d{1,4}(?:[ \-]\d{1,4}){1,7}|\d{3,8}|"
    r"\d(?:\s*[.\-]\s*\d|\s+\d){2,}|"
    r"(?:(?:" + _DIGIT_WORD + r")|\d)"
    r"(?:[\s\-]+(?:(?:" + _DIGIT_WORD + r")|\d)){2,})")
_LABELLED_CODE = re.compile(
    r"(?<![A-Za-z0-9])(?P<label>" + _CARD_CODE_LABEL + r"|"
    + _OTHER_CODE_LABEL + r")" + _CODE_FILLER +
    r"(?P<val>" + _CODE_VALUE + r")(?![0-9])",
    re.IGNORECASE)
_CARD_LABEL_RE = re.compile(
    r"^(?:" + _CARD_CODE_LABEL + r")$", re.IGNORECASE)


def _labelled_code_spans(text: str):
    """(value_start, value_end) for each labelled code."""
    if not _any_literal(text.lower(), (
            "cvv", "cvc", "card", "security", "peeche",
            "pichhe", "back", "atm", "pin", "otp",
            "passcode", "one-time", "one time", "auth",
            "verification", "login", "sign", "access",
            "2fa", "factor", "recovery", "secret", "code")):
        return []
    spans = []
    for m in _LABELLED_CODE.finditer(text):
        label = m.group("label").lower()
        val = m.group("val")
        digits = re.sub(r"[^0-9]", "", val)
        words = re.findall(
            r"(?:" + _DIGIT_WORD + r")", val, re.IGNORECASE)
        # A plain run is its length; a spaced/word sequence
        # counts its tokens (each digit char is one token).
        count = len(val) if val.isdigit() \
            else len(words) + len(digits)
        minimum = 3 if _CARD_LABEL_RE.match(label) else 4
        if label == "code":
            minimum = 6
            before = text[:m.start("label")].rstrip().lower()
            if before.endswith(("pin", "postal", "zip", "area")):
                continue  # postal/area code, not a credential
        if count < minimum:
            continue
        between = text[m.end("label"):m.start("val")].lower()
        if label.endswith("pin") and "code" in between \
                and len(digits) == 6 and re.fullmatch(
                    r"\d{6}|\d{3}[ \-]\d{3}", val):
            continue  # postal pin code, see above
        spans.append((m.start("val"), m.end("val")))
    return spans


# Forward frame with intervening description ("the password
# for the office wifi router at home is <value>") and the
# benign-first-word multiword value ("password is correct
# horse <...>"): the single-token lane masked the filler /
# verdict word or nothing and left the stated value visible.
# Concept nouns in the description (manager/field/policy...)
# keep ordinary prose ("password manager is installed")
# usable, as does a lone verdict word ("password is
# correct" -- no following words, no span).
_FORWARD_FRAME = re.compile(
    r"(?<![A-Za-z0-9])(?P<label>passwords?|passwds?|"
    r"passphrase|pass[ _-]?phrase|"
    r"(?:secret|security)[ _-]?answer)"
    r"(?P<mid>(?:\s+[A-Za-z][A-Za-z0-9_-]*){1,8}?)"
    r"\s+(?:is|hai|hain|was|were|are)\s+"
    r"(?P<val>[^\s'\".,;!?]{3,}"
    r"(?:\s+[^\s'\".,;!?]+)*)",
    re.IGNORECASE)
_STATE_PHRASE = re.compile(
    r"(?<![A-Za-z0-9])(?:passwords?|passwds?|passphrase|"
    r"pass[ _-]?phrase|(?:secret|security)[ _-]?answer)"
    r"\s+(?:is|hai|hain|was|were|are)\s+"
    r"(?P<val>(?:correct|wrong|empty|saved|set|configured|"
    r"expired|invalid|valid|missing|important|required|"
    r"strong|weak|changed|forgotten|remembered|stored|"
    r"shared)(?:\s+[^\s'\".,;!?]+){2,})",
    re.IGNORECASE)
_FORWARD_CONCEPT = {
    "manager", "field", "fields", "policy", "reset", "page",
    "screen", "box", "input", "required", "forgot", "change",
    "settings", "status", "length", "count", "limit",
    "strength", "expiry", "rotation", "management"}
_FORWARD_STATE = {
    "correct", "wrong", "empty", "saved", "set",
    "configured", "expired", "invalid", "valid", "missing",
    "important", "required", "strong", "weak", "changed",
    "forgotten", "remembered", "stored", "shared"}


def _forward_frame_spans(text: str):
    if not _any_literal(text.lower(), (
            "pass", "secret", "security")):
        return []
    spans = []
    for m in _STATE_PHRASE.finditer(text):
        rest = [w.lower().strip(",.;")
                for w in m.group("val").split()[1:]]
        if all(w in _BENIGN_VALUES or w in _FORWARD_STATE
               or w in ("and", "or", "in", "on", "the", "a",
                        "is", "hai", "now", "today")
               for w in rest):
            continue  # verdict prose, not a phrase value
        spans.append((m.start("val"), m.end("val")))
    for m in _FORWARD_FRAME.finditer(text):
        mid = [w.lower() for w in m.group("mid").split()]
        if mid[0] in ("is", "hai", "hain", "was", "were",
                      "are"):
            continue  # plain copula frame: other lanes own it
        if any(w in _FORWARD_CONCEPT for w in mid):
            continue
        val_words = m.group("val").split()
        if len(val_words) == 1 and val_words[0].lower() \
                .strip(",.;") in (_BENIGN_VALUES
                                  | _FORWARD_STATE):
            continue
        spans.append((m.start("val"), m.end("val")))
    return spans


# A credential-shaped token trailing a label through benign
# filler ("token hai jeb mein Xy12ab34", "otp kal aayega
# 482910") is the value; masking the filler word instead
# would leave it visible.  Filler is a closed benign set, so
# ordinary prose after a label ("token economy report 2026")
# does not reach a value through it.
_NEAR_CRED = re.compile(
    r"(?<![A-Za-z0-9])(?:password|passwd|passcode|otp|pin|"
    r"token|secret|cvv|cvc)\b"
    r"(?:\s+(?:hai|hain|is|was|thi|tha|kal|tomorrow|aayega|"
    r"aayegi|aayenge|subah|shaam|raat|jeb|pocket|bag|purse|"
    r"mein|me|par|metro|bus|train|wala|wali|wale|beech|"
    r"bich|hum|dono|ke|ki|ka|mera|meri|mere|paas|>>|<<|"
    r"~>|<|\.{2,})){0,6}\s+"
    r"(?P<val>(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{6,})",
    re.IGNORECASE)


def _near_cred_spans(text: str):
    if not _any_literal(text.lower(), (
            "password", "passwd", "passcode", "otp", "pin",
            "token", "secret", "cvv", "cvc")):
        return []
    return [(m.start("val"), m.end("val"))
            for m in _NEAR_CRED.finditer(text)]


# Quoted labelled value: password is "correct horse battery" --
# the single-token rule masks only the first word (and a benign
# first word like "correct" masked nothing at all).
_QUOTED_LABEL_VALUE = re.compile(
    r"(?<![A-Za-z0-9])(?P<label>" + _LABEL + r")"
    r"\s*(?:is|hai|hain|was|were|are|:|=|-|->|=>)?\s*"
    r"(?P<quote>['\"])(?P<val>[^'\"\n]{3,})(?P=quote)",
    re.IGNORECASE)


def _quoted_label_spans(text: str):
    if "'" not in text and '"' not in text:
        return []
    spans = []
    for m in _QUOTED_LABEL_VALUE.finditer(text):
        first = m.group("val").split()[0].lower().strip(",.;")
        if first in _BENIGN_VALUES and \
                len(m.group("val").split()) == 1:
            continue
        spans.append((m.start("val"), m.end("val")))
    return spans


# Underscore-glued label assignments: "my_secret_value = X",
# "password_hash: X", "client_secret_value: X". The plain
# label lane masked the "_value"/"_hash" suffix token and
# left the assigned value visible. A value-bearing suffix
# segment (value/hash/key/token/code/...) makes the
# assignment a credential; a trailing metadata segment
# (password_hash_length, token_count) stays usable.
_GLUED_LABEL_VALUE = re.compile(
    r"(?<![A-Za-z0-9])(?:password|passwd|secret|token|otp|"
    r"pin|cvv|cvc|api[_-]?key|access[_-]?token|"
    r"auth[_-]?token|private[_-]?key|session[_-]?id)"
    r"(?P<suffix>(?:[_-][A-Za-z0-9]+)+)"
    r"\s*[:=]\s*['\"]?(?P<val>[^\s,;'\"]+)",
    re.IGNORECASE)
_GLUED_VALUE_SEGMENTS = {
    "value", "hash", "key", "secret", "token", "code", "id",
    "credential", "credentials", "passwd", "password"}
_GLUED_METADATA_SEGMENTS = {
    "count", "length", "policy", "manager", "field", "reset",
    "required", "status", "settings", "enabled", "disabled",
    "rotation", "management", "generation", "type", "name",
    "expiry", "expires", "attempts", "limit", "budget",
    "usage", "window", "age", "days"}


def _glued_label_value_spans(text: str):
    if not _any_literal(text.lower(), (
            "password", "passwd", "secret", "token", "otp",
            "pin", "cvv", "cvc", "api", "access", "auth",
            "private", "session")):
        return []
    spans = []
    for m in _GLUED_LABEL_VALUE.finditer(text):
        segments = [seg for seg in re.split(
            r"[_-]", m.group("suffix").lower()) if seg]
        if not segments or segments[-1] in \
                _GLUED_METADATA_SEGMENTS:
            continue
        if not any(seg in _GLUED_VALUE_SEGMENTS
                   for seg in segments):
            continue
        if m.group("val").lower().strip(",.;:") in \
                _BENIGN_VALUES:
            continue
        spans.append((m.start("val"), m.end("val")))
    return spans


# Compound/glued assignment names ("xtoken=...", "token2=...",
# "password2=...", "cookie_value=...") state a credential
# exactly like the bare label does, but the label lane needs
# a word boundary before the label and never sees them; the
# daemon-log fast pass masked these while this shared policy
# (memory, cloud payloads, answers) let them through.
_ASSIGN_VALUE = re.compile(
    r"(?<![A-Za-z0-9_-])(?P<key>[A-Za-z][A-Za-z0-9_-]{0,79})"
    r"[\"']?\s*[:=]\s*(?P<quote>['\"]?)"
    r"(?P<val>[^\s,;'\"]{2,})")
_ASSIGN_METADATA = {
    "count", "length", "limit", "policy", "manager", "field",
    "reset", "required", "status", "settings", "enabled",
    "disabled", "rotation", "management", "generation",
    "type", "name", "expiry", "expires", "attempts",
    "budget", "usage", "window", "age", "days"}
_ASSIGN_LABELS = (
    "password", "passwd", "passphrase", "secret", "token",
    "authorization", "credential", "cookie", "session",
    "apikey", "privatekey", "accesskey", "clientsecret",
    "authkey", "signingkey", "encryptionkey",
    "securityanswer", "secretanswer", "sshkey", "gpgkey",
    "pgpkey")
_ASSIGN_TAILS = {
    "", "value", "hash", "key", "code", "id", "header", "s",
    "data", "text", "string", "material"}
# Precompiled (crazy104): _compound_secret_key/_is_secret_key
# run per dict key on payload scans; literal re.* calls
# thrashed the re cache beside the parser's pattern set.
_CAMEL_LOWER_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_CAMEL_UPPER_RE = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_SEGMENT_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_CODE_SEGMENT_RE = re.compile(r"(?:pin|otp|cvv|cvc|sid|totp)\d*")
_KEY_CLEAN_RE = re.compile(r"[^a-z0-9_]")
_UNDERSCORE_RUN_RE = re.compile(r"_+")
_STEM_DIGITS_RE = re.compile(r"_?\d+$")


def _compound_secret_key(key: str) -> bool:
    key = fold_key_name(key) if isinstance(key, str) else ""
    spaced = _CAMEL_LOWER_RE.sub("_", key)
    spaced = _CAMEL_UPPER_RE.sub("_", spaced)
    segments = [seg for seg in _SEGMENT_SPLIT_RE.split(
        spaced.lower()) if seg]
    if not segments:
        return False
    if len(segments) > 1 and segments[-1] in _ASSIGN_METADATA:
        return False
    if any(_CODE_SEGMENT_RE.fullmatch(seg)
           for seg in segments):
        return True
    compact = "".join(segments)
    if compact in ("auth", "bearer", "jwt", "signature", "sig"):
        return True
    for label in _ASSIGN_LABELS:
        idx = compact.find(label)
        while idx >= 0:
            tail = compact[idx + len(label):]
            if tail in _ASSIGN_TAILS or tail.isdigit():
                return True
            idx = compact.find(label, idx + 1)
    return False


def _assignment_spans(text: str):
    if ":" not in text and "=" not in text:
        return []
    spans = []
    for m in _ASSIGN_VALUE.finditer(text):
        key = m.group("key")
        if key.lower() in ("iban", "authorization",
                           "proxy-authorization"):
            # The labelled IBAN shape owns the grouped
            # value, and the Authorization header lane owns
            # the whole scheme line; masking the first token
            # here (IBAN prefix, auth scheme) left the rest
            # visible and broke those lanes' patterns.
            continue
        if not (_is_secret_key(key)
                or _compound_secret_key(key)):
            continue
        val = m.group("val")
        start, end = m.start("val"), m.end("val")
        if val.lower() in (
                "bearer", "basic", "is", "hai", "hain", "are",
                "was", "were", "the", "my", "your", "mera",
                "meri", "mere", "uska", "uski", "iska",
                "iski", "tumhara", "aapka", "tera", "apna",
                "hamara", "unka", "inka", "sabka", "kisi",
                "ka", "ki", "ke", "wala", "wali", "wale",
                "number", "code", "value", "batao", "kya"):
            # Scheme/filler, not the value ("token: Bearer
            # <value>", "xtoken: is <value>"): mask the
            # token that actually states the value.
            scan_start, scan_end = start, end
            for _ in range(6):
                nxt = re.match(
                    r"[ \t]+([^\s,;'\"]+)", text[scan_end:])
                if not nxt:
                    break
                scan_start = scan_end + nxt.start(1)
                scan_end = scan_end + nxt.end(1)
                if nxt.group(1).lower() not in (
                        "is", "hai", "are", "the", "my",
                        "your", "mera", "meri", "uska",
                        "iska", "ka", "ki", "ke", "wala",
                        "wali", "number", "code", "value"):
                    break
            if scan_start == start:
                continue
            val = text[scan_start:scan_end]
            start, end = scan_start, scan_end
        if len(val) < 3 \
                or val.lower().strip(",.;:") in _BENIGN_VALUES \
                or val == "[redacted]":
            continue
        quote = m.group("quote")
        if quote:
            # A quoted value may contain spaces: mask to the
            # closing quote (or end of line), not one word.
            close = text.find(quote, start)
            line_end = text.find("\n", start)
            if close < 0 or (0 <= line_end < close):
                end = line_end if line_end >= 0 else len(text)
            else:
                end = close
        spans.append((start, end))
    return spans


# Spellings that hide a label from every ASCII pattern:
# fullwidth letters (NFKC folds them), zero-width/format
# chars inside the word (dropped), Cyrillic/Greek homoglyphs
# (mapped to the Latin letter they impersonate).  Judged on
# a normalised copy; benign text in those scripts is only
# rewritten when the normalised copy actually carries a
# secret, and then fail-closed.
_UNICODE_SUSPECT_RE = re.compile(
    r"[\u00ad\u200b-\u200f\u2060\ufeff\uff01-\uff5e"
    r"\u0370-\u03ff\u0400-\u04ff]")
_DIGIT_OR_AT_RE = re.compile(r"[0-9@]")


def _unicode_suspect(s: str) -> bool:
    # Every suspect range is non-ASCII (speed28): the C
    # isascii scan rejects ordinary text without running
    # the range-class regex over every character.
    return not s.isascii() and bool(
        _UNICODE_SUSPECT_RE.search(s))
_CONFUSABLES = {
    0x0430: "a", 0x0435: "e", 0x043E: "o", 0x0440: "p",
    0x0441: "c", 0x0445: "x", 0x0443: "y", 0x0456: "i",
    0x0458: "j", 0x0455: "s", 0x04BB: "h", 0x043A: "k",
    0x043C: "m", 0x043D: "h", 0x0442: "t", 0x0432: "b",
    0x0410: "A", 0x0412: "B", 0x0415: "E", 0x041A: "K",
    0x041C: "M", 0x041D: "H", 0x041E: "O", 0x0420: "P",
    0x0421: "C", 0x0422: "T", 0x0425: "X", 0x0406: "I",
    0x0408: "J", 0x0405: "S",
    0x03B1: "a", 0x03B5: "e", 0x03B9: "i", 0x03BA: "k",
    0x03BD: "v", 0x03BF: "o", 0x03C1: "p", 0x03C4: "t",
    0x03C5: "u", 0x03C7: "x", 0x03C9: "w",
    0x0391: "A", 0x0392: "B", 0x0395: "E", 0x0397: "H",
    0x0399: "I", 0x039A: "K", 0x039C: "M", 0x039D: "N",
    0x039F: "O", 0x03A1: "P", 0x03A4: "T", 0x03A7: "X",
    0x0396: "Z"}


def _normalised_for_scan(text: str) -> str:
    import unicodedata
    folded = unicodedata.normalize("NFKC", text)
    return "".join(
        c for c in folded
        if unicodedata.category(c) != "Cf").translate(
            _CONFUSABLES)


def fold_key_name(key: Any) -> str:
    """Secret-key name judged as it renders: fullwidth,
    zero-width and Cyrillic/Greek homoglyph spellings of
    "password" are the same credential name in every lane
    (redact_obj, audit, logs, escalation, deliberation).
    Non-str keys fold to ""."""
    if not isinstance(key, str):
        return ""
    return _normalised_for_scan(key.strip())


# Exfil-lane shapes (crazy49): the same secret leaving through a
# filename, a URL query, or a log line under an encoding or a
# spelling the label lanes do not own -- letter-spaced labels,
# value-before-label filenames, "your code is N", a bare "pass:"
# assignment, and base64 blobs whose decoded form is a secret.
# Letter-spaced means at least one space between letters; the
# plain spelling is owned by the label lanes, and requiring a
# space keeps this lane from re-judging ordinary prose.
_SPACED_LABEL_REAL = re.compile(
    r"(?i)(?<![A-Za-z])(?:p a s s w o r d|o t p|p i n|"
    r"t o k e n|a p i k e y|s e c r e t)"
    r"\s*(?:is|hai|:|=|-)\s*(?P<val>[^\s'\"]{3,})")
_PASS_ASSIGN = re.compile(
    r"(?i)(?<![A-Za-z0-9])pass\s*[:=]\s*"
    r"(?P<val>(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])"
    r"[A-Za-z0-9!@#$%^&*._-]{6,})")
_VALUE_BEFORE_LABEL = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?P<val>[A-Za-z0-9]{4,})"
    r"[-_](?:password|passwd|passcode|otp|pin|cvv|cvc|"
    r"secret|token)(?=[-_.]|$|\s)")
_YOUR_CODE = re.compile(
    r"(?i)\b(?:your|my|the|mera|meri|tumhara|aapka|authenticator|"
    r"google authenticator)\s+code\s*(?:is|hai|:|=|-)?\s*"
    r"(?P<val>\d{4,8})(?!\d)")
# crazy80 shapes: leet/split labels, split values, letter-spaced
# values, dotted codes. A value split across a space is still
# one secret leaving; redacting only the first chunk leaks rest.
_LEET_LABEL = re.compile(
    r"(?i)(?<![A-Za-z0-9])(?:passw0rd|p@ssword|pass\s+word|"
    r"passw[o0]rd|api\s+key|secret\s+key)"
    r"\s*(?:is|hai|:|=|-)\s*(?P<val>[^\s'\"]{3,})")
_SPLIT_VALUE = re.compile(
    r"(?i)\b(?:password|passwd|api[_-]?key|token|secret|"
    r"passcode)\s*(?:is|hai|:|=)\s*"
    r"(?P<val>[A-Za-z0-9][A-Za-z0-9._-]{1,})"
    r"[ \t]+(?P<cont>[A-Za-z0-9][A-Za-z0-9._-]{3,})")
_SPACED_VALUE = re.compile(
    r"(?i)(?<![A-Za-z])(?:p a s s w o r d|o t p|t o k e n|"
    # Plain label, letter-spaced value: "password is
    # h u n t e r ..." states the value one letter at a time.
    r"s e c r e t|password|passwd|token|secret|api\s+key)"
    r"\s*(?:is|hai|:|=|-)\s*"
    r"(?P<val>(?:[A-Za-z0-9] ){3,}[A-Za-z0-9])")
_DOTTED_CODE = re.compile(
    r"(?i)\b(?:code|otp|pin)\s*(?:is|hai|:|=)?\s*"
    r"(?P<val>\d{3}\.\d{3})(?!\d)")
# Suffix-labelled code: the value comes first ("482910 is
# your verification code", "482910 your otp hai") -- the
# label lanes only look forward from the label.
_SUFFIX_CODE = re.compile(
    r"(?i)(?<![0-9A-Za-z])(?P<val>\d{3,4}[- ]\d{3,4}|\d{4,8})"
    r"(?![0-9])\s+(?:is\s+|hai\s+)?"
    r"(?:your\s+|mera\s+|meri\s+|tumhara\s+|aapka\s+|the\s+)?"
    r"(?:verification(?:\s+code)?|otp|auth(?:entication)?\s+code|"
    r"login\s+code|security\s+code|one[- ]time\s+code|code)\b")
# Generic code label with a grouped/colon value ("code:
# 482-910", "code 482 910 hai"): grouped digits after the
# word code are a stated code, not prose ("code review",
# "code of conduct" carry no digit groups).
_GENERIC_CODE = re.compile(
    r"(?i)\bcode\s*(?:[:=]\s*(?P<val1>\d{4,8}|\d{2,4}[- ]\d{2,4})"
    r"|\s+(?P<val2>\d{2,4}[- ]\d{2,4}))(?![0-9])")
# Split key prefix: "api key sk - <rest>" is one key with
# spaces around its separator.
_SPLIT_KEY_PREFIX = re.compile(
    r"(?i)\b(?:api\s+key|token|secret)\s*(?:is|hai|:|=)?\s*"
    r"(?P<val>[A-Za-z]{2,4}\s*-\s*[A-Za-z0-9]{8,})")
_B64_BLOB = re.compile(r"[A-Za-z0-9+/=_-]{16,4000}")
_HEX_BLOB = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32,4000}"
                       r"(?![0-9A-Fa-f])")
_B32_BLOB = re.compile(r"(?<![A-Z2-7])[A-Z2-7]{16,4000}={0,6}"
                       r"(?![A-Z2-7=])")
# Alphabet-membership via translate-delete (crazy126): the
# per-char all() genexprs over a 4000-char blob cost more
# than the decode they gate.  translate(delete-table) == ""
# is exactly "every char in the alphabet".
_HEX_DELETE = {ord(c): None
               for c in "0123456789abcdefABCDEF"}
_B32_DELETE = {ord(c): None for c in
               "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567="}


def _b64_decoded_secret(blob: str, depth: int = 0) -> bool:
    import base64
    import binascii
    candidate = blob.strip()
    if len(candidate) < 16 or candidate.isdigit():
        return False
    # Hex / base32 spellings of the same secret (crazy80):
    # decode-then-judge, so ordinary hashes/ids that decode
    # to non-secret text stay ordinary.
    extra = []
    if len(candidate) % 2 == 0 and not candidate.translate(
            _HEX_DELETE):
        try:
            extra.append(bytes.fromhex(candidate))
        except ValueError:
            pass
    if not candidate.translate(_B32_DELETE):
        try:
            extra.append(base64.b32decode(
                candidate + "=" * (-len(candidate) % 8)))
        except (binascii.Error, ValueError):
            pass
    # The same bytes via hex/base32/base64/urlsafe decode
    # to the same text and the same verdict; judge once.
    _seen_raw = set()
    for raw in extra:
        if raw in _seen_raw:
            continue
        _seen_raw.add(raw)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if text.isprintable() and _contains_secret_raw(
                text, depth + 1):
            return True
    padded = candidate + "=" * (-len(candidate) % 4)
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            raw = decoder(padded)
        except (binascii.Error, ValueError):
            continue
        if not raw or len(raw) > 4000 or raw in _seen_raw:
            continue
        _seen_raw.add(raw)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if not text.isprintable():
            continue
        if _contains_secret_raw(text, depth + 1):
            return True
    return False


def _exfil_spans(text: str, depth: int = 0):
    spans = []
    low = text.lower()
    if " " in text:
        spans += [(m.start("val"), m.end("val"))
                  for m in _SPACED_LABEL_REAL.finditer(text)]
    if "pass" in low:
        spans += [(m.start("val"), m.end("val"))
                  for m in _PASS_ASSIGN.finditer(text)]
    if "-" in text or "_" in text:
        for m in _VALUE_BEFORE_LABEL.finditer(text):
            val = m.group("val")
            # "reset-password.txt" names a page; a digit-bearing
            # or long token before the label is the value itself
            # ("482910-otp.txt", "<value>-password.txt").
            if any(c.isdigit() for c in val) or len(val) >= 10:
                spans.append((m.start("val"), m.end("val")))
    if "code" in low or "otp" in low or "verification" in low:
        spans += [(m.start("val"), m.end("val"))
                  for m in _YOUR_CODE.finditer(text)]
        spans += [(m.start("val"), m.end("val"))
                  for m in _DOTTED_CODE.finditer(text)]
        spans += [(m.start("val"), m.end("val"))
                  for m in _SUFFIX_CODE.finditer(text)]
        for m in _GENERIC_CODE.finditer(text):
            group = "val1" if m.group("val1") else "val2"
            value = m.group(group)
            # Postal "pin code 411 001" is an address field,
            # and a short group ("code 12-34" section) is a
            # reference, not a one-time code.
            if len(re.sub(r"[^0-9]", "", value)) < 6:
                continue
            before = text[max(0, m.start() - 16):m.start()].lower()
            if any(w in before for w in (
                    "pin ", "zip ", "postal ")):
                continue
            spans.append((m.start(group), m.end(group)))
    if "api" in low or "token" in low or "secret" in low:
        spans += [(m.start("val"), m.end("val"))
                  for m in _SPLIT_KEY_PREFIX.finditer(text)]
    if "pass" in low or "@ss" in low or "api" in low \
            or "secret" in low:
        for m in _LEET_LABEL.finditer(text):
            # "pass word game" names a game, not a value:
            # a leet/split label needs a value-shaped tail.
            val = m.group("val")
            # Hyphenated concept names are not values:
            # "password-manager-guide.txt" names a document
            # (the plain label lane already judges it benign;
            # this lane must not disagree).
            _parts = re.split(r"[-_.]", val.lower().strip(
                ",.;:)]}>"))
            if len(_parts) > 1 and _parts[0] in (
                    "recipe", "sauce", "manager", "guide",
                    "policy", "reset", "field", "count",
                    "limit", "plan", "mission", "project",
                    "level", "room", "ingredient",
                    "ingredients", "option", "options") \
                    and all(part.isalpha()
                            for part in _parts if part):
                continue
            if val.lower().strip(",.;:)]}>") in _BENIGN_VALUES:
                continue
            if any(c.isdigit() for c in val) or len(val) >= 8:
                spans.append((m.start("val"), m.end("val")))
    if " " in text:
        spans += [(m.start("val"), m.end("val"))
                  for m in _SPACED_VALUE.finditer(text)]
        for m in _SPLIT_VALUE.finditer(text):
            val, cont = m.group("val"), m.group("cont")
            # Continuation must look like the rest of a value
            # (digit-bearing or long), not next prose word:
            # "password is wrong again" stays benign prose.
            if (any(c.isdigit() for c in cont)
                    or len(cont) >= 10) and \
                    cont.lower() not in _BENIGN_VALUES:
                spans.append((m.start("val"), m.end("cont")))
    # Base64 blobs: bounded candidates, decoded form judged by
    # the same lanes. A hash/id that decodes to non-secret text
    # (or non-text) stays ordinary.
    seen = 0
    # Identical blob/segment text at this depth has one
    # verdict (a separator-free blob's only segment is the
    # blob itself, previously decoded and re-scanned whole).
    _blob_verdicts = {}

    def _decoded(blob):
        verdict = _blob_verdicts.get(blob)
        if verdict is None:
            verdict = _b64_decoded_secret(blob, depth)
            _blob_verdicts[blob] = verdict
        return verdict

    for m in _B64_BLOB.finditer(text):
        seen += 1
        if seen > 24:
            break
        if depth < 2 and _decoded(m.group(0)):
            spans.append((m.start(), m.end()))
            continue
        # A blob glued to a filename prefix ("backup-<blob>.txt")
        # is one regex token; judge each separator segment too.
        offset = m.start()
        for segment in re.split(r"([-_])", m.group(0)):
            if len(segment) >= 16 and segment not in ("-", "_") \
                    and depth < 2 and _decoded(segment):
                spans.append((offset, offset + len(segment)))
            offset += len(segment)
    if depth < 2:
        for blob_re in (_HEX_BLOB, _B32_BLOB):
            for m in blob_re.finditer(text):
                if _decoded(m.group(0)):
                    spans.append((m.start(), m.end()))
    return spans


def _contains_secret_raw(text: Any, _depth: int = 0) -> bool:
    s = str(text or "")
    low = s.lower()
    if _any_literal(low, _PHRASE_GATE) and any(
            _phrase_match_is_secret(m)
            for m in _PHRASE_SECRET.finditer(s)):
        return True
    if _forward_frame_spans(s) or _key_label_spans(s) \
            or _quoted_label_spans(s) \
            or _glued_label_value_spans(s) \
            or _assignment_spans(s) or _exfil_spans(s, _depth):
        return True
    if _near_cred_spans(s) or _labelled_code_spans(s) \
            or (_any_literal(low, _SPACED_GATE)
                and (_SPACED_CODE.search(s)
                     or _SPACED_CARD_CODE.search(s))) \
            or _glued_password_match(s):
        return True
    # Every label occurrence: a benign first mention ("password
    # manager, password is X") must not mask a later real value.
    if _any_literal(low, _LABEL_GATE):
        for m in _SECRET_VALUE.finditer(s):
            if not _match_is_benign(m):
                return True
    if any(_bare_gate_open(
            _BARE_GATES[i] if i < len(_BARE_GATES) else None,
            low) and p.search(s)
            for i, p in enumerate(_BARE)):
        return True
    return contains_sensitive_id(s)


def _decoded_for_scan(s: str) -> str:
    """HTML-entity / percent-decoded copy: a label spelled
    "pass&#119;ord:" or "password%3A" renders as the plain
    label downstream, so it is judged decoded. Only used
    when the decoded copy actually carries a secret."""
    import html
    from urllib.parse import unquote
    decoded = s
    if "\\u" in decoded or "\\x" in decoded:
        # "password\\u003d..." renders as the plain label
        # downstream (JSON/JS string), judge it decoded.
        def _esc(m):
            try:
                return chr(int(m.group(1), 16))
            except (ValueError, OverflowError):
                return m.group(0)
        decoded = re.sub(r"\\u([0-9a-fA-F]{4})", _esc, decoded)
        decoded = re.sub(r"\\x([0-9a-fA-F]{2})", _esc, decoded)
    # Bounded iterated decoding: a double-encoded label
    # ("password%253D...") renders as the plain label after
    # the second downstream decode, so judge that form too.
    for _round in range(3):
        nxt = html.unescape(decoded)
        if "%" in nxt:
            try:
                nxt = unquote(nxt)
            except (ValueError, UnicodeError):
                # Keep the entity-decoded form for scanning;
                # a malformed percent escape must not stop
                # the secret scan altogether.
                pass
        if nxt == decoded:
            break
        decoded = nxt
    return decoded


# contains_secret/redact are pure and sit on hot paths
# (memory recall re-checks every candidate row, the overlay
# re-redacts the same label per frame).  Cache results by
# input digest only -- never raw text, which may itself be
# the secret -- bounded, so repeat checks are near-zero
# while any changed text is always re-scanned.
_SCAN_CACHE: dict = {}
_SCAN_CACHE_LOCK = threading.Lock()
_SCAN_CACHE_MAX = 512


def _scan_cache_key(kind: str, s: str):
    if len(s) > 8000:
        return None
    return (kind, hashlib.sha256(
        s.encode("utf-8", "surrogatepass")).digest())


def _scan_cache_get(key):
    if key is None:
        return None
    with _SCAN_CACHE_LOCK:
        return _SCAN_CACHE.get(key)


def _scan_cache_put(key, value) -> None:
    if key is None:
        return
    with _SCAN_CACHE_LOCK:
        if len(_SCAN_CACHE) >= _SCAN_CACHE_MAX:
            _SCAN_CACHE.pop(next(iter(_SCAN_CACHE)), None)
        _SCAN_CACHE[key] = value


def contains_secret(text: Any) -> bool:
    """True when text carries an actual secret *value* (not just the
    word 'password' in a benign sentence like 'password field')."""
    s = str(text or "")
    key = _scan_cache_key("contains", s)
    hit = _scan_cache_get(key)
    if hit is not None:
        return hit
    result = _contains_secret_compute(s)
    _scan_cache_put(key, result)
    return result


def _contains_secret_compute(s: str) -> bool:
    if _contains_secret_raw(s):
        return True
    if _unicode_suspect(s):
        normalised = _normalised_for_scan(s)
        if normalised != s and _contains_secret_raw(normalised):
            return True
    if "&#" in s or "%" in s or "\\u" in s or "\\x" in s:
        decoded = _decoded_for_scan(s)
        if decoded != s:
            return _contains_secret_raw(decoded)
    return False


def mentions_secret_label(text: Any) -> bool:
    return bool(_LABEL_ONLY.search(str(text or "")))


# Indian identity / banking shapes.  Precise value shapes (not
# bare labels) so ordinary sentences -- "pan fry recipe",
# "account settings", "UPI accepted here" -- stay usable while
# an actual Aadhaar/PAN/IFSC/UPI/account value never slips into
# memory, a cloud payload, or a vision prompt.
_ID_SHAPES = [
    # Aadhaar: 12 digits, grouped 4-4-4 or labelled.
    re.compile(r"\b\d{4}[\s-]\d{4}[\s-]\d{4}\b"),
    re.compile(r"\b(?:aadhaar|aadhar|uidai)\b[^0-9]{0,16}"
               r"(?:\d[\s-]?){8,12}\b", re.IGNORECASE),
    # PAN: 5 letters, 4 digits, 1 letter.
    re.compile(r"\b[A-Za-z]{5}\d{4}[A-Za-z]\b"),
    # IFSC: 4 letters, 0, 6 alphanumerics.
    re.compile(r"\b[A-Za-z]{4}0[A-Za-z0-9]{6}\b"),
    # Voter EPIC: 3 letters + 7 digits, labelled to avoid
    # matching ordinary product codes.
    re.compile(r"\b(?:voter|epic)\b.{0,20}?"
               r"[A-Za-z]{3}\d{7}\b", re.IGNORECASE),
    # Passport / driving licence, labelled.
    re.compile(r"\bpassport\b.{0,20}?"
               r"[A-Za-z]\d{7}\b", re.IGNORECASE),
    re.compile(r"\b(?:driving\s+licen[cs]e|dl)\b"
               r".{0,20}?[A-Za-z]{2}\d{2}[\s-]?"
               r"\d{4,11}\b", re.IGNORECASE),
    # Bank account: label + a digit run long enough to be one
    # (spaced groups allowed), never "account settings".
    re.compile(r"\b(?:bank\s+account|account|a/c|acct)\b"
               r"(?:\s*(?:no\.?|number|num|#|:|-))?\s*"
               r"(?:\d[\s-]?){6,18}\b", re.IGNORECASE),
    # UPI handle: known PSP suffixes, or any handle beside a
    # UPI/VPA label (unseen PSPs still caught by the label).
    re.compile(r"[\w.\-]{2,}@(?:ok\w+|paytm|ybl|ibl|axl|upi|"
               r"apl|fbl|jio|freecharge|airtel|axisbank|"
               r"hdfcbank|icici|sbi|kotak|yesbank|idfcbank|"
               r"indus|boi|cbin|cnrb|mahb|psb|uco|unionbank|"
               r"barodampay|gpay|phonepe)\b", re.IGNORECASE),
    re.compile(r"\b(?:upi|vpa)\b[^@]{0,24}?"
               r"[\w.\-]{2,}@[\w.\-]{2,}\b", re.IGNORECASE),
    # IBAN / SSN, labelled (bare shapes collide with
    # ordinary product/order codes too often to mask).
    re.compile(r"\biban\b(?:[^A-Za-z0-9]{0,8}|"
               r"\s+(?:is|hai|are)\s+)"
               r"[A-Za-z]{2}\d{2}(?:[\s-]?[A-Za-z0-9]{4}){2,7}"
               r"(?:[\s-]?[A-Za-z0-9]{1,4})?\b", re.IGNORECASE),
    re.compile(r"\b(?:ssn|social\s+security(?:\s+number)?)\b"
               r"[^0-9]{0,12}\d{3}-\d{2}-\d{4}\b",
               re.IGNORECASE),
]
# Labelled shapes first: the bare grouped-digit Aadhaar
# shape masked the middle groups of a labelled spaced
# IBAN/account number, leaving its tail groups visible and
# the labelled shape unable to match what remained.
_ID_SHAPES = [_ID_SHAPES[i] for i in
              (1, 4, 5, 6, 7, 9, 10, 11, 0, 2, 3, 8)]
# Per-shape literal gates (crazy126), aligned with the
# reordered _ID_SHAPES above: each entry is a tuple of
# literal groups, every group needing one literal present
# (lowercased ASCII), or None for the bounded bare shapes.
# The UPI-handle shape "[\\w.\\-]{2,}@(?:ok\\w+|paytm|...)"
# is quadratic on a long word-char run with no "@" (every
# start re-expands to the end: ~230ms on a 10k hex string,
# and contains_secret sits on memory-recall/overlay paths);
# the labelled shapes likewise scan the whole text for a
# label that is not there.  Gates apply to ASCII only:
# re.IGNORECASE folds some non-ASCII letters (long s, Kelvin
# sign) onto ASCII label letters, so non-ASCII text keeps
# the ungated scan exactly as before.
_ID_GATES = [
    (("aadhaar", "aadhar", "uidai"),),          # aadhaar label
    (("voter", "epic"),),                       # voter EPIC
    (("passport",),),                           # passport
    (("driving", "dl"),),                       # driving licence
    (("account", "a/c", "acct"),),              # bank account
    (("upi", "vpa"), ("@",)),                   # UPI labelled
    (("iban",),),                               # IBAN
    (("ssn", "social"),),                       # SSN
    None,                                       # aadhaar grouped
    None,                                       # PAN
    None,                                       # IFSC
    (("@",),),                                  # UPI handle
]


def _id_gate_open(gate, s: str, low) -> bool:
    if gate is None or low is None:
        return True
    return all(any(lit in low for lit in group)
               for group in gate)


def _id_any_search(s: str) -> bool:
    low = s.lower() if s.isascii() else None
    return any(_id_gate_open(gate, s, low) and p.search(s)
               for gate, p in zip(_ID_GATES, _ID_SHAPES))


def _id_shape_possible(s: str) -> bool:
    """Every _ID_SHAPES pattern needs a digit or an "@" (UPI);
    unicode-suspect text is always possible because the
    normalised scan can manufacture both.  Gate only -- a
    False here is exactly "no shape can match", which keeps
    long digit-free text out of twelve regex scans."""
    if s.isascii():
        # ASCII digits are the only digits ASCII text can
        # carry; one C regex scan instead of a Python
        # per-character loop (speed28: ~1.2ms per 5k chars).
        return bool(_DIGIT_OR_AT_RE.search(s))
    if _unicode_suspect(s):
        return True
    return any(ch == "@" or ch.isdigit() for ch in s)


def contains_sensitive_id(text: Any) -> bool:
    """True when text carries an Indian ID / banking value
    (Aadhaar, PAN, IFSC, UPI handle, account number, ...)."""
    s = str(text or "")
    if not _id_shape_possible(s):
        return False
    if _id_any_search(s):
        return True
    if _unicode_suspect(s):
        normalised = _normalised_for_scan(s)
        if normalised != s:
            return _id_any_search(normalised)
    return False


def _redact_raw(text: Any) -> str:
    s = str(text or "")
    # PEM blocks first: label lanes would otherwise mask the
    # header dashes as a "value" and leave the key body.
    s = _PEM_BLOCK.sub("[redacted]", s)
    def _phrase_sub(m: re.Match) -> str:
        if not _phrase_match_is_secret(m):
            return m.group(0)
        whole = m.group(0)
        return whole[:len(whole) - len(m.group("val"))] + \
            "[redacted]"
    # One lowering for every gate below (crazy72: the bare
    # loop lowered per pattern).  Substitutions only insert
    # "[redacted]", which cannot form a gate literal across
    # the join, so a stale ``low`` can open a gate
    # unnecessarily but never close one that would match.
    low = s.lower()
    if _any_literal(low, _PHRASE_GATE):
        s = _PHRASE_SECRET.sub(_phrase_sub, s)
    # Exfil spans first (crazy80): a split value spans two
    # chunks; masking the first chunk in a label lane first
    # left the continuation visible and unmatchable.  But an
    # exfil span strictly inside a labelled-code span
    # ("verification code 482 910 1234": exfil owned only
    # "482 910") must yield to the longer span, or the tail
    # group stays visible and unmatchable (crazy129).
    _labelled = _labelled_code_spans(s)
    for _a, _b in reversed(sorted(
            span for span in _exfil_spans(s)
            if not any(la <= span[0] and span[1] <= lb
                       and (la, lb) != span
                       for la, lb in _labelled))):
        s = s[:_a] + "[redacted]" + s[_b:]
    for _a, _b in reversed(sorted(_forward_frame_spans(s))):
        s = s[:_a] + "[redacted]" + s[_b:]
    for _a, _b in reversed(sorted(_quoted_label_spans(s))):
        s = s[:_a] + "[redacted]" + s[_b:]
    for _a, _b in reversed(sorted(_key_label_spans(s))):
        s = s[:_a] + "[redacted]" + s[_b:]
    for _a, _b in reversed(sorted(_glued_label_value_spans(s))):
        s = s[:_a] + "[redacted]" + s[_b:]
    # Labelled codes before assignments: masking only the
    # first group ("otp: 482 910" -> "otp: [redacted] 910")
    # left the rest of the code visible and unmatchable.
    for _a, _b in reversed(_labelled_code_spans(s)):
        s = s[:_a] + "[redacted]" + s[_b:]
    for _a, _b in reversed(sorted(_assignment_spans(s))):
        s = s[:_a] + "[redacted]" + s[_b:]
    for _a, _b in reversed(_near_cred_spans(s)):
        s = s[:_a] + "[redacted]" + s[_b:]
    def _sub(m: re.Match) -> str:
        whole = m.group(0)
        val = m.group("val")
        if _match_is_benign(m):
            return whole
        return whole[:len(whole) - len(val)] + "[redacted]"
    if _any_literal(low, _LABEL_GATE):
        s = _SECRET_VALUE.sub(_sub, s)
    for _pat in (_SPACED_CODE, _SPACED_CARD_CODE):
        if not _any_literal(low, _SPACED_GATE):
            continue
        s = _pat.sub(
            lambda m: m.group(0)[:len(m.group(0))
                                   - len(m.group("val"))]
            + "[redacted]", s)
    _gm = _glued_password_match(s)
    while _gm:
        s = (s[:_gm.start("val")] + "[redacted]"
             + s[_gm.end("val"):])
        _gm = _glued_password_match(s)
    # ID shapes before bare shapes: the card digit-run
    # masked the grouped tail of a spaced IBAN first,
    # leaving its country/check prefix visible and the
    # labelled IBAN shape unable to match what remained.
    if _id_shape_possible(s):
        for gate, p in zip(_ID_GATES, _ID_SHAPES):
            # Gate judged on the current s: an earlier sub
            # only inserts "[redacted]", but the gate must
            # never close on text the pattern would match.
            low = s.lower() if gate is not None \
                and s.isascii() else None
            if _id_gate_open(gate, s, low):
                s = p.sub("[redacted]", s)
    for _i, p in enumerate(_BARE):
        if _bare_gate_open(
                _BARE_GATES[_i]
                if _i < len(_BARE_GATES) else None,
                low):
            s = p.sub("[redacted]", s)
    return s


def redact(text: Any) -> str:
    s = str(text or "")
    key = _scan_cache_key("redact", s)
    hit = _scan_cache_get(key)
    if hit is not None:
        return hit
    result = _redact_compute(s)
    _scan_cache_put(key, result)
    return result


def _redact_compute(s: str) -> str:
    if _unicode_suspect(s):
        normalised = _normalised_for_scan(s)
        if normalised != s and \
                _contains_secret_raw(normalised):
            # A label hidden by fullwidth/zero-width/
            # homoglyph spelling: redact the normalised
            # copy fail-closed rather than ship the value.
            return _redact_raw(normalised)
    if "&#" in s or "%" in s or "\\u" in s or "\\x" in s:
        decoded = _decoded_for_scan(s)
        if decoded != s and _contains_secret_raw(decoded) \
                and not _contains_secret_raw(s):
            # Entity/percent-spelled label: redact the
            # decoded copy fail-closed, as for homoglyphs.
            return _redact_raw(decoded)
    return _redact_raw(s)


_SECRET_KEYS = {
    "password", "passwd", "pwd", "passcode", "pin", "otp", "cvv",
    "cvc",
    "secret", "token", "apikey", "api_key", "access_token",
    "auth_token", "private_key", "seed_phrase", "recovery_code",
    "bank_password", "card_number", "auth_code",
    "authentication_code", "verification_code", "login_code",
    "sign_in_code", "security_code", "access_code", "2fa_code",
    "mnemonic_phrase", "recovery_phrase", "passphrase",
    "security_number", "card_security_code",
    "card_security_number", "atm_pin", "session_id", "session",
    "cookie", "credentials", "credential", "authorization",
    "bearer", "encryption_key", "signing_key", "master_key",
    "client_secret", "app_secret", "shared_secret",
    "secret_key", "access_key", "token_value", "password_hash",
    "auth", "session_token", "refresh_token", "id_token",
    "signature", "sig", "set_cookie", "jwt", "iban", "ssn",
    "pgpassword", "mysql_pwd", "secret_key_base", "mnemonic",
    "backup_code", "backup_codes", "totp_secret",
    "security_answer", "secret_answer", "ssh_key",
    "gpg_key", "pgp_key", "pass_phrase", "key_pair",
    "keypair", "encryptionkey", "signingkey",
    "accesskey", "sshkey"}
_SECRET_KEY_SUFFIXES = ("_password", "_secret", "_token", "_api_key",
                        "_private_key", "_passcode", "_signature",
                        "_pwd", "_key_base")


# --- shared secret-key judgement for the other lanes ---------
#
# Seven lanes carried their own _is_secret_key.  Five shared
# one shape (deliberation candidate/decision_point/preference,
# escalation, verification/failure) differing only in the
# non-string verdict, the strong-substring tuple and the
# key-parts tuple; two shared another (conversation/answers,
# daemon/logs) differing in label tuple, an auth/bearer scan
# (answers) and credential code/link/connection compounds
# (logs).  Those differences are parameters below; each lane
# keeps its constants and a thin wrapper, lazy-importing this
# module as before.  This module's own _is_secret_key and
# actions/result's are genuinely different algorithms (stem
# stripping / whole-label credential stores) and stay separate.

_STRONG_SECRET_PARTS = (
    "password", "passwd", "secret", "token", "apikey",
    "privatekey", "credential", "authorization", "cookie",
    "sessionid", "otp", "cvv", "passphrase", "bearer",
    "signingkey", "encryptionkey", "accesskey", "sshkey")


def secret_key_by_parts(key: Any, parts, *,
                        strong=_STRONG_SECRET_PARTS,
                        non_str: bool = True) -> bool:
    """Secret-labelled key by strong substring or key part:
    camelCase/separator spellings (authToken, my_password_value,
    clientSecretValue) cannot slip past the redaction."""
    if not isinstance(key, str):
        return non_str
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_",
                    fold_key_name(key))
    norm = re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")
    compact = norm.replace("_", "")
    if any(part in compact for part in strong):
        return True
    return any(part == norm or norm.endswith("_" + part)
               or norm.startswith(part + "_") for part in parts)


def secret_key_by_labels(key: str, labels, *,
                         metadata_segments, label_tails,
                         auth_bearer_scan: bool = False,
                         credential_compounds: bool = False) -> bool:
    """Compound/glued assignment name carrying a credential
    (xtoken, token2, my_token_value, accessToken); metadata
    names and ordinary label-containing words stay usable.
    ``auth_bearer_scan`` (conversation answers) also scans
    glued auth/bearer labels; ``credential_compounds`` (daemon
    logs) also treats credential code/link/connection
    compounds as secret even with no classic label word."""
    key = fold_key_name(key)
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", spaced)
    segments = [s for s in re.split(
        r"[^a-z0-9]+", spaced.lower()) if s]
    if not segments:
        return False
    if len(segments) > 1 and segments[-1] in metadata_segments:
        return False
    if any(_CODE_SEGMENT_RE.fullmatch(seg)
           for seg in segments):
        return True
    if credential_compounds:
        segs = [{"codes": "code", "links": "link",
                 "keys": "key"}.get(x, x) for x in segments]
        if "code" in segs and any(x in (
                "verification", "recovery", "backup", "auth",
                "security", "login", "mfa", "2fa", "one", "sign")
                for x in segs):
            return True
        if "link" in segs and any(x in (
                "magic", "reset", "login", "signin", "sign",
                "recovery", "invite", "activation",
                "verification") for x in segs):
            return True
        if "dsn" in segs:
            return True
        if segs[-1:] in (["url"], ["uri"]) and any(x in (
                "database", "db", "webhook", "connection",
                "mongodb", "mongo", "redis", "postgres",
                "postgresql", "mysql", "amqp", "kafka",
                "mariadb", "oracle", "mssql", "sqlserver")
                for x in segs):
            return True
        if segs[:2] in (["connection", "string"],
                        ["connection", "uri"]):
            return True
    compact = "".join(segments)
    if compact in ("auth", "bearer", "jwt", "signature", "sig"):
        return True
    scan_labels = (("auth", "bearer") + tuple(labels)
                   if auth_bearer_scan else labels)
    for label in scan_labels:
        idx = compact.find(label)
        while idx >= 0:
            tail = compact[idx + len(label):]
            if tail in label_tails or tail.isdigit():
                return True
            idx = compact.find(label, idx + 1)
    return False


def _is_secret_key(key: Any) -> bool:
    # CamelCase keys (accessToken, privateKey, sessionId) are
    # the same credential names as their snake_case twins.
    # Fullwidth/zero-width spellings are too: normalise like
    # the placeholder predicate before judging the name.
    raw = fold_key_name(key if isinstance(key, str)
                        else str(key))
    raw = _CAMEL_LOWER_RE.sub("_", raw)
    raw = _CAMEL_UPPER_RE.sub("_", raw)
    k = _KEY_CLEAN_RE.sub("_", raw.lower())
    k = _UNDERSCORE_RUN_RE.sub("_", k).strip("_")
    if k in _SECRET_KEYS or k.endswith(_SECRET_KEY_SUFFIXES) \
            or (k.endswith("password") and len(k) > len("password")):
        return True
    # Numbered/value/code spellings of the same names, in
    # any stacking order: token2, secret123, apiKeyValue,
    # otp_code, passwordValue2, apiKey2Value. Strip the
    # decorations iteratively; the remaining stem must
    # itself be a secret name, so token_count /
    # password_length metadata keys stay usable.
    stem = k
    for _ in range(4):
        stripped = _STEM_DIGITS_RE.sub("", stem)
        for suffix in ("_value", "_code"):
            if stripped.endswith(suffix):
                stripped = stripped[:-len(suffix)]
        if stripped == stem:
            break
        stem = stripped
        if stem in _SECRET_KEYS or stem.endswith(
                _SECRET_KEY_SUFFIXES) or stem in (
                "otp", "pin", "cvv", "cvc", "totp", "auth",
                "verification", "security", "access",
                "login", "recovery", "backup"):
            return True
    return False


_MAX_OBJ_DEPTH = 32


def redact_obj(obj: Any, _depth: int = 0, _seen=None) -> Any:
    # Bounded and cycle-safe: a self-referential or absurdly
    # nested payload is withheld, never a RecursionError that
    # callers might catch-and-send-raw. Sets/bytes are scanned
    # too -- a secret in a set is still a secret.
    if _depth > _MAX_OBJ_DEPTH:
        return "[redacted]"
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, (bytes, bytearray)):
        text = bytes(obj).decode("utf-8", "replace")
        # Copy: returning the caller's bytearray aliased the
        # "redacted" result to later mutation.
        return b"[redacted]" if contains_secret(text) \
            else bytes(obj)
    if isinstance(obj, dict):
        seen = _seen if _seen is not None else set()
        if id(obj) in seen:
            return "[redacted]"
        seen = seen | {id(obj)}
        out = {}
        for k, v in obj.items():
            # A secret used as a dict key is still a secret,
            # in whatever hashable shape it arrived: str,
            # bytes, or a tuple/frozenset carrying one.
            if isinstance(k, str):
                safe_key = redact(k) if contains_secret(k) else k
            elif isinstance(k, (bytes, bytearray)):
                text = bytes(k).decode("utf-8", "replace")
                safe_key = "[redacted]" if contains_secret(
                    text) else bytes(k)
            elif isinstance(k, (tuple, frozenset)):
                cleaned = redact_obj(k, _depth + 1, seen)
                safe_key = tuple(cleaned) \
                    if isinstance(k, tuple) else frozenset(
                        cleaned if isinstance(cleaned, list)
                        else [cleaned])
            else:
                safe_key = k
            if safe_key in out:
                # Two distinct keys redacting to one name
                # silently overwrote the first entry.
                suffix = 2
                while True:
                    if isinstance(safe_key, str):
                        candidate = f"{safe_key}#{suffix}"
                    elif isinstance(safe_key, bytes):
                        candidate = safe_key + \
                            f"#{suffix}".encode()
                    elif isinstance(safe_key, tuple):
                        candidate = safe_key + (f"#{suffix}",)
                    elif isinstance(safe_key, frozenset):
                        candidate = safe_key | {f"#{suffix}"}
                    else:
                        candidate = f"{safe_key}#{suffix}"
                    if candidate not in out:
                        safe_key = candidate
                        break
                    suffix += 1
            if _is_secret_key(k):
                out[safe_key] = "[redacted]"
            else:
                out[safe_key] = redact_obj(v, _depth + 1, seen)
        return out
    if isinstance(obj, (list, tuple, set, frozenset)):
        seen = _seen if _seen is not None else set()
        if id(obj) in seen:
            return "[redacted]"
        seen = seen | {id(obj)}
        items = [redact_obj(v, _depth + 1, seen) for v in obj]
        if isinstance(obj, (set, frozenset)):
            try:
                return type(obj)(items)
            except TypeError:
                return items
        return items
    return obj


def payload_has_secret(obj: Any, _depth: int = 0,
                       _seen=None) -> bool:
    if _depth > _MAX_OBJ_DEPTH:
        return True  # uninspectable depth: fail closed
    if isinstance(obj, str):
        return contains_secret(obj)
    if isinstance(obj, (bytes, bytearray)):
        return contains_secret(
            bytes(obj).decode("utf-8", "replace"))
    if isinstance(obj, dict):
        seen = _seen if _seen is not None else set()
        if id(obj) in seen:
            return False
        seen = seen | {id(obj)}
        return any(
            (_is_secret_key(k) and bool(v))
            or (isinstance(k, str) and contains_secret(k))
            or (isinstance(k, (bytes, bytearray))
                and contains_secret(
                    bytes(k).decode("utf-8", "replace")))
            or (isinstance(k, (tuple, frozenset))
                and payload_has_secret(k, _depth + 1, seen))
            or payload_has_secret(v, _depth + 1, seen)
            for k, v in obj.items())
    if isinstance(obj, (list, tuple, set, frozenset)):
        seen = _seen if _seen is not None else set()
        if id(obj) in seen:
            return False
        seen = seen | {id(obj)}
        return any(payload_has_secret(v, _depth + 1, seen)
                   for v in obj)
    return False
