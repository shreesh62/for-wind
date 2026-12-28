"""Timed first-action latency harness (see
friday/benchmarks/first_action.py for what is measured and why).

Synthetic only: dry-run, voice off, temp profile/memory, stub
model, fake surface.  No PC, no network, no keys, nothing sent.
Forced env, not setdefault: a caller-exported FRIDAY_DRY_RUN=0
must not turn this into a live run.

Usage: python scripts/first_action_latency.py [--json] [--reps N]
       [--cold-reps N] [--no-cold]
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["FRIDAY_DRY_RUN"] = "1"
os.environ["JARVIS_DRY_RUN"] = "1"
os.environ["JARVIS_DISABLE_VOICE_AUTOSTART"] = "1"
os.environ["JARVIS_WARMUP"] = "1"
os.environ["JARVIS_ENV_FILE"] = "/nonexistent/jarvis-bench.env"


def _main() -> int:
    # Imported only after the forced hermetic env above, and
    # only when actually run: importing this script (or running
    # it where friday cannot import) must not pull friday in.
    from friday.benchmarks.first_action import main
    return main()


if __name__ == "__main__":
    raise SystemExit(_main())
