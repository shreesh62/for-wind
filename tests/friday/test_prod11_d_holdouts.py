"""Prod11 lane D holdouts: latency/security/packaging.

Reproduced on base f6784b5b, fixed generally (no
test-specific hardcoding), synthetic fixtures only:
split-literal credential shapes, no real secret, no PC,
no voice, no sends.

Defects pinned here:
- Secret families leaked: bracket/paren label frames
  (config["password"]=, password(), setPassword()),
  reg add /v <secret> /d, echo/printf piped to stdin
  credential consumers (sudo -S, gpg --passphrase-fd,
  openssl -pass stdin, vault login -), labelled .pgpass
  lines, bare Basic/Digest scheme tokens, and the
  psk/keyMaterial/preSharedKey/SSHPASS/FOO_AUTH key
  names in text and object lanes.
- Redact latency: identical key-label and benign-match
  judgements repeated per match in a label-dense paste,
  and pure token judgements paid a regex per match.
- Subprocess env: command/locator/verification/secret
  suffix families and bare SSHPASS/PGPASSWORD survived
  extra_keep; shebang interpreter arguments (-c code,
  env assignments) ran beside the chosen script; batch
  args carried control characters; a bare ADS name
  resolved as a program.
- SSRF: a double-trailing-dot host read clean, and
  org/workspace/team/member/installation/instance
  identity headers rode a cross-origin redirect.
- Installer: archive entry names and gzip header names
  stating a secret shipped, media metadata text (PNG
  tEXt, JPEG comment, PDF title) hid under the binary
  exemption, and kubeconfig/.vault-token/tfstate/
  credentials.csv/service-account/secret.yaml names
  were not forbidden.
"""
import gzip
import io
import os
import struct
import time
import zipfile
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


# -- secret families ---------------------------------------

@pytest.mark.parametrize("text", [
    f"config[password]={V}",
    f'config["password"] = "{V}"',
    f"config['token'] = '{V}'",
    f"password({V})",
    f"setPassword({V})",
    f"reg add HKCU\\X /v Password /d {V}",
    f"reg add HKCU\\X /v ApiKey /t REG_SZ /d {V} /f",
    f"echo {V} | sudo -S id",
    f"printf '%s' {V} | gpg --passphrase-fd 0 -c f",
    f"echo {V} | openssl enc -pass stdin -in f",
    f"echo {V} | vault login -",
    f".pgpass: h:5432:db:bob:{V}",
    f"Basic {V}",
    f"Basic: {V}",
    f"Digest {V}",
    f"SSHPASS={V} sshpass -e ssh bob@h",
    f"FOO_AUTH={V}",
    f"REDISCLI_AUTH={V}",
    f"psk={V}",
    f"netsh wlan connect name=x keyMaterial={V}",
    f"preSharedKey={V}",
    f"sharedKey={V}",
])
def test_secret_families_masked(text):
    assert _masked(text), text


@pytest.mark.parametrize("text", [
    "echo hello | sudo tee /etc/hosts",
    "echo hello | grep x",
    "Basic math is fun",
    "password(field) is required",
    "reg add HKCU\\X /v Theme /d dark",
    "the pgpass file format is host port db user",
    "config[theme]=dark",
    "author=someone",
    "oauth_provider=example",
])
def test_secret_benign_neighbours_clean(text):
    assert _clean(text), text


def test_secret_key_names_object_lane():
    from friday.secrets_text import is_secret_key, redact_obj
    for key in ("psk", "keyMaterial", "preSharedKey",
                "sharedKey", "SSHPASS", "FOO_AUTH",
                "wifi_psk", "db_auth"):
        assert is_secret_key(key), key
        assert redact_obj({key: V}) == {key: "[redacted]"}
    for key in ("author", "theme", "oauth_provider"):
        assert not is_secret_key(key), key


# -- redact latency ----------------------------------------

