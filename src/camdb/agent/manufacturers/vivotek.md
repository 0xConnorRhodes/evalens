---
domains: [vivotek.com, download.vivotek.com]
datasheet_url_templates:
  - "https://download.vivotek.com/downloadfile/downloads/datasheets/{model_slug}datasheet_en.pdf"
search_hints:
  - "Vivotek MODEL datasheet pdf"
  - "VIVOTEK MODEL specifications resolution megapixel"
  - "MODEL network camera datasheet site:vivotek.com"
---

# Vivotek

## Sources

Try the direct datasheet URL first (it is in this file's templates): `download.vivotek.com/downloadfile/downloads/datasheets/<model-lowercase>datasheet_en.pdf` with NO separator before "datasheet" (FD9365-HTV becomes fd9365-htvdatasheet_en.pdf). Product pages follow `vivotek.com/products/network-cameras/<category>/<model-lowercase>` (dome, panoramic, ptz, bullet, specialty). For discontinued models the download URL often still works when the product page 404s, and regional mirrors (vivotek.com.my, vivotek.vn) keep older pages. Third-party PDFs: a1securitycameras.com, B&H, surveillance-video.com.

## Model naming

Prefixes: FD dome or mini dome, IB indoor bullet, EB outdoor bullet, IP PTZ dome, SD speed dome PTZ, MS multisensor, FE fisheye, CC fisheye or mini dome, AE ANPR (varies). The first digit after the prefix is the generation (8 older, 9 newer); the second is a resolution tier hint only. Suffixes: -F1/-F2 fixed lens, -T vari-focal, -H WDR Pro (NOT higher resolution), -HTV/-EHT/-EHL/-EV/-HV/-HP feature bundles, -B black and -W white housings (no spec effect).

## Form factor

FD dome versus mini dome is decided by size: mini domes are typically under 110mm in diameter; check the datasheet dimensions, and default to dome when genuinely unclear. CC defaults to fisheye unless the datasheet explicitly says mini dome (CC8370-HV is an anti-ligature fisheye; CC8371/CC9380/CC9381 are fisheye). MS models: count the CMOS sensors in the specs for the N lens value.

## Resolution

Per sensor on multisensor models. Family traps: the FD9365 family is 5MP but FD9365-EHTV-v2 is 2MP; verify every v2/v3 variant independently. The FD9187 series is 5MP, not 8MP (8MP domes are FD939x); FD9187-HTV-A and FD9187-HV exist and are 5MP mini domes. FD9182-H is a recessed dome, not a mini dome. MS9390-HV is a dual-sensor (2 lens) model despite the 9-series name. FE9382-EHV-v2 is 6MP (2048x2048). FD8182 lens variants (-F1, -F2, -T) share one 5MP sensor; the FD8382 line is all 5MP outdoor. FE818V in a stored model is almost certainly a typo for FE8181V (5MP fisheye).

## Environment

By prefix: IB indoor, EB outdoor (the E is reliable), SD typically outdoor; FD, IP, MS, FE and CC vary, so read the IP rating.

## Known traps

- The -H suffix misleads: on models like FD9380-H it marks WDR Pro, not a resolution step.
- Older budget lines (FD816B/FD816BA) break the numbering conventions; verify everything from the datasheet.
