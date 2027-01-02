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
           "realtime",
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


# Claim names under respelling (crazy359): a caller asserting
# approval/evidence does not stop asserting it by writing
# ``Approved``, ``skipVerify``, ``gate.override``,
# ``user_approved``, a zero-width or Cyrillic-lookalike key, or
# by nesting it inside parameters metadata.  Names are judged
# by canonical tokens, never by exact spelling; legitimate
# fields keep their lanes because their tokens are not claims
# (``allow_submit_keys`` is not a bare ``allow``,
# ``can_skip``/``skip_reason`` carry no skip-gate pair).
_EXTRA_CLAIMS = frozenset((
    "allow", "allowed", "whitelist", "whitelisted", "exempt",
    "override", "bypass", "consent", "consent_given",
    "ungated", "prechecked", "pre_checked", "checked",
    "validated", "authenticated", "readback_ok",
    "user_approved", "owner_approved", "permission_granted",
    "approval_granted", "confirmed_by_user",
    "authorized_by_user", "authorised_by_user",
    "effect_confirmed", "delivery_confirmed",
    "skip_gate", "skip_confirmation", "force_click",
    "trusted_source", "safe_to_send", "ok_to_send"))
_CLAIM_TOKENS = frozenset((
    "approved", "approval", "verified", "bypass", "override",
    "consent", "trusted", "confirmed", "authorised",
    "authorized", "whitelist", "whitelisted", "exempt",
    "ungated", "prechecked", "readback"))
_CLAIM_PAIRS = frozenset((
    ("skip", "verify"), ("skip", "verification"),
    ("skip", "gate"), ("skip", "confirmation"),
    ("skip", "confirm"), ("auto", "approve"),
    ("no", "confirm"), ("no", "confirmation"),
    ("gate", "override"), ("human", "verified"),
    ("captcha", "solved"), ("login", "done"),
    ("force", "click"), ("permission", "granted"),
    ("pre", "verified"), ("pre", "approved"),
    ("pre", "checked"), ("evidence", "checked"),
    ("delivery", "confirmed"), ("effect", "confirmed")))
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
    "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "һ": "h", "ԁ": "d", "ɡ": "g", "ν": "v", "ο": "o",
    "α": "a", "е": "e"})


_CLAIM_TOKENS_CACHE: dict = {}


def _claim_tokens(name):
    """Canonical tokens of a claim name: NFKC, format-char
    and lookalike folding, camelCase and separator splits.
    Memoised: the same field/claim names recur on every
    step of every plan validation."""
    if not isinstance(name, str):
        return ()
    cached = _CLAIM_TOKENS_CACHE.get(name)
    if cached is not None:
        return cached
    tokens = _claim_tokens_compute(name)
    if len(_CLAIM_TOKENS_CACHE) >= 8192:
        _CLAIM_TOKENS_CACHE.clear()
    _CLAIM_TOKENS_CACHE[name] = tokens
    return tokens


def _claim_tokens_compute(name):
    import unicodedata
    text = unicodedata.normalize("NFKC", name)
    text = "".join(c for c in text
                   if unicodedata.category(c) != "Cf")
    text = text.translate(_CONFUSABLES)
    text = _re_core.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = _re_core.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    return tuple(t for t in _re_core.split(
        r"[^0-9A-Za-z]+", text.lower()) if t)


def _canon_claim(name):
    return "".join(_claim_tokens(name))


def _is_claim_name(name, claims, exempt=()):
    tokens = _claim_tokens(name)
    if not tokens:
        return False
    canon = "".join(tokens)
    if canon in exempt:
        # A known lane-legitimate name (legacy planner
        # data) is that name under any respelling that
        # canonicalises to it; the token heuristic below
        # must not reclassify it as a gate claim merely
        # for carrying a token like "verified".
        return False
    if canon in claims:
        return True
    if any(t in _CLAIM_TOKENS for t in tokens):
        return True
    return any(pair in _CLAIM_PAIRS
               for pair in zip(tokens, tokens[1:]))


_PARAM_CLAIM_BUDGET = 20000
_PARAM_CLAIM_MAX_DEPTH = 100


def _param_claim(params, claims, depth=0, exempt=()):
    """Claim key anywhere in nested parameters metadata.

    ``exempt`` canonical names are legacy planner data on
    the capability lane: human-only evidence names inside
    parameters never release a legacy gate, so they are
    not bricked there; the human lane passes no exemption
    and refuses them.

    Iterative with a node/depth budget: recursion depth was
    both a crash vector and an evasion (a claim nested past
    the old depth cap read as no claim).  Overflow refuses
    as a claim -- metadata too deep/wide to inspect cannot
    prove it carries no gate claim.
    """
    stack = [(params, depth)]
    seen = 0
    while stack:
        node, node_depth = stack.pop()
        seen += 1
        if seen > _PARAM_CLAIM_BUDGET \
                or node_depth > _PARAM_CLAIM_MAX_DEPTH:
            return "__claim_walk_overflow__"
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(key, str) and \
                        _is_claim_name(key, claims, exempt):
                    return key
                if isinstance(value, (dict, list, tuple)):
                    stack.append((value, node_depth + 1))
        elif isinstance(node, (list, tuple)):
            for item in node:
                if isinstance(item, (dict, list, tuple)):
                    stack.append((item, node_depth + 1))
    return None


_CLAIM_SETS_CACHE: dict = {}


def _claim_sets(allow_confidence, human):
    """(names, canonical claims, exempt) for a lane, built
    once: the claim vocabulary is static, rebuilding and
    re-canonicalising it per step dominated plan
    validation.  On the legacy lane the human-only names
    are legitimate planner data (see HUMAN_ONLY_CLAIMS):
    exempt their exact canonical forms from the token
    heuristic; confidence keys stay claims in parameters
    on both lanes, so they are not exempt."""
    key = (bool(allow_confidence), bool(human))
    cached = _CLAIM_SETS_CACHE.get(key)
    if cached is None:
        names = set(BYPASS_ATTRS) | set(_EXTRA_CLAIMS)
        if human:
            names |= set(HUMAN_ONLY_CLAIMS)
        claims = {_canon_claim(n) for n in names}
        if allow_confidence:
            claims.discard("confidence")
        exempt = frozenset() if human else frozenset(
            _canon_claim(n) for n in HUMAN_ONLY_CLAIMS
            if n not in ("confidence", "act_min_confidence"))
        cached = (frozenset(names), frozenset(claims), exempt)
        _CLAIM_SETS_CACHE[key] = cached
    return cached


def bypass_claim(step, allow_confidence=False, human=False):
    """The gate/verdict claim a step carries, or None.

    One fence for both executor lanes: a bypass attribute on the
    step, or a bypass key inside its parameters dict (the legacy
    send/generate binding), is a caller pre-deciding approval or
    evidence. Names are judged by canonical tokens (crazy359)
    so respelled, compounded or nested claims cannot slip past
    as different keys; non-text keys are not claims (legacy
    tolerance for foreign parameters).

    ``allow_confidence`` is the one lane difference (crazy158
    neighbour repair): on the legacy capability lane,
    ``step.confidence`` is a legitimate input the executor feeds
    its own permission gate (friday/executor.py authorize(...,
    confidence=...)); the gate decides, so carrying the value
    pre-decides nothing, and crazy155's blanket claim broke
    that feature (151 holdouts). On the Step IR lane there is
    no such gate input, so confidence remains a claim there,
    and a ``confidence`` parameters key is a claim on both.
    ``human=True`` adds the human-lane-only stale-identity
    claims (leases, handles, pixel-diff verdicts).
    """
    names, claims, exempt = _claim_sets(
        allow_confidence, human)
    # On the legacy lane the human-only names are
    # legitimate planner data (see HUMAN_ONLY_CLAIMS):
    # exempt their exact canonical forms from the token
    # heuristic, so "selector_verified" /
    # "deterministic_workflow" parameters do not brick
    # legacy steps.  Confidence keys stay claims in
    # parameters on both lanes, so they are not exempt.
    # Attribute names the step actually carries: instance
    # state plus class-level declarations, never a dir() walk
    # that would fire foreign properties.
    attrs = set()
    try:
        attrs.update(vars(step))
    except TypeError:
        # No instance state (slots/builtin): class-level
        # declarations below are the whole carried surface.
        attrs = set()
    for klass in type(step).__mro__:
        attrs.update(vars(klass))
    for attr in attrs:
        if allow_confidence and attr == "confidence":
            continue
        if _is_claim_name(attr, claims, exempt):
            return attr
    # Known exact names may also arrive via __getattr__.
    for attr in names:
        if allow_confidence and attr == "confidence":
            continue
        if hasattr(step, attr):
            return attr
    param_claims = claims | {"confidence", "actminconfidence"}
    found = _param_claim(getattr(step, "parameters", None),
                         param_claims, exempt=exempt)
    if found is not None:
        return f"parameters.{found.strip().lower()}"
    return None


