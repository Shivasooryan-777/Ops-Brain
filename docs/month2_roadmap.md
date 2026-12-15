# Month 2 roadmap

Options only, in priority order. No promises and no dates. "Size" is a rough estimate by the
author (small, medium or large), not a measurement. "Depends on" names what must exist first.

## Options in priority order

### 1. Fix the de-duplication gap
- **Why:** Curveball 1 found that when the latest row of an order line is quarantined, an older or
  duplicate copy can become the clean row with nothing linking the two (2 of the 25 changed rows
  in V2). First measure whether those copies were older versions or identical copies, then decide
  the rule.
- **Size:** small to medium. It touches a business rule (duplicates: the latest update wins), so
  it needs an owner decision.
- **Depends on:** the owner's decision on the rule. The experiment tooling already exists.

### 2. Speed up live scoring
- **Why:** `docs/decisions.md` records one risk-table call taking 27.02 s. The screen shows a
  spinner for it. Options include scoring in a batch before the table is opened. Any change must
  keep the same probabilities and rankings (check by hash, as in Session 3.3b).
- **Size:** medium.
- **Depends on:** the timing script `scripts/time_risk_table.py` as the measuring tool.

### 3. The sql_v2 comparison and a second model
- **Why:** the sql_v1 result is a protocol artifact. Run sql_v2 on the same questions, then repeat
  the golden and attack runs with a second model, so that no result rests on one model and one
  run.
- **Size:** small for the sql_v2 run; medium for a second model.
- **Depends on:** free-tier quota and the provider's current terms (not yet recorded).

### 4. Independent attack authors
- **Why:** all 26 scenarios were written by the person who built the assistant, and they use known
  styles. Independent authors, multi-turn attacks and paraphrase-aware detection would test more.
- **Size:** medium.
- **Depends on:** finding people who did not build the assistant.

### 5. A return-risk model and action, with a rule 6.5 decision
- **Why:** today `return_risk_proxy` is only a label. A real model needs a real returns or refunds
  feed with timestamps. A new action also needs an owner decision on business rule 6.5, a store
  change (B5), test updates (B1 to B4) and an accepted tool-surface change (B6).
- **Size:** large.
- **Depends on:** a returns data source and the owner's rule decision.

### 6. Pilot the actions on a small group
- **Why:** limit 1 says we cannot prove actions reduce lateness. Only a trial on a small group,
  with a comparison group, can show that.
- **Size:** large.
- **Depends on:** a real user or business (option 7) and the approval workflow in real use.

### 7. Find a real user
- **Why:** it is the biggest upgrade, and it is still open in `docs/decisions.md`. It would also
  provide the human baseline and real feedback on the training guide.
- **Size:** unknown. It is not an engineering task.
- **Depends on:** the owner.

### 8. A drive check that does not depend on Windows
- **Why:** two test files hold a drive C: refusal check that cannot pass on Linux, so they stay
  outside the CI tier. A path guard that works on both systems would let them run in CI.
- **Size:** small to medium. It would need an owner decision about editing existing tests.
- **Depends on:** nothing else.

## Not on the list

Real actions on real sellers or customers, and any claim that the system is ready for production
use, are not options until options 6 and 7 have produced evidence.
