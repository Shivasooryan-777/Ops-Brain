# LEGACY PIPELINE SUMMARY (all values computed)

## Source A: erp_order_lines.csv

| measure | rows |
|---|---|
| rows read | 116593 |
| silver rows | 109722 |
| quarantine rows | 2928 |
| dropped duplicate rows | 3943 |

Quarantine rows by reason and detail (the column that broke the rule):

| reason | detail | rows |
|---|---|---|
| AMOUNT_UNPARSEABLE | unit_price_inr | 563 |
| DATE_FORMAT_MISMATCH | order_date | 1126 |
| DATE_IMPOSSIBLE | order_date | 338 |
| ORDER_REF_BLANK | order_ref | 563 |
| STATUS_UNMAPPED | status_text | 338 |

Dropped duplicates by kind:

| kind | rows |
|---|---|
| EXACT_DUPLICATE | 2253 |
| SUPERSEDED_BY_LATER_UPDATE | 1690 |

## Source B: warehouse_dispatch.csv

| measure | rows |
|---|---|
| rows read | 101076 |
| silver rows | 95587 |
| quarantine rows | 2071 |
| dropped duplicate rows | 3418 |

Quarantine rows by reason and detail (the column that broke the rule):

| reason | detail | rows |
|---|---|---|
| DATE_FORMAT_MISMATCH | delivered_date | 315 |
| DATE_FORMAT_MISMATCH | handover_date | 323 |
| DATE_FORMAT_MISMATCH | promised_date | 339 |
| DATE_IMPOSSIBLE | delivered_date | 93 |
| DATE_IMPOSSIBLE | handover_date | 102 |
| DATE_IMPOSSIBLE | promised_date | 98 |
| DELIVERED_BEFORE_HANDOVER | delivered_date | 313 |
| ORDER_REF_BLANK | order_ref | 488 |

Dropped duplicates by kind:

| kind | rows |
|---|---|
| EXACT_DUPLICATE | 1953 |
| SUPERSEDED_BY_LATER_UPDATE | 1465 |

## Sellers: erp_sellers.csv

| measure | value |
|---|---|
| seller rows read | 3498 |
| entities (after merging) | 3218 |
| auto-merge pairs | 297 |
| pairs on the human review list | 460 |

Review pairs by reason:

| reason | pairs |
|---|---|
| NEAR_NAME_NO_CLUE | 321 |
| NEAR_NAME_SAME_AREA | 91 |
| NO_SECOND_CLUE | 48 |
