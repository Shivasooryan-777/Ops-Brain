# Continuous integration (CI): what it runs, and what it does not

Session 4.4c. The workflow is `.github/workflows/ci.yml`. It runs on every push and every pull
request, in a fresh copy of the repository on a Linux machine. That copy has **no `data/`
folder**: no raw files, no silver databases, no models, no golden or attack files, no app
databases. CI is a quick safety net. **The owner's full local test run before each commit
remains the real gate.**

## 1. What CI runs, and why

The steps, in order (the order is checked by `tests/test_ci_setup.py`):

1. Check out the repository (no stored credentials: `persist-credentials: false`).
2. Set up Python 3.13.
3. Install the pinned packages: `pip install --no-cache-dir --disable-pip-version-check -r requirements.txt`.
4. `ruff check .` (lint).
5. `ruff format --check .` (formatting; it changes nothing).
6. pytest on exactly the files listed in `tests/ci_tier.txt`, with `-q -rs --basetemp=.pytest_tmp`.
   No `-m`, `-k`, `--deselect` or `--ignore`: nothing inside a listed file is hidden, and `-rs`
   prints any skip (no test file uses skips today).
7. Print how many test files the tier list holds.

Security choices: triggers are `push` and `pull_request` only (never `pull_request_target`);
the top-level permission is `contents: read` and nothing else; no secrets, no `env` keys, no
caching, no artifacts, no services, no third-party actions (only `actions/checkout` and
`actions/setup-python`); a 20-minute timeout. Nothing in the workflow hides a failure.

**OWNER MUST VERIFY** (also written in the workflow): the current major versions of the two
actions, then pin each to its full commit SHA before relying on the workflow. No SHA was
invented here. Also check, on the first run, that every pinned package installs on Linux with
Python 3.13 (see section 7).

## 2. What CI does NOT cover

- **Real data.** Every test that reads `data/` (raw, bronze, silver, features, models,
  predictions, app databases, legacy exports, the hidden scoring key, the golden and attack
  files) is left out. Locally those tests still FAIL, never skip, when their data is missing.
- **Model quality.** No LightGBM model is trained in CI. The fixed training settings need at least
  100 rows per leaf and per category group, with early stopping over up to 2000 trees; a
  meaningful run would need a large generated fixture and would be slow. The real model
  numbers come only from the owner's local runs and reports.
- **Drift.** Nothing in CI looks at how the data changes over time.
- **Slow tests.** Every test marked slow (see `tests/slow_tests_measured.txt`) is in a file
  that needs real data, so none runs in CI.
- **Windows-only behaviour.** The project lives on drive D: of a Windows laptop. Two files hold
  a drive C: refusal check that cannot pass on Linux (there, `C:/x` is just a relative folder
  name), so they stay out: `tests/test_app_db_safety.py` and `tests/test_curveball_2.py`.
  Path handling that differs between Windows and Linux is only proven on the owner's laptop.
- **Real model calls and the network.** Never: tests use FakeLLM, and the network is blocked.

## 3. The tier lists, and how to add a new test file

- `tests/ci_tier.txt`: the files CI runs. One per line: `tests/test_x.py -- reason it is CI-safe`.
- `tests/ci_not_in_tier.txt`: every other test file, with a category and a short detail:
  `real data`, `mixed` (some tests in the file need real data, so the whole file stays out:
  there are no markers and no deselection), `Windows-only`, or `golden or attack file`.

`tests/test_ci_setup.py` is the guard. It fails if any `tests/test_*.py` file is in neither list,
in both, listed twice, or listed but missing; if a tier file skips or expects a failure; if a
slow test is in the tier; or if a tier file names a real data path (next paragraph).

**The data-path scan.** A tier file must not contain: the settings that point at real data
(for example the silver, features, predictions, bronze, legacy, models, app and smoke database
settings, and the raw, bronze, silver, legacy and hidden-key folder settings); the text
`data/<folder>` for the raw, bronze, silver, legacy, models, app, eval and hidden-key folders;
a path joined from a bare `"data"` folder name; or the frozen golden file name. The exact
patterns are written at the top of `tests/test_ci_setup.py`. A file may be exempted only with a
written reason, and only while it really matches (a stale exemption fails the guard). Today the
exemptions are files that name such paths without opening them (for example a test that checks
that a raw-folder path is refused).

**Adding a new test file:**

1. Decide: does any test in the file need `data/`, a real model call, or Windows paths? If yes,
   add it to `tests/ci_not_in_tier.txt` with its category. If no, add it to `tests/ci_tier.txt`.
2. Give a one-phrase reason after ` -- `.
3. Run `tests/test_ci_setup.py` locally. If the data-path scan flags the file and the file
   truly opens nothing, add an exemption with its reason in `tests/test_ci_setup.py`
   (that is an edit of an existing test: ask the owner first).

