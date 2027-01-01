"""Prod17 lane D holdouts: adversarial latency/security.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends.  Defects pinned here:

- CLI/env credential grammar next families: gh variable
  set --body / chamber write positionals, kubectl/oc set
  env, az appsettings --settings, dokku config:set and
  make assignment frames, cf set-env / git config / aws
  configure set / gcloud config set / npm config set
  space frames under an innocuous key with a
  credential-shaped value; benign region/log-level/
  project values stay clean.
- Stdin consumers next families: sftp -b -, rsync
  --password-file=-, curl --data @-, websocat, openssl
  s_client and the hexdump/basenc/tac/fold/cut/sed/awk/
  jq/yq/sort/uniq/head/tail transform pipes, in pipe,
  here-string and heredoc forms.
- Assignment/flag identity/health/financial stems
  (income/religion/caste/height/weight/allergy/
  medication/beneficiary/maiden/pet/employer/supplier/
  bic/tin/ein) and restricted compound tails
  (driving-licence/ration-card/marriage-certificate/
  sort-code/medical-record/blood-group/marital-status/
  demat-account/credit-limit/security-question and kin)
  leaked; metadata tails and project/status/source-code
  stay clean.
- Redaction latency: repeated label/flag/echo-pipe and
  new CLI shapes stay inside the unchanged 2.0s budget.
- Subprocess env: PHP ini / password-store / vagrant
  locators, identity/health/financial bare and suffix
  families and endpoint-list suffixes survived
  extra_keep; toolchain homes and GUI XDG dirs stay.
- SSRF redirect: identity/health/financial and next
  service-principal headers, compact spellings
  included, rode cross-origin; request/trace/version/
  platform and competitor/petstore names stay.
- Installer: identity/health/financial stems,
  seed/mnemonic/keypair, data/model suffixes and
  credential/tool-state dirs shipped; renamed CRX and
  EPS magics shipped; PNG sPLT compressed palette,
  zlib/gzip metadata embedded in JPEG/GIF/WebP/MP4/
  FLAC/OGG/ID3/WOFF payloads and PDF ASCII85 (alone
  and wrapping Flate) metadata shipped.
- Which: a trusted hardlink to a planted file eight
  levels down the cwd tree, and one planted in a cwd
  subdirectory after the inode cache was warm,
  resolved trusted.
"""
import base64
import gzip
import os
import random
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
    "gh variable set FEATURE_FLAG --body {v}",
    "gh variable set FEATURE_FLAG --body={v}",
    "chamber write app feature {v}",
    "az webapp config appsettings set "
    "--settings FEATURE_FLAG={v}",
    "kubectl set env deploy/x FEATURE_FLAG={v}",
    "oc set env dc/x FEATURE_FLAG={v}",
    "cf set-env app FEATURE_FLAG {v}",
    "dokku config:set app FEATURE_FLAG={v}",
    "make FEATURE_FLAG={v} build",
    "npm config set feature-flag {v}",
    "git config user.signingkey {v}",
    "aws configure set feature_flag {v}",
    "gcloud config set core/feature {v}",
])
def test_cli_env_next_families_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize("text", [
    "gh variable list",
    "chamber list app",
    "kubectl set env deploy/x LOG_LEVEL=debug",
    "oc set env dc/x LOG_LEVEL=debug",
    "cf set-env app LANG en_GB.UTF-8",
    "dokku config:set app LOG_LEVEL=debug",
    "make CC=gcc build",
    "npm config set registry https://registry.example.com",
    "git config user.name John",
    "aws configure set region eu-west-1",
    "gcloud config set project demo",
])
def test_cli_env_next_benign_clean(text):
    assert _clean(text), text


@pytest.mark.parametrize("text", [
    "echo {v} | sftp -b - host",
    "echo {v} | rsync --password-file=- src dst",
    "echo {v} | curl --data @- https://example.com",
    "echo {v} | curl -d @- https://example.com",
    "echo {v} | curl --json @- https://example.com",
    "echo {v} | websocat ws://example.com",
    "echo {v} | openssl s_client -connect example.com:443",
    "printf %s {v} | hexdump -C",
    "echo {v} | basenc --base64",
    "echo {v} | tac",
    "echo {v} | fold -w2",
    "echo {v} | cut -c1-4",
    "echo {v} | sed s/./x/g",
    "echo {v} | awk '{{print}}'",
    "echo {v} | jq -R .",
    "echo {v} | yq .",
    "echo {v} | sort",
    "echo {v} | uniq",
    "echo {v} | head -c 4",
    "echo {v} | tail -c 4",
    "sftp -b - host <<< {v}",
    "hexdump -C <<< {v}",
    "curl --data @- https://example.com <<< {v}",
    "cat <<EOF | hexdump -C\n{v}\nEOF",
    "cat <<EOF | sftp -b - host\n{v}\nEOF",
    "cat <<EOF | curl --data @- https://example.com\n"
    "{v}\nEOF",
])
def test_stdin_next_consumers_masked(text):
    assert _masked(text.format(v=V)), text


