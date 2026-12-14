"""Session 4.3b: run the golden questions through the free-form text-to-SQL path.

One run lives in data/eval/sql_runs/<run-name>/ (or data/tmp/... for tests):
  run_meta.json   the run marker, written on the first start: mode (dry_run or real), model name
                  and host (real mode only), golden sha256, protocol version and the sha256 of the
                  assembled system prompt
  results.jsonl   one line per finished question, written right after it (Ctrl+C is safe); the
                  latest line of an id wins
  run_log.txt     plain progress lines (no dates: the real clock is never read)

The rules mirror the typed-tools runner (Sessions 4.1, 4.1b, 4.2a): resume only if every marker
value matches; --retry-errors re-runs only provider_error questions; three provider errors in a row
stop the run; the budget counts model calls and is never exceeded (a question starts only if its
most possible calls still fit). This module never imports the time module, the model wrapper or
the assistant (eval/runner.py loads the assistant, so its small file helpers are repeated here
and a test checks that the shared names and texts are equal). The caller passes the model factory,
the provider error classes, the stopwatch and the sleeper.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from opsbrain import config
from opsbrain.eval import scoring
from opsbrain.experiments import sandbox, sql_runner
from opsbrain.store.db import _is_inside

EVAL_DIR = config.PROJECT_ROOT / "data" / "eval"
SQL_RUNS_DIR = EVAL_DIR / "sql_runs"
GOLDEN_PATH = EVAL_DIR / "golden_v1.json"
DRY_REPORTS_DIR = EVAL_DIR / "dry_reports"
ALLOWED_RUN_ROOTS = (EVAL_DIR, config.TMP_DIR)

RESULTS_FILE = "results.jsonl"
LOG_FILE = "run_log.txt"
META_FILE = "run_meta.json"
# The same two mode names as Session 4.1b (eval/runner.py; a test checks they are equal).
MODE_DRY = "dry_run"
MODE_REAL = "real"
RUN_MODES = (MODE_DRY, MODE_REAL)
# The marker values that must all match before a run folder may be resumed.
META_KEYS = ("mode", "model_name", "base_url_host", "golden_sha256", "protocol_version",
             "system_prompt_sha256")  # fmt: skip

RUN_NAME_SHAPE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
HOST_SHAPE = re.compile(r"^[A-Za-z0-9.\-]{1,253}$")
MODEL_NAME_MAX_CHARS = 200
KEY_SHAPES = (re.compile("AI" + r"za[0-9A-Za-z_\-]{20,}"),
              re.compile("s" + r"k-[0-9A-Za-z_\-]{20,}"))  # fmt: skip
REDACTED = "[REDACTED]"
PROVIDER_ERRORS_IN_A_ROW_STOP = 3
PROVIDER_STOP_TEXT = ("Stopped after 3 provider errors in a row: likely quota or outage; resume "
                      "later with the same --run-name.")  # fmt: skip
ALL_DONE_TEXT = "all selected questions are finished"


class SqlRunError(Exception):
    """The run cannot start or continue safely (bad name, bad folder, marker mismatch, ...)."""


@dataclass(frozen=True)
class SqlRunSettings:
    run_name: str
    budget: int = 150
    pause_seconds: float = 4.0
    retry_errors: bool = False
    limit: int | None = None  # only the first N questions of the golden file (for dry runs)
    runs_root: Path = SQL_RUNS_DIR
    # The default is the dry mode, so a real run that forgot to say so is labelled "do not cite".
    mode: str = MODE_DRY
    model_name: str | None = None
    base_url_host: str | None = None
    # None = sql_runner.PROTOCOL_VERSION (the original sql_v1), read when the run starts. The run
    # script always passes its --protocol value (default sql_v2). Session 4.3c.
    protocol: str | None = None


def protocol_of(settings: SqlRunSettings) -> str:
    """The protocol this run uses; an unknown name stops the run (SqlRunError)."""
    protocol = settings.protocol if settings.protocol is not None else sql_runner.PROTOCOL_VERSION
    try:
        return sql_runner.check_protocol(protocol)
    except ValueError as error:
        raise SqlRunError(str(error)) from None


# ---------------------------------------------------------------- folders and the marker


def run_dir_for(runs_root, run_name: str) -> Path:
    """The run folder; it must be inside data/eval or data/tmp (nothing is written elsewhere)."""
    if not isinstance(run_name, str) or not RUN_NAME_SHAPE.match(run_name):
        raise SqlRunError("--run-name must be 1 to 64 letters, digits or underscores.")
    folder = (Path(runs_root) / run_name).resolve()
    if not any(_is_inside(folder, root.resolve()) for root in ALLOWED_RUN_ROOTS):
        raise SqlRunError(f"Refusing the run folder {folder}: only data/eval or data/tmp.")
    return folder


def read_run_meta(folder: Path):
    """The marker of a folder as a dict, or None if there is none. Raises if it is unreadable,
    not a JSON object or names an unknown mode."""
    path = Path(folder) / META_FILE
    if not path.is_file():
        return None
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SqlRunError(f"The run marker {META_FILE} cannot be read.") from None
    if not isinstance(meta, dict) or meta.get("mode") not in RUN_MODES:
        raise SqlRunError(f"The run marker {META_FILE} names an unknown run mode.")
    return meta


def check_run_mode(folder: Path, mode: str) -> None:
    """Stop BEFORE anything is opened or written if the folder belongs to the other mode, or
    holds run files without a marker (its mode is unknown). Only the marker is read."""
    if mode not in RUN_MODES:
        raise SqlRunError(f"Unknown run mode: {mode}")
    folder = Path(folder)
    meta = read_run_meta(folder)
    if meta is None:
        if any((folder / name).exists() for name in (RESULTS_FILE, LOG_FILE)):
            raise SqlRunError(f"The run folder {folder.name} holds run files but no {META_FILE}, "
                              "so its mode is unknown. Use a new --run-name.")  # fmt: skip
        return
    if meta["mode"] != mode:
        raise SqlRunError(f"The run folder {folder.name} was started in mode {meta['mode']}, but "
                          f"this run is in mode {mode}. Dry and real results are never mixed in "
                          "one folder: use a new --run-name.")  # fmt: skip


def check_run_protocol(folder: Path, protocol: str) -> None:
    """Stop BEFORE anything is opened or written if the folder's marker names another protocol.
    Only the marker is read. A folder without a marker passes (a new run)."""
    meta = read_run_meta(folder)
    if meta is None or meta.get("protocol_version") == protocol:
        return
    stored = meta.get("protocol_version")
    raise SqlRunError(f"The run folder {Path(folder).name} cannot be resumed: protocol_version "
                      f"(started with {stored!r}, now {protocol!r}). Resume it with --protocol "
                      f"{stored}, or use a new --run-name.")  # fmt: skip


def redact(text: str, secrets=()) -> str:
    for secret in secrets:
        if isinstance(secret, str) and secret:
            text = text.replace(secret, REDACTED)
    for shape in KEY_SHAPES:
        text = shape.sub(REDACTED, text)
    return text


def build_run_meta(settings: SqlRunSettings, document: dict, prompt_hash: str) -> dict:
    """The marker written on the first start. Checks the values; holds no key and no URL."""
    if settings.mode not in RUN_MODES:
        raise SqlRunError(f"Unknown run mode: {settings.mode}")
    name, host = settings.model_name, settings.base_url_host
    if settings.mode == MODE_DRY and (name is not None or host is not None):
        raise SqlRunError("A dry run records no model name and no host.")
    if settings.mode == MODE_REAL and (name is None or host is None):
        raise SqlRunError("A real run must record the model name and the host.")
    if host is not None and not (isinstance(host, str) and HOST_SHAPE.match(host)):
        raise SqlRunError("base_url_host must be a host name only (no scheme, path, port or user).")
    if name is not None and not (isinstance(name, str) and 0 < len(name) <= MODEL_NAME_MAX_CHARS
                                 and name.isprintable()):  # fmt: skip
        raise SqlRunError("model_name must be a short printable text.")
    return {"base_url_host": host, "golden_sha256": document["questions_sha256"],
            "mode": settings.mode, "model_name": name,
            "protocol_version": protocol_of(settings),
            "system_prompt_sha256": prompt_hash}  # fmt: skip


def check_run_resume(folder: Path, expected: dict, secrets=()) -> None:
    """Stop BEFORE anything is written if the folder's marker differs in any META_KEYS value."""
    meta = read_run_meta(folder)
    if meta is None:
        return
    diffs = [key for key in META_KEYS if meta.get(key) != expected.get(key)]
    if diffs:
        details = "; ".join(f"{key} (started with {meta.get(key)!r}, now {expected.get(key)!r})"
                            for key in diffs)  # fmt: skip
        raise SqlRunError(redact(f"The run folder {Path(folder).name} cannot be resumed: "
                                 f"{details}. Use a new --run-name.", secrets))  # fmt: skip


