"""Print fingerprints of the v1 model outputs, to prove that later work did not change them.

Run with: .venv/Scripts/python scripts/fingerprint_model_outputs.py
Prints the SHA-256 of the v1 model files, model cards and reports, and (read-only) the row count
and a per-column fingerprint (null count + md5 of all values in order_id order) of the v1
prediction tables pred_A and pred_B. Two runs print the same text only if nothing changed.
"""

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.store.db import get_connection

FILES = [
    config.MODELS_DIR / "model_A.txt",
    config.MODELS_DIR / "model_B.txt",
    config.MODELS_DIR / "model_card_A.json",
    config.MODELS_DIR / "model_card_B.json",
    config.REPORTS_DIR / "olist_model_report.md",
    config.REPORTS_DIR / "olist_feature_signal.md",
]
TABLES = ["pred_A", "pred_B"]


def file_lines() -> list:
    """One line per file: its name and SHA-256."""
    lines = []
    for path in FILES:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{path.name} sha256={digest}")
    return lines


def table_lines(con) -> list:
    """One line per table (rows) and per column (nulls and value hash)."""
    lines = []
    for table in TABLES:
        rows = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        lines.append(f"{table} rows={rows}")
        columns = [d[0] for d in con.execute(f"SELECT * FROM {table} LIMIT 0").description]
        for column in columns:
            nulls, digest = con.execute(
                f'SELECT COUNT(*) FILTER (WHERE "{column}" IS NULL), '
                f"md5(string_agg(COALESCE(CAST(\"{column}\" AS VARCHAR), '<NULL>'), ',' "
                f"ORDER BY order_id)) FROM {table}"
            ).fetchone()
            lines.append(f"{table}.{column} nulls={nulls} hash={digest}")
    return lines


def main() -> int:
    missing = [p.name for p in FILES if not p.is_file()]
    if missing or not config.OLIST_PREDICTIONS_DB.is_file():
        print(f"Missing v1 outputs: {missing}. Run scripts/train_models.py first.")
        return 1
    con = get_connection(config.OLIST_PREDICTIONS_DB, read_only=True)
    try:
        lines = file_lines() + table_lines(con)
    finally:
        con.close()
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
