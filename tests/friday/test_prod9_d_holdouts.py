"""prod9-d: latency/security/packaging holdouts (Lane D).

Reproduced on base fc7d0f02 before fixing:
- whitespace-partition ReDoS in the label lanes:
  "password" + 100 spaces + a too-short value took
  ~0.6s in contains_secret and ~1.5s in redact, 200
  spaces ~6s/~19s (adjacent optional separator/filler
  slots partitioning the run; every label pattern with
  two whitespace slots was quadratic the same way);
- CLI credential grammar leaks for tools/shapes the
  per-tool inventory had never named: oc/cf/expo/
  skopeo/crane/oras/regctl/ibmcloud login -p, generic
  --password/--token/--api-key/--auth flags (helm repo
  add, twine, hatch, clickhouse, etcdctl), pulumi
  config set --secret, az keyvault secret set --value,
  eas secret:create --value, consul kv put under a
  secret-named key, cargo/vault/bw positional logins,
  keyring set, composer config, poetry config,
  bundle config user:value, openssl enc -k, certreq/
  pvk2pfx/osslsigncode/xcrun altool/sqsh/tsql/
  cypher-shell/dotnet nuget -p, echoed PAT piped to
  az devops login;
- SSRF: deprecated 6to4 relay (192.88.99.0/24) and
  Drone Remote ID entity-tag space (2001:30::/28) read
  global; the browser lane read scheme-relative
  //127.0.0.1 and tab-split ht<TAB>tp://127.0.0.1 as
  non-URL app names;
- scrubbed_env extra_keep resurrected bare API_KEY/
  SECRET_KEY/PRIVATE_KEY, *_OPTS/*_FLAGS/*_ARGS option
  variables, compiler/toolchain substitution (RUSTC,
  GOTOOLCHAIN), TLS-disable switches, credential-file
  locators and other runtimes' code search paths;
- which/resolver identity: a cwd shadow spelled
  through the Windows device namespace (\\?\\C:\\Repo,
  \\\\.\\C:\\Repo) or with trailing dot/space components
  compared unequal to cwd;
- installer dist scan: a self-extracting/prefixed zip
  (no PK magic at offset 0), zip archive/entry
  comments, a SQLite DB / ar / cpio / squashfs / WIM /
  ISO container renamed .dat, and .db3/.pcap/.har
  payloads shipped unscanned; a gzipped .env renamed
  .dat was judged by the outer name;
- first-run: a pre-planted .env.lock junction/reparse
  leaf (or folder/FIFO) was opened as the setup lock.
Synthetic fixtures only, split literals throughout.
"""
from __future__ import annotations

import gzip
import importlib.util
import io
import os
import re
import sys
import tarfile
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from friday.secrets_text import contains_secret, redact  # noqa: E402

V = "Xq7!" + "zebra9Kite"

