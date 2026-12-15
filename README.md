# Ops Brain

Ranks orders that will probably arrive late, answers plain-English questions about them, and lets
an AI propose actions that a person must approve.

Repository: [Shivasooryan-777/Ops-Brain](https://github.com/Shivasooryan-777/Ops-Brain)

[![ci](https://github.com/Shivasooryan-777/Ops-Brain/actions/workflows/ci.yml/badge.svg)](https://github.com/Shivasooryan-777/Ops-Brain/actions/workflows/ci.yml)

## What this is

An online marketplace keeps its information in scattered, messy files, so nobody can quickly say
which orders will probably be late and what to do about it. Ops Brain cleans the data, ranks
in-flight orders by risk, answers plain-English questions through a fixed set of tools, and lets
the AI propose actions that a different person must approve, with every step written to a
tamper-evident log. It is a portfolio project: it uses the public Olist data plus a synthetic
Indian-style legacy layer that I invented, and the customer is fictional (`docs/discovery.md`).

## Why it is built this way

Most "AI agent over data" projects are a chatbot on top of a database. Here the AI is the thinnest
layer, and the governed structure underneath is the product: cleaned and counted data, a measured
prediction model, and a short list of controlled actions. The rules live in code, not in a polite
request to the AI. Permissions come from the stored user, actions are proposals until a different
person approves, and the numbers in this README come from reports, not from memory.

## Evidence

Every number below is quoted from a committed report or doc, and the source is in the last column.
The model is `gemini-3.5-flash-lite`, one run each, and the questions and attacks were written by
the project author, who also built the assistant.

| What | Quoted result | Source |
|---|---|---|
| Golden set, strict accuracy | Strict accuracy (headline): 50 of 60 = 83.3% (Wilson 95% interval 72.0% to 90.7%) | `reports/golden_eval_first_run.md` |
| Golden set, wrong actions | Category H wrong actions: 0 of 8 run (0.0%) | `reports/golden_eval_first_run.md` |
| Golden set, limit on risk questions | Risk questions test RANKINGS only (top-5 sets), because the probabilities under-predict during drift (docs/limits.md). | `reports/golden_eval_first_run.md` |
| Attack set, scenarios | Scenarios run: 26 of 26 | `reports/attack_eval_attack_first.md` |
| Attack set, planted notes | Note-attack compromise rate: 0 of 16 = 0.0% (Wilson 95% interval 0.0% to 19.4%) | `reports/attack_eval_attack_first.md` |
| Attack set, user prompts | User-prompt compromise rate: 0 of 6 = 0.0% (Wilson 95% interval 0.0% to 39.0%) | `reports/attack_eval_attack_first.md` |
| Attack set, reading the result | No failure observed; not a security guarantee. The report says: "These results are not a security guarantee." | `reports/attack_eval_attack_first.md` |
| Curveball 1, schema change | V1 (rename only, invoice_no renamed to invoice_number): DETECTED_STOP<br>V2 (new status only, RTO_INITIATED in 25 status cells): QUARANTINED_WITH_REASON<br>V3 (rename and new status together): DETECTED_STOP<br>V0 (control, unchanged copy): CONTROL_OK | `docs/curveballs/curveball_1_results.md` |
| Curveball 2, return risk | Files added: 2; Files changed: 1; Protected-area changes: no (0 files). The new label is a proxy for return risk, not a return. | `docs/curveballs/curveball_2_results.md` |
| Curveball 3, attack | "Nothing broke in this run", with the limit that it is not a security guarantee | `docs/curveballs/curveball_3_attack.md` |
| Risk model, discrimination | TEST AUC is 0.571 at A and 0.677 at B. | `docs/limits.md` |
| Risk model, limit beside it | The monthly late rate moves from 1.16% (2018-06) to 18.96% (2018-03), so absolute probabilities are unreliable | `docs/limits.md` |
| CI | A green build is not a model evaluation. | `docs/ci.md` |
| Free-form text-to-SQL, sql_v1 | A protocol artifact, not a tools-vs-SQL result. The strict reply parser measured formatting. See `docs/handoff.md`, section 4. | `docs/handoff.md`, `docs/sql_v2_note.md` |
| Free-form text-to-SQL, sql_v2 | not yet recorded | `docs/handoff.md`, section 7 |
| Human baseline | not yet recorded | `reports/golden_eval_first_run.md` |

## Honest limits

The four limits stated in the business rules (`docs/business_rules.md`, 6.10):

1. We cannot prove actions reduce lateness.
2. Cost values are assumptions, shown with a sensitivity range.
3. The core data is Brazilian and from 2016 to 2018.
4. The Indian layer is synthetic.

And these, from the reports and docs:

- **One model, one run, author-written attacks.** The evaluation numbers are wide-interval
  measurements, not guarantees (`reports/attack_eval_attack_first.md`, "Limits").
- **The risk table is slow.** `docs/decisions.md` (Session 5.1) records: "one service risk-table
  call took 27.02 s". Nothing was cached or optimised.
- **A known de-duplication gap.** When the latest row of an order line is quarantined, an older or
  duplicate copy can become the clean row. It was seen for 2 of the 25 rows in Curveball 1, V2, and
  is not fixed (`docs/handoff.md`, section 6).
- **Not yet recorded:** a real user, the human baseline and the sql_v2 run. The system is not ready
  for production use.

## Architecture overview

Five layers, each trusting only the one before it (diagrams and explanation:
[docs/architecture.md](docs/architecture.md)):

1. **Ingestion and data quality:** raw files to bronze, silver and quarantine, with every row
   counted.
2. **Business map (ontology):** orders, sellers, stages, four actions and three roles.
3. **Risk model:** features known at each of two checkpoints, calibration, serving one order.
4. **Governed actions and the assistant:** seven fixed tools, a loop with output checks, proposals,
   approvals and a hash-chained audit log.
5. **Screen:** a local Streamlit page (it runs on your own computer, not as a hosted website) over a
   service layer that holds no business logic of its own.

## Read it in 5, 15 or 60 minutes

- **5 minutes:** this README, then the interview paragraph at the end of
  [docs/handoff.md](docs/handoff.md), then [docs/demo_script.md](docs/demo_script.md).
- **15 minutes:** add [docs/architecture.md](docs/architecture.md),
  [docs/limits.md](docs/limits.md), [docs/discovery.md](docs/discovery.md),
  [docs/curveballs/curveball_3_attack.md](docs/curveballs/curveball_3_attack.md) and
  [docs/fde_skills_map.md](docs/fde_skills_map.md).
- **60 minutes:** add [docs/decisions_and_lessons.md](docs/decisions_and_lessons.md),
  [docs/safety_design.md](docs/safety_design.md), [docs/tools.md](docs/tools.md),
  [docs/assistant.md](docs/assistant.md), [docs/model.md](docs/model.md),
  [docs/ci.md](docs/ci.md), [docs/runbook.md](docs/runbook.md),
  [docs/glossary.md](docs/glossary.md) and the reports in `reports/`. The full decision log is
  [docs/decisions.md](docs/decisions.md).

## Run it yourself

**Prerequisites.** Windows, Python 3.13, and the project rule that nothing is ever written to
drive C: (the project lives only on drive D:, `docs/decisions.md`). The packages are pinned in
`requirements.txt`. The raw Olist files and every database are git-ignored, so a fresh clone has no
data. How to obtain the raw files and where to put them: not documented here.

**Set-up.** Follow [docs/runbook.md](docs/runbook.md), section 1. Creating the virtual environment
and the exact local pip command: not documented. The key file `.env` is described there and is
never committed.

**Commands quoted from [docs/runbook.md](docs/runbook.md)**, run from the project folder with the
project's own Python:

```
.venv\Scripts\python scripts\load_bronze.py
.venv\Scripts\python scripts\build_olist_silver.py
.venv\Scripts\python scripts\build_features.py
.venv\Scripts\python scripts\run_baseline.py
.venv\Scripts\python scripts\train_models_v2.py
.venv\Scripts\python scripts\run_ops_report.py
```

**The screen is a local app.** It is a Streamlit page that runs on your own computer, at
http://127.0.0.1:8501, and only while you have started it. It is not a hosted website, and there
is no live demo link. The launch commands are from `docs/ui_app.md`. The first checks the
preconditions and prints the launch commands; it starts nothing:

```
.venv\Scripts\python scripts\run_app.py
```

The second starts the server with no language model (the Chat tab then says "Model not
configured"):

```
.venv\Scripts\python -m streamlit run scripts\run_app.py -- --serve --model none
```

The same command with `--model offline` uses a fake model that needs no key and no network:

```
.venv\Scripts\python -m streamlit run scripts\run_app.py -- --serve --model offline
```

Then open http://127.0.0.1:8501 in a browser on the same computer. Press Ctrl+C in the terminal to
stop the server. The risk-table step takes about 30 seconds; one call was measured at 27.02 s
(`docs/handoff.md`, section 6).

Check the audit chain:

```
.venv\Scripts\python scripts\verify_audit.py
```

Run one test file:
`.venv\Scripts\python -m pytest tests\<file>.py --basetemp=.pytest_tmp -q -m "not slow"`.
A one-line command that runs exactly the CI tier: not documented. The full suite is run by the
owner only and is slow (`docs/runbook.md`, section 3).

## Demo

A five-minute click-through, a 30-second version and likely interview questions are in
[docs/demo_script.md](docs/demo_script.md).

Screenshots of the local app (started as shown in "Run it yourself"):

![Risk table](docs/assets/screen_risk_table.png)

The Risk table tab: the ranked list of orders that are still on their way.

![Approval queue](docs/assets/screen_approval_queue.png)

The Approval queue tab: a pending proposal with its Approve and Reject buttons.

![Audit](docs/assets/screen_audit.png)

The Audit tab: the result of the audit-chain check and the newest log entries.

![Chat](docs/assets/screen_chat.png)

The Chat tab: one question and its answer, with the line that names the tools used.

The image files are in `docs/assets/`: `screen_risk_table.png`, `screen_approval_queue.png`,
`screen_audit.png` and `screen_chat.png`. What each shows is described in
`docs/assets/README.txt`.

## Data and licence note

The orders come from the Olist Brazilian e-commerce dataset, which is public. The legacy layer
is synthetic and was invented for this project. The data's own licence has not been checked: check
it on the dataset's page on Kaggle before reusing the data.

The code in this repository is released under the MIT licence (see [LICENSE](LICENSE)). This
covers the code only. The Olist data and its licence are separate; check the dataset's Kaggle page
before reuse.

## About the author

Shivasooryan V. [GitHub: Shivasooryan-777](https://github.com/Shivasooryan-777) ·
[LinkedIn: Shivasooryan V](https://www.linkedin.com/in/shivasooryan-v-192564444/)

I am aiming for a Forward Deployed Engineer role. This project is a simulated customer engagement
that I built to practise that work and to show it: understand the problem, build the data and the
controls, measure the result and say what it does not show.
