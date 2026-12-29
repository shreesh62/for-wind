# Overnight panel/API/security/memory spec audit (2026-12-24)

VM-only. Fakes/TestClient/tmp only. No PC, GitHub, real network,
real keys, sends, payments, deletes, CAPTCHA, or voice start.

## Literal line-by-line read log

Tooling/grep did not count. Read in chunks/whole files:

- `friday/api/__init__.py` 1-11, `app.py` 1-453,
  `dependencies.py` 1-627, `server.py` 1-593, `singular.py` 1-495
- `friday/api/routes/__init__.py` 1-10, `commands.py` 1-126,
  `memory.py` 1-369, `models.py` 1-170, `perception.py` 1-144,
  `status.py` 1-186, `tasks.py` 1-147, `websocket.py` 1-205
- `friday/api/routes/panel.py` 1-7717 (400-line chunks; file has
  since grown with round 1/2 fixes, whose diffs were re-read)
- `friday/api/schemas/__init__.py` 1-40, `commands.py` 1-121,
  `memory.py` 1-175, `models.py` 1-51, `status.py` 1-50,
  `tasks.py` 1-87, `worldstate.py` 1-39
- `friday/memory/__init__.py` 1-39, `capability_memory.py` 1-305,
  `controller.py` 1-111, `episodic.py` 1-199,
  `failure_memory.py` 1-399, `interfaces.py` 1-623,
  `preference_memory.py` 1-461, `procedural.py` 1-348,
  `retrieval_router.py` 1-322, `semantic.py` 1-457,
  `stores.py` 1-588, `working.py` 1-299
- `friday/profile/__init__.py` 1-41, `autonomy.py` 1-532,
  `credentials.py` 1-1159, `fastpath.py` 1-328, `model.py` 1-617,
  `registry.py` 1-570, `store.py` 1-665

## Matrix: intended vs actual

