-- Manufacturer's published list price in USD. NULL when no published
-- price is known; a price is never estimated or inferred.
ALTER TABLE camera ADD COLUMN msrp_usd REAL CHECK (msrp_usd > 0);

INSERT INTO spec_field (name) VALUES ('msrp_usd');
