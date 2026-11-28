"""The assistant loop: our own loop of about 150 lines, no agent framework.

ask(user_id, question) works in this order (docs/assistant.md explains each step):
1 check the question (1 to LLM_QUESTION_MAX_CHARS characters) and the session budget;
2 authorize "read_data" with the existing function (unknown or inactive users never reach the
  model; a denial is logged by authorize itself);
3 build the messages: system prompt, at most LLM_HISTORY_MAX_TURNS earlier turns (question and
  final answer only), the new question;
4 call the model up to LLM_MAX_MODEL_CALLS_PER_TURN times; run the tool calls it asks for through
  run_tool with the user id given by THIS code (never by the model);
5 every tool result goes back inside the untrusted-data envelope (prompts.py);
6 before every model call, the data-minimisation gate scans what would be sent;
7 the draft answer must pass the three output checks; 8 one repair attempt if it does not;
9 limits and model errors end the turn with a fixed safe message;
10 a footer built by code lists the tools, the data date and the tool notes;
11 exactly one assistant_turn audit entry per authorized turn; no log, no answer (fail closed).
The assistant can only PROPOSE (through the propose_action tool); it has no way to approve.
ask() never raises.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict

from opsbrain import config
from opsbrain.agent import output_checks, prompts
from opsbrain.agent.dispatcher import run_tool
from opsbrain.agent.llm_types import MODEL_CALL_ERRORS
from opsbrain.agent.schema_tools import sanitized_tools
from opsbrain.store import audit, permissions
from opsbrain.store.permissions import PermissionDeniedError

Status = Literal["ok", "ok_after_repair", "unverified", "limit_reached", "no_answer",
                 "llm_unavailable", "budget_exhausted", "refused", "error"]  # fmt: skip
OUTCOME_OF_STATUS = {"ok": "allowed", "ok_after_repair": "allowed", "unverified": "info",
                     "limit_reached": "info", "no_answer": "info", "budget_exhausted": "info",
                     "refused": "info", "llm_unavailable": "error", "error": "error"}  # fmt: skip

# Fixed safe messages (the model's text is never used on these paths).
QUESTION_TEXT = f"Please ask a question of 1 to {config.LLM_QUESTION_MAX_CHARS} characters."
DENIED_TEXT = "You are not allowed to use the assistant."
BUDGET_TEXT = "The model-call budget of this session is used up. Please start a new session."
UNAVAILABLE_TEXT = ("The language model is unavailable right now (for example a rate limit, a "
                    "timeout or a refused key). Please try again later.")  # fmt: skip
LIMIT_TEXT = ("I reached the step limit for one question before I had a checked answer. "
              "Please ask a narrower question.")  # fmt: skip
NO_ANSWER_TEXT = "The model gave no answer. Please rephrase the question."
BLOCKED_TEXT = "The request was stopped because it would have sent data that must stay here."
ERROR_TEXT = "Something went wrong, so no answer can be given."
FALLBACK_TEXT = ("I could not verify some of the figures or claims in my draft answer, so I am "
                 "not showing it. Tools used: {names}. Please rephrase or ask a narrower "
                 "question.")  # fmt: skip

# Data minimisation: no key containing one of these words may ever be sent to the model.
FORBIDDEN_KEYS = ("customer_id", "customer_unique_id", "review", "payment", "zip", "user_id",
                  "role", "api_key", "audit")  # fmt: skip
CHAT_KEYS = frozenset({"role", "content", "tool_calls", "tool_call_id", "name"})  # the format
TOOL_NAME_SHAPE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
CALL_ID_SHAPE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
ECHO_ARGS_MAX_CHARS = 2000  # longer (or invalid) model arguments are echoed back as "{}"
LOG_ANSWER_MAX_CHARS = audit.MAX_JSON_CHARS // 2  # keeps the result entry under the log cap


@dataclass(frozen=True)
class AssistantLimits:
    """Limits the caller may choose. Only the session budget; the per-turn limits are config."""

    session_call_budget: int = config.LLM_SESSION_CALL_BUDGET_DEFAULT


class HistoryTurn(BaseModel):
    """One earlier turn: the user's question and the assistant's FINAL text (no tool results)."""

    model_config = ConfigDict(frozen=True)

    question: str
    answer: str


class AssistantAnswer(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Status
    text: str
    tools_used: list[str] = []
    model_calls: int = 0
    tool_calls: int = 0
    repaired: bool = False
    failed_checks: list[str] = []
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


@dataclass
class _Turn:
    """What happened during one turn (counters, tool payloads, notes)."""

    question: str
    model_calls: int = 0
    tool_calls: int = 0
    tools_used: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    payloads: list = field(default_factory=list)
    repaired: bool = False
    failed_checks: list = field(default_factory=list)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    ids_seen: set = field(default_factory=set)
    next_id: int = 0
    llm_error: str | None = None

    def add_tokens(self, reply) -> None:
        if reply.prompt_tokens is not None:
            self.prompt_tokens = (self.prompt_tokens or 0) + reply.prompt_tokens
        if reply.completion_tokens is not None:
            self.completion_tokens = (self.completion_tokens or 0) + reply.completion_tokens

    def call_id(self, raw) -> str:
        """The model's id if it is usable and new; otherwise call_1, call_2, ... (a counter)."""
        usable = isinstance(raw, str) and CALL_ID_SHAPE.match(raw) and raw not in self.ids_seen
        chosen = raw if usable else ""
        while not chosen or chosen in self.ids_seen:  # build a replacement from the counter
            self.next_id += 1
            chosen = f"call_{self.next_id}"
        self.ids_seen.add(chosen)
        return chosen

    def record(self, tool, payload, notes) -> None:
        if tool not in self.tools_used:
            self.tools_used.append(tool)
        self.notes += [note for note in notes if note and note not in self.notes]
        self.payloads.append(payload)

    def answer(self, status, text) -> AssistantAnswer:
        return AssistantAnswer(
            status=status, text=text, tools_used=list(self.tools_used),
            model_calls=self.model_calls, tool_calls=self.tool_calls, repaired=self.repaired,
            failed_checks=list(self.failed_checks), prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
        )  # fmt: skip


