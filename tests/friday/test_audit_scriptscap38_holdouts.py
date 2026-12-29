"""Scriptscap38 holdouts: smallest-residual scripts/cap audit.

VM-only: fakes/static/node-check only, no network/browser/PC/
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
SECRET = "sk-live-" + "z" * 24


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_overlay_audit_truncation_and_symlink(tmp_path):
    oa = _load("overlay_audit38", "scripts/overlay_staging_audit.py")
    errors = oa.audit_files(["missing.py"] * 1001)
    assert any("too many" in e for e in errors)
    real = tmp_path / "real.py"
    real.write_text("x = 1\n", encoding="utf-8")
    link = tmp_path / "link.py"
    link.symlink_to(real)
    assert any("symlink" in e for e in oa.audit_files([link]))


def test_evidence_truncation_flag_and_bounded_ids():
    from scripts.kernel_validation.evidence import ValidationEvidence as VE
    ev = VE(SECRET + "x" * 300, "legacy", "pass",
            assertions=tuple("a" * 2000 for _ in range(101)),
            event_types=tuple("e" for _ in range(101)))
    assert ev.truncated is True
    assert ev.to_dict()["truncated"] is True
    assert SECRET not in ev.scenario_id
    assert len(ev.scenario_id) <= 220
    with pytest.raises(ValueError):
        VE("s", "legacy", "pass", latency_ms=10 ** 12)


def test_report_truncation_probe_mismatch_and_md_escape():
    from scripts.kernel_validation.evidence import ValidationEvidence as VE
    from scripts.kernel_validation.report import (
        render_markdown, summarize)
    pairs = [(VE(f"s{i}", "legacy", "pass"),
              VE(f"s{i}", "kernel", "pass")) for i in range(10001)]
    with pytest.raises(ValueError):
        summarize(pairs)
    with pytest.raises(ValueError):
        render_markdown("nope")
    with pytest.raises(ValueError):
        summarize([(VE("s", "legacy", "pass", probe_id="a"),
                    VE("s", "kernel", "pass", probe_id="b"))])
    md = render_markdown([(VE("s|<x>`", "legacy", "fail",
                              error="bad | <tag>"),
                           VE("s|<x>`", "kernel", "fail"))])
    assert r"\<tag>" in md and " | <tag>" not in md


def test_runner_kernel_failed_dominates_completed():
    src = _read("scripts/kernel_validation/runner.py")
    assert '"goal.failed" not in seen' in src
    assert 'summary = str(getattr(outcome, "summary"' not in src


def test_script_exit_strict_verdicts_static():
    assert "outcome.completed is False" in _read("scripts/m0_demo.py")
    hardening = _read("scripts/live_validate_hardening.py")
    assert "failed == 0 and total > 0" in hardening
    hard = _read("scripts/hard_tasks_signin.py")
    assert 'call.get("skipped") or call.get("ok")' not in hard
    assert 'r.get("ok") is True' in hard
    assert "[redacted-secret]" in hard
    for rel in ("scripts/kernel_validation/probe_router_selection.py",
                "scripts/kernel_validation/probe_nvidia_models.py"):
        src = _read(rel)
        assert "_last_error}" not in src
        assert "str(exc)[:120]" not in src


def test_resource_pct_and_language_eval_strict():
    rb = _load("resource_bench38", "scripts/resource_benchmark.py")
    with pytest.raises(ValueError):
        rb._pct([1.0, float("nan")], 0.5)
    with pytest.raises(ValueError):
        rb._pct([10 ** 400], 0.5)
    src = _read("scripts/language_eval.py")
    assert 'type(r["status"]) is int' in src
    assert "is_symlink" in src


def test_sanitise_finding_secret_keys_and_truncation():
    from friday.abilities.adapters import _sanitise_finding
    out = _sanitise_finding({
        "x-api-key": "hunter2value", "cookie": "session=abc123",
        "author": "someone", "items": list(range(101)),
        **{f"k{i}": i for i in range(60)}})
    assert out["x-api-key"] == "[redacted]"
    assert out["cookie"] == "[redacted]"
    assert out["author"] == "someone"
    assert any("truncated" in str(v) for v in out.values())
    assert "truncated" in str(out["items"][-1])


def test_documents_image_truncated_and_empty_markitdown(
        monkeypatch, tmp_path):
    from friday.abilities import adapters
    img = tmp_path / "x.png"
    img.write_bytes(b"png")
    monkeypatch.setattr(
        adapters.ImageUnderstandingAdapter, "understand",
        lambda self, path: {"ok": True, "text": "hello",
                            "truncated": True,
                            "engine": SECRET})
    out = adapters.DocumentsAdapter().convert(img)
    assert out["ok"] is False and out["truncated"] is True
    assert SECRET not in out["engine"]
    fake = types.ModuleType("markitdown")
    fake.MarkItDown = lambda enable_plugins=False: types.SimpleNamespace(
        convert=lambda path: types.SimpleNamespace(markdown="  "))
    monkeypatch.setitem(sys.modules, "markitdown", fake)
    doc = tmp_path / "x.pdf"
    doc.write_bytes(b"%PDF")
    out = adapters.DocumentsAdapter().convert(doc)
    assert out["ok"] is False


def test_docx_xlsx_column_truncation_flags(monkeypatch, tmp_path):
    from friday.abilities import adapters
    cell = types.SimpleNamespace(text="v")
    row = types.SimpleNamespace(cells=[cell] * 201)
    table = types.SimpleNamespace(rows=[row])
    fake_docx = types.ModuleType("docx")
    fake_docx.Document = lambda path: types.SimpleNamespace(
        paragraphs=[], tables=[table])
    monkeypatch.setitem(sys.modules, "docx", fake_docx)
    out = adapters.DocumentsAdapter()._docx_text(tmp_path / "x.docx")
    assert out["truncated"] is True
    sheet = types.SimpleNamespace(
        title="S" * 300,
        iter_rows=lambda values_only=True: iter(
            [tuple(["y" * 1001] * 201)]))
    wb = types.SimpleNamespace(worksheets=[sheet])
    fake_xl = types.ModuleType("openpyxl")
    fake_xl.load_workbook = lambda *a, **k: wb
    monkeypatch.setitem(sys.modules, "openpyxl", fake_xl)
    out = adapters.DocumentsAdapter()._xlsx_text(tmp_path / "x.xlsx")
    assert out["truncated"] is True
    assert "S" * 300 not in out["markdown"]


def test_write_xlsx_formula_and_sheet_validation(monkeypatch, tmp_path):
    from friday.abilities import adapters
    captured = {}

    class FakeWS:
        title = ""

        def append(self, row):
            captured.setdefault("rows", []).append(row)

    class FakeWB:
        active = FakeWS()

        def save(self, path):
            Path(path).write_bytes(b"xlsx")

    fake_xl = types.ModuleType("openpyxl")
    fake_xl.Workbook = FakeWB
    monkeypatch.setitem(sys.modules, "openpyxl", fake_xl)
    out = adapters.OfficeWriteAdapter().write_xlsx(
        tmp_path / "o.xlsx",
        [[" =1+1", "\u00a0@SUM(A1)", "|cmd", "plain"]])
    assert out["ok"] is True
    assert all(c.startswith("'") for c in captured["rows"][0][:3])
    with pytest.raises(ValueError):
        adapters.OfficeWriteAdapter().write_xlsx(
            tmp_path / "o.xlsx", [["x"]], sheet="a" * 32)
    with pytest.raises(ValueError):
        adapters.OfficeWriteAdapter().write_xlsx(
            tmp_path / "o.xlsx", [[10 ** 30]])


def test_ocr_corrupt_and_vision_truncation(monkeypatch, tmp_path):
    from friday.abilities import adapters
    img = tmp_path / "x.png"
    img.write_bytes(b"png")
    fake = types.ModuleType("rapidocr")
    fake.RapidOCR = lambda: (
        lambda path: types.SimpleNamespace(
            txts=["hello", 123], scores=[0.9, "bad"]))
    monkeypatch.setitem(sys.modules, "rapidocr", fake)
    out = adapters.OcrAdapter().read(img)
    assert out["ok"] is False and out["warning"]
    out = adapters.ImageUnderstandingAdapter().understand(
        img, vision=lambda path: "x" * 200001)
    assert out["ok"] is False and out["truncated"] is True


def test_csv_bounded_truncation_and_group_collisions(tmp_path):
    from friday.abilities.adapters import (
        _analyse_rows, _read_csv_bounded, _render_data_facts)
    path = tmp_path / "d.csv"
    path.write_text("amount,amount,region\n1,2," + "x" * 10001 + "\n", encoding="utf-8")
    rows, cols, truncated = _read_csv_bounded(path)
    assert truncated is True
    facts = _analyse_rows(
        [{"amount": "1", "region": "x" * 201 + "A"},
         {"amount": "2", "region": "x" * 201 + "B"}],
        ["amount", "region"])["facts"]
    assert list(facts["by_region"].values()) == [3]
    assert facts.get("truncated") is True
    text = _render_data_facts(
        "d", {"by_region": {f"r{i}": i for i in range(101)}},
        "test")
    assert "truncated" in text


def test_chat_data_roots_and_inline_truncation(tmp_path):
    from friday.abilities.adapters import chat_data_answer
    out = chat_data_answer(
        "total amount in data.csv", roots=iter([tmp_path] * 21))
    assert out["ok"] is False and out["truncated"] is True
    out = chat_data_answer("total amount in data.csv", roots=123)
    assert out["ok"] is False
    big = "amount,total,status\n" + "1,2,completed\n" * 50002
    out = chat_data_answer("total amount\n" + big)
    assert out["ok"] is False and out["truncated"] is True


def test_scanner_empty_and_media_empty_not_ok(monkeypatch, tmp_path):
    from friday.abilities import adapters
    monkeypatch.setattr(adapters.shutil, "which",
                        lambda name: "/usr/bin/" + name)
    runner = types.SimpleNamespace(run=lambda *a, **k:
        types.SimpleNamespace(ok=True, stdout="", stderr="",
                              detail="", returncode=0,
                              timed_out=False, truncated=False))
    out = adapters.SecurityScannerAdapter("gitleaks").scan(
        tmp_path, runner=runner)
    assert out["ok"] is False
    runner2 = types.SimpleNamespace(run=lambda *a, **k:
        types.SimpleNamespace(ok=True, stdout="{}", stderr="",
                              detail="", returncode=0,
                              timed_out=False, truncated=False))
    out = adapters.MediaAdapter().probe(
        tmp_path / "x.mp4", runner=runner2)
    assert out["ok"] is False
    runner3 = types.SimpleNamespace(run=lambda *a, **k:
        types.SimpleNamespace(
            ok=True, returncode=0, timed_out=False,
            truncated=False, detail="", stderr="",
            stdout="ffmpeg version 6\nconfiguration: "
                   "--enable-nonfree"))
    out = adapters.MediaAdapter().licence(runner=runner3)
    assert out["nonfree_build"] is True
    assert "LGPL-class" not in out["detail"]


def test_registry_licence_groq_and_unverified():
    from friday.abilities.registry import Ability, AbilityRegistry
    for licence, pinned, module in (
            ("GNU General Public License v3", "x==1", "x"),
            ("CC BY-NC 4.0", "x==1", "x"),
            ("MIT", "groq==1.0", "x"),
            ("MIT", "x==1", "groq_client")):
        reg = AbilityRegistry.__new__(AbilityRegistry)
        reg.abilities = {}
        with pytest.raises(ValueError):
            reg.register(Ability(
                "a1", "A", "p", licence, "files", "python",
                module=module, pinned=pinned))
    reg = AbilityRegistry(
        spec_probe=lambda module: True,
        version_probe=lambda dist: "9.9")
    status = reg.status("trafilatura")
    # trafilatura has a builtin fallback; duckdb too. Use polars
    # (no fallback) for the load refusal.
    status = reg.status("polars")
    assert status["state"] == "present_unverified"
    assert status["usable_now"] is False
    with pytest.raises(Exception):
        reg.load("polars")


def test_research_success_and_safe_hit_and_gather_dedupe(
        monkeypatch):
    from friday.capabilities.research import ResearchResult
    assert not ResearchResult(
        "q", 1, ["https://user:pass@example.com"], "text").success
    assert not ResearchResult(
        "q", 1, ["http://127.0.0.1/admin"], "text").success
    from friday.capabilities import web_search
    assert web_search._safe_hit_url("http://127.0.0.1/x") == ""
    assert web_search._safe_hit_url("http://2130706433/x") == ""
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    monkeypatch.setenv("JARVIS_DRY_RUN", "0")
    hit = web_search.SearchHit(
        url="https://example.com/a", snippet="real", title="t")
    monkeypatch.setattr(
        web_search, "http_search",
        lambda *a, **k: web_search.SearchOutcome(
            hits=[hit, hit], ok=True))
    from friday.verification.evidence_law import ExecutionEvidence
    result = web_search.gather(
        "q", ExecutionEvidence(), max_sources=2,
        fetch=lambda *a, **k: types.SimpleNamespace(
            status=404, text=""))
    assert result.sources_read == 1


def test_web_agent_signature_truncation_parse_final_url():
    from friday.capabilities.web_agent import WebAgent
    agent = WebAgent.__new__(WebAgent)
    assert agent._parse(
        '{"action":"done","action":"stuck"}')["action"] == "stuck"
    assert agent._parse(
        '{"action":"done"} {"action":"stuck"}')["action"] == "stuck"
    src = _read("friday/capabilities/web_agent.py")
    assert "sig_text[:20]" not in src
    assert "decision payload too long" in src
    assert "_landed_url_ok" in src


def test_verification_wall_normalisation():
    from friday.capabilities.verification_wall import (
        _url_is_wall, _wall_state)
    assert _url_is_wall("https://example.com/captcha.html")
    browser = types.SimpleNamespace(
        available=True,
        current_url=lambda: "https://example.com/",
        read_text=lambda n: "x" * 600
        + " Verify you\u2019re human")
    assert _wall_state(browser) is True
    browser.read_text = lambda n: "ver\u200bify you are human"
    assert _wall_state(browser) is True


def test_shell_csp_caps_and_distribution_gates():
    from friday.shell.validate import (
        _validate_csp, validate_capabilities, validate_latest_json,
        validate_tauri_config)
    problems = _validate_csp(
        "default-src 'self' http://127.0.0.1:8801; "
        "frame-src http://127.0.0.1:8801; "
        "img-src https://evil.example; "
        "font-src https://evil.example")
    assert any("img-src" in p for p in problems)
    assert any("font-src" in p for p in problems)
    assert any("script-src missing" in p for p in problems)
    caps = {"a": {"identifier": "a", "windows": ["panel"],
                  "permissions": ["core:window:allow-show"],
                  "remote": {"urls": ["https://evil.example"]}}}
    assert validate_capabilities(caps, {"panel"})
    caps = {"a": {"identifier": "a", "windows": ["panel"],
                  "permissions": [{"identifier": "fs:allow-read",
                                   "allow": [{"path": "/"}]}]}}
    assert validate_capabilities(caps, {"panel"})
    import base64
    sig = base64.b64encode(
        b"untrusted comment: x\n"
        + base64.b64encode(b"XX" + b"y" * 72)
        + b"\ntrusted comment: x\n").decode()
    problems = validate_latest_json({
        "version": "1.0.0",
        "platforms": {"windows-x86_64": {
            "url": "https://127.0.0.1/update.exe",
            "signature": sig}}})
    assert any("private" in p for p in problems)
    assert any("74-byte" in p for p in problems)
    conf = json.loads(_read("shell/src-tauri/tauri.conf.json"))
    conf["app"]["windows"] = conf["app"]["windows"] * 300
    assert any("too many windows" in p
               for p in validate_tauri_config(conf))


def test_worker_terminal_corrupt_and_bridge_static(tmp_path):
    src = _read("cloudflare-queue/worker.js")
    assert "changes !== 1" in src
    assert "racedTerminal" in src
    bridge = _read("shell/src/bridge.js")
    assert "decodeURIComponent" in bridge
    assert 'toLowerCase() !== "x-api-key"' in bridge
    # Node harness: corrupt stored status is a terminal duplicate,
    # never a fresh queued success. Fakes only.
    harness = tmp_path / "harness.mjs"
    harness.write_text("""
