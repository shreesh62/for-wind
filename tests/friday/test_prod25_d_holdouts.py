"""Prod25 lane D holdouts: adversarial security/packaging.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends. Next ring after prod24-d:
CLI/env/stdin secret frames, identity/health/financial
stems all lanes, subprocess/SSRF/shell secret-store
refusals, installer magics/archive/duplicate-entry
fail-closed, planted secret/db/log in shipped tree
refused. Whisper absent, TinyASR-only, voice OFF.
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

@pytest.mark.parametrize('form', ['envchain ns FEATURE={v} printenv', 'pkgx FEATURE={v} printenv', 'bunx tool FEATURE={v}', 'deno run tool FEATURE={v}', 'nx run app -- FEATURE={v}', 'moon run app -- FEATURE={v}', 'tilt up FEATURE={v}', 'snap run --shell FEATURE={v}', 'garden deploy --var feature={v}', 'cf push app -e FEATURE={v}', 'oc run x --env=FEATURE={v} --image=img', 'argocd app create x --parameter feature={v}', 'az containerapp update -n x --set-env-vars FEATURE={v}', 'vercel env add FEATURE {v}', 'make build FEATURE={v}', 'bazel run //x --action_env=FEATURE={v}', 'buck2 run //x -- FEATURE={v}', 'ant build -Dfeature={v}', "sh -c 'FEATURE={v} printenv'", "bash -c 'FEATURE={v} printenv'", "zsh -c 'FEATURE={v} printenv'", "dash -c 'FEATURE={v} printenv'", "ksh -c 'FEATURE={v} printenv'", "ash -c 'FEATURE={v} printenv'", "mksh -c 'FEATURE={v} printenv'", "nu -c 'FEATURE={v} printenv'", "elvish -c 'FEATURE={v} printenv'", "xonsh -c 'FEATURE={v} printenv'", "su -c 'FEATURE={v} printenv'", "busybox sh -c 'FEATURE={v} printenv'", 'command FEATURE={v} printenv', 'exec FEATURE={v} printenv', 'pwsh -Command \'$feature="{v}"\'', 'powershell.exe -Command \'$env:FEATURE="{v}"\'', 'clickhouse-client -q "select \'{v}\'"', 'snowsql -q "select \'{v}\'"', 'bq query "select \'{v}\'"', 'trino --execute "select \'{v}\'"', 'spark-sql -e "select \'{v}\'"', 'hive -e "select \'{v}\'"', 'cqlsh -e "select \'{v}\'"', 'influx -execute "select \'{v}\'"', 'pgcli -c "select \'{v}\'"', 'mycli -e "select \'{v}\'"', 'usql -c "select \'{v}\'"', 'php -r \'$feature="{v}";\'', 'perl -e \'$feature="{v}"\'', 'octave --eval \'feature="{v}"\'', 'guile -c \'(define feature "{v}")\'', 'racket -e \'(define feature "{v}")\'', 'sbcl --eval \'(setf feature "{v}")\''])
def test_cli_next_families_masked(form):
    assert _masked(form.format(v=V)), form

@pytest.mark.parametrize('text', ["bash -c 'FEATURE=enabled printenv'", "bash -c 'echo hello'", 'make build FEATURE=enabled', 'envchain ns FEATURE=enabled printenv', 'php -r \'$feature="enabled";\'', 'clickhouse-client -q "select \'enabled\'"', 'command echo hello', 'exec echo hello', 'pwsh -Command \'$feature="enabled"\'', 'echo hello | hx', 'echo hello | dialog', 'tool --mothersname-type demo', 'mothersname_type=demo', 'tool --bankbalance-type demo', 'bankbalance_type=demo', 'tool --implant-type demo', 'implant_type=demo'])
def test_cli_next_benign_clean(text):
    assert _clean(text), text

@pytest.mark.parametrize('form', ['echo {v} | hx', 'echo {v} | dialog', 'echo {v} | whiptail', 'echo {v} | mail', 'echo {v} | man', 'echo {v} | entr', 'echo {v} | write', 'echo {v} | talk', 'echo {v} | ssmtp', 'echo {v} | exim', 'echo {v} | ul', 'echo {v} | diff', 'echo {v} | ts', 'echo {v} | script', 'echo {v} | putclip', 'echo {v} | getclip', 'echo {v} | kakoune', 'echo {v} | vis', 'echo {v} | yazi', 'echo {v} | ranger', 'echo {v} | nnn', 'echo {v} | broot', 'echo {v} | xplr', 'echo {v} | vifm', 'echo {v} | lf', 'echo {v} | mc', 'printf %s {v} | hx', 'cat <<< {v} | dialog'])
def test_stdin_next_consumers_masked(form):
    assert _masked(form.format(v=V)), form

STEMS = ['MOTHERSNAME', 'FATHERSNAME', 'NOMINEENAME', 'BENEFICIARYNAME', 'BIRTHCITY', 'BIRTHCOUNTRY', 'SKINCOLOR', 'EYECOLOR', 'HAIRCOLOR', 'FACEID', 'RETINASCAN', 'IRISSCAN', 'PALMPRINT', 'DNAPROFILE', 'AADHAARNUMBER', 'PANNUMBER', 'BIRTHWEIGHT', 'BIRTHHEIGHT', 'HEIGHTCM', 'WEIGHTKG', 'GLUCOSELEVEL', 'RADIOTHERAPY', 'TRANSPLANTSTATUS', 'IMPLANT', 'PACEMAKER', 'HEARINGAID', 'VISUALIMPAIRMENT', 'HEARINGLOSS', 'MOBILITYAID', 'REHABSTATUS', 'SOBRIETYDATE', 'DRUGUSE', 'PREGNANCYSTATUS', 'DUEDATE', 'GESTATIONALAGE', 'FERTILITYSTATUS', 'ABORTIONHISTORY', 'HEPATITISSTATUS', 'DIABETESSTATUS', 'ASTHMASTATUS', 'SEIZUREHISTORY', 'STROKEHISTORY', 'HEARTATTACK', 'CANCERSTATUS', 'BANKBALANCE', 'ACCOUNTBALANCE', 'CASHBALANCE', 'SAVINGSBALANCE', 'FIXEDDEPOSIT', 'RECURRINGDEPOSIT', 'OVERDRAFTLIMIT', 'EMIAMOUNT', 'PRINCIPALAMOUNT', 'INSURANCEPREMIUM', 'POLICYAMOUNT', 'DEDUCTIBLEAMOUNT', 'COPAYAMOUNT', 'TAXAMOUNT', 'TAXREFUND', 'TDSAMOUNT', 'GSTAMOUNT', 'RECEIVABLES', 'PAYABLES', 'PROFITMARGIN', 'REVENUEAMOUNT', 'EXPENSEAMOUNT', 'WAGEAMOUNT', 'HOURLYWAGE', 'COMMISSIONAMOUNT', 'ROYALTYAMOUNT', 'DIVIDENDAMOUNT', 'CAPITALGAIN', 'CAPITALLOSS', 'PORTFOLIOVALUE', 'FOO_MOTHERSNAME', 'FOO_BANKBALANCE', 'FOO_PREGNANCYSTATUS']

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
            ("echo synthetic123 | hx ", 3000),
            ("echo synthetic123 | dialog ", 3000),
            ("bash -c 'FEATURE=synthetic123 printenv' ", 2000),
            ("make build FEATURE=synthetic123 ", 3000),
            ("tool --mothersname synthetic123 ", 4000),
            ("tool --bankbalance synthetic123 ", 4000),
            ("echo hello | hx ", 3000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit
    for text in (
            " ".join(f"MOTHERSNAME{i}=value{i}" for i in range(6000)),
            " ".join(f"FEATURE{i}=value{i}" for i in range(8000)),
            " ".join(f"tool --mothersname{i} value{i}" for i in range(4000))):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0


def test_env_next_families_blocked_gui_kept():
    from friday.bounded_subprocess import GUI_ENV_KEEP, scrubbed_env
    blocked = ["MOTHERSNAME", "BANKBALANCE", "PREGNANCYSTATUS",
               "AADHAARNUMBER", "FOO_MOTHERSNAME", "FOO_BANKBALANCE",
               "FOO_PREGNANCYSTATUS", "FOO_KEY_PATH", "FOO_CERT_PATH",
               "FOO_VAULT_PATH", "FOO_SESSION_PATH", "FOO_COOKIE_PATH",
               "FOO_AUTH_PATH", "FOO_CREDENTIAL_PATH", "FOO_WALLET_PATH",
               "FOO_KEYSTORE_PATH", "FOO_SEED_PATH", "FOO_MNEMONIC_PATH"]
    keep = ["REQUEST_ID", "BUILD_ID", "CI", "CARGO_HOME", "JAVA_HOME",
            "VIRTUAL_ENV", "DISPLAY", "LANG", "TERM", "TZ", "SHELL",
            "USER", "LOGNAME", "XAUTHORITY", "ICEAUTHORITY",
            "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR"]
    source = {name: "/tmp/x" for name in blocked + keep}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(source=source,
                       extra_keep=blocked + keep + list(GUI_ENV_KEEP))
    for name in blocked:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = ["X-Mothersname", "X-Bankbalance", "X-Pregnancystatus",
            "X-Aadhaarnumber", "X-Outlook", "X-Yahoo", "X-Tutanota",
            "X-Zoho", "XMothersname", "XBankbalance", "X-Mothers-Name",
            "X-Bank-Balance", "X-Pregnancy-Status"]
    keep = ["X-Request-Id", "X-Mothersnamely", "X-Implantly",
            "Accept", "User-Agent"]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_metadata_label_hosts():
    from friday.safety.web_fetch import literal_ssrf_refusal
    for label in ("instance-metadata", "metadata-server",
                  "cloud-metadata", "metadata-service", "imds",
                  "instance-identity", "cloud-init", "userdata",
                  "user-data", "identity-credentials",
                  "ecs-credentials", "task-credentials",
                  "container-credentials", "host-credentials",
                  "node-metadata", "vm-metadata", "azure-metadata",
                  "gcp-metadata", "aws-metadata",
                  "openstack-metadata", "linklocal", "link-local"):
        url = f"http://{label}.example.com/"
        assert literal_ssrf_refusal(url), url
    assert literal_ssrf_refusal("https://8.8.8.8/") is None
    assert literal_ssrf_refusal("https://example.com/") is None
    assert literal_ssrf_refusal(
        "https://docs.example.com/metadata") is None


def test_launch_linked_manager_store_refused(tmp_path, monkeypatch):
    from friday.windows.shell import validate_launch_target
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.txt").write_text("x", encoding="utf-8")
    os.symlink(outside, tmp_path / "linkdir")
    monkeypatch.chdir(tmp_path)
    assert validate_launch_target(
        "linkdir/notes.txt") == "linkdir/notes.txt"
    for dirname in ("passwordstore", "gopass", "keepassxc", "authy",
                    "aegis", "andotp", "freeotp", "yubikey",
                    "passkeys", "credentialmanager", "vaultwarden",
                    "passbolt", "syspass", "teampass", "psono",
                    "buttercup", "msecure", "keeper", "logmeonce",
                    "truekey", "google-authenticator"):
        store = tmp_path / "real" / dirname
        store.mkdir(parents=True)
        (store / "notes.txt").write_text("x", encoding="utf-8")
        link = "link_" + dirname.replace("-", "_")
        os.symlink(store, tmp_path / link)
        with pytest.raises(Exception):
            validate_launch_target(f"{link}/notes.txt")


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod25",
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
    for suffix in (".edb", ".hve", ".tfstate", ".sops.yaml",
                   ".unattend"):
        assert bi._forbidden_shipped(("a" + suffix,)), suffix
    for name in ("logindata", "webdata", "sessionstore.json",
                 ".sops.yaml", "unattend.xml", "autounattend.xml",
                 "sysprep.inf", "user-data", "cloud-config.yaml",
                 "preseed.cfg", "kickstart.cfg", "sam", "system",
                 "ntuser.dat", "usrclass.dat", "amcache.hve",
                 "srudb.dat", "webcachev01.dat", "tmp.edb",
                 ".ds_store", "desktop.ini", "pagefile.sys",
                 "hiberfil.sys", "swapfile.sys"):
        assert bi._forbidden_shipped((name,)), name
    for dirname in ("passwordstore", "gopass", "keepassxc", "authy",
                    "aegis", "vaultwarden", "passbolt",
                    "authenticator", "passkeys"):
        assert bi._forbidden_shipped((dirname, "notes.txt")), dirname
    for name in ("notes.txt", "mothersname-guide.txt",
                 "bankbalance-guide.txt", "implant-guide.txt",
                 "schema.sql", "data.csv", "readme.md",
                 "system-guide.txt", "sam-guide.txt"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [b"untrusted comment: signify public key",
              b"\xef\xcd\xab\x89\x20\x00\x00\x00",
              b"TDB file\n", b"\x11\x00\x00\x00SCCA",
              b"\x57\xfb\x80\x8b\x24\x75\x47\xdb"]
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


def test_installer_planted_shapes(tmp_path):
    bi = _installer()
    for name, data, want in (
            ("a.dat", b'{"version":4,"terraform_version":"1.0",'
                      b'"resources":[]}', True),
            ("a.dat", b'{"sops":{"kms":[]}}', True),
            ("a.dat", b'{"auths":{"https://index.docker.io/v1/"'
                      b':{}}}', True),
            ("a.dat", b"apiVersion: v1\nkind: Config\n"
                      b"clusters: []\n", True),
            ("a.dat", b"<unattend><Password><Value>x</Value>"
                      b"</Password></unattend>", True),
            ("a.dat", b'{"data":"x"}', False),
            ("a.dat", b'{"auths":{}}', False),
            ("notes.txt", b"hello world", False)):
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is want, (name, data)
        assert bi._entry_has_secret(name, data, 0) is want, \
            (name, data)


def test_installer_archive_entry_next_shapes(tmp_path):
    bi = _installer()
    for entries in ([("dir//notes.txt", "a"),
                     ("dir/notes.txt", "b")],
                    [("a", "x"), ("a/b", "y")],
                    [("a/b", "y"), ("a", "x")],
                    [("", "x")],
                    [("`id`/notes.txt", "a")],
                    [("notes\n.txt", "a")]):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for entry, body in entries:
                zf.writestr(entry, body)
        path = tmp_path / "bundle.zip"
        path.write_bytes(buf.getvalue())
        assert bi._content_has_secret(path) is True, entries
    for entries in ([("dir//notes.txt", "a"),
                     ("dir/notes.txt", "b")],
                    [("a", "x"), ("a/b", "y")]):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for entry, body in entries:
                data = body.encode()
                info = tarfile.TarInfo(entry)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        path = tmp_path / "bundle.tar"
        path.write_bytes(buf.getvalue())
        assert bi._content_has_secret(path) is True, entries
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("notes.txt", "hello")
        zf.writestr("notes/", "")
        zf.writestr("notes/readme.md", "world")
        zf.writestr("dir/other.md", "world")
    path = tmp_path / "bundle.zip"
    path.write_bytes(buf.getvalue())
    assert bi._content_has_secret(path) is False


def test_dist_inventory_next_stems(tmp_path, monkeypatch):
    bi = _installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / "jarvis-daemon.exe").write_bytes(b"MZ" + b"\x00" * 100)
    (dist / "notes.txt").write_text("hello", encoding="utf-8")
    for name in ("mothersname.txt", "bankbalance.txt",
                 "pregnancystatus.txt", "debug.log", "data.db",
                 "sessionstore.json"):
        (dist / name).write_text("x", encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, symlinks = bi._dist_inventory()
    for dirname in ("mothersname.txt", "bankbalance.txt",
                    "pregnancystatus.txt", "debug.log", "data.db",
                    "sessionstore.json"):
        assert dirname in forbidden, dirname
        assert dirname not in hashes, dirname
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
