"""Text20 smoke regression: basic desktop commands must plan and
act deterministically, one command must produce one progress card,
empty plans must fail honestly with the real reason, and a surface
observe failure must never escape as an HTTP 500 / empty answer.
"""
import time

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.brain.planner import GoalPlanner
from friday.human.executor import HumanOperator
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.overlay.progress import ProgressTracker
from friday.profile import (CredentialBroker, InMemoryBackend, Profile,
                            ProfileGate, ProfileStore)
from friday.profile.fastpath import FastPathRouter
from friday.wiring import CompositeSurface


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def steps_of(plan):
    return [(s.action, s.target) for s in plan.steps]


# --------------------------------------------------------------- planner
@pytest.mark.parametrize("goal,expected", [
    ("Open Calculator, Paint and File Explorer for me",
     [("open", "calc"), ("open", "mspaint"), ("open", "explorer")]),
    ("launch paint and calculator",
     [("open", "mspaint"), ("open", "calc")]),
    ("open notepad", [("open", "notepad")]),
    ("Pause the music", [("media", "pause")]),
    ("pause this song", [("media", "pause")]),
    ("Play it again", [("media", "play")]),
    ("resume the music", [("media", "play")]),
    ("Next track please", [("media", "next")]),
    ("skip this song", [("media", "next")]),
    ("previous track", [("media", "previous")]),
    ("Set the volume to 30 percent", [("volume", "0.30")]),
    ("volume 45%", [("volume", "0.45")]),
    ("mute", [("volume", "mute")]),
    ("set brightness to 60 percent", [("brightness", "0.60")]),
])
def test_planner_deterministic_desktop_grammar(goal, expected):
    plan = GoalPlanner().plan_sync(goal)
    assert plan.source in ("heuristic", "fastpath"), plan
    got = [(a, t) for a, t in steps_of(plan) if a != "wait"]
    assert got == expected


def test_planner_spotify_play_is_search_routine_not_app_name():
    plan = GoalPlanner().plan_sync(
        "Open Spotify and play Yellow by Coldplay")
    assert plan.source == "heuristic"
    assert steps_of(plan) == [
        ("open", "spotify"), ("media", "spotify_search_play")]
    # One verified media step, not raw Ctrl+K/type/Enter keys:
    # Enter blindly plays the top quick-search result, which
    # can be a slowed cover of the requested track.
    assert [s.action for s in plan.steps] == ["open", "media"]
    media = [s for s in plan.steps if s.action == "media"]
    assert [s.text for s in media] == ["Yellow by Coldplay"]
    # The compound goal is never one shell target.
    assert [s.target for s in plan.steps] == [
        "spotify", "spotify_search_play"]


def test_fastpath_does_not_swallow_compound_commands():
    router = FastPathRouter()
    assert router.route(
        "open spotify and play yellow by coldplay").handled is False
    assert router.route(
        "open calculator and paint").handled is False
    assert router.route("open calculator").handled is True


def test_planner_notepad_write_save_and_reopen():
    path = r"C:\Users\Test\Documents\notes\hello.txt"
    plan = GoalPlanner().plan_sync(
        "Open Notepad and write these two lines exactly: "
        "first line alpha beta and second line gamma delta, "
        f"then save the file as {path}")
    assert plan.toggle == "files"
    # Deterministic write_file (create parent, exact lines, read
    # back, open in Notepad) replaces the GUI Save-As sequence
    # that stalled on the missing-folder dialog on the PC.
    assert steps_of(plan) == [("write_file", path)]
    assert plan.steps[0].text == "alpha beta\ngamma delta"

    plan = GoalPlanner().plan_sync(
        f"close that file and open it again from {path}")
    assert steps_of(plan) == [("close_reopen_file", path)]


def test_planner_search_contexts():
    plan = GoalPlanner().plan_sync(
        "Open Brave and search for ESP32 sensor tutorial")
    # Vehicle navigation uses a NEW tab (ctrl+t), never
    # ctrl+l over the user's current tab; the typed text
    # is the search URL for the query.
    assert steps_of(plan) == [
        ("open", "brave"), ("wait", "0.8"), ("key", "ctrl+t"),
        ("wait", "0.3"), ("type", ""), ("key", "enter"),
        ("wait", "0.8")]
    assert [s.text for s in plan.steps if s.action == "type"] == [
        "https://www.google.com/search?q=ESP32+sensor+tutorial"]

    plan = GoalPlanner().plan_sync(
        "open gmail and search for University of Cincinnati")
    assert steps_of(plan) == [(
        "open",
        "https://mail.google.com/mail/u/0/#search/"
        "University+of+Cincinnati")]


