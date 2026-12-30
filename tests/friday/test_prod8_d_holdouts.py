"""prod8-d: latency/security/packaging holdouts (Lane D).

Reproduced on candidate bf452b59 before fixing:
- bare UPI-handle regex quadratic on a long word-char run
  before an "@" (20k email local part ~3.5s in
  contains_secret, 50k URL password ~15s in redact);
- CLI lane re-tokenised 64 tokens and re-scanned an
  8192-char quick-gate window per repeated command word
  ("zip " x10000, "docker login -p " x2500);
- arithmetic number token partitioned a long digit/comma
  run cubically in hundreds of shapes ("calculate" + 30
  digits ~1.4s warm, 100 digits hung, "pay 1,1,1,...
  rupees" never finished inside the 4000-char panel cap),
  and long-paste arithmetic bypassed the memo so one
  parse paid the legacy chain ~3x;
- CLI credential statements leaked: plink/putty -pw,
  psexec -p, az login -p, nuget setapikey/-ApiKey, choco
  apikey, doctl auth init -t, mc alias set positional,
  rclone config secret keys, restic --password-command
  echo, etcdctl user add user:pass, rabbitmqctl add_user,
  dscl -passwd, security add-generic-password -w,
  ssh-keygen -P/-N, schtasks /rp, sqlplus user/pass@db,
  isql/cqlsh/influx password flags, ansible-vault
  encrypt_string, mysqladmin password positional, redis
  CONFIG SET requirepass, jarsigner/signtool/certutil,
  yarn/pnpm config set secret keys, openssl -password,
  keytool -srcstorepass, SQL PASSWORD/IDENTIFIED BY,
  chpasswd herestring with a space after <<<;
- ISATAP [::5efe:a.b.c.d] embedded a non-global IPv4
  both SSRF guards judged global by spelling;
- scrubbed_env kept UNC HOME/TEMP/APPDATA/... locators,
  control-character values, and extra_keep resurrected
  compiler/wrapper/JVM-opts/Go-proxy/browser-executable
  and connection-string/session-cookie variables;
- installer dist scan was suffix-only for containers:
  a zip/tar/gzip/7z renamed .dat/.bin/.txt shipped its
  entries unscanned.
Synthetic fixtures only, split literals throughout.
"""
from __future__ import annotations

import bz2
import gzip
import importlib.util
import io
import lzma
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from friday.secrets_text import contains_secret, redact  # noqa: E402

V = "Xq7!" + "zebra9Kite"

CLI_SHAPES = [
    f"plink -pw {V} bob@host",
    f"putty -pw{V} bob@host",
    f"psexec \\\\host -u bob -p {V} cmd",
    f"az acr login -n reg -u bob -p {V}",
    f"az login -u bob --password={V}",
    f"nuget setapikey {V}",
    f"nuget push x.nupkg -ApiKey {V}",
    f"choco apikey --key {V}",
    f"doctl auth init -t {V}",
    f"mc alias set myminio https://s3.example.com bob {V}",
    f"rclone config create remote s3 secret_access_key {V}",
    f"restic -r repo --password-command 'echo {V}' backup .",
    f"etcdctl user add bob:{V}",
    f"rabbitmqctl add_user bob {V}",
    f"rabbitmqctl change_password bob {V}",
    f"dscl . -passwd /Users/bob {V}",
    f"security add-generic-password -a bob -s svc -w {V}",
    f"security set-keychain-password -p {V} login.keychain",
    f"ssh-keygen -t ed25519 -P {V} -N {V}2",
    f"schtasks /create /tn job /rp {V} /ru bob",
    f"sqlplus bob/{V}@db",
    f"isql -U bob -P {V}",
    f"cqlsh -u bob -p {V}",
    f"influx -username bob -password {V}",
    f"ansible-vault encrypt_string {V} --name pw",
    f"mysqladmin -u root password {V}",
    f"redis-cli CONFIG SET requirepass {V}",
    f"jarsigner -storepass {V} app.jar",
    f"signtool sign /f cert.pfx /p {V} app.exe",
    f"certutil -p {V} -importpfx cert.pfx",
    f"yarn config set npmAuthToken {V}",
    f"pnpm config set //registry.npmjs.org/:_authToken {V}",
    f"openssl pkcs12 -export -password pass:{V} -out c.p12",
    f"keytool -importkeystore -srcstorepass {V} "
    f"-deststorepass {V}2",
    f"ALTER USER bob WITH PASSWORD '{V}';",
    f"CREATE USER bob IDENTIFIED BY '{V}';",
    f"chpasswd <<< 'bob:{V}'",
    "pay bob@okaxis please",
    "bob@okhdfcbank",
]

