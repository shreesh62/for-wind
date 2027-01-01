"""Prod21 lane D holdouts: adversarial latency/security.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends.  Defects pinned here:

- CLI/env credential grammar next families: password-
  manager/account/register positionals (keepassxc-cli,
  mosquitto_passwd, drush, matrix/prosody/ejabberd
  register, argocd --new-password), secret-store writes
  (firebase functions:secrets:set, circleci store-secret,
  bitrise envman --value, kubeseal/flux --from-literal,
  kafka-configs --add-config, zkCli create, mc alias,
  vultr-cli auth, oci --key-content), env-prefix wrappers
  (flatpak/systemd-run/distrobox/toolbox/direnv/chamber/
  aws-vault/conda/poetry/uv/hatch/tox/consul-template/
  envconsul/vault agent/berglas), build frames the gate
  tuple had drifted from the pattern (ant/sbt -D, cargo
  --config env., esbuild --define:, nomad -var), and
  httpie/xh form fields under an innocuous key.
- Stdin consumers next families: speech/notification/
  dialog/menu sinks (pico2wave/piper, tmux load-buffer,
  dunstify/makoctl/gdbus, xmessage, dialog/whiptail,
  rofi/dmenu/wofi/bemenu/tofi/fuzzel/fzf, terminal-
  notifier/growlnotify, msg/write -- the write consumer
  existed in the pattern with no gate literal, so the
  lane never opened), log pipelines (sentry-cli,
  fluent-bit/vector/logstash/promtail), transforms
  (groff/col/rg/dasel/mlr/pigz) and credential stdin
  (veracrypt --stdin, gpg --import, keyctl padd,
  kwallet-query -w, bw encode, op item create -,
  mongoimport, clickhouse/duckdb stdin inserts, mc
  pipe, b2/kcat/kafka-console-producer/nats pub).
- Assignment/flag identity/health/financial stems
  (ancestry/lineage/genealogy/bloodline, faith/
  denomination/sect/affiliation, handicap/impairment,
  covid/dengue/malaria/typhoid/jaundice/anemia,
  heartbeat/spo2 -- digit-bearing stem judged whole,
  not digit-stripped -- genetic/chromosome/symptom/
  transplant/vaccination/antibody/antigen/hormone/
  testosterone/estrogen/cortisol, networth/assets/
  asset/liabilities/liability/equity/equities/
  creditscore/cibil/collateral/guarantor/
  providentfund/endowment/copay/compensation/royalty/
  honorarium, oci/itin/udyam/fssai, survey/plot/flat/
  vehicle/mac/device number compounds, voiceprint/
  signature/chassis); metadata tails stay clean.
- Redaction latency: repeated new CLI/stdin/stem
  shapes and distinct-key/label pastes stay inside
  the unchanged 2.0s budget.
- Subprocess env: prod21 bare+suffix stems, install/
  project/repo/build/output/artifact/download/upload/
  backup/archive/media/document/desktop dir and
  prefix/root locators, FPATH and CI/service prefix
  families (github/gitlab/teamcity/bitbucket/
  codebuild/vercel/netlify/fly/heroku, POD_NAME)
  survived extra_keep; toolchain homes, GUI locators
  and request ids stay.  A UNC/device COMSPEC or
  SYSTEMROOT no longer names the batch interpreter;
  shebang code-string flags refuse, inert flags ride.
- SSRF: encoded-IP/metadata/localhost/wildcard-DNS
  literals refuse, a mixed or malformed DNS answer
  poisons the whole resolution, redirect downgrade/
  scheme/userinfo/encoded-IP/cross-host-body hops
  refuse, and prod21 identity/health/financial plus
  browser/messaging headers (compact spellings
  included) strip cross-origin while ordinary-word
  neighbours stay.
- Shell launch: reserved device components in any
  position (CON/NUL/AUX/COM1/LPT1/CONIN$/CONOUT$/
  CLOCK$ with any extension), mixed-slash UNC, NT
  device/root-relative spellings, trailing dot/space
  components and unexpanded env/home spellings
  launched a different object than the one spelled;
  prod20 short-ancestor documents, COM10/CONSOLE
  neighbours and known targets stay allowed.
- Installer: prod21 stems/suffixes/dirs and store
  suffix families (.frm/.ibd/.sdf/.pgdump/.rdb/.aof/
  .trace/.jfr) shipped; embedded container/store/
  executable magics (ar/rpm/xar/sqlite/cpio/squashfs/
  WIM/OLE/CRX/disk-image/lzfse/wasm/ELF/Mach-O/CHM/
  dex/Unity/Blender/PSD/parquet/HDF5/NumPy/bplist/
  regf/GGUF/Arrow/MATLAB/tar/ISO/DMG signatures and
  a plausible embedded PE) shipped under media;
  nested gzip-in-gzip and validated-but-truncated/
  corrupt gzip/bz2/xz embedded streams shipped; a
  secret in a wasm custom section or appended past
  the last section, an MZ overlay under .so, and a
  plain zlib stream renamed .dat/.wasm shipped.
  Clean entropy media, clean wasm and clean
  compressed payloads still ship.
- Which/PATH: deep/case/ADS/8.3 hardlink plants and
  symlink chains refuse; empty/dot/relative/tilde/
  UNC PATH entries resolve nothing; a clean tool
  beside the plant still resolves.
"""
import gzip
import bz2
import io
import lzma
import os
import socket
import time
import zlib
import zipfile
from pathlib import Path

