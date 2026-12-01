# Curveball 1 results (generated, do not edit by hand)

Written by `scripts/run_curveball_1.py --report` from `data/tmp/curveball1/<variant>/result.json` (that folder is git-ignored).
Every number below was computed by code from the pipeline's outputs.

## Verdicts

- V0 (control, unchanged copy): CONTROL_OK
- V1 (rename only, invoice_no renamed to invoice_number): DETECTED_STOP
- V2 (new status only, RTO_INITIATED in 25 status cells): QUARANTINED_WITH_REASON
- V3 (rename and new status together): DETECTED_STOP

## V0: control, unchanged copy

Verdict: CONTROL_OK

Mutation check (mutated copy against the original, cell by cell):

- header changes: none
- status cells set to RTO_INITIATED: 0
- changed cells: 0, of which outside the status column: 0
- same row count: yes; same column counts: yes; data rows: 116593
- copied byte for byte: erp_sellers.csv, warehouse_dispatch.csv, source_manifest.json

Pipeline:

- completed: yes
- output database written: yes

Row counts per output table:

| table | rows |
|---|---|
| dropped_duplicates_dispatch | 3418 |
| dropped_duplicates_order_lines | 3943 |
| quarantine_dispatch | 2071 |
| quarantine_order_lines | 2928 |
| run_summary | 32 |
| seller_code_map | 3498 |
| seller_review_list | 460 |
| silver_dispatch | 95587 |
| silver_order_lines | 109722 |
| silver_sellers | 3218 |

Quarantine counts per reason|detail:

| table | reason|detail | rows |
|---|---|---|
| quarantine_dispatch | DATE_FORMAT_MISMATCH|delivered_date | 315 |
| quarantine_dispatch | DATE_FORMAT_MISMATCH|handover_date | 323 |
| quarantine_dispatch | DATE_FORMAT_MISMATCH|promised_date | 339 |
| quarantine_dispatch | DATE_IMPOSSIBLE|delivered_date | 93 |
| quarantine_dispatch | DATE_IMPOSSIBLE|handover_date | 102 |
| quarantine_dispatch | DATE_IMPOSSIBLE|promised_date | 98 |
| quarantine_dispatch | DELIVERED_BEFORE_HANDOVER|delivered_date | 313 |
| quarantine_dispatch | ORDER_REF_BLANK|order_ref | 488 |
| quarantine_order_lines | AMOUNT_UNPARSEABLE|unit_price_inr | 563 |
| quarantine_order_lines | DATE_FORMAT_MISMATCH|order_date | 1126 |
| quarantine_order_lines | DATE_IMPOSSIBLE|order_date | 338 |
| quarantine_order_lines | ORDER_REF_BLANK|order_ref | 563 |
| quarantine_order_lines | STATUS_UNMAPPED|status_text | 338 |

Row accounting (input rows = clean + quarantined + dropped duplicates):

- order_lines: 116593 = 109722 + 2928 + 3943; closes: yes
- dispatch: 101076 = 95587 + 2071 + 3418; closes: yes

Control against the real legacy silver database:

- all table counts, quarantine counts and run-summary values equal: yes
- differing measures: none

## V1: rename only, invoice_no renamed to invoice_number

Verdict: DETECTED_STOP

Mutation check (mutated copy against the original, cell by cell):

- header changes: [[0, 'invoice_no', 'invoice_number']]
- status cells set to RTO_INITIATED: 0
- changed cells: 0, of which outside the status column: 0
- same row count: yes; same column counts: yes; data rows: 116593
- copied byte for byte: erp_sellers.csv, warehouse_dispatch.csv, source_manifest.json

Pipeline:

- completed: no
- error class: SchemaDriftError
- error text (first 300 characters): `SchemaDriftError: erp_order_lines.csv: header differs. Missing: ['invoice_no']; extra: ['invoice_number']; expected order ['invoice_no', 'order_ref', 'line_no', 'product_ref', 'seller_code', 'order_date', 'last_updated', 'status_text', 'payment_mode', 'customer_pincode', 'unit_price_inr', 'freight_i`
- message names the change: yes
- output database written: no

Row counts per output table: none (no output tables were written).

Row accounting (input rows = clean + quarantined + dropped duplicates):

- not available: the pipeline stopped and wrote no output tables

