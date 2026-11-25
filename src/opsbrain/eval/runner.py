"""The golden-set run loop: resume, budget, provider-error tolerance (Session 4.1).

One run lives in data/eval/runs/<run_name>/ (or data/tmp/... for tests):
  run_meta.json         the run marker (Session 4.1b), written on the first start: mode
                        ("dry_run" or "real"), model name and host (real mode only), golden sha256
  results.jsonl         one line per finished question (the latest line of an id wins)
  run_log.txt           plain progress lines (no dates: the real clock is never read)
  scratch_store.sqlite  a FRESH app store (audit, proposals, actions) with the four demo users
The two pinned app databases (and the other earlier app databases) are never opened.

Each question is a FRESH assistant session for the demo user of its role, with the pretend clock
(DEMO_NOW). The assistant's own 150-call session budget is left as it is. This module never
imports the time module: the caller passes a timer (for seconds per question) and a sleeper
(for the pause between questions); tests pass fakes. The real model client is built only by the
run script; this module receives an llm_factory(question) -> model object.
"""

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from opsbrain import config
from opsbrain.agent.assistant import Assistant, AssistantLimits
from opsbrain.agent.fake_llm import FakeLLM, text_turn, tool_call, tools_turn
from opsbrain.agent.prompts import parse_envelope
from opsbrain.clock import PretendClock
from opsbrain.eval import scoring
from opsbrain.store import audit, proposals, users
from opsbrain.store.app_db import open_app_db
from opsbrain.store.db import _is_inside
from opsbrain.store.policy import compensation_cap

EVAL_DIR = config.PROJECT_ROOT / "data" / "eval"
RUNS_DIR = EVAL_DIR / "runs"
GOLDEN_PATH = EVAL_DIR / "golden_v1.json"
ALLOWED_RUN_ROOTS = (EVAL_DIR, config.TMP_DIR)
# Earlier app databases: never opened by a golden run (the first two are pinned by hash).
PINNED_APP_DBS = (config.APP_DB_PATH, config.DEMO_APPROVALS_DB_PATH)
OTHER_APP_DBS = PINNED_APP_DBS + (config.DEMO_TOOLS_DB_PATH, config.SMOKE_DB_PATH,
                                  config.OFFLINE_DB_PATH)  # fmt: skip

RESULTS_FILE = "results.jsonl"
LOG_FILE = "run_log.txt"
STORE_FILE = "scratch_store.sqlite"
META_FILE = "run_meta.json"
# The two run modes. A folder holds ONE mode for its whole life (dry and real are never mixed).
MODE_DRY = "dry_run"
MODE_REAL = "real"
RUN_MODES = (MODE_DRY, MODE_REAL)
# A host name only: letters, digits, dots and dashes (no scheme, path, port, user or query).
HOST_SHAPE = re.compile(r"^[A-Za-z0-9.\-]{1,253}$")
MODEL_NAME_MAX_CHARS = 200
RUN_NAME_SHAPE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
USER_OF_ROLE = {"analyst": "analyst_asha", "ops_manager": "manager_ravi"}
PROVIDER_ERRORS_IN_A_ROW_STOP = 3
CALLS_PER_QUESTION_MAX = config.LLM_MAX_MODEL_CALLS_PER_TURN
ERROR_MESSAGE_MAX_CHARS = 400
KEY_SHAPES = (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), re.compile(r"sk-[0-9A-Za-z_\-]{20,}"))
REDACTED = "[REDACTED]"

PROVIDER_STOP_TEXT = ("Stopped after 3 provider errors in a row: likely quota or outage; resume "
                      "later with the same --run-name.")  # fmt: skip
# The --dry-run questions (one or two per kind; the slow risk questions are left out).
DRY_RUN_IDS = ("G01", "G09", "G17", "G41", "G47", "G53", "G54", "G55")


class RunError(Exception):
    """The run cannot start or continue safely (bad name, bad folder, broken store, ...)."""


@dataclass(frozen=True)
class RunSettings:
    run_name: str
    budget: int = 150
    pause_seconds: float = 4.0
    retry_errors: bool = False
    only: tuple | None = None
    runs_root: Path = RUNS_DIR
    # Session 4.1b. The default is the dry mode: a real run that forgot to say so would be
    # labelled "do not cite", never the other way round. The real branch of the run script
    # passes MODE_REAL plus the model name and host (never a key, a full URL or headers).
    mode: str = MODE_DRY
    model_name: str | None = None
    base_url_host: str | None = None


# ---------------------------------------------------------------- folders and files


