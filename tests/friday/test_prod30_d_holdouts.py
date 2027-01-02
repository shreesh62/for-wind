"""Prod30 lane D holdouts: security + kill/takeover +
executor-verifier, next ring after prod29-d.

Synthetic fixtures only (split literals, no real
secret), no PC, no voice, no sends. CLI/env/stdin
secret frames next shapes and data-flow sinks,
identity/health/financial stems in every lane, SSRF
security/OT/business compound labels, shell/
installer store names (incl. coin98/code42/filen/
tox/dino/arq as directories) and embedded magics,
credential URL tokenisation (query spellings and
path labels), verifier false-ok walls with resolved
history kept, and kill/takeover edges (status
spellings, corrupt stop/cancel verdicts). Whisper
absent, TinyASR-only, voice OFF.
"""
import contextlib
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ["FRIDAY_DRY_RUN"] = "1"

V = "Xq7!" + "zebra9Kite"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text


@pytest.mark.parametrize('form', [
    "rc -c 'feature={v}'",
    "murex -c 'set feature = {v}'",
    "hush -c 'feature={v}'",
    "ion -c 'let feature = {v}'",
    "cscript feature={v}",
    "wscript feature={v}",
    "Deno.env.set('FEATURE','{v}')",
    "Bun.env.FEATURE='{v}'",
    "$_ENV['FEATURE']='{v}'",
    "$_SERVER['FEATURE']='{v}'",
    "$GLOBALS['FEATURE']='{v}'",
    "os.putenv('FEATURE','{v}')",
    "import.meta.env.FEATURE='{v}'",
    "getenv('FEATURE')='{v}'",
    "ENV.store('FEATURE','{v}')",
    "echo {v} | thunderbird",
    "echo {v} | notion",
    "echo {v} | firefox",
    "echo {v} | slack",
    "echo {v} | nc host 1234",
    "echo {v} | redis-cli",
    "echo {v} | keepassxc-cli",
    "echo {v} | duckdb",
    "echo {v} | openssl",
    "printf %s {v} | evolution",
    "printf %s {v} | bear",
    "cat <<< {v} | zim",
    "cat <<< {v} | chromium",
    "thunderbird <<< {v}",
    "slack <<< {v}",
    "discord <<EOF\n{v}\nEOF",
    "firefox <<EOF\n{v}\nEOF",
    "curl --header 'X-Feature: {v}' https://example.com",
    "curl -F feature={v} https://example.com",
    "curl --form feature={v} https://example.com",
    "ssh host echo {v}",
    "qrencode {v}",
    "az storage blob upload --data {v}",
    "rclone copy <<< {v}",
    "https://example.com/?feature={v}",
    "https://example.com/{v}",
    "https://{v}@example.com/",
    "https://example.com/#feature={v}",
    "echo {v} > file.txt",
    "printf %s {v} > notes.md",
    "echo {v} >&2",
    "echo {v}>&2",
    "exec 3<>/dev/tcp/host/1234; echo {v}",
    "logger {v}",
    "notify-send {v}",
    "zenity --text={v}",
    "kdialog --msgbox {v}",
    'display dialog "{v}"',
    "Set-Clipboard {v}",
    "[Console]::WriteLine('{v}')",
    "rundll32 keymgr.dll {v}",
])
def test_cli_stdin_next_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize('text', [
    "rc -c 'feature=enabled'",
    "murex -c 'set feature = enabled'",
    "ion -c 'let feature = enabled'",
    "Deno.env.set('FEATURE','enabled')",
    "Bun.env.FEATURE='enabled'",
    "$_ENV['FEATURE']='enabled'",
    "os.putenv('FEATURE','enabled')",
    "echo hello | thunderbird",
    "echo hello | notion",
    "printf %s hello | evolution",
    "thunderbird <<< hello",
    "curl --header 'X-Feature: hello' "
    "https://example.com",
    "curl -F feature=hello https://example.com",
    "ssh host echo hello",
    "qrencode hello",
    "https://example.com/?feature=hello",
    "https://example.com/hello",
    "echo hello > file.txt",
    "printf %s hello > notes.md",
    "echo hello >&2",
    "logger hello",
    "notify-send hello",
    "zenity --text=hello",
    "Set-Clipboard hello",
    "tool --aadhaarmobilenumber-type demo",
    "aadhaarmobilenumber_type=demo",
    "tool --b12level-type demo",
    "b12level_type=demo",
])
def test_cli_stdin_next_benign_clean(text):
    assert _clean(text), text


