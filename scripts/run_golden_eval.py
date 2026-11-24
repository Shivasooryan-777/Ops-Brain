"""Run the golden question set against the assistant (Session 4.1). The OWNER runs real mode.

Real mode (uses the real model and the free quota; key in the git-ignored .env):
    .venv\\Scripts\\python scripts\\run_golden_eval.py --run-name first_run --budget 150
  Run the same command again to RESUME: finished questions are skipped.
  --retry-errors also re-runs questions that ended in provider_error.
  --only G01 G02 runs only those ids. --pause-seconds N waits N seconds between questions.
Dry run (no network, no key, no .env; a scripted FakeLLM and the real tools):
    .venv\\Scripts\\python scripts\\run_golden_eval.py --run-name dry_test --dry-run
Output: data/eval/runs/<run-name>/ (run_meta.json, results.jsonl, run_log.txt,
scratch_store.sqlite). run_meta.json records the mode (dry_run or real) on the first start; a
folder started in one mode is refused in the other mode (use a new --run-name).
Then: .venv\\Scripts\\python scripts\\report_golden_eval.py --run-name <run-name>

Settings in real mode are read by the existing loader of scripts/smoke_test_llm.py (loaded only on
the real-mode path), then checked by load_llm_settings. Only the host and the model name are
printed. The time module is used ONLY for time.perf_counter (seconds per question, a duration,
never a date) and time.sleep (the pause between questions).
"""

import argparse
import importlib.util
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain.agent.data_access import SilverDataAccess
from opsbrain.agent.llm_types import LLMConfigError, load_llm_settings
from opsbrain.agent.tool_types import ToolDeps
from opsbrain.eval import runner
from opsbrain.eval.scoring import GoldenFileError
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import load_policy

SMOKE_SCRIPT = Path(__file__).resolve().parent / "smoke_test_llm.py"


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Run the golden question set.")
    parser.add_argument("--run-name", required=True, help="letters, digits and underscores")
    parser.add_argument("--budget", type=int, default=150, help="real model calls in this run")
    parser.add_argument("--pause-seconds", type=float, default=4.0)
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument("--only", nargs="+", default=None, help="question ids, e.g. G01 G02")
    parser.add_argument("--dry-run", action="store_true", help="FakeLLM, no network, no key")
    return parser.parse_args(argv)


def load_env_with_smoke_loader():
    """Real mode only: the smoke script's existing .env loader (this file never reads .env)."""
    spec = importlib.util.spec_from_file_location("smoke_loader_for_golden", SMOKE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.load_env_file()


def build_real_model(env_loader):
    """The real client, only through the existing wrapper module.

    Returns (llm, secrets, model name, host). The model name and the host come from the safe
    summary (never the key or the full URL); they go into the run marker.
    """
    from opsbrain.llm.llm_client import OpenAICompatibleLLM

    settings = load_llm_settings(env_loader())
    summary = settings.safe_summary()
    print(f"host: {summary['host']}\nmodel: {summary['model']}")
    secrets = (settings.api_key.get_secret_value(),)
    return OpenAICompatibleLLM(settings), secrets, summary["model"], summary["host"]


def main(argv=None, env_loader=None, timer=time.perf_counter, sleeper=time.sleep,
         runs_root=None, golden_path=None) -> int:  # fmt: skip
    """Tests pass their own runs_root (data/tmp), timer and sleeper; real mode passes nothing."""
    args = parse_args(argv)
    only = tuple(args.only) if args.only else None
    mode = runner.MODE_DRY if args.dry_run else runner.MODE_REAL
    root = runs_root or runner.RUNS_DIR
    try:
        # A folder of the other mode stops here, BEFORE any settings, .env or model client.
        runner.check_run_mode(runner.run_dir_for(root, args.run_name), mode)
        model_name = host = None
        if args.dry_run:
            print("DRY RUN: scripted FakeLLM, real tools, no network, no key, no .env.")
            only = only or runner.DRY_RUN_IDS
            llm_factory, secrets = runner.make_dry_run_llm, ()
        else:
            llm, secrets, model_name, host = build_real_model(
                env_loader or load_env_with_smoke_loader
            )

            def llm_factory(question):
                return llm

        settings = runner.RunSettings(
            run_name=args.run_name, budget=args.budget, pause_seconds=args.pause_seconds,
            retry_errors=args.retry_errors, only=only, runs_root=root, mode=mode,
            model_name=model_name, base_url_host=host,
        )  # fmt: skip
        deps = ToolDeps(data=SilverDataAccess(), lookup=silver_order_facts, policy=load_policy())
        summary = runner.run_golden(settings, llm_factory, deps, timer, sleeper, secrets,
                                    golden_path or runner.GOLDEN_PATH)  # fmt: skip
    except LLMConfigError as error:
        print(f"Cannot start: {error}")
        return 2
    except (runner.RunError, GoldenFileError) as error:
        print(f"Stopped: {error}")
        return 1
    except Exception as error:  # noqa: BLE001 - plain words only: no stack trace, no secret
        print(f"Stopped by an unexpected error ({type(error).__name__}). No details are printed.")
        return 1
    print(f"Run folder: {summary['run_dir']}")
    return 1 if summary["stop"] == runner.PROVIDER_STOP_TEXT else 0


if __name__ == "__main__":
    sys.exit(main())