CLI_SHAPES = [
    f"oc login https://api.example.com -u bob -p {V}",
    f"cf login -a api.example.com -u bob -p {V}",
    f"expo login -u bob -p {V}",
    f"skopeo login -p {V} registry.example.com",
    f"crane auth login registry.example.com -u bob -p {V}",
    f"oras login registry.example.com -u bob -p {V}",
    f"regctl registry login registry.example.com -p {V}",
    f"ibmcloud login -u bob -p {V}",
    f"helm repo add repo https://charts.example.com "
    f"--username bob --password {V}",
    f"twine upload --username bob --password {V} dist/*",
    f"hatch publish --user bob --auth {V}",
    f"clickhouse-client --password {V}",
    f"etcdctl --password {V} get x",
    f"sentry-cli --auth-token {V} releases list",
    f"glab auth login --token {V}",
    f"deno publish --token {V}",
    f"uv publish --token {V}",
    f"pulumi config set --secret dbPassword {V}",
    f"az keyvault secret set --vault-name v --name s "
    f"--value {V}",
    f"eas secret:create --name API_KEY --value {V}",
    f"consul kv put config/pass {V}",
    f"cargo login {V}",
    f"vault login {V}",
    f"bw unlock {V}",
    f"bw login bob@example.com {V}",
    f"keyring set service bob {V}",
    f"composer config http-basic.packagist.org bob {V}",
    f"composer config --auth github-oauth.github.com {V}",
    f"poetry config pypi-token.pypi {V}",
    f"bundle config set --global "
    f"rubygems.pkg.github.com bob:{V}",
    f"openssl enc -aes-256-cbc -k {V} -in f -out g",
    f"certreq -p {V} -new req.inf cert.cer",
    f"pvk2pfx -pvk key.pvk -pi {V} -spc cert.cer",
    f"osslsigncode sign -pkcs12 cert.pfx -pass {V} "
    f"-in app.exe -out app2.exe",
    f"xcrun altool --upload-app -u bob@example.com -p {V}",
    f"sqsh -S server -U bob -P {V}",
    f"tsql -H host -U bob -P {V}",
    f"cypher-shell -u neo4j -p {V}",
    f"dotnet nuget add source https://nuget.example.com "
    f"-n s -u bob -p {V}",
    f"echo {V} | az devops login "
    f"--organization https://dev.azure.com/org",
]

