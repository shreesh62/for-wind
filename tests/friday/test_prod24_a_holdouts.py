"""prod24-a holdouts: boot/state final-output audit.

Residuals from prod23, reproduced on 6f5a8d16 first:
(1) Doctor detail capped notice text: >20 degraded
    notices (or one junk entry beside real ones) read
    as generic "corrupt facts" with every notice hidden;
    long notice lists were cut at 400 chars with a bare
    ellipsis, silently dropping whole notices; an
    unwritable profile / install error hid the notices
    entirely.
(2) Kernel event-log corrupt lines surfaced via replay
    count only: boot never replayed, restore never
    degraded, health said ok over lost history, and the
    panel showed no notice (verified on a real panel +
    _build_kernel boot).

Plus unseen restart shapes: scheduler/toast/memory
survive restart, corrupt shapes quarantine exactly
once, offline drill stays honest.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _install(notices, **extra):
    from friday.hardening.doctor import doctor_report
    report = doctor_report(install={
        "kind": "source", "profile_writable": True,
        "degraded_notices": notices, **extra})
    return [c for c in report["checks"]
            if c["name"] == "install"][0]


# -- doctor notice cap ---------------------------------------

def test_doctor_many_notices_counted_not_hidden():
    notices = [f"store{i}.db was corrupt and reset"
               for i in range(25)]
    check = _install(notices)
    assert check["status"] == "warn"
    assert "25 notice(s)" in check["detail"]
    assert "store0.db" in check["detail"]
    assert "more notice(s) not shown" in check["detail"]
    assert "corrupt, so Jarvis cannot confirm" \
        not in check["detail"]
    assert len(check["detail"]) <= 400


def test_doctor_junk_entry_never_hides_real_notices():
    check = _install(
        ["memory.db was corrupt and reset", None, 42, "  "])
    assert check["status"] == "warn"
    assert "4 notice(s)" in check["detail"]
    assert "memory.db was corrupt" in check["detail"]
    assert "3 corrupt notice entries" in check["detail"]


def test_doctor_one_huge_notice_truncation_named():
    check = _install(["x" * 5000])
    assert check["status"] == "warn"
    assert "1 notice(s)" in check["detail"]
    assert "\u2026" in check["detail"]
    assert len(check["detail"]) <= 400


def test_doctor_detail_truncation_names_its_size():
    from friday.hardening.doctor import _check
    check = _check("install", "warn", "y" * 900)
    assert len(check["detail"]) <= 400
    assert "[truncated: 900 chars total" in check["detail"]


def test_doctor_unwritable_and_error_keep_notice_count():
    notices = ["a.db reset", "b.db reset"]
    fail = _install(notices, profile_writable=False)
    assert fail["status"] == "fail"
    assert "2 notice(s)" in fail["detail"]
    err = _install(notices, error="boom")
    assert err["status"] == "warn"
    assert "2 notice(s)" in err["detail"]


def test_doctor_clean_install_still_ok():
    check = _install([])
    assert check["status"] == "ok"
    assert "degraded" not in check["detail"]


# -- kernel event log ----------------------------------------

def _kernel(tmp_path, lines):
    from friday.kernel.kernel import CognitiveKernel
    path = tmp_path / "events.jsonl"
    path.write_text("".join(lines), encoding="utf-8")
    return CognitiveKernel(store_path=str(path)), path


def test_kernel_boot_corrupt_log_degraded_exactly_once(
        tmp_path):
    kernel, path = _kernel(tmp_path, [
        '{"bad json\n',
        '{"x":1,"x":2}\n',          # duplicate key
        '["not","an","event"]\n',   # wrong type
    ])
    kernel.start()
    try:
        health = kernel.health()
        assert health["status"] == "degraded"
        reasons = [r for r in health["degraded_reasons"]
                   if r.startswith("event_log_lines_skipped")]
        assert reasons == ["event_log_lines_skipped=3"]
        # Repeated health polls never duplicate it.
        kernel.health()
        kernel.health()
        reasons = [r for r in kernel.health()
                   ["degraded_reasons"]
                   if r.startswith("event_log")]
        assert len(reasons) == 1
        # Log preserved in place, valid appends still land.
        assert path.read_text(encoding="utf-8").count("\n") >= 3
    finally:
        kernel.shutdown()
    # Restart over the same damaged log degrades again
    # (new boot, new notice), still exactly once.
    kernel2, _ = _kernel(tmp_path, [])
    # _kernel rewrote the file; restore damage first.
    path.write_text('{"bad\n', encoding="utf-8")
    from friday.kernel.kernel import CognitiveKernel
    kernel2 = CognitiveKernel(store_path=str(path))
    kernel2.start()
    try:
        assert kernel2.health()["status"] == "degraded"
        assert "event_log_lines_skipped=1" in \
            kernel2.health()["degraded_reasons"]
    finally:
        kernel2.shutdown()


def test_kernel_clean_log_boots_ok_and_goals_survive(
        tmp_path):
    from friday.kernel.kernel import CognitiveKernel
    path = tmp_path / "events.jsonl"
    kernel = CognitiveKernel(store_path=str(path))
    kernel.start()
    goal_id = kernel.submit_goal("remember this")
    checkpoint = kernel.checkpoint()
    kernel.shutdown()
    kernel2 = CognitiveKernel(store_path=str(path))
    kernel2.restore(checkpoint)
    kernel2.start()
    try:
        assert kernel2.health()["status"] == "ok", \
            kernel2.health()
        assert goal_id in [g["id"] for g in
                           kernel2.query_goals()]
    finally:
        kernel2.shutdown()


def test_kernel_restore_corrupt_lines_degrade(tmp_path):
    from friday.kernel.kernel import CognitiveKernel
    path = tmp_path / "events.jsonl"
    kernel = CognitiveKernel(store_path=str(path))
    kernel.start()
    kernel.submit_goal("g")
    checkpoint = kernel.checkpoint()
    kernel.shutdown()
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"torn\n{"torn2\n')
    kernel2 = CognitiveKernel(store_path=str(path))
    kernel2.restore(checkpoint)
    health = kernel2.health()
    assert health["status"] == "degraded"
    assert "event_log_lines_skipped=2" in \
        health["degraded_reasons"]
    # Second restore: still exactly one such reason.
    kernel2.restore(checkpoint)
    reasons = [r for r in kernel2.health()
               ["degraded_reasons"]
               if r.startswith("event_log_lines_skipped")]
    assert reasons == ["event_log_lines_skipped=2"]


def test_kernel_wrong_type_log_degraded_not_crash(tmp_path):
    from friday.kernel.kernel import CognitiveKernel
    path = tmp_path / "events.jsonl"
    path.mkdir()
    (path / "keep.txt").write_text("keepme", encoding="utf-8")
    kernel = CognitiveKernel(store_path=str(path))
    kernel.start()
    try:
        health = kernel.health()
        assert health["status"] == "degraded"
        # prod31-a: the wrong-type log heals aside
        # (contents preserved in the quarantine copy)
        # and restarts empty, still degraded this boot
        # for the lost history.
        assert any(r.startswith("event_log_recovered")
                   for r in health["degraded_reasons"])
        copies = list(tmp_path.glob(
            "events.jsonl.corrupt-*"))
        assert len(copies) == 1
        assert (copies[0] / "keep.txt").read_text(
            encoding="utf-8") == "keepme"
    finally:
        kernel.shutdown()


def test_panel_collect_event_log_notice_exactly_once(
        tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.events.store import EventStore
    panel = PanelState.__new__(PanelState)
    panel.degraded_notices = []
    stores = []
    for name in ("events.jsonl", "other.jsonl"):
        path = tmp_path / name
        path.write_text('{"bad\n', encoding="utf-8")
        store = EventStore(str(path))
        assert store.scan_corrupt() == 1
        stores.append(store)
    panel._collect_quarantine_notices(extra=stores)
    panel._collect_quarantine_notices(extra=stores)
    # Distinct logs never suppress each other; repeats
    # never duplicate.
    assert len(panel.degraded_notices) == 2
    joined = "\n".join(panel.degraded_notices)
    assert "events.jsonl had 1 corrupt" in joined
    assert "other.jsonl had 1 corrupt" in joined


def test_real_panel_kernel_boot_corrupt_log_visible(
        tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.api.server import _build_kernel
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name="Hal",
                       autonomy_preset="limitless"))
    folder = store.profile_dir("Hal")
    panel = PanelState(store=ProfileStore(root))
    panel.close()
    kernel_dir = folder / "kernel-memory"
    kernel_dir.mkdir(exist_ok=True)
    (kernel_dir / "events.jsonl").write_text(
        '{"bad\n{"x":1,"x":2}\n', encoding="utf-8")
    panel = PanelState(store=ProfileStore(root))
    kernel = None
    try:
        kernel = _build_kernel(panel, panel.memory)
        assert kernel.health()["status"] == "degraded"
        notices = [n for n in panel.degraded_notices
                   if "events.jsonl" in n]
        assert len(notices) == 1, panel.degraded_notices
        assert "2 corrupt" in notices[0]
        install = [c for c in panel.doctor_view()["checks"]
                   if c["name"] == "install"][0]
        assert install["status"] == "warn"
        assert "notice(s)" in install["detail"]
        assert "events.jsonl" in install["detail"]
    finally:
        if kernel is not None:
            kernel.shutdown()
        panel.close()


# -- restart survival: scheduler / toast / memory ------------

def test_scheduler_job_survives_restart_runs_once(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    now, ran = [1_700_000_000.0], []

    def make():
        gate = ProfileGate(Profile(
            user_name="T", autonomy_preset="limitless"))
        return Scheduler(
            tmp_path, gate,
            runner=lambda job: ran.append(job.goal)
            or {"status": "done"},
            clock=lambda: now[0])

    sched = make()
    sched.create(Job(goal="once-job", kind="once",
                     run_at=now[0] + 60))
    sched.close()
    now[0] += 61
    sched = make()
    sched.run_due(now[0])
    sched.run_due(now[0] + 10)
    assert ran == ["once-job"]
    sched.close()
    sched = make()
    sched.run_due(now[0] + 100)
    assert ran == ["once-job"]  # never replays after restart
    sched.close()


def test_toast_queue_survives_restart_exactly_once(tmp_path):
    from friday.toast import ToastLane
    queue = tmp_path / "deferred-toasts.json"
    lane = ToastLane(queue_path=queue, paused_fn=lambda: True)
    lane.send("held title", "held body")
    assert lane.deferred_count == 1
    lane2 = ToastLane(queue_path=queue,
                      paused_fn=lambda: True)
    assert lane2.persistence_error == ""
    assert lane2.deferred_count == 1
    assert lane2._deferred == [("held title", "held body")]


def test_toast_wrong_type_queue_quarantined_once(tmp_path):
    from friday.toast import ToastLane
    queue = tmp_path / "deferred-toasts.json"
    queue.mkdir()
    (queue / "keep.txt").write_text("keepme", encoding="utf-8")
    lane = ToastLane(queue_path=queue)
    assert lane.persistence_error
    kept = [p for p in tmp_path.glob(
        "deferred-toasts.json.corrupt-*")
        if (p / "keep.txt").exists()]
    assert kept
    # Next boot is clean: no second quarantine, no error.
    lane2 = ToastLane(queue_path=queue)
    assert lane2.persistence_error == ""
    assert len(list(tmp_path.glob(
        "deferred-toasts.json.corrupt-*"))) == 1


def test_memory_duplicate_key_tier_quarantined_once(
        tmp_path):
    from friday.memory.failure_memory import FailureMemory
    path = tmp_path / "failure_memory.json"
    path.write_bytes(b'[{"a":1,"a":2}]')
    tier = FailureMemory(store_path=str(path))
    assert tier._store.quarantined
    kept = list(tmp_path.glob("failure_memory.json.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_bytes() == b'[{"a":1,"a":2}]'
    tier2 = FailureMemory(store_path=str(path))
    assert not tier2._store.quarantined
    assert len(list(tmp_path.glob(
        "failure_memory.json.corrupt-*"))) == 1


def test_offline_drill_honest_without_local_model():
    from friday.hardening.core import offline_drill
    drill = offline_drill(local_model=False,
                          queue_available=False)
    works = {c["capability"]: c["works"]
             for c in drill["checks"]}
    assert works["profile memory recall"] is True
    assert works["local model reasoning"] is False
    assert works["free-tier cloud models"] is False
    assert "queue" in drill["summary"]
    from friday.hardening.doctor import doctor_report
    report = doctor_report(local_model=False)
    offline = [c for c in report["checks"]
               if c["name"] == "offline_drill"][0]
    assert offline["status"] in ("ok", "warn")
    assert "offline" in offline["detail"].lower()