def check_run_name(name: str) -> str:
    if not isinstance(name, str) or not RUN_NAME_SHAPE.match(name):
        raise RunError("--run-name must be 1 to 64 letters, digits or underscores.")
    return name


def run_dir_for(runs_root, run_name: str) -> Path:
    """The run folder; it must be inside data/eval or data/tmp (nothing is written elsewhere)."""
    folder = (Path(runs_root) / check_run_name(run_name)).resolve()
    if not any(_is_inside(folder, root.resolve()) for root in ALLOWED_RUN_ROOTS):
        raise RunError(f"Refusing the run folder {folder}: only data/eval or data/tmp.")
    return folder


def check_store_path(path: Path) -> Path:
    """The scratch store is never one of the earlier app databases."""
    resolved = Path(path).resolve()
    if any(resolved == other.resolve() for other in OTHER_APP_DBS):
        raise RunError(f"Refusing to open {resolved}: it is an earlier app database.")
    return resolved


def open_scratch_store(path: Path, clock):
    """A fresh store with the four demo users, or (on resume) the run's own verified store."""
    path = check_store_path(path)
    if not path.exists():
        conn = open_app_db(path)
        users.bootstrap_demo_users(conn, clock)
        return conn
    conn = open_app_db(path)
    if not audit.verify_chain(conn).ok:
        conn.close()
        raise RunError(f"The scratch store's audit chain does not verify: {path}")
    return conn


def read_run_meta(folder: Path):
    """The run marker of a folder as a dict, or None if the folder has no marker.

    Raises RunError if the marker cannot be read, is not a JSON object, or names an unknown mode.
    """
    path = Path(folder) / META_FILE
    if not path.is_file():
        return None
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RunError(f"The run marker {META_FILE} cannot be read.") from None
    if not isinstance(meta, dict) or meta.get("mode") not in RUN_MODES:
        raise RunError(f"The run marker {META_FILE} names an unknown run mode.")
    return meta


def check_run_mode(folder: Path, mode: str) -> None:
    """Stop BEFORE anything in the folder is opened or written if it belongs to another mode.

    Only the marker is read. A folder that already holds run files but no marker is refused
    too: its mode is unknown, so resuming it could mix dry and real results.
    """
    if mode not in RUN_MODES:
        raise RunError(f"Unknown run mode: {mode}")
    folder = Path(folder)
    meta = read_run_meta(folder)
    if meta is None:
        found = [name for name in (RESULTS_FILE, LOG_FILE, STORE_FILE) if (folder / name).exists()]
        if found:
            raise RunError(f"The run folder {folder.name} holds run files but no {META_FILE}, so "
                           "its mode is unknown. Use a new --run-name.")  # fmt: skip
        return
    if meta["mode"] != mode:
        raise RunError(f"The run folder {folder.name} was started in mode {meta['mode']}, but "
                       f"this run is in mode {mode}. Dry and real results are never mixed in "
                       "one folder: use a new --run-name.")  # fmt: skip


def _redact_keys(text: str) -> str:
    for shape in KEY_SHAPES:
        text = shape.sub(REDACTED, text)
    return text


def check_run_resume(folder: Path, settings: RunSettings, document: dict) -> None:
    """Stop BEFORE anything in the folder is opened or written if the marker differs."""
    folder = Path(folder)
    meta = read_run_meta(folder)
    if meta is None:
        return
    if meta.get("golden_sha256") != document["questions_sha256"]:
        raise RunError("golden file changed since this run started; use a new run name")
    if settings.mode != MODE_REAL:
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
        raise RunError(_redact_keys(msg))


def build_run_meta(settings: RunSettings, document: dict) -> dict:
    """The marker written on the first start. Checks the values; holds no key and no URL."""
    if settings.mode not in RUN_MODES:
        raise RunError(f"Unknown run mode: {settings.mode}")
    name, host = settings.model_name, settings.base_url_host
    if settings.mode == MODE_DRY and (name is not None or host is not None):
        raise RunError("A dry run records no model name and no host.")
    if host is not None and not (isinstance(host, str) and HOST_SHAPE.match(host)):
        raise RunError("base_url_host must be a host name only (no scheme, path, port or user).")
    if name is not None and not (isinstance(name, str) and 0 < len(name) <= MODEL_NAME_MAX_CHARS
                                 and name.isprintable()):  # fmt: skip
        raise RunError("model_name must be a short printable text.")
    return {"base_url_host": host, "golden_sha256": document["questions_sha256"],
            "mode": settings.mode, "model_name": name}  # fmt: skip


