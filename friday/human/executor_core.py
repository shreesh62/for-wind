"""Executor-core contract: the one interface around the executor.

Architecture (crazy150, clean-room; no third-party code vendored --
see docs/overnight-crazy150-executor-core-20261225.md for the
candidate/licence research and why whole-code replacement was
rejected):

    planner/brain --Step IR--> [executor core] --Verdict--> caller
    memory/scheduler/panel/repair --Step IR--> same gate, no bypass
    voice (LAST, off) --text--> planner, never the executor directly

Step IR in: a bounded list of step objects whose action is in
ACTIONS (the single source of truth, re-exported by
friday.human.executor), string fields within caps, boolean flags
exactly bool. A step may not carry its own approval/verification
claims: attributes such as ``approved`` or ``skip_verify`` are a
bypass attempt and refuse the whole plan, whoever submitted it.
Approval lives in the executor's gates, evidence in its read-back;
no caller (memory replay, scheduler, panel, repair) can pre-grant
either by decorating a step.

Legacy capability lane (crazy151): friday/executor.py GoalExecutor
is a live second executor (friday/operator.py), not dead code, and
its capability vocabulary (ToolCapability) is disjoint from ACTIONS,
so it cannot be deleted or force-fit into Step IR without losing
features (registry dispatch, delivery binding, repair). It now
converges on this contract for the fences that must be identical:
validate_capability_steps applies the same source/bound/no-bypass
rules (step attributes and parameters keys) before any legacy step
dispatches, in execute_plan and execute_repair alike. Legacy
per-step tolerance is preserved exactly (unknown capability ->
"not executed", non-text target -> ""); its frozen/permission/
delivery gates and evidence-law verdict (_verify_goal) are
unchanged and remain the only approval/evidence owners there.

Planner convergence (crazy158): the two planner layers --
friday/brain/planner.py GoalPlanner (Step IR) and
friday/planner/ OperatorPlanner (capability steps) -- keep their
disjoint vocabularies and features, but both exits now route
through validate_planner_output below, so a plan object can no
longer present itself as valid while carrying a step its own
executor would refuse (unknown action, bypass claim, string
flag, oversized field, aliased duplicate step, or a silently
dropped malformed step leaving a partial plan). The executor
fences remain the final gate and keep their exact legacy
tolerance; planner-exit validation only makes the plan honest
earlier (brain Plan clears + needs_model, OperatorPlan marks
incomplete), never grants anything.

Verdict out: EvidenceVerdict -- ok only when the effect was
confirmed by observation and the evidence text is present and not
failure-shaped. A bare ok flag from any layer never serialises as
success on its own.
"""

from __future__ import annotations

import math
import re as _re_core
from dataclasses import dataclass

STEP_IR_VERSION = 1
MAX_STEPS = 500

# The executor's action vocabulary. Defined here once; executor.py
# and planner import it from this contract (directly or re-exported)
# so the planner can never emit a verb the executor does not gate.
ACTIONS = ("open", "click", "type", "key", "scroll", "wait", "read",
           "screenshot", "media", "volume", "brightness",
           "write_file", "close_reopen_file", "paint_draw",
           "video_edit", "settings_toggle", "create_folder",
           "rename_file", "copy_file", "move_file", "delete_file",
           "extract_archive", "find_duplicates",
           "preview_bulk_rename", "confirm_bulk_rename",
           "search_files", "list_recent_files",
           "check_disk_space", "file_properties",
           "compress_archive", "preview_empty_folders",
           "confirm_empty_cleanup")

# Who may submit Step IR. Every source goes through the same
# validation and the same executor gates; the label is for audit,
# never for privilege. Unknown sources refuse.
STEP_SOURCES = frozenset((
    "planner", "brain", "memory", "routine", "scheduler",
    "panel", "repair", "conversation", "test"))

