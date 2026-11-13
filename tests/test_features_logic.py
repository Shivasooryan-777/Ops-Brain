"""Feature logic on tiny hand-made databases. Every expected value is worked out by hand.

The scratch databases live in data/tmp and are deleted after each test.
"""

import pytest
from support_fixtures import item, make_silver, order

from opsbrain import config
from opsbrain.model.features import build_features
from opsbrain.model.settings import FEATURES_A, FEATURES_B, META_COLUMNS
from opsbrain.store.db import get_connection

# ---------------------------------------------------------------- shared small world

SELLERS = [
    {"seller_id": "S1", "seller_zip_code_prefix": "10000", "seller_state": "SP"},
    {"seller_id": "S2", "seller_zip_code_prefix": "20000", "seller_state": "RJ"},
    {"seller_id": "S3", "seller_zip_code_prefix": "30000", "seller_state": "BA"},
]
CUSTOMERS = [
    {"customer_id": "C1", "customer_zip_code_prefix": "20000", "customer_state": "RJ",
     "customer_region": "Southeast"},
    {"customer_id": "C2", "customer_zip_code_prefix": "10000", "customer_state": "SP",
     "customer_region": "Southeast"},
    {"customer_id": "C3", "customer_zip_code_prefix": "99999", "customer_state": "BA",
     "customer_region": "Northeast"},  # zip 99999 has no centroid
]  # fmt: skip
GEO = [  # zip 10000: median of (0,0,10) = 0 in both; zip 20000: (0, 1); 30000 has no row
    {"geolocation_zip_code_prefix": "10000", "geolocation_lat": 0.0, "geolocation_lng": 0.0},
    {"geolocation_zip_code_prefix": "10000", "geolocation_lat": 0.0, "geolocation_lng": 0.0},
    {"geolocation_zip_code_prefix": "10000", "geolocation_lat": 10.0, "geolocation_lng": 10.0},
    {"geolocation_zip_code_prefix": "20000", "geolocation_lat": 0.0, "geolocation_lng": 1.0},
    {"geolocation_zip_code_prefix": "30000", "geolocation_lat": 5.0, "geolocation_lng": 5.0},
]
PRODUCTS = [
    {"product_id": "P1", "product_category_name": "brinquedos",
     "product_category_name_english": "toys", "product_weight_g": 100.0,
     "product_length_cm": 10.0, "product_height_cm": 2.0, "product_width_cm": 5.0},
    {"product_id": "P2", "product_category_name": "cama", "product_category_name_english": None,
     "product_weight_g": 200.0, "product_length_cm": 4.0, "product_height_cm": 5.0,
     "product_width_cm": 10.0},
    {"product_id": "P3", "product_category_name": None, "product_category_name_english": None,
     "product_weight_g": None, "product_length_cm": 1.0, "product_height_cm": 1.0,
     "product_width_cm": 1.0},
]  # fmt: skip


def pay(oid, seq, kind, installments, value):
    return {"order_id": oid, "payment_sequential": seq, "payment_type": kind,
            "payment_installments": installments, "payment_value": value}  # fmt: skip


def build(scratch, orders, items, payments=(), products=PRODUCTS, customers=CUSTOMERS):
    """Make silver, run the production builder, return a read-only connection to the features."""
    silver = scratch.path("silver")
    features = scratch.path("features")
    make_silver(
        silver, orders=list(orders), order_items=list(items), order_payments=list(payments),
        products=products, customers=customers, sellers=SELLERS, geolocation=GEO,
    )  # fmt: skip
    if features.is_file():
        features.unlink()
    identity = build_features(silver, features)
    return get_connection(features, read_only=True), identity


def row(con, table, oid):
    """One feature row as a dict."""
    cur = con.execute(f"SELECT * FROM {table} WHERE order_id = ?", [oid])
    names = [d[0] for d in cur.description]
    values = cur.fetchone()
    assert values is not None, f"{oid} not in {table}"
    return dict(zip(names, values, strict=True))


# ---------------------------------------------------------------- static features


