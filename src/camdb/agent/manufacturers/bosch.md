---
domains: [boschsecurity.com, boschbuildingtechnologies.com]
datasheet_url_templates: []
search_hints:
  - "Bosch MODEL datasheet pdf"
  - "Bosch MODEL specifications resolution megapixel"
  - "Bosch MODEL network camera datasheet site:boschsecurity.com"
---

# Bosch

## Sources

Datasheets live on two CDNs: the current Azure CDN host `resources-boschsecurity-cdn-avhrfearhpgyhucd.a02.azurefd.net` (filenames include the part number, and IR/non-IR pairs share one file with parentheses in the name), and the older `assets.catalog.boschbuildingtechnologies.com`, whose URLs may 404; search for the current URL instead. Structured third-party specs: Icecat, manuals.ca, manua.ls; hosted PDFs at use-ip.co.uk, B&H, A1 Security, worldeyecam.com.

## Model naming

Part numbers look like XXX-XXXXX-XX (NDN-50051-A3); the digits encode the family. Prefixes: NDN dome (outdoor, no IR), NDI dome with IR, NDS indoor dome, NBN bullet, NBI bullet with IR, NDP PTZ dome, NWP PTZ, NIN indoor fisheye, NON outdoor fisheye, NDM multisensor dome. Product lines: FLEXIDOME dome, DINION bullet/box, MIC rugged PTZ, AUTODOME PTZ, PANORAMIC fisheye/multisensor. Product names read line + type + location + series + variant, for example FLEXIDOME IP outdoor 5000 MP.

## Resolution

The variant trap dominates Bosch research: one base name can cover an HD variant (1080p, 2MP, part numbers like NDN-5000x) and an MP variant (5MP, 5005x). "5000 HD" is 1080p; "5000 MP" and "5000i" are 5MP; a bare "5000" is ambiguous. Disambiguate in order: a datasheet already recorded for the camera points at one variant; an exact-name search usually surfaces the variant's own page; the name's HD/MP suffix. If the evidence genuinely cannot separate the variants, finish partial and say so; do not pick one silently.

## Form factor

From the prefix (above) and the product line. IR and non-IR siblings (NDI-/NDN-) share one datasheet and one sensor; research either and reuse it.

## Environment

Often stated in the product name itself (FLEXIDOME IP outdoor 5000). By prefix: NDN, NDI, NBN, NBI, NON outdoor; NDS, NIN indoor; NDP usually outdoor. Verify against the datasheet IP rating when the name is silent.

## Known traps

- The i generation (5000i) is newer hardware, frequently the same resolution as the 5000 it replaces; do not treat it as a different resolution tier.
- Old CDN URLs 404; the same datasheet usually exists on the Azure CDN under a similar filename.
