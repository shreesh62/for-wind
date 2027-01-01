# Third-party notices

JARVIS itself is licensed under the Apache License, Version 2.0;
see `LICENSE`. Copyright 2026 Shreesh Karande and JARVIS
contributors. This licence was implemented on the `other-release`
branch on 2026-12-20 and is reversible until it is merged to
`master` or a release is published: before either, the maintainer
can still choose MIT, GPL-3.0, or dual licensing instead. After a
public release, copies already distributed keep Apache-2.0.

Updated 2026-12-20 from the requirements, constraints, Linux and
Windows Python lock (`requirements-lock-windows.txt`), Linux lock,
shell `package-lock.json`, and the onboarding model
manifest in this repo. Licences below were confirmed from package
metadata / licence files at the exact pinned versions (installed
metadata or the pinned wheel's `METADATA` + licence file), not
from memory. Model weights and external binaries keep their own
licences; the project licence does not relicense them. Nothing
below is bundled unless stated; Chrome and vendor CLIs are
user-installed.

## Distribution warning: GPL components in the bundled installer

The project code is Apache-2.0 and every direct runtime
dependency is permissive (MIT/BSD/Apache-2.0/PSF/HPND), so the
source distribution is licence-clean. The resolved transitive
set, however, contains GPL-3.0-or-later components (see
"Transitive runtime dependencies" below): `mouseinfo` (via
pyautogui), `phonemizer` and the eSpeak NG library bundled by
`espeakng-loader` (both via kokoro-onnx). Apache-2.0 is
compatible with GPL-3.0, so combining them is allowed, but
distributing a bundled installer (PyInstaller sidecar) that
includes those components is a GPL distribution event: the
combined work must then be offered under GPL-3.0 terms with
corresponding source, or those components must be removed /
replaced before a bundled community release. Do not describe a
bundled installer as purely Apache-2.0 while they are inside.
Installing from source with pip, where the user fetches
dependencies themselves, does not bundle them.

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
| pyautogui | BSD-3-Clause (but see GPL transitive `mouseinfo`) | `pyautogui==0.9.54` |
| pywinauto | BSD-3-Clause | `pywinauto==0.6.9` (platform_system == "Windows") |
| pillow | HPND (MIT-CMU in newer metadata) | `pillow==10.4.0` |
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
| kokoro-onnx | MIT (licence file in the 0.6.1 wheel; Kokoro-82M model weights are Apache-2.0, see Models) | `kokoro-onnx==0.6.1` |
| comtypes | MIT | `comtypes==1.5` (platform_system == "Windows") |
| tzdata | licence to confirm from the pinned wheel metadata when the Windows lock is regenerated (see lock note below); IANA tz database data for `zoneinfo` on Windows | `tzdata==2025.2` (platform_system == "Windows") |

Direct runtime pins are constrained by `constraints.txt`; the
resolved sets are `requirements-lock-linux.txt` and
`requirements-lock-windows.txt`. Playwright is used only to
attach over CDP to the user's installed Google Chrome (real
profile, or the explicitly labelled dedicated fallback); no
`playwright install` step may download bundled Chromium.

## Windows extras (`requirements-windows.txt`)

| Package | Licence | Pin |
|---|---|---|
| pywin32 | PSF | `pywin32==312` (platform_system == "Windows") |
| pywinauto | BSD-3-Clause | `pywinauto==0.6.9` (platform_system == "Windows") |
| uiautomation | Apache-2.0 | `uiautomation==2.0.29` (platform_system == "Windows") |
| comtypes | MIT | `comtypes==1.5` (platform_system == "Windows") |
| keyring | MIT | `keyring==25.5.0` |
| sounddevice | MIT (PortAudio MIT) | `sounddevice==0.5.6` (platform_system == "Windows") |
| pycaw | MIT (licence file in the 20240210 wheel) | `pycaw==20240210` (platform_system == "Windows") |
| winsdk | MIT (beta pin, flagged) | `winsdk==1.0.0b10` (platform_system == "Windows") |
| dxcam | MIT, verified 2026-12-20 from the `dxcam==0.0.5` wheel `METADATA` (`License: MIT`) and its bundled `LICENSE` (Copyright (c) 2022 Rain); upstream github.com/ra1nty/DXcam is MIT | `dxcam==0.0.5` (platform_system == "Windows") |
| windows-capture | MIT, verified 2026-12-20 from the `windows-capture==1.5.0` wheel `METADATA` (`License: MIT`) and its bundled `LICENCE` (Copyright (c) 2023 NiiightmareXD); PyPI 1.5.0 page and github.com/NiiightmareXD/windows-capture state MIT | `windows-capture==1.5.0` (platform_system == "Windows") |
| tzdata | licence to confirm from the pinned wheel metadata when the Windows lock is regenerated (see lock note below) | `tzdata==2025.2` (platform_system == "Windows") |

