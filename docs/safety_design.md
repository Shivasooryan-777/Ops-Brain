# Safety design (Session 3.1): audit log, users and roles, permission checks

Code: `src/opsbrain/store/app_db.py`, `audit.py`, `users.py`, `permissions.py`.
Database: `data/app/opsbrain_app.sqlite` (git-ignored through `data/` and `*.sqlite`).
Scripts: `scripts/init_app_db.py` (create once, with demo data), `scripts/verify_audit.py` (check).

## Opening the database

`open_app_db(path)` is the only way to open the app SQLite file. It refuses drive C: (the guard
`check_not_on_drive_c` from `config.py`, checked before the path is resolved) and any path outside
the project (the `_is_inside` guard from `store/db.py`). The connection is in autocommit mode
(`isolation_level=None`); every write uses an explicit `BEGIN IMMEDIATE ... COMMIT`. It sets
`PRAGMA foreign_keys = ON` and `PRAGMA recursive_triggers = ON` (see the triggers), and creates the
schema if it is missing. `read_only=True` opens an existing file in SQLite read-only mode and creates
or writes nothing (used by `verify_audit.py`).

## What the audit log stores

One row per event in the table `audit_log`:

| Column | Meaning |
|---|---|
| seq | 1, 2, 3, ... the order of the log (NOT the time: pretend time can repeat) |
| at | the pretend clock's instant, ISO text with seconds, for example `2017-11-27T00:00:00` |
| actor_user_id, actor_role | who did it (`system` for the bootstrap; `unknown` role for an unknown user) |
| event_type | for example `permission_check`, `user_registered` |
| subject | what it was about (a denial stores `permission:subject`) |
| inputs_json, result_json | the inputs and the result as canonical JSON text |
| outcome | `allowed`, `denied`, `error` or `info` (a CHECK constraint) |
| prev_hash | the entry_hash of the entry before (64 zeros, "GENESIS", for entry 1) |
| entry_hash | SHA-256 of this entry's stored text, including prev_hash |

No column has a default value, so the database never fills in a time by itself. All times come
from the `PretendClock`.

Canonical JSON = `json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)`.
Allowed values: JSON types (dict keys must be text), Enum (its value), date and datetime (ISO
text), Decimal (text), tuples (stored as lists). Anything else raises `TypeError`; NaN and infinity
raise `ValueError`.

## How the chain works (plain words)

Every entry includes the fingerprint (hash) of the entry before it, and its own fingerprint is
computed over all its stored text. If someone changes an old entry, its fingerprint no longer
matches. If they also recompute that fingerprint, the NEXT entry no longer points to it. So any
edit in the middle breaks the chain visibly, at the first changed entry or the one after it.
The hash is computed over the STORED text, so checking never re-serializes anything.

`verify_chain(conn, expected_head=None)` checks, in one read transaction and in this order:
the table exists (a missing table is a not-ok result, never a crash); seq runs 1, 2, 3 with no
gap; every prev_hash equals the previous entry_hash; every stored entry_hash equals the recomputed
one; the three triggers exist; and, if given, the current head equals `expected_head`. It stops at
the FIRST problem and reports its seq and a plain-language reason. `entries_checked` counts the
entries that passed before the first problem (all entries when the chain is fine).

`get_chain_head(conn)` returns `(seq, entry_hash)` of the newest entry, or `(0, GENESIS)`. Write it
down OUTSIDE the database (the "anchor") and pass it later as `expected_head`
(`verify_audit.py --expect-seq N --expect-hash H`).

## The triggers and why there are three

| Trigger | Blocks | Why |
|---|---|---|
| audit_no_update | every UPDATE | entries can never be changed |
| audit_no_delete | every DELETE | entries can never be removed |
| audit_insert_in_order | an INSERT whose seq is not (newest seq or 0) + 1, or whose prev_hash is not the newest entry_hash (GENESIS when empty) | entries can only be appended at the end, correctly linked; this also blocks INSERT OR REPLACE onto an existing seq |

