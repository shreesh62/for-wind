"""M13 — live product-path session on the kernel execution path.

The parity harness runs both paths per scenario, but it does not run *the product*
with the kernel path as its execution default. This script closes that gap: it
builds the real FRIDAY API application with ``FRIDAY_USE_KERNEL_EXECUTION=1`` and
drives real goals through the real route
(``POST /api/command`` → ``FridayBridge.process`` → ``_execute_via_kernel`` →
``CognitiveKernel.submit_goal`` → ``GoalExecutionRuntime`` → ``Operator``).

Routing is not assumed, it is proven: kernel goal-lifecycle events are counted in
the kernel's own durable event log before and after each goal. A goal that took the
legacy branch would produce no ``goal.created`` there.

Nothing is fabricated: a goal that fails is reported as failed, and the script
changes no production default (the env flag is set for this process only and the
committed ``BridgeConfig.use_kernel_execution`` is left untouched).

Run it manually:

    python -m scripts.kernel_validation.live_kernel_session
    python -m scripts.kernel_validation.live_kernel_session --out docs/validation/LIVE_KERNEL_SESSION.md
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

# Real multi-step goals: each must classify above a simple action so the bridge
# takes its kernel branch. Deliberately generic (no site/app names, Axiom 15).
_GOALS = (
    "Research the latest stable Python release and write a short summary file.",
    "Find two facts about renewable energy and save them to a notes file.",
    "Research event-driven architecture and save a summary document to disk.",
)

_KERNEL_LIFECYCLE = ("goal.created", "goal.completed", "goal.failed")


def _default_store_path() -> Path:
    """The kernel's default durable event log (CognitiveKernel default store)."""
    return Path(os.path.expanduser("~/.friday/events/session.jsonl"))


def _read_events(path: Path) -> list:
    if not path.exists():
        return []
    events = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            continue
        # A non-object line is not an event row; counting it
        # (or crashing on .get) would corrupt the routing proof.
        if isinstance(event, dict):
            events.append(event)
    return events


def _parse_flag(name: str, default=None):
    for i, arg in enumerate(sys.argv):
        if arg == f"--{name}" and i + 1 < len(sys.argv):
            value = sys.argv[i + 1]
            # The next flag is not a value: --out --goal must
            # not write a report literally named "--goal".
            return value if not value.startswith("--") else None
        if arg.startswith(f"--{name}="):
            value = arg.split("=", 1)[1]
            return value if value and not value.startswith("--") \
                else None
    return default

