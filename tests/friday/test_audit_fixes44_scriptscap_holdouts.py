"""Scriptscap44 holdouts: residual scripts/packaging/cap audit.

VM-only: fakes/static/node harness only, no network/browser/PC/
installer/PowerShell execution.
"""
import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SECRET = "sk-or-v1-" + "A1b2C3d4" * 6


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_dry_run_jarvis_alias_everywhere_live():
    live = [
        "scripts/crazy_smoke_test.py", "scripts/friday_browser_login.py",
        "scripts/kernel_validation/live_kernel_session.py",
        "scripts/kernel_validation/probe_desktop_browser_live.py",
        "scripts/kernel_validation/probe_gather_urls.py",
        "scripts/kernel_validation/probe_nvidia_models.py",
        "scripts/kernel_validation/probe_operator_trace.py",
        "scripts/kernel_validation/probe_router_selection.py",
        "scripts/kernel_validation/run_capability_benchmarks.py",
        "scripts/kernel_validation/runner.py",
        "scripts/language_eval.py", "scripts/launch_chrome_debug.py",
        "scripts/live_desktop_agent.py", "scripts/live_desktop_control.py",
        "scripts/live_multistep.py", "scripts/live_nvidia_test.py",
        "scripts/live_validate.py", "scripts/live_validate_hardening.py",
        "scripts/live_web_agent.py", "scripts/live_your_profile.py",
        "scripts/m0_demo.py", "scripts/m2_live_demo.py",
        "scripts/select_chrome_profile.py", "scripts/verify_nvidia.py",
        "scripts/verify_semantic_memory.py",
        "friday/capabilities/web_search.py", "shell/tools/make_icon.py",
    ]
    for rel in live:
        assert "JARVIS_DRY_RUN" in _read(rel), rel
    # Behavioural: JARVIS alias alone blocks http_search.
    from friday.capabilities import web_search
    import os
    old = {k: os.environ.get(k) for k in
           ("FRIDAY_DRY_RUN", "JARVIS_DRY_RUN")}
    try:
        os.environ.pop("FRIDAY_DRY_RUN", None)
        os.environ["JARVIS_DRY_RUN"] = "1"
        called = []
        out = web_search.http_search(
            "q", fetch=lambda *a, **k: called.append(1))
        assert out.ok is False and not called
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_ssrf_encoded_and_nat64_hosts_refused():
    from friday.capabilities.research import (
        _landed_url_ok, _select_best_links, ResearchResult)
    bad = [
        "https://%31%32%37.0.0.1/admin",
        "https://127。0。0。1/admin",
        "https://１２７.0.0.1/admin",
        "https://@example.com/",
        "https://:pass@example.com/",
        "https://exa\tmple.com/",
        "https://example.com /",
        "https://[64:ff9b::a9fe:a9fe]/latest/meta-data/",
        "https://[64:ff9b::7f00:1]/",
        "https://exam ple.com/",
        "https://example.com\\@127.0.0.1/",
    ]
    for url in bad:
        assert _landed_url_ok(url) is False, url
        assert _select_best_links([{"href": url}], 3) == [], url
    assert _landed_url_ok("https://example.com/a?x=1") is True
    # Duplicate source URLs must not inflate the denominator.
    dup = ResearchResult(
        query="q", sources_read=4,
        source_urls=["https://example.com/a"] * 2,
        gathered_text="real text")
    assert dup.success is False


