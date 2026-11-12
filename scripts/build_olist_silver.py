"""Build the Olist silver layer. Run with: .venv\\Scripts\\python scripts\\build_olist_silver.py

Reads data/bronze/bronze.duckdb (read-only), writes data/silver/olist_silver.duckdb and
reports/olist_silver_summary.md. Exits with an error if a guard or a referential check fails.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain.olist.contracts import ContractError
from opsbrain.olist.silver import AccountingError, OrphanError, build_olist_silver


def main() -> int:
    try:
        result = build_olist_silver()
    except (AccountingError, ContractError, OrphanError) as error:  # report already written
        print(f"BUILD FAILED: {type(error).__name__}: {error}")
        return 1
    for row in result["accounting"]:
        print(
            f"{row['table']}: bronze {row['bronze_rows']:,} = silver {row['silver_rows']:,} "
            f"+ quarantine {row['quarantine_rows']:,}"
        )
    print("Build finished. Report: reports/olist_silver_summary.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
