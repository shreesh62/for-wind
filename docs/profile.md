# Profiles: your JARVIS, your rules

JARVIS ships as a generic engine plus a profile folder. Nothing
personal is hard-coded. Install it, run onboarding, and everything
about *your* JARVIS lives in your profile:

- Windows: `%APPDATA%\Jarvis\Profiles\<your-name>\profile.toml`
- The file is plain TOML you can read, back up, export and import.
  Secrets are never in it: logins live in Windows Credential Manager,
  and the AI brain only ever holds an opaque handle, never a password.

## The nine toggles

No micro-toggles, no connector setup. Broad yes/no per capability,
set once in the software, changeable anytime:

Browser, Email, Files, Messaging, Coding, Shopping/Payments,
Voice listening, Proactive/scheduled, System control.

Inside a "yes", JARVIS just works, using your real Chrome and apps
like a human would. There is no Gmail API to configure: it opens
Gmail in your browser and does the job.

## Autonomy presets

- **Cautious** — asks before anything that changes things.
- **Balanced** — free on everyday work, announces important actions.
- **Limitless** — acts freely; payments still need exact approval
  unless you set a capped standing rule.

When JARVIS asks and you approve with "always allow", that becomes a
standing rule in your profile, so it never asks for that again.
Approvals make JARVIS more autonomous over time, not less. Every
standing rule is visible and revocable in Settings.

## Logins

Enter a login once in secure settings. It is stored in the OS
keychain and injected directly into the login field when needed.
The model never sees it, logs never contain it, and switching a
capability toggle off refuses its use.

## Guest profile

Trying JARVIS, or a friend trying yours, uses an ephemeral guest
profile that is deleted afterwards. Your profile is untouched.

## For developers

`friday/profile/` is stdlib-only: `model` (profile + toggles +
presets), `store` (folder layout, atomic save, export/import, guest),
`registry` (modules declare typed settings; UI auto-renders them),
`autonomy` (broad-toggle gateway + standing rules, integrates the
existing ActionGate), `credentials` (broker + keychain backend),
`fastpath` (common commands bypass heavy planning; complex work
falls through to the operator).
