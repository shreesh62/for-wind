"""Prod18 lane D holdouts: adversarial latency/security.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends.  Defects pinned here:

- CLI/env credential grammar next families: vault
  write / CI secret-set positionals (bitbucket/
  circleci/travis/appveyor/buildkite/drone/sops),
  systemd-run/kubectl-run/sudo/ssh env-prefix,
  defaults/reg/yarn/pnpm/pip/poetry/conda config
  and twine -p frames under an innocuous key with a
  credential-shaped value; benign enabled/region/
  registry values stay clean.
- Stdin consumers next families: secret-tool/
  mysql/psql/ldap/smbclient/grpcurl/aws-s3/gsutil/
  rclone/ssh/scp/curl-upload/httpie/git-credential
  read the piped value whole, and strings/dd/
  xargs/tee/cat/split/csplit/sponge/interpreter
  transform pipes print or file it transformed
  (credential-shaped only: echoed hello to tee/cat
  stays usable), in pipe, here-string, heredoc
  and cat-heredoc forms.
- Assignment/flag identity/health/financial stems
  (wages/pension/tax/vat/spouse/guardian/sibling/
  occupation/disability/ethnicity/bmi/glucose/
  vaccine/hospital/premium/mortgage/debt/
  bankruptcy/fico/degree/gpa/vin/uan/epf/pran/vpa/
  cif/visa/citizenship/father/mother/children/
  partner/therapy/pregnancy/hiv/dosage/lease/rent/
  allowance/stipend/scholarship/tuition/balance/
  savings/investment/dividend/payslip/folio/demat
  and kin) and restricted compound tails
  (credit-score/salary-slip/insurance-policy/
  emergency-contact/license-plate) leaked, incl.
  flag-gate misses (pan/payslip/latitude/plate);
  metadata tails stay clean.
- Redaction latency: distinct-key/label pastes
  thrashed the shared memo (clear-all eviction)
  and paid a find() per compound label; repeated
  new CLI/stdin shapes stay inside the unchanged
  2.0s budget.
- Subprocess env: OTEL header credentials, Kerberos
  keytab/SSH_TTY/GSSAPI locators, header/conf/
  home-dir suffixes and the identity/health/
  financial bare+suffix families survived
  extra_keep; toolchain homes stay.
- SSRF redirect: next identity/health/financial
  and service-principal headers, compact spellings
  included, rode cross-origin; ordinary-word
  marker heads (slackware/discordant/striper/
  secretary/tokenizer/balanced) were stripped by
  bare substring and stay now.  DNS answers with
  a private/mapped/link-local member refuse.
- Installer: identity/health/financial stems,
  credential-config/data/model suffixes and
  tool-state/build/cache dirs shipped; bz2/xz
  compressed metadata embedded in media, a zstd
  frame, WOFF2 brotli name data and glTF binary
  metadata shipped; a PE overlay (plain and
  compressed, past the certificate table) shipped
  under the binary exemption.
- Which: a trusted hardlink to a planted file
  twenty levels down the cwd tree, and one past
  the 20000-entry scan bound, resolved trusted;
  a clean singly-linked tool in the same huge
  cwd still resolves.
"""
import bz2
import lzma
import os
import struct
import time
import zlib
from pathlib import Path

import pytest

V = "Xq7!" + "zebra9Kite"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text


