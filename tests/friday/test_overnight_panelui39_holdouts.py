"""Overnight panelui39 holdouts: panel frontend completeness.

backup37 added profile backup/restore API routes with no
panel.html wiring, and the app's 1 MB body cap made restore
unreachable for archives over ~750 KB. This stream wires the
UI (download + upload with collision/invalid truth, exclusion
and authority-stripping display), fixes command-outcome
display (a selector clarify was crashing on ``r.task.id`` and
never showing its question), kill/progress/download state
truth, and pins the whole HTML<->API contract: every api()
literal resolves to a real route with the right method, every
static control has a handler, and every route not reachable
from the panel is classified API-only below with a reason.
A new route or button fails here until it is wired or
classified. Fakes/TestClient/tmp only; voice off.
"""
from __future__ import annotations

import base64
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
PANEL_PY = (ROOT / "friday/api/routes/panel.py").read_text(
    encoding="utf-8")
STATIC, JS = HTML.split("<script>", 1)


def _routes():
    main, ui = PANEL_PY.split("def build_ui_router", 1)
    routes = [(m.upper(), "/api/panel" + p) for m, p in re.findall(
        r'@router\.(get|post|put|delete|patch)\("([^"]+)"', main)]
    routes += [(m.upper(), p) for m, p in re.findall(
        r'@router\.(get|post|put|delete|patch)\("([^"]+)"', ui)]
    return routes


# Dynamic api("prefix/" + id + "/suffix") constructions: the
# suffixes each prefix is actually concatenated with in the
# panel. Anything else under that prefix is API-only, so a
# prefix must not overclaim (credentials/ is rotate, not
# inject).
_DYNAMIC = {
    ("POST", "/api/panel/approvals/"): ["{approval_id}/decide"],
    ("DELETE", "/api/panel/credentials/"): ["{handle_id}"],
    ("POST", "/api/panel/credentials/"): ["{handle_id}/rotate"],
    ("DELETE", "/api/panel/jobs/"): ["{job_id}"],
    ("PUT", "/api/panel/memory/"): ["{kind}/{ref}"],
    ("DELETE", "/api/panel/memory/"): ["{kind}/{ref}"],
    ("POST", "/api/panel/memory-import/candidates/"):
        ["{fact_id}/review"],
    ("POST", "/api/panel/notifications/"): ["{ref}/read"],
    ("POST", "/api/panel/progress/"):
        ["{task_id}/cancel", "{task_id}/pause",
         "{task_id}/resume"],
    ("DELETE", "/api/panel/router/providers/"):
        ["{provider_id}/key"],
    ("POST", "/api/panel/router/providers/"):
        ["{provider_id}/key", "{provider_id}/test"],
    ("DELETE", "/api/panel/standing-rules/"): ["{rule_id}"],
    ("POST", "/api/panel/toggles/"): ["{toggle}"],
}


def _api_calls():
    calls = []
    for m in re.finditer(r'api\(\s*(["\'`])(/api/[^"\'`]+)\1', JS):
        tail = JS[m.end():m.end() + 400]
        nxt = tail.find("api(")
        if nxt >= 0:
            tail = tail[:nxt]
        mm = re.search(r'method:\s*"([A-Z]+)"', tail)
        calls.append((mm.group(1) if mm else "GET", m.group(2)))
    return calls


def _resolved():
    routes = set(_routes())
    used = set()
    for method, lit in sorted(set(_api_calls())):
        lit = lit.split("?")[0]
        if (method, lit) in _DYNAMIC:
            for suffix in _DYNAMIC[(method, lit)]:
                assert (method, lit + suffix) in routes, (
                    method, lit, suffix)
                used.add((method, lit + suffix))
        elif "${" in lit:
            hit = [p for (m, p) in routes if m == method
                   and len(p.split("/")) == len(lit.split("/"))
                   and all(a == b or "${" in a
                           or (b.startswith("{")
                               and b.endswith("}"))
                           for a, b in zip(lit.split("/"),
                                           p.split("/")))]
            assert hit, (method, lit)
            used.update((method, p) for p in hit)
        else:
            assert (method, lit) in routes, (method, lit)
            used.add((method, lit))
    return used


