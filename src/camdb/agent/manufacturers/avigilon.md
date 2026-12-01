---
domains: [avigilon.com, docs.avigilon.com, motorolasolutions.com]
datasheet_url_templates: []
search_hints:
  - "Avigilon MODEL datasheet pdf"
  - "Avigilon SERIES datasheet site:avigilon.com"
  - "Avigilon MODEL specifications megapixel"
---

# Avigilon (Motorola Solutions)

## Sources

Datasheets are per series, not per model, served from a CDN: `d8eqw8u9b6kgn.cloudfront.net/file_library/pdf/<series>/avigilon-<series>-datasheet-en-rev<N>.pdf`. One series datasheet covers many models; find the model's row in its table. Pages under docs.avigilon.com/bundle/ are install guides, not datasheets; do not record them as the datasheet. Third-party copies: B&H Photo, A1 Security Cameras, surveillance-video.com.

## Model naming

Format: resolution prefix, generation, sensor configuration, mount suffix. The prefix is megapixels: for single-sensor cameras it is the sensor resolution (1.3, 2, 3, 5, and 3.0C style decimals); for multisensor cameras it is the TOTAL (9, 12, 16, and the 4K label). Generations: H3, H4, H4A, H5, H5A, H6, H6A, plus H6M (mini dome line), H6SL (slim line), H6X, and H4VI (video intercom). H4A is a distinct generation from H4, not a variant of it. Sensor configurations: 3MH and 4MH are multisensor heads, 4K appears on H4A/H5A lines. Mount suffixes, older style: DC1 in-ceiling, DO1/DO2 outdoor dome, DP1 pendant, BO1/BO2 bullet, BA1 box. Newer style: D1 indoor dome, DC1, DO1, DP1, RO1. A trailing -B is just the black housing. H4A feature codes combine, for example -IR, -25G, -270: a model like 3.0C-H4A-25G-BO1- is a 3MP H4A bullet with a 25G lens option (a trailing dash in a stored model is part of how that row was recorded; the datasheet covers it under the same code without the dash).

## Form factor

From the mount suffix: D/DC/DO/DP codes are dome housings (DP1 adds a pendant mount), BO codes are bullet, BA1 is box, H4VI is intercom, H6M is mini. Multisensor heads (3MH/4MH) are all dome housings; the form factor follows the sensor count (2/3/4 lens multisensor).

## Resolution

Per sensor, always. The big trap: an H4A 4K multisensor is 8MP per sensor, while an H3 4K unit is 4MP per sensor; read the model's own row. Frame-rate tables that vary by sensor count are context, not resolution evidence.

## Environment

The mount suffix decides it: DO1/DO2 and RO1 are outdoor; D1 is indoor (this D1 versus DO1 distinction is the one that matters); DC1 in-ceiling varies, check the datasheet IP rating. Multisensor modules follow the highest environmental standard among their parts.

## Mounts

Record mounts only when the suffix says so: DP1 means pendant, DC1 means recessed. Every other suffix, and bare multisensor modules, get no mounts value.

## ONVIF

Expect Profile S on most lines; H6 series models typically add Profile M. The H5A Fisheye lists S/T/G only in some revisions; read the model's own datasheet row rather than assuming the series norm.

## Known traps

- W-era and C-era models use the same code semantics; the letter marks the sales era, not different hardware rules.
- A series datasheet is shared: reuse the cached series PDF for every model in it instead of fetching per model.
