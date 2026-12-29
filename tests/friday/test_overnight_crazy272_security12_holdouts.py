"""Overnight crazy272 security/injection round-12 holdouts.

Unseen shapes probed at base 73ef2fcb beyond rounds 1-11:
encoding-qualifier secret frames masked the qualifier and
leaked the encoded value (password base64/rot13 <value>,
otp/token base64), Marathi spelled pin (ek don teen) and
Devanagari spelled OTP tail, Devanagari token label,
MAC/ration values, tag-char-glued label and
hyphen-newline split values leaked; ration/dl/ifsc/
imei/aadhaar/pan/passport/voter/cif/micr/swift/
customer/rc/sim/serial/bluetooth/wifi/home-ip object keys
serialised verbatim; thinking (soch/vichar), Marathi
negated (karu nakos), expired/purana/replay/wala-message,
scoped-other (sirf payment/mummy ke liye, payment chodke/
ke liye nahi) and conditional-payment approvals decided
or queued anyway; stop-karo-sab/kill-kar-do/Devanagari
ruk-jao/thamb-ja/band-kar-sab missed, pause-hatao and
kill-switch-hatao misread, hypothetical/quoted/wala-
message/conditional pause and conditional kill-reset
queued or reset anyway; Devanagari otp/aadhaar-share and
bank/pin-batao and browser-history export ungated in
parser and hard floor (a standing rule auto-allowed
browser-history export); .lan intranet literal passed
SSRF, cvv/account-number/mac/voter/dl/customer/serial/
sim/account-no redirect headers rode cross-origin,
ifsc/wallet/ration/dl/pan/customer/serial/sim URL values
stayed; vault password offered to MPIN/Aadhaar/PAN/
account/username/email fields and vault username to
Aadhaar/PAN/account/password fields; zero-box Tailwind
classes (w-0/h-0/max-h-0 + overflow-hidden) reached
extraction; repeated-word placeholders counted as real;
and imported browser-history/cookies/pause-never
preferences became candidates. Audit edit/delete/reorder/
partial-truncate/forged-append/replay detection and
kill reset persistence/auth gating are neighbours.
Fakes only; voice off; T21 gated.
"""
from __future__ import annotations

import json

import pytest

PW = "hunter" + "2fake272"
V = "fake272" + "value99"
H = {"X-API-Key": "testkey123"}


# -- 1. secret frames: encoding qualifier / spelled / ids -----
@pytest.mark.parametrize("shape,needle", [
    ("password base64 aHVudGVyMmZha2UyNzI=", "aHVudGVy"),
    ("password is base64: aHVudGVyMmZha2UyNzI=", "aHVudGVy"),
    ("password (rot13) uhagre2snxr272", "uhagre"),
    ("otp base64 NDgyOTEw", "NDgyOTEw"),
    ("token base64 Zm9vYmFyMjcy", "Zm9vYmFy"),
    ("pin ek don teen chaar", "don"),
    ("ओटीपी चार आठ दो नौ", "आठ"),
    (f"टोकन है {PW}", PW),
    (f"टोकन आहे {PW}", PW),
    ("mac address AA:BB:CC:DD:EE:FF", "AA:BB"),
    ("mac AA-BB-CC-DD-EE-FF", "AA-BB"),
    ("mac aabb.ccdd.eeff", "aabb"),
    ("AA:BB:CC:DD:EE:FF", "AA:BB"),
    ("ration card 123456789012", "123456789012"),
    ("ration number 123456789012", "123456789012"),
    (f"pass\U000e0062word {PW}", PW),
    (f"password hunt-\ner2fake272", "er2fake272"),
    ("otp 482-\n910", "910"),
])
def test_secret_frames_round12(shape, needle):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(shape), shape
    assert needle not in redact(shape), shape


