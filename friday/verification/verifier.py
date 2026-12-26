"""Verifier — confirms action outcomes against perception.

Every action must be verified. The verifier takes:
- The action that was performed (type + target)
- WorldState before the action
- WorldState after the action
- Expected postconditions

And produces a verification verdict: VERIFIED, UNVERIFIED, or FAILED.
"""

from __future__ import annotations

import re

from friday.verdict import is_finite as _is_finite

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from friday.actions.result import ActionEvidence, ActionResult, ActionStatus
from friday.perception.world_state import WorldState
from friday.verification.evidence import collect_evidence


class VerificationVerdict(str, Enum):
    """Result of verification."""

    VERIFIED = "verified"        # Action succeeded and evidence confirms it
    UNVERIFIED = "unverified"    # Action may have succeeded but no evidence
    FAILED = "failed"            # Evidence shows action did not achieve goal
    INCONCLUSIVE = "inconclusive"  # Cannot determine (perception unavailable)


@dataclass
class VerificationResult:
    """Detailed verification outcome."""

    verdict: VerificationVerdict
    evidence: ActionEvidence
    reason: str = ""
    confidence: float = 0.0  # 0-1 confidence in verdict
    repair_hints: List[str] = None

    def __post_init__(self):
        if not isinstance(self.verdict, VerificationVerdict):
            # Unknown verdict is inconclusive, never verified.
            try:
                self.verdict = VerificationVerdict(self.verdict)
            except Exception:  # noqa: BLE001
                self.verdict = VerificationVerdict.INCONCLUSIVE
        confidence = self.confidence
        if isinstance(confidence, bool) or not isinstance(
                confidence, (int, float)) or not _is_finite(confidence):
            confidence = 0.0
        self.confidence = float(min(1.0, max(0.0, confidence)))
        try:
            from friday.secrets_text import redact
            self.reason = redact(str(self.reason))[:300]
        except Exception:  # noqa: BLE001
            self.reason = "[withheld]"
        if not isinstance(self.repair_hints, list):
            self.repair_hints = []
        try:
            from friday.secrets_text import redact as _redact_hint
            self.repair_hints = [
                _redact_hint(h)[:100] if isinstance(h, str) else ""
                for h in self.repair_hints[:20]]
        except Exception:  # noqa: BLE001
            self.repair_hints = []


def _url_matches_target(target_url: Any, after_url: Any) -> bool:
    """Host-exact (or subdomain) URL match; substring is spoofable.

    ``bank.example`` inside ``bank.example.evil.com`` or a query
    string is not navigation to the target.
    """
    if not isinstance(target_url, str) or not target_url.strip() \
            or not isinstance(after_url, str) or not after_url.strip():
        return False
    from urllib.parse import urlsplit
    target = target_url.strip()
    parsed_after = urlsplit(after_url.strip())
    # Only a real web navigation counts, whatever shape the
    # target was written in (javascript://host is not it).
    if parsed_after.scheme.lower() not in ("http", "https"):
        return False
    if parsed_after.username or parsed_after.password:
        return False
    after_host = (parsed_after.hostname or "").lower().rstrip(".")
    if not after_host:
        return False
    if "://" in target:
        parsed_target = urlsplit(target)
        target_host = (parsed_target.hostname or "").lower().rstrip(".")
        target_path = parsed_target.path or ""
        # Scheme downgrade / different port is a different origin.
        if parsed_after.scheme.lower() != parsed_target.scheme.lower():
            return False
        if parsed_after.username or parsed_after.password \
                or parsed_target.username or parsed_target.password:
            return False
        try:
            defaults = {"http": 80, "https": 443}
            after_port = parsed_after.port or defaults.get(
                parsed_after.scheme.lower())
            target_port = parsed_target.port or defaults.get(
                parsed_target.scheme.lower())
            if after_port != target_port:
                return False
        except ValueError:
            return False
    else:
        parsed_target = urlsplit("//" + target)
        target_host = (parsed_target.hostname or "").lower().rstrip(".")
        target_path = parsed_target.path or ""
    if not target_host:
        return False
    if after_host != target_host \
            and not after_host.endswith("." + target_host):
        return False
    if target_path and target_path != "/":
        after_path = parsed_after.path or ""
        # Dot segments resolve elsewhere: /login/../admin is
        # not under /login however it is spelled.
        from urllib.parse import unquote as _unquote
        segments = _unquote(after_path).replace(
            "\\", "/").split("/")
        if ".." in segments or "." in segments:
            return False
        if not (after_path == target_path or after_path.startswith(
                target_path.rstrip("/") + "/")):
            return False
    target_query = parsed_target.query
    if target_query and parsed_after.query != target_query:
        return False
    return True


