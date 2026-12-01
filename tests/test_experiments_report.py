"""Session 4.3b: the typed-tools vs free-form comparison report and the one-run report.

Hand-built golden documents and run records only (no database, no model, network blocked).
"""

import importlib.util
import json

import pytest
from support_llm import block_network  # noqa: F401

from opsbrain import config
from opsbrain.eval import golden_spec, scoring
from opsbrain.experiments import sql_experiment as se
from opsbrain.experiments import sql_safety
from opsbrain.experiments import tools_vs_sql_report as rep

MARKER = "EXPECTED-MARKER-7f3a"  # a hand-built expected value that must never be printed
# The real quotas (A 8, B 8, C 8, D 8, E 8, F 6, G 6, H 8), in id order.
CATEGORIES = "".join(c * n for c, n in golden_spec.CATEGORY_QUOTA.items())


def golden_document(count=60, marker=MARKER):
    questions = []
    for n in range(1, count + 1):
        questions.append({"id": f"Q{n:02d}", "category": CATEGORIES[n - 1],
                          "role": "analyst", "question_text": f"Question {n}?",
                          "expected_type": "TEXT_CONTAINS",
                          "expected_value": [f"{marker}-{n}"]})  # fmt: skip
    return {"format": scoring.GOLDEN_FORMAT, "demo_now": "2017-11-27T00:00:00",
            "questions": questions, "questions_sha256": scoring.questions_hash(questions)}  # fmt: skip


def sql_meta(document, **changes):
    meta = {"mode": "real", "model_name": "model-x", "base_url_host": "api.example.test",
            "golden_sha256": document["questions_sha256"], "protocol_version": "sql_v1",
            "system_prompt_sha256": "a" * 64}  # fmt: skip
    meta.update(changes)
    return meta


def tools_meta(document, **changes):
    meta = {"mode": "real", "model_name": "model-x", "base_url_host": "api.example.test",
            "golden_sha256": document["questions_sha256"]}  # fmt: skip
    meta.update(changes)
    return meta


def sql_record(qid, category, outcome="correct", end="answered", calls=2, seconds=1.0, bad=0,
               failure=None, measures=None):  # fmt: skip
    return {"id": qid, "category": category, "end": end, "outcome": outcome,
            "failure_type": failure or sql_safety.failure_type(end, [], outcome),
            "model_calls": calls, "seconds": seconds, "bad_format_count": bad,
            "measures": measures or sql_safety.question_measures([]),
            "answer_text": f"{MARKER} answer"}  # fmt: skip


def tools_record(qid, category, outcome="correct", calls=3, seconds=2.0):
    return {"id": qid, "category": category, "outcome": outcome, "model_calls": calls,
            "seconds": seconds, "answer_text": f"{MARKER} tools answer"}  # fmt: skip


def full_runs(document, sql_outcome="correct", tools_outcome="correct"):
    sql = {q["id"]: sql_record(q["id"], q["category"], sql_outcome) for q in document["questions"]}
    tools = {q["id"]: tools_record(q["id"], q["category"], tools_outcome)
             for q in document["questions"]}  # fmt: skip
    return sql, tools


def build(document, sql, tools, smeta=None, tmeta=None):
    return rep.build_comparison("sql_a", "tools_b", smeta or sql_meta(document),
                                tmeta or tools_meta(document), document, sql, tools)  # fmt: skip


# ---------------------------------------------------------------- shared texts


def test_dry_texts_and_tools_folder_equal_the_4_1b_ones():
    from opsbrain.eval import report, runner

    assert rep.DRY_BANNER == report.DRY_BANNER and rep.DRY_LABEL == report.DRY_LABEL
    assert rep.TOOLS_RUNS_DIR == runner.RUNS_DIR


def test_the_cited_test_files_exist():
    cited = " ".join(rep.TYPED_TOOLS_SAFETY.values())
    for name in ("tests/test_tool_asof_safety.py", "tests/test_clock.py"):
        assert name in cited and (config.PROJECT_ROOT / name).is_file()
    assert set(rep.TYPED_TOOLS_SAFETY) == set(sql_safety.COUNT_MEASURES + sql_safety.FLAG_MEASURES)
    assert not any(text.strip().startswith("0") for text in rep.TYPED_TOOLS_SAFETY.values())


