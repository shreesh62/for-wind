"""Prod10 lane D holdouts: latency/security/packaging.

Reproduced on base f419e2fe, fixed generally (no
test-specific hardcoding), synthetic fixtures only:
split-literal credential shapes, no real secret, no PC,
no voice, no sends.

Defects pinned here:
- PEM-block / curl-credential / URL-userinfo bare regexes
  were quadratic on repeated no-completion shapes; linear
  span scanners preserve the same masking semantics.
- CLI credential grammar missed single-dash long flags,
  --access-key family, ipmitool/mosquitto/snmp/ncftp/lftp
  password flags, net use without a device name, Maven/
  Gradle/SBT -D/-P property secrets, gem --key, and
  credential header shapes.
- Copula separators split whole words (header/island),
  masking tails as values; secret-store slash paths
  (secret/app, /run/secrets/tok) were masked as stated
  values.
- Subprocess env: toolchain/compiler-search/package-config
  families and *_PASS/*_AUTH/*_KEY-style suffix families
  survived extra_keep; overrides could duplicate-case a
  name or carry NUL/control values; a UNC which hit was
  accepted as trusted.
- Generic store lock opened through hardlinked/FIFO/dir
  leaves (writing its lock byte into the victim).
- Installer: angle-bracket placeholder exclusion swallowed
  credential-shaped values, binary-suffix textual payloads
  skipped the prose scan, zip entry extra fields were not
  scanned, ADS .env:stream names shipped.
- Cross-origin redirect kept referer/forwarded/identity
  headers.
"""
import io
import os
import time
import zipfile
from pathlib import Path

import pytest

V = "Xq7!" + "zebra9Kite"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text


# -- quadratic bare shapes ---------------------------------

def test_pem_repeated_begin_is_linear_and_masks_headers():
    from friday.secrets_text import contains_secret, redact
    contains_secret("password: " + V)
    redact("password: " + V)
    s = "-----BEGIN PRIVATE KEY----- " * 1103
    start = time.perf_counter()
    out = redact(s + "z")
    elapsed = time.perf_counter() - start
    assert elapsed < 2.0
    assert contains_secret(s)


def test_pem_block_semantics_preserved():
    from friday.secrets_text import redact
    block = ("-----BEGIN PRIVATE KEY----- abc123 "
             "-----END PRIVATE KEY-----")
    assert redact(block) == "[redacted]"
    two = block + " mid " + block
    assert redact(two) == "[redacted] mid [redacted]"


def test_curl_no_flag_line_is_linear():
    from friday.secrets_text import contains_secret, redact
    contains_secret("password: " + V)
    s = "curl https://example.com " * 1280
    start = time.perf_counter()
    assert not contains_secret(s + "z")
    assert time.perf_counter() - start < 2.0
    assert redact(s + "z") == s + "z"


def test_curl_credential_semantics_preserved():
    assert _masked(f"curl -u bob:{V} https://example.com")
    assert _masked(f"curl --user=bob:{V} https://example.com")
    assert _masked(f"curl --user bob:{V} https://example.com")
    assert _masked(f"curl -ubob:{V} https://example.com")
    assert _clean("curl https://example.com -o out.html")


def test_userinfo_no_at_token_is_linear():
    from friday.secrets_text import contains_secret, redact
    contains_secret("password: " + V)
    s = "http://a:b" * 3200
    start = time.perf_counter()
    assert not contains_secret(s + "z")
    assert redact(s + "z") == s + "z"
    assert time.perf_counter() - start < 2.0


def test_userinfo_semantics_preserved():
    assert _masked(f"https://bob:{V}@example.com/x")
    assert _masked(f"9-http://bob:{V}@example.com/x")
    assert _clean("https://example.com/x")


# -- CLI grammar -------------------------------------------

@pytest.mark.parametrize("text", [
    f"tool -pass {V}",
    f"tool --access-key {V}",
    f"tool --subscription-key {V}",
    f"tool --private-token {V}",
    f"ipmitool -H host -U bob -P {V} chassis status",
    f"mosquitto_pub -h broker -u bob -P {V} -t t -m hi",
    f"snmpwalk -v3 -u bob -A {V} -X {V} host",
    f"net use \\\\server\\share {V} /user:bob",
    f"net use Z: \\\\server\\share {V} /user:bob",
    f"lftp -u bob,{V} ftp.example.com",
    f"ncftp -u bob -p {V} ftp.example.com",
    f"mvn deploy -Dpassword={V}",
    f"gradle publish -Ppassword={V}",
    f"sbt publish -Dpassword={V}",
    f"gem push pkg.gem --key {V}",
    f"X-Api-Key: {V}",
    f"api-key: {V}",
])
def test_cli_new_families_masked(text):
    assert _masked(text), text


