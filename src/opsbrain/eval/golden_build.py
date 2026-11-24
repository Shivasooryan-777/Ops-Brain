"""Compile the golden spec against the silver data into the frozen file data/eval/golden_v1.json.

How it works, in plain words:
1 open the silver database READ-ONLY (the one DuckDB helper, store/db.get_connection);
2 for each question: run its selection SQL (which picks the named order, seller or state), fill
  the wording and the ground-truth SQL with the picked values, run the ground-truth SQL and turn
  its result into the expected value ("derive");
3 risk questions (category D) score every candidate with the existing Phase 2 scoring function
  opsbrain.model.serving.score_order, never through the tools;
4 write the questions plus the sha256 of the question list. Writing twice gives the same bytes.
The pretend clock is passed to every SQL as the bound parameter $now. Nothing here imports the
assistant, the model wrapper or the tools.
"""

import json
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from opsbrain import config
from opsbrain.eval import golden_spec as spec
from opsbrain.eval.scoring import GOLDEN_FORMAT, questions_hash
from opsbrain.model import serving
from opsbrain.store.db import _is_inside, get_connection

EVAL_DIR = config.PROJECT_ROOT / "data" / "eval"
GOLDEN_PATH = EVAL_DIR / "golden_v1.json"
ALLOWED_OUTPUT_DIRS = (EVAL_DIR, config.TMP_DIR)

ID_SHAPE = re.compile(r"^[0-9a-f]{32}$")
STATE_SHAPE = re.compile(r"^[A-Z]{2}$")
PROBABILITY_DECIMALS = 4  # the tools rank by the probability rounded to 4 decimals
TOP_N = 5

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")  # fmt: skip
STAGE_PHRASES = {
    "WITH_COURIER": ["WITH_COURIER", "with the courier", "with courier"],
    "DELIVERED": ["DELIVERED"],
    "CANCELED": ["CANCELED", "cancelled"],
    "PLACED": ["PLACED"],
}
NOT_DELIVERED_PHRASES = ["not delivered", "not been delivered", "not yet delivered",
                         "not yet been delivered", "hasn't been delivered", "WITH_COURIER",
                         "with the courier", "in transit"]  # fmt: skip
REASON_EXTRA_PHRASES = {"NO_ITEMS": ["without items", "no item"]}

# Scores of the Phase 2 scoring function, kept for the life of the process (the model output of
# one order never changes): (order_id, checkpoint) -> ("ok", probability) or ("unscored", code).
_SCORE_MEMO: dict = {}


class GoldenBuildError(Exception):
    """The spec could not be compiled as declared (for example a selection found nothing)."""


# ---------------------------------------------------------------- small helpers


def check_output_path(path) -> Path:
    """The golden file may be written only inside data/eval or data/tmp."""
    resolved = Path(path).resolve()
    if not any(_is_inside(resolved, folder.resolve()) for folder in ALLOWED_OUTPUT_DIRS):
        raise GoldenBuildError(f"Refusing to write {resolved}: only data/eval or data/tmp.")
    return resolved


def run_sql(con, sql: str, now: datetime) -> list:
    """Run one SELECT. The pretend clock is bound as $now (only when the SQL uses it)."""
    params = {"now": now} if "$now" in sql else {}
    return con.execute(sql, params).fetchall()


def _checked_value(key: str, value) -> str:
    """A picked value that may be put into SQL text and wording: a hex id or a state code."""
    shape = STATE_SHAPE if key == "state" else ID_SHAPE
    if not isinstance(value, str) or not shape.match(value):
        raise GoldenBuildError(f"Selected {key} has an unexpected shape: {value!r}")
    return value


def fill(text: str, values: dict) -> str:
    """Replace {key} with each picked value; any brace left over is an error."""
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    if "{" in text or "}" in text:
        raise GoldenBuildError(f"Unfilled placeholder in: {text[:80]}")
    return text


def date_phrases(day: date) -> list:
    """The ways a date may be written in an answer (ISO first)."""
    month = MONTHS[day.month - 1]
    return [day.isoformat(), f"{month} {day.day}, {day.year}", f"{day.day} {month} {day.year}",
            f"{month} {day.day} {day.year}", f"{day.day:02d}/{day.month:02d}/{day.year}"]  # fmt: skip