@pytest.mark.parametrize("form", [
    "vault write secret/app feature={v}",
    "vault kv patch secret/app feature={v}",
    "bitbucket pipelines variable set FEATURE {v}",
    "circleci context store-secret FEATURE {v}",
    "travis env set FEATURE {v}",
    "appveyor environment set FEATURE {v}",
    "buildkite-agent secret set FEATURE {v}",
    "drone secret add FEATURE {v}",
    "sops set file.yaml '[\"feature\"]' '\"{v}\"'",
    "systemd-run --setenv=FEATURE={v} printenv",
    "kubectl run x --env=FEATURE={v} --image=alpine",
    "sudo FEATURE={v} printenv",
    "ssh host FEATURE={v} printenv",
    "defaults write com.example feature {v}",
    "reg add HKCU\\Software\\App /v Feature /d {v}",
    "yarn config set feature {v}",
    "pnpm config set feature {v}",
    "pip config set global.feature {v}",
    "poetry config feature {v}",
    "conda config --set feature {v}",
    "twine upload -p {v} dist/*",
    "argocd app set app -p feature={v}",
])
def test_cli_env_next_families_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize("text", [
    "vault write secret/app feature=enabled",
    "bitbucket pipelines variable list",
    "sops set file.yaml '[\"feature\"]' '\"enabled\"'",
    "systemd-run --setenv=LOG_LEVEL=debug printenv",
    "kubectl run x --env=LOG_LEVEL=debug --image=alpine",
    "sudo FEATURE=enabled printenv",
    "ssh host FEATURE=enabled printenv",
    "defaults write com.example Lang en_GB",
    "reg add HKCU\\Software\\App /v Lang /d en_GB",
    "yarn config set registry https://registry.example.com",
    "pip config set global.index-url https://example.com",
    "poetry config virtualenvs.create true",
    "conda config --set channel_priority strict",
    "twine upload dist/*",
])
def test_cli_env_next_benign_clean(text):
    assert _clean(text), text


@pytest.mark.parametrize("text", [
    "echo {v} | secret-tool store --label=x feature value",
    "echo {v} | mysql -u bob -p",
    "echo {v} | psql -h example.com",
    "echo {v} | ldapmodify -x -W",
    "echo {v} | smbclient //example.com/share",
    "echo {v} | grpcurl -d @ example.com:443 svc/Method",
    "echo {v} | aws s3 cp - s3://bucket/key",
    "echo {v} | gsutil cp - gs://bucket/key",
    "echo {v} | rclone rcat remote:key",
    "echo {v} | ssh host cat > out.txt",
    "echo {v} | scp /dev/stdin host:out.txt",
    "echo {v} | curl -T - https://example.com/up",
    "echo {v} | http POST https://example.com @-",
    "git credential approve <<< {v}",
    "echo {v} | strings",
    "echo {v} | perl -pe 's/./x/g'",
    "echo {v} | python3 -c 'import sys; print(sys.stdin.read())'",
    "echo {v} | node -e 'process.stdin.pipe(process.stdout)'",
    "echo {v} | ruby -pe '$_=$_.reverse'",
    "echo {v} | dd of=out.bin",
    "echo {v} | xargs echo",
    "echo {v} | tee out.txt",
    "echo {v} | cat > out.txt",
    "echo {v} | split -b 4 - part-",
    "echo {v} | csplit - /x/ '{{*}}'",
    "echo {v} | sponge out.txt",
    "echo {v} | install -m 600 /dev/stdin out.txt",
    "echo {v} | cp /dev/stdin out.txt",
    "cat <<< {v} | nc example.com 9000",
    "cat <<< {v} | tee out.txt",
    "strings <<< {v}",
    "tee out.txt <<< {v}",
    "mysql -u bob <<< {v}",
    "cat <<EOF | strings\n{v}\nEOF",
    "cat <<EOF | mysql -u bob\n{v}\nEOF",
    "strings <<EOF\n{v}\nEOF",
])
def test_stdin_next_consumers_masked(text):
    assert _masked(text.format(v=V)), text


@pytest.mark.parametrize("text", [
    "echo hello | grep x",
    "echo hello | tee out.txt",
    "echo hello | strings",
    "echo hello | dd of=out.bin",
    "echo hello | xargs echo",
    "echo hello | cat > out.txt",
    "echo hello | python3 -c 'import sys'",
    "cat <<EOF\nhello world\nEOF",
])
def test_stdin_next_benign_clean(text):
    assert _clean(text), text


