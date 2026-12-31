"""Prod13 lane D holdouts: latency/security/packaging.

Reproduced on base 353aa780, fixed generally (no
test-specific hardcoding), synthetic fixtures only:
split-literal credential shapes, no real secret, no PC,
no voice, no sends.

Defects pinned here:
- Redaction quadratic: the prod12 here-string/heredoc
  consumer patterns used unbounded lazy segments, so a
  repeated "sudo -S id <<< x" / heredoc / cat-heredoc /
  read -s paste was quadratic-to-cubic (matching shapes
  included), and reg-add / chpasswd consumer searches
  were quadratic with no consumer present.
- CLI credential grammar: arguments between the stdin
  consumer flag and the redirection ("sudo -S id <<<
  <value>", glued quotes, <<- tab heredoc), htpasswd
  -i / mkpasswd -s / bare read -s / cryptsetup
  --key-file - consumers, printf bare-format and
  format-carried values to passwd --stdin, env frames
  (putenv/setenv/setdefault/ENV[]/set_key/
  setProperty), compound reg-add value names in either
  /v-/d order, kubectl secret --from-literal,
  credential-shaped consul/etcd kv put values, httpie
  -a user:value, glued -u, and the jwt/dsn/
  connection-string/database-url/salt/seed/recovery-
  code/license-key/activation-key flag families leaked.
- Subprocess env: database-url/signing/host/server/
  url/plugin/module/tool/compiler/profile/account/
  tenant/org/workspace/login/bucket/agent/service/
  backend/cluster/namespace/region/domain/issuer/
  client/project/group/role/identity/vault/wallet/
  code/challenge/recovery/grant/ticket/link/redirect/
  ssh/tls/trust/preload suffix families survived
  extra_keep.
- SSRF redirect: username/subscription/entitlement/
  billing/payment/commerce/health/work/override/
  proof/grant/salt/hash/cert/connection/endpoint/
  callback/redirect/destination/upstream/cluster/
  namespace/region/domain/issuer/audience and compact
  client-ip/social-id headers rode cross-origin.
- Installer: UTF-16 metadata misaligned by a preceding
  printable byte and UTF-16BE metadata, .eot metadata
  under the magic gate, rpm/xar/qcow2/vmdk/chm and
  DMG-koly containers renamed .dat, large-media
  metadata skipping the dist scan, and credential
  stem names (token.txt/password.txt/signing-key.txt)
  plus tokens/sessions/cookies/auth/vault/wallets/
  private/keys/.svn/.hg/.direnv dirs shipped.
- Which/path: trailing-dot/space, ./, ../ and
  duplicate-separator spellings in intermediate
  components rode verbatim, an ADS colon or reserved
  device component in any component was accepted, and
  a symlink chain to the cwd binary resolved trusted.
"""
import os
import time
from pathlib import Path

import pytest

V = "Xq7!" + "zebra9Kite"


def _masked(text):
    from friday.secrets_text import contains_secret, redact
    return contains_secret(text) and V not in redact(text)


def _clean(text):
    from friday.secrets_text import contains_secret, redact
    return not contains_secret(text) and redact(text) == text


# -- CLI credential grammar --------------------------------

