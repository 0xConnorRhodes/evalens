---
domains: [hikvision.com]
datasheet_url_templates: []
search_hints:
  - "Hikvision MODEL datasheet pdf"
  - "MODEL network camera datasheet site:hikvision.com"
  - "Hikvision MODEL specifications resolution"
---

# Hikvision

## Sources

The product page is the preferred source: `hikvision.com/en/products/IP-Products/Network-Cameras/<series>/<model-lowercase>/`, where the series segment is value-series, Pro-Series-EasyIP-, special-series, or deepinview-series; find the exact path with a `site:hikvision.com MODEL` search when unsure. The page title states the MP rating and often the words Indoor/Outdoor. PDFs hang off the product page's resources (`hikvision.com/content/dam/hikvision/products/.../<model>.pdf`) and are image-heavy. Third-party datasheet hosts: Discomp (`download.discomp.cz/hikvision/datasheets/<MODEL>.pdf`), use-ip.co.uk, A1 Security, B&H, IPCam Shop, SourceSecurity, SecurityInformed, and the India and Malaysia regional sites for discontinued models. The datasheet field needs a PDF; use the product page to find it.

## Model naming

Fixed cameras: DS-2CD + series digit + form code + resolution code + feature/generation letters + suffixes. DS-2CD2132F-I decodes as series 2, form 1, resolution 3, generation/feature letters, -I IR. Form codes differ by series; the form code is the character right after the series digit.

1/2/3 series: 0 bullet, 1 dome, 3 turret, 4 box (cube), 5 mini, 6 vari-focal bullet, 7 vari-focal dome, 8 box, 9 fisheye, D pinhole (box), E recessed dome, F PT dome (ptz), H vari-focal turret.
4/5/7/8 series: 0 box, 1 indoor dome, 2 bullet, 5 outdoor dome, 6/A/B bullet, C box, D outdoor dome.
6 series (special): 3 fisheye, 4 covert box, 8 two-lens people-counting, 9 four-lens PanoVu multisensor (NOT fisheye), A four-lens stitching bullet, D four-lens dome, W fisheye.

Turrets (form 3 or H, and the DS-2CD2Txx sub-series) map to the turret form factor value. PTZ lines use different prefixes: DS-2DF and DS-2DE are PTZ domes, DS-2DY is a positioning system, DS-2DP is PanoVu multisensor, DS-2PT is PanoVu with PTZ. The iDS- prefix marks AI models with the same hardware specs. TVD- models are Interlogix/TruVision OEM units built by Hikvision; research them the same way. DS-2CE models are analog Turbo HD but still have researchable specs. Stored models may miss hyphens (DS6716HWI is DS-6716HWI) or carry a parenthesised (S) suffix for audio/alarm options; lens-variant rows share the base datasheet.

## Resolution

Resolution codes: 0=1MP, 1=1.3MP, 2=2MP, 3=3MP, 4=4MP, 5=5MP, 6=6MP, 8=8MP, C=12MP. A good first pass, but verify: PTZ resolution codes are unreliable (DS-2DE7184-AE's code says 1.3MP; the camera is 2MP), and on 6-series multisensor models the code may be per-sensor or total depending on the model (DS-2CD6986F-H's 8 is the 8MP total of 4x2MP; DS-2CD6D54FWD's 5 is per sensor). Prefer, in order, the product title MP, the key-features line, then the specs table's max resolution.

## Form factor

From the form code tables above; verify PanoVu lens counts (DS-2DP, DS-2PT, DS-2CD69, DS-2CD6A, DS-2CD6D are 4 lens; DS-2CD68 is 2 lens) from the datasheet.

## Environment

The product title's Indoor/Outdoor wording is definitive. Suffix clues: -I5/-I8 extended IR means outdoor; IP67 in the specs means outdoor; -I alone varies.

## Known traps

- The 6-series form code 9 is the classic trap: on PanoVu models it is multisensor, not fisheye (DS-2CD6986F-H).
- Generation codes G0/G1/G2 (G2 often AcuSense) do not change the sensor.
- DS-67xx models are video encoders, not cameras; finish with that note and set no camera fields. Partial codes like DS2Dx1 do not identify a product; finish failed.
- Suffixes: -I IR, -L white light, -Z motorised vari-focal, -S audio/alarm, -U microphone, -H heater, -Y anti-corrosion.
