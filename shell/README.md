# JARVIS shell (Tauri 2 scaffold)

Orb always-on-top window + panel window (no tray icon is built
or claimed), autostart and signed updater via GitHub Releases.
Both are opt-in Settings (`shell.autostart`,
`shell.update_check`, off by default) synced by the panel page
from the daemon; update check only checks and prompts in the
panel, install is an explicit click followed by relaunch,
never a silent download. The Python daemon does all the work; the shell
talks only to `http://127.0.0.1:8801/api/panel` (see `src/bridge.js`).
Capabilities are least-privilege: no window gets fs/shell/http
permissions; the orb holds only drag + click-through, the panel
holds none (autostart/updater/hide/quit are custom Rust
commands, verified against frontend use by the validator).
Closing the panel hides it and the orb refuses close, so the
explicit Quit shell button in the panel is the exit. Config, icons, frontend origins,
capability wiring and version consistency are validated by
`friday/shell/validate.py` in the test suite. Exactly two known
blockers remain, both owner/Windows actions that fail validation
honestly until done: the placeholder updater pubkey (owner must
generate the keypair, below) and the missing
`src-tauri/Cargo.lock` (needs real Cargo; never hand-write it).
`python scripts/build_installer.py --dry-run --strict-release`
fails while either remains.

## Build (on Windows, when approved)

Prerequisites: Rust stable (rustup), Node.js LTS, Microsoft C++
Build Tools, WebView2 runtime (ships with Windows 11 / current
Windows 10).

Build order matters: `bundle.resources` carries the PyInstaller
daemon sidecar (`../../dist/jarvis-daemon` -> `jarvis-daemon/` in
the resource dir, where `src-tauri/src/lib.rs` looks for it), so
build the sidecar before any Tauri build or dev run, or Tauri
fails on the missing resource:

```powershell
pyinstaller packaging/jarvis-daemon.spec   # from repo root -> dist/jarvis-daemon
cd shell
npm ci   # committed package-lock.json; do not drift versions
cd src-tauri
cargo generate-lockfile   # one-time: commit Cargo.lock, then build --locked
cd ..
# one-time update signing key (private key stays OUT of git,
# in a password manager + GitHub Actions secret). Only the owner
# can do this; until then the placeholder pubkey fails
# validation and update checks fail closed:
npm run tauri signer generate -- -w $env:USERPROFILE\.tauri\jarvis.key
# paste the .pub contents into src-tauri/tauri.conf.json plugins.updater.pubkey
# (updater endpoint already points at shreesh62/for-wind releases)
# full sequence: docs/release-signing.md (currently unsigned)
npm run tauri dev     # orb + panel against a running daemon
npm run tauri build -- --no-bundle   # shell exe only (bundle.active=false)
# The one canonical installer is packaging/installer.nsi (shell +
# daemon sidecar); updater artifacts exist only after the Tauri
# bundle is proven complete and re-enabled -- see
# docs/release-signing.md step 2.
```

Icons: `src-tauri/icons/` contains a generated orb set (the same
gradient `src/orb.html` draws) produced by
`python shell/tools/make_icon.py`. It is a stand-in so the bundle
builds, not final branding; replace it wholesale with
`npm run tauri icon path\to\logo.png` when a real logo exists.

## Updates

Releases publish the NSIS installer, its `.sig`, and `latest.json`
(version + windows-x86_64 url/signature) to GitHub Releases.
Generate the manifest with `python scripts/make_latest_json.py
--version X.Y.Z --url <release installer URL> --sig-file
<installer>.sig --out latest.json`; it refuses unsigned,
placeholder or malformed manifests and never signs anything
itself. The
updater verifies the minisign signature against the embedded
pubkey before installing; a bad signature is refused by design.
Losing the private signing key means existing installs can never
update again, so back it up like a code-signing cert.

Not built in the Linux build VM (no cargo/Rust/Windows toolchain
there, verified 2026-12-23); JSON/config/capabilities/icons are
validated in tests instead, and `lib.rs` is only statically
checked (plugin/command wiring) until the first Windows build
compiles it. The frozen daemon sidecar bundles Playwright via
collect_all (driver included, no bundled Chromium; CDP to the
user's real Chrome); if the import still fails frozen, the CDP
lane refuses with a typed unavailable error and the desktop GUI
lane is unaffected. Verify sidecar size/AV on Windows.