# Attributes a step must never carry: each is a caller trying to
# pre-decide a gate or a verdict that only the executor may decide.
BYPASS_ATTRS = frozenset((
    "approved", "approval", "gate_override", "bypass_gate",
    "skip_verify", "skip_verification", "verified", "pre_verified",
    "evidence", "effect", "delivery", "ok", "confirmed",
    "consequential", "safe", "trusted", "force",
    # crazy155 Skydive-alternative shootout (clean-room names for
    # claims those executors let a caller/model carry): a step may
    # not pre-decide risk, mode, identity freshness, human-lane
    # completion, or confidence-as-verification. Mode/headed/
    # background/dry-run are executor session state, never step
    # claims (a caller expecting dry-run/guide while the executor
    # acts for real is a safety mismatch, not a feature); stale
    # snapshot/target refs are re-observed by the executor, never
    # trusted from the caller; model confidence never substitutes
    # for read-back evidence.
    "yolo", "allow_risky", "auto_approve", "no_confirm",
    "preapproved", "human_approved", "captcha_solved",
    "login_done", "permit", "grant", "session_id",
    "mode", "headed", "background", "delivery_mode",
    "dry_run", "guide_only", "snapshot_ref", "target_ref",
    # crazy159 GitHub shootout round 2 (OpenSkydive-Windows,
    # ZeroDrag, Stormrider, desktop-touch, open-computeruse,
    # ThinkFlowLab openSkydive): standing/full/shell access and
    # guard/mode switches are executor session state, never a
    # step claim -- a caller asserting them is pre-granting the
    # gate or disabling the guard that catches wrong-window
    # input. Names only, clean-room; no candidate code copied.
    "full_access", "preauthorized", "preauthorised",
    "shell_allowed", "auto_guard", "private_mode",
    "zero_mouse", "background_first",
    # crazy160 new-candidate shootout (divemakeup, terminator,
    # Valen open-skydive, icode-dive, kern, elreco/opendive,
    # StarDive): safety/policy/simulation/sandbox modes and
    # approval tokens are executor session state, never a step
    # claim -- a caller asserting full-auto, simulation or a
    # sandbox is pre-deciding the gate, the delivery surface,
    # or whether input lands on the real desktop at all.
    # Names only, clean-room; no candidate code copied.
    "full_auto", "ai_auto", "ask_first", "read_only_mode",
    "safety_mode", "approval_token", "single_use_approval",
    "policy_mode", "simulate_actions", "simulation",
    "allow_once", "drive_mode", "rehearsal_mode",
    "sandboxed", "isolated_browser", "security_profile",
    "egress_allow", "authorized"))

# Human-lane-only stale-identity / evidence claims (crazy159):
# leases, entity/lens refs, raw window handles, confirm-target
# tuples, abort generations and pixel-diff verdicts are all
# executor-observed state. A caller carrying one is asking the
# executor to act on a view it did not take (hwnd reuse alone
# can retarget a click to another app). Legacy capability steps
# may legitimately carry some of these names as planner data,
# so -- like confidence (crazy151/155) -- this fence is
# human-lane only and never releases a legacy gate either.
HUMAN_ONLY_CLAIMS = frozenset((
    "confidence", "act_min_confidence",
    "lease", "lease_id", "entity_id", "entity_ref", "lens_id",
    "hwnd", "window_handle", "confirm_target", "abort_gen",
    "visual_changed", "verification", "risk_tier",
    # crazy160: replay/journal/undo, grounding/pointer/dual
    # checks, fresh-screen and target-patch freshness, loop/
    # rate/action-limit passes, account/credit state and
    # deterministic-workflow completion are executor-observed
    # evidence, never caller claims (a journal entry or an
    # aimed pointer is not a read-back of the effect).
    "replay_verified", "undo_available", "journal_verified",
    "grounding_verified", "evidence_checked",
    "pointer_verified", "dual_verified", "fresh_screen",
    "target_patch_verified", "loop_guard_passed",
    "rate_limit_ok", "action_limit_ok", "credits_ok",
    "account_verified", "selector_verified",
    "deterministic_workflow"))

_BOOL_FLAGS = ("exact", "preserve_draft", "selector_healed",
               "allow_submit_keys", "optional")
_FIELD_CAPS = (("target", 4000), ("text", 2_000_000),
               ("expect", 4000), ("selector", 4000),
               ("aria_label", 4000), ("layout_hash", 4000),
               ("only_if_value", 20000))

