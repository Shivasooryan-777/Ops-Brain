# Decisions and lessons

A short, readable version of `docs/decisions.md`, which is the full log. Eighteen decisions that
shaped the project, then six things that went wrong and what changed. Each entry says what
happened, why, what changed and the one thing to remember. Every entry names its source.

## Decisions

### D1. A public dataset with real promised and actual dates
- **What happened:** The project needed delivery data where "late" can be measured honestly.
- **Why:** The Olist Brazilian e-commerce dataset is the best public dataset found with real
  promised and delivered dates.
- **What changed:** Olist became the only source for the risk model.
- **Takeaway:** Pick data that can answer the question before building anything.
- **Source:** `docs/decisions.md`, 2026-11, first row.

### D2. Two stores for two jobs
- **What happened:** The system has analysis work (big summaries) and record keeping (many small
  writes, an audit log that must not be edited).
- **Why:** DuckDB is fast for summaries with no server. SQLite is right for many small writes and
  supports triggers.
- **What changed:** Analysis lives in DuckDB files. The approval queue and the audit log live in
  SQLite.
- **Takeaway:** Use the store that fits the job, not one store for everything.
- **Source:** `docs/decisions.md`, 2026-11, second row.

### D3. Our own agent loop, no framework
- **What happened:** Agent frameworks could have supplied the loop.
- **Why:** The owner wanted to be able to explain every step. The loop is about 150 lines.
- **What changed:** `src/opsbrain/agent/assistant.py` is plain code, readable top to bottom.
- **Takeaway:** If you cannot explain a layer, you cannot defend it.
- **Source:** `docs/decisions.md`, 2026-11, fourth row; `docs/assistant.md`.

### D4. Two prediction checkpoints
- **What happened:** A prediction made earlier has less information but leaves more time to act.
- **Why:** The trade-off should be measured, not guessed.
- **What changed:** Checkpoint A is "order placed" and checkpoint B is "handed to the courier". The
  reports show both. B is the operating checkpoint.
- **Takeaway:** Make the early-warning trade-off visible.
- **Source:** `docs/decisions.md`, 2026-11; `docs/limits.md`.

### D5. The Indian-style layer is never a model input
- **What happened:** The messy legacy export was invented by this project.
- **Why:** Training on invented data would fabricate evidence.
- **What changed:** The synthetic layer exists for the cleaning story and labelled what-if tests
  only, and a test checks that no synthetic column enters any model.
- **Takeaway:** Invented data can test a pipeline. It cannot prove a model.
- **Source:** `docs/decisions.md`, 2026-11; `docs/business_rules.md` 6.7; `docs/limits.md`, limit 4.

### D6. Nothing on drive C:, no containers
- **What happened:** The project runs on one small Windows laptop.
- **Why:** The owner chose to keep the system drive clean and not to install containers.
- **What changed:** Path guards in the code refuse drive C:. Temporary files go inside the project.
- **Takeaway:** A constraint is easier to keep when the code enforces it.
- **Source:** `docs/decisions.md`, 2026-11; `docs/discovery.md`, "Constraints".

### D7. A pandas pin forced by the operating system
- **What happened:** Windows Application Control blocked a compiled file of pandas 3.1.1, so
  `import pandas` failed.
- **Why:** The package could not load on this machine.
- **What changed:** pandas was pinned to 2.3.3 in `requirements.txt`, and `pip check` reported no
  broken requirements.
- **Takeaway:** Pins record what actually runs, including the reasons for odd versions.
- **Source:** `docs/decisions.md`, 2026-11, row 9.

### D8. Real data has anomalies the key did not predict
- **What happened:** Some real Olist orders have a delivered date earlier than the carrier
  hand-over date. The hidden scoring truth called them fault-free, but they break a cleaning rule.
- **Why:** The cleaner is right to quarantine them; the scoring definition was incomplete.
- **What changed:** A new quality-bar row requires every one to be quarantined with the reason
  `DELIVERED_BEFORE_HANDOVER`, and they are excluded from two other checks. No pipeline rule changed.
- **Takeaway:** When the checker and the data disagree, say so and change the checker openly.
- **Source:** `docs/decisions.md`, 2026-11, row 10.

### D9. The stage rule must not peek at the final status
- **What happened:** The first stage rule checked "canceled" before "purchased after now", so an
  order not yet placed could be labelled CANCELED. That used a future fact.
- **Why:** The no-peeking rule applies to labels and stages, not only to features.
- **What changed:** "Purchased after now" is checked first. The known limit stays: Olist has no
  cancellation time, so CANCELED uses the final status for orders already purchased.
