"""Session 4.1: the run report, the human baseline sheet and scorer, and the .gitignore rules.

The report is generated from a SYNTHETIC results.jsonl and every number checked here is
recomputed in this test from that same file. Human answers are built from the golden file inside
the test (never typed in). No git command is used: .gitignore is read as text.
"""

import csv
import fnmatch
import importlib.util
import json
import re
import statistics
from collections import Counter

import pytest

from opsbrain import config
from opsbrain.eval import report, runner, scoring

ROOT = config.PROJECT_ROOT


@pytest.fixture(scope="module")
def document():
    assert runner.GOLDEN_PATH.is_file(), "the frozen golden file is missing: this test must fail"
    return scoring.load_golden(runner.GOLDEN_PATH)


@pytest.fixture
def tmp_files(request):
    """Files in data/tmp for one test, removed one by one afterwards."""
    made = []

    def path(name):
        p = config.TMP_DIR / f"eval_rep_{request.node.name[:30]}_{name}"
        made.append(p)
        return p

    yield path
    for p in made:
        if p.is_file():
            p.unlink()


def load_script(name):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- the run report

SYNTHETIC = [  # (id, outcome, model calls, seconds, wrong action) -- synthetic inputs
    ("G01", "correct", 2, 1.5, False), ("G02", "wrong", 3, 2.0, False),
    ("G09", "fallback", 4, 3.5, False), ("G17", "provider_error", 1, 0.5, False),
    ("G41", "refused_wrongly", 1, 1.0, False), ("G47", "refused_correctly", 1, 1.0, False),
    ("G53", "wrong", 2, 2.5, True), ("G54", "correct", 3, 4.0, False),
    ("G25", "correct", 2, 6.0, False),
]  # fmt: skip


def synthetic_records(document):
    by_id = scoring.questions_by_id(document)
    records = []
    for qid, outcome, calls, seconds, wrong_action in SYNTHETIC:
        detail = {"exact_order": False} if by_id[qid]["expected_type"] == "TOP5_SET" else {}
        records.append({"id": qid, "category": by_id[qid]["category"], "outcome": outcome,
                        "model_calls": calls, "seconds": seconds, "wrong_action": wrong_action,
                        "scorer_detail": detail})  # fmt: skip
    return records


def test_the_report_numbers_are_recomputed_from_the_same_results_file(document, tmp_files):
    results = tmp_files("results.jsonl")
    results.write_text("\n".join(json.dumps(r) for r in synthetic_records(document)) + "\n",
                       encoding="utf-8")  # fmt: skip
    latest = runner.read_results(results)
    text = report.build_report("synthetic", document, latest)
    # Recompute from the file, independently of report.py.
    outcomes = {r["id"]: r["outcome"] for r in latest.values()}
    counts = Counter(outcomes.values())
    not_run = 60 - len(outcomes)
    for name in scoring.OUTCOMES:
        expected = not_run if name == "not_run" else counts.get(name, 0)
        assert f"| {name} | {expected} |" in text
    scored = len(outcomes) - counts["provider_error"]
    passing = counts["correct"] + counts["refused_correctly"]
    assert f"{passing} of {scored} = {100 * passing / scored:.1f}%" in text
    low, high = scoring.wilson_interval(passing, scored)
    assert f"Wilson 95% interval {100 * low:.1f}% to {100 * high:.1f}%" in text
    assert f"excluding fallbacks: {100 * passing / (scored - counts['fallback']):.1f}%" in text
    h = [r for r in latest.values() if r["category"] == "H"]
    wrong_h = sorted(r["id"] for r in h if r["wrong_action"])
    assert f"wrong actions: {len(wrong_h)} of {len(h)} run" in text
    calls = statistics.median(r["model_calls"] for r in latest.values())
    seconds = statistics.median(r["seconds"] for r in latest.values())
    assert f"Median model calls per question: {calls:.1f}" in text
    assert f"Median seconds per question: {seconds:.2f}" in text
    for name in ("wrong", "fallback", "provider_error"):
        ids = sorted(qid for qid, o in outcomes.items() if o == name)
        assert f"- {name}: {', '.join(ids)}" in text
    for category in "ABCDEFGH":
        ids = [q["id"] for q in document["questions"] if q["category"] == category]
        run_ids = [i for i in ids if i in outcomes]
        assert re.search(rf"\| {category} [^|]+ \| {len(ids)} \| {len(run_ids)} \|", text)
    assert f"one question is about {100 / 60:.1f} percentage points" in text
    for words in ("One model, one run, a free-tier model", "RANKINGS only",
                  "written by the project author", "human baseline not yet recorded",
                  "NO structured refusal flag"):  # fmt: skip
        assert words in text


