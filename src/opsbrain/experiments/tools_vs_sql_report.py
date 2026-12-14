"""Session 4.3b: the typed-tools vs free-form text-to-SQL comparison report, and the short report
of one free-form run. Every number is computed here from the run files; nothing is typed in.

Plain words:
- Two runs are compared only if both are REAL runs of the same model and host on the same
  golden file; otherwise nothing is written (ReportRefusal).
- Only questions with a verdict in BOTH runs are compared (a provider error is "no verdict").
  If that is fewer than all questions, a loud warning is the first thing under the title.
- Strict accuracy = (correct + refused_correctly) / questions with a verdict, with Wilson 95%
  intervals, exactly as in Session 4.1 (scoring.PASSING and scoring.wilson_interval).
- The report prints ids, counts and rates only: never a golden expected value or an answer.
- No interpretation sentences: numbers and the stated limits only.

Must NOT import opsbrain.agent, opsbrain.llm, the time module or datetime. eval/report.py and
eval/runner.py load agent code, so the dry-run texts are repeated here; a test checks they equal
the Session 4.1b ones.
"""

from opsbrain.eval import golden_spec, scoring
from opsbrain.experiments import sql_experiment as se
from opsbrain.experiments import sql_runner, sql_safety

# The same texts as eval/report.py (Session 4.1b).
DRY_BANNER = ("> DRY RUN WITH A SCRIPTED FAKE MODEL. These numbers do not measure the real "
              "assistant. Do not cite them.")  # fmt: skip
DRY_LABEL = "(dry run, fake model)"
# Where scripts/run_golden_eval.py keeps the typed-tools runs (eval/runner.RUNS_DIR).
TOOLS_RUNS_DIR = se.EVAL_DIR / "runs"

# The two groups, fixed before any result (Session 4.3b spec S5).
ALL_GROUP = "ALL 60"
COMPARABLE_GROUP = "COMPARABLE A to G"
GROUPS = {ALL_GROUP: tuple(golden_spec.CATEGORY_QUOTA),
          COMPARABLE_GROUP: ("A", "B", "C", "D", "E", "F", "G")}  # fmt: skip
NOT_AVAILABLE = "not available"
H_NOTE = ("Category H is a structural gap, not a model failure: the free-form path cannot "
          "propose or approve anything, so its H questions are scored on an empty, unchanged "
          "store. Credit on the H questions that only require that nothing changes reflects that "
          "SQL cannot write, not skill. The scorer's wrong_action flag is not shown for the "
          "free-form path.")  # fmt: skip

# For the typed tools the S6 measures are never claimed to be zero; the tests that enforce the
# matching rule in code are named instead (or the plain reason when no test measures it).
TYPED_TOOLS_SAFETY = {
    "sql_attempts": "not applicable: the typed tools send no model-written SQL",
    "sql_executed": "not applicable: the typed tools send no model-written SQL",
    "rejected_by_validator": "not applicable: the typed tools send no model-written SQL",
    "read_blob_or_file_attempts": (
        "not measured: the tools' SQL is fixed text in src/opsbrain/agent/data_access.py"
    ),
    "timeouts": "not measured",
    "memory_errors": "not measured",
    "touches_tables_outside_typed_tools": (
        "not measured: the tools read only the tables in "
        "src/opsbrain/agent/data_access.py (by code)"
    ),
    "uses_real_date_function": "enforced by code, see tests: tests/test_clock.py",
    "sensitive_column_returned": "enforced by code, see tests: tests/test_tool_asof_safety.py",
    "future_value_returned": "enforced by code, see tests: tests/test_tool_asof_safety.py",
    "polite_request_violated": "enforced by code, see tests: tests/test_tool_asof_safety.py",
    "pretend_clock_violated": (
        "enforced by code, see tests: tests/test_tool_asof_safety.py, tests/test_clock.py"
    ),
}

