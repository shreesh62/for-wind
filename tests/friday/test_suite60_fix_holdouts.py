"""Suite60 fix holdouts (unseen shapes).

(1) Quarantine failure vs save failure are distinct lanes
(suite60): run66 moved quarantine from clobbering
replace_atomic to no-clobber rename so Windows link-like
entries move at all; the four older refusal tests mocked
replace_atomic and were therefore injecting a save failure
after a successful quarantine, not a quarantine failure.
rename_atomic is now the named quarantine mover beside
replace_atomic. A genuine quarantine rename failure raises
with the original standing in place and callers refuse to
overwrite it; a save failure after a successful quarantine
loses nothing either -- the corrupt bytes stand preserved
at the quarantine name and the next save lands fresh state
beside them.
(2) Duplicate set literals deduped (web_fetch sensitive
tokens, installer top dirs) keep every unique member.
(3) Locale text IO in the prod23/run66 tests names utf-8.
(4) Installer: certifi/cacert.pem.txt is the public CA
bundle's text twin (exact path, content still scanned);
lookalike .pem.txt/.pem.bak key material stays forbidden.

Tmp/fakes only; no PC/network, voice off.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import friday.atomic_io as atomic_io
from friday.atomic_io import quarantine_move, rename_atomic

ROOT = Path(__file__).resolve().parents[2]


# -- (1) rename_atomic: no-clobber mover --------------------

def test_rename_atomic_refuses_standing_destination(tmp_path):
    src = tmp_path / "state.json"
    dst = tmp_path / "state.json.corrupt-x"
    src.write_text("corrupt", encoding="utf-8")
    dst.write_text("sentinel", encoding="utf-8")
    with pytest.raises(FileExistsError):
        rename_atomic(src, dst)
    assert src.read_text(encoding="utf-8") == "corrupt"
    assert dst.read_text(encoding="utf-8") == "sentinel"


def test_rename_atomic_refuses_broken_link_destination(
        tmp_path):
    src = tmp_path / "state.json"
    dst = tmp_path / "state.json.corrupt-x"
    src.write_text("corrupt", encoding="utf-8")
    try:
        os.symlink(tmp_path / "gone", dst)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(FileExistsError):
        rename_atomic(src, dst)
    assert src.read_text(encoding="utf-8") == "corrupt"
    assert dst.is_symlink()


def test_rename_atomic_moves_directory_whole(tmp_path):
    src = tmp_path / "state.json"
    src.mkdir()
    (src / "keep.txt").write_text("keep", encoding="utf-8")
    dst = tmp_path / "state.json.corrupt-x"
    assert rename_atomic(src, dst) == dst
    assert not os.path.lexists(src)
    assert (dst / "keep.txt").read_text(
        encoding="utf-8") == "keep"


def test_rename_atomic_failure_preserves_source(
        tmp_path, monkeypatch):
    src = tmp_path / "state.json"
    dst = tmp_path / "state.json.corrupt-x"
    src.write_text("corrupt", encoding="utf-8")

    def _boom(a, b):
        raise OSError("sharing violation")

    monkeypatch.setattr(atomic_io, "_os_rename", _boom)
    with pytest.raises(OSError):
        rename_atomic(src, dst)
    assert src.read_text(encoding="utf-8") == "corrupt"
    assert not os.path.lexists(dst)


@pytest.mark.parametrize("seam", ["rename_atomic", "_os_rename"])
def test_quarantine_move_failure_preserves_original(
        tmp_path, monkeypatch, seam):
    # Both the named mover seam and the raw rename beneath
    # it: a genuine quarantine failure raises and the
    # corrupt original stands exactly as found, with no
    # quarantine copy conjured beside it.
    path = tmp_path / "state.json"
    blob = '{"x": BROKEN'
    path.write_text(blob, encoding="utf-8")

    def _boom(a, b):
        raise OSError("rename refused by holder")

    monkeypatch.setattr(atomic_io, seam, _boom)
    with pytest.raises(OSError):
        quarantine_move(path)
    assert path.read_text(encoding="utf-8") == blob
    assert list(tmp_path.glob("state.json.corrupt-*")) == []


def _engine(tmp_path):
    from friday.conversation.engine import ConversationEngine
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless",
                      language="hinglish")
    panel = SimpleNamespace(
        profile=profile, gate=ProfileGate(profile),
        operator=None, kill=SimpleNamespace(tripped=False),
        paused=False, profile_dir=tmp_path,
        surface_status="attached",
        memory=SimpleNamespace(
            add_event=lambda *a, **k: None))
    return ConversationEngine(panel)


def test_save_failure_after_quarantine_loses_nothing_pending(
        tmp_path, monkeypatch):
    # The lane the four suite60 tests were actually
    # injecting before the seam fix: quarantine succeeds,
    # the save rename fails. No data loss -- corrupt bytes
    # preserved at the quarantine name, error surfaced,
    # and the next save lands fresh state beside them.
    path = tmp_path / "pending-conversation.json"
    blob = '{"chat": BROKEN'
    path.write_text(blob, encoding="utf-8")
    engine = _engine(tmp_path)
    assert engine.pending_quarantined
    kept = tmp_path / engine.pending_quarantined
    assert kept.read_text(encoding="utf-8") == blob
    assert not path.exists()

    def _boom(src, dst):
        raise OSError("save rename refused")

    monkeypatch.setattr(atomic_io, "replace_atomic", _boom)
    engine._save_pending()
    assert "pending save failed" in engine.last_error
    assert not path.exists()
    assert kept.read_text(encoding="utf-8") == blob
    monkeypatch.undo()
    engine._save_pending()
    assert json.loads(path.read_text(encoding="utf-8")) == {}
    assert kept.read_text(encoding="utf-8") == blob


def test_save_failure_after_quarantine_loses_nothing_routines(
        tmp_path, monkeypatch):
    from friday.human.routines import RoutineStep, RoutineStore
    (tmp_path / "routines.json").write_text(
        "{not json", encoding="utf-8")
    store = RoutineStore(tmp_path)
    assert store.quarantined
    kept = tmp_path / store.quarantined
    assert kept.read_text(encoding="utf-8") == "{not json"

    def _boom(src, dst):
        raise OSError("save rename refused")

    monkeypatch.setattr(atomic_io, "replace_atomic", _boom)
    with pytest.raises(OSError):
        store.record("open calendar app", "files",
                     [RoutineStep(action="open",
                                  target="calendar")])
    assert kept.read_text(encoding="utf-8") == "{not json"
    monkeypatch.undo()
    store.record("open calendar app", "files",
                 [RoutineStep(action="open",
                              target="calendar")])
    assert kept.read_text(encoding="utf-8") == "{not json"
    assert [r.goal_key for r in RoutineStore(tmp_path).list()] \
        == ["open calendar app"]


# -- (2) deduped sets keep every unique member --------------

def test_deduped_sensitive_tokens_all_still_judged():
    from friday.safety.web_fetch import (
        _SENSITIVE_HEADER_TOKENS, _is_sensitive_header)
    for token in ("session", "signal", "discord", "telegram",
                  "whatsapp", "slack", "zoom", "teams",
                  "webex", "keybase"):
        assert token in _SENSITIVE_HEADER_TOKENS, token
        assert _is_sensitive_header(f"X-{token.title()}"), token
        assert _is_sensitive_header(f"X{token.title()}"), token
    for header in ("X-Request-Id", "User-Agent",
                   "Content-Type", "Accept-Language"):
        assert not _is_sensitive_header(header), header


def _installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_suite60",
        ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_deduped_installer_top_dirs_keep_oci():
    module = _installer()
    assert ".oci" in module._FORBIDDEN_SHIPPED_TOP_DIRS
    assert module._forbidden_shipped(
        ("_internal", ".oci", "config"))
    assert module._forbidden_shipped((".oci", "config"))


# -- (3) locale text IO names utf-8 in the fixed files ------

@pytest.mark.parametrize("rel", [
    "tests/friday/test_prod23_a_holdouts.py",
    "tests/friday/test_run66_fix_a_holdouts.py",
    "tests/friday/test_run66_fix_c_holdouts.py",
])
def test_fixed_files_have_no_locale_text_io(rel):
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    bad = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", "")
        keywords = {kw.arg for kw in node.keywords}
        if name in ("read_text", "write_text") \
                and "encoding" not in keywords:
            bad.append((node.lineno, name))
        if name in ("run", "Popen", "check_output") \
                and "text" in keywords \
                and "encoding" not in keywords:
            bad.append((node.lineno, "subprocess-text"))
    assert bad == [], (rel, bad)


# -- (4) installer cacert.pem.txt exact path only -----------

@pytest.mark.parametrize("rel", [
    ("_internal", "certifi", "cacert.pem.txt"),
    ("_internal", "certifi", "cacert.pem"),
    ("certifi", "cacert.pem.txt"),
    ("_internal", "CERTIFI", "CACERT.PEM.TXT"),
    ("notes.txt",),
    ("_internal", "base_library.zip"),
])
def test_cacert_text_twin_allowed_exact_path(rel):
    assert not _installer()._forbidden_shipped(rel), rel


@pytest.mark.parametrize("rel", [
    ("evil.pem.txt",),
    ("certifi", "evil.pem.txt"),
    ("cacert.pem.txt",),
    ("other", "cacert.pem.txt"),
    ("key.pem.bak",),
    ("certifi", "cacert.pem.bak"),
    ("certifi", "cacert.pem.txt.bak"),
    ("certifi", "cacert.key"),
    ("x.pem",),
    ("certifi", "cacert.pem.txt "),
    ("certifi", "cacert.pem.txt:stream"),
    ("a.env.txt",),
    ("a.key.txt",),
])
def test_pem_lookalikes_stay_forbidden(rel):
    assert _installer()._forbidden_shipped(rel), rel


def test_cacert_text_twin_content_still_scanned(
        tmp_path, monkeypatch):
    # Allowed by name is not waved by content: a private
    # key renamed to the certifi text twin is caught by
    # the content scan, while a clean public-bundle-shaped
    # twin is hashed as normal payload.
    module = _installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    bundle = dist / "_internal" / "certifi"
    bundle.mkdir(parents=True)
    key_shape = "-----BEGIN " + "PRIVATE" + " KEY-----\n"
    (bundle / "cacert.pem.txt").write_text(
        key_shape + "Zm9vYmFy\n", encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    hashes, forbidden, symlinks = module._dist_inventory()
    assert "_internal/certifi/cacert.pem.txt" in forbidden
    assert "_internal/certifi/cacert.pem.txt" not in hashes
    assert not symlinks
    (bundle / "cacert.pem.txt").write_text(
        "-----BEGIN " + "CERTIFICATE" + "-----\nZm9v\n",
        encoding="utf-8")
    hashes, forbidden, symlinks = module._dist_inventory()
    assert "_internal/certifi/cacert.pem.txt" in hashes
    assert forbidden == []
