"""Overnight crazy320 holdouts: panel/orb round13.

Unseen shapes probed at base 644dcaed, beyond crazy302:
ek-min-rukna/bas-ek-pal/theher-ja/thoda-theher/pause-de/
vishranti-ghe/aaram-kar/jara-thambna/thehro-zara and
Devanagari rukiye pause forms, kaam-parat-suru/
continue-karo-kaam/resume-de/wapas-kaam-par-lag-ja/
parat-chalu resume forms and kaam-kasa-suru/abhi-kya-ho/
kiti-kaam-jhala/haal-chaal/kitna-kaam-bacha/
kuthparyant-pohchla/aata-kay-chalu status forms queued,
clarified or went to a model instead of acting;
sham-ko/raat-ko/somvar-la/aaj-raat deferred frames
queued work; "jarvis keyboard/mouse/monitor/usb/fan
status" answered the JARVIS orb instead of the named
lane, while volume/brightness/storage status is
settings state (exact page read like battery/wifi,
never a lane ack and never the orb); a pause-first
compound with ek-min-rukna queued the whole sentence
instead of holding the media sibling named and
unqueued; task double-submits with score, three
quarters, pound/yen/usd currency prefixes, hectare,
celsius/fahrenheit, kmph, baker's dozen and bare dozen
duplicated; placeholder spellings past crazy302
(michelle/matthew/ginger/diamond/golden/silver/season/
weekday/india/mumbai/delhi/cricket/sachin/virat/dhoni
numbered weak passwords) counted as real keys; a
generic saved login handle saved as "spotify" was not
found for "open.spotify.com"/"spotify.in" (and
netflix.in/amazon.in spellings) while lookalikes and
foreign subdomains must stay refused without echo;
backup members missed temp/office-lock/swap/service-
worker/leveldb/sqlite-wal-shm/lockfile/bak-old-orig-
sav/autosave/partial-download/torrent/thumbs/icon
runtime files. Script-preview digest stays memory-only
and bound to the exact shown detail: even an unchanged
script re-previews after "always", a whitespace change
re-previews, deny clears the digest; kill reset is
explicit confirm-gated (nahi cancels, a later haan is
inert) and preserves a durable pause. Fakes only;
voice off, T21 gated.
"""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

H = {"X-API-Key": "testkey123"}
SECRET = "sk-320" + "realkey9f8e7d6c5b4a3210fedcba"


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


def _cmd(client, text):
    resp = client.post("/api/panel/command", headers=H,
                       json={"text": text})
    assert resp.status_code == 200, resp.text
    return resp.json()


# -- softened panel control EN/HI/MR/Devanagari -------------------

@pytest.mark.parametrize("text", [
    "jarvis ek min rukna", "jarvis bas ek pal",
    "jarvis theher ja", "jarvis thoda theher",
    "jarvis pause de", "jarvis vishranti ghe",
    "jarvis aaram kar thoda", "jarvis jara thambna",
    "jarvis thehro zara", "जार्विस जरा रुकिए",
    # Neighbours already acting at base.
    "jarvis zara thehro", "jarvis rukiye zara",
    "jarvis break ghe", "जार्विस थोडं थांब",
])
def test_pause_softened320(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


@pytest.mark.parametrize("text", [
    "jarvis kaam parat suru kar",
    "jarvis continue karo kaam", "jarvis resume de",
    "jarvis wapas kaam par lag ja",
    "jarvis parat chalu kar",
    # Neighbours already acting at base.
    "jarvis punha suru kar", "jarvis unpause karo",
    "जार्विस पुन्हा सुरू कर",
])
def test_resume_softened320(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert "Resumed" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis kaam kasa suru ahe",
    "jarvis abhi kya ho raha hai",
    "jarvis kiti kaam jhala", "jarvis kya haal chaal",
    "जार्विस काम किती राहिलं", "jarvis kitna kaam bacha",
    "jarvis kuthparyant pohchla",
    "jarvis kaam kuthparyant aala",
    "jarvis aata kay chalu ahe",
    # Neighbours already acting at base.
    "jarvis progress sang", "jarvis update de",
    "जार्विस काय सुरू आहे",
])
def test_status_softened320(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis sham ko pause karo",
    "jarvis raat ko resume karna",
    "jarvis somvar la resume kar",
    "jarvis aaj raat pause karo",
    # Neighbours already inert at base.
    "jarvis kal pause karo", "jarvis udya thamb",
    "jarvis ek ghante baad thamb",
    "jarvis dus minute baad resume karo",
    "jarvis next week pause karna",
])
def test_control_deferred_inert320(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert panel.kill.tripped is False, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)
    assert body["answer"].strip(), (text, body)
    assert "Orb:" not in body["answer"], (text, body)


