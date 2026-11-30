-- M4: research runs record the Pi debug route and non-login Claude routes
-- (docs/spec/research.md, "Pi runner"), and a camera that failed research
-- twice gets a review home with the agent's failure note (web.md).
CREATE TABLE research_run_new (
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
    auth_route       TEXT    CHECK (
        auth_route IN ('login', 'api_key', 'pi', 'inherit', 'third_party')
    ),
    max_cost_usd     REAL    CHECK (max_cost_usd > 0),
    CHECK ((status = 'running') = (finished_at IS NULL))
) STRICT;

INSERT INTO research_run_new (
    id, status, pid, cancel_requested, started_at, heartbeat_at, finished_at,
    error, model, auth_route, max_cost_usd
)
SELECT
    id, status, pid, cancel_requested, started_at, heartbeat_at, finished_at,
    error, model, auth_route, max_cost_usd
FROM research_run;

DROP TABLE research_run;
ALTER TABLE research_run_new RENAME TO research_run;

CREATE UNIQUE INDEX research_run_one_running ON research_run (status)
    WHERE status = 'running';

-- A camera whose research failed twice: it leaves the queue and appears in
-- review with this note and no field changes.
CREATE TABLE research_failure (
    camera_id INTEGER PRIMARY KEY REFERENCES camera (id) ON DELETE CASCADE,
    note      TEXT    NOT NULL,
    run_id    INTEGER REFERENCES research_run (id),
    failed_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
) STRICT;
