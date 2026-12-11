-- One row per INBOX message the connector ingested (never the full body).
CREATE TABLE emails (
  id           INTEGER PRIMARY KEY,
  account      TEXT NOT NULL,                    -- EmailAccount.name
  uidvalidity  INTEGER NOT NULL,
  uid          INTEGER NOT NULL,                 -- INBOX UID at ingest time
  message_id   TEXT,                             -- Message-ID header, <= 500 chars
  from_addr    TEXT NOT NULL DEFAULT '',         -- lowercased address, '' when absent
  from_name    TEXT NOT NULL DEFAULT '',         -- decoded display name, <= 200 chars
  subject      TEXT NOT NULL DEFAULT '',         -- decoded, <= 500 chars
  level        TEXT NOT NULL CHECK (level IN ('vip','normal','noise')),
  reason       TEXT NOT NULL CHECK (reason IN ('vip','muted','pattern','newsletter','default')),
  received_at  TEXT NOT NULL,                    -- IMAP INTERNALDATE, UTC
  ingested_at  TEXT NOT NULL,                    -- when the assistant stored it (clock), UTC; used by prune
  digest_at    TEXT,                             -- set by digest.add: queued for the next digest
  digested_at  TEXT,                             -- set by digest.send when it was sent
  archived_at  TEXT,                             -- set by email.archive / email.move (left INBOX)
  folder       TEXT,                             -- destination of email.move / plain-IMAP email.archive
  labels       TEXT NOT NULL DEFAULT '[]',       -- JSON list of labels added by email.label
  duplicate_of INTEGER                           -- earlier row with the same (account, message_id): not published
);
CREATE INDEX ix_emails_account_message_id ON emails(account, message_id) WHERE message_id IS NOT NULL;
CREATE UNIQUE INDEX ux_emails_account_uid ON emails(account, uidvalidity, uid);
CREATE INDEX ix_emails_level_id ON emails(level, id);
CREATE INDEX ix_emails_account_id ON emails(account, id);
CREATE INDEX ix_emails_digest_pending ON emails(digest_at) WHERE digest_at IS NOT NULL AND digested_at IS NULL;
CREATE INDEX ix_emails_archived_at ON emails(archived_at) WHERE archived_at IS NOT NULL;
CREATE INDEX ix_emails_ingested_at ON emails(ingested_at);

-- Catch-up position per account and folder (only 'INBOX' today).
CREATE TABLE email_sync_state (
  account     TEXT NOT NULL,
  folder      TEXT NOT NULL,
  uidvalidity INTEGER NOT NULL,
  last_uid    INTEGER NOT NULL,                  -- highest UID processed (or skipped) in this uidvalidity
  updated_at  TEXT NOT NULL,
  PRIMARY KEY (account, folder)
) WITHOUT ROWID;
