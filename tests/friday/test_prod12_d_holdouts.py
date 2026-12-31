"""Prod12 lane D holdouts: latency/security/packaging.

Reproduced on base cee82b0a, fixed generally (no
test-specific hardcoding), synthetic fixtures only:
split-literal credential shapes, no real secret, no PC,
no voice, no sends.

Defects pinned here:
- Redaction quadratic/ReDoS: an underscore-joined label
  repeat ("password_"/"token_"/"key_" x2000) backtracked
  unbounded suffix/context/value tokens at every label
  start, and the exfil-vs-labelled containment filter
  was O(spans x labelled) on a grouped-code paste
  ("otp 482 910" x4000).
- CLI credential grammar: here-string/heredoc values to
  stdin credential consumers, os.environ[...] and
  SetEnvironmentVariable secret-named assignments,
  -u/--user/--proxy-user user:pass values, and the
  psk/auth/authorization/shared-key/secret-string flag
  families leaked.
- Subprocess env: passphrase/pin/totp, endpoint/base-url,
  runtime/interpreter/wrapper and cainfo/known-hosts
  suffix families survived extra_keep.
- SSRF redirect: actor/principal/subject/identity,
  role/permission/scope, group/company/project/app and
  origin/host identity headers rode cross-origin.
- Installer: webp/tiff/heic/flac/font metadata, PNG
  zTXt/iTXt and PDF FlateDecode compressed metadata,
  tar owner names, gzip FEXTRA text, and
  credentials/secrets/keyring dirs plus pgpass/logins/
  history/keychain/ovpn names shipped.
- Which/reparse: a PATH/which hit symlinking to the cwd
  binary resolved as trusted, and a trailing-dot Windows
  spelling was refused while trailing-space was kept
  verbatim.
"""
import gzip
import io
import os
import struct
import tarfile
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


# -- CLI credential grammar --------------------------------

@pytest.mark.parametrize("text", [
    f"sudo -S <<< {V} id",
    f"sudo --stdin <<< '{V}' id",
    f"openssl enc -pass stdin <<< {V}",
    f"vault login - <<< {V}",
    f"docker login --password-stdin <<< {V}",
    f"pass insert -e svc <<< {V}",
    f"sudo -S id <<EOF\n{V}\nEOF",
    f"cat <<EOF | sudo -S id\n{V}\nEOF",
    f"read -s password <<EOF\n{V}\nEOF",
    f"os.environ['API_TOKEN']='{V}'",
    f'os.environ["API_TOKEN"] = "{V}"',
    f"Environment.SetEnvironmentVariable(\"TOKEN\", \"{V}\")",
    f"[System.Environment]::SetEnvironmentVariable('TOKEN','{V}','User')",
    f"tool -u bob:{V}",
    f"tool --user bob:{V}",
    f"tool --proxy-user bob:{V}",
    f"--psk={V}",
    f"--wpa-psk {V}",
    f"--authorization {V}",
    f"--basic-auth={V}",
    f"--service-account-key {V}",
    f"--shared-key {V}",
    f"--pre-shared-key {V}",
    f"--secret-string {V}",
    f"--gcp-key {V}",
])
def test_cli_grammar_masked(text):
    assert _masked(text), text


@pytest.mark.parametrize("text", [
    "echo hello | grep x",
    "cat <<EOF\nhello world\nEOF",
    "tool --username bob",
    "tool --author bob",
    "tool --sort-key name",
    "os.environ['PATH']='/usr/bin'",
    "sudo -S id < /tmp/pw",
    "tool --password-file /tmp/pw",
])
def test_cli_benign_neighbours_clean(text):
    assert _clean(text), text


# -- redact latency ----------------------------------------

def test_redact_underscore_and_grouped_code_is_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for text in ("password_" * 2000,
                 "token_" * 2000,
                 "key_" * 2000,
                 "otp 482 910 " * 4000):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, text[:12]


