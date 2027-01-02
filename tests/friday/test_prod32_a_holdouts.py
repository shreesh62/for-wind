"""prod32-a holdouts: boot/state audit, next ring.

Reproduced on 12249e83 first: the linked/wrong-type
heal ring had not reached the ownership-proof and
selection state outside the panel sweep. A symlinked/
hardlinked desktop-cleanup-ledger.json or
jarvis-created-files.json imported a foreign file's
entries as ownership proof -- a planted entry naming
a user file with its computable hash made that file
deletable/closable -- and then wedged every save
(symlink) or crashed the mutation on the lock's
hardlink refusal. The registry also kept the entries
before a corrupt tail as proof and imported
wrong-type path/sha identities, unbounded. A linked
legacy browser config.json was followed, silently
choosing a foreign real-Chrome profile/user-data
dir, with setters wedged. A linked heartbeat.json
was followed by readers (a planted fresh "running"
record read as a live daemon and attracted profile
resolution), though the write side already healed.
A linked desktop-inventory.json wedged every
persist. Cloud-queue wrong-type rows already fail
closed and its linked DB already degrades to the
recovered sibling; pinned here as neighbours.

Fix shape: the shared linked/wrong-type quarantine
wired into the cleanup ledger (before its lock),
the created-files registry (plus all-or-nothing
strict validation, capped/editor-encoded read) and
inventory persist; browser config reads refuse a
link as corrupt and setters quarantine it aside;
heartbeat readers refuse a link and profile
resolution ignores linked heartbeat mtimes. Audit
trail + toast queue fail-closed stands. Synthetic
tmp data only; voice off (TinyASR-only, no
whisper), no PC, no sends, no secrets.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv(
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv(
        "JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _link(kind, src, dst):
    try:
        if kind == "symlink":
            os.symlink(src, dst)
        else:
            os.link(src, dst)
    except (OSError, NotImplementedError):
        pytest.skip("links unavailable")


def _corrupt_copies(folder, name):
    return [p for p in Path(folder).glob(name + ".corrupt-*")]


def _surface(registry):
    from friday.human.surfaces import DesktopSurface
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._jarvis_files = {}
    surface._jarvis_registry_path = str(registry)
    surface._jarvis_registry_loaded = False
    surface.last_registry_error = ""
    surface.last_inventory_error = ""
    return surface


# -- cleanup ledger: foreign proof + wedge/crash --

@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_ledger_foreign_proof_refused_and_heals(
        tmp_path, kind):
    from friday.human.desktop_awareness import (
        CleanupLedger, content_sha256)
    victim = tmp_path / "victim.txt"
    victim.write_text("user data", encoding="utf-8")
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({"version": 1, "entries": [
        {"id": "x1", "kind": "file", "state": "open",
         "path": str(victim),
         "sha256": content_sha256("user data")}]}),
        encoding="utf-8")
    ledger_path = tmp_path / "desktop-cleanup-ledger.json"
    _link(kind, foreign, ledger_path)
    for boot in (1, 2):
        ledger = CleanupLedger(str(ledger_path))
        ledger.load()
        assert ledger.file_entry(str(victim)) is None
        if boot == 1:
            assert ledger.corrupt is True
            assert ledger.recovered
            # Mutation no longer wedges/crashes.
            ledger.record_file(
                str(tmp_path / "mine.txt"),
                sha256="a" * 64)
            assert ledger.last_save_error == ""
        assert [e["path"] for e in ledger.entries] == [
            str(tmp_path / "mine.txt")]
    assert len(_corrupt_copies(
        tmp_path, "desktop-cleanup-ledger.json")) == 1
    assert json.loads(foreign.read_text(
        encoding="utf-8"))["entries"][0]["id"] == "x1"
    assert victim.read_text(encoding="utf-8") == "user data"


@pytest.mark.parametrize("shape", ["dir", "fifo", "truncated",
                                   "dupkey", "garbage"])
def test_ledger_damage_heals_exactly_once(tmp_path, shape):
    from friday.human.desktop_awareness import CleanupLedger
    ledger_path = tmp_path / "desktop-cleanup-ledger.json"
    if shape == "dir":
        ledger_path.mkdir()
        (ledger_path / "keep.txt").write_text(
            "keep", encoding="utf-8")
    elif shape == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("no mkfifo on this platform")
        os.mkfifo(ledger_path)
    elif shape == "truncated":
        ledger_path.write_text(
            '{"entries":[{"id":"x"', encoding="utf-8")
    elif shape == "dupkey":
        ledger_path.write_text(
            '{"entries":[],"entries":[{"id":"x",'
            '"kind":"file","state":"open",'
            '"path":"/tmp/victim.txt"}]}', encoding="utf-8")
    else:
        ledger_path.write_bytes(b"\x89not json" * 50)
    for boot in (1, 2):
        ledger = CleanupLedger(str(ledger_path))
        ledger.load()
        assert ledger.entries == [] or boot == 2
        if boot == 1:
            assert ledger.corrupt is True
            ledger.record_file(
                str(tmp_path / "mine.txt"), sha256="b" * 64)
            assert ledger.last_save_error == ""
        assert [e["path"] for e in ledger.entries] == [
            str(tmp_path / "mine.txt")]
    if shape == "dir":
        copies = _corrupt_copies(
            tmp_path, "desktop-cleanup-ledger.json")
        assert len(copies) == 1
        assert (copies[0] / "keep.txt").read_text(
            encoding="utf-8") == "keep"


def test_ledger_midrun_link_swap_refused(tmp_path):
    from friday.human.desktop_awareness import (
        CleanupLedger, content_sha256)
    ledger_path = tmp_path / "desktop-cleanup-ledger.json"
    ledger = CleanupLedger(str(ledger_path))
    ledger.record_file(str(tmp_path / "mine.txt"),
                       sha256="a" * 64)
    # Swap the settled file for a foreign hardlink.
    victim = tmp_path / "victim.txt"
    victim.write_text("user data", encoding="utf-8")
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({"version": 1, "entries": [
        {"id": "x1", "kind": "file", "state": "open",
         "path": str(victim),
         "sha256": content_sha256("user data")}]}),
        encoding="utf-8")
    ledger_path.unlink()
    _link("hardlink", foreign, ledger_path)
    ledger.load()
    assert ledger.file_entry(str(victim)) is None
    assert ledger.corrupt is True


# -- created-files registry --

@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_registry_foreign_proof_refused_and_heals(
        tmp_path, kind):
    from friday.human.desktop_awareness import content_sha256
    victim = tmp_path / "victim.txt"
    victim.write_text("user data", encoding="utf-8")
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({"files": [
        {"path": str(victim),
         "sha256": content_sha256("user data")}]}),
        encoding="utf-8")
    registry = tmp_path / "jarvis-created-files.json"
    _link(kind, foreign, registry)
    for boot in (1, 2):
        surface = _surface(registry)
        surface._load_jarvis_registry()
        assert surface._jarvis_file(str(victim)) is None
        if boot == 1:
            assert "quarantined" in \
                surface.last_registry_error
            surface._jarvis_files = {
                str(tmp_path / "mine.txt").lower(): {
                    "path": str(tmp_path / "mine.txt"),
                    "content": "x", "sha256": "a" * 64}}
            surface._save_jarvis_registry()
            assert surface.last_registry_error == ""
        else:
            assert list(surface._jarvis_files) == [
                str(tmp_path / "mine.txt").lower()]
    assert len(_corrupt_copies(
        tmp_path, "jarvis-created-files.json")) == 1
    assert "victim" in foreign.read_text(encoding="utf-8")


@pytest.mark.parametrize("payload", [
    # Corrupt tail: entries before it are not proof.
    {"files": [{"path": "/tmp/victim.txt",
                "sha256": "a" * 64}, "bogus"]},
    {"files": {"a": 1}},
    {"files": [{"path": 123, "sha256": "a" * 64}]},
    {"files": [{"path": "/tmp/v.txt", "sha256": 42}]},
    {"files": [{"path": "/tmp/v.txt", "sha256": "zz"}]},
    {"files": [{"path": "  ", "sha256": "a" * 64}]},
    {"files": [{"path": "/tmp/V.txt", "sha256": "a" * 64},
               {"path": "/tmp/v.txt", "sha256": "b" * 64}]},
    [{"path": "/tmp/v.txt", "sha256": "a" * 64}],
    {"files": [{"path": "/tmp/v.txt",
                "sha256": "a" * 64}] * 501},
])
def test_registry_wrong_type_shapes_prove_nothing(
        tmp_path, payload):
    registry = tmp_path / "jarvis-created-files.json"
    registry.write_text(json.dumps(payload), encoding="utf-8")
    surface = _surface(registry)
    surface._load_jarvis_registry()
    assert surface._jarvis_files == {}
    assert surface.last_registry_error.startswith(
        "registry load failed:")


@pytest.mark.parametrize("raw", [
    '{"files":[],"files":[{"path":"/tmp/v.txt",'
    '"sha256":"' + "a" * 64 + '"}]}',
    '{"files":[{"path":"/tmp/v.txt"',
    "\x89garbage",
])
def test_registry_corrupt_text_proves_nothing(tmp_path, raw):
    registry = tmp_path / "jarvis-created-files.json"
    registry.write_bytes(raw.encode("utf-8", "ignore")
                         if raw.startswith("\x89")
                         else raw.encode("utf-8"))
    surface = _surface(registry)
    surface._load_jarvis_registry()
    assert surface._jarvis_files == {}
    assert surface.last_registry_error


def test_registry_editor_encoded_and_absent(tmp_path):
    registry = tmp_path / "jarvis-created-files.json"
    surface = _surface(registry)
    surface._load_jarvis_registry()
    assert surface._jarvis_files == {}
    assert surface.last_registry_error == ""
    body = json.dumps({"files": [
        {"path": "/tmp/mine.txt", "sha256": "A" * 64}]})
    registry.write_bytes(
        b"\xef\xbb\xbf" + body.encode("utf-8"))
    surface = _surface(registry)
    surface._load_jarvis_registry()
    assert surface._jarvis_files["/tmp/mine.txt"][
        "sha256"] == "a" * 64
    registry.write_bytes(body.encode("utf-16"))
    surface = _surface(registry)
    surface._load_jarvis_registry()
    assert "/tmp/mine.txt" in surface._jarvis_files


def test_registry_wrong_type_path_heals_on_save(tmp_path):
    registry = tmp_path / "jarvis-created-files.json"
    registry.mkdir()
    (registry / "keep.txt").write_text(
        "keep", encoding="utf-8")
    surface = _surface(registry)
    surface._load_jarvis_registry()
    assert "quarantined" in surface.last_registry_error
    surface._jarvis_files = {"/tmp/mine.txt": {
        "path": "/tmp/mine.txt", "content": "x",
        "sha256": "a" * 64}}
    surface._save_jarvis_registry()
    assert surface.last_registry_error == ""
    assert registry.is_file()
    copies = _corrupt_copies(
        tmp_path, "jarvis-created-files.json")
    assert len(copies) == 1
    assert (copies[0] / "keep.txt").read_text(
        encoding="utf-8") == "keep"


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_inventory_persist_heals(tmp_path, kind):
    from types import SimpleNamespace
    foreign = tmp_path / "foreign.json"
    foreign.write_text('{"keep":1}', encoding="utf-8")
    inventory = tmp_path / "desktop-inventory.json"
    _link(kind, foreign, inventory)
    surface = _surface(tmp_path / "jarvis-created-files.json")
    surface._cleanup_ledger_path = str(
        tmp_path / "desktop-cleanup-ledger.json")
    fake = SimpleNamespace(
        persisted=lambda: {"windows": []})
    surface._persist_inventory(fake)
    assert surface.last_inventory_error == ""
    assert json.loads(inventory.read_text(
        encoding="utf-8")) == {"windows": []}
    assert foreign.read_text(encoding="utf-8") == '{"keep":1}'
    assert len(_corrupt_copies(
        tmp_path, "desktop-inventory.json")) == 1


# -- legacy browser config selection --

@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_browser_config_foreign_selection_refused(
        tmp_path, kind):
    from friday.config.browser_config import (
        get_configured_profile, get_configured_user_data_dir,
        set_configured_profile, set_configured_user_data_dir)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({
        "chrome_profile": "Profile 9",
        "chrome_user_data_dir": "/foreign/User Data"}),
        encoding="utf-8")
    _link(kind, foreign, cfg / "config.json")
    assert get_configured_profile({}, cfg) is None
    assert get_configured_user_data_dir({}, cfg) is None
    # Setter heals instead of wedging; foreign untouched.
    set_configured_profile("Profile 1", {}, cfg)
    assert get_configured_profile({}, cfg) == "Profile 1"
    assert get_configured_user_data_dir({}, cfg) is None
    set_configured_user_data_dir("/mine/User Data", {}, cfg)
    assert get_configured_profile({}, cfg) == "Profile 1"
    assert get_configured_user_data_dir(
        {}, cfg) == "/mine/User Data"
    assert json.loads(foreign.read_text(
        encoding="utf-8"))["chrome_profile"] == "Profile 9"
    assert len(_corrupt_copies(cfg, "config.json")) == 1


def test_browser_config_wrong_type_setter_heals(tmp_path):
    from friday.config.browser_config import (
        get_configured_profile, set_configured_profile)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "config.json").mkdir()
    assert get_configured_profile({}, cfg) is None
    set_configured_profile("Profile 1", {}, cfg)
    assert get_configured_profile({}, cfg) == "Profile 1"


# -- heartbeat readers --

@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_heartbeat_not_a_live_daemon(tmp_path, kind):
    from friday.daemon.__main__ import (
        _heartbeat_assessment, _resolve_state_dir)
    from friday.daemon.core import JarvisDaemon
    root = tmp_path / "profiles"
    live = root / "live" / "daemon"
    planted = root / "planted" / "daemon"
    live.mkdir(parents=True)
    planted.mkdir(parents=True)
    (live / "heartbeat.json").write_text(json.dumps({
        "state": "running",
        "heartbeat_at": time.time() - 60}), encoding="utf-8")
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({
        "state": "running", "heartbeat_at": time.time()}),
        encoding="utf-8")
    _link(kind, foreign, planted / "heartbeat.json")
    assert JarvisDaemon.read_heartbeat(planted) is None
    payload, code, freshness = _heartbeat_assessment(planted)
    assert (code, freshness) == (1, "corrupt")
    assert payload["state"] == "unknown"
    # Profile resolution picks the genuine heartbeat,
    # not the planted link's fresher target mtime.
    resolved, error = _resolve_state_dir("")
    # (env root unset here; use the explicit root form)
    import os as _os
    old = _os.environ.get("JARVIS_PROFILES_ROOT")
    _os.environ["JARVIS_PROFILES_ROOT"] = str(root)
    try:
        resolved, error = _resolve_state_dir("")
    finally:
        if old is None:
            _os.environ.pop("JARVIS_PROFILES_ROOT", None)
        else:
            _os.environ["JARVIS_PROFILES_ROOT"] = old
    assert resolved == live and error == ""


def test_broken_link_heartbeat_is_corrupt_not_absent(
        tmp_path):
    from friday.daemon.__main__ import _heartbeat_assessment
    state = tmp_path / "daemon"
    state.mkdir()
    try:
        os.symlink(tmp_path / "gone.json",
                   state / "heartbeat.json")
    except (OSError, NotImplementedError):
        pytest.skip("links unavailable")
    _payload, code, freshness = _heartbeat_assessment(state)
    assert (code, freshness) == (1, "corrupt")


# -- cloud queue neighbours: rows fail closed, linked DB --

def test_cloudqueue_wrong_type_rows_never_claimed(tmp_path):
    import sqlite3
    from friday.cloudqueue.core import LocalQueue
    queue = LocalQueue(tmp_path)
    queue.enqueue("real goal", idempotency_key="real1")
    queue.close()
    conn = sqlite3.connect(tmp_path / "cloud-queue.db")
    cols = [r[1] for r in conn.execute(
        "PRAGMA table_info(tasks)")]
    now = time.time()

    def insert(**kw):
        row = {c: None for c in cols}
        row.update(kw)
        conn.execute(
            f"INSERT INTO tasks ({','.join(cols)}) VALUES "
            f"({','.join('?' * len(cols))})",
            [row[c] for c in cols])
    insert(key="bad1", goal=123, kind="gui", payload="{}",
           payload_hash="h", status="pending",
           created_at="soon", expires_at="later",
           version="v", attempts=0)
    insert(key="bad2", goal="g2", kind="gui",
           payload="notjson", payload_hash="h",
           status="pending", created_at=now,
           expires_at=now + 9999, version=1, attempts=0)
    insert(key="bad3", goal="g3", kind="gui", payload="{}",
           payload_hash="h", status="weird",
           created_at=now, expires_at=now + 9999,
           version=1, attempts=0)
    insert(key="bad4")
    conn.commit()
    conn.close()
    for boot in (1, 2):
        queue = LocalQueue(tmp_path)
        try:
            claimed = queue.claim_ready_gui()
            keys = [t.idempotency_key for t in claimed] \
                if isinstance(claimed, list) else \
                [claimed.idempotency_key] if claimed else []
            assert all(k == "real1" for k in keys), keys
            statuses = {t.idempotency_key: t.status
                        for t in queue.list()}
            assert statuses["bad1"] == "failed"
            assert statuses["bad4"] == "failed"
        finally:
            queue.close()


# -- offline boot twice + SIGKILL exactly-once --

def test_offline_boot_twice_combined_damage(tmp_path):
    """Ledger + registry + browser config + heartbeat
    all linked at once: two boots, foreign proof never
    imported, heals land exactly once."""
    from friday.config.browser_config import (
        get_configured_profile, set_configured_profile)
    from friday.daemon.core import JarvisDaemon
    from friday.human.desktop_awareness import (
        CleanupLedger, content_sha256)
    victim = tmp_path / "victim.txt"
    victim.write_text("user data", encoding="utf-8")
    sha = content_sha256("user data")
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({
        "version": 1,
        "entries": [{"id": "x1", "kind": "file",
                     "state": "open", "path": str(victim),
                     "sha256": sha}],
        "files": [{"path": str(victim), "sha256": sha}],
        "chrome_profile": "Profile 9",
        "state": "running", "heartbeat_at": time.time()}),
        encoding="utf-8")
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    daemon = tmp_path / "daemon"
    daemon.mkdir()
    targets = [
        tmp_path / "desktop-cleanup-ledger.json",
        tmp_path / "jarvis-created-files.json",
        cfg / "config.json",
        daemon / "heartbeat.json",
    ]
    for target in targets:
        _link("hardlink", foreign, target)
    for boot in (1, 2):
        ledger = CleanupLedger(str(targets[0]))
        ledger.load()
        assert ledger.file_entry(str(victim)) is None
        surface = _surface(targets[1])
        surface._load_jarvis_registry()
        assert surface._jarvis_file(str(victim)) is None
        assert get_configured_profile({}, cfg) is None \
            if boot == 1 else \
            get_configured_profile({}, cfg) == "Profile 1"
        assert JarvisDaemon.read_heartbeat(daemon) is None
        if boot == 1:
            ledger.record_file(str(tmp_path / "mine.txt"),
                               sha256="a" * 64)
            set_configured_profile("Profile 1", {}, cfg)
    for name, folder in (
            ("desktop-cleanup-ledger.json", tmp_path),
            ("jarvis-created-files.json", tmp_path),
            ("config.json", cfg)):
        assert len(_corrupt_copies(folder, name)) == 1, name
    assert victim.read_text(encoding="utf-8") == "user data"
    assert "Profile 9" in foreign.read_text(encoding="utf-8")
    assert "whisper" not in sys.modules


def test_hard_kill_heals_land_exactly_once(tmp_path):
    if os.name != "posix":
        pytest.skip("hard-kill shape is POSIX")
    from friday.human.desktop_awareness import content_sha256
    victim = tmp_path / "victim.txt"
    victim.write_text("user data", encoding="utf-8")
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({
        "version": 1,
        "entries": [{"id": "x1", "kind": "file",
                     "state": "open", "path": str(victim),
                     "sha256": content_sha256("user data")}],
        "files": [{"path": str(victim),
                   "sha256": content_sha256("user data")}],
        "chrome_profile": "Profile 9"}), encoding="utf-8")
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    for target in (
            tmp_path / "desktop-cleanup-ledger.json",
            tmp_path / "jarvis-created-files.json",
            cfg / "config.json"):
        _link("hardlink", foreign, target)
    repo = Path(__file__).resolve().parents[2]
    child = (
        "import os, signal, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from pathlib import Path\n"
        "folder = Path(sys.argv[2])\n"
        "from friday.human.desktop_awareness import (\n"
        "    CleanupLedger)\n"
        "ledger = CleanupLedger(str(\n"
        "    folder / 'desktop-cleanup-ledger.json'))\n"
        "ledger.record_file(str(folder / 'mine.txt'),\n"
        "                   sha256='a' * 64)\n"
        "from friday.config.browser_config import (\n"
        "    set_configured_profile)\n"
        "set_configured_profile(\n"
        "    'Profile 1', {}, folder / 'cfg')\n"
        "print('child-done', flush=True)\n"
        "os.kill(os.getpid(), signal.SIGKILL)\n")
    env = dict(os.environ)
    env.update({
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL": "1",
        "JARVIS_DRY_RUN": "1",
        "JARVIS_NO_SURFACE": "1",
        "JARVIS_DISABLE_VOICE_AUTOSTART": "1",
    })
    proc = subprocess.run(
        [sys.executable, "-c", child, str(repo),
         str(tmp_path)],
        env=env, capture_output=True, text=True,
        encoding="utf-8", timeout=120)
    assert proc.returncode == -9, proc.stderr[-2000:]
    assert "child-done" in proc.stdout
    from friday.config.browser_config import (
        get_configured_profile)
    from friday.human.desktop_awareness import CleanupLedger
    for boot in (1, 2):
        ledger = CleanupLedger(str(
            tmp_path / "desktop-cleanup-ledger.json"))
        ledger.load()
        assert [e["path"] for e in ledger.entries] == [
            str(tmp_path / "mine.txt")]
        assert ledger.file_entry(str(victim)) is None
        surface = _surface(
            tmp_path / "jarvis-created-files.json")
        surface._load_jarvis_registry()
        assert surface._jarvis_file(str(victim)) is None
        assert get_configured_profile(
            {}, cfg) == "Profile 1"
    assert len(_corrupt_copies(
        tmp_path, "desktop-cleanup-ledger.json")) == 1
    assert len(_corrupt_copies(
        tmp_path, "jarvis-created-files.json")) == 1
    assert len(_corrupt_copies(cfg, "config.json")) == 1
    assert victim.read_text(encoding="utf-8") == "user data"


def test_voice_off_tinyasr_only_no_whisper():
    voice_dir = Path(__file__).resolve().parents[2] \
        / "friday" / "voice"
    sources = sorted(voice_dir.glob("*.py"))
    assert sources
    combined = "\n".join(
        path.read_text(encoding="utf-8")
        for path in sources)
    assert "whisper" not in combined.lower()
    assert (voice_dir / "tinyasr.py").exists()
    assert "whisper" not in sys.modules
