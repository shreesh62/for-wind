"""Prod16 lane D holdouts: adversarial latency/security.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends.  Defects pinned here:

- CLI/env credential grammar next families: glab/vault/
  nomad/pulumi config-set positionals, terraform/helm/
  docker/env/export/setx/launchctl/systemctl assignment
  frames under an innocuous key with a credential-shaped
  value, op item fields, fly secrets import, and the
  csrf/mac/ip/gps/location/biometric/conn-str flag
  families plus digit-suffixed flag spellings.
- Stdin consumers next families: age -r/gpg -c,
  cryptsetup, systemd-ask-password, pinentry, login,
  ftp/telnet/nc/socat, curl -K -/wget --input-file=- and
  the od/rev/tr/gzip encoder pipes, in pipe, here-string
  and heredoc forms.
- Assignment identity/auth/service/location stems,
  suffix families and digit spellings leaked, as did
  IBAN=/AUTHORIZATION= with a non-grouped/non-scheme
  value; metadata/request/trace neighbours stay clean.
- Redaction latency: repeated flag/config-set/echo-pipe
  shapes stay inside the unchanged 2.0s budget.
- Subprocess env: loader/debugger/archive-option and
  identity/auth/service/location suffix, bare and
  digit-spelled families survived extra_keep; toolchain
  homes stay keepable.
- SSRF redirect: identity/location/service header
  families and compact/digit spellings rode cross-origin;
  request/trace/version/platform names stay.
- Installer: credential/identity stems (digit spellings
  included), compound tails, data/game suffixes and
  tool-state dirs shipped; renamed closed/media magics
  shipped; PNG ancillary/iCCP and past-32-chunk metadata
  and a PDF secret past the 4MB decompressed cap shipped.
- Which: a cwd-descendant hit, a symlink/hardlink to a
  nested cwd file, and reserved-device spellings under
  NFKC/invisible-mark canonicalisation resolved trusted.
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


@pytest.mark.parametrize("form", [
    "glab variable set FEATURE_FLAG {v}",
    "glab variable set FEATURE_FLAG={v}",
    "vault kv put secret/app FEATURE_FLAG {v}",
    "vault kv put secret/app FEATURE_FLAG={v}",
    "nomad var put app/feature FEATURE_FLAG={v}",
    "pulumi config set featureFlag {v} --secret",
    "terraform apply -var feature_flag={v}",
    "terraform apply -var='feature_flag={v}'",
    "helm install x chart --set featureFlag={v}",
    "helm install x chart --set-string featureFlag={v}",
    "docker run -e FEATURE_FLAG={v} img",
    "docker run --env FEATURE_FLAG={v} img",
    "podman run --env=FEATURE_FLAG={v} img",
    "env FEATURE_FLAG={v} ./app",
    "export FEATURE_FLAG={v}",
    "set FEATURE_FLAG={v}",
    "setx FEATURE_FLAG {v}",
    "launchctl setenv FEATURE_FLAG {v}",
    "systemctl set-environment FEATURE_FLAG={v}",
    "$env:FEATURE_FLAG='{v}'",
    "op item create --title x FEATURE_FLAG={v}",
    "fly secrets import <<< FEATURE_FLAG={v}",
    "echo {v} | podman secret create x -",
    "podman secret create x - <<< {v}",
])
def test_cli_env_next_families_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize("text", [
    "glab variable list",
    "vault kv get secret/app",
    "nomad var get app/feature",
    "pulumi config get featureFlag",
    "terraform apply -var region=eu-west-1",
    "helm install x chart --set replicas=3",
    "docker run -e LOG_LEVEL=debug img",
    "env FOO=bar ./app",
    "export PATH=/usr/bin:/bin",
    "setx EDITOR vim",
    "launchctl setenv LANG en_GB.UTF-8",
    "systemctl set-environment LANG=en_GB.UTF-8",
    "op item get x",
    "fly secrets list --app demoapp",
])
def test_cli_env_benign_clean(text):
    assert _clean(text), text


@pytest.mark.parametrize("flag", [
    "--csrf", "--xsrf", "--mac", "--ip", "--gps",
    "--location", "--biometric", "--fingerprint",
    "--conn-str", "--jdbc-url", "--token2", "--secret2",
    "--password2", "--api-key2", "--auth2", "--session2",
    "--cookie2", "--jwt2", "--bearer2", "--csrf2",
    "--otp2", "--pin2", "--cvv2", "--ssn2", "--iban2",
    "--email2", "--phone2", "--client-id2", "--oauth2",
    "--saml2", "--sso2", "--ldap2", "--github2",
    "--stripe2", "--location2", "--gps2", "--payroll2",
    "-csrf", "-mac", "-gps", "-location",
])
@pytest.mark.parametrize("form", ["{f} {v}", "{f}={v}"])
def test_flag_next_families_masked(flag, form):
    assert _masked("tool " + form.format(f=flag, v=V))


@pytest.mark.parametrize("text", [
    "tool --token2-count 3",
    "tool --email2-type work",
    "tool --location-type city",
    "tool --gps-format decimal",
    "tool --mac-format colon",
    "tool --ip-version 6",
    "tool --csrf-header X-Csrf",
    "tool --biometric-type face",
])
def test_flag_next_benign_clean(text):
    assert _clean(text), text


@pytest.mark.parametrize("text", [
    "echo {v} | age -r age1synthetic",
    "echo {v} | gpg -c",
    "echo {v} | gpg --symmetric",
    "echo {v} | cryptsetup luksAddKey /dev/sda",
    "echo {v} | systemd-ask-password",
    "echo {v} | pinentry",
    "echo {v} | login bob",
    "echo {v} | ftp host",
    "echo {v} | telnet host",
    "echo {v} | nc host 443",
    "echo {v} | ncat host 443",
    "echo {v} | socat - TCP:host:443",
    "echo {v} | curl -K - https://example.com",
    "echo {v} | wget --input-file=-",
    "echo {v} | wget --post-file=- https://example.com",
    "printf %s {v} | od -An -tx1",
    "printf %s {v} | rev",
    "printf %s {v} | tr a-z n-za-m",
    "echo {v} | gzip",
    "echo {v} | gzip | base64",
    "echo {v} | zstd",
    "echo {v} | xz",
    "echo {v} | uuencode out",
    "age -r age1synthetic <<< {v}",
    "gpg -c <<< {v}",
    "cryptsetup luksOpen /dev/sda x <<< {v}",
    "nc host 443 <<< {v}",
    "od -An -tx1 <<< {v}",
    "gzip <<< {v}",
    "age -r age1synthetic <<EOF\n{v}\nEOF",
    "cat <<EOF | gzip\n{v}\nEOF",
    "cat <<EOF | nc host 443\n{v}\nEOF",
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
    "ICCID", "CITY", "STATE", "COUNTRY", "PINCODE",
    "AGE", "GENDER", "NATIONALITY", "ATTENDANCE",
    "RATING", "CLIENT_NUMBER", "HOME_TOWN",
    "DISTRICT_NAME", "STREET_NAME", "HOUSE_NUMBER",
    "ROOM_NUMBER", "SEAT_NUMBER", "TRAIN_NUMBER",
    "NEXT_OF_KIN", "UPI_HANDLE", "PAYMENT_METHOD",
    "CARD_BRAND", "BANK_BRANCH", "SAML2_IDP",
    "LDAP_BIND_DN", "OAUTH2_CLIENT", "SSO_PROVIDER",
    "OIDC_ISSUER", "WEBHOOK_ENDPOINT", "CALLBACK_URL",
    "REDIRECT_URI", "SENTRY_DSN", "POSTHOG_KEY",
    "BIOMETRIC", "FINGERPRINT", "LOCATION", "GPS_COORDS",
    "IBAN", "AUTHORIZATION", "CSRF2", "XSRF2", "MFA2",
    "HMAC2", "NONCE2", "SALT2", "SEED2", "UPI2", "MAC2",
    "SIM2", "PUK2", "ESIM2", "CHASSIS2", "ENGINE2",
    "VEHICLE2", "PLATE2", "PAN2", "VOTER2", "OAUTH2",
    "SAML2", "SSO2", "LDAP2", "GITHUB2", "STRIPE2",
    "KUBERNETES2", "LOCATION2", "GPS2", "PAYROLL2",
    "FOO_JWT", "FOO_CSRF", "FOO_SSN", "FOO_IBAN",
    "FOO_HMAC", "FOO_NONCE", "FOO_SALT", "FOO_ADDRESS",
    "FOO_UPI", "FOO_MAC", "FOO_SIM", "FOO_CHASSIS",
    "FOO_VEHICLE", "FOO_PLATE", "FOO_PAN", "FOO_VOTER",
    "FOO_OAUTH", "FOO_SAML", "FOO_SSO", "FOO_LDAP",
    "FOO_GITHUB", "FOO_STRIPE", "FOO_LOCATION",
    "FOO_GPS", "FOO_PAYROLL", "FOO_BIOMETRIC",
    "FOO_FINGERPRINT", "FOO_ICCID", "FOO_CITY",
    "FOO_STATE", "FOO_COUNTRY", "FOO_PINCODE",
    "FOO_AGE", "FOO_GENDER", "FOO_ATTENDANCE",
    "FOO_RATING", "csrf2", "oauth2", "saml2", "sso2",
    "ldap2", "github2", "location2", "biometric2",
    "iccid2", "pincode2",
]


@pytest.mark.parametrize("key", _ASSIGN_NEXT)
def test_assignment_next_masked(key):
    assert _masked(key + "=" + V), key
    assert _masked(key + ": " + V), key


@pytest.mark.parametrize("text", [
    "request_id=reqsynthetic123",
    "trace_id=tracesynthetic123",
    "build_id=buildsynthetic123",
    "version_number=1.2.3",
    "port_number=8080",
    "build_date=2026-12-31",
    "release_date=2026-12-31",
    "server_address=demo.internal",
    "bind_address=127.0.0.1",
    "service_name=demo",
    "display_name=Demo",
    "project_name=demo",
    "file_name=notes.txt",
    "email_count=3",
    "client_id_type=public",
    "token_count=3",
    "password_length=12",
    "auth_type=oauth",
    "jwt_algorithm=RS256",
    "csrf_header=X-Csrf",
    "otp_length=6",
    "location_type=city",
    "gps_format=decimal",
    "city_name=Thane",
    "state_name=Maharashtra",
    "country_name=India",
    "metadata=syntheticmeta123",
])
def test_assignment_next_benign_kept(text):
    assert _clean(text), text


def test_redact_repeat_next_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for unit, count in (
            ("--password ", 12000),
            ("heroku config:set FEATURE_FLAG=synthetic123 "
             "--app demo ", 1500),
            ("echo synthetic123 | age -r age1synthetic ",
             1500),
            ("vault kv put secret/app FEATURE_FLAG "
             "synthetic123 ", 1500),
            ("glab variable set FEATURE_FLAG synthetic123 ",
             1500),
            ("docker run -e FEATURE_FLAG=synthetic123 img ",
             1500)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit


def test_env_next_families_blocked_toolchain_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = [
        "GZIP", "ZIPOPT", "UNZIPOPT", "GIT_CURL_VERBOSE",
        "HGEDITOR", "HGRCPATH", "CVSEDITOR", "PS1", "PS2",
        "PS3", "HISTFILE", "TERMINFO", "TERMINFO_DIRS",
        "MANPATH", "INFOPATH", "LADSPA_PATH", "DSSI_PATH",
        "LV2_PATH", "VST_PATH", "CLAP_PATH",
        "MAGICK_CONFIGURE_PATH", "GS_LIB", "SASL_PATH",
        "LDAPCONF", "LDAPRC", "PGPASSFILE", "PGHOST",
        "PGPORT", "PGUSER", "PGDATABASE", "PGSERVICEFILE",
        "PGSYSCONFDIR", "MYSQL_TCP_PORT", "TNS_ADMIN",
        "GLIBC_TUNABLES", "MALLOC_CHECK_",
        "MALLOC_PERTURB_", "MALLOC_TRACE",
        "LIBC_FATAL_STDERR_", "COVERAGE_FILE",
        "NODE_V8_COVERAGE", "LOCALDOMAIN",
        "RESOLV_HOST_CONF", "NLSPATH", "TZDIR", "LOCPATH",
        "SAML2_IDP", "LDAP_BIND_DN", "OAUTH2_CLIENT",
        "SSO_PROVIDER", "OIDC_ISSUER", "MFA_DEVICE",
        "ENTITLEMENT_ID", "SUBSCRIPTION_PLAN",
        "PAYMENT_METHOD", "CARD_BRAND", "BANK_BRANCH",
        "UPI_HANDLE", "SEED_BACKUP", "EMERGENCY_CONTACT",
        "NEXT_OF_KIN", "CLIENT_NUMBER", "BIRTH_PLACE",
        "HOME_TOWN", "DISTRICT_NAME", "STREET_NAME",
        "BUILDING_NAME", "FLAT_NUMBER", "HOUSE_NUMBER",
        "ROOM_NUMBER", "SEAT_NUMBER", "TRAIN_NUMBER",
        "ICCID", "FOO_ICCID", "FOO_CITY", "FOO_STATE",
        "FOO_COUNTRY", "FOO_PINCODE", "FOO_AGE",
        "FOO_GENDER", "FOO_NATIONALITY", "FOO_ATTENDANCE",
        "FOO_RATING", "OAUTH2", "SAML2", "SSO2", "LDAP2",
        "GITHUB2", "STRIPE2", "TOKEN2", "SECRET2",
        "CLIENT_ID2", "FOO_TOKEN2", "FOO_OAUTH2",
    ]
    keep = [
        "REQUEST_ID", "TRACE_ID", "BUILD_ID",
        "VERSION_NUMBER", "PORT_NUMBER", "BUILD_DATE",
        "RELEASE_DATE", "SERVER_ADDRESS", "BIND_ADDRESS",
        "CARGO_HOME", "JAVA_HOME", "VIRTUAL_ENV",
        "FOO_HOME", "SERVICE_NAME", "NODE_PATH",
        "FONTCONFIG_FILE", "PYTHONUTF8", "PYTHONUNBUFFERED",
        "GOPATH", "ANDROID_HOME", "GEM_HOME", "PNPM_HOME",
        "DENO_DIR", "BUN_INSTALL", "NUGET_PACKAGES",
        "VCPKG_ROOT", "CMAKE_PREFIX_PATH",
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
        "XAuth2", "XSSO2", "XLDAP2", "X-Iccid", "X-City",
        "X-State", "X-Country", "X-Pincode", "X-Age",
        "X-Gender", "X-Nationality", "X-Attendance",
        "X-Rating", "X-Client-Number", "X-Home-Town",
        "X-District-Name", "X-Street-Name",
        "X-House-Number", "X-Room-Number", "X-Seat-Number",
        "X-OpenAI", "X-Anthropic", "X-Gemini", "X-Cohere",
        "X-Mistral", "X-HuggingFace", "X-Replicate",
        "X-Together", "X-Groq", "X-OpenRouter", "X-Nvidia",
        "X-Vercel", "X-Netlify", "X-Render", "X-Railway",
        "X-Heroku", "X-Fly", "X-Doppler", "X-Infisical",
        "X-Consul", "X-Nomad", "X-CircleCI", "X-Travis",
        "X-Bitbucket", "X-Jira", "X-Confluence",
        "X-Notion", "X-Airtable", "X-Zapier", "X-IFTTT",
        "X-SendGrid", "X-Mailgun", "X-Shopify",
        "X-WooCommerce", "X-Magento", "X-Freshdesk",
        "X-Intercom", "X-Crisp", "X-Drift", "X-Hotjar",
        "X-Mixpanel", "X-Amplitude", "X-Segment",
        "X-PostHog", "X-Sentry", "X-Datadog",
        "X-NewRelic", "X-Grafana", "X-Prometheus",
        "X-Cloudflare", "X-Fastly", "X-Akamai",
        "X-CloudFront", "XOpenAI", "XGithub2", "XStripe2",
        "XClientNumber", "XEmergencyContact",
        "XNextOfKin", "XMfaDevice", "XUpiHandle",
        "XSeedBackup", "XPaymentMethod", "XCardBrand",
        "XBankBranch", "XSaml2Idp", "XOauth2Client",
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
        "X-Timezone", "X-Color-Scheme", "X-Screen-Width",
        "X-Viewport", "X-Network-Type", "X-Save-Data",
        "X-Requested-With", "X-Cache", "X-Timer",
        "X-Runtime", "ETag",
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
        "build_installer_prod16",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_next_forbidden_names():
    bi = _installer()
    stems = [
        "cvv", "cvc", "backup", "cert", "passkey",
        "webauthn", "2fa", "authorization", "device",
        "merchant", "vendor", "seller", "buyer", "order",
        "invoice", "transaction", "ticket", "booking",
        "flight", "hotel", "location", "gps", "health",
        "payroll", "tax", "bonus", "leave", "timesheet",
        "department", "manager", "teacher", "doctor",
        "diagnosis", "prescription", "iccid", "city",
        "state", "country", "pincode", "age", "gender",
        "nationality", "attendance", "rating", "vault2",
        "token2", "secret2", "password2", "oauth2",
        "saml2", "sso2", "ldap2", "client-number",
        "home-town", "district-name", "street-name",
        "house-number", "room-number", "seat-number",
        "train-number", "emergency-contact",
        "next-of-kin", "mfa-device", "upi-handle",
        "seed-backup", "payment-method", "card-brand",
        "bank-branch",
    ]
    for stem in stems:
        assert bi._forbidden_shipped(
            (stem + ".txt",)), stem
    suffixes = [
        ".pgp", ".vault", ".wallet", ".npy", ".npz",
        ".parquet", ".feather", ".arrow", ".avro",
        ".proto", ".pb", ".msgpack", ".cbor", ".bson",
        ".nes", ".smc", ".iso9660", ".snupkg", ".crate",
    ]
    for suffix in suffixes:
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    dirs = [
        ".pulumi", ".ansible", ".chef", ".puppet",
        ".vagrant.d", ".minikube", ".kind", ".k3d",
        ".helm", ".istioctl", ".linkerd2", ".flux",
        ".argocd", ".argo", ".tekton", ".jenkins",
        ".circleci", ".travis", ".gitlab", ".github",
        ".bitbucket", ".azure-pipelines", ".buildkite",
        ".drone", ".woodpecker", ".gitea", ".forgejo",
        "keychains", "user data", "google-chrome",
        "bravesoftware", "microsoft-edge",
    ]
    for directory in dirs:
        assert bi._forbidden_shipped(
            (directory, "foo")), directory
    for name in ("notes.txt", "config.yaml",
                 "service.py", "docker.txt",
                 "nginx.conf", "aws-guide.txt",
                 "source-code.txt", "status-code.txt",
                 "secretary.txt", "tokenizer.py",
                 "openai.txt", "author.txt",
                 "authentication-guide.txt",
                 "passwordless.txt", "keynote.txt",
                 "keyboard.txt", "monkey.txt",
                 "company.txt", "policy-guide.txt",
                 "readme.md"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def _png_chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(
                ">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def _png(payload, kind=b"zTXt", extra_chunks=()):
    if kind == b"zTXt":
        data = b"Comment\x00\x00" + zlib.compress(payload)
    elif kind == b"iTXt":
        data = (b"Comment\x00\x01\x00\x00\x00"
                + zlib.compress(payload))
    elif kind == b"iCCP":
        data = b"Profile\x00\x00" + zlib.compress(payload)
    elif kind == b"tEXt":
        data = b"Comment\x00" + payload
    else:
        data = payload
    return (b"\x89PNG\r\n\x1a\n"
            + _png_chunk(b"IHDR", struct.pack(
                ">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + b"".join(extra_chunks)
            + _png_chunk(kind, data)
            + _png_chunk(b"IEND", b""))


def test_installer_compressed_metadata_next(tmp_path):
    bi = _installer()
    secret = (" password: " + V).encode("utf-8")
    filler = _png_chunk(b"tEXt", b"Comment\x00hello")
    cases = [
        # iCCP compressed profile metadata.
        ("a.png", _png(b"profile " * 1000 + secret,
                       b"iCCP"), True),
        ("b.png", _png(b"profile " * 1000, b"iCCP"),
         False),
        # Unknown ancillary chunk carrying zlib metadata.
        ("c.png", _png(zlib.compress(
            b"meta " * 1000 + secret), b"prVt"), True),
        ("d.png", _png(zlib.compress(b"meta " * 1000),
                       b"prVt"), False),
        ("e.dat", _png(zlib.compress(
            b"meta " * 1000 + secret), b"prVt"), True),
        # Secret in the 33rd text chunk.
        ("f.png", _png(secret, b"tEXt",
                       extra_chunks=[filler] * 32), True),
        ("g.png", _png(b"hello", b"tEXt",
                       extra_chunks=[filler] * 31), False),
    ]
    # PDF secret past the old 4MB decompressed cap:
    # fail closed, never ship the unscanned tail.
    pdf = (b"%PDF-1.4\nstream\n"
           + zlib.compress(b"hello " * 800000 + secret)
           + b"\nendstream\n%%EOF")
    pdf_clean = (b"%PDF-1.4\nstream\n"
                 + zlib.compress(b"hello world " * 1000)
                 + b"\nendstream\n%%EOF")
    # Secret in a later stream past a large first one.
    pdf_late = (b"%PDF-1.4\nstream\n"
                + zlib.compress(b"hello " * 500000)
                + b"\nendstream\nstream\n"
                + zlib.compress(secret)
                + b"\nendstream\n%%EOF")
    cases += [("h.pdf", pdf, True),
              ("i.pdf", pdf_clean, False),
              ("j.dat", pdf, True),
              ("k.pdf", pdf_late, True)]
    for name, data, expected in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is expected, \
            name


def test_installer_renamed_magics_next(tmp_path):
    bi = _installer()
    secret = (" password: " + V).encode("utf-8")
    closed = [
        ("ggml", b"ggml"), ("djvu", b"AT&TFORM"),
        ("xcf", b"gimp xcf"), ("pfb", b"%!PS-AdobeFont"),
    ]
    for name, magic in closed:
        path = tmp_path / (name + ".dat")
        path.write_bytes(magic + b"\x00" * 64 + secret)
        assert bi._content_has_secret(path), name
        path.write_bytes(
            magic + b"\x00" * 64 + b"a sunny day")
        assert bi._content_has_secret(path), name
    media = [
        ("qoi", b"qoif"), ("caf", b"caff"),
        ("dsf", b"DSD "), ("ape", b"MAC "),
        ("tta", b"TTA1"), ("wv", b"wvpk"),
        ("raf", b"FUJIFILMCCD-RAW"), ("x3f", b"FOVb"),
        ("ttc", b"ttcf"), ("dff", b"FRM8"),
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


def test_which_reserved_canonicalisation_next(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    for found, name in (
            ("C:\\Tools\\con .exe", "con .exe"),
            ("C:\\Tools\\nul .exe", "nul .exe"),
            ("C:\\Tools\\com1 .exe", "com1 .exe"),
            ("C:\\Tools\\com\u2460.exe", "com\u2460"),
            ("C:\\Tools\\lpt\u2462.exe", "lpt\u2462"),
            ("C:\\Tools\\\uff43\uff4f\uff4d\uff11.exe",
             "\uff43\uff4f\uff4d\uff11"),
            ("C:\\Tools\\npm\u034f.cmd", "npm\u034f"),
            ("C:\\Tools\\npm\ufe0f.cmd", "npm\ufe0f"),
            ("C:\\Tools\\npm\u17b4.cmd", "npm\u17b4"),
            ("C:\\Tools\\npm\u180e.cmd", "npm\u180e")):
        assert acceptable_which_hit(found, name) is None, \
            repr(found)
    assert resolve_executable("con .exe") is None
    # Positive neighbours must be real files (run61):
    # a C:\Tools spelling is existence-decidable on
    # Windows, where the missing file refuses, and
    # lexical-only on POSIX, so it cannot assert
    # not-None on both hosts.
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("my tool.cmd", "com10.exe"):
        neighbour = tools / name
        neighbour.write_text("x", encoding="utf-8")
        neighbour.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    assert acceptable_which_hit(
        str(tools / "my tool.cmd"), "my tool") == str(
            tools / "my tool.cmd")
    assert acceptable_which_hit(
        str(tools / "com10.exe"), "com10") == str(
            tools / "com10.exe")


def test_which_nested_cwd_links_refused(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    sub = cwd / "sub"
    deep = sub / "deep"
    for directory in (cwd, tools, sub, deep):
        directory.mkdir(parents=True, exist_ok=True)
    planted = deep / "planted"
    planted.write_text("x", encoding="utf-8")
    planted.chmod(0o755)
    os.link(planted, tools / "real")
    (tools / "real").chmod(0o755)
    descendant = sub / "desc"
    descendant.write_text("x", encoding="utf-8")
    descendant.chmod(0o755)
    link = tools / "link"
    link.symlink_to(planted)
    clean = tools / "clean"
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    monkeypatch.chdir(cwd)
    # An explicitly spelled absolute descendant is
    # intentional PATH config (prod3 pin); only a
    # trusted spelling resolving into the cwd tree is
    # the shadow.
    assert acceptable_which_hit(
        str(descendant), "desc") == str(descendant)
    assert resolve_executable(
        "desc", env={"PATH": str(sub)}) == str(descendant)
    assert acceptable_which_hit(
        str(tools / "real"), "real") is None
    assert resolve_executable(
        "real", env={"PATH": str(tools)}) is None
    assert acceptable_which_hit(
        str(link), "link") is None
    assert resolve_executable(
        "link", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)
