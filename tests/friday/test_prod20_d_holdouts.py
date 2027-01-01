"""Prod20 lane D holdouts: adversarial latency/security.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends.  Defects pinned here:

- CLI/env credential grammar next families: kv-store
  write positionals (valkey/redis LPUSH/SADD/PUBLISH/
  APPEND/ZADD/XADD kin), secret-store positionals
  (wrangler/docker/pass/gopass/bw/salt/nomad), build
  frames (--build-arg, bazel --define, meson -D,
  packer -var), env-prefix wrappers (flock/parallel/
  watch/chronic/eatmydata/fakeroot/proot/machinectl/
  chroot/capsh/setpriv/prlimit/bubblewrap/firejail
  bare/pipenv/nix-shell/devbox/just/scons), shell
  assignment frames (declare/local/readonly/typeset/
  fish set), database-write and publish frames
  (psql/mysql/sqlite/mongo/clickhouse/duckdb/cqlsh
  insert, influx write, mosquitto/nats/rabbitmq
  publish) under an innocuous key with a
  credential-shaped value; benign enabled/region/
  plain-insert values stay clean.
- Stdin consumers next families: apply/load/encrypt
  secret payloads (kubectl apply -f -, docker load,
  ansible-vault/gpg/sops encrypt, db shells,
  redis -x, consul/etcd stdin kv, doppler upload)
  read the piped value whole; speech/clipboard/
  dialog/render/transform/compressor sinks
  (say/spd-say/flite, termux-*, kdialog/zenity,
  osascript, Set-Clipboard, convert/ffmpeg,
  json.tool, lua, csvcut, xmllint, recode,
  dos2unix, uconv, detab, xdg-open/gio, and the
  lz4/brotli compressor gate drift) print, file,
  send or speak it (credential-shaped only for the
  transform/sink families: echoed hello stays
  usable), in pipe, here-string and heredoc forms.
- Assignment/flag identity/health/financial stems
  (tribe/clan/subcaste/mother-tongue/retina/iris/
  permit/admission/enrollment/domicile/thyroid/
  hypertension/epilepsy/migraine/arthritis/
  hepatitis/tuberculosis/pharmacy/doctor/clinic/
  xray/ultrasound/kidney/liver/dental/vision/
  hearing/wage/incentive/remittance/forex/shares/
  trading/portfolio/tax-return/refund/cashback/
  passbook/installment/deposit/brokerage/khata/
  outstanding/dues/neft/rtgs/imps and kin), joined
  compounds (bloodgroup/creditcard/bankaccount/
  medicalrecord/accountnumber/voterid/birthdate
  and kin) and restricted compound tails
  (oxygen-level/bank-statement/medical-report/
  discharge-summary/medical-history/personal-
  details/principal-amount/transaction-limit/
  center-code/admission-number) leaked; metadata
  tails and ordinary-word neighbours stay clean.
- Redaction latency: repeated new CLI/stdin/stem
  shapes and distinct-key/label pastes stay inside
  the unchanged 2.0s budget.
- Subprocess env: state/cache/config/log/tmp/
  runtime dir locators, credential-store home/dir
  locators, history-file locators, CI/service
  prefix families and the identity/health/
  financial bare+suffix families survived
  extra_keep; toolchain homes and GUI locators stay.
- SSRF redirect: next identity/health/financial
  and service-principal headers, compact spellings
  included, rode cross-origin; ordinary-word
  marker heads (doctorate/paymently/tradingview/
  sharesome/wager/clanless/tribes) stay.
- Installer: identity/health/financial stems,
  medical/financial/token/network suffixes and
  service/messaging/password/browser tool-state
  dirs shipped; embedded archive magics with no
  stdlib reader (7z/RAR/CAB/ARJ/LZH/ZOO/ACE/
  StuffIt/BinHex/PAR2/zpaq kin) shipped under
  media instead of failing closed like zstd/lz4/
  snappy/lzop, and a UTF-32 secret in media was
  not judged like its UTF-16 twin.
- Which: a plant named only through a symlinked
  directory or a symlinked file inside cwd (the
  hardlink twin lives outside the tree) resolved
  trusted; a clean tool beside a small symlinked
  dir, a symlink cycle and a FIFO still resolves.
- Shell launch (run62 residual): validate_launch_
  target refused every 8.3 component, including a
  root/ancestor spelling (RUNNER~1 under TEMP,
  PROGRA~1) of an ordinary document, so a file
  created under that root could not be opened by
  its created spelling.  Ancestor short components
  are allowed after the resolved/spelled target
  passes extension and secret-name checks; a
  short final component (the tail alias itself),
  an executable/unknown type without exact
  approval, and secret names under a short
  ancestor stay refused.  Windows-simulated with
  literal short-name directories on any host.
"""
import os
import time
from pathlib import Path

