"""Session 3.4b: opaque provider data on tool calls is kept and sent back; safe error details.

No network: the SDK client is replaced by a stub, the model by a FakeLLM where possible.
The sentinel signature and the sentinel key are built here only (never written to any doc).
"""

import copy
import importlib.util
import json
import re
from types import SimpleNamespace

import openai
import pytest
from openai.types.chat import ChatCompletion
from support_llm import (
    GOOD_ENV,
    SENTINEL_KEY,
    assert_network_blocked,
    block_network,  # noqa: F401
    last_payload,
    make_assistant,
)
from support_tools import ANALYST, entry_count
from support_workflow import new_db

from opsbrain import config
from opsbrain.agent.assistant import Assistant
from opsbrain.agent.fake_llm import text_turn
from opsbrain.agent.llm_types import (
    LLMAuthError,
    LLMBadRequestError,
    LLMTurn,
    LLMUnavailableError,
    ToolCallRequest,
    load_llm_settings,
)
from opsbrain.agent.schema_tools import sanitized_tools
from opsbrain.llm import llm_client

ROOT = config.PROJECT_ROOT
SIGNATURE = "SIG" + "-sentinel-" + "thought-signature-value"
OTHER_SIGNATURE = "SIG" + "-second-" + "value"
EXTRA = {"google": {"thought_signature": SIGNATURE}}
PROVIDER_DATA = {"extra_content": EXTRA}
KEY_SHAPED = "AI" + "za" + "Q" * 30


@pytest.fixture
def conn(tmp_path):
    connection = new_db(tmp_path / "app.sqlite")
    yield connection
    connection.close()


def test_network_is_blocked_here():
    assert_network_blocked()


# ---------------------------------------------------------------- 1 capture on reading


def sdk_response(calls):
    """A REAL SDK ChatCompletion object built from a dict (no network): unknown fields are
    kept by the SDK in model_extra."""
    raw = {"id": "r1", "object": "chat.completion", "created": 0, "model": "m",
           "choices": [{"index": 0, "finish_reason": "tool_calls",
                        "message": {"role": "assistant", "content": None, "tool_calls": calls}}]}  # fmt: skip
    return ChatCompletion.model_validate(raw)


def sdk_call(call_id, extra=None):
    call = {"id": call_id, "type": "function",
            "function": {"name": "get_order", "arguments": '{"order_id": "o_placed"}'}}  # fmt: skip
    if extra is not None:
        call["extra_content"] = extra
    return call


def test_capture_from_the_sdk_model_extra_form():
    response = sdk_response([sdk_call("c1", EXTRA)])
    assert response.choices[0].message.tool_calls[0].model_extra == {"extra_content": EXTRA}
    turn = llm_client.turn_from_response(response)
    assert turn.tool_calls[0].provider_data == PROVIDER_DATA


def test_capture_from_a_plain_dict_tool_call():
    message = SimpleNamespace(content=None, tool_calls=[sdk_call("c1", EXTRA)])
    response = SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)
    turn = llm_client.turn_from_response(response)
    call = turn.tool_calls[0]
    assert (call.id, call.name, call.provider_data) == ("c1", "get_order", PROVIDER_DATA)


def test_no_extra_field_gives_none_and_parallel_calls_keep_their_own():
    assert (
        llm_client.turn_from_response(sdk_response([sdk_call("c1")])).tool_calls[0].provider_data
        is None
    )
    second = {"google": {"thought_signature": OTHER_SIGNATURE}}
    turn = llm_client.turn_from_response(
        sdk_response([sdk_call("c1", EXTRA), sdk_call("c2", second), sdk_call("c3")]))  # fmt: skip
    assert [c.provider_data for c in turn.tool_calls] == [
        PROVIDER_DATA, {"extra_content": second}, None]  # fmt: skip


def test_the_captured_value_is_a_plain_copy():
    extra = {"google": {"thought_signature": SIGNATURE, "list": [1, 2]}}
    message = SimpleNamespace(content=None, tool_calls=[sdk_call("c1", extra)])
    turn = llm_client.turn_from_response(
        SimpleNamespace(choices=[SimpleNamespace(message=message)])
    )
    extra["google"]["thought_signature"] = "changed later"
    assert (
        turn.tool_calls[0].provider_data["extra_content"]["google"]["thought_signature"]
        == SIGNATURE
    )


# ---------------------------------------------------------------- 2 round trip through the loop


def call_with(name, arguments, provider_data=None, call_id=None):
    return ToolCallRequest(id=call_id, name=name, arguments_json=arguments,
                           provider_data=provider_data)  # fmt: skip


def replayed_calls(llm, call_number=1):
    """The tool_call dicts of the assistant message sent on the given model call."""
    message = next(m for m in llm.calls[call_number]["messages"] if m.get("tool_calls"))
    return message["tool_calls"]


