"""Vision perception — supplements semantic perception (ADR-014).

Vision is the SECOND-to-last priority source. It answers high-level
questions that DOM/UIA cannot:
- What application is visible?
- What type of page/screen is this?
- Is this a login screen / settings / error?
- Is there a visual anomaly?

Vision is NOT the primary source of truth. It supplements WorldState
when semantic sources are insufficient or ambiguous.

Uses NVIDIA vision models (llama-3.2-90b-vision-instruct) via the model router.
"""

from __future__ import annotations

import base64
import io
import logging
import re
from dataclasses import dataclass
from typing import Optional

from friday.perception.screen import Screenshot

logger = logging.getLogger(__name__)
from friday.exc_note import exc_note


@dataclass
class VisionAnalysis:
    """Result of analyzing a screenshot with a vision model."""

    app_type: str = "unknown"       # browser, editor, terminal, settings, etc.
    screen_type: str = "unknown"    # login, form, error, content, dashboard
    description: str = ""
    is_login: bool = False
    is_error: bool = False
    has_anomaly: bool = False
    confidence: float = 0.0
    raw_response: str = ""
    error: str = ""

    def __post_init__(self) -> None:
        import math
        self.is_login = self.is_login is True
        self.is_error = self.is_error is True
        self.has_anomaly = self.has_anomaly is True
        # Confidence is a 0..1 fraction: out-of-range, string,
        # bool, NaN/inf are unknown (0), never clamped to a
        # fabricated perfect 1.0.
        if isinstance(self.confidence, bool) or not isinstance(
                self.confidence, (int, float)):
            self.confidence = 0.0
        else:
            value = float(self.confidence) \
                if abs(self.confidence) <= 1 else -1.0
            self.confidence = (value if math.isfinite(value)
                               and 0.0 <= value <= 1.0 else 0.0)
        for name, cap in (("raw_response", 1000),
                          ("description", 1000), ("error", 400),
                          ("app_type", 64), ("screen_type", 64)):
            value = getattr(self, name)
            if not isinstance(value, str):
                setattr(self, name, "" if name != "app_type"
                        and name != "screen_type" else "unknown")
                continue
            try:
                # Userinfo/query/home stripping, not labelled-
                # secret redaction alone: model text routinely
                # echoes the page URL and local paths.
                from friday.browser_unknown import _bounded_note
                setattr(self, name, _bounded_note(value, cap))
            except Exception:
                setattr(self, name, "[withheld]")
        # Contradictory verdict: an error beside login/error/
        # anomaly flags or confident analysis is unknown.
        if isinstance(self.error, str) and self.error.strip():
            self.is_login = False
            self.is_error = False
            self.has_anomaly = False
            self.confidence = 0.0


def _http_status(response):
    """Numeric HTTP status from an adapter-shaped result, or
    None when the shape carries no numeric status.  Bools and
    out-of-range numbers are corrupt, not a status."""
    for key in ("status", "http_status", "status_code"):
        value = getattr(response, key, None)
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and 100 <= value <= 599:
            return value
        if isinstance(value, str) and value.strip().isdigit():
            code = int(value.strip())
            if 100 <= code <= 599:
                return code
    return None


def _failure_note(response, prefix: str) -> str:
    """Honest failure wording: a provider outage (503) is not
    a truncation, and callers deciding retry vs re-observe
    need the status, not a generic label."""
    code = _http_status(response)
    if code is not None and not 200 <= code < 300:
        return f"{prefix}: provider status {code}"
    return f"{prefix} truncated/failed"


