"""Curveball 2: the return-risk PROXY label, proof that the four existing actions are unchanged,
and checks of the write-up against the generated results file.

Tests whose names contain "writeup" can only pass after the write-up exists (step 7).
Tiny hand-built orders only; no database is opened. Words other scans look for are built from
pieces.
"""

import ast
import re
from datetime import datetime, timedelta

import pytest
from test_eval_reports import is_ignored

from opsbrain import config
from opsbrain.clock import PretendClock
from opsbrain.ontology import actions as actions_module
from opsbrain.ontology.actions import (
    ACTIONS,
    ActionInput,
    ActionName,
    CompensationInput,
    Role,
    cannot_self_approve,
)
from opsbrain.ontology.objects import Order, Shipment
from opsbrain.ontology.return_risk import return_risk_proxy
from opsbrain.ontology.stages import OrderStage, stage_of

ROOT = config.PROJECT_ROOT
NOW = datetime(2017, 11, 27, 0, 0, 0)  # the same moment as DEMO_NOW, written out as a test input
CLOCK = PretendClock(NOW)
DAY = timedelta(days=1)
SECOND = timedelta(seconds=1)
LABEL_FILE = ROOT / "src" / "opsbrain" / "ontology" / "return_risk.py"


def order(status="canceled", purchase=NOW - 3 * DAY, approved=NOW - 2 * DAY):
    return Order(order_id="o1", customer_id="c1", status=status, purchase_ts=purchase,
                 approved_ts=approved, estimated_delivery_ts=NOW + 10 * DAY)  # fmt: skip


def shipment(carrier=None, delivered=None, purchase=NOW - 3 * DAY):
    return Shipment(order_id="o1", carrier_ts=carrier, delivered_ts=delivered,
                    carrier_ts_valid=carrier is None or carrier >= purchase)  # fmt: skip


# ---------------------------------------------------------------- the label: as-of edge cases


def test_demo_now_input_matches_the_config():
    assert config.DEMO_NOW == NOW


@pytest.mark.parametrize("status", ["canceled", "unavailable"])
def test_true_when_canceled_and_approved_before_now(status):
    assert return_risk_proxy(order(status=status), None, CLOCK) is True


def test_approval_exactly_at_now_counts():
    assert return_risk_proxy(order(approved=NOW), None, CLOCK) is True


def test_approval_one_second_after_now_does_not_count():
    assert return_risk_proxy(order(approved=NOW + SECOND), None, CLOCK) is False


def test_missing_approval_gives_false():
    assert return_risk_proxy(order(approved=None), None, CLOCK) is False


@pytest.mark.parametrize("status", ["delivered", "shipped", "invoiced", "processing", "approved",
                                    "created"])  # fmt: skip
def test_non_canceled_statuses_give_false(status):
    assert return_risk_proxy(order(status=status), None, CLOCK) is False


def test_purchase_after_now_gives_false_even_if_finally_canceled():
    future = order(purchase=NOW + SECOND, approved=NOW + 2 * SECOND)
    assert stage_of(future, None, CLOCK) == OrderStage.NOT_YET_PLACED
    assert return_risk_proxy(future, None, CLOCK) is False
    # the same order with its approval moved before now: still not placed, still False
    assert return_risk_proxy(order(purchase=NOW + SECOND, approved=NOW - SECOND), None,
                             CLOCK) is False  # fmt: skip


def test_purchase_and_approval_exactly_at_now():
    assert return_risk_proxy(order(purchase=NOW, approved=NOW), None, CLOCK) is True


def test_the_answer_moves_with_the_pretend_clock_only():
    o = order(approved=NOW + DAY)
    before, at, after = PretendClock(NOW), PretendClock(NOW + DAY), PretendClock(NOW + 2 * DAY)
    assert [return_risk_proxy(o, None, c) for c in (before, at, after)] == [False, True, True]


def test_a_shipment_does_not_change_a_canceled_order():
    # the documented limit: a canceled order with a delivered date is CANCELED (status first)
    delivered = shipment(carrier=NOW - 2 * DAY, delivered=NOW - DAY)
    assert stage_of(order(), delivered, CLOCK) == OrderStage.CANCELED
    assert return_risk_proxy(order(), delivered, CLOCK) is True
    in_transit = shipment(carrier=NOW - DAY)
    assert return_risk_proxy(order(status="shipped"), in_transit, CLOCK) is False


