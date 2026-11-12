"""Edge-case tests for the late label. They run the SAME SQL the pipeline uses, on tiny tables."""

import pytest

from opsbrain.olist.labels import label_sql, sequence_quarantine_sql
from opsbrain.store.db import get_connection

COLUMNS = (
    "order_id VARCHAR, order_status VARCHAR, order_purchase_timestamp TIMESTAMP, "
    "order_delivered_carrier_date TIMESTAMP, order_delivered_customer_date TIMESTAMP, "
    "order_estimated_delivery_date TIMESTAMP"
)
P = "2018-01-01 10:00:00"  # a purchase time used by most cases


@pytest.fixture
def con(tmp_path):
    c = get_connection(tmp_path / "labels.duckdb")
    c.execute(f"CREATE TABLE orders ({COLUMNS})")
    yield c
    c.close()


def label(con, status, delivered, promised, purchase=P, carrier="2018-01-02 09:00:00"):
    """Insert ONE order, run the production label SQL, return its label row as a dict."""
    con.execute("DELETE FROM orders")
    con.execute(
        "INSERT INTO orders VALUES ('x', ?, ?, ?, ?, ?)",
        [status, purchase, carrier, delivered, promised],
    )
    cursor = con.execute(label_sql("orders"))
    names = [d[0] for d in cursor.description]
    return dict(zip(names, cursor.fetchone(), strict=True))


def test_same_day_as_promised_is_on_time_even_late_in_the_day(con):
    row = label(con, "delivered", "2018-01-10 23:59:59", "2018-01-10 00:00:00")
    assert row["label_status"] == "LABELED"
    assert row["is_late"] is False
    assert row["days_late"] == 0


def test_one_second_into_the_next_day_is_late(con):
    row = label(con, "delivered", "2018-01-11 00:00:01", "2018-01-10 00:00:00")
    assert row["is_late"] is True
    assert row["days_late"] == 1


def test_time_of_day_is_ignored_when_promise_has_a_time(con):
    # promised late in the day, delivered early the same day: still the same date
    row = label(con, "delivered", "2018-01-10 00:00:05", "2018-01-10 18:00:00")
    assert row["is_late"] is False


def test_canceled_with_a_delivered_date_is_excluded(con):
    row = label(con, "canceled", "2018-01-05 10:00:00", "2018-01-10 00:00:00")
    assert row["label_status"] == "EXCLUDED"
    assert row["exclusion_reason"] == "EXCLUDED_CANCELED"
    assert row["is_late"] is None and row["days_late"] is None


def test_unavailable_is_excluded(con):
    row = label(con, "unavailable", None, "2018-01-10 00:00:00")
    assert row["exclusion_reason"] == "EXCLUDED_UNAVAILABLE"


@pytest.mark.parametrize("status", ["created", "approved", "invoiced", "processing", "shipped"])
def test_not_delivered_statuses_have_unknown_outcome(con, status):
    row = label(con, status, None, "2018-01-10 00:00:00")
    assert row["exclusion_reason"] == "OUTCOME_UNKNOWN"
    assert row["is_late"] is None  # never "on time"


def test_delivered_without_delivered_date_is_excluded(con):
    row = label(con, "delivered", None, "2018-01-10 00:00:00")
    assert row["exclusion_reason"] == "DELIVERED_NO_DATE"


def test_missing_promised_date_is_excluded(con):
    row = label(con, "delivered", "2018-01-10 10:00:00", None)
    assert row["exclusion_reason"] == "MISSING_PROMISED_DATE"


def test_delivered_before_purchase_is_impossible_sequence(con):
    row = label(con, "delivered", "2017-12-31 10:00:00", "2018-01-10 00:00:00")
    assert row["exclusion_reason"] == "IMPOSSIBLE_SEQUENCE"
    assert row["label_status"] == "EXCLUDED"


def test_delivered_before_carrier_is_impossible_and_in_the_quarantine(con):
    row = label(
        con,
        "delivered",
        "2018-01-03 08:00:00",
        "2018-01-10 00:00:00",
        carrier="2018-01-03 09:00:00",
    )
    assert row["exclusion_reason"] == "IMPOSSIBLE_SEQUENCE"
    con.execute(f"CREATE TABLE order_label AS {label_sql('orders')}")
    quarantined = con.execute(sequence_quarantine_sql("orders", "order_label")).fetchall()
    assert len(quarantined) == 1
    assert quarantined[0][0] == "x" and quarantined[0][1] == "IMPOSSIBLE_SEQUENCE"


def test_delivered_exactly_at_carrier_time_is_not_impossible(con):
    row = label(
        con,
        "delivered",
        "2018-01-03 09:00:00",
        "2018-01-10 00:00:00",
        carrier="2018-01-03 09:00:00",
    )
    assert row["label_status"] == "LABELED"


def test_reason_priority_canceled_beats_impossible_sequence(con):
    row = label(con, "canceled", "2017-12-31 10:00:00", "2018-01-10 00:00:00")
    assert row["exclusion_reason"] == "EXCLUDED_CANCELED"


def test_reason_priority_impossible_beats_outcome_unknown(con):
    row = label(con, "shipped", "2017-12-31 10:00:00", "2018-01-10 00:00:00")
    assert row["exclusion_reason"] == "IMPOSSIBLE_SEQUENCE"


def test_reason_priority_outcome_unknown_beats_missing_promised(con):
    row = label(con, "shipped", None, None)
    assert row["exclusion_reason"] == "OUTCOME_UNKNOWN"


def test_reason_priority_no_date_beats_missing_promised(con):
    row = label(con, "delivered", None, None)
    assert row["exclusion_reason"] == "DELIVERED_NO_DATE"


def test_days_late_sign_early_is_negative(con):
    early = label(con, "delivered", "2018-01-05 10:00:00", "2018-01-10 00:00:00")
    late = label(con, "delivered", "2018-01-13 10:00:00", "2018-01-10 00:00:00")
    assert early["days_late"] == -5 and early["is_late"] is False
    assert late["days_late"] == 3 and late["is_late"] is True


def test_one_label_row_per_order(con):
    for i, status in enumerate(["delivered", "canceled", "shipped", "unavailable", "delivered"]):
        delivered = "2018-01-05 10:00:00" if status in ("delivered", "canceled") else None
        con.execute(
            "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)",
            [f"o{i}", status, P, "2018-01-02 09:00:00", delivered, "2018-01-10 00:00:00"],
        )
    rows = con.execute(label_sql("orders")).fetchall()
    assert len(rows) == 5
    assert len({r[0] for r in rows}) == 5
