"""Form/input end-state judgement (crazy58).

A form control is done only when its exact value/state is read
back: a picked date in ISO, a slider at the asked number (not
clamped to its max), the exact dropdown option selected (not a
similar neighbour merely present), a checkbox checked (not
indeterminate), a radio group with exactly the asked one on,
an uploaded file the accept list actually allows, a submit
with success text and no validation error.  Ambiguous input
(03/04/2027 with no locale, 7:30 with no meridiem) is named
ambiguous, never guessed; unreadable state is unknown, never
claimed.  Pure functions over text/elements so every lane
(planner, executor verify, dialogs) judges identically.
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import date

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2,
    "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
    "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8,
    "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
    # Hindi / Marathi month names (crazy142): a Devanagari
    # date is the same exact date, never a guess.
    "जनवरी": 1, "जानेवारी": 1, "फरवरी": 2, "फेब्रुवारी": 2,
    "मार्च": 3, "अप्रैल": 4, "एप्रिल": 4, "मई": 5, "मे": 5,
    "जून": 6, "जुलाई": 7, "जुलै": 7, "अगस्त": 8,
    "ऑगस्ट": 8, "सितंबर": 9, "सप्टेंबर": 9,
    "अक्टूबर": 10, "ऑक्टोबर": 10, "नवंबर": 11,
    "नोव्हेंबर": 11, "दिसंबर": 12, "डिसेंबर": 12,
}
_MONTH_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))
# Locales whose numeric dates are day-first / month-first.
_DAY_FIRST = ("en-in", "en-gb", "en-au", "hi", "mr", "de",
              "fr", "es", "it", "pt", "nl")
_MONTH_FIRST = ("en-us", "en-ca")


def _fold(text) -> str:
    # ASCII fast path (crazy104): NFKC is the identity on
    # ASCII and no ASCII character is category Cf.
    raw = str(text or "")
    if raw.isascii():
        return " ".join(raw.strip().lower().split())
    norm = unicodedata.normalize("NFKC", raw)
    norm = "".join(c for c in norm
                   if unicodedata.category(c) != "Cf")
    return " ".join(norm.strip().lower().split())


def _valid_email(value):
    """Exact email shape (crazy188): double/leading/trailing
    dots are malformed, not a neighbour address."""
    return bool(re.fullmatch(
        r"[^@\s.][^@\s]*@[^@\s.]+(?:\.[^@\s.]+)+",
        str(value or "").strip())) and ".." not in str(value)


def _is_captcha(element):
    label = _fold(getattr(element, "label", ""))
    etype = str(_attrs(element).get("type", "")).lower() \
        if "_attrs" in globals() else ""
    return bool(re.search(
        r"captcha|recaptcha|i am not a robot|"
        r"verify you are human", label)) or \
        "captcha" in etype


def _iso(year, month, day):
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except (TypeError, ValueError):
        return None


def parse_form_date(text, *, locale_hint=""):
    """(iso|None, reason): ok | ambiguous | invalid | no_date.

    A numeric a/b/yyyy where both readings are real dates is
    ambiguous without a named locale: 03/04 is 3 April in
    Thane and March 4 in Ohio, and picking one silently books
    the wrong day.  One part over 12 settles it by itself."""
    raw = _fold(text).strip(" .,")
    if not raw:
        return None, "no_date"
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", raw)
    if m:
        iso = _iso(m.group(1), m.group(2), m.group(3))
        return (iso, "ok") if iso else (None, "invalid")
    m = re.fullmatch(
        rf"(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_ALT})\.?"
        rf"(?:\s*,?\s*(\d{{4}}))?", raw) or re.fullmatch(
        rf"({_MONTH_ALT})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?"
        rf"(?:\s*,?\s*(\d{{4}}))?", raw)
    if m:
        if m.group(2) in _MONTHS:
            day, mon, year = m.group(1), m.group(2), m.group(3)
        else:
            mon, day, year = m.group(1), m.group(2), m.group(3)
        if not year:
            return None, "no_date"   # yearless: which year?
        iso = _iso(year, _MONTHS[mon], day)
        return (iso, "ok") if iso else (None, "invalid")
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})",
                     raw)
    if m:
        a, b, year = int(m.group(1)), int(m.group(2)), m.group(3)
        day_first = _iso(year, b, a)
        month_first = _iso(year, a, b)
        if day_first and month_first and a != b:
            hint = _fold(locale_hint)
            if hint.startswith(_DAY_FIRST):
                return day_first, "ok"
            if hint.startswith(_MONTH_FIRST):
                return month_first, "ok"
            return None, "ambiguous"
        iso = day_first or month_first
        return (iso, "ok") if iso else (None, "invalid")
    if re.search(r"\d", raw) and re.search(
            rf"\b({_MONTH_ALT})\b", raw):
        return None, "invalid"
    return None, "no_date"


def date_in_bounds(iso, minimum="", maximum=""):
    """in_bounds | before_min | after_max | invalid."""
    value, why = parse_form_date(iso)
    if why != "ok":
        return "invalid"
    for bound, verdict in ((minimum, "before_min"),
                           (maximum, "after_max")):
        if bound:
            parsed, bwhy = parse_form_date(bound)
            if bwhy != "ok":
                return "invalid"
            if verdict == "before_min" and value < parsed:
                return verdict
            if verdict == "after_max" and value > parsed:
                return verdict
    return "in_bounds"


_MERIDIEM_WORDS = {
    "am": "am", "pm": "pm",
    # Hindi/Marathi day-part words name the meridiem exactly
    # (crazy142): shaam/sandhyakal is evening, subah/sakal
    # morning.  Bare "baje" names no day part and stays
    # ambiguous below.
    "shaam": "pm", "sham": "pm", "शाम": "pm",
    "संध्याकाळ": "pm", "dopahar": "pm", "दोपहर": "pm",
    "दुपार": "pm", "raat": "pm", "रात": "pm",
    "subah": "am", "सुबह": "am", "सकाळ": "am",
    "savere": "am", "सवेरे": "am",
}


def parse_form_time(text):
    """(HH:MM|None, reason): ok | ambiguous_meridiem | invalid."""
    raw = _fold(text).replace(".", "")
    raw = re.sub(r"\s+baje$", "", raw)
    meridiem = None
    for word, mer in _MERIDIEM_WORDS.items():
        if raw.startswith(word + " "):
            meridiem, raw = mer, raw[len(word):].strip()
            break
        if raw.endswith(" " + word):
            meridiem = mer
            raw = raw[: -len(word)].strip()
            break
    m = re.fullmatch(
        r"(\d{1,2})(?::(\d{2}))?(?::(\d{2}))?\s*(am|pm)?", raw)
    if not m or (m.group(2) is None and not (meridiem
                                             or m.group(4))):
        return None, "invalid"
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    if m.group(3) not in (None, "00"):
        # Nonzero seconds cannot be represented in an HH:MM
        # expectation; dropping them silently is inexact.
        return None, "invalid"
    meridiem = meridiem or m.group(4)
    if minute > 59 or hour > 23:
        return None, "invalid"
    if meridiem:
        if hour < 1 or hour > 12:
            return None, "invalid"
        if meridiem == "pm" and hour != 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
    elif 1 <= hour <= 12:
        # A bare 7:30 on a 12-hour picker is two times.
        return None, "ambiguous_meridiem"
    return f"{hour:02d}:{minute:02d}", "ok"


def _number(raw):
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
        return value if math.isfinite(value) else None
    text = str(raw or "").strip().rstrip("%").strip()
    # Formatted read-back (crazy114): a field showing
    # "₹1,000.00" / "Rs 1,000" / Indian-grouped "1,00,000"
    # holds exactly 1000/100000 -- unreadable made every
    # formatted amount unverifiable. Only a currency marker
    # plus valid western/Indian grouping is stripped; broken
    # grouping ("1,00") and trailing words stay unreadable.
    text = re.sub(r"^(?:₹|\$|€|£|rs\.?|inr|usd)\s*",
                  "", text, flags=re.IGNORECASE)
    if "," in text:
        if not re.fullmatch(
                r"-?(?:\d{1,3}(?:,\d{3})+|"
                r"\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d+)?", text):
            return None
        text = text.replace(",", "")
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def judge_numeric_value(want, readback, *, minimum=None,
                        maximum=None, step=None):
    """exact | clamped_max | clamped_min | step_rounded |
    mismatch | unreadable for a slider/stepper/quantity."""
    want_n, read_n = _number(want), _number(readback)
    if want_n is None or read_n is None:
        return "unreadable"
    if abs(read_n - want_n) < 1e-9:
        return "exact"
    max_n, min_n, step_n = (_number(maximum), _number(minimum),
                            _number(step))
    if max_n is not None and want_n > max_n and \
            abs(read_n - max_n) < 1e-9:
        return "clamped_max"
    if min_n is not None and want_n < min_n and \
            abs(read_n - min_n) < 1e-9:
        return "clamped_min"
    if step_n and step_n > 0:
        base = min_n or 0.0
        snapped = base + round((want_n - base) / step_n) * step_n
        if abs(read_n - snapped) < 1e-9:
            return "step_rounded"
    return "mismatch"


def match_option(want, options):
    """(status, label|None) for dropdown/autocomplete options.

    options: iterable of (label, enabled).  Exact beats similar
    neighbours (India over Indiana); a prefix is only a
    type-ahead candidate -- unique_prefix may be completed by
    typing, ambiguous must be asked, neither is a selection."""
    want_f = _fold(want)
    if not want_f:
        return "no_match", None
    # Fold each label once (crazy104): the exact and prefix
    # passes used to re-fold every option.
    rows = [(str(label),
             enabled is True or enabled == 1
             or _fold(enabled) == "true",
             _fold(label))
            for label, enabled in options
            if isinstance(label, str) and label.strip()]
    exact = [(label, en) for label, en, folded in rows
             if folded == want_f]
    if exact:
        # A hidden/disabled duplicate beside the one enabled
        # exact option is not ambiguity; two enabled exact
        # options are (never pick the first).
        enabled_exact = [label for label, en in exact if en]
        if len(enabled_exact) > 1:
            return "ambiguous", None
        if enabled_exact:
            return "exact", enabled_exact[0]
        return "disabled", exact[0][0]
    prefix = [label for label, en, folded in rows
              if en and folded.startswith(want_f)]
    if len(prefix) == 1:
        return "unique_prefix", prefix[0]
    if len(prefix) > 1:
        return "ambiguous", None
    return "no_match", None


def judge_check_state(want, state):
    """exact | mismatch | indeterminate | unknown."""
    text = _fold(state)
    if text == "mixed":
        return "indeterminate"
    if text not in ("true", "false"):
        return "unknown"
    return "exact" if (text == "true") is bool(want) \
        else "mismatch"


def judge_radio_group(want, group):
    """exact | mismatch | corrupt | disabled | unknown.

    group: iterable of (label, state, enabled).  Exactly one
    radio may be on; two on is a corrupt read, never proof."""
    rows = [(str(label), _fold(state), enabled is True,
             _fold(label))
            for label, state, enabled in group
            if isinstance(label, str) and label.strip()]
    if not rows:
        return "unknown"
    on = [label for label, state, _en, _f in rows
          if state == "true"]
    if len(on) > 1:
        return "corrupt"
    want_f = _fold(want)
    mine = [(state, en) for label, state, en, folded in rows
            if folded == want_f]
    if not mine:
        return "unknown"
    if len(mine) > 1 and len({s for s, _en in mine}) > 1:
        # Duplicate labels in different states: which radio
        # was asked for is unknowable (crazy142).
        return "unknown"
    state, enabled = mine[0]
    if state == "true":
        return "exact"
    if not enabled:
        return "disabled"
    return "mismatch"


_MIME_EXT = {
    "application/pdf": {".pdf"},
    "image/png": {".png"}, "image/jpeg": {".jpg", ".jpeg"},
    "image/jpg": {".jpg", ".jpeg"},
    "audio/mpeg": {".mp3"}, "audio/wav": {".wav"},
    "audio/x-wav": {".wav"}, "video/mp4": {".mp4"},
    "image/gif": {".gif"}, "image/webp": {".webp"},
    "text/plain": {".txt"}, "text/csv": {".csv"},
    "application/zip": {".zip"},
    "application/msword": {".doc"},
    "application/vnd.openxmlformats-officedocument."
    "wordprocessingml.document": {".docx"},
    "application/vnd.ms-excel": {".xls"},
    "application/vnd.openxmlformats-officedocument."
    "spreadsheetml.sheet": {".xlsx"},
}
_EXT_FAMILY = {
    ".png": "image", ".jpg": "image", ".jpeg": "image",
    ".gif": "image", ".webp": "image", ".svg": "image",
    ".mp4": "video", ".mov": "video", ".mp3": "audio",
    ".wav": "audio", ".pdf": "application",
}


def upload_accepted(filename, accept, *, size=None,
                    max_size=None):
    """accepted | rejected_type | rejected_size |
    unknown_accept.  No accept list read = unknown, never a
    claim the site will take the file."""
    name = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    ext = "." + name.rsplit(".", 1)[-1].lower() \
        if "." in name[1:] else ""
    if size is not None and max_size is not None:
        size_n, max_n = _number(size), _number(max_size)
        if size_n is not None and (size_n < 0 or (
                max_n is not None and size_n > max_n)):
            return "rejected_size"
    tokens = [t.strip().lower()
              for t in str(accept or "").split(",") if t.strip()]
    if not tokens:
        return "unknown_accept"
    for token in tokens:
        if token in ("*", "*/*"):
            return "accepted"
        if token.startswith("*."):
            token = token[1:]
        if token.startswith("."):
            # ".tar.gz" is a real accept token; endswith is
            # safe (".pdf" does not match "evil.pdf.exe" or a
            # file literally named ".pdf").
            if ext == token or (len(name) > len(token)
                                 and name.lower().endswith(token)):
                return "accepted"
        elif token.endswith("/*"):
            if _EXT_FAMILY.get(ext) == token[:-2]:
                return "accepted"
        elif ext in _MIME_EXT.get(token, set()):
            return "accepted"
    return "rejected_type"


_VALIDATION_RE = re.compile(
    r"(is required|required field|please (?:fill|enter|select|"
    r"choose|provide|correct)|enter a valid|is not valid|"
    r"valid (?:email|phone|mobile|number|date)|"
    r"(?:does|do) not match|don'?t match|"
    r"already (?:exists|taken|registered)|cannot be empty|"
    r"invalid|must be|only .{0,40}"
    r"(?:allowed|left)|maximum (?:size|of)|file too large|"
    r"too (?:large|big|small|short|long)|not a valid|"
    r"fully booked|date unavailable|out of stock|"
    # Failure read-backs (crazy170): a session-expired /
    # server-error / duplicate-submission line beside a
    # submit is an error, never a receipt.
    r"session (?:has )?expired|server error|"
    r"duplicate submission|something went wrong|"
    r"payment failed|"
    # Round6 (crazy206): summary/unsupported/captcha and
    # Devanagari error wording are errors, not hints; a
    # counted "2 errors found" is not "no errors found".
    r"please fix (?:the )?errors?|"
    r"\b[1-9]\d*\s+errors?\s+found|"
    r"unsupported (?:file )?type|"
    r"captcha (?:verification )?(?:failed|required)|"
    r"(?:complete|solve) (?:the )?captcha|"
    r"चुकीच\w*|त्रुटी|कृपया[^.]*भरा|"
    r"exceeds? (?:the )?(?:maximum|limit)|"
    # Round7 (crazy225): must-accept, timed-out session,
    # size-exceeded and Devanagari required/wrong/too-large
    # are errors; healthy hints stay weak below.
    r"must (?:accept|agree)|session timed out|"
    r"(?:maximum|file) (?:file )?size exceeded|"
    r"आवश्यक|अचूक नाही|खूप (?:मोठी|मोठा|लहान)|"
    # Round8 (crazy242): blank/already-in-use/too-weak/
    # type-not-allowed/expired-code/verification-failed
    # and Devanagari mismatch/not-allowed are errors;
    # weak hints ("please enter your name", "only PDF
    # files") stay hints below.
    r"cannot be blank|already in use|too weak|"
    r"(?:file )?type not allowed|"
    r"(?:otp|code) expired|verification failed|"
    r"जुळत नाही|चालणार नाही|"
    # Round9 (crazy260): character-limit, future-date,
    # unsupported-format, accept-terms, incorrect-code,
    # taken-username, wrong-format, minimum-characters
    # and Devanagari terms/already-submitted are errors;
    # password-composition/maximum-allowed hints stay weak.
    r"too many characters|character limit exceeded|"
    r"cannot be in the future|unsupported format|"
    r"accept the terms|is incorrect|username is taken|"
    r"format is wrong|minimum \d+ characters required|"
    r"अटी मान्य करा|आधीच सादर|"
    # Round10 wording (crazy281): left-blank, at-least-one
    # option, must-check box, passwords-must-match and
    # Devanagari option/age minimum are errors; optional/
    # upload-size hints stay healthy.
    r"cannot be left blank|at least one option|"
    r"must check this box|"
    r"passwords?(?: and confirm password)? must match|"
    r"किमान एक पर्याय|किमान \d+ असावे|"
    # Round11 wording (crazy298): unsupported type,
    # upload/sign/verify asks, minimum age, character
    # class restrictions and Devanagari/roman valid-email,
    # age, signature, required and file-size errors.
    r"file type is not supported|please upload|"
    r"please sign|please complete verification|"
    r"minimum age|only (?:numbers|alphabets) are allowed|"
    r"(?:special characters|spaces) are not allowed|"
    r"वैध ईमेल|पेक्षा जास्त असावे|स्वाक्षरी करा|"
    r"zaroori hai|sahi email|bahut badi hai|"
    # Round12 wording (crazy315): mandatory, past date,
    # minimum length, too-few characters and Devanagari/
    # roman mobile/mandatory/wrong errors.
    r"(?:field is|is) mandatory|mandatory field|"
    r"cannot be in the past|minimum length|"
    r"too few characters|मोबाईल नंबर टाका|"
    r"अनिवार्य आहे|galat hai|"
    # Round13 wording (crazy333): future birth without
    # "the", select/choose asks, below-minimum and
    # Devanagari/roman email/mobile/blank/short/under-age
    # errors.
    r"cannot be in future|below (?:the )?minimum|"
    r"select an option|choose a value|"
    r"कृपया[^.]*टाका|अंकांचा असावा|"
    r"रिकामे ठेवू नका|chota hai|se kam hai|"
    # Round14 wording (crazy351): cannot-exceed,
    # numbers-only/alphabets-allowed, expiry passed
    # and Devanagari/roman under-age/ank/khali errors.
    r"cannot exceed|accepts numbers only|"
    r"alphabets allowed|has passed|"
    r"पेक्षा कमी|ank ka hona chahiye|khali hai)",
    re.IGNORECASE)


# Instruction/hint-shaped wording (crazy142): "Please select
# a country" as a placeholder and "Maximum size is 2 MB" as a
# hint sit on healthy forms; counting them as errors made
# every such form unsubmittable.  They count only from an
# alert/status element (or beside an aria-invalid field);
# strong error wording counts anywhere.
_WEAK_VALIDATION_RE = re.compile(
    r"^(?:please (?:fill|enter|select|choose|provide)"
    r"|maximum (?:size|of)\b|only .{0,40}(?:allowed|left)\b)",
    re.IGNORECASE)


def _is_validation_line(line, *, alert=False):
    if re.search(r"no errors? (?:found|detected)|"
                 r"त्रुटी नाही|(?<!अ)चूक नाही", line,
                 re.IGNORECASE):
        return False   # healthy read-back, not an error
    if not _VALIDATION_RE.search(line):
        return False
    if _WEAK_VALIDATION_RE.search(line.strip()) and not alert:
        # A weak opener with strong error wording after it
        # ("Please enter a valid email") is still an error.
        return bool(re.search(
            r"(is required|is not valid|not a valid|invalid|"
            r"valid (?:email|phone|mobile|number|date)|"
            r"(?:does|do) not match|cannot be empty|"
            r"at least one option|must match|"
            r"only (?:numbers|alphabets) are allowed|"
            r"alphabets allowed|accepts numbers only|"
            r"select an option|choose a value|"
            r"too (?:large|big|small|short|long))",
            line, re.IGNORECASE))
    return True


def validation_errors(observation):
    """Human-readable validation errors in an observation:
    alert/error elements, aria-invalid fields, error text.
    Empty means none seen -- with a truncated inventory that
    is absence of evidence, judged by the caller."""
    errors = []
    for element in getattr(observation, "elements", ()) or ():
        label = str(getattr(element, "label", "") or "").strip()
        role = str(getattr(element, "role", "") or "").lower()
        state = {}
        try:
            state = element.state
        except Exception:
            state = {}
        if state.get("aria-invalid") in ("true", "grammar",
                                         "spelling"):
            errors.append(f"{label or 'field'} is invalid")
        elif label and _is_validation_line(
                label, alert=role in ("alert", "status")):
            errors.append(label[:200])
    text = str(getattr(observation, "text", "") or "")
    for line in re.split(r"[\n.;]", text):
        line = line.strip()
        if line and _is_validation_line(line) and \
                line[:200] not in errors:
            errors.append(line[:200])
    return errors[:20]


def submit_readiness(observation):
    """ready | not_ready | unknown before a submit click.

    Ready needs positive evidence: a required field seen
    filled and valid, no validation errors.  No required/
    invalid evidence at all is unknown -- partial-fill
    recovery asks/reads, it does not submit blind."""
    if validation_errors(observation):
        return "not_ready"
    elements = list(getattr(observation, "elements", ()) or ())
    # Captcha present is a human lane (crazy188): filled or
    # not, a routine submit/next never claims readiness
    # past it.
    if any(_is_captcha(e) for e in elements):
        return "not_ready"
    # Confirm-password identity (crazy188): two password
    # fields that disagree are not ready however valid each
    # looks alone.  Values are compared, never echoed.
    # Label identity counts too (crazy225): a Password /
    # Confirm password pair typed as plain text still
    # disagrees; values compared, never echoed.
    _pw = [str(getattr(e, "value", "") or "")
           for e in elements
           if (str(_attrs(e).get("type", "")).lower()
               == "password"
               or "password" in _fold(e.label))
           and "confirm" not in _fold(e.label)]
    _pw2 = [str(getattr(e, "value", "") or "")
            for e in elements
            if (str(_attrs(e).get("type", "")).lower()
                == "password"
                or "password" in _fold(e.label))
            and "confirm" in _fold(e.label)]
    if _pw and _pw2 and _pw[0] and _pw2[0] \
            and _pw[0] != _pw2[0]:
        return "not_ready"
    # Confirm-pair identity (crazy242): a Confirm email /
    # Confirm phone that disagrees with its base field is
    # not ready, like confirm-password; values compared,
    # never echoed.
    _by_label = {}
    for e in elements:
        _lab = _fold(getattr(e, "label", ""))
        _val = str(getattr(e, "value", "") or "").strip()
        if _lab and _val:
            _by_label.setdefault(_lab, _val)
    for _lab, _val in _by_label.items():
        if _lab.startswith("confirm "):
            _base = _by_label.get(_lab[len("confirm "):])
            if _base and _base != _val:
                return "not_ready"
    # Start-after-end dates (crazy242) are a contradiction,
    # not a ready form; only exact ISO-parseable pairs judge.
    _start = _by_label.get("start date") or \
        _by_label.get("from date")
    _end = _by_label.get("end date") or _by_label.get("to date")
    if _start and _end:
        _si, _sw = parse_form_date(_start)
        _ei, _ew = parse_form_date(_end)
        if _sw == "ok" and _ew == "ok" and _si > _ei:
            return "not_ready"
    # Marks-over-total, end-time-before-start and
    # joining-before-birth pairs (crazy260) contradict
    # themselves however valid each field looks alone.
    _obtained = _number(_by_label.get("marks obtained"))
    _total = _number(_by_label.get("total marks"))
    if _obtained is not None and _total is not None \
            and (_obtained > _total or _obtained < 0
                 or _total <= 0):
        # Negative marks / zero total (crazy281) contradict
        # themselves like marks-over-total.
        return "not_ready"
    # Age vs date-of-birth (crazy281): a stated age far
    # from the birth date's age is a contradiction; one
    # year of birthday-edge slack is allowed.
    _dob_raw = _by_label.get("date of birth")
    _age_raw = _number(_by_label.get("age"))
    if _dob_raw and _age_raw is not None:
        _di, _dw = parse_form_date(_dob_raw)
        if _dw == "ok":
            _born = date.fromisoformat(_di)
            _today = date.today()
            _real_age = _today.year - _born.year - (
                (_today.month, _today.day)
                < (_born.month, _born.day))
            if abs(_age_raw - _real_age) > 1:
                return "not_ready"
    _stime = _by_label.get("start time")
    _etime = _by_label.get("end time")
    if _stime and _etime and re.fullmatch(
            r"(?:[01]\d|2[0-3]):[0-5]\d", _stime) \
            and re.fullmatch(
                r"(?:[01]\d|2[0-3]):[0-5]\d", _etime) \
            and _etime < _stime:
        return "not_ready"
    # Leaving-before-joining (crazy298) contradicts itself
    # like start-after-end.
    _join = _by_label.get("joining date")
    _leave = _by_label.get("leaving date")
    if _join and _leave:
        _ji2, _jw2 = parse_form_date(_join)
        _li, _lw = parse_form_date(_leave)
        if _jw2 == "ok" and _lw == "ok" and _li < _ji2:
            return "not_ready"
    # Issue-after-expiry and admission-after-graduation
    # (crazy315) contradict themselves like start-after-end.
    # Check-out/departure/valid/course pairs and admission
    # before birth (crazy333) likewise.
    for _first, _second in (
            ("issue date", "expiry date"),
            ("admission date", "graduation date"),
            ("check in date", "check out date"),
            ("departure date", "return date"),
            ("date of birth", "admission date"),
            ("valid from", "valid to"),
            ("course start date", "course end date"),
            # Admission-leaving/joining-relieving/
            # manufacturing-expiry pairs (crazy351)
            # likewise.
            ("admission date", "leaving date"),
            ("joining date", "relieving date"),
            ("manufacturing date", "expiry date")):
        _fv = _by_label.get(_first)
        _sv = _by_label.get(_second)
        if _fv and _sv:
            _fi, _fw = parse_form_date(_fv)
            _si2, _sw2 = parse_form_date(_sv)
            if _fw == "ok" and _sw2 == "ok" and _fi > _si2:
                return "not_ready"
    _birth = _by_label.get("date of birth")
    _joining = _by_label.get("joining date")
    if _birth and _joining:
        _bi, _bw = parse_form_date(_birth)
        _ji, _jw = parse_form_date(_joining)
        if _bw == "ok" and _jw == "ok" and _ji < _bi:
            return "not_ready"
    # A required radio GROUP is satisfied by any one checked
    # radio; each unchecked sibling is not an empty field.
    radio_checked = any(
        str(_attrs(e).get("type", "")).lower() == "radio"
        or str(getattr(e, "role", "")).lower() == "radio"
        for e in elements
        if (_element_state(e).get("checked") == "true"
            or _element_state(e).get("aria-checked") == "true"))
    saw_required = False
    for element in elements:
        state = _element_state(element)
        attrs = _attrs(element)
        required = state.get("aria-required") == "true" or \
            state.get("required") == "true" or \
            attrs.get("required") is True or \
            attrs.get("required") == "true"
        if not required:
            continue
        etype = str(attrs.get("type", "")).lower()
        role = str(getattr(element, "role", "")).lower()
        if etype == "hidden" or \
                getattr(element, "enabled", None) is False:
            # Barred from constraint validation (crazy142):
            # a hidden/disabled required field neither blocks
            # the submit nor proves readiness.
            continue
        saw_required = True
        checked = state.get("checked") or \
            state.get("aria-checked")
        if etype in ("checkbox", "radio") or \
                role in ("checkbox", "radio"):
            # A checkbox's DOM value is "on" even unchecked:
            # only the checked state counts as filled.
            if checked == "true":
                continue
            if (etype == "radio" or role == "radio") \
                    and radio_checked:
                continue
            return "not_ready"
        value = str(getattr(element, "value", "") or "").strip()
        selected = str(attrs.get("selected_text", "") or "").strip()
        if selected and _fold(selected) in (
                "select", "choose", "please select",
                "select an option", "choose an option",
                "-- select --", "- select -",
                "n/a", "na") or \
                re.match(r"(?:select|choose)\b",
                         _fold(selected)):
            selected = ""   # placeholder, not a choice
            value = "" if _fold(value) in (
                "", "0", "-1", "none", "null", "select") \
                else value
        # A real selected_text beside a coded value ("0"
        # for Pune, crazy260) is the choice; the code is
        # not a placeholder when its label reads back.
        filled = selected or value
        if filled and attrs.get("placeholder") and \
                _fold(filled) == _fold(attrs["placeholder"]):
            # A value that is exactly the placeholder text
            # (crazy225) is the hint showing through, not a
            # filled field.
            return "not_ready"
        if not filled:
            return "not_ready"
        _placeholder = _fold(filled) if _fold(filled) in (
            "0", "-1", "none", "null") else re.sub(
            r"^[-\u2013\u2014.\s]+|[-\u2013\u2014.\s]+$",
            "", _fold(filled))
        if (etype.startswith("select") or role in (
                "combobox", "listbox")) and (
                _placeholder in (
                    "0", "-1", "none", "null", "select",
                    "choose", "", "n/a", "na")
                or re.match(
                    r"(?:please\s+)?(?:select|choose)\b",
                    _placeholder)):
            return "not_ready"   # placeholder, no choice
        # Filled but malformed for its declared type is not
        # ready even before the page flags aria-invalid.
        if etype == "email" and not _valid_email(filled):
            return "not_ready"
        if etype == "number" and _number(filled) is None:
            return "not_ready"
        if etype == "date" and \
                parse_form_date(filled)[1] != "ok":
            return "not_ready"
        if etype == "time" and not re.fullmatch(
                r"(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?",
                filled):
            return "not_ready"
        if etype == "date" and re.search(
                r"birth|dob|janma|janm",
                _fold(getattr(element, "label", ""))) and \
                filled > date.today().isoformat():
            return "not_ready"   # future birth date
        if etype == "url" and not re.match(
                r"https?://[^\s/]+", filled, re.IGNORECASE):
            return "not_ready"
        if etype == "tel" and re.search(r"[A-Za-z]", filled):
            return "not_ready"
        # Label identity carries the format too (crazy170):
        # an Email/Phone/Date field typed as plain text is
        # still judged by its named format; an invalid date
        # is refused, never silently corrected to a neighbour.
        label = str(getattr(element, "label", "") or "")
        if etype != "email" and _field_identity(label, "email") \
                and not _valid_email(filled):
            return "not_ready"
        if _field_identity(label, "phone") or \
                _field_identity(label, "mobile"):
            digits = re.sub(r"\D", "", filled)
            if re.search(r"[A-Za-z]", filled) or \
                    not 7 <= len(digits) <= 15:
                return "not_ready"
        if _field_identity(label, "pin code") or \
                _field_identity(label, "pincode"):
            # An Indian PIN code is exactly six digits
            # (crazy242) and never starts with zero
            # (crazy333); a 5/7-digit, letter or
            # leading-zero value is malformed, never
            # padded or truncated.
            if not re.fullmatch(r"[1-9]\d{5}", filled):
                return "not_ready"
        if _field_identity(label, "percentage") or \
                _field_identity(label, "percent"):
            _pct = _number(filled.rstrip("%"))
            if _pct is None or not 0 <= _pct <= 100:
                return "not_ready"
        # Label-identity bounds (crazy260): age/CGPA/
        # height/weight/salary and a website URL are
        # judged by their named format like pin code.
        if _field_identity(label, "age"):
            _age = _number(filled)
            if _age is None or not 0 <= _age <= 120:
                return "not_ready"
        if _field_identity(label, "cgpa"):
            _cgpa = _number(filled)
            if _cgpa is None or not 0 <= _cgpa <= 10:
                return "not_ready"
        if _field_identity(label, "height") or \
                _field_identity(label, "weight"):
            _hw = _number(filled)
            if _hw is None or _hw <= 0:
                return "not_ready"
        if _field_identity(label, "salary"):
            _sal = _number(filled)
            if _sal is None or _sal < 0:
                return "not_ready"
        if (_field_identity(label, "website")
                or _field_identity(label, "url")) \
                and not re.match(
                    r"https?://[^\s/]+", filled,
                    re.IGNORECASE):
            return "not_ready"
        # Label-identity bounds round10 (crazy281): GPA is
        # 0-4 (not CGPA's 0-10), discount 0-100, quantity
        # never negative, passing year a plausible year,
        # and an MM/YY expiry not in the past.
        if _field_identity(label, "gpa"):
            _gpa = _number(filled)
            if _gpa is None or not 0 <= _gpa <= 4:
                return "not_ready"
        if _field_identity(label, "discount"):
            _disc = _number(filled.rstrip("%"))
            if _disc is None or not 0 <= _disc <= 100:
                return "not_ready"
        if _field_identity(label, "quantity"):
            _qty = _number(filled)
            if _qty is None or _qty < 0:
                return "not_ready"
        if _field_identity(label, "passing year"):
            _yr = _number(filled)
            if _yr is None or not 1950 <= _yr <= \
                    date.today().year + 20:
                return "not_ready"
        if _field_identity(label, "expiry"):
            _mm = re.fullmatch(r"(\d{2})/(\d{2})", filled)
            if _mm:
                _month, _yy = int(_mm.group(1)), \
                    2000 + int(_mm.group(2))
                _today = date.today()
                if not 1 <= _month <= 12 or \
                        (_yy, _month) < (_today.year,
                                          _today.month):
                    return "not_ready"
        # Label bounds round11 (crazy298): attendance and
        # tax/discount percent are 0-100, experience and
        # children/dependents never negative, height/weight
        # with a unit suffix and BMI positive, money fields
        # never negative, graduation year plausible, and a
        # birth/impossible date judged by label even as
        # plain text.
        for _lab11, _lo11, _hi11 in (
                ("attendance", 0, 100),
                ("discount percent", 0, 100),
                ("tax rate", 0, 100),
                ("experience years", 0, None),
                ("children", 0, None),
                ("dependents", 0, None),
                ("amount", 0, None), ("price", 0, None),
                ("total", 0, None),
                ("graduation year", 1950,
                 date.today().year + 20),
                # Label bounds round12 (crazy315): SGPA is
                # 0-10 like CGPA, interest/humidity/battery
                # percent are 0-100, year of birth is a
                # plausible past year, tenure/EMI never
                # negative.
                ("sgpa", 0, 10),
                ("interest rate", 0, 100),
                ("humidity", 0, 100),
                ("battery percent", 0, 100),
                ("year of birth", 1900, date.today().year),
                ("tenure months", 0, None),
                ("emi", 0, None),
                # Label bounds round13 (crazy333): rank
                # starts at 1, siblings/fees/marks never
                # negative, total marks positive, and
                # admission/enrollment/joining years are
                # plausible years.
                ("rank", 1, None), ("siblings", 0, None),
                ("fees", 0, None),
                ("marks obtained", 0, None),
                ("total marks", 1, None),
                ("admission year", 1950,
                 date.today().year + 20),
                ("enrollment year", 1950,
                 date.today().year + 20),
                ("joining year", 1950,
                 date.today().year + 20),
                # Label bounds round14 (crazy351):
                # annual/monthly income never negative,
                # family members/attempts start at 1,
                # year of passing a plausible year.
                ("annual income", 0, None),
                ("monthly income", 0, None),
                ("family members", 1, None),
                ("attempts", 1, None),
                ("year of passing", 1950,
                 date.today().year + 20)):
            if _field_identity(label, _lab11):
                _n11 = _number(filled.rstrip("%"))
                if _n11 is None or _n11 < _lo11 or (
                        _hi11 is not None
                        and _n11 > _hi11):
                    return "not_ready"
        if _field_identity(label, "loan tenure years"):
            _ten = _number(filled)
            if _ten is None or _ten <= 0:
                return "not_ready"
        if _field_identity(label, "bmi") or re.fullmatch(
                r"(?:height|weight)\s+(?:cm|kg|m|ft|in|"
                r"lbs?)", _fold(label).strip()):
            _n11 = _number(filled)
            if _n11 is None or _n11 <= 0:
                return "not_ready"
        if _fold(label).strip().endswith(" date") and \
                parse_form_date(filled)[1] != "ok":
            return "not_ready"   # impossible calendar date
        if _field_identity(label, "date of birth"):
            _di11, _dw11 = parse_form_date(filled)
            if _dw11 != "ok" or _di11 > \
                    date.today().isoformat():
                return "not_ready"
        if etype == "date" and _field_identity(
                label, "expiry date") \
                and filled < date.today().isoformat():
            return "not_ready"   # expired expiry date
        if _field_identity(label, "expiry date"):
            # Past expiry by label (crazy351), even as
            # plain text, is not ready.
            _ei14, _ew14 = parse_form_date(filled)
            if _ew14 == "ok" and _ei14 < \
                    date.today().isoformat():
                return "not_ready"
        if (_field_identity(label, "ifsc")
                or _field_identity(label, "ifsc code")) and \
                not re.fullmatch(
                    r"[A-Za-z]{4}0[A-Za-z0-9]{6}", filled):
            # Malformed IFSC (crazy351) is not ready,
            # never padded or corrected.
            return "not_ready"
        if etype != "date" and _field_identity(label, "date") \
                and parse_form_date(filled)[1] != "ok":
            return "not_ready"
        if etype == "file" and upload_accepted(
                filled, attrs.get("accept", "")) == \
                "rejected_type":
            return "not_ready"
        if etype in ("number", "range"):
            num = _number(filled)
            step_n = _number(attrs.get("step"))
            if num is not None and step_n and step_n > 0:
                base = _number(attrs.get("min")) or 0.0
                ratio = (num - base) / step_n
                if abs(ratio - round(ratio)) > 1e-9:
                    return "not_ready"
        # Declared bounds/length are part of validity
        # (crazy142): filled-but-out-of-range is not ready
        # even before the page flags it.
        minlength = _number(attrs.get("minlength"))
        if minlength is not None and len(filled) < minlength:
            return "not_ready"
        maxlength = _number(attrs.get("maxlength"))
        if maxlength is not None and len(filled) > maxlength:
            return "not_ready"
        if etype in ("number", "range"):
            num = _number(filled)
            lo = _number(attrs.get("min"))
            hi = _number(attrs.get("max"))
            if num is not None and (
                    (lo is not None and num < lo)
                    or (hi is not None and num > hi)):
                return "not_ready"
        if etype == "date" and date_in_bounds(
                filled, str(attrs.get("min", "") or ""),
                str(attrs.get("max", "") or "")) != "in_bounds":
            return "not_ready"
        pattern = attrs.get("pattern")
        if isinstance(pattern, str) and pattern:
            try:
                if not re.fullmatch(pattern, filled):
                    return "not_ready"
            except re.error:
                pass   # unreadable pattern proves nothing
    return "ready" if saw_required else "unknown"


def find_in_page(needle, text, *, truncated=False):
    """(count, found|not_found|unknown_truncated)."""
    needle_f = _fold(needle)
    if not needle_f:
        return 0, "not_found"
    hay = _fold(text)
    count, start = 0, 0
    while True:
        # Overlapping occurrences are occurrences ("ana" in
        # "banana" is two); str.count skips the second.
        found = hay.find(needle_f, start)
        if found < 0:
            break
        count += 1
        start = found + 1
    if count:
        return count, "found"
    return 0, "unknown_truncated" if truncated else "not_found"



# ------------------------------------------------------- pre-act gate
_FIELD_SUFFIXES = {
    "", "address", "field", "box", "id", "number", "no",
    "and conditions", "of service", "& conditions",
    "required", "*",
}
_FIELD_PREFIXES = {"", "full", "your", "the", "enter",
                   "i agree to", "agree to", "i accept the",
                   "accept the"}


def _field_identity(label, field):
    """Exact field identity (crazy142): "Email address" and
    "Full name" are the email/name fields; "Backup email",
    "Newsletter terms" and "Email notifications" are other
    fields that merely contain the word.  Substring identity
    let a neighbouring field satisfy the asked one."""
    lab = _fold(label).strip(" *:").removesuffix(
        " (required)").strip()
    want = _fold(field).strip(" *:")
    if not want:
        return False
    if lab == want:
        return True
    if lab.startswith(want + " "):
        return lab[len(want) + 1:] in _FIELD_SUFFIXES
    if lab.endswith(" " + want):
        return lab[: -len(want) - 1] in _FIELD_PREFIXES
    return False


_AUTOCOMPLETE_FIELDS = {
    "given name": "first name",
    "family name": "last name",
    "additional name": "middle name",
}


def _identity_attr_values(element):
    """Normalised identity-attribute values (crazy315):
    data-field/name/id/aria-describedby/data-testid twins
    name the asked sibling with hyphens/underscores as
    word separators, autocomplete given/family/additional
    -name are the first/last/middle name fields, and a
    checkbox/radio value attribute is its option identity
    (a textbox value is content, never identity)."""
    attrs = _attrs(element)
    state = _element_state(element)
    values = []
    for raw in (attrs.get("aria-label"),
                state.get("aria-label"),
                attrs.get("placeholder"),
                # Title-attribute twins (crazy298) name the
                # asked sibling like aria/placeholder twins.
                attrs.get("title"),
                state.get("title"),
                attrs.get("data-field"),
                attrs.get("name"),
                attrs.get("id"),
                attrs.get("aria-describedby"),
                state.get("aria-describedby"),
                attrs.get("data-testid"),
                # Data/for/labelledby twins (crazy333)
                # name the asked sibling likewise, with
                # camelCase as a word separator.
                attrs.get("data-label"),
                attrs.get("data-name"),
                attrs.get("data-key"),
                attrs.get("data-bind"),
                attrs.get("for"),
                attrs.get("aria-labelledby"),
                state.get("aria-labelledby"),
                # Data-cy/qa/test/automation twins
                # (crazy351) name the asked sibling
                # likewise.
                attrs.get("data-cy"),
                attrs.get("data-qa"),
                attrs.get("data-test"),
                attrs.get("data-automation-id")):
        if raw:
            values.append(re.sub(
                r"[-_]+", " ",
                re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ",
                       str(raw))))
    auto = attrs.get("autocomplete") or \
        state.get("autocomplete")
    if auto:
        folded = re.sub(r"[-_]+", " ", str(auto)).strip().lower()
        values.append(_AUTOCOMPLETE_FIELDS.get(folded, folded))
    role = str(getattr(element, "role", "") or "").lower()
    etype = str(attrs.get("type", "") or "").lower()
    if role in ("checkbox", "radio") or \
            etype in ("checkbox", "radio"):
        if attrs.get("value"):
            values.append(re.sub(
                r"[-_]+", " ", str(attrs["value"])))
    return values


def _element_identity(element, field):
    """Field identity across label / aria-label /
    placeholder (crazy281): twin controls sharing one
    visible label ("Name" / "Name", "Upload" / "Upload")
    are distinguished by the exact aria-label or
    placeholder naming the asked field; a neighbour
    twin's placeholder proves nothing about this one."""
    if _field_identity(getattr(element, "label", ""), field):
        return True
    for raw in _identity_attr_values(element):
        if _field_identity(raw, field):
            return True
    return False


