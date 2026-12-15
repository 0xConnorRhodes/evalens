---
domains: [i-pro.com, panasonic.com, panasonic.net]
datasheet_url_templates: []
search_hints:
  - "i-PRO MODEL datasheet"
  - "Panasonic MODEL specifications resolution megapixel"
  - "MODEL network camera site:i-pro.com"
---

# Panasonic / i-PRO

## Sources

Panasonic's security division became i-PRO Co., Ltd. in 2019; product pages live on i-pro.com, not panasonic.com, and the database manufacturer stays Panasonic whatever the branding. The product page `i-pro.com/products_and_solutions/en/surveillance/products/<model-lowercase>` is the preferred source; its Specifications tab carries the specs. North American models append `n` in the URL: try `<model-lowercase>n` first, then the bare form (WV-X6531 becomes wv-x6531n, then wv-x6531; a model already ending in a suffix like WV-S2536LNA tries wv-s2536lna then wv-s2536ln). Datasheet PDFs sit under `i-pro.com/content/panasonic/i-pro/products_and_solutions/en/surveillance/products/downloads/`. Discontinued pages often still work, marked DISCONTINUED PRODUCT with a successor line; if one is gone, try Panasonic Newsroom press releases, the Wayback Machine on the dead panasonic.net/cns/securitycamera/ structure, then manualzz or AxxonSoft. Avoid CDW, B&H and other resellers: they aggregate software-enhanced resolutions without marking them.

## Model naming

Prefixes: WV-X6 and WV-S6 PTZ, WV-X4/WV-S2/WV-S1/WV-U2 dome, WV-U3 compact mini dome, WV-S45 fisheye outdoor, WV-S41 fisheye indoor, WV-S85/WV-X85 four-lens multisensor, WV-S3 dome. WV-Q models are mounting accessories, not cameras. Suffixes: N North American (same specs as the base model), L outdoor/IR, LA outdoor variant, A indoor on newer lines, H China market, DN day/night, W white.

## Resolution

Read the Specifications tab's Network section Resolution row. Two traps: resolutions marked with an asterisk are super resolution (software upscaling) and are NOT native; use the highest non-asterisk value (WV-X6531N: native 2MP 1920x1080; the 2048x1536* mode does not count). And the Camera section's "effective pixels" is total sensor area, not output resolution; use the Network streaming resolutions or the product subtitle. When both 16:9 and 4:3 modes are listed, 16:9 is typically the native one. The product title's MP rating is the native figure and a good cross-check.

## Form factor

The product page's category breadcrumb is the most reliable source (PTZ cameras, Dome cameras, 360-degree Fisheye cameras, Multi-sensor Cameras, Compact dome cameras), backed by the subtitle under the model name. The WV-SFV trap: SFV models can be dome or fisheye; WV-SFV631L is a dome. Always check the category rather than the prefix.

## Environment

The subtitle's Indoor/Outdoor wording is definitive; suffix L/LA means outdoor, A on newer lines means indoor, otherwise read the IP rating.

## Known traps

- Older models surface better in DuckDuckGo-style results than in Google-style ones; try both phrasings in the search hints.
- The stored model may lack the N suffix the page URL needs, and vice versa; specs are identical either way.
