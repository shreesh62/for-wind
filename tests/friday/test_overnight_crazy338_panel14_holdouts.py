"""Overnight crazy338 holdouts: panel/orb round14.

Unseen shapes probed at base 924f18ab, beyond crazy320:
thoda-ruk-ja/ruk-ja-zara/thambun-ghe/vishram/visava/
pause-kar-thoda/hold-kar-zara/thambna-zara/ek-minit/
do-minute-ruk/kuch-samay/jara-vel-thamb/bas-thamb-ruk/
sit-tight/wait-up/pause-a-bit/breather/araam-ghe/
thoda-sa-ruk/pal-bhar and Devanagari vishram/visava
pause forms, punha-kaam-suru/badhte-raho/chalu-kar-
parat/kaam-continue-thev/pause-kadh/thambavlela-kaam/
kaamala-lag resume forms and kaam-kuthe-aala/kiti-zala-
kaam/kaam-kasa-ahe/sab-thik/kaam-sampala/jhala-ka/
ho-gaya/done-jhala/progress-kiti/pragati-sang/kahan-
pahuncha/kitna-baki status forms queued, clarified or
went to a model instead of acting; pudhchya-aathavdyat/
aaj-sandhyakali/don-tasanni deferred frames queued
work; "jarvis router/modem/charger/headphone/webcam/
touchpad/gpu/ssd/hard-disk/pendrive/ethernet/sim/gps
status" answered the JARVIS orb instead of the named
lane, while audio/wifi-signal/location/update/signal/
internet/proxy/timezone/screen status is settings state
(exact page read like battery/wifi, never a lane ack
and never the orb) and those read-only reads were held
behind pause / 409 behind kill instead of staying
responsive; a pause-first compound with thoda-ruk-ja/
visava/sit-tight/pause-a-bit queued the whole sentence
instead of holding the media sibling named and
unqueued; task double-submits with aud/cad/chf/aed/sgd
currency codes, quid/bucks, mile/lb/oz/gallon/acre/mph,
thirds/eighths fraction words, a-dozen/dozen-dozen and
century/millennium duplicated; placeholder spellings
past crazy320 (robert/james/john/mary and other common
names, tennis/golf/kabaddi, pune/nashik/chennai and
other places, tiger/panda, purple/orange, pizza/coffee
numbered weak passwords, not-available/unavailable/
to-be-decided and obscured/withheld/suppressed
redaction words) counted as real keys; a generic saved
login handle saved as "spotify" was not found for
"spotify.co.uk"/"play.spotify.com"/"login.spotify.com"
(and mybank/netflix/amazon host spellings) while
lookalikes must stay refused without echo; orb task
rows in waiting_for_user/needs_input/awaiting_approval/
in_progress/processing/scheduled/cancelled/completed/
held vocabulary read unknown; backup members missed
local-storage/blob_storage/databases/sync-data/
webstorage/gpucache/shadercache/.history/OS trash dirs,
dump/core/crash/heapsnapshot suffixes and passkey/
webauthn/bitwarden/keepass/authy/sso/saml/kerberos/
pgpass/curlrc credential stores. "reset karo kill
switch" re-tripped the kill and "killswitch reset kar"
was frozen out instead of confirm-gated reset. Script
preview digest stays bound to the exact shown detail
past the truncated preview tail, deny of one script
leaves a second script's digest, and an args change
re-previews after "always". Fakes only; voice off,
T21 gated.
"""
from __future__ import annotations

import hashlib
import json
import time as _time
import zipfile
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

