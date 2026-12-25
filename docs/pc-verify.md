# PC-only verification checklist

Run on the real Windows PC, in a separately approved round.
Nothing here is claimed verified from the Linux VM. Last PC
proof (2026-12-24): strict smoke 4/4 once, full T01-T20
3 PASS / 17 FAIL; overnight VM work since then is not
PC-proven, and T21 has not been sent. Voice
stays off and last: do not run the Voice section until the
text task sequence passes (T01-T20, then the gated T21
self-message) and the owner explicitly enables voice.

## Surface and Chrome
- [ ] Primary/selected REAL Chrome profile is the default lane:
      selector in Settings + conversation, discovery from Local
      State, autoConnect via DevToolsActivePort
      (chrome://inspect/#remote-debugging) attaches to the running
      real Chrome; profile switching primary<->selected verified
      by signed-in identity on screen. Never Chromium.
- [ ] Dedicated JARVIS Chrome profile only as explicit labelled
      fallback (confirm in UI/conversation), CDP on 127.0.0.1:9333,
      separate sign-ins; switching back to primary restores real
      profile. Generic CDP port with unverifiable profile is
      refused, not mislabelled.
- [ ] Playwright 1.66 extension lane with browser.extension_lane
      enabled and the extension installed.
- [ ] Gmail/Maps/YouTube fastpaths verify on screen; screenshot
      and lock-screen routines produce evidence.

## Windows backends
- [ ] pywinauto UIA tree/patterns on Notepad, Settings, and
      the profile file manager (RustyFiles when preferred;
      never assume Explorer).
- [ ] pywin32 window enumeration, cloaked detection, DPI, move.
- [ ] Clipboard round-trip with Devanagari text.
- [ ] SendInput Unicode typing including Devanagari.
- [ ] WASAPI volume read-back and GSMTC media keys.
- [ ] BitBlt capture; DXGI/WGC capture if installed.
- [ ] ShellExecute launch, registry read/write, Task Scheduler
      registration, virtual desktop move, Recycle Bin undo.
- [ ] WiFi/Bluetooth WinRT scans.

## Voice
- [ ] Download voice models with consent; pin hashes after first
      verified download.
- [ ] LiveKit hey_jarvis wake, Silero endpointing, whisper.cpp
      large-v3-turbo transcription, Kokoro playback, barge-in.
- [ ] Sounddevice loop on the real microphone and speakers.

## Models and escalation
- [ ] Paste each provider key, run key test, confirm routing and
      quota ledgers against real dashboards.
- [ ] Local llama.cpp/Ollama detection and tier model load;
      loopback-only endpoint refusal for non-local URLs.
- [ ] Sanctioned CLI handoff for each installed vendor CLI.

## Installer
- [ ] python scripts/build_installer.py on Windows, install the
      NSIS package per-user, first run, uninstall keeps profile.

## Conversation, daemon, terminal, abilities
- [ ] Voice/chat: Hinglish schedule, toggle, approval, memory,
      pause/resume/kill/reset end to end on the real mic.
- [ ] Daemon autostart: install-autostart, log off/on, single
      instance, heartbeat fresh, tray/orb status, pause by voice.
- [ ] Terminal: PowerShell templates (battery/disks/services),
      winget list, git/python in a real project, injection refusal.
- [ ] Abilities first-use installs: MarkItDown, RapidOCR
      Devanagari golden set, DuckDB CSV, Gitleaks/OSV/Trivy
      pinned binaries, FFmpeg build licence (`ffmpeg -L`).
