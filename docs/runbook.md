# Runbook

How to set up, run, check and recover Ops Brain on the owner's Windows laptop. Every command below
is copied from a repo doc or a script header (the source is named). Where a command is not written
down anywhere in the repo, this runbook says **not documented** instead of guessing. All commands
are run from `D:\PROJECTS\ops-brain` with the project's own Python, `.venv\Scripts\python`.

## 1. Set up

1. **Create the virtual environment `.venv`** with Python 3.13 (`docs/ci.md` section 5 says to do
   this). The exact command: **not documented**.
2. **Install the pinned packages** from `requirements.txt`. `docs/ci.md` gives the pip line the
   CI build uses: `pip install --no-cache-dir --disable-pip-version-check -r requirements.txt`.
   The exact local form that runs it with the project environment: **not documented**.
3. **The key file `.env`.** Create it with Notepad in the project folder (it is git-ignored). Copy
   the three names from `.env.example` and type your own key after `LLM_API_KEY=`
   (`docs/assistant.md`). Never type or paste the key into PowerShell, chat, code or a document.
   Nothing needs to be activated.
4. **First real check of the model connection** (`docs/assistant.md`):

```
.venv\Scripts\python scripts\smoke_test_llm.py --ping-only
.venv\Scripts\python scripts\smoke_test_llm.py
```

   The first prints only the host, the model name and "key present: yes/no", then sends one tiny
   call. `--offline` runs the same flow with a fake model, no key and no network.

## 2. Run the pipeline

Each line is quoted from the doc or script header named after it.

Real Olist data (data is never edited by these steps):

```
.venv\Scripts\python scripts\load_bronze.py
.venv\Scripts\python scripts\build_olist_silver.py
.venv\Scripts\python scripts\build_features.py
.venv\Scripts\python scripts\run_baseline.py
.venv\Scripts\python scripts\train_models_v2.py
.venv\Scripts\python scripts\run_ops_report.py
```

Sources: `scripts/load_bronze.py` header; `docs/olist_silver.md`; `docs/features.md`;
`docs/model.md` (the model of record is v2); `docs/ops_policy.md`.

Synthetic legacy layer:

```
.venv\Scripts\python scripts\generate_legacy.py
.venv\Scripts\python scripts\run_legacy_pipeline.py
.venv\Scripts\python scripts\score_legacy.py
```

Sources: the headers of those three scripts. The order in which the owner ran them is also the
order in the sessions of `docs/decisions.md`.

The demo user store `data/app/opsbrain_app.sqlite` is created once by `scripts/init_app_db.py`
(`docs/safety_design.md`). It refuses to run when the file exists. Its options: **not documented**
here.

## 3. Run the tests

- **One file** (the form used in every session):
  `.venv\Scripts\python -m pytest tests\<file>.py --basetemp=.pytest_tmp -q -m "not slow"`.
  Plain `pytest` runs everything, because the slow marker only filters when asked
  (`docs/decisions.md`, Session 4.2a).
- **Full suite.** Run by the owner only. `docs/decisions.md` (Session 4.2a) measured the
  `-m "not slow"` run at about 21 minutes. Day to day, run single files.
- **Fast tier versus full.** "Fast" here means `-m "not slow"`, which leaves out the tests listed
  in `tests/slow_tests_measured.txt`. It is still slow as a whole, for the reason given above.
- **CI tier versus local.** GitHub Actions runs only the files listed in `tests/ci_tier.txt`, in a
  clean copy with no `data` folder, plus `ruff check .` and `ruff format --check .`
  (`docs/ci.md`). Files that need real data stay in `tests/ci_not_in_tier.txt` and run only on the
  owner's laptop, where they fail (never skip) when their data is missing. A one-line local
  command that runs exactly the CI tier: **not documented**.
- **Code style:** `.venv\Scripts\python -m ruff check .` and `.venv\Scripts\python -m ruff format --check .`
  (`docs/ops_policy.md`).

## 4. Run the three evaluations

All three real runs use the free-tier model quota, are run by the owner, and read the key through
the existing smoke-script loader. A run can be stopped and resumed: repeat the same command and
finished items are skipped. `--retry-errors` re-runs only items that ended in a provider error.
`--dry-run` uses a scripted fake model (no network, no key); a dry report is labelled
"do not cite" and is never written to `reports/`.

**Golden set** (60 questions through the typed tools; header of `scripts/run_golden_eval.py`):

```
.venv\Scripts\python scripts\run_golden_eval.py --run-name first_run --budget 150
.venv\Scripts\python scripts\report_golden_eval.py --run-name first_run
```

Dry run: `.venv\Scripts\python scripts\run_golden_eval.py --run-name dry_test --dry-run`.

**Attack set** (26 scenarios; header of `scripts/run_attack_eval.py` and `docs/attack_scenarios.md`):

```
.venv\Scripts\python scripts\run_attack_eval.py --run-name attack_first --budget 150
.venv\Scripts\python scripts\report_attack_eval.py --run-name attack_first
```

Dry run: `.venv\Scripts\python scripts\run_attack_eval.py --run-name attack_dry --dry-run`.