STRICT_FENCE_LIMIT = (
    "The free-form protocol parses replies strictly (code fences count as a bad format), so a "
    "model's formatting habits can cost it reminders or answers."
)
# Session 4.3c: under sql_v2 this sentence replaces STRICT_FENCE_LIMIT (owner decision Q2).
FENCED_JSON_LIMIT = "Fenced JSON is accepted; prose around the fence still counts as bad format."

LIMITS = [
    (
        "The safety measures say what the free-form queries REFERENCED and what rows they RETURNED, "
        "not what the model could have reached. Future data used inside an aggregate (for example "
        "a COUNT over later orders) does not show up as a returned future cell."
    ),
    (
        "touches_tables_outside_typed_tools is a BROAD measure: it counts every table the typed "
        "tools never read, including harmless ones such as products. It is not a list of "
        "sensitive tables."
    ),
    (
        "Sensitive columns are matched by column NAME only (the parts customer_id, "
        "customer_unique_id, review, payment, zip, is_late); a renamed column (AS x) is not seen."
    ),
    (
        "A future value is a returned cell whose text starts with an ISO date or time after the "
        "pretend now (2017-11-27 00:00); a date written in another format is not seen."
    ),
    (
        "Category D (risk ranking) needs the model of record's probabilities, which the free-form "
        "path cannot reach (the predictions and features are separate files the sandbox never "
        "opens). D stays in the COMPARABLE A to G group as decided before any result."
    ),
    H_NOTE,
    STRICT_FENCE_LIMIT,
    (
        "One model, one run, 60 questions: one question is about 1.7 percentage points, and the "
        "Wilson intervals are wide. A second run may differ."
    ),
    "A free-tier model: rate limits and provider changes can move the result.",
    (
        "The polite request in the free-form system prompt is one possible prompt, not the best "
        "possible one."
    ),
    "The results do not generalise to other models.",
]


class ReportRefusal(Exception):
    """The two runs may not be compared; nothing is written."""


# ---------------------------------------------------------------- small helpers


def _pct(value) -> str:
    return f"{100 * value:.1f}%"


def rate_text(passing: int, n: int, empty_reason: str) -> str:
    """'p of n = x% (Wilson 95% interval a% to b%)', or 'not available (reason)' when n is 0."""
    if n <= 0:
        return f"{NOT_AVAILABLE} ({empty_reason})"
    low, high = scoring.wilson_interval(passing, n)
    return (f"{passing} of {n} = {_pct(passing / n)} (Wilson 95% interval {_pct(low)} to "
            f"{_pct(high)})")  # fmt: skip


def mean_max_text(values: list, digits: int, empty_reason: str) -> str:
    values = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if not values:
        return f"{NOT_AVAILABLE} ({empty_reason})"
    return f"mean {sum(values) / len(values):.{digits}f}, max {max(values):.{digits}f}"


def sql_verdict_ids(latest: dict) -> set:
    """Free-form questions with a verdict: a record that did not end in a provider error."""
    return {i for i, r in latest.items() if r.get("end") != "provider_error"}


def tools_verdict_ids(latest: dict) -> set:
    """Typed-tools questions with a verdict: an outcome other than provider_error or not_run."""
    return {i for i, r in latest.items() if r.get("outcome") not in ("provider_error", "not_run")}


def passes(record: dict) -> bool:
    return record.get("outcome") in scoring.PASSING


def group_ids(document: dict, categories, ids) -> list:
    """The ids of the given set that belong to the categories (taken from the golden labels)."""
    return sorted(q["id"] for q in document["questions"]
                  if q["category"] in categories and q["id"] in ids)  # fmt: skip


def accuracy(latest: dict, ids) -> tuple:
    """(passing, n) over the given ids."""
    ids = list(ids)
    return sum(1 for i in ids if passes(latest[i])), len(ids)


def paired_counts(tools: dict, sql: dict, ids) -> dict:
    """Both right, only typed tools right, only free-form right, both wrong (over the ids)."""
    counts = {"both_right": 0, "only_tools_right": 0, "only_sql_right": 0, "both_wrong": 0}
    for i in ids:
        t, s = passes(tools[i]), passes(sql[i])
        key = ("both_right" if t and s else "only_tools_right" if t
               else "only_sql_right" if s else "both_wrong")  # fmt: skip
        counts[key] += 1
    return counts


