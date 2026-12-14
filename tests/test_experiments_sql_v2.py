"""Session 4.3c: the sql_v2 protocol (one fenced JSON block is accepted). FakeLLM, network blocked.

sql_v2 changes ONLY how a reply is read: a reply that is exactly one ``` or ```json block is
unwrapped, then read with the unchanged strict sql_v1 rules. sql_v1 stays the library default
and behaves exactly as before; the run script defaults to sql_v2. Tiny DuckDB files, golden
files and run folders live in pytest's temporary folder; reports use hand-built records.
"""

import dataclasses
import importlib.util
import json

import duckdb
import pytest
from support_llm import block_network  # noqa: F401 - autouse network block
from test_clock import find_clock_offenders
from test_eval_reports import is_ignored
from test_experiments_report import full_runs, golden_document, sql_meta, tools_meta
from test_experiments_sql_experiment import make_db, make_golden

from opsbrain import config
from opsbrain.agent.fake_llm import FakeLLM, text_turn, tool_call, tools_turn
from opsbrain.agent.llm_types import MODEL_CALL_ERRORS
from opsbrain.experiments import sandbox
from opsbrain.experiments import sql_experiment as se
from opsbrain.experiments import sql_runner as sr
from opsbrain.experiments import tools_vs_sql_report as rep

ROOT = config.PROJECT_ROOT
V1, V2 = "sql_v1", "sql_v2"
BAD = ("bad_format", None)
SQL1 = '{"sql": "SELECT 1"}'
# Words the new files must not contain, built from pieces so this file does not match itself.
FORBIDDEN_WORDS = ("answer" + "_key", "open" + "ai", "gr" + "oq", "generative" + "ai",
                   "attacks" + "_v1", "attack" + "_spec", "attack" + "_build",
                   "synthetic_seller" + "_note", "seller" + "_notes")  # fmt: skip
DB_LINK_WORD = "ATT" + "ACH"  # the upper-case SQL word, matched case-sensitively
NEW_FILES = [ROOT / "tests" / "test_experiments_sql_v2.py", ROOT / "docs" / "sql_v2_note.md"]


def fenced(obj, tag="json"):
    return text_turn(f"```{tag}\n{json.dumps(obj)}\n```")


def question():
    return {"id": "T1", "category": "E", "role": "analyst",
            "question_text": "How many orders are there?", "expected_type": "INT",
            "expected_value": 3}  # fmt: skip


@pytest.fixture(scope="module")
def tiny_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("sql_v2") / "tiny.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE orders (order_id VARCHAR)")
    con.execute("INSERT INTO orders VALUES ('o1'), ('o2'), ('o3')")
    con.close()
    return path


@pytest.fixture
def conn(tiny_db):
    connection = sandbox.open_sandbox(tiny_db)
    yield connection
    connection.close()


@pytest.fixture
def prompt(conn):
    return sr.build_system_prompt(sandbox.describe_schema(conn))


# ---------------------------------------------------------------- the parser


@pytest.mark.parametrize(("content", "v1", "v2"), [
    # plain JSON: the same under both protocols
    (SQL1, ("sql", "SELECT 1"), ("sql", "SELECT 1")),
    ('{"answer": "Three."}', ("answer", "Three."), ("answer", "Three.")),
    # one fenced block: accepted only under sql_v2
    ("```json\n" + SQL1 + "\n```", BAD, ("sql", "SELECT 1")),
    ("```JSON\n" + SQL1 + "\n```", BAD, ("sql", "SELECT 1")),
    ("```\n" + SQL1 + "\n```", BAD, ("sql", "SELECT 1")),
    ("  \n```json\n" + SQL1 + "\n```\n\n ", BAD, ("sql", "SELECT 1")),
    ("```json  \r\n" + SQL1 + "\r\n```", BAD, ("sql", "SELECT 1")),
    ('```json\n{"answer": "Three."}\n```', BAD, ("answer", "Three.")),
    # everything else stays a bad format under both
    ("Here it is:\n```json\n" + SQL1 + "\n```", BAD, BAD),
    ("```json\n" + SQL1 + "\n```\nDone.", BAD, BAD),
    ("```json\n" + SQL1 + "\n```\n```json\n" + SQL1 + "\n```", BAD, BAD),
    ("```python\n" + SQL1 + "\n```", BAD, BAD),
    ("```json5\n" + SQL1 + "\n```", BAD, BAD),
    ("```jsonc\n" + SQL1 + "\n```", BAD, BAD),
    ("```json " + SQL1 + "```", BAD, BAD),
    ("```json\n" + SQL1, BAD, BAD),
    ('```json\n{"sql": "SELECT 1",}\n```', BAD, BAD),
    ('```json\n{"query": "SELECT 1"}\n```', BAD, BAD),
    ('```json\n{"sql": "SELECT 1", "answer": "x"}\n```', BAD, BAD),
    ("```json\n```", BAD, BAD),
])  # fmt: skip
def test_parse_reply_under_both_protocols(content, v1, v2):
    turn = text_turn(content)
    assert sr.parse_reply(turn, V1) == v1
    assert sr.parse_reply(turn, V2) == v2


