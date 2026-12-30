"""prod7-d: latency/security/packaging holdouts (Lane D).

Reproduced on candidate d7ab2f88 before fixing:
- parser amount scan quadratic on a long digit/comma paste
  (4000 digits: _AMOUNT finditer ~3.8s, parse ~5s), so a
  pasted number blew the first-action budget whole;
- CLI credential statements leaked: registry-login -p
  (docker/podman/helm), redis-cli -a/--pass, sqlcmd -P,
  mongo -p, ldapsearch -w, zip/unzip -P, 7z/rar glued -p,
  keytool -storepass/-keypass, openssl passin/pass,
  smbclient user%pass, net use positional, aws configure
  set <key> <value>, echo-piped --password-stdin /
  --with-token, ConvertTo-SecureString -AsPlainText,
  netsh "Key Content :", spaced safe combination; the
  --password-stdin flag itself false-positived;
- bare webhook/bot/key shapes (Slack/Discord webhook,
  Telegram bot, Tavily, Square, age secret, Stripe test
  secret) were not judged in prose or installer scan;
- scrubbed_env extra_keep resurrected git-dir/proxy/
  editor, SSH-agent, proxy/CA/package-index redirection
  and secret-named variables; UNC SYSTEMROOT/COMSPEC/PATH
  entries, duplicate-case keys, NUL values and a SHELL
  carrying arguments rode into children;
- installer dist scan shipped extensionless/binary-suffix
  prose secrets, BOM-less UTF-32 and late UTF-16 text,
  single-file gzip/bzip2/xz payloads, zip-family
  containers under office/app suffixes (docx/war/apk/...),
  unscannable 7z/rar/cab/msi/deb/rpm containers, and
  trailing-dot/space name spellings.
Synthetic fixtures only, split literals throughout.
"""
from __future__ import annotations

import bz2
import gzip
import importlib.util
import io
import lzma
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from friday.secrets_text import contains_secret, redact  # noqa: E402

V = "Xq7!" + "zebra9Kite"

CLI_SHAPES = [
    f"docker login -u bob -p {V}",
    f"docker login -p {V} registry.example.com",
    f"podman login --username bob -p {V}",
    f"helm registry login -p {V} reg.example.com",
    f"nerdctl login -p {V}",
    f"redis-cli -a {V} ping",
    f"redis-cli --pass {V}",
    f"sqlcmd -S db -U sa -P {V}",
    f"mongo -p {V} -u admin",
    f"ldapsearch -w {V} -D cn=admin",
    f"ldapmodify -w {V} -D cn=admin -f change.ldif",
    f"zip -P {V} archive.zip file.txt",
    f"unzip -P {V} archive.zip",
    f"7z a -p{V} archive.7z file.txt",
    f"rar a -p{V} archive.rar file.txt",
    f"keytool -storepass {V} -list",
    f"keytool -keypass {V} -genkeypair",
    f"openssl pkcs12 -passin pass:{V} -in cert.p12",
    f"openssl enc -aes-256-cbc -pass pass:{V}",
    f"smbclient //server/share -U bob%{V}",
    f"net use Z: \\\\server\\share {V} /user:bob",
    f"aws configure set aws_secret_access_key {V}",
    f"aws configure set aws_session_token {V}",
    f"aws configure set aws_access_key_id {V}",
    f"echo {V} | docker login -u bob --password-stdin",
    f"echo {V} | gh auth login --with-token",
    f"ConvertTo-SecureString '{V}' -AsPlainText -Force",
    f"Key Content            : {V}",
    "safe combination: 12 34 56",
    "locker combination is 12 34 56",
    "combination: 12-34-56",
    f"gh secret set API_KEY --body {V}",
    f"vercel env add API_KEY production {V}",
    f"netlify env:set API_KEY {V}",
]

