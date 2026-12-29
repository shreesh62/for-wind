"""fix87: pending confirm must not hijack new commands; ordinary
GUI work must not escalate to a big AI; browser/file/settings
compound goals must plan deterministically (cursor-visible GUI
steps) instead of erroring pre-cursor in the model lane; typed
final errors must surface in the answer, not "On it:".
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import pc_text20_tasks as harness
from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState, _task_answer
from friday.brain.planner import GoalPlanner
from friday.conversation.parser import parse
from friday.profile import (CredentialBroker, InMemoryBackend,
                            Profile, ProfileStore)
from friday.profile.fastpath import FastPathRouter


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def say(panel, text, session="chat"):
    return panel.conversation.handle(text, session=session)


# ---------------------------------------------------------- negation
@pytest.mark.parametrize("text,constraint", [
    # Unseen variants of the read-only list shape: a positive
    # open+report main clause with scoped prohibitions is a task,
    # never a standalone negation.
    ("Open Notes and tell me how many pinned notes I have, "
     "do not open any note and do not edit anything",
     "do not open any note and do not edit anything"),
    ("Open WhatsApp and tell me how many unread chats I have, "
     "do not open any chat and do not send anything",
     "do not open any chat and do not send anything"),
    ("In Chrome, open Gmail and search for University of "
     "Cincinnati, tell me the subject of the most recent result, "
     "do not open, reply to, delete or mark anything",
     "do not open, reply to, delete or mark anything"),
    ("Open Calendar and tell me the next event, do not accept, "
     "decline or delete anything",
     "do not accept, decline or delete anything"),
    ("Check my inbox and tell me the newest sender, do not open, "
     "archive or reply to anything",
     "do not open, archive or reply to anything"),
])
def test_scoped_prohibitions_are_operator_tasks(text, constraint):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") is None, text
    assert p.slots.get("constraints") == [constraint], text


@pytest.mark.parametrize("text", [
    "don't open gmail",
    "open chrome, actually don't open it",
    "open chrome, don't",
    "gmail mat kholo",
])
def test_standalone_negation_still_cancels(text):
    p = parse(text)
    assert p.slots.get("answer_intent") == "negated_noop", text


# --------------------------------------------------------- escalation
@pytest.mark.parametrize("text", [
    "Make the video fullscreen",
    "Make this photo fullscreen",
    "Make the video full screen please",
    "Exit fullscreen and pause the video",
])
def test_gui_manipulation_never_escalates(text):
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


@pytest.mark.parametrize("text,kind", [
    ("Generate a video of rain over the sea", "video_gen"),
    ("Create a new image of a mountain at dawn", "image_gen"),
    ("Make an image of a robot chef", "image_gen"),
])
def test_real_generation_still_escalates(text, kind):
    p = parse(text)
    assert p.intent == "escalation", (text, p.intent)
    assert p.slots.get("kind") == kind


# ------------------------------------------------------------ pending
def test_pending_escalation_does_not_hijack_new_command(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "Generate a video of rain over the sea")
    assert out["status"] == "confirm", out
    out = say(panel, "Open Notes and tell me how many pinned "
                     "notes I have, do not open any note and "
                     "do not edit anything")
    assert out["intent"] == "operator_task", out
    assert "Samajh gaya, nahi karunga" not in out["answer"]
    assert out.get("pending_cancelled") is True
    assert panel.conversation.pending_view("chat") is None


def test_pending_confirm_clear_no_variants(tmp_path):
    panel = make_panel(tmp_path)
    for reply in ("no thanks", "no, don't", "nahi, mat karo"):
        out = say(panel, "Generate a video of rain")
        assert out["status"] == "confirm", out
        out = say(panel, reply)
        assert out["status"] == "cancelled", (reply, out)
        assert panel.conversation.pending_view("chat") is None


def test_pending_confirm_clear_yes_variant(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "ab ye email bhej do admissions ko")
    assert out["status"] == "confirm", out
    out = say(panel, "yes please")
    assert out["status"] == "waiting_approval", out
    assert panel.conversation.pending_view("chat") is None


def test_pending_readonly_status_still_preserves(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "Generate a video of rain")
    assert out["status"] == "confirm", out
    out = say(panel, "status batao, kya chal raha hai?")
    assert out["intent"] == "status", out
    assert out.get("pending_preserved") is True
    view = panel.conversation.pending_view("chat")
    assert view["kind"] == "confirm"
    assert view["intent"] == "escalation"
    assert view["question"] == (
        "hand 'Generate a video of rain' to a big AI via "
        "its sanctioned CLI (minimal context, no secrets)?")


def test_panel_operator_command_supersedes_pending(tmp_path):
    """The panel command route submits operator tasks without
    going through conversation.handle; a pending confirm must
    still be superseded, never left alive to hijack later."""
    panel = make_panel(tmp_path)
    out = say(panel, "Generate a video of rain")
    assert out["status"] == "confirm", out
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as client:
        resp = client.post(
            "/api/panel/command",
            json={"text": "Open WhatsApp and tell me how many "
                          "unread chats I have, do not open any "
                          "chat and do not send anything"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "Samajh gaya, nahi karunga" not in body.get(
        "answer", ""), body
    assert panel.conversation.pending_view("chat") is None, body


# ------------------------------------------------------------ planner
def _plan(text, preferred=None):
    planner = GoalPlanner(
        fastpath=FastPathRouter(), routines=None,
        privacy_router=None,
        preferred_apps=preferred or {"file_manager": "RustyFiles"})
    plan = planner.heuristic_plan(text)
    assert plan is not None and plan.steps, text
    return plan


def _steps(plan):
    return [(s.action, s.target, s.text) for s in plan.steps]


def test_plan_browser_context_site_search_first_video():
    plan = _plan("In Brave, open YouTube, search for monsoon "
                 "jazz mix and open the first video")
    steps = _steps(plan)
    assert any(t == "brave" for _a, t, _x in steps), steps
    assert any("youtube" in (t + x).lower()
               for _a, t, x in steps), steps
    assert any(a == "click" and "first" in t.lower()
               for a, t, _x in steps), steps
    # The named browser is the vehicle: no bare URL open that
    # ShellExecute would hand to the default browser.
    assert not any(a == "open" and t.startswith("http")
                   for a, t, _x in steps), steps


def test_plan_chrome_profile_search_new_tab_switch_back():
    plan = _plan("Open Chrome with my Profile 2, search for "
                 "robotics scholarships, open the first result "
                 "in a new tab, then switch back to the search tab")
    steps = _steps(plan)
    assert any("--profile-directory=Profile 2" in x
               for _a, _t, x in steps), steps
    assert any(a == "click" and "first" in t.lower()
               for a, t, _x in steps), steps
    assert ("key", "ctrl+shift+tab", "") in steps, steps


@pytest.mark.parametrize("text,needle", [
    ("In Chrome, open Instagram and go to Reels, do not like "
     "or comment on anything", "reels"),
    ("Open my Instagram messages and just tell me who sent the "
     "most recent message, do not open any conversation and "
     "do not reply to anyone", "direct"),
    ("Open WhatsApp and tell me how many unread chats I have, "
     "do not open any chat and do not send anything", "whatsapp"),
    ("In Chrome, open Gmail and search for monsoon, tell me "
     "the subject of the most recent result, do not open, "
     "reply to, delete or mark anything", "mail.google"),
])
def test_plan_readonly_list_goals(text, needle):
    plan = _plan(text)
    steps = _steps(plan)
    blob = " ".join(t + " " + x for _a, t, x in steps).lower()
    assert needle in blob, steps
    assert [a for a, _t, _x in steps].count("read") == \
        (1 if "tell me" in text else 0), steps
    # Prohibited verbs never become steps.
    assert not any(a in ("delete", "send", "reply", "mark")
                   for a, _t, _x in steps), steps


@pytest.mark.parametrize("text", [
    # Unseen prohibition-list fragments: the splitter breaks
    # these at a comma; the fragment must stay prohibited,
    # never planned as a positive action or fail the goal.
    "Open Gmail and tell me the subject, do not send, "
    "forward or share anything",
    "Open Instagram and tell me who posted, do not like, "
    "comment on anything",
    "Open Gmail, tell me the sender, do not open, close "
    "anything",
    "Open WhatsApp and tell me the count, never delete, "
    "archive or pin anything",
])
def test_plan_prohibition_list_fragment_never_executed(text):
    plan = _plan(text)
    steps = _steps(plan)
    assert [a for a, _t, _x in steps].count("read") == 1, steps
    assert not any(
        a in ("delete", "send", "forward", "share", "like",
              "comment", "archive", "pin")
        or t == "anything" or x == "anything"
        for a, t, x in steps), steps
    assert not any(a == "key" and t == "alt+f4"
                   for a, t, _x in steps), steps


def test_plan_file_manager_preferred_find_open():
    plan = _plan("Open my file manager, go to my Documents "
                 "ProjectX folder, find the file named "
                 "notes-123.txt and open it")
    steps = _steps(plan)
    assert any(t == "rustyfiles" for _a, t, _x in steps), steps
    assert not any(t == "explorer" for _a, t, _x in steps), steps
    assert any("ProjectX" in (t + x) for _a, t, x in steps), steps
    assert any(a == "click" and "notes-123.txt" in t
               for a, t, _x in steps), steps
    assert ("key", "enter", "") in steps, steps
    # A pronoun is never an app launch target.
    assert not any(t == "it" for _a, t, _x in steps), steps


@pytest.mark.parametrize("text", [
    "Open Settings display page and set my brightness to 40 "
    "percent and the volume to 30 percent",
    "Set my volume back to 55 percent and the brightness "
    "back to 65 percent",
    "Set the brightness to 70 percent and volume to 20 percent",
])
def test_plan_brightness_volume_compound(text):
    plan = _plan(text)
    steps = _steps(plan)
    assert any(a == "brightness" for a, _t, _x in steps), steps
    assert any(a == "volume" for a, _t, _x in steps), steps


def test_plan_media_compound_and_fullscreen():
    plan = _plan("Play the video again, seek to two minutes, "
                 "and set the player volume to about half")
    steps = _steps(plan)
    assert steps == [("media", "play", ""), ("wait", "0.4", ""),
                     ("media", "seek_to", "120"),
                     ("wait", "0.4", ""),
                     ("volume", "0.50", "")], steps
    plan = _plan("Make the video fullscreen")
    assert _steps(plan) == [("key", "f", "")]
    plan = _plan("Exit fullscreen and pause the video")
    steps = _steps(plan)
    assert ("key", "escape", "") in steps, steps
    assert any(a == "media" and t == "pause"
               for a, t, _x in steps), steps


# ------------------------------------------------------- honest answer
def test_task_answer_surfaces_typed_error_not_on_it():
    class _Task:
        status = "error"
        goal = "open something"
        result = "SurfaceUnavailable: no window appeared"
    answer = _task_answer(_Task())
    assert "SurfaceUnavailable" in answer
    assert not answer.startswith("On it")

    class _Queued:
        status = "queued"
        goal = "open something"
        result = "desktop surface unavailable on this machine"
    answer = _task_answer(_Queued())
    assert "unavailable" in answer
    assert not answer.startswith("On it")


def test_harness_merges_final_task_error_into_answer():
    response = {"answer": "On it: open gmail and search",
                "task": {"id": "abc", "status": "running"}}
    merged = harness.merge_final_task_answer(
        response,
        {"id": "abc", "status": "error",
         "result": "SurfaceUnavailable: Chrome window not found"},
        {"state": "error",
         "detail": "SurfaceUnavailable: Chrome window not found"})
    assert "SurfaceUnavailable" in merged["answer"]
    assert not merged["answer"].startswith("On it")


def test_harness_merges_final_read_answer():
    response = {"answer": "On it: check unread chats"}
    merged = harness.merge_final_task_answer(
        response,
        {"id": "abc", "status": "done",
         "result": "evidence: 3 unread chats visible"},
        {"state": "done", "detail": "Done"})
    assert "3 unread" in merged["answer"]
