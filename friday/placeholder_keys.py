"""Template placeholder keys are not keys.

A fresh install often starts from a copied ``.env.example`` or a
setup guide.  Values like ``change-me`` or ``nvapi-xxxx`` in that
file must never count as a configured panel/provider key: the
panel would otherwise accept a publicly known "secret", a
non-loopback bind would look protected, and setup would report a
key where none was ever pasted.  One shared predicate so auth,
env seeding, the doctor and the paste-key flow agree.
"""
from __future__ import annotations

import re
import unicodedata

_EXACT = {
    "", "change-me", "changeme", "change_me", "your-key-here",
    "your_key_here", "your-api-key", "your_api_key", "placeholder",
    "todo", "tbd", "example", "example-key", "sample-key",
    "insert-key-here", "insert_key_here", "replace-me",
    "replace_me", "replace-with-your-key", "none", "null",
    "undefined", "xxx", "xxxx", "xxxxx", "...", "sk-...",
    "nvapi-...", "sk-or-...", "password", "admin", "letmein",
    "123456", "default", "test", "demo", "sample", "yourkey",
    "redacted", "n/a", "na", "hidden", "masked",
    "not-set", "notset", "unset", "empty", "blank",
    "missing", "no-key", "nokey", "temp-key",
    "temporary-key", "fill-me-in", "fillmein",
    "coming-soon", "my-key-here", "notrealkey",
    "this-is-not-real", "not-a-real-key",
    "demokey", "samplekey", "examplekey", "defaultkey",
    # crazy230: not-yet-configured spellings and the
    # publicly-known weak passwords are the same
    # placeholder class as change-me.
    "unknown", "not-configured", "not configured",
    "unconfigured", "pending", "byok", "notprovided",
    "tba", "tbc", "qwerty", "asdfgh", "zxcvbn",
    "iloveyou", "monkey", "dragon", "football",
    "abc123", "abcd1234", "will-add-later",
    # crazy246: not-yet-set spellings past crazy230 and
    # publicly-known filler values are the same class.
    "fixme", "none-set", "nil", "void", "absent",
    "foobar", "lorem", "awaiting", "in-progress",
    "disabled", "off", "later", "skip", "skipped",
    "qazwsx", "1q2w3e4r",
    # Crazy264: not-applicable / boolean / nope fillers
    # and the glued secretkey template.
    "not applicable", "not-applicable", "nan", "false",
    "true", "nope", "secretkey",
    # Crazy285: glued change-this, not-yet-given and
    # redaction-word fillers are the same class.
    "changethis", "not-given", "unspecified", "omitted",
    "censored", "concealed", "zero",
    # Crazy302: incomplete/unfilled not-yet-set fillers.
    "incomplete", "unfilled",
    # crazy305: bare weak dictionary words and the
    # alternating column walk are the same filler.
    "baseball", "superman", "q1w2e3r4",
    # crazy338: not-available/unavailable/to-be-decided
    # not-yet-set fillers and obscured/withheld/
    # suppressed/blacked-out redaction words.
    "not-available", "unavailable", "to-be-decided",
    "obscured", "withheld", "suppressed", "blacked-out",
    # crazy356: not-known and not-disclosed/undisclosed/
    # removed fillers are the same class.
    "not-known", "not-disclosed", "undisclosed", "removed",
}
# Provider-shaped templates: nvapi-xxxx, sk-or-your-key, gsk_0000.
_TEMPLATE_TAIL = re.compile(
    r"^(?:x+|\*+|0+|\.+|(?:x{3,}|\*{3,}|0{3,})\d*|your[-_].*|example.*|placeholder.*|"
    r"insert[-_].*|replace[-_].*|change[-_]?me.*|"
    # crazy177: todo123 / changeme123 numbered templates and
    # a repeated-character tail (sk-aaaaaaaaaaaa) are the
    # same publicly-known placeholder.
    r"(?:todo|tbd|changeme|placeholder)\d*|(.)\1{7,})$",
    re.IGNORECASE)
