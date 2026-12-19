# Third-party notices

The project licence itself is still to be chosen by the maintainer
before community release; this file does not invent one. It records
the verified open-source components slice 7 relies on. Only active,
reputable, licence-checked components are used; anything unverified
is flagged as such rather than silently trusted.

## Slice 7 components

| Component | Use | Licence | Pinning |
|---|---|---|---|
| Tauri 2 + official plugins (autostart, updater, process) | orb/panel shell, signed updates | MIT OR Apache-2.0 | major version 2 in Cargo.toml/package.json; Cargo.lock/package-lock to be committed on first Windows build |
| Cloudflare Workers + D1 | optional laptop-off queue | Cloudflare free-tier service terms (not bundled code) | wrangler template; no secrets in repo |
| LiveKit WakeWord `hey_jarvis.onnx` | wake word | Apache-2.0 | release asset; hash NOT yet verified — onboarding warns until pinned from a real download |
| Silero VAD | voice activity | MIT (code + weights) | upstream file; hash NOT yet verified — same warning |
| faster-whisper + Whisper weights | speech-to-text | MIT | Hugging Face Systran model; hash NOT yet verified |
| Kokoro-82M | text-to-speech | Apache-2.0 (code + weights) | Hugging Face hexgrad model; hash NOT yet verified |
| PyInstaller | daemon sidecar packaging | GPL-2.0-or-later with bootloader exception permitting frozen-app distribution | build-time only |
| NSIS | Windows installer (via Tauri bundler) | zlib/libpng-style licence | build-time only |

Slice 7 Python code is stdlib-only: no new runtime dependencies.
Model weights download on user consent into the profile, are never
bundled in the repo/installer, and each keeps its own licence above.

## Slice 8 components

Slice 8 Python code (escalation, memory import, people knowledge,
memory brain, background lanes, hardening) is stdlib-only: no new
runtime dependencies, no provider SDKs, no connectors. Verified
components it relies on are the ones already listed above plus:

| Component | Use | Licence | Pinning |
|---|---|---|---|
| SQLite FTS5 (Python stdlib sqlite3) | memory search/recall | public domain (SQLite) | stdlib |
| NSIS | per-user Windows installer script (`packaging/installer.nsi`) | zlib/libpng-style licence | build-time only |
| Chrome (user-installed) | big-AI GUI delegation + dedicated JARVIS profile | Google Chrome terms (not bundled) | user's install |
| ChatGPT / Claude / Gemini / Muse web UIs | big-AI escalation surfaces, operated like a human | each service's terms (not bundled code) | n/a |

The hashing-embedding vector abstraction in the memory brain is
original stdlib code; if a real local embedding model replaces it,
its weights licence must be checked and recorded here first.
WhatsApp/Instagram/Gmail knowledge is export-file or GUI-observation
only; no unofficial clients, internal APIs or connector libraries
are used. Project licence: still the maintainer's decision; see
the placeholder LICENSE file, which grants nothing until replaced.
