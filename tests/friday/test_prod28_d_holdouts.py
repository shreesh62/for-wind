"""Prod28 lane D holdouts: security + kill/takeover +
executor-verifier, next ring after prod27-d/run70.

Synthetic fixtures only (split literals, no real
secret), no PC, no voice, no sends. CLI/env/stdin
secret frames next shapes, identity/health/financial
stems, SSRF compound labels, shell store refusal,
installer magics/names, verifier false-ok walls, and
kill-switch/stop-all/takeover edge cases (kill-cut
audio never resumes, work spawned during persist is
swept, unknown remainder is incomplete, delivery and
win claims yield to a mid-frame grab). Whisper
absent, TinyASR-only, voice OFF.
"""
import contextlib
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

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
    "deno eval 'const feature = \"{v}\"'",
    "bun -e 'const feature = \"{v}\"'",
    "node -e 'const feature=\"{v}\"'",
    "crystal eval 'feature = \"{v}\"'",
    "sage -c 'feature = \"{v}\"'",
    "nu -c '$env.FEATURE = \"{v}\"'",
    "elvish -c 'set feature = {v}'",
    "elvish -c 'set-env FEATURE {v}'",
    "maxima --batch-string='feature:\"{v}\";'",
    "gap -c 'feature := \"{v}\";'",
    "pass insert -m app\n{v}",
    "gopass insert app\n{v}",
    "echo {v} | mu",
    "echo {v} | abook",
    "echo {v} | todoman",
    "echo {v} | vit",
    "echo {v} | buku",
    "echo {v} | ddgr",
    "echo {v} | googler",
    "echo {v} | w3m",
    "echo {v} | lynx",
    "echo {v} | links",
    "echo {v} | elinks",
    "echo {v} | browsh",
    "echo {v} | chawan",
    "echo {v} | newsboat",
    "echo {v} | codium",
    "echo {v} | zed",
    "echo {v} | diary",
    "echo {v} | surfraw",
    "printf %s {v} | mu",
    "cat <<< {v} | diary",
    "mu <<< {v}",
    "diary <<EOF\n{v}\nEOF",
    "echo {v} |& mutt",
    "echo {v} |& task",
    "echo {v} |& pass",
    "echo {v} |& age",
    "echo {v} |& vim",
    "echo {v} |& nano",
    "echo {v} |& code",
    "echo {v} |& mu",
    "printf %s {v} |& mutt",
    "cat <<< {v} |& mutt",
    "echo {v} |&\r\nmutt",
    "echo {v} \\\r\n|& mutt",
    "mutt <<-EOF\n\t{v}\nEOF",
    "task <<-EOF\n\t{v}\nEOF",
    "mutt < <(echo {v})",
    "task < <(printf %s {v})",
    "echo {v} > >(mutt)",
    "printf %s {v} > >(task)",
    "mutt $(echo {v})",
    "mutt `echo {v}`",
    "task $(printf %s {v})",
    "exec 3<<< {v}",
    "read x <<< {v}",
    "read -r x <<< {v}",
    "echo {v} 2>&1 | mutt",
    "echo {v} 1>&2 | task",
])
def test_cli_stdin_next_masked(form):
    assert _masked(form.format(v=V)), form


@pytest.mark.parametrize('text', [
    "deno eval 'const feature = \"enabled\"'",
    "node -e 'const feature=\"enabled\"'",
    "nu -c '$env.FEATURE = \"enabled\"'",
    "elvish -c 'set feature = enabled'",
    "maxima --batch-string='feature:\"enabled\";'",
    "gap -c 'feature := \"enabled\";'",
    "echo hello | mu",
    "echo hello | diary",
    "echo hello |& mutt",
    "echo hello 2>&1 | mutt",
    "mutt < <(echo hello)",
    "echo hello > >(mutt)",
    "mutt $(echo hello)",
    "read x <<< hello",
    "pass insert -m app\nhello",
    "tool --gstnumber-type demo",
    "gstnumber_type=demo",
    "tool --navvalue-type demo",
    "navvalue_type=demo",
])
def test_cli_stdin_next_benign_clean(text):
    assert _clean(text), text


