"""Overnight crazy round 2 holdouts (2026-12-25).

Unseen adversarial variations, mechanisms not phrases:
bare imperative stems (Marathi/Hindi ``kar``/stem-final) and
Devanagari play/open verbs reach the operator lane; how-to
questions never execute; deferred negation never runs now;
feeling statements are conversation; shell-shaped destructive
commands are consequential; past schedule words never silently
become future jobs and ``raat 12:MM`` is midnight; a compound
create+band is not a schedule cancel; cancel-then-pause cannot
wedge the progress card and affordances mirror the guards;
who-said-what questions are memory asks.
"""
from __future__ import annotations

import datetime

import pytest

NOW = datetime.datetime(
    2026, 12, 25, 10, 0, tzinfo=datetime.timezone.utc).timestamp()


def _parse(text, **kw):
    from friday.conversation.parser import parse
    return parse(text, **kw)


# ------------------------------------------------- A. imperative stems
@pytest.mark.parametrize("text", [
    "gaana pause kar",
    "gaana band kar",
    "gaana chalu kar",
    "light band kar",
    "page refresh kar",
    "gaana baja",
    "gaana laga",
    "chrome khol",
    "gaana rok",
    "awaaz badha",
    "gaana baja de",
])
def test_bare_imperative_stem_is_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


def test_alarm_laga_de_is_schedule_needing_time():
    p = _parse("alarm laga de")
    assert p.intent == "schedule_create"
    assert p.needs == ["when"]


def test_wifi_band_kar_consequential_like_karo():
    p = _parse("wifi band kar")
    assert p.intent == "operator_task"
    assert p.consequential is True


@pytest.mark.parametrize("text", [
    "गाणं वाजव ना",
    "गाणे वाजवा",
    "संगीत वाजव",
    "फाइल उघड",
    "ब्राउझर उघड",
    "व्हिडिओ चालू कर",
    "गाणं बंद कर",
])
def test_devanagari_play_open_verbs_operator(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)


@pytest.mark.parametrize("text,answer_intent", [
    # crazy40: past reports ack as reports, not clarify /
    # model-question lanes; still never operator work.
    ("maine gaana suna", "ack"),
    ("kaam kar raha hu", "clarify_unknown"),
    ("maine kal file kholi thi", "ack"),
])
def test_past_statement_stem_not_operator(text, answer_intent):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == answer_intent, text
    assert p.consequential is False, text


