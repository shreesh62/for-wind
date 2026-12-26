"""Overnight crazy171: compound round5 + order-pollution hunt.

Root cause of the rotating crazy143 failures (different two
each whole-file run, isolated green): NOT shared state.  A
PanelTask id is uuid4().hex[:12]; ProgressTracker.create_task
validated that id by display-label redaction
(safe_text(task_id) == task_id), and safe_text's phone-number
pattern redacts any 10+ digit run, including one inside a hex
id ("b48739947960" -> "b[number]").  ~2% of generated ids were
refused, so the task queued with no progress card and the
compound aggregate silently lost that clause from every
snapshot/task-control scan.  Random ids, rotating victims.

Also probed red at base 4ac4fc75: a terminal-intent clause
inside a compound blocked the whole split (terminal missing
from the compound lane allowlist), collapsing gated+terminal+
media into one whole-sentence confirm/goal and dropping
siblings beside a read-only terminal clause; and a whole-text
arithmetic parse that grabbed a fragment ("half of 20")
swallowed dependent-arithmetic chains plus their media tail.

Mechanisms, not phrases.  Fakes/tmp only; voice off, T21
gated, no sends/payments/deletes actually executed (gated
clauses only ever reach confirm/waiting_approval; the one
executed terminal command is read-only git status in tmp).
"""
from __future__ import annotations

import os
import threading

import pytest

os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("FRIDAY_DRY_RUN", "1")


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
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def say(panel, text, session="chat"):
    return panel.conversation.handle(text, session=session)


def tasks(panel):
    return [(t["goal"], t["state"])
            for t in panel.progress.snapshot()["tasks"]]


def goals(panel):
    return [g for g, _ in tasks(panel)]


# ---- 1. task-id identity is not a display label -------------
@pytest.mark.parametrize("tid", [
    "b48739947960",          # 11-digit run inside hex id
    "a12345678901",
    "12345678901a",
    "f00000000000",
    "deadbeef1234567890",
    "0123456789abcdef0123456789abcdef",   # full hex token
    "550e8400-e29b-41d4-a716-446655440000",  # uuid shape
    "task-123456789012",
    "x98765432109y",
    "abc1234567890def",
    "z11111111111",
    "job:98765432109",
])
def test_digit_run_task_id_creates_card(tid):
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    assert tracker.create_task("open chrome", task_id=tid) == tid
    snap = tracker.snapshot()["tasks"]
    assert [(t["id"], t["goal"], t["state"]) for t in snap] == [
        (tid, "open chrome", "queued")]


def test_generated_uuid_ids_never_refused():
    from friday.api.routes.panel import _new_panel_task_id
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    # Production generation: never all-digit (phone-shaped),
    # and digit runs inside the hex id are identity, not PII.
    ids = [_new_panel_task_id() for _ in range(300)]
    assert not any(tid.isdigit() for tid in ids)
    for tid in ids:
        assert tracker.create_task(
            f"goal {tid}", task_id=tid) == tid
    assert tracker.snapshot()["total"] == 300


@pytest.mark.parametrize("tid", [
    "9876543210",            # bare phone-shaped id stays refused
    "123456789012",          # bare long digit run
    "someone@example.com",   # email-shaped id
    "x" * 129,               # overlong
    "bad\x00id",             # control character
    "two  spaces",           # redaction would rewrite it
])
def test_pii_shaped_task_id_still_refused(tid):
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    assert tracker.create_task("open chrome", task_id=tid) == ""
    assert tracker.snapshot()["tasks"] == []


def test_digit_run_id_idempotent_and_mismatch_refused():
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    tid = "b48739947960"
    assert tracker.create_task("open chrome", task_id=tid) == tid
    # Same id + same work is the same card, never a second one.
    assert tracker.create_task("open chrome", task_id=tid) == tid
    assert tracker.snapshot()["total"] == 1
    # Same id + different work must not fabricate creation.
    assert tracker.create_task("play song", task_id=tid) == ""
    assert goals_of(tracker) == ["open chrome"]


def goals_of(tracker):
    return [t["goal"] for t in tracker.snapshot()["tasks"]]


