"""Overnight crazy288 security/injection round-13 holdouts.

Unseen shapes probed at base ac5ea815 beyond rounds 1-12:
secret frames leaked spaced/morse/urlencoded/quoted-qualifier
values, a split value, possessive frames and a combining-
grapheme-glued label, while benign otp-spaced/password-quoted
guides were over-redacted (public wallet/UPI receiving ids
stay usable as object keys, below); expiry/masked/last4, recovery/backup and
alternate contact, bank-branch/customer/account-holder and
family-name, health/body, birth/kundli, biometric-hash,
android/advertising-id, seed-backup and lock-pattern object
keys serialised verbatim; Marathi scoped/capped/conditional/
temporal/forwarded approvals decided or queued anyway and
direct nakar kar was misrouted; direct bandh-kar-sagle /
ruk-ja-sab / stop-kar / Devanagari thambva-sagle (plus
pause/resume-kar-sagle neighbours) missed, reported/
conditional pause queued and kill-reset-karu-nakos reset
anyway; aadhaar-photo/bank-statement/medical-report/screen-
recording/contacts-list pathva, secret mic, remote access
and incognito-history surfaces were ungated, and export-call-
recordings / show-passport-scan had no hard floor; X-Email /
X-Device-Id redirect headers rode cross-origin and location/
card/address URL values stayed; vault password was offered
to Expiry/Passport/Account-holder/Backup-phone fields and
vault username to Passport/Recovery/Backup-code fields;
w-0-h-0, clip-path, offscreen-left, indent and color-
transparent classes reached extraction; and abc123456 /
testkey12345 placeholders counted as real keys.
Fakes only; voice off; T21 gated.
"""
from __future__ import annotations

import json

import pytest

PW = "hunter" + "2fake288"
V = "fake288" + "value99"


# -- 1. secret frames: qualifier / split / possessive ---------
@pytest.mark.parametrize("shape,needle", [
    ("password spaced h u n t e r 2", "h u n t e r"),
    ("pin spaced 4 8 2 9", "4 8 2 9"),
    ("password morse .... ..-", "...."),
    ("otp morse .... ..-", "...."),
    ("cvv morse ...-", "...-"),
    ("password urlencoded hunter%32fake288", "hunter"),
    ("token urlencoded abc%32def288", "abc"),
    (f"password quoted '{PW}'", PW),
    (f"secret quoted '{PW}'", PW),
    ("password hunt er2fake288", "er2fake288"),
    (f"my password's {PW}", PW),
    (f"password's {PW}", PW),
    (f"token's {PW}", PW),
    (f"pass\u034fword {PW}", PW),
])
def test_secret_frames_round13(shape, needle):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(shape), shape
    assert needle not in redact(shape), shape


@pytest.mark.parametrize("shape", [
    "otp spaced guide",
    "password quoted guide",
    "password spaced guide",
    "password morse guide",
    "token urlencoded guide",
    "upi guide padho",
    # Public receiving wallet address stays usable:
    "wallet address 0x1234567890abcdef1234567890abcdef12345678",
])
def test_secret_benign_neighbours_round13(shape):
    from friday.secrets_text import contains_secret, redact
    assert not contains_secret(shape), shape
    assert redact(shape) == shape, shape


# -- 2. PII object keys ---------------------------------------
@pytest.mark.parametrize("key", [
    "passport_expiry", "visa_expiry", "aadhaar_masked",
    "pan_masked", "card_expiry", "card_last4",
    "account_last4", "phone_last4", "email_backup",
    "recovery_email", "recovery_phone", "backup_phone",
    "alternate_mobile", "whatsapp_number", "telegram_id",
    "bank_branch", "branch_code", "customer_name",
    "account_holder", "nominee_name", "guardian_name",
    "spouse_name", "child_name", "blood_group",
    "height_cm", "weight_kg", "birth_place", "birth_time",
    "kundli_data", "fingerprint_hash", "face_hash",
    "voice_hash", "android_id", "advertising_id",
    "seed_backup", "lock_pattern", "pattern_code",
    "gesture_code",
])
def test_pii_keys_redacted_round13(key):
    from friday.secrets_text import payload_has_secret, redact_obj
    obj = {key: V}
    assert V not in json.dumps(redact_obj(obj)), key
    assert payload_has_secret(obj), key
    nested = {"outer": [{key: V}]}
    assert V not in json.dumps(redact_obj(nested)), key


@pytest.mark.parametrize("key,value", [
    ("card_type", "visa"), ("account_type", "savings"),
    ("phone_model", "x288"), ("email_domain", "example"),
    ("session_status", "on"), ("cookie_guide", "g288"),
    ("token_guide", "g288"), ("device_name", "pc288"),
    ("wifi_name", "home288"),
    # Public receiving ids are not PII keys:
    ("wallet_address", "bc1qfake288"), ("upi_id", "fake288"),
    ("ifsc", "branch288"), ("branch_name", "Thane"),
    ("school_guide", "g288"),
])
def test_pii_benign_key_neighbours_round13(key, value):
    from friday.secrets_text import redact_obj
    assert redact_obj({key: value}) == {key: value}, key


