"""Overnight crazy302 holdouts: panel/orb round12.

Unseen shapes probed at base ddb2dbda, beyond crazy285:
hold-on-a-sec/hold-up/thamb-jara-vel/sabr/pratiksha/
vaat-bagh/break-lo/ruko-zara/just-a-moment/hang-on pause
forms, lage-raho/pudhe-sark/kaam-suru-thev/dobara-chalu/
keep-going/proceed resume forms and kay-chalu-ahe/
progress-kya-hai/kiti-jhala/kutheparyant/report-do/
scene-kay status forms queued, clarified or went to a
model instead of acting; jab-main-bolu/thodi-der-baad/
nantar/status-baad-me deferred frames queued work;
"jarvis network/vpn/printer/camera/speaker/bluetooth/
hotspot/antivirus/disk/cpu/ram/server status" answered
the JARVIS orb instead of the named lane; a pause-first
compound with a softened pause clause queued the whole
sentence instead of holding the media sibling named and
unqueued; task double-submits with fortnight/decade/
gross/pair, foot/yard/inch, half/quarter and vulgar
fractions, thousand/million/billion multipliers, a
compound 1-hour-30-minutes duration, and a currency
prefix after an earlier number duplicated; placeholder
spellings past crazy285 (change123, harley/ranger/
buster/soccer/hockey/george/tigger/andrew/joshua/
nicole/anthony/justin/andrea numbered weak passwords,
sk-test/sk-demo/sk-yyyy, incomplete/unfilled,
[private]/[secret], private123, q1w2e3r4/p0o9i8u7
walks, pokemon/naruto/lol12345) counted as real keys;
a generic saved login handle saved as "spotify" was
not found for "spotify.com"/"www.spotify.com" (and
vice versa) while lookalikes must stay refused without
echo; backup members missed mfa/authenticator stores,
browser Web Data/cert9/places/history/localstorage/
indexeddb, cache dirs, crash dumps, registry hives,
certificates, password-manager exports, pid/socket/
fifo/pipe, journal/trace/etl/evtx and thumbnail/OS
runtime files. Script-preview digest stays memory-only
and bound to the exact shown detail across reload and
re-preview; kill survives restart until explicit
confirmed reset; global pause is durable. Fakes only;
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
SECRET = "sk-302" + "realkey9f8e7d6c5b4a3210fedcba"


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
    "jarvis hold on a sec", "jarvis hold up",
    "jarvis thamb jara vel", "jarvis thoda sa sabr karo",
    "jarvis pratiksha kar", "jarvis vaat bagh",
    "jarvis vaat paha", "jarvis break lo",
    "jarvis ruko zara", "jarvis ek second ruk",
    "jarvis just a moment", "jarvis one moment please",
    "jarvis hang on", "jarvis gimme a sec",
    "jarvis thodi der ke liye ruko", "jarvis kuch der thamb",
    "jarvis stop for a bit", "jarvis pause for a while",
    "jarvis thambun raha", "jarvis thamb jara",
    "जार्विस ज़रा ठहरो", "जार्विस प्रतीक्षा कर",
    "जार्विस वाट बघ", "जार्विस एक क्षण थांब",
    "जार्विस थांब जरा वेळ", "जार्विस वाट पहा",
])
def test_pause_softened302(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


@pytest.mark.parametrize("text", [
    "jarvis lage raho", "jarvis pudhe sark",
    "jarvis kaam suru thev", "jarvis dobara chalu karo",
    "jarvis get back to it", "jarvis keep going",
    "jarvis proceed karo", "jarvis kaam aage badhao",
    "jarvis kaam pudhe chalu kar", "jarvis chalu thev kaam",
    "jarvis suru thev", "जार्विस काम सुरू कर",
    "जार्विस काम सुरू ठेव", "जार्विस पुढे सरक",
])
def test_resume_softened302(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert "Resumed" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis kay chalu ahe", "jarvis progress kya hai",
    "jarvis kiti jhala", "jarvis kutheparyant aala",
    "jarvis report do", "jarvis update batao",
    "jarvis kya scene hai", "jarvis scene kay ahe",
    "jarvis kasa chalala ahe", "jarvis kaam kahan tak hua",
    "jarvis kaam kiti jhala", "jarvis kiti vel lagel",
    "jarvis kitna time lagega", "जार्विस काय चालू आहे",
    "जार्विस किती झाले", "जार्विस क्या चल रहा है",
    "जार्विस काम किती झाले", "जार्विस प्रगती काय आहे",
])
def test_status_softened302(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis pause karo jab main bolu",
    "jarvis resume jab main kahu",
    "jarvis pause karo thodi der baad",
    "thodi der baad jarvis resume karo",
    "jarvis nantar thamb",
    "jarvis status baad me batana",
    "जार्विस नंतर थांब",
    "जार्विस थोड्या वेळाने थांब",
])
def test_control_deferred_inert302(tmp_path, text):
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
    ("jarvis network status batao", "network"),
    ("jarvis vpn status batao", "vpn"),
    ("jarvis printer status batao", "printer"),
    ("jarvis camera status batao", "camera"),
    ("jarvis speaker status batao", "speaker"),
    ("jarvis bluetooth status batao", "bluetooth"),
    ("jarvis hotspot status batao", "hotspot"),
    ("jarvis antivirus status batao", "antivirus"),
    ("jarvis disk status batao", "disk"),
    ("jarvis cpu status batao", "cpu"),
    ("jarvis ram status batao", "ram"),
    ("jarvis server status batao", "server"),
])
def test_lane_status_not_jarvis_status302(tmp_path, text, lane):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" not in body["answer"], (text, body)
    assert lane in body["answer"].lower(), (text, body)
    assert panel.paused is False, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis video pause kar", "jarvis gaana thambav",
    "jarvis music thambav", "jarvis spotify pause kar",
])
def test_media_pause_not_jarvis_pause302(tmp_path, text):
    panel, client = _mk(tmp_path)
    _cmd(client, text)
    assert panel.paused is False, text
    assert panel.kill.tripped is False, text


# -- pause-first compound holds media sibling ---------------------

@pytest.mark.parametrize("text,sibling", [
    ("jarvis pause karo aur gaana chalao", "gaana chalao"),
    ("jarvis pause and play spotify", "play spotify"),
    ("jarvis thamb ani gaana vajav", "gaana vajav"),
    ("jarvis thamb jara ani gaana vajav", "gaana vajav"),
    ("jarvis ruko aur music chalao", "music chalao"),
    ("pause jarvis, play yellow on spotify",
     "play yellow on spotify"),
    ("jarvis pause karo aur yellow chalao spotify par",
     "yellow chalao spotify par"),
    ("जार्विस थांब आणि गाणं वाजव", "gaana"),
])
def test_pause_first_compound_holds_sibling302(
        tmp_path, text, sibling):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert sibling in body["answer"], (text, body)
    # Held and named, never queued behind the pause.
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


# -- double-submit normalisation ----------------------------------

def test_task_double_submit302(tmp_path):
    panel, client = _mk(tmp_path)
    groups = [
        ("timer302 1 fortnight", "timer302 14 days"),
        ("timer303 1 decade", "timer303 10 years"),
        ("buy304 1 gross", "buy304 144"),
        ("buy305 1 pair", "buy305 2"),
        ("len302 1 foot", "len302 12 inches"),
        ("len303 1 yard", "len303 3 feet"),
        ("len304 1 inch", "len304 2.54 cm"),
        ("buy307 half kg", "buy307 0.5 kg"),
        ("buy308 quarter kg", "buy308 250 g"),
        ("buy313 ½ kg", "buy313 0.5 kg"),
        ("buy314 ¼ kg", "buy314 0.25 kg"),
        ("pay307 1 thousand", "pay307 1000"),
        ("pay308 10 thousand", "pay308 10000"),
        ("pay309 1 million", "pay309 1000000"),
        ("pay310 1 billion", "pay310 1000000000"),
        ("timer307 1 hour 30 minutes", "timer307 90 minutes"),
        # A currency prefix after an earlier number is the
        # same amount as its suffix spelling; the earlier
        # number must not swallow the currency marker.
        ("order302 rs 500", "order302 500 rupees"),
        ("order303 ₹500", "order303 500 rupees"),
        ("order304 $5", "order304 5 dollars"),
        ("order305 €5", "order305 5 euros"),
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
        "text": "timer302 1 fortnight"}).json()["task"]["id"]
    for text in ("timer302 15 days", "buy304 2 gross",
                 "len302 2 foot", "buy307 1 kg",
                 "pay307 2 thousand", "order302 rs 501",
                 "order304 $6"):
        other = client.post("/api/panel/tasks", headers=H,
                            json={"text": text}
                            ).json()["task"]["id"]
        assert other != base, text


# -- placeholder markers ------------------------------------------

@pytest.mark.parametrize("value", [
    "change123", "harley123", "ranger123", "buster123",
    "soccer123", "hockey123", "george123", "tigger123",
    "andrew123", "joshua123", "nicole123", "anthony1",
    "justin123", "andrea123", "sk-test", "sk-demo",
    "sk-yyyy", "incomplete", "unfilled", "[private]",
    "[secret]", "private123", "q1w2e3r4", "p0o9i8u7",
    "pokemon123", "naruto123", "lol12345",
])
def test_placeholder_key_more302(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True, value


@pytest.mark.parametrize("value", [
    "[private]", "[secret]", "private123",
])
def test_redacted_marker_more302(value):
    from friday.placeholder_keys import is_redacted_marker
    assert is_redacted_marker(value) is True, value


@pytest.mark.parametrize("value", [
    SECRET, "harley-302-real", "pokemon-302-real",
    "private-notes-302", "incomplete-302-real",
    "changeover-302-real", "correct horse battery staple",
])
def test_placeholder_key_neighbours302(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False, value


def test_settings_placeholder302_keep_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("change123", "harley123", "sk-test",
                  "incomplete", "[private]", "pokemon123"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET


@pytest.mark.parametrize("field,value", [
    ("user_name", "incomplete"),
    ("assistant_name", "[private]"),
    ("wake_phrase", "harley123"),
])
def test_profile_placeholder_identity302(tmp_path, field, value):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: value})
    assert resp.status_code == 422, (field, value, resp.text)


# -- sign-in: generic needs saved handle, lookalike refused -------

def _save_handle(panel, service):
    from friday.profile.credentials import CredentialHandle
    handle = CredentialHandle(
        "h302", service, "user302", "", "", "", "password")
    panel.broker._handles[handle.id] = handle
    return handle


@pytest.mark.parametrize("saved,asked", [
    ("spotify", "spotify.com"),
    ("spotify", "www.spotify.com"),
    ("spotify.com", "spotify"),
    ("www.spotify.com", "spotify"),
    ("netflix", "netflix.com"),
    ("netflix.com", "netflix login"),
])
def test_signin_generic_saved_handle_host_spellings302(
        tmp_path, saved, asked):
    panel, client = _mk(tmp_path)
    _save_handle(panel, saved)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": asked,
                             "approved": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "needs_surface", resp.text


def test_signin_generic_without_saved_handle302(tmp_path):
    panel, client = _mk(tmp_path)
    for service in ("spotify", "spotify.com", "mybank302"):
        resp = client.post("/api/panel/signin", headers=H,
                           json={"service": service,
                                 "approved": True})
        assert resp.status_code == 404, (service, resp.text)
        assert service not in resp.text


@pytest.mark.parametrize("service", [
    "gmail-login.example", "login-gmail.example",
    "gmaillogin.example", "gmail.verify.example",
    "secure-gmail.example", "gmail-secure-login",
    "insta-verify", "instagram-verify.example",
    "whatsapp-verify.example", "github-login.example",
    "chatgpt-login.example", "g00gle", "gma1l",
    "whatsap", "githb", "chatgtp", "spotfy", "netflx",
    "gmail password 3021", "insta otp 3021",
    "github token abc302", "unknown302",
])
def test_signin_lookalike_refused_no_echo302(tmp_path, service):
    panel, client = _mk(tmp_path)
    # Even with a saved generic handle, a lookalike of a
    # known service is not that service.
    _save_handle(panel, "spotify")
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": service,
                             "approved": True})
    assert resp.status_code in (404, 422), resp.text
    assert service not in resp.text
    assert "3021" not in resp.text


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


def test_orb_truth302():
    assert _agg(paused=True,
                tasks={"a": NS(status="running")}) == "paused"
    assert _agg(kill=True, paused=True) == "killed"
    assert _agg(tasks={"a": NS(status="blocked")}) == "waiting"
    assert _agg(tasks={"a": NS(status="cancelling")}) == "acting"
    assert _agg(tasks={"a": NS(status="done"),
                       "b": NS(status="queued")}) == "thinking"
    assert _agg(tasks={"a": NS(status="error")}) == "idle"
    assert _agg(bg=NS(status=lambda: {"busy": True})) == \
        "background_busy"
    assert _agg(bg=NS(status=lambda: {"busy": "yes"})) == \
        "unknown"
    assert _agg(snap="bogus302") == "unknown"


# -- backup exclusions / restore partial --------------------------

@pytest.mark.parametrize("name", [
    "mfa.json", "authenticator.json", "chrome/Web Data",
    "firefox/cert9.db", "profile/places.sqlite",
    "history.db", "localstorage.json", "indexeddb/x302",
    "cache/x302.bin", "gpu-cache/x302", "code-cache/x302",
    "crashpad/x302.dmp", "x302.dmp", "x302.mdmp",
    "core.dump", "heapdump.hprof", "memory.dump",
    "ntuser.dat", "usrclass.dat", "registry.hiv",
    "system.hiv", "x302.pol", "x302.admx", "x302.adml",
    "x302.cat", "x302.cer", "x302.crt", "x302.der",
    "x302.1pux", "x302.kdb", "x302.pid", "x302.sock",
    "x302.fifo", "x302.pipe", "journal.log",
    "x302.journal", "x302.trace", "x302.etl", "x302.evtx",
    "thumbcache.db", "iconcache.db", "fontcache.dat",
    "thumbs.db", ".DS_Store", "desktop.ini",
    "ehthumbs.db", "x/cache/x302", "x/indexeddb/y302",
])
def test_member_exclusion302(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes302.txt", "photo302.jpg", "readme302.md",
    "data302.json", "calendar302.ics", "config-notes.txt",
    "runtime-notes.txt", "cache-notes.txt",
    "history-notes.txt", "dump-notes.txt",
    "cert-notes.txt", "lock-notes.txt",
])
def test_member_exclusion_neighbours302(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


def test_restore_partial_refused_no_partial302(tmp_path):
    from friday.hardening.core import (
        backup_profile, restore_profile)
    from friday.profile import Profile
    from friday.profile.store import dumps_toml
    folder = tmp_path / "src302"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        dumps_toml(Profile(user_name="T").to_dict()),
        encoding="utf-8")
    (folder / "notes.txt").write_text("kept302",
                                      encoding="utf-8")
    dest = tmp_path / "backup302.zip"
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
        archive = tmp_path / f"{label}302.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for name, data in plain:
                zf.writestr(name, data)
            zf.writestr(member, b"abc")
            zf.writestr("jarvis-backup-manifest.json",
                        json.dumps(man).encode())
        root = tmp_path / f"root-{label}302"
        with pytest.raises(ValueError):
            restore_profile(archive, root,
                            on_collision="rename")
        assert not root.exists() or \
            list(root.rglob("*")) == [], label

    # Secret/runtime members with a fully consistent
    # manifest still refuse whole, no partial profile.
    attempt("mfa", "mfa.json")
    attempt("dump", "x302.dmp")
    attempt("hive", "ntuser.dat")


# -- kill survives restart, explicit reset; pause durable ---------

def test_kill_pause_durability302(tmp_path):
    panel, client = _mk(tmp_path)
    _cmd(client, "jarvis pause karo")
    assert panel.paused is True
    panel2, client2 = _mk(tmp_path)
    assert panel2.paused is True
    _cmd(client2, "jarvis resume karo")
    assert panel2.paused is False
    client2.post("/api/panel/daemon/kill", headers=H)
    panel3, client3 = _mk(tmp_path)
    assert panel3.kill.tripped is True
    # Resume alone never clears a tripped kill.
    body = _cmd(client3, "jarvis resume karo")
    assert panel3.kill.tripped is True, body
    # Explicit reset is confirm-gated, then durable.
    body = _cmd(client3, "jarvis reset kill switch")
    assert "Confirm" in body["answer"], body
    assert panel3.kill.tripped is True
    _cmd(client3, "haan")
    assert panel3.kill.tripped is False
    panel4, _client4 = _mk(tmp_path)
    assert panel4.kill.tripped is False
    assert panel4.paused is False


# -- script-preview digest: memory-only, binding exact ------------

def _script_approval(panel, client, body="print('v1-302')\n"):
    script = Path(panel.terminal.root) / "job302.py"
    script.write_text(body, encoding="utf-8")
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job302.py"})
    assert resp.status_code == 200, resp.text
    aid = resp.json()["result"]["approval_id"]
    assert aid, resp.text
    return script, aid


def test_script_preview_reload_repreview302(tmp_path):
    panel, client = _mk(tmp_path)
    script, aid1 = _script_approval(panel, client)
    shown1 = panel.approvals[aid1].detail
    assert "v1-302" in shown1
    # Reload: digest is memory-only, gone in the new panel.
    panel2, client2 = _mk(tmp_path)
    assert not getattr(panel2, "_terminal_preview_digests", {})
    script.write_text("print('v2-302')\n", encoding="utf-8")
    # Re-preview shows the new exact detail under a new id.
    _script, aid2 = _script_approval(
        panel2, client2, body="print('v2-302')\n")
    assert aid2 != aid1
    assert "v2-302" in panel2.approvals[aid2].detail
    # The old approval stays bound to its shown v1 detail:
    # deciding it must not run the swapped v2 script.
    resp = client2.post(f"/api/panel/approvals/{aid1}/decide",
                        headers=H, json={"decision": "once"})
    assert resp.status_code in (200, 409), resp.text
    if resp.status_code == 200:
        result = resp.json()["terminal_result"]
        assert result["ok"] is False, result
        assert "v2-302" not in result.get("stdout", ""), result
    # The re-previewed approval runs exactly what it showed.
    resp = client2.post(f"/api/panel/approvals/{aid2}/decide",
                        headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is True, result
    assert "v2-302" in result["stdout"], result


def test_script_preview_always_then_swap_repreviews302(tmp_path):
    panel, client = _mk(tmp_path)
    script, aid = _script_approval(panel, client)
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "always"})
    assert resp.status_code == 200, resp.text
    script.write_text("print('v2-302')\n", encoding="utf-8")
    # The standing rule was bound to the shown v1 detail;
    # a swapped script re-previews instead of auto-running.
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job302.py"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["result"]
    assert result["ok"] is False, result
    assert result["approval_id"], result
    assert "v2-302" in resp.json()["approval"]["detail"]


def test_script_preview_tampered_detail_refused302(tmp_path):
    panel, client = _mk(tmp_path)
    _script, aid = _script_approval(panel, client)
    panel.approvals[aid].detail = (
        "python job302.py\nScript preview (x, sha256 0000):\n"
        "print('other302')\n")
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 409, resp.text
