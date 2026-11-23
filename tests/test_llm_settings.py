"""Test 1: settings come only from the mapping passed in, the host rule holds, the key stays hidden."""

import pytest
from support_llm import GOOD_ENV, SENTINEL_KEY, assert_network_blocked, block_network  # noqa: F401

from opsbrain.agent.llm_types import SETTING_NAMES, LLMConfigError, load_llm_settings

ALLOWED_URLS = [
    "https://generativelanguage.googleapis.com/v1beta/openai/",
    "https://api.groq.com/openai/v1",
    "http://localhost:11434/v1",
    "http://127.0.0.1:11434/v1",
    "https://localhost:8443/v1",
]
REJECTED_URLS = [
    "http://generativelanguage.googleapis.com/v1beta/openai/",  # http for a remote host
    "http://api.groq.com/openai/v1",
    "https://api.example-llm.com/v1",  # unknown host
    "https://api.groq.com.evil.example/v1",  # a look-alike host
    "https://user:pass@api.groq.com/openai/v1",  # user name and password
    "https://user@api.groq.com/openai/v1",
    "ftp://api.groq.com/openai/v1",  # other schemes
    "file:///C:/secrets.txt",
    "javascript:alert(1)",
    "https://api.groq.com:8443/openai/v1",  # an unusual port on a remote host
    "https://api.groq.com/openai/v1?key=1",  # a query
    "https://api.groq.com/open ai/v1",  # a space
    "not a url",
]
GOOD_MODELS = ["gemini-3.5-flash-lite", "llama-3.3-70b-versatile", "qwen2.5:7b",
               "meta-llama/llama-4-scout", "a" * 80]  # fmt: skip
BAD_MODELS = ["a" * 81, "model name", "model;drop", "m\u00f6del", "gemini\nflash", "x$y"]


def env_with(**changes):
    env = dict(GOOD_ENV)
    env.update(changes)
    return env


def test_network_is_blocked_here():
    assert_network_blocked()


def test_good_settings_and_the_safe_summary():
    settings = load_llm_settings(GOOD_ENV)
    assert settings.model == GOOD_ENV["LLM_MODEL"]
    assert settings.base_url == GOOD_ENV["LLM_BASE_URL"]
    assert settings.api_key.get_secret_value() == SENTINEL_KEY
    assert settings.safe_summary() == {"host": "generativelanguage.googleapis.com",
                                       "model": GOOD_ENV["LLM_MODEL"], "key_present": "yes"}  # fmt: skip


@pytest.mark.parametrize("name", SETTING_NAMES)
@pytest.mark.parametrize("value", [None, "", "   "])
def test_each_setting_is_required_and_named_without_values(name, value):
    env = env_with()
    if value is None:
        del env[name]
    else:
        env[name] = value
    with pytest.raises(LLMConfigError) as caught:
        load_llm_settings(env)
    message = str(caught.value)
    assert name in message
    for other in GOOD_ENV.values():
        assert other not in message  # never a value, only the name


def test_an_empty_mapping_names_the_first_missing_setting():
    with pytest.raises(LLMConfigError, match="LLM_API_KEY"):
        load_llm_settings({})


def test_the_process_environment_is_never_read(monkeypatch):
    for name, value in GOOD_ENV.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(LLMConfigError):
        load_llm_settings({})  # the environment holds good values, but only the mapping counts


@pytest.mark.parametrize("url", ALLOWED_URLS)
def test_allowed_hosts_are_accepted(url):
    assert load_llm_settings(env_with(LLM_BASE_URL=url)).base_url == url


@pytest.mark.parametrize("url", REJECTED_URLS)
def test_other_urls_are_rejected_without_repeating_them(url):
    with pytest.raises(LLMConfigError) as caught:
        load_llm_settings(env_with(LLM_BASE_URL=url))
    message = str(caught.value)
    assert "LLM_BASE_URL" in message
    assert url not in message and SENTINEL_KEY not in message


@pytest.mark.parametrize("model", GOOD_MODELS)
def test_good_model_names(model):
    assert load_llm_settings(env_with(LLM_MODEL=model)).model == model


@pytest.mark.parametrize("model", BAD_MODELS)
def test_bad_model_names(model):
    with pytest.raises(LLMConfigError, match="LLM_MODEL"):
        load_llm_settings(env_with(LLM_MODEL=model))


def test_the_key_never_appears_in_repr_str_dump_or_summary():
    settings = load_llm_settings(GOOD_ENV)
    texts = [repr(settings), str(settings), settings.model_dump_json(), str(settings.model_dump()),
             str(settings.safe_summary()), repr(settings.api_key), str(settings.api_key)]  # fmt: skip
    for text in texts:
        assert SENTINEL_KEY not in text


def test_the_key_never_appears_in_any_error_message():
    bad_envs = [env_with(LLM_BASE_URL=url) for url in REJECTED_URLS]
    bad_envs += [env_with(LLM_MODEL=model) for model in BAD_MODELS]
    for env in bad_envs:
        with pytest.raises(LLMConfigError) as caught:
            load_llm_settings(env)
        assert SENTINEL_KEY not in str(caught.value) and SENTINEL_KEY not in repr(caught.value)