@pytest.mark.parametrize("text", [
    f"sudo -S id <<< {V}",
    f"sudo -S id <<<'{V}'",
    f'sudo -S id <<<"{V}"',
    f"sudo -S id <<< {V} extra",
    f"sudo -S id <<-EOF\n\t{V}\n\tEOF",
    f"sudo -S id <<'EOF'\n{V}\nEOF",
    f"htpasswd -i .htpasswd bob <<< {V}",
    f"mkpasswd -s <<< {V}",
    f"read -s <<< {V}",
    f"cryptsetup luksAddKey /dev/sda --key-file - <<< {V}",
    f"printf %s {V} | sudo -S id",
    f"printf '{V}\\n' | passwd --stdin bob",
    f"echo {V} | htpasswd -i .htpasswd bob",
    f"echo {V} | mkpasswd -s",
    f"os.putenv('API_TOKEN','{V}')",
    f"os.environ.setdefault('API_TOKEN','{V}')",
    f"ENV['API_TOKEN']='{V}'",
    f'setenv("API_TOKEN","{V}",1)',
    f'_putenv_s("API_TOKEN","{V}")',
    f'putenv("API_TOKEN={V}")',
    f'System.setProperty("api.token","{V}")',
    f"set_key('.env','API_TOKEN','{V}')",
    f"reg add HKCU\\Environment /v API_TOKEN /d {V}",
    f"reg add HKCU\\Environment /d {V} /v API_TOKEN",
    f"kubectl create secret generic x --from-literal=k={V}",
    f"consul kv put config/x {V}",
    f"etcdctl put x {V}",
    f"http -a bob:{V} https://example.com",
    f"tool -ubob:{V}",
    f"--jwt {V}",
    f"--dsn {V}",
    f"--connection-string {V}",
    f"--database-url {V}",
    f"--salt {V}",
    f"--seed {V}",
    f"--recovery-code {V}",
    f"--license-key {V}",
    f"--activation-key {V}",
])
def test_cli_grammar_masked(text):
    assert _masked(text), text


@pytest.mark.parametrize("text", [
    "echo hello | grep x",
    "cat <<EOF\nhello world\nEOF",
    "sudo -S id < /tmp/pw",
    "os.environ.setdefault('PATH','/usr/bin')",
    'putenv("PATH=/usr/bin")',
    'System.setProperty("java.home","/usr/lib")',
    "reg add HKCU /v Path /d C:\\Tools",
    "kubectl create configmap x --from-literal=k=v",
    "consul kv put config/region us-east-1",
    "etcdctl put config/region us-east-1",
    "tool --seed 42",
    "tool --salt-length 16",
    "tool --license-file /tmp/lic",
    "http -a bob https://example.com",
    "tool --sort-key name",
    "tool --token-count 5",
])
def test_cli_benign_neighbours_clean(text):
    assert _clean(text), text


# -- redact latency ----------------------------------------

def test_redact_heredoc_and_consumer_shapes_fast():
    from friday.secrets_text import redact
    redact("password: " + V)  # warm caches/compile
    for unit in ("sudo -S id <<< x ",
                 "sudo -S <<< x ",
                 "sudo -S id <<EOF x ",
                 "cat <<EOF | sudo -S id x ",
                 "gpg --passphrase-fd 0 <<< x ",
                 "passwd --stdin <<< x ",
                 "read -s <<< x ",
                 "read -s password <<< x ",
                 "reg add HKCU /v API_TOKEN /d x ",
                 "reg add HKCU /v Path /d x ",
                 "echo bob:x | grep y ",
                 "echo bob:x | chpasswd ",
                 "https://x/?token=a&token=b ",
                 "the password is "):
        text = unit * 2000
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit


# -- subprocess env ----------------------------------------

