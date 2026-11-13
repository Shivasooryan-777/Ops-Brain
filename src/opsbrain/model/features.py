"""Feature builder for checkpoint A (order placed) and checkpoint B (handed to the carrier).

Everything is DuckDB SQL. The features are LABEL-FREE: no status, no is_late, no days_late and
no delivery time of the order itself. The only label-side data used is the HISTORY of OTHER
orders, and only orders delivered STRICTLY BEFORE the checkpoint time (the "no-peeking" rule 6.4).

The builder reads a silver database (read-only) and writes a features database. It never calls
the real clock: the checkpoint times come from the data itself.
"""

from pathlib import Path

from opsbrain import config
from opsbrain.clean.pipeline import check_output_path
from opsbrain.model.settings import FEATURES_A, FEATURES_B
from opsbrain.olist import regions
from opsbrain.store.db import attach_read_only, get_connection

EXCLUSION_REASONS_A = ["NO_ITEMS"]
EXCLUSION_REASONS_B = ["NO_ITEMS", "NOT_HANDED_OVER", "CARRIER_BEFORE_PURCHASE"]


class FeatureIdentityError(Exception):
    """silver orders != feature rows + exclusion rows for some checkpoint."""


# ---------------------------------------------------------------- step 1: zip centroids


def build_zip_centroid(con) -> None:
    """One row per zip prefix: MEDIAN latitude and longitude over the valid silver rows."""
    con.execute(
        """
        CREATE OR REPLACE TABLE zip_centroid AS
        SELECT geolocation_zip_code_prefix AS zip_prefix,
               median(geolocation_lat) AS lat,
               median(geolocation_lng) AS lng,
               COUNT(*) AS n_points
        FROM silver.geolocation
        GROUP BY 1
        ORDER BY 1
        """
    )


# ---------------------------------------------------------------- step 2: static facts per order


def _haversine_sql(lat1, lng1, lat2, lng2) -> str:
    """Great-circle distance in km between two points (SQL text; NULL if any input is NULL)."""
    a = (
        f"pow(sin(radians({lat2} - {lat1}) / 2), 2) + cos(radians({lat1})) * cos(radians({lat2})) "
        f"* pow(sin(radians({lng2} - {lng1}) / 2), 2)"
    )
    # least() ignores NULLs, so a missing input must be turned into NULL explicitly.
    missing = " OR ".join(f"{x} IS NULL" for x in (lat1, lng1, lat2, lng2))
    formula = f"2 * {config.EARTH_RADIUS_KM} * asin(sqrt(least(1.0, {a})))"
    return f"CASE WHEN {missing} THEN NULL ELSE {formula} END"


