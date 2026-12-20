# JARVIS shell (Tauri 2 scaffold)

Orb always-on-top window + panel window, autostart, signed updater
via GitHub Releases. The Python daemon does all the work; the shell
talks only to `http://127.0.0.1:8801/api/panel` (see `src/bridge.js`).
Capabilities are least-privilege: no window gets fs/shell/http
permissions. Config is validated by `friday/shell/validate.py` in
the test suite; the placeholder updater pubkey intentionally fails
validation until a real key exists.

## Build (on Windows, when approved)

Prerequisites: Rust stable (rustup), Node.js LTS, Microsoft C++
Build Tools, WebView2 runtime (ships with Windows 11 / current
Windows 10).

```powershell
cd shell
npm ci   # committed package-lock.json; do not drift versions
# one-time update signing key (private key stays OUT of git,
# in a password manager + GitHub Actions secret):
npm run tauri signer generate -- -w $env:USERPROFILE\.tauri\jarvis.key
# paste the .pub contents into src-tauri/tauri.conf.json plugins.updater.pubkey
# replace OWNER/REPO in the updater endpoint with the real repo
# full sequence: docs/release-signing.md (currently unsigned)
npm run tauri dev     # orb + panel against a running daemon
npm run tauri build   # NSIS installer + signed updater artifacts
```

Icons: add `src-tauri/icons/icon.ico` (and PNG sizes) before the
first build; `npm run tauri icon path\to\logo.png` generates them.

## Updates

Releases publish the NSIS installer, its `.sig`, and `latest.json`
(version + windows-x86_64 url/signature) to GitHub Releases. The
updater verifies the minisign signature against the embedded
pubkey before installing; a bad signature is refused by design.
Losing the private signing key means existing installs can never
update again, so back it up like a code-signing cert.

Not built in the Linux build VM (no Rust/Windows toolchain there);
JSON/config/capabilities are validated in tests instead.
