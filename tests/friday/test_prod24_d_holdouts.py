"""Prod24 lane D holdouts: adversarial security/packaging.

Synthetic fixtures only (split literals, no real secret),
no PC, no voice, no sends.  Defects pinned here:

- CLI/env credential grammar next families: mise/asdf/
  volta/fnm/pyenv/rbenv/nix/guix/devenv/flox/mamba
  env-prefix wrappers, pnpm/yarn dlx, npx/uvx/pipx,
  minikube and dbus-update-activation-environment
  frames, setenv/fish set -x positionals, earthly/
  dagger/tofu/terragrunt/gn build frames, psql/mysql/
  sqlite3/duckdb/cypher-shell query-string literals,
  groovy/scala/clojure/elixir/erl/runghc/lua/awk/jq/yq
  code-string frames, curlie/yt-dlp/ffmpeg/mpv/git
  extraHeader/grpcurl/websocat/wscat header frames and
  skopeo/bw credential positionals.
- Stdin consumers next families: choose/wc/asciidoc/
  nvimpager/b2sum/xxhsum/pv/cowsay/figlet/lolcat/
  jp2a/chafa/viu/imgcat/timg and notation sign.
- Assignment/flag identity/health/financial stems
  (maidenname/deadname/chosenname/legalname/birthname/
  preferredname/stepparent/fostercare/fosterparent/
  halfsibling/mentalhealth/selfharm/suicidalthoughts/
  overdose/blooddonor/menstrualcycle/cycletracking/
  fertilitytreatment/ivfstatus/spermdonor/eggdonor/
  genetictest/dnaresult/ancestryresult/
  creditcardbalance/minimumpayment/repossession/
  wagegarnishment/bankruptcystatus/foreclosurestatus/
  taxlien/childcarecost/alimonyamount/pensionamount/
  retirementbalance/superannuation/epfbalance/
  ppfbalance/npsbalance/mutualfundbalance/
  dematbalance/homeloanbalance/carloanbalance/
  personalloanbalance/studentloanbalance/
  educationloanbalance/goldloanbalance/
  creditutilisation/creditutilization/debttoincome/
  networthamount/householddebt/totaldebt/totalassets/
  takehomepay/costtocompany/ctcamount/bonusamount/
  incentiveamount/stockoptions/rsugrant/esopgrant/
  vestingschedule/homeaddress/workaddress/
  schooladdress/currentlocation/livelocation/
  gpscoordinates/travelhistory/locationhistory/
  browsinghistory/searchhistory/purchasehistory/
  orderhistory/callhistory/messagehistory/chathistory/
  emailaddress/phonenumber/mobilenumber/
  whatsappnumber/telegramhandle/instagramhandle/
  socialhandle/dateofdeath/causeofdeath/
  deathcertificate/marriagecertificate/divorcedecree/
  adoptioncertificate/citizenshipstatus/
  residencystatus/visastatus/passportstatus/
  vaccinationstatus/covidstatus/testresult/labresult/
  scanresult/biopsyresult/pathologyreport/
  dischargesummary/surgerydate/diagnosiscode/icdcode/
  treatmentplan/medicationlist/prescriptionlist/
  allergylist/healthcondition/chroniccondition/
  disabilitystatus/caregiverstatus/dependentstatus/
  householdsize/familysize/numberofchildren/
  childrencount/maritalhistory/relationshipstatus/
  datinghistory/sexualhistory/partnercount/
  criminalcharge/arrestrecord/courtcase/casestatus/
  bailamount/sentencelength/prisonrecord/jailrecord/
  policerecord/firnumber/complaintnumber/
  politicalparty/partymembership/religiousbelief/
  castecertificate/gotra/horoscope/kundli/birthchart/
  zodiacsign); metadata tails stay clean.
- Subprocess env: prod24 bare+suffix stems, the
  *_HISTORY / *_CREDS_PATH suffix families and the
  IRBRC/GOOGLE_GHA_CREDS_PATH exact names survived
  extra_keep; XDG_RUNTIME_DIR stays GUI-keepable.
  A batch argument carrying !VAR! expanded under a
  registry-enabled delayed expansion; cmd now runs
  with /v:off so the literal stays inert.
- SSRF: a metadata/instance-data/compute-metadata
  first label under any provider suffix refuses;
  prod24 stems plus line/kakaotalk/googlechat/
  rocketchat/mattermost/zulip/irc/xmpp/mail headers
  strip cross-origin while neighbours stay.
- Shell launch: a final symlink or ancestor junction
  to a keyrings/wallets/vaults/sessions/auths or
  password-manager (bitwarden/keepass/1password/
  lastpass/dashlane/enpass/roboform/nordpass/
  protonpass) store refuses while a linked folder to
  an ordinary document stays.
- Installer: prod24 stems/suffixes/names shipped;
  embedded minisign/JCEKS/LUKS/Java-serialised/
  Ruby-marshal/ISO9660/btrfs/XFS/APFS/HFS+/TFLite/
  Berkeley/GDBM/Realm magics shipped under media and
  renamed; Electrum/MetaMask/Bitwarden vault JSON
  shapes shipped under binary suffixes; archive
  entries with home-expansion names and case/NFC
  twin or duplicate entry names shipped (the second
  overwrites the first judged on Windows).  Clean
  entropy media, a lone data/iv/salt JSON key and
  distinct archive entries still ship.
- Whisper absent from friday/ + scripts/ +
  requirements; TinyASR is the only STT choice and
  voice listening is OFF by default.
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


@pytest.mark.parametrize("form", [
    "mise exec -- FEATURE={v} printenv",
    "mise run task FEATURE={v}",
    "asdf exec FEATURE={v} printenv",
    "volta run FEATURE={v} printenv",
    "fnm exec FEATURE={v} printenv",
    "pyenv exec FEATURE={v} printenv",
    "rbenv exec FEATURE={v} printenv",
    "nix develop --command FEATURE={v} printenv",
    "nix shell nixpkgs#x -c FEATURE={v} printenv",
    "guix shell -- FEATURE={v} printenv",
    "devenv shell FEATURE={v} printenv",
    "flox activate -- FEATURE={v} printenv",
    "mamba run FEATURE={v} printenv",
    "pnpm dlx tool FEATURE={v}",
    "yarn dlx tool FEATURE={v}",
    "npx tool FEATURE={v}",
    "uvx tool FEATURE={v}",
    "pipx run tool FEATURE={v}",
    "minikube start --feature={v}",
    "dbus-update-activation-environment FEATURE={v}",
    "setenv FEATURE {v}",
    "set -x FEATURE {v}",
    "earthly --build-arg FEATURE={v} +build",
    "dagger call build --feature {v}",
    "tofu apply -var feature={v}",
    "terragrunt apply -var feature={v}",
    "gn gen out --args='feature=\"{v}\"'",
    "psql -c \"select '{v}'\"",
    "mysql -e \"select '{v}'\"",
    "sqlite3 db \"select '{v}'\"",
    "duckdb -c \"select '{v}'\"",
    "cypher-shell \"return '{v}'\"",
    "groovy -e 'feature=\"{v}\"'",
    "scala -e 'val feature=\"{v}\"'",
    "clojure -e '(def feature \"{v}\")'",
    "elixir -e 'feature = \"{v}\"'",
    "erl -eval 'feature=\"{v}\", halt().'",
    "runghc -e 'feature=\"{v}\"'",
    "lua -e 'feature=\"{v}\"'",
    "awk 'BEGIN{{feature=\"{v}\"}}'",
    "jq -n --arg feature {v} '$feature'",
    "yq '.feature=\"{v}\"' f.yaml",
    "curlie POST https://h X-Feature:{v}",
    "yt-dlp --add-header 'X-Feature:{v}' https://h/v",
    "ffmpeg -headers 'X-Feature: {v}' "
    "-i https://h/v out.mp4",
    "mpv --http-header-fields='X-Feature: {v}' "
    "https://h/v",
    "git -c http.extraHeader='X-Feature: {v}' "
    "clone https://h/r",
    "grpcurl -H 'X-Feature: {v}' host svc.Method",
    "websocat -H 'X-Feature: {v}' wss://h",
    "wscat -H 'X-Feature: {v}' -c wss://h",
    "skopeo copy --src-creds bob:{v} "
    "docker://h/x dir:x",
    "bw login bob {v}",
])
def test_cli_next_families_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize("text", [
    "mise exec -- FEATURE=enabled printenv",
    "tofu apply -var feature=enabled",
    "earthly --build-arg FEATURE=enabled +build",
    "psql -c \"select 'enabled'\"",
    "groovy -e 'feature=\"enabled\"'",
    "echo hello | wc -c",
    "tool --maidenname-type demo",
    "maidenname_type=demo",
    "tool --mentalhealth-type demo",
    "mentalhealth_type=demo",
    "tool --homeaddress-type demo",
    "homeaddress_type=demo",
])
def test_cli_next_benign_clean(text):
    assert _clean(text), text


@pytest.mark.parametrize("form", [
    "echo {v} | choose",
    "echo {v} | wc -c",
    "echo {v} | notation sign -",
    "echo {v} | asciidoc -",
    "echo {v} | nvimpager",
    "echo {v} | b2sum",
    "echo {v} | xxhsum",
    "echo {v} | pv",
    "echo {v} | cowsay",
    "echo {v} | figlet",
    "echo {v} | lolcat",
    "echo {v} | jp2a -",
    "echo {v} | chafa -",
    "echo {v} | viu -",
    "echo {v} | imgcat",
    "echo {v} | timg -",
    "printf %s {v} | cowsay",
    "cat <<< {v} | figlet",
])
def test_stdin_next_consumers_masked(form):
    assert _masked(form.format(v=V)), form


STEMS = [
    "MAIDENNAME", "DEADNAME", "CHOSENNAME",
    "LEGALNAME", "BIRTHNAME", "PREFERREDNAME",
    "STEPPARENT", "FOSTERCARE", "FOSTERPARENT",
    "HALFSIBLING", "MENTALHEALTH", "SELFHARM",
    "SUICIDALTHOUGHTS", "OVERDOSE", "BLOODDONOR",
    "MENSTRUALCYCLE", "CYCLETRACKING",
    "FERTILITYTREATMENT", "IVFSTATUS", "SPERMDONOR",
    "EGGDONOR", "GENETICTEST", "DNARESULT",
    "ANCESTRYRESULT", "CREDITCARDBALANCE",
    "MINIMUMPAYMENT", "REPOSSESSION",
    "WAGEGARNISHMENT", "BANKRUPTCYSTATUS",
    "FORECLOSURESTATUS", "TAXLIEN", "CHILDCARECOST",
    "ALIMONYAMOUNT", "PENSIONAMOUNT",
    "RETIREMENTBALANCE", "SUPERANNUATION",
    "EPFBALANCE", "PPFBALANCE", "NPSBALANCE",
    "MUTUALFUNDBALANCE", "DEMATBALANCE",
    "HOMELOANBALANCE", "CARLOANBALANCE",
    "PERSONALLOANBALANCE", "STUDENTLOANBALANCE",
    "EDUCATIONLOANBALANCE", "GOLDLOANBALANCE",
    "CREDITUTILISATION", "CREDITUTILIZATION",
    "DEBTTOINCOME", "NETWORTHAMOUNT",
    "HOUSEHOLDDEBT", "TOTALDEBT", "TOTALASSETS",
    "TAKEHOMEPAY", "COSTTOCOMPANY", "CTCAMOUNT",
    "BONUSAMOUNT", "INCENTIVEAMOUNT", "STOCKOPTIONS",
    "RSUGRANT", "ESOPGRANT", "VESTINGSCHEDULE",
    "HOMEADDRESS", "WORKADDRESS", "SCHOOLADDRESS",
    "CURRENTLOCATION", "LIVELOCATION",
    "GPSCOORDINATES", "TRAVELHISTORY",
    "LOCATIONHISTORY", "BROWSINGHISTORY",
    "SEARCHHISTORY", "PURCHASEHISTORY",
    "ORDERHISTORY", "CALLHISTORY", "MESSAGEHISTORY",
    "CHATHISTORY", "EMAILADDRESS", "PHONENUMBER",
    "MOBILENUMBER", "WHATSAPPNUMBER",
    "TELEGRAMHANDLE", "INSTAGRAMHANDLE",
    "SOCIALHANDLE", "DATEOFDEATH", "CAUSEOFDEATH",
    "DEATHCERTIFICATE", "MARRIAGECERTIFICATE",
    "DIVORCEDECREE", "ADOPTIONCERTIFICATE",
    "CITIZENSHIPSTATUS", "RESIDENCYSTATUS",
    "VISASTATUS", "PASSPORTSTATUS",
    "VACCINATIONSTATUS", "COVIDSTATUS", "TESTRESULT",
    "LABRESULT", "SCANRESULT", "BIOPSYRESULT",
    "PATHOLOGYREPORT", "DISCHARGESUMMARY",
    "SURGERYDATE", "DIAGNOSISCODE", "ICDCODE",
    "TREATMENTPLAN", "MEDICATIONLIST",
    "PRESCRIPTIONLIST", "ALLERGYLIST",
    "HEALTHCONDITION", "CHRONICCONDITION",
    "DISABILITYSTATUS", "CAREGIVERSTATUS",
    "DEPENDENTSTATUS", "HOUSEHOLDSIZE", "FAMILYSIZE",
    "NUMBEROFCHILDREN", "CHILDRENCOUNT",
    "MARITALHISTORY", "RELATIONSHIPSTATUS",
    "DATINGHISTORY", "SEXUALHISTORY", "PARTNERCOUNT",
    "CRIMINALCHARGE", "ARRESTRECORD", "COURTCASE",
    "CASESTATUS", "BAILAMOUNT", "SENTENCELENGTH",
    "PRISONRECORD", "JAILRECORD", "POLICERECORD",
    "FIRNUMBER", "COMPLAINTNUMBER", "POLITICALPARTY",
    "PARTYMEMBERSHIP", "RELIGIOUSBELIEF",
    "CASTECERTIFICATE", "GOTRA", "HOROSCOPE",
    "KUNDLI", "BIRTHCHART", "ZODIACSIGN",
    "FOO_MAIDENNAME", "FOO_MENTALHEALTH",
    "FOO_HOMEADDRESS",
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
            ("echo synthetic123 | cowsay ", 3000),
            ("echo synthetic123 | wc -c ", 3000),
            ("mise exec -- FEATURE=synthetic123 "
             "printenv ", 2000),
            ("earthly --build-arg FEATURE=synthetic123 ",
             3000),
            ("psql -c \"select 'synthetic123'\" ", 2000),
            ("tool --maidenname synthetic123 ", 4000),
            ("tool --mentalhealth synthetic123 ", 4000),
            ("echo hello | cowsay ", 3000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit
    for text in (
            " ".join(f"MAIDENNAME{i}=value{i}"
                     for i in range(6000)),
            " ".join(f"FEATURE{i}=value{i}"
                     for i in range(8000)),
            " ".join(f"tool --maidenname{i} value{i}"
                     for i in range(4000))):
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0


def test_env_next_families_blocked_gui_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    blocked = [
        "MAIDENNAME", "MENTALHEALTH", "HOMEADDRESS",
        "CASTECERTIFICATE", "GOTRA", "HOROSCOPE",
        "FOO_MAIDENNAME", "FOO_MENTALHEALTH",
        "FOO_HOMEADDRESS", "SQLITE_HISTORY",
        "PYTHON_HISTORY", "FOO_HISTORY", "IRBRC",
        "GOOGLE_GHA_CREDS_PATH", "FOO_CREDS_PATH",
        "FOO_CREDENTIALS_PATH",
    ]
    keep = [
        "REQUEST_ID", "BUILD_ID", "CI", "CARGO_HOME",
        "JAVA_HOME", "VIRTUAL_ENV", "DISPLAY", "LANG",
        "TERM", "TZ", "SHELL", "USER", "LOGNAME",
        "XAUTHORITY", "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR",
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


def test_batch_delayed_expansion_off():
    from friday.bounded_subprocess import _spawn_argv
    argv = _spawn_argv(
        "x.bat", ["!PATH!", "a&b"], windows=True,
        env={"COMSPEC": r"C:\Windows\System32\cmd.exe"})
    assert argv[0].endswith("cmd.exe")
    assert argv[1:5] == ["/d", "/v:off", "/s", "/c"]
    assert "!PATH!" in argv[5]
    assert _spawn_argv(
        "tool.exe", ["a"], windows=True) == [
            "tool.exe", "a"]


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = [
        "X-Maidenname", "X-Mentalhealth",
        "X-Homeaddress", "X-Castecertificate",
        "X-Gotra", "X-Horoscope", "X-Kundli",
        "X-Line", "X-Kakaotalk", "X-Googlechat",
        "X-Rocketchat", "X-Mattermost", "X-Zulip",
        "X-Irc", "X-Xmpp", "X-Mail",
        "XMaidenname", "XMentalhealth", "XLine",
        "XKakaotalk", "X-Maiden-Name",
        "X-Mental-Health", "X-Home-Address",
        "X-Live-Location", "X-Phone-Number",
    ]
    keep = [
        "X-Request-Id", "X-Maidenly", "X-Linely",
        "X-Mailboxly", "Accept", "User-Agent",
    ]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_metadata_label_hosts():
    from friday.safety.web_fetch import (
        literal_ssrf_refusal)
    for url in (
            "http://metadata.packet.net/",
            "http://metadata.azure.com/",
            "http://metadata.oraclecloud.com/",
            "http://metadata.digitalocean.com/",
            "http://metadata.linode.com/",
            "http://metadata.vultr.com/",
            "http://metadata.hetzner.cloud/",
            "http://metadata.openstack.org/",
            "http://instance-data.example.com/",
            "http://compute-metadata.example.com/"):
        assert literal_ssrf_refusal(url), url
    assert literal_ssrf_refusal(
        "https://8.8.8.8/") is None
    assert literal_ssrf_refusal(
        "https://example.com/") is None
    assert literal_ssrf_refusal(
        "https://docs.example.com/metadata") is None


def test_launch_linked_manager_store_refused(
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
    for dirname in ("keyrings", "wallets", "vaults",
                    "sessions", "auths", "bitwarden",
                    "keepass", "1password", "lastpass",
                    "dashlane", "enpass", "roboform",
                    "nordpass", "protonpass"):
        store = tmp_path / ("store_" + dirname)
        store.mkdir()
        (store / "notes.txt").write_text(
            "x", encoding="utf-8")
        os.symlink(store, tmp_path / ("link_" + dirname))
        with pytest.raises(Exception):
            validate_launch_target(
                f"link_{dirname}/notes.txt")
    # Final symlink to a manager store refuses too.
    vault = tmp_path / "bitwarden"
    vault.mkdir()
    (vault / "data.json").write_text(
        "y", encoding="utf-8")
    os.symlink(vault / "data.json",
               tmp_path / "memo.txt")
    with pytest.raises(Exception):
        validate_launch_target("memo.txt")


def _installer():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod24",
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
    for suffix in (".minisign", ".dat-wallet",
                   ".keytab", ".ccache", ".kdbx"):
        assert bi._forbidden_shipped(
            ("a" + suffix,)), suffix
    for name in ("metamask.json", "electrum.dat",
                 "recovery-phrase.txt",
                 "authenticator.txt",
                 "backup-codes.txt"):
        assert bi._forbidden_shipped((name,)), name
    for name in ("notes.txt", "maidenname-guide.txt",
                 "mentalhealth-guide.txt",
                 "schema.sql", "data.csv", "readme.md",
                 "console.txt", "contact.txt"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [
        b"untrusted comment: minisign public key",
        b"\xce\xce\xce\xce",
        b"LUKS\xba\xbe\x00\x01",
        b"\xac\xed\x00\x05",
        b"\x04\x08o:\x08Foo",
        b"\x00CD001\x01",
        b"_BHRfS_M",
        b"XFSB",
        b"NXSB",
        b"H+\x00\x04",
        b"\x18\x00\x00\x00TFL3",
        b"\x00\x05\x31\x62",
        b"\x13\x57\x9a\xce",
        b"T-DB\x00",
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
    # DuckDB magic sits at offset 8 in the header.
    path = tmp_path / "a.dat"
    path.write_bytes(b"\x00" * 8 + b"DUCK" + b"\x00" * 200)
    assert bi._content_has_secret(path) is True
    assert bi._entry_has_secret(
        "a.dat", b"\x00" * 8 + b"DUCK" + b"\x00" * 200,
        0) is True
    # Clean entropy media still ships.
    path = tmp_path / "a.jpg"
    path.write_bytes(
        b"\xff\xd8" + bytes(
            (i * 167 + 13) % 256 for i in range(65536))
        + b"\xff\xd9")
    assert bi._content_has_secret(path) is False


def test_installer_vault_json_shapes(tmp_path):
    bi = _installer()
    for name, data, want in (
            ("a.dat",
             b'{"seed_version":16,"keystore":{}}', True),
            ("a.dat",
             b'{"data":"x","iv":"y","salt":"z"}', True),
            ("a.dat",
             b'{"encrypted":true,"items":[]}', True),
            ("a.json",
             b'{"seed_version":16,"keystore":{}}', True),
            ("a.dat", b'{"data":"x"}', False),
            ("a.dat", b'{"iv":"y","salt":"z"}', False),
            ("a.dat", b'{"encrypted":false}', False),
            ("notes.txt", b"hello world", False)):
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is want, \
            (name, data)
        assert bi._entry_has_secret(
            name, data, 0) is want, (name, data)


def test_installer_archive_entry_next_shapes(tmp_path):
    bi = _installer()
    for entries in (
            [("~/notes.txt", "hello")],
            [("~bob/notes.txt", "hello")],
            [("$HOME/notes.txt", "hello")],
            [("Notes.txt", "hello"),
             ("notes.txt", "world")],
            [("caf\u00e9.txt", "a"),
             ("cafe\u0301.txt", "b")],
            [("notes.txt", "hello"),
             ("notes.txt", "world")],
            [("dir/notes.txt", "hello"),
             ("DIR/NOTES.txt", "world")]):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for entry, body in entries:
                zf.writestr(entry, body)
        path = tmp_path / "bundle.zip"
        path.write_bytes(buf.getvalue())
        assert bi._content_has_secret(path) is True, \
            entries
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("notes.txt", "hello")
        zf.writestr("dir/readme.md", "hello")
        zf.writestr("dir/other.md", "world")
    path = tmp_path / "bundle.zip"
    path.write_bytes(buf.getvalue())
    assert bi._content_has_secret(path) is False


def test_dist_inventory_next_stems(tmp_path,
                                   monkeypatch):
    bi = _installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / "jarvis-daemon.exe").write_bytes(
        b"MZ" + b"\x00" * 100)
    (dist / "notes.txt").write_text(
        "hello", encoding="utf-8")
    (dist / "maidenname.txt").write_text(
        "x", encoding="utf-8")
    (dist / "mentalhealth.txt").write_text(
        "x", encoding="utf-8")
    (dist / "homeaddress.txt").write_text(
        "x", encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, symlinks = bi._dist_inventory()
    for dirname in ("maidenname.txt",
                    "mentalhealth.txt",
                    "homeaddress.txt"):
        assert dirname in forbidden, dirname
        assert dirname not in hashes, dirname
    assert set(hashes) == {
        "jarvis-daemon.exe", "notes.txt"}
    assert symlinks == []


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
