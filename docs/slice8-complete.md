# Slice 8 — escalation, memory import/brain, background lanes, hardening

> **Slice completion note (historical).** Later streams deleted or
> superseded parts of this (noted inline where known); current
> status: `docs/spec-compliance.md` and `docs/legacy-quarantine.md`.


- `friday/escalation/` — capability self-assessment with thresholds
  (image/video gen, critical reasoning, long research, code beyond
  local); escalate only on a real gap, honest reason either way.
  GUI human-like delegation adapters for ChatGPT/Claude/Gemini/Muse
  in real Chrome via operator/background-lane abstractions (fakes in
  tests, no real login). **Superseded:** consumer-web GUI automation
  is demoted (account-terms risk); the sanctioned escalation lane is
  now the vendor CLIs (Claude/Codex/Gemini) when installed and
  signed in — see `README.md`. Minimal privacy-filtered prompt packet
  (secrets never leave, personal only by toggle, leak-scanned),
  wait/extract/download, result verification, takeover/continue,
  deadlines + fallback chain, sign-in-needed state flagged for
  WhatsApp, never blank. Memory bridge: shared context packet,
  per-service conversation ledger, provenance facts, import/export
  sync, contradiction handling.
- `friday/memory_import/` — ChatGPT ZIP current_node branch walk,
  Claude export (users/login skipped), Gemini Takeout variants
  (grouped + inferred), Muse manifest/txt, MEMORY.md/generic
  md/jsonl; staging preview, provenance, dedupe/idempotent
  re-import, candidate-fact review, tombstones/forget, hostile-ZIP
  quotas. Export-first WhatsApp per-chat + Instagram JSON parsers,
  people graph + told-whom ledger, forget/exclude. GUI observation
  planner behind an explicit risk toggle (default off) with caps,
  stop-on-warning and the seen-receipt warning.
- `friday/memory_brain/` — tiered working/episodic/semantic/people/
  procedural memory, domain namespaces with consent toggles
  (Gmail/WhatsApp/Instagram export-or-GUI only, connector writes
  refused), hybrid FTS + vector abstraction + graph + recency/
  importance retrieval, context disambiguation, freshness TTL +
  revalidation queue, contradiction supersession, consolidation/
  dedupe, relevant-only context packing under token/latency
  budgets, recall explainability with provenance.
- `friday/human/lanes.py` — Task View desktop parking via documented
  IVirtualDesktopManager only (create/switch/pin honestly
  unavailable), dedicated Chrome profile launcher flags, focus/
  cursor/clipboard/desktop guard, background_unavailable honesty,
  SendInput never background.
- `friday/hardening/` — latency/idle budgets, offline drill, kill
  switch surface, audit hash-chain verify, profile backup/export/
  import with hash manifest and secret exclusion.
- `packaging/installer.nsi` per-user installer. (At slice-8 time
  LICENSE was a flagged placeholder; it is now Apache-2.0 with
  `NOTICE.md` third-party licences and the GPL bundled-installer
  warning. Slice 8 itself is stdlib-only.)
- Panel APIs: GET /api/panel/escalation, POST /escalation/assess,
  GET /memory-import, POST /memory-import/preview,
  POST /memory-import/candidates/{id}/review, GET /memory-brain,
  POST /memory-brain/recall, GET /background/lanes,
  GET /hardening, POST /hardening/offline-drill.
- Memory brain follows the `memory-system.md` synthesis: six tiers
  (working/episodic/semantic/people/procedural/prospective) + core
  blocks, bi-temporal claims (valid interval vs learned/invalidated,
  as-of recall, correction retraction with tombstone), hybrid
  FTS5 + vector abstraction + graph Personalized PageRank fused by
  weighted RRF k=60, relevance-gate anti-dump packing with MMR,
  progressive disclosure and honest abstention, TTL classes +
  revalidation queue, sleep consolidation (defers on battery/
  thermal/user load/kill), budgets hybrid p95 <80ms and idle
  <=60MB with no resident LLM. Embedding model swap (EmbeddingGemma/
  bge-m3) and sqlite-vec remain pinned-dependency decisions for the
  PC build; the vector interface is versioned for that swap.
- ~~`friday/human/route_planner.py`~~ — **deleted** as a duplicate
  (production routing is profile fastpath + human lanes + operator;
  see `docs/legacy-quarantine.md`). It was a latency route planner: shortcut,
  terminal/PowerShell allowlist, direct launch/protocol, Windows
  API/COM/UIA, DOM/CDP, GUI clicks measured/estimated per app/site,
  fastest verified route wins, fallback on verification failure,
  latency learned in procedural memory. Human/computer mode switches
  anywhere mid-task; service tasks stay human GUI (Gmail in Chrome)
  with direct DOM/shortcut inside, human GUI only where necessary
  (CAPTCHA/2FA/payment/UAC/human-touch sites); background routes
  never move the cursor.
