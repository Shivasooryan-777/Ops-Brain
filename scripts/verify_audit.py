"""Check the audit log chain of an app database, without writing anything.

Run with: .venv/Scripts/python scripts/verify_audit.py [db_path] [--expect-seq N --expect-hash H]
The database is opened read-only. With --expect-seq and --expect-hash (the anchor written down
earlier), the check also detects removed final entries and a fully recomputed chain.
Exit code 0 = ok, 1 = not ok, 2 = bad arguments or missing file.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from opsbrain import config
from opsbrain.store import audit
from opsbrain.store.app_db import open_app_db


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Verify the audit log hash chain.")
    parser.add_argument("db_path", nargs="?", default=str(config.APP_DB_PATH))
    parser.add_argument("--expect-seq", type=int, default=None, help="anchor: head seq")
    parser.add_argument("--expect-hash", default=None, help="anchor: head entry_hash")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    if (args.expect_seq is None) != (args.expect_hash is None):
        print("Give BOTH --expect-seq and --expect-hash, or neither.")
        return 2
    expected = None if args.expect_seq is None else (args.expect_seq, args.expect_hash)

    path = Path(args.db_path)
    if not path.is_file():
        print(f"App database not found: {path}")
        return 2
    conn = open_app_db(path, read_only=True)
    try:
        result = audit.verify_chain(conn, expected_head=expected)
    finally:
        conn.close()

    print(f"Audit log: {'OK' if result.ok else 'NOT OK'} - {result.reason}")
    print(f"Entries checked: {result.entries_checked}")
    if result.first_bad_seq is not None:
        print(f"First bad entry: seq {result.first_bad_seq}")
    print(f"Triggers present: {'yes' if result.triggers_ok else 'NO'}")
    print(f"Anchor compared: {'yes' if expected else 'no (give --expect-seq/--expect-hash)'}")
    print(f"Chain head: seq={result.head_seq} hash={result.head_hash}")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