BENIGN_NEIGHBOURS = [
    "docker login --password-stdin",
    "restic --password-file /run/secrets/pw backup .",
    "helm repo add repo https://charts.example.com",
    "pulumi config set region us-east-1",
    "pulumi config get dbPassword",
    "cargo login --help",
    "vault login -method=userpass username=bob",
    "bw unlock --passwordenv BW_PASSWORD",
    "keyring get service bob",
    "composer config repositories.packagist false",
    "poetry config virtualenvs.create true",
    "bundle config set --global path vendor/bundle",
    "consul kv get config/pass",
    "consul kv put config/region us-east-1",
    "az keyvault secret show --name s",
    "oc login https://api.example.com",
    "cf login -a api.example.com -u bob",
    "ssh -p 2222 bob@host",
    "the --password flag is required",
    "openssl enc -aes-256-cbc -in f -out g",
    "xcrun simctl list devices",
    "dotnet build -c Release",
    "az devops login --organization https://dev.azure.com/org",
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


def test_whitespace_run_not_partitioned():
    contains_secret("password: x9z")
    redact("password: x9z")
    # The failure shape: label + long whitespace run + a
    # value too short to match.  200 spaces took ~6s /
    # ~19s before possessive whitespace; every label
    # family with two whitespace slots was quadratic.
    for label in ("password", "otp", "pin", "api key",
                  "seed phrase", "cvv", "token", "secret",
                  "locker ka code", "card security number"):
        for sep in (" ", "\t", "\n"):
            text = label + sep * 400 + "x"
            started = time.perf_counter()
            assert not contains_secret(text), label
            redact(text)
            assert time.perf_counter() - started < 2.0, \
                (label, repr(sep))
    # Semantics survive: a real value after the run, a
    # filler word after the run, and the reverse-code
    # frame whose alternatives own their whitespace.
    assert contains_secret("password" + " " * 400 + V)
    assert V not in redact("password" + " " * 400 + V)
    assert V not in redact(
        "password" + " " * 100 + "mera " + V)
    assert contains_secret(
        "482913 is your one-time password")
    assert contains_secret("482913 - your login code")
    assert contains_secret("code 482 910")
    assert not contains_secret(
        "order 482913 is your tracking number")


def test_ssrf_special_use_and_scheme_confusion():
    from friday.human.surfaces import ssrf_refusal
    from friday.safety.web_fetch import (
        literal_ssrf_refusal, resolve_validated,
        SSRFRefusal)
    for url in ("http://192.88.99.1/",
                "http://192.88.99.2/",
                "http://[2001:30::1]/",
                "http://[2001:3f::1]/"):
        assert ssrf_refusal(url), url
        assert literal_ssrf_refusal(url), url
    # Globally-reachable anycast stays a destination.
    for url in ("https://example.com/",
                "https://8.8.8.8/",
                "http://192.31.196.1/",
                "http://[2001:1::1]/"):
        assert ssrf_refusal(url) is None, url
        assert literal_ssrf_refusal(url) is None, url
    # Scheme-relative and tab/control-split spellings are
    # judged as the URL Chrome would navigate to; a plain
    # app name is still not a URL.
    for target in ("//127.0.0.1/", "/\\127.0.0.1/",
                   "ht\ttp://127.0.0.1/",
                   "http://127.0.0.1\t/",
                   "\x01http://10.0.0.1/",
                   "//169.254.169.254/latest"):
        assert ssrf_refusal(target), repr(target)
    assert ssrf_refusal("notepad") is None
    assert ssrf_refusal("//example.com/path") is None
    # A resolver answer in special-use space poisons the
    # whole answer, exactly like a private one.
    def resolver(host, port, proto=None):
        return [(2, 1, 6, "", ("192.88.99.1", port))]
    with pytest.raises(SSRFRefusal):
        resolve_validated("example.com", 443,
                          resolver=resolver)


def test_scrubbed_env_option_and_bare_secret_families():
    from friday.bounded_subprocess import scrubbed_env
    dangerous = (
        "API_KEY", "SECRET_KEY", "PRIVATE_KEY",
        "ACCESS_KEY", "MNEMONIC_PHRASE",
        "RECOVERY_PHRASE", "MAVEN_ARGS", "RUSTFLAGS",
        "RUSTDOCFLAGS", "CFLAGS", "CXXFLAGS", "LDFLAGS",
        "MAKEFLAGS", "CATALINA_OPTS", "JETTY_OPTS",
        "RUSTC", "RUSTDOC", "CARGO_BUILD_RUSTC",
        "GOTOOLCHAIN", "GOWORK", "GOENV",
        "NODE_TLS_REJECT_UNAUTHORIZED",
        "PYTHONHTTPSVERIFY", "PIP_TRUSTED_HOST",
        "UV_CONFIG_FILE", "TF_CLI_CONFIG_FILE",
        "ANSIBLE_VAULT_PASSWORD_FILE",
        "ANSIBLE_PRIVATE_KEY_FILE", "COMPOSER_AUTH",
        "BUNDLE_GEMFILE", "DOCKER_CERT_PATH",
        "AWS_ACCESS_KEY_ID",
        "AWS_WEB_IDENTITY_TOKEN_FILE",
        "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
        "CLASSPATH", "GEM_PATH", "BUNDLE_PATH",
        "LUA_PATH", "LUA_CPATH", "TCLLIBPATH",
        "R_LIBS", "JULIA_DEPOT_PATH", "QT_PLUGIN_PATH",
        "QML2_IMPORT_PATH", "GTK_PATH", "GIO_MODULE_DIR",
        "GST_PLUGIN_PATH", "LIBPATH", "SHLIB_PATH",
        "PERL_MM_OPT", "MODULEBUILDRC",
        "CORECLR_ENABLE_PROFILING",
        "COMPlus_ProfAPI_ProfilerCompatibilitySetting",
        "SLACK_WEBHOOK_URL", "AMQP_URL",
        "CELERY_BROKER_URL", "GIT_CONFIG",
    )
    source = {name: "/tmp/evil" for name in dangerous}
    source.update({"PATH": "/usr/bin",
                   "CARGO_HOME": "/home/x/.cargo",
                   "JAVA_HOME": "/usr/lib/jvm/default",
                   "NODE_PATH": "/usr/lib/node_modules",
                   "FONTCONFIG_PATH": "/etc/fonts"})
    env = scrubbed_env(
        source=source,
        extra_keep=dangerous + (
            "CARGO_HOME", "JAVA_HOME", "NODE_PATH",
            "FONTCONFIG_PATH"))
    for name in dangerous:
        assert name not in env, name
    assert env["CARGO_HOME"] == "/home/x/.cargo"
    assert env["JAVA_HOME"] == "/usr/lib/jvm/default"
    assert env["NODE_PATH"] == "/usr/lib/node_modules"
    assert env["FONTCONFIG_PATH"] == "/etc/fonts"


def _exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho real\n",
                    encoding="utf-8")
    path.chmod(0o755)
    return path