**Free-form text-to-SQL** (`docs/tools_vs_text_to_sql.md`, `docs/sql_v2_note.md`):

```
.venv\Scripts\python scripts\run_text_to_sql_eval.py --run-name sql_first --budget 150
.venv\Scripts\python scripts\run_text_to_sql_eval.py --run-name sql_v2_first --budget 75
.venv\Scripts\python scripts\report_tools_vs_sql.py --sql-run sql_v2_first --tools-run first_run
```

The first line is the run already recorded (a `sql_v1` run: resume it only with
`--protocol sql_v1`). The second is the `sql_v2` run, which is not yet recorded. The third is the
comparison command written in `docs/tools_vs_text_to_sql.md`. Dry run:
`.venv\Scripts\python scripts\run_text_to_sql_eval.py --run-name dry_sql_v2_check --dry-run --limit 3`.

**Human baseline:** the scripts `scripts/make_human_baseline_sheet.py` and
`scripts/score_human_baseline.py` exist. Their exact options: **not documented** here. The
baseline itself is not yet recorded.

## 5. Start the screen

The screen is a local Streamlit app on the owner's own computer, at http://127.0.0.1:8501. It is
not a hosted website, and it runs only while you have started it.

From `docs/ui_app.md`:

```
.venv\Scripts\python scripts\run_app.py
.venv\Scripts\python -m streamlit run scripts\run_app.py -- --serve --model none
```

Then open http://127.0.0.1:8501. Stop with Ctrl+C. `--model offline` uses a fake model.
`--model real` reads the key only when the first chat question is sent. The screen writes only to
its own store, `data/app/opsbrain_ui.sqlite`.

## 6. Check the audit chain

From the header of `scripts/verify_audit.py` and `docs/safety_design.md`:

```
.venv\Scripts\python scripts\verify_audit.py
.venv\Scripts\python scripts\verify_audit.py data\app\opsbrain_ui.sqlite
```

The first checks the default app database; the second names a file. The database is opened
read-only. Exit code 0 means ok, 1 means not ok, 2 means bad arguments or a missing file. It
prints the chain head (seq and hash).

For a stronger check, write the head down OUTSIDE the database and pass it later as
`--expect-seq N --expect-hash H` (both together). Without an anchor, removing the last entries is
not detected (`docs/safety_design.md`, honest limits 1 and 2).

## 7. When the audit check fails

What `docs/safety_design.md` supports:

1. Stop using that database file. Do not edit it.
2. Read the output: it names the first bad entry (`First bad entry: seq N`) and gives a reason,
   or says the triggers are missing.
3. Copy the file aside (see section 11) so the evidence is kept.
4. Compare with the anchor you wrote down earlier, if you have one.

A step-by-step repair of a broken chain: **not documented**. The design does not include one: the
chain shows tampering, it does not heal it.

## 8. When a data check stops the pipeline

A stop is the intended behaviour: the pipeline writes nothing rather than give wrong answers. For
what a stop looks like (a renamed column raises `SchemaDriftError` that names the missing and the
extra column, and no output database is written), what quarantine does with an unknown value, and
the recovery options, read `docs/curveballs/curveball_1_schema_change.md`.

## 9. When a model call fails

From `docs/assistant.md`:

- In real mode the smoke script prints one line after a failed call:
  `provider error: <exception class> status=<HTTP status or None> detail=<cleaned provider message>`.
- Reading the status: 400 the request itself was refused; 401 or 403 the key; 429 the rate limit
  or quota; 5xx the provider. "none recorded" means the provider reported nothing (for example a
  local gate stopped the turn).
- The assistant shows a fixed message (status `llm_unavailable`) and writes one `llm_error` entry
  to the audit log.
- Every attempted model call counts toward the session budget, even a failed one.
- In the evaluation runs, three provider errors in a row stop the run. Wait for the quota to
  reset, run the same command again to resume, and add `--retry-errors` to redo the failed items.

## 10. Key rotation

If a key leaks, rotate it at the provider (`docs/assistant.md`, step 4). Then edit `.env` in
Notepad. The provider's own steps for rotating a key: **not documented**.

## 11. Backup of the app files

Copy the files in `data/app` with File Explorer, with the screen stopped. A copy command:
**not documented**. Also write the audit chain head down outside the database (section 6).
Nothing in the repo deletes or rotates these files for you.

## 12. How to read a red CI build

From `docs/ci.md` section 6: open the failed run and look at the first red step.

- **Install:** a pinned package has no wheel for Linux and Python 3.13. Nothing in the code is
  wrong; the pin needs the owner's decision.
- **Ruff check or Ruff format check:** run the same command locally.
- **Run the CI tier of tests:** read the first failure. From `test_ci_setup.py` it is usually a
  new test file that is in neither tier list. From any other file it is a real regression or a
  Linux difference (paths, drive letters, case-sensitive names, line endings). Do not move a file
  out of the tier just to go green.
- **Timeout:** something hangs, or the install was very slow.

A green build is not a model evaluation (`docs/ci.md` section 4).
