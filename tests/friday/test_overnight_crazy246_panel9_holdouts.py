"""Overnight crazy246 holdouts: panel/orb round9.

Unseen shapes probed at base 5a095e29, beyond crazy230:
hold/wait/standby/suspend/break pause forms, carry-on/
go-ahead/wapas/parat resume forms, full-stop and
Devanagari emergency kill forms and kay-chalalay/kitna-
hua/update status forms queued, clarified or went to a
model instead of acting; deferred frames past kal/udya
(agle hafte, after-this-task, ke-baad, zalyavar), past-
desire frames (karna tha, hota, wanted to) and maybe/
shayad/kadachit frames queued work or answered empty;
"jarvis music status" answered JARVIS status, "jarvis
ka kaam pause" hunted a task named "ka", and "never
pause jarvis" stored a truncated rule; a kill compound's
sibling clause told the user to say resume; task
double-submits with glued units (2kg/5pm), 5:00 vs 5,
5.30 pm, percent spellings and quoted words duplicated;
placeholder spellings past crazy230 (fixme, nil, void,
absent, keyboard walks, repeated pairs, sk-demo1234,
sk-default, key123456) counted as real keys; sign-in
"gmail app", www/https host spellings and Devanagari
service variants were unknown while lookalike/secret
forms must stay refused without echo, and preset/job
errors echoed a secret-shaped identity back; backup
members missed disk-image/systemd-unit/CI/build entry
points and credential-store dirs. Fakes only; voice
off, T21 gated.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import zipfile
from types import SimpleNamespace as NS
from urllib.parse import quote

import pytest

H = {"X-API-Key": "testkey123"}
SECRET = "sk-246" + "realkey9f8e7d6c5b4a3210fedcba"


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
    "hold jarvis", "wait jarvis", "jarvis wait karo",
    "ek min jarvis", "please hold jarvis",
    "jarvis please hold on", "stand by jarvis",
    "standby jarvis", "jarvis standby",
    "suspend jarvis", "jarvis suspend karo",
    "jarvis break ghe", "break ghe jarvis",
    "pause kar de jarvis", "sabr karo jarvis",
    "थोड़ा रुको जार्विस", "जॉर्विस एक मिनिट थांब",
    "थोडा वेळ थांब जॉर्विस",
])
def test_pause_softened246(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


@pytest.mark.parametrize("text", [
    "jarvis wapas aao", "aage badho jarvis",
    "jarvis pudhe ja", "pudhe chalu kar jarvis",
    "carry on jarvis", "jarvis carry on",
    "go ahead jarvis", "jarvis go ahead",
    "unhold jarvis", "jarvis parat suru kar",
    "jarvis chalu thev", "chalu thev jarvis",
    "resume kar de jarvis",
    "परत सुरू कर जॉर्विस", "वापस शुरू करो जार्विस",
    "आगे बढ़ो जार्विस", "जार्विस आगे चलो",
])
def test_resume_softened246(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert "Resumed" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "full stop jarvis", "jarvis full stop",
    "kill kar de jarvis", "jarvis tatkal band kar",
    "tatkal thambav jarvis",
    "आणीबाणी बंद कर जॉर्विस", "आपातकाल बंद करो जार्विस",
    "सब थांबव जॉर्विस आणीबाणी",
])
def test_kill_softened246(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.kill.tripped is True, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis kay chalalay", "kay chalalay jarvis",
    "kya ho raha hai jarvis", "jarvis kitna hua",
    "kitna kaam hua jarvis", "kaam kahan tak pahuncha",
    "jarvis kaam kuthe paryant ala",
    "jarvis update de", "update do jarvis",
    "jarvis chi sthiti kay ahe",
    "progress kiti zala jarvis",
    "काय चाललंय जॉर्विस", "किती काम झालं जॉर्विस",
    "काम कहाँ तक पहुँचा जार्विस",
])
def test_status_softened246(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "agle hafte jarvis pause karna",
    "next week pause jarvis",
    "pause jarvis after this task",
    "is kaam ke baad jarvis pause karo",
    "he kaam zalyavar jarvis thambav",
    "jarvis pause karna tha",
    "mala jarvis thambavaycha hota",
    "I wanted to pause jarvis",
    "maybe pause jarvis", "pause jarvis maybe",
    "shayad jarvis pause karo",
    "kadachit jarvis thambav",
    "status batao kal", "udya status sang jarvis",
    "परवा जार्विस रोको",
])
def test_control_deferred_inert246(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert panel.kill.tripped is False, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)
    # An inert frame still answers; empty is not an answer.
    assert body["answer"].strip(), (text, body)
    assert "Orb:" not in body["answer"], (text, body)


# -- control identity inversion traps -----------------------------

@pytest.mark.parametrize("text", [
    "jarvis music status batao",
    "music status batao jarvis",
    "jarvis gaana status sang",
])
def test_music_status_not_jarvis_status246(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    # The music lane is named; JARVIS orb status is not
    # substituted for it.
    assert "Orb:" not in body["answer"], (text, body)
    assert "music" in body["answer"].lower() or \
        "gaana" in body["answer"].lower(), (text, body)
    assert panel.paused is False, (text, body)


@pytest.mark.parametrize("text", [
    "pause jarvis ka kaam", "jarvis ka kaam pause karo",
    "jarvis che kaam thambav", "jarvis he kaam thambav",
    "jarvis ka kaam roko",
])
def test_jarvis_work_pause_is_global246(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


def test_never_pause_stores_no_rule246(tmp_path):
    panel, client = _mk(tmp_path)
    body = _cmd(client, "never pause jarvis")
    assert panel.paused is False, body
    assert panel.tasks == {}, panel.tasks
    # A negation is not a standing rule to store truncated.
    assert "rule:" not in body["answer"], body
    assert "Yaad rakh" not in body["answer"], body


def test_compound_kill_sibling_named_not_resume246(tmp_path):
    panel, client = _mk(tmp_path)
    body = _cmd(client, "kill jarvis and open notepad246")
    assert panel.kill.tripped is True, body
    assert "Kill switch tripped" in body["answer"], body
    # The sibling is named as not queued; resume cannot
    # revive work under a tripped kill, so it is not
    # offered as the way back.
    assert "notepad246" in body["answer"], body
    assert "Resume' bolo" not in body["answer"], body
    assert panel.tasks == {}, panel.tasks


def test_compound_pause_status_sibling246(tmp_path):
    panel, client = _mk(tmp_path)
    body = _cmd(
        client,
        "pause jarvis and status batao aur notepad246 kholo")
    assert panel.paused is True, body
    assert "Paused" in body["answer"], body
    assert "Orb:" in body["answer"], body
    assert "notepad246" in body["answer"], body
    assert panel.tasks == {}, panel.tasks


# -- double-submit normalisation ----------------------------------

def test_task_double_submit_units_time246(tmp_path):
    panel, client = _mk(tmp_path)
    groups = [
        ("buy 2kg rice246", "buy 2 kg rice246",
         "buy 2 kilograms rice246", "buy 2 kgs rice246"),
        ("remind246 at 5pm", "remind246 at 5 pm",
         "remind246 at 5:00 pm", "remind246 at 5.00 pm"),
        ("remind246 at 5:30 pm", "remind246 at 5.30 pm"),
        ("set volume246 50%", "set volume246 50 percent",
         "set volume246 50 %"),
        ("wait246 10min", "wait246 10 min",
         "wait246 10 minutes", "wait246 10 mins"),
        ("send 'hi246' to mom", 'send "hi246" to mom',
         "send hi246 to mom"),
    ]
    for group in groups:
        ids = set()
        for text in group:
            resp = client.post("/api/panel/tasks", headers=H,
                               json={"text": text})
            assert resp.status_code == 200, resp.text
            ids.add(resp.json()["task"]["id"])
        assert len(ids) == 1, (group, ids)
    # Different values stay different work.
    base = client.post("/api/panel/tasks", headers=H, json={
        "text": "buy 2kg rice246"}).json()["task"]["id"]
    other = client.post("/api/panel/tasks", headers=H, json={
        "text": "buy 3kg rice246"}).json()["task"]["id"]
    assert other != base
    other = client.post("/api/panel/tasks", headers=H, json={
        "text": "remind246 at 6pm"}).json()["task"]["id"]
    assert other != base


# -- placeholder markers ------------------------------------------

@pytest.mark.parametrize("value", [
    "fixme", "none-set", "nil", "void", "absent",
    "sk-demo1234", "sk-test1234", "sk-default",
    "sk-redacted", "key123456", "guest123",
    "testing123", "foobar", "foo123", "lorem",
    "xyz123", "aaa111", "12121212", "abababab",
    "12341234", "qazwsx", "1q2w3e4r", "zxcv1234",
    "asdf1234", "???", "no-key-yet", "awaiting",
    "in-progress", "disabled", "off", "later",
    "skip", "skipped",
])
def test_placeholder_key_more246(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True, value


@pytest.mark.parametrize("value", [
    SECRET, "fixme-later-246", "nilsson-246",
    "voidwalker-246", "absent-minded-246",
    "later-246-real", "off-grid-246", "skipper-246",
    "disabled-vet-246", "guest-house-246",
    "testing-ground-246", "lorem-ipsum-246",
    "correct horse battery staple",
])
def test_placeholder_key_neighbours246(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False, value


def test_settings_placeholder246_keep_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("fixme", "nil", "void", "sk-demo1234",
                  "key123456", "12121212", "qazwsx",
                  "no-key-yet", "awaiting"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET
    # Empty is an explicit clear, not a placeholder paste.
    resp = client.put("/api/panel/settings", headers=H,
                      json={"settings": {"apps.browser": ""}})
    assert resp.status_code == 200, resp.text
    assert panel.profile.settings["apps.browser"] == ""


@pytest.mark.parametrize("field,value", [
    ("user_name", "fixme"), ("user_name", "nil"),
    ("user_name", "void"), ("user_name", "absent"),
    ("user_name", "awaiting"), ("assistant_name", "fixme"),
    ("wake_phrase", "in progress"),
])
def test_profile_placeholder_identity246(tmp_path, field, value):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: value})
    assert resp.status_code == 422, (field, value, resp.text)


# -- sign-in identity / secret refusal, no echo -------------------

@pytest.mark.parametrize("service,expected", [
    ("gmail app", "gmail"), ("instagram app", "instagram"),
    ("whatsapp app", "whatsapp"), ("chatgpt app", "chatgpt"),
    ("github app", "github"), ("www.gmail.com", "gmail"),
    ("https://mail.google.com/", "gmail"),
    ("https://www.instagram.com/", "instagram"),
    ("https://web.whatsapp.com/", "whatsapp"),
    ("https://github.com/login", "github"),
    ("chat.openai.com", "chatgpt"),
    ("जिमेल", "gmail"), ("इन्स्टाग्राम", "instagram"),
    ("व्हॉट्सअॅप", "whatsapp"), ("व्हाट्सऐप", "whatsapp"),
    ("चॅटजीपीटी", "chatgpt"),
])
def test_signin_spellings246(service, expected):
    from friday.signin import parse_service_request, resolve_service
    name, _user, secret = parse_service_request(service)
    assert secret is False, service
    spec = resolve_service(name) or resolve_service(service)
    assert spec is not None and spec.id == expected, (
        service, name)


@pytest.mark.parametrize("service", [
    "gmail.com.evil.example", "https://gmail.com@evil.example/",
    "https://evil.example/gmail", "gmail-verify-now",
    "gmail-login-page", "gmail-app-login",
    "wa.me", "api.whatsapp.com", "unknown246",
    "sk-246secretvalue9f8e", "gmail password hunter246x",
    "gmail otp 246810",
])
def test_signin_refused_no_echo246(tmp_path, service):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": service,
                             "approved": True})
    assert resp.status_code in (404, 422), resp.text
    assert service not in resp.text
    assert "hunter246x" not in resp.text
    assert "246810" not in resp.text


def test_signin_app_spelling_needs_surface246(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": "gmail app",
                             "approved": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "needs_surface"
    assert resp.json()["service"] == "gmail"


# -- toggle / preset / settings identity exact, no echo -----------

def test_toggle_identity_exact246(tmp_path):
    panel, client = _mk(tmp_path)
    before = dict(panel.profile.toggle_levels)
    for toggle in ("Browser", "BROWSER", " browser",
                   "browser ", "shopping-payments",
                   "shopping payments", "voice-listening",
                   "ｂrowser", "browser\u200b", "emails",
                   "unknown246"):
        resp = client.post(
            f"/api/panel/toggles/{quote(toggle, safe='')}",
            headers=H, json={"level": 0})
        assert resp.status_code == 404, (toggle, resp.text)
        assert toggle.strip() not in resp.text or \
            toggle.strip() == "browser", (toggle, resp.text)
    assert dict(panel.profile.toggle_levels) == before
    for toggle in ("Browser", "shopping-payments",
                   "unknown246"):
        resp = client.post("/api/panel/approvals", headers=H,
                           json={"toggle": toggle,
                                 "action": "pay 500 to t246",
                                 "detail": "d@example.com",
                                 "amount": 500})
        assert resp.status_code == 404, (toggle, resp.text)
    assert panel.approvals == {}


def test_preset_job_settings_identity_no_echo246(tmp_path):
    panel, client = _mk(tmp_path)
    secretish = "sk-246secretvalue9f8e"
    for preset in ("Balanced", " balanced ", "unknown246",
                   secretish):
        resp = client.post("/api/panel/preset", headers=H,
                           json={"preset": preset})
        assert resp.status_code == 422, (preset, resp.text)
        assert secretish not in resp.text
    for toggle in ("Browser", "shopping-payments",
                   secretish):
        resp = client.post("/api/panel/jobs", headers=H,
                           json={"goal": "g246 job",
                                 "toggle": toggle,
                                 "kind": "once"})
        assert resp.status_code == 422, (toggle, resp.text)
        assert secretish not in resp.text
    for key in ("Apps.Browser", " apps.browser ",
                "apps/browser", secretish):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {key: "chrome246"}})
        assert resp.status_code == 422, (key, resp.text)
        assert secretish not in resp.text
    assert "apps.browser" not in panel.profile.settings or \
        panel.profile.settings.get("apps.browser") != "chrome246"


# -- orb / expiry / progress truth --------------------------------

def _agg(**kw):
    from friday.api.routes.panel import _orb_aggregate
    panel = NS(kill=NS(tripped=False), paused=False,
               orb_state=NS(value=kw.get("raw", "idle")),
               progress=NS(snapshot=lambda: {
                   "orb_state": kw.get("snap", "idle")}),
               background=None,
               tasks=kw.get("tasks", {}),
               approvals=kw.get("approvals", {}))
    return _orb_aggregate(panel)


def test_orb_truth246():
    now = time.time()
    pending = NS(status="pending", created_at=now - 60,
                 expires_at=now + 600)
    assert _agg(approvals={"a": pending}) == "waiting"
    expired = NS(status="pending", created_at=now - 7200,
                 expires_at=now - 60)
    assert _agg(approvals={"a": expired}) == "idle"
    # Corrupt vocabularies are unknown, never idle proof.
    assert _agg(raw="speaking") == "unknown"
    assert _agg(tasks={"a": NS(status="failed")}) == "idle"
    assert _agg(tasks={"a": NS(status="cancelled")}) == "idle"
    assert _agg(tasks={"a": NS(status="speaking")}) == "unknown"
    # A known lane still outranks a corrupt sibling lane.
    assert _agg(tasks={"a": NS(status="running"),
                       "b": NS(status="failed")}) == "acting"


def test_expiry_truth246():
    from friday.api.routes.panel import _approval_expired
    now = time.time()
    fresh = NS(created_at=now - 60, expires_at=now + 3600)
    assert _approval_expired(fresh, now=now) is False
    future = NS(created_at=now + 3600,
                expires_at=now + 7200)
    assert _approval_expired(future, now=now) is True
    overlong = NS(created_at=now - 60,
                  expires_at=now + 90000)
    assert _approval_expired(overlong, now=now) is True


def test_progress_truth246():
    from friday.overlay.progress import ProgressTracker
    pt = ProgressTracker()
    tid = pt.create_task("g246")
    pt._tasks[tid].state = "failed"
    view = pt.get(tid)
    assert view["state"] == "unknown", view
    assert view["can_cancel"] is False
    snap = pt.snapshot()
    assert snap["orb_state"] == "unknown", snap
    assert "unknown" in snap["summary"], snap


# -- backup exclusions / restore partial --------------------------

@pytest.mark.parametrize("name", [
    "evil.run", "evil.ko", "evil.vmdk", "evil.qcow2",
    "evil.webloc", "evil.mount", "evil.path",
    "evil.automount", ".azure/x", ".config/gcloud/x",
    ".svn/x", ".hg/x", ".tox/x", ".next/x", ".cache/x",
    ".idea/x", "docker-compose.yml", "docker-compose.yaml",
    ".gitlab-ci.yml", ".circleci/config.yml",
    "CMakeLists.txt", "meson.build", "BUILD.bazel",
    "WORKSPACE.bazel", "Berksfile", "build.gradle",
    "firebase-adminsdk-246.json", "x/.azure/y",
    "x/docker-compose.yml",
])
def test_member_exclusion246(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes.txt", "data.csv", "config.json",
    "settings.toml", "photo.jpg", "archive.zip",
    "memory/blob.bin", "compose-notes.yml",
    "cmake-notes.txt", "gradle-notes.txt",
    "build-notes.txt", "cache-notes.txt",
])
def test_member_exclusion_neighbours246(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


def _backup_entries(tmp_path):
    from friday.hardening.core import backup_profile
    from friday.profile import Profile
    from friday.profile.store import dumps_toml
    folder = tmp_path / "src246"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        dumps_toml(Profile(user_name="T").to_dict()),
        encoding="utf-8")
    (folder / "notes.txt").write_text("kept246",
                                      encoding="utf-8")
    dest = tmp_path / "backup246.zip"
    backup_profile(folder, dest)
    with zipfile.ZipFile(dest) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def _restore_raw(tmp_path, entries, manifest):
    from friday.hardening.core import restore_profile
    entries = dict(entries)
    entries["jarvis-backup-manifest.json"] = \
        json.dumps(manifest).encode()
    archive = tmp_path / "restore246.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return restore_profile(archive, tmp_path / "root246",
                           on_collision="rename")


def test_restore_partial_refused_no_partial246(tmp_path):
    entries = _backup_entries(tmp_path)
    manifest = json.loads(
        entries["jarvis-backup-manifest.json"])
    files = [{"path": n, "size": len(d),
              "sha256": hashlib.sha256(d).hexdigest()}
             for n, d in entries.items()
             if n != "jarvis-backup-manifest.json"]
    # Extra member the manifest does not list.
    manifest["files"] = [f for f in files
                         if f["path"] != "notes.txt"]
    with pytest.raises(ValueError):
        _restore_raw(tmp_path, entries, manifest)
    # Listed member the archive does not carry.
    manifest["files"] = files + [{
        "path": "ghost246.txt", "size": 3,
        "sha256": hashlib.sha256(b"abc").hexdigest()}]
    with pytest.raises(ValueError):
        _restore_raw(tmp_path, entries, manifest)
    root = tmp_path / "root246"
    assert not root.exists() or list(root.iterdir()) == []


# -- concurrent profile/settings/toggle merge ---------------------

def test_concurrent_cross_surface_merge246(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    panel2, client2 = _mk(tmp_path)
    assert client2.put(
        "/api/panel/settings", headers=H, json={
            "settings": {"apps.browser": "brave246"}}
    ).status_code == 200
    assert client.put(
        "/api/panel/settings", headers=H, json={
            "settings": {"apps.text_editor": "code246"}}
    ).status_code == 200
    assert client2.post("/api/panel/toggles/email",
                        headers=H,
                        json={"level": 0}).status_code == 200
    assert client.post("/api/panel/toggles/files",
                       headers=H,
                       json={"level": 0}).status_code == 200
    assert client2.put("/api/panel/profile", headers=H, json={
        "assistant_name": "Alpha246"}).status_code == 200
    assert client.put(
        "/api/panel/settings", headers=H, json={
            "settings": {"apps.file_manager": "fm246"}}
    ).status_code == 200
    # Clearing a value in one instance is not resurrected
    # by a stale unrelated save from the other.
    assert client.put(
        "/api/panel/settings", headers=H, json={
            "settings": {"apps.text_editor": ""}}
    ).status_code == 200
    assert client2.put(
        "/api/panel/settings", headers=H, json={
            "settings": {"apps.media_player": "mp246"}}
    ).status_code == 200
    disk = panel.store.load("T")
    assert disk.assistant_name == "Alpha246"
    assert disk.toggle_levels.get("email") == 0
    assert disk.toggle_levels.get("files") == 0
    assert disk.settings["apps.browser"] == "brave246"
    assert disk.settings["apps.file_manager"] == "fm246"
    assert disk.settings["apps.media_player"] == "mp246"
    assert disk.settings["apps.text_editor"] == ""


def test_concurrent_settings_threads246(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    panel2, client2 = _mk(tmp_path)
    codes = []

    def put(cli, key, value):
        codes.append(cli.put(
            "/api/panel/settings", headers=H,
            json={"settings": {key: value}}).status_code)

    threads = [
        threading.Thread(target=put, args=(
            client, "apps.browser", f"b{i}246"))
        for i in range(4)] + [
        threading.Thread(target=put, args=(
            client2, "apps.text_editor", f"e{i}246"))
        for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [200] * 8, codes
    disk = panel.store.load("T")
    assert disk.settings["apps.browser"].endswith("246")
    assert disk.settings["apps.text_editor"].endswith("246")
