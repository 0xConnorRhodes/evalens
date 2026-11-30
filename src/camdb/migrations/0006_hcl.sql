-- Mirror of Verkada's hardware compatibility list. Never copied onto
-- cameras; sync replaces the mirror wholesale in one transaction.
CREATE TABLE hcl_entry (
    id              INTEGER PRIMARY KEY,
    manufacturer_id INTEGER NOT NULL
        REFERENCES manufacturer (id) ON DELETE CASCADE ON UPDATE CASCADE,
    model           TEXT    NOT NULL CHECK (trim(model) <> ''),
    model_key       TEXT    NOT NULL CHECK (model_key <> ''),
    min_firmware    TEXT,
    notes           TEXT,
    UNIQUE (manufacturer_id, model_key)
) STRICT;

CREATE TABLE hcl_sync (
    id          INTEGER PRIMARY KEY,
    synced_at   TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    source_url  TEXT    NOT NULL,
    entry_count INTEGER NOT NULL CHECK (entry_count >= 0)
) STRICT;

-- HCL status per third-party camera, live: a camera imported after a
-- sync has its status immediately.
CREATE VIEW camera_hcl AS
SELECT
    c.id                                 AS camera_id,
    c.manufacturer_id                    AS manufacturer_id,
    c.model                              AS model,
    c.model_key                          AS model_key,
    CASE WHEN h.id IS NULL THEN 0 ELSE 1 END AS listed,
    h.min_firmware                       AS min_firmware,
    h.notes                              AS notes
FROM camera AS c
JOIN manufacturer AS m ON m.id = c.manufacturer_id AND m.kind = 'third_party'
LEFT JOIN hcl_entry AS h
    ON h.manufacturer_id = c.manufacturer_id AND h.model_key = c.model_key;
