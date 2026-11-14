"""Explain the risk score of one order.

Run with: .venv/Scripts/python scripts/explain_order.py <order_id> --checkpoint A|B
Prints the calibrated probability of a late delivery and the top 5 features with their
contribution (calibrated log-odds). A contribution is not a cause. Read-only.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain.model import serving


def main() -> int:
    parser = argparse.ArgumentParser(description="Explain the risk score of one order.")
    parser.add_argument("order_id")
    parser.add_argument("--checkpoint", required=True, choices=["A", "B"])
    args = parser.parse_args()
    try:
        result = serving.score_order(args.order_id, args.checkpoint)
    except serving.OrderNotScoredError as error:
        print(f"Cannot score: {error}")
        return 1
    print(result.as_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