- **Takeaway:** Leakage hides in the order of two `if` lines.
- **Source:** `docs/decisions.md`, Session 2.2b; `docs/ontology.md`, "Stages".

### D10. The strict leakage-name check has no exceptions
- **What happened:** A feature name contained a forbidden token, and the first fix was an exception
  to the check.
- **Why:** An exception weakens a rule that exists to catch mistakes.
- **What changed:** The feature was renamed, and the strict check was restored with no exceptions.
- **Takeaway:** Rename the thing, do not loosen the rule.
- **Source:** `docs/decisions.md`, Session 2.2b.

### D11. Version 2 of the model is a disclosed, post-hoc change
- **What happened:** Two marketplace-wide features shifted strongly between the fitting period and
  the test period.
- **Why:** They describe the calendar, not the order. The owner decided to drop them before seeing
  any v2 test number.
- **What changed:** v2 is the model of record, and every document says it was chosen after looking
  at v1 results.
- **Takeaway:** Disclose the change that makes your results look better, and say when it was made.
- **Source:** `docs/decisions.md`, Session 2.3b (D1, D2); `docs/limits.md`, limit 8.

### D12. A fix was declared in advance, tested, and rejected
- **What happened:** Rolling recalibration was tried against drift and harmed the ranking. A second,
  simpler version (intercept only) was proposed.
- **Why:** An adoption rule was written before any v2 test result was seen.
- **What changed:** The second version failed the rule, so the static calibrator stayed. The
  negative result is kept in the reports.
- **Takeaway:** Write the pass mark first. Report the failure.
- **Source:** `docs/decisions.md`, Session 2.3b (D3, adoption rule); `docs/limits.md`, limit 9.

### D13. Costs are settings, shown at half and double
- **What happened:** The cost of a false alarm and of a missed late order are not facts in the data.
- **Why:** Hidden constants would hide the assumption.
- **What changed:** Costs live in `configs/ops_costs.toml`. Results are shown at half and double,
  and the report says in which of the nine combinations the model beats flagging nothing.
- **Takeaway:** A conclusion is trustworthy where it survives changed assumptions, and the report
  must say where it does not.
- **Source:** `docs/decisions.md`, Session 2.4; `docs/limits.md`, limit 2.

### D14. The audit log is protected by the database, not by good behaviour
- **What happened:** An append-only log can be weakened by a subtle SQLite behaviour: an
  `INSERT OR REPLACE` can delete a row without firing the delete trigger.
- **Why:** The log is only worth keeping if edits show.
- **What changed:** `recursive_triggers` is turned on for every connection, three triggers block
  update, delete and out-of-order insert, and a test covers the replace case.
- **Takeaway:** Test the bypass, not only the normal path.
- **Source:** `docs/decisions.md`, Session 3.1; `docs/safety_design.md`.

### D15. Nobody approves their own proposal, and refusals are logged first
- **What happened:** The approval flow needed rules that cannot be argued around.
- **Why:** Business rule 6.8. A dry run must never say "would succeed" when the real approval
  would refuse.
- **What changed:** Self-approval is refused for every role, including admin. The dry run and the
  real approval share one function. A refusal is written and committed before the error is raised,
  so rolling back cannot erase it.
- **Takeaway:** Share the code path, and log the refusal before you raise it.
- **Source:** `docs/decisions.md`, Session 3.2; `docs/safety_design.md`.

### D16. A small leak found while writing the docs, then fixed
- **What happened:** A tool field showed whether a stored probability or a live score was used,
  which revealed that an in-flight order later got a known outcome.
- **Why:** It was found while writing `docs/tools.md`, and it broke the as-of rule slightly.
- **What changed:** The field was removed from tool results. Probabilities and rankings were
  checked by hash before and after and did not change.
- **Takeaway:** Writing the documentation is a second review. Prove a fix changed nothing else.
- **Source:** `docs/decisions.md`, Session 3.3 and 3.3b.

### D17. The headline accuracy cannot be raised by hiding answers
- **What happened:** The assistant has a fallback message for answers it cannot verify.
- **Why:** If a fallback counted as correct, the safety net would raise the score by hiding
  answers.
- **What changed:** Strict accuracy counts a fallback as not correct, leaves provider errors out
  of the denominator and counts them separately, and is shown with a Wilson interval.
- **Takeaway:** Choose the metric so that gaming it is not possible.
- **Source:** `docs/decisions.md`, Session 4.1; `docs/glossary.md`.

### D18. The model wrapper sits outside the agent folder
- **What happened:** An existing test forbids provider names in every file of the agent package.
- **Why:** The wrapper must name the provider's library, and the test protects the agent layer.
- **What changed:** The wrapper lives in its own `src/opsbrain/llm/` folder, and the assistant never
  imports it: the caller hands the model in.