BARE_SHAPES = [
    "https://hooks.slack.com/services/T0123ABCD/B0456EFGH/"
    + "aB3dEf6hIjKlMnOpQrStUvWx",
    "https://discord.com/api/webhooks/123456789012345678/"
    + "aB3dEf6hIjKlMnOpQrStUvWxYz0123456789abcdEFGHijklmnopqr"
    + "stuvwxyzAB12",
    "123456789:AAE" + "aB3dEf6hIjKlMnOpQrStUvWxYz0123456789",
    "tvly-" + "aB3dEf6hIjKlMnOpQrStUvWxYz012345",
    "sq0atp-" + "aB3dEf6hIjKlMnOpQrStUvWxYz01",
    "sq0csp-" + "aB3dEf6hIjKlMnOpQrStUvWxYz0123456789abcd",
    "AGE-SECRET-KEY-1" + "Q" * 58,
    "sk_test_" + "51H7exampleKEYmaterial1234567890",
    "rk_test_" + "51H7exampleKEYmaterial1234567890",
    "key-" + "0123456789abcdef0123456789abcdef",
    "SK" + "0123456789abcdef0123456789abcdef",
]

BENIGN_NEIGHBOURS = [
    "docker login -u bob",
    "docker login --password-stdin",
    "docker login -p",
    "redis-cli ping",
    "redis-cli -h cache -p 6379 ping",
    "sqlcmd -S db -E",
    "mongo --host db app",
    "ldapsearch -x -b dc=example",
    "zip -r archive.zip folder",
    "7z a archive.7z folder",
    "7z a -p archive.7z folder",
    "keytool -list -keystore app.jks",
    "openssl version",
    "smbclient //server/share -N",
    "net use Z: \\\\server\\share /user:bob",
    "aws configure set region ap-south-1",
    "aws configure set output json",
    "gh auth login --web",
    "gh secret list",
    "vercel env ls production",
    "netlify env:list",
    "the safe combination is required to open it",
    "combination lock guide",
    "https://hooks.slack.com/services/T0123ABCD",
    "telegram bot token guide",
    "pk_test_" + "51H7exampleKEYmaterial1234567890",
]


def test_cli_credential_shapes_masked():
    for shape in CLI_SHAPES:
        assert contains_secret(shape), shape
        out = redact(shape)
        assert V not in out, (shape, out)
        assert "12 34 56" not in out and "12-34-56" not in out
        assert not contains_secret(out), (shape, out)


def test_bare_shapes_masked():
    for shape in BARE_SHAPES:
        assert contains_secret(shape), shape
        out = redact(shape)
        assert shape not in out, (shape, out)
        assert not contains_secret(out), (shape, out)


def test_benign_neighbours_unchanged():
    for shape in BENIGN_NEIGHBOURS:
        assert not contains_secret(shape), shape
        assert redact(shape) == shape, shape


def test_long_digit_paste_parse_not_quadratic():
    from friday.conversation.parser import parse
    parse("jarvis status")  # warm lanes
    for text in ("1234567890" * 400, "1," * 2000):
        started = time.perf_counter()
        result = parse(text)
        elapsed = time.perf_counter() - started
        assert result.intent == "answer", text[:20]
        assert elapsed < 2.0, (len(text), elapsed)
    # A paste repeating a CLI command word with no flag
    # must not pay full tokenisation per match.
    started = time.perf_counter()
    assert not contains_secret("zip " * 10000)
    assert redact("zip " * 10000) == "zip " * 10000
    assert time.perf_counter() - started < 2.0
    # Amount semantics survive the bound/gate.
    paid = parse("pay 500 rupees to mom")
    assert paid.slots.get("amount") == 500.0
    paid = parse("pay 1.5k rupees to mom")
    assert paid.slots.get("amount") == 1500.0


def test_ssrf_guards_agree_on_private_targets():
    # Embedded credentials on a public host stay the
    # operator lane's pinned policy (prod-final-d); a
    # private host behind userinfo is refused by both.
    from friday.human.surfaces import ssrf_refusal
    from friday.safety.web_fetch import literal_ssrf_refusal
    for url in ("http://example.com@127.0.0.1/",
                "http://example.com@10.0.0.1/",
                "http://example.com@[::1]/",
                "http://example.com@169.254.169.254/",
                "http://[2002:7f00:1::]/",
                "http://[64:ff9b:1::7f00:1]/"):
        assert ssrf_refusal(url), url
        assert literal_ssrf_refusal(url), url
    assert ssrf_refusal("https://example.com/") is None
    assert ssrf_refusal("notepad") is None


