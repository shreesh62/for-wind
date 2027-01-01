"""Prod15 lane D holdouts: defensive redaction hardening.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends.  Defects pinned here:

- Config/secrets-set positionals: heroku/fly/flyctl/
  railway/render/supabase/doppler/infisical stated the
  value under an innocuous key (FEATURE_FLAG=... or the
  space form) and it shipped whole; selector values
  (--app/--project-ref/--env) and get/list forms state
  no value and stay clean.
- Assignment identity segments: EMAIL=/CLIENT_ID= and
  the restricted *_ID/*_NAME/*_NUMBER/*_ADDRESS/*_DATE
  compounds leaked, while metadata/request_id/trace_id/
  service_name/display_name and metadata tails stay.
- Identity/restricted flags: gate literals existed but
  no pattern judged --email/--client-id/--full-name/
  --restricted values; groupadd/groupmod -p, xh/xhs -a
  and the chef-vault stdin consumer leaked likewise.
- Stdin consumers/encoders: smbpasswd/vncpasswd/pass
  insert/gopass/age/minisign/bw/op/cosign/keybase/
  newusers/gpasswd/runas/sshpass/wrangler/firebase and
  the base64/hasher/openssl pipe frames leaked.
- Subprocess env: loader/debugger/shell-option names
  (PS4 judged as PS after digit-stripping), bare
  identity/auth/service names, restricted compounds
  and identity suffix families survived extra_keep;
  request/trace/build ids, server/bind addresses and
  toolchain homes stay keepable.
- Which: reserved-device spellings (CONIN$/COM0/
  superscript COM/LPT), invisible format/control
  characters in a path spelling, and a trusted name
  hardlinked to a differently named planted cwd file
  resolved trusted.
- SSRF redirect: identity/auth/service header names
  and their compact spellings rode cross-origin;
  request/trace/version/platform and response-policy
  names stay.
- Installer: identity/PII stems, credential-compound
  stems, store/image/archive/game/save suffixes and
  tool-state dirs shipped; renamed media magics and
  compressed PNG/PDF metadata (window-straddling and
  past the old decompression truncation) shipped.
- Redaction latency: gate-literal/charset prefilter
  and config-set/identity repeats stay inside the
  unchanged 2.0s budget.
"""
import os
import struct
import time
import zlib
from pathlib import Path

import pytest

V = "Xq7!" + "zebra9Kite"
MAIL = "person" + "@example.invalid"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text


_CONFIG_SET = [
    "heroku config:set FEATURE_FLAG={v} --app demoapp",
    "heroku config:set FEATURE_FLAG {v} --app demoapp",
    "heroku config set LOG_LEVEL={v} OTHER_FLAG={v}2",
    "heroku config:set FEATURE_FLAG='{v} tail words'",
    "fly secrets set FEATURE_FLAG={v} --app demoapp",
    "fly secrets set FEATURE_FLAG {v}",
    "flyctl secrets set FEATURE_FLAG={v}",
    "flyctl secrets set FEATURE_FLAG {v} --app demoapp",
    "railway variables set FEATURE_FLAG={v}",
    "railway variables set FEATURE_FLAG {v}",
    "railway variables --set FEATURE_FLAG={v}",
    "railway variables --set FEATURE_FLAG {v}",
    "render env set FEATURE_FLAG={v}",
    "render env:set FEATURE_FLAG {v}",
    "supabase secrets set FEATURE_FLAG={v} "
    "--project-ref abcdefghijklmnopqrst",
    "supabase secrets set --project-ref "
    "abcdefghijklmnopqrst FEATURE_FLAG {v}",
    "doppler secrets set FEATURE_FLAG={v} --config dev",
    "doppler secrets set mode {v}",
    "infisical secrets set FEATURE_FLAG={v} --env prod",
    "infisical secrets set FEATURE_FLAG {v} --env prod",
]


@pytest.mark.parametrize("form", _CONFIG_SET)
def test_config_set_positionals_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize("text", [
    "heroku config:get FEATURE_FLAG --app demoapp",
    "heroku config --app demoapp",
    "heroku config:unset FEATURE_FLAG --app demoapp",
    "fly secrets list --app demoapp",
    "flyctl secrets unset FEATURE_FLAG",
    "railway variables",
    "railway variables get FEATURE_FLAG",
    "render env list",
    "supabase secrets list --project-ref "
    "abcdefghijklmnopqrst",
    "doppler secrets get FEATURE_FLAG",
    "infisical secrets get FEATURE_FLAG --env prod",
    "fly to the moon and render the env set design",
])
def test_config_get_list_clean(text):
    assert _clean(text), text


