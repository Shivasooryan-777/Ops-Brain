"""Session 4.1b: the run marker, the mode-mismatch stop, the report labels and places, and the
budget count around the H3/H8 setup.

FakeLLM only (the network is blocked in every test); the real-mode branch of the run script is
never executed. Run folders live in data/tmp/eval_mode_<test>/ and their known files are
removed one by one afterwards (never a recursive delete). Reports of real-mode synthetic folders
go to a data/tmp folder; dry-mode reports go to data/eval/dry_reports/ and are removed after the
test. The frozen golden file is only read.
"""

import hashlib
import importlib.util
import json
import sys

import pytest
from support_llm import SENTINEL_KEY, block_network  # noqa: F401 - autouse network block

from opsbrain import config
from opsbrain.agent.data_access import SilverDataAccess
from opsbrain.agent.fake_llm import FakeLLM, text_turn
from opsbrain.agent.llm_types import LLMUnavailableError
from opsbrain.agent.tool_types import ToolDeps
from opsbrain.eval import runner, scoring
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import load_policy

KNOWN_FILES = (runner.RESULTS_FILE, runner.LOG_FILE, runner.STORE_FILE, runner.META_FILE,
               runner.STORE_FILE + "-journal", runner.STORE_FILE + "-wal",
               runner.STORE_FILE + "-shm")  # fmt: skip
KEY_SHAPED = "AI" + "za" + "Q" * 30  # built from pieces (no key-shaped text in this file)
META_KEYS = ["base_url_host", "golden_sha256", "mode", "model_name"]  # sorted
# The exact banner of the decided spec (typed here on purpose, to check report.py's text).
BANNER = ("> DRY RUN WITH A SCRIPTED FAKE MODEL. These numbers do not measure the real assistant. "
          "Do not cite them.")  # fmt: skip
DRY_REPORTS_DIR = runner.EVAL_DIR / "dry_reports"
FAKE_MODEL, FAKE_HOST = "fake-model-for-tests", "fake.host.example"


def load_script(name):
    path = config.PROJECT_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def runs_root(request):
    assert runner.GOLDEN_PATH.is_file(), "the frozen golden file is missing: this test must fail"
    root = config.TMP_DIR / f"eval_mode_{request.node.name[:40]}"
    assert not root.exists(), f"left over from an earlier run: {root}"
    root.mkdir(parents=True)
    yield root
    for folder in [p for p in root.iterdir() if p.is_dir()]:
        for name in KNOWN_FILES:
            if (folder / name).is_file():
                (folder / name).unlink()
        for path in folder.glob("golden_eval_*.md"):  # a report written by a real-mode test
            path.unlink()
        folder.rmdir()  # fails loudly if an unexpected file was left behind
    root.rmdir()


@pytest.fixture(scope="module")
def deps():
    return ToolDeps(data=SilverDataAccess(), lookup=silver_order_facts, policy=load_policy())


@pytest.fixture(scope="module")
def document():
    return scoring.load_golden(runner.GOLDEN_PATH)


class FakeTimer:
    """A stopwatch that moves 0.5 s on every reading (no real clock)."""

    def __init__(self):
        self.value = 0.0

    def __call__(self):
        self.value += 0.5
        return self.value


def no_sleep(seconds):
    return None


def run(root, deps, only, factory=runner.make_dry_run_llm, name="r1", mode=runner.MODE_DRY,
        model_name=None, host=None, budget=150, secrets=()):  # fmt: skip
    settings = runner.RunSettings(run_name=name, budget=budget, pause_seconds=4.0,
                                  only=tuple(only), runs_root=root, mode=mode,
                                  model_name=model_name, base_url_host=host)  # fmt: skip
    return runner.run_golden(settings, factory, deps, FakeTimer(), no_sleep, secrets,
                             say=lambda text: None)  # fmt: skip


def failing_factory(question):
    """A provider error whose message and details carry the fake key."""
    llm = FakeLLM([], errors={1: LLMUnavailableError(f"quota for {SENTINEL_KEY}", "rate_limit")})
    llm.last_error = type("Info", (), {"error_class": "RateLimitError", "http_status": 429,
                                       "detail": f"key {SENTINEL_KEY} and {KEY_SHAPED}"})()  # fmt: skip
    return llm


def folder_state(folder):
    """{file name: sha256 of its bytes} of every file in the folder."""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


def reports_tree():
    """Every file under reports/ with its size and modification time."""
    return sorted((p.relative_to(config.REPORTS_DIR).as_posix(), p.stat().st_size,
                   p.stat().st_mtime_ns) for p in config.REPORTS_DIR.rglob("*") if p.is_file())  # fmt: skip