# Routes intentionally not reachable from panel.html, grouped
# by why. Panel-reachable means a control/poll in the page;
# everything else is for native/shell/other clients, the
# conversation lane, or diagnostics.
_API_ONLY = {
    # page itself / shell-native surfaces
    ("GET", "/"), ("GET", "/panel"),
    ("POST", "/api/panel/orb"),
    ("GET", "/api/panel/daemon"),
    ("POST", "/api/panel/daemon/{action}"),
    ("GET", "/api/panel/abilities"),
    ("GET", "/api/panel/abilities/{ability_id}"),
    ("POST", "/api/panel/abilities/{ability_id}/load"),
    ("GET", "/api/panel/terminal/system"),
    ("POST", "/api/panel/terminal"),
    ("GET", "/api/panel/modes"),
    ("GET", "/api/panel/briefing"),
    ("GET", "/api/panel/benchmark/agent-desktop"),
    # conversation/command lane equivalents of panel controls
    ("POST", "/api/panel/conversation"),
    ("POST", "/api/panel/tasks"),
    ("GET", "/api/panel/tasks/{task_id}"),
    ("POST", "/api/panel/operator/run"),
    ("GET", "/api/panel/routines"),
    ("POST", "/api/panel/memory"),
    ("GET", "/api/panel/standing-rules"),  # in profile payload
    ("POST", "/api/panel/approvals"),  # creation is internal
    ("PUT", "/api/panel/jobs/{job_id}"),  # edit via chat/API
    ("PATCH", "/api/panel/jobs/{job_id}"),
    ("POST", "/api/panel/jobs/run-due"),
    # people merge/exclude via conversation/API lane
    ("POST", "/api/panel/people/merge/{suggestion_id}/confirm"),
    ("POST", "/api/panel/people/exclude-chat"),
    # progress streaming for header-capable native clients;
    # the panel polls /progress (EventSource cannot send key)
    ("GET", "/api/panel/progress/events"),
    ("GET", "/api/panel/progress/stream"),
    ("GET", "/api/panel/progress/{task_id}"),
    # diagnostics / status views with no panel control
    ("GET", "/api/panel/capabilities"),
    ("POST", "/api/panel/brain/plan"),
    ("GET", "/api/panel/brain/quota"),
    ("GET", "/api/panel/windows/health"),
    ("POST", "/api/panel/windows/route"),
    ("GET", "/api/panel/router/models"),
    ("POST", "/api/panel/router/explain"),
    ("GET", "/api/panel/router/lifecycle"),
    ("GET", "/api/panel/router/local"),
    ("POST", "/api/panel/router/local/probe"),
    ("GET", "/api/panel/queue"),
    ("POST", "/api/panel/queue"),
    ("GET", "/api/panel/repair"),
    ("POST", "/api/panel/repair/rollback/{snapshot_id}"),
    ("GET", "/api/panel/background"),
    ("GET", "/api/panel/background/lanes"),
    ("GET", "/api/panel/onboarding/models"),
    ("GET", "/api/panel/escalation"),
    ("POST", "/api/panel/escalation/assess"),
    ("GET", "/api/panel/memory-import"),
    ("GET", "/api/panel/people/told-whom"),
    ("GET", "/api/panel/memory-brain"),
    ("POST", "/api/panel/memory-brain/recall"),
    ("POST", "/api/panel/memory-brain/consolidation/propose"),
    ("POST",
     "/api/panel/memory-brain/consolidation/{diff_id}/decide"),
    ("POST", "/api/panel/memory-brain/core/propose"),
    ("POST", "/api/panel/memory-brain/core/{proposal_id}/decide"),
    ("POST", "/api/panel/memory-brain/extract"),
    ("GET", "/api/panel/hardening"),
    ("POST", "/api/panel/hardening/offline-drill"),
    ("POST", "/api/panel/observer/run-once"),
    # carried in a list payload the panel already renders
    ("GET", "/api/panel/credentials/{handle_id}/presence"),
    ("GET", "/api/panel/signin/plan"),
    # credential injection is broker-internal, never a button
    ("POST", "/api/panel/credentials/{handle_id}/inject"),
    # panel resume re-POSTs /voice/download with fresh consent
    ("POST", "/api/panel/voice/download/retry"),
}


def test_every_api_literal_resolves_to_a_real_route():
    used = _resolved()
    assert ("GET", "/api/panel/profiles/backup") in used
    assert ("POST", "/api/panel/profiles/restore") in used


def test_every_route_is_panel_reachable_or_classified():
    routes = set(_routes())
    used = _resolved()
    assert routes - used == _API_ONLY, (
        "unclassified routes: "
        f"{sorted(routes - used - _API_ONLY)}; "
        "stale API-only entries: "
        f"{sorted(_API_ONLY - (routes - used))}")


def test_every_static_control_is_wired():
    for bid in re.findall(r'<button[^>]*id="([^"]+)"', STATIC):
        assert (f'$("{bid}").onclick' in JS
                or f'$("{bid}").addEventListener' in JS), bid
    for tag, iid in re.findall(
            r'<(input|select|textarea)[^>]*id="([^"]+)"', STATIC):
        assert f'$("{iid}")' in JS or f'"{iid}"' in JS, (tag, iid)


def test_dynamic_buttons_have_bindings():
    # data-* carriers read via dataset, not bound as buttons.
    carriers = {"id", "kind", "user", "type", "key-for"}
    for attr in sorted(set(re.findall(
            r'data-([a-z][a-z0-9-]*)="', JS))):
        if attr in carriers:
            continue
        assert (f'[data-{attr}]' in JS
                or f'data-{attr}"' in JS), attr


