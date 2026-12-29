# JARVIS — Quick Start (fresh install, no code editing)

## Windows (the supported install)

You do not edit any code. Steps 2 to 5 are copy-and-paste
commands in a terminal window; everything after that happens
in the Jarvis panel in your browser.

1. Install **Python 3.12** and **Google Chrome** (real Chrome;
   JARVIS never uses Chromium). Use Python 3.12 specifically:
   3.14 is not the tested install yet.
2. Open the JARVIS folder in your file manager (your preferred
   one, e.g. RustyFiles when set in your profile), then open a
   terminal in that folder
   (right-click inside the folder and choose
   "Open in Terminal", if Windows offers it). Paths with spaces
   or OneDrive are fine.
3. Create Jarvis's private Python environment and install what
   it needs. Paste these three lines one at a time and press
   Enter after each. The last line downloads packages, prints a
   lot of text, and can take a few minutes; that is normal.
   ```bat
   py -3.12 -m venv .venv312
   .venv312\Scripts\activate
   pip install -c constraints.txt -r requirements.txt -r requirements-windows.txt
   ```
   If Windows says `py` is not recognized, Python 3.12 is not
   installed properly yet; reinstall or repair it, then redo
   this step.
4. Run first-run setup. This creates a settings file called
   `.env` in the JARVIS folder and puts a panel key in it
   (the `REMOTE_API_KEY` line). Do not skip this: without it
   the panel cannot connect.
   ```bat
   python packaging\first_run.py --no-input
   ```
5. Start JARVIS:
   ```bat
   python start_jarvis.py
   ```
   Leave this terminal window open while you use JARVIS;
   closing it stops JARVIS. If it says the port is in use,
   JARVIS is probably already running: open the panel (next
   step) first instead of starting a second copy. If some
   other program is using that port, type
   `set JARVIS_PORT=8802`, press Enter, start JARVIS again,
   and use port 8802 in the next step's address instead.
6. Open `http://127.0.0.1:8801/panel` in Chrome. If it asks
   for a panel key under **Connect to Jarvis**, open the
   `.env` file from step 4 in Notepad, find the line starting
   `REMOTE_API_KEY=`, and paste the part after the `=` sign,
   then press **Connect**. The key is kept only for this
   browser session, so a new browser session asks again.
7. The first-run setup wizard opens by itself. Its screens
   are **Meet your Jarvis**, **You** (your name, assistant
   name, wake phrase, language), **How freely may it act?**
   (Cautious, Balanced or Limitless; payments always ask
   first and voice listening stays off), **Model provider
   (optional)**, **Chrome and voice (optional)**, and a
   **Setup summary** that honestly lists anything still left
   to do. Press **Back** to change an earlier answer; your
   answers are kept if you refresh the page in the same
   browser session (except a provider key you have not saved
   yet, which is never kept). Press **Do this later** or the
   Escape key to pause setup, and reopen it any time with
   **Run setup again** in the **Settings** section.
8. Chat model: a **detected local chat model needs no cloud
   key** and satisfies setup on its own; the wizard's
   **Model provider (optional)** screen and the **Setup
   checklist** say so when one is detected. An
   embedding/reranker-only local model helps memory search but
   does not answer chat, so it does not count. While JARVIS is
   still checking for a local model, local availability is
   unknown, not ready yet; wait a few seconds and reopen the
   checklist. A saved cloud provider that is not ready (for
   example Cloudflare without its account id, set in the
   **Settings** section) never counts as a route, but beside a
   working local model it is only a named non-blocking warning:
   setup stays ready and the warning names the fix.
   Or use a cloud key: get a **free** key from NVIDIA or
   OpenRouter (your account's API keys page on that provider's
   website), scroll to the **Model providers** section of the
   panel, paste it in that provider's **Paste key** box, press
   **Save key**, then press **Test**. In the wizard, **Save and
   test key** does both and tells you the result before you
   continue. Saved is not green: green means the provider
   accepted a real tiny call. If the test does not pass, JARVIS
   says why (for example account verification still pending at
   NVIDIA, or the free quota window is full at OpenRouter) and
   answers honestly until a local chat model is detected or a
   cloud route is green.
   Keys go to the OS keychain, never into `.env`, chat, or memory,
   and are never shown again after you paste them.
   OpenRouter models are always `:free`; there is no Groq.
9. Chrome: your **primary real Chrome profile** is used by
   default, so Jarvis sees the sites you are already signed
   in to. To pick another real profile, scroll to the
   **Chrome profile (real Chrome only)** section, choose it,
   and press **Use this profile**; or say
   "use my Chrome profile <name>". For auto-connect, allow
   remote debugging at `chrome://inspect/#remote-debugging`.
   The dedicated JARVIS profile is an explicit, labelled
   fallback only and does not have your real profile's logins.
10. Optional sign-ins: stay signed in in your real Chrome
    (preferred), or add a login once in the **Credentials &
    sign-in** section and press **Save credential** (the
    password is write-only into Windows Credential Manager
    and never shown again). Never paste passwords in chat;
    if a site shows a CAPTCHA or a two-step code, JARVIS
    pauses and asks you to do that part.
11. Optional voice: voice is off by default and chat works
    without it. If you want it, scroll to the **Voice**
    section and press **Download voice models**. Listening
    only starts when you press **Start listening**.
12. Check everything: look at the **Setup checklist** section
    near the top of the panel, or ask Jarvis "setup status".
    Each item marked Todo names its exact next step. Ready
    means your profile, a chat model (detected local chat or a
    green cloud key) and your real Chrome profile are done;
    voice is optional and only counts towards fully ready.
    When everything needed is done, the checklist section
    disappears, unless a non-blocking warning (such as a broken
    cloud config beside a working local model) is still named
    there for you to fix later.

Restarting is idempotent: run `python start_jarvis.py` again;
profile, memory, jobs, approvals, and saved keys (keychain)
survive. A corrupt profile/settings file is quarantined and
JARVIS boots degraded with a notice instead of crashing.

## Linux/macOS (development)

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -c constraints.txt -r requirements.txt
python packaging/first_run.py --no-input
python start_jarvis.py   # headless-safe; capture lane degrades honestly
```

Do not add `requirements-windows.txt` here: it is the
Windows-only binding set (its one unmarked pin, `keyring`,
is already in `requirements.txt`). Desktop/Chrome/
voice-hardware lanes are Windows surfaces; on other OSes
JARVIS queues those tasks honestly instead of faking.

## Talk to it

Just say it in the panel (English, Hinglish, or Devanagari):
"kal shaam 5 baje remind karna gym", "why is the sky blue",
"mera exam kab hai", "status batao", "pause karo sab kaam",
"kill switch status", "use my primary Chrome profile".
Payments, sends, and deletes always confirm the exact action
first; "no" cancels a pending confirm.

## Tests

On Windows:

```bat
pip install -c constraints.txt -r requirements.txt -r requirements-windows.txt -r requirements-dev.txt
python -m pytest tests -q
```

On Linux/macOS, omit `-r requirements-windows.txt`.

Optional super-abilities go in a **separate venv** (preferred) or
with core constraints, so they can never upgrade core pins:
`pip install -c constraints.txt -r requirements-abilities.txt`.
`requirements-312.txt` is a deprecated alias for the canonical set.
Troubleshooting first step: `python -m friday.hardening.doctor`.
