"""Overnight crazy round 3 holdouts (2026-12-25).

Unseen areas, mechanisms not phrases: scoped negation where
the same auxiliary/verb repeats across clauses; deferred
negation in English word orders; recurring weekday-sets and
explicit timezones; scoped forget (``everything about X`` is
not everything); third-person memory attribution; parked
panel states sticky against stale executor events; browser
dialog traps (save+delete, form submit, cookie legitimate
interest, leave-vs-navigate); provider quota/auth cooldowns
and request-shape 400s; repair rollback preflight/mode/
newer-edit protection; corrupt collision-profile quarantine;
exact media seek/volume/count plans.
"""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import json
import os
import stat

import pytest

NOW = datetime.datetime(
    2026, 12, 25, 10, 0, tzinfo=datetime.timezone.utc).timestamp()


def _parse(text, **kw):
    from friday.conversation.parser import parse
    return parse(text, **kw)


# ------------------------------------------ A. scoped negation
@pytest.mark.parametrize("text,goal_word,constraint_word", [
    ("brightness badhao, volume mat badhao",
     "brightness", "volume"),
    ("brightness badhao lekin volume mat badhao",
     "brightness", "volume"),
    ("wifi on karo, bluetooth mat on karo", "wifi", "bluetooth"),
    ("file rename karo, delete mat karo", "rename", "delete"),
    ("delete mat karo, rename karo", "rename", "delete"),
    ("next song mat chalao, yahi gaana repeat karo",
     "repeat", "next"),
    ("terminal me ls chalao, file delete mat karo",
     "ls", "delete"),
    ("settings kholo, wifi band mat karo", "settings", "wifi"),
])
def test_scoped_negation_repeated_verb_or_auxiliary(
        text, goal_word, constraint_word):
    p = _parse(text)
    assert p.intent == "operator_task", (text, p.intent, p.slots)
    assert goal_word in p.slots.get("goal", ""), (text, p.slots)
    assert constraint_word not in p.slots.get("goal", ""), \
        (text, p.slots)
    assert any(constraint_word in c
               for c in p.slots.get("constraints", [])), \
        (text, p.slots)


@pytest.mark.parametrize("text", [
    "chrome kholo, chrome mat kholo",
    "gaana chalao, mat chalao",
    "file delete karo, delete mat karo",
    "email bhejo, mat bhejo",
])
def test_same_verb_same_object_still_retracts(text):
    p = _parse(text)
    assert p.intent == "answer", (text, p.intent, p.slots)
    assert p.slots.get("answer_intent") == "negated_noop"


# ------------------------------------------ B. deferred negation
@pytest.mark.parametrize("text,goal_word", [
    ("delete the file tomorrow, not now", "delete"),
    ("play the song tomorrow, not today", "play"),
    ("tomorrow delete file, not today", "delete"),
    ("don't delete now, delete tomorrow", "delete"),
    ("open settings tomorrow, not now", "settings"),
    ("kal file delete karna, aaj nahi", "delete"),
])
def test_deferred_negation_english_orders(text, goal_word):
    p = _parse(text, now=NOW)
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert goal_word in p.slots.get("goal", ""), (text, p.slots)
    assert "not now" not in p.slots.get("goal", "")
    assert "not today" not in p.slots.get("goal", "")


def test_deferred_later_goal_is_the_action():
    p = _parse("don't open terminal now, open it later", now=NOW)
    assert p.intent != "operator_task"
    goal = p.slots.get("goal") or p.slots.get("deferred_goal", "")
    assert "open" in goal and "not now" not in goal, p.slots


# ------------------------------------------ C. scheduler sets/tz
@pytest.mark.parametrize("text,days", [
    ("weekdays 8am reminder lagao gym", [0, 1, 2, 3, 4]),
    ("every weekday 8am reminder lagao gym", [0, 1, 2, 3, 4]),
    ("monday to friday 8am reminder lagao gym", [0, 1, 2, 3, 4]),
    ("har weekend 10am reminder lagao gym", [5, 6]),
    ("every weekend 10am remind me to gym", [5, 6]),
    ("weekends par 10am reminder lagao gym", [5, 6]),
    ("har saturday aur sunday 10am reminder lagao gym", [5, 6]),
    ("har somvaar aur budhvaar 9am reminder lagao gym", [0, 2]),
])
def test_weekday_set_recurrence_not_one_shot(text, days):
    p = _parse(text, now=NOW, tz="Asia/Kolkata")
    when = p.slots.get("when", {})
    assert p.intent == "schedule_create", (text, p.intent, p.slots)
    assert when.get("kind") == "weekly", (text, when)
    assert when.get("weekdays") == days, (text, when)
    assert "gym" in p.slots.get("goal", ""), (text, p.slots)