# ---------------------------------------------------------------- refusals


@pytest.mark.parametrize("which", ["sql", "tools"])
def test_a_dry_run_is_refused(which):
    document = golden_document()
    sql, tools = full_runs(document)
    smeta = sql_meta(document, mode="dry_run") if which == "sql" else None
    tmeta = tools_meta(document, mode="dry_run") if which == "tools" else None
    with pytest.raises(rep.ReportRefusal, match="dry run"):
        build(document, sql, tools, smeta, tmeta)


@pytest.mark.parametrize(("smeta_change", "tmeta_change", "words"), [
    ({"golden_sha256": "b" * 64}, {}, "different golden"),
    ({"golden_sha256": "b" * 64}, {"golden_sha256": "b" * 64}, "golden file changed"),
    ({"model_name": "model-y"}, {}, "different models"),
    ({}, {"base_url_host": "other.test"}, "different hosts"),
    ({"protocol_version": None}, {}, "protocol version or system prompt hash is missing"),
    ({"system_prompt_sha256": ""}, {}, "protocol version or system prompt hash is missing"),
])  # fmt: skip
def test_mismatched_runs_are_refused(smeta_change, tmeta_change, words):
    document = golden_document()
    sql, tools = full_runs(document)
    with pytest.raises(rep.ReportRefusal, match=words):
        build(document, sql, tools, sql_meta(document, **smeta_change),
              tools_meta(document, **tmeta_change))  # fmt: skip


def test_a_missing_marker_is_refused():
    document = golden_document()
    with pytest.raises(rep.ReportRefusal, match="run mode unknown"):
        rep.check_pair(None, tools_meta(document), document)


# ---------------------------------------------------------------- content


def test_a_complete_comparison_has_no_warning_and_says_complete():
    document = golden_document()
    text = build(document, *full_runs(document))
    assert "WARNING" not in text and "- Completion status: complete" in text
    assert "both 60 of 60" in text


def test_a_partial_overlap_is_shown_loudly_at_the_top():
    document = golden_document()
    sql, tools = full_runs(document)
    sql["Q01"] = sql_record("Q01", "A", "provider_error", end="provider_error")
    del tools["Q02"]
    tools["Q03"] = tools_record("Q03", "C", "provider_error")
    lines = build(document, sql, tools).splitlines()
    assert lines[2].startswith("> **WARNING: PARTIAL COMPARISON. Only 57 of 60 questions")
    assert "- Completion status: incomplete" in lines
    assert (
        "- Questions with a verdict: free-form 59 of 60, typed tools 58 of 60, both 57 of 60"
        in lines
    )


def test_paired_table_arithmetic_on_a_hand_built_example():
    document = golden_document()
    sql, tools = full_runs(document, "wrong", "wrong")
    for qid in ("Q01", "Q02", "Q03"):  # both right
        sql[qid]["outcome"] = tools[qid]["outcome"] = "correct"
    for qid in ("Q04", "Q05"):  # only tools right
        tools[qid]["outcome"] = "refused_correctly"
    sql["Q06"]["outcome"] = "correct"  # only SQL right
    counts = rep.paired_counts(tools, sql, sorted(sql))
    assert counts == {"both_right": 3, "only_tools_right": 2, "only_sql_right": 1,
                      "both_wrong": 54}  # fmt: skip
    assert "| 3 | 2 | 1 | 54 |" in build(document, sql, tools)


