# Legacy layer (Indian-style messy data)

## What it is and why

The real Olist data is clean and Brazilian. A real customer's data would be messy. So we **generate** a second export of the *same orders*, written the way an old Indian ERP and warehouse system might write it. It gives us something realistic to practise cleaning on.

Honest framing: **every Indian-style value here is synthetic (invented).** Olist has no seller names, cities or pincodes, so we made them up. The layer exists for the data-cleaning story only.

Because we made the mess ourselves, we also write a hidden **answer key** (the truth about every row and every injected fault). Session 1.3 builds the cleaner and scores it against the key. A *fault* here means one deliberately broken value.

Code lives in `src/opsbrain/legacy/`. Run it with `scripts/generate_legacy.py`. It is deterministic: the same seed gives byte-identical files.

## The three export files (in `data/legacy/`)

| File | Columns |
|---|---|
| `erp_sellers.csv` | seller_code, seller_name, city, pincode, seller_notes |
| `erp_order_lines.csv` (Source A) | invoice_no, order_ref, line_no, product_ref, seller_code, order_date, last_updated, status_text, payment_mode, customer_pincode, unit_price_inr, freight_inr |
| `warehouse_dispatch.csv` (Source B) | awb_no, order_ref, handover_date, promised_date, delivered_date, courier_status, last_updated |

`source_manifest.json` is what a customer would hand over: delimiter, encoding, declared date format and date columns of each file, and the exchange rate. It contains no seed, no fault rates and nothing from the answer key.

## Declared date formats

- Source A: `%d-%m-%Y %H:%M` (for example `03-04-2018 14:05`).
- Source B: `%d/%m/%Y` (for example `03/04/2018`).

Each source **declares** its format. A value that does not fit the declared format goes to quarantine (a holding area for broken records, with the reason recorded). **We never guess**, especially for ambiguous dates.

## Exchange rate

Prices are Olist's BRL amounts times one fixed rate, `BRL_TO_INR` in `settings.py`. It is approximate and for display only (Decimal arithmetic, 2 places, round half up). Amounts are written in mixed styles: plain, with the rupee sign, with "Rs." and Indian digit grouping (1,23,456.00), or with one decimal.

## Fault codes (what each tests)

| Code | What it injects | What it tests |
|---|---|---|
| DATE_FORMAT | a date written in a format other than the declared one | quarantine of wrong-format dates |
| DATE_IMPOSSIBLE | declared format but not a real calendar date (31 April, 29 Feb in a non-leap year, month 13, day 00) | calendar validation |
| SEQUENCE_IMPOSSIBLE (Source B) | delivered 1 to 5 days before hand-over | impossible-order-of-events check |
| ORDER_REF_BLANK | blank order reference | missing keys |
| STATUS_JUNK (Source A) | status such as `??`, `TEST`, `(blank)` | unknown status handling |
| AMOUNT_JUNK (Source A) | price such as `TBD`, `N/A`, `--` | unparseable money |
| PINCODE_BAD (Source A) | 5 digits, a space inside, letter O for zero, or `NA` | pincode validation |

A row gets at most one fault. Exact counts are in `reports/legacy_generation_summary.md`.

## Duplicate kinds

- **exact**: an identical extra copy of a clean row (tests duplicate removal).
- **stale**: an older version of a clean row (earlier status and earlier `last_updated`). Rule 6.7: the latest update wins.

Duplicates are only copied from rows with no fault.

## Seller scenarios

| Scenario | What it is | What it tests |
|---|---|---|
| variant_same_area | extra row(s) for the same seller, name written differently, same city and pincode | merging true duplicates when a second clue agrees |
| variant_no_clue | extra row, name variant, city and pincode blank | rule 6.7: no second clue means human review, not a merge |
| trap_different_area | two different sellers with very similar names and different cities | similar names alone must not merge |
| trap_same_pincode | two different sellers with very similar names and the same city and pincode | a deliberately hard case that should go to human review |

Wrongly merging two sellers is worse than missing a duplicate (rule 6.7).

## The answer key

Files are in `data/answer_key/` (`key_sellers.csv`, `key_order_lines.csv`, `key_dispatch.csv`). **Cleaning code never reads the answer key.** Only the generator, config and the scoring script may mention it, and `tests/test_answer_key_isolation.py` enforces this.

## Never a model input

Every column in `SYNTHETIC_COLUMNS` (`settings.py`) must **never** be a model input: invoice_no, payment_mode, customer_pincode, unit_price_inr, freight_inr, seller_name, city, pincode, seller_notes, awb_no, courier_status.

## Limits (stated openly)

- Swapped day and month dates that still fit the declared format cannot be detected, and are **not** simulated.
- Seller names, cities and pincodes (and customer pincodes) are invented.
- Only orders that have items appear in Source A, and only orders with a carrier hand-over date appear in Source B. Orders without items are not represented.
- Invoice numbers count only the orders that appear in Source A.
- Payment text and status text vary per row, so lines of one order can disagree in wording.
