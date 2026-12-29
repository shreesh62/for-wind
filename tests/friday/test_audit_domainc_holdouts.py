"""Domain C wiring holdouts (panel/orb/voice/language).

Unseen neighbours of the production paths, not the examples
that motivated the fixes:
- unread notifications are orb waiting (notify callback set
  raw WAITING but the stale-waiting guard cancelled it when
  no approval was pending);
- voice rewire restart decisions are recorded honestly and
  served by GET /voice (voice_autostart was write-only, and
  the download path called every refusal models_missing);
- Marathi roman imperative/weather spelling neighbours
  (band kara, lava, daha, havaman) classify like their
  Hindi/standard-spelling counterparts.
Voice stays off: nothing here opens a microphone.
"""
from types import SimpleNamespace as NS

from friday.api.routes.panel import _foreground_orb_state, _orb_aggregate
from friday.voice import OrbState


def _panel(**kw):
    base = dict(
        kill=NS(tripped=False), paused=False,
        orb_state=OrbState.IDLE, tasks={}, approvals={},
        progress=None, background=None, voice=NS(enabled=False),
        scheduler=None)
    base.update(kw)
    return NS(**base)


def _scheduler(unread):
    return NS(notifications_page=lambda limit=1, unread_only=True: {
        "notifications": [], "total": unread,
        "unread_total": unread, "returned": 0,
        "truncated": unread > 0})


def test_unread_notification_is_orb_waiting():
    panel = _panel(scheduler=_scheduler(2))
    assert _orb_aggregate(panel) == "waiting"


def test_read_notifications_do_not_wait():
    panel = _panel(scheduler=_scheduler(0))
    assert _orb_aggregate(panel) == "idle"


def test_notification_waiting_survives_restart_raw_idle():
    # Raw orb resets to idle on boot; the inbox still waits.
    panel = _panel(orb_state=OrbState.IDLE,
                   scheduler=_scheduler(1))
    assert _orb_aggregate(panel) == "waiting"
    panel.orb_state = OrbState.WAITING
    assert _foreground_orb_state(panel) == "waiting"


def test_corrupt_notification_lane_is_unknown_not_idle():
    def boom(limit=1, unread_only=True):
        raise RuntimeError("db gone")
    panel = _panel(scheduler=NS(notifications_page=boom))
    assert _orb_aggregate(panel) == "unknown"
    panel.orb_state = OrbState.WAITING
    assert _foreground_orb_state(panel) == "unknown"


def test_kill_outranks_unread_notifications():
    panel = _panel(kill=NS(tripped=True),
                   scheduler=_scheduler(3))
    assert _orb_aggregate(panel) == "killed"


def test_running_work_outranks_nothing_waiting_still_waits():
    # Waiting (approval/notification) keeps top priority
    # below kill, exactly as approvals already did.
    panel = _panel(
        tasks={"t": NS(status="running")},
        scheduler=_scheduler(1))
    assert _orb_aggregate(panel) == "waiting"


def _voice_panel(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="balanced")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()),
        production=False)
    assert panel.production is not True
    return panel


def test_voice_autostart_served_and_honest(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    panel = _voice_panel(tmp_path)
    client = TestClient(
        create_jarvis_api(panel=panel, api_key="test-key-0123456789abcdef"),
        raise_server_exceptions=False)
    body = client.get("/api/panel/voice",
                      headers={"X-API-Key": "test-key-0123456789abcdef"}).json()
    assert body["autostart"]["status"] == "not_production"
    assert body["loop"]["running"] is False


def test_rewire_restart_records_reason_not_models_missing(tmp_path):
    panel = _voice_panel(tmp_path)
    # Not production: a rewire that was "running" must record
    # not_production, never models_missing, and never start.
    result = panel._restart_voice_after_rewire(True)
    assert result == {"status": "not_production"}
    assert panel.voice_autostart == result
    assert panel.voice_loop.status()["running"] is False
    result = panel._restart_voice_after_rewire(False)
    assert result == {"status": "not_production"}


def test_marathi_imperative_frame_language():
    from friday.conversation.parser import detect_language
    assert detect_language("chrome band kara") == "mr-roman"
    assert detect_language("notifications chalu kara") == "mr-roman"
    assert detect_language("music lava") == "mr-roman"
    assert detect_language("timer lava daha minute") == "mr-roman"
    # Neighbours that must not flip:
    assert detect_language("karaoke night") == "en"
    assert detect_language("chrome band kar do") == "hinglish"


def test_havaman_spelling_is_live_weather():
    from friday.conversation.live_info import classify_live_info
    from friday.conversation.parser import parse
    for text in ("aaj havaman kasa aahe", "havaman sang",
                 "thane madhe havaman kasa aahe"):
        info = classify_live_info(text)
        assert info and info["category"] == "weather", text
        slots = parse(text).slots
        assert slots.get("live_info") == "weather", text
        assert slots.get("needs_live_check") is True, text
    # A statement about the weather is not a live lookup.
    assert classify_live_info("havaman changla aahe") is None