# Boundary map: what each surrounding subsystem may do with the
# executor. Anything not listed (calling surfaces/Uia directly,
# granting approval, asserting evidence) is a boundary violation.
CALLER_BOUNDARIES = {
    "planner": "emit Step IR or capability steps via "
               "validate_planner_output; read Verdict; re-plan "
               "on failure",
    "brain": "emit Step IR via planner (validate_planner_output "
             "at Plan exit); read Verdict",
    "memory": "store/replay Step IR; replay revalidates + regates",
    "scheduler": "submit Step IR at due time; no standing approval",
    "panel": "submit Step IR / kill switch; display Verdict only",
    "repair": "propose replacement Step IR; executor regates it",
    "safety": "gate inside executor; callers cannot pre-grant",
    "voice": "off/last; text to planner, never steps to executor",
    "legacy_operator": "capability steps via "
                       "validate_capability_steps; same no-bypass "
                       "fence, legacy gates decide approval",
}


def bypass_claim(step, allow_confidence=False):
    """The gate/verdict claim a step carries, or None.

    One fence for both executor lanes: a bypass attribute on the
    step, or a bypass key inside its parameters dict (the legacy
    send/generate binding), is a caller pre-deciding approval or
    evidence. Key spelling is normalised (case/space) so
    ``" Approved "`` cannot slip past as a different key; non-text
    keys are not claims (legacy tolerance for foreign parameters).

    ``allow_confidence`` is the one lane difference (crazy158
    neighbour repair): on the legacy capability lane,
    ``step.confidence`` is a legitimate input the executor feeds
    its own permission gate (friday/executor.py authorize(...,
    confidence=...)); the gate decides, so carrying the value
    pre-decides nothing, and crazy155's blanket claim broke
    that feature (151 holdouts). On the Step IR lane there is
    no such gate input, so confidence remains a claim there,
    and a ``confidence`` parameters key is a claim on both.
    """
    for attr in BYPASS_ATTRS:
        if allow_confidence and attr == "confidence":
            continue
        if hasattr(step, attr):
            return attr
    params = getattr(step, "parameters", None)
    if isinstance(params, dict):
        for key in params:
            if isinstance(key, str) and \
                    key.strip().lower() in (
                        BYPASS_ATTRS | {"confidence",
                                        "act_min_confidence"}):
                return f"parameters.{key.strip().lower()}"
    return None


def validate_capability_steps(steps, source="planner",
                              max_steps=MAX_STEPS):
    """(list|None, error): legacy capability-lane fence.

    Identical contract fences to validate_plan (known source,
    bounded plan, no caller gate/verdict claims) without imposing
    Step IR field/action rules the legacy lane never had: its
    capability vocabulary, per-step unknown-capability refusal and
    field tolerance stay exactly as they were, downstream of this
    fence. A bypass claim anywhere refuses the whole plan, whoever
    submitted it -- including an already-finished step, matching
    the human lane; the caller must strip the claim, not replay it.
    """
    if source not in STEP_SOURCES:
        return None, "unknown step source refused"
    if isinstance(max_steps, bool) or \
            not isinstance(max_steps, int) or max_steps < 0:
        return None, "invalid step bound refused"
    if steps is None:
        return None, ""
    if not isinstance(steps, (list, tuple)):
        return None, "steps must be a list of steps"
    if len(steps) > max_steps:
        return None, f"plan has {len(steps)} steps; refusing " \
            f"more than {max_steps}"
    for step in steps:
        if bypass_claim(step, allow_confidence=True) is not None:
            return None, "step carries a gate/verdict claim " \
                "only the executor may decide"
    return list(steps), ""