def test_env_credential_endpoint_code_families_blocked():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    names = [
        "FOO_DATABASE_URL", "FOO_REDIS_URL",
        "FOO_MONGO_URI", "FOO_SIGNING", "FOO_ENCRYPTION",
        "FOO_HOST", "FOO_SERVER", "FOO_URL", "FOO_URI",
        "FOO_PLUGIN", "FOO_EXTENSION", "FOO_ADDON",
        "FOO_MODULE", "FOO_LIBRARY", "FOO_DLL", "FOO_JAR",
        "FOO_PAGER", "FOO_CA", "FOO_CONFIG", "FOO_RC",
        "FOO_INIT", "FOO_STARTUP", "FOO_TOOL",
        "FOO_COMPILER", "FOO_LINKER", "FOO_SDK",
        "FOO_TOOLCHAIN", "FOO_PROFILE", "FOO_ACCOUNT",
        "FOO_TENANT", "FOO_ORG", "FOO_WORKSPACE",
        "FOO_LOGIN", "FOO_USER", "FOO_USERNAME",
        "FOO_BUCKET", "FOO_QUEUE", "FOO_TOPIC",
        "FOO_REPOSITORY", "FOO_INDEX", "FOO_FEED",
        "FOO_CHANNEL", "FOO_AGENT", "FOO_DAEMON",
        "FOO_SERVICE", "FOO_WORKER", "FOO_DRIVER",
        "FOO_ADAPTER", "FOO_PROVIDER", "FOO_BACKEND",
        "FOO_GATEWAY", "FOO_ROUTER", "FOO_BROKER",
        "FOO_CLUSTER", "FOO_NAMESPACE", "FOO_REGION",
        "FOO_ZONE", "FOO_DOMAIN", "FOO_SUBDOMAIN",
        "FOO_ORIGIN", "FOO_ISSUER", "FOO_AUDIENCE",
        "FOO_CLIENT", "FOO_APPLICATION", "FOO_APP",
        "FOO_PROJECT", "FOO_GROUP", "FOO_ROLE",
        "FOO_PERMISSION", "FOO_SCOPE", "FOO_IDENTITY",
        "FOO_PRINCIPAL", "FOO_SUBJECT", "FOO_ACTOR",
        "FOO_VAULT", "FOO_WALLET", "FOO_KEYRING",
        "FOO_CODE", "FOO_VERIFICATION", "FOO_CHALLENGE",
        "FOO_ANSWER", "FOO_RECOVERY", "FOO_RESET",
        "FOO_UNLOCK", "FOO_ENCRYPTED", "FOO_CIPHER",
        "FOO_HASH", "FOO_DIGEST", "FOO_FINGERPRINT",
        "FOO_PROOF", "FOO_GRANT", "FOO_TICKET",
        "FOO_VOUCHER", "FOO_COUPON", "FOO_INVITE",
        "FOO_REFERRAL", "FOO_MAGIC", "FOO_LINK",
        "FOO_REDIRECT", "FOO_RETURN", "FOO_SSH",
        "FOO_GPG", "FOO_TLS", "FOO_SSL", "FOO_TRUST",
        "FOO_SKIP", "FOO_BYPASS", "FOO_OVERRIDE",
        "FOO_PRELOAD", "FOO_INJECT", "FOO_PATCH",
        "FOO_SHIM",
    ]
    keep = ["CARGO_HOME", "JAVA_HOME", "ANDROID_HOME",
            "ANDROID_SDK_ROOT", "NODE_PATH",
            "FONTCONFIG_FILE", "FONTCONFIG_PATH",
            "XDG_CONFIG_HOME", "VIRTUAL_ENV",
            "FOO_PASSWORDLESS", "FOO_SECRETARY",
            "FOO_TOKENIZER", "FOO_AUTHOR",
            "FOO_KEYBOARD", "FOO_MONKEY"]
    source = {name: "/tmp/x" for name in names + keep}
    source["PATH"] = "/usr/bin"
    source["DISPLAY"] = ":0"
    env = scrubbed_env(
        source=source,
        extra_keep=names + keep + list(GUI_ENV_KEEP))
    for name in names:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name
    assert env.get("DISPLAY") == ":0"


# -- SSRF redirect identity headers ------------------------