def test_redact_semantics_preserved_under_bounds():
    from friday.secrets_text import redact
    assert _masked("sunshine hai mera password".replace(
        "sunshine", V))
    assert _masked(f"my_secret_value = {V}")
    assert _masked(f"wifi key: {V}")
    assert redact("password manager guide") == \
        "password manager guide"


# -- subprocess env ----------------------------------------

def test_env_credential_endpoint_code_families_blocked():
    from friday.bounded_subprocess import scrubbed_env
    names = [
        "FOO_PASSPHRASE", "FOO_PIN", "FOO_TOTP",
        "FOO_MFA", "FOO_BACKUP_CODE", "FOO_SEED_PHRASE",
        "FOO_ENDPOINT", "FOO_BASE_URL",
        "FOO_DOWNLOAD_URL", "FOO_UPDATE_URL",
        "FOO_RUNTIME", "FOO_INTERPRETER", "FOO_LAUNCHER",
        "FOO_WRAPPER", "FOO_RUNNER", "FOO_HANDLER",
        "FOO_CALLBACK", "FOO_SOCKET", "FOO_CAINFO",
        "FOO_CAPATH", "FOO_KNOWN_HOSTS", "FOO_HOST_KEY",
    ]
    source = {name: "/tmp/x" for name in names}
    source["PATH"] = "/usr/bin"
    source["CARGO_HOME"] = "/opt/cargo"
    source["JAVA_HOME"] = "/usr/lib/jvm/default"
    env = scrubbed_env(
        source=source,
        extra_keep=names + ["CARGO_HOME", "JAVA_HOME"])
    for name in names:
        assert name not in env, name
    assert env.get("CARGO_HOME") == "/opt/cargo"
    assert env.get("JAVA_HOME") == "/usr/lib/jvm/default"


# -- SSRF redirect identity headers ------------------------

def test_redirect_strips_identity_headers():
    from friday.safety.web_fetch import _redirect_next
    headers = {
        "X-Actor": "a1", "X-Principal": "p1",
        "X-Subject": "s1", "X-Identity": "i1",
        "X-Role": "r1", "X-Permissions": "w",
        "X-Scopes": "read", "X-Group-Id": "g1",
        "X-Company-Id": "c1", "X-Project-Id": "j1",
        "X-App-Id": "a2", "X-Application-Id": "a3",
        "X-On-Behalf-Of": "b1", "Origin": "https://x",
        "Host": "example.com",
        "X-Shopify-Shop-Domain": "shop.example",
        "X-Request-Id": "r1", "X-Correlation-Id": "c1",
        "Traceparent": "00-abc-def-01",
    }
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers, 302,
        "https://other.example/b")
    for gone in headers:
        if gone not in ("X-Request-Id", "X-Correlation-Id",
                        "Traceparent"):
            assert gone not in kept, gone
    assert "X-Request-Id" in kept
    assert "Traceparent" in kept


# -- which / reparse ---------------------------------------