def _build_item_tables(con) -> None:
    """Temp tables with one row per item, and one row per order for the item-based facts."""
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE _item AS
        SELECT i.order_id, i.order_item_id, i.product_id, i.seller_id, i.shipping_limit_date,
               i.price, i.freight_value,
               p.product_weight_g AS weight_g,
               p.product_length_cm * p.product_height_cm * p.product_width_cm AS volume_cm3,
               COALESCE(p.product_category_name_english, p.product_category_name, 'unknown')
                   AS category
        FROM silver.order_items i
        LEFT JOIN silver.products p ON p.product_id = i.product_id
        """
    )
    # Weight and volume are NULL if ANY item of the order has a missing value.
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE _content AS
        SELECT order_id,
               COUNT(*) AS n_items,
               COUNT(DISTINCT product_id) AS n_distinct_products,
               COUNT(DISTINCT seller_id) AS n_sellers,
               CAST(SUM(price) AS DOUBLE) AS total_price,
               CAST(SUM(freight_value) AS DOUBLE) AS total_freight,
               CASE WHEN SUM(price) + SUM(freight_value) = 0 THEN NULL
                    ELSE CAST(SUM(freight_value) AS DOUBLE)
                         / CAST(SUM(price) + SUM(freight_value) AS DOUBLE) END AS freight_ratio,
               CASE WHEN COUNT(weight_g) = COUNT(*) THEN SUM(weight_g) END AS total_weight_g,
               CASE WHEN COUNT(volume_cm3) = COUNT(*) THEN SUM(volume_cm3) END AS total_volume_cm3,
               MAX(shipping_limit_date) AS latest_shipping_limit
        FROM _item
        GROUP BY order_id
        """
    )
    # Primary seller: largest summed item price, ties broken by seller_id ascending.
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE _primary AS
        SELECT order_id, seller_id AS primary_seller_id FROM (
            SELECT order_id, seller_id,
                   ROW_NUMBER() OVER (PARTITION BY order_id
                                      ORDER BY seller_total DESC, seller_id ASC) AS rn
            FROM (SELECT order_id, seller_id, SUM(price) AS seller_total
                  FROM _item GROUP BY order_id, seller_id)
        ) WHERE rn = 1
        """
    )
    # Main category: the highest-priced item, ties broken by the smallest order_item_id.
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE _main_category AS
        SELECT order_id, category AS main_category FROM (
            SELECT order_id, category,
                   ROW_NUMBER() OVER (PARTITION BY order_id
                                      ORDER BY price DESC, order_item_id ASC) AS rn
            FROM _item
        ) WHERE rn = 1
        """
    )


def _build_payment_table(con) -> None:
    """Temp table _payment: main payment type (largest summed value, ties alphabetical) etc."""
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE _payment AS
        SELECT m.order_id, m.payment_type AS payment_type_main, t.n_payment_methods,
               t.max_installments
        FROM (
            SELECT order_id, payment_type,
                   ROW_NUMBER() OVER (PARTITION BY order_id
                                      ORDER BY type_total DESC, payment_type ASC) AS rn
            FROM (SELECT order_id, payment_type, SUM(payment_value) AS type_total
                  FROM silver.order_payments GROUP BY order_id, payment_type)
        ) m
        JOIN (
            SELECT order_id, COUNT(DISTINCT payment_type) AS n_payment_methods,
                   MAX(payment_installments) AS max_installments
            FROM silver.order_payments GROUP BY order_id
        ) t ON t.order_id = m.order_id
        WHERE m.rn = 1
        """
    )


def _build_static_table(con) -> None:
    """Temp table _static: every static (time-independent) fact, one row per order WITH items."""
    _build_item_tables(con)
    _build_payment_table(con)
    seller_region = regions.region_case_sql("s.seller_state")
    distance = _haversine_sql("cz.lat", "cz.lng", "sz.lat", "sz.lng")
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _static AS
        SELECT o.order_id,
               o.order_purchase_timestamp AS purchase_ts,
               o.order_approved_at AS approved_ts,
               o.order_delivered_carrier_date AS carrier_ts,
               pr.primary_seller_id,
               CAST(isodow(o.order_purchase_timestamp) AS INTEGER) AS purchase_dow,
               CAST(hour(o.order_purchase_timestamp) AS INTEGER) AS purchase_hour,
               CAST(date_diff('day', CAST(o.order_purchase_timestamp AS DATE),
                              CAST(o.order_estimated_delivery_date AS DATE)) AS INTEGER)
                   AS promised_days,
               c.n_items, c.n_distinct_products, c.n_sellers, c.total_price, c.total_freight,
               c.freight_ratio, c.total_weight_g, c.total_volume_cm3, c.latest_shipping_limit,
               mc.main_category,
               cu.customer_state, cu.customer_region,
               s.seller_state,
               cu.customer_state = s.seller_state AS same_state,
               cu.customer_region = {seller_region} AS same_region,
               {distance} AS distance_km,
               pay.payment_type_main, pay.n_payment_methods, pay.max_installments,
               CAST(o.order_estimated_delivery_date AS DATE) AS promised_date
        FROM silver.orders o
        JOIN _content c ON c.order_id = o.order_id
        JOIN _primary pr ON pr.order_id = o.order_id
        JOIN _main_category mc ON mc.order_id = o.order_id
        LEFT JOIN silver.customers cu ON cu.customer_id = o.customer_id
        LEFT JOIN silver.sellers s ON s.seller_id = pr.primary_seller_id
        LEFT JOIN zip_centroid cz ON cz.zip_prefix = cu.customer_zip_code_prefix
        LEFT JOIN zip_centroid sz ON sz.zip_prefix = s.seller_zip_code_prefix
        LEFT JOIN _payment pay ON pay.order_id = o.order_id
        """
    )