Both `dxcam==0.0.5` and `windows-capture==1.5.0` require
`opencv-python` (unpinned upstream), so OpenCV is a real
transitive Windows dependency: `opencv-python==5.1.0.95`,
Apache-2.0 (wheel metadata `License: Apache 2.0`), resolved in
`requirements-lock-windows.txt`. It is large; replacing the two
capture backends or pinning/forking them is the way to drop it.

## Transitive runtime dependencies (resolved locks)

From `requirements-lock-windows.txt` (72 packages) and
`requirements-lock-linux.txt` (77 packages), licences confirmed
from package metadata at the locked versions on 2026-12-20.
Permissive unless flagged:

Lock gap found 2026-12-27: `tzdata==2025.2` is a direct
Windows pin in `requirements.txt`, `requirements-windows.txt`
and `constraints.txt`, but it is absent from both resolved
locks, so a `--require-hashes` install from the Windows lock
does not install it. Regenerate the Windows lock (with
hashes) on Windows before release and confirm the tzdata
licence from that wheel's metadata at the same time; do not
hand-write a hash. The installer dry run does not currently
check lock coverage of direct pins.

- MIT: annotated-doc, annotated-types, anyio, attrs,
  blinker (dev), pluggy (dev),
  charset-normalizer, dlinfo, et-xmlfile, greenlet (MIT AND
  PSF-2.0), h11, iniconfig (dev), jaraco.classes,
  jaraco.context, jaraco.functools, more-itertools, mss,
  onnxruntime, openpyxl, pydantic-core, pyscreeze, pytweening,
  six, sniffio (MIT OR Apache-2.0), typing-inspection, urllib3.
- BSD-3-Clause / BSD: click, cloudpickle, httpcore, httpx,
  idna, itsdangerous (dev), Jinja2 (dev), joblib, MarkupSafe
  (dev), protobuf, pycparser, pygetwindow, pymsgbox (BSD-3
  licence file; its PyPI classifier saying GPLv3+ is stale),
  pyperclip, pyrect, pywin32-ctypes, starlette, Werkzeug (dev).
- Apache-2.0: flatbuffers, opencv-python (Windows, via dxcam /
  windows-capture), packaging (Apache-2.0 OR BSD-2-Clause),
  sortedcontainers (Linux dev chain).
- PSF-2.0: typing-extensions. cffi: MIT-0. lxml: BSD-3-Clause
  (plus libxml2/libxslt MIT-style licences in its licence files).
- **MPL-2.0: certifi** (CA bundle; file-level copyleft,
  compatible with Apache-2.0 distribution, keep its notices).
  Hypothesis is also MPL-2.0 but dev-only.
- **GPL-3.0-or-later: mouseinfo** (via pyautogui, all
  platforms), **phonemizer** (via kokoro-onnx), and the
  **eSpeak NG** shared library + data bundled inside
  `espeakng-loader` (via kokoro-onnx; loader metadata states no
  licence, eSpeak NG upstream is GPL-3.0-or-later). See the
  distribution warning above.
- Linux-only: python3-xlib GPL-2.0 (via pyautogui on Linux),
  SecretStorage BSD-3-Clause, jeepney MIT (keyring chain).
  The shipped product targets Windows; a bundled Linux build
  would add the GPL-2.0 obligation.
- cryptography (Linux lock, via SecretStorage chain):
  Apache-2.0 OR BSD-3-Clause.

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

Abilities install into a separate venv on consent and are never
bundled in the installer. Their resolved transitive set on
Windows/Python 3.12 (uv, 2026-12-20) is: beautifulsoup4,
certifi, charset-normalizer, click, colorama, colorlog,
courlan, dateparser, defusedxml, duckdb, et-xmlfile,
flatbuffers, htmldate, idna, lxml, magika, markdownify,
markitdown, numpy, omegaconf, onnxruntime,
opencv-python-headless, openpyxl, packaging, pillow, polars,
polars-runtime-32, protobuf, pyclipper, python-dateutil, pytz,
pyyaml, rapidocr, regex, requests, shapely, six, soupsieve,
tqdm, trafilatura, typing-extensions, tzdata, tzlocal, urllib3.
Verify each transitive licence from package metadata before
ever bundling abilities; do not bundle them on this list alone.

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
| pytest-timeout | MIT | `pytest-timeout==2.4.0` |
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
| TinyASR packs (en-ru-uk, hi-mr-ur) + shim source | Apache-2.0 | dkaraush/tinyasr commit `82df8aaa`, exact sizes + sha256 in onboarding manifest, verified 2027-01-01; shim built by installer/CI, never bundled |
| Kokoro-82M + voices | Apache-2.0 | kokoro-onnx `model-files-v1.0`, exact sizes + sha256 in manifest, verified 2026-12-20 |
| Smart Turn v3.2 CPU | BSD-2-Clause | pinned revision + sha256, not in default set |
| Embedding/reranker models (EmbeddingGemma2/Qwen3 family) | per-model terms | not downloaded by default; check before any bundling |