def test_which_symlink_to_cwd_refused(tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    cwd.mkdir()
    tools.mkdir()
    planted = cwd / "tool"
    planted.write_text("x", encoding="utf-8")
    planted.chmod(0o755)
    (tools / "tool").symlink_to(planted)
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
    assert acceptable_which_hit(
        str(real), "real") == str(real)


def test_which_trailing_dot_space_canonical(tmp_path):
    from friday.bounded_subprocess import acceptable_which_hit
    # A spelled path that does not exist is not a program
    # on Windows, where existence is decidable (run54/56:
    # C:\Tools\npm.cmd is absent on the runner, so it
    # correctly refused); on POSIX a Windows spelling
    # cannot be stat'ed and the canonical spelling is the
    # verdict available. On Windows a real program
    # spelled with trailing dot/space resolves plain
    # (on POSIX that spelling is a different file).
    tools = tmp_path / "Tools"
    tools.mkdir()
    (tools / "npm.cmd").write_bytes(b"@echo off\r\n")
    plain = str(tools / "npm.cmd")
    if os.name == "nt":
        assert acceptable_which_hit(
            plain + ".", "npm") == plain
        assert acceptable_which_hit(
            plain + " ", "npm") == plain
        assert acceptable_which_hit(
            plain + ":stream", "npm") is None
    missing = acceptable_which_hit(
        r"C:\Tools\npm.cmd.", "npm")
    if os.name == "nt":
        assert missing is None
        assert acceptable_which_hit(
            r"C:\Tools\npm.cmd ", "npm") is None
    else:
        assert missing == r"C:\Tools\npm.cmd"
        assert acceptable_which_hit(
            r"C:\Tools\npm.cmd ", "npm") == r"C:\Tools\npm.cmd"
    assert acceptable_which_hit(
        r"C:\Tools\npm.cmd:stream", "npm") is None


# -- installer scan ----------------------------------------

def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod12",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png_chunk(kind, data):
    return (struct.pack(">I", len(data)) + kind + data
            + struct.pack(
                ">I", zlib.crc32(kind + data) & 0xFFFFFFFF))


def test_installer_media_and_compressed_metadata(tmp_path):
    bi = _installer()
    secret = f"password is {V}".encode()
    cases = {
        "a.webp": b"RIFF\x24\x00\x00\x00WEBP\x00" + secret,
        "a.tiff": b"II*\x00\x00" + secret,
        "a.heic": b"\x00\x00\x00\x18ftypheic\x00" + secret,
        "a.flac": b"fLaC\x00" + secret,
        "a.ttf": b"\x00\x01\x00\x00\x00" + secret,
        "z.png": (b"\x89PNG\r\n\x1a\n"
                  + _png_chunk(b"IHDR", struct.pack(
                      ">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
                  + _png_chunk(
                      b"zTXt",
                      b"Comment\x00\x00" + zlib.compress(secret))
                  + _png_chunk(b"IEND", b"")),
        "i.png": (b"\x89PNG\r\n\x1a\n"
                  + _png_chunk(b"IHDR", struct.pack(
                      ">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
                  + _png_chunk(
                      b"iTXt",
                      b"Comment\x00\x01\x00\x00\x00"
                      + zlib.compress(secret))
                  + _png_chunk(b"IEND", b"")),
        "c.pdf": (b"%PDF-1.4\n<< /Filter /FlateDecode >>\n"
                  b"stream\n" + zlib.compress(secret)
                  + b"\nendstream"),
    }
    for name, data in cases.items():
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path), name
    clean = tmp_path / "clean.webp"
    clean.write_bytes(
        b"RIFF\x24\x00\x00\x00WEBP\x00a sunny day")
    assert not bi._content_has_secret(clean)


def test_installer_archive_owner_and_gzip_extra(tmp_path):
    bi = _installer()
    secret = f"password is {V}"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        info = tarfile.TarInfo("notes.txt")
        data = b"hello\n"
        info.size = len(data)
        info.uname = secret
        archive.addfile(info, io.BytesIO(data))
    tar_path = tmp_path / "u.tar"
    tar_path.write_bytes(buf.getvalue())
    assert bi._content_has_secret(tar_path)
    buf = io.BytesIO()
    with gzip.GzipFile(
            filename="notes.txt", mode="wb",
            fileobj=buf) as fh:
        fh.write(b"hello\n")
    raw = bytearray(buf.getvalue())
    raw[3] |= 0x04  # FEXTRA
    extra = secret.encode()
    raw = raw[:10] + struct.pack("<H", len(extra)) \
        + extra + raw[10:]
    gz_path = tmp_path / "x.dat"
    gz_path.write_bytes(bytes(raw))
    assert bi._content_has_secret(gz_path)


def test_installer_forbidden_names():
    bi = _installer()
    for name in ("credentials/foo.txt", "secrets/foo.txt",
                 "keyring/foo", ".pgpass", "_netrc",
                 ".my.cnf", "logins.json", "known_hosts",
                 "client-secret.json", ".bash_history",
                 "a.keychain", "a.ovpn", "a.mobileprovision"):
        assert bi._forbidden_shipped(
            tuple(name.split("/"))), name
    for name in ("notes.txt", "config.yaml",
                 "service.py", "secretary.txt"):
        assert not bi._forbidden_shipped([name]), name