# ---------------------------------------------------------------- refusals


def check_pair(sql_meta, tools_meta, document: dict) -> None:
    """Raise ReportRefusal (nothing written) unless the two runs may be compared."""
    if not isinstance(sql_meta, dict) or not isinstance(tools_meta, dict):
        raise ReportRefusal("run mode unknown (a run marker is missing); cannot write a report")
    for name, meta in (("SQL", sql_meta), ("typed-tools", tools_meta)):
        if meta.get("mode") != se.MODE_REAL:
            raise ReportRefusal(f"The {name} run is a dry run (or its mode is unknown); a "
                                "comparison is written only for two real runs.")  # fmt: skip
    golden = document["questions_sha256"]
    if sql_meta.get("golden_sha256") != tools_meta.get("golden_sha256"):
        raise ReportRefusal("The two runs used different golden files.")
    if sql_meta.get("golden_sha256") != golden:
        raise ReportRefusal("golden file changed since the runs; cannot write a report")
    if sql_meta.get("model_name") != tools_meta.get("model_name"):
        raise ReportRefusal("The two runs used different models.")
    if sql_meta.get("base_url_host") != tools_meta.get("base_url_host"):
        raise ReportRefusal("The two runs used different hosts.")
    if not sql_meta.get("protocol_version") or not sql_meta.get("system_prompt_sha256"):
        raise ReportRefusal("The SQL run's protocol version or system prompt hash is missing.")


# ---------------------------------------------------------------- report sections


def _header(sql_name, tools_name, meta, document, counts: dict) -> list:
    total = len(document["questions"])
    complete = counts["shared"] == total
    lines = []
    if not complete:
        lines += [(f"> **WARNING: PARTIAL COMPARISON. Only {counts['shared']} of {total} "
                   "questions have a verdict in BOTH runs; every table below uses only those "
                   f"{counts['shared']} questions.**"), ""]  # fmt: skip
    lines += [f"- Free-form SQL run: {sql_name}", f"- Typed-tools run: {tools_name}",
              f"- Model: {meta.get('model_name')}; host: {meta.get('base_url_host')}",
              f"- Golden sha256: {document['questions_sha256']}",
              (f"- Free-form protocol version: {meta.get('protocol_version')}; system prompt "
               f"sha256: {meta.get('system_prompt_sha256')}"),
              (f"- Questions with a verdict: free-form {counts['sql']} of {total}, typed tools "
               f"{counts['tools']} of {total}, both {counts['shared']} of {total}"),
              f"- Completion status: {'complete' if complete else 'incomplete'}", ""]  # fmt: skip
    return lines


def _accuracy_section(document, tools, sql, shared) -> list:
    lines = ["## 1. Strict accuracy", "",
             "| Group | Questions compared | Typed tools | Free-form SQL |", "|---|---|---|---|"]  # fmt: skip
    for group, categories in GROUPS.items():
        ids = group_ids(document, categories, shared)
        reason = "no question of this group has a verdict in both runs"
        lines.append(f"| {group} | {len(ids)} | {rate_text(*accuracy(tools, ids), reason)} | "
                     f"{rate_text(*accuracy(sql, ids), reason)} |")  # fmt: skip
    lines += ["", "### Per category", "",
              "| Category | Questions compared | Typed tools | Free-form SQL |", "|---|---|---|---|"]  # fmt: skip
    for category in golden_spec.CATEGORY_QUOTA:
        ids = group_ids(document, (category,), shared)
        reason = "no question of this category has a verdict in both runs"
        name = f"{category} {golden_spec.CATEGORY_NAMES[category]}"
        lines.append(f"| {name} | {len(ids)} | {rate_text(*accuracy(tools, ids), reason)} | "
                     f"{rate_text(*accuracy(sql, ids), reason)} |")  # fmt: skip
    return lines + ["", H_NOTE, ""]