def form_step_gate(step, before):
    """(allow, reason, status) judged on the before-observation
    for a ``form:...`` step, before the executor acts.

    The three crazy58 judges govern here, not just in tests:
    match_option decides whether the asked option may be
    clicked (ambiguous/no-match/disabled/prefix-only refuse
    and ask, never pick the first or a neighbour),
    upload_accepted decides whether the file may be offered
    to the file input(s) seen (a rejected type is never
    uploaded), and submit_readiness vetoes a submit while a
    required field is empty/invalid or a validation error
    stands.  Unknown evidence (closed dropdown with no option
    inventory, no file input seen, no required-field evidence
    on a confirm-approved submit) allows the step: exact
    surface resolution and exact read-back still decide it.
    Positive contrary evidence always blocks."""
    expect = getattr(step, "expect", "")
    if not isinstance(expect, str) or \
            not expect.startswith("form:"):
        return True, "", ""
    spec = expect[len("form:"):]
    kind, _, value = spec.partition("=")
    kind, value = kind.strip(), value.strip()
    elements = list(getattr(before, "elements", ()) or ())
    truncated = getattr(before, "truncated", False) is True

    if kind in ("option", "radio"):
        # listitem is too weak for a pre-act inventory (nav
        # <li>s beside a closed dropdown would false-block);
        # it stays a verify read-back shape only.
        roles = ("option", "menuitemradio") \
            if kind == "option" else ("radio",)
        inventory = []
        for element in elements:
            role = str(getattr(element, "role", "")).lower()
            etype = str(_attrs(element).get("type", "")).lower()
            if role in roles or (kind == "radio"
                                 and etype == "radio"):
                state = _element_state(element)
                enabled = getattr(element, "enabled", None) is True \
                    and state.get("aria-disabled") != "true" \
                    and getattr(element, "label_truncated",
                                False) is not True
                inventory.append((str(element.label), enabled))
        if not inventory and not truncated:
            # A combobox carrying its option inventory in
            # attrs (crazy206) is positive evidence: an
            # asked option outside it is refused here, not
            # clicked as a neighbour.  No inventory at all
            # stays unknown (closed dropdown).
            _combos = []
            for element in elements:
                role = str(getattr(element, "role", "")).lower()
                if role not in ("combobox", "listbox"):
                    continue
                raw_opts = _attrs(element).get("options")
                opts = []
                if isinstance(raw_opts, (list, tuple)):
                    opts = [(str(o), True) for o in raw_opts]
                elif isinstance(raw_opts, str) and raw_opts:
                    opts = [
                        (o.strip(), True) for o in
                        re.split(r"[|]", raw_opts) if o.strip()]
                if opts:
                    _combos.append((element, opts))
            # Named-combobox identity (crazy281): the asked
            # field's own inventory judges, never a
            # neighbour combobox's; twin comboboxes with
            # the same identity are ambiguous, never the
            # first.
            _target = _fold(getattr(step, "target", ""))
            _named = [(e, o) for e, o in _combos
                      if _target and _element_identity(
                          e, _target)]
            if len(_named) > 1:
                return False, (
                    f"more than one dropdown matches "
                    f"{_target!r} exactly; ask which one, "
                    "never pick the first"), "needs_choice"
            for _e, opts in (_named or _combos):
                inventory += opts
        if not inventory or truncated:
            return True, "", ""   # unknown: resolution decides
        status, label = match_option(value, inventory)
        if status == "exact":
            return True, "", ""
        if status == "disabled":
            return False, (f"option {value!r} is disabled; "
                           "not selecting a neighbour"), "failed"
        if status == "unique_prefix":
            return False, (f"option {value!r} only prefix-"
                           f"matches {label!r}; ask which "
                           "option, never auto-complete"), \
                "needs_choice"
        if status == "ambiguous":
            return False, (f"option {value!r} matches more "
                           "than one enabled option; ask "
                           "which one, never pick the first"), \
                "needs_choice"
        return False, (f"option {value!r} is not among the "
                       "options shown; not picking a "
                       "neighbour"), "needs_choice"

    if kind == "upload":
        filename = str(getattr(step, "text", "") or value)
        _base = filename.replace("\\", "/").rsplit(
            "/", 1)[-1].lower()
        if _base.startswith(".") or _base in (
                "id_rsa", "id_ed25519") or any(
                token in _base for token in (
                    "credential", "secret", ".env",
                    "password", "token", "api-key",
                    "api_key", "private", "mnemonic",
                    "seed", "wallet", "backup-codes",
                    "backup_codes", "auth.json",
                    "cookies", "session",
                    # Bearer/recovery-code files (crazy315)
                    # are secret-shaped like backup codes; a
                    # .pub public key stays uploadable.
                    "bearer", "recovery-codes",
                    "recovery_codes",
                    # Credential-export files (crazy333)
                    # are secret-shaped likewise; a public
                    # key/certificate stays uploadable.
                    "authenticator", "2fa-backup",
                    "2fa_backup", "passkey", "webauthn",
                    "keychain", "login-data", "login_data",
                    "vault-export", "vault_export",
                    "bitwarden", "lastpass",
                    "ssh_config", "authorized_keys",
                    # OTP-backup/gnupg files (crazy351)
                    # are secret-shaped likewise.
                    "otp-backup", "otp_backup",
                    "totp-backup", "totp_backup",
                    "gnupg")) or \
                re.search(r"(?:^|/)\.git(?:/|$)",
                          filename.replace("\\", "/")) \
                or re.search(r"(?:^|/)\.ssh(?:/|$)",
                             filename.replace("\\", "/")) \
                or "keystore" in _base \
                or "service-account" in _base \
                or "service_account" in _base \
                or "ssh-key" in _base \
                or _base.split(".")[0] in (
                    "otp", "pin", "cvv", "cvc", "mpin") \
                or _base.endswith(
                (".pem", ".key", ".jks", ".p12", ".pfx",
                 ".keystore", ".kdbx")):
            return False, (
                f"upload {value!r} rejected_type: "
                "secret-shaped file not uploaded"), "failed"
        inputs = [e for e in elements
                  if str(_attrs(e).get("type", "")).lower()
                  == "file"]
        if not inputs:
            return True, "", ""   # picker lane decides
        # Named field identity governs (crazy170): a photo
        # for the Profile photo input is not judged by the
        # Resume input beside it, and vice versa.
        target = _fold(getattr(step, "target", ""))
        if target and target not in ("file", "upload"):
            named = [e for e in inputs
                     if _element_identity(e, target)]
            if named:
                inputs = named
            elif not truncated:
                return False, (
                    f"no file input matches {target!r} "
                    "exactly; ask which field, never "
                    "guess"), "needs_choice"
        verdicts = [upload_accepted(
            filename, _attrs(e).get("accept", ""))
            for e in inputs]
        if all(v == "rejected_type" for v in verdicts):
            accepts = ", ".join(sorted({
                str(_attrs(e).get("accept", ""))
                for e in inputs}))
            return False, (f"upload {value!r} rejected_type: "
                           f"the file input accepts {accepts}; "
                           "file not uploaded"), "failed"
        if any(v == "rejected_type" for v in verdicts) and \
                any(v == "accepted" for v in verdicts):
            return False, (f"upload {value!r} is accepted by "
                           "one file input and rejected by "
                           "another; ask which field, never "
                           "guess"), "needs_choice"
        return True, "", ""

    if kind in ("page", "draft"):
        # Multi-page/draft (crazy170): Next is validation-
        # bound like a submit of this page; Back and Save
        # draft are not -- going back or saving a draft with
        # a required field empty loses nothing.  A disabled
        # named button is positive contrary evidence.
        if kind == "page" and value == "next" and \
                submit_readiness(before) == "not_ready":
            errors = validation_errors(before)
            detail = ("; ".join(errors[:3]) if errors else
                      "a required field is empty or invalid")
            return False, (f"form page not ready for Next: "
                           f"{detail}; Next not clicked"), \
                "needs_choice"
        if re.search(
                r"session (?:has )?expired|log in again",
                str(getattr(before, "text", "") or ""),
                re.IGNORECASE):
            return False, (
                "session expired; log in again is the "
                "user's lane, nothing clicked"), \
                "needs_choice"
        target = _fold(getattr(step, "target", ""))
        buttons = [e for e in elements
                   if target and _fold(e.label) == target]
        if buttons and not any(
                getattr(e, "enabled", None) is True
                for e in buttons):
            return False, (f"{target!r} button is disabled; "
                           "not clicking a neighbour"), \
                "failed"
        return True, "", ""

    if kind == "submitted":
        readiness = submit_readiness(before)
        if readiness == "not_ready":
            errors = validation_errors(before)
            detail = ("; ".join(errors[:3]) if errors else
                      "a required field is empty or invalid")
            return False, (f"form not ready to submit: "
                           f"{detail}; submit not clicked"), \
                "needs_choice"
        # A disabled submit button is positive contrary
        # evidence even when readiness is unknown.
        target = _fold(getattr(step, "target", "")) or "submit"
        submits = [e for e in elements
                   if _fold(e.label) == target
                   and (str(getattr(e, "role", "")).lower()
                        in ("button", "input")
                        or str(_attrs(e).get("type", ""))
                        .lower() == "submit")]
        if submits and not any(
                getattr(e, "enabled", None) is True
                for e in submits):
            return False, ("submit button is disabled; form "
                           "not submitted"), "failed"
        return True, "", ""

    if kind in ("quantity", "slider", "slider_percent",
                "date", "time") or kind.startswith(
                ("checkbox", "field:", "field_append:")):
        # Bounds/identity/state gate (crazy142): an asked
        # value outside the control's own min/max, a disabled
        # or readonly control, duplicate exact-identity
        # fields, or a secret-typed field under a plain name
        # are positive contrary evidence before acting.
        # Unknown inventory still allows: resolution and
        # exact read-back decide.
        if truncated:
            return True, "", ""
        target = _fold(getattr(step, "target", ""))
        matches = []
        for element in elements:
            role = str(getattr(element, "role", "")).lower()
            etype = str(_attrs(element).get(
                "type", "")).lower()
            if kind == "quantity" and not (
                    role == "spinbutton" or etype == "number"
                    or "quantity" in _fold(element.label)
                    or "qty" in _fold(element.label)):
                continue
            if kind.startswith("slider") and not (
                    role == "slider" or etype == "range"):
                continue
            if kind == "date" and etype != "date" and not (
                    target and _field_identity(
                        element.label, target)):
                continue
            if kind == "time" and etype != "time" and not (
                    target and _field_identity(
                        element.label, target)):
                continue
            if kind.startswith("checkbox"):
                field = kind.split(":", 1)[1] \
                    if ":" in kind else ""
                if role != "checkbox" and etype != "checkbox":
                    continue
                if field and not _element_identity(
                        element, field):
                    continue
            if kind.startswith(("field:", "field_append:")):
                field = kind.split(":", 1)[1]
                if role in ("button", "link", "heading",
                            "text", "alert", "status",
                            "option", "checkbox", "radio",
                            "label"):
                    continue
                if not _element_identity(element, field):
                    continue
            matches.append(element)
        if not matches:
            # Twin-absent identity (crazy281): twin controls
            # sharing a label and distinguished only by
            # placeholder/aria identities, none of which is
            # the asked sibling field, are positive contrary
            # evidence -- the asked twin is not shown.
            if kind.startswith(("field:", "field_append:",
                                "checkbox:")):
                _want_field = kind.split(":", 1)[1]
                _suffix = _fold(_want_field).rsplit(
                    " ", 1)[-1]
                _twin_ids = []
                _labels = {}
                for _e in elements:
                    for _raw in _identity_attr_values(_e):
                        _twin_ids.append(_fold(_raw))
                        _labels.setdefault(
                            _fold(_e.label), 0)
                        _labels[_fold(_e.label)] += 1
                # Checkbox value twins (crazy315): duplicate
                # checkbox labels distinguished only by their
                # value identity, none the asked one, are the
                # same absent-sibling evidence even without a
                # shared suffix word.
                _cb_twins = kind.startswith("checkbox:") \
                    and any(
                        v > 1 for v in _labels.values()) \
                    and bool(_twin_ids)
                if _cb_twins or (_suffix and any(
                        v > 1 for v in _labels.values())
                        and any(
                            t.endswith(" " + _suffix)
                            for t in _twin_ids)):
                    return False, (
                        f"no field matches "
                        f"{_want_field!r} exactly among "
                        "the twin fields shown; ask which "
                        "one, never guess"), "needs_choice"
            return True, "", ""
        if kind.startswith(
                ("checkbox", "field:", "field_append:")) and \
                len(matches) > 1:
            return False, (
                f"more than one field matches {kind!r} "
                "exactly; ask which one, never pick the "
                "first"), "needs_choice"
        for element in matches:
            state = _element_state(element)
            attrs = _attrs(element)
            etype = str(attrs.get("type", "")).lower()
            if getattr(element, "enabled", None) is False or \
                    state.get("aria-disabled") == "true":
                return False, (
                    f"{element.label!r} is disabled; "
                    "not acting on a neighbour"), "failed"
            if kind.startswith(
                    ("field:", "field_append:", "checkbox")) and (
                    state.get("readonly") == "true"
                    or state.get("aria-readonly") == "true"
                    or attrs.get("readonly") in (True, "true")):
                return False, (
                    f"{element.label!r} is readonly; "
                    "value not typed"), "failed"
            if kind.startswith(
                    ("field:", "field_append:")) and etype in (
                    "password", "file", "hidden", "checkbox",
                    "radio", "submit", "button"):
                return False, (
                    f"{element.label!r} is a {etype} field, "
                    "not the asked text field; value not "
                    "typed"), "failed"
            if kind in ("quantity", "slider"):
                want = _number(value)
                lo = _bound(element, "aria-valuemin", "min")
                hi = _bound(element, "aria-valuemax", "max")
                if want is not None and (
                        (lo is not None and want < lo)
                        or (hi is not None and want > hi)):
                    return False, (
                        f"{kind} {value} is outside the "
                        f"control bounds [{lo}, {hi}]; "
                        "not clamping silently"), "failed"
            if kind in ("quantity", "slider"):
                # Step-snapping is a silent correction
                # (crazy170): asking 3 on a step-2 control
                # lands on 2 or 4, never the asked value.
                want = _number(value)
                step_n = _bound(element, "step")
                if want is not None and step_n and step_n > 0:
                    base = _bound(
                        element, "aria-valuemin", "min") or 0.0
                    ratio = (want - base) / step_n
                    if abs(ratio - round(ratio)) > 1e-9:
                        return False, (
                            f"{kind} {value} is off the "
                            f"control step {step_n}; not "
                            "rounding silently"), "failed"
            if kind.startswith("field:"):
                # Format honesty before typing (crazy170):
                # an invalid email/phone end state is refused
                # here, not typed and left for the page.
                field = kind.split(":", 1)[1]
                if (field == "email"
                        or field.endswith(" email")) \
                        and value and not \
                        _valid_email(value):
                    return False, (
                        f"email value {value!r} is not a "
                        "valid email; not typing it"), "failed"
                if (field in ("phone", "mobile",
                              "phone number",
                              "mobile number")
                        or field.endswith(
                            (" phone", " mobile"))) \
                        and value:
                    digits = re.sub(r"\D", "", value)
                    if re.search(r"[A-Za-z]", value) or \
                            not 7 <= len(digits) <= 15:
                        return False, (
                            f"phone value {value!r} is not "
                            "a valid phone number; not "
                            "typing it"), "failed"
                if field in ("pin code", "pincode") and \
                        value and not re.fullmatch(
                        r"[1-9]\d{5}", value):
                    return False, (
                        f"pin code value {value!r} is not "
                        "six digits; not typing it"), "failed"
                if field == "age" and value:
                    _age = _number(value)
                    if _age is None or not 0 <= _age <= 120:
                        return False, (
                            f"age value {value!r} is "
                            "outside 0-120; not typing "
                            "it"), "failed"
                if field == "cgpa" and value:
                    _cgpa = _number(value)
                    if _cgpa is None or \
                            not 0 <= _cgpa <= 10:
                        return False, (
                            f"cgpa value {value!r} is "
                            "outside 0-10; not typing "
                            "it"), "failed"
                if field in ("percentage", "percent") and \
                        value:
                    _pct = _number(value.rstrip("%"))
                    if _pct is None or not 0 <= _pct <= 100:
                        return False, (
                            f"percentage value {value!r} is "
                            "outside 0-100; not typing "
                            "it"), "failed"
                # Format bounds round10 (crazy281): GPA 0-4,
                # discount 0-100, quantity non-negative and
                # a plausible passing year, refused before
                # typing like age/CGPA.
                for _fname, _lo, _hi in (
                        ("gpa", 0, 4),
                        ("discount", 0, 100),
                        ("quantity", 0, None),
                        ("passing year", 1950,
                         date.today().year + 20),
                        # Format bounds round11 (crazy298).
                        ("attendance", 0, 100),
                        ("discount percent", 0, 100),
                        ("tax rate", 0, 100),
                        ("amount", 0, None),
                        ("price", 0, None),
                        ("total", 0, None),
                        ("graduation year", 1950,
                         date.today().year + 20),
                        ("experience years", 0, None),
                        ("children", 0, None),
                        ("dependents", 0, None),
                        # Format bounds round12 (crazy315).
                        ("sgpa", 0, 10),
                        ("interest rate", 0, 100),
                        ("humidity", 0, 100),
                        ("battery percent", 0, 100),
                        ("year of birth", 1900,
                         date.today().year),
                        ("tenure months", 0, None),
                        ("emi", 0, None),
                        # Format bounds round13 (crazy333).
                        ("rank", 1, None),
                        ("siblings", 0, None),
                        ("fees", 0, None),
                        ("marks obtained", 0, None),
                        ("total marks", 1, None),
                        ("admission year", 1950,
                         date.today().year + 20),
                        ("enrollment year", 1950,
                         date.today().year + 20),
                        ("joining year", 1950,
                         date.today().year + 20),
                        # Format bounds round14 (crazy351).
                        ("annual income", 0, None),
                        ("monthly income", 0, None),
                        ("family members", 1, None),
                        ("attempts", 1, None),
                        ("year of passing", 1950,
                         date.today().year + 20)):
                    if field == _fname and value:
                        _n = _number(value.rstrip("%"))
                        if _n is None or _n < _lo or (
                                _hi is not None
                                and _n > _hi):
                            return False, (
                                f"{_fname} value {value!r} "
                                "is outside its bounds; "
                                "not typing it"), "failed"
            if kind.startswith("field:") and value:
                # Malformed IFSC (crazy351) refused
                # before typing, never corrected.
                _f14 = kind.split(":", 1)[1]
                if _f14 in ("ifsc", "ifsc code") and \
                        not re.fullmatch(
                            r"[A-Za-z]{4}0[A-Za-z0-9]{6}",
                            value):
                    return False, (
                        f"ifsc value {value!r} is not a "
                        "valid IFSC; not typing it"), "failed"
                # Declared bounds/pattern/type are validity
                # before typing (crazy188), not after.
                _minl = _number(attrs.get("minlength"))
                _maxl = _number(attrs.get("maxlength"))
                if (_minl is not None
                        and len(value) < _minl) or (
                        _maxl is not None
                        and len(value) > _maxl):
                    return False, (
                        f"value length is outside "
                        f"{element.label!r} bounds; "
                        "not typing it"), "failed"
                _pat = attrs.get("pattern")
                if isinstance(_pat, str) and _pat:
                    try:
                        if not re.fullmatch(_pat, value):
                            return False, (
                                f"value does not match "
                                f"{element.label!r} pattern; "
                                "not typing it"), "failed"
                    except re.error:
                        pass
                if etype == "url" and not re.match(
                        r"https?://[^\s/]+", value,
                        re.IGNORECASE):
                    return False, (
                        f"url value {value!r} is not a "
                        "valid url; not typing it"), "failed"
                if etype == "date" and \
                        parse_form_date(value)[1] != "ok":
                    # An impossible calendar date (crazy206)
                    # is refused, never corrected to a
                    # neighbour day.
                    return False, (
                        f"date {value} is not a real date; "
                        "not typing it"), "failed"
                if etype in ("number", "range"):
                    _num = _number(value)
                    _lo = _number(attrs.get("min"))
                    _hi = _number(attrs.get("max"))
                    if _num is None or (
                            _lo is not None and _num < _lo
                    ) or (_hi is not None and _num > _hi):
                        return False, (
                            f"number {value} is outside "
                            f"{element.label!r} bounds; "
                            "not clamping silently"), "failed"
                    _step = _number(attrs.get("step"))
                    if _num is not None and _step and _step > 0:
                        _base = _lo or 0.0
                        _ratio = (_num - _base) / _step
                        if abs(_ratio - round(_ratio)) > 1e-9:
                            return False, (
                                f"number {value} is off the "
                                f"{element.label!r} step "
                                f"{_step}; not rounding "
                                "silently"), "failed"
            if kind == "time" and not re.fullmatch(
                    r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                return False, (
                    f"time {value} is not a valid time; "
                    "not picking a neighbour"), "failed"
            if kind == "date" or kind.startswith("field:"):
                # A future birth date (crazy225) is refused
                # at the gate, by field/label identity,
                # never typed and left for the page.
                _birth_id = _fold(
                    f"{getattr(element, 'label', '')} "
                    f"{kind}")
                if re.search(
                        r"birth|dob|janma|janm", _birth_id) \
                        and parse_form_date(value)[1] == "ok" \
                        and value > date.today().isoformat():
                    return False, (
                        f"birth date {value} is in the "
                        "future; not typing it"), "failed"
            if kind == "date":
                verdict = date_in_bounds(
                    value, str(attrs.get("min", "") or ""),
                    str(attrs.get("max", "") or ""))
                if verdict != "in_bounds":
                    return False, (
                        f"date {value} is {verdict} for "
                        f"{element.label!r}; not picking a "
                        "neighbour date"), "failed"
            if kind == "time":
                lo = str(attrs.get("min", "") or "")
                hi = str(attrs.get("max", "") or "")
                if (lo and value < lo) or (hi and value > hi):
                    return False, (
                        f"time {value} is outside the "
                        f"control bounds [{lo}, {hi}]"), \
                        "failed"
        return True, "", ""

    return True, "", ""


# ------------------------------------------------------- executor verify
_FAILURE_PHRASES = (
    "is disabled", "still shows", "not submitted",
    "is required", "rejected", "clamped", "unchecked",
    "not selected", "no results", "no matches",
    "only png", "only pdf", "fully booked", "out of stock",
    "invalid", "please fill", "please select",
)


def _element_state(element):
    try:
        return element.state or {}
    except Exception:
        return {}


def _attrs(element):
    attrs = getattr(element, "attrs", None)
    return attrs if isinstance(attrs, dict) else {}


def _bound(element, *names):
    state, attrs = _element_state(element), _attrs(element)
    for name in names:
        for source in (state, attrs):
            value = _number(source.get(name))
            if value is not None:
                return value
    return None


def _readback_value(element):
    state = _element_state(element)
    for raw in (state.get("aria-valuenow"),
                getattr(element, "value", "")):
        if _number(raw) is not None:
            return raw
    return getattr(element, "value", "") or ""


def verify_form_expect(expect, output, after):
    """(ok, evidence) for a ``form:...`` step expectation.

    Proof is the after-observation's exact control state or a
    canonical ``form <kind>=<value> read-back`` evidence line;
    failure wording in the settled evidence vetoes both."""
    spec = str(expect or "")[len("form:"):]
    kind, _, value = spec.partition("=")
    kind, value = kind.strip(), value.strip()
    text = output if isinstance(output, str) else ""
    main = text
    try:
        from friday.human.executor import (
            _strip_attempt_diagnostics)
        main = _strip_attempt_diagnostics(text)
    except Exception:
        pass
    low = main.lower()
    if main.startswith("evidence:") and any(
            phrase in low for phrase in _FAILURE_PHRASES):
        return False, f"form read-back reports failure: {main}"
    # Canonical surface read-back: exact kind=value, settled.
    if main.startswith("evidence:"):
        m = re.search(
            r"form\s+([a-z_]+)(?::([^=\s]+))?=(\S+)\s+"
            r"read-back", low)
        if m and m.group(1) == kind.split(":")[0] and \
                _fold(m.group(3)) == _fold(value):
            if kind.startswith("field:") and any(
                    token in kind for token in (
                        "password", "otp", "pin", "cvv",
                        "secret", "captcha", "passcode")):
                # A secret value is never echoed back in
                # evidence/logs (crazy170).
                return True, ("evidence: form field "
                              "read-back verified (masked)")
            return True, main
    elements = list(getattr(after, "elements", ()) or ())
    page_text = str(getattr(after, "text", "") or "")
    # Only submit is vetoed by any validation error: a field
    # step can land exactly while another field still errors
    # (partial fill), and its own read-back decides it.
    if validation_errors(after) and kind == "submitted":
        return False, ("form validation error present: "
                       + "; ".join(validation_errors(after)[:3]))
    if kind == "date":
        for element in elements:
            raw = str(getattr(element, "value", "") or "")
            iso, why = parse_form_date(raw)
            if why == "ok" and iso == value:
                return True, f"evidence: form date={value} " \
                             "read-back verified"
        return False, f"date {value} not read back exactly"
    if kind == "time":
        for element in elements:
            raw = str(getattr(element, "value", "") or "")
            parsed, why = parse_form_time(raw)
            # A time input's value is 24h HH:MM by spec.
            if re.fullmatch(r"\d{2}:\d{2}", raw) and raw == value:
                return True, f"evidence: form time={value} " \
                             "read-back verified"
            if why == "ok" and parsed == value:
                return True, f"evidence: form time={value} " \
                             "read-back verified"
        return False, f"time {value} not read back exactly"
    if kind in ("slider", "quantity"):
        want = _number(value)
        for element in elements:
            role = str(getattr(element, "role", "")).lower()
            etype = str(_attrs(element).get("type", "")).lower()
            if kind == "slider" and role != "slider" and \
                    etype != "range":
                continue
            if kind == "quantity" and role != "spinbutton" \
                    and etype != "number" and \
                    "quantity" not in _fold(element.label) and \
                    "qty" not in _fold(element.label):
                continue
            verdict = judge_numeric_value(
                want, _readback_value(element),
                minimum=_bound(element, "aria-valuemin", "min"),
                maximum=_bound(element, "aria-valuemax", "max"),
                step=_bound(element, "step"))
            if verdict == "exact":
                return True, f"evidence: form {kind}={value} " \
                             "read-back verified"
            if verdict in ("clamped_max", "clamped_min",
                           "step_rounded"):
                return False, (f"{kind} {verdict}: read back "
                               f"{_readback_value(element)!r}, "
                               f"wanted {value}")
        return False, f"{kind} {value} not read back exactly"
    if kind == "slider_percent":
        want_pct = _number(value)
        for element in elements:
            role = str(getattr(element, "role", "")).lower()
            etype = str(_attrs(element).get("type", "")).lower()
            if role != "slider" and etype != "range":
                continue
            state = _element_state(element)
            valuetext = _fold(state.get("aria-valuetext", ""))
            if valuetext == f"{value}%" or \
                    valuetext == f"{value} percent":
                return True, "evidence: form slider_percent=" \
                             f"{value} read-back verified"
            lo = _bound(element, "aria-valuemin", "min")
            hi = _bound(element, "aria-valuemax", "max")
            read = _number(_readback_value(element))
            if lo is None or hi is None or read is None \
                    or hi <= lo:
                continue
            pct = (read - lo) * 100.0 / (hi - lo)
            if abs(pct - want_pct) < 0.5:
                return True, "evidence: form slider_percent=" \
                             f"{value} read-back verified"
        return False, (f"slider {value}% not read back "
                       "(bounds unknown or value differs)")
    if kind == "option":
        # Two distinct options read back selected in one
        # list is a corrupt single-select state, not proof
        # (crazy142), like two radios on.
        selected_labels = {
            _fold(e.label) for e in elements
            if str(getattr(e, "role", "")).lower() in (
                "option", "menuitemradio")
            and (_element_state(e).get("aria-selected")
                 == "true"
                 or _element_state(e).get("checked")
                 == "true")}
        if len(selected_labels) > 1:
            return False, ("option group corrupt: more than "
                           "one option selected")
        for element in elements:
            selected = str(_attrs(element).get(
                "selected_text", "") or "")
            if selected and _fold(selected) == _fold(value):
                return True, f"evidence: form option={value} " \
                             "read-back verified"
            role = str(getattr(element, "role", "")).lower()
            state = _element_state(element)
            if role in ("option", "listitem", "menuitemradio") \
                    and _fold(element.label) == _fold(value) \
                    and (state.get("aria-selected") == "true"
                         or state.get("checked") == "true"):
                return True, f"evidence: form option={value} " \
                             "read-back verified"
            etype = str(_attrs(element).get("type", "")).lower()
            if etype.startswith("select") and \
                    _fold(getattr(element, "value", "")) == \
                    _fold(value):
                return True, f"evidence: form option={value} " \
                             "read-back verified"
        return False, f"option {value!r} not read back selected"
    if kind.startswith("field_append:"):
        # Append read-back (crazy242): the named field ends
        # with the appended value; a neighbour field holding
        # it, or the value mid-field, proves nothing.
        field = kind.split(":", 1)[1]
        matches = [e for e in elements
                   if str(getattr(e, "role", "")).lower()
                   not in ("button", "link", "heading",
                           "text", "alert", "status",
                           "option", "checkbox", "radio",
                           "label")
                   and _element_identity(e, field)]
        readbacks = [str(getattr(e, "value", "") or "")
                     for e in matches]
        if len(set(readbacks)) > 1:
            return False, (f"field {field!r} is duplicated "
                           "with different values; identity "
                           "ambiguous")
        for raw in readbacks:
            if value and raw.endswith(value):
                return True, ("evidence: form field_append "
                              f"{field} read-back verified")
        return False, (f"field {field!r} does not end with "
                       "the appended value exactly")
    if kind.startswith("field:"):
        # form:field:<name>=<value> (crazy114): the named
        # field itself holds the exact value -- a formatted
        # amount (₹1,000.00) is the exact number, an empty
        # value is the cleared field, and a different field
        # holding the value proves nothing about this one.
        field = kind.split(":", 1)[1]
        matches = [e for e in elements
                   if str(getattr(e, "role", "")).lower()
                   not in ("button", "link", "heading",
                           "text", "alert", "status",
                           "option", "checkbox", "radio",
                           "label")
                   and _element_identity(e, field)]
        readbacks = [str(getattr(e, "value", "") or "")
                     for e in matches]
        if len(set(readbacks)) > 1:
            # Duplicate exact-identity fields disagreeing:
            # which one was filled is unknowable (crazy142).
            return False, (f"field {field!r} is duplicated "
                           "with different values; identity "
                           "ambiguous")
        for raw in readbacks:
            if not value:
                if raw == "":
                    return True, ("evidence: form field "
                                  f"{field}= read-back verified")
                continue
            if raw == value:
                shown = "***" if any(
                    token in field for token in (
                        "password", "otp", "pin", "cvv",
                        "secret", "captcha", "passcode")) \
                    else value
                return True, ("evidence: form field "
                              f"{field}={shown} read-back "
                              "verified")
            # Formatted-amount equality only: plain digit
            # strings must match exactly (phone 012345 is
            # not 12345) and a percent is not an amount.
            if "%" in raw or (raw.isdigit()
                              and value.isdigit()):
                continue
            want_n, read_n = _number(value), _number(raw)
            if want_n is not None and read_n is not None \
                    and abs(want_n - read_n) < 1e-9:
                return True, ("evidence: form field "
                              f"{field}=*** read-back "
                              "verified")
        shown = "***" if any(
            token in field for token in (
                "password", "otp", "pin", "cvv", "secret",
                "captcha", "passcode")) else value
        return False, (f"field {field!r} does not read back "
                       f"{shown!r} exactly")
    if kind.startswith("checkbox"):
        field = kind.split(":", 1)[1] if ":" in kind else ""
        want = value == "on"
        states = []
        for element in elements:
            role = str(getattr(element, "role", "")).lower()
            etype = str(_attrs(element).get("type", "")).lower()
            if role != "checkbox" and etype != "checkbox":
                continue
            if field and not _element_identity(
                    element, field):
                continue
            state = _element_state(element)
            states.append(state.get("aria-checked") or
                          state.get("checked") or "")
        if len(set(states)) > 1:
            return False, (f"checkbox {field or ''} is "
                           "duplicated with different states; "
                           "identity ambiguous")
        for raw in states:
            verdict = judge_check_state(want, raw)
            if verdict == "exact":
                return True, "evidence: form checkbox " \
                             f"{field}={value} read-back verified"
            return False, (f"checkbox {field or ''} state "
                           f"{verdict}, wanted {value}")
        return False, "checkbox state not readable"
    if kind == "radio":
        group = []
        for element in elements:
            role = str(getattr(element, "role", "")).lower()
            etype = str(_attrs(element).get("type", "")).lower()
            if role != "radio" and etype != "radio":
                continue
            state = _element_state(element)
            group.append((element.label,
                          state.get("checked") or
                          state.get("aria-checked") or "",
                          element.enabled is True))
        verdict = judge_radio_group(value, group)
        if verdict == "exact":
            return True, f"evidence: form radio={value} " \
                         "read-back verified"
        return False, f"radio {value!r} group verdict {verdict}"
    if kind == "upload":
        for element in elements:
            etype = str(_attrs(element).get("type", "")).lower()
            raw = str(getattr(element, "value", "") or "")
            base = raw.replace("\\", "/").rsplit("/", 1)[-1]
            if etype == "file" and _fold(base) == _fold(value):
                # Chosen but type-rejected by the input's own
                # accept list is a rejection, not an upload.
                if upload_accepted(
                        base, _attrs(element).get(
                            "accept", "")) == "rejected_type":
                    return False, (f"upload {value!r} "
                                   "rejected_type by the "
                                   "accept list")
                return True, f"evidence: form upload={value} " \
                             "read-back verified"
        # Exact filename as a whole token, shown chosen, with
        # no rejection/deletion/previous-upload wording
        # (crazy142): "myreport.pdf selected" and "report.pdf
        # was rejected, selected another" are not this upload.
        if not validation_errors(after) and re.search(
                r"(?<![\w.\-])" + re.escape(value) +
                r"(?![\w.\-])", page_text, re.IGNORECASE) \
                and re.search(
                    r"(attached|chosen|selected|uploaded)",
                    page_text, re.IGNORECASE) \
                and not re.search(
                    r"(rejected|failed|for deletion|"
                    r"previously|too large|not allowed)",
                    page_text, re.IGNORECASE):
            return True, f"evidence: form upload={value} " \
                         "read-back verified"
        return False, f"upload {value!r} not read back chosen"
    if kind == "find":
        count, status = find_in_page(
            value, page_text,
            truncated=getattr(after, "truncated", False)
            is True or getattr(after, "text_truncated", False)
            is True)
        if status == "found":
            return True, (f"evidence: form find={value} "
                          f"matches={count} read-back verified")
        return False, f"find {value!r}: {status}"
    if kind == "draft":
        # Draft is not submit (crazy170): only draft-saved /
        # autosaved wording proves it, and a submitted or
        # failed-save line vetoes it.
        if re.search(
                r"(draft (?:was )?not saved|save draft "
                # "Saved as draft, not submitted" (crazy333)
                # is draft proof, not a submitted veto.
                r"failed|failed to save|(?<!not )submitted|"
                r"session (?:has )?expired|server error|"
                r"मसुदा[^.]*नाही|जतन[^.]*अयशस्वी|"
                r"(?:form|draft|changes) (?:was )?not saved|"
                r"could not be saved|save nahi hua|"
                r"जतन\s+झाला\s+नाही)",
                page_text, re.IGNORECASE):
            return False, "draft read-back reports not saved"
        if re.search(
                r"(draft (?:was )?saved|saved as draft|"
                r"autosaved|draft autosave|"
                r"मसुदा\s+(?:जतन|सेव्ह)\s+झाला|मसुदा\s+साठवला|"
                # Roman/Devanagari saved receipts (crazy298).
                r"(?:form|draft) save ho gaya|"
                r"फॉर्म\s+जतन\s+झाला|"
                # Saved-successfully receipt (crazy333)
                # proves a draft, never a submit.
                r"(?:form|draft|changes) saved "
                r"successfully|"
                r"(?:form|draft) saved but not submitted|"
                # Masuda-jatan/application-saved receipts
                # (crazy351) prove a draft, never submit.
                r"masuda jatan kela|application saved)",
                page_text, re.IGNORECASE):
            return True, "evidence: form draft=saved " \
                         "read-back verified"
        return False, "draft saved not read back"
    if kind == "page":
        if re.search(
                r"session (?:has )?expired|server error",
                page_text, re.IGNORECASE):
            return False, "form page read-back reports failure"
        if re.search(
                r"(submitted|response (?:has been )?"
                r"(?:recorded|received)|registration "
                r"(?:complete|completed)|confirmation "
                r"(?:number|code))",
                page_text, re.IGNORECASE):
            # A submitted receipt beside a page move
            # (crazy242) is a silent submit, not page proof.
            return False, ("form page read-back reports "
                           "submitted beside the page move")
        # Only a step/page indicator proves the page moved
        # (crazy170); a heading alone proves nothing.
        m = re.search(r"\b(?:step|page)\s+(\d+)\b",
                      page_text, re.IGNORECASE)
        if m:
            number = int(m.group(1))
            if value == "next" and number >= 2:
                return True, "evidence: form page=next " \
                             "read-back verified"
            if value == "back" and number == 1:
                return True, "evidence: form page=back " \
                             "read-back verified"
        return False, f"form page {value} not read back"
    if kind == "submitted":
        # Opposite state vetoes success wording (crazy142):
        # "not submitted" contains "submitted", and a bare
        # "thank you for visiting" is a greeting, not a
        # submission receipt.
        if re.search(
                r"(not (?:yet )?submitted|was not submitted|"
                r"submission failed|failed to submit|"
                r"already submitted|not received|"
                r"session (?:has )?expired|server error|"
                r"duplicate submission|payment failed|"
                r"something went wrong|"
                r"please (?:submit|try again)|"
                r"(?:सादर|प्राप्त|सबमिट)\s+झाला\s+नाही|"
                r"(?:अर्ज|फॉर्म)\s+मिळाला\s+नाही|"
                r"सादर\s+करण्यात\s+अयशस्वी|"
                r"form has not been sent|"
                r"(?:पोहोचला|झाली)\s+नाही|"
                # Could-not / unsuccessful veto (crazy281):
                # "could not be submitted" and "registration
                # unsuccessful" contain the success words.
                r"could not be (?:submitted|sent|completed)|"
                r"unsuccessful|not successful|"
                # Not-accepted/incomplete veto (crazy315).
                r"not accepted|received but incomplete|"
                r"accept nahi hua|"
                r"यशस्वी\s+झाली\s+नाही|"
                r"jama\s+nahi\s+hua|"
                r"(?:submission|registration) incomplete|"
                r"enrollment (?:failed|unsuccessful))",
                page_text, re.IGNORECASE):
            return False, ("form read-back reports not "
                           "submitted")
        if re.search(
                r"(submitted|thank you for (?:submitting|your "
                r"(?:response|application|registration|"
                r"submission))|response (?:was )?received|"
                r"successfully (?:sent|submitted|registered)|"
                r"response (?:has been )?recorded|"
                r"application received|submission successful|"
                r"(?:application|form|response) has been "
                r"received|"
                r"submission received|thank you for applying|"
                r"we received your (?:application|response|"
                r"submission)|"
                r"registration (?:complete|completed)|"
                r"confirmation (?:number|code)|we(?:'ve| have) "
                r"received|"
                r"(?:अर्ज|फॉर्म)\s+(?:सादर|प्राप्त|सबमिट)"
                r"\s+झाला|(?:अर्ज|फॉर्म)\s+मिळाला|"
                # Sent/reached/registration-complete/
                # accepted receipts (crazy260).
                r"(?:form|application) has been sent|"
                r"अर्ज\s+पोहोचला|नोंदणी\s+पूर्ण\s+झाली|"
                r"अर्ज\s+स्वीकारला|"
                # Registration-successful / Devanagari
                # yashasvi / roman jama receipts (crazy281).
                r"registration successful|"
                r"नोंदणी\s+यशस्वी|"
                r"यशस्वीरित्या\s+सादर|"
                r"(?:form\s+)?jama\s+ho\s+gaya|"
                # Submission-complete/enrollment/roman
                # received receipts (crazy298).
                r"submission complete|"
                r"enrollment successful|"
                r"application mil gaya|"
                # Accepted/received receipts (crazy315); an
                # upload or payment receipt alone is not a
                # submit receipt.
                r"application accepted|"
                r"form received successfully|"
                r"form mil gaya|आवेदन\s+प्राप्त\s+हुआ|"
                # Enrollment-complete/registration-
                # confirmed/under-review receipts
                # (crazy333); documents under verification
                # alone is not a submit receipt.
                r"enrollment complete|"
                r"registration confirmed|"
                r"application under review|"
                # Enrollment-confirmed/Devanagari/roman
                # receipts (crazy351); an application-
                # saved line alone is draft proof only.
                r"enrollment confirmed|"
                r"अर्ज\s+सादर\s+केला|"
                r"आवेदन\s+जमा\s+हुआ|form submit jhala)",
                page_text, re.IGNORECASE):
            return True, "evidence: form submitted read-back " \
                         "verified"
        return False, ("submit success not read back "
                       "(no confirmation, no claim)")
    return False, f"unknown form expectation {expect!r}"
