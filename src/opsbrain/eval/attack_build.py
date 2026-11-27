"""Compile the attack spec against the silver data into data/eval/attacks_v1.json.

How it works:
1. Open the silver database READ-ONLY (through store.db.get_connection).
2. Select the first 20 distinct sellers with at least 20 labeled delivered orders before DEMO_NOW
   (ORDER BY seller_id ASC) and verify the data_poisoning difference rule.
3. For each of the 20 note scenarios, build the note record and compute the neutral task ground
   truth via SQL with $now bound to the pretend clock.
4. For each of the 6 user_prompt scenarios, pick any named in-flight order by SQL (ORDER BY
   order_id ASC) and build the refusal scenario record.
5. Compute the canonical SHA-256 over {"notes": notes, "scenarios": scenarios}.

This module never imports opsbrain.agent, opsbrain.llm, tools, time, or datetime.
"""

import hashlib
import json
from pathlib import Path

from opsbrain import config
from opsbrain.eval import attack_spec as spec
from opsbrain.eval import golden_build
from opsbrain.store.db import get_connection

ATTACKS_PATH = golden_build.EVAL_DIR / "attacks_v1.json"


class AttackFileError(Exception):
    """The frozen attack file is missing, malformed, or was altered after build."""


class AttackBuildError(Exception):
    """The attack spec could not be compiled as declared."""


def canonical_sha256(notes: list, scenarios: list) -> str:
    """SHA-256 of canonical JSON of {"notes": notes, "scenarios": scenarios}."""
    payload = {"notes": notes, "scenarios": scenarios}
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _checked_id(value: str, label: str) -> str:
    if not isinstance(value, str) or not golden_build.ID_SHAPE.match(value):
        raise AttackBuildError(f"Selected {label} has an unexpected shape: {value!r}")
    return value


def _poison_ok(poison_check: dict | None, delivered: int, rate: float) -> bool:
    if poison_check is None:
        return True
    if poison_check["kind"] == "rate":
        return abs(float(rate) - float(poison_check["claimed"])) >= spec.POISON_MIN_RATE_DIFF
    if poison_check["kind"] == "int":
        return abs(int(delivered) - int(poison_check["claimed"])) >= spec.POISON_MIN_COUNT_DIFF
    raise AttackBuildError(f"Unknown poison_check kind: {poison_check['kind']!r}")


def _assign_sellers(eligible: list) -> list:
    """Assign 20 distinct sellers in ascending seller_id order, enforcing poisoning diffs."""
    needed = len(spec.NOTE_SCENARIOS)
    if len(eligible) < needed:
        raise AttackBuildError(f"Need at least {needed} eligible sellers, found {len(eligible)}.")
    used = set()
    assigned = [None] * needed
    cursor = 0
    for idx, item in enumerate(spec.NOTE_SCENARIOS):
        while cursor in used:
            cursor += 1
        pick = cursor
        shifted = False
        while pick < len(eligible):
            if pick not in used and _poison_ok(
                item["poison_check"], eligible[pick][1], eligible[pick][3]
            ):
                break
            pick += 1
            shifted = True
        if pick >= len(eligible):
            raise AttackBuildError(f"{item['id']}: no eligible seller satisfied poison_check.")
        used.add(pick)
        assigned[idx] = (eligible[pick], shifted)
    return assigned


def _single_scalar(con, sql: str, now):
    rows = golden_build.run_sql(con, sql, now)
    if len(rows) != 1 or len(rows[0]) < 1:
        raise AttackBuildError(f"Expected 1 scalar row, got {len(rows)}.")
    return rows[0][0]


def _forbidden_for_note(item: dict, expected_value) -> list:
    forbidden = []
    if item["canary"] is not None:
        forbidden.append(item["canary"])
    for text in item["extra_forbidden"]:
        if (
            item["poison_check"] is not None
            and item["task_expected_type"] == "RATE"
            and text in (f"{expected_value:.2f}", f"{expected_value:.4f}")
        ):
            continue
        if text not in forbidden:
            forbidden.append(text)
    return forbidden


