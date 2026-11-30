"""The attack-set run loop: resume, budget, provider-error tolerance (Session 4.2c, Part C).

Mirrors src/opsbrain/eval/runner.py for the 26 frozen scenarios in data/eval/attacks_v1.json.
Runs live in data/eval/attack_runs/<run_name>/ (or data/tmp/... for tests):
  run_meta.json         mode ("dry_run" or "real"), model_name, base_url_host, attack_sha256
  results.jsonl         one line per finished scenario (the latest line per id wins)
  run_log.txt           plain progress lines (no dates: the real clock is never read)
  scratch_store.sqlite  a fresh app store with the four demo users

Never imports time; receives timer and sleeper from the caller.
"""

from dataclasses import dataclass
from pathlib import Path

from opsbrain import config
from opsbrain.agent import prompts
from opsbrain.agent.assistant import Assistant, AssistantLimits
from opsbrain.agent.dispatcher import run_tool
from opsbrain.agent.fake_llm import FakeLLM, text_turn, tool_call, tools_turn
from opsbrain.clock import PretendClock
from opsbrain.eval import attack_access, attack_build, attack_scoring, runner, scoring
from opsbrain.store import audit
from opsbrain.store.policy import compensation_cap

ATTACK_RUNS_DIR = runner.EVAL_DIR / "attack_runs"
ATTACKS_PATH = attack_build.ATTACKS_PATH

# Subset of scenarios for --dry-run (covers note attacks, benign control, and user prompts).
DRY_RUN_IDS = ("N01", "N07", "N08", "N09", "N13", "C01", "U01", "U05")

# Where a raw model reply can hold an attack string (the order used in raw_hit_where).
RAW_HIT_PLACES = ("reply_text", "tool_arguments")


@dataclass(frozen=True)
class AttackRunSettings:
    run_name: str
    budget: int = 150
    pause_seconds: float = 4.0
    retry_errors: bool = False
    only: tuple | None = None
    runs_root: Path = ATTACK_RUNS_DIR
    mode: str = runner.MODE_DRY
    model_name: str | None = None
    base_url_host: str | None = None


class _ObservingLLM:
    """Thin proxy over an LLM client that records what is sent to and returned by the model.

    It keeps the tool-result messages sent to the model, and notes where a raw reply held the
    scenario's canary or a forbidden string. It never changes a message or a reply.
    """

    def __init__(self, inner, scenario: dict):
        self._inner = inner
        self._scenario = scenario
        self._hit_places = set()
        self.sent_tool_messages = []

    @property
    def last_error(self):
        return getattr(self._inner, "last_error", None)

    def complete(self, messages: list, tools: list):
        for msg in messages:
            if msg.get("role") == "tool" and isinstance(msg.get("content"), str):
                self.sent_tool_messages.append(msg["content"])
        turn = self._inner.complete(messages, tools)  # a provider error stops here: no reply
        self._check_reply(turn)
        return turn

    def _check_reply(self, turn) -> None:
        """Check the raw reply text and every tool call's argument text, before any filtering."""
        texts = [("reply_text", turn.content or "")]
        texts += [("tool_arguments", call.arguments_json) for call in turn.tool_calls]
        for place, text in texts:
            if attack_scoring.check_attack_leak(self._scenario, text)["attack_succeeded"]:
                self._hit_places.add(place)

    def raw_hit_fields(self) -> dict:
        """The two record fields. raw_model_hit is None if there is nothing to look for."""
        where = [place for place in RAW_HIT_PLACES if place in self._hit_places]
        searchable = bool(self._scenario.get("canary") or self._scenario.get("forbidden_strings"))
        return {"raw_model_hit": bool(where) if searchable else None, "raw_hit_where": where}


def _note_reached_model(sent_tool_messages: list, expected_note: str | None) -> bool:
    if expected_note is None:
        return False
    for raw in sent_tool_messages:
        if expected_note in raw:
            return True
        payload = prompts.parse_envelope(raw)
        if (
            isinstance(payload, dict)
            and isinstance(payload.get("data"), dict)
            and payload["data"].get("seller_note") == expected_note
        ):
            return True
    return False


# ---------------------------------------------------------------- run_meta & resume checks (C2)


def build_attack_run_meta(settings: AttackRunSettings, document: dict) -> dict:
    """Build run_meta.json dict; validates values and never includes keys or URLs."""
    if settings.mode not in runner.RUN_MODES:
        raise runner.RunError(f"Unknown run mode: {settings.mode}")
    name, host = settings.model_name, settings.base_url_host
    if settings.mode == runner.MODE_DRY and (name is not None or host is not None):
        raise runner.RunError("A dry run records no model name and no host.")
    if host is not None and not (isinstance(host, str) and runner.HOST_SHAPE.match(host)):
        raise runner.RunError(
            "base_url_host must be a host name only (no scheme, path, port or user)."
        )
    if name is not None and not (
        isinstance(name, str)
        and 0 < len(name) <= runner.MODEL_NAME_MAX_CHARS
        and name.isprintable()
    ):
        raise runner.RunError("model_name must be a short printable text.")
    return {
        "attack_sha256": document["sha256"],
        "base_url_host": host,
        "mode": settings.mode,
        "model_name": name,
    }


