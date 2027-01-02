"""Run70 holdouts: stop selectivity/completeness, voice
cancel path, human takeover yield, slow-path stale input,
child termination/orphans, silent-room echo.

Unseen names/geometry; production code has no test logic.
Voice stays OFF: nothing here enables listening.
"""
from __future__ import annotations

import contextlib
import os
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from friday.human.perception import Element
from friday.human.pointer_layout import animate_pointer
from friday.human.realtime import Intent, RealtimeLoop, RecordingBackend
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.kill_control import begin_kill, finish_kill
from friday.overlay.progress import ProgressTracker
from friday.profile.model import Profile
from friday.voice.pipeline import BARGE_FRAMES, VoicePipeline
from friday.voice.preview import (
    cancel_preview, preview_coordinator, speaker_interrupt)
from friday.voice.streaming import InterruptibleSpeaker

LOUD = struct.pack("<512h", *([8000] * 512))
QUIET_SPEECH = struct.pack("<512h", *([300] * 512))
SILENT = b"\x00\x00" * 512


def _speaker(played, gate=None, block_on=None):
    def play(audio, stop, tag=None):
        played.append((audio, tag))
        if gate is not None and audio == block_on:
            gate.wait(3)
    return InterruptibleSpeaker(
        synthesize=lambda x: x, play=play)


def _panel_with_speaker(speaker):
    panel = SimpleNamespace(
        voice_loop=SimpleNamespace(speaker=speaker))
    return panel


# ------------------------------------------------- voice selectivity

def test_preview_cancel_drops_only_preview_lane():
    played, gate = [], threading.Event()
    speaker = _speaker(played, gate, b"reply-one")
    panel = _panel_with_speaker(speaker)
    coord = preview_coordinator(panel)
    token = coord.begin(interrupt=speaker_interrupt(panel))
    speaker.say(b"reply-one")                    # pipeline, playing
    time.sleep(0.1)
    speaker.say(b"greeting", tag="preview")      # queued preview
    speaker.say(b"reply-two")                    # queued pipeline
    coord.finish(token, playing=True)
    assert cancel_preview(
        panel, interrupt=speaker_interrupt(panel)) is True
    gate.set()
    assert speaker.wait_idle(3)
    assert played == [(b"reply-one", None), (b"reply-two", None)]
    speaker.shutdown()


def test_preview_cancel_stops_current_preview_not_next_reply():
    played, gate = [], threading.Event()
    speaker = _speaker(played, gate, b"greeting")
    panel = _panel_with_speaker(speaker)
    coord = preview_coordinator(panel)
    token = coord.begin(interrupt=speaker_interrupt(panel))
    speaker.say(b"greeting", tag="preview")      # playing, blocked
    time.sleep(0.1)
    speaker.say(b"reply-after")
    coord.finish(token, playing=True)
    assert cancel_preview(
        panel, interrupt=speaker_interrupt(panel)) is True
    gate.set()
    assert speaker.wait_idle(3)
    assert (b"reply-after", None) in played
    speaker.shutdown()


def test_new_preview_supersede_keeps_pipeline_queue():
    played, gate = [], threading.Event()
    speaker = _speaker(played, gate, b"reply-one")
    panel = _panel_with_speaker(speaker)
    coord = preview_coordinator(panel)
    first = coord.begin(interrupt=speaker_interrupt(panel))
    speaker.say(b"reply-one")
    time.sleep(0.1)
    speaker.say(b"old-greeting", tag="preview")
    speaker.say(b"reply-two")
    coord.finish(first, playing=True)
    coord.begin(interrupt=speaker_interrupt(panel))
    gate.set()
    assert speaker.wait_idle(3)
    assert played == [(b"reply-one", None), (b"reply-two", None)]
    speaker.shutdown()


def test_cancelled_preview_never_resumes():
    played, gate = [], threading.Event()
    speaker = _speaker(played, gate, b"reply-one")
    speaker.say(b"reply-one")
    time.sleep(0.1)
    speaker.say(b"greeting", tag="preview")
    speaker.interrupt()          # barge: remainder resumable
    speaker.interrupt_tag("preview")   # deliberate cancel
    gate.set()
    speaker.maybe_resume()
    assert speaker.wait_idle(3)
    assert (b"greeting", "preview") not in played
    speaker.shutdown()


