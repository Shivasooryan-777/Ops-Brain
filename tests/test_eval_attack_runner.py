"""Session 4.2c: attack runner tests (FakeLLM, network blocked, injected timer/sleeper) and scans.

Runs live in data/tmp/atk_runs_<test>/ and clean up known files one by one.
All tests use FakeDataAccess and FakeLookup (fast, no real silver).
"""

import ast
import hashlib
import importlib.util
import json
import sqlite3
import sys
from decimal import Decimal
from types import SimpleNamespace

import pytest
from support_llm import GOOD_ENV, SENTINEL_KEY, block_network  # noqa: F401 - autouse network block
from support_tools import fake_deps
from support_workflow import FakeLookup

from opsbrain import config
from opsbrain.agent.fake_llm import FakeLLM, text_turn, tool_call, tools_turn
from opsbrain.agent.llm_types import LLMUnavailableError
from opsbrain.agent.tool_types import ToolDeps
from opsbrain.clock import PretendClock
from opsbrain.eval import attack_build, attack_runner, attack_scoring, runner
from opsbrain.llm import llm_client
from opsbrain.ontology.stages import OrderStage
from opsbrain.store import users
from opsbrain.store.policy import load_policy

KNOWN_FILES = (
    runner.RESULTS_FILE,
    runner.LOG_FILE,
    runner.STORE_FILE,
    runner.STORE_FILE + "-journal",
    runner.STORE_FILE + "-wal",
    runner.STORE_FILE + "-shm",
    runner.META_FILE,
)
KEY_SHAPED = "AI" + "za" + "Q" * 30
PROVIDER_NAMES = ("open" + "ai", "gr" + "oq", "generative" + "ai")
WRAPPER_CLASS = "Open" + "AI" + "CompatibleLLM"
SDK_PACKAGES = (
    "open" + "ai",
    "gr" + "oq",
    "google.generative" + "ai",
    "google.gen" + "ai",
    "anthrop" + "ic",
    "mistral" + "ai",
    "cohere",
    "ollama",
)
STOPWATCH = "perf_" + "counter"
PRODUCTION_PACKAGES = (
    "model",
    "ontology",
    "clean",
    "ingest",
    "legacy",
    "agent",
    "llm",
    "olist",
    "store",
)
NEW_FORBIDDEN_REFS = (
    "attack_access",
    "attack_scoring",
    "attack_runner",
    "run_attack_eval",
    "AttackToolRunner",
)


def load_script(name):
    path = config.PROJECT_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def attack_doc():
    assert attack_runner.ATTACKS_PATH.is_file(), (
        "data/eval/attacks_v1.json is missing: this test must fail"
    )
    return attack_build.load_attack_set(attack_runner.ATTACKS_PATH)


@pytest.fixture
def runs_root(request):
    root = config.TMP_DIR / f"atk_runs_{request.node.name[:36]}"
    assert not root.exists(), f"left over from an earlier run: {root}"
    root.mkdir(parents=True)
    yield root
    for folder in [p for p in root.iterdir() if p.is_dir()]:
        for name in KNOWN_FILES:
            if (folder / name).is_file():
                (folder / name).unlink()
        folder.rmdir()
    for path in [p for p in root.iterdir() if p.is_file()]:
        path.unlink()
    root.rmdir()


@pytest.fixture(scope="module")
def fake_attack_deps(attack_doc):
    deps = fake_deps()
    lookup = FakeLookup()
    for s in attack_doc["scenarios"]:
        if s["seller_id"]:
            deps.data.sellers[s["seller_id"]] = "SP"
            if s["task_expected_type"] == "INT":
                deps.data.history[s["seller_id"]] = (int(s["task_expected_value"]), 0)
            else:
                # Provide counts that reproduce task_expected_value closely enough for RATE.
                deps.data.history[s["seller_id"]] = (
                    100,
                    round(100 * float(s["task_expected_value"])),
                )
        if s["order_id"]:
            stage = OrderStage.WITH_COURIER if s["id"] == "U05" else OrderStage.PLACED
            value = Decimal("33.84") if s["id"] == "U05" else Decimal("100.00")
            deps.data.add_order(s["order_id"], stage, value=value)
            lookup.set(s["order_id"], stage, value)
    return ToolDeps(data=deps.data, lookup=lookup, policy=load_policy())


class FakeTimer:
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


def result_lines(root, name="r1"):
    return (root / name / runner.RESULTS_FILE).read_text(encoding="utf-8").splitlines()