# Segment-wise templates: xxxx-xxxx, 0000-0000, your-api-key-here,
# insert-your-key-here -- every segment is template vocabulary.
_TEMPLATE_SEGMENTS = {
    "x", "xx", "xxx", "xxxx", "xxxxx", "0", "00", "000", "0000",
    "your", "insert", "replace", "change", "me", "api", "key",
    "here", "placeholder", "example", "sample", "todo", "tbd",
    "token", "secret", "value", "goes", "paste", "enter", "add",
    "please", "this", "that", "dummy", "fake", "mock",
    "redacted", "not", "a", "real", "temp", "temporary",
    "hidden", "masked", "missing", "empty", "blank",
    "unset", "set", "fill", "coming", "soon", "my",
    "unknown", "pending", "awaiting", "configured",
    "provided", "own", "bring", "use", "put", "with",
    "no", "will", "to", "be", "added", "name",
    "yet",
    # Crazy285: to-be-filled / awaiting-configuration /
    # null-value segment spellings.
    "filled", "configuration", "null", "none",
}
_TEMPLATE_WORD = re.compile(
    r"^(?:x+|\*+|0+|\.+)$", re.IGNORECASE)
_PREFIXES = ("nvapi-", "nvapi_", "sk-or-", "sk-or_", "sk-",
             "sk_", "gsk_", "gsk-", "AIza", "github_pat_",
             "xai-", "hf_", "r8_", "pplx-", "rk_test_",
             "rk_live_", "AKIA", "AIzaSy",
             # crazy305 Slack-shaped prefixes.
             "xoxb-", "xoxp-", "xoxa-", "xoxr-", "xoxs-",
             # crazy323 GitHub/GitLab/DO/webhook/npm/PyPI/
             # Stripe-shaped prefixes: an example-marked
             # tail under them is the same template.
             "ghp_", "gho_", "ghu_", "ghs_", "ghr_",
             "glpat-", "dop_v1_", "whsec_", "npm_",
             "pypi-", "sk_live_", "sk_test_",
             # crazy341 Slack-app/SendGrid/Stripe-publishable/
             # Google-oauth/Databricks/Shopify/Mailgun/
             # Facebook-shaped prefixes likewise.
             "xapp-", "SG.", "pk_test_", "pk_live_",
             "cs_test_", "ya29.", "dapi", "shpat_",
             "key-", "EAACEdEose0cBA")


def is_redacted_marker(value) -> bool:
    """True for a display redaction marker, however wrapped.

    Settings/profile surfaces display a stored secret as
    ``<redacted>``; pasting that back in any presentation
    spelling -- ``(redacted)``, ``**redacted**``,
    ``Bearer <redacted>``, ``<redacted>.`` -- is still the
    marker, never a value a user can set, and saving it
    must not clobber the stored secret behind it. Narrower
    than is_placeholder_key: ordinary template words
    (``default``, ``example``) can be legitimate setting
    values and are not markers.
    """
    if not isinstance(value, str):
        return False
    text = "".join(
        c for c in unicodedata.normalize("NFKC", value)
        if unicodedata.category(c) != "Cf")
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in text):
        return False
    # Crazy285: dot and x mask runs are the same display
    # marker as star/bullet runs.
    if re.fullmatch(r"[*\u2022\u25cf#.xX]{3,}", text.strip()):
        return True
    for _ in range(6):
        stripped = text.strip()
        wrapper = re.match(
            r"(?i)(?:(?:bearer|basic|token)(?=[\s<\[{(\"'`])\s*|"
            r"[a-z][a-z0-9_-]*\s*[:=]\s*)(.+)$", stripped)
        if wrapper:
            stripped = wrapper.group(1).strip()
        stripped = stripped.strip(
            " \t\"'`*_<[{(\u00ab\u3010\u3008~|=/-\\#@%").strip(
            " \t\"'`*_>]})\u00bb.!:;,?~|=/-\\】\u3009#@%"
        ).strip()
        if stripped == text:
            break
        text = stripped
    # "<redacted>123": closing wrapper before the number.
    # Hidden/masked are the same display marker in other
    # UIs; a mask run ("***", bullets) likewise. A
    # key/value suffix or a counter does not make the
    # marker a settable value, while "redacted-notes"
    # stays an ordinary word.
    # Crazy285: censored/concealed are the same display
    # marker in other UIs.
    # Crazy302: private/secret are the same display
    # marker in other UIs ([private], private123).
    _words = (r"redacted|hidden|masked|censored|"
              r"concealed|private|secret|"
              # crazy338: obscured/withheld/suppressed/
              # blacked-out are the same display marker.
              r"obscured|withheld|suppressed|blacked-out|"
              # crazy356: not-disclosed/undisclosed/
              # omitted/removed are the same marker.
              r"not-disclosed|undisclosed|omitted|removed")
    # crazy356: an x- prefix (x-redacted) is the same
    # display marker presentation.
    _marker = r"(?:x[-_ ]?)?(?:" + _words + r")"
    text = re.sub(
        r"^[<\[{(\u3010\u3008]*(" + _words + r")"
        r"[>\]})\u3011\u3009]+(\d*)$",
        r"\1\2", text, flags=re.IGNORECASE)
    if re.fullmatch(r"[*\u2022\u25cf#.xX]{3,}", text):
        return True
    if re.fullmatch(
            r"(?:key|value|token|secret)[-_ ]?"
            + _marker + r"(?:[-_ ]?\d+)?",
            text, re.IGNORECASE):
        return True
    return re.fullmatch(
        _marker
        + r"(?:[-_ ]?(?:key|value|token|secret))?"
        r"(?:[-_ ]?\d+)?", text,
        re.IGNORECASE) is not None