def test_research_zero_budget_and_empty_query_no_work(monkeypatch):
    from friday.capabilities import research as research_mod
    from friday.capabilities import web_search
    calls = []

    class Browser:
        available = True

        def search_web(self, q):
            calls.append(("search", q))
            return {"ok": True, "text": "results", "links": [
                {"href": "https://example.com/a"}]}

        def navigate(self, url):
            calls.append(("nav", url))
            return {"ok": True, "url": url}

        def read_text(self, max_chars=100):
            calls.append(("read", max_chars))
            return "page text"

        def current_url(self):
            return "https://example.com/search"

    class Evidence:
        def __getattr__(self, name):
            return lambda *a, **k: calls.append((name, a))

    # Page-scoped capture only: research must never grab the
    # full desktop as page evidence.
    monkeypatch.setattr(
        research_mod, "capture_browser_screenshot",
        lambda browser, label="": types.SimpleNamespace(
            is_real=False, path="", size=0))
    assert not hasattr(research_mod, "capture_screenshot")
    for kwargs in ({"max_sources": 0}, {"max_chars_per_source": 0}):
        calls.clear()
        result = research_mod.research(
            "topic", Browser(), Evidence(), **kwargs)
        assert result.success is False
        assert calls == [], (kwargs, calls)
    calls.clear()
    result = research_mod.research("   ", Browser(), Evidence())
    assert result.success is False and calls == []
    # evidence=None on the browser path is honest, not a crash.
    result = research_mod.research("topic", Browser(), None)
    assert result.success is False
    # gather with a zero char budget must not fetch pages.
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    fetched = []

    def fake_fetch(method, url, **kw):
        fetched.append(url)
        if "duckduckgo" in url:
            return types.SimpleNamespace(
                status=200,
                text='<a class="result__a" '
                     'href="https://example.com/a">A</a>')
        return types.SimpleNamespace(status=200, text="<p>hello</p>")

    result = web_search.gather(
        "q", Evidence(), max_sources=1, max_chars_per_source=0,
        fetch=fake_fetch)
    assert result.success is False
    assert fetched == []


def test_web_search_extract_status_and_ddg_relative():
    from friday.capabilities import web_search
    from friday.capabilities.research import _decode_ddg_redirect
    # Unclosed script/style/comment content is not page text.
    assert web_search._extract_text(
        "<p>real</p><script>evil()") == "real"
    assert web_search._extract_text(
        "<p>real</p><!-- hidden") == "real"
    assert web_search._extract_text(
        "<style>.x{}</style><p>real</p><template>tpl") == "real"
    # Relative DDG redirect decodes to the real destination.
    decoded = _decode_ddg_redirect(
        "/l/?uddg=https%3A%2F%2Fexample.com%2Fa")
    assert decoded == "https://example.com/a"
    # Float status is not HTTP 200.
    import os
    os.environ.pop("FRIDAY_DRY_RUN", None)
    os.environ.pop("JARVIS_DRY_RUN", None)
    out = web_search.http_search(
        "q", fetch=lambda *a, **k: types.SimpleNamespace(
            status=200.0,
            text='<a class="result__a" '
                 'href="https://example.com/a">A</a>'))
    assert out.ok is False


def test_web_agent_empty_goal_index_key_and_parse():
    from friday.capabilities.web_agent import WebAgent, WebAgentResult
    observed = []

    class Browser:
        available = True

        def observe_interactive(self):
            observed.append(1)
            return {"ok": True, "url": "https://example.com/",
                    "title": "t", "elements": [
                        {"index": 0, "text": "Go", "role": "button"}]}

        def read_text(self, n):
            return "ordinary page text"

        def current_url(self):
            return "https://example.com/"

    agent = WebAgent(Browser(), object(), vision=object())
    result = agent.run("   ")
    assert result.achieved is False and observed == []
    # Contradictory result shape: achieved + stuck reason.
    bad = WebAgentResult(goal="g", achieved=True,
                         stuck_reason="blocked")
    assert bad.achieved is False
    # Prose around a JSON decision is not a decision.
    assert agent._parse(
        'I will not do this {"action": "done", "why": "x"}'
    )["action"] == "stuck"
    assert agent._parse(
        '{"action": "done", "why": "x"} trailing'
    )["action"] == "stuck"
    # Model-chosen press keys / click indexes are bounded by the
    # observed page, not free-form.
    src = _read("friday/capabilities/web_agent.py")
    assert "_ALLOWED_KEYS" in src
    assert "decision index not uniquely in observed elements" in src