# -- lane-status identity; settings-state is not a lane ack -------

@pytest.mark.parametrize("text,lane", [
    ("jarvis keyboard status batao", "keyboard"),
    ("jarvis mouse status batao", "mouse"),
    ("jarvis monitor status batao", "monitor"),
    ("jarvis usb status batao", "usb"),
    ("jarvis fan status batao", "fan"),
    # Neighbours already lane-acked at base.
    ("jarvis download status batao", "download"),
    ("jarvis network status batao", "network"),
])
def test_lane_status_not_jarvis_status320(tmp_path, text, lane):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" not in body["answer"], (text, body)
    assert lane in body["answer"].lower(), (text, body)
    assert panel.paused is False, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text,uri", [
    ("jarvis battery status batao",
     "ms-settings:batterysaver"),
    ("jarvis wifi status batao", "ms-settings:network-wifi"),
    ("jarvis display status batao", "ms-settings:display"),
    ("jarvis volume status batao", "ms-settings:sound"),
    ("jarvis brightness status batao", "ms-settings:display"),
    ("jarvis storage status batao",
     "ms-settings:storagesense"),
])
def test_settings_state_status_not_lane_ack320(
        tmp_path, text, uri):
    # Battery/wifi (and volume/brightness/storage) status
    # is settings state read on the exact page: never the
    # JARVIS orb, never a lane ack claiming no surface.
    from friday.brain.planner import _plan_clause
    from friday.conversation.parser import parse
    bare = text.removeprefix("jarvis ")
    parsed = parse(text)
    assert parsed.intent == "operator_task", (text, parsed)
    assert parsed.consequential is False, text
    assert parsed.slots.get("read_only") is True, (
        text, parsed.slots)
    plan = _plan_clause(bare)
    steps = plan.steps if hasattr(plan, "steps") else plan[1]
    got = [(s.action, s.target) for s in steps]
    assert got == [("open", uri), ("read", "")] or \
        got == [("open", uri)], (text, got)
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" not in body["answer"], (text, body)
    assert "live status is surface" not in body["answer"], (
        text, body)
    assert panel.paused is False, (text, body)


@pytest.mark.parametrize("text", [
    "jarvis reel pause kar", "jarvis video thambav",
    "jarvis podcast thambav", "jarvis gaana band kar",
    "jarvis movie thambav", "jarvis youtube pause kar",
])
def test_media_pause_not_jarvis_pause320(tmp_path, text):
    panel, client = _mk(tmp_path)
    _cmd(client, text)
    assert panel.paused is False, text
    assert panel.kill.tripped is False, text


# -- pause-first compound holds media sibling ---------------------

@pytest.mark.parametrize("text,sibling", [
    ("jarvis ek min rukna ani gaana vajav", "gaana vajav"),
    # Neighbours already holding at base.
    ("jarvis zara thehro aur gaana chalao", "gaana chalao"),
    ("jarvis break ghe ani gaana vajav", "gaana vajav"),
    ("jarvis hold karo aur music chalao", "music chalao"),
])
def test_pause_first_compound_holds_sibling320(
        tmp_path, text, sibling):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert sibling in body["answer"], (text, body)
    # Held and named, never queued behind the pause.
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


# -- double-submit normalisation ----------------------------------

