# Release signing and installer readiness

Status on 2026-12-20, rechecked 2026-12-24 at 53b012b2 and
2026-12-27 on the repair-updater audit branch:
**unsigned** (Cargo.lock still missing, updater pubkey
still the placeholder, Windows Python lock missing the
direct `tzdata==2025.2` pin).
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
  `requirements-lock-windows.txt` (pinned + sha256 hashes for
  the target platform; install with `--require-hashes`,
  regenerate on Windows before release) and
  `shell/package-lock.json`. The Windows lock currently
  lacks the direct `tzdata==2025.2` Windows pin (present in
  `requirements.txt` / `requirements-windows.txt` /
  `constraints.txt`), so regenerating it with hashes on
  Windows is a release step, not optional; confirm the
  tzdata licence from the wheel metadata then and update
  `NOTICE.md`. Never hand-write the hash. (`desktop_tauri/`, `mobile_dashboard/`
  and the root `package.json` were deleted as legacy duplicates in
  stream B; `shell/` is the only Tauri frontend.)
  Still missing: `shell/src-tauri/Cargo.lock` (no cargo in the
  Linux build VM, verified 2026-12-23; the validator and the
  installer dry run name it on every run, and
  `--strict-release` fails until it exists. Never hand-write it.)
  Icons exist since 2026-12-23: a generated orb set in
  `shell/src-tauri/icons/` (`shell/tools/make_icon.py`), a
  stand-in until a real logo replaces it via `tauri icon`.
- `shell/src-tauri/tauri.conf.json` updater endpoint points at
  `shreesh62/for-wind` releases; the `pubkey` is still the
  placeholder (`REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY`). Only the
  owner can generate the keypair (step 2); the validator
  intentionally fails on the placeholder, and update checks fail
  closed until a real key is pasted in.
- One canonical installer: `packaging/installer.nsi` (shell +
  daemon sidecar). The Tauri bundle is disabled
  (`bundle.active=false`) for now even though
  `bundle.resources` already carries the sidecar: build the
  sidecar before `tauri build -- --no-bundle`, and re-enable
  the Tauri bundle only after Windows proof incl. uninstall
  hooks, then retire `installer.nsi`.

## Step 0: finish the lockfile (Windows PC)

```powershell
cd shell
npm ci                      # uses committed package-lock.json
cd src-tauri
cargo generate-lockfile     # creates Cargo.lock; commit it
cd ..
# optional, when a real logo exists (generated orb set ships meanwhile):
npm run tauri icon path\to\logo.png   # replaces src-tauri/icons/*
```

Commit `Cargo.lock`. From then on build with
`cargo build --locked` / `npm ci` so versions cannot drift.
Gate: `python scripts/build_installer.py --dry-run
--strict-release` must pass before a release is cut (it fails
while the pubkey placeholder, Cargo.lock, signing or GPL
warnings remain).

## Step 1: unsigned installer dry run, then real unsigned build

```powershell
python scripts/build_installer.py --dry-run   # must exit 0
pip install --require-hashes -r requirements-lock-windows.txt
pyinstaller packaging/jarvis-daemon.spec
npm --prefix shell run tauri build -- --no-bundle   # shell exe only
makensis packaging/installer.nsi              # the one installer
Get-FileHash .\Jarvis-Setup.exe -Algorithm SHA256
```

Publish the SHA-256 next to the installer. Unsigned builds
trigger SmartScreen ("Windows protected your PC"): document
More info -> Run anyway for early builds, never tell users to
disable SmartScreen globally, and never ship a self-signed
certificate as if it helped end users (it does not).

Before publishing any bundled installer, run
`python scripts/build_installer.py --dry-run
--for-distribution`: it FAILS while GPL components
(mouseinfo / phonemizer / eSpeak NG) are inside the
PyInstaller sidecar. Resolve the GPL distribution warning
in `NOTICE.md` (GPL-3.0 terms for the combined work, or
remove/replace those components) before a community
release. A local owner build is not distribution and only
warns.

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
  (the key content, not a file path). The endpoint already
  points at `shreesh62/for-wind` releases.
- First prove the Tauri bundle as a complete installer on
  Windows (sidecar via `bundle.resources` already wired;
  uninstall hooks still needed, set `bundle.active=true`,
  retire `packaging/installer.nsi`): updater artifacts from a
  shell-only bundle would update users into an app with no
  daemon.
- Build with the private key in the environment (CI secret or
  local env, never committed):

```powershell
$env:TAURI_SIGNING_PRIVATE_KEY = Get-Content $env:USERPROFILE\.tauri\jarvis.key -Raw
$env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = "<password>"
npm run tauri build
```

  Set `bundle.createUpdaterArtifacts` to `true` in the same
  change that replaces the placeholder pubkey (it is `false`
  while the pubkey is a placeholder: `true` + placeholder
  traps the build demanding a signing key that does not exist
  yet, and the installer dry-run hard-fails that pairing), so
  the build emits the NSIS installer plus its `.sig`.
- Publish installer, `.sig`, and `latest.json` to GitHub
  Releases. Generate `latest.json` with
  `python scripts/make_latest_json.py --version X.Y.Z --url
  <release installer URL> --sig-file <installer>.sig --out
  latest.json` (validates semver/https/minisign shape and
  refuses to fabricate a signature). Test the update path
  from the previous version before announcing it: with
  `shell.update_check` on, the panel must prompt and only
  install on the explicit Install click, then relaunch.

## Step 3: Windows Authenticode code signing (costs money; decide at community release)

Options, honestly:

1. **Azure Artifact Signing** (formerly Trusted Signing):
   Microsoft-managed HSM signing, monthly fee, identity
   validation, limited country/identity eligibility. Check
   eligibility for an individual in your country before
   planning on it. Tauri integrates via `bundle.windows.signCommand`:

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

The canonical `packaging/installer.nsi` is signed after
`makensis` (sign the inner exes before packaging):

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