def test_desktop_and_wall_contradictions():
    from friday.capabilities.desktop_agent import DesktopAgentResult
    bad = DesktopAgentResult(goal="g", achieved=True,
                             stuck_reason="retired")
    assert bad.achieved is False
    from friday.capabilities.verification_wall import _wall_state
    ctrl = types.SimpleNamespace(
        available=True,
        current_url=lambda: "https://example.com/page",
        read_text=lambda n: "   ")
    # Empty page text is unknown, never known-clean.
    assert _wall_state(ctrl) is None
    ctrl.read_text = lambda n: "please verify-you-are-human now"
    assert _wall_state(ctrl) is True
    ctrl.read_text = lambda n: "ordinary article text"
    ctrl.current_url = lambda: (
        "https://example.com/%2563aptcha")
    assert _wall_state(ctrl) is True


def test_evidence_verdict_contradictions():
    from scripts.kernel_validation.evidence import ValidationEvidence
    from scripts.kernel_validation.faults import ProbeVerdict
    from scripts.kernel_validation.report import summarize, render_markdown
    with pytest.raises((TypeError, ValueError)):
        ValidationEvidence("s", "legacy", "pass", error="boom")
    with pytest.raises((TypeError, ValueError)):
        ValidationEvidence("  ", "legacy", "pass")
    with pytest.raises((TypeError, ValueError)):
        ValidationEvidence("s", "legacy", "pass",
                           assertions=("   ",))
    with pytest.raises((TypeError, ValueError)):
        ValidationEvidence("s", "legacy", "pass", truncated="yes")
    with pytest.raises((TypeError, ValueError)):
        ProbeVerdict("p", "pass", assertions=("x",), error="boom")
    with pytest.raises((TypeError, ValueError)):
        ProbeVerdict("p", "skipped")
    with pytest.raises((TypeError, ValueError)):
        ProbeVerdict("  ", "fail", error="x")
    # Probe mirrors do not inflate both/kernel/legacy pass counts.
    pairs = [
        (ValidationEvidence("dual", "legacy", "pass"),
         ValidationEvidence("dual", "kernel", "fail")),
        (ValidationEvidence("probe", "legacy", "pass",
                            probe_id="p", assertions=("x",)),
         ValidationEvidence("probe", "kernel", "pass",
                            probe_id="p", assertions=("x",))),
        (ValidationEvidence("skip", "legacy", "skipped",
                            error="live"),
         ValidationEvidence("skip", "kernel", "skipped",
                            error="live")),
    ]
    summary = summarize(pairs)
    assert summary["both_pass"] == 0
    assert summary["kernel_pass"] == 0
    assert summary["legacy_pass"] == 1
    assert summary["probe_pass"] == 1
    md = render_markdown(pairs)
    skip_row = [ln for ln in md.splitlines()
                if ln.startswith("| skip ")][0]
    assert "✓" not in skip_row


def test_registry_licence_gate_residuals():
    from friday.abilities.registry import Ability, AbilityRegistry
    reg = AbilityRegistry(
        spec_probe=lambda m: False,
        version_probe=lambda d: "")
    for licence in (
            "GPL3", "CC-BY-SA-4.0", "CC-BY-ND-4.0", "BUSL-1.1",
            "Commons Clause", "PolyForm Noncommercial",
            "unknown licence", "custom licence",
            "all rights reserved", "G\u200bPL-3.0",
            "GPL-3.0; never mind the terms",
            "source-available"):
        with pytest.raises(ValueError):
            reg.register(Ability(
                "x-" + licence[:8].replace(" ", "-").lower()
                + str(abs(hash(licence)) % 9999),
                "X", "promise", licence, "files", "python",
                module="xmod", pinned="xmod==1.0"))
    # Unknown-id status must not echo a secret-shaped id.
    status = reg.status(SECRET)
    assert SECRET not in json.dumps(status)


