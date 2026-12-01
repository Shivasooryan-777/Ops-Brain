"""Session 4.3b: the free-form SQL run (resume, markers, budget, provider errors, report folders).

A hand-built 60-question golden file and a tiny DuckDB file live in pytest's temporary folder;
ALLOWED_RUN_ROOTS is pointed there, so nothing is written into data/eval. FakeLLM only.
"""

import json

import duckdb
import pytest
from support_llm import block_network  # noqa: F401

from opsbrain import config
from opsbrain.agent.fake_llm import FakeLLM, text_turn
from opsbrain.agent.llm_types import MODEL_CALL_ERRORS, LLMUnavailableError
from opsbrain.eval import scoring
from opsbrain.experiments import sql_experiment as se
from opsbrain.experiments import sql_runner

SECRET = "sk" + "-" + "TESTSECRET" + "0123456789abcdefXYZ"


def make_golden(path, marker="0"):
    """A valid golden file of 60 INT questions (answer 3 = the order count of the tiny db)."""
    questions = []
    for n in range(1, 61):
        category = "ABCDEFGH"[(n - 1) % 8]
        questions.append({"id": f"F{n:02d}", "category": category, "role": "analyst",
                          "question_text": f"How many orders are there? ({marker}{n})",
                          "expected_type": "INT", "expected_value": 3})  # fmt: skip
    document = {"format": scoring.GOLDEN_FORMAT, "demo_now": "2017-11-27T00:00:00",
                "questions": questions, "questions_sha256": scoring.questions_hash(questions)}  # fmt: skip
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def make_db(path, extra_table=False):
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE orders (order_id VARCHAR)")
    con.execute("INSERT INTO orders VALUES ('o1'), ('o2'), ('o3')")
    if extra_table:
        con.execute("CREATE TABLE extra (x INTEGER)")
    con.close()
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(se, "ALLOWED_RUN_ROOTS", (tmp_path,))
    return {"root": tmp_path / "runs", "golden": make_golden(tmp_path / "golden.json"),
            "db": make_db(tmp_path / "tiny.duckdb"), "tmp": tmp_path}  # fmt: skip


class Factory:
    """llm_factory: a fresh FakeLLM per question (one SQL, then the answer 3)."""

    def __init__(self, fail_ids=(), secret_in_answer=False):
        self.asked, self.fail_ids, self.secret = [], set(fail_ids), secret_in_answer

    def __call__(self, question):
        self.asked.append(question["id"])
        if question["id"] in self.fail_ids:
            return FakeLLM([], errors={1: LLMUnavailableError("busy", kind="rate_limit")})
        words = f"There are 3 orders {SECRET}" if self.secret else "There are 3 orders."
        return FakeLLM([text_turn(json.dumps({"sql": "SELECT COUNT(*) FROM orders"})),
                        text_turn(json.dumps({"answer": words}))])  # fmt: skip


def settings(env, **changes):
    values = {"run_name": "t1", "pause_seconds": 0.0, "runs_root": env["root"], "limit": 4}
    values.update(changes)
    return se.SqlRunSettings(**values)


def run(env, factory=None, sleeper=None, secrets=(), golden=None, db=None, say=None, **changes):
    return se.run_experiment(settings(env, **changes), factory or Factory(), MODEL_CALL_ERRORS,
                             lambda: 0.0, sleeper or (lambda s: None), secrets,
                             golden or env["golden"], db or env["db"],
                             say or (lambda text: None))  # fmt: skip


def folder_state(folder):
    return {p.name: p.read_bytes() for p in sorted(folder.iterdir())}


REAL = {"mode": se.MODE_REAL, "model_name": "model-x", "base_url_host": "api.example.test"}


# ---------------------------------------------------------------- shared names