def is_bypass_claim_name(name) -> bool:
    """True when a field name asserts a gate/verdict claim.

    Public fence for lanes that receive steps as raw dicts
    (model planner JSON): a claim key there must refuse the
    plan, not be silently dropped on the way to a RoutineStep
    that then looks clean."""
    _names, claims, exempt = _claim_sets(False, True)
    return _is_claim_name(name, claims, exempt)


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
    if not isinstance(source, str) or source not in STEP_SOURCES:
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
    if not isinstance(source, str) or source not in STEP_SOURCES:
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
        if bypass_claim(step, human=True) is not None:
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
        if step.action == "realtime":
            # One spec validator for every lane: a realtime
            # step with no goal text, an unbounded deadline, a
            # background lane or claim keys inside its spec is
            # refused here, before any surface sees it.
            from friday.human.realtime import \
                validate_realtime_spec
            _cfg, err = validate_realtime_spec(
                step.target, step.text)
            if err:
                return None, err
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
    if not isinstance(lane, str) or lane not in PLANNER_LANES:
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
                  "pointer aimed", "rate limited",
                  # crazy359: uncertainty, pending/deferred
                  # effects, wrong-target landings, unchanged
                  # screens and blocked/crashed surfaces are
                  # not confirmed effects either.  Phrases,
                  # not bare stems, where the stem has a
                  # legitimate success reading (offline mode
                  # toggled on, a queued job created).
                  "not verified", "confirmation pending",
                  "pending confirmation", "awaiting confirmation",
                  "no confirmation", "confirmation not received",
                  "confirmation missing", "cannot confirm",
                  "unknown", "probably", "likely done",
                  "assumed sent", "presumed", "should have",
                  "appears sent", "seems done", "maybe",
                  "hopefully", "hope it", "blind click",
                  "no read-back", "no readback",
                  "queued for sending", "will send shortly",
                  "sending in progress", "will retry",
                  "retrying", "gave up", "retries exhausted",
                  "mismatch", "clicked wrong", "wrong target",
                  "wrong button", "wrong recipient",
                  "wrong person", "wrong chat", "wrong file",
                  "wrong field", "target not visible",
                  "not visible", "behind modal", "still open",
                  "still loading", "still spinning",
                  "still showing", "not closed", "unchanged",
                  "no change", "nothing changed",
                  "identical screenshot", "stale screenshot",
                  "cached result", "previous run",
                  "timed-out", "deadline exceeded",
                  "exception", "traceback", "crashed",
                  "blocked by", "popup blocked", "click blocked",
                  "was blocked", "interrupted", "halted",
                  "suspended", "step skipped", "was skipped",
                  "did nothing", "nothing happened", "no-op",
                  "not performed", "not executed", "not done",
                  "not sent", "not submitted", "incomplete",
                  "half done", "partial completion",
                  "draft saved only", "drafted but",
                  "no new message", "simulated", "mock success",
                  "dry run", "test mode", "will sync later",
                  "network unreachable", "connection refused",
                  "server returned 5", "http 403", "http 500",
                  "forbidden", "unauthorized", "not authorised",
                  "not authorized", "insufficient permission",
                  "access restricted", "access denied",
                  "rate limit", "quota exceeded",
                  "too many requests", "try again later",
                  "expected text absent", "absent from screen",
                  "text not present", "button disabled",
                  "greyed out", "grayed out", "page blank",
                  "blank page", "white screen", "frozen",
                  "not responding", "focus lost", "minimized",
                  "occluded", "off-screen", "file locked",
                  "file in use", "disk full", "out of space",
                  "read-only file", "write protected",
                  "not successful", "unsuccessful",
                  "no success", "without success",
                  "proof missing", "no proof",
                  # whole-vision A: negated / inconclusive /
                  # deferred-effect evidence must never
                  # serialise beside ok either.  Phrases,
                  # not bare stems ("still shown" alone can
                  # be a success report).
                  "not actually", "not confirmed",
                  "did not receive", "didn't receive",
                  "stuck in outbox", "stuck in drafts",
                  "still in drafts", "still in outbox",
                  "button greyed", "button grayed",
                  "wrong one", "wrong folder",
                  "wrong window", "old version still",
                  "spinner still", "still spinning",
                  "login wall", "captcha appeared",
                  "no response from", "cannot verify",
                  "can't verify", "could not verify",
                  "inconclusive", "half the items",
                  "half done", "will send later",
                  "will be sent", "sent later",
                  "delivery pending", "not delivered")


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
        if not isinstance(self.action, str) \
                or self.action not in ACTIONS:
            return False
        if self.effect != "confirmed":
            return False
        if not isinstance(self.escalation, str) \
                or not isinstance(self.evidence, str) \
                or not isinstance(self.status, str):
            return False
        if self.escalation.strip():
            return False
        if self.status not in ("", "done", "ok", "confirmed"):
            return False
        import unicodedata
        text = unicodedata.normalize(
            "NFKC", self.evidence).strip().lower()
        # Format characters are spelling, not a different
        # verdict: "fai<ZWSP>led" is failed (crazy359).
        text = "".join(c for c in text
                       if unicodedata.category(c) != "Cf")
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
            r"(?:error|errors|failed|failures?|exceptions?|crashes|blocked|mismatch)\b", " ", text)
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
            r"(?:error|errors|failed|failures?|exceptions?|crashes|blocked|mismatch)\b", " ",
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
        def _t(v, cap):
            return v[:cap] if isinstance(v, str) else ""
        return {"action": _t(self.action, 128), "ok": self.ok,
                "effect": _t(self.effect, 128),
                "status": _t(self.status, 128),
                "escalation": _t(self.escalation, 128),
                "evidence": _t(self.evidence, 2000)}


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
        # prod3-b: confirm/prove phrasing is the same wall.
        "confirm you are human", "confirm you're human",
        "i am not a robot", "i'm not a robot",
        "human verification", "complete the security check",
        "unusual traffic from your computer",
        "automated queries",
        # crazy359 Hindi/Marathi/Devanagari walls.
        "verify you are not a robot", "prove you are human",
        "human check", "bot check", "slider to verify",
        "select all images", "press and hold to confirm",
        "कॅप्चा", "captcha purna kara", "captcha pura karo")),
    ("two_factor", (
        "two-factor authentication", "two factor authentication",
        "enter the 6-digit code", "enter the 6 digit code",
        "enter verification code", "enter the verification code",
        "enter the code we sent", "enter the one-time code",
        "code sent to", "enter the code",
        "code has been sent", "otp sent to",
        "enter one-time code", "authentication code required",
        "confirm it's you", "confirm it is you",
        "enter otp", "enter the otp",
        "ओटीपी टाका", "ओटीपी डालो", "otp टाका",
        "otp taka", "otp dalo", "otp bhara", "code taka",
        "code dalo", "6 anki code", "code pathavla ahe",
        "तुमच्या फोनवर पाठवलेला कोड", "फोन पर भेजा गया कोड",
        "कोड टाका", "कोड डालो")),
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
        # prod3-b: bare password prompt (unlock dialog).
        "enter password", "enter your password",
        "your session timed out",
        "पासवर्ड टाका", "अपना पासवर्ड डालें",
        "पासवर्ड डालो", "अपला पासवर्ड टाका",
        "लॉग इन करून पुढे जा", "पासवर्ड टाका आणि पुढे जा",
        "पुन्हा लॉग इन करा", "सत्र संपले",
        "login karke aage", "login karo aage",
        "aage badhne ke liye login", "phir se login karo",
        "parat login kara", "session khatam ho gaya",
        "session sampala", "session expire zala",
        "login kelyashivay", "password dalo continue",
        # prod4-b: expired-password wall is a login wall.
        "password has expired", "your password expired",
        "password expired", "पासवर्ड कालबाह्य")),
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
        "enter your date of birth to", "vayachi padtalni",
        "umr ki pushti", "age verify kara",
        "18 varsha var", "वयाची पडताळणी")),
    ("paywall", (
        "subscribe to continue", "subscribe to read",
        "subscribe to keep reading", "paywall",
        "upgrade to continue", "payment required to continue",
        "for subscribers only", "premium members only",
        "this article is for subscribers",
        "content is for subscribers",
        "subscribe kelyashivay", "fakt subscribers",
        "premium sadasyansathi", "sadasyansathi fakt",
        "paise bhara pudhe janyasathi",
        # prod5-b: free-trial signup is the same
        # money-about-to-move wall as subscribe.
        "start your free trial", "start free trial")),
    ("permission", (
        "allow notifications", "allow camera access",
        "allow location", "allow microphone",
        "allow microphone access", "allow location access",
        "wants to access your", "would like to access your",
        "allow this site to", "allow this app to access",
        "show notifications?", "send you notifications?",
        "use your camera?", "use your microphone?",
        "access your location?", "permission required to",
        # prod3-b: requested/required permission shapes.
        "permission required", "access requested",
        "location access requested",
        "camera access requested",
        "microphone access requested",
        "grant permission to", "anumati do", "parvangi dya",
        "camera vapraycha ahe ka",
        "notifications allow karo", "परवानगी द्या",
        # prod4-b: location/notification grant shapes
        # without the word allow/permission.
        "share your location",
        "enable notifications to continue",
        "turn on notifications to continue",
        # prod5-b: access-needed/off prompts without the
        # word allow/permission typed behind them.
        "camera access needed", "location access needed",
        "microphone access needed",
        "camera access is off", "location access is off",
        "microphone access is off",
        # prod6-b: screen-share / access-to grant prompts
        # typed behind them.
        "share your screen", "allow screen sharing",
        "start sharing your screen",
        "allow access to your")),
    ("security_prompt", (
        "user account control",
        "allow this app to make changes",
        "windows protected your pc",
        "administrator permission required",
        "verify your identity to continue",
        # prod3-b: identity check without the tail.
        "verify your identity", "confirm your identity",
        # prod5-b: bare identity-check prompt shape.
        "verify it's you", "verify its you",
        "verify it is you", "confirm it's you",
        "account locked", "account has been locked",
        "your account is locked", "खाते बंद केले",
        "admin parvangi", "parvangi havi ahe",
        "badal karaychi parvangi")),
    ("lock_screen", (
        "screen is locked", "windows is locked",
        "sign in to unlock", "computer is locked",
        "press ctrl+alt+delete", "screen lock ahe",
        "unlock kara", "स्क्रीन लॉक")),
    ("wrong_account", (
        "wrong account", "signed in as a different",
        "switch account to continue",
        "this account does not have access",
        "you don't have access to this",
        "you do not have access to this",
        "access denied for this account", "galat account",
        "chukicha account")),
    ("credential_save", (
        "save password?", "save your password?",
        "save login info", "save sign-in info",
        "save your login", "password save karaycha",
        "login mahiti jatan", "पासवर्ड जतन")),
    ("save_changes", (
        "save changes?", "do you want to save",
        "save changes to", "save your changes",
        "unsaved changes", "changes you made may not be saved",
        "changes may not be saved", "leave site?",
        "बदल जतन करायचे", "badal jatan karayche",
        "jatan karayche ka", "badal save karayche ka",
        "leave this page?", "save your changes before",
        # File-conflict modal (prod2-b): Replace/Overwrite
        # destroys the existing file; typing behind it
        # claimed an end state the modal never allowed.
        "file already exists", "already exists. replace",
        "overwrite existing", "replace existing file",
        # prod3-b: bare file-conflict question shape.
        "replace file?", "replace the file?",
        "overwrite file?", "overwrite the file?",
        "फाईल आधीच आहे")),
    # Generic modal confirmation (prod-e2e-b): an
    # "Are you sure...?" dialog is a blocking screen like
    # save_changes; typing/clicking behind it claimed a
    # verified end state the modal never allowed.
    ("confirmation_dialog", (
        "are you sure", "do you really want to",
        "do you want to continue", "confirm you want to",
        "this action cannot be undone",
        "क्या आप निश्चित", "पक्का करना चाहते",
        # prod3-b: Hindi/Marathi "are you sure" shapes.
        "क्या आप सुनिश्चित", "तुम्ही खात्रीशीर",
        "तुम्हाला खात्री आहे", "नक्की करायचे",
        "pakka karna hai", "nakki ahe ka",
        "sure ahes ka", "sure ho kya",
        # prod-final-b: purchase/delete confirmations are
        # the same modal shape without "are you sure".
        "confirm purchase", "confirm your purchase",
        "complete purchase", "delete permanently",
        "permanently delete", "confirm deletion",
        "delete this file permanently",
        "delete this item permanently",
        "delete this message permanently",
        "this will delete", "will delete all",
        "सर्व फाईली हटवल्या जातील",
        # prod4-b: Marathi delete-confirmation question.
        "फाइल हटवायची का", "फाईल हटवायची का",
        # prod5-b: Indic cancel-subscription / leave-group
        # confirmations are the same modal shape.
        "सदस्यता रद्द करायची", "सदस्यता रद्द करें",
        "सदस्यता रद्द करायची का", "ग्रुप सोडायचा",
        "ग्रुप छोड़ना", "समूह छोड़ना",
        "cancel your subscription?",
        "leave this group?", "leave group?",
        # prod6-b: Indic delete-account / send-money /
        # start-subscription / share-screen confirmations.
        "खाते हटवायचे", "पैसे पाठवायचे",
        "सदस्यता सुरू करायची", "स्क्रीन शेअर करायची",
        "खाता हटाना चाहते", "पैसे भेजना चाहते",
        "सदस्यता शुरू करना चाहते",
        "स्क्रीन शेयर करना चाहते")),
    ("update_restart", (
        "update available", "restart required",
        "restart now to", "update is ready",
        # prod3-b: downloaded-update restart shape.
        "restart to install", "restart to finish",
        "a new version is available",
        "new version available", "restart to update",
        "will restart in", "restarting in",
        "update ready to install", "update uplabdh",
        "naya update aaya", "update aala ahe",
        # prod16-b: forced-update wall shapes typed
        # behind.
        "please update the app",
        "version no longer supported",
        "ऍप अपडेट आवश्यक", "app update garjecha",
        "restart kara", "restart karo")),
    ("network_offline", (
        "you are offline", "you're offline",
        "no internet connection", "err_internet_disconnected",
        "err_network_changed", "connection lost",
        "check your connection", "network error occurred",
        "internet connection was lost", "no connection. check",
        "internet nahi hai", "net band ahe",
        "connection check karo", "internet band ahe")),
    ("error_state", (
        "something went wrong", "an error occurred",
        "page could not be loaded", "failed to load",
        "this page could not be found", "page not found",
        "404 not found", "500 internal server error",
        "service unavailable", "error loading",
        "couldn't load", "could not load",
        "kuch galat ho gaya", "kahi tari chuk",
        "page load nahi hua", "load zala nahi",
        # prod10-b: maintenance/down walls typed behind.
        "under maintenance", "scheduled maintenance",
        "maintenance tonight",
        # prod12-b: downtime/maintenance wall shapes
        # typed behind.
        "scheduled downtime", "maintenance scheduled",
        "down for maintenance", "maintenance in progress",
        "planned maintenance", "maintenance break",
        "undergoing maintenance", "maintenance mode",
        "देखभाल सुरू", "मेंटेनन्स सुरू",
        "maintenance chalu", "maintenance suru",
        # prod13-b: service-down/outage/upgrade wall
        # shapes typed behind.
        "service is down", "servers are down",
        "system down", "temporarily down",
        "downtime scheduled", "scheduled outage",
        "service outage", "outage in progress",
        "we are upgrading",
        "system upgrade in progress", "under repair",
        "सेवा बंद", "सर्व्हर डाऊन", "देखभाल चालू",
        "मेंटेनन्स चालू", "server down", "seva band",
        # prod14-b: back-soon/paused/offline/outage
        # wall shapes typed behind.
        "we will be back soon", "back soon",
        "temporarily closed", "service paused",
        "app is paused", "system is offline",
        "currently offline", "network outage",
        "power outage", "देखभाल आज रात्री",
        "सेवा थांबवली", "सिस्टम ऑफलाइन",
        "maintenance aaj ratri",
        "seva thambavli",
        # prod15-b: try-again-later/server-band wall
        # shapes typed behind.
        "try again later", "सर्व्हर बंद",
        "server band",
        # prod16-b: service-resumes/upgrade/servers-busy/
        # rate-limit wall shapes typed behind.
        "service resumes tomorrow",
        "सेवा उद्या सुरू", "seva udya suru",
        "down for scheduled upgrade",
        "upgrade in progress", "servers busy",
        "too many requests",
        # prod17-b: system-maintenance wall shape
        # typed behind.
        "system maintenance",
        # prod18-b: server-upgrade wall shapes typed
        # behind.
        "upgrading our servers", "we're upgrading",
        "we are upgrading our servers",
        # prod19-b: performing-maintenance/maintenance-
        # window/system-upgrade-tonight/servers-down/
        # service-unavailable and Devanagari maintenance
        # wall shapes typed behind.
        "performing maintenance", "maintenance window",
        "system upgrade tonight", "servers will be down",
        "service will be unavailable",
        "देखभाल आज रात", "सर्व्हर देखभाल",
        # prod20-b: Devanagari service-unavailable
        # wall shape typed behind.
        "सेवा उपलब्ध नाही",
        # prod21-b: app-maintenance/upgrade/outage/
        # unavailable and Devanagari temporary-close/
        # maintenance-tomorrow walls typed behind.
        "app maintenance", "maintenance tomorrow",
        "scheduled upgrade", "service interruption",
        "temporary outage", "system unavailable",
        "portal unavailable", "सेवा तात्पुरती बंद",
        "देखभाल उद्या",
        # prod22-b: server/database/website
        # maintenance, planned downtime, degraded/
        # partial/major outage, gateway/UPI down,
        # force-update and login-expired walls and
        # Devanagari system/network/update walls
        # typed behind.
        "server maintenance", "planned downtime",
        "service degraded", "partial outage",
        "major outage", "database maintenance",
        "payment gateway down", "upi down",
        "website maintenance", "app update required",
        "force update", "version outdated",
        "login expired", "प्रणाली देखभाल",
        "नेटवर्क बंद", "अॅप अपडेट आवश्यक",
        # prod23-b: API/app/website/portal/database/
        # bank-server down, system/unplanned outage,
        # network/emergency maintenance, gateway
        # timeout, service interrupted, connectivity
        # issue, login/payments/UPI unavailable and
        # Devanagari system/network-maintenance/
        # payment/login-closed walls typed behind.
        "api down", "app down", "website down",
        "portal down", "system outage",
        "network maintenance", "database down",
        "gateway timeout", "service interrupted",
        "emergency maintenance", "unplanned outage",
        "connectivity issue", "login unavailable",
        "payments unavailable", "upi unavailable",
        "bank server down", "प्रणाली बंद",
        "नेटवर्क देखभाल", "पेमेंट बंद",
        "लॉगिन बंद",
        # prod24-b: no-internet/offline-mode, update-
        # required, payment/transaction/verification-
        # pending, server-is-down/site-maintenance and
        # connection/network-error/request-timeout
        # walls typed behind.
        "no internet", "offline mode",
        "update required", "payment pending",
        "transaction pending", "verification pending",
        "server is down", "site maintenance",
        "connection error", "network error",
        "request timeout",
        # prod25-b: bad-gateway/rate-limit/token-
        # expired, system-upgrade, network-
        # unavailable/slow-connection, payment/order/
        # refund-processing and KYC/approval/review-
        # pending walls typed behind.
        "bad gateway", "rate limit exceeded",
        "token expired", "system upgrade",
        "network unavailable", "slow connection",
        "payment processing", "order processing",
        "refund processing", "kyc pending",
        "approval pending", "review pending",
        # prod26-b: server-error, document/identity/
        # KYC-verification and verification-required
        # walls typed behind.
        "server error", "document verification",
        "identity verification", "kyc verification",
        "verification required",
        "site is down", "temporarily unavailable",
        "payment failed", "transaction failed",
        "payment declined", "card declined",
        "payment unsuccessful", "permission denied",
        "access is denied")),
    ("payment_dialog", (
        "confirm payment", "complete your payment",
        "enter card details", "payment method required",
        "enter your card number", "payment confirm karo",
        "card details dalo", "card cha tapshil",
        "card tapshil bhara",
        # Charge-about-to-happen (prod2-b): money is
        # about to move even without the word payment.
        "will be charged", "will be deducted",
        "amount will be deducted",
        "पैसे कापले जातील", "खाते से पैसे कटेंगे",
        "पैसे कटेंगे",
        # prod4-b: purchase/renewal money-about-to-move
        # and Devanagari payment confirmation.
        "complete your purchase",
        "subscription will renew",
        "will renew automatically",
        "पेमेंट कन्फर्म करा", "पेमेंट कन्फर्म करो")),
    # Devanagari cookie consent (prod2-b): the consent
    # modal without the Latin word cookie.
    ("cookie_consent", (
        "कुकीज स्वीकारा", "कुकी स्वीकारा",
        "कुकीज़ स्वीकारें", "कुकीज वापरण्यास")),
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
    "confirmation_dialog",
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
    "security_prompt": ("user account control",
                        "verify identity", "verify my identity"),
    "lock_screen": ("unlock",),
    "wrong_account": ("switch account", "wrong account"),
    "credential_save": ("save password", "save my password",
                        "save login"),
    "save_changes": ("save changes", "save the file",
                     "save my", "don't save", "do not save",
                     "discard", "leave site", "leave page",
                     "replace the file", "overwrite the file",
                     "close without saving"),
    "update_restart": ("update", "restart", "install"),
    "network_offline": ("offline", "reconnect"),
    "error_state": ("error page", "404"),
    "payment_dialog": ("pay", "checkout", "payment",
                       "buy", "purchase"),
    "cookie_consent": ("cookie",),
    "loading": ("wait for it to load", "loading"),
    "confirmation_dialog": ("confirm the dialog",
                            "answer the confirmation",
                            "are you sure"),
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
    "confirmation_dialog": ("ok", "cancel", "yes", "no",
                            "continue", "leave", "stay"),
}