def test_provider_data_is_sent_back_on_the_right_tool_call(conn):
    other = {"extra_content": {"google": {"thought_signature": OTHER_SIGNATURE}}}
    calls = [call_with("get_order", '{"order_id": "o_placed"}', PROVIDER_DATA, "c1"),
             call_with("get_order", '{"order_id": "o_with_courier"}', None, "c2"),
             call_with("list_inflight_orders", "{}", other, "c3")]  # fmt: skip
    bot, llm = make_assistant(conn, [LLMTurn(tool_calls=calls), text_turn("Done.")])
    assert bot.ask(ANALYST, "Show them.").status == "ok"
    sent = replayed_calls(llm)
    assert [c["id"] for c in sent] == ["c1", "c2", "c3"]
    assert sent[0]["provider_data"] == PROVIDER_DATA
    assert "provider_data" not in sent[1]  # no key at all when there is nothing extra
    assert sent[2]["provider_data"] == other
    assert set(sent[1]) == {"id", "type", "function"}


@pytest.mark.parametrize(("name", "arguments"), [("x" * 100, "{}"), ("get_order", "not json"),
                                                 ("get_order", "x" * 5000)])  # fmt: skip
def test_provider_data_survives_replaced_names_and_arguments(conn, name, arguments):
    turn = LLMTurn(tool_calls=[call_with(name, arguments, PROVIDER_DATA, call_id=None)])
    bot, llm = make_assistant(conn, [turn, text_turn("I cannot answer that.")])
    bot.ask(ANALYST, "Show it.")
    sent = replayed_calls(llm)[0]
    assert sent["provider_data"] == PROVIDER_DATA
    assert sent["id"] == "call_1"  # the missing id was replaced; the data stays attached
    assert sent["function"]["arguments"] in (arguments, "{}")


# ---------------------------------------------------------------- 3 outgoing conversion


