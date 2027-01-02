"""prod30-a holdouts: boot/state audit, next ring.

Reproduced on 51455b2e first: the linked-state heal
prod29-a gave the toast queue/ledger had not reached
the rest of the profile. A hardlink (the invisible
alias) standing where routines.json, the approvals
inbox, the credentials index or pending-conversation
belongs imported the foreign file's rows and then
wedged every persist against the lock/writer refusal
forever, boot silent for the inbox; router-health,
provider-status and the unknown-UI cache had no
recovery at all, so both link forms (and a FIFO)
imported foreign quarantine/green/learned rows and
wedged persist the same way, losing fresh state on
restart; a linked active-profile pointer refused
every save/switch forever; a linked daemon heartbeat
read a live daemon as dead forever; doctor was silent
over every linked state file except profile.toml.

Fix shape: one shared linked-or-wrong-type recovery
(quarantine the entry itself aside, target/other name
untouched, exactly once, before the per-file lock
that refuses the alias) wired into each store, with
in-memory state re-persisting at its own path and a
boot/persist notice. Plus unseen neighbours: mid-run
link swaps, FIFO forms, editor-encoding salvage on
the newly healed stores, real panel+kernel offline
boot twice over the combined damage, and a hard-killed
child whose heals land exactly once. Synthetic tmp
data only; voice off (TinyASR-only, no whisper), no
PC, no sends, no secrets.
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
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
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


def _fifo(path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("no mkfifo on this platform")
    os.mkfifo(path)


def _corrupt_copies(folder, name):
    return list(folder.glob(name + ".corrupt-*"))


# -- routines: hardlink heals like the symlink form --

def _routines_with_foreign(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    store = RoutineStore(foreign)
    store.record("foreign goal", "browser",
                 [RoutineStep(action="click", target="x")])
    return foreign / "routines.json"


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_routines_heal(tmp_path, kind):
    from friday.human.routines import RoutineStep, RoutineStore
    outside = _routines_with_foreign(tmp_path)
    folder = tmp_path / "mine"
    folder.mkdir()
    _link(kind, outside, folder / "routines.json")
    store = RoutineStore(folder)
    assert store.list() == []
    assert "not a regular file" in store.load_error
    store.record("mine goal", "browser",
                 [RoutineStep(action="click", target="y")])
    again = RoutineStore(folder)
    assert [r.goal_key for r in again.list()] == ["mine goal"]
    assert again.load_error == ""
    assert len(_corrupt_copies(folder, "routines.json")) == 1
    assert b"foreign goal" in outside.read_bytes()
    assert b"mine goal" not in outside.read_bytes()


def test_routines_midrun_hardlink_swap_keeps_memory(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    outside = _routines_with_foreign(tmp_path)
    folder = tmp_path / "mine"
    folder.mkdir()
    store = RoutineStore(folder)
    store.record("mine goal", "browser",
                 [RoutineStep(action="click", target="y")])
    (folder / "routines.json").unlink()
    _link("hardlink", outside, folder / "routines.json")
    # Read refresh heals and re-persists memory; the
    # foreign routine is never adopted.
    assert [r.goal_key for r in store.list()] == ["mine goal"]
    assert "not a regular file" in store.load_error
    store.record("second goal", "browser",
                 [RoutineStep(action="click", target="z")])
    again = RoutineStore(folder)
    assert sorted(r.goal_key for r in again.list()) == [
        "mine goal", "second goal"]
    assert b"second goal" not in outside.read_bytes()


# -- credentials index: hardlink heals, handles survive --

class _Backend:
    def __init__(self):
        self.values = {}

    def get(self, key, username):
        return self.values.get((key, username))

    def set(self, key, username, value):
        self.values[(key, username)] = value

    def delete(self, key, username):
        self.values.pop((key, username), None)


def _broker(backend):
    from friday.profile.credentials import CredentialBroker
    from friday.profile.model import Profile
    return CredentialBroker(
        Profile(user_name="T"), backend=backend)


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_credentials_index_heals(tmp_path, kind):
    backend = _Backend()
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(
        {"handles": [], "attempts": {}}), encoding="utf-8")
    index = tmp_path / "credentials-index.json"
    _link(kind, outside, index)
    broker = _broker(backend)
    broker.attach_index(index)
    assert "not a regular file" in broker.last_error
    broker.store("svc.example", "user1", "fake-value-123")
    again = _broker(backend)
    again.attach_index(index)
    assert len(again.handles()) == 1
    assert len(_corrupt_copies(
        tmp_path, "credentials-index.json")) == 1
    assert b"svc.example" not in outside.read_bytes()


def test_credentials_midrun_hardlink_swap(tmp_path):
    backend = _Backend()
    index = tmp_path / "credentials-index.json"
    broker = _broker(backend)
    broker.attach_index(index)
    broker.store("svc.example", "user1", "fake-value-123")
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(
        {"handles": [], "attempts": {}}), encoding="utf-8")
    index.unlink()
    _link("hardlink", outside, index)
    assert len(broker.handles()) == 1
    assert "not a regular file" in broker.last_error
    again = _broker(backend)
    again.attach_index(index)
    assert len(again.handles()) == 1


# -- router health / provider status / unknown-ui cache --

@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_linked_health_store_heals(tmp_path, kind):
    from friday.router.quota import HealthStore
    path = tmp_path / "router-health.json"
    outside = tmp_path / "outside.json"
    if kind == "fifo":
        _fifo(path)
    else:
        outside.write_text(json.dumps({"foreign|m": {
            "disabled_reason": "retired",
            "disabled_until": 0,
            "opened_at": 1700000000}}), encoding="utf-8")
        _link(kind, outside, path)
    store = HealthStore(state_path=path)
    assert store.breaker("foreign", "m").disabled_reason == ""
    assert "not a regular file" in store.last_error
    store.observe("mine", "m", ok=False, latency_s=0.1,
                  error_kind="key_invalid")
    again = HealthStore(state_path=path)
    assert again.breaker("mine", "m").disabled_reason \
        == "key_invalid"
    assert again.breaker("foreign", "m").disabled_reason == ""
    assert again.last_error == ""
    assert len(_corrupt_copies(
        tmp_path, "router-health.json")) == 1
    if kind != "fifo":
        assert b"mine" not in outside.read_bytes()


def test_health_midrun_link_swap_keeps_breakers(tmp_path):
    from friday.router.quota import HealthStore
    path = tmp_path / "router-health.json"
    store = HealthStore(state_path=path)
    store.observe("mine", "m", ok=False, latency_s=0.1,
                  error_kind="key_invalid")
    assert HealthStore(state_path=path).breaker(
        "mine", "m").disabled_reason == "key_invalid"
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"foreign|m": {
        "disabled_reason": "retired", "disabled_until": 0,
        "opened_at": 1700000000}}), encoding="utf-8")
    path.unlink()
    _link("hardlink", outside, path)
    assert store.breaker("foreign", "m").disabled_reason == ""
    assert store.breaker("mine", "m").disabled_reason \
        == "key_invalid"
    store.observe("other", "m", ok=False, latency_s=0.1,
                  error_kind="retired")
    again = HealthStore(state_path=path)
    assert again.breaker("mine", "m").disabled_reason \
        == "key_invalid"
    assert again.breaker("other", "m").disabled_reason \
        == "retired"
    assert b"other" not in outside.read_bytes()


class _VaultBroker:
    def reattach_if_present(self, *args):
        return None

    def handle_for(self, *args):
        return None


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_linked_provider_status_heals(tmp_path, kind):
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    path = tmp_path / "provider-status.json"
    outside = tmp_path / "outside.json"
    if kind == "fifo":
        _fifo(path)
    else:
        outside.write_text(json.dumps({"nvidia": {
            "state": "green", "checked_at": time.time(),
            "detail": "foreign"}}), encoding="utf-8")
        _link(kind, outside, path)
    vault = KeyVault(ProviderRegistry(), _VaultBroker(),
                     lambda *a: None, state_path=path)
    assert "not a regular file" in vault.last_error
    assert vault.status("nvidia").state != "green"
    vault._persist()
    again = KeyVault(ProviderRegistry(), _VaultBroker(),
                     lambda *a: None, state_path=path)
    assert again.last_error == ""
    assert len(_corrupt_copies(
        tmp_path, "provider-status.json")) == 1
    if kind != "fifo":
        assert b"foreign" in outside.read_bytes()


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_linked_unknown_ui_cache_heals(tmp_path, kind):
    from friday.human.unknown_ui import UnknownUiHook
    path = tmp_path / "unknown-ui-cache.json"
    outside = tmp_path / "outside.json"
    if kind == "fifo":
        _fifo(path)
    else:
        outside.write_text(json.dumps({"foreignkey": {
            "candidate": "ForeignBtn",
            "suggestion": "click it", "sources": [],
            "learned_at": time.time()}}), encoding="utf-8")
        _link(kind, outside, path)
    hook = UnknownUiHook(
        researcher=lambda q: ("mine suggestion", ()),
        cache_path=path)
    assert hook._cache == {}
    assert "not a regular file" in hook.last_load_error
    hook.lookup(title="App", process="app.exe",
                layout_hash="h1", action="click",
                target="Save", labels_seen=["Save", "Cancel"])
    assert hook.last_save_error == ""
    again = UnknownUiHook(cache_path=path)
    assert "foreignkey" not in again._cache
    assert len(_corrupt_copies(
        tmp_path, "unknown-ui-cache.json")) == 1
    if kind != "fifo":
        assert b"ForeignBtn" in outside.read_bytes()


def test_editor_encoding_on_healed_stores(tmp_path):
    # cp1252 / BOM-less UTF-16 state text salvages on
    # the stores that only just learned to heal links.
    from friday.human.unknown_ui import UnknownUiHook
    from friday.router.quota import HealthStore
    health = tmp_path / "router-health.json"
    health.write_bytes(json.dumps({"caf\u00e9|m": {
        "disabled_reason": "retired", "disabled_until": 0,
        "opened_at": 1700000000}},
        ensure_ascii=False).encode("cp1252"))
    store = HealthStore(state_path=health)
    assert store.breaker(
        "caf\u00e9", "m").disabled_reason == "retired"
    cache = tmp_path / "unknown-ui-cache.json"
    cache.write_bytes(json.dumps({"k": {
        "candidate": "caf\u00e9", "suggestion": "x",
        "sources": [], "learned_at": time.time()}},
        ensure_ascii=False).encode("utf-16-le"))
    hook = UnknownUiHook(cache_path=cache)
    assert list(hook._cache) == ["k"]


# -- active-profile pointer: linked no longer wedges --

def _saved_two_profiles(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name="Hal",
                       autonomy_preset="limitless"))
    store.save(Profile(user_name="Foreign",
                       autonomy_preset="limitless"))
    return root


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_active_pointer_heals_on_write(tmp_path, kind):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = _saved_two_profiles(tmp_path)
    pointer = root / "active-profile.txt"
    outside = tmp_path / "outside.txt"
    outside.write_text("folder:foreign\n", encoding="utf-8")
    pointer.unlink()
    _link(kind, outside, pointer)
    store = ProfileStore(root)
    # Boot still refuses to trust the link.
    assert store.active_profile() is None
    assert "link" in store.active_pointer_error \
        or "hardlinked" in store.active_pointer_error \
        or "symlink" in store.active_pointer_error
    # But save/switch recover instead of raising forever.
    store.save(Profile(user_name="Hal",
                       autonomy_preset="limitless"))
    assert "quarantined" in store.active_pointer_error
    assert ProfileStore(root).active_profile() == "hal"
    assert outside.read_text(encoding="utf-8") \
        == "folder:foreign\n"
    assert len(_corrupt_copies(
        root, "active-profile.txt")) == 1
    store.set_active("Foreign")
    assert ProfileStore(root).active_profile() == "foreign"
    assert len(_corrupt_copies(
        root, "active-profile.txt")) == 1


# -- daemon heartbeat + doctor scan --

@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_daemon_heartbeat_heals(tmp_path, kind):
    from friday.daemon.core import _atomic_write_json
    path = tmp_path / "heartbeat.json"
    outside = tmp_path / "outside.json"
    outside.write_text('{"foreign": true}\n', encoding="utf-8")
    _link(kind, outside, path)
    _atomic_write_json(path, {"alive": True})
    assert json.loads(path.read_text(
        encoding="utf-8")) == {"alive": True}
    assert outside.read_text(encoding="utf-8") \
        == '{"foreign": true}\n'
    assert len(_corrupt_copies(tmp_path, "heartbeat.json")) == 1
    _atomic_write_json(path, {"alive": True, "n": 2})
    assert len(_corrupt_copies(tmp_path, "heartbeat.json")) == 1


def test_doctor_flags_linked_state_files(tmp_path):
    from friday.hardening.doctor import _profile_facts
    folder = tmp_path / "hal"
    folder.mkdir()
    (folder / "profile.toml").write_text(
        '[identity]\nuser_name = "Hal"\n'
        'autonomy_preset = "limitless"\n', encoding="utf-8")
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    _link("hardlink", outside, folder / "router-health.json")
    _link("symlink", outside, folder / "routines.json")
    _fifo(folder / "unknown-ui-cache.json")
    facts = _profile_facts(folder)
    notices = facts.get("install", {}).get(
        "degraded_notices", [])
    for name in ("router-health.json", "routines.json",
                 "unknown-ui-cache.json"):
        assert any(name in note and "not a regular file" in note
                   for note in notices), notices
    # Doctor is a read: nothing was moved.
    assert (folder / "router-health.json").exists()
    assert not _corrupt_copies(folder, "router-health.json")


# -- panel: inbox + pending hardlinks, combined boot --

def _panel_root(tmp_path):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    ProfileStore(root).save(Profile(
        user_name="Hal", autonomy_preset="limitless"))
    return root


def _panel(root):
    from friday.api.routes.panel import PanelState
    from friday.profile.store import ProfileStore
    return PanelState(store=ProfileStore(root))


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_inbox_heals_with_notice(tmp_path, kind):
    root = _panel_root(tmp_path)
    panel = _panel(root)
    folder = panel.profile_dir
    assert panel.persist_inbox() is True
    panel.close()
    inbox = folder / "approvals-tasks.json"
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(
        {"tasks": [], "approvals": []}), encoding="utf-8")
    inbox.unlink()
    _link(kind, outside, inbox)
    for boot in (1, 2):
        panel = _panel(root)
        try:
            if boot == 1:
                assert any(
                    "inbox was not a regular file" in note
                    for note in panel.degraded_notices)
            assert panel.persist_inbox() is True
        finally:
            panel.close()
    assert len(_corrupt_copies(
        folder, "approvals-tasks.json")) == 1


def test_inbox_midrun_hardlink_swap_persists(tmp_path):
    root = _panel_root(tmp_path)
    panel = _panel(root)
    try:
        folder = panel.profile_dir
        assert panel.persist_inbox() is True
        outside = tmp_path / "outside.json"
        outside.write_text(json.dumps(
            {"tasks": [], "approvals": []}), encoding="utf-8")
        inbox = folder / "approvals-tasks.json"
        inbox.unlink()
        _link("hardlink", outside, inbox)
        assert panel.persist_inbox() is True
        assert any("inbox was not a regular file" in note
                   for note in panel.degraded_notices)
        assert panel.persist_inbox() is True
    finally:
        panel.close()
    assert len(_corrupt_copies(
        folder, "approvals-tasks.json")) == 1


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_pending_conversation_heals(tmp_path, kind):
    root = _panel_root(tmp_path)
    panel = _panel(root)
    folder = panel.profile_dir
    panel.close()
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"chat": {
        "kind": "clarify", "question": "foreign?",
        "created": time.time(), "intent": "foreign",
        "slots": {}, "needs": [], "ambiguous": "",
        "raw": ""}}), encoding="utf-8")
    pending = folder / "pending-conversation.json"
    if pending.exists():
        pending.unlink()
    _link(kind, outside, pending)
    panel = _panel(root)
    try:
        assert any(
            "pending-conversation.json was not a regular "
            "file" in note for note in panel.degraded_notices)
        assert panel.conversation.pending_view("chat") is None
    finally:
        panel.close()
    assert len(_corrupt_copies(
        folder, "pending-conversation.json")) == 1
    assert b"foreign" in outside.read_bytes()


def test_panel_kernel_offline_boot_twice_combined_damage(
        tmp_path):
    from friday.api.server import _build_kernel
    root = _panel_root(tmp_path)
    panel = _panel(root)
    folder = panel.profile_dir
    assert panel.persist_inbox() is True
    panel.close()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    for name in ("approvals-tasks.json", "routines.json",
                 "router-health.json", "provider-status.json",
                 "unknown-ui-cache.json",
                 "credentials-index.json",
                 "pending-conversation.json"):
        target = folder / name
        if target.exists() or target.is_symlink():
            target.unlink()
        _link("hardlink", outside, target)
    pointer = root / "active-profile.txt"
    outside_pointer = tmp_path / "outside.txt"
    outside_pointer.write_text("folder:foreign\n",
                               encoding="utf-8")
    pointer.unlink()
    _link("hardlink", outside_pointer, pointer)
    for boot in (1, 2):
        panel = _panel(root)
        kernel = None
        try:
            kernel = _build_kernel(panel, panel.memory)
            assert kernel.health().get("status") == "ok"
            assert panel.profile.user_name == "Hal"
            assert panel.profile.is_enabled(
                "voice_listening") is False
            assert panel.persist_inbox() is True
            if boot == 1:
                assert any(
                    "inbox was not a regular file" in note
                    for note in panel.degraded_notices)
                assert any(
                    "pending-conversation" in note
                    for note in panel.degraded_notices)
        finally:
            if kernel is not None:
                kernel.shutdown()
            panel.close()
    for name in ("approvals-tasks.json", "routines.json",
                 "pending-conversation.json"):
        assert len(_corrupt_copies(folder, name)) == 1, name
    assert outside.read_text(encoding="utf-8") == "{}"
    assert "whisper" not in sys.modules


def test_hard_kill_heals_land_exactly_once(tmp_path):
    if os.name != "posix":
        pytest.skip("hard-kill shape is POSIX")
    folder = tmp_path / "profile"
    folder.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    for name in ("routines.json", "router-health.json",
                 "unknown-ui-cache.json"):
        _link("hardlink", outside, folder / name)
    repo = Path(__file__).resolve().parents[2]
    child = (
        "import os, signal, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from pathlib import Path\n"
        "folder = Path(sys.argv[2])\n"
        "from friday.human.routines import (\n"
        "    RoutineStep, RoutineStore)\n"
        "RoutineStore(folder).record(\n"
        "    'mine goal', 'browser',\n"
        "    [RoutineStep(action='click', target='y')])\n"
        "from friday.router.quota import HealthStore\n"
        "HealthStore(state_path=folder / "
        "'router-health.json').observe(\n"
        "    'mine', 'm', ok=False, latency_s=0.1,\n"
        "    error_kind='key_invalid')\n"
        "from friday.human.unknown_ui import UnknownUiHook\n"
        "UnknownUiHook(cache_path=folder / "
        "'unknown-ui-cache.json')\n"
        "sys.stdout.flush()\n"
        "os.kill(os.getpid(), signal.SIGKILL)\n")
    env = dict(os.environ)
    env.update({
        "JARVIS_ALLOW_UNAUTHENTICATED_LOCAL": "1",
        "JARVIS_DRY_RUN": "1",
        "JARVIS_NO_SURFACE": "1",
        "JARVIS_DISABLE_VOICE_AUTOSTART": "1",
    })
    proc = subprocess.run(
        [sys.executable, "-c", child, str(repo), str(folder)],
        env=env, capture_output=True, text=True,
        encoding="utf-8", timeout=120)
    assert proc.returncode == -9, proc.stderr[-2000:]
    for name in ("routines.json", "router-health.json",
                 "unknown-ui-cache.json"):
        assert len(_corrupt_copies(folder, name)) == 1, name
    from friday.human.routines import RoutineStore
    from friday.router.quota import HealthStore
    assert [r.goal_key for r in RoutineStore(folder).list()] \
        == ["mine goal"]
    assert HealthStore(
        state_path=folder / "router-health.json").breaker(
            "mine", "m").disabled_reason == "key_invalid"
    assert outside.read_text(encoding="utf-8") == "{}"


def test_voice_off_tinyasr_only_no_whisper():
    voice_dir = Path(__file__).resolve().parents[2] \
        / "friday" / "voice"
    sources = sorted(voice_dir.glob("*.py"))
    assert sources
    combined = "\n".join(
        path.read_text(encoding="utf-8") for path in sources)
    assert "whisper" not in combined.lower()
    assert (voice_dir / "tinyasr.py").exists()
    assert "whisper" not in sys.modules