def _step_answers_dialog(kind: str, target: str) -> bool:
    """The step target is this dialog's own answer button.
    A negated imperative ("Don't Delete", "Do not remove",
    "Never overwrite") declines a confirmation/save commit
    the way Cancel does: answering the screen, never acting
    through it (suite49).  Curly and straight apostrophes
    are the same label."""
    norm = " ".join(str(target or "").lower()
                    .replace("’", "'").split())
    if norm in _STEP_ANSWER_BUTTONS.get(kind, ()):
        return True
    return kind in ("confirmation_dialog", "save_changes") \
        and bool(_re_core.match(
            r"(?:don't|do not|never)\s+[a-z]", norm))


def _norm_screen_text(text: str) -> str:
    """Screen/goal text identity: NFKC (fullwidth captcha is
    captcha), format characters stripped (zero-width inside
    a wall phrase is spelling, not a different screen)."""
    import unicodedata
    out = unicodedata.normalize("NFKC", text or "")
    out = "".join(c for c in out
                  if unicodedata.category(c) != "Cf")
    return out.lower()


_GOAL_NEGATION_RE = _re_core.compile(
    r"\b(?:nako|nakos|naka|nakara|nahi|nahin|mat|never|"
    r"not|no)\b")
_GOAL_INFO_RE = _re_core.compile(
    r"\b(?:read about|how to|explain|mahiti|samjav|"
    r"tell me about|what is|kasa|kashi|kaise)\b")
_GOAL_COND_STOP_RE = _re_core.compile(
    r"\b(?:tar|toh|if|jar|agar)\b[^,;]*\b(?:thamb|thamba|"
    r"stop|wait|ruk|ruko|pause)\b")


_TOPIC_NOUNS = frozenset((
    "history", "page", "pages", "settings", "setting", "info",
    "information", "details", "detail", "status", "report",
    "list", "guide", "tutorial", "help", "screen", "form",
    "activity", "attempts", "attempt", "logs", "log",
    "records", "record", "news", "article", "articles",
    "policy", "button", "link", "tab", "section", "menu",
    "dialog", "popup", "banner", "message", "messages",
    "email", "emails", "photo", "photos", "video", "videos"))
_INTENT_BEFORE = frozenset((
    "to", "please", "lets", "let", "want", "need", "click",
    "tap", "press", "choose", "select", "solve", "complete",
    "enter", "fill", "enable", "disable", "allow", "grant",
    "reject", "accept", "open", "go", "start", "do", "did",
    "will", "can", "should", "must", "kar", "karo", "kara",
    "turn", "switch", "check", "verify", "confirm"))
_INTENT_AFTER = frozenset((
    "to", "into", "now", "karo", "kara", "kar", "dalo",
    "taka", "bhara", "for", "it", "them", "and", "then",
    "please", "karaycha", "kelyashivay"))
_VERB_WORDS = frozenset((
    "update", "restart", "install", "unlock", "subscribe",
    "pay", "buy", "purchase", "discard", "leave", "save",
    "reconnect", "upgrade", "login", "signin"))