H = {"X-API-Key": "testkey123"}
SECRET = "sk-338" + "realkey9f8e7d6c5b4a3210fedcba"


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
    "jarvis thoda ruk ja", "jarvis ruk ja zara",
    "jarvis thambun ghe", "jarvis vishram kar",
    "jarvis visava ghe", "jarvis pause kar thoda",
    "jarvis hold kar zara", "jarvis thambna zara",
    "jarvis ek minit thamb", "jarvis do minute ruk",
    "jarvis kuch samay ruko", "जार्विस थोडा विश्राम कर",
    "जार्विस विसावा घे", "jarvis jara vel thamb",
    "jarvis thoda vel thamb", "jarvis bas thamb",
    "jarvis bas ruk", "jarvis sit tight",
    "jarvis wait up", "jarvis pause a bit",
    "jarvis take a breather", "jarvis araam ghe",
    "jarvis thoda sa ruk", "jarvis zara sa thamb",
    "jarvis pal bhar ruk",
    # Neighbours already acting at base.
    "jarvis hold kar", "jarvis rukna zara",
    "jarvis ek minute ruk", "jarvis thamba jara",
    "jarvis wait a bit",
])
def test_pause_softened338(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


@pytest.mark.parametrize("text", [
    "jarvis punha kaam suru", "jarvis badhte raho",
    "jarvis chalu kar parat", "jarvis kaam continue thev",
    "जार्विस पुन्हा काम सुरू कर", "जार्विस काम जारी ठेव",
    "jarvis pause kadh",
    "jarvis thambavlela kaam suru kar",
    "jarvis parat kaamala lag", "jarvis kaamala lag ja",
    # Neighbours already acting at base.
    "jarvis kaam phir shuru kar", "jarvis jaari thev",
    "jarvis pause hatao",
])
def test_resume_softened338(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert "Resumed" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis kaam kuthe aala", "jarvis kiti zala kaam",
    "jarvis kaam kasa ahe", "jarvis sab thik hai kya",
    "jarvis kaam sampala ka", "jarvis jhala ka kaam",
    "jarvis ho gaya kya", "jarvis done jhala ka",
    "जार्विस काम कुठे आला", "जार्विस काम संपलं का",
    "jarvis progress kiti",
    "jarvis kaamachi pragati sang",
    "jarvis kaam kahan pahuncha",
    "jarvis kitna baki hai", "jarvis kiti baaki ahe",
    # Neighbours already acting at base.
    "jarvis kitna hua", "jarvis status sanga",
])
def test_status_softened338(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis pudhchya aathavdyat pause kar",
    "jarvis pudhchya mahinyat resume kar",
    "jarvis aaj sandhyakali pause kar",
    "jarvis sandhyakali thamb",
    "jarvis don tasanni thamb",
    "jarvis teen tasanni resume kar",
    "jarvis don divasanni thamb",
    "jarvis paach minitanni thamb",
    "जार्विस पुढच्या आठवड्यात थांब",
    # Neighbours already inert at base.
    "jarvis mangalvar la pause kar",
    "jarvis monday ko pause karo",
    "jarvis parso pause karo",
])
def test_control_deferred_inert338(tmp_path, text):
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
    ("jarvis router status batao", "router"),
    ("jarvis modem status batao", "modem"),
    ("jarvis charger status batao", "charger"),
    ("jarvis headphone status batao", "headphone"),
    ("jarvis webcam status batao", "webcam"),
    ("jarvis touchpad status batao", "touchpad"),
    ("jarvis gpu status batao", "gpu"),
    ("jarvis ssd status batao", "ssd"),
    ("jarvis hard disk status batao", "hard disk"),
    ("jarvis pendrive status batao", "pendrive"),
    ("jarvis ethernet status batao", "ethernet"),
    ("jarvis sim status batao", "sim"),
    ("jarvis gps status batao", "gps"),
    # Neighbour already lane-acked at base.
    ("jarvis keyboard status batao", "keyboard"),
])
def test_lane_status_not_jarvis_status338(tmp_path, text, lane):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" not in body["answer"], (text, body)
    assert lane in body["answer"].lower(), (text, body)
    assert panel.paused is False, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text,uri", [
    ("jarvis audio status batao", "ms-settings:sound"),
    ("jarvis wifi signal status batao",
     "ms-settings:network-wifi"),
    ("jarvis signal status batao",
     "ms-settings:network-wifi"),
    ("jarvis location status batao",
     "ms-settings:privacy-location"),
    ("jarvis update status batao",
     "ms-settings:windowsupdate"),
    ("jarvis internet status batao",
     "ms-settings:network-status"),
    ("jarvis proxy status batao",
     "ms-settings:network-proxy"),
    ("jarvis timezone status batao",
     "ms-settings:dateandtime"),
    ("jarvis screen status batao", "ms-settings:display"),
    # Neighbour already exact-page at base.
    ("jarvis battery status batao",
     "ms-settings:batterysaver"),
])
def test_settings_state_status_not_lane_ack338(
        tmp_path, text, uri):
    # Audio/signal/location/update/internet/proxy/
    # timezone/screen status is settings state read on
    # the exact page: never the JARVIS orb, never a lane
    # ack claiming no surface.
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


