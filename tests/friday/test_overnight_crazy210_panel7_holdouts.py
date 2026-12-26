"""Overnight crazy210 holdouts: panel/orb round7.

Deeper shapes probed at base 71171bf6, beyond crazy192:
object-marked and Devanagari panel control commands
("jarvis ko pause karo", "jarvis la thambav", the same
words in Devanagari) queued as operator work, clarified
or hit a media approval instead of pausing/resuming/
killing; control+status and control+control compounds
dropped one clause; conditional/past control mentions
queued tasks; task/approval/queue double-submits with
whitespace/case/amount-format variants created duplicate
live work and a whitespace memory duplicate reported a
fresh brain fact; numbered/wrapped placeholder and
redacted-marker spellings past crazy192 counted as real
keys or clobbered stored secrets; sign-in accepted an
unknown or secret-shaped service and echoed it; orb
"unknown" outranked a known running lane and an expired
approval left foreground_state waiting; progress cancel
resurrected unknown/cancelled cards to cancelling;
backup members missed macro documents, package/source
script suffixes and editor/CI config paths; concurrent
settings saves from two panel instances lost every key
on reload and concurrent identical restores planted
duplicate profiles; a redacted-marker profile name was
accepted as an identity. Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import threading
import time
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


def _cmd(client, text):
    resp = client.post("/api/panel/command", headers=H,
                       json={"text": text})
    assert resp.status_code == 200, resp.text
    return resp.json()


# -- panel control commands EN/HI/MR/Devanagari -------------------

@pytest.mark.parametrize("text", [
    "jarvis ko pause karo", "jarvis pause kar do",
    "jarvis ko roko", "sab kaam roko jarvis",
    "jarvis la thambav", "sagle kaam thambav",
    "jarvis ko band kar do", "sagli kame thambav",
    "जॉर्विस थांबव", "जॉर्विसला थांबव", "सगळी कामं थांबव",
    "जार्विस को रोको", "जार्विस रुको", "सब काम रोको",
    "पॉज करो जार्विस", "जॉर्विस पॉज कर",
    "जार्विस बंद करो", "जॉर्विस बंद कर",
])
def test_pause_commands_all_scripts(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "jarvis resume karo", "jarvis ko resume karo",
    "jarvis phir se shuru karo",
    "kaam phir shuru karo jarvis",
    "jarvis punha suru kar", "punha chalu kar",
    "जॉर्विस पुन्हा सुरू कर", "जॉर्विस चालू कर",
    "जार्विस फिर से शुरू करो", "जार्विस चालू करो",
    "रिज्यूम करो जार्विस", "जॉर्विस रिज्यूम कर",
])
def test_resume_commands_all_scripts(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert "Resumed" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "kill switch lagao", "किल स्विच लगाओ",
    "jarvis ko kill karo", "जॉर्विसला किल कर",
])
def test_kill_commands_all_scripts(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.kill.tripped is True, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "kill switch reset karo", "किल स्विच रीसेट करो",
])
def test_kill_reset_commands_all_scripts(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/kill", headers=H)
    assert panel.kill.tripped is True
    body = _cmd(client, text)
    # Reset is confirm-gated by design; the command must
    # reach that confirm in every script, then haan resets.
    assert "Confirm" in body["answer"], (text, body)
    _cmd(client, "haan")
    assert panel.kill.tripped is False, text


@pytest.mark.parametrize("text", [
    "status jarvis", "tell me status", "status sang",
    "jarvis status sanga", "स्थिती सांग",
    "जार्विस स्थिति बताओ",
])
def test_status_commands_all_scripts(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "if I say pause jarvis then pause",
    "agar main pause kahu to jarvis pause karna",
    "yesterday I paused jarvis",
    "kal jarvis pause kiya tha",
    "जार्विस को मत रोको", "जॉर्विसला थांबवू नको",
    "jarvis ko pause mat karo",
    "kill switch mat lagao", "किल स्विच मत लगाओ",
    "\"pause jarvis\"", "he said pause jarvis",
    "kya jarvis pause hai", "jarvis pause karu ka",
])
def test_control_mentions_inert_no_task(tmp_path, text):
    panel, client = _mk(tmp_path)
    _cmd(client, text)
    assert panel.paused is False, text
    assert panel.kill.tripped is False, text
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


# -- compound control clauses -------------------------------------

@pytest.mark.parametrize("text", [
    "pause jarvis and tell me status",
    "jarvis pause karo aur status batao",
    "jarvis thambav ani status sang",
    "जॉर्विस थांबव आणि स्थिती सांग",
    "status batao aur jarvis pause karo",
])
def test_compound_pause_and_status_both(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert "Orb:" in body["answer"], (text, body)


def test_compound_pause_then_resume_both_named(tmp_path):
    panel, client = _mk(tmp_path)
    body = _cmd(client, "pause jarvis then resume jarvis")
    assert panel.paused is False, body
    assert "Paused" in body["answer"], body
    assert "Resumed" in body["answer"], body
    body = _cmd(client, "jarvis pause karo phir resume karo")
    assert panel.paused is False, body
    assert "Paused" in body["answer"], body
    assert "Resumed" in body["answer"], body


def test_compound_resume_then_pause_both_named(tmp_path):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    body = _cmd(client, "resume jarvis and pause jarvis")
    assert panel.paused is True, body
    assert "Resumed" in body["answer"], body
    assert "Paused" in body["answer"], body


def test_compound_kill_and_reset_both_named(tmp_path):
    panel, client = _mk(tmp_path)
    body = _cmd(client, "kill jarvis and reset kill switch")
    assert "Kill switch tripped" in body["answer"], body
    assert "reset" in body["answer"].lower(), body
    # Reset clause reached its confirm, not dropped.
    assert panel.kill.tripped is True, body
    _cmd(client, "haan")
    assert panel.kill.tripped is False


@pytest.mark.parametrize("text", [
    "pause jarvis and play music",
    "pause music and pause jarvis",
    "gaana pause karo aur jarvis pause karo",
])
def test_compound_pause_beside_media_not_swallowed(
        tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    # The media clause is named, never silently dropped.
    assert ("music" in body["answer"].lower()
            or "gaana" in body["answer"].lower()
            or panel.tasks or panel.approvals), (text, body)


# -- double-submit normalisation ----------------------------------

def test_task_double_submit_variants_one_task(tmp_path):
    panel, client = _mk(tmp_path)
    ids = set()
    for text in ("open notepad210", "open notepad210",
                 " open  notepad210 ", "Open Notepad210",
                 "open notepad210."):
        resp = client.post("/api/panel/tasks", headers=H,
                           json={"text": text})
        assert resp.status_code == 200, resp.text
        ids.add(resp.json()["task"]["id"])
    assert len(ids) == 1, ids
    assert len(panel.tasks) == 1


def test_approval_double_submit_variants_one_card(tmp_path):
    panel, client = _mk(tmp_path)
    ids = set()
    for body in (
            {"toggle": "shopping_payments",
             "action": "pay 500 to alice210",
             "detail": "alice@example.com", "amount": 500},
            {"toggle": "shopping_payments",
             "action": " pay  500 to alice210 ",
             "detail": "Alice@Example.com", "amount": 500.0},
            {"toggle": "shopping_payments",
             "action": "PAY 500 TO ALICE210",
             "detail": "alice@example.com", "amount": 500},
            {"toggle": "shopping_payments",
             "action": "pay 500.00 to alice210",
             "detail": "alice@example.com", "amount": 500}):
        resp = client.post("/api/panel/approvals", headers=H,
                           json=body)
        assert resp.status_code == 200, resp.text
        ids.add(resp.json()["approval"]["id"])
    assert len(ids) == 1, ids
    assert len(panel.approvals) == 1
    # A genuinely different payment is a different card.
    resp = client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments",
        "action": "pay 700 to alice210",
        "detail": "alice@example.com", "amount": 700})
    assert resp.json()["approval"]["id"] not in ids


def test_queue_double_submit_variants_one(tmp_path):
    panel, client = _mk(tmp_path)
    keys = set()
    for goal in ("queue210 goal", " queue210  goal ",
                 "Queue210 Goal", "queue210 goal."):
        resp = client.post("/api/panel/queue", headers=H,
                           json={"goal": goal})
        assert resp.status_code == 200, resp.text
        keys.add(resp.json()["task"]["idempotency_key"])
    assert len(keys) == 1, keys
    body = client.get("/api/panel/queue", headers=H).json()
    assert body["queue"]["counts"] == {"queued_local": 1}


def test_memory_double_submit_whitespace_duplicate(tmp_path):
    panel, client = _mk(tmp_path)
    first = client.post("/api/panel/memory", headers=H, json={
        "text": "fav colour210 blue"}).json()
    assert first["duplicate"] is False
    for text in ("fav colour210 blue",
                 " fav  colour210 blue ",
                 "Fav Colour210 Blue"):
        body = client.post("/api/panel/memory", headers=H,
                           json={"text": text}).json()
        assert body["duplicate"] is True, (text, body)
        assert body["brain"]["status"] == "duplicate", body
    listed = client.get("/api/panel/memory", headers=H).json()
    assert listed["total"] == 1, listed


def test_restore_concurrent_identical_one_profile(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    backup = client.get("/api/panel/profiles/backup",
                        headers=H).json()
    results = []

    def restore():
        resp = client.post(
            "/api/panel/profiles/restore", headers=H, json={
                "content_base64": backup["content_base64"],
                "on_collision": "rename"})
        results.append((resp.status_code,
                        resp.json().get("folder")))

    threads = [threading.Thread(target=restore)
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(code == 200 for code, _ in results), results
    assert len({folder for _, folder in results}) == 1, results
    profiles = client.get("/api/panel/profiles",
                          headers=H).json()
    assert len(profiles["profiles"]) == 2, profiles
    # A later sequential restore is a deliberate second copy.
    resp = client.post("/api/panel/profiles/restore",
                       headers=H, json={
                           "content_base64":
                               backup["content_base64"],
                           "on_collision": "rename"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["folder"] != results[0][1]


# -- placeholder / redacted marker spellings ----------------------

@pytest.mark.parametrize("value", [
    "github_pat_xxxx", "xai-xxxx", "hf_xxxx", "r8_xxxx",
    "pplx-xxxx", "rk_test_xxxx", "AKIAXXXX", "AIzaSyXXXX",
    "••••••••", "●●●●●●", "***hidden***", "[hidden]",
    "<hidden>", "hidden", "masked", "not-set", "notset",
    "unset", "empty", "blank", "missing", "no-key",
    "nokey", "temp-key", "temporary-key",
    "demokey123", "samplekey123", "examplekey123",
    "defaultkey123", "secret123", "token123",
    "apikey123", "not-a-real-key", "notrealkey",
    "this-is-not-real", "fill-me-in", "coming-soon",
    "tbd123", "none123", "null123", "undefined123",
    "Basic xxxx", "Token xxxx", "my-key-here",
    "sk-tempkey123", "nvapi-yourkeyhere",
])
def test_placeholder_key_more_spellings(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True, value


@pytest.mark.parametrize("value", [
    SECRET, "my-real-panel-key-210", "test-key-123",
    "testkey123",
    "correct horse battery staple", "hidden-valley-210",
    "empty-nest-210", "missing-link-210",
    "ghp_re" + "alkey210abcdefghijklmnopqrstuv",
])
def test_placeholder_key_real_neighbours210(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False, value


@pytest.mark.parametrize("value", [
    "【redacted】", "〈redacted〉", "--redacted--",
    "==redacted==", "~redacted~", "|redacted|",
    "/redacted/", "redacted:", "redacted;", "redacted,",
    "redacted?", "redacted-123", "redacted_123",
    "redacted 123", "[hidden]", "<hidden>", "hidden",
    "masked", "<masked>", "***", "••••", "●●●●",
    "redacted-key", "key-redacted",
])
def test_redacted_marker_more_spellings(value):
    from friday.placeholder_keys import is_redacted_marker
    assert is_redacted_marker(value) is True, value


@pytest.mark.parametrize("value", [
    "chrome", "redacted-notes", "my-redacted-file",
    "unredacted", "hidden-valley", "masked-owl",
])
def test_redacted_marker_neighbours210(value):
    from friday.placeholder_keys import is_redacted_marker
    assert is_redacted_marker(value) is False, value


def test_settings_marker_variants210_keep_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("【redacted】", "--redacted--", "hidden",
                  "[hidden]", "***", "redacted-123"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET


# -- sign-in service identity -------------------------------------

@pytest.mark.parametrize("service", [
    "nope210", SECRET, "https://evil.example",
    "gmail password hunter2",
])
def test_signin_unknown_or_secret_service_refused(
        tmp_path, service):
    panel, client = _mk(tmp_path)
    for resp in (
            client.get("/api/panel/signin/plan", headers=H,
                       params={"service": service}),
            client.post("/api/panel/signin", headers=H,
                        json={"service": service,
                              "approved": True}),
            client.post("/api/panel/signout", headers=H,
                        json={"service": service,
                              "approved": True})):
        assert resp.status_code in (404, 422), resp.text
        assert SECRET not in resp.text
        assert "hunter2" not in resp.text
        assert "evil.example" not in resp.text


def test_signin_known_service_still_needs_surface(tmp_path):
    panel, client = _mk(tmp_path)
    for service in ("gmail", "Gmail", " gmail "):
        resp = client.post("/api/panel/signin", headers=H,
                           json={"service": service,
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


def test_orb_unknown_lane_beside_running_is_acting():
    running = {"a": NS(status="running")}
    assert _agg(snap="unknown", tasks=running) == "acting"
    assert _agg(tasks={"a": NS(status="running"),
                       "b": NS(status="bogus210")}) == "acting"
    assert _agg(approvals={"a": NS(status="bogus210")},
                tasks=running) == "acting"
    # Unknown alone is still unknown, never idle.
    assert _agg(snap="unknown") == "unknown"
    assert _agg(tasks={"b": NS(status="bogus210")}) == "unknown"


def test_expired_approval_foreground_not_waiting(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments",
        "action": "pay 9 to exp210",
        "detail": "e@example.com", "amount": 9})
    aid = resp.json()["approval"]["id"]
    panel.approvals[aid].expires_at = time.time() - 1
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["state"] == "idle", body
    assert body["foreground_state"] == "idle", body
    assert body["daemon"]["pending_approvals"] == 0, body
    assert client.get("/api/panel/approvals",
                      headers=H).json()["total"] == 0


@pytest.mark.parametrize("state", [
    "cancelled", "bogus210", "unknown", "denied"])
def test_progress_cancel_unknown_terminal_refused(
        tmp_path, state):
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("g210")
    panel.progress._tasks[tid].state = state
    resp = client.post(f"/api/panel/progress/{tid}/cancel",
                       headers=H)
    assert resp.status_code == 200, resp.text
    assert resp.json()["cancel_requested"] is False, resp.text
    assert panel.progress.get(tid)["state"] == "unknown" \
        if state in ("cancelled", "bogus210", "unknown") \
        else panel.progress.get(tid)["state"] == state


def test_progress_resume_blocked_waiting_refused(tmp_path):
    panel, client = _mk(tmp_path)
    for state in ("blocked", "waiting_approval", "cancelling"):
        tid = panel.progress.create_task("g210")
        panel.progress._tasks[tid].state = state
        resp = client.post(f"/api/panel/progress/{tid}/resume",
                           headers=H)
        assert resp.json()["resumed"] is False, (state, resp.text)
        assert panel.progress.get(tid)["state"] == state


# -- backup member exclusion --------------------------------------

@pytest.mark.parametrize("name", [
    "evil.docm", "evil.xlsm", "evil.pptm", "evil.dotm",
    "evil.war", "evil.ear", "evil.drv", "evil.xsl",
    "evil.mht", "evil.mhtml", "evil.swf", "evil.xap",
    "evil.crx", "evil.xpi", "evil.vsix", "evil.whl",
    "evil.egg", "evil.gem", "evil.phar", "evil.tcl",
    "evil.lua", "evil.groovy", "evil.scala", "evil.kt",
    "evil.swift", "evil.go", "evil.rs", "evil.c",
    "evil.cpp", "evil.java", "evil.cs", "evil.fsx",
    "evil.ipynb", "evil.jl", "evil.exs", "evil.hs",
    "evil.ml", "evil.clj", "evil.lisp", "evil.el",
    "evil.vim", "evil.au3", "evil.ahk", "evil.nsi",
    "evil.targets", "evil.props", "evil.csproj",
    "evil.sln", "evil.tf", "evil.pyo", "Makefile",
    "Dockerfile", "Jenkinsfile", "makefile",
    ".github/workflows/x.yml", ".vscode/tasks.json",
    ".muse/settings.json", "venv/bin/python",
    ".venv/x", "a/venv/x.txt",
])
def test_member_exclusion_macro_package_source(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes.txt", "data.json", "doc.docx", "sheet.xlsx",
    "deck.pptx", "config.yaml", "config.toml",
    "settings.ini", "archive.zip", "archive.tar.gz",
    "book.epub", "doc.rtf", "doc.odt", "img.png",
    "song.mp3", "makefile-notes.txt",
])
def test_member_exclusion_data_neighbours210(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


# -- concurrent reload: settings merge ----------------------------

def test_concurrent_settings_two_instances_no_loss(tmp_path):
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
            client, "apps.browser", "chrome210")),
        threading.Thread(target=put, args=(
            client2, "apps.media_player", "vlc210")),
        threading.Thread(target=put, args=(
            client, "apps.text_editor", "code210")),
        threading.Thread(target=put, args=(
            client2, "apps.file_manager", "rusty210"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [200, 200, 200, 200], codes
    panel3, _client3 = _mk(tmp_path)
    disk = panel3.store.load("T")
    assert disk.settings.get("apps.browser") == "chrome210"
    assert disk.settings.get("apps.media_player") == "vlc210"
    assert disk.settings.get("apps.text_editor") == "code210"
    assert disk.settings.get(
        "apps.file_manager") == "rusty210"


def test_stale_toggle_save_keeps_other_settings(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    panel2, client2 = _mk(tmp_path)
    client2.put("/api/panel/settings", headers=H, json={
        "settings": {"apps.browser": "chrome210"}})
    # Stale first instance saves an unrelated toggle: the
    # other instance's setting must survive the whole-
    # profile write.
    resp = client.post("/api/panel/toggles/browser",
                       headers=H, json={"level": 1})
    assert resp.status_code == 200, resp.text
    panel3, _client3 = _mk(tmp_path)
    assert panel3.store.load("T").settings.get(
        "apps.browser") == "chrome210"


# -- profile placeholder identity ---------------------------------

@pytest.mark.parametrize("field,value", [
    ("user_name", "(redacted)"), ("user_name", "[hidden]"),
    ("user_name", "change-me"), ("assistant_name", "hidden"),
    ("wake_phrase", "redacted"),
])
def test_profile_placeholder_name_refused(tmp_path, field, value):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: value})
    assert resp.status_code == 422, resp.text
    view = client.get("/api/panel/profile", headers=H).json()
    assert view["user_name"] == "T", view


def test_frontend_control_buttons_single_flight():
    # Pause/resume/kill/restore buttons must not double-fire
    # while a request is in flight (double-submit guard in
    # the panel script, not only the API).
    assert "inFlight" in HTML
    seg = HTML.split("function daemonAction", 1)
    if len(seg) > 1:
        assert "disabled" in seg[1][:2000] or \
            "inFlight" in seg[1][:2000]
