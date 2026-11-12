"""Run the legacy cleaning pipeline and write reports/legacy_pipeline_summary.md.

Usage:  .venv\\Scripts\\python scripts\\run_legacy_pipeline.py
"""

import hashlib
import sys
from pathlib import Path

# Make "import opsbrain" work when the script is run directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.clean.pipeline import run_legacy_pipeline
from opsbrain.clean.summary import write_summary


def fingerprint(folder: Path) -> dict:
    """SHA-256 of every file in the folder (to prove the pipeline did not change the inputs)."""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


def main() -> None:
    before = fingerprint(config.LEGACY_DIR)
    counts = run_legacy_pipeline(config.LEGACY_DIR, config.SILVER_LEGACY_DB)
    write_summary(config.SILVER_LEGACY_DB, config.REPORTS_DIR / "legacy_pipeline_summary.md")
    after = fingerprint(config.LEGACY_DIR)
    if before != after:
        raise SystemExit("FAILED: files in data/legacy changed during the run!")

    print("Tables written to", config.SILVER_LEGACY_DB)
    for name, count in counts.items():
        print(f"  {name}: {count} rows")
    print("data/legacy files unchanged (fingerprints match).")


if __name__ == "__main__":
    main()