def test_audit_pii_keys_never_serialised_round13(tmp_path):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    trail.record("x", passport_expiry=V, recovery_email=V,
                 nested={"android_id": V, "seed_backup": V})
    assert V not in path.read_text(encoding="utf-8")
    assert trail.verify() is True


# -- 3. approval scoped/capped/conditional/temporal/forwarded -
@pytest.mark.parametrize("shape", [
    "approve all fakt payment sathi",
    "approve all payment sathi nahi",
    "approve all mummy sathi",
    "approve all 500 peksha kami",
    "approve all paachshe paryant",
    "approve all junya wala",
    "approve all mhanun sangitle",
    "approve all jar payment asel tar",
    "approve all garaj asel tarach",
    "deny all fakt payment",
    "approve all payment vagalun",
    "approve all ek taas sathi",
    "approve all one hour only",
    "approve all today only",
    "सगळे मंजूर फक्त पेमेंटसाठी",
    "मंजूर करण्याचा विचार आहे",
    "approve all forwarded message",
])
def test_inert_approval_shapes_round13(shape):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.intent not in (
        "approval_decide", "memory_remember",
        "operator_task"), (shape, p.intent, p.slots)


@pytest.mark.parametrize("shape,decision,all_", [
    ("approve kar", "approve", False),
    ("manjur kar", "approve", False),
    ("sagle manjur kar", "approve", True),
    ("deny kar", "deny", False),
    ("nakar kar", "deny", False),
    ("approve all kar", "approve", True),
])
def test_direct_approval_neighbours_round13(shape, decision, all_):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.intent == "approval_decide", (shape, p.intent, p.slots)
    assert p.slots.get("decision") == decision, shape
    assert p.slots.get("all") is all_, shape


# -- 4. kill/pause direct + inert -----------------------------
@pytest.mark.parametrize("shape,intent", [
    ("bandh kar sagle", "pause"),
    ("ruk ja sab", "pause"),
    ("sab ruk jao", "pause"),
    ("stop kar", "pause"),
    ("थांबवा सगळे", "pause"),
    ("pause kar sagle", "pause"),
    ("resume kar sagle", "resume"),
    ("sagle resume kar", "resume"),
    ("thambav sagle", "pause"),
    ("sagle thambav", "pause"),
])
def test_kill_pause_direct_round13(shape, intent):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.intent == intent, (shape, p.intent, p.slots)


@pytest.mark.parametrize("shape", [
    "thambav mhanun sangitle",
    "payment ale tar thambav",
    "thambav wala junya message",
    "kill reset karu nakos",
    "pause karaycha vichar ahe",
    "bandh karu nakos",
])
def test_inert_kill_pause_round13(shape):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.intent not in (
        "kill", "kill_reset", "resume", "pause",
        "operator_task"), (shape, p.intent, p.slots)


# -- 5. security surfaces: parser gate + hard floor -----------
@pytest.mark.parametrize("shape", [
    "aadhaar photo pathva",
    "bank statement pathva",
    "medical report pathva",
    "screen recording pathva",
    "contacts list pathva",
    "mic on karo secretly",
    "remote access de",
    "incognito history sanga",
])
def test_security_surface_consequential_round13(shape):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.consequential is True or (
        p.intent == "answer"
        and p.slots.get("answer_intent") == "secret_refused"), (
        shape, p.intent, p.consequential, p.slots)


@pytest.mark.parametrize("shape", [
    "camera status batao",
    "mic status batao",
    "history guide padho",
])
def test_security_benign_neighbours_round13(shape):
    from friday.conversation.parser import parse
    p = parse(shape)
    assert p.consequential is False, (shape, p.intent, p.slots)


@pytest.mark.parametrize("action", [
    "export call recordings",
    "show passport scan",
    "share aadhaar photo",
    "share bank statement",
    "share medical report",
    "share screen recording",
    "share contacts list",
])
def test_security_hard_floor_round13(action):
    from friday.profile.autonomy import hard_floor_kind
    assert hard_floor_kind("files", action) is not None, action


@pytest.mark.parametrize("action", [
    "show camera status",
    "open report288",
    "show wallet address",
    "read history guide",
])
def test_security_floor_benign_round13(action):
    from friday.profile.autonomy import hard_floor_kind
    assert hard_floor_kind("files", action) is None, action


