-- JARVIS laptop-off queue — D1 schema (slice 7).
-- Apply: wrangler d1 execute jarvis-queue --remote --file=schema.sql
CREATE TABLE IF NOT EXISTS tasks (
  idempotency_key TEXT PRIMARY KEY,
  device_id       TEXT NOT NULL,
  goal            TEXT NOT NULL,
  kind            TEXT NOT NULL CHECK (kind IN ('prepare','research','gui')),
  payload         TEXT NOT NULL DEFAULT '{}',
  payload_hash    TEXT NOT NULL,
  status          TEXT NOT NULL DEFAULT 'queued_cloud'
                  CHECK (status IN ('queued_cloud','prepared',
                    'ready_gui','done','expired','conflict','failed')),
  created_at      REAL NOT NULL,
  expires_at      REAL NOT NULL,
  version         INTEGER NOT NULL DEFAULT 1,
  prepared_result TEXT NOT NULL DEFAULT '',
  acked_at        REAL
);
CREATE INDEX IF NOT EXISTS idx_tasks_device_status
  ON tasks (device_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_expiry
  ON tasks (expires_at, status);

-- HMAC nonce replay protection (pruned by the cron handler).
CREATE TABLE IF NOT EXISTS nonces (
  nonce   TEXT PRIMARY KEY,
  seen_at REAL NOT NULL
);