def test_static_features_by_hand(scratch):
    orders = [order("O1", "2017-03-06 14:30:00", "2017-03-16 00:00:00", customer="C1")]
    items = [
        item("O1", 1, "P1", "S1", "10.00", "2.00"),
        item("O1", 2, "P2", "S1", "30.00", "3.00"),
    ]
    payments = [pay("O1", 1, "credit_card", 3, "20.00"), pay("O1", 2, "boleto", 1, "25.00")]
    con, _ = build(scratch, orders, items, payments)
    try:
        r = row(con, "features_A", "O1")
    finally:
        con.close()
    assert r["purchase_dow"] == 1  # 2017-03-06 was a Monday
    assert r["purchase_hour"] == 14
    assert r["promised_days"] == 10  # 03-06 -> 03-16
    assert (r["n_items"], r["n_distinct_products"], r["n_sellers"]) == (2, 2, 1)
    assert r["total_price"] == pytest.approx(40.0)
    assert r["total_freight"] == pytest.approx(5.0)
    assert r["freight_ratio"] == pytest.approx(5.0 / 45.0)
    assert r["total_weight_g"] == pytest.approx(300.0)
    assert r["total_volume_cm3"] == pytest.approx(10 * 2 * 5 + 4 * 5 * 10)
    # the highest-priced item is P2 (30.00); it has no English name, so the Portuguese one is used
    assert r["main_category"] == "cama"
    assert (r["customer_state"], r["customer_region"], r["seller_state"]) == (
        "RJ",
        "Southeast",
        "SP",
    )
    assert r["same_state"] is False
    assert r["same_region"] is True  # RJ and SP are both Southeast
    assert r["distance_km"] == pytest.approx(111.19, abs=0.5)  # (0,0) to (0,1)
    # boleto 25.00 is larger than credit_card 20.00
    assert r["payment_type_main"] == "boleto"
    assert r["n_payment_methods"] == 2
    assert r["max_installments"] == 3
    # the feature table has exactly the META and A columns
    con = get_connection(scratch.path("features"), read_only=True)
    try:
        cols = [d[0] for d in con.execute("SELECT * FROM features_A").description]
    finally:
        con.close()
    assert cols == META_COLUMNS + FEATURES_A


def test_haversine_known_points_and_missing_centroid(scratch):
    orders = [
        order("D1", "2017-03-06 10:00:00", "2017-03-20", customer="C2"),  # zip 10000 -> (0,0)
        order("D2", "2017-03-06 10:00:00", "2017-03-20", customer="C3"),  # no centroid
    ]
    items = [item("D1", 1, "P1", "S2", "5.00", "1.00"), item("D2", 1, "P1", "S2", "5.00", "1.00")]
    con, _ = build(scratch, orders, items)
    try:
        d1, d2 = row(con, "features_A", "D1"), row(con, "features_A", "D2")
        n_centroids = con.execute("SELECT COUNT(*) FROM zip_centroid").fetchone()[0]
        median_lat = con.execute(
            "SELECT lat FROM zip_centroid WHERE zip_prefix = '10000'"
        ).fetchone()[0]
        n_points = con.execute(
            "SELECT n_points FROM zip_centroid WHERE zip_prefix = '10000'"
        ).fetchone()[0]
    finally:
        con.close()
    assert d1["distance_km"] == pytest.approx(111.19, abs=0.5)  # (0,0) to (0,1)
    assert d2["distance_km"] is None  # the customer zip has no centroid: NULL, not a wrong number
    assert n_centroids == 3  # one row per zip prefix
    assert median_lat == 0.0 and n_points == 3  # median of 0, 0, 10 is 0
    assert d1["same_state"] is False and d2["same_state"] is False
    assert d2["same_region"] is False  # Northeast vs Southeast


def test_freight_ratio_null_when_denominator_zero_and_missing_attributes(scratch):
    orders = [
        order("Z1", "2017-03-06 10:00:00", "2017-03-20"),
        order("Z2", "2017-03-06 10:00:00", "2017-03-20"),
    ]
    items = [
        item("Z1", 1, "P1", "S1", "0.00", "0.00"),
        item("Z2", 1, "P1", "S1", "5.00", "1.00"),
        item("Z2", 2, "P3", "S1", "4.00", "1.00"),  # P3 has no weight: the order total is NULL
    ]
    con, _ = build(scratch, orders, items)
    try:
        z1, z2 = row(con, "features_A", "Z1"), row(con, "features_A", "Z2")
    finally:
        con.close()
    assert z1["freight_ratio"] is None
    assert z1["total_weight_g"] == pytest.approx(100.0)
    assert z2["total_weight_g"] is None  # ANY missing item makes the total NULL (no imputation)
    assert z2["total_volume_cm3"] == pytest.approx(10 * 2 * 5 + 1)  # volumes are all present