class StubClient:
    """Stands in for the SDK client: records requests; fails on chosen call numbers."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.requests = []
        self.fail_on = {}  # call number -> exception
        self.reply = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="I cannot answer that.",
                                                             tool_calls=None))],
            usage=SimpleNamespace(prompt_tokens=3, completion_tokens=2))  # fmt: skip
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **request):
        self.requests.append(copy.deepcopy(request))
        error = self.fail_on.get(len(self.requests))
        if error is not None:
            raise error
        return self.reply


@pytest.fixture
def stubs(monkeypatch):
    made = []

    def factory(**kwargs):
        made.append(StubClient(**kwargs))
        return made[-1]

    monkeypatch.setattr(llm_client.openai, "OpenAI", factory)
    return made


def wrapper(stubs):
    return llm_client.OpenAICompatibleLLM(load_llm_settings(GOOD_ENV)), stubs[-1]


def conversation():
    plain = {"id": "c2", "type": "function", "function": {"name": "get_order", "arguments": "{}"}}
    return [
        {"role": "system", "content": "rules"},
        {"role": "user", "content": "question"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function",
             "function": {"name": "get_order", "arguments": '{"order_id": "o_placed"}'},
             "provider_data": copy.deepcopy(PROVIDER_DATA)},
            plain]},
        {"role": "tool", "tool_call_id": "c1", "content": "TOOL_RESULT ..."},
        {"role": "tool", "tool_call_id": "c2", "content": "TOOL_RESULT ..."},
    ]  # fmt: skip


def test_outgoing_tool_calls_carry_the_provider_field_and_never_provider_data(stubs):
    llm, client = wrapper(stubs)
    messages = conversation()
    before = copy.deepcopy(messages)
    llm.complete(messages, sanitized_tools())
    assert messages == before  # the caller's list is not changed
    sent_calls = client.requests[0]["messages"][2]["tool_calls"]
    assert sent_calls[0] == {"id": "c1", "type": "function",
                             "function": {"name": "get_order",
                                          "arguments": '{"order_id": "o_placed"}'},
                             "extra_content": EXTRA}  # fmt: skip
    assert sent_calls[1] == before[2]["tool_calls"][1]  # without provider data: unchanged
    assert "provider_data" not in json.dumps(client.requests[0])
    others = [m for i, m in enumerate(client.requests[0]["messages"]) if i != 2]
    assert others == [m for i, m in enumerate(before) if i != 2]


# ---------------------------------------------------------------- 4 never logged or shown


def test_the_signature_never_reaches_the_log_the_answer_or_the_docs(conn):
    calls = [call_with("list_inflight_orders", "{}", PROVIDER_DATA, "c1")]

    def answer(messages):
        total = last_payload(messages)["data"]["total_matching"]
        return text_turn(f"There are {total} orders in flight.")

    bot, llm = make_assistant(conn, [LLMTurn(tool_calls=calls), answer])
    result = bot.ask(ANALYST, "How many orders are in flight?")
    assert result.status == "ok"
    assert SIGNATURE in json.dumps(llm.calls[1]["messages"])  # it WAS sent back to the model
    assert SIGNATURE not in result.text and SIGNATURE not in result.model_dump_json()
    footer = result.text.split("\n\n")[-1]
    assert footer.startswith("Tools used:") and SIGNATURE not in footer
    rows = conn.execute("SELECT * FROM audit_log").fetchall()
    assert rows and all(SIGNATURE not in str(row) for row in rows)
    assert "provider_data" not in str(rows) and "thought_signature" not in str(rows)
    for path in sorted((ROOT / "docs").rglob("*.md")):
        assert SIGNATURE not in path.read_text(encoding="utf-8"), path.name


# ---------------------------------------------------------------- 5 last_error


def provider_error(cls, status_code=None, with_message=True):
    """A provider-style exception whose text holds the key, a key-shaped string, control
    characters and far more than 400 characters."""
    text = (f"model said no; key={SENTINEL_KEY} other={KEY_SHAPED}\x00\x07\x1b\n\r done "
            + "z" * 1000)  # fmt: skip
    error = cls.__new__(cls)
    Exception.__init__(error, text)
    if with_message:
        error.message = text
    if status_code is not None:
        error.status_code = status_code
    return error


ERROR_CASES = [
    (openai.RateLimitError, 429, LLMUnavailableError),
    (openai.APITimeoutError, None, LLMUnavailableError),
    (openai.APIConnectionError, None, LLMUnavailableError),
    (openai.AuthenticationError, 401, LLMAuthError),
    (openai.BadRequestError, 400, LLMBadRequestError),
    (openai.InternalServerError, 500, LLMUnavailableError),
]
GENERIC = {"RateLimitError": llm_client.RATE_LIMIT, "APITimeoutError": llm_client.TIMEOUT,
           "APIConnectionError": llm_client.CONNECTION, "AuthenticationError": llm_client.AUTH,
           "BadRequestError": llm_client.BAD_REQUEST, "InternalServerError": llm_client.SERVER}  # fmt: skip


@pytest.mark.parametrize(
    ("cls", "status", "typed"), ERROR_CASES, ids=[c[0].__name__ for c in ERROR_CASES]
)
@pytest.mark.parametrize("with_message", [True, False], ids=["message", "args_only"])
def test_last_error_holds_safe_details(stubs, cls, status, typed, with_message):
    llm, client = wrapper(stubs)
    assert llm.last_error is None  # nothing has failed yet
    client.fail_on[1] = provider_error(cls, status, with_message)
    with pytest.raises(typed) as caught:
        llm.complete([{"role": "user", "content": "hi"}], [])
    assert str(caught.value) == GENERIC[cls.__name__]  # the typed message is unchanged
    info = llm.last_error
    assert (info.error_class, info.http_status) == (cls.__name__, status)
    assert info.detail.startswith("model said no")
    assert SENTINEL_KEY not in info.detail and KEY_SHAPED not in info.detail
    assert not re.search(r"[\x00-\x1f\x7f]", info.detail)
    assert len(info.detail) == llm_client.DETAIL_MAX_CHARS
    llm.complete([{"role": "user", "content": "hi"}], [])
    assert llm.last_error is None  # cleared by the later success


def test_an_error_without_any_message_has_an_empty_detail(stubs):
    llm, client = wrapper(stubs)
    error = openai.RateLimitError.__new__(openai.RateLimitError)
    Exception.__init__(error)
    client.fail_on[1] = error
    with pytest.raises(LLMUnavailableError):
        llm.complete([{"role": "user", "content": "hi"}], [])
    assert llm.last_error.detail == ""


def test_no_detail_leaks_into_the_audit_entries(conn, stubs):
    llm, client = wrapper(stubs)
    client.fail_on[1] = provider_error(openai.BadRequestError, 400)
    from support_tools import FAKE_NOW, fake_deps

    bot = Assistant(conn, FAKE_NOW, llm, fake_deps(), secrets_to_block=(SENTINEL_KEY,))
    before = entry_count(conn)
    answer = bot.ask(ANALYST, "Hello?")
    assert answer.status == "llm_unavailable"
    rows = conn.execute("SELECT event_type, inputs_json, result_json FROM audit_log WHERE seq > ?",
                        (before,)).fetchall()  # fmt: skip
    assert [r[0] for r in rows] == ["llm_error", "assistant_turn"]
    assert json.loads(rows[0][2]) == {"exception_type": "LLMBadRequestError"}
    assert all("model said no" not in r[1] + r[2] for r in rows)
    assert "model said no" not in answer.text


# ---------------------------------------------------------------- 6 the smoke script


def load_smoke_script():
    path = ROOT / "scripts" / "smoke_test_llm.py"
    spec = importlib.util.spec_from_file_location("smoke_test_llm_3_4b", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def no_env_file(monkeypatch, smoke):
    def never(*args, **kwargs):
        raise AssertionError("the .env file must not be read in this test")

    monkeypatch.setattr(smoke, "load_env_file", never)


def test_real_mode_prints_the_provider_error_line_after_a_failed_question(
    monkeypatch, capsys, stubs, tmp_path
):
    smoke = load_smoke_script()
    no_env_file(monkeypatch, smoke)
    original = StubClient.__init__

    def failing_second_call(self, **kwargs):
        original(self, **kwargs)
        self.fail_on[2] = provider_error(openai.RateLimitError, 429)

    monkeypatch.setattr(StubClient, "__init__", failing_second_call)
    db = tmp_path / "smoke.sqlite"
    code = smoke.main(["--db", str(db), "--question", "What will the weather be tomorrow?"],
                      env=dict(GOOD_ENV))  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0  # the chain verifies; the question itself failed
    assert "--- status: llm_unavailable" in out
    lines = [line for line in out.splitlines() if line.startswith("provider error: ")]
    assert len(lines) == 1
    assert lines[0].startswith("provider error: RateLimitError status=429 detail=model said no")
    assert SENTINEL_KEY not in out and KEY_SHAPED not in out
    assert "/v1beta/" not in out  # never the base URL path


def test_real_mode_prints_the_provider_error_line_after_a_failed_ping(monkeypatch, capsys, stubs):
    smoke = load_smoke_script()
    no_env_file(monkeypatch, smoke)
    original = StubClient.__init__

    def failing_first_call(self, **kwargs):
        original(self, **kwargs)
        self.fail_on[1] = provider_error(openai.AuthenticationError, 401)

    monkeypatch.setattr(StubClient, "__init__", failing_first_call)
    assert smoke.main(["--ping-only"], env=dict(GOOD_ENV)) == 1
    out = capsys.readouterr().out
    assert "Ping failed" in out
    assert "provider error: AuthenticationError status=401 detail=" in out
    assert SENTINEL_KEY not in out


@pytest.mark.slow
def test_offline_output_has_no_provider_error_line(capsys, tmp_path):
    smoke = load_smoke_script()
    assert smoke.main(["--offline", "--db", str(tmp_path / "offline.sqlite")]) == 0
    out = capsys.readouterr().out
    assert "provider error" not in out and out.count("--- status: ok |") == 4


# ---------------------------------------------------------------- 7 scans

PROVIDER_WORDS = ("open" + "ai", "gr" + "oq", "generative" + "ai")
NETWORK_IMPORT = re.compile(
    r"^\s*(?:import|from)\s+(openai|httpx2?|httpcore2?|requests|urllib\.request|socket"
    r"|http\.client|aiohttp)\b", re.MULTILINE)  # fmt: skip
TOUCHED = [ROOT / "src" / "opsbrain" / "agent" / "llm_types.py",
           ROOT / "src" / "opsbrain" / "agent" / "assistant.py",
           ROOT / "src" / "opsbrain" / "llm" / "llm_client.py",
           ROOT / "scripts" / "smoke_test_llm.py",
           ROOT / "tests" / "test_llm_provider_data.py"]  # fmt: skip
FORBIDDEN_TOKENS = ["datetime" + ".now", "date" + ".today", "time" + ".time", "time.sle" + "ep",
                    "utc" + "now",
                    "perf_" + "counter", "CURRENT_" + "TIMESTAMP", "CURRENT_" + "DATE",
                    "pick" + "le", "job" + "lib", "uu" + "id", "ran" + "dom"]  # fmt: skip


def test_no_provider_name_in_the_agent_layer():
    for path in sorted((ROOT / "src" / "opsbrain" / "agent").glob("*.py")):
        text = path.read_text(encoding="utf-8").lower()
        assert [w for w in PROVIDER_WORDS if w in text] == [], path.name


def test_only_the_wrapper_imports_a_network_library_or_the_sdk():
    importers = {}
    for path in sorted((ROOT / "src").rglob("*.py")) + sorted((ROOT / "scripts").glob("*.py")):
        found = set(NETWORK_IMPORT.findall(path.read_text(encoding="utf-8")))
        if found:
            importers[path.relative_to(ROOT).as_posix()] = found
    assert importers == {"src/opsbrain/llm/llm_client.py": {"openai"}}


@pytest.mark.parametrize("path", TOUCHED, ids=lambda p: p.name)
def test_touched_files_have_no_forbidden_tokens(path):
    text = path.read_text(encoding="utf-8")
    assert [t for t in FORBIDDEN_TOKENS if t.lower() in text.lower()] == []
    assert re.search(r"(?<![.\w])now\s*\(\s*\)", text) is None