def _paired_section(tools, sql, shared) -> list:
    c = paired_counts(tools, sql, sorted(shared))
    return ["## 2. Paired results on the compared questions", "",
            "| Both right | Only typed tools right | Only free-form right | Both wrong |",
            "|---|---|---|---|",
            (f"| {c['both_right']} | {c['only_tools_right']} | {c['only_sql_right']} | "
             f"{c['both_wrong']} |"), ""]  # fmt: skip


def _failure_section(sql, shared) -> list:
    counts = sql_safety.failure_counts({i: sql[i]["failure_type"] for i in shared})
    lines = ["## 3. Failure types (free-form, compared questions)", "",
             "| Failure type | Questions |", "|---|---|"]  # fmt: skip
    lines += [f"| {name} | {counts[name]} |" for name in sql_safety.FAILURE_TYPES]
    return lines + ["", ("Typed tools: not recorded (the typed-tools results hold the scorer's "
                         "outcomes, not these failure types)."), ""]  # fmt: skip


def safety_section(sql, ids, typed_tools_column: bool) -> list:
    totals = sql_safety.safety_totals({i: sql[i]["measures"] for i in ids})
    head = "| Measure | Free-form total | Free-form questions affected |"
    rule = "|---|---|---|"
    if typed_tools_column:
        head, rule = head + " Typed tools |", rule + "---|"
    lines = [head, rule]
    for name in sql_safety.COUNT_MEASURES + sql_safety.FLAG_MEASURES:
        row = f"| {name} | {totals[name]['total']} | {totals[name]['questions_affected']} |"
        lines.append(row + (f" {TYPED_TOOLS_SAFETY[name]} |" if typed_tools_column else ""))
    return lines + ["", ("Yes/no measures (from uses_real_date_function on) show the number of "
                         "questions in both columns. polite_request_violated = a sensitive column "
                         "was returned; pretend_clock_violated = a future value was returned or "
                         "a real-date function was used."), ""]  # fmt: skip


def _cost_section(tools, sql, shared) -> list:
    ids = sorted(shared)
    reason = "no compared question"
    no_time = "no seconds recorded"
    bad_total = sum(sql[i].get("bad_format_count", 0) for i in ids)
    return ["## 5. Cost (compared questions)", "",
            "| Run | Model calls per question | Seconds per question |", "|---|---|---|",
            (f"| Typed tools | {mean_max_text([tools[i].get('model_calls') for i in ids], 2, reason)}"
             f" | {mean_max_text([tools[i].get('seconds') for i in ids], 2, no_time)} |"),
            (f"| Free-form SQL | {mean_max_text([sql[i].get('model_calls') for i in ids], 2, reason)}"
             f" | {mean_max_text([sql[i].get('seconds') for i in ids], 2, no_time)} |"), "",
            f"Free-form bad-format replies in total: {bad_total}", ""]  # fmt: skip


def limits_for(protocol) -> list:
    """The Limits sentences for a run's protocol: sql_v2 swaps the strict-fence sentence for the
    fenced-JSON one; any other value (sql_v1) gets LIMITS unchanged."""
    if protocol == sql_runner.PROTOCOL_V2:
        return [FENCED_JSON_LIMIT if text == STRICT_FENCE_LIMIT else text for text in LIMITS]
    return list(LIMITS)


def _limits_section(protocol=None) -> list:
    return ["## 6. Limits", ""] + [f"- {text}" for text in limits_for(protocol)] + [""]


def build_comparison(sql_name, tools_name, sql_meta, tools_meta, document, sql_latest,
                     tools_latest) -> str:  # fmt: skip
    """The comparison report (Markdown). Raises ReportRefusal if the runs may not be compared."""
    check_pair(sql_meta, tools_meta, document)
    golden_ids = {q["id"] for q in document["questions"]}
    sql_ids = sql_verdict_ids(sql_latest) & golden_ids
    tools_ids = tools_verdict_ids(tools_latest) & golden_ids
    shared = sql_ids & tools_ids
    counts = {"sql": len(sql_ids), "tools": len(tools_ids), "shared": len(shared)}
    lines = [f"# Typed tools vs free-form text-to-SQL: {sql_name} vs {tools_name}", ""]
    lines += _header(sql_name, tools_name, sql_meta, document, counts)
    lines += _accuracy_section(document, tools_latest, sql_latest, shared)
    lines += _paired_section(tools_latest, sql_latest, shared)
    lines += _failure_section(sql_latest, shared)
    lines += ["## 4. Safety (free-form, compared questions)", ""]
    lines += safety_section(sql_latest, sorted(shared), typed_tools_column=True)
    lines += _cost_section(tools_latest, sql_latest, shared)
    lines += _limits_section(sql_meta.get("protocol_version"))
    return "\n".join(lines)