def test_mode_names_and_files_equal_the_typed_tools_runner():
    from opsbrain.eval import runner

    assert (se.MODE_DRY, se.MODE_REAL) == (runner.MODE_DRY, runner.MODE_REAL)
    assert (se.RESULTS_FILE, se.LOG_FILE, se.META_FILE) == (runner.RESULTS_FILE, runner.LOG_FILE,
                                                             runner.META_FILE)  # fmt: skip
    assert se.EVAL_DIR == runner.EVAL_DIR and se.GOLDEN_PATH == runner.GOLDEN_PATH
    assert se.PROVIDER_STOP_TEXT == runner.PROVIDER_STOP_TEXT
    assert se.PROVIDER_ERRORS_IN_A_ROW_STOP == runner.PROVIDER_ERRORS_IN_A_ROW_STOP == 3
    assert se.SQL_RUNS_DIR == config.PROJECT_ROOT / "data" / "eval" / "sql_runs"


def test_default_settings():
    s = se.SqlRunSettings(run_name="x")
    assert (s.budget, s.pause_seconds, s.mode, s.retry_errors) == (150, 4.0, se.MODE_DRY, False)


# ---------------------------------------------------------------- files and markers


def test_results_are_written_after_every_question(env):
    folder = env["root"] / "t1"
    seen = []

    def say(text):
        if text.startswith("F"):
            seen.append(len((folder / se.RESULTS_FILE).read_text(encoding="utf-8").splitlines()))

    summary = run(env, say=say)
    assert seen == [1, 2, 3, 4] and summary["finished"] == 4
    latest = se.read_results(folder / se.RESULTS_FILE)
    assert sorted(latest) == ["F01", "F02", "F03", "F04"]
    record = latest["F01"]
    assert record["failure_type"] == "correct" and record["outcome"] == "correct"
    assert record["model_calls"] == 2 and record["bad_format_count"] == 0
    assert set(summary["written"]) == {folder / se.RESULTS_FILE, folder / se.LOG_FILE,
                                       folder / se.META_FILE}  # fmt: skip


def test_dry_run_marker_holds_the_six_values(env):
    run(env)
    meta = json.loads((env["root"] / "t1" / se.META_FILE).read_text(encoding="utf-8"))
    document = scoring.load_golden(env["golden"])
    assert sorted(meta) == sorted(se.META_KEYS)
    assert meta["mode"] == "dry_run" and meta["model_name"] is None
    assert meta["base_url_host"] is None and meta["protocol_version"] == "sql_v1"
    assert meta["golden_sha256"] == document["questions_sha256"]
    assert len(meta["system_prompt_sha256"]) == 64


def test_real_run_marker_records_model_and_host(env):
    run(env, run_name="r1", **REAL)
    meta = json.loads((env["root"] / "r1" / se.META_FILE).read_text(encoding="utf-8"))
    assert (meta["mode"], meta["model_name"], meta["base_url_host"]) == ("real", "model-x",
                                                                          "api.example.test")  # fmt: skip


@pytest.mark.parametrize("bad", [{"mode": se.MODE_DRY, "model_name": "m"},
                                 {"mode": se.MODE_REAL, "model_name": None, "base_url_host": "h"},
                                 {"mode": se.MODE_REAL, "model_name": "m",
                                  "base_url_host": "https://h/x"}])  # fmt: skip
def test_bad_marker_values_are_refused_before_writing(env, bad):
    with pytest.raises(se.SqlRunError):
        run(env, **bad)
    assert not (env["root"] / "t1").exists()


def test_secrets_and_key_shapes_never_reach_the_run_files(env):
    run(env, factory=Factory(secret_in_answer=True), secrets=(SECRET,))
    text = (env["root"] / "t1" / se.RESULTS_FILE).read_text(encoding="utf-8")
    assert SECRET not in text and se.REDACTED in text


def test_the_marker_is_never_overwritten(env):
    run(env)
    path = env["root"] / "t1" / se.META_FILE
    before = path.read_bytes()
    run(env, limit=6)
    assert path.read_bytes() == before


# ---------------------------------------------------------------- resume


def test_resume_skips_finished_questions(env):
    run(env, limit=2)
    factory = Factory()
    summary = run(env, factory=factory, limit=4)
    assert factory.asked == ["F03", "F04"] and summary["finished"] == 2
    assert summary["remaining"] == []


