"""Audit docs19 holdouts: README + top-level/docs truth vs code.

Defects pinned (present on base 493e8b7): twelve top-level docs
(BLOCKERS, COGNITIVE_SYSTEM_COMPLETE, CURRENT_PHASE,
CURRENT_PROJECT_STATE, FRIDAY_ARCHITECTURE_AUDIT, HANDOFF_*,
NEXT_TASK, OWNER_ACTION_REQUIRED, RESOURCE_EVALUATION, ROADMAP,
TRUTH_REPORT) presented FRIDAY branding, Groq-as-fallback,
voice-era behaviour and dead commands as current with no
superseded marker; OWNER_ACTION_REQUIRED even told the reader to
kill Chrome and use a dedicated profile. Current docs also
claimed: personal data could go to NVIDIA via a toggle (code
hard-blocks/strips it), no root LICENSE/NOTICE (both exist,
Apache-2.0), Piper TTS fallback (dropped, GPL), a removed
second STT engine as the STT path (TinyASR is the only
engine), deleted
friday/brain/{memory_import,people}.py and
friday/human/route_planner.py as live modules, a reranker in
production embeddings (adapter exists, never injected), an
installer icon warning (icons exist), agent resume/parallel
research as wired, and README/QUICKSTART never stated voice is
off by default. Six lines carried a real Windows username path.

These tests are general: any future doc that reintroduces the
same classes of stale claim fails, whoever writes it.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOP = sorted(ROOT.glob("*.md"))
DOCS = [p for p in sorted((ROOT / "docs").glob("*.md"))
        if not p.name.startswith("audit-")]
ALL_DOCS = TOP + DOCS
# Docs that claim to describe the product as it is now.
CURRENT_NAMES = {"README.md", "SECURITY.md", "NOTICE.md"}


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def _is_historical(p: Path) -> bool:
    head = _text(p)[:2500].lower()
    return ("superseded" in head or "historical" in head
            or "branch snapshot" in head
            or "slice completion note" in head)


def _current_docs():
    out = []
    for p in ALL_DOCS:
        if p.parent == ROOT and p.name not in CURRENT_NAMES:
            continue
        if _is_historical(p):
            continue
        out.append(p)
    return out


def test_every_top_level_doc_is_current_or_marked_historical():
    for p in TOP:
        if p.name in CURRENT_NAMES:
            continue
        assert _is_historical(p), (
            f"{p.name} is neither a current doc nor marked "
            "historical/superseded near the top; stale FRIDAY/Groq/"
            "voice-era claims must not read as current instructions")


def test_current_docs_never_present_groq_as_supported():
    ok_ctx = re.compile(
        r"(?i)\b(no|not|never|removed|rejected|banned|dropped|"
        r"ignored|stripped|forbidden|legacy|owner decision)\b")
    for p in _current_docs():
        for i, line in enumerate(_text(p).splitlines(), 1):
            if "groq" in line.lower():
                assert ok_ctx.search(line), (
                    f"{p.relative_to(ROOT)}:{i} mentions Groq "
                    "without a removed/banned context; Groq is "
                    "banned, never a supported provider")


def test_no_secret_shaped_strings_or_user_paths_in_docs():
    secret = re.compile(
        r"(nvapi-[A-Za-z0-9_\-]{10,}|sk-or-[A-Za-z0-9_\-]{10,}"
        r"|\bgsk_[A-Za-z0-9]{10,}|\bgh[pousr]_[A-Za-z0-9]{10,}"
        r"|\bAKIA[A-Z0-9]{16}|\bAIza[A-Za-z0-9_\-]{10,}"
        r"|[Bb]earer\s+[A-Za-z0-9_\-\.]{20,})")
    assign = re.compile(
        r"(?i)(api[_-]?key|token|secret|password)\s*[:=]\s*"
        r"[\"']?([^\s\"'`]{8,})")
    placeholder = re.compile(
        r"(?i)redacted|placeholder|example|your|replace|xxx|"
        r"<[^>]+>|\.\.\.|get-content|\$env|\$\{")
    for p in ALL_DOCS:
        for i, line in enumerate(_text(p).splitlines(), 1):
            assert not secret.search(line), (
                f"{p.relative_to(ROOT)}:{i} secret-shaped string")
            m = assign.search(line)
            if m:
                assert placeholder.search(line), (
                    f"{p.relative_to(ROOT)}:{i} credential "
                    "assignment with a non-placeholder value")
            for um in re.finditer(r"[Cc]:\\Users\\([^\\\s`]+)", line):
                assert um.group(1) in ("<user>", "%USERNAME%"), (
                    f"{p.relative_to(ROOT)}:{i} real Windows "
                    "username path in docs; use <user>")


def test_current_doc_links_resolve():
    for p in _current_docs():
        for m in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", _text(p)):
            url = m.group(1).strip()
            if url.startswith(("http://", "https://", "#", "mailto:")):
                continue
            target = (p.parent / url.split("#")[0]).resolve()
            assert target.exists(), (
                f"{p.relative_to(ROOT)} dead link: {url}")


def test_current_doc_repo_paths_exist():
    # Intentionally absent and documented as missing/not-ready.
    allowed_missing = {"shell/src-tauri/Cargo.lock"}
    path_re = re.compile(
        r"`((?:friday|jarvis|docs|scripts|shell|packaging|tests|"
        r"cloudflare-queue)/[A-Za-z0-9_./\-]+)`")
    for p in _current_docs():
        for line in _text(p).splitlines():
            if "~~" in line:  # struck-through deleted module
                continue
            for m in path_re.finditer(line):
                rel = m.group(1).rstrip(".,:;")
                if "*" in rel or "<" in rel or rel in allowed_missing:
                    continue
                assert (ROOT / rel).exists(), (
                    f"{p.relative_to(ROOT)} references missing "
                    f"path {rel}")


def test_readme_and_quickstart_state_voice_off_and_canonical_install():
    for name in ("README.md", "docs/QUICKSTART.md"):
        t = _text(ROOT / name).lower()
        assert "off by default" in t and "voice" in t, (
            f"{name} must state voice is off by default / opt-in")
        assert ("pip install -c constraints.txt -r requirements.txt"
                in t), f"{name} lost the canonical install command"
        assert "python start_jarvis.py" in t
    assert (ROOT / "start_jarvis.py").is_file()
    assert (ROOT / "packaging" / "first_run.py").is_file()


def test_documented_port_matches_server_default():
    server = _text(ROOT / "friday" / "api" / "server.py")
    m = re.search(r"DEFAULT_PORT\s*=\s*(\d+)", server)
    assert m is not None, "DEFAULT_PORT not found in server code"
    port = m.group(1)
    assert port == "8801"
    assert f"127.0.0.1:{port}/panel" in _text(
        ROOT / "docs" / "QUICKSTART.md")


def test_licence_claims_match_license_and_notice():
    licence = _text(ROOT / "LICENSE")
    assert "Apache License" in licence and "Version 2.0" in licence
    for name in ("README.md", "NOTICE.md"):
        t = _text(ROOT / name)
        assert "Apache" in t and "GPL" in t, (
            f"{name} must state Apache-2.0 plus the GPL "
            "bundled-installer caveat")
    stale = re.compile(
        r"(?i)(no root `?LICENSE|LICENSE is a flagged placeholder"
        r"|no `LICENSE`/`NOTICE`)")
    for p in _current_docs():
        for i, line in enumerate(_text(p).splitlines(), 1):
            if stale.search(line):
                assert re.search(r"(?i)\b(was|at slice|formerly)\b",
                                 line), (
                    f"{p.relative_to(ROOT)}:{i} stale licence "
                    "claim; LICENSE (Apache-2.0) and NOTICE.md exist")


def test_env_vars_named_in_current_docs_exist_in_code():
    code = ""
    for base in ("friday", "jarvis", "packaging", "scripts"):
        for p in (ROOT / base).rglob("*.py"):
            code += _text(p)
    # External tools' variables, not read by this codebase.
    external = ("TAURI_",)
    for p in _current_docs():
        for name in sorted(set(re.findall(
                r"\b((?:JARVIS|FRIDAY)_[A-Z0-9_]+)\b", _text(p)))):
            if name.startswith(external):
                continue
            assert name in code, (
                f"{p.relative_to(ROOT)} names env var {name} "
                "that no shipped code reads")


def test_nine_toggles_claim_matches_profile_model():
    tree = ast.parse(_text(ROOT / "friday" / "profile" / "model.py"))
    toggles = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and getattr(
                node.target, "id", "") == "TOGGLES":
            toggles = [k.value for k in node.value.keys]
    assert toggles == [
        "browser", "email", "files", "messaging", "coding",
        "shopping_payments", "voice_listening",
        "proactive_scheduled", "system_control"], toggles
    # Voice off in every preset is a code floor; docs must not
    # claim a preset or default turns it on.
    for p in _current_docs():
        for i, line in enumerate(_text(p).splitlines(), 1):
            assert not re.search(
                r"(?i)voice.{0,30}(on by default|enabled by default"
                r"|always on|preset turns voice on)", line), (
                f"{p.relative_to(ROOT)}:{i} voice-on-by-default "
                "claim contradicts the code floor")
