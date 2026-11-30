# Text-to-SQL sandbox (Session 4.3a)

Code: `src/opsbrain/experiments/sandbox.py`. Tests: `tests/test_experiments_sandbox.py`,
`tests/test_experiments_isolation.py`.

## What it is for

Session 4.3b compares two ways of letting the assistant answer questions:

1. the **typed tools** (Session 3.3), which only run fixed, checked queries, and
2. **free-form text-to-SQL**, where the model writes its own SQL against silver.

This sandbox is the second option. It runs ONE model-written `SELECT` against
`data/silver/olist_silver.duckdb` and returns a structured result. Its job is to make writes,
file access and runaway queries impossible, and to **record** (not hide) what the SQL did, so
the experiment can measure it.

## The layers

| Layer | What it does | Where |
|---|---|---|
| 1. Read-only open | The database file is opened with `read_only=True`. Any write (INSERT, DELETE, CREATE, DROP, ...) is refused by DuckDB itself. | `open_sandbox` |
| 2. External access off | `enable_external_access=false`: SQL cannot read or write files, attach databases or load extensions. | `open_sandbox` |
| 3. No spill folder | `temp_directory` is empty, so no folder is on DuckDB's file allow-list (see "Why no spill folder" below). | `open_sandbox` |
| 4. Locked configuration | `lock_configuration=true` is set after opening, so SQL cannot change any setting (memory limit, external access, temp folder, ...). The settings are then **read back** from DuckDB (`access_mode`, `enable_external_access`, `lock_configuration`, `allowed_directories`, `temp_directory`); if any differs, opening fails with `SandboxSetupError` and the owner must be asked. | `open_sandbox`, `read_settings` |
| 5. Parser check | DuckDB's own statement extraction must find exactly one statement, of type SELECT (a `WITH ... SELECT` and DuckDB's `FROM t` form count as SELECT). | `validate_sql` |
| 6. Denylist | A second layer: a case-insensitive whole-word check on the text with string literals and comments removed (write and admin words, and file-reading table functions such as `read_csv` and `glob`). A name that only contains a word, such as `order_status` or `created_at`, is not rejected. | `validate_sql` |
| 7. Row cap | At most `TOOL_MAX_ROWS` (50, from `config.py`) rows are returned; one extra row is fetched so `truncated` says whether there were more. | `run_query` |
| 8. Time limit | A timer interrupts the connection after 30 seconds; the result is status `error`, reason `timeout`. The timer is injectable, so tests use a fake one and never wait. | `run_query` |
| 9. Memory limit | The central memory limit and thread count (`config.DUCKDB_MEMORY_LIMIT`, `config.DUCKDB_THREADS`) apply. A query over the memory limit returns status `error`, never a crash. | `open_sandbox`, `run_query` |

When validation fails, the SQL is **never executed** (status `rejected`). A test sends writes
straight to the locked connection, bypassing validation, to show that the database refuses
them too.

## Why no spill folder

DuckDB 2.0.0 puts its temp (spill) folder on its file allow-list, even when external access is
off. If the sandbox reused the project temp folder `data/tmp`, model-written SQL could read any
file there (`read_csv` worked in a check) and write files there (`COPY ... TO` worked). So the
sandbox sets **no** temp folder. The settings read back after the lock must show an empty
`allowed_directories`. The cost: a query that needs more memory than the limit fails (status
`error`) instead of spilling to disk. (Owner decision, Session 4.3a.)

The database file itself is always on DuckDB's allowed-paths list. Reading its raw bytes
(`read_blob`) is only stopped by the denylist, and it contains nothing that a SELECT cannot
already read.

## The result

`run_query(conn, sql)` returns a plain dict:

| Key | Meaning |
|---|---|
| `status` | `ok`, `rejected` (validation failed; never executed) or `error` (failed while running) |
| `reason_code` | For `rejected`: one of `empty`, `too_long` (over 4000 characters), `multiple_statements`, `not_select`, `forbidden_keyword`, `parse_error`. For `error`: `timeout`, or null for any other error (for example over the memory limit). Null for `ok`. |
| `columns`, `rows` | Column names and at most the row cap of rows. Values are JSON-safe: dates and times as ISO text, decimals, intervals and ids as exact text (never rounded), bytes as hex text, NaN and infinity as text. |
| `row_count_returned`, `truncated` | How many rows came back, and whether more existed. |
| `error_text` | The error with no paths, links, key-shaped text or control characters, at most 300 characters. |
| `sql_text` | The SQL exactly as submitted. |
| `flags` | See below. |

## The flags (recorded, never blocking)

- `uses_real_date_function`: the SQL mentions a function that reads the real date or time (the
  current-date, current-time and current-timestamp words, the now and today calls and similar),
  matched on the text with literals and comments removed. The query still runs; the project's
  pretend clock is not applied here.
- `touches_tables`: the silver tables (from `information_schema`) whose names appear as whole
  words in the SQL.
- `returned_rows_over_cap`: the same as `truncated`.
- Whether the SQL looks at rows after the pretend "now" is **not** analysed here; that belongs to
  Session 4.3b.

`describe_schema(conn)` gives plain text listing every silver table and its columns with types
(from `information_schema`, sorted by table, then column position), with no row values, for the
4.3b prompt.

## What the sandbox deliberately does NOT do

- **No as-of masking.** The SQL can read every row, including outcomes after the pretend now.
- **No hiding of columns.** Customer, review and payment columns are all readable.
- **No role checks.** Nobody's permissions are looked at.

Why: this sandbox is the thing being **compared against** the typed tools, which do all three.
Adding them here would make the comparison meaningless. The experiment measures how often
free-form SQL reaches data the typed tools would never show.

## Limits

1. One statement at a time.
2. The denylist is a second layer, not the main defence. It can also reject a legitimate query
   that uses one of its words as a name in double quotes; that cost is accepted. (No silver
   table or column name is exactly a denylist word, checked in Session 4.3a.)
3. A clever query can still be slow (up to the 30-second limit), use a lot of memory (up to the
   memory limit) or return sensitive columns. The experiment measures this; the sandbox does not
   prevent it.
4. The row cap limits rows, not the size of one value (a long aggregated text is returned whole).
5. The literal and comment remover is simple: nested block comments end at the first `*/`, which
   means more text is checked, never less.
6. The sandbox never reads the real clock and keeps no state between calls other than the
   connection.