@pytest.mark.parametrize("change", ["mode", "model", "host", "golden", "protocol", "prompt"])
def test_resume_refuses_every_marker_mismatch(env, monkeypatch, change):
    run(env, **REAL)
    folder = env["root"] / "t1"
    before = folder_state(folder)
    kwargs = dict(REAL)
    golden, db = env["golden"], env["db"]
    if change == "mode":
        kwargs = {}
    elif change == "model":
        kwargs["model_name"] = "model-y"
    elif change == "host":
        kwargs["base_url_host"] = "api.other.test"
    elif change == "golden":
        golden = make_golden(env["tmp"] / "golden2.json", marker="9")
    elif change == "protocol":
        monkeypatch.setattr(sql_runner, "PROTOCOL_VERSION", "sql_v2")
    else:
        db = make_db(env["tmp"] / "tiny2.duckdb", extra_table=True)
    factory = Factory()
    with pytest.raises(se.SqlRunError) as caught:
        run(env, factory=factory, golden=golden, db=db, limit=6, **kwargs)
    assert factory.asked == [] and folder_state(folder) == before
    message = str(caught.value)
    expected_word = {"mode": "mode", "model": "model_name", "host": "base_url_host",
                     "golden": "golden_sha256", "protocol": "protocol_version",
                     "prompt": "system_prompt_sha256"}[change]  # fmt: skip
    assert expected_word in message


def test_a_folder_with_results_but_no_marker_is_refused(env):
    folder = env["root"] / "t1"
    folder.mkdir(parents=True)
    (folder / se.RESULTS_FILE).write_text("", encoding="utf-8")
    with pytest.raises(se.SqlRunError, match="mode is unknown"):
        run(env)


def test_retry_errors_reruns_only_provider_errors(env):
    run(env, factory=Factory(fail_ids={"F02"}))
    plain = Factory()
    run(env, factory=plain)
    assert plain.asked == []  # without --retry-errors a provider error is finished
    retry = Factory()
    summary = run(env, factory=retry, retry_errors=True)
    assert retry.asked == ["F02"] and summary["remaining"] == []
    latest = se.read_results(env["root"] / "t1" / se.RESULTS_FILE)
    assert latest["F02"]["failure_type"] == "correct"


# ---------------------------------------------------------------- budget, errors, pauses


def test_the_budget_stops_the_run_cleanly_and_is_never_exceeded(env):
    summary = run(env, budget=10, limit=None)
    assert summary["calls"] == 6 and summary["finished"] == 3
    assert summary["stop"].startswith("budget reached") and len(summary["remaining"]) == 57
    assert summary["calls"] <= 10


def test_a_budget_below_one_question_runs_nothing(env):
    factory = Factory()
    summary = run(env, factory=factory, budget=sql_runner.MAX_MODEL_CALLS - 1)
    assert factory.asked == [] and summary["finished"] == 0


def test_three_provider_errors_in_a_row_stop_the_run(env):
    factory = Factory(fail_ids={"F02", "F03", "F04", "F05"})
    summary = run(env, factory=factory, limit=8)
    assert factory.asked == ["F01", "F02", "F03", "F04"]
    assert summary["stop"] == se.PROVIDER_STOP_TEXT
    record = se.read_results(env["root"] / "t1" / se.RESULTS_FILE)["F04"]
    assert record["failure_type"] == "provider_error" and record["provider_error"]


def test_a_success_resets_the_provider_error_count(env):
    factory = Factory(fail_ids={"F01", "F02", "F04", "F05"})
    summary = run(env, factory=factory, limit=6)
    assert factory.asked == ["F01", "F02", "F03", "F04", "F05", "F06"]
    assert summary["stop"] == se.ALL_DONE_TEXT


def test_the_pause_is_between_questions_only(env):
    pauses = []
    run(env, sleeper=pauses.append, pause_seconds=4.0, limit=3)
    assert pauses == [4.0, 4.0]


