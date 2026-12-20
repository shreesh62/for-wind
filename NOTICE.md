# Third-party notices

Updated 2026-12-20 from the requirements, constraints, Linux lock,
and onboarding model manifest in this repo. Rows marked "verify"
must be confirmed from installed package metadata before any
community release. A Windows Python lock and Tauri shell lockfiles
remain release work.

The project licence itself is still the maintainer's decision;
LICENSE is a placeholder granting nothing. Licence options
(MIT / Apache-2.0 / GPL-3.0 / dual) are analysed in
`~/workspace/jarvis/research/nonvoice-d-operator.md` section 5.
Model weights and external binaries keep their own licences;
a project licence does not relicense them. Nothing below is
bundled unless stated; Chrome and vendor CLIs are user-installed.

## Direct runtime dependencies (`requirements.txt`)

| Package | Licence | Pin |
|---|---|---|
| python-dotenv | BSD-3-Clause | `python-dotenv==1.0.1` |
| requests | Apache-2.0 | `requests==2.32.5` |
| fastapi | MIT | `fastapi==0.136.3` |
| uvicorn | BSD-3-Clause | `uvicorn==0.30.6` |
| pydantic | MIT | `pydantic==2.12.4` |
| websockets | BSD-3-Clause | `websockets==12.0` |
| playwright | Apache-2.0 (drives user-installed Google Chrome; bundled Chromium is never downloaded or used) | `playwright==1.66.0` |
| numpy | BSD-3-Clause + bundled components (see package licence files) | `numpy==2.1.3` |
| psutil | BSD-3-Clause | `psutil==5.9.8` |
| pyautogui | BSD-3-Clause | `pyautogui==0.9.54` |
| pywinauto | BSD-3-Clause | `pywinauto==0.6.9` (platform_system == "Windows") |
| pillow | HPND | `pillow==10.4.0` |
| uiautomation | Apache-2.0 | `uiautomation==2.0.29` (platform_system == "Windows") |
| pytesseract | Apache-2.0 (Tesseract binary Apache-2.0, user-installed) | `pytesseract==0.3.10` |
| httpx | BSD-3-Clause | `httpx==0.25.2` |
| keyring | MIT | `keyring==25.5.0` |
| mss | MIT | `mss==10.0.0` |
| python-docx | MIT | `python-docx==1.1.2` |
| openpyxl | MIT | `openpyxl==3.1.5` |
| pyperclip | BSD | `pyperclip==1.9.0` |
| pygetwindow | BSD | `pygetwindow==0.0.9` (platform_system == "Windows") |
| pywin32 | PSF | `pywin32==312` (platform_system == "Windows") |
| sounddevice | MIT (PortAudio MIT) | `sounddevice==0.5.6` |
| livekit-wakeword | Apache-2.0 | `livekit-wakeword==2.1.2` |
| onnxruntime | MIT | `onnxruntime==1.32.0` |
| kokoro-onnx | Apache-2.0 | `kokoro-onnx==0.6.1` |
| comtypes | MIT | `comtypes==1.5` (platform_system == "Windows") |


Direct runtime pins are constrained by `constraints.txt`; the
resolved Linux set is `requirements-lock-linux.txt`. Playwright is used
only to attach over CDP to the user's installed Google Chrome
(real profile, or the explicitly labelled dedicated fallback);
no `playwright install` step may download bundled Chromium.

## Windows extras (`requirements-windows.txt`)

| Package | Licence | Pin |
|---|---|---|
| pywin32 | PSF | `pywin32==312` (platform_system == "Windows") |
| pywinauto | BSD-3-Clause | `pywinauto==0.6.9` (platform_system == "Windows") |
| uiautomation | Apache-2.0 | `uiautomation==2.0.29` (platform_system == "Windows") |
| comtypes | MIT | `comtypes==1.5` (platform_system == "Windows") |
| keyring | MIT | `keyring==25.5.0` |
| sounddevice | MIT (PortAudio MIT) | `sounddevice==0.5.6` (platform_system == "Windows") |
| pycaw | MIT | `pycaw==20240210` (platform_system == "Windows") |
| winsdk | MIT (beta pin, flagged) | `winsdk==1.0.0b10` (platform_system == "Windows") |
| dxcam | verify from installed package metadata before release | `dxcam==0.0.5` (platform_system == "Windows") |
| windows-capture | verify from installed package metadata before release | `windows-capture==1.5.0` (platform_system == "Windows") |

