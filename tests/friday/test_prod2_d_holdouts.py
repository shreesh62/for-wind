"""Prod2 lane D holdouts (2026-12-29): latency/load/soak/
security/packaging final-output probes.

Defects reproduced on cd6958ae before the fix:
- redact() masked only 4 tokens of a code phrase, leaking
  the tail (forward and reverse frames);
- router redact() (provider-error detail, vault status)
  missed code-word / locker / password prose entirely;
- installer dist scan waved backup/temp files and keys in
  .conf/.reg/.html/.js payloads, and distribution could
  pass on any single hashed file with no daemon exe;
- operator SSRF guard allowed vcap.me wildcard loopback
  and .svc cluster-internal names;
- warmup never pre-paid the money-paste gate derivation,
  so the first long money paste paid it inline.
Synthetic fixtures only; split secret-shaped literals.
"""
import importlib.util
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
ROOT = Path(__file__).resolve().parents[2]
PHRASE = "alpha bravo charlie delta echo foxtrot"
TAIL = ("echo", "foxtrot")


# ---------------------------------------------------- redact phrases
@pytest.mark.parametrize("text", [
    f"code word is {PHRASE}",
    f"code word is {PHRASE} and remind me tomorrow",
    f"mera code word {PHRASE} hai",
    f"संकेत शब्द {PHRASE} है",
    f"code_word={PHRASE}",
    f"'code word: {PHRASE}'",
    f"{PHRASE} is my code word",
    f"{PHRASE} mera code word hai",
    f"remember that {PHRASE} is the code word",
    "code word is one two three four five six seven eight",
])
def test_redact_code_phrase_no_tail_leak(text):
    from friday.secrets_text import redact
    out = redact(text)
    for token in PHRASE.split():
        assert token not in out, (text, out)
    for token in ("seven", "eight"):
        assert token not in out, (text, out)
    assert "[redacted]" in out
    assert redact(out) == out


def test_redact_code_phrase_stops_at_sentence_and_stopwords():
    from friday.secrets_text import redact
    out = redact(f"code word is {PHRASE}. Meeting at nine.")
    assert "Meeting at nine" in out, out
    out = redact(f"code word is {PHRASE} and remind me")
    assert "and remind me" in out, out
    # Benign concept frames stay verbatim.
    for text in ("code word game khelte hain",
                 "what is my code word?",
                 "code word ka matlab kya hai"):
        assert redact(text) == text


# ---------------------------------------------------- router redact
@pytest.mark.parametrize("text,leaks", [
    (f"prompt echoed: my code word is {PHRASE}", TAIL),
    ("locker code is 482910 rejected", ("482910",)),
    ("password is hunter2secret please", ("hunter2secret",)),
    ("passphrase is correct horse battery staple",
     ("correct", "horse", "battery", "staple")),
    ("backup code hai 112233", ("112233",)),
])
def test_router_redact_masks_prose_secrets(text, leaks):
    from friday.router.adapter import redact
    out = redact(text)
    for leak in leaks:
        assert leak not in out, (text, out)
    assert "[redacted]" in out


@pytest.mark.parametrize("text", [
    "Invalid parameter: temperature must be <= 2",
    "model not found: meta/llama-3.1-8b-instruct:free",
    "rate limit exceeded, retry after 30s",
    "token limit exceeded: 8192 tokens",
    "api key invalid",
])
def test_router_redact_keeps_benign_provider_errors(text):
    from friday.router.adapter import redact
    assert redact(text) == text


def test_provider_error_detail_and_vault_status_masked(tmp_path):
    from friday.router.adapter import (
        TransportResponse, _error_detail)
    detail = _error_detail(TransportResponse(
        status=400,
        body={"error": {"message":
                        f"provider said code word is {PHRASE}"}},
        text=""))
    for token in TAIL:
        assert token not in detail, detail
    # Vault status persisted at rest (red state) byte-scan.
    os.environ["JARVIS_DISABLE_VOICE_AUTOSTART"] = "1"
    os.environ["JARVIS_ALLOW_UNAUTHENTICATED_LOCAL"] = "1"
    from friday.benchmarks.first_action import _make_panel
    secret = "nvapi-" + "SyntheticProbe1234567890abcd"
    panel, client, hdr, _ = _make_panel(tmp_path)
    try:
        with client:
            vault = panel.router_service.vault
            pid = [s.id for s in vault.registry.all()
                   if s.needs_key][0]
            assert vault.store_key(pid, secret).saved
            st = vault._status[pid]
            st.state = "red"
            st.detail = detail
            assert PHRASE not in str(st.to_dict())
            vault._persist()
    finally:
        panel.close()
    for path in tmp_path.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert secret.encode() not in data, path
            assert b"echo foxtrot" not in data, path


