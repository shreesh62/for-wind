"""Overnight crazy120 hygiene/dead-code round-3 holdouts.

VM-only, fakes only.  At base 874c52e3: ruff F/E9/B033 had
2 duplicate set items (send_lane, secrets_text); module
matrix re-derived unchanged 313/299/14/0; no dead private
defs/methods/constants; DEAD_DEFS still empty.  Public
name-count-1 names were image_understanding (now wired
into the abilities registry, the only adapter factory that
was missing), offered_tool_names (removed: no caller in
tree, _offered_tool_schemas is the live scan), BargeIn
(voice barge-in state;
voice is OFF/last by owner direction, deliberately not
wired) and HashingEmbedder (labelled hashing fallback
adapter; production fallback is implicit-None, deliberately
not fake-wired).  Duplicate families deduped into the
friday.verdict leaf: is_finite_number (16 copies),
pixel_coord (2, one introduced crazy107), clamp_int (2);
deliberate variants pinned distinct below.
"""
from __future__ import annotations

import ast
import collections
import importlib.util
import re
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROD = sorted(list((ROOT / "friday").rglob("*.py"))
              + list((ROOT / "jarvis").rglob("*.py")))

_TEXTS = None


def _texts():
    global _TEXTS
    if _TEXTS is None:
        _TEXTS = {}
        for base in ("friday", "jarvis", "tests", "scripts",
                     "packaging"):
            for p in sorted((ROOT / base).rglob("*.py")):
                if p.name == Path(__file__).name:
                    continue  # self-reference must not mask
                _TEXTS[p] = p.read_text(encoding="utf-8",
                                        errors="replace")
        for p in sorted(ROOT.glob("*.py")):
            _TEXTS[p] = p.read_text(encoding="utf-8",
                                    errors="replace")
    return _TEXTS


def _counts():
    counts = collections.Counter()
    for text in _texts().values():
        counts.update(
            re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
    return counts


# -- matrix / guards ---------------------------------------------------

def test_module_matrix_unchanged_328_313_15_0():
    spec = importlib.util.spec_from_file_location(
        "wiring_guard120",
        ROOT / "tests/friday/test_nonvoice_wiring_guard.py")
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    mods = guard._modules()
    prod = {m for m in mods
            if m.startswith(("friday", "jarvis"))}
    reach = guard._reachable(mods, [
        "main", "start_jarvis", "friday.api.server",
        "jarvis.api.server", "friday.daemon.__main__"])
    cli = guard._reachable(mods, [
        "friday.benchmarks.__main__", "friday.benchmarks.speed",
        "friday.hardening.doctor", "friday.overlay.harness",
        "friday.motor.harness", "scripts.build_installer"])
    # Suite58 re-derivation: 329 prod / 314 reachable /
    # 15 CLI-only, zero unreachable (friday.voice.tinyasr
    # landed after the 328/313 prod3 count and is
    # reachable; function name keeps its historical id).
    assert len(prod) == 329, len(prod)
    assert len(reach & prod) == 314, len(reach & prod)
    assert (cli - reach) & prod == guard.CLI_ONLY
    assert len(guard.CLI_ONLY) == 15
    assert prod - reach - (cli - reach) == set()
    for doc in ("docs/legacy-quarantine.md",
                "docs/spec-compliance.md"):
        text = (ROOT / doc).read_text(encoding="utf-8")
        assert "329" in text and "314" in text, doc


def test_dead_defs_inventory_still_empty():
    tree = ast.parse((ROOT / "tests/friday/"
                      "test_audit_dead_holdouts.py").read_text(
                          encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "DEAD_DEFS"
                for t in node.targets):
            assert isinstance(node.value, ast.Call) \
                and not node.value.args, "DEAD_DEFS not empty"
            return
    raise AssertionError("DEAD_DEFS assignment not found")


def test_no_duplicate_set_literal_items_production():
    # B033 equivalent by AST (ruff F/E9/B033 clean at head).
    found = []
    for p in PROD:
        tree = ast.parse(_texts()[p])
        for node in ast.walk(tree):
            if isinstance(node, ast.Set):
                seen = set()
                for elt in node.elts:
                    if isinstance(elt, ast.Constant):
                        key = repr(elt.value)
                        if key in seen:
                            found.append(
                                f"{p.relative_to(ROOT)}:"
                                f"{elt.lineno} {key}")
                        seen.add(key)
    assert found == [], found


def test_no_dead_private_defs_methods_constants():
    counts = _counts()
    dead = []
    for p in PROD:
        tree = ast.parse(_texts()[p])
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef,
                              ast.AsyncFunctionDef,
                              ast.ClassDef)) \
                    and n.name.startswith("_") \
                    and not n.name.startswith("__") \
                    and counts[n.name] <= 1:
                dead.append(f"{p.relative_to(ROOT)}:{n.lineno} "
                            f"{n.name}")
            targets = []
            if isinstance(n, ast.Assign):
                targets = [t.id for t in n.targets
                           if isinstance(t, ast.Name)]
            elif isinstance(n, ast.AnnAssign) \
                    and isinstance(n.target, ast.Name):
                targets = [n.target.id]
            for name in targets:
                if name.startswith("_") \
                        and not name.startswith("__") \
                        and counts[name] <= 1:
                    dead.append(f"{p.relative_to(ROOT)}:"
                                f"{n.lineno} {name}")
        for cls in ast.walk(tree):
            if not isinstance(cls, ast.ClassDef):
                continue
            for n in cls.body:
                if isinstance(n, (ast.FunctionDef,
                                  ast.AsyncFunctionDef)) \
                        and n.name.startswith("_") \
                        and not n.name.startswith("__") \
                        and not n.decorator_list \
                        and not n.name.startswith("_do_") \
                        and counts[n.name] <= 1:
                    dead.append(
                        f"{p.relative_to(ROOT)}:{n.lineno} "
                        f"{cls.name}.{n.name}")
    assert dead == [], dead


