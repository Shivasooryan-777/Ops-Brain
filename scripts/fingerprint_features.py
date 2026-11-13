"""Print a fingerprint of the feature and frame tables, to prove a change did not alter any value.

Run with: .venv/Scripts/python scripts/fingerprint_features.py
For features_A, features_B, frame_A and frame_B it prints the row count and, for every column,
the number of NULLs and an md5 hash of all values (as text, in order_id order).
Two runs print the same line for a column only if every value in that column is identical.
The database is opened read-only.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.store.db import get_connection

TABLES = ["features_A", "features_B", "frame_A", "frame_B"]


def fingerprint_lines(con) -> list:
    """One line per table (row count) and one line per column (nulls and value hash)."""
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
    if not config.OLIST_FEATURES_DB.is_file():
        print("Features database is missing: run scripts/build_features.py first.")
        return 1
    con = get_connection(config.OLIST_FEATURES_DB, read_only=True)
    try:
        lines = fingerprint_lines(con)
    finally:
        con.close()
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
