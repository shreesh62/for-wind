"""Prod3-c holdouts (2026-12-30 live free-key audit defects).

Mocked/offline only: no real keys, no network, zero quota.
Live evidence (base 02cd665d, NVIDIA 12 / OpenRouter 1x429):
(1) a cookie-banner screen summary ("- button: Accept all
    cookies" / "- textbox: Search") read the next element's
    UI role as the cookie value, upgraded the replan to
    secret, and left no eligible model; the routing
    despacing transforms also glued lines across newlines.
(2) the replan model returned a read step whose target was
    an XPath selector; _parse rejected selector targets for
    click/type only, so the plan was accepted and the read
    would verify on whole-page text as if it had extracted
    the selected nodes.
(3) the repair model proposed a correct diff plus an
    invented closing-brace context line; the strict parser
    refused with a bare "context mismatch", the format
    retry repeated the same line, and the patch was lost.
Fixes are general; these holdouts use unseen wordings.
"""
from __future__ import annotations

import json

from friday.brain.planner import GoalPlanner
from friday.repair.model_lane import _apply_diff, propose_model_patch
from friday.router.routing import _messages_contain_secret
from friday.secrets_text import contains_secret


# ---- (1) cookie-banner screen is not a secret ---------------------

def test_cookie_banner_summary_not_secret():
    summary = ("window: News (https://example.com)\n"
               "- button: Reject all cookies\n"
               "- button: Accept cookies\n"
               "- searchbox: Search the site\n"
               "- heading: Top stories")
    assert not contains_secret(summary)
    assert not _messages_contain_secret(
        [{"role": "user", "content": summary}])


def test_credential_label_then_ui_role_not_secret():
    for role in ("combobox", "slider", "menuitem", "dialog",
                 "checkbox", "tabpanel"):
        text = f"- button: Manage session\n- {role}: Preferences"
        assert not contains_secret(text), role
        assert not _messages_contain_secret(
            [{"role": "user", "content": text}]), role


def test_real_secret_still_caught_beside_ui_roles():
    assert contains_secret("cookie: sessionvalue123456")
    assert _messages_contain_secret(
        [{"role": "user",
          "content": "- textbox: Search\n"
                     "my password is hunter2secret"}])
    # Spelled-out key on one line still collapses and fires.
    assert _messages_contain_secret(
        [{"role": "user",
          "content": "key is s k - o r - v 1 - a b c d e f"}])
    # A credential value on the next line is still a value.
    assert contains_secret("cookie\nabc123456789")


def test_replan_observation_summary_not_secret():
    from types import SimpleNamespace
    obs = SimpleNamespace(
        title="Results", url="https://www.google.com/search",
        elements=[
            SimpleNamespace(role="button",
                            name="Accept all cookies",
                            enabled=True),
            SimpleNamespace(role="textbox", name="Search",
                            enabled=True)])
    summary = GoalPlanner.observation_summary(obs)
    prompt = GoalPlanner._user_prompt(
        "search for cycle care tips and save them", summary, "")
    assert not _messages_contain_secret([
        {"role": "system",
         "content": GoalPlanner._system_prompt()},
        {"role": "user", "content": prompt}])


# ---- (2) selector-shaped targets rejected for read too ------------

def _parse(steps):
    return GoalPlanner._parse(json.dumps(
        {"rationale": "x", "steps": steps}))


def test_read_xpath_target_rejects_whole_plan():
    steps, _ = _parse([
        {"action": "click", "target": "Reject all cookies",
         "expect": "banner gone"},
        {"action": "read",
         "target": "//div[contains(@class,'result')]",
         "expect": "result snippets"}])
    assert steps == []


def test_css_selector_targets_rejected():
    for action, target in (
            ("read", "#search-results"),
            ("read", ".result-snippet"),
            ("click", "button.submit-btn"),
            ("type", "input[name='q']"),
            ("click", "[data-testid='send']")):
        steps, _ = _parse([{"action": action, "target": target,
                            "text": "x", "expect": "done"}])
        assert steps == [], (action, target)


def test_label_targets_still_parse():
    steps, _ = _parse([
        {"action": "click", "target": "#1 result",
         "expect": "result opens"},
        {"action": "read", "target": "search results",
         "expect": "snippets visible"},
        {"action": "type", "target": "Search",
         "text": "cycle care", "expect": "typed"}])
    assert [s.action for s in steps] == ["click", "read", "type"]


# ---- (3) repair retry feedback names the offending line -----------

_SRC = {"pkg/tax.py": "def tax(amount):\n"
                      "    return amount * 18 / 10\n"}


def test_context_mismatch_names_offending_line():
    diff = ("--- a/pkg/tax.py\n+++ b/pkg/tax.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def tax(amount):\n"
            "-    return amount * 18 / 10\n"
            "+    return amount * 18 / 100\n"
            " }")
    patched, problem = _apply_diff(_SRC, diff)
    assert patched is None
    assert "context mismatch" in problem
    assert "'}'" in problem


def test_deleted_line_mismatch_names_offending_line():
    diff = ("--- a/pkg/tax.py\n+++ b/pkg/tax.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def tax(amount):\n"
            "-    return amount * 18 / 1000\n"
            "+    return amount * 18 / 100")
    patched, problem = _apply_diff(_SRC, diff)
    assert patched is None
    assert "deleted-line mismatch" in problem
    assert "1000" in problem


def test_repair_retry_feedback_carries_line(tmp_path):
    src = tmp_path / "src"
    (src / "pkg").mkdir(parents=True)
    (src / "pkg" / "tax.py").write_text(_SRC["pkg/tax.py"],
                                        encoding="utf-8")
    seen = []

    def model(messages):
        seen.append(messages[-1]["content"])
        if len(seen) == 1:
            diff = ("--- a/pkg/tax.py\n+++ b/pkg/tax.py\n"
                    "@@ -1,3 +1,3 @@\n"
                    " def tax(amount):\n"
                    "-    return amount * 18 / 10\n"
                    "+    return amount * 18 / 100\n"
                    " }")
        else:
            diff = ("--- a/pkg/tax.py\n+++ b/pkg/tax.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    " def tax(amount):\n"
                    "-    return amount * 18 / 10\n"
                    "+    return amount * 18 / 100")
        return json.dumps({"rationale": "divide by 100",
                           "diff": diff})

    out = propose_model_patch(
        "AssertionError: tax(1000) returned 1800.0 in pkg/tax.py",
        source_root=src, model_complete=model,
        target_paths=["pkg/tax.py"])
    assert out.status == "proposed"
    assert "/ 100" in out.proposal.files["pkg/tax.py"]
    # The retry turn named the invented line for the model.
    assert "'}'" in seen[1]