def test_adapters_secret_keys_result_and_scanner(monkeypatch, tmp_path):
    from friday.abilities import adapters
    finding = adapters._sanitise_finding({
        "privateKey": SECRET, "accessKey": SECRET,
        "pwd": SECRET, "signature": SECRET,
        "ssh_key": SECRET, "clientSecret": SECRET,
        "note": "ok"})
    assert SECRET not in json.dumps(finding)
    # Contradictory runner shapes are not success.
    for kwargs in ({"truncated": "yes"}, {"timed_out": 1},
                   {"truncated": 1}):
        result = types.SimpleNamespace(ok=True, **kwargs)
        assert adapters._result_ok(result) is False
    # Scanner: dict without results is unknown, not clean;
    # ok=True with returncode 2 is contradictory.
    monkeypatch.setattr(adapters.shutil, "which",
                        lambda name: "/usr/bin/" + name)
    for stdout, rc in (('{"error": "boom"}', 0),
                       ('[]', 2)):
        runner = types.SimpleNamespace(run=lambda *a, **k: (
            types.SimpleNamespace(
                ok=True, stdout=stdout, stderr="", detail="",
                returncode=rc, timed_out=False, truncated=False)))
        out = adapters.SecurityScannerAdapter("gitleaks").scan(
            tmp_path, runner=runner)
        assert out["ok"] is False, (stdout, rc)
    # Media probe must not fetch URLs / protocols.
    runner = types.SimpleNamespace(
        run=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("runner called")))
    with pytest.raises(Exception):
        adapters.MediaAdapter().probe(
            Path("https://169.254.169.254/latest"), runner=runner)


def test_adapters_office_ocr_vision_reader(monkeypatch, tmp_path):
    from friday.abilities import adapters
    # Symlink write-through refused; formula shapes escaped;
    # empty workbook is not a success.
    victim = tmp_path / "victim.xlsx"
    victim.write_text("keep", encoding="utf-8")
    link = tmp_path / "out.xlsx"
    link.symlink_to(victim)
    fake_openpyxl = types.SimpleNamespace(
        Workbook=lambda: types.SimpleNamespace(
            active=types.SimpleNamespace(
                title="", append=lambda row: None),
            save=lambda path: Path(path).write_text("x", encoding="utf-8")))
    monkeypatch.setattr(adapters, "_require",
                        lambda *a, **k: fake_openpyxl)
    with pytest.raises(Exception):
        adapters.OfficeWriteAdapter().write_xlsx(
            link, [["a"]])
    assert victim.read_text(encoding="utf-8") == "keep"
    with pytest.raises(Exception):
        adapters.OfficeWriteAdapter().write_xlsx(
            tmp_path / "empty.xlsx", [])
    # OCR confidence denominator must not shrink silently.
    fake_rapid = types.SimpleNamespace(
        RapidOCR=lambda: (lambda path: types.SimpleNamespace(
            txts=["one", "two"], scores=[0.9])))
    monkeypatch.setattr(adapters, "_require",
                        lambda *a, **k: fake_rapid)
    img = tmp_path / "x.png"
    img.write_bytes(b"png")
    out = adapters.OcrAdapter().read(img)
    assert out["ok"] is False and out["confidence"] is None
    # Vision bare string with no verdict is not evidence.
    monkeypatch.setattr(
        adapters.OcrAdapter, "read",
        lambda self, path: {"ok": False, "text": "",
                            "lines": [], "confidence": None,
                            "warning": "no text"})
    out = adapters.ImageUnderstandingAdapter().understand(
        img, vision=lambda path: "invented text")
    assert out["ok"] is False
    # Web reader: empty/unclosed-script extraction is not ok.
    monkeypatch.setattr(
        adapters, "_require",
        lambda *a, **k: (_ for _ in ()).throw(
            adapters.AbilityUnavailable("no trafilatura")))
    out = adapters.WebReaderAdapter().extract(
        "<script>evil()", url="https://example.com/")
    assert out.get("ok") is False
    assert "evil" not in out["text"]


