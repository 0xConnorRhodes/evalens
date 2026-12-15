---
domains: [axis.com]
datasheet_url_templates: []
search_hints:
  - "Axis MODEL datasheet pdf"
  - "Axis MODEL site:axis.com"
  - "Axis MODEL form factor camera type"
  - "Axis MODEL datasheet site:use-ip.co.uk"
---

# Axis Communications

## Sources

The PDF datasheet is the preferred source for everything, and it lists ONVIF profiles more completely than the web page. Datasheet URLs look like `axis.com/dam/public/<hash>/datasheet-axis-<model>-en-US-<id>.pdf`; neither the hash nor the id can be derived from the model. To find one: fetch the product support page `axis.com/products/axis-<model-lowercase-hyphenated>/support` as raw HTML and look for `dam/public` links (the rendered text strips the URLs, and the pages are JavaScript-heavy). Never record a support page URL (with or without #technical-specifications) as the datasheet; the datasheet value must be the PDF. Axis removes download links for discontinued products (the support page shows end-of-support notices); fall back to use-ip.co.uk, manualslib.com, media.howard.com, pim.galco.com, or barcodesinc.com. Some genuine datasheet URLs contain an en-dash in the model portion; use the URL exactly as found. Series pages list current models only.

## Model naming

Database models omit the AXIS prefix. Suffixes: -L IR, -LE IR outdoor, -LV light variant, -V vandal, -VE vandal outdoor, -PLVE panoramic vandal outdoor, -PLE panoramic outdoor, -M modular (separate sensor unit), -P pendant variant, -W wireless. Some stored models have prefix errors: intercoms recorded without the A (8105-E is A8105-E), 18016-LVE is really I8016-LVE, and P3715-PLE almost certainly does not exist (the real model is P3715-PLVE). M3006 is stored without -V but its support page is axis-m3006-v; M3007's support page uses the -P form, axis-m3007-p. Lens-variant rows (for example a 1.8MM suffix) share the base model's datasheet and resolution.

## Form factor

By pattern: M30xx mini, M3xxx (other) dome, M11xx box, M20xx bullet, M42xx dome (NOT multisensor), P32xx-V and other P3xxx dome, P14xx/P15xx bullet, Q17xx/Q18xx bullet, P91xx corner dome, Q92xx corner dome, M55xx/P56xx/Q60xx/Q61xx/Q8xxx/V59xx ptz, P47xx 2 lens multisensor. Multisensor families whose count varies by model and must be verified every time: P37xx (2-4), P38xx (3-4: P3818-PVE has 3, P3807-PVE and P3827-PVE have 4), Q41xx (3-4), Q87xx (4), M431x (2-3, with one fisheye exception below). Fisheye single-sensor: M3007, M307x, M3047-P, M3057-PLVE, M3058-PLVE, M4327-P, M430x-PLE. Intercoms: A8xxx-E, A8004-VE, A9188, I8xxx-E. Bare numeric models (212, 215, 233D) are pre-2008 PTZ cameras.

## Resolution

Check in this order: the datasheet Camera section Resolution row (use the max), the Image sensor row, the product title's MP rating, then prose for pre-2015 PTZ models (HDTV 1080p means 2MP; 4CIF/D1 is about 0.4MP; old VGA models are 0.3MP). Per sensor for multisensor: Q3819-PVE is 4 sensors at 3.5MP (14MP total), P3717-PLE is 4x2MP, P3719-PLE is 4x4MP. Retailer snippets (B&H, Sektor NZ, A1 Security) are acceptable corroboration for form factor when no datasheet can be found.

## Environment

Suffixes -LE, -VE, -PLVE, -PLE mean outdoor; -V alone means vandal but indoor unless the datasheet says otherwise; -LV and -L vary. Do not rely on suffixes alone: many unsuffixed models carry IP66/IP67. The support page Protection row settles it.

## ONVIF

Read profiles from the datasheet's System Integration / Interfaces section. Most models support at least Profile S; newer ones add G and T. If the datasheet says ONVIF without naming profiles, record supported with profiles unspecified rather than guessing. The compatibility chart at axis.com/support/compatibility-chart is the fallback.

## Known traps

- Q3517 is a fixed dome, not a PTZ, despite the Q35xx family.
- M4318-PLVE is a single-sensor 12MP fisheye, not a multisensor, despite the M431x pattern; M4308-PLE is an 8MP fisheye, not related to the M431x line.
- M3006 is a 3MP mini dome, not panoramic; M3007 is the fisheye.
- M5014 is a small PTZ dome (720p), not a sensor module.
- Q6010-E is a 5MP PTZ dome.
- Thermal (T-series) and radar-video models: report the visible camera sensor's resolution; radar modules are not sensors for this purpose.
- A model with no results anywhere on axis.com or resellers likely does not exist; finish as failed with that note rather than guessing.
