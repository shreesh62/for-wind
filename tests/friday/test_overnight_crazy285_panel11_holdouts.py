"""Overnight crazy285 holdouts: panel/orb round11.

Unseen shapes probed at base 36400e1e, beyond crazy264:
thodi-der/ruk-jaa/tham-jao/wait-a-bit/thambna/viram pause
forms, kaam-jaari/parat-ye/wapas-chalu/pudhe resume forms
and kasa-ahes/status-kya-hai/kay-suru status forms queued,
clarified or went to a model instead of acting; deferred
agle-mahine/agle-saal/next-year frames queued work;
"jarvis backup/printing/sync/charging/install/render/
export/import/scan status" answered the JARVIS orb instead
of the named lane; task double-submits with lakh/crore,
litre/ml, km/m, day/week, midnight/noon, compound word
numbers, euro, half-dozen and tonne equivalence duplicated;
placeholder spellings past crazy264 (changethis,
to-be-filled, awaiting-configuration, temporary123,
keyboard/sequential/repeated tails, world/computer/
internet/baseball/killer/donald numbered weak passwords,
mykey123, sk-123456/abcdef/aaaaaa, not-given/unspecified/
omitted/censored/concealed, null/none-value, zero) and
dot/censored/concealed/x-mask redacted markers counted as
real keys; sign-in "wa web", "gpt chat", trailing-dot host
and signin-suffixed spellings were unknown while lookalikes
must stay refused without echo; backup members missed
compose/wrapper/lockfile/go/pyproject/tsconfig/angular,
OVF/systemd-target/crontab, gpg and credential-store
shapes, and a consistent-manifest compose member restored;
a script-preview terminal approval could never be decided
(binding computed over the bare command while the approval
detail carries the preview), deny left its memory-only
digest behind, and after reload the digest is gone so a
swapped script must still refuse while the unchanged
previewed script runs. Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

H = {"X-API-Key": "testkey123"}
SECRET = "sk-285" + "realkey9f8e7d6c5b4a3210fedcba"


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
    "jarvis thodi der", "jarvis ruk jaa", "jarvis tham jao",
    "jarvis wait a bit", "jarvis thambna", "jarvis thoda ruk",
    "jarvis thodi der thamb", "jarvis paanch minute thamb",
    "jarvis thamba jara", "jarvis viram de", "jarvis viram ghe",
    "थोड़ी देर रुको जार्विस", "जार्विस एक पल रुको",
    "roko jarvis ko",
])
def test_pause_softened285(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


@pytest.mark.parametrize("text", [
    "jarvis kaam jaari rakho", "jarvis parat ye",
    "jarvis wapas chalu ho", "jarvis pudhe chalu thev",
    "jarvis kaam pudhe ne", "jarvis chalu ho ja",
    "jarvis suru ho ja", "jarvis uth ja",
])
def test_resume_softened285(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert "Resumed" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis kasa ahes", "jarvis kashi ahes",
    "jarvis status kya hai", "status kya hai jarvis",
    "jarvis aata kay sthiti", "jarvis hal sang",
    "jarvis kay suru ahe", "jarvis kitna bacha hai",
    "jarvis kiti rahila ahe", "क्या हाल है जार्विस",
    "कसा आहेस जॉर्विस",
])
def test_status_softened285(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "agle mahine jarvis resume karo",
    "jarvis resume agle mahine karo",
    "agle saal jarvis pause karo",
    "next year pause jarvis",
    "ek saal baad jarvis band karo",
    "jarvis status agle mahine batana",
])
def test_control_deferred_inert285(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert panel.kill.tripped is False, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)
    assert body["answer"].strip(), (text, body)
    assert "Orb:" not in body["answer"], (text, body)


# -- lane-status identity inversion -------------------------------

@pytest.mark.parametrize("text,lane", [
    ("jarvis backup status batao", "backup"),
    ("jarvis printing status batao", "printing"),
    ("jarvis sync status batao", "sync"),
    ("jarvis charging status batao", "charging"),
    ("jarvis install status batao", "install"),
    ("jarvis render status batao", "render"),
    ("jarvis export status batao", "export"),
    ("jarvis import status batao", "import"),
    ("jarvis scan status batao", "scan"),
])
def test_lane_status_not_jarvis_status285(tmp_path, text, lane):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" not in body["answer"], (text, body)
    assert lane in body["answer"].lower(), (text, body)
    assert panel.paused is False, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis podcast pause karo", "jarvis movie pause karo",
    "jarvis reel band karo", "jarvis gaana pause kar",
])
def test_media_pause_not_jarvis_pause285(tmp_path, text):
    panel, client = _mk(tmp_path)
    _cmd(client, text)
    assert panel.paused is False, text
    assert panel.kill.tripped is False, text


# -- double-submit normalisation ----------------------------------

def test_task_double_submit285(tmp_path):
    panel, client = _mk(tmp_path)
    groups = [
        ("pay 1 lakh to a285", "pay 100000 to a285",
         "pay 1,00,000 to a285"),
        ("pay 2 lakh to b285", "pay 200000 to b285"),
        ("pay 1 crore to c285", "pay 10000000 to c285"),
        ("pay 1.5 lakh to d285", "pay 150000 to d285"),
        ("buy 1 litre milk285", "buy 1000 ml milk285",
         "buy 1l milk285", "buy 1 liter milk285"),
        ("buy 500 ml curd285", "buy 0.5 litre curd285"),
        ("walk285 1 km", "walk285 1000 m",
         "walk285 1000 metres", "walk285 1000 meters"),
        ("walk286 5 km", "walk286 5000 m"),
        ("timer285 2 days", "timer285 48 hours"),
        ("timer286 1 week", "timer286 7 days"),
        ("call285 at midnight", "call285 at 12 am",
         "call285 at 00:00"),
        ("call286 at noon", "call286 at 12 pm",
         "call286 at 12:00"),
        ("buy twenty five apples285", "buy 25 apples285"),
        ("buy twenty-five oranges285", "buy 25 oranges285"),
        ("buy one hundred mangoes285", "buy 100 mangoes285"),
        ("pay €5 to e285", "pay 5 euros to e285",
         "pay eur 5 to e285"),
        ("buy half dozen eggs285", "buy 6 eggs285"),
        ("weight285 1 tonne", "weight285 1000 kg"),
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
        "text": "pay 1 lakh to a285"}).json()["task"]["id"]
    for text in ("pay 2 lakh to a285", "buy 2 litre milk285",
                 "walk285 2 km", "timer285 3 days",
                 "call285 at 1 am", "buy 26 apples285",
                 "pay €6 to e285", "weight285 2 tonne"):
        other = client.post("/api/panel/tasks", headers=H,
                            json={"text": text}
                            ).json()["task"]["id"]
        assert other != base, text


# -- placeholder markers ------------------------------------------

@pytest.mark.parametrize("value", [
    "changethis", "to-be-filled", "awaiting-configuration",
    "temporary123", "zxcvbnm123", "a1b2c3", "world123",
    "computer123", "internet123", "baseball123",
    "killer123", "aa123456", "donald123", "qaz123",
    "wsx123", "123qwe", "123asd", "123zxc", "passw123",
    "mykey123", "sk-123456", "sk-abcdef", "sk-aaaaaa",
    "not-given", "unspecified", "omitted", "censored",
    "concealed", "null-value", "none-value", "zero",
    "....", "[censored]", "<concealed>", "xxxx",
])
def test_placeholder_key_more285(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True, value


@pytest.mark.parametrize("value", [
    "....", "censored", "concealed", "[censored]",
    "<concealed>", "xxxx",
])
def test_redacted_marker_more285(value):
    from friday.placeholder_keys import is_redacted_marker
    assert is_redacted_marker(value) is True, value


@pytest.mark.parametrize("value", [
    SECRET, "sunshine-285-real", "computer-science-285",
    "shadowfax-285", "censored-285-real", "zero-285-real",
    "world-285-real", "killer-285-real", "redacted-notes",
    "correct horse battery staple",
])
def test_placeholder_key_neighbours285(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False, value


def test_settings_placeholder285_keep_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("changethis", "temporary123", "world123",
                  "mykey123", "censored", "....", "xxxx"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET


@pytest.mark.parametrize("field,value", [
    ("user_name", "changethis"),
    ("assistant_name", "censored"),
    ("wake_phrase", "world123"),
])
def test_profile_placeholder_identity285(tmp_path, field, value):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: value})
    assert resp.status_code == 422, (field, value, resp.text)


# -- sign-in identity / secret refusal, no echo -------------------

@pytest.mark.parametrize("service,expected", [
    ("wa web", "whatsapp"), ("gpt chat", "chatgpt"),
    ("gmail.", "gmail"), ("signin gmail", "gmail"),
    ("gmail signin", "gmail"), ("insta signin", "instagram"),
    ("whatsapp signin", "whatsapp"),
    ("github signin", "github"),
    ("chatgpt signin", "chatgpt"),
])
def test_signin_spellings285(service, expected):
    from friday.signin import parse_service_request, resolve_service
    name, _user, secret = parse_service_request(service)
    assert secret is False, service
    spec = resolve_service(name) or resolve_service(service)
    assert spec is not None and spec.id == expected, (
        service, name)


@pytest.mark.parametrize("service", [
    "gmail-signin.example", "signin-gmail.example",
    "wa-web-verify", "gpt-chat-login", "gmail..com",
    "gmail pin 2851", "unknown285",
    "sk-285secretvalue9f8e",
])
def test_signin_refused_no_echo285(tmp_path, service):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": service,
                             "approved": True})
    assert resp.status_code in (404, 422), resp.text
    assert service not in resp.text
    assert "2851" not in resp.text


# -- orb truth neighbours ------------------------------------------

def _agg(**kw):
    from friday.api.routes.panel import _orb_aggregate
    panel = NS(kill=NS(tripped=kw.get("kill", False)),
               paused=kw.get("paused", False),
               orb_state=NS(value=kw.get("raw", "idle")),
               progress=NS(snapshot=lambda: {
                   "orb_state": kw.get("snap", "idle")}),
               background=None,
               tasks=kw.get("tasks", {}),
               approvals=kw.get("approvals", {}))
    return _orb_aggregate(panel)


def test_orb_truth285():
    now = time.time()
    pending = {"a": NS(status="pending",
                       created_at=now - 10,
                       expires_at=now + 3600)}
    expired = {"a": NS(status="pending",
                       created_at=now - 7200,
                       expires_at=now - 10)}
    assert _agg(paused=True, approvals=pending) == "waiting"
    assert _agg(kill=True,
                tasks={"a": NS(status="running")}) == "killed"
    assert _agg(approvals=expired,
                tasks={"a": NS(status="running")}) == "acting"
    assert _agg(tasks={"a": NS(status="bogus285")}) == "unknown"
    assert _agg(tasks={"a": NS(status="running"),
                       "b": NS(status="bogus285")}) == "acting"
    assert _agg(paused=True,
                tasks={"a": NS(status="queued")}) == "paused"


# -- backup exclusions / restore partial --------------------------

@pytest.mark.parametrize("name", [
    "compose.yml", "compose.yaml",
    "docker-compose.override.yml", "gradlew", "mvnw",
    "package-lock.json", "pnpm-lock.yaml",
    "pnpm-workspace.yaml", "go.mod", "go.sum", "go.work",
    "requirements.txt",
    "pyproject.toml", "tsconfig.json", "jsconfig.json",
    "angular.json", "evil.ovf", "evil.target",
    "evil.crontab", "evil.gpg", "evil.asc", "evil.kbx",
    ".config/gh/hosts.yml", ".terraformrc",
    "x/compose.yaml", "x/gradlew", "x/go.mod",
])
def test_member_exclusion285(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes285.txt", "compose-notes.txt", "gradle-notes.txt",
    "package-notes.json", "requirements-notes.txt",
    "config285.toml", "readme285.md", ".gitignore",
    ".editorconfig", "calendar285.ics", "data285.json",
])
def test_member_exclusion_neighbours285(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


def test_restore_partial_refused_no_partial285(tmp_path):
    from friday.hardening.core import (
        backup_profile, restore_profile)
    from friday.profile import Profile
    from friday.profile.store import dumps_toml
    folder = tmp_path / "src285"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        dumps_toml(Profile(user_name="T").to_dict()),
        encoding="utf-8")
    (folder / "notes.txt").write_text("kept285",
                                      encoding="utf-8")
    dest = tmp_path / "backup285.zip"
    backup_profile(folder, dest)
    with zipfile.ZipFile(dest) as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    manifest = json.loads(
        entries["jarvis-backup-manifest.json"])
    plain = [(n, d) for n, d in entries.items()
             if n != "jarvis-backup-manifest.json"]

    def attempt(label, raw, man):
        archive = tmp_path / f"{label}285.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for name, data in raw:
                zf.writestr(name, data)
            zf.writestr("jarvis-backup-manifest.json",
                        json.dumps(man).encode())
        root = tmp_path / f"root-{label}285"
        with pytest.raises(ValueError):
            restore_profile(archive, root,
                            on_collision="rename")
        assert not root.exists() or \
            list(root.rglob("*")) == [], label

    # A build entry point with a fully consistent manifest
    # still refuses whole, leaving no partial profile.
    man = dict(manifest)
    man["files"] = manifest["files"] + [{
        "path": "compose.yaml", "size": 3,
        "sha256": hashlib.sha256(b"abc").hexdigest()}]
    attempt("compose", plain + [("compose.yaml", b"abc")], man)
    # Manifest ghost / zip extra mismatch likewise.
    man = dict(manifest)
    man["files"] = manifest["files"] + [{
        "path": "ghost285.txt", "size": 3,
        "sha256": hashlib.sha256(b"abc").hexdigest()}]
    attempt("ghost", plain, man)
    attempt("extra", plain + [("extra285.txt", b"extra")],
            manifest)


# -- toggle-off / kill persistence across instances ---------------

def _pay(client):
    return client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments",
        "action": "pay 500 to stale285",
        "detail": "stale@example.com", "amount": 500})


def test_stale_instance_toggle_off_blocks_decide285(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    _panel2, client2 = _mk(tmp_path)
    client2.post("/api/panel/toggles/shopping_payments",
                 headers=H, json={"level": 0})
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "always"})
    assert resp.status_code == 409, resp.text
    assert panel.approvals[aid].status == "pending"
    assert panel.profile.standing_rules == []


def test_stale_instance_kill_blocks_decide285(tmp_path):
    panel, client = _mk(tmp_path)
    aid = _pay(client).json()["approval"]["id"]
    _panel2, client2 = _mk(tmp_path)
    client2.post("/api/panel/daemon/kill", headers=H)
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "always"})
    assert resp.status_code == 409, resp.text
    assert panel.approvals[aid].status == "pending"
    assert panel.profile.standing_rules == []


def test_kill_pause_persistence285(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    client.post("/api/panel/daemon/kill", headers=H)
    panel2, client2 = _mk(tmp_path)
    assert panel2.paused is True
    assert panel2.kill.tripped is True
    client2.post("/api/panel/daemon/reset-kill", headers=H)
    client2.post("/api/panel/daemon/resume", headers=H)
    panel3, _client3 = _mk(tmp_path)
    assert panel3.paused is False
    assert panel3.kill.tripped is False


# -- script-preview digest: memory-only, binding exact ------------

def _script_approval(panel, client, body="print('previewed285')\n"):
    script = Path(panel.terminal.root) / "job285.py"
    script.write_text(body, encoding="utf-8")
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job285.py"})
    assert resp.status_code == 200, resp.text
    aid = resp.json()["result"]["approval_id"]
    assert aid, resp.text
    return script, aid


def test_script_preview_decide_runs_previewed285(tmp_path):
    panel, client = _mk(tmp_path)
    _script, aid = _script_approval(panel, client)
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is True, result
    assert "previewed285" in result["stdout"], result


def test_script_preview_swapped_refused285(tmp_path):
    panel, client = _mk(tmp_path)
    script, aid = _script_approval(panel, client)
    script.write_text("print('swapped285')\n", encoding="utf-8")
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is False, result
    assert "swapped285" not in result["stdout"], result


def test_script_preview_reload_unchanged_runs285(tmp_path):
    panel, client = _mk(tmp_path)
    _script, aid = _script_approval(panel, client)
    # Digest is memory-only: a fresh panel has none, yet the
    # unchanged previewed script is still the approved work.
    panel2, client2 = _mk(tmp_path)
    assert not getattr(panel2, "_terminal_preview_digests", {})
    resp = client2.post(f"/api/panel/approvals/{aid}/decide",
                        headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is True, result
    assert "previewed285" in result["stdout"], result


def test_script_preview_reload_swapped_refused285(tmp_path):
    panel, client = _mk(tmp_path)
    script, aid = _script_approval(panel, client)
    panel2, client2 = _mk(tmp_path)
    script.write_text("print('swapped285')\n", encoding="utf-8")
    resp = client2.post(f"/api/panel/approvals/{aid}/decide",
                        headers=H, json={"decision": "once"})
    assert resp.status_code in (200, 409), resp.text
    if resp.status_code == 200:
        result = resp.json()["terminal_result"]
        assert result["ok"] is False, result
        assert "swapped285" not in result.get("stdout", ""), result


def test_script_preview_deny_clears_digest285(tmp_path):
    panel, client = _mk(tmp_path)
    _script, aid = _script_approval(panel, client)
    assert aid in panel._terminal_preview_digests
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "deny"})
    assert resp.status_code == 200, resp.text
    assert aid not in panel._terminal_preview_digests


def test_concurrent_terminal_decide_once285(tmp_path):
    panel, client = _mk(tmp_path)
    _script, aid = _script_approval(
        panel, client,
        body="open('ran285.txt', 'a').write('x')\n"
             "print('ran285')\n")
    codes = []

    def decide():
        codes.append(client.post(
            f"/api/panel/approvals/{aid}/decide", headers=H,
            json={"decision": "once"}).status_code)

    threads = [threading.Thread(target=decide)
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes.count(200) == 1, codes
    marker = Path(panel.terminal.root) / "ran285.txt"
    assert marker.read_text(encoding="utf-8") == "x"