## 4. The quality bar and its limits

`tests/test_ci_quality_bar.py` runs the production code on a small hand-written fixture in
`tests/fixtures/ci/` (CSV and JSON only, made-up `ci_` identifiers, no personal data). The
expected labels and counts in the fixture were worked out by hand from
`docs/business_rules.md` 6.1. The thresholds are in `configs/quality_bar.toml`; they were
chosen before the first run and are never changed afterwards. Each check reads its threshold
from that file.

| Check | What it computes |
|---|---|
| QB1 labels | Share of fixture orders whose computed label (status, late or not, exclusion reason) equals the hand-written one. Edge cases: same date later in the day, 23:59:59 on the promised date, one second into the next day, one day early or late, canceled with a delivery date, canceled or unavailable together with an impossible sequence (first match wins), shipped, invoiced, delivered without a date, no promised date, delivered at the purchase instant. |
| QB2 quarantine | Recall and precision of the impossible-sequence quarantine against the hand list; computed counts equal the hand counts; no quarantined order gets a label. |
| QB3 leakage | The time-travel harness at a fixed instant. The real feature builder must change no feature of any compared order (checkpoints A and B); a deliberately leaky builder (its feature is the order's own delivery time) must be caught. |
| QB4 baseline | The naive baseline on the fixture's TEST rows: ROC AUC, and its Brier score divided by the Brier score of always predicting the TRAIN late rate. |

To see the computed values, run the file with `-rP`: each check prints its number next to its
threshold.

**Limits, honestly:** the fixture has a few dozen orders. The quality bar proves that the label
rule, the quarantine, the no-peeking rule and the baseline plumbing behave as written on known
cases. It says nothing about how good the real model is, how the real data looks, or how the
numbers drift. A green build is not a model evaluation.

## 5. The fresh-clone check (owner, on drive D: only)

This proves, on Windows, that the tier needs no `data/` folder. Everything stays on D:.

1. Make a fresh clone of the repository into `D:\PROJECTS\ops-brain_cicheck` with your usual
   git tool. (This document gives no git commands.)
2. In `D:\PROJECTS\ops-brain_cicheck`, create a virtual environment `.venv` with Python 3.13 and
   install `requirements.txt` into it with `--no-cache-dir --disable-pip-version-check`.
3. Check that the clone has no `data` folder before the run.
4. Run `ruff check .`, then `ruff format --check .`, then pytest with
   `-q -rs --basetemp=.pytest_tmp` on the files in `tests/ci_tier.txt` (the first word of each
   line that is not a comment).
5. Expected: everything passes. The tests create `data/tmp` and `.pytest_tmp` inside the clone
   for scratch files; nothing else under `data/` should appear.
6. Remove the check folder by hand afterwards: close every terminal and editor that uses it,
   then delete `D:\PROJECTS\ops-brain_cicheck` in File Explorer.

## 6. How to read a red build

Open the failed run and look at the first red step.

- **Install**: a pinned package has no wheel for Linux and Python 3.13, or a version does not
  exist. Nothing in the code is wrong; the pin needs the owner's decision.
- **Ruff check / Ruff format check**: a lint error or a file that is not formatted. Run the
  same command locally.
- **Run the CI tier of tests**: read the first failure.
  - From `test_ci_setup.py`: usually a new test file that is in neither list, or a tier file
    that now names a real data path. Classify it (section 3).
  - From any other file: a real regression, or behaviour that differs on Linux. If the same
    test passes on the laptop, suspect paths, drive letters, case-sensitive file names or line
    endings, and tell the owner; do not move the file out of the tier just to go green.
- **Timeout**: something hangs or the install was very slow; look at the step times.

## 7. Packages to watch on the first run

The pins in `requirements.txt` were chosen on Windows. These have compiled parts and need a
Linux wheel for Python 3.13: duckdb, lightgbm (it also needs the GNU OpenMP library, which the
GitHub Ubuntu image provides), scikit-learn, pandas, matplotlib, rapidfuzz, and pydantic with
its compiled core. Whether every pinned version has such a wheel could not be checked offline.

## 8. Interview paragraph

Ops Brain has a CI quality gate that runs on every push and pull request, in a clean Linux copy
of the repository with no data at all. It runs ruff for lint and formatting, then a declared
tier of tests: every test file is classified as CI-safe or not, in two committed lists, and a
guard test fails if a new file is left unclassified or a CI-safe file starts naming real data.
On top of that, a small quality bar runs the real label rule, quarantine, time-travel leakage
check and naive baseline on a hand-written fixture, with thresholds fixed in a config file
before the first run. The workflow is locked down: read-only permissions, no secrets, only the
two official actions, no caching or artifacts. I am explicit about the limits: CI proves the
rules and plumbing, not model quality, and the full local run on the real data remains the
real gate.