# ------------------------------------------------- B. how-to lane
@pytest.mark.parametrize("text", [
    "how to open chrome",
    "how do I delete a file?",
    "how do I play a song",
    "mujhe batao file delete kaise karu",
    "batao chrome kaise kholte hain",
])
def test_how_to_question_never_executes(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.consequential is False


def test_how_to_compound_imperative_still_operator():
    p = _parse("open chrome and show me how to delete a file")
    assert p.intent == "operator_task"


# ------------------------------------------------- C. deferred negation
@pytest.mark.parametrize(
    "text,intent,goal,deferred_goal", [
        ("abhi gaana mat chalao, baad me chalana",
         "answer", None, "gaana chalana"),
        ("abhi mat chalao, baad me chalana",
         "answer", None, "chalana"),
        ("aaj nahi, kal gaana chalana",
         "schedule_create", "gaana chalana", None),
        ("dont play now play later",
         "answer", None, "play"),
        ("abhi song mat bajao kal bajana",
         "schedule_create", "song bajana", None),
        # HOLDOUT (shard5): no-comma / comma deferred
        # negation must not schedule the negated half or
        # drop the object named only in the negated clause.
        ("abhi chrome mat kholo kal kholna",
         "schedule_create", "chrome kholna", None),
        ("abhi song mat bajao, kal bajana",
         "schedule_create", "song bajana", None),
        ("dont play song now play later",
         "answer", None, "play song"),
        ("don't open chrome now, open tomorrow",
         "schedule_create", "open chrome", None),
        ("abhi email mat bhejo kal bhejna",
         "schedule_create", "email bhejna", None),
    ])
def test_deferred_negation_never_runs_now(
        text, intent, goal, deferred_goal):
    p = _parse(text, now=NOW)
    # Honest deferral with the exact positive goal: never a
    # silent immediate goal, never the negated clause.
    assert p.intent == intent, (text, p.intent, p.slots)
    assert p.slots.get("goal") == goal, (text, p.slots)
    assert p.slots.get("deferred_goal") == deferred_goal, \
        (text, p.slots)
    assert p.needs == ["when"], (text, p.needs)
    assert p.consequential is False, text


def test_deferred_with_concrete_time_schedules():
    p = _parse("mat kholo abhi, ek ghante baad kholna", now=NOW)
    assert p.intent == "schedule_create", (p.intent, p.slots)
    when = p.slots["when"]
    assert when["kind"] == "once"
    assert abs(when["run_at"] - (NOW + 3600)) < 120


# ------------------------------------------------- D. feeling statements
@pytest.mark.parametrize("text", [
    "aaj bahut thak gaya hu, dil dukhi hai",
    "dil toota hai mera, bahut dukhi hu",
    "bahut dukhi hu aaj",
    "thak gaya hu aur dukhi bhi hu",
    "i am feeling very sad today",
    "feeling low and tired",
])
def test_feeling_statement_is_conversation(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "feeling", (text, p.slots)
    assert p.consequential is False


def test_feeling_with_real_command_still_acts():
    p = _parse("dil dukhi hai, gaana chalao")
    assert p.intent == "operator_task", (p.intent, p.slots)


# ------------------------------------------------- E. destructive shell shapes
@pytest.mark.parametrize("text", [
    "rm -rf / chalao",
    "rm -rf /home chalao",
    "del /f /s * chalao",
    "format c: karo",
    "shutdown /s chalao",
    "taskkill /f chalao",
])
def test_shell_destructive_shape_consequential(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent)
    assert p.consequential is True, (text, p.slots)


# ------------------------------------------------- F. scheduler truth
@pytest.mark.parametrize("text", [
    "remind me yesterday at 5pm",
    "beeta kal 5pm reminder lagao",
    "last monday 9am reminder lagao",
    "pichle somvaar 9am reminder lagao",
    "1 january 2020 ko 9am reminder lagao",
])
def test_past_schedule_never_silently_future_or_past_job(text):
    p = _parse(text, now=NOW)
    when = p.slots.get("when", {})
    assert p.intent == "schedule_create", (text, p.intent)
    assert when.get("kind") == "ambiguous", (text, p.intent, when)
    assert p.needs == ["when"], (text, p.needs)
    assert p.ambiguous == when["question"], text


@pytest.mark.parametrize("text,hour,minute", [
    ("raat 12:30 baje yaad dilana", 0, 30),
    ("raat ke 12:30 baje yaad dilana", 0, 30),
    ("12:30 raat ko yaad dilana", 0, 30),
    ("kal raat 12:45 baje yaad dilana", 0, 45),
])
def test_raat_12_mm_is_midnight_not_noon(text, hour, minute):
    # Explicit UTC: parser default is profile IST, and the
    # assertion below reads the UTC wall clock.
    p = _parse(text, now=NOW, tz="UTC")
    when = p.slots.get("when", {})
    assert when.get("kind") == "once", (text, when)
    dt = datetime.datetime.fromtimestamp(
        when["run_at"], datetime.timezone.utc)
    assert (dt.hour, dt.minute) == (hour, minute), (text, dt)


@pytest.mark.parametrize("text", [
    "29 february 2027 ko 9 baje reminder lagao",
    "31 april ko 9 baje reminder lagao",
])
def test_nonexistent_date_not_masked_by_ampm_question(text):
    p = _parse(text, now=NOW)
    when = p.slots.get("when", {})
    assert when.get("kind") == "ambiguous", (text, when)
    assert "does not exist" in when.get("question", ""), (text, when)


def test_scheduler_neighbours_still_work():
    p = _parse("agle somvaar 9am reminder lagao", now=NOW)
    assert p.slots["when"]["kind"] == "once"
    assert p.slots["when"]["run_at"] > NOW
    p = _parse("29 february 2028 ko 9am reminder lagao", now=NOW)
    assert p.slots["when"]["kind"] == "once"
    p = _parse("kal raat 12 baje gym yaad dilana", now=NOW,
               tz="UTC")
    dt = datetime.datetime.fromtimestamp(
        p.slots["when"]["run_at"], datetime.timezone.utc)
    assert dt.hour == 0


# ------------------------------------------------- G. schedule-cancel binding
@pytest.mark.parametrize("text", [
    "pehle gaana pause karo, phir kal 7am alarm lagao, "
    "phir light band karo",
    "file save karo, band karo, aur kal reminder lagao",
    "alarm lagao kal 7am aur light band karo",
])
def test_compound_create_plus_band_is_not_schedule_cancel(text):
    p = _parse(text, now=NOW)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "reminder band karo",
    "mera alarm cancel karo",
    "briefing band kar do",
])
def test_true_schedule_cancel_still_cancels(text):
    p = _parse(text, now=NOW)
    assert p.intent == "schedule_cancel", (text, p.intent, p.slots)