def test_redact_label_dense_paste_is_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for text in ("key=value " * 8000,
                 "password: " * 8000,
                 "Bearer " * 8000):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0


def test_redact_semantics_preserved_under_dedupe():
    from friday.secrets_text import redact
    # Same match shape, different sentence tails: the
    # per-scan cache must not merge their verdicts.
    assert redact("otp kal aayega") == "otp kal aayega"
    assert _masked(f"otp {V}")
    assert redact("password manager guide") == \
        "password manager guide"
    assert _masked(f"password {V} password {V}")


# -- subprocess env / shebang / batch / ADS ----------------

def test_env_command_locator_secret_families_blocked():
    from friday.bounded_subprocess import scrubbed_env
    names = [
        "FOO_COMMAND", "FOO_CMD", "FOO_SHELL",
        "FOO_EXECUTABLE", "FOO_BINARY", "FOO_PROGRAM",
        "FOO_SCRIPT", "FOO_HOOK", "FOO_EDITOR",
        "FOO_BROWSER", "FOO_PLUGIN_PATH",
        "FOO_MODULE_PATH", "FOO_LIBRARY_PATH",
        "FOO_REGISTRY", "FOO_INDEX_URL", "FOO_MIRROR",
        "FOO_PROXY_URL", "FOO_AGENT_SOCK",
        "FOO_CREDENTIALS_FILE", "FOO_SECRET_PATH",
        "FOO_TOKEN_PATH", "FOO_SESSION_ID",
        "FOO_COOKIE_FILE", "FOO_VERIFY", "FOO_INSECURE",
        "FOO_CA_BUNDLE", "FOO_CERT", "FOO_PEM",
        "FOO_KEYSTORE", "FOO_SALT", "FOO_SIGNATURE",
        "FOO_OTP", "FOO_CONNECTION",
        "SSHPASS", "PGPASSWORD",
    ]
    source = {name: "/tmp/x" for name in names}
    source["PATH"] = "/usr/bin"
    source["CARGO_HOME"] = "/opt/cargo"
    env = scrubbed_env(
        source=source, extra_keep=names + ["CARGO_HOME"])
    for name in names:
        assert name not in env, name
    assert env.get("CARGO_HOME") == "/opt/cargo"


def test_shebang_code_args_refused(tmp_path):
    from friday.bounded_subprocess import (
        _shebang_interpreter)
    cases = {
        "ok.py": "#!/usr/bin/env python3 -u\n",
        "code.py": "#!/usr/bin/python3 -c evil\n",
        "mod.py": "#!/usr/bin/python3 -m evil\n",
        "envtool": "#!/usr/bin/env FOO=bar python3\n",
        "pytool": "#!/usr/bin/python3 -c evil\n",
        "sh.sh": "#!/bin/sh -e\n",
        "shc.sh": "#!/bin/sh -c evil\n",
        "node.js": "#!/usr/bin/env node -e evil\n",
    }
    results = {}
    for name, head in cases.items():
        path = tmp_path / name
        path.write_text(head + "print(1)\n", encoding="utf-8")
        results[name] = _shebang_interpreter(str(path))
    assert results["ok.py"] is not None
    assert results["sh.sh"] is not None
    # A .py program runs under the daemon interpreter
    # with the script as its only argument: the shebang
    # -c/-m is never honoured.
    for name in ("code.py", "mod.py"):
        assert results[name] is not None
        assert "-c" not in results[name]
        assert "-m" not in results[name]
        assert results[name][-1].endswith(name)
    for name in ("envtool", "pytool", "shc.sh", "node.js"):
        assert results[name] is None, name


def test_batch_control_arg_and_ads_bare_name_refused():
    from friday.bounded_subprocess import (
        _spawn_argv, resolve_executable)
    with pytest.raises(OSError, match="batch"):
        _spawn_argv(
            r"C:\tools\npm.cmd", ["a\x01b"], windows=True,
            env={"COMSPEC": r"C:\Windows\System32\cmd.exe"})
    assert resolve_executable("npm.cmd:stream") is None