import pytest

os.environ["FRIDAY_DRY_RUN"] = "1"

V = "Xq7!" + "zebra9Kite"
SECRET = ("password: " + "Xq7!").encode() + b"zebra9Kite"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text


@pytest.mark.parametrize("form", [
    "keepassxc-cli add db.kdbx feature -p {v}",
    "firebase functions:secrets:set FEATURE {v}",
    "flatpak run --env=FEATURE={v} org.x",
    "systemd-run -E FEATURE={v} printenv",
    "distrobox enter -- FEATURE={v} printenv",
    "toolbox run FEATURE={v} printenv",
    "direnv exec . FEATURE={v} printenv",
    "chamber exec svc -- FEATURE={v} printenv",
    "aws-vault exec prof -- FEATURE={v} printenv",
    "conda run FEATURE={v} printenv",
    "poetry run FEATURE={v} printenv",
    "uv run FEATURE={v} printenv",
    "hatch run FEATURE={v} printenv",
    "ant -DFEATURE={v} build",
    "sbt -DFEATURE={v} run",
    "cargo run --config env.FEATURE='{v}'",
    "esbuild x.js --define:FEATURE='\"{v}\"'",
    "mc alias set local http://h {v} {v}",
    "mosquitto_passwd -b pw user {v}",
    "drush user:password bob {v}",
    "register_new_matrix_user -p {v} -u bob",
    "prosodyctl register bob example.com {v}",
    "ejabberdctl register bob example.com {v}",
    "kafka-configs --alter --entity-name x "
    "--add-config feature={v}",
    "zkCli.sh create /feature {v}",
    "circleci context store-secret org ctx FEATURE {v}",
    "bitrise envman add --key FEATURE --value {v}",
    "argocd account update-password --new-password {v}",
    "kubeseal --raw --from-literal=feature={v}",
    "flux create secret generic x --from-literal=feature={v}",
    "nomad job run -var feature={v} job.hcl",
    "consul-template -template x -once FEATURE={v}",
    "envconsul -secret feature FEATURE={v} printenv",
    "vault agent -config x FEATURE={v}",
    "berglas access x FEATURE={v}",
    "oci setup config --key-content {v}",
    "vultr-cli auth {v}",
    "mc pipe local/b/f <<< {v}",
    "b2 upload-file b - f <<< {v}",
    "kcat -P -t feature <<< {v}",
    "kafka-console-producer --topic feature <<< {v}",
    "nats pub feature <<< {v}",
    "http POST https://h feature={v}",
    "xh POST https://h feature={v}",
    "etcdctl put feature {v}",
    "consul kv put feature {v}",
    "doppler secrets set FEATURE={v}",
    "gh secret set FEATURE --body {v}",
    "heroku config:set FEATURE={v}",
    "kubectl create secret generic x "
    "--from-literal=feature={v}",
    "terraform apply -var feature={v}",
    "docker run -e FEATURE={v} img",
    "make FEATURE={v} all",
    "cmake -DFEATURE={v} .",
    "sshpass -p {v} ssh h",
    "zip -P {v} a.zip f",
    "htpasswd -b .htpasswd user {v}",
    "redis-cli -a {v} ping",
    "rabbitmqctl add_user bob {v}",
])
def test_cli_next_families_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize("text", [
    "vite build --mode production",
    "git config credential.helper 'store --file /tmp/x'",
    "echo hello | fzf",
    "echo hello | rofi -dmenu",
    "tool --faith-type demo",
    "faith_type=demo",
    "cancer_type=demo",
    "bonus_type=demo",
    "signature_type=demo",
    "device_type=demo",
    "pulse_type=demo",
])
def test_cli_next_benign_clean(text):
    assert _clean(text), text


