"""Live multi-step validation — research on real Chrome → synthesize → save file.

Harder than the single web-agent goal: exercises the FULL operator loop with a
REAL browser doing REAL research (open pages, read), then LLM synthesis, then a
real file — verified by the Evidence Law. Dedicated CDP profile (no login).

Run:  python scripts/live_multistep.py
"""

import os, sys, time
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from pathlib import Path as _Path
sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
# Live run: FRIDAY_DRY_RUN=1 aborts in main(); never
# silently override the operator safety setting.
os.environ.setdefault("FRIDAY_SEARCH_ENGINE", "duckduckgo")


def _cdp_port() -> int:
    """CHROME_REMOTE_DEBUG_PORT, strictly parsed (default 9222).

    Only plain ASCII digits in 1024-65535: int() alone would
    accept " 9222 ", "+9222" and "9_222", silently honouring a
    port the operator did not plainly write.
    """
    raw = os.environ.get("CHROME_REMOTE_DEBUG_PORT")
    if raw is None:
        return 9222
    if not raw or len(raw) > 5 or not all(
            c in "0123456789" for c in raw) \
            or not 1024 <= int(raw) <= 65535:
        raise ValueError(
            "CHROME_REMOTE_DEBUG_PORT must be a plain port "
            f"number 1024-65535, got {raw!r}")
    return int(raw)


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
    from friday.actions.chrome_launcher import ensure_chrome_debug
    from friday.actions.browser_controller import BrowserController
    from friday.models.router import ModelRouter
    from friday.models.providers.nvidia_provider import NvidiaProvider
    from friday.operator import Operator

    print("=" * 70)
    print("LIVE MULTI-STEP - real Chrome research -> synthesize -> save")
    print("=" * 70)

    try:
        port = _cdp_port()
    except ValueError as exc:
        print(f"[FAIL] {exc}")
        return 2
    # ensure_chrome_debug verifies any existing endpoint's
    # identity/profile; a bare reachable port proves nothing.
    launch = ensure_chrome_debug(port=port, force_dedicated=True,
        explicit_dedicated_fallback=True)
    print(f"launch ok: {launch.ok} | dedicated: {launch.used_dedicated_profile}")
    if launch.ok is not True or launch.used_dedicated_profile is not True:
        print(f"[FAIL] CDP: {launch.error or 'not the dedicated profile'}")
        return 1

    controller = BrowserController(
        remote_debug_port=launch.port or port,
        require_real_chrome=True)
    if controller.start() is not True:
        print(f"[FAIL] controller: {controller.last_error}")
        return 1
    if controller.is_dedicated_fallback is not True:
        print(f"[FAIL] connected mode={controller.connection_mode} "
              "is not the verified dedicated fallback; refusing "
              "to operate an unverified profile")
        controller.stop()
        return 1
    print(f"connected: mode={controller.connection_mode}")

    router = ModelRouter()
    nv = NvidiaProvider()
    if nv.available is True:
        router.register_provider(nv)

    operator = Operator(model_router=router, browser_controller=controller,
                        max_iterations=2)

    goal = ("Research what the Python programming language is mainly used for, "
            "then write a concise 5-point summary and save it to a file called "
            "python_uses.md")
    print(f"\nGOAL: {goal}\n")

    t0 = time.time()
    outcome = operator.run(goal)
    elapsed = time.time() - t0

    print(f"--- OUTCOME (in {elapsed:.1f}s) ---")
    print(f"completed        : {outcome.completed}")
    print(f"requirements_met : {outcome.requirements_met}/{outcome.requirements_total}")
    print(f"created_files    : {outcome.created_files}")
    print("\n--- TRACE ---")
    for line in outcome.trace:
        print(f"  {line}")

    ok = outcome.completed is True
    file_ok = False
    for f in outcome.created_files:
        if os.path.exists(f) and os.path.getsize(f) > 0:
            file_ok = True
            print(f"\n[VERIFIED] {f} ({os.path.getsize(f)} bytes)")
            with open(f, encoding="utf-8", errors="replace") as fh:
                print("--- CONTENT ---")
                print(fh.read(700))

    print("\n" + "=" * 70)
    ok = ok and file_ok
    print("RESULT: live multi-step research+save WORKED [OK]" if ok
          else "RESULT: did not produce a verified file - see trace")
    print("=" * 70)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