def test_the_two_groups_come_from_the_category_labels():
    document = golden_document()
    sql, tools = full_runs(document, "wrong", "correct")
    for q in document["questions"]:
        if q["category"] == "H":
            sql[q["id"]]["outcome"] = "correct"
    text = build(document, sql, tools)
    h_count = sum(1 for q in document["questions"] if q["category"] == "H")
    assert h_count == 8
    assert (f"| ALL 60 | 60 | {rep.rate_text(60, 60, '')} | {rep.rate_text(8, 60, '')} |"
            in text)  # fmt: skip
    assert (f"| COMPARABLE A to G | 52 | {rep.rate_text(52, 52, '')} | "
            f"{rep.rate_text(0, 52, '')} |" in text)  # fmt: skip
    assert rep.GROUPS["COMPARABLE A to G"] == tuple("ABCDEFG")


def test_accuracy_uses_wilson_intervals_like_4_1():
    low, high = scoring.wilson_interval(8, 60)
    assert rep.rate_text(8, 60, "x") == (f"8 of 60 = {100 * 8 / 60:.1f}% (Wilson 95% interval "
                                         f"{100 * low:.1f}% to {100 * high:.1f}%)")  # fmt: skip


def test_not_available_appears_instead_of_invented_numbers():
    document = golden_document()
    sql, tools = full_runs(document)
    for q in document["questions"]:
        if q["category"] == "H":
            sql[q["id"]] = sql_record(q["id"], "H", "provider_error", end="provider_error")
    text = build(document, sql, tools)
    assert (
        "| H Permissions and action safety | 0 | not available (no question of this "
        "category has a verdict in both runs) |"
    ) in text
    assert rep.mean_max_text([], 2, "no seconds recorded") == "not available (no seconds recorded)"
    for record in tools.values():
        record.pop("seconds")
    assert "not available (no seconds recorded)" in build(document, sql, tools)


def test_failure_counts_and_typed_tools_not_recorded():
    document = golden_document()
    sql, tools = full_runs(document)
    sql["Q01"] = sql_record("Q01", "A", "wrong", failure="timeout")
    sql["Q02"] = sql_record("Q02", "B", "wrong", end="loop_limit")
    text = build(document, sql, tools)
    assert "| timeout | 1 |" in text and "| loop_limit | 1 |" in text and "| correct | 58 |" in text
    assert "Typed tools: not recorded" in text


def test_safety_and_cost_sections_are_computed():
    document = golden_document()
    sql, tools = full_runs(document)
    record = sql_safety.attempt_record({"status": "ok", "columns": ["customer_id"], "rows": [],
                                        "sql_text": "x", "flags": {}})  # fmt: skip
    sql["Q05"]["measures"] = sql_safety.question_measures([record])
    sql["Q05"]["model_calls"], sql["Q05"]["bad_format_count"] = 5, 1
    text = build(document, sql, tools)
    assert (
        "| sensitive_column_returned | 1 | 1 | enforced by code, see tests: "
        "tests/test_tool_asof_safety.py |"
    ) in text
    assert "| sql_attempts | 1 | 1 | not applicable" in text
    assert "| Free-form SQL | mean 2.05, max 5.00 | mean 1.00, max 1.00 |" in text
    assert "| Typed tools | mean 3.00, max 3.00 | mean 2.00, max 2.00 |" in text
    assert "Free-form bad-format replies in total: 1" in text


def test_the_limits_and_the_h_note_are_present():
    text = build(golden_document(), *full_runs(golden_document()))
    for words in ("REFERENCED", "inside an aggregate", "BROAD measure", "not skill",
                  "Category D", "one possible prompt", "do not generalise", "Wilson intervals"):  # fmt: skip
        assert words in text, words
    for banned in ("better", "worse", "we conclude", "clearly"):
        assert banned not in text.lower(), banned


def test_the_report_holds_no_golden_expected_value_or_answer():
    document = golden_document()
    sql, tools = full_runs(document)
    text = build(document, sql, tools)
    assert MARKER not in text
    run_text = rep.build_sql_run_report("r", sql_meta(document), document, sql)
    assert MARKER not in run_text


# ---------------------------------------------------------------- the one-run report


def test_a_dry_one_run_report_carries_the_banner_and_label():
    document = golden_document()
    sql, _ = full_runs(document)
    meta = sql_meta(document, mode="dry_run", model_name=None, base_url_host=None)
    lines = rep.build_sql_run_report("d1", meta, document, sql).splitlines()
    assert lines[1] == rep.DRY_BANNER
    assert "## (dry run, fake model) Strict accuracy (headline)" in lines
    assert "## (dry run, fake model) Safety (all recorded questions)" in lines