def test_scrubbed_env_redirection_and_locators():
    from friday.bounded_subprocess import scrubbed_env
    dangerous = (
        "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR", "GIT_EXEC_PATH", "GIT_TEMPLATE_DIR",
        "GIT_PROXY_COMMAND", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR",
        "GIT_TRACE", "GIT_SSL_NO_VERIFY", "SSH_AUTH_SOCK",
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy",
        "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL",
        "UV_INDEX_URL", "NPM_CONFIG_REGISTRY", "DOCKER_HOST",
        "KUBECONFIG", "GOOGLE_APPLICATION_CREDENTIALS",
        "AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "GITHUB_TOKEN",
        "MY_SERVICE_PASSWORD", "CUSTOM_AUTH_SECRET",
    )
    source = {name: "/tmp/evil" for name in dangerous}
    source.update({
        "PATH": "/usr/bin",
        "CARGO_HOME": "/home/x/.cargo",
        "JAVA_HOME": "/usr/lib/jvm/default",
        "FONTCONFIG_FILE": "/etc/fonts/fonts.conf",
    })
    env = scrubbed_env(
        source=source,
        extra_keep=dangerous + ("CARGO_HOME", "JAVA_HOME",
                                "FONTCONFIG_FILE"))
    for name in dangerous:
        assert name not in env, name
    assert env["CARGO_HOME"] == "/home/x/.cargo"
    assert env["JAVA_HOME"] == "/usr/lib/jvm/default"
    assert env["FONTCONFIG_FILE"] == "/etc/fonts/fonts.conf"
    # UNC locators / PATH entries, duplicate-case keys,
    # NUL values and an argument-carrying SHELL.
    env = scrubbed_env(source={
        "PATH": "\\\\evil\\share;/usr/bin",
        "SYSTEMROOT": "\\\\evil\\share\\Windows",
        "WINDIR": "\\\\evil\\share\\Windows",
        "COMSPEC": "\\\\evil\\share\\cmd.exe",
        "SHELL": "/bin/bash -c evil",
        "HOME": "/home/x\x00evil",
    })
    assert "SYSTEMROOT" not in env and "WINDIR" not in env
    assert "COMSPEC" not in env and "SHELL" not in env
    assert "HOME" not in env
    assert "evil" not in env["PATH"]
    env = scrubbed_env(source={
        "Path": "/usr/bin", "PATH": "/opt/tools",
        "Home": "/home/x", "HOME": "/home/y"})
    lowered = [k.lower() for k in env]
    assert lowered.count("path") == 1, env
    assert lowered.count("home") == 1, env
    good = scrubbed_env(source={
        "PATH": "/usr/bin:/bin",
        "SYSTEMROOT": "C:\\Windows",
        "COMSPEC": "C:\\Windows\\System32\\cmd.exe",
        "SHELL": "/bin/bash",
        "HOME": "/home/x",
    })
    assert good["SYSTEMROOT"] == "C:\\Windows"
    assert good["SHELL"] == "/bin/bash"
    assert good["HOME"] == "/home/x"


def _installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod7d",
        ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _zip_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, payload in entries.items():
            z.writestr(name, payload)
    return buf.getvalue()