# ---------------------------------------------------------------- step 3: as-of history


def build_history_tables(con) -> None:
    """Cumulative history tables (one row per distinct delivered time, ties added up first)."""
    # History population: LABELED orders, with their delivered timestamp, is_late, days_late.
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE _hist AS
        SELECT l.order_id, o.order_delivered_customer_date AS delivered_ts, l.is_late, l.days_late
        FROM silver.order_label l
        JOIN silver.orders o ON o.order_id = l.order_id
        WHERE l.label_status = 'LABELED'
        """
    )
    # Per seller: every history order where the seller appears on ANY item counts for the seller.
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE _seller_cum AS
        SELECT seller_id, delivered_ts,
               CAST(SUM(n) OVER w AS BIGINT) AS cum_n,
               CAST(SUM(n_late) OVER w AS BIGINT) AS cum_late,
               CAST(SUM(sum_days) OVER w AS BIGINT) AS cum_days
        FROM (
            SELECT s.seller_id, h.delivered_ts, COUNT(*) AS n,
                   SUM(CASE WHEN h.is_late THEN 1 ELSE 0 END) AS n_late,
                   SUM(h.days_late) AS sum_days
            FROM (SELECT DISTINCT order_id, seller_id FROM silver.order_items) s
            JOIN _hist h ON h.order_id = s.order_id
            GROUP BY s.seller_id, h.delivered_ts
        )
        WINDOW w AS (PARTITION BY seller_id ORDER BY delivered_ts)
        """
    )
    # Whole network: all history orders.
    con.execute(
        """
        CREATE OR REPLACE TEMP TABLE _net_cum AS
        SELECT delivered_ts,
               CAST(SUM(n) OVER w AS BIGINT) AS cum_n,
               CAST(SUM(n_late) OVER w AS BIGINT) AS cum_late
        FROM (
            SELECT delivered_ts, COUNT(*) AS n,
                   SUM(CASE WHEN is_late THEN 1 ELSE 0 END) AS n_late
            FROM _hist GROUP BY delivered_ts
        )
        WINDOW w AS (ORDER BY delivered_ts)
        """
    )