def test_primary_seller_rules_and_main_category(scratch):
    orders = [order(o, "2017-03-06 10:00:00", "2017-03-20") for o in ("T1", "T2", "T3")]
    items = [
        # T1: S1 has the single highest item (10), but S2 has more in total (6 + 6 = 12)
        item("T1", 1, "P1", "S1", "10.00", "1.00"),
        item("T1", 2, "P2", "S2", "6.00", "1.00"),
        item("T1", 3, "P2", "S2", "6.00", "1.00"),
        # T2: exact tie 10 vs 10 -> the smaller seller_id wins (S1); the tied main category
        # comes from the smallest order_item_id (item 1 = P2 'cama')
        item("T2", 1, "P2", "S2", "10.00", "1.00"),
        item("T2", 2, "P1", "S1", "10.00", "1.00"),
        # T3: the product has no category at all
        item("T3", 1, "P3", "S3", "10.00", "1.00"),
        item("T3", 2, "P3", "S3", "2.00", "1.00"),
    ]
    con, _ = build(scratch, orders, items)
    try:
        t1, t2, t3 = (row(con, "features_A", o) for o in ("T1", "T2", "T3"))
    finally:
        con.close()
    assert t1["primary_seller_id"] == "S2"
    assert t1["n_sellers"] == 2 and t1["main_category"] == "toys"  # highest item: P1, English name
    assert t2["primary_seller_id"] == "S1"
    assert t2["main_category"] == "cama"
    assert t3["main_category"] == "unknown"  # no English name, no Portuguese name


def test_payment_tie_goes_alphabetical_and_no_payment_is_null(scratch):
    orders = [order(o, "2017-03-06 10:00:00", "2017-03-20") for o in ("Y1", "Y2")]
    items = [item("Y1", 1, "P1", "S1", "5.00", "1.00"), item("Y2", 1, "P1", "S1", "5.00", "1.00")]
    payments = [pay("Y1", 1, "voucher", 1, "10.00"), pay("Y1", 2, "boleto", 1, "10.00")]
    con, _ = build(scratch, orders, items, payments)
    try:
        y1, y2 = row(con, "features_A", "Y1"), row(con, "features_A", "Y2")
    finally:
        con.close()
    assert y1["payment_type_main"] == "boleto"  # tie 10.00 / 10.00 -> alphabetical
    assert y1["n_payment_methods"] == 2
    assert (y2["payment_type_main"], y2["n_payment_methods"], y2["max_installments"]) == (
        None, None, None,
    )  # fmt: skip


# ---------------------------------------------------------------- as-of seller history


def history_world():
    """Seller S1 with three delivered orders around the checkpoint of order X (06-01 12:00)."""
    orders = [
        # H1: delivered one second BEFORE X is purchased. Promised 05-29, delivered 06-01: 3 days late
        order("H1", "2017-05-01 10:00:00", "2017-05-29", carrier="2017-05-02 10:00:00",
              delivered="2017-06-01 11:59:59"),
        # H2: delivered EXACTLY when X is purchased. Promised 06-10: 9 days early
        order("H2", "2017-05-01 10:00:00", "2017-06-10", carrier="2017-05-02 10:00:00",
              delivered="2017-06-01 12:00:00"),
        # H3: delivered after X is purchased but before X reaches the carrier. 3 days early
        order("H3", "2017-05-01 10:00:00", "2017-06-05", carrier="2017-05-02 10:00:00",
              delivered="2017-06-02 10:00:00"),
        # X: the order we look at. Carrier hand-over on 06-03.
        order("X", "2017-06-01 12:00:00", "2017-06-20", carrier="2017-06-03 00:00:00",
              delivered="2017-06-09 10:00:00"),
    ]  # fmt: skip
    items = [item(o, 1, "P1", "S1", "10.00", "1.00") for o in ("H1", "H2", "H3", "X")]
    return orders, items


def test_as_of_strictness_at_checkpoint_a(scratch):
    orders, items = history_world()
    con, _ = build(scratch, orders, items)
    try:
        x = row(con, "features_A", "X")
    finally:
        con.close()
    # Only H1 (one second earlier) counts. H2 (exactly at the checkpoint) and H3 (later) do not.
    assert x["seller_n_prior"] == 1
    assert x["seller_prior_late_rate"] == pytest.approx(1.0)  # H1 was late
    assert x["seller_prior_mean_delay_days"] == pytest.approx(3.0)
    assert x["seller_has_history"] is True


def test_as_of_history_is_recomputed_at_checkpoint_b(scratch):
    orders, items = history_world()
    con, _ = build(scratch, orders, items)
    try:
        x = row(con, "features_B", "X")
    finally:
        con.close()
    # At the B time (06-03 00:00) H1, H2 and H3 have all been delivered.
    assert x["seller_n_prior"] == 3
    assert x["seller_prior_late_rate"] == pytest.approx(1 / 3)
    assert x["seller_prior_mean_delay_days"] == pytest.approx((3 - 9 - 3) / 3)


