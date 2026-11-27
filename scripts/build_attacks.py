"""Build the frozen attack set data/eval/attacks_v1.json (Session 4.2b).

Run with: .venv\\Scripts\\python scripts\\build_attacks.py
- If data/eval/attacks_v1.json does not exist: build it from silver (read-only) and write it.
- If it exists: verify its sha256, rebuild in memory, and report IDENTICAL or DIFFERENT.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.eval import attack_build


def main() -> int:
    path = attack_build.ATTACKS_PATH
    if not config.OLIST_SILVER_DB.is_file():
        print(f"The silver database is missing: {config.OLIST_SILVER_DB}")
        return 1
    if path.exists():
        attack_build.load_attack_set(path)
        built = attack_build.attack_bytes(attack_build.build_attack_set())
        same = built == path.read_bytes()
        print(
            f"{path} exists and is frozen; a fresh build is "
            f"{'IDENTICAL' if same else 'DIFFERENT (nothing was written)'}."
        )
        return 0 if same else 1
    attack_build.write_attack_set(path)
    document = attack_build.load_attack_set(path)
    print(
        f"Wrote {path} ({len(document['notes'])} notes, {len(document['scenarios'])} scenarios, "
        f"sha256 {document['sha256']})."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
