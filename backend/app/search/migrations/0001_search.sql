-- search.db (specs/local-search/prd.md "Data model"): fully rebuildable, never in the backup.

-- One row per indexed item. Its id is also the docs_fts rowid and the API hit id.
CREATE TABLE docs (
  id           INTEGER PRIMARY KEY,
  kind         TEXT NOT NULL CHECK (kind IN ('doc', 'email', 'event')),
  source_id    TEXT NOT NULL,            -- doc: '<folder>/<relpath>'; email: str(emails.id);
                                         -- event: '<calendar_id>/<google_id>' (events.id changes on resync)
  root         TEXT,                     -- doc only: folder name
  path         TEXT,                     -- doc only: POSIX path relative to the folder
  title        TEXT NOT NULL DEFAULT '',
  modified_at  TEXT,                     -- UTC: doc mtime, email received_at, event start_utc
  mtime_ns     INTEGER,                  -- doc only: st_mtime_ns at indexing
  size         INTEGER,                  -- doc only: bytes
  sha256       TEXT,                     -- doc: file hash (NULL when too_large); email/event: fingerprint
  status       TEXT NOT NULL DEFAULT 'ok'
               CHECK (status IN ('ok', 'name_only', 'too_large', 'error')),
  truncated    INTEGER NOT NULL DEFAULT 0 CHECK (truncated IN (0, 1)),
  error        TEXT,                     -- short English reason when status = 'error' (<= 200 chars)
  meta_json    TEXT NOT NULL DEFAULT '{}',   -- the hit's "meta" (and event html_link)
  indexed_at   TEXT NOT NULL,
  CHECK ((kind = 'doc') = (root IS NOT NULL AND path IS NOT NULL))
);
CREATE UNIQUE INDEX ux_docs_kind_source ON docs(kind, source_id);
CREATE INDEX ix_docs_root ON docs(root) WHERE root IS NOT NULL;
CREATE INDEX ix_docs_status ON docs(status) WHERE status <> 'ok';

-- Full text. rowid = docs.id. Regular (content-storing) table: snippet() needs the text.
CREATE VIRTUAL TABLE docs_fts USING fts5(
  title, content, meta,
  tokenize = 'unicode61 remove_diacritics 2'
);

-- Live changes waiting for the next queue drain.
CREATE TABLE queue (
  source_id  TEXT PRIMARY KEY,           -- '<folder>/<relpath>'
  root       TEXT NOT NULL,
  path       TEXT NOT NULL,
  queued_at  TEXT NOT NULL
);

-- Small key/value state: last_reconcile_at, full_reindex ('1' = next night run re-extracts all),
-- reindex_now ('1' = start a full run within a minute), indexed_roots (JSON list of folder names whose
-- first full index finished), in_progress (source_id being extracted: poison-file marker).
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- One row per indexer run; the service keeps the last 30.
CREATE TABLE index_runs (
  id             INTEGER PRIMARY KEY,
  mode           TEXT NOT NULL CHECK (mode IN ('night', 'queue', 'full')),
  started_at     TEXT NOT NULL,
  finished_at    TEXT,
  outcome        TEXT CHECK (outcome IN ('ok', 'interrupted', 'failed')),
  files_seen     INTEGER NOT NULL DEFAULT 0,
  files_indexed  INTEGER NOT NULL DEFAULT 0,
  files_removed  INTEGER NOT NULL DEFAULT 0,
  errors         INTEGER NOT NULL DEFAULT 0,
  detail         TEXT                    -- English, e.g. 'folder trabajo unavailable'
);
