CREATE TABLE datasheet (
    id                INTEGER PRIMARY KEY,
    -- UNIQUE when present (a URL is downloaded once); NULL for a manual upload.
    url               TEXT UNIQUE CHECK (url IS NULL OR url <> ''),
    local_path        TEXT,
    sha256            TEXT CHECK (
        sha256 IS NULL
        OR (length(sha256) = 64 AND NOT sha256 GLOB '*[^0-9a-f]*')
    ),
    downloaded_at     TEXT,
    fetched_at        TEXT,
    fetched_via       TEXT NOT NULL CHECK (fetched_via IN ('direct', 'wayback', 'manual')),
    page_count        INTEGER CHECK (page_count IS NULL OR page_count >= 0),
    bytes             INTEGER CHECK (bytes IS NULL OR bytes >= 0),
    original_filename TEXT,
    CHECK (url IS NOT NULL OR sha256 IS NOT NULL),
    -- A fetched datasheet always has the URL it was fetched from.
    CHECK (fetched_via = 'manual' OR url IS NOT NULL)
) STRICT;

-- Extracted text of every page, filled once at download time.
CREATE TABLE datasheet_page (
    datasheet_id INTEGER NOT NULL REFERENCES datasheet (id) ON DELETE CASCADE,
    page         INTEGER NOT NULL CHECK (page >= 1),
    text         TEXT    NOT NULL,
    PRIMARY KEY (datasheet_id, page)
) STRICT;
