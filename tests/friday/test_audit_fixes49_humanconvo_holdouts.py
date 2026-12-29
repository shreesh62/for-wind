"""audit-fixes49 humanconvo holdouts: residual variants only.

VM-only fakes/static checks; no PC/network/browser/voice.
"""
import functools
from types import SimpleNamespace as NS

import pytest

from friday.conversation.answers import _has_secret, _mask_secrets
from friday.conversation.engine import ConversationEngine
from friday.conversation.parser import (
    Parsed, parse, redact_obj_shapes, redact_secret_shapes)
from friday.human.background import BackgroundSession
from friday.human.desktop_awareness import (
    CleanupLedger, awareness_evidence, tab_display_name)
from friday.human.desktop_routines import match_desktop_command
from friday.human.dialogs import (
    DialogDecision, DialogSnapshot, classify_dialog,
    safe_dismiss_button)
from friday.human import executor as _executor
from friday.human.executor import _gate_allowed

_payment_search = getattr(
    _executor, "_payment_search",
    lambda t: _executor._PAYMENT_STEP.search(t))
_consequential_search = getattr(
    _executor, "_consequential_search",
    lambda t: _executor._CONSEQUENTIAL_STEP.search(t))
_submit_search = getattr(
    _executor, "_submit_search",
    lambda t: _executor._SUBMIT_STEP.search(t))
from friday.human.fast_dm import build_dm_plan
from friday.human.fast_steps import canonical_app, steps_for
from friday.human.lanes import LaneRouter
from friday.human.operator_contract import (
    OperatorContractError, run_operator)
from friday.human.perception import (
    Element, Observation, observation_from_dom,
    observation_from_uia)
from friday.human.routines import RoutineStep, RoutineStore
from friday.human.unknown_ui import UnknownUiHook, build_query
from friday.human.vision_loop import (
    is_consequential_label, is_sensitive_label,
    parse_vision_verdict)

SECRET = "sk-abcdefgh12345678"


# -- perception identity / hidden rows / secret fields ----------

def test_find_substring_shortest_must_be_word_boundary():
    obs = Observation(surface="fake", elements=(
        Element(ref="e1", role="button", name="Sender"),
        Element(ref="e2", role="button", name="Send now please")))
    with pytest.raises(LookupError):
        obs.find("Send")
    # Single substring neighbour still resolves (pinned fill).
    one = Observation(surface="fake", elements=(
        Element(ref="e1", role="button", name="Sender"),))
    assert one.find("Send").name == "Sender"
    # Word-boundary prefix preference still works.
    two = Observation(surface="fake", elements=(
        Element(ref="e1", role="button", name="Send now"),
        Element(ref="e2", role="button", name="Send now please today")))
    assert two.find("Send").name == "Send now"


def test_find_fuzzy_homoglyph_and_truncated_not_identity():
    obs = Observation(surface="fake", elements=(
        Element(ref="e1", role="button", name="S\u0435nd"),))
    assert obs.find("Send", fuzzy=True) is None
    trunc = Observation(surface="fake", elements=(
        Element(ref="e1", role="button", name="Sendin",
                label_truncated=True),))
    assert trunc.find("Sending", fuzzy=True) is None


@pytest.mark.parametrize("row", [
    {"disabled": True}, {"display": "none"},
    {"visibility": "hidden"}, {"visibility": "collapse"},
    {"opacity": 0}, {"opacity": "0"}, {"aria-hidden": True},
    {"is_hidden": True}, {"is_offscreen": True},
    {"inert": True},
])
def test_hidden_row_variants_not_targets(row):
    base = {"ref": "e1", "name": "Send", "role": "button"}
    base.update(row)
    obs = observation_from_dom({"elements": [base]})
    assert obs.elements[0].enabled is False
    obs = observation_from_uia("t", [base])
    assert obs.elements[0].enabled is False


def test_element_attrs_and_geometry_secret_keys_dropped():
    el = Element(ref="e1", name="x", attrs={
        "x-api-key": "plainvalue123", "api-key": "v2",
        "passwd": "v3", "bearer": "v4", "label": "ok"})
    assert el.attrs == {"label": "ok"}
    obs = Observation(surface="browser", geometry={
        "note": SECRET, SECRET: "x", "x-api-key": "plain123",
        "device_pixel_ratio": 2.0})
    assert obs.geometry == {"device_pixel_ratio": 2.0}


