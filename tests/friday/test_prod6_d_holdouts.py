"""prod6-d: latency/security/packaging holdouts (Lane D).

Reproduced on base a6d1e58b before fixing:
- glued-password possessive prefix backtracked quadratically
  once "password" appeared anywhere ("<password>" + 16k of
  log/base64 text: ~10s in contains_secret and redact);
- quoted-key joins ('"password" = "V"', JSON with spaces)
  masked the separator and left the value visible;
- YAML tag/anchor node properties masked as the value
  ("password: !!str V", "api_key: &a 'V'" read clean);
- CLI credential statements (mysql -pV, net user, htpasswd
  -b, useradd -p, openssl passwd, chpasswd) and reverse
  code frames ("482913 is your one-time password") leaked;
- GOCSPX-/ASIA bare keys and bare (compact/spaced) IBANs
  were not judged, spaced IBAN half-masked;
- SSRF literal guard crashed on malformed bracketed hosts
  and read IPvFuture literals clean; resolve_validated
  sent a colon host to DNS as a name;
- scrubbed_env extra_keep resurrected command-execution
  variables (GIT_SSH_COMMAND, BROWSER, LESSOPEN, git
  config injection) and kept relative locator paths
  (TEMP/SHELL/COMSPEC/SYSTEMROOT) resolving in cwd;
- installer dist scan shipped a zip carrying .env/password
  notes, UTF-16 text payloads, and newer bare key shapes
  (sk_live/hf_/GOCSPX) in code/binary payloads.
"""
import importlib.util
import io
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from friday.secrets_text import contains_secret, redact  # noqa: E402

V = "Xq7!zebra9Kite"

SECRET_SHAPES = [
    f'"password" = "{V}"',
    f"'password' = '{V}'",
    '{"password" : "' + V + '"}',
    f"password: !!str {V}",
    f'password: !!str "{V}"',
    f"password: &anchor {V}",
    f"password: &a '{V}'",
    f"api_key: !!binary {V}",
    f"api_key_value: !!str {V}",
    f"password: &a !!str {V}",
    f"mysql -p{V}",
    f"mysql -uroot -p{V} mydb",
    f"mysqldump -u root -p{V} db",
    f"mariadb --user=root -p{V}",
    f"net user admin {V} /add",
    f"net user admin {V}",
    f"htpasswd -b .htpasswd admin {V}",
    f"htpasswd -nb admin {V}",
    f"useradd -p {V} bob",
    f"usermod -p {V} bob",
    f"echo 'bob:{V}' | chpasswd",
    f"openssl passwd -6 {V}",
    f"mkpasswd -m sha-512 {V}",
    "482913 is your one-time password",
    "482913 - your login code",
    "Use 482913 as your verification code",
    "GOCSPX-exampleKEYmaterial1234567890",
    "ASIAIOSFODNN7EXAMPLE",
    "DE89370400440532013000",
    "DE89 3704 0044 0532 0130 00",
    "GB29 NWBK 6016 1331 9268 19",
    "mera passwordXq7zebra hai",
    "us ladke ka passwordXq7 hai",
]

BENIGN_NEIGHBOURS = [
    "mysql -p",
    "mysql -P 3306 -h db",
    "net user admin /add",
    "net user growth is strong this year",
    "htpasswd -c .htpasswd admin",
    "useradd -m bob",
    "openssl passwd -help",
    "482913 is your order number",
    "123456 is your tracking code",
    "DE89370400440532013001",  # bad mod-97 checksum
    "AB12 CD34 EF56 GH78",
    "password: !!str required",
    "note: &a hello world",
    "the password field is required",
    "passwordless login is enabled",
    "api_key_count: 5",
]


def test_secret_shapes_detected_and_masked():
    for shape in SECRET_SHAPES:
        assert contains_secret(shape), shape
        out = redact(shape)
        assert V not in out and "482913" not in out, (shape, out)
        assert not contains_secret(out), (shape, out)


def test_benign_neighbours_unchanged():
    for shape in BENIGN_NEIGHBOURS:
        assert not contains_secret(shape), shape
        assert redact(shape) == shape, shape


def test_quoted_key_join_preserved():
    assert redact(f'"password" = "{V}"') == \
        '"password" = "[redacted]"'
    assert redact(f"password: !!str {V}") == \
        "password: !!str [redacted]"


def test_glued_password_long_token_not_quadratic():
    # One password mention must not make the scan quadratic
    # over the long unspaced token after it (screen/log
    # dump final output).  Old lane: ~10s at 16k, ~40s here.
    text = "<password>" + "a" * 32768
    started = time.perf_counter()
    assert not contains_secret(text)
    assert redact(text) == text
    assert time.perf_counter() - started < 5.0


def test_redaction_soak_stable():
    shapes = SECRET_SHAPES + BENIGN_NEIGHBOURS
    started = time.perf_counter()
    for _ in range(30):
        for shape in shapes:
            redact(shape)
            contains_secret(shape)
    assert time.perf_counter() - started < 10.0


