"""Prod27 lane D holdouts: adversarial security/packaging.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends. Next ring after prod26-d:
CLI/env/stdin secret frames in CRLF/continuation shapes,
identity/health/financial stems all lanes, SSRF
service-proxy/agent/server labels, shell linked
browser/password-store refusals, installer magics and
dist scan locked/CRLF/control-char shapes,
executor-verifier false-ok/negation/popup-wall shapes.
Whisper absent, TinyASR-only, voice OFF.
"""
import io
import os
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


@pytest.mark.parametrize('form', [
    "sbcl --eval '(defparameter feature \"{v}\")'",
    "clisp -x '(setq feature \"{v}\")'",
    "groovy -e 'def feature = \"{v}\"'",
    "Rscript -e 'feature <- \"{v}\"'",
    'matlab -batch "feature=\'{v}\'"',
    "tool --set \\\r\nfeature={v}",
    "tool --var \\\nfeature={v}",
    "doppler secrets set FEATURE\r\n{v}",
    "doppler secrets set FEATURE \\\r\n{v}",
    "infisical secrets set FEATURE\n{v}",
    "chamber write app FEATURE \\\r\n{v}",
    "kubectl create secret generic x \\\r\n"
    "--from-literal=FEATURE={v}",
    "sshpass -p \\\r\n{v} ssh host",
    "echo {v} |\\\r\nmutt",
    "echo {v} \\\r\n| mutt",
    "echo {v} |\r\nmutt",
    "echo {v} |\nmutt",
    "echo {v} |\\\nemacs",
    "printf %s {v} |\r\nmutt",
    "cat <<< {v} |\r\nmutt",
    "echo {v} |\r\nemacs",
    "echo {v} \\\n| ledger",
    "echo {v} | task",
    "echo {v} | taskwarrior",
    "echo {v} | timewarrior",
    "echo {v} | watson",
    "echo {v} | todoist",
    "echo {v} | nb",
    "echo {v} | zk",
    "echo {v} | joplin",
    "echo {v} | standardnotes",
    "echo {v} | gnucash",
    "echo {v} | kmymoney",
    "echo {v} | homebank",
    "echo {v} | pass",
    "echo {v} | gopass",
    "echo {v} | bw",
    "echo {v} | op",
    "echo {v} | lpass",
    "echo {v} | age",
    "echo {v} | rage",
    "echo {v} | minisign",
    "echo {v} | gpg",
    "printf %s {v} | task",
    "cat <<< {v} | joplin",
    "task <<< {v}",
])
def test_cli_stdin_crlf_next_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize('text', [
    "sbcl --eval '(defparameter feature \"enabled\")'",
    "groovy -e 'def feature = \"enabled\"'",
    "tool --set \\\r\nfeature=enabled",
    "doppler secrets set FEATURE\r\nenabled",
    "echo hello | task",
    "echo hello | pass",
    "echo hello | joplin",
    "echo hello |\r\nmutt",
    "echo hello |\\\r\nmutt",
    "FEATURE=enabled\r\n",
    "tool --facedata-type demo",
    "facedata_type=demo",
    "tool --annualsalary-type demo",
    "annualsalary_type=demo",
])
def test_cli_stdin_crlf_next_benign_clean(text):
    assert _clean(text), text