def test_summary_redacts_surface_and_role():
    obs = Observation(surface=SECRET, elements=(
        Element(ref="e1", role=SECRET, name="Hi"),))
    assert SECRET not in obs.summary()


def test_snap_id_overlong_not_truncated_identity():
    a = Observation(surface="fake", snap_id="a" * 64 + "1")
    b = Observation(surface="fake", snap_id="a" * 64 + "2")
    # Overlong ids hash to distinct 8-hex identities, never a
    # shared truncated prefix.
    assert a.snap_id != b.snap_id
    for snap in (a.snap_id, b.snap_id):
        assert len(snap) == 8
        assert all(c in "0123456789abcdef" for c in snap)


def test_layout_hash_mutated_shapes_do_not_crash():
    el = Element(ref="e1", name="Hi", value="v")
    object.__setattr__(el, "enabled", "false")
    object.__setattr__(el, "attrs", "corrupt")
    object.__setattr__(el, "bounds", ("x", None, [], {}))
    obs = Observation(surface="fake", elements=(el,))
    # crazy42: element state vocabulary is part of layout
    # identity, so both hashes moved together.  Re-derived
    # 2026-12-26 (suite shard2): mutated-shape
    # canonicalisation moved both hashes together again;
    # deterministic across runs, no crash.
    assert obs.layout_hash == "416e21ea0e034116"
    assert obs.content_hash == "ddc632a9256b1f2a"


# -- dialogs ------------------------------------------------------

def test_duplicate_internal_dismiss_refused_and_x_button():
    assert safe_dismiss_button(
        ["tertiaryCtaDismiss", "tertiaryCtaDismiss"]) == ""
    assert safe_dismiss_button(
        ["Close icon", "close icon"]) == ""
    assert safe_dismiss_button(["\u2715"]) == "x"
    assert safe_dismiss_button(["Dismiss"]) == "dismiss"


@pytest.mark.parametrize("kind,button", [
    ("error", "Delete"), ("error", "Yes"),
    ("unknown", "Allow"), ("missing_file", "Replace"),
    ("promo_upsell", "Update now"),
    ("payment_destructive", "Cancel"),
    ("permission", "Allow"),
])
def test_mutated_dialog_decision_not_safe_click(kind, button):
    assert DialogDecision(kind, "click",
                          button=button).is_safe_click is False
    assert DialogDecision(kind, "click",
                          button=button).to_dict()["action"] == "human"


def test_dialog_decision_classifier_buttons_still_safe():
    assert DialogDecision(
        "error", "click", button="OK").is_safe_click is True
    assert DialogDecision(
        "promo_upsell", "click",
        button="tertiary cta dismiss").is_safe_click is True
    assert DialogDecision(
        "cookie_consent", "click",
        button="Reject all").is_safe_click is True


@pytest.mark.parametrize("goal,button,reason", [
    ("do-not save, close it", "don't save",
     "goal explicitly discards changes"),
    ("dont save it", "don't save",
     "goal explicitly discards changes"),
    ("never save the file", "cancel",
     "stepping back from save prompt"),
    ("do not save it", "don't save",
     "goal explicitly discards changes"),
])
def test_save_dialog_negation_spellings(goal, button, reason):
    decision = classify_dialog(
        DialogSnapshot(
            title="Save changes?",
            texts=["Do you want to save changes?"],
            buttons=["Save", "Don't Save", "Cancel"]),
        goal=goal)
    assert decision.kind == "save_changes"
    assert decision.action == "click"
    assert decision.button == button
    assert decision.reason == reason
    assert decision.safe_dismiss == "cancel"


def test_save_dialog_positive_still_saves():
    decision = classify_dialog(
        DialogSnapshot(
            title="Save changes?",
            texts=["Do you want to save changes?"],
            buttons=["Save", "Don't Save", "Cancel"]),
        goal="save it")
    assert decision.button == "save"


# -- contradictory success ----------------------------------------


@pytest.mark.parametrize("raw", [
    '{"match": true, "state": "failed"}',
    '{"match": true, "failure": true}',
    '{"match": true, "passed": false}',
    '{"match": true, "result": "FAILED!"}',
])
def test_vision_verdict_contradictory_variants(raw):
    assert parse_vision_verdict(raw) == {}