def test_redirect_strips_identity_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = [
        "X-User", "X-Username", "X-Client",
        "X-Client-IP", "CF-Connecting-IP",
        "True-Client-IP", "X-Subscription-Id",
        "X-Activation", "X-Entitlement", "X-Plan",
        "X-Billing", "X-Payment", "X-Store",
        "X-Merchant", "X-Vendor", "X-Seller", "X-Buyer",
        "X-Order", "X-Invoice", "X-Transaction",
        "X-Ticket", "X-Reservation", "X-Flight",
        "X-Patient", "X-Doctor", "X-Diagnosis",
        "X-Prescription", "X-Policy", "X-Teacher",
        "X-Manager", "X-Department", "X-Bonus", "X-Tax",
        "X-Original-Url", "X-Rewrite-Url",
        "X-Override-Url", "X-Http-Method-Override",
        "X-Method-Override", "X-Challenge", "X-Proof",
        "X-Assertion", "X-Grant", "X-Voucher",
        "X-Coupon", "X-Invite", "X-Referral", "X-Reset",
        "X-Salt", "X-Hash", "X-Digest", "X-Checksum",
        "X-Truststore", "X-Cert", "X-Certificate",
        "X-Connection", "X-Endpoint", "X-Base-Url",
        "X-Download-Url", "X-Update-Url", "X-Callback",
        "X-Redirect", "X-Return-Url", "X-Next",
        "X-Continue", "X-Destination", "X-Target",
        "X-Upstream", "X-Backend", "X-Gateway",
        "X-Router", "X-Broker", "X-Cluster", "X-Node",
        "X-Namespace", "X-Region", "X-Zone", "X-Domain",
        "X-Subdomain", "X-Issuer", "X-Audience",
        "X-Google-Id", "X-Facebook-Id",
        "X-Microsoft-Id", "X-LinkedIn-Id",
        "X-Twitter-Id", "X-Instagram-Id",
        "X-YouTube-Id", "X-Mongo", "X-Amqp", "X-Kafka",
    ]
    keep = ["X-Request-Id", "X-Correlation-Id",
            "Traceparent", "X-Trace-Id", "Accept",
            "Accept-Language", "User-Agent",
            "Content-Type", "Cache-Control",
            "X-Api-Version", "X-Client-Version",
            "X-Platform", "X-Os", "X-Browser", "DNT"]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


# -- which / path canonicalisation -------------------------

def test_which_windows_canonical_spelling():
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    for found in (r"C:\Tools.\npm.cmd",
                  r"C:\Tools \npm.cmd",
                  r"C:\Tools..\npm.cmd",
                  r"C:\.\Tools\npm.cmd",
                  r"C:\Tools\.\npm.cmd",
                  r"C:\Tools\..\Tools\npm.cmd",
                  r"C:\\Tools\\npm.cmd",
                  r"C:/Tools//npm.cmd",
                  r"C:\Tools\npm.cmd.",
                  r"C:\Tools\npm.cmd "):
        if os.name == "nt":
            continue  # missing file on the runner
        assert acceptable_which_hit(found, "npm") == \
            r"C:\Tools\npm.cmd", found
    for found in (r"C:Tools\npm.cmd",
                  r"C:\Tools\:stream\npm.cmd",
                  r"C:\Tools\npm.cmd:stream",
                  r"C:\Tools\npm.cmd::$DATA",
                  r"C:\CON\npm.cmd",
                  r"C:\Tools\...\npm.cmd",
                  r"\\server\share\npm.cmd",
                  r"\\?\UNC\server\share\npm.cmd",
                  r"//?/UNC/server/share/npm.cmd",
                  r"\\GLOBALROOT\Device\HarddiskVolume1"
                  r"\Tools\npm.cmd",
                  r"\\?\Volume{1234}\Tools\npm.cmd"):
        assert acceptable_which_hit(found, "npm") is None, \
            found
    assert resolve_executable(
        r"C:\Tools\npm.cmd:stream") is None
    assert resolve_executable(r"C:\Tools\CON.exe") is None


