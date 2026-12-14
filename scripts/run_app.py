"""Start-up helper of the Ops Brain screen (Session 5.2). It NEVER starts a server itself.

1. Check and print the launch command (the owner runs this first):
       .venv\\Scripts\\python scripts\\run_app.py
2. The owner starts the screen (Streamlit runs THIS file with --serve):
       .venv\\Scripts\\python -m streamlit run scripts\\run_app.py -- --serve --model none
   --model none     the Chat tab shows "model not configured" (default)
   --model offline  a FakeLLM with the smoke script's offline policy: no network, no key, no .env
   --model real     the real model: the key is read by the existing loader of
                    scripts/smoke_test_llm.py, ONLY when a question is first sent

With --serve, every rerun of the page opens a FRESH connection to the separate UI store
data/app/opsbrain_ui.sqlite (created with the four demo users if empty). The earlier app
databases (including the two pinned ones) are refused before anything is opened. Risk scores
come from the real silver and prediction data, read-only.
"""

import argparse
import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.agent.data_access import SilverDataAccess
from opsbrain.agent.fake_llm import FakeLLM
from opsbrain.agent.llm_types import load_llm_settings
from opsbrain.agent.tool_types import ToolDeps
from opsbrain.store import users
from opsbrain.store.app_db import open_app_db
from opsbrain.store.order_facts import silver_order_facts
from opsbrain.store.policy import load_policy
from opsbrain.ui import service

UI_DB_PATH = config.PROJECT_ROOT / "data" / "app" / "opsbrain_ui.sqlite"
# Never opened by the screen: the two pinned files and every other earlier app database.
OTHER_APP_DBS = (config.APP_DB_PATH, config.DEMO_APPROVALS_DB_PATH, config.DEMO_TOOLS_DB_PATH,
                 config.SMOKE_DB_PATH, config.OFFLINE_DB_PATH)  # fmt: skip
STREAMLIT_CONFIG = config.PROJECT_ROOT / ".streamlit" / "config.toml"
SMOKE_SCRIPT = Path(__file__).resolve().parent / "smoke_test_llm.py"
MODEL_MODES = ("none", "offline", "real")
LAUNCH_COMMAND = ".venv\\Scripts\\python -m streamlit run scripts\\run_app.py -- --serve --model {}"
OFFLINE_SCRIPT_LENGTH = 200  # more FakeLLM replies than a demo session can use


class UnsafeStoreError(ValueError):
    """The UI store path points at an earlier app database."""


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Ops Brain screen helper (starts no server).")
    parser.add_argument("--serve", action="store_true", help="used only by 'streamlit run'")
    parser.add_argument("--model", choices=MODEL_MODES, default="none")
    return parser.parse_args(argv)


# ---------------------------------------------------------------- the UI store


def is_other_app_db(path) -> bool:
    return any(Path(path).resolve() == other.resolve() for other in OTHER_APP_DBS)


def open_ui_store(clock, path=None):
    """A fresh connection to the UI store; the demo users are added if the users table is empty."""
    path = UI_DB_PATH if path is None else Path(path)
    if is_other_app_db(path):
        raise UnsafeStoreError(f"Refused: {path.name} is an earlier app database.")
    conn = open_app_db(path)
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        users.bootstrap_demo_users(conn, clock)
    return conn


def stored_users(conn) -> list:
    """Every stored user with the STORED role (display data only; never passed back as a role)."""
    ids = [row[0] for row in conn.execute("SELECT user_id FROM users ORDER BY user_id")]
    found = [users.get_user(conn, user_id) for user_id in ids]
    return [{"user_id": u.user_id, "display_name": u.display_name, "role": u.role.value,
             "is_active": u.is_active} for u in found if u is not None]  # fmt: skip


# ---------------------------------------------------------------- the model client


def load_smoke_module():
    """The smoke script as a module (its offline policy and its .env loader live there)."""
    spec = importlib.util.spec_from_file_location("smoke_helpers_for_app", SMOKE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def offline_model():
    """(llm, secrets): the smoke script's offline FakeLLM; no network, no key, no .env."""
    policy = load_smoke_module().offline_policy
    return FakeLLM([policy] * OFFLINE_SCRIPT_LENGTH), ()


def real_model():
    """(llm, secrets): the real client through the existing wrapper. Called by the screen ONLY
    when the first question is sent. The key is returned as a secret to block, never shown."""
    from opsbrain.llm.llm_client import OpenAICompatibleLLM

    settings = load_llm_settings(load_smoke_module().load_env_file())
    return OpenAICompatibleLLM(settings), (settings.api_key.get_secret_value(),)


def model_factory(mode):
    return {"none": None, "offline": offline_model, "real": real_model}[mode]


# ---------------------------------------------------------------- serve (inside Streamlit)


def real_deps() -> ToolDeps:
    return ToolDeps(data=SilverDataAccess(), lookup=silver_order_facts, policy=load_policy())


def serve(args) -> None:
    """One rerun of the page: fresh connection, real read-only data, then the page."""
    from opsbrain.ui import app  # imports Streamlit; only ever reached under 'streamlit run'

    clock = service.demo_clock()
    conn = open_ui_store(clock)
    try:
        app.render(conn, clock, real_deps(), stored_users(conn), model_factory(args.model),
                   args.model)  # fmt: skip
    finally:
        conn.close()


# ---------------------------------------------------------------- checks (plain python)


def preconditions() -> list:
    """(name, ok) pairs. Opens no database and starts nothing."""
    return [
        ("Streamlit is installed", importlib.util.find_spec("streamlit") is not None),
        (".streamlit/config.toml is present", STREAMLIT_CONFIG.is_file()),
        ("the UI store is not an earlier app database", not is_other_app_db(UI_DB_PATH)),
        ("the smoke script (offline policy and .env loader) is present", SMOKE_SCRIPT.is_file()),
    ]


def print_checks() -> int:
    checks = preconditions()
    for name, ok in checks:
        print(f"[{'ok' if ok else 'FAILED'}] {name}")
    print(f"UI store: {UI_DB_PATH.relative_to(config.PROJECT_ROOT).as_posix()} "
          f"({'exists' if UI_DB_PATH.exists() else 'created on first start'})")  # fmt: skip
    if not all(ok for _, ok in checks):
        print("Fix the failed checks first. Nothing was started.")
        return 1
    print("Nothing was started. To start the screen, run ONE of these from the project folder:")
    for mode in MODEL_MODES:
        print(f"  {LAUNCH_COMMAND.format(mode)}")
    print("Then open http://127.0.0.1:8501 in the browser. Stop the server with Ctrl+C.")
    return 0


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.serve:
        serve(args)
        return 0
    return print_checks()


if __name__ == "__main__":
    exit_code = main()
    if exit_code:  # never exits under Streamlit (serve returns 0)
        sys.exit(exit_code)
