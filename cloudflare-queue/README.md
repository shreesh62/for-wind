# Laptop-off queue (Cloudflare Worker + D1)

Optional and off by default (`cloud.queue_enabled`). While the
laptop is off, the Worker holds tasks, expires stale ones, and
prepares research/prepare work. GUI work is never executed in the
cloud: it becomes `ready_gui` and the desktop runs it on wake
through the same operator pipeline and broad toggles. The cloud
never holds passwords, browser sessions, or master keys.

## Files

- `worker.js` — signed task API + cron prepare/expire sweep.
- `schema.sql` — D1 tables (tasks, nonce replay protection).
- `wrangler.toml` — template, no secrets, `REPLACE_ME` database id.

Local half: `friday/cloudqueue/` (durable SQLite outbox, HMAC
signer, sync engine, exactly-once wake claim).

## Sign-in / deploy steps (owner, one time, free tier)

Nothing here was deployed from the build VM. To switch it on:

1. Create a free Cloudflare account at dash.cloudflare.com and
   verify the email. (If a step blocks, stop and ask whoever
   set JARVIS up; never paste passwords into chat.)
2. Install Node.js LTS on the PC, then `npm install -g wrangler`.
3. `wrangler login` — this opens the browser for Cloudflare
   sign-in; approve it there. Never paste the password into chat.
4. `wrangler d1 create jarvis-queue` — copy the printed
   `database_id` into `wrangler.toml` (replacing `REPLACE_ME...`).
5. `wrangler d1 execute jarvis-queue --remote --file=schema.sql`
   (existing deployments from before completion acks also run
   `wrangler d1 execute jarvis-queue --remote --command
   "ALTER TABLE tasks ADD COLUMN acked_at REAL"` once)
6. Generate a long random queue secret in JARVIS Settings (it is
   stored in Windows Credential Manager), then set the same value
   on the Worker: `wrangler secret put JARVIS_QUEUE_SECRET`
   (paste at the prompt; it never goes in git or chat).
7. `wrangler deploy` — note the `*.workers.dev` URL and paste it
   into JARVIS Settings as `cloud.queue_url`.
8. Turn on the cloud queue toggle in JARVIS. Send a test task,
   close the laptop, reopen: the task should be prepared/ready
   and execute exactly once.

Free-tier envelope is plenty for one person (Workers + D1 + one
cron trigger); re-verify current limits at signup.
