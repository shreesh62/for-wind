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
| Chrome (user-installed) | dedicated JARVIS profile + dedicated JARVIS profile | Google Chrome terms (not bundled) | user's install |
| Vendor CLIs (Claude/Codex/Gemini) | sanctioned big-AI handoff when installed | each vendor terms (not bundled) | user install |

The hashing-embedding vector abstraction in the memory brain is
original stdlib code; if a real local embedding model replaces it,
its weights licence must be checked and recorded here first.
WhatsApp/Instagram/Gmail knowledge is export-file or GUI-observation
only; no unofficial clients, internal APIs or connector libraries
are used. Project licence: still the maintainer's decision; see
the placeholder LICENSE file, which grants nothing until replaced.

## December 2026 components

| Component | Use | Licence | Pin |
|---|---|---|---|
| LiveKit WakeWord | wake word | Apache-2.0 | 2.1.2 |
| Silero VAD ONNX | voice activity | MIT | v6.3 |
| Smart Turn v3.2 CPU ONNX (pipecat-ai) | optional end-of-turn | BSD-2-Clause | rev f766f81, sha256 2bb02631…e4f pinned+verified, consent download, not in default set |
| whisper.cpp + large-v3-turbo GGML | speech-to-text | MIT | v1.9.6; Windows binary build b5907 whisper-bin-x64.zip, sha256 ecca07b2…582b pinned+verified, consent download |
| kokoro-onnx + Kokoro-82M | text-to-speech | Apache-2.0 | 0.6.1 |
| llama.cpp | local models, loopback only | MIT | v1.2 |
| EmbeddingGemma2 / Qwen3-Embedding / Qwen3-Reranker | memory vectors | per-model card, check before bundling | local download |
| Playwright | browser lane incl. extension lane | Apache-2.0 | 1.66 |
| pywin32 / uiautomation / comtypes | Windows backends | PSF / Apache-2.0 / MIT | 312 / 2.0.29 / 1.5 |
| Tauri | desktop shell | MIT OR Apache-2.0 | 2.13.1 |
| sounddevice | audio loop | MIT | >=0.5 |

Dropped: Piper (GPL), pvporcupine, edge-tts, Groq. Chatterbox is
demoted and not a JARVIS voice path. Project licence remains the
owner's decision; LICENSE is a placeholder granting nothing.

## Conversational daemon + super-abilities components

Core code is stdlib-only. Optional abilities are lazy,
first-use installs or user-installed pinned binaries; none is
bundled. Licence-clean set (verified 20 Dec 2026):

| Component | Use | Licence | Pinning |
|---|---|---|---|
| MarkItDown | documents fast path | MIT | markitdown==0.1.10 |
| Docling | layout/tables | MIT code; per-model check | docling==2.158.0 sidecar |
| RapidOCR | OCR | Apache-2.0 code+models | rapidocr==3.10.0 |
| Trafilatura | article extraction | Apache-2.0 | trafilatura==2.4.0 |
| DuckDB / Polars | data analysis | MIT | duckdb==2.0.1, polars==2.2.0 |
| python-docx / openpyxl | Office write | MIT | pinned in requirements |
| Gitleaks / OSV-Scanner / Trivy | security audit | MIT / Apache-2.0 external | pinned release, hash-verified |
| OmniParser v3 weights | grounding fallback | MIT weights only | hash-pinned opt-in; AGPL checkpoints rejected |
| IndicTrans2 | Hindi/Marathi translation | MIT models+code | distilled pack, hash-pinned opt-in |
| FFmpeg | media | LGPL core; GPL builds never bundled | user-installed, build checked |

Rejected on licence/owner grounds and registered as such:
n8n, Firecrawl, SearXNG, MinerU, Marker/Surya weights, NLLB,
FLUX-dev, Groq.

## Streaming cascade + fast DM (2026-12-20)

Mechanisms reimplemented from scratch (no code copied) after
verifying Gemini's full-duplex/Skydive-clone claims: interruptible
sentence-streamed TTS with barge-in and false-interruption resume
(Pipecat BSD-2 / LiveKit Apache-2.0 / HF speech-to-speech
Apache-2.0 mechanism shape), exact-command DM fast path with
speculative pre-open and confirm-gated send (Opensky MIT /
localdive Apache-2.0 / openSkydive Apache-2.0 / DeskDive
MIT-or-Apache-2.0 mechanism shape). End-to-end duplex models
(MiniCPM-o, Moshi, PersonaPlex, Nemotron VoiceChat) rejected for
this hardware/language: GPU-bound, English/Chinese-only. Candidate
future components, not yet bundled: Smart Turn v3.2 (BSD-2),
Nemotron 3.5 ASR (OpenMDW-1.1), Moonshine streaming (MIT).

## Speed gate + Skydive-alternative mechanisms (2026-12-20, Stream G)

Original reimplementations of mechanism shapes only; no code copied,
no clone installed, no unsigned binary, no CAPTCHA/paid/Groq path:
doctor/security-audit `--json` (DeskDive MIT-or-Apache-2.0 `doctor
--json` + OpenClaw MIT `security audit` shape), snapshot-scoped
element refs with STALE_REF/AMBIGUOUS_TARGET refusal (agent-desktop
Apache-2.0 shape), scored grounding candidates with an ask-below-
confidence floor (localdive Apache-2.0 shape), delivery/effect/
escalation step-result fields (Cua Driver MIT shape; Cua Spaces/Bench
FSL and AGPL perception parts rejected), selector-first routine
replay with one self-heal (Stagehand MIT shape; Browserbase cloud
cache/proxies/CAPTCHA solving rejected), zero-model DM macro with
speculative pre-open (Opensky MIT / Jiwa MIT confirmed-steps shape;
hands-free-by-default send rejected). Verdicts: research
`prod-stream-f-github-audit.md`.
