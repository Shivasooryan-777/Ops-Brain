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

## Assumptions made by agents

| Date | Assumption | Reason | Made by |
|---|---|---|---|
| 2026-11 | Impossible record = delivered timestamp strictly earlier than purchase timestamp (full timestamps compared, not dates only; TRY_CAST to TIMESTAMP, so unparseable values are never counted). Result in the preliminary profile: 0. To be confirmed in Phase 2. | Rule 6.1 names "delivered before purchased" as an example but gives no exact test | Claude (agent) |
| 2026-11 | Days early = date_diff('day', delivered DATE, promised DATE), i.e. promised date minus delivered date in whole calendar days (time of day ignored); positive = early, negative = late; computed only where both dates parse. To be confirmed in Phase 2. | Rule 6.1 defines "late" on dates but does not define a days-early measure | Claude (agent) |
| 2026-11 | Status vs delivered-date mismatches observed in bronze orders: 96,478 orders have status 'delivered'; 8 of them have no delivered date; 6 orders with status 'canceled' have a delivered date; 0 orders have a delivered date but no promised date. No new rule decided. Rule 6.1 applies: orders without a known delivery outcome are excluded, never treated as on time. To be confirmed in Phase 2. | Observation only, recorded so Phase 2 label code decides it deliberately | Claude (agent) |

## Open items

1. Real user or business to test with: [OPEN]
2. Confirm the phase and session split: [OPEN]
3. Verify every [VERIFY] fact against the real data once loaded.
4. Confirm free-tier language model choice (Gemini or Groq) and current limits when the assistant phase begins. These change often.
5. Status vs delivered-date mismatch (found in Session 1.1): 8 'delivered' orders have no delivered date, and 6 'canceled' orders have a delivered date. Should the Phase 2 label use the status, the delivered date, or both? To be decided in Phase 2: [OPEN]