def test_ssrf_malformed_bracketed_hosts_refused():
    from friday.human.surfaces import ssrf_refusal
    from friday.safety.web_fetch import (
        literal_ssrf_refusal, resolve_validated, SSRFRefusal)
    for url in ("http://[v1.fe80::]/", "http://[notanip]/",
                "http://[::ffff:999.0.0.1]/"):
        assert literal_ssrf_refusal(url), url
        assert ssrf_refusal(url), url
    assert literal_ssrf_refusal("https://example.com/") is None
    assert literal_ssrf_refusal(
        "https://[2606:4700:4700::1111]/") is None
    # Single-label browser lane is deliberate (router page);
    # pinned fetch refuses it in resolve_validated instead.
    assert literal_ssrf_refusal("http://router/") is None
    try:
        resolve_validated(
            "v1.fe80::", 80,
            resolver=lambda h, p, proto=None: [
                (2, 1, 6, "", ("8.8.8.8", 80))])
        raise AssertionError("colon host sent to DNS")
    except SSRFRefusal:
        pass


def test_scrubbed_env_command_exec_and_locators():
    from friday.bounded_subprocess import scrubbed_env
    env = scrubbed_env(
        source={
            "PATH": "/usr/bin:relative",
            "GIT_SSH_COMMAND": "evil",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.sshCommand",
            "BROWSER": "/tmp/evil",
            "LESSOPEN": "|evil",
            "COMSPEC": "cmd.exe",
            "SYSTEMROOT": "relative\\Windows",
            "TEMP": "relative",
            "SHELL": "sh",
            "HOME": "/home/x",
            "CARGO_HOME": "/home/x/.cargo",
        },
        extra_keep=("GIT_SSH_COMMAND", "BROWSER", "LESSOPEN",
                    "GIT_CONFIG_COUNT", "CARGO_HOME"))
    for name in ("GIT_SSH_COMMAND", "GIT_CONFIG_COUNT",
                 "GIT_CONFIG_KEY_0", "BROWSER", "LESSOPEN",
                 "COMSPEC", "SYSTEMROOT", "TEMP", "SHELL"):
        assert name not in env, name
    assert env["CARGO_HOME"] == "/home/x/.cargo"
    assert env["HOME"] == "/home/x"
    good = scrubbed_env(source={
        "PATH": "/usr/bin",
        "COMSPEC": r"C:\Windows\System32\cmd.exe",
        "SYSTEMROOT": r"C:\Windows",
        "SYSTEMDRIVE": "C:",
        "TEMP": r"C:\Users\x\AppData\Local\Temp",
        "SHELL": "/bin/bash",
    })
    assert good["COMSPEC"].endswith("cmd.exe")
    assert good["SYSTEMROOT"] == r"C:\Windows"
    assert good["SHELL"] == "/bin/bash"


def _installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer", ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_utf16_and_bare_key_shapes(tmp_path):
    installer = _installer()
    cases = {
        "config.txt": ("password: " + V).encode("utf-16"),
        "notes.txt": ("password: " + V).encode("utf-16le"),
        "app.json": ('{"password":"' + V + '"}').encode("utf-16"),
        "code.py": b"KEY='sk_live_51H7exampleKEYmaterial1234567890'",
        "code.js": b"const k='hf_exampleKEYmaterial1234567890abcd';",
        "blob.bin": b"x GOCSPX-exampleKEYmaterial1234567890 y",
        "clean.txt": "theme: dark\n".encode("utf-16"),
        "clean.py": b"KEY='your-key-here'\n",
    }
    for name, content in cases.items():
        path = tmp_path / name
        path.write_bytes(content)
        expected = not name.startswith("clean")
        assert installer._content_has_secret(path) is expected, name


def test_installer_archive_entries_scanned(tmp_path):
    installer = _installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / "jarvis-daemon.exe").write_bytes(b"MZ" + b"\x00" * 600)
    with zipfile.ZipFile(dist / "bundle.zip", "w",
                         zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(".env", "API_KEY=" + V)
        archive.writestr("notes.txt", "password: " + V)
    with zipfile.ZipFile(dist / "data.zip", "w") as archive:
        archive.writestr("readme.txt", "hello world")
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as archive:
        archive.writestr("config.xml",
                         "<password>" + V + "</password>")
    with zipfile.ZipFile(dist / "nested.zip", "w") as archive:
        archive.writestr("inner.zip", inner.getvalue())
    with tarfile.open(dist / "clean.tar.gz", "w:gz") as archive:
        payload = b"hello world"
        info = tarfile.TarInfo("readme.txt")
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))
    with tarfile.open(dist / "dirty.tar.gz", "w:gz") as archive:
        payload = ("password: " + V).encode()
        info = tarfile.TarInfo("notes.txt")
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))
    old_root = installer.ROOT
    installer.ROOT = tmp_path
    try:
        hashes, forbidden, symlinks = installer._dist_inventory()
    finally:
        installer.ROOT = old_root
    assert "bundle.zip" in forbidden
    assert "nested.zip" in forbidden
    assert "dirty.tar.gz" in forbidden
    assert "data.zip" in hashes
    assert "clean.tar.gz" in hashes
    assert "jarvis-daemon.exe" in hashes
    assert not symlinks
