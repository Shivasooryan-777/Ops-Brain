"""Write reports/olist_split_candidates.md from the Olist silver database (read-only).

Usage:  .venv\\Scripts\\python scripts\\report_split_candidates.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.olist.splits import build_split_report
from opsbrain.store.db import get_connection


def main() -> int:
    if not config.OLIST_SILVER_DB.is_file():
        print("Olist silver database is missing. Run scripts/build_olist_silver.py first.")
        return 1
    con = get_connection(config.OLIST_SILVER_DB, read_only=True)
    try:
        text = build_split_report(con)
    finally:
        con.close()
    out = config.REPORTS_DIR / "olist_split_candidates.md"
    out.write_text(text, encoding="utf-8")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
