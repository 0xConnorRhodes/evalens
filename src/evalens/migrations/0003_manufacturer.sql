CREATE TABLE manufacturer (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    kind TEXT NOT NULL CHECK (kind IN ('third_party', 'verkada'))
) STRICT;

-- Every resolvable spelling, the canonical name included, keyed by
-- evalens.db.keys.manufacturer_key, so resolving a name is one probe.
CREATE TABLE manufacturer_alias (
    alias_key       TEXT    PRIMARY KEY CHECK (alias_key <> ''),
    manufacturer_id INTEGER NOT NULL
        REFERENCES manufacturer (id) ON DELETE CASCADE ON UPDATE CASCADE
) STRICT;

CREATE INDEX manufacturer_alias_manufacturer ON manufacturer_alias (manufacturer_id);