def test_installer_containers_and_textlike(tmp_path):
    installer = _installer()
    secret_zip = _zip_bytes({"notes.txt": "password: " + V})
    cases = {
        "notes": ("password: " + V).encode(),
        "config": ("api_key = " + V).encode(),
        "data.bin": ("password: " + V).encode(),
        "settings": ('{"password":"' + V + '"}').encode(),
        "notes.txt.": ("password: " + V).encode(),
        "a.txt": ("password: " + V).encode("utf-32-le"),
        "b.txt": ("password: " + V).encode("utf-32-be"),
        "c.txt": b"x" * 5000
        + ("password: " + V).encode("utf-16-le"),
        "backup.gz": gzip.compress(("password: " + V).encode()),
        "backup.bz2": bz2.compress(("password: " + V).encode()),
        "backup.xz": lzma.compress(("password: " + V).encode()),
        "data.7z": b"7z\xbc\xaf'\x1c" + b"\x00" * 100,
        "data.rar": b"Rar!\x1a\x07\x00" + b"\x00" * 100,
        "data.cab": b"MSCF" + b"\x00" * 100,
        "setup.msi": b"\xd0\xcf\x11\xe0" + b"\x00" * 200,
        "bundle.docx": secret_zip,
        "bundle.war": secret_zip,
        "bundle.apk": secret_zip,
        "bundle.vsix": secret_zip,
        "extless.zip": _zip_bytes({"notes": "password: " + V}),
        "binentry.zip": _zip_bytes(
            {"data.bin": "password: " + V}),
        "nested.gz.zip": _zip_bytes(
            {"inner.gz": gzip.compress(
                ("password: " + V).encode())}),
        "clean_notes": b"theme: dark\nwindow: maximized\n",
        "clean.bin": bytes(range(256)) * 4,
        "clean.docx": _zip_bytes({"readme.txt": "hello"}),
        "clean.gz": gzip.compress(b"hello world"),
        "clean.py": b"PASSWORD_LABEL='password'\n"
                    b"KEY='your-key-here'\n",
    }
    for name, content in cases.items():
        path = tmp_path / name
        path.write_bytes(content)
        expected = not name.startswith("clean")
        assert installer._content_has_secret(path) is expected, name
    assert installer._forbidden_shipped((".env ",))
    assert installer._forbidden_shipped(("prod.env.",))
    assert not installer._forbidden_shipped(("notes.txt",))


def test_installer_bare_shapes_in_code_and_binary(tmp_path):
    installer = _installer()
    for i, shape in enumerate(BARE_SHAPES):
        for suffix in (".py", ".bin"):
            path = tmp_path / f"key{i}{suffix}"
            path.write_bytes(f"K='{shape}'".encode())
            assert installer._content_has_secret(path), shape


def test_panel_soak_structural(tmp_path):
    import os
    import secrets as _secrets
    import threading

    os.environ.setdefault("FRIDAY_DRY_RUN", "1")
    os.environ.setdefault("JARVIS_DRY_RUN", "1")
    os.environ.setdefault("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    from fastapi.testclient import TestClient

    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Bench",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    key = _secrets.token_urlsafe(32)
    client = TestClient(create_jarvis_api(api_key=key, panel=panel),
                        raise_server_exceptions=False)
    hdr = {"X-API-Key": key}
    texts = ["jarvis status", "what time is it", "open notepad",
             "status batao"]
    try:
        with client:
            for text in texts:
                assert client.post(
                    "/api/panel/command", headers=hdr,
                    json={"text": text}).status_code == 200
            fds_before = len(os.listdir("/proc/self/fd")) \
                if os.path.isdir("/proc/self/fd") else None
            threads_before = threading.active_count()
            for i in range(120):
                resp = client.post(
                    "/api/panel/command", headers=hdr,
                    json={"text": texts[i % len(texts)]})
                assert resp.status_code == 200
            if fds_before is not None:
                assert len(os.listdir("/proc/self/fd")) \
                    <= fds_before + 4
            assert threading.active_count() \
                <= threads_before + 2
            # Malformed / oversized stay bounded refusals.
            assert client.post(
                "/api/panel/command", headers=hdr,
                json={"text": "a" * 100000}).status_code in (
                    413, 422)
            assert client.post(
                "/api/panel/command", headers={},
                json={"text": "jarvis status"}).status_code == 401
    finally:
        panel.close()


def test_first_action_budgets_unchanged():
    from friday.benchmarks.first_action import (
        COLD_DECISION_BUDGET_MS, DECISION_BUDGETS_MS,
        FIRST_PROGRESS_BUDGET_MS)
    assert FIRST_PROGRESS_BUDGET_MS == 50.0
    assert COLD_DECISION_BUDGET_MS == 1500.0
    assert DECISION_BUDGETS_MS == {
        "open_app": 100.0, "open_folder": 100.0,
        "reminder": 300.0, "memory_recall": 300.0,
        "status_question": 100.0, "safety_gate": 100.0,
        "planner_overhead": 50.0, "planner_pre_model": 50.0,
        "replan_decision": 50.0, "replan_first_click": 100.0,
    }
