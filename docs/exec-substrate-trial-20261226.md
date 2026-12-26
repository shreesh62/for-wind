# Executor substrate trial prep — 2026-12-26 (lane A)

Branch `exec-substrate-20261226` from candidate `5270a73b`.
VM-only, fakes only, PC untouched, voice off, T21 gated, no
secrets, no sends. Nothing downloaded, vendored or installed;
agent-desktop (Apache-2.0) / Cua Driver (MIT) remain external,
operator-installed substrates behind `executor_core`
(crazy150/155), never caller-facing executors. Cua's AGPL/FSL
components stay out. Do not merge until Windows proof is green.

## Audit gaps found in the old trial

Probe on Linux before the fix: `windows_substrate_trial.py`
printed `verdict_ok: true`, `substrate_status: not_windows`
and exited 0 while both UIA imports and the desktop snapshot
had failed — a false green. Causes:

- `assess()` returned True off Windows (contract-only check
  presented as a passed trial).
- The EvidenceVerdict was fabricated from `plan_ok` alone,
  with fixed evidence text, regardless of snapshot success.
- No agent-desktop/Cua CLI was ever discovered or invoked;
  the docstring deferred it to a future pinned URL.
- `assess()` trusted truthy values (`plan_ok: "yes"`,
  `desktop_children: "3"`, `imported: 1` all passed).
- The desktop name was printed (privacy), with no output,
  timeout, envelope or ref fences anywhere.

## What the harness does now

Pure fences in `friday/human/executor_core.py` (no IO):
`classify_substrate_envelope` (ok exactly bool, agrees with
exit code, no error beside ok), `validate_snapshot_refs`
(snapshot-qualified refs only; bare/mixed ids are STALE_REF,
duplicates AMBIGUOUS_TARGET, empty snapshot refuses), and
`substrate_trial_verdict` (strict-typed derived verdict;
off Windows always `not_windows`, never ok).

IO in `scripts/windows_substrate_trial.py`, Windows only:

1. Builtin lane: uiautomation/pywinauto imports + desktop
   snapshot count; verdict evidence is tied to that observed
   snapshot, counts only, never names/titles.
2. CLI discovery (`shutil.which`, or
   `JARVIS_AGENT_DESKTOP_PATH` / `JARVIS_CUA_DRIVER_PATH`
   with a basename fence so an override cannot point the
   trial at an arbitrary program; a rejected override does
   not fall back to PATH).
3. agent-desktop (preferred, crazy155): `version`, `status`,
   `snapshot [--app X] [--window-id Y] -i --compact`, a
   read-only ref drill (`snapshot --root <ref>` on a
   non-twin ref; twin identities refuse before any action),
   then stale (`@s000000000000:e999999` must return exactly
   STALE_REF) and bare-ref (`@e8` must refuse) probes.
   Ambiguity is fenced harness-side (duplicate/twin refusal)
   and recorded separately from the CLI stale probe. An
   AMBIGUOUS_TARGET snapshot is an honest refusal, not a
   pass: narrow `--app`/`--window-id` and re-run.
4. Cua Driver: `--version`, `list-tools`, `describe` for
   `get_window_state`/`click`, and a snapshot only for an
   operator-named `--pid`/`--window-id`
   (`include_screenshot: false`). No safe read-only ref
   verb is pinned yet, so `ref_read_ok`/`stale_refused`
   stay unattempted and `cli_ok` stays False — prep
   evidence, never a claimed pass.
5. Every invocation: argv list, `shell=False`, per-command
   timeout (1-60s), 256k output cap, stderr never surfaced,
   version string reduced to a version-shaped token,
   element names/values never printed. No click/type/key,
   no `--headed`, ever.

Verdicts: `not_windows` (exit 2), `windows_failed` (exit 1),
`windows_ok_cli_unavailable` (builtin lane only, `cli_ok`
false; exit 0 unless `--require-cli`), `windows_cli_ok`.
A present-but-broken or incomplete CLI fails the whole
trial; it cannot be ignored into a green. `--cli none`
reports `cli_status: disabled` and fails under
`--require-cli`.

## Running it on Windows (operator step)

Install a pinned agent-desktop release separately, verify
its licence/checksum, then:

```
python scripts\windows_substrate_trial.py --require-cli ^
    --cli agent-desktop --app <app-name>
```

The existing windows-proof workflow step is unchanged and
still not `continue-on-error`: on a runner without a CLI it
proves the builtin lane and reports `cli_unavailable`
honestly instead of claiming a CLI trial.

## Caveats

- CLI command shapes are from upstream docs read
  2026-12-26, not from a real binary: no Windows/PC proof
  in this stream. First real run may surface syntax drift;
  the harness fails closed with the envelope code recorded.
- Cua ref-action/stale probing needs the pinned `describe`
  schema from a real Windows install before it can pass.
- Tests are fakes only (`test_exec_substrate_20261226_
  holdouts.py`, 15 tests) plus executor_core neighbours;
  pytest was unavailable on the VM, so they were run with a
  minimal parametrize shim (561 passed across new + suite +
  crazy150/153/155/158/159/160; crazy151 120 passed with 4
  pre-existing shim/env failures identical on the base).
