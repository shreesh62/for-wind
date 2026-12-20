# Release signing and installer readiness

Status on 2026-12-20 (`other-release` branch): **unsigned**.
Nothing here is faked: there is no code-signing certificate, no
Tauri updater keypair, and no signed artifact yet. This file is
the exact sequence to change that, in order.

## What exists now

- `python scripts/build_installer.py --dry-run` validates the
  entrypoint, PyInstaller spec, NSIS script, Tauri shell config
  and pins, lockfiles, forbidden dependencies, and that
  `LICENSE` is a real licence (Apache-2.0). It reports warnings
  for everything below that is not ready; warnings are not
  passes.
- Lockfiles: `requirements-lock-linux.txt`,
  `requirements-lock-windows.txt` (uv cross-platform resolve,
  regenerate on Windows before release) and
  `shell/package-lock.json`. (`desktop_tauri/`, `mobile_dashboard/`
  and the root `package.json` were deleted as legacy duplicates in
  stream B; `shell/` is the only Tauri frontend.)
  Missing: `shell/src-tauri/Cargo.lock` (no Cargo in the Linux
  build VM) and `shell/src-tauri/icons/icon.ico`.
- `shell/src-tauri/tauri.conf.json` still has placeholder
  updater `pubkey` (`REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY`) and
  endpoint (`OWNER/REPO`). The shell config validator
  intentionally fails on the placeholder pubkey.

## Step 0: finish the lockfiles and icon (Windows PC)

```powershell
cd shell
npm ci                      # uses committed package-lock.json
cd src-tauri
cargo generate-lockfile     # creates Cargo.lock; commit it
cd ..
npm run tauri icon path\to\logo.png   # creates src-tauri/icons/*
```

Commit `Cargo.lock` and the icons. From then on build with
`cargo build --locked` / `npm ci` so versions cannot drift.

## Step 1: unsigned installer dry run, then real unsigned build

```powershell
python scripts/build_installer.py --dry-run   # must exit 0
pip install -c constraints.txt -r requirements-lock-windows.txt
pyinstaller packaging/jarvis-daemon.spec
npm --prefix shell run tauri build            # NSIS bundle
makensis packaging/installer.nsi
Get-FileHash .\Jarvis-Setup.exe -Algorithm SHA256
```

Publish the SHA-256 next to the installer. Unsigned builds
trigger SmartScreen ("Windows protected your PC"): document
More info -> Run anyway for early builds, never tell users to
disable SmartScreen globally, and never ship a self-signed
certificate as if it helped end users (it does not).

Before any bundled community release, resolve the GPL
distribution warning in `NOTICE.md` (mouseinfo / phonemizer /
eSpeak NG inside the PyInstaller sidecar).

## Step 2: Tauri updater signing (free, do before first auto-update)

Separate from Windows code signing: this minisign keypair is
what the updater plugin verifies before installing an update.

```powershell
cd shell
npm run tauri signer generate -- -w $env:USERPROFILE\.tauri\jarvis.key
```

- Set a password when prompted. Back up `jarvis.key` offline
  (password manager + one offline copy). Losing it means
  existing installs can never auto-update again; leaking it
  means anyone can ship "updates". It must never enter git.
- Paste the contents of `jarvis.key.pub` into
  `shell/src-tauri/tauri.conf.json` `plugins.updater.pubkey`
  (the key content, not a file path) and replace `OWNER/REPO`
  in the endpoint with the real GitHub repo.
- Build with the private key in the environment (CI secret or
  local env, never committed):

```powershell
$env:TAURI_SIGNING_PRIVATE_KEY = Get-Content $env:USERPROFILE\.tauri\jarvis.key -Raw
$env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = "<password>"
npm run tauri build
```

  `bundle.createUpdaterArtifacts` is already `true`, so the
  build emits the NSIS installer plus its `.sig`.
- Publish installer, `.sig`, and `latest.json` (version,
  `windows-x86_64` url + signature from the `.sig` file) to
  GitHub Releases. Test the update path from the previous
  version before announcing it.

## Step 3: Windows Authenticode code signing (costs money; decide at community release)

Options, honestly:

1. **Azure Artifact Signing** (formerly Trusted Signing):
   Microsoft-managed HSM signing, monthly fee, identity
   validation, limited country/identity eligibility. Check
   eligibility for an individual in India before planning on
   it. Tauri integrates via `bundle.windows.signCommand`:

   ```json
   "bundle": { "windows": { "signCommand":
     "artifact-signing-cli -e https://<region>.codesigning.azure.net -a <account> -c <profile> -d JARVIS %1" } }
   ```

   `%1` is the file Tauri asks to sign; Tauri signs the app
   binary and the NSIS installer.
2. **OV or EV certificate from a CA** (DigiCert, Sectigo,
   SSL.com, ...): since 2023-06-01 new code-signing private
   keys must live on certified hardware (token/HSM/cloud), so
   there is no plain `.pfx` to drop into CI. With a token
   present on the build PC, configure Tauri with
   `bundle.windows.certificateThumbprint`, `digestAlgorithm:
   "sha256"`, and a `timestampUrl` (e.g. the CA's RFC 3161
   server), or use `signCommand` with the CA's cloud signing
   tool. OV and EV now build SmartScreen reputation the same
   way (gradually, per signed file/hash); neither is instant.
3. **Stay unsigned + checksummed** for the owner/friends phase.
   This conflicts least with the zero-money constraint.

Whichever route: sign the daemon sidecar exe, the shell exe,
and the final installer; always timestamp (RFC 3161) so
signatures survive certificate expiry; verify before publish:

```powershell
signtool verify /pa /v .\Jarvis-Setup.exe
Get-AuthenticodeSignature .\Jarvis-Setup.exe
```

If the custom `packaging/installer.nsi` is used instead of
Tauri's NSIS bundle, sign after `makensis` (and sign the inner
exes before packaging):

```powershell
signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /a .\Jarvis-Setup.exe
signtool verify /pa /v .\Jarvis-Setup.exe
```

(`/a` picks the cert from the store; with a token/HSM use the
provider's documented `signtool` flags instead.)

## Key custody rules

- No private key, certificate password, or `.pfx` in git, ever;
  CI secrets or the owner's password manager only.
- Updater key and code-signing identity are separate assets
  with separate backups and rotation stories. Rotating the
  updater key breaks updates for installs built with the old
  pubkey unless a transition release ships both.
- Record each release's installer SHA-256, signing identity,
  and `latest.json` signature in the GitHub release notes.
