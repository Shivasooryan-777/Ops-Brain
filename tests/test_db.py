"""get_connection must refuse unsafe paths and apply the configured limits."""

from pathlib import Path

import duckdb
import pytest

from opsbrain import config
from opsbrain.store.db import get_connection


def test_refuses_path_outside_project():
    outside = config.PROJECT_ROOT.parent / "outside_project_test.duckdb"
    with pytest.raises(ValueError):
        get_connection(outside)
    assert not outside.exists()


def test_refuses_path_inside_raw():
    with pytest.raises(ValueError):
        get_connection(config.RAW_DIR / "should_not_exist.duckdb")
    assert not (config.RAW_DIR / "should_not_exist.duckdb").exists()


def test_applies_settings(tmp_path):
    con = get_connection(tmp_path / "t.duckdb")
    try:
        memory = con.execute("SELECT current_setting('memory_limit')").fetchone()[0]
        threads = con.execute("SELECT current_setting('threads')").fetchone()[0]
        temp = con.execute("SELECT current_setting('temp_directory')").fetchone()[0]
    finally:
        con.close()
    # DuckDB prints the limit in its own units, so compare with a scratch in-memory
    # database that was given the same configured value.
    ref = duckdb.connect(":memory:")
    ref.execute(f"SET memory_limit = '{config.DUCKDB_MEMORY_LIMIT}'")
    expected = ref.execute("SELECT current_setting('memory_limit')").fetchone()[0]
    ref.close()
    assert memory == expected
    assert int(threads) == config.DUCKDB_THREADS
    assert Path(temp).resolve() == config.TMP_DIR.resolve()