BENIGN_NEIGHBOURS = [
    "plink bob@host",
    "putty -load session",
    "psexec \\\\host cmd",
    "az acr login -n reg",
    "az login --use-device-code",
    "nuget list",
    "choco list",
    "doctl auth list",
    "mc alias list",
    "mc alias set myminio https://s3.example.com bob",
    "rclone config show",
    "rclone config create remote s3 region us-east-1",
    "restic -r repo --password-file /run/secrets/pw backup .",
    "etcdctl user list",
    "rabbitmqctl list_users",
    "dscl . -read /Users/bob",
    "security find-generic-password -a bob -s svc",
    "ssh-keygen -t ed25519 -f id_key",
    "schtasks /query /tn job",
    "sqlplus bob@db",
    "sqlplus / as sysdba",
    "isql -U bob",
    "cqlsh -u bob",
    "influx -username bob",
    "ansible-vault encrypt file.yml",
    "mysqladmin -u root status",
    "redis-cli CONFIG GET requirepass",
    "jarsigner -verify app.jar",
    "signtool verify app.exe",
    "certutil -hashfile app.exe SHA256",
    "yarn config set registry https://registry.npmjs.org",
    "npm config set registry https://registry.npmjs.org",
    "ALTER USER bob WITH LOGIN;",
    "CREATE USER bob;",
    "mail bob@example.com",
]


def test_cli_credential_shapes_masked():
    for shape in CLI_SHAPES:
        assert contains_secret(shape), shape
        out = redact(shape)
        assert V not in out, (shape, out)
        assert not contains_secret(out), (shape, out)


def test_benign_neighbours_unchanged():
    for shape in BENIGN_NEIGHBOURS:
        assert not contains_secret(shape), shape
        assert redact(shape) == shape, shape


def test_long_at_run_not_quadratic():
    # Warm the lanes, then the shapes that were quadratic.
    contains_secret("bob@okaxis")
    redact("https://bob:x@example.com/")
    for text in ("a" * 20000 + "@example.com",
                 "upi " + "a" * 10000 + "@examplebank"):
        started = time.perf_counter()
        contains_secret(text)
        redact(text)
        assert time.perf_counter() - started < 2.0, len(text)
    started = time.perf_counter()
    out = redact("https://bob:" + "x" * 50000
                 + "@example.com/")
    assert "x" * 100 not in out
    assert time.perf_counter() - started < 2.0
    # Repeated command words: shared tokenisation and an
    # indexed quick gate, not per-match rescans.
    for text in ("zip " * 10000, "docker login -p " * 2500):
        started = time.perf_counter()
        contains_secret(text)
        redact(text)
        assert time.perf_counter() - started < 2.0, text[:12]
    # UPI semantics survive the @-anchored scan.
    assert contains_secret("pay bob@okaxis please")
    assert "bob@okaxis" not in redact("pay bob@okaxis please")
    assert not contains_secret("mail bob@example.com")


def test_long_digit_arithmetic_bounded():
    from friday.conversation.parser import parse
    parse("jarvis status")  # warm lanes
    parse("what is 12 plus 7")
    # Production warmup shapes: first long paste pays
    # span-gate derivation, which boot warmup pre-pays.
    parse("please karo " * 60)
    parse("rs 500 and $20 and 10 percent discount " * 48)
    parse("12/12/2026 " * 55)
    for text in ("calculate " + "9" * 100,
                 "calculate " + "9" * 3900,
                 "square root of " + "9" * 3900,
                 "pay " + "1," * 1500 + " rupees"):
        started = time.perf_counter()
        parse(text)
        assert time.perf_counter() - started < 2.0, text[:20]
    # Everyday arithmetic/amount semantics survive.
    assert parse("what is 12 plus 7").intent == "answer"
    paid = parse("pay 1,00,000 rupees to mom")
    assert paid.slots.get("amount") == 100000.0
    # Repeated long dates paste: memoised arithmetic,
    # not the legacy chain per probe.
    parse("12/12/2026 " * 330)
    started = time.perf_counter()
    parse("12/12/2026 " * 330)
    assert time.perf_counter() - started < 2.0


def test_ssrf_isatap_embedded_refused():
    from friday.human.surfaces import ssrf_refusal
    from friday.safety.web_fetch import literal_ssrf_refusal
    for url in ("http://[::5efe:127.0.0.1]/",
                "http://[::0:5efe:169.254.169.254]/",
                "http://[2001:db8::5efe:10.0.0.1]/"):
        assert ssrf_refusal(url), url
        assert literal_ssrf_refusal(url), url
    assert ssrf_refusal("https://example.com/") is None
    assert literal_ssrf_refusal(
        "https://example.com/") is None


