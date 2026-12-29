"""Overnight crazy128 holdouts: panel/orb/avatar truth round3.

Unseen shapes probed at base 29a02557: saving the settings
"<redacted>" placeholder back clobbered the stored secret
while reporting changed=[]; a stale raw "listening" orb read
as a live mic with voice off on panel AND daemon/tray, and
the daemon orb ignored progress acting/waiting and passed a
corrupt raw state through verbatim; raw "acting" outranked
global pause; an approval's toggle was outside its exact
binding, so mutating it minted a standing rule under the
wrong toggle, and a binding mismatch also blocked deny (the
one decision that executes nothing); approving a terminal
approval while paused executed it (repair already refused);
an expiry mutated years out stayed listed/decidable;
create_task(state="cancelling") wedged non-terminal, restore
kept waiting-with-no-approval and terminal pause flags;
events_since partial pages hid has_more/next cursor; WS
command without text answered as an empty command instead
of a malformed frame; panel JS hid the approval toggle
when detail existed, ignored settings invalid/migration/
applied-error truth, and let progress idle overwrite a
listening/paused orb; shell kill text ignored durable/
cleanup truth. Fakes/TestClient/tmp only; voice off.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
SHELL_PANEL = (ROOT / "shell/src/panel.html").read_text(
    encoding="utf-8")
SHELL_ORB = (ROOT / "shell/src/orb.html").read_text(
    encoding="utf-8")
H = {"X-API-Key": "testkey123"}
SECRET = "sk-pro" + "j-1234567890abcdefghijklmnopqrstuv"


def _mk(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    client = TestClient(
        create_jarvis_api(panel=panel, api_key="testkey123"),
        raise_server_exceptions=False)
    return panel, client


def _binding(action, amount, detail, toggle):
    from friday.mechanisms import exact_approval_binding
    try:
        return exact_approval_binding(
            action, amount, detail, toggle=toggle)
    except TypeError:  # base: toggle outside the binding
        return exact_approval_binding(action, amount, detail)


def _pay(client, amount=500, who="alice"):
    return client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments",
        "action": f"pay {amount} to {who}",
        "detail": f"{who}@example.com", "amount": amount})


def _tracker(steps=3):
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("job")
    tr.task_started(tid)
    tr.plan_ready(tid, [{"action": chr(97 + i)}
                        for i in range(steps)])
    return tr, tid


# -- progress / steps truth -------------------------------------

def test_partial_fraction_exact_third():
    tr, tid = _tracker(3)
    tr.step_done(tid, 0)
    card = tr.get(tid)
    assert card["fraction"] == round(1 / 3, 4)
    assert card["steps_done"] == card["steps_verified"] == 1
    assert card["steps_total"] == 3 and card["state"] == "running"


def test_retry_failed_step_then_done_counts_once():
    tr, tid = _tracker(2)
    tr.step_started(tid, 0)
    tr.step_failed(tid, 0, evidence="boom", will_retry=True)
    assert tr.get(tid)["state"] == "retrying"
    assert tr.get(tid)["steps_done"] == 0
    tr.step_started(tid, 0, attempt=2)
    tr.step_done(tid, 0)
    tr.step_done(tid, 0)  # duplicate landing counts nothing
    card = tr.get(tid)
    assert card["steps_done"] == 1 and card["fraction"] == 0.5
    assert card["steps"][0]["attempts"] == 2


def test_cancel_running_then_done_is_killed_not_done():
    tr, tid = _tracker(2)
    tr.step_started(tid, 0)
    assert tr.request_cancel(tid) is True
    assert tr.get(tid)["state"] == "cancelling"
    tr.step_done(tid, 0)
    tr.task_done(tid, verified=True)
    card = tr.get(tid)
    assert card["state"] == "killed" and card["fraction"] == 0.5
    assert card["can_cancel"] is False


def test_error_after_partial_keeps_exact_counts():
    tr, tid = _tracker(4)
    tr.step_done(tid, 0)
    tr.step_skipped(tid, 1)
    tr.task_error(tid, error="surface gone")
    card = tr.get(tid)
    assert card["state"] == "error" and card["fraction"] == 0.5
    assert card["steps_done"] == 2
    assert card["steps_verified"] == 1
    assert "surface gone" in card["error"]


def test_unverified_all_steps_never_100_no_affordances():
    tr, tid = _tracker(2)
    tr.step_done(tid, 0)
    tr.step_done(tid, 1)
    tr.task_done(tid, verified=False)
    card = tr.get(tid)
    assert card["state"] == "unverified"
    assert card["fraction"] == 0.99
    assert card["can_cancel"] is card["can_pause"] is False
    assert card["can_resume"] is False


def test_replan_extend_preserves_done_fraction_drops():
    tr, tid = _tracker(2)
    tr.step_done(tid, 0)
    assert tr.get(tid)["fraction"] == 0.5
    tr.plan_ready(tid, [{"action": "a"}, {"action": "b"},
                        {"action": "c"}, {"action": "d"}])
    card = tr.get(tid)
    assert card["steps_total"] == 4
    assert card["steps_done"] == 1 and card["fraction"] == 0.25


def test_replan_replacing_done_step_is_new_work():
    tr, tid = _tracker(2)
    tr.step_done(tid, 0)
    tr.plan_ready(tid, [{"action": "z"}, {"action": "b"}])
    card = tr.get(tid)
    assert card["steps_done"] == 0 and card["fraction"] == 0.0


def test_steps_out_of_order_current_next_exact():
    tr, tid = _tracker(3)
    tr.step_done(tid, 2)
    card = tr.get(tid)
    assert card["steps_done"] == 1
    assert card["next_step"]["index"] == 0
    tr.step_started(tid, 1)
    card = tr.get(tid)
    assert card["current_step"]["index"] == 1
    assert card["next_step"] is None or \
        card["next_step"]["index"] != 2


def test_events_partial_page_reports_has_more_and_cursor():
    tr, tid = _tracker(1)
    for i in range(5):
        tr.note(tid, f"n{i}")
    page = tr.events_since(0, limit=2)
    assert [e["seq"] for e in page["events"]] == [1, 2]
    assert page["gap"] is False
    # A client must know more is pending and where to resume;
    # latest_seq alone invites jumping past unseen events.
    assert page["has_more"] is True, page.keys()
    assert page["next_since"] == 2
    last = tr.events_since(page["latest_seq"], limit=2)
    assert last["events"] == [] and last["has_more"] is False
    assert last["next_since"] == page["latest_seq"]


def test_events_replay_duplicate_cursor_exact_no_dupes():
    tr, tid = _tracker(1)
    tr.note(tid, "hello")
    first = tr.events_since(0, limit=100)
    second = tr.events_since(0, limit=100)
    seqs = [e["seq"] for e in first["events"]]
    assert seqs == [e["seq"] for e in second["events"]]
    assert seqs == sorted(set(seqs))
    mid = tr.events_since(seqs[1], limit=100)
    assert [e["seq"] for e in mid["events"]] == seqs[2:]


def test_events_ring_overflow_old_cursor_is_gap():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0, max_events=100)
    tid = tr.create_task("job")
    for i in range(150):
        tr.note(tid, f"n{i}")
    page = tr.events_since(1, limit=10)
    assert page["gap"] is True
    assert page["latest_seq"] > 100


def test_snapshot_totals_mixed_cap_exact():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    for i in range(12):
        tid = tr.create_task(f"done {i}")
        tr.task_done(tid, verified=True)
    tr.create_task("queued one")
    run = tr.create_task("running one")
    tr.task_started(run)
    snap = tr.snapshot()
    assert snap["total"] == 14 and snap["finished_total"] == 12
    assert snap["active"] == 2 and snap["queued"] == 1
    assert snap["returned"] == len(snap["tasks"]) == 10
    assert snap["truncated"] is True


def test_queue_positions_renumber_after_cancel_head():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    ids = [tr.create_task(f"q{i}") for i in range(3)]
    assert [tr.get(i)["queue_position"] for i in ids] == [1, 2, 3]
    tr.request_cancel(ids[0])
    assert tr.get(ids[0])["queue_position"] is None
    assert [tr.get(i)["queue_position"] for i in ids[1:]] == [1, 2]


def test_create_cancelling_without_request_not_wedged():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("job", state="cancelling")
    card = tr.get(tid)
    # No executor and no cancel request: "cancelling" can
    # never confirm and wedges active forever.
    assert card["state"] == "queued", card
    assert tr.request_cancel(tid) is True
    assert tr.get(tid)["state"] == "killed"


def test_restore_waiting_without_approval_id_interrupted():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tr.restore_state({"tasks": [
        {"id": "w1", "goal": "g", "state": "waiting_approval",
         "approval_id": ""},
        {"id": "w2", "goal": "g", "state": "waiting_approval",
         "approval_id": "ap9"},
    ]})
    card = tr.get("w1")
    assert card["state"] == "interrupted", card
    assert "not" in card["detail"]
    assert tr.get("w2")["state"] == "waiting_approval"
    assert tr.snapshot()["orb_state"] == "waiting"


def test_restore_terminal_clears_pause_cancel_flags():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tr.restore_state({"tasks": [
        {"id": "d1", "goal": "g", "state": "done",
         "pause_requested": True, "cancel_requested": False,
         "steps": [{"index": 0, "label": "x",
                    "status": "done"}],
         "steps_total": 1},
        {"id": "e1", "goal": "g", "state": "error",
         "pause_requested": True},
    ]})
    for tid in ("d1", "e1"):
        card = tr.get(tid)
        assert card["pause_requested"] is False, card
        assert card["can_resume"] is False


def test_restore_done_beside_failed_step_unverified():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tr.restore_state({"tasks": [
        {"id": "d1", "goal": "g", "state": "done",
         "steps": [{"index": 0, "label": "x",
                    "status": "failed"}],
         "steps_total": 1}]})
    card = tr.get("d1")
    assert card["state"] == "unverified"
    assert card["fraction"] != 1.0


def test_orb_paused_plus_queued_then_background_acting():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    a = tr.create_task("paused one")
    tr.task_started(a)
    tr.request_pause(a)
    tr.mark_paused(a)
    tr.create_task("queued one")
    assert tr.snapshot()["orb_state"] == "paused"
    bg = tr.create_task("bg", lane="background")
    tr.task_started(bg)
    # Real acting work outranks the paused card; it is not
    # background_busy while foreground work is also active.
    assert tr.snapshot()["orb_state"] == "acting"


# -- SSE / WS / events endpoint ---------------------------------

def test_sse_negative_since_replays_from_start(tmp_path):
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("replay me")
    panel.progress.task_started(tid)
    with client.stream(
            "GET",
            "/api/panel/progress/stream?since=-5"
            "&max_seconds=0.3", headers=H) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "replay me" in body
    assert "event: snapshot" in body


def test_sse_reconnect_same_cursor_same_seqs(tmp_path):
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("job")
    panel.progress.note(tid, "one")
    bodies = []
    for _ in range(2):
        with client.stream(
                "GET",
                "/api/panel/progress/stream?since=0"
                "&max_seconds=0.3", headers=H) as resp:
            bodies.append("".join(resp.iter_text()))
    def seqs(body):
        out = []
        for line in body.splitlines():
            if line.startswith("data: ") and '"seq"' in line:
                out.append(json.loads(line[6:])["seq"])
        return out
    assert seqs(bodies[0]) == seqs(bodies[1])
    assert seqs(bodies[0]) == sorted(set(seqs(bodies[0])))


def test_events_endpoint_negative_and_huge_since(tmp_path):
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("job")
    panel.progress.task_started(tid)
    page = client.get("/api/panel/progress/events?since=-1",
                      headers=H).json()
    assert page["events"] and page["gap"] is False
    assert page["has_more"] is False
    huge = client.get(
        "/api/panel/progress/events?since=999999999999999999999",
        headers=H).json()
    assert huge["gap"] is True and huge["events"] == []
    assert huge["latest_seq"] == page["latest_seq"]


def test_ws_command_missing_text_is_malformed(tmp_path):
    panel, client = _mk(tmp_path)
    with client.websocket_connect("/api/ws", headers=H) as ws:
        ws.send_text('{"type":"command"}')
        frame = json.loads(ws.receive_text())
        assert frame["type"] == "error", frame
        ws.send_text('{"type":"ping"}')
        assert "pong" in ws.receive_text()


@pytest.mark.parametrize("frame", [
    '{"type":"PING"}',
    '{"type":"ping","ts":NaN}',
    '{"type":"command","text":"hi","wake_word":"'
    + "x" * 65 + '"}',
    '{"type":"command","text":"hi","speak":1}',
    '{"type":"command","text":"hi","wake_word":123}',
])
def test_ws_malformed_shapes_refused_socket_usable(tmp_path,
                                                   frame):
    panel, client = _mk(tmp_path)
    with client.websocket_connect("/api/ws", headers=H) as ws:
        ws.send_text(frame)
        assert "error" in ws.receive_text()
        ws.send_text('{"type":"ping"}')
        assert "pong" in ws.receive_text()


def test_ws_oversized_frame_refused_socket_usable(tmp_path):
    panel, client = _mk(tmp_path)
    with client.websocket_connect("/api/ws", headers=H) as ws:
        ws.send_text('{"type":"ping","pad":"' + "x" * 70000
                     + '"}')
        assert "error" in ws.receive_text()
        ws.send_text('{"type":"ping"}')
        assert "pong" in ws.receive_text()


def test_ws_empty_text_command_not_executed(tmp_path):
    panel, client = _mk(tmp_path)
    with client.websocket_connect("/api/ws", headers=H) as ws:
        ws.send_text('{"type":"command","text":"   "}')
        frame = json.loads(ws.receive_text())
        assert frame["data"]["ok"] is False
    assert client.get("/api/panel/tasks",
                      headers=H).json()["total"] == 0


# -- orb / avatar truth ------------------------------------------

def _agg(raw="idle", snap="idle", paused=False, voice="absent",
         bg=None):
    from friday.api.routes.panel import _orb_aggregate
    panel = NS(kill=NS(tripped=False), paused=paused,
               orb_state=NS(value=raw),
               progress=NS(snapshot=lambda: {"orb_state": snap}),
               background=None if bg is None
               else NS(status=lambda: bg))
    if voice != "absent":
        panel.voice = NS(enabled=voice)
    return _orb_aggregate(panel)


def test_orb_listening_voice_off_not_listening():
    assert _agg(raw="listening", voice=False) == "idle"
    assert _agg(raw="listening", snap="acting",
                voice=False) == "acting"
    assert _agg(raw="listening", snap="waiting",
                voice=False) == "waiting"


def test_orb_listening_voice_corrupt_unknown():
    assert _agg(raw="listening", voice="yes") == "unknown"
    assert _agg(raw="listening", voice=None) == "unknown"


def test_orb_listening_voice_on_stays_listening():
    assert _agg(raw="listening", voice=True) == "listening"
    # No voice lane attached (fake): raw stands, as before.
    assert _agg(raw="listening") == "listening"


def test_orb_raw_acting_does_not_outrank_pause():
    assert _agg(raw="acting", paused=True) == "paused"
    assert _agg(raw="listening", paused=True,
                voice=True) == "paused"
    assert _agg(raw="thinking", paused=True) == "paused"


def test_orb_progress_acting_outranks_pause():
    # Cooperative pause: a step genuinely still running is
    # acting, not paused, until the executor confirms hold.
    assert _agg(snap="acting", paused=True) == "acting"
    assert _agg(snap="waiting", paused=True) == "waiting"
    assert _agg(raw="waiting", paused=True) == "waiting"


def test_orb_error_beside_progress_paused_is_paused():
    assert _agg(raw="error", snap="paused") == "paused"
    assert _agg(raw="error", paused=True) == "paused"
    assert _agg(raw="error") == "error"


def test_daemon_orb_progress_acting_not_idle(tmp_path):
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("job")
    panel.progress.task_started(tid)
    status = panel.daemon.status()
    assert status["progress"]["orb_state"] == "acting"
    assert status["orb"] == "acting", status["orb"]
    assert panel.daemon.orb_status()["orb"] == "acting"


def test_daemon_orb_corrupt_raw_unknown_degraded(tmp_path):
    panel, client = _mk(tmp_path)
    panel.orb_state = NS(value="banana")
    status = panel.daemon.status()
    assert status["orb"] == "unknown", status["orb"]
    assert status["health"] == "degraded"
    assert any("orb" in r for r in status["degraded_reasons"])


def test_daemon_orb_progress_waiting_outranks_acting(tmp_path):
    from friday.api.routes.panel import OrbState
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("job")
    panel.progress.task_started(tid)
    panel.progress.waiting_approval(tid, approval_id="ap1")
    panel.orb_state = OrbState.ACTING
    status = panel.daemon.status()
    assert status["pending_approvals"] == 0
    assert status["orb"] == "waiting", status["orb"]


def test_panel_orb_listening_voice_off_agrees_daemon(tmp_path):
    from friday.api.routes.panel import OrbState
    panel, client = _mk(tmp_path)
    assert panel.voice.enabled is False
    panel.orb_state = OrbState.LISTENING
    orb = client.get("/api/panel/orb", headers=H).json()
    assert orb["state"] != "listening", orb
    assert orb["daemon"]["orb"] != "listening", orb["daemon"]
    assert orb["voice"]["enabled"] is False


def test_orb_post_acting_while_paused_aggregate_paused(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    resp = client.post("/api/panel/orb", headers=H,
                       json={"state": "acting"})
    assert resp.status_code == 200
    assert resp.json()["foreground_state"] == "acting"
    assert resp.json()["state"] == "paused", resp.json()
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "paused"


def test_frontend_progress_poll_keeps_listening_paused():
    fn = HTML.split("function setOrbFromProgress", 1)[1][:900]
    assert "listening" in fn, fn
    assert "paused" in fn, fn


def test_shell_orb_listening_needs_voice_enabled():
    assert "voice" in SHELL_ORB
    assert "enabled" in SHELL_ORB.split("KNOWN_STATES", 1)[1][:600]


# -- settings ----------------------------------------------------

def test_settings_redacted_placeholder_keeps_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    assert panel.profile.settings["apps.browser"] == SECRET
    resp = client.put("/api/panel/settings", headers=H, json={
        "settings": {"apps.browser": "<redacted>"}})
    assert resp.status_code == 200, resp.text
    # Saving the placeholder back is a no-op, not a clobber.
    assert panel.profile.settings["apps.browser"] == SECRET
    assert resp.json()["changed"] == []
    assert SECRET not in resp.text


def test_settings_placeholder_mixed_batch_keeps_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    resp = client.put("/api/panel/settings", headers=H, json={
        "settings": {"apps.browser": "<redacted>",
                     "apps.file_manager": "rusty"}})
    assert resp.status_code == 200, resp.text
    assert panel.profile.settings["apps.browser"] == SECRET
    assert panel.profile.settings["apps.file_manager"] == "rusty"
    assert resp.json()["changed"] == ["apps.file_manager"]


def test_settings_placeholder_without_secret_rejected(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/settings", headers=H, json={
        "settings": {"apps.browser": "<redacted>",
                     "apps.file_manager": "rusty"}})
    # The placeholder is not a value; whole batch rejected.
    assert resp.status_code == 422, resp.text
    assert panel.profile.settings.get("apps.browser") != \
        "<redacted>"
    assert panel.profile.settings.get("apps.file_manager") != \
        "rusty"


def test_settings_invalid_batch_whole_reject_variants(tmp_path):
    panel, client = _mk(tmp_path)
    for bad in ({"voice.speed": float("nan")},
                {"ui.orb_always_visible": 1},
                {"apps.browser": "brave", "voice.speed": -1}):
        resp = client.put(
            "/api/panel/settings",
            headers={**H, "Content-Type": "application/json"},
            content=json.dumps({"settings": bad}))
        assert resp.status_code == 422, (bad, resp.text)
    values = client.get("/api/panel/settings",
                        headers=H).json()["values"]
    assert values["apps.browser"] == ""


def test_settings_view_corrupt_shell_invalid_named(tmp_path):
    panel, client = _mk(tmp_path)
    panel.profile.settings["shell.autostart"] = "yes"
    panel.profile.settings["shell.update_check"] = 1
    view = client.get("/api/panel/settings", headers=H).json()
    assert view["values"]["shell.autostart"] is False
    assert view["values"]["shell.update_check"] is False
    assert "shell.autostart" in view["invalid"]
    assert "shell.update_check" in view["invalid"]
    orb = client.get("/api/panel/orb", headers=H).json()
    assert orb["shell"] == {"autostart": False,
                            "update_check": False}


def test_frontend_settings_truth_rendered():
    fn = HTML.split("async function refreshSettings", 1)[1][:6000]
    assert "view.invalid" in fn, fn[:400]
    assert "migration_notes" in fn
    assert "applied" in fn and "errors" in fn


def test_settings_applied_error_reported_not_fake_applied(
        tmp_path):
    panel, client = _mk(tmp_path)

    def boom(settings):
        raise RuntimeError("surface exploded")
    panel.surface = NS(apply_settings=boom)
    resp = client.put("/api/panel/settings", headers=H, json={
        "settings": {"apps.browser": "brave"}})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["values"]["apps.browser"] == "brave"
    assert "surface" in body["applied"]["errors"], body["applied"]


def test_profile_swap_settings_view_live(tmp_path):
    from friday.profile import Profile
    panel, client = _mk(tmp_path)
    candidate = Profile(
        user_name="T",
        settings={"apps.browser": "brave",
                  "ui.orb_always_visible": False})
    panel.apply_profile_update(candidate)
    view = client.get("/api/panel/settings", headers=H).json()
    assert view["values"]["apps.browser"] == "brave"
    assert view["values"]["ui.orb_always_visible"] is False
    orb = client.get("/api/panel/orb", headers=H).json()
    assert orb["always_visible"] is False


def test_concurrent_settings_same_key_one_value_wins(tmp_path):
    panel, client = _mk(tmp_path)
    errors = []

    def put(value):
        resp = client.put("/api/panel/settings", headers=H, json={
            "settings": {"apps.browser": value}})
        if resp.status_code != 200:
            errors.append(resp.status_code)
    threads = [threading.Thread(target=put, args=(v,))
               for v in ("brave", "chrome", "firefox", "edge")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert panel.profile.settings["apps.browser"] in (
        "brave", "chrome", "firefox", "edge")
    view = client.get("/api/panel/settings", headers=H).json()
    assert view["values"]["apps.browser"] == \
        panel.profile.settings["apps.browser"]


def test_secret_setting_no_echo_any_surface(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for path in ("/api/panel/settings", "/api/panel/profile",
                 "/api/panel/orb", "/api/panel/profiles/export",
                 "/api/status", "/api/panel/daemon"):
        resp = client.get(path, headers=H)
        assert SECRET not in resp.text, path


def test_settings_duplicate_json_keys_refused(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.put(
        "/api/panel/settings",
        headers={**H, "Content-Type": "application/json"},
        content='{"settings":{"apps.browser":"brave",'
                '"apps.browser":"chrome"}}')
    assert resp.status_code == 422, resp.text
    assert panel.profile.settings.get("apps.browser") not in (
        "brave", "chrome")


@pytest.mark.parametrize("body", [
    {"settings": {}},
    {"settings": {"apps.browser": "brave"}, "extra": 1},
])
def test_settings_malformed_bodies_refused(tmp_path, body):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/settings", headers=H, json=body)
    assert resp.status_code == 422, resp.text


# -- approvals ---------------------------------------------------

def test_approval_toggle_mutation_once_refused(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    panel.approvals[aid].toggle = "messaging"
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 409, resp.text
    assert panel.approvals[aid].status == "pending"


def test_approval_toggle_mutation_always_mints_no_rule(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    panel.approvals[aid].toggle = "messaging"
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "always"})
    assert resp.status_code == 409, resp.text
    assert client.get("/api/panel/standing-rules",
                      headers=H).json()["rules"] == []


def test_approval_binding_mismatch_deny_still_clears(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    panel.approvals[aid].amount = 99999.0
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "deny"})
    # Deny executes nothing: a corrupt/mutated card must be
    # clearable, not wedged pending forever.
    assert resp.status_code == 200, resp.text
    assert panel.approvals[aid].status == "denied"
    assert client.get("/api/panel/approvals",
                      headers=H).json()["total"] == 0


def test_terminal_approval_while_paused_left_pending(tmp_path):
    from friday.api.routes.panel import Approval
    panel, client = _mk(tmp_path)
    act = "terminal:echo hello128"
    panel._add_approval(Approval(
        "t1", "coding", act, "echo hello128", None,
        binding=_binding(act, None, "echo hello128", "coding")))
    client.post("/api/panel/daemon/pause", headers=H)
    resp = client.post("/api/panel/approvals/t1/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is False, body
    assert "paused" in body["detail"]
    assert panel.approvals["t1"].status == "pending"
    assert not body.get("terminal_result")
    client.post("/api/panel/daemon/resume", headers=H)
    resp = client.post("/api/panel/approvals/t1/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["terminal_result"]["ok"] is True
    assert "hello128" in \
        resp.json()["terminal_result"]["stdout"]


def test_approval_expiry_extended_years_not_decidable(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    panel.approvals[aid].expires_at = \
        time.time() + 10 * 365 * 86400
    listed = client.get("/api/panel/approvals", headers=H).json()
    assert listed["total"] == 0, listed
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code in (404, 410), resp.text
    assert client.get("/api/panel/standing-rules",
                      headers=H).json()["rules"] == []


def test_approval_created_in_future_not_decidable(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    panel.approvals[aid].created_at = time.time() + 86400
    panel.approvals[aid].expires_at = time.time() + 2 * 86400
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "always"})
    assert resp.status_code in (404, 409, 410), resp.text
    assert client.get("/api/panel/standing-rules",
                      headers=H).json()["rules"] == []


def test_double_approve_concurrent_one_wins(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    codes = []

    def decide():
        resp = client.post(
            f"/api/panel/approvals/{aid}/decide",
            headers=H, json={"decision": "once"})
        codes.append(resp.status_code)
    threads = [threading.Thread(target=decide) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200, 404, 404, 404], codes
    assert panel.approvals[aid].status == "approved"


def test_approve_after_reject_no_rule(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    assert client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "deny"}
                       ).status_code == 200
    for decision in ("once", "always"):
        assert client.post(
            f"/api/panel/approvals/{aid}/decide", headers=H,
            json={"decision": decision}).status_code == 404
    assert client.get("/api/panel/standing-rules",
                      headers=H).json()["rules"] == []


def test_task_approval_while_paused_queues_not_runs(tmp_path):
    from friday.api.routes.panel import Approval, PanelTask
    panel, client = _mk(tmp_path)
    act, det = "task:pay 5 to alice", "pay 5 to alice"
    panel.tasks["taskA"] = PanelTask(
        id="taskA", goal=det, status="waiting_approval",
        approval_id="apA", toggle="shopping_payments")
    panel._add_approval(Approval(
        "apA", "shopping_payments", act, det, 5.0,
        task_id="taskA",
        binding=_binding(act, 5.0, det, "shopping_payments")))
    panel.progress.create_task(det, task_id="taskA")
    panel.progress.waiting_approval("taskA", approval_id="apA")
    client.post("/api/panel/daemon/pause", headers=H)
    resp = client.post("/api/panel/approvals/apA/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    # Approved into pause: queued with honest wording, the
    # task itself never ran while paused.
    assert panel.tasks["taskA"].status == "queued"
    assert "paused" in panel.tasks["taskA"].result


def test_frontend_approval_card_always_shows_toggle():
    card = HTML.split('class="approval"', 1)[1][:900]
    assert "a.toggle" in card
    assert "a.detail || a.toggle" not in card, card


def test_approval_card_head_tail_both_fields():
    from friday.api.routes.panel import Approval
    action = "pay " + "x" * 3000 + " TO alice@example.com"
    detail = "note " + "y" * 5000 + " LIMIT 5 ONLY"
    card = Approval("long", "shopping_payments", action, detail,
                    5.0, binding="b").to_dict()
    assert card["action"].startswith("pay ")
    assert "alice@example.com" in card["action"]
    assert "LIMIT 5 ONLY" in card["detail"]
    assert "truncated" in card["action"]
    assert "truncated" in card["detail"]


@pytest.mark.parametrize("raw", [
    '{"decision":"always","cap":NaN}',
    '{"decision":"always","cap":Infinity}',
    '{"decision":"ONCE"}',
    '{"decision":"once","cap":5}',
    '{"decision":"always","cap":-5}',
])
def test_approval_decide_malformed_refused_pending(tmp_path, raw):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    resp = client.post(
        f"/api/panel/approvals/{aid}/decide",
        headers={**H, "Content-Type": "application/json"},
        content=raw)
    assert resp.status_code == 422, resp.text
    assert panel.approvals[aid].status == "pending"


# -- health / log / update / autostart / corrupt state -----------

def test_health_paused_plus_degraded_says_degraded(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    panel.degraded_notices.append("inbox unreadable")
    health = client.get("/api/health", headers=H).json()
    assert health["status"] == "degraded"
    assert health["degraded"] is True


def test_health_corrupt_pause_unknown(tmp_path):
    panel, client = _mk(tmp_path)
    panel.paused = "false"
    health = client.get("/api/health", headers=H).json()
    assert health["status"] == "unknown"
    assert health["degraded"] is True
    status = client.get("/api/status", headers=H).json()
    assert status["mode"] == "unknown"
    assert status["online"] is False


def test_daemon_degraded_reasons_truncation_flag(tmp_path):
    panel, client = _mk(tmp_path)
    panel.daemon._tick_errors = {
        f"loop{i}": "boom" for i in range(30)}
    status = panel.daemon.status()
    assert status["health"] == "degraded"
    assert len(status["degraded_reasons"]) == 20
    assert status["degraded_reasons_truncated"] is True


def test_autostart_status_disabled_installed_not_enabled():
    from friday.daemon.autostart import AutostartManager
    out = "TaskName: \\JARVIS Daemon\nStatus: Disabled\n"
    mgr = AutostartManager(runner=lambda argv: (0, out))
    result = mgr.status()
    assert result["installed"] is True
    assert result["enabled"] is False
    assert result["state"] == "Disabled"
    assert result["unknown"] is False


def test_autostart_status_garbage_success_unknown():
    from friday.daemon.autostart import AutostartManager
    for out in ("", "hello world", "Status: Ready\n"):
        mgr = AutostartManager(
            runner=lambda argv, o=out: (0, o))
        result = mgr.status()
        assert result["unknown"] is True, (out, result)
        assert result["enabled"] is None


def test_autostart_uninstall_still_present_not_claimed():
    from friday.daemon.autostart import AutostartManager
    calls = []

    def runner(argv):
        calls.append(argv)
        if "/Delete" in argv:
            return 0, "SUCCESS"
        return 0, "TaskName: \\JARVIS Daemon\nStatus: Ready\n"
    mgr = AutostartManager(runner=runner)
    result = mgr.uninstall()
    assert result["uninstalled"] is False
    assert "still present" in result["detail"]


def test_autostart_status_access_denied_unknown_not_absent():
    from friday.daemon.autostart import AutostartManager
    mgr = AutostartManager(
        runner=lambda argv: (1, "ERROR: Access is denied."))
    result = mgr.status()
    assert result["unknown"] is True
    assert result["installed"] is False
    assert result["enabled"] is None


@pytest.mark.parametrize("raw,needle", [
    ("api_key=sk-proj-1234567890abcdefghij done", "sk-proj"),
    ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
     "abcdefghijklmnopqrstuvwxyz"),
    ("password: hunter2hunter2", "hunter2hunter2"),
    ("otp 482910 for login", "482910"),
    ("card 4111 1111 1111 1111 charged", "4111"),
    ("https://example.com/cb?token=supersecretvalue&x=1",
     "supersecretvalue"),
])
def test_daemon_log_redact_shapes(raw, needle):
    from friday.daemon.logs import redact
    assert needle not in redact(raw)


def test_daemon_log_redact_keeps_normal_line():
    from friday.daemon.logs import redact
    line = "task done in 3s; 2 steps verified"
    assert redact(line) == line


def test_shell_kill_text_reports_durable_cleanup():
    kill = SHELL_PANEL.split('getElementById("kill")', 1)[1][:900]
    assert "durable" in kill, kill
    assert "cleanup" in kill, kill


def test_shell_update_consent_and_install_guards():
    assert "fresh.update_check !== true" in SHELL_PANEL
    install = SHELL_PANEL.split(
        'getElementById("installupdate")', 1)[1].split(
        "Installing update", 1)[0]
    assert "btn.disabled = true" in install
    assert "install_pending_update" in SHELL_PANEL
    # Dismiss hides; a later check may re-prompt, never install.
    assert SHELL_PANEL.count("install_pending_update") == 1


def test_corrupt_inbox_quarantined_not_wiped(tmp_path):
    panel, client = _mk(tmp_path)
    panel.approvals.clear()
    panel.tasks.clear()
    path = panel._inbox_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    panel._load_inbox()
    assert panel.approvals == {} and panel.tasks == {}
    assert not path.exists()
    quarantined = list(path.parent.glob(
        "approvals-tasks.json.corrupt-*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "{not json"
    assert any("quarantined" in n
               for n in panel.degraded_notices)


def test_restart_running_task_held_wording(tmp_path):
    panel, client = _mk(tmp_path)
    panel.approvals.clear()
    panel.tasks.clear()
    path = panel._inbox_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "approvals": [],
        "tasks": [{"id": "t1", "goal": "open notepad",
                   "status": "running"}]}), encoding="utf-8")
    panel._load_inbox()
    task = panel.tasks["t1"]
    assert task.status == "queued"
    assert "interrupted by restart" in task.result
    assert "not run automatically" in task.result
    assert "re-issue" in task.result


def test_profile_switch_pointer_only_until_restart(tmp_path):
    panel, client = _mk(tmp_path)
    # Persist current profile, then a second profile folder.
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    from friday.profile import Profile
    panel.store.save(Profile(user_name="Other"))
    resp = client.post("/api/panel/profiles/switch", headers=H,
                       json={"name": "other"})
    assert resp.status_code == 200, resp.text
    assert "restart" in resp.json()["detail"]
    # Running panel still serves the booted profile.
    assert client.get("/api/panel/profile",
                      headers=H).json()["user_name"] == "T"
    listed = client.get("/api/panel/profiles", headers=H).json()
    assert listed["active"] == "other"