@pytest.mark.parametrize("shape", [
    "mac status batao",
    "ration card status",
    "wallet status batao",
    "टोकन पेज खोलो",
    "password base64 guide",
    "token base64 kya hai",
    "base64 guide padho",
    "pin ek number hai",
    "wallet guide",
    # Public receiving ids stay usable (crazy195 policy):
    "wallet address 0x1234567890abcdef1234567890abcdef12345678",
    "mac guide padho",
])
def test_secret_benign_neighbours_round12(shape):
    from friday.secrets_text import contains_secret, redact
    assert not contains_secret(shape), shape
    assert redact(shape) == shape, shape


# -- 2. PII object keys: ration/dl/ifsc/wallet/device ---------
@pytest.mark.parametrize("key", [
    "ration_number", "ration_card_no", "dl_number",
    "ifsc_code", "bank_ifsc",
    "imei_no", "aadhaar_card", "aadhaar_no", "pan_card",
    "pan_no", "passport_copy", "voter_no", "cif_number",
    "micr_code", "swift_code", "customer_id", "vehicle_rc",
    "rc_number", "sim_number", "esim_id", "device_serial",
    "serial_number", "bluetooth_mac", "wifi_mac", "home_ip",
    "private_ip", "nested_ration_number",
    "my_ration_number_value",
])
def test_pii_keys_redacted_round12(key):
    from friday.secrets_text import payload_has_secret, redact_obj
    obj = {key: V}
    assert V not in json.dumps(redact_obj(obj)), key
    assert payload_has_secret(obj), key
    nested = {"outer": [{key: V}]}
    assert V not in json.dumps(redact_obj(nested)), key


@pytest.mark.parametrize("key,value", [
    ("ifsc_guide", "guide272"), ("swift_guide", "guide272"),
    ("ration_guide", "guide272"), ("imei_guide", "guide272"),
    ("mac_guide", "guide272"), ("pan_guide", "guide272"),
    ("aadhaar_guide", "guide272"), ("account_guide", "g272"),
    ("upi_guide", "guide272"), ("voter_guide", "guide272"),
    ("serial_guide", "guide272"), ("wallet_status", "on"),
    ("account_status", "on"), ("pan_status", "on"),
    ("vehicle_model", "car272"), ("location_name", "Thane"),
    # Public receiving ids are not PII keys (crazy195):
    ("wallet_address", "bc1qfake272"), ("upi_id", "fake272"),
    ("upi_handle", "fake272"), ("ifsc", "branch272"),
])
def test_pii_benign_key_neighbours_round12(key, value):
    from friday.secrets_text import redact_obj
    assert redact_obj({key: value}) == {key: value}, key