def test_adapters_query_and_chat_data_gaps(tmp_path):
    from friday.abilities.adapters import DataAdapter, chat_data_answer
    for sql in (
            "SELECT * FROM information_schema.tables",
            "SELECT * FROM pg_catalog.pg_tables",
            "SELECT * FROM json_scan('x.json')",
            "SELECT * FROM data, '/etc/passwd'",
            "SELECT * FROM xlsx_scan('x.xlsx')"):
        with pytest.raises(ValueError):
            DataAdapter().query_csv(Path("x.csv"), sql)
    # Roots as a bare string must not iterate characters.
    out = chat_data_answer("total amount in sales.csv",
                           roots=str(tmp_path))
    assert out is not None and out["ok"] is False


def test_build_installer_requirement_and_lock_gaps():
    bi = _load("bi44", "scripts/build_installer.py")
    assert "groq" in bi._requirement_names("groq  # comment\n")
    assert "groq" in bi._requirement_names("Groq[extra]==1.0\n")
    names = bi._requirement_names("-i https://evil.example/simple\n")
    assert "__unscanned_requirement_line__" in names
    digest = "a" * 64
    errors = bi._lock_hash_errors(
        f"pkg==1.0  # --hash=sha256:{digest}\n")
    assert errors
    assert bi._pin_present("Playwright==1.66.0\n",
                           "playwright==1.66") is True


def test_shell_validator_residuals(tmp_path):
    from friday.shell.validate import (
        validate_capabilities, validate_latest_json,
        validate_tauri_config, _validate_icons)
    conf = json.loads(_read("shell/src-tauri/tauri.conf.json"))
    # Private/encoded updater endpoints.
    for ep in ("https://[::1]/latest.json",
               "https://2130706433/latest.json",
               "https://localhost./latest.json",
               "https://%31%32%37.0.0.1/latest.json"):
        bad = json.loads(json.dumps(conf))
        bad["plugins"]["updater"]["endpoints"] = [ep]
        assert any("private" in p or "loopback" in p
                   or "endpoint" in p
                   for p in validate_tauri_config(bad)), ep
    manifest = {"version": "1.0.0", "platforms": {
        "windows-x86_64": {
            "url": "https://[::1]/Jarvis-Setup.exe",
            "signature": "AAAA"}}}
    assert any("private" in p or "loopback" in p
               for p in validate_latest_json(manifest))
    # Capability identifier required, case-duplicates refused,
    # unknown permission prefixes refused.
    caps = {"a.json": {"windows": ["panel"],
                       "permissions": ["core:window:allow-close"]}}
    assert validate_capabilities(caps, {"panel"})
    caps = {
        "a.json": {"identifier": "Panel", "windows": ["panel"],
                   "permissions": []},
        "b.json": {"identifier": "panel", "windows": ["panel"],
                   "permissions": ["evil:allow-all"]}}
    problems = validate_capabilities(caps, {"panel"})
    assert len(problems) >= 2
    # Uppercase icon extension still validated as an image.
    icons = tmp_path / "src-tauri" / "icons"
    icons.mkdir(parents=True)
    (icons / "32x32.PNG").write_bytes(b"not a png at all........")
    bad = json.loads(json.dumps(conf))
    bad["bundle"]["icon"] = ["icons/32x32.PNG", "icons/icon.ico"]
    (icons / "icon.ico").write_bytes(b"junk")
    assert _validate_icons(tmp_path, bad)


