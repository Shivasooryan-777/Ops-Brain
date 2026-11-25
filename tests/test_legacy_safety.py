"""Safety checks for the legacy generator."""

import duckdb
import pytest

from opsbrain import config
from opsbrain.ingest.bronze import fingerprint_raw_files
from opsbrain.legacy.generate import generate_all, open_bronze


def test_refuses_outside_project(tmp_path):
    outside = config.PROJECT_ROOT.parent / "outside_legacy_test"
    with pytest.raises(ValueError):
        generate_all(outside / "legacy", outside / "key")
    assert not outside.exists()
    with pytest.raises(ValueError):
        generate_all(tmp_path / "legacy", outside / "key")
    assert not (tmp_path / "legacy").exists()


def test_refuses_inside_raw(tmp_path):
    target = config.RAW_DIR / "legacy_should_not_exist"
    with pytest.raises(ValueError):
        generate_all(target, tmp_path / "key")
    assert not target.exists()
    assert not (tmp_path / "key").exists()


def test_refuses_same_directory(tmp_path):
    same = tmp_path / "same"
    with pytest.raises(ValueError):
        generate_all(same, same)
    assert not same.exists()


@pytest.mark.slow
def test_raw_hashes_unchanged_and_bronze_read_only(tmp_path):
    before = fingerprint_raw_files()
    generate_all(tmp_path / "legacy", tmp_path / "key")
    assert fingerprint_raw_files() == before
    con = open_bronze()
    try:
        with pytest.raises(duckdb.Error):
            con.execute("CREATE TABLE should_fail (x INTEGER)")
    finally:
        con.close()