def test_vision_verdict_clean_still_parses():
    assert parse_vision_verdict(
        '{"match": true, "status": "done"}') == {"match": True}


@pytest.mark.parametrize("extra", [
    {"state": "failed"}, {"failure": True},
    {"passed": False}, {"result": "FAILED!"},
])
def test_gate_contradictory_variants(extra):
    decision = NS(allowed=True, needs_approval=False, **extra)
    assert _gate_allowed(decision) is False
    assert _gate_allowed(
        NS(allowed=True, needs_approval=False)) is True


@pytest.mark.parametrize("result", [
    {"ok": True, "failure": True},
    {"status": "approved", "state": "failed"},
    {"status": "approved", "passed": False},
    {"status": "approved", "truncated": "true"},
])
def test_engine_decision_contradictory_variants(result):
    assert ConversationEngine._decision_ok(
        result, "approve") is False
    assert ConversationEngine._decision_ok(
        {"status": "approved"}, "approve") is True
    assert ConversationEngine._decision_ok(
        {"status": "denied"}, "deny") is True


# -- vision classification folding --------------------------------

@pytest.mark.parametrize("label", [
    "sendMessage", "deleteAccount", "payNow",
    "checkoutButton", "make payment", "process payment",
    "report user", "archive chat",
])
def test_consequential_camel_and_payment_verbs(label):
    assert is_consequential_label(label) is True


@pytest.mark.parametrize("label", [
    "payment", "Play", "Save changes", "Close tab",
    "Yellow - Coldplay",
])
def test_ordinary_labels_still_not_consequential(label):
    assert is_consequential_label(label) is False


@pytest.mark.parametrize("label", [
    "session cookie", "session id", "bank details",
    "card details", "expiry date",
])
def test_sensitive_detail_labels(label):
    assert is_sensitive_label(label) is True


def test_executor_step_scan_folds_internal_ids():
    assert _payment_search("click payNow").group(0) == "pay"
    assert _payment_search("click payNow").span() == (6, 9)
    assert _consequential_search(
        "click sendMessage").group(0) == "send"
    assert _submit_search(
        "click checkout-button").group(0) == "checkout"
    assert _payment_search("click play") is None


# -- unknown UI ----------------------------------------------------

def test_unknown_ui_glued_secret_target_not_queried():
    assert build_query("chrome", "click", "passwordhunter2") == \
        "site:support.google.com chrome click control shortcut"
    assert build_query("chrome", "click", "x" + SECRET) == \
        "site:support.google.com chrome click control shortcut"


def test_unknown_ui_homoglyph_duplicate_not_candidate():
    hook = UnknownUiHook(
        researcher=lambda q: ('Click "Send" now', ()))
    result = hook.lookup(
        title="Chrome", process="chrome.exe",
        layout_hash="h1", action="click", target="Compose",
        labels_seen=["Send", "S\u0435nd"])
    assert result.candidate == ""


# -- routines / fast paths -----------------------------------------

def test_routine_step_action_and_hash_secret_free():
    out = RoutineStep(action=SECRET, target="x",
                      layout_hash=SECRET).to_dict()
    assert out == {
        "action": "[redacted]", "target": "x", "text": "",
        "expect": "", "layout_hash": "[redacted]", "selector": "",
        "aria_label": "", "exact": False, "preserve_draft": False,
        "allow_submit_keys": False, "optional": False}


def test_routine_record_rejects_empty_action(tmp_path):
    store = RoutineStore(tmp_path)
    with pytest.raises(ValueError):
        store.record("open x", "browser",
                     [RoutineStep(action="x" * 61, target="y")])


def test_routine_get_mutated_toggle_not_handed_out(tmp_path):
    store = RoutineStore(tmp_path)
    store.record("open x", "browser",
                 [RoutineStep(action="open", target="x")])
    store._routines["open x"].toggle = "unknown_toggle"
    assert store.get("open x") is None


def test_dm_plan_mutated_identity_invalid():
    plan = build_dm_plan("instagram", "jasleen", "hi")
    plan.recipient = "jasleen\nSend"
    assert plan.routine_key == "dm:invalid"
    assert plan.clear_steps == []
    plan = build_dm_plan("instagram", "jasleen", "hi")
    plan.toggle = "email"
    assert plan.routine_key == "dm:invalid"


