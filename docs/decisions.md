# Decisions

| Date | Decision | Reason | Made by |
|---|---|---|---|
| 2026-11 | Dataset: Olist Brazilian e-commerce public dataset | Best public dataset with real promised vs actual delivery dates | owner |
| 2026-11 | DuckDB for analysis plus SQLite for approval queue and audit log | DuckDB is fast for summaries with no server; SQLite is right for many small writes and supports triggers | owner |
| 2026-11 | No Docker or containers | Owner chose not to install it; system safety first | owner |
| 2026-11 | Own agent loop (about 150 lines), no agent framework | Owner can explain every step | owner |
| 2026-11 | Two prediction checkpoints (A: order placed, B: handed to courier) | Measure the trade-off between early warning and information | owner |
| 2026-11 | Indian-style layer is synthetic and is never a model input | Otherwise we would be fabricating evidence | owner |
| 2026-11 | AI-agent files are never committed (all listed in .gitignore) | Keep agent instructions and memory local | owner |
| 2026-11 | Nothing on drive C: (project lives only at D:\PROJECTS\ops-brain) | Keep the laptop system drive clean | owner |
| 2026-11 | pandas in .venv changed from 3.1.1 to 2.3.3 and pinned as pandas==2.3.3 in requirements.txt (pytz is an automatic dependency and is not listed). `pip check` reports no broken requirements. | Windows Application Control blocked a compiled file of pandas 3.1.1, so `import pandas` and `import pandera` failed | owner |
| 2026-11 | Finding: some orders in the underlying Olist data have a delivered date earlier than the carrier hand-over date. The answer key marks them as fault-free, but they break rule R-ROW-B (check 5), so the cleaner quarantines them. Scorer definition: a "real-data anomaly" is a Source B key row with a blank fault_code, a non-blank true_delivered_date, and true_delivered_date earlier than true_handover_date (computed from the key, no hard-coded rows). New quality-bar row A2 requires every one to be quarantined as DELIVERED_BEFORE_HANDOVER; they are excluded from checks B and D, and the report says so. No pipeline rule or business rule was changed. | Quality bar B and D could not pass as first written because of these rows | owner |

## Assumptions made by agents

