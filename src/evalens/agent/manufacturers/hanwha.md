---
domains: [hanwhavision.com, hanwhavisionamerica.com, hanwhavisionsupport.com]
datasheet_url_templates: []
search_hints:
  - "Hanwha Wisenet MODEL datasheet pdf"
  - "Hanwha MODEL specifications resolution"
  - "MODEL network camera datasheet site:hanwhavision.com"
---

# Hanwha Vision (Wisenet, formerly Samsung Techwin)

## Sources

The product page is the preferred source and is more current than the PDF: global `hanwhavision.com/en/products/camera/network/<category>/<model-lowercase>/` with the category from the shape (dome, fisheye, bullet, ptz, multi-sensor, box), or the US site `hanwhavisionamerica.com/product/<model-lowercase>/`. The support center mirrors models at `hanwhavisionsupport.com/products/<model-lowercase>`. PDF datasheets also circulate via EOS Australia (`eos.com.au/pub/media/doc/wisenet/DataSheet_<MODEL>_<date>.pdf`), B&H, and ManualsLib. The datasheet field still needs a PDF: use the product page as evidence for finding the PDF, and record the PDF.

## Model naming

Structure: series letter, type letter, shape letter, optional grade, resolution digits, lens digits, version, feature suffixes. Example XND-8081RV: X series, N network, D dome, 8 resolution digit, R IR, V vandal. Series: X top, P premium, Q quality, L lite, T specialty, A entry (US), S legacy Samsung, H analog. Shape letters: D dome, V vandal dome (still dome), O bullet, F fisheye, M multisensor, P PTZ, B box, E FlatEye (a flush dome), U positioning (PTZ), Z zoom box. Grades: A AI, C core AI, L lite, E entry, V value. Suffixes: R IR, V vandal, RV both, W wiper or white, E explosion-proof, T thermal, KAP TAA compliance only. Legacy Samsung S models use the same shape convention (SND dome, SNO bullet, SNB box, SNP PTZ, SNV vandal dome, SNF fisheye). Stored models may drop the dash, and some rows duplicate a model with a "Vision " prefix; those are the same camera.

## Resolution

The resolution digit is approximate and, on multisensor models, is the TOTAL across sensors: 5 about 1MP, 6 about 2MP, 7 about 3-4MP, 8 about 5-6MP (both occur; verify), 9 about 8MP+. Two-digit numbers on PNM models are totals too (12, 15, 16, 20, 32, 34). Always verify on the product page: PNM-9020V's "20" is really 4x2MP = 8MP total. Report per sensor. For fisheyes, report the sensor resolution Hanwha lists (XNF-8010RV: 6MP sensor, 2048x2048 output). Modular heads (PNM-9000VQ, PNM-9002VQ) take 2MP or 5MP lens modules; report the base 2MP and put the module options in the finish note. The hybrid PNM-C34404RQPZ is a 4x8MP multisensor plus a secondary 2MP PTZ: form factor 4 lens multisensor, per-sensor 8MP. Stitched panoramic models (PNM-C9022RV) are still multisensor with per-sensor values.

## Form factor

From the shape letter (above). F models are fisheye even though the housing is a dome. E (FlatEye) models are dome. M models: count the sensors for the N lens multisensor value.

## Environment

RV and V suffixes and explosion-proof E mean outdoor; R alone varies. Otherwise read the product page's IP rating (IP66/IP67 means outdoor) or its indoor/outdoor category.

## Known traps

- AI grade (A) and TAA (/KAP) variants share the base model's sensor and specs.
- Thermal T-series models may carry a visible sensor too; report the visible sensor.
- SPE-420 is a video encoder, not a camera; finish with that note and set no camera fields.
