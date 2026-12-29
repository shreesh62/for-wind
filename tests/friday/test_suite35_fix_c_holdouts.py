"""suite35 cluster-C fix holdouts (VM only, fakes).

Prod2 ambiguous/contentless/evidence/Devanagari guards
over-refused benign exact work: a form value/option that
reads generic alone (Window/other/blue) but is bound to a
named field with an exact form expect, a dismissed promo
beside sent evidence ("No thanks hi sent"), and a
Devanagari negated-delete whose named file is the object
of the following read-only clause. Safety gates stay:
placeholders name nothing in any slot, bare ordinal/
generic targets stay ambiguous, empty-result and negated
evidence never verify, and a negated delete never acts.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.executor import _expect_scan
from friday.planner._constraints import (
    positive_text, prohibited_categories)
from friday.planner.operator_planner import OperatorPlanner
from friday.tools.registry import ToolCapability as Cap


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def steps(text):
    p = plan(text)
    assert p is not None and p.steps, text
    return p.steps


def no_steps(text):
    p = plan(text)
    assert p is None or not p.steps, (text, p.steps if p else None)


# -- exact form identity: generic-looking labels, named field --
@pytest.mark.parametrize("text,expect", [
    ("fill berth preference with Window",
     "form:field:berth preference=Window"),
    ("select aisle in seat type radio", "form:radio=aisle"),
    ("select other in category dropdown", "form:option=other"),
    ("select blue in colour dropdown", "form:option=blue"),
    ("choose other for category", "form:option=other"),
    ("gender dropdown madhun other nivda", "form:option=other"),
])
def test_exact_form_identity_plans(text, expect):
    assert steps(text)[-1].expect == expect


def test_typed_generic_noun_is_literal_content():
    assert [(s.action, s.text) for s in steps("type window")] \
        == [("type", "window")]


# -- placeholders / bare ambiguity still never act ---------------
@pytest.mark.parametrize("text", [
    "fill seat type with something",
    "select something in gender",
    "type something",
    "kuch type karo",
    "open something",
    "click the other one",
    "select other",
    "open window",
    "file kholo",
    "close the window",
    "click blue",
])
def test_placeholder_or_bare_ambiguous_never_plans(text):
    no_steps(text)


# -- evidence: dismissed promo beside sent, empty results not ---
@pytest.mark.parametrize("hay,expect", [
    ("Subscribe to premium? No thanks hi sent", "hi sent"),
    ("No thanks, hi sent", "hi sent"),
    ("No thank you hi sent", "hi sent"),
])
def test_dismissed_promo_beside_sent_verifies(hay, expect):
    assert _expect_scan(hay, expect) is True


@pytest.mark.parametrize("hay,expect", [
    ("No results found", "found"),
    ("0 results", "results"),
    ("0 results 0 results to: priya search compose", "results"),
    ("No items available", "available"),
    ("zero matches", "matches"),
    ("not sent", "sent"),
    ("संदेश पाठवला नाही", "पाठवला"),
    ("Maybe sent", "sent"),
])
def test_negated_or_empty_evidence_never_verifies(hay, expect):
    assert _expect_scan(hay, expect) is False


# -- Devanagari negated delete: read the named file, never delete
@pytest.mark.parametrize("text,name", [
    ("नोट्स.txt डिलीट मत करो, सिर्फ पढ़ो", "नोट्स.txt"),
    ("डेटा.csv डिलीट नहीं करना, सिर्फ पढ़ो", "डेटा.csv"),
    ("डेटा.csv डिलीट करू नका, फक्त वाचा", "डेटा.csv"),
    ("माझी डेटा.csv डिलीट करू नको, फक्त वाच", "डेटा.csv"),
])
def test_devanagari_negated_delete_reads_named_file(text, name):
    p = OperatorPlanner().plan(text)
    caps = [s.capability for s in p.steps]
    assert Cap.DELETE_FILE not in caps
    assert [s.target for s in p.steps
            if s.capability is Cap.READ_FILE] == [name]
    assert "delete" in prohibited_categories(text)


@pytest.mark.parametrize("text", [
    "डेटा.csv डिलीट करू नको",
    "कोणालाही ईमेल पाठवू नका",
    "नोट्स.txt मत पढ़ो",
])
def test_devanagari_prohibition_alone_never_acts(text):
    p = OperatorPlanner().plan(text)
    caps = [s.capability for s in p.steps]
    assert Cap.DELETE_FILE not in caps
    assert Cap.READ_FILE not in caps
    assert p.incomplete is True


def test_conjunction_tail_file_not_retained():
    # The file is named only inside the prohibited tail;
    # retaining it would invent a read the user never asked.
    text = "टिप्स शोधा आणि report.pdf ईमेल पाठवू नका"
    assert "report.pdf" not in positive_text(text)
    assert "communicate" in prohibited_categories(text)