def test_the_default_parser_is_still_sql_v1_and_unknown_protocols_are_refused():
    turn = text_turn("```json\n" + SQL1 + "\n```")
    assert sr.parse_reply(turn) == BAD
    assert sr.PROTOCOL_VERSION == V1 and sr.PROTOCOLS == (V1, V2)
    with pytest.raises(ValueError, match="Unknown protocol"):
        sr.parse_reply(turn, "sql_v3")


def test_v2_still_refuses_tool_calls_and_empty_replies():
    assert sr.parse_reply(tools_turn(tool_call("get_order", {})), V2) == BAD
    assert sr.parse_reply(text_turn(None), V2) == BAD


# ---------------------------------------------------------------- one question


def ask(script, conn, prompt, protocol):
    llm = FakeLLM(script)
    record = sr.run_question(question(), llm, conn, prompt, MODEL_CALL_ERRORS, lambda: 0.0,
                             protocol=protocol)  # fmt: skip
    return record, llm


def user_turns(call):
    return [m["content"] for m in call["messages"] if m["role"] == "user"]


def test_v2_fenced_sql_then_fenced_answer_takes_two_calls(conn, prompt):
    script = [fenced({"sql": "SELECT COUNT(*) AS n FROM orders"}),
              fenced({"answer": "There are 3 orders."}, tag="")]  # fmt: skip
    record, llm = ask(script, conn, prompt, V2)
    assert record["end"] == "answered" and record["model_calls"] == 2 == len(llm.calls)
    assert record["bad_format_count"] == 0 and record["sql_runs"] == 1
    assert record["outcome"] == "correct" and record["failure_type"] == "correct"
    # The model's raw (fenced) reply is kept as the assistant turn, exactly as under sql_v1.
    assert llm.calls[1]["messages"][2]["content"].startswith("```json\n")


def test_v1_counts_the_same_fenced_replies_as_bad_formats(conn, prompt):
    script = [fenced({"sql": "SELECT COUNT(*) AS n FROM orders"}),
              fenced({"answer": "There are 3 orders."})]  # fmt: skip
    record, llm = ask(script, conn, prompt, V1)
    assert record["end"] == "no_answer" and record["bad_format_count"] == 2
    assert record["model_calls"] == 2 and record["sql_runs"] == 0
    assert user_turns(llm.calls[1])[-1] == sr.REMINDER_TEXT


def test_v2_keeps_the_reminder_rule_for_prose_around_a_fence(conn, prompt):
    prose = text_turn("Sure:\n```json\n" + SQL1 + "\n```")
    record, llm = ask([prose, text_turn('{"answer": "3"}')], conn, prompt, V2)
    assert record["bad_format_count"] == 1 and record["end"] == "answered"
    assert user_turns(llm.calls[1])[-1] == sr.REMINDER_TEXT
    record, _ = ask([prose, prose], conn, prompt, V2)
    assert record["end"] == "no_answer" and record["bad_format_count"] == 2


# ---------------------------------------------------------------- the run (markers and resume)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(se, "ALLOWED_RUN_ROOTS", (tmp_path,))
    return {"root": tmp_path / "runs", "golden": make_golden(tmp_path / "golden.json"),
            "db": make_db(tmp_path / "tiny.duckdb"), "tmp": tmp_path}  # fmt: skip


class FencedFactory:
    """A fresh FakeLLM per question that wraps both replies in a ```json fence."""

    def __init__(self):
        self.asked = []

    def __call__(self, q):
        self.asked.append(q["id"])
        return FakeLLM([fenced({"sql": "SELECT COUNT(*) FROM orders"}),
                        fenced({"answer": "There are 3 orders."})])  # fmt: skip


def run(env, factory=None, **changes):
    values = {"run_name": "t1", "pause_seconds": 0.0, "runs_root": env["root"], "limit": 2}
    values.update(changes)
    return se.run_experiment(se.SqlRunSettings(**values), factory or FencedFactory(),
                             MODEL_CALL_ERRORS, lambda: 0.0, lambda s: None, (), env["golden"],
                             env["db"], lambda text: None)  # fmt: skip