STEMS = [
    'AADHAARADDRESSVALUE', 'AADHAARMOBILENUMBER',
    'ADMITCARDNUMBER', 'ADOPTIONCERTIFICATENUMBER',
    'AVAILABLECREDITVALUE', 'B12LEVEL',
    'BANKSTATEMENTNUMBER', 'BILLINGCYCLEVALUE',
    'BIOPSYREPORTNUMBER', 'BIRTHCERTIFICATENUMBER',
    'BLOODDONORIDNUMBER', 'BLOODRELATIONVALUE',
    'BLOODREPORTNUMBER', 'CASTECERTIFICATENUMBER',
    'CHARACTER CERTIFICATENUMBER'.replace(' ', ''),
    'CHILDNAMEVALUE', 'CLIENTIDNUMBERVALUE',
    'COLLEGEIDNUMBER', 'CREATININEVALUEVALUE',
    'CREDITCARDSTATEMENTNUMBER', 'CREDITLIMITAMOUNT',
    'CRPVALUE', 'CTREPORTNUMBER', 'CUSTOMERIDVALUE',
    'CUSTOMSBILLNUMBER', 'DEATHCERTIFICATENUMBER',
    'DELIVERYCHALLANNUMBER', 'DIAGNOSISNAMEVALUE',
    'DISABILITYPENSIONNUMBER', 'DIVORCEDECREENUMBER',
    'DOMICILECERTIFICATENUMBER', 'DOSAGEAMOUNTVALUE',
    'DRIVINGLICENCEADDRESS', 'ECGREPORTNUMBER',
    'EEGREPORTNUMBER', 'EMERGENCYCONTACTNAMEVALUE',
    'EMERGENCYCONTACTNUMBERVALUE', 'EMPLOYEECODEVALUE',
    'EPICNUMBERVALUE', 'ESICNUMBERVALUE', 'ESRVALUE',
    'EWAYBILLNUMBER', 'EXAMROLLNUMBER',
    'FACULTYIDNUMBER', 'FASTINGGLUCOSEVALUE',
    'FERRITINVALUE', 'FITNESSCERTIFICATENUMBER',
    'FOLATELEVEL', 'FOREXCARDNUMBER', 'FORM16NUMBER',
    'FORM26ASNUMBER', 'GIFTDEEDNUMBER',
    'GRATUITYACCOUNTNUMBER', 'GSTRETURNFILINGNUMBER',
    'GUARDIANNAMEVALUE', 'HALLTICKETNUMBERVALUE',
    'HEMOGLOBINVALUE', 'HOSPITALADMISSIONDATE',
    'HOSPITALDISCHARGEDATE', 'HOSPITALUHIDNUMBER',
    'ICDCODEVALUE', 'INCOMECERTIFICATENUMBER',
    'INSURANCECERTIFICATENUMBER',
    'INSURANCEPOLICYHOLDERNAME',
    'INTERESTCHARGEDVALUE', 'INVOICENUMBERVALUE',
    'ITRACKNOWLEDGEMENTNUMBER',
    'KISANCREDITCARDNUMBER', 'LABREPORTNUMBERVALUE',
    'LATEFEEVALUE', 'LEASEAGREEMENTNUMBER',
    'LOANSTATEMENTNUMBER', 'MARRIAGECERTIFICATENUMBER',
    'MEDICINENAMEVALUE', 'MIGRATIONCERTIFICATENUMBER',
    'MINIMUMDUEVALUE', 'MRIREPORTNUMBER',
    'NEXTOFKINNAMEVALUE', 'OLDAGEPENSIONNUMBER',
    'OPERATIONNAMEVALUE', 'ORGANDONORIDNUMBER',
    'OUTSTANDINGAMOUNTVALUE', 'PANDATEOFBIRTH',
    'PANFATHERSNAME', 'PASSPORTFATHERSNAME',
    'PASSPORTMOTHERSNAME', 'PASSPORTSPOUSENAME',
    'PATIENTUHIDNUMBER', 'PAYSLIPNUMBER',
    'PENSIONACCOUNTVALUE', 'PFUANVALUE',
    'PLATELETCOUNTVALUE', 'PMJAYCARDNUMBER',
    'POLLUTIONCERTIFICATENUMBER', 'POSTPRANDIALVALUE',
    'POWEROFATTORNEYNUMBER', 'PRESCRIPTIONIDNUMBER',
    'PROPERTYDOCUMENTNUMBER', 'PURCHASEORDERNUMBER',
    'RATIONCARDHOLDERNAME', 'RBCCOUNTVALUE',
    'REGISTRATIONCERTIFICATENUMBER',
    'RENTAGREEMENTNUMBER', 'RESIDENCECERTIFICATENUMBER',
    'RESPIRATORYRATEVALUE', 'ROUTEPERMITNUMBER',
    'SALARYSLIPNUMBER', 'SALESDEEDNUMBER',
    'SALESORDERNUMBER', 'SCANREPORTNUMBERVALUE',
    'SCHOLARSHIPIDNUMBER', 'SHIPPINGBILLNUMBER',
    'SIBLINGNAMEVALUE', 'SPO2VALUE', 'SPOUSENAMEVALUE',
    'STAFFIDNUMBER', 'STATEMENTDATEVALUE',
    'STUDENTROLLNUMBER', 'SURGERYNAMEVALUE',
    'TDSRETURNFILINGNUMBER', 'TOTALCHOLESTEROLVALUE',
    'TRANSFERCERTIFICATENUMBER', 'TRAVELCARDNUMBER',
    'TRIGLYCERIDEVALUE', 'ULTRASOUNDREPORTNUMBER',
    'UNIVERSITYROLLNUMBER', 'UREAVALUE',
    'URINEREPORTNUMBER', 'VEHICLEOWNERADDRESS',
    'VEHICLEOWNERNAME', 'VEHICLEPERMITNUMBER',
    'VITAMINB12LEVEL', 'VOTERADDRESSVALUE',
    'VOTERAGEVALUE', 'WBCCOUNTVALUE',
    'WIDOWPENSIONNUMBER', 'WILLDOCUMENTNUMBER',
    'XRAYREPORTNUMBER', 'FOO_AADHAARMOBILENUMBER',
    'FOO_B12LEVEL',
]


