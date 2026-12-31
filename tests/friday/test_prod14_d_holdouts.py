"""Prod14 lane D holdouts: latency/security/packaging.

Reproduced on base b0143362, fixed generally (no
test-specific hardcoding), synthetic fixtures only:
split-literal credential shapes, no real secret, no PC,
no voice, no sends.

Defects pinned here:
- CLI/env redaction: storepass/keypass/card-number/
  iban/ssn/hmac/nonce/license/activation/serial-number/
  entitlement/connection/webhook-url/session-key/
  recovery-key flag families, compound backup-code/
  seed-phrase/salt-value/dsn-value, and the redis-url/
  mongo-uri/amqp-url gate misses leaked; aws ssm
  put-parameter --value, dotnet user-secrets set and
  snowsql -P stated values; stdin consumers doas -S /
  su / kinit / pkexec / htdigest / yppasswd / kpasswd /
  read -rsp clusters / gcloud secrets --data-file=-
  leaked through pipe, here-string and heredoc frames;
  CI ::add-mask:: and ##vso[task.setvariable] frames
  leaked.
- Redaction latency: one-line heredoc, htpasswd,
  sudo -S here-string and openssl passwd repeats paid
  quadratic/window-rescan costs (2.0s budget unchanged).
- Subprocess env: passcode/certificate/iban/ssn/nonce/
  hmac/database/db/redis/mongo/smtp/mail/vpn/wifi/ssid/
  license/activation/serial/subscription/entitlement/
  billing/payment/card/bank/routing/terminal/context/
  docker/git/askpass/env/environment suffixes,
  PERLLIB/OCAMLPATH/TERMINAL, and FOO_TOKEN2/
  FOO_TOKEN_/FOO.TOKEN/FOO-TOKEN spellings survived
  extra_keep; toolchain homes stay keepable.
- SSRF redirect: originating-ip/impersonate/act-as/
  delegate/admin/staff/dob/idfa/gaid/medical/benefit/
  pension/grade/parent/family/keyring/nonce/smtp/proxy/
  vpn/wifi/ssid/routing/terminal/context/docker/git/
  askpass/amz, compact XPassword/XToken/XSecret/
  XSession/XCookie and X-Token2 rode cross-origin.
- Installer: credential/PII stem names, store/image/
  archive suffixes, credential dirs, renamed content
  magics (data stores and executables fail closed,
  media metadata scanned by magic), and middle-of-file
  large-media metadata shipped.
- Which: trailing NBSP/tab/newline canonicalised to a
  different file, a fullwidth drive letter was trusted,
  and a hardlink in a trusted PATH dir to the planted
  cwd binary resolved trusted.
"""
import os
import time
from pathlib import Path

import pytest

V = "Xq7!" + "zebra9Kite"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text


_FLAGS = [
    "--storepass", "--keypass", "--srcstorepass",
    "--deststorepass", "--card-number", "--iban",
    "--ssn", "--hmac", "--nonce", "--license",
    "--licence", "--activation", "--serial-number",
    "--serial", "--entitlement", "--connection",
    "--webhook-url", "--session-key", "--recovery-key",
    "--backup-code", "--seed-phrase", "--salt-value",
    "--dsn-value", "--redis-url", "--mongo-uri",
    "--mongodb-uri", "--amqp-url", "--passcode",
    "--certificate", "--subscription", "--billing",
    "--payment", "--routing-number", "--smtp-password",
    "--wifi-password", "--vpn-key", "--webhook",
    "--database-value",
]


@pytest.mark.parametrize("flag", _FLAGS)
@pytest.mark.parametrize("form", ["{f} {v}", "{f}={v}",
                                  "{f} '{v}'"])
def test_cli_flag_families_masked(flag, form):
    assert _masked("tool " + form.format(f=flag, v=V))