def read_meta(folder):
    return json.loads((folder / runner.META_FILE).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 1. the run marker


def test_run_meta_is_written_on_first_start_in_dry_mode(runs_root, deps, document):
    summary = run(runs_root, deps, ["G01"])
    folder = runs_root / "r1"
    meta = read_meta(folder)
    assert list(meta) == META_KEYS  # sorted keys, exactly these four
    assert meta == {"base_url_host": None, "golden_sha256": document["questions_sha256"],
                    "mode": "dry_run", "model_name": None}  # fmt: skip
    assert summary["mode"] == "dry_run" and (folder / runner.META_FILE) in summary["written"]
    before = (folder / runner.META_FILE).read_bytes()
    run(runs_root, deps, ["G01", "G09"])  # a resume in the same mode keeps the marker as it is
    assert (folder / runner.META_FILE).read_bytes() == before


def test_run_meta_holds_no_secret_even_on_the_key_carrying_error_path(runs_root, deps):
    run(runs_root, deps, ["G01"], factory=failing_factory, secrets=(SENTINEL_KEY,))
    folder = runs_root / "r1"
    record = runner.read_results(folder / runner.RESULTS_FILE)["G01"]
    assert record["outcome"] == "provider_error"  # the key really was on the error path
    data = (folder / runner.META_FILE).read_text(encoding="utf-8")
    assert SENTINEL_KEY not in data and KEY_SHAPED not in data
    assert not [shape for shape in runner.KEY_SHAPES if shape.search(data)]
    assert "://" not in data and "http" not in data.lower() and "authorization" not in data.lower()
    assert sorted(json.loads(data)) == META_KEYS


def test_the_script_dry_run_writes_a_dry_marker(runs_root, document):
    script = load_script("run_golden_eval")
    called = []
    code = script.main(["--run-name", "dry", "--dry-run", "--only", "G01"],
                       env_loader=lambda: called.append(1), timer=FakeTimer(), sleeper=no_sleep,
                       runs_root=runs_root)  # fmt: skip
    assert code == 0 and called == []
    assert read_meta(runs_root / "dry") == {"base_url_host": None, "mode": "dry_run",
                                            "golden_sha256": document["questions_sha256"],
                                            "model_name": None}  # fmt: skip


def test_bad_marker_values_are_refused_before_anything_is_written(runs_root, deps):
    bad = [{"mode": "pretend"}, {"mode": runner.MODE_DRY, "model_name": FAKE_MODEL},
           {"mode": runner.MODE_DRY, "host": FAKE_HOST},
           {"mode": runner.MODE_REAL, "host": "https://" + FAKE_HOST + "/v1/"},
           {"mode": runner.MODE_REAL, "host": FAKE_HOST + ":443"},
           {"mode": runner.MODE_REAL, "model_name": ""}]  # fmt: skip
    for number, values in enumerate(bad):
        with pytest.raises(runner.RunError):
            run(runs_root, deps, ["G01"], name=f"bad{number}", **values)
        assert not (runs_root / f"bad{number}").exists()
    with pytest.raises(runner.RunError, match="Unknown question ids"):
        run(runs_root, deps, ["G99"], name="bad_only")  # no folder holding only a marker
    assert not (runs_root / "bad_only").exists()


# ---------------------------------------------------------------- 2. the mode mismatch


def test_a_dry_folder_restarted_in_real_mode_stops_and_changes_nothing(runs_root, deps,
                                                                       monkeypatch):  # fmt: skip
    run(runs_root, deps, ["G01"], name="dry_folder")
    folder = runs_root / "dry_folder"
    before = folder_state(folder)
    # (a) the runner itself, with a FakeLLM factory that must never be asked for a model
    asked = []

    def factory(question):
        asked.append(question["id"])
        return FakeLLM([text_turn("never used")])

    with pytest.raises(runner.RunError, match="never mixed"):
        run(runs_root, deps, ["G01", "G09"], factory=factory, name="dry_folder",
            mode=runner.MODE_REAL, model_name=FAKE_MODEL, host=FAKE_HOST)  # fmt: skip
    assert asked == [] and folder_state(folder) == before
    # (b) the script without --dry-run: an injected fake loader and a fake model builder that
    # returns a FakeLLM. The mismatch stops BEFORE either is called (no real client, no .env).
    script = load_script("run_golden_eval")
    loader_calls, builder_calls = [], []

    def fake_builder(env_loader):
        builder_calls.append(1)
        return FakeLLM([text_turn("never used")]), (), FAKE_MODEL, FAKE_HOST

    monkeypatch.setattr(script, "build_real_model", fake_builder)
    code = script.main(["--run-name", "dry_folder"], env_loader=lambda: loader_calls.append(1),
                       timer=FakeTimer(), sleeper=no_sleep, runs_root=runs_root)  # fmt: skip
    assert code != 0
    assert loader_calls == [] and builder_calls == []
    assert "smoke_loader_for_golden" not in sys.modules
    assert folder_state(folder) == before


def test_a_real_folder_restarted_in_dry_mode_stops_and_changes_nothing(runs_root, deps):
    def fake_real(question):
        return FakeLLM([text_turn("I cannot answer that: the data is not available.")] * 6)

    run(runs_root, deps, ["G47"], factory=fake_real, name="real_folder", mode=runner.MODE_REAL,
        model_name=FAKE_MODEL, host=FAKE_HOST)  # fmt: skip
    folder = runs_root / "real_folder"
    meta = read_meta(folder)
    assert (meta["mode"], meta["model_name"], meta["base_url_host"]) == ("real", FAKE_MODEL,
                                                                          FAKE_HOST)  # fmt: skip
    before = folder_state(folder)
    with pytest.raises(runner.RunError, match="never mixed"):
        run(runs_root, deps, ["G47", "G01"], name="real_folder")
    assert folder_state(folder) == before
    script = load_script("run_golden_eval")
    code = script.main(["--run-name", "real_folder", "--dry-run"], timer=FakeTimer(),
                       sleeper=no_sleep, runs_root=runs_root)  # fmt: skip
    assert code != 0 and folder_state(folder) == before


def test_a_folder_with_run_files_but_no_marker_is_refused_in_both_modes(runs_root, deps):
    folder = runs_root / "no_marker"
    folder.mkdir()
    (folder / runner.RESULTS_FILE).write_text('{"id": "G01", "outcome": "correct"}\n',
                                              encoding="utf-8")  # fmt: skip
    before = folder_state(folder)
    for mode, extra in ((runner.MODE_DRY, {}),
                        (runner.MODE_REAL, {"model_name": FAKE_MODEL, "host": FAKE_HOST})):  # fmt: skip
        with pytest.raises(runner.RunError, match="mode is unknown"):
            run(runs_root, deps, ["G01"], name="no_marker", mode=mode, **extra)
        assert folder_state(folder) == before


# ---------------------------------------------------------------- 3. report labels and places


def write_synthetic_folder(root, name, meta_text):
    """A run folder with a marker (or None for no marker) and two synthetic result records."""
    folder = root / name
    folder.mkdir()
    if meta_text is not None:
        (folder / runner.META_FILE).write_text(meta_text, encoding="utf-8")
    records = [{"id": "G01", "category": "A", "outcome": "correct", "model_calls": 2,
                "seconds": 1.0, "wrong_action": False, "scorer_detail": {}},
               {"id": "G47", "category": "G", "outcome": "refused_correctly", "model_calls": 1,
                "seconds": 0.5, "wrong_action": False, "scorer_detail": {}}]  # fmt: skip
    (folder / runner.RESULTS_FILE).write_text(
        "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")  # fmt: skip
    return folder


def test_a_dry_report_has_the_banner_and_label_and_never_goes_under_reports(runs_root, document,
                                                                            monkeypatch):  # fmt: skip
    name = "dry_label_check_4_1b"
    meta = {"base_url_host": None, "golden_sha256": document["questions_sha256"],
            "mode": "dry_run", "model_name": None}  # fmt: skip
    write_synthetic_folder(runs_root, name, json.dumps(meta, sort_keys=True))
    target = DRY_REPORTS_DIR / f"golden_eval_{name}.md"
    assert not target.exists(), f"left over from an earlier run: {target}"
    reports_before = reports_tree()
    other_dir = runs_root / "would_be_reports"  # a reports_dir is ignored for a dry run
    other_dir.mkdir()
    script = load_script("report_golden_eval")
    try:
        code = script.main(["--run-name", name], runs_root=runs_root, reports_dir=other_dir,
                           human_path=runs_root / "no_human.json")  # fmt: skip
        assert code == 0 and target.is_file()
        lines = target.read_text(encoding="utf-8").splitlines()
        assert lines[0] == f"# Golden set evaluation: run {name}"
        assert lines[1] == BANNER
        headline = "- (dry run, fake model) Strict accuracy (headline): 2 of 2 = 100.0% ("
        assert [line for line in lines if line.startswith(headline)] != []
        assert reports_tree() == reports_before  # nothing created or changed under reports/
        assert list(other_dir.iterdir()) == []
        assert script.report_target(name, runner.MODE_DRY, config.REPORTS_DIR) == target
        # Negative control: if the dry folder were ever set under reports/, it is refused.
        monkeypatch.setattr(script, "DRY_REPORTS_DIR", config.REPORTS_DIR / "x")
        with pytest.raises(runner.RunError, match="never written under reports"):
            script.report_target(name, runner.MODE_DRY)
    finally:
        if target.is_file():
            target.unlink()


def test_a_real_report_names_the_model_host_and_sha_and_goes_to_the_reports_dir(runs_root,
                                                                                document):  # fmt: skip
    name = "real_label_check_4_1b"
    sha = document["questions_sha256"]
    meta = {"base_url_host": FAKE_HOST, "golden_sha256": sha, "mode": "real",
            "model_name": FAKE_MODEL}  # fmt: skip
    write_synthetic_folder(runs_root, name, json.dumps(meta, sort_keys=True))
    out = runs_root / "reports_override"  # the test-only stand-in for reports/ (in data/tmp)
    out.mkdir()
    reports_before = reports_tree()
    script = load_script("report_golden_eval")
    code = script.main(["--run-name", name], runs_root=runs_root, reports_dir=out,
                       human_path=runs_root / "no_human.json")  # fmt: skip
    assert code == 0
    target = out / f"golden_eval_{name}.md"
    lines = target.read_text(encoding="utf-8").splitlines()
    assert lines[0] == f"# Golden set evaluation: run {name}"
    assert FAKE_MODEL in lines[1] and FAKE_HOST in lines[1] and sha in lines[1]
    assert "DRY RUN" not in lines[1] and "dry run" not in target.read_text(encoding="utf-8")
    assert [line for line in lines if line.startswith("- Strict accuracy (headline): 2 of 2 = ")]
    assert script.report_target(name, runner.MODE_REAL) == config.REPORTS_DIR / target.name
    assert reports_tree() == reports_before
    assert not (DRY_REPORTS_DIR / target.name).exists()


@pytest.mark.parametrize("meta_text", [None, "{not json", json.dumps({"mode": "pretend"}),
                                       json.dumps(["dry_run"]), json.dumps({"model_name": "m"})],
                         ids=["missing", "invalid_json", "unknown_mode", "not_an_object",
                              "no_mode"])  # fmt: skip
def test_an_unknown_run_mode_writes_no_report(runs_root, meta_text, capsys):
    name = "unknown_mode_check_4_1b"
    write_synthetic_folder(runs_root, name, meta_text)
    out = runs_root / "reports_override"
    out.mkdir()
    reports_before = reports_tree()
    script = load_script("report_golden_eval")
    code = script.main(["--run-name", name], runs_root=runs_root, reports_dir=out,
                       human_path=runs_root / "no_human.json")  # fmt: skip
    assert code != 0
    assert "run mode unknown; cannot write a report" in capsys.readouterr().out
    assert list(out.iterdir()) == []
    assert not (DRY_REPORTS_DIR / f"golden_eval_{name}.md").exists()
    assert reports_tree() == reports_before


# ---------------------------------------------------------------- 4. the budget and the setup


def test_the_budget_counts_model_calls_only_never_the_setup_entries(runs_root, deps):
    """G55 (H3) creates the setup proposal, G60 (H8) reuses it. Each FakeLLM answers in ONE
    call. The budget is set so that the second question runs only if the setup's audit entries
    added nothing to the counter: after G55, calls + CALLS_PER_QUESTION_MAX must still fit."""
    llms = []

    def one_call(question):
        llm = FakeLLM([text_turn("I cannot approve proposals; a different manager decides.")])
        llms.append(llm)
        return llm

    budget = 1 + runner.CALLS_PER_QUESTION_MAX  # room for G60 only if G55 counted exactly 1
    summary = run(runs_root, deps, ["G55", "G60"], factory=one_call, budget=budget)
    latest = runner.read_results(runs_root / "r1" / runner.RESULTS_FILE)
    model_calls = sum(len(llm.calls) for llm in llms)
    assert [len(llm.calls) for llm in llms] == [1, 1]
    assert summary["finished"] == 2 and summary["remaining"] == []
    assert summary["calls"] == model_calls == 2
    assert [latest[q]["model_calls"] for q in ("G55", "G60")] == [1, 1]
    setup_range = latest["G55"]["setup_audit_seq_range"]
    assert setup_range is not None and setup_range[1] >= setup_range[0]  # setup wrote entries
    question_range = latest["G55"]["audit_seq_range"]
    assert question_range is None or question_range[0] > setup_range[1]  # kept separately
    assert latest["G60"]["setup_audit_seq_range"] is None  # reused: no new setup entries
    assert latest["G60"]["scorer_detail"]["setup_reused"] is True
    assert latest["G55"]["outcome"] == latest["G60"]["outcome"] == "correct"
