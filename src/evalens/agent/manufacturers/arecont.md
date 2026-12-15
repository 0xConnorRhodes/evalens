---
domains: [arecontvision.com, sales.arecontvision.com]
datasheet_url_templates: []
search_hints:
  - "Arecont MODEL datasheet pdf"
  - "MODEL specifications site:arecontvision.com"
  - "Arecont MODEL site:a1securitycameras.com OR site:surveillance-video.com"
---

# Arecont Vision

## Sources

Official datasheets live under `sales.arecontvision.com/marketing/contents/<filename>.pdf`; some of those URLs 404, in which case use the Wayback Machine (the CDX API finds snapshots) or a distributor copy. Distributors that host real Arecont PDFs: a1securitycameras.com, Anixter, surveillance-video.com, sdilink.com, securityinformed.com, worldeyecam.com. A stored datasheet value that points at an HTML product page instead of a PDF is wrong; replace it with the PDF.

## Model naming

Models look like `AV` + total megapixels + subseries code + family code + suffixes, for example AV8185DN, AV20185DN, AV32576RSIR. The megapixel digits are the TOTAL across all sensors. Subseries codes seen in the wild: 17 Omni, 18 180-degree, 36/37 ConteraIP Omni (RS), 47 Omni LX, 57 Omni RS, 58 G5, 97 Omni SX, 5/6 single-sensor codes. Family codes: 28 MegaView, 13/51 MegaDome, 46 MicroDome Duo. Suffixes: DN day/night, -08/-28 lens options, -NL no lens, PM pendant mount, RS remote focus, IR infrared. Some database rows carry the bare prefix form (AV + digits) or a parenthesis variant like AV20185(DN); the canonical form drops the parentheses, and the parenthesised form belongs in aliases.

## Form factor

By family name: SurroundVideo and Omni models are N lens multisensor (count the sensors); MegaDome is dome; MicroDome is mini; MicroDome Duo is 2 lens multisensor; MegaView and MegaVideo are bullet. The form factor can usually be read straight from the model once the family code is decoded, but confirm against the datasheet for multisensor counts.

## Resolution

Resolution is per sensor. Multisensor datasheets often headline the total ("20MP = 5MP x 4") and print A&E-style language; divide by the sensor count. When the model name's megapixel digits and the datasheet table disagree, the datasheet table wins. Watch for binning modes that change the effective resolution; report the standard mode.

## Environment

By family: SurroundVideo, MegaDome and MegaView are outdoor; MicroDome and MicroDome Duo are indoor; MegaDome varies, check the IP rating on the datasheet.

## Known traps

- Discontinued models: some datasheets survive only at third parties or in the Wayback Machine.
- MicroDome Duo is 2 sensors; its headline megapixels are the total for both.
- Roughly four fifths of the lineup is multisensor; do not assume a single sensor from an unfamiliar model.