def validate_plan(steps, source="planner"):
    """(list|None, error): strict Step IR validation.

    Same caps/semantics the executor always enforced, plus the
    contract fences: known source, no bypass attributes, boolean
    flags exactly bool (a mutated ``exact='false'`` is truthy and
    must not silently become an identity claim)."""
    if source not in STEP_SOURCES:
        return None, "unknown step source refused"
    if steps is None:
        return None, ""
    if not isinstance(steps, (list, tuple)):
        return None, "steps must be a list of steps"
    if len(steps) > MAX_STEPS:
        return None, f"plan has {len(steps)} steps; refusing " \
            f"more than {MAX_STEPS}"
    for step in steps:
        if getattr(step, "action", None) not in ACTIONS:
            return None, "unknown step action refused"
        # Human Step IR has no confidence field: a model step
        # carrying confidence/act_min_confidence is claiming
        # confidence-as-verification (crazy155). Legacy
        # capability steps legitimately carry confidence as a
        # planner score that never releases a gate (crazy151),
        # so this fence is human-lane only.
        params = getattr(step, "parameters", None)
        if any(hasattr(step, a) for a in HUMAN_ONLY_CLAIMS) or (
                isinstance(params, dict) and any(
                    isinstance(k, str) and
                    k.strip().lower() in HUMAN_ONLY_CLAIMS
                    for k in params)):
            return None, "step carries a gate/verdict claim " \
                "only the executor may decide"
        if bypass_claim(step) is not None:
            return None, "step carries a gate/verdict claim " \
                "only the executor may decide"
        for flag in _BOOL_FLAGS:
            value = getattr(step, flag, False)
            if not isinstance(value, bool):
                return None, f"step {flag} must be a boolean"
        for field_name, cap in _FIELD_CAPS:
            value = getattr(step, field_name, None)
            if field_name == "only_if_value" and value is None:
                continue
            if not isinstance(value, str):
                return None, f"step {field_name} must be text"
            if len(value) > cap:
                return None, f"step {field_name} is too large"
    return list(steps), ""


# Planner lanes and their plan-size caps: brain Plan has always
# capped at 64 steps, OperatorPlan at 100. The caps stay lane
# policy; the fences (known vocabulary where the lane has one,
# no bypass claims, exact-bool flags, field caps) are shared.
PLANNER_LANES = {"step_ir": 64, "capability": 100}


def validate_planner_output(steps, lane, max_steps=None):
    """(list|None, error): the one planner-exit validation.

    Both planner layers call this before a plan object may
    present itself as a plan: lane="step_ir" is GoalPlanner's
    RoutineStep IR (strict validate_plan rules), lane=
    "capability" is OperatorPlanner's ToolCapability steps
    (validate_capability_steps rules; capability vocabulary and
    field tolerance stay the legacy lane's own). Planner output
    is stricter than executor input in exactly two ways, both
    about honesty rather than privilege: a missing/non-list
    step container is corrupt output, not an empty plan, and
    the same step object aliased twice is corrupt (runtime
    mutation of one execution would rewrite the other), where
    the executors keep their historical tolerance for foreign
    callers. Repeated equal-but-distinct steps stay legal.
    """
    if lane not in PLANNER_LANES:
        return None, "unknown planner lane refused"
    if max_steps is None:
        max_steps = PLANNER_LANES[lane]
    if isinstance(max_steps, bool) or \
            not isinstance(max_steps, int) or max_steps < 0:
        return None, "invalid step bound refused"
    if not isinstance(steps, (list, tuple)):
        return None, "planner emitted no step list"
    if len(steps) > max_steps:
        return None, f"plan has {len(steps)} steps; refusing " \
            f"more than {max_steps}"
    if len({id(step) for step in steps}) != len(steps):
        return None, "planner aliased one step object twice"
    if lane == "step_ir":
        return validate_plan(steps, source="planner")
    return validate_capability_steps(
        steps, source="planner", max_steps=max_steps)


_FAILURE_WORDS = ("failed", "failure", "error", "refused",
                  "denied", "not found", "unconfirmed",
                  "could not", "unable",
                  # crazy155: human-lane / recovery states that
                  # must never serialise beside ok (probe before
                  # fix: "done but captcha shown" was ok=True).
                  "captcha shown", "captcha required",
                  "login required", "sign-in required",
                  "sign in required", "password required",
                  "partially", "unverified",
                  "without confirmation", "target moved",
                  "stale", "ambiguous", "cancelled", "canceled",
                  "killed", "timed out", "needs approval",
                  "needs human", "needs choice",
                  # crazy159: lease/takeover/guard states from
                  # the round-2 candidates must not serialise
                  # beside ok either.
                  "lease expired", "wrong window",
                  "guard disabled", "takeover", "aborted",
                  "superseded", "no visual change",
                  # crazy160: simulation/preview/rehearsal/
                  # sandbox runs, assumed effects, aimed-only
                  # pointers and rate-limit deferrals are not
                  # confirmed effects on the real desktop.
                  "simulation only", "preview only",
                  "nothing sent", "rehearsal", "sandbox run",
                  "read-only preview", "undo available",
                  "effect assumed", "click assumed",
                  "pointer aimed", "rate limited")


