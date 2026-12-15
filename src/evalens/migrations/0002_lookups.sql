-- Lookup tables: enums that can grow (a new value is a plain INSERT).

CREATE TABLE form_factor (
    name TEXT PRIMARY KEY CHECK (name <> '' AND name = lower(trim(name)))
) STRICT;

INSERT INTO form_factor (name) VALUES
    ('box'), ('bullet'), ('dome'), ('encoder'), ('fisheye'),
    ('mini'), ('multisensor'), ('ptz'), ('turret');

CREATE TABLE onvif_profile (
    code        TEXT PRIMARY KEY CHECK (code <> '' AND code = upper(trim(code))),
    description TEXT NOT NULL
) STRICT;

INSERT INTO onvif_profile (code, description) VALUES
    ('S', 'Streaming'),
    ('G', 'Edge storage and retrieval'),
    ('T', 'Advanced streaming (H.265, metadata)'),
    ('M', 'Metadata and events for analytics'),
    ('A', 'Access control configuration'),
    ('C', 'Access control (door control)'),
    ('D', 'Access control peripherals'),
    ('Q', 'Quick install (deprecated)');

-- Mirrors the Python field registry (evalens.services.fields). The
-- consistency test asserts registry = spec_field = camera columns and
-- field satellites.
CREATE TABLE spec_field (
    name TEXT PRIMARY KEY CHECK (name <> '')
) STRICT;

INSERT INTO spec_field (name) VALUES
    ('datasheet'),
    ('resolution_mp'),
    ('form_factor'),
    ('channel_count'),
    ('channel_status'),
    ('environment'),
    ('onvif_status'),
    ('onvif_profiles'),
    ('mounts'),
    ('varifocal'),
    ('rtsp'),
    ('release_date'),
    ('discontinued_date'),
    ('end_of_support_date'),
    ('notes');
