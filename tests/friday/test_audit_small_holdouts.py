"""Audit-small holdouts: smallest-files defects (2026-12-23 stream A).

Unseen variations for: office macro-disable silent fail, MemorySink
raising getattr, tasks-route fabricated progress, url_resolve
malformed hosts, verification-wall substring false positives,
DesiredWorld string split, capture black frame, Lamport restore
backwards, fusion unbounded growth, NaN scores reading perfect,
dead contract stubs.
"""

from __future__ import annotations

import math
import os
from types import SimpleNamespace

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

import pytest


# --------------------------------------------------------------- office


# ----------------------------------------------------------- MemorySink
def test_memory_sink_raising_property_falls_through_to_next_method():
    from friday.kernel.memory_sink import MemorySink

    recorded = []

    class Backend:
        @property
        def record_episode(self):
            raise RuntimeError("descriptor exploded")

        def add_episode(self, episode):
            recorded.append(episode)

    assert MemorySink(Backend()).record_episode({"g": 1}) is True
    assert recorded == [{"g": 1}]


def test_memory_sink_all_getattrs_raise_never_raises():
    from friday.kernel.memory_sink import MemorySink

    class Backend:
        def __getattr__(self, name):
            raise RuntimeError("nope")

    assert MemorySink(Backend()).record_episode({"g": 1}) is False


# ------------------------------------------------------------ tasks route
def _tasks_client(panel=None, memory=None):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from friday.api.routes.tasks import build_router

    ctx = SimpleNamespace(
        panel_injected=panel is not None, panel=panel, memory=memory)
    app = FastAPI()
    app.include_router(build_router(ctx, lambda: None))
    return TestClient(app)


def test_tasks_route_panel_unknown_progress_is_null_not_zero():
    panel = SimpleNamespace(
        tasks={"t1": SimpleNamespace(
            id="t1", goal="do a thing", status="running")},
        progress=SimpleNamespace(get=lambda tid: None))
    data = _tasks_client(panel=panel).get("/api/tasks/current").json()
    assert data["active"] is True
    assert data["task"]["progress"] is None
    assert data["task"]["total_steps"] is None
    assert data["task"]["completed_steps"] is None
    assert data["task"]["current_step"] is None


def test_tasks_route_panel_real_progress_from_tracker():
    view = {"steps_total": 4, "steps_done": 3, "fraction": 0.75,
            "current_step": {"index": 3}}
    panel = SimpleNamespace(
        tasks={"t9": SimpleNamespace(
            id="t9", goal="multi step", status="running")},
        progress=SimpleNamespace(get=lambda tid: view))
    data = _tasks_client(panel=panel).get("/api/tasks/current").json()
    assert data["task"]["total_steps"] == 4
    assert data["task"]["completed_steps"] == 3
    assert data["task"]["progress"] == 0.75
    assert data["task"]["current_step"] == 3


def test_tasks_route_legacy_goal_clamps_and_unknown_total_is_null():
    goal = SimpleNamespace(text="g", steps_total=2, steps_completed=9,
                           status="running")
    memory = SimpleNamespace(working=SimpleNamespace(active_goal=goal))
    data = _tasks_client(memory=memory).get("/api/tasks/current").json()
    # Over-total completed is corrupt, not clamped into a
    # fabricated 100%: completed/progress stay unknown.
    assert data["task"]["total_steps"] == 2
    assert data["task"]["completed_steps"] is None
    assert data["task"]["progress"] is None

    goal2 = SimpleNamespace(text="g", steps_total=0, steps_completed=0,
                            status="running")
    memory2 = SimpleNamespace(working=SimpleNamespace(active_goal=goal2))
    data2 = _tasks_client(memory=memory2).get("/api/tasks/current").json()
    assert data2["task"]["progress"] is None
    assert data2["task"]["total_steps"] is None


# ------------------------------------------------------------- url_resolve
@pytest.mark.parametrize("target", [
    "www.", "www.foo", "www._hidden.example.com", "-lead.example.com",
    "trail-.example.com", "a.b", "123.456", "exam ple.com",
    "https://", "https://.example.com", "https://exa mple.com",
    "https://example.com:99999/", "example.com:0x50",
    "under_score.example.com", "example..com", "https://-bad-.com/",
    "ftp://example.com", "justaword", "two words here",
])
def test_url_resolve_malformed_hosts_do_not_resolve(target):
    from friday.actions.url_resolve import resolve_target_url

    assert resolve_target_url(target) is None