import worker from %s;
const secret = "kX9f2mQ7pL4vN8sR1tW6yB3cD5eG0hJ2";
async function sign(bodyText) {
  const enc = new TextEncoder();
  const digest = await crypto.subtle.digest(
    "SHA-256", enc.encode(bodyText));
  const bodyHash = [...new Uint8Array(digest)]
    .map(b => b.toString(16).padStart(2, "0")).join("");
  const ts = String(Math.floor(Date.now() / 1000));
  const nonce = "nonce-1234567890";
  const canonical = ["v2", "dev1", "POST", "/v1/tasks", ts,
    nonce, bodyHash].join("\\n");
  const key = await crypto.subtle.importKey(
    "raw", enc.encode(secret), {name: "HMAC", hash: "SHA-256"},
    false, ["sign"]);
  const mac = await crypto.subtle.sign(
    "HMAC", key, enc.encode(canonical));
  const sig = [...new Uint8Array(mac)]
    .map(b => b.toString(16).padStart(2, "0")).join("");
  return {ts, nonce, sig};
}
async function payloadHash(goal, kind, payload) {
  const enc = new TextEncoder();
  const canonical = JSON.stringify({goal, kind, payload});
  // keys already sorted in this literal order goal/kind/payload
  const digest = await crypto.subtle.digest(
    "SHA-256", enc.encode(canonical));
  return [...new Uint8Array(digest)]
    .map(b => b.toString(16).padStart(2, "0")).join("");
}
const hash = await payloadHash("g", "gui", {});
const body = JSON.stringify({
  idempotency_key: "k1", goal: "g", kind: "gui", payload: {},
  payload_hash: hash,
  expires_at: Math.floor(Date.now() / 1000) + 3600});
