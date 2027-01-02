"""Prod29 lane D holdouts: security + kill/takeover +
executor-verifier, next ring after prod28-d.

Synthetic fixtures only (split literals, no real
secret), no PC, no voice, no sends. CLI/env/stdin
secret frames next shapes and data-flow sinks,
identity/health/financial stems in every lane, SSRF
platform/business compound labels, shell/installer
store names and embedded magics, verifier false-ok
walls, recipient contact-label/handle/phone/glued
shapes, and kill/takeover edges (status spellings,
unknown remainder, preview-cancel failure still
cuts audio, stale-frame win, raising stop checks,
unknown pointer/abort, cancel during a successful
dispatch rung). Whisper absent, TinyASR-only,
voice OFF.
"""
import contextlib
import dataclasses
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
    "luajit -e 'feature=\"{v}\"'",
    "ghci -e 'let feature=\"{v}\"'",
    "dart -e 'var feature=\"{v}\";'",
    "nim e 'let feature=\"{v}\"'",
    "expect -c 'set feature \"{v}\"'",
    "gawk 'BEGIN{{feature=\"{v}\"}}'",
    "mawk 'BEGIN{{feature=\"{v}\"}}'",
    "nawk 'BEGIN{{feature=\"{v}\"}}'",
    "awk 'BEGIN{{feature=\"{v}\"}}'",
    "yq --arg feature {v} . file",
    "xonsh -c '$FEATURE=\"{v}\"'",
    "os.environ['FEATURE']='{v}'",
    "process.env.FEATURE='{v}'",
    "System.setProperty(\"feature\",\"{v}\")",
    "[Environment]::SetEnvironmentVariable('FEATURE','{v}')",
    "putenv(\"FEATURE={v}\")",
    "setenv(\"FEATURE\",\"{v}\",1)",
    "os.Setenv(\"FEATURE\",\"{v}\")",
    "env::set_var(\"FEATURE\",\"{v}\")",
    "ENV['FEATURE']='{v}'",
    "ENV[\"FEATURE\"]=\"{v}\"",
    "$ENV{{FEATURE}}=\"{v}\"",
    "echo {v} | alot",
    "echo {v} | meli",
    "echo {v} | himalaya",
    "echo {v} | vdirsyncer",
    "echo {v} | astroid",
    "echo {v} | dma",
    "echo {v} | obsidian",
    "echo {v} | logseq",
    "echo {v} | typora",
    "echo {v} | marktext",
    "echo {v} | ghostwriter",
    "echo {v} | abiword",
    "echo {v} | libreoffice",
    "echo {v} | geany",
    "echo {v} | bluefish",
    "echo {v} | brackets",
    "echo {v} | pulsar",
    "echo {v} | lapce",
    "echo {v} | joe",
    "echo {v} | jed",
    "echo {v} | mg",
    "echo {v} | pico",
    "echo {v} | sublime",
    "echo {v} | mate",
    "echo {v} | bbedit",
    "echo {v} | notepad",
    "echo {v} | wordpad",
    "echo {v} | kwrite",
    "printf %s {v} | alot",
    "cat <<< {v} | obsidian",
    "alot <<< {v}",
    "obsidian <<EOF\n{v}\nEOF",
    "echo {v} |& alot",
    "echo {v} |& obsidian",
    "echo {v} >> file.txt",
    "printf %s {v} >> notes.md",
    "diff <(echo {v}) file",
    "sort <(echo {v})",
    "grep x <(echo {v})",
    "while read x; do echo $x; done <<< {v}",
    "mapfile -t x <<< {v}",
    "readarray -t x <<< {v}",
    "printf -v x %s {v}",
    "echo {v} | while read x; do echo $x; done",
    "curl -d {v} https://example.com",
    "curl --data {v} https://example.com",
    "wget --post-data={v} https://example.com",
    "git commit -m {v}",
    "git tag -a v1 -m {v}",
    "signal-cli send -m {v} bob",
    "telegram-send {v}",
    "slack chat post {v}",
    "discord webhook {v}",
    "doas tool <<< {v}",
])
def test_cli_stdin_next_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize('text', [
    "luajit -e 'feature=\"enabled\"'",
    "ghci -e 'let feature=\"enabled\"'",
    "expect -c 'set feature \"enabled\"'",
    "gawk 'BEGIN{{feature=\"enabled\"}}'",
    "yq --arg feature enabled . file",
    "os.environ['FEATURE']='enabled'",
    "process.env.FEATURE='enabled'",
    "echo hello | alot",
    "echo hello | obsidian",
    "echo hello |& alot",
    "echo hello >> file.txt",
    "printf %s hello >> notes.md",
    "diff <(echo hello) file",
    "sort <(echo hello)",
    "while read x; do echo $x; done <<< hello",
    "mapfile -t x <<< hello",
    "printf -v x %s hello",
    "curl -d hello https://example.com",
    "wget --post-data=hello https://example.com",
    "git commit -m hello",
    "git tag -a v1 -m hello",
    "signal-cli send -m hello bob",
    "telegram-send hello",
    "doas tool <<< hello",
    "tool --passportissuedate-type demo",
    "passportissuedate_type=demo",
    "tool --ldllevel-type demo",
    "ldllevel_type=demo",
])
def test_cli_stdin_next_benign_clean(text):
    assert _clean(text), text