def _response_failed(response) -> bool:
    """Explicit failure beside a verdict: ok/success not True,
    a corrupt/true truncated flag, a failure status, or an
    error value.  A missing verdict key keeps the legacy
    no-verdict contract."""
    for key in ("ok", "success"):
        if hasattr(response, key) and \
                getattr(response, key) is not True:
            return True
    if hasattr(response, "truncated") and \
            getattr(response, "truncated") is not False:
        return True
    if getattr(response, "error", None) not in (None, ""):
        return True
    if getattr(response, "errors", None) not in (None, "", [], {}):
        return True
    for key in ("complete", "completed", "done", "finished",
                "verified"):
        if hasattr(response, key) and \
                getattr(response, key) is not True:
            return True
    try:
        from friday.browser_unknown import _code_is_failure
        if _code_is_failure({
                k: getattr(response, k)
                for k in ("error_code", "exit_code", "returncode",
                          "http_status", "status_code")
                if hasattr(response, k)}):
            return True
    except Exception:
        return True
    for key in ("failed", "unknown", "incomplete", "pending",
                "blocked", "ambiguous", "timed_out", "timeout",
                "cancelled", "canceled", "aborted", "rejected",
                "needs_approval", "degraded", "stale",
                "cached", "has_error", "hasError",
                "is_truncated", "isTruncated", "partial"):
        if hasattr(response, key) and getattr(response, key) not in (
                False, "false", "no", "0", "", None):
            return True
    finish = getattr(response, "finish_reason", None)
    if finish is not None and not (
            isinstance(finish, str)
            and finish.strip().lower() in (
                "stop", "end_turn", "completed", "complete", "")):
        # length/content_filter/corrupt finish is a truncated
        # or refused verdict, never a complete analysis.
        return True
    # Adapter-shaped results carry a numeric HTTP status
    # (ChatResult.status): 2xx is success-shaped, anything
    # else is failure.  Reading every non-string status as
    # failure discarded a genuine 200 grounding answer as
    # "truncated/failed" (prod24-c live shape audit).
    _http = _http_status(response)
    if _http is not None and not 200 <= _http < 300:
        return True
    _kind = getattr(response, "error_kind", None)
    if isinstance(_kind, str) and _kind.strip().lower() not in (
            "", "none", "no_error", "error_free"):
        return True
    if _kind is not None and not isinstance(_kind, str):
        return True
    for key in ("status", "state", "outcome"):
        status = getattr(response, key, None)
        if key == "status" and _http is not None:
            continue
        if hasattr(response, key) and not (
                isinstance(status, str)
                and status.strip().lower() in (
                    "ok", "success", "succeeded", "complete",
                    "completed", "done", "ready", "")):
            return True
    if hasattr(response, "verdict") and \
            getattr(response, "verdict") is not True and not (
            isinstance(getattr(response, "verdict"), str)
            and getattr(response, "verdict").strip().lower() in (
                "ok", "success", "pass", "passed", "ready")):
        return True
    for key in ("warnings", "warning"):
        if getattr(response, key, None) not in (
                None, "", [], {}):
            return True
    return False


