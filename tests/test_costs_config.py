"""Cost settings: the loader, its checks, the data-derived missed-late cost and a source scan."""

import re
import tomllib
from datetime import datetime

import pytest
from pydantic import ValidationError

from opsbrain import config
from opsbrain.model import costs
from opsbrain.store.db import get_connection

CUT = datetime(2017, 11, 1)


def shipped_values() -> dict:
    with open(config.COSTS_CONFIG_PATH, "rb") as handle:
        return tomllib.load(handle)


@pytest.fixture
def toml_file():
    """Write a cost file in data/tmp (never the system temp folder) and delete it afterwards."""
    made = []

    def make(name: str, values: dict) -> str:
        lines = []
        for key, value in values.items():
            lines.append(f"{key} = {value!r}")
        path = config.TMP_DIR / f"test_costs_{name}.toml"
        config.TMP_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        made.append(path)
        return path

    yield make
    for path in made:
        if path.is_file():
            path.unlink()


# ---------------------------------------------------------------- the loader


def test_loader_accepts_the_shipped_file():
    loaded = costs.load_costs()
    assert loaded.capacity_n_default in loaded.capacity_n_values
    assert len(loaded.sensitivity_multipliers) == 3
    assert loaded.false_alarm_cost > 0 and loaded.unhappy_customer_cost > 0


@pytest.mark.parametrize("key", ["false_alarm_cost", "unhappy_customer_cost", "rescue_rate"])
@pytest.mark.parametrize("bad", [-1.0, 0.0])
def test_loader_rejects_negative_and_zero_numbers(toml_file, key, bad):
    values = {**shipped_values(), key: bad}
    with pytest.raises(ValidationError):
        costs.load_costs(toml_file("bad", values))


def test_loader_rejects_non_positive_list_items_and_integers(toml_file):
    for key, bad in [("capacity_n_values", [10, 0]), ("sensitivity_multipliers", [0.5, -1.0]),
                     ("unhappy_score_max", 0), ("capacity_n_default", -5)]:  # fmt: skip
        with pytest.raises(ValidationError):
            costs.load_costs(toml_file("bad2", {**shipped_values(), key: bad}))


def test_loader_rejects_missing_and_extra_keys(toml_file):
    values = shipped_values()
    missing = {k: v for k, v in values.items() if k != "false_alarm_cost"}
    with pytest.raises(ValidationError):
        costs.load_costs(toml_file("missing", missing))
    with pytest.raises(ValidationError):
        costs.load_costs(toml_file("extra", {**values, "surprise": 1.0}))


def test_a_different_path_changes_the_results(toml_file):
    """Doubling the false alarm cost doubles the odds p* / (1 - p*) threshold."""
    base = costs.load_costs()
    doubled = costs.load_costs(
        toml_file("double", {**shipped_values(), "false_alarm_cost": base.false_alarm_cost * 2})
    )
    assert doubled.false_alarm_cost == 2 * base.false_alarm_cost
    missed = 7.0
    p1 = costs.threshold_pstar(base.false_alarm_cost, missed)
    p2 = costs.threshold_pstar(doubled.false_alarm_cost, missed)
    assert p2 > p1
    assert (p2 / (1 - p2)) == pytest.approx(2 * (p1 / (1 - p1)))
    assert p1 == pytest.approx(base.false_alarm_cost / (base.false_alarm_cost + missed))


# ---------------------------------------------------------------- the derived missed-late cost


def build_fixture_db(path, orders, reviews):
    """A tiny silver with orders, order_label and order_reviews (the columns the SQL reads)."""
    con = get_connection(path)
    con.execute("CREATE TABLE orders (order_id VARCHAR, order_delivered_customer_date TIMESTAMP)")
    con.execute(
        "CREATE TABLE order_label (order_id VARCHAR, label_status VARCHAR, is_late BOOLEAN)"
    )
    con.execute(
        "CREATE TABLE order_reviews (review_id VARCHAR, order_id VARCHAR, review_score INTEGER, "
        "review_creation_date TIMESTAMP, review_answer_timestamp TIMESTAMP)"
    )
    for order_id, delivered, status, late in orders:
        con.execute(
            "INSERT INTO orders VALUES (?, ?)", [order_id, datetime.fromisoformat(delivered)]
        )
        con.execute("INSERT INTO order_label VALUES (?, ?, ?)", [order_id, status, late])
    for review_id, order_id, score, created, answered in reviews:
        con.execute("INSERT INTO order_reviews VALUES (?, ?, ?, ?, ?)",
                    [review_id, order_id, score, datetime.fromisoformat(created),
                     datetime.fromisoformat(answered)])  # fmt: skip
    return con


