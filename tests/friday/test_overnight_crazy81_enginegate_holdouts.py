"""crazy81 engine confirm-gate / duplicate-ordering holdouts.

Base defect (crazy79 finding, reproduced at 586f57b7): the
identical-goal duplicate shortcut in _do_operator_task ran
BEFORE the consequential confirm gate, so a pre-existing live
"planning" progress card with the same goal answered a fresh
consequential request ("mera report card share kar do kisi
ko") with "duplicate, wahi wala chalega" instead of
"Confirm karo".  The progress snapshot carries no
already-approved exact binding (approval_id means *waiting*),
so a snapshot match can never stand in for this request's
confirmation.

General semantics pinned here (mechanisms, not phrases):
- consequential / DM sends always reach their own confirm,
  whatever identical live card already exists;
- identical-goal dedupe is only for non-consequential work
  whose binding is fully carried by the goal text, against a
  demonstrably fresh, non-cancelling live card;
- stale / corrupt-timestamp / cancelling cards never answer
  for a new request;
- similar-but-not-identical goals (recipient, amount,
  punctuation-joined tokens, added constraints) are new work;
- decline and confirm expiry leave no residue that swallows
  or releases a later identical request;
- pending confirms are per-session; concurrent identical
  non-consequential commands submit exactly once.
Fakes/tmp only; nothing sends, pays or deletes for real.
"""
from __future__ import annotations

import os
import threading
import time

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


def cards(panel):
    return panel.progress.snapshot()["tasks"]


def seed(panel, goal, state="planning", age_s=0.0):
    tid = panel.progress.create_task(
        goal, kind="operator", state=state)
    assert tid
    if age_s:
        task = panel.progress._tasks[tid]
        task.created_at -= age_s
        if task.started_at is not None:
            task.started_at -= age_s
    return tid


# -- duplicate consequential: confirm gate wins -------------------
@pytest.mark.parametrize("text", [
    "mera report card share kar do kisi ko",
    "meri salary slip share kar do kisi ko",
    "meri chat history share kar do kisi ko",
    "mera aadhaar card share kar do kisi ko",
    "meri bank statement bhej do kisi ko",
    "purani file delete kar do",
    "500 rupaye bhej do Aarav ko",
])
def test_duplicate_consequential_still_confirms(tmp_path, text):
    panel = make_panel(tmp_path)
    seed(panel, text, state="planning")
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert "Confirm karo" in out["answer"], out
    assert not out.get("duplicate"), out
    assert len(cards(panel)) == 1, cards(panel)
    out = say(panel, "nahi")
    assert out["status"] == "cancelled", out
    assert len(cards(panel)) == 1, cards(panel)


@pytest.mark.parametrize("state", [
    "queued", "running", "verifying", "waiting_approval",
    "paused", "blocked",
])
def test_duplicate_consequential_any_live_state_confirms(
        tmp_path, state):
    panel = make_panel(tmp_path)
    text = "mera report card share kar do kisi ko"
    tid = seed(panel, text, state=state)
    if state == "waiting_approval":
        # approval_id on a card means approval is *pending*,
        # never an already-approved binding for a new request.
        panel.progress._tasks[tid].approval_id = "appr-1"
    out = say(panel, text)
    assert out["status"] == "confirm", (state, out)
    assert not out.get("duplicate"), out


def test_duplicate_dm_still_confirms(tmp_path):
    panel = make_panel(tmp_path)
    text = "message Aarav on whatsapp saying hi"
    seed(panel, text, state="planning")
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert "Aarav" in out["answer"] and "hi" in out["answer"], out
    assert not out.get("duplicate"), out
    assert len(cards(panel)) == 1, cards(panel)