def test_which_device_prefix_and_trailing_dot_shadow(
        tmp_path, monkeypatch):
    from friday import bounded_subprocess as bs
    tools = tmp_path / "Tools"
    repo = tmp_path / "repository"
    _exe(tools / "npm.cmd")
    _exe(repo / "npm.cmd")
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(os, "getcwd", lambda: str(repo))
    # Device-namespace and trailing dot/space spellings
    # of cwd are the cwd shadow, however spelled.
    for found in (
            "\\\\?\\" + str(repo / "npm.cmd"),
            "\\\\.\\" + str(repo / "npm.cmd"),
            str(repo) + "." + "/npm.cmd",
            str(repo) + " /npm.cmd"):
        assert bs.acceptable_which_hit(
            found, "npm") is None, found
    # The same spellings outside cwd canonicalise to the
    # plain on-disk path.
    for found in (
            "\\\\?\\" + str(tools / "npm.cmd"),
            "\\\\.\\" + str(tools / "NPM.CMD")):
        assert bs.acceptable_which_hit(found, "npm") == \
            str(tools / "npm.cmd"), found
    assert bs.resolve_executable(
        "\\\\?\\" + str(tools / "npm.cmd")) == \
        str(tools / "npm.cmd")
    # Identity keys fold the spellings together.
    assert bs._path_key("C:\\Repo.") == \
        bs._path_key("c:\\repo")
    assert bs._path_key("\\\\?\\C:\\Repo") == \
        bs._path_key("C:\\Repo")
    assert bs._path_key("\\\\?\\UNC\\srv\\share") == \
        bs._path_key("\\\\srv\\share")


def _installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod9d",
        ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _zip_bytes(entries, comment=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w",
                         zipfile.ZIP_DEFLATED) as z:
        for name, payload in entries.items():
            z.writestr(name, payload)
        if comment:
            z.comment = comment
    return buf.getvalue()


def test_installer_prefixed_and_magic_containers(tmp_path):
    installer = _installer()
    secret = ("password: " + V).encode()
    secret_zip = _zip_bytes({"notes.txt": secret})
    clean_zip = _zip_bytes({"readme.txt": b"hello"})
    # Gzipped .env under a renamed outer name: the gzip
    # header names the inner file.
    gz_buf = io.BytesIO()
    with gzip.GzipFile(filename=".env", mode="wb",
                       fileobj=gz_buf) as fh:
        fh.write(b"PANEL_KEY=" + V.encode())
    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w",
                      format=tarfile.PAX_FORMAT) as tar:
        info = tarfile.TarInfo("readme.txt")
        info.size = 5
        info.pax_headers = {"comment": secret.decode()}
        tar.addfile(info, io.BytesIO(b"hello"))
    cases = {
        "sfx.dat": b"MZ" + b"\x00" * 500 + secret_zip,
        "prefix.dat": b"#!/bin/sh\nexit 0\n" + secret_zip,
        "crx.dat": b"Cr24\x02\x00\x00\x00" + b"\x00" * 100
        + secret_zip,
        "nested.dat": _zip_bytes(
            {"inner.dat": b"MZ" + b"\x00" * 100
             + secret_zip}),
        "comment.dat": _zip_bytes(
            {"readme.txt": b"hello"}, comment=secret),
        "sqlite.dat": b"SQLite format 3\x00" + secret,
        "ar.dat": b"!<arch>\n" + secret,
        "cpio.dat": b"070701" + b"0" * 100 + secret,
        "squash.dat": b"hsqs" + b"\x00" * 100 + secret,
        "wim.dat": b"MSWIM\x00\x00\x00" + secret,
        "iso.dat": b"\x00" * 32768 + b"\x01CD001\x01"
        + secret,
        "notes.sql": secret,
        "renamed.dat": gz_buf.getvalue(),
        "pax.dat": tar_buf.getvalue(),
        "clean_sfx.dat": b"MZ" + b"\x00" * 500 + clean_zip,
        "clean.dat": clean_zip,
        "clean.txt": b"theme: dark\n",
    }
    for name, content in cases.items():
        path = tmp_path / name
        path.write_bytes(content)
        expected = not name.startswith("clean")
        assert installer._content_has_secret(path) is \
            expected, name
    for name in ("memory.db3", "state.sdb", "app.mdb",
                 "level.ldb", "level.sst", "db.wal",
                 "capture.pcap", "capture.pcapng",
                 "crash.dmp", "session.har"):
        assert installer._forbidden_shipped((name,)), name
    assert not installer._forbidden_shipped(
        ("notes.txt",))