# ---------------------------------------------------------- installer
def _installer_module():
    spec = importlib.util.spec_from_file_location(
        "build_installer_prod2d",
        ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("rel", [
    ("notes.txt.bak",), ("config.json.old",),
    ("settings.tmp",), ("panel.html~",), (".notes.txt.swp",),
    ("data.orig",), ("x.save",),
])
def test_dist_backup_temp_files_forbidden(rel):
    assert _installer_module()._forbidden_shipped(rel), rel


def test_dist_content_scan_wider_payloads(tmp_path, monkeypatch):
    module = _installer_module()
    dist = tmp_path / "dist" / "jarvis-daemon"
    dist.mkdir(parents=True)
    key = "api_key = '" + "abcdef1234567890xyz" + "'\n"
    bare = "const k = '" + "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2" + "';\n"
    (dist / "app.conf").write_text(key, encoding="utf-8")
    (dist / "app.reg").write_text(key, encoding="utf-8")
    (dist / "notes.html").write_text(bare, encoding="utf-8")
    (dist / "notes.js").write_text(bare, encoding="utf-8")
    (dist / "panel.html").write_text(
        "<label>API key</label><input type=password>"
        "<p>token limit and password field help</p>\n",
        encoding="utf-8")
    (dist / "jarvis-daemon.exe").write_bytes(b"MZ" + b"\0" * 64)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    hashes, forbidden, symlinks = module._dist_inventory()
    for name in ("app.conf", "app.reg", "notes.html",
                 "notes.js"):
        assert name in forbidden, (name, forbidden)
    assert "panel.html" in hashes
    assert "jarvis-daemon.exe" in hashes
    assert not symlinks


def test_distribution_requires_daemon_exe():
    module = _installer_module()
    assert module._distribution_dist_ok({}) is False
    assert module._distribution_dist_ok(
        {"notes.txt": "0" * 64}) is False
    assert module._distribution_dist_ok(
        {"a.exe": "0" * 64}) is False
    assert module._distribution_dist_ok(
        {"jarvis-daemon.exe": "0" * 64}) is True


# --------------------------------------------------------------- SSRF
@pytest.mark.parametrize("target", [
    "http://vcap.me/",
    "http://foo.vcap.me/",
    "http://kubernetes.default.svc/",
    "https://api.internal.svc/",
])
def test_operator_ssrf_wildcard_and_svc(target):
    from friday.human.surfaces import ssrf_refusal
    from friday.safety.web_fetch import literal_ssrf_refusal
    assert ssrf_refusal(target), target
    assert literal_ssrf_refusal(target), target


@pytest.mark.parametrize("target", [
    "https://example.com/",
    "https://service.example.co.uk/",
    "http://8.8.8.8/",
])
def test_operator_ssrf_public_still_allowed(target):
    from friday.human.surfaces import ssrf_refusal
    assert ssrf_refusal(target) is None


# ---------------------------------------------------- latency / soak
def test_warmup_prepays_money_paste_lane():
    from friday.warmup import _PARSE_SHAPES
    assert any("percent" in s and ("rs" in s or "lakh" in s)
               and len(s) > 1000 for s in _PARSE_SHAPES)


def test_long_compound_paste_parse_bounded():
    from friday.conversation.parser import parse
    parse("open notepad")
    text = " and then ".join(
        ["open notepad", "open calculator",
         "remind me tomorrow at 9 am to call mom"] * 40)
    started = time.perf_counter()
    parse(text)
    assert time.perf_counter() - started < 5.0


def test_concurrent_panel_commands_retry_soak(tmp_path):
    os.environ["JARVIS_DISABLE_VOICE_AUTOSTART"] = "1"
    os.environ["JARVIS_ALLOW_UNAUTHENTICATED_LOCAL"] = "1"
    import threading
    from friday.benchmarks.first_action import _make_panel
    panel, client, hdr, _ = _make_panel(tmp_path)
    cmds = [["jarvis status", "what is my favourite colour",
             f"delete the file report{i}.pdf",
             f"remind me tomorrow at 9:{i:02d} am to call mom",
             "open notepad"][i % 5] for i in range(20)]
    out = [None] * len(cmds)

    def work(i):
        for _attempt in range(40):
            resp = client.post(
                "/api/panel/command", headers=hdr,
                json={"text": cmds[i]})
            if resp.status_code != 409:
                out[i] = resp.status_code
                return
            time.sleep(0.05)
        out[i] = 409

    try:
        with client:
            threads = [threading.Thread(target=work, args=(i,))
                       for i in range(len(cmds))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
    finally:
        panel.close()
    # Bounded slots: excess is honest 409, retry completes
    # every command exactly once with no 5xx.
    assert out == [200] * len(cmds), out
