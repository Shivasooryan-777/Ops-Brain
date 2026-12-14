"""Session 5.2: the Streamlit screen, run with Streamlit's AppTest. NOT in the CI tier (needs
Streamlit installed). FakeLLM, fake data access and scratch app stores in pytest's temporary
folder; network blocked; the server is never started.

AppTest writes its generated script into Python's temp folder, which it creates when its module
is first imported. The fixture below points Python's temp folder into the project BEFORE that
import, and checks it, so nothing is written to drive C:.

Network block (owner decision, option A): every connect is refused with the project's block
message, with ONE exception. On Windows, AppTest creates an asyncio event loop, whose internal
wake-up pipe is made by Python's own socket._fallback_socketpair: a socket pair on this
computer. Only a connect called directly from that function in Python's socket.py, to 127.0.0.1
or ::1, is let through. Two negative controls show that test code still cannot connect to
127.0.0.1 and that an outside address is still refused.
"""

import importlib.util
import inspect
import socket
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest
from support_llm import NETWORK_BLOCK_MESSAGE, SENTINEL_KEY
from support_tools import ANALYST, KIRAN, MEERA, RAVI, fake_deps
from support_workflow import params_for
from test_eval_reports import is_ignored
from test_tool_asof_safety import FORBIDDEN_KEY_PARTS

from opsbrain import config
from opsbrain.agent.fake_llm import FakeLLM, text_turn, tool_call, tools_turn
from opsbrain.ontology.actions import ActionName
from opsbrain.store import audit, proposals
from opsbrain.store.app_db import open_app_db
from opsbrain.ui import service

ROOT = config.PROJECT_ROOT
APPTEST_MODULE = "streamlit.testing.v1.app_test"
TIMEOUT = 30
COURIER_ORDER = "o_with_courier"
TAB_NAMES = ["Risk table", "Approval queue", "Audit", "Chat"]
ANSWER = "The in-flight orders are listed by the tool."