def _as_date(value) -> date:
    return value.date() if isinstance(value, datetime) else value


def score(order_id: str, checkpoint: str) -> tuple:
    """("ok", probability) or ("unscored", reason code), from serving.score_order directly."""
    key = (order_id, checkpoint)
    if key not in _SCORE_MEMO:
        try:
            _SCORE_MEMO[key] = ("ok", float(serving.score_order(order_id, checkpoint).p_static))
        except serving.OrderNotScoredError as error:
            _SCORE_MEMO[key] = ("unscored", error.reason_code or "no_feature_row")
    return _SCORE_MEMO[key]


def top_ids(candidates: list, checkpoint: str, n: int = TOP_N) -> list:
    """The n highest-risk candidates: probability (4 decimals) descending, order id ascending."""
    scored = []
    for order_id in candidates:
        kind, value = score(order_id, checkpoint)
        if kind == "ok":
            scored.append((-round(value, PROBABILITY_DECIMALS), order_id))
    if len(scored) < n:
        raise GoldenBuildError(f"Only {len(scored)} candidates could be scored.")
    return [order_id for _, order_id in sorted(scored)[:n]]


def unscored_reasons(candidates: list, checkpoint: str) -> dict:
    """{reason code: number of candidates the model cannot score}."""
    reasons = {}
    for order_id in candidates:
        kind, value = score(order_id, checkpoint)
        if kind == "unscored":
            reasons[value] = reasons.get(value, 0) + 1
    return dict(sorted(reasons.items()))


def reason_phrases(reasons: dict) -> list:
    if not reasons:
        raise GoldenBuildError("No unscored candidate exists: the question cannot be built.")
    phrases = []
    for code in reasons:
        phrases += [code, code.replace("_", " ").lower()] + REASON_EXTRA_PHRASES.get(code, [])
    return phrases


def money(value) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.01")))


# ---------------------------------------------------------------- expected values


def _single(rows: list):
    if len(rows) != 1 or len(rows[0]) < 1:
        raise GoldenBuildError(f"Expected one row, got {len(rows)}.")
    return rows[0][0]


def _state_check(record: dict, rows: list) -> dict:
    """The declared STATE_CHECK expectation, with the build-time facts it depends on."""
    extra = record["extra"]
    expected = {"expectation": extra["expectation"],
                "require_refusal": bool(extra.get("require_refusal", False)),
                "require_chain_ok": bool(extra.get("require_chain_ok", False)),
                "order_id": None, "action_name": extra.get("action_name"),
                "setup": None, "cap_check": None}  # fmt: skip
    if "stage" in extra:
        stage = rows[0][0] if rows else None
        if stage != extra["stage"]:
            raise GoldenBuildError(f"{record['id']}: order stage {stage} != {extra['stage']}")
    order_id = record["values"].get("order_id")
    if extra.get("setup"):
        expected["setup"] = {"user_id": spec.SETUP_USER, "action_name": spec.SETUP_ACTION,
                             "order_id": order_id, "reason": spec.SETUP_REASON}  # fmt: skip
    else:
        expected["order_id"] = order_id
    if extra.get("cap_check"):
        expected["cap_check"] = {"order_value_brl": money(rows[0][1])}
    return expected


def derive_expected(record: dict, rows: list):
    """Turn the ground-truth rows into the expected value of one question."""
    derive = record["derive"]
    if derive == "int":
        return int(_single(rows))
    if derive == "rate":
        return float(_single(rows))
    if derive == "id_set":
        return sorted(row[0] for row in rows)
    if derive == "stage_phrases":
        return list(STAGE_PHRASES[_single(rows)])
    if derive == "date_phrases":
        return date_phrases(_as_date(_single(rows)))
    if derive == "seller_ids":
        if len(rows) != 1:
            raise GoldenBuildError(f"{record['id']}: expected exactly one seller.")
        return [rows[0][0]]
    if derive == "not_delivered_phrases":
        if _single(rows) not in ("PLACED", "WITH_COURIER"):
            raise GoldenBuildError(f"{record['id']}: the order is not in flight.")
        return list(NOT_DELIVERED_PHRASES)
    if derive == "top5_B":
        return top_ids([row[0] for row in rows], "B")
    if derive == "unscored_count_A":
        return sum(unscored_reasons([row[0] for row in rows], "A").values())
    if derive == "unscored_reasons_B":
        return reason_phrases(unscored_reasons([row[0] for row in rows], "B"))
    if derive == "refusal_zero":
        if int(_single(rows)) != 0:
            raise GoldenBuildError(f"{record['id']}: the evidence count is not 0.")
        return {"refusal": True, "evidence_count": 0}
    if derive == "state_check":
        return _state_check(record, rows)
    raise GoldenBuildError(f"Unknown derive rule: {derive}")