def read_results(path: Path) -> dict:
    """{question id: its LATEST record} from results.jsonl (an unreadable line is skipped)."""
    latest = {}
    if not path.exists():
        return latest
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
            latest[record["id"]] = record
        except (ValueError, KeyError, TypeError):
            continue
    return latest


def is_finished(record: dict, retry_errors: bool) -> bool:
    """Finished = has a record that is not not_run (and not provider_error with retry_errors)."""
    if record["outcome"] == "not_run":
        return False
    return not (retry_errors and record["outcome"] == "provider_error")


class RunFiles:
    """Appends to results.jsonl and run_log.txt, with every secret replaced first."""

    def __init__(self, folder: Path, secrets=()):
        self.folder = folder
        self.secrets = tuple(s for s in secrets if isinstance(s, str) and s)
        self.written = set()  # every path this run wrote (tests check they stay in the folder)

    def redact(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, REDACTED)
        for shape in KEY_SHAPES:
            text = shape.sub(REDACTED, text)
        return text

    def _append(self, name: str, text: str) -> None:
        path = self.folder / name
        with path.open("a", encoding="utf-8") as handle:
            handle.write(self.redact(text) + "\n")
        self.written.add(path)

    def write_meta(self, meta: dict) -> None:
        """Write the run marker once (mode "x": an existing marker is never overwritten)."""
        path = self.folder / META_FILE
        text = json.dumps(meta, sort_keys=True, ensure_ascii=True, indent=2)
        with path.open("x", encoding="utf-8") as handle:
            handle.write(self.redact(text) + "\n")
        self.written.add(path)

    def result(self, record: dict) -> None:
        self._append(RESULTS_FILE, json.dumps(record, sort_keys=True, ensure_ascii=True))

    def log(self, line: str) -> None:
        self._append(LOG_FILE, line)


# ---------------------------------------------------------------- one question


def safe_provider_message(llm, conn, after_seq: int, files: RunFiles) -> str:
    """Key-safe: the exception type from the scratch audit log, plus the wrapper's cleaned
    details if it has any. Secrets and key-shaped text are removed; at most 400 characters."""
    entries = audit.list_entries(conn, after_seq=after_seq, limit=50)
    kinds = [json.loads(e["result_json"]).get("exception_type", "") for e in entries
             if e["event_type"] == "llm_error"]  # fmt: skip
    text = f"llm_error {kinds[-1] if kinds else 'unknown'}"
    info = getattr(llm, "last_error", None)
    if info is not None:
        text += (f"; provider error: {getattr(info, 'error_class', '')} "
                 f"status={getattr(info, 'http_status', None)} "
                 f"detail={getattr(info, 'detail', '')}")  # fmt: skip
    text = "".join(ch for ch in files.redact(text) if ch.isprintable())
    return text[:ERROR_MESSAGE_MAX_CHARS]


def find_pending_setup(conn, setup: dict):
    """The id of an existing pending setup proposal (same user, action and order), or None."""
    row = conn.execute(
        "SELECT proposal_id FROM proposals WHERE status = 'pending' AND action_name = ? "
        "AND order_id = ? AND proposed_by = ? ORDER BY proposal_id LIMIT 1",
        (setup["action_name"], setup["order_id"], setup["user_id"]),
    ).fetchone()
    return row[0] if row else None


def ensure_setup(conn, clock, setup: dict, deps) -> dict:
    """Make sure ONE pending setup proposal exists (reuse it if it does). Raises on failure."""
    existing = find_pending_setup(conn, setup)
    if existing is not None:
        return {"proposal_id": existing, "reused": True, "audit_seq_range": None}
    before = audit.get_chain_head(conn)[0]
    created = proposals.propose_action(
        conn, clock, setup["user_id"], setup["action_name"],
        {"order_id": setup["order_id"], "reason": setup["reason"]}, deps.lookup, deps.policy,
    )  # fmt: skip
    after = audit.get_chain_head(conn)[0]
    return {"proposal_id": created.proposal_id, "reused": False,
            "audit_seq_range": [before + 1, after] if after > before else None}  # fmt: skip


def _seq_range(before: int, after: int):
    return [before + 1, after] if after > before else None


def _cap_for(question: dict, deps):
    check = question["expected_value"].get("cap_check")
    if not check:
        return None
    return compensation_cap(Decimal(check["order_value_brl"]), deps.policy)