def test_this_weekend_is_one_shot_saturday():
    # NOW is Thursday 2026-12-25 (IST evening); this weekend
    # is the coming Saturday, once -- not every weekend.
    p = _parse("this weekend 10am reminder lagao gym",
               now=NOW, tz="Asia/Kolkata")
    when = p.slots.get("when", {})
    assert when.get("kind") == "once", when
    dt = datetime.datetime.fromtimestamp(
        when["run_at"], datetime.timezone.utc)
    assert dt.weekday() == 5, dt


def test_monthly_ordinal_day():
    p = _parse("monthly 1st 9am reminder lagao rent",
               now=NOW, tz="Asia/Kolkata")
    when = p.slots.get("when", {})
    assert when.get("kind") == "monthly", when
    assert when.get("month_day") == 1, when


def test_every_day_at_alarm_is_schedule():
    p = _parse("every day at 7am alarm", now=NOW,
               tz="Asia/Kolkata")
    assert p.intent == "schedule_create", (p.intent, p.slots)
    assert p.slots["when"] == {"kind": "daily",
                               "daily_time": "07:00"}


@pytest.mark.parametrize("text,utc_hour", [
    ("tomorrow 9am UTC remind me to gym", 9),
    ("tomorrow 9am IST remind me to gym", 3),   # 03:30 UTC
    ("tomorrow 9am PST remind me to gym", 17),
    ("tomorrow 9am America/New_York remind me to gym", 14),
])
def test_explicit_timezone_once(text, utc_hour):
    p = _parse(text, now=NOW, tz="Asia/Kolkata")
    when = p.slots.get("when", {})
    assert when.get("kind") == "once", (text, when)
    dt = datetime.datetime.fromtimestamp(
        when["run_at"], datetime.timezone.utc)
    assert dt.hour == utc_hour, (text, dt)
    assert "gym" in p.slots.get("goal", ""), (text, p.slots)
    for token in ("UTC", "IST", "PST", "America/New_York"):
        assert token not in p.slots.get("goal", ""), (text, p.slots)


def test_explicit_timezone_recurring_carries_tz():
    p = _parse("every day 9am UTC reminder lagao gym",
               now=NOW, tz="Asia/Kolkata")
    when = p.slots.get("when", {})
    assert when.get("kind") == "daily", when
    assert when.get("daily_time") == "09:00", when
    assert when.get("tz_name") == "UTC", when
    assert "UTC" not in p.slots.get("goal", ""), p.slots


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


def test_panel_weekdays_create_five_weekly_jobs(panel):
    out = panel.conversation.handle(
        "weekdays 8am reminder lagao gym")
    jobs = panel.scheduler.list()
    assert sorted(j.weekday for j in jobs) == [0, 1, 2, 3, 4], out
    assert all(j.kind == "weekly" and j.daily_time == "08:00"
               for j in jobs), out


def test_panel_weekend_creates_two_weekly_jobs(panel):
    out = panel.conversation.handle(
        "har weekend 10am reminder lagao gym")
    jobs = panel.scheduler.list()
    assert sorted(j.weekday for j in jobs) == [5, 6], out


