"""Live validation — prove the REAL pipeline works end-to-end, safely.

This is the honest confidence step the Truth Report demanded: a real NVIDIA
inference run through the full operator (discover -> plan -> execute -> verify
-> repair), producing a REAL file with REAL LLM content, verified by the
Evidence Law.

SAFETY: this uses a FILE-ONLY goal. No browser, no app launches, no keyboard/
mouse. Nothing phantom can open. dry-run is explicitly OFF here (this is a
real run), but the goal cannot trigger any visible/external action — only
content generation + local file creation.

Run:  python scripts/live_validate.py
"""

import os
import sys
import time

# Real run: dry-run OFF (this script only does generate + file, nothing visible)
from pathlib import Path as _Path
sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
# Live run: FRIDAY_DRY_RUN=1 aborts in main(); never
# silently override the operator safety setting.
# Belt-and-suspenders: forbid any browser/app path for this validation.
os.environ["FRIDAY_REQUIRE_REAL_CHROME"] = "0"
os.environ["AUTO_LAUNCH_CHROME"] = "0"



def build_router():
    from friday.models.router import ModelRouter
    from friday.models.providers.nvidia_provider import NvidiaProvider

    router = ModelRouter()
    nvidia = NvidiaProvider()
    used = []
    if nvidia.available is True:
        router.register_provider(nvidia)
        used.append(f"NVIDIA ({len(nvidia.models)} models)")
    return router, used


def main() -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    from pathlib import Path
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parent.parent / '.env')
    except Exception:
        pass
    print("=" * 70)
    print("LIVE VALIDATION — real LLM, file-only goal (nothing phantom can open)")
    print("=" * 70)

    router, used = build_router()
    if not used:
        print("[FAIL] No model provider available. Check NVIDIA_API_KEY.")
        return 1
    print("Providers:", ", ".join(used))

    from friday.operator import Operator

    # FILE-ONLY goal: produce content + save. No browser/app capability.
    goal = ("Write a concise 6-line explanation of what makes a good unit test, "
            "and save it to a file called good_unit_tests.md")
    print(f"\nGOAL: {goal}\n")

    operator = Operator(model_router=router, browser_controller=None, max_iterations=2)

    t0 = time.time()
    outcome = operator.run(goal)
    elapsed = time.time() - t0

    print(f"--- OUTCOME (in {elapsed:.1f}s) ---")
    print(f"completed        : {outcome.completed}")
    print(f"requirements_met : {outcome.requirements_met}/{outcome.requirements_total}")
    print(f"created_files    : {outcome.created_files}")
    print(f"content (preview): {outcome.final_content[:200]!r}")

    print("\n--- TRACE ---")
    for line in outcome.trace:
        print(f"  {line}")

    # Verify the file truly exists with real content.
    ok = outcome.completed is True
    file_ok = False
    for f in outcome.created_files:
        if os.path.exists(f) and os.path.getsize(f) > 0:
            file_ok = True
            print(f"\n[VERIFIED] Real file on disk: {f} ({os.path.getsize(f)} bytes)")
            print("--- FILE CONTENT ---")
            with open(f, encoding="utf-8", errors="replace") as fh:
                print(fh.read(600))

    print("\n" + "=" * 70)
    ok = ok and file_ok
    if ok:
        print("RESULT: REAL pipeline works — live NVIDIA inference produced a real,")
        print("        verified file through the full operator loop. [OK]")
        return 0
    print("RESULT: No verified file produced. See trace above for the honest reason.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