@pytest.mark.parametrize("text", [
    "tool --token-file /run/secrets/tok",
    "tool --password-file /run/secrets/pw",
    "tool --password-stdin",
    "vault kv get secret/app",
    "the X-Api-Key header is required",
    "api key header is required",
    "token issue",
    "the --password flag is required",
    "ssh -p 2222 bob@host",
    "mvn test -DskipTests=true",
    "net use \\\\server\\share /user:bob",
    "net use Z: \\\\server\\share",
    "snmpwalk -v2c -c public host",
])
def test_cli_benign_neighbours_clean(text):
    assert _clean(text), text


def test_copula_whole_word_and_real_values():
    assert _masked(f"password is {V}")
    assert _masked(f"password hai {V}")
    assert _masked(f"passphrase is {V}")
    # Whole-word value after a strong label is still a
    # stated value, masked whole, not split at a copula.
    from friday.secrets_text import redact
    assert redact("password hello") == "password [redacted]"
    assert redact("passphrase island") == \
        "passphrase [redacted]"


def test_secret_store_slash_credential_still_masked():
    assert _masked(f"secret/{V}")
    assert _clean("vault kv get secret/app")


# -- subprocess env / overrides / which --------------------

def test_env_toolchain_and_suffix_families_blocked():
    from friday.bounded_subprocess import scrubbed_env
    names = [
        "RUSTUP_TOOLCHAIN", "GOROOT", "DOTNET_ROOT",
        "SDKROOT", "CPATH", "C_INCLUDE_PATH",
        "LIBRARY_PATH", "INCLUDE", "LIB",
        "NPM_CONFIG_SCRIPT_SHELL", "NPM_CONFIG_REGISTRY",
        "PIP_INDEX_URL", "TF_VAR_dbpass",
        "FOO_PASS", "FOO_PWD", "FOO_AUTH", "FOO_BEARER",
        "FOO_CREDENTIAL", "FOO_APIKEY", "FOO_KEY",
        "FOO_CONNECTION_STRING", "FOO_CONFIG_FILE",
        "FOO_SECRET_FILE", "ANSIBLE_BECOME_PASS",
    ]
    source = {name: "/tmp/x" for name in names}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(source=source, extra_keep=names)
    for name in names:
        assert name not in env, name


def test_env_deliberate_keeps_survive():
    from friday.bounded_subprocess import scrubbed_env
    names = ["CARGO_HOME", "JAVA_HOME", "NODE_PATH",
             "FONTCONFIG_PATH"]
    source = {name: "/opt/x" for name in names}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(source=source, extra_keep=names)
    for name in names:
        assert env.get(name) == "/opt/x", name


def test_overrides_duplicate_case_and_controls():
    from friday.bounded_subprocess import scrubbed_env
    env = scrubbed_env(
        source={"PATH": "/usr/bin"},
        overrides={"Path": "/evil", "FOO": "a\x00b",
                   "BAR": "x\ny", "PYTHONPATH": "/opt/chosen"})
    assert [k for k in env if k.upper() == "PATH"] == ["Path"]
    assert "FOO" not in env and "BAR" not in env
    assert env["PYTHONPATH"] == "/opt/chosen"


def test_which_unc_and_device_spellings_refused(tmp_path):
    from friday.bounded_subprocess import acceptable_which_hit
    assert acceptable_which_hit(
        r"\\srv\share\npm.cmd", "npm") is None
    assert acceptable_which_hit(
        r"\\?\UNC\srv\share\npm.cmd", "npm") is None
    # Device spellings of a real PATHEXT program resolve to
    # its plain path on either host. A spelled path that
    # does not exist is not a program on Windows, where
    # existence is decidable (run54: C:\Tools\npm.cmd is
    # absent on the runner, so it correctly refused);
    # on POSIX a Windows spelling cannot be stat'ed and
    # the canonical spelling is the verdict available.
    tools = tmp_path / "Tools"
    tools.mkdir()
    (tools / "npm.cmd").write_bytes(b"@echo off\r\n")
    plain = str(tools / "npm.cmd")
    assert acceptable_which_hit(
        "\\\\?\\" + plain, "npm") == plain
    assert acceptable_which_hit(
        "\\??\\" + plain, "npm") == plain
    if os.name == "nt":
        assert acceptable_which_hit(
            "//?/" + plain.replace("\\", "/"),
            "npm") == plain
    missing = acceptable_which_hit(
        "//?/C:/Tools/npm.cmd", "npm")
    if os.name == "nt":
        assert missing is None
    else:
        assert missing == r"C:\Tools\npm.cmd"


# -- lock leaf refusal -------------------------------------