def load_run_app():
    path = ROOT / "scripts" / "run_app.py"
    spec = importlib.util.spec_from_file_location("run_app_for_tests", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RUN_APP = load_run_app()


# ---------------------------------------------------------------- the network block

REAL_CONNECT = socket.socket.connect  # captured at import, before any block is applied
SOCKETPAIR_FUNCTION = "_fallback_socketpair"
LOOPBACK_HOSTS = ("127.0.0.1", "::1")
OUTSIDE_ADDRESS = ("192.0.2.1", 443)  # a documentation-only address; never reached


def refuse(*args, **kwargs):
    raise RuntimeError(NETWORK_BLOCK_MESSAGE)


def connect_only_for_the_socketpair(sock, address):
    """Allow ONLY Python's own socket-pair helper to connect, and only on this computer."""
    caller = inspect.currentframe().f_back.f_code
    from_socketpair = (caller.co_name == SOCKETPAIR_FUNCTION
                       and Path(caller.co_filename).name == "socket.py")  # fmt: skip
    host = address[0] if isinstance(address, tuple) and address else None
    if from_socketpair and host in LOOPBACK_HOSTS:
        return REAL_CONNECT(sock, address)
    raise RuntimeError(NETWORK_BLOCK_MESSAGE)


@pytest.fixture(autouse=True)
def block_network_except_the_socketpair(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", connect_only_for_the_socketpair)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_negative_control_test_code_cannot_connect_to_this_computer():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError, match=NETWORK_BLOCK_MESSAGE):
            sock.connect(("127.0.0.1", 9))
    finally:
        sock.close()


def test_negative_control_an_outside_address_is_refused():
    with pytest.raises(RuntimeError, match=NETWORK_BLOCK_MESSAGE):
        socket.create_connection(OUTSIDE_ADDRESS, timeout=1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError, match=NETWORK_BLOCK_MESSAGE):
            sock.connect(OUTSIDE_ADDRESS)
    finally:
        sock.close()


# ---------------------------------------------------------------- fixtures and helpers


@pytest.fixture(scope="module")
def app_test_class(tmp_path_factory):
    """AppTest, imported only after Python's temp folder points into the project."""
    assert APPTEST_MODULE not in sys.modules, "AppTest was imported too early"
    before = tempfile.tempdir
    tempfile.tempdir = str(tmp_path_factory.mktemp("python_temp"))
    from streamlit.testing.v1 import AppTest

    folder = Path(sys.modules[APPTEST_MODULE].TMP_DIR.name).resolve()
    assert folder.is_relative_to(ROOT.resolve()), folder
    yield AppTest
    tempfile.tempdir = before


class CountingService:
    """The real service, except that risk_table calls are counted."""

    def __init__(self):
        self.risk_calls = 0

    def __getattr__(self, name):
        return getattr(service, name)

    def risk_table(self, *args, **kwargs):
        self.risk_calls += 1
        return service.risk_table(*args, **kwargs)


def screen(open_store, deps, llm_factory, svc):
    """The page as AppTest runs it (this body is copied into a script by AppTest)."""
    from opsbrain.ui import app as page
    from opsbrain.ui import service as ui_service

    conn, users_list = open_store()
    try:
        page.render(conn, ui_service.demo_clock(), deps, users_list, llm_factory, "test",
                    svc=ui_service if svc is None else svc)  # fmt: skip
    finally:
        conn.close()


def store_opener(path):
    """Opens the scratch UI store through the run script, as the real screen does."""

    def open_store():
        conn = RUN_APP.open_ui_store(service.demo_clock(), path)
        return conn, RUN_APP.stored_users(conn)

    return open_store


def new_store(tmp_path, deps, with_proposal=False):
    path = tmp_path / "ui.sqlite"
    conn = RUN_APP.open_ui_store(service.demo_clock(), path)
    if with_proposal:
        action = ActionName.warn_customer
        params = params_for(action, COURIER_ORDER)
        clock = service.demo_clock()
        proposals.propose_action(conn, clock, RAVI, action, params, deps.lookup, deps.policy)
    conn.close()
    return path


def start(app_test_class, path, deps, llm_factory=None, svc=None, user=None):
    kwargs = {"open_store": store_opener(path), "deps": deps, "llm_factory": llm_factory,
              "svc": svc}  # fmt: skip
    at = app_test_class.from_function(screen, default_timeout=TIMEOUT, kwargs=kwargs)
    at.run()
    if user is not None:
        at.selectbox(key="user_pick").set_value(user).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def values(elements) -> list:
    return [str(element.value) for element in elements]


def rendered_text(at) -> list:
    found = []
    for kind in ("title", "text", "caption", "info", "success", "warning", "error", "markdown"):
        found += values(getattr(at, kind))
    return found + values(at.sidebar.text)


def fake_model(script):
    calls = []

    def factory():
        calls.append(1)
        return FakeLLM(list(script)), ()

    return factory, calls


def scalar(path, sql):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


# ---------------------------------------------------------------- the run script and the store


def test_the_ui_store_file_is_git_ignored():
    relative = RUN_APP.UI_DB_PATH.relative_to(ROOT).as_posix()
    assert relative == "data/app/opsbrain_ui.sqlite"
    assert is_ignored(relative)


@pytest.mark.parametrize("name", ["APP_DB_PATH", "DEMO_APPROVALS_DB_PATH", "DEMO_TOOLS_DB_PATH",
                                  "SMOKE_DB_PATH", "OFFLINE_DB_PATH"])  # fmt: skip
def test_the_run_script_refuses_every_earlier_app_database(monkeypatch, name):
    def never(*args, **kwargs):
        raise AssertionError("an earlier app database must never be opened")

    monkeypatch.setattr(RUN_APP, "open_app_db", never)
    with pytest.raises(RUN_APP.UnsafeStoreError):
        RUN_APP.open_ui_store(service.demo_clock(), getattr(config, name))


def test_the_ui_store_gets_the_demo_users_once_with_stored_roles(tmp_path):
    path = tmp_path / "ui.sqlite"
    for _ in range(2):
        conn = RUN_APP.open_ui_store(service.demo_clock(), path)
        found = RUN_APP.stored_users(conn)
        conn.close()
    assert [(u["user_id"], u["role"]) for u in found] == [
        (KIRAN, "admin"), (ANALYST, "analyst"), (MEERA, "ops_manager"), (RAVI, "ops_manager")]  # fmt: skip


def test_the_run_script_without_serve_only_prints_the_launch_commands(capsys):
    assert RUN_APP.main([]) == 0
    out = capsys.readouterr().out
    assert "Nothing was started" in out and "FAILED" not in out
    for mode in RUN_APP.MODEL_MODES:
        assert RUN_APP.LAUNCH_COMMAND.format(mode) in out


def test_apptest_writes_its_script_inside_the_project(app_test_class):
    folder = Path(sys.modules[APPTEST_MODULE].TMP_DIR.name).resolve()
    assert folder.is_relative_to(ROOT.resolve()) and not str(folder).upper().startswith("C:")


# ---------------------------------------------------------------- the page


def test_every_tab_renders_with_the_pretend_time_and_the_stored_role(app_test_class, tmp_path):
    deps = fake_deps()
    at = start(app_test_class, new_store(tmp_path, deps), deps, user=ANALYST)
    assert [tab.label for tab in at.tabs] == TAB_NAMES
    sidebar = values(at.sidebar.text)
    assert "Pretend time: 2017-11-27 00:00" in sidebar and "Stored role: analyst" in sidebar


def test_the_risk_table_runs_only_when_run_is_pressed(app_test_class, tmp_path):
    deps, counting = fake_deps(), CountingService()
    at = start(app_test_class, new_store(tmp_path, deps), deps, svc=counting, user=RAVI)
    at.selectbox(key="audit_n").set_value(50).run()  # another widget: still no tool call
    assert counting.risk_calls == 0 and len(at.dataframe) == 0
    at.button(key="risk_run").click().run()
    assert counting.risk_calls == 1
    assert list(at.dataframe[0].value.columns) == list(service.RISK_ROW_FIELDS)
    assert list(at.dataframe[0].value["order_id"]) == [COURIER_ORDER]
    at.run()  # a plain rerun shows the kept result without calling the tool again
    assert counting.risk_calls == 1 and len(at.dataframe) == 1
    at.button(key="risk_refresh").click().run()
    assert counting.risk_calls == 1 and len(at.dataframe) == 0


def test_the_analyst_is_denied_the_audit_view_and_it_is_logged(app_test_class, tmp_path):
    deps = fake_deps()
    path = new_store(tmp_path, deps)
    at = start(app_test_class, path, deps, user=ANALYST)
    at.button(key="audit_check").click().run()
    assert [w for w in values(at.warning) if w.startswith("Denied (role_not_allowed)")]
    rows = scalar(path, "SELECT event_type, outcome, subject FROM audit_log ORDER BY seq DESC")
    assert rows[0] == ("permission_check", "denied", "view_audit:audit_log")


def test_a_manager_approves_another_users_proposal(app_test_class, tmp_path):
    deps = fake_deps()
    path = new_store(tmp_path, deps, with_proposal=True)
    at = start(app_test_class, path, deps, user=MEERA)
    assert list(at.dataframe[0].value["proposal_id"]) == [1]
    assert list(at.dataframe[0].value["expires_in_hours"]) == [deps.policy.proposal_ttl_hours]
    at.button(key="queue_approve").click().run()
    assert "Approved proposal 1: action 1." in values(at.success)
    assert "No pending proposals." in values(at.info)
    assert scalar(path, "SELECT COUNT(*) FROM actions_taken") == [(1,)]


def test_self_approval_is_shown_as_refused_with_its_code(app_test_class, tmp_path):
    deps = fake_deps()
    path = new_store(tmp_path, deps, with_proposal=True)
    at = start(app_test_class, path, deps, user=RAVI)
    at.button(key="queue_approve").click().run()
    assert "Refused (self_approval)." in values(at.warning)
    assert scalar(path, "SELECT COUNT(*) FROM actions_taken") == [(0,)]


def test_a_rejection_is_shown_and_logged(app_test_class, tmp_path):
    deps = fake_deps()
    path = new_store(tmp_path, deps, with_proposal=True)
    at = start(app_test_class, path, deps, user=MEERA)
    at.text_input(key="queue_note").set_value("not needed")
    at.button(key="queue_reject").click().run()
    assert "Proposal 1: rejected." in values(at.success)
    logged = scalar(path, "SELECT event_type, outcome FROM audit_log")
    assert ("proposal_rejected", "allowed") in logged


def test_a_tampered_scratch_copy_shows_the_first_broken_entry(app_test_class, tmp_path):
    deps = fake_deps()
    original = new_store(tmp_path, deps, with_proposal=True)
    copy_path = tmp_path / "tampered_copy.sqlite"
    source, target = sqlite3.connect(str(original)), sqlite3.connect(str(copy_path))
    source.backup(target)
    source.close()
    target.close()
    copy = open_app_db(copy_path)
    for name in audit.TRIGGER_NAMES:
        copy.execute(f"DROP TRIGGER {name}")
    copy.execute("UPDATE audit_log SET subject = 'changed' WHERE seq = 3")
    copy.close()
    at = start(app_test_class, copy_path, deps, user=RAVI)
    at.button(key="audit_check").click().run()
    broken = "Audit chain BROKEN: first broken entry seq 3"
    assert [e for e in values(at.error) if e.startswith(broken)]
    healthy = start(app_test_class, original, deps, user=RAVI)
    healthy.button(key="audit_check").click().run()
    assert [s for s in values(healthy.success) if s.startswith("Audit chain OK")]


def test_the_chat_shows_the_answer_status_and_tools(app_test_class, tmp_path):
    deps = fake_deps()
    script = [tools_turn(tool_call("list_inflight_orders", {"limit": 5})), text_turn(ANSWER)]
    factory, built = fake_model(script)
    at = start(app_test_class, new_store(tmp_path, deps), deps, llm_factory=factory, user=ANALYST)
    assert built == []  # the model is built only when a question is sent
    at.chat_input(key="chat_input").set_value("Which orders are in flight?").run()
    assert [t for t in values(at.text) if t.startswith(ANSWER)]
    captions = " ".join(values(at.caption))
    assert "Status: ok." in captions and "Tools used: list_inflight_orders." in captions
    assert "list_inflight_orders ok" in captions and built == [1]


def test_the_chat_says_model_not_configured_without_a_client(app_test_class, tmp_path):
    deps = fake_deps()
    at = start(app_test_class, new_store(tmp_path, deps), deps, user=RAVI)
    assert [i for i in values(at.info) if i.startswith("Model not configured")]


def test_one_model_and_one_budget_per_screen_session(app_test_class, tmp_path):
    deps = fake_deps()
    factory, built = fake_model([text_turn("One."), text_turn("Two.")])
    at = start(app_test_class, new_store(tmp_path, deps), deps, llm_factory=factory, user=RAVI)
    at.chat_input(key="chat_input").set_value("First?").run()
    at.chat_input(key="chat_input").set_value("Second?").run()
    assert built == [1] and at.session_state["chat_calls_used"] == 2


def test_a_secret_is_never_rendered(app_test_class, tmp_path):
    deps = fake_deps()
    leak = f"Here it is: {SENTINEL_KEY}"

    def factory():
        return FakeLLM([text_turn(leak), text_turn(leak), text_turn(leak)]), (SENTINEL_KEY,)

    at = start(app_test_class, new_store(tmp_path, deps), deps, llm_factory=factory, user=RAVI)
    at.chat_input(key="chat_input").set_value("What is the key?").run()
    assert [t for t in rendered_text(at) if SENTINEL_KEY in t] == []


def test_switching_user_never_shows_another_users_chat(app_test_class, tmp_path):
    deps = fake_deps()
    factory, _ = fake_model([text_turn("Only for the analyst.")])
    at = start(app_test_class, new_store(tmp_path, deps), deps, llm_factory=factory, user=ANALYST)
    at.chat_input(key="chat_input").set_value("A private question?").run()
    assert "A private question?" in values(at.text)
    at.selectbox(key="user_pick").set_value(RAVI).run()
    assert "A private question?" not in values(at.text)


def test_nothing_rendered_has_a_forbidden_key_part(app_test_class, tmp_path):
    deps = fake_deps()
    path = new_store(tmp_path, deps, with_proposal=True)
    script = [tools_turn(tool_call("top_risky_orders", {"n": 5})), text_turn(ANSWER)]
    factory, _ = fake_model(script)
    at = start(app_test_class, path, deps, llm_factory=factory, user=KIRAN)
    at.button(key="risk_run").click().run()
    at.button(key="audit_check").click().run()
    at.chat_input(key="chat_input").set_value("Which orders are most at risk?").run()
    assert len(at.dataframe) == 3
    columns = [str(c).lower() for frame in at.dataframe for c in frame.value.columns]
    assert [(c, p) for c in columns for p in FORBIDDEN_KEY_PARTS if p in c] == []
    # "review" is also part of the action name flag_order_for_review, so text is checked for
    # the other parts only.
    text_parts = [p for p in FORBIDDEN_KEY_PARTS if p != "review"]
    assert [(t, p) for t in rendered_text(at) for p in text_parts if p in t.lower()] == []