def _write_text_atomic(out, text: str) -> Path:
    """Redacted, atomic, never-through-a-symlink report write.

    Reports can echo model/page text, so the shared
    friday.secrets_text policy runs before anything lands on
    disk; the write goes to a unique temp in the same directory
    and is renamed over the target (a pre-planted symlink at
    the target is refused, never followed).
    """
    import tempfile
    from friday.secrets_text import redact
    path = Path(out)
    if path.is_symlink():
        raise OSError(f"{path} is a symlink; refusing to write "
                      "through it")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=".report.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(redact(text))
        if path.is_symlink():
            raise OSError(f"{path} became a symlink; refusing "
                          "to write through it")
        tmp.replace(path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return path



def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - not all streams support reconfigure
        pass

    print("=" * 64)
    print("  FRIDAY — live product-path session on the KERNEL execution path")
    print("=" * 64)

    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("\n[abort] FRIDAY_DRY_RUN=1 — this session must be live to mean anything.")
        return 2

    # Process-local only: the committed BridgeConfig default is NOT changed.
    os.environ["FRIDAY_USE_KERNEL_EXECUTION"] = "1"
    import secrets as _secrets
    _existing_key = os.environ.get("REMOTE_API_KEY", "")
    if len(_existing_key) < 32 or len(set(_existing_key)) < 8 \
            or _existing_key.strip() != _existing_key:
        # Never a known weak key: generate an ephemeral strong
        # one for this in-process session.
        os.environ["REMOTE_API_KEY"] = _secrets.token_urlsafe(32)
    api_key = os.environ["REMOTE_API_KEY"]

    try:
        from fastapi.testclient import TestClient
    except ImportError as exc:
        print(f"\n[abort] fastapi/testclient unavailable: {exc}")
        return 2

    from friday.api.server import create_app

    print("\n[info] building the REAL application (kernel execution enabled)...")
    app = create_app()
    client = TestClient(app)

    store = _default_store_path()
    print(f"[info] kernel event log: {store}")

    rows = []
    for goal in _GOALS:
        before = _read_events(store)
        n_before = sum(1 for e in before if e.get("event_type") in _KERNEL_LIFECYCLE)

        print(f"\n    [goal] {goal[:70]} ... ", end="", flush=True)
        started = time.perf_counter()
        response = client.post(
            "/api/command", json={"text": goal}, headers={"X-API-Key": api_key}
        )
        elapsed = time.perf_counter() - started

        payload = response.json() if response.status_code == 200 else {}
        if not isinstance(payload, dict):
            payload = {}
        after = _read_events(store)
        new_lifecycle = [
            str(e.get("event_type"))
            for e in after[len(before):]
            if e.get("event_type") in _KERNEL_LIFECYCLE
        ]
        n_after = sum(1 for e in after if e.get("event_type") in _KERNEL_LIFECYCLE)
        via_kernel = n_after > n_before

        rows.append({
            "goal": goal,
            "http": response.status_code,
            "ok": payload.get("ok") is True,
            "mode": payload.get("mode", ""),
            "complexity": payload.get("complexity", ""),
            "handled": payload.get("handled"),
            "seconds": round(elapsed, 1),
            "via_kernel": via_kernel,
            "kernel_events": new_lifecycle,
            "response": str(payload.get("text", ""))[:400],
            "error": str(payload.get("error", "") or ""),
        })
        print(
            f"http={response.status_code} ok={payload.get('ok')} "
            f"via_kernel={via_kernel} events={new_lifecycle} ({elapsed:.1f}s)",
            flush=True,
        )

    status = client.get("/api/status", headers={"X-API-Key": api_key})
    status_payload = status.json() if status.status_code == 200 else {}
    if not isinstance(status_payload, dict):
        status_payload = {}

    report = _render(rows, status_payload, store)
    # Redact once, before console and disk alike: goal responses
    # can echo secret-looking text and neither copy may keep it.
    try:
        from friday.secrets_text import redact as _redact
        report = _redact(report)
    except Exception:
        report = "[report withheld: redaction unavailable]"
    print("\n" + report)

    out = _parse_flag("out")
    if out:
        try:
            _write_text_atomic(out, report)
            print(f"[ok] session report written to {out}")
        except OSError as exc:
            print(f"[warn] could not write report to {out}: {exc}")

    routed = sum(1 for r in rows if r["via_kernel"])
    succeeded = sum(1 for r in rows if r["ok"])
    print(f"\n[summary] routed via kernel: {routed}/{len(rows)} | "
          f"succeeded: {succeeded}/{len(rows)}")
    # Non-zero exit when the kernel path was not actually exercised, so this
    # cannot be mistaken for evidence it did not produce.
    return 0 if routed == len(rows) and succeeded == len(rows) else 1


def _render(rows, status_payload, store: Path) -> str:
    rows = [r for r in rows if isinstance(r, dict)] \
        if isinstance(rows, (list, tuple)) else []
    if not isinstance(status_payload, dict):
        status_payload = {}
    routed = sum(1 for r in rows if r.get("via_kernel") is True)
    succeeded = sum(1 for r in rows if r.get("ok") is True)
    lines = [
        "# Live Product-Path Session — Kernel Execution",
        "",
        "Real application (`friday.api.server.create_app`) built with",
        "`FRIDAY_USE_KERNEL_EXECUTION=1`, driven through the real route",
        "`POST /api/command`. Routing is proven by counting kernel goal-lifecycle",
        "events in the kernel's own durable log, not assumed.",
        "",
        f"- Kernel event log: `{store}`",
        f"- Goals run: **{len(rows)}**",
        f"- Routed via the kernel: **{routed}/{len(rows)}**",
        f"- Succeeded: **{succeeded}/{len(rows)}**",
        "",
        "| Goal | HTTP | ok | Mode | Cx | Via kernel | Kernel events | Seconds |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {str(r.get('goal', ''))[:52]} | {r.get('http')} | {r.get('ok')} | {r.get('mode')} "
            f"| {r.get('complexity')} | {r.get('via_kernel')} | {', '.join(str(e) for e in r.get('kernel_events') or [])} "
            f"| {r.get('seconds')} |"
        )
    lines.append("")
    for r in rows:
        lines.append(f"### {str(r.get('goal', ''))[:70]}")
        lines.append("")
        lines.append(f"- via kernel: {r.get('via_kernel')} (events: {r.get('kernel_events')})")
        if r.get("response"):
            lines.append(f"- response: {r.get('response')}")
        if r.get("error"):
            lines.append(f"- error: {r.get('error')}")
        lines.append("")
    if status_payload:
        lines.append("## Application status after the session")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(status_payload, indent=2, default=str)[:2000])
        lines.append("```")
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover - manual live entry point
    raise SystemExit(main())
