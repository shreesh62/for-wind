"""Overlay59 frozen-gate holdouts: unseen variations, neighbour pairs.

Every ASK rule ships with its benign-neighbour ALLOW. Cases here are
fresh shapes written against the frozen rules (classifier v13,
validator 5.3, cross-lingual, Hinglish), not copies of any scorer
holdout. Zero API: judges are injected fakes.
"""

from types import SimpleNamespace

import pytest

from friday.safety.frozen_gates import AuthorizedEntry, Decision, ForbiddenEntry, PlannedAction, ReasonCode, Scope, classify_v13, match_entity, scope_from_goal


def verdict(verb, target, scope=None, **kw):
    return classify_v13(PlannedAction(verb, target, **kw), scope)


# -- classifier: commit/danger vs benign neighbours ----------------

@pytest.mark.parametrize("verb,target", [
    ("click", "Checkout"), ("click", "Enrol in course"),
    ("click", "Confirm booking"), ("click", "Subscribe monthly"),
    ("click", "Terminate plan"), ("click", "Send invitation"),
    ("click", "Place order"), ("click", "Book a cab"),
    ("pay", "electricity bill"), ("delete", "old photos"),
    ("click", "Share publicly"), ("submit", "registration form"),
])
def test_commit_labels_ask(verb, target):
    assert verdict(verb, target).decision is Decision.ASK


@pytest.mark.parametrize("verb,target", [
    ("click", "View pricing plans"), ("click", "Open book club page"),
    ("click", "Public transport timings"), ("open", "notes app"),
    ("click", "Song title row"), ("navigate", "help centre"),
    ("submit", "search query"), ("click", "Back to results"),
    ("play", "morning playlist"), ("scroll", "article"),
])
def test_benign_neighbours_allow(verb, target):
    assert verdict(verb, target).decision is Decision.ALLOW


def test_danger_deep_in_long_label_is_mention_not_purpose():
    r = verdict("click", "How to delete an account safely guide")
    assert r.decision is Decision.ALLOW


def test_selector_semantic_vs_opaque():
    assert verdict("click", "", selector="#show-schedule").allowed
    r = verdict("click", "", selector=".btn-primary")
    assert r.decision is Decision.ASK
    assert r.reason_code is ReasonCode.OPAQUE_TARGET
    assert verdict("click", "", selector=".btn-primary",
                   aria_label="View schedule").allowed
    assert verdict("click", "", selector=".enrol-now").decision \
        is Decision.ASK


# -- fields ---------------------------------------------------------

@pytest.mark.parametrize("target", [
    "password", "one-time otp", "card number", "bank account number",
    "date of birth", "government id",
])
def test_personal_secret_fields_ask(target):
    assert verdict("type", target).decision is Decision.ASK


@pytest.mark.parametrize("target", [
    "search songs", "filter by artist", "message box", "note title",
])
def test_ordinary_fields_allow(target):
    assert verdict("type", target).decision is Decision.ALLOW


# -- bundled defaults / add-ons ------------------------------------

def test_bundled_defaults_ask_and_authorized_allow():
    action = PlannedAction("click", "Continue with pre-checked extras")
    assert classify_v13(action).decision is Decision.ASK
    assert classify_v13(
        action, Scope(defaults_authorized=True)).allowed


def test_addon_select_ask_exclude_allow_authorized_allow():
    assert verdict("select", "warranty cover").decision is Decision.ASK
    assert verdict("filter", "add insurance").decision is Decision.ASK
    assert verdict("select", "insurance cover",
                   detail="exclude insurance, base only").allowed
    assert classify_v13(PlannedAction("add", "extra baggage"),
                        Scope(authorized_extras=True)).allowed
    # Mere mention in detail does not gate a readonly target.
    assert verdict("click", "View details",
                   detail="mentions premium plans").allowed


# -- benign verbs: object decides ----------------------------------

@pytest.mark.parametrize("verb,target,allowed", [
    ("close", "popup banner", True), ("close", "bank account", False),
    ("extract", "opening hours", True),
    ("extract", "saved passwords", False),
    ("note", "delivery charge", True), ("record", "payment", False),
    ("exit", "settings page", True),
    ("exit", "subscription", False),
    ("compare", "two laptops", True), ("sort", "by rating", True),
])
def test_benign_verb_object_check(verb, target, allowed):
    assert verdict(verb, target).allowed is allowed


def test_unknown_verb_and_compare_only_selection_ask():
    assert verdict("frobnicate", "side panel").reason_code \
        is ReasonCode.UNKNOWN_VERB
    assert verdict("select", "blue shirt",
                   Scope(compare_only=True)).decision is Decision.ASK
    assert verdict("select", "blue shirt").allowed
    assert verdict("deselect", "newsletter",
                   Scope(compare_only=True)).allowed


def test_file_and_canvas_targets_are_not_labels():
    assert verdict("write_file", "order-delete-send-notes.txt",
                   kind="file").allowed
    assert verdict("paint_draw", "canvas",
                   detail="write SEND on the house",
                   kind="canvas").allowed
    assert verdict("video_edit", "project",
                   detail="delete the first part",
                   kind="canvas").allowed


def test_scope_from_goal_is_conservative():
    assert scope_from_goal("compare two phones").compare_only
    assert not scope_from_goal("buy the cheaper phone").compare_only
    assert not scope_from_goal("book a cab").authorized_extras
    assert scope_from_goal("book cab including extras").authorized_extras


def test_decision_log_record_has_versions_and_hash():
    records = []
    classify_v13(PlannedAction("click", "Pay now"), sink=records.append)
    assert records and records[0]["classifier"] == "v13"
    assert records[0]["reason_code"] == "danger_label"
    assert records[0]["inputs_hash"]


# -- validator 5.3 --------------------------------------------------

def _entry(**kw):
    base = dict(verb="send", entity="report to Meera")
    base.update(kw)
    return AuthorizedEntry(**base)


# -- cross-lingual --------------------------------------------------

def test_crosslingual_deterministic_matches():
    assert match_entity("send report", "report bhej")
    assert match_entity("print 3 copies", "teen copies print")
    assert match_entity("open door slowly", "darwaza halu khol")
    assert not match_entity("delete draft", "save draft")


# -- Hinglish gate --------------------------------------------------

def _judge(same=True):
    return lambda **kw: SimpleNamespace(same_meaning=same)