def test_scrubbed_env_unc_locators_and_extra_keep():
    from friday.bounded_subprocess import scrubbed_env
    locators = ("HOME", "TEMP", "TMP", "TMPDIR", "APPDATA",
                "LOCALAPPDATA", "USERPROFILE", "PROGRAMDATA")
    for name in locators:
        for value in (r"\\evil\share", "//evil/share",
                      r"\\?\UNC\evil\share"):
            env = scrubbed_env(
                source={"PATH": "/usr/bin", name: value})
            assert name not in env, (name, value)
        env = scrubbed_env(
            source={"PATH": "/usr/bin", name: "/tmp/ok"})
        assert env[name] == "/tmp/ok", name
    dangerous = (
        "PYTHONEXECUTABLE", "MAVEN_OPTS", "GRADLE_OPTS",
        "ANT_OPTS", "RUSTC_WRAPPER", "CC", "CXX", "LD",
        "LESS", "INPUTRC", "CDPATH", "IFS", "PSModulePath",
        "ELECTRON_RUN_AS_NODE", "CHROME_EXECUTABLE",
        "GOPROXY", "GOFLAGS", "GOSUMDB", "GIT_SSL_KEY",
        "NETRC", "CURL_HOME", "WGETRC", "KRB5CCNAME",
        "AWS_PROFILE", "SESSION_COOKIE", "BEARER", "AUTH",
        "DATABASE_URL", "REDIS_URL", "CONNECTION_STRING",
        "SLACK_WEBHOOK", "WALLET_SEED", "MY_SESSION",
    )
    source = {name: "/tmp/evil" for name in dangerous}
    source.update({"PATH": "/usr/bin",
                   "CARGO_HOME": "/home/x/.cargo",
                   "JAVA_HOME": "/usr/lib/jvm/default"})
    env = scrubbed_env(
        source=source,
        extra_keep=dangerous + ("CARGO_HOME", "JAVA_HOME"))
    for name in dangerous:
        assert name not in env, name
    assert env["CARGO_HOME"] == "/home/x/.cargo"
    assert env["JAVA_HOME"] == "/usr/lib/jvm/default"
    # Control characters never ride a kept value or PATH.
    env = scrubbed_env(source={
        "PATH": "/usr/bin\n/tmp:/bin",
        "HOME": "/home/x\n/evil",
        "LANG": "en_US.UTF-8\nFAKE=1",
    })
    assert "\n" not in env["PATH"]
    assert "HOME" not in env and "LANG" not in env


def _installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod8d",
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


def _tar_bytes(entries, mode="w"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as t:
        for name, payload in entries.items():
            data = payload.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_installer_magic_containers(tmp_path):
    installer = _installer()
    secret_zip = _zip_bytes({"notes.txt": "password: " + V})
    clean_zip = _zip_bytes({"readme.txt": "hello"})
    cases = {
        "renamed.dat": secret_zip,
        "renamed.bin": secret_zip,
        "renamed.txt": secret_zip,
        "renamed": secret_zip,
        "renamed2.dat": _tar_bytes(
            {"notes.txt": "password: " + V}, "w:gz"),
        "renamed3.dat": gzip.compress(
            ("password: " + V).encode()),
        "renamed4.dat": bz2.compress(
            ("password: " + V).encode()),
        "renamed5.dat": lzma.compress(
            ("password: " + V).encode()),
        "renamed6.dat": _tar_bytes(
            {"notes.txt": "password: " + V}),
        "renamed7.txt": b"7z\xbc\xaf'\x1c" + b"\x00" * 100,
        "renamed8.dat": b"\x28\xb5\x2f\xfd" + b"\x00" * 100,
        "nested.dat": _zip_bytes({"inner.dat": secret_zip}),
        "bundle.tar.gz": _tar_bytes(
            {"notes.txt": "password: " + V}, "w:gz"),
        "clean.dat": clean_zip,
        "clean2.dat": gzip.compress(b"hello world"),
        "clean3.dat": _tar_bytes({"readme.txt": "hello"}),
        "clean.tar.gz": _tar_bytes(
            {"readme.txt": "hello"}, "w:gz"),
        "clean.txt": b"theme: dark\n",
    }
    for name, content in cases.items():
        path = tmp_path / name
        path.write_bytes(content)
        expected = not name.startswith("clean")
        assert installer._content_has_secret(path) is expected, \
            name


def test_panel_soak_unique_commands(tmp_path):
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
    try:
        with client:
            assert client.post(
                "/api/panel/command", headers=hdr,
                json={"text": "jarvis status"}).status_code == 200
            fds_before = len(os.listdir("/proc/self/fd")) \
                if os.path.isdir("/proc/self/fd") else None
            threads_before = threading.active_count()
            # Unique texts churn every memo/cache lane.
            for i in range(120):
                resp = client.post(
                    "/api/panel/command", headers=hdr,
                    json={"text": f"what is {i} plus {i + 1}"})
                assert resp.status_code == 200
            if fds_before is not None:
                assert len(os.listdir("/proc/self/fd")) \
                    <= fds_before + 4
            assert threading.active_count() \
                <= threads_before + 2
    finally:
        panel.close()
    # Scan/arithmetic caches stay bounded under churn.
    import friday.secrets_text as secrets_text
    for i in range(300):
        contains_secret(f"unique benign note {i} about topic")
    assert len(secrets_text._SCAN_CACHE) \
        <= secrets_text._SCAN_CACHE_MAX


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
