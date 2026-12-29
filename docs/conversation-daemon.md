# Conversational JARVIS + background daemon

The panel app is rarely needed. Chat text (and voice
transcripts, when voice is explicitly enabled — it is off by
default and last in the verification sequence) go through
one conversational layer (`friday/conversation/`);
background work runs in a supervised daemon (`friday/daemon/`);
terminal work is allowlisted (`friday/terminal/`); optional
super-abilities register lazily (`friday/abilities/`).

## Just talk to it (English / Hinglish / Devanagari)

- Schedule/remind: "kal shaam 5 baje remind karna gym",
  "roz subah 8 baje check email schedule karo",
  "har 30 minute mein paani pina yaad dilana",
  "कल सुबह 7 बजे याद दिलाना दवाई लेनी है",
  "scheduled jobs dikhao", "cancel gym reminder" (confirms).
- Toggles/settings: "email band karo", "voice chalu karo"
  (confirms), "call me Aarav", "language hinglish kar do",
  "autonomy balanced kar do" (limitless confirms).
- Approvals: "approvals dikhao", "approve the payment one"
  (exact amount confirms), "deny second", "approve all"
  (confirms).
- Keys: "nvidia key status", "openrouter key test karo".
  Values are never shown or spoken.
- Memory: "yaad rakho mera exam Friday hai",
  "what do you remember about exam", "forget exam" (confirms
  the exact items), "forget everything" (strong confirm).
- Tasks/escalation: plain tasks queue/run through the governed
  operator; consequential ones (pay/send/delete/book) confirm
  the exact goal and amount first. "Ask ChatGPT to..." assesses
  own capability first and confirms before any handoff.
- Terminal: "git status", "run: python --version",
  "system info". Chaining/injection is refused; approval-class
  commands confirm the exact command.
- Control: "pause" / "ruk jao", "resume" / "wapas chalu karo",
  "kill switch", "reset kill switch" (confirms), "status" /
  "kya chal raha hai". Control and status work even when killed;
  acting does not.
- Ambiguity asks one question ("5:00 AM ya PM?") and remembers
  the pending slot per session for 5 minutes. "Cancel" abandons.
- Speak vs act: identity/capabilities/time/memory questions are
  answered directly; general questions use the paste-key router
  (free models only, no Groq); no key = honest message, never a
  fake answer.

API: `POST /api/panel/conversation {text, session, source}`,
`POST /api/panel/command` (conversational intents delegate),
`GET /api/panel/daemon`, `POST /api/panel/daemon/{pause,resume,
kill,reset-kill}`, `GET /api/panel/abilities[/{id}]`,
`GET /api/panel/terminal/system`, `POST /api/panel/terminal`.

## Daemon

- Single instance per profile (file lock + holder record;
  second instance refused with holder pid; dead-pid stale lock
  taken over deliberately).
- Supervised loops: scheduler (30s), file watchers (10s),
  heartbeat (15s), maintenance (10m), control file (2s). A
  crashing loop restarts with exponential backoff; a crash loop
  trips a circuit breaker instead of spinning.
- Pause holds scheduled/background work without losing jobs;
  kill stops tasks and voice; both work by chat/voice, panel,
  API and CLI (`python -m friday.daemon pause|resume|kill|
  reset-kill|status|stop`).
- Idle budgets: maintenance (lifecycle poll, memory
  consolidation) defers on low battery, thermal throttling,
  fullscreen/meeting, or sustained user CPU.
- Heartbeat: `daemon/heartbeat.json` in the profile (atomic),
  tray/orb status via `GET /api/panel/daemon` and
  `GET /api/panel/orb`. Logs rotate (2MB x 5) with secret
  redaction in `daemon/logs/daemon.log`.
- Autostart (Windows): per-user logon Task Scheduler task,
  interactive session, least privilege, restart on failure, no
  wake-to-run. Install: `python -m friday.daemon
  install-autostart --root .` or
  `scripts\install_autostart.ps1`; remove with
  `scripts\uninstall_autostart.ps1`. No admin needed.
- Standalone: `python -m friday.daemon run`.

## Terminal allowlist

argv only, never a shell. Categories: safe_read (git reads,
python/pip queries, system info, ffprobe, pinned scanners,
PowerShell Get-*/templates), approval (git write/push, package
install, tests, scripts, ffmpeg writes, file writes, process
kill, network fetch), refused (chaining/redirection/substitution,
sudo/admin lanes, rm/del, secret paths, encoded PowerShell,
metadata endpoints, unknown tools). cwd confined to the
workspace, child env scrubbed of keys/tokens, timeout kills the
process tree, output capped head+tail, concurrency bounded,
every run audit-logged to memory.

## Super-abilities

Registry entries carry licence (code + weights), toggle, size,
isolation, golden test and install hint. P0: MarkItDown,
Docling, Office write, RapidOCR, Trafilatura, DuckDB, Polars,
Gitleaks/OSV-Scanner/Trivy (pinned external), OmniParser v3
MIT interface, IndicTrans2/Hinglish, FFmpeg external. Nothing
heavy imports or downloads at startup;
`requirements-abilities.txt` lists the optional pins.
Install-on-consent from conversation is **not yet wired**
(registry + install hints only; see
`docs/component-gaps-closure.md` row 25).
Licence traps (n8n, Firecrawl, MinerU/Marker weights, NLLB,
FLUX-dev, Groq) are registered as rejected with the reason.