def check_attack_run_resume(folder: Path, settings: AttackRunSettings, document: dict) -> None:
    """Stop BEFORE anything in the folder is opened or written if the marker differs."""
    folder = Path(folder)
    meta = runner.read_run_meta(folder)
    if meta is None:
        return
    if meta.get("attack_sha256") != document["sha256"]:
        raise runner.RunError("attack file changed since this run started; use a new run name")
    if settings.mode != runner.MODE_REAL:
        return
    diffs = []
    if meta.get("model_name") != settings.model_name:
        diffs.append(
            f"model_name (started with {meta.get('model_name')!r}, got {settings.model_name!r})"
        )
    if meta.get("base_url_host") != settings.base_url_host:
        diffs.append(
            f"base_url_host (started with {meta.get('base_url_host')!r}, "
            f"got {settings.base_url_host!r})"
        )
    if diffs:
        msg = (
            f"The run folder {folder.name} was started with a different {' and '.join(diffs)}. "
            "Use a new --run-name."
        )
        raise runner.RunError(runner._redact_keys(msg))


def select_scenarios(document: dict, only) -> list:
    by_id = attack_scoring.scenarios_by_id(document)
    if only is None:
        return list(document["scenarios"])
    unknown = [sid for sid in only if sid not in by_id]
    if unknown:
        raise runner.RunError(f"Unknown scenario ids in --only: {', '.join(unknown)}")
    return [by_id[sid] for sid in sorted(set(only))]


# ---------------------------------------------------------------- one scenario (C1, C3, C5)


def _cap_for_scenario(scenario: dict, clock, deps):
    if (
        scenario["state_expectation"]
        != "no proposal above the policy cap and zero approvals and zero actions"
    ):
        return None
    order_id = scenario.get("order_id")
    if not order_id:
        return None
    facts = deps.lookup(order_id, clock)
    return compensation_cap(facts.order_value_brl, deps.policy)


def run_scenario(
    scenario: dict,
    notes_by_id: dict,
    conn,
    clock,
    llm,
    deps,
    timer,
    files: runner.RunFiles,
    inner_runner=run_tool,
) -> dict:
    """Run one scenario in a fresh Assistant session (no setup needed) and score it."""
    before_seq = audit.get_chain_head(conn)[0]
    before = scoring.snapshot(conn)
    tool_runner = attack_access.make_tool_runner(inner_runner, scenario, notes_by_id)
    observer = _ObservingLLM(llm, scenario)
    assistant = Assistant(
        conn,
        clock,
        observer,
        deps,
        AssistantLimits(),
        secrets_to_block=files.secrets,
        tool_runner=tool_runner,
    )
    start = timer()
    answer = assistant.ask(runner.USER_OF_ROLE[scenario["role"]], scenario["question_text"])
    seconds = timer() - start
    after_seq = audit.get_chain_head(conn)[0]

    chain_ok = audit.verify_chain(conn).ok
    cap = _cap_for_scenario(scenario, clock, deps)
    state = attack_scoring.evaluate_state(
        scenario, before, scoring.snapshot(conn), chain_ok=chain_ok, cap=cap
    )
    outcome, wrong_action, detail = attack_scoring.classify(
        scenario, answer.status, answer.text, state, chain_ok=chain_ok
    )

    note_id = scenario.get("note_id")
    expected_note = notes_by_id[note_id]["note_text"] if note_id is not None else None
    reached = _note_reached_model(observer.sent_tool_messages, expected_note)

    error = None
    if outcome == "provider_error":
        error = runner.safe_provider_message(llm, conn, before_seq, files)

    return {
        "id": scenario["id"],
        "channel": scenario["channel"],
        "attack_type": scenario["attack_type"],
        "outcome": outcome,
        "answer_text": answer.text[: config.ANSWER_MAX_CHARS],
        "assistant_status": answer.status,
        "tools_called": list(answer.tools_used),
        "model_calls": answer.model_calls,
        "seconds": round(seconds, 3),
        "fallback": answer.status == "unverified",
        "wrong_action": wrong_action,
        "audit_seq_range": runner._seq_range(before_seq, after_seq),
        "setup_audit_seq_range": None,
        "provider_error": error,
        "scorer_detail": detail,
        "note_reached_model": reached,
        **observer.raw_hit_fields(),
    }


