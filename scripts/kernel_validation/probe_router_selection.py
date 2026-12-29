"""Confirm the router now leads with a clean model for every capability, and that
a real end-to-end completion returns non-empty content fast. Diagnostic only."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))




async def main() -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[2] / '.env')
    except Exception:
        pass
    from friday.models.router import ModelCapability, ModelRouter
    from friday.models.providers.nvidia_provider import NvidiaProvider
    router = ModelRouter()
    nvidia = NvidiaProvider()
    if getattr(nvidia, "available", False) is not True:
        print("[warn] NVIDIA unavailable")
        return 1
    router.register_provider(nvidia)

    print("Primary model per capability (highest priority):")
    for cap in (
        ModelCapability.REASONING,
        ModelCapability.CODING,
        ModelCapability.CONVERSATION,
        ModelCapability.SUMMARIZATION,
        ModelCapability.CLASSIFICATION,
    ):
        best = router._best_model_for(nvidia, cap)
        print(f"  {cap.value:15s} -> {best}")
        if not best:
            print(f"[FAIL] no model for {cap.value}")
            return 1

    print("\nEnd-to-end router completions (should be non-empty, fast):")
    for cap in (ModelCapability.REASONING, ModelCapability.CODING, ModelCapability.CLASSIFICATION):
        t0 = time.perf_counter()
        resp = await router.complete(
            "In one short sentence, say hello.",
            capability=cap,
            max_tokens=64,
        )
        dt = time.perf_counter() - t0
        _raw = getattr(resp, "text", "")
        text = (_raw.replace("\n", " ")[:70]
                if isinstance(_raw, str) else "")
        print(f"  {cap.value:15s} model={resp.model_used} ({dt:.1f}s) text={text!r}")
        if not text.strip():
            print(f"[FAIL] empty completion for {cap.value}")
            return 1
    return 0  # every capability answered non-empty


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
