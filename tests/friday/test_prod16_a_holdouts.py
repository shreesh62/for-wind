"""prod16-a holdouts: boot/state beyond prod15-a.

Unseen shapes, reproduced first on 8f53a8bf, final end
states only:

(1) Toast final governor passes ended on the presence
    probe: a toggle/pause landing during the second
    pass's probe itself surfaced behind the refusal
    (prod15 residual).
(2) Scheduler claim was not occurrence-exact: a tick
    that read candidates then waited while a peer ran
    and advanced the job, edited its goal, or put it
    in retry backoff claimed the new row when the
    peer's lease cleared -- tomorrow's occurrence
    fired today, the old goal ran after the edit,
    backoff was ignored.
(3) Scheduler hard-kill was at-least-once: a claim
    whose process died mid-run refired on lease expiry,
    duplicating a side effect that may already have
    landed, silently (prod15 residual).
(4) Active-pointer legacy bare slug was ambiguous
    under slug collision with no way to record which
    folder was meant (prod15 residual).

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _scheduler(root, now, ran=None, outcome=None,
               lease=None):
    from friday.brain.scheduler import Scheduler
    from friday.profile.model import Profile
    from friday.profile import ProfileGate
    profile = Profile(
        user_name="T", autonomy_preset="limitless")
    kwargs = {}
    if lease is not None:
        kwargs["claim_lease_seconds"] = lease
    return Scheduler(
        root, ProfileGate(profile),
        runner=lambda job: (ran.append(job.goal)
                            if ran is not None else None)
        or (outcome or {"status": "done"}),
        clock=lambda: now[0], **kwargs)


# --------------------------------- toast last-read flip
@pytest.mark.parametrize("mode", ["toggle", "pause", "kill"])
def test_toast_flip_in_last_presence_probe(tmp_path, mode):
    from friday.toast import ToastLane
    enabled = [True]
    paused = [False]
    killed = [False]
    sent = []
    calls = [0]

    class Snap:
        quiet = False

    def presence():
        calls[0] += 1
        if calls[0] == 4:
            # Refusal lands during the final pass's own
            # presence probe, the last read of the old
            # governor order.
            if mode == "toggle":
                enabled[0] = False
            elif mode == "pause":
                paused[0] = True
            else:
                killed[0] = True
        return Snap()

    lane = ToastLane(
        enabled_fn=lambda: enabled[0],
        kill_fn=lambda: killed[0],
        paused_fn=lambda: paused[0],
        presence_fn=presence,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"),
        queue_path=tmp_path / "toast.json")
    result = lane.send("Hi", "body")
    assert sent == []
    assert result.status == (
        "disabled" if mode == "toggle" else "deferred")


def test_toast_flip_during_app_id_read(tmp_path):
    from friday.toast import ToastLane
    enabled = [True]
    sent = []

    def app_id():
        enabled[0] = False
        return "Some.App"

    lane = ToastLane(
        enabled_fn=lambda: enabled[0],
        paused_fn=lambda: False,
        app_id_fn=app_id,
        backend=lambda t, b, a: sent.append(t)
        or (True, "submitted ok"),
        queue_path=tmp_path / "toast.json")
    assert lane.send("Hi", "body").status == "disabled"
    assert sent == []


# --------------------------- scheduler stale-candidate claim
def test_stale_tick_no_early_next_occurrence(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    first = _scheduler(tmp_path, now, ran)
    second = _scheduler(tmp_path, now, ran)
    job = first.create(Job(
        goal="daily job", kind="daily", daily_time="09:00"))
    now[0] = first.get(job.id).next_run + 10
    original = second._validate_runnable
    fired = []

    def peer_runs_first(candidate):
        if not fired:
            fired.append(True)
            # Peer tick runs and advances the job while
            # this tick still holds its stale candidate.
            first.run_due(now[0])
        return original(candidate)

    second._validate_runnable = peer_runs_first
    results = second.run_due(now[0])
    assert ran == ["daily job"]
    assert [r["status"] for r in results] == [
        "claimed_elsewhere"]
    assert first.get(job.id).next_run > now[0] + 3600
    first.close()
    second.close()


def test_stale_tick_no_old_goal_after_edit(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    first = _scheduler(tmp_path, now, ran)
    second = _scheduler(tmp_path, now, ran)
    job = first.create(Job(
        goal="old goal", kind="once", run_at=now[0] + 60))
    now[0] += 61
    original = second._validate_runnable
    edited = []

    def peer_edits_first(candidate):
        if not edited:
            edited.append(True)
            first.update(job.id, goal="new goal")
        return original(candidate)

    second._validate_runnable = peer_edits_first
    results = second.run_due(now[0])
    assert ran == []
    assert [r["status"] for r in results] == [
        "claimed_elsewhere"]
    # Next tick runs the edited job, exactly once.
    assert [r["status"] for r in second.run_due(now[0])] \
        == ["done"]
    assert ran == ["new goal"]
    first.close()
    second.close()


def test_stale_tick_respects_peer_backoff(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    first = _scheduler(
        tmp_path, now, ran,
        outcome={"status": "error", "detail": "boom"})
    second = _scheduler(tmp_path, now, ran)
    job = first.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    now[0] += 61
    original = second._validate_runnable
    fired = []

    def peer_fails_first(candidate):
        if not fired:
            fired.append(True)
            first.run_due(now[0])  # error -> retry backoff
        return original(candidate)

    second._validate_runnable = peer_fails_first
    results = second.run_due(now[0])
    assert ran == ["once job"]  # only the peer attempt
    assert [r["status"] for r in results] == [
        "claimed_elsewhere"]
    assert first.get(job.id).retry_after > now[0]
    first.close()
    second.close()


# --------------------------- scheduler hard-kill outcome
def test_hard_kill_once_landed_unknown_no_refire(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    def dying(job):
        ran.append(job.goal)
        raise SystemExit("hard kill mid-run")
    sched = _scheduler(tmp_path, now, ran, lease=10)
    sched.runner = dying
    job = sched.create(Job(
        goal="once job", kind="once", run_at=now[0] + 60))
    # Side effect, then hard kill: no outcome is ever
    # recorded for this attempt.
    with pytest.raises(SystemExit):
        sched.run_due(now[0] + 61)
    sched.close()
    sched = _scheduler(tmp_path, now, ran, lease=10)
    # Lease still live: claimed elsewhere, no duplicate.
    assert [r["status"] for r in sched.run_due(now[0] + 65)] \
        == ["claimed_elsewhere"]
    # Lease expired: landed-unknown, visibly, no refire.
    results = sched.run_due(now[0] + 72)
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["once job"]
    after = sched.get(job.id)
    assert after.status == "done"
    assert after.last_status == "landed_unknown"
    assert any("outcome unknown" in n["title"]
               for n in sched.notifications())
    assert sched.run_due(now[0] + 73) == []
    sched.close()


def test_hard_kill_recurring_advances_once(tmp_path):
    from friday.brain.scheduler import Job
    now = [1_700_000_000.0]
    ran = []
    def dying(job):
        ran.append(job.goal)
        raise SystemExit("hard kill mid-run")
    sched = _scheduler(tmp_path, now, ran, lease=10)
    sched.runner = dying
    job = sched.create(Job(
        goal="daily job", kind="daily", daily_time="09:00",
        max_runs=1))
    due = sched.get(job.id).next_run
    with pytest.raises(SystemExit):
        sched.run_due(due + 1)
    sched.close()
    sched = _scheduler(tmp_path, now, ran, lease=10)
    results = sched.run_due(due + 12)
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["daily job"]
    after = sched.get(job.id)
    # The unknown attempt consumes the max_runs bound.
    assert after.status == "done"
    assert after.runs_done == 1
    sched.close()


def test_hard_kill_watcher_consumes_change_once(tmp_path):
    from friday.brain.scheduler import Job
    watched = tmp_path / "watched.txt"
    watched.write_text("v1", encoding="utf-8")
    now = [1_700_000_000.0]
    ran = []
    def dying(job):
        ran.append(job.goal)
        raise SystemExit("hard kill mid-run")
    sched = _scheduler(tmp_path, now, ran, lease=10)
    sched.runner = dying
    job = sched.create(Job(
        goal="watch job", kind="watch_file",
        watch_path=str(watched)))
    watched.write_text("v2 changed", encoding="utf-8")
    with pytest.raises(SystemExit):
        sched.run_due(now[0])
    sched.close()
    sched = _scheduler(tmp_path, now, ran, lease=10)
    results = sched.run_due(now[0] + 11)
    assert [r["status"] for r in results] == ["landed_unknown"]
    assert ran == ["watch job"]
    # Change consumed: no refire on the next tick.
    assert sched.run_due(now[0] + 12) == []
    sched.close()


# --------------------------- active pointer legacy slug
def test_legacy_ambiguous_pointer_migrates_with_warning(
        tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="A B"))
    hashed = store.create(Profile(user_name="a-b")).name
    assert hashed != "a-b"
    # Legacy bare slug: folder "a-b" (A B) or display
    # name "a-b" (hashed folder)? Folder-exact wins,
    # visibly, and the pointer migrates unambiguous.
    (root / "active-profile.txt").write_text(
        "a-b", encoding="utf-8")
    assert store.active_profile() == "a-b"
    assert "ambiguous" in store.active_pointer_error
    assert (root / "active-profile.txt").read_text(
        encoding="utf-8") == "folder:a-b"
    assert store.load_boot_reference(
        store.active_profile()).user_name == "A B"
    assert store.active_pointer_error == ""
    # Switching to the twin records its exact folder;
    # no ambiguity remains on later boots.
    store.set_active("a-b")
    assert (root / "active-profile.txt").read_text(
        encoding="utf-8") == f"folder:{hashed}"
    assert store.active_profile() == hashed
    assert store.load_boot_reference(hashed).user_name \
        == "a-b"
    assert store.active_pointer_error == ""


def test_legacy_unambiguous_pointer_migrates_silently(
        tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="Alice"))
    store.create(Profile(user_name="Bob"))
    (root / "active-profile.txt").write_text(
        "alice", encoding="utf-8")
    assert store.active_profile() == "alice"
    assert store.active_pointer_error == ""
    assert (root / "active-profile.txt").read_text(
        encoding="utf-8") == "folder:alice"
    # A prefixed pointer at a missing folder refuses
    # visibly instead of resolving a display twin.
    (root / "active-profile.txt").write_text(
        "folder:ghost", encoding="utf-8")
    assert store.active_profile() is None
    assert "ghost" in store.active_pointer_error


def test_panel_legacy_ambiguous_boot_notice_once(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="A B"))
    store.create(Profile(user_name="a-b"))
    (root / "active-profile.txt").write_text(
        "a-b", encoding="utf-8")
    panel = PanelState(store=ProfileStore(root))
    assert panel.profile.user_name == "A B"
    assert any("ambiguous" in notice
               for notice in panel.degraded_notices)
    panel.scheduler.close()
    panel = PanelState(store=ProfileStore(root))
    assert panel.profile.user_name == "A B"
    assert not any("ambiguous" in notice
                   for notice in panel.degraded_notices)
    panel.scheduler.close()
