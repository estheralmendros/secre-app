-- Phone-signals context state (specs/phone-signals/prd.md section 3). One row per key; tiny.
CREATE TABLE context_state (
  key         TEXT PRIMARY KEY CHECK (key IN ('location','network','mode_auto','mode_manual')),
  value       TEXT,             -- NULL only for location after geofence_exit (left the place)
  set_at      TEXT NOT NULL,    -- UTC
  expires_at  TEXT,             -- location/network: set_at + TTL; mode_manual: override end; mode_auto: NULL
  device_id   INTEGER,          -- device whose event/request caused it (no FK: display only)
  origin      TEXT NOT NULL     -- 'event:context.wifi_connected', 'rule:<id>', 'voice:<cmd>', 'api'
) WITHOUT ROWID;