@pytest.mark.parametrize("form", [
    "echo {v} | pico2wave -w o.wav",
    "echo {v} | piper -m m.onnx -f o.wav",
    "echo {v} | tmux load-buffer -",
    "echo {v} | dunstify x",
    "echo {v} | makoctl notify x",
    "echo {v} | gdbus call --session --dest "
    "org.freedesktop.Notifications",
    "echo {v} | xmessage -file -",
    "echo {v} | gxmessage -file -",
    "echo {v} | dialog --msgbox x 10 40",
    "echo {v} | whiptail --msgbox x 10 40",
    "echo {v} | rofi -dmenu",
    "echo {v} | dmenu",
    "echo {v} | wofi --dmenu",
    "echo {v} | bemenu",
    "echo {v} | tofi",
    "echo {v} | fuzzel --dmenu",
    "echo {v} | fzf",
    "echo {v} | terminal-notifier -message x",
    "echo {v} | growlnotify x",
    "echo {v} | msg bob",
    "echo {v} | write bob",
    "echo {v} | sentry-cli send-event",
    "echo {v} | fluent-bit -i stdin",
    "echo {v} | vector",
    "echo {v} | logstash -e 'input{{stdin{{}}}}'",
    "echo {v} | promtail --stdin",
    "echo {v} | groff -Tascii",
    "echo {v} | col -b",
    "echo {v} | rg x",
    "echo {v} | dasel -r json",
    "echo {v} | mlr --icsv cat",
    "echo {v} | pigz",
    "echo {v} | veracrypt --stdin --create c.hc",
    "echo {v} | gpg --import",
    "echo {v} | keyctl padd user feature @u",
    "echo {v} | kwallet-query -w feature kdewallet",
    "echo {v} | bw encode",
    "echo {v} | op item create --title x -",
    "echo {v} | zkCli.sh create /f",
    "echo {v} | mongoimport --db x --collection y",
    "echo {v} | clickhouse-client --query "
    "'insert into t format TSV'",
    "echo {v} | duckdb -c 'copy t from stdin'",
    "printf %s {v} | fzf",
    "cat <<< {v} | rofi -dmenu",
])
def test_stdin_next_consumers_masked(form):
    assert _masked(form.format(v=V)), form


