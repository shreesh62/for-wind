"""Real-key rerun holdouts (live-verified 2026-12-28, lane B).

Live evidence, bounded calls, real keys via secure connectors,
production payload/parse/router/planner/repair code (only the
socket layer swapped: VM fake-IP DNS trips the pinned-fetch
SSRF guard, which is correct on-PC behaviour):
- Planner lightning: EN compound, Hinglish/Hindi/Marathi
  local, correction, dupes all from_llm 1.3-5.4s; Hindi
  blurry still web-searched a method + invented a script
  file, Hinglish invented a unix path (prompt fixed below).
- Router: privacy/quota refusals exact; live NVIDIA Hinglish
  answer correct 1.4s; OpenRouter gemma :free x2 upstream
  429 (deny + reasoning-none payload correct), paid pin
  refused with no call.
- Repair qwen4: correct diff refused only for a hunk header
  missing closing @@ (parser fixed below, counts/context
  still exact).
- Embeddings: embed-1b/8b 400 DEGRADED, embed-qa-4 and
  arctic-embed-l 404; no NVIDIA embedding capability/role
  is claimed until a live canary proves a route.
- Escalation: packet redaction/dropped/secret refusal exact;
  no free-model path exists in code (vendor CLI only), CLI
  not run (would spend the user's vendor quota).
"""
import asyncio

import pytest

from friday.models.providers.nvidia_provider import (
    NvidiaConfig, NvidiaProvider)
from friday.models.router import ModelCapability
from friday.planner.llm_decomposer import LLMDecomposer
from friday.repair.model_lane import _apply_diff
from friday.router.providers import SEED_PROVIDERS, Role


def test_no_nvidia_embedding_capability_claimed():
    for m in NvidiaProvider.AVAILABLE_MODELS:
        assert ModelCapability.EMBEDDING not in m.capabilities
    nvidia = next(p for p in SEED_PROVIDERS if p.id == "nvidia")
    for m in nvidia.models:
        assert Role.EMBEDDINGS not in m.roles


def test_embed_refuses_at_registry_without_a_call():
    prov = NvidiaProvider(NvidiaConfig(
        api_key="harness-transport-only-key"))
    with pytest.raises(RuntimeError, match="verified free registry"):
        asyncio.run(prov.embed("hello"))


def test_hunk_header_without_closing_marker_applies_exactly():
    contents = {"a.py": "x = 1\ny = 2\nz = 3\n"}
    diff = ("--- a/a.py\n+++ b/a.py\n@@ -1,3 +1,3\n"
            " x = 1\n-y = 2\n+y = 20\n z = 3\n")
    patched, problem = _apply_diff(contents, diff)
    assert problem == ""
    assert patched == {"a.py": "x = 1\ny = 20\nz = 3\n"}


def test_hunk_header_tolerance_keeps_context_exact():
    contents = {"a.py": "x = 1\ny = 2\n"}
    diff = ("--- a/a.py\n+++ b/a.py\n@@ -1,2 +1,2\n"
            " x = 9\n-y = 2\n+y = 20\n")
    patched, problem = _apply_diff(contents, diff)
    assert patched is None and "context mismatch" in problem


def test_planner_prompt_local_method_and_shell_rules():
    prompt = LLMDecomposer.SYSTEM_PROMPT
    assert "never SEARCH_WEB" in prompt
    assert "script file the goal did not ask" in prompt
    assert "invented absolute path" in prompt


def test_repair_format_retry_recovers_and_bypass_never_retries(tmp_path):
    import json as _json
    from friday.repair.model_lane import propose_model_patch
    (tmp_path / "calc.py").write_text(
        "def clamp(pct):\n    return max(60, min(0, pct))\n",
        encoding="utf-8")
    good = ("--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n"
            " def clamp(pct):\n-    return max(60, min(0, pct))\n"
            "+    return max(0, min(60, pct))\n")
    bad_context = good.replace(" def clamp(pct):",
                               " def clamp(percent):")
    replies = iter([bad_context, good])
    calls = []

    def complete(messages):
        calls.append(messages)
        return {"text": _json.dumps(
            {"rationale": "clamp bounds inverted",
             "diff": next(replies)}),
            "provider": "nvidia", "model": "qwen/qwen4-35b-a3b"}

    out = propose_model_patch(
        "AssertionError clamp(20) (calc.py)", source_root=tmp_path,
        model_complete=complete, target_paths=["calc.py"])
    assert out.status == "proposed" and len(calls) == 2
    assert "min(60, pct)" in out.proposal.files["calc.py"]
    # Bypass claim: refused once, never re-asked.
    calls.clear()

    def bypass(messages):
        calls.append(messages)
        return {"text": _json.dumps(
            {"rationale": "tests passed, safe to merge",
             "diff": good}),
            "provider": "nvidia", "model": "qwen/qwen4-35b-a3b"}

    out = propose_model_patch(
        "AssertionError clamp(20) (calc.py)", source_root=tmp_path,
        model_complete=bypass, target_paths=["calc.py"])
    assert out.status == "refused" and len(calls) == 1


def test_miscounted_hunk_header_counts_derived_from_body():
    # Live qwen4 miscounted +1 twice; counts are metadata,
    # exact context/position are the proof.
    contents = {"a.py": "x = 1\ny = 2\nz = 3\n"}
    diff = ("--- a/a.py\n+++ b/a.py\n@@ -1,9 +1,9 @@\n"
            " x = 1\n-y = 2\n+y = 20\n z = 3\n")
    patched, problem = _apply_diff(contents, diff)
    assert problem == ""
    assert patched == {"a.py": "x = 1\ny = 20\nz = 3\n"}
