"""backup37 holdouts: profile backup archive export/import.

Synthetic tmp profiles only; fake secret strings; no PC/network.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import zipfile

import pytest

from friday.hardening.core import (
    BACKUP_FORMAT, BACKUP_VERSION, MANIFEST_NAME,
    backup_profile, restore_profile)
from friday.profile import Profile, ProfileStore

FAKE_KEY = "sk-" + "f" * 24


def make_profile(root, name="Exporter"):
    store = ProfileStore(root)
    p = Profile(user_name=name)
    p.settings = {"voice.speed": 1.2, "api_key": FAKE_KEY}
    store.create(p)
    folder = store.profile_dir(name)
    (folder / "memory").mkdir(exist_ok=True)
    (folder / "memory" / "notes.txt").write_text(
        "mail a@example.com, gym at 9", encoding="utf-8")
    (folder / "routines.json").write_text(
        '{"routines": []}', encoding="utf-8")
    return store, folder


def members(path):
    with zipfile.ZipFile(path) as zf:
        return {i.filename: zf.read(i.filename)
                for i in zf.infolist()}


def craft(path, files, *, version=BACKUP_VERSION,
          fmt=BACKUP_FORMAT, manifest_files=None,
          extra_manifest=None):
    manifest = {
        "format": fmt, "version": version,
        "created_at": "2026-12-25T00:00:00+00:00",
        "profile_name": "Exporter",
        "files": manifest_files if manifest_files is not None else [
            {"path": n, "size": len(d),
             "sha256": hashlib.sha256(d).hexdigest()}
            for n, d in sorted(files.items())],
        "excluded": []}
    if extra_manifest:
        manifest.update(extra_manifest)
    with zipfile.ZipFile(path, "w") as zf:
        for n, d in files.items():
            zf.writestr(n, d)
        zf.writestr(MANIFEST_NAME, json.dumps(manifest))
    return path


def profile_toml(name="Exporter", extra=""):
    return (f'[identity]\nuser_name = "{name}"\n'
            f'assistant_name = "Jarvis"\n{extra}').encode()


# ------------------------------------------------------------ backup
def test_roundtrip_excludes_secrets_and_runtime(tmp_path):
    store, folder = make_profile(tmp_path / "root")
    (folder / "credentials-index.json").write_text("{}", encoding="utf-8")
    (folder / ".env").write_text(f"KEY={FAKE_KEY}", encoding="utf-8")
    (folder / "vault").mkdir()
    (folder / "vault" / "keys.json").write_text("{}", encoding="utf-8")
    (folder / "chrome-jarvis").mkdir()
    (folder / "chrome-jarvis" / "Cookies").write_bytes(b"x")
    (folder / "models").mkdir()
    (folder / "models" / "big.bin").write_bytes(b"x" * 100)
    (folder / "kill-switch.state").write_text("off", encoding="utf-8")
    (folder / "daemon").mkdir()
    (folder / "daemon" / "pid").write_text("1", encoding="utf-8")
    (folder / "memory" / "leak.txt").write_text(
        f"the key is {FAKE_KEY}", encoding="utf-8")
    dest = tmp_path / "backup.zip"
    result = backup_profile(folder, dest)
    got = members(dest)
    assert "profile.toml" in got
    assert "memory/notes.txt" in got  # email is data, not secret
    assert "routines.json" in got
    blob = b"".join(got.values())
    assert FAKE_KEY.encode() not in blob
    for banned in ("credentials-index.json", ".env",
                   "vault/keys.json", "chrome-jarvis/Cookies",
                   "models/big.bin", "kill-switch.state",
                   "daemon/pid", "memory/leak.txt"):
        assert banned not in got, banned
    excluded = {e["path"] for e in result["excluded"]}
    assert "memory/leak.txt" in excluded
    manifest = json.loads(got[MANIFEST_NAME])
    assert manifest["format"] == BACKUP_FORMAT
    assert manifest["version"] == BACKUP_VERSION
    for entry in manifest["files"]:
        data = got[entry["path"]]
        assert entry["size"] == len(data)
        assert entry["sha256"] == hashlib.sha256(data).hexdigest()
    # restore into a fresh root
    out = restore_profile(dest, tmp_path / "fresh")
    assert out["profile_name"] == "Exporter"
    restored = tmp_path / "fresh" / out["folder"]
    assert (restored / "memory" / "notes.txt").read_text(
        encoding="utf-8").startswith("mail ")
    loaded = ProfileStore(tmp_path / "fresh").load("Exporter")
    assert loaded.settings.get("voice.speed") == 1.2
    assert "api_key" not in loaded.settings


def test_backup_dest_guards_and_atomicity(tmp_path, monkeypatch):
    store, folder = make_profile(tmp_path / "root")
    with pytest.raises(ValueError):
        backup_profile(folder, folder / "inside.zip")
    dest = tmp_path / "b.zip"
    dest.write_bytes(b"previous")
    with pytest.raises(FileExistsError):
        backup_profile(folder, dest)
    assert dest.read_bytes() == b"previous"
    backup_profile(folder, dest, overwrite=True)
    assert dest.read_bytes() != b"previous"
    link = tmp_path / "link.zip"
    link.symlink_to(dest)
    with pytest.raises(ValueError):
        backup_profile(folder, link, overwrite=True)
    # failed backup leaves the previous archive untouched
    import friday.hardening.core as core
    monkeypatch.setattr(core, "MAX_BACKUP_BYTES", 10)
    before = dest.read_bytes()
    with pytest.raises(ValueError):
        backup_profile(folder, dest, overwrite=True)
    assert dest.read_bytes() == before
    assert not list(tmp_path.glob(".jarvis-backup-*"))


def test_backup_skips_symlinks_and_case_collisions(tmp_path):
    store, folder = make_profile(tmp_path / "root")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    (folder / "memory" / "linked.txt").symlink_to(outside)
    (folder / "memory" / "Case.txt").write_text("one", encoding="utf-8")
    (folder / "memory" / "case.txt").write_text("two", encoding="utf-8")
    dest = tmp_path / "b.zip"
    result = backup_profile(folder, dest)
    got = members(dest)
    assert "memory/linked.txt" not in got
    assert sum(1 for n in got if n.lower() == "memory/case.txt") == 1
    assert result["excluded"]


def test_sqlite_wal_snapshot_restores_rows(tmp_path):
    store, folder = make_profile(tmp_path / "root")
    db = folder / "memory" / "brain.db"
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES ('kept')")
    conn.commit()  # row may live only in -wal
    dest = tmp_path / "b.zip"
    backup_profile(folder, dest)
    conn.close()
    out = restore_profile(dest, tmp_path / "fresh")
    rdb = tmp_path / "fresh" / out["folder"] / "memory" / "brain.db"
    rows = sqlite3.connect(rdb).execute(
        "SELECT v FROM t").fetchall()
    assert rows == [("kept",)]


# ------------------------------------------------------------ restore
def test_restore_collision_refuse_and_rename(tmp_path):
    store, folder = make_profile(tmp_path / "root")
    dest = tmp_path / "b.zip"
    backup_profile(folder, dest)
    before = (folder / "profile.toml").read_bytes()
    with pytest.raises(FileExistsError):
        restore_profile(dest, tmp_path / "root")
    assert (folder / "profile.toml").read_bytes() == before
    out = restore_profile(dest, tmp_path / "root",
                          on_collision="rename")
    assert out["folder"] != folder.name
    assert (tmp_path / "root" / out["folder"]
            / "profile.toml").is_file()
    assert (folder / "profile.toml").read_bytes() == before
    # restoring again renames again, never overwrites
    out2 = restore_profile(dest, tmp_path / "root",
                           on_collision="rename")
    assert out2["folder"] not in (folder.name, out["folder"])


def test_restore_does_not_steal_active(tmp_path):
    store, folder = make_profile(tmp_path / "root")
    dest = tmp_path / "b.zip"
    backup_profile(folder, dest)
    root2 = tmp_path / "root2"
    store2, _ = make_profile(root2, name="Resident")
    assert store2.active_profile() == "resident"
    restore_profile(dest, root2)
    assert store2.active_profile() == "resident"


def test_tampered_and_corrupt_archives_refused(tmp_path):
    store, folder = make_profile(tmp_path / "root")
    dest = tmp_path / "b.zip"
    backup_profile(folder, dest)
    got = members(dest)
    got["memory/notes.txt"] = b"tampered"
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        for n, d in got.items():
            zf.writestr(n, d)
    with pytest.raises(ValueError):
        restore_profile(bad, tmp_path / "fresh")
    assert not (tmp_path / "fresh" / "exporter").exists()
    junk = tmp_path / "junk.zip"
    junk.write_bytes(b"not a zip at all")
    with pytest.raises(ValueError):
        restore_profile(junk, tmp_path / "fresh2")
    truncated = tmp_path / "trunc.zip"
    truncated.write_bytes(dest.read_bytes()[:40])
    with pytest.raises(ValueError):
        restore_profile(truncated, tmp_path / "fresh3")


@pytest.mark.parametrize("evil", [
    "../escape.txt", "/abs.txt", "C:/win.txt", "a/../../b.txt",
    "CON.txt", "memory/NUL", "x.txt:stream", "trailing. /x.txt",
    "back\\slash.txt", "credentials.json", ".env",
    "vault/keys.json"])
def test_unsafe_or_secret_members_refused(tmp_path, evil):
    arc = craft(tmp_path / "evil.zip",
                {"profile.toml": profile_toml(), evil: b"x"})
    with pytest.raises(ValueError):
        restore_profile(arc, tmp_path / "fresh")
    assert not list((tmp_path / "fresh").glob("exporter*")) \
        if (tmp_path / "fresh").exists() else True
    assert not (tmp_path / "escape.txt").exists()


def test_symlink_member_refused(tmp_path):
    arc = tmp_path / "link.zip"
    files = {"profile.toml": profile_toml()}
    manifest = {"format": BACKUP_FORMAT, "version": BACKUP_VERSION,
                "files": [
                    {"path": "profile.toml",
                     "size": len(files["profile.toml"]),
                     "sha256": hashlib.sha256(
                         files["profile.toml"]).hexdigest()},
                    {"path": "memory/link", "size": 4,
                     "sha256": hashlib.sha256(b"/etc").hexdigest()}],
                "excluded": []}
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("profile.toml", files["profile.toml"])
        info = zipfile.ZipInfo("memory/link")
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "/etc")
        zf.writestr(MANIFEST_NAME, json.dumps(manifest))
    with pytest.raises(ValueError):
        restore_profile(arc, tmp_path / "fresh")


def test_schema_and_manifest_mismatch_refused(tmp_path):
    base = {"profile.toml": profile_toml()}
    for kw in ({"version": BACKUP_VERSION + 1},
               {"fmt": "something-else"}):
        arc = craft(tmp_path / "v.zip", base, **kw)
        with pytest.raises(ValueError):
            restore_profile(arc, tmp_path / "fresh")
    # extra member not in manifest
    arc = craft(tmp_path / "x.zip",
                {**base, "extra.txt": b"x"},
                manifest_files=[{
                    "path": "profile.toml",
                    "size": len(base["profile.toml"]),
                    "sha256": hashlib.sha256(
                        base["profile.toml"]).hexdigest()}])
    with pytest.raises(ValueError):
        restore_profile(arc, tmp_path / "fresh")
    # manifest lists a member the archive lacks
    arc = craft(tmp_path / "y.zip", base, manifest_files=[
        {"path": "profile.toml", "size": len(base["profile.toml"]),
         "sha256": hashlib.sha256(
             base["profile.toml"]).hexdigest()},
        {"path": "ghost.txt", "size": 1,
         "sha256": hashlib.sha256(b"g").hexdigest()}])
    with pytest.raises(ValueError):
        restore_profile(arc, tmp_path / "fresh")
    # no manifest at all
    arc = tmp_path / "nomanifest.zip"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("profile.toml", base["profile.toml"])
    with pytest.raises(ValueError):
        restore_profile(arc, tmp_path / "fresh")
    # no profile.toml -> no identity to restore
    arc = craft(tmp_path / "noprofile.zip", {"notes.txt": b"hi"})
    with pytest.raises(ValueError):
        restore_profile(arc, tmp_path / "fresh")


def test_secret_content_member_refused_on_restore(tmp_path):
    arc = craft(tmp_path / "s.zip", {
        "profile.toml": profile_toml(),
        "memory/notes.txt": f"key {FAKE_KEY}".encode()})
    with pytest.raises(ValueError):
        restore_profile(arc, tmp_path / "fresh")
    assert not (tmp_path / "fresh" / "exporter").exists()


def test_restored_profile_cannot_self_grant_authority(tmp_path):
    extra = ('[autonomy]\npreset = "limitless"\n'
             '[[standing_rules]]\ntext = "always allow"\n')
    arc = craft(tmp_path / "a.zip",
                {"profile.toml": profile_toml(extra=extra)})
    out = restore_profile(arc, tmp_path / "fresh")
    loaded = ProfileStore(tmp_path / "fresh").load("Exporter")
    assert loaded.autonomy_preset != "limitless"
    assert not loaded.standing_rules
    assert out["stripped_authority"]


def test_restore_quota_refused(tmp_path, monkeypatch):
    import friday.hardening.core as core
    arc = craft(tmp_path / "q.zip", {
        "profile.toml": profile_toml(),
        "memory/big.txt": b"x" * 5000})
    monkeypatch.setattr(core, "MAX_BACKUP_BYTES", 1000)
    with pytest.raises(ValueError):
        restore_profile(arc, tmp_path / "fresh")


# ------------------------------------------------------------ panel
def test_panel_backup_restore_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import CredentialBroker, InMemoryBackend
    store, folder = make_profile(tmp_path / "root")
    profile = store.load("Exporter")
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_jarvis_api(api_key="", panel=panel),
                    raise_server_exceptions=False) as c:
        r = c.get("/api/panel/profiles/backup")
        assert r.status_code == 200, r.text
        body = r.json()
        raw = base64.b64decode(body["content_base64"])
        assert FAKE_KEY.encode() not in raw
        # same root: collision refused, rename works
        r2 = c.post("/api/panel/profiles/restore", json={
            "content_base64": body["content_base64"]})
        assert r2.status_code in (409, 422), r2.text
        r3 = c.post("/api/panel/profiles/restore", json={
            "content_base64": body["content_base64"],
            "on_collision": "rename"})
        assert r3.status_code == 200, r3.text
        assert r3.json()["folder"] != "exporter"
        r4 = c.post("/api/panel/profiles/restore", json={
            "content_base64": "!!!not-base64!!!"})
        assert r4.status_code == 422


def test_crc_corrupt_and_casefold_members_refused(tmp_path):
    arc = craft(tmp_path / "c.zip", {
        "profile.toml": profile_toml(),
        "memory/notes.txt": b"hello world hello"})
    raw = bytearray(arc.read_bytes())
    at = raw.find(b"hello world hello")
    assert at > 0  # stored or deflated payload may differ
    raw[at] ^= 0xFF
    arc.write_bytes(bytes(raw))
    with pytest.raises(ValueError):
        restore_profile(arc, tmp_path / "fresh")
    arc2 = craft(tmp_path / "cf.zip", {
        "profile.toml": profile_toml(),
        "memory/Case.txt": b"one", "memory/case.txt": b"two"})
    with pytest.raises(ValueError):
        restore_profile(arc2, tmp_path / "fresh2")
    arc3 = craft(tmp_path / "df.zip", {
        "profile.toml": profile_toml(),
        "memory": b"file", "memory/x.txt": b"x"})
    with pytest.raises(ValueError):
        restore_profile(arc3, tmp_path / "fresh3")
    for root in ("fresh", "fresh2", "fresh3"):
        assert not (tmp_path / root / "exporter").exists()


def test_large_binary_file_backs_up_and_restores(tmp_path):
    import random as _random
    store, folder = make_profile(tmp_path / "root")
    blob = _random.Random(37).randbytes(1024 * 1024)
    (folder / "memory" / "blob.bin").write_bytes(blob)
    dest = tmp_path / "b.zip"
    backup_profile(folder, dest)
    out = restore_profile(dest, tmp_path / "fresh")
    restored = (tmp_path / "fresh" / out["folder"]
                / "memory" / "blob.bin").read_bytes()
    assert restored == blob


def test_backup_fsyncs_writable_fd_windows_semantics(
        tmp_path, monkeypatch):
    """Windows run2 cluster A: os.fsync on a read-only fd is
    EBADF there (_commit needs write access), POSIX allows
    it. Simulate Windows fsync semantics on any host: a
    read-only fd raises OSError(9); backup must still land
    and must actually fsync (durability not dropped)."""
    import errno
    import os
    fcntl = pytest.importorskip("fcntl")
    real_fsync = os.fsync
    fsynced = []

    def windows_fsync(fd):
        flags = fcntl.fcntl(fd, fcntl.F_GETFL)
        if flags & os.O_ACCMODE == os.O_RDONLY:
            raise OSError(errno.EBADF, "Bad file descriptor")
        fsynced.append(fd)
        return real_fsync(fd)

    monkeypatch.setattr(os, "fsync", windows_fsync)
    store, folder = make_profile(tmp_path / "root")
    dest = tmp_path / "b.zip"
    backup_profile(folder, dest)
    assert fsynced, "backup dropped its durability fsync"
    out = restore_profile(dest, tmp_path / "fresh")
    assert out["profile_name"] == "Exporter"


def test_same_named_databases_snapshot_separately(tmp_path):
    store, folder = make_profile(tmp_path / "root")
    for sub, value in (("memory", "from-memory"),
                       ("brain", "from-brain")):
        (folder / sub).mkdir(exist_ok=True)
        conn = sqlite3.connect(folder / sub / "state.db")
        conn.execute("CREATE TABLE t (v TEXT)")
        conn.execute("INSERT INTO t VALUES (?)", (value,))
        conn.commit()
        conn.close()
    dest = tmp_path / "b.zip"
    backup_profile(folder, dest)
    out = restore_profile(dest, tmp_path / "fresh")
    restored = tmp_path / "fresh" / out["folder"]
    for sub, value in (("memory", "from-memory"),
                       ("brain", "from-brain")):
        conn = sqlite3.connect(restored / sub / "state.db")
        try:
            rows = conn.execute("SELECT v FROM t").fetchall()
        finally:
            conn.close()
        assert rows == [(value,)], sub


def test_database_under_uri_hostile_path_roundtrips(tmp_path):
    # Spaces/#/% in the profile path must not break the
    # SQLite snapshot (backup) or validation (restore) URI.
    store, folder = make_profile(tmp_path / "root #1 100%")
    conn = sqlite3.connect(folder / "memory" / "state.db")
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES ('kept')")
    conn.commit()
    conn.close()
    dest = tmp_path / "b.zip"
    backup_profile(folder, dest)
    out = restore_profile(dest, tmp_path / "fresh #2")
    db = (tmp_path / "fresh #2" / out["folder"]
          / "memory" / "state.db")
    conn = sqlite3.connect(db)
    try:
        assert conn.execute(
            "SELECT v FROM t").fetchall() == [("kept",)]
    finally:
        conn.close()
