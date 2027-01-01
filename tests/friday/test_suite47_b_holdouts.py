"""Suite47 lane B holdouts (unseen shapes).

(1) AuditTrail verify()/entries() on a hardlinked trail or
    a refused interprocess lock must answer honestly
    (False / corrupt marker), never raise the lock's
    OSError and never fall through to an unlocked read;
    record() stays fail-closed.  Removing the alias /
    planted sidecar restores a True verify, proving the
    refusal was the link, not chain corruption.
(2) Explicit utf-8 text I/O semantics: non-ASCII child
    output and file bytes round-trip exactly.
(3) A preview synthesis blocked on a gate (not a sleep)
    deterministically cannot block the first command:
    the command returns while the gate is still closed.
    Voice off, dry-run, no PC.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

import pytest


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


# -- (1) audit hardlink / lock refusal ----------------------

def test_hardlinked_trail_verify_entries_record(tmp_path):
    from friday.repair.core import AuditTrail
    clean = tmp_path / "clean.jsonl"
    trail = AuditTrail(clean)
    trail.record("one")
    trail.record("two")
    assert trail.verify() is True
    before = clean.read_bytes()
    hard = tmp_path / "hard.jsonl"
    os.link(clean, hard)
    # Both names are aliases now: neither verifies, neither
    # presents history, neither accepts an append, and the
    # shared bytes are untouched by every refusal.
    for path in (clean, hard):
        assert AuditTrail(path).verify() is False
        assert AuditTrail(path).entries() == [
            {"event": "corrupt_line"}]
        with pytest.raises((ValueError, OSError)):
            AuditTrail(path).record("three")
    assert clean.read_bytes() == before
    # Removing the alias restores the very same chain.
    hard.unlink()
    assert AuditTrail(clean).verify() is True
    assert [e["event"] for e in AuditTrail(clean).entries()] == [
        "one", "two"]
    AuditTrail(clean).record("three")
    assert AuditTrail(clean).verify() is True


def test_planted_lock_sidecar_refusal_is_false_not_raise(tmp_path):
    from friday.repair.core import AuditTrail
    src = tmp_path / "src.jsonl"
    AuditTrail(src).record("one")
    # A byte copy under a fresh name (single link, no anchor
    # sidecar): unlocked, this chain verifies True, so a
    # False below can only be the lock refusal speaking.
    dst = tmp_path / "dst.jsonl"
    dst.write_bytes(src.read_bytes())
    victim = tmp_path / "victim.txt"
    victim.write_text("victim-bytes", encoding="utf-8")
    sidecar = tmp_path / "dst.jsonl.lock"
    os.link(victim, sidecar)
    before = dst.read_bytes()
    assert AuditTrail(dst).verify() is False
    assert AuditTrail(dst).entries() == [{"event": "corrupt_line"}]
    with pytest.raises(OSError):
        AuditTrail(dst).record("two")
    assert dst.read_bytes() == before
    assert victim.read_text(encoding="utf-8") == "victim-bytes"
    sidecar.unlink()
    assert AuditTrail(dst).verify() is True


def test_symlink_missing_and_directory_trails(tmp_path):
    from friday.repair.core import AuditTrail
    missing = AuditTrail(tmp_path / "nope.jsonl")
    assert missing.verify() is True
    assert missing.entries() == []
    folder = tmp_path / "folder.jsonl"
    folder.mkdir()
    (folder / "keep.txt").write_text("keep", encoding="utf-8")
    # Directory trail (suite57-a, prod20 semantics):
    # quarantined preserved exactly once with a visible
    # recovery notice; the fresh empty chain verifies
    # and accepts appends instead of wedging forever.
    trail = AuditTrail(folder)
    assert "not a regular file" in trail.recovered
    assert trail.verify() is True
    assert trail.entries() == []
    kept = list(tmp_path.glob("folder.jsonl.corrupt-*"))
    assert len(kept) == 1 and kept[0].is_dir()
    assert (kept[0] / "keep.txt").read_text(
        encoding="utf-8") == "keep"
    trail.record("one")
    assert trail.verify() is True
    assert [e["event"] for e in trail.entries()] == ["one"]
    assert len(list(tmp_path.glob(
        "folder.jsonl.corrupt-*"))) == 1
    real = tmp_path / "real.jsonl"
    AuditTrail(real).record("one")
    link = tmp_path / "link.jsonl"
    try:
        os.symlink(real, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert AuditTrail(link).verify() is False
    assert AuditTrail(link).entries() == [{"event": "corrupt_line"}]
    with pytest.raises(ValueError):
        AuditTrail(link).record("two")
    assert AuditTrail(real).verify() is True


# -- (2) explicit utf-8 semantics ---------------------------

def test_utf8_subprocess_and_file_bytes_exact(tmp_path):
    text = "caf\u00e9 \u2014 \u0928\u092e\u0938\u094d\u0924\u0947"
    proc = subprocess.Popen(
        [sys.executable, "-c",
         "import sys; sys.stdout.buffer.write("
         f"{text!r}.encode('utf-8'))"],
        stdout=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace")
    out, _ = proc.communicate(timeout=30)
    assert proc.returncode == 0
    assert out == text
    note = tmp_path / "note.txt"
    note.write_text(text, encoding="utf-8")
    assert note.read_bytes() == text.encode("utf-8")
    assert note.read_text(encoding="utf-8") == text


# -- (3) gated synth never blocks commands ------------------

def test_gated_preview_synth_never_blocks_commands(tmp_path):
    from tests.friday.test_run32_fix_c_holdouts import (
        FakeTTS, client_for, make_panel, wait_played)

    class GatedTTS(FakeTTS):
        def __init__(self):
            super().__init__()
            self.gate = threading.Event()

        def synthesize(self, text):
            self.texts.append(text)
            self.entered.set()
            # Bounded so a regression fails, never hangs.
            self.gate.wait(15)
            return b"\x01\x00" * 8000

    played = []
    tts = GatedTTS()
    panel = make_panel(
        tmp_path, tts,
        lambda audio: played.append(len(audio)) or True)
    out = []

    def preview():
        with client_for(panel) as c:
            out.append(c.post("/api/panel/voice/preview", json={}))

    thread = threading.Thread(target=preview)
    try:
        with client_for(panel) as c:
            assert c.post(
                "/api/panel/command",
                json={"text": "hello jarvis"}).status_code == 200
            thread.start()
            assert tts.entered.wait(5)
            for text, needle in (
                    ("shubh sandhya jarvis", "Shubh sandhya"),
                    ("hello dost", "Hello")):
                started = time.monotonic()
                r = c.post("/api/panel/command",
                           json={"text": text})
                elapsed = time.monotonic() - started
                assert r.status_code == 200, r.text
                assert needle in r.json()["answer"]
                assert elapsed < 1.0, (
                    f"command blocked {elapsed:.2f}s behind "
                    "a gated preview synth")
                # Gate still closed, preview still running,
                # nothing played: proof, not just timing.
                assert not tts.gate.is_set()
                assert thread.is_alive()
                assert played == []
            assert panel.voice.enabled is False
    finally:
        tts.gate.set()
        thread.join(15)
    assert out and out[0].status_code == 200
    assert wait_played(played) == [16000]
