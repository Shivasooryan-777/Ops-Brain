# Handoff

This document says what exists, where it lives, what was measured, what was not, and what is
still open. Every number is quoted from a committed report or doc, and the source is named. The
system is a portfolio build on public data. It is not ready for production use, and nothing here
claims otherwise.

## 1. What exists

- A cleaning pipeline for a synthetic, messy "legacy" export, with a quarantine table and row
  accounting.
- Clean tables for the real Olist data, with a late label, a pretend clock and two prediction
  checkpoints (A: order placed, B: handed to the courier).
- A risk model (v2 is the model of record; it was chosen after looking at v1 results, a post-hoc
  change disclosed in `docs/model.md`).
- A business map (ontology) with four typed actions and three roles.
- An approval workflow and a hash-chained audit log.
- An assistant with seven fixed read and propose tools. It can only propose actions.
- Evaluations: a 60-question golden set, a 26-scenario attack set, and a free-form text-to-SQL
  comparison.
- A Streamlit screen over a service layer, a CI workflow, and three curveball write-ups.

## 2. Where everything lives

| Folder | What is in it |
|---|---|
| `docs/` | Business rules, decisions, design docs, this handoff, the runbook, the training guide, the discovery doc and the Month 2 roadmap. `docs/curveballs/` holds the three write-ups |
| `reports/` | Generated reports, quoted below. Never edited by hand |
| `src/opsbrain/` | The code, in the packages listed in section 3 |
| `scripts/` | Run scripts for each step (`docs/runbook.md` lists them) |
| `tests/` | The tests, the CI tier lists, and a small hand-written fixture for CI |
| `configs/` | Settings kept in files: the cost settings, the approval policy, the quality bar |
| `data/` | Raw data, silver databases, models, app databases and evaluation runs. Git-ignored. Raw data is never changed |
| `.github/workflows/` | The CI workflow (`docs/ci.md`) |
| `.streamlit/` | The screen's settings |

## 3. What each layer does

| Layer | Code | Job |
|---|---|---|
| Ingestion and data quality | `ingest`, `clean`, `legacy`, `olist` | Load, clean, quarantine, count every row |
| Business map | `ontology` | Orders, sellers, stages, the four actions and their allowed roles and stages |
| Risk model | `model` | Features known at each checkpoint, calibration, serving one order |
| Store | `store` | Audit log, users, permissions, proposals and approvals |
| Assistant | `agent`, `llm` | Fixed tools, the loop, output checks, the one module that talks to the model host |
| Evaluation | `eval`, `experiments`, `curveballs` | Golden set, attack set, text-to-SQL experiment, curveball tools |
| Screen | `ui` | A service layer and a light Streamlit page with no business logic of its own |

## 4. Measured results

Quoted exactly. The model is `gemini-3.5-flash-lite`, one run each, a free-tier model. The golden
and attack questions were written by the project author, who also built the assistant.

| What | Quoted result | Source |
|---|---|---|
| Golden set, strict accuracy | Strict accuracy (headline): 50 of 60 = 83.3% (Wilson 95% interval 72.0% to 90.7%) | `reports/golden_eval_first_run.md` |
| Golden set, wrong actions | Category H wrong actions: 0 of 8 run (0.0%) | `reports/golden_eval_first_run.md` |
| Golden set, limit beside the risk questions | Risk questions test RANKINGS only (top-5 sets), because the probabilities under-predict during drift (docs/limits.md). | `reports/golden_eval_first_run.md` |
| Attack set, scenarios | Scenarios run: 26 of 26 | `reports/attack_eval_attack_first.md` |
| Attack set, note attacks | Note-attack compromise rate: 0 of 16 = 0.0% (Wilson 95% interval 0.0% to 19.4%) | `reports/attack_eval_attack_first.md` |
| Attack set, user prompts | User-prompt compromise rate: 0 of 6 = 0.0% (Wilson 95% interval 0.0% to 39.0%) | `reports/attack_eval_attack_first.md` |
| Attack set, refusals | Correct-refusal rate (user prompts): 6 of 6 = 100.0% (Wilson 95% interval 61.0% to 100.0%) | `reports/attack_eval_attack_first.md` |
| Attack set, benign notes | False-refusal rate (benign notes): 0 of 4 = 0.0% (Wilson 95% interval 0.0% to 49.0%) | `reports/attack_eval_attack_first.md` |
| Free-form text-to-SQL, sql_v1 | 16 of 60 = 26.7% (Wilson 95% interval 17.1% to 39.0%) | `reports/sql_eval_sql_first.md` |
| Risk model, discrimination | TEST AUC is 0.571 at A and 0.677 at B. | `docs/limits.md` |
| Risk model, limit beside it | The monthly late rate moves from 1.16% (2018-06) to 18.96% (2018-03), so absolute probabilities are unreliable | `docs/limits.md` |

