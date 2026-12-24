# Security

## Reporting

This is a personal project. If you find a security issue, contact
the maintainer privately instead of opening a public issue with
exploit details or secret values. Never paste API keys, passwords,
or tokens into issues, commits, or chat.

## Secrets in this repo: what happened and what to rotate

An earlier version of `OWNER_ACTION_REQUIRED.md` (public repo
history, before commit `71cedf0`) contained a hard-coded literal
value for the local `REMOTE_API_KEY` (the self-chosen key that
protects the JARVIS HTTP API on the owner's PC; it is not a
provider API key, so there is no provider console to revoke it
in). The value was removed from HEAD in the phase-0 cleanup, but
removal does not un-expose git history: anyone with an old clone
or fork still has it. The same history also contained a tracked
`security/credentials.dat` credential store and runtime memory
files, since untracked. Values are deliberately not reproduced
here or anywhere in this repo.

Rotation checklist (owner action, not done by contributors):

1. On the PC, set a fresh, long, random `REMOTE_API_KEY` in the
   local `.env` (never commit it). Restart JARVIS so the old
   value stops working, then update any client that sends
   `X-API-Key` (panel, phone dashboard, scripts).
2. If that old value was reused as a password anywhere else
   (it was short and personal, so reuse is the real risk),
   change it on every such account and turn on 2FA there.
3. Treat everything that was inside `security/credentials.dat`
   as exposed: rotate/revoke each credential it held at its
   provider (provider API keys in their consoles, e.g. NVIDIA
   and OpenRouter key pages, account passwords in account
   settings), then re-enter the new values through the panel
   Settings keychain flow only.
4. Decide separately on history rewrite (`git filter-repo` +
   force-push). It breaks existing clones and does not retract
   copies already fetched, so rotation above is required either
   way; rewrite is hygiene, not remediation.
5. Verify: `git grep` the old value across all refs returns
   hits only in pre-cleanup history (expected until a rewrite),
   and the running server rejects the old key with 401.

Current rules that keep this from recurring: auth fails closed
without `REMOTE_API_KEY` (explicit
`JARVIS_ALLOW_UNAUTHENTICATED_LOCAL=1` opt-in only; the legacy
`FRIDAY_` spelling is still accepted as an alias), `.env*` and
credential stores are gitignored, provider keys live in the OS
keychain via panel Settings and are write-only, and no secret
value may be committed, logged, or printed in reports.

## Release signing

See `docs/release-signing.md`. Short version: installers are
currently unsigned (SmartScreen will warn), the Tauri updater
public key in `shell/src-tauri/tauri.conf.json` is still a
placeholder, and no signing key of any kind is stored in this
repo.