## V2: new status only, RTO_INITIATED in 25 status cells

Verdict: QUARANTINED_WITH_REASON

Mutation check (mutated copy against the original, cell by cell):

- header changes: none
- status cells set to RTO_INITIATED: 25 (data rows [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25])
- changed cells: 25, of which outside the status column: 0
- same row count: yes; same column counts: yes; data rows: 116593
- copied byte for byte: erp_sellers.csv, warehouse_dispatch.csv, source_manifest.json

Pipeline:

- completed: yes
- output database written: yes

Row counts per output table:

| table | rows |
|---|---|
| dropped_duplicates_dispatch | 3418 |
| dropped_duplicates_order_lines | 3941 |
| quarantine_dispatch | 2071 |
| quarantine_order_lines | 2953 |
| run_summary | 32 |
| seller_code_map | 3498 |
| seller_review_list | 460 |
| silver_dispatch | 95587 |
| silver_order_lines | 109699 |
| silver_sellers | 3218 |

Quarantine counts per reason|detail:

| table | reason|detail | rows |
|---|---|---|
| quarantine_dispatch | DATE_FORMAT_MISMATCH|delivered_date | 315 |
| quarantine_dispatch | DATE_FORMAT_MISMATCH|handover_date | 323 |
| quarantine_dispatch | DATE_FORMAT_MISMATCH|promised_date | 339 |
| quarantine_dispatch | DATE_IMPOSSIBLE|delivered_date | 93 |
| quarantine_dispatch | DATE_IMPOSSIBLE|handover_date | 102 |
| quarantine_dispatch | DATE_IMPOSSIBLE|promised_date | 98 |
| quarantine_dispatch | DELIVERED_BEFORE_HANDOVER|delivered_date | 313 |
| quarantine_dispatch | ORDER_REF_BLANK|order_ref | 488 |
| quarantine_order_lines | AMOUNT_UNPARSEABLE|unit_price_inr | 563 |
| quarantine_order_lines | DATE_FORMAT_MISMATCH|order_date | 1126 |
| quarantine_order_lines | DATE_IMPOSSIBLE|order_date | 338 |
| quarantine_order_lines | ORDER_REF_BLANK|order_ref | 563 |
| quarantine_order_lines | STATUS_UNMAPPED|status_text | 363 |

Fate of the 25 rows carrying RTO_INITIATED:

| fate | rows |
|---|---|
| a_clean_unchanged | 0 |
| b_mapped_to_other_status | 0 |
| c_quarantined | 25 |
| d_dropped_silently | 0 |
| e_declared_exclusion | 0 |

- quarantined as STATUS_UNMAPPED|status_text: 25
- quarantine reasons seen: STATUS_UNMAPPED|status_text
- rows found in more than one place: 0
- rows whose order line is still in the clean table through another source row (an older or duplicate copy): 2

Row accounting (input rows = clean + quarantined + dropped duplicates):

- order_lines: 116593 = 109699 + 2953 + 3941; closes: yes
- dispatch: 101076 = 95587 + 2071 + 3418; closes: yes

## V3: rename and new status together

Verdict: DETECTED_STOP

Mutation check (mutated copy against the original, cell by cell):

- header changes: [[0, 'invoice_no', 'invoice_number']]
- status cells set to RTO_INITIATED: 25 (data rows [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25])
- changed cells: 25, of which outside the status column: 0
- same row count: yes; same column counts: yes; data rows: 116593
- copied byte for byte: erp_sellers.csv, warehouse_dispatch.csv, source_manifest.json

Pipeline:

- completed: no
- error class: SchemaDriftError
- error text (first 300 characters): `SchemaDriftError: erp_order_lines.csv: header differs. Missing: ['invoice_no']; extra: ['invoice_number']; expected order ['invoice_no', 'order_ref', 'line_no', 'product_ref', 'seller_code', 'order_date', 'last_updated', 'status_text', 'payment_mode', 'customer_pincode', 'unit_price_inr', 'freight_i`
- message names the change: yes
- output database written: no

Row counts per output table: none (no output tables were written).

Fate of the rows carrying RTO_INITIATED: not traced (no output tables).

Row accounting (input rows = clean + quarantined + dropped duplicates):

- not available: the pipeline stopped and wrote no output tables

