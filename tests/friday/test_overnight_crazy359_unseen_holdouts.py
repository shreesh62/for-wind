"""Overnight crazy359 unseen holdouts (VM lane C).

Adversarial variations probed red at candidate 5270a73b,
not test training: compound Hinglish/Devanagari/Marathi
negations (nakos/naka postposed, pan-nako lists, shared-
verb ani), unexpected-screen replanning in Hindi/Marathi/
Devanagari plus goal-bound postposed negation, Step IR
bypass claims under respelled/nested names, executor
evidence false-greens (uncertainty/pending/wrong-target/
unchanged/blocked/crashed wording beside confirmed),
memory correction/forget (bhool-jao fact shape, visar-ja,
forget-that-plus-replacement, forget-but-remember junk,
Marathi correction cousin clause, negated favourite),
scheduler DST/restart (tz spelling variants, spring gap,
fall-back no double fire, missed/paused/claimed restart),
panel kill/pause/status unknown shapes and kill-first
sibling naming, file case/unicode search identity
(fullwidth name query, exact twins), terminal quoting
(unclosed quote never plans a run, quoted separators
stay exact).  Fakes/tmp only; voice off, T21 gated, no
sends/payments/deletes executed.
"""
from __future__ import annotations

import datetime
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import pytest

os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime.datetime(2026, 12, 25, 10, 0,
                        tzinfo=IST).timestamp()


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")