STEMS = [
    'BIRTHREGISTRATIONNUMBER', 'DEATHREGISTRATIONNUMBER',
    'MARRIAGEREGISTRATIONNUMBER', 'ADOPTIONRECORDNUMBER',
    'CITIZENSHIPNUMBER', 'NATURALIZATIONNUMBER',
    'IMMIGRATIONNUMBER', 'ALIENREGISTRATIONNUMBER',
    'ASYLUMCASENUMBER', 'WORKPERMITNUMBER',
    'RESIDENCEPERMITNUMBER',
    'VEHICLEREGISTRATIONNUMBER', 'CHASSISNUMBER',
    'ENGINENUMBER', 'SIMNUMBER', 'IMEINUMBER',
    'ICCIDNUMBER', 'DEVICEFINGERPRINT',
    'ADVERTISINGIDVALUE', 'BLOODOXYGENLEVEL',
    'OXYGENSATURATION', 'BODYMASSINDEX',
    'TRIGLYCERIDELEVEL', 'BLOODSUGARLEVEL',
    'FASTINGGLUCOSELEVEL', 'CREATININELEVEL',
    'HEMOGLOBINLEVEL', 'TESTOSTERONELEVEL',
    'CORTISOLLEVEL', 'OVULATIONDATE', 'LASTPERIODDATE',
    'PREGNANCYTESTRESULT', 'TUBERCULOSISSTATUS',
    'COVIDTESTRESULT', 'VACCINEDOSEDATE',
    'BLOODDONATIONDATE', 'EYESIGHTPOWER',
    'SPECTACLEPOWER', 'DENTALRECORD', 'DIALYSISSTATUS',
    'CHEMOTHERAPYSTATUS', 'INSULINPUMPSETTING',
    'PACEMAKERSETTING', 'CPAPSETTING',
    'CREDITCARDLIMIT', 'CARDOUTSTANDING',
    'LOANOUTSTANDING', 'PRINCIPALOUTSTANDING',
    'MATURITYAMOUNT', 'SURRENDERVALUE', 'NAVVALUE',
    'UNITSHELD', 'SHARESHELD', 'RENTALDEPOSIT',
    'ADVANCERENT', 'PROPERTYTAXAMOUNT',
    'STAMPDUTYAMOUNT', 'BROKERAGEAMOUNT', 'GSTNUMBER',
    'VATNUMBER', 'EINNUMBER', 'TINNUMBER', 'TANNUMBER',
    'UDYAMNUMBER', 'FSSAINUMBER', 'TRADELICENCENUMBER',
    'MICRCODE', 'LOANACCOUNTNUMBER',
    'DEMATACCOUNTNUMBER', 'TRADINGACCOUNTNUMBER',
    'MUTUALFUNDFOLIONUMBER', 'INSURANCEPOLICYNUMBER',
    'HEALTHPOLICYNUMBER', 'PENSIONACCOUNTNUMBER',
    'UANNUMBER', 'PRANNUMBER', 'DRIVINGLICENCENUMBER',
    'NHSNUMBER', 'MEDICARENUMBER', 'MEDICAIDNUMBER',
    'HEALTHINSURANCENUMBER', 'CLAIMNUMBERVALUE',
    'POLICYHOLDERNAME', 'FOO_GSTNUMBER', 'FOO_NAVVALUE',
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
            ("echo synthetic123 |& mutt ", 3000),
            ("echo synthetic123 | mu ", 3000),
            ("echo hello |& mutt ", 3000),
            ("echo hello | diary ", 3000),
            ("tool --gstnumber synthetic123 ", 4000),
            ("tool --navvalue synthetic123 ", 4000)):
        text = unit * count
        start = time.perf_counter()
        redact(text)
        assert time.perf_counter() - start < 2.0, unit