_ASSIGN_NEXT = [
    "WAGES", "PENSION", "TAX", "VAT", "SPOUSE",
    "GUARDIAN", "SIBLING", "OCCUPATION", "EMPLOYMENT",
    "DISABILITY", "ETHNICITY", "RACE", "PRONOUNS",
    "BMI", "CHOLESTEROL", "GLUCOSE", "VACCINE",
    "HOSPITAL", "INSURANCE", "PREMIUM", "DEDUCTIBLE",
    "MORTGAGE", "DEBT", "BANKRUPTCY", "FICO",
    "ROUTING", "DEGREE", "GPA", "VIN", "UAN", "EPF",
    "PRAN", "VPA", "CIF", "VISA", "CITIZENSHIP",
    "FATHER", "MOTHER", "CHILDREN", "PARTNER",
    "THERAPY", "PREGNANCY", "HIV", "DOSAGE", "CLAIM",
    "LEASE", "RENT", "BONUS", "ALLOWANCE", "STIPEND",
    "SCHOLARSHIP", "TUITION", "FEES", "BALANCE",
    "SAVINGS", "INVESTMENT", "DIVIDEND", "PAYSLIP",
    "LATITUDE", "LONGITUDE", "PLATE", "PAN", "FOLIO",
    "DEMAT", "SWIFT", "MICR", "GST", "TAN", "CIN",
    "ESIC", "NPS", "PPF", "EMI", "CTC", "HRA",
    "CREDIT_SCORE", "SALARY_SLIP", "INSURANCE_POLICY",
    "EMERGENCY_CONTACT", "LICENSE_PLATE",
    "BANK_ROUTING", "GPS_LATITUDE", "FOO_WAGES",
    "FOO_TAX", "FOO_SPOUSE", "FOO_INSURANCE",
    "FOO_BALANCE", "WAGES2", "TAX2",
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
    "salary_range=range2",
    "tax_rate=20",
    "insurance_type=health",
    "policy_name=demo",
    "spouse_count=1",
    "guardian_type=parent",
    "latitude_unit=degrees",
    "gpa_scale=4",
    "balance_type=ledger",
    "rent_period=monthly",
    "degree_program=demo",
    "hospital_type=general",
    "game_score=10",
    "packing_slip=demo",
    "privacy_policy=demo",
    "total_amount=10",
    "tool --salary-range range2",
    "tool --tax-rate 20",
    "tool --insurance-type health",
    "tool --policy-name demo",
    "tool --degree-program demo",
    "tool --game-score 10",
])
def test_assignment_next_benign_kept(text):
    assert _clean(text), text