def is_placeholder_key(value) -> bool:
    """True for empty/template values, False for a real-looking
    key.  Deliberately narrow: a short user-chosen panel key is
    weak but real, and is not second-guessed here."""
    if not isinstance(value, str):
        return True
    text = value.strip()
    # Bracket/backtick/quote wrappers are presentation, not
    # value: "[insert key]", "{your-api-key}", "`change-me`".
    for _ in range(4):
        stripped = text.strip().strip("\"'`").strip()
        if len(stripped) >= 2 and (
                (stripped[0], stripped[-1]) in (
                    ("[", "]"), ("{", "}"), ("(", ")"))):
            stripped = stripped[1:-1].strip()
        if stripped == text:
            break
        text = stripped
    text = text.rstrip("!").strip()
    # Fullwidth/zero-width spellings of a template are the
    # same publicly-known placeholder ("change\u200b-me").
    text = "".join(
        c for c in unicodedata.normalize("NFKC", text)
        if unicodedata.category(c) != "Cf")
    if any(ord(c) < 0x20 or ord(c) == 0x7f for c in text):
        # CR/LF in a key is header/log injection, never a key.
        return True
    # Pasted wrappers are not values: "Bearer <key>" and
    # "api_key=<key>" judge the inner value, so a template
    # inside the wrapper is still a template.
    # Wrappers nest ("Authorization: Bearer change-me"):
    # strip them all, bounded, judging the innermost value.
    for _ in range(3):
        wrapper = re.match(
            r"(?i)(?:(?:bearer|basic|token)(?=[\s<\[{(\"'`])\s*|[a-z][a-z0-9_-]*\s*[:=]\s*)(.+)$",
            text)
        if not wrapper:
            break
        text = wrapper.group(1).strip().strip("\"'`").strip()
        # "Bearer [redacted]": bracket wrapper inside the
        # auth wrapper is presentation too.
        for _ in range(4):
            stripped = text.strip().strip("\"'`").strip()
            if len(stripped) >= 2 and (
                    (stripped[0], stripped[-1]) in (
                        ("[", "]"), ("{", "}"), ("(", ")"))):
                stripped = stripped[1:-1].strip()
            if stripped == text:
                break
            text = stripped
    if is_redacted_marker(value):
        return True
    low = text.lower()
    if low in _EXACT:
        return True
    if (text.startswith("<") and text.endswith(">")) or \
            (text.startswith("${") and text.endswith("}")) or \
            (text.startswith("{{") and text.endswith("}}")):
        return True
    # Env-reference spellings are not values: $API_KEY,
    # %API_KEY%, env:API_KEY.
    if re.fullmatch(r"\$[A-Za-z_][A-Za-z0-9_]*", text) or \
            re.fullmatch(r"\$\([A-Za-z_][A-Za-z0-9_]*\)", text) or \
            re.fullmatch(r"%[A-Za-z_][A-Za-z0-9_]*%", text) or \
            re.fullmatch(r"env:(?://)?[A-Za-z_][A-Za-z0-9_]*",
                         text, re.IGNORECASE):
        return True
    if set(text) <= {"x", "X", "*", ".", "0", "-", "_", "#",
                     "?", "\u2022", "\u25cf"} \
            and len(text) >= 3:
        return True
    # Numbered mask: xxxx1234 is the same template as xxxx.
    if re.fullmatch(r"(?:x{3,}|\*{3,}|\.{3,}|0{3,})\d*",
                    low):
        return True
    # Glued template phrases: yourkeyhere, insertkeyhere.
    if re.fullmatch(
            r"(?:your|insert|enter|paste|replace|add)"
            r"(?:api)?key(?:here)?", low):
        return True
    segments = [seg for seg in re.split(r"[-_./ ]+", low) if seg]
    # A numbered tail segment (your-key-here123) is the
    # same template phrase with a counter glued on.
    if len(segments) >= 2 and all(
            re.sub(r"\d+$", "", seg) in _TEMPLATE_SEGMENTS
            or _TEMPLATE_WORD.match(seg)
            or seg.isdigit() for seg in segments):
        return True
    # Letter-spaced template ("y o u r k e y") and a numbered
    # template phrase ("change-me-123", "changeme123") judge
    # as their joined spelling (crazy177).
    joined = "".join(segments)
    if joined in _EXACT or re.fullmatch(
            r"(?:your|insert|enter|paste|replace|add)"
            r"(?:api)?key(?:here)?\d*|changeme\d*|todo\d*|"
            r"(?:placeholder|dummy|fake|mock|sample|example|"
            r"redacted)\d+",
            joined):
        return True
    if len(segments) >= 2 and segments[:2] == ["change", "me"] \
            and all(seg.isdigit() for seg in segments[2:]):
        return True
    # Numbered template word alone (crazy195): test123456789 /
    # demo123 / default123 / password123456 / letmein123 are
    # publicly-known placeholders with a counter glued on.
    # Anchored to the whole value, so a real key merely
    # containing the word (testament...) stays real.
    if re.fullmatch(
            r"(?:test|demo|default|password|letmein|dummy|"
            r"fake|sample|example|temp|notreal|tbd|none|"
            r"null|undefined|secret|token|apikey|"
            r"demokey|samplekey|examplekey|defaultkey|"
            r"admin|welcome|hidden|masked|qwerty|root|user|"
            r"unknown|pending|guest|testing|key|foo|xyz|"
            # Crazy264: pass/passwd/pwd numbered forms.
            r"aaa|fixme|pass|passwd|pwd|"
            # crazy267: numbered publicly-known weak
            # dictionary passwords are the same filler.
            r"monkey|dragon|football|sunshine|princess|"
            r"login|starwars|whatever|freedom|superman|"
            r"batman|bearer|auth|iloveyou|shadow|master|hello|"
            r"michael|jennifer|jordan|hunter|charlie|"
            r"thomas|daniel|jessica|pepper|1234567|"
            # Crazy285: more numbered weak/template words.
            r"temporary|world|computer|internet|baseball|"
            r"killer|donald|passw|mykey|"
            # Crazy302/305: change123 and more numbered
            # publicly-known weak dictionary passwords.
            r"change|harley|ranger|buster|soccer|hockey|"
            r"george|tigger|andrew|joshua|nicole|anthony|"
            r"justin|andrea|pokemon|naruto|lol|private|"
            # Crazy320: more numbered weak dictionary
            # passwords (names, gems/metals, seasons,
            # weekdays, places and cricket names).
            r"michelle|matthew|ginger|diamond|golden|"
            r"silver|summer|winter|autumn|spring|monday|"
            r"tuesday|wednesday|thursday|friday|saturday|"
            r"sunday|india|mumbai|delhi|cricket|sachin|"
            r"virat|dhoni|"
            # Crazy338: more numbered weak dictionary
            # passwords (common names, sports, places,
            # animals, colours and foods).
            r"robert|james|john|mary|patricia|linda|"
            r"barbara|elizabeth|susan|william|david|"
            r"richard|joseph|charles|tennis|golf|boxing|"
            r"kabaddi|pune|nashik|nagpur|chennai|kolkata|"
            r"bangalore|hyderabad|jaipur|kerala|punjab|"
            r"tiger|lion|elephant|panda|purple|orange|"
            r"pink|black|white|pizza|burger|coffee|"
            r"chocolate|mango|banana|apple|"
            # crazy348: stub/bogus/phony/sham numbered
            # template words are the same filler.
            r"stub|bogus|phony|sham|trustno|"
            # Crazy356: more numbered weak dictionary
            # passwords (names, sports, places, colours,
            # brands and months).
            r"sarah|ashley|taylor|badminton|volleyball|"
            r"ahmedabad|lucknow|surat|indore|bhopal|patna|"
            r"rabbit|green|yellow|samsung|iphone|android|"
            r"windows|google|yahoo|hotmail|gmail|january|"
            r"february|march|april|june|july|august|"
            r"september|october|november|december)"
            r"\d+",
            low):
        return True
    # Sequential-walk filler (crazy288): abc123456 and
    # glued testkey12345 are publicly-known walks; a short
    # counter (testkey123, test-key-123) stays a weak but
    # real chosen key, as before.
    if re.fullmatch(
            r"(?:abc|abcd|testkey)"
            r"(?:0123|01234|012345|0123456|01234567|"
            r"1234|12345|123456|1234567|12345678|"
            r"2345|23456|3456|34567|4567|45678)",
            low):
        return True
    # Leet spellings of a template word (crazy264):
    # p@ssw0rd is password with presentation glyphs.
    # Judge the leet spelling of the word part only: a
    # trailing counter (passw0rd123) is digits, not leet
    # glyphs for i/e (crazy267).
    _leet = re.sub(r"\d+$", "", low).translate(str.maketrans({
        "@": "a", "0": "o", "1": "i", "3": "e",
        "$": "s", "4": "a", "5": "s", "7": "t"}))
    if _leet != low and (
            _leet in _EXACT or re.fullmatch(
                r"(?:password|pass|passwd|secret|admin|"
                r"letmein|welcome)\d*", _leet)):
        return True
    # Repeated short units (12121212 / abababab /
    # 12341234) and keyboard walks (asdf1234 / zxcv1234:
    # a row walk plus a digit walk) are the same
    # publicly-known filler (crazy246). Whole-value only,
    # so a real key containing a walk stays real.
    if len(low) >= 6 and any(
            len(low) % unit == 0
            and low == low[:unit] * (len(low) // unit)
            for unit in range(2, len(low) // 2 + 1)):
        return True
    # Short repeated-digit fillers (crazy264): 1111/9999.
    if len(low) >= 4 and low.isdigit() and \
            len(set(low)) == 1:
        return True
    # Paired-unit fillers (crazy264): 112233 / aabbcc.
    if len(low) >= 6 and len(low) % 2 == 0 and all(
            low[i] == low[i + 1]
            for i in range(0, len(low), 2)):
        return True
    _rows = ("qwertyuiop", "asdfghjkl", "zxcvbnm",
             "1234567890")
    if len(low) >= 6 and (
            any(low in row or low in row[::-1]
                for row in _rows)
            or re.fullmatch(
                r"(?:qwerty|asdf|zxcv|qwe)\d{3,}", low)):
        return True
    # Crazy285 walks: a full row plus a digit walk
    # (zxcvbnm123), a column plus digits (qaz123), digits
    # plus a row start (123qwe), an alternating
    # letter/digit sequence (a1b2c3) and a doubled letter
    # plus a digit sequence (aa123456) are the same
    # publicly-known filler, whole-value only.
    _walk = re.fullmatch(r"([a-z]{3,})(\d{3,})", low)
    _walk_rev = re.fullmatch(r"(\d{3,})([a-z]{3,})", low)
    if (_walk and any(_walk.group(1) in row
                      or _walk.group(1) in row[::-1]
                      for row in _rows[:3])) or \
            (_walk_rev and any(
                _walk_rev.group(2) in row
                or _walk_rev.group(2) in row[::-1]
                for row in _rows[:3])) or \
            re.fullmatch(
                r"(?:qaz|wsx|edc|rfv|tgb|yhn|ujm)\d{3,}",
                low) or \
            re.fullmatch(r"(?:[a-z]\d){3,}", low) and \
            [ord(low[i]) for i in range(0, len(low), 2)] == \
            list(range(ord(low[0]),
                       ord(low[0]) + len(low) // 2)) or \
            re.fullmatch(r"([a-z])\1\d{5,}", low):
        return True
    # Keyboard column walks (crazy264): 1qaz2wsx,
    # zaq12wsx, qweasdzxc are the same public filler
    # down the columns instead of across a row.
    _cols = ("1qaz", "2wsx", "3edc", "4rfv", "5tgb",
             "6yhn", "7ujm")
    if len(low) >= 6 and (
            re.fullmatch(
                r"(?:" + "|".join(
                    _cols + tuple(c[::-1] for c in _cols))
                # crazy341: a digit walk after the column
                # walk (1qaz2wsx123) is the same filler.
                + r")+\d*", low)
            or re.fullmatch(
                r"(?:qweasdzxc|qazwsxedc|zxcasdqwe)\d*",
                low)
            # Crazy302: alternating letter/digit column
            # walks (q1w2e3r4, p0o9i8u7) are the same
            # public filler down the columns.
            or re.fullmatch(
                r"(?:q1w2e3r4|p0o9i8u7|a1s2d3f4|"
                r"z1x2c3v4|1q2w3e4r|0p9o8i7u)", low)):
        return True
    # Repeated-character and sequential whole values
    # (aaaaaaaa / 11111111 / 12345678 / 87654321) are
    # publicly-known placeholders, not chosen keys.
    if len(low) >= 8 and (
            len(set(low)) == 1
            or low in "01234567890123456789"
            or low in "98765432109876543210"
            or low in "abcdefghijklmnopqrstuvwxyz"
            or low in "zyxwvutsrqponmlkjihgfedcba"):
        return True
    # Repeated template word with a counter glued between
    # or around the repeats (crazy272): testtest123,
    # test123test, demo123demo, password123password and a
    # repeated unit with a counter (abcd1234abcd) are the
    # same publicly-known filler; a chosen key's digit-
    # stripped core is no template repetition.
    _core = re.sub(r"\d+", "", low)
    if _core and _core != low and (
            any(_core == w * n for w in (
                "test", "demo", "sample", "example",
                "password", "dummy", "fake", "mock",
                "abcd", "abc", "xyz", "hello")
                for n in (2, 3, 4))
            or any(len(_core) % unit == 0
                   and _core == _core[:unit]
                   * (len(_core) // unit)
                   for unit in range(3, len(_core) // 2 + 1))):
        return True
    # dummy-key / fake-key: a template head with only
    # template/digit tail segments is a template, however
    # the digits are spelled. ("test-key-123" stays a weak
    # but real user-chosen key, deliberately not judged.)
    # Glued template+key (crazy233): dummykey123 /
    # notrealkey123 / fakekey123 is the same template with
    # the separator dropped; a chosen key (chosen-key-233,
    # test-key-123) carries no template head.
    if re.fullmatch(
            r"(?:dummy|fake|mock|sample|example|notreal|demo)"
            r"key\d*", low):
        return True
    # Lorem-ipsum filler (crazy249) is template text, not a
    # chosen key, glued or segmented.
    if re.fullmatch(r"lorem[-_]?ipsum(?:[-_]key)?\d*", low):
        return True
    if len(segments) >= 2 and segments[0] in (
            "dummy", "fake", "mock", "sample",
            "example", "demo") and all(
            seg in _TEMPLATE_SEGMENTS or seg.isdigit()
            or _TEMPLATE_WORD.match(seg)
            for seg in segments[1:]):
        return True
    for prefix in sorted(_PREFIXES, key=len, reverse=True):
        # Provider prefixes pasted in another case ("SK-XXXX",
        # "NVAPI-XXXX") are the same template; a case-sensitive
        # check counted them as real configured keys.
        if low.startswith(prefix.lower()):
            tail = text[len(prefix):]
            if _TEMPLATE_TAIL.match(tail):
                return True
            # Versioned template: sk-or-v1-xxxx -- a version
            # segment does not make the placeholder tail real.
            tail_segments = [seg for seg in
                             re.split(r"[-_]+", tail.lower()) if seg]
            # A template segment anywhere in the tail
            # (sk-proj-xxxx, nvapi-abc-xxxx) is a template:
            # a version/product segment before it does not
            # make the placeholder tail a real key.
            if any(_TEMPLATE_WORD.match(seg)
                   and len(seg) >= 3 for seg in tail_segments):
                return True
            if tail_segments and all(
                    seg in _TEMPLATE_SEGMENTS
                    or _TEMPLATE_WORD.match(seg)
                    or re.fullmatch(r"v\d+", seg)
                    for seg in tail_segments) and any(
                    _TEMPLATE_WORD.match(seg)
                    or seg in ("your", "placeholder", "example",
                               "insert", "replace", "change")
                    for seg in tail_segments):
                return True
            # Template tail under a provider prefix (crazy195):
            # sk-fakefakefake, sk-notreal123, sk-dummy123,
            # sk-temp123, sk-test123, sk-ant-yourkey and a
            # sequential tail (sk-1234567890, sk-abcdefghij)
            # are publicly-known placeholders. Segment-anchored,
            # so testamentRealLooking... stays a real key.
            tail_low = tail.lower()
            # Documented example credential (crazy305):
            # the AWS docs example key ends in EXAMPLE;
            # an example-marked provider tail is a
            # template wherever the marker sits.
            if "example" in tail_low:
                return True
            if re.fullmatch(
                    # Crazy302: sk-test/sk-demo and a
                    # repeated-letter tail (sk-yyyy).
                    r"(?:test|demo|sample|example)|"
                    r"([a-z])\1{3,}|"
                    r"(?:fake|dummy|mock|temp|unknown|pending|qwerty|"
                    r"sample|example|notreal|yourkey|yourkeyhere|tempkey|"
                    r"your[-_]?key|placeholder|todo|tbd|default|"
                    r"redacted|hidden|masked|fixme|"
                    r"changeme)(?:[-_]?\d+)?", tail_low) or \
                    re.fullmatch(
                        r"(?:test|demo)\d{4,}", tail_low) or \
                    re.fullmatch(
                        r"(?:fake|dummy|mock|test|demo){2,}\d*",
                        tail_low) or any(
                    seg in ("yourkey", "fake", "dummy",
                            "temp", "notreal")
                    or re.fullmatch(
                        r"(?:fake|dummy|temp|notreal)\d+|"
                        r"(?:test|demo)\d{4,}", seg)
                    for seg in tail_segments):
                return True
            # Crazy285: a short sequential/repeated tail
            # (sk-123456, sk-abcdef, sk-aaaaaa) is the same
            # placeholder at six characters, not only eight.
            if len(tail_low) >= 6 and (
                    len(set(tail_low)) == 1
                    or tail_low in "01234567890123456789"
                    or tail_low in
                    "abcdefghijklmnopqrstuvwxyz"
                    or tail_low in
                    "98765432109876543210"
                    or tail_low in
                    "zyxwvutsrqponmlkjihgfedcba"):
                return True
            # Sequence-concat tail (crazy341): a digit
            # sequence glued to a letter sequence
            # (1234567890abcdefghij) is the same publicly
            # known filler in either order.
            _seq = re.fullmatch(
                r"(\d{4,})([a-z]{4,})|([a-z]{4,})(\d{4,})",
                tail_low)
            if _seq:
                _digits = _seq.group(1) or _seq.group(4)
                _letters = _seq.group(2) or _seq.group(3)
                if (_digits in "01234567890123456789"
                        or _digits in
                        "98765432109876543210") and (
                        _letters in
                        "abcdefghijklmnopqrstuvwxyz"
                        or _letters in
                        "zyxwvutsrqponmlkjihgfedcba"):
                    return True
            return False
    # Any provider-shaped prefix with a template tail
    # ("acme-xxxx", "svc_0000") is the same placeholder,
    # whatever the vendor prefix is.
    if re.fullmatch(
            r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*[-_]"
            r"(?:x{3,}|\*{3,}|0{3,}|\.{3,})\d*",
            low):
        return True
    return False


def real_key_or_empty(value) -> str:
    """The value if it is a real key, else "" (fail closed).

    A pasted wrapper ("Bearer <key>", "api_key=<key>") is
    presentation, judged by its inner value above; returning
    the wrapper whole would ship "Bearer Bearer ..." as the
    credential, so the inner value is what returns.
    """
    if is_placeholder_key(value):
        return ""
    text = str(value).strip().strip("\"'`").strip()
    for _ in range(3):
        wrapper = re.match(
            r"(?i)(?:(?:bearer|basic|token)(?=[\s<\[{(\"'`])\s*|[a-z][a-z0-9_-]*\s*[:=]\s*)(.+)$",
            text)
        if not wrapper:
            break
        inner = wrapper.group(1).strip().strip("\"'`").strip()
        if not inner or any(ch.isspace() for ch in inner):
            break
        text = inner
    return text
