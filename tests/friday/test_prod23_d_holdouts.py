"""Prod23 lane D holdouts: adversarial security/packaging.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends.  Defects pinned here:

- CLI/env credential grammar next families: dotenv/
  op/sops/teller/watchexec/nodemon/pm2/foreman/honcho/
  overmind/mirrord/finch/crun/runc/systemd-nspawn/
  proxychains/torsocks/valgrind/strace/perf/wsl/
  xvfb-run/mosh/screen wrappers, ko/bazelisk/pants/
  xmake/qmake/go-ldflags/zig/javac/swift/stack build
  frames (plus the cargo/systemd-run gate literals
  that never opened their patterns), ansible/cap/
  aws-lambda/doctl/linode/hcloud/openstack/
  clickhouse/trino/spark-sql/influx/arangosh/
  rabbitmqctl/nats/passage/keeper/dcli/pass-cli/
  transcrypt/htdigest/wmiexec/xfreerdp/rdesktop/
  poetry-publish/dotnet-nuget/composer positionals,
  http/xh/aria2c/axel header frames and interpreter
  code-string frames (julia/Rscript/php/ruby/perl/
  node/deno/bun/python/osascript/gdb/lldb).
- Stdin consumers next families: notification/
  clipboard (makoctl/hyprctl/wslclip), doc/render/
  pager (asciidoctor/rst2html/markdown/cmark/glow/
  mdcat/rich/highlight/pygmentize/delta/difft/tig/
  lazygit/gitui/htop/btop/glances), exfil/queue
  (http/xh/kafkacat/kcat/scp/rsync/rclone/az-blob),
  sign/hash/ocr/media (signify/cksum/zbarimg/
  tesseract/ffmpeg/sox/lame/convert/magick/gs).
- Assignment/flag identity/health/financial stems
  (adoption/surrogacy/infertility/miscarriage/
  stillbirth/lactation/breastfeeding/puberty/
  ovulation/contraception/sexualhealth/
  sexualorientation/genderidentity/ethnicorigin/
  racialorigin/nationalorigin/placeofbirth/
  countryofbirth/religionstatus/
  politicalaffiliation/unionmembership/
  voterregistration/postcode/geolocation/
  guardianship/custody/alimony/childsupport/
  criminalhistory/conviction/probation/parole/
  litigation/lawsuit/immigrationstatus/deportation/
  workpermit/residencepermit/livingwill/
  powerofattorney/organdonor, hivstatus/
  immunisation/contacttracing/anaesthesia/
  anesthesia/rehabilitation/ptsd/eatingdisorder/
  medicalhistory/familyhistory/bloodsugar/hba1c/
  lipidprofile/ferritin/haemoglobin/plateletcount/
  kidneyfunction/liverfunction/bonedensity/
  sleepduration/stepcount/bloodoxygen/
  bodytemperature/painscore/substanceuse/
  smokingstatus/alcoholuse, insolvency/eviction/
  amountdue/outstandingbalance/loanbalance/
  mortgagebalance/interestrate/salaryslip/grosspay/
  netpay/householdincome/annualincome/monthlyincome/
  propertyvalue/sumassured/claimamount/shareholding/
  cryptobalance/walletbalance/seedphrase); metadata
  tails stay clean.
- Subprocess env: prod23 bare+suffix stems, CI_/
  SYSTEM_/JENKINS_/HUDSON_/AZURE_/GCLOUD_/AWS_
  prefix families and Azure/Jenkins/history/pager
  exact names survived extra_keep; CI itself,
  request/build ids and toolchain homes stay.  A
  batch spelling with trailing separator or
  invisible/bidi characters no longer bypasses
  cmd.exe quoting.
- SSRF: compute-metadata refuses; prod23 identity/
  health/financial plus messaging/social headers
  (compact spellings included) strip cross-origin
  while ordinary-word neighbours stay.
- Shell launch: %ProgramFiles(x86)%/%1/$(...)
  expansion spellings, invisible/bidi characters
  and a trailing separator after a file launched a
  different object than the one spelled; a final
  symlink or ancestor junction to a private/auth/
  kube/docker/aws/session secret store refuses
  while a linked folder to an ordinary document,
  a folder trailing slash and known targets stay.
- Installer: prod23 stems/suffixes/names shipped;
  embedded KeePass/1Password/keychain/OpenSSH/
  PuTTY/pickle/Feather/minidump/crash-dump/NTFS/
  exFAT/FAT magics shipped under media and renamed;
  a .wasm payload with no module header shipped;
  archive entries with encoded traversal/..;/%VAR%/
  bidi names, directory traversal entries and
  tar/zip fifo/device entries shipped; a clean
  bz2/xz single-file payload was failed closed by
  a stream-construction TypeError while its secret
  twin was never judged; a secret string constant
  in a PE/ELF section, .pyc/.class, code assignment
  or binary blob shipped under the bare-key scan;
  dist inventory shipped empty forbidden dirs,
  NFC/NFD twins and a large binary/code payload
  stating a secret.  Clean entropy media, clean
  wasm, clean compressed payloads, label tables
  and format strings still ship.
"""
import bz2
import io
import lzma
import os
import struct
import tarfile
import time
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
    "dotenv -e .env -- FEATURE={v} printenv",
    "dotenvx run -- FEATURE={v} printenv",
    "op run -- FEATURE={v} printenv",
    "sops exec-env f.yaml 'FEATURE={v} printenv'",
    "teller run -- FEATURE={v} printenv",
    "watchexec FEATURE={v} printenv",
    "nodemon --exec 'FEATURE={v} printenv'",
    "pm2 start app -- FEATURE={v}",
    "foreman run FEATURE={v} printenv",
    "honcho run FEATURE={v} printenv",
    "overmind run FEATURE={v} printenv",
    "mirrord exec -- FEATURE={v} printenv",
    "finch run -e FEATURE={v} img printenv",
    "crun exec ctr FEATURE={v} printenv",
    "runc exec ctr FEATURE={v} printenv",
    "systemd-nspawn --setenv=FEATURE={v} printenv",
    "systemd-run --user -E FEATURE={v} printenv",
    "proxychains4 FEATURE={v} printenv",
    "torsocks FEATURE={v} printenv",
    "valgrind FEATURE={v} printenv",
    "strace -f FEATURE={v} printenv",
    "perf record FEATURE={v} printenv",
    "wsl FEATURE={v} printenv",
    "wsl.exe -e FEATURE={v} printenv",
    "xvfb-run FEATURE={v} printenv",
    "mosh host -- FEATURE={v} printenv",
    "screen -dm FEATURE={v} printenv",
    "ko build --build-arg FEATURE={v} ./cmd",
    "bazelisk build --action_env=FEATURE={v} //x",
    "pants --env=FEATURE={v} run x",
    "xmake f --feature={v}",
    "qmake FEATURE={v} app.pro",
    "go run -ldflags '-X main.feature={v}' .",
    "cargo build --config 'env.FEATURE=\"{v}\"'",
    "zig build -Dfeature={v}",
    "javac -Afeature={v} Main.java",
    "swift build -Xswiftc -DFEATURE={v}",
    "stack build --ghc-options=-DFEATURE={v}",
    "ansible all -e feature={v} -m ping",
    "cap feature={v} deploy",
    "aws lambda update-function-configuration "
    "--environment Variables={{FEATURE={v}}}",
    "doctl apps update x --spec FEATURE={v}",
    "linode-cli linodes create --root_pass {v}",
    "hcloud server create --name x --user-data {v}",
    "openstack server create --user-data {v} x",
    "clickhouse-client --param_feature={v} -q x",
    "trino --execute \"set session feature='{v}'\"",
    "spark-sql --conf spark.feature={v}",
    "influx -execute \"insert feature value={v}\"",
    "arangosh --javascript.execute \"feature='{v}'\"",
    "rabbitmqctl set_parameter x feature {v}",
    "nats kv put bucket feature {v}",
    "kafka-configs --alter --entity-name x "
    "--add-config feature={v}",
    "passage insert feature {v}",
    "keeper shell feature {v}",
    "dcli password add feature {v}",
    "pass-cli item create --title x {v}",
    "transcrypt -p {v}",
    "htdigest -b file realm bob {v}",
    "wmiexec bob:{v}@host",
    "xfreerdp /v:host /u:bob /p:{v}",
    "rdesktop -u bob -p {v} host",
    "poetry publish -p {v}",
    "dotnet nuget push x.nupkg -k {v}",
    "composer config github-oauth.github.com {v}",
    "http POST https://h X-Feature:{v}",
    "xh POST https://h X-Feature:{v}",
    "aria2c --header='X-Feature: {v}' https://h/f",
    "axel -H 'X-Feature: {v}' https://h/f",
    "julia -e 'feature=\"{v}\"'",
    "Rscript -e 'feature=\"{v}\"'",
    "php -r 'feature=\"{v}\";'",
    "ruby -e 'feature=\"{v}\"'",
    "perl -e 'feature=\"{v}\"'",
    "node -e 'feature=\"{v}\"'",
    "deno eval 'feature=\"{v}\"'",
    "bun -e 'feature=\"{v}\"'",
    "python3 -c 'feature=\"{v}\"'",
    "osascript -e 'set feature to \"{v}\"'",
    "gdb -ex 'set environment FEATURE {v}' prog",
    "lldb -O 'settings set target.env-vars "
    "FEATURE={v}' prog",
])
def test_cli_next_families_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize("text", [
    "vite build --mode production",
    "echo hello | cat",
    "echo hello | rich -",
    "python3 -c 'print(1)'",
    "python3 -c 'feature=\"enabled\"'",
    "dotenv run -- FEATURE=enabled printenv",
    "tool --adoption-type demo",
    "adoption_type=demo",
    "tool --custody-type demo",
    "custody_type=demo",
    "tool --seedphrase-type demo",
    "seedphrase_type=demo",
])
def test_cli_next_benign_clean(text):
    assert _clean(text), text


