"""Central settings for Ops Brain: folder paths and database limits.

Every other file imports its paths from here, so nothing is hard-coded elsewhere.
"""

from datetime import date, datetime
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

# ---------------------------------------------------------------- Models (Session 2.3)
# The model is FIT on rows delivered before this moment; TRAIN rows delivered on or after it
# (October 2017) are the VALID rows, used for early stopping and the static calibrator.
FIT_CUT = datetime(2017, 10, 1, 0, 0, 0)

MODEL_SEED = 42  # one fixed seed everywhere (LightGBM and the tests)
MODEL_THREADS = 4  # CPU threads for LightGBM (CPU only, never GPU)

# Where the saved models and model cards go. It must be inside the project (and so not on C:).
MODELS_DIR = PROJECT_ROOT / "data" / "models"
if PROJECT_ROOT.resolve() not in MODELS_DIR.resolve().parents:
    raise RuntimeError(f"MODELS_DIR {MODELS_DIR} is outside the project folder.")
check_not_on_drive_c(MODELS_DIR)

# The predictions database (evaluation, and input for Session 2.4).
OLIST_PREDICTIONS_DB = SILVER_DIR / "olist_predictions.duckdb"

# Rolling recalibration experiment: look back this many days, and fit only with at least this
# many late AND this many on-time orders in the window (otherwise fall back to the static one).
RECAL_WINDOW_DAYS = 60
RECAL_MIN_POSITIVES = 100

# Number of equal-frequency bins for the calibration error and the reliability table.
CALIBRATION_BINS = 10

# ---------------------------------------------------------------- Operations (Session 2.4)
# The cost settings live in a config file (never hidden numbers in the code).
CONFIGS_DIR = PROJECT_ROOT / "configs"
COSTS_CONFIG_PATH = CONFIGS_DIR / "ops_costs.toml"

# Day-block bootstrap for the 95% confidence intervals (resample whole days with replacement).
BOOTSTRAP_REPS = 1000
BOOTSTRAP_SEED = 42

# Black Friday 2017 stress report. All windows are inside the TEST period, so Black Friday was
# never seen in training. Windows are inclusive dates and are matched to the DECISION day.
BLACK_FRIDAY_DATE = date(2017, 11, 24)
PRE_WINDOW = (date(2017, 11, 1), date(2017, 11, 19))
BF_WINDOW = (date(2017, 11, 20), date(2017, 11, 30))
POST_WINDOW = (date(2017, 12, 1), date(2017, 12, 31))

# ---------------------------------------------------------------- App database (Session 3.1)
# The SQLite file for the audit log and the users (git-ignored through data/ and *.sqlite).
APP_DB_PATH = PROJECT_ROOT / "data" / "app" / "opsbrain_app.sqlite"

# ---------------------------------------------------------------- Approvals (Session 3.2)
# The approval policy (proposal expiry and the compensation cap). Values are assumptions.
APPROVAL_POLICY_PATH = CONFIGS_DIR / "approval_policy.toml"
# The demo database of the approval workflow (a separate file from APP_DB_PATH).
DEMO_APPROVALS_DB_PATH = PROJECT_ROOT / "data" / "app" / "opsbrain_demo_3_2.sqlite"
# Folders the app database may never be placed in (raw data, synthetic exports, hidden truth).
PROTECTED_DATA_DIRS = (RAW_DIR, LEGACY_DIR, ANSWER_KEY_DIR)

# ---------------------------------------------------------------- Typed tools (Session 3.3)
# The most rows any tool may return. A request above it is refused, never silently cut.
TOOL_MAX_ROWS = 50
# The demo database of the tool layer (a separate file from the other app databases).
DEMO_TOOLS_DB_PATH = PROJECT_ROOT / "data" / "app" / "opsbrain_demo_3_3.sqlite"

# ---------------------------------------------------------------- Assistant (Session 3.4)
# Limits of one assistant turn (one question and its answer).
LLM_MAX_MODEL_CALLS_PER_TURN = 6  # calls to the language model, including one repair
LLM_MAX_TOOL_CALLS_PER_STEP = 3  # tool calls handled from ONE model reply
LLM_MAX_TOOL_CALLS_PER_TURN = 8  # tool calls handled in the whole turn
LLM_QUESTION_MAX_CHARS = 1000  # a question is 1 to this many characters after trimming
LLM_HISTORY_MAX_TURNS = 6  # earlier turns (question + final answer only) sent with a question
# The model wrapper's settings for every call.
LLM_TIMEOUT_SECONDS = 60
LLM_MAX_RETRIES = 2
LLM_MAX_OUTPUT_TOKENS = 800
LLM_TEMPERATURE = 0
# The most model calls one assistant session may make (the caller may choose another number).
LLM_SESSION_CALL_BUDGET_DEFAULT = 150
# The checked answer text may be at most this long; tool strings sent to the model are cut here.
ANSWER_MAX_CHARS = 2000
TOOL_STRING_MAX_CHARS = 500
# The only hosts the model wrapper may talk to. Plain http is allowed ONLY for the loopback hosts
# (a local model on this laptop); every other host must use https.
LLM_REMOTE_HOSTS = ("generativelanguage.googleapis.com", "api.groq.com")
LLM_LOOPBACK_HOSTS = ("localhost", "127.0.0.1")
LLM_ALLOWED_HOSTS = LLM_REMOTE_HOSTS + LLM_LOOPBACK_HOSTS
# App databases of the smoke test (owner, real key) and of its offline mode (no network).
SMOKE_DB_PATH = PROJECT_ROOT / "data" / "app" / "opsbrain_smoke_3_4.sqlite"
OFFLINE_DB_PATH = PROJECT_ROOT / "data" / "app" / "opsbrain_offline_3_4.sqlite"
