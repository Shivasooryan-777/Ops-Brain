# Curveball 2: "Also track return risk" (Session 4.4b)

## What the customer asked

Midway through the project the customer added a requirement: *"Also track return risk."* The
question for this curveball is not whether we can predict returns, but how large a change the
business map (the ontology) needs to take the new requirement in, measured by code.

## What we did

1. Before any production edit, `scripts/run_curveball_2.py --snapshot-before` stored a manifest
   (path, sha256, line count) and a byte copy of every file under src, scripts, tests, docs and
   configs in data/tmp/curveball2 (git-ignored). No git was used.
2. We added one label to the ontology: `return_risk_proxy(order, shipment, clock)` in
   `src/opsbrain/ontology/return_risk.py`, a proxy for return risk, not a return (definition
   below and in docs/return_risk_definition.md), and appended a section to docs/ontology.md.
3. We added one test file for the label and for the unchanged actions.
4. `--snapshot-after` took the second snapshot, and `--report` compared the two and wrote
   docs/curveballs/curveball_2_results.md.

No model, feature, prediction, data table, typed tool, action, agent code or store code was
changed, and no existing test was edited (see the measured lines below).

## The measured footprint

Quoted word for word from docs/curveballs/curveball_2_results.md (a test checks this):

- Files in the before snapshot: 270
- Files in the after snapshot: 272
- Files added: 2
- Files changed: 1
- Files removed: 0
- Files unchanged: 269
- Lines added in changed files: 13
- Lines removed in changed files: 0
- Lines in added files: 329
- Protected-area changes: no (0 files)
- Existing scripts changed: 0

The added and changed files are listed by path in the results file.

What the measurement covers: the two snapshots bracket the label, its test file and the
docs/ontology.md section. The footprint tool, its run script and its first test file were written
BEFORE the first snapshot, so they count as unchanged. This write-up, the definition doc, the
results file and the decisions.md entries were written AFTER the second snapshot, so they are not
in the totals.

## What did NOT change

Files added, changed or removed in each protected area (quoted from the results file):

- src/opsbrain/agent/: 0
- src/opsbrain/model/: 0
- src/opsbrain/clean/: 0
- src/opsbrain/legacy/: 0
- src/opsbrain/ingest/: 0
- src/opsbrain/eval/: 0
- src/opsbrain/experiments/: 0
- src/opsbrain/store/: 0
- src/opsbrain/llm/: 0
- tests/ (existing files): 0

`src/opsbrain/ontology/objects.py` (the Order object) and `src/opsbrain/ontology/actions.py` (the
four actions) are not in the changed list of the results file. A test compares each of the four
action definitions with a hand-copied expected definition, and the existing ontology, proposal,
approval, permission and workflow tests were run unchanged.

## What the proxy is, and what it is not

- **It is** `return_risk_proxy`: True only when the order is in the CANCELED stage at the pretend
  now (final status canceled or unavailable, purchased on or before now) and its approval time
  has happened by now. In plain words: the payment was confirmed but the order never completed.
- **It is** a label (an outcome), never an input to a decision about an in-flight order.
- **It is not** a return. A real return happens after delivery, and Olist has no returns field.
- **It is not** time-stamped: Olist has no cancellation time, so the final status is used (the
  same accepted limit as the CANCELED stage). Canceled orders with a delivered date, recorded in
  Session 1.1, are a documented limit.

## Finding: a new action cannot be absorbed by the ontology alone

The spec allowed one new typed action (for example `flag_return_risk`). Reading the registry and
the tests showed that adding one would reach outside the ontology. It was not built, so these are
findings from reading the code and tests, not footprint numbers:

- **B1.** An existing test asserts the exact set of four action names.
- **B2.** An existing test reads a hand-written dict of four allowed stages (KeyError for a fifth).
- **B3.** The approval tests build their stale-proposal cases at import time from a four-entry
  dict in `tests/support_workflow.py`, so the whole module would fail to collect.
- **B4.** The proposal tests loop over every action and read the same dict.
- **B5.** The `store` approval code writes one `order_overlay` field per action, so a new action
  needs a `store` change and probably an app-database schema change.
- **B6.** The agent's `propose_action` tool takes its action list from the registry, so the model's
  tool surface would change without an agent file being edited; its description text names four.
- **B7.** Business rule 6.5 lists exactly which actions are allowed at each stage; a new action is
  an owner decision on a business rule.

## What a real return-risk model would need (Month 2 options only)

- A real outcome: a returns or refunds feed with a timestamp. The proxy mostly marks orders that
  get canceled, which is a different question.
- Inputs known at the checkpoint (no-peeking rule 6.4), a time-based split, calibration, and cost
  settings in a config file, as for the late model.
- If an action is wanted: an owner decision on rule 6.5 (B7), the `store` effect and overlay field
  (B5), the test updates (B1 to B4) and an accepted tool-surface change (B6).
- Optionally a read-only typed tool that counts proxy cases as of the pretend clock, with the
  limits above as its caveat.

## Interview-ready paragraph

"Midway through, the customer asked us to also track return risk. Olist has no returns, so we
defined an honest proxy, `return_risk_proxy`, which marks orders whose payment was approved but
which were then canceled, and we call it a proxy everywhere. We added it as one label in the
ontology, with no change to the model, the data, the tools, the agent or any existing test, and we
measured the change with a before/after hash manifest instead of trusting our own description; the
numbers are in the results file. We also found, by reading the code, that adding a new action
would not stay inside the ontology: it touches a business rule, the approval store, several tests
and the assistant's tool list, so we wrote that down as a Month 2 decision instead of forcing it
in."