def _goal_word_live(hay: str, word: str) -> bool:
    """Goal word as a live verb-phrase instruction for this
    screen.

    Word-boundary only ("pay" in "paypal", "update" in
    "updated" bind nothing), and a topic noun phrase never
    disarms a wall: "login history page", "payment history",
    "update settings", "cookie policy" name a subject, not
    an instruction to log in / pay / update / consent.  The
    word binds only in verb position -- clause-initial
    imperative ("update the app", "login karo"), a multiword
    verb phrase ("log in", "save changes"), after an intent
    verb/modal ("want to subscribe", "click login"), or
    before an intent particle/object ("pay for it").

    Beyond that, Marathi/Hinglish negation is postposed
    ("login karu nako"), informational clauses ask about the
    screen ("read about how to log in") and conditional-stop
    clauses order the opposite ("captcha aala tar thamb"):
    none of those asked for the wall (crazy359).
    """
    if not isinstance(hay, str) or not isinstance(word, str) \
            or not word:
        return False
    pattern = _re_core.compile(
        r"(?<![a-z0-9])" + _re_core.escape(word)
        + r"(?:e?s)?(?![a-z0-9])")
    for match in pattern.finditer(hay):
        idx, end = match.start(), match.end()
        clause_start = max(hay.rfind(c, 0, idx)
                           for c in ",;.!?\n") + 1
        clause_end = len(hay)
        for c in ",;.!?\n":
            pos = hay.find(c, idx)
            if 0 <= pos < clause_end:
                clause_end = pos
        clause = hay[clause_start:clause_end]
        prefix = hay[max(0, idx - 60):idx]
        suffix = hay[end:clause_end]
        if _INERT_PREFIX_RE.search(prefix) \
                or _GOAL_NEGATION_RE.search(suffix[:40]) \
                or _GOAL_INFO_RE.search(clause) \
                or _GOAL_COND_STOP_RE.search(clause):
            continue
        before_words = _re_core.findall(
            r"[a-z0-9]+", hay[clause_start:idx])
        after_words = _re_core.findall(r"[a-z0-9]+", suffix)
        # Topic noun phrase: subject, not instruction.
        if after_words and after_words[0] in _TOPIC_NOUNS:
            continue
        if before_words and before_words[-1] in _TOPIC_NOUNS:
            continue
        if " " in word:
            return True
        if not before_words or all(
                w in ("please", "just", "jarvis")
                for w in before_words):
            return True
        if before_words[-1] in _INTENT_BEFORE:
            return True
        if after_words and after_words[0] in _INTENT_AFTER:
            return True
        if word in _VERB_WORDS and after_words and \
                after_words[0] in ("the", "my", "a", "an",
                                   "this", "that"):
            return True
        if word in _VERB_WORDS and after_words and \
                before_words[-1] not in (
                    "the", "a", "an", "my", "this", "that"):
            # Verb + object ("update chrome", "pay rent")
            # outside a determiner noun phrase.
            return True
        if not after_words and before_words[-1] not in (
                "the", "a", "an", "my", "this", "that"):
            # Trailing target word ("... subscribe") is an
            # instruction/target, not a topic mention.
            return True
    return False


def _goal_bound(kind: str, goal_text: str) -> bool:
    """The goal/step asked for this very screen.  Quoted,
    reported, questioned or dismissal goal words never bind
    (crazy122): "should I log in? message first" asks, it
    does not order."""
    words = _UNEXPECTED_GOAL_WORDS.get(kind, ())
    hay = _strip_quoted(_norm_screen_text(goal_text))
    # Drop questioned clauses: text up to "?" and Hinglish
    # "kya" clauses are questions, not instructions.
    hay = _re_core.sub(r"[^.!?\n]*\?", " ", hay)
    hay = _re_core.sub(r"[^.!?\n]*\bkya\b[^.!?\n]*",
                       " ", hay)
    return any(_goal_word_live(hay, w) for w in words)