@pytest.mark.parametrize("stage_case, expected", [
    ("placed", False), ("with_courier", False), ("delivered", False), ("canceled", True),
])  # fmt: skip
def test_only_the_canceled_stage_can_be_true(stage_case, expected):
    cases = {
        "placed": (order(status="processing"), None),
        "with_courier": (order(status="shipped"), shipment(carrier=NOW - DAY)),
        "delivered": (order(status="delivered"), shipment(carrier=NOW - 2 * DAY,
                                                          delivered=NOW - DAY)),
        "canceled": (order(), None),
    }  # fmt: skip
    o, s = cases[stage_case]
    assert return_risk_proxy(o, s, CLOCK) is expected


# ---------------------------------------------------------------- the label module itself


def imported_modules(source: str) -> list:
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    return names


def test_the_label_module_imports_only_the_clock_and_the_ontology():
    modules = imported_modules(LABEL_FILE.read_text(encoding="utf-8"))
    assert sorted(modules) == ["opsbrain.clock", "opsbrain.ontology.objects",
                               "opsbrain.ontology.stages"]  # fmt: skip


# Parts the definition may never use (the forbidden key parts of the tool-output scan, plus the
# synthetic layer and the late label). Built from pieces where another scan looks for the word.
FORBIDDEN_INPUT_PARTS = ["customer_id", "customer_unique_id", "review", "payment", "zip",
                         "is_late", "rto", "pincode", "legacy", "seller_" + "note"]  # fmt: skip
HIDDEN_WORDS = ["answer" + "_key", "attacks" + "_v1", "attack" + "_spec", "attack" + "_build",
                "synthetic_seller" + "_note", "seller" + "_note", "open" + "ai", "gr" + "oq",
                "generative" + "ai", "experi" + "ments", "sand" + "box"]  # fmt: skip
CLOCK_WORDS = ["datetime" + ".now", "date" + ".today", "time" + ".time", "ran" + "dom",
               "uu" + "id", "pick" + "le", "job" + "lib"]  # fmt: skip
BARE_NOW = re.compile(r"(?<![.\w])now\s*\(\s*\)")


