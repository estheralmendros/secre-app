CREATE TABLE devices (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 64),
  token_hash  TEXT NOT NULL UNIQUE,            -- sha256 hex of the token
  created_at  TEXT NOT NULL,
  last_seen   TEXT,
  revoked_at  TEXT
);
CREATE UNIQUE INDEX ux_devices_active_name ON devices(name) WHERE revoked_at IS NULL;

CREATE TABLE pairing_codes (
  id          INTEGER PRIMARY KEY,
  code_hash   TEXT NOT NULL UNIQUE,            -- sha256 hex of the normalised code
  device_name TEXT NOT NULL,
  created_at  TEXT NOT NULL,
  expires_at  TEXT NOT NULL,                   -- created_at + 5 min
  used_at     TEXT,
  invalidated_at TEXT,                         -- set on lockout
  device_id   INTEGER REFERENCES devices(id)
);

-- One row per handled event that had at least one candidate rule. Stored once and referenced by every
-- run of that event (not copied per run) to spare the SD card and to correlate the runs of one event.
CREATE TABLE rule_events (
  id          INTEGER PRIMARY KEY,
  event       TEXT NOT NULL,                   -- JSON {"type","ts","device_id","data"}
  ts          TEXT NOT NULL                    -- when the runner handled it (UTC)
);
CREATE INDEX ix_rule_events_ts ON rule_events(ts);

CREATE TABLE rule_runs (
  id          INTEGER PRIMARY KEY,
  rule        TEXT NOT NULL,                   -- rule id (rules live in files, no FK)
  event_id    INTEGER NOT NULL REFERENCES rule_events(id),
  status      TEXT NOT NULL CHECK (status IN ('running','ok','error','no_match','skipped','dry_run')),
  result      TEXT,                            -- JSON, see prd2 "Run record"
  dry_run     INTEGER NOT NULL DEFAULT 0,
  skipped_by  TEXT,                            -- id of the rule whose stop skipped this one
  late        INTEGER NOT NULL DEFAULT 0,      -- scheduled run executed after a missed fire time
  error       TEXT,                            -- short English summary when status='error'
  ts          TEXT NOT NULL
);
CREATE INDEX ix_rule_runs_rule_id ON rule_runs(rule, id);
CREATE INDEX ix_rule_runs_ts ON rule_runs(ts);
CREATE INDEX ix_rule_runs_event_id ON rule_runs(event_id);

CREATE TABLE lists (
  name  TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY (name, value)
) WITHOUT ROWID;

CREATE TABLE access_log (
  id          INTEGER PRIMARY KEY,
  ts          TEXT NOT NULL,
  device_id   INTEGER REFERENCES devices(id),  -- NULL when the token was missing/invalid
  login       TEXT,                            -- Tailscale-User-Login, if any
  method      TEXT NOT NULL,
  path        TEXT NOT NULL,                   -- path only, never the query string
  status      INTEGER NOT NULL,                -- HTTP status; for /ws: 403 (handshake refused) or 101
  close_code  INTEGER,                         -- /ws only: WebSocket close code (1000, 1013, 4401, 4403, ...)
  duration_ms INTEGER NOT NULL                 -- for /ws: connection lifetime
);
CREATE INDEX ix_access_log_ts ON access_log(ts);

CREATE TABLE schedule_state (
  job_id       TEXT PRIMARY KEY,               -- 'rule:<id>' or 'builtin:backup' / 'builtin:prune'
  last_fire_at TEXT NOT NULL                   -- UTC, last time the job actually ran
);
