# agent-desktop substrate integration (2026-12-26)

Shreesh directed: use the best Windows Skydive alternative.
Chosen: agent-desktop (vercel-labs, Apache-2.0, Rust, real
Windows UIA, snapshot refs, STALE_REF/AMBIGUOUS_TARGET refusal,
headless actions, --stdin text). Cua Driver (MIT) remains the
second choice; not needed because agent-desktop is usable.

## Wiring
planner -> Step IR -> executor_core gates -> HumanOperator ->
AgentDesktopSurface (friday/human/agent_desktop.py) ->
agent-desktop CLI. JARVIS stays major: approval, consequential
gates, identity checks and EvidenceVerdict read-back are JARVIS;
agent-desktop only observes (list-windows/snapshot) and delivers
(click/type/press on snapshot refs). Typed text goes via --stdin,
never argv. Password values withheld from observations.
Stale/ambiguous refs raise for re-observe/replan; never a blind
fallback click. App launching stays JARVIS resolver (RustyFiles,
real Chrome Profile 1); pywinauto DesktopSurface is fallback for
launch/media/file routines and substrate unavailability.
JARVIS_DESKTOP_SUBSTRATE=pywinauto disables, =agent-desktop
requires it. Version pinned 1.4.1; wrong version refuses.

## Licence / vendoring
Apache-2.0, unmodified external binary, no source copied.
vendor/agent-desktop/{manifest.json,NOTICE.md} pin version +
npm sha512 integrity. Binary not committed (19MB multi-platform
tarball, unsigned Windows exe); scripts/install_agent_desktop.py
downloads official npm tarball, verifies integrity + exe sha256
sidecar, extracts only the Windows x64 exe. Windows CI installs
pinned npm package and runs the real trial
(scripts/windows_substrate_trial.py, JARVIS_REQUIRE_AGENT_DESKTOP=1:
version/status/list-windows/snapshot).

## Evidence / caveats
Fake-CLI holdouts: tests/friday/test_agent_desktop_substrate_holdouts.py
(envelope strictness, pin, stale/ambiguous, stdin secrecy,
password withholding, fallback, no blind click). Real Windows
proof is the CI trial on next push; PC proof still gated
(voice off, T21 gated, tell Shreesh first). Local downloaded
tarball was not extracted/run after an execution-risk check
flagged it; integration was built from documented CLI contract.
