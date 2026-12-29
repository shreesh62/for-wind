"""Lane D production final-output holdouts (2026-12-29).

Scope: long-paste latency, SSRF guard consistency, installer
dist secret scan + distribution-gate honesty.  Each test pins
a defect reproduced on fd9d4438 before the fix:

- operator ssrf_refusal passed percent-encoded / ideographic-
  dot / NAT64 / wildcard-DNS loopback spellings that the
  pinned-fetch literal guard refuses, so the shell/desktop
  open lane could be aimed at loopback/metadata;
- a ~4.5k money paste took >20s in parse(): unbounded
  [^.]* spans in semantic arithmetic rescanned to end of
  text from every amount;
- dist secret scan was name-only: a key inside an innocently
  named text file shipped, and --for-distribution could pass
  with no dist tree hashed at all.
"""
import importlib.util
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------- SSRF
@pytest.mark.parametrize("target", [
    "http://%31%32%37.0.0.1/",
    "http://127%2e0.0.1/",
    "http://localhost%2e/",
    "http://metadata%2egoogle%2einternal/",
    "http://127。0。0。1/",
    "http://127．0．0．1/",
    "http://[64:ff9b::a9fe:a9fe]/",
    "http://[64:ff9b::7f00:1]/",
    "http://[::ffff:0:7f00:1]/",
    "http://127.0.0.1.xip.io/",
    "http://127-0-0-1.nip.io/",
])
def test_operator_ssrf_matches_fetch_guard_spellings(target):
    from friday.human.surfaces import ssrf_refusal
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert literal_ssrf_refusal(target), target
    assert ssrf_refusal(target), target


@pytest.mark.parametrize("target", [
    "https://example.com/",
    "https://www.instagram.com/",
    "http://8.8.8.8/",
    "notepad",
    # Operator lane keeps its own path/userinfo policy: a
    # long signed URL and embedded credentials on a public
    # host are the user's browser navigation, not SSRF.
    "https://example.com/" + "a" * 9000,
    "https://user:pass@example.com/account",
])
def test_operator_ssrf_still_allows_public_targets(target):
    from friday.human.surfaces import ssrf_refusal
    assert ssrf_refusal(target) is None


# ------------------------------------------------------- long paste
def test_money_paste_parse_is_not_quadratic():
    from friday.conversation.parser import parse
    parse("open notepad")  # warm pattern caches
    text = "rs 500 and $20 and 10 percent discount " * 115
    started = time.perf_counter()
    parse(text)
    elapsed = time.perf_counter() - started
    # Was >20s on the base; generous ceiling for loaded CI.
    assert elapsed < 5.0, f"money paste parse took {elapsed:.1f}s"


def test_semantic_money_shapes_still_answer():
    from friday.human.arithmetic import semantic_arithmetic
    cases = [
        "10 lakh par 1 percent monthly interest kitna",
        "1180 gst samet hai 18 percent gst alag karo base kitna",
        "30 thousand salary ka saal bhar kitna",
        "ratio 2:3 mein 500 baanto",
    ]
    for text in cases:
        assert semantic_arithmetic(text), text


# -------------------------------------------------------- installer
def _installer_module():
    spec = importlib.util.spec_from_file_location(
        "build_installer_d", ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("rel", [
    ("credentials.json",), ("token.json",), (".envrc",),
    ("id_ecdsa",), ("id_dsa",), ("vault.kdbx",),
    ("app.keystore",), (".npmrc",), (".pypirc",),
    ("cookies.txt",), ("Login Data",), ("wallet.dat",),
    ("secrets.json",), ("auth.json",), ("api_keys.txt",),
    ("sub", "memory", "notes.txt"),
    ("sub", "profiles", "x.txt"),
])
def test_dist_forbidden_names_cover_credential_files(rel):
    module = _installer_module()
    assert module._forbidden_shipped(rel), rel


@pytest.mark.parametrize("rel", [
    ("jarvis-daemon.exe",), ("panel.html",),
    ("_internal", "base_library.zip"),
    ("_internal", "certifi", "cacert.pem.txt"),
    # certifi's public CA bundle is the one legitimate .pem
    # in a frozen bundle (exact path; content still scanned).
    ("_internal", "certifi", "cacert.pem"),
    ("README.txt",),
])
def test_dist_forbidden_names_allow_normal_payload(rel):
    module = _installer_module()
    assert not module._forbidden_shipped(rel), rel


def test_dist_content_scan_flags_key_in_innocent_text_file(
        tmp_path, monkeypatch):
    module = _installer_module()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    (dist / "notes.txt").write_text(
        "api_key = 'abcdef1234567890xyz'\n", encoding="utf-8")
    (dist / "config.toml").write_text(
        "theme = 'dark'\n", encoding="utf-8")
    monkeypatch.setattr(module, "ROOT", tmp_path)
    hashes, forbidden, symlinks = module._dist_inventory()
    assert "notes.txt" in forbidden
    assert "config.toml" in hashes
    assert not symlinks


def test_distribution_gate_requires_hashed_dist(tmp_path,
                                                monkeypatch):
    module = _installer_module()
    # No dist tree: even with every other warning cleared the
    # distribution verdict must not claim ready-to-ship.
    monkeypatch.setattr(module, "ROOT", tmp_path)
    hashes, forbidden, symlinks = module._dist_inventory()
    assert hashes == {} and not forbidden and not symlinks
    assert module._distribution_dist_ok(hashes) is False
    # Prod2-d: any single hashed file is not a distribution;
    # the daemon payload NSIS guards on must be hashed.
    assert module._distribution_dist_ok({"a.exe": "0" * 64}) is False
    assert module._distribution_dist_ok(
        {"jarvis-daemon.exe": "0" * 64}) is True
