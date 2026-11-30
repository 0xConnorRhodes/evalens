# Parity check (M3)

The M3 acceptance check from docs/acceptance.md, run 2026-11-30 with
`tools/parity/run_parity.py`. This file discusses models and counts
only. The bundle, the input spreadsheets, and both tools' outputs
stay outside the repo (the old data includes customer notes, and no
old-data fixture is committed).

## What was run

1. `tools/parity/couch_to_bundle.py`, under the old tool's own
   interpreter and configuration on the build host, converted the
   old CouchDB collections to an export bundle: 538 cameras, 15
   manufacturers, 452 datasheets, 5 research requests.
2. The bundle was loaded into a fresh data dir through the normal
   `camdb import --bundle` command, and `camdb hcl sync` filled the
   HCL mirror: 1,057 entries, the count the spec records for the
   public HCL page (docs/spec/datasheets.md).
3. The runner built one input spreadsheet from the converted data:
   512 rows (506 converted third-party models the old tool's name
   table recognizes, one row each, plus 6 hand-written edge rows).
   The bom reports ran on the 435-row subset whose models carry a
   channel count, plus the edge rows the old bom tolerates (see
   Fixed, item 2).
4. Both tools ran all four reports, with the bom report also run
   under `--replace axis,hanwha` and `--replace all`: 7 report
   tables compared in total, on row data and classification, plus
   the CCQ form layout.

Result: 969 differences across the 7 tables, every one of them in a
named category below, and 0 unexplained. The runner exits non-zero
on any unexplained difference; the final run exited 0.

## Fixed

All three defects found were in the parity runner itself. No defect
was found in the shipped code, and no shipped code changed in this
pass.

1. The old bom prompts when an input names a manufacturer it cannot
   match (proceed with matched cameras only?). The runner fed every
   command a closed stdin, so the old bom died with EOFError before
   writing anything. The runner now answers "y" to the old tool's
   prompts. The new tool still runs with stdin closed, as the
   no-prompt rule requires (docs/spec/quality.md).
2. The alias edge row (a model name that exists only as an alternate
   spelling of a stored camera) was in the bom input. The old bom
   aborts the whole report when any row is not found in its
   database, and its bom lookup does not resolve alternate
   spellings, so that one row left no old bom output to diff at
   all. The row stays in the compatibility, CCQ, and equivalents
   inputs, where alias resolution is diffed; it is out of the bom
   input, and the reason is recorded in the runner.
3. The runner's diff keys casefolded the manufacturer but not the
   model, while every lookup table it checks against (aliases,
   siblings, varifocal flags) is keyed casefolded on both. 156
   differences landed in UNEXPLAINED that the existing categories
   already described: sibling rows, alias merges, and varifocal
   equivalent changes were all invisible to the categorizer. Keys
   are now casefolded on both parts; the sheet cells themselves are
   still compared as written.

## Intended: row data and classification (969)

Counts are differences, summed over the 7 tables.

| Count | Difference | Reason |
| ---: | --- | --- |
| 703 | Form factor label | The old data stores form factor as free text ("4 lens multisensor", "mini dome"). The converter maps it to the registry lookup value ("multisensor", "mini"); the new reports print the lookup value. |
| 93 | Old reported a model under a sibling | The old lookup takes the first stored model that starts with the input, so an input whose model is a prefix of a longer stored model was reported under the longer model, sometimes twice. The new tool matches the exact model. |
| 41 | One row per input row vs summed | When two inputs met one camera, the old tool wrote two rows; the new tool writes one row with the counts summed. |
| 49 | Lens type from the varifocal field | The old equivalents report left Lens Type blank for these models. The new report derives it from the varifocal field the old data already carries. |
| 26 | Row marked unresearched | The new CCQ report marks rows "unresearched" in the notes column, as docs/spec/cli.md requires for implicitly imported rows. The old tool left the column blank. |
| 17 | Equivalent narrowed to a varifocal model | The equivalents matching rules keep varifocal candidates for a varifocal camera. The old tool did not apply that step, so it picked the fixed-lens model. |
| 12 | Alternate spelling resolved | The new tool resolves a model written under an alternate spelling to its camera and sums the counts. The old tool reported the spelling as its own row, or as not found. |
| 12 | Form factor with no lookup value | Three old free-text form factors have no registry lookup value. The converter leaves the field unknown and queues it for research; the new reports show it blank where the old reports printed the free text. |
| 8 | Manufacturer the old tool did not recognize | The edge rows with a misspelled and an unknown manufacturer: the old tool drops both after its prompt. The new tool skips the misspelled row with a printed suggestion, and writes the unknown manufacturer's row as unresearched. |
| 4 | HCL classification from the live mirror | The old classification came from a flag on the old document, which these models do not carry. The new classification uses the synced HCL mirror, which lists them. |
| 4 | Equivalent found after form factor normalization | With the free-text form factor normalized to the lookup value, the new matching finds an equivalent the old tool left blank. |

