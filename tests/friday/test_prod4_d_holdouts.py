"""Prod4-D latency/security/packaging holdouts (unseen shapes).

Defects reproduced on base 7ffbf443 before fixing:
- redact() quadratic on label-dense long paste: per-match
  whole-tail copy/split/lower + per-span string rebuild
  (96k chars took ~24s; assignments 99k took ~1.8s).
- Conjunction frame leaked the credential token:
  "password and <value>" masked only "and".
- scrubbed_env passed relative PATH entries and script
  PATHEXT extensions to children, and extra_keep could
  resurrect PYTHONPATH into the installer build children.
- Dist scan shipped *.env, .htpasswd, .git-credentials,
  key-material suffixes and assignment secrets in
  .sh/.ps1/.bat/.cmd/.crt payloads; a zero-byte/text
  jarvis-daemon.exe satisfied the distribution gate;
  non-regular dist entries were silently omitted.
Synthetic fixtures only, split literals throughout.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FAKE_VALUE = "Synth" + "eticValue12345"
ASSIGN = "pass" + "word" + "=" + FAKE_VALUE + "\n"


def _build_installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod4d",
        ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pe_bytes(size=1024):
    data = bytearray(size)
    data[0:2] = b"MZ"
    data[0x3C:0x40] = (0x80).to_bytes(4, "little")
    data[0x80:0x84] = b"PE\x00\x00"
    return bytes(data)


# ------------------------------------------------ long-paste latency

def test_redact_label_dense_paste_not_quadratic():
    from friday.secrets_text import redact
    text = "password is hunter2 and token abcdef\n" * 2600
    started = time.perf_counter()
    out = redact(text)
    elapsed = time.perf_counter() - started
    # Base took ~24s here; budget is a ceiling with headroom
    # for a loaded suite, not a fitted number.
    assert elapsed < 5.0, elapsed
    assert "hunter2" not in out
    assert out.count("[redacted]") >= 2600


def test_redact_assignment_dense_paste_fast():
    from friday.secrets_text import redact
    text = ("setting value=12345 enabled=true "
            "name=widget\n" * 9000)
    started = time.perf_counter()
    out = redact(text)
    elapsed = time.perf_counter() - started
    assert elapsed < 3.0, elapsed
    assert out == text  # benign keys stay usable


def test_redact_glued_dense_paste_single_pass():
    from friday.secrets_text import redact
    text = "my passwordhunter2 hai. " * 2000
    started = time.perf_counter()
    out = redact(text)
    elapsed = time.perf_counter() - started
    assert elapsed < 3.0, elapsed
    assert "hunter2" not in out
    assert out.count("[redacted]") == 2000


def test_redact_concurrent_same_verdict():
    from friday.secrets_text import contains_secret, redact
    samples = [
        "password and " + FAKE_VALUE,
        "tokens_out INTEGER",
        "pin code 411 001",
        "otp kal aayega shayad",
        "setting value=12345 enabled=true",
    ] * 20
    with ThreadPoolExecutor(max_workers=8) as pool:
        outs = list(pool.map(redact, samples))
        verdicts = list(pool.map(contains_secret, samples))
    assert outs == [redact(s) for s in samples]
    assert verdicts == [contains_secret(s) for s in samples]


# ------------------------------------------------ secret egress

@pytest.mark.parametrize("text", [
    "password and " + FAKE_VALUE,
    "otp and 731904",
    "password aur " + FAKE_VALUE,
    "secret and moonlight99",
    "token ani abcdef12345",
])
def test_conjunction_trailing_credential_masked(text):
    from friday.secrets_text import contains_secret, redact
    out = redact(text)
    assert contains_secret(text) is True
    assert FAKE_VALUE not in out
    assert "731904" not in out
    assert "moonlight99" not in out
    assert "abcdef12345" not in out


@pytest.mark.parametrize("text", [
    "password and stuff",
    "tokens_out INTEGER",
    "api_key VARCHAR(64)",
    "pin code 411 001",
    "otp kal aayega shayad",
    "password123 naam ki file hai",
    "https://pin.example.com/login",
])
def test_bounded_context_keeps_benign_frames(text):
    from friday.secrets_text import redact
    assert redact(text) == text


def test_ssrf_unseen_spellings_refused():
    from friday.safety.web_fetch import literal_ssrf_refusal
    for url in (
            "http://0x7f000001.nip.io/",
            "http://127.0.0.1.xip.io/",
            "http://[::ffff:7f00:0001]/",
            "http://017700000001/",
            "http://2130706433.nip.io/",
            "https://user:pass@example.com/",
            "http://[64:ff9b::a9fe:a9fe]/",
            "http://[2001:db8::1]/"):
        assert literal_ssrf_refusal(url) is not None, url
    assert literal_ssrf_refusal("https://example.com/") is None


# ------------------------------------------------ subprocess env/spew

def test_scrubbed_env_path_and_pathext_sanitised():
    from friday.bounded_subprocess import scrubbed_env
    env = scrubbed_env(source={
        "PATH": os.pathsep.join(
            [".", "relative/bin", "/usr/bin", "", "/usr/bin"]),
        "PATHEXT": ".PY;.EXE;.JS;.CMD;.VBS",
        "HOME": "/home/x",
    })
    assert env["PATH"] == "/usr/bin"
    assert env["PATHEXT"] == ".EXE;.CMD"


def test_scrubbed_env_extra_keep_cannot_resurrect_code_loading():
    from friday.bounded_subprocess import scrubbed_env
    env = scrubbed_env(
        source={"PATH": "/usr/bin",
                "PYTHONPATH": "/tmp/evil",
                "LD_PRELOAD": "/tmp/evil.so",
                "NODE_OPTIONS": "--require /tmp/evil.js",
                "CARGO_HOME": "/home/x/.cargo"},
        extra_keep=("PYTHONPATH", "LD_PRELOAD",
                    "NODE_OPTIONS", "CARGO_HOME"))
    assert "PYTHONPATH" not in env
    assert "LD_PRELOAD" not in env
    assert "NODE_OPTIONS" not in env
    assert env["CARGO_HOME"] == "/home/x/.cargo"
    # An explicit override value the caller chose still wins.
    env2 = scrubbed_env(
        source={"PATH": "/usr/bin"},
        overrides={"PYTHONPATH": "/opt/chosen"})
    assert env2["PYTHONPATH"] == "/opt/chosen"


def test_bounded_tail_spew_trickle_capped():
    from friday.bounded_subprocess import run_bounded
    code = (
        "import sys\n"
        "for i in range(3000):\n"
        "    sys.stderr.write('x' * 100 + '\\n')\n"
        "    sys.stderr.flush()\n"
        "sys.stderr.write('TAILMARKER\\n')\n")
    started = time.perf_counter()
    result = run_bounded(
        [sys.executable, "-c", code], timeout_s=30,
        max_stderr_chars=4096, stderr_tail=True)
    elapsed = time.perf_counter() - started
    assert result.returncode == 0
    assert result.overflow is True
    assert result.stderr_total > 300_000
    assert len(result.stderr) <= 4096
    assert result.stderr.endswith("TAILMARKER\n")
    assert elapsed < 20.0, elapsed


# ------------------------------------------------ installer dist scan

@pytest.mark.parametrize("name", [
    "prod.env", "backup.env", ".htpasswd",
    ".git-credentials", "key.der", "key.p8",
    "archive.gpg", "key.asc", "vault.age",
    "nested/prod.env", "_internal/.htpasswd",
])
def test_dist_forbidden_names_refused(tmp_path, monkeypatch, name):
    bi = _build_installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    target = dist / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(ASSIGN, encoding="utf-8")
    (dist / "jarvis-daemon.exe").write_bytes(_pe_bytes())
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, symlinks = bi._dist_inventory()
    assert name in forbidden
    assert name not in hashes


@pytest.mark.parametrize("name", [
    "run.ps1", "app.sh", "setup.bat", "setup.cmd",
    "cert.crt", "cert.cer",
])
def test_dist_script_assignment_secret_refused(
        tmp_path, monkeypatch, name):
    bi = _build_installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / name).write_text(ASSIGN, encoding="utf-8")
    (dist / "jarvis-daemon.exe").write_bytes(_pe_bytes())
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, _ = bi._dist_inventory()
    assert name in forbidden
    assert name not in hashes


def test_dist_clean_script_and_panel_still_ship(
        tmp_path, monkeypatch):
    bi = _build_installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / "run.ps1").write_text(
        "Write-Host 'starting'\n", encoding="utf-8")
    (dist / "panel.html").write_text(
        "<label>API key</label><input type=password>\n",
        encoding="utf-8")
    (dist / "jarvis-daemon.exe").write_bytes(_pe_bytes())
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, symlinks = bi._dist_inventory()
    assert forbidden == [] and symlinks == []
    assert set(hashes) == {
        "run.ps1", "panel.html", "jarvis-daemon.exe"}


@pytest.mark.skipif(os.name == "nt", reason="POSIX fifo")
def test_dist_non_regular_entry_refused(tmp_path, monkeypatch):
    bi = _build_installer()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    os.mkfifo(dist / "payload.pipe")
    (dist / "jarvis-daemon.exe").write_bytes(_pe_bytes())
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    hashes, forbidden, _ = bi._dist_inventory()
    assert "payload.pipe" in forbidden
    assert "payload.pipe" not in hashes


def test_pe_executable_honesty(tmp_path):
    bi = _build_installer()
    empty = tmp_path / "empty.exe"
    empty.write_bytes(b"")
    text = tmp_path / "text.exe"
    text.write_bytes(b"not an executable" * 64)
    mz_only = tmp_path / "mz.exe"
    mz_only.write_bytes(b"MZ" + b"\x00" * 1022)
    real = tmp_path / "real.exe"
    real.write_bytes(_pe_bytes())
    assert bi._is_pe_executable(empty) is False
    assert bi._is_pe_executable(text) is False
    assert bi._is_pe_executable(mz_only) is False
    assert bi._is_pe_executable(real) is True
    assert bi._is_pe_executable(tmp_path / "missing.exe") is False


def test_distribution_ok_honest_on_real_tree():
    # GPL components + unsigned installer + placeholder
    # updater key + missing Cargo.lock are real today:
    # distribution_ok must stay False, never faked.
    bi = _build_installer()
    manifest = bi.dry_run()
    assert manifest["distribution_ok"] is False
    assert manifest["warnings"]
    joined = " ".join(manifest["warnings"])
    assert "GPL" in joined
    assert "unsigned" in joined