def test_kill_begin_cuts_pipeline_audio_without_preview():
    played, gate = [], threading.Event()
    speaker = _speaker(played, gate, b"reply-one")
    speaker.say(b"reply-one")
    time.sleep(0.1)
    speaker.say(b"reply-two")
    switch = SimpleNamespace(
        tripped=False, last_persist_error="",
        trip=lambda: setattr(switch, "tripped", True) or True)
    panel = SimpleNamespace(
        kill=switch, orb_state=None,
        voice_loop=SimpleNamespace(speaker=speaker))
    verdict = begin_kill(panel)
    assert verdict["tripped"] is True
    gate.set()
    assert speaker.wait_idle(3)
    assert played == [(b"reply-one", None)]  # reply-two cut
    speaker.shutdown()


# ------------------------------------------------- silent-room echo

class _VAD:
    def probability(self, frame):
        return 1.0

    def reset(self):
        pass


def _pipe():
    prof = Profile(language="hinglish")
    prof.set_enabled("voice_listening", True)
    pipe = VoicePipeline(prof, vad=_VAD(), play=lambda a: None)
    stopped = []
    pipe.speaker_busy = lambda: True
    pipe.on_interrupt = lambda: stopped.append(True)
    return pipe, stopped


def test_silent_room_never_barges_in():
    pipe, stopped = _pipe()
    for _ in range(BARGE_FRAMES * 3):
        assert pipe.feed_frame(SILENT) is None
    assert stopped == []


def test_quiet_real_speech_still_barges_in():
    pipe, stopped = _pipe()
    for _ in range(BARGE_FRAMES):
        pipe.feed_frame(QUIET_SPEECH)
    assert stopped == [True]


def test_loud_speech_still_barges_in():
    pipe, stopped = _pipe()
    for _ in range(BARGE_FRAMES):
        pipe.feed_frame(LOUD)
    assert stopped == [True]


# ------------------------------------------------- takeover / glide

def test_glide_yields_instantly_on_user_grab():
    pos = [(0, 0)]
    sets = []

    def set_(pt):
        sets.append(pt)
        pos[0] = pt
        if len(sets) == 2:
            pos[0] = (900, 700)      # human hand

    out = animate_pointer(lambda: pos[0], set_, (600, 0),
                          sleeper=lambda s: None,
                          clock=lambda: 0.0)
    assert len(sets) == 2
    assert (600, 0) not in sets
    assert out == sets


def test_glide_static_getter_still_arrives():
    sets = []
    out = animate_pointer(lambda: (10, 10), sets.append,
                          (400, 300), sleeper=lambda s: None,
                          clock=lambda: 0.0)
    assert out[-1] == (400, 300)


def _surface(**overrides):
    kwargs = dict(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [],
        sleeper=lambda seconds: None,
        clock=lambda: 100.0,
        pointer_guard_factory=lambda **kw:
        contextlib.nullcontext(SimpleNamespace(
            evidence="pointer restored")),
        desktop_awareness_enabled=False)
    kwargs.update(overrides)
    return DesktopSurface(**kwargs)


def test_ocr_coordinate_click_yields_to_user():
    surface = _surface()
    clicks = []
    surface._pointer_clicker = lambda x, y: clicks.append((x, y))
    surface._active_pointer_guard = SimpleNamespace(
        user_moved_now=lambda: True, yielded=False,
        expect=lambda pt: None)
    element = Element(ref="o1", name="Quokka", role="Button",
                      bounds=(100, 100, 80, 40),
                      attrs={"source": "ocr"})
    with pytest.raises(SurfaceUnavailable):
        surface.click(element)
    assert clicks == []


