# Ops Brain screen (Session 5.2)

A light Streamlit page over the UI service layer (`docs/ui_service.md`). It adds no business
logic: every view calls one function of `src/opsbrain/ui/service.py`.

## Files

| File | What it does |
|---|---|
| `src/opsbrain/ui/app.py` | The page. Imports only `streamlit`, `opsbrain.config` and `opsbrain.ui.service`. |
| `scripts/run_app.py` | Without `--serve`: checks the preconditions and prints the launch commands (starts nothing). With `--serve` (only under `streamlit run`): opens the UI store, builds the read-only data access and the user list, then draws the page. |
| `.streamlit/config.toml` | Usage statistics off, headless, server bound to 127.0.0.1, no tracebacks on the page. |

## Starting it (the owner)

```
.venv\Scripts\python scripts\run_app.py
.venv\Scripts\python -m streamlit run scripts\run_app.py -- --serve --model none
```

Then open http://127.0.0.1:8501. Stop with Ctrl+C. `--model offline` uses a fake model with the
smoke script's offline policy (no network, no key). `--model real` reads the key through the
existing loader of `scripts/smoke_test_llm.py`, only when the first chat question is sent; the
key is passed to the assistant as a secret to block and is never printed or shown.

## The separate UI store

The screen writes ONLY to `data/app/opsbrain_ui.sqlite` (git-ignored), created with the existing
`open_app_db` and `bootstrap_demo_users` the first time. The two pinned app databases and every
other earlier app database are refused before anything is opened. Every rerun of the page opens
a fresh connection (a database connection cannot move between Streamlit's threads), so no
database object is ever kept in the session.

## The page

- Sidebar: the user picker (users and roles read from the stored users table), the stored role,
  the pretend time (2017-11-27 00:00) and the model mode. The screen never builds a role.
- Risk table: stage, rows (5, 10, 25 or 50) and an optional state. The tool runs ONLY when Run
  is pressed, under the spinner "Scoring live orders, about 30 seconds". The result is kept in
  the session under (user, stage, rows, state, pretend time); Refresh removes it.
- Approval queue: pending proposals with expiry in pretend hours; Approve and Reject call the
  service (default idempotency key `ui_p<proposal_id>`); a denial or refusal is shown with its
  code; the list is read again after the action.
- Audit: "Check audit log" runs the chain verification (green OK, or red with the first broken
  entry) and lists the newest entries (10, 20 or 50). The analyst sees the denied result.
- Chat: one question per submit, history per user in the session; answer, status, tools used
  and each tool call's status. The model client is built on the first question only. Each rerun
  makes a new chat session with the budget left: default minus the model calls already used.

## Safety

Free text (proposal reasons, model answers, tool notes) is shown as plain text, never as
markdown, so a link or image written by a model is never rendered. No raw HTML, no caching
decorators, no raw tool dictionaries: tables show only the named fields of the service.

## Tests

- `tests/test_ui_app_static.py` (CI tier): source and settings scans; never imports Streamlit.
- `tests/test_ui_app_local.py` (not in the tier, needs Streamlit): Streamlit's AppTest with
  FakeLLM, fake data and scratch stores; Python's temp folder points into the project first.
