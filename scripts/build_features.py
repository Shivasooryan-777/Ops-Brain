"""Build the Olist features, frames and the feature summary report.

Run with: .venv/Scripts/python scripts/build_features.py
Reads data/silver/olist_silver.duckdb (read-only). Writes data/silver/olist_features.duckdb
(zip_centroid, features_A, features_B, feature_exclusions, frame_A, frame_B) and
reports/olist_feature_summary.md.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.clean.pipeline import check_output_path
from opsbrain.model import features, frames, summary
from opsbrain.store.db import attach_read_only, get_connection


def main() -> int:
    features_db = check_output_path(config.OLIST_FEATURES_DB)
    if not config.OLIST_SILVER_DB.is_file():
        print("Silver database is missing: run scripts/build_olist_silver.py first.")
        return 1
    con = get_connection(features_db)
    try:
        attach_read_only(con, config.OLIST_SILVER_DB, "silver")
        try:
            identity = features.build_feature_tables(con)
        except features.FeatureIdentityError as error:
            print(f"BUILD FAILED: {error}")
            return 1
        frames.build_frames(con)
        text = summary.build_feature_summary(con)
    finally:
        con.close()
    report = config.REPORTS_DIR / "olist_feature_summary.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(text, encoding="utf-8")
    for checkpoint, row in identity.items():
        print(
            f"Checkpoint {checkpoint}: silver orders {row['silver_orders']:,} = "
            f"feature rows {row['feature_rows']:,} + exclusions {row['exclusions']:,}"
        )
    print("Done. Report: reports/olist_feature_summary.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
