"""Suite30 fix lane A holdouts (VM only, fakes).

The prod-final locative-write guard treated every
"<x> madhe <value> liha" as writing into an unopened app
surface, vetoing the Marathi form fill (crazy170/225)
where the locative names a form field the plan clicks
and types into with a form:field expect. General rule:
a field locative the plan addresses exactly is reached;
an app/container locative still has to be opened, in
any clause of a compound, and is never a form field.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def typed(text):
    p = plan(text)
    assert p is not None and p.steps, text
    return p.steps


def declined(text):
    p = plan(text)
    assert p is None or (not p.steps and p.needs_model), (
        text, p.steps if p else None)


@pytest.mark.parametrize("text,field,value", [
    ("district madhe Nashik liha", "district", "Nashik"),
    ("taluka madhe Haveli liha", "taluka", "Haveli"),
    ("village madhe Wai liha", "village", "Wai"),
    ("occupation madhe Farmer liha", "occupation", "Farmer"),
    ("pincode madhe 411001 liha", "pincode", "411001"),
    ("username madhe aarav99 liha", "username", "aarav99"),
    # Field-plausible noun: a verification-code field is
    # a field, not the editor app.
    ("code madhe 482910 liha", "code", "482910"),
])
def test_unseen_field_locative_fill_exact(text, field, value):
    ss = typed(text)
    assert [s.text for s in ss if s.action == "type"] == [value]
    assert ss[-1].target == field
    assert ss[-1].expect == f"form:field:{field}={value}"
    assert not any(s.action == "open" for s in ss)


def test_unseen_two_field_fills_exact():
    text = ("surname madhe Patil liha ani "
            "district madhe Satara liha")
    ss = typed(text)
    assert [s.text for s in ss if s.action == "type"] == [
        "Patil", "Satara"]
    assert [s.expect for s in ss if s.action == "type"] == [
        "form:field:surname=Patil",
        "form:field:district=Satara"]


def test_unseen_fill_submit_compound_exact():
    ss = typed("district madhe Nashik liha ani form pathva")
    assert [s.text for s in ss if s.action == "type"] == ["Nashik"]
    assert ss[-1].expect == "form:submitted"


@pytest.mark.parametrize("text", [
    # App/container locative: never a form field, and a
    # plan that does not open it must decline whole.
    "notepad madhe hello liha",
    "word madhe hello liha",
    "excel madhe hello liha",
    "whatsapp madhe hello liha",
    "browser madhe hello liha",
    "document madhe hello liha",
    "write hello in notepad",
    "hello notepad madhe liha",
    # Compound: a good field fill does not launder an
    # app locative in the other clause, either order.
    "district madhe Nashik liha ani notepad madhe hello liha",
    "notepad madhe hello liha ani district madhe Nashik liha",
    # Negated fill stays inert.
    "district madhe Nashik liha nako",
    # English type-into an unaddressed locative: the
    # grammar produces no field step, so declining is
    # honest rather than typing wherever focus is.
    "type Nashik in district",
])
def test_app_locative_never_field_fill(text):
    declined(text)