@pytest.mark.parametrize("form", [
    "echo {v} | makoctl -",
    "echo {v} | hyprctl notify -",
    "echo {v} | wslclip",
    "echo {v} | asciidoctor -",
    "echo {v} | rst2html -",
    "echo {v} | markdown",
    "echo {v} | cmark",
    "echo {v} | glow -",
    "echo {v} | mdcat",
    "echo {v} | rich -",
    "echo {v} | highlight -O ansi",
    "echo {v} | pygmentize -l text",
    "echo {v} | source-highlight",
    "echo {v} | delta",
    "echo {v} | difft",
    "echo {v} | tig",
    "echo {v} | lazygit",
    "echo {v} | gitui",
    "echo {v} | htop",
    "echo {v} | btop",
    "echo {v} | glances",
    "echo {v} | http POST https://h",
    "echo {v} | kafkacat -P -b host -t feature",
    "echo {v} | kcat -P -b host -t feature",
    "echo {v} | signify -S -s key",
    "echo {v} | scp - bob@host:file",
    "echo {v} | rsync - bob@host:file",
    "echo {v} | rclone copy - remote:file",
    "echo {v} | az storage blob upload -f - -c c "
    "-n file",
    "echo {v} | cksum",
    "echo {v} | zbarimg -",
    "echo {v} | tesseract stdin stdout",
    "echo {v} | ffmpeg -i - out.mp3",
    "echo {v} | sox - out.wav",
    "echo {v} | lame - out.mp3",
    "echo {v} | convert - out.png",
    "echo {v} | magick - out.png",
    "echo {v} | gs -sOutputFile=out.pdf -",
    "printf %s {v} | rich -",
    "cat <<< {v} | glow -",
])
def test_stdin_next_consumers_masked(form):
    assert _masked(form.format(v=V)), form