@pytest.mark.parametrize("target,expected", [
    ("docs.example.co.uk", "https://docs.example.co.uk"),
    ("example.com:8443/path?q=1", "https://example.com:8443/path?q=1"),
    ("www.example.com/path", "https://www.example.com/path"),
    ("https://sub.example.org/a", "https://sub.example.org/a"),
    ("http://localhost:8765/panel", "http://localhost:8765/panel"),
    ("192.168.1.20:8080", "https://192.168.1.20:8080"),
])
def test_url_resolve_valid_hosts_still_resolve(target, expected):
    from friday.actions.url_resolve import resolve_target_url

    assert resolve_target_url(target) == expected


# ------------------------------------------------------- verification wall
class _Browser:
    available = True

    def __init__(self, url="", text=""):
        self._url, self._text = url, text

    def current_url(self):
        return self._url

    def read_text(self, limit):
        return self._text[:limit]


def test_wall_article_about_captcha_is_not_a_wall():
    from friday.capabilities.verification_wall import (
        wait_for_human_verification)
    from friday.verification.screenshot_evidence import is_blocked_page

    article = ("The history of captcha systems: how recaptcha and "
               "hcaptcha changed bot detection over twenty years of "
               "web security research, usability studies and arms races.")
    browser = _Browser(
        url="https://example.com/blog/captcha-history", text=article)
    assert wait_for_human_verification(browser, timeout=0.1) is True
    assert is_blocked_page(article, browser._url) is False


def test_wall_real_challenge_still_detected():
    from friday.capabilities.verification_wall import _wall_present
    from friday.verification.screenshot_evidence import is_blocked_page

    assert _wall_present(_Browser(
        text="Please complete the captcha below")) is True
    assert _wall_present(_Browser(
        url="https://example.com/captcha")) is True
    assert _wall_present(_Browser(
        text="Verify you are human to continue")) is True
    assert is_blocked_page(
        "Please complete the reCAPTCHA to continue") is True
    assert is_blocked_page(
        "", url="https://example.com/challenge") is True


# ------------------------------------------------------------ DesiredWorld


# ----------------------------------------------------------------- capture


# ------------------------------------------------------------------- clock
def test_lamport_restore_never_goes_backwards():
    from friday.kernel.clock import CognitiveClock

    clock = CognitiveClock(initial=50)
    clock.restore({"logical": 7, "wall": 0.0})
    assert clock.now()[0] == 50
    clock.restore({"logical": 80})
    assert clock.tick() == 81


@pytest.mark.parametrize("state", [
    {"logical": float("nan")}, {"logical": float("inf")},
    {"logical": -3}, {"logical": True}, {"logical": "soon"}, {},
    None, "logical",
])
def test_lamport_restore_rejects_corrupt_state(state):
    from friday.kernel.clock import CognitiveClock

    with pytest.raises(ValueError):
        CognitiveClock().restore(state)


# ------------------------------------------------------------------ fusion


# --------------------------------------------------------------- NaN scores


def test_nan_benchmark_weight_is_not_a_perfect_score():
    from friday.benchmarks.capability.scoring import score_domain

    bench = lambda weight: SimpleNamespace(weight=weight)  # noqa: E731
    assert score_domain(((bench(math.nan), True),)) == 0.0
    assert score_domain(((bench(math.inf), True),
                         (bench(1.0), False))) == 0.0
    assert score_domain(((bench(2.0), True),
                         (bench(2.0), False))) == 0.5


def test_competence_record_corrupt_counts_do_not_fabricate():
    from friday.kernel.contracts.capability import CompetenceRecord

    assert CompetenceRecord(attempts=0, successes=5).confidence == 0.5
    assert CompetenceRecord(attempts=-4, successes=-1).confidence == 0.5
    assert CompetenceRecord(
        attempts=10, successes=10).confidence == 11 / 12


# --------------------------------------------------------- contract stubs
