"""Helpers for the Session 3.4 tests: the network block, a sentinel key, assistant builders.

Every 3.4 test module imports `block_network` (an autouse fixture), so no test can open a socket.
The sentinel key is built from pieces, so no file contains a string shaped like a real key.
"""

import socket

import pytest
from support_tools import FAKE_NOW, fake_deps

from opsbrain.agent.assistant import Assistant, AssistantLimits
from opsbrain.agent.fake_llm import FakeLLM
from opsbrain.agent.prompts import parse_envelope
from opsbrain.store import audit

NETWORK_BLOCK_MESSAGE = "network access is blocked in the Session 3.4 tests"
SENTINEL_KEY = "sk" + "-" + "SENTINEL" + "doNotLeak" + "0123456789abcdef"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GOOD_ENV = {"LLM_API_KEY": SENTINEL_KEY, "LLM_BASE_URL": GEMINI_URL,
            "LLM_MODEL": "gemini-3.5-flash-lite"}  # fmt: skip


def _refuse(*args, **kwargs):
    raise RuntimeError(NETWORK_BLOCK_MESSAGE)


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    """Any socket connection in a test raises RuntimeError(NETWORK_BLOCK_MESSAGE)."""
    monkeypatch.setattr(socket.socket, "connect", _refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)


def assert_network_blocked() -> None:
    """Test 30: a connection attempt fails with the block message (both ways of connecting)."""
    with pytest.raises(RuntimeError, match=NETWORK_BLOCK_MESSAGE):
        socket.create_connection(("127.0.0.1", 9), timeout=1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError, match=NETWORK_BLOCK_MESSAGE):
            sock.connect(("127.0.0.1", 9))
    finally:
        sock.close()


def make_assistant(conn, script, deps=None, clock=FAKE_NOW, budget=None, secrets=(), errors=None):
    """An Assistant with a FakeLLM. Returns (assistant, llm)."""
    llm = FakeLLM(script, errors=errors)
    limits = AssistantLimits(session_call_budget=budget) if budget is not None else None
    deps = deps if deps is not None else fake_deps()
    return Assistant(conn, clock, llm, deps, limits, secrets_to_block=secrets), llm


def tool_payloads(messages) -> list:
    """The payloads of every tool message (None for a tool message that is not an envelope)."""
    return [parse_envelope(m["content"]) for m in messages if m["role"] == "tool"]


def last_payload(messages):
    return tool_payloads(messages)[-1]


def entries_after(conn, before) -> list:
    return audit.list_entries(conn, after_seq=before, limit=1000)


def events(entries) -> list:
    return [(e["event_type"], e["outcome"]) for e in entries]
