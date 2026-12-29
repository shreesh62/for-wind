"""Overnight crazy264 holdouts: panel/orb round10.

Unseen shapes probed at base a7678288, beyond crazy246:
thoda-der/zara/ek-minute/pause-karna/wait-karo/tham-ja
pause forms, chaloo/start/back-to-work/resume-karna/
aage-badh resume forms, turant/lagech/abort kill forms
and kay-kartoy/health/busy/free status forms queued,
clarified or went to a model instead of acting; deferred
do-din/ek-hafte frames, a chahiye question and an agar
conditional queued work; "jarvis download/video status"
answered JARVIS orb/music status and media pause/resume
beside the jarvis name must not move global state; task
double-submits with 1k, word numbers, hour/minute and
second/minute equivalence, 24h clock, month spellings,
emoji tails and accent folds duplicated; placeholder
spellings past crazy246 (pass123, 1111, 123123, qwe123,
column walks, p@ssw0rd, secretkey, not-applicable, nan,
false, nope) and #/@/%-wrapped redacted markers counted
as real keys; sign-in "mail.google", "chat.openai",
"openai chat", "g-mail app", "chat-gpt app" and Devanagari
insta were unknown while lookalikes must stay refused
without echo; panel-lane planning/verifying/retrying/
repairing tasks read orb unknown and interrupted likewise;
backup members missed CI/deploy/build entry points, git
driver/submodule config, systemd unit suffixes, cron and
mailbox-store shapes. Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import zipfile
from types import SimpleNamespace as NS

import pytest

H = {"X-API-Key": "testkey123"}
SECRET = "sk-264" + "realkey9f8e7d6c5b4a3210fedcba"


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
    "jarvis thoda der ruko", "thamb zara jarvis",
    "jarvis ek minute", "ek second jarvis",
    "jarvis pause karna", "pause karna jarvis",
    "wait karo jarvis", "jarvis tham ja",
    "रुको जार्विस ज़रा", "जार्विस ज़रा रुको",
    "जॉर्विस जरा थांब ना",
])
def test_pause_softened264(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


@pytest.mark.parametrize("text", [
    "chaloo karo jarvis", "jarvis start karo",
    "start again jarvis", "jarvis back to work",
    "kaam par wapas aao jarvis",
    "jarvis resume karna", "resume karna jarvis",
    "jarvis aage badh", "badho aage jarvis",
    "jarvis kaam shuru karo phir se",
])
def test_resume_softened264(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert "Resumed" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "turant band karo jarvis", "jarvis lagech band kar",
    "abort jarvis", "jarvis abort karo",
    "तुरंत बंद करो जार्विस", "लगेच बंद कर जॉर्विस",
])
def test_kill_softened264(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.kill.tripped is True, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "tu kay kartoy jarvis", "jarvis aata kay kartoy",
    "health batao jarvis", "jarvis health check",
    "are you ok jarvis", "jarvis tu theek ahes ka",
    "jarvis busy hai kya", "jarvis free hai kya",
    "jarvis abhi kya kar rahe ho",
    "काय करतोयस जॉर्विस", "क्या कर रहे हो जार्विस",
])
def test_status_softened264(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "do din baad jarvis pause karo",
    "ek hafte baad jarvis pause karo",
    "pause karna chahiye jarvis ko",
    "agar jarvis pause ho gaya to",
    "next month pause jarvis",
    "should I pause jarvis",
    "jarvis status nantar sang",
])
def test_control_deferred_inert264(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert panel.kill.tripped is False, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)
    assert body["answer"].strip(), (text, body)
    assert "Orb:" not in body["answer"], (text, body)


# -- control identity inversion traps -----------------------------

@pytest.mark.parametrize("text,lane", [
    ("jarvis download status batao", "download"),
    ("jarvis video status batao", "video"),
    ("download status batao jarvis", "download"),
])
def test_lane_status_not_jarvis_status264(tmp_path, text, lane):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" not in body["answer"], (text, body)
    assert lane in body["answer"].lower(), (text, body)
    assert panel.paused is False, (text, body)


@pytest.mark.parametrize("text", [
    "jarvis music pause karo", "pause jarvis music",
    "jarvis song band karo", "jarvis gaana band kar",
])
def test_media_pause_not_jarvis_pause264(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert panel.kill.tripped is False, (text, body)


@pytest.mark.parametrize("text", [
    "resume jarvis music", "jarvis music resume karo",
    "jarvis video resume karo",
])
def test_media_resume_not_jarvis_resume264(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)


# -- double-submit normalisation ----------------------------------

def test_task_double_submit264(tmp_path):
    panel, client = _mk(tmp_path)
    groups = [
        ("pay 1k to x264", "pay 1000 to x264",
         "pay 1,000 to x264", "pay 1.0k to x264"),
        ("pay 1.5k to y264", "pay 1500 to y264"),
        ("buy two apples264", "buy 2 apples264"),
        ("volume264 fifty", "volume264 50"),
        ("timer264 1 hour", "timer264 60 minutes",
         "timer264 60 min", "timer264 1h"),
        ("timer264 120 seconds", "timer264 2 min"),
        ("wait264 1.5 hours", "wait264 90 minutes"),
        ("call264 at 17:00", "call264 at 5pm",
         "call264 at 5 pm"),
        ("call264 at 12:30", "call264 at 12:30 pm"),
        ("remind264 on 5 jan", "remind264 on 5 january",
         "remind264 on jan 5", "remind264 on january 5"),
        ("open notepad264", "open notepad264 🙂",
         "open notepad264!"),
        ("cafe264 open", "café264 open",
         "cafe\u0301264 open"),
        ("buy 1 dozen eggs264", "buy 12 eggs264"),
        ("buy 2.5kg rice264", "buy 2500g rice264",
         "buy 2.5 kilograms rice264"),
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
        "text": "pay 1k to x264"}).json()["task"]["id"]
    for text in ("pay 2k to x264", "buy three apples264",
                 "timer264 2 hours", "call264 at 18:00",
                 "remind264 on 6 jan", "buy 3kg rice264"):
        other = client.post("/api/panel/tasks", headers=H,
                            json={"text": text}
                            ).json()["task"]["id"]
        assert other != base, text


# -- placeholder markers ------------------------------------------

@pytest.mark.parametrize("value", [
    "pass123", "passwd123", "pwd123", "1111", "9999",
    "123123", "112233", "qwe123", "qweasdzxc",
    "1qaz2wsx", "zaq12wsx", "2wsx3edc", "p@ssw0rd",
    "p@ssword", "secretkey", "not applicable",
    "not-applicable", "nan", "false", "nope",
    "#redacted#", "@redacted@", "%redacted%",
    "#hidden#", "@masked@",
])
def test_placeholder_key_more264(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True, value


@pytest.mark.parametrize("value", [
    "#redacted#", "@redacted@", "%redacted%",
    "#hidden#", "@masked@",
])
def test_redacted_marker_more264(value):
    from friday.placeholder_keys import is_redacted_marker
    assert is_redacted_marker(value) is True, value


@pytest.mark.parametrize("value", [
    SECRET, "passage-264", "secretary-264",
    "nanotechnology-264", "falsehood-264", "nope-264-real",
    "correct horse battery staple", "qwerty-264-real-key",
])
def test_placeholder_key_neighbours264(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False, value


def test_settings_placeholder264_keep_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("pass123", "1111", "qwe123", "1qaz2wsx",
                  "p@ssw0rd", "secretkey", "not applicable",
                  "#redacted#"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET


@pytest.mark.parametrize("field,value", [
    ("user_name", "not applicable"),
    ("assistant_name", "secretkey"),
    ("wake_phrase", "pass123"),
])
def test_profile_placeholder_identity264(tmp_path, field, value):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: value})
    assert resp.status_code == 422, (field, value, resp.text)


# -- sign-in identity / secret refusal, no echo -------------------

@pytest.mark.parametrize("service,expected", [
    ("mail.google", "gmail"), ("chat.openai", "chatgpt"),
    ("web.whatsapp", "whatsapp"),
    ("openai chat", "chatgpt"), ("g-mail app", "gmail"),
    ("chat-gpt app", "chatgpt"), ("git-hub app", "github"),
    ("whats-app web", "whatsapp"),
    ("इंस्टा", "instagram"), ("इन्स्टा", "instagram"),
])
def test_signin_spellings264(service, expected):
    from friday.signin import parse_service_request, resolve_service
    name, _user, secret = parse_service_request(service)
    assert secret is False, service
    spec = resolve_service(name) or resolve_service(service)
    assert spec is not None and spec.id == expected, (
        service, name)


@pytest.mark.parametrize("service", [
    "gmail-secure-login", "secure-gmail",
    "gmail.verify.example",
    "accounts.google.com.evil.example",
    "instagram-login.example", "whatsapp-verify",
    "github-login.example", "chatgpt-login",
    "gmаil", "gmail pin 2641", "unknown264",
    "sk-264secretvalue9f8e",
])
def test_signin_refused_no_echo264(tmp_path, service):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": service,
                             "approved": True})
    assert resp.status_code in (404, 422), resp.text
    assert service not in resp.text
    assert "2641" not in resp.text


def test_signin_truncated_host_needs_surface264(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": "mail.google",
                             "approved": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "needs_surface"
    assert resp.json()["service"] == "gmail"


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


def test_orb_truth264():
    # Active progress-lane states on a panel task are acting,
    # never unknown; interrupted is a known terminal.
    for status in ("planning", "verifying", "retrying",
                   "repairing"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "acting", status
    assert _agg(tasks={"a": NS(status="interrupted")}) == "idle"
    assert _agg(tasks={"a": NS(status="killed")}) == "idle"
    assert _agg(raw="background_busy") == "background_busy"
    # Corrupt vocabularies stay unknown, never idle proof.
    assert _agg(tasks={"a": NS(status="bogus264")}) == "unknown"
    assert _agg(tasks={"a": NS(status="planning"),
                       "b": NS(status="bogus264")}) == "acting"


def test_expiry_truth264():
    from friday.api.routes.panel import _approval_expired
    now = time.time()
    # Small clock skew on created_at is still a live grant;
    # beyond the skew bound it is not.
    assert _approval_expired(
        NS(created_at=now + 60, expires_at=now + 3660),
        now=now) is False
    assert _approval_expired(
        NS(created_at=now + 3600, expires_at=now + 7200),
        now=now) is True
    # Expiry at/before creation is not a grant.
    assert _approval_expired(
        NS(created_at=now - 60, expires_at=now - 60),
        now=now) is True
    assert _approval_expired(
        NS(created_at=now - 60, expires_at=float("nan")),
        now=now) is True
    assert _approval_expired(
        NS(created_at=None, expires_at=now + 600),
        now=now) is True


def test_progress_truth264():
    from friday.overlay.progress import ProgressTracker
    for state in ("planning", "verifying", "retrying",
                  "repairing"):
        pt = ProgressTracker()
        tid = pt.create_task("g264")
        pt._tasks[tid].state = state
        view = pt.get(tid)
        assert view["state"] == state, view
        assert view["can_cancel"] is True, view
        assert pt.snapshot()["orb_state"] == "acting", state
    pt = ProgressTracker()
    tid = pt.create_task("g264")
    pt._tasks[tid].state = "interrupted"
    view = pt.get(tid)
    assert view["state"] == "interrupted", view
    assert view["can_cancel"] is False
    assert view["can_resume"] is False


# -- backup exclusions / restore partial --------------------------

@pytest.mark.parametrize("name", [
    ".travis.yml", "azure-pipelines.yml", ".drone.yml",
    "bitbucket-pipelines.yml", "appveyor.yml",
    ".appveyor.yml", "Procfile", ".gitpod.yml",
    ".devcontainer/devcontainer.json", ".replit",
    "fly.toml", "vercel.json", "netlify.toml",
    ".gitattributes", ".gitmodules", ".babelrc",
    ".eslintrc", ".eslintrc.json", ".yarnrc",
    ".yarnrc.yml", "Cargo.toml", "pom.xml", "build.xml",
    "evil.cron", ".crontab", "evil.kext", "evil.efi",
    "evil.pst", "evil.ost", "evil.truststore",
    "evil.slice", "evil.scope", "evil.device",
    "evil.swap", "evil.nspawn", "evil.link",
    "evil.netdev", "evil.network",
    "x/.travis.yml", "x/Procfile", "x/.gitmodules",
])
def test_member_exclusion264(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes264.txt", "calendar264.ics", "contacts264.vcf",
    "mail264.eml", ".mailmap", ".editorconfig",
    "cargo-notes.toml", "procfile-notes.txt",
    "travis-notes.yml", "cron-notes.txt",
    "data264.db", "memory264.sqlite",
])
def test_member_exclusion_neighbours264(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


def _backup_entries(tmp_path):
    from friday.hardening.core import backup_profile
    from friday.profile import Profile
    from friday.profile.store import dumps_toml
    folder = tmp_path / "src264"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        dumps_toml(Profile(user_name="T").to_dict()),
        encoding="utf-8")
    (folder / "notes.txt").write_text("kept264",
                                      encoding="utf-8")
    dest = tmp_path / "backup264.zip"
    backup_profile(folder, dest)
    with zipfile.ZipFile(dest) as zf:
        return {n: zf.read(n) for n in zf.namelist()}


def test_restore_partial_refused_no_partial264(tmp_path):
    from friday.hardening.core import restore_profile
    entries = _backup_entries(tmp_path)
    manifest = json.loads(
        entries["jarvis-backup-manifest.json"])
    files = [{"path": n, "size": len(d),
              "sha256": hashlib.sha256(d).hexdigest()}
             for n, d in entries.items()
             if n != "jarvis-backup-manifest.json"]

    def attempt(label, raw, man):
        archive = tmp_path / f"{label}264.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for name, data in raw:
                zf.writestr(name, data)
            zf.writestr("jarvis-backup-manifest.json",
                        json.dumps(man).encode())
        root = tmp_path / f"root-{label}264"
        with pytest.raises(ValueError):
            restore_profile(archive, root,
                            on_collision="rename")
        assert not root.exists() or \
            list(root.rglob("*")) == [], label

    plain = [(n, d) for n, d in entries.items()
             if n != "jarvis-backup-manifest.json"]
    # Duplicate member, case-colliding members, a symlink
    # member and a manifest/profile identity mismatch all
    # refuse whole, leaving no partial profile behind.
    attempt("dup", plain + [("notes.txt", b"evil264")],
            manifest)
    case = dict(entries)
    case["Notes.txt"] = b"other264"
    man = dict(manifest)
    man["files"] = files + [{
        "path": "Notes.txt", "size": 8,
        "sha256": hashlib.sha256(b"other264").hexdigest()}]
    attempt("case", [(n, d) for n, d in case.items()
                     if n != "jarvis-backup-manifest.json"],
            man)
    man = dict(manifest)
    man["profile_name"] = "Other264"
    attempt("name", plain, man)
    # Symlink member with a consistent manifest.
    archive = tmp_path / "link264.zip"
    link_entries = dict(entries)
    link_entries["link264"] = b"/etc/passwd"
    man = dict(manifest)
    man["files"] = files + [{
        "path": "link264", "size": 11,
        "sha256": hashlib.sha256(b"/etc/passwd").hexdigest()}]
    with zipfile.ZipFile(archive, "w") as zf:
        for name, data in plain:
            zf.writestr(name, data)
        info = zipfile.ZipInfo("link264")
        info.external_attr = 0o120777 << 16
        info.create_system = 3
        zf.writestr(info, b"/etc/passwd")
        zf.writestr("jarvis-backup-manifest.json",
                    json.dumps(man).encode())
    root = tmp_path / "root-link264"
    with pytest.raises(ValueError):
        restore_profile(archive, root, on_collision="rename")
    assert not root.exists() or list(root.rglob("*")) == []


# -- concurrent double-submit / decide merge ----------------------

def test_concurrent_identical_task_queue_memory264(tmp_path):
    panel, client = _mk(tmp_path)
    task_ids, queue_keys, memory_totals = [], [], []

    def submit():
        resp = client.post("/api/panel/tasks", headers=H,
                           json={"text": "pay 1k to conc264"})
        task_ids.append(resp.json()["task"]["id"])
        resp = client.post("/api/panel/queue", headers=H,
                           json={"goal": "queue264 goal"})
        queue_keys.append(
            resp.json()["task"]["idempotency_key"])
        client.post("/api/panel/memory", headers=H,
                    json={"text": "fav colour264 blue"})

    threads = [threading.Thread(target=submit)
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(task_ids)) == 1, task_ids
    assert len(set(queue_keys)) == 1, queue_keys
    listed = client.get("/api/panel/memory", headers=H).json()
    assert listed["total"] == 1, listed


def test_concurrent_approval_decide_once264(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments",
        "action": "pay 500 to decide264",
        "detail": "d@example.com", "amount": 500})
    aid = resp.json()["approval"]["id"]
    codes = []

    def decide(decision):
        codes.append(client.post(
            f"/api/panel/approvals/{aid}/decide", headers=H,
            json={"decision": decision}).status_code)

    threads = [threading.Thread(target=decide, args=(d,))
               for d in ("once", "deny", "once", "deny")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes.count(200) == 1, codes
    assert panel.approvals[aid].status in (
        "approved", "denied"), panel.approvals[aid].status