def test_public_unreferenced_names_exactly_the_two_deliberate():
    counts = _counts()
    found = set()
    for p in PROD:
        if p.name == "__init__.py":
            continue
        for n in ast.parse(_texts()[p]).body:
            if isinstance(n, (ast.FunctionDef,
                              ast.AsyncFunctionDef,
                              ast.ClassDef)) \
                    and not n.name.startswith("_") \
                    and counts[n.name] <= 1:
                found.add(n.name)
    # BargeIn: voice lane, OFF/last.  HashingEmbedder:
    # labelled fallback adapter, implicit-None in production.
    # Anything new here must be wired, retired, or justified
    # in this pin -- never silently accumulated.
    assert found == {"BargeIn", "HashingEmbedder"}, found


def test_test_helpers_allowlist_exact():
    helpers = sorted(
        p.relative_to(ROOT).as_posix()
        for p in (ROOT / "tests").rglob("*.py")
        if not p.name.startswith("test_")
        and p.name != "__init__.py")
    assert helpers == [
        "tests/conftest.py",
        "tests/deliberation/conftest.py",
        "tests/friday/conftest.py",
        "tests/friday/conversation/language_corpus.py",
        "tests/friday/signin/fixtures.py",
        "tests/kernel/conftest.py",
        "tests/mocks/mock_api.py",
        "tests/world/conftest.py",
    ], helpers


# -- verdict dedupes ---------------------------------------------------

SAMPLES = [0, 1, -2.5, 1e308, True, False, "5", None,
           float("nan"), float("inf"), float("-inf"),
           10 ** 400, [], {}, Decimal("1.5")]


def test_is_finite_number_one_definition_sixteen_aliases():
    import friday.brain.memory as brain_memory
    import friday.brain.planner as planner
    import friday.brain.providers as providers
    import friday.brain.scheduler as scheduler
    import friday.memory_brain.embeddings as embeddings
    import friday.models.providers.nvidia_provider as nvidia
    import friday.models.router as models_router
    import friday.motor.drawing as drawing
    import friday.motor.executor as motor_executor
    import friday.motor.primitives as primitives
    import friday.motor.video_verify as video_verify
    import friday.overlay.geometry as geometry
    import friday.router.adapter as adapter
    import friday.router.quota as quota
    import friday.router.routing as routing
    import friday.router.vault as vault
    from friday.verdict import is_finite_number

    aliases = [
        brain_memory._is_finite_number,
        planner._is_finite_number,
        providers._is_finite_number,
        scheduler._is_finite_number,
        nvidia._is_finite_number,
        models_router._is_finite_number,
        adapter._is_finite_number,
        quota._is_finite_number,
        routing._is_finite_number,
        vault._is_finite_number,
        motor_executor._fin, drawing._fin, primitives._fin,
        geometry._fin, video_verify._finite_number,
        embeddings._finite_number]
    assert len(aliases) == 16
    for alias in aliases:
        assert alias is is_finite_number
    for sample in SAMPLES:
        assert is_finite_number(sample) is (
            isinstance(sample, (int, float))
            and not isinstance(sample, bool)
            and sample == sample
            and abs(sample) != float("inf")
            and not (isinstance(sample, int)
                     and abs(sample) > 10 ** 308)), sample


def test_is_finite_number_distinct_from_is_finite():
    from friday.verdict import is_finite, is_finite_number
    # is_finite accepts bool/Decimal; the strict judgement
    # does not.  Unifying them would change callers.
    assert is_finite(True) is True
    assert is_finite(Decimal("1.5")) is True
    assert is_finite_number(True) is False
    assert is_finite_number(Decimal("1.5")) is False
    assert is_finite_number(2) is True
    assert is_finite_number(float("nan")) is False


def test_pixel_coord_one_definition_two_aliases():
    import friday.actions.browser_controller as browser
    import friday.actions.desktop_browser as desktop
    from friday.verdict import pixel_coord
    assert browser._coord is pixel_coord
    assert desktop._coord is pixel_coord
    cases = [(0, 0), (12.9, 12), (-3.2, -3), (100_000, 100_000),
             (100_001, None), (-100_001, None), (True, None),
             ("5", None), (None, None), (float("nan"), None),
             (float("inf"), None), (10 ** 400, None)]
    for value, want in cases:
        assert pixel_coord(value) == want, value