def test_ties_on_the_same_delivered_time_are_all_counted(scratch):
    orders = [
        order("U1", "2017-05-01 10:00:00", "2017-05-20", carrier="2017-05-02 10:00:00",
              delivered="2017-05-31 23:00:00"),
        order("U2", "2017-05-01 10:00:00", "2017-06-05", carrier="2017-05-02 10:00:00",
              delivered="2017-05-31 23:00:00"),  # same delivered time as U1
        order("X", "2017-06-01 12:00:00", "2017-06-20"),
    ]  # fmt: skip
    items = [item(o, 1, "P1", "S1", "10.00", "1.00") for o in ("U1", "U2", "X")]
    con, _ = build(scratch, orders, items)
    try:
        x = row(con, "features_A", "X")
    finally:
        con.close()
    assert x["seller_n_prior"] == 2
    assert x["seller_prior_late_rate"] == pytest.approx(0.5)  # U1 late (05-31 > 05-20), U2 not


def test_new_seller_has_null_rate_and_flag_false(scratch):
    orders, items = history_world()
    orders.append(order("N", "2017-06-01 12:00:00", "2017-06-20"))
    items.append(item("N", 1, "P1", "S3", "10.00", "1.00"))  # S3 has never delivered anything
    con, _ = build(scratch, orders, items)
    try:
        n = row(con, "features_A", "N")
    finally:
        con.close()
    assert n["seller_n_prior"] == 0
    assert n["seller_has_history"] is False
    assert n["seller_prior_late_rate"] is None
    assert n["seller_prior_mean_delay_days"] is None


def test_multi_seller_order_counts_for_both_sellers(scratch):
    orders = [
        order("M", "2017-05-01 10:00:00", "2017-05-10", carrier="2017-05-02 10:00:00",
              delivered="2017-05-20 10:00:00"),  # late
        order("A1", "2017-06-01 12:00:00", "2017-06-20"),
        order("A2", "2017-06-01 12:00:00", "2017-06-20"),
    ]  # fmt: skip
    items = [
        item("M", 1, "P1", "S1", "10.00", "1.00"),
        item("M", 2, "P1", "S2", "5.00", "1.00"),
        item("A1", 1, "P1", "S1", "10.00", "1.00"),
        item("A2", 1, "P1", "S2", "10.00", "1.00"),
    ]
    con, _ = build(scratch, orders, items)
    try:
        a1, a2 = row(con, "features_A", "A1"), row(con, "features_A", "A2")
    finally:
        con.close()
    for r in (a1, a2):  # the late outcome of M is attributed to EACH of its sellers
        assert r["seller_n_prior"] == 1
        assert r["seller_prior_late_rate"] == pytest.approx(1.0)


# ---------------------------------------------------------------- network window


def network_world(n_in_window):
    """History orders around the checkpoint of order Y (purchase 2017-09-30 00:00:00).

    The window is [2017-08-31 00:00:00, 2017-09-30 00:00:00).
    """
    orders, items = [], []

    def add(oid, delivered, late):
        promised = "2017-01-01" if late else "2017-12-31"
        orders.append(order(oid, "2017-07-01 10:00:00", promised, carrier="2017-07-02 10:00:00",
                            delivered=delivered))  # fmt: skip
        items.append(item(oid, 1, "P1", "S3", "1.00", "1.00"))

    add("edge_start", "2017-08-31 00:00:00", True)  # exactly at the window start: INCLUDED
    add("before_start", "2017-08-30 23:59:59", True)  # one second before the window: excluded
    add("at_end", "2017-09-30 00:00:00", True)  # exactly at the checkpoint: excluded
    for i in range(n_in_window - 1):
        add(f"mid{i}", "2017-09-10 12:00:00", i < 3)  # 3 late ones inside
    orders.append(order("Y", "2017-09-30 00:00:00", "2017-10-30"))
    items.append(item("Y", 1, "P1", "S1", "1.00", "1.00"))
    return orders, items


def test_network_window_boundaries_and_minimum_count(scratch):
    # 30 orders in the window: the edge one + 29 in the middle. Late: edge + 3 = 4.
    orders, items = network_world(30)
    con, _ = build(scratch, orders, items)
    try:
        y = row(con, "features_A", "Y")
    finally:
        con.close()
    assert y["network_recent_n_30d"] == 30
    assert y["network_recent_late_rate_30d"] == pytest.approx(4 / 30)


def test_network_rate_is_null_below_the_minimum(scratch):
    assert config.NETWORK_MIN_ORDERS == 30
    orders, items = network_world(29)  # 29 orders in the window: one below the minimum
    con, _ = build(scratch, orders, items)
    try:
        y = row(con, "features_A", "Y")
    finally:
        con.close()
    assert y["network_recent_n_30d"] == 29
    assert y["network_recent_late_rate_30d"] is None


