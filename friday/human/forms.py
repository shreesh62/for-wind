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


def parse_form_time(text):
    """(HH:MM|None, reason): ok | ambiguous_meridiem | invalid."""
    raw = _fold(text).replace(".", "")
    m = re.fullmatch(
        r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(am|pm)?", raw)
    if not m:
        return None, "invalid"
    hour, minute = int(m.group(1)), int(m.group(2))
    meridiem = m.group(4)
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
    rows = [(str(label), enabled is True, _fold(label))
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
    state, enabled = mine[0]
    if state == "true":
        return "exact"
    if not enabled:
        return "disabled"
    return "mismatch"


_MIME_EXT = {
    "application/pdf": {".pdf"},
    "image/png": {".png"}, "image/jpeg": {".jpg", ".jpeg"},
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
    r"valid (?:email|phone|number|date)|does not match|"
    r"already (?:exists|taken|registered)|cannot be empty|"
    r"invalid|must be|only .{0,40}"
    r"(?:allowed|left)|maximum (?:size|of)|file too large|"
    r"too (?:large|big|small|short|long)|not a valid|"
    r"fully booked|date unavailable|out of stock|"
    r"exceeds? (?:the )?(?:maximum|limit))", re.IGNORECASE)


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
        elif label and (role in ("alert", "status")
                        or _VALIDATION_RE.search(label)):
            if _VALIDATION_RE.search(label):
                errors.append(label[:200])
    text = str(getattr(observation, "text", "") or "")
    for line in re.split(r"[\n.;]", text):
        line = line.strip()
        if line and _VALIDATION_RE.search(line) and \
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
        saw_required = True
        etype = str(attrs.get("type", "")).lower()
        role = str(getattr(element, "role", "")).lower()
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
                "-- select --", "- select -"):
            selected = ""   # placeholder, not a choice
        filled = value or selected
        if not filled:
            return "not_ready"
        # Filled but malformed for its declared type is not
        # ready even before the page flags aria-invalid.
        if etype == "email" and not re.fullmatch(
                r"[^@\s]+@[^@\s]+\.[^@\s]+", filled):
            return "not_ready"
        if etype == "number" and _number(filled) is None:
            return "not_ready"
        if etype == "date" and \
                parse_form_date(filled)[1] != "ok":
            return "not_ready"
        if etype == "url" and not re.match(
                r"https?://[^\s/]+", filled, re.IGNORECASE):
            return "not_ready"
    return "ready" if saw_required else "unknown"


def find_in_page(needle, text, *, truncated=False):
    """(count, found|not_found|unknown_truncated)."""
    needle_f = _fold(needle)
    if not needle_f:
        return 0, "not_found"
    count = _fold(text).count(needle_f)
    if count:
        return count, "found"
    return 0, "unknown_truncated" if truncated else "not_found"



# ------------------------------------------------------- pre-act gate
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
        inputs = [e for e in elements
                  if str(_attrs(e).get("type", "")).lower()
                  == "file"]
        if not inputs:
            return True, "", ""   # picker lane decides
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
    if kind.startswith("field:"):
        # form:field:<name>=<value> (crazy114): the named
        # field itself holds the exact value -- a formatted
        # amount (₹1,000.00) is the exact number, an empty
        # value is the cleared field, and a different field
        # holding the value proves nothing about this one.
        field = kind.split(":", 1)[1]
        for element in elements:
            if field not in _fold(element.label):
                continue
            raw = str(getattr(element, "value", "") or "")
            if not value:
                if raw == "":
                    return True, ("evidence: form field "
                                  f"{field}= read-back verified")
                continue
            if raw == value:
                return True, ("evidence: form field "
                              f"{field}={value} read-back "
                              "verified")
            want_n, read_n = _number(value), _number(raw)
            if want_n is not None and read_n is not None \
                    and abs(want_n - read_n) < 1e-9:
                return True, ("evidence: form field "
                              f"{field}={value} read-back "
                              "verified")
        return False, (f"field {field!r} does not read back "
                       f"{value!r} exactly")
    if kind.startswith("checkbox"):
        field = kind.split(":", 1)[1] if ":" in kind else ""
        want = value == "on"
        for element in elements:
            role = str(getattr(element, "role", "")).lower()
            etype = str(_attrs(element).get("type", "")).lower()
            if role != "checkbox" and etype != "checkbox":
                continue
            if field and field not in _fold(element.label):
                continue
            state = _element_state(element)
            raw = state.get("aria-checked") or \
                state.get("checked") or ""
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
        if _fold(value) in _fold(page_text) and \
                not validation_errors(after):
            # Filename shown as chosen/attached, no rejection.
            if re.search(r"(attached|chosen|selected|uploaded)",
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
    if kind == "submitted":
        if re.search(
                r"(submitted|thank you|response (?:was )?received|"
                r"successfully (?:sent|submitted|registered)|"
                r"confirmation (?:number|code)|we(?:'ve| have) "
                r"received)", page_text, re.IGNORECASE):
            return True, "evidence: form submitted read-back " \
                         "verified"
        return False, ("submit success not read back "
                       "(no confirmation, no claim)")
    return False, f"unknown form expectation {expect!r}"