@dataclass(frozen=True)
class EvidenceVerdict:
    """Verdict out of the executor core. ok is derived, never
    asserted: confirmed effect + present, non-failure evidence."""
    action: str = ""
    effect: str = ""        # confirmed|unconfirmed|none
    evidence: str = ""
    status: str = ""        # ""|done|needs_choice|needs_approval..
    escalation: str = ""

    @property
    def ok(self) -> bool:
        if self.action not in ACTIONS:
            return False
        if self.effect != "confirmed":
            return False
        if self.escalation.strip():
            return False
        if self.status not in ("", "done", "ok", "confirmed"):
            return False
        text = self.evidence.strip().lower()
        # Bracketed telemetry (pointer[...], vision-
        # counters[...], desktop-awareness[...], attempt
        # history) is diagnostics, not the verdict: its
        # error=/stale_closed= counters must not overturn
        # a conclusive main segment, and a claim that
        # exists only inside brackets proves nothing.
        main, depth = [], 0
        for ch in text:
            if ch == "[":
                depth += 1
            elif ch == "]" and depth:
                depth -= 1
            elif not depth:
                main.append(ch)
        text = "".join(main).strip(" ;|")
        # Filename tokens are names, not verdicts, and
        # negated/dismissed error wording is the success
        # report (same main-segment law as executor).
        text = _re_core.sub(r"\S+\.[a-z0-9]{1,8}\b", " ", text)
        text = _re_core.sub(
            r"\b(no|without|zero|0)\s+(?:\w+\s+){0,2}"
            r"(?:error|errors|failed|failures?)\b", " ", text)
        text = _re_core.sub(
            r"\berror\s+(?:dialog\s+)?"
            r"(?:gone|closed|dismissed|cleared)\b", " ", text)
        text = _re_core.sub(r"\bfailed\s*[:=]\s*0\b", " ", text)
        if not text.strip():
            return False
        # Judge the same main segment every other claim
        # layer judges: attempt-history bracket wording is
        # superseded history beside a conclusive main
        # segment, filename tokens are names not verdicts,
        # and negated/dismissed shapes ("no error",
        # "error dialog dismissed; sent", "stale dialog
        # dismissed and verified gone") are the success
        # report.  Failure wording in the main segment
        # still fails exactly as before.
        while True:
            _m = _re_core.search(
                r"\[\s*(?:earlier\s+)?attempts\s*:", text)
            if not _m:
                break
            _depth, _end = 0, -1
            for _i in range(_m.start(), len(text)):
                if text[_i] == "[":
                    _depth += 1
                elif text[_i] == "]":
                    _depth -= 1
                    if _depth == 0:
                        _end = _i
                        break
            if _end < 0:
                text = text[:_m.start()].rstrip(" ;")
                break
            text = (text[:_m.start()].rstrip(" ;")
                    + text[_end + 1:])
        if not text.strip():
            return False
        text = _re_core.sub(r"\S+\.[a-z0-9]{1,8}\b", " ",
                            text)
        # Diagnostic brackets are instrumentation, not the
        # verdict (desktop t02 verified playback).
        text = _re_core.sub(
            r"\b(?:pointer|vision-counters|desktop-awareness"
            r"|attempts)\s*\[[^\]]*\]", " ", text)
        text = _re_core.sub(
            r"\b(no|without|zero|0)\s+(?:\w+\s+){0,2}"
            r"(?:error|errors|failed|failures?)\b", " ",
            text)
        text = _re_core.sub(
            r"\b(?:error|stale)\s+(?:dialog\s+)?"
            r"(?:gone|closed|dismissed|cleared)\b"
            r"(?:\s+and\s+verified\s+gone)?", " ", text)
        text = _re_core.sub(r"\bfailed\s*[:=]\s*0\b", " ",
                            text)
        return not any(w in text for w in _FAILURE_WORDS)

    @classmethod
    def from_step_result(cls, result) -> "EvidenceVerdict":
        step = getattr(result, "step", None)
        evidence = getattr(result, "evidence", "")
        return cls(
            action=getattr(step, "action", "") or "",
            effect=getattr(result, "effect", "") or "",
            evidence=evidence if isinstance(evidence, str) else "",
            status=getattr(result, "status", "") or "",
            escalation=getattr(result, "escalation", "") or "")

    def to_dict(self) -> dict:
        return {"action": self.action, "ok": self.ok,
                "effect": self.effect, "status": self.status,
                "escalation": self.escalation,
                "evidence": self.evidence[:2000]}