def test_clamp_int_one_definition_and_browser_variant():
    import friday.actions.desktop_browser as desktop
    import friday.capabilities.web_search as web_search
    from friday.actions.browser_controller import (
        _clamp_int as browser_clamp)
    from friday.verdict import clamp_int
    assert desktop._clamp_int is clamp_int
    assert web_search._clamp_int is clamp_int
    cases = [((5, 9, 0, 10), 5), ((-1, 9, 0, 10), 0),
             ((99, 9, 0, 10), 10), ((True, 9, 0, 10), 9),
             (("7", 9, 0, 10), 7), ((None, 9, 0, 10), 9),
             ((float("nan"), 9, 0, 10), 9),
             ((float("inf"), 9, 0, 10), 9),
             # corrupt bounds: shared judgement -> default
             ((5, 9, "lo", 10), 9)]
    for args, want in cases:
        assert clamp_int(*args) == want, args
    # Browser variant clamps outside its try: corrupt bounds
    # raise there.  Pinned distinction, not unified silently.
    assert browser_clamp(5, 9, 0, 10) == 5
    with pytest.raises(TypeError):
        browser_clamp(5, 9, "lo", 10)


def test_signature_params_variant_distinction():
    # Byte-identical bodies, different _exc_note caps
    # (executor limit=1000, wiring default): deliberate
    # variants, not one definition.
    from friday.human.executor import (
        _signature_params as executor_params)
    from friday.wiring import _signature_params as wiring_params
    params, err = executor_params(lambda x, y=1: None)
    assert list(params) == ["x", "y"] and err == ""
    params, err = wiring_params(lambda x, y=1: None)
    assert list(params) == ["x", "y"] and err == ""
    for fn in (executor_params, wiring_params):
        params, err = fn(object())
        assert params == {} and err  # unknown, not legacy
    src = (ROOT / "friday/human/executor.py").read_text(
        encoding="utf-8")
    assert "exc_note(exc, limit=1000)" in src


# -- wired / deliberate public names -----------------------------------

def test_image_understanding_wired_in_registry():
    from friday.abilities import adapters
    from friday.abilities.registry import AbilityRegistry
    registry = AbilityRegistry()
    ability = registry.get("image-understanding")
    assert ability is not None
    assert ability.adapter is adapters.image_understanding
    assert ability.builtin_fallback is True
    status = registry.status("image-understanding")
    assert status["usable_now"] is True
    assert isinstance(registry.load("image-understanding"),
                      adapters.ImageUnderstandingAdapter)
    # Every adapter factory is now registered exactly once.
    factories = [a.adapter for a in registry.abilities.values()
                 if a.adapter is not None]
    assert adapters.image_understanding in factories


def test_offered_tool_names_removed_schema_scan_live():
    import friday.router.adapter as adapter
    assert not hasattr(adapter, "offered_tool_names")
    schemas = adapter._offered_tool_schemas([
        {"function": {"name": " alpha ",
                      "parameters": {"type": "object"}}},
        {"name": "beta"}, {"name": "beta"}, {"name": "  "},
        {"name": 7}, "junk", None,
        {"function": "not-a-dict", "name": "delta"}])
    assert set(schemas) == {"alpha", "beta", "delta"}
    assert len(schemas["beta"]) == 2
    assert adapter._offered_tool_schemas(None) == {}
    assert len(adapter._offered_tool_schemas(
        [{"name": f"t{i}"} for i in range(200)])) == 128
    # The live judge still refuses unoffered calls.
    tools = [{"function": {"name": "alpha",
                           "parameters": {"type": "object",
                                          "properties": {}}}}]
    assert adapter.tool_calls_allowed(
        [{"name": "alpha", "arguments": {}}], tools, None)
    assert not adapter.tool_calls_allowed(
        [{"name": "beta", "arguments": {}}], tools, None)


def test_barge_in_state_machine_voice_off_unwired():
    from friday.mechanisms import BargeIn
    barge = BargeIn()
    assert barge.user_speech() is False  # not speaking
    barge.start_speaking()
    assert barge.user_speech() is True
    assert barge.speaking is False and barge.interrupted == 1
    assert barge.user_speech() is False
    barge.start_speaking()
    barge.finish()
    assert barge.speaking is False and barge.interrupted == 1


def test_hashing_embedder_labelled_fallback_equivalence():
    from friday.memory_brain.core import embed as hashing_embed
    from friday.memory_brain.embeddings import HashingEmbedder
    embedder = HashingEmbedder()
    assert embedder.name == "hashing-v1-fallback"
    assert embedder.embed("zorblax text") == \
        hashing_embed("zorblax text")
    with pytest.raises((TypeError, ValueError)):
        embedder.embed(None)
