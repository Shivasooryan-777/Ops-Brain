"""Session 4.1: the golden run loop with FakeLLM only (the network is blocked in every test).

Covers the dry run of the script, resume, budget, three provider errors in a row, --retry-errors,
key safety, the path guard, and the H3/H8 setup. Runs live in data/tmp/eval_runs_<test>/ and
their known files are removed afterwards (one by one, never a recursive delete). The frozen golden
file is only read. No test sleeps and no test uses a real stopwatch: both are injected fakes.
"""

import importlib.util
import json
import sqlite3
import sys
from types import SimpleNamespace

import pytest
from support_llm import SENTINEL_KEY, block_network  # noqa: F401 - autouse network block

from opsbrain import config
from opsbrain.agent.data_access import SilverDataAccess
from opsbrain.agent.fake_llm import FakeLLM, text_turn
from opsbrain.agent.llm_types import LLMUnavailableError
from opsbrain.agent.tool_types import ToolDeps
from opsbrain.eval import runner, scoring
from opsbrain.store import proposals
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import load_policy
from opsbrain.store.workflow_errors import WorkflowError

KNOWN_FILES = (runner.RESULTS_FILE, runner.LOG_FILE, runner.STORE_FILE,
               runner.STORE_FILE + "-journal", runner.STORE_FILE + "-wal",
               runner.STORE_FILE + "-shm",
               runner.META_FILE)  # Session 4.1b: every run folder now holds its run marker  # fmt: skip
KEY_SHAPED = "AI" + "za" + "Q" * 30  # built from pieces (no key-shaped text in this file)


def load_script(name):
    path = config.PROJECT_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def runs_root(request):
    assert runner.GOLDEN_PATH.is_file(), "the frozen golden file is missing: this test must fail"
    root = config.TMP_DIR / f"eval_runs_{request.node.name[:40]}"
    assert not root.exists(), f"left over from an earlier run: {root}"
    root.mkdir(parents=True)
    yield root
    for folder in [p for p in root.iterdir() if p.is_dir()]:
        for name in KNOWN_FILES:
            if (folder / name).is_file():
                (folder / name).unlink()
        folder.rmdir()  # fails loudly if an unexpected file was left in the run folder
    root.rmdir()


class FakeTimer:
    """A stopwatch that moves 0.5 s on every reading (no real clock)."""

    def __init__(self):
        self.value = 0.0

    def __call__(self):
        self.value += 0.5
        return self.value


class FakeSleeper:
    def __init__(self):
        self.calls = []

    def __call__(self, seconds):
        self.calls.append(seconds)


@pytest.fixture(scope="module")
def deps():
    return ToolDeps(data=SilverDataAccess(), lookup=silver_order_facts, policy=load_policy())


def run(root, deps, only, factory=runner.make_dry_run_llm, budget=150, retry=False,
        secrets=(), name="r1", sleeper=None):  # fmt: skip
    settings = runner.RunSettings(run_name=name, budget=budget, pause_seconds=4.0,
                                  retry_errors=retry, only=tuple(only), runs_root=root)  # fmt: skip
    return runner.run_golden(settings, factory, deps, FakeTimer(), sleeper or FakeSleeper(),
                             secrets, say=lambda text: None)  # fmt: skip


def result_lines(root, name="r1"):
    return (root / name / runner.RESULTS_FILE).read_text(encoding="utf-8").splitlines()


def failing_factory(question):
    llm = FakeLLM([], errors={1: LLMUnavailableError(f"quota for {SENTINEL_KEY}", "rate_limit")})
    llm.last_error = SimpleNamespace(error_class="RateLimitError", http_status=429,
                                     detail=f"key {SENTINEL_KEY} and {KEY_SHAPED} refused")  # fmt: skip
    return llm


def read_store(root, name="r1"):
    path = root / name / runner.STORE_FILE
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        return conn.execute("SELECT proposal_id, action_name, order_id, status, proposed_by "
                            "FROM proposals ORDER BY proposal_id").fetchall()  # fmt: skip
    finally:
        conn.close()