def history_sql(base_table: str) -> str:
    """SQL: the history features of every row of `base_table` as of its checkpoint_ts.

    The base table needs order_id, checkpoint_ts and primary_seller_id. A history event counts
    only if its delivered time is STRICTLY BEFORE the checkpoint (an event at the checkpoint
    instant is NOT included). The network window is [t - 30 days, t): start inclusive.
    """
    days = int(config.NETWORK_WINDOW_DAYS)
    minimum = int(config.NETWORK_MIN_ORDERS)
    return f"""
    SELECT b.order_id,
           COALESCE(sc.cum_n, 0) AS seller_n_prior,
           CASE WHEN COALESCE(sc.cum_n, 0) = 0 THEN NULL
                ELSE CAST(sc.cum_late AS DOUBLE) / sc.cum_n END AS seller_prior_late_rate,
           COALESCE(sc.cum_n, 0) >= 1 AS seller_has_history,
           CASE WHEN COALESCE(sc.cum_n, 0) = 0 THEN NULL
                ELSE CAST(sc.cum_days AS DOUBLE) / sc.cum_n END AS seller_prior_mean_delay_days,
           CASE WHEN COALESCE(n1.cum_n, 0) - COALESCE(n0.cum_n, 0) < {minimum} THEN NULL
                ELSE CAST(COALESCE(n1.cum_late, 0) - COALESCE(n0.cum_late, 0) AS DOUBLE)
                     / (COALESCE(n1.cum_n, 0) - COALESCE(n0.cum_n, 0)) END
               AS network_recent_late_rate_30d,
           CAST(COALESCE(n1.cum_n, 0) - COALESCE(n0.cum_n, 0) AS BIGINT) AS network_recent_n_30d
    FROM (SELECT order_id, checkpoint_ts, primary_seller_id,
                 checkpoint_ts - INTERVAL {days} DAY AS window_start
          FROM {base_table}) b
    ASOF LEFT JOIN _seller_cum sc
        ON sc.seller_id = b.primary_seller_id AND b.checkpoint_ts > sc.delivered_ts
    ASOF LEFT JOIN _net_cum n1 ON b.checkpoint_ts > n1.delivered_ts
    ASOF LEFT JOIN _net_cum n0 ON b.window_start > n0.delivered_ts
    """


# ---------------------------------------------------------------- step 4: the feature tables


STATIC_COLUMNS = [
    "purchase_dow", "purchase_hour", "promised_days", "n_items", "n_distinct_products",
    "n_sellers", "total_price", "total_freight", "freight_ratio", "total_weight_g",
    "total_volume_cm3", "main_category", "customer_state", "customer_region", "seller_state",
    "same_state", "same_region", "distance_km", "payment_type_main", "n_payment_methods",
    "max_installments",
]  # fmt: skip
HISTORY_COLUMNS = [
    "seller_n_prior", "seller_prior_late_rate", "seller_has_history",
    "seller_prior_mean_delay_days", "network_recent_late_rate_30d", "network_recent_n_30d",
]  # fmt: skip

# The four features that exist only at checkpoint B (SQL on the _base_B temp table).
B_ONLY_SQL = {
    "handover_delay_days": "(epoch(s.carrier_ts) - epoch(s.purchase_ts)) / 86400.0",
    # Known only if the approval happened at or before the carrier hand-over.
    "approval_delay_hours": (
        "CASE WHEN s.approved_ts IS NULL OR s.approved_ts > s.carrier_ts THEN NULL "
        "ELSE (epoch(s.approved_ts) - epoch(s.purchase_ts)) / 3600.0 END"
    ),
    "handover_vs_limit_days": "(epoch(s.carrier_ts) - epoch(s.latest_shipping_limit)) / 86400.0",
    "remaining_days_to_promise": (
        "CAST(date_diff('day', CAST(s.carrier_ts AS DATE), s.promised_date) AS INTEGER)"
    ),
}


def _create_feature_table(con, checkpoint: str, base_condition: str, time_column: str) -> None:
    """Create features_<checkpoint> from _static rows that satisfy `base_condition`."""
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _base_{checkpoint} AS "
        f"SELECT order_id, {time_column} AS checkpoint_ts, primary_seller_id "
        f"FROM _static s WHERE {base_condition}"
    )
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _hist_{checkpoint} AS {history_sql(f'_base_{checkpoint}')}"
    )
    b_only = FEATURES_B[len(FEATURES_A) :] if checkpoint == "B" else []
    select = [
        "s.order_id",
        f"s.{time_column} AS checkpoint_ts",
        "s.purchase_ts",
        "s.primary_seller_id",
    ]
    select += [f"s.{c}" for c in STATIC_COLUMNS]
    select += [f"h.{c}" for c in HISTORY_COLUMNS]
    select += [f"{B_ONLY_SQL[c]} AS {c}" for c in b_only]
    con.execute(
        f"CREATE OR REPLACE TABLE features_{checkpoint} AS SELECT {', '.join(select)} "
        f"FROM _static s JOIN _hist_{checkpoint} h ON h.order_id = s.order_id "
        f"WHERE {base_condition} ORDER BY s.order_id"
    )


