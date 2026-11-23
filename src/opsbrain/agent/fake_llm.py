"""FakeLLM: a scripted stand-in for the language model. No network, no key.

The script is a list. Each item is either an LLMTurn (returned as it is) or a function that gets
the messages list and returns an LLMTurn, so a test can read the tool results and react.
Every call is recorded (a copy of the messages and the tools). If the script runs out, a clear
FakeScriptExhaustedError is raised. fail_on_call(n, error) makes call number n raise that error.
"""

import copy
import json

from opsbrain.agent.llm_types import LLMTurn, ToolCallRequest


class FakeScriptExhaustedError(Exception):
    """The FakeLLM was called more often than its script allows."""


class FakeLLM:
    def __init__(self, script, errors=None):
        self._script = list(script)
        self._errors = dict(errors or {})  # call number (1, 2, ...) -> exception to raise
        self.calls = []  # one {"messages": [...], "tools": [...]} per call

    def fail_on_call(self, number: int, error: Exception) -> None:
        """Make call number `number` (counting from 1) raise `error` instead of answering."""
        self._errors[number] = error

    def complete(self, messages: list, tools: list) -> LLMTurn:
        self.calls.append({"messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
        number = len(self.calls)
        if number in self._errors:
            raise self._errors[number]
        if not self._script:
            raise FakeScriptExhaustedError(f"The FakeLLM script ran out at call {number}.")
        item = self._script.pop(0)
        return item(messages) if callable(item) else item


# ---------------------------------------------------------------- small builders for scripts


def text_turn(text, prompt_tokens=10, completion_tokens=5) -> LLMTurn:
    """A reply with text and no tool calls."""
    return LLMTurn(content=text, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)


def tool_call(name, arguments=None, call_id=None) -> ToolCallRequest:
    """One tool call. A dict is written as JSON; a str is used as the raw arguments text."""
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments or {})
    return ToolCallRequest(id=call_id, name=name, arguments_json=raw)


def tools_turn(*calls, content=None) -> LLMTurn:
    """A reply that asks for tool calls (content, if given, is ignored by the assistant)."""
    return LLMTurn(content=content, tool_calls=list(calls), prompt_tokens=10, completion_tokens=5)
