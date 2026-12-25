# JARVIS

One singular personal assistant for Windows. It answers directly
when it knows, and acts on your real desktop and Chrome like a
human when a task needs it. Everything personal lives in your
profile folder. Nothing about any one person is hard-coded.
Free and open-source components only, zero money.

## Honest status

This is a working codebase with a large test suite, not a finished
consumer product. The panel, operator, router, memory, scheduler,
voice pipeline and Windows adapters are wired together in
production code. Real desktop, Chrome, microphone and model
behaviour still needs verification on the actual Windows PC; see
`docs/pc-verify.md` for the exact checklist. Last PC proof
(2026-12-24): strict smoke passed 4/4 once, then the full
T01-T20 text sequence was 3 PASS / 17 FAIL; overnight VM work
since then is not PC-proven. T21 (the gated self-message) has
not been sent, and voice is off and last, not proven working. Anything that cannot
run on the current machine reports that honestly instead of
claiming success.

JARVIS is licensed under the Apache License, Version 2.0 (see
`LICENSE`); third-party components and models keep their own
licences (see `NOTICE.md`, including the GPL distribution
warning for bundled installers). The Apache-2.0 choice was made
on the `other-release` branch and is reversible until it is
merged to `master` or a release is published.

## How it runs

Fresh install: see `docs/QUICKSTART.md` (canonical command:
`pip install -c constraints.txt -r requirements.txt
-r requirements-windows.txt`, then
`python packaging/first_run.py --no-input`).

```powershell
python start_jarvis.py
```

That single entrypoint starts the API and panel on localhost. Production wiring
builds a profile, a surface (desktop plus Chrome over CDP on
Windows, honest failure elsewhere), and the paste-key model router
that powers planning, answers and operator tasks. Open `/panel`.

Chrome: your real Google Chrome and primary profile are the
default. Select another real profile in Settings -> Chrome
profile or by conversation ("use my Chrome profile <name>").
Auto-connect attaches to the running Chrome when you allow
remote debugging at `chrome://inspect/#remote-debugging`
(Chrome 136+ blocks the debugging port flag on the default
profile directory, so auto-connect is the real-profile lane).
JARVIS never launches Chromium. A dedicated JARVIS profile
exists only as an explicit, labelled fallback with separate
sign-ins.

## Models

Paste free provider keys in panel Settings. Keys go to the OS
keychain and are never shown again. Routing is privacy-first:

- Secret data stays local. Personal data never goes to NVIDIA;
  that is a hard block with no toggle.
- NVIDIA is public-only and fast; Lightning answers English and
  Super-VL answers Hinglish/Hindi/Marathi (Indic routing, with a
  language/script quality gate before any answer is shown).
- Gemini, Cloudflare, OpenRouter and SambaNova seeds, quotas and
  privacy classes follow the December 2026 free-tier report in
  the research notes. OpenRouter requests send
  `data_collection: deny`. Cloudflare usage is tracked in Neurons
  and paid-billing frontier models are blocklisted.
- Local models run through llama.cpp v1.2 or Ollama on loopback
  only. Tiers by RAM: 8GB Qwen3.5 4B, 16GB Qwen3.5 9B, 24GB
  Gemma4 26B, 32GB Qwen3.8 27B. Memory embeddings use a detected
  local EmbeddingGemma2/Qwen3-Embedding/BGE-M3 model when one is
  present, attached as soon as local-model detection finishes
  (and re-checked on refresh and in daemon maintenance, which
  also migrates stored vectors); otherwise hashing embeddings
  run as an explicitly labelled fallback. A detected llama.cpp
  reranker (Qwen3-Reranker family) is attached the same way and
  re-orders the top recall candidates after RRF; Ollama has no
  rerank endpoint, so without llama.cpp RRF order stands.
  Personal memory text only ever goes to loopback endpoints.
- There is no Groq anywhere in the product. Legacy Groq config is
  ignored and stripped.

Big-AI escalation uses sanctioned vendor CLIs (Claude, Codex,
Gemini) when installed and signed in. Consumer-web GUI automation
of those services is not the escalation lane.

## Safety

Nine broad toggles, an approvals inbox with exact-action binding,
standing rules, and a kill switch that stops queued and running
work and stays tripped across restarts until explicitly reset.
Payments need exact approval, unless an explicit standing
rule with a finite cap covers a known amount; the cap is also
a rolling 24-hour cumulative budget, so splitting a batch
cannot evade it. CAPTCHA, 2FA, UAC, permission prompts,
save-password prompts and dangerous-download warnings pause
for the human; Allow/Save/Keep are never clicked blind. Credential values are write-only and injected straight
into login fields; the model never sees them.

## Memory

Tiered local memory with a Graphiti-style bi-temporal graph in
SQLite, Letta-style core blocks with approval-gated diffs,
mem0-style ADD-only extraction, HippoRAG personalized PageRank,
hybrid FTS plus vector plus graph retrieval fused with RRF, a
relevance gate that abstains instead of dumping, TTL classes with
revalidation, and consolidation diffs that need approval. Recall
is injected into commands and planning. Hypotheticals are labelled
and excluded from factual recall.

## Voice

Voice is **off by default** in every autonomy preset. The
microphone opens only after you explicitly turn on the Voice
listening toggle (that opt-in is persisted per profile;
`JARVIS_DISABLE_VOICE_AUTOSTART=1` overrides autostart). Chat and
text commands work fully without it.

LiveKit WakeWord 2.1.2, Silero VAD v6.3 ONNX (64-sample context +
512 window, probability-hysteresis endpointing), whisper.cpp v1.9.6
(Windows binary b5907, pinned sha256, consent download in voice
setup) with STT tier auto-picked by specs (quantized
base-q5_1 / small-q5_1 /
large-v3-turbo-q5_0 pinned-hash tiers on CPU; full large-v3-turbo
is an explicit quality choice, ~50s/utterance on a
low-power laptop CPU),
silence gated before decoding, and Kokoro-82M via
kokoro-onnx 0.6.1 file loader, through a sounddevice loop. Piper
(GPL), pvporcupine and edge-tts are dropped. Models download in
onboarding only with consent; unverified hashes are refused unless
explicitly accepted.

## Windows

Real pywinauto, pywin32 and ctypes backends sit behind protocols:
UIA tree and patterns, window and monitor enumeration, clipboard,
Unicode SendInput, WASAPI volume, BitBlt capture, shell launch,
registry, Task Scheduler and virtual desktops. Pins: pywin32 312,
uiautomation 2.0.29, comtypes 1.5, Playwright 1.66, Tauri 2.13.1.
Fake-backend tests run anywhere; real behaviour is PC-verified.

## Installer

```powershell
python scripts/build_installer.py --dry-run
```

The dry run validates the entrypoint, PyInstaller spec, NSIS
script, Tauri config and pins, lockfiles, forbidden
dependencies, and the Apache-2.0 licence, and warns honestly
about what is not ready (updater signing key, Cargo.lock,
Authenticode signing, GPL components in the bundled sidecar).
The real build runs PyInstaller, Tauri and NSIS on Windows.
Installers are currently unsigned; see
`docs/release-signing.md` for the exact signing sequence and
`SECURITY.md` for the exposed-key rotation checklist.

## Development

```powershell
python -m pytest tests -q
```

The former quarantined chapter modules and legacy top-level
tree were deleted; benchmarks and shell validation are explicit
opt-in entrypoints. See `docs/legacy-quarantine.md` for the
per-module disposition and the guard that keeps dead code out.