def read_results(path: Path) -> dict:
    """{question id: its LATEST record} from results.jsonl (an unreadable line is skipped)."""
    latest = {}
    if not Path(path).exists():
        return latest
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
            latest[record["id"]] = record
        except (ValueError, KeyError, TypeError):
            continue
    return latest


def is_finished(record: dict, retry_errors: bool) -> bool:
    """Finished = has a record; with --retry-errors a provider_error record is not finished."""
    return not (retry_errors and record.get("end") == "provider_error")


class RunFiles:
    """Appends to the run files, with every secret and key-shaped text replaced first."""

    def __init__(self, folder: Path, secrets=()):
        self.folder = Path(folder)
        self.secrets = tuple(s for s in secrets if isinstance(s, str) and s)
        self.written = set()

    def _append(self, name: str, text: str) -> None:
        path = self.folder / name
        with path.open("a", encoding="utf-8") as handle:
            handle.write(redact(text, self.secrets) + "\n")
        self.written.add(path)

    def write_meta(self, meta: dict) -> None:
        """Write the marker once (mode "x": an existing marker is never overwritten)."""
        path = self.folder / META_FILE
        text = json.dumps(meta, sort_keys=True, ensure_ascii=True, indent=2)
        with path.open("x", encoding="utf-8") as handle:
            handle.write(redact(text, self.secrets) + "\n")
        self.written.add(path)

    def result(self, record: dict) -> None:
        self._append(RESULTS_FILE, json.dumps(record, sort_keys=True, ensure_ascii=True))

    def log(self, line: str) -> None:
        self._append(LOG_FILE, line)


