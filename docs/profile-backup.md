# Profile backup / restore

Full-profile backup archives, completing the hardening slice-8
promise. The single-file `profile.toml` export/import in the
panel is unchanged; this is the whole-profile version (memory,
routines, settings, audit trail).

## API

- `friday.hardening.backup_profile(profile_dir, dest, overwrite=False)`
- `friday.hardening.restore_profile(archive, profiles_root, on_collision="refuse" | "rename")`
- Panel: `GET /api/panel/profiles/backup` (base64 archive,
  32 MiB transport cap) and `POST /api/panel/profiles/restore`
  (`content_base64`, `on_collision`). Authenticated like the
  other profile routes. The Profiles section of panel.html
  wires both: "Download full backup" shows the exclusion and
  warning lists, restore takes a zip file plus a refuse/copy
  collision choice and shows stripped authority; a collision
  or invalid archive is reported as a refusal where nothing
  was restored. Restore is the one route exempt from the
  app's 1 MB body cap, with its own hard streamed cap sized
  to the base64 field limit.

## Archive format v1

A zip of profile-relative POSIX paths plus
`jarvis-backup-manifest.json`: format/version, creation time,
profile name, per-file size + SHA-256, and the exclusion list
(path + reason, never contents).

## What never enters a backup

- Secret-named paths (credentials, vault, keychain, `.env`,
  keys, tokens, cookies, sessions, ...) at any depth.
- Browser state (`chrome-jarvis/`), downloaded `models/`,
  `daemon/`, repair workdirs, kill-switch state, provider/
  router health, pending approvals, UI cache, lock/temp/WAL
  sidecar files.
- Symlinks, hardlinks, non-regular files, Windows-unsafe
  names (reserved devices, ADS, trailing dot/space) and
  case-colliding names.
- Any file whose contents carry a credential value
  (credential-focused scan; emails/phone numbers are profile
  data and are kept). Excluded files are reported, and every
  included byte is re-scanned as it is written: a file that
  changes mid-backup aborts the whole backup.
- `profile.toml` is stored secret-stripped, exactly as
  profile export strips it.

SQLite databases are snapshotted through the SQLite backup
API, so WAL content is included consistently. Quotas:
5000 files / 1 GiB. The archive is written to a temp file
beside the destination (mode 0600) and atomically replaced
into place; a failed backup never truncates a previous one,
and an existing destination is refused unless
`overwrite=True`. Writing inside the profile being backed up
or through a symlink is refused.

## Restore rules

Restore always creates a new profile folder and never
overwrites a live profile or touches the active-profile
pointer. On an identity/folder collision it refuses by
default; `on_collision="rename"` lands in `<slug>-restored`
(then `-2`, ...). Switch profiles afterwards to use it.

The whole archive is refused (no partial profile is left)
when: format/version is unknown or newer than v1, the
manifest is missing/invalid, members do not match the
manifest (extra, missing, duplicate, case-colliding, size or
SHA-256 mismatch, CRC failure), any member name is unsafe
(traversal, absolute, drive, backslash, ADS, reserved
device, control characters), any member is a link/device/
encrypted, any member is secret-named or runtime state, any
member's contents carry a credential value, quotas are
exceeded, or there is no valid `profile.toml` identity.

Extraction happens in a staging folder inside the profiles
root and is renamed into place only when complete. The
restored `profile.toml` passes through the same authority
stripping as profile import: standing rules, the limitless
preset, mic opt-in and per-install consent settings never
survive a restore. Credentials are not in the archive, so a
restored profile needs its keys re-entered through secure
settings.