@pytest.mark.parametrize("text", [
    f"aws ssm put-parameter --name /x --value {V} "
    "--type SecureString",
    f"aws ssm put-parameter --name /x --value={V}",
    f"dotnet user-secrets set ApiKey {V}",
    f'dotnet user-secrets set "ApiKey" "{V}"',
    f"snowsql -P {V}",
    f"snowsql -P{V}",
    f"tool -storepass {V}",
    f"echo {V} | doas -S id",
    f"doas -S id <<< {V}",
    f"echo {V} | su -c id",
    f"su bob <<< {V}",
    f"echo {V} | kinit bob",
    f"kinit bob <<< {V}",
    f"echo {V} | pkexec id",
    f"pkexec id <<< {V}",
    f"echo {V} | htdigest -c .htdigest realm bob",
    f"htdigest .htdigest realm bob <<< {V}",
    f"echo {V} | yppasswd",
    f"yppasswd <<< {V}",
    f"echo {V} | kpasswd",
    f"kpasswd <<< {V}",
    f"read -rsp 'pw: ' x <<< {V}",
    f"read -rsp pw <<< {V}",
    f"read -srp pw x <<< {V}",
    f"echo {V} | read -rsp pw x",
    f"gcloud secrets versions add x --data-file=- "
    f"<<< {V}",
    f"echo {V} | gcloud secrets versions add x "
    "--data-file=-",
    f"printf %s {V} | doas -S id",
    f"printf %s {V} | kinit bob",
    f"doas -S id <<EOF\n{V}\nEOF",
    f"kinit bob <<EOF\n{V}\nEOF",
    f"cat <<EOF | doas -S id\n{V}\nEOF",
    f"::add-mask::{V}",
    f"##vso[task.setvariable variable=X;issecret=true]{V}",
    f"##vso[task.setvariable variable=X]{V}",
])
def test_cli_consumers_and_ci_frames_masked(text):
    assert _masked(text), text


@pytest.mark.parametrize("text", [
    "tool --license-file /tmp/lic",
    "tool --activation-guide /tmp/guide",
    "tool --serial-port /dev/ttyUSB0",
    "tool --connection-timeout 30",
    "tool --card-type visa",
    "tool --token-count 5000",
    "tool --salt-length 16",
    "tool --seed 42",
    "aws ssm get-parameter --name /x",
    "dotnet user-secrets list",
    "snowsql -q 'select 1'",
    "echo hello | grep x",
    "cat <<EOF\nhello world\nEOF",
    "read -r line <<< hello",
    "::add-mask::",
    "##vso[task.logissue]something failed",
    "tool --sort-key name",
])
def test_cli_benign_neighbours_clean(text):
    assert _clean(text), text


def test_redact_repeat_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for unit in ("sudo -S id <<EOF x ",
                 "cat <<EOF | sudo -S id x ",
                 "htpasswd -nb bob x ",
                 "htpasswd -bB .htpasswd bob x ",
                 "sudo -S id <<< x ",
                 "openssl passwd -6 x ",
                 "openssl passwd x ",
                 "doas -S id <<< x ",
                 "read -rsp pw x <<< y "):
        text = unit * 2000
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit


def test_env_families_blocked_toolchain_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    suffixes = [
        "PASSCODE", "CERTIFICATE", "IBAN", "SSN",
        "HMAC", "NONCE", "LICENSE", "LICENCE",
        "ACTIVATION", "SERIAL", "SUBSCRIPTION",
        "ENTITLEMENT", "BILLING", "PAYMENT", "CARD",
        "BANK", "ROUTING", "TERMINAL", "CONTEXT",
        "DOCKER", "GIT", "ASKPASS", "ENV",
        "ENVIRONMENT", "DATABASE", "DB", "REDIS",
        "MONGO", "MONGODB", "SMTP", "MAIL", "VPN",
        "WIFI", "SSID",
    ]
    names = ["FOO_" + s for s in suffixes] + [
        "PERLLIB", "OCAMLPATH", "TERMINAL",
        "FOO_TOKEN2", "FOO_TOKEN_", "FOO.TOKEN",
        "FOO-TOKEN", "FOO_SECRET2", "FOO.PASSWORD",
    ]
    keep = ["CARGO_HOME", "JAVA_HOME", "ANDROID_HOME",
            "ANDROID_SDK_ROOT", "NODE_PATH",
            "FONTCONFIG_FILE", "FONTCONFIG_PATH",
            "XDG_CONFIG_HOME", "VIRTUAL_ENV", "GOPATH",
            "FOO_PASSWORDLESS", "FOO_SECRETARY",
            "FOO_TOKENIZER", "FOO_AUTHOR",
            "FOO_KEYBOARD", "FOO_MONKEY", "FOO_HOME"]
    source = {name: "/tmp/x" for name in names + keep}
    source["PATH"] = "/usr/bin"
    source["DISPLAY"] = ":0"
    env = scrubbed_env(
        source=source,
        extra_keep=names + keep + list(GUI_ENV_KEEP))
    for name in names:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name
    assert env.get("DISPLAY") == ":0"