| Area | Intended | Actual | Status |
|---|---|---|---|
| Orb aggregate | Kill/error and unknown pause/kill outrank acting/waiting/paused/idle; foreground set never masks aggregate | `_orb_aggregate` priority kill > unknown > waiting > acting > background > paused > foreground; POST returns aggregate + foreground | OK |
| Orb GET | Fresh state, ETag only revalidates body; kill/toggle/voice never cached | Fresh compute, `always_visible`, voice + daemon orb included; credential/Chrome caches bounded TTL | OK |
| Kill route | `killed:true` only if switch actually tripped | Was fabricated on no-op trip; now verified post-state, 503 otherwise, cleanup still runs | Fixed r1 |
| Kill reset | `killed:false` only if actually reset | Was fabricated on no-op reset; now 409, orb not idled | Fixed r1 |
| Daemon pause/resume | Panel + daemon flags agree or state is unknown/degraded | Was fabricated when panel setter failed; now verified, `paused:null` + degraded reason on divergence, governance requires both exact False | Fixed r1 |
| Toggles | Nine broad toggles; OFF denies, ASK approves, hard floor for send/post/delete/payment/account | `browser,email,files,messaging,coding,shopping_payments,voice_listening,proactive_scheduled,system_control`; gate order off > standing rule > floor > preset > safety gate | OK |
| Presets | cautious/balanced/limitless; payments ASK and voice OFF in every preset; preset neither grants nor revokes mic consent | Exactly so in `PRESETS` + `apply_preset` preserving explicit voice choice | OK |
| Toggle/preset save | Unpersisted change rolls back, esp. voice opt-in | Rollback present; round 2 serialises against concurrent profile mutations so rollback cannot clobber them | Fixed r2 |
| Profile import | Imported file never self-grants authority/consent/privacy/provider/browser/router/repair settings, standing rules, limitless, or >ASK toggles | All stripped/capped; mic opt-in was the hole (ASK-level `voice_listening` survived) and is now stripped, explicit OFF kept | Fixed r1 |
| Profile export | Booted profile, secrets stripped, never overwrite a live profile | So implemented, incl. symlink-resolved destination check | OK |
| Profile switch | Pointer only; restart required to load fully | Response says so; unrelated save does not undo switch | OK |
| Settings concurrency | Concurrent read-merge-save updates both land | Settings-vs-settings fixed r1; voice/toggle/preset/cloud/overlay/chrome/onboarding/standing-rule routes were unlocked and could lose/clobber; now one profile mutation lock incl. `save()` | Fixed r2 |
| Models legacy | Honest unavailable, bounded lists, `truncated` flag | So implemented in `GET /api/models` | OK |
| Provider keys | Saved != tested/green; handles/status only, never values | Setup checklist distinguishes saved vs green; credential endpoints return handles/audit only | OK |
| Local models | Detected local chat != embed/rerank-only; probing/error = unknown | Checklist distinguishes chat vs embed-only and unknown states | OK |
| Free-only | OpenRouter `:free` only, by identity not just host/quirks | Proxy host + stripped quirks allowed paid model; identity now counts at payload + revalidation | Fixed r1 |
| No Groq | Groq refused however labelled/hosted | Proxy-host Groq identity constructed; now refused at construction and revalidation, incl. `my-groq-proxy` | Fixed r1 |
| Privacy slots | Personal data only to personal-eligible providers; import never pins personal provider/model or privacy toggles | Registry defaults + import strip enforce; adapter identity guards above | OK |
| Auth | Fail closed without real key; placeholder keys never authenticate; loopback-only explicit unauth opt-in | So implemented; query-string key 401 in probe | OK |
| CSRF/origin | Cross-origin Origin and cross-site Sec-Fetch-Site refused for state changes; exact CORS, wildcard dropped, plain HTTP loopback/Tauri only | Probe: evil Origin 403, `Origin: null` 403, cross-site POST 403, same-site + key 200 | OK |
| Body | 1,000,000-byte cap incl. chunked; state-changing bodies valid JSON objects; duplicate keys, NaN/Infinity, overflow floats refused; errors never echo input | So implemented in app middleware/dependencies | OK |
| WebSocket | Token via X-API-Key > Sec-WebSocket-Protocol > legacy `?token=`; bounded frames, duplicate keys/constants refused, client + command slots capped | So implemented; package docstring was stale and is fixed r2 | Fixed r2 (docs) |
| Secrets in text | Secret shapes detected/redacted on memory/command/profile lanes | Banned Groq `gsk_` key shape, session-cookie label, Databricks `dapi`+32hex were missed; now covered, neighbours (`cookie policy`, `session expired`) stay clean | Fixed r1 |
| Memory stores | No fabricated stored/deleted/superseded claims; expired/superseded newest shadows older; secret screen on load and write; corrupt rows quarantined, good rows salvaged | Literal read found these already enforced across tiers/store | OK |
| Scheduler | Nested failure evidence is not success | `done` wrapping nested failed/steps/evidence-ok-false advanced as done; now recursive bounded cycle-safe failure scan | Fixed r1 |
| Observer run-once | Plan-only endpoint must not claim an observation ran | Returned `status:"done"` with plan-only detail; now `status:"plan_only"` | Fixed r2 |
| Wiring status | Report actual wired objects | `windows_operator/agents/repair` hard-coded True; now `is not None` on the real attributes | Fixed r2 |
| Benchmark | Honest stub, never fake pass | Runner always `ok:false`, evidence says interface-only/run-on-PC | Honest stub |
| Worldstate | Retired legacy perception, no sparse fake snapshot | Authenticated 410 naming orb/status/doctor replacements; `_clean_url`/`_normalize`/`WorldStateSchema` retained only for callers/tests, no production route uses them | Retired/dead-by-design |
| Legacy lanes | Compatibility commands/memory/tasks/status/singular behaviour separated from production singular path | Present and labelled; not counted as production capability | Compat only |

## Pinned decisions

- Mic consent is per-install; profile import never grants it.
- Kill/reset/pause success is verified post-state, never
  "the method was called"; divergence is unknown/degraded.
- Banned Groq refusal and OpenRouter `:free`-only follow provider
  identity, not host or mutable quirks.
- Top-level success wrapping nested failure evidence is a
  contradiction, not success.
- All profile read-modify-write routes serialise on one lock,
  including `save()` itself.
- Plan-only work reports `plan_only`, never `done`.