STEMS = [
    "ANCESTRY", "LINEAGE", "GENEALOGY", "BLOODLINE",
    "FAITH", "DENOMINATION", "SECT", "AFFILIATION",
    "HANDICAP", "IMPAIRMENT", "COVID", "DENGUE",
    "MALARIA", "TYPHOID", "JAUNDICE", "ANEMIA",
    "HEARTBEAT", "SPO2", "GENETIC", "CHROMOSOME",
    "SYMPTOM", "TRANSPLANT", "VACCINATION", "ANTIBODY",
    "ANTIGEN", "HORMONE", "TESTOSTERONE", "ESTROGEN",
    "CORTISOL", "NETWORTH", "ASSETS", "ASSET",
    "LIABILITIES", "LIABILITY", "EQUITY", "EQUITIES",
    "ANCESTRIES", "CREDITSCORE", "CIBIL", "COLLATERAL",
    "GUARANTOR", "PROVIDENTFUND", "ENDOWMENT", "COPAY",
    "COMPENSATION", "ROYALTY", "HONORARIUM", "OCI",
    "ITIN", "UDYAM", "FSSAI", "SURVEYNUMBER",
    "PLOTNUMBER", "FLATNUMBER", "VEHICLENUMBER",
    "MACADDRESS", "DEVICEID", "VOICEPRINT",
    "SIGNATURE", "CHASSIS", "NET_WORTH",
    "PROVIDENT_FUND", "CREDIT_SCORE", "SURVEY_NUMBER",
    "VEHICLE_NUMBER", "MAC_ADDRESS", "DEVICE_ID",
    "FOO_ANCESTRY", "FOO_COVID", "FOO_NETWORTH",
]


@pytest.mark.parametrize("key", STEMS)
def test_assignment_next_masked(key):
    assert _masked(key + "=" + V), key


@pytest.mark.parametrize("key", STEMS)
def test_flag_next_masked(key):
    flag = "--" + key.lower().replace("_", "-")
    assert _masked("tool " + flag + " " + V), flag


