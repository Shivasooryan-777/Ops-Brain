"""Test 2: the model wrapper with openai.OpenAI replaced by a stub (no network client is built)."""

from types import SimpleNamespace

import openai
import pytest
from support_llm import GOOD_ENV, SENTINEL_KEY, assert_network_blocked, block_network  # noqa: F401

from opsbrain import config
from opsbrain.agent.llm_types import (
    LLMAuthError,
    LLMBadRequestError,
    LLMTurn,
    LLMUnavailableError,
    load_llm_settings,
)
from opsbrain.agent.schema_tools import sanitized_tools
from opsbrain.llm import llm_client

MESSAGES = [{"role": "user", "content": "hello"}]


def response(content="hi", calls=(), usage=(11, 3)):
    """A stub chat-completions response."""
    tool_calls = [SimpleNamespace(id=call_id, type="function",
                                  function=SimpleNamespace(name=name, arguments=args))
                  for call_id, name, args in calls]  # fmt: skip
    message = SimpleNamespace(content=content, tool_calls=tool_calls or None)
    use = SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1]) if usage else None
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=use)


class StubClient:
    """Stands in for openai.OpenAI: records the constructor arguments and every request."""

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.requests = []
        self.reply = response()
        self.error = None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return self.reply


@pytest.fixture
def stub(monkeypatch):
    made = []

    def factory(**kwargs):
        client = StubClient(**kwargs)
        made.append(client)
        return client

    monkeypatch.setattr(llm_client.openai, "OpenAI", factory)
    return made


def build(stub):
    llm = llm_client.OpenAICompatibleLLM(load_llm_settings(GOOD_ENV))
    return llm, stub[-1]


def provider_error(cls, status_code):
    """A provider-style exception whose own text contains the key and a header (must not leak)."""
    error = cls.__new__(cls)
    Exception.__init__(error, f"provider text {SENTINEL_KEY} authorization: Bearer {SENTINEL_KEY}")
    error.status_code = status_code
    return error


def test_network_is_blocked_here():
    assert_network_blocked()


def test_construction_passes_the_settings_and_makes_no_call(stub):
    llm, client = build(stub)
    assert client.kwargs == {"base_url": GOOD_ENV["LLM_BASE_URL"], "api_key": SENTINEL_KEY,
                             "timeout": config.LLM_TIMEOUT_SECONDS,
                             "max_retries": config.LLM_MAX_RETRIES}  # fmt: skip
    assert client.requests == []
    assert SENTINEL_KEY not in repr(llm)


def test_complete_sends_temperature_max_tokens_and_the_sanitized_tools(stub):
    llm, client = build(stub)
    tools = sanitized_tools()
    client.reply = response(content=None, calls=[("c1", "get_order", '{"order_id": "x"}')])
    turn = llm.complete(MESSAGES, tools)
    request = client.requests[0]
    assert request["model"] == GOOD_ENV["LLM_MODEL"]
    assert request["messages"] == MESSAGES
    assert request["temperature"] == config.LLM_TEMPERATURE
    assert request["max_tokens"] == config.LLM_MAX_OUTPUT_TOKENS
    assert request["tools"] == tools
    assert all(t["type"] == "function" and set(t["function"]) == {"name", "description",
               "parameters"} for t in request["tools"])  # fmt: skip
    assert isinstance(turn, LLMTurn) and turn.content is None
    assert [(c.id, c.name, c.arguments_json) for c in turn.tool_calls] == [
        ("c1", "get_order", '{"order_id": "x"}')]  # fmt: skip
    assert (turn.prompt_tokens, turn.completion_tokens) == (11, 3)


def test_no_tools_means_no_tools_argument_and_missing_parts_become_none(stub):
    llm, client = build(stub)
    client.reply = response(content="OK", calls=[(None, "get_order", None)], usage=None)
    turn = llm.complete(MESSAGES, [])
    assert "tools" not in client.requests[0]
    assert turn.content == "OK" and turn.prompt_tokens is None and turn.completion_tokens is None
    assert turn.tool_calls[0].id is None and turn.tool_calls[0].arguments_json == ""


def test_a_reply_without_choices_is_unavailable(stub):
    llm, client = build(stub)
    client.reply = SimpleNamespace(choices=[], usage=None)
    with pytest.raises(LLMUnavailableError):
        llm.complete(MESSAGES, [])


ERROR_CASES = [
    (openai.RateLimitError, 429, LLMUnavailableError, "rate_limit"),
    (openai.APITimeoutError, 0, LLMUnavailableError, "timeout"),
    (openai.APIConnectionError, 0, LLMUnavailableError, "connection"),
    (openai.InternalServerError, 500, LLMUnavailableError, "server"),
    (openai.APIStatusError, 503, LLMUnavailableError, "server"),
    (openai.AuthenticationError, 401, LLMAuthError, "auth"),
    (openai.PermissionDeniedError, 403, LLMAuthError, "auth"),
    (openai.BadRequestError, 400, LLMBadRequestError, "bad_request"),
    (openai.NotFoundError, 404, LLMBadRequestError, "bad_request"),
    (openai.UnprocessableEntityError, 422, LLMBadRequestError, "bad_request"),
]


@pytest.mark.parametrize(("cls", "code", "expected", "kind"), ERROR_CASES,
                         ids=[case[0].__name__ for case in ERROR_CASES])  # fmt: skip
def test_provider_errors_map_to_typed_generic_errors(stub, cls, code, expected, kind):
    llm, client = build(stub)
    client.error = provider_error(cls, code)
    with pytest.raises(expected) as caught:
        llm.complete(MESSAGES, sanitized_tools())
    error = caught.value
    assert type(error) is expected and error.kind == kind
    for text in (str(error), repr(error)):
        assert SENTINEL_KEY not in text and "Bearer" not in text and "provider text" not in text
    assert error.__cause__ is None and error.__suppress_context__  # the provider error is dropped