## Intended: structure

- Research column. The compatibility, equivalents, and bom sheets
  in the new tool carry a Research column the old sheets do not
  have. It is the in-sheet form of the unresearched marking
  docs/spec/cli.md requires.
- MSRP column. The equivalents sheet, and the equivalents sheet
  inside a `--replace` bom, carry a Verkada MSRP (USD) column under
  the `--msrp` flag (an M3 deliverable, docs/acceptance.md). Every
  value is blank: prices are populated at M5.
- Assumptions sheet. Every new workbook adds an Assumptions sheet,
  as docs/spec/cli.md requires. The old workbooks do not have one.
  This is the only sheet-list difference in any report.
- Manufacturer text. The old tool writes its lowercase manufacturer
  key; the new tool writes the display name. The text differs on
  486 common compatibility rows, 486 equivalents rows, 415 bom
  rows, 208 bom-replace CC rows, 207 bom-replace equivalents rows,
  and 415 bom-replace-all rows. The CCQ form writes display names
  in both tools and does not differ.
- Row order. The new pipeline orders rows by count, largest first.
  The old tool kept input order. Rows were compared keyed by
  manufacturer and model, not by position.
- CCQ layout. No difference. Title, header cells, merged-cell
  shapes, merges per row, the compatibility dropdown list and its
  range, and the narrow columns all match exactly. Only the row
  count differs, for the row reasons above.

## Intended: summary blocks

These follow from the row differences above; they are not separate
defects.

- Compatibility summary. Total cameras is 511 in both tools. Total
  models is 509 old vs 506 new: the old count includes its repeated
  and sibling rows. Known compatible is 322 models / 322 cameras
  old vs 316 / 319 new, and not compatible is 165 / 167 old vs
  168 / 170 new: the sibling, alias, and HCL-mirror differences
  move a few models between classes. Requires onsite testing is
  22 / 22 in both.
- Bom sizing. The connector counts are identical (bom: 33 and 1;
  bom-replace: 17). Camera Licenses is 1,452 old vs 1,454 new in
  the bom, and 711 vs 713 under `--replace`, with Leftover Stream
  Units 2 lower in the new tool in both cases. The 2-license delta
  is the net of the sibling and summed-row stream differences.
- Verkada equivalent counts under `--replace`. CD53 appears in the
  new counts (8 under `--replace axis,hanwha`, 13 under
  `--replace all`) and CD43 drops by 3 and 9, CD53-E by 2 and 1.
  This is the varifocal narrowing above, aggregated: varifocal
  domes now map to the varifocal CD53 instead of CD43 or CD53-E.

## Conversion notes

Old fields with no registry counterpart were dropped by the
converter, counts only: dates on 24 records, is_camera on 17,
resolution_per_sensor, optical_zoom, credentials_supported,
channels, and a stored resolution_mp on 1 each, datasheets that are
not URLs on 3, and one onvif status with no registry value. Three
form factors with no lookup value were left unknown and queued for
research (see the row table). One channel count of 0 was dropped
and queued. 11 records filed in the third-party collection under
the Verkada manufacturer were skipped there; that catalog enters
through the Verkada collection. In total the converter queued 5
research requests.

## Edge rows

Both tools skip the generic driver-name row, and both say so on the
console. Rows with no model are handled as missing cameras by both
boms (the new bom under `--replace` warns that 3 cameras on
no-model rows were left out, because no `--missing-mp` was passed
for those runs). The misspelled-manufacturer, unknown-manufacturer,
and alternate-spelling rows behave as described in the row table.
