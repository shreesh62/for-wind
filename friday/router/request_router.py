"""Request Router — the top-level entry point for all user requests.

Routes requests to JARVIS mode (fast assistant) or FRIDAY mode (agent)
based on classification. Ensures the system feels fast by default.

Architecture:
    User → RequestRouter → Classifier → Mode Handler
                                           ├─ JARVIS: LLM → Response (fast)
                                           └─ FRIDAY: Engine → Perceive → Plan → Act → Verify
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

from friday.router.classifier import (
    ClassificationResult,
    ComplexityLevel,
    RequestClassifier,
    RequestMode,
)



def _canon(value) -> str:
    """Canonical verdict/key spelling: fullwidth, zero-width,
    camelCase and separator variants are one identity."""
    if not isinstance(value, str):
        return ""
    import re as _re
    import unicodedata as _ud
    text = "".join(ch for ch in _ud.normalize("NFKC", value)
                   if _ud.category(ch) != "Cf")
    text = _re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text)
    return _re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _claim_ok(value) -> bool:
    return value is True or (isinstance(value, int)
                             and not isinstance(value, bool)
                             and value == 1) or _canon(value) in (
                                 "true", "yes", "on", "1", "ok",
                                 "success", "done", "verified",
                                 "completed", "passed", "finished",
                                 "complete")


def _flag_set(value) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, int) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        return _canon(value) not in (
            "", "false", "no", "off", "0", "none", "error_free",
            "no_error", "not_failed", "failure_free")
    return True


_FAILURE_STATUSES = frozenset({
    "failed", "failure", "error", "denied", "killed",
    "cancelled", "canceled", "partial", "incomplete", "unknown",
    "timeout", "timed_out", "refused", "landed_unknown",
    "needs_approval", "queued", "blocked", "paused",
    "human_lane", "waiting", "not_completed", "not_done",
    "pending", "running", "skipped", "unverified",
    "not_started", "in_progress", "needs_choice", "incomplete",
    "needs_choice", "awaiting_approval", "approval_needed"})


def _record_failure(record) -> bool:
    """Explicit failure evidence in a verdict record, under any
    canonical key/status spelling. Benign error_free/error_code=0
    and author/verification_status fields stay clean."""
    if not isinstance(record, dict):
        return True
    for key, value in list(record.items())[:256]:
        name = _canon(key)
        if name in ("error", "errors", "failed", "is_failed", "has_failed",
                    "truncated", "is_truncated", "landed_unknown",
                    "needs_approval", "refusal", "refused",
                    "blocked", "cancelled", "canceled"):
            if _flag_set(value):
                return True
        elif name in ("error_code", "status_code", "http_status",
                      "code"):
            if isinstance(value, bool) or value is None:
                if value is not None:
                    return True
            elif isinstance(value, (int, float)):
                if value not in (0, 200, 201, 202, 204) and not (
                        name == "code" and value == 0):
                    # error_code=0 is benign; a bare code is only
                    # failure evidence when it is an HTTP error.
                    if name != "code" or value >= 400:
                        return True
            elif _canon(value) not in ("", "0", "ok", "success",
                                       "none", "error_free"):
                return True
        elif name == "status":
            if value is not None and not isinstance(value, str):
                if isinstance(value, (int, float)) and not isinstance(
                        value, bool):
                    if value >= 400:
                        return True
                else:
                    return True
            elif _canon(value) in _FAILURE_STATUSES:
                return True
        elif name in ("ok", "success", "done", "verified",
                      "completed", "passed", "finished",
                      "complete", "is_done", "is_complete",
                      "is_success", "succeeded"):
            if not _claim_ok(value):
                return True
        elif name in ("finish_reason", "finishreason"):
            if _canon(value) in ("length", "content_filter",
                                 "error", "max_tokens", "refusal",
                                 "incomplete", "failed"):
                return True
    return False

@dataclass
class RouteResult:
    """Result of routing a request."""

    mode: RequestMode
    complexity: ComplexityLevel
    response: str = ""
    action_result: Optional[Any] = None  # ActionResult for FRIDAY mode
    classification: Optional[ClassificationResult] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __repr__(self) -> str:
        return (f"RouteResult(mode={self.mode!r}, "
                f"complexity={self.complexity!r}, "
                f"response_len="
                f"{len(self.response) if isinstance(self.response, str) else 0}, "
                f"action_result={'set' if self.action_result is not None else None})")

    @property
    def is_action(self) -> bool:
        """Whether this involved an action (FRIDAY mode)."""
        return self.mode == RequestMode.FRIDAY

    @property
    def is_conversation(self) -> bool:
        """Whether this was pure conversation (JARVIS mode)."""
        return self.mode == RequestMode.JARVIS


class RequestRouter:
    """Routes user requests to the appropriate mode handler.

    Usage:
        router = RequestRouter(
            jarvis_handler=lambda text, ctx: llm_respond(text),
            friday_handler=lambda text, ctx, level: engine.execute(text),
        )

        result = router.route("What is Python?")
        # → JARVIS handles it instantly

        result = router.route("Open Chrome and search for laptops")
        # → FRIDAY handles with perception + verification
    """

    def __init__(
        self,
        jarvis_handler: Optional[Callable] = None,
        friday_handler: Optional[Callable] = None,
        classifier: Optional[RequestClassifier] = None,
    ) -> None:
        """Initialize the router.

        Args:
            jarvis_handler: fn(text, context) → str response
            friday_handler: fn(text, context, complexity) → ActionResult/str
            classifier: Custom classifier (defaults to built-in)
        """
        self._classifier = classifier if classifier is not None else RequestClassifier()
        self._jarvis_handler = jarvis_handler
        self._friday_handler = friday_handler

    @property
    def classifier(self) -> RequestClassifier:
        """Access the request classifier."""
        return self._classifier

    def route(
        self,
        text: str,
        wake_word: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
    ) -> RouteResult:
        """Route a user request to the appropriate mode.

        Args:
            text: User's request text
            wake_word: Detected wake word ("jarvis" or "friday")
            context: Optional context (memory, state, session info)

        Returns:
            RouteResult with response and metadata
        """
        if not isinstance(text, str):
            text = ""
        if len(text) > 20000:
            # Executing a truncated action as the whole
            # request can drop its qualifying tail.
            return RouteResult(
                mode=RequestMode.JARVIS,
                complexity=ComplexityLevel.SIMPLE_QUESTION,
                response="That request is too long to route safely.",
                metadata={"error": "request_too_long"})
        ctx = context if isinstance(context, dict) else {}

        # Classify the request; a classifier crash/corrupt
        # result is a typed honest error, never a crash or a
        # secret-bearing exception echo.
        try:
            classification = self._classifier.classify(
                text, wake_word=wake_word)
            if not isinstance(classification, ClassificationResult):
                raise TypeError("classifier returned corrupt result")
            classification.__post_init__()
        except Exception as exc:
            return RouteResult(
                mode=RequestMode.JARVIS,
                complexity=ComplexityLevel.SIMPLE_QUESTION,
                response=("I could not classify that request "
                          f"({type(exc).__name__})"),
                classification=None,
                metadata={"error": "classification_failed"})

        # Route based on mode
        if classification.mode == RequestMode.JARVIS:
            return self._handle_jarvis(text, ctx, classification)
        elif classification.mode == RequestMode.FRIDAY:
            return self._handle_friday(text, ctx, classification)
        else:
            # HYBRID: start with JARVIS, may escalate
            return self._handle_hybrid(text, ctx, classification)

    def _handle_jarvis(
        self,
        text: str,
        context: Dict,
        classification: ClassificationResult,
    ) -> RouteResult:
        """Handle in JARVIS assistant mode — fast, conversational."""
        response = "No assistant handler is configured."
        truncated = False
        failed = self._jarvis_handler is None
        if self._jarvis_handler is not None:
            try:
                response = self._jarvis_handler(text, context)
            except Exception as exc:
                # Type only: exception text may carry secrets
                # from the handler's provider call.
                failed = True
                response = ("I encountered an error "
                            f"({type(exc).__name__})")
            if not isinstance(response, str) \
                    or not response.strip():
                # Never str() a handler object: a dict response
                # stringifies its secrets into the reply. An
                # empty reply is a failure, not an answer.
                failed = True
                response = ("I encountered an error "
                            "(empty handler response)")
            truncated = len(response) > 100000
            response = response[:100000]

        return RouteResult(
            mode=RequestMode.JARVIS,
            complexity=classification.complexity,
            response=response,
            classification=classification,
            metadata={"reasoning": classification.reasoning,
                      **({"error": "handler_failed"}
                         if failed else {}),
                      **({"truncated": True} if truncated else {})},
        )

    def _handle_friday(
        self,
        text: str,
        context: Dict,
        classification: ClassificationResult,
    ) -> RouteResult:
        """Handle in FRIDAY agent mode — perceive, plan, act, verify."""
        response = "No action handler is configured."
        action_result = None
        failed = self._friday_handler is None
        truncated = False

        if self._friday_handler is not None:
            try:
                result = self._friday_handler(text, context, classification.complexity)
                if isinstance(result, str):
                    if not result.strip():
                        failed = True
                        response = "Action failed."
                    else:
                        response = result
                else:
                    action_result = result
                    if isinstance(result, dict):
                        record = result
                    else:
                        record = {}
                        try:
                            record.update(vars(result))
                        except TypeError:
                            pass
                        for f in ("message", "ok", "error",
                                  "status", "failed", "truncated",
                                  "landed_unknown", "success",
                                  "done", "verified", "completed",
                                  "passed", "finished"):
                            if hasattr(result, f):
                                record.setdefault(
                                    f, getattr(result, f))
                    message = next(
                        (v for k, v in record.items()
                         if _canon(k) == "message"), "")
                    _ok = next(
                        (v for k, v in record.items()
                         if _canon(k) == "ok"), None)
                    # Explicit failure evidence beats a
                    # success-looking message, under any
                    # canonical key/status spelling.
                    failed = _ok is not True or _record_failure(
                        record)
                    response = ("Action failed." if failed else
                                message if isinstance(message, str)
                                and message.strip()
                                else "Action completed.")
            except Exception as exc:
                failed = True
                response = ("Action failed "
                            f"({type(exc).__name__})")
            truncated = len(response) > 100000
            response = response[:100000]

        return RouteResult(
            mode=RequestMode.FRIDAY,
            complexity=classification.complexity,
            response=response,
            action_result=action_result,
            classification=classification,
            metadata={
                "reasoning": classification.reasoning,
                "intents": classification.detected_intents,
                **({"error": "action_failed"} if failed else {}),
                **({"truncated": True} if truncated else {}),
            },
        )

    def _handle_hybrid(
        self,
        text: str,
        context: Dict,
        classification: ClassificationResult,
    ) -> RouteResult:
        """Handle hybrid mode — JARVIS first, may escalate to FRIDAY."""
        # For now, treat hybrid as JARVIS (can escalate later)
        return self._handle_jarvis(text, context, classification)