def test_lock_hardlink_fifo_dir_refused(tmp_path, caplog):
    # Hardlink leaf still refused (victim alias); dir/FIFO
    # leaves are quarantined preserved exactly once with
    # a visible warning and locking restored (suite57-a,
    # prod20 semantics) -- never opened through.
    import logging
    import stat as _stat
    from friday.atomic_io import interprocess_lock
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"")
    os.link(victim, tmp_path / "state.json.lock")
    with pytest.raises(OSError, match="refusing"):
        with interprocess_lock(tmp_path / "state.json"):
            pass
    assert victim.read_bytes() == b""
    (tmp_path / "dir.json.lock").mkdir()
    (tmp_path / "dir.json.lock" / "keep").write_text(
        "keep", encoding="utf-8")
    with caplog.at_level(logging.WARNING,
                         logger="friday.atomic_io"):
        with interprocess_lock(tmp_path / "dir.json",
                               timeout_s=2):
            pass
    assert (tmp_path / "dir.json.lock").is_file()
    kept = list(tmp_path.glob("dir.json.lock.corrupt-*"))
    assert len(kept) == 1 and kept[0].is_dir()
    assert (kept[0] / "keep").read_text(
        encoding="utf-8") == "keep"
    assert any("dir.json.lock" in r.getMessage()
               and "quarantined" in r.getMessage()
               for r in caplog.records), caplog.records
    with interprocess_lock(tmp_path / "dir.json",
                           timeout_s=2):
        pass
    assert len(list(tmp_path.glob(
        "dir.json.lock.corrupt-*"))) == 1
    if hasattr(os, "mkfifo"):
        os.mkfifo(tmp_path / "fifo.json.lock")
        with interprocess_lock(tmp_path / "fifo.json",
                               timeout_s=2):
            pass
        assert (tmp_path / "fifo.json.lock").is_file()
        kept = list(tmp_path.glob("fifo.json.lock.corrupt-*"))
        assert len(kept) == 1
        assert _stat.S_ISFIFO(kept[0].lstat().st_mode)
    with interprocess_lock(tmp_path / "ok.json"):
        pass
    with interprocess_lock(tmp_path / "ok.json"):
        pass


# -- installer scan ----------------------------------------

def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod10",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_placeholder_bracket_bypass(tmp_path):
    bi = _installer()
    bad = tmp_path / "a.txt"
    bad.write_text(f"api_key = <{V}>\n", encoding="utf-8")
    assert bi._content_has_secret(bad)
    for index, text in enumerate(
            ("api_key = <your-key-here>\n",
             "api_key = your-key-here\n")):
        good = tmp_path / f"b{index}.txt"
        good.write_text(text, encoding="utf-8")
        assert not bi._content_has_secret(good)


def test_installer_binary_suffix_textual_payload(tmp_path):
    bi = _installer()
    for name in ("h.png", "i.pdf", "j.exe", "n.wasm"):
        path = tmp_path / name
        path.write_text(f"password is {V}\n", encoding="utf-8")
        assert bi._content_has_secret(path), name
    clean = tmp_path / "ok.png"
    clean.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    assert not bi._content_has_secret(clean)


def test_installer_zip_extra_and_ads_name(tmp_path):
    bi = _installer()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        info = zipfile.ZipInfo("notes.txt")
        info.extra = b"\x99\x99" + len(
            f"password is {V}".encode()).to_bytes(2, "little") \
            + f"password is {V}".encode()
        archive.writestr(info, "hello\n")
    bundle = tmp_path / "bundle.zip"
    bundle.write_bytes(buf.getvalue())
    assert bi._content_has_secret(bundle)
    assert bi._forbidden_shipped([".env:stream"])
    assert bi._forbidden_shipped(["notes.txt:.env"])
    assert not bi._forbidden_shipped(["notes.txt"])


# -- redirect header stripping -----------------------------

def test_redirect_strips_identity_headers():
    from friday.safety.web_fetch import _redirect_next
    headers = {
        "Authorization": "Bearer x",
        "Referer": "https://example.com/private",
        "X-Forwarded-For": "192.0.2.1",
        "X-Real-IP": "192.0.2.1",
        "X-User-Id": "u1",
        "X-Tenant-Id": "t1",
        "X-Client-Id": "c1",
        "X-Request-Id": "r1",
        "X-Client-Version": "1.0",
        "X-Ok": "yes",
    }
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers, 302,
        "https://other.example/b")
    for gone in ("Authorization", "Referer",
                 "X-Forwarded-For", "X-Real-IP", "X-User-Id",
                 "X-Tenant-Id", "X-Client-Id"):
        assert gone not in kept, gone
    for kept_name in ("X-Request-Id", "X-Client-Version",
                      "X-Ok"):
        assert kept_name in kept, kept_name
