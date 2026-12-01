-- M5: the Verkada catalog function (docs/spec/research.md) records each
-- sync of Verkada's published lineup, the same way hcl_sync records HCL
-- syncs, so a price change's page evidence can be traced to a run.
CREATE TABLE verkada_sync (
    id            INTEGER PRIMARY KEY,
    synced_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    source_url    TEXT NOT NULL,
    lineup        INTEGER NOT NULL CHECK (lineup >= 0),
    created_count INTEGER NOT NULL CHECK (created_count >= 0),
    priced_count  INTEGER NOT NULL CHECK (priced_count >= 0)
) STRICT;
