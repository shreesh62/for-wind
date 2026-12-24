"""Diagnostic: does the browserless gather return real http source URLs that
pass the hardened Evidence Law? Distinguishes DuckDuckGo throttling (no hits)
from a verification false-positive (hits present but URLs rejected).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# FRIDAY_DRY_RUN=1 aborts in main(); never pop it.
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[2] / '.env')
    # FRIDAY_DRY_RUN=1 aborts in main(); never pop it.
except Exception:
    pass

from friday.capabilities.web_search import gather
from friday.verification.evidence_law import (
    ExecutionEvidence, EvidenceKind, _looks_like_url,
)


def main() -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    ev = ExecutionEvidence()
    result = gather("OpenAI", ev, max_sources=3)
    print("gather ok:", getattr(result, "success", None), "blocked:", getattr(result, "blocked", None))
    print("error:", getattr(result, "error", None))
    urls = getattr(result, "source_urls", [])
    print(f"raw source_urls ({len(urls)}):")
    for u in urls[:6]:
        print(f"   valid_url={_looks_like_url(u)}  {u!r}")
    real_srcs = ev.of_kind(EvidenceKind.SOURCE_URL)
    real_info = ev.of_kind(EvidenceKind.GATHERED_INFO)
    print(f"evidence: GATHERED_INFO(real)={len(real_info)}  SOURCE_URL(real)={len(real_srcs)}")
    ok = (getattr(result, "success", None) is True
          and getattr(result, "blocked", None) is not True
          and bool(urls) and all(_looks_like_url(u) for u in urls)
          and bool(real_srcs) and bool(real_info))
    print("verdict:", "OK" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