_IDENTITY_ASSIGN = [
    "EMAIL", "email", "CLIENT_ID", "clientId",
    "TENANT_ID", "USER_ID", "MERCHANT_ID",
    "oauth_client_id", "customer_email", "work_phone",
    "email_address", "FULL_NAME", "FIRST_NAME",
    "USERNAME", "PHONE", "ADDRESS", "ACCOUNT_NUMBER",
    "HOME_ADDRESS", "BIRTH_DATE", "host_name",
    "company_name",
]


@pytest.mark.parametrize("key", _IDENTITY_ASSIGN)
def test_assignment_identity_masked(key):
    assert _masked(key + "=" + V), key
    assert _masked(key + ": " + V), key


def test_assignment_email_value_masked():
    from friday.secrets_text import redact
    assert MAIL not in redact("EMAIL=" + MAIL)


@pytest.mark.parametrize("text", [
    "metadata=syntheticmeta123",
    "request_id=reqsynthetic123",
    "trace_id=tracesynthetic123",
    "service_name=demo",
    "display_name=Demo",
    "email_count=3",
    "client_id_type=public",
    "build_id=buildsynthetic123",
    "version_number=1.2.3",
    "server_address=demo.internal",
    "file_name=notes.txt",
    "project_name=demo",
    "correlation_id=corrsynthetic123",
    "span_id=spansynthetic123",
    "job_id=jobsynthetic123",
    "run_id=runsynthetic123",
])
def test_assignment_benign_kept(text):
    assert _clean(text), text


_FLAGS = [
    "--email", "--phone", "--mobile", "--aadhaar",
    "--passport", "--voter", "--dob", "--address",
    "--salary", "--ifsc", "--upi", "--wallet",
    "--imei", "--full-name",
    "--first-name", "--last-name", "--client-id",
    "--tenant-id", "--account-id", "--user-id",
    "--customer-id", "--merchant-id", "--employee-id",
    "--student-id", "--patient-id", "--device-id",
    "--member-id", "--order-id", "--subscription-id",
    "--restricted", "-email", "-phone", "-client-id",
    "-tenant-id", "-full-name", "-restricted",
    "--customer-email", "--oauth-client-id",
    "--account-number", "--home-address",
    "--birth-date",
]


@pytest.mark.parametrize("flag", _FLAGS)
@pytest.mark.parametrize("form", ["{f} {v}", "{f}={v}"])
def test_identity_flag_families_masked(flag, form):
    assert _masked("tool " + form.format(f=flag, v=V))


@pytest.mark.parametrize("text", [
    "tool --email-count 3",
    "tool --client-id-type public",
    "tool --request-id reqsynthetic123",
    "tool --trace-id tracesynthetic123",
    "tool --service-name demo",
    "tool --display-name Demo",
    "tool --phone-type mobile",
    # Bare --username is pinned benign since prod12-d
    # ("a bare username states none", like --author);
    # only --username bob:<value> states a credential.
    "tool --username bob",
    "groupadd bob",
    "xh https://example.com",
])
def test_identity_flag_benign_clean(text):
    assert _clean(text), text


@pytest.mark.parametrize("text", [
    "groupadd -p {v} bob",
    "groupmod -p {v} bob",
    "groupmod --password {v} bob",
    "xh -a bob:{v} https://example.com",
    "xhs -a bob:{v} https://example.com",
    "echo {v} | chef-vault create vault item",
    "chef-vault create vault item <<< {v}",
    "echo {v} | smbpasswd -s bob",
    "echo {v} | vncpasswd",
    "echo {v} | pass insert email/bob",
    "echo {v} | gopass insert bob",
    "echo {v} | age -p -o out.age",
    "echo {v} | minisign -S -m file",
    "echo {v} | bw unlock",
    "echo {v} | op signin",
    "echo {v} | cosign sign image",
    "echo {v} | keybase login",
    "echo {v} | newusers",
    "echo {v} | gpasswd -a bob group",
    "echo {v} | runas /user:bob cmd",
    "echo {v} | sshpass -e ssh bob@host",
    "echo {v} | wrangler secret put FEATURE_FLAG",
    "echo {v} | firebase functions:secrets:set "
    "FEATURE_FLAG",
    "echo {v} | base64",
    "echo {v} | sha256sum",
    "echo {v} | openssl passwd -6 -stdin",
    "smbpasswd -s bob <<< {v}",
    "bw unlock <<EOF\n{v}\nEOF",
    "cat <<EOF | base64\n{v}\nEOF",
])
def test_stdin_consumers_masked(text):
    assert _masked(text.format(v=V)), text


@pytest.mark.parametrize("text", [
    "echo hello | grep x",
    "cat <<EOF\nhello world\nEOF",
    "read -r line <<< hello",
])
def test_stdin_benign_clean(text):
    assert _clean(text), text