def test_redact_repeat_next_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for unit, count in (
            ("vault write secret/app feature=synthetic123 ", 1500),
            ("echo synthetic123 | tee out.txt ", 3000),
            ("echo synthetic123 | strings ", 3000),
            ("echo synthetic123 | mysql -u bob ", 3000),
            ("tool --wages synthetic123 ", 4000),
            ("WAGES=synthetic123 ", 4000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit
    # Distinct-key/label pastes: memo dedupe must not
    # thrash (clear-all eviction recomputed every
    # judgement) and compound labels are one pass.
    for text in (
            " ".join(f"FEATURE{i}=value{i}"
                     for i in range(8000)),
            " ".join(f"password{i}: value{i}"
                     for i in range(4000)),
            " ".join(f"WAGES{i}=value{i}"
                     for i in range(6000))):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0


def test_env_next_families_blocked_toolchain_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = [
        "OTEL_EXPORTER_OTLP_HEADERS",
        "OTEL_EXPORTER_OTLP_TRACES_HEADERS",
        "KRB5_KTNAME", "SSH_TTY", "GSSAPI_MECH",
        "GSSAPI_CONFIG", "FOO_HEADERS", "FOO_CONF",
        "FOO_HOME_DIR", "FOO_KTNAME",
        "FOO_WAGES", "FOO_PENSION", "FOO_TAX",
        "FOO_SPOUSE", "FOO_GUARDIAN", "FOO_BALANCE",
        "FOO_MORTGAGE", "FOO_INSURANCE", "FOO_DEGREE",
        "FOO_GPA", "FOO_VIN", "FOO_FOLIO",
        "WAGES", "PENSION", "VAT", "SPOUSE",
        "GUARDIAN", "SIBLING", "OCCUPATION",
        "DISABILITY", "ETHNICITY", "BMI", "GLUCOSE",
        "VACCINE", "HOSPITAL", "PREMIUM",
        "DEDUCTIBLE", "MORTGAGE", "DEBT",
        "BANKRUPTCY", "FICO", "DEGREE", "GPA",
        "VIN", "EPF", "PRAN", "VPA", "CIF", "VISA",
        "CITIZENSHIP", "FATHER", "MOTHER",
        "CHILDREN", "PARTNER", "THERAPY",
        "PREGNANCY", "HIV", "DOSAGE", "LEASE",
        "RENT", "ALLOWANCE", "STIPEND",
        "SCHOLARSHIP", "TUITION", "FEES", "BALANCE",
        "SAVINGS", "INVESTMENT", "DIVIDEND",
        "PAYSLIP", "FOLIO", "DEMAT", "LATITUDE",
    ]
    keep = [
        "REQUEST_ID", "TRACE_ID", "BUILD_ID",
        "VERSION_NUMBER", "PORT_NUMBER",
        "CARGO_HOME", "JAVA_HOME", "VIRTUAL_ENV",
        "FOO_HOME", "SERVICE_NAME", "NODE_PATH",
        "FONTCONFIG_FILE", "GOPATH", "ANDROID_HOME",
        "NUGET_PACKAGES", "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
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
        "X-Braintree", "X-Adyen", "X-Postmark",
        "X-Digitalocean", "X-Spouse-Name", "X-Guardian",
        "X-Vin", "X-Gpa", "X-Balance", "X-Mortgage",
        "X-Wages", "X-Pension", "X-Vat", "X-Sibling",
        "X-Occupation", "X-Ethnicity", "X-Bmi",
        "X-Glucose", "X-Vaccine", "X-Hospital",
        "X-Deductible", "X-Debt", "X-Bankruptcy",
        "X-Fico", "X-Degree", "X-Epf", "X-Pran",
        "X-Vpa", "X-Cif", "X-Citizenship", "X-Father",
        "X-Mother", "X-Children", "X-Partner",
        "X-Pregnancy", "X-Hiv", "X-Dosage", "X-Lease",
        "X-Allowance", "X-Stipend", "X-Tuition",
        "X-Savings", "X-Investment", "X-Dividend",
        "X-Payslip", "X-Folio", "X-Splunk",
        "XSpouseName", "XBalance", "XMortgage",
        "XBraintree", "XDigitalocean", "XSplunk",
        "X-Password-Reset", "XPasswordReset",
        "XSlackId", "XUserPassword",
    ]
    keep = [
        "X-Request-Id", "X-Correlation-Id",
        "Traceparent", "X-Trace-Id", "Accept",
        "Accept-Language", "User-Agent", "Content-Type",
        "Cache-Control", "X-Api-Version",
        "X-Client-Version", "X-Platform", "X-Os",
        "X-Browser", "DNT", "Strict-Transport-Security",
        "Content-Security-Policy", "X-Build-Id",
        "X-Version", "X-Release", "X-Locale",
        "X-Timezone", "X-Competitor", "X-Petstore",
        "ETag",
        # Ordinary-word marker heads stay.
        "X-Slackware", "X-Discordant", "X-Striper",
        "X-Secretary", "X-Tokenizer", "X-Balanced",
        "X-Hospitality", "X-Driver", "X-Taxonomy",
    ]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_dns_private_member_refused():
    from friday.safety.web_fetch import (
        SSRFRefusal, resolve_validated)

    def resolver(ips):
        return lambda host, port, proto=0: [
            (2, 1, 6, "", (ip, port)) for ip in ips]

    for ips in (["8.8.8.8", "127.0.0.1"],
                ["::ffff:127.0.0.1"],
                ["fe80::1%eth0"],
                ["0.0.0.0"],
                ["8.8.8.8"] * 65,
                []):
        with pytest.raises(SSRFRefusal):
            resolve_validated(
                "example.com", 443, resolver=resolver(ips))
    assert resolve_validated(
        "example.com", 443,
        resolver=resolver(["8.8.8.8"])) == ("8.8.8.8",)


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod18",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_next_forbidden_names():
    bi = _installer()
    stems = [
        "wages", "vat", "spouse", "guardian",
        "sibling", "occupation", "disability",
        "ethnicity", "bmi", "cholesterol", "glucose",
        "vaccine", "hospital", "premium", "mortgage",
        "debt", "bankruptcy", "credit-score", "fico",
        "payslip", "degree", "gpa", "latitude",
        "longitude", "vin", "license-plate", "epf",
        "pran", "vpa", "cif", "visa", "citizenship",
        "father", "mother", "children", "partner",
        "therapy", "pregnancy", "hiv", "dosage",
        "lease", "rent", "allowance", "stipend",
        "scholarship", "tuition", "balance",
        "savings", "investment", "dividend",
        "bank-routing", "folio", "demat", "swift",
        "gst", "tan", "cin", "esic", "nps", "ppf",
        "emi", "ctc", "hra",
    ]
    for stem in stems:
        assert bi._forbidden_shipped(
            (stem + ".txt",)), stem
    suffixes = [
        ".kubeconfig", ".dockercfg", ".netrc",
        ".npmrc", ".pypirc", ".dbf", ".engine",
        ".mlpackage", ".coreml",
    ]
    for suffix in suffixes:
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    dirs = [
        ".oci", ".openshift", ".composer",
        "node_modules", "venv", "__pycache__",
        "htmlcov", ".nyc_output", "coverage",
        "logs", "log", "tmp", "temp",
    ]
    for directory in dirs:
        assert bi._forbidden_shipped(
            (directory, "foo")), directory
    for name in ("notes.txt", "config.yaml",
                 "service.py", "docker.txt",
                 "secretary.txt", "tokenizer.py",
                 "openai.txt", "author.txt",
                 "source-code.txt", "status-code.txt",
                 "salary-range.txt", "tax-rate.txt",
                 "insurance-type.txt", "readme.md"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_compressed_metadata_next(tmp_path):
    bi = _installer()
    secret = b"password: " + b"Xq7!" + b"zebra9Kite"
    plain = b"x " * 500 + secret
    clean = b"x " * 500 + b"a sunny day"
    cases = [
        # bz2/xz metadata embedded in media payloads.
        ("a.jpg", b"\xff\xd8" + bz2.compress(plain)
         + b"\xff\xd9", True),
        ("b.jpg", b"\xff\xd8" + bz2.compress(clean)
         + b"\xff\xd9", False),
        ("c.jpg", b"\xff\xd8" + lzma.compress(
            plain, format=lzma.FORMAT_XZ)
         + b"\xff\xd9", True),
        ("d.jpg", b"\xff\xd8" + lzma.compress(
            clean, format=lzma.FORMAT_XZ)
         + b"\xff\xd9", False),
        # A zstd frame embedded in media is unprovable.
        ("e.jpg", b"\xff\xd8\x28\xb5\x2f\xfd" + plain
         + b"\xff\xd9", True),
        # glTF binary metadata, own and renamed.
        ("f.glb", b"glTF" + b"\x00" * 100 + secret,
         True),
        ("g.dat", b"glTF" + b"\x00" * 100 + secret,
         True),
        ("h.glb", b"glTF" + b"\x00" * 100
         + b"a sunny day", False),
    ]
    for name, data, expected in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is expected, \
            name


def test_installer_woff2_brotli_metadata(tmp_path):
    brotli = pytest.importorskip("brotli")
    bi = _installer()
    secret = b"password: " + b"Xq7!" + b"zebra9Kite"
    path = tmp_path / "a.woff2"

    def woff2(payload):
        body = brotli.compress(payload)
        header = bytearray(48)
        header[0:4] = b"wOF2"
        struct.pack_into(">I", header, 8, 48 + len(body))
        return bytes(header) + body

    path.write_bytes(woff2(b"x " * 500 + secret))
    assert bi._content_has_secret(path)
    path.write_bytes(woff2(b"x " * 500 + b"a sunny day"))
    assert not bi._content_has_secret(path)


def _pe(overlay, cert=b""):
    head = bytearray(768)
    head[0:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\x00\x00"
    coff = 0x84
    struct.pack_into("<H", head, coff + 2, 1)
    struct.pack_into("<H", head, coff + 16, 240)
    opt = coff + 20
    struct.pack_into("<H", head, opt, 0x20B)
    struct.pack_into("<I", head, opt + 108, 16)
    table = opt + 240
    head[table:table + 8] = b".text\x00\x00\x00"
    struct.pack_into("<I", head, table + 16, 256)
    struct.pack_into("<I", head, table + 20, 512)
    body = bytes(head) + overlay
    if cert:
        cert_at = len(body)
        body += cert
        head2 = bytearray(body[:768])
        entry = opt + 112 + 32
        struct.pack_into("<I", head2, entry, cert_at)
        struct.pack_into("<I", head2, entry + 4,
                         len(cert))
        body = bytes(head2) + body[768:]
    return body


def test_installer_pe_overlay(tmp_path):
    bi = _installer()
    secret = b"password: " + b"Xq7!" + b"zebra9Kite"
    cases = [
        ("clean.exe", _pe(b""), False),
        ("plain.exe", _pe(secret), True),
        ("zlib.exe", _pe(zlib.compress(
            b"x " * 500 + secret)), True),
        ("bz2.dll", _pe(bz2.compress(
            b"x " * 500 + secret)), True),
        # The certificate table is the legitimate
        # overlay resident and is excluded.
        ("cert.exe", _pe(b"", cert=b"\x00" * 64
                         + secret), False),
        # Bytes past the certificate table are
        # overlay again.
        ("aftercert.exe",
         _pe(b"", cert=b"\x00" * 64) + secret, True),
        ("label.exe", _pe(b"password field required"),
         False),
        ("big.exe", _pe(b"\x00" * 5000000 + secret),
         True),
        ("bigclean.exe", _pe(b"\x00" * 5000000), False),
    ]
    for name, data, expected in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is expected, \
            name


def test_which_deep_and_breadth_hardlink_refused(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    for directory in (cwd, tools):
        directory.mkdir(parents=True, exist_ok=True)
    clean = tools / "clean"
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    # Twenty levels down is the same cwd shadow.
    deep = cwd
    for i in range(20):
        deep = deep / ("d%d" % i)
        deep.mkdir()
    planted = deep / "planted"
    planted.write_text("x", encoding="utf-8")
    planted.chmod(0o755)
    os.link(planted, tools / "real")
    monkeypatch.chdir(cwd)
    assert resolve_executable(
        "real", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)


def test_which_breadth_bound_hardlink_refused(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    for directory in (cwd, tools):
        directory.mkdir(parents=True, exist_ok=True)
    clean = tools / "clean"
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    # Past the 20000-entry scan bound the planted
    # file may sit unscanned; a multiply-linked
    # candidate refuses, a clean one still resolves.
    for i in range(20050):
        (cwd / ("f%05d" % i)).write_text(
            "x", encoding="utf-8")
    sub = cwd / "zzsub"
    sub.mkdir()
    planted = sub / "planted"
    planted.write_text("y", encoding="utf-8")
    planted.chmod(0o755)
    os.link(planted, tools / "realbreadth")
    monkeypatch.chdir(cwd)
    assert resolve_executable(
        "realbreadth", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)
