"""Audit-fixes52 humanconvo holdouts (VM-only, fakes/static).

Residual classes: quoted/:=/glued-prose/alpha-glued secret
masking across parser/answers/perception, generic-commit
consequential classification (parser/vision/executor),
discourse-prefix and post-verb negation, hidden-row key
spellings, camelCase/compound contradictory verdicts,
dialog duplicate-dismiss identity, DM step binding.
"""
import pytest

from friday.conversation.answers import _has_secret, _mask_secrets
from friday.conversation.engine import ConversationEngine
from friday.conversation.parser import (
    contains_secret_shape, parse, redact_secret_shapes)
from friday.human.dialogs import (
    DialogSnapshot, classify_dialog, safe_dismiss_button)
from friday.human.executor import (
    StepResult, TaskResult, _consequential_search)
from friday.human.fast_dm import build_dm_plan
from friday.human.perception import (
    Element, observation_from_dom)
from friday.human.perception import (
    redact_secret_shapes as human_redact)
from friday.human.routines import RoutineStep
from friday.human.vision_loop import (
    is_consequential_label, is_sensitive_label,
    parse_vision_verdict)

SECRET = "hunter2x"


# -- secret masking -------------------------------------------------

@pytest.mark.parametrize("text", [
    f'"password" : "{SECRET}"',
    f"'password' : '{SECRET}'",
    f"password := {SECRET}",
    f"password => {SECRET}",
    f"mypassword is {SECRET}",
    "passwordsunshine",
    "tokenabcdefghij",
    "secretabcdefghij",
])
def test_secret_shapes_masked_everywhere(text):
    for out in (redact_secret_shapes(text), human_redact(text)):
        assert SECRET not in out
        assert "sunshine" not in out
        assert "abcdefghij" not in out
    assert contains_secret_shape(text) is True
    assert _has_secret(text) is True
    assert SECRET not in _mask_secrets(text)


@pytest.mark.parametrize("text", [
    "tokenizer=bert", "secretary=alice", "author=someone",
    "passwordless login kaise hota hai",
    "tokenization samjhao", "authentication code kya hai",
    "token_count=5", "sessional exam kab hai",
])
def test_benign_label_words_stay_usable(text):
    assert redact_secret_shapes(text) == text
    assert contains_secret_shape(text) is False


# -- consequential classification -----------------------------------

@pytest.mark.parametrize("text", [
    "charge my card", "claim the reward",
    "activate the subscription", "erase all data",
    "grant access to him", "revoke his access",
    "block that user", "withdraw 500 rupees",
    "install that app", "register for the course",
    "donate 100 rupees", "redeem the code", "vote for him",
    "merge the pull request", "deploy the site",
    "overwrite the file", "archive all chats",
    "empty the cart", "replace the file",
    "commit the changes", "push the code",
    "reserve a table", "rent a car", "sign up for premium",
    "close my account", "factory reset the phone",
    "report that user", "clear browsing history",
])
def test_parser_generic_commits_consequential(text):
    assert parse(text).consequential is True


@pytest.mark.parametrize("text", [
    "charge my phone", "merge sort samjhao",
    "report card dikhao", "archive folder kholo",
    "rent agreement dikhao", "block diagram banao",
    "claim kya hota hai",
])
def test_parser_noun_neighbours_not_consequential(text):
    assert parse(text).consequential is False


@pytest.mark.parametrize("label", [
    "Charge", "Claim", "Reserve", "Overwrite", "Merge",
    "Deploy", "Commit", "Archive", "Empty cart",
    "Replace file", "Push code", "Rent now",
])
def test_vision_bare_generic_commits(label):
    assert is_consequential_label(label) is True


@pytest.mark.parametrize("label", [
    "Merge sort", "Archive folder", "Push notifications",
    "Rent agreement", "Play", "Save", "Close",
])
def test_vision_noun_neighbours_ordinary(label):
    assert is_consequential_label(label) is False


@pytest.mark.parametrize("label", [
    "Erase all", "Charge", "Grant access", "Install",
    "Unsubscribe", "Withdraw", "Merge", "click Archive",
    "Empty cart", "Sign up",
])
def test_executor_consequential_labels(label):
    assert _consequential_search(label) is not None, label


@pytest.mark.parametrize("label", [
    "Merge sort", "Archive folder", "click Play",
])
def test_executor_noun_neighbours_ordinary(label):
    assert _consequential_search(label) is None, label


@pytest.mark.parametrize("label", [
    "totp", "cvc", "mnemonic", "dob", "2fa code",
    "recovery phrase", "security answer",
])
def test_sensitive_label_variants(label):
    assert is_sensitive_label(label) is True


def test_sensitive_label_benign_neighbour():
    assert is_sensitive_label("pan fry") is False


# -- negation --------------------------------------------------------

@pytest.mark.parametrize("text", [
    "pls don't delete it", "plz do not send it",
    "stop, do not transfer money", "hey don't delete that",
    "ok don't send it", "bhai delete mat kar",
    "yaar don't post this", "sir please do not delete",
])
def test_discourse_prefix_negation_noop(text):
    parsed = parse(text)
    assert parsed.intent == "answer"
    assert parsed.consequential is False


def _dialog(body, buttons, goal):
    return classify_dialog(
        DialogSnapshot(title=body, texts=[body],
                       buttons=buttons), goal=goal)


