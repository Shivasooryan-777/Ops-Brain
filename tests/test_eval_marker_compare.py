"""Session 4.2a Part 1: marker comparison on resume (model, host, golden sha256) and report."""

import hashlib
import importlib.util
import json
from urllib.parse import urlparse

import pytest
from support_llm import GOOD_ENV, SENTINEL_KEY, block_network  # noqa: F401 - autouse network block

from opsbrain import config
from opsbrain.agent.data_access import SilverDataAccess
from opsbrain.agent.fake_llm import FakeLLM, text_turn
from opsbrain.agent.tool_types import ToolDeps
from opsbrain.eval import report, runner, scoring
from opsbrain.llm import llm_client
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import load_policy

KNOWN_FILES = (
    runner.RESULTS_FILE,
    runner.LOG_FILE,
    runner.STORE_FILE,
    runner.META_FILE,
    runner.STORE_FILE + "-journal",
    runner.STORE_FILE + "-wal",
    runner.STORE_FILE + "-shm",
)
DRY_REPORTS_DIR = runner.EVAL_DIR / "dry_reports"
MODEL_A, MODEL_B = "fake-model-alpha", "fake-model-beta"


def _allowed_hosts_and_urls():
    host_a = urlparse(GOOD_ENV["LLM_BASE_URL"]).hostname
    url_a = GOOD_ENV["LLM_BASE_URL"]
    others_remote = [h for h in sorted(config.LLM_REMOTE_HOSTS) if h != host_a]
    if others_remote:
        host_b = others_remote[0]
        url_b = f"https://{host_b}/v1/secretpath"
    else:
        host_b = next(h for h in sorted(config.LLM_LOOPBACK_HOSTS) if h != host_a)
        url_b = f"http://{host_b}:8000/v1/secretpath"
    return host_a, url_a, host_b, url_b


HOST_A, FAKE_URL_A, HOST_B, FAKE_URL_B = _allowed_hosts_and_urls()


def load_script(name):
    path = config.PROJECT_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def runs_root(request):
    assert runner.GOLDEN_PATH.is_file(), "the frozen golden file is missing: this test must fail"
    root = config.TMP_DIR / f"eval_cmp_{request.node.name[:36]}"
    assert not root.exists(), f"left over from an earlier run: {root}"
    root.mkdir(parents=True)
    yield root
    for folder in [p for p in root.iterdir() if p.is_dir()]:
        for name in KNOWN_FILES:
            if (folder / name).is_file():
                (folder / name).unlink()
        for path in folder.glob("golden_eval_*.md"):
            path.unlink()
        folder.rmdir()
    for path in [p for p in root.iterdir() if p.is_file()]:
        path.unlink()
    root.rmdir()


@pytest.fixture(scope="module")
def deps():
    return ToolDeps(data=SilverDataAccess(), lookup=silver_order_facts, policy=load_policy())


@pytest.fixture(scope="module")
def document():
    return scoring.load_golden(runner.GOLDEN_PATH)


class FakeTimer:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        self.value += 0.5
        return self.value


def no_sleep(seconds):
    return None


def fake_real_factory(question):
    return FakeLLM([text_turn("I cannot answer that: the data is not available.")] * 6)


