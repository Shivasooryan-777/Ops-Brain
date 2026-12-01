# Curveball 1: the customer changes their export (schema change)

Session 4.4a. Detection and characterisation only. Every number here is quoted from the generated
results file `docs/curveballs/curveball_1_results.md`, which `scripts/run_curveball_1.py --report`
writes from `data/tmp/curveball1/<variant>/result.json` (that folder is git-ignored, so the JSON
files stay on the machine that ran the experiment; the results file itself is tracked).

## What the customer changed (plain words)

The customer's ERP order-line export (`erp_order_lines.csv`) changed in two ways:

1. **A column was renamed.** The header `invoice_no` became `invoice_number`. The values in that
   column did not change. `invoice_no` is a column the pipeline requires: it is in the expected
   header, it has a "required value" row check, and the clean table may not hold it empty.
2. **A new status code appeared.** The value `RTO_INITIATED` ("return to origin started") was
   written into the status column (`status_text`) of 25 rows: the first 25 rows in file order
   whose status was not empty. This value is not in the declared status list
   (`src/opsbrain/clean/mappings.py`); the code checks that before it runs.

Four copies were built under `data/tmp/curveball1/<variant>/input/`; the original files in
`data/legacy/` were never changed (their SHA-256 hashes were compared before and after every run).

| variant | what is in the copy |
|---|---|
| V0 | an unchanged copy (the control: proves the harness itself causes no failure) |
| V1 | the rename only |
| V2 | the new status only |
| V3 | both changes together |

## What was measured (quoted from the results file)

Verdicts (generated, word for word):

- V0 (control, unchanged copy): CONTROL_OK
- V1 (rename only, invoice_no renamed to invoice_number): DETECTED_STOP
- V2 (new status only, RTO_INITIATED in 25 status cells): QUARANTINED_WITH_REASON
- V3 (rename and new status together): DETECTED_STOP

**V0, control.** From the results file:

- "all table counts, quarantine counts and run-summary values equal: yes"
- "order_lines: 116593 = 109722 + 2928 + 3943; closes: yes"
- "dispatch: 101076 = 95587 + 2071 + 3418; closes: yes"

**V1, rename only.** From the results file:

- "completed: no"
- "error class: SchemaDriftError"
- error text: `SchemaDriftError: erp_order_lines.csv: header differs. Missing: ['invoice_no']; extra: ['invoice_number']; ...` (the full first 300 characters are in the results file)
- "message names the change: yes"
- "output database written: no"
- row accounting: "not available: the pipeline stopped and wrote no output tables"

**V2, new status only.** From the results file:

- "completed: yes"
- fates of the 25 changed rows: "a_clean_unchanged | 0", "b_mapped_to_other_status | 0",
  "c_quarantined | 25", "d_dropped_silently | 0", "e_declared_exclusion | 0"
- "quarantined as STATUS_UNMAPPED|status_text: 25"
- "quarantine_order_lines | STATUS_UNMAPPED|status_text | 363" (the control shows
  "quarantine_order_lines | STATUS_UNMAPPED|status_text | 338")
- "silver_order_lines | 109699" (control: "silver_order_lines | 109722")
- "dropped_duplicates_order_lines | 3941" (control: "dropped_duplicates_order_lines | 3943")
- "order_lines: 116593 = 109699 + 2953 + 3941; closes: yes"
- "rows whose order line is still in the clean table through another source row (an older or
  duplicate copy): 2"

**V3, both changes.** From the results file:

- "completed: no", "error class: SchemaDriftError", "message names the change: yes",
  "output database written: no"
- "Fate of the rows carrying RTO_INITIATED: not traced (no output tables)."

## Why (which check fired, or did not)

- **V1 and V3: the header contract fired.** `contracts.read_source_csv` compares every source
  header with `contracts.EXPECTED_HEADERS` (names, order and count) and raises `SchemaDriftError`
  before any row is cleaned. The pipeline writes all tables in one transaction at the end, so a
  stop leaves no output database at all. The message lists the missing and the extra column by
  name.
- **V3: the new status was never looked at.** Because the header check stops the run first, the
  25 `RTO_INITIATED` cells in V3 were not reached. The stop is correct, but it reports only the
  first problem; the second change would surface only after the header is fixed.
- **V2: the status code list fired, row by row.** `check_order_line` looks the status up in
  `mappings.STATUS_LOOKUP`; an unknown value sends the row to `quarantine_order_lines` with reason
  `STATUS_UNMAPPED` and detail `status_text`, together with the original text of every column.
  The run continues and the row accounting check (`contracts.check_row_accounting`) still closes.
  No changed row was mapped to another status or dropped without a record.
- **V2: one side effect that is not recorded as such.** For 2 of the 25 changed rows, the same
  order line (`order_ref|line_no`) is still in the clean table through another source row. The
  duplicate rule keeps the row with the latest `last_updated`; when that row was quarantined, an
  older or identical copy of the same order line was no longer dropped and became the clean row.
  The changed rows themselves are all in quarantine with a reason, but the clean table still
  answers for those 2 order lines with a status from the other copy, and nothing links that row
  to the quarantined one. This measurement does not say whether those copies were older versions
  (a stale status) or identical copies; that was not measured.
- **What was not tested.** Only one renamed column in one file, and one new status value in one
  column, were tried. Renames that keep the header identical (for example a column whose meaning
  changes but whose name stays the same), new values in other code lists, and changes in the
  dispatch or seller files were not part of this experiment.

## What changed in the system

Nothing. This session changed no production code, no contract, no status mapping and no existing
test or script. It added the experiment code (`src/opsbrain/curveballs/`), the run script, the
tests, this write-up and the generated results file.

## What a recovery could look like (options only, nothing implemented)

For the rename:

1. Ask the customer to restore the old header (no code change).
2. Declare the rename explicitly: a reviewed, versioned mapping from the new header name to the
   old one, checked into the contracts, so the pipeline accepts `invoice_number` only because a
   person approved it.
3. Version the export contract per customer (contract v1, v2) and pick the version from the
   manifest.

For the new status:

1. Leave the rows in quarantine until a person decides what `RTO_INITIATED` means.
2. Add it to the status code list, mapped either to an existing canonical status or to a new
   canonical status (which would need the clean contract's status list and the business rules to
   change).
3. Add a run-level alert when a new unmapped value appears, or when a quarantine reason grows
   above its usual level, so the change is seen as a schema change rather than as a few bad rows.

For the side effect: when a row is quarantined, flag any other row of the same order line that
became the clean row because of it, so the clean answer for that order line is marked as uncertain.

## Interview-ready paragraph

To test how the data layer handles a customer changing their export, I built four copies of the
legacy order export: an unchanged control, one with a required column renamed, one with a new
status code on 25 rows, and one with both. The unchanged pipeline was run on each, with every
output redirected to a scratch folder and every number computed by code. The control matched every
table count, quarantine count and run-summary value of the production tables. The rename stopped the pipeline before anything was written, with an
error naming the missing and the extra column. The new status code did not stop the run: all 25
rows went to quarantine with the reason "status unmapped", none were silently mapped or dropped,
and the row accounting still closed. The measurement also showed a quieter effect: for 2 of those
order lines, another copy of the same line moved into the clean table in place of the quarantined
row, and nothing records that link. With both changes together, the header stop hid the status
change. The next step is a fix session that decides on recovery; this one only measured.
