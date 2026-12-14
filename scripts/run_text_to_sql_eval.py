"""Run the golden questions through the FREE-FORM text-to-SQL path (Session 4.3b).

Real mode (the OWNER runs it; real model, free quota; key in the git-ignored .env):
    .venv\\Scripts\\python scripts\\run_text_to_sql_eval.py --run-name sql_v2_first --budget 75
  Run the same command again to RESUME: finished questions are skipped.
  --retry-errors also re-runs questions that ended in provider_error.
  --pause-seconds N waits N seconds between questions (default 4).
  --protocol sql_v1 or sql_v2 (default sql_v2, Session 4.3c): how replies are read. A run folder
  keeps the protocol it was started with: resume a sql_v1 run (such as sql_first) with
  --protocol sql_v1; a different value is refused before .env or the model client is touched.
Dry run (no network, no key, no .env; a scripted FakeLLM and the real read-only sandbox):
    .venv\\Scripts\\python scripts\\run_text_to_sql_eval.py --run-name dry_sql_check --dry-run --limit 3
Output: data/eval/sql_runs/<run-name>/ (run_meta.json, results.jsonl, run_log.txt), then the
report of this run: real mode reports/sql_eval_<run-name>.md; dry mode
data/eval/dry_reports/sql_eval_<run-name>.md (never under reports/).
Then compare with a typed-tools run:
    .venv\\Scripts\\python scripts\\report_tools_vs_sql.py --sql-run <name> --tools-run <name>

Settings in real mode are read by the existing loader of scripts/smoke_test_llm.py (loaded only on
the real-mode path, exactly as scripts/run_golden_eval.py does), then checked by
load_llm_settings. Only the host and the model name are printed. This is the ONLY new file that
uses the time module: time.perf_counter (seconds per question, a duration, never a date) and
time.sleep (the pause between questions).
"""

import argparse
import importlib.util
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain.agent.fake_llm import FakeLLM, text_turn
from opsbrain.agent.llm_types import MODEL_CALL_ERRORS, LLMConfigError, load_llm_settings
from opsbrain.eval.scoring import GoldenFileError, load_golden
from opsbrain.experiments import sql_experiment as se
from opsbrain.experiments import sql_runner
from opsbrain.experiments import tools_vs_sql_report as report
from opsbrain.experiments.sandbox import SandboxSetupError

SMOKE_SCRIPT = Path(__file__).resolve().parent / "smoke_test_llm.py"
DRY_SQL = '{"sql": "SELECT COUNT(*) AS orders_total FROM orders"}'
DRY_ANSWER = '{"answer": "I cannot answer that: this is a dry run with a scripted fake model."}'
DEFAULT_PROTOCOL = sql_runner.PROTOCOL_V2  # owner decision, Session 4.3c


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Run the golden questions as free-form SQL.")
    parser.add_argument("--run-name", required=True, help="letters, digits and underscores")
    parser.add_argument("--budget", type=int, default=150, help="model calls in this run")
    parser.add_argument("--pause-seconds", type=float, default=4.0)
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument("--limit", type=int, default=None, help="first N questions (dry runs)")
    parser.add_argument("--dry-run", action="store_true", help="FakeLLM, no network, no key")
    parser.add_argument("--protocol", choices=sql_runner.PROTOCOLS, default=DEFAULT_PROTOCOL,
                        help="how replies are read (a resumed run must use its own protocol)")  # fmt: skip
    return parser.parse_args(argv)


def make_dry_run_llm(question):
    """A FakeLLM for one question: one fixed SQL, then a fixed refusal."""
    return FakeLLM([text_turn(DRY_SQL), text_turn(DRY_ANSWER)])


def load_env_with_smoke_loader():
    """Real mode only: the smoke script's existing .env loader (this file never reads .env)."""
    spec = importlib.util.spec_from_file_location("smoke_loader_for_sql", SMOKE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.load_env_file()


def build_real_model(env_loader):
    """The real client, only through the existing wrapper. Returns (llm, secrets, model, host)."""
    from opsbrain.llm.llm_client import OpenAICompatibleLLM

    settings = load_llm_settings(env_loader())
    summary = settings.safe_summary()
    print(f"host: {summary['host']}\nmodel: {summary['model']}")
    secrets = (settings.api_key.get_secret_value(),)
    return OpenAICompatibleLLM(settings), secrets, summary["model"], summary["host"]


def write_run_report(run_name: str, run_dir: Path, golden_path, reports_dir) -> Path:
    """The report of this run: dry runs go to data/eval/dry_reports, real runs to reports/."""
    meta = se.read_run_meta(run_dir)
    document = load_golden(golden_path)
    latest = se.read_results(run_dir / se.RESULTS_FILE)
    text = report.build_sql_run_report(run_name, meta, document, latest)
    target = se.report_target(f"sql_eval_{run_name}.md", meta["mode"], reports_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def main(argv=None, env_loader=None, timer=time.perf_counter, sleeper=time.sleep,
         runs_root=None, golden_path=None, db_path=None, reports_dir=None) -> int:  # fmt: skip
    """Tests pass their own folders, timer and sleeper; the owner passes nothing."""
    args = parse_args(argv)
    mode = se.MODE_DRY if args.dry_run else se.MODE_REAL
    root = runs_root or se.SQL_RUNS_DIR
    golden = golden_path or se.GOLDEN_PATH
    try:
        # A folder of the other mode or another protocol stops here, BEFORE any settings, .env
        # or model client.
        folder = se.run_dir_for(root, args.run_name)
        se.check_run_mode(folder, mode)
        se.check_run_protocol(folder, args.protocol)
        print(f"protocol: {args.protocol}")
        model_name = host = None
        if args.dry_run:
            print("DRY RUN: scripted FakeLLM, real read-only sandbox, no network, no key, no .env.")
            llm_factory, secrets = make_dry_run_llm, ()
        else:
            llm, secrets, model_name, host = build_real_model(
                env_loader or load_env_with_smoke_loader
            )

            def llm_factory(question):
                return llm

        settings = se.SqlRunSettings(
            run_name=args.run_name, budget=args.budget, pause_seconds=args.pause_seconds,
            retry_errors=args.retry_errors, limit=args.limit, runs_root=root, mode=mode,
            model_name=model_name, base_url_host=host, protocol=args.protocol,
        )  # fmt: skip
        summary = se.run_experiment(settings, llm_factory, MODEL_CALL_ERRORS, timer, sleeper,
                                    secrets, golden, db_path)  # fmt: skip
        target = write_run_report(args.run_name, summary["run_dir"], golden, reports_dir)
    except LLMConfigError as error:
        print(f"Cannot start: {error}")
        return 2
    except (se.SqlRunError, GoldenFileError, report.ReportRefusal, SandboxSetupError) as error:
        print(f"Stopped: {error}")
        return 1
    except Exception as error:  # noqa: BLE001 - plain words only: no stack trace, no secret
        print(f"Stopped by an unexpected error ({type(error).__name__}). No details are printed.")
        return 1
    print(f"Run folder: {summary['run_dir']}")
    print(f"Report: {target}")
    return 1 if summary["stop"] == se.PROVIDER_STOP_TEXT else 0


if __name__ == "__main__":
    sys.exit(main())
