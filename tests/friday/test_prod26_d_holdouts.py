"""Prod26 lane D holdouts: adversarial security/packaging.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends. Next ring after prod25-d:
CLI/env/stdin secret frames, identity/health/financial
stems all lanes, subprocess/SSRF/shell secret-store
refusals, installer magics/shapes/archive/dist secret
scan unseen shapes. Whisper absent, TinyASR-only,
voice OFF.
"""
import io
import os
import tarfile
import time
import zipfile
from pathlib import Path

import pytest

os.environ["FRIDAY_DRY_RUN"] = "1"

V = "Xq7!" + "zebra9Kite"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text

@pytest.mark.parametrize('form', ['summon FEATURE={v} printenv', 'summon -p x FEATURE={v} printenv', 'teller run -- FEATURE={v} printenv', 'waypoint up -var feature={v}', 'garden run --var feature={v}', 'tilt ci -- feature={v}', 'tool --set feature={v}', 'tool -var feature={v}', 'docker compose exec -e FEATURE={v} app sh', 'docker compose run -e FEATURE={v} app sh', 'podman compose exec -e FEATURE={v} app sh', 'buildkite-agent secret feature {v}', 'buildkite-agent secret set feature {v}', 'circleci context store-secret x FEATURE {v}', 'bitbucket variable set FEATURE {v}', "swift -e 'let feature=\"{v}\"'", "ocaml -e 'let feature=\"{v}\"'", "kotlin -e 'val feature=\"{v}\"'", 'dotnet fsi --eval \'let feature="{v}"\'', 'sqlcmd -Q "select \'{v}\'"', 'sqlcmd -q "select \'{v}\'"', 'osql -Q "select \'{v}\'"', 'isql -v x feature={v}'])
def test_cli_next_families_masked(form):
    assert _masked(form.format(v=V)), form

@pytest.mark.parametrize('text', ['summon FEATURE=enabled printenv', 'teller run -- FEATURE=enabled', 'waypoint up -var feature=enabled', 'garden run --var feature=enabled', 'tilt ci -- feature=enabled', 'tool --set feature=enabled', 'tool -var feature=enabled', 'docker compose exec -e FEATURE=enabled app sh', "swift -e 'let feature=\"enabled\"'", "ocaml -e 'let feature=\"enabled\"'", 'sqlcmd -Q "select \'enabled\'"', 'echo hello | emacs', 'echo hello | procmail', 'echo hello | ledger', 'tool --nationalinsurance-type demo', 'nationalinsurance_type=demo', 'tool --swiftcode-type demo', 'swiftcode_type=demo', 'tool --dnasequence-type demo', 'dnasequence_type=demo'])
def test_cli_next_benign_clean(text):
    assert _clean(text), text

@pytest.mark.parametrize('form', ['echo {v} | emacs', 'echo {v} | procmail', 'echo {v} | fetchmail', 'echo {v} | offlineimap', 'echo {v} | mbsync', 'echo {v} | bogofilter', 'echo {v} | spamassassin', 'echo {v} | dovecot-lda', 'echo {v} | elm', 'echo {v} | s-nail', 'echo {v} | sup', 'echo {v} | notmuch', 'echo {v} | khal', 'echo {v} | khard', 'echo {v} | calcurse', 'echo {v} | remind', 'echo {v} | jrnl', 'echo {v} | ledger', 'echo {v} | hledger', 'echo {v} | beancount', 'printf %s {v} | emacs', 'cat <<< {v} | procmail'])
def test_stdin_next_consumers_masked(form):
    assert _masked(form.format(v=V)), form

STEMS = ['NATIONALINSURANCE', 'SOCIALINSURANCE', 'TAXIDNUMBER', 'PARTNERNAME', 'ARRESTHISTORY', 'CONVICTIONHISTORY', 'PROBATIONSTATUS', 'HBA1CLEVEL', 'INSULINDOSE', 'MENTALHEALTHSTATUS', 'DEPRESSIONSTATUS', 'ANXIETYSTATUS', 'BIPOLARSTATUS', 'PTSDSTATUS', 'ADDICTIONSTATUS', 'STDSTATUS', 'GENETICTESTRESULT', 'DNASEQUENCE', 'MORTGAGEAMOUNT', 'SWIFTCODE', 'IFSCCODE', 'UPIPIN', 'ATMPIN', 'MONTHLYSALARY', 'GRATUITYAMOUNT', 'FOO_NATIONALINSURANCE', 'FOO_DNASEQUENCE', 'FOO_MONTHLYSALARY']