def test_env_next_stems_blocked_gui_kept():
    from friday.bounded_subprocess import (
        GUI_ENV_KEEP, scrubbed_env)
    keep = ["REQUEST_ID", "BUILD_ID", "CI",
            "CARGO_HOME", "JAVA_HOME", "VIRTUAL_ENV",
            "DISPLAY", "LANG", "TERM", "TZ", "SHELL",
            "USER", "LOGNAME", "XAUTHORITY",
            "ICEAUTHORITY", "WAYLAND_DISPLAY",
            "XDG_RUNTIME_DIR"]
    source = {name: "/tmp/x" for name in STEMS + keep}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(
        source=source,
        extra_keep=STEMS + keep + list(GUI_ENV_KEEP))
    for name in STEMS:
        assert name not in env, name
    for name in keep:
        assert env.get(name) == "/tmp/x", name


def test_redirect_strips_next_headers():
    from friday.safety.web_fetch import _redirect_next
    gone = ["X-" + key.title().replace("_", "-")
            for key in STEMS if not key.startswith("FOO_")]
    gone += ["X-Gst-Number", "X-Nav-Value",
             "X-Blood-Oxygen-Level"]
    keep = ["X-Request-Id", "X-Gstnumberly",
            "Accept", "User-Agent"]
    headers = {name: "v" for name in gone + keep}
    _url, _method, _body, kept = _redirect_next(
        "https://example.com/a", "GET", None, headers,
        302, "https://other.example/b")
    for name in gone:
        assert name not in kept, name
    for name in keep:
        assert name in kept, name


def test_ssrf_compound_next_labels():
    from friday.safety.web_fetch import (
        literal_ssrf_refusal)
    for label in (
            "credential-gateway", "token-broker",
            "secret-registry", "vault-directory",
            "kms-discovery", "identity-sidecar",
            "auth-console", "sso-admin",
            "oauth-management", "ldap-cluster",
            "kerberos-internal", "docker-gateway",
            "etcd-broker", "consul-console",
            "kafka-broker", "redis-cluster",
            "mongo-admin", "postgres-console",
            "mysql-gateway", "elasticsearch-cluster",
            "rabbitmq-management", "minio-console",
            "keycloak-admin", "grafana-internal",
            "prometheus-gateway", "jenkins-console",
            "gitlab-admin", "harbor-registry",
            "argocd-console", "rancher-management",
            "traefik-admin", "envoy-cluster",
            "teleport-gateway", "boundary-console",
            "internal-api", "internal-vault",
            "private-auth", "private-db",
            "admin-console", "admin-api",
            "mgmt-cluster", "mgmt-server",
            "control-api", "cluster-node",
            "backend-service", "intranet-portal",
            "corp-vault", "lan-server",
            "vpn-gateway", "bastion-host"):
        url = f"http://{label}.example.com/"
        assert literal_ssrf_refusal(url), url
    for url in ("https://8.8.8.8/",
                "https://example.com/",
                "https://docs.example.com/vault",
                "https://vault.example.com/",
                "https://auth.example.com/",
                "https://admin.example.com/",
                "https://internal.example.com/",
                "https://gateway.example.com/",
                "https://console.example.com/",
                "https://api.example.com/"):
        assert literal_ssrf_refusal(url) is None, url