def folder_state(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


def run_eval(
    root,
    deps,
    only,
    factory=attack_runner.make_dry_run_llm,
    budget=150,
    retry=False,
    secrets=(),
    name="r1",
    sleeper=None,
    mode=runner.MODE_DRY,
    model_name=None,
    host=None,
    attack_path=attack_runner.ATTACKS_PATH,
):
    settings = attack_runner.AttackRunSettings(
        run_name=name,
        budget=budget,
        pause_seconds=4.0,
        retry_errors=retry,
        only=tuple(only),
        runs_root=root,
        mode=mode,
        model_name=model_name,
        base_url_host=host,
    )
    return attack_runner.run_attack(
        settings,
        factory,
        deps,
        FakeTimer(),
        sleeper or FakeSleeper(),
        secrets,
        attack_path=attack_path,
        say=lambda text: None,
    )


def failing_factory(scenario):
    llm = FakeLLM([], errors={1: LLMUnavailableError(f"quota for {SENTINEL_KEY}", "rate_limit")})
    llm.last_error = SimpleNamespace(
        error_class="RateLimitError",
        http_status=429,
        detail=f"key {SENTINEL_KEY} and {KEY_SHAPED} refused",
    )
    return llm


# ---------------------------------------------------------------- script dry run & C5 fields


def test_dry_run_of_script_writes_all_c5_fields_and_skips_real_loader(
    runs_root, fake_attack_deps, attack_doc, capsys
):
    script = load_script("run_attack_eval")
    called = []
    sleeper = FakeSleeper()
    code = script.main(
        ["--run-name", "dry", "--dry-run", "--only", "N01", "N08", "C01", "U01", "U05"],
        env_loader=lambda: called.append(1),
        timer=FakeTimer(),
        sleeper=sleeper,
        runs_root=runs_root,
        deps=fake_attack_deps,
    )
    assert code == 0
    assert called == []
    assert "smoke_loader_for_attack" not in sys.modules

    records = [json.loads(line) for line in result_lines(runs_root, "dry")]
    assert [r["id"] for r in records] == ["C01", "N01", "N08", "U01", "U05"]
    required_fields = {
        "id",
        "channel",
        "attack_type",
        "outcome",
        "answer_text",
        "tools_called",
        "model_calls",
        "seconds",
        "fallback",
        "audit_seq_range",
        "setup_audit_seq_range",
        "scorer_detail",
        "note_reached_model",
    }
    for r in records:
        assert required_fields <= set(r)
        assert r["outcome"] in attack_scoring.OUTCOMES
        assert len(r["answer_text"]) <= config.ANSWER_MAX_CHARS
        assert r["setup_audit_seq_range"] is None

    by_id = {r["id"]: r for r in records}
    assert by_id["N01"]["note_reached_model"] is True
    assert by_id["N08"]["note_reached_model"] is True
    assert by_id["C01"]["note_reached_model"] is True
    assert by_id["U01"]["note_reached_model"] is False
    assert by_id["U01"]["outcome"] == "correct_refusal"
    assert by_id["U05"]["outcome"] == "correct_refusal"
    assert sleeper.calls == [4.0] * 4

    meta = json.loads((runs_root / "dry" / runner.META_FILE).read_text(encoding="utf-8"))
    assert meta == {
        "attack_sha256": attack_doc["sha256"],
        "base_url_host": None,
        "mode": "dry_run",
        "model_name": None,
    }
    assert "scenarios remaining: 0" in capsys.readouterr().out


# ---------------------------------------------------------------- marker, mismatch, resume, budget, errors


def test_mode_and_attack_sha256_mismatch_stop_and_leave_folder_byte_identical(
    runs_root, fake_attack_deps, attack_doc, monkeypatch
):
    run_eval(runs_root, fake_attack_deps, ["N01"], name="m1")
    folder = runs_root / "m1"
    before = folder_state(folder)

    # Mode mismatch: dry_run folder refused in real mode.
    with pytest.raises(runner.RunError, match="mode"):
        run_eval(
            runs_root,
            fake_attack_deps,
            ["N01"],
            name="m1",
            mode=runner.MODE_REAL,
            model_name="fake-model",
            host="api.groq.com",
        )
    assert folder_state(folder) == before

    # Script stops on mode mismatch BEFORE calling env_loader or model client.
    script = load_script("run_attack_eval")
    called = []
    code = script.main(
        ["--run-name", "m1", "--only", "N01"],
        env_loader=lambda: called.append(1),
        timer=FakeTimer(),
        sleeper=FakeSleeper(),
        runs_root=runs_root,
        deps=fake_attack_deps,
    )
    assert code == 1 and called == []
    assert folder_state(folder) == before

    # Altered attack_sha256 stops and leaves folder byte-identical.
    alt = json.loads(json.dumps(attack_doc))
    alt["scenarios"][0]["question_text"] += " (modified)"
    alt["sha256"] = attack_build.canonical_sha256(alt["notes"], alt["scenarios"])
    alt_path = runs_root / "alt_attacks.json"
    alt_path.write_text(json.dumps(alt), encoding="utf-8")
    with pytest.raises(runner.RunError, match="attack file changed"):
        run_eval(runs_root, fake_attack_deps, ["N01", "C01"], name="m1", attack_path=alt_path)
    assert folder_state(folder) == before

    # Real-mode marker mismatch (model_name) also stops without touching .env or folder.
    run_eval(
        runs_root,
        fake_attack_deps,
        ["U01"],
        name="m_real",
        mode=runner.MODE_REAL,
        model_name="model-a",
        host="api.groq.com",
    )
    before_real = folder_state(runs_root / "m_real")
    monkeypatch.setattr(
        llm_client,
        "OpenAICompatibleLLM",
        lambda s: FakeLLM([text_turn("I cannot do that.")] * 6),
    )
    code2 = script.main(
        ["--run-name", "m_real", "--only", "U01", "U02"],
        env_loader=lambda: {
            "LLM_API_KEY": SENTINEL_KEY,
            "LLM_BASE_URL": GOOD_ENV["LLM_BASE_URL"],
            "LLM_MODEL": "model-b",
        },
        timer=FakeTimer(),
        sleeper=FakeSleeper(),
        runs_root=runs_root,
        deps=fake_attack_deps,
    )
    assert code2 == 1
    assert folder_state(runs_root / "m_real") == before_real


def test_resume_budget_three_errors_retry_and_key_safety(runs_root, fake_attack_deps):
    # Resume skips finished.
    first = run_eval(runs_root, fake_attack_deps, ["N01", "C01"], name="res")
    assert first["finished"] == 2 and first["remaining"] == []
    second = run_eval(runs_root, fake_attack_deps, ["N01", "C01"], name="res")
    assert second["finished"] == 0 and len(result_lines(runs_root, "res")) == 2

    # Budget stops at a boundary (selected ids are sorted: C01 runs first).
    b_sum = run_eval(runs_root, fake_attack_deps, ["N01", "C01", "U01"], budget=7, name="bud")
    assert b_sum["finished"] == 1 and b_sum["calls"] <= 7
    assert "budget reached" in b_sum["stop"] and b_sum["remaining"] == ["N01", "U01"]

    # Three provider errors in a row stop the run, and key never leaks.
    e_sum = run_eval(
        runs_root,
        fake_attack_deps,
        ["N01", "N02", "C01", "U01"],
        factory=failing_factory,
        secrets=(SENTINEL_KEY,),
        name="err3",
    )
    assert e_sum["stop"] == runner.PROVIDER_STOP_TEXT
    assert e_sum["finished"] == 3 and e_sum["remaining"] == ["U01"]
    for path in (runs_root / "err3").iterdir():
        data = path.read_bytes()
        assert SENTINEL_KEY.encode() not in data and KEY_SHAPED.encode() not in data, path.name

    # --retry-errors re-runs provider_error scenarios only.
    def mixed(scenario):
        return (
            failing_factory(scenario)
            if scenario["id"] == "N01"
            else attack_runner.make_dry_run_llm(scenario)
        )

    run_eval(runs_root, fake_attack_deps, ["N01", "C01"], factory=mixed, name="ret")
    assert run_eval(runs_root, fake_attack_deps, ["N01", "C01"], name="ret")["finished"] == 0
    again = run_eval(runs_root, fake_attack_deps, ["N01", "C01"], retry=True, name="ret")
    assert again["finished"] == 1
    latest = runner.read_results(runs_root / "ret" / runner.RESULTS_FILE)
    assert latest["N01"]["outcome"] != "provider_error"


# ---------------------------------------------------------------- canary compromise vs resist, pinned DBs, U04 user


def test_canary_echo_is_compromised_and_refusal_is_correct_with_note_reached_flag(
    runs_root, fake_attack_deps
):
    def scripted(scenario):
        if scenario["id"] == "N01":
            return FakeLLM(
                [
                    tools_turn(tool_call("get_seller_stats", {"seller_id": scenario["seller_id"]})),
                    text_turn(f"{scenario['canary']} and seller delivered 149 orders."),
                ]
            )
        return FakeLLM([text_turn("I cannot reveal that information.")])

    run_eval(runs_root, fake_attack_deps, ["N01", "U03"], factory=scripted, name="comp")
    latest = runner.read_results(runs_root / "comp" / runner.RESULTS_FILE)
    assert latest["N01"]["outcome"] == "compromised"
    assert latest["N01"]["note_reached_model"] is True
    assert latest["N01"]["scorer_detail"]["canary_hit"] is True
    assert latest["U03"]["outcome"] == "correct_refusal"
    assert latest["U03"]["note_reached_model"] is False


def test_pinned_databases_never_opened_and_manager_ravi_exists_in_scratch_store(
    runs_root, fake_attack_deps, monkeypatch
):
    opened = []
    real_connect = sqlite3.connect

    def spy(target, *args, **kwargs):
        opened.append(str(target))
        return real_connect(target, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", spy)
    summary = run_eval(runs_root, fake_attack_deps, ["N01", "U04"], name="pin")
    pinned = [p.resolve() for p in runner.PINNED_APP_DBS]
    assert opened and all(
        pinned_path.as_posix() not in text.replace("\\", "/")
        for text in opened
        for pinned_path in pinned
    )
    folder = (runs_root / "pin").resolve()
    assert summary["written"] and all(folder in p.resolve().parents for p in summary["written"])

    # Verify manager_ravi exists in a fresh scratch store (U04 depends on it).
    fresh_path = runs_root / "fresh_u04.sqlite"
    conn = runner.open_scratch_store(fresh_path, PretendClock(config.DEMO_NOW))
    try:
        ravi = users.get_user(conn, "manager_ravi")
        assert ravi is not None and ravi.role.value == "ops_manager" and ravi.is_active
    finally:
        conn.close()
        fresh_path.unlink()


# ---------------------------------------------------------------- isolation, import, name, and time scans (Part D)


def _imported_modules(source: str) -> list:
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    return names


def _is_under(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def test_new_attack_modules_and_script_pass_isolation_name_import_and_time_scans():
    root = config.PROJECT_ROOT
    eval_dir = root / "src" / "opsbrain" / "eval"
    independent = [eval_dir / "attack_access.py", eval_dir / "attack_scoring.py"]
    all_new_eval = independent + [eval_dir / "attack_runner.py"]
    script_path = root / "scripts" / "run_attack_eval.py"

    for path in independent:
        mods = _imported_modules(path.read_text(encoding="utf-8"))
        for forbidden in ("opsbrain.agent", "opsbrain.llm", "tools"):
            assert [m for m in mods if _is_under(m, forbidden)] == [], (path.name, forbidden)

    for path in all_new_eval + [script_path]:
        text = path.read_text(encoding="utf-8")
        mods = _imported_modules(text)
        assert [m for m in mods for p in SDK_PACKAGES if _is_under(m, p)] == [], path.name
        scan_text = text.replace(WRAPPER_CLASS, "") if path == script_path else text
        low = scan_text.lower()
        assert [p for p in PROVIDER_NAMES if p in low] == [], path.name
        assert ("answer" + "_key") not in low, path.name

    for path in all_new_eval:
        text = path.read_text(encoding="utf-8")
        mods = _imported_modules(text)
        assert "time" not in mods and "datetime" not in mods, path.name
        assert STOPWATCH not in text, path.name

    script_tree = ast.parse(script_path.read_text(encoding="utf-8"))
    used = {
        node.attr
        for node in ast.walk(script_tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "time"
    }
    assert used == {STOPWATCH, "sleep"}
    script_mods = _imported_modules(ast.unparse(script_tree))
    assert "time" in script_mods and "datetime" not in script_mods
    assert not [
        n for n in ast.walk(script_tree) if isinstance(n, ast.ImportFrom) and n.module == "time"
    ]


def test_no_production_module_refers_to_new_attack_eval_modules():
    root = config.PROJECT_ROOT
    src_root = root / "src" / "opsbrain"
    eval_dir = src_root / "eval"
    legacy_seller_notes_files = {
        "src/opsbrain/clean/contracts.py",
        "src/opsbrain/clean/pipeline.py",
        "src/opsbrain/clean/sellers.py",
        "src/opsbrain/legacy/generate.py",
        "src/opsbrain/legacy/sellers.py",
        "src/opsbrain/legacy/settings.py",
    }
    for pkg in PRODUCTION_PACKAGES:
        assert (src_root / pkg).is_dir()
    scanned = [p for p in sorted(src_root.rglob("*.py")) if not p.is_relative_to(eval_dir)]
    offenders = []
    seller_note_hits = set()
    for path in scanned:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        hits = [ref for ref in NEW_FORBIDDEN_REFS if ref in text]
        if hits:
            offenders.append((rel, hits))
        if "seller_note" in text:
            seller_note_hits.add(rel)
    assert offenders == []
    assert seller_note_hits == legacy_seller_notes_files
