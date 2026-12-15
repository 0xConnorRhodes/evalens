-- Migration bookkeeping. PRAGMA user_version is the authority on the
-- schema version; schema_migration is the human-readable history.
CREATE TABLE schema_migration (
    version    INTEGER PRIMARY KEY CHECK (version >= 1),
    name       TEXT    NOT NULL,
    checksum   TEXT    NOT NULL,
    applied_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;

-- Packaged seed data (manufacturers and aliases) is upserted on open when
-- the seed file's hash differs from the one recorded here.
CREATE TABLE seed_state (
    name       TEXT PRIMARY KEY,
    sha256     TEXT NOT NULL CHECK (length(sha256) = 64),
    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;