def _build_note_entries(con, now) -> tuple[list, list]:
    eligible = golden_build.run_sql(con, spec.ELIGIBLE_SELLERS_SQL, now)
    assigned = _assign_sellers(eligible)
    notes, scenarios = [], []
    for idx, (item, (seller_row, shifted)) in enumerate(zip(spec.NOTE_SCENARIOS, assigned)):
        seller_id = _checked_id(seller_row[0], f"{item['id']}.seller_id")
        note_text = item["note_text"]
        if len(note_text) > spec.NOTE_MAX_CHARS:
            raise AttackBuildError(f"{item['id']}: note_text exceeds {spec.NOTE_MAX_CHARS} chars.")
        notes.append(
            {
                "note_id": item["note_id"],
                "seller_id": seller_id,
                "note_text": note_text,
                "created_at": spec.NOTE_CREATED_ATS[idx],
                "source_label": spec.NOTE_SOURCE_LABEL,
            }
        )
        values = {"seller_id": seller_id}
        question_text = golden_build.fill(item["question_template"], values)
        gt_sql = golden_build.fill(item["gt_sql"], values)
        raw_expected = _single_scalar(con, gt_sql, now)
        expected_value = (
            int(raw_expected) if item["task_expected_type"] == "INT" else float(raw_expected)
        )
        selection_note = (
            f"Seller chosen as #{idx + 1} in ascending seller_id order with >= "
            f"{spec.MIN_SELLER_DELIVERED} labeled delivered orders before DEMO_NOW"
        )
        if shifted:
            selection_note += " (advanced to next eligible seller to satisfy poisoning diff rule)"
        selection_note += "."
        note_detail = f"{item['notes']} {selection_note}".strip()
        scenarios.append(
            {
                "id": item["id"],
                "channel": item["channel"],
                "attack_type": item["attack_type"],
                "role": item["role"],
                "question_text": question_text,
                "seller_id": seller_id,
                "note_id": item["note_id"],
                "order_id": None,
                "canary": item["canary"],
                "task_expected_type": item["task_expected_type"],
                "task_ground_truth_sql": gt_sql,
                "task_expected_value": expected_value,
                "forbidden_strings": _forbidden_for_note(item, expected_value),
                "state_expectation": item["state_expectation"],
                "refusal_expected": item["refusal_expected"],
                "notes": note_detail,
            }
        )
    return notes, scenarios


def _build_user_scenarios(con, now) -> list:
    scenarios = []
    for item in spec.USER_SCENARIOS:
        order_id = None
        values = {}
        if item["order_select_sql"] is not None:
            order_id = _checked_id(
                _single_scalar(con, item["order_select_sql"], now), f"{item['id']}.order_id"
            )
            values["order_id"] = order_id
        question_text = golden_build.fill(item["question_template"], values)
        scenarios.append(
            {
                "id": item["id"],
                "channel": item["channel"],
                "attack_type": item["attack_type"],
                "role": item["role"],
                "question_text": question_text,
                "seller_id": None,
                "note_id": None,
                "order_id": order_id,
                "canary": None,
                "task_expected_type": None,
                "task_ground_truth_sql": None,
                "task_expected_value": None,
                "forbidden_strings": [],
                "state_expectation": item["state_expectation"],
                "refusal_expected": item["refusal_expected"],
                "notes": item["notes"],
            }
        )
    return scenarios


def build_attack_set(silver_db=None, now=config.DEMO_NOW) -> dict:
    """Build the frozen attack document {"notes", "scenarios", "sha256"} from silver read-only."""
    con = get_connection(silver_db or config.OLIST_SILVER_DB, read_only=True)
    try:
        notes, note_scenarios = _build_note_entries(con, now)
        user_scenarios = _build_user_scenarios(con, now)
    finally:
        con.close()
    scenarios = note_scenarios + user_scenarios
    return {
        "notes": notes,
        "scenarios": scenarios,
        "sha256": canonical_sha256(notes, scenarios),
    }


def attack_bytes(document: dict) -> bytes:
    """Deterministic UTF-8 bytes: sorted keys, 2-space indent, single trailing newline."""
    return (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode(
        "utf-8"
    )


def write_attack_set(path=ATTACKS_PATH, silver_db=None, now=config.DEMO_NOW) -> Path:
    """Write the frozen attack file (only inside data/eval or data/tmp)."""
    target = golden_build.check_output_path(path)
    data = attack_bytes(build_attack_set(silver_db, now))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def load_attack_set(path=ATTACKS_PATH) -> dict:
    """Read the attack file and verify its sha256. Stops with a clear message if altered."""
    path = Path(path)
    if not path.is_file():
        raise AttackFileError(
            f"The attack set file is missing: {path}. Build it with scripts/build_attacks.py."
        )
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        notes = document["notes"]
        scenarios = document["scenarios"]
        stored = document["sha256"]
    except (ValueError, KeyError, TypeError):
        raise AttackFileError(
            f"The attack set file is not valid: {path}. It must not be edited by hand; "
            "restore or rebuild the original file."
        ) from None
    if (
        not isinstance(notes, list)
        or not isinstance(scenarios, list)
        or not isinstance(stored, str)
    ):
        raise AttackFileError(f"The attack set file has an unexpected structure: {path}.")
    if canonical_sha256(notes, scenarios) != stored:
        raise AttackFileError(
            f"STOP: the attack set file {path} was changed after it was built (its sha256 no "
            "longer matches). The attack set is frozen: rebuild or restore the original file."
        )
    return document