def test_redact_repeat_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for unit in (
            "heroku config:set FEATURE_FLAG=synthetic123 "
            "--app demo ",
            "doppler secrets set FEATURE_FLAG "
            "synthetic123 ",
            "EMAIL=" + MAIL + " ",
            "CLIENT_ID=synthetic123 ",
            "passport holder guide ",
            "key=value ",
            "--api-key synthetic123 ",
            "zzzz yyyy xxxx "):
        text = unit * 1500
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit


def test_env_families_blocked_neighbours_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = [
        "PYTHONUSERBASE", "PYTHONPYCACHEPREFIX",
        "NODE_DEBUG", "NODE_REPL_HISTORY", "PERL5DB",
        "SHELLOPTS", "BASHOPTS", "PS4", "GLOBIGNORE",
        "MAILPATH", "GIT_CEILING_DIRECTORIES",
        "SSH_AGENT_PID", "EMAIL", "PHONE", "MOBILE",
        "ADDRESS", "OAUTH", "SAML", "LDAP", "GITHUB",
        "STRIPE", "KUBERNETES", "LOCATION", "GPS",
        "PAYROLL", "CLIENT_ID", "TENANT_ID",
        "FULL_NAME", "DISPLAY_NAME", "ACCOUNT_NUMBER",
        "HOME_ADDRESS", "BIRTH_DATE", "FOO_EMAIL",
        "FOO_GITHUB", "FOO_LOCATION", "FOO_PAYROLL",
        "FOO_OAUTH", "FOO_PASSPORT",
    ]
    keep = [
        "REQUEST_ID", "TRACE_ID", "BUILD_ID",
        "VERSION_NUMBER", "PORT_NUMBER", "BUILD_DATE",
        "RELEASE_DATE", "SERVER_ADDRESS", "BIND_ADDRESS",
        "CARGO_HOME", "JAVA_HOME", "VIRTUAL_ENV",
        "FOO_HOME", "SERVICE_NAME",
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


def test_which_reserved_and_invisible_refused(tmp_path):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    for found, name in (
            ("C:\\Tools\\conin$.exe", "conin$"),
            ("C:\\Tools\\conout$.exe", "conout$"),
            ("C:\\Tools\\COM0", "com0"),
            ("C:\\Tools\\lpt0.exe", "lpt0"),
            ("C:\\Tools\\com\u00b9.exe", "com\u00b9"),
            ("C:\\Tools\\lpt\u00b3.exe", "lpt\u00b3"),
            ("C:\\Tools\\npm.cmd\ufeff", "npm"),
            ("C:\\Tools\\npm.cmd\u200b", "npm"),
            ("C:\\Tools\\npm.cmd\u202e", "npm"),
            ("C:\\Tools\\npm\u00ad.cmd", "npm")):
        assert acceptable_which_hit(found, name) is None, \
            repr(found)
    assert resolve_executable(
        "C:\\Tools\\conin$.exe") is None
    # A regular space inside a component is a real
    # program name, proved on a file that exists: a
    # missing spelled program refuses where existence
    # is decidable (run59: the C:\\Tools spelling
    # asserted not-None on POSIX, where it cannot be
    # stat'ed, and None on Windows, where it can).
    spaced = tmp_path / "my tool.cmd"
    spaced.write_text("x", encoding="utf-8")
    assert acceptable_which_hit(
        str(spaced), "my tool") == str(spaced)
    if os.name == "nt":
        assert acceptable_which_hit(
            "C:\\Tools\\my tool.cmd", "my tool") is None


def test_which_hardlink_other_name_refused(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    cwd.mkdir()
    tools.mkdir()
    planted = cwd / "planted"
    planted.write_text("x", encoding="utf-8")
    planted.chmod(0o755)
    os.link(planted, tools / "real")
    clean = tools / "clean"
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    monkeypatch.chdir(cwd)
    assert acceptable_which_hit(
        str(tools / "real"), "real") is None
    assert resolve_executable(
        "real", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)


def test_redirect_strips_identity_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = [
        "X-Mobile", "X-IMSI", "X-Vehicle-Plate",
        "X-OAuth", "X-SAML", "X-SSO", "X-LDAP",
        "X-Kerberos", "X-SNMP", "X-Refresh", "X-Master",
        "X-Signing", "X-Registry", "X-Kubernetes",
        "X-GitHub", "X-Stripe", "X-Supabase",
        "XPassport", "XMobile", "XEmail", "XAccount",
        "XOauth", "XSecurity", "XMaster", "XGithub",
        "XStripe", "X-Client-Id", "XClientId",
    ]
    keep = [
        "X-Request-Id", "X-Correlation-Id",
        "Traceparent", "X-Trace-Id", "Accept",
        "Accept-Language", "User-Agent", "Content-Type",
        "Cache-Control", "X-Api-Version",
        "X-Client-Version", "X-Platform", "X-Os",
        "X-Browser", "DNT", "Strict-Transport-Security",
        "Content-Security-Policy", "X-Build-Id",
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
        "build_installer_prod15",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_forbidden_names():
    bi = _installer()
    stems = [
        "passport", "aadhaar", "pan", "voter", "phone",
        "mobile", "email", "address", "salary", "ifsc",
        "upi", "imei", "oauth", "saml", "sso", "ldap",
        "kerberos", "snmp", "vnc", "rdp", "ftp",
        "wireguard", "openvpn", "csrf", "refresh",
        "security", "master", "signing", "encryption",
        "psk", "truststore", "keystore",
    ]
    for stem in stems:
        assert bi._forbidden_shipped(
            (stem + ".txt",)), stem
    for name in ("docker-password.txt",
                 "stripe_secret.txt",
                 "session-cookie.txt",
                 "github-token.txt", "aws-credential.txt"):
        assert bi._forbidden_shipped((name,)), name
    suffixes = [
        ".crl", ".csr", ".leveldb", ".rocksdb", ".lmdb",
        ".vcf", ".ics", ".vmdk", ".qcow2", ".aab",
        ".msix", ".tbz2", ".txz", ".zipx", ".pak",
        ".sav", ".gba", ".nds", ".pkl", ".pickle",
        ".joblib",
    ]
    for suffix in suffixes:
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    dirs = [
        ".wine", ".steam", ".conda", ".poetry", ".deno",
        ".bun", ".dotnet", ".vs", ".xcode", ".nix",
        ".bazel", ".venv", ".pytest_cache", ".next",
        ".minecraft",
    ]
    for directory in dirs:
        assert bi._forbidden_shipped(
            (directory, "foo")), directory
    for name in ("notes.txt", "config.yaml",
                 "service.py", "docker.txt",
                 "nginx.conf", "aws-guide.txt",
                 "source-code.txt", "status-code.txt",
                 "secretary.txt", "tokenizer.py"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def _png_chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(
                ">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def _png(payload, kind=b"zTXt"):
    if kind == b"zTXt":
        data = b"Comment\x00\x00" + zlib.compress(payload)
    elif kind == b"iTXt":
        data = (b"Comment\x00\x01\x00\x00\x00"
                + zlib.compress(payload))
    else:
        data = b"Comment\x00" + payload
    return (b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", struct.pack(
                ">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + _png_chunk(kind, data)
            + _png_chunk(b"IEND", b""))


def test_installer_compressed_metadata(tmp_path):
    bi = _installer()
    secret = (" password: " + V).encode("utf-8")
    cases = [
        ("a.png", _png(b"a sunny day " * 30000 + secret),
         True),
        ("b.png", _png(b"a sunny day " * 30000), False),
        ("c.png", _png(secret, b"iTXt"), True),
        ("d.png", _png(b"x" * 1200000 + secret, b"tEXt"),
         True),
        ("e.dat", _png(b"x" * 400000 + secret), True),
        ("f.png", _png(b"hello world " * 1000), False),
    ]
    pdf = (b"%PDF-1.4\n%" + b"a" * 300000 + b"\nstream\n"
           + zlib.compress(b"hello " * 60000 + secret)
           + b"\nendstream\n%%EOF")
    pdf_clean = (b"%PDF-1.4\nstream\n"
                 + zlib.compress(b"hello world " * 1000)
                 + b"\nendstream\n%%EOF")
    cases += [("g.pdf", pdf, True),
              ("h.pdf", pdf_clean, False),
              ("i.dat", pdf, True)]
    for name, data, expected in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is expected, \
            name


def test_installer_renamed_media_magics(tmp_path):
    bi = _installer()
    secret = (" password: " + V).encode("utf-8")
    media = [
        ("ebml", b"\x1aE\xdf\xa3"),
        ("dds", b"DDS "),
        ("amr", b"#!AMR"),
        ("flv", b"FLV"),
        ("rmf", b".RMF"),
        ("aiff", b"FORM\x00\x00\x00\x00AIFF"),
        ("webp", b"RIFF\x00\x00\x00\x00WEBP"),
    ]
    for name, magic in media:
        path = tmp_path / (name + ".dat")
        path.write_bytes(magic + b"\x00" * 64 + secret)
        assert bi._content_has_secret(path), name
        path.write_bytes(
            magic + b"\x00" * 64 + b"a sunny day")
        assert not bi._content_has_secret(path), name
    clean = tmp_path / "clean.dat"
    clean.write_text("hello world", encoding="utf-8")
    assert not bi._content_has_secret(clean)