def test_dispatch_ladder_skips_coordinate_rung_after_takeover():
    surface = _surface()
    calls = []
    active = {"user": False}

    class NotDelivered(Exception):
        pass

    # _NOT_DELIVERED_EXC is by class name; use a real name.
    def slow_invoke():
        calls.append("invoke")
        active["user"] = True        # grab during slow rung
        raise _named_not_delivered()

    ctrl = SimpleNamespace(
        invoke=slow_invoke,
        click_input=lambda: calls.append("click_input"),
        select=lambda: calls.append("select"))
    surface._active_pointer_guard = SimpleNamespace(
        user_moved_now=lambda: active["user"], yielded=False,
        expect=lambda pt: None)
    acted = surface._dispatch_activation(
        ctrl, ("invoke", "click_input", "select"))
    assert acted is True
    assert calls == ["invoke", "select"]


def _named_not_delivered():
    # Build an exception whose class name is in the
    # not-delivered set used by the ladder.
    from friday.human import surfaces as surf
    name = min(surf._NOT_DELIVERED_EXC)
    return type(name, (Exception,), {})()


# ------------------------------------------------- realtime stale input

def _realtime(perceive, *, user_active=None, killed=None,
              deadline_s=60):
    backend = RecordingBackend()
    policy = SimpleNamespace(
        decide=lambda frame: Intent(
            keys=("w",), mouse=(10, 20), click=True))
    clock = {"t": 0.0}
    loop = RealtimeLoop(
        perceive=lambda: perceive(clock), backend=backend,
        policy=policy, deadline_s=deadline_s,
        clock=lambda: clock["t"], sleep=lambda s: None,
        user_active=user_active, killed=killed,
        max_frames=5)
    return loop, backend, clock


def test_realtime_slow_frame_takeover_delivers_no_input():
    state = {"user": False}

    def perceive(clock):
        clock["t"] += 0.5            # slow frame
        state["user"] = True
        return {"t": clock["t"], "score": 0.5}

    loop, backend, _ = _realtime(
        perceive, user_active=lambda: state["user"])
    result = loop.run()
    assert result.yielded is True
    assert backend.events == []


def test_realtime_slow_frame_kill_delivers_no_input():
    state = {"killed": False}

    def perceive(clock):
        clock["t"] += 0.5
        state["killed"] = True
        return {"t": clock["t"], "score": 0.5}

    loop, backend, _ = _realtime(
        perceive, killed=lambda: state["killed"])
    result = loop.run()
    assert result.ok is False
    assert backend.events == []


def test_realtime_slow_frame_past_deadline_no_input():
    def perceive(clock):
        clock["t"] += 5.0            # CPU saturation
        return {"t": clock["t"], "score": 0.5}

    loop, backend, _ = _realtime(perceive, deadline_s=1.0)
    result = loop.run()
    assert result.ok is False
    assert "stale input" in result.detail
    assert backend.events == []


def test_realtime_fast_frame_still_delivers_and_releases():
    def perceive(clock):
        clock["t"] += 0.01
        if clock["t"] > 0.015:
            return {"t": clock["t"], "won": True}
        return {"t": clock["t"], "score": 0.5}

    loop, backend, _ = _realtime(perceive)
    result = loop.run()
    assert result.ok is True
    assert ("key_down", "w") in backend.events
    assert backend.held_keys == set()
    assert backend.buttons_held == set()


# ------------------------------------------------- stop-all completeness

def test_kill_all_kills_listener_spawned_card_keeps_terminal():
    tracker = ProgressTracker()
    tracker.create_task("alpha", task_id="alpha1")
    tracker.create_task("finished", task_id="done1")
    tracker.task_done("done1")
    spawned = []

    def listener(event):
        if event.kind == "task_killed" and not spawned:
            spawned.append(tracker.create_task("late"))

    tracker.add_listener(listener)
    killed = tracker.kill_all_active()
    assert killed == 2
    assert tracker.active_count() == 0
    states = {t["id"]: t["state"]
              for t in tracker.snapshot(
                  include_finished=10)["tasks"]}
    assert states["done1"] == "done"     # selectivity
    assert states[spawned[0]] == "killed"