def _create_exclusions(con) -> None:
    """Table feature_exclusions (checkpoint, order_id, reason_code): one reason per order."""
    con.execute(
        """
        CREATE OR REPLACE TABLE feature_exclusions AS
        SELECT 'A' AS checkpoint, o.order_id, 'NO_ITEMS' AS reason_code
        FROM silver.orders o
        WHERE NOT EXISTS (SELECT 1 FROM silver.order_items i WHERE i.order_id = o.order_id)
        UNION ALL
        SELECT 'B', o.order_id,
               CASE WHEN NOT EXISTS (SELECT 1 FROM silver.order_items i WHERE i.order_id = o.order_id)
                         THEN 'NO_ITEMS'
                    WHEN o.order_delivered_carrier_date IS NULL THEN 'NOT_HANDED_OVER'
                    ELSE 'CARRIER_BEFORE_PURCHASE' END
        FROM silver.orders o
        WHERE NOT EXISTS (SELECT 1 FROM silver.order_items i WHERE i.order_id = o.order_id)
           OR o.order_delivered_carrier_date IS NULL
           OR o.order_delivered_carrier_date < o.order_purchase_timestamp
        ORDER BY 1, 2
        """
    )


def check_identity(con) -> dict:
    """silver orders = feature rows + exclusion rows, per checkpoint. Raises if false."""
    n_orders = con.execute("SELECT COUNT(*) FROM silver.orders").fetchone()[0]
    result = {}
    for checkpoint in ("A", "B"):
        rows = con.execute(f"SELECT COUNT(*) FROM features_{checkpoint}").fetchone()[0]
        distinct = con.execute(
            f"SELECT COUNT(DISTINCT order_id) FROM features_{checkpoint}"
        ).fetchone()[0]
        excluded = con.execute(
            "SELECT COUNT(*) FROM feature_exclusions WHERE checkpoint = ?", [checkpoint]
        ).fetchone()[0]
        overlap = con.execute(
            f"SELECT COUNT(*) FROM features_{checkpoint} f JOIN feature_exclusions e "
            "ON e.order_id = f.order_id AND e.checkpoint = ?",
            [checkpoint],
        ).fetchone()[0]
        result[checkpoint] = {
            "silver_orders": n_orders,
            "feature_rows": rows,
            "exclusions": excluded,
        }
        if rows != distinct or overlap != 0 or n_orders != rows + excluded:
            raise FeatureIdentityError(
                f"Checkpoint {checkpoint}: silver orders {n_orders} != feature rows {rows} "
                f"+ exclusions {excluded} (distinct {distinct}, overlap {overlap})"
            )
    return result


def build_feature_tables(con) -> dict:
    """Build every feature table on an open connection that has silver attached as `silver`."""
    build_zip_centroid(con)
    _build_static_table(con)
    build_history_tables(con)
    _create_feature_table(con, "A", "TRUE", "purchase_ts")
    _create_feature_table(
        con, "B", "carrier_ts IS NOT NULL AND carrier_ts >= purchase_ts", "carrier_ts"
    )
    _create_exclusions(con)
    return check_identity(con)


def build_features(silver_db=None, features_db=None) -> dict:
    """Open the databases and build zip_centroid, features_A, features_B, feature_exclusions.

    Returns the identity numbers. Raises FeatureIdentityError if the identity is false.
    """
    silver_db = Path(silver_db or config.OLIST_SILVER_DB)
    features_db = check_output_path(features_db or config.OLIST_FEATURES_DB)
    con = get_connection(features_db)
    try:
        attach_read_only(con, silver_db, "silver")
        return build_feature_tables(con)
    finally:
        con.close()
