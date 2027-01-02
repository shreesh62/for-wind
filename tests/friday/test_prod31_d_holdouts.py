"""Prod31 lane D holdouts: security + kill/takeover +
executor-verifier, next ring after prod30-d.

Synthetic fixtures only (split literals, no real
secret), no PC, no voice, no sends. CLI/env/stdin
secret frames next shapes and data-flow sinks,
identity/health/financial stems in every lane, SSRF
compound heads/tails, shell/installer store names
and embedded magics, credential URL tokenisation,
verifier false-ok walls with resolved history kept,
and kill/takeover edges (status morphology,
contradictory attrs, corrupt verdicts). Whisper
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
    "oil -c 'feature={v}'",
    "sash -c 'feature={v}'",
    "Rscript -e \"Sys.setenv(FEATURE='{v}')\"",
    "julia -e 'ENV[\"FEATURE\"] = \"{v}\"'",
    "elvish -c 'set E:FEATURE = {v}'",
    "scala -e 'sys.env += \"FEATURE\" -> \"{v}\"'",
    "echo {v} | webex",
    "echo {v} | briar",
    "echo {v} | simplex-chat",
    "echo {v} | keybase",
    "echo {v} | threema",
    "echo {v} | viber",
    "echo {v} | wechat",
    "echo {v} | kakao",
    "echo {v} | cypher-shell",
    "echo {v} | gcloud storage cp - gs://b/k",
    "echo {v} | azcopy copy - https://x",
    "echo {v} | terraform apply -",
    "printf %s {v} | webex",
    "cat <<< {v} | briar",
    "webex <<< {v}",
    "briar <<EOF\n{v}\nEOF",
    "webex <<EOF\n{v}\nEOF",
    "curl --json '{\"feature\":\"{v}\"}' "
    "https://example.com",
    "curl --json {v} https://example.com",
    "curl -X POST --data-urlencode feature={v} "
    "https://example.com",
    "curl --data-urlencode {v} https://example.com",
    "curl -T {v} https://example.com",
    "curl --upload-file {v} https://example.com",
    "wget --body-data={v} https://example.com",
    "wget --body-file={v} https://example.com",
    "http --header X-Feature:{v} https://example.com",
    "xh --header X-Feature:{v} https://example.com",
    "scp {v} host:/tmp",
    "rsync {v} host:/tmp",
    "wall {v}",
    "xmessage {v}",
    "gxmessage {v}",
    "yad --text={v}",
    "msg * {v}",
    "net send host {v}",
    "espeak {v}",
    "spd-say {v}",
    "say {v}",
    "flite -t {v}",
    "cowsay {v}",
    "figlet {v}",
    "banner {v}",
    "toilet {v}",
    "cat <(echo {v})",
    "cat <(printf %s {v})",
    "tee <(echo {v})",
    "cp <(echo {v}) file",
    "dd if=<(echo {v}) of=file",
    "base64 <(echo {v})",
    "echo {v} 1>&2",
    "echo {v} 2>&1",
    "printf %s {v} 1>&2",
    "env -u X FEATURE={v} cmd",
    "env --unset=X FEATURE={v} cmd",
    "env -u X -i FEATURE={v} cmd",
    "sudo -u user FEATURE={v} cmd",
    "xargs -I{} echo {v}",
    "xargs echo {v}",
    "parallel echo {v} ::: x",
    "parallel -- echo {v}",
    "find . -exec echo {v} \\;",
    "watch echo {v}",
    "entr echo {v}",
    "watchexec echo {v}",
    "set -a; FEATURE={v}",
    "set -o allexport; FEATURE={v}",
    "set -a FEATURE={v}",
    "export -p FEATURE={v}",
])
def test_cli_stdin_next_masked(form):
    assert _masked(form.replace("{v}", V)), form


@pytest.mark.parametrize('text', [
    "oil -c 'feature=enabled'",
    "sash -c 'feature=enabled'",
    "echo hello | webex",
    "echo hello | briar",
    "printf %s hello | webex",
    "webex <<< hello",
    "curl --json hello https://example.com",
    "curl -T hello https://example.com",
    "scp hello host:/tmp",
    "rsync hello host:/tmp",
    "wall hello",
    "yad --text=hello",
    "espeak hello",
    "cowsay hello",
    "cat <(echo hello)",
    "echo hello 1>&2",
    "env -u X FEATURE=enabled cmd",
    "xargs echo hello",
    "set -a; FEATURE=enabled",
    "tool --aadhaarphotovalue-type demo",
    "aadhaarphotovalue_type=demo",
    "tool --hba1cvaluevalue-type demo",
    "hba1cvaluevalue_type=demo",
])
def test_cli_stdin_next_benign_clean(text):
    assert _clean(text), text


STEMS = [
    'AADHAARPHOTOVALUE', 'AADHAARQRVALUE', 'PANPHOTOVALUE', 'PANQRVALUE',
    'PASSPORTPHOTOVALUE', 'PASSPORTQRVALUE', 'VOTERPHOTOVALUE',
    'DRIVINGLICENCEPHOTO', 'BIRTHCERTIFICATEPHOTO',
    'MARRIAGECERTIFICATEPHOTO', 'DEATHCERTIFICATEPHOTO',
    'CASTECERTIFICATEPHOTO', 'INCOMECERTIFICATEPHOTO',
    'DOMICILECERTIFICATEPHOTO', 'RESIDENCECERTIFICATEPHOTO',
    'MIGRATIONCERTIFICATEPHOTO', 'TRANSFERCERTIFICATEPHOTO',
    'CHARACTERCERTIFICATEPHOTO', 'ADOPTIONCERTIFICATEPHOTO',
    'DIVORCEDECREEPHOTO', 'FATHERPHOTOVALUE', 'MOTHERPHOTOVALUE',
    'SPOUSEPHOTOVALUE', 'CHILDPHOTOVALUE', 'GUARDIANPHOTOVALUE',
    'NOMINEEPHOTOVALUE', 'BENEFICIARYPHOTOVALUE', 'EMERGENCYCONTACTPHOTO',
    'NEXTOFKINPHOTO', 'SIBLINGPHOTOVALUE', 'FATHERAADHAARNUMBER',
    'MOTHERAADHAARNUMBER', 'SPOUSEAADHAARNUMBER', 'CHILDAADHAARNUMBER',
    'GUARDIANAADHAARNUMBER', 'NOMINEEAADHAARNUMBER', 'FATHERPANNUMBER',
    'MOTHERPANNUMBER', 'SPOUSEPANNUMBER', 'CHILDPANNUMBER',
    'GUARDIANPANNUMBER', 'NOMINEEPANNUMBER', 'FATHERPASSPORTNUMBER',
    'MOTHERPASSPORTNUMBER', 'SPOUSEPASSPORTNUMBER', 'CHILDPASSPORTNUMBER',
    'FATHERMOBILENUMBER', 'MOTHERMOBILENUMBER', 'SPOUSEMOBILENUMBER',
    'CHILDMOBILENUMBER', 'GUARDIANMOBILENUMBER', 'NOMINEEMOBILENUMBER',
    'FATHEREMAILADDRESS', 'MOTHEREMAILADDRESS', 'SPOUSEEMAILADDRESS',
    'CHILDEMAILADDRESS', 'GUARDIANEMAILADDRESS', 'NOMINEEEMAILADDRESS',
    'FATHERDATEOFBIRTH', 'MOTHERDATEOFBIRTH', 'SPOUSEDATEOFBIRTH',
    'CHILDDATEOFBIRTH', 'GUARDIANDATEOFBIRTH', 'NOMINEEDATEOFBIRTH',
    'FATHERAGEVALUE', 'MOTHERAGEVALUE', 'SPOUSEAGEVALUE', 'CHILDAGEVALUE',
    'HBA1CVALUEVALUE', 'FASTINGINSULINVALUE', 'POSTPRANDIALGLUCOSEVALUE',
    'BLOODSUGARVALUEVALUE', 'BLOODUREAVALUE', 'SODIUMVALUEVALUE',
    'CALCIUMVALUEVALUE', 'PHOSPHORUSVALUE', 'BICARBONATEVALUE',
    'GLOBULINVALUE', 'SGPTVALUE', 'BNPVALUE', 'DDIMERVALUE', 'LIPASEVALUE',
    'TSHVALUEVALUE', 'FREET4VALUE', 'PROLACTINVALUEVALUE',
    'ESTRADIOLVALUE', 'AMHVALUE', 'CORTISOLVALUEVALUE', 'ALDOSTERONEVALUE',
    'INSULINVALUEVALUE', 'GLUCAGONVALUE', 'VITAMINB12VALUEVALUE',
    'IRONVALUEVALUE', 'TRANSFERRINVALUE', 'HOMOCYSTEINEVALUE',
    'HDLVALUEVALUE', 'NONHDLVALUE', 'LIPOPROTEINVALUE', 'RBCVALUEVALUE',
    'HEMATOCRITVALUE', 'LYMPHOCYTEVALUE', 'EOSINOPHILVALUE',
    'RETICULOCYTEVALUE', 'URINEGLUCOSEVALUE', 'URINEPHVALUE',
    'URINERBCVALUE', 'STOOLOCCULTVALUE', 'SPUTUMCULTUREVALUE',
    'URINECULTUREVALUE', 'HIVVALUEVALUE', 'HCVVALUE', 'DENGUENS1VALUE',
    'WIDALVALUE', 'COVIDANTIGENVALUE', 'INFLUENZAVALUE', 'ANAVALUE',
    'RHEUMATOIDFACTORVALUE', 'IGEVALUE', 'IGAVALUE', 'PSAVALUE',
    'CA125VALUE', 'CA153VALUE', 'BANKACCOUNTBALANCEVALUE',
    'CURRENTACCOUNTBALANCEVALUE', 'LOANACCOUNTBALANCEVALUE',
    'DEBITCARDBALANCEVALUE', 'UPIBALANCEVALUE', 'MUTUALFUNDBALANCEVALUE',
    'NPSBALANCEVALUE', 'EPFBALANCEVALUE', 'CARLOANEMIVALUE',
    'EDUCATIONLOANEMIVALUE', 'BUSINESSLOANEMIVALUE',
    'HOMELOANINTERESTVALUE', 'PERSONALLOANINTERESTVALUE',
    'GOLDLOANINTERESTVALUE', 'DEBITCARDLIMITVALUE', 'NEFTLIMITVALUE',
    'IMPSLIMITVALUE', 'POSLIMITVALUE', 'ANNUALSALARYVALUE',
    'GROSSSALARYVALUE', 'TAKEHOMESALARYVALUE', 'BONUSVALUEVALUE',
    'COMMISSIONVALUEVALUE', 'ALLOWANCEVALUEVALUE', 'PFDEDUCTIONVALUE',
    'PROFESSIONALTAXVALUE', 'MAINTENANCEVALUEVALUE', 'WATERBILLVALUE',
    'BROADBANDBILLVALUE', 'DTHBILLVALUE', 'HEALTHPREMIUMVALUE',
    'MOTORPREMIUMVALUE', 'HOMEPREMIUMVALUE', 'TDSVALUEVALUE',
    'ADVANCETAXVALUE', 'INCOMETAXVALUEVALUE', 'STAMPDUTYVALUE',
    'SHAREQUANTITYVALUE', 'MUTUALFUNDNAVVALUE', 'BONDYIELDVALUE',
    'GOLDWEIGHTVALUE', 'PROPERTYPRICEVALUE', 'VEHICLELOANVALUE',
    'STUDENTMARKSVALUE', 'STUDENTCGPAVALUE', 'STUDENTGRADEVALUE',
    'STUDENTATTENDANCEVALUE', 'TUITIONFEESVALUE', 'EXAMFEESVALUE',
    'EMPLOYEEBONUSVALUE', 'EMPLOYEELEAVEVALUE', 'EMPLOYEEGRATUITYVALUE',
    'FOO_AADHAARPHOTOVALUE', 'FOO_HBA1CVALUEVALUE',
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
            ("echo synthetic123 | webex ", 3000),
            ("echo synthetic123 | briar ", 3000),
            ("echo hello | webex ", 3000),
            ("echo synthetic123 1>&2 ", 3000),
            ("wall synthetic123 ", 3000),
            ("xargs echo synthetic123 ", 3000),
            ("tool --aadhaarphotovalue synthetic123 ",
             4000),
            ("tool --hba1cvaluevalue synthetic123 ",
             4000)):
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
    gone += ["X-Aadhaar-Photo-Value",
             "X-Hba1c-Value-Value"]
    keep = ["X-Request-Id", "Accept", "User-Agent"]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_next_compound_labels():
    from friday.safety.web_fetch import (
        literal_ssrf_refusal)
    for label in (
            "tempo-admin", "openshift-admin",
            "kibana-admin", "hadoop-admin",
            "spark-admin", "airflow-admin",
            "dbt-admin", "snowflake-admin",
            "databricks-admin", "tableau-admin",
            "powerbi-admin", "looker-admin",
            "metabase-admin", "superset-admin",
            "redash-admin", "bitbucket-admin",
            "sonar-admin", "vault-admin2",
            "grafana-panel3", "syslog-admin",
            "sharepoint-admin", "teams-admin",
            "slack-admin", "zoom-admin",
            "webex-admin", "zendesk-admin",
            "freshdesk-admin", "kibana-panel",
            "ops-panel", "noc-panel", "soc-panel",
            "company-vpn", "secure-vpn",
            "employee-vpn", "staff-vpn",
            "sslvpn-gateway", "jumpbox-admin",
            "console-admin", "dashboard-admin",
            "portal-admin", "extranet-admin",
            "partner-portal", "vendor-portal",
            "member-portal", "client-portal",
            "oracle-db", "postgres-db", "mysql-db",
            "redis-cache", "mq-admin", "data-plane",
            "container-admin"):
        url = f"http://{label}.example.com/"
        assert literal_ssrf_refusal(url), url
    for url in ("https://8.8.8.8/",
                "https://example.com/",
                "https://tempo.example.com/",
                "https://kibana.example.com/",
                "https://docs.example.com/portal",
                "https://portal.example.com/",
                "https://vpn.example.com/",
                "https://console.example.com/",
                "https://dashboard.example.com/"):
        assert literal_ssrf_refusal(url) is None, url


STORES = [
    'bitbox', 'bitbox02', 'tangem', 'arculus', 'briar', 'viber', 'threema',
    'rocketchat', 'mattermost', 'zulip', 'walletconnect', 'fireblocks',
    'bitgo', 'tutanota', 'tuta', 'fastmail', 'skiff', 'mailfence',
    'zimbra', 'roundcube', 'mailcow', 'dovecot', 'keycloak', 'authentik',
    'authelia', 'zitadel', 'fusionauth', 'casdoor', 'logto', 'clerk',
    'stytch', 'privy', 'gnosis', 'multisig', 'rainbow', 'uniswap', 'aave',
    'lido', 'qbittorrent', 'transmission', 'deluge', 'soulseek', 'tribler',
    'retroshare', 'ricochet', 'mumble', 'teamspeak', 'jellyfin', 'emby',
    'plex', 'kodi', 'stremio', 'popcorntime', 'blockstream', 'coldcardq',
    'jade', 'foundation', 'tangem2', 'arculus2', 'rainbowkit', 'web3auth',
    'torus', 'arcana', 'particle', 'biconomy', 'anchorage',
    'coinbaseprime', 'runbox', 'posteo', 'startmail', 'hushmail',
    'countermail', 'kolab', 'sogo', 'rainloop', 'snappymail', 'cypht',
    'horde', 'mailinabox', 'modoboa', 'stalwart', 'postfix', 'exim',
    'haraka', 'wildduck',
]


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
        "build_installer_prod31",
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
            (dirname, "notes.txt")), dirname
        assert bi._forbidden_shipped(
            ("." + dirname, "notes.txt")), dirname
        assert bi._forbidden_shipped(
            ("nested", dirname, "notes.txt")), dirname
        assert bi._forbidden_shipped(
            (dirname + ".txt",)), dirname
    for name in ("notes.txt",
                 "aadhaarphotovalue-guide.txt",
                 "hba1cvaluevalue-guide.txt",
                 "briar-guide.txt", "tuta-guide.txt",
                 "schema.sql", "data.csv", "readme.md",
                 "config.json", "settings.yaml",
                 "signal.txt", "zen.txt"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [
        b"AS" + b"IA",
        b"gh" + b"o_",
        b"gh" + b"u_",
        b"gh" + b"s_",
        b"gh" + b"r_",
        b"gla" + b"sat-",
        b"xo" + b"xe-",
        b"hf" + b"_",
        b"r8" + b"_",
        b"pplx" + b"-",
        b"xai" + b"-",
        b"gsk" + b"_",
        b"sk-or-" + b"v1-",
        b"cs_" + b"live_",
        b"cs_" + b"test_",
        b"-----BEGIN WALLET" + b"-----",
        b"-----BEGIN KEYSTORE" + b"-----",
        b"-----BEGIN SEED" + b"-----",
        b"-----BEGIN RECOVERY" + b"-----",
        b"-----BEGIN TOTP" + b"-----",
        b"-----BEGIN OTP" + b"-----",
        b"-----BEGIN PASSPHRASE" + b"-----",
        b"-----BEGIN PASSCODE" + b"-----",
        b"-----BEGIN MASTER KEY" + b"-----",
        b"-----BEGIN ENCRYPTION KEY" + b"-----",
        b"-----BEGIN SIGNING KEY" + b"-----",
        b"-----BEGIN PRIVATE TOKEN" + b"-----",
        b"-----BEGIN SECRET KEY" + b"-----",
        b"-----BEGIN API SECRET" + b"-----",
        b"-----BEGIN CLIENT SECRET" + b"-----",
        b"-----BEGIN WEBHOOK SECRET" + b"-----",
        b"-----BEGIN ID TOKEN" + b"-----",
        b"KEEP" + b"ASS",
        b"keystore" + b".json",
        b"UTC" + b"--",
        b'"crypto":{"cipher' + b'"',
        b'"Crypto":{"cipher' + b'"',
        b"aws_secret_" + b"access_key",
        b'"type": "service_' + b'account"',
        b"id_" + b"rsa",
        b"id_" + b"ecdsa",
        b"id_" + b"dsa",
        b"id_" + b"xmss",
        b"SG" + b".",
        b"EAACEdEose0c" + b"BA",
        b"1/" + b"/0",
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
    "passcode=x", "2fa=x", "magicLink=x",
    "magic-link=x", "cookie=x", "webhook=x",
    "webhookUrl=x", "webhook-url=x", "nonce=x",
    "salt=x", "hmac=x", "fingerprint=x", "pem=x",
    "keystore=x", "truststore=x",
    "page=2&passcode=x",
])
def test_credential_query_next_detected(query):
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
    "https://api.example.com/v1/pwd/abc",
    "https://api.example.com/v1/passcode/abc",
    "https://api.example.com/v1/pin/abc",
    "https://api.example.com/v1/otp/abc",
    "https://api.example.com/v1/totp/abc",
    "https://api.example.com/v1/mfa/abc",
    "https://api.example.com/v1/session/abc",
    "https://api.example.com/v1/cookie/abc",
    "https://api.example.com/v1/authorization/abc",
    "https://api.example.com/v1/webhook/abc",
    "https://api.example.com/v1/signature/abc",
    "https://api.example.com/v1/hmac/abc",
    "https://api.example.com/v1/private/abc",
    "https://api.example.com/v1/key/abc",
    "https://api.example.com/v1/access-key/abc",
    "https://api.example.com/v1/secret-key/abc",
    "https://api.example.com/v1/private-key/abc",
    "https://api.example.com/v1/session-token/abc",
    "https://api.example.com/v1/refresh-token/abc",
    "https://api.example.com/v1/auth-token/abc",
    "https://api.example.com/v1;pwd=abc",
    "https://api.example.com/v1%3Fpwd%3Dabc",
    "https://api.example.com/pwd=abc",
])
def test_base_url_path_credential_next_refused(url):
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


WALL_PAIRS = [
    ("are you a robot", "robot"),
    ("automated traffic", "traffic"),
    ("account flagged", "flagged"),
    ("account disabled", "disabled"),
    ("account deleted", "deleted"),
    ("session invalid", "invalid"),
    ("session timeout", "timeout"),
    ("request rejected", "rejected"),
    ("request denied", "denied"),
    ("password expired", "expired"),
    ("document verification", "verification"),
    ("address verification", "verification"),
    ("payment pending", "payment"),
    ("payment processing", "payment"),
    ("payment rejected", "rejected"),
    ("card expired", "expired"),
    ("card invalid", "invalid"),
    ("card blocked", "blocked"),
    ("bank declined", "declined"),
    ("transaction pending", "transaction"),
    ("order cancelled", "cancelled"),
    ("order canceled", "canceled"),
    ("order rejected", "rejected"),
    ("order pending", "order"),
    ("booking cancelled", "cancelled"),
    ("ticket unavailable", "unavailable"),
    ("seat unavailable", "unavailable"),
    ("room unavailable", "unavailable"),
    ("item unavailable", "unavailable"),
    ("product unavailable", "unavailable"),
    ("currently unavailable", "unavailable"),
    ("upload pending", "upload"),
    ("upload rejected", "rejected"),
    ("unsupported file", "file"),
    ("corrupted file", "file"),
    ("virus detected", "detected"),
    ("malware detected", "detected"),
    ("spam detected", "detected"),
    ("message blocked", "blocked"),
    ("message rejected", "rejected"),
    ("message undelivered", "undelivered"),
    ("email bounced", "bounced"),
    ("recipient invalid", "invalid"),
    ("no such user", "user"),
    ("otp expired", "expired"),
    ("link invalid", "invalid"),
    ("deal expired", "expired"),
    ("connection interrupted", "interrupted"),
    ("network unavailable", "unavailable"),
    ("dns resolution failed", "dns"),
    ("certificate expired", "expired"),
    ("certificate invalid", "invalid"),
    ("ssl handshake failed", "ssl"),
    ("tls error", "tls"),
    ("proxy error", "proxy"),
    ("upstream error", "upstream"),
    ("unexpected error", "unexpected"),
    ("unknown error", "unknown"),
    ("please retry", "retry"),
    ("too many login attempts", "attempts"),
    ("security verification", "verification"),
    ("challenge required", "required"),
    ("scheduled downtime", "downtime"),
    ("service interruption", "interruption"),
    ("partial outage", "outage"),
    ("major outage", "outage"),
    ("system down", "down"),
    ("app crashed", "crashed"),
    ("page crashed", "crashed"),
    ("form error", "form"),
    ("validation error", "validation"),
    ("missing field", "field"),
    ("waiting for approval", "approval"),
    ("approval pending", "approval"),
    ("review pending", "review"),
    ("confirmation pending", "confirmation"),
    ("payment awaiting", "payment"),
    ("in progress", "progress"),
    ("still processing", "still"),
    ("still loading", "loading"),
    ("please hold", "hold"),
    ("window closed", "closed"),
    ("tab closed", "closed"),
    ("ad blocker detected", "detected"),
    ("cookies disabled", "disabled"),
    ("javascript disabled", "disabled"),
    ("unsupported browser", "browser"),
    ("update required", "required"),
    ("version outdated", "outdated"),
    ("verify you are human", "human"),
    ("suspicious activity", "activity"),
    ("not authorized", "authorized"),
    ("not authenticated", "authenticated"),
    ("password reset required", "required"),
    ("verification code required", "required"),
    ("insufficient balance", "balance"),
    ("not available", "available"),
    ("no availability", "availability"),
    ("file type not supported", "supported"),
    ("no internet", "internet"),
    ("temporarily locked", "locked"),
    ("website down", "down"),
    ("required field", "field"),
    ("already cancelled", "cancelled"),
    ("awaiting confirmation", "confirmation"),
    ("awaiting payment", "payment"),
    ("do not close", "close"),
    ("do not refresh", "refresh"),
    ("browser not supported", "supported"),
    ("upgrade required", "required"),
]


@pytest.mark.parametrize('haystack,expect', WALL_PAIRS)
def test_verifier_false_ok_wall_next(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is False, \
        (haystack, expect)


@pytest.mark.parametrize('haystack,expect', [
    ("message sent successfully", "sent"),
    ("flag removed, message sent", "sent"),
    ("restriction lifted, message sent", "sent"),
    ("block lifted, message sent", "sent"),
    ("suspension lifted, message sent", "sent"),
    ("hold released, message sent", "sent"),
    ("queue cleared, message sent", "sent"),
    ("challenge passed, message sent", "sent"),
    ("verification completed, message sent", "sent"),
    ("outage cleared, message sent", "sent"),
    ("failure recovered, message sent", "sent"),
    ("incident resolved, message sent", "sent"),
    ("security warning resolved, message sent", "sent"),
    ("message delivered", "delivered"),
])
def test_verifier_true_ok_kept(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is True, \
        (haystack, expect)


@pytest.mark.parametrize(
    'text', [pair[0] for pair in WALL_PAIRS])
def test_failure_evidence_wall_next(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is True, text


@pytest.mark.parametrize('text', [
    "sent successfully", "no error",
    "flag removed", "restriction lifted",
    "block lifted", "suspension lifted",
    "hold released", "queue cleared",
    "challenge passed", "verification completed",
    "outage cleared", "failure recovered",
    "incident resolved",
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
    "admitted", "accepted", "acknowledged",
    "allocated", "armed", "awaiting_callback",
    "awaiting_confirmation", "awaiting_response",
    "awaiting_result", "backing_up", "booting",
    "buffering", "busy_waiting", "callback_pending",
    "cancelling_task", "catching_up",
    "checkpointing", "claiming", "cleaning_up",
    "committing", "compiling_code", "composing",
    "computing", "connecting_to_server",
    "continuing", "coordinating", "copying",
    "crawling", "creating", "decoding",
    "decrypting", "delivering", "deploying_app",
    "detecting", "dialing", "dispatching",
    "distributing", "editing", "encoding",
    "encrypting", "evaluating", "expanding",
    "extracting", "finalizing", "flushing",
    "formatting", "forwarding", "gathering",
    "handshaking", "holding", "indexing",
    "inspecting", "interacting", "invoking",
    "joining", "launching", "linking", "live",
    "logging_in", "migrating", "monitoring",
    "moving", "negotiating", "observing",
    "opening", "operating", "orchestrating",
    "patching", "playing", "polling", "posting",
    "prechecking", "preparing_data", "probing",
    "profiling", "prompting", "publishing_post",
    "pulling", "pushing", "querying", "reading",
    "rebuilding", "receiving", "recording",
    "redirecting", "registering", "reloading",
    "removing", "renaming", "repairing",
    "replaying", "requesting", "resolving",
    "responding", "retry_pending", "rolling_back",
    "rotating", "routing", "saving", "scheduling",
    "selecting", "sending", "serving",
    "setting_up", "signing_in", "simulating",
    "sorting", "spawning", "starting_up",
    "streaming", "summarizing", "supervising",
    "switching", "taking_over", "tearing_down",
    "testing", "tracking", "training",
    "transcribing", "transferring", "transforming",
    "translating", "transmitting", "typing",
    "uninstalling", "unpacking", "upgrading",
    "validating_input", "verifying_identity",
    "warming_up", "watching", "writing", "yielded",
    "yielding", "user_takeover", "human_takeover",
    "manual_override", "override_active",
    "intervention", "intervening",
    "attention_needed", "action_needed",
    "confirmation_needed", "credential_needed",
    "login_needed", "otp_needed", "captcha_needed",
    "approval_needed", "choice_needed",
    "input_needed", "review_needed",
])
def test_finish_kill_status_next_swept(status):
    from friday.kill_control import finish_kill
    tasks = {"t1": SimpleNamespace(
        id="t1", status=status, result="")}
    verdict = finish_kill(_panel(tasks), {"errors": []})
    assert tasks["t1"].status == "killed", status
    assert verdict["cleanup_errors"] == [], status


@pytest.mark.parametrize('status', [
    "accomplished", "achieved", "answered",
    "applied", "attained", "authorised",
    "authorized", "billed", "booked", "bought",
    "built", "charged", "checked", "cleared",
    "committed", "confirmed", "created",
    "delivered", "deployed", "downloaded",
    "emailed", "exported", "filed", "granted",
    "imported", "installed", "issued", "launched",
    "logged_in", "messaged", "notified", "opened",
    "ordered", "paid", "posted", "printed",
    "published", "purchased", "refunded",
    "registered", "removed", "repaired", "replied",
    "reported", "reserved", "restored", "saved",
    "scheduled_done", "sent", "served", "settled",
    "shipped", "submitted", "synced", "transferred",
    "uninstalled", "updated", "upgraded",
    "uploaded", "verified", "waived", "written",
    "lapsed", "forfeited", "surrendered",
    "relinquished", "rescinded", "retracted",
    "overturned", "quashed", "vacated", "nullified",
    "disqualified", "ineligible",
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
    "is_aborted", "is_shutdown", "is_terminating",
    "is_stopping", "is_cancelling", "is_canceling",
    "is_pausing", "is_blocking", "is_locked",
    "is_locked_out", "stop_flag", "abort_flag",
    "cancel_flag", "halt_flag", "pause_flag",
    "shutdown_flag", "emergency_flag",
    "kill_requested", "halt_requested",
    "pause_requested", "terminate_requested",
    "kill_pending", "stop_pending", "abort_pending",
    "cancel_pending", "halt_pending",
    "shutdown_pending", "emergency_mode",
    "panic_mode", "failsafe", "failsafe_active",
    "fail_safe", "guard_active", "guard_tripped",
    "safety_active", "safety_engaged",
    "interlock_active", "interlock_engaged",
    "lockout_engaged", "deadman_engaged",
    "watchdog_active", "watchdog_engaged",
    "kill_engaged", "stop_engaged", "abort_engaged",
    "halt_engaged", "pause_engaged",
    "shutdown_engaged", "cancel_engaged",
    "emergency_engaged", "kill_latched",
    "stop_latched", "emergency_latched", "latched",
    "is_latched", "fuse_blown", "circuit_open",
    "breaker_open", "breaker_tripped", "cutoff",
    "cut_off", "power_cut", "is_cut_off",
    "inhibited", "inhibit", "inhibit_active",
    "is_inhibited", "quarantined", "is_quarantined",
    "isolated", "is_isolated", "offline_state",
    "disconnected_state", "suspended_state",
    "unavailable_state", "frozen_state",
    "halted_state", "stopped_state",
    "cancelled_state", "canceled_state",
    "aborted_state", "terminated_state",
    "killed_state", "blocked_value",
    "disabled_value", "engaged_value",
    "paused_value", "locked_value", "frozen_value",
    "offline_value", "suspended_value",
])
def test_kill_value_contradictory_next_block(attr):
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
    {}, {"ok": False}, object(), float("nan"),
    "no", "off", b"false", (False,), {False},
    1, "yes", True, -1,
])
def test_realtime_corrupt_takeover_next_yields(
        verdict):
    loop, backend, _ = _realtime(
        _fresh_playing, user_active=lambda: verdict)
    result = loop.run()
    assert result.ok is False
    assert result.yielded is True
    assert backend.events == []


@pytest.mark.parametrize('verdict', [
    {}, {"ok": False}, object(), float("nan"),
    "no", "off", b"false", (False,), {False},
    1, "yes", True, -1,
])
def test_realtime_corrupt_kill_next_blocks(verdict):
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
    {}, {"ok": False}, object(), float("nan"),
    "no", "off", b"false", (False,), {False},
    1, "yes", True, -1,
])
def test_dispatch_corrupt_cancel_next_stops_claim(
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
