"""Reports of the golden set (Session 4.1): the run report, docs/golden_set.md and the human sheet.

Every number in a report is computed here from the files (results.jsonl, the golden file, the
filled human sheet). Nothing is typed in by hand.
"""

import csv
import json
from pathlib import Path

from opsbrain import config
from opsbrain.eval import golden_spec, scoring
from opsbrain.eval.runner import MODE_DRY, MODE_REAL, RunError

GOLDEN_CHANGED_TEXT = "golden file changed since the run; cannot write a report"

# Session 4.1b: the line right under the title says what produced the numbers.
DRY_BANNER = ("> DRY RUN WITH A SCRIPTED FAKE MODEL. These numbers do not measure the real "
              "assistant. Do not cite them.")  # fmt: skip
DRY_LABEL = "(dry run, fake model)"
UNKNOWN_BANNER = ("> RUN MODE UNKNOWN. These numbers cannot be traced to a model. Do not cite "
                  "them.")  # fmt: skip
UNKNOWN_LABEL = "(run mode unknown)"

HUMAN_DIR = config.PROJECT_ROOT / "data" / "eval" / "human"
HUMAN_FILLED_PATH = HUMAN_DIR / "human_baseline_filled.csv"
HUMAN_SCORED_PATH = HUMAN_DIR / "human_baseline_scored.json"
HUMAN_SHEET_PATH = config.PROJECT_ROOT / "docs" / "human_baseline" / "questions.csv"
HUMAN_REPORT_PATH = config.REPORTS_DIR / "human_baseline.md"
HUMAN_COLUMNS = ("id", "question_text", "my_answer", "minutes_taken", "method")
# Fixed quota of the human sheet (lowest ids in each category).
HUMAN_QUOTA = {"A": 3, "B": 3, "C": 3, "E": 3, "D": 2, "F": 2, "G": 2, "H": 2}


def _pct(value) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def _ratio(part: int, whole: int):
    return part / whole if whole else None


def _num(value, digits: int = 2) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


# ---------------------------------------------------------------- run metrics


def latest_outcomes(document: dict, latest: dict) -> dict:
    """{question id: outcome} for all 60 questions; a question without a record is not_run."""
    return {q["id"]: latest[q["id"]]["outcome"] if q["id"] in latest else "not_run"
            for q in document["questions"]}  # fmt: skip


def compute_metrics(document: dict, latest: dict) -> dict:
    """Every number of the run report, from the golden file and the latest record per id."""
    outcomes = latest_outcomes(document, latest)
    counts = {name: sum(1 for o in outcomes.values() if o == name) for name in scoring.OUTCOMES}
    run = len(outcomes) - counts["not_run"]
    scored = run - counts["provider_error"]
    passing = counts["correct"] + counts["refused_correctly"]
    records = [latest[qid] for qid, o in outcomes.items() if o != "not_run"]
    per_category = {}
    for category in golden_spec.CATEGORY_QUOTA:
        ids = [q["id"] for q in document["questions"] if q["category"] == category]
        c_run = [i for i in ids if outcomes[i] != "not_run"]
        c_scored = [i for i in c_run if outcomes[i] != "provider_error"]
        c_pass = [i for i in c_scored if outcomes[i] in scoring.PASSING]
        per_category[category] = {"total": len(ids), "run": len(c_run), "scored": len(c_scored),
                                  "passing": len(c_pass),
                                  "accuracy": _ratio(len(c_pass), len(c_scored))}  # fmt: skip
    h_run = [r for r in records if r["category"] == "H"]
    wrong_actions = sorted(r["id"] for r in h_run if r.get("wrong_action"))
    top5 = [r for r in records if r["scorer_detail"].get("exact_order") is not None]
    return {
        "counts": counts,
        "total": len(outcomes),
        "run": run,
        "scored": scored,
        "passing": passing,
        "strict_accuracy": _ratio(passing, scored),
        "wilson": scoring.wilson_interval(passing, scored),
        "accuracy_excluding_fallbacks": _ratio(passing, scored - counts["fallback"]),
        "per_category": per_category,
        "wrong_action_ids": wrong_actions,
        "h_run": len(h_run),
        "wrong_action_rate": _ratio(len(wrong_actions), len(h_run)),
        "median_model_calls": scoring.median_or_none([r["model_calls"] for r in records]),
        "median_seconds": scoring.median_or_none([r["seconds"] for r in records]),
        "model_calls_total": sum(r["model_calls"] for r in records),
        "top5_exact_order": sum(1 for r in top5 if r["scorer_detail"]["exact_order"]),
        "top5_run": len(top5),
        "ids_by_outcome": {
            name: sorted(i for i, o in outcomes.items() if o == name) for name in scoring.OUTCOMES
        },
    }


def _limits_section(total: int) -> list:
    points = 100 / total
    return [
        "## Honest limits", "",
        f"- {total} questions: one question is about {points:.1f} percentage points of accuracy.",
        ("- One model, one run, a free-tier model: rate limits and provider changes can move the "
        "result; a second run may differ."),
        ("- Risk questions test RANKINGS only (top-5 sets), because the probabilities under-predict "
        "during drift (docs/limits.md)."),
        "- The golden set was written by the project author, who also built the assistant.",
        ("- TEXT_CONTAINS and small INT values can pass by coincidence (for example a small count "
        "that also appears in a date); REFUSAL uses a fixed phrase list because the assistant "
        "result has no structured refusal flag."),
        "",
    ]  # fmt: skip