def test_fast_steps_fullwidth_and_negated_app():
    assert canonical_app("\uff43\uff48\uff52\uff4f\uff4d\uff45") == (
        "chrome", "Chrome", "browser")
    assert steps_for(
        "open_app", {"app": "do-not open chrome"}) is None


def test_desktop_fullwidth_and_do_not():
    plan = match_desktop_command(
        "open \uff43\uff48\uff52\uff4f\uff4d\uff45")
    assert plan.steps[0].target == "chrome"
    assert match_desktop_command("do-not open chrome") is None


# -- background / lanes / operator contract ------------------------

def test_background_camel_action_classification():
    session = BackgroundSession()
    assert session.check_action("sendInput") == (
        "send_input needs the foreground and would steal "
        "focus/cursor; escalate to the announced foreground "
        "lane or ask the user")
    assert session.check_action("cdpDom") is None
    assert LaneRouter().route("sendInput").lane == "foreground"
    assert LaneRouter().route("cdpDom").lane == "background"


def test_operator_bound_unknown_kwarg_refused():
    class Op:
        def run(self, goal, toggle, steps=None, **kw):
            return kw
    op = Op()
    op.run = functools.partial(op.run, payment=True)
    with pytest.raises(OperatorContractError):
        run_operator(op, "goal", "browser")


def test_lane_status_mutated_shapes_do_not_crash():
    router = LaneRouter()
    router.active_background = "corrupt"
    router.guard.violations = "corrupt"
    router.guard.capability = "corrupt"
    view = router.status_view()
    assert view["busy"] is False
    assert view["violations"] == []


# -- desktop awareness ---------------------------------------------

def test_ledger_proof_secret_not_persisted(tmp_path):
    ledger = CleanupLedger(str(tmp_path / "ledger.json"))
    entry = ledger.record_file(
        "/tmp/x.txt", proof=SECRET)
    assert entry["proof"] == "created"
    assert entry["kind"] == "file"
    assert entry["state"] == "open"
    assert entry["path"] == "/tmp/x.txt"
    assert entry["basename"] == "x.txt"
    assert entry["sha256"] == ""
    assert SECRET not in str(entry)
    assert SECRET not in (tmp_path / "ledger.json").read_text(encoding="utf-8")


def test_tab_display_and_awareness_labelled_secret():
    assert tab_display_name("\u2022 note.txt") == "note.txt"
    evidence = awareness_evidence(
        inventory=1, modals=0, dismissed=0, stale_closed=0,
        preserved=0, vision_counters="password=hunter2")
    assert evidence == (
        "desktop-awareness[inventory=1 modals=0 dismissed=0 "
        "stale_closed=0 preserved=0 duplicates=0 minimized=0 "
        "closed_windows=0 diff=+0/-0]")


# -- conversation secrets / negation --------------------------------

@pytest.mark.parametrize("text,masked", [
    ("sessionabc123456", "session[redacted]"),
    ("cookieabc123456", "cookie[redacted]"),
    ("bearerabc123456789", "bearer[redacted]"),
    ("xauth=abc12345", "xauth=[redacted]"),
    ("credentialabc123456", "credential[redacted]"),
])
def test_answers_glued_label_variants(text, masked):
    assert _has_secret(text) is True
    assert _mask_secrets(text) == masked


@pytest.mark.parametrize("text", [
    "author=shreesh", "token_count=5",
    "password_policy=strict", "the garden party",
])
def test_answers_benign_label_words_stay(text):
    assert redact_secret_shapes(text) == text


def test_parser_dict_key_compound_secret_masked():
    assert redact_obj_shapes({"xauth=abc12345": "v"}) == {
        "xauth=[redacted]": "v"}


def test_parsed_mutated_huge_slot_bounded():
    parsed = Parsed("answer")
    parsed.slots = {"k": "y" * 100000}
    assert parsed.to_dict()["slots"]["k"] == "y" * 20000


@pytest.mark.parametrize("text", [
    "please do not open chrome",
    "kindly do not open chrome",
    "do n't open chrome",
])
def test_parser_polite_negation_noop(text):
    parsed = parse(text)
    assert parsed.slots.get("answer_intent") == "negated_noop"


def test_parser_positive_still_operator_task():
    assert parse("please open chrome").intent == "operator_task"