@pytest.mark.parametrize("text", [
    "echo hello | grep x",
    "echo hello | tee out.txt",
    "cat <<EOF\nhello world\nEOF",
])
def test_stdin_next_benign_clean(text):
    assert _clean(text), text


_ASSIGN_NEXT = [
    "INCOME", "RELIGION", "CASTE", "HEIGHT", "WEIGHT",
    "ALLERGY", "MEDICATION", "BENEFICIARY", "MAIDEN",
    "PET", "EMPLOYER", "SUPPLIER", "BIC", "TIN", "EIN",
    "BENEFICIARY_NAME", "MOTHER_MAIDEN", "PET_NAME",
    "EMPLOYER_NAME", "SUPPLIER_ID", "BIC_CODE",
    "TIN_NUMBER", "EIN_NUMBER", "FOO_INCOME",
    "FOO_ALLERGY", "FOO_BENEFICIARY", "FOO_EMPLOYER",
    "LINKEDIN_URL", "FACEBOOK_PROFILE",
    "TELEGRAM_HANDLE", "INSTAGRAM_HANDLE",
    "DRIVING_LICENCE", "RATION_CARD",
    "MARRIAGE_CERTIFICATE", "BIRTH_CERTIFICATE",
    "SORT_CODE", "SWIFT_CODE", "GSTIN",
    "MEDICAL_RECORD", "DIAGNOSIS", "PRESCRIPTION",
    "BLOOD_GROUP", "MARITAL_STATUS", "NOMINEE_NAME",
    "WHATSAPP_NUMBER", "BRANCH_CODE", "IFSC_CODE",
    "MICR_CODE", "DEMAT_ACCOUNT", "TRADING_ACCOUNT",
    "LOAN_ACCOUNT", "CREDIT_LIMIT", "DEBIT_CARD",
    "CREDIT_CARD", "SECURITY_QUESTION",
    "DEPARTMENT_NAME", "TEAM_NAME",
    "income2", "allergy2", "beneficiary2",
    # Prod16 stems whose flag form never reached the
    # pattern judge (gate lacked -city/-age/...):
    # assignment masked, --city/--foo-age leaked.
    "CITY", "STATE", "COUNTRY", "PINCODE", "AGE",
    "GENDER", "NATIONALITY", "ATTENDANCE", "RATING",
    "FOO_CITY", "FOO_AGE", "FOO_PET", "FOO_NOMINEE",
    "NOMINEE",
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
    "income_range=range2",
    "height_unit=cm",
    "weight_unit=kg",
    "project_code=demo123",
    "status_code=200",
    "source_code=demo",
    "request_id=reqsynthetic123",
    "trace_id=tracesynthetic123",
    "version_number=1.2.3",
    "service_name=demo",
    "display_name=Demo",
    "file_name=notes.txt",
    "tool --income-range range2",
    "tool --height-unit cm",
    "tool --project-code demo123",
    "tool --file-name notes.txt",
    "tool --service-name demo",
    "tool --supplier-id-type public",
    "tool --token2-count 3",
    "tool --location-type city",
])
def test_assignment_next_benign_kept(text):
    assert _clean(text), text