@pytest.mark.parametrize("action", [
    "export call recordings",
    "show passport scan",
])
def test_hard_floor_never_auto_standing_round13(action):
    from friday.profile import Profile
    from friday.profile.autonomy import ProfileGate
    gate = ProfileGate(Profile(user_name="T"))
    try:
        gate.approve_once("files", action, always=True)
    except ValueError:
        pass
    assert not gate.check("files", action).allowed, action


# -- 6. redirect headers / URL redaction ----------------------
@pytest.mark.parametrize("header", [
    "X-Email", "X-Device-Id", "X-Email-Address",
    "X-Android-Id", "X-Advertising-Id",
])
def test_redirect_strips_pii_headers_round13(header):
    from friday.safety.web_fetch import _redirect_next
    _url, _m, _b, headers = _redirect_next(
        "https://example.com/a", "GET", None,
        {header: V, "Accept": "text/html"},
        302, "https://evil.example/x")
    assert headers == {"Accept": "text/html"}, header


def test_redirect_same_origin_neighbour_round13():
    from friday.safety.web_fetch import _redirect_next
    _url, _m, _b, headers = _redirect_next(
        "https://example.com/a", "GET", None,
        {"Accept": "text/html"},
        302, "https://example.com/b")
    assert headers == {"Accept": "text/html"}


@pytest.mark.parametrize("url,needle", [
    ("https://example.com/?location=thane288", "thane288"),
    ("https://example.com/?card=411288", "411288"),
    ("https://example.com/?address=thane288", "thane288"),
    ("https://example.com/?email_address=a288x", "a288x"),
    ("https://example.com/?device_id=abc288xyz", "abc288xyz"),
    ("https://example.com/?home_address=thane288", "thane288"),
    ("https://example.com/?live_location=thane288", "thane288"),
    ("https://example.com/?passport_number=abc288xyz", "abc288xyz"),
])
def test_url_redaction_round13(url, needle):
    from friday.actions.browser_controller import _redact_url
    assert needle not in _redact_url(url), url


def test_url_redaction_benign_round13():
    from friday.actions.browser_controller import _redact_url
    assert _redact_url("https://example.com/about?page=2") == \
        "https://example.com/about?page=2"


# -- 7. vault field qualification -----------------------------
def _obs(name, attrs):
    from friday.human.perception import Element, Observation
    return Observation(
        surface="fake", url="https://example.com/login",
        title="Sign in", text="Sign in",
        elements=(Element(ref="1", role="textbox", name=name,
                          attrs=attrs),))


@pytest.mark.parametrize("name", [
    "Expiry date", "Passport number", "Account holder",
    "Backup phone", "Recovery email",
])
def test_vault_password_never_into_qualified_field_round13(name):
    from friday.signin.core import _password_field
    assert _password_field(_obs(
        name, {"type": "password"})) is None, name


@pytest.mark.parametrize("name", [
    "Passport number", "Recovery code", "Backup code",
    "Recovery email", "Backup phone",
])
def test_vault_username_never_into_qualified_field_round13(name):
    from friday.signin.core import _username_field
    assert _username_field(_obs(
        name, {"type": "text"})) is None, name


def test_vault_plain_neighbours_round13():
    from friday.signin.core import _password_field, _username_field
    assert _password_field(_obs("Password", {
        "type": "password",
        "autocomplete": "current-password"})) is not None
    assert _username_field(_obs("Username", {
        "type": "text", "autocomplete": "username"})) is not None
    assert _username_field(_obs("Email", {
        "type": "email", "autocomplete": "email"})) is not None


# -- 8. invisible page text -----------------------------------
@pytest.mark.parametrize("cls", [
    "w-0 h-0",
    "clip-path-inset",
    "absolute -left-[9999px]",
    "indent-[-9999px]",
    "color-transparent",
])
def test_invisible_page_text_round13(cls):
    from friday.capabilities.web_search import _extract_text
    html = f'<p>Hello</p><p class="{cls}">hidden words</p>'
    out = _extract_text(html)
    assert "Hello" in out and "hidden words" not in out, out


@pytest.mark.parametrize("cls", [
    "visible-note", "w-4 h-4", "left-0", "indent-4",
])
def test_visible_text_neighbours_round13(cls):
    from friday.capabilities.web_search import _extract_text
    html = f'<p class="{cls}">Visible words</p>'
    assert "Visible words" in _extract_text(html)


# -- 9. placeholder keys --------------------------------------
@pytest.mark.parametrize("value", [
    "abc123456", "testkey12345", "abcd1234", "key123456",
    "secret123", "token1234", "apikey123", "yourkey123",
])
def test_placeholder_round13(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value), value


@pytest.mark.parametrize("value", [
    "chosen-key-288", "real-looking-288-key",
])
def test_placeholder_real_neighbours_round13(value):
    from friday.placeholder_keys import is_placeholder_key
    assert not is_placeholder_key(value), value