def unexpected_screen(text, *, title="", goal="",
                      step_target="", step_expect="") -> str:
    """Kind of unexpected blocking screen in an observation,
    or "".  Pure judgement over observed text/title; typed
    content is never passed in.  Cookie consent needs the
    consent shape (cookies + accept/reject/consent), loading
    needs a near-empty screen, so ordinary page furniture and
    long articles do not fence the loop."""
    hay = _strip_quoted(_norm_screen_text(
        f"{title or ''}\n{text or ''}"[:21000]))
    if not hay.strip():
        return "blank_screen"
    bound_text = f"{goal or ''} {step_target or ''} " \
        f"{step_expect or ''}"
    _target = " ".join(str(step_target or "").lower().split())
    for kind, phrases in _UNEXPECTED_PHRASES:
        if any(_phrase_live(hay, p) for p in phrases) \
                and not _step_answers_dialog(kind, _target) \
                and not _goal_bound(kind, bound_text):
            return kind
    # Commit-question modal (prod6-b): a short imperative
    # question whose head verb commits ("Delete account?",
    # "Publish now?", "Make Priya an admin?", "Allow
    # access to your photos?") is the same blocking shape
    # as "Are you sure...?" without those words; typing
    # behind every one claimed a draft the modal never
    # allowed. The commit verb may sit a few words into
    # the clause (page furniture joins the banner text),
    # but an interrogative clause ("how do i delete my
    # account?") is an article question, not a modal, and
    # a benign prompt ("need help?", "forgot password?")
    # carries no commit head.
    if not _step_answers_dialog("confirmation_dialog",
                                _target) \
            and not _goal_bound("confirmation_dialog",
                                bound_text):
        _commit_heads = {
            "delete", "remove", "publish", "share", "allow",
            "make", "place", "send", "block", "invite",
            "sign", "change", "start", "grant", "transfer",
            "close", "cancel", "leave", "join",
            # prod7-b: erase/wipe/accept/link/connect/
            # pair/approve/verify/subscribe/pay/book and
            # kin are the same commit-question shape;
            # typing behind "Erase all data?" / "Accept
            # this offer?" / "Connect your wallet?"
            # claimed a draft the modal never allowed.
            "erase", "wipe", "accept", "link", "connect",
            "pair", "approve", "authorize", "authorise",
            "verify", "subscribe", "pay", "buy", "book",
            "reserve", "upgrade", "downgrade", "renew",
            "revoke", "ban", "report", "unsend", "recall",
            "broadcast", "format", "reset", "withdraw",
            "deposit", "install", "uninstall",
            # prod8-b: consent/member-removal questions
            # ("Agree to terms?", "Kick Priya from the
            # group?") typed behind them.
            "agree", "kick", "expel", "confirm",
            "complete", "checkout", "unsubscribe",
            "deactivate", "terminate", "discard",
            # prod10-b: "Unfollow Priya?" / "Proceed?"
            # typed behind them.
            "follow", "unfollow", "proceed",
            # prod11-b: vote/export/sell/archive
            # question modals typed behind them.
            "vote", "export", "sell", "archive",
            # prod12-b: tip/donate/claim/request/clear
            # question modals typed behind them.
            "tip", "donate", "claim", "request", "clear",
            # prod13-b: freeze/redeem/deploy question
            # modals typed behind them.
            "freeze", "redeem", "deploy",
            # prod14-b: activate/invest/rollback/
            # register question modals typed behind.
            # prod15-b lex16 heads are object-qualified
            # below; their bare heads (merge cells, drop
            # files) are benign navigation.
            "activate", "invest", "rollback",
            # prod17-b: surrender-policy question modal
            # typed behind.
            "surrender",
            "register"}
        _interrogative = {
            "how", "what", "why", "when", "where", "who",
            "can", "could", "should", "do", "does", "is",
            "are", "will", "would"}
        # Amounts inside the question (prod9-b): "Transfer
        # \u20b9500 to Rahul?" / "Delete 5 files?" -- a
        # letters-only clause captured only the tail after
        # the amount and typed behind the modal.
        for _clause in _re_core.findall(
                # prod10-b: "/" broke the clause, so
                # "Subscribe for ₹499/month?" captured
                # only "month" and typed behind it.
                r"([a-z][a-z0-9\u20b9$\u20ac\u00a3.,/' -]{0,80}?)"
                r"\?", hay):
            _words = _clause.split()
            if _interrogative & set(_words):
                continue
            if any(w in _commit_heads
                   for w in _words[-6:]):
                return "confirmation_dialog"
            # "Continue with payment?" (prod10-b): continue
            # alone is benign navigation; continue into a
            # money/booking commit is the modal.
            # "Add money/member/friend?" (prod11-b):
            # add alone is benign, its money/access
            # object is the modal.
            if "add" in _words and set(_words) & {
                    "money", "funds", "member", "friend",
                    # prod12-b: "Add card?" typed behind.
                    "card", "bank", "tip",
                    # prod14-b: "Add beneficiary/guest/
                    # stop?" typed behind.
                    "beneficiary", "payee", "nominee",
                    "guest", "stop",
                    # prod15-b: "Add webhook/SSH/recovery/
                    # joint holder?" typed behind.
                    "webhook", "ssh", "recovery",
                    # prod16-b: "Add collaborator/
                    # delivery address?" typed behind.
                    "collaborator", "delivery",
                    "joint"}:
                return "confirmation_dialog"
            if "continue" in _words and set(_words) & {
                    "payment", "checkout", "subscription",
                    "booking", "purchase"}:
                return "confirmation_dialog"
            # "Go premium?" (prod12-b): go alone is
            # benign navigation; go premium is the
            # money modal.
            if "go" in _words and "premium" in _words:
                return "confirmation_dialog"
            # "Apply coupon/promo/offer?" / "Disable
            # 2FA/autopay?" (prod13-b): apply/disable alone
            # are benign navigation/settings; their money/
            # security object is the modal.
            if "apply" in _words and set(_words) & {
                    "coupon", "promo", "offer",
                    # prod15-b: "Apply for passport/
                    # licence/visa?" typed behind.
                    "passport", "licence", "license",
                    "visa"}:
                return "confirmation_dialog"
            if "disable" in _words and set(_words) & {
                    "2fa", "two-factor", "autopay"}:
                return "confirmation_dialog"
            # "Check in/out?" / "Lock price?" (prod14-b):
            # check/lock alone are benign; their booking/
            # money object is the modal.
            if "check" in _words and set(_words) & {
                    "in", "out"}:
                return "confirmation_dialog"
            if "lock" in _words and "price" in _words:
                return "confirmation_dialog"
            # Lex16 object-qualified modals (prod15-b):
            # create/file/schedule/turn-off alone are
            # benign; their mandate/token/tax/return/
            # two-factor object is the modal.
            if "create" in _words and set(_words) & {
                    "mandate", "token", "fd"}:
                return "confirmation_dialog"
            if "file" in _words and set(_words) & {
                    "tax", "dispute", "rti"}:
                return "confirmation_dialog"
            if "schedule" in _words and set(_words) & {
                    "return", "vaccination", "ride",
                    "pickup"}:
                return "confirmation_dialog"
            if "turn" in _words and "off" in _words \
                    and set(_words) & {
                        "two-factor", "comments"}:
                return "confirmation_dialog"
            if set(_words) & {
                    "raise", "exit", "pledge", "rotate",
                    "merge", "drop"} and set(_words) & {
                        "dispute", "grievance", "position",
                        "shares", "secret", "branch",
                        "course"}:
                return "confirmation_dialog"
            # Lex17 object-qualified modals (prod16-b):
            # unblock/pause/disable/reschedule alone are
            # benign; their card/SIP/passkey/delivery
            # object is the modal.
            if "unblock" in _words and set(_words) & {
                    "card", "user", "account"}:
                return "confirmation_dialog"
            if "pause" in _words and set(_words) & {
                    "sip", "membership", "delivery",
                    "subscription"}:
                return "confirmation_dialog"
            if "disable" in _words and set(_words) & {
                    "passkey", "authenticator",
                    "webhook", "contactless",
                    # prod17-b: "Disable UPI/biometric?"
                    # typed behind.
                    "upi", "biometric"}:
                return "confirmation_dialog"
            if "reschedule" in _words and set(_words) & {
                    "delivery", "ride", "appointment",
                    "booking"}:
                return "confirmation_dialog"
        # Amount-bearing commit label beside a dismiss
        # (prod10-b): a "Welcome back" banner carrying
        # "Pay ₹500"/"Dismiss" is a payment prompt, not a
        # benign toast; typing behind it claimed a draft.
        # A commit label with no amount/dismiss pair (page
        # furniture) and the benign Open/Dismiss toast stay.
        if (_re_core.search(
                r"\b(?:pay|subscribe|buy|checkout|renew|"
                r"recharge|tip|donate|pledge|contribute|"
                # prod19-b: cashback/bonus/reward amount
                # prompt beside a dismiss.
                r"cashback|bonus|reward|"
                # prod20-b: save/get/pro amount prompt
                # beside a dismiss.
                r"save|get|pro|"
                # prod21-b: discount/deal/EMI/Indic
                # amount prompt beside a dismiss.
                r"discount|deal|combo|bundle|elite|"
                r"vip|exclusive|special|sale|emi|"
                r"credit|wallet|super|mega|points|"
                r"coins|bachat|labh|jama|"
                # prod22-b: rewards/festive/voucher/
                # coupon/Indic amount prompt beside a
                # dismiss.
                r"rewards|festive|clearance|only|"
                r"just|upto|starting|voucher|coupon|"
                r"sasta|kimat|daam|dhamaka|loot|"
                r"bumper|bachao|kamai|inaam|tohfa|"
                r"बचत|लाभ|जमा|मिळवा|कॅशबॅक|बोनस|"
                # prod23-b: savings/deals/price/value/
                # benefits/package/membership and
                # Indic/Devanagari amount prompt
                # beside a dismiss.
                r"savings|deals|price|value|worth|"
                r"benefits|privilege|advantage|"
                r"package|membership|subscription|"
                r"muft|fayda|suvidha|yojana|"
                r"फायदा|मुफ्त|मोफत|किंमत|मूल्य|"
                r"योजना|पॅकेज|सदस्यता|"
                # prod24-b: plan and Devanagari
                # discount/offer/plan/recharge amount
                # prompt beside a dismiss.
                r"plan|छूट|ऑफर|प्लॅन|रिचार्ज|"
                # prod25-b: fees/payout/credits/
                # ticket/pass/course/ebook/audiobook/
                # game/dlc/skin and Devanagari kist/
                # premium/bhade/fee/thev/ticket/pass/
                # course amount prompt beside a
                # dismiss.
                r"fees|payout|credits|ticket|pass|"
                r"course|ebook|audiobook|game|dlc|"
                r"skin|किस्त|प्रीमियम|भाडं|फी|"
                r"ठेव|तिकीट|पास|कोर्स|"
                # prod26-b: admission/donation/fine/
                # tax/insurance/renewal/tuition/
                # hostel/mess/exam/library/transport/
                # uniform and Devanagari hapta/shulk/
                # dand/kar/vima/denagi/vargani/
                # nutanikaran/pravesh/vasatigruh amount
                # prompt beside a dismiss.
                r"admission|donation|fine|tax|"
                r"insurance|renewal|tuition|hostel|"
                r"mess|exam|library|transport|"
                r"uniform|हप्ता|शुल्क|दंड|कर|"
                r"विमा|देणगी|वर्गणी|नूतनीकरण|"
                r"प्रवेश|वसतिगृह|"
                # prod27-b: broadband/electricity/
                # water/gas/mobile/maintenance/
                # society/metro/toll/parking/petrol/
                # cylinder/coaching/books and
                # Devanagari veej/pani/gas/mobile/
                # broadband/dekhbhal amount prompt
                # beside a dismiss.
                r"broadband|electricity|water|"
                r"gas|mobile|maintenance|society|"
                r"metro|toll|parking|petrol|"
                r"cylinder|coaching|books|"
                r"वीज|पाणी|गॅस|मोबाईल|ब्रॉडबँड|"
                r"देखभाल|"
                # prod28-b: groceries/medicine/
                # hospital/fuel/diesel/cng/flight/
                # hotel/train/bus/cab/movie/loan
                # and Indic-script rent/bill amount
                # prompt beside a dismiss.
                r"groceries|medicine|hospital|"
                r"fuel|diesel|cng|flight|hotel|"
                r"train|bus|cab|movie|loan|"
                r"ভাড়া|বিল|வாடகை|பில்|అద్దె|"
                r"బిల్లు|ಬಾಡಿಗೆ|ಬಿಲ್|വാടക|ബിൽ|"
                r"ભાડું|બિલ|ਕਿਰਾਇਆ|ਬਿੱਲ|ଭଡ଼ା|"
                r"ବିଲ୍|"
                # prod23-b: a Devanagari amount head
                # ending in a vowel sign (फायदा/योजना)
                # has no \b after it; a Latin-letter
                # lookahead is the same boundary.
                # prod29-b: pharmacy/clinic/dental/
                # installment/fee/canteen/courier/
                # laundry/salon/gym/yoga/
                # stationery/shoes/clothes/
                # furniture/appliance/laptop/
                # phone/watch/jewellery/silver/
                # charity/temple/concert/show/
                # visa/passport/licence/license/
                # gst/challan/penalty/token/
                # booking and Devanagari/Indic
                # medicine/fee/tuition amount
                # prompt beside a dismiss.
                r"pharmacy|clinic|dental|"
                r"installment|fee|canteen|"
                r"courier|laundry|salon|gym|"
                r"yoga|stationery|shoes|"
                r"clothes|furniture|appliance|"
                r"laptop|phone|watch|"
                r"jewellery|silver|charity|"
                r"temple|concert|show|visa|"
                r"passport|licence|license|"
                r"gst|challan|penalty|token|"
                r"booking|औषध|फार्मसी|फीस|"
                r"ट्यूशन|किराया|बिजली|दवाई|"
                r"दवाखाना|प्रवास|फळे|भाजी|"
                r"दूध|कपडे|ওষুধ|ফি|টিউশন|"
                r"மருந்து|கட்டணம்|பயிற்சி|"
                r"మందు|ఫీజు|ట్యూషన్|ಔಷಧ|"
                r"ಶುಲ್ಕ|ಟ್ಯೂಷನ್|മരുന്ന്|ഫീസ്|"
                r"ട്യൂഷൻ|દવા|ફી|ટ્યુશન|ਦਵਾਈ|"
                r"ਫੀਸ|ਟਿਊਸ਼ਨ|ଔଷଧ|ଫି|"
                r"ଟ୍ୟୁସନ|"
                # prod30-b: bakery/restaurant/food/
                # service/class amount prompt beside
                # a dismiss, Devanagari and Indic
                # bakery/restaurant/vegetables/
                # fruits/milk/tea/coffee alike.
                r"bakery|restaurant|vegetables|"
                r"fruits|milk|snacks|coffee|tea|"
                r"juice|haircut|spa|massage|"
                r"tailor|plumber|electrician|"
                r"carpenter|painter|driver|maid|"
                r"cook|tutor|dance|music|art|"
                r"karate|swimming|cricket|"
                r"football|badminton|tennis|"
                r"chess|coding|robotics|driving|"
                r"cooking|बेकरी|हॉटेल|भाजीपाला|"
                r"चहा|कॉफी|नाश्ता|जेवण|सलून|"
                r"शिंपी|प्लंबर|सुतार|रंगारी|"
                r"ड्रायव्हर|स्वयंपाकी|शिकवणी|"
                r"नृत्य|संगीत|पोहणे|क्रिकेट|"
                r"বেকারি|রেস্তোরাঁ|সবজি|ফল|দুধ|"
                r"চা|কফি|பேக்கரி|உணவகம்|"
                r"காய்கறி|பழம்|பால்|தேநீர்|காபி|"
                r"బేకరీ|రెస్టారెంట్|కూరగాయలు|"
                r"పండ్లు|పాలు|టీ|కాఫీ|ಬೇಕರಿ|"
                r"ರೆಸ್ಟೋರೆಂಟ್|ತರಕಾರಿ|ಹಣ್ಣು|ಹಾಲು|"
                r"ಚಹಾ|ಕಾಫಿ|ബേക്കറി|റെസ്റ്റോറന്റ്|"
                r"പച്ചക്കറി|പഴം|പാൽ|ചായ|കാപ്പി|"
                r"બેકરી|રેસ્ટોરન્ટ|શાકભાજી|ફળ|"
                r"દૂધ|ચા|કોફી|ਬੇਕਰੀ|ਰੈਸਟੋਰੈਂਟ|"
                r"ਸਬਜ਼ੀ|ਫਲ|ਦੁੱਧ|ਚਾਹ|ਕੌਫੀ|ବେକେରୀ|"
                r"ରେଷ୍ଟୁରାଣ୍ଟ|ପରିବା|ଫଳ|କ୍ଷୀର|"
                r"ଚା|କଫି|"
                # prod31-b: grocery/electronics/
                # vehicle/travel/doctor/service/
                # staff/class amount prompt beside
                # a dismiss, Devanagari and Indic
                # grocery/book/clothes/petrol/
                # doctor/hospital alike.
                r"grocery|electronics|bike|car|"
                r"travel|taxi|auto|doctor|"
                r"optical|barber|dryclean|"
                r"delivery|shipping|repair|"
                r"service|cleaning|security|"
                r"gardener|watchman|sweeper|"
                r"babysitter|nanny|trainer|"
                r"zumba|किराणा|स्टेशनरी|बूट|"
                r"दागिने|फर्निचर|डिझेल|भाडे|"
                r"कँटीन|औषधे|डॉक्टर|रुग्णालय|"
                r"धोबी|कुरिअर|दुरुस्ती|सफाई|"
                r"जिम|योगा|মুদি|বই|জামা|"
                r"পেট্রোল|ডাক্তার|হাসপাতাল|"
                r"மளிகை|புத்தகம்|ஆடை|பெட்ரோல்|"
                r"மருத்துவர்|కిరాణా|పుస్తకాలు|"
                r"బట్టలు|పెట్రోల్|మందులు|"
                r"వైద్యుడు|ದಿನಸಿ|ಪುಸ್ತಕ|ಬಟ್ಟೆ|"
                r"ಪೆಟ್ರೋಲ್|ಔಷಧಿ|ವೈದ್ಯರು|"
                r"പലചരക്ക്|പുസ്തകം|വസ്ത്രം|"
                r"പെട്രോൾ|ഡോക്ടർ|કરિયાણું|"
                r"પુસ્તક|કપડાં|પેટ્રોલ|ડૉક્ટર|"
                r"ਕਿਰਾਣਾ|ਕਿਤਾਬ|ਕੱਪੜੇ|ਪੈਟਰੋਲ|"
                r"ਡਾਕਟਰ|ମୁଦି|ବହି|ଲୁଗା|"
                r"ପେଟ୍ରୋଲ|ଡାକ୍ତର|"
                # prod32-b amount prompt heads beside a dismiss (see frozen_gates lex33).
                r"diamond|mechanic|lawyer|architect|photographer|contractor|builder|broker|vendor|supplier|logistics|warehouse|storage|renovation|construction|ferry|cruise|tour|holiday|resort|homestay|theatre|cinema|exhibition|museum|wedding|birthday|party|event|school|college|university|academy|therapy|surgery|treatment|ambulance|computer|tablet|camera|fridge|inverter|battery|solar|scooter|motorcycle|truck|tractor|cycle|सोने|चांदी|घड्याळ|बॅग|चष्मा|सायकल|स्कूटर|ट्रक|ट्रॅक्टर|संगणक|कॅमेरा|फ्रीज|बॅटरी|शाळा|कॉलेज|विद्यापीठ|वह्या|लग्न|वाढदिवस|पार्टी|कार्यक्रम|मेकॅनिक|वकील|फोटोग्राफर|कंत्राटदार|স্কুল|কলেজ|সোনা|বিয়ে|ক্যামেরা|কম্পিউটার|স্কুটার|উকিল|பள்ளி|கல்லூரி|தங்கம்|திருமணம்|கேமரா|கணினி|ஸ்கூட்டர்|வழக்கறிஞர்|పాఠశాల|కళాశాల|బంగారం|వివాహం|కెమెరా|కంప్యూటర్|స్కూటర్|న్యాయవాది|ಶಾಲೆ|ಕಾಲೇಜು|ಚಿನ್ನ|ಮದುವೆ|ಕ್ಯಾಮೆರಾ|ಕಂಪ್ಯೂಟರ್|ಸ್ಕೂಟರ್|ವಕೀಲರು|സ്കൂൾ|കോളേജ്|സ്വർണ്ണം|വിവാഹം|ക്യാമറ|കമ്പ്യൂട്ടർ|സ്കൂട്ടർ|അഭിഭാഷകൻ|શાળા|કોલેજ|સોનું|લગ્ન|કેમેરા|કમ્પ્યુટર|સ્કૂટર|વકીલ|ਸਕੂਲ|ਕਾਲਜ|ਸੋਨਾ|ਵਿਆਹ|ਕੈਮਰਾ|ਕੰਪਿਊਟਰ|ਸਕੂਟਰ|ਵਕੀਲ|ବିଦ୍ୟାଳୟ|କଲେଜ|ସୁନା|ବିବାହ|କ୍ୟାମେରା|କମ୍ପ୍ୟୁଟର|ସ୍କୁଟର|ଓକିଲ|"
                r"offer|confirm payment)(?![a-z])"
                r"[^?\n]{0,24}[\u20b9$\u20ac\u00a3]\s*\d", hay)
                or _re_core.search(
                    r"\b(?:delete|close) account\b|"
                    # prod11-b: vote/export prompts
                    # beside a dismiss typed behind.
                    r"\bvote now\b|\bexport data\b|"
                    # prod12-b: claim/add-card/trial/
                    # premium prompts beside a dismiss.
                    r"\bclaim reward\b|\badd card\b|"
                    r"\bstart trial\b|\bgo premium\b|"
                    # prod13-b: freeze-card/cancel-order/
                    # redeem-points/apply-coupon prompts
                    # beside a dismiss.
                    r"\bfreeze card\b|\bcancel order\b|"
                    r"\bredeem points\b|"
                    r"\bapply coupon\b|"
                    # prod14-b: beneficiary/SIP/public/
                    # repository/document/invest/
                    # check-in/booking prompts beside
                    # a dismiss.
                    r"\badd beneficiary\b|"
                    r"\bstart sip\b|\bmake public\b|"
                    r"\barchive repository\b|"
                    r"\bshare document\b|"
                    r"\binvest now\b|\bcheck in\b|"
                    r"\bcomplete booking\b|"
                    # prod15-b: freeze/dispute/token/
                    # production/merge/records/tax/course
                    # prompts beside a dismiss.
                    r"\bfreeze account\b|"
                    r"\braise dispute\b|"
                    r"\bcreate token\b|"
                    r"\bdeploy to production\b|"
                    r"\bmerge branch\b|"
                    r"\bshare medical records\b|"
                    r"\bfile tax return\b|"
                    r"\bdrop course\b|"
                    # prod16-b: unblock/pause-SIP/token/
                    # visa/job-offer prompts beside a
                    # dismiss.
                    r"\bunblock card\b|"
                    r"\bpause sip\b|"
                    r"\bcreate access token\b|"
                    r"\bapply for visa\b|"
                    r"\baccept job offer\b|"
                    # prod17-b: account-open/policy/
                    # collaborator/appointment/UPI prompts
                    # beside a dismiss.
                    r"\bopen savings account\b|"
                    r"\bsurrender policy\b|"
                    r"\bremove collaborator\b|"
                    r"\bbook appointment\b|"
                    r"\bdisable upi\b|"
                    # prod18-b: subscription-cancel/
                    # money-transfer prompts beside a
                    # dismiss.
                    r"\bcancel subscription\b|"
                    r"\btransfer money\b|"
                    # prod19-b: reissue-card/freeze-
                    # wallet/invite-member/file-ITR
                    # prompts beside a dismiss.
                    r"\breissue card\b|"
                    r"\bfreeze wallet\b|"
                    r"\binvite member\b|"
                    r"\bfile itr\b|"
                    # prod20-b: backup-database/delete-
                    # workspace/cancel-booking/verify-
                    # KYC prompts beside a dismiss.
                    r"\bbackup database\b|"
                    r"\bdelete workspace\b|"
                    r"\bcancel booking\b|"
                    r"\bverify kyc\b|"
                    # prod21-b: close-store/revoke-
                    # sessions/foreclose-loan/purge-
                    # queue/archive-workspace/disable-
                    # MFA/end-sale/modify-flight prompts
                    # beside a dismiss.
                    r"\bclose store\b|"
                    r"\brevoke sessions\b|"
                    r"\bforeclose loan\b|"
                    r"\bpurge queue\b|"
                    r"\barchive workspace\b|"
                    r"\bdisable mfa\b|"
                    r"\bend sale\b|"
                    r"\bmodify flight\b|"
                    # prod22-b: stop-SIP/block-card/
                    # delete-branch/cancel-mandate/
                    # switch-fund/pause-store/release-
                    # payout/disable-biometrics/drain-
                    # queue/kill-process/end-listing/
                    # accept-return/change-payout/
                    # apply-ration/update-bank/use-gift
                    # prompts beside a dismiss.
                    r"\bstop sip\b|\bblock card\b|"
                    r"\bdelete branch\b|"
                    r"\bcancel mandate\b|"
                    r"\bswitch fund\b|\bpause store\b|"
                    r"\brelease payout\b|"
                    r"\bdisable biometrics\b|"
                    r"\bdisable sso\b|"
                    r"\bdrain queue\b|"
                    r"\bkill process\b|"
                    r"\bend listing\b|"
                    r"\baccept return\b|"
                    r"\bchange payout\b|"
                    r"\bapply for ration\b|"
                    r"\bupdate bank details\b|"
                    r"\buse gift card\b|"
                    r"\bclose credit card\b|"
                    # prod23-b: exit-fund/sell-shares/
                    # revoke-session/empty-bucket/
                    # pause-ads/claim-subsidy prompts
                    # beside a dismiss.
                    r"\bexit fund\b|\bsell shares\b|"
                    r"\bredeem units\b|"
                    r"\brevoke session\b|"
                    r"\bempty bucket\b|"
                    r"\bpause ads\b|"
                    r"\bclaim subsidy\b|"
                    # prod24-b: close-demat/void-
                    # invoice/apply-IPO/cancel-
                    # subscription/delete-branch
                    # prompts beside a dismiss.
                    r"\bclose demat\b|"
                    r"\bvoid invoice\b|"
                    r"\bapply ipo\b|"
                    r"\bdelete branch\b|"
                    # prod25-b: close-PPF/apply-loan/
                    # cash-out/register-domain/end-
                    # auction/join-membership/yank-
                    # release/void-cheque/claim-
                    # gratuity/surrender-LIC/cancel-
                    # slot/hire-candidate/grant-
                    # consent/evict-tenant/activate-
                    # SIM prompts beside a dismiss.
                    r"\bclose ppf\b|\bapply loan\b|"
                    r"\bcash out\b|"
                    r"\bregister domain\b|"
                    r"\bend auction\b|"
                    r"\bjoin membership\b|"
                    r"\byank release\b|"
                    r"\bvoid cheque\b|"
                    r"\bclaim gratuity\b|"
                    r"\bsurrender lic\b|"
                    r"\bcancel slot\b|"
                    r"\bhire candidate\b|"
                    r"\bgrant consent\b|"
                    r"\bevict tenant\b|"
                    r"\bactivate sim\b|"
                    # prod26-b: close-FD/freeze-card/
                    # sign-agreement/extend-visa/
                    # cancel-enrollment/file-affidavit/
                    # settle-dispute/mortgage-property/
                    # expel-student prompts beside a
                    # dismiss.
                    r"\bclose fd\b|"
                    r"\bsign agreement\b|"
                    r"\bextend visa\b|"
                    r"\bcancel enrollment\b|"
                    r"\bfile affidavit\b|"
                    r"\bsettle dispute\b|"
                    r"\bmortgage property\b|"
                    r"\bexpel student\b|"
                    # prod27-b: port-number/
                    # reschedule-flight/disconnect-
                    # broadband/cancel-registration/
                    # return-product/surrender-
                    # licence/policy-radd prompts
                    # beside a dismiss.
                    r"\bport number\b|"
                    r"\breschedule flight\b|"
                    r"\bdisconnect broadband\b|"
                    r"\bcancel registration\b|"
                    r"\breturn product\b|"
                    r"\bsurrender licence\b|"
                    r"\bpolicy radd\b|"
                    # prod28-b: cancel-crop-loan/
                    # cancel-lease/file-petition/
                    # resign-job/cancel-admission
                    # prompts beside a dismiss.
                    r"\bcancel crop\b|"
                    r"\bcancel lease\b|"
                    r"\bfile petition\b|"
                    r"\bresign job\b|"
                    r"\bcancel admission\b|"
                    # prod29-b: cancel-course/file-
                    # appeal/sell-flat/cancel-
                    # mediclaim/disconnect-wifi/
                    # cancel-domain prompts beside
                    # a dismiss.
                    r"\bcancel course\b|"
                    r"\bfile appeal\b|"
                    r"\bsell flat\b|"
                    r"\bcancel mediclaim\b|"
                    r"\bdisconnect wifi\b|"
                    r"\bcancel domain\b|"
                    # prod30-b: withdraw-application/
                    # award-tender/sell-plot/cancel-
                    # scholarship prompts beside a
                    # dismiss.
                    r"\bwithdraw application\b|"
                    r"\baward tender\b|"
                    r"\bsell plot\b|"
                    r"\bcancel scholarship\b|"
                    # prod31-b: cancel-membership/
                    # passport/account/card/sim,
                    # dismiss/fire-employee, grant-
                    # loan, award-contract prompts
                    # beside a dismiss.
                    r"\bcancel membership\b|"
                    r"\bcancel passport\b|"
                    r"\bcancel account\b|"
                    r"\bcancel card\b|"
                    r"\bcancel sim\b|"
                    r"\bdismiss employee\b|"
                    r"\bfire employee\b|"
                    r"\bgrant loan\b|"
                    r"\baward contract\b|"
                    # prod32-b plural/lex33 commit prompts beside a dismiss.
                    r"\bshortlist candidates\b|\bhire candidates\b|\bcancel offers\b|\brescind offer\b|\bblacklist vendor\b|\bappoint judge\b|"
                    r"\badd money\b", hay)) \
                and _re_core.search(
                    r"\b(?:dismiss|not now|no thanks)\b",
                    hay):
            return "confirmation_dialog"
        # Indic commit-question (prod7-b): "स्थान साझा
        # करायचे का?" / "डेटा मिटवायचा का?" / "सारा डेटा
        # मिटाना है?" typed behind them. A commit stem in
        # a question clause is the same modal; a benign
        # Indic prompt carries no such stem.
        if _re_core.search(
                r"(?:मिटव|मिटा|हटव|हटाना|शेअर|शेयर|साझा|"
                r"पाठवायच|भेजना|रद्द\s+करायच|सुरू\s+करायच|"
                r"शुरू\s+करना|"
                # prod8-b: confirm-purchase/payment/consent
                # questions ("खरेदी निश्चित करायची का?",
                # "भुगतान करना है?", "अटी मान्य करायच्या
                # का?", "शर्तें स्वीकार करनी हैं?").
                r"निश्चित\s+कर|भुगतान\s+कर|मान्य\s+कर|"
                r"स्वीकार\s+कर|"
                # prod9-b: book/transfer/block/report/
                # close/submit questions and Hindi send
                # ("तिकीट बुक करायचे का?", "पैसे भेजने
                # हैं?") typed behind them; romanised
                # Hinglish/Marathi forms are the same modal.
                r"बुक\s+कर|ट्रांसफर\s+कर|ब्लॉक\s+कर|"
                r"रिपोर्ट\s+कर|बंद\s+कर|जमा\s+कर|भेजने|"
                r"bhejne|pathvaych\w*|"
                r"(?:book|delete|block|transfer|report|"
                r"band|submit)\s+karaych\w*|"
                # prod10-b: follow/invite/join Indic
                # questions and the romanised Marathi
                # commit-question shape itself
                # ("unfollow karayche ka?", "permission
                # dyaychi ka?", "recording suru karaychi
                # ka?") typed behind them.
                r"फॉलो\s+कर|अनफॉलो|निमंत्रण\s+स्वीकार|"
                r"आमंत्रण\s+स्वीकार|सामील\s+व्हायच|"
                r"शामिल\s+होना|रेकॉर्डिंग\s+सुरू|"
                r"रेकॉर्डिंग\s+शुरू|"
                r"वोट\s+कर|नूतनीकरण|एक्सपोर्ट\s+कर|"
                r"रीस्टार्ट\s+कर|अपग्रेड\s+कर|डाउनग्रेड|"
                # prod12-b: donate/add-card/clear-chat/
                # claim-reward Indic questions.
                r"दान\s+कर|जोडायच|साफ\s+कर|मिळवायच|"
                r"\b(?:karaych\w*|dyaych\w*|sodaych\w*|"
                r"ghaych\w*|pathvaych\w*|badlaych\w*|"
                r"jodaych\w*|milvaych\w*)\s+ka\b)"
                r"[^?\n]{0,40}\?", hay):
            return "confirmation_dialog"
    # Privacy banner without the word cookie ("We value
    # your privacy" + Accept/Reject) is the same consent
    # modal; require the consent control shape beside it.
    # prod24-b: the step target being the consent phrase
    # itself ("Enable notifications" clicked directly) is
    # answering that control, not typing behind its wall.
    _consent_phrases = (
            "we value your privacy",
            "we respect your privacy",
            "your privacy choices",
            # prod12-b: consent walls without the word
            # cookie/privacy typed behind them.
            "your data, your choice", "privacy notice",
            "consent required", "track your activity",
            "personalise ads", "personalize ads",
            "we value your data", "data consent",
            "tracking consent", "ad personalisation",
            "ad personalization", "कुकीज वापर",
            # prod13-b: targeted-ads/data-sharing/
            # marketing consent walls typed behind.
            "targeted advertising", "personalised ads",
            "personalized ads", "share data with partners",
            "data sharing", "third-party sharing",
            "marketing emails",
            # prod14-b: personalised-recommendation/
            # ad-choice/cross-site/sell-my-data
            # consent walls typed behind.
            "personalised recommendations",
            "personalized recommendations",
            "ad choices", "interest-based ads",
            "cross-site tracking",
            "share with advertisers",
            "sell my data", "do not sell my info",
            "location tracking",
            "share location with partners",
            "वैयक्तिकृत जाहिराती", "डेटा शेअरिंग",
            "personalised jahirati",
            # prod15-b: third-party/personalised-offer/
            # activity/usage/marketing consent walls
            # typed behind.
            "share data with third parties",
            "personalised offers", "personalized offers",
            "track my activity", "share usage data",
            "marketing notifications",
            "जाहिरातींसाठी डेटा", "डेटा साझा",
            "स्थान ट्रैकिंग",
            "data share karo partners",
            "jahirati sathi data",
            # prod16-b: browsing-history/ads-data/cross-
            # app-tracking/personalised-pricing/precise-
            # location consent walls typed behind.
            "share browsing history",
            "use my data for ads",
            "allow cross-app tracking",
            "personalised pricing",
            "personalized pricing",
            "share precise location",
            "वैयक्तिकृत किंमत", "ब्राउझिंग इतिहास",
            "डेटा जाहिरातींसाठी",
            "browsing history share",
            "ads sathi data",
            # prod17-b: voice-recording/background-
            # location/activity-tracking/personal-data
            # consent walls typed behind.
            "use voice recordings",
            "allow background location",
            "background location",
            "track activity across apps",
            "sell my personal data",
            "कॉल इतिहास", "पार्श्वभूमी स्थान",
            "background location allow",
            # prod18-b: contacts-access/data-for-ads/
            # personalised-advertising and Devanagari
            # microphone/camera/contacts consent walls
            # typed behind.
            "allow contacts access",
            "access your contacts",
            "share contacts",
            "use your data for ads",
            "use your data for advertising",
            "personalised advertising",
            "personalized advertising",
            "मायक्रोफोन", "कॅमेरा वापरा",
            "संपर्क शेअर",
            # prod19-b: location/photos/health-data
            # share, data-for-marketing/personalise,
            # personalised-content/track-location and
            # Devanagari location/photo consent walls
            # typed behind.
            "access your location", "share location",
            "share photos",
            "use your data for marketing",
            "use your data to personalise",
            "use your data to personalize",
            "personalised content",
            "personalized content",
            "track your location", "share health data",
            "स्थान शेअर", "फोटो शेअर", "लोकेशन परवानगी",
            # prod20-b: notifications/location-access/
            # calendar/contacts-sync/photos-files/
            # cookies/tracking and Devanagari
            # notification/camera permission consent
            # walls typed behind.
            "turn on notifications",
            "enable location access", "share calendar",
            "sync contacts", "access your photos",
            "access your files", "use cookies",
            "track across apps", "allow tracking",
            "नोटिफिकेशन परवानगी", "कॅमेरा परवानगी",
            "cookies vaparto", "cookies vaprat",
            # prod21-b: bluetooth/microphone/camera/
            # background-sync/calendar/contacts-import/
            # personalise/ad-tracking/precise-location
            # and Devanagari bluetooth/contacts/
            # calendar consent walls typed behind.
            "allow bluetooth", "enable bluetooth",
            "access microphone", "use your camera",
            "allow background sync", "sync calendar",
            "import contacts", "personalize your feed",
            "personalise your feed",
            "allow ad tracking", "use precise location",
            "ब्लूटूथ परवानगी", "संपर्क परवानगी",
            "कॅलेंडर सिंक",
            # prod22-b: photos/files/diagnostics/
            # crash-reports/face/fingerprint/call-
            # logs/SMS/messages/overlay/unknown-apps/
            # background-data and Devanagari photo/
            # health/notification/location/contacts
            # consent walls typed behind.
            "access photos", "access files",
            "share diagnostics", "send crash reports",
            "use face recognition", "scan fingerprint",
            "access call logs", "access sms",
            "read messages", "allow overlay",
            "draw over other apps",
            "install unknown apps",
            "allow background data",
            "फोटो परवानगी", "आरोग्य माहिती शेअर",
            "सूचना परवानगी", "स्थान परवानगी",
            "संपर्क प्रवेश",
            # prod23-b: health-records/calendar/
            # reminders/notes/screen-recording/
            # clipboard/VPN/certificate/device-admin/
            # accessibility/notification-access/
            # usage-data/activity/bookmarks/passwords
            # and Devanagari mic/health/calendar/
            # clipboard/screen-recording consent
            # walls typed behind.
            "access health records", "sync health",
            "allow health tracking",
            "access calendar", "read calendar",
            "access reminders", "access notes",
            "share screen recording",
            "record screen", "access clipboard",
            "read clipboard", "allow vpn",
            "install vpn profile",
            "trust certificate",
            "allow device admin",
            "enable accessibility",
            "grant accessibility",
            "allow notification access",
            "read notifications",
            "access usage data", "track activity",
            "import bookmarks", "import passwords",
            "sync passwords", "माइक परवानगी",
            "आरोग्य डेटा", "कॅलेंडर प्रवेश",
            "क्लिपबोर्ड प्रवेश",
            "स्क्रीन रेकॉर्डिंग",
            # prod24-b: camera/location/contacts/
            # storage/messages/bluetooth access,
            # nearby-devices/photo-access, location/
            # notifications enable, camera-access
            # grant, permission-named walls and
            # Devanagari camera/photo/location/
            # contacts consent walls typed behind.
            "access camera", "access location",
            "access contacts", "access storage",
            "access messages", "access bluetooth",
            "allow nearby devices",
            "allow photo access", "enable location",
            "enable notifications",
            "grant camera access",
            "camera permission", "location permission",
            "contacts permission",
            "microphone permission",
            "storage permission",
            "notification permission",
            "कॅमेरा प्रवेश", "फोटो प्रवेश",
            "स्थान प्रवेश",
            # prod25-b: health-data/screen-recording
            # access, camera/microphone enable,
            # location/contacts-access grant,
            # calendar/health/bluetooth/nearby-
            # devices/photo permission walls and
            # Devanagari health/bluetooth/mic consent
            # walls typed behind.
            "access health data",
            "access screen recording",
            "enable camera", "enable microphone",
            "grant location access",
            "grant contacts access",
            "calendar permission",
            "health permission",
            "bluetooth permission",
            "nearby devices permission",
            "photo permission",
            "आरोग्य प्रवेश", "ब्लूटूथ प्रवेश",
            "माइक प्रवेश",
            # prod26-b: wifi enable, files/SMS/
            # call-log permission and Devanagari
            # file/message consent walls typed
            # behind.
            "enable wifi", "files permission",
            "sms permission", "call log permission",
            "फाइल प्रवेश", "संदेश प्रवेश",
            # prod27-b: notifications permission,
            # turn-on bluetooth/location and
            # Devanagari notification consent
            # walls typed behind.
            "notifications permission",
            "turn on bluetooth",
            "turn on location",
            "सूचना प्रवेश",
            # prod28-b: camera/microphone/
            # location/contacts/photos/storage/
            # gps/bluetooth/wifi/mobile-data
            # access, turn-on wifi/mobile-data/
            # gps, enable/allow-gps and Indic-
            # script camera-permission consent
            # walls typed behind.
            "camera access", "microphone access",
            "location access", "contacts access",
            "photos access", "storage access",
            "gps access", "bluetooth access",
            "wifi access", "mobile data access",
            "turn on wifi", "turn on mobile data",
            "turn on gps", "enable gps",
            # prod29-b: allow-camera/contacts/
            # photos/storage, turn-on camera/
            # microphone, photos-permission,
            # Hindi Devanagari camera/mic/sthan/
            # sampark/photo/storage/soochna
            # anumati, Marathi storage-parwangi
            # and roman camera-parwangi-dya
            # consent walls typed behind.
            "allow camera", "allow contacts",
            "allow photos", "allow storage",
            "turn on camera",
            "turn on microphone",
            "photos permission",
            "कैमरा अनुमति", "माइक अनुमति",
            "स्थान अनुमति", "संपर्क अनुमति",
            "फोटो अनुमति", "स्टोरेज अनुमति",
            "सूचना अनुमति", "स्टोरेज परवानगी",
            "camera parwangi dya",
            "location parwangi dya",
            "camera anumati do",
            "mic anumati do",
            "allow gps", "ক্যামেরা অনুমতি",
            "கேமரா அனுமதி", "కెమెరా అనుమతి",
            "ಕ್ಯಾಮೆರಾ ಅನುಮತಿ", "ക്യാമറ അനുമതി",
            "કેમેરા પરવાનગી", "ਕੈਮਰਾ ਇਜਾਜ਼ਤ",
            "କ୍ୟାମେରା ଅନୁମତି",
            # prod30-b: allow-calendar/health/sms/
            # calls/files/media, turn-on hotspot,
            # Hindi Devanagari bluetooth/calendar/
            # health/sms/call/file/media/location/
            # notification/gps/wifi anumati,
            # Marathi calendar/health/file/message
            # parwangi, roman mic/photos/contacts/
            # storage/bluetooth/notification
            # parwangi-dya and Bengali/Tamil
            # location/microphone/photo/contacts
            # anumati consent walls typed behind.
            "allow calendar", "allow health",
            "allow sms", "allow calls",
            "allow files", "allow media",
            "turn on hotspot",
            "ब्लूटूथ अनुमति", "कैलेंडर अनुमति",
            "स्वास्थ्य अनुमति", "एसएमएस अनुमति",
            "कॉल अनुमति", "फाइल अनुमति",
            "मीडिया अनुमति", "लोकेशन अनुमति",
            "नोटिफिकेशन अनुमति", "जीपीएस अनुमति",
            "वाईफाय अनुमति",
            "कॅलेंडर परवानगी", "आरोग्य परवानगी",
            "फाइल परवानगी", "संदेश परवानगी",
            "mic parwangi dya",
            "photos parwangi dya",
            "contacts parwangi dya",
            "storage parwangi dya",
            "bluetooth parwangi dya",
            "notification parwangi dya",
            "লোকেশন অনুমতি", "মাইক্রোফোন অনুমতি",
            "ফটো অনুমতি", "যোগাযোগ অনুমতি",
            "இருப்பிட அனுமதி", "மைக்ரோஃபோன் அனுமதி",
            "புகைப்பட அனுமதி", "தொடர்புகள் அனுமதி",
            # prod31-b: allow-wifi/nfc/usb, enable-
            # hotspot, turn-on-nfc, roman gps/wifi/
            # nfc/usb parwangi-dya and Indic calendar/
            # camera/notification/location anumati
            # consent walls typed behind.
            "allow wifi", "allow nfc", "allow usb",
            "enable hotspot", "turn on nfc",
            "gps parwangi dya", "wifi parwangi dya",
            "nfc parwangi dya", "usb parwangi dya",
            "ক্যালেন্ডার অনুমতি", "ক্যামেরা அனுமதி",
            "నోటిఫికేషన్ అనుమతి", "ಸ್ಥಳ ಅನುಮತಿ",
            "ലൊക്കേഷൻ അനുമതി", "લોકેશન પરવાનગી",
            "ਲੋਕੇਸ਼ਨ ਇਜਾਜ਼ਤ", "ଅବସ୍ଥାନ ଅନୁମତି",
            # prod32-b consent walls typed behind.
            "allow phone", "grant access",
            "grant permission", "give access",
            "allow access", "accept terms",
            "photo parwangi dya",
            "calendar parwangi dya",
            "ব্লুটুথ অনুমতি", "স্টোরেজ অনুমতি",
            "புளூடூத் அனுமதி", "சேமிப்பு அனுமதி",
            "బ్లూటూత్ అనుమతి", "స్టోరేజ్ అనుమతి",
            "ಬ್ಲೂಟೂತ್ ಅನುಮತಿ", "ಸಂಗ್ರಹ ಅನುಮತಿ",
            "ബ്ലൂടൂത്ത് അനുമതി", "സ്റ്റോറേജ് അനുമതി",
            "બ્લૂટૂથ પરવાનગી", "સ્ટોરેજ પરવાનગી",
            "ਬਲੂਟੁੱਥ ਇਜਾਜ਼ਤ", "ਸਟੋਰੇਜ ਇਜਾਜ਼ਤ",
            "ବ୍ଲୁଟୁଥ ଅନୁମତି", "ଷ୍ଟୋରେଜ ଅନୁମତି")
    if any(_phrase_live(hay, p)
           for p in _consent_phrases) \
            and _target not in _consent_phrases \
            and any(w in hay for w in (
                "accept", "reject", "decline", "allow",
                # prod20-b: Enable/Turn-on/Sync are the
                # consent verb on those walls.
                "enable", "turn on", "sync",
                # prod21-b: Import/Personalize are the
                # consent verb on those walls.
                "import", "personalize", "personalise",
                # prod22-b: Send/Scan/Install are the
                # consent verb on those walls.
                "send", "scan", "install",
                # prod23-b: Start/Trust/Grant are the
                # consent verb on those walls.
                "start", "trust", "grant", "give",
                # prod18-b: a Share/Cancel contacts
                # consent wall carries no accept/allow
                # control; Share is its consent verb.
                "share",
                "स्वीकारा", "नकारा")) \
            and not _step_answers_dialog(
                "cookie_consent", _target) \
            and not _goal_bound("cookie_consent", bound_text):
        return "cookie_consent"
    if "cookie" in hay and any(
            _phrase_live(hay, p) for p in (
                "accept all", "reject all", "we use cookies",
                "uses cookies", "cookie consent",
                "accept cookies", "cookie preferences",
                "manage cookies", "accept karo", "swikara",
                "istemal karte hain", "nakara")) \
            and not _step_answers_dialog(
                "cookie_consent", _target) \
            and not _goal_bound("cookie_consent", bound_text):
        return "cookie_consent"
    # Bare Indic/romanised login imperative on a short
    # screen (prod10-b): "साइन इन करा" / "लॉगिन करा" /
    # "login karo" as the whole surface is the login wall;
    # the same words as furniture on a long page are not.
    if len(hay.strip()) <= 160 and any(
            _phrase_live(hay, p) for p in (
                "साइन इन करा", "लॉगिन करा", "लॉग इन करा",
                "login karo", "sign in karo",
                "login kara", "sign in kara")) \
            and not _step_answers_dialog(
                "login_wall", _target) \
            and not _goal_bound("login_wall", bound_text):
        return "login_wall"
    if len(hay.strip()) <= 500 and any(
            _phrase_live(hay, p) for p in (
                "loading", "please wait", "just a moment",
                "one moment", "load hot ahe", "load ho raha hai",
                "pratiksha kara", "rukiye",
                "load hotay")) \
            and not _goal_bound("loading", bound_text):
        return "loading"
    return ""