All 7 onboarding manifest downloads are pinned and hash-verified;
the manifest is the exact size/hash record.

## Build / shell

| Component | Licence | Notes |
|---|---|---|
| Tauri 2 + official plugins | MIT OR Apache-2.0 | orb/panel shell; `shell/package-lock.json` (@tauri-apps/api 2.13.0, cli 2.13.1, plugin-autostart 2.7.0, plugin-updater 2.14.1, all MIT/Apache-2.0 per lockfile; there is no plugin-process dependency). Rust crates in `shell/src-tauri/Cargo.toml` (tauri, tauri-build, tauri-plugin-autostart, tauri-plugin-updater, serde) have no `Cargo.lock` yet, so no Rust licence inventory is claimed: generate the lock on a machine with Cargo and verify each crate licence from its metadata before release (see `docs/release-signing.md`) |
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

## Mechanism inspiration (no code copied)

The virtual-cursor / task-progress overlay (`friday/overlay/`,
`docs/overlay-cursor-progress.md`) is an original implementation.
Mechanisms were studied from the 2026-12-20 Skydive-alternative
survey (`github-adopt-a-skydive.md` in the research notes) and
reimplemented from scratch; no source code, assets or text were
copied from any of these projects:

| Project | Licence | Mechanism studied |
|---|---|---|
| DeskDive (lymvista/DeskDive) | MIT OR Apache-2.0 | Overlay excluded from screen capture via display affinity; per-thread DPI awareness contexts |
| Freefall (walidboulanouar/freefall) | MIT | On-screen companion showing where the agent is about to act |
| Opensky (saadkamal/opensky) | MIT | Highlighting the candidate control before acting |
| localdive (EschatiaLabs/localdive) | Apache-2.0 | Optional lightweight overlay; capture origin+scale coordinate mapping (PySide6 shell rejected as heavier than raw Win32 here) |
| openSkydive (ThinkFlowLab/openSkydive) | Apache-2.0 | One shared protocol-fixture file across daemon/frontend/tests (`friday/overlay/fixtures.jsonl`, JARVIS's own schema) |
| Jiwa (AryaBandhu/jiwa, v0.9.2; itself an Opensky derivative) | MIT (dual copyright: Aryabandhu/Yashu Developer + Saad Kamal/Opensky) | Glide movement (straight minimum-jerk, max 198ms, segment-contained, abort-per-frame), overlay mark vocabulary (pointer/pulse/numbered badges/padded clamped target box/labels, reduced motion), target re-identification after movement (bounded, fail-closed, approved clicks never follow), hover-disambiguate (right wala)-exact-confirm-re-verify flow; all reimplemented in friday/overlay/ (animation/render; the
tracking/hover modules were retired as dead 2026-12-23). Its Electron shell, tremor/overshoot humanPath, hands-free send/purchase default, Gemini-Live-first/paid routes and analytics were not adopted |

Electron (Opensky) and Rust/Tauri overlay stacks were explicitly
not adopted; the Windows shell is stdlib ctypes + GDI layered
windows, adding no new dependency.

The motor-skill layer (`friday/motor/`, `docs/motor-skill.md`)
is likewise original. Additional mechanisms studied from the
2026-12-20 hands audit and reimplemented, no code copied:
Cua/cua-driver (MIT, Copyright (c) 2025 Cua AI, Inc.) --
delivery honesty (background drags silently dropped by
Chromium/WebView2/WPF, so drag/draw is foreground-labelled or
refused), presentation-only agent cursor decoupled from input
policy, snapshot-before/after outcome discipline;
agent-desktop (Apache-2.0, vercel-labs) -- release guard on
abort (button/key sweep), snapshot-bound identity with
stale/ambiguous refusal, delivery evidence tri-state;
Jiwa/Opensky (MIT, dual copyright above) -- minimum-jerk glide
timing for button-up travel, abort-per-frame, skip-late-frames
(travel only; held-button samples are never skipped).
Overlay79 activation ladder (friday/human/surfaces.py) likewise
reimplements, no code copied: Freefall (MIT) pattern-availability
row ladder, Cua/cua-driver (MIT) per-pattern outcome recording,
agent-desktop (Apache-2.0) delivery dispositions
(not_delivered/delivered_unverified/delivered_verified/
delivery_uncertain, retry only not_delivered), localdive
(Apache-2.0) per-element failure isolation and named
pointer-only refusal.
Open Interface (GPL-3.0) was mechanism awareness only: no code,
no assets, nothing derived. No CAPTCHA/anti-bot mechanism is
used anywhere in the motor layer.

agent-desktop (vercel-labs, Apache-2.0) is also used unmodified
as a pinned external CLI substrate (v1.4.1) behind
friday/human/executor_core.py via friday/human/agent_desktop.py.
No agent-desktop source is copied; attribution and npm integrity
pin live in vendor/agent-desktop/. JARVIS gates/verification
remain JARVIS code; pywinauto is the fallback substrate.