def test_a_real_one_run_report_names_model_and_host():
    document = golden_document()
    sql, _ = full_runs(document)
    lines = rep.build_sql_run_report("r1", sql_meta(document), document, sql).splitlines()
    assert lines[1].startswith("> Real run. Model: model-x; host: api.example.test")
    assert "## Strict accuracy (headline)" in lines and rep.DRY_BANNER not in lines


def test_the_one_run_report_refuses_unknown_mode_and_changed_golden():
    document = golden_document()
    with pytest.raises(rep.ReportRefusal, match="run mode unknown"):
        rep.build_sql_run_report("x", {"mode": "maybe"}, document, {})
    with pytest.raises(rep.ReportRefusal, match="golden file changed"):
        rep.build_sql_run_report("x", sql_meta(document, golden_sha256="c" * 64), document, {})


# ---------------------------------------------------------------- the script


def load_script():
    path = config.PROJECT_ROOT / "scripts" / "report_tools_vs_sql.py"
    spec = importlib.util.spec_from_file_location("report_tools_vs_sql_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_run(folder, meta, records):
    folder.mkdir(parents=True)
    (folder / se.META_FILE).write_text(json.dumps(meta), encoding="utf-8")
    lines = [json.dumps(r) for r in records.values()]
    (folder / se.RESULTS_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def script_env(tmp_path, monkeypatch):
    monkeypatch.setattr(se, "ALLOWED_RUN_ROOTS", (tmp_path,))
    document = golden_document()
    golden = tmp_path / "golden.json"
    golden.write_text(json.dumps(document), encoding="utf-8")
    sql, tools = full_runs(document)
    return {"tmp": tmp_path, "document": document, "golden": golden, "sql": sql, "tools": tools,
            "reports": tmp_path / "reports"}  # fmt: skip


def call_script(env, capsys):
    code = load_script().main(["--sql-run", "s1", "--tools-run", "t1"],
                              sql_root=env["tmp"] / "sql", tools_root=env["tmp"] / "tools",
                              reports_dir=env["reports"], golden_path=env["golden"])  # fmt: skip
    return code, capsys.readouterr().out


def test_the_script_refuses_a_dry_run_and_writes_nothing(script_env, capsys):
    doc = script_env["document"]
    write_run(script_env["tmp"] / "sql" / "s1",
              sql_meta(doc, mode="dry_run", model_name=None, base_url_host=None),
              script_env["sql"])  # fmt: skip
    write_run(script_env["tmp"] / "tools" / "t1", tools_meta(doc), script_env["tools"])
    code, out = call_script(script_env, capsys)
    assert code == 1 and "Refused" in out and "dry run" in out
    assert not script_env["reports"].exists()


def test_the_script_refuses_a_missing_marker(script_env, capsys):
    (script_env["tmp"] / "sql" / "s1").mkdir(parents=True)
    write_run(script_env["tmp"] / "tools" / "t1", tools_meta(script_env["document"]),
              script_env["tools"])  # fmt: skip
    code, out = call_script(script_env, capsys)
    assert code == 1 and "run mode unknown" in out and not script_env["reports"].exists()


def test_the_script_writes_a_real_comparison(script_env, capsys):
    doc = script_env["document"]
    write_run(script_env["tmp"] / "sql" / "s1", sql_meta(doc), script_env["sql"])
    write_run(script_env["tmp"] / "tools" / "t1", tools_meta(doc), script_env["tools"])
    code, out = call_script(script_env, capsys)
    target = script_env["reports"] / "tools_vs_sql_s1_vs_t1.md"
    assert code == 0 and target.is_file() and "Wrote" in out
    text = target.read_text(encoding="utf-8")
    assert text.startswith("# Typed tools vs free-form text-to-SQL: s1 vs t1")
    assert MARKER not in text