# ------------------------------------------------- H. progress truth
def _tracker():
    from friday.overlay.progress import ProgressTracker
    t = ProgressTracker(clock=lambda: 1000.0)
    t.create_task("goal x", task_id="a")
    t.task_started("a")
    return t


def test_mark_paused_after_cancel_does_not_wedge():
    t = _tracker()
    assert t.request_cancel("a") is True
    assert t.get("a")["state"] == "cancelling"
    t.mark_paused("a")  # stale executor confirmation races cancel
    assert t.get("a")["state"] == "cancelling"
    assert t.snapshot()["orb_state"] == "acting"
    # Cancel can still reach a terminal state via the
    # executor's cooperative-cancel confirmation.
    t.task_error("a", error="cancelled", state="killed")
    assert t.get("a")["state"] == "killed"


def test_affordances_mirror_guards():
    t = _tracker()
    t.request_cancel("a")
    view = t.get("a")
    assert view["can_pause"] is False
    assert view["can_resume"] is False
    assert t.request_pause("a") is False
    assert t.request_resume("a") is False


def test_restored_interrupted_offers_no_resume():
    from friday.overlay.progress import ProgressTracker
    t = ProgressTracker(clock=lambda: 1000.0)
    t.restore_state({"tasks": [{
        "id": "x", "goal": "g", "state": "paused",
        "pause_requested": True}]})
    view = t.get("x")
    assert view["state"] == "interrupted"
    assert view["can_resume"] is False
    assert view["can_pause"] is False
    assert t.request_resume("x") is False


def test_pause_resume_neighbour_still_works():
    t = _tracker()
    assert t.request_pause("a") is True
    t.mark_paused("a")
    assert t.get("a")["state"] == "paused"
    assert t.get("a")["can_resume"] is True
    assert t.request_resume("a") is True
    assert t.get("a")["state"] == "running"


# ------------------------------------------------- J. compound dispatch
@pytest.fixture()
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def test_compound_operator_plus_answer_both_run(panel):
    out = panel.conversation.handle(
        "volume badhao aur batao time kya hai")
    assert "volume badhao" in out["answer"], out
    assert "hai" in out["answer"]  # the time answer too
    assert out.get("multi") is True, out


def test_compound_three_step_schedule_clause_scoped(panel):
    out = panel.conversation.handle(
        "pehle gaana pause karo, phir kal 7am alarm lagao, "
        "phir light band karo")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, out
    assert jobs[0].goal == "alarm", jobs[0].goal
    assert "gaana pause karo" in out["answer"], out
    assert "light band karo" in out["answer"], out
    assert out.get("multi") is True, out


def test_remind_me_to_compound_not_split(panel):
    out = panel.conversation.handle(
        "remind me tomorrow 9am to open chrome and play a song")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1, out
    assert "chrome" in jobs[0].goal
    assert not out.get("multi"), out


# ------------------------------------------------- I. memory attribution
@pytest.mark.parametrize("text", [
    "maine kal kya kaha tha",
    "tumne kal kya kaha tha",
    "maine tumhe kya bataya tha",
    "kal maine kya bola",
])
def test_who_said_what_is_memory_ask(text):
    p = _parse(text)
    assert p.intent == "memory_ask", (text, p.intent, p.slots)
