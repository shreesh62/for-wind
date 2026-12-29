"""Audit ui32 holdouts: orb aggregate honesty, panel bool/int
leftovers, URL credential leak, huge-int overflow, string-as-
iterable and unbounded duck collections in ui/api/overlay/profile.

Synthetic state only; voice off; no real API/desktop contact.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from friday.api.app import create_jarvis_api
from friday.api.dependencies import finite_float, json_safe_bounded
from friday.api.routes.memory import _entry, _singular
from friday.api.routes.panel import (
    EscalationAssess, JobCreate, OverlaySettingsUpdate, PanelState,
    ToggleUpdate, _lane_for_steps)
from friday.api.routes.perception import _clean_url
from friday.api.routes.status import _status, _uptime
from friday.overlay.animation import minimum_jerk, trail_points
from friday.overlay.privacy import command_label, safe_text
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)
from friday.profile.fastpath import FastPathRouter

HUGE = 10 ** 400


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def make_panel(tmp_path):
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def client_for(panel):
    return TestClient(create_jarvis_api(api_key="", panel=panel),
                      raise_server_exceptions=False)


# ------------------------------------------------ orb aggregate
def test_orb_progress_acting_not_masked_by_idle_foreground(tmp_path):
    panel = make_panel(tmp_path)
    tid = panel.progress.create_task("work", lane="foreground")
    panel.progress.task_started(tid)
    with client_for(panel) as c:
        body = c.get("/api/panel/orb").json()
        profile = c.get("/api/panel/profile").json()
    assert body["state"] == "acting"
    assert profile["orb_state"] == "acting"


def test_orb_background_busy_not_idle(tmp_path):
    panel = make_panel(tmp_path)
    tid = panel.progress.create_task("bg", lane="background")
    panel.progress.task_started(tid)
    with client_for(panel) as c:
        assert c.get("/api/panel/orb").json()["state"] == \
            "background_busy"


def test_orb_kill_tripped_not_idle(tmp_path):
    panel = make_panel(tmp_path)
    panel.kill.trip()
    with client_for(panel) as c:
        # Kill is its own state, not generic error/idle.
        assert c.get("/api/panel/orb").json()["state"] == "killed"


def test_orb_paused_not_idle(tmp_path):
    panel = make_panel(tmp_path)
    panel.paused = True
    with client_for(panel) as c:
        assert c.get("/api/panel/orb").json()["state"] == "paused"


def test_orb_corrupt_raw_state_is_unknown_not_500(tmp_path):
    panel = make_panel(tmp_path)
    panel.orb_state = "idle"  # corrupt: plain str, no .value
    with client_for(panel) as c:
        r = c.get("/api/panel/orb")
    assert r.status_code == 200
    assert r.json()["state"] == "unknown"


def test_orb_progress_failure_is_unknown_not_idle(tmp_path):
    panel = make_panel(tmp_path)

    def boom():
        raise RuntimeError("tracker down")
    panel.progress.snapshot = boom
    with client_for(panel) as c:
        assert c.get("/api/panel/orb").json()["state"] == "unknown"


# ------------------------------------------------ panel bool/int
def test_toggle_update_rejects_unknown_field():
    with pytest.raises(ValidationError):
        ToggleUpdate(enabled=True, bogus=1)


def test_panel_int_fields_reject_bool_and_string():
    with pytest.raises(ValidationError):
        OverlaySettingsUpdate(fps=True)
    with pytest.raises(ValidationError):
        OverlaySettingsUpdate(fps="60")
    with pytest.raises(ValidationError):
        JobCreate(goal="x", interval_seconds=True)
    with pytest.raises(ValidationError):
        EscalationAssess(goal="x", difficulty="5")


def test_lane_for_steps_string_is_foreground():
    panel = SimpleNamespace(lanes=SimpleNamespace(
        route=lambda action: SimpleNamespace(lane="background")))
    assert _lane_for_steps(panel, "abc") == "foreground"
    assert _lane_for_steps(panel, [SimpleNamespace(action="x")]) \
        == "background"


# ------------------------------------------------ api residual
def test_clean_url_strips_userinfo():
    out = _clean_url(
        "https://user:secretpass@example.com:8443/p?token=x#y")
    assert out == "https://example.com:8443/p"
    assert "secretpass" not in out


def test_finite_float_huge_int_is_none():
    assert finite_float(HUGE) is None
    assert finite_float(-HUGE) is None


def test_json_safe_bounded_huge_int_and_key():
    out = json_safe_bounded({"n": 10 ** 5000, 10 ** 5000: 1})
    assert out == {"n": "<int truncated>", "<int key>": 1}


def test_uptime_huge_start_is_zero():
    assert _uptime(SimpleNamespace(start_time=HUGE)) == 0.0


def test_status_string_false_kill_and_pause_not_tripped():
    panel = SimpleNamespace(
        degraded_notices=[], daemon_lock_error="",
        kill=SimpleNamespace(tripped="false"), paused="false",
        memory=None, router_adapter=None)
    # SingularMemory needs a real panel; use compat path instead:
    # panel_injected False + memory goal-less -> mode idle/online.
    ctx = SimpleNamespace(
        panel_injected=False, panel=panel, model_router=None,
        memory=SimpleNamespace(
            get_statistics=lambda: {},
            working=SimpleNamespace(active_goal=None)))
    _stats, _goal, _model, online, mode = _status(ctx)
    # String "false" is corrupt governance: not tripped/paused,
    # but unknown/offline, never idle/online.
    assert online is False and mode == "unknown"


def test_status_singular_kill_string_false(tmp_path):
    panel = make_panel(tmp_path)
    panel.kill = SimpleNamespace(tripped="false")
    panel.paused = "false"
    ctx = SimpleNamespace(
        panel_injected=True, panel=panel, model_router=None,
        memory=None)
    _stats, _goal, _model, _online, mode = _status(ctx)
    assert mode != "killed" and mode != "paused"


def test_memory_entry_tags_string_not_chars():
    assert _entry("x", "fact", 0, "abc", {}).tags == []


def test_memory_singular_string_false_not_singular():
    ctx = SimpleNamespace(
        panel_injected="false",
        panel=SimpleNamespace(memory=object()))
    assert _singular(ctx) is False


# ------------------------------------------------ profile fastpath
def test_fastpath_string_false_no_builtins():
    router = FastPathRouter(with_builtins="false")
    assert router.route("open gmail").handled is False


def test_fastpath_non_string_and_huge_unhandled():
    router = FastPathRouter()
    assert router.route(None).handled is False
    assert router.route("search " + "x" * 100000).handled is False


# ------------------------------------------------ overlay gates


def test_animation_huge_and_string_frames():
    assert minimum_jerk(HUGE) == 1.0
    assert minimum_jerk(-HUGE) == 0.0
    assert trail_points("abc") == []


def test_privacy_limit_nan_inf_and_argv_generator():
    assert safe_text("hello", limit=float("nan")) == "hello"
    assert safe_text("hello", limit=float("inf")) == "hello"

    def gen():
        yield "prog"
        raise RuntimeError("must not consume past first")
    assert command_label(gen()) == "Running a command"
    assert command_label(["prog", "--secret"]) == "Running prog"
    assert command_label({"prog": 1}) == "Running a command"


def test_panel_html_orb_colours_cover_aggregate_states():
    from friday.api.routes.panel import UI_FILE
    html = UI_FILE.read_text(encoding="utf-8")
    for state in ("background_busy", "paused", "unknown"):
        assert state + ":" in html, state
