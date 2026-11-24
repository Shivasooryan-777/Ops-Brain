"""Build the frozen golden question set (Session 4.1).

Run with: .venv\\Scripts\\python scripts\\build_golden.py
- If data/eval/golden_v1.json does not exist: build it from the silver data (read-only) and write
  it, then write docs/golden_set.md from it.
- If it exists: it is FROZEN and is never overwritten. The script builds again in memory and
  says whether the bytes are identical (exit 0) or different (exit 1, nothing written).
Category D scores every in-flight candidate with the Phase 2 scoring function, so a build takes
a few minutes.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.eval import golden_build, report
from opsbrain.eval.scoring import load_golden

DOCS_PATH = config.PROJECT_ROOT / "docs" / "golden_set.md"


def main() -> int:
    path = golden_build.GOLDEN_PATH
    if not config.OLIST_SILVER_DB.is_file():
        print(f"The silver database is missing: {config.OLIST_SILVER_DB}")
        return 1
    if path.exists():
        load_golden(path)  # stops with a clear message if the file was changed
        built = golden_build.golden_bytes(
            golden_build.golden_document(golden_build.build_questions())
        )
        same = built == path.read_bytes()
        print(f"{path} exists and is frozen; a fresh build is "
              f"{'IDENTICAL' if same else 'DIFFERENT (nothing was written)'}.")  # fmt: skip
        return 0 if same else 1
    golden_build.write_golden(path)
    document = load_golden(path)
    DOCS_PATH.write_text(report.golden_set_markdown(document), encoding="utf-8")
    print(f"Wrote {path} ({document['question_count']} questions, "
          f"sha256 {document['questions_sha256']}) and {DOCS_PATH}.")  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