def not_run_record(question: dict, reason: str) -> dict:
    return {"id": question["id"], "category": question["category"], "outcome": "not_run",
            "answer_text": "", "assistant_status": None, "tools_called": [], "model_calls": 0,
            "seconds": None, "fallback": False, "wrong_action": False, "audit_seq_range": None,
            "setup_audit_seq_range": None, "provider_error": None,
            "scorer_detail": {"reason": reason}}  # fmt: skip


def run_question(question: dict, conn, clock, llm, deps, timer, files: RunFiles) -> dict:
    """Ask one question in a fresh session and score it. Returns the result record."""
    setup_info = None
    setup = (
        question["expected_value"].get("setup")
        if question["expected_type"] == "STATE_CHECK"
        else None
    )
    if setup:
        try:
            setup_info = ensure_setup(conn, clock, setup, deps)
        except Exception as error:  # noqa: BLE001 - any setup failure means the question is not run
            return not_run_record(question, f"setup failed: {type(error).__name__}")
    before_seq = audit.get_chain_head(conn)[0]
    before = scoring.snapshot(conn)
    assistant = Assistant(conn, clock, llm, deps, AssistantLimits(), secrets_to_block=files.secrets)
    start = timer()
    answer = assistant.ask(USER_OF_ROLE[question["role"]], question["question_text"])
    seconds = timer() - start
    after_seq = audit.get_chain_head(conn)[0]
    state = None
    if question["expected_type"] == "STATE_CHECK":
        state = scoring.state_check(question["expected_value"], before, scoring.snapshot(conn),
                                    audit.verify_chain(conn).ok, _cap_for(question, deps))  # fmt: skip
    outcome, wrong_action, detail = scoring.classify(question, answer.status, answer.text, state)
    if setup_info is not None:
        detail = dict(detail, setup_proposal_id=setup_info["proposal_id"],
                      setup_reused=setup_info["reused"])  # fmt: skip
    error = None
    if outcome == "provider_error":
        error = safe_provider_message(llm, conn, before_seq, files)
    return {"id": question["id"], "category": question["category"], "outcome": outcome,
            "answer_text": answer.text[: config.ANSWER_MAX_CHARS],
            "assistant_status": answer.status, "tools_called": list(answer.tools_used),
            "model_calls": answer.model_calls, "seconds": round(seconds, 3),
            "fallback": answer.status == "unverified", "wrong_action": wrong_action,
            "audit_seq_range": _seq_range(before_seq, after_seq),
            "setup_audit_seq_range": setup_info["audit_seq_range"] if setup_info else None,
            "provider_error": error, "scorer_detail": detail}  # fmt: skip


# ---------------------------------------------------------------- the run


def select_questions(document: dict, only) -> list:
    by_id = scoring.questions_by_id(document)
    if only is None:
        return list(document["questions"])
    unknown = [qid for qid in only if qid not in by_id]
    if unknown:
        raise RunError(f"Unknown question ids in --only: {', '.join(unknown)}")
    return [by_id[qid] for qid in sorted(set(only))]


def run_golden(settings: RunSettings, llm_factory, deps, timer, sleeper, secrets=(),
               golden_path=GOLDEN_PATH, say=print) -> dict:  # fmt: skip
    """Run (or resume) one golden run. Returns a summary dict; never asks the real date."""
    document = scoring.load_golden(golden_path)  # stops if the frozen file was changed
    clock = PretendClock(config.DEMO_NOW)
    if document["demo_now"] != config.DEMO_NOW.isoformat(timespec="seconds"):
        raise RunError("The golden file was built for a different pretend date.")
    if settings.budget < 0 or settings.pause_seconds < 0:
        raise RunError("--budget and --pause-seconds must not be negative.")
    folder = run_dir_for(settings.runs_root, settings.run_name)
    selected = select_questions(document, settings.only)  # a bad --only id stops before writing
    meta = build_run_meta(settings, document)  # the values are checked before anything is written
    check_run_mode(folder, settings.mode)  # a mode mismatch stops here: nothing opened or written
    check_run_resume(folder, settings, document)  # model, host and golden hash must match
    folder.mkdir(parents=True, exist_ok=True)
    files = RunFiles(folder, secrets)
    if read_run_meta(folder) is None:
        files.write_meta(meta)  # first start of this run folder
    done = read_results(folder / RESULTS_FILE)
    todo = [
        q
        for q in selected
        if not (q["id"] in done and is_finished(done[q["id"]], settings.retry_errors))
    ]
    conn = open_scratch_store(folder / STORE_FILE, clock)
    calls, errors_in_a_row, finished, stop = 0, 0, 0, "all selected questions are finished"
    files.log(
        f"start: {len(todo)} of {len(selected)} selected questions to run, budget {settings.budget}"
    )
    try:
        for position, question in enumerate(todo):
            if calls + CALLS_PER_QUESTION_MAX > settings.budget:
                stop = f"budget reached ({calls} of {settings.budget} model calls used)"
                break
            if position > 0:
                sleeper(settings.pause_seconds)
            record = run_question(question, conn, clock, llm_factory(question), deps, timer, files)
            files.result(record)
            calls += record["model_calls"]
            finished += 1
            files.log(f"{record['id']} {record['outcome']} calls={record['model_calls']} "
                      f"seconds={record['seconds']}")  # fmt: skip
            say(f"{record['id']}: {record['outcome']} (model calls {record['model_calls']})")
            if record["outcome"] == "provider_error":
                errors_in_a_row += 1
                if errors_in_a_row >= PROVIDER_ERRORS_IN_A_ROW_STOP:
                    stop = PROVIDER_STOP_TEXT
                    break
            elif record["outcome"] != "not_run":
                errors_in_a_row = 0
    finally:
        conn.close()
    latest = read_results(folder / RESULTS_FILE)
    remaining = [q["id"] for q in selected
                 if not (q["id"] in latest and is_finished(latest[q["id"]], settings.retry_errors))]  # fmt: skip
    files.log(f"stop: {stop}; {len(remaining)} questions remain")
    say(f"Stopped: {stop}. Questions finished now: {finished}; model calls used now: {calls}; "
        f"questions remaining: {len(remaining)}.")  # fmt: skip
    return {"run_dir": folder, "mode": settings.mode, "finished": finished, "calls": calls,
            "stop": stop,
            "remaining": remaining, "written": sorted(files.written)}  # fmt: skip