def test_scheduler_job_tz_persists_and_advances(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile

    gate = ProfileGate(Profile(user_name="T",
                               autonomy_preset="limitless"))
    sched = Scheduler(tmp_path, gate, clock=lambda: NOW)
    sched.timezone_name = "Asia/Kolkata"
    job = sched.create(Job(
        goal="gym", kind="daily", daily_time="09:00",
        toggle="proactive_scheduled", tz_name="UTC"))
    dt = datetime.datetime.fromtimestamp(
        job.next_run, datetime.timezone.utc)
    assert (dt.hour, dt.minute) == (9, 0), dt
    sched.close()
    sched2 = Scheduler(tmp_path, gate, clock=lambda: NOW)
    sched2.timezone_name = "Asia/Kolkata"
    loaded = sched2.get(job.id)
    assert loaded.tz_name == "UTC"
    # Advancing keeps the job's own timezone, not the profile's.
    assert sched2._advance(loaded, job.next_run, "done")
    dt2 = datetime.datetime.fromtimestamp(
        loaded.next_run, datetime.timezone.utc)
    assert (dt2.hour, dt2.minute) == (9, 0), dt2
    sched2.close()


# ------------------------------------------ D. memory scope/people
@pytest.mark.parametrize("text", [
    "forget everything about unnati",
    "unnati ke baare me sab bhool jao",
    "forget all my passwords",
    "sab passwords bhool jao",
    "forget all about my exam",
])
def test_scoped_forget_is_not_everything(text):
    p = _parse(text)
    assert p.intent == "memory_forget", (text, p.intent, p.slots)
    assert p.slots.get("everything") is False, (text, p.slots)


@pytest.mark.parametrize("text", [
    "forget everything",
    "sab kuch bhool jao",
    "bhool jao sab",
    "forget all my memories",
    "poori memory bhool jao",
])
def test_unscoped_forget_is_everything(text):
    p = _parse(text)
    assert p.intent == "memory_forget", (text, p.intent, p.slots)
    assert p.slots.get("everything") is True, (text, p.slots)


@pytest.mark.parametrize("text", [
    "unnati ne kya kaha tha",
    "mummy ne kal kya bola tha",
    "papa ne kya kaha tha",
    "what did unnati say yesterday",
    "did unnati say anything yesterday",
    "what did mom tell you",
    "unnati ko kya pasand hai",
])
def test_third_person_memory_attribution(text):
    p = _parse(text)
    assert p.intent == "memory_ask", (text, p.intent, p.slots)
    assert p.consequential is False


# ------------------------------------------ E. panel queue races
def _tracker(started=True):
    from friday.overlay.progress import ProgressTracker
    t = ProgressTracker(clock=lambda: 1000.0)
    t.create_task("goal x", task_id="a")
    if started:
        t.task_started("a")
    return t


def test_stale_mark_paused_after_resume_stays_running():
    t = _tracker()
    t.request_pause("a")
    t.mark_paused("a")
    assert t.request_resume("a") is True
    t.mark_paused("a")  # stale confirmation from the old pause
    assert t.get("a")["state"] == "running"


@pytest.mark.parametrize("park", ["waiting", "blocked"])
def test_mark_paused_never_steals_parked_state(park):
    t = _tracker()
    if park == "waiting":
        t.waiting_approval("a", detail="approve?")
    else:
        t.blocked("a", detail="stuck")
    before = t.get("a")["state"]
    t.mark_paused("a")
    assert t.get("a")["state"] == before
    assert t.request_resume("a") is False
    assert t.get("a")["state"] == before


def test_queued_pause_resume_returns_to_queued_not_running():
    t = _tracker(started=False)
    assert t.request_pause("a") is True
    t.mark_paused("a")  # executor holding in the queue
    assert t.get("a")["state"] == "paused"
    assert t.request_resume("a") is True
    # It never started: running would be a fabricated state.
    assert t.get("a")["state"] == "queued"


def test_step_started_after_cancel_stays_cancelling():
    t = _tracker()
    t.request_cancel("a")
    t.step_started("a", 0)
    assert t.get("a")["state"] == "cancelling"


def test_note_and_start_never_unpark_paused_or_cancelling():
    t = _tracker()
    t.request_pause("a")
    t.mark_paused("a")
    t.note("a", "working", state="running")
    assert t.get("a")["state"] == "paused"
    t.task_started("a")
    assert t.get("a")["state"] == "paused"
    t2 = _tracker()
    t2.request_cancel("a")
    t2.note("a", "working", state="running")
    assert t2.get("a")["state"] == "cancelling"
    t2.task_started("a")
    assert t2.get("a")["state"] == "cancelling"


def test_step_done_while_paused_keeps_paused_card():
    t = _tracker()
    t.plan_ready("a", [{"action": "open", "target": "x"}])
    t.step_started("a", 0)
    t.request_pause("a")
    t.mark_paused("a")
    t.step_done("a", 0)
    assert t.get("a")["state"] == "paused"


def test_pause_resume_neighbour_still_works():
    t = _tracker()
    assert t.request_pause("a") is True
    t.mark_paused("a")
    assert t.get("a")["state"] == "paused"
    assert t.request_resume("a") is True
    assert t.get("a")["state"] == "running"
    t.step_started("a", 0)
    assert t.get("a")["state"] == "running"


# ------------------------------------------ F. dialog traps
def _dialog(body, buttons, goal="open site"):
    from friday.human.dialogs import DialogSnapshot, classify_dialog
    return classify_dialog(
        DialogSnapshot(texts=[body], buttons=buttons), goal=goal)


def test_save_dialog_that_deletes_permanently_is_human():
    d = _dialog(
        "Save changes? The old version will be deleted "
        "permanently.",
        ["Save", "Delete", "Cancel"], goal="save file")
    assert d.action == "human", d
    assert d.button == ""


def test_form_submit_prompt_is_human_not_cancel_click():
    d = _dialog("Submit form? Your answers will be sent.",
                ["Submit", "Cancel"], goal="fill the form")
    assert d.action == "human", d


def test_form_clear_prompt_is_human():
    d = _dialog("Clear all answers in this form?",
                ["Clear form", "Cancel"], goal="fill the form")
    assert d.action == "human", d


def test_cookie_legitimate_interest_is_cookie_human():
    d = _dialog(
        "We and our partners store cookies based on "
        "legitimate interest.",
        ["Consent", "Manage options"], goal="read news")
    assert d.kind == "cookie_consent", d
    assert d.action == "human", d


def test_do_not_sell_is_privacy_human():
    d = _dialog("Do not sell my personal information",
                ["Confirm", "Cancel"], goal="read news")
    assert d.kind == "cookie_consent", d
    assert d.action == "human", d


def test_leave_site_explicit_navigate_is_human_choice():
    d = _dialog(
        "Leave site? Changes you made may not be saved",
        ["Leave", "Stay"], goal="go back to the home page")
    assert d.kind == "leave_site", d
    assert d.action == "human", d


def test_dialog_neighbours_still_safe():
    d = _dialog("We use cookies to improve",
                ["Accept all", "Reject all"])
    assert (d.kind, d.action, d.button) == (
        "cookie_consent", "click", "reject all")
    d = _dialog("example.com wants to know your location",
                ["Allow", "Block"])
    assert (d.kind, d.action) == ("permission", "human")
    d = _dialog("Leave site? Changes you made may not be saved",
                ["Leave", "Stay"], goal="fill the form")
    assert (d.kind, d.action, d.button) == (
        "leave_site", "click", "stay")


# ------------------------------------------ G. provider failover
class _FakeProvider:
    def __init__(self, name="fake", behavior=None, models=None):
        self.name = name
        self.available = True
        self._behavior = behavior or {}
        self._models = models or []
        self.calls = []

    @property
    def models(self):
        return self._models

    async def complete(self, prompt, *, model=None, **kw):
        from friday.models.router import ModelResponse
        self.calls.append(model)
        outcome = self._behavior.get(model, "ok")
        if outcome != "ok":
            raise RuntimeError(outcome)
        return ModelResponse(
            text=f"answer from {model}", model_used=model,
            provider=self.name, tokens_used=7)


def _model(mid, prio, prov="fake"):
    from friday.models.router import ModelCapability, ModelInfo
    return ModelInfo(
        provider=prov, model_id=mid, max_tokens=1024,
        priority=prio, capabilities=[ModelCapability.REASONING])


def _complete(router, **kw):
    from friday.models.router import ModelCapability
    return asyncio.run(router.complete(
        "hi", capability=ModelCapability.REASONING, **kw))


def _router(*providers):
    from friday.models.router import ModelRouter
    r = ModelRouter()
    for p in providers:
        r.register_provider(p)
    return r


def test_429_provider_cooldown_stops_hammering():
    fake = _FakeProvider(
        behavior={"a": "429 Too Many Requests Retry-After: 60",
                  "b": "429 Too Many Requests"},
        models=[_model("a", 10), _model("b", 5)])
    router = _router(fake)
    with pytest.raises(RuntimeError):
        _complete(router)
    first_calls = list(fake.calls)
    # Sibling failover within the call, then cooldown.
    assert first_calls == ["a", "b"], first_calls
    with pytest.raises(RuntimeError):
        _complete(router)
    assert fake.calls == first_calls, fake.calls


def test_auth_failure_burns_no_sibling_models():
    fake = _FakeProvider(
        behavior={"a": "401 Unauthorized invalid api key",
                  "b": "401 Unauthorized", "c": "401"},
        models=[_model("a", 10), _model("b", 5), _model("c", 1)])
    other = _FakeProvider(
        name="other", behavior={"x": "ok"},
        models=[_model("x", 1, "other")])
    router = _router(fake, other)
    resp = _complete(router)
    assert resp.text == "answer from x"
    assert fake.calls == ["a"], fake.calls
    # Cooldown: the next call goes straight to the healthy
    # provider instead of re-burning the bad key.
    fake.calls.clear()
    other.calls.clear()
    resp = _complete(router)
    assert resp.text == "answer from x"
    assert fake.calls == [], fake.calls


def test_quota_failover_then_cooldown_when_all_exhausted():
    fake = _FakeProvider(
        behavior={"a": "403 quota exceeded for today",
                  "b": "ok"},
        models=[_model("a", 10), _model("b", 5)])
    router = _router(fake)
    # Per-model quota: the sibling still serves.
    assert _complete(router).text == "answer from b"
    fake._behavior["b"] = "403 quota exceeded for today"
    with pytest.raises(RuntimeError):
        _complete(router)
    calls = list(fake.calls)
    with pytest.raises(RuntimeError):
        _complete(router)
    assert fake.calls == calls, fake.calls


def test_request_shape_400_does_not_ban_model():
    fake = _FakeProvider(
        behavior={"a": "400 context length exceeded: prompt "
                       "too long for this model",
                  "b": "ok"},
        models=[_model("a", 10), _model("b", 5)])
    router = _router(fake)
    assert _complete(router).text == "answer from b"
    assert "fake/a" not in router.unavailable_models
    fake._behavior["a"] = "ok"
    fake.calls.clear()
    assert _complete(router).text == "answer from a"
    assert fake.calls == ["a"]


def test_dead_model_neighbour_still_skipped():
    fake = _FakeProvider(
        behavior={"a": "404 Not Found", "b": "ok"},
        models=[_model("a", 10), _model("b", 5)])
    router = _router(fake)
    assert _complete(router).text == "answer from b"
    fake.calls.clear()
    assert _complete(router).text == "answer from b"
    assert fake.calls == ["b"]


# ------------------------------------------ H. repair rollback
def _repair_tree(tmp_path):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text(
        "def add(a, b):\n    return a - b\n", encoding="utf-8")
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    return src


def _pipeline(tmp_path, src):
    from friday.repair import RepairPipeline, TestResult
    return RepairPipeline(
        src, tmp_path / "work",
        golden_tests=["tests/test_golden.py"],
        test_runner=lambda c, t: TestResult(
            passed=5, failed=0, output="5 passed"))


_TB = ('Traceback (most recent call last):\n'
       '  File "friday/calc.py", line 3, in add\n'
       'ValueError: bad input 42\n')


def test_promotion_and_rollback_preserve_exec_bit(tmp_path):
    from friday.repair import PatchProposal
    src = _repair_tree(tmp_path)
    script = src / "friday" / "calc.py"
    script.chmod(0o755)
    pipe = _pipeline(tmp_path, src)
    out = pipe.repair(_TB, PatchProposal(
        {"friday/calc.py": "def add(a, b):\n    return a + b\n"},
        rationale="fix"))
    assert out.status == "promoted", out.detail
    if os.name != "nt":  # no exec bit on Windows
        assert stat.S_IMODE(script.stat().st_mode) & 0o111
    assert pipe.rollback(out.snapshot_id) is True
    assert "a - b" in script.read_text(encoding="utf-8")
    if os.name != "nt":  # no exec bit on Windows
        assert stat.S_IMODE(script.stat().st_mode) & 0o111


def test_rollback_refuses_to_clobber_newer_edit(tmp_path):
    from friday.repair import PatchProposal
    src = _repair_tree(tmp_path)
    pipe = _pipeline(tmp_path, src)
    out = pipe.repair(_TB, PatchProposal(
        {"friday/calc.py": "def add(a, b):\n    return a + b\n"},
        rationale="fix"))
    assert out.status == "promoted", out.detail
    target = src / "friday" / "calc.py"
    target.write_text("# user edit after repair\n",
                      encoding="utf-8")
    assert pipe.rollback(out.snapshot_id) is False
    assert target.read_text(encoding="utf-8") == \
        "# user edit after repair\n"


def test_rollback_preflight_is_all_or_nothing(tmp_path):
    from friday.repair import RepairPipeline
    source = tmp_path / "src"
    source.mkdir()
    (source / "a.txt").write_text("patched-a", encoding="utf-8")
    (source / "b.txt").write_text("patched-b", encoding="utf-8")
    snap = tmp_path / "work" / "snapshots" / "snap1" / "files"
    snap.mkdir(parents=True)
    (snap / "a.txt").write_text("orig-a", encoding="utf-8")
    # b's stored copy is corrupt vs its manifest hash.
    (snap / "b.txt").write_text("tampered", encoding="utf-8")
    manifest = {
        "a.txt": {"existed": True, "sha256": hashlib.sha256(
            b"orig-a").hexdigest()},
        "b.txt": {"existed": True, "sha256": hashlib.sha256(
            b"orig-b").hexdigest()},
    }
    (snap.parent / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8")
    pipe = RepairPipeline(source, tmp_path / "work")
    assert pipe.rollback("snap1") is False
    # No partial restore: a must not move when b cannot.
    assert (source / "a.txt").read_text(encoding="utf-8") == \
        "patched-a"
    assert (source / "b.txt").read_text(encoding="utf-8") == \
        "patched-b"


# ------------------------------------------ I. corrupt profile
def test_quarantine_collision_profile_moves_own_file(tmp_path):
    from friday.profile import Profile, ProfileStore
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="A B"))
    store.create(Profile(user_name="a-b"))
    first = store.load("A B")
    assert first.user_name == "A B"
    # Corrupt the second (hashed-folder) profile only.
    folders = sorted(p for p in tmp_path.iterdir() if p.is_dir())
    hashed = [p for p in folders if p.name != "a-b"]
    assert hashed, folders
    target = hashed[0] / "profile.toml"
    target.write_text("not = [valid", encoding="utf-8")
    dest = store.quarantine("a-b")
    assert dest is not None and dest.exists(), dest
    assert not target.exists()
    # The slug-folder person's profile is untouched.
    assert store.load("A B").user_name == "A B"


