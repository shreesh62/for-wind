# Windows-native layer (slice 5)

JARVIS is fully Windows-compatible through official surfaces, and
human-like where the human surface is the point.

## Doctrine

- **Service/world tasks stay human.** Mail means open Gmail in
  your real Chrome and work the page. Maps, messaging, shopping,
  GitHub: real Chrome / real app GUI, perceived via DOM/UIA tree,
  learned routines. No per-service connectors, ever.
- **OS/machine tasks use the fastest official Windows route.**
  Windows, files, settings, volume, wifi, installs, printing,
  scheduling, notifications, power: UIA, Win32, COM, PowerShell/
  CIM, WinRT, winget. Clicking Settings is a slower front-end to
  the same subsystem; the GUI remains the fallback.
- **Fallback ladder everywhere:** official API/COM/WinRT/CIM ->
  UIA/DOM tree -> window messages/CDP/shortcuts -> OCR -> vision
  -> foreground SendInput (mutex, announced) -> human lane.
  Escalate only on observed failure; every attempt is recorded.
- **Evidence or it didn't happen.** Registry read-back, CIM
  property, UIA value, file hash, winget list entry, Sent-folder
  row. "Clicked it" is never evidence.
- **Human lane, not refusal.** UAC consent, lock screen, CAPTCHA,
  2FA, biometric passkey, payment confirmation: JARVIS prepares
  everything, pauses with orb amber + toast, resumes the second
  you act. No bypass, no refusal of the task.
- **Never elevate JARVIS.** Medium integrity always; elevated
  target = human lane. This keeps Defender/SmartScreen calm.
- **Buddy budgets.** Idle <=5% of one core, <=300MB always-on,
  local inference thread-capped. JARVIS never makes the PC feel
  overloaded. Background lanes: zero foreground/cursor
  disturbance, asserted in tests.

## Package (`friday/windows/`)

| Module | Role |
|---|---|
| `probes.py` | Capability registry, TTL probes, buddy budget |
| `uia.py` | UIA patterns (bound allowlist; Text/Grid/Transform recognised but unbound), password values never read, fingerprint required for mutating patterns, Window pattern foreground-lane only |
| `win32.py` | Windows, monitors/DPI (physical px), session/power |
| `shell.py` | Known folders, launch allowlist (https/known ms-settings/app ids/documents; executables exact-approval only, UNC/ADS/protocols refused), file ops refuse overwrite, fingerprint-verified undo journal, recycle-only delete |
| `audio.py` | WASAPI endpoints, GSMTC media session |
| `capture.py` | Tree-first, then WGC -> DXGI -> PrintWindow -> BitBlt |
| `chrome.py` | Real-profile (primary/selected) auto-connect; dedicated profile explicit labelled fallback only |
| `app_launch.py` | Known-app launch (profile file manager, e.g. RustyFiles when preferred, never hardcoded Explorer), window/title matching |
| `real_backends.py` | Real pywin32/pywinauto/pycaw/comtypes backends: window/cloaked/DPI, clipboard, SendInput Unicode typing, WASAPI/GSMTC, BitBlt/WGC capture, shell launch, virtual desktops |
| `matrix.py` | 24-task capability matrix, planner routing, ladder, human lane |
| `operator.py` | Route -> ladder -> evidence, kill switch, disturbance check |

Retired 2026-12-23 (dead re-export/chapter modules, do not
cite as live): `sta.py`, `input.py`, `system.py`,
`devices.py`, `notify.py`, `packages.py`, `office.py`,
`credentials.py` — their live replacements are
`real_backends.py`, `friday/terminal/`, daemon autostart,
and the profile credential broker. See
`docs/audit-dead-kernel-chapters.md`.

Stdlib core. Windows bindings are lazy and optional
(`requirements-windows.txt`): pywin32, pywinauto, uiautomation,
comtypes, keyring, sounddevice, pycaw, winsdk, dxcam,
windows-capture. Off Windows, probes report honestly unavailable
and fake adapters exercise identical routing logic.

## Panel API

- `GET /api/panel/windows/health` — capability report + budgets
- `POST /api/panel/windows/route` — matrix route decision for a
  goal (toggle-governed, human-lane aware)

## Operator safety invariants (Stream D)

- CDP attach opens JARVIS's own new tab in the real profile's
  existing context; the user's tabs are never reused/navigated,
  and a fresh context is never labelled as the real profile.
- Operator-open SSRF guard refuses every non-global address in
  decimal/hex/octal/short spellings; server-side fetches
  resolve+validate+pin (observer41), Chrome-internal navigation
  DNS is the documented residual. Composite routing refuses
  file:/javascript:/data:/chrome:/protocol/executable targets.
- Typed text containing newline/tab is refused unless a
  confirm-gated step explicitly allows submit keys; DM/composer
  drafts never type a raw newline.
- Sign-in chooser/one-click clicks happen only in a
  JARVIS-initiated flow whose OAuth redirect/client matches the
  requested service; passkey pages are human lane even with a
  Google button or password field present.
- Foreground-rung results report `foreground_disturbed`
  honestly; background results without a foreground snapshot are
  not trusted.
- VirtualDesktopManager IID is the documented interface IID and
  is requested explicitly; Task View placement remains PC-verify
  pending, not claimed working.

## Governance

The nine broad toggles govern every route. Consequential actions
(install, power, permanent changes) need exact approval or a
standing rule. Payments exact-approve unless an explicit capped
standing rule covers a known amount. Delete means
recycle with undo. Registry writes are HKCU-only, backed up and
journaled; HKLM is a human lane.

## On the PC (when approved)

1. Canonical install (see `docs/QUICKSTART.md`):
   `pip install -c constraints.txt -r requirements.txt -r requirements-windows.txt`
2. Chrome: open `chrome://inspect/#remote-debugging`, click
   Allow once for real-profile work.
3. Task Scheduler registers the daemon at logon (interactive
   session, restart on failure); autostart toggle in panel.
4. Golden tasks on real hardware: Gmail/Maps in real Chrome,
   occluded-window UIA, volume/media, winget install in Sandbox,
   lock-mid-task queue/resume, toast approve/deny.
