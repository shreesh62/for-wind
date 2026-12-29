"""Overnight crazy round 5 holdouts (2026-12-25).

Fresh unseen: Hinglish/Marathi compound/deferred/negation/
prohibition lists, scheduler recurring/tz/weekday, memory
forget/attribution compounds, panel races, provider failover
cooldown, repair rollback proof, browser/dialog/media exact
planner shapes. Mechanisms, not phrases. Fakes only.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
# Friday 2026-12-25 10:00 IST.
NOW = datetime.datetime(2026, 12, 25, 10, 0, tzinfo=IST).timestamp()


def _parse(text, **kw):
    from friday.conversation.parser import parse
    kw.setdefault("now", NOW)
    kw.setdefault("tz", "Asia/Kolkata")
    return parse(text, **kw)


def _when(text):
    from friday.conversation.parser import parse_when
    return parse_when(text, now=NOW, tz="Asia/Kolkata")


def _ist(ts):
    return datetime.datetime.fromtimestamp(ts, IST)


# ------------- A. Hinglish/Marathi compound / prohibition lists
@pytest.mark.parametrize("text,goal_word,constraint_word", [
    ("spotify kholo pan chrome nako", "spotify", "chrome"),
    ("mummy ko call karo pan papa ko nako", "mummy", "papa"),
    ("song chalao pan volume vadhavu nako", "song", "volume"),
    ("resume karo pan restart nako", "resume", "restart"),
    ("brightness vadhav, volume nako", "brightness", "volume"),
    ("gaana bajao lekin volume mat badhao", "gaana", "volume"),
    ("next song chalao pan shuffle nako", "next", "shuffle"),
    ("pehla result padho, share mat karo", "padho", "share"),
])
def test_marathi_pan_and_verb_prohibition_scopes(
        text, goal_word, constraint_word):
    p = _parse(text)
    if text.startswith("resume"):
        # Resume lane with the prohibition kept as constraint
        # is the exact end state, not a generic operator goal.
        assert p.intent == "resume", (text, p.intent, p.slots)
        assert any(constraint_word in c
                   for c in p.slots.get("constraints", [])), \
            (text, p.slots)
        return
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert goal_word in p.slots.get("goal", ""), (text, p.slots)
    assert constraint_word not in p.slots.get("goal", ""), \
        (text, p.slots)
    assert any(constraint_word in c
               for c in p.slots.get("constraints", [])), \
        (text, p.slots)


@pytest.mark.parametrize("text,goal_words,constraints", [
    ("gmail kholo, mail padho, reply mat karo, "
     "delete bhi mat karo",
     ("gmail", "padho"), ("reply", "delete")),
    ("file open karo lekin edit mat karo, share bhi mat karo",
     ("file", "open"), ("edit", "share")),
    ("notepad kholo, hello likho, save mat karo, "
     "share bhi mat karo",
     ("notepad", "likho"), ("save", "share")),
])
def test_prohibition_list_keeps_every_positive_clause(
        text, goal_words, constraints):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    goal = p.slots.get("goal", "")
    for word in goal_words:
        assert word in goal, (text, p.slots)
    joined = " ".join(p.slots.get("constraints", []))
    for word in constraints:
        assert word in joined, (text, p.slots)
        assert word not in goal, (text, p.slots)


@pytest.mark.parametrize("text", ["thambav", "thamba"])
def test_marathi_pause_verb_is_pause(text):
    p = _parse(text)
    assert p.intent == "pause", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", ["song thambav", "gaana thambav"])
def test_marathi_media_pause_is_operator_not_global(text):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert "thambav" in p.slots.get("goal", ""), p.slots


@pytest.mark.parametrize("text", [
    "thamba, cancel karu nako",
    "thambav, cancel karu nako",
    "ruko, cancel mat karo",
])
def test_pause_with_no_cancel_is_pause_not_noop(text):
    p = _parse(text)
    assert p.intent == "pause", (text, p.intent, p.slots)


def test_pause_neighbours_still_retract_and_cancel():
    assert _parse("chrome kholo, chrome mat kholo").intent == \
        "answer"
    assert _parse("cancel karo").intent in (
        "cancel", "answer", "operator_task")


# ------------- B. scheduler recurring / tz / weekday / deferred
@pytest.mark.parametrize("text,day", [
    ("next friday 5pm remind me to call mom", 1),   # Jan 1
    ("agle shukravar shaam 5 baje reminder lagao", 1),
    ("this friday 5pm remind me to call mom", 25),
])
def test_next_weekday_on_that_weekday_is_next_week(text, day):
    p = _parse(text)
    when = p.slots.get("when", {})
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert when.get("kind") == "once", (text, when)
    got = _ist(when["run_at"])
    assert (got.day, got.hour) == (day, 17), (text, got)
    assert "next" not in p.slots.get("goal", ""), p.slots
    assert "agle" not in p.slots.get("goal", ""), p.slots
    assert "this" not in p.slots.get("goal", ""), p.slots


@pytest.mark.parametrize("text,days", [
    ("mon wed fri subah 7 baje gym reminder lagao", [0, 2, 4]),
    ("somvar budhvar shukravar sakali 7 vajta reminder lav",
     [0, 2, 4]),
    ("tue thu 6am reminder lagao gym", [1, 3]),
    ("weekend pe subah 10 baje reminder lagao, "
     "weekdays pe nahi", [5, 6]),
    ("weekdays pe subah 7 baje alarm lagao, weekend pe nahi",
     [0, 1, 2, 3, 4]),
])
def test_weekday_list_and_negated_set_not_inverted(text, days):
    p = _parse(text)
    when = p.slots.get("when", {})
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert when.get("kind") == "weekly", (text, when)
    assert when.get("weekdays") == days, (text, when)


@pytest.mark.parametrize("text,kind,time_hm", [
    ("har mahine ki 31 tarikh ko subah 9 rent reminder lagao",
     "monthly", "09:00"),
    ("darroj ratri 10 reminder lav", "daily", "22:00"),
    ("har shukravar shaam 5 reminder lagao", "weekly", "17:00"),
    ("udya sakali 9 reminder lav", "once", None),
])
def test_daypart_bare_hour_is_a_clock(text, kind, time_hm):
    when = _when(text)
    assert when.get("kind") == kind, (text, when)
    if time_hm:
        assert when.get("daily_time") == time_hm, (text, when)
    else:
        got = _ist(when["run_at"])
        assert (got.day, got.hour) == (26, 9), (text, got)


def test_daypart_bare_hour_not_in_goal():
    for text in ("sat sun subah 9 reminder lagao gym",
                 "har mahine ki 5 tarikh shaam 6 reminder lagao"):
        p = _parse(text)
        goal = p.slots.get("goal", "")
        assert not goal[:1].isdigit(), (text, p.slots)


def test_city_timezone_is_not_silently_profile_zone():
    p = _parse("har roz 9am London time reminder lagao")
    when = p.slots.get("when", {})
    assert when.get("kind") == "daily", when
    assert when.get("tz_name") == "Europe/London", when
    assert "london" not in p.slots.get("goal", "").lower(), p.slots
    p = _parse("daily 9am UTC reminder lagao")
    assert p.slots["when"].get("tz_name") == "UTC"


@pytest.mark.parametrize("text,seconds,goal_word", [
    ("aadhe ghante baad chrome kholo", 1800, "chrome"),
    ("in 90 minutes open chrome", 5400, "chrome"),
    ("don taasani reminder lav", 7200, "reminder"),
    ("2 ghante baad spotify kholo", 7200, "spotify"),
])
def test_deferred_action_schedules_never_runs_now(
        text, seconds, goal_word):
    p = _parse(text)
    when = p.slots.get("when", {})
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert when.get("kind") == "once", (text, when)
    assert when["run_at"] == NOW + seconds, (text, when)
    assert goal_word in p.slots.get("goal", ""), p.slots


def test_ambiguous_hour_keeps_recurrence_context():
    when = _when("every friday at 5 remind me")
    assert when.get("kind") == "ambiguous", when
    assert when.get("weekday") == 4, when
    when = _when("har mahine ki 31 tarikh ko 9 rent reminder")
    assert when.get("kind") == "ambiguous", when
    assert when.get("month_day") == 31, when


# ------------- C. memory forget / attribution compounds
class _Memory:
    def __init__(self, facts):
        self.facts = [{"id": str(i), "kind": "fact", "text": t}
                      for i, t in enumerate(facts)]
        self.added = []

    def search(self, query, limit=20):
        toks = query.lower().split()
        return [f for f in self.facts
                if any(t in f["text"].lower() for t in toks)]

    def list_items(self, kind, limit=10000):
        return list(self.facts) if kind == "fact" else []

    def add_fact(self, text, source="user"):
        self.added.append(text)
        self.facts.append({"id": f"n{len(self.facts)}",
                           "kind": "fact", "text": text})
        return "ref"

    def add_event(self, *a, **k):
        return "ref"

    def delete(self, kind, item_id):
        before = len(self.facts)
        self.facts = [f for f in self.facts
                      if f["id"] != item_id]
        return len(self.facts) != before


def _engine(tmp_path, facts=()):
    from friday.conversation.engine import ConversationEngine
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless",
                      language="hinglish")
    memory = _Memory(list(facts))
    brain = SimpleNamespace(
        remember=lambda *a, **k: {"stored": True},
        forget=lambda *a, **k: {"deleted": 0})
    panel = SimpleNamespace(
        profile=profile, gate=ProfileGate(profile), operator=None,
        kill=SimpleNamespace(tripped=False), paused=False,
        profile_dir=tmp_path, surface_status="attached",
        memory=memory, memory_brain=brain)
    engine = ConversationEngine(panel, clock=lambda: NOW)
    return engine, memory


@pytest.mark.parametrize("text", [
    "mera naam yaad rakho, address bhool jao",
    "forget my address but remember my name",
    "maza address visrun ja, nav lakshat thev",
    "remember my name is Test, forget my old name",
    "mom ne jo kaha woh bhool jao, "
    "maine jo kaha woh yaad rakho",
])
def test_forget_and_remember_compound_dispatches_both(
        tmp_path, text):
    engine, memory = _engine(
        tmp_path, facts=["my address is Thane",
                         "my old name is Old",
                         "mom ne jo kaha woh baat"])
    out = engine.handle(text)
    if "but remember" in text:
        # Retention scope (crazy359 adjudication, run7
        # cluster B): "remember my name" beside a forget
        # names kept scope, not a new fact; storing the
        # bare scope was junk beside the retained fact.
        # Both halves dispatch: forget confirm names the
        # kept scope and nothing junk is stored.
        assert not memory.added, (text, memory.added)
        assert "remember my name" in \
            out.get("answer", "").lower(), (text, out)
        assert out.get("status") == "confirm", (text, out)
        return
    # Remember half stored cleanly (no forget clause inside it);
    # forget half reached its confirm/idle lane, never dropped.
    assert memory.added, (text, out)
    stored = " ".join(memory.added).lower()
    assert "bhool" not in stored and "forget" not in stored, \
        (text, memory.added)
    assert "visrun" not in stored, (text, memory.added)
    answer = out.get("answer", "").lower()
    assert ("forget" in answer or "hata" in answer
            or "delete" in answer or "mila nahi" in answer
            or out.get("status") in ("confirm", "clarify")), \
        (text, out)


def test_marathi_forget_spelling_variant():
    p = _parse("maza address visrun ja")
    assert p.intent == "memory_forget", (p.intent, p.slots)
    assert "address" in p.slots.get("query", ""), p.slots


def test_ambiguous_answer_keeps_weekly_recurrence(tmp_path):
    engine, _memory = _engine(tmp_path)
    jobs = []

    class _Sched:
        timezone_name = "Asia/Kolkata"

        def create(self, job):
            job.next_run = NOW + 86400
            jobs.append(job)
            return job

        def list(self, include_done=False):
            return list(jobs)

    engine.panel.scheduler = _Sched()
    out = engine.handle("every friday at 5 remind me to gym")
    assert out.get("status") == "clarify", out
    out = engine.handle("pm")
    assert jobs, out
    assert jobs[0].kind == "weekly", jobs[0].__dict__
    assert jobs[0].weekday == 4, jobs[0].__dict__
    assert jobs[0].daily_time == "17:00", jobs[0].__dict__


# ------------- D. panel races
def _tracker():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker(clock=lambda: 1000.0)
    tracker.create_task("goal", task_id="a")
    tracker.task_started("a")
    return tracker


def test_cancel_while_running_then_done_terminalises_killed():
    tracker = _tracker()
    assert tracker.request_cancel("a") is True
    tracker.task_done("a", detail="finished step")
    view = tracker.get("a")
    assert view["state"] == "killed", view
    assert view["finished_at"] is not None, view


def test_step_started_after_cancel_never_starts_next_step():
    tracker = _tracker()
    tracker.plan_ready("a", [{"action": "click", "target": "x"},
                             {"action": "click", "target": "y"}])
    tracker.step_started("a", 0)
    tracker.request_cancel("a")
    tracker.step_done("a", 0)
    tracker.step_started("a", 1)
    view = tracker.get("a")
    assert view["steps"][1]["status"] == "pending", view
    assert view["current_step"] is None or \
        view["current_step"]["index"] == 0, view


def test_done_neighbour_and_pause_gate_still_hold():
    tracker = _tracker()
    tracker.task_done("a", detail="ok")
    assert tracker.get("a")["state"] == "done"
    tracker = _tracker()
    tracker.request_pause("a")
    tracker.mark_paused("a")
    tracker.task_done("a")
    assert tracker.get("a")["state"] == "paused"


# ------------- E. provider failover / cooldown
@pytest.mark.parametrize("kind,retry", [
    ("retired", None), ("key_invalid", None),
    ("rate_limited", 600), ("not_served", None),
])
def test_stale_success_never_resurrects_disabled_route(
        kind, retry):
    from friday.router.quota import Breaker
    breaker = Breaker()
    breaker.on_failure(kind, retry_after_s=retry, now=1000.0)
    assert breaker.allows(1100.0)[0] is False
    breaker.on_success()  # in-flight success from before disable
    assert breaker.allows(1100.0)[0] is False, (
        kind, breaker.state, breaker.disabled_reason)


def test_probe_success_after_cooldown_still_closes():
    from friday.router.quota import Breaker
    breaker = Breaker()
    breaker.on_failure("rate_limited", retry_after_s=60,
                       now=1000.0)
    assert breaker.allows(1061.0)[0] is True
    breaker.on_success()
    assert breaker.allows(1062.0) == (True, "closed")


# ------------- F. repair rollback proof
def _repair(tmp_path, mutate_manifest):
    from friday.repair.core import PatchProposal, RepairPipeline
    source = tmp_path / "src"
    source.mkdir()
    (source / "mod.py").write_text("VALUE = 1\n", encoding="utf-8")
    (source / "other.py").write_text("OTHER = 1\n",
                                     encoding="utf-8")

    def runner(cwd, targets):
        from friday.repair.core import TestResult
        # Corrupt the rollback proof during the test window.
        snaps = list((tmp_path / "work" / "snapshots").iterdir())
        manifest = snaps[0] / "manifest.json"
        mutate_manifest(manifest)
        return TestResult(passed=1, failed=0, timed_out=False,
                          output="ok")

    pipe = RepairPipeline(
        source, tmp_path / "work",
        golden_tests=["tests/test_mod.py"], test_runner=runner)
    outcome = pipe.repair(
        "boom", PatchProposal(
            {"mod.py": "VALUE = 2\n"}, "fix", "test"))
    return source, outcome


def test_corrupt_manifest_refuses_promote(tmp_path):
    source, outcome = _repair(
        tmp_path,
        lambda m: m.write_text("{corrupt", encoding="utf-8"))
    assert outcome.status != "promoted", outcome
    assert (source / "mod.py").read_text(
        encoding="utf-8") == "VALUE = 1\n"


def test_manifest_missing_patched_file_refuses_promote(tmp_path):
    def drop(manifest):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data.pop("mod.py", None)
        data["other.py"] = {
            "sha256": hashlib.sha256(
                b"OTHER = 1\n").hexdigest(),
            "existed": True}
        manifest.write_text(json.dumps(data), encoding="utf-8")

    source, outcome = _repair(tmp_path, drop)
    assert outcome.status != "promoted", outcome
    assert (source / "mod.py").read_text(
        encoding="utf-8") == "VALUE = 1\n"


def test_intact_manifest_still_promotes_and_rolls_back(tmp_path):
    source, outcome = _repair(tmp_path, lambda m: None)
    assert outcome.status == "promoted", outcome
    assert (source / "mod.py").read_text(
        encoding="utf-8") == "VALUE = 2\n"


# ------------- G. browser / media exact planner shapes
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return plan, [(s.capability, s.target) for s in plan.steps]


def test_search_do_not_open_result_never_extracts():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("Search cats but do not open any result")
    assert any(c is ToolCapability.SEARCH_WEB for c, _ in caps), caps
    assert not any(c is ToolCapability.EXTRACT_WEB_CONTENT
                   for c, _ in caps), caps
    assert not any(c is ToolCapability.NAVIGATE_URL
                   for c, _ in caps), caps


def test_search_and_summarise_neighbour_still_extracts():
    from friday.tools.registry import ToolCapability
    _plan, caps = _caps("Search cats and summarise results")
    assert any(c is ToolCapability.EXTRACT_WEB_CONTENT
               for c, _ in caps), caps


def test_download_file_is_download_not_generate():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps("Download report.pdf but do not email it")
    assert any(c is ToolCapability.DOWNLOAD_FILE
               for c, _ in caps), caps
    assert not any(c is ToolCapability.GENERATE_TEXT
                   for c, _ in caps), caps
    assert not any(c is ToolCapability.SEND_EMAIL
                   or c is ToolCapability.SEND_MESSAGE
                   for c, _ in caps), caps


def test_open_gmail_read_mail_target_is_not_whole_sentence():
    from friday.tools.registry import ToolCapability
    plan, caps = _caps(
        "Open Gmail, read latest mail, do not reply or delete")
    for cap, target in caps:
        if cap is ToolCapability.NAVIGATE_URL:
            assert "do not" not in target.lower(), caps
            assert "delete" not in target.lower(), caps
    assert any(c in (ToolCapability.OPERATE_WEBSITE,
                     ToolCapability.EXTRACT_WEB_CONTENT,
                     ToolCapability.NAVIGATE_URL)
               for c, _ in caps), caps
    # Reading mail is uncovered by a bare navigate: either an
    # operate/extract step exists or the plan says incomplete.
    assert plan.incomplete or any(
        c in (ToolCapability.OPERATE_WEBSITE,
              ToolCapability.EXTRACT_WEB_CONTENT)
        for c, _ in caps), caps


@pytest.mark.parametrize("goal", [
    "Play Yellow by Coldplay exactly, not cover",
    "Skip this song but do not pause",
    "Repeat this song, do not go to next",
])
def test_media_exact_uncovered_is_incomplete_not_fake(goal):
    plan, caps = _caps(goal)
    assert plan.incomplete is True, (goal, caps)
