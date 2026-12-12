-- Local copy of Google Calendar events. Future events are replaced on every sync (prd2); past events
-- are kept until retention_days after their end, then pruned by calendar:prune.
CREATE TABLE events (
  id           INTEGER PRIMARY KEY,
  calendar_id  TEXT NOT NULL,                  -- as configured, e.g. 'primary'
  google_id    TEXT NOT NULL,                  -- Google event id (recurring instances have their own)
  title        TEXT NOT NULL DEFAULT '',       -- summary, <= 300 chars, '' when absent
  location     TEXT NOT NULL DEFAULT '',       -- <= 300 chars
  start_utc    TEXT NOT NULL,                  -- UTC; all-day: local midnight of start_date in UTC
  end_utc      TEXT NOT NULL,                  -- UTC; all-day: local midnight of end_date in UTC
  all_day      INTEGER NOT NULL DEFAULT 0 CHECK (all_day IN (0, 1)),
  start_date   TEXT,                           -- all-day only: 'YYYY-MM-DD'
  end_date     TEXT,                           -- all-day only: 'YYYY-MM-DD', exclusive (Google's form)
  transparent  INTEGER NOT NULL DEFAULT 0 CHECK (transparent IN (0, 1)),   -- shown as "free"
  attendees    TEXT NOT NULL DEFAULT '[]',     -- JSON list of lowercased emails, self and rooms excluded
  organizer    TEXT NOT NULL DEFAULT '',       -- lowercased email, '' when self or absent
  html_link    TEXT,
  synced_at    TEXT NOT NULL,                  -- UTC, the sync that last wrote the row
  CHECK ((all_day = 1) = (start_date IS NOT NULL AND end_date IS NOT NULL))
);
CREATE UNIQUE INDEX ux_events_calendar_google_id ON events(calendar_id, google_id);
CREATE INDEX ix_events_start ON events(start_utc);
CREATE INDEX ix_events_calendar_end ON events(calendar_id, end_utc);

-- Last successful sync per configured calendar (survives restarts; shown by /status and /today).
CREATE TABLE calendar_sync_state (
  calendar_id     TEXT PRIMARY KEY,
  last_success_at TEXT NOT NULL,
  event_count     INTEGER NOT NULL               -- rows written for the window by that sync
) WITHOUT ROWID;

-- calendar.event_starting dedupe: one row per (event, start, lead time) already published.
CREATE TABLE calendar_notified (
  id             INTEGER PRIMARY KEY,
  google_id      TEXT NOT NULL,
  start_utc      TEXT NOT NULL,
  minutes_before INTEGER NOT NULL,
  notified_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX ux_calendar_notified ON calendar_notified(google_id, start_utc, minutes_before);
CREATE INDEX ix_calendar_notified_at ON calendar_notified(notified_at);

-- Related-email and pending-VIP lookups read the last days of mail by received_at (prd3).
CREATE INDEX ix_emails_received_at ON emails(received_at);