@pytest.mark.parametrize('key', STEMS)
def test_assignment_next_masked(key):
    assert _masked(key + '=' + V), key


@pytest.mark.parametrize('key', STEMS)
def test_flag_next_masked(key):
    flag = '--' + key.lower().replace('_', '-')
    assert _masked('tool ' + flag + ' ' + V), flag


def test_redact_repeat_next_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)
    for unit, count in (
            ("echo synthetic123 | thunderbird ", 3000),
            ("echo synthetic123 | notion ", 3000),
            ("echo hello | thunderbird ", 3000),
            ("echo synthetic123 > file.txt ", 3000),
            ("echo synthetic123 >&2 ", 3000),
            ("logger synthetic123 ", 3000),
            ("tool --aadhaarmobilenumber synthetic123 ",
             4000),
            ("tool --b12level synthetic123 ", 4000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit


def test_env_next_stems_blocked_gui_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    keep = ["REQUEST_ID", "BUILD_ID", "CI",
            "CARGO_HOME", "JAVA_HOME", "VIRTUAL_ENV",
            "DISPLAY", "LANG", "TERM", "TZ", "SHELL",
            "USER", "LOGNAME", "XAUTHORITY",
            "ICEAUTHORITY", "WAYLAND_DISPLAY",
            "XDG_RUNTIME_DIR"]
    source = {name: "/tmp/x" for name in STEMS + keep}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(
        source=source,
        extra_keep=STEMS + keep + list(GUI_ENV_KEEP))
    for name in STEMS:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = ["X-" + key.title().replace("_", "-")
            for key in STEMS if not key.startswith("FOO_")]
    gone += ["X-Aadhaar-Mobile-Number", "X-B12-Level",
             "X-Blood-Report-Number"]
    keep = ["X-Request-Id", "X-Crpvaluely",
            "Accept", "User-Agent"]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_security_ot_business_compound_labels():
    from friday.safety.web_fetch import (
        literal_ssrf_refusal)
    for label in (
            "ad-admin", "dc-admin", "siem-admin",
            "edr-admin", "xdr-admin", "soar-admin",
            "waf-admin", "ids-admin", "ips-admin",
            "dlp-admin", "casb-admin", "ztna-gateway",
            "sase-admin", "sdwan-admin",
            "jumphost-admin", "tailscale-admin",
            "zerotier-admin", "nebula-admin",
            "headscale-admin", "netbird-admin",
            "elastic-admin", "okta-admin",
            "auth0-admin", "onelogin-admin",
            "ping-admin", "forgerock-admin",
            "cognito-admin", "firebase-admin",
            "s3-admin", "fileserver-admin",
            "nas-admin", "san-admin", "iscsi-admin",
            "nfs-admin", "smb-admin", "printer-admin",
            "camera-admin", "cctv-admin", "nvr-admin",
            "dvr-admin", "pbx-admin", "voip-admin",
            "ups-admin", "pdu-admin", "hvac-admin",
            "bms-admin", "scada-admin", "plc-admin",
            "hmi-admin", "ot-admin", "ics-admin",
            "modbus-admin", "bacnet-admin",
            "helpdesk-admin", "servicedesk-admin",
            "ticketing-admin", "asset-admin",
            "inventory-admin", "employee-admin",
            "finance-admin", "it-admin",
            "k8s-portal", "vault-panel", "hr-portal",
            "office-vpn", "hq-vpn", "branch-vpn",
            "remote-vpn", "ssl-vpn"):
        url = f"http://{label}.example.com/"
        assert literal_ssrf_refusal(url), url
    for url in ("https://8.8.8.8/",
                "https://example.com/",
                "https://siem.example.com/",
                "https://camera.example.com/",
                "https://helpdesk.example.com/",
                "https://docs.example.com/portal",
                "https://portal.example.com/",
                "https://vpn.example.com/"):
        assert literal_ssrf_refusal(url) is None, url


STORES = (
    "acronis", "airvpn", "arq", "astrill", "bacula",
    "bareos", "bazel", "betterbird", "buildah",
    "buildkit", "carbonite", "cinny", "claws",
    "code42", "cohesity", "coin98", "coldcard",
    "commvault", "containerd", "crashplan",
    "cyberghost", "dagger", "datto", "degoo",
    "deltachat", "dino", "dooble", "druva", "egnyte",
    "electrum", "ellipal", "evolution", "filen",
    "fluffychat", "freefilesync", "gajim", "geary",
    "goodsync", "greenwallet", "headscale",
    "hexchat", "hysteria", "icedove", "icedrive",
    "idrive", "imtoken", "internxt", "ipvanish",
    "irssi", "jami", "jitsi", "jottacloud",
    "kaniko", "keystone", "kmail", "koofr",
    "macrium", "mailspring", "metamask",
    "mullvadvpn", "nebula", "nerdctl", "netbird",
    "ngrave", "nheko", "nunchuk", "openvpn",
    "pidgin", "podman", "psiphon", "purevpn",
    "qtox", "quassel", "resilio", "rubrik",
    "safepal", "samourai", "seedsigner",
    "shadowsocks", "simplex", "singbox", "skopeo",
    "spideroak", "sylpheed", "thunderbird",
    "tokenpocket", "torguard", "tox", "tunnelbear",
    "twingate", "urbackup", "v2ray", "veeam",
    "vyprvpn", "weechat", "wireguard", "xray",
    "zerion",
)


def test_launch_linked_store_next_refused(
        tmp_path, monkeypatch):
    from friday.windows.shell import (
        validate_launch_target)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.txt").write_text(
        "x", encoding="utf-8")
    os.symlink(outside, tmp_path / "linkdir")
    monkeypatch.chdir(tmp_path)
    assert validate_launch_target(
        "linkdir/notes.txt") == "linkdir/notes.txt"
    for _i, dirname in enumerate(STORES):
        store = tmp_path / "real" / dirname
        store.mkdir(parents=True)
        (store / "notes.txt").write_text(
            "x", encoding="utf-8")
        link = "link_" + str(_i)
        os.symlink(store, tmp_path / link)
        with pytest.raises(Exception):
            validate_launch_target(f"{link}/notes.txt")


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod30",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_next_forbidden_names():
    bi = _installer()
    stems = [key.lower() for key in STEMS
             if not key.startswith("FOO_")]
    for stem in stems:
        assert bi._forbidden_shipped((stem + ".txt",)), stem
        assert bi._forbidden_shipped(("a." + stem,)), stem
        assert bi._forbidden_shipped(("." + stem, "foo")), stem
    for dirname in STORES:
        assert bi._forbidden_shipped(
            (dirname, "notes.txt")) or \
            bi._forbidden_shipped((dirname + ".txt",)), \
            dirname
    for name in ("notes.txt",
                 "aadhaarmobilenumber-guide.txt",
                 "b12level-guide.txt", "schema.sql",
                 "data.csv", "readme.md", "config.json",
                 "settings.yaml", "signal.txt",
                 "zen.txt"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_newest_store_dirs_forbidden():
    bi = _installer()
    for dirname in ("coin98", "code42", "filen",
                    "tox", "dino", "arq"):
        assert bi._forbidden_shipped(
            (dirname, "notes.txt")), dirname
        assert bi._forbidden_shipped(
            ("." + dirname, "notes.txt")), dirname
        assert bi._forbidden_shipped(
            ("nested", dirname, "notes.txt")), dirname
        assert bi._forbidden_shipped(
            (dirname + ".txt",)), dirname
    for name in ("coin98-guide.txt", "dino-guide.txt",
                 "notes.txt", "readme.md"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [
        b"AGE-SECRET" + b"-KEY-",
        b"sk-" + b"ant-",
        b"sk-" + b"proj-",
        b"gh" + b"p_",
        b"github" + b"_pat_",
        b"gl" + b"pat-",
        b"xo" + b"xb-",
        b"xo" + b"xp-",
        b"AK" + b"IA",
        b"AI" + b"za",
        b"ya" + b"29.",
        b"sk_" + b"live_",
        b"rk_" + b"live_",
        b"wh" + b"sec_",
        b"-----BEGIN SSH2 ENCRYPTED "
        + b"PRIVATE KEY-----",
        b"@cert" + b"-authority",
        b"authorized" + b"_keys",
        b"id_" + b"ed25519",
        b"wallet" + b".dat",
        b'"kdf":"' + b'scrypt"',
        b"xp" + b"rv",
        b"zp" + b"rv",
        b"tp" + b"rv",
        b"KD" + b"BX",
        b"-----BEGIN SEED " + b"PHRASE-----",
        b"-----BEGIN " + b"MNEMONIC-----",
        b"-----BEGIN RECOVERY " + b"PHRASE-----",
        b"-----BEGIN BACKUP " + b"CODES-----",
        b"-----BEGIN TOTP " + b"SECRET-----",
        b"-----BEGIN OTP " + b"SECRET-----",
        b"-----BEGIN API " + b"KEY-----",
        b"-----BEGIN ACCESS " + b"TOKEN-----",
        b"-----BEGIN REFRESH " + b"TOKEN-----",
        b"-----BEGIN SESSION " + b"TOKEN-----",
        b"-----BEGIN BEARER " + b"TOKEN-----",
        b"-----BEGIN " + b"JWT-----",
        b"-----BEGIN " + b"PASSWORD-----",
        b"-----BEGIN " + b"CREDENTIALS-----",
        b"-----BEGIN " + b"SECRET-----",
    ]
    for magic in magics:
        path = tmp_path / "a.jpg"
        path.write_bytes(b"\xff\xd8" + magic
                         + b"\x00" * 200 + b"\xff\xd9")
        assert bi._content_has_secret(path) is True, magic
        path = tmp_path / "a.dat"
        path.write_bytes(magic + b"\x00" * 200)
        assert bi._content_has_secret(path) is True, magic
        assert bi._entry_has_secret(
            "a.dat", magic + b"\x00" * 200, 0) is True, \
            magic
    path = tmp_path / "a.jpg"
    path.write_bytes(b"\xff\xd8" + bytes(
        (i * 167 + 13) % 256 for i in range(65536))
        + b"\xff\xd9")
    assert bi._content_has_secret(path) is False
    path = tmp_path / "notes.txt"
    path.write_bytes(b"hello world\r\nsecond line\r\n")
    assert bi._content_has_secret(path) is False


@pytest.mark.parametrize('query', [
    "apiKey=x", "access-token=x", "client_secret=x",
    "refreshToken=x", "private-key=x",
    "subscriptionKey=x", "csrf_token=x", "otpCode=x",
    "recovery-code=x", "authToken=x", "sessionToken=x",
    "webhookSecret=x", "signing_key=x",
    "page=2&apiKey=x", "encryptionKey=x",
    "master-key=x", "licenseKey=x", "backup_code=x",
    "verificationCode=x", "appSecret=x",
    "consumer_key=x", "sharedSecret=x",
])
def test_credential_query_spellings_detected(query):
    from friday.router.adapter import (
        _credential_query_key)
    assert _credential_query_key(query), query


@pytest.mark.parametrize('query', [
    "page=2", "cursor=abc", "limit=50", "user_id=5",
    "session_id=5", "keyword=keys", "monkey=see",
    "tokenizer=x", "secretary=x", "after=m-a",
])
def test_credential_query_benign_kept(query):
    from friday.router.adapter import (
        _credential_query_key)
    assert not _credential_query_key(query), query


@pytest.mark.parametrize('url', [
    "https://api.example.com/v1/token/abc",
    "https://api.example.com/v1/secret/abc",
    "https://api.example.com/api_key/abc",
    "https://api.example.com/v1;api_key=abc",
    "https://api.example.com/v1;api_key=abc/models",
    "https://api.example.com/v1%3Fapi_key%3Dabc",
    "https://api.example.com/api_key=abc",
    "https://api.example.com/v1/access_token/abc",
    "https://api.example.com/v1/client_secret/abc",
])
def test_base_url_path_credential_refused(url):
    from friday.router.providers import (
        _validate_base_url)
    with pytest.raises(ValueError):
        _validate_base_url(url)


@pytest.mark.parametrize('url', [
    "https://api.example.com/v1",
    "https://api.example.com/auth/v1",
    "https://api.example.com/accounts/123/v1",
    "https://api.example.com/token",
    "https://api.example.com/v1/models",
])
def test_base_url_benign_kept(url):
    from friday.router.providers import (
        _validate_base_url)
    _parsed, host = _validate_base_url(url)
    assert host == "api.example.com"


@pytest.mark.parametrize('haystack,expect', [
    ("robot check", "check"),
    ("unusual traffic", "traffic"),
    ("too many requests", "requests"),
    ("please wait", "wait"),
    ("processing payment", "payment"),
    ("loading payment", "payment"),
    ("authorizing payment", "payment"),
    ("authenticating user", "user"),
    ("verifying account", "account"),
    ("checking status", "status"),
    ("validating input", "input"),
    ("confirming order", "order"),
    ("submitting form", "form"),
    ("uploading file", "file"),
    ("downloading file", "file"),
    ("installing update", "update"),
    ("updating app", "app"),
    ("syncing data", "data"),
    ("connecting server", "server"),
    ("refreshing page", "page"),
    ("redirecting page", "page"),
    ("in queue", "queue"),
    ("on hold", "hold"),
    ("no answer", "answer"),
    ("call dropped", "call"),
    ("network error", "network"),
    ("server error", "server"),
    ("gateway timeout", "gateway"),
    ("bad gateway", "gateway"),
    ("out of stock", "stock"),
    ("sold out", "sold"),
    ("coming soon", "soon"),
    ("cart expired", "cart"),
    ("token expired", "token"),
    ("link expired", "link"),
    ("coupon invalid", "coupon"),
    ("price changed", "price"),
    ("address invalid", "address"),
    ("card declined", "card"),
    ("exceeds limit", "limit"),
    ("delivery unavailable", "delivery"),
    ("region restricted", "region"),
    ("geo blocked", "geo"),
    ("age verification", "age"),
    ("kyc required", "kyc"),
    ("otp required", "otp"),
    ("login required", "login"),
    ("payment required", "payment"),
    ("action required", "action"),
    ("invite only", "invite"),
    ("members only", "members"),
    ("private account", "account"),
    ("suspended account", "account"),
    ("banned account", "account"),
    ("locked account", "account"),
    ("too many attempts", "attempts"),
    ("try later", "later"),
    ("under maintenance", "maintenance"),
    ("scheduled maintenance", "maintenance"),
    ("site down", "site"),
    ("server down", "server"),
    ("connection failed", "connection"),
    ("dns error", "dns"),
    ("ssl error", "ssl"),
    ("security warning", "warning"),
    ("security alert", "alert"),
    ("unusual activity", "activity"),
    ("unauthorized access", "access"),
    ("access revoked", "access"),
    ("token revoked", "token"),
    ("license expired", "license"),
    ("activation required", "activation"),
    ("login failed", "login"),
    ("authentication failed", "authentication"),
    ("upload failed", "upload"),
    ("payment failed", "payment"),
    ("order failed", "order"),
    ("message failed", "message"),
    ("file not found", "file"),
    ("page not found", "page"),
    ("no results", "results"),
    ("empty list", "list"),
])
def test_verifier_false_ok_wall_next(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is False, \
        (haystack, expect)


@pytest.mark.parametrize('haystack,expect', [
    ("message sent successfully", "sent"),
    ("security warning resolved, message sent", "sent"),
    ("alert dismissed, message sent", "sent"),
    ("check passed, message sent", "sent"),
    ("maintenance completed, message sent", "sent"),
    ("outage over, message sent", "sent"),
    ("downtime ended, message sent", "sent"),
    ("account verified, message sent", "sent"),
    ("session reactivated, message sent", "sent"),
    ("connection reinstated, message sent", "sent"),
    ("payment completed successfully", "completed"),
    ("message delivered", "delivered"),
])
def test_verifier_true_ok_kept(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is True, \
        (haystack, expect)


@pytest.mark.parametrize('text', [
    "robot check", "please wait",
    "processing payment", "token expired",
    "kyc required", "suspended account",
    "under maintenance", "login failed",
    "file not found", "out of stock",
    "too many requests", "unusual traffic",
    "gateway timeout", "invite only",
    "age verification", "access revoked",
    "connection failed", "security warning",
])
def test_failure_evidence_wall_next(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is True, text


@pytest.mark.parametrize('text', [
    "sent successfully", "no error",
    "security warning resolved",
    "alert dismissed", "check passed",
    "maintenance completed", "outage over",
    "account verified", "session reactivated",
])
def test_failure_evidence_benign_kept(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is False, text


def _panel(tasks, progress=None, persist=None,
           cursor=None, voice_loop=None):
    return SimpleNamespace(
        tasks=tasks,
        progress=progress or SimpleNamespace(
            kill_all_active=lambda: 0,
            task_error=lambda *a, **k: None,
            active_count=lambda: 0),
        task_ledger=SimpleNamespace(
            record=lambda *a: None),
        persist_inbox=persist or (lambda: True),
        cursor=cursor, voice_loop=voice_loop,
        _inbox_lock=threading.RLock())


@pytest.mark.parametrize('status', [
    "enqueued", "dispatched", "assigned", "claimed",
    "leased", "locked", "on_hold", "deferred",
    "delayed", "backoff", "cooldown", "throttled",
    "rate_limited", "awaiting_input", "awaiting_user",
    "needs_input", "needs_user", "needs_review",
    "needs_check", "input_required", "waiting_input",
    "waiting_user", "approval_pending",
    "pending_approval", "pending_review",
    "pending_check", "awaiting_review",
    "awaiting_check", "in_review", "under_review",
    "analyzing", "building", "checking", "compiling",
    "confirming", "connecting", "converting",
    "deploying", "downloading", "exporting",
    "fetching", "generating", "importing",
    "initializing", "installing", "listening",
    "loading", "planning", "preparing", "publishing",
    "reasoning", "reconnecting", "refreshing",
    "rendering", "restoring", "retrieving",
    "reviewing", "scanning", "searching", "speaking",
    "submitting", "syncing", "thinking", "updating",
    "uploading", "validating", "verifying",
    "backing_up", "calling", "closing", "finishing",
    "shutting_down", "wrapping_up", "stalled",
    "hung", "hanging", "frozen", "deadlocked",
    "spinning", "looping", "takeover", "supervised",
    "manual_control", "human_active", "user_active",
    "staged", "drafted", "composed", "ready_to_send",
    "in_flight", "inflight", "background",
    "foreground", "sleeping", "snoozed",
    "hibernating", "outstanding", "unfinished",
    "incomplete", "retry", "requeued",
    "rescheduled", "postponed", "ringing",
    "tool_calling", "talking",
])
def test_finish_kill_status_spellings_swept(status):
    from friday.kill_control import finish_kill
    tasks = {"t1": SimpleNamespace(
        id="t1", status=status, result="")}
    verdict = finish_kill(_panel(tasks), {"errors": []})
    assert tasks["t1"].status == "killed", status
    assert verdict["cleanup_errors"] == [], status


@pytest.mark.parametrize('status', [
    "successful", "crashed", "aborted", "terminated",
    "stopped", "halted", "timed_out", "timeout",
    "revoked", "withdrawn", "abandoned", "discarded",
    "dropped", "purged", "deleted", "archived",
    "closed", "resolved", "finalized",
    "sealed", "signed", "merged", "replaced",
    "duplicated", "annulled", "voided",
    "invalidated", "solved", "consolidated",
])
def test_finish_kill_terminal_untouched_next(status):
    from friday.kill_control import finish_kill
    tasks = {"t1": SimpleNamespace(
        id="t1", status=status, result="kept")}
    verdict = finish_kill(_panel(tasks), {"errors": []})
    assert tasks["t1"].status == status
    assert tasks["t1"].result == "kept"
    assert verdict["cleanup_errors"] == []


def test_finish_kill_unknown_status_incomplete():
    from friday.kill_control import finish_kill
    tasks = {"t1": SimpleNamespace(
        id="t1", status="zorblax", result="")}
    verdict = finish_kill(_panel(tasks), {"errors": []})
    assert tasks["t1"].status == "zorblax"
    assert any("remained" in e
               for e in verdict["cleanup_errors"])


@pytest.mark.parametrize('attr', [
    "emergency_stop_active", "kill_active",
    "stop_active", "abort_active", "shutdown_active",
    "cancel_active", "halt_active", "pause_active",
    "paused_state", "blocked_state", "disabled_state",
    "engaged_state", "is_disconnected", "is_frozen",
    "is_offline", "is_suspended", "is_unavailable",
    "deadman", "deadman_switch", "deadman_active",
    "watchdog", "watchdog_tripped", "interlock",
    "interlock_tripped", "safety_stop",
    "safety_tripped", "panic", "panic_button",
    "panic_state", "e_stop", "e_stop_active",
    "estop", "lockout", "lockout_active",
    "kill_value", "stop_value", "abort_value",
    "halt_value", "emergency_value", "tripped_value",
])
def test_kill_value_contradictory_spellings_block(attr):
    from friday.kill_control import kill_value_blocked
    assert kill_value_blocked(
        SimpleNamespace(tripped=False,
                        **{attr: True})) is True, attr
    assert kill_value_blocked(
        SimpleNamespace(tripped=False)) is False


def _realtime(perceive, *, user_active=None, killed=None,
              deadline_s=60, backend=None, intent=None):
    from friday.human.realtime import (
        Intent, RealtimeLoop, RecordingBackend)
    backend = backend or RecordingBackend()
    policy = SimpleNamespace(
        decide=lambda frame: intent or Intent(
            keys=("w",), mouse=(10, 20), click=True))
    clock = {"t": 0.0}
    loop = RealtimeLoop(
        perceive=lambda: perceive(clock), backend=backend,
        policy=policy, deadline_s=deadline_s,
        clock=lambda: clock["t"], sleep=lambda s: None,
        user_active=user_active, killed=killed,
        max_frames=5, stale_after=3)
    return loop, backend, clock


def _fresh_won(clock):
    clock["t"] += 0.5
    return {"t": clock["t"], "won": True}


def _fresh_playing(clock):
    clock["t"] += 0.01
    return {"t": clock["t"], "score": 0.5}


@pytest.mark.parametrize('verdict', [
    None, 0, "", [], "false", 0.0,
])
def test_realtime_corrupt_takeover_verdict_yields(
        verdict):
    loop, backend, _ = _realtime(
        _fresh_playing, user_active=lambda: verdict)
    result = loop.run()
    assert result.ok is False
    assert result.yielded is True
    assert backend.events == []


@pytest.mark.parametrize('verdict', [
    None, 0, "", [], "false", 0.0,
])
def test_realtime_corrupt_kill_verdict_blocks(verdict):
    loop, backend, _ = _realtime(
        _fresh_won, killed=lambda: verdict)
    result = loop.run()
    assert result.ok is False
    assert backend.events == []


def test_realtime_exact_false_verdicts_still_ok():
    loop, backend, _ = _realtime(
        _fresh_won, user_active=lambda: False,
        killed=lambda: False)
    result = loop.run()
    assert result.ok is True
    assert backend.events == []


def _surface(**overrides):
    from friday.human.surfaces import DesktopSurface
    kwargs = dict(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [],
        sleeper=lambda seconds: None,
        clock=lambda: 100.0,
        pointer_guard_factory=lambda **kw:
        contextlib.nullcontext(SimpleNamespace(
            evidence="pointer restored")),
        desktop_awareness_enabled=False)
    kwargs.update(overrides)
    return DesktopSurface(**kwargs)


@pytest.mark.parametrize('verdict', [
    None, 0, "", [], "false", 0.0, True,
])
def test_dispatch_corrupt_cancel_verdict_stops_claim(
        verdict):
    from friday.human.surfaces import TaskCancelled
    surface = _surface()
    calls = []
    surface.set_cancel_check(lambda: verdict)
    ctrl = SimpleNamespace(
        invoke=lambda: calls.append("invoke"),
        click_input=lambda: calls.append("click_input"),
        select=lambda: calls.append("select"))
    with pytest.raises(TaskCancelled):
        surface._dispatch_activation(
            ctrl, ("invoke", "click_input", "select"))
    assert calls == []


def test_dispatch_exact_false_cancel_still_dispatches():
    surface = _surface()
    calls = []
    surface.set_cancel_check(lambda: False)
    ctrl = SimpleNamespace(
        invoke=lambda: calls.append("invoke"),
        click_input=lambda: calls.append("click_input"),
        select=lambda: calls.append("select"))
    surface._dispatch_activation(
        ctrl, ("invoke", "click_input", "select"))
    assert calls == ["invoke"]


def test_whisper_absent_tinyasr_only_voice_off():
    root = Path(__file__).resolve().parents[2]
    for base in ("friday", "scripts"):
        for path in (root / base).rglob("*.py"):
            assert "whisper" not in path.read_text(
                encoding="utf-8",
                errors="ignore").lower(), path
    for path in root.glob("requirements*.txt"):
        assert "whisper" not in path.read_text(
            encoding="utf-8", errors="ignore").lower()
    from friday.profile.registry import core_registry
    spec = core_registry().spec("voice.stt_engine")
    assert spec.default == "tinyasr"
    assert tuple(spec.choices) == ("tinyasr",)
    from friday.profile.model import (
        AutonomyLevel, PRESETS)
    for preset in PRESETS.values():
        assert preset["voice_listening"] == \
            AutonomyLevel.OFF
