"""Audit-dead holdouts (2026-12-23): retired dead chapters,
harnesses, unregistered settings, B023 late-binding closures.

See docs/audit-dead-kernel-chapters.md for the retirement
decisions record. The dead inventory is resolved: the scan
guards below keep DEAD_MODULES/DEAD_DEFS empty, so any new
dead module/def fails here.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRIDAY = ROOT / "friday"

# ---------------------------------------------------------------- settings

NEW_KEYS = {
    "browser.cdp_endpoint": ("str", ""),
    "browser.extension_lane": ("bool", False),
    "browser.adopt_existing_tab": ("bool", False),
    "cloud.device_id": ("str", ""),
    "perception.unknown_ui_research": ("bool", True),
    "terminal.root": ("str", ""),
    "router.allow_personal_providers": ("str", ""),
}

# Consumed but deliberately NOT registered, with reasons. Adding
# a key here needs the same justification in registry.py.
UNREGISTERED_OK = {
    # Removed toggle; migration-only reads (REMOVED_SETTINGS).
    "background.dedicated_chrome_enabled",
    # Audit-only legacy detection; exact approval is a hard
    # floor, a toggle would imply it can be weakened.
    "payments.exact_approval",
    # Hard-blocked and stripped at router construction; a
    # toggle would imply NVIDIA personal can be unlocked.
    "router.allow_personal_nvidia",
    # List of provider dicts; registry has no list type and
    # profile import strips router.* authority keys.
    "router.custom_providers",
}


def test_newly_registered_settings_match_consumer_defaults():
    from friday.profile.registry import core_registry
    reg = core_registry()
    for key, (typ, default) in NEW_KEYS.items():
        spec = reg.spec(key)  # KeyError if unregistered again
        assert spec.type == typ, key
        assert spec.default == default, key
        assert spec.validate(default) == default
    # resolve() now accepts them (UI/import path) and defaults
    # preserve prior implicit behaviour.
    resolved = reg.resolve({})
    for key, (_typ, default) in NEW_KEYS.items():
        assert resolved[key] == default
    resolved = reg.resolve({"terminal.root": "/tmp/x",
                            "browser.extension_lane": True})
    assert resolved["terminal.root"] == "/tmp/x"
    assert resolved["browser.extension_lane"] is True


def test_deliberately_unregistered_stay_unregistered():
    from friday.profile.registry import core_registry
    reg = core_registry()
    for key in UNREGISTERED_OK:
        assert not reg.has(key), (
            f"{key} registered: re-check the hard-floor / "
            "list-type reasoning in registry.py first")


def test_every_literal_consumed_setting_is_registered_or_justified():
    from friday.profile.registry import core_registry
    reg = set(core_registry().keys())
    pat = re.compile(
        r'''(?:\.get\(|settings\[)\s*["']'''
        r'''([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)["']''', re.S)
    unregistered = {}
    for path in FRIDAY.rglob("*.py"):
        text = path.read_text(errors="ignore", encoding="utf-8")
        for match in pat.finditer(text):
            key = match.group(1)
            if key not in reg and key not in UNREGISTERED_OK:
                unregistered.setdefault(key, []).append(
                    str(path.relative_to(ROOT)))
    assert not unregistered, (
        "settings consumed but unsettable in UI (register in "
        f"core_registry or justify): {unregistered}")


# ------------------------------------------------------- dead spec chapters

# Retired 2026-12-23 (owner decision): every module/def in the
# former inventory was deleted (recoverable via git history)
# except StructuredFailure, which is wired into
# friday.memory.failure_memory. See the decisions record in
# docs/audit-dead-kernel-chapters.md.
RETIRED_MODULE_FILES = [
    "friday/actions/browser.py", "friday/api/schemas/errors.py",
    "friday/api/schemas/events.py", "friday/benchmarks/suite.py",
    "friday/deliberation/deliberator.py",
    "friday/deliberation/expanded_utility.py",
    "friday/deliberation/utility.py",
    "friday/kernel/contracts/environment.py",
    "friday/kernel/contracts/resource.py",
    "friday/kernel/contracts/sensor.py",
    "friday/kernel/echo_runtime.py", "friday/memory/runtime.py",
    "friday/motor/video.py", "friday/overlay/hover.py",
    "friday/overlay/tracking.py", "friday/perception/fusion.py",
    "friday/perception/observation.py",
    "friday/planner/replanner.py", "friday/temporal/clock.py",
    "friday/temporal/deadlines.py",
    "friday/windows/credentials.py", "friday/windows/devices.py",
    "friday/windows/input.py", "friday/windows/notify.py",
    "friday/windows/office.py", "friday/windows/packages.py",
    "friday/windows/sta.py", "friday/windows/system.py",
    "friday/memory/episodic.py", "friday/memory/procedural.py",
    "friday/memory/semantic.py", "friday/memory/working.py",
    "friday/world/objects.py", "friday/world/world_model.py",
    "friday/world/worlds.py",
]


def test_retired_dead_modules_stay_deleted():
    present = [rel for rel in RETIRED_MODULE_FILES
               if (ROOT / rel).exists()]
    assert not present, (
        f"retired dead modules reappeared: {present}; wiring a "
        "chapter back is a deliberate change to "
        "docs/audit-dead-kernel-chapters.md + this guard")
    assert (ROOT / "docs" / "audit-dead-kernel-chapters.md").exists()


def test_structured_failure_wired_into_failure_memory(tmp_path):
    """The one wired surface: record_structured consumes a real
    StructuredFailure through its typed fields, and duck-typed
    objects keep the previous behaviour."""
    from types import SimpleNamespace

    from friday.memory.failure_memory import FailureMemory
    from friday.verification.failure import (
        FailureDomain, Severity, StructuredFailure)

    fm = FailureMemory(store_path=str(tmp_path / "fm.json"))
    fm.record_structured(StructuredFailure(
        domain=FailureDomain.EXECUTION, severity=Severity.HIGH,
        category="timeout", message="slow", requirement="open app",
        capability="desktop", recoverable=True))
    fm.record_structured(SimpleNamespace(
        requirement="open app", domain="execution",
        category="timeout", capability="desktop", environment="",
        goal_id="", severity=3, message="slow", recoverable=True))
    records = fm.recall(capability="desktop")
    assert len(records) == 2
    assert {r.domain for r in records} == {"execution"}
    assert {r.category for r in records} == {"timeout"}


# ---------------------------------------------------------------- harnesses

def test_harnesses_never_imported_by_production_and_not_shipped():
    offenders = []
    for path in FRIDAY.rglob("*.py"):
        rel = path.relative_to(ROOT).as_posix()
        if rel in ("friday/motor/harness.py",
                   "friday/overlay/harness.py"):
            continue
        text = path.read_text(errors="ignore", encoding="utf-8")
        if re.search(r"(?:from|import)\s+friday\."
                     r"(?:motor|overlay)\.harness\b", text):
            offenders.append(rel)
    assert not offenders, offenders
    spec = (ROOT / "packaging" / "jarvis-daemon.spec").read_text(encoding="utf-8")
    assert '"friday.motor.harness"' in spec
    assert '"friday.overlay.harness"' in spec


# --------------------------------------------------------------------- B023

B023_FILES = [
    "friday/benchmarks/speed.py",
    "friday/safety/web_fetch.py",
    "friday/signin/core.py",
]


def _late_binding_closures(tree):
    """B023-lite: closure inside a loop referencing a name
    assigned in that loop without binding it as a default."""
    problems = []

    def assigned_names(node):
        names = set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and isinstance(
                    sub.ctx, ast.Store):
                names.add(sub.id)
        return names

    def visit(node, loop_assigned):
        if isinstance(node, (ast.For, ast.While)):
            loop_assigned = loop_assigned | assigned_names(node)
        if isinstance(node, (ast.FunctionDef, ast.Lambda)) \
                and loop_assigned:
            bound = {a.arg for a in node.args.args}
            bound |= {a.arg for a in node.args.kwonlyargs}
            # Body only: defaults evaluate in the enclosing
            # scope (that is the binding fix), and names the
            # closure itself assigns are its locals.
            body = node.body if isinstance(node, ast.Lambda) \
                else ast.Module(body=node.body, type_ignores=[])
            loaded = {n.id for n in ast.walk(body)
                      if isinstance(n, ast.Name)
                      and isinstance(n.ctx, ast.Load)}
            bound |= assigned_names(body)
            for name in sorted((loaded & loop_assigned) - bound):
                problems.append(
                    f"line {node.lineno}: closure late-binds "
                    f"loop variable {name!r}")
            # Defaults are evaluated in the enclosing scope; do
            # not descend with the same loop set into the body
            # for names this closure binds.
            loop_assigned = loop_assigned - bound
        for child in ast.iter_child_nodes(node):
            visit(child, loop_assigned)

    visit(tree, set())
    return problems


def test_no_b023_late_binding_in_fixed_files():
    for rel in B023_FILES:
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        problems = _late_binding_closures(tree)
        assert not problems, f"{rel}: {problems}"


def test_signin_sink_binds_password_field_per_iteration():
    """Functional shape of the signin fix: each sink must type
    into the field captured at its own iteration, not the last."""
    sinks = []
    for field in ("field-a", "field-b"):
        sinks.append(lambda secret, _field=field: (_field, secret))
    assert [s("pw") for s in sinks] == [
        ("field-a", "pw"), ("field-b", "pw")]
    source = (FRIDAY / "signin" / "core.py").read_text(encoding="utf-8")
    assert "_field=pw_field" in source


# ------------------------------------------- dead inventory scan (round 9)
# docs/audit-dead-kernel-chapters.md is the decisions record;
# the inventory is resolved, so these scan-based guards keep
# the dead sets empty: a new dead module/def fails here.

# Memory tiers resolved 2026-12-25 (overnight memtiers): the
# JSON tier stores duplicated ProfileMemory kinds +
# MemoryBrain's own tiers, so they were retired and the tier
# views on SingularMemory completed over the singular store
# (store/recall/scoped forget/secret screen/persistence;
# tests/friday/test_overnight_memtiers_holdouts.py). The dead
# inventory is empty again.
DEAD_MODULES = set()

# Live entrypoints / build-only: no production importer by
# design (documented in the inventory doc section 3).
ENTRYPOINT_ONLY = {
    "friday.benchmarks.__main__", "friday.daemon.__main__",
    "friday.motor.harness", "friday.overlay.harness",
    "friday.shell", "friday.shell.validate",
    "jarvis.api", "jarvis.api.server",
}

# Public defs (span >= 20 lines) in live modules with no
# production caller and no same-file use.
# suite68 inventoried the crazy59 window_state judges here
# pending surface enumeration; crazy99 wired them (surface
# enumerates windows+monitors into Observation.window_state,
# executor/occlusion/title-resolution/layout-restore judge
# through them), so the inventory is empty again.  Any new
# dead def still fails.  capped_read was retired instead
# (every fetch lane is pinned_fetch/pinned_stream now).
DEAD_DEFS = set()

# Deliberate retired fail-closed stub; RETIRED_REASON is live.
_DEAD_DEF_EXEMPT = {("friday.capabilities.desktop_agent",
                     "DesktopAgent")}

_SCAN_CACHE = None


def _production_scan():
    global _SCAN_CACHE
    if _SCAN_CACHE is not None:
        return _SCAN_CACHE
    paths = sorted((ROOT / "friday").rglob("*.py")) + sorted(
        (ROOT / "jarvis").rglob("*.py"))

    def modname(p):
        parts = list(p.relative_to(ROOT).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(parts)

    mods = {modname(p): p for p in paths}
    info = {}

    def parse(mod, path, want_defs=True):
        tree = ast.parse(path.read_text(errors="ignore", encoding="utf-8"))
        imports, names, attrs, defs = [], set(), set(), []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports += [(a.name, None) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = mod.split(".")
                    pkg = base if path.name == "__init__.py" \
                        else base[:-1]
                    if node.level > 1:
                        pkg = pkg[:len(pkg) - (node.level - 1)]
                    target = ".".join(
                        pkg + ([node.module] if node.module else []))
                else:
                    target = node.module or ""
                for a in node.names:
                    imports.append((target, a.name))
                    if f"{target}.{a.name}" in mods:
                        imports.append((f"{target}.{a.name}", None))
            elif isinstance(node, ast.Name) and isinstance(
                    node.ctx, ast.Load):
                names.add(node.id)
            elif isinstance(node, ast.Attribute):
                attrs.add(node.attr)
        if want_defs:
            for node in tree.body:
                if isinstance(node, (ast.ClassDef, ast.FunctionDef,
                                     ast.AsyncFunctionDef)):
                    defs.append((node.name, node.lineno,
                                 getattr(node, "end_lineno",
                                         node.lineno)))
        return {"imports": imports, "names": names,
                "attrs": attrs, "defs": defs,
                "is_init": path.name == "__init__.py",
                "user_only": not want_defs}

    for mod, path in mods.items():
        info[mod] = parse(mod, path)
    # CI workflow entrypoint scripts are live callers, not
    # dead code's hiding place: a def only the Windows proof
    # trial calls (substrate_trial_verdict) is used in
    # production CI.  Scripts a workflow actually runs count
    # as def users; arbitrary scripts/ files do not (legacy
    # script-only surfaces were retired, see the doc).
    # user_only entries are def users only: they are not
    # scanned for dead defs and do not count as module
    # importers in the module scan below.
    workflows = ROOT / ".github" / "workflows"
    if workflows.is_dir():
        for wf in sorted(workflows.iterdir()):
            if wf.suffix not in (".yml", ".yaml"):
                continue
            text = wf.read_text(errors="ignore",
                                encoding="utf-8")
            for rel in re.findall(
                    r"python3?\s+(scripts/[\w./-]+\.py)", text):
                path = ROOT / rel
                if path.is_file():
                    mod = ".".join(
                        Path(rel).with_suffix("").parts)
                    info[mod] = parse(mod, path,
                                      want_defs=False)
    _SCAN_CACHE = (mods, info)
    return _SCAN_CACHE


def _ancestors(mod):
    parts = mod.split(".")
    return [".".join(parts[:i]) for i in range(1, len(parts) + 1)]


def _live_def_users(info, mod, name, script_users=True):
    """Non-__init__ production modules outside DEAD_MODULES that
    import `name` from `mod`/an ancestor package, or import
    `mod`/ancestor and reference the name.  CI workflow
    entrypoint scripts count as def users unless
    ``script_users`` is False (module candidacy stays a
    production-importer question, so ENTRYPOINT_ONLY
    modules a workflow script calls remain inventoried
    there, e.g. friday.shell.validate via build_installer)."""
    users = set()
    for other, data in info.items():
        if other == mod or data["is_init"] \
                or other in DEAD_MODULES:
            continue
        if data.get("user_only") and not script_users:
            continue
        imp_mods = {m for m, _ in data["imports"]}
        imp_names = {(m, n) for m, n in data["imports"] if n}
        if any((a, name) in imp_names for a in _ancestors(mod)):
            users.add(other)
        elif imp_mods & set(_ancestors(mod)) and (
                name in data["names"] or name in data["attrs"]):
            users.add(other)
    return users


def test_dead_module_inventory_matches_scan():
    mods, info = _production_scan()
    importers = {m: set() for m in mods}
    for mod, data in info.items():
        if data["is_init"] or data.get("user_only"):
            continue
        for target, _name in data["imports"]:
            for anc in _ancestors(target):
                if anc in mods and anc != mod:
                    importers[anc].add(mod)
    candidates = set()
    for mod in mods:
        if mod in ("friday", "jarvis"):
            continue
        if importers[mod] - DEAD_MODULES:
            continue
        live_defs = [n for n, _lo, _hi in info[mod]["defs"]
                     if not n.startswith("_")
                     and _live_def_users(info, mod, n,
                                         script_users=False)]
        if not live_defs:
            candidates.add(mod)
    expected = DEAD_MODULES | ENTRYPOINT_ONLY
    assert candidates == expected, (
        f"dead-module drift: new dead {sorted(candidates - expected)}; "
        f"wired/retired {sorted(expected - candidates)} — update "
        "docs/audit-dead-kernel-chapters.md + DEAD_MODULES/"
        "ENTRYPOINT_ONLY in the same change")


def test_dead_def_inventory_matches_scan():
    _mods, info = _production_scan()
    found = set()
    for mod, data in info.items():
        if mod in DEAD_MODULES or mod in ENTRYPOINT_ONLY:
            continue
        for name, lo, hi in data["defs"]:
            if name.startswith("_") or hi - lo + 1 < 20:
                continue
            if name in data["names"]:
                continue  # same-file use: registry/internal
            if (mod, name) in _DEAD_DEF_EXEMPT:
                continue
            if not _live_def_users(info, mod, name):
                found.add((mod, name))
    assert found == DEAD_DEFS, (
        f"dead-def drift: new dead {sorted(found - DEAD_DEFS)}; "
        f"wired/retired {sorted(DEAD_DEFS - found)} — update "
        "docs/audit-dead-kernel-chapters.md + DEAD_DEFS in the "
        "same change")


def test_shell_validator_build_only_not_shipped():
    spec = (ROOT / "packaging" / "jarvis-daemon.spec").read_text(encoding="utf-8")
    assert '"friday.shell.validate"' in spec.split("excludes=")[1]
    hidden = spec.split("hiddenimports=[")[1].split("]")[0]
    assert '"friday.shell"' not in hidden