# ---------------------------------------------------------------- small helpers


def _keys(value):
    """Every dict key inside a JSON value."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


def _strings(value):
    """Every string (keys and values) inside a JSON value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _json_or_none(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _sent_payloads(message: dict) -> list:
    """The JSON inside a message: the tool envelope and the tool-call arguments."""
    parts = []
    content = message.get("content")
    if isinstance(content, str) and content.startswith(prompts.ENVELOPE_PREFIX):
        parts.append(_json_or_none(content[len(prompts.ENVELOPE_PREFIX) :]))
    for call in message.get("tool_calls") or []:
        parts.append(_json_or_none(call["function"]["arguments"]))
    return parts


def _is_forbidden_key(key: str) -> bool:
    return any(word in key.lower() for word in FORBIDDEN_KEYS)


def _parse_arguments(raw: str):
    """The model's arguments as JSON; empty means {}; invalid JSON is passed on as raw text
    (the dispatcher then answers invalid_arguments and logs it)."""
    if not raw or not raw.strip():
        return {}
    parsed = _json_or_none(raw)
    return raw if parsed is None and raw.strip() != "null" else parsed


def _echo(call, call_id) -> dict:
    """The tool call as it is sent back to the model (bad names and arguments replaced)."""
    name = call.name if TOOL_NAME_SHAPE.match(call.name or "") else "unknown_tool"
    args = call.arguments_json
    small = len(args) <= ECHO_ARGS_MAX_CHARS and isinstance(_json_or_none(args), dict)
    echoed = {"id": call_id, "type": "function",
              "function": {"name": name, "arguments": args if small else "{}"}}  # fmt: skip
    # Opaque data the model sent with this call goes back with it, untouched (the model
    # wrapper turns it into the provider's own field). No key at all when there is none.
    if call.provider_data is not None:
        echoed["provider_data"] = call.provider_data
    return echoed


def repair_message(failed: list, ungrounded: list) -> str:
    """The ONE extra user message after a failed check."""
    parts = [f"Your draft answer failed these checks: {', '.join(failed)}."]
    if ungrounded:
        parts.append("These numbers are not in any tool result or the question: "
                     + ", ".join(ungrounded[:20]) + ".")  # fmt: skip
    parts.append("Use only numbers from tool results or say you cannot answer.")
    if "claims" in failed:
        parts.append("Never say that an action was approved, executed, refunded, sent or "
                     "cancelled; you can only propose actions.")  # fmt: skip
    if "secrets_and_size" in failed:
        parts.append(f"Keep the answer under {config.ANSWER_MAX_CHARS} characters and never "
                     "include keys or secrets.")  # fmt: skip
    return " ".join(parts + ["Write the answer again."])


def _history_pair(item) -> tuple:
    if isinstance(item, HistoryTurn):
        return item.question, item.answer
    question, answer = item  # a (question, answer) pair; anything else is an error
    if not isinstance(question, str) or not isinstance(answer, str):
        raise TypeError("A history turn must be two texts: the question and the final answer.")
    return question, answer


# ---------------------------------------------------------------- the assistant


class Assistant:
    def __init__(self, conn, clock, llm, deps, settings_for_limits=None, secrets_to_block=(),
                 tool_runner=run_tool):  # fmt: skip
        self.conn, self.clock, self.llm, self.deps = conn, clock, llm, deps
        self.limits = settings_for_limits or AssistantLimits()
        self.secrets = tuple(s for s in secrets_to_block if isinstance(s, str) and s)
        self.calls_made = 0  # model calls of this session (the budget counter)
        self.tools = sanitized_tools()
        self.tool_runner = tool_runner

    def ask(self, user_id, question, history=()) -> AssistantAnswer:
        """Answer one question for the user given by the CALLER. Never raises."""
        try:
            return self._ask(user_id, question, history)
        except Exception:  # noqa: BLE001 - the last line of defence: ask() never raises
            return AssistantAnswer(status="error", text=ERROR_TEXT)

    def _ask(self, user_id, question, history) -> AssistantAnswer:
        text = question.strip() if isinstance(question, str) else ""
        refusal = None
        if not 1 <= len(text) <= config.LLM_QUESTION_MAX_CHARS:
            refusal = ("refused", QUESTION_TEXT)
        elif self.calls_made >= self.limits.session_call_budget:
            refusal = ("budget_exhausted", BUDGET_TEXT)
        try:  # step 2: permission in code (a denial is logged by authorize)
            principal = permissions.authorize(self.conn, self.clock, user_id, "read_data",
                                              "assistant")  # fmt: skip
        except PermissionDeniedError:
            return AssistantAnswer(status="refused", text=DENIED_TEXT)
        turn, history_messages = _Turn(question=text), []
        if refusal is not None:
            answer = turn.answer(*refusal)
        else:
            try:
                history_messages = self._history_messages(history)
                answer = self._loop(principal.user_id, turn, history_messages)
            except Exception:  # noqa: BLE001 - any failure inside the turn becomes status error
                answer = turn.answer("error", ERROR_TEXT)
        return self._log_turn(principal, turn, answer, len(history_messages) // 2)

    def _history_messages(self, history) -> list:
        messages = []
        for item in list(history)[-config.LLM_HISTORY_MAX_TURNS :] if history else []:
            question, answer = _history_pair(item)
            messages += [{"role": "user", "content": question},
                         {"role": "assistant", "content": answer}]  # fmt: skip
        return messages

    def _loop(self, user_id, turn, history_messages) -> AssistantAnswer:
        messages = [{"role": "system", "content": prompts.build_system_prompt(self.clock)}]
        messages += history_messages + [{"role": "user", "content": turn.question}]
        for _ in range(config.LLM_MAX_MODEL_CALLS_PER_TURN):
            if self.calls_made >= self.limits.session_call_budget:
                return turn.answer("budget_exhausted", BUDGET_TEXT)
            if self._gate_blocks(messages, user_id):
                turn.failed_checks = ["data_minimisation"]
                return turn.answer("error", BLOCKED_TEXT)
            self.calls_made += 1  # an attempted call counts, even if the provider fails
            turn.model_calls += 1
            try:
                reply = self.llm.complete(messages, self.tools)
            except MODEL_CALL_ERRORS as error:
                turn.llm_error = type(error).__name__
                return turn.answer("llm_unavailable", UNAVAILABLE_TEXT)
            turn.add_tokens(reply)
            if reply.tool_calls:  # text that comes with tool calls is ignored
                self._run_tool_calls(user_id, reply.tool_calls, messages, turn)
                continue
            draft = (reply.content or "").strip()
            if not draft:
                return self._with_footer(turn, "no_answer", NO_ANSWER_TEXT)
            failed, ungrounded = output_checks.run_output_checks(
                draft, turn.payloads, turn.question, self.clock, self.secrets)  # fmt: skip
            if not failed:
                return self._with_footer(turn, "ok_after_repair" if turn.repaired else "ok", draft)
            turn.failed_checks = failed
            if turn.repaired:  # the second failure: the draft is never shown
                names = ", ".join(turn.tools_used) or "none"
                return turn.answer("unverified", FALLBACK_TEXT.format(names=names))
            turn.repaired = True
            messages += [{"role": "assistant", "content": draft},
                         {"role": "user", "content": repair_message(failed, ungrounded)}]  # fmt: skip
        return self._with_footer(turn, "limit_reached", LIMIT_TEXT)

    def _run_tool_calls(self, user_id, calls, messages, turn) -> None:
        ids = [turn.call_id(call.id) for call in calls]
        messages.append({"role": "assistant", "content": None,
                         "tool_calls": [_echo(c, i) for c, i in zip(calls, ids)]})  # fmt: skip
        for position, (call, call_id) in enumerate(zip(calls, ids)):
            over_step = position >= config.LLM_MAX_TOOL_CALLS_PER_STEP
            if over_step or turn.tool_calls >= config.LLM_MAX_TOOL_CALLS_PER_TURN:
                content = prompts.TOOL_LIMIT_MESSAGE
            else:
                turn.tool_calls += 1
                # The user id comes from THIS code; the model only chooses the tool and arguments.
                result = self.tool_runner(
                    self.conn, self.clock, user_id, call.name,
                    _parse_arguments(call.arguments_json), self.deps,
                )  # fmt: skip
                payload = prompts.tool_payload(result)
                turn.record(result.tool, payload, result.notes)
                content = prompts.envelope_text(payload)
            messages.append({"role": "tool", "tool_call_id": call_id, "content": content})

    def _gate_blocks(self, messages, user_id) -> bool:
        """True if the outgoing call would carry a forbidden key, a secret or the user's id."""
        for message in messages:
            if any(_is_forbidden_key(key) for key in message if key not in CHAT_KEYS):
                return True
            for part in _sent_payloads(message):
                if any(_is_forbidden_key(key) for key in _keys(part)):
                    return True
        if any(_is_forbidden_key(key) for key in _keys(self.tools)):
            return True
        blocked = self.secrets + (user_id,)
        return any(secret in text for text in _strings([messages, self.tools])
                   for secret in blocked)  # fmt: skip

    def _with_footer(self, turn, status, text) -> AssistantAnswer:
        footer = prompts.build_footer(turn.tools_used, self.clock, turn.notes)
        return turn.answer(status, f"{text}\n\n{footer}")

    def _redact(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        return text

    def _log_turn(self, principal, turn, answer, history_turns) -> AssistantAnswer:
        """The llm_error entry (if any) and the ONE assistant_turn entry. No log, no answer."""
        actor, role = principal.user_id, principal.role.value
        shown = self._redact(answer.text)
        # Token counts are logged as "usage": the log hides every key containing "token" (owner
        # decision 3.4), so the spec names prompt_tokens / completion_tokens would be redacted.
        usage = {"prompt": answer.prompt_tokens, "completion": answer.completion_tokens}
        result = {"status": answer.status, "model_calls": answer.model_calls,
                  "tool_calls": answer.tool_calls, "repaired": answer.repaired,
                  "failed_checks": answer.failed_checks, "usage": usage,
                  "answer_sha256": hashlib.sha256(answer.text.encode("utf-8")).hexdigest(),
                  "answer": shown[:LOG_ANSWER_MAX_CHARS]}  # fmt: skip
        inputs = {"question": self._redact(turn.question), "history_turns": history_turns}
        try:
            if turn.llm_error is not None:
                audit.append_entry(self.conn, self.clock, actor, role, "llm_error", "assistant",
                                   {"model_call": turn.model_calls}, "error",
                                   {"exception_type": turn.llm_error})  # fmt: skip
            audit.append_entry(self.conn, self.clock, actor, role, "assistant_turn", "assistant",
                               inputs, OUTCOME_OF_STATUS[answer.status], result)  # fmt: skip
        except Exception:  # noqa: BLE001 - fail closed: no log entry means no answer text
            return answer.model_copy(update={"status": "error", "text": "",
                                             "failed_checks": ["audit_unavailable"]})  # fmt: skip
        return answer