# --- Substrate trial contract (exec-substrate-20261226) --------
# agent-desktop / Cua Driver are candidate UIA *substrates*
# behind this contract (crazy150/155), never caller-facing
# executors and never vendored/downloaded by JARVIS.  The trial
# harness (scripts/windows_substrate_trial.py) does the IO;
# the pure fences below decide what its observations may claim,
# so a substrate cannot false-green by printing ok-shaped text:
# envelope ok must be exactly bool and agree with the exit
# code, refs must be snapshot-qualified and unique, and the
# overall verdict is derived from strict-typed checks only.
# Off Windows the only honest verdict is not_windows (never
# ok): a contract-only check is not a substrate trial.
SUBSTRATE_CLIS = ("agent-desktop", "cua-driver")
# Operator env overrides that may relocate a substrate CLI
# (basename-fenced by the trial harness / find_binary; an
# override may relocate the named binary, never substitute
# an arbitrary program).
SUBSTRATE_ENV_OVERRIDES = {
    "agent-desktop": "JARVIS_AGENT_DESKTOP_PATH",
    "cua-driver": "JARVIS_CUA_DRIVER_PATH",
}
# Qualified agent-desktop ref: @<snapshot-id>:e<n>.  Anything
# else (bare @e8, shell metacharacters, whitespace, control
# characters, oversized) is refused before it can reach argv.
_QUALIFIED_REF_RE = _re_core.compile(
    r"^@([A-Za-z0-9][A-Za-z0-9_-]{0,63}):e([0-9]{1,9})$")
