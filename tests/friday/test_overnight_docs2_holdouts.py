"""Overnight docs2 holdouts: current docs must match the tree.

Defects pinned (present at base 53b012b2): spec-compliance and
legacy-quarantine carried the 2026-12-20 module matrix
(288/276/12) after dead-code retirement changed the tree;
QUICKSTART told Linux/macOS to install the Windows binding
set; cloudflare-queue/README named the owner personally in
generic deploy steps; windows/motor/overlay docs listed
retired modules as live; profile.md claimed an ephemeral
guest profile that does not exist; repair-cloud-shell called
the updater "signed" while its pubkey is a placeholder.

These tests are general: counts are derived from the tree,
module tables are checked against files on disk, and any
future doc reintroducing the same classes of stale claim
fails, whoever writes it.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _production_module_count() -> int:
    mods = set()
    for base in ("friday", "jarvis"):
        for p in (ROOT / base).rglob("*.py"):
            parts = list(p.relative_to(ROOT).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts = parts[:-1]
            mods.add(".".join(parts))
    return len(mods)


def test_module_matrix_counts_match_tree():
    total = _production_module_count()
    guard = _text("tests/friday/test_nonvoice_wiring_guard.py")
    cli_block = guard.split("CLI_ONLY = {", 1)[1].split("}", 1)[0]
    cli_only = len(re.findall(r'"friday\.', cli_block))
    reachable = total - cli_only
    for rel in ("docs/spec-compliance.md",
                "docs/legacy-quarantine.md"):
        text = " ".join(_text(rel).split())
        assert f"{total} modules" in text or \
            f"{total} production modules" in text, (
                f"{rel} module total is stale; tree has {total}")
        assert f"{reachable} reachable" in text, (
            f"{rel} reachable count is stale; derived "
            f"{reachable} = {total} - {cli_only} CLI-only")
        assert f"{cli_only} explicit" in text, (
            f"{rel} CLI-only count is stale; guard lists "
            f"{cli_only}")


def test_quickstart_install_is_per_os():
    qs = _text("docs/QUICKSTART.md")
    linux = qs.split("## Linux/macOS", 1)[1].split("## Talk", 1)[0]
    install_lines = [ln for ln in linux.splitlines()
                     if ln.strip().startswith("pip install")]
    assert install_lines, "Linux/macOS section lost its install"
    for line in install_lines:
        assert "requirements-windows" not in line, (
            "Linux/macOS install must not pull the Windows "
            f"binding set: {line}")
    windows = qs.split("## Linux/macOS", 1)[0]
    assert "-r requirements-windows.txt" in windows


def test_generic_docs_name_no_owner_personally():
    # NOTICE.md copyright line is the one legitimate exception.
    for rel in ("cloudflare-queue/README.md", "docs/motor-skill.md",
                "docs/overlay-cursor-progress.md",
                "docs/repair-cloud-shell.md",
                "docs/component-gaps-closure.md",
                "docs/audit-dead-kernel-chapters.md",
                "README.md", "docs/QUICKSTART.md",
                "docs/spec-compliance.md", "docs/profile.md",
                "docs/windows.md", "docs/router.md",
                "docs/brain.md", "docs/conversation-daemon.md",
                "docs/pc-verify.md", "docs/release-signing.md",
                "packaging/README.md", "SECURITY.md"):
        assert "Shreesh" not in _text(rel), (
            f"{rel} names the owner personally; generic docs "
            "say 'the owner' (profile-based, nothing hard-coded)")


def test_module_tables_list_only_existing_modules():
    for rel, pkg in (("docs/windows.md", "friday/windows"),
                     ("docs/motor-skill.md", "friday/motor"),
                     ("docs/overlay-cursor-progress.md",
                      "friday/overlay")):
        for name in re.findall(r"\| `([a-z_]+\.py)` \|",
                               _text(rel)):
            assert (ROOT / pkg / name).exists(), (
                f"{rel} lists {pkg}/{name} as a live module "
                "but it does not exist (retired?)")


def test_no_unimplemented_feature_claimed_as_shipped():
    profile = _text("docs/profile.md")
    assert "ephemeral guest" not in profile or \
        "Not implemented" in profile.split("## Guest profile")[1]
    repair = _text("docs/repair-cloud-shell.md")
    assert "signed updater" not in repair, (
        "updater pubkey is still a placeholder; docs must not "
        "call the updater signed")
    spec = _text("docs/spec-compliance.md")
    voice_row = [ln for ln in spec.splitlines()
                 if ln.startswith("| Voice wake")]
    assert voice_row and "off by default" in voice_row[0] \
        and "T21" in voice_row[0], (
            "spec voice row must state voice-off-by-default "
            "and the gated T21 sequence")
