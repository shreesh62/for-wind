"""Live verification of NVIDIA NIM provider + model router.

Run: python scripts/verify_nvidia.py
Requires NVIDIA_API_KEY in .env.
"""

import asyncio
import os
import sys
from pathlib import Path

# Ensure repo root is on path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))




async def main() -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    from friday.models.router import ModelRouter, ModelCapability
    from friday.models.providers.nvidia_provider import NvidiaProvider
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parent.parent / '.env')
    except Exception:
        pass
    failures = 0
    print("=" * 60)
    print("FRIDAY Model Router — Live Verification")
    print("=" * 60)

    # Initialize providers
    nvidia = NvidiaProvider()

    print(f"\nNVIDIA available: {nvidia.available}")
    if nvidia.available is not True:
        print("[FAIL] NVIDIA provider unavailable")
        return 1

    router = ModelRouter()
    if nvidia.available is True:
        router.register_provider(nvidia)
        print(f"NVIDIA models: {len(nvidia.models)}")

    print(f"\nAvailable providers: {router.get_available_providers()}")

    # Test 1: Reasoning task
    print("\n" + "-" * 60)
    print("TEST 1: Reasoning (should route to NVIDIA)")
    print("-" * 60)
    try:
        response = await router.complete(
            "In one sentence, what is the capital of France?",
            capability=ModelCapability.REASONING,
            max_tokens=50,
        )
        print(f"Provider used: {response.provider}")
        print(f"Model: {response.model_used}")
        print(f"Latency: {response.latency_ms:.0f}ms")
        print(f"Response: {(response.text or '')[:200]}")
        if not (response.text or "").strip():
            failures += 1
            print("FAILED: empty response")
        elif "Paris" not in response.text:
            failures += 1
            print("FAILED: answer does not name Paris")
        if "nvidia" not in str(response.provider).lower():
            failures += 1
            print("FAILED: response did not come from NVIDIA")
    except Exception as exc:
        failures += 1
        print(f"FAILED: {type(exc).__name__}")

    # Test 2: Conversation
    print("\n" + "-" * 60)
    print("TEST 2: Conversation")
    print("-" * 60)
    try:
        response = await router.complete(
            "Say hello in exactly 3 words.",
            capability=ModelCapability.CONVERSATION,
            max_tokens=20,
        )
        print(f"Provider used: {response.provider}")
        print(f"Response: {(response.text or '')[:200]}")
        if not (response.text or "").strip():
            failures += 1
            print("FAILED: empty response")
        if "nvidia" not in str(response.provider).lower():
            failures += 1
            print("FAILED: response did not come from NVIDIA")
    except Exception as exc:
        failures += 1
        print(f"FAILED: {type(exc).__name__}")

    # Usage stats
    print("\n" + "-" * 60)
    print("USAGE STATS")
    print("-" * 60)
    stats = router.get_usage_stats()
    print(f"Total requests: {stats.get('total_requests', 0)}")
    print(f"By provider: {stats.get('by_provider', {})}")
    print(f"Avg latency: {stats.get('avg_latency_ms', 0):.0f}ms")

    print("\n" + "=" * 60)
    print("Verification complete.")
    print("=" * 60)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
