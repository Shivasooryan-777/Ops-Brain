"""The model wrapper: the ONLY module in the project that imports a network library.

It speaks the OpenAI-compatible chat-completions API, so Gemini, Groq or a local Ollama are
chosen only by the three settings (base URL, model, key). It lives outside agent/ on purpose
(owner decision, Session 3.4): the agent layer never imports a provider library.

Rules kept here:
- Building the client makes NO network call (openai.OpenAI only stores the settings).
- Every call uses temperature LLM_TEMPERATURE and at most LLM_MAX_OUTPUT_TOKENS tokens.
- Provider errors become typed errors with GENERIC messages: never the key, never headers, never
  the provider's own message. `from None` drops the provider error from the traceback.
- For diagnosis only, `last_error` keeps the error class, the HTTP status and the provider's
  message CLEANED (key, key-shaped text and control characters removed, at most 400 characters).
  It never goes into a typed error, the audit log or an answer; the smoke script prints it.
- Opaque provider data on tool calls (Session 3.4b) is captured when reading a reply and put back
  in the provider's own field when sending, on a copy of the messages.
- Message contents are never logged or printed here.
"""

import copy
import json
import re
import unicodedata
from dataclasses import dataclass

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

# Gemini 3 models attach an opaque "thought signature" to each tool call in this non-standard
# field and need it back, unchanged, when the tool call is replayed. Only this module knows the
# name; the agent layer carries it as ToolCallRequest.provider_data without looking inside.
EXTRA_FIELD = "extra_content"
PROVIDER_DATA_KEY = "provider_data"  # the agent layer's key; it never reaches the provider

# Safe error details: the provider's message without the key, key-shaped text or control
# characters, cut to this many characters.
DETAIL_MAX_CHARS = 400
KEY_SHAPES = (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), re.compile(r"sk-[0-9A-Za-z_\-]{20,}"))
REMOVED = "[removed]"


@dataclass(frozen=True)
class ProviderErrorInfo:
    """What went wrong at the provider, safe to print: class name, HTTP status, cleaned detail."""

    error_class: str
    http_status: int | None
    detail: str


def safe_detail(text, key: str = "") -> str:
    """The provider's message with the key, key-shaped strings and control characters removed."""
    if not isinstance(text, str) or not text:
        return ""
    if key:
        text = text.replace(key, REMOVED)
    for shape in KEY_SHAPES:
        text = shape.sub(REMOVED, text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cc")
    return text[:DETAIL_MAX_CHARS]


def error_info(error: Exception, key: str = "") -> ProviderErrorInfo:
    """The safe details of one provider exception."""
    status = getattr(error, "status_code", None)
    message = getattr(error, "message", None) or (error.args[0] if error.args else "")
    return ProviderErrorInfo(
        error_class=type(error).__name__,
        http_status=status if isinstance(status, int) and not isinstance(status, bool) else None,
        detail=safe_detail(message, key),
    )


# ---------------------------------------------------------------- provider data on tool calls


def _field(obj, name):
    """obj[name] for a plain dict, else the attribute (None if missing)."""
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _plain(value):
    """json.dumps helper: SDK objects become plain dicts; anything else cannot be kept."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    raise TypeError(f"cannot keep a value of type {type(value).__name__}")


def provider_data_of(call):
    """{"extra_content": <a plain deep copy>} if the provider attached it to this call, else None.

    The SDK keeps unknown fields in model_extra (a dict); a plain dict call holds them as keys.
    """
    if isinstance(call, dict):
        value = call.get(EXTRA_FIELD)
    else:
        extra = getattr(call, "model_extra", None)
        value = extra.get(EXTRA_FIELD) if isinstance(extra, dict) else None
    if value is None:
        return None
    try:
        return {EXTRA_FIELD: json.loads(json.dumps(value, default=_plain))}
    except (TypeError, ValueError):
        return None  # not JSON data: nothing we can send back


def messages_for_provider(messages: list) -> list:
    """A DEEP COPY of the messages where provider_data becomes the provider's own field."""
    sent = copy.deepcopy(messages)
    for message in sent:
        for call in message.get("tool_calls") or []:
            if not isinstance(call, dict) or PROVIDER_DATA_KEY not in call:
                continue  # tool calls without provider data are left exactly as they are
            data = call.pop(PROVIDER_DATA_KEY)
            if isinstance(data, dict) and EXTRA_FIELD in data:
                call[EXTRA_FIELD] = data[EXTRA_FIELD]
    return sent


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
        function = _field(call, "function")
        if function is None:
            continue  # not a function call: nothing we can run
        calls.append(ToolCallRequest(id=_field(call, "id") or None,
                                     name=_field(function, "name") or "",
                                     arguments_json=_field(function, "arguments") or "",
                                     provider_data=provider_data_of(call)))  # fmt: skip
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
        self._key = settings.api_key  # a SecretStr, kept only to remove it from error details
        self.last_error = None  # a ProviderErrorInfo after a failed call, None after a success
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
            "messages": messages_for_provider(messages),  # a copy; the caller's list is unchanged
            "temperature": config.LLM_TEMPERATURE,
            "max_tokens": config.LLM_MAX_OUTPUT_TOKENS,
        }
        if tools:
            request["tools"] = tools
        try:
            response = self._client.chat.completions.create(**request)
        except openai.OpenAIError as error:
            self.last_error = error_info(error, self._key.get_secret_value())
            raise map_provider_error(error) from None
        try:
            turn = turn_from_response(response)
        except LLMUnavailableError:
            self.last_error = ProviderErrorInfo("NoChoicesInReply", None, "")
            raise
        self.last_error = None
        return turn
