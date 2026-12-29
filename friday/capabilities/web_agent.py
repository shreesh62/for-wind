"""Generic web agent — observe → decide → act, on ANY site, ZERO hardcoding.

This is the answer to "don't hardcode Gmail/WhatsApp/etc." There is NO
site-specific logic. The loop is:

    1. OBSERVE   — read the live page's interactive elements (links, buttons,
                   inputs) with indices.
    2. DECIDE    — the LLM sees the goal + the current elements + history and
                   chooses ONE atomic next action (click N / type into N /
                   press key / navigate / done).
    3. ACT       — execute that single action via the browser controller.
    4. Repeat until the LLM says the goal is achieved (or step budget hit).

Because the LLM reasons over the ACTUAL live DOM each step, the same loop
handles Gmail, Instagram, YouTube, a bank, an unfamiliar site — anything a
human could operate by looking and clicking. New sites need no new code.

This composes the existing pieces (BrowserController.observe_interactive /
click_index / fill_index / press / navigate) under LLM control. It is the
capability the planner invokes for "operate a website" requirements.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _ok(result) -> bool:
    """Only an explicit, uncontradicted ok:True is success.

    Partial landed-unknown shapes (settle_error, verified
    False, partial) stay ok; an error/status/code beside
    ok:True is a contradiction, never clean success."""
    if not isinstance(result, dict) or result.get("ok") is not True:
        return False
    if result.get("error") not in (None, "", False):
        return False
    status = result.get("status")
    if isinstance(status, str) and status.strip().lower() \
            .replace("-", "_").replace(" ", "_") in (
            "failed", "failure", "error", "pending", "queued",
            "draft", "scheduled", "processing", "in_progress",
            "blocked", "cancelled", "canceled", "unknown",
            "not_sent", "undelivered", "incomplete"):
        return False
    for key in ("http_status", "status_code"):
        code = result.get(key)
        if code is not None and not (
                isinstance(code, (int, float))
                and not isinstance(code, bool)
                and 100 <= code < 400):
            return False
    if result.get("failed") not in (None, False, "", "false"):
        return False
    return True


def _text(value, limit: int = 500) -> str:
    return value[:limit] if isinstance(value, str) else ""


_ALLOWED_KEYS = frozenset({
    "Enter", "Tab", "Escape", "Backspace", "Delete", "Space",
    "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight",
    "PageUp", "PageDown", "Home", "End"})
_ALLOWED_DIRECTIONS = frozenset({"down", "up", "top", "bottom"})


def _shot_usable(shot) -> bool:
    """A screenshot is bytes/text or an image-bearing object
    with positive dimensions; empty/malformed is unknown."""
    if isinstance(shot, (bytes, bytearray, str)):
        return bool(shot)
    if shot is None:
        return False
    image = getattr(shot, "image", None)
    width = getattr(shot, "width", None)
    height = getattr(shot, "height", None)
    if image is not None and isinstance(width, int) \
            and not isinstance(width, bool) \
            and isinstance(height, int) \
            and not isinstance(height, bool) \
            and width > 0 and height > 0:
        return True
    size = getattr(image, "size", None)
    return image is not None and isinstance(size, (tuple, list)) \
        and len(size) >= 2 and all(
            isinstance(v, int) and not isinstance(v, bool)
            and v > 0 for v in size[:2])


def _index(value) -> int:
    return value if isinstance(value, int) and not isinstance(
        value, bool) and 0 <= value <= 10000 else -1


SYSTEM_PROMPT = (
    "You are operating a web browser to accomplish a user's goal, like a human "
    "looking at the screen and clicking. You are given the GOAL, the current "
    "page URL/title, a numbered list of INTERACTIVE elements on the page, and a "
    "short history of what you've done.\n\n"
    "Choose the SINGLE next action. Respond ONLY with a JSON object:\n"
    '  {"action": "click", "index": N, "why": "..."}\n'
    '  {"action": "type", "index": N, "text": "...", "why": "..."}\n'
    '  {"action": "press", "key": "Enter", "why": "..."}\n'
    '  {"action": "scroll", "direction": "down", "why": "reveal more results"}\n'
    '  {"action": "navigate", "url": "https://...", "why": "..."}\n'
    '  {"action": "click_vision", "describe": "the blue Send button at bottom right", "why": "..."}\n'
    '  {"action": "done", "why": "goal achieved because ..."}\n'
    '  {"action": "stuck", "why": "cannot proceed because ..."}\n\n'
    "Rules: prefer clicking by index from the list (most reliable). Elements "
    "marked (off-screen) need a 'scroll' first, or just click them (the system "
    "scrolls them into view). Use 'scroll' (direction down/up/top/bottom) to "
    "reveal content/elements not yet listed. Use 'click_vision' ONLY when the "
    "target is visible but NOT in the element list (canvas/icon/custom widget). "
    "Use 'done' only when the goal is actually complete. Use 'stuck' if blocked "
    "(login wall, captcha). One action only."
)


@dataclass
class WebAgentResult:
    """Outcome of running the generic web agent toward a goal."""

    goal: str
    achieved: bool = False
    steps_taken: int = 0
    final_url: str = ""
    # True when final_url is "" because the URL could not be read
    # (empty shape + last_error), not because there is no page.
    final_url_unknown: bool = False
    history: List[str] = field(default_factory=list)
    stuck_reason: str = ""

    def __post_init__(self):
        # Only exact True is achieved; unknown final-url state
        # stays unknown-side, never a known-clean page.
        self.achieved = self.achieved is True and not (
            isinstance(self.stuck_reason, str)
            and self.stuck_reason.strip())
        self.final_url_unknown = self.final_url_unknown is not False
        self.goal = self.goal[:4000] if isinstance(self.goal, str) else ""
        self.final_url = self.final_url[:4000] \
            if isinstance(self.final_url, str) else ""
        self.stuck_reason = self.stuck_reason[:1000] \
            if isinstance(self.stuck_reason, str) else ""
        self.history = [v[:1000] for v in self.history
                        if isinstance(v, str)][:200] \
            if isinstance(self.history, (list, tuple)) else []
        if isinstance(self.steps_taken, bool) or not isinstance(
                self.steps_taken, int) or self.steps_taken < 0:
            self.steps_taken = 0


class WebAgent:
    """LLM-driven observe→decide→act loop over a live browser. No hardcoding."""

    def __init__(self, browser_controller, model_router, *, max_steps: int = 12,
                 vision=None) -> None:
        self._browser = browser_controller
        self._router = model_router
        if isinstance(max_steps, bool) or not isinstance(max_steps, int):
            max_steps = 12
        self._max_steps = max(0, min(max_steps, 100))
        # Vision fallback (ADR-014): used only when DOM can't resolve a target.
        self.vision_error = ""
        if vision is None and model_router is not None:
            try:
                from friday.perception.vision import VisionPerception
                vision = VisionPerception(model_router=model_router)
                self.vision_error = ""
            except Exception as exc:
                vision = None
                self.vision_error = type(exc).__name__
        self._vision = vision

    def run(self, goal: str, evidence=None) -> WebAgentResult:
        goal = goal[:4000] if isinstance(goal, str) else ""
        result = WebAgentResult(goal=goal)
        if not goal.strip():
            result.stuck_reason = "empty goal; nothing to achieve"
            return result
        if self._browser is None or getattr(
                self._browser, "available", False) is not True:
            result.stuck_reason = "no browser available"
            return result
        if not self._router:
            result.stuck_reason = "no model router for decision-making"
            return result

        from friday.browser_unknown import (
            landed_unknown, last_error_of, read_text_unknown,
            result_notes, typed, url_unknown)
        from friday.verification.screenshot_evidence import (
            capture_browser_screenshot, is_blocked_page,
        )

        last_action_summary = "(none)"
        repeat_count = 0
        prev_signature = ""
        # Signature of a consequential action that LANDED but whose
        # settle/verify/change outcome is unknown.  Repeating it
        # would risk a duplicate click/send/type, so a repeat stops
        # honestly instead of re-executing.
        landed_unknown_sig = ""
        last_fill_state = ""  # "verified" | "not_landed" | "unknown"
        # Read-back law: "done" is a model claim, not evidence.
        # It counts as achieved only after a known-clean
        # re-observation following an executed action.  That
        # re-observation is also what resolves a landed-
        # unknown outcome (changed/settle unknown): the click
        # landed, the next clean look is the read-back, and a
        # reasoned done on it is achieved -- never a duplicate
        # click to "make sure".  A first-step done (nothing
        # acted, nothing read back) is unverified, and a
        # navigate that landed on a refused URL never counts.
        awaiting_readback = False
        refused_landing_sig = ""
        readback_verified = False

        for step in range(self._max_steps):
            try:
                obs = self._browser.observe_interactive()
            except Exception as exc:  # noqa: BLE001 - unknown, not empty
                obs = {"ok": False, "elements": [],
                       "error": f"observe unknown: {typed(exc)}"}
            if not isinstance(obs, dict):
                obs = {"ok": False, "elements": [],
                       "error": f"observe unknown: {type(obs).__name__}, not dict"}
            if not _ok(obs) or not obs.get("elements"):
                # DOM observation failed or returned empty (common on SPAs that
                # render inside shadow DOM / canvas / iframes). Fall back to
                # screenshot + VLM vision to see what's on screen and act via
                # coordinates — the desktop-agent approach.
                dom_error = obs.get("error") or last_error_of(self._browser)
                obs = self._observe_via_screenshot(result)
                if not obs:
                    detail = result.history[-1] if result.history else ""
                    result.stuck_reason = (
                        "observe failed: DOM "
                        + (f"unknown ({dom_error})" if dom_error
                           else "empty")
                        + " and screenshot fallback unknown"
                        + (f" ({detail})" if detail else ""))
                    break

            elements = obs.get("elements", [])
            if isinstance(elements, list):
                elements = [e for e in elements[:200]
                            if isinstance(e, dict)]
            if not isinstance(elements, list):
                result.stuck_reason = (
                    f"observe unknown: elements is "
                    f"{type(elements).__name__}, not list")
                break
            url, title = obs.get("url", ""), obs.get("title", "")
            if not isinstance(url, str):
                url = ""
            if not isinstance(title, str):
                title = ""

            # Block detection (captcha/login wall) — pause for the human, then honest stop.
            page_text, text_unknown = "", None
            if hasattr(self._browser, "read_text"):
                try:
                    page_text = self._browser.read_text(1500) or ""
                except Exception as exc:  # noqa: BLE001
                    text_unknown = f"text unknown: {typed(exc)}"
                else:
                    text_unknown = read_text_unknown(
                        self._browser, page_text)
            else:
                text_unknown = "text unknown: controller has no read_text()"
            if not isinstance(page_text, str):
                page_text = ""
            if is_blocked_page(page_text, url, title):
                # Wait for the human to clear the wall in their Chrome window
                from friday.capabilities.verification_wall import (
                    wait_for_human_verification)
                cleared = wait_for_human_verification(
                    self._browser, timeout=20.0)
                if cleared is True:
                    result.history.append("captcha: cleared by human")
                    continue  # page moved past captcha, re-observe
                shot = capture_browser_screenshot(
                    self._browser, label="webagent_blocked")
                if evidence is not None and getattr(shot, 'is_real', False) is True:
                    evidence.add_screenshot(shot.path, shot.size, "webagent_blocked")
                result.stuck_reason = "verification/login wall encountered"
                break
            # Empty text/url with last_error set is UNKNOWN, not a
            # clean page: never decide (least of all "done") blind.
            url_note = obs.get("url_error") or url_unknown(
                self._browser, url)
            if text_unknown or url_note:
                result.stuck_reason = (
                    "page state unknown, cannot verify no wall / "
                    f"goal state: {text_unknown or url_note}")
                break

            if awaiting_readback:
                readback_verified = True
                awaiting_readback = False
            # The model is shown elements[:100] (see _decide);
            # index validation and dispatch use that same
            # shown set, never the wider observed list.
            shown_elements = elements[:100]
            decision = self._decide(goal, url, title, shown_elements,
                                    result.history, last_action_summary)
            if not isinstance(decision, dict):
                decision = {"action": "stuck",
                            "why": "decision unknown: not a dict"}
            # Model output is untrusted input: sanitise every field
            # before it can reach a browser action or history.
            action = _text(decision.get("action"), 50).strip().lower() or "stuck"
            # A truncated type/navigate payload must never be
            # executed as if it were the whole instruction.
            if (isinstance(decision.get("text"), str)
                    and len(decision["text"]) > 10000) or \
                    (isinstance(decision.get("url"), str)
                     and len(decision["url"]) > 8192):
                result.stuck_reason = (
                    "decision payload too long; refusing to "
                    "execute a truncated action")
                break
            # Key/direction spelling is model variation, not
            # a different instruction: "enter"/"Down" mean
            # Enter/down.  Unknown values still refuse below.
            _key_raw = _text(decision.get("key"), 100).strip()
            _key_canon = {k.lower(): k for k in _ALLOWED_KEYS}
            decision = {
                "action": action,
                "index": _index(decision.get("index")),
                "text": _text(decision.get("text"), 10000),
                "key": _key_canon.get(_key_raw.lower(),
                                      _key_raw) or "Enter",
                "url": _text(decision.get("url"), 8192),
                "direction": _text(
                    decision.get("direction"), 20
                ).strip().lower() or "down",
                "describe": _text(decision.get("describe"), 500),
                "why": _text(decision.get("why"), 500),
            }

            # Model-chosen targets/keys are bounded by what was
            # observed: an index that is not on the page, a
            # free-form key chord, or an unknown scroll direction
            # is refused, never executed blind.
            _indices = [e.get("index") for e in shown_elements
                        if isinstance(e, dict)]
            if action in ("click", "type") and \
                    _indices.count(decision["index"]) != 1:
                result.stuck_reason = (
                    "decision index not uniquely in observed elements; "
                    "refusing to act on an unobserved target")
                break
            if action == "type" and not decision["text"].strip():
                result.stuck_reason = "type decision has no text"
                break
            if action == "press" and \
                    decision["key"] not in _ALLOWED_KEYS:
                result.stuck_reason = (
                    "press key not in the allowed key set; "
                    "refusing a free-form key chord")
                break
            if action == "scroll" and \
                    decision["direction"] not in _ALLOWED_DIRECTIONS:
                result.stuck_reason = "scroll direction unknown"
                break
            if action == "click_vision" and \
                    not decision["describe"].strip():
                result.stuck_reason = "click_vision has no target"
                break

            # Anti-loop: if the LLM repeats the same action+target with no page
            # change, force progress (a typed search box almost always needs
            # Enter; otherwise stop honestly).
            sig_text = decision.get("text", "")
            import hashlib as _hashlib
            _sig_hash = _hashlib.sha256(
                sig_text.encode("utf-8", "replace")
                if isinstance(sig_text, str) else b"").hexdigest()
            signature = (f"{action}:{decision.get('index')}:"
                         f"{_sig_hash}"
                         f":{decision.get('describe', '')}:{url}")
            if signature == prev_signature:
                repeat_count += 1
            else:
                repeat_count = 0
            prev_signature = signature

            if repeat_count >= 1 and signature == landed_unknown_sig:
                result.stuck_reason = (
                    f"repeated '{action}' after it landed with unknown "
                    "settle/verify outcome; not re-executing "
                    "(duplicate risk)")
                break
            if repeat_count >= 1 and action == "type":
                if last_fill_state == "unknown":
                    result.stuck_reason = (
                        "fill outcome unknown; not retyping or pressing "
                        "Enter (duplicate/send risk)")
                    break
                if last_fill_state == "verified":
                    # Auto-Enter in a message/comment field is
                    # a send the model never chose: stop with
                    # the verified text in place instead.
                    _el = next((e for e in shown_elements
                                if isinstance(e, dict) and
                                e.get("index") ==
                                decision.get("index")), {})
                    _field = str(_el.get("text") or "").lower()
                    if any(w in _field or w in goal.lower()
                           for w in ("message", "comment",
                                     "reply", "chat", "post")):
                        result.stuck_reason = (
                            "typed and verified; not "
                            "auto-submitting a message-like "
                            "field (send risk)")
                        break
                    # We already typed this and verified it; submit
                    # instead of retyping.
                    pr = self._browser.press("Enter")
                    notes = result_notes(pr)
                    if _ok(pr):
                        last_action_summary = (
                            "pressed Enter to submit the typed text"
                            + (f" ({'; '.join(notes)}; do not press "
                               "again)" if notes else ""))
                        if landed_unknown(pr):
                            landed_unknown_sig = signature
                    else:
                        err = (pr.get("error") if isinstance(pr, dict)
                               else f"{type(pr).__name__}, not dict")
                        last_action_summary = (
                            f"press Enter failed: {err or 'unknown'}")
                    awaiting_readback = bool(_ok(pr))
                    # A new action voids any earlier read-back:
                    # done after it needs a fresh observation.
                    readback_verified = False
                    result.history.append(
                        "press: Enter (auto-submit after repeated type)")
                    self._record_step_evidence(evidence, step, url)
                    result.steps_taken = step + 1
                    continue
                # Known not-landed: fall through and retype for real.
            if repeat_count >= 2:
                result.stuck_reason = f"repeated '{action}' with no progress"
                break

            result.history.append(f"{action}: {decision.get('why','')[:60]}")

            if action == "done":
                # Reached only on a known-clean observation above,
                # and only with a stated reason: a bare "done"
                # with no why is not evidence of achievement.
                if not decision.get("why", "").strip():
                    result.stuck_reason = (
                        "done claimed with no reason; not achieved")
                    break
                if not readback_verified:
                    result.achieved = False
                    result.stuck_reason = (
                        "done claimed without read-back "
                        "verification; unverified, not achieved")
                    break
                result.achieved = True
                break
            if action == "stuck":
                result.stuck_reason = decision.get("why", "agent stuck")
                break

            # Execute and capture the observable effect for next-step feedback.
            # Any new action voids an earlier read-back: a
            # later "done" must rest on an observation after
            # THIS action, not a stale verified state from
            # before a failed/refused step.
            readback_verified = False
            before_url = url
            action_result: Any = None
            try:
                if action == "navigate":
                    from friday.capabilities.research import (
                        _landed_url_ok)
                    if not _landed_url_ok(decision.get("url", "")):
                        r = {"ok": False, "error":
                             "navigate target refused "
                             "(private/credential/non-http)"}
                    else:
                        r = self._browser.navigate(
                            decision.get("url", ""))
                    action_result = r
                    if _ok(r) and isinstance(r.get("url"), str) \
                            and r.get("url") and not \
                            _landed_url_ok(r.get("url")):
                        landed_unknown_sig = signature
                        refused_landing_sig = signature
                        last_action_summary = (
                            "navigate landed on a refused "
                            "private/credential URL; not "
                            "treating as success, do not repeat")
                    elif _ok(r):
                        notes = result_notes(r)
                        last_action_summary = (
                            f"navigated to {r.get('url') or decision.get('url','')}"
                            + (f" ({'; '.join(notes)})" if notes else ""))
                    else:
                        err = (r.get("error") if isinstance(r, dict)
                               else f"{type(r).__name__}, not dict")
                        last_action_summary = (
                            f"navigate to {decision.get('url','')} "
                            f"failed: {err or 'unknown'}")
                elif action == "click":
                    r = self._browser.click_index(
                        decision.get("index", -1), shown_elements)
                    action_result = r
                    if _ok(r):
                        notes = result_notes(r)
                        last_action_summary = (
                            f"clicked element [{decision.get('index')}]"
                            + (f" ({'; '.join(notes)}; landed, do not "
                               "click again)" if notes else ""))
                    else:
                        err = (r.get("error") if isinstance(r, dict)
                               else f"{type(r).__name__}, not dict")
                        last_action_summary = (
                            f"click element [{decision.get('index')}] "
                            f"failed: {err or 'unknown'}")
                    # Silent no-op escalation: only a KNOWN no-change
                    # may escalate.  changed=False with
                    # changed_unknown/settle_error means the click
                    # landed and its effect is unmeasured; a second
                    # (vision) click could duplicate a send/submit.
                    clicked_el = next(
                        (e for e in shown_elements
                         if isinstance(e, dict)
                         and e.get("index") == decision.get("index")), None)
                    no_op = (_ok(r)
                             and r.get("changed") is False
                             and not landed_unknown(r))
                    if no_op and clicked_el and clicked_el.get("text"):
                        status = self._click_via_vision(
                            clicked_el["text"], result)
                        last_action_summary += (
                            f" (known no change — vision escalation: "
                            f"{status})")
                        if status.startswith("clicked"):
                            action_result = {"ok": True}
                            if "unknown" in status:
                                landed_unknown_sig = signature
                elif action == "click_vision":
                    status = self._click_via_vision(
                        decision.get("describe", ""), result)
                    last_action_summary = (
                        f"vision click '{decision.get('describe','')[:30]}': "
                        f"{status}")
                    if status.startswith("clicked"):
                        # _click_via_vision already recorded any
                        # settle-unknown in history; mark landed so a
                        # repeat cannot blindly re-click.
                        action_result = {"ok": True}
                        if "unknown" in status:
                            landed_unknown_sig = signature
                elif action == "type":
                    fr = self._browser.fill_index(
                        decision.get("index", -1),
                        decision.get("text", ""), shown_elements)
                    action_result = fr
                    if not _ok(fr):
                        err = (fr.get("error") if isinstance(fr, dict)
                               else f"{type(fr).__name__}, not dict")
                        last_fill_state = "unknown"
                        last_action_summary = (
                            f"type into element [{decision.get('index')}] "
                            f"failed/unknown: {err or 'unknown'}; "
                            "re-observe before retyping")
                    elif fr.get("verified") is True:
                        last_fill_state = "verified"
                        last_action_summary = (
                            f"typed {len(decision.get('text',''))} chars "
                            f"into element [{decision.get('index')}] and "
                            "VERIFIED it landed. Now press Enter or "
                            "click a result.")
                    elif fr.get("verify_error") or "verified" not in fr:
                        # Landed value unmeasured: not "did NOT land".
                        last_fill_state = "unknown"
                        last_action_summary = (
                            f"typed into element [{decision.get('index')}] "
                            "but landed value UNKNOWN "
                            f"({fr.get('verify_error') or 'no verified flag'}); "
                            "re-observe, do not retype or submit blind")
                    else:
                        last_fill_state = "not_landed"
                        last_action_summary = (
                            f"tried to type into element "
                            f"[{decision.get('index')}] but the text did "
                            "NOT land (landed value withheld). "
                            "Try a different input element index.")
                elif action == "press":
                    pr = self._browser.press(decision.get("key", "Enter"))
                    action_result = pr
                    if _ok(pr):
                        notes = result_notes(pr)
                        last_action_summary = (
                            f"pressed {decision.get('key','Enter')}"
                            + (f" ({'; '.join(notes)}; landed, do not "
                               "press again)" if notes else ""))
                    else:
                        err = (pr.get("error") if isinstance(pr, dict)
                               else f"{type(pr).__name__}, not dict")
                        last_action_summary = (
                            f"press {decision.get('key','Enter')} "
                            f"failed: {err or 'unknown'}")
                elif action == "scroll":
                    sr = self._browser.scroll(
                        decision.get("direction", "down")) \
                        if hasattr(self._browser, "scroll") \
                        else {"ok": False, "error": "scroll unsupported"}
                    action_result = sr
                    if _ok(sr):
                        if sr.get("scrolled_unknown") is True:
                            last_action_summary = (
                                f"scrolled {decision.get('direction','down')}"
                                " (effect unknown, not 'no change')")
                        else:
                            last_action_summary = (
                                f"scrolled {decision.get('direction','down')}"
                                f" ({'new content' if sr.get('scrolled') is True else 'no change'})")
                    else:
                        err = (sr.get("error") if isinstance(sr, dict)
                               else f"{type(sr).__name__}, not dict")
                        last_action_summary = (
                            f"scroll {decision.get('direction','down')} "
                            f"failed: {err or 'unknown'}")
                else:
                    last_action_summary = f"unknown action {action!r}; not executed"
            except Exception as exc:  # noqa: BLE001 - outcome unknown
                # The action may have landed before raising; treat as
                # landed-unknown so a repeat cannot duplicate it.
                landed_unknown_sig = signature
                last_action_summary = (
                    f"{action} outcome unknown: {typed(exc)}; "
                    "re-observe, do not repeat blind")
                result.history.append(last_action_summary)

            if landed_unknown(action_result):
                landed_unknown_sig = signature

            # Note whether the URL actually changed (key progress signal).
            after_url, after_unknown = before_url, None
            if hasattr(self._browser, "current_url"):
                try:
                    after_url = self._browser.current_url() or ""
                except Exception as exc:  # noqa: BLE001
                    after_url, after_unknown = "", typed(exc)
                else:
                    after_unknown = url_unknown(self._browser, after_url)
            if after_unknown:
                last_action_summary += (
                    f" → page change unknown ({after_unknown})")
            elif after_url != before_url:
                last_action_summary += f" → page changed to {after_url[:60]}"
            else:
                last_action_summary += " → page did NOT change"

            awaiting_readback = bool(
                action_result is not None
                and _ok(action_result)
                and signature != refused_landing_sig)
            result.steps_taken = step + 1
            self._record_step_evidence(evidence, step, after_url)

        if hasattr(self._browser, "current_url"):
            try:
                raw_final = self._browser.current_url()
                if isinstance(raw_final, str):
                    from urllib.parse import urlsplit, urlunsplit
                    try:
                        _p = urlsplit(raw_final[:8192])
                        _host = _p.hostname or ""
                        if _p.port:
                            _host = f"{_host}:{_p.port}"
                        result.final_url = urlunsplit(
                            (_p.scheme, _host, _p.path, "", ""))
                    except ValueError:
                        result.final_url = ""
                        result.final_url_unknown = True
                else:
                    result.final_url = ""
                if not isinstance(raw_final, str):
                    result.final_url_unknown = True
            except Exception as exc:  # noqa: BLE001
                result.final_url = ""
                result.final_url_unknown = True
                result.history.append(
                    f"final_url unknown: {typed(exc)}")
            else:
                note = url_unknown(self._browser, result.final_url)
                if note:
                    result.final_url_unknown = True
                    result.history.append(f"final_url {note}")
        else:
            result.final_url_unknown = True
        return result

    def _record_step_evidence(self, evidence, step, url) -> None:
        if evidence is None:
            return
        from friday.verification.screenshot_evidence import (
            capture_browser_screenshot)
        if url:
            evidence.add_navigation(url)
        shot = capture_browser_screenshot(
            self._browser, label=f"webagent_step{step+1}")
        if getattr(shot, 'is_real', False) is True:
            evidence.add_screenshot(shot.path, shot.size, f"webagent_step{step+1}")

    def _observe_via_screenshot(self, result) -> Optional[Dict[str, Any]]:
        """Fallback: when DOM observation fails, use a screenshot + VLM to see the page.

        Returns an observation dict compatible with observe_interactive(), or
        None when the fallback state is UNKNOWN.  A failed screenshot is
        unknown (never a blank page), and a captured screenshot from which
        no elements/text could be extracted is also unknown, not an empty
        page the planner may declare "done" on.
        """
        from friday.browser_unknown import (
            read_text_unknown, screenshot_unknown, typed, url_unknown)

        if not hasattr(self._browser, "screenshot_image"):
            result.history.append(
                "observe fallback unknown: browser cannot screenshot")
            return None
        try:
            shot = self._browser.screenshot_image()
        except Exception as exc:  # noqa: BLE001
            result.history.append(
                f"observe fallback unknown: screenshot {typed(exc)}")
            return None
        if not _shot_usable(shot):
            result.history.append(
                "observe fallback "
                + (screenshot_unknown(self._browser, shot)
                   or "screenshot unknown: empty/malformed image"))
            return None

        url, url_err = "", None
        if hasattr(self._browser, "current_url"):
            try:
                url = self._browser.current_url() or ""
            except Exception as exc:  # noqa: BLE001
                url_err = f"url unknown: {typed(exc)}"
            else:
                url_err = url_unknown(self._browser, url)
        else:
            url_err = "url unknown: controller has no current_url()"

        page_text, text_err = "", None
        if hasattr(self._browser, "read_text"):
            try:
                page_text = self._browser.read_text(2000) or ""
            except Exception as exc:  # noqa: BLE001
                text_err = f"text unknown: {typed(exc)}"
            else:
                text_err = read_text_unknown(self._browser, page_text)
        else:
            text_err = "text unknown: controller has no read_text()"

        elements = []
        extract_err = None
        # Private DOM probe only where the controller actually has one;
        # desktop controllers have no _page and must not be probed blind.
        if hasattr(self._browser, "_submit") and hasattr(self._browser, "_page"):
            try:
                raw = self._browser._submit(self._browser._page.evaluate("""() => {
                    const out = [];
                    const sel = 'a,button,input,textarea,select,[role=button],[role=link],[type=submit]';
                    let nodes = [];
                    try { nodes = Array.from(document.querySelectorAll(sel)); } catch(e) {}
                    let i = 0;
                    for (const el of nodes.slice(0, 40)) {
                        const r = el.getBoundingClientRect();
                        if (r.width === 0 || r.height === 0) continue;
                        const tag = el.tagName.toLowerCase();
                        const role = el.getAttribute('role') || tag;
                        const label = (el.innerText || el.getAttribute('aria-label') ||
                                       el.getAttribute('placeholder') || el.getAttribute('name') || '').trim().substring(0,80);
                        const editable = (tag === 'input' || tag === 'textarea' ||
                                          el.getAttribute('contenteditable') === 'true');
                        if (!label && !editable) continue;
                        let selector = '';
                        if (el.id) selector = '#' + CSS.escape(el.id);
                        else if (el.getAttribute('name')) selector = tag + '[name="' + el.getAttribute('name') + '"]';
                        out.push({ index: i++, role, tag, text: label, editable, selector,
                                   in_view: true,
                                   x: Math.round(r.x + r.width/2),
                                   y: Math.round(r.y + r.height/2) });
                    }
                    return out;
                }"""))
                if isinstance(raw, list):
                    elements = [e for e in raw if isinstance(e, dict)]
                    if len(elements) != len(raw):
                        extract_err = "some fallback elements dropped (not dict)"
                elif raw:
                    extract_err = (
                        f"fallback elements unknown: "
                        f"{type(raw).__name__}, not list")
            except Exception as exc:  # noqa: BLE001 - typed, not empty
                extract_err = f"fallback element extraction unknown: {typed(exc)}"

        if not isinstance(page_text, str):
            page_text = ""
        result.history.append(
            f"observe: DOM returned {len(elements)} elements "
            f"(fallback query), page text {len(page_text)} chars"
            + (f", {extract_err}" if extract_err else "")
            + (f", {text_err}" if text_err else "")
            + (f", {url_err}" if url_err else ""))
        if not isinstance(page_text, str):
            page_text = ""
        elements = elements[:200]
        if not elements and not page_text.strip():
            # Screenshot existed but nothing readable was extracted:
            # unknown state, never a known-empty page.
            return None
        obs: Dict[str, Any] = {
            "url": url,
            "title": "",
            "elements": elements,
            "ok": True,
            "page_text": page_text,
        }
        if url_err:
            obs["url_error"] = url_err
        return obs

    def _click_via_vision(self, description: str, result) -> str:
        """Vision fallback click; returns a status string.

        Coordinates are scaled ONLY by a measured viewport.  An
        estimated/fabricated viewport (``ok: False`` /
        ``estimated: True``), a missing ``viewport_size``, or
        malformed dimensions refuse the click instead of scaling by
        a guessed 1280x800.  The ``click_xy`` result is checked: a
        landed click with ``settle_error``/``changed_unknown`` is
        reported as landed-unknown, never retried here.
        """
        from friday.browser_unknown import (
            landed_unknown, measured_viewport, result_notes,
            screenshot_unknown, typed)

        if self._vision is None or getattr(
                self._vision, "available", False) is not True:
            result.history.append("click_vision: vision unavailable")
            return "not clicked: vision unavailable"
        if not hasattr(self._browser, "screenshot_image"):
            result.history.append("click_vision: browser cannot screenshot")
            return "not clicked: browser cannot screenshot"

        def _measure_viewport():
            """(width, height, error) from a measured viewport."""
            if not hasattr(self._browser, "viewport_size"):
                return None, None, (
                    "viewport unknown (controller has no "
                    "viewport_size(); refusing to scale by a "
                    "fabricated size)")
            try:
                vp = self._browser.viewport_size()
            except Exception as exc:  # noqa: BLE001
                return None, None, \
                    f"viewport unknown ({typed(exc)})"
            return measured_viewport(vp)

        # Measure BEFORE the screenshot/locate as well as
        # after: the VLM round-trip takes seconds, and a
        # window resized/moved to another monitor meanwhile
        # makes the grounded point stale.  Scaling the old
        # frame by the new viewport is a blind near-miss.
        width_before, height_before, vp_err = _measure_viewport()
        if vp_err or width_before is None or height_before is None:
            status = f"not clicked: {vp_err}"
            result.history.append(f"click_vision: {status}")
            return status
        try:
            shot = self._browser.screenshot_image()
        except Exception as exc:  # noqa: BLE001
            status = f"not clicked: screenshot unknown ({typed(exc)})"
            result.history.append(f"click_vision: {status}")
            return status
        if not _shot_usable(shot):
            status = ("not clicked: "
                      + (screenshot_unknown(self._browser, shot)
                         or "screenshot unknown"))
            result.history.append(f"click_vision: {status}")
            return status

        try:
            # Bounded worker: the old ``with`` pool waited
            # indefinitely on shutdown past the 40s timeout.
            from friday.bounded_async import run_async_bounded
            coords = run_async_bounded(
                lambda: self._vision.locate_element(
                    shot, description),
                timeout=getattr(self, "_vision_timeout_s", 40.0),
                default_timeout=40.0)
        except Exception as exc:  # noqa: BLE001 - typed, not "not found"
            status = f"not clicked: vision locate unknown ({typed(exc)})"
            result.history.append(f"click_vision: {status}")
            return status

        description = _text(description, 500)
        if not coords:
            result.history.append(
                f"click_vision: '{description[:40]}' not found visually")
            return "not clicked: target not found visually"
        if not isinstance(coords, (list, tuple)) or len(coords) < 2 or \
                isinstance(coords[0], bool) or isinstance(coords[1], bool) or \
                not isinstance(coords[0], (int, float)) or \
                not isinstance(coords[1], (int, float)):
            status = "not clicked: vision coords unknown (not numbers)"
            result.history.append(f"click_vision: {status}")
            return status
        try:
            cx, cy = float(coords[0]), float(coords[1])
        except Exception as exc:  # noqa: BLE001
            status = f"not clicked: vision coords unknown ({typed(exc)})"
            result.history.append(f"click_vision: {status}")
            return status
        import math
        if not (math.isfinite(cx) and math.isfinite(cy)
                and 0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0):
            status = (f"not clicked: vision coords ({cx}, {cy}) "
                      "outside normalized viewport")
            result.history.append(f"click_vision: {status}")
            return status

        width, height, vp_err = _measure_viewport()
        if vp_err or width is None or height is None:
            status = f"not clicked: {vp_err}"
            result.history.append(f"click_vision: {status}")
            return status
        if (width, height) != (width_before, height_before):
            status = (
                "not clicked: viewport changed during vision "
                f"locate ({width_before}x{height_before} -> "
                f"{width}x{height}); frame is stale, "
                "re-observe before clicking")
            result.history.append(f"click_vision: {status}")
            return status
        # The frame must be a uniform (DPI) scaling of the
        # viewport: an anisotropic frame is a different
        # window/region than the viewport being clicked, and
        # normalized coords would land displaced.
        shot_w = getattr(shot, "width", None)
        shot_h = getattr(shot, "height", None)
        if not (isinstance(shot_w, int)
                and not isinstance(shot_w, bool) and shot_w > 0
                and isinstance(shot_h, int)
                and not isinstance(shot_h, bool) and shot_h > 0):
            size = getattr(getattr(shot, "image", None),
                           "size", None)
            if isinstance(size, (list, tuple)) and len(size) >= 2 \
                    and all(isinstance(v, int)
                            and not isinstance(v, bool) and v > 0
                            for v in size[:2]):
                shot_w, shot_h = size[0], size[1]
            else:
                shot_w = shot_h = None
        if shot_w and shot_h:
            scale_x = shot_w / width
            scale_y = shot_h / height
            if abs(scale_x - scale_y) > 0.02 * max(
                    scale_x, scale_y):
                status = (
                    "not clicked: screenshot "
                    f"{shot_w}x{shot_h} is not a uniform "
                    f"scaling of viewport {width}x{height}; "
                    "frame/viewport mismatch, re-observe")
                result.history.append(f"click_vision: {status}")
                return status
        px = min(int(cx * width), width - 1)
        py = min(int(cy * height), height - 1)
        if not hasattr(self._browser, "click_xy"):
            status = "not clicked: browser cannot click_xy"
            result.history.append(f"click_vision: {status}")
            return status
        try:
            r = self._browser.click_xy(px, py)
        except Exception as exc:  # noqa: BLE001 - may have landed
            status = (f"clicked-unknown at ({px},{py}): {typed(exc)}; "
                      "do not click again")
            result.history.append(f"click_vision: {status}")
            return status
        if not _ok(r):
            err = (r.get("error") if isinstance(r, dict)
                   else f"{type(r).__name__}, not dict")
            status = f"not clicked: click_xy failed ({err or 'unknown'})"
            result.history.append(f"click_vision: {status}")
            return status
        notes = result_notes(r)
        if landed_unknown(r) or notes:
            status = (f"clicked at ({px},{py}) with unknown outcome "
                      f"({'; '.join(notes)}); do not click again")
        else:
            status = f"clicked at ({px},{py})"
        result.history.append(
            f"click_vision: '{description[:30]}' {status}")
        return status

    def _decide(self, goal, url, title, elements, history, last_action="(none)") -> Dict[str, Any]:
        """Ask the LLM for the single next action given the live page."""
        el_lines = []
        for e in list(elements)[:100]:
            if not isinstance(e, dict):
                continue
            kind = "input" if e.get("editable") is True else _text(
                e.get("role"), 50) or "el"
            marker = "" if e.get("in_view", True) is True else " (off-screen)"
            label = _text(e.get("text"), 200).replace("\n", " ")
            el_lines.append(f'[{_index(e.get("index"))}] {kind}{marker}: "{label}"')
        elements_text = "\n".join(el_lines) if el_lines else "(no interactive elements)"
        hist = "\n".join(f"- {h}" for h in history[-6:]) or "(none yet)"

        prompt = (
            f"GOAL: {_text(goal, 4000)}\n\n"
            f"PAGE: {_text(title, 300)} — {_text(url, 2000)}\n\n"
            f"LAST ACTION RESULT: {_text(last_action, 1000)}\n\n"
            f"INTERACTIVE ELEMENTS:\n{elements_text}\n\n"
            f"HISTORY:\n{hist}\n\n"
            "IMPORTANT: if you just typed into a search box, the next action is "
            "usually 'press' Enter or 'click' the search/submit button — do NOT "
            "type the same thing again. If the page did NOT change after your "
            "last action, try a DIFFERENT action.\n"
            "Next action (JSON only):"
        )

        try:
            from friday.models.router import ModelCapability
            from friday.bounded_async import run_async_bounded
            resp = run_async_bounded(
                lambda: self._router.complete(
                    prompt,
                    capability=ModelCapability.REASONING,
                    model="openai/gpt-oss-20b",  # fast (~1.7s); qwen3-next now hangs on free tier
                    max_tokens=200,
                    temperature=0.1,
                    system_prompt=SYSTEM_PROMPT,
                ),
                timeout=getattr(self, "_decide_timeout_s", 40.0),
                default_timeout=40.0)
            return self._parse(resp.text)
        except Exception as exc:
            from friday.browser_unknown import typed as _typed
            return {"action": "stuck", "why": f"decision error: {_typed(exc)}"}

    def _parse(self, text: str) -> Dict[str, Any]:
        if not isinstance(text, str) or len(text) > 20000:
            return {"action": "stuck", "why": "unparseable decision"}
        try:
            stripped = text.strip()
            if not stripped.startswith("{") \
                    or not stripped.endswith("}"):
                return {"action": "stuck",
                        "why": "decision is not bare JSON"}
            start = text.find("{")
            end = text.rfind("}") + 1
            if start < 0 or end <= start:
                return {"action": "stuck", "why": "unparseable decision"}
            def _no_dupes(pairs):
                obj = {}
                for k, v in pairs:
                    if k in obj:
                        raise ValueError("duplicate key")
                    obj[k] = v
                return obj
            parsed, idx = json.JSONDecoder(
                object_pairs_hook=_no_dupes).raw_decode(
                    text[start:end])
            if text[start + idx:end].strip():
                return {"action": "stuck",
                        "why": "multiple JSON decisions"}
            return parsed
        except (json.JSONDecodeError, ValueError):
            return {"action": "stuck", "why": "invalid JSON decision"}
