---
domains: [verkada.com, docs.verkada.com]
datasheet_url_templates: []
search_hints:
  - "Verkada MODEL datasheet pdf"
  - "Verkada MODEL site:verkada.com"
  - "Verkada MODEL specifications site:docs.verkada.com"
---

# Verkada

## Sources

Verkada's own pages are the source: the product page per model under verkada.com/security-cameras/, the pricing page verkada.com/pricing/ for the current lineup and published MSRP, and docs.verkada.com for install and spec detail. The `evalens research verkada` catalog command enumerates the lineup and prices from the pricing page; ordinary research fills the spec fields from the model's datasheet.

## Model naming

Prefixes by housing: CD dome, CB bullet, CM mini dome, CF fisheye, CH multisensor, CP PTZ, CR remote/PTZ, CY specialty. The digits encode generation and resolution tier (22/32 entry, 42/43 mid, 52/53 higher, 62/63 top; x2 versus x3 is the generation). Suffixes: -E outdoor, -TE telephoto bullet, -F FIPS government grade, -G multisensor variant with included licence bundle, -S specialty (CM42-S). Transportation models carry a K prefix (KCD41-E, KCF61-E).

## Resolution

From the model's datasheet, per sensor on CH multisensor models (the pricing page states totals like "4 x 5MP"). The pricing page's headline (3MP, 5MP, 4K) is a cross-check, not evidence for the field.

## Form factor

From the prefix: CD dome, CB bullet, CM mini, CF fisheye, CH N lens multisensor (count from the datasheet), CP and CR ptz.

## Environment

-E models are outdoor; models without -E in the CD/CM lines are indoor unless the datasheet rates them otherwise.

## Known traps

- MSRP comes only from Verkada's published pricing (the pricing page or the store), quoted verbatim with the page recorded; models with no published price keep a null MSRP. Never estimate a price.
- The `latest` field is Verkada-only: yes while the model is in the current published lineup, no once a newer generation replaces it.
- Government-grade -F models are distinct SKUs with their own prices, not variants to merge into the base model.