STEMS = [
    'PASSPORTISSUEDATE', 'PASSPORTISSUEPLACE',
    'VISACATEGORY', 'VISASPONSORNAME',
    'RESIDENCEADDRESSVALUE', 'TEMPORARYADDRESS',
    'NATIVEPLACE', 'ANCESTRALVILLAGE', 'FAMILYORIGIN',
    'TRIBENAME', 'CLANNAME', 'SUBCASTENAME',
    'RELIGIONNAME', 'DENOMINATIONNAME', 'PARISHNAME',
    'MEMBERSHIPNUMBER', 'VOTERCARDNUMBER',
    'ELECTIONIDNUMBER', 'RATIONCARDNUMBER',
    'AYUSHMANCARDNUMBER', 'ABHANUMBER',
    'HEALTHIDNUMBER', 'BLOODPRESSUREDIASTOLIC',
    'BLOODPRESSURESYSTOLIC', 'PULSERATEVALUE',
    'BODYWEIGHTVALUE', 'BODYHEIGHTVALUE',
    'WAISTCIRCUMFERENCE', 'HIPCIRCUMFERENCE',
    'LDLLEVEL', 'HDLLEVEL', 'URICACIDLEVEL',
    'BILIRUBINLEVEL', 'ALBUMINLEVEL', 'CALCIUMLEVEL',
    'SODIUMLEVEL', 'POTASSIUMLEVEL', 'MAGNESIUMLEVEL',
    'IRONLEVEL', 'TSHLEVEL', 'HCGLEVEL',
    'PROLACTINLEVEL', 'ESTROGENLEVEL',
    'PROGESTERONELEVEL', 'SPERMCOUNTVALUE',
    'PAPSMEARRESULT', 'MAMMOGRAMRESULT',
    'COLONOSCOPYRESULT', 'ENDOSCOPYRESULT',
    'ULTRASOUNDRESULT', 'XRAYRESULT', 'CTSCANRESULT',
    'MRISCANRESULT', 'ECGRESULT', 'EEGRESULT',
    'SPIROMETRYRESULT', 'AUDIOMETRYRESULT',
    'ALLERGYTESTRESULT', 'BLOODCULTURERESULT',
    'URINECULTURERESULT', 'DENGUETESTRESULT',
    'MALARIATESTRESULT', 'HIVTESTRESULT',
    'HPVTESTRESULT', 'VACCINEBATCHNUMBER',
    'DOCTORREGISTRATIONNUMBER',
    'HOSPITALREGISTRATIONNUMBER',
    'INSURANCECLAIMAMOUNT', 'CLAIMSETTLEMENTAMOUNT',
    'PREMIUMPAIDAMOUNT', 'POLICYRENEWALDATE',
    'SUMINSUREDVALUE', 'LOANINTERESTRATE',
    'EMIDUEDATE', 'CREDITCARDEXPIRYDATE',
    'DEBITCARDEXPIRYDATE', 'CARDHOLDERNAMEVALUE',
    'CVVNUMBERVALUE', 'PINNUMBERVALUE',
    'OTPNUMBERVALUE', 'BANKBRANCHNAME',
    'BANKBRANCHCODE', 'ACCOUNTOPENINGDATE',
    'NOMINEERELATION', 'SALARYACCOUNTNUMBER',
    'CURRENTACCOUNTNUMBER', 'SAVINGSACCOUNTNUMBER',
    'NROACCOUNTNUMBER', 'NREACCOUNTNUMBER',
    'LOANAGREEMENTNUMBER', 'MORTGAGEDEEDNUMBER',
    'PROPERTYREGISTRATIONNUMBER', 'KHATANUMBERVALUE',
    'PLOTNUMBERVALUE', 'FLATNUMBERVALUE',
    'ELECTRICITYCONSUMERNUMBER', 'GASCONSUMERNUMBER',
    'BROADBANDACCOUNTNUMBER', 'DTHACCOUNTNUMBER',
    'VEHICLEINSURANCENUMBER', 'DRIVINGLICENCEEXPIRY',
    'AADHAARVIDNUMBER', 'VIRTUALIDNUMBER',
    'MASKEDAADHAARNUMBER', 'FOO_PASSPORTISSUEDATE',
    'FOO_LDLLEVEL',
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
            ("echo synthetic123 | alot ", 3000),
            ("echo synthetic123 | obsidian ", 3000),
            ("echo hello | alot ", 3000),
            ("echo synthetic123 >> file.txt ", 3000),
            ("git commit -m synthetic123 ", 3000),
            ("tool --passportissuedate synthetic123 ",
             4000),
            ("tool --ldllevel synthetic123 ", 4000)):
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
    gone += ["X-Passport-Issue-Date", "X-Ldl-Level",
             "X-Blood-Pressure-Systolic"]
    keep = ["X-Request-Id", "X-Passportissuedately",
            "Accept", "User-Agent"]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_platform_business_compound_labels():
    from friday.safety.web_fetch import (
        literal_ssrf_refusal)
    for label in (
            "k8s-api", "k8s-admin", "mesos-admin",
            "pki-api", "pki-admin", "ca-admin",
            "ca-console", "snmp-admin", "ipmi-admin",
            "ilo-admin", "idrac-admin", "redfish-admin",
            "bmc-admin", "firmware-admin",
            "router-admin", "switch-admin",
            "firewall-admin", "gateway-admin",
            "proxy-admin", "proxy-console",
            "cache-admin", "queue-admin",
            "broker-admin", "registry-admin",
            "registry-console", "artifact-admin",
            "build-admin", "ci-admin", "cd-admin",
            "deploy-admin", "release-admin",
            "backup-admin", "backup-console",
            "storage-admin", "storage-console",
            "sql-admin", "nosql-admin", "search-admin",
            "index-admin", "log-admin", "metrics-admin",
            "trace-admin", "alert-admin",
            "monitor-admin", "health-admin",
            "status-admin", "debug-api",
            "debug-console", "debug-admin",
            "devops-admin", "sre-admin",
            "platform-admin", "infra-admin",
            "infrastructure-admin", "network-admin",
            "security-admin", "security-console",
            "compliance-admin", "audit-admin",
            "billing-admin", "payment-admin",
            "finance-admin", "hr-admin",
            "payroll-admin", "crm-admin", "erp-admin",
            "sap-admin", "oracle-admin",
            "salesforce-admin", "workday-admin",
            "servicenow-admin", "jira-admin",
            "confluence-admin", "wiki-admin",
            "docs-admin", "mail-admin",
            "exchange-admin", "smtp-admin",
            "imap-admin", "pop3-admin", "dns-admin",
            "dhcp-admin", "ntp-admin", "ftp-admin",
            "sftp-admin", "ssh-gateway", "ssh-console",
            "rdp-gateway", "rdp-console",
            "vnc-gateway", "vnc-console",
            "citrix-gateway", "vmware-admin",
            "esxi-admin", "hyperv-admin", "aws-admin",
            "azure-admin", "gcp-admin", "cloud-admin",
            "tenant-admin", "customer-admin",
            "user-admin", "account-admin", "org-admin",
            "organization-admin", "workspace-admin",
            "project-admin", "team-admin",
            "group-admin", "role-admin",
            "permission-admin", "policy-admin",
            "access-admin", "session-admin",
            "cookie-admin", "jwt-admin",
            "oauth2-admin", "openid-admin"):
        url = f"http://{label}.example.com/"
        assert literal_ssrf_refusal(url), url
    for url in ("https://8.8.8.8/",
                "https://example.com/",
                "https://docs.example.com/vault",
                "https://vault.example.com/",
                "https://auth.example.com/",
                "https://admin.example.com/",
                "https://internal.example.com/",
                "https://gateway.example.com/",
                "https://console.example.com/",
                "https://api.example.com/",
                "https://k8s.example.com/",
                "https://hr.example.com/"):
        assert literal_ssrf_refusal(url) is None, url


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
    for _i, dirname in enumerate((
            "konqueror", "vieb", "min", "browseros",
            "ungoogled", "iridium", "slimjet",
            "operagx", "yandex", "whale", "coccoc",
            "maxthon", "qqbrowser", "steamguard",
            "ledgerlive", "trezorsuite", "coinbase",
            "binance", "kraken", "gemini", "bitfinex",
            "kucoin", "okx", "bybit", "bitget",
            "gateio", "huobi", "mexc", "wasabi",
            "sparrow", "specter", "bluewallet", "muun",
            "phoenix", "zeus", "breez", "strongswan",
            "openconnect", "globalprotect",
            "anyconnect", "forticlient", "citrix",
            "vmware", "virtualbox", "hyperv",
            "proxmox", "qemu", "kubernetes",
            "minikube", "rancher", "openshift",
            "nomad", "consul", "terraform", "ansible",
            "jenkins", "gitlab", "github", "bitbucket",
            "gitea", "forgejo", "keybase", "signal",
            "telegram", "whatsapp", "discord", "slack",
            "teams", "zoom", "element", "matrix",
            "threema", "briar", "tor", "dropbox",
            "googledrive", "onedrive", "icloud",
            "mega", "pcloud", "tresorit", "backblaze",
            "duplicati", "duplicacy", "borgbackup")):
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
        "build_installer_prod29",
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
    for dirname in ("konqueror", "browseros",
                    "ungoogled", "operagx", "yandex",
                    "steamguard", "ledgerlive",
                    "coinbase", "binance", "kraken",
                    "wasabi", "sparrow", "bluewallet",
                    "strongswan", "globalprotect",
                    "forticlient", "virtualbox",
                    "hyperv", "proxmox", "kubernetes",
                    "minikube", "rancher", "openshift",
                    "terraform", "ansible", "jenkins",
                    "gitlab", "bitbucket", "gitea",
                    "forgejo", "keybase", "dropbox",
                    "googledrive", "onedrive", "icloud",
                    "pcloud", "tresorit", "backblaze",
                    "duplicati", "borgbackup"):
        assert bi._forbidden_shipped(
            (dirname, "notes.txt")) or \
            bi._forbidden_shipped((dirname + ".txt",)), \
            dirname
    for name in ("notes.txt",
                 "passportissuedate-guide.txt",
                 "ldllevel-guide.txt", "schema.sql",
                 "data.csv", "readme.md", "config.json",
                 "settings.yaml", "signal.txt",
                 "zen.txt"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [
        b"Standard Jet DB",
        b"n+1\x00",
        b"ni1\x00",
        b"PXR-USDC",
        b"Ogawa",
        b"-----BEGIN AGE ENCRYPTED FILE-----",
        b"vault:v1:",
        b"totp://",
        b"hotp://",
        b"authy://",
        b"bitcoin:",
        b"ethereum:",
        b"solana:",
        b"monero:",
        b"lightning:",
        b"ENC[AES256_GCM",
        b"spiffe://",
        b"untrusted comment:",
        b"trusted comment:",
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


@pytest.mark.parametrize('haystack,expect', [
    ("enter otp to continue", "continue"),
    ("verify your identity", "verify"),
    ("confirm your password", "confirm"),
    ("are you human", "human"),
    ("suspicious login attempt", "login"),
    ("permission denied", "denied"),
    ("access denied", "denied"),
    ("access forbidden", "access"),
    ("user blocked you", "blocked"),
    ("account restricted", "account"),
    ("account deactivated", "account"),
    ("temporarily unavailable", "unavailable"),
    ("service unavailable", "unavailable"),
    ("internal error", "internal"),
    ("something went wrong", "wrong"),
    ("please try again", "again"),
    ("try again", "again"),
    ("awaiting approval", "approval"),
    ("pending approval", "approval"),
    ("message sending", "message"),
    ("sending message", "message"),
    ("file uploading", "file"),
    ("draft message", "message"),
    ("scheduled message", "message"),
    ("sent later", "sent"),
    ("sent maybe", "sent"),
    ("looks like it sent", "sent"),
    ("not sure if sent", "sent"),
    ("cannot confirm sent", "sent"),
    ("unable to verify sent", "sent"),
    ("empty inbox", "inbox"),
    ("connection timed out", "connection"),
    ("request timed out", "request"),
    ("request timeout", "request"),
    ("offline mode", "offline"),
    ("you are offline", "offline"),
    ("mixed content blocked", "blocked"),
    ("popup blocked", "blocked"),
    ("download blocked", "blocked"),
    ("file too large", "file"),
    ("file type not supported", "file"),
    ("username taken", "username"),
    ("already exists", "exists"),
    ("duplicate entry", "duplicate"),
    ("limit reached", "limit"),
    ("maximum reached", "maximum"),
    ("quota full", "quota"),
    ("storage full", "storage"),
    ("disk full", "disk"),
    ("memory full", "memory"),
    ("low balance", "balance"),
    ("balance low", "balance"),
    ("password incorrect", "password"),
    ("incorrect password", "password"),
    ("code incorrect", "code"),
])
def test_verifier_false_ok_wall_next(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is False, \
        (haystack, expect)


@pytest.mark.parametrize('haystack,expect', [
    ("message sent successfully", "sent"),
    ("otp verified, message sent", "sent"),
    ("error resolved, message sent", "sent"),
    ("captcha solved, message sent", "sent"),
    ("session restored, message sent", "sent"),
    ("connection restored, message sent", "sent"),
    ("retry succeeded, message sent", "sent"),
    ("account unlocked, message sent", "sent"),
    ("return pickup scheduled for tomorrow", "pickup"),
    ("scheduled pickup", "pickup"),
    ("refund initiated", "refund"),
    ("payment completed successfully", "completed"),
    ("message delivered", "delivered"),
    ("upload complete", "complete"),
])
def test_verifier_true_ok_kept(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is True, \
        (haystack, expect)


@pytest.mark.parametrize('text', [
    "enter otp to continue",
    "verify your identity",
    "permission denied",
    "payment declined",
    "account restricted",
    "service unavailable",
    "something went wrong",
    "pending approval",
    "message queued",
    "you are offline",
    "invalid email",
    "limit reached",
    "storage full",
    "card expired",
    "otp expired",
    "wrong otp",
    "try again",
    "awaiting approval",
    "connection timed out",
    "username taken",
    "duplicate entry",
    "low balance",
    "password incorrect",
    "empty inbox",
])
def test_failure_evidence_wall_next(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is True, text


@pytest.mark.parametrize('text', [
    "sent successfully", "no error",
    "error resolved", "captcha solved",
    "session restored", "connection restored",
    "retry succeeded", "account unlocked",
    "refund initiated", "return pickup scheduled",
])
def test_failure_evidence_benign_kept(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is False, text


def _draft(site):
    from friday.human.routines import RoutineStep
    from tests.friday.test_prod_e2e_b_holdouts import _run
    return _run(
        site, "draft hi for Priya", "browser",
        [RoutineStep("type", "Search", text="hi",
                     expect="To: Priya")])


@pytest.mark.parametrize("extra", [
    "\nPriya kaki", "\nPriya mavshi", "\nPriya aaji",
    "\nPriya chachi", "\nPriya bhabhi", "\nPriya nani",
    "\nPriya dadi", "\nPriya sister", "\nPriya maam",
    "\nPriya teacher", "\nPriya boss", "\nPriya office",
    "\nPriya work", "\nPriya home", "\nPriya personal",
    "\nPriya official", "\nPriya backup",
    "\nPriya old", "\nPriya new", "\nPriya 2",
    "\nPriya, Rahul and others", "\npriya@",
    "\npriya@gmail.com", "\n+91 Priya",
    "\nPriya +91", "\nPriya 98765", "\n98765 Priya",
    "\nPriya #123", "\nPriya-123", "\n123Priya",
    "\nxPriya", "\nPriyaa Sharma", "\nP r i y a",
    "\nPri-ya", "\nPri_ya", "\nPri.ya", "\nPri\\ya",
])
def test_contact_label_handle_recipient_never_typed(
        extra):
    from tests.friday.test_prod_e2e_b_holdouts import Site

    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    result = _draft(site)
    assert not result.ok, extra
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("extra", [
    "\nChat with Priya", "\nDM: Priya",
    "\nDear Priya", "\n@Priya", "\nPriya",
    "\nRahul", "\nHome", "\n\"Priya\"",
    "\nGroup: Priya", "\nPriya.",
    "\nPriya (WhatsApp)", "\nJosé",
])
def test_exact_recipient_still_typed_next(extra):
    from tests.friday.test_prod_e2e_b_holdouts import Site

    class S(Site):
        def observe(self):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + extra)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []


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
    "pending", "scheduled", "retrying", "waiting",
    "awaiting_approval", "in_progress", "executing",
    "active", "starting", "resuming", "RUNNING",
    "Running", " running", "running ",
    "canceling", "stopping", "aborting", "killing",
    "terminating", "processing", "working", "busy",
    "in-progress", "in progress", "awaiting",
    "needs_approval", "held", "suspended",
    "interrupted", "restarting", "recovering",
])
def test_finish_kill_status_spellings_swept(status):
    from friday.kill_control import finish_kill
    tasks = {"t1": SimpleNamespace(
        id="t1", status=status, result="")}
    verdict = finish_kill(_panel(tasks), {"errors": []})
    assert tasks["t1"].status == "killed", status
    assert verdict["cleanup_errors"] == [], status


@pytest.mark.parametrize('status', [
    "done", "completed", "failed", "cancelled",
    "killed", "refused", "expired", "skipped",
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
    "is_killed", "kill_switch", "emergency",
    "stop_requested", "abort_requested",
    "shutdown_requested", "cancel_requested",
    "is_stopped", "is_halted", "is_cancelled",
    "is_blocked", "is_disabled", "is_engaged",
    "tripped_state", "kill_state", "stop", "abort",
    "shutdown", "terminate", "terminated",
    "is_terminated", "dead", "is_dead",
    "tripped_flag", "kill_flag",
])
def test_kill_value_contradictory_spellings_block(attr):
    from friday.kill_control import kill_value_blocked
    assert kill_value_blocked(
        SimpleNamespace(tripped=False,
                        **{attr: True})) is True, attr
    assert kill_value_blocked(
        SimpleNamespace(tripped=False)) is False


def test_begin_kill_preview_failure_still_cuts_audio():
    from friday.kill_control import begin_kill
    from friday.voice.preview import (
        VoicePreviewCoordinator)
    cut = []
    speaker = SimpleNamespace(
        interrupt_final=lambda: cut.append(True),
        interrupt_tag=lambda tag: cut.append(tag))
    coord = VoicePreviewCoordinator()
    token = coord.begin()
    coord.finish(token, playing=True)

    def boom():
        raise RuntimeError("preview hook broken")

    coord._interrupt = boom
    switch = SimpleNamespace(
        tripped=False, last_persist_error="",
        trip=lambda: setattr(switch, "tripped", True)
        or True)
    panel = SimpleNamespace(
        kill=switch, orb_state=None,
        voice_loop=SimpleNamespace(speaker=speaker),
        _voice_preview_coordinator=coord)
    verdict = begin_kill(panel)
    assert verdict["tripped"] is True
    assert cut == [True]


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


def test_realtime_won_on_stale_frame_not_ok():
    def perceive(clock):
        clock["t"] += 0.01
        return {"won": True}

    loop, backend, _ = _realtime(perceive)
    result = loop.run()
    assert result.ok is False


def test_realtime_won_on_repeated_timestamp_not_ok():
    frames = [{"t": 1.0, "score": 0.5},
              {"t": 1.0, "won": True},
              {"t": 1.0, "won": True},
              {"t": 1.0, "won": True}]

    def perceive(clock):
        clock["t"] += 0.01
        return frames.pop(0) if frames else {
            "t": 1.0, "won": True}

    loop, backend, _ = _realtime(perceive)
    result = loop.run()
    assert result.ok is False


def test_realtime_fresh_won_still_ok():
    def perceive(clock):
        clock["t"] += 0.5
        return {"t": clock["t"], "won": True}

    loop, backend, _ = _realtime(perceive)
    result = loop.run()
    assert result.ok is True
    assert backend.events == []


def test_realtime_raising_takeover_check_yields():
    def perceive(clock):
        clock["t"] += 0.01
        return {"t": clock["t"], "score": 0.5}

    def boom():
        raise RuntimeError("takeover unreadable")

    loop, backend, _ = _realtime(
        perceive, user_active=boom)
    result = loop.run()
    assert result.ok is False
    assert result.yielded is True
    assert backend.events == []


def test_realtime_raising_kill_check_blocks():
    def perceive(clock):
        clock["t"] += 0.01
        return {"t": clock["t"], "won": True}

    def boom():
        raise RuntimeError("kill unreadable")

    loop, backend, _ = _realtime(perceive, killed=boom)
    result = loop.run()
    assert result.ok is False
    assert backend.events == []


def test_glide_unknown_start_yields():
    from friday.human.pointer_layout import animate_pointer
    sets = []

    def boom():
        raise RuntimeError("pointer unreadable")

    out = animate_pointer(boom, sets.append, (600, 0),
                          sleeper=lambda s: None,
                          clock=lambda: 0.0)
    assert out == []
    assert sets == []
    out = animate_pointer(lambda: None, sets.append,
                          (600, 0),
                          sleeper=lambda s: None,
                          clock=lambda: 0.0)
    assert out == []
    assert sets == []


@pytest.mark.parametrize('verdict', [
    "true", 1, None, "false", 0,
])
def test_glide_corrupt_abort_yields(verdict):
    from friday.human.pointer_layout import animate_pointer
    sets = []
    out = animate_pointer(
        lambda: (0, 0), sets.append, (600, 0),
        sleeper=lambda s: None, clock=lambda: 0.0,
        abort=lambda: verdict)
    assert out == []
    assert sets == []


def test_glide_clean_abort_still_arrives():
    from friday.human.pointer_layout import animate_pointer
    sets = []
    out = animate_pointer(
        lambda: (10, 10), sets.append, (400, 300),
        sleeper=lambda s: None, clock=lambda: 0.0,
        abort=lambda: False)
    assert out[-1] == (400, 300)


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


def test_dispatch_cancel_during_success_stops_claim():
    from friday.human.surfaces import TaskCancelled
    surface = _surface()
    calls = []
    state = {"cancelled": False}
    surface.set_cancel_check(lambda: state["cancelled"])

    def invoke():
        calls.append("invoke")
        state["cancelled"] = True

    ctrl = SimpleNamespace(
        invoke=invoke,
        click_input=lambda: calls.append("click_input"),
        select=lambda: calls.append("select"))
    with pytest.raises(TaskCancelled):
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