# -- decline / expiry leave no swallowing residue -----------------
def test_duplicate_after_decline_confirms_again(tmp_path):
    panel = make_panel(tmp_path)
    text = "meri salary slip share kar do kisi ko"
    seed(panel, text, state="planning")
    assert say(panel, text)["status"] == "confirm"
    assert say(panel, "nahi")["status"] == "cancelled"
    out = say(panel, text)
    assert out["status"] == "confirm", out
    assert not out.get("duplicate"), out
    out = say(panel, "haan")
    assert out["status"] in (
        "queued", "running", "waiting_approval", "done"), out
    assert not out.get("duplicate"), out


def test_duplicate_after_confirm_expiry(tmp_path):
    panel = make_panel(tmp_path)
    text = "meri chat history share kar do kisi ko"
    seed(panel, text, state="planning")
    assert say(panel, text)["status"] == "confirm"
    real_clock = panel.conversation.clock
    panel.conversation.clock = lambda: real_clock() + 301.0
    try:
        out = say(panel, "haan")
        # Expired confirm releases nothing.
        assert out["status"] == "idle", out
        assert len(cards(panel)) == 1, cards(panel)
        out = say(panel, text)
        assert out["status"] == "confirm", out
        assert not out.get("duplicate"), out
    finally:
        panel.conversation.clock = real_clock


def test_session_isolation_of_pending_confirm(tmp_path):
    panel = make_panel(tmp_path)
    text = "mera report card share kar do kisi ko"
    seed(panel, text, state="planning")
    assert say(panel, text, "s1")["status"] == "confirm"
    # Another session's yes confirms nothing of s1's.
    out = say(panel, "haan", "s2")
    assert out["status"] == "idle", out
    assert len(cards(panel)) == 1, cards(panel)
    # s2 gets its own confirm; declining s1 leaves s2 alive.
    assert say(panel, text, "s2")["status"] == "confirm"
    assert say(panel, "nahi", "s1")["status"] == "cancelled"
    out = say(panel, "haan", "s2")
    assert out["status"] in (
        "queued", "running", "waiting_approval", "done"), out


# -- similar is not identical --------------------------------------
@pytest.mark.parametrize("seeded,new,fragment", [
    ("mera report card share kar do kisi ko",
     "mera report card share kar do principal ko", "principal"),
    ("500 rupaye bhej do Aarav ko",
     "750 rupaye bhej do Aarav ko", "750"),
])
def test_similar_consequential_is_new_confirm(
        tmp_path, seeded, new, fragment):
    panel = make_panel(tmp_path)
    seed(panel, seeded, state="planning")
    out = say(panel, new)
    assert out["status"] == "confirm", out
    assert fragment in out["answer"], out
    assert not out.get("duplicate"), out


@pytest.mark.parametrize("seeded,new", [
    ("open chrome", "open chrome incognito"),
    # Punctuation-joined tokens are different tokens: removing
    # punctuation used to collide these into one goal.
    ("open file report-2026", "open file report2026"),
    # Same goal text, extra constraint slot: the binding is
    # not identical, so the plain card must not swallow it.
    ("chrome kholo", "chrome kholo lekin incognito mat kholo"),
])
def test_similar_nonconsequential_queues_new(
        tmp_path, seeded, new):
    panel = make_panel(tmp_path)
    seed(panel, seeded, state="queued")
    out = say(panel, new)
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out
    assert len(cards(panel)) == 2, cards(panel)


# -- stale / zombie cards never answer ----------------------------
@pytest.mark.parametrize("state,age_s", [
    ("planning", 2 * 3600),
    ("queued", 2 * 3600),
    ("running", 5 * 3600),
    ("waiting_approval", 2 * 3600),
    ("paused", 2 * 3600),
])
def test_stale_card_does_not_dedupe(tmp_path, state, age_s):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome", state=state, age_s=age_s)
    out = say(panel, "open chrome")
    assert not out.get("duplicate"), (state, out)
    assert out["status"] == "queued", out
    assert len(cards(panel)) == 2, cards(panel)


@pytest.mark.parametrize("bad_created", [
    None, "junk", float("nan"), float("inf"),
])
def test_corrupt_timestamp_card_does_not_dedupe(
        tmp_path, bad_created):
    panel = make_panel(tmp_path)
    tid = seed(panel, "open chrome", state="planning")
    panel.progress._tasks[tid].created_at = bad_created
    out = say(panel, "open chrome")
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out