def test_planner_negated_clause_never_acts():
    plan = GoalPlanner().plan_sync(
        "open instagram reels, do not like or comment on anything")
    assert steps_of(plan) == [
        ("open", "https://www.instagram.com/reels/")]


def test_planner_partial_compound_is_not_executed_halfway():
    # Second clause has no deterministic routine and no model is
    # configured: empty honest plan, not just the first clause.
    plan = GoalPlanner().plan_sync(
        "open calculator and compose a symphony about it")
    assert plan.steps == []
    assert plan.source == "none"


# --------------------------------------------------------------- surfaces
def test_desktop_key_allowlist_chords_and_media():
    surface = object.__new__(DesktopSurface)
    sent = []
    surface._send_vk = sent.append
    surface.press_key("ctrl+s")
    surface.press_key("ctrl+k")
    surface.press_key("media_play_pause")
    surface.press_key("win+l")
    assert len(sent) == 4
    with pytest.raises(SurfaceUnavailable):
        surface.press_key("win+r")      # terminal in disguise
    with pytest.raises(SurfaceUnavailable):
        surface.press_key("ctrl+alt+delete")


def test_composite_observe_falls_back_to_live_hand():
    class Dead:
        name = "browser"

        def observe(self):
            raise RuntimeError("CDP page closed")

    class Live:
        name = "desktop"

        def observe(self):
            return Observation(surface="desktop", title="Spotify")

    composite = CompositeSurface(browser=Dead(), desktop=Live())
    assert composite.observe().title == "Spotify"
    assert composite._active.name == "desktop"


# --------------------------------------------------------------- operator
class FakeDesktop:
    name = "desktop"

    def __init__(self, observe_failures=0):
        self.title = "Desktop"
        self.text = ""
        self.actions = []
        self.observe_failures = observe_failures

    def observe(self):
        if self.observe_failures:
            self.observe_failures -= 1
            raise RuntimeError("UIA tree unavailable")
        elements = (Element(ref="e0", role="textbox", name="editor",
                            value=self.text),) if self.text else ()
        return Observation(surface="desktop", title=self.title,
                           text=self.title, elements=elements)

    def open(self, target):
        self.actions.append(("open", target))
        # Both spellings reach the surface: the planner grammar
        # emits launch tokens (calc/mspaint), the desktop
        # routines emit canonical app names
        # (calculator/paint); app_launch resolves either to the
        # same window title.
        self.title = {"calc": "Calculator",
                      "calculator": "Calculator",
                      "mspaint": "Paint", "paint": "Paint",
                      "explorer": "File Explorer",
                      "spotify": "Spotify",
                      "notepad": "Untitled - Notepad"}.get(
                          target, target)
        if target.endswith(".txt"):
            self.title = target.split("\\")[-1] + " - Notepad"

    def write_file(self, path, content):
        self.actions.append(("write_file", path))
        self.text = content
        self.title = path.split("\\")[-1] + " - Notepad"
        return f"evidence: wrote {path} exactly"

    def click(self, element):
        self.actions.append(("click", element.label))

    def type_text(self, element, text, allow_submit_keys=False):
        self.actions.append(("type", text))
        self.text += text
        if text.endswith(".txt"):
            self.title = "Save As"

    def press_key(self, key):
        self.actions.append(("key", key))
        if key == "enter" and self.title == "Save As":
            self.title = self.text.split("\\")[-1] + " - Notepad"
        elif key == "enter" and self.title == "Spotify Search":
            self.title = "Yellow - Coldplay"
        elif key == "enter":
            self.text += "\n"
        elif key == "ctrl+s":
            self.title = "Save As"
        elif key == "ctrl+k":
            self.title = "Spotify Search"
        elif key == "ctrl+n":
            self.text = ""

    def media_control(self, action, text=""):
        self.actions.append(("media", action))
        state = "paused" if action == "pause" else "playing"
        self.title = "Spotify" if action == "pause" \
            else "Yellow - Coldplay"
        return f"playback {state}: Yellow by Coldplay"

    def set_volume(self, target):
        self.actions.append(("volume", target))
        return f"endpoint volume read-back: {float(target):.2f}"

    def scroll(self, direction="down", amount=3):
        self.actions.append(("scroll", direction))

    def screenshot(self):
        return "/tmp/fake.png"


def make_panel(tmp_path, surface):
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        surface=surface)
    panel.operator.pace = 0.01
    return panel