Windows direct pins are exact; a resolved Windows lockfile and
`dxcam`/`windows-capture` licence verification remain release work.

## Optional abilities (`requirements-abilities.txt`, consent install)

| Package | Licence | Pin |
|---|---|---|
| markitdown | MIT | `markitdown==0.1.10` |
| trafilatura | Apache-2.0 | `trafilatura==2.4.0` |
| rapidocr | Apache-2.0 code+models | `rapidocr==3.10.0` |
| duckdb | MIT | `duckdb==2.0.1` |
| polars | MIT | `polars==2.2.0` |
| python-docx | MIT | `python-docx==1.1.2` |
| openpyxl | MIT | `openpyxl==3.1.5` |


Sidecar/external abilities (opt-in, never bundled): Docling MIT
code + per-model licence check at download; IndicTrans2 MIT;
OmniParser v3 MIT weights only (AGPL checkpoints rejected);
gitleaks MIT, osv-scanner Apache-2.0, trivy Apache-2.0 external
binaries (version-checked at runtime; hash-verify at install);
FFmpeg LGPL core only, GPL builds never bundled and do not count
as ready (build checked via `ffmpeg -L` at runtime).

## Dev only (`requirements-dev.txt`, not shipped)

| Package | Licence | Pin |
|---|---|---|
| pytest | MIT | `pytest==8.3.4` |
| hypothesis | MPL-2.0 | `hypothesis==6.155.7` |
| flask | BSD-3-Clause | `flask==3.0.3` |
| python-telegram-bot | LGPL-3.0 (dev/test only, never shipped) | `python-telegram-bot==20.6` |

`python-telegram-bot` is LGPL-3.0 and dev/test only; it must
never enter the shipped installer or runtime requirements.

## Models (consent download, never bundled)

| Model | Licence | Pinning |
|---|---|---|
| LiveKit WakeWord `hey_jarvis` | Apache-2.0 | v2.2.0 release asset, exact size + sha256 `8b554c50…62843`, verified 2026-12-20 |
| Silero VAD | MIT | v6.3 commit `63d4a2a7`, exact size + sha256 `f6f4407b…09b31`, verified 2026-12-20 |
| whisper.cpp binary + GGML weights | MIT | binary b5907 and HF revision `5359861c` tiers incl. large-turbo full; exact sizes + sha256 in onboarding manifest, verified 2026-12-20 |
| Kokoro-82M + voices | Apache-2.0 | kokoro-onnx `model-files-v1.0`, exact sizes + sha256 in manifest, verified 2026-12-20 |
| Smart Turn v3.2 CPU | BSD-2-Clause | pinned revision + sha256, not in default set |
| Embedding/reranker models (EmbeddingGemma2/Qwen3 family) | per-model terms | not downloaded by default; check before any bundling |

All 10 onboarding manifest downloads are pinned and hash-verified;
the manifest is the exact size/hash record.

## Build / shell

| Component | Licence | Notes |
|---|---|---|
| Tauri 2 + official plugins | MIT OR Apache-2.0 | orb/panel shell; Cargo.lock/package-lock to commit |
| PyInstaller | GPL-2.0-or-later with bootloader exception | build-time only; frozen-app distribution permitted |
| NSIS | zlib/libpng-style | build-time only, via Tauri bundler |
| SQLite FTS5 (Python stdlib) | public domain | memory search/recall |
| Google Chrome (user-installed) | Google Chrome terms | real profile first; dedicated JARVIS profile explicit fallback only; never Chromium |
| Vendor CLIs (Claude/Codex/Gemini) | each vendor's terms | sanctioned big-AI handoff when installed; not bundled |
| Cloudflare Workers + D1 | Cloudflare free-tier service terms | optional laptop-off queue; no secrets in repo |

Rejected on licence/owner grounds and registered as such in
`friday/abilities/registry.py`: n8n (Sustainable Use), Firecrawl
and SearXNG (AGPL embedding), MinerU (custom terms), Marker
(OpenRAIL-M weights), NLLB (CC-BY-NC), FLUX-dev (non-commercial),
Groq (owner decision). Piper (GPL), pvporcupine and edge-tts were
dropped earlier. There is no CAPTCHA-solving component; the
verification-wall handler pauses for the human.
