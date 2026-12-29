-- The verification pass now distinguishes 'unverifiable' (no cited
-- source could be searched at all: every fetch failed, or there is no
-- excerpt or no citation) from 'unverified' (a document was fetched and
-- searched and the excerpt is not in it). SQLite cannot alter a CHECK
-- constraint, so answer_field is rebuilt with the wider check.
CREATE TABLE answer_field_v15 (
    run_id                INTEGER NOT NULL REFERENCES research_run (id) ON DELETE CASCADE,
    camera_id             INTEGER NOT NULL REFERENCES camera (id) ON DELETE CASCADE,
    field                 TEXT    NOT NULL REFERENCES spec_field (name),
    value                 TEXT    NOT NULL CHECK (json_valid(value)),
    valid                 INTEGER NOT NULL CHECK (valid IN (0, 1)),
    provenance            TEXT    NOT NULL CHECK (json_valid(provenance)),
    verification          TEXT    NOT NULL DEFAULT 'pending'
        CHECK (verification IN ('pending', 'verified', 'unverified', 'unverifiable')),
    verified_datasheet_id INTEGER REFERENCES datasheet (id),
    verified_url          TEXT,
    verified_page         INTEGER CHECK (verified_page >= 1),
    verified_excerpt      TEXT,
    verification_note     TEXT,
    verified_at           TEXT,
    PRIMARY KEY (run_id, camera_id, field),
    CHECK ((verification = 'verified') = (verified_page IS NOT NULL))
) STRICT;

INSERT INTO answer_field_v15 SELECT * FROM answer_field;
DROP TABLE answer_field;
ALTER TABLE answer_field_v15 RENAME TO answer_field;
CREATE INDEX answer_field_camera ON answer_field (camera_id);