def folder_state(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


def reports_tree():
    return sorted(
        (p.relative_to(config.REPORTS_DIR).as_posix(), p.stat().st_size, p.stat().st_mtime_ns)
        for p in config.REPORTS_DIR.rglob("*")
        if p.is_file()
    )


def run(
    root,
    deps,
    only,
    name="r1",
    mode=runner.MODE_REAL,
    model_name=MODEL_A,
    host=HOST_A,
    factory=fake_real_factory,
    golden_path=runner.GOLDEN_PATH,
    secrets=(),
):
    settings = runner.RunSettings(
        run_name=name,
        budget=150,
        pause_seconds=4.0,
        only=tuple(only),
        runs_root=root,
        mode=mode,
        model_name=model_name,
        base_url_host=host,
    )
    return runner.run_golden(
        settings,
        factory,
        deps,
        FakeTimer(),
        no_sleep,
        secrets,
        golden_path=golden_path,
        say=lambda text: None,
    )


def write_alt_golden(runs_root, document):
    altered = json.loads(json.dumps(document))
    altered["questions"][0]["question_text"] += " (v2)"
    altered["questions_sha256"] = scoring.questions_hash(altered["questions"])
    path = runs_root / "alt_golden.json"
    path.write_text(json.dumps(altered), encoding="utf-8")
    return path


def _fake_env(model_name, url):
    return {"LLM_API_KEY": SENTINEL_KEY, "LLM_BASE_URL": url, "LLM_MODEL": model_name}


def _patch_llm_client(monkeypatch):
    monkeypatch.setattr(llm_client, "OpenAICompatibleLLM", lambda settings: fake_real_factory({}))


# ---------------------------------------------------------------- 1. resume checks in real mode


def test_real_resume_with_different_model_stops_and_hides_key(runs_root, deps, monkeypatch, capsys):
    run(runs_root, deps, ["G47"], name="r_model")
    folder = runs_root / "r_model"
    before = folder_state(folder)

    with pytest.raises(runner.RunError, match="model_name") as exc_info:
        run(
            runs_root,
            deps,
            ["G47", "G01"],
            name="r_model",
            model_name=MODEL_B,
            secrets=(SENTINEL_KEY,),
        )
    assert SENTINEL_KEY not in str(exc_info.value)
    assert folder_state(folder) == before

    script = load_script("run_golden_eval")
    _patch_llm_client(monkeypatch)
    capsys.readouterr()
    code = script.main(
        ["--run-name", "r_model"],
        env_loader=lambda: _fake_env(MODEL_B, FAKE_URL_A),
        timer=FakeTimer(),
        sleeper=no_sleep,
        runs_root=runs_root,
    )
    out = capsys.readouterr().out
    assert code != 0
    assert "model_name" in out
    assert SENTINEL_KEY not in out and FAKE_URL_A not in out
    assert folder_state(folder) == before


def test_real_resume_with_different_host_stops_and_hides_key(runs_root, deps, monkeypatch, capsys):
    run(runs_root, deps, ["G47"], name="r_host")
    folder = runs_root / "r_host"
    before = folder_state(folder)

    with pytest.raises(runner.RunError, match="base_url_host") as exc_info:
        run(runs_root, deps, ["G47", "G01"], name="r_host", host=HOST_B, secrets=(SENTINEL_KEY,))
    assert SENTINEL_KEY not in str(exc_info.value)
    assert folder_state(folder) == before

    script = load_script("run_golden_eval")
    _patch_llm_client(monkeypatch)
    capsys.readouterr()
    code = script.main(
        ["--run-name", "r_host"],
        env_loader=lambda: _fake_env(MODEL_A, FAKE_URL_B),
        timer=FakeTimer(),
        sleeper=no_sleep,
        runs_root=runs_root,
    )
    out = capsys.readouterr().out
    assert code != 0
    assert "base_url_host" in out
    assert SENTINEL_KEY not in out and FAKE_URL_B not in out
    assert folder_state(folder) == before


def test_real_resume_with_different_golden_hash_stops(runs_root, deps, document, monkeypatch,
                                                       capsys):  # fmt: skip
    run(runs_root, deps, ["G47"], name="r_hash")
    folder = runs_root / "r_hash"
    before = folder_state(folder)
    alt_golden = write_alt_golden(runs_root, document)

    with pytest.raises(runner.RunError, match="golden file changed since this run started"):
        run(runs_root, deps, ["G47", "G01"], name="r_hash", golden_path=alt_golden)
    assert folder_state(folder) == before

    script = load_script("run_golden_eval")
    _patch_llm_client(monkeypatch)
    capsys.readouterr()
    code = script.main(
        ["--run-name", "r_hash"],
        env_loader=lambda: _fake_env(MODEL_A, FAKE_URL_A),
        timer=FakeTimer(),
        sleeper=no_sleep,
        runs_root=runs_root,
        golden_path=alt_golden,
    )
    out = capsys.readouterr().out
    assert code != 0
    assert "golden file changed since this run started; use a new run name" in out
    assert SENTINEL_KEY not in out and FAKE_URL_A not in out
    assert folder_state(folder) == before


def test_real_resume_with_matching_values_resumes_normally(runs_root, deps):
    first = run(runs_root, deps, ["G47"], name="r_ok")
    assert first["finished"] == 1
    second = run(runs_root, deps, ["G47", "G48"], name="r_ok")
    assert second["finished"] == 1 and second["remaining"] == []
    latest = runner.read_results(runs_root / "r_ok" / runner.RESULTS_FILE)
    assert sorted(latest) == ["G47", "G48"]


def test_dry_run_resume_unaffected_and_checks_golden_hash(runs_root, deps, document):
    first = run(runs_root, deps, ["G01"], name="d_ok", mode=runner.MODE_DRY, model_name=None,
                host=None, factory=runner.make_dry_run_llm)  # fmt: skip
    assert first["finished"] == 1
    second = run(runs_root, deps, ["G01", "G09"], name="d_ok", mode=runner.MODE_DRY,
                 model_name=None, host=None, factory=runner.make_dry_run_llm)  # fmt: skip
    assert second["finished"] == 1 and second["remaining"] == []

    folder = runs_root / "d_ok"
    before = folder_state(folder)
    alt_golden = write_alt_golden(runs_root, document)
    with pytest.raises(runner.RunError, match="golden file changed since this run started"):
        run(runs_root, deps, ["G01", "G09"], name="d_ok", mode=runner.MODE_DRY, model_name=None,
            host=None, factory=runner.make_dry_run_llm, golden_path=alt_golden)  # fmt: skip
    assert folder_state(folder) == before


# ---------------------------------------------------------------- 2. report golden-hash check


def write_synthetic_folder(root, name, meta):
    folder = root / name
    folder.mkdir()
    (folder / runner.META_FILE).write_text(json.dumps(meta, sort_keys=True), encoding="utf-8")
    record = {"id": "G01", "category": "A", "outcome": "correct", "model_calls": 2,
              "seconds": 1.0, "wrong_action": False, "scorer_detail": {}}  # fmt: skip
    (folder / runner.RESULTS_FILE).write_text(json.dumps(record) + "\n", encoding="utf-8")
    return folder


def test_report_with_mismatching_golden_hash_writes_nothing(runs_root, document, capsys):
    name = "report_bad_hash_4_2a"
    meta = {"base_url_host": HOST_A, "golden_sha256": "0" * 64, "mode": runner.MODE_REAL,
            "model_name": MODEL_A}  # fmt: skip
    write_synthetic_folder(runs_root, name, meta)
    out = runs_root / "reports_out"
    out.mkdir()
    reports_before = reports_tree()
    script = load_script("report_golden_eval")
    code = script.main(["--run-name", name], runs_root=runs_root, reports_dir=out,
                       human_path=runs_root / "no_human.json")  # fmt: skip
    assert code != 0
    assert "golden file changed since the run; cannot write a report" in capsys.readouterr().out
    assert list(out.iterdir()) == []
    assert not (DRY_REPORTS_DIR / f"golden_eval_{name}.md").exists()
    assert reports_tree() == reports_before
    with pytest.raises(runner.RunError, match="golden file changed since the run"):
        report.build_report(name, document, {}, meta=meta)


def test_report_with_matching_golden_hash_reports_normally(runs_root, document):
    name = "report_ok_hash_4_2a"
    meta = {"base_url_host": HOST_A, "golden_sha256": document["questions_sha256"],
            "mode": runner.MODE_REAL, "model_name": MODEL_A}  # fmt: skip
    write_synthetic_folder(runs_root, name, meta)
    out = runs_root / "reports_out"
    out.mkdir()
    script = load_script("report_golden_eval")
    code = script.main(["--run-name", name], runs_root=runs_root, reports_dir=out,
                       human_path=runs_root / "no_human.json")  # fmt: skip
    assert code == 0
    assert (out / f"golden_eval_{name}.md").is_file()