const {ts, nonce, sig} = await sign(body);
const env = {JARVIS_QUEUE_SECRET: secret, DB: {prepare(sql) {
  return {bind(...args) { return {
    first: async () => sql.includes("FROM tasks")
      ? {device_id: "dev1", payload_hash: hash,
         status: "weird-corrupt"} : null,
    run: async () => ({meta: {changes: 1}}),
    all: async () => ({results: []}),
  }; }};
}}};
const req = new Request("https://queue.example/v1/tasks", {
  method: "POST", body,
  headers: {"x-jarvis-device": "dev1",
    "x-jarvis-timestamp": ts, "x-jarvis-nonce": nonce,
    "x-jarvis-signature": sig}});
const resp = await worker.fetch(req, env);
const out = await resp.json();
console.log(resp.status, out.terminal, out.duplicate);
""" % json.dumps((ROOT / "cloudflare-queue" / "worker.js").as_uri()), encoding="utf-8")
    proc = subprocess.run(
        ["node", str(harness)], capture_output=True, text=True,
        timeout=30, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "409 true true"


def test_build_installer_requirement_and_lock_slips():
    bi = _load("bi38", "scripts/build_installer.py")
    names = bi._requirement_names(
        "-e git+https://example.com/x#egg=groq\n"
        "groq (==1.0)\n--index-url https://evil.example\n")
    assert "groq" in names
    assert "__unscanned_requirement_line__" in names
    errors = bi._lock_hash_errors(
        "foo==1 \\\n    --index-url https://evil.example \\\n"
        "    --hash=sha256:" + "a" * 64 + "\n")
    assert errors
    assert bi._OWNER_ACTION_MARKERS == (
        "updater pubkey is a placeholder", "Cargo.lock missing",
        "bundle.createUpdaterArtifacts must be true")
    src = _read("scripts/build_installer.py")
    assert "is_symlink" in src.split("def dry_run")[1]


def test_first_run_groq_weak_and_port():
    fr = _load("first_run38", "packaging/first_run.py")
    assert fr._is_placeholder("gsk_" + "a" * 30) is True
    assert fr._is_placeholder("sk-12345678") is True
    with pytest.raises(ValueError):
        fr._parse_port("٨٨٠١")
