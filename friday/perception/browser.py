"""Browser perception adapter — bridges DevTools/Playwright to FRIDAY types.

Connects the existing browser_state_tracker and devtools_bridge to the new
WorldStateBuilder by converting browser DOM state to BrowserElement objects.
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

from friday.perception.types import BoundingBox, BrowserElement, PerceptionSource
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


def _typed(exc: BaseException) -> str:
    """Type-qualified error; str(exc) alone erases empty-message failures."""
    return exc_note(exc)


def _safe_attrs(raw, dropped=None):
    """Bounded scalar attributes; secret-bearing values withheld.

    Raw attribute dicts routinely carry input values (passwords),
    hrefs with query tokens, and huge/nested junk; none of that
    may ride into perception evidence unbounded.
    """
    out = {}
    if dropped is not None and len(raw) > 32:
        dropped.append(len(raw) - 32)
    for key, value in list(raw.items())[:32]:
        if not isinstance(key, str):
            if dropped is not None:
                dropped.append(1)
            continue
        if key.strip().lower() in (
                'tag', 'text', 'role', 'clickable', 'visible',
                'bbox', 'value', 'text_value'):
            continue
        name = key[:128]
        if name in out:
            # Truncated-name collision must not overwrite.
            if dropped is not None:
                dropped.append(1)
            continue
        lowered = key.lower()
        from friday.perception.types import _normalised_key
        normalised = _normalised_key(key)
        from friday.perception.types import _SECRET_KEYS
        if any(_normalised_key(marker) in normalised
               for marker in _SECRET_KEYS) \
                or "=" in key or "@" in key \
                or any(c.isspace() for c in key):
            # The key itself may carry the secret
            # ("password=hunter2" as an attribute name).
            name = "[redacted]"
            if name in out:
                if dropped is not None:
                    dropped.append(1)
                continue
            out[name] = "[redacted]"
        elif isinstance(value, str):
            try:
                if lowered.strip() in (
                        "href", "src", "action", "url",
                        "formaction"):
                    from friday.browser_unknown import \
                        _bounded_note
                    out[name] = _bounded_note(value, 1000)
                else:
                    from friday.browser_unknown import _bounded_note
                    out[name] = _bounded_note(value, 1000)
            except Exception:
                out[name] = "[withheld]"
        elif isinstance(value, bool) or value is None:
            out[name] = value
        elif isinstance(value, int) and abs(value) <= 10 ** 15:
            out[name] = value
        elif isinstance(value, float) and value == value \
                and abs(value) != float("inf"):
            out[name] = value
        elif dropped is not None:
            # Nested/huge values are dropped, not repr'd --
            # and counted, never silently complete.
            dropped.append(1)
    return out


class BrowserPerception:
    """Adapts browser state into FRIDAY perception types.

    Bridges the existing:
    - awareness.state_cache browser summary
    - automation.devtools_bridge DOM inspection
    - automation.browser_state_tracker events

    Usage:
        perception = BrowserPerception(state_cache=awareness_controller.state_cache)
        url = perception.get_current_url()
        title = perception.get_page_title()
        elements = perception.get_visible_elements()
    """

    def __init__(self, state_cache=None) -> None:
        """Initialize with optional state cache.

        Args:
            state_cache: The existing awareness.state_cache.StateCache instance
        """
        self._state_cache = state_cache
        # Distinguishes "summary unknown/unreadable" from a legitimately
        # empty page for the None/""/[]/{}-shaped getters below: e.g.
        # get_hints() == {} must not silently mean "no login wall" when
        # the summary could not be read at all.
        self._last_error: Optional[str] = None
        self._summary_known = False
        self._dropped_elements = 0

    @property
    def last_error(self) -> Optional[str]:
        """Failure/partial-unknown of the most recent read.

        A clean summary/field read clears it; an unreadable summary
        or malformed field sets a typed reason; a conversion with
        dropped/malformed entries retains every partial reason.
        ``summary_known``/``dropped_elements`` describe the last
        summary read / last conversion respectively.
        """
        return self._last_error

    def _note_partial(self, note: str) -> None:
        note = str(note)[:300]
        if self._last_error and note not in self._last_error:
            # Bounded diagnostics: partial reasons must not grow
            # without limit over a huge malformed summary.
            if len(self._last_error) < 1200:
                self._last_error = f"{self._last_error}; {note}"[:1500]
        elif not self._last_error:
            self._last_error = note
        logger.warning("%s", note)

    @property
    def summary_known(self) -> bool:
        """True when the last summary read actually succeeded."""
        return self._summary_known

    @property
    def dropped_elements(self) -> int:
        """Elements dropped as unconvertible in the last conversion."""
        return self._dropped_elements

    @property
    def available(self) -> bool:
        """Whether browser perception is available."""
        return self._get_summary() is not None

    @property
    def connected(self) -> bool:
        """Whether we have an active browser connection."""
        return self.available

    def get_current_url(self) -> Optional[str]:
        """Get the URL of the active browser tab.

        Returns:
            URL string or None
        """
        summary = self._get_summary()
        if summary is None:
            return None
        url = summary.get('url')
        if url is None or url == "":
            url = summary.get('tab_url')
        if url is None or url == "" or \
                (isinstance(url, str) and not url.strip()):
            self._note_partial(
                "url unknown: summary has no url")
            return None
        if not isinstance(url, str):
            # Corrupt primary must not be masked by a fallback
            # identity (pinned).
            self._note_partial(
                f"url unknown: summary url is "
                f"{type(url).__name__}, not str")
            return None
        if len(url) > 4096:
            self._note_partial(
                "url truncated: summary url exceeds 4096 chars")
            url = url[:4096]
        # Userinfo/query/path-parameters are credential
        # material, never page identity evidence: perception
        # evidence carries host/path only (plain, encoded and
        # backslash shapes alike).
        try:
            from friday.browser_unknown import _bounded_note
            return _bounded_note(url, 4096)
        except Exception:
            self._note_partial("url withheld: redaction failed")
            return None

    def get_page_title(self) -> Optional[str]:
        """Get the title of the active browser tab.

        Returns:
            Title string or None
        """
        summary = self._get_summary()
        if summary is None:
            return None
        title = summary.get('title')
        if title is None or title == "":
            title = summary.get('tab_title')
        if title is None or title == "":
            return None  # a known summary may have an empty title
        if not isinstance(title, str):
            self._note_partial(
                f"title unknown: summary title is "
                f"{type(title).__name__}, not str")
            return None
        if len(title) > 1024:
            self._note_partial(
                "title truncated: summary title exceeds 1024 chars")
        from friday.perception.types import _redact_label
        return _redact_label(title, 1024)

    def get_visible_elements(self) -> List[BrowserElement]:
        """Get visible DOM elements from the browser state.

        Converts the DOM summary into BrowserElement objects.  A
        clean conversion clears last_error and dropped_elements;
        malformed sections/entries are dropped, counted, and every
        partial reason is retained on last_error (never overwritten
        by a later section, never a clean complete list).
        """
        # Reset first: an unknown summary must not leave a stale
        # dropped count from the previous conversion.
        self._dropped_elements = 0
        summary = self._get_summary()
        if summary is None:
            return []

        elements: List[BrowserElement] = []

        def _section(name, *keys):
            value = None
            for key in keys:
                if key in summary and summary.get(key) not in (None, []):
                    value = summary.get(key)
                    break
            if value is None:
                # An empty/None primary key must not mask a
                # populated fallback section.
                if any(key in summary and summary.get(key) is None
                       for key in keys):
                    self._note_partial(f"{name} unknown: summary "
                                       "value is None, not list")
                return []
            if not isinstance(value, list):
                self._note_partial(
                    f"{name} is {type(value).__name__}, not list")
                for key in keys:
                    fallback = summary.get(key)
                    if isinstance(fallback, list) and fallback:
                        value = fallback
                        break
                else:
                    return []
            if len(value) > 2000:
                # Truncated enumeration is partial, never a
                # complete clean list.
                self._dropped_elements += len(value) - 2000
                self._note_partial(
                    f"{name} truncated at 2000 of {len(value)}")
            return value[:2000]

        def _str_field(entry, key, section):
            value = entry.get(key, '')
            if value is None:
                return ''
            if not isinstance(value, str):
                raise TypeError(
                    f"{section} {key} is {type(value).__name__}, not str")
            return value

        def _actionable(entry):
            """Explicit disabled/hidden is not clickable; a
            corrupt flag value is unknown, also not clickable,
            across producer spellings."""
            if not isinstance(entry, dict):
                return True
            if "clickable" in entry and entry.get(
                    "clickable") is not True:
                return False
            from friday.perception.types import (
                _element_hidden_disabled)
            return not _element_hidden_disabled(entry)

        def _visible_of(entry):
            if not isinstance(entry, dict):
                return True
            from friday.perception.types import (
                _element_hidden_disabled)
            return not _element_hidden_disabled(
                entry, include_disabled=False)

        _dom_keys = set()
        for raw in _section("dom elements", 'elements', 'dom_elements'):
            elem = self._convert_dom_element(raw)
            if elem:
                elements.append(elem)
                if elem.visible is True:
                    _dom_keys.add((elem.tag, elem.text))

        for link in _section("links", 'links'):
            try:
                if isinstance(link, str):
                    if len(link) > 300:
                        self._note_partial(
                            "link text truncated")
                    from friday.browser_unknown import _bounded_note
                    elements.append(BrowserElement(
                        tag="a", text=self._safe_href(link)
                        if "://" in link else _bounded_note(link, 300),
                        role="link", clickable=True,
                        source=PerceptionSource.BROWSER))
                elif isinstance(link, dict):
                    if ("a", _str_field(link, 'text', 'links')) \
                            in _dom_keys:
                        continue  # same element, second section
                    elements.append(BrowserElement(
                        tag="a",
                        text=_str_field(link, 'text', 'links'),
                        role="link", clickable=_actionable(link),
                        visible=_visible_of(link),
                        attributes={
                            "href": self._safe_href(
                                _str_field(link, 'href', 'links'))},
                        source=PerceptionSource.BROWSER))
                else:
                    raise TypeError(
                        f"link is {type(link).__name__}, not str/dict")
            except Exception as exc:
                self._dropped_elements += 1
                self._note_partial(f"links entry dropped: {_typed(exc)}")

        for btn in _section("buttons", 'buttons'):
            try:
                if isinstance(btn, str):
                    if len(btn) > 300:
                        self._note_partial(
                            "button text truncated")
                    from friday.browser_unknown import _bounded_note
                    if ("button", _bounded_note(btn, 300)) \
                            in _dom_keys:
                        continue
                    elements.append(BrowserElement(
                        tag="button", text=_bounded_note(btn, 300),
                        role="button",
                        clickable=True, source=PerceptionSource.BROWSER))
                elif isinstance(btn, dict):
                    if ("button",
                            _str_field(btn, 'text', 'buttons')) \
                            in _dom_keys:
                        continue  # same element, second section
                    elements.append(BrowserElement(
                        tag="button",
                        text=_str_field(btn, 'text', 'buttons'),
                        role="button", clickable=_actionable(btn),
                        visible=_visible_of(btn),
                        source=PerceptionSource.BROWSER))
                else:
                    raise TypeError(
                        f"button is {type(btn).__name__}, not str/dict")
            except Exception as exc:
                self._dropped_elements += 1
                self._note_partial(
                    f"buttons entry dropped: {_typed(exc)}")

        for inp in _section("inputs", 'inputs', 'forms'):
            try:
                if not isinstance(inp, dict):
                    raise TypeError(
                        f"input is {type(inp).__name__}, not dict")
                role = inp.get('type', 'textbox') or 'textbox'
                if not isinstance(role, str):
                    raise TypeError(
                        f"inputs type is {type(role).__name__}, not str")
                from friday.browser_unknown import _bounded_note
                elements.append(BrowserElement(
                    tag="input",
                    text=_bounded_note(
                        _str_field(inp, 'placeholder', 'inputs')
                        or _str_field(inp, 'label', 'inputs'), 300),
                    role=role,
                    # A hidden input is not a click target.
                    clickable=_actionable(inp)
                    and role.strip().lower() != "hidden",
                    visible=_visible_of(inp)
                    and role.strip().lower() != "hidden",
                    attributes={
                        k: ("[redacted]" if k in ("name", "id")
                            and (role.strip().lower() in (
                                "hidden", "password")
                                or any(marker in str(
                                    inp.get("name", "")).lower()
                                    for marker in (
                                        "csrf", "token", "password",
                                        "secret", "session", "auth")))
                            else _bounded_note(inp.get(k), 200))
                        for k in ('type', 'name', 'id')
                        if isinstance(inp.get(k), str)},
                    source=PerceptionSource.BROWSER))
            except Exception as exc:
                self._dropped_elements += 1
                self._note_partial(f"inputs entry dropped: {_typed(exc)}")

        if len(elements) > 2000:
            # Per-section caps alone allowed 4x2000 elements:
            # the combined list is the bounded surface, and
            # truncation is partial, never silently complete.
            self._dropped_elements += len(elements) - 2000
            self._note_partial(
                f"elements truncated at 2000 of {len(elements)}")
            elements = elements[:2000]
        return elements

    def _safe_href(self, href: str) -> str:
        """Href for evidence: userinfo/query/fragment withheld.

        Link identity for navigation lives in the controller;
        perception evidence must not carry credential-bearing
        URLs into logs/prompts."""
        if len(href) > 4096:
            self._note_partial("link href truncated")
            href = href[:4096]
        try:
            from friday.browser_unknown import _bounded_note
            return _bounded_note(href, 4096)
        except Exception:
            return "[withheld]"

    def get_page_text(self) -> str:
        """Get the text content of the active page.

        "" from a known summary with no text is known-empty; ""
        with last_error set is unknown/malformed.
        """
        summary = self._get_summary()
        if summary is None:
            return ""
        for key in ('text', 'page_text'):
            if key in summary and summary.get(key) not in (None, ''):
                value = summary.get(key)
                if not isinstance(value, str):
                    self._note_partial(
                        f"text unknown: summary {key} is "
                        f"{type(value).__name__}, not str")
                    continue
                if len(value) > 50000:
                    self._note_partial(
                        "text truncated at 50000 chars")
                from friday.perception.types import _redact_label
                return _redact_label(value, 50000)
        return ""

    def get_hints(self) -> Dict[str, bool]:
        """Get browser awareness hints (login, error, consent, etc).

        {} from a known summary with no hints is known; {} with
        last_error set (unknown summary, explicit None/non-dict
        hints) must never read as "no login wall".
        """
        summary = self._get_summary()
        if summary is None:
            return {}
        if 'hints' not in summary:
            return {}
        hints = summary.get('hints')
        if isinstance(hints, dict):
            result = {}
            if len(hints) > 64:
                self._note_partial(
                    f"hints truncated at 64 of {len(hints)}")
            for k, v in list(hints.items())[:64]:
                if not isinstance(k, str):
                    self._note_partial(
                        f"hints key is {type(k).__name__}, not str")
                    continue
                if not isinstance(v, bool):
                    # "false"/1 is unknown, never a true hint
                    # (a login wall must not appear/disappear on
                    # a serialised boolean).  The key itself may
                    # carry a secret: never echo it.
                    self._note_partial(
                        f"hints value is {type(v).__name__}, "
                        "not bool")
                    continue
                from friday.perception.types import (
                    _normalised_key, _SECRET_KEYS)
                if "=" in k or "@" in k or any(
                        _normalised_key(m) in _normalised_key(k)
                        for m in _SECRET_KEYS):
                    # The hint key itself may carry the secret;
                    # never emit it as a hint identity.
                    self._note_partial(
                        "hints secret-shaped key withheld")
                    continue
                name = k[:128]
                if name in result:
                    self._note_partial(
                        "hints key truncated/colliding; dropped")
                    continue
                result[name] = v
            return result
        self._note_partial(
            f"hints is {type(hints).__name__}, not dict")
        return {}

    def _get_summary(self) -> Optional[Dict]:
        """Get current browser summary from state cache.

        A dict summary is a clean read and clears any stale error
        (field-level partials are then recorded by the getter).
        No cache / None / non-dict / exception are all unknown
        with a typed reason, never a clean empty summary.
        """
        if not self._state_cache:
            self._summary_known = False
            self._last_error = (
                "browser summary unknown: no state cache")
            return None
        try:
            summary = self._state_cache.get_browser_summary()
        except Exception as exc:
            self._summary_known = False
            self._last_error = f"browser summary unreadable: {_typed(exc)}"
            logger.warning("%s", self._last_error)
            return None
        if isinstance(summary, dict):
            try:
                from friday.browser_unknown import (
                    _canonical_result)
                summary = _canonical_result(summary)
            except Exception:
                pass
            self._summary_known = True
            self._last_error = None
            notes = []
            if ("ok" in summary
                    and summary.get("ok") is not True) or \
                    ("success" in summary
                     and summary.get("success") is not True):
                notes.append("browser summary reported failure")
            if summary.get("error") not in (None, "") or \
                    summary.get("errors") not in (None, "", [], {}) \
                    or any(summary.get(key) not in (None, "")
                           for key in (
                               "settle_error", "verify_error",
                               "text_error", "links_error",
                               "title_error", "locator_error",
                               "hydration_error",
                               "perception_error", "url_error")):
                notes.append("browser summary error present")
            if any(key in summary and summary.get(key) not in (
                    False, "false", "no", "0", "", None)
                   for key in ("failed", "unknown", "incomplete",
                               "pending", "blocked", "ambiguous",
                               "timed_out", "timeout", "cancelled",
                               "canceled", "aborted", "rejected",
                               "needs_approval", "fallback",
                               "fabricated", "estimated",
                               "degraded", "stale", "cached",
                               "has_error", "is_truncated")):
                notes.append("browser summary reported failure")
            if any(key in summary
                   and summary.get(key) is not True
                   for key in ("complete", "completed", "done",
                               "finished", "verified", "measured")):
                notes.append("browser summary reported failure")
            try:
                from friday.browser_unknown import _code_is_failure
                if _code_is_failure(summary):
                    notes.append("browser summary reported failure")
            except Exception:
                notes.append("browser summary reported failure")
            if ("truncated" in summary
                    and summary.get("truncated") is not False) or \
                    ("partial" in summary
                     and summary.get("partial") not in (
                         False, "false", "no", "0", "", None)):
                notes.append("browser summary truncated/partial")
            status = summary.get("status")
            if "status" in summary and not (
                    isinstance(status, str)
                    and status.strip().lower() in (
                        "ok", "success", "succeeded", "complete",
                        "completed", "done", "ready", "")):
                notes.append("browser summary reported failure")
            if any(key in summary and not (
                    isinstance(summary.get(key), str)
                    and summary.get(key).strip().lower() in (
                        "ok", "success", "succeeded",
                        "complete", "completed", "done",
                        "ready", ""))
                   for key in ("state", "outcome")):
                notes.append("browser summary reported failure")
            if "verdict" in summary and \
                    summary.get("verdict") is not True and not (
                    isinstance(summary.get("verdict"), str)
                    and summary.get("verdict").strip().lower()
                    in ("ok", "success", "pass", "passed",
                        "ready")):
                notes.append("browser summary reported failure")
            if any(summary.get(key) not in (None, "", [], {})
                   for key in ("warnings", "warning")):
                notes.append("browser summary reported failure")
            dropped = summary.get("dropped_elements")
            if "dropped_elements" in summary and not (
                    type(dropped) is int and dropped == 0):
                notes.append(
                    "browser summary dropped element(s) unknown"
                    if not (type(dropped) is int and dropped > 0)
                    else f"browser summary dropped {dropped} "
                         "element(s)")
            for note in notes:
                self._note_partial(note)
            return summary
        self._summary_known = False
        if summary is None:
            self._last_error = (
                "browser summary unknown: state cache returned None")
        else:
            self._last_error = (
                f"browser summary is {type(summary).__name__}, not dict")
            logger.warning("%s", self._last_error)
        return None

    def _convert_dom_element(self, raw) -> Optional[BrowserElement]:
        """Convert a raw DOM element dict to BrowserElement."""
        try:
            if isinstance(raw, dict):
                tag = raw.get('tag', '') or raw.get('tagName', '') or ''
                text = raw.get('text', '') or raw.get('innerText', '') or ''
                role = raw.get('role', '') or raw.get('ariaRole', '') or tag
                for label, value in (("tag", tag), ("text", text),
                                     ("role", role)):
                    if not isinstance(value, str):
                        raise TypeError(
                            f"dom element {label} is "
                            f"{type(value).__name__}, not str")
                selector = raw.get('selector', '') or ''
                if not isinstance(selector, str):
                    raise TypeError(
                        f"dom element selector is "
                        f"{type(selector).__name__}, not str")
                clickable = raw.get('clickable', False) is True

                # Determine if clickable from tag type, unless
                # explicitly disabled/hidden (or corrupt flags):
                # an invisible/disabled element must never be
                # prioritised as the click target.
                if tag.lower() in ('a', 'button', 'input',
                                   'select', 'textarea') and (
                        'clickable' not in raw
                        or raw.get('clickable') is True):
                    clickable = True
                from friday.perception.types import (
                    _element_hidden_disabled)
                if (isinstance(raw.get("type"), str)
                        and raw.get("type").strip().lower()
                        == "hidden") or \
                        _element_hidden_disabled(raw):
                    clickable = False

                bbox = None
                bbox_data = raw.get('bbox') or raw.get('boundingBox')
                if bbox_data:
                    try:
                        if not isinstance(bbox_data, (list, tuple)) \
                                or len(bbox_data) != 4 or \
                                any(isinstance(v, bool) or
                                    not isinstance(v, (int, float)) or
                                    not (-100000 <= v <= 100000)
                                    for v in bbox_data) or \
                                bbox_data[2] < 1 or bbox_data[3] < 1 or \
                                bbox_data[2] > 20000 or \
                                bbox_data[3] > 20000:
                            raise ValueError(
                                "bbox is not 4 bounded numbers "
                                "with positive size")
                        bbox = BoundingBox(
                            x=int(bbox_data[0]),
                            y=int(bbox_data[1]),
                            width=int(bbox_data[2]),
                            height=int(bbox_data[3]),
                        )
                    except Exception as exc:
                        # Keep the element (it may still be clickable
                        # semantically); only its geometry is unknown.
                        self._note_partial(
                            f"element bbox unknown: {_typed(exc)}")
                        bbox = None

                _attr_dropped = []
                _attrs = _safe_attrs(raw, _attr_dropped)
                if _attr_dropped:
                    self._note_partial(
                        "element attributes truncated/dropped: "
                        f"{sum(_attr_dropped)}")
                if len(text) > 300 or len(tag) > 64 or \
                        len(role) > 64 or len(selector) > 300:
                    self._note_partial(
                        "dom element label/selector truncated")
                return BrowserElement(
                    tag=tag[:64],
                    text=text[:300],
                    role=role[:64],
                    clickable=clickable,
                    visible=not _element_hidden_disabled(
                        raw, include_disabled=False)
                    and not (isinstance(raw.get("type"), str)
                             and raw.get("type").strip().lower()
                             == "hidden"),
                    bbox=bbox,
                    attributes=_attrs,
                    selector=selector if len(selector) <= 300
                    else "",
                    source=PerceptionSource.BROWSER,
                )
            self._dropped_elements += 1
            self._note_partial(
                f"dom element dropped: {type(raw).__name__}, not dict")
            return None
        except Exception as exc:
            self._dropped_elements += 1
            self._note_partial(f"dom element dropped: {_typed(exc)}")
            return None