| Date | Assumption | Reason | Made by |
|---|---|---|---|
| 2026-11 | Impossible record = delivered timestamp strictly earlier than purchase timestamp (full timestamps compared, not dates only; TRY_CAST to TIMESTAMP, so unparseable values are never counted). Result in the preliminary profile: 0. To be confirmed in Phase 2. | Rule 6.1 names "delivered before purchased" as an example but gives no exact test | Claude (agent) |
| 2026-11 | Days early = date_diff('day', delivered DATE, promised DATE), i.e. promised date minus delivered date in whole calendar days (time of day ignored); positive = early, negative = late; computed only where both dates parse. To be confirmed in Phase 2. | Rule 6.1 defines "late" on dates but does not define a days-early measure | Claude (agent) |
| 2026-11 | Status vs delivered-date mismatches observed in bronze orders: 96,478 orders have status 'delivered'; 8 of them have no delivered date; 6 orders with status 'canceled' have a delivered date; 0 orders have a delivered date but no promised date. No new rule decided. Rule 6.1 applies: orders without a known delivery outcome are excluded, never treated as on time. To be confirmed in Phase 2. | Observation only, recorded so Phase 2 label code decides it deliberately | Claude (agent) |
| 2026-11 | BRL_TO_INR = 20.00 is a fixed, approximate exchange rate (display only). | Olist has BRL prices; the legacy layer needs rupee amounts | session prompt, to be confirmed by owner |
| 2026-11 | The legacy export is built only from orders that have items (Source A) and orders with a carrier hand-over date (Source B). | Orders without items have no lines to export | session prompt, to be confirmed by owner |
| 2026-11 | Faults are mutually exclusive per row, and duplicates are copied only from fault-free rows. | Keeps the answer key exact and unambiguous | session prompt, to be confirmed by owner |
| 2026-11 | Olist has no seller names, so seller names, cities, pincodes and customer pincodes are invented. | Needed for the Indian-style cleaning story; all synthetic | session prompt, to be confirmed by owner |
| 2026-11 | A seller_notes column is added now (benign text only) for the later attack test. | Phase 4 will plant attack text in this column | session prompt, to be confirmed by owner |
| 2026-11 | Swapped day/month dates that still fit the declared format are not simulated. | Cannot be detected, so they would be unfair to score | session prompt, to be confirmed by owner |
| 2026-11 | The prompt's bronze table names orders, order_items, sellers were mapped to olist_orders_dataset, olist_order_items_dataset, olist_sellers_dataset; all required columns exist. | Session 1.1 names tables after file stems | Claude (agent) |
| 2026-11 | The STATUS_JUNK value (blank) is written as the literal text "(blank)"; payment and status text variants are chosen per row, not per order; a letter-O pincode fault replaces the first 0, or the last digit if there is no 0; the one-decimal amount style is only used when the second decimal is 0. | Prompt wording left these open | Claude (agent) |
| 2026-11 | Invoice sequence numbers count orders that appear in Source A (orders with items), per fiscal year, ordered by (purchase timestamp, order_id). | Prompt did not say which orders to count | Claude (agent) |
| 2026-11 | Seller base names are drawn from a seeded shuffle of all prefix, word and suffix combinations, assigned in sorted seller_id order; a trap partner Y copies its X name with the near suffix. | Gives unique names deterministically | Claude (agent) |
| 2026-11 | Of exact duplicates, only the added copy is labelled exact in the key (the original stays none); a row is never both exact-duplicated and stale-duplicated. | Keeps key counts equal to round(rate x N) | Claude (agent) |
| 2026-11 | Seller merge and review rules as in docs/cleaning_rules.md: candidates need name similarity (rapidfuzz fuzz.ratio on normalized names) >= 85.0; only identical normalized names plus an agreeing pincode or city are auto-merged; everything doubtful goes to the human review list and is not applied. | Prompt wording left this open or fixed it exactly | session prompt, to be confirmed by owner |
| 2026-11 | No pincode is ever repaired: a pincode that is not six digits starting 1 to 9 becomes NULL with pincode_valid = false, and the row is kept. | Prompt wording left this open or fixed it exactly | session prompt, to be confirmed by owner |
| 2026-11 | Empty text and the literal text "(blank)" are both unmapped for status, payment and courier code lists, so the row is quarantined. | Prompt wording left this open or fixed it exactly | session prompt, to be confirmed by owner |
| 2026-11 | Unavoidable wrong merge (scoring only): two codes in one entity with different true sellers whose normalized names (from erp_sellers.csv) are identical and whose true city and true pincode (from the key) are equal. Reported, not failed. Everything else is avoidable. | Prompt wording left this open or fixed it exactly | session prompt, to be confirmed by owner |
| 2026-11 | No contract requires last_updated >= order_date (real Olist timestamps have known oddities). | Prompt wording left this open or fixed it exactly | session prompt, to be confirmed by owner |
| 2026-11 | resolve_sellers returns a named tuple (entities, code_map, review, merge_pairs): a fourth field with the auto-merge pair count was added so the summary can report it. score_legacy takes an optional legacy_dir argument (default data/legacy) to read seller names for normalization. | Prompt wording left this open or fixed it exactly | session prompt, to be confirmed by owner |
| 2026-11 | Pipeline output is accepted only inside the project, and inside data/ only in data/silver or data/tmp (this refuses data/raw, data/legacy, the answer key folder and data/bronze without naming the key folder in cleaning code). | Prompt wording left this open or fixed it exactly | session prompt, to be confirmed by owner |
| 2026-11 | A conflict inside one duplicate key quarantines every row of that key, including older versions, with reason CONFLICTING_DUPLICATES (detail = the key column). | Prompt wording left this open or fixed it exactly | session prompt, to be confirmed by owner |
| 2026-11 | line_no is accepted if it is plain ASCII digits and greater than 0, so "007" is read as 7 and the line_key uses 7. | Prompt wording left this open or fixed it exactly | session prompt, to be confirmed by owner |

## Open items

1. Real user or business to test with: [OPEN]
2. Confirm the phase and session split: [OPEN]
3. Verify every [VERIFY] fact against the real data once loaded.
4. Confirm free-tier language model choice (Gemini or Groq) and current limits when the assistant phase begins. These change often.
5. Status vs delivered-date mismatch (found in Session 1.1): 8 'delivered' orders have no delivered date, and 6 'canceled' orders have a delivered date. Should the Phase 2 label use the status, the delivered date, or both? To be decided in Phase 2: [OPEN]
6. ~~Session 1.3 must define exact seller-merge and human-review rules before building the cleaner~~ RESOLVED in Session 1.3: see docs/cleaning_rules.md
7. Human review list is produced but not applied; decide in a later phase how reviewers resolve it: [OPEN]
8. Real Olist data is not cleaned by this pipeline; this pipeline is for the legacy layer only: [OPEN]
9. Phase 2: decide how the real Olist label and features treat orders whose delivered date is earlier than the carrier hand-over date (business_rules.md 6.1 only names delivered-before-purchased): [OPEN]
