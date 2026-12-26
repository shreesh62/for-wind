"""Overnight crazy192 holdouts: panel/orb round6.

Deeper shapes probed at base e6001f83, beyond crazy174:
an "always" terminal approval executed and minted its
standing rule under global pause (the pause guard only
covered "once"); approval creation under a tripped kill
queued a card that became decidable after reset, and a
secret-bearing action/detail created a card whose binding
could never survive redacted persistence; redacted-marker
spellings past the two exact forms clobbered a stored
secret setting, and numbered/wrapped placeholder keys
counted as real; the orb lane called valid paused/
blocked/cancelling panel tasks "unknown", ignored corrupt
approval statuses as idle, while the daemon orb diverged
on background/corrupt/unknown lanes; kill cleanup left
paused/blocked/cancelling panel tasks and progress-only
cards alive to resurrect after reset; a corrupt progress
state counted active but summarised "nothing running"
with an idle orb and serialised verbatim; backup member
exclusion missed script/installer suffixes and nested
runtime dirs, and restore accepted a missing/non-string
manifest identity, duplicate manifest keys, runtime/
executable directory members, non-Unix symlink members
and Unicode-normalisation collisions; a stale second
panel instance persisting its inbox resurrected decided
approvals and dropped the other instance's entries; a
secret-shaped profile name leaked through rename/backup
identity. Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import threading
import unicodedata
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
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


def _pay(client, action="pay 500 to alice192"):
    return client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments", "action": action,
        "detail": "alice@example.com", "amount": 500})


def _decide(client, aid, decision, **kw):
    return client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H,
                       json={"decision": decision, **kw})


def _terminal_approval(panel, aid="t192"):
    from friday.api.routes.panel import Approval
    from friday.mechanisms import exact_approval_binding
    action = "terminal:echo hi192"
    approval = Approval(
        aid, "coding", action, "echo hi192", None,
        binding=exact_approval_binding(
            action, None, "echo hi192", toggle="coding"))
    panel._add_approval(approval)
    return aid


# -- pause/kill/toggle vs approval decide + create ---------------

def test_always_terminal_under_pause_refused_then_resume(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _terminal_approval(panel)
    client.post("/api/panel/daemon/pause", headers=H)
    resp = _decide(client, aid, "always")
    body = resp.json()
    assert body.get("ok") is False, resp.text
    assert "paused" in resp.text.lower()
    assert panel.approvals[aid].status == "pending"
    assert panel.profile.standing_rules == []
    # Deny still clears under pause; a fresh card decided
    # always after resume executes and mints exactly once.
    assert _decide(client, aid, "deny").status_code == 200
    aid2 = _terminal_approval(panel, "t192b")
    client.post("/api/panel/daemon/resume", headers=H)
    resp = _decide(client, aid2, "always")
    assert resp.status_code == 200, resp.text
    assert resp.json()["terminal_result"]["ok"] is True
    assert len(panel.profile.standing_rules) == 1


def test_create_approval_under_kill_no_card(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/kill", headers=H)
    resp = _pay(client)
    assert resp.status_code == 409, resp.text
    assert "kill" in resp.text.lower()
    assert panel.approvals == {}
    client.post("/api/panel/kill/reset", headers=H)
    # Nothing queued while killed becomes live after reset;
    # asking again after reset is the honest path.
    assert client.get("/api/panel/approvals",
                      headers=H).json()["total"] == 0
    assert _pay(client).json()["approval"]["status"] == "pending"


def test_create_approval_under_pause_still_queues(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    resp = _pay(client)
    assert resp.json()["approval"]["status"] == "pending"
    # Deciding a non-executing card under pause is allowed;
    # deny clears it.
    aid = resp.json()["approval"]["id"]
    assert _decide(client, aid, "deny").status_code == 200


@pytest.mark.parametrize("field", ["action", "detail"])
def test_create_approval_secret_bearing_refused(tmp_path, field):
    panel, client = _mk(tmp_path)
    body = {"toggle": "shopping_payments",
            "action": "pay 500 to alice192",
            "detail": "alice@example.com", "amount": 500}
    body[field] = f"pay using {SECRET}"
    resp = client.post("/api/panel/approvals", headers=H,
                       json=body)
    assert resp.status_code == 422, resp.text
    assert SECRET not in resp.text
    assert panel.approvals == {}


def test_race_decide_always_vs_toggle_off_coherent(tmp_path):
    panel, client = _mk(tmp_path)
    for i in range(6):
        client.post("/api/panel/toggles/shopping_payments",
                    headers=H, json={"level": 1})
        panel.profile.standing_rules = []
        aid = _pay(client, f"pay 500 to alice192-{i}"
                   ).json()["approval"]["id"]
        codes = []
        threads = [
            threading.Thread(target=lambda: codes.append(
                _decide(client, aid, "always").status_code)),
            threading.Thread(target=lambda: client.post(
                "/api/panel/toggles/shopping_payments",
                headers=H, json={"level": 0}))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        status = panel.approvals[aid].status
        if status == "pending":
            # Toggle won: no rule minted while off.
            assert codes == [409]
            assert panel.profile.standing_rules == []
            assert _decide(client, aid, "deny").status_code == 200
        else:
            # Decide won while still on: exactly one rule.
            assert status == "always"
            assert codes == [200]
            assert len(panel.profile.standing_rules) == 1


def test_race_kill_vs_decide_always_terminal(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _terminal_approval(panel)
    codes = []
    threads = [
        threading.Thread(target=lambda: codes.append(
            _decide(client, aid, "always").status_code)),
        threading.Thread(target=lambda: client.post(
            "/api/panel/kill", headers=H))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert client.get("/api/panel/orb",
                      headers=H).json()["state"] == "killed"
    if panel.approvals[aid].status == "pending":
        assert panel.profile.standing_rules == []
    else:
        assert panel.approvals[aid].status == "always"
        assert len(panel.profile.standing_rules) <= 1


def test_preset_voice_and_payment_floors_unit():
    from friday.profile import Profile
    profile = Profile(user_name="T")
    profile.set_level("voice_listening", 2)
    profile.set_level("shopping_payments", 0)
    profile.apply_preset("limitless")
    # Explicit mic opt-in survives a preset; payments stay
    # ASK in every preset (never FREE).
    assert int(profile.level("voice_listening")) == 2
    assert int(profile.level("shopping_payments")) == 1
    profile.set_level("voice_listening", 0)
    profile.apply_preset("cautious")
    assert int(profile.level("voice_listening")) == 0


# -- secret placeholder spellings --------------------------------

@pytest.mark.parametrize("value", [
    "(redacted)", "{redacted}", "**redacted**", "`<redacted>`",
    "<redacted>.", "redacted!", "redacted", "REDACTED",
    "Bearer <redacted>", "api_key=<redacted>",
    "Authorization: Bearer [redacted]", "«redacted»",
    " [ REDACTED ] ", "<redacted>123",
])
def test_redacted_marker_spellings(value):
    from friday.placeholder_keys import is_redacted_marker
    assert is_redacted_marker(value) is True


@pytest.mark.parametrize("value", [
    "chrome", "redacted-notes", "my-redacted-file",
    "default", "example", "test", "", None, 42,
])
def test_redacted_marker_neighbours(value):
    from friday.placeholder_keys import is_redacted_marker
    assert is_redacted_marker(value) is False


def test_settings_marker_variants_keep_stored_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("(redacted)", "**redacted**", "redacted",
                  "Bearer <redacted>", "`<redacted>`",
                  "<redacted>.", "{redacted}"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET


def test_settings_marker_without_stored_rejects_batch(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/settings", headers=H, json={
        "settings": {"apps.browser": "(redacted)"}})
    assert resp.status_code == 422, resp.text
    assert "apps.browser" not in panel.profile.settings


@pytest.mark.parametrize("value", [
    "redacted123", "**redacted**", "Bearer<redacted>",
    "sk_xxxx", "gsk-xxxx", "nvapi_xxxx", "your-key-here123",
    "placeholder123", "dummy123", "fake123", "sample123",
    "example123", "yourkey123", "xxxx1234", "redacted-key",
    "key-redacted", "<redacted>123", "insert-key-here123",
])
def test_placeholder_key_numbered_wrapped_spellings(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True


@pytest.mark.parametrize("value", [
    SECRET, "my-real-panel-key-192", "test-key-123",
    "correct horse battery staple", "nvapi-realkey192xyz",
    "sk-proj-realkey192xyz",
])
def test_placeholder_key_real_neighbours(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False


# -- orb truth: panel lane + daemon parity ------------------------

def _agg(raw="idle", snap="idle", paused=False, tasks=None,
         approvals=None, bg=None, voice="absent"):
    from friday.api.routes.panel import _orb_aggregate
    panel = NS(kill=NS(tripped=False), paused=paused,
               orb_state=NS(value=raw),
               progress=NS(snapshot=lambda: {"orb_state": snap}),
               background=bg)
    if voice != "absent":
        panel.voice = NS(enabled=voice)
    if tasks is not None:
        panel.tasks = tasks
    if approvals is not None:
        panel.approvals = approvals
    return _orb_aggregate(panel)


@pytest.mark.parametrize("status,orb", [
    ("paused", "paused"), ("blocked", "waiting"),
    ("cancelling", "acting"), ("queued", "thinking"),
    ("running", "acting"), ("waiting_approval", "waiting"),
    ("done", "idle"), ("error", "idle"),
    ("denied", "idle"), ("killed", "idle"),
    ("unverified", "idle"),
])
def test_agg_panel_lane_valid_statuses(status, orb):
    assert _agg(tasks={"a": NS(status=status)}) == orb


@pytest.mark.parametrize("status", [
    "pendng", "PENDING", "", None, 42, "approved-ish"])
def test_agg_corrupt_approval_status_unknown(status):
    assert _agg(approvals={"a": NS(status=status)}) == "unknown"


@pytest.mark.parametrize("status", [
    "approved", "always", "denied", "expired"])
def test_agg_decided_approval_idle(status):
    assert _agg(approvals={"a": NS(status=status)}) == "idle"


@pytest.mark.parametrize("raw,orb", [
    ("idle", "thinking"), ("unknown", "thinking"),
    ("thinking", "thinking"),
    # Foreground error/offline stands over queued work
    # (crazy157 orb matrix), panel and daemon alike.
    ("error", "error"), ("offline", "offline")])
def test_agg_queued_vs_raw_matrix(raw, orb):
    assert _agg(raw=raw,
                tasks={"a": NS(status="queued")}) == orb
    assert _agg(raw=raw, snap="thinking") == orb


def test_agg_listening_keeps_mic_claim_over_queue():
    assert _agg(raw="listening", voice=True,
                tasks={"a": NS(status="queued")}) == "listening"


def test_agg_blocked_plus_paused_waiting():
    assert _agg(paused=True,
                tasks={"a": NS(status="blocked")}) == "waiting"
    assert _agg(tasks={"a": NS(status="paused"),
                       "b": NS(status="queued")}) == "paused"


def test_orb_daemon_panel_agree_corrupt_and_background(tmp_path):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    # Background lane: daemon must not read idle.
    panel.background = NS(status=lambda: {"busy": True})
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "background_busy", body
    assert body["daemon"]["orb"] == "background_busy", body
    panel.background = NS(status=lambda: {"busy": False})
    # Corrupt approval status: unknown on both surfaces.
    panel.approvals["bad192"] = NS(status="pendng")
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "unknown", body
    assert body["daemon"]["orb"] == "unknown", body
    del panel.approvals["bad192"]
    # Paused/blocked panel tasks agree.
    panel.tasks["p192"] = PanelTask("p192", "g", "paused")
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == body["daemon"]["orb"] == "paused"
    panel.tasks["p192"].status = "blocked"
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == body["daemon"]["orb"] == "waiting"
    assert body["daemon"]["active_tasks"] == 1
    # Corrupt progress state: unknown on both, not idle.
    del panel.tasks["p192"]
    tid = panel.progress.create_task("goal192")
    panel.progress._tasks[tid].state = "bogus192"
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "unknown", body
    assert body["daemon"]["orb"] == "unknown", body


# -- kill reaches every active lane -------------------------------

def test_kill_terminalises_all_active_lanes(tmp_path):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    for status in ("paused", "blocked", "cancelling"):
        panel.tasks[f"t-{status}"] = PanelTask(
            f"t-{status}", "g", status)
    # Progress-only cards with no panel task row.
    for label in ("running", "paused", "queued"):
        tid = panel.progress.create_task(f"card-{label}")
        if label != "queued":
            panel.progress.task_started(tid)
        if label == "paused":
            panel.progress.request_pause(tid)
            panel.progress.mark_paused(tid)
    client.post("/api/panel/kill", headers=H)
    for task in panel.tasks.values():
        assert task.status == "killed", task
    snap = panel.progress.snapshot()
    assert snap["active"] == 0, snap
    assert snap["stopped"] == 3, snap
    client.post("/api/panel/kill/reset", headers=H)
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "idle", body
    assert body["daemon"]["orb"] == "idle", body


def test_daemon_kill_terminalises_all_active_lanes(tmp_path):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    panel.tasks["p192"] = PanelTask("p192", "g", "blocked")
    tid = panel.progress.create_task("card192")
    panel.progress.task_started(tid)
    client.post("/api/panel/daemon/kill", headers=H)
    assert panel.tasks["p192"].status == "killed"
    assert panel.progress.get(tid)["state"] == "killed"
    assert panel.progress.snapshot()["active"] == 0


# -- progress sanitised / unknown truth ---------------------------

@pytest.mark.parametrize("state", [
    "bogus192", SECRET, "", "RUNNING", "done-ish"])
def test_progress_unknown_state_truth(state):
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("goal192")
    tr._tasks[tid].state = state
    snap = tr.snapshot()
    assert snap["active"] == 1
    assert snap["unknown"] == 1, snap
    assert "1 unknown" in snap["summary"], snap["summary"]
    assert snap["orb_state"] == "unknown"
    assert snap["tasks"][0]["state"] == "unknown"
    assert SECRET not in json.dumps(snap)


def test_progress_unknown_beside_running_named():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    a = tr.create_task("a192")
    b = tr.create_task("b192")
    tr.task_started(a)
    tr._tasks[b].state = "bogus192"
    snap = tr.snapshot()
    assert snap["running"] == 1 and snap["unknown"] == 1
    assert "1 running" in snap["summary"]
    assert "1 unknown" in snap["summary"]
    assert snap["orb_state"] == "acting"


def test_progress_step_status_sanitised():
    from friday.overlay.progress import ProgressTracker
    tr = ProgressTracker(clock=lambda: 1000.0)
    tid = tr.create_task("goal192")
    tr.plan_ready(tid, ["step one"])
    tr._tasks[tid].steps[0].status = SECRET
    snap = tr.snapshot()
    assert SECRET not in json.dumps(snap)
    assert snap["tasks"][0]["steps"][0]["status"] == "unknown"


def test_frontend_progress_empty_tasks_summary_and_orb():
    seg = HTML.split("function renderProgress", 1)[1][:2600]
    # Empty task page must not claim nothing running when
    # the summary/active counts say otherwise, and the orb
    # update must not be skipped by the early return.
    empty = seg.split("if (!allTasks.length)")[1]
    assert "summaryLine" in empty and "snap.active" in empty
    assert "setOrbFromProgress" in seg
    assert seg.index("setOrbFromProgress") < \
        seg.index("if (!allTasks.length)") or \
        "snap.active" in seg
    # Unknown states render as Unknown, never raw server text.
    assert 'clipText(st, 64)' not in seg


# -- backup/restore corrupt members -------------------------------

@pytest.mark.parametrize("name", [
    "evil.py", "evil.pyw", "evil.sh", "evil.bash", "evil.zsh",
    "evil.mjs", "evil.cjs", "evil.psm1", "evil.psd1",
    "evil.vbe", "evil.wsh", "evil.scf", "evil.inf",
    "evil.url", "evil.website", "evil.application",
    "evil.gadget", "evil.msc", "evil.msp", "evil.apk",
    "evil.dmg", "evil.pkg", "evil.deb", "evil.rpm",
    "evil.appimage", "evil.elf", "evil.so", "evil.dylib",
    "evil.rb", "evil.pl", "evil.php", "evil.jsp",
    "evil.aspx", "evil.html", "evil.htm", "evil.xhtml",
    "evil.svg", "evil.chm", "evil.iso", "evil.cab",
    "evil.jnlp", "evil.desktop", "evil.service",
    "memory/evil.py", "a/models/x.bin", "a/daemon/x",
    "memory/chrome-jarvis/x", "a/.git/config",
    "a/repair-work/x", "evil．exe", "evil.exe\u200b",
])
def test_member_exclusion_scripts_and_nested_runtime(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes.txt", "notes.md", "data.json", "img.png",
    "doc.pdf", "memory/blob.bin", "routines.json",
    "brain.db", "profile.toml", "archive.zip",
    "song.mp3", "sheet.csv",
])
def test_member_exclusion_allows_data_neighbours(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


def _backup_entries(tmp_path):
    from friday.hardening.core import backup_profile
    from friday.profile import Profile
    from friday.profile.store import dumps_toml
    folder = tmp_path / "src192"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        dumps_toml(Profile(user_name="T").to_dict()),
        encoding="utf-8")
    (folder / "notes.txt").write_text("kept192",
                                      encoding="utf-8")
    dest = tmp_path / "backup192.zip"
    backup_profile(folder, dest)
    with zipfile.ZipFile(dest) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def _restore(tmp_path, entries, raw_manifest=None,
             extra_infos=None):
    from friday.hardening.core import restore_profile
    entries = dict(entries)
    if raw_manifest is None:
        manifest = json.loads(
            entries["jarvis-backup-manifest.json"])
        manifest["files"] = [
            {"path": n, "size": len(d),
             "sha256": hashlib.sha256(d).hexdigest()}
            for n, d in entries.items()
            if n != "jarvis-backup-manifest.json"]
        entries["jarvis-backup-manifest.json"] = \
            json.dumps(manifest).encode()
    else:
        entries["jarvis-backup-manifest.json"] = raw_manifest
    archive = tmp_path / "restore192.zip"
    with zipfile.ZipFile(archive, "w",
                         zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        for info, data in (extra_infos or []):
            zf.writestr(info, data)
    root = tmp_path / "root192"
    return restore_profile(archive, root,
                           on_collision="rename")


@pytest.mark.parametrize("bad_name", [
    None, "", "   ", 42, ["T"], {"name": "T"}])
def test_restore_manifest_identity_missing_refused(
        tmp_path, bad_name):
    entries = _backup_entries(tmp_path)
    manifest = json.loads(entries["jarvis-backup-manifest.json"])
    manifest["profile_name"] = bad_name
    entries["jarvis-backup-manifest.json"] = \
        json.dumps(manifest).encode()
    # Recompute file hashes but keep the bad identity.
    files = {n: d for n, d in entries.items()
             if n != "jarvis-backup-manifest.json"}
    manifest["files"] = [
        {"path": n, "size": len(d),
         "sha256": hashlib.sha256(d).hexdigest()}
        for n, d in files.items()]
    with pytest.raises(ValueError):
        _restore(tmp_path, entries,
                 raw_manifest=json.dumps(manifest).encode())
    assert not (tmp_path / "root192" / "t").exists()


def test_restore_manifest_duplicate_keys_refused(tmp_path):
    entries = _backup_entries(tmp_path)
    manifest = json.loads(entries["jarvis-backup-manifest.json"])
    files = {n: d for n, d in entries.items()
             if n != "jarvis-backup-manifest.json"}
    manifest["files"] = [
        {"path": n, "size": len(d),
         "sha256": hashlib.sha256(d).hexdigest()}
        for n, d in files.items()]
    raw = json.dumps(manifest)
    # Duplicate identity key: last-wins would hide the lie.
    raw = raw[:-1] + ', "profile_name": "Mallory192"}'
    with pytest.raises(ValueError):
        _restore(tmp_path, entries, raw_manifest=raw.encode())


@pytest.mark.parametrize("dirname", [
    "daemon/", "evil.exe/", "chrome-jarvis/",
    "memory/models/", ".git/"])
def test_restore_runtime_directory_member_refused(
        tmp_path, dirname):
    entries = _backup_entries(tmp_path)
    info = zipfile.ZipInfo(dirname)
    with pytest.raises(ValueError):
        _restore(tmp_path, entries,
                 extra_infos=[(info, b"")])


def test_restore_symlink_member_non_unix_refused(tmp_path):
    entries = _backup_entries(tmp_path)
    entries["link192.txt"] = b"/etc/passwd"
    # Crafted member: symlink mode but create_system says
    # not Unix, dodging a create_system-gated check.
    archive = tmp_path / "restore192.zip"
    manifest = json.loads(entries["jarvis-backup-manifest.json"])
    manifest["files"] = [
        {"path": n, "size": len(d),
         "sha256": hashlib.sha256(d).hexdigest()}
        for n, d in entries.items()
        if n != "jarvis-backup-manifest.json"]
    entries["jarvis-backup-manifest.json"] = \
        json.dumps(manifest).encode()
    with zipfile.ZipFile(archive, "w") as zf:
        for name, data in entries.items():
            if name == "link192.txt":
                info = zipfile.ZipInfo(name)
                info.create_system = 0
                info.external_attr = 0o120777 << 16
                zf.writestr(info, data)
            else:
                zf.writestr(name, data)
    from friday.hardening.core import restore_profile
    with pytest.raises(ValueError):
        restore_profile(archive, tmp_path / "root192",
                        on_collision="rename")


def test_restore_unicode_normalisation_collision_refused(
        tmp_path):
    entries = _backup_entries(tmp_path)
    nfc = unicodedata.normalize("NFC", "café192.txt")
    nfd = unicodedata.normalize("NFD", "café192.txt")
    assert nfc != nfd
    entries[nfc] = b"one"
    entries[nfd] = b"two"
    with pytest.raises(ValueError):
        _restore(tmp_path, entries)


@pytest.mark.parametrize("name", [
    "evil.py", "evil.html", "a/models/x.bin"])
def test_restore_script_member_refused_no_partial(
        tmp_path, name):
    entries = _backup_entries(tmp_path)
    entries[name] = b"planted192"
    with pytest.raises(ValueError):
        _restore(tmp_path, entries)
    root = tmp_path / "root192"
    assert not root.exists() or list(root.iterdir()) == []


def test_restore_clean_backup_still_lands(tmp_path):
    entries = _backup_entries(tmp_path)
    result = _restore(tmp_path, entries)
    assert result["profile_name"] == "T"
    landed = tmp_path / "root192" / result["folder"]
    assert (landed / "notes.txt").read_text(encoding="utf-8") == "kept192"


# -- concurrent reload: stale instance must not resurrect ---------

def test_stale_instance_persist_keeps_decided_and_new(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    panel2, client2 = _mk(tmp_path)  # reload, same store
    assert _decide(client2, aid, "deny").status_code == 200
    # Second instance adds its own approval + task.
    aid2 = _pay(client2, "pay 700 to bob192"
                ).json()["approval"]["id"]
    from friday.api.routes.panel import PanelTask
    panel2.tasks["new192"] = PanelTask("new192", "g", "queued")
    panel2.persist_inbox()
    # Stale first instance persists its old view: the deny
    # must not resurrect and the new entries must survive.
    assert panel.persist_inbox() is True
    panel3, client3 = _mk(tmp_path)
    assert panel3.approvals[aid].status == "denied"
    assert panel3.approvals[aid2].status == "pending"
    assert "new192" in panel3.tasks
    assert client3.get("/api/panel/approvals",
                       headers=H).json()["total"] == 1


def test_stale_instance_persist_keeps_terminal_task(tmp_path):
    panel, client = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    panel.tasks["k192"] = PanelTask("k192", "g", "running")
    panel.persist_inbox()
    panel2, client2 = _mk(tmp_path)
    panel2.tasks["k192"].status = "killed"
    panel2.tasks["k192"].result = "kill switch tripped"
    panel2.persist_inbox()
    assert panel.persist_inbox() is True
    panel3, _client3 = _mk(tmp_path)
    assert panel3.tasks["k192"].status == "killed"


def test_concurrent_persist_both_instances_no_loss(tmp_path):
    panel, client = _mk(tmp_path)
    panel2, client2 = _mk(tmp_path)
    from friday.api.routes.panel import PanelTask
    panel.tasks["a192"] = PanelTask("a192", "ga", "queued")
    panel2.tasks["b192"] = PanelTask("b192", "gb", "queued")
    threads = [threading.Thread(target=panel.persist_inbox),
               threading.Thread(target=panel2.persist_inbox)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    panel3, _client3 = _mk(tmp_path)
    assert "a192" in panel3.tasks
    assert "b192" in panel3.tasks


def test_reload_corrupt_inbox_duplicate_keys_quarantined(
        tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    inbox = panel.profile_dir / "approvals-tasks.json"
    inbox.write_text(
        '{"tasks": [], "tasks": [{"id": "x192",'
        ' "goal": "' + SECRET + '"}], "approvals": []}',
        encoding="utf-8")
    panel2, client2 = _mk(tmp_path)
    assert panel2.tasks == {}
    body = client2.get("/api/panel/profile", headers=H)
    assert SECRET not in body.text
    assert any("inbox" in n.lower()
               for n in panel2.degraded_notices)


def test_reload_secret_task_goal_redacted_in_list(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    inbox = panel.profile_dir / "approvals-tasks.json"
    inbox.write_text(json.dumps({
        "tasks": [{"id": "s192",
                   "goal": f"use {SECRET} now",
                   "status": "done", "result": SECRET}],
        "approvals": []}), encoding="utf-8")
    panel2, client2 = _mk(tmp_path)
    body = client2.get("/api/panel/tasks", headers=H)
    assert SECRET not in body.text
    assert body.json()["total"] == 1


# -- profile secret identity / sanitised surfaces -----------------

@pytest.mark.parametrize("field", [
    "user_name", "assistant_name", "wake_phrase"])
def test_profile_secret_shaped_name_refused(tmp_path, field):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: SECRET})
    assert resp.status_code == 422, resp.text
    assert SECRET not in resp.text
    view = client.get("/api/panel/profile", headers=H)
    assert SECRET not in view.text
    backup = client.get("/api/panel/profiles/backup",
                        headers=H)
    assert SECRET not in backup.text


def test_chrome_summary_and_notices_sanitised(tmp_path):
    panel, client = _mk(tmp_path)
    panel.profile.settings["browser.chrome_profile_mode"] = \
        SECRET
    panel.profile.settings["browser.chrome_profile_name"] = \
        SECRET
    panel.degraded_notices.append(f"notice {SECRET}")
    view = client.get("/api/panel/profile", headers=H)
    assert SECRET not in view.text
    summary = panel.chrome_profile_summary()
    assert SECRET not in json.dumps(summary)


def test_standing_rule_to_dict_sanitised():
    from friday.profile.model import StandingRule
    rule = StandingRule(
        toggle="coding", action_pattern=f"run {SECRET}",
        cap=100, note=SECRET, id=SECRET)
    assert SECRET not in json.dumps(rule.to_dict())


def test_concurrent_switch_rename_backup_coherent(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    backup = client.get("/api/panel/profiles/backup",
                        headers=H).json()
    client.post("/api/panel/profiles/restore", headers=H, json={
        "content_base64": backup["content_base64"],
        "on_collision": "rename"})
    profiles = client.get("/api/panel/profiles",
                          headers=H).json()
    other = [n for n in profiles["profiles"]
             if n != profiles["active"]][0]
    codes = []

    def switch():
        codes.append(client.post(
            "/api/panel/profiles/switch", headers=H,
            json={"name": other}).status_code)

    def rename():
        codes.append(client.put(
            "/api/panel/profile", headers=H,
            json={"user_name": "Alice192"}).status_code)

    def backup_again():
        codes.append(client.get(
            "/api/panel/profiles/backup",
            headers=H).status_code)

    threads = [threading.Thread(target=f)
               for f in (switch, rename, backup_again,
                         switch, rename)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(c == 200 for c in codes), codes
    after = client.get("/api/panel/profiles", headers=H).json()
    assert after["active"] in after["profiles"]
    assert after["restart_required"] is True
    # Booted identity still backs up under its display name.
    final = client.get("/api/panel/profiles/backup",
                       headers=H)
    assert final.status_code == 200
    assert final.json()["profile_name"] == "Alice192"
    raw = base64.b64decode(final.json()["content_base64"])
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        assert "profile.toml" in zf.namelist()