def test_backup_restore_ui_wiring_and_truth():
    for cid in ("profileBackup", "profileRestore",
                "profileRestoreFile", "profileRestoreCollision",
                "profileBackupOut"):
        assert f'id="{cid}"' in STATIC, cid
        assert f'$("{cid}")' in JS, cid
    assert 'accept=".zip,application/zip"' in STATIC
    assert '<option value="refuse">' in STATIC
    assert '<option value="rename">' in STATIC
    # download: validated payload, blob, exclusions/warnings
    assert "content_base64" in JS and "createObjectURL" in JS
    assert "Excluded from the backup" in JS
    assert "r.excluded" in JS and "r.warnings" in JS
    # restore: collision + invalid are named refusals where
    # nothing was restored; stripped authority is displayed
    assert "e.status === 409" in JS and "e.status === 422" in JS
    assert JS.count("nothing was restored") >= 3
    assert "Authority stripped on restore" in JS
    assert "stripped_authority" in JS
    assert "Active profile unchanged" in JS
    # client-side size refusal names the transport limit
    assert "_BACKUP_B64_MAX = 45000000" in JS


def test_command_outcome_display_truth():
    # Selector clarify/confirm: question shown, waiting state,
    # reply box focused; never the old r.task.id crash.
    assert '"clarify", "clarify_unknown", "confirm"' in JS
    assert "waiting for your answer" in JS
    assert 'setState("waiting")' in JS
    assert "r.task && r.task.id" in JS
    assert '"Operator task queued: " + r.task.id' not in JS
    for status, state in (("paused", "paused"),
                          ("killed", "killed")):
        assert f'status === "{status}"' in JS
        assert f'setState("{state}")' in JS
    assert "Outcome unknown" in JS
    assert 'setState("unknown")' in JS
    # kill-blocked command reads killed, not generic error
    assert "/kill switch/i" in JS


def test_kill_and_progress_state_truth():
    assert "cleanup_pending" in JS and "cleanup_errors" in JS
    assert "Kill switch state unknown" in JS
    assert "r.killed === true" in JS and "r.killed === false" in JS
    # pause/cancel/resume refusal (200 + false) is announced
    assert "cancel_requested" in JS and "pause_requested" in JS
    assert "did not accept it" in JS
    # progress never reads 100 before done, either bar
    assert 't.state === "done" ? 100 : 99' in JS
    assert 'job.status === "done" ? 100 : 99' in JS
    # yearly jobs: create + render (paneljobs22 API side)
    assert 'kind: yearly ? "yearly"' in JS
    assert 'j.kind === "yearly"' in JS
    assert 'id="jobMonth"' in STATIC
    assert 'id="jobMonthDay"' in STATIC


def test_extracted_js_parses(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = re.findall(r"<script>(.*?)</script>", HTML, re.S)
    assert len(script) == 1
    path = tmp_path / "panel.js"
    path.write_text(script[0], encoding="utf-8")
    out = subprocess.run([node, "--check", str(path)],
                         capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr


def test_restore_transport_over_1mb_and_other_routes_capped(
        tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    store = ProfileStore(tmp_path / "root")
    profile = Profile(user_name="Exporter")
    store.create(profile)
    folder = store.profile_dir("Exporter")
    (folder / "memory").mkdir(exist_ok=True)
    # Incompressible: archive + base64 body both exceed 1 MB,
    # the size the old body cap silently made unrestorable.
    (folder / "memory" / "blob.bin").write_bytes(
        random.Random(39).randbytes(900_000))
    (folder / ".env").write_text("KEY=sk-" + "f" * 24, encoding="utf-8")
    panel = PanelState(
        profile=store.load("Exporter"), store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as c:
        r = c.get("/api/panel/profiles/backup")
        assert r.status_code == 200, r.text
        body = r.json()
        assert len(body["content_base64"]) > 1_000_000
        assert any(e["path"] == ".env" for e in body["excluded"])
        assert b"sk-" + b"f" * 24 not in base64.b64decode(
            body["content_base64"])
        # collision refusal is 409, invalid archive is 422
        r2 = c.post("/api/panel/profiles/restore", json={
            "content_base64": body["content_base64"]})
        assert r2.status_code == 409, r2.text
        r3 = c.post("/api/panel/profiles/restore", json={
            "content_base64": base64.b64encode(
                b"not a zip").decode()})
        assert r3.status_code == 422, r3.text
        # rename restore of the >1 MB body actually lands
        r4 = c.post("/api/panel/profiles/restore", json={
            "content_base64": body["content_base64"],
            "on_collision": "rename"})
        assert r4.status_code == 200, r4.text
        out = r4.json()
        assert out["folder"] != "exporter"
        assert "stripped_authority" in out
        assert "active profile unchanged" in out["note"]
        restored = (tmp_path / "root" / out["folder"]
                    / "memory" / "blob.bin")
        assert restored.stat().st_size == 900_000
        # the exemption is exactly this route: other routes
        # keep the 1 MB cap, and restore still validates JSON
        r5 = c.post("/api/panel/command",
                    json={"text": "x" * 1_100_000})
        assert r5.status_code == 413, r5.text
        r6 = c.post("/api/panel/profiles/restore",
                    content=b"{" + b"x" * 1_100_000,
                    headers={"Content-Type": "application/json"})
        assert r6.status_code == 422, r6.text
        # trailing-slash / other-method lookalikes stay capped
        r7 = c.post("/api/panel/profiles/restore/",
                    json={"content_base64": "x" * 1_100_000})
        assert r7.status_code == 413, r7.text