def test_task_double_submit320(tmp_path):
    panel, client = _mk(tmp_path)
    groups = [
        ("buy320 1 score", "buy320 20"),
        ("buy323 three quarters kg", "buy323 750 g"),
        ("pay320 £5", "pay320 5 pounds"),
        ("pay321 ¥500", "pay321 500 yen"),
        ("pay322 usd 5", "pay322 5 dollars"),
        ("land320 1 hectare", "land320 10000 sq m"),
        ("temp320 100 celsius", "temp320 212 fahrenheit"),
        ("speed320 60 kmph", "speed320 60 km/h"),
        ("buy324 1 baker's dozen", "buy324 13"),
        ("buy326 dozen eggs", "buy326 12 eggs"),
        # Neighbours already equivalent at base.
        ("buy327 1 dozen", "buy327 12"),
        ("timer327 90 seconds", "timer327 1.5 minutes"),
    ]
    for group in groups:
        ids = set()
        for text in group:
            resp = client.post("/api/panel/tasks", headers=H,
                               json={"text": text})
            assert resp.status_code == 200, resp.text
            ids.add(resp.json()["task"]["id"])
        assert len(ids) == 1, (group, ids)
    base = client.post("/api/panel/tasks", headers=H, json={
        "text": "buy320 1 score"}).json()["task"]["id"]
    for text in ("buy320 2 score", "buy323 half kg",
                 "pay320 £6", "pay321 ¥501",
                 "land320 2 hectare", "temp320 0 celsius",
                 "speed320 61 kmph", "buy326 13 eggs"):
        other = client.post("/api/panel/tasks", headers=H,
                            json={"text": text}
                            ).json()["task"]["id"]
        assert other != base, text


# -- placeholder markers ------------------------------------------

@pytest.mark.parametrize("value", [
    "michelle1", "matthew1", "ginger123", "diamond123",
    "golden123", "silver123", "summer123", "winter123",
    "autumn123", "spring123", "monday123", "friday123",
    "india123", "mumbai123", "delhi1234", "cricket123",
    "sachin123", "virat123", "dhoni123",
])
def test_placeholder_key_more320(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True, value


@pytest.mark.parametrize("value", [
    SECRET, "michelle-320-real", "cricket-notes-320",
    "india-320-real", "summer-house-320",
    "correct horse battery staple",
])
def test_placeholder_key_neighbours320(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False, value


def test_settings_placeholder320_keep_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("michelle1", "summer123", "india123",
                  "cricket123"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET


@pytest.mark.parametrize("field,value", [
    ("user_name", "michelle1"),
    ("assistant_name", "summer123"),
    ("wake_phrase", "cricket123"),
])
def test_profile_placeholder_identity320(tmp_path, field, value):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: value})
    assert resp.status_code == 422, (field, value, resp.text)


# -- sign-in: generic needs saved handle, lookalike refused -------

def _save_handle(panel, service):
    from friday.profile.credentials import CredentialHandle
    handle = CredentialHandle(
        "h320", service, "user320", "", "", "", "password")
    panel.broker._handles[handle.id] = handle
    return handle


@pytest.mark.parametrize("saved,asked", [
    ("spotify", "open.spotify.com"),
    ("spotify", "spotify.in"),
    ("netflix", "netflix.in"),
    ("amazon", "amazon.in"),
    ("amazon.in", "amazon"),
    # Neighbours already resolving at base.
    ("youtube", "youtube.com"),
    ("spotify", "www.spotify.com"),
])
def test_signin_generic_saved_handle_host_spellings320(
        tmp_path, saved, asked):
    panel, client = _mk(tmp_path)
    _save_handle(panel, saved)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": asked,
                             "approved": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "needs_surface", resp.text


def test_signin_generic_without_saved_handle320(tmp_path):
    panel, client = _mk(tmp_path)
    for service in ("open.spotify.com", "spotify.in",
                    "mybank320"):
        resp = client.post("/api/panel/signin", headers=H,
                           json={"service": service,
                                 "approved": True})
        assert resp.status_code == 404, (service, resp.text)
        assert service not in resp.text


@pytest.mark.parametrize("service", [
    "spotify-login.example", "netflix-verify",
    "youtube-login.example", "gmaill.com", "gmai1.com",
    "instagran", "whats-app-verify",
    "google-login.example", "appleid-verify.example",
    "microsoft-login.example", "amazon-verify.example",
    "spotify password 3201", "netflix otp 3201",
    "youtubee", "amaz0n",
    # A foreign parent domain is not the saved service,
    # however familiar its subdomain label looks.
    "spotify.evil.example", "evilspotify.in",
    "open.evil.example", "unknown320",
])
def test_signin_lookalike_refused_no_echo320(tmp_path, service):
    panel, client = _mk(tmp_path)
    # Even with a saved generic handle, a lookalike of a
    # known service is not that service.
    _save_handle(panel, "spotify")
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": service,
                             "approved": True})
    assert resp.status_code in (404, 422), resp.text
    assert service not in resp.text
    assert "3201" not in resp.text


