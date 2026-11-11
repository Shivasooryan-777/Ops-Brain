"""Load the raw CSV files into bronze.duckdb and check nothing in data/raw changed.

Run:  .venv\\Scripts\\python scripts\\load_bronze.py
"""

import sys
from pathlib import Path

# Make `import opsbrain` work when running this file directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.ingest.bronze import (
    count_rows_independently,
    fingerprint_raw_files,
    load_bronze,
)


def main() -> None:
    before = fingerprint_raw_files()
    log = load_bronze()
    after = fingerprint_raw_files()
    if before != after:
        raise SystemExit("FAILED: a raw file changed while loading. Investigate immediately.")

    print(f"{'table':45} {'loaded':>10} {'counted':>10} match")
    all_match = True
    for row in log:
        counted = count_rows_independently(config.RAW_DIR / row["source_file"])
        ok = counted == row["rows_loaded"]
        all_match = all_match and ok
        print(
            f"{row['table_name']:45} {row['rows_loaded']:>10} {counted:>10} {'yes' if ok else 'NO'}"
        )
    if not all_match:
        raise SystemExit("FAILED: loaded row counts differ from independent counts.")
    print("Raw file hashes unchanged. All row counts match.")


if __name__ == "__main__":
    main()