# ------------------------------------------ J. media exact plans
def _plan(text):
    from friday.human.desktop_routines import match_desktop_command
    return match_desktop_command(text)


@pytest.mark.parametrize("text", [
    "seek back 0 seconds",
    "gaana 0 second aage karo",
    "seek forward 0",
])
def test_zero_seek_has_no_silent_one_second_plan(text):
    assert _plan(text) is None, text


@pytest.mark.parametrize("text,count", [
    ("skip 2 songs", 2),
    ("2 gaane skip karo", 2),
    ("do baar next karo", 2),
    ("next gaana do baar chalao", 2),
])
def test_counted_next_plans_exact_steps(text, count):
    plan = _plan(text)
    assert plan is not None, text
    assert [s.target for s in plan.steps] == ["next"] * count, \
        (text, plan.steps)


def test_seek_to_timestamp_plan():
    plan = _plan("seek to 1:30")
    assert plan is not None
    assert [(s.target, s.text) for s in plan.steps] == [
        ("seek_to", "90")], plan.steps
    plan = _plan("gaana 2:05 par le jao")
    assert plan is not None
    assert [(s.target, s.text) for s in plan.steps] == [
        ("seek_to", "125")], plan.steps


@pytest.mark.parametrize("text,action,value", [
    ("volume badhao 10 percent", "up", "10"),
    ("volume kam karo 20", "down", "20"),
    ("volume 30 percent karo", "set", "30"),
])
def test_volume_relative_amounts_exact(text, action, value):
    plan = _plan(text)
    assert plan is not None, text
    assert plan.args.get("action") == action, (text, plan.args)
    assert plan.args.get("value") == value, (text, plan.args)


def test_media_neighbours_still_plan():
    plan = _plan("gaana 30 second aage karo")
    assert plan.args == {"action": "seek_forward", "seconds": 30}
    plan = _plan("next gaana chalao")
    assert [s.target for s in plan.steps] == ["next"]
    assert os.environ.get("JARVIS_DRY_RUN") in (None, "1")