import pytest

os.environ["FRIDAY_DRY_RUN"] = "1"

V = "Xq7!" + "zebra9Kite"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text


@pytest.mark.parametrize("form", [
    "valkey-cli SET feature {v}",
    "keydb-cli SET feature {v}",
    "redis-cli LPUSH feature {v}",
    "redis-cli RPUSH feature {v}",
    "redis-cli SADD feature {v}",
    "redis-cli PUBLISH feature {v}",
    "redis-cli APPEND feature {v}",
    "redis-cli SETNX feature {v}",
    "redis-cli GETSET feature {v}",
    "redis-cli ZADD feature 1 {v}",
    "redis-cli XADD feature * field {v}",
    "redis-cli HSETNX feature field {v}",
    "redis-cli LSET feature 0 {v}",
    "nomad var put feature={v}",
    "wrangler secret put FEATURE {v}",
    "docker secret create feature {v}",
    "podman secret create feature {v}",
    "nerdctl secret create feature {v}",
    "pass insert feature {v}",
    "gopass insert feature {v}",
    "bw create item feature={v}",
    "salt-call pillar.set feature {v}",
    "docker build --build-arg FEATURE={v} .",
    "podman build --build-arg FEATURE={v} .",
    "buildah bud --build-arg FEATURE={v} .",
    "nerdctl build --build-arg FEATURE={v} .",
    "bazel build --define FEATURE={v} //x",
    "meson setup build -Dfeature={v}",
    "packer build -var feature={v} x.json",
    "flock /tmp/x FEATURE={v} printenv",
    "parallel FEATURE={v} printenv ::: x",
    "watch FEATURE={v} printenv",
    "chronic FEATURE={v} printenv",
    "eatmydata FEATURE={v} printenv",
    "fakeroot FEATURE={v} printenv",
    "proot FEATURE={v} printenv",
    "machinectl shell FEATURE={v}",
    "chroot /mnt FEATURE={v} printenv",
    "capsh -- FEATURE={v} printenv",
    "setpriv FEATURE={v} printenv",
    "prlimit FEATURE={v} printenv",
    "bubblewrap FEATURE={v} printenv",
    "firejail --private FEATURE={v} printenv",
    "pipenv run FEATURE={v} printenv",
    "nix-shell --run 'FEATURE={v} printenv'",
    "devbox run FEATURE={v} printenv",
    "just FEATURE={v} recipe",
    "scons FEATURE={v}",
    "declare -x FEATURE={v}",
    "declare FEATURE={v}",
    "local FEATURE={v}",
    "readonly FEATURE={v}",
    "typeset -x FEATURE={v}",
    "fish -c 'set -x FEATURE {v}'",
    "psql -c \"insert into t values ('{v}')\"",
    "mysql -e \"insert into t values ('{v}')\"",
    "sqlite3 db \"insert into t values ('{v}')\"",
    "duckdb -c \"insert into t values ('{v}')\"",
    "clickhouse-client --query \"insert into t values ('{v}')\"",
    "cqlsh -e \"insert into t values ('{v}')\"",
    "mongosh --eval \"db.t.insertOne({{f:'{v}'}})\"",
    "psql -c \"update t set f='{v}'\"",
    "influx write feature={v}",
    "mosquitto_pub -t feature -m {v}",
    "nats pub feature {v}",
    "rabbitmqctl set_parameter feature {v}",
])
def test_cli_env_next_families_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize("text", [
    "valkey-cli SET feature enabled",
    "redis-cli LPUSH feature enabled",
    "redis-cli PUBLISH feature enabled",
    "nomad var put feature=enabled",
    "wrangler secret put FEATURE enabled",
    "docker build --build-arg FEATURE=enabled .",
    "bazel build --define FEATURE=enabled //x",
    "meson setup build -Dfeature=enabled",
    "packer build -var feature=enabled x.json",
    "flock /tmp/x FEATURE=enabled printenv",
    "watch FEATURE=enabled printenv",
    "declare -x FEATURE=enabled",
    "local FEATURE=enabled",
    "readonly FEATURE=enabled",
    "psql -c \"insert into t values ('enabled')\"",
    "psql -c \"select * from t\"",
    "influx write feature=enabled",
    "mosquitto_pub -t feature -m enabled",
    "nats pub feature enabled",
    "config FEATURE=" + V + " printenv",
])
def test_cli_env_next_benign_clean(text):
    if text.startswith("config "):
        from friday.secrets_text import redact
        assert redact(text) == text, text
        return
    assert _clean(text), text