@pytest.mark.parametrize("mode", ["paused", "killed"])
@pytest.mark.parametrize("text", [
    "jarvis battery status batao",
    "jarvis volume status batao",
    "jarvis wifi status batao",
    "jarvis storage status batao",
    "jarvis audio status batao",
])
def test_settings_read_responsive_frozen338(
        tmp_path, mode, text):
    # Read-only settings-state reads stay responsive
    # behind pause and kill: the frozen gate holds work,
    # never a read; state itself is unchanged.
    panel, client = _mk(tmp_path)
    client.post(f"/api/panel/daemon/{'pause' if mode == 'paused' else 'kill'}",
                headers=H)
    body = _cmd(client, text)
    assert "paused hai" not in body["answer"].lower(), (
        mode, text, body)
    assert "kill switch is tripped" not in \
        body["answer"].lower(), (mode, text, body)
    assert "will not act" not in body["answer"], (
        mode, text, body)
    assert "Orb:" not in body["answer"], (mode, text, body)
    assert panel.paused is (mode == "paused"), (mode, text)
    assert panel.kill.tripped is (mode == "killed"), (
        mode, text)


@pytest.mark.parametrize("text", [
    "jarvis reel ruk ja", "jarvis gaana visava ghe",
    "jarvis podcast sit tight", "jarvis video pause a bit",
])
def test_media_pause_not_jarvis_pause338(tmp_path, text):
    panel, client = _mk(tmp_path)
    _cmd(client, text)
    assert panel.paused is False, text
    assert panel.kill.tripped is False, text


# -- pause-first compound holds media sibling ---------------------

@pytest.mark.parametrize("text,sibling", [
    ("jarvis thoda ruk ja ani gaana vajav", "gaana vajav"),
    ("jarvis visava ghe ani gaana vajav", "gaana vajav"),
    ("जार्विस विसावा घे आणि गाणं वाजव", "gaana"),
    ("jarvis sit tight and play spotify", "play spotify"),
    ("jarvis pause a bit and play spotify", "play spotify"),
    # Neighbour already holding at base.
    ("jarvis hold kar aur music chalao", "music chalao"),
])
def test_pause_first_compound_holds_sibling338(
        tmp_path, text, sibling):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert sibling in body["answer"], (text, body)
    # Held and named, never queued behind the pause.
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


# -- double-submit normalisation ----------------------------------