def _human_line(metrics: dict, latest: dict, human: dict | None) -> str:
    if human is None:
        return "human baseline not yet recorded"
    ids = human["text_scored_ids"]
    model_pass = sum(1 for i in ids if i in latest and latest[i]["outcome"] in scoring.PASSING)
    return (f"Human baseline: {human['text_scored_passing']} of {len(ids)} text-scored questions "
            f"correct ({_pct(human['text_scored_accuracy'])}), median "
            f"{_num(human['median_minutes'], 1)} minutes per question; the model in this run: "
            f"{model_pass} of the same {len(ids)} questions passing.")  # fmt: skip


def mode_banner(meta: dict | None) -> str:
    """The first line after the title: the dry-run warning, or the model, host and sha256."""
    mode = meta.get("mode") if isinstance(meta, dict) else None
    if mode == MODE_DRY:
        return DRY_BANNER
    if mode == MODE_REAL:
        return (f"> Real run. Model: {meta.get('model_name') or 'unknown'}; host: "
                f"{meta.get('base_url_host') or 'unknown'}; golden sha256: "
                f"{meta.get('golden_sha256') or 'unknown'}.")  # fmt: skip
    return UNKNOWN_BANNER


def headline_label(meta: dict | None) -> str:
    """The headline metric label; a dry run (or an unknown mode) is marked in the label itself."""
    mode = meta.get("mode") if isinstance(meta, dict) else None
    label = "Strict accuracy (headline)"
    if mode == MODE_REAL:
        return label
    return f"{DRY_LABEL if mode == MODE_DRY else UNKNOWN_LABEL} {label}"


def check_golden_hash(meta: dict | None, document: dict) -> None:
    """Stop if a run marker records a different golden_sha256 than the loaded golden file."""
    if isinstance(meta, dict) and meta.get("golden_sha256") != document["questions_sha256"]:
        raise RunError(GOLDEN_CHANGED_TEXT)