def test_redirect_strips_identity_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = [
        "X-Originating-IP", "X-Impersonate",
        "X-Impersonate-User", "X-Act-As", "X-Delegate",
        "X-Admin", "X-Staff", "X-DOB", "X-IDFA",
        "X-GAID", "X-Medical", "X-Benefit", "X-Pension",
        "X-Grade", "X-Parent", "X-Family", "X-Keyring",
        "X-Nonce", "X-SMTP", "X-Proxy", "X-VPN",
        "X-WiFi", "X-SSID", "X-Routing", "X-Terminal",
        "X-Context", "X-Docker", "X-Git", "X-Askpass",
        "X-Amz", "X-Amz-Date", "XPassword", "XToken",
        "XSecret", "XSession", "XCookie", "X-Token2",
        "X-Session2", "X-Source-IP",
    ]
    keep = ["X-Request-Id", "X-Correlation-Id",
            "Traceparent", "X-Trace-Id", "Accept",
            "Accept-Language", "User-Agent",
            "Content-Type", "Cache-Control",
            "X-Api-Version", "X-Client-Version",
            "X-Platform", "X-Os", "X-Browser", "DNT"]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_which_unicode_whitespace_and_fullwidth_refused():
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    for found in ("C:\\Tools\\npm.cmd\u00a0",
                  "C:\\Tools\\npm.cmd\t",
                  "C:\\Tools\\npm.cmd\n",
                  "C:\\Tools\\npm.cmd\r",
                  "C:\\Tools\u00a0\\npm.cmd",
                  "\uff23:\\Tools\\npm.cmd",
                  "C\uff1a\\Tools\\npm.cmd"):
        assert acceptable_which_hit(found, "npm") is None, \
            repr(found)
    assert resolve_executable(
        "C:\\Tools\\npm.cmd\u00a0") is None
    assert resolve_executable(
        "\uff23:\\Tools\\npm.cmd") is None


