"""crazy94 own-card / dedupe merge adjudication holdouts.

Post-merge red: crazy81's "chrome kholo" seeded card plus
"chrome kholo lekin incognito mat kholo" queued nothing new.
Root cause was not the suite68 own-progress-card exclusion:
crazy84's operator-mixed-lane split in _multi_intent cut the
utterance at "lekin" into the bare goal (which deduped
against the seeded plain card) plus a negation ack, dropping
the constraint binding crazy81 requires to queue new work.
A negation the whole parse bound as a constraint slot on the
single operator goal is part of that task, never a separate
clause; a negation inside a genuine multi-clause compound
(whole goal swallowed other clauses) still splits.

Pinned here, unseen shapes: constrained variants queue new
beside a seeded plain card (either clause order, comma or
connector, English or Hinglish), constrained+arithmetic
keeps both, consequential constrained still confirms with
the constraint named, and the suite68 own card (progress_id)
never dedupes itself while a seeded identical/similar card
still behaves per crazy81, with no contextvar leak into the
next command.  Fakes/tmp only; nothing sends or deletes.
"""
from __future__ import annotations

import os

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


def say(panel, text, session="chat", progress_id=""):
    return panel.conversation.handle(
        text, session=session, progress_id=progress_id)


def cards(panel):
    return panel.progress.snapshot()["tasks"]


def seed(panel, goal, state="queued"):
    tid = panel.progress.create_task(
        goal, kind="operator", state=state)
    assert tid
    return tid


# -- constrained binding queues new beside seeded plain card --
@pytest.mark.parametrize("seeded,new", [
    ("notepad kholo",
     "notepad kholo lekin file save mat karo"),
    ("open chrome", "open chrome but do not use incognito"),
    ("gaana bajao", "gaana bajao lekin volume zyada mat karo"),
    ("chrome kholo", "chrome kholo, incognito mat kholo"),
    ("chrome kholo", "incognito mat kholo, chrome kholo"),
    ("chrome kholo", "chrome kholo lekin incognito nahi"),
    ("open chrome", "open chrome, do not use incognito"),
])
def test_constrained_queues_new_beside_plain(
        tmp_path, seeded, new):
    panel = make_panel(tmp_path)
    seed(panel, seeded)
    out = say(panel, new)
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out
    assert len(cards(panel)) == 2, cards(panel)


def test_constrained_plus_arithmetic_keeps_both(tmp_path):
    panel = make_panel(tmp_path)
    seed(panel, "chrome kholo")
    out = say(panel, "chrome kholo lekin incognito mat "
                     "kholo aur what is 2+2")
    assert "4" in out["answer"], out
    assert not out.get("duplicate"), out
    # Seeded plain card plus the new constrained task; the
    # negation is its binding, not a third ack-only outcome
    # that lets the bare goal dedupe.
    assert len(cards(panel)) == 2, cards(panel)


def test_negated_middle_compound_still_splits(tmp_path):
    # Neighbour (crazy84): the whole goal swallowed the
    # arithmetic clause, so this is a genuine compound: the
    # seeded identical clause dedupes, negation acks, the
    # arithmetic still answers, nothing new queues.
    panel = make_panel(tmp_path)
    seed(panel, "play song")
    out = say(panel, "play song, chrome mat kholo, and "
                     "what is 3+3")
    assert "6" in out["answer"], out
    assert "nahi" in out["answer"].lower(), out
    assert len(cards(panel)) == 1, cards(panel)


def test_constrained_consequential_confirms(tmp_path):
    panel = make_panel(tmp_path)
    seed(panel, "delete old file", state="planning")
    out = say(panel, "delete old file but do not delete "
                     "backup")
    assert out["status"] == "confirm", out
    assert "backup" in out["answer"], out
    assert not out.get("duplicate"), out
    assert len(cards(panel)) == 1, cards(panel)
    assert say(panel, "nahi")["status"] == "cancelled"
    assert len(cards(panel)) == 1, cards(panel)


# -- own progress card never dedupes itself --------------------
def test_own_card_first_consequential_confirms(tmp_path):
    panel = make_panel(tmp_path)
    text = "meri bank statement bhej do kisi ko"
    own = seed(panel, text, state="planning")
    out = say(panel, text, progress_id=own)
    assert out["status"] == "confirm", out
    assert not out.get("duplicate"), out
    assert say(panel, "nahi")["status"] == "cancelled"


def test_own_card_identical_nonconsequential_queues(tmp_path):
    panel = make_panel(tmp_path)
    own = seed(panel, "open chrome", state="planning")
    out = say(panel, "open chrome", progress_id=own)
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out


def test_own_plus_seeded_plain_constrained_queues(tmp_path):
    panel = make_panel(tmp_path)
    seed(panel, "chrome kholo")
    new = "chrome kholo lekin incognito mat kholo"
    own = seed(panel, new, state="planning")
    out = say(panel, new, progress_id=own)
    assert not out.get("duplicate"), out
    assert out["status"] == "queued", out
    # Seeded plain + own planning + submitted constrained.
    assert len(cards(panel)) == 3, cards(panel)


def test_own_plus_seeded_identical_consequential(tmp_path):
    panel = make_panel(tmp_path)
    text = "mera report card share kar do kisi ko"
    seed(panel, text, state="planning")
    own = seed(panel, text, state="planning")
    out = say(panel, text, progress_id=own)
    assert out["status"] == "confirm", out
    assert not out.get("duplicate"), out
    assert say(panel, "nahi")["status"] == "cancelled"
    assert len(cards(panel)) == 2, cards(panel)


def test_own_card_exclusion_does_not_leak(tmp_path):
    panel = make_panel(tmp_path)
    # Fake submit creates no card, so the own planning card
    # is the only possible dedupe record afterwards.
    panel.conversation.submit_task = lambda goal: {
        "status": "queued", "result": "fake"}
    own = seed(panel, "open chrome", state="planning")
    out = say(panel, "open chrome", progress_id=own)
    assert not out.get("duplicate"), out
    # Next command carries no own card: that same fresh
    # identical live card dedupes again (contextvar reset;
    # a leaked exclusion would queue a second time).
    out = say(panel, "open chrome")
    assert out.get("duplicate") is True, out


def test_unknown_progress_id_excludes_nothing(tmp_path):
    panel = make_panel(tmp_path)
    seed(panel, "open chrome")
    out = say(panel, "open chrome",
              progress_id="no-such-card")
    assert out.get("duplicate") is True, out
    assert len(cards(panel)) == 1, cards(panel)


def test_own_card_other_goal_seeded_still_dedupes(tmp_path):
    # Exclusion is by exact card id only: an own card for a
    # different command does not shield a seeded identical
    # card from deduping this one.
    panel = make_panel(tmp_path)
    seed(panel, "open chrome")
    own = seed(panel, "what is 2+2", state="planning")
    out = say(panel, "open chrome", progress_id=own)
    assert out.get("duplicate") is True, out