def test_redact_repeat_next_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for unit, count in (
            ("echo synthetic123 | fzf ", 3000),
            ("echo synthetic123 | rofi -dmenu ", 3000),
            ("echo synthetic123 | write bob ", 3000),
            ("flatpak run --env=FEATURE=synthetic123 "
             "org.x ", 2000),
            ("ant -DFEATURE=synthetic123 build ", 3000),
            ("keepassxc-cli add db feature -p "
             "synthetic123 ", 2000),
            ("tool --ancestry synthetic123 ", 4000),
            ("tool --spo2 synthetic123 ", 4000),
            ("echo hello | fzf ", 3000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit
    for text in (
            " ".join(f"ANCESTRY{i}=value{i}"
                     for i in range(6000)),
            " ".join(f"FEATURE{i}=value{i}"
                     for i in range(8000)),
            " ".join(f"tool --ancestry{i} value{i}"
                     for i in range(4000)),
            " ".join(f"password{i}: value{i}"
                     for i in range(4000))):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0


def test_env_next_families_blocked_toolchain_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = [
        "ANCESTRY", "FAITH", "COVID", "NETWORTH",
        "CIBIL", "DEVICEID", "ASSET", "LIABILITY",
        "FOO_ANCESTRY", "FOO_COVID", "FOO_NETWORTH",
        "FOO_INSTALL_DIR", "FOO_PREFIX", "FOO_ROOT",
        "FOO_BASE_DIR", "FOO_PROJECT_DIR",
        "FOO_REPO_DIR", "FOO_BUILD_DIR",
        "FOO_OUTPUT_DIR", "FOO_ARTIFACT_DIR",
        "FOO_DOWNLOAD_DIR", "FOO_UPLOAD_DIR",
        "FOO_BACKUP_DIR", "FOO_ARCHIVE_DIR",
        "FOO_MEDIA_DIR", "FOO_DOCUMENT_DIR",
        "FOO_DESKTOP_DIR", "FOO_SURVEY_NUMBER",
        "FOO_DEVICE_NUMBER", "FPATH",
        "GITHUB_ACTIONS", "GITLAB_CI",
        "TEAMCITY_VERSION", "BITBUCKET_BUILD_NUMBER",
        "CODEBUILD_BUILD_ID", "VERCEL", "NETLIFY",
        "FLY_APP_NAME", "HEROKU_APP_NAME", "DYNO",
        "POD_NAME",
    ]
    keep = [
        "REQUEST_ID", "CARGO_HOME", "JAVA_HOME",
        "VIRTUAL_ENV", "DISPLAY", "LANG", "TERM",
        "COLORTERM", "NO_COLOR", "CI", "TZ", "SHELL",
        "USER", "LOGNAME", "XAUTHORITY",
        "WAYLAND_DISPLAY",
    ]
    source = {name: "/tmp/x" for name in blocked + keep}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(
        source=source,
        extra_keep=blocked + keep + list(GUI_ENV_KEEP))
    for name in blocked:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name


def test_batch_comspec_unc_and_shebang_code_flags(
        tmp_path):
    from friday.bounded_subprocess import (
        _shebang_interpreter, _spawn_argv)
    # A UNC COMSPEC/SYSTEMROOT must not name the
    # batch interpreter (network-share cmd.exe).
    for env in (
            {"COMSPEC": r"\\server\share\cmd.exe"},
            {"COMSPEC": "//server/share/cmd.exe"},
            {"COMSPEC": r"\/server/share/cmd.exe"},
            {"SYSTEMROOT": r"\\server\share"},
            {"WINDIR": "//server/share"}):
        with pytest.raises(OSError):
            _spawn_argv("x.bat", ["a"], windows=True,
                        env=env)
    argv = _spawn_argv(
        "x.bat", ["a&b"], windows=True,
        env={"COMSPEC": r"C:\Windows\System32\cmd.exe"})
    assert argv[0].endswith("cmd.exe")
    assert argv[1:5] == ["/d", "/v:off", "/s", "/c"]
    for bad in ('a"b', "a%b", "a\nb", "a\\"):
        with pytest.raises(OSError):
            _spawn_argv(
                "x.bat", [bad], windows=True,
                env={"COMSPEC":
                     r"C:\Windows\System32\cmd.exe"})
    # Shebang code-string flags refuse; inert ride.
    for line, ok in (
            ("#!/usr/bin/env -S python3 -c pass", False),
            ("#!/usr/bin/python3 -c pass", False),
            ("#!/bin/sh -c pass", False),
            ("#!/usr/bin/env FOO=bar python3", False),
            ("#!/usr/bin/python3 -u", True),
            ("#!/bin/sh -e", True)):
        script = tmp_path / "tool"
        script.write_text(line + "\n", encoding="utf-8")
        got = _shebang_interpreter(str(script))
        assert (got is not None) is ok, line


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = [
        "X-Ancestry", "X-Lineage", "X-Faith",
        "X-Denomination", "X-Handicap", "X-Covid",
        "X-Dengue", "X-Malaria", "X-Genetic",
        "X-Symptom", "X-Antibody", "X-Hormone",
        "X-Networth", "X-Assets", "X-Asset",
        "X-Liabilities", "X-Liability", "X-Equity",
        "X-Equities", "X-Ancestries", "X-Faiths",
        "X-Cibil", "X-Collateral", "X-Guarantor",
        "X-Copay", "X-Compensation", "X-Royalty",
        "X-Oci", "X-Itin", "X-Fssai", "X-Deviceid",
        "X-Proton", "X-Chrome", "X-Firefox",
        "X-Brave", "X-Opera", "X-Edge", "X-Safari",
        "X-Vivaldi", "X-Arc", "X-Matrix", "X-Element",
        "X-Threema", "X-Wire",
        "XAncestry", "XFaith", "XCovid", "XNetworth",
        "XCibil", "XChrome", "XFirefox", "XMatrix",
    ]
    keep = [
        "X-Request-Id", "X-Faithful", "X-Covidly",
        "X-Assetly", "X-Equitable", "X-Slacken",
        "X-Zoomed", "X-Chromed", "X-Signally",
        "X-Wired", "X-Edged", "X-Arced",
        "Accept", "User-Agent",
    ]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_encoded_dns_and_redirect_hops():
    from friday.safety.web_fetch import (
        FetchError, SSRFRefusal, _redirect_next,
        literal_ssrf_refusal, resolve_validated)
    for url in (
            "http://0x7f000001/", "http://2130706433/",
            "http://017700000001/", "http://127.1/",
            "http://[::ffff:127.0.0.1]/",
            "http://[64:ff9b::a9fe:a9fe]/",
            "http://169.254.169.254/",
            "http://metadata.google.internal/",
            "http://localhost/", "http://x.localhost/",
            "http://127.0.0.1.nip.io/",
            "http://10.0.0.1%09@example.com@127.0.0.1/",
            "http://192.168.1.1./", "http://[fe80::1]/",
            "http://100.64.0.1/", "http://192.0.2.1/"):
        assert literal_ssrf_refusal(url), url
    assert literal_ssrf_refusal(
        "https://8.8.8.8/") is None
    assert literal_ssrf_refusal(
        "https://example.com/") is None

    def infos(*ips):
        return [(socket.AF_INET, socket.SOCK_STREAM,
                 socket.IPPROTO_TCP, "", (ip, 443))
                for ip in ips]

    assert resolve_validated(
        "example.com", 443,
        resolver=lambda *a, **k: infos("8.8.8.8")
    ) == ("8.8.8.8",)
    for answer in (
            infos("8.8.8.8", "10.0.0.1"),
            infos("10.0.0.1", "8.8.8.8"),
            infos("::ffff:127.0.0.1"),
            infos("0x7f000001"), [], None,
            [(socket.AF_INET,)] * 65):
        with pytest.raises(SSRFRefusal):
            resolve_validated(
                "example.com", 443,
                resolver=lambda *a, _ans=answer, **k:
                _ans)
    # Redirect hops: downgrade, scheme, encoded IP
    # and cross-host body all refuse; same-host 302
    # POST drops the body.
    for location in (
            "http://example.com/b", "file:///etc/passwd",
            "gopher://example.com/", "http://0x7f000001/",
            "https://user@example.com@127.0.0.1/"):
        with pytest.raises((FetchError, SSRFRefusal)):
            _redirect_next(
                "https://example.com/a", "GET", None,
                {}, 302, location)
    with pytest.raises(FetchError):
        _redirect_next(
            "https://example.com/a", "POST", b"x",
            {}, 307, "https://other.example/b")
    _url, method, body, _kept = _redirect_next(
        "https://example.com/a", "POST", b"x",
        {"Content-Type": "text/plain"}, 302,
        "https://example.com/b")
    assert (method, body) == ("GET", None)


@pytest.mark.parametrize("target", [
    r"C:\Users\bob\CON.txt",
    r"C:\Users\bob\NUL",
    r"C:\Users\bob\AUX.txt",
    r"C:\Users\bob\COM1.txt",
    r"C:\Users\bob\LPT9.txt",
    r"C:\Users\bob\CON\file.txt",
    r"C:\Users\bob\NUL\file.txt",
    r"C:\Users\bob\CONIN$.txt",
    r"C:\Users\bob\CONOUT$.txt",
    r"C:\Users\bob\CLOCK$.txt",
    r"\/server/share/notes.txt",
    r"/\server/share/notes.txt",
    r"\Device\HarddiskVolume1\notes.txt",
    r"\notes.txt",
    r"C:\Users\bob\notes.\file.txt",
    r"C:\Users\bob\notes \file.txt",
    r"%USERPROFILE%\notes.txt",
    r"%TEMP%\notes.txt",
    "$HOME/notes.txt",
    "~/notes.txt",
    r"\\server\share\notes.txt",
    r"C:\Users\bob\notes.txt:stream",
    r"C:\Users\RUNNER~1\Temp\PASSWO~1.txt",
])
def test_launch_device_unc_env_shapes_refused(target):
    from friday.windows.shell import (
        validate_launch_target)
    with pytest.raises(Exception):
        validate_launch_target(target)


@pytest.mark.parametrize("target", [
    r"C:\Users\bob\notes.txt",
    r"C:\Users\RUNNER~1\Temp\notes.txt",
    r"C:\PROGRA~1\app\readme.txt",
    r"C:\Users\bob\COM10.txt",
    r"C:\Users\bob\CONSOLE.txt",
    r"C:\Users\bob\notes-guide.txt",
    "https://example.com/notes",
])
def test_launch_neighbours_allowed(target):
    from friday.windows.shell import (
        validate_launch_target)
    assert validate_launch_target(target) == target


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod21",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_next_forbidden_names():
    bi = _installer()
    stems = [
        "ancestry", "lineage", "genealogy",
        "bloodline", "faith", "denomination", "sect",
        "affiliation", "handicap", "impairment",
        "covid", "dengue", "malaria", "typhoid",
        "jaundice", "anemia", "heartbeat", "spo2",
        "genetic", "chromosome", "symptom",
        "transplant", "vaccination", "antibody",
        "antigen", "hormone", "testosterone",
        "estrogen", "cortisol", "networth", "assets",
        "asset", "liabilities", "liability", "equity",
        "equities", "creditscore", "cibil",
        "collateral", "guarantor", "providentfund",
        "endowment", "copay", "compensation",
        "royalty", "honorarium", "oci", "itin",
        "udyam", "fssai", "surveynumber",
        "plotnumber", "flatnumber", "vehiclenumber",
        "macaddress", "deviceid", "voiceprint",
        "signature",
    ]
    for stem in stems:
        assert bi._forbidden_shipped(
            (stem + ".txt",)), stem
        assert bi._forbidden_shipped(
            ("a." + stem,)), stem
        assert bi._forbidden_shipped(
            ("." + stem, "foo")), stem
    for suffix in (".frm", ".ibd", ".sdf", ".pgdump",
                   ".rdb", ".aof", ".trace", ".jfr",
                   ".env", ".db", ".sqlite", ".log",
                   ".key", ".pem", ".tfstate"):
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    for name in (".env", ".env.local", "id_rsa",
                 "credentials.json"):
        assert bi._forbidden_shipped((name,)), name
    for name in ("notes.txt", "ancestry-guide.txt",
                 "faith-guide.txt", "data.csv",
                 "media/foo", "readme.md"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_magics_and_nested(
        tmp_path):
    bi = _installer()
    magics = [
        b"!<arch>\n", b"\xed\xab\xee\xdb", b"xar!",
        b"SQLite format 3\x00", b"070701", b"hsqs",
        b"sqsh", b"MSWIM\x00\x00\x00",
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", b"Cr24",
        b"KDMV", b"conectix", b"vhdxfile", b"QFI\xfb",
        b"bvx-", b"\x00asm", b"\x7fELF",
        b"\xfe\xed\xfa\xce", b"\xcf\xfa\xed\xfe",
        b"\xca\xfe\xba\xbe", b"ITSF", b"dex\n",
        b"UnityFS", b"BLENDER", b"8BPS", b"PAR1",
        b"\x89HDF\r\n\x1a\n", b"\x93NUMPY", b"bplist",
        b"regf", b"GGUF", b"ARROW1", b"ustar\x0000",
        b"\x01CD001\x01",
        b"koly\x00\x00\x00\x04\x00\x00\x02\x00",
    ]
    for magic in magics:
        path = tmp_path / "a.jpg"
        path.write_bytes(
            b"\xff\xd8" + magic + b"\x00" * 200
            + b"\xff\xd9")
        assert bi._content_has_secret(path) is True, \
            magic
    # Plausible embedded PE: MZ whose e_lfanew
    # points at a PE signature.
    pe = bytearray(512)
    pe[:2] = b"MZ"
    pe[0x3C:0x40] = (128).to_bytes(4, "little")
    pe[128:132] = b"PE\x00\x00"
    path = tmp_path / "a.jpg"
    path.write_bytes(b"\xff\xd8" + bytes(pe) + b"\xff\xd9")
    assert bi._content_has_secret(path) is True
    # Nested and truncated/corrupt validated streams.
    inner = gzip.compress(SECRET)
    for payload in (
            gzip.compress(inner),
            gzip.compress(SECRET)[:20],
            bz2.compress(SECRET)[:24],
            lzma.compress(SECRET)[:32],
            gzip.compress(b"hello world hello")[:16]):
        path.write_bytes(
            b"\xff\xd8" + payload + b"\xff\xd9")
        assert bi._content_has_secret(path) is True
    # Clean entropy media and clean compressed
    # payloads still ship.
    path.write_bytes(
        b"\xff\xd8" + bytes(
            (i * 167 + 13) % 256 for i in range(65536))
        + b"\xff\xd9")
    assert bi._content_has_secret(path) is False
    path.write_bytes(
        b"\xff\xd8" + gzip.compress(b"hello world")
        + b"\xff\xd9")
    assert bi._content_has_secret(path) is False


def test_installer_wasm_so_and_plain_zlib(tmp_path):
    bi = _installer()
    wasm = b"\x00asm\x01\x00\x00\x00"
    custom = wasm + b"\x00" + bytes(
        [len(SECRET) + 2]) + b"\x01x" + SECRET
    cases = [
        ("clean.wasm", wasm, False),
        ("pad.wasm", wasm + b"\x00" * 64, False),
        ("app.wasm", wasm + SECRET, True),
        ("cust.wasm", custom, True),
        ("custclean.wasm",
         wasm + b"\x00\x05\x01xhi!", False),
        ("zlib.wasm", zlib.compress(SECRET), True),
        ("zlib.dat", zlib.compress(SECRET), True),
        ("zclean.dat", zlib.compress(b"hello world"),
         False),
        ("gz.dat", gzip.compress(SECRET), True),
        ("entropy.dat", bytes(range(256)) * 4, False),
    ]
    for name, data, want in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is want, name
        assert bi._entry_has_secret(
            name, data, 0) is want, name
    # MZ overlay under .so, judged like .dll; the
    # same overlay inside a zip entry too.
    pe = bytearray(512)
    pe[:2] = b"MZ"
    pe[0x3C:0x40] = (128).to_bytes(4, "little")
    pe[128:132] = b"PE\x00\x00"
    # One section past the header, then the overlay.
    pe[132 + 2:132 + 4] = (1).to_bytes(2, "little")
    pe[132 + 20:132 + 22] = (240).to_bytes(2, "little")
    section = 132 + 24 + 240
    pe[section + 16:section + 20] = (16).to_bytes(
        4, "little")
    pe[section + 20:section + 24] = (400).to_bytes(
        4, "little")
    overlay = bytes(pe) + SECRET
    path = tmp_path / "x.so"
    path.write_bytes(overlay)
    assert bi._content_has_secret(path) is True
    assert bi._entry_has_secret(
        "x.so", overlay, 0) is True
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("x.so", overlay)
        zf.writestr(".env", "FEATURE=demo")
    path = tmp_path / "bundle.zip"
    path.write_bytes(buf.getvalue())
    assert bi._content_has_secret(path) is True


def test_which_plant_and_path_entries_refused(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    outside = tmp_path / "outside"
    for directory in (cwd, tools, outside):
        directory.mkdir(parents=True, exist_ok=True)
    clean = tools / "clean"
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    planted = outside / "planted"
    planted.write_text("y", encoding="utf-8")
    planted.chmod(0o755)
    os.link(planted, tools / "realdir")
    os.symlink(outside, cwd / "linkdir")
    # Symlink chain naming the plant from cwd.
    os.symlink(cwd / "linkdir", cwd / "chain")
    monkeypatch.chdir(cwd)
    assert resolve_executable(
        "realdir", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)
    # Empty/dot/relative/tilde/UNC PATH entries
    # resolve nothing, cwd tool included.
    local = cwd / "localtool"
    local.write_text("z", encoding="utf-8")
    local.chmod(0o755)
    for path_value in ("", ".", "tools", "~/tools",
                       "//server/share", r"\\server\share"):
        assert resolve_executable(
            "localtool",
            env={"PATH": path_value}) is None, path_value
    # Which-hit spellings: cwd/relative/ADS/8.3/UNC
    # refuse, clean and case-variant accept.
    assert acceptable_which_hit(
        str(clean), "clean") == str(clean)
    for found in (
            "clean", str(cwd / "clean"),
            str(tools / "clean:stream"),
            str(tools / "CLEAN~1"),
            "//server/share/clean",
            str(tools / "other")):
        assert acceptable_which_hit(
            found, "clean") is None, found
