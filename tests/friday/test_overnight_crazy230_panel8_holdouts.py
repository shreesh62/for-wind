"""Overnight crazy230 holdouts: panel/orb round8.

Deeper shapes probed at base 7954523d, beyond crazy210:
polite/softened panel control ("please pause jarvis",
"jarvis zara ruko", "thamb jarvis", Devanagari
krupaya/thoda/thamb) queued or clarified instead of
pausing, resume/status softened forms likewise, and
"emergency band karo" queued; a kill-switch question
("kill switch kab lagana chahiye") tripped the switch
and a deferred pause ("kal jarvis pause karna") queued
as work; task double-submits with currency spellings
(rupee sign / Rs. / rupees / 500/-), zero-width,
fullwidth and trailing ; created duplicate live work;
placeholder spellings past crazy210 (unknown,
not-configured, pending, awaiting-key, put-key-here,
qwerty123, 12345678, repeated/sequential) counted as
real keys and clobbered a stored secret in settings,
and the same words were accepted as profile identity;
sign-in service spellings (chat-gpt, git hub, whats
app, google_mail, Devanagari service names) were
unknown while lookalikes must stay refused; backup
members missed mobile/bytecode/package/shell-rc/
credential-store/model-pickle shapes; an unknown
progress lane masked queued/paused panel work in the
orb and a corrupt progress vocabulary read idle; a
stale second panel instance saving one profile field
clobbered another instance's assistant/wake/language;
progress double-cancel/resume idempotence.
Fakes only; voice off, T21 gated.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace as NS

import pytest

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


# -- softened panel control EN/HI/MR/Devanagari -------------------

@pytest.mark.parametrize("text", [
    "please pause jarvis", "jarvis please pause",
    "pause karo jarvis please", "jarvis zara ruko",
    "thamb jarvis", "jarvis thamb", "jarvis thamb na",
    "pause kar jarvis", "pause kar na jarvis",
    "jarvis ko thoda roko", "jarvis stop karo",
    "jarvis halt karo", "freeze jarvis",
    "jarvis freeze karo",
    "कृपया जार्विस रोको", "जॉर्विस थोडं थांब",
    "थांब जॉर्विस",
])
def test_pause_softened_all_scripts(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.paused is True, (text, body)
    assert "Paused" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "continue jarvis", "unpause jarvis",
    "jarvis suru kar", "suru kar jarvis",
    "please resume jarvis", "jarvis please resume",
    "जार्विस आगे बढ़ो",
])
def test_resume_softened_all_scripts(tmp_path, text):
    panel, client = _mk(tmp_path)
    client.post("/api/panel/daemon/pause", headers=H)
    assert panel.paused is True
    body = _cmd(client, text)
    assert panel.paused is False, (text, body)
    assert "Resumed" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "emergency band karo", "please kill jarvis",
    "kill switch lagao please",
])
def test_kill_softened(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert panel.kill.tripped is True, (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


def test_band_kar_do_sab_pauses_not_queues(tmp_path):
    panel, client = _mk(tmp_path)
    _cmd(client, "jarvis band kar do sab")
    assert panel.paused is True
    assert panel.tasks == {}, panel.tasks


@pytest.mark.parametrize("text", [
    "jarvis kya kar raha hai", "progress batao jarvis",
    "jarvis progress sang", "कामाची स्थिती सांग",
    "जार्विस क्या कर रहा है", "jarvis kay kartoy",
    "please tell me status",
])
def test_status_softened_all_scripts(tmp_path, text):
    panel, client = _mk(tmp_path)
    body = _cmd(client, text)
    assert "Orb:" in body["answer"], (text, body)
    assert panel.tasks == {}, (text, panel.tasks)


@pytest.mark.parametrize("text", [
    "kill switch kab lagana chahiye",
    "kill switch lagana chahiye kya",
    "kal kill switch lagana",
    "agar kill switch lagaya to kya hoga",
    "kal jarvis pause karna",
    "parso jarvis resume karna",
    "tomorrow pause jarvis",
    "कल जार्विस रोको",
])
def test_control_question_deferred_inert(tmp_path, text):
    panel, client = _mk(tmp_path)
    _cmd(client, text)
    assert panel.paused is False, text
    assert panel.kill.tripped is False, text
    assert panel.tasks == {}, (text, panel.tasks)
    assert panel.approvals == {}, (text, panel.approvals)


@pytest.mark.parametrize("text", [
    "song pause karo", "music band karo",
    "pause the music", "video roko",
])
def test_media_control_never_pauses_jarvis(tmp_path, text):
    panel, client = _mk(tmp_path)
    _cmd(client, text)
    assert panel.paused is False, text
    assert panel.kill.tripped is False, text


def test_compound_please_pause_and_status(tmp_path):
    panel, client = _mk(tmp_path)
    body = _cmd(client, "please pause jarvis and tell me status")
    assert panel.paused is True, body
    assert "Paused" in body["answer"], body
    assert "Orb:" in body["answer"], body
    assert panel.tasks == {}, panel.tasks


def test_compound_triple_pause_status_resume(tmp_path):
    panel, client = _mk(tmp_path)
    body = _cmd(client, "pause jarvis, status batao, resume karo")
    assert panel.paused is False, body
    assert "Paused" in body["answer"], body
    assert "Orb:" in body["answer"], body
    assert "Resumed" in body["answer"], body


# -- double-submit currency / unicode normalisation ---------------

def test_task_double_submit_currency_unicode_one(tmp_path):
    panel, client = _mk(tmp_path)
    ids = set()
    for text in ("pay ₹500 to x230", "pay 500 to x230",
                 "pay Rs.500 to x230",
                 "pay 500 rupees to x230",
                 "pay 500/- to x230",
                 "pay INR 500 to x230"):
        resp = client.post("/api/panel/tasks", headers=H,
                           json={"text": text})
        assert resp.status_code == 200, resp.text
        ids.add(resp.json()["task"]["id"])
    assert len(ids) == 1, ids
    # A different currency is different work.
    resp = client.post("/api/panel/tasks", headers=H,
                       json={"text": "pay $500 to x230"})
    assert resp.json()["task"]["id"] not in ids
    resp = client.post("/api/panel/tasks", headers=H,
                       json={"text": "pay 500 dollars to x230"})
    assert resp.json()["task"]["id"] not in ids


def test_task_double_submit_unicode_one(tmp_path):
    panel, client = _mk(tmp_path)
    ids = set()
    for text in ("open notepad230", "open\u200bnotepad230",
                 "ｏｐｅｎ notepad230", "open notepad230;",
                 "open notepad230,", "'open notepad230'"):
        resp = client.post("/api/panel/tasks", headers=H,
                           json={"text": text})
        assert resp.status_code == 200, resp.text
        ids.add(resp.json()["task"]["id"])
    assert len(ids) == 1, ids
    assert len(panel.tasks) == 1


def test_approval_double_submit_currency_one(tmp_path):
    panel, client = _mk(tmp_path)
    ids = set()
    for action in ("pay ₹500 to bob230", "pay Rs.500 to bob230",
                   "pay 500 rupees to bob230"):
        resp = client.post("/api/panel/approvals", headers=H,
                           json={"toggle": "shopping_payments",
                                 "action": action,
                                 "detail": "b@example.com",
                                 "amount": 500})
        assert resp.status_code == 200, resp.text
        ids.add(resp.json()["approval"]["id"])
    assert len(ids) == 1, ids
    assert len(panel.approvals) == 1


def test_approval_decide_once_then_deny_refused(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/approvals", headers=H, json={
        "toggle": "shopping_payments",
        "action": "pay 500 to decide230",
        "detail": "d@example.com", "amount": 500})
    aid = resp.json()["approval"]["id"]
    first = client.post(f"/api/panel/approvals/{aid}/decide",
                        headers=H, json={"decision": "once"})
    assert first.status_code == 200, first.text
    second = client.post(f"/api/panel/approvals/{aid}/decide",
                         headers=H, json={"decision": "deny"})
    assert second.status_code in (404, 409), second.text
    assert panel.approvals[aid].status == "approved"


# -- placeholder spellings past crazy210 --------------------------

@pytest.mark.parametrize("value", [
    "unknown", "not-configured", "not configured",
    "unconfigured", "pending", "awaiting-key",
    "put-key-here", "replace-with-key",
    "use-your-own-key", "bring-your-own-key", "byok",
    "no-api-key", "not-provided", "notprovided",
    "tba", "tbc", "to-be-added", "will-add-later",
    "qwerty123", "qwerty", "asdfgh", "zxcvbn",
    "iloveyou", "monkey", "dragon", "football",
    "12345678", "87654321", "aaaaaaaa", "11111111",
    "abc123", "abcd1234", "root123", "user123",
    "sk-qwerty123", "sk-unknown", "sk-pending123",
])
def test_placeholder_key_more_spellings230(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True, value


@pytest.mark.parametrize("value", [
    SECRET, "unknown-valley-230", "pending-review-230",
    "monkey-business-230", "welcome-home-230",
    "off-grid-230", "skipper-230", "later-230-real",
    "disabled-vet-230", "testkey123",
    "correct horse battery staple",
])
def test_placeholder_key_real_neighbours230(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is False, value


def test_settings_placeholder_spellings_keep_secret(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/settings", headers=H,
               json={"settings": {"apps.browser": SECRET}})
    for value in ("unknown", "not-configured", "pending",
                  "qwerty123", "12345678", "put-key-here",
                  "replace-with-key", "no-api-key",
                  "awaiting-key"):
        resp = client.put("/api/panel/settings", headers=H,
                          json={"settings": {
                              "apps.browser": value}})
        assert resp.status_code == 200, (value, resp.text)
        assert SECRET not in resp.text
        assert panel.profile.settings["apps.browser"] == SECRET


def test_settings_plain_unknown_value_still_sets(tmp_path):
    # With no secret behind it, "unknown" is an ordinary
    # plain setting value the user may choose.
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/settings", headers=H,
                      json={"settings": {
                          "apps.browser": "unknown"}})
    assert resp.status_code == 200, resp.text
    assert panel.profile.settings["apps.browser"] == "unknown"


# -- profile placeholder identity ---------------------------------

@pytest.mark.parametrize("field,value", [
    ("user_name", "unknown"), ("user_name", "not configured"),
    ("user_name", "pending"), ("user_name", "your name here"),
    ("user_name", "insert name"), ("user_name", "name-here"),
    ("user_name", "tbd"), ("user_name", "---"),
    ("assistant_name", "unknown"),
    ("wake_phrase", "pending"),
])
def test_profile_placeholder_name_refused230(
        tmp_path, field, value):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    resp = client.put("/api/panel/profile", headers=H,
                      json={field: value})
    assert resp.status_code == 422, (field, value, resp.text)
    view = client.get("/api/panel/profile", headers=H).json()
    assert view["user_name"] == "T", view


@pytest.mark.parametrize("value", [
    "Penny", "Tabitha", "Unknowna", "Pendington",
])
def test_profile_real_name_neighbours230(tmp_path, value):
    panel, client = _mk(tmp_path)
    resp = client.put("/api/panel/profile", headers=H,
                      json={"user_name": value})
    assert resp.status_code == 200, resp.text


# -- sign-in service identity spellings ---------------------------

@pytest.mark.parametrize("service,expected", [
    ("chat-gpt", "chatgpt"), ("chat gpt", "chatgpt"),
    ("git hub", "github"), ("whats app", "whatsapp"),
    ("insta gram", "instagram"), ("google_mail", "gmail"),
    ("google-mail", "gmail"), ("g mail", "gmail"),
    ("instagram.com", "instagram"),
    ("mail.google.com", "gmail"),
    ("web.whatsapp.com", "whatsapp"),
    ("जीमेल", "gmail"), ("इंस्टाग्राम", "instagram"),
    ("व्हाट्सएप", "whatsapp"), ("गिटहब", "github"),
    ("चैटजीपीटी", "chatgpt"),
])
def test_signin_service_spellings_resolve(service, expected):
    from friday.signin import parse_service_request, resolve_service
    name, _user, secret = parse_service_request(service)
    assert secret is False, service
    spec = resolve_service(name) or resolve_service(service)
    assert spec is not None and spec.id == expected, (
        service, name)


@pytest.mark.parametrize("service", [
    "gmaill", "gmai1", "instagran", "whatsap",
    "githubb", "chatgptt", "gmail-login-page",
    "evil-gmail", "gmail.evil.example",
])
def test_signin_lookalike_refused_no_echo(tmp_path, service):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": service,
                             "approved": True})
    assert resp.status_code in (404, 422), resp.text
    assert service not in resp.text


def test_signin_devanagari_service_needs_surface(tmp_path):
    panel, client = _mk(tmp_path)
    resp = client.post("/api/panel/signin", headers=H,
                       json={"service": "जीमेल",
                             "approved": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "needs_surface"
    assert resp.json()["service"] == "gmail"


# -- orb / progress truth -----------------------------------------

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


def test_orb_unknown_lane_beside_queued_paused():
    assert _agg(snap="unknown",
                tasks={"a": NS(status="queued")}) == "thinking"
    assert _agg(snap="bogus230",
                tasks={"a": NS(status="queued")}) == "thinking"
    assert _agg(snap="unknown",
                tasks={"a": NS(status="paused")}) == "paused"
    # Unknown alone is still unknown, never idle.
    assert _agg(snap="unknown") == "unknown"


def test_orb_corrupt_progress_vocab_not_idle():
    # The progress lane never emits listening/error/offline;
    # a snapshot claiming them is corrupt, not idle proof.
    for snap in ("listening", "error", "offline", "speaking"):
        assert _agg(snap=snap) == "unknown", snap
    assert _agg(snap="error",
                tasks={"a": NS(status="running")}) == "acting"


def test_progress_double_cancel_and_resume(tmp_path):
    panel, client = _mk(tmp_path)
    tid = panel.progress.create_task("g230")
    panel.progress._tasks[tid].state = "running"
    first = client.post(f"/api/panel/progress/{tid}/cancel",
                        headers=H)
    assert first.json()["cancel_requested"] is True
    second = client.post(f"/api/panel/progress/{tid}/cancel",
                         headers=H)
    # Idempotent: already requested stays requested, the
    # card does not resurrect or re-fire.
    assert second.json()["cancel_requested"] is True, \
        second.text
    assert panel.progress.get(tid)["state"] == "cancelling"
    tid = panel.progress.create_task("g230")
    panel.progress._tasks[tid].state = "paused"
    first = client.post(f"/api/panel/progress/{tid}/resume",
                        headers=H)
    assert first.json()["resumed"] is True
    second = client.post(f"/api/panel/progress/{tid}/resume",
                         headers=H)
    assert second.json()["resumed"] is False, second.text


# -- backup member exclusion --------------------------------------

@pytest.mark.parametrize("name", [
    "evil.ipa", "evil.dex", "evil.class", "evil.snap",
    "evil.flatpak", "evil.wsc", "evil.ts", "evil.tsx",
    "evil.jsx", "evil.vue", "evil.svelte", "evil.cgi",
    "evil.sql", "evil.plist", "evil.pickle", "evil.pkl",
    "evil.joblib", "evil.pt", "evil.pth", "evil.tfstate",
    ".docker/config.json", ".kube/config",
    ".direnv/x", ".terraform/x", ".gnupg/pubring.kbx",
    "authorized_keys", "known_hosts", ".bashrc",
    ".zshrc", ".profile", ".bash_profile", "crontab",
    "package.json", "composer.json", "Pipfile",
    "x/package.json", "x/.bashrc",
])
def test_member_exclusion_more_shapes230(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is not None, name


@pytest.mark.parametrize("name", [
    "notes.txt", "data.csv", "config.json",
    "settings.toml", "photo.jpg", "archive.zip",
    "song.mp3", "doc.docx", "model.safetensors",
    "model.onnx", "profile.toml", "memory.json",
    "package-notes.json", "bashrc-notes.txt",
])
def test_member_exclusion_data_neighbours230(name):
    from friday.hardening.core import _member_exclusion
    assert _member_exclusion(name) is None, name


# -- concurrent / stale profile identity merge --------------------

def test_stale_profile_field_keeps_other_instance(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    panel2, client2 = _mk(tmp_path)
    resp = client2.put("/api/panel/profile", headers=H,
                       json={"assistant_name": "Alpha230"})
    assert resp.status_code == 200, resp.text
    # Stale first instance saves an unrelated field: the
    # other instance's assistant name must survive.
    resp = client.put("/api/panel/profile", headers=H,
                      json={"wake_phrase": "Hey Alpha230"})
    assert resp.status_code == 200, resp.text
    disk = panel.store.load("T")
    assert disk.assistant_name == "Alpha230"
    assert disk.wake_phrase == "Hey Alpha230"


def test_concurrent_profile_fields_no_loss(tmp_path):
    panel, client = _mk(tmp_path)
    client.put("/api/panel/profile", headers=H,
               json={"user_name": "T"})
    panel2, client2 = _mk(tmp_path)
    codes = []

    def put(cli, body):
        codes.append(cli.put("/api/panel/profile", headers=H,
                             json=body).status_code)

    threads = [
        threading.Thread(target=put, args=(
            client, {"assistant_name": "Alpha230"})),
        threading.Thread(target=put, args=(
            client2, {"wake_phrase": "Hey Alpha230"})),
        threading.Thread(target=put, args=(
            client, {"language": "hi"})),
        threading.Thread(target=put, args=(
            client2, {"language": "mr"}))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [200, 200, 200, 200], codes
    disk = panel.store.load("T")
    assert disk.assistant_name == "Alpha230"
    assert disk.wake_phrase == "Hey Alpha230"
    assert disk.language in ("hi", "mr")


def test_concurrent_identical_approval_one_card230(tmp_path):
    panel, client = _mk(tmp_path)
    ids = []

    def create():
        resp = client.post("/api/panel/approvals", headers=H,
                           json={
                               "toggle": "shopping_payments",
                               "action": "pay ₹500 to conc230",
                               "detail": "c@example.com",
                               "amount": 500})
        ids.append(resp.json()["approval"]["id"])

    threads = [threading.Thread(target=create)
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(ids)) == 1, ids
    assert len(panel.approvals) == 1
    # Expiry truth beside the concurrent card.
    aid = ids[0]
    panel.approvals[aid].expires_at = time.time() - 1
    body = client.get("/api/panel/orb", headers=H).json()
    assert body["daemon"]["pending_approvals"] == 0, body
