"""Write reports/data_profile.md from bronze.duckdb.

Run:  .venv\\Scripts\\python scripts\\profile_raw.py
"""

import sys
from pathlib import Path

# Make `import opsbrain` work when running this file directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain.ingest.profile import write_report

if __name__ == "__main__":
    print("Wrote", write_report())
