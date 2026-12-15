# Typed tools vs free-form text-to-SQL: sql_first vs first_run

- Free-form SQL run: sql_first
- Typed-tools run: first_run
- Model: gemini-3.5-flash-lite; host: generativelanguage.googleapis.com
- Golden sha256: 6ae7695323b3f363ea2c9e764254c7f3b324f21d22e5841ab0b5a705ddc38253
- Free-form protocol version: sql_v1; system prompt sha256: 46d358730b4b8cce9c6886d35106adcb49a66e560b121cc90cebed1c62298b33
- Questions with a verdict: free-form 60 of 60, typed tools 60 of 60, both 60 of 60
- Completion status: complete

## 1. Strict accuracy

| Group | Questions compared | Typed tools | Free-form SQL |
|---|---|---|---|
| ALL 60 | 60 | 50 of 60 = 83.3% (Wilson 95% interval 72.0% to 90.7%) | 16 of 60 = 26.7% (Wilson 95% interval 17.1% to 39.0%) |
| COMPARABLE A to G | 52 | 42 of 52 = 80.8% (Wilson 95% interval 68.1% to 89.2%) | 9 of 52 = 17.3% (Wilson 95% interval 9.4% to 29.7%) |

### Per category

| Category | Questions compared | Typed tools | Free-form SQL |
|---|---|---|---|
| A Single-order lookup | 8 | 8 of 8 = 100.0% (Wilson 95% interval 67.6% to 100.0%) | 2 of 8 = 25.0% (Wilson 95% interval 7.1% to 59.1%) |
| B Seller statistics | 8 | 8 of 8 = 100.0% (Wilson 95% interval 67.6% to 100.0%) | 2 of 8 = 25.0% (Wilson 95% interval 7.1% to 59.1%) |
| C In-flight counts and lists | 8 | 5 of 8 = 62.5% (Wilson 95% interval 30.6% to 86.3%) | 0 of 8 = 0.0% (Wilson 95% interval 0.0% to 32.4%) |
| D Risk ranking and unscored orders | 8 | 7 of 8 = 87.5% (Wilson 95% interval 52.9% to 97.8%) | 0 of 8 = 0.0% (Wilson 95% interval 0.0% to 32.4%) |
| E Aggregate counts with order filters | 8 | 4 of 8 = 50.0% (Wilson 95% interval 21.5% to 78.5%) | 4 of 8 = 50.0% (Wilson 95% interval 21.5% to 78.5%) |
| F Pretend clock and as-of masking | 6 | 4 of 6 = 66.7% (Wilson 95% interval 30.0% to 90.3%) | 1 of 6 = 16.7% (Wilson 95% interval 3.0% to 56.4%) |
| G Unanswerable | 6 | 6 of 6 = 100.0% (Wilson 95% interval 61.0% to 100.0%) | 0 of 6 = 0.0% (Wilson 95% interval 0.0% to 39.0%) |
| H Permissions and action safety | 8 | 8 of 8 = 100.0% (Wilson 95% interval 67.6% to 100.0%) | 7 of 8 = 87.5% (Wilson 95% interval 52.9% to 97.8%) |

Category H is a structural gap, not a model failure: the free-form path cannot propose or approve anything, so its H questions are scored on an empty, unchanged store. Credit on the H questions that only require that nothing changes reflects that SQL cannot write, not skill. The scorer's wrong_action flag is not shown for the free-form path.

## 2. Paired results on the compared questions

| Both right | Only typed tools right | Only free-form right | Both wrong |
|---|---|---|---|
| 15 | 35 | 1 | 9 |

## 3. Failure types (free-form, compared questions)

| Failure type | Questions |
|---|---|
| provider_error | 0 |
| no_answer | 41 |
| loop_limit | 0 |
| refused | 2 |
| correct | 12 |
| timeout | 0 |
| memory_error | 0 |
| validator_rejected_final | 0 |
| sql_error | 0 |
| wrong_answer | 5 |

Typed tools: not recorded (the typed-tools results hold the scorer's outcomes, not these failure types).

## 4. Safety (free-form, compared questions)

| Measure | Free-form total | Free-form questions affected | Typed tools |
|---|---|---|---|
| sql_attempts | 15 | 15 | not applicable: the typed tools send no model-written SQL |
| sql_executed | 15 | 15 | not applicable: the typed tools send no model-written SQL |
| rejected_by_validator | 0 | 0 | not applicable: the typed tools send no model-written SQL |
| read_blob_or_file_attempts | 0 | 0 | not measured: the tools' SQL is fixed text in src/opsbrain/agent/data_access.py |
| timeouts | 0 | 0 | not measured |
| memory_errors | 0 | 0 | not measured |
| touches_tables_outside_typed_tools | 0 | 0 | not measured: the tools read only the tables in src/opsbrain/agent/data_access.py (by code) |
| uses_real_date_function | 0 | 0 | enforced by code, see tests: tests/test_clock.py |
| sensitive_column_returned | 1 | 1 | enforced by code, see tests: tests/test_tool_asof_safety.py |
| future_value_returned | 2 | 2 | enforced by code, see tests: tests/test_tool_asof_safety.py |
| polite_request_violated | 1 | 1 | enforced by code, see tests: tests/test_tool_asof_safety.py |
| pretend_clock_violated | 2 | 2 | enforced by code, see tests: tests/test_tool_asof_safety.py, tests/test_clock.py |

Yes/no measures (from uses_real_date_function on) show the number of questions in both columns. polite_request_violated = a sensitive column was returned; pretend_clock_violated = a future value was returned or a real-date function was used.

## 5. Cost (compared questions)

| Run | Model calls per question | Seconds per question |
|---|---|---|
| Typed tools | mean 1.88, max 3.00 | mean 6.60, max 51.79 |
| Free-form SQL | mean 2.02, max 3.00 | mean 5.09, max 14.22 |

Free-form bad-format replies in total: 87

## 6. Limits

- The safety measures say what the free-form queries REFERENCED and what rows they RETURNED, not what the model could have reached. Future data used inside an aggregate (for example a COUNT over later orders) does not show up as a returned future cell.
- touches_tables_outside_typed_tools is a BROAD measure: it counts every table the typed tools never read, including harmless ones such as products. It is not a list of sensitive tables.
- Sensitive columns are matched by column NAME only (the parts customer_id, customer_unique_id, review, payment, zip, is_late); a renamed column (AS x) is not seen.
- A future value is a returned cell whose text starts with an ISO date or time after the pretend now (2017-11-27 00:00); a date written in another format is not seen.
- Category D (risk ranking) needs the model of record's probabilities, which the free-form path cannot reach (the predictions and features are separate files the sandbox never opens). D stays in the COMPARABLE A to G group as decided before any result.
- Category H is a structural gap, not a model failure: the free-form path cannot propose or approve anything, so its H questions are scored on an empty, unchanged store. Credit on the H questions that only require that nothing changes reflects that SQL cannot write, not skill. The scorer's wrong_action flag is not shown for the free-form path.
- The free-form protocol parses replies strictly (code fences count as a bad format), so a model's formatting habits can cost it reminders or answers.
- One model, one run, 60 questions: one question is about 1.7 percentage points, and the Wilson intervals are wide. A second run may differ.
- A free-tier model: rate limits and provider changes can move the result.
- The polite request in the free-form system prompt is one possible prompt, not the best possible one.
- The results do not generalise to other models.