L, E = "LABELED", "EXCLUDED"
FIXTURE_ORDERS = [
    ("o1", "2017-06-01", L, True), ("o2", "2017-06-01", L, True), ("o3", "2017-06-01", L, True),
    ("o4", "2017-06-01", L, True), ("o5", "2017-06-01", L, True),  # o5 has no review
    ("p1", "2017-06-01", L, False), ("p2", "2017-06-01", L, False),
    ("p3", "2017-06-01", L, False), ("p4", "2017-06-01", L, False),
    ("x1", "2017-11-01 00:00:00", L, True),  # delivered exactly AT the cut: not before it
    ("x2", "2017-06-01", E, None),  # excluded from the labels
    ("x3", "2017-12-01", L, True),  # delivered after the cut
]  # fmt: skip
D = "2017-06-05 10:00:00"
FIXTURE_REVIEWS = [
    # o1: two reviews, the LATER creation date (score 1) wins over the earlier one (score 5)
    ("r1", "o1", 5, "2017-06-05", D), ("r2", "o1", 1, "2017-06-10", D),
    # o2: same creation date, the LATER answer time wins (score 2, not 4)
    ("r3", "o2", 4, "2017-06-05", "2017-06-12 08:00:00"),
    ("r4", "o2", 2, "2017-06-05", "2017-06-13 08:00:00"),
    # o3: everything equal, the SMALLEST review id wins ('a' with score 1, not 'b' with score 5)
    ("b", "o3", 5, "2017-06-05", D), ("a", "o3", 1, "2017-06-05", D),
    ("r5", "o4", 3, "2017-06-05", D),
    ("r6", "p1", 5, "2017-06-05", D), ("r7", "p2", 2, "2017-06-05", D),
    ("r8", "p3", 4, "2017-06-05", D), ("r9", "p4", 5, "2017-06-05", D),
    ("r10", "x1", 1, "2017-11-02", D), ("r11", "x2", 1, "2017-06-05", D),
    ("r12", "x3", 1, "2017-12-02", D),
]  # fmt: skip


def test_missed_late_cost_on_hand_computed_fixture(scratch):
    con = build_fixture_db(scratch.path("ground"), FIXTURE_ORDERS, FIXTURE_REVIEWS)
    try:
        g = costs.derive_grounding(con, costs.load_costs(), CUT)
    finally:
        con.close()
    assert g.n_labeled_before_cut == 9  # o1-o5 and p1-p4 only
    assert g.n_without_review == 1  # o5
    assert (g.n_late, g.n_on_time) == (4, 4)
    # late scores after the one-review rule: 1, 2, 1, 3  -> 3 of 4 are unhappy (score <= 2)
    assert g.unhappy_share_late == pytest.approx(0.75)
    assert g.mean_score_late == pytest.approx((1 + 2 + 1 + 3) / 4)
    # on-time scores 5, 2, 4, 5 -> 1 of 4 unhappy (the score 2 counts)
    assert g.unhappy_share_on_time == pytest.approx(0.25)
    assert g.mean_score_on_time == pytest.approx(4.0)
    assert g.delta == pytest.approx(0.5)
    unhappy_cost = costs.load_costs().unhappy_customer_cost
    assert g.missed_late_cost == pytest.approx(0.5 * unhappy_cost)
    assert g.cost_ratio == pytest.approx(g.missed_late_cost / costs.load_costs().false_alarm_cost)


def test_unhappy_threshold_is_respected(scratch):
    base = costs.load_costs()
    three = base.model_copy(update={"unhappy_score_max": 3})
    con = build_fixture_db(scratch.path("ground3"), FIXTURE_ORDERS, FIXTURE_REVIEWS)
    try:
        g = costs.derive_grounding(con, three, CUT)
    finally:
        con.close()
    assert g.unhappy_share_late == pytest.approx(1.0)  # the score 3 is now unhappy too
    assert g.unhappy_share_on_time == pytest.approx(0.25)
    assert g.delta == pytest.approx(0.75)


def test_non_positive_delta_raises(scratch):
    orders = [("a", "2017-06-01", L, True), ("b", "2017-06-01", L, False)]
    reviews = [("r1", "a", 5, "2017-06-05", D), ("r2", "b", 1, "2017-06-05", D)]
    con = build_fixture_db(scratch.path("neg"), orders, reviews)
    try:
        with pytest.raises(costs.NonPositiveDeltaError):
            costs.derive_grounding(con, costs.load_costs(), CUT)
    finally:
        con.close()


# ---------------------------------------------------------------- no cost number in src/

COST_NAMES = ["false_alarm_cost", "unhappy_customer_cost", "unhappy_score_max", "rescue_rate",
              "rescue_rates_shown", "sensitivity_multipliers", "capacity_n_values",
              "capacity_n_default"]  # fmt: skip


def test_no_default_cost_number_is_hard_coded_in_src():
    names = "|".join(COST_NAMES)
    pattern = re.compile(rf"\b({names})\b\s*(:\s*[\w\[\]| .]+)?=\s*[\[\d.-]")
    offenders = []
    for path in (config.PROJECT_ROOT / "src").rglob("*.py"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if pattern.search(line):
                offenders.append(f"{path.name}:{number}: {line.strip()}")
    assert offenders == []