# ---- 2. terminal clause inside a compound -------------------
@pytest.mark.parametrize("text,want", [
    ("terminal me git status chalao, gaana bajao, what is 3+3",
     ["gaana bajao"]),
    ("open chrome, terminal me git status chalao, play song",
     ["open chrome", "play song"]),
    ("gaana bajao, terminal me git status chalao, "
     "calculator kholo, what is 4+4",
     ["gaana bajao", "calculator kholo"]),
    ("टर्मिनल में git status चलाओ, गाना बजाओ, 2+2 कितना है",
     ["gaana bajao"]),
    ("terminal madhe git status chalav, chrome ughad, "
     "what is 5+5", ["chrome kholo"]),
    ("what is 9-4, terminal me git status chalao, "
     "chrome kholo, gaana bajao",
     ["chrome kholo", "gaana bajao"]),
])
def test_terminal_clause_siblings_survive(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, (out, tasks(panel))
    # The terminal clause's own outcome is named in the
    # aggregate, never silently dropped beside the siblings.
    assert "git" in out["answer"].lower() or \
        "fatal" in out["answer"].lower(), out["answer"]


@pytest.mark.parametrize("text,innocent,gated", [
    ("delete notes.txt, terminal me git status chalao, "
     "gaana bajao", "gaana bajao", "delete notes"),
    ("terminal me git status chalao, pay 150 rupees, "
     "open chrome", "open chrome", "pay 150"),
    ("send hi to mom, terminal me git status chalao, "
     "play song, what is 6+6", "play song", "send hi"),
])
def test_gated_terminal_media_each_own_identity(
        tmp_path, text, innocent, gated):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    # One confirm naming only the gated clause; the innocent
    # sibling already queued, the terminal clause already ran.
    # Aggregate is confirm, or partial when the read-only
    # terminal clause itself failed in this tmp dir (git
    # status outside a repo) -- either way the confirm
    # question stands and nahi below resolves only it.
    assert out["status"] in ("confirm", "partial"), out
    assert "Confirm karo" in out["answer"], out["answer"]
    assert gated in out["answer"], out["answer"]
    assert innocent in goals(panel), tasks(panel)
    assert not any(gated in g for g in goals(panel)), goals(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert innocent in goals(panel)
    assert not any(gated in g for g in goals(panel))


def test_two_gated_terminal_and_delete_decline_second(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "delete notes.txt, terminal me unzip "
                     "a.zip chalao, gaana bajao")
    assert out["status"] == "confirm", out
    assert goals(panel) == ["gaana bajao"], tasks(panel)
    out = say(panel, "haan")
    # First haan covers only the delete; unzip re-asks alone.
    assert out["status"] == "confirm", out
    assert "unzip" in out["answer"], out["answer"]
    assert any("delete notes" in g for g in goals(panel))
    assert not any("unzip" in g for g in goals(panel))
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert "gaana bajao" in goals(panel)
    assert not any("unzip" in g for g in goals(panel))


# ---- 3. dependent arithmetic chains -------------------------
@pytest.mark.parametrize("text,expect,want", [
    ("what is 100/5, half that, triple that, gaana bajao",
     "= 30", ["gaana bajao"]),
    ("what is 20+20, half that, double that, chrome kholo",
     "= 40", ["chrome kholo"]),
    ("what is 6*5, triple that, half that, gaana bajao, "
     "what is 1+1", "= 45", ["gaana bajao"]),
    ("what is 5+5, uska double karo, usme 5 jodo, chrome kholo",
     "= 25", ["chrome kholo"]),
    ("2+2 kitna hai, uska triple karo, usme se 2 ghatao, "
     "gaana bajao", "= 10", ["gaana bajao"]),
    ("what is 8*5, half that, uska double karo, "
     "calculator kholo", "= 40", ["calculator kholo"]),
    ("what is 9+1, square that, half that, chrome kholo, "
     "gaana bajao", "= 50", ["chrome kholo", "gaana bajao"]),
    ("10+10 kitna hai, iska aadha karo, uska triple karo, "
     "chrome kholo", "= 30", ["chrome kholo"]),
    ("what is 7+3, triple that, usko 3 se divide karo, "
     "gaana bajao", "= 10", ["gaana bajao"]),
    ("what is 4*4, uska square karo, half that, "
     "chrome kholo", "= 128", ["chrome kholo"]),
    ("what is 15+15, usko 2 se divide karo, triple that, "
     "gaana bajao", "= 45", ["gaana bajao"]),
])
def test_dependent_arithmetic_chain(tmp_path, text, expect, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert expect in out["answer"], out["answer"]
    assert goals(panel) == want, tasks(panel)


# ---- 4. 3-4 clause mixes EN/HI/MR/Devanagari ----------------
@pytest.mark.parametrize("text,want,ans", [
    ("chrome kholo, gaana bajao, calculator kholo, "
     "what is 7-2",
     ["chrome kholo", "gaana bajao", "calculator kholo"],
     "(7-2) = 5"),
    ("क्रोम खोलो, गाना बजाओ, कॅल्क्युलेटर खोलो, 5+5 कितना है",
     ["chrome kholo", "gaana bajao", "कॅल्क्युलेटर kholo"],
     "(5+5) = 10"),
    ("chrome ughad, gaana vajav, what is 6+6",
     ["chrome kholo", "gaana vajav"], "(6+6) = 12"),
    ("chrome kholo aur gaana bajao aur calculator kholo "
     "aur what is 10-3",
     ["chrome kholo", "gaana bajao", "calculator kholo"],
     "(10-3) = 7"),
    ("pehle calculator kholo, phir chrome kholo, "
     "phir gaana bajao, what is 3*4",
     ["calculator kholo", "chrome kholo", "gaana bajao"],
     "(3*4) = 12"),
    ("what time is it, chrome kholo, gaana bajao, "
     "what is 2+9", ["chrome kholo", "gaana bajao"],
     "Asia/Kolkata"),
    ("gaana bajao, mag calculator kholo, nantar chrome "
     "kholo, what is 8-8",
     ["gaana bajao", "calculator kholo", "chrome kholo"],
     "(8-8) = 0"),
    ("open chrome, play song, open calculator, "
     "what is 11+11",
     ["open chrome", "play song", "open calculator"],
     "(11+11) = 22"),
])
def test_four_clause_mix_exact(tmp_path, text, want, ans):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, tasks(panel)
    assert ans in out["answer"], out["answer"]


def test_reminder_media_arith_four_clause(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "remind me at 6pm gym, chrome kholo, "
                     "gaana bajao, what is 3*3")
    assert goals(panel) == ["chrome kholo", "gaana bajao"]
    assert "(3*3) = 9" in out["answer"]
    assert [j.goal for j in panel.scheduler.list()] == ["gym"]


# ---- 5. gated combos: decline one, keep the rest ------------
@pytest.mark.parametrize("text,innocent,first,second", [
    ("pay 100 rupees, delete notes.txt, open chrome, "
     "play song", "open chrome", "pay 100", "delete notes"),
    ("send hi to mom, pay 250 rupees, gaana bajao, "
     "what is 4+4", "gaana bajao", "send hi", "pay 250"),
    ("delete report.txt, send bye to dad, calculator "
     "kholo, chrome kholo", "calculator kholo",
     "delete report", "send bye"),
])
def test_decline_second_gated_keeps_rest(
        tmp_path, text, innocent, first, second):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert innocent in goals(panel), tasks(panel)
    say(panel, "haan")
    assert any(first in g for g in goals(panel)), goals(panel)
    assert not any(second in g for g in goals(panel)), goals(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert innocent in goals(panel)
    assert any(first in g for g in goals(panel))
    assert not any(second in g for g in goals(panel))


@pytest.mark.parametrize("text,innocent,gated", [
    ("pay 100 rupees, open chrome, play song, what is 9-1",
     "open chrome", "pay 100"),
    ("chrome kholo, delete notes.txt, gaana bajao, "
     "what is 5-5", "chrome kholo", "delete notes"),
    ("send hi to mom, what is 4+4, open chrome, play song",
     "open chrome", "send hi"),
])
def test_decline_only_gated_keeps_innocents(
        tmp_path, text, innocent, gated):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] == "confirm", out
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert innocent in goals(panel), tasks(panel)
    assert not any(gated in g for g in goals(panel)), goals(panel)


# ---- 6. conditional / reported inert beside live ------------
@pytest.mark.parametrize("text,want", [
    ("if it rains open chrome, gaana bajao, what is 2+3, "
     "calculator kholo", ["gaana bajao", "calculator kholo"]),
    ("agar barish ho to chrome kholo, gaana bajao, "
     "what is 6-1", ["gaana bajao"]),
    ("suppose delete notes.txt, chrome kholo, gaana bajao, "
     "what is 7+7", ["chrome kholo", "gaana bajao"]),
    ("mom said delete notes.txt, chrome kholo, what is 2+2",
     ["chrome kholo"]),
    ("he said send hi to mom, gaana bajao, calculator "
     "kholo, what is 3+6", ["gaana bajao", "calculator kholo"]),
    ("imagine pay 500 rupees, open chrome, play song, "
     "what is 8-2", ["open chrome", "play song"]),
    ("mano ki chrome kholo, gaana bajao, what is 9+9",
     ["gaana bajao"]),
    ("dad said pay 900 rupees, calculator kholo, "
     "what is 1+8", ["calculator kholo"]),
])
def test_inert_clause_beside_live(tmp_path, text, want):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert out["status"] != "confirm", out
    assert goals(panel) == want, tasks(panel)
    assert not any("delete" in g or "pay" in g or "send" in g
                   for g in goals(panel)), goals(panel)


# ---- 7. constraint binds own clause, 3 clauses --------------
def test_three_hindi_constraints_bind_own(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "chrome kholo lekin incognito mat kholo, "
               "gaana bajao lekin loud mat bajao, "
               "calculator kholo lekin bada mat kholo")
    gs = goals(panel)
    assert len(gs) == 3, gs
    assert "incognito" in gs[0] and "loud" not in gs[0], gs
    assert "loud" in gs[1] and "incognito" not in gs[1], gs
    assert "bada" in gs[2] and "loud" not in gs[2], gs


@pytest.mark.parametrize("text,first,cons,second", [
    ("open chrome but not incognito, play song but not "
     "loud, open calculator but not big, what is 2+2",
     "open chrome", "not incognito", "play song"),
    ("gaana bajao par loud mat bajao, chrome kholo lekin "
     "history mat kholo, what is 5+5",
     "gaana bajao", "loud mat bajao", "chrome kholo"),
])
def test_constraint_scope_four_clause(
        tmp_path, text, first, cons, second):
    panel = make_panel(tmp_path)
    say(panel, text)
    gs = goals(panel)
    assert gs[0].startswith(first) and cons in gs[0], gs
    assert gs[1].startswith(second), gs
    assert cons not in gs[1], gs


# ---- 8. correction supersede mid-compound -------------------
@pytest.mark.parametrize("text,want,dead", [
    ("open chrome, nahi calculator kholo, gaana bajao, "
     "what is 8/2", ["calculator kholo", "gaana bajao"],
     "open chrome"),
    ("gaana bajao, chrome kholo, nahi calculator kholo, "
     "what is 2+2", ["gaana bajao", "calculator kholo"],
     "chrome kholo"),
    ("play song, actually open chrome, open calculator, "
     "what is 3+3", ["open chrome", "open calculator"],
     "play song"),
    ("calculator kholo, nahi chrome kholo, nahi gaana "
     "bajao, what is 4+4", ["gaana bajao"], "calculator"),
])
def test_correction_supersede_mid_compound(
        tmp_path, text, want, dead):
    panel = make_panel(tmp_path)
    out = say(panel, text)
    assert goals(panel) == want, tasks(panel)
    assert dead in out["answer"], out["answer"]
    assert "supersede" in out["answer"], out["answer"]


def test_correction_reply_gated_identity_clean(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, gaana bajao, what is 2+2")
    out = say(panel, "nahi report.txt delete karo")
    assert out["status"] == "confirm", out
    assert "'nahi " not in out["answer"], out["answer"]
    say(panel, "haan")
    assert ("report.txt delete karo",
            "waiting_approval") in tasks(panel), tasks(panel)
    assert "gaana bajao" in goals(panel)


# ---- 9. negation scope per clause ---------------------------
@pytest.mark.parametrize("text,want", [
    ("gaana mat bajao, chrome kholo, calculator kholo, "
     "what is 1+2", ["chrome kholo", "calculator kholo"]),
    ("chrome kholo, gaana mat bajao, calculator mat "
     "kholo, what is 1+2", ["chrome kholo"]),
    ("play song, do not open chrome, open calculator, "
     "what is 3+3", ["play song", "open calculator"]),
    ("chrome mat kholo, gaana bajao, what is 4+4",
     ["gaana bajao"]),
    ("open chrome, do not play song, do not open "
     "calculator, what is 5+5", ["open chrome"]),
])
def test_negation_scope_per_clause(tmp_path, text, want):
    panel = make_panel(tmp_path)
    say(panel, text)
    assert goals(panel) == want, tasks(panel)
    assert all("constraint" not in g for g in goals(panel))


# ---- 10. cancel / partial aggregate honesty -----------------
def _slow_first(panel, compound, control_text):
    orig = panel.conversation._dispatch
    started, release = threading.Event(), threading.Event()

    def slow(parsed, **kw):
        if "chrome" in (kw.get("original") or ""):
            started.set()
            release.wait(10)
        return orig(parsed, **kw)
    panel.conversation._dispatch = slow
    out = {}
    thread = threading.Thread(target=lambda: out.update(
        panel.conversation.handle(compound, session="chat")))
    thread.start()
    assert started.wait(10)
    panel.conversation.handle(control_text, session="chat")
    release.set()
    thread.join(10)
    assert not thread.is_alive()
    return out


def test_cancel_mid_four_clause_partial_honest(tmp_path):
    panel = make_panel(tmp_path)
    out = _slow_first(
        panel,
        "open chrome, play song, open calculator, "
        "and what is 2+2", "cancel task")
    assert "play song" not in goals(panel), tasks(panel)
    assert "open calculator" not in goals(panel), tasks(panel)
    assert out["status"] in ("cancelled", "partial"), out
    # The unrun remainder is named, never a clean queued.
    assert "play song" in out["answer"], out["answer"]


def test_partial_aggregate_four_clause_names_all(tmp_path):
    panel = make_panel(tmp_path)
    orig = panel.conversation._dispatch

    def boom(parsed, **kw):
        if "notes" in (kw.get("original") or ""):
            raise RuntimeError("executor crash")
        return orig(parsed, **kw)
    panel.conversation._dispatch = boom
    out = say(panel, "open notes.txt, gaana bajao, "
                     "chrome kholo, calculator kholo, "
                     "and what is 2+2")
    assert out["status"] == "partial", out
    for name in ("notes.txt", "gaana bajao", "chrome kholo",
                 "calculator kholo", "(2+2) = 4"):
        assert name in out["answer"], out["answer"]
    assert sorted(goals(panel)) == [
        "calculator kholo", "chrome kholo", "gaana bajao"]


def test_concurrent_duplicate_four_clause_once(tmp_path):
    panel = make_panel(tmp_path)
    threads = [threading.Thread(
        target=lambda i=i: panel.conversation.handle(
            "open chrome, play song, open calculator, "
            "and what is 2+2", session=f"s{i}"))
        for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert all(not t.is_alive() for t in threads)
    assert sorted(goals(panel)) == [
        "open calculator", "open chrome", "play song"]


def test_cancel_pending_then_haan_idle_four_clause(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "delete notes.txt, chrome kholo, gaana "
               "bajao, what is 2+2")
    out = say(panel, "cancel karo")
    assert out["status"] == "cancelled", out
    out = say(panel, "haan")
    assert out["status"] == "idle", out
    assert goals(panel) == ["chrome kholo", "gaana bajao"]