`PRAGMA recursive_triggers = ON` is set on every connection: without it, `INSERT OR REPLACE` with a
copied entry_hash (a UNIQUE conflict) would silently delete the old row WITHOUT firing the delete
trigger. With it, the delete trigger fires and the insert is blocked (a test covers this).

## Users and roles

Table `users(user_id, display_name, role, is_active)`. The role CHECK list is generated from the
`Role` enum of the ontology. `User` is a frozen Pydantic model: user_id 3 to 40 characters,
lowercase letters, digits and underscore only; display_name 1 to 80 characters.

Demo users (all fake): analyst_asha (analyst), manager_ravi and manager_meera (ops_manager),
admin_kiran (admin). `bootstrap_demo_users` is the ONLY path that adds users without `authorize`;
it refuses a non-empty users table. `register_user` needs `manage_users`. A user row and its
`user_registered` audit entry are always written in one transaction.

## The permission matrix

Deny by default: anything not listed is denied. Decided in code, never from model text.

| Permission | Roles | Reason |
|---|---|---|
| read_data | analyst, ops_manager, admin | everyone may read the data |
| propose_action | ops_manager, admin | the analyst is read-only (rules 6.5 / 6.8); equals the proposer roles of every action in the registry (a test checks this) |
| approve_action | ops_manager, admin | approving is a manager's job; the analyst is read-only |
| view_audit | ops_manager, admin | least privilege: analysts do not need the audit log |
| manage_users | admin | least privilege: only the admin manages users |

`authorize(conn, clock, user_id, permission, subject, inputs=None)` uses ONLY the stored user row
and the matrix. Nothing in `inputs` (for example `{"role": "admin"}`) can change the decision.
Checks: unknown permission (a code bug: `UnknownPermissionError`, nothing logged), then unknown
user, inactive user, role not allowed. A denial raises `PermissionDeniedError` with the reason code
`unknown_user`, `inactive_user` or `role_not_allowed`.

`cannot_self_approve` is not enforced yet (Session 3.2).

## "authorize logs denials only", and why

On a denial, authorize writes exactly ONE entry (`permission_check`, outcome `denied`,
subject `permission:subject`, the inputs, result `{"reason": ...}`). For an unknown user the actor
is the claimed id with role `unknown`.

On success authorize writes NOTHING. The calling tool (Session 3.3) logs the call and its result
once, with the real outcome. Logging the permission success as well would double every entry
without adding information, and the allow on its own says nothing about what happened next.

## Redaction and the size cap

Before storing, any dict key (any case, at any depth) containing `api_key`, `apikey`, `secret`,
`token`, `password`, `authorization` or `bearer` has its value replaced by `"[REDACTED]"`. The
original value never reaches the database file (a test reads the file bytes).

If the inputs (or the result) text is longer than 4000 characters, the stored text is instead
`{"length": <characters>, "sha256": <hex of the full text>, "truncated": true}`. The hash is of the
redacted text, so a secret is never hashed into the log either.

## Fail closed

If writing the denial entry itself fails, `PermissionDeniedError` is STILL raised, with the logging
error chained as its cause. An error in logging can never turn a denial into an allow. In
`register_user`, if the audit insert fails, the user row is rolled back with it.

## What may go to the hosted language model: to be completed in Session 3.4

## Honest limits

1. **File access defeats the triggers.** Anyone who can write the SQLite file can drop the triggers,
   change entries and recompute the whole chain. The chain then proves tampering only if the head
   was anchored OUTSIDE the database: that is why `get_chain_head` and the `expected_head` check
   exist. verify_chain checks only that the three trigger NAMES exist, not their text; a same-named
   trigger that does nothing would pass that check (again, only someone with file access can do it).
2. **Tail truncation is invisible without an anchor.** Removing the last entries (or rewriting the
   last entry consistently) leaves a valid shorter chain. A test documents this: verify without an
   anchor says ok, verify with the earlier anchor says not ok.
3. **Log time is pretend time.** `at` comes from the PretendClock and can repeat or go backwards
   between runs, so the order of the log comes from seq, never from `at`.
4. **One local user, no concurrent writers.** BEGIN IMMEDIATE makes each append atomic (the newest
   row is read and the new one written under one write lock), but heavy multi-user load is untested.