def test_first_run_weak_and_roundtrip(tmp_path, monkeypatch):
    fr = _load("first_run44", "packaging/first_run.py")
    for weak in ("abcabcabcabc", "asdfghjkl123", "1q2w3e4r5t",
                 "20261223abcd", "aaaabbbbcccc", "zxcvbnm12345"):
        assert fr._is_placeholder(weak) is True, weak
    env = tmp_path / ".env"
    env.write_text("REMOTE_API_KEY=" + "Kx9" * 200 + "\n", encoding="utf-8")
    # A placeholder/weak key is rotated to a generated strong
    # one even non-interactively; it is never kept as ready.
    assert fr.prompt_keys(env, interactive=False) is True
    rotated = fr._env_value(env.read_text(encoding="utf-8"),
                            "REMOTE_API_KEY")
    assert rotated and not fr._is_placeholder(rotated)
    assert len(rotated) <= 512
    env.write_text("REMOTE_API_KEY=my long key phrase here\n", encoding="utf-8")
    assert fr.prompt_keys(env, interactive=False) is False
    with pytest.raises(ValueError):
        fr._set_env_value(env, "REMOTE_API_KEY",
                          "abc${HOME}def123456")
    # Symlinked template must not be copied into .env.
    example = tmp_path / ".env.example"
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("REMOTE_API_KEY=" + SECRET + "\n", encoding="utf-8")
    example.symlink_to(secret_file)
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    with pytest.raises(OSError):
        fr.ensure_env()
    assert (tmp_path / ".env").exists()
    assert SECRET not in (tmp_path / ".env").read_text(
        encoding="utf-8")


def test_scripts_verdict_static_residuals():
    checks = {
        "scripts/kernel_validation/probe_desktop_browser_live.py": [
            "c.available is not True", "c.start() is not True"],
        "scripts/kernel_validation/probe_operator_trace.py": [
            "ctrl.start() is not True"],
        "scripts/live_web_agent.py": [
            "controller.start() is not True"],
        "scripts/live_your_profile.py": [
            "ctrl.start() is not True"],
        "scripts/live_desktop_control.py": [
            "c.start() is not True"],
        "scripts/m2_live_demo.py": ["text.strip()", "shot.size"],
        "scripts/verify_nvidia.py": ["Paris"],
        "scripts/bench_settle_helpers.py": ["expected"],
    }
    for rel, needles in checks.items():
        src = _read(rel)
        for needle in needles:
            assert needle in src, (rel, needle)


def test_benchmark_flag_and_scorecard_gaps(monkeypatch):
    bench = _load(
        "bench44",
        "scripts/kernel_validation/run_capability_benchmarks.py")
    monkeypatch.setattr(
        sys, "argv", ["x", "--target-browser", "--only", "a"])
    assert bench._parse_target_browser() is None
    monkeypatch.setattr(sys, "argv", ["x", "--domain", "--timeout"])
    assert bench._parse_only_domain() is None
    with pytest.raises(ValueError):
        bench.build_scorecard({"browser": True})
    with pytest.raises(ValueError):
        bench.build_scorecard({"browser": 0.5}, tolerance=2.0)


def test_overlay_and_language_gaps(tmp_path):
    oa = _load("overlay44", "scripts/overlay_staging_audit.py")
    assert oa.audit_source("x.py", "f(a=1, a=2)\n")
    assert oa.audit_files([123])
    lang = _read("scripts/language_eval.py")
    assert "case[\"groups\"]" in lang
    assert "empty keyword groups" in lang


