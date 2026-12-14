# UI service layer (Session 5.1)

`src/opsbrain/ui/service.py` is a thin layer between a future screen and the existing system.
It adds **no business logic**: every decision (permission, approval rules, expiry, audit) is made
by the existing code it calls. No screen library is used or installed yet.

## The views

Every function takes the acting `user_id` from the caller. The role is never passed in: the
existing `permissions.authorize` reads it from the stored user row.

| Function | Calls (existing code) | Permission |
|---|---|---|
| `risk_table(conn, clock, user_id, deps, n=10, stage="WITH_COURIER", customer_state=None)` | `dispatcher.run_tool(..., "top_risky_orders", ...)` | read_data (in the dispatcher) |
| `approval_queue(conn, clock, user_id)` | `proposals.list_proposals(..., status="pending")` | read_data |
| `approve(conn, clock, user_id, proposal_id, deps, idempotency_key=None)` | `approvals.approve_proposal` | approve_action |
| `reject(conn, clock, user_id, proposal_id, note="")` | `proposals.reject_proposal` | approve_action |
| `audit_view(conn, clock, user_id, limit=20)` | `permissions.authorize("view_audit", "audit_log")`, then `audit.list_entries` and `audit.verify_chain` | view_audit |
| `new_chat_session(conn, clock, llm, deps, ...)` and `chat_turn(session, user_id, question, history=())` | `Assistant(...).ask` | read_data (in the assistant) |

`demo_clock()` returns the pretend clock at `config.DEMO_NOW`. The real clock is never read.

## Results

Every function returns plain data (dicts and lists) with a `status`:

- `ok`: the result.
- `denied`: the existing permission code said no. That code already wrote the
  `permission_check` / `denied` log entry; the service writes nothing more.
- `refused`: an approval rule said no (`code` is the existing workflow code, for example
  `self_approval`, `expired`, `stage_changed`, `rejected`). Logged by the existing workflow code.
- `error` with `reason_code` `invalid_arguments`: a bad row count. For the risk table the
  existing tool refuses `n` above `config.TOOL_MAX_ROWS` (50); the service never cuts it.

## Owner decisions (Session 5.1)

- Audit view needs `view_audit` (managers and admin); the analyst is denied and the denial is
  logged by `authorize`.
- Audit rows show only `seq, at, actor_user_id, actor_role, event_type, subject, outcome`, newest
  first, never the stored inputs or results. The chain check shows `ok, entries_checked,
  first_bad_seq, reason, triggers_ok, head_seq, head_hash`.
- Every view returns only the fields it names (`RISK_ROW_FIELDS`, `QUEUE_FIELDS`, ...), so no
  customer, review, payment or zip field can reach the screen.
- Chat: the screen calls `new_chat_session` once per screen session (one Assistant, so the
  session model-call budget holds across turns) and `chat_turn` per question. The status of each
  tool call is recorded by a pass-through wrapper given to the existing `tool_runner=` hook; it
  calls `run_tool` unchanged.
- Approve: the default idempotency key is `ui_p<proposal_id>`, so a double click or a second
  approver replays the first result instead of executing twice. The screen may pass its own key.
- Queue expiry is shown in pretend hours: `expires_in_hours` and `expiry_text`.

## Timing

`scripts/time_risk_table.py` measures ONE risk-table call on the real data (read-only; the tool
call's audit entry goes to a scratch app database in `data/tmp`). It only measures: nothing is
cached or optimised. Run:

```
.venv\Scripts\python scripts\time_risk_table.py
```

## Tests

`tests/test_ui_service.py` (CI tier): fake data access, FakeLLM, scratch app databases in
pytest's temporary folder, network blocked.