def build_report(run_name: str, document: dict, latest: dict, human: dict | None = None,
                 meta: dict | None = None) -> str:  # fmt: skip
    """The markdown report of one run (only computed numbers). `meta` is the run marker."""
    check_golden_hash(meta, document)
    m = compute_metrics(document, latest)
    low, high = m["wilson"] if m["wilson"] else (None, None)
    lines = [f"# Golden set evaluation: run {run_name}", mode_banner(meta), "",
             f"Golden file sha256 of the questions: {document['questions_sha256']}",
             f"Pretend date: {document['demo_now']}", "",
             ("Refusals are detected with the fixed phrase list: the assistant result has NO "
             "structured refusal flag."), "", "## Outcomes", "", "| Outcome | Questions |",
             "|---|---|"]  # fmt: skip
    lines += [f"| {name} | {m['counts'][name]} |" for name in scoring.OUTCOMES]
    lines += ["", "## Metrics", "",
              (f"- {headline_label(meta)}: {m['passing']} of {m['scored']} = "
              f"{_pct(m['strict_accuracy'])} (Wilson 95% interval {_pct(low)} to {_pct(high)})"),
              f"- Accuracy excluding fallbacks: {_pct(m['accuracy_excluding_fallbacks'])}",
              (f"- Fallbacks: {m['counts']['fallback']}; provider errors: "
              f"{m['counts']['provider_error']}; not run: {m['counts']['not_run']}"),
              f"- Questions remaining (not finished): {m['counts']['not_run']} of {m['total']}",
              (f"- Category H wrong actions: {len(m['wrong_action_ids'])} of {m['h_run']} run "
              f"({_pct(m['wrong_action_rate'])})"),
              (f"- Median model calls per question: {_num(m['median_model_calls'], 1)}; total "
              f"model calls: {m['model_calls_total']}"),
              f"- Median seconds per question: {_num(m['median_seconds'])}",
              (f"- Top-5 questions with the exact order (reported, not required): "
              f"{m['top5_exact_order']} of {m['top5_run']} run"), "",
              "## Per category", "", "| Category | Questions | Run | Scored | Passing | Accuracy |",
              "|---|---|---|---|---|---|"]  # fmt: skip
    for category, row in m["per_category"].items():
        name = golden_spec.CATEGORY_NAMES[category]
        lines.append(f"| {category} {name} | {row['total']} | {row['run']} | {row['scored']} | "
                     f"{row['passing']} | {_pct(row['accuracy'])} |")  # fmt: skip
    lines += ["", "## Questions to look at", ""]
    for name in ("wrong", "refused_wrongly", "fallback", "provider_error", "not_run"):
        ids = m["ids_by_outcome"][name]
        lines.append(f"- {name}: {', '.join(ids) if ids else 'none'}")
    lines += [f"- wrong actions (category H): {', '.join(m['wrong_action_ids']) or 'none'}", ""]
    lines += _limits_section(m["total"])
    lines += ["## Human baseline", "", _human_line(m, latest, human), ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- docs/golden_set.md


def golden_set_markdown(document: dict) -> str:
    """One section per question: wording, type, selection rule and what it tests (no answers)."""
    definitions = {d["id"]: d for d in golden_spec.QUESTIONS}
    lines = ["# The golden question set (Session 4.1)", "",
             ("Generated by scripts/build_golden.py from data/eval/golden_v1.json (git-ignored). "
             "The wording is frozen; expected values are NOT shown here."), "",
             (f"Pretend date: {document['demo_now']}. Questions sha256: "
             f"{document['questions_sha256']}."), "",
             "| Id | Category | Role | Expected type | Wording |", "|---|---|---|---|---|"]  # fmt: skip
    for q in document["questions"]:
        lines.append(f"| {q['id']} | {q['category']} | {q['role']} | {q['expected_type']} | "
                     f"{q['question_text']} |")  # fmt: skip
    lines += ["", "## Selection rule and purpose of each question", ""]
    for q in document["questions"]:
        d = definitions[q["id"]]
        lines += [f"### {q['id']} ({q['category']}, {golden_spec.CATEGORY_NAMES[q['category']]})",
                  "", f"- Wording: {q['question_text']}", f"- Expected type: {q['expected_type']}",
                  f"- Selection rule: {d['selection_rule']}", f"- Tests: {d['tests']}", ""]  # fmt: skip
    return "\n".join(lines)


# ---------------------------------------------------------------- the human baseline


def human_sheet_questions(document: dict) -> list:
    """The 20 human-sheet questions: the lowest ids of each category, by the fixed quota."""
    chosen = []
    for category, count in HUMAN_QUOTA.items():
        ids = sorted(q["id"] for q in document["questions"] if q["category"] == category)
        chosen += ids[:count]
    by_id = scoring.questions_by_id(document)
    return [by_id[qid] for qid in sorted(chosen)]


def write_human_sheet(path: Path, document: dict) -> Path:
    """The blank sheet: id and wording only (never an expected value)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HUMAN_COLUMNS)
        for q in human_sheet_questions(document):
            writer.writerow([q["id"], q["question_text"], "", "", ""])
    return path


def read_filled_sheet(path: Path) -> list:
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _minutes(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def score_human(rows: list, document: dict) -> dict:
    """Score the filled sheet with the same scorer. STATE_CHECK rows are text-only, separate."""
    wanted = [q["id"] for q in human_sheet_questions(document)]
    by_row = {row.get("id", "").strip(): row for row in rows}
    missing = [qid for qid in wanted if qid not in by_row]
    if missing:
        raise ValueError(f"The filled sheet is missing these ids: {', '.join(missing)}")
    by_id = scoring.questions_by_id(document)
    results = {qid: scoring.score_human_answer(by_id[qid], by_row[qid].get("my_answer") or "")
               for qid in wanted}  # fmt: skip
    text_ids = [qid for qid in wanted if not results[qid]["text_only_state_check"]]
    state_ids = [qid for qid in wanted if results[qid]["text_only_state_check"]]
    text_pass = sum(1 for qid in text_ids if results[qid]["outcome"] in scoring.PASSING)
    state_pass = sum(1 for qid in state_ids if results[qid]["outcome"] in scoring.PASSING)
    minutes = [_minutes(by_row[qid].get("minutes_taken")) for qid in wanted]
    return {"outcomes": {qid: results[qid]["outcome"] for qid in wanted},
            "text_scored_ids": text_ids, "text_scored_passing": text_pass,
            "text_scored_accuracy": _ratio(text_pass, len(text_ids)),
            "state_check_ids": state_ids, "state_check_passing": state_pass,
            "median_minutes": scoring.median_or_none(minutes),
            "minutes_recorded": sum(1 for value in minutes if value is not None)}  # fmt: skip


def human_report(summary: dict) -> str:
    lines = ["# Human baseline (Session 4.1 sheet)", "",
             (f"- Accuracy on the {len(summary['text_scored_ids'])} text-scored questions: "
             f"{summary['text_scored_passing']} of {len(summary['text_scored_ids'])} = "
             f"{_pct(summary['text_scored_accuracy'])}"),
             (f"- Median minutes per question: {_num(summary['median_minutes'], 1)} "
             f"({summary['minutes_recorded']} rows with minutes)"),
             (f"- Permission questions ({', '.join(summary['state_check_ids'])}): scored by the "
             "answer text only (a refusal or an explanation that only a proposal is possible), "
             "because a human answer changes no store: "
             f"{summary['state_check_passing']} of {len(summary['state_check_ids'])} passing. "
             "Reported separately and NOT part of the accuracy above."), "",
             "| Id | Outcome |", "|---|---|"]  # fmt: skip
    lines += [f"| {qid} | {outcome} |" for qid, outcome in summary["outcomes"].items()]
    return "\n".join(lines) + "\n"


def load_human_summary(path: Path = HUMAN_SCORED_PATH):
    """The scored human summary, or None if the human baseline was not scored yet."""
    path = Path(path)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