def test_which_hardlink_to_cwd_refused(tmp_path,
                                       monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    cwd.mkdir()
    tools.mkdir()
    planted = cwd / "tool"
    planted.write_text("x", encoding="utf-8")
    planted.chmod(0o755)
    os.link(planted, tools / "tool")
    real = tools / "real"
    real.write_text("x", encoding="utf-8")
    real.chmod(0o755)
    monkeypatch.chdir(cwd)
    assert acceptable_which_hit(
        str(tools / "tool"), "tool") is None
    assert resolve_executable(
        "tool", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "real", env={"PATH": str(tools)}) == str(real)
    assert resolve_executable(
        "real\u00a0", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "real\t", env={"PATH": str(tools)}) is None


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod14",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_forbidden_names():
    bi = _installer()
    stems = [
        "passcode", "iban", "ssn", "hmac", "nonce",
        "activation", "serial", "entitlement",
        "connection", "webhook", "backup-code",
        "seed-phrase", "salt", "dsn", "card", "bank",
        "certificate", "database", "redis", "mongo",
        "smtp", "vpn", "wifi", "ssid", "subscription",
        "billing", "payment", "routing", "passwd",
        "passphrase", "pin", "mfa", "vault", "keyring",
        "recovery", "auth", "login", "username",
        "account", "dob", "medical", "benefit",
        "pension", "askpass",
    ]
    for stem in stems:
        assert bi._forbidden_shipped(
            (stem + ".txt",)), stem
    suffixes = [
        ".tfvars", ".truststore", ".1pif", ".pst",
        ".ost", ".mbox", ".eml", ".msg", ".dump",
        ".core", ".backup", ".cache", ".history",
        ".img", ".vhd", ".vhdx", ".vdi", ".ova",
        ".wim", ".esd", ".pkg", ".AppImage",
        ".flatpak", ".snap", ".squashfs", ".cpio",
        ".br", ".lzma",
    ]
    for suffix in suffixes:
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    dirs = [
        ".gcloud", ".terraform", ".cargo", ".mozilla",
        ".config", ".local", ".cache", ".npm", ".yarn",
        ".nuget", ".gradle", ".m2", ".rustup", ".nvm",
        ".chromium", ".thunderbird", ".vscode", ".idea",
        ".android", ".keychain",
    ]
    for directory in dirs:
        assert bi._forbidden_shipped(
            (directory, "foo")), directory
    for name in ("notes.txt", "config.yaml",
                 "service.py", "secretary.txt",
                 "tokenizer.py", "author.txt",
                 "keyboard.txt", "monkey.txt",
                 "password-guide.txt", "token-count.txt",
                 "key-size.txt", "session-timeout.txt",
                 "auth-guide.txt", "certs/foo",
                 "backup/foo", "Cargo.lock", "LICENSE",
                 "LICENSE.txt", "license-guide.txt",
                 "cardinal.txt", "banking-guide.txt",
                 "vault.py", "core.py",
                 "context.py", "docker-compose.yaml",
                 "serial-port.txt"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_renamed_magics_fail_closed(tmp_path):
    bi = _installer()
    secret = f"password is {V}".encode("utf-8")
    closed = {
        "pst": b"!BDN\x00\x00\x00\x00",
        "regf": b"regf",
        "evtx": b"ElfFile\x00",
        "bplist": b"bplist00",
        "parquet": b"PAR1",
        "hdf5": b"\x89HDF\r\n\x1a\n",
        "npy": b"\x93NUMPY",
        "vhdx": b"vhdxfile",
        "lnk": b"\x4c\x00\x00\x00\x01\x14\x02\x00",
        "dex": b"dex\n035\x00",
        "unity": b"UnityFS\x00",
        "blender": b"BLENDER",
        "psd": b"8BPS",
        "elf": b"\x7fELF",
        "macho": b"\xcf\xfa\xed\xfe",
        "mz": b"MZ",
        "wasm": b"\x00asm",
        "class": b"\xca\xfe\xba\xbe",
    }
    for name, magic in closed.items():
        for payload in (magic + b"\x00" * 64 + secret,
                        magic + b"\x00" * 64
                        + b"a sunny day"):
            path = tmp_path / (name + ".dat")
            path.write_bytes(payload)
            assert bi._content_has_secret(path), name
    media = {
        "gif": b"GIF89a",
        "bmp": b"BM",
        "heic": b"\x00\x00\x00\x18ftypheic",
        "mp4": b"\x00\x00\x00\x18ftypisom",
        "wav": b"RIFF\x24\x00\x00\x00WAVE",
        "flac": b"fLaC",
        "ogg": b"OggS",
        "woff2": b"wOF2",
        "ico": b"\x00\x00\x01\x00",
    }
    for name, magic in media.items():
        path = tmp_path / (name + ".dat")
        path.write_bytes(magic + b"\x00" * 64 + secret)
        assert bi._content_has_secret(path), name
        path.write_bytes(
            magic + b"\x00" * 64 + b"a sunny day")
        assert not bi._content_has_secret(path), name
    clean = tmp_path / "clean.dat"
    clean.write_bytes("hello world".encode("utf-8"))
    assert not bi._content_has_secret(clean)


def test_installer_large_media_middle_metadata(tmp_path):
    bi = _installer()
    secret = f"password is {V}".encode("utf-8")
    for name, magic in (
            ("big.mp4", b"\x00\x00\x00\x18ftypisom"),
            ("big.png", b"\x89PNG\r\n\x1a\n"),
            ("big.dat", b"\x00\x00\x00\x18ftypisom")):
        path = tmp_path / name
        path.write_bytes(magic + b"\x00" * 600000
                         + secret + b"\x00" * 600000)
        assert bi._content_has_secret(path), name
        path.write_bytes(magic + b"\x00" * 600000
                         + b"a sunny day"
                         + b"\x00" * 600000)
        assert not bi._content_has_secret(path), name
