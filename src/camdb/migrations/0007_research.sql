-- Fields queued for research on a camera. note is a human hint shown to
-- the agent on requeue.
CREATE TABLE research_request (
    camera_id    INTEGER NOT NULL REFERENCES camera (id) ON DELETE CASCADE,
    field        TEXT    NOT NULL REFERENCES spec_field (name),
    note         TEXT,
    requested_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (camera_id, field)
) STRICT;

CREATE TABLE research_run (
    id               INTEGER PRIMARY KEY,
    status           TEXT    NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'completed', 'failed', 'cancelled')),
    pid              INTEGER CHECK (pid > 0),
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
    started_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    heartbeat_at     TEXT,
    finished_at      TEXT,
    error            TEXT,
    model            TEXT,
    auth_route       TEXT    CHECK (auth_route IN ('login', 'api_key')),
    max_cost_usd     REAL    CHECK (max_cost_usd > 0),
    -- A run is finished exactly when it is no longer running.
    CHECK ((status = 'running') = (finished_at IS NULL))
) STRICT;

-- At most one running research run.
CREATE UNIQUE INDEX research_run_one_running ON research_run (status)
    WHERE status = 'running';

-- Per-camera progress. The database is the progress channel: CLI and web
-- poll these rows. activity is overwritten on each agent tool call.
CREATE TABLE research_run_item (
    run_id      INTEGER NOT NULL REFERENCES research_run (id) ON DELETE CASCADE,
    camera_id   INTEGER NOT NULL REFERENCES camera (id) ON DELETE CASCADE,
    state       TEXT    NOT NULL DEFAULT 'queued'
        CHECK (state IN ('queued', 'running', 'done', 'failed', 'skipped')),
    message     TEXT,
    activity    TEXT,
    turns       INTEGER CHECK (turns >= 0),
    cost_usd    REAL    CHECK (cost_usd >= 0),
    duration_s  REAL    CHECK (duration_s >= 0),
    started_at  TEXT,
    finished_at TEXT,
    PRIMARY KEY (run_id, camera_id)
) STRICT;

CREATE INDEX research_run_item_camera ON research_run_item (camera_id);
