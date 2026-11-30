-- Audit log of every field write. old_value / new_value are JSON text
-- (heterogeneous, never queried by value). reviewed_at NULL = pending.
CREATE TABLE field_change (
    id             INTEGER PRIMARY KEY,
    camera_id      INTEGER NOT NULL REFERENCES camera (id) ON DELETE CASCADE,
    field          TEXT    NOT NULL REFERENCES spec_field (name),
    old_value      TEXT    NOT NULL CHECK (json_valid(old_value)),
    new_value      TEXT    NOT NULL CHECK (json_valid(new_value)),
    actor          TEXT    NOT NULL CHECK (actor IN ('human', 'agent', 'import')),
    run_id         INTEGER REFERENCES research_run (id),
    changed_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    reviewed_at    TEXT,
    source_page    INTEGER CHECK (source_page >= 1),
    source_quote   TEXT,
    quote_verified INTEGER CHECK (quote_verified IN (0, 1)),
    -- Human edits are reviewed by definition.
    CHECK (actor <> 'human' OR reviewed_at IS NOT NULL),
    -- Hard rule 1: an agent may never set channel_status to verified.
    CHECK (NOT (
        actor = 'agent'
        AND field = 'channel_status'
        AND json_type(new_value) = 'text'
        AND lower(json_extract(new_value, '$')) = 'verified'
    ))
) STRICT;

CREATE INDEX field_change_camera ON field_change (camera_id, changed_at);
CREATE INDEX field_change_run ON field_change (run_id);
CREATE INDEX field_change_pending ON field_change (camera_id) WHERE reviewed_at IS NULL;

-- Hard rule 2: an agent may not write any field for a camera with no
-- datasheet recorded (the datasheet write itself excepted). The service
-- writes the camera row before its field_change rows, so a datasheet set
-- in the same call is already visible here.
CREATE TRIGGER field_change_agent_needs_datasheet
BEFORE INSERT ON field_change
WHEN NEW.actor = 'agent'
    AND NEW.field <> 'datasheet'
    AND (SELECT datasheet_id FROM camera WHERE id = NEW.camera_id) IS NULL
BEGIN
    SELECT RAISE(ABORT, 'agent may not write a field for a camera with no datasheet recorded');
END;
