"""Overnight crazy356 holdouts: panel/orb round15.

Unseen shapes probed at base cb5c1796, beyond crazy338:
thamb-thoda-vel/thoda-rukna/pause-le-le/hang-on-a-minute/
ruk-na/break-kar/rest-ghe-kar/thoda-zara-aaram-kar/
pause-ho-ja/wahin-yahin-ruk-thamb/thambun-bas/do-pal-ruk/
kshan-bhar-thamb/ruk-ja-na/thambun-ghe-na/zara-thoda-vel-
thamb-na/araam-kar-thoda/visava-ghe-thoda/saans-dam-ghe
pause forms, pudhe-chal/kaam-restart-continue-kar/aage-
pudhe-karo/thambavlela-chalu-kar/Devanagari pudhe-ja/
pause-hata-de-kadhun-tak/pudhe-ne-kaam/resume-ho-ja/
chalu-ho-ja-parat/parat-suru-ho/badhat-raha/pudhe-badh/
chalu-suru-raha resume forms and kaam-kaisa-chal-raha/
kya-progress/kiti-kaam-rahila/sab-sahi-barabar/thik-ahe-
ka/kaam-complete-finish-jhala/khatam-hua/sampala-sagla/
kahan-tak-pahuncha/pragati-kiti/kaam-kasa-chalala/
sagla-thik/kaam-zala-sagla/kiti-kitni-pragati status
forms queued, clarified or went to a model instead of
acting; raatri/sakali/dupari/pudhchya-somvari/next-monday/
aathavdyanni/mahinyanni/pudhchya-varshi/aaj-ratri/
pudhchya-aathavdyala deferred frames queued work;
"jarvis scanner/earbuds/airpods/smartwatch/tablet/phone/
dock/hub/adapter/inverter/ups/tv/fridge/drone/console/
controller/joystick/stylus/trackpad/projector/headset/
soundbar/woofer/laptop/desktop/gamepad status" answered
the JARVIS orb instead of the named lane, while charge/
disk-space/windows-version/mic/microphone/battery-saver/
memory/processor/ip-mac-address/battery-health/default-
printer-speaker-browser/resolution/refresh-rate/scaling/
sleep/screen-display-resolution/battery-percentage/
volume-brightness-level/storage-free-space status is
settings state (exact page read like battery/wifi, never
a lane ack and never the orb) and those read-only reads
were held behind pause / 409 behind kill instead of
staying responsive; a pause-first compound with rest-ghe/
hang-on-a-minute/thoda-aaram-kar/break-le/ruk-ja-na/
thambun-ghe-na queued the whole sentence instead of
holding the media sibling named and unqueued; task
double-submits with mxn/brl/pkr/bdt/lkr/npr/twd/czk/huf/
ils/qar/kwd/uah/kzt/ngn/kes/egp/isk/ron/sar currency
codes, dirham/rand/baht/ringgit/rupiah/won/yuan/renminbi/
zloty currency names, pint/quart/tablespoon/teaspoon/
stone/furlong/nautical-mile/knots/mm/cl/dl/square-foot-
yard-mile-km units, sevenths/ninths/elevenths/twelfths
fraction words, one-two-and-a-half, a-third/quarter,
a-score/gross/pair, pair-of, a-century, dozen-and-a-half
and half-a-gross duplicated; placeholder spellings past
crazy338 (sarah/ashley/taylor, badminton/volleyball,
ahmedabad/lucknow/surat/indore/bhopal/patna, rabbit,
green/yellow, samsung/iphone/android/windows/google/
yahoo/hotmail/gmail, january/december numbered weak
passwords, not-known and not-disclosed/undisclosed/
omitted/removed redaction words) counted as real keys;
a generic saved login handle saved as "spotify" was not
found for sso/id/account/signin/oauth/connect/mobile
subdomains or .com.au/.co.nz/.com.br/.co.jp/.com.sg/
.co.za/.com.mx/.ca/.fr/.es/.it/.nl/.ae host spellings
(and accounts/secure-saved handles asked bare) while
lookalikes must stay refused without echo; orb task rows
in awaiting-input/needs-approval/action-required/
working/busy/active/ongoing/preparing/reasoning/
searching/loading/syncing/on-hold/frozen/stopped/
aborted/terminated/finished/complete/success/crashed/
declined/skipped/stale/closed/archived/retry/backoff/
throttled/waiting-for-approval/pending-confirmation/
awaiting-decision vocabulary read unknown; backup
members missed macOS revision/temporary/apdisk/
timemachine, crash-reports/.crashpad/sentry, pytest/
mypy/ruff caches, .nox/.eggs/dist/build/target/.gradle/
.vs/.user/.suo, .ansible/.vagrant, .gcloud/.ftpconfig/
.m2/gradle-local-properties, serviceworker/cache-storage/
code-cache/grshadercache/application-cache/jump-list/
memdump/hs-err/replay suffixes. "reset karo na kill
switch" and kin re-tripped the kill instead of
confirm-gated reset. Script preview digest binds the
local module the previewed script imports: swapping the
helper after preview ran unseen code; CRLF/BOM/deleted
script swaps refuse whole. Fakes only; voice off, T21
gated.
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
SECRET = "sk-356" + "realkey9f8e7d6c5b4a3210fedcba"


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
    "jarvis pause le le", "jarvis hang on a minute",
    "jarvis ruk na", "jarvis break kar",
    "jarvis rest ghe", "jarvis rest kar",
    "jarvis pause ho ja", "jarvis wahin ruk",
    "jarvis thambun bas", "jarvis do pal ruk",
    "jarvis kshan bhar thamb", "jarvis ruk ja na",
    "jarvis thambun ghe na", "jarvis zara vel thamb na",
    # Neighbour already acting at base.
    "jarvis thamb na",
])
def test_pause_softened356(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


@pytest.mark.parametrize("text", [
    "jarvis pudhe chal", "jarvis kaam restart kar",
    "jarvis kaam continue kar", "jarvis aage karo",
    "जार्विस पुढे जा", "jarvis pause hata de",
    "jarvis pause kadhun tak", "jarvis pudhe ne kaam",
    "jarvis resume ho ja", "jarvis chalu ho ja parat",
    "jarvis pudhe badh", "jarvis chalu raha",
    # Neighbour already acting at base.
    "jarvis pudhe ja",
])
def test_resume_softened356(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert "Resumed" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis kaam kaisa chal raha hai",
    "jarvis kya progress hai",
    "jarvis kiti kaam rahila",
    "jarvis kaam rahila kiti",
    "jarvis sab sahi hai kya",
    "jarvis sab barabar ahe ka",
    "jarvis kaam complete jhala ka",
    "jarvis kaam finish jhala ka",
    "jarvis khatam hua kya",
    "jarvis kahan tak pahuncha",
    "jarvis pragati kiti ahe",
    "jarvis kaam kasa chalala ahe",
    "jarvis sagla thik ahe ka",
    "jarvis kaam zala ka sagla",
    "jarvis kiti pragati jhali",
    # Neighbour already acting at base.
    "jarvis progress batao",
])
def test_status_softened356(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis raatri pause kar",
    "jarvis sakali resume kar",
    "jarvis dupari pause kar",
    "jarvis pudhchya somvari pause kar",
    "jarvis next monday pause kar",
    "jarvis ek aathavdyanni pause kar",
    "jarvis mahinyanni resume kar",
    "jarvis pudhchya varshi pause kar",
    "jarvis aaj ratri pause kar",
    # Neighbours already inert at base.
    "जार्विस उद्या सकाळी थांब",
])
def test_control_deferred_inert356(tmp_path, text):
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
    ("jarvis scanner status batao", "scanner"),
    ("jarvis earbuds status batao", "earbuds"),
    ("jarvis airpods status batao", "airpods"),
    ("jarvis smartwatch status batao", "smartwatch"),
    ("jarvis tablet status batao", "tablet"),
    ("jarvis phone status batao", "phone"),
    ("jarvis dock status batao", "dock"),
    ("jarvis inverter status batao", "inverter"),
    ("jarvis drone status batao", "drone"),
    ("jarvis controller status batao", "controller"),
    ("jarvis trackpad status batao", "trackpad"),
    ("jarvis projector status batao", "projector"),
    ("jarvis headset status batao", "headset"),
    ("jarvis gamepad status batao", "gamepad"),
])
def test_lane_status_not_jarvis_status356(tmp_path, text, lane):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" not in body["answer"], (text, body)
    assert lane in body["answer"].lower(), (text, body)
    assert panel.paused is False, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text,uri", [
    ("jarvis charge status batao",
     "ms-settings:batterysaver"),
    ("jarvis disk space status batao",
     "ms-settings:storagesense"),
    ("jarvis windows version status batao",
     "ms-settings:about"),
    ("jarvis mic status batao",
     "ms-settings:privacy-microphone"),
    ("jarvis battery saver status batao",
     "ms-settings:batterysaver"),
    ("jarvis memory status batao", "ms-settings:about"),
    ("jarvis ip address status batao",
     "ms-settings:network-status"),
    ("jarvis battery health status batao",
     "ms-settings:batterysaver"),
    ("jarvis default printer status batao",
     "ms-settings:printers"),
    ("jarvis default browser status batao",
     "ms-settings:defaultapps"),
    ("jarvis resolution status batao",
     "ms-settings:display-advanced"),
    ("jarvis refresh rate status batao",
     "ms-settings:display-advanced"),
    ("jarvis sleep status batao", "ms-settings:powersleep"),
    ("jarvis battery percentage status batao",
     "ms-settings:batterysaver"),
    ("jarvis brightness level status batao",
     "ms-settings:display"),
    ("jarvis free space status batao",
     "ms-settings:storagesense"),
    # Neighbour already exact-page at base.
])
def test_settings_state_status_not_lane_ack356(
        tmp_path, text, uri):
    # Charge/disk-space/version/mic/memory/address/health/
    # default-device/resolution/scaling/sleep/level/space
    # status is settings state read on the exact page:
    # never the JARVIS orb, never a lane ack claiming no
    # surface.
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
    "jarvis charge status batao",
    "jarvis resolution status batao",
    "jarvis mic status batao",
    "jarvis disk space status batao",
    "jarvis battery health status batao",
])
def test_settings_read_responsive_frozen356(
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
    "jarvis gaana rest ghe", "jarvis video hang on a minute",
    "jarvis reel ruk ja na", "jarvis podcast break kar",
])
def test_media_pause_not_jarvis_pause356(tmp_path, text):
    panel, client = _mk(tmp_path)
    _cmd(client, text)
    assert panel.paused is False, text
    assert panel.kill.tripped is False, text


# -- pause-first compound holds media sibling ---------------------

@pytest.mark.parametrize("text,sibling", [
    ("jarvis rest ghe ani gaana vajav", "gaana vajav"),
    ("jarvis hang on a minute and play spotify",
     "play spotify"),
    ("jarvis thoda aaram kar ani gaana vajav", "gaana vajav"),
    ("jarvis break le ani gaana vajav", "gaana vajav"),
    ("jarvis ruk ja na ani gaana vajav", "gaana vajav"),
    ("jarvis thambun ghe na ani gaana vajav", "gaana vajav"),
    # Neighbour already holding at base.
    ("jarvis sit tight and play spotify", "play spotify"),
])
def test_pause_first_compound_holds_sibling356(
        tmp_path, text, sibling):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert sibling in body["answer"], (text, body)
    # Held and named, never queued behind the pause.
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


# -- double-submit normalisation ----------------------------------

def test_task_double_submit356(tmp_path):
    panel, client = _mk(tmp_path)
    groups = [
        ("pay356 mxn 5", "pay356 5 mxn"),
        ("pay357 brl 5", "pay357 5 brl"),
        ("pay358 pkr 5", "pay358 5 pkr"),
        ("pay359 bdt 5", "pay359 5 bdt"),
        ("pay360 lkr 5", "pay360 5 lkr"),
        ("pay361 npr 5", "pay361 5 npr"),
        ("pay362 twd 5", "pay362 5 twd"),
        ("pay363 czk 5", "pay363 5 czk"),
        ("pay364 huf 5", "pay364 5 huf"),
        ("pay365 ils 5", "pay365 5 ils"),
        ("pay366 qar 5", "pay366 5 qar"),
        ("pay367 kwd 5", "pay367 5 kwd"),
        ("pay368 uah 5", "pay368 5 uah"),
        ("pay369 kzt 5", "pay369 5 kzt"),
        ("pay370 ngn 5", "pay370 5 ngn"),
        ("pay371 kes 5", "pay371 5 kes"),
        ("pay372 egp 5", "pay372 5 egp"),
        ("pay373 isk 5", "pay373 5 isk"),
        ("pay374 ron 5", "pay374 5 ron"),
        ("pay375 sar 5", "pay375 5 sar"),
        ("pay376 5 dirham", "pay376 aed 5"),
        ("pay377 5 rand", "pay377 zar 5"),
        ("pay378 5 baht", "pay378 thb 5"),
        ("pay379 5 ringgit", "pay379 myr 5"),
        ("pay380 5 rupiah", "pay380 idr 5"),
        ("pay381 5 won", "pay381 krw 5"),
        ("pay382 5 yuan", "pay382 cny 5"),
        ("pay383 5 renminbi", "pay383 cny 5"),
        ("pay384 5 zloty", "pay384 pln 5"),
        ("buy356 1 pint", "buy356 473.176 ml"),
        ("buy357 1 quart", "buy357 946.353 ml"),
        ("buy358 1 tablespoon", "buy358 14.7868 ml"),
        ("buy359 1 teaspoon", "buy359 4.92892 ml"),
        ("buy360 1 stone", "buy360 6350.29 g"),
        ("buy361 1 furlong", "buy361 201.168 m"),
        ("buy362 1 nautical mile", "buy362 1852 m"),
        ("buy363 10 knots", "buy363 18.52 kmh"),
        ("buy364 10 mm", "buy364 1 cm"),
        ("buy365 1 cl", "buy365 10 ml"),
        ("buy366 1 dl", "buy366 100 ml"),
        ("buy367 1 square foot", "buy367 929.0304 sqcm"),
        ("buy368 1 square yard", "buy368 0.83612736 sqm"),
        ("buy369 1 square mile", "buy369 2589988.110336 sqm"),
        ("buy370 1 square km", "buy370 1000000 sqm"),
        ("buy371 two sevenths kg", "buy371 2/7 kg"),
        ("buy372 one ninth kg", "buy372 1/9 kg"),
        ("buy373 three elevenths kg", "buy373 3/11 kg"),
        ("buy374 five twelfths kg", "buy374 5/12 kg"),
        ("buy375 one and a half kg", "buy375 1500 g"),
        ("buy376 two and a half kg", "buy376 2500 g"),
        ("buy377 a third kg", "buy377 1/3 kg"),
        ("buy378 a quarter kg", "buy378 250 g"),
        ("buy379 a score eggs", "buy379 20 eggs"),
        ("buy380 a gross eggs", "buy380 144 eggs"),
        ("buy381 a pair shoes", "buy381 2 shoes"),
        ("buy382 pair of shoes", "buy382 2 shoes"),
        ("buy383 a century", "buy383 100 years"),
        ("buy384 1 dozen and a half", "buy384 18"),
        ("buy385 half a gross", "buy385 72"),
        # Neighbour already equivalent at base.
        ("buy386 ⅛ kg", "buy386 125 g"),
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
        "text": "pay356 mxn 5"}).json()["task"]["id"]
    for text in ("pay356 brl 5", "pay356 mxn 6",
                 "buy356 1 quart", "buy364 11 mm",
                 "buy379 21 eggs", "buy384 17"):
        other = client.post("/api/panel/tasks", headers=H,
                            json={"text": text}
                            ).json()["task"]["id"]
        assert other != base, text


# -- placeholder markers ------------------------------------------

@pytest.mark.parametrize("value", [
    "green1234", "yellow123", "samsung123", "iphone123",
    "not-known", "not-disclosed", "undisclosed",
    "omitted", "removed",
])
def test_placeholder_key_more356(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True, value


@pytest.mark.parametrize("value", [
    "not-disclosed", "[not-disclosed]", "undisclosed",
    "[undisclosed]", "omitted", "[omitted]",
    "removed", "[removed]", "x-redacted",
])
def test_redacted_marker_more356(value):
    from friday.placeholder_keys import is_redacted_marker
    assert is_redacted_marker(value) is True, value


@pytest.mark.parametrize("value", [
    SECRET, "sarah-356-real", "rabbit-notes-356",
    "google-house-356", "green-356-real",
    "correct horse battery staple",
])
def test_placeholder_key_neighbours356(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False, value


def test_settings_placeholder356_keep_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("sarah123", "google123", "undisclosed",
                  "removed"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET


@pytest.mark.parametrize("field,value", [
    ("user_name", "sarah123"),
    ("assistant_name", "undisclosed"),
    ("wake_phrase", "google123"),
])
def test_profile_placeholder_identity356(tmp_path, field, value):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: value})
    assert resp.status_code == 422, (field, value, resp.text)


# -- sign-in: generic needs saved handle, lookalike refused -------

def _save_handle(panel, service, hid="h356"):
    from friday.profile.credentials import CredentialHandle
    handle = CredentialHandle(
        hid, service, "user356", "", "", "", "password")
    panel.broker._handles[handle.id] = handle
    return handle


@pytest.mark.parametrize("saved,asked", [
    ("spotify", "sso.spotify.com"),
    ("spotify", "account.spotify.com"),
    ("spotify", "signin.spotify.com"),
    ("spotify", "connect.spotify.com"),
    ("spotify", "spotify.com.au"),
    ("spotify", "spotify.co.jp"),
    ("spotify", "spotify.com.sg"),
    ("spotify", "spotify.co.za"),
    ("spotify", "spotify.com.mx"),
    ("spotify", "spotify.ca"),
    ("spotify", "spotify.fr"),
    ("spotify", "spotify.ae"),
    ("accounts.spotify.com", "spotify"),
    ("secure.mybank356.com", "mybank356"),
    ("mybank356", "sso.mybank356.com.au"),
    # Neighbour already resolving at base.
    ("spotify", "login.spotify.com"),
])
def test_signin_generic_saved_handle_host_spellings356(
        tmp_path, saved, asked):
    panel, client = _mk(tmp_path)
    _save_handle(panel, saved)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": asked,
                             "approved": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "needs_surface", resp.text


def test_signin_generic_without_saved_handle356(tmp_path):
    panel, client = _mk(tmp_path)
    for service in ("sso.spotify.com", "spotify.com.au",
                    "mybank356"):
        resp = client.post("/api/panel/signin", headers=H,
                           json={"service": service,
                                 "approved": True})
        assert resp.status_code == 404, (service, resp.text)
        assert service not in resp.text


@pytest.mark.parametrize("service", [
    "sso-spotify.example", "spotify.com.au.evil.example",
    "accounts.spotify.evil.example",
    "spotify.ca.evil.example", "mybank356.com.evil.example",
    "spotifyy.com", "sp0tify.com", "spotify-verify356",
    "spotify password 3561", "unknown356",
])
def test_signin_lookalike_refused_no_echo356(tmp_path, service):
    panel, client = _mk(tmp_path)
    # Even with saved generic handles, a lookalike of a
    # known service is not that service.
    _save_handle(panel, "spotify")
    _save_handle(panel, "mybank356", hid="h356b")
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": service,
                             "approved": True})
    assert resp.status_code in (404, 422), resp.text
    assert service not in resp.text
    assert "3561" not in resp.text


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


def test_orb_truth356():
    # Task rows in the wider progress vocabulary are the
    # same truths, never unknown: awaiting-input rows
    # wait, working rows act, enqueued rows think,
    # finished/stopped rows are terminal idle, on-hold
    # rows are paused.
    for status in ("awaiting_input", "awaiting_user_input",
                   "blocked_on_user", "needs_approval",
                   "needs_confirmation", "confirm_pending",
                   "user_action_required", "action_required",
                   "input_required", "approval_required",
                   "permission_required",
                   "waiting_for_approval",
                   "waiting_for_input",
                   "waiting_for_confirmation",
                   "pending_confirmation", "pending_input",
                   "pending_user", "awaiting_decision",
                   "needs_decision", "decision_pending"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "waiting", status
    for status in ("inflight", "in_flight", "working",
                   "busy", "active", "live", "ongoing",
                   "underway", "dispatching", "launched",
                   "booting", "initializing", "initialising",
                   "preparing", "thinking", "reasoning",
                   "analyzing", "analysing", "researching",
                   "searching", "reading", "writing",
                   "typing", "clicking", "navigating",
                   "loading", "fetching", "downloading",
                   "uploading", "installing", "updating",
                   "syncing", "rendering", "exporting",
                   "importing", "scanning", "printing",
                   "backing_up", "retry", "backoff",
                   "cooldown", "throttled", "rate_limited"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "acting", status
    for status in ("enqueued", "new", "created", "draft",
                   "open"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "thinking", status
    for status in ("stopped", "halted", "aborted",
                   "terminated", "finished", "complete",
                   "success", "successful", "errored",
                   "failure", "crashed", "rejected",
                   "declined", "skipped", "ignored",
                   "stale", "orphaned", "lost", "closed",
                   "archived"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "idle", status
    for status in ("paused_by_user", "on_hold", "hold",
                   "frozen", "suspended_by_user"):
        assert _agg(tasks={"a": NS(status=status)}) == \
            "paused", status
    _now = _time.time()
    for status in ("awaiting_decision", "needs_decision",
                   "decision_pending", "confirm_pending",
                   "pending_confirmation", "action_required",
                   "user_action_required", "blocked",
                   "open", "new", "created", "requested",
                   "submitted", "escalated"):
        assert _agg(approvals={"a": NS(
            status=status, created_at=_now - 60,
            expires_at=_now + 3600)}) == "waiting", status
    # Neighbours already true at base.
    assert _agg(tasks={"a": NS(status="queued")}) == "thinking"
    assert _agg(tasks={"a": NS(status="blocked")}) == "waiting"
    assert _agg(kill=True,
                tasks={"a": NS(status="working")}) == "killed"


# -- backup exclusions / restore partial --------------------------

@pytest.mark.parametrize("name", [
    ".documentrevisions-v100/x356",
    ".com.apple.timemachine.donotpresent",
    "crash-reports/x356", ".crashpad/x356",
    ".pytest_cache/x356", ".mypy_cache/x356",
    "dist/x356", "build/x356", "target/x356",
    ".ansible/x356", ".vagrant/x356", ".gcloud/x356",
    ".ftpconfig", ".m2/settings.xml",
    "gradle.properties", "local.properties",
    "serviceworker/x356", "cache-storage/x356",
    "code cache/x356", "grshadercache/x356",
    "application cache/x356", "jump list/x356",
    "x356.prof", "x356.heapprofile", "x356.memdump",
    "hs_err_pid356.log", "replay_pid356.log",
])
def test_member_exclusion356(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes356.txt", "photo356.jpg", "build-notes.txt",
    "target-notes.txt", "dist-notes.txt",
    "cache-notes356.txt", "sentry-notes.txt",
    "gradle-notes.txt",
])
def test_member_exclusion_neighbours356(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


def test_restore_partial_refused_no_partial356(tmp_path):
    from friday.hardening.core import (
        backup_profile, restore_profile)
    from friday.profile import Profile
    from friday.profile.store import dumps_toml
    folder = tmp_path / "src356"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        dumps_toml(Profile(user_name="T").to_dict()),
        encoding="utf-8")
    (folder / "notes.txt").write_text("kept356",
                                      encoding="utf-8")
    dest = tmp_path / "backup356.zip"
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
        archive = tmp_path / f"{label}356.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for name, data in plain:
                zf.writestr(name, data)
            zf.writestr(member, b"abc")
            zf.writestr("jarvis-backup-manifest.json",
                        json.dumps(man).encode())
        root = tmp_path / f"root-{label}356"
        with pytest.raises(ValueError):
            restore_profile(archive, root,
                            on_collision="rename")
        assert not root.exists() or \
            list(root.rglob("*")) == [], label

    # Runtime/credential members with a fully consistent
    # manifest still refuse whole, no partial profile.
    attempt("gcloud", ".gcloud/x356")
    attempt("pytestcache", ".pytest_cache/x356")
    attempt("gradleprops", "gradle.properties")


# -- kill reset explicit confirm; pause durable -------------------

@pytest.mark.parametrize("reset_text", [
    "jarvis reset karo na kill switch",
    "jarvis kill switch reset kar na",
    "jarvis reset kar na kill switch",
    "jarvis killswitch reset kar na",
    "jarvis kill-switch reset karo",
    "jarvis reset kill-switch",
    # Neighbour already confirm-gated at base.
    "jarvis killswitch reset kar",
])
def test_kill_reset_confirm_preserves_pause356(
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

def _script_approval(panel, client, name="job356.py",
                     body="print('v1-356')\n"):
    script = Path(panel.terminal.root) / name
    # Exact bytes: text mode on Windows writes CRLF, which
    # would make the CRLF swap below a no-op identical file.
    script.write_bytes(body.encode("utf-8"))
    resp = client.post("/api/panel/terminal", headers=H,
                       json={"command": f"python {name}"})
    assert resp.status_code == 200, resp.text
    aid = resp.json()["result"]["approval_id"]
    assert aid, resp.text
    return script, aid


def test_script_preview_imported_helper_swap_refused356(
        tmp_path):
    panel, client = _mk(tmp_path)
    root = Path(panel.terminal.root)
    (root / "helper356.py").write_text(
        "VALUE = 'helper-v1-356'\n", encoding="utf-8")
    _script, aid = _script_approval(
        panel, client,
        body="from helper356 import VALUE\nprint(VALUE)\n")
    # The previewed script imports a local helper; that
    # helper is code that will run, so swapping it after
    # preview refuses instead of running unseen code.
    (root / "helper356.py").write_text(
        "VALUE = 'helper-v2-356'\n", encoding="utf-8")
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is False, result
    assert "helper-v2-356" not in result.get("stdout", ""), \
        result


def test_script_preview_imported_helper_unchanged_runs356(
        tmp_path):
    panel, client = _mk(tmp_path)
    root = Path(panel.terminal.root)
    (root / "helper356.py").write_text(
        "VALUE = 'helper-v1-356'\n", encoding="utf-8")
    _script, aid = _script_approval(
        panel, client,
        body="from helper356 import VALUE\nprint(VALUE)\n")
    resp = client.post(f"/api/panel/approvals/{aid}/decide",
                       headers=H, json={"decision": "once"})
    assert resp.status_code == 200, resp.text
    result = resp.json()["terminal_result"]
    assert result["ok"] is True, result
    assert "helper-v1-356" in result["stdout"], result


def test_script_preview_crlf_bom_deleted_swap_refused356(
        tmp_path):
    for label, mutate in (
            ("crlf", lambda p: p.write_bytes(
                b"print('v1-356')\r\n")),
            ("bom", lambda p: p.write_bytes(
                b"\xef\xbb\xbfprint('v1-356')\n")),
            ("deleted", lambda p: p.unlink())):
        panel, client = _mk(tmp_path / label)
        script, aid = _script_approval(panel, client)
        mutate(script)
        resp = client.post(
            f"/api/panel/approvals/{aid}/decide",
            headers=H, json={"decision": "once"})
        assert resp.status_code == 200, (label, resp.text)
        result = resp.json()["terminal_result"]
        assert result["ok"] is False, (label, result)
        assert "v1-356" not in result.get("stdout", ""), \
            (label, result)