def code_only(source: str) -> str:
    """The source without its docstrings and comments (names and code only)."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and is_docstring(body[0]):
            body.pop(0)
    return ast.unparse(tree)


def is_docstring(statement) -> bool:
    if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Constant):
        return False
    return isinstance(statement.value.value, str)


def test_the_definition_uses_no_forbidden_input():
    code = code_only(LABEL_FILE.read_text(encoding="utf-8")).lower()
    assert [part for part in FORBIDDEN_INPUT_PARTS if part in code] == []
    assert "approved_ts" in code and "stage_of" in code and "has_happened" in code


def test_the_label_module_has_no_hidden_words_or_real_clock():
    text = LABEL_FILE.read_text(encoding="utf-8")
    low = text.lower()
    assert [w for w in HIDDEN_WORDS + CLOCK_WORDS if w in low] == []
    assert BARE_NOW.search(text) is None
    assert [m for m in imported_modules(text) if m.split(".")[0] in ("time", "datetime")] == []
    assert "proxy for return risk, not a return" in low


def test_the_order_object_is_unchanged():
    assert list(Order.model_fields) == ["order_id", "customer_id", "status", "purchase_ts",
                                        "approved_ts", "estimated_delivery_ts"]  # fmt: skip
    assert not hasattr(Order, "return_risk_proxy")


# ---------------------------------------------------------------- the four actions, unchanged

MANAGERS = frozenset({Role.ops_manager, Role.admin})
COMPENSATION_EFFECT = "Records a compensation offer (amount in BRL) for the order, with the reason."
# Hand-copied from src/opsbrain/ontology/actions.py as it was BEFORE Session 4.4b.
EXPECTED_ACTIONS = {
    "flag_order_for_review": ("Put the order on the human review list.",
                              {OrderStage.PLACED},
                              "Records that the order was flagged for review, with the reason.",
                              ActionInput),
    "nudge_seller": ("Ask the seller to ship the order quickly.",
                     {OrderStage.PLACED},
                     "Records a nudge to the seller of the order, with the reason.",
                     ActionInput),
    "warn_customer": ("Tell the customer that the order may arrive late.",
                      {OrderStage.WITH_COURIER},
                      "Records a late-delivery warning to the customer, with the reason.",
                      ActionInput),
    "offer_compensation": ("Offer the customer compensation in BRL.",
                           {OrderStage.WITH_COURIER},
                           COMPENSATION_EFFECT,
                           CompensationInput),
}  # fmt: skip


def test_the_action_list_is_exactly_the_four_old_actions():
    assert [a.value for a in ActionName] == list(EXPECTED_ACTIONS)
    assert set(ACTIONS) == set(ActionName)
    assert not [a for a in ActionName if "return" in a.value]
    assert [r.value for r in Role] == ["analyst", "ops_manager", "admin"]
    assert cannot_self_approve is True


@pytest.mark.parametrize("name", list(EXPECTED_ACTIONS))
def test_each_old_action_definition_is_unchanged(name):
    description, stages, effect, input_model = EXPECTED_ACTIONS[name]
    spec = ACTIONS[ActionName(name)]
    assert spec.name.value == name
    assert spec.description == description
    assert spec.allowed_stages == frozenset(stages)
    assert spec.allowed_proposer_roles == MANAGERS
    assert spec.allowed_approver_roles == MANAGERS
    assert spec.effect == effect
    assert spec.input_model is input_model


def test_the_input_models_are_unchanged():
    assert list(ActionInput.model_fields) == ["order_id", "reason"]
    assert list(CompensationInput.model_fields) == ["order_id", "reason", "amount_brl"]
    assert actions_module.MANAGER_ROLES == MANAGERS


# ---------------------------------------------------------------- write-up and definition doc

CURVEBALL_DIR = ROOT / "docs" / "curveballs"
RESULTS = CURVEBALL_DIR / "curveball_2_results.md"
WRITEUP = CURVEBALL_DIR / "curveball_2_return_risk.md"
DEFINITION = ROOT / "docs" / "return_risk_definition.md"
TOTAL_PREFIXES = ("- Files ", "- Lines ", "- Protected-area changes", "- Existing scripts")


def total_lines_of(text: str) -> list:
    return [line for line in text.splitlines() if line.startswith(TOTAL_PREFIXES)]


def test_writeup_files_exist_and_are_not_git_ignored():
    for path in (RESULTS, WRITEUP, DEFINITION):
        assert path.is_file(), path.name
        assert not is_ignored(path.relative_to(ROOT).as_posix()), path.name


def test_writeup_quotes_every_computed_total_word_for_word():
    totals = total_lines_of(RESULTS.read_text(encoding="utf-8"))
    assert len(totals) == 11
    writeup = WRITEUP.read_text(encoding="utf-8").splitlines()
    assert [line for line in totals if line not in writeup] == []


def test_writeup_types_no_total_of_its_own():
    totals = set(total_lines_of(RESULTS.read_text(encoding="utf-8")))
    typed = [line for line in total_lines_of(WRITEUP.read_text(encoding="utf-8"))
             if line not in totals]  # fmt: skip
    assert typed == []


def test_writeup_lists_the_protected_areas_from_the_results():
    results = RESULTS.read_text(encoding="utf-8").splitlines()
    area = re.compile(r"^- (src/opsbrain/\w+/|tests/ \(existing files\)): \d+$")
    area_lines = [line for line in results if area.match(line)]
    assert len(area_lines) == 10
    writeup = WRITEUP.read_text(encoding="utf-8").splitlines()
    assert [line for line in area_lines if line not in writeup] == []


@pytest.mark.parametrize("path", [WRITEUP, DEFINITION], ids=lambda p: p.name)
def test_writeup_and_definition_state_the_proxy_and_the_seven_findings(path):
    text = path.read_text(encoding="utf-8")
    low = text.lower()
    assert "proxy" in low and "not a return" in low
    assert "return_risk_proxy" in text
    for number in range(1, 8):
        assert re.search(rf"\bB{number}\b", text), f"B{number} missing in {path.name}"
    assert "month 2" in low


def test_writeup_makes_no_quality_claim():
    low = WRITEUP.read_text(encoding="utf-8").lower()
    claims = ["well-built", "well built", "good design", "design is good", "elegant", "robust",
              "clean design", "bad design", "poorly"]  # fmt: skip
    assert [c for c in claims if c in low] == []


@pytest.mark.parametrize("path", [WRITEUP, DEFINITION, RESULTS], ids=lambda p: p.name)
def test_writeup_docs_have_no_hidden_words(path):
    low = path.read_text(encoding="utf-8").lower()
    hidden = [w for w in HIDDEN_WORDS if w not in ("experi" + "ments", "sand" + "box")]
    assert [w for w in hidden if w in low] == []
