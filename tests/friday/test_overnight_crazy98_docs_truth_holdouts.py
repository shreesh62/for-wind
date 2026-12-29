"""Crazy98 docs-truth holdouts: shipped docs must match the tree.

Defects pinned (present at base 959ee234): README/pc-verify/
spec-compliance never stated the actual last PC proof
(2026-12-24 smoke 4/4 once, full T01-T20 3 PASS / 17 FAIL,
overnight VM work not PC-proven, T21 not sent);
repair-cloud-shell still called observer live-read a stub after
observer41 wired the live preview; router.md sent users to a
"Settings -> Providers" section the panel does not have (it is
the Model providers section); docs/architecture, docs/reviews,
docs/validation and research/ described the retired kernel /
JSON memory tiers / FRIDAY era with no superseded banner.

The remaining tests pin the machine-checkable claims that were
verified true at base so they cannot silently rot: referenced
paths, entrypoints and flags, documented env vars and settings,
licence consistency, derived counts, internal links, and no
overclaim or personal data in the current docs.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CURRENT = (
    "README.md", "docs/QUICKSTART.md", "docs/brain.md",
    "docs/router.md", "docs/profile.md", "docs/windows.md",
    "docs/conversation-daemon.md", "docs/repair-cloud-shell.md",
    "docs/pc-verify.md", "docs/spec-compliance.md",
    "docs/legacy-quarantine.md", "docs/profile-backup.md",
    "docs/motor-skill.md", "docs/overlay-cursor-progress.md",
    "docs/release-signing.md", "SECURITY.md", "NOTICE.md",
    "packaging/README.md", "shell/README.md",
    "cloudflare-queue/README.md",
)


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _flat(rel: str) -> str:
    return " ".join(_text(rel).split())


def test_pc_proof_status_is_stated_honestly():
    for rel in ("README.md", "docs/pc-verify.md",
                "docs/spec-compliance.md"):
        flat = _flat(rel)
        assert "2026-12-24" in flat, rel
        assert "4/4" in flat, rel
        assert "3 PASS / 17 FAIL" in flat, rel
        assert "not PC-proven" in flat, rel
    readme = _flat("README.md")
    assert "T21" in readme and "not been sent" in readme
    assert "voice is off and last" in readme


def test_no_overclaim_phrases_in_readme_or_quickstart():
    banned = ("perfect", "guarantee", "production-ready",
              "production ready", "fully working", "100%",
              "ready to use", "works flawlessly")
    for rel in ("README.md", "docs/QUICKSTART.md"):
        low = _text(rel).lower()
        for phrase in banned:
            assert phrase not in low, f"{rel} overclaims: {phrase}"


def test_observer_and_router_section_names_are_current():
    repair = _flat("docs/repair-cloud-shell.md")
    assert "live-read is still a stub" not in repair
    assert "live preview is wired" in repair
    router = _text("docs/router.md")
    assert "Settings ->" not in router
    assert "Model providers" in router
    # The panel heading the docs point at really exists.
    assert "Model providers" in _text("friday/ui/panel.html")


def test_historical_docs_carry_superseded_banner():
    stale = []
    for sub in ("docs/architecture", "docs/reviews",
                "docs/validation", "research/evaluations"):
        stale += sorted((ROOT / sub).glob("*.md"))
    stale.append(ROOT / "research/README.md")
    assert len(stale) >= 30
    for path in stale:
        head = path.read_text(encoding="utf-8")[:900]
        assert "Historical / superseded" in head, (
            f"{path.relative_to(ROOT)} lacks a superseded banner")
        assert "spec-compliance" in head, path


def test_referenced_repo_paths_in_current_docs_exist():
    # Cargo.lock is documented as explicitly missing (owner/Windows
    # action); everything else a current doc names must exist.
    allowed_missing = {"shell/src-tauri/Cargo.lock"}
    assert "Cargo.lock" in _text("docs/release-signing.md")
    assert "missing" in _flat("docs/release-signing.md")
    pat = re.compile(
        r"`((?:friday|jarvis|docs|scripts|packaging|shell|"
        r"cloudflare-queue|tests|research)/[A-Za-z0-9_./\\-]+)`")
    for rel in CURRENT:
        for match in pat.finditer(_text(rel)):
            target = match.group(1).replace("\\", "/").rstrip(".,)")
            if target in allowed_missing:
                continue
            assert (ROOT / target).exists(), (
                f"{rel} references missing path {target}")


def test_documented_entrypoints_and_flags_exist():
    for rel in ("start_jarvis.py", "main.py",
                "packaging/first_run.py",
                "scripts/build_installer.py",
                "scripts/make_latest_json.py",
                "jarvis/api/server.py", "friday/api/server.py",
                "friday/daemon/__main__.py",
                "friday/hardening/doctor.py",
                "friday/motor/harness.py",
                "friday/overlay/harness.py"):
        assert (ROOT / rel).is_file(), rel
    assert "--no-input" in _text("packaging/first_run.py")
    installer = _text("scripts/build_installer.py")
    for flag in ("--dry-run", "--for-distribution",
                 "--strict-release"):
        assert flag in installer, flag
    latest = _text("scripts/make_latest_json.py")
    for flag in ("--version", "--url", "--sig-file", "--out"):
        assert flag in latest, flag
    daemon = _text("friday/daemon/__main__.py")
    for action in ("run", "status", "pause", "resume", "kill",
                   "reset-kill", "stop", "install-autostart",
                   "uninstall-autostart"):
        assert f'"{action}"' in daemon, action
    assert "--root" in daemon
    assert '"--out"' in _text("friday/motor/harness.py")
    assert '"--out"' in _text("friday/overlay/harness.py")


def test_documented_env_vars_exist_in_code():
    # TAURI_SIGNING_PRIVATE_KEY* are read by the Tauri CLI, not by
    # this repo; JARVIS_QUEUE_SECRET is read by the Worker.
    external = {"TAURI_SIGNING_PRIVATE_KEY",
                "TAURI_SIGNING_PRIVATE_KEY_PASSWORD"}
    code = ""
    for base in ("friday", "jarvis", "packaging", "scripts",
                 "cloudflare-queue", "shell/src", "shell/src-tauri/src"):
        for path in (ROOT / base).rglob("*"):
            if path.is_file() and path.suffix in (
                    ".py", ".js", ".rs", ".toml", ".ps1"):
                code += path.read_text(
                    encoding="utf-8", errors="ignore")
    code += _text(".env.example")
    documented = set()
    for rel in CURRENT:
        documented |= set(re.findall(
            r"\b(?:JARVIS|FRIDAY|REMOTE|CHROME)_[A-Z0-9_]+\b",
            _text(rel)))
    assert documented, "no env vars found in current docs"
    for name in sorted(documented - external):
        assert name in code, f"documented env var {name} not in code"


def test_documented_settings_exist_in_code():
    code = ""
    for path in (ROOT / "friday").rglob("*.py"):
        code += path.read_text(encoding="utf-8", errors="ignore")
    prefixes = ("apps", "brain", "browser", "cloud", "escalation",
                "files", "memory", "people", "repair", "router",
                "shell", "terminal")
    documented = set()
    for rel in CURRENT:
        documented |= set(re.findall(
            r"`((?:%s)\.[a-z][a-z0-9_.]+)`" % "|".join(prefixes),
            _text(rel)))
    # router.allow_personal_nvidia is documented as stripped/ignored
    # legacy config; it must still be named in code that strips it.
    documented = {n for n in documented
                  if not n.endswith((".py", ".md", ".json", ".toml"))}
    assert documented
    for name in sorted(documented):
        assert name in code, f"documented setting {name} not in code"


def test_nine_toggles_match_code():
    from friday.profile.model import PRESETS, TOGGLES

    assert len(TOGGLES) == 9
    for preset in PRESETS.values():
        assert set(preset) == set(TOGGLES)
        assert preset["voice_listening"].name == "OFF"
    assert "nine" in _flat("README.md").lower()
    assert "nine toggles" in _flat("docs/profile.md").lower()


def test_licence_strings_are_consistent():
    assert "Apache License" in _text("LICENSE")
    assert "Version 2.0" in _text("LICENSE")
    for rel in ("README.md", "NOTICE.md", "docs/router.md",
                "packaging/README.md"):
        assert "Apache-2.0" in _text(rel) or \
            "Apache License" in _text(rel), rel
    # GPL bundled-installer caveat must travel with the licence.
    for rel in ("README.md", "NOTICE.md", "packaging/README.md"):
        assert "GPL" in _text(rel), rel
    package = json.loads(_text("shell/package.json"))
    assert package["license"] == "Apache-2.0"
    assert 'license = "Apache-2.0"' in _text(
        "shell/src-tauri/Cargo.toml")


def test_counts_in_docs_are_derived_from_tree():
    total = len(list((ROOT / "friday").rglob("*.py"))) + \
        len(list((ROOT / "jarvis").rglob("*.py")))
    guard = _text("tests/friday/test_nonvoice_wiring_guard.py")
    cli_block = guard.split("CLI_ONLY = {", 1)[1].split("}", 1)[0]
    cli_only = len(re.findall(r'"friday\.', cli_block))
    for rel in ("docs/spec-compliance.md",
                "docs/legacy-quarantine.md"):
        flat = _flat(rel)
        assert f"{total} modules" in flat or \
            f"{total} production modules" in flat, rel
        assert f"{total - cli_only} reachable" in flat, rel
        assert f"{cli_only} explicit" in flat, rel
    notice = _flat("NOTICE.md")
    for lock in ("requirements-lock-windows.txt",
                 "requirements-lock-linux.txt"):
        count = len(re.findall(
            r"^[A-Za-z0-9_.-]+==", _text(lock), re.M))
        assert f"({count} packages)" in notice, lock
    models = _text("friday/onboarding/models.py")
    downloads = len(re.findall(r"_spec\(id=", models))
    assert f"All {downloads} onboarding" in notice


def test_internal_links_in_shipped_docs_resolve():
    shipped = [ROOT / rel for rel in CURRENT]
    shipped += sorted(ROOT.glob("*.md"))
    shipped += sorted((ROOT / "docs").glob("*.md"))
    for path in shipped:
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"\[[^\]]*\]\(([^)]+)\)", text):
            url = match.group(1).strip().strip("<>").split()[0]
            if url.startswith(("http", "mailto", "#")):
                continue
            target = url.split("#")[0]
            if target:
                assert (path.parent / target).exists(), (
                    f"{path.relative_to(ROOT)} broken link {url}")


def test_current_docs_carry_no_personal_data_or_secrets():
    # NOTICE.md's copyright line is the one legitimate name.
    for rel in CURRENT:
        if rel == "NOTICE.md":
            continue
        text = _text(rel)
        assert "Shreesh" not in text, rel
        assert "Karande" not in text, rel
    for rel in CURRENT:
        text = _text(rel)
        assert not re.search(
            r"(nvapi-[A-Za-z0-9]|sk-or-[A-Za-z0-9]|"
            r"ghp_[A-Za-z0-9]|AKIA[A-Z0-9]{16})", text), rel
    # Free-only model claims stay explicit in the user-facing docs.
    assert "no Groq" in _flat("README.md")
    assert ":free" in _text("docs/QUICKSTART.md")
    assert "never launches Chromium" in _flat("README.md")
    assert "Python 3.12" in _text("docs/QUICKSTART.md")