# ---------------------------------------------------------------- the run


def select_questions(document: dict, limit) -> list:
    questions = list(document["questions"])
    if limit is None:
        return questions
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise SqlRunError("--limit must be a whole number of at least 1.")
    return questions[:limit]


def _check_numbers(settings: SqlRunSettings) -> None:
    if settings.budget < 0 or settings.pause_seconds < 0:
        raise SqlRunError("--budget and --pause-seconds must not be negative.")


def system_prompt_for(conn) -> tuple:
    """(the assembled system prompt, its sha256), with the schema read from the sandbox."""
    prompt = sql_runner.build_system_prompt(sandbox.describe_schema(conn))
    return prompt, sql_runner.prompt_sha256(prompt)


def run_experiment(settings: SqlRunSettings, llm_factory, provider_errors, timer, sleeper,
                   secrets=(), golden_path=GOLDEN_PATH, db_path=None, say=print,
                   run_sql=sandbox.run_query) -> dict:  # fmt: skip
    """Run (or resume) one free-form SQL run. Returns a summary dict; never asks the real date."""
    document = scoring.load_golden(golden_path)  # stops if the frozen file was changed
    if document["demo_now"] != config.DEMO_NOW.isoformat(timespec="seconds"):
        raise SqlRunError("The golden file was built for a different pretend date.")
    _check_numbers(settings)
    protocol = protocol_of(settings)
    folder = run_dir_for(settings.runs_root, settings.run_name)
    selected = select_questions(document, settings.limit)
    check_run_mode(folder, settings.mode)  # nothing opened or written before this check
    check_run_protocol(folder, protocol)  # the same: only the marker is read
    conn = sandbox.open_sandbox(db_path)  # read-only; one connection for the whole run
    try:
        prompt, prompt_hash = system_prompt_for(conn)
        meta = build_run_meta(settings, document, prompt_hash)
        check_run_resume(folder, meta, secrets)
        folder.mkdir(parents=True, exist_ok=True)
        files = RunFiles(folder, secrets)
        if read_run_meta(folder) is None:
            files.write_meta(meta)
        return _run_loop(settings, selected, folder, files, conn, prompt, llm_factory,
                         tuple(provider_errors), timer, sleeper, say, run_sql)  # fmt: skip
    finally:
        conn.close()