def test_task_double_submit338(tmp_path):
    panel, client = _mk(tmp_path)
    groups = [
        ("pay338 aud 5", "pay338 5 aud"),
        ("pay339 cad 5", "pay339 5 cad"),
        ("pay340 chf 5", "pay340 5 chf"),
        ("pay341 aed 5", "pay341 5 aed"),
        ("pay342 sgd 5", "pay342 5 sgd"),
        ("pay343 5 quid", "pay343 gbp 5"),
        ("pay344 5 bucks", "pay344 usd 5"),
        ("len338 1 mile", "len338 1609.344 m"),
        ("buy338 1 lb", "buy338 453.592 g"),
        ("buy339 16 oz", "buy339 1 lb"),
        ("buy340 1 gallon", "buy340 3785.411784 ml"),
        ("land338 1 acre", "land338 4046.8564224 sqm"),
        ("buy341 two thirds kg", "buy341 2/3 kg"),
        ("buy342 one third kg", "buy342 1/3 kg"),
        ("buy343 five eighths kg", "buy343 625 g"),
        ("buy344 a dozen eggs", "buy344 12 eggs"),
        ("buy345 1 dozen dozen", "buy345 144"),
        ("timer338 1 century", "timer338 100 years"),
        ("timer339 1 millennium", "timer339 1000 years"),
        ("speed338 60 mph", "speed338 96.56064 kmh"),
        # Neighbour already equivalent at base.
        ("buy346 two dozen", "buy346 24"),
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
        "text": "pay338 aud 5"}).json()["task"]["id"]
    for text in ("pay338 cad 5", "pay338 usd 5",
                 "pay338 aud 6", "len338 1 km",
                 "buy338 1 kg", "buy344 13 eggs",
                 "timer338 1 decade", "speed338 60 kmh"):
        other = client.post("/api/panel/tasks", headers=H,
                            json={"text": text}
                            ).json()["task"]["id"]
        assert other != base, text


# -- placeholder markers ------------------------------------------

@pytest.mark.parametrize("value", [
    "robert123", "james123", "john123", "mary123",
    "tennis123", "golf123", "kabaddi123", "pune123",
    "nashik123", "chennai123", "kolkata123",
    "bangalore1", "kerala123", "tiger123", "panda123",
    "purple123", "orange123", "pizza123", "coffee123",
    "chocolate1", "not-available", "unavailable",
    "to-be-decided", "[unavailable]", "obscured",
    "withheld", "suppressed", "blacked-out",
])
def test_placeholder_key_more338(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True, value


@pytest.mark.parametrize("value", [
    "[obscured]", "obscured123", "withheld",
    "suppressed123", "[withheld]", "blacked-out",
])
def test_redacted_marker_more338(value):
    from friday.placeholder_keys import is_redacted_marker
    assert is_redacted_marker(value) is True, value


@pytest.mark.parametrize("value", [
    SECRET, "robert-338-real", "tiger-notes-338",
    "coffee-house-338", "purple-338-real",
    "correct horse battery staple",
])
def test_placeholder_key_neighbours338(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False, value


def test_settings_placeholder338_keep_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("robert123", "tiger123", "unavailable",
                  "obscured"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET


@pytest.mark.parametrize("field,value", [
    ("user_name", "robert123"),
    ("assistant_name", "unavailable"),
    ("wake_phrase", "tiger123"),
])
def test_profile_placeholder_identity338(tmp_path, field, value):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: value})
    assert resp.status_code == 422, (field, value, resp.text)


# -- sign-in: generic needs saved handle, lookalike refused -------

def _save_handle(panel, service, hid="h338"):
    from friday.profile.credentials import CredentialHandle
    handle = CredentialHandle(
        hid, service, "user338", "", "", "", "password")
    panel.broker._handles[handle.id] = handle
    return handle


@pytest.mark.parametrize("saved,asked", [
    ("spotify", "spotify.co.uk"),
    ("spotify", "play.spotify.com"),
    ("spotify", "login.spotify.com"),
    ("spotify.co.uk", "spotify"),
    ("mybank338", "login.mybank338.com"),
    ("mybank338", "mybank338.co.uk"),
    ("netflix", "netflix.org"),
    ("amazon", "amazon.de"),
    ("spotify", "spotify.app"),
    # Neighbour already resolving at base.
    ("youtube", "music.youtube.com"),
])
def test_signin_generic_saved_handle_host_spellings338(
        tmp_path, saved, asked):
    panel, client = _mk(tmp_path)
    _save_handle(panel, saved)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": asked,
                             "approved": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "needs_surface", resp.text


def test_signin_generic_without_saved_handle338(tmp_path):
    panel, client = _mk(tmp_path)
    for service in ("spotify.co.uk", "play.spotify.com",
                    "mybank338"):
        resp = client.post("/api/panel/signin", headers=H,
                           json={"service": service,
                                 "approved": True})
        assert resp.status_code == 404, (service, resp.text)
        assert service not in resp.text


@pytest.mark.parametrize("service", [
    "login-spotify.com", "spotify-login.co.uk",
    "play-spotify.example", "spotify.co.uk.evil.example",
    "mybank338-login.example", "secure-mybank338.example",
    "login.mybank338.evil.example", "spotify password 3381",
    "unknown338",
])
def test_signin_lookalike_refused_no_echo338(tmp_path, service):
    panel, client = _mk(tmp_path)
    # Even with saved generic handles, a lookalike of a
    # known service is not that service.
    _save_handle(panel, "spotify")
    _save_handle(panel, "mybank338", hid="h338b")
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": service,
                             "approved": True})
    assert resp.status_code in (404, 422), resp.text
    assert service not in resp.text
    assert "3381" not in resp.text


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


