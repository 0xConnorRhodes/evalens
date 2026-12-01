---
domains: [sony.com, pro.sony, sony-asia.com]
datasheet_url_templates: []
search_hints:
  - "Sony MODEL datasheet pdf"
  - "Sony MODEL network camera brochure"
  - "Sony MODEL specifications resolution"
---

# Sony

## Sources

Sony datasheets are brochures: one PDF covers two to four models in a column table. PDF URLs are opaque (`pro.sony/s3/cms-static-content/uploadfile/<NN>/<timestamp>.pdf`) and must be found by search. Support pages follow `sony.com/electronics/support/network-cameras-<series>/<model>/specifications` (series slugs like snc-ds-series, snc-vb-series), with a sony-asia.com mirror. B&H and a1securitycameras.com host many Sony spec PDFs. Models are stored uppercase with a lowercase manufacturer name.

## Model naming

Prefixes: SNC-DM mini dome (1.3MP CCD era), SNC-DS mini dome (0.4MP), SNC-EM mini dome, SNC-EV vandal dome (1.3/2/3MP), SNC-VB dome-style housing (0.4-2MP), SNC-VM vandal dome (2/5MP), SNC-WM weatherproof dome, SNC-XM compact mini dome (2MP), SNC-CX 4K dome, SNC-RH/RZ/EP/ZB PTZ, SNC-PB panoramic (verify: some are single-sensor fisheye, others multisensor).

## Resolution

Use the maximum JPEG image size: the specifications table's "Image size (H x V)" row under the JPEG heading, for the target model's own column. Never use the effective pixel count; Sony lists both and they differ (659x494 effective versus 768x576 image size). Older SNC-DS models stream lower resolutions in MPEG-4 than in JPEG; the JPEG maximum is still the answer.

## Form factor

From the prefix table above. The SNC-VB nuance: technically box cameras usually installed in dome enclosures; record dome unless the specific unit is a bare box. SNC-PB always needs its sensor count and type verified from the datasheet.

## Environment

SNC-WM is outdoor by design; SNC-VM is typically outdoor; most other lines vary, so read the datasheet's IP rating.

## ONVIF

From the datasheet's Interface section, the support page, or onvif.org's conformant products list. Many SNC-DM/SNC-DS era cameras predate ONVIF entirely; newer EM/VB/VM models typically list at least Profile S. When ONVIF is claimed without named profiles, record unspecified rather than guessing.

## Known traps

- Multi-model brochures: match the column header to the exact model before reading any value.
- Most of the SNC-DM/DS lines are discontinued; expect third-party sources.
