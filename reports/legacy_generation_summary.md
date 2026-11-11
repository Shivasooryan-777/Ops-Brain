# LEGACY LAYER GENERATION SUMMARY (all values computed)

## Rows per export file

| file | rows |
|---|---|
| erp_sellers.csv | 3498 |
| erp_order_lines.csv | 116593 |
| warehouse_dispatch.csv | 101076 |

## Source A: erp_order_lines.csv

| measure | value |
|---|---|
| base rows | 112650 |
| extra (duplicate) rows | 3943 |
| total rows | 116593 |

Rows per fault code:

| fault code | rows |
|---|---|
| DATE_FORMAT | 1126 |
| DATE_IMPOSSIBLE | 338 |
| ORDER_REF_BLANK | 563 |
| STATUS_JUNK | 338 |
| AMOUNT_JUNK | 563 |
| PINCODE_BAD | 2253 |

Rows per duplicate kind:

| duplicate kind | rows |
|---|---|
| none | 112650 |
| exact | 2253 |
| stale | 1690 |

## Source B: warehouse_dispatch.csv

| measure | value |
|---|---|
| base rows | 97658 |
| extra (duplicate) rows | 3418 |
| total rows | 101076 |

Rows per fault code:

| fault code | rows |
|---|---|
| DATE_FORMAT | 977 |
| DATE_IMPOSSIBLE | 293 |
| SEQUENCE_IMPOSSIBLE | 293 |
| ORDER_REF_BLANK | 488 |

Rows per duplicate kind:

| duplicate kind | rows |
|---|---|
| none | 97658 |
| exact | 1953 |
| stale | 1465 |

## Sellers: erp_sellers.csv

| measure | value |
|---|---|
| real sellers | 3095 |
| rows | 3498 |
| extra (variant) rows | 403 |
| variant sellers with two extra rows | 31 |
| seller codes never used by any order line | 92 |

Sellers per scenario (a trap pair counts as two sellers):

| scenario | sellers |
|---|---|
| none | 2507 |
| variant_same_area | 310 |
| variant_no_clue | 62 |
| trap_different_area | 186 |
| trap_same_pincode | 30 |

Name similarity (0 to 100; one value per variant row or per trap pair):

| scenario | minimum | median | maximum |
|---|---|---|---|
| trap_different_area | 89.5 | 97.8 | 98.4 |
| trap_same_pincode | 88.2 | 97.9 | 98.4 |
| variant_no_clue | 83.3 | 95.75 | 100.0 |
| variant_same_area | 78.9 | 95.8 | 100.0 |

## Settings used

| setting | value |
|---|---|
| BRL_TO_INR | 20.00 |
| Source A date format | %d-%m-%Y %H:%M |
| Source B date format | %d/%m/%Y |
| seed | 20261112 |