class VisionPerception:
    """Vision-based scene understanding using NVIDIA VLM.

    Supplements semantic perception. Only invoked when:
    - Semantic sources (DOM/UIA) are insufficient
    - High-level scene understanding is needed
    - Verification needs visual confirmation

    Usage:
        vision = VisionPerception(model_router=router)
        if vision.available:
            analysis = await vision.analyze(screenshot)
            print(analysis.screen_type)  # "login"
    """

    def __init__(self, model_router=None) -> None:
        self._router = model_router
        self.last_error: str = ""

    @property
    def available(self) -> bool:
        """Whether vision analysis is available (needs vision-capable model)."""
        if not self._router:
            return False
        try:
            from friday.models.router import ModelCapability
            models = self._router.get_models_for_capability(ModelCapability.VISION)
            # A string is not a model list (string-as-iterable).
            return isinstance(models, (list, tuple, set)) \
                and len(models) > 0
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"vision availability check failed: {exc_note(exc)}")
            logger.warning("vision %s", self.last_error)
            return False

    async def analyze(
        self,
        screenshot: Screenshot,
        question: Optional[str] = None,
    ) -> VisionAnalysis:
        """Analyze a screenshot with a vision model.

        Args:
            screenshot: The captured screenshot
            question: Optional specific question; defaults to scene classification

        Returns:
            VisionAnalysis with scene understanding
        """
        if not self.available:
            return VisionAnalysis(
                description="Vision unavailable",
                error=self.last_error or "no vision model")
        image_url = self._screenshot_to_data_url(screenshot)
        if not image_url:
            return VisionAnalysis(
                description="Failed to encode screenshot",
                error=self.last_error or "screenshot encode failed")

        if question is not None and (not isinstance(question, str)
                                     or len(question) > 2000):
            return VisionAnalysis(
                description="Vision question unknown",
                error="vision question malformed")
        prompt = question or (
            "Analyze this screenshot. Respond concisely with: "
            "(1) app type (browser/editor/terminal/settings/other), "
            "(2) screen type (login/form/error/content/dashboard/other), "
            "(3) one-line description. "
            "Format: APP: <type> | SCREEN: <type> | DESC: <text>"
        )

        try:
            from friday.models.router import ModelCapability
            response = await self._router.complete(
                prompt,
                capability=ModelCapability.VISION,
                max_tokens=150,
                temperature=0.2,
                image_url=image_url,
            )
            analysis = self._parse_response(
                getattr(response, "text", None))
            if _response_failed(response):
                # The failed verdict is authoritative: its
                # note (provider status when known) wins
                # over a generic parse error like "empty
                # response" that hides an outage.
                analysis.error = _failure_note(
                    response, "vision response")
                analysis.confidence = 0.0
                analysis.is_login = False
                analysis.is_error = False
                analysis.has_anomaly = False
            return analysis
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"vision analyze failed: "
                               f"{exc_note(exc)}")
            logger.warning("vision %s", self.last_error)
            return VisionAnalysis(
                description=f"Vision error: "
                            f"{exc_note(exc)}",
                error=self.last_error)

    async def is_login_screen(self, screenshot: Screenshot) -> bool:
        """Quick check: is this a login screen?"""
        analysis = await self.analyze(
            screenshot,
            question="Is this a login or sign-in screen? Answer only YES or NO.",
        )
        if analysis.error:
            # Unknown is not "not a login screen" for callers
            # that gate credential entry on this; last_error
            # carries the distinction.
            self.last_error = analysis.error
            return False
        text = analysis.raw_response.strip().lower()
        has_yes = bool(re.search(r"\byes\b", text))
        has_no = bool(re.search(r"\b(no|not|never)\b", text))
        if has_yes and has_no:
            # "Yes, no login required" is ambiguous, not a
            # login-screen proof either way.
            self.last_error = "vision login verdict ambiguous"
            return False
        if has_no or text.startswith("no"):
            self.last_error = "vision login verdict negative/ambiguous"
            return False
        return has_yes

    async def identify_app(self, screenshot: Screenshot) -> str:
        """Identify which application is visible."""
        analysis = await self.analyze(
            screenshot,
            question="What application is shown? Answer with just the app name.",
        )
        if analysis.error:
            self.last_error = analysis.error
            return ""
        first = analysis.raw_response.strip().splitlines()[0] \
            if analysis.raw_response.strip() else ""
        if len(first) > 50:
            # A truncated app name is a different identity.
            self.last_error = "vision app name truncated"
            return ""
        name = first
        if name.lower() in ("unknown", "none", "not_found"):
            return ""
        try:
            from friday.browser_unknown import _bounded_note
            if _bounded_note(name, 50) != name \
                    or "[redacted]" in name or "[withheld]" in name \
                    or re.search(
                        r"(?i)\b(token|password|passwd|secret|"
                        r"api[_-]?key|session|cookie)\b\s*[:=]",
                        name):
                # A secret/home/URL-shaped "app name" is not an
                # app identity to propagate.
                self.last_error = "vision app name withheld"
                return ""
        except Exception:
            self.last_error = "vision app name withheld"
            return ""
        return name

    async def locate_element(self, screenshot: Screenshot, description: str) -> Optional[tuple]:
        """Locate a described UI element and return NORMALIZED (x, y) in 0..1.

        The vision FALLBACK (ADR-014): used only when DOM/UIA cannot resolve a
        target. Returns normalized coordinates so the caller can scale to the
        real page/screen size regardless of any downscaling done for the API.
        Returns None if the element is not found.

        Example: locate_element(shot, "the blue Send button") -> (0.82, 0.94)
        """
        if not isinstance(description, str) \
                or not description.strip() \
                or len(description) > 500 \
                or any(ord(c) < 32 for c in description):
            # Control characters/newlines in the quoted
            # description could break out of the prompt's
            # quoting and steer the grounding answer.
            self.last_error = "vision locate description unknown"
            return None
        # A stale frame grounds a click on where the element
        # WAS: a plausibly-timestamped screenshot older than
        # the grounding budget (or from the future) is
        # re-observed by the caller, never clicked through.
        # Timestamp 0/absent is the legacy unknown shape.
        stamp = getattr(screenshot, "timestamp", None)
        if isinstance(stamp, (int, float)) \
                and not isinstance(stamp, bool) \
                and stamp > 1_000_000_000:
            import time as _time
            age = _time.time() - float(stamp)
            if age > 45.0 or age < -10.0:
                self.last_error = (
                    "vision locate screenshot stale; "
                    "re-observe before grounding")
                return None
        if not self.available:
            self.last_error = (self.last_error
                               or "vision locate unavailable: "
                                  "no vision model")
            return None
        image_url = self._screenshot_to_data_url(screenshot)
        if not image_url:
            self.last_error = (self.last_error
                               or "vision locate screenshot "
                                  "encode failed")
            return None

        prompt = (
            f"Find this UI element in the screenshot: \"{description}\".\n"
            "Respond ONLY with the element's CENTER as normalized coordinates "
            "in the range 0 to 1, where (0,0) is top-left and (1,1) is "
            "bottom-right. Format EXACTLY: x=<float> y=<float>. "
            "If the element is not visible, respond: NOT_FOUND."
        )
        try:
            from friday.models.router import ModelCapability
            response = await self._router.complete(
                prompt,
                capability=ModelCapability.VISION,
                max_tokens=40,
                temperature=0.0,
                image_url=image_url,
            )
            if _response_failed(response):
                self.last_error = _failure_note(
                    response, "vision locate response")
                return None
            coords = self._parse_coords(
                getattr(response, "text", None))
            if coords is not None:
                self.last_error = ""
                return coords
            # Honest refusal must say why (live 2026-12-29:
            # image 503 returned empty text, locate returned
            # None with last_error="" -- indistinguishable
            # from "element not visible", so callers could
            # not tell outage from absence). A guessed point
            # still never becomes a click.
            _text = getattr(response, "text", None)
            if not isinstance(_text, str) or not _text.strip():
                self.last_error = \
                    "vision locate returned empty response"
            elif _text.strip().upper().startswith("NOT_FOUND"):
                self.last_error = \
                    "vision locate: element not visible"
            else:
                self.last_error = \
                    "vision locate response unparseable; " \
                    "not guessing a point"
            return None
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"vision locate failed: "
                               f"{exc_note(exc)}")
            logger.warning("vision %s", self.last_error)
            return None

    def _parse_coords(self, text: str) -> Optional[tuple]:
        """Parse 'x=<float> y=<float>' into a normalized (x, y) tuple.

        The prompt demands ONLY that exact form, so the whole
        reply must be that form: coordinates buried in prose
        ("cannot see it clearly, maybe x=0.5 y=0.5") are a
        guess, and a guessed point must never become a click.
        Signed/scientific/percent/0..1000-scale forms are not
        the schema either -- converting them would be guessing
        which scale the model meant.  A centre exactly on the
        0/1 boundary is the model-failure sentinel shape, not
        a visible element's centre (near-edge values pass)."""
        import re
        if not isinstance(text, str) or len(text) > 1000:
            return None
        match = re.fullmatch(
            r"\s*x\s*=\s*([0-9]*\.?[0-9]+)\s*[,;]?\s*"
            r"y\s*=\s*([0-9]*\.?[0-9]+)\s*",
            text, re.IGNORECASE)
        if match is None:
            return None
        try:
            x, y = float(match.group(1)), float(match.group(2))
        except ValueError:
            return None
        if 0.0 < x < 1.0 and 0.0 < y < 1.0:
            return (x, y)
        return None

    def _screenshot_to_data_url(self, screenshot: Screenshot) -> Optional[str]:
        """Convert a screenshot to a base64 data URL for the vision API."""
        try:
            from PIL import Image
            img = screenshot.image
            if not isinstance(img, Image.Image):
                return None

            # Downscale large screenshots to reduce payload (vision models
            # don't need full resolution for scene understanding)
            max_dim = 1280
            if img.width <= 0 or img.height <= 0 or \
                    img.width * img.height > 40000000:
                self.last_error = "screenshot dimensions oversized"
                return None
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            if img.width > max_dim or img.height > max_dim:
                ratio = max_dim / max(img.width, img.height)
                new_size = (max(1, int(img.width * ratio)),
                            max(1, int(img.height * ratio)))
                img = img.resize(new_size)

            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=80)
            b64 = base64.b64encode(buffer.getvalue()).decode("ascii")
            return f"data:image/jpeg;base64,{b64}"
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"screenshot encode failed: "
                               f"{exc_note(exc)}")
            logger.warning("vision %s", self.last_error)
            return None

    def _parse_response(self, text: str) -> VisionAnalysis:
        """Parse the vision model's structured response.

        Confidence is earned by structure: both APP and SCREEN
        fields parsed -> 0.6; partial -> 0.3; free text/empty
        -> 0.0. Unknown must never read as confident."""
        raw_text = text if isinstance(text, str) else ""
        truncated = len(raw_text) > 1000
        text = raw_text[:1000]
        analysis = VisionAnalysis(raw_response=text, confidence=0.0)
        lower = text.lower()

        # Parse structured format if present (case-insensitive;
        # confidence counts only fields with real values).
        def _field(name):
            matches = re.findall(
                rf"(?<![A-Za-z]){name}\s*:\s*([^|\n]*)",
                text, re.IGNORECASE)
            return matches[0].strip() if matches else ""

        duplicate_fields = any(
            len(re.findall(rf"(?<![A-Za-z]){name}\s*:",
                           text, re.IGNORECASE)) > 1
            for name in ("app", "screen", "desc"))

        _app_raw, _screen_raw = _field("app"), _field("screen")
        analysis.app_type = _app_raw.lower()[:30]
        analysis.screen_type = _screen_raw.lower()[:30]
        desc = _field("desc")
        analysis.description = (desc or text)[:1000]
        # "unknown" is the absence of a field, not a parsed one.
        parsed_fields = sum(
            1 for value in (analysis.app_type,
                            analysis.screen_type, desc)
            if value and value.strip().lower() not in (
                "unknown", "other", "none", "n/a"))
        analysis.confidence = (0.6 if parsed_fields >= 2
                               else 0.3 if parsed_fields == 1
                               else 0.0)
        if not text.strip():
            analysis.error = "vision returned empty response"
        elif duplicate_fields:
            analysis.error = "vision response has duplicate fields"
            analysis.confidence = 0.0
        elif truncated:
            analysis.error = "vision response truncated at 1000 chars"
            analysis.confidence = 0.0
        elif len(_app_raw) > 30 or len(_screen_raw) > 30:
            # A truncated app/screen identity aliases a
            # different one; unknown, not a confident parse.
            analysis.error = "vision field identity truncated"
            analysis.confidence = 0.0
        # Re-run normalisation: fields assigned above bypass
        # __post_init__ redaction/caps.
        analysis.__post_init__()
        # Derive flags; negated mentions ("not a login screen",
        # "no error") are evidence of absence, not presence.
        def _affirmed(*phrases):
            for phrase in phrases:
                for match in re.finditer(
                        r"(?<![a-z])" + re.escape(phrase)
                        + r"(?![a-z])", lower):
                    after = lower[match.end():match.end() + 6]
                    if after.startswith("-free") or \
                            after.startswith(" free"):
                        continue
                    before = lower[max(0, match.start() - 32):match.start()]
                    # Negation binds within its clause only:
                    # "not an error, login screen" affirms login.
                    before = re.split(r"[.,;]", before)[-1]
                    if not re.search(
                            r"\b(not|no|never|isn't|isnt|without)\b"
                            r"[^.]{0,24}$", before):
                        return True
            return False

        if analysis.error:
            analysis.is_login = False
            analysis.is_error = False
            analysis.has_anomaly = False
        else:
            analysis.is_login = _affirmed(
                "login", "sign in", "sign-in")
            analysis.is_error = _affirmed("error", "failed")
            analysis.has_anomaly = _affirmed("anomaly", "unusual")

        return analysis
