"""Types shared by the model wrapper, the FakeLLM and the assistant loop.

LLMTurn is one reply of the language model: text, or tool calls, plus token counts.
LLMSettings holds where to send requests. The API key is a SecretStr, so it never appears in
repr, str or a dump; only safe_summary() is ever printed.
load_llm_settings reads the three settings from a mapping that the CALLER passes in. It never
reads the process environment or any file itself.
"""

import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr

from opsbrain import config

# The three setting names (environment variable names in the git-ignored .env file).
SETTING_NAMES = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL")
# A model name: 1 to 80 letters, digits, dot, dash, underscore, colon or slash.
MODEL_NAME = re.compile(r"^[A-Za-z0-9._:/-]{1,80}$")


# ---------------------------------------------------------------- one model reply


class ToolCallRequest(BaseModel):
    """One tool call the model asked for. The id may be missing; arguments are raw JSON text.

    provider_data: opaque extra data that some models add to a tool call and need back,
    unchanged, when the tool call is replayed in the next request of the same turn. The agent
    layer never looks inside it, never logs it and never shows it; only the model wrapper knows
    what it holds. None when the model sent nothing extra.
    """

    model_config = ConfigDict(frozen=True)

    id: str | None = None
    name: str
    arguments_json: str
    provider_data: dict | None = None


class LLMTurn(BaseModel):
    """One reply of the model: text (or None), tool calls, and token counts (None if unknown)."""

    model_config = ConfigDict(frozen=True)

    content: str | None = None
    tool_calls: list[ToolCallRequest] = []
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


# ---------------------------------------------------------------- typed errors


class LLMError(Exception):
    """Base class of the model wrapper errors. Messages are generic: never a key or a header."""

    kind = "error"


class LLMConfigError(LLMError):
    """A setting is missing or not allowed. The message names the setting, never its value."""

    kind = "config"


class LLMUnavailableError(LLMError):
    """Rate limit, timeout, connection problem or server error. Trying later may work."""

    def __init__(self, message: str, kind: str = "unavailable"):
        super().__init__(message)
        self.kind = kind


class LLMAuthError(LLMError):
    """The provider refused the API key."""

    kind = "auth"


class LLMBadRequestError(LLMError):
    """The provider refused the request itself (for example a schema or model name it rejects)."""

    kind = "bad_request"


# The errors the assistant turns into status llm_unavailable.
MODEL_CALL_ERRORS = (LLMUnavailableError, LLMAuthError, LLMBadRequestError)


# ---------------------------------------------------------------- settings


class LLMSettings(BaseModel):
    """Where requests go. The key is hidden in repr and str (SecretStr)."""

    model_config = ConfigDict(frozen=True)

    base_url: str
    model: str
    api_key: SecretStr

    def safe_summary(self) -> dict:
        """The only view of the settings that may be printed: host, model, key present yes/no."""
        present = "yes" if self.api_key.get_secret_value() else "no"
        return {"host": urlsplit(self.base_url).hostname, "model": self.model,
                "key_present": present}  # fmt: skip


def _url_problem(url: str) -> str:
    """'' if the base URL is allowed, else a plain reason (the URL itself is never repeated)."""
    if any(ch.isspace() for ch in url):
        return "it contains spaces or line breaks"
    try:
        parts = urlsplit(url)
        port = parts.port  # reading the port checks that it is a number
    except ValueError:
        return "it is not a valid URL"
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("https", "http"):
        return "only https (or http for a local model) is allowed"
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return "a user name or password inside the URL is not allowed"
    if host not in config.LLM_ALLOWED_HOSTS:
        return "the host is not on the allowed list in config.py"
    if parts.scheme == "http" and host not in config.LLM_LOOPBACK_HOSTS:
        return "plain http is allowed only for localhost or 127.0.0.1"
    if host in config.LLM_REMOTE_HOSTS and port not in (None, 443):
        return "a remote host must use the normal https port"
    if parts.query or parts.fragment:
        return "a query or fragment in the URL is not allowed"
    return ""


def load_llm_settings(env: Mapping[str, str]) -> LLMSettings:
    """Build LLMSettings from the mapping given by the caller (never from the environment itself).

    Raises LLMConfigError naming the setting (never its value) if one is missing or not allowed.
    """
    values = {}
    for name in SETTING_NAMES:
        value = env.get(name)
        if not isinstance(value, str) or not value.strip():
            raise LLMConfigError(f"The setting {name} is missing or empty.")
        values[name] = value.strip()
    problem = _url_problem(values["LLM_BASE_URL"])
    if problem:
        raise LLMConfigError(f"The setting LLM_BASE_URL is not allowed: {problem}.")
    if not MODEL_NAME.match(values["LLM_MODEL"]):
        raise LLMConfigError(
            "The setting LLM_MODEL must be 1 to 80 letters, digits, '.', '-', '_', ':' or '/'."
        )
    return LLMSettings(base_url=values["LLM_BASE_URL"], model=values["LLM_MODEL"],
                       api_key=SecretStr(values["LLM_API_KEY"]))  # fmt: skip