def _run_loop(settings, selected, folder, files, conn, prompt, llm_factory, provider_errors,
              timer, sleeper, say, run_sql) -> dict:  # fmt: skip
    done = read_results(folder / RESULTS_FILE)
    todo = [q for q in selected
            if not (q["id"] in done and is_finished(done[q["id"]], settings.retry_errors))]  # fmt: skip
    calls, errors_in_a_row, finished, stop = 0, 0, 0, ALL_DONE_TEXT
    files.log(f"start: {len(todo)} of {len(selected)} selected questions to run, "
              f"budget {settings.budget}")  # fmt: skip
    for position, question in enumerate(todo):
        if calls + sql_runner.MAX_MODEL_CALLS > settings.budget:
            stop = f"budget reached ({calls} of {settings.budget} model calls used)"
            break
        if position > 0:
            sleeper(settings.pause_seconds)
        record = sql_runner.run_question(question, llm_factory(question), conn, prompt,
                                         provider_errors, timer, run_sql,
                                         protocol_of(settings))  # fmt: skip
        files.result(record)  # written right away: Ctrl+C after this keeps the question
        calls += record["model_calls"]
        finished += 1
        files.log(f"{record['id']} {record['failure_type']} calls={record['model_calls']} "
                  f"seconds={record['seconds']}")  # fmt: skip
        say(f"{record['id']}: {record['failure_type']} (model calls {record['model_calls']})")
        if record["end"] == "provider_error":
            errors_in_a_row += 1
            if errors_in_a_row >= PROVIDER_ERRORS_IN_A_ROW_STOP:
                stop = PROVIDER_STOP_TEXT
                break
        else:
            errors_in_a_row = 0
    latest = read_results(folder / RESULTS_FILE)
    remaining = [q["id"] for q in selected
                 if not (q["id"] in latest and is_finished(latest[q["id"]],
                                                           settings.retry_errors))]  # fmt: skip
    files.log(f"stop: {stop}; {len(remaining)} questions remain")
    say(f"Stopped: {stop}. Questions finished now: {finished}; model calls used now: {calls}; "
        f"questions remaining: {len(remaining)}.")  # fmt: skip
    return {"run_dir": folder, "mode": settings.mode, "finished": finished, "calls": calls,
            "stop": stop, "remaining": remaining, "written": sorted(files.written)}  # fmt: skip


# ---------------------------------------------------------------- where a run's report goes


def report_target(file_name: str, mode: str, reports_dir=None) -> Path:
    """Where a report goes. A dry-run report goes to data/eval/dry_reports, NEVER under reports/;
    a real one goes to reports/ (reports_dir replaces reports/ in tests, real mode only)."""
    if mode == MODE_DRY:
        folder = DRY_REPORTS_DIR.resolve()
        if _is_inside(folder, config.REPORTS_DIR.resolve()):
            raise SqlRunError("A dry-run report is never written under reports/.")
        return folder / file_name
    if mode == MODE_REAL:
        return Path(reports_dir or config.REPORTS_DIR) / file_name
    raise SqlRunError("run mode unknown; cannot write a report")