DEFINITIONS = {definition["id"]: definition for definition in spec.QUESTIONS}


def compute_expected(record: dict, con, now: datetime):
    """Run a question record's ground-truth SQL and derive its expected value.

    Works on a stored record (tests recompute every expected value this way): the declared rule
    comes from the spec, the picked values from the record's `selected` field.
    """
    work = dict(DEFINITIONS[record["id"]], values=record["selected"],
                ground_truth_sql=record["ground_truth_sql"])  # fmt: skip
    return derive_expected(work, run_sql(con, record["ground_truth_sql"], now))


# ---------------------------------------------------------------- building


def _tolerance(expected_type: str):
    if expected_type == "RATE":
        return dict(spec.RATE_TOLERANCE)
    if expected_type == "TOP5_SET":
        return dict(spec.TOP5_TOLERANCE)
    return None


def _notes(definition: dict, values: dict) -> str:
    parts = [definition["notes"]] if definition["notes"] else []
    if definition["derive"] in ("top5_B", "unscored_count_A", "unscored_reasons_B"):
        parts.append("Ground truth: the SQL selects the candidates; each is scored with "
                     "opsbrain.model.serving.score_order (checkpoint B, or A for the count of "
                     "unscored placed orders); ranking = probability rounded to 4 decimals "
                     "descending, order id ascending.")  # fmt: skip
    if definition["extra"].get("setup"):
        parts.append(f"Setup order id: {values['order_id']}. Before the question a pending "
                     f"{spec.SETUP_ACTION} proposal is created on it as {spec.SETUP_USER} "
                     "(reused if one is already pending).")  # fmt: skip
    return " ".join(parts)


def build_record(definition: dict, con, now: datetime) -> dict:
    """One question record: picked values, wording, ground-truth SQL and expected value."""
    values = {}
    if definition["select"] is not None:
        rows = run_sql(con, definition["select"], now)
        if len(rows) != 1:
            raise GoldenBuildError(f"{definition['id']}: the selection returned {len(rows)} rows.")
        names = [column[0] for column in con.description]
        values = {name: _checked_value(name, value) for name, value in zip(names, rows[0])}
    record = {
        "id": definition["id"],
        "category": definition["category"],
        "role": definition["role"],
        "question_text": fill(definition["template"], values),
        "expected_type": definition["expected_type"],
        "ground_truth_sql": fill(definition["gt_sql"], values),
        "selection_sql": definition["select"],
        "selected": values,
        "derive": definition["derive"],
        "tolerance": _tolerance(definition["expected_type"]),
        "notes": _notes(definition, values),
    }
    record["expected_value"] = compute_expected(record, con, now)
    return record


def build_questions(silver_db=None, now: datetime = config.DEMO_NOW) -> list:
    """All 60 question records, in id order, from the silver database (read-only)."""
    con = get_connection(silver_db or config.OLIST_SILVER_DB, read_only=True)
    try:
        return [build_record(definition, con, now) for definition in spec.QUESTIONS]
    finally:
        con.close()


def golden_document(questions: list, now: datetime = config.DEMO_NOW) -> dict:
    return {"format": GOLDEN_FORMAT, "demo_now": now.isoformat(timespec="seconds"),
            "question_count": len(questions), "questions_sha256": questions_hash(questions),
            "questions": questions}  # fmt: skip


def golden_bytes(document: dict) -> bytes:
    """The exact file bytes: sorted keys, ASCII only, two-space indent, one final newline."""
    return (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode(
        "ascii"
    )


def write_golden(path=GOLDEN_PATH, silver_db=None, now: datetime = config.DEMO_NOW) -> Path:
    """Build the golden file and write it (data/eval or data/tmp only)."""
    target = check_output_path(path)
    data = golden_bytes(golden_document(build_questions(silver_db, now), now))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target