def test_dialog_post_verb_negation():
    save = ["Save", "Don't Save", "Cancel"]
    assert _dialog("Save changes?", save,
                   "discard mat karo, save karo").button == "save"
    assert _dialog("Save changes?", save,
                   "save mat karo").button == "don't save"
    assert _dialog("Save changes?", save,
                   "save karo, discard mat karo").button == "save"
    assert _dialog("Update available",
                   ["Update now", "Later"],
                   "update mat karo").button == "later"
    assert _dialog("Update available",
                   ["Update now", "Later"],
                   "update nahi karna hai").button == "later"
    recover = _dialog("Recover unsaved document?",
                      ["Recover", "Discard"],
                      "recover mat karo")
    assert recover.action == "human"


def test_dialog_charge_card_is_hard_payment():
    decision = _dialog(
        "Charge your card to continue?",
        ["Charge", "Close"], "open the app")
    assert decision.action == "human"
    assert decision.kind == "payment_destructive"


@pytest.mark.parametrize("buttons", [
    ["close icon", "close button"],
    ["Dismiss", "tertiaryCtaDismiss"],
    ["OK", "Okay"],
])
def test_safe_dismiss_duplicate_core_ambiguous(buttons):
    assert safe_dismiss_button(buttons) == ""


def test_safe_dismiss_distinct_cores_still_pick():
    assert safe_dismiss_button(["Close", "Cancel"]) == "close"


# -- perception hidden rows ------------------------------------------

@pytest.mark.parametrize("row", [
    {"name": "Send", "enabled": True, "ariaHidden": True},
    {"name": "Send", "enabled": True, "isHidden": True},
    {"name": "Send", "enabled": True, "off_screen": True},
    {"name": "Send", "enabled": True, "occluded": True},
    {"name": "Send", "enabled": True, "covered": True},
    {"name": "Send", "enabled": True,
     "pointer_events": "none"},
    {"name": "Send", "enabled": True,
     "attrs": {"hidden": True}},
    {"name": "Send", "enabled": True, "isVisible": False},
])
def test_hidden_row_spellings_not_targets(row):
    obs = observation_from_dom({"elements": [row]})
    assert obs.elements[0].enabled is False
    assert obs.find("Send") is None


def test_element_hidden_attrs_disable():
    assert Element("1", name="Send",
                   attrs={"isHidden": True}).enabled is False
    assert Element("1", name="Send",
                   attrs={"hidden": False}).enabled is True


# -- contradictory success -------------------------------------------

@pytest.mark.parametrize("raw", [
    '{"match": true, "timedOut": true}',
    '{"match": true, "OK": false}',
    '{"match": true, "error_code": 500}',
    '{"match": true, "failed_count": 1}',
    '{"match": true, "status": "partial_failure"}',
    '{"match": true, "status": "not_sent"}',
    '{"match": true, "detail": {"ok": false}}',
    '{"match": true, "needsApproval": true}',
    '{"match": true, "http_status": 500}',
    '{"match": true, "exit_code": 1}',
])
def test_vision_verdict_contradictory_variants(raw):
    assert parse_vision_verdict(raw) == {}


def test_vision_verdict_clean_still_parses():
    assert parse_vision_verdict(
        '{"match": true, "status": "done",'
        ' "error_code": 0}') == {"match": True}


@pytest.mark.parametrize("result,decision", [
    ({"status": "approved", "denied": True}, "approve"),
    ({"status": "approved", "timedOut": True}, "approve"),
    ({"status": "approved", "error_code": 1}, "approve"),
    ({"status": "approved", "failed_count": 2}, "approve"),
    ({"status": "approved", "state": "partial_failure"},
     "approve"),
    ({"status": "denied", "approved": True}, "deny"),
])
def test_decision_ok_contradictory_variants(result, decision):
    assert ConversationEngine._decision_ok(
        result, decision) is False


def test_decision_ok_clean_still_decided():
    assert ConversationEngine._decision_ok(
        {"status": "approved", "ok": True}, "approve") is True
    assert ConversationEngine._decision_ok(
        {"status": "denied"}, "deny") is True


def test_result_ok_contradictory_dict():
    assert ConversationEngine._result_ok(
        {"ok": True, "error": "x"}) is False
    assert ConversationEngine._result_ok(
        {"ok": True, "timedOut": True}) is False
    assert ConversationEngine._result_ok({"ok": True}) is True


def test_executor_ok_beside_failure_evidence():
    step = RoutineStep("click", "Send")
    assert StepResult(
        step, True, "failed to send", 1, effect="confirmed",
        status="done").to_dict()["ok"] is False
    assert StepResult(
        step, True, "error dialog dismissed; sent", 1,
        effect="confirmed",
        status="done").to_dict()["ok"] is True
    assert TaskResult(
        "g", True, status="done",
        detail="timed out").to_dict()["ok"] is False
    assert TaskResult(
        "g", True, status="done",
        detail="no error").to_dict()["ok"] is True


# -- DM mutated steps -------------------------------------------------

def test_dm_plan_steps_bound_to_identity():
    plan = build_dm_plan("instagram", "alice", "hi")
    assert "alice" in plan.confirm_prompt
    assert plan.routine_key == "dm:instagram:alice"
    plan.send_steps[0].target = "Delete"
    assert plan.confirm_prompt == \
        "Invalid message plan; nothing to confirm."
    assert plan.routine_key == "dm:invalid"
    assert plan.clear_steps == []


def test_dm_plan_recipient_step_mutation_invalid():
    plan = build_dm_plan("instagram", "alice", "hi")
    plan.pre_confirm_steps[2].target = "bob"
    assert plan.routine_key == "dm:invalid"