# -- orb truth neighbours ------------------------------------------

def _agg(**kw):
    from friday.api.routes.panel import _orb_aggregate
    panel = NS(kill=NS(tripped=kw.get("kill", False)),
               paused=kw.get("paused", False),
               orb_state=NS(value=kw.get("raw", "idle")),
               progress=NS(snapshot=lambda: {
                   "orb_state": kw.get("snap", "idle")}),
               background=kw.get("bg"),
               tasks=kw.get("tasks", {}),
               approvals=kw.get("approvals", {}))
    return _orb_aggregate(panel)


def test_orb_truth320():
    # A pending approval is waiting on the user, and a
    # waiting/pending task row is the same truth; neither
    # reads idle/unknown.
    import time as _time
    _now = _time.time()
    assert _agg(approvals={"a": NS(
        status="pending", created_at=_now - 60,
        expires_at=_now + 3600)}) == "waiting"
    assert _agg(tasks={"a": NS(status="waiting")}) == "waiting"
    assert _agg(tasks={"a": NS(status="pending")}) == "waiting"
    assert _agg(tasks={"a": NS(status="failed")}) == "idle"
    # Neighbours already true at base.
    assert _agg(tasks={"a": NS(status="interrupted")}) == "idle"
    assert _agg(tasks={"a": NS(status="paused")}) == "paused"
    assert _agg(bg=NS(status=lambda: {"busy": False})) == "idle"
    assert _agg(snap="acting") == "acting"
    assert _agg(kill=True,
                tasks={"a": NS(status="running")}) == "killed"


# -- backup exclusions / restore partial --------------------------

@pytest.mark.parametrize("name", [
    "x320.temp", "~$notes320.docx", "x320.swp",
    ".notes320.swp", "service worker/x320",
    "x320.ldb", "leveldb/x320.ldb", "x320.wal",
    "x320.shm", "lockfile", "x320.bak", "x320.old",
    "x320.orig", "x320.sav", "autosave/x320",
    "x320.crdownload", "x320.download", "x320.torrent",
    "thumbs320.db", "x320.icon", "x320.icns",
    "x/service worker/y320", "x/leveldb/y320",
])
def test_member_exclusion320(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes320.txt", "photo320.jpg", "readme320.md",
    "data320.json", "temp-notes.txt", "lock-notes320.txt",
    "page-notes.txt", "git-notes.txt",
])
def test_member_exclusion_neighbours320(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


def test_restore_partial_refused_no_partial320(tmp_path):
    from friday.hardening.core import (
        backup_profile, restore_profile)
    from friday.profile import Profile
    from friday.profile.store import dumps_toml
    folder = tmp_path / "src320"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        dumps_toml(Profile(user_name="T").to_dict()),
        encoding="utf-8")
    (folder / "notes.txt").write_text("kept320",
                                      encoding="utf-8")
    dest = tmp_path / "backup320.zip"
    backup_profile(folder, dest)
    with zipfile.ZipFile(dest) as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    manifest = json.loads(
        entries["jarvis-backup-manifest.json"])
    plain = [(n, d) for n, d in entries.items()
             if n != "jarvis-backup-manifest.json"]

    def attempt(label, member):
        man = dict(manifest)
        man["files"] = manifest["files"] + [{
            "path": member, "size": 3,
            "sha256": hashlib.sha256(b"abc").hexdigest()}]
        archive = tmp_path / f"{label}320.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for name, data in plain:
                zf.writestr(name, data)
            zf.writestr(member, b"abc")
            zf.writestr("jarvis-backup-manifest.json",
                        json.dumps(man).encode())
        root = tmp_path / f"root-{label}320"
        with pytest.raises(ValueError):
            restore_profile(archive, root,
                            on_collision="rename")
        assert not root.exists() or \
            list(root.rglob("*")) == [], label

    # Runtime members with a fully consistent manifest
    # still refuse whole, no partial profile.
    attempt("swp", ".notes320.swp")
    attempt("wal", "x320.wal")
    attempt("lock", "~$notes320.docx")