def test_orb_truth338():
    # Task rows in the wider progress vocabulary are the
    # same truths, never unknown: waiting-on-user rows
    # wait, in-progress rows act, scheduled rows think,
    # cancelled/completed rows are terminal idle, held
    # rows are paused.
    for status in ("waiting_for_user", "needs_input",
                   "awaiting_approval", "awaiting_user"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "waiting", status
    for status in ("in_progress", "processing",
                   "executing", "starting", "stopping"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "acting", status
    for status in ("scheduled", "deferred", "ready"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "thinking", status
    for status in ("cancelled", "canceled", "completed",
                   "succeeded", "timeout", "timed_out",
                   "expired"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "idle", status
    for status in ("held", "suspended"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "paused", status
    _now = _time.time()
    for status in ("waiting", "awaiting", "needs_input",
                   "pending_approval"):
        assert _agg(approvals={"a": NS(
            status=status, created_at=_now - 60,
            expires_at=_now + 3600)}) == "waiting", status
    # Neighbours already true at base.
    assert _agg(tasks={"a": NS(status="failed")}) == "idle"
    assert _agg(tasks={"a": NS(status="waiting")}) == "waiting"
    assert _agg(kill=True,
                tasks={"a": NS(status="in_progress")}) == "killed"


# -- backup exclusions / restore partial --------------------------

@pytest.mark.parametrize("name", [
    "local storage/x338", "blob_storage/x338",
    "databases/x338", "sync data/x338", "webstorage/x338",
    "gpucache/x338", "shadercache/x338",
    "component_crx_cache/x338", ".history/x338",
    ".spotlight-v100/x338", ".trashes/x338",
    "system volume information/x338",
    "$recycle.bin/x338", "x338.dump", "x338.core",
    "x338.crash", "x338.heapsnapshot", "passkey.json",
    "webauthn.json", "bitwarden-export.json",
    "keepass-export.csv", "authy-backup.json",
    "sso-config.json", "saml-assertions.xml",
    "kerberos-tickets", "krb5cc_1000", ".k5login",
    ".pgpass", ".my.cnf", ".curlrc", ".dockercfg",
    ".s3cfg",
])
def test_member_exclusion338(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes338.txt", "photo338.jpg", "kerala-trip.txt",
    "bitcoin-notes.txt", "storage-notes.txt",
    "trash-notes.txt", "assortment-notes.txt",
    "history-notes338.txt",
])
def test_member_exclusion_neighbours338(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


def test_restore_partial_refused_no_partial338(tmp_path):
    from friday.hardening.core import (
        backup_profile, restore_profile)
    from friday.profile import Profile
    from friday.profile.store import dumps_toml
    folder = tmp_path / "src338"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        dumps_toml(Profile(user_name="T").to_dict()),
        encoding="utf-8")
    (folder / "notes.txt").write_text("kept338",
                                      encoding="utf-8")
    dest = tmp_path / "backup338.zip"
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
        archive = tmp_path / f"{label}338.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for name, data in plain:
                zf.writestr(name, data)
            zf.writestr(member, b"abc")
            zf.writestr("jarvis-backup-manifest.json",
                        json.dumps(man).encode())
        root = tmp_path / f"root-{label}338"
        with pytest.raises(ValueError):
            restore_profile(archive, root,
                            on_collision="rename")
        assert not root.exists() or \
            list(root.rglob("*")) == [], label

    # Credential/runtime members with a fully consistent
    # manifest still refuse whole, no partial profile.
    attempt("passkey", "passkey.json")
    attempt("localstorage", "local storage/x338")
    attempt("dump", "x338.dump")


# -- kill reset explicit confirm; pause durable -------------------

@pytest.mark.parametrize("reset_text", [
    "jarvis reset karo kill switch",
    "jarvis reset kar kill switch",
    "jarvis killswitch reset kar",
    "jarvis killswitch reset karo",
    # Neighbour already confirm-gated at base.
    "jarvis kill reset kara",
])
def test_kill_reset_confirm_preserves_pause338(
        tmp_path, reset_text):
    panel, client = _mk(tmp_path)
    _cmd(client, "jarvis pause karo")
    assert panel.paused is True
    client.post("/api/panel/daemon/kill", headers=H)
    assert panel.kill.tripped is True
    # Explicit reset is confirm-gated and never re-trips:
    # nahi cancels and a later haan has nothing pending.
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
    _cmd(client, "ho")
    assert panel.kill.tripped is False
    assert panel.paused is True
    panel2, _client2 = _mk(tmp_path)
    assert panel2.kill.tripped is False
    assert panel2.paused is True


# -- script-preview digest: exact detail binding ------------------

def _script_approval(panel, client, name="job338.py",
                     body="print('v1-338')\n"):
    script = Path(panel.terminal.root) / name
    script.write_text(body, encoding="utf-8")
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": f"python {name}"})
    assert resp.status_code == 200, resp.text
    aid = resp.json()["result"]["approval_id"]
    assert aid, resp.text
    return script, aid


def test_script_preview_tail_swap_refused338(tmp_path):
    panel, client = _mk(tmp_path)
    body = ("print('head338')\n" + "# pad338\n" * 200
            + "print('tail-v1-338')\n")
    script, aid = _script_approval(panel, client, body=body)
    # The card preview truncates before the tail; the
    # digest still binds the whole exact script, so a
    # tail-only swap refuses instead of running unseen.
    assert "tail-v1-338" not in panel.approvals[aid].detail
    script.write_text(body.replace("tail-v1", "tail-v2"),
                      encoding="utf-8")
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is False, result
    assert "tail-v2-338" not in result.get("stdout", ""), result


def test_script_preview_deny_isolated338(tmp_path):
    panel, client = _mk(tmp_path)
    _a, aid_a = _script_approval(
        panel, client, name="a338.py",
        body="print('a338')\n")
    _b, aid_b = _script_approval(
        panel, client, name="b338.py",
        body="print('b338')\n")
    assert len(getattr(panel, "_terminal_preview_digests",
                       {})) == 2
    resp = client.post(f"/api/panel/approvals/{aid_a}/decide",
                       headers=H, json={"decision": "deny"})
    assert resp.status_code == 200, resp.text
    # Denying one script leaves the other's digest bound.
    assert list(getattr(panel, "_terminal_preview_digests",
                        {}).keys()) == [aid_b]
    resp = client.post(f"/api/panel/approvals/{aid_b}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is True, result
    assert "b338" in result["stdout"], result


def test_script_preview_args_change_repreviews338(tmp_path):
    panel, client = _mk(tmp_path)
    script = Path(panel.terminal.root) / "job338.py"
    script.write_text(
        "import sys; print('args338', sys.argv[1:])\n",
        encoding="utf-8")
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job338.py one"})
    aid = resp.json()["result"]["approval_id"]
    assert aid, resp.text
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "always"})
    assert resp.status_code == 200, resp.text
    # A standing rule for one exact command never covers
    # the same script with different args.
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": "python job338.py two"})
    result = resp.json()["result"]
    assert result["ok"] is False, result
    assert result["approval_id"], result
    assert result["approval_id"] != aid, result