STEMS = [
    "ADOPTION", "SURROGACY", "INFERTILITY",
    "MISCARRIAGE", "STILLBIRTH", "LACTATION",
    "BREASTFEEDING", "PUBERTY", "OVULATION",
    "CONTRACEPTION", "SEXUALHEALTH",
    "SEXUALORIENTATION", "GENDERIDENTITY",
    "ETHNICORIGIN", "RACIALORIGIN",
    "NATIONALORIGIN", "PLACEOFBIRTH",
    "COUNTRYOFBIRTH", "RELIGIONSTATUS",
    "POLITICALAFFILIATION", "UNIONMEMBERSHIP",
    "VOTERREGISTRATION", "POSTCODE", "GEOLOCATION",
    "GUARDIANSHIP", "CUSTODY", "ALIMONY",
    "CHILDSUPPORT", "CRIMINALHISTORY", "CONVICTION",
    "PROBATION", "PAROLE", "LITIGATION", "LAWSUIT",
    "IMMIGRATIONSTATUS", "DEPORTATION", "WORKPERMIT",
    "RESIDENCEPERMIT", "LIVINGWILL",
    "POWEROFATTORNEY", "ORGANDONOR", "HIVSTATUS",
    "IMMUNISATION", "CONTACTTRACING", "ANAESTHESIA",
    "ANESTHESIA", "REHABILITATION", "PTSD",
    "EATINGDISORDER", "MEDICALHISTORY",
    "FAMILYHISTORY", "BLOODSUGAR", "HBA1C",
    "LIPIDPROFILE", "FERRITIN", "HAEMOGLOBIN",
    "PLATELETCOUNT", "KIDNEYFUNCTION",
    "LIVERFUNCTION", "BONEDENSITY", "SLEEPDURATION",
    "STEPCOUNT", "BLOODOXYGEN", "BODYTEMPERATURE",
    "PAINSCORE", "SUBSTANCEUSE", "SMOKINGSTATUS",
    "ALCOHOLUSE", "INSOLVENCY", "EVICTION",
    "AMOUNTDUE", "OUTSTANDINGBALANCE", "LOANBALANCE",
    "MORTGAGEBALANCE", "INTERESTRATE", "SALARYSLIP",
    "GROSSPAY", "NETPAY", "HOUSEHOLDINCOME",
    "ANNUALINCOME", "MONTHLYINCOME", "PROPERTYVALUE",
    "SUMASSURED", "CLAIMAMOUNT", "SHAREHOLDING",
    "CRYPTOBALANCE", "WALLETBALANCE", "SEEDPHRASE",
    "FOO_ADOPTION", "FOO_CUSTODY", "FOO_SEEDPHRASE",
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
            ("echo synthetic123 | rich - ", 3000),
            ("echo synthetic123 | glow - ", 3000),
            ("dotenv run -- FEATURE=synthetic123 "
             "printenv ", 2000),
            ("ko build --build-arg FEATURE=synthetic123 ",
             3000),
            ("python3 -c 'feature=\"synthetic123\"' ",
             2000),
            ("tool --adoption synthetic123 ", 4000),
            ("tool --custody synthetic123 ", 4000),
            ("echo hello | rich - ", 3000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit
    for text in (
            " ".join(f"ADOPTION{i}=value{i}"
                     for i in range(6000)),
            " ".join(f"FEATURE{i}=value{i}"
                     for i in range(8000)),
            " ".join(f"tool --adoption{i} value{i}"
                     for i in range(4000))):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0


def test_env_next_families_blocked_toolchain_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = [
        "ADOPTION", "CUSTODY", "ALIMONY", "SEEDPHRASE",
        "GEOLOCATION", "POSTCODE", "PTSD", "HBA1C",
        "AMOUNTDUE", "HOUSEHOLDINCOME", "FOO_ADOPTION",
        "FOO_CUSTODY", "FOO_SEEDPHRASE",
        "CI_COMMIT_SHA", "CI_PIPELINE_ID",
        "CI_JOB_ID", "SYSTEM_COLLECTIONURI",
        "SYSTEM_TEAMFOUNDATIONCOLLECTIONURI",
        "BUILD_SOURCESDIRECTORY",
        "BUILD_ARTIFACTSTAGINGDIRECTORY", "TF_BUILD",
        "JENKINS_HOME", "JENKINS_URL", "HUDSON_HOME",
        "AZURE_SUBSCRIPTION_ID", "GCLOUD_PROJECT",
        "GOOGLE_CLOUD_PROJECT", "AWS_PROFILE",
        "AWS_REGION", "MORE", "PSQL_HISTORY",
        "HISTSIZE", "HISTFILESIZE", "HISTCONTROL",
        "HISTIGNORE", "HISTTIMEFORMAT",
    ]
    keep = [
        "REQUEST_ID", "BUILD_ID", "CI", "CARGO_HOME",
        "JAVA_HOME", "VIRTUAL_ENV", "DISPLAY", "LANG",
        "TERM", "TZ", "SHELL", "USER", "LOGNAME",
        "XAUTHORITY", "WAYLAND_DISPLAY",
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


def test_batch_separator_and_invisible_spellings():
    from friday.bounded_subprocess import _spawn_argv
    for program in (
            "x.bat/", "x.bat\\", "x.cmd//",
            "x.bat\u200b", "x.bat\u202e",
            "x.cmd\ufeff", "x.bat\u00ad"):
        with pytest.raises(OSError):
            _spawn_argv(
                program, ["a&b"], windows=True,
                env={"COMSPEC":
                     r"C:\Windows\System32\cmd.exe"})
    argv = _spawn_argv(
        "x.bat", ["a&b"], windows=True,
        env={"COMSPEC": r"C:\Windows\System32\cmd.exe"})
    assert argv[0].endswith("cmd.exe")
    assert argv[1:5] == ["/d", "/v:off", "/s", "/c"]
    assert _spawn_argv(
        "tool.exe", ["a"], windows=True) == [
            "tool.exe", "a"]


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = [
        "X-Adoption", "X-Custody", "X-Alimony",
        "X-Seedphrase", "X-Geolocation", "X-Postcode",
        "X-Ptsd", "X-Hba1c", "X-Amountdue",
        "X-Householdincome", "X-Medicalhistory",
        "X-Sexualorientation", "X-Genderidentity",
        "X-Signal", "X-Whatsapp", "X-Telegram",
        "X-Discord", "X-Slack", "X-Messenger",
        "X-Imessage", "X-Facetime", "X-Zoom",
        "X-Teams", "X-Webex", "X-Mastodon",
        "X-Bluesky", "X-Threads", "X-Keybase",
        "XAdoption", "XCustody", "XSeedphrase",
        "XSignal", "XWhatsapp", "XTelegram",
    ]
    keep = [
        "X-Request-Id", "X-Adoptionly", "X-Custodyly",
        "X-Signalled", "X-Zoomly", "Accept",
        "User-Agent",
    ]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_compute_metadata_host():
    from friday.safety.web_fetch import (
        literal_ssrf_refusal)
    for url in (
            "http://compute-metadata/",
            "http://compute-metadata./",
            "http://compute-metadata.internal/"):
        assert literal_ssrf_refusal(url), url
    assert literal_ssrf_refusal(
        "https://8.8.8.8/") is None
    assert literal_ssrf_refusal(
        "https://example.com/") is None


@pytest.mark.parametrize("target", [
    r"%ProgramFiles(x86)%\app\notes.txt",
    r"C:\%ProgramFiles(x86)%\notes.txt",
    r"%CommonProgramFiles(x86)%\notes.txt",
    r"%1\notes.txt",
    r"C:\Users\bob\$(calc).txt",
    r"C:\Users\bob\$(calc)\notes.txt",
    "C:\\Users\\bob\\notes\u202e.txt",
    "C:\\Users\\bob\\notes\u2066.txt",
    "C:\\Users\\bob\\notes\u200b.txt",
    "C:\\Users\\bob\\notes\ufeff.txt",
    r"C:\Users\bob\notes.txt/",
    r"C:\Users\bob\notes.txt\\",
])
def test_launch_next_shapes_refused(target):
    from friday.windows.shell import (
        validate_launch_target)
    with pytest.raises(Exception):
        validate_launch_target(target)


@pytest.mark.parametrize("target", [
    r"C:\Users\bob\notes.txt",
    r"C:\Users\bob\Documents/",
    r"C:\Users\bob\100%notes.txt",
    r"C:\Users\bob\50% off.txt",
    r"C:\Users\bob\notes (1).txt",
    "https://example.com/notes",
])
def test_launch_next_neighbours_allowed(target):
    from friday.windows.shell import (
        validate_launch_target)
    assert validate_launch_target(target) == target


def test_launch_linked_store_refused(
        tmp_path, monkeypatch):
    from friday.windows.shell import (
        validate_launch_target)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.txt").write_text(
        "x", encoding="utf-8")
    os.symlink(outside, tmp_path / "linkdir")
    monkeypatch.chdir(tmp_path)
    # Linked folder to an ordinary document stays.
    assert validate_launch_target(
        "linkdir/notes.txt") == "linkdir/notes.txt"
    for dirname in ("private", "auth", "kube",
                    "docker", "aws", "session",
                    "cookies", "env"):
        store = tmp_path / ("store_" + dirname)
        store.mkdir()
        (store / "notes.txt").write_text(
            "x", encoding="utf-8")
        os.symlink(store, tmp_path / ("link_" + dirname))
        with pytest.raises(Exception):
            validate_launch_target(
                f"link_{dirname}/notes.txt")
    # Final symlink to a secret document refuses;
    # to an ordinary document stays.
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "credentials.txt").write_text(
        "y", encoding="utf-8")
    os.symlink(vault / "credentials.txt",
               tmp_path / "notes.txt")
    with pytest.raises(Exception):
        validate_launch_target("notes.txt")
    os.symlink(outside / "notes.txt",
               tmp_path / "memo.txt")
    assert validate_launch_target("memo.txt") == \
        "memo.txt"


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod23",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_next_forbidden_names():
    bi = _installer()
    stems = [key.lower() for key in STEMS
             if not key.startswith("FOO_")]
    for stem in stems:
        assert bi._forbidden_shipped(
            (stem + ".txt",)), stem
        assert bi._forbidden_shipped(
            ("a." + stem,)), stem
        assert bi._forbidden_shipped(
            ("." + stem, "foo")), stem
    for suffix in (".bitwarden", ".keepass",
                   ".wireguard", ".prof", ".pprof",
                   ".mem", ".envrc"):
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    for name in ("dockerconfig.json", "env.local",
                 "core", "dump.sql", "backup.sql",
                 "database.sql"):
        assert bi._forbidden_shipped((name,)), name
    for name in ("notes.txt", "adoption-guide.txt",
                 "custody-guide.txt", "schema.sql",
                 "data.csv", "readme.md",
                 "console.txt", "contact.txt"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [
        b"\x03\xd9\xa2\x9a\x67\xfb\x4b\xb5",
        b"OPDATA01", b"kycl\x00\x01\x00\x00",
        b"openssh-key-v1\x00",
        b"PuTTY-User-Key-File-2: ssh-rsa",
        b"\x80\x04\x95\x0e\x00\x00\x00",
        b"\x80\x05\x95\x0e\x00\x00\x00",
        b"FEA1", b"MDMP\x93\xa7", b"PAGEDUMP",
        b"\xeb\x52\x90NTFS    ",
        b"\xeb\x76\x90EXFAT   ",
        b"\xeb\x3c\x90MSDOS5.0",
    ]
    for magic in magics:
        path = tmp_path / "a.jpg"
        path.write_bytes(
            b"\xff\xd8" + magic + b"\x00" * 200
            + b"\xff\xd9")
        assert bi._content_has_secret(path) is True, \
            magic
        path = tmp_path / "a.dat"
        path.write_bytes(magic + b"\x00" * 200)
        assert bi._content_has_secret(path) is True, \
            magic
        assert bi._entry_has_secret(
            "a.dat", magic + b"\x00" * 200, 0) is True, \
            magic
    # Clean entropy media still ships.
    path = tmp_path / "a.jpg"
    path.write_bytes(
        b"\xff\xd8" + bytes(
            (i * 167 + 13) % 256 for i in range(65536))
        + b"\xff\xd9")
    assert bi._content_has_secret(path) is False


def test_installer_wasm_invalid_header(tmp_path):
    bi = _installer()
    wasm = b"\x00asm\x01\x00\x00\x00"
    for name, data, want in (
            ("clean.wasm", wasm, False),
            ("text.wasm", b"hello world", True),
            ("trunc.wasm", b"\x00as", True),
            ("empty.wasm", b"", True)):
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is want, \
            name
        assert bi._entry_has_secret(
            name, data, 0) is want, name


def test_installer_archive_entry_next_shapes(tmp_path):
    bi = _installer()
    for entry in ("../", "x/%2e%2e/y.txt",
                  "x/..;/y.txt", "%TEMP%/x.txt",
                  "notes.txt\u202e.exe",
                  "notes\u200b.txt", "adoption.txt"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(entry, "hello")
        path = tmp_path / "bundle.zip"
        path.write_bytes(buf.getvalue())
        assert bi._content_has_secret(path) is True, \
            entry
    # Tar/zip special-file entries fail closed.
    for typ in (tarfile.FIFOTYPE, tarfile.CHRTYPE,
                tarfile.BLKTYPE):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            info = tarfile.TarInfo("link.txt")
            info.type = typ
            info.devmajor = 1
            info.devminor = 3
            tf.addfile(info)
        path = tmp_path / "bundle.tar"
        path.write_bytes(buf.getvalue())
        assert bi._content_has_secret(path) is True, typ
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        info = tarfile.TarInfo("../")
        info.type = tarfile.DIRTYPE
        tf.addfile(info)
    path = tmp_path / "bundle.tar"
    path.write_bytes(buf.getvalue())
    assert bi._content_has_secret(path) is True
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("notes.txt", "hello")
        zf.writestr("dir/readme.md", "hello")
    path = tmp_path / "bundle.zip"
    path.write_bytes(buf.getvalue())
    assert bi._content_has_secret(path) is False


def test_installer_single_file_bz2_xz_judged(tmp_path):
    bi = _installer()
    for name, clean, secret in (
            ("a.dat", bz2.compress(b"hello world"),
             bz2.compress(SECRET)),
            ("a.dat", lzma.compress(b"hello world"),
             lzma.compress(SECRET)),
            ("a.bz2", bz2.compress(b"hello world"),
             bz2.compress(SECRET)),
            ("a.xz", lzma.compress(b"hello world"),
             lzma.compress(SECRET))):
        path = tmp_path / name
        path.write_bytes(clean)
        assert bi._content_has_secret(path) is False, \
            name
        assert bi._entry_has_secret(
            name, clean, 0) is False, name
        path.write_bytes(secret)
        assert bi._content_has_secret(path) is True, \
            name
        assert bi._entry_has_secret(
            name, secret, 0) is True, name


def _pe(section_payload=b"", overlay=b"", cert=b""):
    body = bytearray(0x400)
    body[0:2] = b"MZ"
    struct.pack_into("<I", body, 0x3C, 0x80)
    body[0x80:0x84] = b"PE\x00\x00"
    struct.pack_into("<H", body, 0x86, 1)
    struct.pack_into("<H", body, 0x94, 240)
    opt = 0x98
    struct.pack_into("<H", body, opt, 0x20B)
    struct.pack_into("<I", body, opt + 108, 16)
    sec = opt + 240
    body[sec:sec + 8] = b".rdata\x00\x00"
    struct.pack_into("<I", body, sec + 8, 0x200)
    struct.pack_into("<I", body, sec + 12, 0x1000)
    struct.pack_into("<I", body, sec + 16, 0x200)
    struct.pack_into("<I", body, sec + 20, 0x200)
    if section_payload:
        body[0x200:0x200 + len(section_payload)] = \
            section_payload
    out = bytes(body) + overlay
    if cert:
        cert_at = len(out)
        out += cert
        head = bytearray(out[:768])
        entry = opt + 112 + 32
        struct.pack_into("<I", head, entry, cert_at)
        struct.pack_into("<I", head, entry + 4,
                         len(cert))
        out = bytes(head) + out[768:]
    return out


def test_installer_secret_string_constants(tmp_path):
    bi = _installer()
    cases = [
        ("section.dll", _pe(SECRET), True),
        ("label.dll",
         _pe(b"password field required\x00"
             b"password: %s\x00"
             b"Authorization: Bearer %s\x00"), False),
        ("signed.dll",
         _pe(b"", cert=b"\x00" * 64 + SECRET), False),
        ("mod.pyc",
         b"\x61\x0d\x0d\x0a" + b"\x00" * 100 + SECRET,
         True),
        ("Main.class",
         b"\xca\xfe\xba\xbe" + b"\x00" * 100 + SECRET,
         True),
        ("app.py", f'password = "{V}"\n'.encode(), True),
        ("app.py",
         b'labels = {"password": "Password"}\n', False),
        ("app.js", f'const token = "{V}";\n'.encode(),
         True),
        ("notes.bin", b"\x00\x01" + SECRET + b"\x00",
         True),
        ("notes.dat", b"\x00\x01" + SECRET + b"\x00",
         True),
        ("big.bin", b"\x00" * (5 * 1024 * 1024)
         + SECRET, True),
        ("big.py", b"# x\n" * (1024 * 1024)
         + f'password="{V}"\n'.encode(), True),
        ("clean.bin", b"\x00\x01hello\x00", False),
    ]
    for name, data, want in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is want, \
            name
        if len(data) < 2_000_000:
            assert bi._entry_has_secret(
                name, data, 0) is want, name


def test_dist_inventory_next_shapes(tmp_path,
                                    monkeypatch):
    bi = _installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / "jarvis-daemon.exe").write_bytes(_pe())
    (dist / "notes.txt").write_text(
        "hello", encoding="utf-8")
    # CON / trailing dot / trailing space cannot be
    # created on Windows at all (run72: mkdir raised
    # FileExistsError after Win32 stripped the name);
    # plant what the host allows and judge the rest by
    # the same forbidden-name predicate inventory uses.
    planted = []
    for dirname in (".ssh", "memory", "CON", "vault",
                    "dir.", "dir "):
        before = set(__import__("os").listdir(dist))
        try:
            (dist / dirname).mkdir()
        except OSError:
            assert bi._forbidden_shipped(
                (dirname, "x")), dirname
        else:
            # Win32 strips trailing dots/spaces (and may
            # alias reserved names): mkdir("dir.") can
            # succeed by creating plain "dir" (run73).
            # That stripped entry is not the forbidden
            # name planted; remove it and judge the
            # intended name by the predicate instead.
            after = set(__import__("os").listdir(dist))
            if dirname not in after:
                assert bi._forbidden_shipped(
                    (dirname, "x")), dirname
                for created in after - before:
                    try:
                        (dist / created).rmdir()
                    except OSError:
                        pass
            else:
                planted.append(dirname)
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, symlinks = bi._dist_inventory()
    for dirname in planted:
        assert dirname in forbidden, dirname
    assert set(hashes) == {
        "jarvis-daemon.exe", "notes.txt"}
    assert symlinks == []
    # NFC/NFD twins collide on Windows extraction.
    (dist / "caf\u00e9.txt").write_text(
        "a", encoding="utf-8")
    (dist / "cafe\u0301.txt").write_text(
        "b", encoding="utf-8")
    hashes, forbidden, _ = bi._dist_inventory()
    assert sum(
        1 for name in hashes
        if name.startswith("caf")) == 1
    assert any(name.startswith("caf")
               for name in forbidden)
    # A large binary/code payload stating a secret
    # is forbidden, not hashed clean.
    (dist / "big.dll").write_bytes(
        _pe() + b"\x00" * (9 * 1024 * 1024) + SECRET)
    (dist / "big.py").write_bytes(
        b"# x\n" * (1024 * 1024)
        + f'password="{V}"\n'.encode())
    hashes, forbidden, _ = bi._dist_inventory()
    assert "big.dll" in forbidden
    assert "big.py" in forbidden
    assert "big.dll" not in hashes
    assert "big.py" not in hashes