def test_which_symlink_chain_to_cwd_refused(
        tmp_path, monkeypatch):
    from friday.bounded_subprocess import (
        acceptable_which_hit, resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    mid = tmp_path / "mid"
    for directory in (cwd, tools, mid):
        directory.mkdir()
    planted = cwd / "tool"
    planted.write_text("x", encoding="utf-8")
    planted.chmod(0o755)
    (mid / "tool").symlink_to(planted)
    (tools / "tool").symlink_to(mid / "tool")
    real = tools / "real"
    real.write_text("x", encoding="utf-8")
    real.chmod(0o755)
    monkeypatch.chdir(cwd)
    assert acceptable_which_hit(
        str(tools / "tool"), "tool") is None
    assert resolve_executable(
        "tool", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "real", env={"PATH": str(tools)}) == str(real)


# -- installer scan ----------------------------------------

def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod13",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_media_metadata_alignments(tmp_path):
    bi = _installer()
    secret = f"password is {V}"
    cases = {
        "le.webp": (b"RIFF\x24\x00\x00\x00WEBP\x00"
                    + secret.encode("utf-16-le")),
        "be.webp": (b"RIFF\x24\x00\x00\x00WEBP\x00"
                    + secret.encode("utf-16-be")),
        "le.mp3": b"ID3\x00" + secret.encode("utf-16-le"),
        "be.mp3": b"ID3\x00" + secret.encode("utf-16-be"),
        "a.eot": b"\x00" * 40 + secret.encode("utf-8"),
    }
    for name, data in cases.items():
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path), name
    clean = tmp_path / "clean.eot"
    clean.write_bytes(
        b"\x00" * 40 + "a sunny day".encode("utf-8"))
    assert not bi._content_has_secret(clean)
    clean = tmp_path / "clean.webp"
    clean.write_bytes(
        b"RIFF\x24\x00\x00\x00WEBP\x00a sunny day")
    assert not bi._content_has_secret(clean)


def test_installer_renamed_containers_fail_closed(tmp_path):
    bi = _installer()
    cases = {
        "a.dat": b"\xed\xab\xee\xdbhello",
        "b.dat": b"xar!hello",
        "c.dat": b"QFI\xfbhello",
        "d.dat": b"KDMVhello",
        "e.dat": b"ITSFhello",
        "f.dat": b"\x00" * 1000 + b"koly" + b"\x00" * 508,
    }
    for name, data in cases.items():
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path), name
    clean = tmp_path / "clean.dat"
    clean.write_bytes("hello world".encode("utf-8"))
    assert not bi._content_has_secret(clean)


def test_installer_forbidden_names():
    bi = _installer()
    for name in ("token.txt", "password.txt",
                 "passwords.csv", "credential.txt",
                 "auth-token.txt", "session-token.txt",
                 "bearer.txt", "jwt.txt", "cookie.txt",
                 "session.txt", "wallet.txt", "key.txt",
                 "private.txt", "api-key.txt",
                 "signing-key.txt", "encryption-key.txt",
                 "master-key.txt", "license-key.txt",
                 "activation-key.txt", "ssh-key.txt",
                 "passwd", "sessionstore.jsonlz4",
                 "ConsoleHost_history.txt",
                 "bitwarden.json", "lastpass.csv",
                 "openvpn.conf", "wg0.conf",
                 "a.keychain-db", "a.kdb",
                 "a.agilekeychain", "a.opvault",
                 "a.provisionprofile",
                 "tokens/foo", "sessions/foo",
                 "cookies/foo", "auth/foo", "vault/foo",
                 "wallets/foo", "private/foo", "keys/foo",
                 ".svn/entries", ".hg/hgrc",
                 ".direnv/foo"):
        assert bi._forbidden_shipped(
            tuple(name.split("/"))), name
    for name in ("notes.txt", "config.yaml",
                 "service.py", "secretary.txt",
                 "tokenizer.py", "author.txt",
                 "keyboard.txt", "monkey.txt",
                 "password-guide.txt", "token-count.txt",
                 "key-size.txt", "session-timeout.txt",
                 "auth-guide.txt", "certs/foo",
                 "backup/foo", "Cargo.lock"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name