# -- kill reset explicit confirm; pause durable -------------------

@pytest.mark.parametrize("reset_text", [
    "jarvis reset kill switch",
    "jarvis kill switch reset karo",
    "jarvis kill reset kar",
])
def test_kill_reset_confirm_preserves_pause320(
        tmp_path, reset_text):
    panel, client = _mk(tmp_path)
    _cmd(client, "jarvis pause karo")
    assert panel.paused is True
    client.post("/api/panel/daemon/kill", headers=H)
    assert panel.kill.tripped is True
    # Explicit reset is confirm-gated: nahi cancels and a
    # later haan has nothing pending to confirm.
    body = _cmd(client, reset_text)
    assert "Confirm" in body["answer"], (reset_text, body)
    assert panel.kill.tripped is True
    _cmd(client, "nahi")
    assert panel.kill.tripped is True
    _cmd(client, "haan")
    assert panel.kill.tripped is True
    # Resume alone never clears a tripped kill.
    _cmd(client, "jarvis resume karo")
    assert panel.kill.tripped is True
    # Confirmed reset clears kill only; the durable pause
    # survives it and a restart.
    body = _cmd(client, reset_text)
    assert "Confirm" in body["answer"], (reset_text, body)
    _cmd(client, "haan")
    assert panel.kill.tripped is False
    assert panel.paused is True
    panel2, _client2 = _mk(tmp_path)
    assert panel2.kill.tripped is False
    assert panel2.paused is True


# -- script-preview digest: memory-only, exact re-preview ---------

def _script_approval(panel, client, body="print('v1-320')\n"):
    script = Path(panel.terminal.root) / "job320.py"
    script.write_text(body, encoding="utf-8")
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job320.py"})
    assert resp.status_code == 200, resp.text
    aid = resp.json()["result"]["approval_id"]
    assert aid, resp.text
    return script, aid


def test_script_preview_always_repreviews_exact320(tmp_path):
    panel, client = _mk(tmp_path)
    script, aid = _script_approval(panel, client)
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "always"})
    assert resp.status_code == 200, resp.text
    # Even the unchanged script re-previews exactly; a
    # standing rule never auto-runs a script preview.
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job320.py"})
    result = resp.json()["result"]
    assert result["ok"] is False, result
    assert result["approval_id"], result
    assert result["approval_id"] != aid, result
    assert "v1-320" in resp.json()["approval"]["detail"]
    # A whitespace-only change is a different exact detail
    # and re-previews under its own approval.
    script.write_text("print('v1-320')\n\n", encoding="utf-8")
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job320.py"})
    result = resp.json()["result"]
    assert result["ok"] is False, result
    assert result["approval_id"], result
    aid2 = result["approval_id"]
    resp = client.post(f"/api/panel/approvals/{aid2}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is True, result
    assert "v1-320" in result["stdout"], result


def test_script_preview_deny_clears_digest320(tmp_path):
    panel, client = _mk(tmp_path)
    _script, aid = _script_approval(panel, client)
    assert getattr(panel, "_terminal_preview_digests", {})
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "deny"})
    assert resp.status_code == 200, resp.text
    # Deny leaves no memory-only digest behind, and a
    # re-run re-previews instead of running.
    assert not getattr(panel, "_terminal_preview_digests", {})
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job320.py"})
    result = resp.json()["result"]
    assert result["ok"] is False, result
    assert result["approval_id"], result
    assert result["approval_id"] != aid, result
    assert "v1-320" in resp.json()["approval"]["detail"]


def test_script_preview_once_then_rerun_repreviews320(tmp_path):
    panel, client = _mk(tmp_path)
    _script, aid = _script_approval(panel, client)
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is True, result
    assert "v1-320" in result["stdout"], result
    # Once is once: the identical command re-previews.
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job320.py"})
    result = resp.json()["result"]
    assert result["ok"] is False, result
    assert result["approval_id"], result
    assert result["approval_id"] != aid, result