@pytest.mark.parametrize("text", [
    "echo {v} | kubectl apply -f -",
    "echo {v} | oc apply -f -",
    "echo {v} | docker load",
    "echo {v} | podman load",
    "echo {v} | ansible-vault encrypt",
    "echo {v} | gpg --encrypt",
    "echo {v} | gpg -e",
    "echo {v} | sops -e /dev/stdin",
    "echo {v} | sqlite3 db",
    "echo {v} | mongosh",
    "echo {v} | redis-cli -x SET feature",
    "echo {v} | valkey-cli -x SET feature",
    "echo {v} | consul kv put feature -",
    "echo {v} | etcdctl put feature",
    "echo {v} | doppler secrets upload",
    "echo {v} | git hash-object --stdin",
    "echo {v} | say",
    "echo {v} | spd-say",
    "echo {v} | flite",
    "echo {v} | termux-clipboard-set",
    "echo {v} | termux-notification",
    "echo {v} | termux-toast",
    "echo {v} | kdialog --msgbox",
    "echo {v} | zenity --info",
    "echo {v} | yad --info",
    "echo {v} | osascript",
    "echo {v} | powershell Set-Clipboard",
    "echo {v} | convert label:@- out.png",
    "echo {v} | magick label:@- out.png",
    "echo {v} | ffmpeg -i pipe: out.mp4",
    "echo {v} | python3 -m json.tool",
    "echo {v} | lua -",
    "echo {v} | csvcut -c1",
    "echo {v} | xmllint --format -",
    "echo {v} | recode utf8..utf16",
    "echo {v} | dos2unix",
    "echo {v} | unix2dos",
    "echo {v} | uconv -x any",
    "echo {v} | detab",
    "echo {v} | entab",
    "echo {v} | lz4",
    "echo {v} | brotli",
    "echo {v} | xdg-open /dev/stdin",
    "echo {v} | gio open /dev/stdin",
    "say <<< {v}",
    "kubectl apply -f - <<< {v}",
    "lz4 <<< {v}",
    "cat <<EOF | say\n{v}\nEOF",
    "cat <<EOF | kubectl apply -f -\n{v}\nEOF",
    "say <<EOF\n{v}\nEOF",
])
def test_stdin_next_consumers_masked(text):
    assert _masked(text.format(v=V)), text


@pytest.mark.parametrize("text", [
    "echo hello | say",
    "echo hello | termux-notification",
    "echo hello | lz4",
    "echo hello | brotli",
    "echo hello | zenity --info",
    "echo hello | csvcut -c1",
    "cat <<EOF\nhello world\nEOF",
])
def test_stdin_next_benign_clean(text):
    assert _clean(text), text