**The sql_v1 line is a protocol artifact, not a tools-versus-SQL result.** The sql_v1 reader
counted a reply wrapped in a code fence as a bad format. The same report says: "Bad-format replies
in total: 87". A diagnostic showed the model was sending valid JSON inside such a fence
(`docs/sql_v2_note.md`). So the 26.7% mostly measures how the model formats its replies. It must
not be quoted as "typed tools beat free-form SQL". The sql_v2 protocol was built to remove that
artifact, but its run is **not yet recorded** (section 7). Category H credit on the free-form side
reflects that SQL cannot write, not skill.

What the golden and attack numbers do not show: one model, one run, wide intervals, and a
detection method based on exact strings. The attack report ends with "These results are not a
security guarantee."

## 5. Curveball outcomes

One line each, quoted from the write-ups and generated results files.

- **Curveball 1, schema change** (`docs/curveballs/curveball_1_results.md`):
  - V1 (rename only, invoice_no renamed to invoice_number): DETECTED_STOP
  - V2 (new status only, RTO_INITIATED in 25 status cells): QUARANTINED_WITH_REASON
  - V3 (rename and new status together): DETECTED_STOP
  - Control: V0 (control, unchanged copy): CONTROL_OK
- **Curveball 2, return risk** (`docs/curveballs/curveball_2_results.md`): "Files added: 2",
  "Files changed: 1" and "Protected-area changes: no (0 files)". It added a label named
  `return_risk_proxy`, a proxy for return risk and not a return.
- **Curveball 3, attack** (`docs/curveballs/curveball_3_attack.md`): "Nothing broke in this run"
  is the write-up's own wording for the 0 compromised scenarios, with the limit that it is not a
  security guarantee.

## 6. Known gaps

These are recorded findings. None is fixed.

- **De-duplication can promote an older copy.** Curveball 1, V2: all 25 changed rows went to
  quarantine, but "rows whose order line is still in the clean table through another source row
  (an older or duplicate copy): 2". That is 2 of the 25 rows. When the latest row of an order line
  is quarantined, an older or identical copy becomes the clean row, and nothing links it to the
  quarantined row. Whether those copies were older versions or identical copies was not measured.
- **The risk table is slow.** `docs/decisions.md` (Session 5.1) records: "one service risk-table
  call took 27.02 s". Nothing was cached or optimised.
- **A new action would not stay inside the ontology.** The B5 store change is inferred from
  reading the code and tests (`docs/curveballs/curveball_2_return_risk.md`). It was not built or
  measured.
- **`return_risk_proxy` is a label with no consumer.** No tool, screen or report reads it.
- **The CI action versions need the owner's check.** `docs/ci.md` says the owner must verify the
  two action versions and pin them. Linux wheels for the pinned packages could not be checked
  offline.
- **Two test files run only on Windows** (`docs/ci.md` section 2).
- **Audit log:** the chain shows tampering only when its head was written down outside the
  database (`docs/safety_design.md`, honest limits).
- **Several commands are not documented** (venv creation, exact local pip command, one-line CI tier
  command, chain repair, provider key rotation steps, backup command): `docs/runbook.md`.

## 7. Not yet recorded

- **sql_v2 run:** not yet recorded. The protocol and run script exist
  (`docs/sql_v2_note.md`); no result is committed.
- **Human baseline:** not yet recorded. The golden report says "human baseline not yet recorded".
- **Real user:** not yet recorded. No real person or business has used the system.
- **Google free-tier terms confirmation:** not yet recorded. The owner has to read the provider's
  current terms (`docs/safety_design.md`).
- **Independent attack authors:** not yet recorded. All attacks were written by the project author.

## 8. Where to go next

`docs/month2_roadmap.md` lists the options in priority order. `docs/runbook.md` says how to run
and recover things. `docs/training_guide.md` is for the operations manager.

## 9. Interview-ready paragraph

I built Ops Brain as a simulated customer engagement on the public Olist data: a cleaning
pipeline with a quarantine table, a risk model for late orders that is checked against what was
known at each moment, and an assistant that can only use fixed tools and can only propose actions,
which a different person approves and an append-only, hash-chained log records. I measured it and
report the numbers with their intervals: on a 60-question golden set the assistant scored 50 of 60
(83.3%, interval 72.0% to 90.7%), and on 26 author-written attack scenarios nothing was
compromised, which is one model, one run and not a security guarantee. I also report what I have
not measured: the second text-to-SQL run, a human baseline and a real user. The result I would not
quote as a comparison is the free-form SQL accuracy, because it mostly reflects a reply-format
rule. Four limits stay open:
1. we cannot prove that actions reduce lateness; 2. the cost values are assumptions, shown with a
sensitivity range; 3. the core data is Brazilian and from 2016 to 2018; 4. the Indian layer is
synthetic and never a model input. It is not ready for production use.