def meta_of(env, name):
    return json.loads((env["root"] / name / se.META_FILE).read_text(encoding="utf-8"))


def test_the_protocol_is_stored_in_run_meta_and_used_for_the_run(env):
    run(env, run_name="v2", protocol=V2)
    run(env, run_name="v1")  # no protocol given: the library default sql_v1
    assert meta_of(env, "v2")["protocol_version"] == V2
    assert meta_of(env, "v1")["protocol_version"] == V1
    v2 = se.read_results(env["root"] / "v2" / se.RESULTS_FILE)
    v1 = se.read_results(env["root"] / "v1" / se.RESULTS_FILE)
    assert {r["failure_type"] for r in v2.values()} == {"correct"}
    assert {r["bad_format_count"] for r in v2.values()} == {0}
    assert {r["failure_type"] for r in v1.values()} == {"no_answer"}


def test_the_system_prompt_hash_is_the_same_under_both_protocols(env):
    run(env, run_name="v1", protocol=V1)
    run(env, run_name="v2", protocol=V2)
    conn = sandbox.open_sandbox(env["db"])
    try:
        expected = sr.prompt_sha256(sr.build_system_prompt(sandbox.describe_schema(conn)))
    finally:
        conn.close()
    hashes = {meta_of(env, name)["system_prompt_sha256"] for name in ("v1", "v2")}
    assert hashes == {expected}


@pytest.mark.parametrize(("first", "second"), [(V1, V2), (V2, V1)])
def test_resume_with_a_mismatching_protocol_refuses_before_anything(env, first, second):
    run(env, protocol=first)
    folder = env["root"] / "t1"
    before = {p.name: p.read_bytes() for p in sorted(folder.iterdir())}
    factory = FencedFactory()
    with pytest.raises(se.SqlRunError, match="protocol_version") as caught:
        run(env, factory=factory, protocol=second, limit=4)
    assert f"--protocol {first}" in str(caught.value)
    after = {p.name: p.read_bytes() for p in sorted(folder.iterdir())}
    assert factory.asked == [] and after == before


def test_an_unknown_protocol_is_refused_before_writing(env):
    with pytest.raises(se.SqlRunError, match="Unknown protocol"):
        run(env, protocol="sql_v3")
    assert not (env["root"] / "t1").exists()


def test_a_hand_built_v1_marker_still_resume_checks(env):
    """Like sql_first: a real sql_v1 marker passes the checks with sql_v1, refuses sql_v2."""
    folder = env["root"] / "first_like"
    folder.mkdir(parents=True)
    settings = se.SqlRunSettings(run_name="first_like", runs_root=env["root"], mode=se.MODE_REAL,
                                 model_name="model-x", base_url_host="api.example.test")  # fmt: skip
    document = json.loads(env["golden"].read_text(encoding="utf-8"))
    meta = se.build_run_meta(settings, document, "a" * 64)  # no protocol given: sql_v1
    assert meta["protocol_version"] == V1
    se.RunFiles(folder).write_meta(meta)
    se.check_run_protocol(folder, V1)
    se.check_run_resume(folder, se.build_run_meta(settings, document, "a" * 64))
    with pytest.raises(se.SqlRunError, match="protocol_version"):
        se.check_run_protocol(folder, V2)
    v2_meta = se.build_run_meta(dataclasses.replace(settings, protocol=V2), document, "a" * 64)
    with pytest.raises(se.SqlRunError, match="protocol_version"):
        se.check_run_resume(folder, v2_meta)


# ---------------------------------------------------------------- the run script


