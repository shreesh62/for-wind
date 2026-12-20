# JARVIS — Quick Start (fresh install, no code editing)

## Windows (the supported install)

1. Install **Python 3.12** and **Google Chrome** (real Chrome;
   JARVIS never uses Chromium).
2. Open a terminal in the JARVIS folder. Paths with spaces or
   OneDrive are fine; quote them if you type a full path.
3. Create the environment and install dependencies:
   ```bat
   py -3.12 -m venv .venv312
   .venv312\Scripts\activate
   pip install -r requirements.txt -r requirements-windows.txt
   ```
   Python 3.14 is not the tested install (some pinned packages
   have no 3.14 wheels yet); use 3.12.
4. Start JARVIS:
   ```bat
   python start_jarvis.py
   ```
   If it says the port is in use, JARVIS is probably already
   running: open the panel first, or start with
   `set JARVIS_PORT=8802` then run it again.
5. Open `http://127.0.0.1:8801/panel`. If it asks for an API key,
   that is `REMOTE_API_KEY` from your `.env` (created by
   `python packaging\first_run.py` if you ran it). Paste it once;
   it is kept only for this browser session (sessionStorage,
   never persisted), so a fresh browser session asks again.
6. Finish the first-run wizard (your name, language, autonomy).
7. Paste a **free** NVIDIA or OpenRouter key in
   **Settings -> Model providers**, then press **Test**.
   Saved is not green: green means the provider accepted a real
   tiny call. Red usually means account verification pending
   (NVIDIA) or the free quota window is full (OpenRouter);
   JARVIS says which, and answers honestly until a route is green.
   Keys go to the OS keychain, never into `.env`, chat, or memory.
   OpenRouter models are always `:free`; there is no Groq.
8. Chrome: your **primary real Chrome profile** is used by
   default. Pick another real profile in Settings -> Chrome
   profile, or say "use my Chrome profile <name>". For
   auto-connect, allow remote debugging at
   `chrome://inspect/#remote-debugging`. The dedicated JARVIS
   profile is an explicit, labelled fallback only.
9. Optional sign-ins: stay signed in in your real Chrome
   (preferred), or add logins once in Settings -> Credentials
   (write-only into Windows Credential Manager). Never paste
   passwords in chat; CAPTCHA/2FA pause for you (human lane).
10. Optional voice: open Voice in the panel and download the
    voice models when prompted. Chat works without it.
11. Check everything: say **"setup status"** or look at the
    Setup checklist in the panel. Each todo names the exact
    next step.

Restarting is idempotent: run `python start_jarvis.py` again;
profile, memory, jobs, approvals, and saved keys (keychain)
survive. A corrupt profile/settings file is quarantined and
JARVIS boots degraded with a notice instead of crashing.

## Linux/macOS (development)

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python start_jarvis.py
```

Desktop/Chrome/voice-hardware lanes are Windows surfaces; on
other OSes JARVIS queues those tasks honestly instead of faking.

## Talk to it

Just say it in the panel (English, Hinglish, or Devanagari):
"kal shaam 5 baje remind karna gym", "why is the sky blue",
"mera exam kab hai", "status batao", "pause karo sab kaam",
"kill switch status", "use my primary Chrome profile".
Payments, sends, and deletes always confirm the exact action
first; "no" cancels a pending confirm.

## Tests

```bash
python -m pytest tests -q
```