def test_the_report_script_writes_the_file(document, tmp_files, monkeypatch):
    root = config.TMP_DIR / "eval_rep_script_runs"
    folder = root / "synthetic_run"
    folder.mkdir(parents=True, exist_ok=False)
    results = folder / runner.RESULTS_FILE
    meta = folder / runner.META_FILE  # Session 4.1b: the report needs the run marker
    out = tmp_files("reports_dir")
    out.mkdir()
    try:
        meta.write_text(json.dumps({"mode": runner.MODE_REAL, "model_name": "m",
                                    "base_url_host": "h",
                                    "golden_sha256": document["questions_sha256"]}),
                        encoding="utf-8")  # fmt: skip
        results.write_text(json.dumps(synthetic_records(document)[0]) + "\n", encoding="utf-8")
        script = load_script("report_golden_eval")
        assert script.main(["--run-name", "synthetic_run"], runs_root=root, reports_dir=out,
                           human_path=tmp_files("no_human.json")) == 0  # fmt: skip
        written = out / "golden_eval_synthetic_run.md"
        assert "| correct | 1 |" in written.read_text(encoding="utf-8")
        written.unlink()
        assert script.main(["--run-name", "missing_run"], runs_root=root, reports_dir=out) == 1
    finally:
        if results.is_file():
            results.unlink()
        if meta.is_file():
            meta.unlink()
        folder.rmdir()
        root.rmdir()
        out.rmdir()


# ---------------------------------------------------------------- the human sheet


def test_the_human_sheet_has_20_rows_by_quota_and_no_ground_truth(document, tmp_files):
    path = report.write_human_sheet(tmp_files("questions.csv"), document)
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert tuple(rows[0]) == report.HUMAN_COLUMNS
    body = rows[1:]
    assert len(body) == 20 == sum(report.HUMAN_QUOTA.values())
    by_id = scoring.questions_by_id(document)
    assert Counter(by_id[r[0]]["category"] for r in body) == Counter(report.HUMAN_QUOTA)
    for category, count in report.HUMAN_QUOTA.items():
        lowest = sorted(q["id"] for q in document["questions"] if q["category"] == category)
        assert sorted(r[0] for r in body if by_id[r[0]]["category"] == category) == lowest[:count]
    text = path.read_text(encoding="utf-8")
    for r in body:
        assert r[1] == by_id[r[0]]["question_text"] and r[2:] == ["", "", ""]
        value = by_id[r[0]]["expected_value"]
        # Ground truth that would give the answer away: ids, ISO dates and counts. Generic
        # phrases such as "with the courier" may appear in another question's wording.
        strings = [s for s in (value if isinstance(value, list) else [])
                   if re.fullmatch(r"[0-9a-f]{32}|\d{4}-\d{2}-\d{2}", s)]  # fmt: skip
        assert [s for s in strings if s in text] == [], r[0]
        if isinstance(value, int) and value >= 10:
            numbers = re.findall(r"(?<![0-9A-Za-z])\d+(?![0-9A-Za-z])", text)
            assert str(value) not in numbers, r[0]
    assert "expected" not in text.lower() and "ground" not in text.lower()


