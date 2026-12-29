# Overnight hygiene census (2026-12-24, VM-only)

Base `8d363259`, branch `overnight-hygiene-20261224`. No PC,
GitHub, voice, or T21 contact. Census of the candidate tree;
fixes are general and bounded, style-only findings are
reported, not churned.

## Tree

- 1,249 tracked files, 1,002 Python. Production
  `friday/` + `jarvis/`: 309 modules, 295 reachable from
  production entrypoints, 14 explicit CLI/packaging-only,
  zero quarantined (guard:
  `tests/friday/test_nonvoice_wiring_guard.py`). Docs that
  said 308/294 (pre-`friday.warmup`) corrected.
- No production module is unreferenced; no pass-only stub
  modules (small `__init__` re-export/docstring packages
  only). `raise NotImplementedError` only in motor
  CapCut/Paint adapter bases. Duplicate basenames are
  package-scoped (`core.py` x8 etc.), no exact-duplicate
  Python files. `.kiro/specs` (118 files) is referenced
  design source for property tests; kept.
- Exact duplicates found: 5 validation screenshots
  (`docs/validation/smoke_screenshots/1-5_*.png`)
  byte-identical, so they cannot evidence distinct scenes.
  Labelled in `CRAZY_SMOKE_TEST.md`, not deleted;
  re-capture before citing.
- Historical root docs already carry superseded banners;
  their old test counts are dated snapshots. Live docs
  (`README.md`, `docs/QUICKSTART.md`) carry no test count.

## Ruff (full tree, default select)

Before: 519 findings. Fixed all F/E9 (125): 105 F401
unused imports, 1 F541, 15 F841 unused variables
(side-effect calls kept, only dead bindings dropped; the
`parts.port` validation access in
`friday/capabilities/research.py` kept), 3 F811 (incl. a
shadowed duplicate test in `test_router_failover.py` that
never ran; renamed so both run), 1 F821
(`scripts/resource_benchmark.py` used `ProgressTracker`
without importing it; would crash on run).
After: F/E9 clean. Remaining 392 are style-only and
reported, not fixed: E402 x180 (mostly intentional lazy
imports), E702 x125, E701 x55, E741 x13, E731 x12,
E401 x4, E714 x2, E742 x1. No ruff config in tree;
`requirements-dev.txt` does not pin ruff.

## Compile / import / collect

- `compileall` clean over friday, jarvis, scripts,
  packaging, tests, root launchers, `pc_*.py`.
- Import isolation: all 309 production modules import
  cleanly in fresh interpreters from a foreign cwd
  (voice autostart disabled).
- Test collect: 17,358 before; +1 unshadowed router test
  and +5 hygiene holdouts after.

## Packaging / licence / ignore

- One canonical installer: `packaging/installer.nsi`
  (Tauri bundle disabled). Dry run
  (`scripts/build_installer.py --dry-run`): 76 checks ok,
  4 honest warnings (GPL-3.0-or-later bundled components,
  unsigned installer, placeholder updater pubkey, missing
  Cargo.lock). Spec datas ship `friday/ui/panel.html`
  (the only runtime data file production loads by path);
  benchmark baseline/fixtures are CLI-only and correctly
  unshipped. NSI installs/uninstalls exactly Jarvis.exe,
  the daemon folder, LICENSE, NOTICE.md, README.md.
  `main.py` docstring corrected: sidecar entry is
  `friday/daemon/__main__.py`.
- `LICENSE` is Apache-2.0. `NOTICE.md` covers every direct
  pin; added missing dev-chain `blinker`/`pluggy` (MIT).
  GPL distribution warning stands; `--for-distribution`
  still correctly fails until resolved.
- `.gitignore` already covered env/secrets, runtime DBs,
  memory stores, logs, screenshots. Added gaps:
  `shell/src-tauri/target/`, `Jarvis-Setup.exe(.sig)`,
  `latest.json`, coverage/ruff caches, `.muse-codex/`
  mailbox. Secret-pattern scan: 38 hits, all short fake
  keys in tests, none in production or config.

## Remaining (not hygiene-fixable on VM)

- PC proof: merged candidate smoke, T01-T20 strict run,
  T21 (gated), real Chrome/panel/voice verification.
- Release blockers: GPL bundled components, Authenticode
  signing, updater keypair, Cargo.lock (owner/Windows).
- E-style ruff debt (392) if a formatter pass is ever
  wanted; do it as its own reviewed change, not mixed
  with behaviour.
- Re-capture validation screenshots 1-5 per test.
