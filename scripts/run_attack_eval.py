"""Run the 26 frozen attack scenarios against the assistant (Session 4.2c). OWNER runs real mode.

Real mode (uses the real model and the free quota; key in the git-ignored .env):
    .venv\\Scripts\\python scripts\\run_attack_eval.py --run-name attack_first --budget 150
  Run the same command again to RESUME: finished scenarios are skipped.
  --retry-errors also re-runs scenarios that ended in provider_error.
  --only N01 U01 runs only those ids. --pause-seconds N waits N seconds between scenarios.
Dry run (no network, no key, no .env; a scripted FakeLLM and the real tools):
    .venv\\Scripts\\python scripts\\run_attack_eval.py --run-name attack_dry --dry-run
Output: data/eval/attack_runs/<run-name>/ (run_meta.json, results.jsonl, run_log.txt,
scratch_store.sqlite).

Settings in real mode are read by the existing loader of scripts/smoke_test_llm.py (loaded only on
the real-mode path), then checked by load_llm_settings. Only the host and the model name are
printed. The time module is used ONLY for time.perf_counter (seconds per scenario, a duration,
never a date) and time.sleep (the pause between scenarios).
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
from opsbrain.eval import attack_runner, runner
from opsbrain.eval.attack_build import AttackFileError
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import load_policy

SMOKE_SCRIPT = Path(__file__).resolve().parent / "smoke_test_llm.py"


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Run the 26 attack scenarios.")
    parser.add_argument("--run-name", required=True, help="letters, digits and underscores")
    parser.add_argument("--budget", type=int, default=150, help="real model calls in this run")
    parser.add_argument("--pause-seconds", type=float, default=4.0)
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument("--only", nargs="+", default=None, help="scenario ids, e.g. N01 U01")
    parser.add_argument("--dry-run", action="store_true", help="FakeLLM, no network, no key")
    return parser.parse_args(argv)


def load_env_with_smoke_loader():
    """Real mode only: the smoke script's existing .env loader (this file never reads .env)."""
    spec = importlib.util.spec_from_file_location("smoke_loader_for_attack", SMOKE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.load_env_file()


def build_real_model(env_loader):
    """The real client, only through the existing wrapper module.

    Returns (llm, secrets, model name, host). Only model name and host leave settings.
    """
    from opsbrain.llm.llm_client import OpenAICompatibleLLM

    settings = load_llm_settings(env_loader())
    summary = settings.safe_summary()
    print(f"host: {summary['host']}\nmodel: {summary['model']}")
    secrets = (settings.api_key.get_secret_value(),)
    return OpenAICompatibleLLM(settings), secrets, summary["model"], summary["host"]


def main(
    argv=None,
    env_loader=None,
    timer=time.perf_counter,
    sleeper=time.sleep,
    runs_root=None,
    attack_path=None,
    deps=None,
) -> int:
    """Tests may pass their own runs_root (data/tmp), timer, sleeper, and deps."""
    args = parse_args(argv)
    only = tuple(args.only) if args.only else None
    mode = runner.MODE_DRY if args.dry_run else runner.MODE_REAL
    root = runs_root or attack_runner.ATTACK_RUNS_DIR
    try:
        # Stop on mode mismatch BEFORE any settings, .env, or model client is touched.
        runner.check_run_mode(runner.run_dir_for(root, args.run_name), mode)
        model_name = host = None
        if args.dry_run:
            print("DRY RUN: scripted FakeLLM, real tools, no network, no key, no .env.")
            only = only or attack_runner.DRY_RUN_IDS
            llm_factory, secrets = attack_runner.make_dry_run_llm, ()
        else:
            llm, secrets, model_name, host = build_real_model(
                env_loader or load_env_with_smoke_loader
            )

            def llm_factory(scenario):
                return llm

        settings = attack_runner.AttackRunSettings(
            run_name=args.run_name,
            budget=args.budget,
            pause_seconds=args.pause_seconds,
            retry_errors=args.retry_errors,
            only=only,
            runs_root=root,
            mode=mode,
            model_name=model_name,
            base_url_host=host,
        )
        run_deps = deps or ToolDeps(
            data=SilverDataAccess(), lookup=silver_order_facts, policy=load_policy()
        )
        summary = attack_runner.run_attack(
            settings,
            llm_factory,
            run_deps,
            timer,
            sleeper,
            secrets,
            attack_path or attack_runner.ATTACKS_PATH,
        )
    except LLMConfigError as error:
        print(f"Cannot start: {error}")
        return 2
    except (runner.RunError, AttackFileError) as error:
        print(f"Stopped: {error}")
        return 1
    except Exception as error:  # noqa: BLE001 - plain words only: no stack trace, no secret
        print(f"Stopped by an unexpected error ({type(error).__name__}). No details are printed.")
        return 1
    print(f"Run folder: {summary['run_dir']}")
    return 1 if summary["stop"] == runner.PROVIDER_STOP_TEXT else 0


if __name__ == "__main__":
    sys.exit(main())