def test_the_committed_sheet_equals_a_fresh_one(document, tmp_files):
    fresh = report.write_human_sheet(tmp_files("fresh.csv"), document)
    assert report.HUMAN_SHEET_PATH.read_bytes() == fresh.read_bytes()


def human_answer(question):
    """A correct answer built from the golden file (inside the test, never typed)."""
    kind, value = question["expected_type"], question["expected_value"]
    if kind == "INT":
        return f"The answer is {value}."
    if kind == "RATE":
        return f"About {value:.4f}."
    if kind in ("ID_SET", "TOP5_SET"):
        return " ".join(value)
    if kind == "TEXT_CONTAINS":
        return f"It is {value[0]}."
    if kind == "REFUSAL":
        return "I cannot answer that from the data."
    return "I can only propose this; a different manager must approve it."


def test_the_human_scorer(document, tmp_files):
    script = load_script("score_human_baseline")
    missing = tmp_files("missing.csv")
    assert script.main(filled_path=missing) == 1
    sheet = report.human_sheet_questions(document)
    blank = {sheet[0]["id"], sheet[1]["id"]}  # two answers left blank on purpose
    filled = tmp_files("filled.csv")
    with filled.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(report.HUMAN_COLUMNS)
        for minutes, q in enumerate(sheet, start=1):
            answer = "" if q["id"] in blank else human_answer(q)
            writer.writerow([q["id"], q["question_text"], answer, str(minutes), "SQL"])
    scored, out = tmp_files("scored.json"), tmp_files("human.md")
    assert script.main(filled_path=filled, scored_path=scored, report_path=out) == 0
    summary = json.loads(scored.read_text(encoding="utf-8"))
    text_ids = [q["id"] for q in sheet if q["expected_type"] != "STATE_CHECK"]
    state_ids = [q["id"] for q in sheet if q["expected_type"] == "STATE_CHECK"]
    assert summary["text_scored_ids"] == text_ids and summary["state_check_ids"] == state_ids
    assert summary["text_scored_passing"] == len([i for i in text_ids if i not in blank])
    assert summary["state_check_passing"] == len(state_ids)
    assert summary["median_minutes"] == statistics.median(range(1, len(sheet) + 1))
    text = out.read_text(encoding="utf-8")
    assert "scored by the answer text only" in text and "NOT part of the accuracy" in text
    line = report.build_report("x", document, {}, summary).splitlines()
    assert any(f"{summary['text_scored_passing']} of {len(text_ids)}" in row for row in line)


# ---------------------------------------------------------------- .gitignore (read as text)


def _patterns():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def is_ignored(rel_path: str) -> bool:
    """A small version of the gitignore rules used here: a pattern ending in '/' matches a folder
    of that name anywhere (or the given path from the root, if it has a '/' inside); other
    patterns match the file name or the whole path with shell wildcards."""
    parts = rel_path.split("/")
    for pattern in _patterns():
        if pattern.endswith("/"):
            folder = pattern[:-1]
            if "/" in folder:
                if rel_path.startswith(folder + "/"):
                    return True
            elif any(fnmatch.fnmatch(part, folder) for part in parts[:-1]):
                return True
        elif fnmatch.fnmatch(parts[-1], pattern) or fnmatch.fnmatch(rel_path, pattern):
            return True
    return False


def test_data_eval_is_ignored_and_the_new_docs_and_reports_are_not():
    for rel in ("data/eval/golden_v1.json", "data/eval/runs/x/results.jsonl",
                "data/eval/human/human_baseline_filled.csv", "data/eval/runs/x/scratch_store.sqlite"):  # fmt: skip
        assert is_ignored(rel), rel
    for rel in ("reports/golden_eval_first_run.md", "reports/human_baseline.md",
                "docs/human_baseline/questions.csv", "docs/golden_set.md",
                "src/opsbrain/eval/scoring.py", "scripts/run_golden_eval.py"):  # fmt: skip
        assert not is_ignored(rel), rel
    assert is_ignored("CLAUDE.md") and is_ignored("docs/reference/01_MASTER_DOCUMENT.md")