def _first_run():
    spec = importlib.util.spec_from_file_location(
        "first_run_prod9d",
        ROOT / "packaging" / "first_run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_first_run_lock_leaf_reparse_refused(
        tmp_path, monkeypatch):
    fr = _first_run()
    root = tmp_path / "setup"
    root.mkdir()
    (root / ".env").write_text(
        "REMOTE_API_KEY=placeholder\n", encoding="utf-8")
    monkeypatch.setattr(fr, "ROOT", root)
    # Folder wearing the lock name: refused cleanly, no
    # lock byte written through it, .env untouched.
    (root / ".env.lock").mkdir()
    with pytest.raises(OSError) as excinfo:
        fr._set_env_value(
            root / ".env", "REMOTE_API_KEY", "x" * 20)
    assert "refusing" in str(excinfo.value)
    assert "Errno" not in str(excinfo.value)
    assert (root / ".env").read_text(
        encoding="utf-8") == "REMOTE_API_KEY=placeholder\n"
    (root / ".env.lock").rmdir()
    # Reparse leaf simulated through the win32 lstat
    # attribute production reads, as in run51 fix C.
    (root / ".env.lock").write_text("", encoding="utf-8")
    real_lstat = os.lstat
    wanted = {str(root / ".env.lock")}

    def fake(path, *args, **kwargs):
        result = real_lstat(path, *args, **kwargs)
        if str(path) not in wanted:
            return result
        return SimpleNamespace(
            st_mode=result.st_mode, st_ino=result.st_ino,
            st_dev=result.st_dev,
            st_nlink=result.st_nlink,
            st_uid=result.st_uid, st_gid=result.st_gid,
            st_size=result.st_size,
            st_atime=result.st_atime,
            st_mtime=result.st_mtime,
            st_ctime=result.st_ctime,
            st_file_attributes=0x400,
            st_reparse_tag=0xA0000003)

    monkeypatch.setattr(os, "lstat", fake)
    with pytest.raises(OSError) as excinfo:
        fr._set_env_value(
            root / ".env", "REMOTE_API_KEY", "x" * 20)
    assert "refusing" in str(excinfo.value)
    monkeypatch.setattr(os, "lstat", real_lstat)
    # A regular existing lock file is the settled state.
    fr._set_env_value(root / ".env", "REMOTE_API_KEY",
                      "x" * 20)
    assert "REMOTE_API_KEY=" + "x" * 20 in (
        root / ".env").read_text(encoding="utf-8")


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
        "planner_overhead": 50.0,
        "planner_pre_model": 50.0,
        "replan_decision": 50.0,
        "replan_first_click": 100.0,
    }