@pytest.mark.parametrize('key', STEMS)
def test_assignment_next_masked(key):
    assert _masked(key + '=' + V), key

@pytest.mark.parametrize('key', STEMS)
def test_flag_next_masked(key):
    flag = '--' + key.lower().replace('_', '-')
    assert _masked('tool ' + flag + ' ' + V), flag

def test_redact_repeat_next_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)
    for unit, count in (
            ("echo synthetic123 | emacs ", 3000),
            ("echo synthetic123 | procmail ", 3000),
            ("summon FEATURE=synthetic123 printenv ", 3000),
            ("docker compose exec -e FEATURE=synthetic123 app sh ", 2000),
            ("tool --nationalinsurance synthetic123 ", 4000),
            ("tool --dnasequence synthetic123 ", 4000),
            ("echo hello | emacs ", 3000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit
    for text in (
            " ".join(f"NATIONALINSURANCE{i}=value{i}"
                     for i in range(6000)),
            " ".join(f"FEATURE{i}=value{i}" for i in range(8000)),
            " ".join(f"tool --nationalinsurance{i} value{i}"
                     for i in range(4000))):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0


def test_env_next_families_blocked_gui_kept():
    from friday.bounded_subprocess import GUI_ENV_KEEP, scrubbed_env
    blocked = ["NATIONALINSURANCE", "SOCIALINSURANCE",
               "TAXIDNUMBER", "PARTNERNAME", "ARRESTHISTORY",
               "HBA1CLEVEL", "INSULINDOSE",
               "MENTALHEALTHSTATUS", "DNASEQUENCE",
               "MORTGAGEAMOUNT", "SWIFTCODE", "UPIPIN",
               "MONTHLYSALARY", "FOO_NATIONALINSURANCE",
               "FOO_DNASEQUENCE", "FOO_MONTHLYSALARY",
               "FOO_WALLET_FILE", "FOO_SEED_FILE",
               "FOO_MNEMONIC_FILE", "FOO_COOKIE_FILE",
               "FOO_AUTH_FILE", "FOO_KEYSTORE_FILE",
               "FOO_VAULT_FILE", "FOO_WALLET_DIR",
               "FOO_SEED_DIR", "FOO_MNEMONIC_DIR",
               "FOO_COOKIE_DIR", "FOO_AUTH_DIR",
               "FOO_KEYSTORE_DIR", "FOO_VAULT_DIR"]
    keep = ["REQUEST_ID", "BUILD_ID", "CI", "CARGO_HOME",
            "JAVA_HOME", "VIRTUAL_ENV", "DISPLAY", "LANG",
            "TERM", "TZ", "SHELL", "USER", "LOGNAME",
            "XAUTHORITY", "ICEAUTHORITY", "WAYLAND_DISPLAY",
            "XDG_RUNTIME_DIR"]
    source = {name: "/tmp/x" for name in blocked + keep}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(source=source,
                       extra_keep=blocked + keep
                       + list(GUI_ENV_KEEP))
    for name in blocked:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = ["X-Nationalinsurance", "X-Socialinsurance",
            "X-Taxidnumber", "X-Partnername",
            "X-Arresthistory", "X-Hba1clevel",
            "X-Insulindose", "X-Mentalhealthstatus",
            "X-Dnasequence", "X-Mortgageamount",
            "X-Swiftcode", "X-Upipin", "X-Monthlysalary",
            "X-National-Insurance", "X-Tax-Id-Number",
            "X-Partner-Name", "X-Mental-Health-Status",
            "X-Dna-Sequence", "X-Monthly-Salary"]
    keep = ["X-Request-Id", "X-Nationalinsurancely",
            "Accept", "User-Agent"]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_metadata_label_hosts_next():
    from friday.safety.web_fetch import literal_ssrf_refusal
    for label in ("metadata-api", "metadata-endpoint",
                  "metadata-host", "metadata-proxy",
                  "imds-proxy", "imds-endpoint",
                  "gce-metadata", "ec2-metadata",
                  "ecs-metadata", "eks-metadata",
                  "aks-metadata", "cloud-credentials",
                  "credential-service", "credentials-service",
                  "token-service", "identity-service",
                  "identity-endpoint", "secret-service",
                  "secrets-service", "vault-service",
                  "key-vault", "keyvault", "kms-service",
                  "hsm-service", "signing-service",
                  "meta-data", "metadata2", "instanceinfo",
                  "instance-info", "hostinfo", "node-info",
                  "vm-info", "openstack-identity", "keystone",
                  "consul-service", "etcd-service",
                  "docker-socket", "containerd", "kubelet",
                  "kube-api", "kubernetes-api", "api-server",
                  "apiserver", "service-account-token",
                  "sa-token", "kube-token",
                  "kubernetes-token"):
        url = f"http://{label}.example.com/"
        assert literal_ssrf_refusal(url), url
    assert literal_ssrf_refusal("https://8.8.8.8/") is None
    assert literal_ssrf_refusal("https://example.com/") is None
    assert literal_ssrf_refusal(
        "https://docs.example.com/metadata") is None
    assert literal_ssrf_refusal(
        "https://api.example.com/") is None
    assert literal_ssrf_refusal(
        "https://service.example.com/") is None
    assert literal_ssrf_refusal(
        "https://token.example.com/") is None


def test_launch_linked_manager_browser_store_refused(
        tmp_path, monkeypatch):
    from friday.windows.shell import validate_launch_target
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.txt").write_text("x", encoding="utf-8")
    os.symlink(outside, tmp_path / "linkdir")
    monkeypatch.chdir(tmp_path)
    assert validate_launch_target(
        "linkdir/notes.txt") == "linkdir/notes.txt"
    for dirname in ("keepass2", "strongbox", "macpass",
                    "safepass", "passwordsafe", "pwsafe",
                    "revelation", "kwallet", "seahorse",
                    ".mozilla", "tor-browser",
                    ".config/google-chrome",
                    "AppData/Local/Google/Chrome/User Data",
                    "AppData/Roaming/Mozilla/Firefox/Profiles",
                    "BraveSoftware/Brave-Browser/User Data",
                    "Microsoft/Edge/User Data"):
        store = tmp_path / "real" / dirname
        store.mkdir(parents=True)
        (store / "notes.txt").write_text("x", encoding="utf-8")
        link = "link_" + str(abs(hash(dirname)) % 99999)
        os.symlink(store, tmp_path / link)
        with pytest.raises(Exception):
            validate_launch_target(f"{link}/notes.txt")


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod26",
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
        assert bi._forbidden_shipped((stem + ".txt",)), stem
        assert bi._forbidden_shipped(("a." + stem,)), stem
        assert bi._forbidden_shipped(("." + stem, "foo")), stem
    for name in ("gshadow", "netrc", ".dockerconfigjson",
                 "npmrc", "pypirc", "gemrc", ".gemrc",
                 "ansible-vault.yml", "ansible-vault.yaml"):
        assert bi._forbidden_shipped((name,)), name
    for dirname in ("bitwarden", "1password", "lastpass",
                    "dashlane", "nordpass", "protonpass",
                    "enpass", "roboform", "strongbox",
                    "passwordsafe", "kwallet", "seahorse",
                    "mozilla", "firefox", "chromium",
                    "google-chrome", "brave-browser",
                    "tor-browser", "user data"):
        assert bi._forbidden_shipped(
            (dirname, "notes.txt")), dirname
    for name in ("notes.txt", "nationalinsurance-guide.txt",
                 "swiftcode-guide.txt", "schema.sql",
                 "data.csv", "readme.md", "config.json",
                 "settings.yaml"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [b"-FVE-FS-", b"kych\x00",
              b"\xfa\xde\x07\x11", b"koly",
              b"d8:announce", b"\x37\x7f\x06\x82",
              b"\x37\x7f\x06\x83", b"\xfd7zXZ\x00",
              b"BZh9", b"\x00" * 8 + b"DUCK"]
    for magic in magics:
        path = tmp_path / "a.jpg"
        path.write_bytes(b"\xff\xd8" + magic + b"\x00" * 200
                         + b"\xff\xd9")
        assert bi._content_has_secret(path) is True, magic
        path = tmp_path / "a.dat"
        path.write_bytes(magic + b"\x00" * 200)
        assert bi._content_has_secret(path) is True, magic
        assert bi._entry_has_secret(
            "a.dat", magic + b"\x00" * 200, 0) is True, magic
    path = tmp_path / "a.jpg"
    path.write_bytes(b"\xff\xd8" + bytes(
        (i * 167 + 13) % 256 for i in range(65536)) + b"\xff\xd9")
    assert bi._content_has_secret(path) is False


def test_installer_planted_next_shapes(tmp_path):
    bi = _installer()
    for name, data, want in (
            ("a.dat", b"root:$6$rounds=5000$salt$hashvalue"
                      b":19000:0:99999:7:::\n", True),
            ("a.dat", b"admin:$2y$12$abcdefghijklmnopqrstuu"
                      b"VzvXxYyZz0123456789abcd\n", True),
            ("a.dat", b"admin:$argon2id$v=19$m=65536,t=3,p=4"
                      b"$c2FsdA$aGFzaA\n", True),
            ("a.dat", b"root:$y$j9T$salt$hashvalue:19000::"
                      b"::::\n", True),
            ("a.dat", b"machine example.com login u "
                      b"password p\n", True),
            ("notes.txt", b"price is $6 today", False),
            ("notes.txt", b"the machine login page", False),
            ("a.dat", b'{"data":"x"}', False),
            ("notes.txt", b"hello world", False)):
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is want, (name, data)
        assert bi._entry_has_secret(name, data, 0) is want, \
            (name, data)


def test_installer_archive_entry_next_shapes(tmp_path):
    bi = _installer()
    for entries in ([("nationalinsurance.txt", "x")],
                    [("bitwarden/notes.txt", "x")],
                    [("user data/notes.txt", "x")],
                    [("gshadow", "x")],
                    [("notes\u202etxt.exe", "x")],
                    [("notes\u200b.txt", "x")]):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for entry, body in entries:
                zf.writestr(entry, body)
        path = tmp_path / "bundle.zip"
        path.write_bytes(buf.getvalue())
        assert bi._content_has_secret(path) is True, entries
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("nationalinsurance.txt")
        info.size = 1
        tf.addfile(info, io.BytesIO(b"x"))
    path = tmp_path / "bundle.tgz"
    path.write_bytes(buf.getvalue())
    assert bi._content_has_secret(path) is True
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("notes.txt", "hello")
        zf.writestr("dir/readme.md", "world")
    path = tmp_path / "bundle.zip"
    path.write_bytes(buf.getvalue())
    assert bi._content_has_secret(path) is False


def test_dist_inventory_next_stems(tmp_path, monkeypatch):
    bi = _installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / "jarvis-daemon.exe").write_bytes(b"MZ" + b"\x00" * 100)
    (dist / "notes.txt").write_text("hello", encoding="utf-8")
    planted = ("nationalinsurance.txt", "dnasequence.txt",
               "monthlysalary.txt", "gshadow", "netrc",
               "debug.log", "data.db")
    for name in planted:
        (dist / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, symlinks = bi._dist_inventory()
    for name in planted:
        assert name in forbidden, name
        assert name not in hashes, name
    assert set(hashes) == {"jarvis-daemon.exe", "notes.txt"}
    assert symlinks == []


def test_whisper_absent_tinyasr_only_voice_off():
    root = Path(__file__).resolve().parents[2]
    for base in ("friday", "scripts"):
        for path in (root / base).rglob("*.py"):
            assert "whisper" not in path.read_text(
                encoding="utf-8", errors="ignore").lower(), path
    for path in root.glob("requirements*.txt"):
        assert "whisper" not in path.read_text(
            encoding="utf-8", errors="ignore").lower()
    from friday.profile.registry import core_registry
    spec = core_registry().spec("voice.stt_engine")
    assert spec.default == "tinyasr"
    assert tuple(spec.choices) == ("tinyasr",)
    from friday.profile.model import AutonomyLevel, PRESETS
    for preset in PRESETS.values():
        assert preset["voice_listening"] == AutonomyLevel.OFF