def run_command(client, panel, text):
    before = {t["id"] for t in
              panel.progress.snapshot(include_finished=30)["tasks"]}
    response = client.post("/api/panel/command", json={"text": text})
    deadline = time.time() + 10
    while time.time() < deadline:
        tasks = [t for t in panel.tasks.values() if t.goal == text]
        if not tasks or tasks[-1].status not in ("queued",
                                                 "running"):
            break
        time.sleep(0.02)
    new = [t for t in panel.progress.snapshot(
        include_finished=30)["tasks"] if t["id"] not in before]
    return response, new


def test_panel_smoke_sequence_single_card_each(tmp_path):
    surface = FakeDesktop()
    panel = make_panel(tmp_path, surface)
    commands = [
        "Open Calculator, Paint and File Explorer for me",
        "Open Spotify and play Yellow by Coldplay",
        "Pause the music",
        "Play it again",
        "Next track please",
        "Set the volume to 30 percent",
        ("Open Notepad and write these two lines exactly: "
         "first line TOKEN123 and second line kal subah jaldi "
         "uthna hai, then save the file as "
         r"C:\Users\Test\Documents\JARVIS-Text20\note.txt"),
    ]
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as client:
        for command in commands:
            response, new_cards = run_command(client, panel, command)
            assert response.status_code == 200, response.text
            assert response.json().get("answer"), command
            assert len(new_cards) == 1, (command, new_cards)
            assert new_cards[0]["state"] == "done", new_cards
            assert new_cards[0]["steps_done"] == \
                new_cards[0]["steps_total"] > 0
    # Assert the apps opened, by canonical identity: the panel
    # route emits canonical names (calculator/paint) while the
    # planner grammar emits launch tokens (calc/mspaint), and
    # both resolve to the same app in app_launch.  Pinning one
    # spelling here made the sequence test fail on a naming
    # difference, not on behaviour.
    from friday.windows.app_launch import canonical_app_name
    opened = [canonical_app_name(t) for a, t in surface.actions
              if a == "open"]
    assert opened[:3] == ["calculator", "paint", "explorer"]
    assert opened.count("spotify") == 1
    assert surface.actions.count(("media", "pause")) == 1
    assert surface.actions.count(("volume", "0.30")) == 1
    assert surface.text.count("TOKEN123") == 1


def test_panel_empty_plan_one_card_honest_reason(tmp_path):
    panel = make_panel(tmp_path, FakeDesktop())
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as client:
        response, new_cards = run_command(
            client, panel,
            "organise my downloads folder by file type")
    assert response.status_code == 200
    assert response.json().get("answer")
    assert len(new_cards) == 1
    assert new_cards[0]["state"] == "error"
    # The real reason, not the old misleading operator message.
    assert "no routine, steps or planner" not in \
        new_cards[0]["error"]
    assert "could not plan" in new_cards[0]["error"]
    task = list(panel.tasks.values())[-1]
    assert task.status == "error"
    assert "could not plan" in task.result


def test_panel_observe_failure_is_not_http_500(tmp_path):
    # Observe always fails: open steps proceed blind, verify
    # cannot confirm, task fails honestly -- HTTP stays 200 with
    # an answer and exactly one progress card.
    surface = FakeDesktop(observe_failures=100)
    panel = make_panel(tmp_path, surface)
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as client:
        response, new_cards = run_command(
            client, panel, "open spotify and play Yellow by Coldplay")
    assert response.status_code == 200, response.text
    assert response.json().get("answer")
    assert len(new_cards) == 1
    assert new_cards[0]["state"] == "error"


def test_operator_observe_failure_returns_failed_result():
    profile = Profile(user_name="Test", autonomy_preset="limitless")
    tracker = ProgressTracker()
    operator = HumanOperator(
        FakeDesktop(observe_failures=100), ProfileGate(profile),
        pace_seconds=0, sleeper=lambda s: None, progress=tracker)
    result = operator.run("open calculator", "system_control",
                          [RoutineStep("open", "calc",
                                       expect="Calculator")])
    assert result.ok is False
    assert result.status == "failed"
    cards = tracker.snapshot()["tasks"]
    assert len(cards) == 1
    assert cards[0]["state"] == "error"


def test_operator_reuses_supplied_progress_task_id():
    profile = Profile(user_name="Test", autonomy_preset="limitless")
    tracker = ProgressTracker()
    tracker.create_task("pause the music", task_id="paneltask123")
    operator = HumanOperator(
        FakeDesktop(), ProfileGate(profile), pace_seconds=0,
        sleeper=lambda s: None, progress=tracker)
    result = operator.run("pause the music", "system_control",
                          [RoutineStep("media", "pause")],
                          task_id="paneltask123")
    assert result.ok is True
    cards = tracker.snapshot()["tasks"]
    assert [c["id"] for c in cards] == ["paneltask123"]
    assert cards[0]["state"] == "done"