def test_future_timestamp_card_does_not_dedupe(tmp_path):
    panel = make_panel(tmp_path)
    tid = seed(panel, "open chrome", state="planning")
    panel.progress._tasks[tid].created_at = time.time() + 86400
    out = say(panel, "open chrome")
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out


def test_cancelling_card_does_not_dedupe(tmp_path):
    panel = make_panel(tmp_path)
    # create_task refuses to fabricate a cancelling card
    # (nobody requested it); seed queued, then move the
    # card to cancelling as a real cancel request would.
    tid = seed(panel, "open chrome", state="queued")
    panel.progress._tasks[tid].state = "cancelling"
    out = say(panel, "open chrome")
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out
    assert len(cards(panel)) == 2, cards(panel)


def test_cancel_requested_card_does_not_dedupe(tmp_path):
    panel = make_panel(tmp_path)
    tid = seed(panel, "open chrome", state="running")
    panel.progress._tasks[tid].cancel_requested = True
    out = say(panel, "open chrome")
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out


@pytest.mark.parametrize("state", ["done", "killed", "denied"])
def test_terminal_card_never_answers(tmp_path, state):
    panel = make_panel(tmp_path)
    tid = seed(panel, "open chrome", state="queued")
    panel.progress._tasks[tid].state = state
    out = say(panel, "open chrome")
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out


# -- fresh non-consequential dedupe neighbours still work ---------
def test_fresh_identical_nonconsequential_dedupes(tmp_path):
    panel = make_panel(tmp_path)
    assert say(panel, "open chrome")["status"] == "queued"
    out = say(panel, "open chrome")
    assert out.get("duplicate") is True, out
    assert [c["goal"] for c in cards(panel)] == ["open chrome"]


@pytest.mark.parametrize("state", [
    "planning", "queued", "running", "paused",
])
def test_fresh_seeded_card_dedupes(tmp_path, state):
    panel = make_panel(tmp_path)
    seed(panel, "song bajao", state=state)
    out = say(panel, "Song bajao!")
    assert out.get("duplicate") is True, (state, out)
    assert len(cards(panel)) == 1, cards(panel)


# -- concurrency ----------------------------------------------------
def test_concurrent_same_goal_submits_once(tmp_path):
    panel = make_panel(tmp_path)
    submits = []
    lock = threading.Lock()

    def slow_submit(goal):
        with lock:
            submits.append(goal)
        time.sleep(0.25)
        panel.progress.create_task(
            goal, kind="operator", state="queued")
        return {"status": "queued", "result": "fake"}

    panel.conversation.submit_task = slow_submit
    barrier = threading.Barrier(2)
    outs = []

    def worker(session):
        barrier.wait(timeout=10)
        outs.append(say(panel, "open chrome", session))

    threads = [threading.Thread(target=worker, args=(s,))
               for s in ("s1", "s2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(outs) == 2, outs
    assert submits == ["open chrome"], submits
    assert sorted(bool(o.get("duplicate")) for o in outs) == \
        [False, True], outs


def test_concurrent_same_consequential_both_confirm(tmp_path):
    panel = make_panel(tmp_path)
    text = "mera report card share kar do kisi ko"
    seed(panel, text, state="planning")
    barrier = threading.Barrier(2)
    outs = {}

    def worker(session):
        barrier.wait(timeout=10)
        outs[session] = say(panel, text, session)

    threads = [threading.Thread(target=worker, args=(s,))
               for s in ("s1", "s2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert {s: o["status"] for s, o in outs.items()} == \
        {"s1": "confirm", "s2": "confirm"}, outs
    assert len(cards(panel)) == 1, cards(panel)
    assert say(panel, "nahi", "s1")["status"] == "cancelled"
    assert say(panel, "nahi", "s2")["status"] == "cancelled"
    assert len(cards(panel)) == 1, cards(panel)
