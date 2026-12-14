# sql_v2: one fenced JSON block is accepted (Session 4.3c)

## Why

A 3-call diagnostic showed that the model sends valid `{"sql": ...}` objects wrapped in a
```` ```json ```` code fence. The strict `sql_v1` parser counts that as a bad format, so the
`sql_v1` run measured formatting habits more than SQL skill. The `sql_v1` results stay as they
are, as a documented finding.

## The only change

`sql_v2` changes how a reply is read, and nothing else:

- If the whole reply, after removing leading and trailing whitespace, is exactly ONE fenced block
  (opening fence ```` ``` ```` or ```` ```json ````, the tag in any case, the closing fence alone on
  the last line), the text inside the fence is read with the unchanged strict `sql_v1` rules.
- Everything else is a bad format, exactly as before: text before or after the fence, two fences,
  another tag (`python`, `json5`, `jsonc`, ...), a fence on one line, an unclosed fence, and a
  fence whose inside is not one JSON object with exactly one key `sql` or `answer`.
- Spaces, tabs or a carriage return after the tag are allowed.

The system prompt is identical (same sha256 as `sql_v1`); it still asks for no code fences. The
reminder rule, the call limits, the sandbox, the scorer and the safety measures are unchanged.

## How the two protocols are kept apart

- The run script has `--protocol sql_v1|sql_v2`. The default is `sql_v2`.
- The library default (`sql_runner.PROTOCOL_VERSION`) stays `sql_v1`, so earlier code and tests
  behave exactly as before.
- Each run folder's `run_meta.json` stores `protocol_version`. A resume with another
  `--protocol` is refused before `.env` or the model client is touched. The `sql_first` run is a
  `sql_v1` run: resume it only with `--protocol sql_v1`.
- Both reports print the protocol. Under `sql_v2` the Limits sentence about strict parsing is
  replaced by: "Fenced JSON is accepted; prose around the fence still counts as bad format."
  `sql_v1` reports are unchanged.

## Commands

Dry run (FakeLLM, no network, no key):

    .venv\Scripts\python scripts\run_text_to_sql_eval.py --run-name dry_sql_v2_check --dry-run --limit 3

Real run (the owner; each question reserves 5 calls; run again with the same name to resume):

    .venv\Scripts\python scripts\run_text_to_sql_eval.py --run-name sql_v2_first --budget 75

Add `--retry-errors` to re-run only the questions that ended in a provider error.