_ASSIGN_NEXT = [
    "TRIBE", "CLAN", "SUBCASTE", "MOTHERTONGUE",
    "NATIVELANGUAGE", "RETINA", "IRIS", "HANDWRITING",
    "PERMIT", "ADMISSION", "ENROLLMENT", "RESIDENCY",
    "DOMICILE", "QUALIFICATION", "MARKS", "GRADE",
    "THYROID", "HYPERTENSION", "EPILEPSY", "MIGRAINE",
    "ARTHRITIS", "HEPATITIS", "TUBERCULOSIS", "CHRONIC",
    "REHAB", "COUNSELLING", "COUNSELING", "PHARMACY",
    "DOCTOR", "SURGEON", "CLINIC", "XRAY", "ULTRASOUND",
    "ECG", "SUGAR", "KIDNEY", "LIVER", "LUNG", "DENTAL",
    "VISION", "HEARING", "WHEELCHAIR", "SPECTACLES",
    "CONTRACEPTIVE", "FEVER", "DISEASE", "ILLNESS",
    "DISORDER", "INFECTION", "WAGE", "INCENTIVE",
    "REMITTANCE", "FOREX", "MUTUALFUND", "SHARES",
    "TRADING", "PORTFOLIO", "CAPITALGAINS", "TAXRETURN",
    "INVOICE", "BILLING", "PAYMENT", "REFUND",
    "CASHBACK", "DEBIT", "TRANSACTION", "PASSBOOK",
    "CHEQUE", "INSTALLMENT", "INSTALMENT", "DEPOSIT",
    "BROKERAGE", "STAMPDUTY", "KHATA", "OUTSTANDING",
    "DUES", "NEFT", "RTGS", "IMPS",
    "BLOODGROUP", "MARITALSTATUS", "EMERGENCYCONTACT",
    "NEXTOFKIN", "CREDITCARD", "DEBITCARD",
    "RATIONCARD", "BANKACCOUNT", "SAVINGSACCOUNT",
    "CURRENTACCOUNT", "LOANACCOUNT", "DEMATACCOUNT",
    "MEDICALRECORD", "HEALTHRECORD", "PATIENTRECORD",
    "CRIMINALRECORD", "EMPLOYMENTRECORD",
    "INSURANCEPOLICY", "HEALTHPOLICY", "LIFEPOLICY",
    "MOTORPOLICY", "SALARYAMOUNT", "INCOMEAMOUNT",
    "LOANAMOUNT", "RENTAMOUNT", "PREMIUMAMOUNT",
    "RESPIRATORYRATE", "OXYGENLEVEL", "SUGARLEVEL",
    "CHOLESTEROLLEVEL", "ACCOUNTNUMBER", "CARDNUMBER",
    "PASSPORTNUMBER", "LICENCENUMBER", "LICENSENUMBER",
    "POLICYNUMBER", "CLAIMNUMBER", "VOTERID",
    "EMPLOYEEID", "STUDENTID", "HALLTICKET",
    "SEATNUMBER", "BIRTHDATE", "DEATHDATE",
    "WEDDINGDATE", "ANNIVERSARYDATE", "JOININGDATE",
    "RETIREMENTDATE", "ADMISSIONDATE", "CREDITLIMIT",
    "FAMILYNAME", "FATHERNAME", "MOTHERNAME",
    "SPOUSENAME", "CHILDNAME", "GUARDIANNAME",
    "OXYGEN_LEVEL", "SUGAR_LEVEL", "CHOLESTEROL_LEVEL",
    "RESPIRATORY_RATE", "BANK_STATEMENT",
    "ACCOUNT_STATEMENT", "CARD_STATEMENT",
    "MEDICAL_REPORT", "LAB_REPORT", "BLOOD_REPORT",
    "HEALTH_REPORT", "CREDIT_REPORT",
    "DISCHARGE_SUMMARY", "MEDICAL_SUMMARY",
    "HEALTH_SUMMARY", "MEDICAL_HISTORY",
    "FAMILY_HISTORY", "EMPLOYMENT_HISTORY",
    "CREDIT_HISTORY", "PAYMENT_HISTORY",
    "PERSONAL_DETAILS", "BANK_DETAILS",
    "ACCOUNT_DETAILS", "PAYMENT_DETAILS",
    "PERSONAL_INFORMATION", "MEDICAL_INFORMATION",
    "FINANCIAL_INFORMATION", "PRINCIPAL_AMOUNT",
    "DEPOSIT_AMOUNT", "REFUND_AMOUNT",
    "PAYMENT_AMOUNT", "TRANSACTION_LIMIT",
    "WITHDRAWAL_LIMIT", "DEBIT_LIMIT", "CENTER_CODE",
    "CENTRE_CODE", "ADMISSION_NUMBER",
    "ENROLLMENT_NUMBER", "PERMIT_NUMBER",
    "GUARDIAN_CONTACT", "NOMINEE_CONTACT",
    "FOO_TRIBE", "FOO_THYROID", "FOO_WAGE",
    "FOO_PAYMENT", "TRIBE2", "THYROID2", "WAGE2",
]


@pytest.mark.parametrize("key", _ASSIGN_NEXT)
def test_assignment_next_masked(key):
    assert _masked(key + "=" + V), key
    assert _masked(
        "tool --" + key.lower().replace("_", "-")
        + " " + V), key
    assert _masked(
        "tool --" + key.lower().replace("_", "-")
        + "=" + V), key


@pytest.mark.parametrize("text", [
    "vision_type=demo",
    "doctor_type=demo",
    "payment_type=demo",
    "invoice_type=demo",
    "trading_type=demo",
    "grade_level=demo",
    "history_type=demo",
    "report_type=demo",
    "statement_type=demo",
    "wager=demo",
    "clanless=demo",
    "tribes=demo",
    "doctorate=demo",
    "paymently=demo",
    "tradingview=demo",
    "sharesome=demo",
    "tool --vision-type demo",
    "tool --grade-level demo",
    "tool --report-type demo",
])
def test_assignment_next_benign_kept(text):
    assert _clean(text), text