def test_launch_linked_store_next_refused(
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
            "comet", "dia", "mullvad", "safari",
            "chrome", "edge", "brave", "enteauth",
            "2fas", "raivo", "yubico", "nitrokey",
            "solokey", "onlykey", "feitian",
            "ledger", "trezor", "exodus", "phantom",
            "rabby", "keplr", "solflare", "argent",
            "trustwallet", "nordvpn", "protonvpn",
            "expressvpn", "surfshark", "windscribe",
            "ivpn", "zerotier", "tailscale",
            "anydesk", "teamviewer", "rustdesk",
            "parsec", "cryptomator", "veracrypt",
            "restic", "borg", "kopia", "rclone",
            "syncthing", "nextcloud", "owncloud",
            "seafile")):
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
        "build_installer_prod28",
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
    for dirname in ("comet", "mullvad", "enteauth",
                    "yubico", "nitrokey", "trezor",
                    "rabby", "keplr", "solflare",
                    "nordvpn", "protonvpn", "anydesk",
                    "teamviewer", "rustdesk",
                    "cryptomator", "veracrypt",
                    "restic", "kopia", "syncthing",
                    "nextcloud"):
        assert bi._forbidden_shipped(
            (dirname, "notes.txt")) or \
            bi._forbidden_shipped((dirname + ".txt",)), \
            dirname
    for name in ("notes.txt", "gstnumber-guide.txt",
                 "navvalue-guide.txt", "schema.sql",
                 "data.csv", "readme.md", "config.json",
                 "settings.yaml"):
        assert not bi._forbidden_shipped(
            tuple(name.split("/"))), name