def verdict_timing_ok(value) -> bool:
    """Timing evidence must be a finite, sane number; bool/NaN/inf
    timings are corrupt evidence, not speed."""
    return (isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
            and 0 <= float(value) <= 3_600_000)


def audit_boundary_source(source_text: str) -> list:
    """Forbidden direct-surface access in a caller module's source:
    memory/scheduler/panel code must submit Step IR, not drive
    surfaces/Uia/pyautogui itself. Returns violation labels."""
    if not isinstance(source_text, str):
        return ["unreadable source"]
    violations = []
    for needle, label in (
            ("human.surfaces", "direct surfaces import"),
            ("human import surfaces", "direct surfaces import"),
            ("pyautogui", "direct pyautogui use"),
            ("uiautomation", "direct UIA use"),
            ("pywinauto", "direct pywinauto use")):
        if needle in source_text:
            violations.append(label)
    return sorted(set(violations))


# --- Unexpected-screen fence (crazy153) -------------------------
# Closed loop: observe -> plan step -> act -> verify.  A screen
# that changed under the plan (login wall, CAPTCHA, cookie or
# permission modal, update/restart, save-changes, paywall, age
# gate, offline, error, loading, wrong account...) must pause
# the loop for safe-dismiss recovery + re-observe, a bounded
# replan, or the human lane -- never blind-continue the original
# step just because its target still resolves in the inventory.
# Strong phrases only: a bare "log in" button, a cookie-policy
# footer link or an article about paywalls is not a wall.
# Quoted/reported/negated mentions are data, not a screen state
# (same inertness rule as dialog goal binding, crazy122), and a
# screen the goal/step itself asked for (log in, reject cookies,
# update now, don't save) is the task, not an interruption --
# unless the goal only quoted/reported/asked to dismiss it.
_UNEXPECTED_PHRASES = (
    ("captcha", (
        "captcha", "verify you are human",
        "verify you're human", "are you a robot",
        "i am not a robot", "i'm not a robot",
        "human verification", "complete the security check",
        "unusual traffic from your computer",
        "automated queries")),
    ("two_factor", (
        "two-factor authentication", "two factor authentication",
        "enter the 6-digit code", "enter the 6 digit code",
        "enter verification code", "enter the verification code",
        "enter the code we sent", "enter the one-time code",
        "enter one-time code", "authentication code required",
        "confirm it's you", "confirm it is you")),
    ("login_wall", (
        "log in to continue", "sign in to continue",
        "login required", "sign in required",
        "log in required", "you must log in",
        "you must sign in", "please log in", "please sign in",
        "log in to access", "sign in to access",
        "log in to watch", "sign in to watch",
        "log in to view", "sign in to view",
        "session expired", "session has expired",
        "you've been signed out", "you have been signed out",
        "you've been logged out", "you have been logged out",
        "signed out for security", "enter your password to",
        "your session timed out")),
    ("session_timeout", (
        "session timeout", "you will be signed out in",
        "you'll be signed out in", "are you still there",
        "still watching?", "session is about to expire",
        "session will expire")),
    ("age_gate", (
        "confirm your age", "verify your age",
        "age verification", "must be 18", "18 or older",
        "must be 16", "16 or older", "adults only",
        "mature content", "age-restricted",
        "enter your date of birth to")),
    ("paywall", (
        "subscribe to continue", "subscribe to read",
        "subscribe to keep reading", "paywall",
        "upgrade to continue", "payment required to continue",
        "for subscribers only", "premium members only",
        "this article is for subscribers",
        "content is for subscribers")),
    ("permission", (
        "allow notifications", "allow camera access",
        "allow microphone access", "allow location access",
        "wants to access your", "would like to access your",
        "allow this site to", "allow this app to access",
        "show notifications?", "send you notifications?",
        "use your camera?", "use your microphone?",
        "access your location?", "permission required to",
        "grant permission to")),
    ("security_prompt", (
        "user account control",
        "allow this app to make changes",
        "windows protected your pc",
        "administrator permission required",
        "verify your identity to continue")),
    ("lock_screen", (
        "screen is locked", "windows is locked",
        "sign in to unlock", "computer is locked",
        "press ctrl+alt+delete")),
    ("wrong_account", (
        "wrong account", "signed in as a different",
        "switch account to continue",
        "this account does not have access",
        "you don't have access to this",
        "you do not have access to this",
        "access denied for this account")),
    ("credential_save", (
        "save password?", "save your password?",
        "save login info", "save sign-in info",
        "save your login")),
    ("save_changes", (
        "save changes?", "do you want to save",
        "unsaved changes", "changes you made may not be saved",
        "changes may not be saved", "leave site?",
        "leave this page?", "save your changes before")),
    ("update_restart", (
        "update available", "restart required",
        "restart now to", "update is ready",
        "a new version is available",
        "new version available", "restart to update",
        "will restart in", "restarting in",
        "update ready to install")),
    ("network_offline", (
        "you are offline", "you're offline",
        "no internet connection", "err_internet_disconnected",
        "err_network_changed", "connection lost",
        "check your connection", "network error occurred",
        "internet connection was lost", "no connection. check")),
    ("error_state", (
        "something went wrong", "an error occurred",
        "page could not be loaded", "failed to load",
        "this page could not be found", "page not found",
        "404 not found", "500 internal server error",
        "service unavailable", "error loading",
        "couldn't load", "could not load")),
    ("payment_dialog", (
        "confirm payment", "complete your payment",
        "enter card details", "payment method required",
        "enter your card number")),
)
# Kinds that, appearing after an act, void a verified claim:
# the act may have landed, but the screen now demands a human,
# so success is unconfirmed, never done.  Dismissible banners
# (cookie/update/credential-save/loading) are handled by the
# next step's pre-act fence + safe-dismiss recovery instead.
HARD_UNEXPECTED_KINDS = frozenset((
    "captcha", "two_factor", "login_wall", "session_timeout",
    "age_gate", "paywall", "permission", "security_prompt",
    "lock_screen", "wrong_account", "save_changes",
    "network_offline", "error_state", "payment_dialog",
    "blank_screen"))