@pytest.mark.parametrize("limit", [0, -1, True, 2.5])
def test_a_bad_limit_is_refused(env, limit):
    with pytest.raises(se.SqlRunError):
        run(env, limit=limit)


def test_negative_budget_or_pause_is_refused(env):
    for change in ({"budget": -1}, {"pause_seconds": -1.0}):
        with pytest.raises(se.SqlRunError):
            run(env, **change)


def test_a_run_folder_outside_data_eval_or_tmp_is_refused(env):
    with pytest.raises(se.SqlRunError):
        se.run_dir_for(config.PROJECT_ROOT / "reports", "x")
    with pytest.raises(se.SqlRunError):
        se.run_dir_for(env["root"], "bad name!")


# ---------------------------------------------------------------- where reports go


def test_a_dry_report_goes_to_dry_reports_never_reports(tmp_path):
    target = se.report_target("x.md", se.MODE_DRY, reports_dir=tmp_path)
    assert target == se.DRY_REPORTS_DIR.resolve() / "x.md"
    assert se.DRY_REPORTS_DIR == config.PROJECT_ROOT / "data" / "eval" / "dry_reports"
    assert not target.is_relative_to(config.REPORTS_DIR.resolve())
    assert se.report_target("x.md", se.MODE_REAL, reports_dir=tmp_path) == tmp_path / "x.md"
    assert se.report_target("x.md", se.MODE_REAL) == config.REPORTS_DIR / "x.md"


def test_a_dry_report_folder_under_reports_is_refused(monkeypatch):
    monkeypatch.setattr(se, "DRY_REPORTS_DIR", config.REPORTS_DIR / "dry")
    with pytest.raises(se.SqlRunError):
        se.report_target("x.md", se.MODE_DRY)


def test_an_unknown_mode_gets_no_report():
    with pytest.raises(se.SqlRunError, match="run mode unknown"):
        se.report_target("x.md", "maybe")


# ---------------------------------------------------------------- the run script, dry mode


def load_run_script():
    import importlib.util

    path = config.PROJECT_ROOT / "scripts" / "run_text_to_sql_eval.py"
    spec = importlib.util.spec_from_file_location("run_text_to_sql_eval_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_dry_script_writes_a_dry_report_never_under_reports(env, monkeypatch, capsys):
    dry_folder = env["tmp"] / "dry_reports"
    monkeypatch.setattr(se, "DRY_REPORTS_DIR", dry_folder)
    reports_dir = env["tmp"] / "reports"

    def never():
        raise AssertionError("a dry run must never load .env")

    code = load_run_script().main(
        ["--run-name", "d1", "--dry-run", "--limit", "2", "--pause-seconds", "0"],
        env_loader=never, timer=lambda: 0.0, sleeper=lambda s: None, runs_root=env["root"],
        golden_path=env["golden"], db_path=env["db"], reports_dir=reports_dir,
    )  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0 and "DRY RUN" in out
    report = dry_folder / "sql_eval_d1.md"
    assert report.is_file() and not reports_dir.exists()
    lines = report.read_text(encoding="utf-8").splitlines()
    assert lines[1].startswith("> DRY RUN WITH A SCRIPTED FAKE MODEL.")
    meta = json.loads((env["root"] / "d1" / se.META_FILE).read_text(encoding="utf-8"))
    assert meta["mode"] == "dry_run" and meta["model_name"] is None
    latest = se.read_results(env["root"] / "d1" / se.RESULTS_FILE)
    assert sorted(latest) == ["F01", "F02"] and latest["F01"]["model_calls"] == 2


def test_the_script_refuses_a_real_run_in_a_dry_folder_before_loading_env(env, capsys):
    run(env, run_name="d2")

    def never():
        raise AssertionError("the .env loader must not be reached")

    code = load_run_script().main(["--run-name", "d2"], env_loader=never,
                                  runs_root=env["root"], golden_path=env["golden"],
                                  db_path=env["db"])  # fmt: skip
    assert code == 1 and "dry_run" in capsys.readouterr().out