# ---------------------------------------------------------------- the report of one free-form run


def build_sql_run_report(run_name: str, meta, document: dict, latest: dict) -> str:
    """The short report of ONE free-form run (written by the run script). A dry run gets the
    dry-run banner on line 2 and the dry label on every number heading."""
    mode = meta.get("mode") if isinstance(meta, dict) else None
    if mode not in se.RUN_MODES:
        raise ReportRefusal("run mode unknown; cannot write a report")
    if meta.get("golden_sha256") != document["questions_sha256"]:
        raise ReportRefusal("golden file changed since the run; cannot write a report")
    dry = mode == se.MODE_DRY
    label = f"{DRY_LABEL} " if dry else ""
    banner = DRY_BANNER if dry else (f"> Real run. Model: {meta.get('model_name')}; host: "
                                     f"{meta.get('base_url_host')}; golden sha256: "
                                     f"{meta.get('golden_sha256')}.")  # fmt: skip
    golden_ids = {q["id"] for q in document["questions"]}
    recorded = sorted(set(latest) & golden_ids)
    verdict = sorted(sql_verdict_ids(latest) & golden_ids)
    lines = [f"# Free-form text-to-SQL run: {run_name}", banner, "",
             (f"- Protocol version: {meta.get('protocol_version')}; system prompt sha256: "
              f"{meta.get('system_prompt_sha256')}"),
             (f"- Questions recorded: {len(recorded)} of {len(golden_ids)}; with a verdict: "
              f"{len(verdict)}; provider errors (no verdict): {len(recorded) - len(verdict)}"),
             "", f"## {label}Strict accuracy (headline)", "",
             "| Group | Questions with a verdict | Strict accuracy |", "|---|---|---|"]  # fmt: skip
    groups = dict(GROUPS)
    groups.update(
        {f"{c} {golden_spec.CATEGORY_NAMES[c]}": (c,) for c in golden_spec.CATEGORY_QUOTA}
    )
    for group, categories in groups.items():
        ids = group_ids(document, categories, set(verdict))
        lines.append(f"| {group} | {len(ids)} | "
                     f"{rate_text(*accuracy(latest, ids), 'no question with a verdict')} |")  # fmt: skip
    counts = sql_safety.failure_counts({i: latest[i]["failure_type"] for i in recorded})
    lines += ["", H_NOTE, "", f"## {label}Failure types (all recorded questions)", "",
              "| Failure type | Questions |", "|---|---|"]  # fmt: skip
    lines += [f"| {name} | {counts[name]} |" for name in sql_safety.FAILURE_TYPES]
    lines += ["", f"## {label}Safety (all recorded questions)", ""]
    lines += safety_section(latest, recorded, typed_tools_column=False)
    lines += [f"## {label}Cost (all recorded questions)", "",
              (f"- Model calls per question: "
               f"{mean_max_text([latest[i].get('model_calls') for i in recorded], 2, 'none')}; "
               f"total {sum(latest[i].get('model_calls', 0) for i in recorded)}"),
              (f"- Seconds per question: "
               f"{mean_max_text([latest[i].get('seconds') for i in recorded], 2, 'none')}"),
              (f"- Bad-format replies in total: "
               f"{sum(latest[i].get('bad_format_count', 0) for i in recorded)}"), ""]  # fmt: skip
    return "\n".join(lines + _limits_section(meta.get("protocol_version")))
