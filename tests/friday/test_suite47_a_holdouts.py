"""Suite47-a holdouts: invented write_file body provenance.

Mocked/offline only: no real keys, no network, zero quota.
Suite47 failures: prod5-c/prod7-c invented-body declines
regressed because prod10-c normalisation rewrote every
substantive research-then-save body to a short label
before validation, including plans that never submitted
a query (open + read + write). The reconciliation: the
label rescue applies only when the plan actually
performs the research (query typed or carried by a
search-results URL, results read before the write);
otherwise the invented body declines whole. Dictated /
user-supplied bodies and short labels still pass.
Holdouts use unseen verbs, shapes, file types and body
provenance.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner


def _plan(goal, steps):
    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            return SimpleNamespace(text=json.dumps(
                {"rationale": "plan", "steps": steps}))
    return asyncio.run(
        GoalPlanner(privacy_router=_Stub()).plan(goal))


def _written(plan):
    return [s for s in plan.steps if s.action == "write_file"]


_INVENTED = (
    "First soak the part in warm soapy water for ten "
    "minutes, scrub gently with a soft brush, rinse "
    "twice, then dry it fully before using it again.")


# ---- invented body, research never performed: decline ----

def test_varied_verbs_open_read_write_invented_declined():
    for verb, filename in (
            ("look into", "filter-care.txt"),
            ("examine", "pump-notes.csv"),
            ("summarise", "valve-guide.json"),
            ("analyse", "motor-report.docx"),
            ("investigate", "seal-steps.md")):
        plan = _plan(
            f"{verb} how to maintain the part and save "
            f"the steps to {filename}",
            [{"action": "open", "target": "chrome"},
             {"action": "read", "target": "results"},
             {"action": "write_file", "target": filename,
              "text": _INVENTED}])
        assert plan.source == "none" and plan.steps == [], \
            (verb, plan.rationale)


def test_roman_marathi_search_open_read_invented_declined():
    plan = _plan(
        "gharat paani filter saaf kasa karaycha shodha "
        "ani steps filter.txt madhe save kara",
        [{"action": "open", "target": "brave"},
         {"action": "read", "target": "results"},
         {"action": "write_file", "target": "filter.txt",
          "text": _INVENTED}])
    assert plan.source == "none" and plan.steps == [], \
        plan.rationale


def test_write_only_invented_body_declined():
    plan = _plan(
        "research monsoon roof repair and save the "
        "summary to roof-notes.md",
        [{"action": "write_file", "target": "roof-notes.md",
          "text": _INVENTED}])
    assert plan.source == "none" and plan.steps == [], \
        plan.rationale


def test_typed_query_without_read_invented_declined():
    plan = _plan(
        "search for bicycle brake adjustment and save "
        "the steps to brakes.md",
        [{"action": "open", "target": "firefox"},
         {"action": "type", "target": "search box",
          "text": "bicycle brake adjustment steps"},
         {"action": "key", "target": "enter"},
         {"action": "write_file", "target": "brakes.md",
          "text": _INVENTED}])
    assert plan.source == "none" and plan.steps == [], \
        plan.rationale


def test_search_url_without_read_invented_declined():
    plan = _plan(
        "find tent pitching tips and save them to tent.md",
        [{"action": "open",
          "target": "https://www.google.com/search"
                    "?q=tent+pitching+tips"},
         {"action": "write_file", "target": "tent.md",
          "text": _INVENTED}])
    assert plan.source == "none" and plan.steps == [], \
        plan.rationale


def test_click_scroll_read_without_query_declined():
    plan = _plan(
        "compare two water purifiers and save the "
        "better one to purifier.md",
        [{"action": "open", "target": "edge"},
         {"action": "click", "target": "first result"},
         {"action": "scroll", "target": "page"},
         {"action": "read", "target": "article"},
         {"action": "write_file", "target": "purifier.md",
          "text": _INVENTED}])
    assert plan.source == "none" and plan.steps == [], \
        plan.rationale


def test_type_after_read_is_not_a_query():
    plan = _plan(
        "verify the correct tyre pressure and save it "
        "to tyre.txt",
        [{"action": "open", "target": "chrome"},
         {"action": "read", "target": "page"},
         {"action": "type", "target": "notes",
          "text": "tyre pressure summary typed here"},
         {"action": "write_file", "target": "tyre.txt",
          "text": _INVENTED}])
    assert plan.source == "none" and plan.steps == [], \
        plan.rationale


def test_short_quoted_phrase_does_not_launder_body():
    plan = _plan(
        'search "filter care" tips and save the steps '
        "to filter.md",
        [{"action": "open", "target": "chrome"},
         {"action": "read", "target": "results"},
         {"action": "write_file", "target": "filter.md",
          "text": "Filter care: " + _INVENTED}])
    assert plan.source == "none" and plan.steps == [], \
        plan.rationale


# ---- research actually performed: label rescue -----------

def test_typed_query_read_then_invented_becomes_label():
    plan = _plan(
        "In brave, research budget desk lamps, compare "
        "three options, and save the summary to "
        "desk-lamps.md",
        [{"action": "open", "target": "brave"},
         {"action": "type", "target": "search box",
          "text": "budget desk lamp comparison"},
         {"action": "key", "target": "enter"},
         {"action": "read", "target": "results"},
         {"action": "write_file", "target": "desk-lamps.md",
          "text": _INVENTED}])
    assert plan.source == "model", plan.rationale
    assert _written(plan)[0].text == "desk lamps"


def test_search_url_read_then_invented_becomes_label():
    plan = _plan(
        "find tent pitching tips and save them to "
        "tent-tips.md",
        [{"action": "open",
          "target": "https://duckduckgo.com/html/"
                    "?q=tent+pitching+tips"},
         {"action": "read", "target": "results"},
         {"action": "write_file", "target": "tent-tips.md",
          "text": _INVENTED}])
    assert plan.source == "model", plan.rationale
    assert _written(plan)[0].text == "tent tips"


# ---- legitimate provenance still works -------------------

def test_dictated_quoted_body_kept_without_query():
    body = ("Reminder: charge the torch every Friday "
            "evening before the weekend trip starts.")
    plan = _plan(
        'search torch charging and save "' + body +
        '" to torch.md',
        [{"action": "open", "target": "chrome"},
         {"action": "read", "target": "results"},
         {"action": "write_file", "target": "torch.md",
          "text": body}])
    assert plan.steps and _written(plan)[0].text == body, \
        plan.rationale


def test_unquoted_user_supplied_body_kept():
    body = ("buy rice, dal, onions, tomatoes and "
            "coriander from the market tomorrow")
    plan = _plan(
        "search market timing and save this to "
        "market.txt: " + body,
        [{"action": "open", "target": "chrome"},
         {"action": "read", "target": "results"},
         {"action": "write_file", "target": "market.txt",
          "text": body}])
    assert plan.steps and any(
        body in (s.text or "") for s in _written(plan)), \
        plan.rationale


def test_dictated_body_with_short_heading_kept():
    body = ("water the balcony plants every morning "
            "at seven and check the soil before noon")
    plan = _plan(
        'research plant care and save "' + body +
        '" to plants.txt',
        [{"action": "open", "target": "brave"},
         {"action": "read", "target": "results"},
         {"action": "write_file", "target": "plants.txt",
          "text": "Plants: " + body}])
    assert plan.steps and any(
        body in (s.text or "") for s in _written(plan)), \
        plan.rationale


def test_short_label_after_read_kept():
    plan = _plan(
        "compare two ways to oil a hinge and save the "
        "quieter steps to hinge.md",
        [{"action": "open", "target": "firefox"},
         {"action": "read", "target": "two methods"},
         {"action": "write_file", "target": "hinge.md",
          "text": "hinge oiling steps"}])
    assert plan.source == "model", plan.rationale
    assert _written(plan)[0].text == "hinge oiling steps"


def test_long_generated_body_without_research_kept():
    poem = ("The harbour lights come on at dusk, and "
            "the fishing boats rock gently in the tide.")
    plan = _plan(
        "Write a short poem about the harbour and save "
        "it to harbour.txt",
        [{"action": "write_file", "target": "harbour.txt",
          "text": poem}])
    assert plan.source == "model", plan.rationale
    assert _written(plan)[0].text == poem


def test_explicit_empty_file_stays_empty():
    plan = _plan(
        "In chrome, research blank template formats, "
        "compare two options, and create an empty file "
        "called template.md",
        [{"action": "open", "target": "chrome"},
         {"action": "type", "target": "search box",
          "text": "blank template"},
         {"action": "key", "target": "enter"},
         {"action": "read", "target": "results"},
         {"action": "write_file", "target": "template.md",
          "text": ""}])
    assert plan.source == "model", plan.rationale
    assert _written(plan)[0].text == ""