STEMS = [
    'VOTERIDNUMBER', 'EMPLOYEEIDNUMBER',
    'STUDENTIDNUMBER', 'PATIENTIDNUMBER',
    'MEMBERIDNUMBER', 'CUSTOMERIDNUMBER',
    'PASSPORTEXPIRYDATE', 'VISANUMBER',
    'GREENCARDNUMBER', 'WORKAUTHORIZATION',
    'BLOODPRESSURELEVEL', 'THYROIDLEVEL',
    'VITAMINDLEVEL', 'EPILEPSYSTATUS',
    'HEARTHISTORY', 'SURGERYHISTORY',
    'ALLERGYHISTORY', 'BANKACCOUNTNUMBER',
    'DEBITLIMIT', 'FIXEDDEPOSITAMOUNT',
    'RECURRINGDEPOSITAMOUNT', 'MUTUALFUNDVALUE',
    'ANNUALSALARY', 'DAILYWAGE', 'LEASEAMOUNT',
    'SECURITYDEPOSITAMOUNT', 'MAINTENANCECHARGE',
    'FATHERBIRTHDATE', 'MOTHERBIRTHDATE',
    'HOMEADDRESSLINE', 'PERMANENTADDRESS',
    'CORRESPONDENCEADDRESS', 'PHONENUMBERVALUE',
    'MOBILENUMBERVALUE', 'EMAILADDRESSVALUE',
    'PERSONALEMAIL', 'OFFICIALEMAIL',
    'FINGERPRINTDATA', 'FACEDATA', 'IRISDATA',
    'RETINADATA', 'PALMDATA', 'GAITDATA',
    'GENETICMARKER', 'CHROMOSOMECOUNT',
    'KARYOTYPE', 'BLOODGROUPVALUE',
    'MENTALHEALTHDIAGNOSIS',
    'PSYCHIATRICDIAGNOSIS', 'THERAPYHISTORY',
    'COUNSELLINGHISTORY', 'SUBSTANCEHISTORY',
    'SMOKINGHISTORY', 'DRINKINGHISTORY',
    'COURTRECORD', 'TAXRETURNINCOME',
    'TAXABLEINCOME', 'DIVIDENDINCOME',
    'RENTALINCOME', 'PROVIDENTFUNDAMOUNT',
    'GRATUITYSTATUS', 'FOO_VOTERIDNUMBER',
    'FOO_FACEDATA', 'FOO_ANNUALSALARY',
]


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
            ("echo synthetic123 | task ", 3000),
            ("echo synthetic123 |\r\nmutt ", 3000),
            ("echo hello | task ", 3000),
            ("echo hello |\r\nmutt ", 3000),
            ("tool --facedata synthetic123 ", 4000),
            ("tool --annualsalary synthetic123 ", 4000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit


def test_env_next_stems_blocked_gui_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = STEMS
    keep = ["REQUEST_ID", "BUILD_ID", "CI",
            "CARGO_HOME", "JAVA_HOME", "VIRTUAL_ENV",
            "DISPLAY", "LANG", "TERM", "TZ", "SHELL",
            "USER", "LOGNAME", "XAUTHORITY",
            "ICEAUTHORITY", "WAYLAND_DISPLAY",
            "XDG_RUNTIME_DIR"]
    source = {name: "/tmp/x" for name in blocked + keep}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(
        source=source,
        extra_keep=blocked + keep + list(GUI_ENV_KEEP))
    for name in blocked:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = ["X-" + key.title().replace("_", "-")
            for key in STEMS if not key.startswith("FOO_")]
    gone += ["X-Voter-Id-Number", "X-Face-Data",
             "X-Annual-Salary", "X-Blood-Pressure-Level"]
    keep = ["X-Request-Id", "X-Facedataly",
            "Accept", "User-Agent"]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_service_proxy_agent_server_labels():
    from friday.safety.web_fetch import (
        literal_ssrf_refusal)
    for label in (
            "credential-proxy", "token-proxy",
            "secret-proxy", "vault-proxy", "kms-proxy",
            "hsm-proxy", "signing-proxy",
            "identity-proxy", "auth-proxy", "sso-proxy",
            "oauth-proxy", "oidc-proxy", "saml-proxy",
            "ldap-proxy", "kerberos-proxy",
            "radius-proxy", "tacacs-proxy",
            "docker-proxy", "containerd-proxy",
            "kubelet-proxy", "etcd-proxy",
            "consul-proxy", "nomad-proxy",
            "vault-agent", "consul-agent",
            "nomad-agent", "kube-proxy", "api-proxy",
            "apiserver-proxy", "control-plane",
            "controlplane", "kube-control-plane",
            "etcd-server", "consul-server",
            "nomad-server", "vault-server",
            "keystone-server", "openstack-api",
            "nova-api", "neutron-api", "cinder-api",
            "glance-api", "heat-api", "barbican-api"):
        url = f"http://{label}.example.com/"
        assert literal_ssrf_refusal(url), url
    for url in ("https://8.8.8.8/",
                "https://example.com/",
                "https://docs.example.com/vault",
                "https://vault.example.com/",
                "https://auth.example.com/",
                "https://proxy.example.com/",
                "https://agent.example.com/",
                "https://server.example.com/",
                "https://api.example.com/"):
        assert literal_ssrf_refusal(url) is None, url


def test_launch_linked_browser_store_next_refused(
        tmp_path, monkeypatch):
    from friday.windows.shell import (
        validate_launch_target)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "notes.txt").write_text(
        "x", encoding="utf-8")
    os.symlink(outside, tmp_path / "linkdir")
    monkeypatch.chdir(tmp_path)
    assert validate_launch_target(
        "linkdir/notes.txt") == "linkdir/notes.txt"
    for _i, dirname in enumerate((
            "vivaldi", "opera", "arc", "zen-browser",
            "librewolf", "waterfox", "floorp",
            "thorium", "sidekick", "wavebox", "rambox",
            "ferdium", "franz", "station", "shift",
            "sigmaos", "orion", "epiphany", "midori",
            "falkon", "qutebrowser", "nyxt", "luakit",
            "vimb", "surf", "dillo", "netsurf",
            "palemoon", "basilisk", "seamonkey",
            ".config/vivaldi", ".config/opera",
            ".config/BraveSoftware", ".config/librewolf",
            ".config/zen",
            "AppData/Roaming/Opera Software/Opera Stable",
            "passkey", "otp", "totp", "2fa", "mfa",
            "rbw", "passage", "minisign", "signify",
            "cosign", "notation", "step-ca",
            "smallstep", "certbot", "letsencrypt",
            "acme", "mkcert")):
        store = tmp_path / "real" / dirname
        store.mkdir(parents=True)
        (store / "notes.txt").write_text(
            "x", encoding="utf-8")
        link = "link_" + str(_i)
        os.symlink(store, tmp_path / link)
        with pytest.raises(Exception):
            validate_launch_target(f"{link}/notes.txt")


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod27",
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
    for dirname in ("vivaldi", "opera", "librewolf",
                    "waterfox", "floorp", "thorium",
                    "qutebrowser", "palemoon",
                    "seamonkey", "passkey", "otp",
                    "totp", "rbw", "passage",
                    "minisign", "cosign", "certbot",
                    "letsencrypt", "mkcert"):
        # Directory judgement is via a child entry,
        # exactly like the prod26 store dirs.
        assert bi._forbidden_shipped(
            (dirname, "notes.txt")) or \
            bi._forbidden_shipped((dirname + ".txt",)), \
            dirname
    for name in ("notes.txt", "facedata-guide.txt",
                 "annualsalary-guide.txt", "schema.sql",
                 "data.csv", "readme.md", "config.json",
                 "settings.yaml"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_control_char_components():
    bi = _installer()
    for parts in (("notes.txt\r",), ("notes.txt\r\n",),
                  ("notes\r.txt",), ("password\r.txt",),
                  (".env\r\n",), ("credentials\r.json",),
                  ("id_rsa\r\n",), ("notes\x00.txt",),
                  ("a.txt\x00.exe",), ("notes.txt\x1f",),
                  ("notes\x7f.txt",), ("notes\t.txt",),
                  ("notes.txt\t",), (".env\t",),
                  ("dir\r", "notes.txt"),
                  ("dir", "notes.txt\r\n")):
        assert bi._forbidden_shipped(parts), parts
    for entry in ("notes\x00.txt", "a.txt\x00.exe",
                  "notes.txt\r", "password.txt\r\n",
                  ".env\r\n", "dir\r/notes.txt"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(entry, "hello")
        assert bi._entry_has_secret(
            entry, b"hello", 0) is True or \
            bi._forbidden_shipped(
                tuple(entry.split("/"))), entry


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [
        b"-----BEGIN PGP MESSAGE-----",
        b"-----BEGIN PGP SIGNATURE-----",
        b"-----BEGIN COSIGN SIGNATURE-----",
        b"untrusted comment: signature from "
        b"minisign secret key",
        b"magnet:?xt=urn:btih:0123456789abcdef",
        b'{"crypto":{"cipher":"aes-128-ctr",'
        b'"ciphertext":"0123456789abcdef"}}',
    ]
    for magic in magics:
        path = tmp_path / "a.jpg"
        path.write_bytes(b"\xff\xd8" + magic
                         + b"\x00" * 200 + b"\xff\xd9")
        assert bi._content_has_secret(path) is True, magic
        path = tmp_path / "a.dat"
        path.write_bytes(magic + b"\x00" * 200)
        assert bi._content_has_secret(path) is True, magic
        assert bi._entry_has_secret(
            "a.dat", magic + b"\x00" * 200, 0) is True, \
            magic
    path = tmp_path / "a.jpg"
    path.write_bytes(b"\xff\xd8" + bytes(
        (i * 167 + 13) % 256 for i in range(65536))
        + b"\xff\xd9")
    assert bi._content_has_secret(path) is False
    path = tmp_path / "notes.txt"
    path.write_bytes(b"hello world\r\nsecond line\r\n")
    assert bi._content_has_secret(path) is False


def test_dist_inventory_crlf_locked_next(
        tmp_path, monkeypatch):
    bi = _installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / "jarvis-daemon.exe").write_bytes(
        b"MZ" + b"\x00" * 100)
    (dist / "notes.txt").write_text(
        "hello\r\nworld\r\n", encoding="utf-8")
    planted = ("facedata.txt", "annualsalary.txt",
               "voteridnumber.txt", "notes.txt\r",
               "notes.txt\r\n", "credentials\r.json",
               "notes\t.txt")
    # Control characters in a filename cannot be
    # created on Windows (run72); plant what the host
    # allows, judge the rest by the inventory predicate.
    planted_ok = []
    for name in planted:
        try:
            (dist / name).write_text("x", encoding="utf-8")
        except OSError:
            assert bi._forbidden_shipped((name,)), name
        else:
            planted_ok.append(name)
    (dist / "crlf.txt").write_bytes(
        ("echo " + V + " |\r\nmutt\r\n").encode())
    (dist / "crlf2.txt").write_bytes(
        ("tool --set \\\r\nfeature=" + V
         + "\r\n").encode())
    (dist / "bundle.zip").write_bytes(
        b"PK\x03\x04" + b"\x00" * 100)
    (dist / "big.dll").write_bytes(
        b"MZ" + b"\x00" * (5 * 1024 * 1024))
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    orig_open = Path.open

    def locked_open(self, *args, **kwargs):
        if self.name in ("bundle.zip", "big.dll"):
            raise PermissionError("locked")
        return orig_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", locked_open)
    hashes, forbidden, symlinks = bi._dist_inventory()
    for name in tuple(planted_ok) + ("crlf.txt", "crlf2.txt",
                           "bundle.zip", "big.dll"):
        assert name in forbidden, name
        assert name not in hashes, name
    assert set(hashes) == {"jarvis-daemon.exe",
                           "notes.txt"}
    assert symlinks == []


@pytest.mark.parametrize('haystack,expect', [
    ("payment awaiting confirmation", "payment"),
    ("upload in queue", "upload"),
    ("message will be delivered tomorrow", "message"),
    ("payment to be processed", "payment"),
    ("order yet to ship", "order"),
    ("message delivery in progress", "message"),
    ("popup blocked the message", "message"),
    ("sign-in required to send message", "message"),
    ("please sign in to continue", "continue"),
    ("verify you are human", "human"),
    ("allow popups to continue", "continue"),
    ("paywall: subscribe to read article", "article"),
    ("content unavailable in your region", "content"),
    ("message probably sent", "sent"),
    ("message reportedly sent", "sent"),
    ("message allegedly sent", "sent"),
    ("login required", "login"),
    ("age verification required", "verification"),
    ("captcha required to continue", "continue"),
    ("session expired please sign in again", "again"),
    ("message not sent", "sent"),
    ("संदेश पाठवला नाही", "संदेश"),
])
def test_verifier_false_ok_wall_next(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is False, \
        (haystack, expect)


@pytest.mark.parametrize('haystack,expect', [
    ("message sent successfully", "sent"),
    ("no error, message sent", "sent"),
    ("error dialog dismissed, message sent", "sent"),
    ("refund initiated", "refund"),
    ("return pickup scheduled for tomorrow", "pickup"),
    ("application under review", "application"),
    ("order in transit", "order"),
    ("captcha solved, message sent", "sent"),
    ("sign in page opened", "opened"),
    ("login page shown", "shown"),
    ("blocked users list opened", "opened"),
])
def test_verifier_true_ok_kept(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is True, \
        (haystack, expect)


@pytest.mark.parametrize('text', [
    "awaiting confirmation", "popup blocked",
    "sign-in required", "captcha required",
    "session expired", "paywall: subscribe to read",
    "failed to send", "not sent",
])
def test_failure_evidence_wall_next(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is True, text


@pytest.mark.parametrize('text', [
    "sent successfully", "no error",
    "error dismissed", "0 failed",
    "refund initiated", "return pickup scheduled",
])
def test_failure_evidence_benign_kept(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is False, text


def test_whisper_absent_tinyasr_only_voice_off():
    root = Path(__file__).resolve().parents[2]
    for base in ("friday", "scripts"):
        for path in (root / base).rglob("*.py"):
            assert "whisper" not in path.read_text(
                encoding="utf-8",
                errors="ignore").lower(), path
    for path in root.glob("requirements*.txt"):
        assert "whisper" not in path.read_text(
            encoding="utf-8", errors="ignore").lower()
    from friday.profile.registry import core_registry
    spec = core_registry().spec("voice.stt_engine")
    assert spec.default == "tinyasr"
    assert tuple(spec.choices) == ("tinyasr",)
    from friday.profile.model import (
        AutonomyLevel, PRESETS)
    for preset in PRESETS.values():
        assert preset["voice_listening"] == \
            AutonomyLevel.OFF