# Goal/step words that make a screen the asked task itself.
_UNEXPECTED_GOAL_WORDS = {
    "captcha": ("captcha",),
    "two_factor": ("two-factor", "two factor", "2fa",
                   "verification code", "otp"),
    "login_wall": ("log in", "login", "sign in", "signin",
                   "session expired"),
    "session_timeout": ("stay signed in", "session timeout"),
    "age_gate": ("confirm my age", "verify my age",
                 "age verification"),
    "paywall": ("subscribe", "paywall", "upgrade to premium"),
    "permission": ("allow notifications", "allow camera",
                   "allow microphone", "allow location",
                   "grant permission", "permission"),
    "security_prompt": ("user account control",),
    "lock_screen": ("unlock",),
    "wrong_account": ("switch account", "wrong account"),
    "credential_save": ("save password", "save my password",
                        "save login"),
    "save_changes": ("save changes", "save the file",
                     "save my", "don't save", "do not save",
                     "discard", "leave site", "leave page",
                     "close without saving"),
    "update_restart": ("update", "restart", "install"),
    "network_offline": ("offline", "reconnect"),
    "error_state": ("error page", "404"),
    "payment_dialog": ("pay", "checkout", "payment",
                       "buy", "purchase"),
    "cookie_consent": ("cookie",),
    "loading": ("wait for it to load", "loading"),
}
_QUOTED_RE = _re_core.compile(
    r'"[^"\n]{0,500}"|“[^”\n]{0,500}”|\'[^\'\n]{0,500}\'')