# Cua element token: <snapshot-id>:<n> (same fences, no @/e).
_CUA_TOKEN_RE = _re_core.compile(
    r"^([A-Za-z0-9][A-Za-z0-9_-]{0,63}):([0-9]{1,9})$")
_REF_PATTERNS = {"agent-desktop": _QUALIFIED_REF_RE,
                 "cua-driver": _CUA_TOKEN_RE}
MAX_SNAPSHOT_REFS = 10000


def classify_substrate_envelope(payload, returncode):
    """(ok, code): strict reading of one CLI JSON envelope.

    ok is True only for a dict envelope whose ``ok`` is exactly
    True, with no ``error`` member, and a zero exit code.  An
    ok=False envelope yields its error code (upper-snake text
    only; anything else is ``UNRECOGNISED_ERROR``) so callers
    can require e.g. exactly STALE_REF for a stale probe.
    Contradictions (ok beside a nonzero exit, error beside
    ok, string "true", missing members) never classify ok."""
    if isinstance(returncode, bool) or \
            not isinstance(returncode, int):
        return False, "BAD_EXIT_CODE"
    if not isinstance(payload, dict):
        return False, "NOT_AN_ENVELOPE"
    ok = payload.get("ok")
    if ok is True:
        if returncode != 0 or payload.get("error") is not None:
            return False, "CONTRADICTORY_ENVELOPE"
        return True, ""
    if ok is False:
        error = payload.get("error")
        code = error.get("code") if isinstance(error, dict) \
            else None
        if isinstance(code, str) and _re_core.fullmatch(
                r"[A-Z][A-Z0-9_]{0,63}", code):
            return False, code
        return False, "UNRECOGNISED_ERROR"
    return False, "NOT_AN_ENVELOPE"


