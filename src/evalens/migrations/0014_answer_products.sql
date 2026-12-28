-- Answer-product research runs: an outside research product (Parallel
-- Task, Exa Agent) answers the camera's fields directly, instead of the
-- evalens agent loop. answer_product marks such a run so grading keeps
-- it apart from agent runs; it is NULL on agent runs.
ALTER TABLE research_run ADD COLUMN answer_product TEXT
    CHECK (answer_product IS NULL OR answer_product IN ('parallel-task', 'exa-agent'));

-- One provider run per camera: the request sent, the raw final response,
-- and what it cost. cost_source says whether the cost came from the API
-- response ('api') or the vendor price table ('price_table').
CREATE TABLE answer_response (
    run_id          INTEGER NOT NULL REFERENCES research_run (id) ON DELETE CASCADE,
    camera_id       INTEGER NOT NULL REFERENCES camera (id) ON DELETE CASCADE,
    product         TEXT    NOT NULL CHECK (product IN ('parallel-task', 'exa-agent')),
    provider_run_id TEXT,
    status          TEXT    NOT NULL,
    request         TEXT    NOT NULL CHECK (json_valid(request)),
    response        TEXT    CHECK (response IS NULL OR json_valid(response)),
    cost_usd        REAL    CHECK (cost_usd >= 0),
    cost_source     TEXT    CHECK (cost_source IN ('api', 'price_table')),
    latency_s       REAL    CHECK (latency_s >= 0),
    error           TEXT,
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (run_id, camera_id)
) STRICT;

-- Every value an answer product returned, kept whether or not it checks
-- out. provenance is JSON: the product's quote, its citations (url,
-- title, excerpts), reasoning and confidence where the product gives
-- them. verification starts 'pending'; the verification pass sets
-- 'verified' (an excerpt was found on verified_page of the cited
-- datasheet) or 'unverified' (with a note saying why).
CREATE TABLE answer_field (
    run_id                INTEGER NOT NULL REFERENCES research_run (id) ON DELETE CASCADE,
    camera_id             INTEGER NOT NULL REFERENCES camera (id) ON DELETE CASCADE,
    field                 TEXT    NOT NULL REFERENCES spec_field (name),
    value                 TEXT    NOT NULL CHECK (json_valid(value)),
    valid                 INTEGER NOT NULL CHECK (valid IN (0, 1)),
    provenance            TEXT    NOT NULL CHECK (json_valid(provenance)),
    verification          TEXT    NOT NULL DEFAULT 'pending'
        CHECK (verification IN ('pending', 'verified', 'unverified')),
    verified_datasheet_id INTEGER REFERENCES datasheet (id),
    verified_url          TEXT,
    verified_page         INTEGER CHECK (verified_page >= 1),
    verified_excerpt      TEXT,
    verification_note     TEXT,
    verified_at           TEXT,
    PRIMARY KEY (run_id, camera_id, field),
    CHECK ((verification = 'verified') = (verified_page IS NOT NULL))
) STRICT;

CREATE INDEX answer_field_camera ON answer_field (camera_id);