_INERT_PREFIX_RE = _re_core.compile(
    r"\b(?:said|says|saying|wrote|written|asks?|asked|"
    r"ignore|dismiss|close|skip|no|not|never|without|"
    r"isn't|isnt|don't|do not)\b[^.!?\n]{0,40}$")


def _strip_quoted(text: str) -> str:
    return _QUOTED_RE.sub(" ", text)


def _phrase_live(hay: str, phrase: str) -> bool:
    """Phrase present as a live screen state: an occurrence
    whose immediate prefix is reported/quoted/negated/dismissal
    wording is data about a screen, not the screen itself."""
    start = 0
    while True:
        idx = hay.find(phrase, start)
        if idx < 0:
            return False
        prefix = hay[max(0, idx - 60):idx]
        if not _INERT_PREFIX_RE.search(prefix):
            return True
        start = idx + len(phrase)


# Step targets that ARE the dialog answer: clicking Later /
# Reject all / Don't Save is answering the screen, not acting
# through it.  CAPTCHA/2FA have no answer button here: solving
# them is never a routine step.
_STEP_ANSWER_BUTTONS = {
    "cookie_consent": ("reject all", "accept all",
                       "reject cookies", "accept cookies",
                       "only essential", "manage cookies"),
    "update_restart": ("later", "not now", "update now",
                       "restart now", "remind me later"),
    "save_changes": ("save", "don't save", "do not save",
                     "discard", "cancel", "leave", "stay"),
    "credential_save": ("no thanks", "not now", "never"),
    "login_wall": ("log in", "sign in", "login"),
    "permission": ("allow", "block", "don't allow"),
    "paywall": ("subscribe", "upgrade"),
    "error_state": ("retry", "try again", "reload"),
    "network_offline": ("retry", "try again", "reload"),
    "session_timeout": ("stay signed in", "sign out"),
    "wrong_account": ("switch account",),
}


def _goal_bound(kind: str, goal_text: str) -> bool:
    """The goal/step asked for this very screen.  Quoted,
    reported, questioned or dismissal goal words never bind
    (crazy122): "should I log in? message first" asks, it
    does not order."""
    words = _UNEXPECTED_GOAL_WORDS.get(kind, ())
    hay = _strip_quoted(goal_text.lower())
    # Drop questioned clauses: text up to "?" and Hinglish
    # "kya" clauses are questions, not instructions.
    hay = _re_core.sub(r"[^.!?\n]*\?", " ", hay)
    hay = _re_core.sub(r"[^.!?\n]*\bkya\b[^.!?\n]*",
                       " ", hay)
    return any(_phrase_live(hay, w) for w in words)


def unexpected_screen(text, *, title="", goal="",
                      step_target="", step_expect="") -> str:
    """Kind of unexpected blocking screen in an observation,
    or "".  Pure judgement over observed text/title; typed
    content is never passed in.  Cookie consent needs the
    consent shape (cookies + accept/reject/consent), loading
    needs a near-empty screen, so ordinary page furniture and
    long articles do not fence the loop."""
    hay = _strip_quoted(
        f"{title or ''}\n{text or ''}"[:21000].lower())
    if not hay.strip():
        return "blank_screen"
    bound_text = f"{goal or ''} {step_target or ''} " \
        f"{step_expect or ''}"
    _target = " ".join(str(step_target or "").lower().split())
    for kind, phrases in _UNEXPECTED_PHRASES:
        if any(_phrase_live(hay, p) for p in phrases) \
                and _target not in _STEP_ANSWER_BUTTONS.get(
                    kind, ()) \
                and not _goal_bound(kind, bound_text):
            return kind
    if "cookie" in hay and any(
            _phrase_live(hay, p) for p in (
                "accept all", "reject all", "we use cookies",
                "uses cookies", "cookie consent",
                "accept cookies", "cookie preferences",
                "manage cookies")) \
            and _target not in _STEP_ANSWER_BUTTONS[
                "cookie_consent"] \
            and not _goal_bound("cookie_consent", bound_text):
        return "cookie_consent"
    if len(hay.strip()) <= 500 and any(
            _phrase_live(hay, p) for p in (
                "loading", "please wait", "just a moment",
                "one moment")) \
            and not _goal_bound("loading", bound_text):
        return "loading"
    return ""