# -- SSRF ---------------------------------------------------

def test_ssrf_double_trailing_dot_refused():
    from friday.safety.web_fetch import (
        literal_ssrf_refusal, resolve_validated,
        SSRFRefusal)
    assert literal_ssrf_refusal(
        "http://example.com../") is not None
    assert literal_ssrf_refusal(
        "http://example.com./") is None
    with pytest.raises(SSRFRefusal):
        resolve_validated("example.com..", 80)


def test_redirect_strips_identity_headers():
    from friday.safety.web_fetch import _redirect_next
    headers = {
        "X-Org-Id": "o1", "X-Workspace-Id": "w1",
        "X-Team-Id": "t1", "X-Member-Id": "m1",
        "X-Installation-Id": "i1", "X-Instance-Id": "n1",
        "X-Request-Id": "r1", "X-Correlation-Id": "c1",
    }
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers, 302,
        "https://other.example/b")
    for gone in ("X-Org-Id", "X-Workspace-Id", "X-Team-Id",
                 "X-Member-Id", "X-Installation-Id",
                 "X-Instance-Id"):
        assert gone not in kept, gone
    assert "X-Request-Id" in kept
    assert "X-Correlation-Id" in kept


# -- installer scan -----------------------------------------

def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod11",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png_with_text(text):
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(
                    ">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(
                ">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"tEXt", b"Comment\x00" + text.encode())
            + chunk(b"IEND", b""))


def test_installer_media_metadata_secret(tmp_path):
    bi = _installer()
    bad = tmp_path / "img.png"
    bad.write_bytes(_png_with_text(f"password is {V}"))
    assert bi._content_has_secret(bad)
    clean = tmp_path / "clean.png"
    clean.write_bytes(_png_with_text("a sunny day"))
    assert not bi._content_has_secret(clean)
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(
        f"%PDF-1.4\n<< /Title (password is {V}) >>\n".encode())
    assert bi._content_has_secret(pdf)
    jpg = tmp_path / "pic.jpg"
    jpg.write_bytes(
        b"\xff\xd8\xff\xfe\x00\x10"
        + f"password is {V}".encode() + b"\xff\xd9")
    assert bi._content_has_secret(jpg)


def test_installer_entry_and_gzip_header_names(tmp_path):
    bi = _installer()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(f"password={V}.txt", "hello\n")
    bundle = tmp_path / "bundle.zip"
    bundle.write_bytes(buf.getvalue())
    assert bi._content_has_secret(bundle)
    buf = io.BytesIO()
    with gzip.GzipFile(
            filename=f"password={V}.txt", mode="wb",
            fileobj=buf) as fh:
        fh.write(b"hello\n")
    gz = tmp_path / "a.dat"
    gz.write_bytes(buf.getvalue())
    assert bi._content_has_secret(gz)
    buf = io.BytesIO()
    with gzip.GzipFile(
            filename="notes.txt", mode="wb",
            fileobj=buf) as fh:
        fh.write(b"hello\n")
    ok = tmp_path / "b.dat"
    ok.write_bytes(buf.getvalue())
    assert not bi._content_has_secret(ok)
    loose = tmp_path / f"password={V}.txt"
    loose.write_text("hello\n", encoding="utf-8")
    assert bi._content_has_secret(loose)


def test_installer_forbidden_names():
    bi = _installer()
    for name in ("kubeconfig", ".vault-token",
                 ".terraformrc", "authorized_keys",
                 "terraform.tfstate",
                 "terraform.tfstate.backup",
                 "credentials.csv",
                 "service-account.json",
                 "service_account_key.json",
                 "firebase-adminsdk-abc.json",
                 "secret.yaml", ".envrc.local"):
        assert bi._forbidden_shipped([name]), name
    for name in ("notes.txt", "config.yaml",
                 "service.py", "secretary.txt"):
        assert not bi._forbidden_shipped([name]), name