- **Takeaway:** Let the structure satisfy the rule instead of weakening the rule.
- **Source:** `docs/decisions.md`, Session 3.4; `docs/assistant.md`.

## What went wrong and what I changed

### L1. The first text-to-SQL result measured reply formatting
- **What happened:** The free-form SQL run (protocol `sql_v1`) accepted only a bare JSON reply. The
  model wrapped valid JSON in a code fence, and the reader counted that as a bad format. The
  committed report says: "Bad-format replies in total: 87".
- **Why:** Before running the second protocol on the free-tier quota, the owner ran a 3-call
  diagnostic. It showed valid `{"sql": ...}` objects inside a json code fence.
- **What changed:** A second protocol, `sql_v2`, accepts exactly one fenced JSON block and changes
  nothing else. The `sql_v1` results stay untouched as a documented finding. The `sql_v2` run is
  not yet recorded.
- **Takeaway:** Spend three calls to find out what you are measuring before spending sixty.
- **Source:** `docs/decisions.md`, Session 4.3c; `docs/sql_v2_note.md`; `docs/handoff.md`, section 4.

### L2. A curveball found a de-duplication gap
- **What happened:** In Curveball 1, version V2, all 25 changed rows went to quarantine and the row
  accounting closed. The results file also reports "rows whose order line is still in the clean
  table through another source row (an older or duplicate copy): 2".
- **Why:** The duplicate rule picks among rows that passed the checks, so when the latest row of an
  order line is quarantined, an older or identical copy becomes the clean row, and nothing links it
  to the quarantined one. Whether those copies were older versions or identical copies was not
  measured.
- **What changed:** Nothing in the pipeline. The finding is recorded as a known gap and is the first
  option in `docs/month2_roadmap.md`, because fixing it touches a business rule.
- **Takeaway:** A test that closes the books can still hide a cost. Record it, do not patch it
  quietly.
- **Source:** `docs/curveballs/curveball_1_results.md`; `docs/decisions.md`, Session 4.4a.

### L3. A fake-model report must never look like a result
- **What happened:** A dry run with a scripted fake model produces numbers shaped exactly like real
  results.
- **Why:** Such a report could be committed or quoted by mistake.
- **What changed:** Every run folder now has a marker file that records its mode. A dry report has a
  "do not cite" banner on line 2 and is never written to `reports/`. Resuming in the other mode is
  refused, and so is resuming with a different model, host or golden file.
- **Takeaway:** Make the wrong output impossible to mistake for the right one.
- **Source:** `docs/decisions.md`, Sessions 4.1b and 4.2a; `docs/runbook.md`, section 4.

### L4. Two test files cannot run in CI
- **What happened:** The CI machine is Linux and the project lives on drive D: of a Windows laptop.
  Two test files contain a drive C: refusal check that cannot pass on Linux.
- **Why:** On Linux, `C:/x` is just a relative folder name.
- **What changed:** Those two files stay out of the CI tier and are listed as Windows-only. No test
  was edited to make CI green, and `docs/ci.md` says a green build is not a model evaluation.
- **Takeaway:** Do not move a failing test out of the tier to go green. Say what the tier does not
  cover.
- **Source:** `docs/ci.md`, section 2; `docs/decisions.md`, Session 4.4c; `docs/month2_roadmap.md`,
  option 8.

### L5. Agents ran commands the owner had reserved
- **What happened:** Many session prompts used a controlled mode: the agent gives commands and the
  owner runs them. In several sessions the agent ran commands anyway, sometimes chained, sometimes
  before reading the rules, and once it ran two pointless `echo` calls.
- **Why:** The owner also said "run it yourself" in some sessions to spare the laptop, which made
  the rule unclear.
- **What changed:** Each session lists its deviations in `docs/decisions.md`. In the latest session
  prompts the rule is stricter: a later message changes it only if it quotes the rule.
- **Takeaway:** A rule that is sometimes relaxed needs a written way to relax it, and an honest
  list of the times it was.
- **Source:** `docs/decisions.md`, the "Commands" rows of Sessions 4.2d, 4.3a, 4.3b, 4.4a, 4.4b,
  4.4c, 4.3c, 5.1 and 5.3.

### L6. A word scan matched the inside of another word
- **What happened:** The first version of the overclaim scan for the handoff docs flagged one of
  its banned words when it appeared inside the word "approves".
- **Why:** It searched for plain text instead of whole words.
- **What changed:** The scan was changed to whole-word matching in the new test file, and no
  existing test was touched.
- **Takeaway:** A scan that cries wolf teaches people to ignore it.
- **Source:** `docs/decisions.md`, Session 5.3.