def test_redact_repeat_next_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for unit, count in (
            ("echo synthetic123 | say ", 3000),
            ("echo synthetic123 | kubectl apply -f - ",
             2000),
            ("echo synthetic123 | lz4 ", 3000),
            ("docker build --build-arg FEATURE="
             "synthetic123 . ", 2000),
            ("valkey-cli LPUSH feature synthetic123 ",
             3000),
            ("flock /tmp/x FEATURE=synthetic123 "
             "printenv ", 3000),
            ("declare -x FEATURE=synthetic123 ", 4000),
            ("tool --tribe synthetic123 ", 4000),
            ("psql -c \"insert into t values "
             "('synthetic123')\" ", 2000),
            ("echo hello | say ", 3000),
            ("join a b ", 5000),
            ("comm a b ", 5000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit
    for text in (
            " ".join(f"TRIBE{i}=value{i}"
                     for i in range(6000)),
            " ".join(f"FEATURE{i}=value{i}"
                     for i in range(8000)),
            " ".join(f"tool --tribe{i} value{i}"
                     for i in range(4000)),
            " ".join(f"password{i}: value{i}"
                     for i in range(4000))):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0


def test_env_next_families_blocked_toolchain_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = [
        "FOO_CACHE_DIR", "FOO_DATA_DIR", "FOO_STATE_DIR",
        "FOO_CONFIG_DIR", "FOO_LOG_DIR", "FOO_TMP_DIR",
        "FOO_RUNTIME_DIR", "FOO_PROFILE_DIR",
        "FOO_USER_DATA_DIR", "FOO_SESSION_DIR",
        "FOO_CREDENTIAL_DIR", "FOO_SECRET_DIR",
        "FOO_TOKEN_DIR", "FOO_KEY_DIR", "FOO_CERT_DIR",
        "FOO_VAULT_DIR", "FOO_WALLET_DIR", "FOO_SSH_DIR",
        "FOO_GPG_HOME", "FOO_GNUPG_HOME",
        "FOO_PASSWORD_STORE", "FOO_KEYCHAIN",
        "FOO_HISTFILE", "FOO_HISTORY_FILE",
        "LESSHISTFILE",
        "CIRCLECI_BUILD", "TRAVIS_BUILD",
        "APPVEYOR_BUILD", "BUILDKITE_BUILD",
        "DRONE_BUILD", "WOODPECKER_BUILD",
        "GITEA_INSTANCE", "FORGEJO_INSTANCE",
        "TEKTON_TASK", "CONSUL_DATACENTER",
        "TRIBE", "CLAN", "THYROID", "HYPERTENSION",
        "EPILEPSY", "MIGRAINE", "ARTHRITIS",
        "HEPATITIS", "TUBERCULOSIS", "PHARMACY",
        "WAGE", "INCENTIVE", "REMITTANCE", "FOREX",
        "SHARES", "TRADING", "PORTFOLIO", "REFUND",
        "CASHBACK", "PASSBOOK", "INSTALLMENT",
        "DEPOSIT", "BROKERAGE", "OUTSTANDING", "DUES",
        "NEFT", "RTGS", "IMPS", "BLOODGROUP",
        "CREDITCARD", "BANKACCOUNT", "MEDICALRECORD",
        "FOO_TRIBE", "FOO_THYROID", "FOO_WAGE",
    ]
    keep = [
        "REQUEST_ID", "TRACE_ID", "BUILD_ID",
        "CARGO_HOME", "JAVA_HOME", "GEM_HOME",
        "COMPOSER_HOME", "VIRTUAL_ENV", "FOO_HOME",
        "SERVICE_NAME", "NODE_PATH", "GOPATH",
        "ANDROID_HOME", "XDG_CONFIG_HOME",
        "XDG_RUNTIME_DIR", "XDG_DATA_HOME",
    ]
    source = {name: "/tmp/x" for name in blocked + keep}
    source["PATH"] = "/usr/bin"
    source["DISPLAY"] = ":0"
    env = scrubbed_env(
        source=source,
        extra_keep=blocked + keep + list(GUI_ENV_KEEP))
    for name in blocked:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name
    assert env.get("DISPLAY") == ":0"


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = [
        "X-Tribe", "X-Clan", "X-Subcaste",
        "X-Mothertongue", "X-Retina", "X-Iris",
        "X-Permit", "X-Admission", "X-Enrollment",
        "X-Residency", "X-Domicile", "X-Thyroid",
        "X-Hypertension", "X-Epilepsy", "X-Migraine",
        "X-Arthritis", "X-Hepatitis", "X-Tuberculosis",
        "X-Pharmacy", "X-Surgeon", "X-Clinic",
        "X-Xray", "X-Ultrasound", "X-Kidney",
        "X-Liver", "X-Dental", "X-Vision", "X-Hearing",
        "X-Wage", "X-Incentive", "X-Remittance",
        "X-Forex", "X-Shares", "X-Trading", "X-Refund",
        "X-Cashback", "X-Installment", "X-Deposit",
        "X-Brokerage", "X-Outstanding", "X-Dues",
        "X-Neft", "X-Rtgs", "X-Imps",
        "X-Flyio", "X-Scaleway", "X-Loggly",
        "X-Papertrail", "X-Rollbar", "X-Bugsnag",
        "X-Honeybadger", "X-Airbrake",
        "X-Launchdarkly", "X-Splitio", "X-Optimizely",
        "X-Heap", "X-Fullstory", "X-Logrocket",
        "X-Marketo", "X-Pardot", "X-Outreach",
        "X-Salesloft", "X-Gong", "X-Chorus",
        "X-Cashfree", "X-Payu", "X-Sparkpost",
        "X-Mandrill", "X-Plivo", "X-Vonage",
        "X-Messagebird", "X-Sinch", "X-Bandwidth",
        "X-Telnyx", "X-Frontegg", "X-Stytch",
        "X-Workos", "X-Descope", "X-Fusionauth",
        "X-Cognito",
        "X-Invoices", "X-Refunds",
        "XTribe", "XThyroid", "XWage", "XHypertension",
        "XScaleway", "XLoggly", "XPapertrail",
        "XRollbar", "XBugsnag", "XHoneybadger",
        "XLaunchdarkly", "XOptimizely", "XFullstory",
        "XLogrocket", "XMarketo", "XSalesloft",
        "XCashfree", "XSparkpost", "XMandrill",
        "XMessagebird", "XBandwidth", "XTelnyx",
        "XFrontegg", "XStytch", "XWorkos",
        "XDescope", "XFusionauth", "XCognito",
    ]
    keep = [
        "X-Request-Id", "X-Correlation-Id",
        "Traceparent", "X-Trace-Id", "Accept",
        "Accept-Language", "User-Agent", "Content-Type",
        "Cache-Control", "X-Api-Version",
        "X-Client-Version", "X-Platform", "ETag",
        "X-Doctorate", "X-Paymently", "X-Tradingview",
        "X-Sharesome", "X-Wager", "X-Clanless",
        "X-Tribes",
        "X-Heaped", "X-Secretary", "X-Tokenizer",
    ]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod20",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_next_forbidden_names():
    bi = _installer()
    stems = [
        "tribe", "clan", "subcaste", "mothertongue",
        "nativelanguage", "retina", "iris",
        "handwriting", "permit", "admission",
        "enrollment", "residency", "domicile",
        "qualification", "marks", "grade", "thyroid",
        "hypertension", "epilepsy", "migraine",
        "arthritis", "hepatitis", "tuberculosis",
        "chronic", "rehab", "counselling",
        "counseling", "pharmacy", "surgeon", "clinic",
        "xray", "ultrasound", "ecg", "sugar", "kidney",
        "liver", "lung", "dental", "vision", "hearing",
        "wheelchair", "spectacles", "contraceptive",
        "fever", "disease", "illness", "disorder",
        "infection", "wage", "incentive", "remittance",
        "forex", "mutualfund", "shares", "trading",
        "portfolio", "capitalgains", "taxreturn",
        "refund", "cashback", "passbook",
        "installment", "instalment", "deposit",
        "brokerage", "stampduty", "khata",
        "outstanding", "dues", "neft", "rtgs", "imps",
        "bloodgroup", "maritalstatus",
        "emergencycontact", "nextofkin", "creditcard",
        "debitcard", "bankaccount", "medicalrecord",
        "insurancepolicy", "salaryamount",
        "accountnumber", "voterid", "employeeid",
        "hallticket", "birthdate", "creditlimit",
    ]
    for stem in stems:
        assert bi._forbidden_shipped(
            (stem + ".txt",)), stem
    suffixes = [
        ".dicom", ".dcm", ".hl7", ".fhir", ".ofx",
        ".qif", ".qbo", ".tally", ".jwt", ".bearer",
        ".oauth", ".saml", ".oidc", ".wifi", ".vpn",
        ".wg", ".ledger", ".journal", ".deed", ".will",
    ]
    for suffix in suffixes:
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    dirs = [
        ".heroku", ".render", ".digitalocean",
        ".linode", ".vultr", ".hetzner", ".scaleway",
        ".cloudflare", ".fastly", ".akamai", ".sentry",
        ".datadog", ".newrelic", ".splunk", ".elastic",
        ".grafana", ".prometheus", ".loggly",
        ".papertrail", ".rollbar", ".bugsnag",
        ".honeybadger", ".airbrake", ".launchdarkly",
        ".optimizely", ".amplitude", ".mixpanel",
        ".segment", ".heap", ".fullstory", ".hotjar",
        ".logrocket", ".posthog", ".intercom",
        ".zendesk", ".freshdesk", ".hubspot",
        ".salesforce", ".marketo", ".stripe",
        ".adyen", ".checkout", ".braintree",
        ".square", ".razorpay", ".cashfree", ".payu",
        ".twilio", ".sendgrid", ".mailgun",
        ".postmark", ".sparkpost", ".mandrill",
        ".plivo", ".vonage", ".messagebird", ".sinch",
        ".bandwidth", ".telnyx", ".authy", ".okta",
        ".auth0", ".clerk", ".stytch", ".workos",
        ".descope", ".cognito", ".pass", ".gopass",
        ".bw", ".keepassxc", ".1password",
        ".lastpass", ".dashlane", ".nordpass",
        ".proton", ".signal", ".telegram",
        ".whatsapp", ".discord", ".slack", ".zoom",
        ".teams", ".webex", ".chrome", ".firefox",
        ".brave", ".opera", ".edge", ".safari",
        ".vivaldi", ".arc", ".i2p", ".matrix",
        ".element", ".session", ".threema", ".wire",
    ]
    for directory in dirs:
        assert bi._forbidden_shipped(
            (directory, "foo")), directory
    for name in ("google-services.json",
                 "GoogleService-Info.plist",
                 "history.json", "bookmarks.json"):
        assert bi._forbidden_shipped((name,)), name
    for name in ("notes.txt", "tribe-guide.txt",
                 "doctor-guide.txt", "payment-guide.txt",
                 "data.csv", "certs/foo", "media/foo",
                 "readme.md"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_archive_magics_fail_closed(
        tmp_path):
    bi = _installer()
    secret = ("password: " + "Xq7!").encode() \
        + b"zebra9Kite"
    magics = [
        b"7z\xbc\xaf\x27\x1c",
        b"Rar!\x1a\x07\x00",
        b"Rar!\x1a\x07\x01\x00",
        b"MSCF",
        b"\x60\xea\x1e\x00",  # ARJ header
        b"-lh5-",             # LZH
        b"ZOO \xdc\xa7\xc4\xfd",  # ZOO
        b"**ACE**",           # ACE
        b"StuffIt",           # StuffIt
        b"(This file must be converted with BinHex",
        b"PAR2\x00PKT",       # PAR2
        b"zPQ",               # zpaq
        b"RZIP",              # rzip
        b"LRZI",              # lrzip
        b"LZH0",              # lzham
    ]
    for magic in magics:
        path = tmp_path / "a.jpg"
        # No stdlib reader can prove the embedded
        # archive clean, exactly like zstd/lz4/snappy.
        path.write_bytes(
            b"\xff\xd8" + magic + b"\x00" * 200
            + b"\xff\xd9")
        assert bi._content_has_secret(path) is True, \
            magic
    # UTF-32 secret in media, judged like UTF-16.
    for encoding in ("utf-32-le", "utf-32-be"):
        path = tmp_path / "a.jpg"
        path.write_bytes(
            b"\xff\xd8"
            + secret.decode().encode(encoding)
            + b"\xff\xd9")
        assert bi._content_has_secret(path) is True, \
            encoding
    # Clean entropy media is not flagged by the new
    # magic candidates.
    path = tmp_path / "h.jpg"
    path.write_bytes(
        b"\xff\xd8" + bytes(
            (i * 167 + 13) % 256 for i in range(65536))
        + b"\xff\xd9")
    assert bi._content_has_secret(path) is False


def test_which_symlinked_dir_and_file_plant_refused(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    outside = tmp_path / "outside"
    for directory in (cwd, tools, outside):
        directory.mkdir(parents=True, exist_ok=True)
    # On Windows a bare name resolves through PATHEXT,
    # so the fixtures carry .exe there and the env
    # states the PATHEXT order judged; POSIX fixtures
    # stay extensionless and executable.
    suffix = ".exe" if os.name == "nt" else ""
    env = {"PATH": str(tools)}
    if os.name == "nt":
        env["PATHEXT"] = ".EXE;.CMD"

    def _link_or_skip(make, *args, **kwargs):
        # Symlink creation needs privilege/developer
        # mode on Windows (WinError 1314) and hardlinks
        # a link-capable filesystem: the fixture shape
        # is unavailable there, not a resolver verdict.
        try:
            make(*args, **kwargs)
        except (OSError, NotImplementedError):
            pytest.skip("link creation unavailable")

    clean = tools / ("clean" + suffix)
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    # Plant named only through a symlinked directory
    # inside cwd: the hardlink twin lives outside
    # the tree, so a scan that never follows the
    # link cannot see the identity.
    planted = outside / ("planted" + suffix)
    planted.write_text("y", encoding="utf-8")
    planted.chmod(0o755)
    _link_or_skip(
        os.link, planted, tools / ("realdir" + suffix))
    _link_or_skip(
        os.symlink, outside, cwd / "linkdir",
        target_is_directory=True)
    # Plant named only through a symlinked file.
    planted2 = outside / ("planted2" + suffix)
    planted2.write_text("z", encoding="utf-8")
    planted2.chmod(0o755)
    _link_or_skip(
        os.link, planted2, tools / ("realfile" + suffix))
    _link_or_skip(os.symlink, planted2, cwd / "linkfile")
    # A symlink cycle and a FIFO are not plants.
    # os.mkfifo does not exist on Windows.
    _link_or_skip(
        os.symlink, cwd, cwd / "cycle",
        target_is_directory=True)
    if hasattr(os, "mkfifo"):
        os.mkfifo(cwd / "fifo")
    monkeypatch.chdir(cwd)
    assert resolve_executable(
        "realdir", env=env) is None
    assert resolve_executable(
        "realfile", env=env) is None
    # A clean tool beside the same links resolves:
    # the followed scan completes instead of
    # refusing everything.  Oracle is identity, not
    # spelling: case, 8.3 and symlinked tmp roots
    # spell the same file differently on Windows.
    got = resolve_executable("clean", env=env)
    assert got is not None
    assert os.path.normcase(os.path.realpath(got)) == \
        os.path.normcase(os.path.realpath(str(clean)))


def _short_root(tmp_path, *parts):
    root = tmp_path.joinpath(*parts)
    root.mkdir(parents=True)
    return root


@pytest.mark.parametrize("parts,filename", [
    (("RUNNER~1", "AppData", "Local", "Temp", "tmpzz9"),
     "summary.md"),
    (("PROFIL~2", "scratch"), "notes.txt"),
    (("EXPORT~1",), "report.txt"),
    (("DOCUME~1", "team"), "brief.txt"),
])
def test_launch_short_ancestor_document_allowed(
        tmp_path, monkeypatch, parts, filename):
    from friday.windows.shell import (
        validate_launch_target)
    root = _short_root(tmp_path, *parts)
    target = root / filename
    target.write_text("body", encoding="utf-8")
    # Relative spelling from the simulated profile
    # root: a rooted POSIX spelling is flag-like on
    # the Windows target and stays refused there.
    monkeypatch.chdir(tmp_path)
    rel = str(Path(*parts) / filename)
    assert validate_launch_target(rel) == rel
    # Forward-slash spelling of the same target.
    slashed = rel.replace("\\", "/")
    assert validate_launch_target(slashed) == slashed


def test_launch_short_ancestor_windows_spelling():
    from friday.windows.shell import (
        validate_launch_target)
    for target in (
            r"C:\Users\RUNNER~1\Temp\notes.txt",
            r"C:\PROGRA~1\app\readme.txt",
            r"C:\Users\bob\DOCUME~1\notes.txt",
            r"RUNNER~1\notes.txt"):
        assert validate_launch_target(target) == target


@pytest.mark.parametrize("target", [
    r"C:\Users\bob\PASSWO~1.txt",
    r"C:\Users\RUNNER~1\Temp\CREDEN~1.json",
    r"C:\Users\RUNNER~1",
    "PASSWO~1.txt",
    "RUNNER~1",
])
def test_launch_short_tail_alias_refused(target):
    from friday.windows.shell import (
        validate_launch_target)
    with pytest.raises(Exception) as excinfo:
        validate_launch_target(target)
    assert "8.3" in str(excinfo.value)


def test_launch_short_ancestor_secret_and_exec_gates(
        tmp_path, monkeypatch):
    from friday.windows.shell import (
        validate_launch_target)
    root = _short_root(
        tmp_path, "RUNNER~1", "Temp", "tmpgate")
    monkeypatch.chdir(tmp_path)
    rel_root = Path("RUNNER~1", "Temp", "tmpgate")
    # Secret names under a short ancestor stay
    # refused: the allowance is conditional on the
    # secret check, not a blanket short-name pass.
    secret_dir = root / "credentials"
    secret_dir.mkdir()
    for target in (root / "credentials.txt",
                   secret_dir / "notes.txt",
                   root / ".ssh" / "notes.txt"):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
        rel = str(rel_root / target.relative_to(root))
        with pytest.raises(Exception):
            validate_launch_target(rel)
    # Executable/unknown types under a short
    # ancestor still need exact approval naming
    # the target; exact approval then launches.
    for name in ("evil.exe", "archive.zip"):
        target = str(rel_root / name)
        with pytest.raises(Exception):
            validate_launch_target(target)
        assert validate_launch_target(
            target, approved_target=target) == target
    # A document-named symlink under a short
    # ancestor to an executable still needs exact
    # approval.
    exe = root / "real.exe"
    exe.write_text("x", encoding="utf-8")
    link = root / "notes.txt"
    os.symlink(exe, link)
    with pytest.raises(Exception):
        validate_launch_target(
            str(rel_root / "notes.txt"))