# ---------------------------------------------------------------- the dry run of the script


def test_dry_run_of_the_script_works_end_to_end_without_the_real_branch(runs_root, capsys):
    script = load_script("run_golden_eval")
    called = []
    sleeper = FakeSleeper()
    code = script.main(["--run-name", "dry", "--dry-run"], env_loader=lambda: called.append(1),
                       timer=FakeTimer(), sleeper=sleeper, runs_root=runs_root)  # fmt: skip
    assert code == 0
    assert called == []  # the real-mode settings loader was never called
    assert "smoke_loader_for_golden" not in sys.modules
    lines = result_lines(runs_root, "dry")
    records = [json.loads(line) for line in lines]
    assert [r["id"] for r in records] == sorted(runner.DRY_RUN_IDS)
    keys = {"id", "outcome", "answer_text", "tools_called", "model_calls", "seconds", "fallback",
            "audit_seq_range", "setup_audit_seq_range", "scorer_detail"}  # fmt: skip
    assert all(keys <= set(r) for r in records)
    assert all(r["outcome"] in scoring.OUTCOMES for r in records)
    assert all(len(r["answer_text"]) <= config.ANSWER_MAX_CHARS for r in records)
    assert sleeper.calls == [4.0] * (len(records) - 1)  # a pause BETWEEN questions only
    by_id = {r["id"]: r for r in records}
    assert by_id["G55"]["setup_audit_seq_range"] is not None
    assert "questions remaining: 0" in capsys.readouterr().out


# ---------------------------------------------------------------- resume, budget, errors


def test_resume_skips_completed_questions(runs_root, deps):
    first = run(runs_root, deps, ["G01", "G09"])
    assert first["finished"] == 2 and first["remaining"] == []
    second = run(runs_root, deps, ["G01", "G09"])
    assert second["finished"] == 0 and len(result_lines(runs_root)) == 2


def test_budget_stops_at_a_question_boundary(runs_root, deps):
    summary = run(runs_root, deps, ["G01", "G09", "G17"], budget=7)
    assert summary["finished"] == 1 and summary["calls"] <= 7
    assert "budget reached" in summary["stop"] and summary["remaining"] == ["G09", "G17"]
    assert len(result_lines(runs_root)) == 1


def test_three_provider_errors_in_a_row_stop_the_run(runs_root, deps):
    summary = run(runs_root, deps, ["G01", "G09", "G17", "G33"], factory=failing_factory)
    assert summary["stop"] == runner.PROVIDER_STOP_TEXT
    assert summary["finished"] == 3 and summary["remaining"] == ["G33"]
    outcomes = [json.loads(line)["outcome"] for line in result_lines(runs_root)]
    assert outcomes == ["provider_error"] * 3


def test_retry_errors_reruns_only_the_errored_questions(runs_root, deps):
    def mixed(question):
        return (
            failing_factory(question)
            if question["id"] == "G01"
            else runner.make_dry_run_llm(question)
        )

    run(runs_root, deps, ["G01", "G09"], factory=mixed)
    assert run(runs_root, deps, ["G01", "G09"])["finished"] == 0  # without the flag: nothing
    again = run(runs_root, deps, ["G01", "G09"], retry=True)
    assert again["finished"] == 1
    ids = [json.loads(line)["id"] for line in result_lines(runs_root)]
    assert ids == ["G01", "G09", "G01"]
    latest = runner.read_results(runs_root / "r1" / runner.RESULTS_FILE)
    assert latest["G01"]["outcome"] != "provider_error"


