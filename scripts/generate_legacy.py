"""Generate the legacy (Indian-style, synthetic) exports and the hidden answer key.

Run:  .venv\\Scripts\\python scripts\\generate_legacy.py
"""

import sys
from pathlib import Path

# Make `import opsbrain` work when running this file directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.ingest.bronze import count_rows_independently, fingerprint_raw_files
from opsbrain.legacy.generate import generate_all
from opsbrain.legacy.summary import write_summary


def main() -> None:
    before = fingerprint_raw_files()
    counts = generate_all(config.LEGACY_DIR, config.ANSWER_KEY_DIR)
    after = fingerprint_raw_files()
    if before != after:
        raise SystemExit("FAILED: a raw file changed during generation. Investigate immediately.")

    print("Wrote", write_summary(counts, config.REPORTS_DIR / "legacy_generation_summary.md"))
    for folder in (config.LEGACY_DIR, config.ANSWER_KEY_DIR):
        for path in sorted(folder.iterdir()):
            rows = count_rows_independently(path) if path.suffix == ".csv" else "-"
            print(f"{path.relative_to(config.PROJECT_ROOT)}  data rows: {rows}")
    print("Raw file hashes unchanged.")


if __name__ == "__main__":
    main()