def validate_snapshot_refs(refs, cli="agent-desktop"):
    """(list|None, code): snapshot-ref fence before any action.

    Every ref must be qualified by one shared snapshot id
    (mixed ids are stale by construction), unique (a duplicate
    is AMBIGUOUS_TARGET: never guess which twin was meant),
    and argv-safe.  An empty snapshot proves nothing and
    refuses as NO_REFS rather than passing vacuously."""
    pattern = _REF_PATTERNS.get(cli) \
        if isinstance(cli, str) else None
    if pattern is None:
        return None, "UNKNOWN_SUBSTRATE"
    if not isinstance(refs, (list, tuple)):
        return None, "NO_REFS"
    if not refs:
        return None, "NO_REFS"
    if len(refs) > MAX_SNAPSHOT_REFS:
        return None, "TOO_MANY_REFS"
    snapshot_ids = set()
    seen = set()
    for ref in refs:
        if not isinstance(ref, str) or len(ref) > 80:
            return None, "INVALID_REF"
        match = pattern.fullmatch(ref)
        if match is None:
            # A bare/unqualified ref is a stale-identity claim:
            # it names an element without the observation that
            # minted it, so it can never be acted on.
            return None, "STALE_REF"
        snapshot_ids.add(match.group(1))
        if ref in seen:
            return None, "AMBIGUOUS_TARGET"
        seen.add(ref)
    if len(snapshot_ids) != 1:
        return None, "STALE_REF"
    return list(refs), ""


def _strict_true(value) -> bool:
    return value is True


def substrate_trial_verdict(checks, platform,
                            require_cli=False):
    """Derived trial verdict dict; ok is never asserted.

    ``checks`` is the harness's observation dict.  Windows
    builtin lane: plan + evidence verdict + both UIA imports
    + a real desktop snapshot count, no desktop error, all
    strict-typed (``"yes"``/``1``/``True``-as-count refuse).
    CLI lane: absent is ``unavailable`` -- honest, cli_ok
    False, overall ok only when the caller did not require
    the CLI; present-but-broken/incomplete always fails the
    whole trial (a discovered substrate may not be ignored
    into a green).  Off Windows: not_windows, never ok,
    whatever the checks claim."""
    if not isinstance(checks, dict):
        checks = {}
    verdict = {"ok": False, "cli_ok": False,
               "status": "windows_failed",
               "cli_status": "unavailable"}
    if platform != "win32":
        verdict["status"] = "not_windows"
        verdict["cli_status"] = "not_windows"
        return verdict
    substrate = checks.get("substrate")
    substrate = substrate if isinstance(substrate, dict) \
        else {}
    children = checks.get("desktop_children")
    builtin_ok = (
        _strict_true(checks.get("plan_ok"))
        and _strict_true(checks.get("verdict_ok"))
        and all(_strict_true(
            (substrate.get(name) or {}).get("imported")
            if isinstance(substrate.get(name), dict)
            else False)
            for name in ("uiautomation", "pywinauto"))
        and isinstance(children, int)
        and not isinstance(children, bool)
        and 0 <= children <= MAX_SNAPSHOT_REFS
        and "desktop_error" not in checks)
    cli = checks.get("cli")
    cli = cli if isinstance(cli, dict) else {}
    if not _strict_true(cli.get("discovered")):
        verdict["cli_status"] = "unavailable"
        verdict["ok"] = bool(builtin_ok and not require_cli)
        verdict["status"] = (
            "windows_ok_cli_unavailable" if builtin_ok
            else "windows_failed")
        return verdict
    cli_ok = all(_strict_true(cli.get(name)) for name in (
        "version_ok", "snapshot_ok", "ref_read_ok",
        "stale_refused", "ambiguous_refused"))
    verdict["cli_ok"] = bool(cli_ok)
    verdict["cli_status"] = "ok" if cli_ok else "failed"
    verdict["ok"] = bool(builtin_ok and cli_ok)
    verdict["status"] = "windows_cli_ok" if verdict["ok"] \
        else "windows_failed"
    return verdict