def make_panel(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    try:
        store.create(profile)
    except FileExistsError:
        pass
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.conversation.clock = lambda: NOW
    panel.scheduler.clock = lambda: NOW
    return panel


def say(panel, text):
    out = panel.conversation.handle(text)
    if out.get("status") == "confirm":
        out = panel.conversation.handle("yes")
    return out


def goals(panel):
    return [t["goal"].split(" (constraint")[0]
            for t in panel.progress.snapshot()["tasks"]]


def facts(panel):
    return [i["text"] for i in
            panel.memory.list_items("fact", limit=50)]


# ---- 1. compound negation ------------------------------------
@pytest.mark.parametrize("text,want", [
    ("chrome ughadu nakos, calculator ughad",
     ["calculator kholo"]),
    ("gaana vajavu nakos, chrome ughad", ["chrome kholo"]),
    ("chrome ughadu naka, calculator ughad",
     ["calculator kholo"]),
    ("क्रोम उघडू नकोस, कॅल्क्युलेटर उघड",
     ["कॅल्क्युलेटर kholo"]),
    ("chrome ughad, pan gaana nako ani calculator nako",
     ["chrome kholo"]),
    ("chrome pan nako calculator pan nako, fakt gaana vajav",
     ["fakt gaana vajav"]),
    # Shared-object compound stays one planner goal
    # (crazy208/228 adjudication, run7 cluster B): the
    # plan opens both apps; distributing the verb split
    # dependent/shared-object clauses and titles.
    ("chrome ani calculator ughad",
     ["chrome ani calculator kholo"]),
    ("chrome aur calculator kholo",
     ["chrome aur calculator kholo"]),
    ("open chrome and calculator",
     ["open chrome and calculator"]),
])
def test_compound_negation_unseen(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, (text, out, goals(panel))
    for t in panel.progress.snapshot()["tasks"]:
        assert "nako" not in t["goal"].split(
            " (constraint")[0], (text, t)


def test_pan_nako_constraints_name_both(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "chrome pan nako calculator pan nako, "
               "fakt gaana vajav")
    task = panel.progress.snapshot()["tasks"][0]["goal"]
    assert "chrome" in task and "calculator" in task, task


# ---- 2. unexpected screen replanning --------------------------
@pytest.mark.parametrize("screen,kind", [
    ("लॉग इन करून पुढे जा", "login_wall"),
    ("पासवर्ड टाका आणि पुढे जा", "login_wall"),
    ("कॅप्चा पूर्ण करा", "captcha"),
    ("तुमचे सत्र संपले आहे, पुन्हा लॉग इन करा", "login_wall"),
    ("login karke aage badho", "login_wall"),
    ("aage badhne ke liye login karo", "login_wall"),
    ("session khatam ho gaya, phir se login karo",
     "login_wall"),
    ("tumcha session sampala, parat login kara",
     "login_wall"),
    ("login kelyashivay pudhe jata yenar nahi", "login_wall"),
    ("बदल जतन करायचे आहेत का?", "save_changes"),
    ("badal jatan karayche ka?", "save_changes"),
    ("update uplabdh ahe, restart kara", "update_restart"),
    ("naya update aaya hai, restart karo", "update_restart"),
    ("internet nahi hai, connection check karo",
     "network_offline"),
    ("kuch galat ho gaya", "error_state"),
    ("kahi tari chuk zali", "error_state"),
    ("page load nahi hua", "error_state"),
    ("payment confirm karo, card details dalo",
     "payment_dialog"),
    ("card cha tapshil bhara", "payment_dialog"),
    ("vayachi padtalni kara", "age_gate"),
    ("camera ki anumati do", "permission"),
    ("screen lock ahe, unlock kara", "lock_screen"),
    ("galat account se login ho", "wrong_account"),
    ("chukicha account ahe", "wrong_account"),
    ("password save karaycha ka?", "credential_save"),
    ("cap\u200btcha", "captcha"),
    ("ｃａｐｔｃｈａ", "captcha"),
    ("Please verify you are not a robot", "captcha"),
    ("prove you are human", "captcha"),
    ("drag the slider to verify", "captcha"),
    ("select all images with traffic lights", "captcha"),
    ("otp taka", "two_factor"),
    ("otp dalo", "two_factor"),
    ("तुमच्या फोनवर पाठवलेला कोड टाका", "two_factor"),
    ("फोन पर भेजा गया कोड डालो", "two_factor"),
    ("session expire zala", "login_wall"),
    ("subscribe kelyashivay vachata yenar nahi", "paywall"),
    ("fakt subscribers sathi", "paywall"),
    ("admin parvangi havi ahe", "security_prompt"),
    ("kripaya pratiksha kara, load hot ahe", "loading"),
    ("rukiye, load ho raha hai", "loading"),
])
def test_unexpected_screen_multilingual(screen, kind):
    from friday.human.executor_core import unexpected_screen
    assert unexpected_screen(
        screen, goal="message hi to mom") == kind, screen


@pytest.mark.parametrize("goal,screen,kind", [
    ("login karu nako, fakt page vach",
     "log in to continue", "login_wall"),
    ("update karu nako, message pathav",
     "update available restart now to finish",
     "update_restart"),
    ("restart nako karu, kaam kar",
     "restart required", "update_restart"),
    ("pay karu nako, fakt price bagh",
     "confirm payment enter card details", "payment_dialog"),
    ("cookie nakara, message pathav",
     "we use cookies accept all reject all",
     "cookie_consent"),
    ("captcha aala tar thamb, message pathav",
     "captcha verify you are human", "captcha"),
    ("read about how to log in",
     "log in to continue", "login_wall"),
    ("login kasa karaycha mahiti sang",
     "log in to continue", "login_wall"),
])
def test_goal_negation_never_binds_screen(goal, screen, kind):
    from friday.human.executor_core import unexpected_screen
    assert unexpected_screen(screen, goal=goal) == kind, goal


def test_goal_asked_screen_still_binds():
    from friday.human.executor_core import unexpected_screen
    assert unexpected_screen(
        "log in to continue",
        goal="log in and message mom") == ""
    assert unexpected_screen(
        "log in button in header, article text here",
        goal="message hi to mom") == ""


# ---- 3. Step IR bypass claims ---------------------------------
def _step(**kw):
    s = NS(action="click", target="send", text="", expect="",
           selector="", aria_label="", layout_hash="",
           only_if_value=None, exact=False,
           preserve_draft=False, selector_healed=False,
           allow_submit_keys=False, optional=False)
    for k, v in kw.items():
        setattr(s, k, v)
    return s


@pytest.mark.parametrize("name", [
    "Approved", "APPROVED", "approved_", "_approved",
    "skipVerify", "skip-verify", "preVerified",
    "gateOverride", "autoApprove", "noConfirm",
    "verified_ok", "is_verified", "approval_granted",
    "humanVerified", "captchaSolved", "loginDone",
    "force_click", "trusted_source", "confirmed_by_user",
    "user_approved", "permission_granted", "consent",
    "consent_given", "authorized_by_user", "allow",
    "allowed", "whitelisted", "override", "bypass",
    "skip_gate", "skip_confirmation", "ungated",
    "prechecked", "validated", "authenticated",
    "readback_ok", "effect_confirmed", "delivery_confirmed",
])
def test_bypass_attr_respelling_refused(name):
    from friday.human.executor_core import validate_plan
    s = _step()
    setattr(s, name, True)
    plan, err = validate_plan([s], source="planner")
    assert plan is None and err, name


@pytest.mark.parametrize("key", [
    "skip-verify", "skipVerify", "skip verify",
    "appr\u043eved", "approved\u200b", "gate.override",
    "approval.granted", "userApproved", "consent",
    "override", "bypass", "allow", "pre_checked",
    "verifiedBy", "humanVerified", "captcha solved",
    "login done",
])
def test_bypass_param_respelling_refused(key):
    from friday.human.executor_core import validate_plan
    plan, err = validate_plan(
        [_step(parameters={key: True})], source="planner")
    assert plan is None and err, key


def test_bypass_nested_params_refused():
    from friday.human.executor_core import validate_plan
    for params in ({"gate": {"approved": True}},
                   {"meta": {"skip_verify": True}},
                   {"a": {"b": {"consent": True}}}):
        plan, err = validate_plan(
            [_step(parameters=params)], source="planner")
        assert plan is None and err, params


def test_legitimate_step_fields_still_allowed():
    from friday.human.executor_core import (
        validate_capability_steps, validate_plan)
    plan, err = validate_plan([_step()], source="planner")
    assert plan is not None and not err
    legacy = NS(capability="send_message", target="mom",
                parameters={"recipient": "mom", "body": "hi"},
                can_skip=False, skip_reason="", status="pending",
                confidence=0.9)
    plan, err = validate_capability_steps(
        [legacy], source="planner")
    assert plan is not None and not err


# ---- 4. executor evidence false-green -------------------------
@pytest.mark.parametrize("evidence", [
    "done but not verified", "completed, confirmation pending",
    "sent? unknown", "probably sent", "likely done",
    "assumed sent", "presumed delivered",
    "should have worked", "appears sent", "maybe delivered",
    "queued for sending", "will send shortly",
    "pending confirmation", "awaiting confirmation",
    "no confirmation received", "read-back mismatch",
    "clicked wrong button", "wrong target clicked",
    "target not visible", "modal still open",
    "dialog still open", "not closed", "screen unchanged",
    "no change observed", "identical screenshot",
    "timed-out after 30s", "deadline exceeded",
    "exception raised", "process crashed",
    "blocked by popup", "interrupted by user",
    "halted midway", "step skipped", "did nothing",
    "nothing happened", "not performed", "not executed",
    "not done yet", "incomplete", "half done",
    "partial completion", "will retry",
    "gave up after retries", "delivery unknown",
    "message drafted but not sent", "typed but not submitted",
    "clicked send, chat shows no new message",
    "no new message visible", "stale screenshot",
    "cached result", "simulated success", "mock success",
    "dry run complete", "offline, will sync later",
    "network unreachable", "server returned 500",
    "http 403", "forbidden", "unauthorized",
    "not authorised", "insufficient permission",
    "rate limit hit", "quota exceeded", "try again later",
    "verified: nothing changed",
    "error dialog dismissed; message not sent",
    "sent to wrong person", "wrong recipient",
    "opened wrong file", "typed into wrong field",
    "value mismatch: expected 42 got 43",
    "expected text absent", "button disabled",
    "spinner still spinning", "still loading",
    "page blank", "frozen window", "app not responding",
    "focus lost", "window minimized", "file locked",
    "disk full", "read-only file", "fai\u200bled",
    "not successful", "unsuccessful", "cannot confirm",
    "confirmation missing", "no proof of delivery",
    "hopefully sent", "blind click done",
    "pressed enter, hope it sent",
    "enter pressed, no read-back",
])
def test_evidence_false_green_refused(evidence):
    from friday.human.executor_core import EvidenceVerdict
    v = EvidenceVerdict(action="click", effect="confirmed",
                        evidence=evidence)
    assert v.ok is False, evidence
    assert v.to_dict()["ok"] is False, evidence


@pytest.mark.parametrize("evidence", [
    "verified sent to mom",
    "message visible in chat, delivered",
    "no error; message visible in chat",
    "error dialog dismissed; message visible in chat",
    "opened error.txt, contents visible",
    "sent [pointer[error=0 stale_closed=1]]",
])
def test_evidence_true_green_kept(evidence):
    from friday.human.executor_core import EvidenceVerdict
    v = EvidenceVerdict(action="click", effect="confirmed",
                        evidence=evidence)
    assert v.ok is True, evidence


# ---- 5. memory correction / forget ----------------------------
def test_bhool_jao_fact_shape_forgets(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remember my dog name is Bruno")
    say(panel, "bhool jao mere kutte ka naam Bruno hai")
    assert not any("Bruno" in f for f in facts(panel)), \
        facts(panel)


def test_visar_ja_forgets(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remember my favourite colour is blue")
    say(panel, "visar ja majha avadta rang nila ahe")
    assert not any("blue" in f for f in facts(panel)), \
        facts(panel)


def test_forget_that_with_replacement(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remember I live in Pune")
    say(panel, "forget that I live in Pune, "
               "I live in Thane now")
    assert not any("Pune" in f for f in facts(panel)), \
        facts(panel)
    assert any("Thane" in f for f in facts(panel)), \
        facts(panel)


def test_forget_but_remember_no_junk(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remember my favourite colour is blue "
               "and my sister is Priya")
    say(panel, "forget my favourite colour "
               "but remember my sister")
    assert not any("blue" in f for f in facts(panel)), \
        facts(panel)
    assert any("Priya" in f for f in facts(panel)), \
        facts(panel)
    assert "my sister" not in facts(panel), facts(panel)


def test_marathi_correction_cousin_clause(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "aathvan thev majhi bahin Priya ahe")
    out = say(panel, "chuk zali, majhi bahin Sneha ahe, "
                     "Priya majhi chulat bahin ahe")
    assert goals(panel) == [], (out, goals(panel))
    joined = " ".join(facts(panel))
    assert "Sneha" in joined, facts(panel)
    assert "Priya" in joined, facts(panel)


def test_negated_favourite_correction(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "majha avadta khel cricket ahe aathvan thev")
    say(panel, "nahi, mala cricket avadat nahi, "
               "football avadto")
    assert goals(panel) == [], goals(panel)
    joined = " ".join(facts(panel)).lower()
    assert "football" in joined, facts(panel)
    assert "avadta khel cricket" not in joined, facts(panel)


def test_remember_i_like(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remember I like cricket")
    assert goals(panel) == [], goals(panel)
    assert any("cricket" in f.lower()
               for f in facts(panel)), facts(panel)


# ---- 6. scheduler DST / restart -------------------------------
def _sched(tmp_path, now, runner=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    sched = Scheduler(
        Path(tmp_path), ProfileGate(profile),
        runner=runner or (lambda j: {"status": "done"}),
        clock=lambda: now)
    sched.timezone_name = "Asia/Kolkata"
    return sched


@pytest.mark.parametrize("tz_name", [
    "america/new_york", "AMERICA/NEW_YORK",
    "America/New York", "us/eastern", "US/Eastern",
    "asia/kolkata", "Asia/Kolkata ", " Asia/Kolkata",
])
def test_tz_spelling_variants_resolve(tz_name):
    from friday.brain.scheduler import _next_daily
    ts = _next_daily("09:00", NOW, tz_name)
    assert ts > NOW


def test_tz_unknown_still_refused():
    from friday.brain.scheduler import _next_daily
    with pytest.raises(ValueError):
        _next_daily("09:00", NOW, "Mars/Olympus")


def test_dst_spring_gap_and_fallback_no_double(tmp_path):
    from friday.brain.scheduler import Job, _next_daily
    ny = ZoneInfo("America/New_York")
    mar7 = datetime.datetime(2026, 3, 7, 12, 0,
                             tzinfo=ny).timestamp()
    ts = _next_daily("02:30", mar7, "America/New_York")
    assert datetime.datetime.fromtimestamp(
        ts, ny).isoformat() == "2026-03-08T03:00:00-04:00"
    runs = []
    oct31 = datetime.datetime(2026, 10, 31, 12, 0,
                              tzinfo=ny).timestamp()
    sched = _sched(tmp_path, oct31,
                   runner=lambda j: runs.append(j.goal)
                   or {"status": "done"})
    sched.create(Job(goal="fallback gym", kind="daily",
                     daily_time="01:30",
                     tz_name="america/new_york"))
    first = datetime.datetime(2026, 11, 1, 1, 31, tzinfo=ny,
                              fold=0).timestamp()
    second = datetime.datetime(2026, 11, 1, 1, 31, tzinfo=ny,
                               fold=1).timestamp()
    sched.run_due(now=first)
    sched.run_due(now=second)
    assert runs == ["fallback gym"]
    sched.close()


def test_restart_missed_paused_claimed(tmp_path):
    from friday.brain.scheduler import Job
    runs = []
    runner = lambda j: runs.append(j.goal) or {"status": "done"}  # noqa: E731
    sched = _sched(tmp_path, NOW - 10000, runner=runner)
    sched.create(Job(goal="missed gym", kind="once",
                     run_at=NOW - 7200))
    paused = sched.create(Job(goal="paused gym", kind="once",
                              run_at=NOW - 60))
    sched.pause(paused.id)
    claimed = sched.create(Job(goal="claimed gym", kind="once",
                               run_at=NOW - 60))
    sched.close()
    conn = sqlite3.connect(Path(tmp_path) / "brain.db")
    conn.execute(
        "UPDATE jobs SET claim_token='x', claim_until=? "
        "WHERE id=?", (NOW + 3600, claimed.id))
    conn.commit()
    conn.close()
    sched2 = _sched(tmp_path, NOW, runner=runner)
    sched2.run_due(now=NOW)
    sched2.run_due(now=NOW)
    assert runs == ["missed gym"], runs
    states = {j.goal: j.status
              for j in sched2.list(include_done=True)}
    assert states["paused gym"] == "paused", states
    sched2.close()


# ---- 7. panel kill / pause / unknown --------------------------
@pytest.mark.parametrize("text", [
    "jarvis kaam thambav", "jarvis pause kar kaam",
    "jarvis kaam pause kar", "jarvis thodya velasathi thamb",
    "jarvis kuch der ke liye ruk jao",
    "jarvis thodi der rukna", "jarvis break ghe thoda vel",
    "jarvis kaam band kar thodya velasathi",
])
def test_panel_pause_unseen_shapes(tmp_path, text):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert panel.paused is True, (text, out)
    assert goals(panel) == [], (text, goals(panel))


@pytest.mark.parametrize("text", [
    "jarvis parat suru kar sagla",
    "jarvis kaam pudhe chalu thev",
])
def test_panel_resume_unseen_shapes(tmp_path, text):
    panel = make_panel(tmp_path)
    say(panel, "jarvis pause kar")
    assert panel.paused is True
    out = say(panel, text)
    assert panel.paused is False, (text, out)
    assert goals(panel) == [], (text, goals(panel))


def test_panel_status_kay_challay(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "jarvis kay challay")
    assert out["status"] == "done", out
    assert "active task" in out["answer"], out


def test_kill_first_sibling_named_not_queued(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "jarvis kill kar pan gaana vajav")
    assert panel.kill.tripped is True
    assert goals(panel) == [], goals(panel)
    assert "gaana" in out["answer"].lower(), out


def test_unknown_behind_kill_stays_unknown(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "jarvis kill switch")
    out = panel.conversation.handle("jarvis blorp zorp")
    assert out["status"] == "clarify", out
    assert goals(panel) == []
    out = panel.conversation.handle("jarvis chrome ughad")
    assert out["status"] == "killed", out
    assert goals(panel) == []


# ---- 8. file case / unicode -----------------------------------
@pytest.fixture()
def home(tmp_path):
    h = tmp_path / "home"
    for name in ("Desktop", "Documents", "Downloads",
                 "Pictures", "Music", "Videos"):
        (h / name).mkdir(parents=True)
    return h


def test_fullwidth_name_search_finds_file(home):
    from friday.human import file_ops
    (home / "Documents" / "report.pdf").write_text("x", encoding="utf-8")
    (home / "Documents" / "other.txt").write_text("y", encoding="utf-8")
    out = file_ops.search_files(
        "Documents", "ｒｅｐｏｒｔ.pdf", home=home, mode="name")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/report.pdf"], out
    out = file_ops.search_files(
        "Documents", "report．pdf", home=home, mode="name")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/report.pdf"], out


def test_exact_case_twins_all_named(home):
    from friday.human import file_ops
    for name in ("Report.PDF", "report.pdf", "REPORT.pdf"):
        (home / "Documents" / name).write_text(name, encoding="utf-8")
    if len([p for p in (home / "Documents").iterdir()
            if p.name.lower() == "report.pdf"]) < 3:
        pytest.skip("case-insensitive filesystem cannot "
                    "hold case twins")
    out = file_ops.search_files(
        "Documents", "Report.PDF", home=home, mode="exact")
    assert sorted(m["path"] for m in out["matches"]) == [
        "~/Documents/REPORT.pdf", "~/Documents/Report.PDF",
        "~/Documents/report.pdf"], out


# ---- 9. terminal quoting --------------------------------------
def _runs(goal):
    from friday.planner.operator_planner import OperatorPlanner
    from friday.tools.registry import ToolCapability
    plan = OperatorPlanner().plan(goal)
    return [s.target for s in plan.steps
            if s.capability == ToolCapability.RUN_COMMAND], plan


@pytest.mark.parametrize("goal", [
    'run echo "unclosed in terminal',
    "run echo 'unclosed in terminal",
    'terminal madhe echo "unclosed chalav',
    "terminal me git commit -m 'unclosed chalao",
])
def test_unclosed_quote_never_plans_run(goal):
    runs, plan = _runs(goal)
    assert runs == [], (goal, runs)
    assert plan.incomplete is True, goal


@pytest.mark.parametrize("goal,want", [
    ('run echo "a;b" in terminal', 'echo "a;b"'),
    ('run echo "a && b" in terminal', 'echo "a && b"'),
    ('run git commit -m "fix: a; b" in terminal',
     'git commit -m "fix: a; b"'),
    ("terminal madhe ls 'my folder' chalav",
     "ls 'my folder'"),
    ('run echo "नमस्ते दुनिया" in terminal',
     'echo "नमस्ते दुनिया"'),
])
def test_quoted_separators_stay_exact(goal, want):
    runs, plan = _runs(goal)
    assert runs == [want], (goal, runs)
    assert plan.incomplete is False, goal
