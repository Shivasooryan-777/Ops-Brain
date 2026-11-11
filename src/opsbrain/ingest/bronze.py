"""Bronze layer: load the raw CSV files into DuckDB exactly as they are (all text)."""

import csv
import hashlib
import sys

from opsbrain import config
from opsbrain.store.db import get_connection


def _csv_files():
    """All CSV files in data/raw, sorted by name. Stops if there are none."""
    files = sorted(config.RAW_DIR.glob("*.csv"))
    if not files:
        raise FileNotFoundError(f"No CSV files found in {config.RAW_DIR}")
    return files


def _sha256(path) -> str:
    """SHA-256 fingerprint of a file, read in 1 MB chunks (never the whole file at once)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint_raw_files() -> list[dict]:
    """For every raw CSV: file name, size in bytes, SHA-256 hash."""
    return [
        {"file_name": p.name, "size_bytes": p.stat().st_size, "sha256": _sha256(p)}
        for p in _csv_files()
    ]


def count_rows_independently(csv_path) -> int:
    """Count data rows (header excluded) with Python's csv module.

    The csv module handles quoted values that contain line breaks correctly.
    """
    csv.field_size_limit(min(sys.maxsize, 2**31 - 1))
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        next(reader, None)  # skip the header row
        return sum(1 for _ in reader)


def load_bronze() -> list[dict]:
    """Load every raw CSV into bronze.duckdb as one all-text table, plus _ingest_log.

    Returns the log rows. Only tables inside bronze.duckdb are replaced.
    """
    files = _csv_files()
    prints = {p["file_name"]: p for p in fingerprint_raw_files()}
    con = get_connection(config.BRONZE_DB)
    log = []
    try:
        for path in files:
            table = path.stem.lower()
            csv_sql = path.as_posix().replace("'", "''")
            # all_varchar=true: every column stays text, nothing is guessed or converted.
            con.execute(
                f'CREATE OR REPLACE TABLE "{table}" AS '
                f"SELECT * FROM read_csv('{csv_sql}', header=true, all_varchar=true)"
            )
            rows = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            info = prints[path.name]
            log.append(
                {
                    "table_name": table,
                    "source_file": path.name,
                    "sha256": info["sha256"],
                    "size_bytes": info["size_bytes"],
                    "rows_loaded": rows,
                }
            )
        con.execute(
            "CREATE OR REPLACE TABLE _ingest_log (table_name VARCHAR, source_file VARCHAR, "
            "sha256 VARCHAR, size_bytes BIGINT, rows_loaded BIGINT)"
        )
        for r in log:
            con.execute("INSERT INTO _ingest_log VALUES (?, ?, ?, ?, ?)", list(r.values()))
    finally:
        con.close()
    return log
