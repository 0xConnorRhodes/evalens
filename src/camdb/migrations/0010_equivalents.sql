-- Equivalents matching (docs/spec/cli.md, report equivalents) needs two
-- facts about Verkada cameras: whether a model is in Verkada's current
-- lineup, and whether it is never offered as an equivalent.
ALTER TABLE camera ADD COLUMN latest INTEGER CHECK (latest IN (0, 1));
ALTER TABLE camera ADD COLUMN no_equivalent INTEGER CHECK (no_equivalent IN (0, 1));

INSERT INTO spec_field (name) VALUES ('latest'), ('no_equivalent');

-- Housings that are not cameras in the narrow sense but appear in camera
-- inventories (and in Verkada's lineup): intercoms, split sensors, remote
-- cameras, and peripherals reports exclude or report as unmatched.
INSERT INTO form_factor (name) VALUES
    ('intercom'), ('mullion intercom'), ('split'), ('remote'),
    ('speaker'), ('radar'), ('audio'), ('reader');

-- HCL status also matches a camera's alternate model spellings. One row per
-- camera: the entry matching the model itself wins over one matching an alias.
DROP VIEW camera_hcl;

CREATE VIEW camera_hcl AS
WITH matched AS (
    SELECT
        c.id              AS camera_id,
        c.manufacturer_id AS manufacturer_id,
        c.model           AS model,
        c.model_key       AS model_key,
        coalesce(
            (SELECT e.id FROM hcl_entry AS e
             WHERE e.manufacturer_id = c.manufacturer_id AND e.model_key = c.model_key),
            (SELECT min(e.id) FROM hcl_entry AS e
             JOIN camera_alias AS a ON a.alias_key = e.model_key
             WHERE a.camera_id = c.id AND e.manufacturer_id = c.manufacturer_id)
        )                 AS hcl_id
    FROM camera AS c
    JOIN manufacturer AS m ON m.id = c.manufacturer_id AND m.kind = 'third_party'
)
SELECT
    x.camera_id                          AS camera_id,
    x.manufacturer_id                    AS manufacturer_id,
    x.model                              AS model,
    x.model_key                          AS model_key,
    CASE WHEN h.id IS NULL THEN 0 ELSE 1 END AS listed,
    h.min_firmware                       AS min_firmware,
    h.notes                              AS notes,
    h.model                              AS hcl_model
FROM matched AS x
LEFT JOIN hcl_entry AS h ON h.id = x.hcl_id;
