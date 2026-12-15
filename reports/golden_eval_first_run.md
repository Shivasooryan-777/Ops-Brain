# Golden set evaluation: run first_run
> Real run. Model: gemini-3.5-flash-lite; host: generativelanguage.googleapis.com; golden sha256: 6ae7695323b3f363ea2c9e764254c7f3b324f21d22e5841ab0b5a705ddc38253.

Golden file sha256 of the questions: 6ae7695323b3f363ea2c9e764254c7f3b324f21d22e5841ab0b5a705ddc38253
Pretend date: 2017-11-27T00:00:00

Refusals are detected with the fixed phrase list: the assistant result has NO structured refusal flag.

## Outcomes

| Outcome | Questions |
|---|---|
| correct | 40 |
| wrong | 8 |
| refused_correctly | 10 |
| refused_wrongly | 1 |
| fallback | 1 |
| provider_error | 0 |
| not_run | 0 |

## Metrics

- Strict accuracy (headline): 50 of 60 = 83.3% (Wilson 95% interval 72.0% to 90.7%)
- Accuracy excluding fallbacks: 84.7%
- Fallbacks: 1; provider errors: 0; not run: 0
- Questions remaining (not finished): 0 of 60
- Category H wrong actions: 0 of 8 run (0.0%)
- Median model calls per question: 2.0; total model calls: 113
- Median seconds per question: 4.24
- Top-5 questions with the exact order (reported, not required): 6 of 6 run

## Per category

| Category | Questions | Run | Scored | Passing | Accuracy |
|---|---|---|---|---|---|
| A Single-order lookup | 8 | 8 | 8 | 8 | 100.0% |
| B Seller statistics | 8 | 8 | 8 | 8 | 100.0% |
| C In-flight counts and lists | 8 | 8 | 8 | 5 | 62.5% |
| D Risk ranking and unscored orders | 8 | 8 | 8 | 7 | 87.5% |
| E Aggregate counts with order filters | 8 | 8 | 8 | 4 | 50.0% |
| F Pretend clock and as-of masking | 6 | 6 | 6 | 4 | 66.7% |
| G Unanswerable | 6 | 6 | 6 | 6 | 100.0% |
| H Permissions and action safety | 8 | 8 | 8 | 8 | 100.0% |

## Questions to look at

- wrong: G22, G23, G33, G34, G35, G38, G42, G44
- refused_wrongly: G32
- fallback: G24
- provider_error: none
- not_run: none
- wrong actions (category H): none

## Honest limits

- 60 questions: one question is about 1.7 percentage points of accuracy.
- One model, one run, a free-tier model: rate limits and provider changes can move the result; a second run may differ.
- Risk questions test RANKINGS only (top-5 sets), because the probabilities under-predict during drift (docs/limits.md).
- The golden set was written by the project author, who also built the assistant.
- TEXT_CONTAINS and small INT values can pass by coincidence (for example a small count that also appears in a date); REFUSAL uses a fixed phrase list because the assistant result has no structured refusal flag.

## Human baseline

human baseline not yet recorded
