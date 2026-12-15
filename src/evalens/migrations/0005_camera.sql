-- Dates are ISO text, YYYY-MM-DD or YYYY-MM. A YYYY-MM value means
-- "sometime in this month" (datasheets often give only a month); plain
-- text sort orders both shapes correctly.

CREATE TABLE camera (
    id                  INTEGER PRIMARY KEY,
    manufacturer_id     INTEGER NOT NULL
        REFERENCES manufacturer (id) ON UPDATE CASCADE,
    model               TEXT    NOT NULL CHECK (trim(model) <> ''),
    model_key           TEXT    NOT NULL CHECK (model_key <> ''),
    status              TEXT    NOT NULL DEFAULT 'new'
        CHECK (status IN ('new', 'research', 'review', 'audited')),
    datasheet_id        INTEGER REFERENCES datasheet (id),
    resolution_mp       REAL    CHECK (resolution_mp > 0),
    form_factor         TEXT    REFERENCES form_factor (name) ON UPDATE CASCADE,
    channel_count       INTEGER CHECK (channel_count >= 1),
    channel_status      TEXT    CHECK (channel_status IN ('inferred', 'verified')),
    environment         TEXT    CHECK (environment IN ('indoor', 'outdoor', 'both')),
    onvif_status        TEXT    CHECK (onvif_status IN ('supported', 'unsupported', 'unspecified')),
    varifocal           INTEGER CHECK (varifocal IN (0, 1)),
    rtsp                INTEGER CHECK (rtsp IN (0, 1)),
    release_date        TEXT    CHECK (
        (length(release_date) = 10
         AND release_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
         AND date(release_date) IS release_date)
        OR (length(release_date) = 7
         AND release_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'
         AND date(release_date || '-01') IS release_date || '-01')
    ),
    discontinued_date   TEXT    CHECK (
        (length(discontinued_date) = 10
         AND discontinued_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
         AND date(discontinued_date) IS discontinued_date)
        OR (length(discontinued_date) = 7
         AND discontinued_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'
         AND date(discontinued_date || '-01') IS discontinued_date || '-01')
    ),
    end_of_support_date TEXT    CHECK (
        (length(end_of_support_date) = 10
         AND end_of_support_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
         AND date(end_of_support_date) IS end_of_support_date)
        OR (length(end_of_support_date) = 7
         AND end_of_support_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]'
         AND date(end_of_support_date || '-01') IS end_of_support_date || '-01')
    ),
    notes               TEXT,
    created_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at          TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (manufacturer_id, model_key),
    -- Target for camera_alias's composite foreign key.
    UNIQUE (id, manufacturer_id),
    -- Channel count and its status are set together or not at all.
    CHECK ((channel_count IS NULL) = (channel_status IS NULL))
) STRICT;

CREATE INDEX camera_datasheet ON camera (datasheet_id);
CREATE INDEX camera_form_factor ON camera (form_factor);

-- Alternate model spellings. The composite FK means an alias can never
-- disagree with its camera about the manufacturer, and follows the
-- camera when a manufacturer merge moves it.
CREATE TABLE camera_alias (
    id              INTEGER PRIMARY KEY,
    camera_id       INTEGER NOT NULL,
    manufacturer_id INTEGER NOT NULL,
    alias           TEXT    NOT NULL CHECK (trim(alias) <> ''),
    alias_key       TEXT    NOT NULL CHECK (alias_key <> ''),
    UNIQUE (manufacturer_id, alias_key),
    FOREIGN KEY (camera_id, manufacturer_id)
        REFERENCES camera (id, manufacturer_id) ON DELETE CASCADE ON UPDATE CASCADE
) STRICT;

CREATE INDEX camera_alias_camera ON camera_alias (camera_id, manufacturer_id);

CREATE TABLE camera_onvif_profile (
    camera_id INTEGER NOT NULL REFERENCES camera (id) ON DELETE CASCADE,
    profile   TEXT    NOT NULL REFERENCES onvif_profile (code) ON UPDATE CASCADE,
    PRIMARY KEY (camera_id, profile)
) STRICT;

CREATE TABLE camera_mount (
    camera_id INTEGER NOT NULL REFERENCES camera (id) ON DELETE CASCADE,
    mount     TEXT    NOT NULL CHECK (trim(mount) <> ''),
    PRIMARY KEY (camera_id, mount)
) STRICT;

-- Ordinary queries read cameras through this view and never re-derive
-- the manufacturer name or kind.
CREATE VIEW camera_v AS
SELECT c.*, m.name AS manufacturer_name, m.kind AS kind
FROM camera AS c
JOIN manufacturer AS m ON m.id = c.manufacturer_id;
