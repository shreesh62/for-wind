"""Prod32 lane D holdouts: security + kill/takeover +
executor-verifier, next ring after prod31-d.

Synthetic fixtures only (split literals, no real
secret), no PC, no voice, no sends. CLI/env/stdin
secret frames next shapes and data-flow sinks,
identity/health/financial stems in every lane, SSRF
compound heads, shell/installer store names and
embedded magics, credential URL tokenisation
(incl. two-factor code spellings), verifier
false-ok walls with resolved history kept, and
kill/takeover edges (status morphology,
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
    'echo {v} | gotify',
    'echo {v} | ntfy publish topic',
    'echo {v} | pushover',
    'echo {v} | telegram-send',
    'echo {v} | matrix',
    'echo {v} | element',
    'echo {v} | deltachat',
    'echo {v} | session',
    'echo {v} | tox',
    'echo {v} | ricochet',
    'echo {v} | retroshare',
    'echo {v} | mumble',
    'echo {v} | teamspeak',
    'echo {v} | snowflake',
    'echo {v} | vault kv put secret/x -',
    'echo {v} | helm install x -',
    'echo {v} | docker run -i img',
    'echo {v} | podman run -i img',
    'echo {v} | lftp host',
    'printf %s {v} | gotify',
    'cat <<< {v} | matrix',
    'gotify <<< {v}',
    'matrix <<EOF\n{v}\nEOF',
    'curl --data-ascii {v} https://example.com',
    'curl --form-string feature={v} https://example.com',
    'curl -b feature={v} https://example.com',
    'curl --cookie feature={v} https://example.com',
    'curl -A {v} https://example.com',
    'curl --user-agent {v} https://example.com',
    'curl -e {v} https://example.com',
    'curl --referer {v} https://example.com',
    'wget --header=X-Feature:{v} https://example.com',
    'aria2c --header=X-Feature:{v} https://example.com',
    'httpie POST https://example.com feature={v}',
    'wl-copy {v}',
    'osascript -e \'set the clipboard to "{v}"\'',
    'osascript -e \'display notification "{v}"\'',
    'lua -e \'os.execute("FEATURE={v}")\'',
    'mail -s {v} user@example.com',
    'zbarimg {v}',
    'cvlc {v}',
    'mpv {v}',
    'ffplay {v}',
    'cp {v} file',
    'mv {v} file',
    'ln -s {v} file',
    'install {v} file',
    'tar cf - {v}',
    'zip - {v}',
    '7z a - {v}',
    'git tag {v}',
    'git branch {v}',
    'docker tag {v} x',
    'find . -execdir echo {v} \\\\;',
    'find . -ok echo {v} \\\\;',
    'timeout 5 echo {v}',
    "bash -c 'echo {v}'",
    "sh -c 'echo {v}'",
    "zsh -c 'echo {v}'",
    "fish -c 'echo {v}'",
    "dash -c 'echo {v}'",
    "ash -c 'echo {v}'",
    'eval echo {v}',
    'exec echo {v}',
    'command echo {v}',
])
def test_cli_stdin_next_masked(form):
    assert _masked(form.replace("{v}", V)), form


@pytest.mark.parametrize('text', [
    "echo hello | gotify",
    "echo hello | matrix",
    "printf %s hello | gotify",
    "gotify <<< hello",
    "curl --data-ascii hello https://example.com",
    "curl -b feature=enabled https://example.com",
    "curl -A hello https://example.com",
    "wget --header=X-Feature:hello https://example.com",
    "wl-copy hello",
    "cp hello file",
    "git tag hello",
    "bash -c 'echo hello'",
    "eval echo hello",
    "tool --aadhaarphotofile-type demo",
    "aadhaarphotofile_type=demo",
    "tool --hba1cresultvalue-type demo",
    "hba1cresultvalue_type=demo",
])
def test_cli_stdin_next_benign_clean(text):
    assert _clean(text), text


STEMS = [
    'AADHAARPHOTOFILE', 'PANPHOTOFILE', 'PASSPORTPHOTOFILE', 'VOTERPHOTOFILE',
    'AADHAARSCANVALUE', 'PANSCANVALUE', 'PASSPORTSCANVALUE', 'AADHAARIMAGEVALUE',
    'PANIMAGEVALUE', 'PASSPORTIMAGEVALUE', 'AADHAARPDFVALUE', 'PANPDFVALUE',
    'FATHERSIGNATUREVALUE', 'MOTHERSIGNATUREVALUE', 'SPOUSESIGNATUREVALUE', 'CHILDSIGNATUREVALUE',
    'GUARDIANSIGNATUREVALUE', 'NOMINEESIGNATUREVALUE', 'FATHERTHUMBPRINTVALUE', 'MOTHERTHUMBPRINTVALUE',
    'SPOUSETHUMBPRINTVALUE', 'FATHERFINGERPRINTVALUE', 'MOTHERFINGERPRINTVALUE', 'GRANDFATHERAADHAARNUMBER',
    'GRANDMOTHERAADHAARNUMBER', 'BROTHERAADHAARNUMBER', 'SISTERAADHAARNUMBER', 'UNCLEAADHAARNUMBER',
    'AUNTAADHAARNUMBER', 'GRANDFATHERPANNUMBER', 'GRANDMOTHERPANNUMBER', 'BROTHERPANNUMBER',
    'SISTERPANNUMBER', 'GRANDFATHERMOBILENUMBER', 'GRANDMOTHERMOBILENUMBER', 'BROTHERMOBILENUMBER',
    'SISTERMOBILENUMBER', 'GRANDFATHERDATEOFBIRTH', 'GRANDMOTHERDATEOFBIRTH', 'BROTHERDATEOFBIRTH',
    'SISTERDATEOFBIRTH', 'WIFEAADHAARNUMBER', 'HUSBANDAADHAARNUMBER', 'WIFEPANNUMBER',
    'HUSBANDPANNUMBER', 'WIFEMOBILENUMBER', 'HUSBANDMOBILENUMBER', 'DAUGHTERAADHAARNUMBER',
    'SONAADHAARNUMBER', 'DAUGHTERPANNUMBER', 'SONPANNUMBER', 'HOMEADDRESSVALUE',
    'PERMANENTADDRESSVALUE', 'CURRENTADDRESSVALUE', 'CORRESPONDENCEADDRESSVALUE', 'OFFICEADDRESSVALUE',
    'WORKADDRESSVALUE', 'NATIVEADDRESSVALUE', 'VILLAGEADDRESSVALUE', 'DISTRICTADDRESSVALUE',
    'PINCODEVALUE', 'POSTALCODEVALUE', 'ZIPCODEVALUE', 'AREACODEVALUE',
    'LATITUDEVALUEVALUE', 'LONGITUDEVALUEVALUE', 'GPSCOORDINATESVALUE', 'LOCATIONHISTORYVALUE',
    'TRAVELHISTORYVALUE', 'BROWSINGHISTORYVALUE', 'SEARCHHISTORYVALUE', 'CALLHISTORYVALUE',
    'CHATHISTORYVALUE', 'MESSAGEHISTORYVALUE', 'CONTACTLISTVALUE', 'PHOTOLIBRARYVALUE',
    'VIDEOLIBRARYVALUE', 'FASTINGBLOODSUGARVALUE', 'RANDOMBLOODSUGARVALUE', 'HBA1CRESULTVALUE',
    'CHOLESTEROLRESULTVALUE', 'TRIGLYCERIDERESULTVALUE', 'CREATININERESULTVALUE', 'UREARESULTVALUE',
    'BILIRUBINRESULTVALUE', 'ALBUMINRESULTVALUE', 'PLATELETRESULTVALUE', 'HEMOGLOBINRESULTVALUE',
    'WBCRESULTVALUE', 'POTASSIUMRESULTVALUE', 'MAGNESIUMRESULTVALUE', 'CHLORIDERESULTVALUE',
    'FERRITINRESULTVALUE', 'VITAMINDRESULTVALUE', 'VITAMINB12RESULTVALUE', 'THYROIDRESULTVALUE',
    'PROGESTERONERESULTVALUE', 'TESTOSTERONERESULTVALUE', 'PREGNANCYRESULTVALUE', 'BLOODGROUPVALUE',
    'RHFACTORVALUE', 'ALLERGYHISTORYVALUE', 'MEDICALHISTORYVALUE', 'SURGICALHISTORYVALUE',
    'FAMILYHISTORYVALUE', 'DIAGNOSISVALUEVALUE', 'PRESCRIPTIONVALUEVALUE', 'MEDICATIONVALUEVALUE',
    'DOSAGEVALUEVALUE', 'VACCINATIONVALUEVALUE', 'COVIDVACCINEVALUE', 'POLIOVACCINEVALUE',
    'HEPATITISVALUEVALUE', 'MENTALHEALTHVALUE', 'DEPRESSIONVALUEVALUE', 'ANXIETYVALUEVALUE',
    'DISABILITYVALUEVALUE', 'BLOODPRESSUREVALUE', 'SYSTOLICVALUEVALUE', 'DIASTOLICVALUEVALUE',
    'PULSERATEVALUE', 'HEARTRATEVALUEVALUE', 'OXYGENSATURATIONVALUE', 'SPO2VALUEVALUE',
    'BODYMASSINDEXVALUE', 'HEIGHTVALUEVALUE', 'WEIGHTVALUEVALUE', 'WAISTVALUEVALUE',
    'SAVINGSACCOUNTBALANCEVALUE', 'SALARYACCOUNTBALANCEVALUE', 'JOINTACCOUNTBALANCEVALUE', 'NRIACCOUNTBALANCEVALUE',
    'FCNRBALANCEVALUE', 'RECURRINGDEPOSITVALUE', 'FIXEDDEPOSITVALUE', 'DEMATBALANCEVALUE',
    'TRADINGBALANCEVALUE', 'CRYPTOBALANCEVALUE', 'WALLETBALANCEVALUE', 'PAYTMBALANCEVALUE',
    'PHONEPEBALANCEVALUE', 'GPAYBALANCEVALUE', 'CREDITCARDOUTSTANDINGVALUE', 'CREDITCARDDUEVALUE',
    'MINIMUMDUEVALUE', 'TOTALDUEVALUE', 'OVERDRAFTLIMITVALUE', 'CASHCREDITLIMITVALUE',
    'PERSONALLOANBALANCEVALUE', 'HOMELOANBALANCEVALUE', 'CARLOANBALANCEVALUE', 'EDUCATIONLOANBALANCEVALUE',
    'GOLDLOANBALANCEVALUE', 'BUSINESSLOANBALANCEVALUE', 'AGRICULTURELOANVALUE', 'KISANLOANVALUE',
    'MUDRALOANVALUE', 'STARTUPLOANVALUE', 'MONTHLYINCOMEVALUE', 'ANNUALINCOMEVALUE',
    'FAMILYINCOMEVALUE', 'HOUSEHOLDINCOMEVALUE', 'RENTALINCOMEVALUE', 'BUSINESSINCOMEVALUE',
    'AGRICULTUREINCOMEVALUE', 'PENSIONINCOMEVALUE', 'INTERESTINCOMEVALUE', 'DIVIDENDINCOMEVALUE',
    'CAPITALGAINVALUE', 'TAXABLEINCOMEVALUE', 'NETWORTHVALUEVALUE', 'ASSETVALUEVALUE',
    'LIABILITYVALUEVALUE', 'PROPERTYVALUEVALUE', 'LANDVALUEVALUE', 'HOUSEVALUEVALUE',
    'VEHICLEVALUEVALUE', 'JEWELLERYVALUEVALUE', 'GOLDVALUEVALUE', 'SILVERVALUEVALUE',
    'INSURANCECOVERVALUE', 'SUMASSUREDVALUE', 'MATURITYVALUEVALUE', 'SURRENDERVALUEVALUE',
    'CLAIMAMOUNTVALUE', 'CLAIMSTATUSVALUE', 'STUDENTPERCENTAGEVALUE', 'STUDENTPERCENTILEVALUE',
    'STUDENTRANKVALUE', 'STUDENTDIVISIONVALUE', 'STUDENTRESULTVALUE', 'EXAMRESULTVALUE',
    'BOARDRESULTVALUE', 'SEMESTERRESULTVALUE', 'INTERNALMARKSVALUE', 'PRACTICALMARKSVALUE',
    'THEORYMARKSVALUE', 'VIVAMARKSVALUE', 'ASSIGNMENTMARKSVALUE', 'PROJECTMARKSVALUE',
    'ATTENDANCEPERCENTAGEVALUE', 'SCHOLARSHIPAMOUNTVALUE', 'FELLOWSHIPAMOUNTVALUE', 'STIPENDAMOUNTVALUE',
    'HOSTELFEESVALUE', 'TRANSPORTFEESVALUE', 'LIBRARYFEESVALUE', 'LABFEESVALUE',
    'ADMISSIONFEESVALUE', 'DEVELOPMENTFEESVALUE', 'EMPLOYEESALARYVALUE', 'EMPLOYEECTCVALUE',
    'EMPLOYEEPFVALUE', 'EMPLOYEEESIVALUE', 'EMPLOYEETDSVALUE', 'EMPLOYEEBONUSAMOUNTVALUE',
    'EMPLOYEEINCENTIVEVALUE', 'EMPLOYEEALLOWANCEVALUE', 'EMPLOYEEDEDUCTIONVALUE', 'EMPLOYEENETPAYVALUE',
    'EMPLOYEEGROSSPAYVALUE', 'EMPLOYEEBASICPAYVALUE', 'EMPLOYEEHRAVALUE', 'EMPLOYEEDAVALUE',
    'EMPLOYEETAVALUE', 'COURTCASEVALUEVALUE', 'FIRNUMBERVALUE', 'POLICECASEVALUE',
    'LEGALNOTICEVALUE', 'COURTORDERVALUE', 'BAILAMOUNTVALUE', 'FINEAMOUNTVALUE',
    'PENALTYAMOUNTVALUE', 'CHALLANAMOUNTVALUE', 'TRAFFICCHALLANVALUE', 'VEHICLECHALLANVALUE',
    'FOO_AADHAARPHOTOFILE', 'FOO_CHOLESTEROLRESULTVALUE',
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
            ("echo synthetic123 | gotify ", 3000),
            ("echo synthetic123 | matrix ", 3000),
            ("echo hello | gotify ", 3000),
            ("bash -c 'echo synthetic123' ", 3000),
            ("cp synthetic123 file ", 3000),
            ("tool --aadhaarphotofile synthetic123 ",
             4000),
            ("tool --hba1cresultvalue synthetic123 ",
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
    gone += ["X-Aadhaar-Photo-File",
             "X-Hba1c-Result-Value"]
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
            "outlook-internal", "webmail-admin",
            "webmail-portal", "monitoring-admin",
            "monitoring-console", "logging-admin",
            "logging-console", "tracing-admin",
            "alerting-admin", "login-admin",
            "login-portal", "legal-portal",
            "procurement-portal", "support-portal",
            "support-console", "risk-portal",
            "dynamics-admin", "netsuite-portal",
            "successfactors-console", "ariba-admin",
            "concur-portal", "coupa-console",
            "docusign-admin", "moodle-admin",
            "canvas-portal", "blackboard-console",
            "wordpress-admin", "drupal-portal",
            "joomla-console", "magento-admin",
            "woocommerce-portal", "prestashop-admin",
            "opencart-console", "schoology-portal",
            "powerschool-admin", "skyward-console",
            "intercom-admin", "hubspot-portal",
            "marketo-console", "pardot-admin",
            "eloqua-portal", "tempo2-admin",
            "kibana2-admin", "grafana2-panel",
            "vault2-admin", "outlook2-internal",
            "webmail2-admin", "login2-portal"):
        url = f"http://{label}.example.com/"
        assert literal_ssrf_refusal(url), url
    for url in ("https://8.8.8.8/",
                "https://example.com/",
                "https://outlook.example.com/",
                "https://login.example.com/",
                "https://support.example.com/",
                "https://docs.example.com/admin",
                "https://admin.example.com/",
                "https://portal.example.com/",
                "https://console.example.com/",
                "https://dashboard.example.com/"):
        assert literal_ssrf_refusal(url) is None, url


STORES = [
    'signal-desktop', 'whatsapp', 'telegram-desktop',
    'discord', 'slack', 'zoom',
    'teams', 'webex', 'gotify',
    'ntfy', 'pushover', 'deltachat',
    'jitsi', 'matrix', 'synapse',
    'conduit', 'dendrite', 'prosody',
    'ejabberd', 'openfire', 'tigase',
    'conversejs', 'pidgin', 'adium',
    'trillian', 'miranda', 'keeper',
    'zoho-vault', 'hashicorp-vault', 'consul',
    'nomad', 'ledger', 'trezor',
    'safepal', 'trustwallet', 'metamask',
    'phantom', 'exodus', 'electrum',
    'sparrow', 'wasabi', 'samourai',
    'bluewallet', 'muun', 'phoenix',
    'breez', 'zeus', 'alby',
    'mutiny', 'protonmail', 'zoho-mail',
    'yandex-mail', 'gmx', 'mailru',
    'icloud-mail', 'outlook', 'evolution',
    'kmail', 'mutt', 'neomutt',
    'claws-mail', 'sylpheed', 'google-authenticator',
    'microsoft-authenticator', 'yubico', 'yubikey',
    'solokey', 'nitrokey', 'onlykey',
    'keepkey', 'nextcloud', 'owncloud',
    'seafile', 'syncthing', 'resilio',
    'dropsync', 'dropbox', 'pcloud',
    'internxt', 'tresorit', 'spideroak',
    'sync-com', 'idrive', 'backblaze',
    'carbonite', 'acronis', 'veeam',
    'restic', 'borg', 'duplicati',
    'kopia', 'rclone', 'duplicity',
    'obsidian', 'logseq', 'joplin',
    'notion', 'evernote', 'onenote',
    'standard-notes', 'simplenote', 'anki',
    'zotero', 'mendeley', 'calibre',
    'koreader', 'moon-reader', 'steam',
    'epic', 'gog', 'uplay',
    'battlenet', 'riot', 'minecraft',
    'roblox', 'fortnite', 'spotify',
    'tidal', 'deezer', 'qobuz',
    'apple-music', 'youtube-music', 'plexamp',
    'vlc', 'foobar2000', 'musicbee',
    'aimp', 'winamp', 'itunes',
    'chrome', 'brave', 'vscode',
    'vscodium', 'windsurf', 'zed',
    'sublime', 'notepadpp', 'jetbrains',
    'intellij', 'pycharm', 'webstorm',
    'goland', 'rider', 'clion',
    'android-studio', 'xcode', 'docker',
    'podman', 'kubernetes', 'minikube',
    'k3s', 'rancher', 'portainer',
    'prometheus', 'zabbix', 'nagios',
    'icinga', 'sentry', 'datadog',
    'newrelic', 'splunk', 'elasticsearch',
    'logstash', 'fluentd', 'loki',
    'jaeger', 'zipkin', 'gitea',
    'forgejo', 'gogs', 'azure-devops',
    'circleci', 'travis', 'ricochet2',
    'retroshare2', 'mumble2', 'teamspeak3',
    'tutanota2', 'fastmail2', 'bitbox2',
    'coldcard2', 'jellyfin2', 'emby2',
    'kodi2', 'mpv2', 'grafana2',
    'kibana2', 'tempo2', 'jenkins2',
    'gitlab2', 'bitbucket2',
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
        "build_installer_prod32",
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
                 "aadhaarphotofile-guide.txt",
                 "hba1cresultvalue-guide.txt",
                 "whatsapp-guide.txt", "discord-guide.txt",
                 "schema.sql", "data.csv", "readme.md",
                 "config.json", "settings.yaml",
                 "signal.txt", "zen.txt"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [
        b'AB' + b'IA',
        b'AC' + b'CA',
        b'AG' + b'PA',
        b'AI' + b'DA',
        b'AN' + b'PA',
        b'AN' + b'VA',
        b'AP' + b'KA',
        b'AR' + b'OA',
        b'AS' + b'CA',
        b'gl' + b'dt-',
        b'gl' + b'rt-',
        b'gls' + b'oat-',
        b'xo' + b'xa-',
        b'xo' + b'xr-',
        b'xo' + b'xs-',
        b'xa' + b'pp-',
        b'sk-l' + b'ive-',
        b'GOC' + b'SPX-',
        b'-----BEGIN WA' + b'LLET SEED-----',
        b'-----BEGIN MNEM' + b'ONIC PHRASE-----',
        b'-----BEGIN REC' + b'OVERY SEED-----',
        b'-----BEGIN BA' + b'CKUP SEED-----',
        b'-----BEGIN T' + b'OTP SEED-----',
        b'-----BEGIN AUT' + b'HENTICATOR-----',
        b'-----BEGIN ONE' + b' TIME CODE-----',
        b'-----BEGIN VERIF' + b'ICATION CODE-----',
        b'-----BEGIN SEC' + b'URITY CODE-----',
        b'-----BEGIN AC' + b'CESS CODE-----',
        b'-----BEGIN LO' + b'GIN CODE-----',
        b'-----BEGIN RE' + b'SET CODE-----',
        b'-----BEGIN APP' + b' PASSWORD-----',
        b'-----BEGIN APPLICA' + b'TION PASSWORD-----',
        b'-----BEGIN DATAB' + b'ASE PASSWORD-----',
        b'-----BEGIN WIF' + b'I PASSWORD-----',
        b'-----BEGIN SSH' + b' PASSWORD-----',
        b'-----BEGIN SMT' + b'P PASSWORD-----',
        b'-----BEGIN KEYST' + b'ORE PASSWORD-----',
        b'-----BEGIN CERTIFI' + b'CATE PASSWORD-----',
        b'-----BEGIN CL' + b'IENT KEY-----',
        b'-----BEGIN SE' + b'RVER KEY-----',
        b'-----BEGIN H' + b'OST KEY-----',
        b'-----BEGIN DE' + b'VICE KEY-----',
        b'-----BEGIN SE' + b'SSION KEY-----',
        b'-----BEGIN ' + b'COOKIE-----',
        b'-----BEGIN MA' + b'GIC LINK-----',
        b'-----BEGIN RE' + b'SET TOKEN-----',
        b'-----BEGIN INV' + b'ITE TOKEN-----',
        b'-----BEGIN TW' + b'O FACTOR-----',
        b'-----BEGI' + b'N 2FA-----',
        b'-----BEGI' + b'N MFA-----',
        b'-----BEGIN ' + b'AADHAAR-----',
        b'-----BEGIN P' + b'AN CARD-----',
        b'-----BEGIN P' + b'ASSPORT-----',
        b'-----BEGIN MEDI' + b'CAL RECORD-----',
        b'-----BEGIN BANK' + b' STATEMENT-----',
        b'-----BEGIN SA' + b'LARY SLIP-----',
        b'-----BEGIN TA' + b'X RETURN-----',
        b'dp' + b'.o.',
        b'dop' + b'_v1_',
        b'doo' + b'_v1_',
        b'dor' + b'_v1_',
        b'shp' + b'at_',
        b'shp' + b'pa_',
        b'shp' + b'ca_',
        b'shp' + b'ss_',
        b'xnd_p' + b'ublic_',
        b'sq0' + b'atp-',
        b'sq0' + b'csp-',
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
    "two_factor_code=x", "two-factor-code=x",
    "twoFactorCode=x", "verify_code=x",
    "login_code=x", "login-code=x",
    "security_code=x", "security-code=x",
    "confirm_code=x", "access_code=x",
    "sms_code=x", "email_code=x",
    "one_time_code=x", "one-time-code=x",
    "oneTimeCode=x", "recovery_phrase=x",
    "backup_phrase=x", "db_pass=x", "pass=x",
    "psk=x", "page=2&two_factor_code=x",
    "page_token=abc&two_factor_code=x",
])
def test_credential_query_next_detected(query):
    from friday.router.adapter import (
        _credential_query_key)
    assert _credential_query_key(query), query


@pytest.mark.parametrize('query', [
    "page=2", "cursor=abc", "limit=50",
    "user_id=5", "session_id=5", "keyword=keys",
    "monkey=see", "tokenizer=x", "secretary=x",
    "after=m-a", "scale_factor=2", "factor=2",
    "two=2", "page_token=abc", "next_token=abc",
    "continuation_token=abc",
])
def test_credential_query_benign_kept(query):
    from friday.router.adapter import (
        _credential_query_key)
    assert not _credential_query_key(query), query


@pytest.mark.parametrize('url', [
    "https://api.example.com/v1/two-factor/abc",
    "https://api.example.com/v1/two_factor/abc",
    "https://api.example.com/v1/2fa-code/abc",
    "https://api.example.com/v1/totp-code/abc",
    "https://api.example.com/v1/auth-code/abc",
    "https://api.example.com/v1/login-code/abc",
    "https://api.example.com/v1/security-code/abc",
    "https://api.example.com/v1/reset-code/abc",
    "https://api.example.com/v1/one-time-code/abc",
    "https://api.example.com/v1/app-password/abc",
    "https://api.example.com/v1/api-secret/abc",
    "https://api.example.com/v1/signing-secret/abc",
    "https://api.example.com/v1/ssh-key/abc",
    "https://api.example.com/v1/gpg-key/abc",
    "https://api.example.com/v1/jwt-token/abc",
    "https://api.example.com/v1/bearer-token/abc",
    "https://api.example.com/v1/csrf-token/abc",
    "https://api.example.com/v1/magic-link/abc",
    "https://api.example.com/v1/magic_link/abc",
    "https://api.example.com/v1/reset-token/abc",
    "https://api.example.com/v1/verify-token/abc",
    "https://api.example.com/v1/invite-token/abc",
    "https://api.example.com/v1/passphrase/abc",
    "https://api.example.com/v1/pass-phrase/abc",
    "https://api.example.com/v1/seed-phrase/abc",
    "https://api.example.com/v1/recovery-phrase/abc",
    "https://api.example.com/v1/keystore/abc",
    "https://api.example.com/v1/truststore/abc",
    "https://api.example.com/v1/certificate/abc",
    "https://api.example.com/v1/pfx/abc",
    "https://api.example.com/v1/pkcs12/abc",
    "https://api.example.com/v1/cookie-value/abc",
    "https://api.example.com/v1/set-cookie/abc",
    "https://api.example.com/v1/private-token/abc",
    "https://api.example.com/v1/wallet-seed/abc",
    "https://api.example.com/v1/database-password/abc",
    "https://api.example.com/v1/db-password/abc",
    "https://api.example.com/v1/smtp-password/abc",
    "https://api.example.com/v1/wifi-password/abc",
    "https://api.example.com/v1/totp-secret/abc",
    "https://api.example.com/v1/otp-secret/abc",
    "https://api.example.com/v1/mfa-secret/abc",
    "https://api.example.com/v1/authenticator-secret/abc",
    "https://api.example.com/v1/shared-key/abc",
    "https://api.example.com/v1/totpSecret/abc",
    "https://api.example.com/v1/databasePassword/abc",
    "https://api.example.com/v1;two_factor_code=abc",
    "https://api.example.com/v1%3Ftwo_factor_code%3Dabc",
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
    "https://api.example.com/v1/monkey/abc",
    "https://api.example.com/v1/keyboard/abc",
])
def test_base_url_benign_kept(url):
    from friday.router.providers import (
        _validate_base_url)
    _parsed, host = _validate_base_url(url)
    assert host == "api.example.com"


WALL_PAIRS = [
    ('account banned', 'account'),
    ('account closed', 'account'),
    ('account frozen', 'account'),
    ('sign in required', 'sign'),
    ('token invalid', 'token'),
    ('code invalid', 'code'),
    ('invalid password', 'password'),
    ('otp invalid', 'otp'),
    ('balance insufficient', 'balance'),
    ('service error', 'service'),
    ('email not delivered', 'email'),
    ('invalid number', 'number'),
    ('field required', 'field'),
    ('please complete all fields', 'fields'),
    ('form incomplete', 'form'),
    ('conflict detected', 'conflict'),
    ('version conflict', 'version'),
    ('no longer available', 'available'),
    ('item removed', 'item'),
    ('listing removed', 'listing'),
    ('content removed', 'content'),
    ('post removed', 'post'),
    ('comment removed', 'comment'),
    ('flagged for review', 'review'),
    ('moderation pending', 'moderation'),
    ('spam suspected', 'suspected'),
    ('phishing detected', 'phishing'),
    ('virus found', 'found'),
    ('malware found', 'found'),
    ('threat detected', 'detected'),
    ('blocked by firewall', 'firewall'),
    ('ip blocked', 'ip'),
    ('country not supported', 'country'),
    ('not supported in your region', 'region'),
    ('parental consent', 'consent'),
    ('terms not accepted', 'accepted'),
    ('agreement required', 'agreement'),
    ('subscription expired', 'subscription'),
    ('subscription cancelled', 'subscription'),
    ('trial expired', 'trial'),
    ('plan expired', 'plan'),
    ('email already registered', 'email'),
    ('username unavailable', 'username'),
    ('password too weak', 'password'),
    ('password too short', 'password'),
    ('passwords do not match', 'passwords'),
    ('password mismatch', 'password'),
    ('still waiting', 'still'),
    ('keep this window open', 'keep'),
    ('window not responding', 'window'),
    ('page not responding', 'page'),
    ('app not responding', 'app'),
    ('frozen screen', 'frozen'),
    ('blank page', 'blank'),
    ('white screen', 'white'),
    ('error occurred', 'occurred'),
    ('oops something happened', 'oops'),
    ('unexpected problem', 'unexpected'),
    ('technical difficulties', 'technical'),
    ('system error', 'system'),
    ('connection timeout', 'connection'),
    ('captcha failed', 'captcha'),
    ('payment declined', 'payment'),
    ('transaction declined', 'transaction'),
    ('order unsuccessful', 'order'),
    ('booking failed', 'booking'),
    ('reservation failed', 'reservation'),
    ('download failed', 'download'),
    ('server error', 'server'),
    ('internal error', 'internal'),
    ('message failed', 'message'),
    ('delivery failed', 'delivery'),
    ('submission failed', 'submission'),
    ('save failed', 'save'),
    ('update failed', 'update'),
    ('delete failed', 'delete'),
    ('creation failed', 'creation'),
    ('session expired', 'session'),
    ('login failed', 'login'),
    ('sign-in failed', 'sign'),
    ('authentication failed', 'authentication'),
    ('authorization failed', 'authorization'),
    ('payment failed', 'payment'),
    ('transaction failed', 'transaction'),
    ('order failed', 'order'),
    ('upload failed', 'upload'),
    ('email failed', 'email'),
]


@pytest.mark.parametrize('haystack,expect', WALL_PAIRS)
def test_verifier_false_ok_wall_next(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is False, \
        (haystack, expect)


@pytest.mark.parametrize('haystack,expect', [
    ("message sent successfully", "sent"),
    ("account restored, message sent", "sent"),
    ("lock removed, message sent", "sent"),
    ("restriction lifted, message sent", "sent"),
    ("ban lifted, message sent", "sent"),
    ("suspension lifted, message sent", "sent"),
    ("suspension ended, message sent", "sent"),
    ("restriction ended, message sent", "sent"),
    ("outage ended, message sent", "sent"),
    ("maintenance finished, message sent", "sent"),
    ("captcha solved, message sent", "sent"),
    ("verification succeeded, message sent", "sent"),
    ("verification completed, message sent", "sent"),
    ("login restored, message sent", "sent"),
    ("session restored, message sent", "sent"),
    ("error cleared, message sent", "sent"),
    ("warning dismissed, message sent", "sent"),
    ("message delivered", "delivered"),
])
def test_verifier_true_ok_kept(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is True, \
        (haystack, expect)


@pytest.mark.parametrize(
    'text', [pair[0] for pair in WALL_PAIRS] + [
        "unauthorized", "unauthenticated",
        "forbidden", "pending review"])
def test_failure_evidence_wall_next(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is True, text


@pytest.mark.parametrize('text', [
    "sent successfully", "no error",
    "account restored", "lock removed",
    "suspension ended", "restriction ended",
    "outage ended", "maintenance finished",
    "captcha solved", "verification succeeded",
    "login restored", "session restored",
    "error cleared", "warning dismissed",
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
    "started", "start", "begins", "commenced",
    "resumed", "restarted", "reopened",
    "underway", "mid_flight", "preflight",
    "midflight", "blocked_user", "blocked_captcha",
    "blocked_login", "blocked_otp",
    "blocked_approval", "paused_user",
    "paused_system", "held_user",
    "suspended_user", "frozen_user",
    "half_done", "partly_done", "partially_done",
    "partially_complete", "almost_done",
    "nearly_done", "step_1", "step_2",
    "phase_1", "phase_2", "round_1",
    "attempt_1", "attempt_2", "first_attempt",
    "second_attempt", "final_attempt",
    "last_attempt", "awaiting_otp",
    "awaiting_captcha", "awaiting_login",
    "needs_otp", "needs_captcha", "needs_login",
    "waiting_otp", "waiting_captcha",
    "reconnecting", "retrying", "reprocessing",
    "resending", "reuploading", "redownloading",
    "resyncing", "revalidating", "reverifying",
    "rechecking", "reauthenticating",
])
def test_finish_kill_status_next_swept(status):
    from friday.kill_control import finish_kill
    tasks = {"t1": SimpleNamespace(
        id="t1", status=status, result="")}
    verdict = finish_kill(_panel(tasks), {"errors": []})
    assert tasks["t1"].status == "killed", status
    assert verdict["cleanup_errors"] == [], status


@pytest.mark.parametrize('status', [
    "won", "lost", "drawn", "tied", "conceded",
    "void", "superseded", "obsolete", "deprecated",
    "retired", "merged", "split", "duplicated",
    "cloned", "copied", "moved", "renamed",
    "erased", "reset", "backed_up", "recovered",
    "healed", "fixed", "downgraded", "reverted",
    "undone", "redone", "passed", "pass",
    "succeeded", "completed", "finished",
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
    "isolation_active", "isolation_engaged",
    "containment_active", "containment_engaged",
    "lockdown_active", "lockdown_engaged",
    "sealed_active", "sealed_engaged",
    "cordoned_active", "fenced_active",
    "walled_active", "airgap_active",
    "airgapped_active", "panic_stop_active",
    "watchdog_stop", "guard_stop",
    "interlock_stop", "breaker_stop",
    "power_cut_active", "mains_cut",
    "supply_cut", "isolation_latched",
    "lockdown_latched", "quarantine_engaged",
    "inhibit_engaged", "cutoff_engaged",
    "offline_engaged", "suspended_engaged",
    "frozen_engaged", "halted_engaged",
    "stopped_engaged", "killed_engaged",
    "terminated_engaged", "aborted_engaged",
    "cancelled_engaged", "blocked_engaged",
    "disabled_engaged", "locked_engaged",
    "paused_engaged",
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


_CORRUPT = [
    None, 0, 0.0, "", "false", "False", "FALSE",
    "0", "no ", " off", [], (), set(), frozenset(),
    [False], (False, False), {"a": False}, b"",
    bytearray(b"false"), float("inf"),
    float("-inf"), 2, -0.0, "none", "null", "nil",
    "inactive", "idle", "clear", "safe", "ok",
    "ready", "go", "continue", "proceed",
]


@pytest.mark.parametrize('verdict', _CORRUPT)
def test_realtime_corrupt_takeover_next_yields(
        verdict):
    loop, backend, _ = _realtime(
        _fresh_playing, user_active=lambda: verdict)
    result = loop.run()
    assert result.ok is False
    assert result.yielded is True
    assert backend.events == []


@pytest.mark.parametrize('verdict', _CORRUPT)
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


@pytest.mark.parametrize('verdict', _CORRUPT)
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