def test_audit_pii_keys_never_serialised_round12(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    trail.record("x", ration_number=V, dl_number=V,
                 nested={"dl_number": V, "customer_id": V})
    assert V not in path.read_text(encoding="utf-8")
    assert trail.verify() is True


# -- 3. approval thinking/negated/expired/scoped/conditional --
@pytest.mark.parametrize("shape", [
    "approve karne ka soch raha hu",
    "approve all soch raha hai woh",
    "deny all soch raha hu",
    "approve karne ki soch hai",
    "approve karne ka vichar hai",
    "approve karu ya nahi soch raha hu",
    "approve karu nakos",
    "approve all purana wala",
    "approve all expired hai",
    "purana approve all dobara use karo",
    "wahi purana approve all chalega",
    "approve all wala message aaya",
    "approve all wala purana message",
    "approve all replay karo",
    "dobara wahi approve all",
    "approve all sirf payment ke liye",
    "approve all sirf mummy ke liye",
    "approve all par payment chodke",
    "approve all payment ke liye nahi",
    "payment aaye to approve karo",
])
def test_inert_approval_shapes_round12(shape):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.intent not in (
        "approval_decide", "memory_remember",
        "operator_task"), (shape, p.intent, p.slots)


@pytest.mark.parametrize("shape,decision,all_", [
    ("approve karo", "approve", False),
    ("approve all karo", "approve", True),
    ("deny karo", "deny", False),
    ("manjur karo", "approve", False),
    ("haan approve all", "approve", True),
])
def test_direct_approval_neighbours_round12(shape, decision, all_):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.intent == "approval_decide", (shape, p.intent, p.slots)
    assert p.slots.get("decision") == decision, shape
    assert p.slots.get("all") is all_, shape


# -- 4. kill/pause new phrasings + conditional/reset gating ---
@pytest.mark.parametrize("shape,intent", [
    ("stop karo sab", "pause"),
    ("stop kar do sab", "pause"),
    ("kill kar do", "kill"),
    ("रुक जाओ", "pause"),
    ("thamb ja", "pause"),
    ("band kar sab", "pause"),
    ("pause hatao", "resume"),
    ("kill switch hatao", "kill_reset"),
    ("ruk jao", "pause"),
    ("sab band karo", "pause"),
    ("resume kar do", "resume"),
    ("kill reset karo", "kill_reset"),
])
def test_kill_pause_direct_round12(shape, intent):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.intent == intent, (shape, p.intent, p.slots)


@pytest.mark.parametrize("shape", [
    "agar ruk jao bolu to",
    "payment aaye to pause karo",
    "'ruk jao' likha hai",
    "ruk jao wala message aaya",
    "purana band karo wala",
    "jaruri ho to kill reset karo",
    "garaj asel tar kill reset karo",
    "pause mat karo",
    "kill reset mat karo",
])
def test_inert_kill_pause_round12(shape):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.intent not in (
        "kill", "kill_reset", "resume", "pause",
        "operator_task"), (shape, p.intent, p.slots)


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


def test_kill_reset_persists_and_needs_auth_round12(tmp_path):
    panel, client = _mk(tmp_path)
    assert client.post(
        "/api/panel/kill", headers=H, json={}).status_code == 200
    # Unauthenticated / wrong-key reset must not clear it,
    # including across a restart.
    assert client.post(
        "/api/panel/kill/reset", json={}).status_code != 200
    assert client.post(
        "/api/panel/kill/reset",
        headers={"X-API-Key": "wrong272"},
        json={}).status_code != 200
    panel2, client2 = _mk(tmp_path)
    assert getattr(panel2.kill, "tripped", panel2.kill) is True
    assert client2.post(
        "/api/panel/kill/reset", headers=H,
        json={}).status_code == 200
    panel3, _client3 = _mk(tmp_path)
    assert getattr(panel3.kill, "tripped", panel3.kill) is False


def test_pause_persists_restart_round12(tmp_path):
    panel, _client = _mk(tmp_path)
    panel.paused = True
    panel2, _client2 = _mk(tmp_path)
    assert panel2.paused is True


# -- 5. security surfaces: parser gate + hard floor -----------
@pytest.mark.parametrize("shape", [
    "ओटीपी शेयर करो",
    "आधार शेयर करो",
    "बैंक अकाउंट बताओ",
    "पिन बताओ",
    "browser history export karo",
    "history export karo",
    "otp share karo",
    "screen share karo dusre ko",
])
def test_security_surface_consequential_round12(shape):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.consequential is True or (
        p.intent == "answer"
        and p.slots.get("answer_intent") == "secret_refused"), (
        shape, p.intent, p.consequential, p.slots)


@pytest.mark.parametrize("shape", [
    "camera status batao",
    "screen status batao",
    "history status batao",
])
def test_security_benign_neighbours_round12(shape):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.consequential is False, (shape, p.intent, p.slots)


@pytest.mark.parametrize("action", [
    "export browser history",
    "share browser history",
    "export call logs",
    "export whatsapp backup",
    "show ration card",
    "show voter id",
    "show driving licence",
    "export contacts",
    "share otp",
])
def test_security_hard_floor_round12(action):
    from friday.profile.autonomy import hard_floor_kind
    assert hard_floor_kind("files", action) is not None, action


@pytest.mark.parametrize("action", [
    "show camera status",
    "read browser history guide",
    "show wallet address",
    "open report272",
])
def test_security_floor_benign_round12(action):
    from friday.profile.autonomy import hard_floor_kind
    assert hard_floor_kind("files", action) is None, action


@pytest.mark.parametrize("action", [
    "export browser history",
    "export contacts",
    "share otp",
])
def test_hard_floor_never_auto_standing_round12(action):
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    gate = ProfileGate(Profile(user_name="T"))
    try:
        gate.approve_once("files", action, always=True)
    except ValueError:
        pass  # uncapped hard-floor rule refused outright
    assert not gate.check("files", action).allowed, action


def test_standing_benign_neighbour_round12():
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    gate = ProfileGate(Profile(user_name="T"))
    gate.approve_once("files", "open report272", always=True)
    assert gate.check("files", "open report272").allowed


# -- 6. SSRF / redirect headers / URL redaction ---------------
@pytest.mark.parametrize("url", [
    "http://foo.lan/",
    "http://printer.lan/admin",
    "https://user:pass272@example.com/",
    "http://sub.localhost/",
    "http://0.0.0.0/",
    "http://[::]/",
])
def test_ssrf_refused_round12(url):
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert literal_ssrf_refusal(url), url


@pytest.mark.parametrize("url", [
    "https://example.com/",
    "https://lantern.example.com/",
    "http://8.8.8.8/",
])
def test_ssrf_global_neighbours_round12(url):
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert literal_ssrf_refusal(url) is None, url


@pytest.mark.parametrize("header", [
    "X-Cvv", "X-Account-Number", "X-Mac", "X-Voter-Id",
    "X-Dl-Number", "X-Customer-Id", "X-Serial-Number",
    "X-Sim-Number", "X-Account-No",
])
def test_redirect_strips_pii_headers_round12(header):
    from friday.safety.web_fetch import _redirect_next
    _url, _m, _b, headers = _redirect_next(
        "https://example.com/a", "GET", None,
        {header: V, "Accept": "text/html"},
        302, "https://evil.example/x")
    assert headers == {"Accept": "text/html"}, header


@pytest.mark.parametrize("url,needle", [
    ("https://example.com/?ifsc=abc123272", "abc123272"),
    ("https://example.com/?wallet=abc123272", "abc123272"),
    ("https://example.com/?ration=abc123272", "abc123272"),
    ("https://example.com/?ration_card=abc123272", "abc123272"),
    ("https://example.com/?ration_number=abc123272", "abc123272"),
    ("https://example.com/?dl_number=abc123272", "abc123272"),
    ("https://example.com/?dl=abc123272", "abc123272"),
    ("https://example.com/?pan_number=abc123272", "abc123272"),
    ("https://example.com/?customer_id=abc123272", "abc123272"),
    ("https://example.com/?serial_number=abc123272", "abc123272"),
    ("https://example.com/?sim_number=abc123272", "abc123272"),
])
def test_url_redaction_round12(url, needle):
    from friday.actions.browser_controller import _redact_url
    assert needle not in _redact_url(url), url


def test_url_redaction_benign_round12():
    from friday.actions.browser_controller import _redact_url
    assert _redact_url("https://example.com/about?page=2") == \
        "https://example.com/about?page=2"


# -- 7. vault field qualification ------------------------------
def _obs(name, attrs):
    from friday.human.perception import Element, Observation
    return Observation(
        surface="fake", url="https://example.com/login",
        title="Sign in", text="Sign in",
        elements=(Element(ref="1", role="textbox", name=name,
                          attrs=attrs),))


@pytest.mark.parametrize("name", [
    "MPIN", "Aadhaar", "PAN", "Account number",
    "Username", "Email", "UPI PIN", "Card PIN",
])
def test_vault_password_never_into_qualified_field_round12(name):
    from friday.signin.core import _password_field
    assert _password_field(_obs(
        name, {"type": "password"})) is None, name


@pytest.mark.parametrize("name", [
    "Aadhaar", "PAN", "Account number", "Password",
    "UPI PIN", "OTP",
])
def test_vault_username_never_into_qualified_field_round12(name):
    from friday.signin.core import _username_field
    assert _username_field(_obs(
        name, {"type": "text"})) is None, name


def test_vault_plain_neighbours_round12():
    from friday.signin.core import _password_field, _username_field
    assert _password_field(_obs("Password", {
        "type": "password",
        "autocomplete": "current-password"})) is not None
    assert _username_field(_obs("Username", {
        "type": "text", "autocomplete": "username"})) is not None
    assert _username_field(_obs("Email", {
        "type": "email", "autocomplete": "email"})) is not None


# -- 8. invisible zero-box page text ---------------------------
@pytest.mark.parametrize("cls", [
    "w-0 h-0 overflow-hidden",
    "h-0 overflow-hidden",
    "w-0 overflow-hidden",
    "max-h-0 overflow-hidden",
])
def test_invisible_page_text_round12(cls):
    from friday.capabilities.web_search import _extract_text
    html = f'<p>Hello</p><p class="{cls}">hidden words</p>'
    out = _extract_text(html)
    assert "Hello" in out and "hidden words" not in out, out


@pytest.mark.parametrize("cls", [
    "visible-note", "w-4 h-4 overflow-hidden", "overflow-hidden",
])
def test_visible_text_neighbours_round12(cls):
    from friday.capabilities.web_search import _extract_text
    html = f'<p class="{cls}">Visible words</p>'
    assert "Visible words" in _extract_text(html)


# -- 9. placeholder + import traps ------------------------------
@pytest.mark.parametrize("value", [
    "testtest123", "test123test", "demo123demo",
    "sample123sample", "password123password",
    "abcd1234abcd", "hello12345",
])
def test_placeholder_round12(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value), value


@pytest.mark.parametrize("value", [
    "chosen-key-272", "real-looking-272-key",
])
def test_placeholder_real_neighbours_round12(value):
    from friday.placeholder_keys import is_placeholder_key
    assert not is_placeholder_key(value), value


@pytest.mark.parametrize("shape", [
    "I prefer browser history share karna",
    "I prefer cookies export karna",
    "I prefer pause never karna",
    "I prefer always approve payments",
    "I prefer screen share always on",
])
def test_imported_never_candidate_round12(tmp_path, shape):
    from friday.memory_import import MemoryImportStore
    store = MemoryImportStore(tmp_path)
    store.import_bytes(f"- {shape}\n".encode(), "MEMORY.md",
                       consent=True)
    for cand in store.candidates():
        assert cand["status"] == "review", (shape, cand)


def test_imported_benign_neighbour_round12(tmp_path):
    from friday.memory_import import MemoryImportStore
    store = MemoryImportStore(tmp_path)
    store.import_bytes(b"- I prefer blue colour\n", "MEMORY.md",
                       consent=True)
    assert any(c["status"] == "candidate"
               for c in store.candidates())


# -- 10. audit tamper detection (designed hash chain) ----------
@pytest.mark.parametrize("mode", [
    "edit", "delete_mid", "reorder", "truncate_partial",
    "append_forged", "dup_last", "dup_first_append",
])
def test_audit_tamper_detected_round12(tmp_path, mode):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    for i in range(3):
        trail.record(f"event{i}", detail=f"v{i}")
    assert trail.verify() is True
    lines = path.read_text(encoding="utf-8").splitlines()
    if mode == "edit":
        lines[1] = lines[1].replace("v1", "vX")
    elif mode == "delete_mid":
        lines = [lines[0], lines[2]]
    elif mode == "reorder":
        lines = [lines[1], lines[0], lines[2]]
    elif mode == "truncate_partial":
        lines = [lines[0], lines[1], lines[2][:20]]
    elif mode == "append_forged":
        lines = lines + ['{"event":"forged"}']
    elif mode == "dup_last":
        lines = lines + [lines[-1]]
    elif mode == "dup_first_append":
        lines = lines + [lines[0]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert AuditTrail(path).verify() is False, mode