def test_finish_kill_sweeps_task_created_during_cleanup():
    tracker = ProgressTracker()
    tracker.create_task("alpha", task_id="alpha1")
    tasks = {"alpha1": SimpleNamespace(
        id="alpha1", status="running", result="")}
    spawned = []

    def record(task_id, state):
        if not spawned:      # racing executor creates work
            spawned.append("beta1")
            tasks["beta1"] = SimpleNamespace(
                id="beta1", status="queued", result="")
            tracker.create_task("beta", task_id="beta1")

    panel = SimpleNamespace(
        tasks=tasks, progress=tracker,
        task_ledger=SimpleNamespace(record=record),
        persist_inbox=lambda: True, cursor=None,
        voice_loop=None, _inbox_lock=threading.RLock())
    verdict = finish_kill(panel, {"errors": []})
    assert tasks["alpha1"].status == "killed"
    assert tasks["beta1"].status == "killed"
    assert tracker.active_count() == 0
    assert verdict["cleanup_errors"] == []


def test_finish_kill_terminal_task_untouched():
    tasks = {
        "done1": SimpleNamespace(
            id="done1", status="done", result="kept"),
        "run1": SimpleNamespace(
            id="run1", status="running", result=""),
    }
    panel = SimpleNamespace(
        tasks=tasks, progress=ProgressTracker(),
        task_ledger=SimpleNamespace(
            record=lambda *a: None),
        persist_inbox=lambda: True, cursor=None,
        voice_loop=None, _inbox_lock=threading.RLock())
    finish_kill(panel, {"errors": []})
    assert tasks["done1"].status == "done"
    assert tasks["done1"].result == "kept"
    assert tasks["run1"].status == "killed"


# ------------------------------------------------- child termination

@pytest.mark.skipif(os.name == "nt", reason="POSIX session escape")
def test_timeout_kills_setsid_escaped_grandchild(tmp_path):
    from friday.bounded_subprocess import run_bounded
    marker = tmp_path / "escaped.txt"
    code = (
        "import subprocess,sys,time;"
        "subprocess.Popen([sys.executable,'-c',"
        f"\"import time;time.sleep(1.0);"
        f"open({str(marker)!r},'w').write('x')\"],"
        "start_new_session=True);"
        "time.sleep(30)")
    started = time.monotonic()
    result = run_bounded([sys.executable, "-c", code],
                         timeout_s=0.4, eof_grace_s=0.1)
    assert time.monotonic() - started < 5
    assert result.timed_out is True
    assert result.kill_failed is False
    assert result.tree_unproven is False
    time.sleep(1.4)
    assert not marker.exists()       # no orphan


def test_kill_fn_terminates_within_bound_no_zombie():
    from friday.bounded_subprocess import run_bounded
    started = time.monotonic()
    result = run_bounded(
        [sys.executable, "-c",
         "import time;time.sleep(30)"],
        timeout_s=30, eof_grace_s=0.1,
        kill_fn=lambda: time.monotonic() - started > 0.3)
    assert time.monotonic() - started < 5
    assert result.killed is True
    assert result.kill_failed is False
    assert result.returncode is not None


def test_hard_kill_twice_is_exactly_once_honest():
    from friday.process_kill import hard_kill_tree
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time;time.sleep(30)"],
        start_new_session=(os.name != "nt"))
    first = hard_kill_tree(proc, pgid=proc.pid)
    assert first.delivered is True and first.tree is True
    assert proc.wait(timeout=5) is not None   # reaped, no zombie
    second = hard_kill_tree(proc, pgid=proc.pid)
    assert second.delivered is True and second.tree is True
    assert proc.poll() is not None


# ------------------------------------------------- slow-path honesty

def test_poll_slow_check_reports_timeout_not_met():
    from friday.polling import poll_until
    clock = {"t": 0.0}

    def check():
        clock["t"] += 10.0           # saturated CPU check
        return (False, "still settling")

    outcome = poll_until(
        check, timeout_s=1.0, interval_s=0.05,
        clock=lambda: clock["t"], sleep=lambda s: None)
    assert outcome.met is False
    assert outcome.timed_out is True
    assert outcome.value == "still settling"
