# Examples

`example-inventory.xlsx` is a synthetic inventory spreadsheet. The
manufacturers (Acme Optics, Northlight Imaging), the models (AO-9,
AO-4D, BX-2, NL-720, NL-35T), and the site names are invented for this
example. No real customer, site, or camera list appears in it, by
construction: every row was written for this file, and
`tests/test_examples.py` pins the exact contents.

Run the full path with it:

```sh
evalens import example-inventory.xlsx
evalens camera list
evalens report bom example-inventory.xlsx
evalens report compatibility example-inventory.xlsx
evalens report ccq example-inventory.xlsx
evalens report equivalents example-inventory.xlsx
```

The cameras are unresearched, so the reports flag them for research
and the research queue (`evalens research status`) lists them. That is
the expected first-run state, not an error.
