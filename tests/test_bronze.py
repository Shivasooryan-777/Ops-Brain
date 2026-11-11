"""Bronze loading checks. These run against the real files in data/raw (fail if missing)."""

import pytest

from opsbrain import config
from opsbrain.ingest.bronze import count_rows_independently, fingerprint_raw_files, load_bronze
from opsbrain.store.db import get_connection


@pytest.fixture(scope="module")
def loaded():
    assert list(config.RAW_DIR.glob("*.csv")), "No CSV files in data/raw"
    before = fingerprint_raw_files()
    log = load_bronze()
    after = fingerprint_raw_files()
    return before, after, log


def test_row_counts_match_independent_count(loaded):
    for row in loaded[2]:
        assert row["rows_loaded"] == count_rows_independently(config.RAW_DIR / row["source_file"])


def test_all_columns_are_text(loaded):
    con = get_connection(config.BRONZE_DB, read_only=True)
    try:
        tables = [r["table_name"] for r in loaded[2]]
        for t in tables:
            types = con.execute(
                "SELECT DISTINCT data_type FROM information_schema.columns WHERE table_name=?", [t]
            ).fetchall()
            assert types == [("VARCHAR",)], t
    finally:
        con.close()


def test_raw_hashes_unchanged(loaded):
    assert loaded[0] == loaded[1]


def test_load_is_idempotent(loaded):
    first = {r["table_name"]: r["rows_loaded"] for r in loaded[2]}
    second = {r["table_name"]: r["rows_loaded"] for r in load_bronze()}
    assert first == second