def test_installer_embedded_next_magics(tmp_path):
    bi = _installer()
    magics = [
        b"Standard ACE DB",
        b"RPA-3.0",
        b"Kaydara FBX Binary",
        b"otpauth://totp/example",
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


@pytest.mark.parametrize('haystack,expect', [
    ("enter code to continue", "continue"),
    ("check your email to verify", "verify"),
    ("insufficient funds", "funds"),
    ("limit exceeded", "limit"),
    ("quota exceeded", "quota"),
    ("rate limited", "rate"),
    ("try again later", "later"),
    ("maintenance mode", "maintenance"),
    ("connection lost", "connection"),
    ("recipient not found", "recipient"),
    ("account locked", "account"),
    ("account suspended", "account"),
    ("invalid credentials", "credentials"),
    ("wrong password", "password"),
    ("bot detected", "bot"),
    ("security check", "security"),
    ("message seems sent", "sent"),
    ("message appears sent", "sent"),
    ("message looks sent", "sent"),
    ("message draft saved", "message"),
    ("message scheduled", "message"),
    ("payment scheduled", "payment"),
    ("order placed payment pending", "order"),
    ("message sent notification not shown", "sent"),
    ("sent folder empty", "sent"),
])
def test_verifier_false_ok_wall_next(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is False, \
        (haystack, expect)


@pytest.mark.parametrize('haystack,expect', [
    ("message sent successfully", "sent"),
    ("otp verified, message sent", "sent"),
    ("error resolved, message sent", "sent"),
    ("warning dismissed, upload complete", "complete"),
    ("popup closed, message sent", "sent"),
    ("sign-in completed, message sent", "sent"),
    ("session restored, message sent", "sent"),
    ("account unlocked, message sent", "sent"),
    ("return pickup scheduled for tomorrow", "pickup"),
    ("refund initiated", "refund"),
    ("payment completed successfully", "completed"),
    ("message delivered", "delivered"),
    ("upload complete", "complete"),
])
def test_verifier_true_ok_kept(haystack, expect):
    from friday.human.executor import _expect_scan
    assert _expect_scan(haystack, expect) is True, \
        (haystack, expect)


@pytest.mark.parametrize('text', [
    "insufficient funds", "limit exceeded",
    "rate limited", "try again later",
    "maintenance mode", "connection lost",
    "recipient not found", "account locked",
    "invalid credentials", "wrong password",
    "bot detected", "security check",
    "enter code to continue",
    "check your email to verify",
    "message scheduled", "draft saved",
    "message seems sent",
])
def test_failure_evidence_wall_next(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is True, text


@pytest.mark.parametrize('text', [
    "sent successfully", "no error",
    "error resolved", "warning dismissed",
    "security check passed", "rate limit lifted",
    "account unlocked", "refund initiated",
    "return pickup scheduled",
])
def test_failure_evidence_benign_kept(text):
    from friday.human.executor import _failure_evidence
    assert _failure_evidence(text) is False, text


# ------------------------------------------------- kill / takeover

def _speaker(played, gate=None, block_on=None):
    from friday.voice.streaming import InterruptibleSpeaker

    def play(audio, stop, tag=None):
        played.append((audio, tag))
        if gate is not None and audio == block_on:
            gate.wait(3)
    return InterruptibleSpeaker(
        synthesize=lambda x: x, play=play)


def test_kill_cut_audio_never_resumes():
    from friday.kill_control import begin_kill
    played, gate = [], threading.Event()
    speaker = _speaker(played, gate, b"reply-one")
    speaker.say(b"reply-one")
    time.sleep(0.1)
    speaker.say(b"reply-two")
    switch = SimpleNamespace(
        tripped=False, last_persist_error="",
        trip=lambda: setattr(switch, "tripped", True) or True)
    panel = SimpleNamespace(
        kill=switch, orb_state=None,
        voice_loop=SimpleNamespace(speaker=speaker))
    assert begin_kill(panel)["tripped"] is True
    gate.set()
    assert speaker.wait_idle(3)
    assert speaker.maybe_resume() is False
    assert speaker.wait_idle(3)
    assert played == [(b"reply-one", None)]
    speaker.shutdown()


def test_barge_cut_still_resumes():
    played, gate = [], threading.Event()
    speaker = _speaker(played, gate, b"reply-one")
    speaker.say(b"reply-one")
    time.sleep(0.1)
    speaker.say(b"reply-two")
    speaker.interrupt()          # false interruption
    gate.set()
    assert speaker.maybe_resume() is True
    assert speaker.wait_idle(3)
    assert (b"reply-two", None) in played
    speaker.shutdown()


def test_preview_cancel_single_interrupt_keeps_new_preview():
    from friday.voice.preview import (
        cancel_preview, preview_coordinator,
        speaker_interrupt)
    played, gate = [], threading.Event()
    speaker = _speaker(played, gate, b"reply-one")
    panel = SimpleNamespace(
        voice_loop=SimpleNamespace(speaker=speaker))
    coord = preview_coordinator(panel)

    def hook():
        # The stored selective interrupt drops the old
        # preview; a racing newer preview enqueues
        # right after it, inside the same cancel.
        speaker.interrupt_tag("preview")
        speaker.say(b"new-greeting", tag="preview")

    token = coord.begin(interrupt=hook)
    speaker.say(b"reply-one")
    time.sleep(0.1)
    speaker.say(b"old-greeting", tag="preview")
    coord.finish(token, playing=True)
    assert cancel_preview(
        panel, interrupt=speaker_interrupt(panel)) is True
    gate.set()
    assert speaker.wait_idle(3)
    assert (b"new-greeting", "preview") in played
    assert (b"old-greeting", "preview") not in played
    speaker.shutdown()


def test_finish_kill_sweeps_task_created_during_persist():
    from friday.kill_control import finish_kill
    from friday.overlay.progress import ProgressTracker
    tracker = ProgressTracker()
    tracker.create_task("alpha", task_id="alpha1")
    tasks = {"alpha1": SimpleNamespace(
        id="alpha1", status="running", result="")}
    persists = []

    def persist():
        persists.append(True)
        if len(persists) == 1:
            tasks["beta1"] = SimpleNamespace(
                id="beta1", status="queued", result="")
            tracker.create_task("beta", task_id="beta1")
        return True

    panel = SimpleNamespace(
        tasks=tasks, progress=tracker,
        task_ledger=SimpleNamespace(
            record=lambda *a: None),
        persist_inbox=persist, cursor=None,
        voice_loop=None, _inbox_lock=threading.RLock())
    verdict = finish_kill(panel, {"errors": []})
    assert tasks["alpha1"].status == "killed"
    assert tasks["beta1"].status == "killed"
    assert tracker.active_count() == 0
    assert len(persists) >= 2
    assert verdict["cleanup_errors"] == []


def test_finish_kill_unknown_remainder_is_incomplete():
    from friday.kill_control import finish_kill
    tasks = {"run1": SimpleNamespace(
        id="run1", status="running", result="")}

    def boom():
        raise RuntimeError("counter unreadable")

    progress = SimpleNamespace(
        kill_all_active=lambda: 0,
        task_error=lambda *a, **k: None,
        active_count=boom)
    panel = SimpleNamespace(
        tasks=tasks, progress=progress,
        task_ledger=SimpleNamespace(
            record=lambda *a: None),
        persist_inbox=lambda: True, cursor=None,
        voice_loop=None, _inbox_lock=threading.RLock())
    verdict = finish_kill(panel, {"errors": []})
    assert tasks["run1"].status == "killed"
    assert any("remained" in e
               for e in verdict["cleanup_errors"])


def _realtime(perceive, *, user_active=None, killed=None,
              deadline_s=60, backend=None, intent=None):
    from friday.human.realtime import (
        Intent, RealtimeLoop, RecordingBackend)
    backend = backend or RecordingBackend()
    policy = SimpleNamespace(
        decide=lambda frame: intent or Intent(
            keys=("w",), mouse=(10, 20), click=True))
    clock = {"t": 0.0}
    loop = RealtimeLoop(
        perceive=lambda: perceive(clock), backend=backend,
        policy=policy, deadline_s=deadline_s,
        clock=lambda: clock["t"], sleep=lambda s: None,
        user_active=user_active, killed=killed,
        max_frames=5)
    return loop, backend, clock


def test_realtime_won_after_takeover_not_ok():
    state = {"user": False}

    def perceive(clock):
        clock["t"] += 0.5
        state["user"] = True
        return {"t": clock["t"], "won": True}

    loop, backend, _ = _realtime(
        perceive, user_active=lambda: state["user"])
    result = loop.run()
    assert result.ok is False
    assert result.yielded is True
    assert backend.events == []


def test_realtime_won_after_kill_not_ok():
    state = {"killed": False}

    def perceive(clock):
        clock["t"] += 0.5
        state["killed"] = True
        return {"t": clock["t"], "won": True}

    loop, backend, _ = _realtime(
        perceive, killed=lambda: state["killed"])
    result = loop.run()
    assert result.ok is False
    assert backend.events == []


def test_realtime_won_after_deadline_not_ok():
    def perceive(clock):
        clock["t"] += 5.0
        return {"t": clock["t"], "won": True}

    loop, backend, _ = _realtime(perceive, deadline_s=1.0)
    result = loop.run()
    assert result.ok is False
    assert backend.events == []


def test_realtime_grab_during_key_down_stops_rest():
    from friday.human.realtime import (
        Intent, RecordingBackend)
    state = {"user": False}
    backend = RecordingBackend(
        on_key_down=lambda key: state.update(user=True))

    def perceive(clock):
        clock["t"] += 0.01
        return {"t": clock["t"], "score": 0.5}

    loop, backend, _ = _realtime(
        perceive, user_active=lambda: state["user"],
        backend=backend,
        intent=Intent(keys=("a", "w"), mouse=(10, 20),
                      click=True))
    result = loop.run()
    assert result.yielded is True
    assert ("key_down", "a") in backend.events
    assert ("key_down", "w") not in backend.events
    assert not any(e[0] in ("move", "button_down")
                   for e in backend.events)
    assert backend.held_keys == set()
    assert backend.buttons_held == set()


def test_realtime_grab_during_move_stops_click():
    from friday.human.realtime import RecordingBackend
    state = {"user": False}
    backend = RecordingBackend(
        on_move=lambda x, y: state.update(user=True))

    def perceive(clock):
        clock["t"] += 0.01
        return {"t": clock["t"], "score": 0.5}

    loop, backend, _ = _realtime(
        perceive, user_active=lambda: state["user"],
        backend=backend)
    result = loop.run()
    assert result.yielded is True
    assert any(e[0] == "move" for e in backend.events)
    assert not any(e[0] == "button_down"
                   for e in backend.events)
    assert backend.held_keys == set()


def test_glide_tracked_pullback_to_start_yields():
    from friday.human.pointer_layout import animate_pointer
    pos = [(0, 0)]
    sets = []

    def set_(pt):
        sets.append(pt)
        pos[0] = pt
        if len(sets) == 3:
            pos[0] = (2, 2)      # hand pulls back to start

    out = animate_pointer(lambda: pos[0], set_, (600, 0),
                          sleeper=lambda s: None,
                          clock=lambda: 0.0)
    assert (600, 0) not in sets
    assert len(sets) <= 4
    assert out == sets


def test_glide_static_getter_still_arrives():
    from friday.human.pointer_layout import animate_pointer
    sets = []
    out = animate_pointer(lambda: (10, 10), sets.append,
                          (400, 300), sleeper=lambda s: None,
                          clock=lambda: 0.0)
    assert out[-1] == (400, 300)


def test_glide_abort_check_raising_yields():
    from friday.human.pointer_layout import animate_pointer
    sets = []

    def abort():
        raise RuntimeError("cancel state unreadable")

    out = animate_pointer(lambda: (0, 0), sets.append,
                          (600, 0), sleeper=lambda s: None,
                          clock=lambda: 0.0, abort=abort)
    assert out == []
    assert sets == []


def _surface(**overrides):
    from friday.human.surfaces import DesktopSurface
    kwargs = dict(
        desktop_factory=lambda: None,
        launcher=lambda target, argument="",
        approved_target=None: "opened",
        window_lister=lambda: [],
        sleeper=lambda seconds: None,
        clock=lambda: 100.0,
        pointer_guard_factory=lambda **kw:
        contextlib.nullcontext(SimpleNamespace(
            evidence="pointer restored")),
        desktop_awareness_enabled=False)
    kwargs.update(overrides)
    return DesktopSurface(**kwargs)


def _named_not_delivered():
    from friday.human import surfaces as surf
    name = min(surf._NOT_DELIVERED_EXC)
    return type(name, (Exception,), {})()


def test_dispatch_cancel_during_slow_rung_stops_all():
    from friday.human.surfaces import TaskCancelled
    surface = _surface()
    calls = []
    state = {"cancelled": False}
    surface.set_cancel_check(lambda: state["cancelled"])

    def slow_invoke():
        calls.append("invoke")
        state["cancelled"] = True
        raise _named_not_delivered()

    ctrl = SimpleNamespace(
        invoke=slow_invoke,
        click_input=lambda: calls.append("click_input"),
        select=lambda: calls.append("select"))
    with pytest.raises(TaskCancelled):
        surface._dispatch_activation(
            ctrl, ("invoke", "click_input", "select"))
    assert calls == ["invoke"]


def test_dispatch_takeover_keeps_pointer_free_rung():
    surface = _surface()
    calls = []
    active = {"user": False}

    def slow_invoke():
        calls.append("invoke")
        active["user"] = True
        raise _named_not_delivered()

    ctrl = SimpleNamespace(
        invoke=slow_invoke,
        click_input=lambda: calls.append("click_input"),
        select=lambda: calls.append("select"))
    surface._active_pointer_guard = SimpleNamespace(
        user_moved_now=lambda: active["user"],
        yielded=False, expect=lambda pt: None)
    acted = surface._dispatch_activation(
        ctrl, ("invoke", "click_input", "select"))
    assert acted is True
    assert calls == ["invoke", "select"]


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