def test_redact_repeat_next_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for unit, count in (
            ("--password ", 12000),
            ("password ", 20000),
            ("password: ", 12000),
            ("echo synthetic123 | sftp -b - host ",
             1500),
            ("echo synthetic123 | hexdump -C ", 1500),
            ("kubectl set env deploy/x "
             "FEATURE_FLAG=synthetic123 ", 1500),
            ("gh variable set FEATURE_FLAG "
             "--body synthetic123 ", 1500),
            ("tool --income synthetic123 ", 4000),
            ("INCOME=synthetic123 ", 4000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit


def test_env_next_families_blocked_toolchain_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = [
        "PHP_INI_SCAN_DIR", "PHP_INI_PATH", "PHPRC",
        "PASSWORD_STORE_DIR", "VAGRANT_HOME",
        "CONSUL_HTTP_ADDR", "NOMAD_ADDR",
        "ETCDCTL_ENDPOINTS", "KAFKA_BOOTSTRAP_SERVERS",
        "FOO_ADDR", "FOO_SERVERS", "FOO_BROKERS",
        "FOO_SEEDS", "FOO_NODES", "FOO_PEERS",
        "FOO_HOSTS", "FOO_URIS", "FOO_URLS",
        "FOO_ENDPOINTS", "FOO_CONN", "FOO_JDBC",
        "FOO_ODBC", "FOO_INCOME", "FOO_HEIGHT",
        "FOO_WEIGHT", "FOO_ALLERGY", "FOO_MEDICATION",
        "FOO_BENEFICIARY", "FOO_MAIDEN", "FOO_PET",
        "FOO_EMPLOYER", "FOO_SUPPLIER", "FOO_BIC",
        "FOO_TIN", "FOO_EIN", "INCOME", "RELIGION",
        "CASTE", "HEIGHT", "WEIGHT", "ALLERGY",
        "MEDICATION", "BENEFICIARY", "MAIDEN", "PET",
        "EMPLOYER", "SUPPLIER", "BIC", "TIN", "EIN",
        "BENEFICIARY_NAME", "MOTHER_MAIDEN",
        "PET_NAME", "EMPLOYER_NAME", "SUPPLIER_ID",
        "TIN_NUMBER", "EIN_NUMBER", "FOO_INCOME2",
        "INCOME2", "NOMINEE", "FOO_NOMINEE",
    ]
    keep = [
        "REQUEST_ID", "TRACE_ID", "BUILD_ID",
        "VERSION_NUMBER", "PORT_NUMBER",
        "CARGO_HOME", "JAVA_HOME", "VIRTUAL_ENV",
        "FOO_HOME", "SERVICE_NAME", "NODE_PATH",
        "FONTCONFIG_FILE", "GOPATH", "ANDROID_HOME",
        "GEM_HOME", "PNPM_HOME", "XDG_CONFIG_HOME",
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
        "X-Income", "X-Height", "X-Weight", "X-Allergy",
        "X-Medication", "X-Beneficiary-Name",
        "X-Mother-Maiden", "X-Pet-Name",
        "X-Employer-Name", "X-Supplier-Id",
        "X-Bic-Code", "X-Tin-Number", "X-Ein-Number",
        "X-Okta", "X-Clerk", "X-Razorpay", "X-Spotify",
        "X-Linear", "X-Asana", "X-Monday", "X-Clickup",
        "X-Zoom", "X-Teams", "X-Webex", "X-Dropbox",
        "X-Box", "X-Drive", "X-Onedrive", "X-Icloud",
        "X-Samsung", "X-Xiaomi", "X-Huawei", "X-Lenovo",
        "X-Dell", "X-Hp", "X-Intel", "X-Amd",
        "XIncome", "XBeneficiaryName", "XOkta",
        "XRazorpay", "XSupplierId", "XEmployerName",
        "X-Nominee", "XNominee",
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
        "build_installer_prod17",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_next_forbidden_names():
    bi = _installer()
    stems = [
        "income", "religion", "caste", "height",
        "weight", "allergy", "medication",
        "beneficiary", "mother-maiden", "maiden",
        "pet", "employer", "supplier", "bic", "tin",
        "ein", "blood-group", "marital", "nominee",
        "whatsapp", "telegram", "instagram",
        "linkedin", "facebook", "branch", "micr",
        "credit-limit", "debit-card",
        "security-question",
    ]
    for stem in stems:
        assert bi._forbidden_shipped(
            (stem + ".txt",)), stem
    suffixes = [
        ".seed", ".mnemonic", ".keypair", ".orc",
        ".hdf5", ".h5", ".mat", ".safetensors",
        ".gguf", ".onnx", ".pt", ".pth", ".ckpt",
        ".tflite", ".mlmodel", ".dill",
    ]
    for suffix in suffixes:
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    dirs = [
        ".netlify", ".vercel", ".railway", ".fly",
        ".supabase", ".firebase", ".terraform.d",
        ".bitcoin", ".ethereum", ".solana",
        ".metamask", ".snowflake", ".dbt",
        ".airbyte", ".dagster", ".prefect",
    ]
    for directory in dirs:
        assert bi._forbidden_shipped(
            (directory, "foo")), directory
    for name in ("notes.txt", "config.yaml",
                 "service.py", "docker.txt",
                 "secretary.txt", "tokenizer.py",
                 "openai.txt", "author.txt",
                 "source-code.txt", "status-code.txt",
                 "readme.md"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def _png_chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(
                ">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def test_installer_compressed_metadata_next(tmp_path):
    bi = _installer()
    secret = (" password: " + V).encode("utf-8")
    png = (b"\x89PNG\r\n\x1a\n"
           + _png_chunk(b"IHDR", struct.pack(
               ">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)))
    blob = zlib.compress(b"x" * 1000 + secret)
    clean_blob = zlib.compress(b"x" * 1000)
    cases = [
        # PNG sPLT compressed palette metadata.
        ("a.png", png + _png_chunk(
            b"sPLT", b"pal\x00\x08" + blob)
         + _png_chunk(b"IEND", b""), True),
        ("b.png", png + _png_chunk(
            b"sPLT", b"pal\x00\x08" + zlib.compress(
                bytes(range(256)) * 4))
         + _png_chunk(b"IEND", b""), False),
        # Zlib metadata after IEND.
        ("c.png", png + _png_chunk(b"IEND", b"") + blob,
         True),
        # PDF ASCII85, alone and wrapping Flate.
        ("d.pdf", b"%PDF-1.4\nstream\n"
         + base64.a85encode(
             b"hello " * 100 + secret, adobe=True)
         + b"\nendstream\n%%EOF", True),
        ("e.pdf", b"%PDF-1.4\nstream\n"
         + base64.a85encode(
             b"hello world " * 100, adobe=True)
         + b"\nendstream\n%%EOF", False),
        ("f.pdf", b"%PDF-1.4\nstream\n"
         + base64.a85encode(
             zlib.compress(b"hello " * 100 + secret),
             adobe=True)
         + b"\nendstream\n%%EOF", True),
        # Embedded zlib/gzip metadata in media payloads.
        ("g.jpg", b"\xff\xd8\xff\xe1\x00\x10" + blob
         + b"\xff\xd9", True),
        ("h.jpg", b"\xff\xd8\xff\xe1\x00\x10"
         + clean_blob + b"\xff\xd9", False),
        ("i.gif", b"GIF89a" + b"\x00" * 20 + blob,
         True),
        ("j.webp", b"RIFF\x00\x00\x00\x00WEBP" + blob,
         True),
        ("k.mp4", b"\x00\x00\x00\x18ftypisom" + blob,
         True),
        ("l.flac", b"fLaC" + blob, True),
        ("m.ogg", b"OggS" + blob, True),
        ("n.mp3", b"ID3\x03\x00\x00\x00\x00\x00\x00"
         + b"COMM" + struct.pack(">I", 100)
         + b"\x00\x80" + blob, True),
        ("o.woff", b"wOFF" + b"\x00" * 40 + blob,
         True),
        ("p.jpg", b"\xff\xd8"
         + gzip.compress(b"x" * 1000 + secret)
         + b"\xff\xd9", True),
        # Clean entropy data states none and stays fast.
        ("q.jpg", b"\xff\xd8" + bytes(
            random.Random(1).randrange(256)
            for _ in range(200000)) + b"\xff\xd9",
         False),
    ]
    for name, data, expected in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is expected, \
            name


def test_installer_renamed_magics_next(tmp_path):
    bi = _installer()
    secret = (" password: " + V).encode("utf-8")
    # CRX is closed renamed or clean.
    path = tmp_path / "ext.dat"
    path.write_bytes(
        b"Cr24\x02\x00\x00\x00" + b"\x00" * 64 + secret)
    assert bi._content_has_secret(path)
    path.write_bytes(
        b"Cr24\x02\x00\x00\x00" + b"\x00" * 64
        + b"a sunny day")
    assert bi._content_has_secret(path)
    # EPS is media: secret metadata refused, clean ships.
    path.write_bytes(
        b"%!PS-Adobe-3.0\n%%Title: x\n" + b"\x00" * 64
        + secret)
    assert bi._content_has_secret(path)
    path.write_bytes(
        b"%!PS-Adobe-3.0\n%%Title: x\n" + b"\x00" * 64
        + b"a sunny day")
    assert not bi._content_has_secret(path)


def test_which_deep_and_late_hardlink_refused(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    sub = cwd / "sub"
    for directory in (cwd, tools, sub):
        directory.mkdir(parents=True, exist_ok=True)
    clean = tools / "clean"
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    deep = cwd
    for i in range(8):
        deep = deep / ("d%d" % i)
        deep.mkdir()
    planted = deep / "planted"
    planted.write_text("x", encoding="utf-8")
    planted.chmod(0o755)
    os.link(planted, tools / "real")
    (tools / "real").chmod(0o755)
    monkeypatch.chdir(cwd)
    # Warm the inode cache on a clean resolution first.
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)
    # Eight levels down is the same cwd shadow.
    assert resolve_executable(
        "real", env={"PATH": str(tools)}) is None
    # Planted in a subdirectory after the cache warmed:
    # the root mtime does not move, the plant must
    # still be seen.
    planted2 = sub / "planted2"
    planted2.write_text("y", encoding="utf-8")
    planted2.chmod(0o755)
    os.link(planted2, tools / "real2")
    (tools / "real2").chmod(0o755)
    assert resolve_executable(
        "real2", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)