# ---------------------------------------------------------------- exclusions and identity


def test_exclusion_reasons_priority_and_identity(scratch):
    orders = [
        order("E1", "2017-03-06 10:00:00", "2017-03-20"),  # no items, no carrier
        order("E2", "2017-03-06 10:00:00", "2017-03-20"),  # items, carrier missing
        order("E3", "2017-03-06 10:00:00", "2017-03-20", carrier="2017-03-05 10:00:00"),
        order("E4", "2017-03-06 10:00:00", "2017-03-20", carrier="2017-03-05 10:00:00"),  # no items
        order("E5", "2017-03-06 10:00:00", "2017-03-20", carrier="2017-03-06 10:00:00"),  # equal ok
    ]  # fmt: skip
    items = [item(o, 1, "P1", "S1", "5.00", "1.00") for o in ("E2", "E3", "E5")]
    con, identity = build(scratch, orders, items)
    try:
        reasons = dict(
            con.execute(
                "SELECT checkpoint || ':' || order_id, reason_code FROM feature_exclusions"
            ).fetchall()
        )
        a_ids = {r[0] for r in con.execute("SELECT order_id FROM features_A").fetchall()}
        b_ids = {r[0] for r in con.execute("SELECT order_id FROM features_B").fetchall()}
    finally:
        con.close()
    assert reasons == {
        "A:E1": "NO_ITEMS", "A:E4": "NO_ITEMS",
        "B:E1": "NO_ITEMS",  # NO_ITEMS comes before NOT_HANDED_OVER
        "B:E2": "NOT_HANDED_OVER",
        "B:E3": "CARRIER_BEFORE_PURCHASE",
        "B:E4": "NO_ITEMS",  # NO_ITEMS comes before CARRIER_BEFORE_PURCHASE
    }  # fmt: skip
    assert a_ids == {"E2", "E3", "E5"}
    assert b_ids == {"E5"}  # carrier exactly at purchase is allowed
    assert identity["A"] == {"silver_orders": 5, "feature_rows": 3, "exclusions": 2}
    assert identity["B"] == {"silver_orders": 5, "feature_rows": 1, "exclusions": 4}


# ---------------------------------------------------------------- checkpoint B features


def test_b_only_features_by_hand(scratch):
    orders = [
        order("B1", "2017-04-03 10:00:00", "2017-04-10", approved="2017-04-03 10:30:00",
              carrier="2017-04-05 10:00:00"),
        # B2: the approval is recorded AFTER the carrier hand-over -> approval_delay is NULL
        order("B2", "2017-04-03 10:00:00", "2017-04-10", approved="2017-04-06 00:00:00",
              carrier="2017-04-05 10:00:00"),
        # B3: no approval at all
        order("B3", "2017-04-03 10:00:00", "2017-04-10", carrier="2017-04-05 10:00:00"),
    ]  # fmt: skip
    items = []
    for oid in ("B1", "B2", "B3"):
        items.append(item(oid, 1, "P1", "S1", "5.00", "1.00", limit="2017-04-04 10:00:00"))
        items.append(item(oid, 2, "P1", "S1", "5.00", "1.00", limit="2017-04-05 22:00:00"))
    con, _ = build(scratch, orders, items)
    try:
        b1, b2, b3 = (row(con, "features_B", o) for o in ("B1", "B2", "B3"))
        cols = [d[0] for d in con.execute("SELECT * FROM features_B").description]
    finally:
        con.close()
    assert cols == META_COLUMNS + FEATURES_B
    assert b1["checkpoint_ts"].isoformat(" ") == "2017-04-05 10:00:00"
    assert b1["handover_delay_days"] == pytest.approx(2.0)  # 04-03 10:00 -> 04-05 10:00
    assert b1["approval_delay_hours"] == pytest.approx(0.5)
    # the LATEST shipping limit is 04-05 22:00; the carrier got it 12 hours earlier
    assert b1["handover_vs_limit_days"] == pytest.approx(-0.5)
    assert b1["remaining_days_to_promise"] == 5  # 04-05 -> 04-10
    assert b2["approval_delay_hours"] is None
    assert b3["approval_delay_hours"] is None
    # the static features are identical at A and B
    con = get_connection(scratch.path("features"), read_only=True)
    try:
        a1 = row(con, "features_A", "B1")
    finally:
        con.close()
    for name in ("promised_days", "n_items", "total_price", "same_state", "main_category"):
        assert a1[name] == b1[name]
