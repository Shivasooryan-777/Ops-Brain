"""The model wrapper: the ONLY module in the project that imports a network library.

It speaks the OpenAI-compatible chat-completions API, so Gemini, Groq or a local Ollama are
chosen only by the three settings (base URL, model, key). It lives outside agent/ on purpose
(owner decision, Session 3.4): the agent layer never imports a provider library.

Rules kept here:
- Building the client makes NO network call (openai.OpenAI only stores the settings).
- Every call uses temperature LLM_TEMPERATURE and at most LLM_MAX_OUTPUT_TOKENS tokens.
- Provider errors become typed errors with GENERIC messages: never the key, never headers, never
  the provider's own message. `from None` drops the provider error from the traceback.
- Message contents are never logged or printed here.
"""

import openai

from opsbrain import config
from opsbrain.agent.llm_types import (
    LLMAuthError,
    LLMBadRequestError,
    LLMSettings,
    LLMTurn,
    LLMUnavailableError,
    ToolCallRequest,
)

# Generic messages (the provider's own text is never passed on: it may echo headers or keys).
RATE_LIMIT = "The language model service refused the call because of a rate limit."
TIMEOUT = "The language model service did not answer in time."
CONNECTION = "The language model service could not be reached."
SERVER = "The language model service had a server error."
AUTH = "The language model service refused the API key."
BAD_REQUEST = "The language model service refused the request (bad request)."
EMPTY = "The language model service sent a reply without any choice."


def map_provider_error(error: Exception) -> Exception:
    """The typed error for a provider exception (a timeout is checked before connection)."""
    if isinstance(error, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return LLMAuthError(AUTH)
    if isinstance(error, openai.RateLimitError):
        return LLMUnavailableError(RATE_LIMIT, kind="rate_limit")
    if isinstance(error, openai.APITimeoutError):
        return LLMUnavailableError(TIMEOUT, kind="timeout")
    if isinstance(error, openai.APIConnectionError):
        return LLMUnavailableError(CONNECTION, kind="connection")
    if isinstance(error, openai.InternalServerError):
        return LLMUnavailableError(SERVER, kind="server")
    if isinstance(error, openai.APIStatusError):
        if getattr(error, "status_code", 0) >= 500:
            return LLMUnavailableError(SERVER, kind="server")
        return LLMBadRequestError(BAD_REQUEST)
    return LLMUnavailableError(CONNECTION, kind="connection")


def turn_from_response(response) -> LLMTurn:
    """Turn a chat-completions response into an LLMTurn (missing parts become None or [])."""
    choices = getattr(response, "choices", None) or []
    if not choices:
        raise LLMUnavailableError(EMPTY, kind="server")
    message = choices[0].message
    calls = []
    for call in getattr(message, "tool_calls", None) or []:
        function = getattr(call, "function", None)
        if function is None:
            continue  # not a function call: nothing we can run
        calls.append(ToolCallRequest(id=getattr(call, "id", None) or None,
                                     name=getattr(function, "name", None) or "",
                                     arguments_json=getattr(function, "arguments", None) or ""))  # fmt: skip
    usage = getattr(response, "usage", None)
    return LLMTurn(
        content=getattr(message, "content", None),
        tool_calls=calls,
        prompt_tokens=getattr(usage, "prompt_tokens", None) if usage else None,
        completion_tokens=getattr(usage, "completion_tokens", None) if usage else None,
    )


class OpenAICompatibleLLM:
    """complete(messages, tools) -> LLMTurn, for any OpenAI-compatible provider."""

    def __init__(self, settings: LLMSettings):
        self._model = settings.model
        self._client = openai.OpenAI(
            base_url=settings.base_url,
            api_key=settings.api_key.get_secret_value(),
            timeout=config.LLM_TIMEOUT_SECONDS,
            max_retries=config.LLM_MAX_RETRIES,
        )

    def __repr__(self) -> str:
        return f"OpenAICompatibleLLM(model={self._model!r})"  # never the key

    def complete(self, messages: list, tools: list) -> LLMTurn:
        """One chat-completions call with tool calling. Raises only the typed LLM errors."""
        request = {
            "model": self._model,
            "messages": messages,
            "temperature": config.LLM_TEMPERATURE,
            "max_tokens": config.LLM_MAX_OUTPUT_TOKENS,
        }
        if tools:
            request["tools"] = tools
        try:
            response = self._client.chat.completions.create(**request)
        except openai.OpenAIError as error:
            raise map_provider_error(error) from None
        return turn_from_response(response)