class ActionVerifier:
    """Verifies action outcomes by comparing before/after WorldState.

    Registers verification strategies per action type.
    Falls back to generic hash-based verification when no
    specific strategy exists.

    Usage:
        verifier = ActionVerifier()
        result = verifier.verify(
            action_type="click",
            target="Submit button",
            before=world_state_before,
            after=world_state_after,
        )
        if result.verdict == VerificationVerdict.VERIFIED:
            # Action confirmed successful
    """

    def __init__(self) -> None:
        self._strategies: Dict[str, Callable] = {
            "click": self._verify_click,
            "type": self._verify_type,
            "navigate": self._verify_navigate,
            "open_url": self._verify_navigate,
            "scroll": self._verify_scroll,
            "focus": self._verify_focus,
            "dismiss_dialog": self._verify_dismiss,
            "login": self._verify_login,
            # App launches need the target app's own window as
            # evidence: generic state-hash change (cursor move,
            # screenshot churn on a live Windows desktop) once
            # verified a dry-run launch that opened nothing.
            "open_app": self._verify_open_app,
            "launch_app": self._verify_open_app,
            "open_application": self._verify_open_app,
            "launch_application": self._verify_open_app,
        }

    def register_strategy(
        self, action_type: str, strategy: Callable
    ) -> None:
        """Register a custom verification strategy for an action type."""
        if not isinstance(action_type, str) or not callable(strategy):
            raise ValueError("strategy needs a name and a callable")
        key = action_type.strip().lower()
        if not key or len(key) > 100 or key in self._strategies:
            # Overwriting a built-in verifier with a fabricated
            # VERIFIED strategy is not registration.
            raise ValueError("strategy name invalid or already registered")
        if len(self._strategies) >= 100:
            raise ValueError("strategy registry cap reached")
        self._strategies[key] = strategy

    def verify(
        self,
        action_type: str,
        target: str,
        before: WorldState,
        after: WorldState,
        expected: Optional[Dict[str, Any]] = None,
    ) -> VerificationResult:
        """Verify an action outcome.

        Args:
            action_type: Type of action performed (click, type, navigate, etc.)
            target: What the action was targeting
            before: WorldState before action
            after: WorldState after action
            expected: Optional expected postconditions

        Returns:
            VerificationResult with verdict and evidence
        """
        evidence = collect_evidence(before, after)
        if not isinstance(before, WorldState) \
                or not isinstance(after, WorldState):
            return VerificationResult(
                verdict=VerificationVerdict.INCONCLUSIVE,
                evidence=evidence,
                reason="unknown before/after snapshot",
                confidence=0.0)
        if expected is not None and not isinstance(expected, dict):
            # Malformed postconditions are unknown, never
            # silently dropped into a state-change verdict.
            return VerificationResult(
                verdict=VerificationVerdict.INCONCLUSIVE,
                evidence=evidence,
                reason="malformed expected postconditions",
                confidence=0.0)
        if not isinstance(expected, dict):
            expected = {}

        # Use specific strategy if available
        strategy = self._strategies.get(
            action_type.strip().lower()[:100]
            if isinstance(action_type, str) else "")
        if strategy:
            try:
                result = strategy(target, before, after, evidence, expected)
            except Exception:  # noqa: BLE001 - strategy failure: unknown
                return VerificationResult(
                    verdict=VerificationVerdict.INCONCLUSIVE,
                    evidence=evidence,
                    reason="verification strategy failed",
                    confidence=0.0)
            if not isinstance(result, VerificationResult):
                return VerificationResult(
                    verdict=VerificationVerdict.INCONCLUSIVE,
                    evidence=evidence,
                    reason="verification strategy returned unknown result",
                    confidence=0.0)
            # Re-sanitise: a strategy may have mutated fields after
            # construction (verdict="verified", confidence=NaN).
            return VerificationResult(
                verdict=result.verdict
                if isinstance(result.verdict, VerificationVerdict)
                else VerificationVerdict.INCONCLUSIVE,
                evidence=evidence,
                reason=result.reason,
                confidence=result.confidence,
                repair_hints=result.repair_hints)

        # Fall back to generic verification
        return self._verify_generic(target, before, after, evidence, expected)

    def verify_action_result(
        self,
        result: ActionResult,
        before: WorldState,
        after: WorldState,
    ) -> ActionResult:
        """Enhance an ActionResult with verification evidence.

        Takes an existing ActionResult and upgrades it with
        before/after evidence. Returns a new ActionResult with
        the evidence attached.
        """
        evidence = collect_evidence(before, after)

        verification = self.verify(
            action_type=result.action_type,
            target=result.target,
            before=before,
            after=after,
        )

        # Update the result with verification data
        result.evidence = evidence
        if verification.verdict == VerificationVerdict.VERIFIED \
                and result.status == ActionStatus.SUCCESS:
            result.status = ActionStatus.SUCCESS
        elif verification.verdict in (VerificationVerdict.FAILED, VerificationVerdict.UNVERIFIED, VerificationVerdict.INCONCLUSIVE):
            if result.status == ActionStatus.SUCCESS:
                result.status = ActionStatus.NEEDS_REPAIR
                result.error = verification.reason
                result.repair_hints = verification.repair_hints

        return result

    # --- Specific Verification Strategies ---

    def _verify_click(
        self,
        target: str,
        before: WorldState,
        after: WorldState,
        evidence: ActionEvidence,
        expected: Optional[Dict] = None,
    ) -> VerificationResult:
        """Verify a click action succeeded."""
        # A successful click should change something
        if evidence.state_changed is True:
            # Check if we see expected changes
            if evidence.url_changed is True or evidence.window_changed is True or evidence.focus_changed is True:
                return VerificationResult(
                    verdict=VerificationVerdict.VERIFIED,
                    evidence=evidence,
                    reason="Click produced observable state change",
                    confidence=0.85,
                )

            if evidence.text_appeared:
                return VerificationResult(
                    verdict=VerificationVerdict.VERIFIED,
                    evidence=evidence,
                    reason="New text appeared after click",
                    confidence=0.8,
                )

            # Hash changed but no specific signal — likely worked
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="State hash changed after click",
                confidence=0.6,
            )

        # No state change after click — suspicious
        return VerificationResult(
            verdict=VerificationVerdict.UNVERIFIED,
            evidence=evidence,
            reason="No observable state change after click",
            confidence=0.3,
            repair_hints=["retry_click", "check_element_exists", "scroll_to_element"],
        )

    def _verify_type(
        self,
        target: str,
        before: WorldState,
        after: WorldState,
        evidence: ActionEvidence,
        expected: Optional[Dict] = None,
    ) -> VerificationResult:
        """Verify a type/input action succeeded."""
        # Check if the typed text appears in the after state
        typed_text = (expected or {}).get("typed_text", "")
        if not isinstance(typed_text, str):
            typed_text = ""

        if typed_text:
            if after.contains_text(typed_text) is True:
                return VerificationResult(
                    verdict=VerificationVerdict.VERIFIED,
                    evidence=evidence,
                    reason="Typed text found in state",
                    confidence=0.9,
                )
            # Expected text absent: a generic state change does
            # not prove this text was entered.
            return VerificationResult(
                verdict=VerificationVerdict.UNVERIFIED,
                evidence=evidence,
                reason="Expected typed text not found in state",
                confidence=0.2,
                repair_hints=["check_focus", "click_input_first",
                              "retype"],
            )

        # Check for focus change (input field was focused)
        if evidence.focus_changed is True and evidence.state_changed is True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Focus changed and state updated after typing",
                confidence=0.7,
            )

        if evidence.state_changed is True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="State changed after typing",
                confidence=0.6,
            )

        return VerificationResult(
            verdict=VerificationVerdict.UNVERIFIED,
            evidence=evidence,
            reason="No evidence that text was entered",
            confidence=0.2,
            repair_hints=["check_focus", "click_input_first", "retype"],
        )

    def _verify_navigate(
        self,
        target: str,
        before: WorldState,
        after: WorldState,
        evidence: ActionEvidence,
        expected: Optional[Dict] = None,
    ) -> VerificationResult:
        """Verify a navigation action succeeded."""
        target_url = (expected or {}).get("url", target)

        # Best case: URL changed to expected target
        if evidence.url_changed is True and after.browser_url:
            if _url_matches_target(target_url, after.browser_url):
                return VerificationResult(
                    verdict=VerificationVerdict.VERIFIED,
                    evidence=evidence,
                    reason="URL changed to target",
                    confidence=0.95,
                )
            if isinstance(target_url, str) and target_url:
                # Changed, but not to the expected target: that
                # is not verified navigation to the target.
                return VerificationResult(
                    verdict=VerificationVerdict.UNVERIFIED,
                    evidence=evidence,
                    reason="URL changed but not to expected target",
                    confidence=0.3,
                    repair_hints=["check_redirect", "wait_for_load"],
                )
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="URL changed after navigation",
                confidence=0.7,
            )

        # Window changed (maybe opened new browser)
        if evidence.window_changed is True:
            after_title = after.active_window.title if after.active_window else ""
            _tokens = set(re.findall(
                r"[a-z0-9]+", after_title.lower()))
            if _tokens & {"chrome", "firefox", "edge"}:
                return VerificationResult(
                    verdict=VerificationVerdict.VERIFIED,
                    evidence=evidence,
                    reason="Browser window now active",
                    confidence=0.6,
                )

        return VerificationResult(
            verdict=VerificationVerdict.UNVERIFIED,
            evidence=evidence,
            reason="No URL or window change detected after navigation",
            confidence=0.2,
            repair_hints=["check_browser_open", "retry_navigation", "wait_for_load"],
        )

    def _verify_scroll(
        self,
        target: str,
        before: WorldState,
        after: WorldState,
        evidence: ActionEvidence,
        expected: Optional[Dict] = None,
    ) -> VerificationResult:
        """Verify a scroll action succeeded."""
        # Scrolling should change the visible content
        if evidence.screenshot_changed is True or evidence.state_changed is True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Screen content changed after scroll",
                confidence=0.7,
            )

        # If target text is now visible, scroll worked
        if isinstance(target, str) and target \
                and after.contains_text(target) is True and \
                before.contains_text(target) is not True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Target text now visible after scroll",
                confidence=0.9,
            )

        return VerificationResult(
            verdict=VerificationVerdict.UNVERIFIED,
            evidence=evidence,
            reason="No visible content change after scroll",
            confidence=0.4,
            repair_hints=["scroll_more", "check_scrollable"],
        )

    def _verify_focus(
        self,
        target: str,
        before: WorldState,
        after: WorldState,
        evidence: ActionEvidence,
        expected: Optional[Dict] = None,
    ) -> VerificationResult:
        """Verify a focus/window-switch action succeeded."""
        if evidence.window_changed is True:
            after_title = after.active_window.title if after.active_window else ""
            if target and isinstance(target, str) and \
                    re.search(
                        r"(?<![a-z0-9])" + re.escape(
                            target.strip().lower())
                        + r"(?![a-z0-9])",
                        after_title.lower()):
                return VerificationResult(
                    verdict=VerificationVerdict.VERIFIED,
                    evidence=evidence,
                    reason="Expected window focused",
                    confidence=0.95,
                )
            if target:
                return VerificationResult(
                    verdict=VerificationVerdict.UNVERIFIED,
                    evidence=evidence,
                    reason="Window changed but not to expected target",
                    confidence=0.3,
                    repair_hints=["retry_focus", "find_window"],
                )
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Window changed after focus attempt",
                confidence=0.7,
            )

        return VerificationResult(
            verdict=VerificationVerdict.UNVERIFIED,
            evidence=evidence,
            reason="No window change detected after focus attempt",
            confidence=0.2,
            repair_hints=["retry_focus", "find_window", "alt_tab"],
        )

    def _verify_dismiss(
        self,
        target: str,
        before: WorldState,
        after: WorldState,
        evidence: ActionEvidence,
        expected: Optional[Dict] = None,
    ) -> VerificationResult:
        """Verify a dialog dismissal succeeded."""
        # Dialog should no longer show error/consent keywords
        if before.derived.possible_error_dialog is True and after.derived.possible_error_dialog is not True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Error dialog no longer detected",
                confidence=0.85,
            )

        if before.derived.possible_consent_dialog is True and after.derived.possible_consent_dialog is not True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Consent dialog no longer detected",
                confidence=0.85,
            )

        if evidence.state_changed is True and evidence.text_disappeared:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Dialog text disappeared",
                confidence=0.75,
            )

        return VerificationResult(
            verdict=VerificationVerdict.UNVERIFIED,
            evidence=evidence,
            reason="Dialog may still be present",
            confidence=0.3,
            repair_hints=["press_escape", "click_away", "find_close_button"],
        )

    def _verify_login(
        self,
        target: str,
        before: WorldState,
        after: WorldState,
        evidence: ActionEvidence,
        expected: Optional[Dict] = None,
    ) -> VerificationResult:
        """Verify a login action succeeded."""
        # Login screen should disappear
        if before.derived.possible_login_screen is True and after.derived.possible_login_screen is not True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Login screen no longer detected",
                confidence=0.9,
            )

        # URL changed away from login page
        if evidence.url_changed is True and before.browser_url and after.browser_url:
            def _login_path(url):
                from urllib.parse import urlsplit as _split
                parts = [p for p in _split(url).path.lower()
                         .replace("-", "_").split("/") if p]
                return any(p in ("login", "signin", "sign_in",
                                 "auth", "authenticate")
                           for p in parts)
            if _login_path(before.browser_url) and \
                    not _login_path(after.browser_url):
                return VerificationResult(
                    verdict=VerificationVerdict.VERIFIED,
                    evidence=evidence,
                    reason="Navigated away from login page",
                    confidence=0.85,
                )

        if after.derived.possible_error_dialog is True:
            return VerificationResult(
                verdict=VerificationVerdict.FAILED,
                evidence=evidence,
                reason="Error detected after login attempt",
                confidence=0.8,
                repair_hints=["check_credentials", "retry_login", "handle_captcha"],
            )

        return VerificationResult(
            verdict=VerificationVerdict.UNVERIFIED,
            evidence=evidence,
            reason="Cannot confirm login success",
            confidence=0.3,
            repair_hints=["wait_for_redirect", "check_page_content"],
        )

    # Process/title spellings for well-known apps whose window
    # identity differs from the spoken name (edge -> msedge.exe,
    # vscode -> Code.exe, terminal -> WindowsTerminal.exe).
    _APP_ALIASES = {
        "edge": {"edge", "msedge"},
        "vscode": {"vscode", "code"},
        "code": {"code", "vscode"},
        "terminal": {"terminal", "windowsterminal", "wt"},
        "calculator": {"calculator", "calc"},
        "calc": {"calc", "calculator"},
        "paint": {"paint", "mspaint"},
        "settings": {"settings", "systemsettings"},
        "explorer": {"explorer"},
        "chrome": {"chrome"},
        "firefox": {"firefox"},
        "spotify": {"spotify"},
        "notepad": {"notepad"},
    }

    def _verify_open_app(
        self,
        target: str,
        before: WorldState,
        after: WorldState,
        evidence: ActionEvidence,
        expected: Optional[Dict] = None,
    ) -> VerificationResult:
        """Verify an app launch from the target window itself.

        Ambient state change is not launch evidence: on a live
        desktop the screenshot hash and cursor change between
        snapshots without anything opening.  Verified only when
        the after-window's process/title identity names the
        target app and the window observably changed (a launch
        of an already-foreground app leaves no observable
        change and stays honestly unverified, like focus)."""
        app = ""
        if isinstance(expected, dict):
            for key in ("app", "application", "process",
                        "window_title"):
                value = expected.get(key)
                if isinstance(value, str) and value.strip():
                    app = value
                    break
        if not app and isinstance(target, str):
            app = target
        tokens = [t for t in re.findall(
            r"[a-z0-9]+", app.lower())
            if t not in ("open", "launch", "start", "run",
                         "the", "app", "application", "please",
                         "window")]
        if not tokens:
            return VerificationResult(
                verdict=VerificationVerdict.UNVERIFIED,
                evidence=evidence,
                reason="No target app named for launch",
                confidence=0.2,
                repair_hints=["check_app_name", "re_observe"])
        wanted = set()
        for token in tokens:
            wanted |= self._APP_ALIASES.get(token, {token})
        joined = "".join(tokens)
        wanted.add(joined)

        def _window_tokens(state):
            window = state.active_window
            if window is None:
                return set()
            process = getattr(window, "process_name", "")
            process = process if isinstance(process, str) else ""
            stem = re.sub(r"[^a-z0-9]", "",
                          process.lower().removesuffix(".exe"))
            # A real process name is the identity: a Notepad
            # window titled "chrome.txt" is not Chrome.  Only
            # generic Windows hosts (Calculator runs under
            # ApplicationFrameHost) fall back to the title.
            generic_hosts = {
                "applicationframehost", "shellexperiencehost",
                "startmenuexperiencehost", "textinputhost",
                "dllhost", "rundll32", "svchost", ""}
            values = [process,
                      getattr(window, "class_name", "")]
            if stem in generic_hosts:
                values.append(getattr(window, "title", ""))
            parts = []
            for value in values:
                if isinstance(value, str):
                    parts.extend(re.findall(
                        r"[a-z0-9]+", value.lower()))
                    parts.append(re.sub(
                        r"[^a-z0-9]", "", value.lower()))
            return set(parts)

        after_tokens = _window_tokens(after)
        # Every spoken token (or its alias) must be present:
        # "visual studio code" is not verified by any window
        # merely containing "code" in a document title, and a
        # single-token app needs that token/alias as identity.
        matched = bool(after_tokens) and all(
            bool(self._APP_ALIASES.get(token, {token})
                 & after_tokens)
            or joined in after_tokens
            for token in tokens)
        if matched and evidence.window_changed is True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Target app window now active",
                confidence=0.9)
        # Browser lane: a newly connected browser session for a
        # browser target is launch evidence even when desktop
        # window perception names no process.
        if wanted & {"chrome", "edge", "msedge", "firefox"} \
                and after.browser_connected is True \
                and before.browser_connected is not True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="Browser session connected after launch",
                confidence=0.8)
        if matched:
            reason = ("Target app window already active; "
                      "no observable launch")
        elif after.active_window is not None:
            reason = "Active window is not the target app"
        else:
            reason = "No target app window observed"
        return VerificationResult(
            verdict=VerificationVerdict.UNVERIFIED,
            evidence=evidence,
            reason=reason,
            confidence=0.3,
            repair_hints=["check_app_open", "wait_for_window",
                          "re_observe"])

    def _verify_generic(
        self,
        target: str,
        before: WorldState,
        after: WorldState,
        evidence: ActionEvidence,
        expected: Optional[Dict] = None,
    ) -> VerificationResult:
        """Generic verification based on state hash change."""
        if evidence.has_evidence is True:
            return VerificationResult(
                verdict=VerificationVerdict.VERIFIED,
                evidence=evidence,
                reason="State changed after action",
                confidence=0.5,
            )

        return VerificationResult(
            verdict=VerificationVerdict.UNVERIFIED,
            evidence=evidence,
            reason="No observable state change",
            confidence=0.2,
            repair_hints=["retry", "check_preconditions"],
        )