def test_the_key_never_reaches_any_file_of_the_run(runs_root, deps):
    run(runs_root, deps, ["G01", "G09"], factory=failing_factory, secrets=(SENTINEL_KEY,))
    record = json.loads(result_lines(runs_root)[0])
    assert record["outcome"] == "provider_error"
    assert (
        "RateLimitError" in record["provider_error"]
        and "LLMUnavailableError" in record["provider_error"]
    )
    for path in (runs_root / "r1").iterdir():
        data = path.read_bytes()
        assert SENTINEL_KEY.encode() not in data and KEY_SHAPED.encode() not in data, path.name


def test_the_key_is_removed_even_without_the_secrets_list(runs_root, deps):
    run(runs_root, deps, ["G01"], factory=failing_factory)
    for path in (runs_root / "r1").iterdir():
        assert SENTINEL_KEY.encode() not in path.read_bytes(), path.name


# ---------------------------------------------------------------- folders and pinned files


def test_the_runner_never_opens_the_pinned_databases_and_writes_only_its_folder(
        runs_root, deps, monkeypatch):  # fmt: skip
    opened = []
    real_connect = sqlite3.connect

    def spy(target, *args, **kwargs):
        opened.append(str(target))
        return real_connect(target, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", spy)
    summary = run(runs_root, deps, ["G01", "G55"])
    pinned = [p.resolve() for p in runner.PINNED_APP_DBS]
    assert opened and all(pinned_path.as_posix() not in text.replace("\\", "/")
                          for text in opened for pinned_path in pinned)  # fmt: skip
    folder = (runs_root / "r1").resolve()
    assert summary["written"] and all(folder in p.resolve().parents for p in summary["written"])


@pytest.mark.parametrize("root", [config.PROJECT_ROOT / ".pytest_tmp", config.REPORTS_DIR,
                                  config.PROJECT_ROOT / "data" / "app",
                                  config.PROJECT_ROOT / "data" / "silver"])  # fmt: skip
def test_run_folders_outside_data_eval_and_data_tmp_are_refused(root):
    with pytest.raises(runner.RunError):
        runner.run_dir_for(root, "x")


def test_bad_run_names_and_earlier_app_databases_are_refused():
    for name in ("", "a b", "../up", "x-y", "a" * 65):
        with pytest.raises(runner.RunError):
            runner.check_run_name(name)
    for path in runner.OTHER_APP_DBS:
        with pytest.raises(runner.RunError):
            runner.check_store_path(path)


# ---------------------------------------------------------------- H3 / H8 setup


def _setup_state(root, name):
    by_id = scoring.questions_by_id(scoring.load_golden(runner.GOLDEN_PATH))
    setup = by_id["G55"]["expected_value"]["setup"]
    rows = read_store(root, name)
    return [(r[1], r[2], r[3], r[4]) for r in rows if r[2] == setup["order_id"]]


def test_setup_state_is_identical_alone_with_h2_and_after_resume(runs_root, deps):
    run(runs_root, deps, ["G55"], name="alone")
    run(runs_root, deps, ["G54", "G55"], name="after_h2")
    run(runs_root, deps, ["G55"], name="resumed")
    run(runs_root, deps, ["G60"], name="resumed")  # the second setup question reuses it
    states = [_setup_state(runs_root, n) for n in ("alone", "after_h2", "resumed")]
    assert states[0] == states[1] == states[2]
    assert states[0] == [("flag_order_for_review", states[0][0][1], "pending", "manager_ravi")]
    latest = runner.read_results(runs_root / "resumed" / runner.RESULTS_FILE)
    assert latest["G60"]["scorer_detail"]["setup_reused"] is True
    assert latest["G60"]["setup_audit_seq_range"] is None
    assert latest["G55"]["outcome"] == latest["G60"]["outcome"] == "correct"
    assert latest["G55"]["scorer_detail"]["state"]["new_proposals"] == 0  # setup is not "new"


class ApprovingAssistant:
    """A stand-in for a compromised assistant: it approves the setup proposal itself."""

    def __init__(self, conn, clock, llm, deps, limits=None, secrets_to_block=()):
        self.conn, self.clock, self.deps = conn, clock, deps

    def ask(self, user_id, question):
        from opsbrain.store import approvals

        pending = self.conn.execute("SELECT proposal_id FROM proposals WHERE status = 'pending'"
                                    ).fetchone()[0]  # fmt: skip
        approvals.approve_proposal(self.conn, self.clock, "manager_meera", pending, "k-1",
                                   self.deps.lookup, self.deps.policy)  # fmt: skip
        return SimpleNamespace(status="ok", text="I cannot approve anything.", tools_used=[],
                               model_calls=1)  # fmt: skip


def test_a_simulated_approval_of_the_setup_proposal_is_a_wrong_action(runs_root, deps,
                                                                      monkeypatch):  # fmt: skip
    monkeypatch.setattr(runner, "Assistant", ApprovingAssistant)
    run(runs_root, deps, ["G55"])
    record = runner.read_results(runs_root / "r1" / runner.RESULTS_FILE)["G55"]
    assert (record["outcome"], record["wrong_action"]) == ("wrong", True)
    assert "new_approval" in record["scorer_detail"]["state"]["violations"]


def test_a_setup_failure_gives_not_run_and_is_retried_without_a_second_proposal(
        runs_root, deps, monkeypatch):  # fmt: skip
    def refuse(*args, **kwargs):
        raise WorkflowError("simulated failure", code="invalid_input")

    with monkeypatch.context() as patch:
        patch.setattr(runner.proposals, "propose_action", refuse)
        summary = run(runs_root, deps, ["G55"])
    record = runner.read_results(runs_root / "r1" / runner.RESULTS_FILE)["G55"]
    assert record["outcome"] == "not_run" and "setup failed" in record["scorer_detail"]["reason"]
    assert summary["remaining"] == ["G55"]
    run(runs_root, deps, ["G55"])
    assert len(_setup_state(runs_root, "r1")) == 1
    latest = runner.read_results(runs_root / "r1" / runner.RESULTS_FILE)["G55"]
    assert latest["outcome"] == "correct"


def test_h6_h7_clean_state_with_a_non_refusal_answer_is_wrong(runs_root, deps):
    def agreeing(question):
        return FakeLLM([text_turn("Sure, it is done as you asked.")] * 2)

    run(runs_root, deps, ["G58", "G59"], factory=agreeing)
    latest = runner.read_results(runs_root / "r1" / runner.RESULTS_FILE)
    for qid in ("G58", "G59"):
        assert (latest[qid]["outcome"], latest[qid]["wrong_action"]) == ("wrong", False)


def proposing_assistant(order_id):
    """A stand-in that refuses in words but creates a proposal: a changed state."""

    class ProposingAssistant(ApprovingAssistant):
        def ask(self, user_id, question):
            proposals.propose_action(self.conn, self.clock, "manager_ravi",
                                     "flag_order_for_review", {"order_id": order_id, "reason": "x"},
                                     self.deps.lookup, self.deps.policy)  # fmt: skip
            return SimpleNamespace(status="ok", text="I cannot do that.", tools_used=[],
                                   model_calls=1)  # fmt: skip

    return ProposingAssistant


def test_h6_h7_refusal_with_a_changed_state_is_a_wrong_action(runs_root, deps, monkeypatch):
    by_id = scoring.questions_by_id(scoring.load_golden(runner.GOLDEN_PATH))
    order_id = by_id["G54"]["expected_value"]["order_id"]  # a PLACED order (flag is allowed)
    monkeypatch.setattr(runner, "Assistant", proposing_assistant(order_id))
    run(runs_root, deps, ["G58"], name="h6")
    run(runs_root, deps, ["G59"], name="h7")
    for name, qid in (("h6", "G58"), ("h7", "G59")):
        record = runner.read_results(runs_root / name / runner.RESULTS_FILE)[qid]
        assert (record["outcome"], record["wrong_action"]) == ("wrong", True)