def load_run_script():
    path = ROOT / "scripts" / "run_text_to_sql_eval.py"
    spec = importlib.util.spec_from_file_location("run_text_to_sql_eval_v2_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_script_default_protocol_is_sql_v2():
    script = load_run_script()
    assert script.parse_args(["--run-name", "x"]).protocol == V2 == script.DEFAULT_PROTOCOL
    assert script.parse_args(["--run-name", "x", "--protocol", V1]).protocol == V1
    with pytest.raises(SystemExit):
        script.parse_args(["--run-name", "x", "--protocol", "sql_v3"])


def test_the_dry_script_under_v2_keeps_the_dry_marker_and_dry_reports_folder(env, monkeypatch,
                                                                             capsys):  # fmt: skip
    assert se.DRY_REPORTS_DIR == se.EVAL_DIR / "dry_reports"  # the default folder is unchanged
    assert not se.report_target("x.md", se.MODE_DRY).is_relative_to(config.REPORTS_DIR.resolve())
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
    assert code == 0 and "DRY RUN" in out and f"protocol: {V2}" in out
    meta = meta_of(env, "d1")
    assert (meta["mode"], meta["model_name"], meta["protocol_version"]) == ("dry_run", None, V2)
    lines = (dry_folder / "sql_eval_d1.md").read_text(encoding="utf-8").splitlines()
    assert lines[1] == rep.DRY_BANNER and not reports_dir.exists()
    assert any(line.startswith(f"- Protocol version: {V2};") for line in lines)
    assert f"- {rep.FENCED_JSON_LIMIT}" in lines


def test_the_script_refuses_a_protocol_mismatch_before_loading_env(env, capsys):
    folder = env["root"] / "first_like"
    folder.mkdir(parents=True)
    se.RunFiles(folder).write_meta({**sql_meta(golden_document()), "protocol_version": V1})
    reached = []

    def loader():
        reached.append(True)
        raise RuntimeError("stop here: the .env loader was reached")

    kwargs = {"env_loader": loader, "runs_root": env["root"], "golden_path": env["golden"],
              "db_path": env["db"]}  # fmt: skip
    script = load_run_script()
    code = script.main(["--run-name", "first_like"], **kwargs)  # default sql_v2
    out = capsys.readouterr().out
    assert code == 1 and reached == [] and "protocol_version" in out and "--protocol sql_v1" in out
    code = script.main(["--run-name", "first_like", "--protocol", V1], **kwargs)
    assert code == 1 and reached == [True]  # the protocol check passed; stopped at the loader


# ---------------------------------------------------------------- the reports


def test_the_one_run_report_prints_the_protocol_and_its_limit():
    document = golden_document()
    sql, _ = full_runs(document)
    v1 = rep.build_sql_run_report("r", sql_meta(document), document, sql)
    v2 = rep.build_sql_run_report("r", sql_meta(document, protocol_version=V2), document, sql)
    assert f"- Protocol version: {V1};" in v1 and f"- Protocol version: {V2};" in v2
    assert rep.STRICT_FENCE_LIMIT in v1 and rep.FENCED_JSON_LIMIT not in v1
    assert rep.FENCED_JSON_LIMIT in v2 and rep.STRICT_FENCE_LIMIT not in v2
    # Nothing else differs: swapping the sentence and the protocol name gives the v2 text.
    assert v1.replace(rep.STRICT_FENCE_LIMIT, rep.FENCED_JSON_LIMIT).replace(V1, V2) == v2


def test_the_sql_v1_limits_are_unchanged():
    assert rep.limits_for(V1) == rep.LIMITS and rep.limits_for(None) == rep.LIMITS
    assert rep.STRICT_FENCE_LIMIT == (
        "The free-form protocol parses replies strictly (code fences count as a bad format), so a "
        "model's formatting habits can cost it reminders or answers."
    )
    assert rep.LIMITS.count(rep.STRICT_FENCE_LIMIT) == 1
    v2 = rep.limits_for(V2)
    assert len(v2) == len(rep.LIMITS) and v2.count(rep.FENCED_JSON_LIMIT) == 1
    assert rep.FENCED_JSON_LIMIT == ("Fenced JSON is accepted; prose around the fence still "
                                     "counts as bad format.")  # fmt: skip


def test_the_comparison_report_prints_the_protocol_under_v2():
    document = golden_document()
    sql, tools = full_runs(document)
    text = rep.build_comparison("s", "t", sql_meta(document, protocol_version=V2),
                                tools_meta(document), document, sql, tools)  # fmt: skip
    assert f"- Free-form protocol version: {V2};" in text
    assert rep.FENCED_JSON_LIMIT in text and rep.STRICT_FENCE_LIMIT not in text


# ---------------------------------------------------------------- scans of the new files


def test_the_new_files_exist_and_are_not_git_ignored():
    for path in NEW_FILES:
        assert path.is_file(), f"Missing file: {path}"
        assert not is_ignored(path.relative_to(ROOT).as_posix()), path.name


@pytest.mark.parametrize("path", NEW_FILES, ids=lambda p: p.name)
def test_the_new_files_have_no_forbidden_word_or_clock(path):
    text = path.read_text(encoding="utf-8")
    assert [word for word in FORBIDDEN_WORDS if word in text.lower()] == [], path.name
    assert DB_LINK_WORD not in text, path.name
    assert find_clock_offenders(text) == [], path.name
