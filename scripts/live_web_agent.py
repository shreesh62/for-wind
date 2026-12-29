"""Live web-agent validation — real Chrome (CDP), real observe→decide→act loop.

Uses the dedicated CDP profile (100% reliable, no login needed) and a public
goal so it works regardless of Google's auth lock. Proves the generic web
agent operates a real browser: observe interactive elements -> LLM decides ->
act -> repeat -> done, with vision escalation available.

Run:  python scripts/live_web_agent.py
"""

import os
import sys
import time

# Force UTF-8 stdout so prints never crash on the cp1252 Windows console.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from pathlib import Path as _Path
sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
# Live run: FRIDAY_DRY_RUN=1 aborts in main(); never
# silently override the operator safety setting.
os.environ.setdefault("FRIDAY_SEARCH_ENGINE", "duckduckgo")



def build_router():
    from friday.models.router import ModelRouter
    from friday.models.providers.nvidia_provider import NvidiaProvider
    router = ModelRouter()
    nv = NvidiaProvider()
    if nv.available is True:
        router.register_provider(nv)
    return router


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
    from friday.capabilities.web_agent import WebAgent
    from friday.verification.evidence_law import ExecutionEvidence, EvidenceKind

    print("=" * 70)
    print("LIVE WEB AGENT - real Chrome, observe-decide-act on a public site")
    print("=" * 70)

    # Tier 2: dedicated CDP profile (reliable, no login needed).
    # ensure_chrome_debug verifies any existing endpoint's
    # identity/profile; a bare reachable port proves nothing.
    try:
        port = _cdp_port()
    except ValueError as exc:
        print(f"[FAIL] {exc}")
        return 2
    launch = ensure_chrome_debug(port=port, force_dedicated=True,
        explicit_dedicated_fallback=True)
    print(f"launch ok: {launch.ok} | dedicated: {launch.used_dedicated_profile}")
    if launch.ok is not True or launch.used_dedicated_profile is not True:
        print(f"[FAIL] could not bring up verified dedicated CDP: "
              f"{launch.error or 'not the dedicated profile'}")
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

    # Seed a starting page so the agent has somewhere to act.
    controller.navigate("https://en.wikipedia.org/wiki/Main_Page")
    time.sleep(1)

    router = build_router()
    evidence = ExecutionEvidence()
    agent = WebAgent(controller, router, max_steps=10)

    goal = ("On Wikipedia, use the search box to find the article about the "
            "Python programming language, open it, and confirm the article "
            "page is showing.")
    print(f"\nGOAL: {goal}\n")

    t0 = time.time()
    result = agent.run(goal, evidence=evidence)
    elapsed = time.time() - t0

    print(f"--- RESULT (in {elapsed:.1f}s) ---")
    print(f"achieved   : {result.achieved}")
    print(f"steps      : {result.steps_taken}")
    print(f"final_url  : {result.final_url}")
    if result.stuck_reason:
        print(f"stuck      : {result.stuck_reason}")
    print("\n--- HISTORY ---")
    for h in result.history:
        print(f"  {h}")

    navs = evidence.of_kind(EvidenceKind.NAVIGATION)
    shots = evidence.of_kind(EvidenceKind.SCREENSHOT)
    print(f"\nevidence: {len(navs)} navigations, {len(shots)} screenshots")
    if result.final_url:
        print(f"final URL contains 'Python': {'python' in result.final_url.lower()}")

    print("\n" + "=" * 70)
    # A search URL containing 'python' is not achievement.
    ok = result.achieved is True
    print("RESULT: web agent operated real Chrome successfully [OK]" if ok
          else "RESULT: did not reach the target — see history/stuck reason")
    print("=" * 70)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