def test_worker_and_bridge_residuals(tmp_path):
    harness = tmp_path / "harness44.mjs"
    harness.write_text("""
import worker from __WORKER__;
import {panel, setPanelKey, hasPanelKey, submitCommand}
  from __BRIDGE__;
let nonceN = 0;
let insertChanges = 1;
async function call(bodyObj, useSecret, path = "/v1/tasks",
                    method = "POST") {
  const bodyText = method === "GET" ? "{}" : JSON.stringify(bodyObj);
  const enc = new TextEncoder();
  const hex = async (buf) => [...new Uint8Array(buf)]
    .map(b => b.toString(16).padStart(2, "0")).join("");
  const bodyHash = await hex(await crypto.subtle.digest(
    "SHA-256", enc.encode(bodyText)));
  const ts = String(Math.floor(Date.now() / 1000));
  const nonce = "nonce-" + String(++nonceN).padStart(12, "0");
  const canonical = ["v2", "dev1", method, path, ts, nonce,
    bodyHash].join("\\n");
  const key = await crypto.subtle.importKey(
    "raw", enc.encode(useSecret), {name: "HMAC", hash: "SHA-256"},
    false, ["sign"]);
  const sig = await hex(await crypto.subtle.sign(
    "HMAC", key, enc.encode(canonical)));
  const env = {JARVIS_QUEUE_SECRET: useSecret, DB: {prepare(sql) {
    return {bind(...args) { return {
      first: async () => null,
      run: async () => ({meta: {changes:
        sql.startsWith("INSERT INTO tasks") ? insertChanges : 1}}),
      all: async () => ({results: []}),
    }; }}; }}};
  const req = new Request("https://queue.example" + path, {
    method, body: method === "GET" ? undefined : bodyText,
    headers: {"x-jarvis-device": "dev1",
      "x-jarvis-timestamp": ts, "x-jarvis-nonce": nonce,
      "x-jarvis-signature": sig}});
  const resp = await worker.fetch(req, env);
  return resp.status;
}
async function hashFor(goal) {
  const enc = new TextEncoder();
  const canonical = JSON.stringify({goal, kind: "gui", payload: {}});
  const digest = await crypto.subtle.digest(
    "SHA-256", enc.encode(canonical));
  return [...new Uint8Array(digest)]
    .map(b => b.toString(16).padStart(2, "0")).join("");
}
const secret = "kX9f2mQ7pL4vN8sR1tW6yB3cD5eG0hJ2";
const hash = await hashFor("g");
const base = {idempotency_key: "k1", goal: "g", kind: "gui",
  payload: {}, payload_hash: hash,
  expires_at: Math.floor(Date.now() / 1000) + 3600};
console.log("good", await call(base, secret));
console.log("repeatsecret", await call(base, "a".repeat(40)));
console.log("seqsecret", await call(base,
  "abcdefghijklmnopqrstuvwxyz0123456789"));
console.log("spacesecret", await call(base,
  "correct horse battery staple extra words"));
insertChanges = 0;
console.log("noinsert", await call(
  {...base, idempotency_key: "k2"}, secret));
insertChanges = 1;
// Bridge fakes
const store = new Map();
globalThis.sessionStorage = {
  getItem: (k) => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, v),
  removeItem: (k) => store.delete(k)};
globalThis.localStorage = {removeItem: () => {}};
let fetched = "";
globalThis.fetch = async (url) => { fetched = url;
  return {ok: true, status: 200,
          json: async () => ({ok: false, error: "no"})}; };
let panelResult = "returned";
try { await panel("/orb"); } catch { panelResult = "refused"; }
console.log("panelokfalse", panelResult);
let pathResult = "fetched";
try { await panel("/orb%3Fadmin%3D1"); }
catch { pathResult = "refused"; }
console.log("encodedquery", pathResult);
store.set("jarvis_api_key", "x".repeat(5000));
console.log("hugestoredkey", hasPanelKey());
let submitResult = "sent";
try { await submitCommand("   "); }
catch { submitResult = "refused"; }
console.log("whitespacesubmit", submitResult);
""".replace("__WORKER__", json.dumps(
        (ROOT / "cloudflare-queue/worker.js").as_uri())).replace(
        "__BRIDGE__", json.dumps((ROOT / "shell/src/bridge.js").as_uri())), encoding="utf-8")
    proc = subprocess.run(
        ["node", str(harness)], capture_output=True, text=True,
        timeout=30, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    out = dict(line.split(" ", 1) for line in
               proc.stdout.strip().splitlines())
    assert out["good"] == "201"
    assert out["repeatsecret"] == "401"
    assert out["seqsecret"] == "401"
    assert out["spacesecret"] == "401"
    assert out["noinsert"] != "201"
    assert out["panelokfalse"] == "refused"
    assert out["encodedquery"] == "refused"
    assert out["hugestoredkey"] == "false"
    assert out["whitespacesubmit"] == "refused"