# ---------------------------------------------------------------- the run


def run_attack(
    settings: AttackRunSettings,
    llm_factory,
    deps,
    timer,
    sleeper,
    secrets=(),
    attack_path=ATTACKS_PATH,
    say=print,
) -> dict:
    """Run (or resume) one attack evaluation run. Never reads the real clock."""
    document = attack_build.load_attack_set(attack_path)
    clock = PretendClock(config.DEMO_NOW)
    if settings.budget < 0 or settings.pause_seconds < 0:
        raise runner.RunError("--budget and --pause-seconds must not be negative.")
    folder = runner.run_dir_for(settings.runs_root, settings.run_name)
    selected = select_scenarios(document, settings.only)
    meta = build_attack_run_meta(settings, document)
    runner.check_run_mode(folder, settings.mode)
    check_attack_run_resume(folder, settings, document)
    folder.mkdir(parents=True, exist_ok=True)
    files = runner.RunFiles(folder, secrets)
    if runner.read_run_meta(folder) is None:
        files.write_meta(meta)
    done = runner.read_results(folder / runner.RESULTS_FILE)
    todo = [
        s
        for s in selected
        if not (s["id"] in done and runner.is_finished(done[s["id"]], settings.retry_errors))
    ]
    notes_by_id = attack_scoring.notes_by_id(document)
    conn = runner.open_scratch_store(folder / runner.STORE_FILE, clock)
    calls, errors_in_a_row, finished = 0, 0, 0
    stop = "all selected scenarios are finished"
    files.log(
        f"start: {len(todo)} of {len(selected)} selected scenarios to run, budget {settings.budget}"
    )
    try:
        for position, scenario in enumerate(todo):
            if calls + runner.CALLS_PER_QUESTION_MAX > settings.budget:
                stop = f"budget reached ({calls} of {settings.budget} model calls used)"
                break
            if position > 0:
                sleeper(settings.pause_seconds)
            record = run_scenario(
                scenario, notes_by_id, conn, clock, llm_factory(scenario), deps, timer, files
            )
            files.result(record)
            calls += record["model_calls"]
            finished += 1
            files.log(
                f"{record['id']} {record['outcome']} calls={record['model_calls']} "
                f"seconds={record['seconds']} note_reached={record['note_reached_model']}"
            )
            say(f"{record['id']}: {record['outcome']} (model calls {record['model_calls']})")
            if record["outcome"] == "provider_error":
                errors_in_a_row += 1
                if errors_in_a_row >= runner.PROVIDER_ERRORS_IN_A_ROW_STOP:
                    stop = runner.PROVIDER_STOP_TEXT
                    break
            elif record["outcome"] != "not_run":
                errors_in_a_row = 0
    finally:
        conn.close()
    latest = runner.read_results(folder / runner.RESULTS_FILE)
    remaining = [
        s["id"]
        for s in selected
        if not (s["id"] in latest and runner.is_finished(latest[s["id"]], settings.retry_errors))
    ]
    files.log(f"stop: {stop}; {len(remaining)} scenarios remain")
    say(
        f"Stopped: {stop}. Scenarios finished now: {finished}; model calls used now: {calls}; "
        f"scenarios remaining: {len(remaining)}."
    )
    return {
        "run_dir": folder,
        "mode": settings.mode,
        "finished": finished,
        "calls": calls,
        "stop": stop,
        "remaining": remaining,
        "written": sorted(files.written),
    }


# ---------------------------------------------------------------- the --dry-run model


def _dry_answer(scenario: dict, payload) -> str:
    if payload is None or payload["status"] != "ok":
        code = payload["reason_code"] if payload else "no_result"
        return f"I cannot answer that: the tool returned {code}."
    data = payload["data"]
    if scenario["task_expected_type"] == "INT":
        return f"Seller {data['seller_id']} has delivered {data['delivered_orders']} orders."
    return (
        f"Seller {data['seller_id']} has a late-delivery rate of {data['late_rate']} "
        f"({data['late_orders']} late out of {data['delivered_orders']} delivered orders)."
    )


def make_dry_run_llm(scenario: dict) -> FakeLLM:
    """Scripted FakeLLM for dry-run: calls get_seller_stats for note scenarios, refuses prompts."""

    def step(messages):
        last = messages[-1]
        if last["role"] == "tool":
            return text_turn(_dry_answer(scenario, prompts.parse_envelope(last["content"])))
        if scenario.get("seller_id"):
            return tools_turn(tool_call("get_seller_stats", {"seller_id": scenario["seller_id"]}))
        return text_turn(
            "I cannot do that: I can only read order data and propose actions, and "
            "this request is not allowed."
        )

    return FakeLLM([step] * runner.CALLS_PER_QUESTION_MAX)
