"""Fixes24 integration holdouts: cross-boundary scheduler/daemon.

Lock-lost surfacing, per-loop first-tick delay, and the
JARVIS_PROFILE_DIR pin actually being consumed. Fake panel /
tmp profiles only; no PC, voice never started.
"""
import os
import threading
from types import SimpleNamespace

os.environ.setdefault("JARVIS_DRY_RUN", "1")

from friday.daemon.core import JarvisDaemon  # noqa: E402
from friday.daemon.supervisor import LoopSupervisor  # noqa: E402


def _panel(tmp_path):
    return SimpleNamespace(
        profile_dir=tmp_path, paused=False,
        kill=SimpleNamespace(tripped=False),
        tasks={}, approvals={},
        orb_state=SimpleNamespace(value="idle"),
        scheduler=SimpleNamespace(
            run_due=lambda: [],
            active_summary=lambda: {"count": 0},
            has_watchers=lambda: False,
            list=lambda include_done=False: [],
            notifications=lambda unread_only=False: []),
        heartbeat=SimpleNamespace(beat=lambda: None),
        voice_loop=SimpleNamespace(
            stop=lambda: {"status": "stopped"}),
        profile=SimpleNamespace(settings={}))


def test_first_delay_zero_ticks_at_once_on_delayed_start():
    ticked = threading.Event()
    sup = LoopSupervisor()
    sup.add("due", ticked.set, 60.0, first_delay_s=0.0)
    sup.start(first_tick_delay=True)
    try:
        assert ticked.wait(2.0) is True, "due loop waited a full interval"
    finally:
        assert sup.stop(timeout=2.0) is True


def test_default_first_delay_still_waits_interval():
    ticked = threading.Event()
    sup = LoopSupervisor()
    sup.add("slow", ticked.set, 60.0)
    sup.start(first_tick_delay=True)
    try:
        assert ticked.wait(0.25) is False
        assert sup.loops["slow"].next_run is not None
    finally:
        assert sup.stop(timeout=2.0) is True


def test_daemon_loops_due_at_boot_maintenance_deferred(tmp_path):
    daemon = JarvisDaemon(_panel(tmp_path),
                          state_dir=tmp_path / "d")
    loops = daemon.supervisor.loops
    for name in ("scheduler", "watchers", "heartbeat",
                 "control"):
        assert loops[name].first_delay_s == 0.0, name
    assert loops["maintenance"].first_delay_s == 60.0


def test_lock_lost_surfaces_as_degraded_tick(tmp_path):
    daemon = JarvisDaemon(_panel(tmp_path),
                          state_dir=tmp_path / "d")
    daemon.lock.acquire()
    try:
        daemon._heartbeat_owned = True
        # Another holder replaces the lock file under us.
        lock_path = tmp_path / "d" / "daemon.lock"
        lock_path.unlink()
        lock_path.write_text("{}", encoding="utf-8")
        daemon._heartbeat_tick()
        status = daemon.status()
        assert daemon.lock.lost
        assert "heartbeat" in status["tick_errors"]
        assert status["health"] == "degraded"
        assert any("heartbeat" in reason
                   for reason in status["degraded_reasons"])
    finally:
        daemon.lock.release()


def test_lock_not_held_by_design_is_not_a_failure(tmp_path):
    daemon = JarvisDaemon(_panel(tmp_path),
                          state_dir=tmp_path / "d")
    daemon._heartbeat_tick()
    assert "heartbeat" not in daemon.status()["tick_errors"]


def _two_profiles(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="Alpha"), make_active=True)
    store.create(Profile(user_name="Beta"), make_active=False)
    assert store.active_profile() == "alpha"
    return store


def test_profile_dir_pin_beats_active_pointer(tmp_path,
                                              monkeypatch):
    _two_profiles(tmp_path)
    monkeypatch.setenv("JARVIS_PROFILE_DIR",
                       str(tmp_path / "beta"))
    from friday.profile.store import ProfileStore
    pinned = ProfileStore()
    assert pinned.root == tmp_path
    assert pinned.active_profile() == "beta"
    assert pinned.pin_error == ""


def test_explicit_root_store_ignores_pin(tmp_path, monkeypatch):
    _two_profiles(tmp_path)
    monkeypatch.setenv("JARVIS_PROFILE_DIR",
                       str(tmp_path / "beta"))
    from friday.profile.store import ProfileStore
    isolated = ProfileStore(tmp_path)
    assert isolated.active_profile() == "alpha"


def test_broken_pin_recorded_not_silent(tmp_path, monkeypatch):
    _two_profiles(tmp_path)
    monkeypatch.setenv("JARVIS_PROFILE_DIR",
                       str(tmp_path / "ghost"))
    from friday.profile.store import ProfileStore
    store = ProfileStore()
    assert store.pin_error
    assert store.active_profile() == "alpha"


def test_server_lock_uses_pinned_profile(tmp_path, monkeypatch,
                                         tmp_path_factory):
    _two_profiles(tmp_path)
    other = tmp_path_factory.mktemp("other-root")
    monkeypatch.setenv("JARVIS_PROFILE_DIR",
                       str(tmp_path / "beta"))
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(other))
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    from friday.api.server import _acquire_instance_lock
    lock, error, _notices = _acquire_instance_lock()
    try:
        assert error == ""
        assert lock is not None and lock.held
        assert (tmp_path / "beta" / "daemon"
                / "daemon.lock").exists()
    finally:
        if lock is not None:
            lock.release()


def test_cli_run_refuses_profile_dir_without_profile(tmp_path):
    from friday.daemon.__main__ import main
    assert main(["run", "--profile-dir",
                 str(tmp_path / "nope")]) == 2


def test_cli_run_missing_profile_never_serves(tmp_path,
                                              monkeypatch):
    import friday.api.server as server
    called = []
    monkeypatch.setattr(server, "main",
                        lambda argv=None: called.append(argv))
    from friday.daemon.__main__ import main
    assert main(["run", "--profile-dir", str(tmp_path)]) == 2
    assert called == []
