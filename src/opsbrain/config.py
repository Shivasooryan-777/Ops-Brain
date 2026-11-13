"""Central settings for Ops Brain: folder paths and database limits.

Every other file imports its paths from here, so nothing is hard-coded elsewhere.
"""

from datetime import datetime
from pathlib import Path

# The project root is found from the location of THIS file, never from the current folder.
# This file lives at <root>/src/opsbrain/config.py, so the root is three levels up.
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def check_not_on_drive_c(root: Path) -> None:
    """Stop with a clear error if the project is on drive C: (the rule is: nothing on C:)."""
    if root.drive.upper() == "C:":
        raise RuntimeError(f"Project folder {root} is on drive C:. Ops Brain must live on D:.")


# Startup check: runs as soon as this file is imported.
check_not_on_drive_c(PROJECT_ROOT)

# Folders (all inside the project)
RAW_DIR = PROJECT_ROOT / "data" / "raw"  # original files, read-only
BRONZE_DIR = PROJECT_ROOT / "data" / "bronze"  # raw data loaded as text
SILVER_DIR = PROJECT_ROOT / "data" / "silver"  # cleaned data (later sessions)
TMP_DIR = PROJECT_ROOT / "data" / "tmp"  # DuckDB temporary files
REPORTS_DIR = PROJECT_ROOT / "reports"  # generated reports

LEGACY_DIR = PROJECT_ROOT / "data" / "legacy"  # messy Indian-style exports (synthetic)
ANSWER_KEY_DIR = PROJECT_ROOT / "data" / "answer_key"  # hidden truth about the legacy exports

# The bronze database file
BRONZE_DB = BRONZE_DIR / "bronze.duckdb"

# The silver database for the cleaned legacy layer
SILVER_LEGACY_DB = SILVER_DIR / "legacy_silver.duckdb"

# DuckDB limits. These are starting values, to be confirmed against the real data.
DUCKDB_MEMORY_LIMIT = "4GB"
DUCKDB_THREADS = 4

# ---------------------------------------------------------------- Olist silver layer (Session 2.1)
# The silver database for the REAL Olist data (the legacy silver database stays separate).
OLIST_SILVER_DB = SILVER_DIR / "olist_silver.duckdb"

# The five official Brazilian regions and their 27 state codes. This is the ONE place for this map.
BRAZIL_REGIONS = {
    "North": ["AC", "AP", "AM", "PA", "RO", "RR", "TO"],
    "Northeast": ["AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE"],
    "Central-West": ["DF", "GO", "MT", "MS"],
    "Southeast": ["ES", "MG", "RJ", "SP"],
    "South": ["PR", "RS", "SC"],
}

# Bounding box for Brazil. This is OUR assumption: generous outer limits, not an official border.
BRAZIL_LAT_MIN = -34.0
BRAZIL_LAT_MAX = 6.0
BRAZIL_LNG_MIN = -74.0
BRAZIL_LNG_MAX = -34.0

# ---------------------------------------------------------------- Features and baseline (Session 2.2)
# All datetimes below are plain (naive) datetimes with no timezone.
# Training labels are only used if they were knowable before this moment.
TRAIN_CUT = datetime(2017, 11, 1, 0, 0, 0)
# The test window ends here (this moment is NOT part of the test window).
TEST_END_EXCLUSIVE = datetime(2018, 9, 1, 0, 0, 0)
# The pretend "now" used only for the order-stage demo in the feature summary report.
DEMO_NOW = datetime(2017, 11, 27, 0, 0, 0)

# The feature database (separate file: olist_silver.duckdb is never written by the feature code).
OLIST_FEATURES_DB = SILVER_DIR / "olist_features.duckdb"

# Network drift feature: look back this many days, and give a rate only with at least this many orders.
NETWORK_WINDOW_DAYS = 30
NETWORK_MIN_ORDERS = 30

# Mean earth radius in kilometres (for the haversine distance).
EARTH_RADIUS_KM = 6371.0