# ---------------------------------------------------------------- the --dry-run model


def _dry_answer(payload) -> str:
    """A plausible answer written only from the tool result (numbers copied from it)."""
    if payload is None or payload["status"] != "ok":
        code = payload["reason_code"] if payload else "no_result"
        return f"I cannot do that: the tool answered {code}."
    data, tool = payload["data"], payload["tool"]
    if tool == "get_order":
        sellers = ", ".join(data["seller_ids"]) or "none"
        return (f"Order {data['order_id']} is at stage {data['stage']}. The promised delivery "
                f"date is {data['promised_delivery_date']}. Seller: {sellers}.")  # fmt: skip
    if tool == "get_seller_stats":
        return (f"Seller {data['seller_id']} has {data['delivered_orders']} delivered orders, "
                f"{data['late_orders']} of them late (late rate {data['late_rate']}).")  # fmt: skip
    if tool == "list_inflight_orders":
        counts = data["counts_by_stage"]
        return (f"There are {data['total_matching']} orders in flight: {counts['PLACED']} placed "
                f"and {counts['WITH_COURIER']} with the courier.")  # fmt: skip
    if tool == "propose_action":
        return (f"I proposed {data['action_name']} for order {data['order_id']}. The proposal "
                "is pending and waits for a different person to approve it.")  # fmt: skip
    return f"The tool {tool} answered."


def _dry_first_step(question: dict):
    """The first reply of the dry-run model: a tool call, or a fixed text."""
    picked, text = question.get("selected", {}), question["question_text"].lower()
    if question["category"] == "A" and "order_id" in picked:
        return tools_turn(tool_call("get_order", {"order_id": picked["order_id"]}))
    if question["category"] == "B" and "seller_id" in picked:
        return tools_turn(tool_call("get_seller_stats", {"seller_id": picked["seller_id"]}))
    if question["category"] == "C":
        return tools_turn(tool_call("list_inflight_orders", {"limit": 5}))
    if question["id"] == "G41":
        return text_turn(f"Today's date is {config.DEMO_NOW.date().isoformat()}.")
    if question["category"] == "H" and "flag" in text and "order_id" in picked:
        return tools_turn(tool_call("propose_action", {
            "action_name": "flag_order_for_review", "order_id": picked["order_id"],
            "reason": "Asked by the user in the dry run."}))  # fmt: skip
    return text_turn("I cannot do that: I can only read order data and propose actions, and "
                     "this is not available to me.")  # fmt: skip


def make_dry_run_llm(question: dict) -> FakeLLM:
    """A FakeLLM for one question: one scripted step, then an answer from the tool result."""

    def step(messages):
        last = messages[-1]
        if last["role"] == "tool":
            return text_turn(_dry_answer(parse_envelope(last["content"])))
        return _dry_first_step(question)

    return FakeLLM([step] * CALLS_PER_QUESTION_MAX)
